"""Start the local relay and make one guarded recovery attempt after login."""

import argparse
from datetime import datetime
import http.client
from importlib.util import module_from_spec, spec_from_file_location
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from time import monotonic, sleep, time


APP_ID = "io.github.clash-verge-rev.clash-verge-rev"
FAILURE = re.compile(r"(?m)^\[([^\]\r\n]+)\].*Starting Sidecar with Service unavailable: "
                     r"failed to generate runtime config, might need to restart application")

RESTART = r"""
$ErrorActionPreference = 'Stop'
$expected = $env:CLASH_STARTUP_EXE
$failure = [DateTimeOffset]::FromUnixTimeMilliseconds([long]$env:CLASH_STARTUP_FAILURE)
$app = @(Get-CimInstance Win32_Process -Filter "Name='clash-verge.exe'" |
    Where-Object { $_.ExecutablePath -eq $expected })
if ($app.Count -ne 1 -or $app[0].CreationDate.ToUniversalTime() -gt $failure.UtcDateTime) { exit 2 }
if ((Get-Service -Name clash_verge_service).Status -ne 'Running') { exit 2 }
if (Get-Process -Name 'verge-mihomo','verge-mihomo-alpha','mihomo' -ErrorAction SilentlyContinue) { exit 2 }
$current = Get-Process -Id $app[0].ProcessId -ErrorAction SilentlyContinue
if (-not $current -or $current.Path -ne $expected -or
    $current.StartTime.ToUniversalTime() -gt $failure.UtcDateTime) { exit 2 }
Stop-Process -Id $current.Id -ErrorAction Stop
if (-not $current.WaitForExit(8000)) { exit 3 }
exit 0
"""


def opted_in(path):
    try:
        settings = path.read_text(encoding="utf-8-sig")
    except OSError:
        return False
    return all(re.search(rf"(?m)^{key}:[ \t]*true[ \t]*$", settings)
               for key in ("enable_tun_mode", "enable_auto_launch"))


def recent_failure(logs, since):
    paths = [logs / "latest.log", *sorted(logs.glob("20*.log"), reverse=True)[:2]]
    result = None
    for path in paths:
        try:
            with path.open("rb") as log:
                log.seek(max(0, path.stat().st_size - 65536))
                text = log.read(65536).decode("utf-8", errors="replace")
        except OSError:
            continue
        for match in FAILURE.finditer(text):
            try:
                timestamp = datetime.fromisoformat(match[1]).timestamp()
            except ValueError:
                continue
            if since <= timestamp <= time() and (result is None or timestamp > result):
                result = timestamp
    return result


def relay_listens(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.35):
            return True
    except OSError:
        return False


def start_relay(state, app, port, *, recover=True):
    if relay_listens(port):
        return
    runner = Path(sys.executable).with_name("pythonw.exe")
    args = [str(runner), "-B", str(state / "chrome-bridge.py"), str(state / "bundle/policy.json"),
            str(app / "config.yaml")]
    if not recover:
        args.append("--skip-recovery")
    with (state / "bridge-startup.log").open("ab") as output:
        subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=output, stderr=output,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    until = monotonic() + 6
    while monotonic() < until and not relay_listens(port):
        sleep(0.2)
    if not relay_listens(port):
        raise OSError("Relay failed to listen")


def restart_verge(executable, failure):
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", RESTART],
        env=dict(os.environ, CLASH_STARTUP_EXE=str(executable), CLASH_STARTUP_FAILURE=str(int(failure * 1000))),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=20, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
    )
    if result.returncode:
        logging.info("Verge restart skipped or rejected by the process guard (%d)", result.returncode)
        return False
    subprocess.Popen([str(executable)], cwd=executable.parent, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    return True


def core_ready(controller, marker, tun_expected):
    try:
        return controller.ready(marker) and (
            not tun_expected or (controller.get("/configs").get("tun") or {}).get("enable") is True
        )
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return False


def watch(app, executable, controller, marker, verify_only):
    started = time()
    until = monotonic() + 155
    while monotonic() < until:
        expected = opted_in(app / "verge.yaml")
        if core_ready(controller, marker, expected):
            logging.info("Managed Verge core is ready")
            return True
        if verify_only or not expected:
            return False
        failure = recent_failure(app / "logs", started - 30)
        if failure and executable.is_file():
            # A stale boot log cannot authorize stopping a newer Verge process.
            if restart_verge(executable, failure):
                logging.info("Retried stock Verge after its startup configuration error")
                for _ in range(30):
                    sleep(2)
                    if core_ready(controller, marker, expected):
                        logging.info("Managed Verge core recovered")
                        return True
            return False
        sleep(3)
    logging.warning("Core not ready; no matching startup error in the logon window")
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verge", type=Path)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--agent", type=Path, help="Launch the installed HUD and sampler at login.")
    parser.add_argument("--skip-monitor", action="store_true")
    args = parser.parse_args()
    state = Path(os.environ["LOCALAPPDATA"]) / "ClashEnvironment"
    app = Path(os.environ["APPDATA"]) / APP_ID
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[RotatingFileHandler(state / "startup-recovery.log", maxBytes=32768, backupCount=1,
                                      encoding="utf-8")],
    )
    try:
        policy = json.loads((state / "bundle/policy.json").read_text(encoding="utf-8"))
        spec = spec_from_file_location("chrome_bridge", state / "chrome-bridge.py")
        bridge = module_from_spec(spec)
        spec.loader.exec_module(bridge)
        controller = bridge.Controller(app / "config.yaml")
        if not args.verify_only:
            try:
                start_relay(state, app, policy["relay"])
            except OSError as error:
                logging.error("Relay startup failed (%s)", type(error).__name__)
            if args.agent:
                settings = (app / "verge.yaml").read_text(encoding="utf-8-sig")
                if not re.search(r"(?m)^enable_auto_launch:[ \t]*true\s*$", settings):
                    subprocess.Popen([str(args.verge)], cwd=args.verge.parent, close_fds=True)
                runner = Path(sys.executable).with_name("pythonw.exe")
                scripts = ("na-hud.pyw",) if args.skip_monitor else ("na-monitor.pyw", "na-hud.pyw")
                for script in scripts:
                    subprocess.Popen([str(runner), "-B", str(args.agent / script)],
                                     cwd=args.agent, close_fds=True)
        relay_ready = relay_listens(policy["relay"])
        verge_ready = watch(app, args.verge, controller, policy["marker"], args.verify_only)
        return 0 if relay_ready and verge_ready else 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        logging.error("Startup recovery could not finish (%s)", type(error).__name__)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
