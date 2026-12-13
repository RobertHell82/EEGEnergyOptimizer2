"""Invarianten des Rechenmodells — Batteriephysik und Grenzen des LP.

Zwei Teile:

1. Die Batteriephysik in ``forderungen.py`` (``batterie_verluste_kw``,
   ``ladeleistung_aus_dc``, ``entladeleistung_fuer_dc``,
   ``ladeleistung_aus_netz``): Stufen (frei bis 0,1 C, 4 % bis 0,2 C, 8 %
   darüber), Umkehrbarkeit, Monotonie, Grenzfälle. Ohne hypothesis
   (nicht installiert) über ein festes Raster plus gesäte Zufallswerte.

2. Die Grenzen, die ``opt()`` mit ``HAConfig`` in jedem Slot einhält —
   gerechnet auf echten Reihen (Grünbach 04.10.2026) in mehreren Lagen.
   ``opt()`` gibt nur Salden aus (``grid_p`` = Export − Bezug), deshalb
   zeichnet ``_Mitschnitt`` die Variablen des HiGHS-Modells mit
   (Reihenfolge der ``addVariables``-Aufrufe in ``model_lp_highs.opt``):
   so lassen sich Kauf und Verkauf, Netzladung und die AC-Bilanz einzeln
   prüfen.

Toleranzen: HiGHS hält Schranken auf ~1e-7 genau (primale
Zulässigkeitstoleranz), dazu Rundung beim Umrechnen Energie ↔ Leistung
(÷ 0,25 h). ``TOL`` = 1e-6 kW/kWh liegt darüber und weit unter allem, was
physikalisch zählt; die Preismaske in ``opt()`` (1e-6 €/kWh je Slot) ändert
an Mengen nichts.
"""

from __future__ import annotations

import dataclasses
import random

import pytest

from custom_components.eeg_energy_optimizer import forderungen as fo
from custom_components.eeg_energy_optimizer import schedule as sched

from .test_ladeziel import _inputs_gruenbach
from .test_netzladen import _inputs as _inputs_netzladen

TOL = 1e-6
R = fo.BATTERIE_WIDERSTAND
ETA = sched.HAConfig.ac_efficiency

# Raster für die Physik: Kapazitäten von winzig bis groß, Leistungen über
# alle drei Stufen, plus gesäte Zufallspaare (statt hypothesis).
KAPAZITAETEN = [0.0, 0.5, 2.0, 5.0, 10.0, 16.588, 33.177, 100.0]
LEISTUNGEN = [0.0, 1e-9, 0.01, 0.1, 0.5, 1.0, 1.6588, 2.0, 3.3176, 3.5, 5.0, 7.5, 10.0, 25.0, 1e3, 1e6]
_rng = random.Random(20261213)
ZUFALL = [(_rng.uniform(0.1, 60.0), _rng.uniform(0.0, 30.0)) for _ in range(300)]


def _paare():
    for k in KAPAZITAETEN:
        for p in LEISTUNGEN:
            yield k, p
    yield from ZUFALL


# ---------------------------------------------------------------------------
# 1. Batteriephysik
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kapazitaet", KAPAZITAETEN)
def test_verluste_folgen_den_stufen(kapazitaet):
    """Grenzverlust 0 bis 0,1 C, 4 % bis 0,2 C, 8 % darüber; Richtung egal."""
    stufe = kapazitaet / 10.0
    for p in LEISTUNGEN:
        erwartet = R * min(max(p - stufe, 0.0), stufe) + 2 * R * max(p - 2 * stufe, 0.0)
        assert fo.batterie_verluste_kw(p, kapazitaet) == pytest.approx(erwartet, rel=1e-12, abs=1e-12)
        assert fo.batterie_verluste_kw(-p, kapazitaet) == fo.batterie_verluste_kw(p, kapazitaet)
    if stufe > 0:
        # Steigung je Stufe, aus Differenzen mitten in der Stufe.
        h = stufe * 1e-3
        for p, steigung in ((0.5 * stufe, 0.0), (1.5 * stufe, R), (3.0 * stufe, 2 * R)):
            d = (fo.batterie_verluste_kw(p + h, kapazitaet) - fo.batterie_verluste_kw(p, kapazitaet)) / h
            assert d == pytest.approx(steigung, abs=1e-9)


def test_verluste_monoton_nicht_negativ_und_hoechstens_acht_prozent():
    for k, p in _paare():
        v = fo.batterie_verluste_kw(p, k)
        assert 0.0 <= v <= 2 * R * p + 1e-12
        assert fo.batterie_verluste_kw(p * 1.01 + 1e-9, k) >= v


def test_unter_einem_zehntel_c_verlustfrei():
    """Eine Batterie, die nie über 0,1 C kommt, rechnet ohne Verluste."""
    for k in (10.0, 33.177, 40.0):
        for p in (0.0, 0.25 * k / 10, k / 10):
            assert fo.batterie_verluste_kw(p, k) == 0.0
            assert fo.ladeleistung_aus_dc(p, k) == pytest.approx(p)
            assert fo.entladeleistung_fuer_dc(p, k) == pytest.approx(p)


def test_ladeleistung_aus_dc_ist_die_umkehrung():
    """p + Verluste(p) = Angebot, in beide Richtungen."""
    for k, p in _paare():
        angebot = p + fo.batterie_verluste_kw(p, k)
        assert fo.ladeleistung_aus_dc(angebot, k) == pytest.approx(p, rel=1e-9, abs=1e-9)
        q = fo.ladeleistung_aus_dc(p, k)
        assert q + fo.batterie_verluste_kw(q, k) == pytest.approx(p, rel=1e-9, abs=1e-9)
        assert 0.0 <= q <= p + 1e-12


def test_entladeleistung_fuer_dc_ist_die_umkehrung():
    """p − Verluste(p) = Bedarf, in beide Richtungen."""
    for k, p in _paare():
        bedarf = p - fo.batterie_verluste_kw(p, k)
        assert fo.entladeleistung_fuer_dc(bedarf, k) == pytest.approx(p, rel=1e-9, abs=1e-9)
        q = fo.entladeleistung_fuer_dc(p, k)
        assert q - fo.batterie_verluste_kw(q, k) == pytest.approx(p, rel=1e-9, abs=1e-9)
        assert q >= p - 1e-12


@pytest.mark.parametrize("kapazitaet", KAPAZITAETEN)
def test_umkehrungen_monoton_und_stetig(kapazitaet):
    raster = sorted({x * 0.01 * max(kapazitaet, 1.0) for x in range(0, 401)} | set(LEISTUNGEN))
    for f in (fo.ladeleistung_aus_dc, fo.entladeleistung_fuer_dc):
        werte = [f(x, kapazitaet) for x in raster]
        assert all(b >= a - 1e-12 for a, b in zip(werte, werte[1:])), f.__name__
        # Stetig an den Stufengrenzen: Sprung < Steigung × Schritt.
        stufe = kapazitaet / 10.0
        for grenze in (stufe, stufe * (2 + R), stufe * (2 - R)):
            eps = 1e-9 * max(1.0, grenze)
            assert abs(f(grenze + eps, kapazitaet) - f(max(grenze - eps, 0.0), kapazitaet)) < 1e-6


def test_negative_eingaben_ergeben_null():
    for k in KAPAZITAETEN:
        assert fo.ladeleistung_aus_dc(-1.0, k) == 0.0
        assert fo.entladeleistung_fuer_dc(-1.0, k) == 0.0
        assert fo.ladeleistung_aus_netz(-3.0, ETA, k) == 0.0
        assert fo.ladeleistung_aus_netz(0.0, ETA, k, pv_kw=2.0) == 0.0


def test_ladeleistung_aus_netz_monoton_und_nicht_negativ():
    for k in KAPAZITAETEN:
        for pv in (0.0, 0.5, 2.0, 8.0):
            vorher = -1.0
            for netz in [x * 0.1 for x in range(0, 151)] + [1e3]:
                x = fo.ladeleistung_aus_netz(netz, ETA, k, pv)
                assert x >= 0.0
                assert x >= vorher - 1e-12, (k, pv, netz)
                assert x <= ETA * netz + 1e-12   # nie mehr als nach dem Wandler ankommt
                vorher = x
        # Mehr PV im selben Slot lässt dem Netz nie mehr Platz.
        for netz in (0.5, 2.0, 5.0):
            werte = [fo.ladeleistung_aus_netz(netz, ETA, k, pv) for pv in (0.0, 0.5, 1.0, 3.0, 10.0)]
            assert all(b <= a + 1e-12 for a, b in zip(werte, werte[1:])), (k, netz)


@pytest.mark.parametrize("kapazitaet", [2.0, 10.0, 16.588, 33.177])
@pytest.mark.parametrize("pv", [0.0, 0.3, 1.5, 4.0])
def test_netzladung_haelt_die_netzgrenze_im_modell(kapazitaet, pv):
    """Zählerbilanz wie in ``model_lp_highs``: Bezug für die Batterie =
    x_AC + battery_resistance·Stufen(p) mit battery_resistance = 0,04·η und
    p = PV + η·x_AC. Höchstens der Raum am Zähler — und nur um den
    dokumentierten Vorsichtsabstand darunter (Verluste ×(1/η − η)).

    Nur wo die Funktion Netzladung erlaubt (x > 0): Bei 0 zahlen allein die
    Verluste der PV-Ladung mehr als den Raum (z. B. 2 kWh, 4 kW PV: 0,19 kW
    bei 0,1 kW Raum) — das ist keine Netzladung und keine Frage dieser
    Funktion."""
    geprueft = 0
    for netz in (0.1, 0.5, 1.0, 2.5, 5.0, 11.0):
        x_dc = fo.ladeleistung_aus_netz(netz, ETA, kapazitaet, pv)
        if x_dc <= 0:
            continue
        geprueft += 1
        x_ac = x_dc / ETA
        p = pv + x_dc
        verlust_dc = fo.batterie_verluste_kw(p, kapazitaet)
        bezug = x_ac + sched.HAConfig.battery_resistance / R * verlust_dc
        assert bezug <= netz + 1e-9
        assert netz - bezug <= verlust_dc * (1 / ETA - ETA) + 1e-9
    assert geprueft >= 3


def test_netzladung_ohne_pv_unter_einem_zehntel_c_ist_nur_der_wandler():
    assert fo.ladeleistung_aus_netz(1.0, ETA, 16.588) == pytest.approx(ETA)


def _forderungen(haus, netzgrenze, max_kw=4.0):
    from datetime import datetime, timedelta, timezone

    t0 = datetime(2026, 12, 13, 10, tzinfo=timezone.utc)
    n = len(haus)
    return fo.Forderungen(
        fo.Lage(
            stempel=[t0 + timedelta(minutes=15 * i) for i in range(n)],
            ueberschuss=[0.0] * n, pv=[0.0] * n, haus=list(haus), einspeisegrenze=[0.0] * n,
        ),
        fo.Akku(kapazitaet=13.27, frei=5.0, leistung=10.0, ac_limit=12.0, eta=ETA, p2e=0.25),
        fo.Vorgaben(netzladen_max_kw=max_kw, netzladen_netzgrenze_kw=netzgrenze),
    )


def test_netzgrenze_unter_der_hauslast_erlaubt_nichts():
    haus = [0.5, 1.9, 2.0, 2.5, 6.0]
    erlaubt = _forderungen(haus, netzgrenze=2.0).netz_erlaubt_kw(4.0)
    assert erlaubt == pytest.approx([1.5, 0.1, 0.0, 0.0, 0.0])
    rechnung = _forderungen(haus, netzgrenze=2.0)
    for k, kw in enumerate(erlaubt):
        assert rechnung._netz_in_batterie(k, kw) >= 0.0
    # Ohne Netzgrenze: nur die Ladeleistung.
    assert _forderungen(haus, netzgrenze=0.0).netz_erlaubt_kw(4.0) == [4.0] * len(haus)


def test_netzladung_ohne_zaehlergrenze_nur_der_wandler():
    """Review 13.12.2026 (Fund 3): Ohne Grenze am Zähler ist ``max_kw`` kein
    Raum am Zähler, die Batterieverluste gehen nicht ab — nur der Wandler
    (``acdc``). Bis 2.1.104: 4 kW → 3,67 statt 3,8 kW DC."""
    haus = [0.5, 1.9, 3.0]
    rechnung = _forderungen(haus, netzgrenze=0.0)
    assert rechnung.netz_dc_kw(4.0) == pytest.approx([4.0 * ETA] * len(haus))
    # Mit Netzgrenze bindet sie samt Verlusten, wo sie enger ist.
    mit = _forderungen(haus, netzgrenze=6.0)
    erwartet = [min(4.0 * ETA, mit._netz_in_batterie(k, 6.0 - h)) for k, h in enumerate(haus)]
    assert mit.netz_dc_kw(4.0) == pytest.approx(erwartet)
    assert mit.netz_dc_kw(4.0)[0] == pytest.approx(4.0 * ETA)
    assert mit.netz_dc_kw(4.0)[2] < 4.0 * ETA - 0.5


# ---------------------------------------------------------------------------
# 2. Grenzen des LP
# ---------------------------------------------------------------------------


class _Mitschnitt:
    """Fängt die Variablen des HiGHS-Modells (nur während ``opt()``)."""

    def __init__(self):
        import highspy

        self.modelle = []
        mitschnitt = self

        class Highs(highspy.highs.Highs):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.variablen = []
                mitschnitt.modelle.append(self)

            def addVariables(self, *a, **k):
                v = super().addVariables(*a, **k)
                self.variablen.append((v, k))
                return v

        self.klasse = Highs


@dataclasses.dataclass
class _Lauf:
    inputs: sched.ScheduleInputs
    config: sched.HAConfig
    t: object               # DataFrame von opt()
    var: dict               # Name → kW (bzw. kWh für battery_free) je Slot
    ac_ub_kw: object        # Obergrenze der Netzladung je Slot (AC, kW) oder None


def _rechnen(inputs) -> _Lauf:
    pytest.importorskip("pandas")
    highspy = pytest.importorskip("highspy")
    import numpy as np

    from custom_components.eeg_energy_optimizer.chamo import opt as chamo_opt

    m = _Mitschnitt()
    config = sched.HAConfig(inputs)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(highspy.highs, "Highs", m.klasse)
        t = chamo_opt.opt(config, inputs.start)
    modell = m.modelle[-1]
    p2e = config.time_res / 3600
    namen = ["battery_free", "battery_pos", "battery_neg", "grid_pos", "grid_neg",
             "pv_to_ac", "battery_high1", "battery_high2"]
    heizstab = config.heizstab_max_kw > 0 and config.heizstab_waermewert > 0 and config.heizstab_budget_kwh > 0
    if heizstab:
        namen.append("heater")
    netz = len(modell.variablen) > len(namen)
    if netz:
        namen.append("ac_to_battery")
    assert len(modell.variablen) == len(namen), "Aufbau von model_lp_highs.opt hat sich geändert"
    var = {}
    for name, (v, _) in zip(namen, modell.variablen):
        werte = np.asarray(modell.vals(v), dtype=float)
        var[name] = werte if name == "battery_free" else werte / p2e
    ac_ub = None
    if netz:
        ub = modell.variablen[-1][1].get("ub")
        ac_ub = np.asarray(ub, dtype=float) / p2e
    return _Lauf(inputs, config, t, var, ac_ub)


def _mit_soc(inputs, soc):
    return dataclasses.replace(inputs, soc_pct=soc, battery_free_kwh=inputs.battery_capacity_kwh * (1 - soc / 100))


def _szenarien():
    gb = _inputs_gruenbach
    return {
        # Archivierter Plan wie er war: Heizstab aktiv, Einspeisung flach.
        "gruenbach": lambda: gb(),
        # Ladeziel 100 auf einem trüben Tag.
        "ladeziel_trueb": lambda: _mit_soc(gb(ladeziel_pct=100.0, pv_faktor=0.4), 30.0),
        # Fenster [30 %, 80 %], sonnig, Start über dem Deckel.
        "fenster_30_80": lambda: dataclasses.replace(
            _mit_soc(gb(pv_faktor=2.0), 95.0), min_soc_pct=30.0, max_soc_pct=80.0
        ),
        # Exportlimit bindet: viel PV, 2 kW Einspeisegrenze.
        "exportlimit": lambda: dataclasses.replace(_mit_soc(gb(pv_faktor=3.0), 50.0), feedin_limit_kw=2.0),
        # Netzladen auf trübem Tag, mit und ohne Netzgrenze am Zähler.
        "netzladen": lambda: _inputs_netzladen(pv=0.3),
        "netzladen_grenze": lambda: dataclasses.replace(_inputs_netzladen(pv=0.1), netzladen_netzgrenze_kw=2.0),
        "netzladen_1kw": lambda: _inputs_netzladen(pv=0.1, max_kw=1.0),
        # Lösbarkeit am Rand.
        "dunkel_leer": lambda: _mit_soc(gb(pv_faktor=0.0), 20.0),
        "dunkel_unter_boden": lambda: _mit_soc(gb(pv_faktor=0.0), 8.0),
        "dunkel_leer_netzladen": lambda: _inputs_netzladen(pv=0.0, soc=20.0),
        "voll_viel_pv": lambda: _mit_soc(gb(pv_faktor=3.0), 100.0),
        "voll_viel_pv_ladeziel": lambda: _mit_soc(gb(ladeziel_pct=100.0, pv_faktor=3.0), 100.0),
        "langsam_02c": lambda: dataclasses.replace(
            _mit_soc(gb(), 50.0), battery_capacity_kwh=33.177, battery_free_kwh=33.177 * 0.5,
            battery_power_limit_kw=5.0,
        ),
        "langsam_01c": lambda: dataclasses.replace(
            _mit_soc(gb(pv_faktor=3.0), 50.0), battery_capacity_kwh=40.0, battery_free_kwh=20.0,
            battery_power_limit_kw=2.5,
        ),
    }


SZENARIEN = list(_szenarien())
NETZLADEN = [n for n in SZENARIEN if n.startswith("netzladen") or n.endswith("_netzladen")]
_cache: dict = {}


@pytest.fixture(params=SZENARIEN)
def lauf(request) -> _Lauf:
    if request.param not in _cache:
        _cache[request.param] = _rechnen(_szenarien()[request.param]())
    return _cache[request.param]


def test_plan_ist_loesbar_und_vollstaendig(lauf):
    assert len(lauf.t) == len(lauf.inputs.timestamps)
    assert not lauf.t[["grid_p", "battery_p", "battery"]].isna().any().any()


def test_ladestand_bleibt_im_fenster(lauf):
    """``battery`` ist freier Platz bis zum Deckel im Fenster [Boden, Deckel];
    0 ≤ frei ≤ Kapazität heißt min SOC ≤ SOC ≤ max SOC."""
    i = lauf.inputs
    frei = lauf.t["battery"]
    assert float(frei.min()) >= -TOL
    assert float(frei.max()) <= lauf.config.battery_capacity + TOL
    soc = (lauf.config.deckel_kwh - frei) / i.battery_capacity_kwh * 100.0
    assert float(soc.min()) >= i.min_soc_pct - 1e-4
    assert float(soc.max()) <= i.max_soc_pct + 1e-4
    # Nie über der Schranke aus Reserve/Ladeziel (battery_ub = Kapazität − bor).
    assert float((frei - lauf.t["battery_ub"]).max()) <= TOL


def test_ladestand_folgt_der_batterieleistung(lauf):
    import numpy as np

    frei = np.concatenate([[lauf.config.battery_free], lauf.t["battery"].to_numpy()])
    assert np.allclose(np.diff(frei), lauf.t["battery_p"].to_numpy() * 0.25, atol=TOL)


def test_batterieleistung_hoechstens_die_grenze(lauf):
    grenze = lauf.config.battery_power_limit
    assert float(lauf.t["battery_p"].abs().max()) <= grenze + TOL
    assert float(lauf.var["battery_pos"].max()) <= grenze + TOL
    assert float(lauf.var["battery_neg"].max()) <= grenze + TOL


def test_export_hoechstens_das_limit(lauf):
    t = lauf.t
    assert float((t["grid_p"] - t["feedin_limit"]).max()) <= TOL
    assert float((t["grid_p"] - (lauf.config.ac_limit - t["consumption"])).max()) <= TOL


def test_exportlimit_bindet_wirklich():
    """Gegenprobe zum Szenario: die Grenze ist nicht nur zufällig eingehalten."""
    if "exportlimit" not in _cache:
        _cache["exportlimit"] = _rechnen(_szenarien()["exportlimit"]())
    t = _cache["exportlimit"].t
    assert float(t["grid_p"].max()) == pytest.approx(2.0, abs=1e-4)
    assert float(t["discard"].max()) > 0.5


def test_kein_gleichzeitiger_kauf_und_verkauf(lauf):
    """Mit Einspeisepreis unter dem Bezugspreis lohnt der Scheinhandel nie."""
    t = lauf.t
    assert bool((t["feedin_price"] < t["consumption_price"]).all())
    import numpy as np

    gleichzeitig = np.minimum(lauf.var["grid_pos"], lauf.var["grid_neg"])
    assert float(gleichzeitig.max()) <= TOL
    gleichzeitig = np.minimum(lauf.var["battery_pos"], lauf.var["battery_neg"])
    assert float(gleichzeitig.max()) <= TOL


def test_energiebilanz_je_slot_mit_den_verluststufen(lauf):
    """AC-Bilanz je Slot mit den MINIMALEN Stufenverlusten der Netto-
    Batterieleistung (η·``batterie_verluste_kw``): das LP bläht die Verluste
    bei positiven Preisen nicht auf, und Haralds Stufen sind dieselben wie in
    ``forderungen.py``. Dazu die DC-Seite: nichts geht verloren außer
    ``discard``, und ``discard`` ist nie negativ."""
    import numpy as np

    t, v = lauf.t, lauf.var
    bp = t["battery_p"].to_numpy()
    verluste = np.array([fo.batterie_verluste_kw(p, lauf.config.battery_capacity) for p in bp])
    ac = v.get("ac_to_battery", 0.0)
    rest = (
        ETA * (v["pv_to_ac"] + v["battery_pos"]) + v["grid_neg"] - v["grid_pos"]
        - ac - t["consumption"].to_numpy() - ETA * verluste
    )
    assert float(np.abs(rest).max()) <= 1e-5
    # Saldo am Zähler = was opt() ausgibt.
    assert np.allclose(v["grid_pos"] - v["grid_neg"], t["grid_p"].to_numpy(), atol=TOL)
    # DC: PV = pv_to_ac + PV-Ladung + discard (Netzladung kommt über acdc dazu).
    dc = t["PV"].to_numpy() + lauf.config.acdc_efficiency * ac - v["pv_to_ac"] - v["battery_neg"]
    assert np.allclose(dc, t["discard"].to_numpy(), atol=TOL)
    assert float(t["discard"].min()) >= -TOL


def test_heizstab_nur_aus_pv_ueberschuss(lauf):
    t, c = lauf.t, lauf.config
    ueberschuss = (t["PV"] - t["consumption"] / c.ac_efficiency).clip(lower=0)
    assert float((t["heater"] - ueberschuss).max()) <= TOL
    assert float((t["heater"] - t["discard"]).max()) <= TOL
    assert float(t["heater"].min()) >= -TOL
    if c.heizstab_max_kw > 0:
        assert float(t["heater"].max()) * c.ac_efficiency <= c.heizstab_max_kw + TOL
        je_tag = (t["heater"] * 0.25 * c.ac_efficiency).groupby(t.index.date).sum()
        assert float(je_tag.max()) <= c.heizstab_budget_kwh + TOL


def test_heizstab_heizt_im_gruenbach_plan():
    """Gegenprobe: im Grünbach-Plan läuft der Heizstab überhaupt."""
    if "gruenbach" not in _cache:
        _cache["gruenbach"] = _rechnen(_szenarien()["gruenbach"]())
    assert float(_cache["gruenbach"].t["heater"].max()) > 0.5


@pytest.mark.parametrize("name", [n for n in SZENARIEN if n not in NETZLADEN])
def test_ohne_freigabe_keine_netzladung(name):
    """Ohne Netzladen baut das Modell gar keine Netzlade-Variable."""
    if name not in _cache:
        _cache[name] = _rechnen(_szenarien()[name]())
    assert _cache[name].inputs.netzladen_max_kw == 0
    assert "ac_to_battery" not in _cache[name].var


@pytest.mark.parametrize("name", NETZLADEN)
def test_netzladung_nur_in_freigegebenen_slots_und_unter_der_grenze(name):
    if name not in _cache:
        _cache[name] = _rechnen(_szenarien()[name]())
    lauf = _cache[name]
    import numpy as np

    ac = lauf.var["ac_to_battery"]
    ub = lauf.ac_ub_kw
    max_kw = lauf.inputs.netzladen_max_kw
    # Freigabe aus dem Hook: höchstens die eingestellte Leistung, nie negativ.
    assert float(ub.min()) >= 0.0
    assert float(ub.max()) <= max_kw + TOL
    # Geladen wird nur dort, wo der Hook freigibt, und nie darüber.
    assert float(ac[ub <= TOL].max(initial=0.0)) <= TOL
    assert float((ac - ub).max()) <= TOL
    # Freigegeben sind nur die billigen Mittagsslots (10–16 h, 15 ct gegen
    # 20 ct) — teure Slots nie.
    teuer = np.array([not (10 <= s.hour < 16) for s in lauf.t.index])
    assert float(ub[teuer].max(initial=0.0)) <= TOL
    # Netzgrenze am Zähler: Bezug höchstens die Grenze, wo die Batterie aus
    # dem Netz lädt (Hauslast darunter).
    grenze = lauf.inputs.netzladen_netzgrenze_kw
    if grenze > 0:
        laedt = ac > 1e-4
        assert laedt.any()
        bezug = lauf.var["grid_neg"][laedt]
        haus = lauf.t["consumption"].to_numpy()[laedt]
        assert float((bezug - np.maximum(grenze, haus)).max()) <= 1e-5


def test_netzladen_szenarien_laden_wirklich():
    """Gegenprobe: die Netzlade-Szenarien laden tatsächlich aus dem Netz."""
    for name in ("netzladen", "netzladen_grenze", "netzladen_1kw"):
        if name not in _cache:
            _cache[name] = _rechnen(_szenarien()[name]())
        assert float(_cache[name].var["ac_to_battery"].sum()) * 0.25 > 0.5, name


@pytest.mark.parametrize("name", ["langsam_02c", "langsam_01c"])
def test_langsame_batterie_hat_keine_oberste_stufe(name):
    """Unter 0,2 C ist ``battery_high2`` auf 0 geklemmt (§ 7) — die
    Verluste bleiben in den unteren Stufen."""
    if name not in _cache:
        _cache[name] = _rechnen(_szenarien()[name]())
    lauf = _cache[name]
    assert lauf.config.battery_power_limit < lauf.config.battery_capacity / 5
    assert float(lauf.var["battery_high2"].max()) <= TOL
