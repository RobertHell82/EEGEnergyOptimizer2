"""Auto als Batterie — Executor-Seite (Review 13.12.2026).

Ein Ersatz-Controller statt der Ambibox; die Messwerte kommen gepatcht.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import power_readings
from custom_components.eeg_energy_optimizer import schedule_executor as sx
from custom_components.eeg_energy_optimizer.ambibox import auto_batterie as ab
from custom_components.eeg_energy_optimizer.const import DOMAIN, MODE_AUS, MODE_EIN
from custom_components.eeg_energy_optimizer.schedule_executor import ScheduleExecutor

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 13, 21, 0, tzinfo=TZ)

CFG = {
    "discharge_power_kw": 5.0,
    "auto_batterie": True,
    "auto_kapazitaet_kwh": 60.0,
    "auto_min_pct": 20.0,
    "auto_haus_ab_pct": 60.0,
    "auto_max_pct": 90.0,
    "auto_netz_kw": 3.7,
}


class _Auto:
    """Was der Executor vom AmbiboxController liest und ruft."""

    def __init__(self, soc=15.0, richtung="aus", leistung=0.0, modus=None, soll=None):
        self.zustand = SimpleNamespace(
            soc_pct=soc, richtung=richtung, leistung_kw=leistung, min_charge_kw=1.4,
            max_charge_kw=11.0, max_discharge_kw=10.0, bidirektional_faehig=True,
        )
        self.auto_verfuegbar = True
        self.entladen_erlaubt = True
        self.manuell_aktiv = False
        self._auto_modus = modus
        self._auto_soll_kw = soll
        self.auto_melden = MagicMock()
        self.async_auto_setzen = AsyncMock(side_effect=self._setzen)
        self.async_auto_aus = AsyncMock(side_effect=self._aus)

    @property
    def entladen_max_kw(self):
        return self.zustand.max_discharge_kw if self.entladen_erlaubt else 0.0

    @property
    def auto_aktiv(self):
        return self._auto_soll_kw is not None

    async def _setzen(self, kw, modus, grund):
        self._auto_soll_kw, self._auto_modus, self.grund = kw, modus, grund

    async def _aus(self, grund):
        self._auto_soll_kw = self._auto_modus = None
        self.grund = grund


def _slot(offset_min=0, battery_p=0.0, grid_p=0.0, soc=40.0, **extra):
    return {
        "t": (NOW + timedelta(minutes=offset_min)).isoformat(),
        "battery_p": battery_p, "grid_p": grid_p, "soc": soc,
        "consumption": 0.6, "heizstab": 0.0, **extra,
    }


def _state(*slots):
    return {
        "available": True, "error": None, "last_run": NOW.isoformat(),
        "slots": list(slots) or [_slot(), _slot(15)],
    }


def _executor(mock_hass, inverter, config=None):
    mock_hass.states.get = MagicMock(return_value=None)
    mock_hass.data = {DOMAIN: {"entry1": {}}}
    ex = ScheduleExecutor(mock_hass, "entry1", dict(config or CFG), inverter)
    ex._created_at = NOW - timedelta(minutes=10)
    ex._start_release_pending = False
    ex._entladedeckel_offen = False
    return ex


@contextmanager
def _messung(auto, export=0.0, batt=0.0, haus=0.6, pv=0.0):
    with (
        patch.object(power_readings, "finde_ambibox", return_value=auto),
        patch.object(sx, "compute_grid_export_kw", return_value=export),
        patch.object(sx, "compute_battery_now_kw", return_value=batt),
        patch.object(sx, "compute_house_load_kw", return_value=haus),
        patch.object(sx, "compute_pv_now_kw", return_value=pv),
    ):
        yield


@pytest.fixture
def inverter(mock_inverter):
    mock_inverter.supports_discharge_limit = True
    mock_inverter.get_max_discharge_power_kw = MagicMock(return_value=5.0)
    return mock_inverter


# -- Lebenszyklus (ambi_4 F1) ---------------------------------------------------

async def test_abgeschaltet_beendet_die_automatik(mock_hass, inverter):
    auto = _Auto(soc=70.0, richtung="entladen", leistung=3.0, modus="haus", soll=-3.0)
    ex = _executor(mock_hass, inverter, {**CFG, "auto_batterie": False})
    with _messung(auto):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state())
    auto.async_auto_aus.assert_awaited_once()
    assert "abgeschaltet" in auto.async_auto_aus.await_args.args[0]
    assert not auto.auto_aktiv


async def test_aus_prueft_auch_bei_ungueltiger_einstellung(mock_hass, inverter):
    auto = _Auto(soc=70.0, modus="haus", soll=-3.0)
    ex = _executor(mock_hass, inverter, {**CFG, "auto_kapazitaet_kwh": 0})
    with _messung(auto):
        await ex._auto_schritt(MODE_AUS, NOW, None, _state())
    assert not auto.auto_aktiv


# -- Fund 1: Netzladen nie aus der Hausbatterie ------------------------------------

async def test_netzladen_wartet_waehrend_der_einspeisung(mock_hass, inverter):
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    ex._active_kind = "discharge"
    with _messung(auto, export=3.0):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state())
    kw, modus, grund = auto.async_auto_setzen.await_args.args
    assert kw == 0.0 and modus == "ruhe" and "Einspeisung" in grund


async def test_netzladen_startet_erst_mit_dem_deckel(mock_hass, inverter):
    """Erster Lauf: anfragen, Auto wartet. Zweiter: Deckel aufs Haus, Auto lädt."""
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    with _messung(auto, export=-0.6, batt=0.0):
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
        assert auto._auto_soll_kw == 0.0
        assert "Entladedeckel" in auto.grund
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30))
    inverter.async_set_discharge_limit.assert_awaited()
    (deckel,), _ = inverter.async_set_discharge_limit.await_args
    assert deckel == pytest.approx(0.6)
    assert auto._auto_modus == "netz" and auto._auto_soll_kw == pytest.approx(3.7)


async def test_ohne_deckel_sperrt_entladende_hausbatterie(mock_hass, inverter):
    inverter.supports_discharge_limit = False
    auto = _Auto(soc=15.0, richtung="laden", leistung=3.7, modus="netz", soll=3.7)
    ex = _executor(mock_hass, inverter)
    ex._active_kind = "release"
    with _messung(auto, export=0.0, batt=-4.3):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state())
        assert auto._auto_soll_kw == 0.0
        # Batterie steht wieder, aber die Sperre hält
        with patch.object(sx, "compute_battery_now_kw", return_value=0.0):
            await ex._auto_schritt(MODE_EIN, NOW, None, _state())
    assert auto._auto_soll_kw == 0.0 and "nicht deckeln" in auto.grund


# -- Fund 8 / Entscheidung 2: Vorrang an der Zählergrenze ---------------------------

async def test_auto_hat_vorrang_vor_der_netzladung_der_hausbatterie(mock_hass, inverter):
    cfg = {**CFG, "schedule_netzladen_max_kw": 6.0}
    auto = _Auto(soc=15.0, richtung="laden", leistung=3.7, modus="netz", soll=3.7)
    ex = _executor(mock_hass, inverter, cfg)
    with _messung(auto, haus=1.0, pv=0.0):
        assert ex._auto_netz_last_kw() == pytest.approx(3.7)
        ex._active_kind = "grid_charge"
        # Das Auto rechnet ohne den Netzanteil der Hausbatterie
        assert ex._auto_netz_obergrenze_kw(3.7) == pytest.approx(5.0)
    inverter.supports_grid_charge = True
    inverter.get_charge_limit_max_kw = MagicMock(return_value=5.0)
    inverter.async_set_grid_charge = AsyncMock(return_value=True)
    ex._active_kind = "release"
    with _messung(auto, haus=1.0, pv=0.0):
        await ex._apply_grid_charge(sx.PlanAction(
            "grid_charge", power_kw=5.0, target_soc=80.0, slot_t=NOW.isoformat(),
            consumption_kw=1.0,
        ))
    aufruf = inverter.async_set_grid_charge.await_args
    power = (list(aufruf.args) + list(aufruf.kwargs.values()))[0]
    assert power == pytest.approx(6.0 - 1.0 - 3.7)


def test_plan_zieht_das_auto_von_der_zaehlergrenze_ab():
    from custom_components.eeg_energy_optimizer import forderungen as fd

    stempel = [NOW + timedelta(minutes=15 * i) for i in range(4)]
    f = fd.Forderungen.__new__(fd.Forderungen)
    f.v = fd.Vorgaben(netzladen_netzgrenze_kw=6.0, auto_netz_kw=3.7,
                      auto_netz_bis=NOW + timedelta(minutes=30))
    f.lage = SimpleNamespace(stempel=stempel, haus=[1.0] * 4)
    f.n = 4
    erlaubt = [kw for kw, _, _ in f.netz_begrenzung(10.0)]
    assert erlaubt == pytest.approx([1.3, 1.3, 5.0, 5.0])


# -- Fund 4: Heizstab und Auto ----------------------------------------------------

async def test_auto_sieht_den_zuwachs_des_heizstabs(mock_hass, inverter):
    auto = _Auto(soc=50.0)
    ex = _executor(mock_hass, inverter)
    ex._heizstab_zuwachs_kw = 1.2
    with _messung(auto, export=1.5):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state())
    assert auto._auto_soll_kw == 0.0


# -- Rechenkern ---------------------------------------------------------------------

E = ab.Einstellung(an=True, kapazitaet_kwh=60.0, min_pct=20.0, haus_ab_pct=60.0,
                   max_pct=90.0, netz_kw=3.7)


def _ent(**over):
    args = dict(
        soc_pct=50.0, auto_ist_kw=0.0, export_kw=0.0, batterie_kw=0.0, haus_kw=0.6,
        pv_kw=0.0, plan_auto_p=None, entladung_erzwungen=False, min_laden_kw=1.4,
        max_laden_kw=11.0, max_entladen_kw=10.0,
    )
    args.update(over)
    return ab.entscheiden(E, **args)


def test_halten_nur_ohne_bezug_und_ohne_batterieentladung():
    # Fund 2: Box-Mindestleistung 4,14 kW, Überschuss fällt auf 2,5 kW
    ohne_batt = _ent(auto_ist_kw=4.14, export_kw=-1.64, min_laden_kw=4.14)
    assert ohne_batt.kw == 0.0
    mit_batt = _ent(auto_ist_kw=4.14, export_kw=0.0, batterie_kw=-1.64, min_laden_kw=4.14)
    assert mit_batt.kw == 0.0
    # knapp darunter, ohne Bezug: hält
    assert _ent(auto_ist_kw=4.14, export_kw=0.0, min_laden_kw=4.14).kw == pytest.approx(4.14)


def test_hausdecken_regelt_auf_die_netzmessung():
    # Fund 3: Last fällt weg — Einspeisung 2 kW, Auto gab 2 kW → aus
    assert _ent(soc_pct=80.0, plan_auto_p=1.0, auto_ist_kw=-2.0, export_kw=2.0,
                war_modus="haus").kw == 0.0
    # lädt die Hausbatterie mit dem Auto-Strom → zurück
    e = _ent(soc_pct=80.0, plan_auto_p=1.0, auto_ist_kw=-2.0, export_kw=0.0,
             batterie_kw=1.5, war_modus="haus")
    assert e.kw == pytest.approx(-0.4)
    # Hysterese: an ab 0,4, gehalten bis 0,2
    assert _ent(soc_pct=80.0, plan_auto_p=1.0, export_kw=-0.4).modus == "ruhe"
    assert _ent(soc_pct=80.0, plan_auto_p=1.0, auto_ist_kw=-0.4, export_kw=0.0,
                war_modus="haus").kw == pytest.approx(-0.3)


def test_meldung_nennt_die_echte_ursache():
    # ambi_5 Fund 5: Spitzenkappung aus, Box will mindestens 4,14 kW
    e = _ent(soc_pct=10.0, min_laden_kw=4.14)
    assert e.modus == "ruhe" and "Spitzenkappung" not in e.grund
    assert "Mindestleistung" in e.grund
    e = _ent(soc_pct=10.0, netz_obergrenze_kw=0.5)
    assert "Grenze am Zähler" in e.grund


def test_mindestladezustand_mit_hysterese():
    assert _ent(soc_pct=20.5, war_modus="netz").modus == "netz"
    assert _ent(soc_pct=20.5, war_modus=None).modus != "netz"


def test_netz_bedarf_braucht_mindestleistung_beim_speichern():
    fehler = ab.einstellung_pruefen({**CFG, "auto_netz_kw": 0.5})
    assert fehler and "Ladeleistung" in fehler


# -- Schalter „Entladen erlauben“ (18.12.2026) --------------------------------------

@pytest.mark.parametrize("erlaubt", [True, False])
async def test_haus_decken_nur_mit_entladen_erlaubt(mock_hass, inverter, erlaubt):
    """Ohne „Entladen erlauben“ gibt das Auto dem Haus nichts ab, auch wenn
    der Plan es vorsieht — mit dem Schalter deckt es den Bezug."""
    auto = _Auto(soc=80.0)
    auto.entladen_erlaubt = erlaubt
    ex = _executor(mock_hass, inverter)
    with _messung(auto, export=-2.0, haus=2.0):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state(_slot(auto_p=2.0), _slot(15)))
    if erlaubt:
        assert auto._auto_modus == "haus" and auto._auto_soll_kw < 0
    else:
        assert auto._auto_modus != "haus"
        assert not (auto._auto_soll_kw or 0) < 0
