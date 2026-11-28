"""Learner profiles saved in Supabase (Postgres) through its REST API.

A learner is identified by a nickname and a 4-digit PIN, hashed into an id, so no real
names or accounts are needed. Each learner is one row: {id, data (JSON), updated_at}.
If SUPABASE_URL / SUPABASE_KEY are not configured, or the database cannot be reached,
profiles are kept for the current browser session only and the app says so.

Table (run once in the Supabase SQL editor):
    create table if not exists learners (
      id text primary key, data jsonb not null, updated_at timestamptz not null default now());
    alter table learners enable row level security;
The app uses the secret (service role) key server-side, so no browser can read the table.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

TABLE = "learners"


def learner_id(nickname: str, pin: str) -> str:
    raw = f"{nickname.strip().lower()}:{pin.strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


class Store:
    """Supabase-backed store with an in-memory fallback (per browser session)."""

    def __init__(self, url: str | None, key: str | None, memory: dict):
        self.url = (url or "").rstrip("/")
        self.key = key or ""
        self.memory = memory          # st.session_state dict used as the fallback
        self.last_error: str | None = None

    @property
    def online(self) -> bool:
        return bool(self.url and self.key)

    def _headers(self, with_bearer: bool = True) -> dict:
        h = {"apikey": self.key, "Content-Type": "application/json"}
        if with_bearer:
            h["Authorization"] = f"Bearer {self.key}"
        return h

    def _request(self, method: str, path: str, **kw):
        import requests

        endpoint = f"{self.url}/rest/v1/{path}"
        extra = kw.pop("headers", {})
        resp = requests.request(method, endpoint, headers={**self._headers(), **extra},
                                timeout=10, **kw)
        if resp.status_code == 401:  # newer secret keys may not accept a bearer header
            resp = requests.request(method, endpoint, headers={**self._headers(False), **extra},
                                    timeout=10, **kw)
        resp.raise_for_status()
        return resp

    def load(self, lid: str) -> dict | None:
        if self.online:
            try:
                resp = self._request("GET", f"{TABLE}?id=eq.{lid}&select=data")
                rows = resp.json()
                self.last_error = None
                return rows[0]["data"] if rows else None
            except Exception as exc:  # fall back to this session's copy
                self.last_error = f"{type(exc).__name__}: {exc}"[:200]
        return self.memory.get(lid)

    def save(self, profile: dict) -> bool:
        """Save a profile. Returns True if it reached the database."""
        profile = dict(profile)
        profile["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.memory[profile["id"]] = json.loads(json.dumps(profile, default=str))
        if profile.get("tour") or not self.online:
            return False  # reviewer tours are never stored
        try:
            self._request("POST", TABLE, data=json.dumps({"id": profile["id"], "data": profile},
                                                         default=str),
                          headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
            self.last_error = None
            return True
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"[:200]
            return False
