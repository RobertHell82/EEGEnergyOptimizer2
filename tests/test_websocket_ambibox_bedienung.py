"""Wallbox-Bedienung (Review ambi_5): keine Adresse für Nicht-Admins,
Abfahrt nur in der Zukunft, Bereichsprüfung der Auto-Felder."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

from custom_components.eeg_energy_optimizer import sensor, websocket_api

from .test_websocket_plausibilitaet import _conn, _hass, _run


def _ambibox():
    a = MagicMock()
    a.status = MagicMock(return_value={"host": "192.168.1.70", "port": 502, "unit_id": 1})
    return a


async def test_abfahrt_antwort_ohne_host_und_port():
    box = _ambibox()
    hass = _hass({"ambibox": box})
    conn = _conn(admin=False)
    wann = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    await _run("ambibox_abfahrt", hass, conn, abfahrt=wann)
    conn.send_error.assert_not_called()
    antwort = conn.send_result.call_args[0][1]
    assert antwort["success"] is True
    assert "192.168.1.70" not in repr(antwort) and "status" not in antwort
    box.abfahrt_setzen.assert_called_once()


async def test_abfahrt_in_der_vergangenheit_oder_zu_weit_wird_abgelehnt():
    for delta in (timedelta(minutes=-5), timedelta(days=8)):
        box = _ambibox()
        conn = _conn(admin=False)
        wann = (datetime.now(timezone.utc) + delta).isoformat()
        await _run("ambibox_abfahrt", _hass({"ambibox": box}), conn, abfahrt=wann)
        conn.send_error.assert_called_once()
        box.abfahrt_setzen.assert_not_called()


async def test_abfahrt_loeschen_bleibt_erlaubt():
    box = _ambibox()
    conn = _conn(admin=False)
    await _run("ambibox_abfahrt", _hass({"ambibox": box}), conn, abfahrt=None)
    box.abfahrt_setzen.assert_called_once_with(None)


def test_auto_bereich_pruefen():
    pruefe = websocket_api._auto_bereich_pruefen
    assert pruefe({"auto_netz_kw": 0}) is not None
    assert pruefe({"auto_netz_kw": 30}) is not None
    assert pruefe({"auto_kapazitaet_kwh": 9999}) is not None
    assert pruefe({"auto_kapazitaet_kwh": "x"}) is not None
    d = {"auto_netz_kw": "3.7", "auto_kapazitaet_kwh": 60}
    assert pruefe(d) is None
    assert d["auto_netz_kw"] == 3.7
    assert pruefe({}) is None


def test_fehlertext_ohne_adresse():
    assert "192.168" not in sensor.ohne_adresse("connect: keine Verbindung zu 192.168.1.70:502")
    assert "wallbox.lan:502" not in sensor.ohne_adresse("connect: keine Verbindung zu wallbox.lan:502")
    assert sensor.ohne_adresse(None) is None
    assert sensor.ohne_adresse("write: timeout") == "write: timeout"
