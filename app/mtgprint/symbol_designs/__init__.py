"""Weitere Symbol-Designs (Goblinköpfe in verschiedenen Stilen).

Jedes Modul ``style_*.py`` hier definiert ``STYLE`` (Name des Stils) und ``DESIGNS``:
``{id: {"name", "description", "view": (w, h), "ops": [...], "height_mm"}}`` im Format von
``symbols.SHAPES`` (Primitive: polygon, ellipse, rect). Sie werden automatisch als Profile
registriert (``symbols.PROFILES``).
"""
from __future__ import annotations

import importlib
import pkgutil


def load() -> list[tuple[str, dict]]:
    """Alle Designs als Liste (Stil, Designs), sortiert nach Modulname."""
    out = []
    for m in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if not m.name.startswith("style_"):
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        out.append((getattr(mod, "STYLE", m.name), getattr(mod, "DESIGNS", {})))
    return out
