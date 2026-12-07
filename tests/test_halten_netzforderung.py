"""Halten für eine Netzforderung: Entladedeckel 0 statt Freigabe.

Der Plan lädt für die Mindestladung am Abend (oder die Spitzenreserve aus dem
Netz) Energie aus dem Netz. In Slots ohne Netzladung — etwa wenn die Hauslast
die Netzgrenze schon ausfüllt — hält er die Batterie auf der Forderung. Die
Freigabe allein überließ das dem Automatikmodus, und der deckte jede Hauslast
aus der Batterie: PRI_RENE_DELLER (SMA, 8 kWh, Netzgrenze 3 kW), 30.11.2026,
51 % um 11:30, danach 5,2 kW Entladung in der Freigabe, 41 % statt 80 % am
Abend; dasselbe an fast jedem Tag bis 06.12.2026.

Der Plan trägt dafür ``halten_pct`` je Slot (``Forderungen.halten``), der
Executor schreibt den Deckel 0, sobald der gemessene Ladestand darauf liegt
(``_plan_halten``).
"""

import dataclasses
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import schedule_executor as sx
from custom_components.eeg_energy_optimizer.const import DOMAIN, MODE_EIN
from custom_components.eeg_energy_optimizer.schedule_executor import ScheduleExecutor

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 11, 30, 12, 5, tzinfo=TZ)
SOC_SENSOR = "sensor.batterie_soc"
CFG = {"discharge_power_kw": 5.0, "battery_soc_sensor": SOC_SENSOR}


def _slot(offset_min=0, battery_p=0.0, grid_p=0.0, soc=60.0, halten=60.0, pv=0.2,
          netzladung=0.0, grund="Hält Ladung für die Mindestladung (80 % um 16:00)"):
    slot = {
        "t": (NOW.replace(minute=0) + timedelta(minutes=offset_min)).isoformat(),
        "battery_p": battery_p,
        "grid_p": grid_p,
        "soc": soc,
        "PV": pv,
        "consumption": 1.0,
        "heizstab": 0.0,
        "discard": 0.0,
        "netzladung": netzladung,
    }
    if halten is not None:
        slot["halten_pct"] = halten
    if grund:
        slot["grund"] = grund
    return slot


def _state(*slots):
    return {
        "available": True,
        "error": None,
        "last_run": NOW.isoformat(),
        "slots": list(slots) or [_slot()],
    }


@pytest.fixture
def inverter(mock_inverter):
    mock_inverter.supports_discharge_limit = True
    mock_inverter.supports_grid_charge = True
    mock_inverter.get_max_discharge_power_kw = MagicMock(return_value=5.0)
    return mock_inverter


def _hass(mock_hass, soc=60.0):
    zustand = {"soc": soc}

    def get(eid):
        if eid == SOC_SENSOR and zustand["soc"] is not None:
            return SimpleNamespace(state=str(zustand["soc"]), attributes={})
        return None

    mock_hass.states.get = MagicMock(side_effect=get)
    mock_hass.data = {DOMAIN: {"entry1": {}}}
    mock_hass.zustand = zustand
    return mock_hass


def _executor(hass, inverter, config=None):
    ex = ScheduleExecutor(hass, "entry1", dict(config or CFG), inverter)
    ex._created_at = NOW - timedelta(minutes=10)
    ex._start_release_pending = False
    ex._entladedeckel_offen = False
    return ex


@contextmanager
def _messung(export=-3.0, batt=0.0):
    """export: positiv = Einspeisung; batt: positiv = Laden."""
    with (
        patch.object(sx, "compute_grid_export_kw", return_value=export),
        patch.object(sx, "compute_battery_now_kw", return_value=batt),
        patch.object(sx, "compute_house_load_kw", return_value=3.2),
        patch.object(sx, "compute_pv_now_kw", return_value=0.2),
    ):
        yield


async def test_auf_der_forderung_haelt_der_deckel_null(mock_hass, inverter):
    """Ladestand 60 % = Forderung: Freigabe, aber Deckel 0 — das Haus bezieht
    aus dem Netz, die geladene Energie bleibt in der Batterie."""
    ex = _executor(_hass(mock_hass, soc=60.0), inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_awaited_once_with(0.0)
    assert ex._written_entladedeckel_kw == 0.0
    assert "Entladung gesperrt — hält Ladung für die Mindestladung" in ex.last_status


async def test_ueber_der_forderung_darf_die_batterie_das_haus_versorgen(mock_hass, inverter):
    ex = _executor(_hass(mock_hass, soc=66.0), inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_not_awaited()
    assert ex._written_entladedeckel_kw is None


async def test_ohne_forderung_im_slot_bleibt_es_bei_der_freigabe(mock_hass, inverter):
    ex = _executor(_hass(mock_hass, soc=30.0), inverter)
    with _messung():
        await ex.async_guard_cycle(_state(_slot(halten=None, grund=None)), MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_not_awaited()


async def test_hysterese_und_aufheben(mock_hass, inverter):
    """Hält ab Forderung + 0,5, hebt erst über Forderung + 1,5 auf."""
    hass = _hass(mock_hass, soc=60.0)
    ex = _executor(hass, inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
        hass.zustand["soc"] = 61.0
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30))
        assert ex._written_entladedeckel_kw == 0.0
        hass.zustand["soc"] = 62.0
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=60))
    assert inverter.async_set_discharge_limit.await_args_list[-1].args == (None,)
    assert ex._written_entladedeckel_kw is None


async def test_ladestand_unter_der_forderung_haelt_auch(mock_hass, inverter):
    """Die Messung liegt unter dem Plan (das Haus nahm mehr): erst recht halten."""
    ex = _executor(_hass(mock_hass, soc=52.0), inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_awaited_once_with(0.0)


async def test_ohne_entladedeckel_im_treiber_nur_freigabe(mock_hass, inverter):
    inverter.supports_discharge_limit = False
    ex = _executor(_hass(mock_hass, soc=60.0), inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_not_awaited()
    assert "Entladung gesperrt" not in ex.last_status


async def test_netzladung_hebt_das_halten_auf(mock_hass, inverter):
    """Der nächste Slot lädt aus dem Netz: Deckel weg, Ladebefehl."""
    hass = _hass(mock_hass, soc=60.0)
    ex = _executor(hass, inverter)
    with _messung():
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
        laden = _slot(battery_p=-2.0, netzladung=1.8, soc=64.0, halten=64.0,
                      grund="Netzladung für die Mindestladung (80 % um 16:00)")
        await ex.async_guard_cycle(_state(laden), MODE_EIN, now=NOW + timedelta(seconds=30))
    assert inverter.async_set_discharge_limit.await_args_list[-1].args == (None,)
    inverter.async_set_grid_charge.assert_awaited()
    assert ex._halten_aktiv is False


async def test_halten_geht_der_spitzenkappung_vor(mock_hass, inverter):
    """Spitzenkappung an, Ladestand weit über der Reserve (die allein den
    Deckel aufhöbe): Die Netzforderung hält trotzdem."""
    cfg = dict(CFG, spitzenkappung_enabled=True, spitzenkappung_grenze_kw=5.0)
    hass = _hass(mock_hass, soc=60.0)
    hass.data = {DOMAIN: {"entry1": {"leistungsspitze": SimpleNamespace(
        spitze=None, laufend=lambda _t: None)}}}
    state = _state()
    state["min_soc_basis_pct"] = 10.0
    state["min_soc_pct"] = 20.0
    state["spitzenreserve"] = {
        "kurve": [[(NOW + timedelta(minutes=15 * i)).isoformat(), 10.0] for i in range(-1, 8)],
        "min_pct": 0.0, "max_pct": 30.0, "plan_pct": 10.0,
    }
    ex = _executor(hass, inverter, cfg)
    with _messung():
        await ex.async_guard_cycle(state, MODE_EIN, now=NOW)
    inverter.async_set_discharge_limit.assert_awaited_once_with(0.0)
    assert ex.spitzenkappung["aktiv"] is False
    assert ex.spitzenkappung["deckel_kw"] == 0.0
    # Die Batterie gibt für eine Spitze nichts her, solange sie hält.
    with _messung(batt=0.0):
        assert ex.batterie_luft_kw() == 0.0


# -- Plan: halten_pct --------------------------------------------------------


def test_plan_traegt_die_untergrenze_der_mindestladung():
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")
    from custom_components.eeg_energy_optimizer import schedule as sched

    from .test_netzladen import _inputs

    inputs = dataclasses.replace(_inputs(pv=0.1, mittag=0.19, ladeziel=100.0),
                                 netzladen_abend_pct=50.0)
    plan = sched.solve(inputs)
    termine = plan["netzladen_abend"]["termine"]
    assert termine
    nach_t = {s["t"]: s for s in plan["slots"]}
    for termin in termine:
        slot = nach_t[termin["t"]]
        assert slot.get("halten_pct") == pytest.approx(termin["gefordert_pct"], abs=0.2)
    # Nie über dem geplanten Stand: Der Plan liegt auf oder über der Forderung.
    for s in plan["slots"]:
        if "halten_pct" in s:
            assert s["halten_pct"] <= s["soc"] + 0.2, s


def test_ohne_netzforderung_keine_untergrenze():
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")
    from custom_components.eeg_energy_optimizer import schedule as sched

    from .test_netzladen import _inputs

    plan = sched.solve(dataclasses.replace(_inputs(pv=0.1, mittag=0.19, ladeziel=100.0),
                                           netzladen_abend_pct=0.0))
    assert not any("halten_pct" in s for s in plan["slots"])
