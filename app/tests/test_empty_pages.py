"""Seiten ohne Bild werden weder gedruckt noch ins PDF übernommen (außer mit ``include_empty``)."""
import io

from fastapi.testclient import TestClient
from PIL import Image

from mtgprint import storage
from mtgprint.main import app

E = [None] * 9


def _setup(c):
    buf = io.BytesIO()
    Image.new("RGB", (822, 1122), (90, 40, 40)).save(buf, "PNG")
    cid = c.post("/api/cards/upload", data={"bleed_mode": "mpc"},
                 files=[("files", ("a.png", buf.getvalue(), "image/png"))]).json()["added"][0]
    return cid, c.post("/api/projects", json={"name": "Leer"}).json()["id"]


def test_pages_without_images_are_left_out():
    with TestClient(app) as c:
        cid, pid = _setup(c)
        c.put(f"/api/projects/{pid}", json={"pages": [E, [cid] + E[1:], E, E[1:] + [cid], E]})
        pdf = lambda **kw: c.post(f"/api/projects/{pid}/pdf", json=kw)  # noqa: E731
        r = pdf().json()
        assert r["sheets"] == [2, 4] and r["pages"] == 2 and r["cards"] == 2
        assert pdf(pages="1-3").json()["sheets"] == [2]
        assert pdf(include_empty=True).json()["sheets"] == [1, 2, 3, 4, 5]
        r = pdf(pages="1,3")
        assert r.status_code == 400 and "keine Karten" in r.json()["detail"]
        assert len(c.get(f"/api/projects/{pid}").json()["pages"]) == 5      # im Projekt bleiben sie


def test_page_with_only_missing_images_counts_as_empty():
    with TestClient(app) as c:
        cid, pid = _setup(c)
        p = storage.get_project(pid)
        p["pages"] = [["gibtsnicht"] + E[1:], [cid] + E[1:]]
        storage.save_project(p)
        r = c.post(f"/api/projects/{pid}/pdf", json={}).json()
        assert r["sheets"] == [2] and r["missing"] == ["gibtsnicht"]        # weggelassen, aber gemeldet


def test_print_sends_only_pages_with_images(monkeypatch):
    import fitz
    from mtgprint import config, printer
    monkeypatch.setattr(printer, "configured", lambda *_: True)
    monkeypatch.setattr(printer, "effective_options", lambda *a, **k: {"PageSize": "A4"})
    monkeypatch.setattr(printer, "apply_overrides", lambda o, *_, **k: o)
    monkeypatch.setattr(printer, "raster_dpi", lambda *a, **k: 300)
    sent = []
    monkeypatch.setattr(printer, "print_pdf", lambda path, *a, **k: sent.append(len(fitz.open(path))) or "job-1")
    with TestClient(app) as c:
        cid, pid = _setup(c)
        c.put(f"/api/projects/{pid}", json={"pages": [E, [cid] + E[1:], E]})
        assert c.post(f"/api/projects/{pid}/print", json={}).json()["sheets"] == [2]
        assert sent == [1]
        assert c.post(f"/api/projects/{pid}/print", json={"pages": "1"}).status_code == 400 and sent == [1]
