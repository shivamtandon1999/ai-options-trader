"""
Single entry point for reading config.yaml.

    from config import CONFIG
    print(CONFIG.llm.model)
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import yaml

CONFIG_PATH = Path(__file__).parent / "config.yaml"


def _to_namespace(value):
    if isinstance(value, dict):
        return SimpleNamespace(**{k: _to_namespace(v) for k, v in value.items()})
    if isinstance(value, list):
        return [_to_namespace(v) for v in value]
    return value


def load_config(path: Path = CONFIG_PATH) -> SimpleNamespace:
    with open(path, "r") as f:
        raw = yaml.safe_load(f)
    return _to_namespace(raw)


CONFIG = load_config()

if __name__ == "__main__":
    print("Loaded config from:", CONFIG_PATH)
    print("LLM model:", CONFIG.llm.model)
    print("LLM host: ", CONFIG.llm.host)
