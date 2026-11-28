# IELTS Speaking Simulator (CS6460 — Milestone 3)

A one-to-three-week self-study plan for IELTS Speaking Part 2, the two-minute topic-card talk. Learners plan with a note template, speak (record) or type their answer, rate their own answer, and get feedback on how it was organized, with one to three hints. The tool never rewrites the answer, never shows a model answer and never predicts a band score.

Milestone 3 adds the learning experience around the tool: onboarding, a 1-, 2- or 3-week study plan with a baseline and a final Exam-mode attempt, a progress trend, a reflection, saved progress in an online database, a 15-minute reviewer tour, and a comparison-group version for the evaluation study. Milestone 1 delivered the rubric, nine original topic cards, the app skeleton with typed Build mode, the feedback pipeline and the accuracy-check tooling. Milestone 2 adds recorded answers with Whisper transcription, exam timers, Timed and Exam modes with unlocking, Part 3 discussion questions, version 2 of the AI analysis (after the accuracy check), and changes from peer feedback.

**Try it online:** https://ielts-speaking-sim.streamlit.app (the first visit after a quiet period may show a "wake up" button and take about a minute to start).

## Requirements

- **Python 3.11 or 3.12.** Newer versions (3.13+) may fail to install spaCy, and older versions (such as the macOS system Python 3.9) are not supported.
- **An OpenAI API key** is needed for recorded answers (Whisper transcription) and for the AI analysis. Without one, the app still runs with typed answers and its rule-based checks, and says so on screen.
- **A browser with microphone access** for recorded answers. The browser asks for permission the first time you record.
- **Streamlit 1.46 or newer** (installed by `requirements.txt`). Older versions still run, but show the pages as a row of buttons instead of the top bar, and plain radio buttons instead of the pill buttons.

Check which Python versions you have:

```bash
python3 --version        # Mac
python3.12 --version     # Mac, if 3.12 is installed separately
py --list                # Windows
```

If you don't have 3.11 or 3.12, install 3.12 from python.org (on Windows, tick "Add Python to PATH"), or on a Mac run `brew install python@3.12`.

## Setup (first time only)

Open a terminal in the project folder (the one containing `app.py`). The environment below is called `ielts-env`; any name works, as long as you use the same name to activate it.

**Mac / Linux**

```bash
python3.12 -m venv ielts-env
source ielts-env/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

**Windows**

```bat
py -3.12 -m venv ielts-env
ielts-env\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

When the environment is active, your terminal prompt starts with `(ielts-env)`.

**Check that everything installed:**

```bash
python -c "import streamlit, openai, spacy, pandas; print('All good')"
python -c "import spacy; spacy.load('en_core_web_sm'); print('Model OK')"
```

**Optional: an online database for study plans.** Without it, plans last for one browser session. To keep plans between visits, create a free Supabase project, run this in its SQL editor, and add `SUPABASE_URL` and the **secret** (service role) key as `SUPABASE_KEY` to `secrets.toml`:

```sql
create table if not exists learners (
  id text primary key, data jsonb not null, updated_at timestamptz not null default now());
alter table learners enable row level security;
grant all on table learners to service_role;
```

**Add your OpenAI key.** Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and replace `sk-...` with your key. Never commit or share this file. For a demo or a reviewer, setting `UNLOCK_ALL_MODES = "true"` there unlocks every mode straight away.

## Run the app

```bash
streamlit run app.py
```

The app opens in your browser at http://localhost:8501. Press `Ctrl+C` in the terminal to stop it.

**Every time after the first setup**, open a terminal in the project folder and run:

```bash
source ielts-env/bin/activate      # Mac / Linux
ielts-env\Scripts\activate         # Windows
streamlit run app.py
```

## What's in the app

The pages sit in a bar across the top.

- **My plan:** onboarding (Parts 2 and 3, the criteria in plain language, what the tool cannot judge), then *Start a new plan* (nickname, 4-digit PIN, 1, 2 or 3 weeks, weakest themes, optional study code and consent) or *Continue my plan*. Each session offers one card: session 1 is a **baseline** Exam-mode attempt, practice sessions rotate cards (weak themes more often, no card again within three sessions, in the hardest mode unlocked so far), and the last session is a **final** Exam-mode attempt on a new card from the same theme, compared with the baseline. The plan ends with a short reflection. The **Reviewer tour** runs the whole experience in three sessions (about 15 minutes) with everything unlocked and nothing saved, and can preview the comparison group's version.
- **Home:** explains Part 2, the three modes, what the feedback looks at, and what the tool can't judge, with a **Start practising** button.
- **Practice:** a setup panel at the top with three steps (**1 · Mode**, **2 · Topic card**, **3 · Answer by** speaking or typing). Below it, the card and your notes are on the left, and the timer and your answer are on the right, so the timer stays in view.
  - **Build mode:** a note template with key words and one detail for each point, plus a speaking order (click the points in the order you will say them). It flags gaps before you answer. No time limit.
  - **Timed mode** (unlocks after two Build attempts that cover every point): the same template, with a one-minute preparation timer and a two-minute speaking window. The timer changes colour: blue (preparing), green (speaking), orange (15-second grace period), red (time is up). **I'm ready** skips the rest of the preparation time. Recordings are cut at 2:00 (counted from when you press record), and typed answers are saved and locked when the grace period ends.
  - **Exam mode** (unlocks after two such Timed attempts): blank notes instead of the template, real timing, then three Part 3 discussion questions with light, unscored feedback (reason, example, other point of view).
  - Before feedback, you rate your own answer. Feedback leads with one to three hints, then compares your rating with the tool's. Full results, the transcript and language information (including speaking rate and pauses for recorded answers) are folded underneath.
- **Progress:** your trend in card points covered, speaking time and linking words; how often your self-rating matched the tool; baseline compared with final; and every attempt. No scores or rankings.
- **About the feedback:** how the feedback maps to the IELTS criteria, how recordings are handled, and whether AI analysis and recording are on.

Recordings are held in memory only: they are cut to the time limit, sent to Whisper, and dropped. Only the transcript is kept for the session.

## Project layout

```
app.py                     Streamlit app (Home, Practice, Progress, About)
ielts_sim/
  cards.py                 loads the topic cards
  rubric.py                rubric levels and thresholds
  rules.py                 rule-based analysis: length, linking words, vocabulary,
                           sentence complexity, tenses (spaCy if installed, regex otherwise)
  llm.py                   constrained AI prompt (v2: quoted evidence) + validation
  feedback.py              combines both into rubric levels and 1-3 specific, filtered hints
  audio.py                 WAV trimming and Whisper transcription (audio never stored)
  part3.py                 light feedback on Part 3 answers (reason, example, other view)
  plan.py                  study plan schedule, unlocking, baseline/final, calibration
  storage.py               learner profiles in Supabase (session-only fallback)
data/task_cards.json       9 original cards (People, Places, Experiences) + Part 3 questions
docs/rubric.md             human-readable rubric
docs/milestone1_report.md  short status write-up
accuracy_check/            test answers, scoring page, hand scores, agreement script,
                           RESULTS.md (v1 vs v2) and saved runs
.streamlit/secrets.toml.example   template for your own secrets.toml (never commit the real one)
requirements.txt           Python packages
```

## AI accuracy check

Run these from the project folder with the environment active. Full details are in `accuracy_check/README.md`.

1. Hand-score the answers with `accuracy_check/accuracy-scoring.html` (or directly in `human_scores.csv`), before looking at any tool output.
2. Score the answers with the tool:
   ```bash
   python accuracy_check/run_check.py tool --rules-only     # no API key needed
   python accuracy_check/run_check.py tool                  # with OPENAI_API_KEY set
   ```
   The AI version reads the key from your terminal, not from `secrets.toml`: run `export OPENAI_API_KEY="sk-..."` (Mac) or `set OPENAI_API_KEY=sk-...` (Windows) first.
3. Compare your scores with the tool's:
   ```bash
   python accuracy_check/run_check.py compare --tool accuracy_check/tool_scores_rules.csv   # rules
   python accuracy_check/run_check.py compare                                              # AI
   python accuracy_check/run_check.py compare --subset test                                # held-out half only
   python accuracy_check/run_check.py compare --tool accuracy_check/runs/v1_tool_scores.csv  # Milestone 1 AI
   ```

`accuracy_check/RESULTS.md` records the version 1 and version 2 results and what changed between them. Saved AI responses in `accuracy_check/runs/` are reused, so rerunning the same prompt and model costs nothing.

## Evaluation study codes

For the comparison study, set `STUDY_CODE_FULL` and `STUDY_CODE_COMPARISON` in the secrets and give each participant one code. Participants with the comparison code practise the same plan of cards with exam timing, but see no template, no self-rating and no feedback. Both groups' baseline and final answer texts are stored (with consent) for blind scoring. With consent, the full group's hints from every session are also stored, and learners can look back at them on the Progress page.

## Deploy online (Streamlit Community Cloud)

1. Push the project to GitHub. `.gitignore` already keeps out `ielts-env/` and `.streamlit/secrets.toml`; run `git status --short | grep secrets` before committing and check it lists only `secrets.toml.example`.
2. Sign in at share.streamlit.io with GitHub. For a private repository, allow Streamlit access to private repositories (profile picture, then **Settings → Linked accounts**).
3. **Create app**: choose the repository, branch `main`, main file `app.py`, and a short app URL.
4. Under **Advanced settings**, choose Python **3.12** and paste your secrets:
   ```toml
   OPENAI_API_KEY = "sk-..."
   LLM_MODEL = "gpt-4o-mini"
   SUPABASE_URL = "https://your-project.supabase.co"
   SUPABASE_KEY = "your-secret-key"
   ```
   Leave out `UNLOCK_ALL_MODES` so learners unlock modes as designed.
5. Deploy. The first build takes about five minutes. Every later push to `main` redeploys automatically.
6. To let others open it, use the app's **Share** settings. Set a monthly spending limit on your OpenAI account before sharing the link, since every visitor uses your key.

## Troubleshooting

- **`python3.12: command not found` (Mac, Homebrew):** use the full path, `$(brew --prefix)/opt/python@3.12/bin/python3.12 -m venv ielts-env`.
- **Homebrew says "unknown or unsupported macOS version" while upgrading:** if it also says python@3.12 is already installed, the existing version works; skip the upgrade.
- **spaCy fails to install:** recreate the environment with Python 3.12. If it still fails, run `pip install streamlit openai pandas`; the app works without spaCy, using simpler grammar checks.
- **Windows PowerShell blocks the activate script:** run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once, then activate again.
- **`ModuleNotFoundError` when running the app:** the environment isn't active. Activate it, then run the app again.
- **`python --version` shows the wrong version inside the environment:** check `type python`. If it says "alias", your shell config (`~/.zshrc`) forces the system Python; comment out that alias line and open a new terminal.
- **No record button, or "Recording is unavailable":** update Streamlit (`pip install -U streamlit`; version 1.46 or newer), check your OpenAI key, and allow microphone access in the browser.
- **Transcription failed:** check your internet connection and OpenAI credit, then record again or switch to typing.
- **Pages show as a row of buttons, not a top bar:** Streamlit is older than 1.46. Run `pip install -U -r requirements.txt`.
- **Streamlit Cloud says "This repository does not exist":** Streamlit cannot see your private repository. Link GitHub with private-repository access, or make the repository public.

## Sharing the project

Don't include the `ielts-env` folder (it is large and only works on your own computer) or `.streamlit/secrets.toml` (it holds your key). On a Mac, from the folder above the project:

```bash
zip -r ielts-speaking-simulator.zip ielts-speaking-simulator \
  -x "*/ielts-env/*" "*/.git/*" "*/__pycache__/*" "*/.streamlit/secrets.toml" \
     "*/.DS_Store" "*/.Rhistory" "*/data/attempts.jsonl"
unzip -l ielts-speaking-simulator.zip | grep -E "secrets|ielts-env"   # should list only secrets.toml.example
```

The person receiving it follows the Setup steps above. If you use GitHub instead, these files are already listed in `.gitignore`.

## Design rules enforced in code

The tool never rewrites an answer, never shows a model answer during practice and never estimates a band score. The AI prompt forbids these, and `feedback.hint_is_safe` drops any hint that quotes more than eight words, offers wording ("you could say…"), or mentions bands, scores, grammar or pronunciation. If the AI call fails or returns invalid JSON, the rule-based checks produce the feedback instead.
