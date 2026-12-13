"""Telemetrie-Takte hängen nicht an der Einwilligung beim Setup.

Das Einschalten der Telemetrie im Panel ist ein Hot-Reload ohne neues Setup.
Waren Flush (Momentaufnahmen, Puffer, Bilanz-/Prognosetage, Herzschlag) und
Tagesbilanz nur angemeldet, wenn ``telemetry_enabled`` schon beim Setup an war,
lief nach einem Opt-in bis zum nächsten Neustart keiner davon — die
Momentaufnahmen stauten sich und gingen verloren, Tagesbilanzen fehlten.

Das Setup ist zu groß, um es hier laufen zu lassen; geprüft wird deshalb die
Struktur: Kein ``if`` um die Anmeldung der Takte fragt die Einwilligung ab,
und die Takte prüfen sie selbst bei jedem Lauf (``_telemetry_an``).
"""

from __future__ import annotations

import ast
from pathlib import Path

QUELLE = (
    Path(__file__).resolve().parents[1]
    / "custom_components" / "eeg_energy_optimizer" / "__init__.py"
)


def _baum():
    baum = ast.parse(QUELLE.read_text(encoding="utf-8"))
    for knoten in ast.walk(baum):
        for kind in ast.iter_child_nodes(knoten):
            kind._eltern = knoten  # type: ignore[attr-defined]
    return baum


def _umschliessende_ifs(knoten):
    while (knoten := getattr(knoten, "_eltern", None)) is not None:
        if isinstance(knoten, ast.If):
            yield knoten
        if isinstance(knoten, ast.AsyncFunctionDef) and knoten.name == "_async_setup_entry":
            return


def _anmeldung(baum, helfer: str, takt: str):
    for knoten in ast.walk(baum):
        if (
            isinstance(knoten, ast.Call)
            and isinstance(knoten.func, ast.Name)
            and knoten.func.id == helfer
            and any(isinstance(a, ast.Name) and a.id == takt for a in knoten.args)
        ):
            return knoten
    raise AssertionError(f"{helfer}(…, {takt}, …) nicht gefunden")


def _fragt_einwilligung(test: ast.expr) -> bool:
    namen = {n.id for n in ast.walk(test) if isinstance(n, ast.Name)}
    return bool(namen & {"cfg_enabled", "CONF_TELEMETRY_ENABLED", "_telemetry_an"})


def test_takte_werden_ohne_einwilligung_beim_setup_angemeldet():
    baum = _baum()
    for helfer, takt in (
        ("async_track_time_interval", "_telemetry_flush"),
        ("async_track_time_change", "_tagesbilanz_cycle"),
    ):
        aufruf = _anmeldung(baum, helfer, takt)
        for wenn in _umschliessende_ifs(aufruf):
            assert not _fragt_einwilligung(wenn.test), (
                f"{takt} wird nur bei Einwilligung im Setup angemeldet "
                f"(Zeile {wenn.lineno}) — ein Opt-in im Betrieb bliebe ohne Wirkung"
            )


def test_takte_pruefen_die_einwilligung_live():
    baum = _baum()
    for name in ("_telemetry_flush", "_tagesbilanz_cycle", "_bilanz_melden"):
        funk = next(
            k for k in ast.walk(baum)
            if isinstance(k, ast.AsyncFunctionDef) and k.name == name
        )
        aufrufe = {
            k.func.id for k in ast.walk(funk)
            if isinstance(k, ast.Call) and isinstance(k.func, ast.Name)
        }
        assert "_telemetry_an" in aufrufe, f"{name} prüft die Einwilligung nicht live"
