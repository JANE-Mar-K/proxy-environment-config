import os
from pathlib import Path
import sys


root = Path(__file__).resolve().parent
os.environ["CLASH_ENV_AGENT"] = str(root)
sys.path.insert(0, str(root / "src"))
from agent.config import load_settings
from agent.hud import launch
from agent.obs.sampler import Sampler

sampler = Sampler(load_settings())
launch(sampler, sampler.store, alpha=0.92, detailed=True)
