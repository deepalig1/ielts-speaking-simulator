"""IELTS Speaking Simulator — Streamlit app (Milestone 2).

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

from ielts_sim import audio, cards, feedback, llm, part3, rubric, rules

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
    ss.setdefault("attempts", [])          # completed attempts (feedback records)
    ss.setdefault("runs", {})              # per mode+card: timers, stage, stored Part 2
    ss.setdefault("results", {})           # per mode+card: latest feedback to show
    ss.setdefault("rendered_phase", {})


def run_key(mode: str, card_id: str) -> str:
    return f"{mode}|{card_id}"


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
    return f"{mode}_{card_id}_{get_run(mode, card_id)['nonce']}_{name}"


def full_coverage_count(mode: str) -> int:
    return sum(1 for a in st.session_state.attempts
               if a["mode"] == mode and a["levels"]["A"] == 3)


def mode_unlocked(mode: str) -> bool:
    if UNLOCK_ALL or mode == "Build":
        return True
    if mode == "Timed":
        return full_coverage_count("Build") >= UNLOCK_AFTER
    return full_coverage_count("Timed") >= UNLOCK_AFTER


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
    if mode == "Exam":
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
def render_feedback(fb: dict):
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


def page_practice():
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

    rk = run_key(mode, card["id"])
    result = st.session_state.results.get(rk)
    if result:
        render_feedback(result)
        if st.button("Try this card again", key=wkey(mode, card["id"], "again")):
            reset_run(mode, card["id"])
            st.rerun()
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


# --- Other pages -------------------------------------------------------------------------------
def centered():
    return st.columns([1, 6, 1])[1]


def page_home():
    with centered():
        st.title("IELTS Speaking Simulator")
        st.markdown(
            "Practise the **Part 2 long turn**: you get a topic card, plan for one minute, then "
            "speak for up to two minutes. After each attempt you get one to three hints on how "
            "your answer was organized, and what to try next."
        )
        nav_button("Start practising →", "Practice")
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
        st.markdown("#### What the feedback looks at")
        for code in rubric.CRITERION_ORDER:
            st.markdown(f"- **{rubric.CRITERIA[code]['name']}** — {rubric.CRITERIA[code]['learner_text']}")
        st.info(
            "**What the tool cannot judge.** It cannot hear pronunciation or reliably judge "
            "grammar accuracy, so it **never predicts a band score**. It never rewrites your "
            "answer or shows a model answer. Vocabulary, sentence variety and pauses are shown "
            "for information only."
        )


def page_progress():
    with centered():
        st.title("Your progress")
        for m in ("Build", "Timed"):
            nxt = MODES[MODES.index(m) + 1]
            n = min(full_coverage_count(m), UNLOCK_AFTER)
            st.caption(f"{m} attempts covering every point: {n}/{UNLOCK_AFTER} to unlock {nxt} mode")
            st.progress(n / UNLOCK_AFTER)
        attempts = st.session_state.attempts
        if not attempts:
            st.write("No attempts yet in this session.")
            return
        rows = [{
            "#": i + 1,
            "Card": a["card_id"],
            "Mode": a["mode"],
            "Answer": "spoken" if a.get("answer_meta", {}).get("input") == "spoken" else "typed",
            "Coverage": f"{sum(p['covered'] for p in a['points'])}/{len(a['points'])}",
            "Time": mmss(a["metrics"]["length"]["seconds"]),
            "Linking words": a["metrics"]["linking"]["n_devices"],
        } for i, a in enumerate(attempts)]
        st.table(rows)
        st.caption("Only your own trend is shown — no band scores, points or leaderboards. "
                   "Progress is kept for this browser session only in this prototype.")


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
        ai_status = "configured" if LLM_CONFIG.get("api_key") else "not configured (rule-based only)"
        rec_status = "available" if CAN_RECORD else "unavailable (typing only)"
        st.caption(f"AI analysis: {ai_status} · Recording: {rec_status} · Grammar engine: "
                   f"{'spaCy' if rules.spacy_available() else 'basic patterns'}")


PAGES = {"Home": (page_home, "🏠"), "Practice": (page_practice, "🎙️"),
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
                           url_path=name.lower().split()[0])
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

