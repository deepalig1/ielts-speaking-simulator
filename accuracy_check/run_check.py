"""AI accuracy check: compare the tool's rubric judgements with hand scores.

Usage (from the project root):
  python accuracy_check/run_check.py template              # create human_scores.csv to fill in
  python accuracy_check/run_check.py tool                  # score answers with AI (+ rules)
  python accuracy_check/run_check.py tool --rules-only     # score with the rule-based fallback
  python accuracy_check/run_check.py compare               # agreement report vs. human scores
  python accuracy_check/run_check.py compare --tool accuracy_check/tool_scores_rules.csv
  python accuracy_check/run_check.py compare --subset test   # held-out half only

Score answers by hand BEFORE looking at tool_scores.csv, so the tool does not anchor you.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ielts_sim import cards, feedback, llm  # noqa: E402

HERE = ROOT / "accuracy_check"
ANSWERS = HERE / "answers.csv"
HUMAN = HERE / "human_scores.csv"
RUNS = HERE / "runs"

# Honest test: prompt changes are tuned on the TUNE half (one answer per card, alternating
# strong and weak) and agreement is reported separately on the held-out TEST half.
TUNE = {"A01", "A04", "A05", "A08", "A09", "A12", "A13", "A16", "A17"}
TEST = {"A02", "A03", "A06", "A07", "A10", "A11", "A14", "A15", "A18"}

CRITERIA = ["A", "B", "C", "D", "E"]
POINT_COLS = [f"p{i}_{k}" for i in range(1, 5) for k in ("cov", "dev")]
COLUMNS = ["answer_id", "card_id"] + CRITERIA + POINT_COLS + ["notes"]


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict]):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def cmd_template():
    if HUMAN.exists():
        print(f"{HUMAN.name} already exists; not overwriting.")
        return
    rows = [{"answer_id": a["answer_id"], "card_id": a["card_id"]} for a in read_csv(ANSWERS)]
    write_csv(HUMAN, rows)
    print(f"Wrote {HUMAN}. Fill A–E with 1/2/3 and p1_cov … p4_dev with 0/1 (see docs/rubric.md).")


def cmd_tool(rules_only: bool):
    config = llm.get_config()
    if not rules_only and not config["api_key"]:
        sys.exit("OPENAI_API_KEY is not set. Set it, or use --rules-only.")
    RUNS.mkdir(exist_ok=True)
    fp = llm.prompt_fingerprint(config["model"])
    cache_path = RUNS / f"ai_raw_{fp}.json"  # raw model output, one file per prompt+model
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    if not rules_only:
        print(f"Prompt/model: {fp}")
    rows, failures = [], 0
    for a in read_csv(ANSWERS):
        card = cards.get(a["card_id"])
        ai_result = None
        if not rules_only:
            raw = cache.get(a["answer_id"])
            if raw is None:
                raw, err = llm.call(card, a["answer"], config)
                if raw is not None:
                    cache[a["answer_id"]] = raw
                    cache_path.write_text(json.dumps(cache, indent=1))
            if raw is not None:
                try:
                    ai_result = llm.validate(raw, card, a["answer"])
                except ValueError as exc:
                    err = f"invalid JSON shape: {exc}"
            if ai_result is None:
                failures += 1
                print(f"  {a['answer_id']}: AI failed ({err}); using rules")
        fb = feedback.build_feedback(card, a["answer"], ai_result=ai_result, use_ai=False)
        row = {"answer_id": a["answer_id"], "card_id": a["card_id"], **fb["levels"],
               "notes": f"source={fb['source']}; hints: " + " | ".join(fb["hints"])}
        for i, p in enumerate(fb["points"], start=1):
            row[f"p{i}_cov"] = int(p["covered"])
            row[f"p{i}_dev"] = int(p["developed"])
        rows.append(row)
        print(f"{a['answer_id']} [{fb['source']}] " + " ".join(f"{c}={fb['levels'][c]}" for c in CRITERIA))
    out = HERE / ("tool_scores_rules.csv" if rules_only else "tool_scores.csv")
    write_csv(out, rows)
    if not rules_only:
        write_csv(RUNS / f"tool_scores_{fp}.csv", rows)
    print(f"\nWrote {out} ({len(rows)} answers, {failures} AI failures).")


# --- Agreement statistics ------------------------------------------------------------------
def cohen_kappa(a: list[int], b: list[int], categories: list[int], weighted: bool) -> float | None:
    n = len(a)
    if n == 0:
        return None
    k = len(categories)
    idx = {c: i for i, c in enumerate(categories)}
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[idx[x]][idx[y]] += 1
    ra, rb = Counter(a), Counter(b)
    def w(i, j):
        return ((i - j) ** 2) / ((k - 1) ** 2) if weighted else (0 if i == j else 1)
    po = sum(w(i, j) * obs[i][j] for i in range(k) for j in range(k)) / n
    pe = sum(w(i, j) * ra[categories[i]] * rb[categories[j]] for i in range(k) for j in range(k)) / (n * n)
    if pe == 0:
        return 1.0 if po == 0 else None
    return 1 - po / pe


def _ints(rows, col):
    return [int(r[col]) for r in rows]


def cmd_compare(tool_path: Path, subset: str = "all"):
    human = {r["answer_id"]: r for r in read_csv(HUMAN)}
    tool = {r["answer_id"]: r for r in read_csv(tool_path)}
    keep = {"all": None, "tune": TUNE, "test": TEST}[subset]
    ids = [i for i in tool if i in human and all(str(human[i].get(c, "")).strip() for c in CRITERIA)
           and (keep is None or i in keep)]
    if not ids:
        sys.exit("No answers with complete human scores yet.")
    H = [human[i] for i in ids]
    T = [tool[i] for i in ids]

    label = {"all": "all answers", "tune": "tuning half", "test": "held-out test half"}[subset]
    lines = [f"# AI accuracy check\n",
             f"Tool scores: `{tool_path.name}` · {label} · Answers compared: **{len(ids)}**\n",
             "| Criterion | Exact agreement | Within one level | Weighted kappa |",
             "|---|---|---|---|"]
    names = {"A": "Task coverage", "B": "Development", "C": "Organization",
             "D": "Linking variety", "E": "Length"}
    for c in CRITERIA:
        h, t = _ints(H, c), _ints(T, c)
        exact = sum(x == y for x, y in zip(h, t)) / len(h)
        adj = sum(abs(x - y) <= 1 for x, y in zip(h, t)) / len(h)
        kap = cohen_kappa(h, t, [1, 2, 3], weighted=True)
        lines.append(f"| {c}. {names[c]} | {exact:.0%} | {adj:.0%} | "
                     f"{'n/a' if kap is None else f'{kap:.2f}'} |")

    lines += ["", "| Point-level judgement | Agreement | Kappa |", "|---|---|---|"]
    for kind, label in (("cov", "Point covered"), ("dev", "Point developed")):
        h, t = [], []
        for hr, tr in zip(H, T):
            for i in range(1, 5):
                col = f"p{i}_{kind}"
                if str(hr.get(col, "")).strip() != "":
                    h.append(int(hr[col]))
                    t.append(int(tr[col]))
        if h:
            agree = sum(x == y for x, y in zip(h, t)) / len(h)
            kap = cohen_kappa(h, t, [0, 1], weighted=False)
            lines.append(f"| {label} ({len(h)} judgements) | {agree:.0%} | "
                         f"{'n/a' if kap is None else f'{kap:.2f}'} |")

    lines += ["", "## Disagreements", ""]
    for i, hr, tr in zip(ids, H, T):
        diffs = [f"{c}: you {hr[c]} / tool {tr[c]}" for c in CRITERIA if hr[c] != tr[c]]
        if diffs:
            lines.append(f"- **{i}** ({hr['card_id']}): " + "; ".join(diffs))

    out = HERE / f"report_{tool_path.stem}{'' if subset == 'all' else '_' + subset}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nWrote {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["template", "tool", "compare"])
    ap.add_argument("--rules-only", action="store_true")
    ap.add_argument("--tool", type=Path, default=HERE / "tool_scores.csv")
    ap.add_argument("--subset", choices=["all", "tune", "test"], default="all",
                    help="compare all answers, the tuning half or the held-out test half")
    args = ap.parse_args()
    if args.command == "template":
        cmd_template()
    elif args.command == "tool":
        cmd_tool(args.rules_only)
    else:
        cmd_compare(args.tool, args.subset)


if __name__ == "__main__":
    main()
