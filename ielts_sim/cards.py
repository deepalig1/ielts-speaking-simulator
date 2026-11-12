import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data" / "task_cards.json"


@lru_cache(maxsize=1)
def load() -> dict:
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def all_cards() -> list[dict]:
    return load()["cards"]


def themes() -> list[dict]:
    return load()["themes"]


def get(card_id: str) -> dict:
    for c in all_cards():
        if c["id"] == card_id:
            return c
    raise KeyError(card_id)
