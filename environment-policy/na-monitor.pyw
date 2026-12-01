"""Keep the observation database up to date when the HUD is closed."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
import threading


root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "src"))
from agent.config import DATA_DIR, _ensure_dirs, load_settings
from agent.obs.sampler import Sampler


kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel.CreateMutexW.restype = wintypes.HANDLE
kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel.OpenProcess.restype = wintypes.HANDLE
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel.CloseHandle.argtypes = [wintypes.HANDLE]


def main():
    mutex = kernel.CreateMutexW(None, False, "Local\\ClashEnvironmentMonitor")
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if ctypes.get_last_error() == 183:
            return
        _ensure_dirs()
        pid_file = DATA_DIR / "daemon.pid"
        try:
            pid = int(pid_file.read_text(encoding="ascii"))
        except (FileNotFoundError, ValueError):
            pid = 0
        if pid:
            process = kernel.OpenProcess(0x100000, False, pid)
            if process:
                try:
                    if kernel.WaitForSingleObject(process, 0) == 258:
                        return
                finally:
                    kernel.CloseHandle(process)
        pid_file.write_text(str(os.getpid()), encoding="ascii")
        Sampler(load_settings()).start()
        threading.Event().wait()
    finally:
        kernel.CloseHandle(mutex)


if __name__ == "__main__":
    main()
