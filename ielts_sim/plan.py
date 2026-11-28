"""The study plan: a 1-, 2- or 3-week schedule of one card per session.

Session 1 is a diagnostic Exam-mode attempt (baseline). The last session is a final
Exam-mode attempt on a new card from the same theme, so the two can be compared. The
sessions in between rotate the other cards: the learner's weakest themes come up more
often, the same card never returns within three sessions, and when a card returns it is
practised in whatever harder mode the learner has unlocked by then (spaced retrieval).
"""
from __future__ import annotations

import random
from datetime import datetime, timezone

from . import cards

UNLOCK_AFTER = 2
MODES = ["Build", "Timed", "Exam"]
GROUPS = {"full": "Full simulator", "comparison": "Comparison group (cards and timers only)"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_schedule(weeks: int, weak_themes: list[str], seed: int) -> list[dict]:
    rng = random.Random(seed)
    all_cards = cards.all_cards()
    themes = [t["id"] for t in cards.themes()]
    weak = [t for t in weak_themes if t in themes] or [rng.choice(themes)]

    # Baseline and final: two different cards from the first weak theme.
    pair = [c["id"] for c in all_cards if c["theme"] == weak[0]]
    rng.shuffle(pair)
    baseline_card, final_card = pair[0], pair[1]
    pool = [c for c in all_cards if c["id"] not in (baseline_card, final_card)]
    weight = {c["id"]: (2.0 if c["theme"] in weak else 1.0) for c in pool}

    n_sessions = 7 * weeks
    schedule = [{"session": 1, "kind": "baseline", "card": baseline_card}]
    last_used = {c["id"]: -99 for c in pool}
    prev_theme = None
    for s in range(2, n_sessions):
        best, best_score = None, None
        for c in pool:
            gap = s - last_used[c["id"]]
            if gap <= 3:
                continue
            score = min(gap, 10) * weight[c["id"]] + (0 if c["theme"] != prev_theme else -3)
            score += rng.random() * 0.5
            if best_score is None or score > best_score:
                best, best_score = c, score
        last_used[best["id"]] = s
        prev_theme = best["theme"]
        schedule.append({"session": s, "kind": "practice", "card": best["id"]})
    schedule.append({"session": n_sessions, "kind": "final", "card": final_card})
    return schedule


def tour_schedule() -> list[dict]:
    """A short path for peers and TAs: baseline, one practice session, final."""
    return [
        {"session": 1, "kind": "baseline", "card": "L1"},
        {"session": 2, "kind": "practice", "card": "P1"},
        {"session": 3, "kind": "final", "card": "L2"},
    ]


def new_profile(lid: str, nickname: str, weeks: int, weak_themes: list[str], group: str,
                consent: bool, tour: bool = False) -> dict:
    seed = int(lid[:8], 16) if not tour else 7
    return {
        "id": lid,
        "nickname": nickname.strip(),
        "created": now_iso(),
        "group": group,
        "weeks": weeks,
        "weak_themes": weak_themes,
        "consent": consent,
        "tour": tour,
        "schedule": tour_schedule() if tour else build_schedule(weeks, weak_themes, seed),
        "done": {},          # session number (str) -> attempt index
        "attempts": [],
        "reflection": "",
    }


def next_session(profile: dict) -> dict | None:
    for s in profile["schedule"]:
        if str(s["session"]) not in profile["done"]:
            return s
    return None


def full_coverage_count(attempts: list[dict], mode: str) -> int:
    return sum(1 for a in attempts if a.get("mode") == mode and a.get("kind") != "baseline"
               and a.get("covered") == a.get("n_points", 4))


def unlocked(profile: dict | None, attempts: list[dict], mode: str, unlock_all: bool = False) -> bool:
    if unlock_all or (profile and profile.get("tour")) or mode == "Build":
        return True
    if mode == "Timed":
        return full_coverage_count(attempts, "Build") >= UNLOCK_AFTER
    return full_coverage_count(attempts, "Timed") >= UNLOCK_AFTER


def session_mode(profile: dict, session: dict, unlock_all: bool = False) -> str:
    """Baseline and final are Exam mode. Practice sessions use the hardest unlocked mode,
    so a card that returns later is practised with less support. The comparison group
    always practises with exam timing and no template."""
    if session["kind"] in ("baseline", "final"):
        return "Exam"
    if profile.get("group") == "comparison":
        return "Timed"
    if profile.get("tour"):
        return "Build"
    attempts = profile["attempts"]
    if unlocked(profile, attempts, "Exam", unlock_all):
        return "Exam"
    if unlocked(profile, attempts, "Timed", unlock_all):
        return "Timed"
    return "Build"


def attempt_summary(fb: dict, mode: str, kind: str, session: int | None, store_text: bool) -> dict:
    """What is saved for each attempt: results only. When the learner agreed to the study,
    also the answer text for the baseline and final attempts (needed for blind scoring) and
    the hints shown after every attempt."""
    meta = fb.get("answer_meta", {}) or {}
    out = {
        "ts": now_iso(),
        "card": fb["card_id"],
        "mode": mode,
        "kind": kind,
        "session": session,
        "input": meta.get("input", "typed"),
        "levels": fb["levels"],
        "covered": sum(p["covered"] for p in fb["points"]),
        "developed": sum(p["developed"] for p in fb["points"]),
        "n_points": len(fb["points"]),
        "seconds": fb["metrics"]["length"]["seconds"],
        "words": fb["metrics"]["length"]["word_count"],
        "linking": fb["metrics"]["linking"]["n_devices"],
        "self_rating": fb.get("self_rating"),
    }
    if fb.get("part3"):
        out["part3"] = [{k: r[k] for k in ("answered", "reason", "example", "other_view", "words")}
                        for r in fb["part3"]]
    if store_text and kind in ("baseline", "final"):
        out["answer_text"] = fb.get("answer_text", "")
    if store_text:
        # The hints can quote the answer, so they are kept only with consent. They let the
        # learner look back at past feedback on the Progress page.
        out["hints"] = list(fb.get("hints") or [])
    return out


def calibration(attempts: list[dict]) -> tuple[int, int]:
    """How often the learner's self-rating matched the tool (coverage and linking)."""
    match = total = 0
    for a in attempts:
        r = a.get("self_rating")
        if not r:
            continue
        tool_cov = a["covered"] == a["n_points"]
        tool_link = a["levels"].get("C") == 3
        match += ((r["covered"] == "Yes") == tool_cov) + ((r["linked"] == "Yes") == tool_link)
        total += 2
    return match, total


def baseline_final(profile: dict) -> tuple[dict | None, dict | None]:
    base = next((a for a in profile["attempts"] if a["kind"] == "baseline"), None)
    final = next((a for a in reversed(profile["attempts"]) if a["kind"] == "final"), None)
    return base, final
