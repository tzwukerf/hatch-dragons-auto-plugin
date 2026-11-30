"""
config.py - Shared hd_config.json loader.

    from config import load_config, save_config
    cfg = load_config()
"""
import json
import logging
import pathlib

_CONFIG_PATH = pathlib.Path(__file__).parent / "hd_config.json"

log = logging.getLogger("hd.config")


def load_config(path=None) -> dict:
    p = pathlib.Path(path) if path else _CONFIG_PATH
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("hd_config.json not found at %s - using defaults", p)
        return {}


def save_config(cfg: dict, path=None) -> None:
    p = pathlib.Path(path) if path else _CONFIG_PATH
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=4), encoding="utf-8")
    tmp.replace(p)
