"""Rubric definition shared by the app, the feedback engine and the accuracy check.

See docs/rubric.md for the human-readable version. Levels: 1 Emerging, 2 Developing, 3 Secure.
"""

LEVEL_LABELS = {1: "Emerging", 2: "Developing", 3: "Secure"}
# Symbols plus text, so feedback never relies on colour alone.
LEVEL_SYMBOLS = {1: "○", 2: "◐", 3: "●"}

CRITERIA = {
    "A": {
        "name": "Task coverage",
        "ielts": "Fluency and coherence",
        "learner_text": "Did you talk about every point on the card?",
    },
    "B": {
        "name": "Development",
        "ielts": "Fluency and coherence",
        "learner_text": "Did you add a detail, reason or example to each point?",
    },
    "C": {
        "name": "Organization",
        "ielts": "Fluency and coherence",
        "learner_text": "Were your ideas in a clear order and linked together, not just listed?",
    },
    "D": {
        "name": "Linking variety",
        "ielts": "Fluency and coherence",
        "learner_text": "Did you use a range of linking words?",
    },
    "E": {
        "name": "Length / speaking time",
        "ielts": "Fluency and coherence",
        "learner_text": "Did you keep talking for close to two minutes?",
    },
}

CRITERION_ORDER = ["A", "B", "C", "D", "E"]

# Typed answers are converted to an estimated speaking time at this rate.
TYPED_WPM = 130

# Thresholds (seconds) for criterion E. 120 words at 130 wpm ~ 55 s; 200 words ~ 92 s.
LENGTH_THRESHOLDS = {"level2_min_s": 55, "level3_min_s": 92}

# Thresholds for criterion D (distinct linking devices, "and" excluded).
LINKING_THRESHOLDS = {"level2_min": 3, "level3_min": 6, "level3_min_functions": 3}

# Fallback organization thresholds (share of sentences after the first that contain a linker).
ORGANIZATION_FALLBACK = {"level2_min": 0.35, "level3_min": 0.6}


def level_coverage(n_covered: int, n_points: int = 4) -> int:
    if n_covered >= n_points:
        return 3
    if n_covered == n_points - 1:
        return 2
    return 1


def level_development(n_developed: int, n_covered: int) -> int:
    if n_covered == 0:
        return 1
    if n_developed >= max(1, n_covered - 1) and n_developed / n_covered >= 0.75:
        return 3
    if n_developed / n_covered >= 0.4:
        return 2
    return 1


def level_linking(n_devices: int, n_functions: int) -> int:
    t = LINKING_THRESHOLDS
    if n_devices >= t["level3_min"] and n_functions >= t["level3_min_functions"]:
        return 3
    if n_devices >= t["level2_min"]:
        return 2
    return 1


def level_length(seconds: float) -> int:
    t = LENGTH_THRESHOLDS
    if seconds >= t["level3_min_s"]:
        return 3
    if seconds >= t["level2_min_s"]:
        return 2
    return 1


def level_organization_from_ai(organization: str, sequence_logical: bool) -> int:
    if organization == "linked" and sequence_logical:
        return 3
    if organization == "listed" and not sequence_logical:
        return 1
    if organization == "listed":
        return 1
    return 2

# Exam timing (Part 2). Timed and Exam modes give a short grace period after the speaking
# window to finish the sentence and submit; typed answers lock after it.
PREP_SECONDS = 60
SPEAK_SECONDS = 120
GRACE_SECONDS = 15
BUILD_MAX_AUDIO_SECONDS = 180  # Build mode has no limit, but recordings are capped for upload size
