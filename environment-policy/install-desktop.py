"""Install the desktop companion while retaining local model and observation data."""
import argparse
import os
from pathlib import Path
import shutil


HERE = Path(__file__).resolve().parent


def install(agent, state):
    source = agent / "src" / "agent"
    source.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    shipped = HERE / "monitor" / "src" / "agent"
    maintained = {"obs/external.py", "obs/rules.py", "obs/sampler.py", "obs/store.py"}
    for module in shipped.rglob("*.py"):
        relative = module.relative_to(shipped)
        target = source / relative
        if not target.exists() or relative.as_posix() in maintained:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(module, target)
    for name in ("hud.py", "hud_environment.py", "hud_style.py"):
        shutil.copyfile(HERE / name, source / name)
    for name in ("desktop_backend.py", "desktop_models.py", "browser_probe.py", "chrome-policy.py",
                 "global_whitelist.py", "startup_recovery.py"):
        shutil.copyfile(HERE / name, state / name)
    for name in ("na-hud.pyw", "na-monitor.pyw", "verge-hud.bat"):
        shutil.copyfile(HERE / name, agent / name)
    config = agent / "config" / "models.toml"
    if not config.exists():
        config.parent.mkdir(exist_ok=True)
        shutil.copyfile(HERE / "monitor" / "models.example.toml", config)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", type=Path, default=Path(r"D:\VPN\network-agent"))
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("The desktop companion requires Windows.")
    install(args.agent, Path(os.environ["LOCALAPPDATA"]) / "ClashEnvironment")
    print(f"Verge Startup Script: {args.agent / 'verge-hud.bat'}")
