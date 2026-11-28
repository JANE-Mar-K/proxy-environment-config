"""Persist a machine-wide whitelist in Verge's global Merge and apply it to mihomo."""
import ipaddress
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock


RULE_BLOCK = re.compile(r"(?m)^rules:[ \t]*\n((?:[ \t]*- [^\n]+\n)+)")
MODE_LINE = re.compile(r"(?m)^mode: (?:rule|global|direct)$")
DIRECT_KINDS = {"DOMAIN", "DOMAIN-SUFFIX", "IP-CIDR", "IP-CIDR6"}
SAVE_LOCK = Lock()


def normalize(kind, target):
    if not isinstance(target, str):
        raise ValueError("请输入有效域名或单个 IP。")
    target = target.strip()
    if kind in {"DOMAIN", "DOMAIN-SUFFIX"}:
        target = target.rstrip(".").lower()
        labels = target.split(".")
        if (len(labels) > 1 and len(target) <= 253 and re.search("[a-z]", labels[-1])
                and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)):
            return kind, target
        raise ValueError("请输入完整域名或域名后缀，例如 example.com。")
    if kind in {"IP", "IP-CIDR", "IP-CIDR6"}:
        try:
            address = ipaddress.ip_interface(target)
            if "%" not in target and address.network.prefixlen == address.max_prefixlen:
                return ("IP-CIDR" if address.version == 4 else "IP-CIDR6"), address.with_prefixlen
        except ValueError:
            pass
        raise ValueError("请输入单个 IPv4 或 IPv6 地址。")
    raise ValueError("请选择规则类型。")


def normalized(entries):
    if len(entries) > 500:
        raise ValueError("直连白名单最多支持 500 条。")
    return list(dict.fromkeys(normalize(*entry) for entry in entries))


def field_name(marker):
    if not re.fullmatch(r"environment-stock-[0-9a-f]{20}\.invalid", marker):
        raise ValueError("无法识别本机的白名单配置。")
    return "environment-whitelist-" + marker


def field_line(marker):
    return re.compile(rf"(?m)^{re.escape(field_name(marker))}:[ \t]*(.*)$")


def read_list(merge, marker):
    matches = list(field_line(marker).finditer(merge))
    if len(matches) != 1:
        raise ValueError("尚未找到本机共用白名单。")
    try:
        rows = json.loads(matches[0][1])
        if not isinstance(rows, list):
            raise ValueError
        return normalized([row.split(",", 1) for row in rows])
    except (AttributeError, TypeError, ValueError):
        raise ValueError("本机共用白名单无法读取。") from None


def write_list(merge, marker, entries):
    source = field_name(marker) + ": " + json.dumps([",".join(entry) for entry in normalized(entries)])
    matches = list(field_line(marker).finditer(merge))
    if len(matches) > 1:
        raise ValueError("全局覆写有重复的白名单字段。")
    if matches:
        match = matches[0]
        return merge[:match.start()] + source + merge[match.end():]
    return merge.rstrip("\n") + "\n" + source + "\n"


def runtime_with_list(runtime, marker, mode, entries):
    section = RULE_BLOCK.search(runtime)
    mode_match = MODE_LINE.search(runtime)
    if not section or not mode_match or mode not in {"rule", "global", "direct"}:
        raise ValueError("无法识别 Verge 当前配置。")
    raw = section[1].splitlines()
    rules = [line.strip()[2:].strip("'\"") for line in raw]
    if (rules[0] != f"DOMAIN,{marker},REJECT" or rules[-1] != "MATCH,REJECT"
            or any(rule.startswith("MATCH,") for rule in rules[:-2])):
        raise ValueError("当前配置缺少受管理的代理规则。")
    allow = []
    keep = []
    for line, rule in zip(raw, rules, strict=True):
        fields = rule.split(",")
        if len(fields) >= 3 and fields[2] == "DIRECT":
            if fields[0] not in DIRECT_KINDS:
                raise ValueError("当前配置含有未知的直连规则。")
            allow.append(normalize(*fields[:2]))
        else:
            keep.append(line)
    indent = raw[0][:len(raw[0]) - len(raw[0].lstrip())]
    additions = [f"{indent}- {kind},{target},DIRECT" + (",no-resolve" if kind.startswith("IP-") else "")
                 for kind, target in normalized(entries)]
    tail = 2 if rules[-2].startswith("MATCH,") else 1
    updated = "\n".join([*keep[:-tail], *additions, *keep[-tail:]]) + "\n"
    result = runtime[:section.start(1)] + updated + runtime[section.end():]
    return MODE_LINE.sub(f"mode: {mode}", result, count=1), allow


def atomic_text(path, text):
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        file.write(text.encode())
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def core_reload(api, rendered):
    api.request("/configs?force=true", "PUT", json.dumps({"payload": rendered}))


def save(api, marker, merge_path, runtime_path, entries, base):
    wanted = normalized(entries)
    with SAVE_LOCK:
        merge = merge_path.read_text(encoding="utf-8-sig")
        original = runtime_path.read_text(encoding="utf-8-sig")
        current = read_list(merge, marker)
        if current != normalized(base):
            raise ValueError("白名单已在别处更新，请重新打开后再编辑。")
        mode = api.mode()
        if not api.ready(marker):
            raise ValueError("请打开 Verge 并激活当前订阅，再保存白名单。")
        candidate, rendered = runtime_with_list(original, marker, mode, wanted)
        active = normalized(api.routes(marker))
        if set(rendered) != set(active) or set(current) != set(active):
            raise ValueError("生效规则正在变动，请在 Verge 中重新激活订阅后重试。")
        if current == wanted:
            return current
        merged = write_list(merge, marker, wanted)
        if (merge_path.read_text(encoding="utf-8-sig") != merge or
                runtime_path.read_text(encoding="utf-8-sig") != original or api.mode() != mode):
            raise ValueError("Verge 配置刚刚发生变化，请重试保存。")
        rollback, _ = runtime_with_list(original, marker, mode, current)
        try:
            atomic_text(merge_path, merged)
            atomic_text(runtime_path, candidate)
            core_reload(api, candidate)
            if set(normalized(api.routes(marker))) != set(wanted):
                raise ValueError("内核未加载预期白名单。")
        except Exception:
            if merge_path.read_text(encoding="utf-8-sig") == merged:
                atomic_text(merge_path, merge)
            if runtime_path.read_text(encoding="utf-8-sig") == candidate:
                atomic_text(runtime_path, original)
                core_reload(api, rollback)
            raise
        return wanted
