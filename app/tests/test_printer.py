import struct
from pathlib import Path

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
    monkeypatch.setitem(config.PRINTERS["inkjet"], "media_type", "auto")
    monkeypatch.setitem(config.PRINTERS["inkjet"], "quality", "high")
    canon = ["Stationery", "PhotographicHighGloss", "Photographic", "PhotographicGlossy",
             "PhotographicSemiGloss", "PhotographicMatte", "Envelope"]
    rec = printer.recommended_options(_opts(canon), sizes=SIZES)
    assert rec == {"MediaType": "PhotographicGlossy", "cupsPrintQuality": "High",
                   "PageSize": "A4", "ColorModel": "RGB"}
    # Explizites Glossy II (falls der Drucker es so meldet) hat Vorrang
    rec = printer.recommended_options(_opts(canon + ["ComCanonPhotoPaperPlusGlossyII"]), sizes=SIZES)
    assert rec["MediaType"] == "ComCanonPhotoPaperPlusGlossyII"


def test_media_override_from_env(monkeypatch):
    monkeypatch.setitem(config.PRINTERS["inkjet"], "media_type", "photographic-high-gloss")
    rec = printer.recommended_options(_opts(["Stationery", "PhotographicHighGloss", "PhotographicGlossy"]))
    assert rec["MediaType"] == "PhotographicHighGloss"


def test_laser_keeps_printer_media_type(monkeypatch):
    monkeypatch.setitem(config.PRINTERS["laser"], "media_type", "auto")
    media = ["Stationery", "PhotographicGlossy", "Cardstock"]
    rec = printer.recommended_options(_opts(media), sizes=SIZES, pid="laser")
    assert "MediaType" not in rec and rec["PageSize"] == "A4" and rec["cupsPrintQuality"] == "High"
    # ausdrücklich gesetzter Papiertyp wird auch beim Laser übernommen
    monkeypatch.setitem(config.PRINTERS["laser"], "media_type", "Cardstock")
    assert printer.recommended_options(_opts(media), sizes=SIZES, pid="laser")["MediaType"] == "Cardstock"


def test_printer_registry(monkeypatch):
    monkeypatch.setitem(config.PRINTERS["laser"], "ip", "192.168.2.51")
    monkeypatch.setitem(config.PRINTERS["laser"], "uri", "")
    assert config.printer_uri("laser") == "ipp://192.168.2.51:631/ipp/print"
    assert printer.ppd_path("laser").name == f"{config.PRINTERS['laser']['queue']}.ppd"
    assert printer.status_basic("laser")["label"] == "Laserdrucker"
    assert config.MODES == {"normal": "inkjet", "foil": "laser"}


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
    monkeypatch.setattr(printer, "ppd_path", lambda pid="inkjet": ppd)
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
    assert attrs["media-col-database"] == ["<collection>"]


def test_build_request_roundtrip():
    req = ipp.build_request("ipp://192.168.1.5/ipp/print")
    assert req[:4] == bytes([2, 0, 0, 0x0B])
    assert b"printer-uri" in req and req.endswith(bytes([0x03]))


def test_pwg_size_and_paper_check(monkeypatch):
    assert ipp.pwg_size_mm("na_5x7_5x7in") == pytest.approx((127.0, 177.8))
    assert ipp.pwg_size_mm("jpn_photo-2l_127x177.8mm") == pytest.approx((127.0, 177.8))
    assert ipp.pwg_size_mm("iso_a4_210x297mm") == (210.0, 297.0)
    assert ipp.pwg_size_mm("auto") is None
    monkeypatch.setattr(printer, "printer_attributes", lambda pid="inkjet": ({"media_ready": ["iso_a4_210x297mm"]}, ""))
    chk = printer.paper_check("13x18")
    assert chk["known"] and not chk["match"]
    monkeypatch.setattr(printer, "printer_attributes", lambda pid="inkjet": ({"media_ready": ["na_5x7_5x7in"]}, ""))
    assert printer.paper_check("13x18")["match"]


def test_laser_prints_black_only(monkeypatch):
    monkeypatch.setitem(config.PRINTERS["laser"], "color", "gray")
    opts = _opts(["Stationery"])  # ColorModel: Gray / RGB
    assert printer.recommended_options(opts, sizes=SIZES, pid="laser")["ColorModel"] == "Gray"
    assert printer.recommended_options(opts, sizes=SIZES, pid="inkjet")["ColorModel"] == "RGB"
    monkeypatch.setattr(printer, "ppd_options", lambda pid="inkjet": opts)
    monkeypatch.setattr(printer, "ppd_page_sizes", lambda pid="inkjet": SIZES)
    # gespeichertes "RGB" und Auswahl im Druckdialog werden beim Laser ignoriert
    eff = printer.effective_options({"ColorModel": "RGB"}, pid="laser")
    assert eff["ColorModel"] == "Gray"
    assert printer.apply_overrides(eff, {"ColorModel": "RGB"}, pid="laser")["ColorModel"] == "Gray"
    assert printer.effective_options({"ColorModel": "Gray"}, pid="inkjet")["ColorModel"] == "Gray"
    # lp bekommt zusätzlich print-color-mode=monochrome
    calls = []
    monkeypatch.setattr(printer, "queue_valid", lambda pid="inkjet": True)
    monkeypatch.setattr(printer, "_run", lambda cmd, timeout=30: calls.append(cmd) or type(
        "R", (), {"returncode": 0, "stdout": "request id is Laserdrucker-7 (1 file(s))", "stderr": ""})())
    assert printer.print_pdf(Path("x.pdf"), eff, pid="laser") == "Laserdrucker-7"
    assert "print-color-mode=monochrome" in calls[-1] and "ColorModel=Gray" in calls[-1]
    printer.print_pdf(Path("x.pdf"), {}, pid="inkjet")
    assert "print-color-mode=monochrome" not in calls[-1]


def test_gray_choice_variants():
    ch = lambda *v: [{"value": x, "label": x} for x in v]  # noqa: E731
    assert printer.gray_choice(ch("RGB", "FastGray", "Gray")) == "Gray"
    assert printer.gray_choice(ch("RGB", "FastGray")) == "FastGray"
    assert printer.gray_choice(ch("CMYK", "BlackOnly")) == "BlackOnly"
    assert printer.gray_choice(ch("RGB", "CMYK")) is None


def test_saved_page_size_only_as_fallback(monkeypatch):
    opts = _opts(["Stationery"])
    monkeypatch.setattr(printer, "ppd_options", lambda pid="inkjet": opts)
    monkeypatch.setattr(printer, "ppd_page_sizes", lambda pid="inkjet": SIZES)
    # passende Größe gemeldet -> Layout gewinnt, gespeicherte wird ignoriert
    assert printer.effective_options({"PageSize": "Letter"}, "A4")["PageSize"] == "A4"
    # keine passende Größe (kein 13x18 randlos ohne 5x7) -> gespeicherte als Rückfall
    no57 = [x for x in SIZES if not x["name"].startswith("5x7")]
    monkeypatch.setattr(printer, "ppd_page_sizes", lambda pid="inkjet": no57)
    assert "PageSize" not in printer.effective_options({}, "13x18", True)
    assert printer.effective_options({"PageSize": "Letter"}, "13x18", True)["PageSize"] == "Letter"
