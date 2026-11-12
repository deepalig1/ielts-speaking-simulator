"""Recorded answers: WAV handling and Whisper transcription.

Audio is only ever held in memory. It is trimmed to the time limit, sent to the
transcription API, and then dropped; nothing is written to disk or logged.
"""
from __future__ import annotations

import io
import wave

TRANSCRIBE_MODEL = "whisper-1"
LONG_PAUSE_SECONDS = 2.0


def wav_duration(data: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            return w.getnframes() / float(w.getframerate())
    except Exception:
        return None


def trim_wav(data: bytes, max_seconds: float) -> tuple[bytes, bool]:
    """Keep only the first max_seconds of a WAV recording. Returns (data, was_trimmed)."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            params = w.getparams()
            keep = int(max_seconds * w.getframerate())
            if w.getnframes() <= keep:
                return data, False
            frames = w.readframes(keep)
        out = io.BytesIO()
        with wave.open(out, "wb") as o:
            o.setparams(params)
            o.writeframes(frames)
        return out.getvalue(), True
    except Exception:
        return data, False


def _get(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def pause_summary(words: list) -> dict:
    """Count silences between words. Whisper drops fillers like 'um', so long gaps are
    the best available sign of hesitation."""
    gaps = []
    for prev, cur in zip(words, words[1:]):
        start, end = _get(cur, "start"), _get(prev, "end")
        if start is not None and end is not None:
            gaps.append(float(start) - float(end))
    long_gaps = [g for g in gaps if g >= LONG_PAUSE_SECONDS]
    return {
        "long_pauses": len(long_gaps),
        "longest_pause": round(max(gaps), 1) if gaps else 0.0,
    }


def transcribe(data: bytes, api_key: str, timeout: float = 60.0):
    """Return (result, error). result = {"text", "duration", "pauses"}."""
    if not api_key:
        return None, "no API key configured"
    try:
        from openai import OpenAI

        client = OpenAI(api_key=api_key, timeout=timeout, max_retries=1)
        common = dict(model=TRANSCRIBE_MODEL, file=("answer.wav", data, "audio/wav"),
                      language="en", response_format="verbose_json")
        try:
            resp = client.audio.transcriptions.create(timestamp_granularities=["word"], **common)
        except Exception as exc:  # older models or SDKs may not support word timings
            if "timestamp" not in str(exc).lower():
                raise
            resp = client.audio.transcriptions.create(**common)
        text = (_get(resp, "text") or "").strip()
        words = _get(resp, "words") or []
        return {
            "text": text,
            "duration": _get(resp, "duration"),
            "pauses": pause_summary(words) if words else None,
        }, None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"[:300]
