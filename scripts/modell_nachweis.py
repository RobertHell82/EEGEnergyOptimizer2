"""Nachweis der Modelländerungen (chamo/README.md § 1–7) über das ganze Raster.

    python scripts/modell_nachweis.py [--jeder N] [--prozesse 8] [--json ausgabe.json]

Rechnet jede Regel aus ``tests/modell_nachweis.py`` über alle Korpus-Pläne
und Varianten (Wetter, Start-Ladestand, Ladeleistung) — einmal mit unserem
Code, einmal mit der jeweiligen Änderung zurückgebaut — und druckt je Regel,
wie oft sie verletzt wird, mit den schlimmsten Fundstellen. Die Tests in
``tests/test_modell_nachweis.py`` prüfen eine Auswahl davon bei jedem Lauf;
dieses Skript ist die Vollmessung, etwa vor einem Abgleich mit Harald.

Läuft aus dem Repo-Wurzelverzeichnis (wegen der HA-Stubs in conftest.py).
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

WURZEL = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WURZEL))

import conftest  # noqa: E402,F401 — HA-Stubs, bevor die Integration geladen wird
from tests import modell_nachweis as mn  # noqa: E402

WETTER = (1.0, 0.6, 0.3, 0.1)
SOCS = (None, 25.0, 85.0)

# Regel → (Abschnitte, deren Rückbau sie verletzen soll; Szenario-Raster; Prüfung)
# Die Prüfung liefert eine Zahl: 0 = eingehalten, > 0 = verletzt (Größe = wie arg).


def _raster(plaene, wetter_liste=WETTER, soc_liste=SOCS, c_liste=(None,),
            ziel_liste=(0.0,), heizstab=False):
    for plan in plaene:
        for wetter in wetter_liste:
            for soc in soc_liste:
                for c in c_liste:
                    for ziel in ziel_liste:
                        yield mn.Szenario(
                            plan=plan, wetter=wetter, soc=soc, c_rate=c,
                            ladeziel=ziel, heizstab=heizstab,
                        )


def _pruefe_loesbar(s, rueckbau):
    try:
        mn.rechne(mn.inputs_fuer(s), rueckbau)
        return 0.0
    except Exception as e:  # noqa: BLE001
        if mn.unloesbar(e) or rueckbau == "7":
            return 1.0
        raise


def _pruefe_zukauf(s, rueckbau):
    try:
        return max(0.0, mn.zukaufzwang_kwh(s, rueckbau))
    except Exception as e:  # noqa: BLE001
        if mn.unloesbar(e):
            return float("nan")
        raise


def _pruefe_ladeziel(s, rueckbau):
    i = mn.inputs_fuer(s)
    try:
        plan = mn.rechne(i, rueckbau)
    except Exception as e:  # noqa: BLE001
        if mn.unloesbar(e):
            return float("nan")
        raise
    return mn.einspeisung_trotz_verfehltem_ladeziel_kwh(plan, i)


def _pruefe_heizstab(s, rueckbau):
    plan = mn.rechne(mn.inputs_fuer(s), rueckbau)
    return max(0.0, mn.heizstab_ohne_ueberschuss_kw(plan) - 0.1)


def regeln(plaene):
    return {
        "loesbar": (
            "Es gibt immer einen Fahrplan",
            ("2", "2a", "4", "7"),
            list(_raster(plaene, c_liste=(None, 0.25, 0.15))),
            _pruefe_loesbar,
        ),
        "zukaufzwang": (
            "Vorgaben erzwingen keinen Zukauf (kWh)",
            ("2", "2b", "4"),
            list(_raster(plaene, ziel_liste=(0.0, 100.0))),
            _pruefe_zukauf,
        ),
        "ladeziel": (
            "Keine Einspeisung vor verfehltem Ladeziel (kWh)",
            ("2c",),
            list(_raster(plaene, wetter_liste=(1.0, 0.6, 0.3), ziel_liste=(100.0,))),
            _pruefe_ladeziel,
        ),
        "heizstab": (
            "Heizstab nur aus PV-Überschuss (kW)",
            ("1",),
            list(_raster(plaene, wetter_liste=(1.0, 0.6, 0.3), soc_liste=(None, 85.0), heizstab=True)),
            _pruefe_heizstab,
        ),
    }


def _aufgabe(arg):
    regel, s, rueckbau = arg
    _, _, _, pruefe = regeln_cache[regel]
    try:
        return regel, s, rueckbau, pruefe(s, rueckbau), None
    except Exception as e:  # noqa: BLE001
        return regel, s, rueckbau, None, f"{type(e).__name__}: {str(e)[:100]}"


regeln_cache: dict = {}


def _init(jeder):
    import logging
    logging.disable(logging.WARNING)  # Preis-Hinweise je Plan wären hier nur Rauschen
    regeln_cache.update(regeln(mn.korpus_plaene(jeder)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--jeder", type=int, default=1, help="nur jeden N-ten Korpus-Plan")
    ap.add_argument("--prozesse", type=int, default=8)
    ap.add_argument("--json", type=pathlib.Path)
    ap.add_argument("--regeln", help="nur diese Regeln, mit Komma getrennt")
    args = ap.parse_args()

    _init(args.jeder)
    if args.regeln:
        for name in set(regeln_cache) - set(args.regeln.split(",")):
            del regeln_cache[name]
    aufgaben = [
        (name, s, rb)
        for name, (_, rueckbauten, szenarien, _) in regeln_cache.items()
        for s in szenarien
        for rb in (None, *rueckbauten)
    ]
    print(f"{len(aufgaben)} Rechnungen …", flush=True)
    with ProcessPoolExecutor(args.prozesse, initializer=_init, initargs=(args.jeder,)) as ex:
        ergebnisse = list(ex.map(_aufgabe, aufgaben, chunksize=4))

    tab = defaultdict(list)
    for regel, s, rb, wert, fehler in ergebnisse:
        tab[(regel, rb)].append((s, wert, fehler))

    ausgabe = []
    for regel, (titel, rueckbauten, szenarien, _) in regeln_cache.items():
        print(f"\n## {titel} — {len(szenarien)} Szenarien")
        for rb in (None, *rueckbauten):
            zeilen = tab[(regel, rb)]
            verletzt = [(s, w) for s, w, f in zeilen if w is not None and w == w and w > 1e-6]
            nan = sum(1 for _, w, _ in zeilen if w is not None and w != w)
            fehler = [(s, f) for s, _, f in zeilen if f]
            wer = "unser Code" if rb is None else f"§ {rb} zurückgebaut"
            print(f"  {wer:22} verletzt {len(verletzt):4}"
                  + (f", unlösbar {nan}" if nan else "")
                  + (f", Fehler {len(fehler)}" if fehler else ""))
            for s, w in sorted(verletzt, key=lambda x: -x[1])[:5]:
                print(f"      {w:7.2f}  {s.name}")
            for s, f in fehler[:3]:
                print(f"      FEHLER {s.name}: {f}")
            ausgabe.append({
                "regel": regel, "rueckbau": rb, "szenarien": len(zeilen),
                "verletzt": [{"szenario": s.name, "wert": w} for s, w in verletzt],
                "unloesbar": nan, "fehler": [{"szenario": s.name, "fehler": f} for s, f in fehler],
            })
    if args.json:
        args.json.write_text(json.dumps(ausgabe, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
