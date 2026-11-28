"""Manage only this user's Chrome proxy and its two UDP fallback settings."""
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import winreg


STATE = Path(os.environ["LOCALAPPDATA"]) / "ClashEnvironment"
KEY = r"Software\Policies\Google\Chrome"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
BACKUP = STATE / "chrome-policy-original.json"


def settings():
    port = json.loads((STATE / "bundle" / "policy.json").read_text(encoding="utf-8"))["relay"]
    return {
        "ProxySettings": [json.dumps({"ProxyMode": "fixed_servers", "ProxyServer": f"http://127.0.0.1:{port}"}, separators=(",", ":")), winreg.REG_SZ],
        "QuicAllowed": [0, winreg.REG_DWORD],
        "WebRtcIPHandling": ["disable_non_proxied_udp", winreg.REG_SZ],
    }


def read_policy(root, names):
    found = {}
    try:
        with winreg.OpenKey(root, KEY) as key:
            for name in names:
                try:
                    found[name] = list(winreg.QueryValueEx(key, name))
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        pass
    return found


def restore():
    if not BACKUP.exists():
        raise ValueError("No captured Chrome settings")
    before = json.loads(BACKUP.read_text(encoding="utf-8"))
    desired = settings()
    current = read_policy(winreg.HKEY_CURRENT_USER, desired)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        for name, value in desired.items():
            if current.get(name) != value:
                continue
            if name in before:
                winreg.SetValueEx(key, name, 0, before[name][1], before[name][0])
            else:
                winreg.DeleteValue(key, name)
    print("Managed Chrome settings restored.")


def verify_browser():
    if not CHROME.is_file():
        raise ValueError("Chrome is not installed at the captured path")
    with TemporaryDirectory(prefix="chrome-environment-proof-") as folder:
        root = Path(folder)
        log = root / "netlog.json"
        result = subprocess.run([
            str(CHROME), "--headless=new", f"--user-data-dir={root / 'profile'}",
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            "--disable-component-update", "--disable-sync", "--disable-extensions",
            f"--log-net-log={log}", "--dump-dom", "https://www.cloudflare.com/cdn-cgi/trace",
        ], timeout=26, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if not log.is_file():
            raise ValueError("Chrome did not produce an isolated network log")
        trace = log.read_text(encoding="utf-8", errors="strict")
        port = json.loads((STATE / "bundle" / "policy.json").read_text(encoding="utf-8"))["relay"]
        if not re.search(rf'"(?:[^"\\]*127\.0\.0\.1:{port})(?:[^"\\]*)"', trace):
            raise ValueError("Chrome did not use the installed local proxy")
        if b"net::ERR_" in result.stderr:
            raise ValueError("Chrome selected the local proxy but the validation request failed")
        print("Independent Chrome profile used the managed local proxy.")


def configure():
    desired = settings()
    conflicts = set(desired) | {"ProxyMode", "ProxyServer", "ProxyPacUrl", "ProxyBypassList"}
    machine = read_policy(winreg.HKEY_LOCAL_MACHINE, conflicts)
    original = read_policy(winreg.HKEY_CURRENT_USER, conflicts)
    if machine or any(name not in desired or value != desired[name] for name, value in original.items()):
        raise ValueError("Existing Chrome policies conflict with the proposed settings")
    if original == desired:
        return
    if not BACKUP.exists():
        with BACKUP.open("x", encoding="utf-8") as file:
            json.dump(original, file)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
        for name, (value, kind) in desired.items():
            winreg.SetValueEx(key, name, 0, kind, value)
    if read_policy(winreg.HKEY_CURRENT_USER, desired) != desired:
        raise ValueError("Windows did not retain the Chrome proxy settings")


class ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


def elevate(action):
    command = subprocess.list2cmdline(["-B", str(Path(__file__).resolve()), action])
    info = ShellExecuteInfo(
        cbSize=ctypes.sizeof(ShellExecuteInfo), fMask=0x40, lpVerb="runas",
        lpFile=sys.executable, lpParameters=command, lpDirectory=str(STATE), nShow=0,
    )
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = wintypes.BOOL
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    if not info.hProcess:
        raise ValueError("Windows did not return an administrator operation handle.")
    try:
        if kernel.WaitForSingleObject(info.hProcess, 100_000) != 0:
            raise ValueError("The administrator operation did not finish in time.")
        code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code)) or code.value:
            raise ValueError("The administrator operation returned a failure.")
    finally:
        kernel.CloseHandle(info.hProcess)


def enable():
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise ValueError("Open the regular desktop shortcut. Chrome verification runs as the standard user.")
    if read_policy(winreg.HKEY_CURRENT_USER, settings()) != settings():
        elevate("configure")
    try:
        verify_browser()
    except Exception:
        print("Browser verification failed. Windows may ask for approval to restore the previous settings.")
        elevate("restore")
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("enable", "configure", "verify", "restore"))
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--pause", action="store_true")
    args = parser.parse_args()
    code = 0
    try:
        {"enable": enable, "configure": configure, "verify": verify_browser, "restore": restore}[args.action]()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        code = 1
        if args.receipt:
            args.receipt.write_text(json.dumps({"ok": False, "message": str(error)}, ensure_ascii=False), encoding="utf-8")
        print(str(error), file=sys.stderr)
    if not code and args.receipt:
        args.receipt.write_text(json.dumps({"ok": True}), encoding="utf-8")
    if args.pause and sys.stdin.isatty():
        try:
            input("按 Enter 关闭窗口。")
        except (EOFError, KeyboardInterrupt):
            pass
    sys.exit(code)
