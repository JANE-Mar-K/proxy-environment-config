"""Windows 系统交互层。

设计要点：
- 所有外部进程都用「文件重定向」而非管道捕获输出，兼容性最好。
- 系统信息采集合并成一次 PowerShell 调用，返回 JSON，避免多次进程启动。
- 不使用 CIM/WMI（Get-NetAdapter / Get-NetRoute 等），改用 .NET + 注册表，权限要求更低。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

# 代理内核 / 客户端的识别关键词（小写匹配）
KERNEL_KEYWORDS = [
    "mihomo", "clash", "verge", "sing-box", "singbox", "v2ray", "xray",
    "hysteria", "tuic", "nekoray", "nekobox", "hiddify", "karing",
    "shadowrocket", "baokemeng", "banana", "protonvpn", "warp",
]

# 已知商业 VPN 客户端（会建 TUN，容易与 mihomo 抢路由）
TUN_CLIENT_KEYWORDS = ["baokemeng", "banana", "protonvpn", "verge", "mihomo",
                       "sing-box", "karing", "hiddify"]

# 厂商归并：同一个客户端的主程序/内核/服务必须算作一家
_VENDOR_MAP = [
    ("baokemeng", "baokemeng"),
    ("clashverge", "clashverge"),
    ("clash-verge", "clashverge"),
    ("verge-mihomo", "clashverge"),
    ("verge_mihomo", "clashverge"),
    ("mihomo-party", "mihomoparty"),
    ("nekoray", "nekoray"),
    ("nekobox", "nekoray"),
    ("hiddify", "hiddify"),
    ("karing", "karing"),
    ("sing-box", "singbox"),
    ("singbox", "singbox"),
    ("v2ray", "v2ray"),
    ("xray", "xray"),
    ("banana", "banana"),
    ("protonvpn", "proton"),
    ("香蕉", "banana"),
]


def find_powershell() -> str:
    for name in ("pwsh", "powershell"):
        p = shutil.which(name)
        if p:
            return p
    for guess in (
        r"C:\Program Files\PowerShell\7\pwsh.exe",
        r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
    ):
        if Path(guess).exists():
            return guess
    return "powershell.exe"


PS = find_powershell()


def run_file(cmd: list[str], timeout: int = 30, cwd: str | None = None) -> tuple[int, str, str]:
    """执行外部命令，通过临时文件收集输出。返回 (退出码, stdout, stderr)。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="na-run-"))
    o, e = tmpdir / "out.txt", tmpdir / "err.txt"
    try:
        with open(o, "wb") as fo, open(e, "wb") as fe:
            p = subprocess.Popen(
                cmd, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL, cwd=cwd,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            try:
                rc = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                rc = -1
        return (
            rc,
            o.read_text(encoding="utf-8", errors="replace"),
            e.read_text(encoding="utf-8", errors="replace"),
        )
    except FileNotFoundError as exc:
        return -2, "", str(exc)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def run_ps(script: str, timeout: int = 30) -> tuple[int, str, str]:
    """执行一段 PowerShell 脚本。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="na-ps-"))
    f = tmpdir / "s.ps1"
    f.write_text(script, encoding="utf-8-sig")
    try:
        return run_file(
            [PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(f)],
            timeout=timeout,
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- 采集脚本

_COLLECT_PS = r"""
param([string]$Out)
$ErrorActionPreference = 'SilentlyContinue'
$ProgressPreference = 'SilentlyContinue'
$r = [ordered]@{}

# ---- 身份与权限 ----
$wid = [Security.Principal.WindowsIdentity]::GetCurrent()
$wpr = New-Object Security.Principal.WindowsPrincipal($wid)
$r['admin']    = $wpr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
$r['user']     = $wid.Name
$r['time']     = (Get-Date).ToString('o')
$r['computer'] = $env:COMPUTERNAME

# ---- 网卡（仅 Up）----
$adapters = @()
foreach ($ni in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
  $st = [string]$ni.OperationalStatus
  if ($st -ne 'Up') { continue }
  $v4 = @(); $v6 = @(); $gw = @(); $dns = @()
  $props = $ni.GetIPProperties()
  foreach ($u in $props.UnicastAddresses) {
    $fam = [string]$u.Address.AddressFamily
    if ($fam -eq 'InterNetwork') { $v4 += $u.Address.IPAddressToString }
    elseif ($fam -eq 'InterNetworkV6' -and -not $u.Address.IsIPv6LinkLocal) { $v6 += $u.Address.IPAddressToString }
  }
  foreach ($g in $props.GatewayAddresses) { if ($g.Address) { $gw += $g.Address.IPAddressToString } }
  foreach ($d in $props.DnsAddresses)    { $dns += $d.IPAddressToString }
  $adapters += [ordered]@{
    name   = $ni.Name
    desc   = $ni.Description
    id     = $ni.Id
    status = $st
    type   = [string]$ni.NetworkInterfaceType
    speed  = [int64]$ni.Speed
    ipv4   = $v4
    ipv6   = $v6
    gateway= $gw
    dns    = $dns
  }
}
$r['adapters'] = $adapters

# ---- 注册表里的 DNS（能发现残留网卡配置）----
$gmap = @{}
$netroot = 'HKLM:\SYSTEM\CurrentControlSet\Control\Network\{4D36E972-E325-11CE-BFC1-08002BE10318}'
foreach ($k in (Get-ChildItem $netroot)) {
  $nm = (Get-ItemProperty (Join-Path $k.PSPath 'Connection')).Name
  if ($nm) { $gmap[$k.PSChildName] = $nm }
}
$regdns = @()
$ifbase = 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces'
foreach ($k in (Get-ChildItem $ifbase)) {
  $p = Get-ItemProperty $k.PSPath
  if ($p.NameServer -or $p.DhcpNameServer) {
    $g = $k.PSChildName
    $present = $false
    foreach ($ni in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
      if ($ni.Id -eq $g) { $present = $true; break }
    }
    $regdns += [ordered]@{
      guid     = $g
      name     = $(if ($gmap.ContainsKey($g)) { $gmap[$g] } else { '' })
      present  = $present
      static   = [string]$p.NameServer
      dhcp     = [string]$p.DhcpNameServer
    }
  }
}
$r['regdns'] = $regdns

# ---- IPv6 禁用状态 ----
$r['ipv6_disabled'] = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters').DisabledComponents

# ---- 防火墙 ----
$fw = [ordered]@{}
foreach ($p in 'DomainProfile','StandardProfile','PublicProfile') {
  $v = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\$p").EnableFirewall
  $fw[$p] = $v
}
# 是否已存在我们的规则组
$hasGroup = $false
try {
  $rules = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy\FirewallRules').PSObject.Properties
  foreach ($p in $rules) {
    if ($p.Value -is [string] -and $p.Value -match 'NetworkAgent-KillSwitch') { $hasGroup = $true; break }
  }
} catch {}
$fw['killswitch_rules'] = $hasGroup
$r['firewall'] = $fw

# ---- 相关进程 ----
$kw = @('mihomo','clash','verge','sing-box','v2ray','xray','hysteria','tuic','nekoray','nekobox','hiddify','karing','baokemeng','banana','protonvpn','warp','wintun')
$procs = @()
foreach ($p in (Get-Process)) {
  $n = $p.ProcessName.ToLower()
  $hit = $false
  foreach ($k in $kw) { if ($n -like "*$k*") { $hit = $true; break } }
  if (-not $hit) { continue }
  $path = ''
  try { $path = $p.Path } catch {}
  $procs += [ordered]@{
    pid = $p.Id; name = $p.ProcessName; path = $path
    mb = [int]($p.WorkingSet64 / 1MB)
    start = $(if ($p.StartTime) { $p.StartTime.ToString('o') } else { '' })
  }
}
$r['processes'] = $procs

# ---- 服务 ----
$svcs = @()
foreach ($s in (Get-Service)) {
  if ($s.Name -match 'mihomo|clash|verge|baokemeng|singbox|sing-box|v2ray') {
    $svcs += [ordered]@{ name = $s.Name; status = [string]$s.Status; display = $s.DisplayName }
  }
}
$r['services'] = $svcs

$json = $r | ConvertTo-Json -Depth 8 -Compress
[System.IO.File]::WriteAllText($Out, $json, (New-Object System.Text.UTF8Encoding($false)))
"""


def collect_system(timeout: int = 40) -> dict:
    """一次性采集系统网络相关状态。失败时返回带 error 字段的空结构。"""
    tmpdir = Path(tempfile.mkdtemp(prefix="na-sys-"))
    out = tmpdir / "sys.json"
    ps = tmpdir / "collect.ps1"
    ps.write_text(_COLLECT_PS, encoding="utf-8-sig")
    try:
        rc, so, se = run_file(
            [PS, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(ps), "-Out", str(out)],
            timeout=timeout,
        )
        if not out.exists():
            return {"error": f"采集失败 rc={rc} {se[:300]}"}
        return json.loads(out.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- 便捷判断

def is_kernel_process(p: dict) -> bool:
    n = (p.get("name") or "").lower()
    path = (p.get("path") or "").lower()
    blob = n + " " + path
    return any(k in blob for k in KERNEL_KEYWORDS)


def is_tun_client(p: dict) -> bool:
    blob = ((p.get("name") or "") + " " + (p.get("path") or "")).lower()
    return any(k in blob for k in TUN_CLIENT_KEYWORDS)


_SUFFIXES = ("helper", "service", "healthd", "server", "daemon", "core", "agent",
             "client", "tray", "gui", "app", "svc", "up")


def client_family(p: dict) -> str:
    """把同一个客户端的多进程归为一族。

    优先按厂商关键词识别 —— 因为同一客户端的进程名差异很大
    （BaoKeMeng / BaoKeMengCore / BaoKeMengHelperService，
      clash-verge / clash-verge-service / verge-mihomo），
    按名字去掉后缀是归并不了的。
    """
    path = (p.get("path") or "").strip().lower()
    name = (p.get("name") or "").strip().lower()
    blob = name + " " + path

    for token, fam in _VENDOR_MAP:
        if token in blob:
            return fam

    base = Path(path).parent.name.lower() if path else name
    changed = True
    while changed:
        changed = False
        for suf in _SUFFIXES:
            if base.endswith(suf) and len(base) > len(suf) + 2:
                base = base[: -len(suf)]
                changed = True
    return base


def normalize_dns(values: list[str]) -> list[str]:
    """去掉链路本地 IPv6、去重，保持顺序。"""
    out: list[str] = []
    for v in values or []:
        v = (v or "").strip()
        if not v:
            continue
        low = v.lower()
        if low.startswith("fe80") or low.startswith("::1"):
            continue
        if v not in out:
            out.append(v)
    return out


def find_tun_adapters(sysinfo: dict) -> list[dict]:
    """找出疑似代理虚拟网卡的适配器。

    判据：名字/描述含关键词，或地址落在常用 fake-ip 网段 198.18.0.0/15。
    """
    out = []
    for a in sysinfo.get("adapters", []):
        blob = ((a.get("name") or "") + " " + (a.get("desc") or "")).lower()
        by_name = any(k in blob for k in ("mihomo", "clash", "verge", "sing-box", "wintun", "tun", "tap", "baokemeng", "tailscale", "warp"))
        by_ip = any(ip.startswith("198.18.") or ip.startswith("198.19.") for ip in a.get("ipv4", []))
        if by_name or by_ip:
            out.append(a)
    return out
