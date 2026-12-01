"""Nachweis der Modelländerungen in ``chamo/opt_highs.py`` (README § 1–7).

Zwei Arten von Tests, beide über echte Pläne aus dem Replay-Korpus:

* **Gegenproben** (``test_gegenprobe``): Für jede Änderung ein echtes Szenario,
  in dem der Rückbau auf Haralds Stand (bzw. auf den Stand vor unserer
  Korrektur) die Regel verletzt — und unser Code sie im selben Szenario
  einhält. Das belegt, dass die Änderung gebraucht wird, und dass die Regel
  den Fehler überhaupt sieht. Gefunden mit ``scripts/modell_nachweis.py``
  über 1104–2384 Szenarien (01.12.2026):

  ============  =================================  ====================
  Abschnitt     Regel                              Rückbau verletzt
  ============  =================================  ====================
  § 1           Heizstab nur aus PV-Überschuss      11 von 552
  § 2           kein Zukaufzwang                    79 von 192 (jeder 15. Plan)
  § 2           immer ein Fahrplan (0,15–0,25 C)    9 von 288
  § 2a          immer ein Fahrplan                  4 von 288
  § 2b          kein Zukaufzwang                    18 von 192
  § 2c          keine Einspeisung vor verfehltem    7 von 72
                Ladeziel
  § 4           immer ein Fahrplan (dunkler Tag)    30 von 288
  § 7           immer ein Fahrplan (< 0,2 C)        84 von 288
  ============  =================================  ====================

  Unser Code: in keinem einzigen Szenario verletzt.

* **Regeln** (``test_regel_*``): Unser Code hält die Regeln über ein Raster
  aus Korpus-Plänen × Wetter × Ladestand × Ladeleistung ein. Standardmäßig
  jeder 10. Plan; ``EEG_KORPUS_VOLL=1`` nimmt alle.

Bei einem Abgleich mit Harald: Regeln müssen grün bleiben, egal wie er es
löst. Eine Gegenprobe, deren Rückbau-Stelle es nicht mehr gibt, wird
übersprungen — dann ist zu prüfen, ob sein neuer Stand die Regel von sich aus
einhält (dann fällt unsere LOCAL CHANGE weg) oder neu gefasst werden muss.

§ 3 (Ladeziel) und § 5 (Netzladen) sind Wünsche, keine Modellfehler — sie
haben keine Gegenprobe, ihre Regeln stehen in ``test_ladeziel.py``,
``test_netzladen*.py`` und ``test_replay_korpus.py``. § 6 (Solver-Status)
ändert keine Rechnung, nur die Fehlermeldung.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("pandas")
pytest.importorskip("highspy")

from . import modell_nachweis as mn  # noqa: E402

S = mn.Szenario
ANSFELDEN = "fixture:fahrplan_ansfelden_2026-09-21.json"


# ---------------------------------------------------------------------------
# Gegenproben: (Abschnitt, Regel, Szenario)
# ---------------------------------------------------------------------------

GEGENPROBEN = [
    # § 1 — Grünbach 14.09.2026: das LP fütterte das Haus aus der Batterie und
    # den Heizstab aus der PV; netto wanderte gespeicherte Energie in die Wärme.
    ("1", "heizstab", S("fronius-a_2026-10-20_160224.json.gz", heizstab=True)),
    # § 2 — Ansfelden 21.09.2026: Haralds Schalter max_blackout_reserve = 0
    # wirkt nur in Defizit-Slots; in Überschuss-Slots hält die Reserve weiter
    # Energie fest, und das Haus kauft zu.
    ("2", "zukaufzwang", S(ANSFELDEN)),
    ("2", "zukaufzwang", S("sigenergy-a_2026-10-30_160125.json.gz", soc=25.0, ladeziel=100.0)),
    # § 2 — Ansfelden 22.09.2026: die Schranke kennt keine Ladeleistung,
    # bei wenig Ladeleistung und viel PV gibt es keinen Fahrplan.
    ("2", "loesbar", S("kostal-a_2026-10-28_110255.json.gz", c_rate=0.15)),
    ("2a", "loesbar", S(ANSFELDEN, soc=25.0)),
    # § 2b — 08.10.2026: Schranke am Slot-Beginn verbot die Entladung im Slot,
    # das Haus kaufte seine Last zu.
    ("2b", "zukaufzwang", S("sigenergy-a_2026-10-30_160125.json.gz", ladeziel=100.0)),
    ("2b", "zukaufzwang", S("fronius-c_2026-10-30_205601.json.gz", soc=85.0, ladeziel=100.0)),
    # § 2c — Linz 26.10.2026: pauschale 8 % Verlust lagen unter dem, was das LP
    # erreicht; es verkaufte die Differenz, das Ladeziel blieb verfehlt.
    ("2c", "ladeziel", S("fronius-c_2026-10-30_205601.json.gz", ladeziel=100.0)),
    ("2c", "ladeziel", S("sigenergy-a_2026-10-30_160125.json.gz", ladeziel=100.0)),
    # § 4 — 12.10.2026: dunkler Horizont, Batterie unter halb — „halb voll am
    # Ende“ war nicht erreichbar, kein Fahrplan.
    ("4", "loesbar", S("fronius-b_2026-10-28_155723.json.gz", wetter=0.1, soc=25.0)),
    # § 7 — 29.11.2026 (Fronius, 33 kWh an 5 kW): unter 0,2 C wurde die
    # Obergrenze der zweiten Verluststufe negativ, das Modell nicht baubar.
    ("7", "loesbar", S("fronius-a_2026-10-20_045723.json.gz", c_rate=0.15)),
]


def _verletzung(regel: str, s: mn.Szenario, rueckbau: str | None) -> float:
    """Wie stark die Regel verletzt ist (0 = eingehalten)."""
    if regel == "loesbar":
        try:
            mn.rechne(mn.inputs_fuer(s), rueckbau)
        except Exception as fehler:  # noqa: BLE001
            if rueckbau is None:
                raise
            # § 7 scheitert schon beim Bau des Modells (lb > ub), nicht im Solver.
            assert rueckbau == "7" or mn.unloesbar(fehler), fehler
            return 1.0
        return 0.0
    if regel == "zukaufzwang":
        return max(0.0, mn.zukaufzwang_kwh(s, rueckbau))
    if regel == "ladeziel":
        i = mn.inputs_fuer(s)
        return mn.einspeisung_trotz_verfehltem_ladeziel_kwh(mn.rechne(i, rueckbau), i)
    if regel == "heizstab":
        return max(0.0, mn.heizstab_ohne_ueberschuss_kw(mn.rechne(mn.inputs_fuer(s), rueckbau)) - 0.1)
    raise ValueError(regel)


@pytest.mark.parametrize(
    ("abschnitt", "regel", "szenario"),
    GEGENPROBEN,
    ids=[f"§{a}-{r}-{s.name}" for a, r, s in GEGENPROBEN],
)
def test_gegenprobe(abschnitt, regel, szenario):
    try:
        mn.opt_mit_rueckbau(abschnitt)
    except mn.RueckbauUnmoeglich as e:
        pytest.skip(f"opt_highs.py hat sich geändert, Gegenprobe neu fassen: {e}")

    ohne = _verletzung(regel, szenario, abschnitt)
    assert ohne > 0.01, (
        f"Ohne § {abschnitt} hält {szenario.name} die Regel „{regel}“ ein — "
        "die Fundstelle trägt nicht mehr"
    )
    mit = _verletzung(regel, szenario, None)
    assert mit <= 0.01, f"Unser Code verletzt „{regel}“ in {szenario.name}: {mit:.2f}"


def test_jeder_rueckbau_passt_noch_auf_opt_highs():
    """Jede Rückbau-Stelle steht genau einmal im Quelltext.

    Schlägt fehl, sobald opt_highs.py an einer der Stellen umgebaut wird —
    dann sind Gegenprobe und chamo/README.md nachzuziehen.
    """
    for abschnitt in mn.RUECKBAU:
        mn.rueckbau_quelle(abschnitt)


def test_ohne_statuspruefung_kein_lesbarer_fehler():
    """§ 6: Ohne Statusprüfung endet ein unlösbares Modell in einem Folgefehler.

    Mit ihr nennt die Meldung den Solver-Status — die Telemetrie zählt
    „infeasible“ nur deshalb als eigene Ursache. Unlösbar gemacht über den
    Rückbau von § 2a, dessen Fundstelle oben belegt ist.
    """
    s = S(ANSFELDEN, soc=25.0)
    with pytest.raises(RuntimeError, match="Solver-Status"):
        mn.rechne(mn.inputs_fuer(s), "2a")


# ---------------------------------------------------------------------------
# Regeln über das Raster
# ---------------------------------------------------------------------------

_JEDER = 1 if os.environ.get("EEG_KORPUS_VOLL") else 10
PLAENE = mn.korpus_plaene(_JEDER)


def _ids(szenarien):
    return [s.name for s in szenarien]


LOESBAR = [
    S(p, wetter=w, soc=soc, c_rate=c)
    for p in PLAENE
    for w in (1.0, 0.1)
    for soc in (None, 25.0)
    for c in (None, 0.25, 0.15)
]


@pytest.mark.parametrize("szenario", LOESBAR, ids=_ids(LOESBAR))
def test_regel_immer_ein_fahrplan(szenario):
    """§ 2, 2a, 4, 7: Weder Reserve noch Endstand noch Batteriegröße verhindern einen Plan."""
    mn.rechne(mn.inputs_fuer(szenario))


ZUKAUF = [
    S(p, wetter=w, soc=soc, ladeziel=z)
    for p in PLAENE
    for w in (1.0, 0.3)
    for soc in (None, 85.0)
    for z in (0.0, 100.0)
]


@pytest.mark.parametrize("szenario", ZUKAUF, ids=_ids(ZUKAUF))
def test_regel_kein_zukaufzwang(szenario):
    """§ 2, 2b, 4: Reserve, Ladeziel und Endstand zwingen nie zum Netzbezug.

    Was das LP aus Preisgründen kauft, ist erlaubt — deshalb mit verbotenem
    Netzbezug gerechnet (``mn.mit_verbotenem_bezug``).
    """
    assert mn.zukaufzwang_kwh(szenario) <= 0.01


LADEZIEL = [S(p, wetter=w, ladeziel=100.0) for p in PLAENE for w in (1.0, 0.6, 0.3)]


@pytest.mark.parametrize("szenario", LADEZIEL, ids=_ids(LADEZIEL))
def test_regel_keine_einspeisung_vor_verfehltem_ladeziel(szenario):
    """§ 2c: Wer das Ladeziel nicht schafft, verkauft vorher nichts, was noch hineinpasst."""
    i = mn.inputs_fuer(szenario)
    assert mn.einspeisung_trotz_verfehltem_ladeziel_kwh(mn.rechne(i), i) <= 0.01


HEIZSTAB = [S(p, wetter=w, soc=soc, heizstab=True)
            for p in PLAENE for w in (1.0, 0.6) for soc in (None, 85.0)]


@pytest.mark.parametrize("szenario", HEIZSTAB, ids=_ids(HEIZSTAB))
def test_regel_heizstab_nur_aus_ueberschuss(szenario):
    """§ 1: Die Batterie heizt nie, auch nicht über den Umweg Hauslast."""
    assert mn.heizstab_ohne_ueberschuss_kw(mn.rechne(mn.inputs_fuer(szenario))) <= 0.1
