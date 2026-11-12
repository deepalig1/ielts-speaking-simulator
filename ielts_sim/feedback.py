"""Combine rule-based and AI analysis into rubric levels and one to three hints."""
from __future__ import annotations

import re
from datetime import datetime, timezone

from . import llm, rubric, rules

# Hints that look like rewriting or a model answer are dropped.
_BANNED_HINT_PATTERNS = [
    r"\byou could say\b", r"\btry saying\b", r"\bsay something like\b", r"\bfor instance,? \"",
    r"\bhere is\b", r"\bhere's\b", r"\bbetter answer\b", r"\bmodel answer\b", r"\brewrite\b",
    r"\bband\b", r"\bscore\b", r"\bpronunciation\b", r"\bgrammar\b", r"\bsuch as \"",
]
_QUOTE_RE = re.compile(r"[\"“']([^\"”']{1,400})[\"”']")


# AI hints that name no specific point or idea are replaced by a specific template hint
# (added after Milestone 1 peer feedback asked for hints specific enough to act on).
_VAGUE_HINT_PATTERNS = [
    r"connect your ideas", r"\bflow\b", r"more clearly", r"linking words",
    r"^can you (add|give) more details\??$", r"^what (specific )?details can you add\??$",
]


def hint_is_specific(hint: str) -> bool:
    low = hint.strip().lower()
    return not any(re.search(p, low) for p in _VAGUE_HINT_PATTERNS)


def _first_unlinked_pair(answer: str) -> tuple[str, str] | None:
    """Two neighbouring sentences where the second has no linking word."""
    sents = rules.split_sentences(answer)
    refers_back = re.compile(r"^(he|she|it|they|his|her|its|their|this|that|these|those|there)\b", re.I)
    for a, b in zip(sents, sents[1:]):
        # A sentence starting with "she", "it", "this"... already refers back to the one
        # before, so it is not a good example of an unconnected idea.
        if not rules.find_linkers(b) and not refers_back.match(b.strip()):
            return a, b
    return None


def _opening(sentence: str, n: int = 6) -> str:
    words = sentence.strip().rstrip(".!?").split()
    return " ".join(words[:n]) + ("…" if len(words) > n else "")


# --- Matching AI hints to card points ---------------------------------------------------
_QUESTION_WORDS = {"who", "what", "where", "when", "why", "how"}
_IRREGULAR = {"taught": "teach", "learnt": "learn", "learned": "learn", "thought": "think",
              "felt": "feel", "went": "go", "gave": "give", "made": "make", "met": "meet",
              "knew": "know", "known": "know", "did": "do", "done": "do"}
_SKIP = rules.STOPWORDS - _QUESTION_WORDS | {"you", "your", "explain", "describe", "say",
                                              "could", "can", "tell", "more", "detail", "details",
                                              "specific", "add", "example", "about", "point"}


def _stem(w: str) -> str:
    w = _IRREGULAR.get(w, w)
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)]
    return w


def _terms(text: str) -> tuple[set, set]:
    ws = [w for w in re.findall(r"[a-z']+", text.lower())]
    q = {w for w in ws if w in _QUESTION_WORDS}
    c = {_stem(w) for w in ws if w not in _SKIP and w not in _QUESTION_WORDS and len(w) > 2}
    return c, q


def hint_target(hint: str, card: dict) -> str | None:
    """The card point a hint is about, or None if it names no point clearly.

    Content words must overlap; a shared question word (how, why...) breaks ties.
    """
    hc, hq = _terms(hint)
    scores = {}
    for p in card["points"]:
        pc, pq = _terms(p["text"])
        content = len(hc & pc)
        scores[p["id"]] = 2 * content + len(hq & pq) if content else 0
    best = max(scores.values(), default=0)
    winners = [pid for pid, sc in scores.items() if sc == best]
    return winners[0] if best > 0 and len(winners) == 1 else None


def hint_is_safe(hint: str) -> bool:
    h = hint.strip()
    if not h or len(h.split()) > 35:
        return False
    low = h.lower()
    if any(re.search(p, low) for p in _BANNED_HINT_PATTERNS):
        return False
    # Quoting more than 8 words suggests supplied wording.
    if any(len(q.split()) > 8 for q in _QUOTE_RE.findall(h)):
        return False
    return True


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _linking_detail(n_devices: int, n_functions: int) -> str:
    return (f"{_plural(n_devices, 'different linking word')} across "
            f"{_plural(n_functions, 'type')}")


def _template_hint(code: str, ctx: dict) -> str:
    if code == "A":
        target = ctx.get("target")
        if target:
            return (f"You covered {ctx['n_covered']} of the {ctx['n_points']} points. Look at the "
                    f"point “{target}”. What could you say about it?")
        return "Check the card again. Is there any point you mentioned only in passing?"
    if code == "B":
        target = f"“{ctx['target']}”" if ctx.get("target") else "one point you only named"
        return f"Choose {target}. What is one detail, reason or short example you could add?"
    if code == "C":
        pair = ctx.get("unlinked_pair")
        if pair:
            return (f"Look at “{_opening(pair[0])}” and “{_opening(pair[1])}”. How are these "
                    f"two ideas connected: a cause, a result, a contrast or a time order?")
        return ("Some ideas read like a list. How could you connect one idea to the next, "
                "by showing a cause, a result or a contrast?")
    if code == "D":
        missing_fns = [f.replace("_", "/") for f in ["contrast", "cause_result", "sequence", "example"]
                       if f not in ctx["linking_functions"]]
        fn_text = " or ".join(missing_fns[:2]) if missing_fns else "a different relationship"
        return (f"You used {_plural(ctx['n_devices'], 'different linking word')}. Which words "
                f"could you use to show {fn_text} next time?")
    if code == "E":
        secs = ctx["seconds"]
        length = f"{secs // 60}:{secs % 60:02d}" if ctx.get("spoken") else f"about {secs} seconds"
        target = f"“{ctx['target']}”" if ctx.get("target") else "one of your points"
        return (f"Your answer was {length} long. What more could you say about {target} "
                f"to get closer to two minutes?")
    return ""


def build_feedback(card: dict, answer: str, duration_seconds: float | None = None,
                   llm_config: dict | None = None, ai_result: dict | None = None,
                   use_ai: bool = True) -> dict:
    """Analyze one attempt.

    ai_result can be passed directly (used by tests and the accuracy check cache);
    otherwise the LLM is called when use_ai is True and a key is configured.
    """
    metrics = rules.analyze(answer, duration_seconds)
    ai_error = None
    if ai_result is None and use_ai:
        ai_result, ai_error = llm.analyze(card, answer, llm_config or {})
    source = "ai" if ai_result else "rules"

    rule_org_level = rules.fallback_organization(answer)
    if ai_result:
        points = ai_result["points"]
        # The AI judges organization, but cannot rate it above what the answer's actual
        # linking supports (added after the Milestone 1 accuracy check showed the AI
        # calling lists of short, unconnected sentences "linked").
        org_level = min(rubric.level_organization_from_ai(ai_result["organization"],
                                                          ai_result["sequence_logical"]),
                        rule_org_level)
    else:
        points = rules.fallback_points(card, answer)
        org_level = rule_org_level

    point_text = {p["id"]: p["text"] for p in card["points"]}
    n_points = len(card["points"])
    n_covered = sum(p["covered"] for p in points)
    n_developed = sum(p["developed"] for p in points)

    levels = {
        "A": rubric.level_coverage(n_covered, n_points),
        "B": rubric.level_development(n_developed, n_covered),
        "C": org_level,
        "D": metrics["linking"]["level"],
        "E": metrics["length"]["level"],
    }
    details = {
        "A": f"{n_covered} of {n_points} card points covered",
        "B": f"{n_developed} of {n_covered} covered points developed" if n_covered else "no points covered",
        "C": {3: "ideas mostly linked into one account", 2: "some ideas linked, parts read as a list",
              1: "ideas mostly listed as separate statements"}[org_level]
             + ("" if (not ai_result or ai_result["sequence_logical"]) else "; order hard to follow")
             + ("" if ai_result else " (estimated from linking words)"),
        "D": _linking_detail(metrics["linking"]["n_devices"], metrics["linking"]["n_functions"]),
        "E": f"about {metrics['length']['seconds']} s ({metrics['length']['word_count']} words, "
             f"{metrics['length']['seconds_source']})",
    }

    ctx = {
        "n_covered": n_covered,
        "n_points": n_points,
        "missing_points": [point_text[p["id"]] for p in points if not p["covered"]],
        "undeveloped_points": [point_text[p["id"]] for p in points if p["covered"] and not p["developed"]],
        "n_devices": metrics["linking"]["n_devices"],
        "linking_functions": metrics["linking"]["functions"],
        "seconds": metrics["length"]["seconds"],
        "spoken": duration_seconds is not None,
        "unlinked_pair": _first_unlinked_pair(answer),
    }

    # Hints: content first. A skipped card point always comes first, then undeveloped
    # points and organization, then linking variety and length.
    weak = [c for c in rubric.CRITERION_ORDER if levels[c] < 3]
    content = sorted([c for c in weak if c in {"A", "B", "C"}],
                     key=lambda c: rubric.CRITERION_ORDER.index(c))
    surface = sorted([c for c in weak if c in {"D", "E"}],
                     key=lambda c: (levels[c], rubric.CRITERION_ORDER.index(c)))
    weak = content + surface
    hints: list[str] = []
    raw_hints = (ai_result or {}).get("hints", [])
    ai_hints = [h for h in raw_hints if hint_is_safe(h) and hint_is_specific(h)]
    rejected_ai_hints = [h for h in raw_hints if h not in ai_hints]
    # An AI hint is used only if it is about a point that is actually weak: a missing
    # point for coverage, a mentioned-but-undeveloped point for development. Otherwise a
    # template hint names the weak point directly. No point is named twice.
    point_text = {p["id"]: p["text"] for p in card["points"]}
    missing_ids = {p["id"] for p in points if not p["covered"]}
    thin_ids = {p["id"] for p in points if p["covered"] and not p["developed"]}
    ctx["named_points"] = set()
    targeted = [(h, hint_target(h, card)) for h in ai_hints]

    def take_ai(allowed: set) -> str | None:
        for i, (h, pid) in enumerate(targeted):
            if pid in allowed and point_text[pid] not in ctx["named_points"]:
                targeted.pop(i)
                ctx["named_points"].add(point_text[pid])
                return h
        return None

    for c in weak:
        if len(hints) >= 3:
            break
        hint = None
        if c == "A":
            hint = take_ai(missing_ids)
        elif c == "B":
            hint = take_ai(thin_ids)
        if hint is None:
            # Template hint: pick the first weak point not already named by another hint.
            pool = {"A": ctx["missing_points"], "B": ctx["undeveloped_points"],
                    "E": ctx["undeveloped_points"] + ctx["missing_points"]}.get(c, [])
            fresh = [t for t in pool if t not in ctx["named_points"]]
            ctx["target"] = fresh[0] if fresh else None
            if ctx["target"]:
                ctx["named_points"].add(ctx["target"])
            hint = _template_hint(c, ctx)
        hints.append(hint)
    rejected_ai_hints += [h for h, _ in targeted]
    if not hints:
        hints.append("Every criterion is secure on this card. Try the same card again with "
                     "less time to plan, or move on to a new theme.")

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "card_id": card["id"],
        "source": source,
        "ai_error": ai_error,
        "levels": levels,
        "details": details,
        "points": [{**p, "text": point_text[p["id"]]} for p in points],
        "hints": hints[:3],
        "rejected_ai_hints": rejected_ai_hints,
        "metrics": metrics,
    }
