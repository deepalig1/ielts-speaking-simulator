"""Light, rule-based feedback for Part 3 discussion answers (reported, not scored).

A good Part 3 answer gives an opinion, a reason and an example. The tool checks only
whether the answer contains signs of a reason and an example, and how long it is.
"""
from __future__ import annotations

import re

from . import rubric, rules

REASON_WORDS = ["because", "since", "so", "therefore", "that's why", "that is why",
                "the reason", "due to", "as a result", "which means", "this means"]
EXAMPLE_WORDS = ["for example", "for instance", "such as", "like when", "in my country",
                 "in my experience", "when i", "my friend", "my family", "i remember"]
OTHER_VIEW_WORDS = ["however", "on the other hand", "but", "although", "some people",
                    "others", "whereas", "while"]


def _has_any(text: str, phrases: list[str]) -> bool:
    low = " " + re.sub(r"\s+", " ", text.lower()) + " "
    return any(re.search(r"(?<![a-z'])" + re.escape(p) + r"(?![a-z'])", low) for p in phrases)


def analyze(question: str, text: str, duration_seconds: float | None = None) -> dict:
    n = len(rules.words(text))
    if n == 0:
        return {"question": question, "answered": False, "words": 0, "seconds": 0,
                "reason": False, "example": False, "other_view": False,
                "hint": "Not answered. In the exam, try to say at least two or three sentences."}
    seconds = duration_seconds if duration_seconds is not None else n / rubric.TYPED_WPM * 60
    reason = _has_any(text, REASON_WORDS)
    example = _has_any(text, EXAMPLE_WORDS)
    other_view = _has_any(text, OTHER_VIEW_WORDS)
    if n < 25:
        hint = "Try to say more: give your opinion, then a reason, then an example."
    elif not reason:
        hint = "What is the reason behind your opinion? Try to explain why."
    elif not example:
        hint = "Can you think of an example from your own life or your country?"
    elif not other_view:
        hint = "You gave a reason and an example. Could you also mention a different point of view?"
    else:
        hint = "You gave a reason, an example and another point of view. Keep this pattern."
    return {
        "question": question,
        "answered": True,
        "words": n,
        "seconds": round(seconds),
        "reason": reason,
        "example": example,
        "other_view": other_view,
        "hint": hint,
    }
