import struct

import pytest

from mtgprint import config, ipp, printer


PT = 25.4 / 72
SIZES = [  # wie aus einer CUPS-PPD für einen Canon PIXMA (Maße in mm)
    {"name": "A4", "w": 210.0, "h": 297.0, "borderless": False},
    {"name": "A4.Borderless", "w": 210.0, "h": 297.0, "borderless": True},
    {"name": "5x7", "w": 127.0, "h": 177.8, "borderless": False},
    {"name": "5x7.Borderless", "w": 127.0, "h": 177.8, "borderless": True},
    {"name": "Letter", "w": 215.9, "h": 279.4, "borderless": False},
]


def _opts(media):
    return [
        {"key": "PageSize", "label": "Media Size", "type": "PickOne", "default": "Letter",
         "choices": [{"value": v["name"], "label": v["name"]} for v in SIZES]},
        {"key": "MediaType", "label": "Media Type", "type": "PickOne", "default": "Stationery",
         "choices": [{"value": v, "label": v} for v in media]},
        {"key": "cupsPrintQuality", "label": "Print Quality", "type": "PickOne", "default": "Normal",
         "choices": [{"value": v, "label": v} for v in ("Draft", "Normal", "High")]},
        {"key": "ColorModel", "label": "Output Mode", "type": "PickOne", "default": "RGB",
         "choices": [{"value": v, "label": v} for v in ("Gray", "RGB")]},
    ]


def test_recommend_glossy_ii_high_a4(monkeypatch):
    monkeypatch.setattr(config, "PRINT_MEDIA_TYPE", "auto")
    monkeypatch.setattr(config, "PRINT_QUALITY", "high")
    canon = ["Stationery", "PhotographicHighGloss", "Photographic", "PhotographicGlossy",
             "PhotographicSemiGloss", "PhotographicMatte", "Envelope"]
    rec = printer.recommended_options(_opts(canon), sizes=SIZES)
    assert rec == {"MediaType": "PhotographicGlossy", "cupsPrintQuality": "High",
                   "PageSize": "A4", "ColorModel": "RGB"}
    # Explizites Glossy II (falls der Drucker es so meldet) hat Vorrang
    rec = printer.recommended_options(_opts(canon + ["ComCanonPhotoPaperPlusGlossyII"]), sizes=SIZES)
    assert rec["MediaType"] == "ComCanonPhotoPaperPlusGlossyII"


def test_media_override_from_env(monkeypatch):
    monkeypatch.setattr(config, "PRINT_MEDIA_TYPE", "photographic-high-gloss")
    rec = printer.recommended_options(_opts(["Stationery", "PhotographicHighGloss", "PhotographicGlossy"]))
    assert rec["MediaType"] == "PhotographicHighGloss"


def test_page_size_follows_paper():
    assert printer.recommended_options(_opts(["Stationery"]), sizes=SIZES)["PageSize"] == "A4"
    assert printer.page_size_for("A4", False, SIZES) == "A4"
    assert printer.page_size_for("13x18", True, SIZES) == "5x7.Borderless"
    assert printer.page_size_for("13x18", False, SIZES) == "5x7"
    assert printer.page_size_for("13x18", True, [s for s in SIZES if s["name"] != "5x7.Borderless"]) is None
    assert printer.page_size_for("13x18", False, [s for s in SIZES if "5x7" not in s["name"]]) is None


def test_ppd_page_size_parsing(tmp_path, monkeypatch):
    ppd = tmp_path / "Q.ppd"
    ppd.write_text('''*PaperDimension 5x7/5 x 7": "360 504"
*ImageableArea 5x7/5 x 7": "9.64 14.17 350.36 489.83"
*PaperDimension 5x7.Borderless/5 x 7" (Borderless): "360 504"
*ImageableArea 5x7.Borderless/5 x 7" (Borderless): "0 0 360 504"
''')
    monkeypatch.setattr(printer, "ppd_path", lambda: ppd)
    sizes = {s["name"]: s for s in printer.ppd_page_sizes()}
    assert sizes["5x7"]["w"] == pytest.approx(127.0) and not sizes["5x7"]["borderless"]
    assert sizes["5x7.Borderless"]["borderless"]


def _attr(tag, name, value):
    n = name.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(value)) + value


def test_ipp_parse_markers_and_collections():
    body = struct.pack(">BBHI", 2, 0, 0, 1) + bytes([0x04])
    body += _attr(0x41, "printer-make-and-model", b"Canon G600 series")
    body += _attr(0x23, "printer-state", struct.pack(">i", 3))
    body += _attr(0x42, "marker-names", b"Black") + _attr(0x42, "", b"Cyan")
    body += _attr(0x21, "marker-levels", struct.pack(">i", 80)) + _attr(0x21, "", struct.pack(">i", 15))
    body += _attr(0x34, "media-col-database", b"") + _attr(0x4A, "", b"media-type") \
        + _attr(0x44, "", b"photographic") + _attr(0x37, "", b"")
    body += _attr(0x44, "media-type-supported", b"stationery") + _attr(0x44, "", b"photographic-glossy")
    body += bytes([0x03])
    status, attrs = ipp.parse_response(body)
    s = ipp.summarize(attrs)
    assert status == 0
    assert s["state"] == "idle"
    assert s["markers"][1] == {"name": "Cyan", "level": 15, "color": "#888888", "type": ""}
    assert s["media_types"] == ["stationery", "photographic-glossy"]
    assert attrs["media-col-database"] == [{"media-type": ["photographic"]}]


def _int(v):
    return struct.pack(">i", v)


def _media_col(name, x, y, margin, mtype, source):
    body = _attr(0x34, name, b"")
    body += _attr(0x4A, "", b"media-size") + _attr(0x34, "", b"")
    body += _attr(0x4A, "", b"x-dimension") + _attr(0x21, "", _int(x))
    body += _attr(0x4A, "", b"y-dimension") + _attr(0x21, "", _int(y))
    body += _attr(0x37, "", b"")
    for side in ("top", "bottom", "left", "right"):
        body += _attr(0x4A, "", f"media-{side}-margin".encode()) + _attr(0x21, "", _int(margin))
    body += _attr(0x4A, "", b"media-type") + _attr(0x44, "", mtype.encode())
    body += _attr(0x4A, "", b"media-source") + _attr(0x44, "", source.encode())
    return body + _attr(0x37, "", b"")


def test_ipp_parse_media_col_ready():
    body = struct.pack(">BBHI", 2, 0, 0, 1) + bytes([0x04])
    body += _media_col("media-col-ready", 12700, 17780, 0, "photographic-glossy", "rear")
    body += _media_col("", 12700, 17780, 340, "photographic-glossy", "rear")  # zweiter Wert
    body += _attr(0x44, "media-ready", b"na_5x7_5x7in")
    body += bytes([0x03])
    _, attrs = ipp.parse_response(body)
    assert attrs["media-col-ready"][0]["media-size"] == [{"x-dimension": [12700], "y-dimension": [17780]}]
    assert attrs["media-ready"] == ["na_5x7_5x7in"]
    ready = ipp.summarize(attrs)["media_col_ready"]
    assert ready[0] == {"w": 127.0, "h": 177.8, "type": "photographic-glossy", "source": "rear", "borderless": True}
    assert ready[1]["borderless"] is False


CANON = ["Stationery", "PhotographicHighGloss", "Photographic", "PhotographicGlossy",
         "PhotographicSemiGloss", "PhotographicMatte", "Envelope"]


def test_media_type_follows_printer(monkeypatch):
    monkeypatch.setattr(config, "PRINT_MEDIA_TYPE", "auto")
    # Der am Drucker registrierte Typ schlägt die Glossy-II-Heuristik ...
    rec = printer.recommended_options(_opts(CANON), "13x18", sizes=SIZES, registered=["photographic-high-gloss"])
    assert rec["MediaType"] == "PhotographicHighGloss"
    # ... ein unbekannter Typ fällt auf die Heuristik zurück
    rec = printer.recommended_options(_opts(CANON), "13x18", sizes=SIZES, registered=["com.vendor-unknown"])
    assert rec["MediaType"] == "PhotographicGlossy"
    # ein explizit gesetzter Typ (.env) hat weiterhin Vorrang
    monkeypatch.setattr(config, "PRINT_MEDIA_TYPE", "photographic-matte")
    rec = printer.recommended_options(_opts(CANON), "13x18", sizes=SIZES, registered=["photographic-high-gloss"])
    assert rec["MediaType"] == "PhotographicMatte"


def test_effective_media_type_beats_saved_preference(monkeypatch):
    monkeypatch.setattr(config, "PRINT_MEDIA_TYPE", "auto")
    monkeypatch.setattr(printer, "ppd_options", lambda: _opts(CANON))
    monkeypatch.setattr(printer, "ppd_page_sizes", lambda: SIZES)
    ready = [{"w": 127.0, "h": 177.8, "type": "photographic-high-gloss", "source": "rear", "borderless": True}]
    monkeypatch.setattr(printer, "printer_attributes", lambda: ({"media_col_ready": ready}, ""))
    saved = {"MediaType": "PhotographicGlossy", "cupsPrintQuality": "Normal"}
    eff = printer.effective_options(saved, "13x18", True)
    assert eff["MediaType"] == "PhotographicHighGloss"   # wie am Drucker registriert
    assert eff["cupsPrintQuality"] == "Normal"           # übrige Vorlieben bleiben
    assert eff["PageSize"] == "5x7.Borderless"
    # Für A4 meldet der Drucker nichts -> gespeicherte Vorliebe gilt
    assert printer.effective_options(saved, "A4")["MediaType"] == "PhotographicGlossy"


def test_paper_check_reports_registered_type(monkeypatch):
    monkeypatch.setattr(printer, "ppd_options", lambda: _opts(CANON))
    ready = [{"w": 127.0, "h": 177.8, "type": "photographic-glossy", "source": "rear", "borderless": False}]
    monkeypatch.setattr(printer, "printer_attributes",
                        lambda: ({"media_ready": ["na_5x7_5x7in"], "media_col_ready": ready}, ""))
    chk = printer.paper_check("13x18")
    assert chk["match"] and chk["types"] == [{"keyword": "photographic-glossy", "choice": "PhotographicGlossy"}]
    assert printer.paper_check("A4")["types"] == []


def test_build_request_roundtrip():
    req = ipp.build_request("ipp://192.168.1.5/ipp/print")
    assert req[:4] == bytes([2, 0, 0, 0x0B])
    assert b"printer-uri" in req and req.endswith(bytes([0x03]))


def test_pwg_size_and_paper_check(monkeypatch):
    assert ipp.pwg_size_mm("na_5x7_5x7in") == pytest.approx((127.0, 177.8))
    assert ipp.pwg_size_mm("jpn_photo-2l_127x177.8mm") == pytest.approx((127.0, 177.8))
    assert ipp.pwg_size_mm("iso_a4_210x297mm") == (210.0, 297.0)
    assert ipp.pwg_size_mm("auto") is None
    monkeypatch.setattr(printer, "printer_attributes", lambda: ({"media_ready": ["iso_a4_210x297mm"]}, ""))
    chk = printer.paper_check("13x18")
    assert chk["known"] and not chk["match"]
    monkeypatch.setattr(printer, "printer_attributes", lambda: ({"media_ready": ["na_5x7_5x7in"]}, ""))
    assert printer.paper_check("13x18")["match"]
