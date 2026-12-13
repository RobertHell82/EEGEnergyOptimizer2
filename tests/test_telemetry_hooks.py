"""Tests für die Telemetrie-Verdrahtung in __init__.py.

Nach dem Umbau "Fahrplan als einziger Aktor" laufen nur noch Profile und
Failures — State-Changes, Snapshots und Outcomes sind mit der Zustands-
Heuristik entfallen (UMBAU-FAHRPLAN.md, Risiko 5). Entsprechend testet diese
Datei: die Profil-Helfer, die Migrationen und den Failure-Callback des
Fahrplan-Executors (Schreibfehler → /v1/failure).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer.const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_FORECAST_SOURCE,
    CONF_INVERTER_TYPE,
    CONF_TELEMETRY_ENABLED,
    MODE_AUS,
    MODE_EIN,
)
from custom_components.eeg_energy_optimizer.schedule_executor import ScheduleExecutor


# ---------------------------------------------------------------------------
# _resolve_integration_started_at preferences (W-3)
# ---------------------------------------------------------------------------
def test_resolve_integration_started_at_prefers_entry_created_at():
    from custom_components.eeg_energy_optimizer import _resolve_integration_started_at

    created = datetime(2026, 1, 15, 10, 0, tzinfo=timezone.utc)
    entry = SimpleNamespace(created_at=created)
    result = _resolve_integration_started_at(entry, "2026-01-01T00:00:00+00:00")
    # Prefer entry.created_at -> ISO form (UTC)
    assert isinstance(result, str)
    assert result.startswith("2026-01-15T10:00:00")

    # Fallback when entry has no created_at
    entry2 = SimpleNamespace()
    result2 = _resolve_integration_started_at(entry2, "2026-01-01T00:00:00+00:00")
    assert result2 == "2026-01-01T00:00:00+00:00"

    # Neither -> None
    entry3 = SimpleNamespace()
    assert _resolve_integration_started_at(entry3, None) is None


# ---------------------------------------------------------------------------
# _build_telemetry_profile single source of truth (I-4 / W-3)
# ---------------------------------------------------------------------------
def test_profile_helper_single_source_of_truth():
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile

    hass = MagicMock()
    hass.config = SimpleNamespace(country="AT")
    entry = SimpleNamespace(
        data={
            CONF_INVERTER_TYPE: "huawei_sun2000",
            CONF_BATTERY_CAPACITY_KWH: 10,
            CONF_FORECAST_SOURCE: "solcast_solar",
            "schedule_min_soc_pct": 15,
            "battery_soc_sensor": "sensor.foo",  # not whitelisted
        },
        options={},
        created_at=None,
    )
    p1 = _build_telemetry_profile(hass, entry, identity_registered_at="2026-01-01T00:00:00+00:00")
    p2 = _build_telemetry_profile(hass, entry, identity_registered_at="2026-01-01T00:00:00+00:00")
    assert p1 == p2
    assert p1["country_iso"] == "AT"
    assert p1["inverter_type"] == "huawei_sun2000"
    assert p1["battery_capacity_kwh"] == 10
    assert p1["forecast_provider"] == "solcast_solar"
    # settings filtered to whitelist
    assert p1["settings"].get("schedule_min_soc_pct") == 15
    assert "battery_soc_sensor" not in p1["settings"]


# ---------------------------------------------------------------------------
# Executor failure_callback wiring (W-4)
# ---------------------------------------------------------------------------
#
# Die Treiber fangen ihre Exceptions selbst und liefern False — der Executor
# meldet den Fehlschlag deshalb als Aktions-String (charge_limit / discharge /
# release) an den in __init__.py verdrahteten Callback, zusammen mit dem
# Grund aus ``last_write_error`` des Treibers.

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 8, 24, 19, 0, tzinfo=TZ)


def _slot(battery_p, grid_p=0.0, soc=50.0):
    return {
        "t": NOW.isoformat(),
        "battery_p": battery_p,
        "grid_p": grid_p,
        "soc": soc,
        "consumption": 0.6,
    }


def _plan(*slots):
    return {
        "available": True,
        "error": None,
        "last_run": NOW.isoformat(),
        "slots": list(slots),
    }


def _executor(mock_hass, mock_inverter, callback):
    ex = ScheduleExecutor(
        mock_hass, "entry1", {"discharge_power_kw": 5.0}, mock_inverter,
        failure_callback=callback,
    )
    ex._created_at = NOW - timedelta(minutes=10)  # Grace Period vorbei
    return ex


def _no_measurements():
    import custom_components.eeg_energy_optimizer.schedule_executor as sx

    return (
        patch.object(sx, "compute_grid_export_kw", return_value=None),
        patch.object(sx, "compute_house_load_kw", return_value=0.8),
        patch.object(sx, "compute_pv_now_kw", return_value=None),
    )


async def test_executor_failure_callback_on_charge_limit_error(mock_hass, mock_inverter):
    mock_inverter.async_set_charge_limit.return_value = False
    callback = MagicMock()
    ex = _executor(mock_hass, mock_inverter, callback)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        await ex.async_guard_cycle(_plan(_slot(battery_p=-2.0, grid_p=0.5)), MODE_EIN, now=NOW)

    callback.assert_called_once_with("charge_limit", None)


async def test_executor_failure_callback_on_discharge_error(mock_hass, mock_inverter):
    mock_inverter.async_set_discharge.return_value = False
    callback = MagicMock()
    ex = _executor(mock_hass, mock_inverter, callback)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        await ex.async_guard_cycle(
            _plan(_slot(battery_p=2.6, grid_p=2.0, soc=43.0)), MODE_EIN, now=NOW
        )

    callback.assert_called_once_with("discharge", None)


async def test_executor_failure_callback_on_release_error(mock_hass, mock_inverter):
    mock_inverter.async_stop_forcible.return_value = False
    callback = MagicMock()
    ex = _executor(mock_hass, mock_inverter, callback)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        # battery_p > 0, grid_p <= 0 → Freigabe (Eigenverbrauchs-Entladung)
        await ex.async_guard_cycle(
            _plan(_slot(battery_p=0.5, grid_p=-0.1)), MODE_EIN, now=NOW
        )

    callback.assert_called_once_with("release", None)


async def test_executor_failure_callback_reicht_grund_durch(mock_hass, mock_inverter):
    """Der Treiber-Grund landet im Callback — sonst steht in der Telemetrie
    nur „discharge" und die Ursache bleibt im Anlagenlog (Grünbach 21.09.2026)."""
    mock_inverter.async_set_discharge.return_value = False
    mock_inverter.last_write_error = "InWRte: Modbus-Ausnahme 3 (Illegal Data Value)"
    callback = MagicMock()
    ex = _executor(mock_hass, mock_inverter, callback)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        await ex.async_guard_cycle(
            _plan(_slot(battery_p=2.6, grid_p=2.0, soc=43.0)), MODE_EIN, now=NOW
        )

    callback.assert_called_once_with(
        "discharge", "InWRte: Modbus-Ausnahme 3 (Illegal Data Value)"
    )


async def test_executor_failure_callback_default_none(mock_hass, mock_inverter):
    """failure_callback defaults to None — kein Callback, kein Fehler."""
    mock_inverter.async_set_charge_limit.return_value = False
    ex = ScheduleExecutor(mock_hass, "entry1", {}, mock_inverter)
    ex._created_at = NOW - timedelta(minutes=10)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        await ex.async_guard_cycle(_plan(_slot(battery_p=-2.0, grid_p=0.5)), MODE_EIN, now=NOW)

    assert ex.write_failures == 1  # gezählt, aber kein Callback nötig


async def test_executor_failure_callback_never_raises(mock_hass, mock_inverter):
    """Ein werfender Callback darf den Guard-Lauf nicht abbrechen."""
    mock_inverter.async_set_charge_limit.return_value = False
    callback = MagicMock(side_effect=RuntimeError("boom"))
    ex = _executor(mock_hass, mock_inverter, callback)

    p1, p2, p3 = _no_measurements()
    with p1, p2, p3:
        await ex.async_guard_cycle(_plan(_slot(battery_p=-2.0, grid_p=0.5)), MODE_EIN, now=NOW)

    assert callback.call_count == 1
    assert "Schreibfehler" in ex.last_status


# ---------------------------------------------------------------------------
# v12 → v13 migration adds telemetry_enabled
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_v12_to_v13_migration_adds_telemetry_enabled():
    from custom_components.eeg_energy_optimizer import async_migrate_entry

    hass = MagicMock()

    # Capture what async_update_entry was called with
    captured: dict = {}

    def _update(entry, *, data=None, version=None):
        captured["data"] = data
        captured["version"] = version
        # Mutate entry so subsequent migration steps see the new state
        entry.data = data
        entry.version = version

    hass.config_entries.async_update_entry = MagicMock(side_effect=_update)

    entry = SimpleNamespace(version=12, data={"some": "value"})
    ok = await async_migrate_entry(hass, entry)
    assert ok is True
    # v13 invariant: telemetry_enabled muss False als sicherer Default gesetzt sein.
    assert entry.data.get(CONF_TELEMETRY_ENABLED) is False
    assert entry.version >= 13


# ---------------------------------------------------------------------------
# pv_peak_kwp im Profile-Payload
# ---------------------------------------------------------------------------
def test_resolve_pv_peak_kwp_reads_config_value():
    """Wenn ``CONF_PV_PEAK_KWP`` gesetzt ist, gibt der Resolver einen float
    zurück. Leer / fehlend / 0 / negativ → None."""
    from custom_components.eeg_energy_optimizer import _resolve_pv_peak_kwp

    assert _resolve_pv_peak_kwp({"pv_peak_kwp": 9.9}) == 9.9
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": "12.5"}) == 12.5
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": None}) is None
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": ""}) is None
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": 0}) is None
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": -1.0}) is None
    assert _resolve_pv_peak_kwp({"pv_peak_kwp": "abc"}) is None
    assert _resolve_pv_peak_kwp({}) is None


# ---------------------------------------------------------------------------
# Steuerungs-Kennung im Profil — das Backend wertet beide Varianten parallel
# aus, die produktive Integration sendet den Schlüssel nicht.
# ---------------------------------------------------------------------------
def test_profil_traegt_steuerungskennung():
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile
    from custom_components.eeg_energy_optimizer.const import TELEMETRY_STEUERUNG

    hass = MagicMock()
    hass.config = SimpleNamespace(country="AT")
    entry = SimpleNamespace(data={CONF_INVERTER_TYPE: "huawei_sun2000"},
                            options={}, created_at=None)

    profile = _build_telemetry_profile(hass, entry, identity_registered_at=None)
    assert profile["settings"]["steuerung"] == TELEMETRY_STEUERUNG == "fahrplan"


def test_profil_whitelist_laesst_fahrplan_parameter_durch():
    """Die Zielfunktion des Fahrplans muss im Profil ankommen.

    Ohne Tarife sieht das Backend das Ergebnis einer Optimierung, deren
    Zielfunktion es nicht kennt. Sensor-Entitäten dürfen weiterhin nicht
    durchkommen.
    """
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile

    hass = MagicMock()
    hass.config = SimpleNamespace(country="AT")
    entry = SimpleNamespace(
        data={
            CONF_INVERTER_TYPE: "huawei_sun2000",
            "schedule_feedin_source": "oemag",
            "schedule_feedin_price": 0.082,
            "schedule_consumption_price": 0.25,
            "schedule_grid_fee": 0.03,
            "schedule_battery_cost": 0.05,
            "schedule_night_start": "22:00",
            "schedule_night_end": "06:00",
            "schedule_ac_limit_kw": 8.8,
            "grid_export_limit_kw": 4.0,
            "spot_feedin_fee_pct": 19,
            "awattar_sunny_vertrag": "alt",
            "eeg_demand_source": "quote",
            # Darf NICHT gesendet werden:
            "battery_soc_sensor": "sensor.geheim",
            "modbus_host": "192.168.1.50",
            # Wirkt nicht mehr, verschiebt nur eine Diagrammlinie:
            "discharge_a_start_time": "20:00",
        },
        options={},
        created_at=None,
    )

    settings = _build_telemetry_profile(
        hass, entry, identity_registered_at=None
    )["settings"]

    for key in (
        "schedule_feedin_source", "schedule_feedin_price",
        "schedule_consumption_price", "schedule_grid_fee",
        "schedule_battery_cost", "schedule_night_start",
        "schedule_night_end", "schedule_ac_limit_kw", "grid_export_limit_kw",
        "spot_feedin_fee_pct", "awattar_sunny_vertrag", "eeg_demand_source",
    ):
        assert key in settings, f"{key} fehlt im Profil"
    assert settings["schedule_feedin_price"] == 0.082
    for key in ("battery_soc_sensor", "modbus_host", "discharge_a_start_time"):
        assert key not in settings


def test_profile_setzt_den_bezugspreis_aus_den_teilen_zusammen():
    """Seit v28 liegt der Bezugspreis als Arbeitspreis + Netzgebühr in der
    Konfiguration. Das Backend bekommt weiter den Gesamtpreis — und die
    Teile samt Haken für die zeitvariablen Sätze dazu."""
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile

    hass = MagicMock()
    hass.config = SimpleNamespace(country="AT")
    entry = SimpleNamespace(
        data={
            CONF_INVERTER_TYPE: "huawei_sun2000",
            "schedule_energy_price": 0.19,
            "schedule_netzbereich": "manual",
            "schedule_network_fee": 0.06,
            "schedule_snap_enabled": True,
        },
        options={},
        created_at=None,
    )

    settings = _build_telemetry_profile(
        hass, entry, identity_registered_at=None
    )["settings"]

    # Netzgebühr = Handeingabe + die bundesweiten kWh-Abgaben (2026)
    assert settings["schedule_consumption_price"] == pytest.approx(
        0.25 + (0.1 + 0.62) * 1.2 / 100
    )
    assert settings["schedule_energy_price"] == 0.19
    # Gemeldet wird die ganze Netzgebühr, mit der auch gerechnet wird:
    # Handeingabe plus die bundesweiten kWh-Abgaben.
    assert settings["schedule_network_fee"] == pytest.approx(
        0.06 + (0.1 + 0.62) * 1.2 / 100
    )
    assert settings["schedule_netzbereich"] == "manual"
    assert settings["schedule_snap_enabled"] is True


def test_profile_nimmt_die_netzgebuehr_des_netzbereichs():
    """Mit gewähltem Netzbereich kommt die Netzgebühr aus der Verordnung —
    der Gesamtpreis im Profil muss sie enthalten, sonst passt die gemeldete
    Zielfunktion nicht zu dem, was der Fahrplan gerechnet hat."""
    from custom_components.eeg_energy_optimizer import _build_telemetry_profile
    from custom_components.eeg_energy_optimizer.netzentgelt import SNAPSHOT

    netz_wien = SNAPSHOT.tarife["wien"].ap * 1.2 / 100
    hass = MagicMock()
    hass.config = SimpleNamespace(country="AT")
    entry = SimpleNamespace(
        data={
            CONF_INVERTER_TYPE: "fronius_gen24",
            "schedule_energy_price": 0.19,
            "schedule_netzbereich": "wien",
        },
        options={},
        created_at=None,
    )

    settings = _build_telemetry_profile(
        hass, entry, identity_registered_at=None
    )["settings"]

    assert settings["schedule_consumption_price"] == pytest.approx(
        0.19 + netz_wien + (0.700 + 0.1 + 0.62) * 1.2 / 100, abs=1e-5
    )
    assert settings["schedule_network_fee"] == pytest.approx(
        netz_wien + (0.700 + 0.1 + 0.62) * 1.2 / 100, abs=1e-5
    )


# ---------------------------------------------------------------------------
# _snapshot_state — Zustandskennung aus den Maschinenfeldern des Executors
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "status,erwartet",
    [
        # Reihenfolge: spezifisch vor allgemein.
        ({"supported": False, "active_kind": "discharge"}, "unsupported"),
        ({"emergency_blocked_slot": "2026-08-27T21:00", "active_kind": "discharge"},
         "emergency"),
        ({"failsafe_released": True, "active_kind": "charge_limit"}, "failsafe"),
        ({"active_kind": "charge_limit"}, "charge_limit"),
        ({"active_kind": "discharge"}, "discharge"),
        ({"active_kind": "release"}, "release"),
        ({"active_kind": None}, "normal"),
        ({}, "normal"),
        # supported=True darf nicht als "unsupported" gelesen werden.
        ({"supported": True}, "normal"),
    ],
)
def test_snapshot_state_reihenfolge(status, erwartet):
    from custom_components.eeg_energy_optimizer import _snapshot_state

    assert _snapshot_state(status) == erwartet


# ---------------------------------------------------------------------------
# _build_snapshot_payload — Schema unverändert gegenüber types.ts
# ---------------------------------------------------------------------------
def _snapshot_hass(werte: dict):
    """hass-Mock, dessen states.get die übergebenen Rohwerte liefert."""
    def _state(value):
        st = MagicMock()
        st.state = value
        st.attributes = {"unit_of_measurement": "kW"}
        return st

    states = {eid: _state(v) for eid, v in werte.items()}
    hass = MagicMock()
    hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
    return hass


_SNAPSHOT_CONFIG = {
    CONF_INVERTER_TYPE: "huawei_sun2000",
    "pv_power_sensor": "sensor.pv",
    "battery_power_sensor": "sensor.bat",
    "grid_power_sensor": "sensor.grid",
}


def test_snapshot_payload_schema_und_werte():
    from custom_components.eeg_energy_optimizer import _build_snapshot_payload

    hass = _snapshot_hass({
        "sensor.pv": "5.0",
        "sensor.bat": "2.0",     # positiv = laden (Huawei)
        "sensor.grid": "1.0",    # positiv = Einspeisung (Huawei)
    })
    now = datetime(2026, 8, 27, 18, 30, tzinfo=timezone.utc)

    payload = _build_snapshot_payload(
        hass, _SNAPSHOT_CONFIG,
        {"min_soc_pct": 10.0},
        {"active_kind": "charge_limit", "supported": True},
        "ein", 64.4, now,
    )

    # Genau die Felder aus types.ts SnapshotPayload — nicht mehr, nicht weniger.
    assert set(payload) == {
        "ts", "state", "mode", "soc_pct", "pv_now_kw", "consumption_now_kw",
        "grid_now_kw", "battery_now_kw", "min_soc_dyn", "hysteresis",
    }
    assert payload["ts"] == "2026-08-27T18:30:00+00:00"
    assert payload["state"] == "charge_limit"
    assert payload["mode"] == "ein"
    assert payload["soc_pct"] == 64        # ganzzahlig, wie die Spalte
    assert payload["pv_now_kw"] == 5.0
    assert payload["battery_now_kw"] == 2.0
    assert payload["grid_now_kw"] == 1.0
    assert payload["consumption_now_kw"] == 2.0   # 5 − 2 − 1
    assert payload["min_soc_dyn"] == 10
    assert payload["hysteresis"] is None          # der Fahrplan hat keine


def test_snapshot_payload_unlesbare_sensoren_werden_none_nicht_null():
    """Ein fehlender Sensor ist keine 0 kW — sonst rechnet die Auswertung falsch."""
    from custom_components.eeg_energy_optimizer import _build_snapshot_payload

    hass = _snapshot_hass({})
    payload = _build_snapshot_payload(
        hass, _SNAPSHOT_CONFIG, None, {}, "test", None,
        datetime(2026, 8, 27, 3, 0, tzinfo=timezone.utc),
    )
    assert payload["battery_now_kw"] is None
    assert payload["grid_now_kw"] is None
    assert payload["consumption_now_kw"] is None
    assert payload["soc_pct"] is None
    assert payload["min_soc_dyn"] is None      # ohne Plan kein Mindestwert
    assert payload["state"] == "normal"
    assert payload["mode"] == "test"


def test_snapshot_min_soc_kommt_aus_dem_plan_nicht_aus_der_konfiguration():
    """Gerechnet wird mit dem gekappten Wert — der steht nur im Ergebnis."""
    from custom_components.eeg_energy_optimizer import _build_snapshot_payload

    hass = _snapshot_hass({})
    config = dict(_SNAPSHOT_CONFIG, schedule_min_soc_pct=90)  # ungekappt
    payload = _build_snapshot_payload(
        hass, config, {"min_soc_pct": 30.0}, {}, "ein", 50,
        datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc),
    )
    assert payload["min_soc_dyn"] == 30


# ---------------------------------------------------------------------------
# _check_schedule_health — Störungsbilder des Fahrplans
# ---------------------------------------------------------------------------
def _sammler():
    """Melder-Ersatz: sammelt die Aufrufe, statt sie zu senden."""
    calls = []

    def emit(**kwargs):
        calls.append(kwargs)

    return calls, emit


def test_schedule_health_meldet_solver_fehler_nur_gekuerzt():
    from custom_components.eeg_energy_optimizer import _check_schedule_health
    from custom_components.eeg_energy_optimizer.const import (
        FAILURE_PERSISTENT_DEDUP_WINDOW_S,
    )

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "ValueError: /config/eeg_optimizer_plaene/2026-08-27.json fehlt"},
        {"supported": True}, MODE_EIN, {CONF_INVERTER_TYPE: "huawei_sun2000"},
        {}, emit,
    )
    assert len(calls) == 1
    meldung = calls[0]
    assert meldung["category"] == "schedule_solver"
    assert meldung["message_hash"] == "ValueError"
    # Der Pfad darf das Gerät nicht verlassen.
    assert "/config/" not in str(meldung["context"])
    assert meldung["dedup_window_s"] == FAILURE_PERSISTENT_DEDUP_WINDOW_S


def test_schedule_health_eigener_klartext_bleibt_lesbar():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "Verbrauchsprofil noch nicht geladen"},
        {"supported": True}, MODE_EIN, {}, {}, emit,
    )
    assert calls[0]["context"]["grund"] == "Verbrauchsprofil noch nicht geladen"


def test_schedule_health_erholung_loescht_den_dedup_schluessel():
    """Nach einem geglückten Lauf meldet der nächste Fehler sofort wieder."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    dedup = {("schedule_solver", "ValueError"): datetime.now(timezone.utc),
             ("sensor_unavailable", "pv_power"): datetime.now(timezone.utc)}
    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None, "available": True}, {"supported": True},
        MODE_EIN, {}, dedup, emit,
    )
    assert ("schedule_solver", "ValueError") not in dedup
    # Fremde Kategorien bleiben unberührt.
    assert ("sensor_unavailable", "pv_power") in dedup
    assert calls == []


def test_schedule_health_nicht_gesteuerter_treiber_stoppt_folgepruefungen():
    """Ohne Steuerung sagen Failsafe und Not-Aus nichts — nur eine Meldung."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": False, "failsafe_released": True,
         "emergency_blocked_slot": "2026-08-27T21:00"},
        MODE_EIN, {CONF_INVERTER_TYPE: "sma_smart_energy"}, {}, emit,
    )
    assert [c["category"] for c in calls] == ["inverter_unsupported"]
    assert calls[0]["message_hash"] == "sma_smart_energy"


def test_schedule_health_meldet_veralteten_plan_und_not_aus():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None, "last_run": "2026-08-27T20:00:00+02:00"},
        {"supported": True, "failsafe_released": True,
         "emergency_blocked_slot": "2026-08-27T21:00", "emergency_runs": 3},
        MODE_EIN, {}, {}, emit,
    )
    kategorien = [c["category"] for c in calls]
    assert kategorien == ["schedule_stale", "guard_emergency"]
    assert calls[0]["context"]["last_run"] == "2026-08-27T20:00:00+02:00"
    assert calls[1]["message_hash"] == "2026-08-27T21:00"
    assert calls[1]["context"]["emergency_runs"] == 3


def test_schedule_health_failsafe_erholung_loescht_schluessel():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    dedup = {("schedule_stale", "failsafe_released"): datetime.now(timezone.utc)}
    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None}, {"supported": True, "failsafe_released": False},
        MODE_EIN, {}, dedup, emit,
    )
    assert dedup == {}
    assert calls == []


@pytest.mark.parametrize("modus", ["MODE_AUS", "MODE_TEST"])
def test_schedule_health_im_anzeige_modus_nur_der_solver(modus):
    """Im Modus Aus (und dem alten „Test“) sind nicht gesteuerter Treiber,
    Failsafe und Not-Aus kein Problem — ein Plan, der sich nicht rechnen
    lässt, aber schon: Ohne Plan geht die Anlage nie auf Ein (Fronius,
    33 kWh an 5 kW, 29.11.2026 — keine einzige Meldung)."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health
    from custom_components.eeg_energy_optimizer import const

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "ValueError: Variable 'battery_high2_p_0' hat lb=0 > ub=-0.414486"},
        {"supported": False, "failsafe_released": True,
         "emergency_blocked_slot": "x"},
        getattr(const, modus), {}, {}, emit,
    )
    assert [c["category"] for c in calls] == ["schedule_solver"]
    assert calls[0]["message_hash"] == "ValueError"
    assert calls[0]["context"] == {"grund": "ValueError", "modus": "aus"}


def test_schedule_health_im_anzeige_modus_ohne_fehler_still():
    """Ohne Solver-Fehler bleibt der Modus Aus ganz still und löscht den
    Dedup-Schlüssel — ein späterer Fehler meldet sich sofort."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    dedup = {("schedule_solver", "ValueError"): datetime.now(timezone.utc)}
    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": False, "failsafe_released": True,
         "emergency_blocked_slot": "x"},
        MODE_AUS, {}, dedup, emit,
    )
    assert calls == []
    assert ("schedule_solver", "ValueError") not in dedup


def test_schedule_health_modus_ein_im_kontext():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "ValueError: kaputt"}, {"supported": True},
        MODE_EIN, {}, {}, emit,
    )
    assert calls[0]["context"]["modus"] == "ein"


# ---------------------------------------------------------------------------
# Dedup zählt, was es verschluckt
# ---------------------------------------------------------------------------
#
# Eine Meldung pro Fenster hält das Log sauber, macht die Telemetrie aber
# irreführend: Ein Dauerfehler sieht aus wie ein Ausrutscher. In Grünbach
# standen fünf Meldungen für 1258 Fehlversuche (21.09.2026).


def test_dedup_meldet_den_ersten_und_zaehlt_die_folgenden():
    from custom_components.eeg_energy_optimizer import _dedup_pruefen

    dedup, unterdrueckt = {}, {}
    key = ("inverter_write", "executor_discharge")
    t0 = datetime.now(timezone.utc)

    senden, verschluckt = _dedup_pruefen(dedup, unterdrueckt, key, t0, 3600)
    assert (senden, verschluckt) == (True, 0)

    # Neun weitere im selben Fenster — alle unterdrückt, alle gezählt.
    for i in range(1, 10):
        senden, verschluckt = _dedup_pruefen(
            dedup, unterdrueckt, key, t0 + timedelta(seconds=30 * i), 3600
        )
        assert (senden, verschluckt) == (False, 0)
    assert unterdrueckt[key] == 9

    # Nach Ablauf des Fensters kommt die Meldung mit der Zahl durch.
    senden, verschluckt = _dedup_pruefen(
        dedup, unterdrueckt, key, t0 + timedelta(seconds=3601), 3600
    )
    assert (senden, verschluckt) == (True, 9)
    assert key not in unterdrueckt, "Zähler startet für das neue Fenster bei null"


def test_dedup_haelt_kennungen_auseinander():
    """Zwei Ursachen derselben Aktion dürfen sich nicht gegenseitig
    wegdeduplizieren — genau daran scheiterte die Ursachensuche."""
    from custom_components.eeg_energy_optimizer import _dedup_pruefen

    dedup, unterdrueckt = {}, {}
    t0 = datetime.now(timezone.utc)
    inwrte = ("inverter_write", "executor_discharge: InWRte: Illegal Data Value")
    timeout = ("inverter_write", "executor_discharge: Verbindungsfehler")

    assert _dedup_pruefen(dedup, unterdrueckt, inwrte, t0, 3600)[0] is True
    assert _dedup_pruefen(dedup, unterdrueckt, timeout, t0, 3600)[0] is True
    assert _dedup_pruefen(dedup, unterdrueckt, inwrte, t0, 3600)[0] is False


def test_dedup_zaehlt_ohne_vorkommen_keine_unterdrueckung():
    """Ein einzelner Fehler je Fenster meldet keine Unterdrückungen — der
    Kontext bleibt dann frei von einer Null, die nichts aussagt."""
    from custom_components.eeg_energy_optimizer import _dedup_pruefen

    dedup, unterdrueckt = {}, {}
    key = ("schedule_solver", "RuntimeError")
    t0 = datetime.now(timezone.utc)

    assert _dedup_pruefen(dedup, unterdrueckt, key, t0, 3600) == (True, 0)
    assert _dedup_pruefen(
        dedup, unterdrueckt, key, t0 + timedelta(seconds=3601), 3600
    ) == (True, 0)
    assert unterdrueckt == {}


# ---------------------------------------------------------------------------
# Snapshot-Raster: Versatz gegen den Steuerbefehl
# ---------------------------------------------------------------------------
#
# Die Momentaufnahme entsteht im Guard-Lauf NACH dem Steuerbefehl. Ohne
# Versatz fiel sie in denselben Lauf, in dem der Executor zum Slotwechsel
# schreibt — und maß den Aussetzer, den dieser Befehl am Wechselrichter
# auslöst. Bei Weismann stand der Netzzähler am 21.09.2026 in 9 von 10
# Halbstunden zum Rasterbeginn bei ~0 W, während das Fenstermittel
# 271–661 W betrug.


def _ts(stunde, minute):
    return datetime(2026, 9, 22, stunde, minute, tzinfo=timezone.utc)


def test_snapshot_nicht_im_lauf_des_steuerbefehls():
    """Die ersten Minuten eines Rasters bleiben frei — dort schreibt der
    Executor zum Slotwechsel."""
    from custom_components.eeg_energy_optimizer import _snapshot_slot_faellig
    from custom_components.eeg_energy_optimizer.const import (
        TELEMETRY_SNAPSHOT_OFFSET_MIN,
    )

    for minute in range(TELEMETRY_SNAPSHOT_OFFSET_MIN):
        assert _snapshot_slot_faellig(_ts(10, minute), None) is None, minute
        assert _snapshot_slot_faellig(_ts(10, 30 + minute), None) is None, minute


def test_snapshot_faellt_im_ersten_lauf_nach_dem_versatz():
    from custom_components.eeg_energy_optimizer import _snapshot_slot_faellig
    from custom_components.eeg_energy_optimizer.const import (
        TELEMETRY_SNAPSHOT_OFFSET_MIN,
    )

    slot = _snapshot_slot_faellig(_ts(10, TELEMETRY_SNAPSHOT_OFFSET_MIN), None)
    assert slot == 20, "10:00-Raster = Stunde 10 × 2"
    assert _snapshot_slot_faellig(_ts(10, 30 + TELEMETRY_SNAPSHOT_OFFSET_MIN), None) == 21


def test_snapshot_nur_einmal_je_raster():
    """Der Guard-Takt kommt alle 30 s — abgelegt wird trotzdem nur eine."""
    from custom_components.eeg_energy_optimizer import _snapshot_slot_faellig

    slot = _snapshot_slot_faellig(_ts(10, 5), None)
    assert slot == 20
    for minute in range(5, 30):
        assert _snapshot_slot_faellig(_ts(10, minute), slot) is None
    assert _snapshot_slot_faellig(_ts(10, 35), slot) == 21


def test_snapshot_versatz_kostet_keine_aufnahme():
    """Über einen ganzen Tag entstehen weiterhin 48 Aufnahmen, nur später."""
    from custom_components.eeg_energy_optimizer import _snapshot_slot_faellig

    letzter, slots, minuten = None, [], set()
    # Guard-Takt: alle 30 s, hier in Minutenschritten ausreichend abgebildet.
    for stunde in range(24):
        for minute in range(60):
            slot = _snapshot_slot_faellig(_ts(stunde, minute), letzter)
            if slot is not None:
                slots.append(slot)
                minuten.add(minute)
                letzter = slot
    assert len(slots) == 48
    assert len(set(slots)) == 48, "jeder Halbstundenslot genau einmal"
    assert minuten == {3, 33}, "und immer mit demselben Versatz"


def test_snapshot_nach_neustart_mitten_im_raster():
    """Startet die Integration spät im Raster, wird sofort abgelegt statt
    eine halbe Stunde zu warten."""
    from custom_components.eeg_energy_optimizer import _snapshot_slot_faellig

    assert _snapshot_slot_faellig(_ts(10, 25), None) == 20


def test_schedule_health_behaelt_den_solver_status():
    """Der Name der Ausnahme allein erklärt einen Solver-Ausfall nicht.

    ``RuntimeError`` deckt infeasible, unbounded und ein Zeitlimit gleich-
    ermaßen ab — drei Ursachen ohne Zusammenhang. Am 22.09.2026 stand in der
    Telemetrie einer stundenlang ungesteuerten Anlage nur das Wort
    ``RuntimeError``, und erst das Nachstellen des Modells zeigte, dass die
    Notstrom-Reserve Unerfüllbares verlangte. Der Status ist ein festes Wort
    aus HiGHS und enthält nichts, was das Gerät nicht verlassen dürfte.
    """
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "RuntimeError: Optimierung ohne Lösung — Solver-Status: infeasible"},
        {"supported": True}, MODE_EIN, {CONF_INVERTER_TYPE: "kostal_plenticore"},
        {}, emit,
    )
    assert len(calls) == 1
    assert calls[0]["message_hash"] == "RuntimeError: infeasible"
    assert calls[0]["context"]["grund"] == "RuntimeError: infeasible"


def test_schedule_health_trennt_die_solver_status_voneinander():
    """Zwei Status müssen zwei Meldungen sein, nicht eine.

    Sie teilen sich sonst einen ``message_hash`` und damit das Dedup-Fenster
    — die zweite Ursache verschwände hinter der ersten.
    """
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    hashes = set()
    for status in ("infeasible", "unbounded", "time_limit"):
        calls, emit = _sammler()
        _check_schedule_health(
            {"error": f"RuntimeError: Optimierung ohne Lösung — Solver-Status: {status}"},
            {"supported": True}, MODE_EIN, {CONF_INVERTER_TYPE: "kostal_plenticore"},
            {}, emit,
        )
        hashes.add(calls[0]["message_hash"])
    assert len(hashes) == 3


def test_schedule_health_fremde_ausnahme_bleibt_gekuerzt():
    """Ohne Solver-Status bleibt es beim Namen — der Rest kann ein Pfad sein."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": "OSError: [Errno 2] /config/geheim/pfad.json"},
        {"supported": True}, MODE_EIN, {CONF_INVERTER_TYPE: "kostal_plenticore"},
        {}, emit,
    )
    assert calls[0]["message_hash"] == "OSError"
    assert "/config/" not in str(calls[0]["context"])


# ---------------------------------------------------------------------------
# Schonfrist nach dem Start
# ---------------------------------------------------------------------------
#
# Jedes Update meldete auf halber Flotte "Batterie-Ladestand oder -Kapazität
# unbekannt" (Huawei) bzw. eine gescheiterte Startfreigabe (SolaX) — die
# Quell-Integration war nur noch nicht so weit (27.–29.09.2026).


def test_schonfrist_verschluckt_startfehler_von_planlauf_und_schreibvorgang():
    from custom_components.eeg_energy_optimizer import _in_start_schonfrist

    start = datetime(2026, 9, 29, 13, 25, tzinfo=timezone.utc)
    for kategorie in ("schedule_solver", "inverter_write"):
        assert _in_start_schonfrist(kategorie, start, start + timedelta(seconds=40))
        assert _in_start_schonfrist(kategorie, start, start + timedelta(seconds=299))
        # Besteht der Fehler danach noch, ist er echt.
        assert not _in_start_schonfrist(kategorie, start, start + timedelta(seconds=300))


def test_schonfrist_gilt_nicht_fuer_andere_kategorien_und_ohne_startzeit():
    from custom_components.eeg_energy_optimizer import _in_start_schonfrist

    start = datetime(2026, 9, 29, 13, 25, tzinfo=timezone.utc)
    jetzt = start + timedelta(seconds=10)
    for kategorie in ("sensor_unavailable", "schedule_stale", "guard_emergency"):
        assert not _in_start_schonfrist(kategorie, start, jetzt)
    assert not _in_start_schonfrist("schedule_solver", None, jetzt)
    # Zeitsprung rückwärts: keine Frist, lieber melden.
    assert not _in_start_schonfrist("schedule_solver", start, start - timedelta(seconds=5))


def test_snapshot_queue_sichern_schreibt_eine_kopie():
    """Die Warteschlange geht als Kopie in den Store — ein späteres Anhängen
    darf den geschriebenen Stand nicht mehr verändern."""
    from custom_components.eeg_energy_optimizer import _snapshot_queue_sichern

    gespeichert = []

    class _Store:
        async def async_save(self, inhalt):
            gespeichert.append(inhalt)

    tasks = []
    hass = SimpleNamespace(async_create_task=lambda coro: tasks.append(coro))
    queue = [{"ts": "a"}]
    data = {"telemetry_snapshot_store": _Store(), "telemetry_snapshot_queue": queue}

    _snapshot_queue_sichern(hass, data)
    queue.append({"ts": "b"})

    import asyncio
    asyncio.run(tasks[0])
    assert gespeichert == [{"queue": [{"ts": "a"}]}]


def test_snapshot_queue_sichern_ohne_store_ist_ein_no_op():
    from custom_components.eeg_energy_optimizer import _snapshot_queue_sichern

    hass = SimpleNamespace(async_create_task=MagicMock())
    _snapshot_queue_sichern(hass, {"telemetry_snapshot_queue": [{"ts": "a"}]})
    hass.async_create_task.assert_not_called()



# ---------------------------------------------------------------------------
# Wirkungslose Befehle und Spitzenkappung
# ---------------------------------------------------------------------------
def test_schedule_health_meldet_wirkungslose_entladung_und_netzladung():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": True, "wirkung_wirkungslos": True, "netzladung_wirkungslos": True,
         "written_discharge_kw": 1.2, "written_grid_charge_kw": 3.0,
         "netzladung_ist_kw": 0.1, "written_target_soc": 80.0,
         "plan_action": {"slot": "2026-11-01T02:00:00+01:00"}},
        MODE_EIN, {CONF_INVERTER_TYPE: "fronius_gen24"}, {}, emit,
    )
    hashes = {(c["category"], c["message_hash"]) for c in calls}
    assert ("guard_wirkung", "entladung") in hashes
    assert ("guard_wirkung", "netzladung") in hashes
    netz = next(c for c in calls if c["message_hash"] == "netzladung")
    assert netz["context"]["soll_kw"] == 3.0
    assert netz["context"]["ist_kw"] == 0.1
    assert netz["context"]["inverter_type"] == "fronius_gen24"


def test_schedule_health_meldet_wirkungslosen_entladedeckel():
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": True, "deckel_wirkungslos": True, "written_entladedeckel_kw": 0.0,
         "deckel_ist_kw": 2.0, "plan_action": {"slot": "2026-11-01T02:00:00+01:00"}},
        MODE_EIN, {CONF_INVERTER_TYPE: "kostal_plenticore"}, {}, emit,
    )
    [m] = calls
    assert (m["category"], m["message_hash"]) == ("guard_wirkung", "deckel")
    assert m["context"]["deckel_kw"] == 0.0
    assert m["context"]["ist_kw"] == 2.0
    assert m["context"]["inverter_type"] == "kostal_plenticore"


def test_schedule_health_meldet_stehende_batterie_trotz_deckel():
    """Gegenrichtung mit eigener Kennung — sonst verschluckte das Dedup der
    einen Richtung die andere."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": True, "deckel_wirkungslos": True, "deckel_richtung": "steht",
         "written_entladedeckel_kw": 1.2, "deckel_ist_kw": 0.0, "plan_action": {}},
        MODE_EIN, {CONF_INVERTER_TYPE: "sigenergy"}, {}, emit,
    )
    [m] = calls
    assert (m["category"], m["message_hash"]) == ("guard_wirkung", "deckel_steht")
    assert m["context"]["richtung"] == "steht"
    assert m["context"]["deckel_kw"] == 1.2



def test_schedule_health_meldet_fremden_entladedeckel():
    """EWA-HAG-0002: 500 W „Max. Wechselrichterleistung", nicht von uns."""
    from custom_components.eeg_energy_optimizer import _check_schedule_health

    calls, emit = _sammler()
    _check_schedule_health(
        {"error": None},
        {"supported": True, "deckel_fremd_w": 500, "plan_action": {}},
        MODE_EIN, {CONF_INVERTER_TYPE: "victron"}, {}, emit,
    )
    [m] = calls
    assert (m["category"], m["message_hash"]) == ("guard_wirkung", "deckel_fremd")
    assert m["context"]["geraet_w"] == 500

def _spitze(monat, kw):
    return SimpleNamespace(monat=monat, spitze={"kw": kw, "start": "2026-11-01T06:30:00+00:00"})


KAPPUNG_AN = {"spitzenkappung_enabled": True, "spitzenkappung_grenze_kw": 3.5,
              CONF_INVERTER_TYPE: "huawei_sun2000"}


def test_kappung_beim_start_nur_merken():
    from custom_components.eeg_energy_optimizer import _check_spitzenkappung_health

    calls, emit = _sammler()
    merker = {}
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 4.24), None, merker, 13.0, emit)
    assert calls == []
    assert merker == {"monat": "2026-11", "kw": 4.24, "gemeldet_kw": 4.24}


def test_kappung_spitze_im_modus_aus_wird_nicht_gemeldet():
    """Grünbach 08.11.2026: Optimierung Aus, 16,2 kW absichtlich ausgelöst,
    wieder Ein — der Telemetrie-Block läuft im Modus Aus nicht, der Merker
    hielt die 2,66 kW von davor und der erste Lauf in Ein meldete die
    Spitze. ``_abendladung_merker_ruhe`` leert ihn jetzt mit."""
    from custom_components.eeg_energy_optimizer import (
        _abendladung_merker_ruhe,
        _check_spitzenkappung_health,
    )

    calls, emit = _sammler()
    data = {"telemetry_spitze_merker": {}}
    merker = data["telemetry_spitze_merker"]
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 2.66), None, merker, 47.0, emit)
    _abendladung_merker_ruhe(data, MODE_EIN)
    assert merker  # im Modus Ein bleibt er
    _abendladung_merker_ruhe(data, MODE_AUS)
    assert merker == {}
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 16.2), None, merker, 47.0, emit)
    assert calls == []
    assert merker == {"monat": "2026-11", "kw": 16.2, "gemeldet_kw": 16.2}


def test_kappung_neue_spitze_ueber_der_grenze_wird_gemeldet():
    """01.11.2026: erste Novemberspitze 4,24 kW bei 3,5 kW Grenze, Batterie leer."""
    from custom_components.eeg_energy_optimizer import _check_spitzenkappung_health

    calls, emit = _sammler()
    merker = {"monat": "2026-10", "kw": 6.1}
    status = {"active_kind": "release",
              "spitzenkappung": {"aktiv": True, "reserve_pct": 1.0, "schwelle_pct": 14.0,
                                 "deckel_kw": 0.0, "grund": "Reserve halten"}}
    _check_spitzenkappung_health(
        status, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 4.24),
        {"abgeschaltet": [], "fehler": None}, merker, 13.0, emit,
    )
    assert len(calls) == 1
    m = calls[0]
    assert m["category"] == "peak_exceeded"
    assert m["context"]["kw"] == 4.24
    assert m["context"]["vorher_kw"] == 0.0  # neuer Monat zählt ab 0
    assert m["context"]["grenze_kw"] == 3.5
    assert m["context"]["soc"] == 13.0
    assert m["context"]["batterie"]["schwelle_pct"] == 14.0

    # Dieselbe Spitze noch einmal: nichts Neues.
    _check_spitzenkappung_health(status, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 4.24), None, merker, 13.0, emit)
    assert len(calls) == 1


def test_kappung_kleiner_anstieg_wird_nicht_wieder_gemeldet():
    """Kloibhofer 5,46 → 5,47 kW, EWA-HAG-0013 4,36 → 4,40 kW (08.12.2026):
    Über der Grenze kappt die Batterie auf die Monatsspitze, ein paar Watt
    mehr sagen nichts Neues. Erneut gemeldet erst ab
    ``PEAK_MELDUNG_ANSTIEG_KW`` über der zuletzt gemeldeten Spitze."""
    from custom_components.eeg_energy_optimizer import (
        PEAK_MELDUNG_ANSTIEG_KW,
        _check_spitzenkappung_health,
    )

    calls, emit = _sammler()
    merker = {"monat": "2026-11", "kw": 3.2}
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 3.6), None, merker, 20.0, emit)
    assert len(calls) == 1  # erstes Überschreiten der Grenze: immer
    for kw in (3.61, 3.7, 3.79):
        _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", kw), None, merker, 20.0, emit)
    assert len(calls) == 1
    assert merker["kw"] == 3.79  # gesehen wird jeder Anstieg
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN,
                                 _spitze("2026-11", 3.6 + PEAK_MELDUNG_ANSTIEG_KW), None, merker, 20.0, emit)
    assert len(calls) == 2
    assert calls[1]["context"]["vorher_kw"] == 3.79
    # Neuer Monat: das erste Überschreiten zählt wieder.
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-12", 3.55), None, merker, 20.0, emit)
    assert len(calls) == 3


def test_kappung_spitze_unter_der_grenze_und_pause_melden_nichts():
    from custom_components.eeg_energy_optimizer import _check_spitzenkappung_health

    calls, emit = _sammler()
    merker = {"monat": "2026-11", "kw": 2.0}
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 3.2), None, merker, 50.0, emit)
    assert calls == [] and merker["kw"] == 3.2
    # Pause: der Merker wird geleert, danach nur neu gemerkt.
    _check_spitzenkappung_health({"pause_bis": "2026-11-01T12:00"}, MODE_EIN, KAPPUNG_AN,
                                 _spitze("2026-11", 6.0), None, merker, 50.0, emit)
    assert calls == [] and merker == {}
    _check_spitzenkappung_health({}, MODE_EIN, KAPPUNG_AN, _spitze("2026-11", 6.0), None, merker, 50.0, emit)
    assert calls == []
    # Funktion aus: nie etwas.
    _check_spitzenkappung_health({}, MODE_EIN, {}, _spitze("2026-11", 9.0), None, merker, 50.0, emit)
    assert calls == []


def test_kappung_schaltfehler_ohne_entitaet():
    from custom_components.eeg_energy_optimizer import _check_spitzenkappung_health

    calls, emit = _sammler()
    _check_spitzenkappung_health(
        {}, MODE_EIN, KAPPUNG_AN, None,
        {"abgeschaltet": [], "fehler": "switch.wallbox_garage: Service not found",
         "fehler_art": "ServiceNotFound"},
        {}, None, emit,
    )
    assert calls[0]["category"] == "peak_switch"
    assert "switch." not in str(calls[0])
    assert calls[0]["context"]["grund"] == "ServiceNotFound"


def test_kappung_schaltfehler_ohne_fehlertext():
    """Der Ausnahmetext stammt von HA bzw. der fremden Integration und trägt
    oft Entity-ID oder Geräteadresse — er bleibt auf der Anlage, nur der
    Ausnahmetyp geht hinaus (Sicherheits-Review 12/2026, N2)."""
    from custom_components.eeg_energy_optimizer import _check_spitzenkappung_health

    calls, emit = _sammler()
    _check_spitzenkappung_health(
        {}, MODE_EIN, KAPPUNG_AN, None,
        {"abgeschaltet": [],
         "fehler": "switch.wallbox: Failed to connect to 192.168.1.40 (switch.wallbox_garage)",
         "fehler_art": "HomeAssistantError"},
        {}, None, emit,
    )
    text = str(calls[0])
    assert "192.168" not in text
    assert "switch." not in text
    assert calls[0]["context"]["grund"] == "HomeAssistantError"


# ---------------------------------------------------------------------------
# Mindestladung am Abend verfehlt
# ---------------------------------------------------------------------------

ABEND_TZ = timezone(timedelta(hours=1))


def _abend_plan(t="2026-11-02T14:00:00+01:00", ziel=40.0, geplant=40.0):
    return {"netzladen_abend": {"ziel_pct": ziel, "termine": [{"t": t, "geplant_pct": geplant}]}}


def test_abendladung_verfehlt_wird_einmal_gemeldet():
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    merker = {}
    vorher = datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ)
    _check_abendladung_health(_abend_plan(), MODE_EIN, {"inverter_type": "huawei_sun2000"},
                              20.0, merker, vorher, emit)
    assert calls == [] and merker["t"] == "2026-11-02T14:00:00+01:00"
    # Slot 14:00–14:15 vorbei, der Plan hat schon den nächsten Tag.
    danach = datetime(2026, 11, 2, 14, 16, tzinfo=ABEND_TZ)
    morgen = _abend_plan(t="2026-11-03T14:00:00+01:00")
    _check_abendladung_health(morgen, MODE_EIN, {"inverter_type": "huawei_sun2000"},
                              31.0, merker, danach, emit)
    assert len(calls) == 1
    m = calls[0]
    assert m["category"] == "abendladung" and m["message_hash"] == "verfehlt"
    assert m["context"]["ziel_pct"] == 40.0 and m["context"]["soc"] == 31.0
    assert m["context"]["geplant_pct"] == 40.0
    assert merker["t"] == "2026-11-03T14:00:00+01:00"
    # Derselbe Termin meldet nicht noch einmal.
    _check_abendladung_health(morgen, MODE_EIN, {}, 31.0, merker, danach, emit)
    assert len(calls) == 1


def test_abendladung_nennt_die_grenze_am_zaehler():
    """Wolfsteiner 03.11.2026: Haus 4,5 kW neben einer Spitzenkappung von
    5 kW — die Meldung sagt, dass die Grenze die Netzladung deckelte."""
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    merker = {}
    plan = _abend_plan()
    begrenzung = {"durch": "kappung", "grenze_kw": 5.0, "slots": 12, "von": 12,
                  "moeglich_kwh": 0.6}
    plan["netzladen_abend"]["termine"][0]["begrenzung"] = begrenzung
    _check_abendladung_health(plan, MODE_EIN, {}, 7.0, merker,
                              datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ), emit)
    _check_abendladung_health(plan, MODE_EIN, {}, 7.0, merker,
                              datetime(2026, 11, 2, 14, 16, tzinfo=ABEND_TZ), emit)
    assert calls[0]["context"]["begrenzung"] == begrenzung


def test_abendladung_knapp_darunter_oder_modus_aus_meldet_nichts():
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    vorher = datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ)
    danach = datetime(2026, 11, 2, 14, 16, tzinfo=ABEND_TZ)
    merker = {}
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker, vorher, emit)
    _check_abendladung_health({}, MODE_EIN, {}, 38.0, merker, danach, emit)  # 2 Punkte darunter
    assert calls == []
    merker = {}
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker, vorher, emit)
    _check_abendladung_health(_abend_plan(), MODE_AUS, {}, 10.0, merker, danach, emit)
    assert calls == [] and merker == {}


def test_abendladung_heutiger_termin_bleibt_wenn_der_plan_schon_morgen_nennt():
    """Endet die PV früher als prognostiziert, fällt der heutige Termin aus dem
    Plan, und der erste offene ist morgen. Der Merker sprang bisher dorthin —
    genau der Fehlerfall wurde nie geprüft."""
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    merker = {}
    vorher = datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ)
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker, vorher, emit)
    morgen = _abend_plan(t="2026-11-03T15:00:00+01:00")
    _check_abendladung_health(morgen, MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 13, 30, tzinfo=ABEND_TZ), emit)
    assert merker["t"] == "2026-11-02T14:00:00+01:00"
    # Derselbe Tag darf ihn verschieben (die PV-Zeit wandert mit der Prognose).
    spaeter = _abend_plan(t="2026-11-02T14:30:00+01:00")
    _check_abendladung_health(spaeter, MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 13, 45, tzinfo=ABEND_TZ), emit)
    assert merker["t"] == "2026-11-02T14:30:00+01:00"
    # Vorbei: geprüft, gemeldet, dann erst morgen.
    _check_abendladung_health(morgen, MODE_EIN, {}, 25.0, merker,
                              datetime(2026, 11, 2, 14, 46, tzinfo=ABEND_TZ), emit)
    assert [c["category"] for c in calls] == ["abendladung"]
    assert merker["t"] == "2026-11-03T15:00:00+01:00"


def test_abendladung_merker_wird_in_aus_und_pause_geleert():
    """Der Guard-Lauf ruft die Prüfung nur im Telemetrie-Block mit Modus ≠ Aus
    auf; ihr eigener Zweig für „nicht Ein" war dort tot. Ohne das Leeren
    außerhalb meldete der erste Lauf nach einer Pause über den Termin hinweg
    eine verfehlte Mindestladung, für die niemand zuständig war."""
    from custom_components.eeg_energy_optimizer import (
        _abendladung_merker_ruhe,
        _check_abendladung_health,
    )

    calls, emit = _sammler()
    data = {"telemetry_abend_merker": {}}
    merker = data["telemetry_abend_merker"]
    vorher = datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ)
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker, vorher, emit)
    _abendladung_merker_ruhe(data, MODE_EIN)
    assert merker  # im Modus Ein bleibt er
    _abendladung_merker_ruhe(data, MODE_AUS)  # Pause kommt als Aus an
    assert merker == {}
    danach = datetime(2026, 11, 2, 14, 16, tzinfo=ABEND_TZ)
    _check_abendladung_health({}, MODE_EIN, {}, 10.0, merker, danach, emit)
    assert calls == []
    _abendladung_merker_ruhe({}, MODE_AUS)  # ohne Merker kein Fehler


def test_abendladung_hoechstens_eine_meldung_je_tag():
    """Nach der Prüfung bekommt derselbe Tag einen späteren Termin (die
    Prognose verschiebt das PV-Ende): kein zweiter Merker, keine zweite
    Meldung — ``geprueft_datum``."""
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    merker = {}
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ), emit)
    spaeter = _abend_plan(t="2026-11-02T16:30:00+01:00")
    _check_abendladung_health(spaeter, MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 14, 16, tzinfo=ABEND_TZ), emit)
    assert len(calls) == 1
    assert merker.get("t") is None and merker["geprueft_datum"] == "2026-11-02"
    _check_abendladung_health(spaeter, MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 16, 50, tzinfo=ABEND_TZ), emit)
    assert len(calls) == 1
    # Auch ein Aus/Ein dazwischen öffnet den Tag nicht wieder.
    _check_abendladung_health(spaeter, MODE_AUS, {}, 20.0, merker,
                              datetime(2026, 11, 2, 15, 0, tzinfo=ABEND_TZ), emit)
    assert merker == {"geprueft_datum": "2026-11-02"}
    # Morgen wird wieder gemerkt.
    morgen = _abend_plan(t="2026-11-03T14:00:00+01:00")
    _check_abendladung_health(morgen, MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 17, 0, tzinfo=ABEND_TZ), emit)
    assert merker["t"] == "2026-11-03T14:00:00+01:00"


def test_abendladung_alter_merker_nach_telemetrie_pause_meldet_nicht():
    """Gemerkt um 13:00, dann lief die Prüfung nicht (Telemetrie aus) und kam
    erst um 18:00 zurück: Der Ladestand von 18:00 sagt nichts über 14:00."""
    from custom_components.eeg_energy_optimizer import _check_abendladung_health

    calls, emit = _sammler()
    merker = {}
    _check_abendladung_health(_abend_plan(), MODE_EIN, {}, 20.0, merker,
                              datetime(2026, 11, 2, 13, 0, tzinfo=ABEND_TZ), emit)
    _check_abendladung_health({}, MODE_EIN, {}, 10.0, merker,
                              datetime(2026, 11, 2, 18, 0, tzinfo=ABEND_TZ), emit)
    assert calls == []
    assert merker.get("t") is None
    assert "geprueft_datum" not in merker
