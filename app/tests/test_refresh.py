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


def _bordered(split=False):
    """MPC-Karte mit schwarzem Rand; ``split``: Farbkante mitten durch den Platz des Symbols."""
    im = Image.new("RGB", (822, 1122), (0, 0, 0))
    im.paste((150, 60, 40), (70, 70, 752, 1010))
    if split:
        im.paste((255, 255, 255), (725, 1011, 822, 1122))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


@pytest.mark.parametrize("legacy", ["one_symbol", "without_izzet"])
def test_new_symbol_reuses_known_place_without_opening_images(monkeypatch, legacy):
    """Kommt ein Symbol dazu, wird sein Platz aus dem eines geprüften abgeleitet; nur Sonderfälle neu analysiert."""
    import json
    from mtgprint import symbols
    with TestClient(app) as c:
        ids = {}
        for name, data, rot in (("a", _bordered(), 0), ("b", _bordered(), 90), ("c", _bordered(), 180),
                                ("d", _bordered(), 270), ("split", _bordered(True), 0)):
            cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                         files=[("files", (f"{name}.png", data, "image/png"))]).json()
            ids[name] = cid["added"][0] if cid["added"] else None
            if rot or not ids[name]:   # gleiches Bild: Karte in anderer Drehung als eigene Karte ablegen
                cards = storage.get_cards()
                new = {**cards[ids["a"]], "id": f"rot{rot}", "rotation": rot, "phash": f"rot{rot}"}
                cards[new["id"]] = main._refresh_card(new)
                storage.save_cards(cards)
                ids[name] = new["id"]
        full = {k: v["symbol_places"] for k, v in storage.get_cards().items()}
        assert full[ids["split"]]["goblin"]["ink"]["split"] is not None

        cards = storage.get_cards()
        keep = ["goblin"] if legacy == "one_symbol" else ["goblin", "skull"]
        for x in cards.values():
            x["symbol_key"] = json.dumps([*(symbols.cache_key(symbols.PLACEMENT_PROFILES[k]) for k in keep), "overlay"])
            places = x.pop("symbol_places")
            if legacy == "one_symbol":     # Format vor mehreren Symbolen
                x.update(symbol_box=places["goblin"]["box"], symbol_ink=places["goblin"]["ink"],
                         symbol_badge=places["goblin"]["badge"])
            else:
                x["symbol_places"] = {k: places[k] for k in keep}
        storage.save_cards(cards)
        real, opened = main._refresh_card, []

        def count(card):
            opened.append(card["id"])
            return real(card)
        monkeypatch.setattr(main, "_refresh_card", count)
        c.get("/api/cards")
        assert main._refresh_idle.wait(20)
        assert opened == [ids["split"]]                       # nur die zweigeteilte Karte
        for cid, card in storage.get_cards().items():
            assert card["symbol_key"] == main._symbol_key()
            for k, p in full[cid].items():
                got = card["symbol_places"][k]
                assert got["ink"] == p["ink"] and got["box"] == pytest.approx(p["box"], abs=0.0006), (cid, k)
        opened.clear()
        c.get("/api/cards")
        assert opened == []


def test_changed_analysis_still_reanalyses_everything(monkeypatch):
    with TestClient(app) as c:
        _old_library(c, 3)
        real, n = main._refresh_card, []
        monkeypatch.setattr(main, "_refresh_card", lambda card: n.append(1) or real(card))
        c.get("/api/cards")
        assert main._refresh_idle.wait(20) and len(n) == 3
