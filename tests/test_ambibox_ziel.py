"""Handtest der Ambibox bis zu einem Ziel-Ladestand (bis_soc_pct).

Laden endet bei SoC ≥ Ziel, Entladen bei SoC ≤ Ziel. Die Zeit bleibt das
Sicherheitsnetz; ohne lesbaren Ladestand läuft der Test weiter, aber höchstens
so lange wie ein Test ohne Ziel.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, MagicMock

from custom_components.eeg_energy_optimizer.ambibox import modbus as mb
from custom_components.eeg_energy_optimizer.const import (
    AMBIBOX_MANUAL_MAX_MINUTES,
    AMBIBOX_MANUAL_MAX_MINUTES_ZIEL,
)

from tests.test_ambibox import _bereiter_controller, _standardblock


async def _soc_setzen(controller, soc):
    """Nächster Lesevorgang mit diesem Ladestand (None = nicht gemeldet)."""
    over = {mb.OFF_SOC: ("f", float("nan") if soc is None else float(soc))}
    controller._treiber.async_read_block = AsyncMock(return_value=_standardblock(over))
    await controller.async_lesen()


def _mit_protokoll(controller):
    eintraege: list[tuple[str, str]] = []
    stoerungen: list[dict] = []
    controller.set_beobachter(
        protokoll=lambda z, g: eintraege.append((z, g)),
        stoerung=lambda **kw: stoerungen.append(kw),
    )
    return eintraege, stoerungen


# -- Start --------------------------------------------------------------


async def test_start_mit_ziel_ohne_ladestand_wird_abgelehnt():
    controller = await _bereiter_controller()
    await _soc_setzen(controller, None)
    controller._treiber.async_write_ess_target_power.reset_mock()

    ok, meldung = await controller.async_manuell_start("laden", 3.0, 60, bis_soc_pct=80)

    assert ok is False
    assert "Ladestand des Autos ist unbekannt" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()
    assert controller.manuell_aktiv is False


async def test_start_laden_bei_erreichtem_ziel_wird_abgelehnt():
    controller = await _bereiter_controller()  # Auto bei 62,5 %
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 60, bis_soc_pct=60)
    assert ok is False
    assert "schon erreicht" in meldung
    assert controller.manuell_aktiv is False


async def test_start_entladen_bei_erreichtem_ziel_wird_abgelehnt():
    controller = await _bereiter_controller()
    ok, meldung = await controller.async_manuell_start("entladen", 3.0, 60, bis_soc_pct=70)
    assert ok is False
    assert "schon erreicht" in meldung


async def test_ungueltiges_ziel_wird_abgelehnt():
    controller = await _bereiter_controller()
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 60, bis_soc_pct=150)
    assert ok is False
    assert "zwischen 1 und 100" in meldung


async def test_mit_ziel_darf_die_dauer_bis_zum_hoechstmass_gehen():
    controller = await _bereiter_controller()
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 10_000, bis_soc_pct=80)
    assert ok is True
    assert "bis 80 %" in meldung
    rest = controller.manuell_restsekunden
    assert AMBIBOX_MANUAL_MAX_MINUTES * 60 < rest <= AMBIBOX_MANUAL_MAX_MINUTES_ZIEL * 60
    st = controller.status()
    assert st["manuell_bis_soc_pct"] == 80
    assert st["manuell_soc_fehlt"] is False


async def test_ohne_ziel_bleibt_alles_wie_bisher():
    controller = await _bereiter_controller()
    ok, _ = await controller.async_manuell_start("laden", 3.0, 10_000)
    assert ok is True
    assert controller.manuell_restsekunden <= AMBIBOX_MANUAL_MAX_MINUTES * 60
    assert controller.status()["manuell_bis_soc_pct"] is None
    # Der Ladestand allein beendet nichts.
    await _soc_setzen(controller, 99)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True


# -- Ende am Ziel ---------------------------------------------------------


async def test_laden_endet_am_ziel():
    controller = await _bereiter_controller()
    eintraege, stoerungen = _mit_protokoll(controller)
    await controller.async_manuell_start("laden", 3.0, 60, bis_soc_pct=80)

    await _soc_setzen(controller, 79.9)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True

    await _soc_setzen(controller, 80)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True  # erst eine Messung am Ziel
    await _soc_setzen(controller, 80.1)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)
    assert any(z == "Wallbox: Handtest beendet" and "Ziel-Ladestand erreicht" in g
               for z, g in eintraege)
    # Das gewollte Ende ist keine Störung.
    assert stoerungen == []
    assert controller.status()["manuell_bis_soc_pct"] is None


async def test_entladen_endet_am_ziel():
    controller = await _bereiter_controller(_standardblock({mb.OFF_BATTERY_STATE: ("I", 3)}))
    eintraege, stoerungen = _mit_protokoll(controller)
    ok, _ = await controller.async_manuell_start("entladen", 3.0, 60, bis_soc_pct=50)
    assert ok is True

    controller._treiber.async_read_block = AsyncMock(return_value=_standardblock({
        mb.OFF_SOC: ("f", 50.5), mb.OFF_BATTERY_STATE: ("I", 3),
    }))
    await controller.async_lesen()
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True

    controller._treiber.async_read_block = AsyncMock(return_value=_standardblock({
        mb.OFF_SOC: ("f", 49.0), mb.OFF_BATTERY_STATE: ("I", 3),
    }))
    await controller.async_lesen()
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True  # erst eine Messung am Ziel
    await controller.async_lesen()
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False
    assert any("Ziel-Ladestand erreicht" in g for _, g in eintraege)
    assert stoerungen == []


# -- Ausfall des Ladestands ----------------------------------------------


async def test_ausfall_des_ladestands_bricht_nicht_ab_kuerzt_aber_die_zeit():
    controller = await _bereiter_controller()
    eintraege, stoerungen = _mit_protokoll(controller)
    await controller.async_manuell_start("laden", 3.0, AMBIBOX_MANUAL_MAX_MINUTES_ZIEL,
                                         bis_soc_pct=90)

    await _soc_setzen(controller, None)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True
    assert controller.status()["manuell_soc_fehlt"] is True
    assert controller.manuell_restsekunden <= AMBIBOX_MANUAL_MAX_MINUTES * 60
    assert sum(1 for z, _ in eintraege if z == "Wallbox: Handtest ohne Ladestand") == 1

    # Ein zweiter Lauf ohne Ladestand trägt nicht noch einmal ein.
    await controller.async_keepalive()
    assert sum(1 for z, _ in eintraege if z == "Wallbox: Handtest ohne Ladestand") == 1

    # Kommt er zurück, gilt wieder die volle Zeit.
    await _soc_setzen(controller, 70)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True
    assert controller.status()["manuell_soc_fehlt"] is False
    assert controller.manuell_restsekunden > AMBIBOX_MANUAL_MAX_MINUTES * 60
    assert stoerungen == []


async def test_ohne_ladestand_endet_der_test_nach_dem_gewoehnlichen_mass():
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, AMBIBOX_MANUAL_MAX_MINUTES_ZIEL,
                                         bis_soc_pct=90)
    await _soc_setzen(controller, None)
    await controller.async_keepalive()
    controller._manuell_soc_weg_seit = time.monotonic() - AMBIBOX_MANUAL_MAX_MINUTES * 60 - 1

    await controller.async_keepalive()

    assert controller.manuell_aktiv is False


# -- WebSocket ------------------------------------------------------------


async def test_websocket_reicht_das_ziel_durch_und_setzt_die_vorgabe():
    from custom_components.eeg_energy_optimizer import websocket_api as ws

    ambibox = MagicMock()
    ambibox.async_manuell_start = AsyncMock(return_value=(True, "ok"))
    ambibox.status = MagicMock(return_value={})
    connection = MagicMock()
    hass = MagicMock()

    orig = ws._get_entry_data
    ws._get_entry_data = lambda *_a: (MagicMock(), {"ambibox": ambibox})
    try:
        handler = getattr(ws.ws_ambibox_manual, "__wrapped__", ws.ws_ambibox_manual)
        while hasattr(handler, "__wrapped__"):
            handler = handler.__wrapped__
        await handler(hass, connection, {"id": 1, "action": "charge", "power_kw": 3,
                                         "bis_soc_pct": 80})
        args, kwargs = ambibox.async_manuell_start.await_args
        assert args[2] == AMBIBOX_MANUAL_MAX_MINUTES_ZIEL
        assert kwargs["bis_soc_pct"] == 80

        await handler(hass, connection, {"id": 2, "action": "charge", "power_kw": 3})
        args, kwargs = ambibox.async_manuell_start.await_args
        assert args[2] == 15
        assert kwargs["bis_soc_pct"] is None
    finally:
        ws._get_entry_data = orig
