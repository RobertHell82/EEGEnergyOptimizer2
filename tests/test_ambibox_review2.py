"""Ambibox: zweites Review 12/2026 (Controller) — Nachlauf gegen die
Automatik, gescheiterter Start, Ablauf des Nachlaufs, Adresse im Protokoll,
harter Stopp gegen neuen Start, überholter Start, einzelner Lesefehler."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.eeg_energy_optimizer.ambibox import controller as mod
from custom_components.eeg_energy_optimizer.const import CONF_AMBIBOX_HOST

from tests.test_ambibox import _bereiter_controller, _nachlauf_box


@pytest.fixture
def uhr(monkeypatch):
    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    return jetzt


def _beobachten(c):
    stoerungen: list[dict] = []
    eintraege: list[tuple[str, str]] = []
    c.set_beobachter(
        protokoll=lambda z, g: eintraege.append((z, g)),
        stoerung=lambda **kw: stoerungen.append(kw),
    )
    return stoerungen, eintraege


async def _im_nachlauf(**kw):
    c = await _bereiter_controller(**kw)
    beob = _beobachten(c)
    assert (await c.async_manuell_start("laden", 8.0, 15))[0]
    await c.async_manuell_stopp()
    assert c._nachlauf_bis is not None
    return c, *beob


# -- 1: „ruhe“ der Automatik schneidet den Nachlauf nicht ab -------------------


async def test_automatik_ruhe_laesst_den_nachlauf_bis_zum_harten_stopp_laufen(uhr):
    c, stoerungen, _ = await _im_nachlauf()
    await c.async_auto_setzen(0.0, "ruhe", "Plan: nichts")
    assert c._nachlauf_bis is not None and not c.auto_aktiv

    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 5
    for _ in range(mod.AMBIBOX_NACHLAUF_TREFFER):
        _nachlauf_box(c, kw=9.8)
        await c.async_auto_setzen(0.0, "ruhe", "Plan: nichts")  # Executor, alle 30 s
        await c.async_keepalive()
        uhr[0] += 10

    c._treiber.async_stop_charge.assert_awaited_once()
    assert [s["message_hash"] for s in stoerungen] == ["nachlauf"]


async def test_automatik_mit_sollwert_loest_den_nachlauf_ab():
    c, _, _ = await _im_nachlauf()
    await c.async_auto_setzen(3.0, "netz", "unter Minimum")
    assert c._nachlauf_bis is None and c.auto_aktiv


# -- 2: gescheiterter Start nimmt den Sollwert trotzdem zurück -----------------


async def test_gescheiterter_start_schreibt_null_nach_und_startet_den_nachlauf():
    c = await _bereiter_controller()
    stoerungen, _ = _beobachten(c)
    folge: list[int] = []

    async def schreiben(w):
        folge.append(w)
        return w == 0  # der Startsollwert läuft in den Timeout

    c._treiber.async_write_ess_target_power = AsyncMock(side_effect=schreiben)
    ok, text = await c.async_manuell_start("laden", 8.0, 15)
    assert not ok and "nicht angekommen" in text
    assert folge == [-8000, 0]
    assert c._nachlauf_bis is not None
    assert c.status()["manuell_fehler"]
    assert stoerungen[-1]["message_hash"] == "start_schreibfehler"


# -- 3: Ablauf des Nachlaufs ohne Freigabe wird gemeldet -----------------------


async def test_nachlauf_der_weiterlaeuft_meldet_sich_beim_ablauf(uhr):
    c, stoerungen, eintraege = await _im_nachlauf()
    c._treiber.async_stop_charge = AsyncMock(return_value=False)  # nie quittiert
    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 5
    for _ in range(3):
        _nachlauf_box(c, kw=9.8)
        await c.async_keepalive()
        uhr[0] += 10
    assert stoerungen == []

    uhr[0] += mod.AMBIBOX_NACHLAUF_S
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()
    assert c._nachlauf_bis is None
    assert [s["message_hash"] for s in stoerungen] == ["nachlauf_offen"]
    assert stoerungen[0]["category"] == "ambibox_test"
    assert stoerungen[0]["context"]["treffer"] >= 1
    assert eintraege[-1][0] == "Wallbox: Nachlauf ohne Freigabe"
    assert "9,8 kW" in c.status()["manuell_fehler"]


async def test_nachlauf_ohne_jede_frische_messung_meldet_sich_beim_ablauf(uhr):
    c, stoerungen, _ = await _im_nachlauf()
    c._gelesen = False  # Box antwortet nach dem Stopp nicht mehr
    uhr[0] += mod.AMBIBOX_NACHLAUF_S + 1
    await c.async_keepalive()
    assert [s["message_hash"] for s in stoerungen] == ["nachlauf_offen"]
    assert "nicht gemeldet" in c.status()["manuell_fehler"]


async def test_nachlauf_mit_ruhiger_box_laeuft_still_aus(uhr):
    """Kein Fluss mehr, sidOS meldet nur noch nicht „steuerbar“ — das ist
    keine Störung."""
    c, stoerungen, eintraege = await _im_nachlauf()
    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 5
    _nachlauf_box(c, kw=0.0, ess_state=3)
    await c.async_keepalive()
    uhr[0] += mod.AMBIBOX_NACHLAUF_S
    await c.async_keepalive()
    assert c._nachlauf_bis is None
    assert stoerungen == []
    assert not any(z == "Wallbox: Nachlauf ohne Freigabe" for z, _ in eintraege)


# -- 4: Aktivitätsprotokoll ohne Adresse --------------------------------------


async def test_protokoll_nicht_erreichbar_nennt_keine_adresse():
    c = await _bereiter_controller(config={CONF_AMBIBOX_HOST: "192.168.1.50"})
    _, eintraege = _beobachten(c)
    c._treiber.async_read_block = AsyncMock(return_value=None)
    c._treiber.last_error = "read: Not connected[AsyncModbusTcpClient 192.168.1.50:502]"
    await c.async_lesen()
    zustand, grund = eintraege[-1]
    assert zustand == "Wallbox: nicht erreichbar"
    assert "192.168.1.50" not in grund and "Wallbox" in grund


# -- 5a: Start zwischen 0 W und Stop Charge des harten Stopps ------------------


async def test_harter_stopp_schickt_kein_stop_charge_wenn_dazwischen_ein_test_startet(uhr):
    c, stoerungen, _ = await _im_nachlauf()
    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 5
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()  # ein Treffer

    async def ev_null(w):
        c._start_laeuft = True  # Start kam in diesem await
        return True

    c._treiber.async_write_target_power = AsyncMock(side_effect=ev_null)
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()
    c._treiber.async_stop_charge.assert_not_awaited()
    assert c._nachlauf_hart is False and stoerungen == []


async def test_harter_stopp_beim_beenden_bleibt_vollstaendig():
    c, _, _ = await _im_nachlauf()
    c._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    await c.async_shutdown()
    c._treiber.async_stop_charge.assert_awaited_once()


# -- 5b: vom Entladen überholter Start sichert sein 0 W ab ---------------------


async def test_ueberholter_start_stoppt_hart_wenn_die_null_scheitert():
    c = await _bereiter_controller()
    treiber = c._treiber

    async def wecken_mit_shutdown():
        await c.async_shutdown()
        return True

    async def schreiben(w):
        return w != 0  # Sollwert kommt an, die Rücknahme nicht

    treiber.async_ess_wake_up = AsyncMock(side_effect=wecken_mit_shutdown)
    treiber.async_write_ess_target_power = AsyncMock(side_effect=schreiben)
    ok, _ = await c.async_manuell_start("laden", 8.0, 15)
    assert not ok
    treiber.async_stop_charge.assert_awaited_once()


# -- 5c: einzelner Lesefehler im Ziel-Test ------------------------------------


async def test_ein_lesefehler_im_ziel_test_ist_kein_ladestandsausfall(uhr):
    c = await _bereiter_controller()
    _, eintraege = _beobachten(c)
    assert (await c.async_manuell_start("laden", 3.0, 60, bis_soc_pct=90))[0]
    c._treiber.async_read_block = AsyncMock(return_value=None)
    await c.async_lesen()
    uhr[0] += 10
    await c.async_keepalive()
    assert c._manuell_soc_weg_seit is None
    assert not any(z == "Wallbox: Handtest ohne Ladestand" for z, _ in eintraege)

    uhr[0] += mod.AMBIBOX_LESE_TOLERANZ_S
    await c.async_keepalive()
    assert c._manuell_soc_weg_seit == 1000.0  # ab dem letzten guten Lesen
    assert eintraege[-1][0] == "Wallbox: Handtest ohne Ladestand"
    assert "in 60 min" in eintraege[-1][1] or "in 59 min" in eintraege[-1][1]
    assert c.manuell_aktiv
