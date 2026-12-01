"""Install or update the Windows companion for an official Clash Verge installation."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox
import winreg


HERE = Path(__file__).resolve().parent
KIT = HERE / "environment-policy"
VENDOR = HERE / "vendor"
TITLE = "Clash 代理环境套件"
POWERSHELL = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
sys.path.insert(0, str(KIT))


def load_script(name):
    spec = spec_from_file_location(name, KIT / (name + ".py"))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def uninstall_paths():
    key_name = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(root, key_name, 0, winreg.KEY_READ | view) as key:
                    for index in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            with winreg.OpenKey(key, winreg.EnumKey(key, index)) as item:
                                name = winreg.QueryValueEx(item, "DisplayName")[0]
                                if name.lower().startswith("clash verge"):
                                    location = winreg.QueryValueEx(item, "InstallLocation")[0]
                                    if location:
                                        yield Path(location) / "clash-verge.exe"
                        except OSError:
                            pass
            except OSError:
                pass


def read_path(file):
    try:
        value = file.read_text(encoding="utf-8").strip()
        return Path(value) if value else None
    except FileNotFoundError:
        return None


def find_verge(state):
    common = (Path(os.environ["LOCALAPPDATA"]) / "Programs", Path(os.environ["ProgramFiles"]))
    candidates = [read_path(state / "verge-exe.txt"), Path(r"D:\VPN\ClashVerge\clash-verge.exe")]
    candidates.extend(base / "Clash Verge/clash-verge.exe" for base in common)
    candidates.extend(uninstall_paths())
    return next((path for path in candidates if path and path.is_file()), None)


def select_verge(state, parent):
    have = find_verge(state)
    if have:
        return have
    install = messagebox.askyesnocancel(
        TITLE, "没有自动找到 Clash Verge。\n\n选「是」安装随包附带的官方版本，"
        "选「否」手动选择已有的 clash-verge.exe。", parent=parent,
    )
    if install is None:
        return None
    if install:
        asset = json.loads((HERE / "dependencies.json").read_text(encoding="utf-8"))["verge"]
        file = VENDOR / asset["installFile"]
        with file.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != asset["sha256"]:
                raise ValueError("官方 Verge 安装器的完整性校验失败。")
        subprocess.run([str(file)], check=True)
        have = find_verge(state)
        if have:
            return have
    name = filedialog.askopenfilename(
        parent=parent, title="选择 clash-verge.exe", filetypes=[("Clash Verge", "clash-verge.exe")],
    )
    return Path(name) if name else None


def select_agent(state, app):
    saved = read_path(state / "agent-root.txt")
    if saved:
        return saved
    settings = (app / "verge.yaml").read_text(encoding="utf-8-sig")
    script = re.search(r"(?m)^startup_script:[ \t]*([^\r\n]+)", settings)
    if script:
        batch = Path(script[1].strip().strip("\"'"))
        if batch.name.lower() == "verge-hud.bat" and batch.is_file():
            return batch.parent
    legacy = Path(r"D:\VPN\network-agent")
    if (legacy / "na-hud.pyw").is_file():
        return legacy
    return state / "agent"


def has_legacy_monitor(agent):
    startup = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"
    try:
        script = (startup / "network-agent-daemon.vbs").read_text(encoding="ascii")
    except (FileNotFoundError, UnicodeError):
        return False
    return str(agent / "src").casefold() in script.casefold()


def wait_for_verge(host, verge, parent, fresh):
    subprocess.Popen([str(verge)], cwd=verge.parent)
    while True:
        try:
            api = host.controller()
            api.mode()
            if fresh:
                host.selected_node(api)
            return api
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            if not messagebox.askretrycancel(
                TITLE,
                "请在刚打开的 Verge 里导入并启用你的订阅，选一个能用的节点。\n\n"
                "在「设置」开启「外部控制器」，监听地址用 127.0.0.1:9097，"
                "API 密钥留在新电脑上。操作完点「重试」。",
                parent=parent,
            ):
                return None


SHORTCUTS = r"""
$ErrorActionPreference = 'Stop'
$shell = New-Object -ComObject WScript.Shell
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
$startup = [Environment]::GetFolderPath('Startup')
$shortcut = $shell.CreateShortcut((Join-Path $desktop 'Clash Environment.lnk'))
$shortcut.TargetPath = $env:CLASH_SETUP_PYTHONW
$shortcut.Arguments = '-B "{0}\na-hud.pyw"' -f $env:CLASH_SETUP_AGENT
$shortcut.WorkingDirectory = $env:CLASH_SETUP_AGENT
$shortcut.Save()
$shortcut = $shell.CreateShortcut((Join-Path $startup 'Clash-Environment-Bridge.lnk'))
$shortcut.TargetPath = $env:CLASH_SETUP_PYTHONW
$shortcut.Arguments = ('-B "{0}\startup_recovery.py" "{1}" --agent "{2}"' -f `
    $env:CLASH_SETUP_STATE,$env:CLASH_SETUP_VERGE,$env:CLASH_SETUP_AGENT) + $env:CLASH_SETUP_LEGACY
$shortcut.WorkingDirectory = $env:CLASH_SETUP_STATE
$shortcut.Save()
"""

STOP_COMPANIONS = r"""
$ErrorActionPreference = 'Stop'
$scripts = @('na-hud.pyw','na-monitor.pyw') | ForEach-Object { Join-Path $env:CLASH_SETUP_AGENT $_ }
foreach ($item in Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'") {
    foreach ($script in $scripts) {
        $quoted = '"' + $script + '"'
        $command = ([string]$item.CommandLine).TrimEnd()
        if ($command.EndsWith($quoted, 'OrdinalIgnoreCase') -or
            $command.EndsWith(' ' + $script, 'OrdinalIgnoreCase')) {
            $running = Get-Process -Id $item.ProcessId -ErrorAction SilentlyContinue
            if ($running) {
                Stop-Process -InputObject $running
                if (!$running.WaitForExit(8000)) { throw 'The running companion did not exit.' }
            }
        }
    }
}
"""


def install_companion(agent, state, verge):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    legacy = has_legacy_monitor(agent)
    env = dict(os.environ, CLASH_SETUP_AGENT=str(agent), CLASH_SETUP_STATE=str(state),
               CLASH_SETUP_PYTHONW=str(pythonw), CLASH_SETUP_VERGE=str(verge),
               CLASH_SETUP_LEGACY=" --skip-monitor" if legacy else "")
    shell = [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-Command"]
    subprocess.run([*shell, STOP_COMPANIONS], env=env, check=True)
    load_script("install-desktop").install(agent, state)
    (state / "verge-exe.txt").write_text(str(verge), encoding="utf-8")
    (state / "agent-root.txt").write_text(str(agent), encoding="utf-8")
    subprocess.run([*shell, SHORTCUTS], env=env, check=True)
    for script in (("na-hud.pyw",) if legacy else ("na-monitor.pyw", "na-hud.pyw")):
        subprocess.Popen([str(pythonw), "-B", str(agent / script)], cwd=agent, close_fds=True)


def deploy(parent):
    host = load_script("host-setup")
    recovery = load_script("startup_recovery")
    from browser_probe import chrome_path

    verge = select_verge(host.STATE, parent)
    if not verge:
        return
    host.CORE_EXE = verge.with_name("verge-mihomo.exe")
    if not host.CORE_EXE.is_file():
        raise ValueError("在所选 Verge 的安装目录找不到 verge-mihomo.exe。")
    os.environ["PATH"] = str(VENDOR / "node") + os.pathsep + os.environ["PATH"]
    fresh = not (host.STATE / "bundle/policy.json").is_file()
    api = wait_for_verge(host, verge, parent, fresh)
    if api is None:
        return
    if fresh:
        host.prepare()
    policy = host.data()
    ready = api.ready(policy["marker"])
    installed = host.STATE / "bundle/Script.js"
    if not ready and host.checksum(host.PROFILE) == host.checksum(installed):
        while not api.ready(policy["marker"]):
            if not messagebox.askretrycancel(
                TITLE, "策略文件已安装。请从托盘退出并重新打开 Clash Verge，再点「重试」。", parent=parent,
            ):
                return
        ready = True

    recovery.start_relay(host.STATE, host.CORE_HOME, policy["relay"], recover=ready)
    if ready:
        host.report()
    else:
        host.apply_stock()

    agent = select_agent(host.STATE, host.CORE_HOME)
    install_companion(agent, host.STATE, verge)
    chrome = load_script("chrome-policy")
    desired = chrome.settings()
    browser_status = "Chrome 代理策略已启用。"
    if chrome.read_policy(winreg.HKEY_CURRENT_USER, desired) != desired:
        browser_status = "以后再运行 Install.cmd，可以为普通 Chrome 启用保护。"
        if chrome_path().is_file() and messagebox.askyesno(
            TITLE, "是否启用普通 Chrome 的代理保护？\n\n"
            "启用后，Chrome 会使用这套本机转发。Windows 可能要求确认。", parent=parent,
        ):
            result = subprocess.run([sys.executable, "-B", str(host.STATE / "chrome-policy.py"), "enable"])
            if result.returncode:
                messagebox.showwarning(TITLE, "浮窗和转发已装好。Chrome 策略未通过验证，可查看窗口中的原因。", parent=parent)
                return
            browser_status = "Chrome 代理策略已通过验证。"
    messagebox.showinfo(TITLE, "部署完成。桌面上的 Clash Environment 会打开浮窗。\n\n"
                        + browser_status, parent=parent)


def main():
    root = tk.Tk()
    root.withdraw()
    try:
        if messagebox.askokcancel(TITLE, "安装或更新 Clash 代理环境套件。\n\n"
                                  "首次安装请准备自己的 Clash 订阅。", parent=root):
            deploy(root)
        return 0
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, subprocess.SubprocessError) as error:
        messagebox.showerror(TITLE, f"部署暂未完成。\n\n{error}", parent=root)
        return 1
    finally:
        root.destroy()


if __name__ == "__main__":
    raise SystemExit(main())
