"""IELTS Speaking Simulator — Streamlit app (Milestone 3).

Build, Timed and Exam modes; spoken (recorded) or typed answers; Part 3 questions in Exam.
Layout: pages in a bar across the top; the practice screen puts the card and notes on the
left and the timer and answer on the right, so the timer is always in view.
Run locally:  streamlit run app.py
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

from ielts_sim import audio, cards, feedback, llm, part3, plan, rubric, rules, storage

st.set_page_config(page_title="IELTS Speaking Simulator", page_icon="🎙️", layout="wide",
                   initial_sidebar_state="collapsed")

LOG_PATH = Path(__file__).resolve().parent / "data" / "attempts.jsonl"
UNLOCK_AFTER = 2  # attempts with full coverage needed to unlock the next mode
MODES = ["Build", "Timed", "Exam"]


def _secrets() -> dict:
    try:
        return dict(st.secrets)
    except Exception:
        return {}


def _flag(name: str, default: str = "false") -> bool:
    return str(SECRETS.get(name, os.environ.get(name, default))).lower() == "true"


SECRETS = _secrets()
LLM_CONFIG = llm.get_config(SECRETS)
LOG_ATTEMPTS = _flag("LOG_ATTEMPTS")
UNLOCK_ALL = _flag("UNLOCK_ALL_MODES")  # for demos and reviewers only
AUDIO_WIDGET = hasattr(st, "audio_input")
CAN_RECORD = AUDIO_WIDGET and bool(LLM_CONFIG.get("api_key"))

# st.fragment reruns only the timer each second (Streamlit 1.37+). Without it, the timer
# shows a static value that updates whenever the page reruns.
fragment_every_second = st.fragment(run_every=1) if hasattr(st, "fragment") else (lambda f: f)


# --- Session state -----------------------------------------------------------------------
def init_state():
    ss = st.session_state
    ss.setdefault("attempts", [])          # completed attempts this session (feedback records)
    ss.setdefault("runs", {})              # per context+mode+card: timers, stage, stored Part 2
    ss.setdefault("results", {})           # per context+mode+card: latest feedback to show
    ss.setdefault("rendered_phase", {})
    ss.setdefault("profile", None)         # the learner's study plan, if signed in
    ss.setdefault("ctx", {"ns": "free", "kind": "free", "session": None})
    ss.setdefault("_memstore", {})


# --- Learner profile, study context and saving -----------------------------------------------
def store() -> storage.Store:
    return storage.Store(SECRETS.get("SUPABASE_URL"), SECRETS.get("SUPABASE_KEY"),
                         st.session_state["_memstore"])


def profile() -> dict | None:
    return st.session_state.get("profile")


def comparison_group() -> bool:
    p = profile()
    return bool(p and p.get("group") == "comparison")


def set_ctx(ns: str, kind: str = "free", session: int | None = None):
    """Which practice context the page is in: free practice, a plan session, or the tour.
    Timers, answers and results are kept separately for each."""
    st.session_state["ctx"] = {"ns": ns, "kind": kind, "session": session}


def plain() -> bool:
    """Comparison group: same cards and timers, but no template, self-rating or feedback."""
    return comparison_group()


def save_profile():
    p = profile()
    if not p:
        return
    ok = store().save(p)
    if not ok and store().online and not p.get("tour"):
        st.warning("Your progress could not be saved online just now. It is kept for this "
                   "session; try again later.")


def unlock_attempts() -> list[dict]:
    p = profile()
    if p:
        return p["attempts"]
    return [{"mode": a["mode"], "kind": "free", "covered": sum(x["covered"] for x in a["points"]),
             "n_points": len(a["points"])} for a in st.session_state.attempts]


def run_key(mode: str, card_id: str) -> str:
    return f"{st.session_state['ctx']['ns']}|{mode}|{card_id}"


def get_run(mode: str, card_id: str) -> dict:
    runs = st.session_state.runs
    rk = run_key(mode, card_id)
    if rk not in runs:
        runs[rk] = {"nonce": 0, "prep_start": None, "speak_start": None,
                    "stage": "part2", "part2": None}
    return runs[rk]


def reset_run(mode: str, card_id: str):
    run = get_run(mode, card_id)
    run.update({"nonce": run["nonce"] + 1, "prep_start": None, "speak_start": None,
                "stage": "part2", "part2": None})
    st.session_state.results.pop(run_key(mode, card_id), None)
    st.session_state.rendered_phase.pop(run_key(mode, card_id), None)


def wkey(mode: str, card_id: str, name: str) -> str:
    """Widget key that changes on every new attempt, so old inputs and recordings clear."""
    ns = st.session_state["ctx"]["ns"]
    return f"{ns}_{mode}_{card_id}_{get_run(mode, card_id)['nonce']}_{name}"


def full_coverage_count(mode: str) -> int:
    return plan.full_coverage_count(unlock_attempts(), mode)


def mode_unlocked(mode: str) -> bool:
    return plan.unlocked(profile(), unlock_attempts(), mode, UNLOCK_ALL)


def log_attempt(record: dict):
    if not LOG_ATTEMPTS:
        return
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass


# --- Timing --------------------------------------------------------------------------------
def current_phase(run: dict, mode: str) -> tuple[str, float]:
    """idle -> prep (1:00) -> speak (2:00) -> grace (0:15) -> locked. Build has no timing."""
    if mode == "Build":
        return "open", 0.0
    if run["prep_start"] is None:
        return "idle", 0.0
    now = time.time()
    speak_start = run["speak_start"] or run["prep_start"] + rubric.PREP_SECONDS
    if now < speak_start:
        return "prep", speak_start - now
    t = now - speak_start
    if t < rubric.SPEAK_SECONDS:
        return "speak", rubric.SPEAK_SECONDS - t
    if t < rubric.SPEAK_SECONDS + rubric.GRACE_SECONDS:
        return "grace", rubric.SPEAK_SECONDS + rubric.GRACE_SECONDS - t
    return "locked", 0.0


def mmss(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    return f"{s // 60}:{s % 60:02d}"


def page_state(phase: str, method: str) -> str:
    """What the page around the timer must look like. The timer redraws the whole page only
    when this changes, i.e. when speaking starts and the answer box appears.

    It never redraws at the end of the speaking time: a redraw would throw away text that
    is typed but not yet saved, and could interrupt a recording. Typed answers are locked
    by deadline_script() instead, which saves the text first."""
    return phase if phase in ("idle", "prep") else "answer"


def deadline_script(seconds: float, lock_answer: bool):
    """At the deadline, take focus out of whatever box the learner is typing in.

    Streamlit saves a text box only when it loses focus, so this saves unsaved typing and
    sends it to the app, which then redraws. With lock_answer, the answer box is also made
    read-only in the browser at that moment. If the script cannot run, the answer simply
    locks at the learner's next click, with nothing lost.
    """
    ms = max(0, int(seconds * 1000))
    lock = "true" if lock_answer else "false"
    components.html(f"""<script>
    setTimeout(function () {{
      try {{
        var doc = window.parent.document;
        if ({lock}) {{
          doc.querySelectorAll('textarea[aria-label="Your answer"]').forEach(function (t) {{
            t.readOnly = true;
          }});
        }}
        var el = doc.activeElement;
        if (el && (el.tagName === "TEXTAREA" || el.tagName === "INPUT")) {{ el.blur(); }}
      }} catch (e) {{}}
    }}, {ms});
    </script>""", height=0)


PHASE_STYLE = {
    "prep": ("blue", "⏱", "Preparation", "Plan your answer. Speaking starts automatically."),
    "speak": ("green", "🎙️", "Speaking", "The examiner stops you at 2:00."),
    "grace": ("orange", "⏹", "Time is up", "Finish your sentence. Typed answers lock at 0:00."),
    "locked": ("red", "⏹", "Time is up", "Submit your answer to see feedback. Recordings are cut at 2:00."),
}


@fragment_every_second
def timer_panel(mode: str, card_id: str, method: str):
    run = get_run(mode, card_id)
    phase, remaining = current_phase(run, mode)
    rk = run_key(mode, card_id)
    state = page_state(phase, method)
    if st.session_state.rendered_phase.get(rk) != state:
        st.session_state.rendered_phase[rk] = state
        st.rerun()  # redraw the whole page so the answer box appears
    if phase not in PHASE_STYLE:
        return
    color, icon, label, note = PHASE_STYLE[phase]
    clock = "" if phase == "locked" else f" {mmss(remaining)}"
    st.markdown(f"### :{color}[{icon} {label}{clock}]")
    total = {"prep": rubric.PREP_SECONDS, "speak": rubric.SPEAK_SECONDS}.get(phase)
    st.progress(1 - remaining / total if total else 1.0)
    st.caption(note)


def timer_box(mode: str, card_id: str, method: str):
    """The timer sits at the top of the answer column, next to the notes, so it is always
    in view while the learner plans and speaks."""
    try:
        box = st.container(border=True, key="exam_timer")
    except TypeError:  # Streamlit without container keys
        box = st.container(border=True)
    with box:
        timer_panel(mode, card_id, method)


def wide_button(label: str, **kw) -> bool:
    """A full-width button on any Streamlit version (newer ones use width="stretch")."""
    import inspect
    if "width" in inspect.signature(st.button).parameters:
        return st.button(label, width="stretch", **kw)
    return st.button(label, use_container_width=True, **kw)


# --- Look and navigation -----------------------------------------------------------------------
APP_CSS = """<style>
[data-testid="stMainBlockContainer"], .block-container {
  max-width: 1600px; padding-top: 4rem; padding-bottom: 3rem;
  padding-left: 2.5rem; padding-right: 2.5rem;
}
.st-key-exam_timer h3 { margin: 0; padding: 0; font-variant-numeric: tabular-nums; }
.st-key-notes_panel { scrollbar-gutter: stable; }
</style>"""


def _nav_callback(page: str):
    # Older Streamlit (no top navigation): select the page in the top row of buttons.
    if not PAGE_OBJECTS:
        st.session_state["nav_choice"] = page


def nav_button(label: str, page: str):
    if st.button(label, type="primary", on_click=_nav_callback, args=(page,)) and PAGE_OBJECTS:
        st.switch_page(PAGE_OBJECTS[page])


PAGE_OBJECTS: dict = {}


# --- Shared input helpers --------------------------------------------------------------------
def choice_control(label: str, options: list, key: str, format_func=str):
    """Large pill buttons (st.segmented_control, Streamlit 1.40+), or radio buttons on older
    versions. Clicking the selected pill again does not leave the choice empty."""
    last_key = key + "_last"
    default = st.session_state.get(last_key, options[0])
    if default not in options:
        default = options[0]
    if hasattr(st, "segmented_control"):
        val = st.segmented_control(label, options, default=default, key=key,
                                   format_func=format_func, label_visibility="collapsed")
    else:
        val = st.radio(label, options, index=options.index(default), horizontal=True,
                       key=key, format_func=format_func, label_visibility="collapsed")
    if val is None:
        val = default
    st.session_state[last_key] = val
    return val


SPEAK, TYPE = "🎙️ Speak", "⌨️ Type"


def answer_method() -> str:
    options = [SPEAK, TYPE] if CAN_RECORD else [TYPE]
    choice = choice_control("Answer by", options, key="answer_method")
    if not CAN_RECORD:
        why = ("this version of Streamlit has no audio recorder" if not AUDIO_WIDGET
               else "transcription needs an OpenAI key")
        st.caption(f"Recording is unavailable because {why}. Typing works the same way.")
    else:
        st.caption("Recorded and transcribed, then deleted." if choice == SPEAK
                   else "Typed answers are timed the same way.")
    return "audio" if choice == SPEAK else "typed"


def answer_input(method: str, key: str, label: str, disabled: bool = False) -> dict:
    if method == "audio":
        rec = st.audio_input(label, key=key, disabled=disabled)
        st.caption("Your recording is sent for transcription and then deleted. It is never saved.")
        return {"kind": "audio", "audio": rec}
    text = st.text_area(label, key=key, height=220, disabled=disabled,
                        placeholder="Type your answer as you would say it…")
    return {"kind": "typed", "text": text or ""}


def read_answer(inp: dict, max_seconds: float) -> tuple[str | None, float | None, dict, str | None]:
    """Turn a recording or typed text into (text, duration, meta, error)."""
    if inp["kind"] == "typed":
        return inp["text"], None, {"input": "typed"}, None
    rec = inp.get("audio")
    if rec is None:
        return None, None, {}, "Please record your answer first."
    data, trimmed = audio.trim_wav(rec.getvalue(), max_seconds)
    duration = audio.wav_duration(data)
    result, err = audio.transcribe(data, LLM_CONFIG.get("api_key"))
    del data  # the audio is dropped here; only the transcript is kept
    if err:
        return None, None, {}, (f"Transcription failed ({err}). Please try again, or switch "
                                "to typing your answer.")
    return result["text"], duration or result.get("duration"), {
        "input": "spoken", "trimmed": trimmed, "pauses": result.get("pauses"),
    }, None



# --- Shared pieces ---------------------------------------------------------------------------
def self_rating(key: str) -> dict | None:
    if plain():
        return {}  # the comparison group does not rate itself (no feedback to compare with)
    st.markdown("**Rate your own answer first**")
    c1, c2 = st.columns(2)
    cov = c1.radio("Did I cover every point?", ["Yes", "No"], index=None, horizontal=True,
                   key=key + "_cov")
    link = c2.radio("Were my ideas linked?", ["Yes", "No"], index=None, horizontal=True,
                    key=key + "_link")
    if cov is None or link is None:
        return None
    return {"covered": cov, "linked": link}


def card_box(card: dict):
    with st.container(border=True):
        st.markdown(f"#### {card['prompt']}")
        st.markdown("You should say:\n" + "\n".join(f"- {p['text']}" for p in card["points"]))


def notes_panel(card: dict, mode: str):
    """Left column under the card: the note template (Build, Timed) or blank notes (Exam).
    It scrolls inside its own box, so the page stays short and the timer stays in view."""
    try:
        box = st.container(height=470, border=False, key="notes_panel")
    except TypeError:
        box = st.container(height=470, border=False)
    if mode == "Exam" or plain():
        with box:
            st.markdown("##### Your notes")
            st.text_area("Your notes", height=380, key=wkey(mode, card["id"], "notes"),
                         label_visibility="collapsed",
                         placeholder="Write your own notes, like on the exam paper: a few key "
                                     "words for each point.")
        return None
    with box:
        st.markdown("##### Plan your answer")
        st.caption("For each point: a few key words, and one detail, reason or example.")
        notes = {}
        for i, p in enumerate(card["points"]):
            with st.container(border=True):
                st.markdown(f"**{i + 1} · {p['text'].capitalize()}**")
                kw = st.text_input("Key words", key=wkey(mode, card["id"], f"{p['id']}_kw"),
                                   placeholder="Key words, e.g. a name, a place, a time",
                                   label_visibility="collapsed")
                det = st.text_input("Detail, reason or example", label_visibility="collapsed",
                                    key=wkey(mode, card["id"], f"{p['id']}_det"),
                                    placeholder="One detail, reason or example")
            notes[p["id"]] = {"key_words": kw or "", "detail": det or ""}
        labels = {p["id"]: f"{i + 1} · {p['text']}" for i, p in enumerate(card["points"])}
        st.markdown("**Speaking order**")
        order = st.multiselect("Speaking order", list(labels), format_func=labels.get,
                               key=wkey(mode, card["id"], "order"), label_visibility="collapsed",
                               placeholder="Click the points in the order you will say them")
        st.caption("Leave this empty to follow the order on the card.")
    plan_status(card, notes, order)
    return notes


def plan_status(card: dict, notes: dict, order: list):
    gaps_kw = [str(i + 1) for i, p in enumerate(card["points"]) if not notes[p["id"]]["key_words"].strip()]
    gaps_det = [str(i + 1) for i, p in enumerate(card["points"])
                if notes[p["id"]]["key_words"].strip() and not notes[p["id"]]["detail"].strip()]
    if gaps_kw:
        st.caption("⚠ No key words yet for point " + ", ".join(gaps_kw) + ".")
    if gaps_det:
        st.caption("ℹ No detail or example yet for point " + ", ".join(gaps_det) + ".")
    if 0 < len(order) < len(card["points"]):
        st.caption("⚠ Add the remaining points to your speaking order, or clear it.")
    if not gaps_kw and not gaps_det and len(order) in (0, len(card["points"])):
        by_id = {p["id"]: p["text"] for p in card["points"]}
        seq = [by_id[i] for i in order] if order else [p["text"] for p in card["points"]]
        st.caption("✔ Plan complete: " + " → ".join(seq))


# --- Feedback -------------------------------------------------------------------------------
def render_saved_only(fb: dict):
    with st.container(border=True):
        st.markdown("### ✔ Answer saved")
        st.write("Thank you. In your version of the study, feedback is not shown during "
                 "practice. Keep practising with the next session.")


def render_feedback(fb: dict):
    if plain():
        render_saved_only(fb)
        return
    meta = fb.get("answer_meta", {})
    secs = fb["metrics"]["length"]["seconds"]
    if meta.get("input") == "spoken":
        line = f"🎙️ Spoken answer · {mmss(secs)} recorded"
        if meta.get("trimmed"):
            line += " (cut at the time limit)"
    else:
        line = f"⌨️ Typed answer · about {mmss(secs)} if spoken (estimated from word count)"
    st.markdown("## Feedback")
    st.caption(line + f" · {fb['mode']} mode")
    if fb["source"] == "rules":
        st.caption("ℹ AI analysis was unavailable, so coverage, development and organization "
                   "were estimated with simpler rule-based checks.")

    left, right = st.columns([1.1, 1], gap="large")
    with left:
        st.markdown("### What to work on next")
        for h in fb["hints"]:
            st.markdown(f"- 💡 {h}")
        rating = fb.get("self_rating")
        if rating:
            st.markdown("### Your rating vs. the tool")
            tool_all = fb["levels"]["A"] == 3
            tool_linked = fb["levels"]["C"] == 3

            def cmp(you: str, tool_yes: bool) -> str:
                return "✔ matches" if (you == "Yes") == tool_yes else "↔ differs — look again at this one"

            st.markdown(f"- Covered every point? You: **{rating['covered']}** · Tool: "
                        f"**{'Yes' if tool_all else 'No'}** · {cmp(rating['covered'], tool_all)}")
            st.markdown(f"- Ideas linked? You: **{rating['linked']}** · Tool: "
                        f"**{'Yes' if tool_linked else 'Partly/No'}** · {cmp(rating['linked'], tool_linked)}")
    with right:
        with st.expander("Results for each criterion and card point"):
            rows = []
            for code in rubric.CRITERION_ORDER:
                lvl = fb["levels"][code]
                rows.append({"Criterion": rubric.CRITERIA[code]["name"],
                             "Result": f"{rubric.LEVEL_SYMBOLS[lvl]} {rubric.LEVEL_LABELS[lvl]}",
                             "What the tool noticed": fb["details"][code]})
            st.table(rows)
            for p in fb["points"]:
                mark = "✔ developed" if p["developed"] else ("◐ mentioned" if p["covered"] else "✘ not covered")
                st.markdown(f"- {p['text'].capitalize()} — **{mark}**")
        if meta.get("input") == "spoken":
            with st.expander("What the tool heard (transcript)"):
                st.write(fb.get("answer_text", ""))
                st.caption("The feedback is based on this transcript. If a word was misheard, "
                           "that is a transcription error, not your mistake.")
        with st.expander("Language information (not scored)"):
            v, g, ln = fb["metrics"]["vocabulary"], fb["metrics"]["grammar"], fb["metrics"]["length"]
            st.write(f"Different content words: **{v['different_content_words']}**")
            if v["repeated_words"]:
                st.write("Words used three or more times: " + ", ".join(v["repeated_words"]))
            st.write(f"Sentences with a linked clause: **{g['complex_sentences']} of {g['sentences']}**")
            st.write("Tenses noticed: " + (", ".join(g["tenses"]) or "—"))
            if meta.get("input") == "spoken":
                st.write(f"Speaking rate: **{ln['words_per_minute']} words per minute**")
                pauses = meta.get("pauses")
                if pauses:
                    st.write(f"Pauses of {audio.LONG_PAUSE_SECONDS:.0f} seconds or more: "
                             f"**{pauses['long_pauses']}** · longest pause: {pauses['longest_pause']} s")
            st.caption("These are rough counts. The tool cannot check whether grammar or word "
                       "choice is correct, and it cannot hear pronunciation.")

    if fb.get("part3"):
        st.markdown("### Part 3 discussion (not scored)")
        st.caption("A strong Part 3 answer gives an opinion, a reason and an example.")
        cols = st.columns(len(fb["part3"]))
        for col, (i, r) in zip(cols, enumerate(fb["part3"], start=1)):
            with col, st.container(border=True):
                st.markdown(f"**{i}. {r['question']}**")
                if not r.get("answered", True):
                    st.markdown("– Not answered")
                else:
                    st.markdown(f"{'✔' if r['reason'] else '✘'} reason · "
                                f"{'✔' if r['example'] else '✘'} example · "
                                f"{'✔' if r['other_view'] else '–'} other view · about {mmss(r['seconds'])}")
                st.markdown(f"💡 {r['hint']}")


def finish_attempt(mode: str, card: dict, text: str, duration, meta: dict, rating: dict,
                   part3_results: list | None = None):
    with st.spinner("Analysing your answer…"):
        fb = feedback.build_feedback(card, text, duration_seconds=duration, llm_config=LLM_CONFIG)
    record = {**fb, "mode": mode, "self_rating": rating, "answer_meta": meta,
              "answer_text": text, "part3": part3_results}
    st.session_state.attempts.append(record)
    st.session_state.results[run_key(mode, card["id"])] = record
    log_attempt({k: v for k, v in record.items()})
    p = profile()
    if p:
        ctx = st.session_state["ctx"]
        p["attempts"].append(plan.attempt_summary(record, mode, ctx["kind"], ctx["session"],
                                                  store_text=bool(p.get("consent"))))
        if ctx["session"] is not None:
            p["done"][str(ctx["session"])] = len(p["attempts"]) - 1
            st.session_state["last_plan_result"] = {"session": ctx["session"], "mode": mode,
                                                     "card": card["id"]}
        save_profile()


# --- Practice ------------------------------------------------------------------------------
def answer_column(mode: str, card: dict, method: str):
    """Right column: timer, then the answer, the self-rating and the submit button."""
    run = get_run(mode, card["id"])
    rk = run_key(mode, card["id"])
    phase, remaining = current_phase(run, mode)
    st.session_state.rendered_phase[rk] = page_state(phase, method)

    if mode == "Build":
        with st.container(border=True):
            st.markdown("### Build mode")
            st.caption("No time limit. Plan with the template, then answer when you are ready.")
        akey = wkey(mode, card["id"], "answer")
        inp = answer_input(method, akey, "Record your answer" if method == "audio" else "Your answer")
        rating = self_rating(wkey(mode, card["id"], "rate"))
        if wide_button("Get feedback", type="primary",
                     key=wkey(mode, card["id"], "submit")):
            submit_part2(mode, card, inp, rating, rubric.BUILD_MAX_AUDIO_SECONDS)
        return

    if phase == "idle":
        with st.container(border=True):
            st.markdown(f"### {mode} mode")
            st.write("You get **1 minute to prepare**, then **2 minutes to speak**, as in the exam. "
                     + ("Use the note template while you prepare." if mode == "Timed"
                        else "There is no template: write your own notes.")
                     + (" Part 3 discussion questions follow." if mode == "Exam" else ""))
            if wide_button("Start preparation (1:00)", type="primary",
                         key=wkey(mode, card["id"], "start")):
                run["prep_start"] = time.time()
                st.rerun()
        return

    timer_box(mode, card["id"], method)

    if phase == "prep":
        deadline_script(remaining - 0.3, lock_answer=False)  # save notes before the redraw
        st.caption("Your answer box opens here when speaking starts.")
        if wide_button("I'm ready — start speaking now",
                     key=wkey(mode, card["id"], "early")):
            run["speak_start"] = time.time()
            st.rerun()
        return

    akey = wkey(mode, card["id"], "answer")
    if phase == "locked" and method == "typed":
        frozen = akey + "_frozen"
        if frozen not in st.session_state:
            st.session_state[frozen] = st.session_state.get(akey, "") or ""
        text = st.session_state[frozen]
        st.markdown("**Your answer** 🔒")
        with st.container(border=True):
            st.write(text if text.strip() else "_(nothing was typed)_")
        st.caption("Time is up, so your typed answer is locked, as in the exam.")
        inp = {"kind": "typed", "text": text}
    else:
        if method == "typed":
            to_lock = remaining if phase == "grace" else remaining + rubric.GRACE_SECONDS
            deadline_script(to_lock - 0.3, lock_answer=True)
        inp = answer_input(method, akey,
                           "Record your answer (stop by 2:00)" if method == "audio" else "Your answer")
        if method == "typed":
            st.caption("Your text is saved when you click outside the box, and automatically "
                       "when time runs out.")
    rating = self_rating(wkey(mode, card["id"], "rate"))
    label = "Get feedback" if mode == "Timed" else "Submit and continue to Part 3"
    if wide_button(label, type="primary",
                 key=wkey(mode, card["id"], "submit")):
        submit_part2(mode, card, inp, rating, rubric.SPEAK_SECONDS)


def submit_part2(mode: str, card: dict, inp: dict, rating: dict | None, max_seconds: float):
    if rating is None:
        st.error("Please answer both self-rating questions first.")
        return
    text, duration, meta, err = read_answer(inp, max_seconds)
    if err:
        st.error(err)
        return
    if len(rules.words(text or "")) < 20:
        st.error("The answer is too short to analyse (fewer than 20 words). "
                 + ("Check your microphone and try recording again." if meta.get("input") == "spoken"
                    else "Please write a few more sentences."))
        return
    if mode == "Exam":
        run = get_run(mode, card["id"])
        run["part2"] = {"text": text, "duration": duration, "meta": meta, "rating": rating}
        run["stage"] = "part3"
        st.rerun()
        return
    finish_attempt(mode, card, text, duration, meta, rating)
    st.rerun()


def practice_part3(card: dict, method: str):
    mode = "Exam"
    left, right = st.columns([1, 1.4], gap="large")
    with left:
        with st.container(border=True):
            st.markdown("### ✔ Part 2 submitted")
            st.caption(card["prompt"])
            st.write("Now the examiner asks a few discussion questions on the same topic. "
                     "Answer each in about 30 to 60 seconds: give your opinion, a reason and "
                     "an example. There is no timer here.")
    with right:
        inputs = []
        for i, q in enumerate(card["part3"], start=1):
            with st.container(border=True):
                st.markdown(f"**{i}. {q}**")
                inputs.append(answer_input(method, wkey(mode, card["id"], f"p3_{i}"),
                                           "Record your answer" if method == "audio" else "Your answer"))
        if wide_button("Finish the exam and see feedback", type="primary",
                     key=wkey(mode, card["id"], "finish")):
            results = []
            for q, inp in zip(card["part3"], inputs):
                if inp["kind"] == "audio" and inp.get("audio") is None:
                    results.append(part3.analyze(q, ""))
                    continue
                text, duration, _, err = read_answer(inp, 90)
                if err:
                    st.error(err)
                    return
                results.append(part3.analyze(q, text or "", duration))
            p2 = get_run(mode, card["id"])["part2"]
            finish_attempt(mode, card, p2["text"], p2["duration"], p2["meta"], p2["rating"], results)
            st.rerun()


MODE_NOTES = {"Build": "Note template · no time limit",
              "Timed": "Note template · 1 min to plan, 2 min to speak",
              "Exam": "No template · real timing · Part 3 questions"}


def mode_picker() -> str:
    mode = choice_control("Mode", MODES, key="mode_choice",
                          format_func=lambda m: m if mode_unlocked(m) else f"🔒 {m}")
    st.caption(MODE_NOTES[mode])
    return mode


def practice_area(mode: str, card: dict, method: str, on_result=None):
    """The practice screen itself: Part 2 (card and notes left, timer and answer right),
    then Part 3 in Exam mode, then the feedback. Used by free practice and plan sessions."""
    rk = run_key(mode, card["id"])
    result = st.session_state.results.get(rk)
    if result:
        render_feedback(result)
        if on_result:
            on_result()
        return
    if mode == "Exam" and get_run(mode, card["id"])["stage"] == "part3":
        practice_part3(card, method)
        return
    left, right = st.columns([1.15, 1], gap="large")
    with left:
        card_box(card)
        phase, _ = current_phase(get_run(mode, card["id"]), mode)
        if phase == "idle":
            st.caption("The notes open when you start preparation.")
        else:
            notes_panel(card, mode)
    with right:
        answer_column(mode, card, method)


def page_practice():
    set_ctx("free")
    if comparison_group():
        with centered():
            st.title("Practice")
            st.info("In your version of the study, you practise through **My plan** only, one "
                    "session at a time.")
            nav_button("Go to my plan →", "My plan")
        return
    with st.container(border=True):
        top = st.columns([1.3, 2.2, 1.1], gap="large")
        with top[0]:
            st.markdown("**1 · Mode**")
            mode = mode_picker()
        with top[1]:
            st.markdown("**2 · Topic card**")
            theme_names = {t["id"]: t["name"] for t in cards.themes()}
            options = {f"{theme_names[c['theme']]} · {c['title']}": c["id"] for c in cards.all_cards()}
            card = cards.get(options[st.selectbox("Topic card", list(options), key="card_choice",
                                                  label_visibility="collapsed")])
            st.caption(f"{len(options)} cards · " + ", ".join(t["name"] for t in cards.themes()))
        with top[2]:
            st.markdown("**3 · Answer by**")
            method = answer_method()
        if UNLOCK_ALL:
            st.caption("Demo setting: all modes are unlocked.")

    if not mode_unlocked(mode):
        prev = "Build" if mode == "Timed" else "Timed"
        st.info(f"🔒 {mode} mode unlocks after {UNLOCK_AFTER} {prev}-mode attempts that cover "
                f"every point on the card. Progress: {full_coverage_count(prev)}/{UNLOCK_AFTER}. "
                "Support is removed step by step, so you practise with the exam's pressure only "
                "once planning is becoming a habit.")
        return

    def again():
        if st.button("Try this card again", key=wkey(mode, card["id"], "again")):
            reset_run(mode, card["id"])
            st.rerun()

    practice_area(mode, card, method, on_result=again)


# --- Other pages -------------------------------------------------------------------------------
def centered():
    return st.columns([1, 6, 1])[1]


def page_home():
    with centered():
        st.title("IELTS Speaking Simulator")
        st.markdown(
            "A one-to-three-week study plan for the **Part 2 long turn**: you get a topic card, "
            "plan for one minute, then speak for up to two minutes. After each attempt you get "
            "one to three hints on how your answer was organized, and what to try next."
        )
        c1, c2, c3 = st.columns(3)
        with c1:
            nav_button("Start my study plan →", "My plan")
        with c2:
            if st.button("Reviewer tour (15 min)", key="home_tour"):
                start_tour()
                if PAGE_OBJECTS:
                    st.switch_page(PAGE_OBJECTS["My plan"])
        with c3:
            if st.button("Free practice", key="home_free") and PAGE_OBJECTS:
                st.switch_page(PAGE_OBJECTS["Practice"])
        st.markdown("#### How the plan works")
        steps = [("1 · Baseline", "An Exam-mode answer on day 1, so your starting point is known."),
                 ("2 · Daily sessions", "One card a day. Your weakest themes come back more often, "
                  "in harder modes as you improve."),
                 ("3 · Final", "An Exam-mode answer on a new card, compared with your baseline."),
                 ("4 · Reflect", "Your own trend, no band scores, and one strategy to take into "
                  "the real exam.")]
        cols = st.columns(4)
        for col, (name, text) in zip(cols, steps):
            with col, st.container(border=True):
                st.markdown(f"**{name}**")
                st.caption(text)
        st.markdown("#### Three modes, less support each time")
        c1, c2, c3 = st.columns(3)
        for col, (name, text) in zip((c1, c2, c3), [
            ("Build", "A note template helps you plan each point. No time limit."),
            ("Timed", "The same template, with exam timing: 1 minute to plan, 2 to speak."),
            ("Exam", "No template, real timing, then Part 3 discussion questions."),
        ]):
            with col, st.container(border=True):
                st.markdown(f"**{name}**")
                st.caption(text)
        st.caption(f"Each mode unlocks after {UNLOCK_AFTER} attempts that cover every point on "
                   "the card. You can speak your answer (it is transcribed, and the recording is "
                   "deleted straight away) or type it.")
        st.info(
            "**What the tool cannot judge.** It cannot hear pronunciation or reliably judge "
            "grammar accuracy, so it **never predicts a band score**. It never rewrites your "
            "answer or shows a model answer. Vocabulary, sentence variety and pauses are shown "
            "for information only."
        )


# --- My plan ----------------------------------------------------------------------------------
KIND_LABEL = {"baseline": "Baseline (Exam mode)", "practice": "Practice", "final": "Final (Exam mode)"}


def start_tour():
    lid = "tour-" + str(int(time.time() * 1000))
    st.session_state["profile"] = plan.new_profile(lid, "Reviewer", 1, ["places"], "full",
                                                   consent=False, tour=True)
    st.session_state.pop("last_plan_result", None)


def sign_out():
    st.session_state["profile"] = None
    st.session_state.pop("last_plan_result", None)


def onboarding():
    st.title("My study plan")
    st.markdown(
        "**Welcome.** This plan prepares you for **Part 2** of the IELTS Speaking test (a "
        "two-minute talk on a topic card, after one minute to plan) and **Part 3** (a short "
        "discussion on the same topic)."
    )
    with st.expander("What the feedback looks at, in plain language", expanded=True):
        for code in rubric.CRITERION_ORDER:
            st.markdown(f"- **{rubric.CRITERIA[code]['name']}** — {rubric.CRITERIA[code]['learner_text']}")
        st.caption("These come from the IELTS criterion **Fluency and coherence**. The tool "
                   "cannot hear pronunciation or check grammar accuracy, so it never predicts a "
                   "band score.")
    new_col, back_col = st.columns(2, gap="large")
    with new_col, st.container(border=True):
        st.markdown("### Start a new plan")
        st.caption("Use a nickname, not your real name, and a 4-digit PIN you will remember. "
                   "Together they let you continue your plan later, on any device.")
        nick = st.text_input("Nickname", key="new_nick", max_chars=30)
        pin = st.text_input("4-digit PIN", key="new_pin", type="password", max_chars=4)
        weeks = choice_control("Plan length", [1, 2, 3], key="new_weeks",
                               format_func=lambda w: f"{w} week{'s' if w > 1 else ''} ({7 * w} sessions)")
        theme_names = {t["id"]: t["name"] for t in cards.themes()}
        weak = st.multiselect("Your weakest themes (these come up more often)",
                              list(theme_names), format_func=theme_names.get, key="new_weak")
        code = st.text_input("Study code (only if you were given one)", key="new_code")
        consent = st.checkbox("I agree that my baseline and final answers and the hints from "
                              "each session (text only, no recordings) are stored to evaluate "
                              "this project.", key="new_consent")
        if st.button("Create my plan", type="primary", key="new_create"):
            group = "full"
            comparison_code = str(SECRETS.get("STUDY_CODE_COMPARISON", "")).strip().lower()
            full_code = str(SECRETS.get("STUDY_CODE_FULL", "")).strip().lower()
            entered = code.strip().lower()
            if entered and entered == comparison_code:
                group = "comparison"
            elif entered and entered != full_code:
                st.error("That study code is not recognised. Leave it empty if you were not given one.")
                return
            if len(nick.strip()) < 2 or not (pin.isdigit() and len(pin) == 4):
                st.error("Please enter a nickname (2+ characters) and a 4-digit PIN.")
                return
            if entered and not consent:
                st.error("Study participants need to tick the consent box.")
                return
            lid = storage.learner_id(nick, pin)
            if store().load(lid):
                st.error("A plan with this nickname and PIN already exists. Use “Continue my "
                         "plan” instead, or choose a different nickname.")
                return
            st.session_state["profile"] = plan.new_profile(lid, nick, int(weeks), weak, group, consent)
            save_profile()
            st.rerun()
    with back_col:
        with st.container(border=True):
            st.markdown("### Continue my plan")
            nick2 = st.text_input("Nickname", key="old_nick", max_chars=30)
            pin2 = st.text_input("4-digit PIN", key="old_pin", type="password", max_chars=4)
            if st.button("Continue", type="primary", key="old_go"):
                found = store().load(storage.learner_id(nick2, pin2))
                if not found:
                    st.error("No plan found for that nickname and PIN.")
                else:
                    st.session_state["profile"] = found
                    st.rerun()
        with st.container(border=True):
            st.markdown("### Reviewing this project?")
            st.write("The **reviewer tour** walks through the whole experience in about 15 "
                     "minutes: a baseline, one practice session with full support, a final "
                     "attempt, then your progress and reflection. Nothing is saved.")
            if st.button("Start the reviewer tour", key="tour_go"):
                start_tour()
                st.rerun()
    if not store().online:
        st.caption("ℹ No database is configured, so plans are kept for this browser session only.")


def tour_banner(p: dict):
    done = p["done"]
    steps = [("Read how it works", True), ("Baseline", "1" in done), ("Practice", "2" in done),
             ("Final", "3" in done), ("Progress and reflection", bool(p.get("reflection")))]
    with st.container(border=True):
        st.markdown("**Reviewer tour** · " + "  →  ".join(
            f"{'✔' if ok else '○'} {name}" for name, ok in steps))
        st.caption("Tip: type short answers and use “I'm ready” to skip the preparation minute. "
                   "All modes are unlocked and nothing is saved.")
        c1, c2 = st.columns([2, 1])
        cmp_view = c1.toggle("Preview the comparison group's version (no template, self-rating or "
                             "feedback)", value=p.get("group") == "comparison", key="tour_cmp")
        p["group"] = "comparison" if cmp_view else "full"
        if c2.button("End the tour", key="tour_end"):
            sign_out()
            st.rerun()


def page_plan():
    p = profile()
    if not p:
        set_ctx("free")
        with centered():
            onboarding()
        return
    if p.get("tour"):
        tour_banner(p)
    sessions = p["schedule"]
    n_done = len(p["done"])
    head, out = st.columns([4, 1])
    with head:
        st.title(f"{p['nickname']}'s plan" if not p.get("tour") else "Reviewer tour")
        st.caption(f"{n_done} of {len(sessions)} sessions done · "
                   + ("comparison group · " if p.get("group") == "comparison" else "")
                   + ("saved online" if store().online and not p.get("tour") else "not saved"))
        st.progress(n_done / len(sessions))
    with out:
        if not p.get("tour") and st.button("Sign out", key="sign_out"):
            sign_out()
            st.rerun()

    last = st.session_state.get("last_plan_result")
    if last:
        s = next(x for x in sessions if x["session"] == last["session"])
        set_ctx(f"{'tour' if p.get('tour') else 'plan'}{s['session']}", s["kind"], s["session"])

        def next_button():
            label = "Continue to the next session →" if plan.next_session(p) else "See my results →"
            if st.button(label, type="primary", key=f"after_{s['session']}"):
                st.session_state.pop("last_plan_result", None)
                st.rerun()

        practice_area(last["mode"], cards.get(last["card"]), "typed", on_result=next_button)
        return

    s = plan.next_session(p)
    if s is None:
        plan_complete(p)
        return
    mode = plan.session_mode(p, s, UNLOCK_ALL)
    card = cards.get(s["card"])
    set_ctx(f"{'tour' if p.get('tour') else 'plan'}{s['session']}", s["kind"], s["session"])
    with st.container(border=True):
        c1, c2 = st.columns([3, 1.2], gap="large")
        with c1:
            st.markdown(f"### Session {s['session']} · {KIND_LABEL[s['kind']]}")
            intro = {
                "baseline": "This first answer shows your starting point. Answer as you would in "
                            "the exam; there is no template.",
                "final": "Your final answer, on a card you have not practised. It is compared with "
                         "your baseline on the Progress page.",
                "practice": f"Today's card in **{mode}** mode. "
                            + ("Plan with the template, then answer." if mode == "Build" and not plain()
                               else "Prepare for one minute, then speak for two."),
            }[s["kind"]]
            st.write(intro)
        with c2:
            st.markdown("**Answer by**")
            method = answer_method()
    practice_area(mode, card, method)

    with st.expander("All sessions in your plan"):
        theme_names = {t["id"]: t["name"] for t in cards.themes()}
        st.table([{"Session": x["session"], "Type": KIND_LABEL[x["kind"]],
                   "Card": f"{theme_names[cards.get(x['card'])['theme']]} · {cards.get(x['card'])['title']}",
                   "Done": "✔" if str(x["session"]) in p["done"] else ""} for x in sessions])


def plan_complete(p: dict):
    st.success("🎉 You have finished your plan.")
    if p.get("group") != "comparison":
        baseline_vs_final(p)
    reflection_box(p)


def baseline_vs_final(p: dict):
    base, final = plan.baseline_final(p)
    if not (base and final):
        return
    st.markdown("### Baseline and final, compared")
    rows = []
    for label, key, fmt in [("Card points covered", "covered", lambda a: f"{a['covered']}/{a['n_points']}"),
                            ("Points developed", "developed", lambda a: f"{a['developed']}/{a['n_points']}"),
                            ("Speaking time", "seconds", lambda a: mmss(a["seconds"])),
                            ("Different linking words", "linking", lambda a: str(a["linking"]))]:
        diff = final[key] - base[key]
        sign = "+" if diff > 0 else ("−" if diff < 0 else "")
        change = sign + (mmss(abs(diff)) if key == "seconds" else str(abs(diff)))
        rows.append({"Measure": label, "Baseline": fmt(base), "Final": fmt(final), "Change": change})
    org = {1: "Emerging", 2: "Developing", 3: "Secure"}
    rows.append({"Measure": "Organization", "Baseline": org[base["levels"]["C"]],
                 "Final": org[final["levels"]["C"]], "Change": ""})
    st.table(rows)
    st.caption("Different cards from the same theme. This is your own change, not a band score.")


def reflection_box(p: dict):
    st.markdown("### Reflection")
    text = st.text_area("What strategy will you use in the real preparation minute?",
                        value=p.get("reflection", ""), key="reflection_text", height=120)
    if st.button("Save my reflection", key="reflection_save"):
        p["reflection"] = text.strip()
        save_profile()
        st.success("Saved.")


# --- Progress ---------------------------------------------------------------------------------
def page_progress():
    with centered():
        st.title("Your progress")
        p = profile()
        if p and p.get("group") == "comparison":
            st.write(f"You have completed **{len(p['done'])} of {len(p['schedule'])}** sessions.")
            st.caption("In your version of the study, results are shared at the end of the study.")
            return
        for m in ("Build", "Timed"):
            nxt = MODES[MODES.index(m) + 1]
            n = min(full_coverage_count(m), UNLOCK_AFTER)
            st.caption(f"{m} attempts covering every point: {n}/{UNLOCK_AFTER} to unlock {nxt} mode")
            st.progress(n / UNLOCK_AFTER)
        attempts = p["attempts"] if p else [
            {"card": a["card_id"], "mode": a["mode"], "kind": "free",
             "input": a.get("answer_meta", {}).get("input", "typed"),
             "covered": sum(x["covered"] for x in a["points"]), "n_points": len(a["points"]),
             "seconds": a["metrics"]["length"]["seconds"],
             "linking": a["metrics"]["linking"]["n_devices"], "levels": a["levels"],
             "self_rating": a.get("self_rating")} for a in st.session_state.attempts]
        if not attempts:
            st.write("No attempts yet. Start a study plan or try free practice.")
            return

        st.markdown("### Your trend")
        try:
            import pandas as pd
            df = pd.DataFrame({"Attempt": range(1, len(attempts) + 1),
                               "Card points covered": [a["covered"] for a in attempts],
                               "Speaking time (min)": [round(a["seconds"] / 60, 2) for a in attempts],
                               "Different linking words": [a["linking"] for a in attempts]}).set_index("Attempt")
            c1, c2, c3 = st.columns(3)
            for col, name in zip((c1, c2, c3), df.columns):
                with col:
                    st.caption(name)
                    st.line_chart(df[[name]], height=180)
        except Exception:
            pass
        match, total = plan.calibration(attempts)
        if total:
            st.markdown(f"**Self-assessment:** your own rating matched the tool **{match} of "
                        f"{total}** times. Matching more often means you are getting better at "
                        "judging your own answers.")
        if p:
            baseline_vs_final(p)
        kinds = {"baseline": "Baseline", "final": "Final", "practice": "Plan", "free": "Free"}
        st.markdown("### All attempts")
        st.table([{"#": i + 1, "Type": kinds.get(a.get("kind"), "Free"), "Card": a["card"],
                   "Mode": a["mode"], "Answer": a.get("input", "typed"),
                   "Coverage": f"{a['covered']}/{a['n_points']}", "Time": mmss(a["seconds"]),
                   "Linking words": a["linking"]} for i, a in enumerate(attempts)])
        with_hints = [(i, a) for i, a in enumerate(attempts, start=1) if a.get("hints")]
        if with_hints:
            st.markdown("### Your feedback, session by session")
            for i, a in reversed(with_hints):
                label = (f"Session {a['session']}" if a.get("session") else f"Attempt {i}")
                title = cards.get(a["card"])["title"] if a["card"] else ""
                with st.expander(f"{label} · {kinds.get(a.get('kind'), 'Free')} · {a['mode']} · {title}"):
                    for h in a["hints"]:
                        st.markdown(f"- 💡 {h}")
        if p and (plan.next_session(p) is None or p.get("reflection")):
            reflection_box(p)
        st.caption("Only your own trend is shown — no band scores, points or leaderboards."
                   + ("" if p else " Start a study plan to keep your progress between visits."))


def page_about():
    with centered():
        st.title("About the feedback")
        st.write(
            "Feedback is organized by the IELTS Speaking criteria. The main focus is **Fluency and "
            "coherence**: covering the card, developing each point, organizing ideas and linking "
            "them, and speaking for close to two minutes. Vocabulary range, sentence variety and "
            "pauses are reported for information only. Pronunciation and grammar accuracy are "
            "outside what the tool can judge."
        )
        st.table([{"Level": f"{rubric.LEVEL_SYMBOLS[k]} {v}"} for k, v in rubric.LEVEL_LABELS.items()])
        st.write(
            "Spoken answers are transcribed with OpenAI Whisper in English. The recording is sent "
            "for transcription and then deleted; only the text is kept for this session. Whisper "
            "tends to leave out hesitations such as “um”, so the transcript can look smoother "
            "than the speech."
        )
        st.write(
            "**What is saved.** A study plan is saved under a nickname and PIN (hashed, so the "
            "app never stores the PIN itself). For each attempt it keeps the results only: "
            "levels, coverage, speaking time, linking words and your self-rating. If you agreed "
            "to take part in the project's evaluation, it also keeps the text of your baseline "
            "and final answers and the hints from each session, so you can look back at them "
            "on the Progress page. Recordings are never saved."
        )
        ai_status = "configured" if LLM_CONFIG.get("api_key") else "not configured (rule-based only)"
        rec_status = "available" if CAN_RECORD else "unavailable (typing only)"
        db_status = "online database" if store().online else "this session only"
        st.caption(f"AI analysis: {ai_status} · Recording: {rec_status} · Grammar engine: "
                   f"{'spaCy' if rules.spacy_available() else 'basic patterns'} · Plans saved: {db_status}")


PAGES = {"Home": (page_home, "🏠"), "My plan": (page_plan, "🗓️"), "Practice": (page_practice, "🎙️"),
         "Progress": (page_progress, "📈"), "About the feedback": (page_about, "ℹ️")}


def _top_navigation_supported() -> bool:
    try:
        import inspect
        return hasattr(st, "navigation") and "position" in inspect.signature(st.navigation).parameters
    except Exception:
        return False


def main():
    init_state()
    st.markdown(APP_CSS, unsafe_allow_html=True)
    if _top_navigation_supported():
        pages = []
        for name, (fn, icon) in PAGES.items():
            page = st.Page(fn, title=name, icon=icon, default=(name == "Home"),
                           url_path=name.lower().split()[-1])
            PAGE_OBJECTS[name] = page
            pages.append(page)
        st.navigation(pages, position="top").run()
        return
    # Older Streamlit: a row of page buttons at the top instead of the sidebar.
    names = list(PAGES)
    choice = st.radio("Go to", names, horizontal=True, label_visibility="collapsed",
                      key="nav_choice")
    st.divider()
    PAGES[choice][0]()


main()

