"""Load static specialist prompts from the backend package."""
from functools import lru_cache
from pathlib import Path

@lru_cache(maxsize=16)
def _read(name):
    return (Path(__file__).with_name("prompts") / (name + ".txt")).read_text(encoding="utf-8")

def prompt(name, **fields):
    template = _read(name)
    return template.format(**fields) if fields else template
