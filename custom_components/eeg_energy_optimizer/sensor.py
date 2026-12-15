"""Sensor platform for EEG Energy Optimizer.

Sensoren:
  1.   Verbrauchsprofil                    (slow, Stundenmittel je Wochentag)
  2-8. Tagesverbrauchsprognose heute..Tag 6 (fast)
  9.   Prognose bis Sonnenaufgang          (fast)
  10.  Batterie fehlende Energie           (fast)
  11.  PV-Prognose heute / 12. morgen      (fast)
  13.  Hausverbrauch / 14. PV-Leistung / 15. Netzleistung / 16. Batterieleistung
  17.  Fahrplan-Status                     (30-s-Guard-Lauf; unique_id des
       früheren Entscheidungs-Sensors, damit Entität + Historie bleiben)
  +    Fahrplan Batterieleistung / Netzleistung (Plan-Werte des laufenden Slots)
  +    Combined-Sensoren (Paar-Setups, Multi-Battery)
  +    Heizstab Leistung / Temperatur / Sollwert / Energie heute (nur mit
       konfiguriertem Heizstab; Push aus dem 10-s-Lesetakt des Controllers)
  +    Auto Status / Ladestand / Ladeleistung / Energie der Ladesitzung
       (nur mit konfigurierter Ambibox; Push aus deren Lesetakt)
  +    Netzbezug Viertelstunde / Bezugsspitze Monat (leistungsspitze.py;
       Push beim Abschluss jeder Viertelstunde)
"""

from __future__ import annotations

import re

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from .const import (
    CONF_BATTERY_POWER_CHARGE_SENSOR,
    CONF_BATTERY_POWER_DISCHARGE_SENSOR,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BATTERY_POWER_SENSOR_2,
    CONF_FORECAST_REMAINING_ENTITY,
    CONF_FORECAST_SOURCE,
    CONF_FORECAST_TOMORROW_ENTITY,
    CONF_GRID_POWER_EXPORT_SENSOR,
    CONF_GRID_POWER_IMPORT_SENSOR,
    CONF_GRID_POWER_SENSOR,
    CONF_INVERTER_TYPE,
    CONF_LOOKBACK_WEEKS,
    CONF_PV_POWER_SENSOR,
    CONF_PV_POWER_SENSOR_2,
    COMBINED_BATTERY_CAPACITY_SENSOR_ID,
    COMBINED_BATTERY_POWER_SENSOR_ID,
    COMBINED_BATTERY_SOC_SENSOR_ID,
    COMBINED_GRID_POWER_SENSOR_ID,
    CONSUMPTION_SENSOR,
    DEFAULT_LOOKBACK_WEEKS,
    DEFAULT_UPDATE_INTERVAL_FAST,
    DEFAULT_UPDATE_INTERVAL_SLOW,
    DOMAIN,
    FORECAST_SOURCE_EIGEN,
    FORECAST_SOURCE_SOLCAST,
    WEEKDAY_KEYS,
)
from .coordinator import ConsumptionCoordinator
from .forecast_provider import (
    EigenProvider,
    ForecastSolarProvider,
    SolcastProvider,
)

_LOGGER = logging.getLogger(__name__)

# So lange wartet das Setup auf das erste Verbrauchsprofil (siehe
# async_setup_entry), dann läuft das Laden im Hintergrund weiter.
ERSTLADEN_WARTEN_S = 8

# Timezone/time utilities - imported at module level for easy test patching
try:
    from homeassistant.util import dt as dt_util

    _now = dt_util.now
    _as_local = dt_util.as_local
except ImportError:
    _now = lambda: datetime.now(tz=timezone.utc)  # noqa: E731
    _as_local = lambda dt: dt  # noqa: E731

# HA imports guarded for test environment
try:
    from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
    from homeassistant.const import UnitOfEnergy, UnitOfPower
    from homeassistant.helpers.device_registry import DeviceEntryType
    from homeassistant.helpers.entity import DeviceInfo
    from homeassistant.helpers.event import async_track_time_interval
except ImportError:
    # Stubs for test environment without full HA
    class SensorEntity:  # type: ignore[no-redef]
        """Stub."""

        _attr_has_entity_name: bool = False
        _attr_name: str = ""
        _attr_unique_id: str = ""
        _attr_native_value: Any = None
        _attr_native_unit_of_measurement: str | None = None
        _attr_device_class: str | None = None
        _attr_icon: str | None = None
        _attr_suggested_display_precision: int | None = None
        _attr_device_info: Any = None
        _attr_extra_state_attributes: dict = {}

        @property
        def native_value(self) -> Any:
            return self._attr_native_value

        @property
        def native_unit_of_measurement(self) -> str | None:
            return self._attr_native_unit_of_measurement

        @property
        def extra_state_attributes(self) -> dict:
            return self._attr_extra_state_attributes

        async def async_update(self) -> None:
            pass

        def async_write_ha_state(self) -> None:
            pass

    class SensorDeviceClass:  # type: ignore[no-redef]
        ENERGY = "energy"
        POWER = "power"
        BATTERY = "battery"
        MONETARY = "monetary"

    class SensorStateClass:  # type: ignore[no-redef]
        MEASUREMENT = "measurement"
        TOTAL = "total"

    class UnitOfEnergy:  # type: ignore[no-redef]
        KILO_WATT_HOUR = "kWh"

    class UnitOfPower:  # type: ignore[no-redef]
        KILO_WATT = "kW"

    class DeviceEntryType:  # type: ignore[no-redef]
        SERVICE = "service"

    class DeviceInfo(dict):  # type: ignore[no-redef]
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)

    async_track_time_interval = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _read_float(hass: Any, entity_id: str) -> float | None:
    """Read a float value from an entity state.

    Returns None for missing, unavailable, unknown, or non-numeric states.
    """
    state = hass.states.get(entity_id)
    if state is None:
        return None
    if state.state in ("unknown", "unavailable", ""):
        return None
    try:
        return float(state.state)
    except (ValueError, TypeError):
        return None


def _read_power_kw(hass: Any, entity_id: str) -> float | None:
    """Read a power sensor value and normalize to kW.

    Thin wrapper über power_readings.read_power_kw — eine Quelle der Wahrheit
    für Unit-Erkennung (W/kW/MW + Aliase, case-insensitive). Ohne Altersgrenze:
    PV und Batterie stehen nachts legitim still (siehe power_readings._live_kw).
    """
    from .power_readings import read_power_kw
    return read_power_kw(hass, entity_id)


def _device_info(entry_id: str) -> DeviceInfo:
    """Return shared DeviceInfo for all sensors of this integration."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry_id)},
        name="EEG Energy Optimizer",
        manufacturer="Custom",
        model="EEG Energy Optimizer",
        entry_type=DeviceEntryType.SERVICE,
    )


# ---------------------------------------------------------------------------
# Sensor 1: Verbrauchsprofil (slow)
# ---------------------------------------------------------------------------


_ADRESSE_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?|\[[0-9a-fA-F:]+\](?::\d+)?|\b[\w.-]+:\d{2,5}\b")


def ohne_adresse(text: Any) -> Any:
    """Host/Port aus einer Fehlermeldung nehmen (sichtbar für jeden Benutzer)."""
    if not isinstance(text, str):
        return text
    return _ADRESSE_RE.sub("<Wallbox>", text)

class VerbrauchsprofilSensor(SensorEntity):
    """Exposes hourly averages per weekday as attributes for dashboard charts."""

    _attr_has_entity_name = True
    _attr_name = "Verbrauchsprofil"
    _attr_native_unit_of_measurement = "kWh"
    _attr_icon = "mdi:chart-bell-curve-cumulative"
    _attr_suggested_display_precision = 1

    def __init__(
        self, hass: Any, entry: Any, coordinator: ConsumptionCoordinator
    ) -> None:
        self.hass = hass
        self._coordinator = coordinator
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_verbrauchsprofil"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

        # Nacht-Beginn für die Tag/Nacht-Aufteilung im Dashboard-Diagramm.
        # Historisch der Slot-A-Start der alten Entladelogik; der Schlüssel
        # bleibt in entry.data erhalten (Rückwechsel-Garantie), gesteuert wird
        # damit nichts mehr. Default 20:00.
        a_start = entry.data.get("discharge_a_start_time", "20:00")
        try:
            self._discharge_start_h = int(a_start.split(":")[0])
        except (ValueError, AttributeError):
            self._discharge_start_h = 20

    @staticmethod
    def _calc_night_kwh(
        day_idx: int,
        hourly_avg: dict[str, dict[int, float]],
        start_h: int,
        end_decimal: float,
    ) -> float:
        """Sum kWh from hour `start_h` on day_idx to `end_decimal` on day_idx+1.

        Mirrors optimizer._gather_snapshot's overnight period:
        discharge_start (hour) on day X → sunrise+1h (decimal) on day X+1.
        """
        next_day = WEEKDAY_KEYS[(day_idx + 1) % 7]
        today = WEEKDAY_KEYS[day_idx]

        total = 0.0
        for h in range(start_h, 24):
            total += hourly_avg.get(today, {}).get(h, 0.0) / 1000.0

        full_end = int(end_decimal)
        for h in range(0, full_end):
            total += hourly_avg.get(next_day, {}).get(h, 0.0) / 1000.0

        fraction = end_decimal - full_end
        if fraction > 0 and full_end < 24:
            total += hourly_avg.get(next_day, {}).get(full_end, 0.0) / 1000.0 * fraction

        return total

    async def async_update(self) -> None:
        avg = self._coordinator.hourly_avg
        if not avg:
            return

        sunrise_hour = 6
        sunrise_minute = 0
        sunset_hour = 20
        try:
            sun_state = self.hass.states.get("sun.sun")
            if sun_state is not None:
                nr = sun_state.attributes.get("next_rising")
                ns = sun_state.attributes.get("next_setting")
                if nr:
                    sr = _as_local(datetime.fromisoformat(str(nr)))
                    sunrise_hour = sr.hour
                    sunrise_minute = sr.minute
                if ns:
                    sunset_hour = _as_local(datetime.fromisoformat(str(ns))).hour
        except Exception:
            pass

        # Night window mirrors optimizer: discharge_start_h → sunrise + 1h.
        # end_decimal can exceed 24 (e.g. sunrise 23:30 + 1h = 24.5) — clamp.
        night_end_decimal = sunrise_hour + sunrise_minute / 60.0 + 1.0
        if night_end_decimal > 24.0:
            night_end_decimal = 24.0

        attrs: dict[str, Any] = {}
        day_totals: list[float] = []

        for day_idx, day in enumerate(WEEKDAY_KEYS):
            hours_data = avg.get(day, {})
            watts = [round(hours_data.get(h, 0.0)) for h in range(24)]
            kwh = sum(w / 1000.0 for w in watts)
            nacht_kwh = self._calc_night_kwh(
                day_idx, avg, self._discharge_start_h, night_end_decimal
            )
            tag_kwh = max(kwh - nacht_kwh, 0.0)
            day_totals.append(kwh)

            attrs[f"{day}_watts"] = watts
            attrs[f"{day}_kwh"] = round(kwh, 1)
            attrs[f"{day}_tag_kwh"] = round(tag_kwh, 1)
            attrs[f"{day}_nacht_kwh"] = round(nacht_kwh, 1)

        # State: average daily total across all weekdays
        self._attr_native_value = round(sum(day_totals) / len(day_totals), 1) if day_totals else None

        attrs["stunden"] = [f"{h:02d}:00" for h in range(24)]
        attrs["sunrise_hour"] = sunrise_hour
        attrs["sunrise_minute"] = sunrise_minute
        attrs["sunset_hour"] = sunset_hour
        attrs["discharge_start_hour"] = self._discharge_start_h
        attrs["night_end_decimal"] = round(night_end_decimal, 2)
        attrs["grundlage"] = (
            f"Durchschnitt {self._coordinator.stats_count} Datenpunkte"
        )
        attrs["stats_count"] = self._coordinator.stats_count
        attrs["lookback_weeks"] = self._coordinator.lookback_weeks
        attrs["last_refresh"] = self._coordinator.last_update_iso
        attrs["last_duration_ms"] = self._coordinator.last_duration_ms
        self._attr_extra_state_attributes = attrs


# ---------------------------------------------------------------------------
# Sensors 2-8: Tagesverbrauchsprognose (fast) - 7 instances
# ---------------------------------------------------------------------------

class DailyForecastSensor(SensorEntity):
    """Daily consumption forecast sensor. 7 instances (day_offset 0-6)."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_icon = "mdi:lightning-bolt"
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        hass: Any,
        entry: Any,
        coordinator: ConsumptionCoordinator,
        day_offset: int,
    ) -> None:
        self.hass = hass
        self._coordinator = coordinator
        self._day_offset = day_offset

        if day_offset == 0:
            self._attr_name = "Tagesverbrauchsprognose heute"
            suffix = "tagesverbrauch_heute"
        elif day_offset == 1:
            self._attr_name = "Tagesverbrauchsprognose morgen"
            suffix = "tagesverbrauch_morgen"
        else:
            self._attr_name = f"Tagesverbrauchsprognose Tag {day_offset}"
            suffix = f"tagesverbrauch_tag_{day_offset}"

        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{suffix}"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        now = _now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)

        if self._day_offset == 0:
            # Today: remaining from now to end of day
            start = now
            end = midnight + timedelta(days=1)
        else:
            # Future days: full 24h
            target_date = now.date() + timedelta(days=self._day_offset)
            start = now.replace(
                year=target_date.year,
                month=target_date.month,
                day=target_date.day,
                hour=0, minute=0, second=0, microsecond=0,
            )
            end = start + timedelta(days=1)

        result = self._coordinator.calculate_period(start, end)
        self._attr_native_value = round(result["verbrauch_kwh"], 2)
        attrs = {"stunden": round(result["stunden"], 1)}

        if self._day_offset == 0:
            # Full day total (midnight to midnight) for dashboard chart
            full_day = self._coordinator.calculate_period(midnight, midnight + timedelta(days=1))
            attrs["tagesverbrauch_gesamt_kwh"] = round(full_day["verbrauch_kwh"], 2)

        self._attr_extra_state_attributes = attrs


# ---------------------------------------------------------------------------
# Sensor 9: Prognose bis Sonnenaufgang (fast)
# ---------------------------------------------------------------------------

class PVForecastTodaySensor(SensorEntity):
    """PV forecast remaining today from forecast provider."""

    _attr_has_entity_name = True
    _attr_name = "PV-Prognose heute"
    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_icon = "mdi:solar-power"
    _attr_suggested_display_precision = 1

    def __init__(self, hass: Any, entry: Any, provider: Any) -> None:
        self.hass = hass
        self._provider = provider
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_pv_prognose_heute"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        forecast = self._provider.get_forecast()
        self._attr_native_value = forecast.remaining_today_kwh
        # Eigene Berechnung: Solcast und Forecast.Solar haben eigene
        # Tagessensoren, aus denen das Panel das Wochendiagramm liest. Die
        # eigene Prognose hat keine — ihre Tagessummen und ihr Stand hängen
        # deshalb hier als Attribute, damit das Panel eine Stelle hat.
        tage = getattr(self._provider, "tage_kwh", None)
        if not callable(tage):
            return
        attrs: dict[str, Any] = {}
        werte = tage()
        if werte:
            attrs["heute_gesamt_kwh"] = werte[0]
            attrs["tage_kwh"] = werte
        status = getattr(self._provider, "status", None)
        if callable(status):
            stand = status() or {}
            attrs["quelle"] = stand.get("quelle")
            attrs["geholt"] = stand.get("geholt")
            attrs["alter_minuten"] = stand.get("alter_minuten")
            attrs["fehler"] = stand.get("fehler")
        self._attr_extra_state_attributes = attrs


# ---------------------------------------------------------------------------
# Sensor 12: PV-Prognose morgen (fast)
# ---------------------------------------------------------------------------

EIGENE_PROGNOSE_ARTEN = (
    "leistung", "rest_heute", "heute", "morgen",
    "tag_3", "tag_4", "tag_5", "tag_6", "tag_7",
)


class EigenePrognoseSensor(SensorEntity):
    """Die eigene PV-Prognose (pvprognose/) als Sensor — neun Stück.

    Dieselbe Form wie die Tagessensoren von Solcast (verbleibend heute,
    heute, morgen, Tag 3 bis 7, in kWh), dazu „Leistung" in kW für die
    laufende Viertelstunde — das Gegenstück zu „PV-Leistung". Angelegt,
    sobald die eigene Berechnung steuert oder als Vergleich mitläuft;
    damit liegen beide Prognosen im Recorder und lassen sich in jedem
    Diagramm übereinanderlegen.

    Die Sensoren sind nur Ausgabe: Fahrplan und Vergleich lesen direkt aus
    dem Provider, nicht über den Zustandsspeicher. Die Halbstundenreihe am
    Leistungssensor heißt bewusst NICHT ``detailedForecast`` — sonst sammelte
    die Solcast-Suche in schedule.py sie als Solcast-Werte ein — und wird
    nicht aufgezeichnet (sieben Tage Werte in jedem Zustandswechsel).
    """

    _attr_has_entity_name = True
    _attr_icon = "mdi:weather-sunny"
    _unrecorded_attributes = frozenset({"prognose_halbstunden"})

    _NAMEN = {
        "leistung": "Eigene PV-Prognose Leistung",
        "rest_heute": "Eigene PV-Prognose verbleibend heute",
        "heute": "Eigene PV-Prognose heute",
        "morgen": "Eigene PV-Prognose morgen",
    }

    def __init__(self, hass: Any, entry: Any, prognose: Any, art: str) -> None:
        self.hass = hass
        self._prognose = prognose
        self._art = art
        self._attr_name = self._NAMEN.get(art) or f"Eigene PV-Prognose Tag {art[-1]}"
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_eigene_prognose_{art}"
        self._attr_device_info = _device_info(entry.entry_id)
        if art == "leistung":
            self._attr_native_unit_of_measurement = "kW"
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 2
        else:
            self._attr_native_unit_of_measurement = "kWh"
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_suggested_display_precision = 1
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        p = self._prognose
        art = self._art
        attrs: dict[str, Any] = {}
        if art == "leistung":
            self._attr_native_value = p.leistung_jetzt_kw()
            attrs["prognose_halbstunden"] = [
                {"start": t.isoformat(), "kw": kw} for t, kw in sorted(p.halbstunden().items())
            ]
        elif art == "rest_heute":
            self._attr_native_value = p.rest_heute_kwh()
        else:
            tage = p.tage_kwh()
            index = {"heute": 0, "morgen": 1}.get(art)
            if index is None:
                index = int(art[-1]) - 1
            self._attr_native_value = tage[index] if tage and index < len(tage) else None
        if art in ("leistung", "heute"):
            stand = p.status() or {}
            attrs["geholt"] = stand.get("geholt")
            attrs["alter_minuten"] = stand.get("alter_minuten")
            attrs["fehler"] = stand.get("fehler")
            attrs["kwp_gesamt"] = stand.get("kwp_gesamt")
        self._attr_extra_state_attributes = attrs


def eigene_prognose_sensoren(hass: Any, entry: Any, config: dict, data: dict) -> list:
    """Die neun Sensoren — nur mit eigener Berechnung als Quelle oder Vergleich."""
    from .prognosevergleich import vergleich_aktiv

    prognose = data.get("pvprognose")
    if prognose is None:
        return []
    quelle = str(config.get(CONF_FORECAST_SOURCE) or "").lower()
    if quelle != FORECAST_SOURCE_EIGEN and not vergleich_aktiv(config):
        return []
    return [EigenePrognoseSensor(hass, entry, prognose, art) for art in EIGENE_PROGNOSE_ARTEN]


class PVForecastTomorrowSensor(SensorEntity):
    """PV forecast for tomorrow from forecast provider."""

    _attr_has_entity_name = True
    _attr_name = "PV-Prognose morgen"
    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_icon = "mdi:solar-power"
    _attr_suggested_display_precision = 1

    def __init__(self, hass: Any, entry: Any, provider: Any) -> None:
        self.hass = hass
        self._provider = provider
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_pv_prognose_morgen"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        forecast = self._provider.get_forecast()
        self._attr_native_value = forecast.tomorrow_kwh


# ---------------------------------------------------------------------------
# Sensor 13: Hausverbrauch (fast, calculated house consumption)
# ---------------------------------------------------------------------------

class HausverbrauchSensor(SensorEntity):
    """Calculates actual house consumption from PV input, battery, and grid power.

    Formula: Hausverbrauch = PV-Eingangsleistung - Batterie-Lade/Entladeleistung - Netz-Wirkleistung - Heizstab
    (battery positive = charging, negative = discharging; grid positive = export, negative = import)
    Result clamped to >= 0. Der Heizstab (heizstab/) ist eine gesteuerte
    Senke, kein Hausverbrauch — bliebe er drin, lernte das Verbrauchsprofil
    aus jedem Sonnentag einen Mittagsverbrauch von mehreren Kilowatt.
    state_class=MEASUREMENT so HA recorder stores mean statistics.
    """

    _attr_has_entity_name = True
    _attr_name = "Hausverbrauch"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:home-lightning-bolt"
    _attr_suggested_display_precision = 2
    # Die Tageswerte ändern sich mit jedem Lauf und stehen in der Bilanz —
    # im Recorder wären sie nur Ballast.
    _unrecorded_attributes = frozenset({"tag_pv_kwh", "tag_bezug_kwh", "tag_export_kwh"})

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        self._entry_id = entry.entry_id
        self._pv_sensor_id = config.get(CONF_PV_POWER_SENSOR, "")
        self._pv_sensor_2_id = config.get(CONF_PV_POWER_SENSOR_2, "")
        self._battery_power_sensor_id = config.get(CONF_BATTERY_POWER_SENSOR, "")
        # Optional second battery (Huawei Master/Slave) — explicit signed sensor.
        self._battery_power_2_sensor_id = config.get(CONF_BATTERY_POWER_SENSOR_2, "")
        self._grid_sensor_id = config.get(CONF_GRID_POWER_SENSOR, "")
        # Sign conventions differ per inverter type (defined in const.py);
        # resolve_sign berücksichtigt zusätzlich Huawei-EMMA-Sensoren.
        from .power_readings import resolve_sign
        inv_type = config.get(CONF_INVERTER_TYPE, "")
        self._battery_sign = resolve_sign(inv_type, self._battery_power_sensor_id, "battery_sign")
        self._grid_sign = resolve_sign(inv_type, self._grid_sensor_id, "grid_sign")
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_hausverbrauch"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}
        # Für compute_heizstab_kw (liest den Heizstab-Controller aus hass.data).
        self._config = config

    async def async_update(self) -> None:
        pv_power = _read_power_kw(self.hass, self._pv_sensor_id)
        battery_power = _read_power_kw(self.hass, self._battery_power_sensor_id)
        grid_power = _read_power_kw(self.hass, self._grid_sensor_id)

        # PV sensor unavailable at night (inverter offline) → PV = 0 kW
        if pv_power is None:
            pv_power = 0.0

        if battery_power is None or grid_power is None:
            self._attr_native_value = None
            hints = []
            if battery_power is None:
                hints.append(f"Batterie-Sensor ({self._battery_power_sensor_id}) nicht verfügbar")
            if grid_power is None:
                hints.append(f"Netz-Sensor ({self._grid_sensor_id}) nicht verfügbar")
            self._attr_extra_state_attributes = {"hinweis": ", ".join(hints)}
            return

        # Sum optional second PV sensor (e.g. SolaX generator inverter via Meter 2)
        if self._pv_sensor_2_id:
            pv2 = _read_power_kw(self.hass, self._pv_sensor_2_id)
            if pv2 is not None:
                pv_power += pv2

        # Second battery (Huawei Master/Slave): add the raw signed power of the
        # slave battery so PV − Battery − Grid reflects the whole system.
        if self._battery_power_2_sensor_id:
            bat2 = _read_power_kw(self.hass, self._battery_power_2_sensor_id)
            if bat2 is not None:
                battery_power += bat2

        # Normalize signs: positive=charging / positive=export
        battery_power *= self._battery_sign
        grid_power *= self._grid_sign

        # PV input - battery power - grid power
        # battery positive = charging, negative = discharging
        # grid positive = export, negative = import
        # All values normalized to kW by _read_power_kw
        from .heizstab.controller import heizstab_enabled
        from .ambibox.controller import ambibox_enabled
        from .power_readings import compute_auto_kw, compute_heizstab_kw

        heizstab_power = compute_heizstab_kw(self.hass, self._config)
        # Auto (Ambibox): Laden ist kein Hausverbrauch, Rückspeisen keine
        # negative Last — compute_house_load_kw rechnet genauso.
        auto_power = compute_auto_kw(self.hass, self._config)
        roh = pv_power - battery_power - grid_power - heizstab_power - auto_power
        hausverbrauch = max(roh, 0.0)
        self._attr_native_value = round(hausverbrauch, 3)
        # Diese vier Werte sind EIN Messzeitpunkt — sie werden hier in einem
        # Zug gelesen. Die Statuskarte des Panels zeigt deshalb sie, nicht die
        # vier Einzelsensoren: Die aktualisieren in unterschiedlichen Takten
        # (Heizstab alle 10 s, der Rest alle 30 s), und die Karte zeigte dann
        # Werte, die nie gleichzeitig galten — in Grünbach am 14.09.2026 in
        # 72 % der Momente, mit Abweichungen bis 5 kW.
        attrs = {
            "pv_leistung_kw": round(max(pv_power, 0.0), 3),
            "batterie_leistung_kw": round(battery_power, 3),
            "netz_leistung_kw": round(grid_power, 3),
        }
        if heizstab_enabled(self._config):
            # Auch die 0 gehört hierher: Ohne sie kann das Panel „Heizstab
            # aus" nicht von „kein Heizstab konfiguriert" unterscheiden.
            attrs["heizstab_leistung_kw"] = round(heizstab_power, 3)
        if ambibox_enabled(self._config):
            attrs["auto_leistung_kw"] = round(auto_power, 3)
        if roh < -0.05:
            # Die Bilanz geht nicht auf. Das passiert, wenn die Quellsensoren
            # aus verschiedenen Sekunden stammen (Fronius pollt alle 10 s,
            # eine Anlage am Einspeiselimit springt dazwischen um mehrere kW).
            # Ohne diesen Hinweis stünde nur eine glatte 0,00 da, die wie ein
            # Messwert aussieht.
            attrs["bilanz_unvollstaendig"] = True
            attrs["bilanz_rest_kw"] = round(roh, 3)
        if self._pv_sensor_2_id:
            pv2_val = _read_power_kw(self.hass, self._pv_sensor_2_id)
            if pv2_val is not None:
                attrs["pv_leistung_2_kw"] = round(pv2_val, 3)
        # Tageswerte (Bilanztag ab 04:00) fürs Energiefluss-Bild — im selben
        # Zug gelesen wie die Leistungen, damit die Statuskarte bei einem
        # Zeitpunkt bleibt. Fehlt die Bilanz, fehlen sie, statt 0 zu zeigen.
        bilanz = self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("bilanz")
        tag = bilanz.tageswerte() if bilanz is not None else None
        if tag is not None:
            attrs["tag_pv_kwh"] = tag["pv_kwh"]
            attrs["tag_bezug_kwh"] = tag["bezug_kwh"]
            attrs["tag_export_kwh"] = tag["export_kwh"]
        self._attr_extra_state_attributes = attrs


# ---------------------------------------------------------------------------
# Sensor 14: PV-Gesamtleistung (fast, normalized total PV)
# ---------------------------------------------------------------------------

class PVLeistungSensor(SensorEntity):
    """Total PV production from all inverters, normalized to real PV output.

    Sums pv_power_sensor + optional pv_power_sensor_2. Result clamped to >= 0.
    """

    _attr_has_entity_name = True
    _attr_name = "PV-Leistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:solar-power-variant"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        # Config-Snapshot für compute_pv_now_kw — derselbe Helper rechnet
        # auch im Telemetrie-Pfad (optimizer._current_power_readings).
        self._config = config
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_pv_leistung"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        from .power_readings import compute_pv_now_kw
        pv = compute_pv_now_kw(self.hass, self._config)
        # Bei kompletter Sensor-Unverfügbarkeit zeigt der Sensor 0 (statt
        # "unavailable") — historisches Verhalten der Integration.
        self._attr_native_value = round(pv if pv is not None else 0.0, 3)


# ---------------------------------------------------------------------------
# Sensor 15: Netzleistung (fast, normalized grid power)
# ---------------------------------------------------------------------------

class NetzleistungSensor(SensorEntity):
    """Normalized grid power: positive = export (Einspeisung), negative = import (Bezug).

    Reads grid_power_sensor and applies the inverter-specific grid_sign convention
    so the value is always: positive = feed-in, negative = consumption from grid.
    """

    _attr_has_entity_name = True
    _attr_name = "Netzleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:transmission-tower"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        self._grid_sensor_id = config.get(CONF_GRID_POWER_SENSOR, "")
        from .power_readings import resolve_sign
        inv_type = config.get(CONF_INVERTER_TYPE, "")
        self._grid_sign = resolve_sign(inv_type, self._grid_sensor_id, "grid_sign")
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_netzleistung"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        grid = _read_power_kw(self.hass, self._grid_sensor_id)
        if grid is None:
            self._attr_native_value = None
            return
        self._attr_native_value = round(grid * self._grid_sign, 3)


# ---------------------------------------------------------------------------
# Sensor 16: Batterieleistung (fast, normalized battery power)
# ---------------------------------------------------------------------------

class BatterieleistungSensor(SensorEntity):
    """Normalized total battery power: positive = charging, negative = discharging.

    Sums battery power from all inverters and applies the inverter-specific
    battery_sign convention.
    """

    _attr_has_entity_name = True
    _attr_name = "Batterieleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-charging"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        self._battery_sensor_id = config.get(CONF_BATTERY_POWER_SENSOR, "")
        from .power_readings import resolve_sign
        inv_type = config.get(CONF_INVERTER_TYPE, "")
        self._battery_sign = resolve_sign(inv_type, self._battery_sensor_id, "battery_sign")
        # Second battery (Huawei Master/Slave, own signed sensor).
        self._battery_2_sensor_id = config.get(CONF_BATTERY_POWER_SENSOR_2, "")
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_batterieleistung"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        bat = _read_power_kw(self.hass, self._battery_sensor_id)
        if bat is None:
            self._attr_native_value = None
            return
        total = bat * self._battery_sign
        if self._battery_2_sensor_id:
            bat2 = _read_power_kw(self.hass, self._battery_2_sensor_id)
            if bat2 is not None:
                total += bat2 * self._battery_sign
        self._attr_native_value = round(total, 3)


# ---------------------------------------------------------------------------
# Sensor 17: Fahrplan-Status (30-s-Guard-Lauf)
# ---------------------------------------------------------------------------


def fahrplan_kurzstatus(status: dict) -> str:
    """Kompakter Zustand der Fahrplan-Steuerung aus ScheduleExecutor.status().

    Modul-Funktion, damit Sensor-State und Aktivitätsprotokoll garantiert
    dieselbe Kurzform verwenden.
    """
    if not status.get("supported"):
        return "Nur Anzeige"
    if status.get("mode") != "Ein":
        return "Anzeige-Modus"
    kind = status.get("active_kind")
    if kind == "charge_limit":
        limit = status.get("written_charge_limit_kw")
        if limit is None:
            return "Laden begrenzt"
        if limit <= 0.05:
            return "Laden blockiert"
        return f"Laden begrenzt auf {limit:.1f} kW"
    if kind == "discharge":
        # Leitgröße ist die geplante Einspeisung, nicht der Batterie-Sollwert:
        # Der Sollwert enthält die Hauslast (Plan + Haus − PV) und liegt damit
        # immer über dem, was in der Gemeinschaft ankommt. Wer „1,0 kW" liest
        # und 0,6 kW im Netz sieht, sucht sonst einen Fehler, der keiner ist.
        action = status.get("plan_action") or {}
        einspeisung = action.get("power_kw")
        soc = status.get("written_target_soc")
        soc_text = f" bis {soc:.0f} %" if soc is not None else ""
        if einspeisung is None:
            power = status.get("written_discharge_kw") or 0.0
            return f"Entladung {power:.2f} kW{soc_text}"
        return f"Einspeisung {einspeisung:.2f} kW{soc_text}"
    if kind == "grid_charge":
        power = status.get("written_grid_charge_kw") or 0.0
        soc = status.get("written_target_soc")
        soc_text = f" bis {soc:.0f} %" if soc is not None else ""
        return f"Netzladung {power:.2f} kW{soc_text}"
    kappung = status.get("spitzenkappung") or {}
    deckel = status.get("written_entladedeckel_kw")
    if kappung.get("aktiv") and deckel is not None:
        # Ohne kW-Zahl: Der Deckel wird alle 30 s nachgeführt, und jede neue
        # Kurzform ist ein Eintrag im Aktivitätsprotokoll.
        return (
            "Spitzenkappung: Batterie deckt Spitzen"
            if deckel > 0
            else "Spitzenkappung: Batterie hält Reserve"
        )
    return "Normalbetrieb"


class FahrplanStatusSensor(SensorEntity):
    """Zustand der Fahrplan-Steuerung — Nachfolger des Entscheidungs-Sensors.

    Bewusst dieselbe unique_id wie der frühere EntscheidungsSensor, damit
    die Entität und ihre Verlaufshistorie erhalten bleiben. Automationen,
    die alte Attribute lasen (markdown, morning_*, discharge_*), brechen —
    dokumentiert im CHANGELOG (Schritt 7 des Umbaus).

    State: kompakte Kurzform ("Laden begrenzt auf 2,0 kW", "Entladung 2,8 kW
    bis 43 %", "Normalbetrieb", "Anzeige-Modus"). Aktualisiert vom
    30-Sekunden-Guard-Lauf in __init__.py.
    """

    _attr_has_entity_name = True
    _attr_name = "Fahrplan-Status"
    _attr_icon = "mdi:robot"

    def __init__(self, entry_id: str) -> None:
        self._attr_unique_id = f"{DOMAIN}_{entry_id}_entscheidung"
        self._attr_device_info = _device_info(entry_id)
        self._attr_native_value: str | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    def update_from_executor(self, status: dict) -> str:
        """Sensor aus ScheduleExecutor.status() aktualisieren.

        Gibt die Kurzform zurück, damit der Guard-Lauf sie fürs
        Aktivitätsprotokoll (Statuswechsel-Erkennung) weiterverwenden kann.
        """
        kurz = fahrplan_kurzstatus(status)
        self._attr_native_value = kurz
        action = status.get("plan_action") or {}
        self._attr_extra_state_attributes = {
            "status": status.get("status"),
            "modus": status.get("mode"),
            "gesteuert": bool(status.get("supported")),
            "aktiv": status.get("active_kind"),
            "ladelimit_kw": status.get("written_charge_limit_kw"),
            "entladeleistung_kw": status.get("written_discharge_kw"),
            "netzladeleistung_kw": status.get("written_grid_charge_kw"),
            "ziel_soc": status.get("written_target_soc"),
            "plan_aktion": action.get("kind"),
            "plan_leistung_kw": action.get("power_kw"),
            "plan_ziel_soc": action.get("target_soc"),
            "plan_slot": action.get("slot"),
            "plan_grund": action.get("reason"),
            "failsafe": bool(status.get("failsafe_released")),
            "notaus_gesperrt": status.get("emergency_blocked_slot") is not None,
            "schreibfehler": status.get("write_failures"),
            "letzter_schreibversuch_ok": status.get("last_write_ok"),
            "letzte_aktualisierung": status.get("last_run"),
            "pause_bis": status.get("pause_bis"),
            "pause_soc_pct": status.get("pause_soc_pct"),
            "override": status.get("override"),
            # Spitzenkappung: Entladedeckel (None = keiner) und die Schwelle,
            # unter der die Batterie ihre Reserve hält.
            "entladedeckel_kw": status.get("written_entladedeckel_kw"),
            "spitzenkappung": status.get("spitzenkappung"),
            # Reserve des Wechselrichters über dem Mindest-Ladestand (sonst
            # None) — die Statuskarte warnt damit.
            "geraete_reserve_pct": (status.get("geraete_reserve") or {}).get("pct"),
            "geraete_reserve_einstellung_pct": (
                (status.get("geraete_reserve") or {}).get("einstellung_pct")
            ),
        }
        heizstab = status.get("heizstab")
        if heizstab:
            self._attr_extra_state_attributes.update({
                "heizstab_sollwert_kw": heizstab.get("sollwert_kw"),
                "heizstab_leistung_kw": heizstab.get("leistung_kw"),
                "heizstab_temperatur_c": heizstab.get("temperatur_c"),
                "heizstab_grund": heizstab.get("grund"),
                "heizstab_komfort": bool(heizstab.get("komfort_aktiv")),
                "heizstab_komfort_netz": bool(heizstab.get("komfort_aus_netz")),
                "heizstab_verfuegbar": bool(heizstab.get("verfuegbar")),
                "heizstab_fremdsteuerung": bool(heizstab.get("fremdsteuerung")),
                "heizstab_folgt_nicht": bool(heizstab.get("folgt_nicht")),
            })
        self.async_write_ha_state()
        return kurz


# ---------------------------------------------------------------------------
# Pair-Sensor Helpers (Fronius and similar split-sensor inverters)
# ---------------------------------------------------------------------------

class BatteryPowerCombinedSensor(SensorEntity):
    """Synthetic signed battery power for inverters that expose only a charge /
    discharge pair of always-positive sensors (e.g. Fronius via SolarNet).

    Output: positive = charging, negative = discharging (canonical).
    Setup must register this sensor whenever both pair config keys are set,
    and point CONF_BATTERY_POWER_SENSOR at it so all downstream consumers
    (Hausverbrauch, Netzleistung-Watchdog, statistics, optimizer) see the
    same single source of truth.

    Object-id is forced to the constant in const.py so backfill writes the
    same statistic_id the live updates produce.
    """

    _attr_has_entity_name = False
    _attr_name = "Batterieleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-charging"
    _attr_suggested_display_precision = 3

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        self._charge_id = config.get(CONF_BATTERY_POWER_CHARGE_SENSOR, "")
        self._discharge_id = config.get(CONF_BATTERY_POWER_DISCHARGE_SENSOR, "")
        # Pin the exact entity_id. Using suggested_object_id alone is not
        # enough — when the entity is bound to a device, HA still prefixes
        # the device slug, producing a doubled "eeg_energy_optimizer_..."
        # path that mismatches the canonical ID written to config.
        self.entity_id = COMBINED_BATTERY_POWER_SENSOR_ID
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_battery_power_combined"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        c = _read_power_kw(self.hass, self._charge_id)
        d = _read_power_kw(self.hass, self._discharge_id)
        if c is None and d is None:
            self._attr_native_value = None
            return
        self._attr_native_value = round((c or 0.0) - (d or 0.0), 3)


class GridPowerCombinedSensor(SensorEntity):
    """Synthetic signed grid power from an export / import pair.

    Output: positive = export (Einspeisung), negative = import (Bezug).
    """

    _attr_has_entity_name = False
    _attr_name = "Netzleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:transmission-tower"
    _attr_suggested_display_precision = 3

    def __init__(self, hass: Any, entry: Any, config: dict) -> None:
        self.hass = hass
        self._export_id = config.get(CONF_GRID_POWER_EXPORT_SENSOR, "")
        self._import_id = config.get(CONF_GRID_POWER_IMPORT_SENSOR, "")
        # See BatteryPowerCombinedSensor.__init__ for why entity_id is pinned.
        self.entity_id = COMBINED_GRID_POWER_SENSOR_ID
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_grid_power_combined"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        e = _read_power_kw(self.hass, self._export_id)
        i = _read_power_kw(self.hass, self._import_id)
        if e is None and i is None:
            self._attr_native_value = None
            return
        self._attr_native_value = round((e or 0.0) - (i or 0.0), 3)


class CombinedBatterySocSensor(SensorEntity):
    """Capacity-weighted SOC across all batteries managed by the inverter.

    Wird nur registriert, wenn der Driver get_combined_battery_state() einen
    Wert liefert (aktuell: Huawei Master/Slave). Spiegelt exakt den
    Wert, den der Optimizer intern nutzt — damit das UI nicht "44 %" zeigt,
    während der Optimizer mit "34.6 %" rechnet.
    """

    _attr_has_entity_name = True
    _attr_name = "Batterie-Ladestand kombiniert"
    _attr_native_unit_of_measurement = "%"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_icon = "mdi:battery-sync"
    _attr_suggested_display_precision = 1

    def __init__(self, hass: Any, entry: Any, inverter: Any) -> None:
        self.hass = hass
        self._inverter = inverter
        # Pin entity_id so wizard + frontend can reference it as a constant.
        self.entity_id = COMBINED_BATTERY_SOC_SENSOR_ID
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_combined_soc"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        try:
            soc, cap = self._inverter.get_combined_battery_state()
        except Exception:
            soc, cap = (None, None)
        if soc is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {
                "hinweis": "Combined-SOC nicht verfügbar",
            }
            return
        self._attr_native_value = round(soc, 1)
        self._attr_extra_state_attributes = {
            "kombinierte_kapazitaet_kwh": round(cap, 2) if cap is not None else None,
            "berechnung": "Σ(SOC_i × kapazität_i) / Σ(kapazität_i)",
        }


class CombinedBatteryCapacitySensor(SensorEntity):
    """Total nominal battery capacity across all inverters (kWh).

    Wird nur registriert, wenn Driver get_combined_battery_state() liefert.
    """

    _attr_has_entity_name = True
    _attr_name = "Batterie-Kapazität kombiniert"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_icon = "mdi:battery-high"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, inverter: Any) -> None:
        self.hass = hass
        self._inverter = inverter
        self.entity_id = COMBINED_BATTERY_CAPACITY_SENSOR_ID
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_combined_capacity"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None

    async def async_update(self) -> None:
        try:
            _soc, cap = self._inverter.get_combined_battery_state()
        except Exception:
            cap = None
        self._attr_native_value = round(cap, 2) if cap is not None else None


def _inverter_has_combined_state(inverter: Any) -> bool:
    """Whether to create the combined SOC/capacity sensors for this driver.

    Prefers the STRUCTURAL ``has_combined_battery_state`` property — that way
    the sensors are created even when the source integration's entities are not
    yet populated at setup time (huawei_solar can take >10s). The sensors then
    fill in on the next update once the source values appear. Falls back to the
    legacy value-based probe only for drivers without the property.
    """
    if inverter is None:
        return False
    if hasattr(inverter, "has_combined_battery_state"):
        try:
            return bool(inverter.has_combined_battery_state)
        except Exception:
            pass
    if not hasattr(inverter, "get_combined_battery_state"):
        return False
    try:
        soc, cap = inverter.get_combined_battery_state()
    except Exception:
        return False
    return soc is not None or cap is not None


def _has_battery_pair(config: dict) -> bool:
    return bool(
        config.get(CONF_BATTERY_POWER_CHARGE_SENSOR)
        and config.get(CONF_BATTERY_POWER_DISCHARGE_SENSOR)
    )


def _has_grid_pair(config: dict) -> bool:
    return bool(
        config.get(CONF_GRID_POWER_EXPORT_SENSOR)
        and config.get(CONF_GRID_POWER_IMPORT_SENSOR)
    )


# ---------------------------------------------------------------------------
# Einspeise-Statistik
# ---------------------------------------------------------------------------


class EntladungInsNetzSensor(SensorEntity):
    """Heute ins Netz eingespeiste Energie während gesteuerter Entladungen.

    Bewusst dieselbe ``unique_id`` wie der frühere Sensor „Nacht-Entladung
    Energie heute" (``..._feedin_evening_heute``): Entität und
    Langzeitstatistik laufen damit weiter. Was gezählt wird, hat sich mit dem
    Fahrplan aber geändert — vorher ein Zustand mit Zeitfenster, jetzt die
    tatsächlich gestellte Entladung. Deshalb der neue Anzeigename und die
    Attribute ``zaehlweise`` und ``umgestellt_am``: der Sprung in der Reihe
    soll auffindbar sein, nicht verborgen. Siehe ``statistics.py``.
    """

    _attr_has_entity_name = True
    _attr_name = "Entladung ins Netz heute"
    _attr_icon = "mdi:transmission-tower-export"
    _attr_native_unit_of_measurement = "kWh"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any) -> None:
        self.hass = hass
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_feedin_evening_heute"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = 0.0
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        from .statistics import STATS_KEY_ENTLADUNG, UMGESTELLT_AM, ZAEHLWEISE

        stats = self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get(
            "feedin_stats"
        )
        if stats is None:
            return
        self._attr_native_value = round(stats.get_today_kwh(STATS_KEY_ENTLADUNG), 3)
        # last_reset gehört zu state_class TOTAL — ohne ihn deutet das
        # Energie-Dashboard den täglichen Rücksprung auf 0 als Zählerdefekt.
        mitternacht = _now_local().replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        self._attr_extra_state_attributes = {
            "last_reset": mitternacht.isoformat(),
            "zaehlweise": ZAEHLWEISE,
            "umgestellt_am": UMGESTELLT_AM,
        }


# ---------------------------------------------------------------------------
# Leistungspreis ab 2027: Netzbezug je Viertelstunde + Bezugsspitze des Monats
# ---------------------------------------------------------------------------


def _lokal_iso(iso_utc: str | None) -> str | None:
    if not iso_utc:
        return None
    try:
        return _as_local(datetime.fromisoformat(iso_utc)).isoformat()
    except (TypeError, ValueError):
        return iso_utc


class NetzbezugViertelstundeSensor(SensorEntity):
    """Mittlerer Netzbezug der zuletzt ABGESCHLOSSENEN Viertelstunde.

    Der abgeschlossene Wert, nicht der laufende: Er ist das, was der
    Netzbetreiber verrechnet, und damit direkt mit seinem Smart-Meter-Portal
    vergleichbar. Die laufende Viertelstunde steht in den Attributen — die
    ändern sich jede Minute und werden deshalb nicht aufgezeichnet.
    """

    _attr_has_entity_name = True
    _attr_name = "Netzbezug Viertelstunde"
    _attr_icon = "mdi:transmission-tower-import"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset(
        {"laufend_seit", "laufend_bisher_kw", "laufend_hochrechnung_kw"}
    )

    def __init__(self, hass: Any, entry: Any, spitze: Any) -> None:
        self.hass = hass
        self._spitze = spitze
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_netzbezug_viertelstunde"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        letzte = self._spitze.letzte_viertelstunde
        self._attr_native_value = letzte["kw"] if letzte else None
        attrs: dict[str, Any] = {}
        if letzte:
            attrs["viertelstunde"] = _lokal_iso(letzte.get("start"))
            attrs["vollstaendig"] = letzte.get("vollstaendig")
            attrs["abdeckung_pct"] = round(100 * (letzte.get("abdeckung") or 0), 1)
        laufend = self._spitze.laufend(_now())
        if laufend:
            attrs["laufend_seit"] = _lokal_iso(laufend["start"])
            attrs["laufend_bisher_kw"] = laufend["bisher_kw"]
            attrs["laufend_hochrechnung_kw"] = laufend["hochrechnung_kw"]
        self._attr_extra_state_attributes = attrs


class BezugsspitzeMonatSensor(SensorEntity):
    """Höchster Viertelstunden-Netzbezug im laufenden Kalendermonat.

    Die Bemessungsgrundlage des Leistungspreises (SNE-G-V § 6). Bewusst die
    GEMESSENE Spitze, ohne die Mindestbemessung von 2 kW: Die ist eine Regel
    der Abrechnung, keine Messung, und gehört dorthin, wo einmal Geld
    gerechnet wird. Die Vormonate stehen in ``verlauf``.
    """

    _attr_has_entity_name = True
    _attr_name = "Bezugsspitze Monat"
    _attr_icon = "mdi:chart-bell-curve-cumulative"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2
    # Wechselt mit jedem Schalten — gehört ins Aktivitätsprotokoll, nicht
    # in die Recorder-Datenbank.
    _unrecorded_attributes = frozenset({"kappung"})

    def __init__(self, hass: Any, entry: Any, spitze: Any) -> None:
        self.hass = hass
        self._spitze = spitze
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_bezugsspitze_monat"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        spitze = self._spitze.spitze
        self._attr_native_value = spitze["kw"] if spitze else None
        attrs: dict[str, Any] = {"monat": self._spitze.monat}
        if spitze:
            attrs["zeitpunkt"] = _lokal_iso(spitze.get("start"))
            attrs["vollstaendig"] = spitze.get("vollstaendig")
        attrs["verlauf"] = {
            monat: eintrag.get("kw")
            for monat, eintrag in sorted(self._spitze.verlauf.items())
        }
        # Was die Spitze als Leistungspreis kostet — Richtwerte, siehe
        # leistungsspitze.netzkosten_monat. Hier und nicht im Panel, damit
        # die Sätze an einer Stelle stehen.
        from .leistungsspitze import netzkosten_monat

        attrs["netzkosten_monat"] = netzkosten_monat(spitze["kw"] if spitze else None)
        # Spitzenkappung: was gerade abgeschaltet ist und ab welcher
        # Hochrechnung geschaltet wird, dazu die Batterie-Stufe (Reserve,
        # Schwelle, Entladedeckel). Nur, solange sie eingeschaltet ist.
        data = (
            (self.hass.data.get(DOMAIN, {}).get(self._entry_id) or {})
            if self.hass is not None
            else {}
        )
        kappung = data.get("spitzenkappung")
        if kappung is not None and kappung.aktiv:
            status = kappung.status()
            status["batterie"] = _kappung_batterie(data)
            attrs["kappung"] = status
        self._attr_extra_state_attributes = attrs


def _kappung_batterie(data: dict) -> dict[str, Any] | None:
    """Batterie-Stufe der Spitzenkappung für Statuskarte und Einstellungen.

    Aus dem Plan die Reserve, mit der er rechnet (und ob die Statistik schon
    reicht), aus dem Executor, was in diesem Lauf gilt. None, wenn der
    Treiber keinen Entladedeckel kann — dann schaltet sie nur Verbraucher.
    """
    inverter = data.get("inverter")
    if inverter is None or not getattr(inverter, "supports_discharge_limit", False):
        return None
    runner = data.get("schedule")
    plan = (getattr(runner, "result", None) or {}).get("spitzenreserve") if runner else None
    executor = data.get("executor")
    lauf = getattr(executor, "spitzenkappung", None) if executor is not None else None
    ergebnis: dict[str, Any] = {"unterstuetzt": True}
    if isinstance(plan, dict):
        ergebnis.update({
            "plan_pct": plan.get("plan_pct"),
            "plan_wirksam_pct": plan.get("plan_wirksam_pct"),
            "min_pct": plan.get("min_pct"),
            "max_pct": plan.get("max_pct"),
            "tage": plan.get("tage"),
            "statistik": plan.get("statistik"),
            "entlade_kw": plan.get("entlade_kw"),
            # Wogegen die Reserve rechnet: Grenze oder höhere Monatsspitze.
            "schwelle_kw": plan.get("grenze_kw"),
        })
    if isinstance(lauf, dict):
        ergebnis.update({
            "aktiv": lauf.get("aktiv"),
            "basis_pct": lauf.get("basis_pct"),
            "reserve_pct": lauf.get("reserve_pct"),
            "schwelle_pct": lauf.get("schwelle_pct"),
            "deckel_kw": lauf.get("deckel_kw"),
            "grund": lauf.get("grund"),
            # Kostal: Batterie steht bis zum Watchdog-Rückfall des Geräts.
            "batterie_gesperrt": bool(lauf.get("batterie_gesperrt")),
        })
    return ergebnis


# ---------------------------------------------------------------------------
# Heizstab (heizstab/): Ist-Leistung, Temperatur, Sollwert, Energie heute
# ---------------------------------------------------------------------------


class _HeizstabSensor(SensorEntity):
    """Basis der Heizstab-Sensoren — Push-Modell.

    Die Werte kommen aus dem Cache des Heizstab-Controllers (Modbus, alle
    10 s). Der Controller ruft nach jedem Lesen ``async_write_ha_state`` auf
    (Listener in ``async_setup_entry``), der Fast-Takt sichert zusätzlich ab.
    Deshalb liest ``native_value`` live statt in ``async_update`` zu kopieren.
    """

    _attr_has_entity_name = True

    def __init__(self, hass: Any, entry: Any, controller: Any, endung: str) -> None:
        self.hass = hass
        self._controller = controller
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{endung}"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:  # Werte kommen live aus dem Controller
        return None


class HeizstabLeistungSensor(_HeizstabSensor):
    """Gemessene Leistungsaufnahme des Heizstabs (kW).

    unique_id-Endung ``heizstab_leistung`` — die Energiebilanz (bilanz.py)
    findet den Sensor darüber und bucht die Energie in eine eigene Spalte.
    """

    _attr_name = "Heizstab Leistung"
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:heating-coil"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "heizstab_leistung")

    @property
    def native_value(self) -> float | None:
        kw = self._controller.leistung_kw
        return None if kw is None else round(kw, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self._controller.status()
        return {
            "verfuegbar": st.get("verfuegbar"),
            "letzter_fehler": st.get("last_error"),
            "schreibfehler": st.get("write_failures"),
        }


class HeizstabTemperaturSensor(_HeizstabSensor):
    """Wassertemperatur am Fühler des Ohmpilot (°C)."""

    _attr_name = "Heizstab Temperatur"
    _attr_native_unit_of_measurement = "°C"
    _attr_device_class = getattr(SensorDeviceClass, "TEMPERATURE", "temperature")
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:thermometer-water"
    _attr_suggested_display_precision = 1

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "heizstab_temperatur")

    @property
    def native_value(self) -> float | None:
        temp = self._controller.temperatur_c
        return None if temp is None else round(temp, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "maximaltemperatur_c": self._controller.maxtemp_c,
            "mindesttemperatur_c": self._controller.mintemp_c or None,
            "netzbezug_erlaubt": self._controller.netzbezug_erlaubt,
            "max_erreicht": self._controller.max_erreicht,
            "komfort_aktiv": self._controller.komfort_aktiv,
        }


class HeizstabSollwertSensor(_HeizstabSensor):
    """Was die Steuerung dem Heizstab zuletzt vorgegeben hat (kW) — samt Grund.

    Gegenstück zur gemessenen Leistung, wie „Fahrplan Batterieleistung" zur
    „Batterieleistung": Plan und Ist nebeneinander in der Historie.
    """

    _attr_name = "Heizstab Sollwert"
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:heating-coil"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "heizstab_sollwert")

    @property
    def native_value(self) -> float:
        return round(self._controller.sollwert_kw, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self._controller.status()
        return {
            "grund": st.get("grund"),
            "max_kw": st.get("max_kw"),
            "gesaettigt": st.get("gesaettigt"),
            "letzter_schreibversuch_ok": st.get("last_write_ok"),
            # True heißt: Das Gerät folgt dem Sollwert nicht — es zieht seit
            # Minuten mehr, als vorgegeben ist.
            "fremdsteuerung": st.get("fremdsteuerung"),
            # Die Gegenrichtung: Es zieht seit Minuten deutlich weniger.
            # Der Zähler sagt, wie oft das seit dem Start passiert ist —
            # ohne ihn sieht man im Rückblick nur eine zappelnde Ist-Kurve.
            "folgt_nicht": st.get("folgt_nicht"),
            "folgt_nicht_zaehler": st.get("folgt_nicht_zaehler"),
        }


class HeizstabEnergieHeuteSensor(_HeizstabSensor):
    """Energie in den Heizstab seit 04:00 (kWh, TOTAL mit last_reset).

    Aus der Energiebilanz (bilanz.py), die den Heizstab je Viertelstunde
    bucht — derselbe Bilanztag wie „Ersparnis durch PV heute".
    """

    _attr_name = "Heizstab Energie heute"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:water-boiler"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "heizstab_energie_heute")
        self._entry_id = entry.entry_id

    @property
    def native_value(self) -> float | None:
        bilanz = self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("bilanz")
        if bilanz is None:
            return None
        try:
            return bilanz.heizstab_kwh_heute()
        except Exception:  # noqa: BLE001 - Anzeige, kein Aktor
            return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"last_reset": _bilanztag_start().isoformat()}


# ---------------------------------------------------------------------------
# Auto an der Ambibox (ambibox/): Status, Ladestand, Leistung, Sitzungsenergie
# ---------------------------------------------------------------------------


class _AutoSensor(SensorEntity):
    """Basis der Auto-Sensoren — Push-Modell.

    Die Werte stehen im Zustand des Ambibox-Controllers, der sie alle
    ``AMBIBOX_READ_INTERVAL_S`` Sekunden neu liest und danach seine Listener
    ruft. ``native_value`` liest deshalb live aus dem Controller, statt in
    ``async_update`` zu kopieren.
    """

    _attr_has_entity_name = True

    def __init__(self, hass: Any, entry: Any, controller: Any, endung: str) -> None:
        self.hass = hass
        self._controller = controller
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_{endung}"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_extra_state_attributes: dict[str, Any] = {}

    @property
    def available(self) -> bool:
        """Ohne Verbindung zur Ambibox ist kein Wert bekannt.

        Wichtiger als es klingt: Fährt das Auto weg oder fällt die Box aus,
        stünde sonst der letzte gelesene Ladestand unbegrenzt weiter da.
        """
        return bool(self._controller.verfuegbar)

    async def async_update(self) -> None:  # Werte kommen live aus dem Controller
        return None


class AutoStatusSensor(_AutoSensor):
    """Was das angesteckte Fahrzeug gerade tut — Klartext plus alle Details.

    Der Sammelsensor der Ambibox: Der Zustand ist der Text der Ladesitzung
    („Lädt", „Pausiert", „Kein Fahrzeug angesteckt"), alles Weitere steht in
    den Attributen. So bleibt in der Historie nachvollziehbar, wann ein Auto
    angesteckt war, ohne vier Entitäten nebeneinanderzulegen.
    """

    # Beta-Diagnose der Ambibox: ändert sich alle 15 s und gehört nicht in
    # die Datenbank.
    # abfahrt/abfahrt_in_s/manuell_restsekunden laufen mit jedem Lesen weiter
    # und erzeugten jedes Mal einen neuen Attributsatz in der Datenbank.
    _unrecorded_attributes = frozenset(
        {"rohregister", "abfahrt", "abfahrt_in_s", "manuell_restsekunden"}
    )

    _attr_name = "Auto Status"
    _attr_icon = "mdi:car-electric"

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "auto_status")

    @property
    def available(self) -> bool:
        # Anders als die Messwert-Sensoren: „Ambibox nicht erreichbar" ist
        # selbst eine Aussage, die die Karte anzeigen können muss.
        return True

    @property
    def native_value(self) -> str:
        if not self._controller.verfuegbar:
            return "Ambibox nicht erreichbar"
        return self._controller.zustand.session_text

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        st = self._controller.status()
        # Adresse und Anschluss gehören in die Fehlersuche, nicht in die
        # Anzeige — deshalb hier, nicht im Zustand.
        return {
            "verbunden": st.get("verbunden"),
            "richtung": st.get("richtung"),
            "ladeprotokoll": st.get("protokoll"),
            "bidirektional_faehig": st.get("bidirektional_faehig"),
            "steuerbar": st.get("steuerbar"),
            "steuermodus": st.get("control_mode_text"),
            # sidOS-Speicherebene: wer die Box gerade führt (ESS State).
            "sidos_modus": st.get("ess_state_text"),
            # Auto als Batterie (Beta)
            "automatik": st.get("auto_modus"),
            "automatik_grund": st.get("auto_grund"),
            "abfahrt": st.get("abfahrt"),
            "abfahrt_quelle": st.get("abfahrt_quelle"),
            "kapazitaet_kwh": st.get("kapazitaet_kwh"),
            "energie_kwh": st.get("energie_kwh"),
            "batteriegesundheit_pct": st.get("soh_pct"),
            "batterietemperatur_c": st.get("temperatur_c"),
            "ladezyklen": st.get("zyklen"),
            "max_ladeleistung_kw": st.get("max_charge_kw"),
            "max_entladeleistung_kw": st.get("max_discharge_kw"),
            "abfahrt_in_s": st.get("abfahrt_in_s"),
            "abfahrt_soc_pct": st.get("abfahrt_soc_pct"),
            "neu_anstecken_noetig": st.get("replug_required"),
            "fehler": st.get("fehler") or None,
            # Manueller Lade-/Entladetest — das Panel liest ihn hier ab,
            # damit die Statuskarte ohne eigenen Abruf mitläuft.
            "manuell_aktiv": st.get("manuell_aktiv"),
            "manuell_richtung": st.get("manuell_richtung"),
            "manuell_kw": st.get("manuell_kw"),
            "manuell_restsekunden": st.get("manuell_restsekunden"),
            "manuell_bis_soc_pct": st.get("manuell_bis_soc_pct"),
            "manuell_soc_fehlt": st.get("manuell_soc_fehlt"),
            "manuell_sollwert_w": st.get("manuell_sollwert_w"),
            "manuell_fehler": st.get("manuell_fehler"),
            # Kein Host/Port: die Attribute liest jeder Benutzer (und der
            # Recorder) — get_config nimmt dieselben Schlüssel für
            # Nicht-Admins heraus (_ohne_endpunkte).
            "anschluss": st.get("connector"),
            "letzter_fehler": ohne_adresse(st.get("last_error")),
            "rohregister": self._controller.rohregister(),
        }


class AutoLadestandSensor(_AutoSensor):
    """Ladestand der Fahrzeugbatterie (%)."""

    _attr_name = "Auto Ladestand"
    _attr_native_unit_of_measurement = "%"
    _attr_device_class = getattr(SensorDeviceClass, "BATTERY", "battery")
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-charging"
    _attr_suggested_display_precision = 0

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "auto_ladestand")

    @property
    def available(self) -> bool:
        # Ohne angestecktes Fahrzeug meldet die Box den Ladestand des zuletzt
        # verbundenen Autos — der ist ab dem Abstecken eine Behauptung.
        return super().available and self._controller.zustand.verbunden

    @property
    def native_value(self) -> float | None:
        return self._controller.zustand.soc_pct

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        z = self._controller.zustand
        return {
            "energie_kwh": z.energie_kwh,
            "kapazitaet_kwh": z.kapazitaet_kwh,
            "min_soc_pct": z.min_soc_pct,
            "max_soc_pct": z.max_soc_pct,
            "zielladestand_pct": z.abfahrt_soc_pct,
            "zeit_bis_voll_s": z.zeit_bis_voll_s,
        }


class AutoLeistungSensor(_AutoSensor):
    """Ladeleistung am Fahrzeug (kW) — positiv beim Laden, negativ beim Rückspeisen.

    Die Ambibox liefert den Betrag ohne verlässliche Vorzeichenkonvention;
    die Richtung kommt aus ihrem Batteriezustand (CHARGE/DISCHARGE). Hier
    wird daraus das im Projekt übliche Vorzeichen gemacht: Laden positiv,
    Entladen negativ — dieselbe Leserichtung wie bei der Hausbatterie.
    """

    _attr_name = "Auto Ladeleistung"
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:ev-station"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "auto_ladeleistung")

    @property
    def native_value(self) -> float | None:
        z = self._controller.zustand
        if z.leistung_kw is None:
            return None
        if z.richtung == "entladen":
            return round(-z.leistung_kw, 3)
        if z.richtung == "laden":
            return round(z.leistung_kw, 3)
        return 0.0

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        z = self._controller.zustand
        return {
            "richtung": z.richtung,
            "batteriezustand": z.battery_text,
            "min_ladeleistung_kw": z.min_charge_kw,
            "max_ladeleistung_kw": z.max_charge_kw,
            "min_entladeleistung_kw": z.min_discharge_kw,
            "max_entladeleistung_kw": z.max_discharge_kw,
        }


class AutoSessionEnergieSensor(_AutoSensor):
    """Geladene Energie der laufenden Ladesitzung (kWh).

    TOTAL statt TOTAL_INCREASING: Die Ambibox setzt den Zähler mit jeder
    neuen Sitzung zurück, und ein TOTAL_INCREASING-Sensor deutete jeden
    Rücksprung als Zählerüberlauf und addierte ihn dazu.
    """

    _attr_name = "Auto Energie Ladesitzung"
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_icon = "mdi:ev-plug-type2"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, controller: Any) -> None:
        super().__init__(hass, entry, controller, "auto_session_energie")

    @property
    def native_value(self) -> float | None:
        return self._controller.zustand.session_geladen_kwh

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        z = self._controller.zustand
        return {
            "rueckgespeist_kwh": z.session_entladen_kwh,
            "ladeprotokoll": z.protokoll_text,
        }


# ---------------------------------------------------------------------------
# Energiebilanz: was die PV bringt, und welcher Anteil daran die Optimierung ist
# ---------------------------------------------------------------------------


def _bilanztag_start() -> Any:
    """Beginn des laufenden Bilanztags (04:00, siehe bilanz.py) — der
    ``last_reset`` der Tagessensoren. Um 02:00 ist das gestern 04:00."""
    from .bilanz import BILANZTAG_START_STUNDE

    jetzt = _now_local()
    return (jetzt - timedelta(hours=BILANZTAG_START_STUNDE)).replace(
        hour=BILANZTAG_START_STUNDE, minute=0, second=0, microsecond=0
    )


class _BilanzSensor(SensorEntity):
    """Gemeinsames für die sechs Geld-Sensoren.

    ``feld`` ist der Schlüssel aus ``bilanz.bewerte_tag``, ``zeitraum`` einer
    von „heute", „monat", „jahr". Monat und Jahr zählen den laufenden Tag
    dazu: Er steht noch nicht im Archiv, und ein Monatswert, der den heutigen
    Ertrag unterschlägt, wäre den ganzen Tag über falsch.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any, feld: str, zeitraum: str) -> None:
        self.hass = hass
        self._entry_id = entry.entry_id
        self._feld = feld
        self._zeitraum = zeitraum
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_bilanz_{feld}_{zeitraum}"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}
        # Währung aus der Home-Assistant-Konfiguration; device_class MONETARY
        # verlangt eine echte Währungseinheit, kein Symbol.
        waehrung = getattr(getattr(hass, "config", None), "currency", None)
        self._attr_native_unit_of_measurement = waehrung or "EUR"

    def _bilanz(self) -> Any:
        return (
            self.hass.data.get(DOMAIN, {})
            .get(self._entry_id, {})
            .get("bilanz")
        )

    def _inputs(self) -> Any:
        runner = (
            self.hass.data.get(DOMAIN, {}).get(self._entry_id, {}).get("schedule")
        )
        return getattr(runner, "last_inputs", None)

    async def async_update(self) -> None:
        bilanz = self._bilanz()
        if bilanz is None:
            return
        heute = bilanz.heute(self._inputs())
        heute_wert = heute.get(self._feld)

        if self._zeitraum == "heute":
            self._attr_native_value = (
                None if heute_wert is None else round(float(heute_wert), 2)
            )
        else:
            jetzt = _now_local()
            # Schluessel nach Bilanztag (04:00–04:00): um 02:00 am 1. laeuft
            # noch der letzte Tag des Vormonats.
            schluessel = getattr(bilanz, "zeitraum_schluessel", None)
            if callable(schluessel):
                monat_key, jahr_key = schluessel(jetzt)
            else:
                monat_key, jahr_key = jetzt.strftime("%Y-%m"), jetzt.strftime("%Y")
            if self._zeitraum == "monat":
                archiv = bilanz.summe(self._feld, monat=monat_key)
            else:
                archiv = bilanz.summe(self._feld, jahr=jahr_key)
            self._attr_native_value = round(
                archiv + float(heute_wert or 0.0), 2
            )

        self._attr_extra_state_attributes = self._attribute(heute)

    def _attribute(self, heute: dict) -> dict[str, Any]:
        return {}


class PVErsparnisSensor(_BilanzSensor):
    """Was die PV heute/diesen Monat/dieses Jahr gebracht hat.

    Vermiedener Netzbezug plus Einspeiseerlös — beides gemessen. Der
    Optimierungs-Vorteil steckt hier bereits drin; er steht im Attribut
    ``davon_optimierung`` und darf NICHT dazuaddiert werden.
    """

    _attr_icon = "mdi:solar-power-variant"

    def __init__(self, hass: Any, entry: Any, zeitraum: str) -> None:
        super().__init__(hass, entry, "pv_ersparnis", zeitraum)
        self._attr_name = {
            "heute": "Ersparnis durch PV heute",
            "monat": "Ersparnis durch PV diesen Monat",
            "jahr": "Ersparnis durch PV dieses Jahr",
        }[zeitraum]

    def _attribute(self, heute: dict) -> dict[str, Any]:
        if self._zeitraum != "heute":
            return {}
        attrs: dict[str, Any] = {
            "last_reset": _bilanztag_start().isoformat(),
            "vermiedener_bezug": heute.get("vermieden"),
            "einspeiseerloes": heute.get("erloes"),
            "eigenverbrauch_kwh": heute.get("eigen_kwh"),
            "einspeisung_kwh": heute.get("export_kwh"),
            "netzbezug_kwh": heute.get("bezug_kwh"),
            "erzeugung_kwh": heute.get("pv_kwh"),
            "davon_optimierung": heute.get("opt_vorteil"),
            "hinweis": (
                "Vermiedener Bezug plus Einspeiseerloes. Der Anteil der "
                "Optimierung ist darin enthalten und darf nicht dazugezaehlt "
                "werden."
            ),
        }
        # Transparenz beim EEG-Anteil: Wie viel wirklich zum
        # Gemeinschaftssatz gerechnet wurde, und woran das haengt.
        eeg_kwh = float(heute.get("eeg_kwh") or 0.0)
        export = float(heute.get("export_kwh") or 0.0)
        if export > 0:
            attrs["eeg_kwh"] = round(eeg_kwh, 2)
            attrs["eeg_anteil_pct"] = round(100.0 * eeg_kwh / export, 1)
        if eeg_kwh > 0:
            attrs["eeg_hinweis"] = (
                "Der Anteil zum Gemeinschaftssatz beruht auf der "
                "Bedarfsprognose der Gemeinschaft. Endgueltig steht er erst "
                "mit der EEG-Abrechnung fest."
            )
        return attrs


class OptimierungsVorteilSensor(_BilanzSensor):
    """Was die Optimierung gegenüber Standardbetrieb gebracht hat.

    Anders als der PV-Sensor ist das keine Messung, sondern eine Differenz zu
    einem simulierten Betrieb ohne Vorausschau — gerechnet über die gemessenen
    PV- und Verbrauchsreihen des Tages. Im Modus Aus muss der Wert gegen null
    gehen; das Attribut ``modus_ein_anteil`` macht prüfbar, ob er das tut.
    """

    _attr_icon = "mdi:chart-line-variant"

    def __init__(self, hass: Any, entry: Any, zeitraum: str) -> None:
        super().__init__(hass, entry, "opt_vorteil", zeitraum)
        self._attr_name = {
            "heute": "Ersparnis durch Optimierung heute",
            "monat": "Ersparnis durch Optimierung diesen Monat",
            "jahr": "Ersparnis durch Optimierung dieses Jahr",
        }[zeitraum]

    def _attribute(self, heute: dict) -> dict[str, Any]:
        if self._zeitraum != "heute":
            return {}
        return {
            "last_reset": _bilanztag_start().isoformat(),
            "mit_optimierung": heute.get("ist_summe"),
            "ohne_optimierung": heute.get("ref_summe"),
            "modus_ein_anteil": heute.get("ein_anteil"),
            "begruendung": heute.get("vorteil_begruendung"),
            "details": heute.get("vorteil_details"),
            # Tage, an denen die Batterie wie die Referenz lief, zeigen 0;
            # die rohe Differenz und das Mass dafuer bleiben nachlesbar.
            "kein_eingriff": heute.get("kein_eingriff"),
            "vorteil_roh": heute.get("vorteil_roh"),
            "batterie_abweichung_kwh": heute.get("batterie_abweichung_kwh"),
            "hinweis": (
                "Modellrechnung: Vergleich mit einem simulierten "
                "Standardbetrieb ueber die gemessenen PV- und "
                "Verbrauchswerte des Bilanztags (04:00 bis 04:00). Lief die "
                "Batterie wie im Standardbetrieb, steht hier 0 und "
                "kein_eingriff ist wahr."
            ),
        }


# ---------------------------------------------------------------------------
# Fahrplan (chamo)
# ---------------------------------------------------------------------------


try:  # Zeitquelle auf Modulebene, damit Tests sie ersetzen können
    from homeassistant.util import dt as _dt_util

    def _now_local() -> Any:
        return _dt_util.now()

except ImportError:  # Testumgebung ohne HA

    def _now_local() -> Any:
        from datetime import datetime

        return datetime.now()


def _aktueller_slot(hass: Any, entry_id: str) -> tuple[dict | None, dict | None]:
    """Liefert (Slot für jetzt, Fahrplan-Zustand) aus dem ScheduleRunner.

    Der Slot-Lookup selbst liegt in ``schedule.slot_for`` — derselbe Helfer,
    den auch der Executor nutzt, damit Anzeige und Steuerung nie
    unterschiedliche Slots sehen.
    """
    runner = hass.data.get(DOMAIN, {}).get(entry_id, {}).get("schedule")
    if runner is None:
        return None, None
    zustand = runner.to_dict()
    if not zustand.get("available"):
        return None, zustand

    from .schedule import slot_for

    return slot_for(zustand.get("slots"), _now_local()), zustand


class FahrplanBatterieleistungSensor(SensorEntity):
    """Geplante Batterieleistung des laufenden Fahrplan-Slots.

    Vorzeichen wie beim Ist-Sensor Batterieleistung: positiv = laden,
    negativ = entladen. Der Fahrplan selbst rechnet umgekehrt (Haralds
    Konvention: positiv = entladen), das wird hier gedreht — nur so lassen
    sich Plan und Ist im selben Diagramm übereinanderlegen.
    """

    _attr_has_entity_name = True
    _attr_name = "Fahrplan Batterieleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:battery-clock"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any) -> None:
        self.hass = hass
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_fahrplan_batterieleistung"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        slot, zustand = _aktueller_slot(self.hass, self._entry_id)

        if slot is None:
            self._attr_native_value = None
            hinweis = "Fahrplan-Modul nicht aktiv"
            if zustand:
                hinweis = zustand.get("error") or "Kein Slot für die aktuelle Zeit"
            self._attr_extra_state_attributes = {"hinweis": hinweis}
            return

        battery_p = slot.get("battery_p")
        self._attr_native_value = None if battery_p is None else round(-battery_p, 3)
        self._attr_extra_state_attributes = {
            "slot": slot["t"][11:16],
            "ziel_soc_pct": slot.get("soc"),
            "netzleistung_kw": slot.get("grid_p"),
            "einspeisepreis_ct": _ct(zustand, slot),
            "batteriewert_ct": _ct_wert(slot.get("bat_price")),
            "berechnet_um": (zustand.get("last_run") or "")[11:19],
            "rechenzeit_ms": zustand.get("duration_ms"),
        }


class FahrplanNetzleistungSensor(SensorEntity):
    """Geplante Netzleistung des laufenden Slots — positiv = Einspeisung.

    Gleiche Vorzeichenkonvention wie der Ist-Sensor Netzleistung.
    """

    _attr_has_entity_name = True
    _attr_name = "Fahrplan Netzleistung"
    _attr_native_unit_of_measurement = "kW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:transmission-tower-export"
    _attr_suggested_display_precision = 2

    def __init__(self, hass: Any, entry: Any) -> None:
        self.hass = hass
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{DOMAIN}_{entry.entry_id}_fahrplan_netzleistung"
        self._attr_device_info = _device_info(entry.entry_id)
        self._attr_native_value: float | None = None
        self._attr_extra_state_attributes: dict[str, Any] = {}

    async def async_update(self) -> None:
        slot, zustand = _aktueller_slot(self.hass, self._entry_id)

        if slot is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {
                "hinweis": (zustand or {}).get("error") or "Kein Fahrplan"
            }
            return

        grid_p = slot.get("grid_p")
        self._attr_native_value = None if grid_p is None else round(grid_p, 3)
        self._attr_extra_state_attributes = {
            "slot": slot["t"][11:16],
            "pv_kw": slot.get("PV"),
            "verbrauch_kw": slot.get("consumption"),
        }


def _ct(zustand: dict, slot: dict) -> float | None:
    """Einspeisepreis dieses Slots in Cent, falls im Fahrplan enthalten."""
    preis = slot.get("feedin_price")
    return None if preis is None else round(preis * 100, 2)


def _ct_wert(wert: float | None) -> float | None:
    """Schattenpreis in Cent je kWh — was eine kWh im Speicher gerade wert ist."""
    return None if wert is None else round(wert * 100, 2)


async def warte_auf_recorder(hass: Any) -> bool:
    """Warten, bis die Recorder-Queue durch ist — True, wenn das gelang.

    ``async_import_statistics`` stellt den Import nur in die Queue; bis er
    lesbar ist, vergehen auf großen Instanzen bis zu einer Minute. Wer
    vorher liest, bekommt die alten Werte und hält sie für das Ergebnis.
    Schlägt das Warten fehl (kein Recorder, ältere HA-Version), sagt der
    Rückgabewert das — der Aufrufer fasst dann nach, statt sich auf einen
    Import zu verlassen, der vielleicht noch unterwegs ist.
    """
    try:
        from homeassistant.components.recorder import get_instance

        await get_instance(hass).async_block_till_done()
        return True
    except Exception:  # noqa: BLE001 — jeder Fehler heißt nur „nicht gewartet"
        _LOGGER.debug("Recorder-Queue nicht abwartbar", exc_info=True)
        return False


def profil_fingerabdruck(coordinator: Any) -> float:
    """Kennzahl über alle geladenen Stundenmittel — ändert sich mit den Werten.

    ``stats_count`` allein reicht nicht: Nach einem korrigierenden Backfill
    stehen dieselbe Anzahl Datenpunkte, aber andere Werte da.
    """
    return round(
        sum(
            float(wert)
            for stunden in (getattr(coordinator, "bucket_avg", None) or {}).values()
            for wert in stunden.values()
        ),
        3,
    )


async def profil_nachladen(
    coordinator: Any,
    refresh: Any,
    *,
    queue_durch: bool,
    vorher: float,
    delays: tuple[int, ...] = (5, 10, 20, 30, 60),
    sleep: Any = None,
) -> int:
    """Das Profil nach dem Backfill neu laden. Gibt die Zahl der Läufe zurück.

    Ist die Recorder-Queue nachweislich durch, steht der Import in der
    Datenbank und ein einziger Lauf genügt. Sonst wird nachgefasst, bis
    entweder Daten da sind *und* sich die Werte gegenüber ``vorher``
    geändert haben — oder die Versuche aufgebraucht sind (fabrikneue
    Instanz ohne Historie; das Profil füllt sich dann mit der Zeit).

    Die frühere Fassung brach ab, sobald ``stats_count > 0`` war. Beim
    Reload stand dieser Wert aber schon vom ersten Laden — die Schleife
    endete nach dem ersten Lauf mit genau den alten Zahlen, die der
    Backfill gerade ersetzt hatte. Am 13.09.2026 plante der Fahrplan
    dadurch 15 Minuten lang mit 43,3 statt 17,5 kWh Tagesverbrauch: Er sah
    keinen PV-Überschuss und unterließ jede Entladung in die Gemeinschaft.
    """
    if sleep is None:
        sleep = asyncio.sleep

    def _fertig() -> bool:
        if coordinator.stats_count <= 0:
            return False
        return queue_durch or profil_fingerabdruck(coordinator) != vorher

    await refresh()
    laeufe = 1
    if _fertig():
        return laeufe

    for delay in delays:
        await sleep(delay)
        await refresh()
        laeufe += 1
        if _fertig():
            break
    return laeufe


# ---------------------------------------------------------------------------
# Platform setup
# ---------------------------------------------------------------------------

async def async_setup_entry(
    hass: Any,
    entry: Any,
    async_add_entities: Any,
) -> None:
    """Set up sensor platform for EEG Energy Optimizer."""
    data = hass.data[DOMAIN][entry.entry_id]
    config = data["config"]

    # Backfill Hausverbrauch statistics before first coordinator load
    # Start backfill in background — don't block startup
    from .__init__ import async_backfill_hausverbrauch_stats

    from .coordinator import lookback_wochen

    lookback_weeks = lookback_wochen(config)
    coordinator = ConsumptionCoordinator(hass, CONSUMPTION_SENSOR, lookback_weeks)
    # Single initial load — backfill runs in background and refreshes after.
    # Begrenzt: Nach einem unsauberen Herunterfahren ist der Recorder beim
    # Start langsam (Anderlik 23.11.2026: 22 s), und solange das Setup
    # wartet, kann HA es wegen der Bootstrap-Frist abbrechen. Was länger
    # dauert, läuft im Hintergrund fertig — bis dahin ist das Profil leer,
    # wie direkt nach der Installation.
    erstladen = asyncio.ensure_future(coordinator.async_update())

    def _erstladen_fertig(task: asyncio.Future) -> None:
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error(
                "Verbrauchsprofil: erstes Laden fehlgeschlagen", exc_info=task.exception()
            )

    erstladen.add_done_callback(_erstladen_fertig)
    try:
        await asyncio.wait_for(asyncio.shield(erstladen), ERSTLADEN_WARTEN_S)
    except (asyncio.TimeoutError, TimeoutError):
        _LOGGER.info(
            "Verbrauchsprofil: Statistik lädt noch (> %d s) — läuft im Hintergrund weiter",
            ERSTLADEN_WARTEN_S,
        )
    except Exception:  # noqa: BLE001 — gemeldet von _erstladen_fertig
        pass

    async def _refresh_profil() -> None:
        refresh = data.get("refresh_consumption_profile")
        if refresh is not None:
            # Aktualisiert Coordinator + Profil-/Prognose-Sensoren inkl.
            # State-Write (Panel-Hinweis verschwindet sofort).
            await refresh()
        else:
            # Sensoren noch nicht registriert (Setup läuft noch) — nur den
            # Coordinator laden.
            await coordinator.async_update()

    async def _backfill_then_refresh():
        # Das Profil oben entstand auf den Statistiken, wie sie beim Start
        # dastanden. Der Backfill rechnet sie aus den Quellsensoren neu —
        # bis das Ergebnis gelesen ist, plant der Fahrplan mit den alten
        # Zahlen, und er steuert dabei echt. Deshalb wird hier auf den
        # Recorder gewartet und danach gezielt nachgeladen, statt auf gut
        # Glück zu pollen (siehe profil_nachladen).
        vorher = profil_fingerabdruck(coordinator)
        await async_backfill_hausverbrauch_stats(hass, config, entry.entry_id)
        queue_durch = await warte_auf_recorder(hass)
        await profil_nachladen(
            coordinator,
            _refresh_profil,
            queue_durch=queue_durch,
            vorher=vorher,
        )

    # Als Hintergrundaufgabe, nicht als gewöhnlicher Task: Der Backfill
    # wartet auf den Recorder und läuft damit Minuten. Home Assistant zählt
    # Tasks aus ``async_create_task`` zur Startphase und wartet auf sie —
    # der Start lief dadurch regelmäßig in seinen Timeout ("Setup timed out
    # for bootstrap waiting on _backfill_then_refresh … moving forward",
    # Anlage Traun 14.09. und 21.09.2026). Am Config-Entry aufgehängt wird
    # die Aufgabe beim Entladen der Integration sauber abgebrochen.
    entry.async_create_background_task(
        hass, _backfill_then_refresh(), "eeg_optimizer_backfill_profil"
    )

    # Create forecast provider
    source = config.get(CONF_FORECAST_SOURCE, FORECAST_SOURCE_SOLCAST)
    remaining_id = config.get(CONF_FORECAST_REMAINING_ENTITY, "")
    tomorrow_id = config.get(CONF_FORECAST_TOMORROW_ENTITY, "")

    if source == FORECAST_SOURCE_EIGEN and data.get("pvprognose") is not None:
        # Eigene Berechnung: die Reihe liegt im PvPrognoseProvider, keine
        # fremden Entities. Ohne Provider (sollte nicht vorkommen — er wird
        # in async_setup_entry vor den Plattformen angelegt) greift unten
        # der Forecast.Solar-Leseweg, der dann schlicht None liefert.
        provider = EigenProvider(hass, data["pvprognose"])
    elif source == FORECAST_SOURCE_SOLCAST:
        provider = SolcastProvider(hass, remaining_id, tomorrow_id)
    else:
        provider = ForecastSolarProvider(hass, remaining_id, tomorrow_id)

    # Store for other components
    data["coordinator"] = coordinator
    data["provider"] = provider

    # Create sensors
    profil_sensor = VerbrauchsprofilSensor(hass, entry, coordinator)

    daily_sensors = [
        DailyForecastSensor(hass, entry, coordinator, day_offset=d)
        for d in range(7)
    ]

    pv_today_sensor = PVForecastTodaySensor(hass, entry, provider)
    pv_tomorrow_sensor = PVForecastTomorrowSensor(hass, entry, provider)
    hausverbrauch_sensor = HausverbrauchSensor(hass, entry, config)
    pv_leistung_sensor = PVLeistungSensor(hass, entry, config)
    netzleistung_sensor = NetzleistungSensor(hass, entry, config)
    batterieleistung_sensor = BatterieleistungSensor(hass, entry, config)

    # Combined-pair sensors (Fronius and similar). Created only when both
    # pair config keys are present, so single-sensor setups (Huawei, SolaX)
    # get no extra entities.
    combined_battery_sensor = (
        BatteryPowerCombinedSensor(hass, entry, config)
        if _has_battery_pair(config) else None
    )
    combined_grid_sensor = (
        GridPowerCombinedSensor(hass, entry, config)
        if _has_grid_pair(config) else None
    )

    inverter = data.get("inverter")

    # Combined SOC/Capacity sensors — only created when the driver actually
    # provides them (multi-battery setups, currently Huawei Master/Slave).
    # Single-battery drivers (Huawei, Fronius, SolaX) return (None, None)
    # from get_combined_battery_state() → no extra entities.
    if _inverter_has_combined_state(inverter):
        combined_soc_sensor = CombinedBatterySocSensor(hass, entry, inverter)
        combined_capacity_sensor = CombinedBatteryCapacitySensor(
            hass, entry, inverter
        )
    else:
        combined_soc_sensor = None
        combined_capacity_sensor = None

    # Sensor 18: Fahrplan-Status (updated by the 30-s guard cycle, not by
    # fast/slow timers). Key "decision_sensor" bleibt — der Guard-Lauf in
    # __init__.py und Tests greifen darüber zu.
    decision_sensor = FahrplanStatusSensor(entry.entry_id)
    data["decision_sensor"] = decision_sensor

    # Heizstab-Sensoren — nur mit konfiguriertem Heizstab (heizstab/). Push
    # aus dem Lesetakt des Controllers, damit Leistung und Temperatur nicht
    # eine Minute hinterherhängen.
    heizstab = data.get("heizstab")
    heizstab_sensors: list[SensorEntity] = []
    if heizstab is not None:
        heizstab_sensors = [
            HeizstabLeistungSensor(hass, entry, heizstab),
            HeizstabTemperaturSensor(hass, entry, heizstab),
            HeizstabSollwertSensor(hass, entry, heizstab),
            HeizstabEnergieHeuteSensor(hass, entry, heizstab),
        ]

        def _heizstab_push() -> None:
            for sensor in heizstab_sensors:
                if getattr(sensor, "hass", None) is not None and getattr(sensor, "entity_id", None):
                    sensor.async_write_ha_state()

        entry.async_on_unload(heizstab.add_listener(_heizstab_push))

    # Auto-Sensoren — nur mit konfigurierter Ambibox (ambibox/). Push aus
    # deren Lesetakt, damit Ladestand und Leistung nicht eine Minute
    # hinterherhängen.
    ambibox = data.get("ambibox")
    auto_sensors: list[SensorEntity] = []
    if ambibox is not None:
        auto_sensors = [
            AutoStatusSensor(hass, entry, ambibox),
            AutoLadestandSensor(hass, entry, ambibox),
            AutoLeistungSensor(hass, entry, ambibox),
            AutoSessionEnergieSensor(hass, entry, ambibox),
        ]

        def _auto_push() -> None:
            for sensor in auto_sensors:
                if getattr(sensor, "hass", None) is not None and getattr(sensor, "entity_id", None):
                    sensor.async_write_ha_state()

        entry.async_on_unload(ambibox.add_listener(_auto_push))

    # Bezugsspitze: Push beim Abschluss jeder Viertelstunde, damit der Wert
    # mit seinem echten Zeitpunkt in die Historie geht und nicht bis zu einer
    # Minute später; der fast-Takt hält die laufenden Attribute aktuell.
    leistungsspitze = data.get("leistungsspitze")
    spitze_sensors: list[SensorEntity] = []
    if leistungsspitze is not None:
        spitze_sensors = [
            NetzbezugViertelstundeSensor(hass, entry, leistungsspitze),
            BezugsspitzeMonatSensor(hass, entry, leistungsspitze),
        ]

        def _spitze_push() -> None:
            for sensor in spitze_sensors:
                if getattr(sensor, "hass", None) is not None and getattr(sensor, "entity_id", None):
                    hass.async_create_task(_spitze_aktualisieren(sensor))

        async def _spitze_aktualisieren(sensor: SensorEntity) -> None:
            await sensor.async_update()
            sensor.async_write_ha_state()

        entry.async_on_unload(leistungsspitze.add_listener(_spitze_push))
        # Die Spitzenkappung meldet jedes Schalten — die Statuskarte zeigt es
        # über die Attribute der Bezugsspitze, ohne auf den Fast-Takt zu warten.
        spitzenkappung = data.get("spitzenkappung")
        if spitzenkappung is not None:
            entry.async_on_unload(spitzenkappung.add_listener(_spitze_push))

    slow_sensors: list[SensorEntity] = [profil_sensor]
    fast_sensors: list[SensorEntity] = (
        daily_sensors
        + eigene_prognose_sensoren(hass, entry, config, data)
        + [pv_today_sensor, pv_tomorrow_sensor,
           hausverbrauch_sensor, pv_leistung_sensor, netzleistung_sensor,
           batterieleistung_sensor]
        + ([combined_battery_sensor] if combined_battery_sensor else [])
        + ([combined_grid_sensor] if combined_grid_sensor else [])
        + ([combined_soc_sensor] if combined_soc_sensor else [])
        + ([combined_capacity_sensor] if combined_capacity_sensor else [])
        # Fahrplan: Plan-Werte im selben Takt wie die Ist-Werte,
        # damit Plan und Ist in der Recorder-Historie vergleichbar sind.
        + [
            FahrplanBatterieleistungSensor(hass, entry),
            FahrplanNetzleistungSensor(hass, entry),
            EntladungInsNetzSensor(hass, entry),
        ]
        # Energiebilanz in Geld. Im fast-Takt, damit „heute" mitläuft; die
        # Rechnung dahinter ist eine Schleife über 96 Slots und kostet nichts.
        + [
            PVErsparnisSensor(hass, entry, zeitraum)
            for zeitraum in ("heute", "monat", "jahr")
        ]
        + [
            OptimierungsVorteilSensor(hass, entry, zeitraum)
            for zeitraum in ("heute", "monat", "jahr")
        ]
        + heizstab_sensors
        + auto_sensors
        + spitze_sensors
    )

    async_add_entities(slow_sensors + fast_sensors + [decision_sensor], False)

    # Dual update timers — festverdrahtet, keine Konfig-Schlüssel mehr (v26)
    slow_interval = DEFAULT_UPDATE_INTERVAL_SLOW
    fast_interval = DEFAULT_UPDATE_INTERVAL_FAST

    async def _slow_update(_now_dt: Any = None) -> None:
        await coordinator.async_update()
        for sensor in slow_sensors:
            await sensor.async_update()
            sensor.async_write_ha_state()

    async def _fast_update(_now_dt: Any = None) -> None:
        for sensor in fast_sensors:
            await sensor.async_update()
            sensor.async_write_ha_state()

    # Manueller Refresh des Verbrauchsprofils (vom Panel via WebSocket aufgerufen).
    # Aktualisiert Coordinator + alle profilabhängigen Sensoren (Profil,
    # Tagesprognosen). Wird über einen Lock serialisiert, damit kein
    # paralleler Slow-Timer-Lauf reinpfuscht.
    refresh_lock = asyncio.Lock()
    profile_dependent_sensors: list[SensorEntity] = [profil_sensor] + daily_sensors

    async def _refresh_consumption_profile() -> None:
        async with refresh_lock:
            await coordinator.async_update()
            for sensor in profile_dependent_sensors:
                await sensor.async_update()
                sensor.async_write_ha_state()

    data["refresh_consumption_profile"] = _refresh_consumption_profile
    data["consumption_refresh_lock"] = refresh_lock

    if async_track_time_interval is not None:
        unsub_slow = async_track_time_interval(
            hass, _slow_update, timedelta(minutes=slow_interval)
        )
        unsub_fast = async_track_time_interval(
            hass, _fast_update, timedelta(minutes=fast_interval)
        )
        entry.async_on_unload(unsub_slow)
        entry.async_on_unload(unsub_fast)
        # Auch hier ablegen: Bricht HA das Setup ab, kommt dieses
        # async_on_unload zu spät (HA arbeitet die Liste beim Abbruch ab,
        # die Plattform richtet sich danach hinter asyncio.shield fertig
        # ein). __init__._aufraeumen_nach_abbruch meldet sie dann ab.
        data["sensor_takte"] = [unsub_slow, unsub_fast]

        # Initial sensor update in background — don't block setup
        # Optimizer timer will keep them current every 30s anyway
        async def _initial_sensor_update():
            for sensor in slow_sensors + fast_sensors:
                await sensor.async_update()
                sensor.async_write_ha_state()

        hass.async_create_task(_initial_sensor_update())
