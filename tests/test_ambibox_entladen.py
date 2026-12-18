"""Schalter „Entladen erlauben“ (18.12.2026) im Fahrplan.

Die Ambibox kann mit „Force Discharge“ auch Autos entladen, die kein
Rückspeise-Protokoll aushandeln (DIN 70121). Ob entladen wird, entscheidet
deshalb nur noch der Schalter — der Plan zählt den Inhalt des Autos nur mit
ihm, dann aber unabhängig vom Protokoll.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import power_readings, schedule

CFG = {
    "auto_batterie": True,
    "auto_kapazitaet_kwh": 60.0,
    "auto_min_pct": 20.0,
    "auto_haus_ab_pct": 50.0,
    "auto_max_pct": 90.0,
    "auto_netz_kw": 3.7,
}
T0 = datetime(2026, 12, 18, 18, 0, tzinfo=timezone.utc)


def _controller(erlaubt: bool, bidirektional: bool):
    c = MagicMock()
    c.auto_verfuegbar = True
    c.entladen_erlaubt = erlaubt
    c.entladen_max_kw = 10.5 if erlaubt else 0.0
    c.zustand = SimpleNamespace(
        soc_pct=80.0, max_charge_kw=10.2, max_discharge_kw=10.5,
        bidirektional_faehig=bidirektional,
    )
    c.abfahrt = MagicMock(return_value=None)
    return c


@pytest.mark.parametrize("erlaubt,bidirektional,gezaehlt", [
    (False, True, False),   # ISO 15118-20, Schalter aus → nichts
    (True, False, True),    # DIN 70121, Schalter an → zählt
    (True, True, True),
])
def test_plan_zaehlt_das_auto_nur_mit_schalter(erlaubt, bidirektional, gezaehlt):
    stamps = [T0 + timedelta(minutes=15 * i) for i in range(8)]
    with (
        patch.object(power_readings, "finde_ambibox",
                     return_value=_controller(erlaubt, bidirektional)),
        patch.object(schedule, "_steuert_gerade", return_value=True),
    ):
        beitrag, _ = schedule._auto_fuer_plan(
            MagicMock(), {}, CFG, stamps, [2.0] * 8, [0.0] * 8,
        )
    assert beitrag is not None
    assert beitrag.info.get("gezaehlt", True) is gezaehlt
    if not gezaehlt:
        assert beitrag.info["grund"] == "Entladen nicht erlaubt"


# -- Controller (Review 18.12.2026) --------------------------------------------

from unittest.mock import AsyncMock  # noqa: E402

from custom_components.eeg_energy_optimizer.ambibox import modbus as mb  # noqa: E402
from custom_components.eeg_energy_optimizer.ambibox.controller import (  # noqa: E402
    AMBIBOX_MANUAL_FALLBACK_MAX_KW,
    ENTLADEN_AUS_GRUND,
    AmbiboxController,
)
from tests.test_ambibox import _bereiter_controller, _standardblock  # noqa: E402


async def test_entladen_max_ohne_meldung_nimmt_den_ersatzwert():
    """Mit dem Schalter entlädt die Automatik auch ein Auto, das keine
    Entladeleistung meldet (DIN 70121) — wie der Handtest."""
    controller = await _bereiter_controller(_standardblock({
        mb.OFF_CHARGE_PROTOCOL: ("I", 2),
        mb.OFF_MAX_DISCHARGE_POWER: ("I", 0),
    }))
    controller._zustand.ess_max_discharge_kw = None
    assert controller.entladen_max_kw == AMBIBOX_MANUAL_FALLBACK_MAX_KW
    controller._zustand.ess_max_discharge_kw = 3.5
    assert controller.entladen_max_kw == 3.5


async def test_entladen_max_ohne_schalter_null():
    controller = await _bereiter_controller(config={"ambibox_entladen": False})
    assert controller.entladen_max_kw == 0.0


async def test_automatik_schreibt_ohne_schalter_keinen_entlade_sollwert():
    controller = await _bereiter_controller(config={"ambibox_entladen": False})
    await controller.async_auto_setzen(-3.0, "haus", "deckt 3 kW")
    assert controller._auto_soll_kw == 0.0
    assert controller._auto_grund == ENTLADEN_AUS_GRUND
    for call in controller._treiber.async_write_ess_target_power.await_args_list:
        assert call.args[0] == 0


async def test_schalter_aus_beendet_haus_decken_sofort():
    controller = await _bereiter_controller()
    controller._hass.async_create_task = lambda coro: asyncio.ensure_future(coro)
    await controller.async_auto_setzen(-3.0, "haus", "deckt 3 kW")
    assert controller._auto_soll_kw == -3.0
    controller.update_config({"ambibox_entladen": False})
    for _ in range(5):
        await asyncio.sleep(0)
    assert controller._auto_soll_kw is None


async def test_keepalive_stoppt_entladetest_ohne_schalter():
    """Fiel der Schalter während der awaits eines Starts: Der Keepalive
    beendet den Test, statt weiter zu entladen."""
    controller = await _bereiter_controller()
    ok, _ = await controller.async_manuell_start("entladen", 3.0, 15)
    assert ok is True
    controller._config["ambibox_entladen"] = False  # ohne update_config
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False


def test_schalter_ist_hot_reload():
    """Der Schalter braucht keinen vollen Reload — er kommt über
    update_config beim Controller an."""
    from custom_components.eeg_energy_optimizer import _RELOAD_CONFIG_KEYS

    assert "ambibox_entladen" not in _RELOAD_CONFIG_KEYS
