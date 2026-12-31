"""Langlaufende Hintergrundaufgaben (z.B. MPC-Fill-Import) mit Fortschritt – nur im Speicher."""
from __future__ import annotations

import threading
import time
import uuid
from copy import deepcopy

KEEP_S = 3600          # fertige Aufgaben so lange abrufbar
_lock = threading.Lock()
_jobs: dict[str, dict] = {}


def _prune() -> None:
    now = time.time()
    for jid in [j for j, v in _jobs.items() if v["state"] != "running" and now - v["updated"] > KEEP_S]:
        del _jobs[jid]


def create(kind: str, total: int = 0, **fields) -> str:
    jid = uuid.uuid4().hex[:16]
    with _lock:
        _prune()
        _jobs[jid] = {"id": jid, "kind": kind, "state": "running", "total": total, "done": 0,
                      "current": "", "error": "", "result": None, "cancel": False,
                      "created": time.time(), "updated": time.time(), **fields}
    return jid


def update(jid: str, **fields) -> None:
    with _lock:
        j = _jobs.get(jid)
        if j:
            j.update(fields)
            j["updated"] = time.time()


def append(jid: str, key: str, item) -> None:
    with _lock:
        j = _jobs.get(jid)
        if j:
            j.setdefault(key, []).append(item)
            j["updated"] = time.time()


def incr(jid: str, key: str, n: int = 1) -> None:
    with _lock:
        j = _jobs.get(jid)
        if j:
            j[key] = j.get(key, 0) + n
            j["updated"] = time.time()


def get(jid: str) -> dict | None:
    with _lock:
        j = _jobs.get(jid)
        return deepcopy(j) if j else None


def cancel(jid: str) -> bool:
    with _lock:
        j = _jobs.get(jid)
        if not j:
            return False
        if j["state"] == "running":
            j["cancel"] = True
            j["updated"] = time.time()
        return True


def cancelled(jid: str) -> bool:
    with _lock:
        j = _jobs.get(jid)
        return bool(j and j["cancel"])
