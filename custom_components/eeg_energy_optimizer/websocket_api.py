"""WebSocket API for EEG Energy Optimizer panel."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_AUTO_BATTERIE,
    CONF_AUTO_KAPAZITAET_KWH,
    CONF_AUTO_NETZ_KW,
    AMBIBOX_MANUAL_MAX_MINUTES,
    AMBIBOX_MANUAL_MAX_MINUTES_ZIEL,
    CONF_AMBIBOX_CHARGE_SIGN,
    CONF_AMBIBOX_CONNECTOR,
    CONF_AMBIBOX_HOST,
    CONF_AMBIBOX_PORT,
    CONF_AMBIBOX_UNIT_ID,
    CONF_WALLBOX_TYPE,
    DEFAULT_AMBIBOX_CONNECTOR,
    DEFAULT_AMBIBOX_MANUAL_MINUTES,
    DEFAULT_AMBIBOX_PORT,
    DEFAULT_AMBIBOX_UNIT_ID,
    WALLBOX_TYPE_AMBIBOX,
    COMBINED_BATTERY_CAPACITY_SENSOR_ID,
    COMBINED_BATTERY_POWER_SENSOR_ID,
    COMBINED_BATTERY_SOC_SENSOR_ID,
    COMBINED_GRID_POWER_SENSOR_ID,
    CONF_BATTERY_CAPACITY_SENSOR,
    CONF_BATTERY_POWER_CHARGE_SENSOR,
    CONF_BATTERY_POWER_DISCHARGE_SENSOR,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BATTERY_POWER_SENSOR_2,
    CONF_BATTERY_SOC_SENSOR,
    CONF_FRONIUS_MODBUS_HOST,
    CONF_FRONIUS_MODBUS_PORT,
    DEFAULT_FRONIUS_MODBUS_PORT,
    CONF_GRID_POWER_EXPORT_SENSOR,
    CONF_GRID_POWER_IMPORT_SENSOR,
    CONF_GRID_EXPORT_LIMIT_ENABLED,
    CONF_GRID_EXPORT_LIMIT_KW,
    CONF_GRID_POWER_SENSOR,
    CONF_HEIZSTAB_ENABLED,
    CONF_HEIZSTAB_HOST,
    CONF_HEIZSTAB_MAX_KW,
    CONF_HEIZSTAB_PORT,
    DEFAULT_HEIZSTAB_PORT,
    CONF_HUAWEI_DEVICE_ID,
    CONF_HUAWEI_DEVICE_IDS,
    CONF_INVERTER_TYPE,
    CONF_KOSTAL_MODBUS_HOST,
    CONF_KOSTAL_MODBUS_PORT,
    DEFAULT_KOSTAL_MODBUS_PORT,
    CONF_PV_POWER_SENSOR,
    CONF_PV_POWER_SENSOR_2,
    CONF_SMA_MODBUS_HOST,
    CONF_SMA_MODBUS_PORT,
    DEFAULT_SMA_MODBUS_PORT,
    CONF_TELEMETRY_ENABLED,
    DOMAIN,
    INVERTER_TYPE_HUAWEI,
    INVERTER_TYPE_SOLAX,
    INVERTER_TYPE_SIGENERGY,
    INVERTER_TYPE_FRONIUS,
    INVERTER_TYPE_KOSTAL,
    INVERTER_TYPE_SMA,
    INVERTER_TYPE_VICTRON,
)
from .energie_ag import ABSCHLAG_MAX_EUR as ENERGIE_AG_ABSCHLAG_MAX_EUR
from .inverter.sigenergy import (
    SIGEN_CONTROL_ENTITY_PATTERNS,
    SIGEN_REQUIRED_CONTROLS,
    find_sigen_control_entity,
    sigen_control_entity_status,
)
from .inverter.victron import (
    VICTRON_DOMAIN,
    victron_pruefung,
    victron_sensoren,
)
from .inverter.solax import (
    SOLAX_CONTROL_ENTITY_PATTERNS,
    find_solax_control_entity,
)
# I-4: Der shared Profile-Builder lebt in __init__.py. Da __init__.py uns
# importiert, würde ein direkter `from . import _build_telemetry_profile`
# einen Zirkular-Import erzeugen. Stattdessen: lazy lookup über das Modul-
# Objekt zur Laufzeit (siehe `_get_build_telemetry_profile()` unten).
def _get_build_telemetry_profile():
    """Hole den shared Profile-Builder aus __init__.py.

    I-4 / W-3 — eine einzige Quelle der Wahrheit. Tests können die Funktion
    via patch.object(websocket_api, "_build_telemetry_profile", ...)
    überschreiben — siehe `_build_telemetry_profile = ...` unter dem Import.
    """
    from . import _build_telemetry_profile as _impl
    # Spiegele die aktuelle Referenz ins Modul, damit Tests via patch.object
    # auf `websocket_api._build_telemetry_profile` zugreifen können.
    return _impl


# Modulvariable, die Tests via patch.object überschreiben können (I-4 / W-3
# Single-Source-Pin in test_websocket_telemetry.py::test_enable_uses_shared_profile_helper).
# Wird zur Laufzeit aus __init__.py gefüllt — der Import erfolgt lazy beim
# ersten Aufruf des Befehls (siehe ws_telemetry_enable unten).
_build_telemetry_profile = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


# Known default entity IDs per inverter type.
# If these entities exist, they are pre-selected during auto-detection.
# Each key maps to a list of candidates — first match wins.
HUAWEI_DEFAULTS: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: [
        "sensor.batteries_batterieladung",
        "sensor.batterien_batterieladung",
    ],
    CONF_BATTERY_CAPACITY_SENSOR: [
        "sensor.batterien_akkukapazitat",
        "sensor.batteries_akkukapazitat",
    ],
    CONF_PV_POWER_SENSOR: [
        "sensor.inverter_eingangsleistung",
        "sensor.wechselrichter_eingangsleistung",
    ],
    CONF_GRID_POWER_SENSOR: [
        "sensor.power_meter_wirkleistung",
        "sensor.stromzahler_wirkleistung",
    ],
    CONF_BATTERY_POWER_SENSOR: [
        "sensor.batteries_lade_entladeleistung",
        "sensor.batterien_lade_entladeleistung",
    ],
}

SOLAX_DEFAULTS: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: [
        "sensor.solax_inverter_battery_capacity",
        "sensor.solax_battery_capacity",
    ],
    CONF_PV_POWER_SENSOR: [
        "sensor.solax_energy_dashboard_solax_solar_power",
        "sensor.solax_solar_power",
    ],
    CONF_GRID_POWER_SENSOR: [
        "sensor.solax_energy_dashboard_solax_grid_power",
        "sensor.solax_grid_power",
    ],
    CONF_BATTERY_POWER_SENSOR: [
        "sensor.solax_energy_dashboard_solax_battery_power",
        "sensor.solax_battery_power",
    ],
    CONF_PV_POWER_SENSOR_2: [
        "sensor.solax_inverter_meter_2_measured_power",
    ],
}

# Sigenergy (HACS-Integration „sigen"): Anlagen-Sensoren („Sigen Plant"),
# alle in kW. Die IDs entstehen aus Gerätename + Entitätsname — bei
# umbenanntem Gerät greift der Suffix-Scan über SIGENERGY_SENSOR_PATTERNS.
SIGENERGY_DEFAULTS: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: ["sensor.sigen_plant_battery_state_of_charge"],
    CONF_BATTERY_CAPACITY_SENSOR: ["sensor.sigen_plant_rated_energy_capacity"],
    CONF_PV_POWER_SENSOR: ["sensor.sigen_plant_pv_power"],
    CONF_GRID_POWER_SENSOR: ["sensor.sigen_plant_grid_active_power"],
    CONF_BATTERY_POWER_SENSOR: ["sensor.sigen_plant_battery_power"],
}
# Suffix je Sensor; bei mehreren Treffern (Anlage UND Wechselrichter führen
# z. B. „battery_power") gewinnt der kürzeste Name — die Anlagen-Entität.
SIGENERGY_SENSOR_PATTERNS: dict[str, re.Pattern] = {
    CONF_BATTERY_SOC_SENSOR: re.compile(r"battery_state_of_charge$"),
    CONF_BATTERY_CAPACITY_SENSOR: re.compile(r"rated_energy_capacity$"),
    CONF_PV_POWER_SENSOR: re.compile(r"(?<!third_party_)pv_power$"),
    CONF_GRID_POWER_SENSOR: re.compile(r"grid_active_power$"),
    CONF_BATTERY_POWER_SENSOR: re.compile(r"battery_power$"),
}

# Fronius native integration sensor suffixes — used to find entities.
# The Fronius integration creates entities like sensor.{device_name}_{key}.
# Prefix varies by installation (e.g. "solarnet_", "power_flow_0_192_168_100_211_").
#
# Multiple suffixes per conf_key cover the different naming variants that
# show up in the wild:
#   - English unique-id style (post-2024 HA core integration default):
#     state_of_charge, power_photovoltaics, power_grid, power_battery,
#     capacity_maximum
#   - Localized (DE) friendly-name slugs as seen on installations that
#     were set up before HA stopped translating entity_ids, or where the
#     user has manually renamed entities to the German friendly names:
#     ladezustand, pv_leistung, leistung_netz, leistung_batterie,
#     maximale_kapazitat, ausgelegte_kapazitat
#   - "battery_level" / "soc" as widely-used short aliases
#
# Lookup order matters: first match wins, so the more specific / canonical
# English suffixes are listed first.
FRONIUS_SENSOR_SUFFIXES: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: [
        "state_of_charge",
        "battery_state_of_charge",
        "ladezustand",
        "battery_level",
        "_soc",
    ],
    CONF_PV_POWER_SENSOR: [
        "power_photovoltaics",
        "pv_power",
        "pv_leistung",
        "photovoltaikleistung",
    ],
    CONF_GRID_POWER_SENSOR: [
        "power_grid",
        "grid_power",
        "leistung_netz",
        "netzleistung",
    ],
    CONF_BATTERY_POWER_SENSOR: [
        "power_battery",
        "battery_power",
        "leistung_batterie",
        "batterieleistung",
    ],
    CONF_BATTERY_CAPACITY_SENSOR: [
        "capacity_maximum",
        "maximum_capacity",
        "maximale_kapazitat",
        "ausgelegte_kapazitat",
        "designed_capacity",
    ],
}

# Fronius pair-sensor suffixes — directional, always-positive sensors that
# come in matched pairs. When both sides are detected, the wizard records
# them in CONF_*_CHARGE/DISCHARGE / CONF_*_EXPORT/IMPORT and points the
# canonical CONF_BATTERY_POWER_SENSOR / CONF_GRID_POWER_SENSOR at the
# synthetic combined sensors created at setup time.
FRONIUS_PAIR_SUFFIXES: dict[tuple[str, str], list[tuple[str, str]]] = {
    # battery: (charge_key, discharge_key) → list of (charge_suffix, discharge_suffix)
    (CONF_BATTERY_POWER_CHARGE_SENSOR, CONF_BATTERY_POWER_DISCHARGE_SENSOR): [
        ("battery_power_charging", "battery_power_discharging"),
        ("ladeleistung", "entladeleistung"),
    ],
    # grid: (export_key, import_key) → list of (export_suffix, import_suffix)
    (CONF_GRID_POWER_EXPORT_SENSOR, CONF_GRID_POWER_IMPORT_SENSOR): [
        ("leistung_netzeinspeisung", "leistung_netzbezug"),
        ("grid_power_export", "grid_power_import"),
    ],
}

# Kostal Plenticore (kostal_plenticore Core-Integration, REST) sensor
# suffixes. Entity-IDs derive from the English sensor names. German
# variants included defensively in case a localized install generated
# translated entity ids. Detection is restricted to entities owned by
# kostal_plenticore config entries, so loose suffixes cannot leak in
# foreign sensors. First match wins.
#
# PV: "Solar Power" (Dc_P) ist auf Hybrid-Geräten die DC-GESAMTleistung
# INKLUSIVE Batterie (Batterie hängt am DC-Bus) — bei nächtlicher
# Entladung zeigt sie die Entladeleistung als "PV" (am Beta-Gerät
# verifiziert 19.08.2026: solar_power 729 W bei echter PV 0 W und
# Entladung 727 W). Der korrekte PV-Sensor ist "Sum power of all PV DC
# inputs" (virtuelles Prozessdatum _virt_:pv_P = pv1+pv2+pv3, in HA Core
# standardmäßig aktiviert) — daher zuerst. Dc_P bleibt als Fallback:
# auf batterielosen Geräten ist er korrekt, und der Summensensor könnte
# manuell deaktiviert worden sein.
KOSTAL_SENSOR_SUFFIXES: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: [
        "battery_soc",
        "batterie_soc",
        "batterie_ladezustand",
    ],
    CONF_BATTERY_POWER_SENSOR: [
        "battery_power",
        "batterie_leistung",
        "batterieleistung",
    ],
    CONF_GRID_POWER_SENSOR: [
        "grid_power",
        "netzleistung",
    ],
    CONF_PV_POWER_SENSOR: [
        "sum_power_of_all_pv_dc_inputs",
        "summe_leistung_aller_pv_dc_eingange",
        "solar_power",
        "solarleistung",
        "pv_leistung",
    ],
}

# Kostal exposes "PV to Battery Power" (sensor.<name>_pv_to_battery_power),
# which also ends in "battery_power" and would race the real battery-power
# sensor depending on state-machine iteration order. Never a valid candidate.
KOSTAL_SENSOR_EXCLUDE_SUFFIXES: tuple[str, ...] = ("pv_to_battery_power",)


# SMA (`sma` WebConnect Core-Integration) sensor suffixes, verified against
# a live STP10.0-3SE-40 (entity prefix from device name, e.g.
# sensor.stp10_0_3se_40_battery_soc_total). SMA exposes only directional
# pairs for battery and grid — same as Fronius, so detection fills the
# pair keys and points the canonical keys at the synthetic combined
# sensors. IMPORTANT: sma's "grid_power" sensor is the inverter AC OUTPUT
# power (not grid exchange!) — it must never be matched as grid sensor,
# which is why there is no single-sensor grid suffix here.
SMA_SENSOR_SUFFIXES: dict[str, list[str]] = {
    CONF_BATTERY_SOC_SENSOR: ["battery_soc_total"],
    CONF_PV_POWER_SENSOR: ["pv_power"],
}

SMA_PAIR_SUFFIXES: dict[tuple[str, str], list[tuple[str, str]]] = {
    # battery: (charge_key, discharge_key)
    (CONF_BATTERY_POWER_CHARGE_SENSOR, CONF_BATTERY_POWER_DISCHARGE_SENSOR): [
        ("battery_power_charge_total", "battery_power_discharge_total"),
    ],
    # grid: (export_key, import_key) — supplied = Einspeisung, absorbed = Bezug
    (CONF_GRID_POWER_EXPORT_SENSOR, CONF_GRID_POWER_IMPORT_SENSOR): [
        ("metering_power_supplied", "metering_power_absorbed"),
    ],
}


def _find_solax_prefix(hass: HomeAssistant) -> str | None:
    """Auto-detect the SolaX entity prefix from the remotecontrol power-control select.

    Versionstolerant: neuere solax_modbus-Versionen benennen die Entity
    remotecontrol_power_control_mode_1 (statt remotecontrol_power_control) —
    das Matching übernimmt find_solax_control_entity aus dem Treibermodul.
    """
    entity_id = find_solax_control_entity(hass, "remotecontrol_power_control")
    if not entity_id:
        return None
    object_id = entity_id.split(".", 1)[1]
    match = SOLAX_CONTROL_ENTITY_PATTERNS["remotecontrol_power_control"][1].search(object_id)
    if not match:  # pragma: no cover — find_solax_control_entity matcht identisch
        return None
    # e.g. "select.solax_remotecontrol_power_control_mode_1" -> "solax_"
    return object_id[: match.start()]


def _find_huawei_battery_devices(hass: HomeAssistant) -> list[str]:
    """Auto-detect all Huawei Solar battery device IDs (Master/Slave-fähig).

    huawei_solar legt pro Batterie ein Gerät mit ``model == "Batteries"`` an
    (das Aggregat mit SOC/Kapazität/Steuer-Entities) — der Modellname ist
    huawei-intern, sprachunabhängig und vom User NICHT umbenennbar. Wir filtern
    primär darauf; die LUNA-2000-Einzelmodule (``model == "LUNA 2000"``) und der
    Wechselrichter werden so korrekt ausgeschlossen.

    Fallback-Kette für ältere/abweichende Installationen: "batter" im Namen,
    sonst das erste huawei_solar-Gerät überhaupt. Ergebnis ist deterministisch
    nach Anzeigename sortiert (Master vor Slave).
    """
    registry = dr.async_get(hass)
    huawei = [
        d for d in registry.devices.values()
        if any(domain == "huawei_solar" for domain, _ in d.identifiers)
    ]

    def _label(d) -> str:
        return (d.name_by_user or d.name or "").lower()

    battery_devs = [d for d in huawei if (d.model or "") == "Batteries"]
    if not battery_devs:
        battery_devs = [d for d in huawei if "batter" in _label(d)]
    if battery_devs:
        battery_devs.sort(key=_label)
        return [d.id for d in battery_devs]
    if huawei:
        return [sorted(huawei, key=_label)[0].id]
    return []


def _huawei_suffix_match(name: str, suffix: str) -> bool:
    """True wenn `name` auf `suffix` endet (Word-Boundary an ``_``).

    huawei_solar hängt bei Master/Slave einen Geräte-Index an das ENDE an
    (``batterien_batterieladung_2``) — dieses optionale ``_<zahl>`` wird vor
    dem Vergleich entfernt, damit der Slave-Sensor genauso matcht wie der des
    Masters. Der Word-Boundary-Check verhindert, dass z. B.
    ``entladeleistung`` als ``ladeleistung`` durchgeht.
    """
    core = re.sub(r"_\d+$", "", name)
    for cand in (name, core):
        if cand.endswith(suffix) and (cand == suffix or cand[: -len(suffix)].endswith("_")):
            return True
    return False


def _huawei_entities_by_suffix(
    hass: HomeAssistant, suffixes: tuple[str, ...], domain: str = "sensor"
) -> list[str]:
    """Alle huawei_solar-Entities (über alle Geräte), deren Name auf ein Suffix
    endet — sortiert nach entity_id für deterministische Master/Slave-Reihenfolge.

    Nur Entities der huawei_solar-Config-Entries (keine Fremdintegrationen).
    """
    ent_reg = er.async_get(hass)
    huawei_entry_ids = {
        e.entry_id for e in hass.config_entries.async_entries("huawei_solar")
    }
    found: list[str] = []
    for entry in ent_reg.entities.values():
        if entry.config_entry_id not in huawei_entry_ids:
            continue
        eid = entry.entity_id
        if not eid.startswith(f"{domain}."):
            continue
        if any(_huawei_suffix_match(eid.split(".", 1)[1], suf) for suf in suffixes):
            found.append(eid)
    return sorted(found)


def _huawei_device_entity(
    hass: HomeAssistant, device_id: str, domain: str, suffixes: tuple[str, ...]
) -> str | None:
    """Entity eines bestimmten Geräts (Registry-Zuordnung), Name endet auf Suffix.

    Wird für die zweite Batterieleistung genutzt — device-basiert, weil ein
    globaler Suffix-Scan sonst die leeren LUNA-Modul-Sensoren (``batterie_1_*``)
    erwischen könnte.
    """
    ent_reg = er.async_get(hass)
    for entry in ent_reg.entities.values():
        if entry.device_id != device_id:
            continue
        eid = entry.entity_id
        if not eid.startswith(f"{domain}."):
            continue
        if any(_huawei_suffix_match(eid.split(".", 1)[1], suf) for suf in suffixes):
            return eid
    return None


def _get_entry_data(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict):
    """Look up the config entry and its hass.data dict.

    Returns (entry, data) or (None, None) with error already sent.
    """
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], "not_configured", "No config entry found")
        return None, None

    entry = entries[0]
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    return entry, data


def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register WebSocket commands for the EEG Energy Optimizer panel."""
    websocket_api.async_register_command(hass, ws_get_entity_ids)
    websocket_api.async_register_command(hass, ws_get_control_state)
    websocket_api.async_register_command(hass, ws_get_config)
    websocket_api.async_register_command(hass, ws_save_config)
    websocket_api.async_register_command(hass, ws_check_prerequisites)
    websocket_api.async_register_command(hass, ws_detect_sensors)
    websocket_api.async_register_command(hass, ws_probe_fronius)
    websocket_api.async_register_command(hass, ws_probe_kostal)
    websocket_api.async_register_command(hass, ws_probe_sma)
    websocket_api.async_register_command(hass, ws_get_activity_log)
    websocket_api.async_register_command(hass, ws_get_peakshare_communities)
    websocket_api.async_register_command(hass, ws_get_peakshare_data)
    websocket_api.async_register_command(hass, ws_get_oemag_tarif)
    websocket_api.async_register_command(hass, ws_get_netzentgelte)
    websocket_api.async_register_command(hass, ws_get_bilanz)
    websocket_api.async_register_command(hass, ws_get_einspeisung)
    websocket_api.async_register_command(hass, ws_get_bezug)
    websocket_api.async_register_command(hass, ws_get_spitze)
    websocket_api.async_register_command(hass, ws_get_override)
    websocket_api.async_register_command(hass, ws_set_override)
    websocket_api.async_register_command(hass, ws_clear_override)
    websocket_api.async_register_command(hass, ws_get_spot_preis)
    websocket_api.async_register_command(hass, ws_get_awattar_sunny)
    websocket_api.async_register_command(hass, ws_get_gemeinschaftstarif)
    websocket_api.async_register_command(hass, ws_get_energie_ag)
    websocket_api.async_register_command(hass, ws_refresh_consumption_profile)
    # Eigene PV-Prognose (pvprognose/) und Prognosevergleich. Fehlten in
    # 2.1.11 — geschrieben, aber nicht angemeldet: „Prognose berechnen"
    # meldete „Unknown command" (Grünbach, 27.09.2026). Seitdem prüft
    # test_websocket_admin.py, dass jeder Befehl der Datei hier steht.
    websocket_api.async_register_command(hass, ws_get_pvprognose)
    websocket_api.async_register_command(hass, ws_probe_pvprognose)
    websocket_api.async_register_command(hass, ws_probe_energy_agent)
    websocket_api.async_register_command(hass, ws_probe_openadr)
    websocket_api.async_register_command(hass, ws_get_prognosevergleich)
    # Phase 8 — Telemetry-Steuerung (D-32 / D-33)
    websocket_api.async_register_command(hass, ws_telemetry_get_status)
    websocket_api.async_register_command(hass, ws_telemetry_enable)
    websocket_api.async_register_command(hass, ws_telemetry_disable)
    websocket_api.async_register_command(hass, ws_telemetry_forget)
    # Ambibox (ambibox/) — Verbindungstest und manueller Lade-/Entladetest.
    # Den Fahrzeugzustand holt das Panel nicht über einen Befehl, sondern
    # aus den Auto-Sensoren; die sind live und brauchen kein Polling.
    websocket_api.async_register_command(hass, ws_probe_ambibox)
    websocket_api.async_register_command(hass, ws_ambibox_manual)
    websocket_api.async_register_command(hass, ws_ambibox_abfahrt)
    # Diagnose der Ansteuerung (diagnose.py) — Einstellungen → System.
    websocket_api.async_register_command(hass, ws_get_diagnose)
    websocket_api.async_register_command(hass, ws_diagnose_start)
    websocket_api.async_register_command(hass, ws_diagnose_stop)
    # Fahrplan (chamo)
    websocket_api.async_register_command(hass, ws_tagesbilanz_jetzt)
    websocket_api.async_register_command(hass, ws_get_schedule_archive)
    websocket_api.async_register_command(hass, ws_get_schedule)
    websocket_api.async_register_command(hass, ws_refresh_schedule)


def _ist_admin(connection: Any) -> bool:
    """Ist der Benutzer dieser Verbindung Administrator?

    Ohne Benutzer (kommt in HA nicht vor) gilt: nein — die Einschränkungen
    unten sind die sichere Seite.
    """
    user = getattr(connection, "user", None)
    return bool(user is not None and getattr(user, "is_admin", False))


# Netzwerk-Endpunkte im Heimnetz: Wo der Wechselrichter, der Ohmpilot und die
# Wallbox per Modbus erreichbar sind. Ein Nicht-Admin kann damit nichts
# anfangen, was das Dashboard braucht (es liest Sensoren, keine Adressen), aber
# er bekäme eine Karte der steuerbaren Geräte. Das Panel braucht die Felder
# nur in Assistent und Einstellungen — und speichern darf dort ohnehin nur ein
# Admin (save_config).
_ENDPUNKT_SCHLUESSEL = frozenset({
    CONF_FRONIUS_MODBUS_HOST, CONF_FRONIUS_MODBUS_PORT,
    CONF_KOSTAL_MODBUS_HOST, CONF_KOSTAL_MODBUS_PORT,
    CONF_SMA_MODBUS_HOST, CONF_SMA_MODBUS_PORT,
    CONF_HEIZSTAB_HOST, CONF_HEIZSTAB_PORT,
    CONF_AMBIBOX_HOST, CONF_AMBIBOX_PORT, CONF_AMBIBOX_UNIT_ID,
})
# Dieselbe Regel für Schlüssel, die erst später dazukommen.
_ENDPUNKT_MUSTER = re.compile(r"(?:_host|_port|_unit_id|_slave_id|_ip)$")
# Zugänge und fremde Adressen (Sicherheits-Review M1, 13.12.2026): der
# persönliche ``energy_agent_api_key`` und die OpenADR-Adressen gingen an
# jeden angemeldeten Benutzer. Verglichen wird je Wortteil (``_``-getrennt,
# klein) — so fällt jeder künftige ``…_api_key``/``…_token``/``…_url_2``/
# ``…_passwort`` von selbst heraus, ``export`` aber nicht wegen „port“.
_GEHEIM_WORTTEILE = frozenset({
    "host", "port", "ip", "url", "uri", "key", "apikey", "token", "secret",
    "passwort", "password", "pw", "pin", "user", "benutzer", "credentials",
    "serial",
})


def _nur_fuer_admins(schluessel: Any) -> bool:
    k = str(schluessel)
    if k in _ENDPUNKT_SCHLUESSEL or _ENDPUNKT_MUSTER.search(k):
        return True
    return bool(_GEHEIM_WORTTEILE & set(k.lower().split("_")))


def _ohne_endpunkte(config: dict) -> dict:
    """Die Konfiguration, wie ein Nicht-Admin sie sehen darf.

    Ohne Netzwerk-Endpunkte, Zugänge und Adressen fremder Dienste. Das
    Dashboard braucht keines davon; Assistent und Einstellungen schon —
    gespeichert wird dort aber nur von Admins (``save_config``).
    """
    return {k: v for k, v in config.items() if not _nur_fuer_admins(k)}



# Grenzen der Felder „Auto als Batterie“ — dieselben wie die min/max im
# Panel, die nur HTML-Attribute sind und beim Speichern nicht greifen.
AUTO_NETZ_KW_BEREICH = (1.4, 22.0)
AUTO_KAPAZITAET_BEREICH = (1.0, 250.0)


def _auto_bereich_pruefen(daten: dict) -> str | None:
    """Ladeleistung und Kapazität des Autos auf ihren Bereich prüfen und als
    Zahl normiert zurückschreiben. Fehlende Schlüssel bleiben unberührt.

    0 oder leer heißt „nicht eingetragen“ und fällt weg (die Kapazität
    meldet dann ``einstellung_pruefen`` als fehlend, die Ladeleistung nimmt
    ihre Vorgabe). Geprüft wird nur bei eingeschaltetem „Auto als Batterie“:
    2.1.104 speicherte ein leeres Kapazitätsfeld als 0, und ein solcher
    Altwert zu einem unsichtbaren Feld darf nicht jedes Speichern sperren.
    """
    an = bool(daten.get(CONF_AUTO_BATTERIE))
    for schluessel, (lo, hi), name, einheit in (
        (CONF_AUTO_NETZ_KW, AUTO_NETZ_KW_BEREICH,
         "Ladeleistung unter dem Mindestladezustand", "kW"),
        (CONF_AUTO_KAPAZITAET_KWH, AUTO_KAPAZITAET_BEREICH, "Kapazität des Autos", "kWh"),
    ):
        if schluessel not in daten:
            continue
        roh = daten[schluessel]
        try:
            wert = None if roh in (None, "") else float(roh)
        except (TypeError, ValueError):
            if not an:
                daten.pop(schluessel, None)
                continue
            return f"{name}: keine Zahl"
        if wert is None or not math.isfinite(wert) or wert <= 0:
            daten.pop(schluessel, None)
            continue
        if not an:
            daten[schluessel] = wert
            continue
        if not (lo <= wert <= hi):
            return f"{name} muss zwischen {lo:g} und {hi:g} {einheit} liegen."
        daten[schluessel] = wert
    return None

@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_config",
    }
)
@websocket_api.async_response
async def ws_get_config(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Return current config entry data."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], "not_configured", "No config entry found")
        return

    entry = entries[0]
    config = {**entry.data, **entry.options}
    if not _ist_admin(connection):
        config = _ohne_endpunkte(config)
    config["entry_id"] = entry.entry_id
    config["setup_complete"] = entry.data.get("setup_complete", False)
    # Inject version from manifest. Use the shared module-level cache from
    # __init__.py so the WS handler does NOT do blocking disk IO on every
    # panel open — HA 2026 flags read_text inside the event loop and slow
    # storage made this measurably stall the entire HA process.
    try:
        from . import _load_app_version
        config["version"] = await _load_app_version(hass)
    except Exception:
        config["version"] = ""
    connection.send_result(msg["id"], config)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/save_config",
        vol.Required("config"): dict,
    }
)
@websocket_api.async_response
async def ws_save_config(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Update config entry with new data."""
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], "not_configured", "No config entry found")
        return

    entry = entries[0]
    new_data = {**entry.data, **msg["config"]}

    # Tarife und Leistungen: dieselbe Vorsicht wie bei den Endpunkten unten.
    # Geprüft wird nur, was diese Nachricht mitbringt — ein Altwert im Entry
    # soll nicht jedes weitere Speichern blockieren.
    fehler = _pruefe_zahlen(msg["config"])
    if fehler:
        connection.send_error(msg["id"], "invalid_config", fehler)
        return

    # Spitzenkappung: die Liste kommt als Ganzes. Am Panel vorbei soll weder
    # ein beliebiger Dienst (light., lock., …) noch eine endlose Liste
    # hereinkommen — geschaltet wird nur switch./input_boolean.
    if "spitzenkappung_verbraucher" in msg["config"]:
        fehler = _pruefe_verbraucher(msg["config"]["spitzenkappung_verbraucher"])
        if fehler:
            connection.send_error(msg["id"], "invalid_config", fehler)
            return

    # Fronius: server-side validation of the Modbus endpoint. The frontend
    # already checks "non-empty host", but we cannot trust the WebSocket
    # client. An empty/garbage host or out-of-range port would later surface
    # as opaque pymodbus connection errors; reject it here with a clear code.
    if new_data.get("inverter_type") == INVERTER_TYPE_FRONIUS:
        host = new_data.get("fronius_modbus_host", "")
        if not isinstance(host, str) or not host.strip() or len(host) > 255:
            connection.send_error(
                msg["id"], "invalid_config", "Invalid Fronius Modbus host"
            )
            return
        new_data["fronius_modbus_host"] = host.strip()
        port_raw = new_data.get(CONF_FRONIUS_MODBUS_PORT, DEFAULT_FRONIUS_MODBUS_PORT)
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Invalid Fronius Modbus port"
            )
            return
        if not 1 <= port <= 65535:
            connection.send_error(
                msg["id"], "invalid_config", "Fronius Modbus port out of range"
            )
            return
        new_data[CONF_FRONIUS_MODBUS_PORT] = port

    # Kostal: server-side validation of the Modbus endpoint — same rationale
    # as the Fronius block above (frontend input cannot be trusted).
    if new_data.get("inverter_type") == INVERTER_TYPE_KOSTAL:
        host = new_data.get("kostal_modbus_host", "")
        if not isinstance(host, str) or not host.strip() or len(host) > 255:
            connection.send_error(
                msg["id"], "invalid_config", "Invalid Kostal Modbus host"
            )
            return
        new_data["kostal_modbus_host"] = host.strip()
        port_raw = new_data.get(CONF_KOSTAL_MODBUS_PORT, DEFAULT_KOSTAL_MODBUS_PORT)
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Invalid Kostal Modbus port"
            )
            return
        if not 1 <= port <= 65535:
            connection.send_error(
                msg["id"], "invalid_config", "Kostal Modbus port out of range"
            )
            return
        new_data[CONF_KOSTAL_MODBUS_PORT] = port

    # SMA: server-side validation of the Modbus endpoint — same rationale
    # as the Fronius/Kostal blocks above.
    if new_data.get("inverter_type") == INVERTER_TYPE_SMA:
        host = new_data.get("sma_modbus_host", "")
        if not isinstance(host, str) or not host.strip() or len(host) > 255:
            connection.send_error(
                msg["id"], "invalid_config", "Invalid SMA Modbus host"
            )
            return
        new_data["sma_modbus_host"] = host.strip()
        port_raw = new_data.get(CONF_SMA_MODBUS_PORT, DEFAULT_SMA_MODBUS_PORT)
        try:
            port = int(port_raw)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Invalid SMA Modbus port"
            )
            return
        if not 1 <= port <= 65535:
            connection.send_error(
                msg["id"], "invalid_config", "SMA Modbus port out of range"
            )
            return
        new_data[CONF_SMA_MODBUS_PORT] = port

    # Heizstab (Ohmpilot per Modbus TCP): bei eingeschaltetem Heizstab muss
    # der Endpunkt stimmen — dieselbe Prüfung wie bei den Modbus-Treibern.
    if new_data.get(CONF_HEIZSTAB_ENABLED):
        # Aus einer versehentlich eingetragenen URL die reine Adresse machen:
        # der Ohmpilot hat ein Webinterface, dessen URL liegt nahe — pymodbus
        # kann damit aber nichts anfangen (siehe normalisiere_host).
        from .heizstab.controller import normalisiere_host

        host = normalisiere_host(new_data.get(CONF_HEIZSTAB_HOST))
        if not host or len(host) > 255:
            connection.send_error(
                msg["id"], "invalid_config", "Ungültiger Heizstab-Host (Ohmpilot)"
            )
            return
        new_data[CONF_HEIZSTAB_HOST] = host
        try:
            port = int(new_data.get(CONF_HEIZSTAB_PORT) or DEFAULT_HEIZSTAB_PORT)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültiger Heizstab-Port"
            )
            return
        if not 1 <= port <= 65535:
            connection.send_error(
                msg["id"], "invalid_config", "Heizstab-Port außerhalb des gültigen Bereichs"
            )
            return
        new_data[CONF_HEIZSTAB_PORT] = port
        try:
            max_kw = float(new_data.get(CONF_HEIZSTAB_MAX_KW) or 0.0)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Heizstab-Leistung (kW)"
            )
            return
        if not math.isfinite(max_kw):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Heizstab-Leistung (kW)"
            )
            return
        if max_kw <= 0:
            connection.send_error(
                msg["id"], "invalid_config", "Heizstab-Leistung muss größer als 0 kW sein"
            )
            return
        new_data[CONF_HEIZSTAB_MAX_KW] = max_kw

    # Ambibox (bidirektionale Wallbox per Modbus TCP): Bei eingeschalteter
    # Anbindung muss der Endpunkt stimmen — dieselbe Prüfung wie bei den
    # Modbus-Treibern.
    if str(new_data.get(CONF_WALLBOX_TYPE) or "").strip().lower() == WALLBOX_TYPE_AMBIBOX:
        # Aus einer versehentlich eingetragenen URL die reine Adresse machen:
        # die Ambibox hat ein Webinterface, dessen URL liegt nahe — pymodbus
        # kann damit nichts anfangen (siehe normalisiere_host).
        from .ambibox.controller import normalisiere_host

        host = normalisiere_host(new_data.get(CONF_AMBIBOX_HOST))
        if not host or len(host) > 255:
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Adresse der Ambibox"
            )
            return
        new_data[CONF_AMBIBOX_HOST] = host
        try:
            port = int(new_data.get(CONF_AMBIBOX_PORT) or DEFAULT_AMBIBOX_PORT)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültiger Modbus-Port der Ambibox"
            )
            return
        if not 1 <= port <= 65535:
            connection.send_error(
                msg["id"], "invalid_config", "Ambibox-Port außerhalb des gültigen Bereichs"
            )
            return
        new_data[CONF_AMBIBOX_PORT] = port
        try:
            unit_id = int(new_data.get(CONF_AMBIBOX_UNIT_ID) or DEFAULT_AMBIBOX_UNIT_ID)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Modbus-Unit-ID der Ambibox"
            )
            return
        if not 0 <= unit_id <= 247:
            connection.send_error(
                msg["id"], "invalid_config", "Ambibox-Unit-ID außerhalb des gültigen Bereichs"
            )
            return
        new_data[CONF_AMBIBOX_UNIT_ID] = unit_id
        try:
            connector = int(new_data.get(CONF_AMBIBOX_CONNECTOR) or DEFAULT_AMBIBOX_CONNECTOR)
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültiger Ladepunkt der Ambibox"
            )
            return
        if not 1 <= connector <= 10:
            connection.send_error(
                msg["id"], "invalid_config", "Ladepunkt der Ambibox muss zwischen 1 und 10 liegen"
            )
            return
        new_data[CONF_AMBIBOX_CONNECTOR] = connector
        vorzeichen = str(new_data.get(CONF_AMBIBOX_CHARGE_SIGN) or "negative").strip().lower()
        if vorzeichen not in ("negative", "positive"):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Vorzeichenkonvention der Ambibox"
            )
            return
        new_data[CONF_AMBIBOX_CHARGE_SIGN] = vorzeichen
        # Entladen nur mit ausdrücklichem Haken — alles andere ist aus.
        new_data["ambibox_entladen"] = new_data.get("ambibox_entladen") is True
        # Den Steuerweg (ess/evcharger) gibt es seit 2.1.103 nicht mehr.
        new_data.pop("ambibox_steuerweg", None)
        from .ambibox.auto_batterie import einstellung_pruefen

        fehler_auto = einstellung_pruefen(new_data) or _auto_bereich_pruefen(new_data)
        if fehler_auto:
            connection.send_error(msg["id"], "invalid_config", fehler_auto)
            return

    # Eigene PV-Prognose: die Flächenliste wird geprüft und normiert, denn
    # der Provider rechnet später ohne weitere Prüfung damit. Ein Azimut in
    # Open-Meteo-Konvention (0 = Süd) statt Kompass fiele hier nicht auf —
    # das erklärt die Anleitung, prüfen lässt es sich nicht.
    from .const import (
        CONF_FORECAST_SOURCE,
        CONF_PV_FLAECHEN,
        CONF_PV_PROGNOSE_VERGLEICH,
        CONF_PV_VERLUSTE_PCT,
        DEFAULT_PV_VERLUSTE_PCT,
        FORECAST_SOURCE_EIGEN,
    )

    # Auch die mitlaufende Vergleichsquelle rechnet mit den Flächen.
    if (
        str(new_data.get(CONF_FORECAST_SOURCE) or "").lower() == FORECAST_SOURCE_EIGEN
        or bool(new_data.get(CONF_PV_PROGNOSE_VERGLEICH))
    ):
        from .pvprognose import pruefe_flaechen

        flaechen, fehler = pruefe_flaechen(new_data.get(CONF_PV_FLAECHEN))
        if fehler:
            connection.send_error(msg["id"], "invalid_config", fehler)
            return
        new_data[CONF_PV_FLAECHEN] = flaechen
        roh_verluste = new_data.get(CONF_PV_VERLUSTE_PCT)
        if roh_verluste in (None, ""):
            new_data[CONF_PV_VERLUSTE_PCT] = DEFAULT_PV_VERLUSTE_PCT
        else:
            try:
                verluste = float(roh_verluste)
            except (TypeError, ValueError):
                connection.send_error(
                    msg["id"], "invalid_config", "Ungültige Systemverluste der PV-Prognose (%)"
                )
                return
            if not 0 <= verluste <= 60:
                connection.send_error(
                    msg["id"],
                    "invalid_config",
                    "Systemverluste der PV-Prognose müssen zwischen 0 und 60 % liegen",
                )
                return
            new_data[CONF_PV_VERLUSTE_PCT] = verluste

    # Einspeisegrenze des Fahrplans: bei aktivierter Grenze muss ein
    # positiver Wert gesetzt sein — sie fließt ins LP-Modell ein und
    # aktiviert Guard 1; eine Grenze von 0 wäre Unsinn.
    if new_data.get(CONF_GRID_EXPORT_LIMIT_ENABLED):
        try:
            limit_kw = float(new_data.get(CONF_GRID_EXPORT_LIMIT_KW, 0))
        except (TypeError, ValueError):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Einspeisegrenze (kW)"
            )
            return
        if not math.isfinite(limit_kw):
            connection.send_error(
                msg["id"], "invalid_config", "Ungültige Einspeisegrenze (kW)"
            )
            return
        if limit_kw <= 0:
            connection.send_error(
                msg["id"],
                "invalid_config",
                "Einspeisegrenze muss größer als 0 kW sein",
            )
            return
        new_data[CONF_GRID_EXPORT_LIMIT_KW] = limit_kw

    # Pair-sensor → synthetic-sensor redirection. If the user (or auto-detect)
    # filled the directional pair config keys, point the canonical battery_/
    # grid_power_sensor at the synthetic combined sensor created at setup
    # time. Downstream consumers (Hausverbrauch, optimizer watchdog,
    # statistics, dashboard) then read one consistent signed source —
    # exactly like a single-sensor inverter would.
    if (new_data.get(CONF_BATTERY_POWER_CHARGE_SENSOR)
            and new_data.get(CONF_BATTERY_POWER_DISCHARGE_SENSOR)):
        new_data[CONF_BATTERY_POWER_SENSOR] = COMBINED_BATTERY_POWER_SENSOR_ID
    if (new_data.get(CONF_GRID_POWER_EXPORT_SENSOR)
            and new_data.get(CONF_GRID_POWER_IMPORT_SENSOR)):
        new_data[CONF_GRID_POWER_SENSOR] = COMBINED_GRID_POWER_SENSOR_ID

    # Huawei Master/Slave (≥2 Batteriegeräte): SOC/Kapazität auf die treiber-
    # seitig kombinierten Synthetik-Sensoren zeigen, damit Dashboard und
    # Optimizer denselben kapazitätsgewichteten Wert sehen (der Optimizer
    # übersteuert ohnehin via get_combined_battery_state, das Frontend liest
    # battery_soc_sensor). Single-Inverter bleibt unangetastet.
    if (new_data.get(CONF_INVERTER_TYPE) == INVERTER_TYPE_HUAWEI
            and len(new_data.get(CONF_HUAWEI_DEVICE_IDS) or []) >= 2):
        new_data[CONF_BATTERY_SOC_SENSOR] = COMBINED_BATTERY_SOC_SENSOR_ID
        new_data[CONF_BATTERY_CAPACITY_SENSOR] = COMBINED_BATTERY_CAPACITY_SENSOR_ID

    hass.config_entries.async_update_entry(entry, data=new_data)
    connection.send_result(msg["id"], {"success": True})


# Zahlenfelder, die save_config prüft: Schlüssel → (Bezeichnung, unten,
# oben). Preise in €/kWh (das Panel rechnet Cent vor dem Speichern um). Die
# Bänder sind großzügig und nie enger als die min/max-Angaben der Panel-
# Felder — sie sollen NaN/unendlich und Zahlen fangen, die am Panel vorbei
# kommen, keine Tarife beurteilen. Ein
# leeres Feld (None, "") und 0 bleiben erlaubt: das Panel schickt leere
# Zahlenfelder als 0, und die Leser (schedule.py) behandeln das als „nicht
# gesetzt".
_ZAHLENFELDER: dict[str, tuple[str, float, float]] = {
    "schedule_feedin_price": ("Standardvergütung", 0.0, 2.0),
    "schedule_feedin_price_night": ("Nachtsatz der Standardvergütung", 0.0, 2.0),
    "schedule_energy_price": ("Arbeitspreis", 0.0, 2.0),
    "schedule_consumption_price": ("Bezugspreis", 0.0, 2.0),
    "schedule_network_fee": ("Netzgebühr", 0.0, 2.0),
    "schedule_grid_fee": ("Netzaufschlag", 0.0, 2.0),
    "schedule_battery_cost": ("Alterungskosten der Batterie", 0.0, 1.0),
    # 0 = aus; Werte zwischen 0 und 50 klemmt schedule._ladeziel_pct hoch.
    "schedule_ladeziel_pct": ("Ladeziel", 0.0, 100.0),
    # Steuer-Bonus „Vormittags bevorzugt netzdienlich", €/kWh; 0 = ohne Wirkung.
    "schedule_netzdienlich_bonus": ("Bonus für die Einspeisung am Vormittag", 0.0, 0.2),
    # Negativ = Aufschlag des Vermarkters (siehe CONF_SPOT_FEEDIN_FEE).
    "spot_feedin_fee": ("Abschlag auf den Spotpreis", -0.5, 0.5),
    "spot_feedin_fee_pct": ("Prozentabschlag auf den Spotpreis", 0.0, 100.0),
    "energie_ag_abschlag": ("Abschlag der Energie AG", 0.0, ENERGIE_AG_ABSCHLAG_MAX_EUR),
    "peakshare_price": ("Tagessatz der Gemeinschaft", 0.0, 2.0),
    "peakshare_price_night": ("Nachtsatz der Gemeinschaft", 0.0, 2.0),
    "peakshare_weight": ("Gewichtung der Gemeinschaft", 0.0, 1.0),
    "peakshare_price_2": ("Tagessatz der zweiten Gemeinschaft", 0.0, 2.0),
    "peakshare_price_night_2": ("Nachtsatz der zweiten Gemeinschaft", 0.0, 2.0),
    "peakshare_weight_2": ("Gewichtung der zweiten Gemeinschaft", 0.0, 1.0),
    # „Batterie aus dem Netz laden" (Beta): Bezugspreise und Grenzen.
    "peakshare_bezug_price": ("Bezugspreis der Gemeinschaft", 0.0, 2.0),
    "peakshare_bezug_price_2": ("Bezugspreis der zweiten Gemeinschaft", 0.0, 2.0),
    "spot_bezug_aufschlag": ("Aufschlag auf den Spot-Bezugspreis", -0.5, 0.5),
    "spot_bezug_aufschlag_pct": ("Prozentaufschlag auf den Spot-Bezugspreis", 0.0, 100.0),
    "schedule_netzladen_max_kw": ("Höchster Netzbezug beim Laden aus dem Netz", 0.0, 1000.0),
    "schedule_netzladen_vorteil": ("Mindestvorteil beim Laden aus dem Netz", 0.0, 0.2),
    # 0 = aus (schedule.netzladen_abend_pct).
    "schedule_netzladen_abend_pct": ("Mindestladung am Abend", 0.0, 100.0),
    "heizstab_waermewert": ("Wärmewert des Heizstabs", 0.0, 1.0),
    # Leistungen in kW. 1 MW ist weit über jeder Anlage, für die diese
    # Integration gedacht ist, und weit unter einem verrutschten W-Wert.
    "inverter_ac_limit_kw": ("AC-Grenzleistung", 0.0, 1000.0),
    "pv_peak_kwp": ("PV-Spitzenleistung", 0.0, 1000.0),
    "discharge_power_kw": ("Batterie-Leistungsgrenze", 0.0, 1000.0),
    # 0 = leer; unter 2 kW klemmt spitzenkappung.grenze_aus_config hoch.
    "spitzenkappung_grenze_kw": ("Grenzwert der Spitzenkappung", 0.0, 20.0),
    # Prozent der Kapazität; spitzenreserve.reserve_grenzen_pct klemmt die
    # Mindestreserve zusätzlich unter die maximale.
    "spitzenkappung_reserve_min_pct": ("Mindestreserve der Spitzenkappung", 0.0, 80.0),
    "spitzenkappung_reserve_max_pct": ("Maximalreserve der Spitzenkappung", 0.0, 80.0),
}


def _pruefe_verbraucher(liste: Any) -> str | None:
    """Erste Fehlermeldung für die Verbraucherliste der Spitzenkappung."""
    from .spitzenkappung import MAX_VERBRAUCHER, SCHALT_DOMAENEN

    if liste is None:
        return None
    if not isinstance(liste, list):
        return "Ungültige Verbraucherliste"
    if len(liste) > MAX_VERBRAUCHER:
        return f"Höchstens {MAX_VERBRAUCHER} Verbraucher"
    for i, eintrag in enumerate(liste, start=1):
        if not isinstance(eintrag, dict):
            return f"Verbraucher {i}: ungültiger Eintrag"
        name = eintrag.get("name") or ""
        if not isinstance(name, str) or len(name) > 40:
            return f"Verbraucher {i}: ungültiger Name"
        for feld, domaenen in (
            ("schalter_entity", SCHALT_DOMAENEN),
            ("leistung_entity", ("sensor",)),
        ):
            wert = eintrag.get(feld) or ""
            if not isinstance(wert, str) or len(wert) > 255:
                return f"Verbraucher {i}: ungültige Entität"
            if wert and wert.split(".", 1)[0] not in domaenen:
                return (
                    f"Verbraucher {i}: {wert} ist kein "
                    + " / ".join(f"{d}." for d in domaenen)
                )
        nenn = eintrag.get("nennleistung_kw")
        if nenn not in (None, ""):
            try:
                wert = float(nenn)
            except (TypeError, ValueError):
                return f"Verbraucher {i}: ungültige Nennleistung"
            if isinstance(nenn, bool) or not math.isfinite(wert) or not 0 <= wert <= 50:
                return f"Verbraucher {i}: Nennleistung außerhalb von 0 bis 50 kW"
    return None


def _pruefe_zahlen(config: dict) -> str | None:
    """Erste Fehlermeldung für ein Zahlenfeld außerhalb seines Bands, sonst None."""
    for schluessel, (name, unten, oben) in _ZAHLENFELDER.items():
        if schluessel not in config:
            continue
        roh = config[schluessel]
        if roh is None or roh == "":
            continue
        if isinstance(roh, bool):
            return f"Ungültiger Wert für {name}"
        try:
            wert = float(roh)
        except (TypeError, ValueError):
            return f"Ungültiger Wert für {name}"
        if not math.isfinite(wert) or not unten <= wert <= oben:
            return f"{name} außerhalb des gültigen Bereichs ({unten:g} bis {oben:g})"
    return None


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/check_prerequisites",
    }
)
@websocket_api.async_response
async def ws_check_prerequisites(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Check which prerequisite integrations are installed and loaded."""
    check_domains = ["huawei_solar", "solax_modbus", "fronius", "kostal_plenticore", "sma", "sigen", "victron_gx", "solcast_solar", "forecast_solar"]
    result = {}

    for domain in check_domains:
        entries = hass.config_entries.async_entries(domain)
        loaded = any(e.state.value == "loaded" for e in entries)
        result[domain] = loaded

    connection.send_result(msg["id"], result)


def _source_entry_host(entry) -> str | None:
    """Extrahiere einen reinen Host/IP aus dem Config-Entry einer Quell-
    Integration (fronius / kostal_plenticore / sma).

    Alle drei Core-Integrationen speichern den Wechselrichter unter
    ``entry.data["host"]`` — dieselbe Adresse, unter der auch Modbus TCP
    erreichbar ist. Fronius erlaubt bei der Einrichtung auch eine volle
    URL (z. B. ``http://192.168.1.5/``), daher wird ein Schema/Pfad
    abgestreift, bevor der Wert als Modbus-Host vorgeschlagen wird.
    """
    host = entry.data.get("host")
    if not isinstance(host, str) or not host.strip():
        return None
    host = host.strip()
    if "://" in host:
        host = urlsplit(host).hostname or ""
    return host.rstrip("/") or None


def _victron_erkennung(hass: HomeAssistant) -> dict | None:
    """Erkennungsergebnis für Victron, None ohne geladene Integration."""
    entries = hass.config_entries.async_entries(VICTRON_DOMAIN)
    if not any(e.state.value == "loaded" for e in entries):
        return None
    return {
        CONF_INVERTER_TYPE: INVERTER_TYPE_VICTRON,
        "detected": True,
        "sensors": victron_sensoren(hass),
        "victron_pruefung": victron_pruefung(hass),
    }


def _first_loaded_entry_host(entries) -> str | None:
    """Host des ersten geladenen Config-Entries (Fallback: erster Entry)."""
    for entry in entries:
        if entry.state.value == "loaded":
            return _source_entry_host(entry)
    return _source_entry_host(entries[0]) if entries else None


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/detect_sensors",
        # Der im Assistenten gewählte Typ. Bisher nur für Victron gelesen:
        # dessen Erkennung steht sonst hinter Huawei/SolaX/Sigenergy und
        # käme bei einer zweiten geladenen Integration nie zum Zug.
        vol.Optional(CONF_INVERTER_TYPE): str,
    }
)
@websocket_api.async_response
async def ws_detect_sensors(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Auto-detect inverter sensors (Huawei or SolaX)."""
    if msg.get(CONF_INVERTER_TYPE) == INVERTER_TYPE_VICTRON:
        ergebnis = _victron_erkennung(hass)
        if ergebnis is not None:
            connection.send_result(msg["id"], ergebnis)
            return
    # Check if Huawei Solar integration is loaded
    huawei_entries = hass.config_entries.async_entries("huawei_solar")
    huawei_loaded = any(e.state.value == "loaded" for e in huawei_entries)

    if huawei_loaded:
        # Detect Huawei sensors by checking state availability (first match wins)
        sensors: dict[str, str] = {}
        for conf_key, candidates in HUAWEI_DEFAULTS.items():
            for entity_id in candidates:
                state = hass.states.get(entity_id)
                if state is not None:
                    sensors[conf_key] = entity_id
                    break

        # Detect battery device(s) — Master/Slave-Setups liefern mehrere.
        device_ids = _find_huawei_battery_devices(hass)

        result: dict = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_HUAWEI,
            "detected": True,
            "sensors": sensors,
        }
        if device_ids:
            result[CONF_HUAWEI_DEVICE_ID] = device_ids[0]  # Legacy-Single
            result[CONF_HUAWEI_DEVICE_IDS] = device_ids
            # Gerätenamen mitliefern, damit der Wizard pro Batterie ein
            # Kapazitätsfeld mit verständlichem Label rendern kann.
            devreg = dr.async_get(hass)
            bat_devs = []
            for did in device_ids:
                dv = devreg.async_get(did)
                bat_devs.append(
                    {"id": did, "name": (dv.name_by_user or dv.name) if dv else did}
                )
            result["huawei_battery_devices"] = bat_devs

        # Multi-Inverter: zweiten PV- und Batterieleistungs-Sensor erkennen.
        # PV-Eingangsleistung hängt am Inverter-Gerät, Batterieleistung am
        # Batterie-Gerät — beide existieren pro Wechselrichter getrennt. Wir
        # nehmen jeweils den ersten, der nicht schon als primärer Sensor dient.
        if len(device_ids) >= 2:
            pv_sensors = _huawei_entities_by_suffix(
                hass, ("eingangsleistung", "input_power")
            )
            pv_primary = sensors.get(CONF_PV_POWER_SENSOR)
            pv_extra = next((e for e in pv_sensors if e != pv_primary), None)
            if pv_extra:
                sensors[CONF_PV_POWER_SENSOR_2] = pv_extra

            # Zweite Batterieleistung device-basiert am zweiten Batteriegerät
            # auflösen — ein globaler Suffix-Scan würde sonst die leeren
            # LUNA-Modul-Sensoren (batterie_1_…) erwischen.
            bat_extra = _huawei_device_entity(
                hass, device_ids[1], "sensor",
                ("lade_entladeleistung", "charge_discharge_power"),
            )
            if bat_extra:
                sensors[CONF_BATTERY_POWER_SENSOR_2] = bat_extra

        # "Enable battery control" prüfen: ohne diese Option registriert
        # huawei_solar weder die forcible-Services noch das Ladelimit-Number —
        # dann kann der Optimizer NICHT steuern (weder Single noch Master/Slave).
        # Erkennbar an den Steuer-Services (sprachunabhängig).
        result["huawei_battery_control"] = (
            hass.services.has_service("huawei_solar", "forcible_discharge_soc")
            or hass.services.has_service("huawei_solar", "stop_forcible_charge")
            or hass.services.has_service("huawei_solar", "forcible_charge")
        )

        connection.send_result(msg["id"], result)
        return

    # Check if SolaX Modbus integration is loaded
    solax_entries = hass.config_entries.async_entries("solax_modbus")
    solax_loaded = any(e.state.value == "loaded" for e in solax_entries)

    if solax_loaded:
        sensors = {}
        for conf_key, candidates in SOLAX_DEFAULTS.items():
            for entity_id in candidates:
                state = hass.states.get(entity_id)
                if state is not None:
                    sensors[conf_key] = entity_id
                    break

        result = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_SOLAX,
            "detected": True,
            "sensors": sensors,
        }

        # Steuer-Entities per Suffix-Scan auflösen statt aus dem Prefix zu
        # konstruieren — neuere solax_modbus-Versionen hängen Mode-Suffixe an
        # die Entity-Namen (z. B. remotecontrol_trigger_mode_1_7), die ein
        # konstruierter Name nie treffen würde.
        for control_key in (
            "remotecontrol_power_control",
            "remotecontrol_active_power",
            "remotecontrol_autorepeat_duration",
            "remotecontrol_duration",
            "remotecontrol_trigger",
            "selfuse_discharge_min_soc",
        ):
            entity_id = find_solax_control_entity(hass, control_key)
            if entity_id:
                result[f"solax_{control_key}"] = entity_id

        prefix = _find_solax_prefix(hass)
        if prefix:
            result["solax_prefix"] = prefix

        connection.send_result(msg["id"], result)
        return

    # Sigenergy (HACS-Integration „sigen"). Die Steuerentitäten kommen aus
    # der Entity-Registry, weil sie ab Werk DEAKTIVIERT sind und in der
    # State-Machine gar nicht auftauchen — das Panel zeigt dem Nutzer, was
    # er noch einschalten muss, statt später an einem stummen Service-Call
    # zu scheitern.
    sigen_entries = hass.config_entries.async_entries("sigen")
    sigen_loaded = any(e.state.value == "loaded" for e in sigen_entries)

    if sigen_loaded:
        sensors = {}
        for conf_key, candidates in SIGENERGY_DEFAULTS.items():
            for entity_id in candidates:
                if hass.states.get(entity_id) is not None:
                    sensors[conf_key] = entity_id
                    break
        for conf_key, pattern in SIGENERGY_SENSOR_PATTERNS.items():
            if conf_key in sensors:
                continue
            treffer = [
                st.entity_id
                for st in hass.states.async_all("sensor")
                if pattern.search(st.entity_id.split(".", 1)[1])
            ]
            if treffer:
                sensors[conf_key] = min(treffer, key=len)

        result = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_SIGENERGY,
            "detected": True,
            "sensors": sensors,
        }
        status = sigen_control_entity_status(hass)
        for control_key in SIGEN_CONTROL_ENTITY_PATTERNS:
            entity_id = (status.get(control_key) or {}).get("entity_id") or find_sigen_control_entity(
                hass, control_key
            )
            if entity_id:
                result[f"sigen_{control_key}"] = entity_id
        result["sigen_control_status"] = status
        # Was den Treiber am Stellen hindert: Pflicht-Entitäten, die fehlen
        # oder deaktiviert sind. Ohne Registry (leerer Status) keine Aussage.
        result["sigen_controls_missing"] = [
            status[k]["name"]
            for k in SIGEN_REQUIRED_CONTROLS
            if k in status and status[k].get("enabled") is not True
        ]
        connection.send_result(msg["id"], result)
        return

    # Victron (eingebaute HA-Integration „victron_gx“, MQTT). Sensoren und
    # Stellgrößen kommen aus der Entity-Registry über die unique_id der
    # Metrik — die Entity-IDs hängen am Gerätenamen und an der Sprache.
    # Kapazität gibt es nur in Ah, sie wird im Assistenten von Hand
    # eingetragen. Das Panel zeigt, was am GX-Gerät noch nicht passt.
    ergebnis = _victron_erkennung(hass)
    if ergebnis is not None:
        connection.send_result(msg["id"], ergebnis)
        return

    # Check if Fronius native integration is loaded
    fronius_entries = hass.config_entries.async_entries("fronius")
    fronius_loaded = any(e.state.value == "loaded" for e in fronius_entries)

    if fronius_loaded:
        # Detect Fronius sensors by restricting to entities owned by the
        # `fronius` Core integration. Pure suffix matching plus loose name
        # heuristics (fronius/solarnet/power_flow/byd) used to leak in
        # standalone BYD BMS entities or other integrations that happen to
        # ship a `state_of_charge` sensor — only used as wizard suggestions
        # but confusing for users with mixed setups.
        fronius_entry_ids = {e.entry_id for e in fronius_entries}
        ent_reg = er.async_get(hass)
        fronius_entity_ids = {
            entry.entity_id
            for entry in ent_reg.entities.values()
            if entry.config_entry_id in fronius_entry_ids
        }

        # Pre-collect all candidate Fronius-owned sensors for faster scanning.
        candidate_states = [
            s for s in hass.states.async_all("sensor")
            if s.entity_id in fronius_entity_ids
            and s.state not in ("unavailable", "unknown")
        ]

        # Suffix matching with word boundary check. Plain endswith() is
        # ambiguous: "entladeleistung" endswith "ladeleistung" is True, which
        # would mis-classify the discharge sensor as the charge sensor.
        # Require the suffix to start its own word — preceded by "_" or "."
        # (or to be the entire entity_id), unless the suffix already starts
        # with "_" (then the boundary is built in).
        def _suffix_matches(entity_id: str, suffix: str) -> bool:
            if not entity_id.endswith(suffix):
                return False
            if suffix.startswith("_"):
                return True
            head = entity_id[: -len(suffix)]
            return head == "" or head.endswith("_") or head.endswith(".")

        sensors = {}
        for conf_key, suffixes in FRONIUS_SENSOR_SUFFIXES.items():
            for suffix in suffixes:
                for state in candidate_states:
                    if _suffix_matches(state.entity_id, suffix):
                        sensors[conf_key] = state.entity_id
                        break
                if conf_key in sensors:
                    break

        # Detect directional pair sensors (charge/discharge, export/import).
        # When a complete pair is found, fill the dedicated pair config keys
        # AND point the canonical battery_/grid_power_sensor at the synthetic
        # combined sensor — that sensor is created at setup time when both
        # pair keys are present.
        for (pos_key, neg_key), pairs in FRONIUS_PAIR_SUFFIXES.items():
            for pos_suf, neg_suf in pairs:
                pos_match = next(
                    (s.entity_id for s in candidate_states
                     if _suffix_matches(s.entity_id, pos_suf)),
                    None,
                )
                neg_match = next(
                    (s.entity_id for s in candidate_states
                     if _suffix_matches(s.entity_id, neg_suf)),
                    None,
                )
                if pos_match and neg_match:
                    sensors[pos_key] = pos_match
                    sensors[neg_key] = neg_match
                    break
            # If the pair was filled, redirect the canonical key at the
            # synthetic combined sensor (overrides any single-sensor hit
            # the suffix scan above might have produced).
            if pos_key == CONF_BATTERY_POWER_CHARGE_SENSOR and pos_key in sensors:
                sensors[CONF_BATTERY_POWER_SENSOR] = COMBINED_BATTERY_POWER_SENSOR_ID
            if pos_key == CONF_GRID_POWER_EXPORT_SENSOR and pos_key in sensors:
                sensors[CONF_GRID_POWER_SENSOR] = COMBINED_GRID_POWER_SENSOR_ID

        result = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_FRONIUS,
            "detected": True,
            "sensors": sensors,
        }
        # Modbus-Host-Vorschlag: der Gen24 spricht Solar API und Modbus TCP
        # über dieselbe Adresse — die kennt der fronius-Config-Entry bereits,
        # der Nutzer muss sie nicht erneut abtippen.
        modbus_host = _first_loaded_entry_host(fronius_entries)
        if modbus_host:
            result[CONF_FRONIUS_MODBUS_HOST] = modbus_host
        connection.send_result(msg["id"], result)
        return

    # Check if Kostal Plenticore native integration is loaded
    kostal_entries = hass.config_entries.async_entries("kostal_plenticore")
    kostal_loaded = any(e.state.value == "loaded" for e in kostal_entries)

    if kostal_loaded:
        # Same ownership-based restriction as the Fronius block: only
        # entities created by kostal_plenticore config entries are
        # candidates, so the loose suffixes cannot match foreign sensors
        # (e.g. a standalone BYD BMS exposing its own battery_soc).
        # Entities are grouped PER config entry: with multiple Plenticores
        # (e.g. master with battery + second battery-less PV inverter) a
        # flat first-match scan could pick the grid/PV sensor of the wrong
        # device (the battery-less one reports grid_power = 0 forever).
        kostal_entry_ids = {e.entry_id for e in kostal_entries}
        ent_reg = er.async_get(hass)
        entity_to_entry: dict[str, str] = {
            entry.entity_id: entry.config_entry_id
            for entry in ent_reg.entities.values()
            if entry.config_entry_id in kostal_entry_ids
        }

        candidates_by_entry: dict[str, list] = {}
        for s in hass.states.async_all("sensor"):
            entry_id = entity_to_entry.get(s.entity_id)
            if entry_id is None or s.state in ("unavailable", "unknown"):
                continue
            candidates_by_entry.setdefault(entry_id, []).append(s)

        def _kostal_suffix_matches(entity_id: str, suffix: str) -> bool:
            if any(
                entity_id.endswith(excl)
                for excl in KOSTAL_SENSOR_EXCLUDE_SUFFIXES
            ):
                return False
            if not entity_id.endswith(suffix):
                return False
            head = entity_id[: -len(suffix)]
            return head == "" or head.endswith("_") or head.endswith(".")

        def _find(states: list, conf_key: str) -> str | None:
            for suffix in KOSTAL_SENSOR_SUFFIXES[conf_key]:
                for state in sorted(states, key=lambda s: s.entity_id):
                    if _kostal_suffix_matches(state.entity_id, suffix):
                        return state.entity_id
            return None

        # Primary entry = the inverter WITH battery (has a battery_soc
        # sensor). SOC, battery, grid (KSEM) and primary PV come from it.
        # Deterministic order: sorted entry ids, so repeated detections
        # cannot flip between devices.
        primary_id = None
        for entry_id in sorted(candidates_by_entry):
            if _find(candidates_by_entry[entry_id], CONF_BATTERY_SOC_SENSOR):
                primary_id = entry_id
                break
        if primary_id is None and candidates_by_entry:
            # No battery anywhere — degrade to the old flat behavior on
            # the first entry so the wizard still prefills something.
            primary_id = sorted(candidates_by_entry)[0]

        sensors = {}
        if primary_id is not None:
            primary_states = candidates_by_entry[primary_id]
            for conf_key in KOSTAL_SENSOR_SUFFIXES:
                match = _find(primary_states, conf_key)
                if match:
                    sensors[conf_key] = match

            # Secondary battery-less inverters: their PV production must
            # flow into the Hausverbrauch calculation (PV1 + PV2 − Batterie
            # − Netz), otherwise the computed house load is short by the
            # second inverter's output. First secondary with a solar_power
            # sensor fills the existing pv_power_sensor_2 slot.
            for entry_id in sorted(candidates_by_entry):
                if entry_id == primary_id:
                    continue
                pv2 = _find(
                    candidates_by_entry[entry_id], CONF_PV_POWER_SENSOR
                )
                if pv2:
                    sensors[CONF_PV_POWER_SENSOR_2] = pv2
                    break

        result = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_KOSTAL,
            "detected": True,
            "sensors": sensors,
        }
        # Modbus-Host-Vorschlag: bewusst der PRIMARY-Entry (Inverter MIT
        # Batterie) — bei Multi-Inverter-Setups muss die Modbus-Steuerung
        # den Master mit Batterie treffen, nicht den PV-only-Slave.
        modbus_host = None
        if primary_id is not None:
            primary_entry = hass.config_entries.async_get_entry(primary_id)
            if primary_entry is not None:
                modbus_host = _source_entry_host(primary_entry)
        if modbus_host is None:
            modbus_host = _first_loaded_entry_host(kostal_entries)
        if modbus_host:
            result[CONF_KOSTAL_MODBUS_HOST] = modbus_host
        connection.send_result(msg["id"], result)
        return

    # Check if SMA (WebConnect) native integration is loaded
    sma_entries = hass.config_entries.async_entries("sma")
    sma_loaded = any(e.state.value == "loaded" for e in sma_entries)

    if sma_loaded:
        # Same ownership-based restriction as the Fronius/Kostal blocks:
        # only entities created by `sma` config entries are candidates.
        sma_entry_ids = {e.entry_id for e in sma_entries}
        ent_reg = er.async_get(hass)
        sma_entity_ids = {
            entry.entity_id
            for entry in ent_reg.entities.values()
            if entry.config_entry_id in sma_entry_ids
        }

        candidate_states = [
            s for s in hass.states.async_all("sensor")
            if s.entity_id in sma_entity_ids
            and s.state not in ("unavailable", "unknown")
        ]

        def _sma_suffix_matches(entity_id: str, suffix: str) -> bool:
            if not entity_id.endswith(suffix):
                return False
            head = entity_id[: -len(suffix)]
            return head == "" or head.endswith("_") or head.endswith(".")

        sensors = {}
        for conf_key, suffixes in SMA_SENSOR_SUFFIXES.items():
            for suffix in suffixes:
                for state in candidate_states:
                    if _sma_suffix_matches(state.entity_id, suffix):
                        sensors[conf_key] = state.entity_id
                        break
                if conf_key in sensors:
                    break

        # Directional pairs (charge/discharge, supplied/absorbed) → fill the
        # pair keys and point the canonical keys at the synthetic combined
        # sensors (same mechanism as Fronius).
        for (pos_key, neg_key), pairs in SMA_PAIR_SUFFIXES.items():
            for pos_suf, neg_suf in pairs:
                pos_match = next(
                    (s.entity_id for s in candidate_states
                     if _sma_suffix_matches(s.entity_id, pos_suf)),
                    None,
                )
                neg_match = next(
                    (s.entity_id for s in candidate_states
                     if _sma_suffix_matches(s.entity_id, neg_suf)),
                    None,
                )
                if pos_match and neg_match:
                    sensors[pos_key] = pos_match
                    sensors[neg_key] = neg_match
                    break
            if pos_key == CONF_BATTERY_POWER_CHARGE_SENSOR and pos_key in sensors:
                sensors[CONF_BATTERY_POWER_SENSOR] = COMBINED_BATTERY_POWER_SENSOR_ID
            if pos_key == CONF_GRID_POWER_EXPORT_SENSOR and pos_key in sensors:
                sensors[CONF_GRID_POWER_SENSOR] = COMBINED_GRID_POWER_SENSOR_ID

        result = {
            CONF_INVERTER_TYPE: INVERTER_TYPE_SMA,
            "detected": True,
            "sensors": sensors,
        }
        # Modbus-Host-Vorschlag: WebConnect und Modbus TCP laufen über
        # dieselbe Geräteadresse aus dem sma-Config-Entry.
        modbus_host = _first_loaded_entry_host(sma_entries)
        if modbus_host:
            result[CONF_SMA_MODBUS_HOST] = modbus_host
        connection.send_result(msg["id"], result)
        return

    # Neither Huawei, SolaX, Sigenergy, Victron, Fronius, Kostal, nor SMA detected
    connection.send_result(msg["id"], {"detected": False, "sensors": {}})


def _registers_to_string(registers) -> str:
    """Decode a sequence of 16-bit Modbus registers as ASCII (big-endian)."""
    chars = []
    for reg in registers:
        chars.append(chr((reg >> 8) & 0xFF))
        chars.append(chr(reg & 0xFF))
    return "".join(chars).rstrip("\x00 ").strip()


async def _probe_fronius_modbus(host: str, port: int, slave_id: int = 1) -> dict:
    """Read-only probe: connect to host:port, verify SunSpec ID, read the
    Common Block (Model 1) to identify the manufacturer and model. Closes
    the connection at the end. No writes ever happen here.
    """
    import asyncio
    result: dict = {"success": False}
    try:
        from pymodbus.client import AsyncModbusTcpClient
    except ImportError:
        result["error"] = "pymodbus nicht installiert."
        return result

    client = AsyncModbusTcpClient(host, port=port)
    try:
        try:
            await asyncio.wait_for(client.connect(), timeout=5)
        except asyncio.TimeoutError:
            result["error"] = f"Timeout beim Verbindungsaufbau zu {host}:{port}."
            return result
        if not client.connected:
            result["error"] = f"Keine Modbus-TCP-Verbindung zu {host}:{port}."
            return result

        # pymodbus 3.9+ renamed `slave` to `device_id`. Probe the signature
        # once and use whichever keyword the active client accepts.
        import inspect
        try:
            sig = inspect.signature(client.read_holding_registers)
            slave_kw = {"device_id": slave_id} if "device_id" in sig.parameters else {"slave": slave_id}
        except (TypeError, ValueError):
            slave_kw = {"slave": slave_id}

        # SunSpec header at 40000-40001 must read "SunS"
        r = await asyncio.wait_for(
            client.read_holding_registers(address=40000, count=2, **slave_kw),
            timeout=5,
        )
        if r.isError():
            result["error"] = "Modbus-Fehler beim Lesen des SunSpec-Headers."
            return result
        if r.registers[0] != 0x5375 or r.registers[1] != 0x6E53:
            result["error"] = (
                f"Kein SunSpec-Gerät unter {host}:{port} "
                f"(Header: 0x{r.registers[0]:04X} 0x{r.registers[1]:04X})."
            )
            return result

        # Common Block (Model 1) starts at 40002. Layout:
        #   40002 model_id (=1)  40003 length (=66)
        #   40004..40019 Manufacturer (16 regs / 32 chars)
        #   40020..40035 Model (16 regs)
        r = await asyncio.wait_for(
            client.read_holding_registers(address=40002, count=34, **slave_kw),
            timeout=5,
        )
        if r.isError():
            result["error"] = "Modbus-Fehler beim Lesen des Common Blocks."
            return result
        if r.registers[0] != 1:
            result["error"] = (
                f"Common Block fehlt (Model-ID = {r.registers[0]}, erwartet 1)."
            )
            return result

        manufacturer = _registers_to_string(r.registers[2:18])
        model_name = _registers_to_string(r.registers[18:34])

        result["success"] = True
        result["manufacturer"] = manufacturer
        result["model"] = model_name
        result["is_fronius"] = "fronius" in manufacturer.lower()
        return result
    except Exception as exc:
        result["error"] = f"Verbindungsfehler: {exc}"
        return result
    finally:
        try:
            client.close()
        except Exception:
            pass


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_fronius",
        vol.Required("host"): str,
        vol.Optional("port", default=502): int,
    }
)
@websocket_api.async_response
async def ws_probe_fronius(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Read-only probe of a Fronius Gen24 over Modbus TCP.

    Used by the wizard's "Weiter" step to verify that the entered IP
    actually points at a Fronius inverter before saving the config.
    """
    host = (msg.get("host") or "").strip()
    port = int(msg.get("port") or 502)
    if not host:
        connection.send_result(msg["id"], {
            "success": False,
            "error": "Keine IP-Adresse angegeben.",
        })
        return
    result = await _probe_fronius_modbus(host, port)
    connection.send_result(msg["id"], result)


async def _probe_kostal_modbus(host: str, port: int) -> dict:
    """Read-only probe of a Kostal Plenticore over Modbus TCP (unit 71).

    Reads Productname (768) / Power class (800) to identify the device and
    the battery management mode (1080: 0=internal, 1=ext. digital I/O,
    2=external via Modbus) as onboarding check — external control is the
    installer-only setting the driver needs. Optionally reads SOC (210) and
    battery work capacity (1068); both may fail on inverters without a
    battery and are reported as null then. No writes ever happen here.
    """
    import asyncio
    from .inverter.kostal import (
        BATTERY_MGMT_EXTERNAL_MODBUS,
        KOSTAL_UNIT_ID,
        REG_BATTERY_CAPACITY,
        REG_BATTERY_MGMT_MODE,
        REG_POWER_CLASS,
        REG_PRODUCTNAME,
        REG_SOC,
        registers_to_float,
        registers_to_string,
    )

    result: dict = {"success": False}
    try:
        from pymodbus.client import AsyncModbusTcpClient
    except ImportError:
        result["error"] = "pymodbus nicht installiert."
        return result

    client = AsyncModbusTcpClient(host, port=port)
    try:
        try:
            await asyncio.wait_for(client.connect(), timeout=5)
        except asyncio.TimeoutError:
            result["error"] = f"Timeout beim Verbindungsaufbau zu {host}:{port}."
            return result
        if not client.connected:
            result["error"] = f"Keine Modbus-TCP-Verbindung zu {host}:{port}."
            return result

        import inspect
        try:
            sig = inspect.signature(client.read_holding_registers)
            slave_kw = (
                {"device_id": KOSTAL_UNIT_ID}
                if "device_id" in sig.parameters
                else {"slave": KOSTAL_UNIT_ID}
            )
        except (TypeError, ValueError):
            slave_kw = {"slave": KOSTAL_UNIT_ID}

        async def _read(address: int, count: int):
            r = await asyncio.wait_for(
                client.read_holding_registers(
                    address=address, count=count, **slave_kw
                ),
                timeout=5,
            )
            return None if r.isError() else r.registers

        regs = await _read(REG_PRODUCTNAME, 32)
        if regs is None:
            result["error"] = (
                "Modbus-Fehler beim Lesen des Produktnamens — ist Modbus TCP "
                "im Kostal-Webserver aktiviert (Port 1502)?"
            )
            return result
        product = registers_to_string(regs)

        power_class_regs = await _read(REG_POWER_CLASS, 32)
        power_class = (
            registers_to_string(power_class_regs)
            if power_class_regs is not None
            else ""
        )

        mgmt_regs = await _read(REG_BATTERY_MGMT_MODE, 1)
        mgmt_mode = mgmt_regs[0] if mgmt_regs else None

        soc_regs = await _read(REG_SOC, 2)
        soc = round(registers_to_float(soc_regs), 1) if soc_regs else None

        cap_regs = await _read(REG_BATTERY_CAPACITY, 2)
        capacity_kwh = None
        if cap_regs:
            cap_raw = registers_to_float(cap_regs)
            # Spec documents Wh; guard against firmwares reporting kWh.
            capacity_kwh = round(
                cap_raw / 1000.0 if cap_raw > 1000 else cap_raw, 2
            )

        product_upper = product.upper()
        result["success"] = True
        result["product"] = product
        result["power_class"] = power_class
        result["is_kostal"] = (
            "PLENTICORE" in product_upper or "KOSTAL" in product_upper
        )
        result["battery_mgmt_mode"] = mgmt_mode
        result["battery_control_external"] = (
            mgmt_mode == BATTERY_MGMT_EXTERNAL_MODBUS
        )
        result["soc"] = soc
        result["battery_capacity_kwh"] = capacity_kwh
        return result
    except Exception as exc:
        result["error"] = f"Verbindungsfehler: {exc}"
        return result
    finally:
        try:
            client.close()
        except Exception:
            pass


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_kostal",
        vol.Required("host"): str,
        vol.Optional("port", default=1502): int,
    }
)
@websocket_api.async_response
async def ws_probe_kostal(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Read-only probe of a Kostal Plenticore over Modbus TCP.

    Used by the wizard's "Weiter" step to verify the entered IP points at a
    Kostal inverter and to report whether external battery control (the
    installer-only service-menu setting) is already active.
    """
    host = (msg.get("host") or "").strip()
    port = int(msg.get("port") or 1502)
    if not host:
        connection.send_result(msg["id"], {
            "success": False,
            "error": "Keine IP-Adresse angegeben.",
        })
        return
    result = await _probe_kostal_modbus(host, port)
    connection.send_result(msg["id"], result)


async def _probe_sma_modbus(host: str, port: int) -> dict:
    """Read-only probe of an SMA inverter over Modbus TCP (unit 3).

    Reads device class/type + serial (30051/30053/30057), battery SOC
    (30845) and current battery powers (31393/31395) for a reachability
    and plausibility check, plus CmpBMS.OpMod (40236) to verify the
    control register exists on this firmware (beta checklist item 2 —
    some devices use 41259 instead). Never writes anything.
    """
    import asyncio

    from .inverter.sma import (
        REG_BATTERY_CHARGE_W,
        REG_BATTERY_DISCHARGE_W,
        REG_BATTERY_SOC,
        REG_CMPBMS_OPMOD,
        REG_DEVICE_TYPE,
        REG_SERIAL,
        SMA_UNIT_ID,
        U32_NAN,
        registers_to_u32,
    )

    REG_DEVICE_CLASS = 30051  # U32 enum — 8001=Solar-WR, 8007=Batterie-WR

    result: dict = {"success": False}
    try:
        from pymodbus.client import AsyncModbusTcpClient
    except ImportError:
        result["error"] = "pymodbus nicht installiert."
        return result

    client = AsyncModbusTcpClient(host, port=port)
    try:
        try:
            await asyncio.wait_for(client.connect(), timeout=5)
        except asyncio.TimeoutError:
            result["error"] = f"Timeout beim Verbindungsaufbau zu {host}:{port}."
            return result
        if not client.connected:
            result["error"] = f"Keine Modbus-TCP-Verbindung zu {host}:{port}."
            return result

        import inspect
        try:
            sig = inspect.signature(client.read_holding_registers)
            slave_kw = (
                {"device_id": SMA_UNIT_ID}
                if "device_id" in sig.parameters
                else {"slave": SMA_UNIT_ID}
            )
        except (TypeError, ValueError):
            slave_kw = {"slave": SMA_UNIT_ID}

        async def _read_u32(address: int) -> int | None:
            try:
                r = await asyncio.wait_for(
                    client.read_holding_registers(
                        address=address, count=2, **slave_kw
                    ),
                    timeout=5,
                )
            except asyncio.TimeoutError:
                return None
            if r.isError():
                return None
            value = registers_to_u32(r.registers)
            return None if value == U32_NAN else value

        serial = await _read_u32(REG_SERIAL)
        if serial is None:
            result["error"] = (
                "Modbus-Fehler beim Lesen der Seriennummer — ist der "
                "Modbus-TCP-Server im SMA-Webinterface aktiviert (Port 502)?"
            )
            return result

        device_class = await _read_u32(REG_DEVICE_CLASS)
        device_type = await _read_u32(REG_DEVICE_TYPE)
        soc = await _read_u32(REG_BATTERY_SOC)
        charge_w = await _read_u32(REG_BATTERY_CHARGE_W)
        discharge_w = await _read_u32(REG_BATTERY_DISCHARGE_W)
        # CmpBMS.OpMod readable → the 40236 control path exists on this
        # firmware. Read-only check; a failure is a warning, not a blocker
        # (alternate address 41259 — see driver docstring).
        opmod = await _read_u32(REG_CMPBMS_OPMOD)

        result["success"] = True
        result["is_sma"] = serial > 0
        result["serial"] = serial
        result["device_class"] = device_class
        result["device_type"] = device_type
        result["soc"] = soc
        result["battery_charge_w"] = charge_w
        result["battery_discharge_w"] = discharge_w
        result["has_battery"] = soc is not None
        result["opmod_register_ok"] = opmod is not None
        result["opmod"] = opmod
        return result
    except Exception as exc:
        result["error"] = f"Verbindungsfehler: {exc}"
        return result
    finally:
        try:
            client.close()
        except Exception:
            pass


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_sma",
        vol.Required("host"): str,
        vol.Optional("port", default=502): int,
    }
)
@websocket_api.async_response
async def ws_probe_sma(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Read-only probe of an SMA inverter over Modbus TCP.

    Used by the wizard's "Weiter" step to verify the entered IP points at
    an SMA device with battery, and whether the CmpBMS control register
    (40236) exists on this firmware.
    """
    host = (msg.get("host") or "").strip()
    port = int(msg.get("port") or 502)
    if not host:
        connection.send_result(msg["id"], {
            "success": False,
            "error": "Keine IP-Adresse angegeben.",
        })
        return
    result = await _probe_sma_modbus(host, port)
    connection.send_result(msg["id"], result)


ACTIVITY_LOG_MAX_SEITE = 500

# Mindestpause zwischen zwei erzwungenen Abrufen einer Quelle für Nicht-Admins.
# „Jetzt holen" ist ein Knopf in den Einstellungen; ohne Bremse könnte jeder
# angemeldete Benutzer per Schleife fremde Dienste (RIS, OeMAG, aWATTar,
# Open-Meteo …) in unserem Namen fluten — die drosseln mit HTTP 429 und
# sperren dann auch den regulären Abruf. Admins bleiben ungebremst.
REFRESH_PAUSE_S = 60.0
_letzter_refresh: dict[str, float] = {}


def _refresh_erlaubt(connection: Any, msg: dict, quelle: str) -> bool:
    """Darf ``refresh: true`` dieser Nachricht wirklich einen Abruf erzwingen?

    Für Nicht-Admins höchstens einmal je ``REFRESH_PAUSE_S`` und Quelle —
    über alle Benutzer hinweg, denn geschützt wird die Quelle. Ein
    gedrosselter Aufruf antwortet trotzdem, mit dem vorhandenen Stand.
    """
    if not msg.get("refresh"):
        return False
    jetzt = time.monotonic()
    if not _ist_admin(connection):
        zuletzt = _letzter_refresh.get(quelle)
        if zuletzt is not None and jetzt - zuletzt < REFRESH_PAUSE_S:
            _LOGGER.debug("Abruf %s gedrosselt (Nicht-Admin, %.0f s)", quelle, jetzt - zuletzt)
            return False
    _letzter_refresh[quelle] = jetzt
    return True


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_activity_log",
        # Der Puffer fasst 5000 Einträge; mehr als 500 auf einmal braucht das
        # Panel nie (es lädt je 100), und jede Seite wird ganz kopiert.
        vol.Optional("offset", default=0): vol.All(int, vol.Range(min=0)),
        vol.Optional("limit", default=100): vol.All(int, vol.Range(min=1, max=500)),
    }
)
@websocket_api.async_response
async def ws_get_activity_log(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Return a page of the activity log (newest first)."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    log = data.get("activity_log")
    if not log:
        connection.send_result(msg["id"], {"entries": [], "total": 0})
        return

    total = len(log)
    # Convert deque to list in reverse (newest first), then slice
    all_entries = list(reversed(log))
    # Noch einmal geklemmt: Ein negativer Offset zählte in Python von hinten.
    offset = max(0, int(msg.get("offset") or 0))
    limit_roh = msg.get("limit")
    limit = 100 if limit_roh is None else min(ACTIVITY_LOG_MAX_SEITE, max(1, int(limit_roh)))
    page = all_entries[offset:offset + limit]
    connection.send_result(msg["id"], {
        "entries": page,
        "total": total,
        "offset": offset,
        "has_more": offset + limit < total,
    })


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_netzentgelte",
        vol.Optional("refresh"): bool,
    }
)
@websocket_api.async_response
async def ws_get_netzentgelte(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Netznutzungsentgelt je Netzbereich (Netzebene 7) samt Herkunft.

    Für das Netzbereich-Dropdown und die Anzeige „Netzgebühr laut
    Verordnung". Die Werte kommen aus dem RIS (netzentgelt.py); Stand,
    Quelle und Alter stehen dabei, damit ein veralteter Satz auffällt.
    ``refresh`` erzwingt einen Abruf. Ohne Anbieter (sollte nicht vorkommen,
    er wird vor dem Assistenten angelegt) antwortet der eingebaute
    Schnappschuss.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("netzentgelt")
    if provider is None:
        from .netzentgelt import SNAPSHOT, tabelle_status

        connection.send_result(
            msg["id"], tabelle_status(SNAPSHOT, None, "Anbieter nicht geladen")
        )
        return

    if _refresh_erlaubt(connection, msg, "netzentgelt"):
        await provider.async_fetch(force=True)
    connection.send_result(msg["id"], provider.status())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_peakshare_communities",
    }
)
@websocket_api.async_response
async def ws_get_peakshare_communities(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Return list of PeakShare community names for the dropdown."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    from .peakshare import PeakShareProvider

    peakshare = data.get("peakshare")
    # Mit energy agent als Quelle liegt dessen Provider auf diesem Platz —
    # wer gerade zurück auf PeakShare schaltet, bekäme sonst die Namen von
    # energy agent statt der PeakShare-Liste (19.11.2026).
    if not isinstance(peakshare, PeakShareProvider):
        peakshare = None
    communities = peakshare.get_communities() if peakshare else []
    if not communities:
        communities = await _peakshare_namen_holen(hass, peakshare)

    connection.send_result(msg["id"], {"communities": communities})


# Namensliste für den Assistenten, wenn kein PeakShare-Provider läuft (oder
# seiner leer ist). Ohne Zwischenspeicher holte jeder Aufruf — auch eines
# Nicht-Admins in einer Schleife — frisch beim PeakShare-Server des Vereins
# (Sicherheits-Review N3, 13.12.2026). Über alle Benutzer hinweg, denn
# geschützt wird die Quelle; ein Fehlschlag darf nach einer Minute erneut.
PEAKSHARE_NAMEN_FRISCH_S = 600.0
PEAKSHARE_NAMEN_NEUVERSUCH_S = 60.0
_peakshare_namen: dict[str, Any] = {"zeit": None, "namen": []}
_peakshare_namen_sperre = asyncio.Lock()


async def _peakshare_namen_holen(hass: HomeAssistant, peakshare: Any) -> list[str]:
    async with _peakshare_namen_sperre:
        zeit = _peakshare_namen["zeit"]
        namen = list(_peakshare_namen["namen"])
        if zeit is not None:
            alter = time.monotonic() - zeit
            if alter < (PEAKSHARE_NAMEN_FRISCH_S if namen else PEAKSHARE_NAMEN_NEUVERSUCH_S):
                return namen
        if peakshare is not None:
            await peakshare.async_fetch()
            namen = peakshare.get_communities()
        else:
            # Noch kein Provider (Assistent): einmalig direkt holen.
            from .peakshare import PeakShareProvider

            temp = PeakShareProvider(hass, "temp")
            api_data = await temp.async_fetch()
            namen = [
                c["name"]
                for c in (api_data or {}).get("communities", [])
                if isinstance(c, dict) and "name" in c
            ]
        _peakshare_namen["zeit"] = time.monotonic()
        _peakshare_namen["namen"] = list(namen)
        return list(namen)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_peakshare_data",
    }
)
@websocket_api.async_response
async def ws_get_peakshare_data(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Return PeakShare forecast data for dashboard display."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    peakshare = data.get("peakshare")
    config = dict(entry.data)
    community_name = config.get("peakshare_community", "BEG")
    # Beide konfigurierten Gemeinschaften — der Fahrplan rechnet mit beiden,
    # also gehören auch beide ins Diagramm. Ein Abruf hat ohnehin alle geholt.
    namen = [community_name]
    zweite = config.get("peakshare_community_2")
    if zweite and zweite != community_name:
        namen.append(zweite)

    if not peakshare or not peakshare._cache:
        connection.send_result(msg["id"], {
            "community": community_name,
            "intervals": [],
            "communities": [
                {"name": n, "intervals": [], "warnings": []} for n in namen
            ],
            "cache_age_minutes": None,
            "discharge_plan": None,
        })
        return

    # Viertelstundenwerte über 48 Stunden, direkt aus der API (V2). Der
    # Planungshorizont ist damit vollständig abgedeckt — die Wiederholung des
    # Tagesverlaufs, die V1 nötig machte, gibt es nicht mehr. Jeder Eintrag
    # trägt ``saldoKwh``: positiv = Bedarf, negativ = Überschuss.
    serien = [
        {
            "name": name,
            "intervals": peakshare.get_intervals(name),
            "warnings": peakshare.get_warnings(name),
        }
        for name in namen
    ]
    intervals = serien[0]["intervals"]

    # Cache age
    cache_age = None
    if peakshare._cache_time:
        from datetime import datetime, timezone
        age_sec = (datetime.now(timezone.utc) - peakshare._cache_time).total_seconds()
        cache_age = round(age_sec / 60)

    # Kein Entladefenster mehr — die Steuerung übernimmt der Fahrplan.
    # ``intervals`` bleibt zusätzlich die erste Gemeinschaft: die Datenansicht
    # im Panel liest sie so.
    connection.send_result(msg["id"], {
        "community": community_name,
        "intervals": intervals,
        "communities": serien,
        "cache_age_minutes": cache_age,
        "discharge_plan": None,
    })


@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/get_bilanz"}
)
@websocket_api.async_response
async def ws_get_bilanz(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Was die PV gebracht hat — heute, diesen Monat, dieses Jahr.

    Dieselben Zahlen wie die Sensoren, aber in einem Zug: Das Panel braucht
    für seine Karte sechs Werte plus die Aufschlüsselung des Tages, und sechs
    Entitäten einzeln über den Zustandsspeicher zu suchen wäre umständlich und
    von den Anzeigenamen abhängig.

    ``opt_vorteil`` ist in ``pv_ersparnis`` bereits enthalten — die Karte weist
    ihn als Anteil aus, nicht als Summanden.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    bilanz = data.get("bilanz")
    if bilanz is None:
        connection.send_result(msg["id"], {"verfuegbar": False})
        return

    runner = data.get("schedule")
    inputs = getattr(runner, "last_inputs", None)
    try:
        heute = bilanz.heute(inputs)
    except Exception:  # noqa: BLE001 - Anzeige darf nie den Zugriff kippen
        _LOGGER.exception("Bilanz: Tageswerte nicht berechenbar")
        connection.send_result(msg["id"], {"verfuegbar": False})
        return

    from homeassistant.util import dt as dt_util

    jetzt = dt_util.now()
    # Schluessel nach Bilanztag (04:00–04:00), nicht nach Kalender: um 02:00
    # am 1. laeuft noch der letzte Tag des Vormonats.
    monat_key, jahr_key = bilanz.zeitraum_schluessel(jetzt)

    def _zeitraum(feld: str) -> dict:
        heute_wert = heute.get(feld)
        return {
            "heute": heute_wert,
            "monat": round(
                bilanz.summe(feld, monat=monat_key) + float(heute_wert or 0.0), 2
            ),
            "jahr": round(
                bilanz.summe(feld, jahr=jahr_key) + float(heute_wert or 0.0), 2
            ),
        }

    # Entity-IDs der Bilanz-Sensoren, damit die Karte ihre Zahlen auf den
    # jeweiligen Verlauf verlinken kann. Über die unique_id aufgelöst statt
    # geraten — die Entitäten können umbenannt worden sein.
    entities: dict[str, dict[str, str]] = {}
    try:
        from homeassistant.helpers import entity_registry as er

        registry = er.async_get(hass)
        for feld in ("pv_ersparnis", "opt_vorteil"):
            je_zeitraum: dict[str, str] = {}
            for zeitraum in ("heute", "monat", "jahr"):
                unique_id = f"{DOMAIN}_{entry.entry_id}_bilanz_{feld}_{zeitraum}"
                entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
                if entity_id:
                    je_zeitraum[zeitraum] = entity_id
            if je_zeitraum:
                entities[feld] = je_zeitraum
    except Exception:  # noqa: BLE001 - ohne Registry eben keine Links
        _LOGGER.debug("Bilanz: Sensor-Entities nicht auflösbar", exc_info=True)

    connection.send_result(msg["id"], {
        "verfuegbar": True,
        "pv_ersparnis": _zeitraum("pv_ersparnis"),
        "opt_vorteil": _zeitraum("opt_vorteil"),
        "heute": heute,
        "bilanztag": bilanz.datum_heute or None,
        "waehrung": getattr(hass.config, "currency", None) or "EUR",
        "entities": entities,
        # Ohne abgeschlossene Tage sind Monat und Jahr identisch mit heute.
        "archiv": {
            "monat": bilanz.hat_archiv(monat=monat_key),
            "jahr": bilanz.hat_archiv(jahr=jahr_key),
        },
    })


_ZEITRAUM_DATUM = vol.Match(r"^\d{4}(-\d{2}(-\d{2})?)?$")


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_einspeisung",
        vol.Optional("zeitraum", default="heute"): vol.In(["heute", "monat", "jahr", "gesamt"]),
        # Welcher Tag, Monat oder Jahr: YYYY-MM-DD, YYYY-MM oder YYYY.
        vol.Optional("datum"): _ZEITRAUM_DATUM,
    }
)
@websocket_api.async_response
async def ws_get_einspeisung(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Was ins Netz ging — für die Einspeise-Karte.

    Energie statt Geld: eingespeist, davon aus der Batterie (Viertelstunden
    ohne PV), davon von der Gemeinschaft aufgenommen, Zyklen, Autarkie und
    Eigenverbrauch, dazu der Vergleich mit dem Standardbetrieb und die Reihe
    fürs Chart. Die Geldwerte stehen in ``get_bilanz`` — hier bewusst nur
    der Erlös je kWh, damit nichts doppelt neben der Bilanz-Karte steht.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    bilanz = data.get("bilanz")
    if bilanz is None:
        connection.send_result(msg["id"], {"verfuegbar": False})
        return

    from homeassistant.util import dt as dt_util

    inputs = getattr(data.get("schedule"), "last_inputs", None)
    try:
        ergebnis = bilanz.einspeisung(
            msg["zeitraum"], dt_util.now(), inputs, msg.get("datum")
        )
    except Exception:  # noqa: BLE001 - Anzeige darf nie den Zugriff kippen
        _LOGGER.exception("Einspeisung: Werte nicht berechenbar")
        connection.send_result(msg["id"], {"verfuegbar": False})
        return
    connection.send_result(msg["id"], {"verfuegbar": True, **ergebnis})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_bezug",
        vol.Optional("zeitraum", default="heute"): vol.In(["heute", "monat", "jahr", "gesamt"]),
        vol.Optional("datum"): _ZEITRAUM_DATUM,
    }
)
@websocket_api.async_response
async def ws_get_bezug(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Was aus dem Netz kam und was es gekostet hat — für die Bezugs-Karte."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    bilanz = data.get("bilanz")
    if bilanz is None:
        connection.send_result(msg["id"], {"verfuegbar": False})
        return

    from homeassistant.util import dt as dt_util

    inputs = getattr(data.get("schedule"), "last_inputs", None)
    try:
        ergebnis = bilanz.bezug(msg["zeitraum"], dt_util.now(), inputs, msg.get("datum"))
    except Exception:  # noqa: BLE001 - Anzeige darf nie den Zugriff kippen
        _LOGGER.exception("Bezug: Werte nicht berechenbar")
        connection.send_result(msg["id"], {"verfuegbar": False})
        return
    connection.send_result(msg["id"], {"verfuegbar": True, **ergebnis})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_spitze",
        vol.Optional("monat"): vol.Match(r"^\d{4}-\d{2}$"),
    }
)
@websocket_api.async_response
async def ws_get_spitze(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Karte „Bezugsspitze & Spitzenkappung": ein Monat auf einen Blick."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    spitze = data.get("leistungsspitze")
    if spitze is None:
        connection.send_result(msg["id"], {"verfuegbar": False})
        return
    try:
        ergebnis = spitze_karte(data, msg.get("monat"))
    except Exception:  # noqa: BLE001 - Anzeige darf nie den Zugriff kippen
        _LOGGER.exception("Bezugsspitze: Karte nicht berechenbar")
        connection.send_result(msg["id"], {"verfuegbar": False})
        return
    connection.send_result(msg["id"], {"verfuegbar": True, **ergebnis})


def spitze_karte(data: dict, monat: str | None, jetzt: Any = None) -> dict[str, Any]:
    """Alles, was die Karte zeigt — gerechnet, nicht zusammengesucht im Panel.

    Laufender Monat: Spitze, laufende Viertelstunde, Schwelle, Stand der
    Spitzenkappung (Batterie und Verbraucher). Vergangener Monat: seine
    Spitze aus dem Verlauf und die Tagesspitzen aus dem Bilanzarchiv.
    """
    from datetime import datetime as _dt, timezone as _tz

    from .leistungsspitze import (
        LEISTUNGSPREIS_ANTEIL,
        LEISTUNGSPREIS_QUELLE,
        UMSTELLUNG,
        monat_von,
        netzkosten_monat,
    )
    from .schedule import _steuert_gerade
    from .sensor import _kappung_batterie
    from .spitzenkappung import CONF_SPITZENKAPPUNG_ENABLED, grenze_aus_config, schwelle_kw

    spitze = data["leistungsspitze"]
    jetzt = jetzt or _dt.now(_tz.utc)
    # Der laufende Monat nach der Uhr: Die Leistungsspitze rollt erst mit
    # der ersten abgeschlossenen Viertelstunde des neuen Monats weiter —
    # bis dahin ist ihre Spitze die des Vormonats.
    laufender = monat_von(jetzt)
    verlauf = dict(spitze.verlauf)
    if spitze.monat and spitze.monat != laufender and spitze.spitze:
        verlauf.setdefault(spitze.monat, spitze.spitze)
    aktuelle = spitze.spitze if spitze.monat == laufender else None
    monat = monat or laufender
    ist_laufend = monat == laufender
    eintrag = aktuelle if ist_laufend else verlauf.get(monat)
    monate = sorted(set(verlauf) | {laufender})
    config = data.get("config") or {}

    bilanz = data.get("bilanz")
    tage = bilanz.tagesspitzen(monat) if bilanz is not None else []
    if bilanz is not None:
        archiv = sorted(getattr(bilanz, "_tage", {}) or {})
        if archiv:
            monate = sorted(set(monate) | {archiv[0][:7]})

    ergebnis: dict[str, Any] = {
        "monat": monat,
        "laufend_monat": laufender,
        "aeltester": monate[0],
        "neuester": laufender,
        "spitze": None if not eintrag else {
            "kw": eintrag.get("kw"),
            "start": eintrag.get("start"),
            "vollstaendig": eintrag.get("vollstaendig"),
        },
        "netzkosten": netzkosten_monat(eintrag.get("kw") if eintrag else None),
        "tage": tage,
        "grenze_kw": grenze_aus_config(config),
        # Ob überhaupt gekappt wird — ohne Funktion zeigt die Karte keine
        # Grenze, sie wäre nur der Vorgabewert.
        "kappung_an": bool(config.get(CONF_SPITZENKAPPUNG_ENABLED)),
        # Termine und Aufteilung gelten unabhängig von einer Spitze.
        "tarif": {
            "umstellung": dict(UMSTELLUNG),
            "anteil_pct": [{"ab": j, "pct": p} for j, p in LEISTUNGSPREIS_ANTEIL],
            "quelle": LEISTUNGSPREIS_QUELLE,
        },
    }
    if ist_laufend:
        ergebnis["laufend"] = spitze.laufend(jetzt)
        ergebnis["letzte"] = spitze.letzte_viertelstunde
        ergebnis["schwelle_kw"] = schwelle_kw(
            ergebnis["grenze_kw"], (eintrag or {}).get("kw")
        )
        kappung = data.get("spitzenkappung")
        if kappung is not None and kappung.aktiv:
            executor = data.get("executor")
            aktion = getattr(executor, "last_action", None) if executor is not None else None
            ergebnis["kappung"] = {
                **kappung.status(),
                "verbraucher": kappung.verbraucher_status(jetzt),
                "batterie": _kappung_batterie(data),
                # Modus Ein ohne Pause — sonst greift keine der beiden Stufen.
                "steuert": _steuert_gerade(data),
                # Was der Executor gerade fährt: Bei einer geplanten
                # Einspeisung oder Netzladung ruht die Batterie-Stufe.
                "plan_aktion": getattr(aktion, "kind", None),
            }
            soc = None
            executor = data.get("executor")
            if executor is not None:
                try:
                    soc = executor._batterie_soc_pct()
                except Exception:  # noqa: BLE001
                    soc = None
            ergebnis["kappung"]["soc_pct"] = soc
        else:
            ergebnis["kappung"] = None
    return ergebnis


# ---------------------------------------------------------------------------
# Befristeter Eingriff: Pause
# ---------------------------------------------------------------------------

async def _override_sofort_wirken(data: dict) -> None:
    """Nicht bis zum nächsten Takt warten — der Nutzer hat gerade geklickt."""
    try:
        lauf = data.get("_run_cycle")
        if lauf is not None:
            await lauf()
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Override: Sofortlauf fehlgeschlagen")


@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/get_override"}
)
@websocket_api.async_response
async def ws_get_override(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    override = data.get("override")
    if override is None:
        connection.send_result(msg["id"], {"aktiv": False})
        return
    from homeassistant.util import dt as dt_util

    connection.send_result(msg["id"], override.to_dict(dt_util.now()))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/set_override",
        # Grenzen wie in override.py (MIN/MAX_STUNDEN, MIN/MAX_PAUSE_SOC_PCT)
        vol.Optional("stunden"): vol.All(vol.Coerce(float), vol.Range(min=0.25, max=48)),
        vol.Optional("bis_soc_pct"): vol.All(vol.Coerce(float), vol.Range(min=50, max=100)),
    }
)
@websocket_api.async_response
async def ws_set_override(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Pause setzen — für eine Dauer, bis zu einem Ladestand oder beides.

    Ersetzt eine laufende Pause.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    override = data.get("override")
    if override is None:
        connection.send_error(msg["id"], "not_ready", "Override nicht initialisiert")
        return
    if msg.get("stunden") is None and msg.get("bis_soc_pct") is None:
        connection.send_error(
            msg["id"], "invalid_format", "Pause braucht stunden oder bis_soc_pct"
        )
        return
    from homeassistant.util import dt as dt_util

    await override.async_pause(
        msg.get("stunden"), dt_util.now(), bis_soc_pct=msg.get("bis_soc_pct")
    )
    # Erst der Sofortlauf, dann die Antwort: Steht die Batterie schon über
    # dem Ziel, hat der Guard-Lauf die Pause gerade wieder beendet — das
    # Panel soll dann keinen Banner zeigen.
    await _override_sofort_wirken(data)
    connection.send_result(msg["id"], override.to_dict(dt_util.now()))


@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/clear_override"}
)
@websocket_api.async_response
async def ws_clear_override(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    override = data.get("override")
    if override is not None:
        await override.async_aufheben()
        await _override_sofort_wirken(data)
    connection.send_result(msg["id"], {"aktiv": False})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_oemag_tarif",
        vol.Optional("refresh"): bool,
        vol.Optional("schaetzung"): bool,
    }
)
@websocket_api.async_response
async def ws_get_oemag_tarif(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Monatlicher Einspeisetarif der OeMAG samt Alter und letztem Fehler.

    Das Panel zeigt beides an: der Wert kommt aus einer HTML-Tabelle, und wenn
    die Seite umgebaut wird, bleibt der letzte gelesene Wert stehen. Ohne Alter
    wäre das nicht zu erkennen. ``refresh`` erzwingt einen Abruf — für den
    Knopf „Jetzt holen" in den Einstellungen.

    ``schaetzung`` rechnet zusätzlich den laufenden Monat hoch
    (oemag_schaetzung.py) — nur auf Wunsch des Panels, weil das drei fremde
    Abrufe kostet; ohne ``refresh`` gilt dabei die Drei-Stunden-Frist. Der
    Stand der Hochrechnung steht immer unter ``schaetzung`` in der Antwort,
    auch ohne neuen Abruf.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("oemag")
    if provider is None:
        connection.send_result(
            msg["id"], {"preis": None, "fehler": "Anbieter nicht geladen"}
        )
        return

    refresh = _refresh_erlaubt(connection, msg, "oemag")
    if refresh:
        await provider.async_fetch(force=True)

    ergebnis = provider.status()
    schaetzer = data.get("oemag_schaetzung")
    ergebnis["schaetzung"] = None
    if schaetzer is not None:
        if msg.get("schaetzung"):
            await schaetzer.async_fetch(force=refresh)
        ergebnis["schaetzung"] = schaetzer.status()
    connection.send_result(msg["id"], ergebnis)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_spot_preis",
        vol.Optional("refresh"): bool,
    }
)
@websocket_api.async_response
async def ws_get_spot_preis(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Spotpreis-Status: aktueller Preis, Datenreichweite, Alter, Fehler.

    ``refresh`` erzwingt einen Abruf — für den Knopf „Jetzt holen" in den
    Einstellungen, auch solange die Quelle noch nicht auf Spot umgestellt ist.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("spot")
    if provider is None:
        connection.send_result(
            msg["id"], {"preis": None, "fehler": "Anbieter nicht geladen"}
        )
        return

    if _refresh_erlaubt(connection, msg, "spot"):
        await provider.async_fetch(force=True)
    elif provider.preis_jetzt() is None:
        # Erstes Öffnen im Panel: ohne Daten wäre der Status eine leere
        # Behauptung — einmal holen, die Frische-Frist drosselt Wiederholungen.
        await provider.async_fetch()

    connection.send_result(msg["id"], provider.status())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_gemeinschaftstarif",
        vol.Optional("refresh"): bool,
        # Die im Formular gewählten, evtl. noch nicht gespeicherten Namen.
        vol.Optional("peakshare_community"): vol.Any(str, None),
        vol.Optional("peakshare_community_2"): vol.Any(str, None),
    }
)
@websocket_api.async_response
async def ws_get_gemeinschaftstarif(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Tarife der Gemeinschaften vom Server (gemeinschaftstarif.py).

    Je gewählter Gemeinschaft mit Server-Eintrag: der heute gültige Tarif,
    das Nachtfenster nach heutigem Sonnenstand und ein angekündigter
    nächster Tarif; dazu Alter des Abrufs und letzter Fehler. Ohne je
    geholte Daten wird einmal geholt, ``refresh`` erzwingt einen Abruf.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("gemeinschaftstarif")
    if provider is None:
        connection.send_result(
            msg["id"], {"gemeinschaften": [], "namen": [], "fehler": "Anbieter nicht geladen"}
        )
        return

    if _refresh_erlaubt(connection, msg, "gemeinschaftstarif"):
        await provider.async_fetch(erzwingen=True)
    elif not provider.daten:
        await provider.async_fetch()

    config = dict(data.get("config") or {})
    for key in ("peakshare_community", "peakshare_community_2"):
        if key in msg:
            config[key] = msg[key] or ""
    from homeassistant.util import dt as dt_util

    connection.send_result(msg["id"], provider.status(config, dt_util.now().date()))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_awattar_sunny",
        vol.Optional("refresh"): bool,
    }
)
@websocket_api.async_response
async def ws_get_awattar_sunny(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Monatstarif aWATTar SUNNY: Wert je Vertragsvariante, Monat, Herkunft, Alter.

    Beide Varianten („neu"/„alt") stehen in der Antwort, das Panel zeigt die
    gewählte — auch eine noch nicht gespeicherte Auswahl. ``refresh`` erzwingt
    einen Abruf (Knopf „Jetzt holen"); ohne Daten wird beim ersten Öffnen
    einmal geholt, die Frische-Frist drosselt Wiederholungen.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("awattar_sunny")
    if provider is None:
        connection.send_result(
            msg["id"], {"neu": None, "alt": None, "fehler": "Anbieter nicht geladen"}
        )
        return

    if _refresh_erlaubt(connection, msg, "awattar_sunny"):
        await provider.async_fetch(force=True)
    elif not provider.hat_daten():
        await provider.async_fetch()

    connection.send_result(msg["id"], provider.status())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_energie_ag",
        vol.Optional("refresh"): bool,
        vol.Optional("abschlag"): vol.Any(float, int, str, None),
    }
)
@websocket_api.async_response
async def ws_get_energie_ag(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Energie AG „Team Sonne Float": Referenzmarktwert, beide Varianten, Alter.

    Beide Preisvarianten stehen in der Antwort, das Panel zeigt die gewählte —
    auch eine noch nicht gespeicherte Auswahl. Dasselbe gilt für ``abschlag``:
    Wird er übergeben, rechnet die Antwort damit, sodass die Vorschau schon
    beim Tippen stimmt. ``refresh`` erzwingt einen Abruf („Jetzt holen").

    Die Hochrechnung des laufenden Monats steht unter ``schaetzung``; sie
    kommt aus dem OeMAG-Schätzer und ist nur da, wenn der gelaufen ist.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    provider = data.get("energie_ag")
    if provider is None:
        connection.send_result(
            msg["id"],
            {"float": None, "loyal_float": None, "fehler": "Anbieter nicht geladen"},
        )
        return

    if _refresh_erlaubt(connection, msg, "energie_ag"):
        await provider.async_fetch(force=True)
        # Die Hochrechnung teilt sich den OeMAG-Schätzer — „Jetzt holen" soll
        # auch sie auffrischen, sonst bleibt die Vorschau leer.
        schaetzer = data.get("oemag_schaetzung")
        if schaetzer is not None:
            try:
                await schaetzer.async_fetch()
            except Exception:  # noqa: BLE001 — der Monatswert steht trotzdem
                _LOGGER.debug("OeMAG-Hochrechnung: Abruf fehlgeschlagen", exc_info=True)
    elif not provider.hat_daten():
        await provider.async_fetch()

    abschlag = msg.get("abschlag")
    if abschlag is None:
        abschlag = (data.get("config") or {}).get("energie_ag_abschlag")
    connection.send_result(msg["id"], provider.status(abschlag))


def _consumption_status_payload(coordinator) -> dict:
    return {
        "last_refresh": coordinator.last_update_iso,
        "duration_ms": coordinator.last_duration_ms,
        "stats_count": coordinator.stats_count,
        "lookback_weeks": coordinator.lookback_weeks,
        "is_running": coordinator.is_running,
    }


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_pvprognose",
        vol.Optional("refresh"): bool,
    }
)
@websocket_api.async_response
async def ws_get_pvprognose(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Stand der eigenen PV-Prognose (pvprognose/): Flächen, Standort,
    Tagessummen, Alter der Wetterdaten, letzter Fehler.

    ``refresh`` erzwingt einen Abruf bei Open-Meteo — für „Jetzt holen" in
    den Einstellungen. Ohne konfigurierte Flächen antwortet der Provider
    mit seinem Fehlertext, nicht mit einem Fehler des Befehls: das Panel
    zeigt ihn als Zeile an.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    provider = data.get("pvprognose")
    if provider is None:
        connection.send_result(
            msg["id"], {"tage_kwh": None, "fehler": "Anbieter nicht geladen"}
        )
        return
    if _refresh_erlaubt(connection, msg, "pvprognose"):
        await provider.async_fetch(force=True)
    connection.send_result(msg["id"], provider.status())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_prognosevergleich",
        vol.Optional("datum"): str,
    }
)
@websocket_api.async_response
async def ws_get_prognosevergleich(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Prognosevergleich fürs Dashboard: Übersicht aller Tage, Zusammenfassung
    über die vollständigen Tage, ein Tag im Detail (``datum``, sonst der
    jüngste). Lesend, deshalb offen — wie die anderen Karten."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    from .prognosevergleich import vergleich_aktiv

    aktiv = vergleich_aktiv(data.get("config") or {})
    vergleich = data.get("prognosevergleich")
    if vergleich is None:
        connection.send_result(
            msg["id"],
            {"aktiv": aktiv, "tage": [], "uebersicht": [], "tag": None, "fehler": "nicht geladen"},
        )
        return
    ergebnis = vergleich.status(msg.get("datum"))
    ergebnis["aktiv"] = aktiv
    provider = data.get("pvprognose")
    ergebnis["kalibrierung"] = provider.kalibrierung_status() if provider is not None else None
    connection.send_result(msg["id"], ergebnis)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_energy_agent",
        vol.Required("api_key"): str,
    }
)
@websocket_api.async_response
async def ws_probe_energy_agent(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Schlüssel prüfen und die Gemeinschaften des Mitglieds liefern.

    Mit dem (noch ungespeicherten) Schlüssel aus dem Panel — speichert
    nichts. Antwort ``{ok, communities: [Name], fehler}``; ein falscher
    Schlüssel ist kein WS-Fehler, sondern ``ok: False`` mit Grund.
    """
    from .energy_agent import EnergyAgentFehler, EnergyAgentProvider

    probe = EnergyAgentProvider(hass, "temp", msg["api_key"])
    try:
        gemeinschaften = await probe.async_gemeinschaften()
    except EnergyAgentFehler as err:
        connection.send_result(
            msg["id"], {"ok": False, "communities": [], "fehler": err.grund}
        )
        return
    connection.send_result(
        msg["id"],
        {"ok": True, "communities": [g["name"] for g in gemeinschaften], "fehler": None},
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_openadr",
        vol.Required("url"): str,
    }
)
@websocket_api.async_response
async def ws_probe_openadr(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """VTN-Adresse einer Gemeinschaft prüfen (OpenADR, ``openadr.py``).

    Mit der (noch ungespeicherten) Adresse aus dem Panel — speichert nichts.
    Admin, weil die Integration dabei eine frei gewählte Adresse anfragt.
    Antwort ``{ok, fehler, url, einspeisung, bezug, warnungen}``; je Richtung
    die OLS (Spanne, Viertelstunden, Vorlauf in Stunden) und der Preis
    (konstant in €/kWh oder ``variabel``).
    """
    from .openadr import (
        VIERTEL_S,
        OpenAdrFehler,
        OpenAdrProvider,
        basis_url,
        konstanter_wert,
    )

    basis = basis_url(msg["url"])
    if basis is None:
        connection.send_result(msg["id"], {
            "ok": False, "fehler": "Keine gültige http(s)-Adresse", "url": None,
        })
        return
    from homeassistant.util import dt as dt_util

    probe = OpenAdrProvider(hass, "temp", [])
    jetzt = dt_util.utcnow()
    try:
        daten = await probe.abrufen_einzeln(basis, jetzt)
    except OpenAdrFehler as err:
        connection.send_result(
            msg["id"], {"ok": False, "fehler": err.grund, "url": basis}
        )
        return
    jetzt_v = int(jetzt.timestamp() // VIERTEL_S)

    def _richtung(ols: dict, preis: dict) -> dict:
        kuenftig = {v: w for v, w in ols.items() if v >= jetzt_v}
        konstant = konstanter_wert(preis, jetzt_v) if preis else None
        return {
            "ols_viertel": len(kuenftig),
            "ols_min_pct": round(min(kuenftig.values()) * 100, 1) if kuenftig else None,
            "ols_max_pct": round(max(kuenftig.values()) * 100, 1) if kuenftig else None,
            "ols_jetzt_pct": round(ols[jetzt_v] * 100, 1) if jetzt_v in ols else None,
            "vorlauf_h": round((max(ols) + 1 - jetzt_v) * VIERTEL_S / 3600, 1) if kuenftig else 0,
            "preis": konstant,
            "preis_variabel": bool(preis) and konstant is None,
        }

    connection.send_result(msg["id"], {
        "ok": True,
        "fehler": None,
        "url": basis,
        "einspeisung": _richtung(daten["ols_einspeisung"], daten["preis_einspeisung"]),
        "bezug": _richtung(daten["ols_bezug"], daten["preis_bezug"]),
        "warnungen": daten["warnings"] + ([daten["fehler"]] if daten.get("fehler") else []),
    })


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_pvprognose",
        vol.Required("flaechen"): list,
        vol.Optional("verluste_pct"): vol.Any(int, float, None),
        vol.Optional("ac_limit_kw"): vol.Any(int, float, None),
    }
)
@websocket_api.async_response
async def ws_probe_pvprognose(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """„Prognose berechnen" im Assistenten und in den Einstellungen.

    Rechnet einmal mit den UNGESPEICHERTEN Eingaben und speichert nichts —
    im Assistenten gibt es noch keine Konfiguration, in den Einstellungen
    will man vor dem Speichern sehen, was die Flächen ergeben. Antwortet
    mit sieben Tagessummen, Standort und Spitzenleistung; Eingabefehler
    kommen als ``invalid_config``, Netzfehler als ``fetch_failed``.
    """
    from .pvprognose import berechne_einmalig

    try:
        ac_limit = msg.get("ac_limit_kw")
        ergebnis = await berechne_einmalig(
            hass,
            msg.get("flaechen"),
            msg.get("verluste_pct"),
            float(ac_limit) if ac_limit not in (None, "") else None,
        )
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
        return
    except Exception as err:  # noqa: BLE001 — Netz, HTTP, Format: dem Panel als Text
        connection.send_error(msg["id"], "fetch_failed", f"Open-Meteo nicht erreichbar: {err}")
        return
    connection.send_result(msg["id"], ergebnis)


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/refresh_consumption_profile",
    }
)
@websocket_api.async_response
async def ws_refresh_consumption_profile(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Verbrauchsprofil komplett neu aus dem Recorder berechnen.

    Berücksichtigt das aktuell gespeicherte Lookback-Fenster (lookback_weeks).
    Liefert nach Abschluss den aktualisierten Status. Wenn bereits ein
    Refresh läuft, wird sofort mit busy=True geantwortet (kein Warten).
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    refresh = data.get("refresh_consumption_profile")
    coordinator = data.get("coordinator")
    lock = data.get("consumption_refresh_lock")

    if refresh is None or coordinator is None:
        connection.send_result(msg["id"], {
            "success": False,
            "error": "Verbrauchsprofil-Komponente nicht initialisiert.",
        })
        return

    if lock is not None and lock.locked():
        payload = _consumption_status_payload(coordinator)
        payload["success"] = False
        payload["busy"] = True
        connection.send_result(msg["id"], payload)
        return

    try:
        await refresh()
    except Exception as exc:
        _LOGGER.exception("Consumption profile refresh failed")
        connection.send_result(msg["id"], {
            "success": False,
            "error": f"Fehler bei der Neuberechnung: {exc}",
        })
        return

    payload = _consumption_status_payload(coordinator)
    payload["success"] = True
    connection.send_result(msg["id"], payload)


# ---------------------------------------------------------------------------
# Phase 8 — Telemetry control (D-32 / D-33)
# ---------------------------------------------------------------------------
#
# 4 neue WebSocket-Befehle, die das Panel (08-04) ansteuert:
#   - telemetry_get_status   → Status-Anzeige (registered? enabled? buffer?)
#   - telemetry_enable       → Initial-Register, setzt CONF_TELEMETRY_ENABLED=True
#   - telemetry_disable      → Pausiert Senden, Identity bleibt erhalten
#   - telemetry_forget       → DELETE Backend + lokale Cleanup
#
# I-4 / W-3: ws_telemetry_enable nutzt den OBEN importierten
# `_build_telemetry_profile` aus __init__.py — KEIN lokaler Profile-Builder.


@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/telemetry_get_status"}
)
@websocket_api.async_response
async def ws_telemetry_get_status(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Liefert den aktuellen Telemetrie-Status für die Panel-Anzeige."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    reporter = data.get("telemetry_reporter") if data else None
    buffer = data.get("telemetry_buffer") if data else None
    config = {**entry.data, **entry.options}
    identity = buffer.get_identity() if buffer is not None else None
    full_id = identity["installation_id"] if identity else None
    prefix = full_id[:8] if full_id else None
    buf_size = buffer.size() if buffer is not None else 0
    connection.send_result(msg["id"], {
        "configured": bool(reporter and getattr(reporter, "is_configured", False)),
        "enabled": bool(config.get(CONF_TELEMETRY_ENABLED, False)),
        "registered": bool(identity),
        # Die volle ID ist die Kennung der Anlage beim Backend — nur für
        # Admins; das Dashboard zeigt sonst den Präfix.
        "installation_id": full_id if _ist_admin(connection) else None,
        "installation_id_prefix": prefix,
        "registered_at": identity.get("registered_at") if identity else None,
        "buffer_size": buf_size,
        "last_send_at": (
            getattr(reporter, "last_success_at", None) if reporter is not None else None
        ),
    })


@websocket_api.require_admin
@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/telemetry_enable"}
)
@websocket_api.async_response
async def ws_telemetry_enable(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Aktiviert die Telemetrie — Initial-Register beim Backend (D-30)."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    reporter = data.get("telemetry_reporter") if data else None
    buffer = data.get("telemetry_buffer") if data else None
    if reporter is None or buffer is None:
        connection.send_result(msg["id"], {
            "success": False, "error": "telemetry_unavailable",
        })
        return
    if not getattr(reporter, "is_configured", False):
        connection.send_result(msg["id"], {
            "success": False, "error": "backend_not_configured",
        })
        return
    # I-4 / W-3 — der gemeinsame Profile-Builder. Modulvariable wird beim
    # ersten Aufruf gefüllt (kein Zirkular-Import zur Laufzeit, weil
    # __init__.py jetzt vollständig geladen ist). Tests können die
    # Modulvariable via patch.object überschreiben.
    global _build_telemetry_profile
    if _build_telemetry_profile is None:
        _build_telemetry_profile = _get_build_telemetry_profile()

    # Pause→Resume (D-33): Wenn die Identity lokal bekannt ist, KEIN erneutes
    # Register. Ein zweites Register würde am Backend einen neuen Datensatz
    # anlegen und die alten Daten verwaisen lassen. Stattdessen nur das Flag
    # wieder aktivieren und das Profil aktualisieren.
    if buffer.identity_known():
        already_active = bool(entry.data.get(CONF_TELEMETRY_ENABLED))
        if not already_active:
            new_data = {**entry.data, CONF_TELEMETRY_ENABLED: True}
            hass.config_entries.async_update_entry(entry, data=new_data)
            # Die Sendepfade lesen die Einwilligung live aus data["config"];
            # das setzt sonst erst der Update-Listener. Ohne diese Zeile hinge
            # das Profil unten davon ab, dass HA den Listener sofort ausführt.
            if data is not None and isinstance(data.get("config"), dict):
                data["config"] = {**data["config"], CONF_TELEMETRY_ENABLED: True}
        ident = buffer.get_identity() or {}
        try:
            profile = _build_telemetry_profile(
                hass, entry, identity_registered_at=ident.get("registered_at"),
            )
            await reporter.update_profile(profile)
            if data is not None:
                data["telemetry_last_profile_capacity_kwh"] = (
                    profile.get("battery_capacity_kwh")
                )
        except Exception:  # pragma: no cover
            _LOGGER.exception("Telemetry resume: update_profile failed")
        prefix = ident.get("installation_id", "")[:8] or None
        connection.send_result(msg["id"], {
            "success": True,
            "already_active": already_active,
            "installation_id_prefix": prefix,
        })
        return

    profile = _build_telemetry_profile(
        hass, entry, identity_registered_at=None,
    )
    try:
        ok = await reporter.register(profile)
    except Exception:
        _LOGGER.exception("Telemetry: register call raised")
        ok = False
    if not ok:
        connection.send_result(msg["id"], {
            "success": False, "error": "register_failed",
        })
        return

    new_data = {**entry.data, CONF_TELEMETRY_ENABLED: True}
    hass.config_entries.async_update_entry(entry, data=new_data)
    if data is not None:
        data["telemetry_last_profile_capacity_kwh"] = (
            profile.get("battery_capacity_kwh")
        )
    ident = buffer.get_identity() or {}
    prefix = ident.get("installation_id", "")[:8] if ident else None
    connection.send_result(msg["id"], {
        "success": True,
        "installation_id_prefix": prefix,
    })


@websocket_api.require_admin
@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/telemetry_disable"}
)
@websocket_api.async_response
async def ws_telemetry_disable(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Pausiert die Telemetrie — Identity bleibt erhalten (D-32)."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    new_data = {**entry.data, CONF_TELEMETRY_ENABLED: False}
    hass.config_entries.async_update_entry(entry, data=new_data)
    connection.send_result(msg["id"], {"success": True})


@websocket_api.require_admin
@websocket_api.websocket_command(
    {vol.Required("type"): "eeg_optimizer/telemetry_forget"}
)
@websocket_api.async_response
async def ws_telemetry_forget(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Vergisst die Installation — DELETE Backend + lokale Cleanup (D-31, D-33)."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    reporter = data.get("telemetry_reporter") if data else None
    backend_deleted = False
    if reporter is not None:
        try:
            backend_deleted = bool(await reporter.forget())
        except Exception:
            _LOGGER.exception("Telemetry: forget call raised")
            backend_deleted = False
    new_data = {**entry.data, CONF_TELEMETRY_ENABLED: False}
    hass.config_entries.async_update_entry(entry, data=new_data)
    # Erfolg auch bei Backend-Fehler (lokale Cleanup ist passiert)
    connection.send_result(msg["id"], {
        "success": True,
        "backend_deleted": backend_deleted,
    })


# ---------------------------------------------------------------------------
# Fahrplan (chamo)
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_schedule",
    }
)
@websocket_api.async_response
async def ws_get_schedule(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Liefert den zuletzt gerechneten Fahrplan für die Anzeige im Panel."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    runner = data.get("schedule")
    if runner is None:
        connection.send_result(
            msg["id"],
            {
                "available": False,
                "error": "Fahrplan-Modul nicht aktiv (Setup noch nicht abgeschlossen?)",
            },
        )
        return

    connection.send_result(msg["id"], runner.to_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/refresh_schedule",
    }
)
@websocket_api.async_response
async def ws_refresh_schedule(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Rechnet den Fahrplan sofort neu, statt auf den 15-Minuten-Takt zu warten."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    runner = data.get("schedule")
    if runner is None:
        connection.send_error(
            msg["id"], "not_available", "Fahrplan-Modul nicht aktiv"
        )
        return

    await runner.async_run()
    connection.send_result(msg["id"], runner.to_dict())


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/tagesbilanz_jetzt",
    }
)
@websocket_api.async_response
async def ws_tagesbilanz_jetzt(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Tagesbilanz des letzten abgeschlossenen Tages sofort rechnen.

    Sonst entsteht sie nur nachts um 00:15 — ohne diesen Weg ließe sich weder
    prüfen, ob sie funktioniert, noch nachsehen, wie gut die Prognose von
    gestern war.

    Gerechnet wird **immer**, gesendet nur bei aktiver Telemetrie. Damit ist der
    Knopf auch ohne Telemetrie brauchbar: die Prognosegüte des Vortags steht
    dann direkt im Panel, ohne Umweg über ein Dashboard.

    Denselben Tag mehrfach zu melden ist unschädlich — das Backend hält
    Outcomes als Ereigniszeilen, und die Auswertung mittelt über sie. Ein
    Doppeleintrag verschiebt einen MAE über dreißig Tage nicht messbar.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    from homeassistant.util import dt as dt_util

    from .tagesbilanz import async_baue_tagesbilanzen, tagesfenster

    von, bis = tagesfenster(dt_util.now())
    try:
        bilanzen = await async_baue_tagesbilanzen(
            hass, entry.entry_id, data.get("schedule_archive"), von, bis
        )
    except Exception as err:  # noqa: BLE001 - Diagnose darf nichts reißen
        _LOGGER.exception("Tagesbilanz: Aufbau über WebSocket fehlgeschlagen")
        connection.send_result(
            msg["id"],
            {"tag": von.date().isoformat(), "bilanzen": [], "gesendet": 0,
             "telemetrie_aktiv": False, "fehler": str(err)},
        )
        return

    reporter = data.get("telemetry_reporter")
    puffer = data.get("telemetry_buffer")
    # HA-Konvention: data + options gemerged — ein per Optionen umgeschalteter
    # Wert stünde sonst nicht in entry.data.
    config = {**(entry.data or {}), **(entry.options or {})}
    aktiv = bool(
        config.get(CONF_TELEMETRY_ENABLED, False)
        and reporter is not None
        and reporter.is_configured
        and puffer is not None
        and puffer.identity_known()
    )

    gesendet = 0
    fehler: str | None = None
    if aktiv:
        for bilanz in bilanzen:
            try:
                await reporter.send_outcome(bilanz)
                gesendet += 1
            except Exception as err:  # noqa: BLE001
                _LOGGER.exception("Tagesbilanz: Senden über WebSocket fehlgeschlagen")
                fehler = str(err)
                break

    connection.send_result(
        msg["id"],
        {
            "tag": von.date().isoformat(),
            "bilanzen": bilanzen,
            "gesendet": gesendet,
            "telemetrie_aktiv": aktiv,
            "fehler": fehler,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_schedule_archive",
    }
)
@websocket_api.async_response
async def ws_get_schedule_archive(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Zustand des Fahrplan-Archivs und eine URL zum Herunterladen.

    Die URL ist signiert und nur wenige Minuten gültig: ein Download kann
    keinen Authorization-Header mitschicken, und ein dauerhaft offener Pfad
    wäre ein Datenabfluss ohne Anmeldung.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    archiv = data.get("schedule_archive")
    if archiv is None:
        connection.send_result(msg["id"], {"aktiv": False, "eintraege": 0})
        return

    from .schedule_archive_view import async_signed_url

    status = await archiv.async_status()
    # Den Download gibt es nur für Admins (die View prüft es ebenfalls) —
    # der Zustand bleibt für alle lesbar.
    admin = _ist_admin(connection)
    url = (
        async_signed_url(hass, getattr(connection, "refresh_token_id", None))
        if admin else None
    )
    connection.send_result(
        msg["id"], {**status, "aktiv": True, "download_url": url, "nur_admin": not admin}
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_entity_ids",
    }
)
@websocket_api.async_response
async def ws_get_entity_ids(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Löst unsere unique_ids über die Entity-Registry auf echte entity_ids auf.

    Home Assistant bildet die entity_id beim erstmaligen Anlegen aus dem
    ANZEIGENAMEN, nicht aus der unique_id. Nach einer Umbenennung laufen beide
    Welten deshalb auseinander: Bestandsinstallationen behalten die alte
    entity_id, frisch angelegte Entitäten bekommen eine aus dem neuen Namen
    („Entscheidung" → `..._entscheidung`, „Fahrplan-Status" →
    `..._fahrplan_status`). Aus dem Namen lässt sich die entity_id also nicht
    erraten — verlässlich ist nur die Registry.

    Die liegt im Backend: `config/entity_registry/list` würde im Frontend
    Admin-Rechte verlangen, dieser Befehl nicht.

    Rückgabe: {"<suffix>": "<entity_id>"} — der Suffix ist die unique_id ohne
    das Präfix ``{DOMAIN}_{entry_id}_``, also genau der Teil, den sensor.py und
    select.py vergeben.
    """
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        connection.send_error(msg["id"], "not_configured", "No config entry found")
        return

    entry = entries[0]
    prefix = f"{DOMAIN}_{entry.entry_id}_"
    registry = er.async_get(hass)

    mapping: dict[str, str] = {}
    for reg_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        unique_id = reg_entry.unique_id or ""
        if not unique_id.startswith(prefix):
            continue
        suffix = unique_id[len(prefix):]
        if suffix:
            mapping[suffix] = reg_entry.entity_id

    connection.send_result(msg["id"], {"entity_ids": mapping})


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_control_state",
    }
)
@websocket_api.async_response
async def ws_get_control_state(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Was die Steuerung gerade stellt — Stellgröße für Stellgröße.

    Für die Transparenz-Ansicht im Panel: nebeneinander der Ist-Wert im
    Wechselrichter und der Wert, den wir zuletzt geschrieben haben. Weichen
    beide ab, hat entweder jemand anderes gestellt oder ein Schreibbefehl ist
    nicht angekommen — sonst sucht man das lange.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    inverter = data.get("inverter")
    executor = data.get("executor")
    if inverter is None:
        connection.send_result(
            msg["id"], {"supported": False, "rows": [], "error": "Kein Wechselrichter aktiv"}
        )
        return

    status = executor.status() if executor is not None else {}
    # Was wir je Rolle zuletzt geschrieben haben.
    written = {
        "charge_limit": status.get("written_charge_limit_kw"),
        "discharge_limit": status.get("written_discharge_kw"),
    }
    units = {"charge_limit": "kW", "discharge_limit": "kW"}

    rows = []
    for row in inverter.get_control_entities():
        state = hass.states.get(row["entity_id"])
        role = row.get("role")
        rows.append(
            {
                "label": row.get("label"),
                "entity_id": row["entity_id"],
                "role": role,
                "value": None if state is None else state.state,
                "unit": None
                if state is None
                else state.attributes.get("unit_of_measurement"),
                "max": None if state is None else state.attributes.get("max"),
                # Treiber, die einen Systemwert auf mehrere Geräte aufteilen
                # (Huawei Master/Slave), melden den Gerätewert selbst — sonst
                # stünde in jeder Zeile der Fahrplanwert und die Summe der
                # Anzeige wäre ein Vielfaches des tatsächlich Gesetzten.
                "written": row.get("written_device_kw", written.get(role)),
                "written_unit": units.get(role),
            }
        )

    # Treiber ohne Steuer-Entitäten (direkter Modbus-Pfad) liefern ihre
    # Werte selbst. Ein Fehlschlag darf die Ansicht nicht kippen — sie ist
    # Diagnose, und ein nicht erreichbarer Wechselrichter ist genau der
    # Fall, in dem man sie aufruft.
    try:
        for row in await inverter.async_get_control_values():
            role = row.get("role")
            rows.append(
                {
                    "label": row.get("label"),
                    "entity_id": None,
                    "role": role,
                    "value": row.get("value"),
                    "unit": row.get("unit"),
                    "max": None,
                    "written": written.get(role),
                    "written_unit": units.get(role),
                }
            )
    except Exception:
        _LOGGER.exception("Steuerwerte des Wechselrichters nicht lesbar")

    # Heizstab: Ist-Leistung gegen unseren Sollwert, dazu die Temperatur.
    heizstab = data.get("heizstab")
    heizstab_status = None
    if heizstab is not None and getattr(heizstab, "enabled", False):
        try:
            heizstab_status = heizstab.status()
            leistung = heizstab_status.get("leistung_kw")
            rows.append(
                {
                    "label": "Heizstab Leistung",
                    "entity_id": None,
                    "role": "heizstab",
                    "value": None if leistung is None else round(leistung * 1000),
                    "unit": "W",
                    "max": round(float(heizstab_status.get("max_kw") or 0.0) * 1000),
                    "written": heizstab_status.get("sollwert_kw"),
                    "written_unit": "kW",
                }
            )
            rows.append(
                {
                    "label": "Heizstab Temperatur",
                    "entity_id": None,
                    "role": "heizstab_temperatur",
                    "value": heizstab_status.get("temperatur_c"),
                    "unit": "°C",
                    "max": None,
                    "written": None,
                    "written_unit": None,
                }
            )
        except Exception:
            _LOGGER.exception("Steuerwerte des Heizstabs nicht lesbar")

    connection.send_result(
        msg["id"],
        {
            "supported": bool(getattr(inverter, "supports_schedule_control", False)),
            "mode": status.get("mode"),
            "active_kind": status.get("active_kind"),
            "target_soc": status.get("written_target_soc"),
            "last_run": status.get("last_run"),
            "status": status.get("status"),
            "rows": rows,
            "heizstab": heizstab_status,
        },
    )


# ---------------------------------------------------------------------------
# Ambibox (ambibox/): angestecktes Fahrzeug
# ---------------------------------------------------------------------------


async def _probe_ambibox_modbus(
    host: str, port: int, unit_id: int, connector: int
) -> dict:
    """Read-only-Probe einer Ambibox: Block lesen und deuten.

    Für den Verbindungstest in den Einstellungen — die Werte lassen sich
    dort gegen die Anzeige der Wallbox halten. Die Rohregister der
    wichtigsten Offsets kommen mit: Sollte die Wortreihenfolge auf einem
    Gerät doch anders liegen, sieht man es hier sofort, statt einer
    plausibel aussehenden, aber falschen Kilowattzahl zu glauben.
    """
    import asyncio

    from .ambibox import modbus as ambimb

    result: dict = {"success": False}
    treiber = ambimb.AmbiboxModbus(host, port=port, unit_id=unit_id, connector=connector)
    try:
        try:
            regs = await asyncio.wait_for(treiber.async_read_block(), timeout=10)
        except asyncio.TimeoutError:
            result["error"] = f"Zeitüberschreitung bei {host}:{port}."
            return result
        if regs is None:
            result["error"] = (
                treiber.last_error
                or f"Keine Modbus-TCP-Verbindung zu {host}:{port}."
            )
            return result

        from .ambibox.controller import AmbiboxController

        zustand = AmbiboxController(None, {}, None)._deuten(regs)
        result.update(
            {
                "success": True,
                "input_base": treiber.input_base,
                "verbunden": zustand.verbunden,
                "session_text": zustand.session_text,
                "soc_pct": zustand.soc_pct,
                "kapazitaet_kwh": zustand.kapazitaet_kwh,
                "leistung_kw": zustand.leistung_kw,
                "richtung": zustand.richtung,
                "protokoll": zustand.protokoll_text,
                "steuerbar": zustand.steuerbar,
                "control_mode_text": zustand.control_mode_text,
                "max_charge_kw": zustand.max_charge_kw,
                "max_discharge_kw": zustand.max_discharge_kw,
                "fehler": zustand.fehler,
                # Rohregister zur Kontrolle der Dekodierung
                "roh": {
                    "power_ac": regs[ambimb.OFF_POWER_AC:ambimb.OFF_POWER_AC + 2],
                    "soc": regs[ambimb.OFF_SOC:ambimb.OFF_SOC + 2],
                    "capacity": regs[ambimb.OFF_CAPACITY:ambimb.OFF_CAPACITY + 2],
                    "ev_connected": regs[ambimb.OFF_EV_CONNECTED:ambimb.OFF_EV_CONNECTED + 2],
                },
            }
        )
        return result
    except Exception as err:  # noqa: BLE001
        result["error"] = str(err)
        return result
    finally:
        try:
            await treiber.async_close()
        except Exception:  # noqa: BLE001
            pass


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/probe_ambibox",
        vol.Required("host"): str,
        vol.Optional("port", default=DEFAULT_AMBIBOX_PORT): int,
        vol.Optional("unit_id", default=DEFAULT_AMBIBOX_UNIT_ID): int,
        vol.Optional("connector", default=DEFAULT_AMBIBOX_CONNECTOR): int,
    }
)
@websocket_api.async_response
async def ws_probe_ambibox(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Verbindungstest zur Ambibox — liest nur, schreibt nie."""
    from .ambibox.controller import normalisiere_host

    host = normalisiere_host(msg.get("host"))
    if not host:
        connection.send_result(
            msg["id"], {"success": False, "error": "Keine Adresse angegeben."}
        )
        return
    connector = int(msg.get("connector") or DEFAULT_AMBIBOX_CONNECTOR)
    if not 1 <= connector <= 10:
        connection.send_result(
            msg["id"],
            {"success": False, "error": "Ladepunkt muss zwischen 1 und 10 liegen."},
        )
        return
    result = await _probe_ambibox_modbus(
        host,
        int(msg.get("port") or DEFAULT_AMBIBOX_PORT),
        int(msg.get("unit_id") or DEFAULT_AMBIBOX_UNIT_ID),
        connector,
    )
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/ambibox_abfahrt",
        vol.Optional("abfahrt"): vol.Any(None, str),
    }
)
@websocket_api.async_response
async def ws_ambibox_abfahrt(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Abfahrt des angesteckten Autos setzen (ISO-Zeit) oder löschen (None).

    Auto als Batterie (Beta): Der Plan rechnet vom Auto nur so viel mit, wie
    bis zur Abfahrt gebraucht wird. Offen wie die Pause — eine Bedienung,
    keine Einstellung.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    ambibox = data.get("ambibox")
    if ambibox is None:
        connection.send_error(msg["id"], "not_found", "Keine Wallbox eingerichtet.")
        return
    from datetime import datetime

    roh = msg.get("abfahrt")
    wann = None
    if roh:
        try:
            wann = datetime.fromisoformat(roh)
        except ValueError:
            connection.send_error(msg["id"], "invalid_format", "Ungültige Zeit")
            return
        if wann.tzinfo is None:
            wann = wann.astimezone()
        # Vergangen zählt im Plan nicht (das Auto fiele still heraus), mehr
        # als eine Woche ist ein Tippfehler.
        from datetime import timedelta, timezone

        jetzt = datetime.now(timezone.utc)
        if wann <= jetzt or wann > jetzt + timedelta(days=7):
            connection.send_error(
                msg["id"],
                "invalid_format",
                "Die Abfahrt muss in der Zukunft liegen, höchstens 7 Tage voraus.",
            )
            return
    ambibox.abfahrt_setzen(wann)
    # Nicht status(): der trägt Host/Port, und dieser Befehl ist für jeden
    # Benutzer offen. Das Panel liest den Zustand ohnehin aus den Sensoren.
    connection.send_result(
        msg["id"], {"success": True, "abfahrt": wann.isoformat() if wann else None}
    )


@websocket_api.require_admin
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/ambibox_manual",
        vol.Required("action"): vol.In(["charge", "discharge", "stop"]),
        vol.Optional("power_kw"): vol.Coerce(float),
        # Ohne Angabe: 15 min, mit Ziel-Ladestand das Höchstmaß dafür.
        vol.Optional("minutes"): vol.All(vol.Coerce(int), vol.Range(min=1)),
        # Optional: bis zu diesem Ladestand des Autos (laden ≥, entladen ≤).
        vol.Optional("bis_soc_pct"): vol.Any(
            None, vol.All(vol.Coerce(float), vol.Range(min=1, max=100))
        ),
    }
)
@websocket_api.async_response
async def ws_ambibox_manual(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Laden oder Entladen des Autos von Hand starten und wieder stoppen.

    Der einzige Weg, auf dem diese Integration die Wallbox beschreibt — und
    er wird immer von jemandem ausgelöst, der davorsteht. Der Fahrplan rührt
    sie nicht an: Vorzeichenkonvention, Watchdog und das Verhalten bei
    gleichzeitiger Regelung durch sidOS sind nicht dokumentiert, und genau
    das soll dieser Test klären.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return

    ambibox = data.get("ambibox")
    if ambibox is None:
        connection.send_result(
            msg["id"], {"success": False, "error": "Keine Wallbox eingerichtet."}
        )
        return

    aktion = msg["action"]
    try:
        if aktion == "stop":
            ok = await ambibox.async_manuell_stopp()
            # Scheitert das 0-W-Schreiben, schreibt der Nachlauf weiter nach
            # und stoppt notfalls hart — „Gestoppt." wäre trotzdem gelogen.
            connection.send_result(
                msg["id"],
                {
                    "success": True,
                    "message": "Gestoppt." if ok else (
                        "Stopp gesendet, die Wallbox hat ihn noch nicht "
                        "angenommen — wird weiter nachgeschrieben."
                    ),
                    "status": ambibox.status(),
                },
            )
            return

        richtung = "laden" if aktion == "charge" else "entladen"
        bis_soc = msg.get("bis_soc_pct")
        hoechstens = (
            AMBIBOX_MANUAL_MAX_MINUTES if bis_soc is None
            else AMBIBOX_MANUAL_MAX_MINUTES_ZIEL
        )
        vorgabe = DEFAULT_AMBIBOX_MANUAL_MINUTES if bis_soc is None else hoechstens
        minuten = min(int(msg.get("minutes") or vorgabe), hoechstens)
        ok, meldung = await ambibox.async_manuell_start(
            richtung, float(msg.get("power_kw") or 0.0), minuten,
            bis_soc_pct=bis_soc,
        )
        connection.send_result(
            msg["id"],
            {"success": ok, "message" if ok else "error": meldung,
             "status": ambibox.status()},
        )
    except Exception as err:  # noqa: BLE001 — die Meldung gehört ins Panel
        _LOGGER.exception("Ambibox: manueller Test fehlgeschlagen")
        connection.send_result(msg["id"], {"success": False, "error": str(err)})


# ----------------------------------------------------------------------
# Diagnose der Ansteuerung (diagnose.py)
# ----------------------------------------------------------------------
@websocket_api.websocket_command(
    {
        vol.Required("type"): "eeg_optimizer/get_diagnose",
        vol.Optional("protokoll"): bool,
    }
)
@websocket_api.async_response
async def ws_get_diagnose(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Zustand der Diagnose: je Bereich das letzte Ergebnis, live der Lauf.

    Mit ``protokoll: true`` das vollständige Protokoll des letzten Laufs
    (Messreihen, Stellwerte, Einstellungen) — für den Download im Panel.
    """
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    diagnose = data.get("diagnose")
    if diagnose is None:
        connection.send_result(msg["id"], {"verfuegbar": False})
        return
    inverter = data.get("inverter")
    result = diagnose.status(mit_protokoll=bool(msg.get("protokoll")))
    if not _ist_admin(connection):
        # Fehlertexte der Treiber tragen Hosts und IPs; ein Nicht-Admin sieht
        # das Ergebnis, nicht die Adressen im Heimnetz.
        from .diagnose import _adressen_tilgen
        result = _adressen_tilgen(result)
    result["verfuegbar"] = bool(
        inverter is not None and getattr(inverter, "supports_schedule_control", False)
    )
    connection.send_result(msg["id"], result)


@websocket_api.require_admin
@websocket_api.websocket_command({vol.Required("type"): "eeg_optimizer/diagnose_start"})
@websocket_api.async_response
async def ws_diagnose_start(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Diagnose starten. Schaltet die Optimierung für die Dauer aus."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    diagnose = data.get("diagnose")
    if diagnose is None:
        connection.send_result(
            msg["id"], {"success": False, "error": "Diagnose nicht verfügbar."}
        )
        return
    ok, meldung = diagnose.async_start()
    connection.send_result(
        msg["id"], {"success": ok, "message" if ok else "error": meldung}
    )


@websocket_api.websocket_command({vol.Required("type"): "eeg_optimizer/diagnose_stop"})
@websocket_api.async_response
async def ws_diagnose_stop(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict,
) -> None:
    """Laufende Diagnose abbrechen — sie gibt danach selbst frei."""
    entry, data = _get_entry_data(hass, connection, msg)
    if entry is None:
        return
    diagnose = data.get("diagnose")
    abgebrochen = bool(diagnose is not None and diagnose.abbrechen())
    connection.send_result(msg["id"], {"success": abgebrochen})
