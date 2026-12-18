"""Tests für die Ambibox-Anbindung (ambibox/).

Zwei Ebenen: die Dekodierung der Rohregister (``modbus.py``) und die Deutung
zum Fahrzeugzustand samt Controller-Takt (``controller.py``). Der Treiber ist
in den Controller-Tests ein Mock — echte Modbus-Verbindungen gibt es hier
nicht.
"""

import asyncio
import struct
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.eeg_energy_optimizer.ambibox import modbus as mb
from custom_components.eeg_energy_optimizer.ambibox.controller import (
    AmbiboxController,
    ambibox_connector,
    ambibox_enabled,
    ambibox_port,
    ambibox_unit_id,
    create_ambibox,
    normalisiere_host,
)
from custom_components.eeg_energy_optimizer.const import (
    CONF_AMBIBOX_CONNECTOR,
    CONF_AMBIBOX_HOST,
    CONF_AMBIBOX_PORT,
    CONF_AMBIBOX_UNIT_ID,
    CONF_WALLBOX_TYPE,
    WALLBOX_TYPE_AMBIBOX,
)


# ---------------------------------------------------------------------------
# Hilfsmittel: einen Registerblock bauen
# ---------------------------------------------------------------------------


def _worte(fmt: str, wert) -> list[int]:
    """Einen 32-Bit-Wert in seine zwei Register zerlegen — low word zuerst,
    wie die Ambibox sie liefert."""
    roh = struct.pack(">" + fmt, wert)
    hoch, niedrig = struct.unpack(">HH", roh)
    return [niedrig, hoch]


def _block(werte: dict) -> list[int]:
    """Einen vollständigen Input-Block mit den angegebenen Werten.

    Schlüssel sind Offsets, Werte Tupel ``(format, zahl)`` — etwa
    ``{54: ("f", 62.5)}`` für einen Ladestand von 62,5 %.
    """
    regs = [0] * mb.INPUT_LENGTH
    for offset, (fmt, zahl) in werte.items():
        regs[offset], regs[offset + 1] = _worte(fmt, zahl)
    return regs


def _standardblock(over: dict | None = None) -> list[int]:
    """Ein angestecktes, ladendes Fahrzeug — Ausgangslage der meisten Tests."""
    werte = {
        mb.OFF_POWER_AC: ("i", 7300),
        mb.OFF_CAPACITY: ("f", 64000.0),
        mb.OFF_SOC: ("f", 62.5),
        mb.OFF_SOH: ("f", 98.5),
        mb.OFF_MAX_CHARGE_POWER: ("I", 11000),
        mb.OFF_MAX_DISCHARGE_POWER: ("I", 10000),
        mb.OFF_BATTERY_STATE: ("I", 2),  # CHARGE
        mb.OFF_CONTROL_MODE: ("I", 1),  # CONTROLLABLE
        mb.OFF_CHARGE_PROTOCOL: ("I", 5),  # ISO 15118-20
        mb.OFF_SESSION_STATE: ("I", 5),  # CHARGE_LOOP
        mb.OFF_EV_CONNECTED: ("I", 1),
        mb.OFF_SECONDS_TO_DEPARTURE: ("I", 7305),
        mb.OFF_DEPARTURE_SOC: ("f", 80.0),
        mb.OFF_SESSION_IMPORT: ("f", 4300.0),
    }
    werte.update(over or {})
    return _block(werte)


def _deute(regs):
    return AmbiboxController(None, {}, None)._deuten(regs)


# ---------------------------------------------------------------------------
# Adressraster und Dekodierung
# ---------------------------------------------------------------------------


def test_adressraster_je_ladepunkt():
    """Input-Block alle 200, Holding-Block alle 100 Register."""
    assert mb.input_base(1) == 4000
    assert mb.input_base(2) == 4200
    assert mb.input_base(10) == 5800
    assert mb.holding_base(1) == 3000
    assert mb.holding_base(2) == 3100
    assert mb.holding_base(10) == 3900


def test_block_passt_in_einen_lesevorgang():
    """104 Register bleiben unter der Modbus-Grenze von 125."""
    assert mb.INPUT_LENGTH == 104
    assert mb.INPUT_LENGTH <= 125
    # Der letzte dokumentierte Wert muss noch hineinpassen.
    assert mb.OFF_REPLUG_REQUIRED + 2 <= mb.INPUT_LENGTH


def test_dekodierung_der_datentypen():
    regs = _block({
        0: ("f", 230.5),
        2: ("i", -7281),
        4: ("I", 4294967295),
        6: ("I", 1),
    })
    assert mb.read_f32(regs, 0) == pytest.approx(230.5, abs=0.01)
    assert mb.read_i32(regs, 2) == -7281
    assert mb.read_u32(regs, 4) == 4294967295
    assert mb.read_bool(regs, 6) is True
    assert mb.read_bool(regs, 8) is False


def test_wortreihenfolge_wie_an_der_echten_ambibox():
    """Rohregister, wie eine Ambibox sie geliefert hat (Ansfelden,
    03.11.2026): das niedrige Wort zuerst. Mit „high word zuerst“ gelesen
    stand der Sitzungszustand auf 524288 und die höchste Ladeleistung auf
    668 467 kW, der Ladestand auf 0 %."""
    regs = [0] * mb.INPUT_LENGTH
    regs[mb.OFF_SESSION_STATE:mb.OFF_SESSION_STATE + 2] = [0x0008, 0x0000]
    regs[mb.OFF_MAX_CHARGE_POWER:mb.OFF_MAX_CHARGE_POWER + 2] = [0x27D8, 0x0000]
    regs[mb.OFF_MAX_DISCHARGE_POWER:mb.OFF_MAX_DISCHARGE_POWER + 2] = [0x2710, 0x0000]
    # 62,5 % = 0x427A0000 → Register [0x0000, 0x427A]
    regs[mb.OFF_SOC:mb.OFF_SOC + 2] = [0x0000, 0x427A]
    assert mb.read_u32(regs, mb.OFF_SESSION_STATE) == 8
    assert mb.read_u32(regs, mb.OFF_MAX_CHARGE_POWER) == 10200
    assert mb.read_u32(regs, mb.OFF_MAX_DISCHARGE_POWER) == 10000
    assert mb.read_f32(regs, mb.OFF_SOC) == pytest.approx(62.5)
    assert _deute(regs).session_state == 8


async def test_sollwert_wird_low_word_zuerst_geschrieben():
    """Schreiben nutzt dieselbe Reihenfolge wie Lesen — sonst käme ein
    Sollwert von −3000 W als 0xF448_FFFF an."""
    treiber = mb.AmbiboxModbus("10.0.0.1")
    client = MagicMock()
    client.connected = True
    ok = MagicMock()
    ok.isError.return_value = False
    client.write_registers = AsyncMock(return_value=ok)
    treiber._client = client
    assert await treiber.async_write_target_power(-3000)
    werte = client.write_registers.await_args.kwargs["values"]
    assert werte == [0xF448, 0xFFFF]
    assert mb.read_i32(werte, 0) == -3000


def test_dekodierung_ausserhalb_des_blocks_ist_none():
    """Ein zu kurzer Block liefert None statt einer IndexError-Kaskade."""
    kurz = [0, 0]
    assert mb.read_f32(kurz, 4) is None
    assert mb.read_i32(kurz, 4) is None
    assert mb.read_u32(kurz, 4) is None
    assert mb.read_bool(kurz, 4) is None


def test_nan_gilt_nicht_als_messwert():
    """NaN heißt „unbekannt" — sonst stünde „nan %" in der Anzeige."""
    regs = _block({0: ("f", float("nan"))})
    assert mb.read_f32(regs, 0) is None


# ---------------------------------------------------------------------------
# Deutung zum Fahrzeugzustand
# ---------------------------------------------------------------------------


def test_angestecktes_fahrzeug_wird_gedeutet():
    z = _deute(_standardblock())
    assert z.verbunden is True
    assert z.soc_pct == pytest.approx(62.5)
    assert z.kapazitaet_kwh == pytest.approx(64.0)
    # Energie im Akku = Kapazität × Ladestand
    assert z.energie_kwh == pytest.approx(40.0)
    assert z.session_text == "Lädt"
    assert z.protokoll_text == "ISO 15118-20"
    assert z.bidirektional_faehig is True
    assert z.steuerbar is True
    assert z.control_mode_text == "Voll steuerbar"
    assert z.max_charge_kw == pytest.approx(11.0)
    assert z.max_discharge_kw == pytest.approx(10.0)
    assert z.abfahrt_in_s == 7305
    assert z.abfahrt_soc_pct == pytest.approx(80.0)
    assert z.session_geladen_kwh == pytest.approx(4.3)


def test_richtung_kommt_aus_dem_batteriezustand_nicht_aus_dem_vorzeichen():
    """Die Vorzeichenkonvention der Ambibox ist ungeklärt.

    Deshalb wird die Leistung als Betrag geführt und die Richtung aus dem
    dokumentierten Batteriezustand abgeleitet — dieselbe negative Leistung
    heißt beim Laden „laden" und beim Entladen „entladen".
    """
    laden = _deute(_standardblock({
        mb.OFF_POWER_AC: ("i", -7300),
        mb.OFF_BATTERY_STATE: ("I", 2),
    }))
    assert laden.richtung == "laden"
    assert laden.leistung_kw == pytest.approx(7.3)

    entladen = _deute(_standardblock({
        mb.OFF_POWER_AC: ("i", -7300),
        mb.OFF_BATTERY_STATE: ("I", 3),
    }))
    assert entladen.richtung == "entladen"
    assert entladen.leistung_kw == pytest.approx(7.3)


def test_restleistung_im_ruhezustand_wird_zu_null():
    """Ohne Ladevorgang ist eine Kleinstleistung Rauschen der Elektronik."""
    z = _deute(_standardblock({
        mb.OFF_POWER_AC: ("i", 12),
        mb.OFF_BATTERY_STATE: ("I", 1),  # IDLE
    }))
    assert z.richtung == "aus"
    assert z.leistung_kw == 0.0


def test_kein_fahrzeug_angesteckt():
    z = _deute(_block({
        mb.OFF_EV_CONNECTED: ("I", 0),
        mb.OFF_SESSION_STATE: ("I", 8),  # STOPPED
    }))
    assert z.verbunden is False
    # Der Sitzungszustand der Box interessiert nicht, wenn nichts dranhängt.
    assert z.session_text == "Kein Fahrzeug angesteckt"


def test_replug_wird_gemeldet():
    z = _deute(_standardblock({mb.OFF_REPLUG_REQUIRED: ("I", 1)}))
    assert z.replug_required is True


def test_fehler_flagset_wird_aufgeloest():
    """Eine Zahl, mehrere Fehler — Beispiel aus dem Herstellerdokument."""
    z = _deute(_standardblock({
        # Bit 3 (Steckertemperatur) + Bit 5 (Not-Aus) = 40
        mb.OFF_EVCHARGER_ERROR: ("I", 40),
    }))
    assert "Steckertemperatur" in z.fehler
    assert "Not-Aus" in z.fehler
    assert len(z.fehler) == 2


def test_fehler_aus_beiden_flagsets():
    z = _deute(_standardblock({
        mb.OFF_EVCHARGER_ERROR: ("I", 1 << 0),  # EV_COMMUNICATION
        mb.OFF_BATTERY_ERROR: ("I", 1 << 5),  # TEMPERATURE_OVER
    }))
    assert "Kommunikation mit dem Fahrzeug" in z.fehler
    assert "Temperatur zu hoch" in z.fehler


def test_unbekanntes_fehlerbit_wird_nicht_verschluckt():
    """Ein Bit ohne Namen darf nicht als „kein Fehler" durchgehen."""
    z = _deute(_standardblock({mb.OFF_EVCHARGER_ERROR: ("I", 1 << 20)}))
    assert z.fehler
    assert "Unbekannter Fehlercode" in z.fehler[0]


def test_nicht_steuerbares_fahrzeug():
    z = _deute(_standardblock({
        mb.OFF_CONTROL_MODE: ("I", 0),
        mb.OFF_CHARGE_PROTOCOL: ("I", 2),  # DIN 70121
    }))
    assert z.steuerbar is False
    assert z.control_mode_text == "Nicht steuerbar"
    assert z.bidirektional_faehig is False
    assert z.protokoll_text == "DIN 70121"


def test_unbekannter_sitzungszustand_bleibt_lesbar():
    z = _deute(_standardblock({mb.OFF_SESSION_STATE: ("I", 42)}))
    assert z.session_text == "Zustand 42"


# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------


def test_wallbox_typ_schaltet_die_anbindung():
    assert ambibox_enabled({CONF_WALLBOX_TYPE: WALLBOX_TYPE_AMBIBOX}) is True
    assert ambibox_enabled({CONF_WALLBOX_TYPE: "Ambibox"}) is True  # Groß/klein egal
    assert ambibox_enabled({CONF_WALLBOX_TYPE: ""}) is False
    assert ambibox_enabled({}) is False


@pytest.mark.parametrize("eingabe,erwartet", [
    ("192.168.1.70", "192.168.1.70"),
    ("http://192.168.1.70/", "192.168.1.70"),
    ("https://ambibox.local/status", "ambibox.local"),
    ("192.168.1.70:502", "192.168.1.70"),
    ("  192.168.1.70  ", "192.168.1.70"),
    ("", ""),
    (None, ""),
])
def test_adresse_wird_aus_einer_url_geschaelt(eingabe, erwartet):
    """Die Ambibox hat ein Webinterface — die URL liegt nahe, pymodbus kann
    damit nichts anfangen."""
    assert normalisiere_host(eingabe) == erwartet


def test_ungueltige_werte_fallen_auf_die_vorgabe_zurueck():
    assert ambibox_port({CONF_AMBIBOX_PORT: "quatsch"}) == 502
    assert ambibox_unit_id({CONF_AMBIBOX_UNIT_ID: None}) == 1
    assert ambibox_connector({CONF_AMBIBOX_CONNECTOR: 99}) == 1
    assert ambibox_connector({CONF_AMBIBOX_CONNECTOR: 3}) == 3


def test_create_ambibox_ohne_wallbox_ist_none():
    assert create_ambibox(MagicMock(), {}) is None


def test_create_ambibox_ohne_adresse_liefert_controller_ohne_treiber():
    """Kein Host heißt: Sensoren existieren und stehen auf „nicht verfügbar" —
    die Integration darf daran nicht scheitern."""
    controller = create_ambibox(MagicMock(), {CONF_WALLBOX_TYPE: WALLBOX_TYPE_AMBIBOX})
    assert controller is not None
    assert controller.verfuegbar is False


def test_create_ambibox_baut_den_treiber_mit_dem_ladepunkt():
    controller = create_ambibox(MagicMock(), {
        CONF_WALLBOX_TYPE: WALLBOX_TYPE_AMBIBOX,
        CONF_AMBIBOX_HOST: "http://192.168.1.70/",
        CONF_AMBIBOX_CONNECTOR: 2,
    })
    treiber = controller._treiber
    assert treiber is not None
    assert treiber.host == "192.168.1.70"
    assert treiber.input_base == 4200
    assert treiber.holding_base == 3100


# ---------------------------------------------------------------------------
# Controller-Takt
# ---------------------------------------------------------------------------


def _treiber(regs=None):
    t = MagicMock()
    t.async_read_block = AsyncMock(return_value=regs)
    t.async_read_holding = AsyncMock(return_value=None)
    t.async_read_ess = AsyncMock(return_value=None)
    t.async_read_ess_holding = AsyncMock(return_value=None)
    t.async_close = AsyncMock()
    t.read_failures = 0 if regs is not None else 1
    t.last_error = None
    return t


async def test_lesen_fuellt_den_zustand_und_meldet():
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    gemeldet = []
    controller.add_listener(lambda: gemeldet.append(1))

    await controller.async_lesen()

    assert controller.verfuegbar is True
    assert controller.zustand.soc_pct == pytest.approx(62.5)
    assert gemeldet == [1]


async def test_abriss_setzt_verfuegbarkeit_zurueck():
    """Fährt das Auto weg oder fällt die Box aus, darf der letzte Ladestand
    nicht als aktueller Wert stehen bleiben."""
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    await controller.async_lesen()
    assert controller.verfuegbar is True

    treiber.async_read_block = AsyncMock(return_value=None)
    treiber.read_failures = 1
    gemeldet = []
    controller.add_listener(lambda: gemeldet.append(1))
    await controller.async_lesen()

    assert controller.verfuegbar is False
    assert gemeldet == [1]


async def test_ohne_treiber_passiert_nichts():
    controller = AmbiboxController(MagicMock(), {}, None)
    await controller.async_lesen()  # darf nicht werfen
    assert controller.verfuegbar is False


async def test_fehler_eines_zuhoerers_kippt_den_takt_nicht():
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    controller.add_listener(MagicMock(side_effect=RuntimeError("kaputt")))
    zweiter = []
    controller.add_listener(lambda: zweiter.append(1))

    await controller.async_lesen()

    assert zweiter == [1]
    assert controller.zustand.verbunden is True


def test_status_enthaelt_anbindung_und_fahrzeug():
    config = {
        CONF_WALLBOX_TYPE: WALLBOX_TYPE_AMBIBOX,
        CONF_AMBIBOX_HOST: "192.168.1.70",
        CONF_AMBIBOX_CONNECTOR: 2,
    }
    controller = AmbiboxController(MagicMock(), config, _treiber(_standardblock()))
    status = controller.status()
    assert status["enabled"] is True
    assert "host" not in status and "port" not in status  # nur für Admins (get_config)
    assert status["connector"] == 2
    assert "soc_pct" in status and "richtung" in status


async def test_shutdown_schliesst_die_verbindung():
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    await controller.async_shutdown()
    treiber.async_close.assert_awaited_once()


# ---------------------------------------------------------------------------
# Sensoren
# ---------------------------------------------------------------------------


def _sensor_controller(regs=None, verfuegbar=True):
    controller = AmbiboxController(MagicMock(), {}, _treiber(regs))
    if regs is not None:
        controller._zustand = controller._deuten(regs)
        controller._gelesen = verfuegbar
    return controller


def _entry():
    entry = MagicMock()
    entry.entry_id = "test-entry"
    return entry


def test_ladeleistung_traegt_das_vorzeichen_der_hausbatterie():
    """Laden positiv, Rückspeisen negativ — dieselbe Leserichtung wie bei der
    Hausbatterie, obwohl die Ambibox nur einen Betrag liefert."""
    from custom_components.eeg_energy_optimizer.sensor import AutoLeistungSensor

    laden = AutoLeistungSensor(
        MagicMock(), _entry(),
        _sensor_controller(_standardblock({mb.OFF_BATTERY_STATE: ("I", 2)})),
    )
    assert laden.native_value == pytest.approx(7.3)

    entladen = AutoLeistungSensor(
        MagicMock(), _entry(),
        _sensor_controller(_standardblock({mb.OFF_BATTERY_STATE: ("I", 3)})),
    )
    assert entladen.native_value == pytest.approx(-7.3)


def test_status_sensor_meldet_unerreichbare_wallbox():
    """Der Statussensor bleibt verfügbar — „nicht erreichbar" ist selbst eine
    Aussage, die die Karte zeigen können muss."""
    from custom_components.eeg_energy_optimizer.sensor import AutoStatusSensor

    sensor = AutoStatusSensor(MagicMock(), _entry(), _sensor_controller(None))
    assert sensor.available is True
    assert sensor.native_value == "Ambibox nicht erreichbar"


def test_ladestand_ohne_fahrzeug_ist_nicht_verfuegbar():
    """Ohne angestecktes Auto meldet die Box den Wert des letzten Fahrzeugs —
    das ist ab dem Abstecken eine Behauptung, kein Messwert."""
    from custom_components.eeg_energy_optimizer.sensor import AutoLadestandSensor

    ohne = AutoLadestandSensor(
        MagicMock(), _entry(),
        _sensor_controller(_block({mb.OFF_EV_CONNECTED: ("I", 0), mb.OFF_SOC: ("f", 62.5)})),
    )
    assert ohne.available is False

    mit = AutoLadestandSensor(MagicMock(), _entry(), _sensor_controller(_standardblock()))
    assert mit.available is True
    assert mit.native_value == pytest.approx(62.5)


# ---------------------------------------------------------------------------
# Manueller Lade-/Entladetest
# ---------------------------------------------------------------------------


def _steuer_treiber(regs=None):
    t = _treiber(regs)
    t.async_write_target_power = AsyncMock(return_value=True)
    t.async_wake_up = AsyncMock(return_value=True)
    t.async_stop_charge = AsyncMock(return_value=True)
    t.async_write_ess_target_power = AsyncMock(return_value=True)
    t.async_ess_wake_up = AsyncMock(return_value=True)
    t.writes = 0
    return t


async def _bereiter_controller(regs=None, config=None):
    """Controller mit gelesenem Zustand — Voraussetzung jedes Handtests.

    Geschrieben wird nur noch am ESS-Block (seit 2.1.103 gibt es den Weg
    direkt an die Ladestation nicht mehr); der gelesene ESS-Block ist
    Voraussetzung für den Start.
    """
    treiber = _steuer_treiber(regs if regs is not None else _standardblock())
    treiber.async_read_ess = AsyncMock(return_value=_ess_block())
    # Die Handtests vor dem Schalter „Entladen erlauben“ (18.12.2026) setzen
    # ihn voraus; wer ihn prüft, gibt ``ambibox_entladen`` selbst mit.
    controller = AmbiboxController(
        MagicMock(), {"ambibox_entladen": True, **dict(config or {})}, treiber
    )
    await controller.async_lesen()
    return controller


@pytest.mark.parametrize("vorzeichen,richtung,erwartet", [
    ("negative", "laden", -3000),
    ("negative", "entladen", 3000),
    ("positive", "laden", 3000),
    ("positive", "entladen", -3000),
])
async def test_vorzeichen_folgt_der_einstellung(vorzeichen, richtung, erwartet):
    """Welche Richtung die Wallbox als Laden versteht, ist nicht dokumentiert
    — deshalb umstellbar, ohne den Treiber anzufassen."""
    from custom_components.eeg_energy_optimizer.const import CONF_AMBIBOX_CHARGE_SIGN

    controller = await _bereiter_controller(config={CONF_AMBIBOX_CHARGE_SIGN: vorzeichen})
    assert controller._sollwert_watt(richtung, 3.0) == erwartet


async def test_start_schreibt_sollwert_und_merkt_sich_den_lauf():
    controller = await _bereiter_controller()
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)

    assert ok is True
    assert "3.0 kW" in meldung or "3,0" in meldung
    controller._treiber.async_write_ess_target_power.assert_awaited_with(-3000)
    assert controller.manuell_aktiv is True
    assert 0 < controller.manuell_restsekunden <= 15 * 60


async def test_start_weckt_die_wallbox_vor_dem_sollwert():
    """Schläft die Box, ginge der erste Sollwert ins Leere."""
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 5)
    controller._treiber.async_ess_wake_up.assert_awaited_once()


async def test_ohne_fahrzeug_wird_nicht_geschrieben():
    controller = await _bereiter_controller(
        _block({mb.OFF_EV_CONNECTED: ("I", 0)})
    )
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)
    assert ok is False
    assert "Kein Fahrzeug" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_nicht_steuerbares_fahrzeug_wird_abgelehnt():
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_CONTROL_MODE: ("I", 0)})
    )
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)
    assert ok is False
    assert "nicht steuerbar" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


@pytest.mark.parametrize("protokoll", [2, 3, 5])  # DIN 70121, ISO 15118-2, -20
async def test_entladen_ohne_schalter_gesperrt(protokoll):
    """Ohne „Entladen erlauben“ wird nie entladen — auch nicht über
    ISO 15118-20. Laden bleibt erlaubt."""
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_CHARGE_PROTOCOL: ("I", protokoll)}),
        config={"ambibox_entladen": False},
    )
    assert controller.entladen_erlaubt is False
    ok, meldung = await controller.async_manuell_start("entladen", 3.0, 15)
    assert ok is False
    assert "Entladen erlauben" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()
    ok2, _ = await controller.async_manuell_start("laden", 3.0, 15)
    assert ok2 is True


async def test_entladen_fehlender_schalter_heisst_aus():
    """Ein Bestand ohne den Schlüssel entlädt nicht."""
    controller = AmbiboxController(MagicMock(), {}, _steuer_treiber(_standardblock()))
    assert controller.entladen_erlaubt is False


async def test_entladen_ueber_din_70121_mit_schalter():
    """Die Ambibox kann mit „Force Discharge“ auch Autos entladen, die kein
    Rückspeise-Protokoll aushandeln (Hersteller, 18.12.2026). Mit dem
    Schalter wird es versucht — das Protokoll vermerkt, dass das Fahrzeug
    keine Freigabe meldet."""
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_CHARGE_PROTOCOL: ("I", 2)})  # DIN 70121
    )
    eintraege = []
    controller.set_beobachter(protokoll=lambda z, g: eintraege.append((z, g)))
    assert controller.zustand.bidirektional_faehig is False
    ok, _ = await controller.async_manuell_start("entladen", 3.0, 15)
    assert ok is True
    controller._treiber.async_write_ess_target_power.assert_awaited_with(3000)
    start = [g for z, g in eintraege if "gestartet" in z]
    assert start and "ohne Rückspeise-Protokoll (DIN 70121)" in start[-1]


async def test_schalter_aus_beendet_laufenden_entladetest():
    """Wird „Entladen erlauben“ ausgeschaltet, während ein Entlade-Test
    läuft, endet er — er läuft nicht bis zum Zeitende weiter."""
    controller = await _bereiter_controller()
    controller._hass.async_create_task = lambda coro: asyncio.ensure_future(coro)
    ok, _ = await controller.async_manuell_start("entladen", 3.0, 15)
    assert ok is True
    controller.update_config({"ambibox_entladen": False})
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert controller.manuell_aktiv is False


async def test_entladen_ueber_iso_15118_2_mit_gemeldeter_entladeleistung():
    """Ansfelden 05.11.2026: ein rückspeisefähiges Auto handelte ISO 15118-2
    aus und meldete 10 kW Entladeleistung — das genügt für den Handtest."""
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_CHARGE_PROTOCOL: ("I", 3)})  # ISO 15118-2
    )
    assert controller.zustand.bidirektional_faehig is True
    ok, _ = await controller.async_manuell_start("entladen", 2.0, 2)
    assert ok is True
    controller._treiber.async_write_ess_target_power.assert_awaited_with(2000)


async def test_entladen_ueber_vw_vas():
    """VAS ist VWs Rückspeise-Erweiterung zu ISO 15118-2 — erlaubt, auch wenn
    die Entladeleistung (noch) als 0 gemeldet wird."""
    controller = await _bereiter_controller(_standardblock({
        mb.OFF_CHARGE_PROTOCOL: ("I", 4),  # ISO 15118-2 VAS
        mb.OFF_MAX_DISCHARGE_POWER: ("I", 0),
    }))
    assert controller.zustand.bidirektional_faehig is True


async def test_entladen_ohne_gemeldete_entladeleistung_mit_schalter_erlaubt():
    """Mit dem Schalter zählt die Meldung des Fahrzeugs nicht mehr — die Box
    begrenzt über ihren ESS-Block."""
    controller = await _bereiter_controller(_standardblock({
        mb.OFF_CHARGE_PROTOCOL: ("I", 3),  # ISO 15118-2
        mb.OFF_MAX_DISCHARGE_POWER: ("I", 0),
    }))
    assert controller.zustand.bidirektional_faehig is False
    ok, _ = await controller.async_manuell_start("entladen", 2.0, 2)
    assert ok is True


async def test_laufzeit_wird_gedeckelt():
    """Ein Testknopf darf nichts hinterlassen, das stundenlang weiterläuft."""
    from custom_components.eeg_energy_optimizer.const import AMBIBOX_MANUAL_MAX_MINUTES

    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 9999)
    assert controller.manuell_restsekunden <= AMBIBOX_MANUAL_MAX_MINUTES * 60


async def test_keepalive_schreibt_nach():
    """Ohne Nachschreiben gibt die Box nach ~60 s auf (Ansfelden)."""
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    controller._treiber.async_write_ess_target_power.reset_mock()

    await controller.async_keepalive()

    controller._treiber.async_write_ess_target_power.assert_awaited_once_with(-3000)


@pytest.mark.parametrize("watt, richtung, text", [
    (4970, "entladen", "Entlädt"),
    (-4950, "laden", "Lädt"),
    (-170, "aus", "Lädt"),
])
def test_richtung_aus_power_ac_ohne_batteriezustand(watt, richtung, text):
    """Ansfelden: Battery State bleibt 0, Power AC trägt die Richtung."""
    z = _deute(_standardblock({
        mb.OFF_BATTERY_STATE: ("I", 0),
        mb.OFF_POWER_AC: ("i", watt),
    }))
    assert z.richtung == richtung
    assert z.session_text == text
    if richtung == "aus":
        assert z.leistung_kw == 0.0
    else:
        assert z.leistung_kw == pytest.approx(abs(watt) / 1000)


async def test_keepalive_ohne_laufenden_test_schreibt_nicht():
    controller = await _bereiter_controller()
    await controller.async_keepalive()
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_keepalive_beendet_nach_ablauf():
    import time as _time

    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    controller._manuell_bis = _time.monotonic() - 1  # Zeit künstlich abgelaufen

    await controller.async_keepalive()

    assert controller.manuell_aktiv is False
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)


async def test_keepalive_beendet_wenn_das_auto_weg_ist():
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    controller._treiber.async_read_block = AsyncMock(
        return_value=_block({mb.OFF_EV_CONNECTED: ("I", 0)})
    )
    await controller.async_lesen()

    await controller.async_keepalive()

    assert controller.manuell_aktiv is False


async def test_shutdown_beendet_einen_laufenden_test():
    """Ein Handtest darf die Integration nicht überleben."""
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)

    await controller.async_shutdown()

    assert controller.manuell_aktiv is False
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)
    controller._treiber.async_close.assert_awaited_once()


async def test_gescheitertes_schreiben_startet_keinen_lauf():
    controller = await _bereiter_controller()
    controller._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    controller._treiber.last_error = "write: Zeitüberschreitung"

    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)

    assert ok is False
    assert "Zeitüberschreitung" in meldung
    assert controller.manuell_aktiv is False


async def test_status_zeigt_den_laufenden_test():
    controller = await _bereiter_controller()
    await controller.async_manuell_start("entladen", 2.5, 10)
    st = controller.status()
    assert st["manuell_aktiv"] is True
    assert st["manuell_richtung"] == "entladen"
    assert st["manuell_kw"] == 2.5
    assert st["manuell_sollwert_w"] == 2500  # negative Konvention: entladen positiv
    assert st["vorzeichen"] == "negative"


# ---------------------------------------------------------------------------
# Handtest: Obergrenze und Gegenrichtung (M5)
# ---------------------------------------------------------------------------


async def test_leistung_ueber_dem_gemeldeten_stellbereich_wird_abgelehnt():
    """Der WebSocket-Befehl nimmt jede Zahl — begrenzt wird hier, auf das,
    was die Box je Richtung meldet (Standardblock: 11 kW laden, 10 kW
    entladen)."""
    controller = await _bereiter_controller()
    ok, meldung = await controller.async_manuell_start("entladen", 10.5, 15)
    assert ok is False
    assert "10.0 kW" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()
    ok2, _ = await controller.async_manuell_start("laden", 10.5, 15)
    assert ok2 is True


async def test_ohne_gemeldeten_stellbereich_gilt_die_nennleistung():
    from custom_components.eeg_energy_optimizer.ambibox.controller import (
        AMBIBOX_MANUAL_FALLBACK_MAX_KW,
    )

    controller = await _bereiter_controller(
        _standardblock({mb.OFF_MAX_CHARGE_POWER: ("I", 0)})
    )
    ok, meldung = await controller.async_manuell_start(
        "laden", AMBIBOX_MANUAL_FALLBACK_MAX_KW + 1, 15
    )
    assert ok is False
    assert "keinen Stellbereich" in meldung


@pytest.mark.parametrize("kw", [float("nan"), float("inf"), "viel"])
async def test_nicht_endliche_leistung_wird_abgelehnt(kw):
    controller = await _bereiter_controller()
    ok, _ = await controller.async_manuell_start("laden", kw, 15)
    assert ok is False
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_gegenrichtung_bricht_nach_der_anlaufzeit_ab(monkeypatch):
    """Laden befohlen, die Box meldet DISCHARGE: das Vorzeichen ist falsch
    verstanden — abbrechen statt den Test zu Ende laufen zu lassen."""
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_BATTERY_STATE: ("I", 3)})  # DISCHARGE
    )
    await controller.async_manuell_start("laden", 3.0, 15)

    # In der Anlaufzeit noch kein Urteil.
    jetzt[0] += mod.AMBIBOX_RICHTUNG_ANLAUF_S - 1
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True

    jetzt[0] += 2
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)
    assert "Gegenrichtung" in controller.status()["manuell_fehler"]


async def test_ruhezustand_ist_keine_gegenrichtung(monkeypatch):
    """Führt die Box die Vorgabe nicht aus, ist das eine Beobachtung, die der
    Test liefern soll — kein Abbruchgrund."""
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_BATTERY_STATE: ("I", 1)})  # IDLE
    )
    await controller.async_manuell_start("laden", 3.0, 15)
    jetzt[0] += mod.AMBIBOX_RICHTUNG_ANLAUF_S + 5
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True


async def test_rohregister_zeigt_jeden_wert_dreifach_gedeutet():
    """Beta-Diagnose: Adresse → [u32, i32, f32], Nullwerte weggelassen,
    Holding-Register zurückgelesen."""
    treiber = _treiber(_standardblock())
    holding = [0] * mb.HOLDING_LENGTH
    holding[0], holding[1] = 0xEC78, 0xFFFF  # −5000 W, niedriges Wort zuerst
    treiber.async_read_holding = AsyncMock(return_value=holding)
    controller = AmbiboxController(MagicMock(), {}, treiber)
    assert controller.rohregister() is None

    await controller.async_lesen()

    roh = controller.rohregister()
    basis = mb.input_base(1)
    assert roh["eingang"][str(basis + mb.OFF_POWER_AC)][1] == 7300
    assert roh["eingang"][str(basis + mb.OFF_SOC)][2] == 62.5
    assert str(basis + mb.OFF_NUMBER_PHASES) not in roh["eingang"]
    u32, i32, _ = roh["holding"][str(mb.holding_base(1))]
    assert (u32, i32) == (0xFFFFEC78, -5000)


# ---------------------------------------------------------------------------
# Die Box gibt auf: Fehler / nicht steuerbar (Sommer, 11.12.2026)
# ---------------------------------------------------------------------------

# Was die Box im Fall Sommer meldete: Sitzung 9 „Fehler“, Control Mode 0,
# kein Fehlerbit, keine Leistung.
_FEHLER_BLOCK = {
    mb.OFF_SESSION_STATE: ("I", 9),
    mb.OFF_CONTROL_MODE: ("I", 0),
    mb.OFF_BATTERY_STATE: ("I", 1),
    mb.OFF_POWER_AC: ("i", 0),
}


async def _entladetest_laeuft(monkeypatch, jetzt):
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(
        _standardblock({mb.OFF_BATTERY_STATE: ("I", 3), mb.OFF_POWER_AC: ("i", 9500)})
    )
    eintraege, stoerungen = [], []
    controller.set_beobachter(
        protokoll=lambda z, g: eintraege.append((z, g)),
        stoerung=lambda **kw: stoerungen.append(kw),
    )
    ok, _ = await controller.async_manuell_start("entladen", 10.0, 60)
    assert ok
    return controller, eintraege, stoerungen


async def _box_meldet(controller, over):
    controller._treiber.async_read_block = AsyncMock(return_value=_standardblock(over))
    await controller.async_lesen()


async def test_fehler_waehrend_des_tests_beendet_ihn(monkeypatch):
    """Der Ausgangsfall: 53 s nach dem Start „Fehler“ — vorher lief die Box.
    Der Test muss sofort enden, nicht nach einer Stunde Zeitablauf."""
    jetzt = [1000.0]
    controller, eintraege, stoerungen = await _entladetest_laeuft(monkeypatch, jetzt)

    jetzt[0] += 10
    await controller.async_keepalive()  # Box läuft noch — gesehen
    assert controller.manuell_aktiv is True

    jetzt[0] += 43
    await _box_meldet(controller, _FEHLER_BLOCK)
    controller._treiber.async_write_ess_target_power.reset_mock()
    await controller.async_keepalive()

    assert controller.manuell_aktiv is False
    # Kein Sollwert mehr an die Box, nur noch die Freigabe.
    controller._treiber.async_write_ess_target_power.assert_awaited_once_with(0)
    assert "Fehler" in controller.status()["manuell_fehler"]
    assert "nicht steuerbar" in controller.status()["manuell_fehler"]
    assert [s["category"] for s in stoerungen] == ["ambibox_test"]
    ctx = stoerungen[0]["context"]
    assert ctx["grund"] == "box_fehler"
    assert ctx["session_state"] == 9 and ctx["control_mode"] == 0
    assert ctx["richtung"] == "entladen" and ctx["laufzeit_s"] == 53
    assert stoerungen[0]["message_hash"] == "box_fehler"
    assert ("Wallbox: Handtest beendet", controller.status()["manuell_fehler"]) in eintraege


async def test_fehler_von_vorher_zaehlt_erst_nach_der_anlaufzeit(monkeypatch):
    """Ein Lesewert direkt nach dem Start kann der Zustand von vorher sein —
    ob ein Sollwert die Box aus „Fehler“ holt, soll der Test zeigen dürfen."""
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(_standardblock({mb.OFF_SESSION_STATE: ("I", 9)}))
    stoerungen = []
    controller.set_beobachter(stoerung=lambda **kw: stoerungen.append(kw))
    await controller.async_manuell_start("laden", 3.0, 15)

    jetzt[0] += mod.AMBIBOX_RICHTUNG_ANLAUF_S - 1
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True

    jetzt[0] += 2
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False
    assert stoerungen[0]["context"]["grund"] == "box_fehler"


async def test_box_erholt_sich_in_der_anlaufzeit(monkeypatch):
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(_standardblock({mb.OFF_SESSION_STATE: ("I", 9)}))
    await controller.async_manuell_start("laden", 3.0, 15)
    jetzt[0] += 20
    await _box_meldet(controller, {})
    jetzt[0] += mod.AMBIBOX_RICHTUNG_ANLAUF_S
    await controller.async_keepalive()
    assert controller.manuell_aktiv is True


async def test_nicht_steuerbar_waehrend_des_tests_beendet_ihn(monkeypatch):
    jetzt = [1000.0]
    controller, _, stoerungen = await _entladetest_laeuft(monkeypatch, jetzt)
    await controller.async_keepalive()
    jetzt[0] += 15
    await _box_meldet(controller, {
        mb.OFF_CONTROL_MODE: ("I", 0),
        mb.OFF_BATTERY_STATE: ("I", 3),
    })
    await controller.async_keepalive()

    assert controller.manuell_aktiv is False
    assert "nicht steuerbar" in controller.status()["manuell_fehler"]
    assert stoerungen[0]["context"]["grund"] == "nicht_steuerbar"


async def test_gegenrichtung_meldet_an_die_telemetrie(monkeypatch):
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller(_standardblock({mb.OFF_BATTERY_STATE: ("I", 3)}))
    stoerungen = []
    controller.set_beobachter(stoerung=lambda **kw: stoerungen.append(kw))
    await controller.async_manuell_start("laden", 3.0, 15)
    jetzt[0] += mod.AMBIBOX_RICHTUNG_ANLAUF_S + 1
    await controller.async_keepalive()
    assert stoerungen[0]["message_hash"] == "gegenrichtung"


async def test_zeitablauf_ist_keine_stoerung(monkeypatch):
    jetzt = [1000.0]
    controller, eintraege, stoerungen = await _entladetest_laeuft(monkeypatch, jetzt)
    jetzt[0] += 3601
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False
    assert stoerungen == []
    assert eintraege[-1] == ("Wallbox: Handtest beendet", "Zeit abgelaufen")


async def test_ohne_beobachter_bricht_der_test_trotzdem_ab(monkeypatch):
    """Telemetrie aus oder Protokoll nicht verdrahtet: der Abbruch selbst
    darf daran nicht hängen."""
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    await controller.async_keepalive()
    await _box_meldet(controller, _FEHLER_BLOCK)
    await controller.async_keepalive()
    assert controller.manuell_aktiv is False


# ---------------------------------------------------------------------------
# Statuswechsel ins Aktivitätsprotokoll
# ---------------------------------------------------------------------------


async def test_statuswechsel_landen_im_protokoll():
    """Jeder Wechsel genau einmal — gleichbleibender Zustand schreibt nichts,
    auch wenn Leistung und Ladestand sich ändern."""
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    eintraege = []
    controller.set_beobachter(protokoll=lambda z, g: eintraege.append((z, g)))

    await controller.async_lesen()
    assert len(eintraege) == 1
    assert eintraege[0][0] == "Wallbox: Lädt"
    assert "(Start)" in eintraege[0][1]
    assert "7,3 kW" in eintraege[0][1] and "Auto 62 %" in eintraege[0][1]

    treiber.async_read_block = AsyncMock(return_value=_standardblock({
        mb.OFF_POWER_AC: ("i", 6100), mb.OFF_SOC: ("f", 63.0),
    }))
    await controller.async_lesen()
    assert len(eintraege) == 1

    treiber.async_read_block = AsyncMock(return_value=_standardblock(_FEHLER_BLOCK))
    await controller.async_lesen()
    assert eintraege[-1][0] == "Wallbox: Fehler"
    assert "Nicht steuerbar" in eintraege[-1][1]

    treiber.async_read_block = AsyncMock(return_value=None)
    treiber.read_failures = 1
    treiber.last_error = "Timeout"
    await controller.async_lesen()
    assert eintraege[-1] == ("Wallbox: nicht erreichbar", "Timeout")
    assert len(eintraege) == 3


async def test_fehler_der_box_steht_mit_rohregistern_im_log(caplog):
    """Genau die Rohwerte im Moment des Fehlers fehlten bei der Auswertung."""
    import logging

    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    await controller.async_lesen()
    treiber.async_read_block = AsyncMock(return_value=_standardblock(_FEHLER_BLOCK))
    with caplog.at_level(logging.INFO):
        await controller.async_lesen()
    warnungen = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnungen) == 1
    text = warnungen[0].getMessage()
    assert "session_state=9" in text and "control_mode=0" in text
    assert "Rohregister" in text and "eingang" in text


async def test_handtest_start_steht_im_protokoll():
    controller = await _bereiter_controller()
    eintraege = []
    controller.set_beobachter(protokoll=lambda z, g: eintraege.append((z, g)))
    await controller.async_manuell_start("laden", 3.0, 15)
    assert eintraege[-1][0] == "Wallbox: Handtest Laden gestartet"
    assert "3,0 kW für 15 min" in eintraege[-1][1]
    assert "Sollwert -3000 W" in eintraege[-1][1]


async def test_kaputtes_protokoll_kippt_den_lesetakt_nicht():
    treiber = _treiber(_standardblock())
    controller = AmbiboxController(MagicMock(), {}, treiber)
    controller.set_beobachter(protokoll=MagicMock(side_effect=RuntimeError("kaputt")))
    await controller.async_lesen()
    assert controller.verfuegbar is True


# ---------------------------------------------------------------------------
# Steuerweg ESS (seit 2.1.101): Holding 4000 statt 3000
# ---------------------------------------------------------------------------


def _ess_block(state=0, leistung_w=0):
    regs = [0] * mb.ESS_INPUT_LENGTH

    def setzen(offset, fmt, wert):
        hoch, niedrig = struct.unpack(">HH", struct.pack(">" + fmt, wert))
        regs[offset], regs[offset + 1] = niedrig, hoch

    setzen(mb.ESS_OFF_STATE, "I", state)
    setzen(mb.ESS_OFF_POWER_AC, "i", leistung_w)
    return regs


async def _ess_controller(ess=None, config=None):
    treiber = _steuer_treiber(_standardblock())
    treiber.async_read_ess = AsyncMock(
        return_value=_ess_block() if ess is None else ess
    )
    controller = AmbiboxController(
        MagicMock(), {"ambibox_entladen": True, **dict(config or {})}, treiber
    )
    await controller.async_lesen()
    return controller


def test_ess_adressen():
    assert mb.ess_input_base(1) == 6000
    assert mb.ess_input_base(2) == 6100
    assert mb.ess_holding_base(1) == 4000
    assert mb.ess_holding_base(10) == 4900


async def test_start_schreibt_am_ess_block():
    """Sommer, 12.12.2026: Über den EV-Charger-Block blieb die Box auf
    „Inactive“, Solar Manager (ESS-Block) zeigt „Externe Steuerung“."""
    controller = await _ess_controller()
    ok, _ = await controller.async_manuell_start("laden", 3.0, 15)

    assert ok is True
    controller._treiber.async_write_ess_target_power.assert_awaited_with(-3000)
    controller._treiber.async_ess_wake_up.assert_awaited_once()
    controller._treiber.async_write_target_power.assert_not_awaited()


async def test_ess_keepalive_und_stopp_bleiben_am_ess_block():
    controller = await _ess_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    await controller.async_keepalive()
    await controller.async_manuell_stopp()

    assert controller._treiber.async_write_ess_target_power.await_args_list[-1].args == (0,)
    controller._treiber.async_write_target_power.assert_not_awaited()
    # Kein Stop Charge an der Ladestation vorbei an sidOS
    controller._treiber.async_stop_charge.assert_not_awaited()


async def test_ohne_ess_block_kein_start():
    controller = await _bereiter_controller()
    controller._roh_ess = None
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)

    assert ok is False
    assert "ESS-Block" in meldung
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_ess_zustand_in_status_protokoll_und_signatur():
    eintraege = []
    controller = await _ess_controller(_ess_block(state=7))
    controller.set_beobachter(protokoll=lambda z, g: eintraege.append((z, g)))
    assert controller.status()["ess_state_text"] == "Sofort laden"

    controller._treiber.async_read_ess = AsyncMock(return_value=_ess_block(state=0))
    await controller.async_lesen()

    assert eintraege, "Wechsel des ESS State gehört ins Protokoll"
    assert "sidOS: steuerbar" in eintraege[-1][1]
    roh = controller.rohregister()
    assert roh["ess_eingang"] is None or str(mb.ess_input_base(1) + mb.ESS_OFF_STATE) not in roh["ess_eingang"]


async def test_abbruch_meldet_den_ess_zustand():
    stoerung = MagicMock()
    regs_fehler = _standardblock({mb.OFF_SESSION_STATE: ("I", 9)})
    controller = await _ess_controller()
    controller.set_beobachter(stoerung=stoerung)
    await controller.async_manuell_start("laden", 3.0, 15)
    controller._manuell_box_ok = True
    controller._treiber.async_read_block = AsyncMock(return_value=regs_fehler)
    await controller.async_lesen()
    await controller.async_keepalive()

    kontext = stoerung.call_args.kwargs["context"]
    assert kontext["ess_state"] == 0


async def test_treiber_schreibt_ess_an_4000():
    treiber = mb.AmbiboxModbus("1.2.3.4")
    client = MagicMock()
    client.connected = True
    ergebnis = MagicMock()
    ergebnis.isError.return_value = False
    client.write_registers = AsyncMock(return_value=ergebnis)
    treiber._client = client

    assert await treiber.async_write_ess_target_power(-3000)
    kw = client.write_registers.await_args.kwargs
    assert kw["address"] == 4000
    assert kw["values"] == [0xF448, 0xFFFF]  # −3000, niedriges Wort zuerst
    assert await treiber.async_ess_wake_up()
    assert client.write_registers.await_args.kwargs["address"] == 4002


# ---------------------------------------------------------------------------
# Nachlauf nach dem Stopp am ESS-Block (Ansfelden, 12.12.2026: nach dem Stopp
# noch eine Minute 9,8 kW, bis sidOS wieder „steuerbar“ meldete)
# ---------------------------------------------------------------------------


def _nachlauf_box(controller, *, kw, richtung="laden", ess_state=3):
    """Eine frische Messung der Box: Zustand setzen und als neuen
    Lesevorgang zählen (der Nachlauf wertet nur neue Messungen)."""
    z = controller._zustand
    z.leistung_kw = kw
    z.richtung = richtung if kw else "aus"
    z.ess_state = ess_state
    controller._gelesen = True
    controller._lese_nr += 1
    controller._gelesen_um = time.monotonic()


async def _gestoppt_im_nachlauf(stoerung=None, eintraege=None):
    controller = await _ess_controller()
    controller.set_beobachter(
        protokoll=(lambda t, g: eintraege.append((t, g))) if eintraege is not None else None,
        stoerung=stoerung,
    )
    await controller.async_manuell_start("laden", 8.0, 15)
    await controller.async_manuell_stopp()
    controller._treiber.async_write_ess_target_power.reset_mock()
    return controller


async def test_nachlauf_schreibt_weiter_null_bis_sidos_freigibt():
    controller = await _gestoppt_im_nachlauf()
    _nachlauf_box(controller, kw=0.0, ess_state=3)
    await controller.async_keepalive()
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)

    # Frist vorbei, nichts fließt, sidOS steuerbar → Nachlauf zu Ende
    controller._nachlauf_seit -= 30
    _nachlauf_box(controller, kw=0.0, ess_state=0)  # gelesen nach der Frist
    controller._treiber.async_write_ess_target_power.reset_mock()
    await controller.async_keepalive()
    controller._treiber.async_write_ess_target_power.assert_not_awaited()
    assert controller._nachlauf_bis is None
    controller._treiber.async_stop_charge.assert_not_awaited()


async def test_nachlauf_stoppt_hart_wenn_die_box_weiterlaedt():
    stoerung = MagicMock()
    eintraege = []
    controller = await _gestoppt_im_nachlauf(stoerung, eintraege)
    _nachlauf_box(controller, kw=9.8)

    # In der Frist: das Herunterfahren nach dem Stopp zählt nicht
    await controller.async_keepalive()
    await controller.async_keepalive()
    controller._treiber.async_stop_charge.assert_not_awaited()

    controller._nachlauf_seit -= 30
    _nachlauf_box(controller, kw=9.8)  # erste Messung nach der Frist
    await controller.async_keepalive()
    controller._treiber.async_stop_charge.assert_not_awaited()  # erst eine Messung
    await controller.async_keepalive()  # derselbe Lesevorgang zählt nicht doppelt
    controller._treiber.async_stop_charge.assert_not_awaited()
    _nachlauf_box(controller, kw=9.8)  # zweite Messung
    await controller.async_keepalive()
    controller._treiber.async_stop_charge.assert_awaited_once()
    controller._treiber.async_write_target_power.assert_awaited_with(0)
    assert stoerung.call_args.kwargs["message_hash"] == "nachlauf"
    assert any("weitergelaufen" in t for t, _ in eintraege)

    # Nur einmal hart stoppen, 0 W am ESS-Block aber weiter
    await controller.async_keepalive()
    controller._treiber.async_stop_charge.assert_awaited_once()
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)


async def test_nachlauf_endet_spaetestens_nach_der_hoechstdauer():
    controller = await _gestoppt_im_nachlauf()
    _nachlauf_box(controller, kw=0.0, ess_state=3)
    controller._nachlauf_bis = time.monotonic() - 1
    await controller.async_keepalive()
    assert controller._nachlauf_bis is None
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_neuer_test_loest_den_nachlauf_ab():
    controller = await _gestoppt_im_nachlauf()
    await controller.async_manuell_start("entladen", 3.0, 15)
    assert controller._nachlauf_bis is None
    await controller.async_keepalive()
    assert controller._treiber.async_write_ess_target_power.await_args_list[-1].args == (3000,)


async def test_ohne_laufenden_test_kein_nachlauf():
    controller = await _ess_controller()
    await controller.async_manuell_stopp()
    assert controller._nachlauf_bis is None


async def test_beenden_im_nachlauf_stoppt_hart_nur_wenn_die_box_weiterlief():
    """Randhinweis Review 1: Mit bestätigten 0 W kein Stop Charge beim
    Entladen (sonst bei jedem Speichern der Einstellungen); hat der Nachlauf
    aber schon gemessen, dass die Box weiterläuft, bleibt der harte Stopp."""
    controller = await _gestoppt_im_nachlauf()
    await controller.async_shutdown()
    controller._treiber.async_stop_charge.assert_not_awaited()
    controller._treiber.async_write_ess_target_power.assert_awaited_with(0)

    controller = await _gestoppt_im_nachlauf()
    controller._nachlauf_treffer = 1
    await controller.async_shutdown()
    controller._treiber.async_stop_charge.assert_awaited_once()


async def test_beenden_ohne_bestaetigte_null_stoppt_hart():
    controller = await _gestoppt_im_nachlauf()
    controller._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    await controller.async_shutdown()
    controller._treiber.async_stop_charge.assert_awaited_once()


# ---------------------------------------------------------------------------
# Review 12/2026: Vorzeichen eingefroren, Start nach dem Entladen, Monotonuhr
# ---------------------------------------------------------------------------


async def test_vorzeichen_umstellen_dreht_laufenden_test_nicht_um():
    """``ambibox_charge_sign`` ist Hot-Reload. Ein Umstellen mitten im Test
    darf den nächsten Keepalive nicht von Laden auf Entladen drehen — der
    Sollwert gilt so, wie er beim Start geschrieben wurde."""
    from custom_components.eeg_energy_optimizer.const import CONF_AMBIBOX_CHARGE_SIGN

    controller = await _bereiter_controller(config={CONF_AMBIBOX_CHARGE_SIGN: "negative"})
    ok, _ = await controller.async_manuell_start("laden", 3.0, 15)
    assert ok is True
    controller._treiber.async_write_ess_target_power.assert_awaited_with(-3000)

    controller.update_config({CONF_AMBIBOX_CHARGE_SIGN: "positive"})
    await controller.async_keepalive()
    controller._treiber.async_write_ess_target_power.assert_awaited_with(-3000)


async def test_start_der_das_entladen_ueberholt_nimmt_den_sollwert_zurueck():
    """Läuft ``async_shutdown`` während der Start noch auf den Weckruf
    wartet, sieht es keinen Test — der Start muss seinen Sollwert dann selbst
    zurücknehmen, sonst steht er ohne Keepalive und ohne Zeitlimit."""
    controller = await _bereiter_controller()
    treiber = controller._treiber

    async def wecken_mit_shutdown():
        await controller.async_shutdown()
        return True

    treiber.async_ess_wake_up = AsyncMock(side_effect=wecken_mit_shutdown)
    ok, meldung = await controller.async_manuell_start("laden", 3.0, 15)

    assert ok is False
    assert controller.manuell_aktiv is False
    assert treiber.async_write_ess_target_power.await_args_list[-1].args == (0,)
    assert treiber.async_close.await_count >= 2


async def test_nach_dem_entladen_kein_neuer_start():
    controller = await _bereiter_controller()
    await controller.async_shutdown()
    controller._treiber.async_write_ess_target_power.reset_mock()

    ok, _ = await controller.async_manuell_start("laden", 3.0, 15)
    assert ok is False
    controller._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_uhrensprung_beendet_den_test_nicht(monkeypatch):
    """Ein Sprung der Wanduhr (NTP nach einem Start ohne RTC) darf das
    Zeitlimit nicht verschieben — gezählt wird mit der Monotonuhr."""
    from custom_components.eeg_energy_optimizer.ambibox import controller as mod

    controller = await _bereiter_controller()
    await controller.async_manuell_start("laden", 3.0, 15)
    echte_zeit = time.time()
    monkeypatch.setattr(mod.time, "time", lambda: echte_zeit + 86400)

    await controller.async_keepalive()
    assert controller.manuell_aktiv is True
    assert 0 < controller.manuell_restsekunden <= 15 * 60
