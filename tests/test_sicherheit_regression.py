"""Regressionstests zur Sicherheit.

Drei Themen, jeweils das heutige Verhalten festgenagelt:

1. **Admin-Prüfung der WebSocket-Befehle — im Verhalten.**
   ``tests/test_websocket_admin.py`` prüft am Quelltext, dass der Decorator
   dasteht. Hier wird ``websocket_api.py`` ein zweites Mal geladen, diesmal
   mit einem ``require_admin``, das sich wie das von Home Assistant verhält
   (``connection.user.is_admin`` prüfen, sonst ``Unauthorized``). Damit wird
   jeder gesicherte Handler mit einem Nicht-Admin aufgerufen — er muss
   ablehnen, bevor er irgendetwas an ``hass`` oder der Verbindung anfasst;
   jeder offene muss durchlassen. Dazu, was dort fehlt: eine Namensregel
   (``probe_*``/``telemetry_*`` außer Status sind immer gesichert), die
   Position des Decorators und das Verhalten von ``get_config`` für
   Nicht-Admins.
2. **Archiv-Download** (``schedule_archive_view.py``): Anmeldepflicht, kein
   Pfad aus der Anfrage, ZIP-Inhalt, signierte URL.
3. **Geheimnisse**: Plan-Archiv und Telemetrie-Payloads mit absichtlich
   gesetzten Schlüsseln, Hosts, Tokens und Entity-IDs.

Echte Lücken stehen als ``xfail(strict=True)`` mit Befund im ``reason``;
die zwei ersten (``get_config``-Schlüssel, Hostnamen in der Diagnose) sind
seit 13.12.2026 behoben und normale Tests.
"""
from __future__ import annotations

import ast
import gzip
import importlib.util
import io
import json
import sys
import types
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import websocket_api as ws_original
from custom_components.eeg_energy_optimizer import schedule_archive as sa

from .test_websocket_admin import GESICHERT, OFFEN, _kommando_aus_dekorator

PAKET = "custom_components.eeg_energy_optimizer"
WS_QUELLE = Path(ws_original.__file__)

# ---------------------------------------------------------------------------
# Absichtlich gesetzte Geheimnisse
# ---------------------------------------------------------------------------

GEHEIM_API_KEY = "ea_GEHEIM_4711_schluessel"
GEHEIM_TOKEN = "tok_GEHEIM_0815"
GEHEIM_PASSWORT = "pw_GEHEIM_hunter2"
GEHEIM_HOST_IP = "192.168.77.10"
GEHEIM_HOST_NAME = "ohmpilot-geheim.fritz.box"
GEHEIM_URL = "https://vtn-geheim.example.org/OpenADR/3.1/?token=GEHEIM_URL_TOKEN"
GEHEIM_SERIAL = "SN-GEHEIM-998877"
GEHEIM_ENTITY = "sensor.geheim_batterie_soc"

GEHEIME_WERTE = (
    GEHEIM_API_KEY, GEHEIM_TOKEN, GEHEIM_PASSWORT, GEHEIM_HOST_IP,
    GEHEIM_HOST_NAME, GEHEIM_URL, "GEHEIM_URL_TOKEN", GEHEIM_SERIAL,
    "10.9.8.7", "172.16.5.5",
)


def _config_mit_geheimnissen() -> dict:
    """Eine plausible Konfiguration, gespickt mit allem, was nie hinaus darf."""
    return {
        # harmlose, fahrplanrelevante Werte
        "inverter_type": "fronius_gen24",
        "schedule_min_soc_pct": 10,
        "schedule_max_soc_pct": 100,
        "schedule_battery_cost": 0.02,
        "battery_capacity_kwh": 10.0,
        "peakshare_community": "EEG Musterdorf",
        "forecast_source": "eigen",
        "pv_peak_kwp": 9.9,
        "heizstab_max_kw": 3.0,
        "grid_export_limit_kw": 4.0,
        "setup_complete": True,
        # Netzwerk-Endpunkte
        "fronius_modbus_host": GEHEIM_HOST_IP,
        "fronius_modbus_port": 50201,
        "kostal_modbus_host": "10.9.8.7",
        "kostal_modbus_port": 1502,
        "sma_modbus_host": "172.16.5.5",
        "sma_modbus_port": 502,
        "heizstab_host": GEHEIM_HOST_NAME,
        "heizstab_port": 50202,
        "ambibox_host": "10.9.8.7",
        "ambibox_port": 50203,
        "ambibox_unit_id": 7,
        "inverter_host": GEHEIM_HOST_IP,
        "inverter_ip": GEHEIM_HOST_IP,
        "battery_port": 50204,
        # Zugänge
        "energy_agent_api_key": GEHEIM_API_KEY,
        "openadr_url": GEHEIM_URL,
        "openadr_url_2": GEHEIM_URL,
        "telemetry_api_key": GEHEIM_TOKEN,
        "peakshare_api_token": GEHEIM_TOKEN,
        "forecast_solar_api_key": GEHEIM_API_KEY,
        "schedule_password": GEHEIM_PASSWORT,
        "inverter_user": "admin_geheim",
        "inverter_serial": GEHEIM_SERIAL,
        "pv_token": GEHEIM_TOKEN,
        # Entitäten
        "battery_soc_sensor": GEHEIM_ENTITY,
        "spitzenkappung_verbraucher": [
            {"name": "Auto", "schalter_entity": "switch.geheim_wallbox",
             "leistung_entity": "sensor.geheim_wallbox_leistung"},
        ],
        "pv_flaechen": [{"name": "Süd", "kwp": 9.9, "neigung": 30, "azimut": 180}],
    }


def _ohne_geheimnisse(text: str) -> list[str]:
    return [g for g in GEHEIME_WERTE if g in text]


# ===========================================================================
# 1. Admin-Prüfung — im Verhalten
# ===========================================================================


class Unauthorized(Exception):
    """Stellvertreter für ``homeassistant.exceptions.Unauthorized``."""


def _ha_require_admin(func):
    """Nachbau von ``homeassistant.components.websocket_api.require_admin``.

    HA prüft ``connection.user`` und wirft ``Unauthorized``, bevor der
    Handler läuft. Der Rückgabewert wird hier durchgereicht, damit der Test
    die (dank Pass-through-``async_response``) entstandene Coroutine
    schließen kann.
    """
    import functools

    @functools.wraps(func)
    def with_admin(hass, connection, msg):
        user = connection.user
        if user is None or not user.is_admin:
            raise Unauthorized()
        return func(hass, connection, msg)

    with_admin._eeg_admin_gate = True
    return with_admin


@pytest.fixture(scope="module")
def ws_geprueft():
    """``websocket_api.py`` ein zweites Mal geladen, mit HA-artigem Gate.

    Unter eigenem Modulnamen im selben Paket, damit die relativen Importe
    funktionieren; das Original und seine Handler bleiben unberührt.
    """
    ha_ws = sys.modules["homeassistant.components.websocket_api"]
    alt = ha_ws.require_admin
    name = f"{PAKET}._ws_admin_verhalten"
    spec = importlib.util.spec_from_file_location(name, WS_QUELLE)
    modul = importlib.util.module_from_spec(spec)
    ha_ws.require_admin = _ha_require_admin
    sys.modules[name] = modul
    try:
        spec.loader.exec_module(modul)
    finally:
        ha_ws.require_admin = alt
    yield modul
    sys.modules.pop(name, None)


def _handler_je_befehl() -> dict[str, str]:
    """{Kommando: Funktionsname} aus dem Quelltext."""
    baum = ast.parse(WS_QUELLE.read_text(encoding="utf-8"))
    aus: dict[str, str] = {}
    for knoten in ast.walk(baum):
        if isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dek in knoten.decorator_list:
                kommando = _kommando_aus_dekorator(dek)
                if kommando:
                    aus[kommando] = knoten.name
    return aus


def _verbindung(user):
    return SimpleNamespace(
        user=user,
        refresh_token_id="rt-1",
        send_result=MagicMock(),
        send_error=MagicMock(),
        send_message=MagicMock(),
        subscriptions={},
    )


NICHT_ADMIN = SimpleNamespace(is_admin=False, id="u-normal", name="Gast")
ADMIN = SimpleNamespace(is_admin=True, id="u-admin", name="Admin")

# Plausible Nachrichten — ein Gate, das erst nach der Schema-Prüfung käme,
# soll nicht an fehlenden Feldern vorbeischlüpfen.
_NACHRICHT = {
    "type": "x",
    "id": 1,
    "config": {"fronius_modbus_host": GEHEIM_HOST_IP, "schedule_min_soc_pct": 0},
    "host": GEHEIM_HOST_IP,
    "port": 502,
    "api_key": GEHEIM_API_KEY,
    "url": GEHEIM_URL,
    "flaechen": [{"kwp": 5, "neigung": 30, "azimut": 180}],
    "aktion": "laden",
    "richtung": "laden",
    "leistung_kw": 11.0,
    "minuten": 60,
}


def test_gate_nachbau_ist_wirklich_eingehaengt(ws_geprueft):
    """Schutz vor einem trivial grünen Lauf: Im neu geladenen Modul trägt
    save_config das Gate, im Original (conftest: Pass-through) nicht."""
    assert getattr(ws_geprueft.ws_save_config, "_eeg_admin_gate", False) is True
    assert not getattr(ws_original.ws_save_config, "_eeg_admin_gate", False)


@pytest.mark.parametrize("kommando", sorted(GESICHERT))
@pytest.mark.parametrize("user", [NICHT_ADMIN, None], ids=["nicht_admin", "ohne_user"])
def test_gesicherter_befehl_weist_nicht_admin_ab(ws_geprueft, kommando, user):
    handler = getattr(ws_geprueft, _handler_je_befehl()[kommando])
    hass = MagicMock()
    verbindung = _verbindung(user)
    with pytest.raises(Unauthorized):
        handler(hass, verbindung, {**_NACHRICHT, "type": kommando})
    # Abgelehnt, bevor irgendetwas geschah: kein Config-Entry gelesen oder
    # geschrieben, keine Antwort, kein Dienstaufruf.
    assert hass.mock_calls == []
    verbindung.send_result.assert_not_called()
    verbindung.send_error.assert_not_called()


@pytest.mark.parametrize("kommando", sorted(GESICHERT))
def test_gesicherter_befehl_laesst_admin_durch(ws_geprueft, kommando):
    handler = getattr(ws_geprueft, _handler_je_befehl()[kommando])
    coro = handler(MagicMock(), _verbindung(ADMIN), {**_NACHRICHT, "type": kommando})
    assert coro is not None and hasattr(coro, "close")
    coro.close()  # nicht ausführen — es geht nur um das Gate


@pytest.mark.parametrize("kommando", sorted(OFFEN))
def test_offener_befehl_bleibt_fuer_nicht_admin_erreichbar(ws_geprueft, kommando):
    handler = getattr(ws_geprueft, _handler_je_befehl()[kommando])
    assert not getattr(handler, "_eeg_admin_gate", False)
    coro = handler(MagicMock(), _verbindung(NICHT_ADMIN), {**_NACHRICHT, "type": kommando})
    assert hasattr(coro, "close")
    coro.close()


def test_namensregel_probe_und_telemetrie_immer_gesichert():
    """Die Familien aus CLAUDE.md — auch ein künftiger probe_*/telemetry_*-
    Befehl gehört automatisch zu den Admins (einzige Ausnahme: der Status)."""
    befehle = set(_handler_je_befehl())
    for kommando in befehle:
        kurz = kommando.split("/", 1)[1]
        if kurz.startswith("probe_") or (
            kurz.startswith("telemetry_") and kurz != "telemetry_get_status"
        ):
            assert kommando in GESICHERT, kommando
    for pflicht in (
        "save_config", "detect_sensors", "ambibox_manual", "diagnose_start",
        "refresh_consumption_profile", "telemetry_enable", "telemetry_disable",
        "telemetry_forget",
    ):
        assert f"eeg_optimizer/{pflicht}" in GESICHERT


def test_require_admin_steht_ganz_oben():
    """CLAUDE.md: ``require_admin`` ist der oberste Decorator — über
    ``websocket_command`` und ``async_response``."""
    baum = ast.parse(WS_QUELLE.read_text(encoding="utf-8"))
    falsch = []
    for knoten in ast.walk(baum):
        if not isinstance(knoten, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        namen = [
            getattr(d, "attr", None) if isinstance(d, ast.Attribute)
            else getattr(getattr(d, "func", None), "attr", None)
            for d in knoten.decorator_list
        ]
        if "require_admin" in namen and namen[0] != "require_admin":
            falsch.append(knoten.name)
    assert falsch == []


def test_ist_admin_ist_im_zweifel_nein():
    assert ws_original._ist_admin(SimpleNamespace(user=None)) is False
    assert ws_original._ist_admin(SimpleNamespace()) is False
    assert ws_original._ist_admin(SimpleNamespace(user=SimpleNamespace())) is False
    assert ws_original._ist_admin(SimpleNamespace(user=NICHT_ADMIN)) is False
    assert ws_original._ist_admin(SimpleNamespace(user=ADMIN)) is True


async def _get_config_als(user) -> dict:
    eintrag = SimpleNamespace(
        entry_id="e1", data=_config_mit_geheimnissen(), options={},
    )
    hass = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    verbindung = _verbindung(user)
    await ws_original.ws_get_config(hass, verbindung, {"id": 5, "type": "eeg_optimizer/get_config"})
    verbindung.send_result.assert_called_once()
    return verbindung.send_result.call_args[0][1]


async def test_get_config_ohne_endpunkte_fuer_nicht_admin():
    config = await _get_config_als(NICHT_ADMIN)
    for key in config:
        assert not key.endswith(("_host", "_port", "_unit_id", "_ip")), key
    assert GEHEIM_HOST_IP not in json.dumps(config, default=str)
    assert GEHEIM_HOST_NAME not in json.dumps(config, default=str)
    # Das Dashboard bekommt trotzdem, was es braucht.
    assert config["schedule_min_soc_pct"] == 10
    assert config["entry_id"] == "e1"


async def test_get_config_mit_endpunkten_fuer_admin():
    """Assistent und Einstellungen brauchen die Adressen — nur für Admins."""
    config = await _get_config_als(ADMIN)
    assert config["fronius_modbus_host"] == GEHEIM_HOST_IP
    assert config["heizstab_host"] == GEHEIM_HOST_NAME


async def test_get_config_ohne_api_key_fuer_nicht_admin():
    """Review M1 (13.12.2026): der persönliche energy_agent_api_key ging an
    jeden angemeldeten Benutzer."""
    config = await _get_config_als(NICHT_ADMIN)
    assert "energy_agent_api_key" not in config
    assert GEHEIM_API_KEY not in json.dumps(config, default=str)


async def test_get_config_ohne_geheimnisse_und_urls_fuer_nicht_admin():
    """Alle Zugänge und fremden Adressen fallen heraus — auch solche, die es
    noch gar nicht gibt (Regel je Wortteil, nicht je Schlüssel)."""
    config = await _get_config_als(NICHT_ADMIN)
    assert _ohne_geheimnisse(json.dumps(config, default=str)) == []
    for key in ("openadr_url", "openadr_url_2", "telemetry_api_key",
                "peakshare_api_token", "schedule_password", "pv_token",
                "inverter_user"):
        assert key not in config, key
    # Das Dashboard bekommt weiter, was es braucht.
    assert config["peakshare_community"] == "EEG Musterdorf"
    assert config["grid_export_limit_kw"] == 4.0  # „export“ ist kein „port“
    assert config["battery_soc_sensor"] == GEHEIM_ENTITY


@pytest.mark.parametrize("key", [
    "neuer_dienst_api_key", "neuer_dienst_token", "neuer_dienst_url",
    "neuer_dienst_url_3", "neuer_dienst_passwort", "neuer_dienst_password",
    "neuer_dienst_secret", "zweiter_wr_host", "zweiter_wr_ip",
])
def test_kuenftige_geheimnisse_automatisch_nur_fuer_admins(key):
    assert ws_original._ohne_endpunkte({key: "x", "schedule_min_soc_pct": 5}) == {
        "schedule_min_soc_pct": 5,
    }


@pytest.mark.parametrize("key", [
    "grid_export_limit_kw", "schedule_export_limit_enabled", "peakshare_community",
    "eeg_demand_source", "battery_soc_sensor", "schedule_netzladen_max_kw",
    "spitzenkappung_grenze_kw", "heizstab_max_kw", "ambibox_charge_sign",
    "ambibox_entladen",
])
def test_harmlose_schluessel_bleiben_fuer_nicht_admins(key):
    assert key in ws_original._ohne_endpunkte({key: 1})


async def test_get_config_admin_behaelt_zugaenge():
    """Assistent und Einstellungen eines Admins brauchen Schlüssel und Adresse."""
    config = await _get_config_als(ADMIN)
    assert config["energy_agent_api_key"] == GEHEIM_API_KEY
    assert config["openadr_url"] == GEHEIM_URL


# ===========================================================================
# 2. Archiv-Download
# ===========================================================================


@pytest.fixture(scope="module")
def archiv_view():
    """``schedule_archive_view`` importieren; ``homeassistant.components.http``
    gibt es in der Testumgebung nicht — nur ergänzen, wenn es fehlt."""
    if "homeassistant.components.http" not in sys.modules:
        http = types.ModuleType("homeassistant.components.http")

        class HomeAssistantView:  # minimaler Stand-in
            requires_auth = True

        http.HomeAssistantView = HomeAssistantView
        auth = types.ModuleType("homeassistant.components.http.auth")
        auth.async_sign_path = MagicMock(return_value="/signiert")
        http.auth = auth
        sys.modules["homeassistant.components.http"] = http
        sys.modules["homeassistant.components.http.auth"] = auth
    from custom_components.eeg_energy_optimizer import schedule_archive_view

    return schedule_archive_view


class _Config:
    def __init__(self, wurzel: Path) -> None:
        self._wurzel = wurzel

    def path(self, *teile: str) -> str:
        return str(self._wurzel.joinpath(*teile))


class _Hass:
    def __init__(self, wurzel: Path) -> None:
        self.config = _Config(wurzel)
        self.data: dict = {}
        self.config_entries = MagicMock()

    async def async_add_executor_job(self, func, *args):
        return func(*args)


class _NurApp:
    """Anfrage, die außer ``app`` und dem angemeldeten Benutzer nichts hat —
    liest der Handler Query, Pfad oder Body, gibt es einen AttributeError."""

    __slots__ = ("app", "_user")

    def __init__(self, hass, user=ADMIN) -> None:
        self.app = {"hass": hass}
        self._user = user

    def __getitem__(self, key):
        if key == "hass_user":
            return self._user
        raise KeyError(key)


def _plan() -> dict:
    start = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    return {
        "available": True, "error": None, "start": start.isoformat(),
        "time_res_min": 15,
        "slots": [{"t": start.isoformat(), "battery_p": 1.0, "grid_p": 0.0}],
    }


async def _archiv_mit_eintrag(tmp_path: Path):
    hass = _Hass(tmp_path)
    archiv = sa.ScheduleArchive(hass, "e1", version="9.9-test")
    jetzt = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    assert await archiv.async_maybe_store(_plan(), _config_mit_geheimnissen(), jetzt) == "start"
    eintrag = SimpleNamespace(entry_id="e1", data=_config_mit_geheimnissen(), options={})
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    hass.data = {"eeg_energy_optimizer": {"e1": {"schedule_archive": archiv}}}
    # Etwas Geheimes neben dem Archiv im Konfigurationsordner.
    (tmp_path / "secrets.yaml").write_text(f"pw: {GEHEIM_PASSWORT}\n", encoding="utf-8")
    return hass, archiv


def test_view_verlangt_anmeldung_und_hat_festen_pfad(archiv_view):
    view = archiv_view.ScheduleArchiveView()
    assert view.requires_auth is True
    assert view.url == "/api/eeg_optimizer/plaene.zip"
    # Kein Platzhalter im Pfad: nichts aus der URL wählt eine Datei.
    assert "{" not in view.url and "}" not in view.url


async def test_view_liefert_zip_ohne_parameter_und_ohne_geheimnisse(archiv_view, tmp_path):
    hass, _ = await _archiv_mit_eintrag(tmp_path)
    ist = AsyncMock(return_value={"reihen": {"pv_leistung": [["t", 1.0]]}})
    with patch.object(archiv_view, "async_ist_verlauf", ist), \
            patch.object(archiv_view, "dt_util") as dt_util:
        dt_util.now.return_value = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)
        antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass))

    assert antwort.status == 200
    assert antwort.content_type == "application/zip"
    assert 'filename="fahrplaene-20261212-1300.zip"' in antwort.headers["Content-Disposition"]
    with zipfile.ZipFile(io.BytesIO(antwort.body)) as z:
        namen = z.namelist()
        assert set(namen) == {
            "plaene/2026-12-12/120000.json.gz", "ist_verlauf.json",
            "einstellungen.json", "LIESMICH.md",
        }
        # Nur Archivdateien, kein Ausbruch aus dem Archivordner.
        assert not any(".." in n or n.startswith("/") or "secrets" in n for n in namen)
        gesamt = "".join(
            gzip.decompress(z.read(n)).decode("utf-8") if n.endswith(".gz")
            else z.read(n).decode("utf-8")
            for n in namen
        )
        einstellungen = json.loads(z.read("einstellungen.json"))
    assert _ohne_geheimnisse(gesamt) == []
    assert "energy_agent_api_key" not in einstellungen
    assert einstellungen["schedule_min_soc_pct"] == 10


@pytest.mark.parametrize("user", [NICHT_ADMIN, None], ids=["nicht_admin", "ohne_user"])
async def test_view_weist_nicht_admin_ab(archiv_view, tmp_path, user):
    """Review N1 (13.12.2026): das ZIP (7 Tage Messverlauf, Einstellungen
    mit Entity-IDs) gibt es nur für Admins — auch über eine signierte URL,
    denn HA setzt dort ``hass_user`` auf den Benutzer der Signatur."""
    hass, archiv = await _archiv_mit_eintrag(tmp_path)
    archiv.async_build_zip = AsyncMock()
    ist = AsyncMock(return_value={})
    with patch.object(archiv_view, "async_ist_verlauf", ist), \
            patch.object(archiv_view, "dt_util"):
        antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass, user))
    assert antwort.status == 403
    archiv.async_build_zip.assert_not_called()
    ist.assert_not_called()


async def test_view_anfrage_ohne_benutzerangabe_gilt_als_nicht_admin(archiv_view, tmp_path):
    hass, _ = await _archiv_mit_eintrag(tmp_path)

    class _Leer:
        app = {"hass": hass}

    antwort = await archiv_view.ScheduleArchiveView().get(_Leer())
    assert antwort.status == 403


async def test_view_archiv_nicht_mehr_als_get_config(archiv_view, tmp_path):
    """Die archivierten Einstellungen enthalten nichts, was nicht auch ein
    Nicht-Admin über get_config sieht — insbesondere keine Endpunkte."""
    hass, _ = await _archiv_mit_eintrag(tmp_path)
    with patch.object(archiv_view, "async_ist_verlauf", AsyncMock(return_value={})), \
            patch.object(archiv_view, "dt_util"):
        antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass))
    assert antwort.status == 200
    with zipfile.ZipFile(io.BytesIO(antwort.body)) as z:
        einstellungen = json.loads(z.read("einstellungen.json"))
    nicht_admin_sicht = ws_original._ohne_endpunkte(_config_mit_geheimnissen())
    assert set(einstellungen) <= set(nicht_admin_sicht)


async def _archiv_status_als(user, archiv_view):
    archiv = MagicMock()
    archiv.async_status = AsyncMock(return_value={"eintraege": 3})
    eintrag = SimpleNamespace(entry_id="e1", data={}, options={})
    hass = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    hass.data = {"eeg_energy_optimizer": {"e1": {"schedule_archive": archiv}}}
    verbindung = _verbindung(user)
    signieren = MagicMock(return_value="/api/eeg_optimizer/plaene.zip?authSig=x")
    with patch.object(archiv_view, "async_signed_url", signieren):
        await ws_original.ws_get_schedule_archive(
            hass, verbindung, {"id": 3, "type": "eeg_optimizer/get_schedule_archive"}
        )
    verbindung.send_result.assert_called_once()
    return verbindung.send_result.call_args[0][1], signieren


async def test_archiv_status_ohne_download_url_fuer_nicht_admin(archiv_view):
    ergebnis, signieren = await _archiv_status_als(NICHT_ADMIN, archiv_view)
    assert ergebnis["download_url"] is None
    assert ergebnis["nur_admin"] is True
    assert ergebnis["eintraege"] == 3  # der Zustand bleibt lesbar
    signieren.assert_not_called()


async def test_archiv_status_mit_download_url_fuer_admin(archiv_view):
    ergebnis, signieren = await _archiv_status_als(ADMIN, archiv_view)
    assert ergebnis["download_url"].startswith("/api/eeg_optimizer/plaene.zip")
    assert ergebnis["nur_admin"] is False
    signieren.assert_called_once()


async def test_view_ohne_archiv_404(archiv_view, tmp_path):
    hass = _Hass(tmp_path)
    hass.config_entries.async_entries = MagicMock(return_value=[])
    antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass))
    assert antwort.status == 404
    hass.config_entries.async_entries = MagicMock(
        return_value=[SimpleNamespace(entry_id="e1", data={}, options={})]
    )
    antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass))
    assert antwort.status == 404


async def test_view_fehlertext_verraet_nichts(archiv_view, tmp_path):
    hass, archiv = await _archiv_mit_eintrag(tmp_path)
    archiv.async_build_zip = AsyncMock(side_effect=OSError(f"{tmp_path} {GEHEIM_PASSWORT}"))
    with patch.object(archiv_view, "async_ist_verlauf", AsyncMock(return_value={})), \
            patch.object(archiv_view, "dt_util"):
        antwort = await archiv_view.ScheduleArchiveView().get(_NurApp(hass))
    assert antwort.status == 500
    assert GEHEIM_PASSWORT not in antwort.text
    assert str(tmp_path) not in antwort.text


def test_signierte_url_kurzlebig_und_nur_fuer_das_archiv(archiv_view):
    signieren = MagicMock(return_value="/api/eeg_optimizer/plaene.zip?authSig=x")
    auth = sys.modules["homeassistant.components.http.auth"]
    with patch.object(auth, "async_sign_path", signieren):
        url = archiv_view.async_signed_url(MagicMock(), "rt-42")
    assert url.startswith(archiv_view.ARCHIV_URL)
    args, kwargs = signieren.call_args
    assert args[1] == archiv_view.ARCHIV_URL
    assert args[2] == timedelta(minutes=10)
    assert kwargs == {"refresh_token_id": "rt-42"}


def test_signierte_url_fehler_heisst_kein_knopf(archiv_view):
    auth = sys.modules["homeassistant.components.http.auth"]
    with patch.object(auth, "async_sign_path", MagicMock(side_effect=RuntimeError("x"))):
        assert archiv_view.async_signed_url(MagicMock(), "rt") is None


# ===========================================================================
# 3. Geheimnisse — Plan-Archiv
# ===========================================================================


def test_archiv_einstellungen_ohne_geheimnisse():
    gefiltert = sa.einstellungen_filtern(_config_mit_geheimnissen())
    text = json.dumps(gefiltert, default=str)
    assert _ohne_geheimnisse(text) == []
    for key in gefiltert:
        k = key.lower()
        assert not any(s in k for s in ("host", "port", "token", "password",
                                        "api_key", "user", "serial", "url")), key
    # Was zum Nachrechnen gebraucht wird, bleibt.
    assert gefiltert["schedule_min_soc_pct"] == 10
    assert gefiltert["heizstab_max_kw"] == 3.0
    assert "spitzenkappung_verbraucher" not in gefiltert


@pytest.mark.parametrize("key", [
    "energy_agent_api_key", "openadr_url", "openadr_url_2", "telemetry_api_key",
    "peakshare_api_token", "forecast_solar_api_key", "schedule_password",
    "inverter_user", "inverter_serial", "inverter_host", "inverter_ip",
    "heizstab_host", "heizstab_port", "battery_port", "pv_token",
    "fronius_modbus_host", "ambibox_unit_id",
])
def test_archiv_sperrt_einzelnen_schluessel(key):
    assert sa.einstellungen_filtern({key: "x", "schedule_min_soc_pct": 5}) == {
        "schedule_min_soc_pct": 5,
    }


def test_archiv_sperre_ist_unabhaengig_von_gross_klein():
    assert sa.einstellungen_filtern({"PV_API_KEY": "x", "Heizstab_Host": "y"}) == {}


async def test_archiv_eintrag_mit_eingaben_ohne_geheimnisse(tmp_path):
    from custom_components.eeg_energy_optimizer import schedule as sched

    start = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    inputs = sched.ScheduleInputs(
        start=start, time_res_s=900, timestamps=[start],
        consumption_kw=[0.5], production_kw=[4.0],
        min_production_kw=[2.5], worst_case_factor=0.6,
        battery_free_kwh=5.0, battery_capacity_kwh=10.0,
        battery_power_limit_kw=5.0, soc_pct=50.0, ac_limit_kw=8.0,
        feedin_limit_kw=7.5, feedin_price=0.02, feedin_price_night=None,
        night_start_hour=20, night_end_hour=6, consumption_price=0.19,
        battery_cost=0.01, eeg_bedarf={"EEG Musterdorf": {123: 1.5}},
    )
    archiv = sa.ScheduleArchive(_Hass(tmp_path), "e1")
    await archiv.async_maybe_store(_plan(), _config_mit_geheimnissen(), start, inputs)
    dateien = list((tmp_path / sa.ARCHIV_ORDNER).glob("*/*.json.gz"))
    assert len(dateien) == 1
    text = gzip.decompress(dateien[0].read_bytes()).decode("utf-8")
    assert _ohne_geheimnisse(text) == []
    assert "eingaben" in json.loads(text)


# ===========================================================================
# 3. Geheimnisse — Telemetrie
# ===========================================================================


def test_telemetrie_einstellungsliste_ohne_zugangs_und_entity_schluessel():
    from custom_components.eeg_energy_optimizer.const import TELEMETRY_SETTINGS_KEYS

    # Je Wortteil verglichen („export" enthält „port", ist aber keiner).
    verboten = {"host", "port", "ip", "token", "password", "key", "url",
                "user", "serial", "sensor", "entity", "entities", "verbraucher",
                "device", "unit", "secret", "flaechen"}
    for key in TELEMETRY_SETTINGS_KEYS:
        teile = set(key.split("_"))
        if teile & {"anzahl", "kwp"}:
            continue  # nur Anzahl/Summe, in __init__.py abgeleitet
        assert not (teile & verboten), key


def test_telemetrie_profil_ohne_geheimnisse():
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile
    from custom_components.eeg_energy_optimizer.telemetry import TelemetryReporter

    eintrag = SimpleNamespace(entry_id="e1", data=_config_mit_geheimnissen(), options={})
    profil = _build_telemetry_profile(MagicMock(), eintrag, None)
    geformt = TelemetryReporter._shape_profile(profil)
    for p in (profil, geformt):
        text = json.dumps(p, default=str)
        assert _ohne_geheimnisse(text) == []
        assert "sensor.geheim" not in text and "switch.geheim" not in text
    assert geformt["settings"]["spitzenkappung_verbraucher_anzahl"] == 1
    assert geformt["settings"]["pv_flaechen_anzahl"] == 1


def test_shape_profile_wirft_fremde_schluessel_weg():
    from custom_components.eeg_energy_optimizer.telemetry import TelemetryReporter

    profil = {
        "app_version": "1",
        "api_key": GEHEIM_API_KEY,
        "energy_agent_api_key": GEHEIM_API_KEY,
        "host": GEHEIM_HOST_IP,
        "settings": {
            "schedule_min_soc_pct": 10,
            "energy_agent_api_key": GEHEIM_API_KEY,
            "fronius_modbus_host": GEHEIM_HOST_IP,
            "openadr_url": GEHEIM_URL,
            "battery_soc_sensor": GEHEIM_ENTITY,
        },
    }
    geformt = TelemetryReporter._shape_profile(profil)
    assert geformt == {"app_version": "1", "settings": {"schedule_min_soc_pct": 10}}


def _bilanz_tag() -> dict:
    return {
        "export_kwh": 5.0, "batterie_export_kwh": 1.0, "eeg_kwh": 2.0,
        "pv_kwh": 20.0, "bezug_kwh": 3.0, "haus_kwh": 10.0, "heizstab_kwh": 0.0,
        "eigen_kwh": 8.0, "ein_anteil": 1.0, "kein_eingriff": False,
        "quotenmodus": False, "ref_export_kwh": 4.0,
        "bezug_spitze_kw": 4.2, "bezug_spitze_zeit": "2026-12-12T19:15",
        # Was nie mit darf:
        "vorteil_eur": 1.23, "ersparnis_eur": 4.56,
        "einstellungen": _config_mit_geheimnissen(),
        "entity_id": GEHEIM_ENTITY, "api_key": GEHEIM_API_KEY,
    }


def test_bilanz_tag_payload_ohne_geheimnisse_und_geld():
    from custom_components.eeg_energy_optimizer.bilanz_telemetrie import tag_payload

    p = tag_payload("2026-12-12", _bilanz_tag())
    text = json.dumps(p, default=str)
    assert _ohne_geheimnisse(text) == []
    assert GEHEIM_ENTITY not in text
    assert not any("eur" in k or "vorteil" in k or "ersparnis" in k for k in p)
    for wert in p.values():
        # Nur Zahlen, Wahrheitswerte, None oder die zwei Datums-Strings.
        assert wert is None or isinstance(wert, (int, float, bool, str))
    assert {k for k, v in p.items() if isinstance(v, str)} <= {"date", "import_peak_at"}


def test_prognose_tag_payload_ohne_kennung_und_geheimnisse():
    from custom_components.eeg_energy_optimizer.prognose_telemetrie import tag_payload

    from .test_prognosevergleich import _tag_mit

    tag = _tag_mit(fremd=2.0, eigen=1.5, gemessen=1.8, datum="2026-09-25")
    tag["eigen_kennung"] = f"flaechen:{GEHEIM_HOST_NAME}"
    tag["entity_id"] = GEHEIM_ENTITY
    tag["einstellungen"] = _config_mit_geheimnissen()
    tag["api_key"] = GEHEIM_API_KEY
    p = tag_payload("2026-09-25", tag)
    text = json.dumps(p, default=str)
    assert _ohne_geheimnisse(text) == []
    assert GEHEIM_ENTITY not in text
    assert "eigen_kennung" not in p
    assert set(p) == {
        "date", "complete", "late", "slot_start", "slot_minutes", "actual_kwh",
        "foreign_source", "foreign_kwh", "foreign_mae_kw", "foreign_at",
        "own_kwh", "own_mae_kw", "own_at", "own_raw_kwh", "own_raw_mae_kw", "series",
    }


def _diagnose_protokoll(fehlertext: str) -> dict:
    return {
        "version": 1,
        "treiber": "fronius_gen24",
        "einstellungen": _config_mit_geheimnissen(),
        "stellwerte_vorher": [{"label": "Limit", "entity_id": GEHEIM_ENTITY, "value": "5"}],
        "stellwerte_nachher": [{"label": "Limit", "entity_id": GEHEIM_ENTITY, "value": "0"}],
        "bereiche": {"netzladung": {"ergebnis": "fehler", "text": f"Befehl abgelehnt: {fehlertext}"}},
        "schritte": [
            {"titel": "Netzladung", "fehler": fehlertext, "ausnahme": "ConnectionError",
             "text": f"Befehl abgelehnt: {fehlertext}",
             "stellwerte": [{"label": "x", "entity_id": GEHEIM_ENTITY, "value": 1}]},
        ],
    }


def test_diagnose_telemetrie_ohne_einstellungen_entitaeten_und_ips():
    from custom_components.eeg_energy_optimizer import diagnose as d

    aus = d.fuer_telemetrie(_diagnose_protokoll(f"ConnectionError: Modbus {GEHEIM_HOST_IP}:502"))
    text = json.dumps(aus, default=str)
    assert _ohne_geheimnisse(text) == []
    assert GEHEIM_ENTITY not in text
    assert "einstellungen" not in aus


def test_diagnose_telemetrie_tilgt_ipv6():
    from custom_components.eeg_energy_optimizer import diagnose as d

    aus = d.fuer_telemetrie(_diagnose_protokoll("ConnectionError: [fd00::12:34]:502"))
    assert "fd00::12:34" not in json.dumps(aus)


def test_diagnose_telemetrie_tilgt_hostnamen():
    """Befund (behoben 13.12.2026): nur IPv4/[IPv6] wurden getilgt, ein
    Hostname aus einer Modbus-Ausnahme ging über bereiche[*].text durch."""
    from custom_components.eeg_energy_optimizer import diagnose as d

    aus = d.fuer_telemetrie(
        _diagnose_protokoll(f"ConnectionError: Failed to connect {GEHEIM_HOST_NAME}:502")
    )
    assert GEHEIM_HOST_NAME not in json.dumps(aus)


@pytest.mark.parametrize("text,geheim", [
    ("Failed to connect[ModbusTcpClient wechselrichter:1502]", "wechselrichter"),
    ("Host ohmpilot.local antwortet nicht", "ohmpilot.local"),
    ("Timeout an nas.home.arpa", "nas.home.arpa"),
    ("Verbindung zu wr.lan abgebrochen", "wr.lan"),
])
def test_diagnose_tilgt_hostnamen_muster(text, geheim):
    from custom_components.eeg_energy_optimizer import diagnose as d

    assert geheim not in d._adressen_tilgen(text)


def test_diagnose_tilgt_host_aus_der_konfiguration(monkeypatch):
    """Ein nackter Hostname ohne Port und ohne Heimnetz-Endung („kellerwr“)
    fängt nur die Liste aus der Konfiguration des Laufs."""
    from custom_components.eeg_energy_optimizer import diagnose as d

    monkeypatch.setattr(d, "_BEKANNTE_HOSTS", set())
    d.merke_hosts({"fronius_modbus_host": "kellerwr", "heizstab_host": " ",
                   "fronius_modbus_port": 502, "openadr_url": GEHEIM_URL,
                   "peakshare_community": "EEG Musterdorf"})
    assert d._BEKANNTE_HOSTS == {"kellerwr", GEHEIM_URL}
    aus = d.fuer_telemetrie(_diagnose_protokoll("Keine Antwort von kellerwr"))
    assert "kellerwr" not in json.dumps(aus)
    # Der Gemeinschaftsname ist kein Host und bleibt unangetastet.
    assert d._adressen_tilgen("EEG Musterdorf") == "EEG Musterdorf"


@pytest.mark.parametrize("text", [
    "number.set_value: ServiceNotFound",
    "Befehl abgelehnt: ConnectionError",
    "Laden begrenzt auf 2,0 kW bis 12:30",
    "Ladelimit 1.25 kW, gelesen 1.0 kW",
])
def test_diagnose_tilgen_laesst_normale_texte(text, monkeypatch):
    from custom_components.eeg_energy_optimizer import diagnose as d

    monkeypatch.setattr(d, "_BEKANNTE_HOSTS", set())
    assert d._adressen_tilgen(text) == text


# ===========================================================================
# 4. Fremdabrufe aus offenen Befehlen
# ===========================================================================


async def test_peakshare_namen_werden_zwischengespeichert(monkeypatch):
    """Review N3 (13.12.2026): ohne PeakShare-Provider holte jeder Aufruf von
    get_peakshare_communities — auch eines Nicht-Admins in einer Schleife —
    frisch beim Server des Vereins."""
    from custom_components.eeg_energy_optimizer import peakshare as ps

    abrufe = []

    async def fetch(self):
        abrufe.append(1)
        return {"communities": [{"name": "EEG Musterdorf"}]}

    monkeypatch.setattr(ps.PeakShareProvider, "async_fetch", fetch)
    monkeypatch.setattr(ws_original, "_peakshare_namen", {"zeit": None, "namen": []})
    uhr = [1000.0]
    monkeypatch.setattr(ws_original.time, "monotonic", lambda: uhr[0])

    eintrag = SimpleNamespace(entry_id="e1", data={}, options={})
    hass = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    hass.data = {"eeg_energy_optimizer": {"e1": {}}}

    async def aufruf():
        verbindung = _verbindung(NICHT_ADMIN)
        await ws_original.ws_get_peakshare_communities(
            hass, verbindung, {"id": 1, "type": "eeg_optimizer/get_peakshare_communities"}
        )
        return verbindung.send_result.call_args[0][1]["communities"]

    for _ in range(20):
        assert await aufruf() == ["EEG Musterdorf"]
    assert len(abrufe) == 1
    uhr[0] += ws_original.PEAKSHARE_NAMEN_FRISCH_S + 1
    assert await aufruf() == ["EEG Musterdorf"]
    assert len(abrufe) == 2


async def test_peakshare_namen_fehlschlag_erst_nach_einer_minute_erneut(monkeypatch):
    from custom_components.eeg_energy_optimizer import peakshare as ps

    abrufe = []

    async def fetch(self):
        abrufe.append(1)
        return None

    monkeypatch.setattr(ps.PeakShareProvider, "async_fetch", fetch)
    monkeypatch.setattr(ws_original, "_peakshare_namen", {"zeit": None, "namen": []})
    uhr = [1000.0]
    monkeypatch.setattr(ws_original.time, "monotonic", lambda: uhr[0])
    hass = MagicMock()
    for _ in range(5):
        assert await ws_original._peakshare_namen_holen(hass, None) == []
    assert len(abrufe) == 1
    uhr[0] += ws_original.PEAKSHARE_NAMEN_NEUVERSUCH_S + 1
    await ws_original._peakshare_namen_holen(hass, None)
    assert len(abrufe) == 2


async def test_peakshare_namen_aus_laufendem_provider_ohne_abruf(monkeypatch):
    from custom_components.eeg_energy_optimizer import peakshare as ps

    provider = ps.PeakShareProvider.__new__(ps.PeakShareProvider)
    provider.get_communities = MagicMock(return_value=["A", "B"])
    provider.async_fetch = AsyncMock()
    eintrag = SimpleNamespace(entry_id="e1", data={}, options={})
    hass = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    hass.data = {"eeg_energy_optimizer": {"e1": {"peakshare": provider}}}
    verbindung = _verbindung(NICHT_ADMIN)
    await ws_original.ws_get_peakshare_communities(
        hass, verbindung, {"id": 1, "type": "eeg_optimizer/get_peakshare_communities"}
    )
    assert verbindung.send_result.call_args[0][1] == {"communities": ["A", "B"]}
    provider.async_fetch.assert_not_called()


# ---------------------------------------------------------------------------
# Offene Lesebefehle: was ein Nicht-Admin davon sieht
# ---------------------------------------------------------------------------

def _hass_mit_daten(daten: dict):
    from custom_components.eeg_energy_optimizer.const import DOMAIN

    eintrag = SimpleNamespace(entry_id="e1", data={}, options={})
    hass = MagicMock()
    hass.config_entries.async_entries = MagicMock(return_value=[eintrag])
    hass.data = {DOMAIN: {"e1": daten}}
    return hass


async def _telemetrie_status_als(user) -> dict:
    puffer = MagicMock()
    puffer.get_identity = MagicMock(return_value={
        "installation_id": "abcdef12-3456-7890-abcd-ef1234567890",
        "registered_at": "2026-12-01T00:00:00Z",
    })
    puffer.size = MagicMock(return_value=0)
    hass = _hass_mit_daten({"telemetry_buffer": puffer, "telemetry_reporter": None})
    verbindung = _verbindung(user)
    await ws_original.ws_telemetry_get_status(
        hass, verbindung, {"id": 7, "type": "eeg_optimizer/telemetry_get_status"},
    )
    return verbindung.send_result.call_args[0][1]


async def test_telemetrie_status_volle_id_nur_fuer_admin():
    gast = await _telemetrie_status_als(NICHT_ADMIN)
    assert gast["installation_id"] is None
    assert gast["installation_id_prefix"] == "abcdef12"
    admin = await _telemetrie_status_als(ADMIN)
    assert admin["installation_id"] == "abcdef12-3456-7890-abcd-ef1234567890"


async def _diagnose_als(user) -> dict:
    diagnose = MagicMock()
    diagnose.status = MagicMock(return_value={
        "bereiche": {"laden": {"text": "Modbus 192.168.1.50:502 antwortet nicht"}},
    })
    hass = _hass_mit_daten({
        "diagnose": diagnose,
        "inverter": SimpleNamespace(supports_schedule_control=True),
    })
    verbindung = _verbindung(user)
    await ws_original.ws_get_diagnose(
        hass, verbindung, {"id": 8, "type": "eeg_optimizer/get_diagnose"},
    )
    return verbindung.send_result.call_args[0][1]


async def test_diagnose_ohne_adressen_fuer_nicht_admin():
    gast = await _diagnose_als(NICHT_ADMIN)
    assert "192.168.1.50" not in str(gast)
    assert gast["verfuegbar"] is True
    admin = await _diagnose_als(ADMIN)
    assert "192.168.1.50" in str(admin)
