"""Rule-based analysis of a typed answer or transcript.

spaCy (en_core_web_sm) is used for sentence complexity and tense variety when it is
installed; otherwise lightweight regex heuristics are used so the app still runs.
"""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache

from . import rubric

# --- Linking devices, grouped by function ("and" deliberately excluded) -----------------
LINKERS = {
    "addition": ["also", "as well as", "in addition", "moreover", "furthermore", "besides",
                 "not only", "on top of that", "what's more"],
    "contrast": ["but", "however", "although", "though", "even though", "whereas", "while",
                 "on the other hand", "instead", "despite", "in spite of", "yet", "actually",
                 "in contrast", "nevertheless"],
    "cause_result": ["because", "since", "so", "therefore", "as a result", "that's why",
                     "which is why", "due to", "because of", "this meant",
                     "that meant", "consequently", "thanks to"],
    "sequence": ["first of all", "firstly", "secondly", "at first", "then", "after that", "afterwards",
                 "later", "finally", "eventually", "in the end", "before", "after", "when",
                 "once", "until", "meanwhile", "at that time", "these days", "nowadays"],
    "example": ["for example", "for instance", "such as", "like when", "in particular",
                "especially"],
    "summary": ["overall", "all in all", "in short", "to sum up", "in general", "basically",
                "that is why", "so in the end", "looking back"],
}

STOPWORDS = set("""
a about above after again against all am an and any are as at be because been before being
below between both but by can could did do does doing down during each few for from further
had has have having he her here hers herself him himself his how i if in into is it its
itself just me more most my myself no nor not now of off on once only or other our ours
ourselves out over own same she should so some such than that the their theirs them
themselves then there these they this those through to too under until up very was we were
what when where which while who whom why will with would you your yours yourself yourselves
also really very lot lots thing things like get got go went one ve ll re d s t m don didn
""".split())

SUBORDINATORS = ["because", "although", "though", "even though", "when", "while", "whereas",
                 "which", "who", "whose", "where", "that", "if", "unless", "since", "after",
                 "before", "until", "so that", "as soon as", "whenever"]

IRREGULAR_PAST = set("""was were had did went came saw took gave made said told thought felt knew
got found left began became brought bought taught caught kept met paid ran sat spoke stood
understood wrote won lost spent sent built heard held led meant put read set grew drove ate
""".split())


@lru_cache(maxsize=1)
def _load_spacy():
    try:
        import spacy  # type: ignore
        return spacy.load("en_core_web_sm")
    except Exception:
        return None


def spacy_available() -> bool:
    return _load_spacy() is not None


def split_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", text) if p.strip()]
    # Unpunctuated answers: fall back to roughly clause-sized chunks of ~18 words.
    if len(parts) == 1 and len(parts[0].split()) > 40:
        words = parts[0].split()
        parts = [" ".join(words[i:i + 18]) for i in range(0, len(words), 18)]
    return parts


def words(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z]+(?:'[a-zA-Z]+)?", text.lower())


def _phrase_regex(phrase: str) -> re.Pattern:
    return re.compile(r"(?<![a-z'])" + re.escape(phrase) + r"(?![a-z'])")


_LINKER_PATTERNS = [(fn, ph, _phrase_regex(ph)) for fn, phs in LINKERS.items() for ph in phs]


def find_linkers(text: str) -> list[tuple[str, str]]:
    """Return (function, device) pairs found in text, preferring longer phrases."""
    low = text.lower()
    taken = [False] * len(low)
    found = []
    for fn, ph, pat in sorted(_LINKER_PATTERNS, key=lambda x: -len(x[1])):
        for m in pat.finditer(low):
            if any(taken[m.start():m.end()]):
                continue
            for i in range(m.start(), m.end()):
                taken[i] = True
            found.append((fn, ph))
    return found


def linking_summary(text: str) -> dict:
    found = find_linkers(text)
    devices = sorted({ph for _, ph in found})
    functions = sorted({fn for fn, _ in found})
    return {
        "devices": devices,
        "functions": functions,
        "n_devices": len(devices),
        "n_functions": len(functions),
        "level": rubric.level_linking(len(devices), len(functions)),
    }


def vocabulary_summary(text: str) -> dict:
    content = [w for w in words(text) if w not in STOPWORDS and len(w) > 2]
    counts = Counter(content)
    repeated = [w for w, c in counts.most_common() if c >= 3]
    return {
        "content_words": len(content),
        "different_content_words": len(counts),
        "repeated_words": repeated[:8],
    }


def _complexity_regex(sentences: list[str]) -> int:
    n = 0
    for s in sentences:
        low = s.lower()
        if any(_phrase_regex(sub).search(low) for sub in SUBORDINATORS):
            n += 1
    return n


def _tenses_regex(text: str) -> list[str]:
    low = text.lower()
    w = words(low)
    tenses = set()
    if re.search(r"\b(will|won't|'ll)\s+\w+|\bgoing to\s+\w+", low):
        tenses.add("future")
    if re.search(r"\b(have|has|'ve|'s)\s+(been|\w+ed|done|gone|seen|taught|learnt|known|had|made|become)\b", low):
        tenses.add("present perfect")
    if re.search(r"\b(had|'d)\s+(been|\w+ed|done|gone|seen|taught|learnt|known|had|made|become)\b", low):
        tenses.add("past perfect")
    if re.search(r"\b(am|is|are|'m|'re)\s+\w+ing\b", low):
        tenses.add("present continuous")
    if re.search(r"\b(was|were)\s+\w+ing\b", low):
        tenses.add("past continuous")
    if re.search(r"\bused to\b", low):
        tenses.add("used to")
    if re.search(r"\b(would|could|might)\s+\w+", low):
        tenses.add("conditional / modal")
    if any(t in IRREGULAR_PAST or (t.endswith("ed") and len(t) > 4) for t in w):
        tenses.add("past simple")
    if re.search(r"\b(am|is|are|do|does|i\s+\w+|we\s+\w+|they\s+\w+)\b", low):
        tenses.add("present simple")
    return sorted(tenses)


def _spacy_grammar(text: str) -> tuple[int, int, list[str]]:
    nlp = _load_spacy()
    doc = nlp(text)
    sents = list(doc.sents)
    complex_n = 0
    tenses = set()
    for s in sents:
        if any(t.dep_ in {"advcl", "ccomp", "relcl", "csubj", "acl"} for t in s):
            complex_n += 1
        for t in s:
            if t.pos_ not in {"VERB", "AUX"} or t.dep_ in {"aux", "auxpass"}:
                continue
            auxes = [c.lower_ for c in t.children if c.dep_ in {"aux", "auxpass"}]
            tense = t.morph.get("Tense")
            aspect = t.morph.get("Aspect")
            if any(a in {"will", "'ll", "wo"} for a in auxes) or ("going" in auxes):
                tenses.add("future")
            elif any(a in {"would", "could", "might", "should", "may", "can", "must"} for a in auxes):
                tenses.add("conditional / modal")
            elif "Perf" in aspect and any(a in {"have", "has", "'ve"} for a in auxes):
                tenses.add("present perfect")
            elif "Perf" in aspect and any(a in {"had", "'d"} for a in auxes):
                tenses.add("past perfect")
            elif "Prog" in aspect and any(a in {"am", "is", "are", "'m", "'re"} for a in auxes):
                tenses.add("present continuous")
            elif "Prog" in aspect and any(a in {"was", "were"} for a in auxes):
                tenses.add("past continuous")
            elif "Past" in tense:
                tenses.add("past simple")
            elif "Pres" in tense:
                tenses.add("present simple")
    return complex_n, len(sents), sorted(tenses)


def grammar_summary(text: str) -> dict:
    sentences = split_sentences(text)
    if spacy_available():
        complex_n, n_sents, tenses = _spacy_grammar(text)
        engine = "spacy"
    else:
        complex_n, n_sents, tenses = _complexity_regex(sentences), len(sentences), _tenses_regex(text)
        engine = "regex"
    return {
        "engine": engine,
        "sentences": n_sents,
        "complex_sentences": complex_n,
        "complex_share": round(complex_n / n_sents, 2) if n_sents else 0.0,
        "tenses": tenses,
    }


def length_summary(text: str, duration_seconds: float | None = None) -> dict:
    n = len(words(text))
    if duration_seconds is None:
        seconds = n / rubric.TYPED_WPM * 60
        source = "estimated from word count"
    else:
        seconds = duration_seconds
        source = "recorded"
    return {
        "word_count": n,
        "seconds": round(seconds),
        "seconds_source": source,
        "words_per_minute": round(n / (seconds / 60)) if seconds else 0,
        "level": rubric.level_length(seconds),
    }


# --- Fallback judgements used only when the AI analysis is unavailable -------------------

def _keyword_hits(sentence: str, keywords: list[str]) -> set[str]:
    low = sentence.lower()
    return {k for k in keywords if _phrase_regex(k.lower()).search(low)}


def fallback_points(card: dict, text: str) -> list[dict]:
    sentences = split_sentences(text)
    results = []
    for p in card["points"]:
        hits_total = set()
        words_in_hits = 0
        long_hit = False
        for s in sentences:
            h = _keyword_hits(s, p["keywords"])
            if h:
                hits_total |= h
                n = len(s.split())
                words_in_hits += n
                long_hit = long_hit or n >= 18
        covered = len(hits_total) >= 2
        # Developed = the point gets real space: one long sentence or ~22+ words in total.
        developed = covered and (long_hit or words_in_hits >= 22)
        results.append({"id": p["id"], "covered": covered, "developed": developed,
                        "evidence": ""})
    return results


def fallback_organization(text: str) -> int:
    sentences = split_sentences(text)
    if len(sentences) < 2:
        return 1
    linked = sum(1 for s in sentences[1:] if find_linkers(s))
    share = linked / (len(sentences) - 1)
    t = rubric.ORGANIZATION_FALLBACK
    if share >= t["level3_min"]:
        return 3
    if share >= t["level2_min"]:
        return 2
    return 1


def analyze(text: str, duration_seconds: float | None = None) -> dict:
    return {
        "length": length_summary(text, duration_seconds),
        "linking": linking_summary(text),
        "vocabulary": vocabulary_summary(text),
        "grammar": grammar_summary(text),
    }
