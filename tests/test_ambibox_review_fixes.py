"""Ambibox: Funde der Reviews 12/2026 (Handtest, Modbus, Lebenszyklus,
Bedienung) — je Fund ein Test, der den Ablauf aus dem Review nachstellt."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.eeg_energy_optimizer.ambibox import controller as mod
from custom_components.eeg_energy_optimizer.ambibox import modbus as mb
from custom_components.eeg_energy_optimizer.const import CONF_AMBIBOX_HOST

from tests.test_ambibox import (
    _bereiter_controller,
    _ess_block,
    _nachlauf_box,
    _standardblock,
)


@pytest.fixture
def uhr(monkeypatch):
    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    return jetzt


def _stoerungen(controller):
    liste: list[dict] = []
    controller.set_beobachter(protokoll=lambda z, g: None, stoerung=lambda **kw: liste.append(kw))
    return liste


# -- Review 1 / F2: alter Automatik-Sollwert nach dem Handtest ---------------


async def test_handtest_loest_automatik_ab_und_nachlauf_folgt(uhr):
    c = await _bereiter_controller()
    await c.async_auto_setzen(-4.0, "haus", "test")
    assert c.auto_aktiv
    ok, _ = await c.async_manuell_start("laden", 3.0, 15)
    assert ok and not c.auto_aktiv
    await c.async_manuell_stopp()
    c._treiber.async_write_ess_target_power.reset_mock()
    await c.async_keepalive()
    # Nachlauf (0 W), nicht der Automatik-Sollwert von vor dem Test (+4000 W)
    c._treiber.async_write_ess_target_power.assert_awaited_once_with(0)
    assert c._nachlauf_bis is not None


# -- Review 1 / 2, Review 3 / 7: Ladestand 0,0 = nicht gemeldet ---------------


async def test_ladestand_und_kapazitaet_null_sind_nicht_gemeldet():
    c = await _bereiter_controller(_standardblock({
        mb.OFF_SOC: ("f", 0.0), mb.OFF_CAPACITY: ("f", 0.0),
    }))
    assert c.zustand.soc_pct is None
    assert c.zustand.kapazitaet_kwh is None
    assert c.auto_verfuegbar is False
    ok, text = await c.async_manuell_start("laden", 3.0, 15, bis_soc_pct=80)
    assert not ok and "unbekannt" in text


async def test_ladestand_ueber_100_ist_nicht_gemeldet():
    c = await _bereiter_controller(_standardblock({mb.OFF_SOC: ("f", 250.0)}))
    assert c.zustand.soc_pct is None


# -- Review 1 / 3: Ziel jenseits der Fahrzeuggrenzen, Stillstand --------------


async def test_ziel_ueber_der_ladegrenze_des_autos_wird_abgelehnt():
    c = await _bereiter_controller(_standardblock({
        mb.OFF_SOC: ("f", 50.0), mb.OFF_MAX_SOC: ("f", 80.0),
    }))
    ok, text = await c.async_manuell_start("laden", 3.0, 60, bis_soc_pct=100)
    assert not ok and "Ladegrenze" in text
    ok, _ = await c.async_manuell_start("laden", 3.0, 60, bis_soc_pct=75)
    assert ok


async def test_ziel_test_endet_wenn_das_auto_nichts_mehr_annimmt(uhr):
    c = await _bereiter_controller(_standardblock({
        mb.OFF_SOC: ("f", 50.0), mb.OFF_BATTERY_STATE: ("I", 1), mb.OFF_POWER_AC: ("i", 0),
    }))
    ok, _ = await c.async_manuell_start("laden", 3.0, 60, bis_soc_pct=90)
    assert ok
    assert c.zustand.richtung == "aus"
    uhr[0] += mod.AMBIBOX_ZIEL_STILLSTAND_S - 1
    await c.async_keepalive()
    assert c.manuell_aktiv
    uhr[0] += 2
    await c.async_keepalive()
    assert not c.manuell_aktiv
    assert "nimmt seit" in c.status()["manuell_fehler"]


# -- Review 1 / 4, Review 3 / 1: Nachlauf nur auf frischen Messungen ----------


async def _im_nachlauf():
    c = await _bereiter_controller()
    await c.async_manuell_start("laden", 8.0, 15)
    await c.async_manuell_stopp()
    return c


async def test_nachlauf_ohne_frische_messung_stoppt_nicht_hart():
    c = await _im_nachlauf()
    c._zustand.leistung_kw, c._zustand.richtung = 7.3, "laden"
    c._gelesen = False  # Box antwortet nicht mehr
    c._nachlauf_seit -= 60
    for _ in range(5):
        await c.async_keepalive()
    c._treiber.async_stop_charge.assert_not_awaited()


async def test_nachlauf_harter_stopp_wird_wiederholt_wenn_er_scheitert():
    c = await _im_nachlauf()
    c._nachlauf_seit -= 30
    c._treiber.async_stop_charge = AsyncMock(return_value=False)
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()
    assert c._nachlauf_hart is False
    c._treiber.async_stop_charge = AsyncMock(return_value=True)
    await c.async_keepalive()
    assert c._nachlauf_hart is True
    c._treiber.async_stop_charge.assert_awaited_once()


# -- Review 1 / 5, F3: Stopp überholt einen laufenden Start -------------------


async def test_stopp_waehrend_des_starts_geht_nicht_verloren():
    c = await _bereiter_controller()
    schreibfolge = []
    tor = asyncio.Event()

    async def schreiben(w):
        schreibfolge.append(w)
        if w != 0:
            await tor.wait()
        return True

    c._treiber.async_write_ess_target_power = AsyncMock(side_effect=schreiben)
    start = asyncio.create_task(c.async_manuell_start("laden", 5.0, 15))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    await c.async_manuell_stopp()
    tor.set()
    ok, text = await start
    assert not ok and "gestoppt" in text
    assert c.manuell_aktiv is False
    assert schreibfolge[-1] == 0
    assert c._nachlauf_bis is not None


# -- Review 1 / 6, 7, F8: zweiter Start, veralteter Zustand -------------------


async def test_zweiter_start_waehrend_eines_tests_wird_abgelehnt():
    c = await _bereiter_controller(_standardblock({mb.OFF_BATTERY_STATE: ("I", 3)}))
    assert (await c.async_manuell_start("laden", 3.0, 15))[0]
    ok, text = await c.async_manuell_start("entladen", 3.0, 15)
    assert not ok and "erst stoppen" in text


async def test_start_ohne_frisches_lesen_wird_abgelehnt():
    c = await _bereiter_controller()
    c._treiber.async_read_block = AsyncMock(return_value=None)
    await c.async_lesen()
    ok, text = await c.async_manuell_start("laden", 3.0, 15)
    assert not ok and "nicht erreichbar" in text


# -- Review 3 / 2, F5: einzelner Lesefehler -----------------------------------


async def test_ein_verfehlter_ess_block_beendet_die_automatik_nicht():
    c = await _bereiter_controller()
    await c.async_auto_setzen(3.0, "netz", "test")
    c._treiber.async_read_ess = AsyncMock(return_value=None)
    await c.async_lesen()
    assert c._roh_ess is not None and c.auto_verfuegbar
    await c.async_keepalive()
    assert c.auto_aktiv
    await c.async_lesen()
    await c.async_lesen()  # dritter Fehlschlag in Folge
    assert c._roh_ess is None


async def test_ein_verfehlter_ev_block_beendet_die_automatik_erst_nach_der_frist(uhr):
    c = await _bereiter_controller()
    await c.async_auto_setzen(3.0, "netz", "test")
    c._treiber.async_read_block = AsyncMock(return_value=None)
    await c.async_lesen()
    assert c.auto_verfuegbar
    await c.async_keepalive()
    assert c.auto_aktiv
    uhr[0] += mod.AMBIBOX_LESE_TOLERANZ_S + 1
    c._auto_gesetzt_um = uhr[0]  # der Executor erneuert weiter
    await c.async_keepalive()
    assert not c.auto_aktiv
    assert c.status()["auto_grund"] == "Wallbox nicht erreichbar"


# -- Review 4 / F1: Altersfrist des Automatik-Sollwerts -----------------------


async def test_automatik_sollwert_ohne_erneuerung_wird_beendet(uhr):
    c = await _bereiter_controller()
    stoerungen = _stoerungen(c)
    await c.async_auto_setzen(3.0, "netz", "test")
    uhr[0] += 60
    await c.async_keepalive()
    assert c.auto_aktiv
    c._treiber.async_write_ess_target_power.reset_mock()
    uhr[0] += mod.AUTO_SOLLWERT_MAX_ALTER_S
    await c.async_keepalive()
    assert not c.auto_aktiv
    c._treiber.async_write_ess_target_power.assert_awaited_with(0)
    assert c._nachlauf_bis is not None
    assert stoerungen[-1]["message_hash"] == "veraltet"


# -- Review 3 / 5, F4: Nachlauf gegen neuen Test -------------------------------


async def test_nachlauf_schritt_im_start_haelt_still():
    c = await _im_nachlauf()
    c._start_laeuft = True
    c._treiber.async_write_ess_target_power.reset_mock()
    await c._nachlauf_schritt()
    c._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_nachlauf_stoppt_nicht_hart_wenn_waehrenddessen_ein_test_startet():
    c = await _im_nachlauf()
    c._nachlauf_seit -= 30
    _nachlauf_box(c, kw=9.8)
    await c.async_keepalive()  # ein Treffer

    async def neuer_test(w):
        c._manuell_richtung = "laden"  # Start kam während des awaits
        return True

    _nachlauf_box(c, kw=9.8)
    c._treiber.async_write_ess_target_power = AsyncMock(side_effect=neuer_test)
    await c._nachlauf_schritt()
    c._treiber.async_stop_charge.assert_not_awaited()


# -- F6: Stopp unterwegs, dann Entladen ---------------------------------------


async def test_stopp_mit_shutdown_im_await_hinterlaesst_keinen_nachlauf():
    c = await _bereiter_controller()
    await c.async_manuell_start("laden", 8.0, 15)

    async def schreiben(w):
        c._stillgelegt = True  # Entladen kam dazwischen
        return False

    c._treiber.async_write_ess_target_power = AsyncMock(side_effect=schreiben)
    await c.async_manuell_stopp()
    assert c._nachlauf_bis is None
    c._treiber.async_stop_charge.assert_awaited_once()  # 0 W nicht bestätigt


# -- Review 3 / 6: Obergrenze -------------------------------------------------


def test_platzhalter_leistung_gilt_als_nicht_gemeldet():
    regs = _standardblock({mb.OFF_MAX_CHARGE_POWER: ("I", 0xFFFFFFFF)})
    assert mb.read_u32_leistung(regs, mb.OFF_MAX_CHARGE_POWER) is None


async def test_obergrenze_nimmt_den_kleineren_stellbereich_und_die_feste_kappe():
    c = await _bereiter_controller(_standardblock({
        mb.OFF_MAX_CHARGE_POWER: ("I", 0xFFFFFFFF),
    }))
    ok, text = await c.async_manuell_start("laden", 30.0, 15)
    assert not ok and "11,0".replace(",", ".") in text  # keine Meldung → 11 kW
    c._zustand.max_charge_kw = 50.0
    ok, text = await c.async_manuell_start("laden", 30.0, 15)
    assert not ok and "22.0" in text
    c._zustand.ess_max_charge_kw = 7.0
    ok, text = await c.async_manuell_start("laden", 8.0, 15)
    assert not ok and "7.0" in text


async def test_sollwert_ausserhalb_int32_wird_abgewiesen_statt_zu_werfen():
    t = mb.AmbiboxModbus("h")
    assert await t.async_write_ess_target_power(2 ** 40) is False
    assert t.write_failures == 1 and t.read_failures == 0


# -- Review 3 / 3, 4: Client-Frist, getrennte Fehlerzähler --------------------


async def test_client_mit_kurzer_frist_ohne_wiederholungen(monkeypatch):
    erzeugt = {}

    class Client:
        connected = False

        def __init__(self, host, **kw):
            erzeugt.update(kw)

        async def connect(self):
            return False

        def close(self):
            pass

    monkeypatch.setattr(mb, "AsyncModbusTcpClient", Client)
    t = mb.AmbiboxModbus("192.168.1.70", port=502)
    assert await t.async_write_ess_target_power(0) is False
    assert erzeugt["timeout"] <= 3 and erzeugt["retries"] == 0
    # Verbindungsfehler beim Schreiben zählt nicht als Lesefehler, und der
    # Text nennt die Adresse nicht.
    assert t.read_failures == 0 and t.write_failures == 1
    assert "192.168.1.70" not in t.last_error and t.last_error_art == "connect"


async def test_zusatzblock_baut_keine_eigene_verbindung_auf(monkeypatch):
    t = mb.AmbiboxModbus("h")
    t.async_connect = AsyncMock(return_value=True)
    assert await t.async_read_ess() is None
    t.async_connect.assert_not_awaited()


async def test_schreibfehler_traegt_den_exception_code(monkeypatch):
    t = mb.AmbiboxModbus("h")
    t._client = SimpleNamespace(
        connected=True,
        write_registers=AsyncMock(return_value=SimpleNamespace(
            isError=lambda: True, exception_code=3,
        )),
    )
    assert await t.async_write_ess_target_power(1000) is False
    assert "(Code 3)" in t.last_error and t.read_failures == 0


async def test_ueberlappende_lesetakte_werden_uebersprungen():
    c = await _bereiter_controller()
    tor = asyncio.Event()

    async def langsam():
        await tor.wait()
        return _standardblock()

    c._treiber.async_read_block = AsyncMock(side_effect=langsam)
    erster = asyncio.create_task(c.async_lesen())
    await asyncio.sleep(0)
    await c.async_lesen()  # kehrt sofort zurück
    tor.set()
    await erster
    assert c._treiber.async_read_block.await_count == 1


# -- Review 5: Telemetrie und Status ------------------------------------------


async def test_automatik_schreibfehler_ohne_adresse_und_erst_in_folge():
    c = await _bereiter_controller(config={CONF_AMBIBOX_HOST: "192.168.1.70"})
    stoerungen = _stoerungen(c)
    c._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    c._treiber.last_error = "connect: keine Verbindung zu 192.168.1.70:502"
    c._treiber.last_error_art = "connect"
    await c.async_auto_setzen(3.0, "netz", "t")
    await c.async_keepalive()
    assert stoerungen == []
    await c.async_keepalive()
    assert len(stoerungen) == 1
    kontext = stoerungen[0]["context"]
    assert kontext["art"] == "connect" and "192.168.1.70" not in str(kontext)


async def test_handtest_schreibfehler_gehen_an_die_telemetrie():
    c = await _bereiter_controller()
    stoerungen = _stoerungen(c)
    await c.async_manuell_start("laden", 3.0, 15)
    c._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    for _ in range(3):
        await c.async_keepalive()
    assert [s["message_hash"] for s in stoerungen] == ["schreibfehler"]
    assert stoerungen[0]["category"] == "ambibox_test"


async def test_handtest_startfehler_geht_an_die_telemetrie():
    c = await _bereiter_controller()
    stoerungen = _stoerungen(c)
    c._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    ok, _ = await c.async_manuell_start("laden", 3.0, 15)
    assert not ok
    assert stoerungen[-1]["message_hash"] == "start_schreibfehler"


async def test_status_behaelt_den_abbruchgrund_und_nennt_keine_adresse(uhr):
    c = await _bereiter_controller(config={CONF_AMBIBOX_HOST: "192.168.1.70"})
    _stoerungen(c)
    await c.async_manuell_start("laden", 3.0, 15)
    uhr[0] += 10
    await c.async_keepalive()  # Box läuft — gesehen
    c._treiber.async_read_block = AsyncMock(return_value=_standardblock({
        mb.OFF_SESSION_STATE: ("I", 9),
    }))
    await c.async_lesen()
    await c.async_keepalive()
    st = c.status()
    assert st["manuell_aktiv"] is False
    assert "Fehler" in st["manuell_fehler"] and "Fehler" in st["manuell_ende_grund"]
    c._treiber.last_error = "read: keine Verbindung zu 192.168.1.70:502"
    st = c.status()
    assert "host" not in st and "port" not in st
    assert "192.168.1.70" not in st["last_error"]


# -- Review 4 / F7: Setup-Abbruch legt die Ambibox still ----------------------


async def test_abbruch_legt_ambibox_still_und_meldet_ihre_takte_ab():
    import importlib
    from unittest.mock import patch

    import custom_components.eeg_energy_optimizer as integ
    from custom_components.eeg_energy_optimizer.const import DOMAIN

    ambibox = MagicMock()
    ambibox.async_shutdown = AsyncMock()
    takt = MagicMock()
    hass, entry = MagicMock(), SimpleNamespace(entry_id="e1")
    hass.data = {DOMAIN: {"e1": {"ambibox": ambibox, "ambibox_takte": [takt]}}}
    with patch.object(importlib, "import_module",
                      return_value=SimpleNamespace(async_unload_entry=AsyncMock())):
        await integ._aufraeumen_nach_abbruch(hass, entry)
    ambibox.async_shutdown.assert_awaited_once()
    takt.assert_called_once()
    assert "ambibox_takte" not in hass.data[DOMAIN]["e1"]
