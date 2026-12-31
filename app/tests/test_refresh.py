"""Nachrüsten alter Karten nach einem Update: ein Lauf gleichzeitig, Zwischenstände, begrenzter Speicher."""
import io
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from mtgprint import imaging, main, storage
from mtgprint.main import DETECT_V, app


@pytest.fixture(autouse=True)
def _reset():
    main._refresh.update(running=False, done=0, total=0, failed=[])
    yield
    assert main._refresh_idle.wait(20)


def _old_library(c, n):
    for i in range(n):
        buf = io.BytesIO()
        Image.new("RGB", (411, 561), (i * 7 % 255, 90, 40)).save(buf, "PNG")
        c.post("/api/cards/upload", data={"bleed_mode": "mpc"}, files=[("files", (f"k{i}.png", buf.getvalue(), "image/png"))])
    cards = storage.get_cards()
    for x in cards.values():
        x["detect_v"] = 7
    storage.save_cards(cards)
    return list(cards)


def test_reloads_share_one_run_and_list_stays_available(monkeypatch):
    monkeypatch.setattr(main, "REFRESH_WAIT_S", 0.05)
    real, gate, lock = main._refresh_card, threading.Event(), threading.Lock()
    state = {"now": 0, "max": 0, "calls": 0}

    def slow(card):
        with lock:
            state["now"] += 1
            state["calls"] += 1
            state["max"] = max(state["max"], state["now"])
        gate.wait(10)
        try:
            return real(card)
        finally:
            with lock:
                state["now"] -= 1
    with TestClient(app) as c:
        ids = _old_library(c, 12)
        monkeypatch.setattr(main, "_refresh_card", slow)
        with ThreadPoolExecutor(9) as ex:           # 9x neu geladen
            res = list(ex.map(lambda _: c.get("/api/cards"), range(9)))
        assert all(r.status_code == 200 and len(r.json()) == 12 for r in res)   # Liste sofort da
        st = c.get("/api/cards/refresh").json()
        assert st["running"] and st["total"] == 12
        cards = storage.get_cards()                 # Name wird währenddessen geändert
        cards[ids[0]]["name"] = "Neu"
        storage.save_cards(cards)
        gate.set()
        assert main._refresh_idle.wait(20)
        assert state["max"] == 1 and state["calls"] == 12
        cards = storage.get_cards()
        assert all(x["detect_v"] == DETECT_V for x in cards.values()) and cards[ids[0]]["name"] == "Neu"


def test_progress_is_saved_in_batches(monkeypatch):
    """Abbruch mittendrin (z.B. Neustart): fertige Karten bleiben fertig."""
    monkeypatch.setattr(main, "REFRESH_BATCH", 3)
    real, n = main._refresh_card, []

    def dies(card):
        n.append(card["id"])
        if len(n) == 8:
            raise SystemExit
        return real(card)
    with TestClient(app) as c:
        _old_library(c, 9)
        monkeypatch.setattr(main, "_refresh_card", dies)
        monkeypatch.setattr(threading, "excepthook", lambda *_: None)
        c.get("/api/cards")
        assert main._refresh_idle.wait(20)
        assert sum(x["detect_v"] == DETECT_V for x in storage.get_cards().values()) == 6
        monkeypatch.setattr(main, "_refresh_card", real)
        c.get("/api/cards")
        assert main._refresh_idle.wait(20) and main._refresh["total"] == 3


def test_changed_settings_win_and_broken_file_is_skipped(monkeypatch):
    real, first = main._refresh_card, []
    with TestClient(app) as c:
        a, b = _old_library(c, 2)
        (storage.config.CARDS_DIR / storage.get_cards()[b]["file"]).write_bytes(b"kaputt")

        def edit_meanwhile(card):
            out = real(card)
            if card["id"] == a and not first:
                first.append(1)
                cards = storage.get_cards()
                cards[a]["rotation"] = 180
                storage.save_cards(cards)
            return out
        monkeypatch.setattr(main, "_refresh_card", edit_meanwhile)
        assert len(c.get("/api/cards").json()) == 2
        assert main._refresh_idle.wait(20)
        card = storage.get_cards()[a]
        assert card["rotation"] == 180 and card["detect_v"] == DETECT_V
        assert c.get("/api/cards/refresh").json()["failed"] == 1


def test_image_work_is_limited_across_requests(monkeypatch):
    monkeypatch.setattr(imaging, "_slots", threading.BoundedSemaphore(2))
    lock, st = threading.Lock(), {"now": 0, "max": 0}

    @imaging._limited
    def work(_):
        with lock:
            st["now"] += 1
            st["max"] = max(st["max"], st["now"])
        time.sleep(0.02)
        with lock:
            st["now"] -= 1
    with ThreadPoolExecutor(12) as ex:
        list(ex.map(work, range(12)))
    assert st["max"] == 2
