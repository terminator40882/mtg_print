"""Doppelseitige Karten: eigene Rückseite je Slot, Sortierung, gespiegelter Rückseitendruck."""
import io

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from mtgprint import mpcfill, storage
from mtgprint.layout import double_sided_first, geometry, mirror_geometry, split_slot
from mtgprint.main import app

RED, GREEN, BLUE = (220, 0, 0), (0, 160, 0), (0, 0, 220)


def _png(color, top=None):
    im = Image.new("RGB", (822, 1122), color)
    if top:  # obere Kartenhälfte in anderer Farbe
        ImageDraw.Draw(im).rectangle([0, 0, 821, 560], fill=top)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _upload(c, **colors):
    out = {}
    for name, data in colors.items():
        r = c.post("/api/cards/upload", data={"bleed_mode": "mpc"}, files=[("files", (f"{name}.png", data, "image/png"))])
        out[name] = r.json()["added"][0]
    return out


def _pixmap(c, res, page=0):
    pdf = c.get(res["url"]).content
    return fitz.open(stream=pdf, filetype="pdf")[page].get_pixmap(dpi=127)  # 5 px/mm


def _near(px, color):
    return all(abs(a - b) < 40 for a, b in zip(px, color))


def _at(pix, x, y):
    return pix.pixel(int(x * 5), int(y * 5))


def test_split_and_sort_slots():
    assert split_slot("a|b") == ("a", "b") and split_slot("a") == ("a", None) and split_slot(None) == (None, None)
    assert double_sided_first(["a", None, "b|x", "c", "d|y"]) == ["b|x", "d|y", "a", "c"]


def test_mirror_is_exact_with_offset():
    geo = geometry({"offset_x": 4.0})
    m = mirror_geometry(geo)
    for a, b in zip(geo["slots"], m["slots"]):
        assert b["x"] == pytest.approx(geo["page_w"] - a["x"] - a["w"]) and b["y"] == a["y"]
        assert (b["bleed"]["l"], b["bleed"]["r"]) == (a["bleed"]["r"], a["bleed"]["l"])
    assert m["grid"]["x"] == pytest.approx(min(s["x"] for s in m["slots"]))


def test_back_pdf_only_own_backs_mirrored_and_empty_sheets_skipped():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        k = _upload(c, front=_png(RED), back=_png(GREEN), other=_png(BLUE))
        dfc = f"{k['front']}|{k['back']}"
        pages = [[None] * 9, [dfc, k["other"], *[None] * 7]]
        p = c.put(f"/api/projects/{pid}", json={"pages": pages}).json()
        assert p["pages"] == pages
        s = p["geometry"]["slots"]
        mid = [(q["x"] + q["w"] / 2, q["y"] + q["h"] / 2) for q in s]

        r = c.post(f"/api/projects/{pid}/pdf", json={}).json()
        assert r["pages"] == 1 and r["cards"] == 2 and r["sheets"] == [2]   # leeres Blatt 1 weggelassen
        pix = _pixmap(c, r)
        assert _near(_at(pix, *mid[0]), RED) and _near(_at(pix, *mid[1]), BLUE)

        r = c.post(f"/api/projects/{pid}/pdf", json={"side": "back"}).json()
        assert r["pages"] == 1 and r["cards"] == 1 and r["sheets"] == [2] and "Rueckseiten" in r["file"]
        pix = _pixmap(c, r)
        assert _near(_at(pix, *mid[2]), GREEN)                 # links oben -> rechts oben
        for i in (0, 1, 3, 4, 5, 6, 7, 8):
            assert _near(_at(pix, *mid[i]), (255, 255, 255))
        assert _near(_at(pix, s[0]["x"], 1.0), (255, 255, 255))   # keine Schnittmarken

        r = c.post(f"/api/projects/{pid}/pdf", json={"side": "back", "pages": "1"})
        assert r.status_code == 400 and "Rückseite" in r.json()["detail"]
        assert c.post(f"/api/projects/{pid}/pdf", json={"side": "oben"}).status_code == 400


def _left_edge(pix, y, color):
    """x (mm) des ersten Pixels in ``color`` in der Zeile y (mm)."""
    return next(x for x in range(pix.width) if _near(pix.pixel(x, int(y * pix.height / 297)), color)) * 210 / pix.width


def test_back_shift_default_saved_in_profile_and_only_moves_backs():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        s = c.get("/api/settings").json()
        pp = s["active_print_profile"]
        shift = lambda: c.get("/api/settings").json()["print_profiles"][0]["layout"]["back_shift_x"]  # noqa: E731
        assert shift() == 0.6
        k = _upload(c, front=_png(RED), back=_png(GREEN))
        c.put(f"/api/projects/{pid}", json={"pages": [[f"{k['front']}|{k['back']}", *[None] * 8]]})

        def edges():
            out = []
            for side, color in (("front", RED), ("back", GREEN)):
                pdf = c.get(c.post(f"/api/projects/{pid}/pdf", json={"side": side}).json()["url"]).content
                out.append(_left_edge(fitz.open(stream=pdf, filetype="pdf")[0].get_pixmap(dpi=508), 60, color))  # 20 px/mm
            return out
        base = {}
        for v in (0.0, 0.6, -1.3):
            r = c.put(f"/api/print-profiles/{pp}", json={"layout": {"back_shift_x": v}})
            assert r.status_code == 200 and shift() == v
            base[v] = edges()
        assert base[0.6][0] == base[0.0][0] == base[-1.3][0]                      # Vorderseite bleibt
        assert base[0.6][1] - base[0.0][1] == pytest.approx(0.6, abs=0.06)          # + = rechts
        assert base[-1.3][1] - base[0.0][1] == pytest.approx(-1.3, abs=0.06)
        c.put(f"/api/print-profiles/{pp}", json={"layout": {"back_shift_x": 0.4499}})
        assert shift() == 0.4
        c.put(f"/api/print-profiles/{pp}", json={"layout": {"back_shift_x": 99}})
        assert shift() == 10


def test_old_print_profiles_get_default_back_shift():
    s = storage.get_settings()
    s["print_profiles"][0]["layout"].pop("back_shift_x")
    storage.save_settings(s)
    assert storage.get_settings()["print_profiles"][0]["layout"]["back_shift_x"] == 0.6


def test_landscape_cards_keep_top_on_top_after_turning_the_sheet():
    with TestClient(app) as c:
        s = c.get("/api/settings").json()
        c.put(f"/api/print-profiles/{s['active_print_profile']}", json={"paper": "13x18"})
        pid = c.get("/api/projects").json()[0]["id"]
        k = _upload(c, front=_png(RED, top=BLUE), back=_png(RED, top=GREEN))
        p = c.put(f"/api/projects/{pid}", json={"pages": [[f"{k['front']}|{k['back']}", None]]}).json()
        q = p["geometry"]["slots"][0]
        assert q["rotated"]
        y, left, right = q["y"] + q["h"] / 2, q["x"] + 10, q["x"] + q["w"] - 10
        front = _pixmap(c, c.post(f"/api/projects/{pid}/pdf", json={}).json())
        assert _near(_at(front, left, y), BLUE) and _near(_at(front, right, y), RED)
        back = _pixmap(c, c.post(f"/api/projects/{pid}/pdf", json={"side": "back"}).json())
        assert _near(_at(back, right, y), GREEN) and _near(_at(back, left, y), RED)


def test_deleting_or_merging_cards_keeps_slots_consistent():
    with TestClient(app) as c:
        pid = c.get("/api/projects").json()[0]["id"]
        k = _upload(c, a=_png(RED), b=_png(GREEN), x=_png(BLUE))
        a, b, x = k["a"], k["b"], k["x"]
        c.put(f"/api/projects/{pid}", json={"pages": [[f"{a}|{x}", f"{b}|{x}", f"{a}|unbekannt", f"unbekannt|{x}"]]})
        page = lambda: c.get(f"/api/projects/{pid}").json()["pages"][0][:4]  # noqa: E731
        assert page() == [f"{a}|{x}", f"{b}|{x}", a, None]
        storage.replace_cards_in_projects({x: b})
        assert page() == [f"{a}|{b}", f"{b}|{b}", a, None]
        c.post("/api/cards/delete", json={"ids": [b]})
        assert page() == [a, None, a, None]                    # Rückseite weg bzw. ganze Karte weg


def test_order_backs_ignore_cardback_and_follow_slots():
    order = mpcfill.parse_order(b"""<order><fronts>
      <card><id>F1</id><slots>0,1</slots><name>Token.png</name></card><card><id>F2</id><slots>2</slots><name>B.png</name></card></fronts>
      <backs><card><id>R1</id><slots>0</slots><name>Treasure.png</name></card><card><id>R2</id><slots>1</slots><name>Food.png</name></card>
      <card><id>CB</id><slots>2</slots><name>Back.png</name></card></backs><cardback>CB</cardback></order>""")
    assert [(f["id"], b and b["id"]) for f, b in mpcfill.card_sequence(order)] == [("F1", "R1"), ("F1", "R2"), ("F2", None)]


def test_other_common_cardback_is_not_an_own_back():
    """Gewöhnlicher Kartenrücken, der nicht dem <cardback> entspricht, steht in der XML je Slot unter <backs>."""
    order = mpcfill.parse_order(b"""<order><fronts><card><id>F1</id><slots>0,1,2</slots><name>A.png</name></card></fronts>
      <backs><card><id>P1</id><slots>0,2</slots><name>Proxy the Gathering.jpg</name><query>b:proxy gathering</query></card>
      <card><id>R1</id><slots>1</slots><name>Bog.jpg</name><query>boggart bog</query></card></backs><cardback>CB</cardback></order>""")
    assert [b and b["id"] for _, b in mpcfill.card_sequence(order)] == [None, "R1", None]


def test_import_same_name_on_both_sides_is_not_mixed_up(monkeypatch):
    """Liegt nur die Vorderseite in der Bibliothek, darf sie nicht wegen des Namens zur Rückseite werden."""
    from test_api import _wait_job
    fid, bid = "F" * 33, "R" * 33
    xml = (f"<order><fronts><card><id>{fid}</id><slots>0</slots><name>Token.png</name></card></fronts>"
           f"<backs><card><id>{bid}</id><slots>0</slots><name>Token.png</name></card></backs></order>").encode()

    def fake(drive_id, dest, timeout=60):
        assert drive_id == bid
        p = dest / "x.png"
        p.write_bytes(_png(GREEN))
        return p
    monkeypatch.setattr(mpcfill, "download_drive_image", fake)
    with TestClient(app) as c:
        k = _upload(c, Token=_png(RED))
        jid = c.post("/api/mpcfill/import", files={"file": ("t.xml", xml, "text/xml")}).json()["job_id"]
        res = _wait_job(c, jid)["result"]
        front, back = split_slot(c.get(f"/api/projects/{res['project_id']}").json()["pages"][0][0])
        assert front == k["Token"] and back and back != front and not res["missing"]
