"""EEG Energy Optimizer integration for Home Assistant."""

from __future__ import annotations

import asyncio
import collections
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

import logging

from .power_readings import (
    BACKFILL_FORMEL,
    backfill_faktor_kw,
    history_faktor_kw,
    backfill_stunden,
    compute_battery_now_kw,
    compute_grid_export_kw,
    compute_house_load_kw,
    compute_pv_now_kw,
    resolve_battery_capacity_kwh,
)
from .const import (
    AMBIBOX_KEEPALIVE_S,
    AMBIBOX_READ_INTERVAL_S,
    CONF_AMBIBOX_CONNECTOR,
    CONF_AMBIBOX_HOST,
    CONF_AMBIBOX_PORT,
    CONF_AMBIBOX_UNIT_ID,
    CONF_WALLBOX_TYPE,
    DOMAIN,
    MODE_AUS,
    MODE_EIN,
    CONF_BATTERY_CAPACITY_SENSOR,
    CONF_BATTERY_SOC_SENSOR,
    CONF_FORECAST_SOURCE,
    CONF_INVERTER_TYPE,
    CONF_PV_FLAECHEN,
    CONF_PV_PEAK_KWP,
    CONF_PV_PROGNOSE_VERGLEICH,
    CONF_PV_VERLUSTE_PCT,
    FORECAST_SOURCE_EIGEN,
    CONF_PV_POWER_SENSOR,
    CONF_PV_POWER_SENSOR_2,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BATTERY_POWER_SENSOR_2,
    CONF_BATTERY_POWER_CHARGE_SENSOR,
    CONF_BATTERY_POWER_DISCHARGE_SENSOR,
    CONF_GRID_POWER_SENSOR,
    CONF_GRID_POWER_EXPORT_SENSOR,
    CONF_GRID_POWER_IMPORT_SENSOR,
    CONF_HEIZSTAB_ENABLED,
    CONF_HEIZSTAB_HOST,
    CONF_HEIZSTAB_MAX_KW,
    CONF_HEIZSTAB_PORT,
    CONF_LOOKBACK_WEEKS,
    CONF_TELEMETRY_ENABLED,
    COMBINED_BATTERY_POWER_SENSOR_ID,
    COMBINED_GRID_POWER_SENSOR_ID,
    CONSUMPTION_SENSOR,
    DEFAULT_LOOKBACK_WEEKS,
    FAILURE_DEDUP_WINDOW_S,
    FAILURE_PERSISTENT_DEDUP_WINDOW_S,
    FORECAST_NONE_STREAK_THRESHOLD,
    HEIZSTAB_READ_INTERVAL_S,
    HEIZSTAB_TIMESYNC_INTERVAL_H,
    HEIZSTAB_WRITE_INTERVAL_S,
    SENSOR_UNAVAIL_THRESHOLD_S,
    STORAGE_TELEMETRY_SNAPSHOTS_SUFFIX,
    TELEMETRY_PROFILE_HEARTBEAT_S,
    TELEMETRY_SETTINGS_KEYS,
    TELEMETRY_SNAPSHOT_INTERVAL_MIN,
    TELEMETRY_SNAPSHOT_OFFSET_MIN,
    TELEMETRY_START_SCHONFRIST_KATEGORIEN,
    TELEMETRY_START_SCHONFRIST_S,
    TELEMETRY_STEUERUNG,
)
from .heizstab.controller import create_heizstab, heizstab_enabled
from .ambibox import create_ambibox
from .ambibox.controller import ambibox_enabled
from .inverter import create_inverter
from .schedule_executor import ScheduleExecutor
from .telemetry import TelemetryReporter
from .telemetry_buffer import TelemetryBuffer
from .websocket_api import async_register_websocket_commands

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

try:
    from homeassistant.helpers.event import (
        async_call_later,
        async_track_time_change,
        async_track_time_interval,
    )
except ImportError:
    async_track_time_interval = None  # type: ignore[assignment]
    async_track_time_change = None  # type: ignore[assignment]
    async_call_later = None  # type: ignore[assignment]

try:
    from homeassistant.util import dt as dt_util
except ImportError:  # pragma: no cover — only triggered outside HA
    dt_util = None  # type: ignore[assignment]

try:
    from homeassistant.const import EVENT_HOMEASSISTANT_STOP
except ImportError:  # pragma: no cover — only triggered outside HA
    EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"  # type: ignore[assignment]

try:
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
except ImportError:  # pragma: no cover — only triggered outside HA
    EVENT_HOMEASSISTANT_STARTED = "homeassistant_started"  # type: ignore[assignment]

# Abgebrochenes Setup (siehe ``async_setup_entry``): so lange nach dem Start
# von Home Assistant wird neu geladen. Die Plattformen richtet HA hinter
# ``asyncio.shield`` weiter ein — sie sollen fertig sein, bevor sie wieder
# entladen werden.
NEUSTART_NACH_ABBRUCH_S = 30
# So lange wartet das Setup auf den ersten Abruf der Bedarfsprognose.
ERSTABRUF_WARTEN_S = 5
# entry_id → Zeitpunkt (UTC, ISO) des abgebrochenen Setups. Modulzustand,
# weil ``hass.data`` des Eintrags beim Neuladen neu angelegt wird; das
# nächste gelungene Setup meldet den Abbruch an die Telemetrie.
_SETUP_ABGEBROCHEN: dict[str, str] = {}

# So lange wartet das Entladen / der HA-Stopp auf einen laufenden Guard-Lauf,
# bevor es trotzdem freigibt. Ein Lauf dauert normalerweise unter einer
# Sekunde; hängt ein Modbus-Aufruf, soll das Herunterfahren nicht mithängen.
GUARD_STOPP_WARTEN_S = 20.0


# ---------------------------------------------------------------------------
# Phase 8 — geteilte Module-Level-Helfer (W-2 / W-3 / W-6 / I-4)
#
# Diese drei Helfer sind die *einzigen* Stellen, an denen ihre jeweilige
# Aufgabe erledigt wird. Sowohl _async_update_listener als auch
# websocket_api.py::ws_telemetry_enable importieren _build_telemetry_profile
# direkt aus diesem Modul, damit Profil-Shape und integration_started_at-
# Resolver garantiert identisch sind.
# ---------------------------------------------------------------------------


def _resolve_integration_started_at(entry, identity_registered_at):
    """W-3 — einziger Resolver für profile.integration_started_at.

    Reihenfolge:
      1. entry.created_at (HA 2024.x+) → UTC ISO
      2. identity_registered_at (von TelemetryBuffer.set_identity)
      3. None
    """
    created_at = getattr(entry, "created_at", None)
    if created_at is not None:
        try:
            # Bevorzugt UTC-Konvertierung über astimezone — funktioniert für
            # alle datetime-Instanzen unabhängig vom HA dt_util-Stub im Test.
            if hasattr(created_at, "astimezone"):
                return created_at.astimezone(timezone.utc).isoformat()
            if dt_util is not None:
                result = dt_util.as_utc(created_at).isoformat()
                if isinstance(result, str):
                    return result
            return str(created_at)
        except Exception:  # pragma: no cover
            pass
    return identity_registered_at


# Eine Quelle der Wahrheit: dieselbe Auflösung nutzt der Fahrplan
# (schedule.async_collect_inputs). Der Alias haelt die bestehenden
# Aufrufstellen und Tests hier unveraendert.
_resolve_battery_capacity_kwh = resolve_battery_capacity_kwh


def _resolve_pv_peak_kwp(config) -> float | None:
    """Liest die optionale Anlagen-Spitzenleistung (kWp) aus der Config.

    Wird ins Profile-Payload mitgesendet, damit das Backend serverseitige
    Sanity-Caps (z. B. ``predicted_pv_kwh ≤ 2 × pv_peak_kwp``) anwenden kann.
    Nicht gesetzt → ``None`` (Backend nimmt dann keine Caps an).
    """
    raw = config.get(CONF_PV_PEAK_KWP)
    if raw in (None, ""):
        return None
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return None
    return val if val > 0 else None


_APP_VERSION_CACHE: str | None = None


def _read_manifest_version_sync() -> str:
    """Synchroner Manifest-Read — NUR aus einem Executor-Thread aufrufen.

    Wird von _load_app_version via async_add_executor_job verwendet, damit
    das Lesen der manifest.json niemals den HA-Event-Loop blockiert.
    """
    try:
        import json as _json
        import pathlib as _pathlib
        manifest = _json.loads(
            (_pathlib.Path(__file__).parent / "manifest.json").read_text()
        )
        return manifest.get("version", "") or ""
    except Exception:  # pragma: no cover
        return ""


async def _load_app_version(hass) -> str:
    """Lädt die Integrations-Version einmalig in den Modul-Cache.

    Idempotent: bei wiederholtem Aufruf wird der Cache zurückgegeben, ohne
    erneuten Disk-IO. Ein Cache-Miss läuft im Executor (kein Event-Loop-Block).
    """
    global _APP_VERSION_CACHE
    if _APP_VERSION_CACHE is None:
        try:
            _APP_VERSION_CACHE = await hass.async_add_executor_job(
                _read_manifest_version_sync
            )
        except Exception:  # pragma: no cover — defensive
            _APP_VERSION_CACHE = ""
    return _APP_VERSION_CACHE or ""


def _cached_app_version() -> str:
    """Gibt die gecachte Version zurück. Leerstring solange nicht geladen.

    Sync-Caller (z.B. _build_telemetry_profile) müssen ein Pre-Load über
    _load_app_version sicherstellen — der Boot-Pfad in async_setup_entry
    erledigt das vor dem ersten Telemetrie-Send.
    """
    return _APP_VERSION_CACHE or ""


def _build_telemetry_profile(hass, entry, identity_registered_at):
    """I-4 / W-3 — einziger Profil-Builder.

    Wird von BEIDEN Pfaden genutzt:
      - _async_update_listener (Settings-Change → reporter.update_profile)
      - websocket_api.ws_telemetry_enable (Initial-Register → reporter.register)

    Reporter._shape_profile wendet die Whitelist defensiv erneut an, aber die
    Wahrheit lebt hier.
    """
    try:
        from homeassistant.const import __version__ as HA_VERSION
    except ImportError:  # pragma: no cover — Test-Umgebung ohne HA
        HA_VERSION = None

    # HA-Konvention: data + options gemerged
    _data = getattr(entry, "data", {}) or {}
    _options = getattr(entry, "options", {}) or {}
    config = {**_data, **_options}
    app_version = _cached_app_version() or None

    settings = {k: config.get(k) for k in TELEMETRY_SETTINGS_KEYS if k in config}
    # Der Bezugspreis steht seit v28 in zwei Teilen in der Konfiguration
    # (Arbeitspreis + Netzgebühr aus Netzbereich oder Handeingabe). Das
    # Backend kennt die Zielfunktion als einen Gesamtpreis — der wird hier
    # zusammengesetzt; die Teile stehen zusätzlich dabei. Steht in
    # TELEMETRY_SETTINGS_KEYS. hass.data ist in Tests ein MagicMock — dann
    # gilt der eingebaute Schnappschuss der Netzentgelte.
    from .netzentgelt import netzgebuehr_fuer
    from .schedule import bezugspreis_gesamt

    daten = getattr(hass, "data", None)
    provider = None
    if isinstance(daten, dict):
        provider = (
            daten.get(DOMAIN, {}).get(getattr(entry, "entry_id", None), {}) or {}
        ).get("netzentgelt")
    netz = netzgebuehr_fuer(
        config, provider.tabelle if provider is not None else None
    )
    bezug = bezugspreis_gesamt(config, netz)
    if bezug is not None:
        settings["schedule_consumption_price"] = round(bezug, 5)
    if netz is not None:
        settings["schedule_network_fee"] = round(netz.ap, 5)
    # Steuerungs-Kennung — kein Konfigurationswert, sondern eine Eigenschaft
    # dieses Builds. Die produktive Integration mit der Zustands-Heuristik
    # sendet sie nicht; im Backend bedeutet ihr Fehlen "heuristik". Deshalb
    # braucht die bestehende Flotte kein Update, um unterscheidbar zu bleiben.
    # Muss in TELEMETRY_SETTINGS_KEYS stehen, sonst filtert _shape_profile sie
    # wieder heraus.
    settings["steuerung"] = TELEMETRY_STEUERUNG
    # Spitzenkappung: nur die Anzahl der Verbraucher, nie die Entitäten.
    verbraucher = config.get("spitzenkappung_verbraucher")
    if isinstance(verbraucher, list):
        settings["spitzenkappung_verbraucher_anzahl"] = len(verbraucher)
    # Eigene PV-Prognose: Anzahl und Summe der Flaechen statt der Liste.
    flaechen = config.get(CONF_PV_FLAECHEN)
    if isinstance(flaechen, list) and flaechen:
        settings["pv_flaechen_anzahl"] = len(flaechen)
        try:
            settings["pv_flaechen_kwp"] = round(
                sum(float(f.get("kwp") or 0.0) for f in flaechen if isinstance(f, dict)), 2
            )
        except (TypeError, ValueError):
            pass

    return {
        "integration_started_at": _resolve_integration_started_at(
            entry, identity_registered_at
        ),
        "app_version": app_version,
        "ha_version": HA_VERSION,
        "inverter_type": config.get(CONF_INVERTER_TYPE),
        "battery_capacity_kwh": _resolve_battery_capacity_kwh(hass, config),
        "pv_peak_kwp": _resolve_pv_peak_kwp(config),
        "forecast_provider": config.get(CONF_FORECAST_SOURCE),
        "country_iso": getattr(hass.config, "country", None),
        "settings": settings,
    }


def _now_utc() -> datetime:
    """Helper für deterministische UTC-now (Telemetrie-Timestamps)."""
    return datetime.now(tz=timezone.utc)


def _snapshot_state(status: dict) -> str:
    """Zustand des Executors als stabile Kennung für die Telemetrie.

    ``status["status"]`` ist deutscher Anzeigetext und als Auswertungsschlüssel
    untauglich. Gebildet wird die Kennung deshalb aus den Maschinen-Feldern,
    von spezifisch nach allgemein:

    ``unsupported`` (Treiber wird nicht gesteuert) → ``emergency`` (Not-Aus
    sperrt die Entladung) → ``failsafe`` (kein brauchbarer Plan, Wechselrichter
    freigegeben) → die laufende Stellgröße (``charge_limit`` / ``discharge`` / ``grid_charge`` /
    ``release``) → ``normal``.
    """
    if status.get("supported") is False:
        return "unsupported"
    if status.get("emergency_blocked_slot") is not None:
        return "emergency"
    if status.get("failsafe_released"):
        return "failsafe"
    kind = status.get("active_kind")
    if kind in ("charge_limit", "discharge", "grid_charge", "release"):
        return kind
    return "normal"


def _build_snapshot_payload(
    hass, config, schedule_state, status, mode_str, soc_pct, now
):
    """Momentaufnahme für /v1/snapshot — Schema wie types.ts SnapshotPayload.

    Absichtlich unverändertes Schema: die produktive Integration schreibt in
    dieselbe Tabelle, und eine Auswertung über die ganze Flotte soll nicht
    zwischen zwei Spaltensätzen unterscheiden müssen. Drei Felder tragen unter
    dem Fahrplan eine andere Bedeutung — welche gilt, sagt die
    Steuerungs-Kennung im Profil:

    - ``state`` kommt aus dem Zustandsraum des Executors (siehe
      ``_snapshot_state``) statt aus der Zustands-Heuristik.
    - ``min_soc_dyn`` ist der Mindestladestand, mit dem der Fahrplan
      tatsächlich gerechnet hat (aus dem Ergebnis, nicht aus der
      Konfiguration — dort steht der Wert ungekappt). Ohne Plan bleibt er
      leer; einen dynamisch nachgerechneten Wert gibt es nicht mehr.
    - ``hysteresis`` bleibt leer — der Fahrplan hat keine.

    Die Leistungswerte kommen aus ``power_readings`` und damit aus derselben
    Quelle wie die Steuerung; ein nicht lesbarer Sensor wird ``None``, nicht 0.
    """
    def _kw(value):
        return None if value is None else round(float(value), 3)

    try:
        min_soc = int(round(float((schedule_state or {}).get("min_soc_pct"))))
    except (TypeError, ValueError):
        min_soc = None

    return {
        "ts": now.isoformat() if hasattr(now, "isoformat") else str(now),
        "state": _snapshot_state(status),
        "mode": mode_str,
        "soc_pct": None if soc_pct is None else int(round(float(soc_pct))),
        "pv_now_kw": _kw(compute_pv_now_kw(hass, config)),
        "consumption_now_kw": _kw(compute_house_load_kw(hass, config)),
        "grid_now_kw": _kw(compute_grid_export_kw(hass, config)),
        "battery_now_kw": _kw(compute_battery_now_kw(hass, config)),
        "min_soc_dyn": min_soc,
        "hysteresis": None,
    }


def _snapshot_slot_faellig(now_ts, letzter_slot):
    """Nummer des Halbstundenslots, wenn jetzt abzulegen ist — sonst ``None``.

    Zwei Bedingungen. Der Slot muss neu sein, sonst läge bei einem Guard-Takt
    von 30 s alle halbe Stunde ein Dutzend Aufnahmen vor. Und die Minute muss
    mindestens ``TELEMETRY_SNAPSHOT_OFFSET_MIN`` hinter dem Rasterbeginn
    liegen: Ohne diesen Versatz fiel die Aufnahme in denselben Guard-Lauf wie
    der Steuerbefehl zum Slotwechsel und maß den Aussetzer, den dieser Befehl
    am Wechselrichter auslöst (Begründung und Messwerte an der Konstante).

    Der Versatz kostet keine Aufnahme: Der Guard-Takt kommt alle 30 s vorbei,
    und wer zu früh dran ist, bekommt im selben Raster einfach den nächsten
    Lauf. Nur ein Neustart mitten im Raster kann eine überspringen, und das
    tat er vorher auch.
    """
    slot = now_ts.hour * 2 + now_ts.minute // TELEMETRY_SNAPSHOT_INTERVAL_MIN
    if slot == letzter_slot:
        return None
    if now_ts.minute % TELEMETRY_SNAPSHOT_INTERVAL_MIN < TELEMETRY_SNAPSHOT_OFFSET_MIN:
        return None
    return slot


def _in_start_schonfrist(category, start_ts, now_ts):
    """Liegt diese Meldung in der Schonfrist nach dem Start?

    Nur für die Kategorien aus ``TELEMETRY_START_SCHONFRIST_KATEGORIEN``:
    Planlauf und Schreibvorgang scheitern in den ersten Minuten regelmäßig,
    weil die Quell-Integration noch nicht so weit ist (Begründung an der
    Konstante). Sensorausfall, Failsafe und Not-Aus haben eigene, längere
    Schwellen und brauchen keine. Ohne Startzeit keine Frist — lieber eine
    Meldung zu viel als eine verschluckte.
    """
    if category not in TELEMETRY_START_SCHONFRIST_KATEGORIEN or start_ts is None:
        return False
    alter = (now_ts - start_ts).total_seconds()
    return 0 <= alter < TELEMETRY_START_SCHONFRIST_S


def _snapshot_queue_sichern(hass, data):
    """Warteschlange der Momentaufnahmen auf die Platte schreiben.

    Sofort und nicht verzögert: ``async_delay_save`` würde beim Neuladen
    mit dem Laden des neuen Eintrags um die Wette laufen. 48 kleine
    Schreibvorgänge am Tag kosten nichts.
    """
    store = data.get("telemetry_snapshot_store")
    if store is None:
        return
    inhalt = {"queue": list(data.get("telemetry_snapshot_queue") or [])}
    try:
        hass.async_create_task(store.async_save(inhalt))
    except Exception:  # pragma: no cover — defensive
        _LOGGER.exception("Telemetry: Snapshot-Warteschlange nicht gesichert")


def _dedup_pruefen(dedup, unterdrueckt, key, now_ts, fenster_s):
    """Darf gemeldet werden? Wenn ja: wie viele Vorkommen wurden verschluckt.

    Trennt die Entscheidung von der Closure in ``async_setup_entry``, damit
    sie prüfbar ist. Zwei Rückgabewerte, weil beides zusammengehört: Die
    Meldung allein ist irreführend, solange nicht dabeisteht, wie oft
    dieselbe Störung im geschlossenen Fenster noch auftrat. In Grünbach
    standen fünf Meldungen für 1258 Fehlversuche (21.09.2026) — an der Zahl
    hing, ob man den Fall für einen Ausrutscher oder für einen Dauerzustand
    hielt.

    Seiteneffekt ist Absicht: ``dedup`` und ``unterdrueckt`` werden
    fortgeschrieben, damit Zähler und Zeitstempel nicht auseinanderlaufen
    können.
    """
    last = dedup.get(key)
    if last is not None and (now_ts - last).total_seconds() < fenster_s:
        unterdrueckt[key] = unterdrueckt.get(key, 0) + 1
        return False, 0
    dedup[key] = now_ts
    return True, unterdrueckt.pop(key, 0)


def _check_schedule_health(schedule_state, status, mode, config, dedup, emit):
    """Störungsbilder, die es nur mit der Fahrplan-Steuerung gibt.

    Reine Funktion: ``emit`` ist der Melder (in der Integration
    ``_emit_failure_dedup``), ``dedup`` sein Gedächtnis — beides von außen,
    damit die Verzweigungen ohne Integrations-Setup prüfbar sind.

    Vier Kennungen. ``schedule_solver`` in jedem Modus, die drei anderen nur
    im Modus Ein: im Anzeige-Modus ist keine davon ein Problem, sondern der
    gewollte Zustand.

    - ``schedule_solver`` — der Fahrplan ließ sich nicht rechnen. Der Grund
      steht nur gekürzt im Kontext (bis zum ersten Doppelpunkt): das ist
      entweder unser eigener Klartext ("Verbrauchsprofil noch nicht geladen")
      oder der Name der Ausnahme. Der volle Text kann Pfade enthalten und
      bleibt deshalb lokal — dafür gibt es das Plan-Archiv auf der Anlage.
      Auch im Modus Aus (Kontext ``modus``): Der Plan wird dort genauso
      gerechnet und angezeigt, und eine Anlage, die nie einen bekommt, geht
      auch nie auf Ein — bis 2.1.94 sah man sie deshalb gar nicht (Fronius
      mit 33 kWh an 5 kW, 29.11.2026: kein einziger Plan, keine Meldung).
    - ``inverter_unsupported`` — kein Fehler des Geräts, aber im Modus Ein die
      Erklärung für "meine Anlage tut nichts".
    - ``schedule_stale`` — der Executor hat den Wechselrichter freigegeben,
      weil kein brauchbarer Plan mehr kam. Löst sich nicht selbst, solange der
      Runner hängt.
    - ``guard_emergency`` — anhaltender Netzbezug während einer Entladung hat
      den Not-Aus ausgelöst. Die Slot-Kennung ist Teil des Dedup-Schlüssels,
      jeder neue Slot meldet also erneut.

    Erholt sich ein Dauerzustand, wird sein Dedup-Schlüssel gelöscht: ein
    erneuter Ausfall meldet sich dann sofort und nicht erst nach sechs Stunden.
    """
    error = (schedule_state or {}).get("error")
    if error:
        grund = str(error).split(":")[0][:80]
        # Beim Solver reicht der Name der Ausnahme nicht: "RuntimeError"
        # deckt infeasible, unbounded und ein Zeitlimit gleichermaßen ab, und
        # die drei haben nichts miteinander zu tun. Am 22.09.2026 kostete
        # genau das einen halben Tag Suche. Der Status ist ein festes Wort
        # aus HiGHS — kein Pfad, kein Anlagenname, nichts Schützenswertes.
        # Haralds Meldung seit dem Umstieg auf seine Drei-Dateien-Fassung:
        # "Solver failed with status: Infeasible" (vorher unsere eigene mit
        # "Solver-Status:").
        for marke in ("Solver failed with status:", "Solver-Status:"):
            if marke in str(error):
                status_wort = str(error).split(marke)[-1].strip().lower()[:30]
                grund = f"{grund}: {status_wort}"[:80]
                break
        emit(
            category="schedule_solver",
            severity="error",
            message_hash=grund,
            context={"grund": grund, "modus": "ein" if mode == MODE_EIN else "aus"},
            dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
        )
    else:
        for key in [k for k in dedup if k[0] == "schedule_solver"]:
            dedup.pop(key, None)

    if mode != MODE_EIN:
        return

    if status.get("supported") is False:
        emit(
            category="inverter_unsupported",
            severity="warning",
            message_hash=config.get(CONF_INVERTER_TYPE) or "unknown",
            context={"inverter_type": config.get(CONF_INVERTER_TYPE)},
            dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
        )
        # Ohne Steuerung sagen die beiden folgenden Prüfungen nichts.
        return

    if status.get("failsafe_released"):
        emit(
            category="schedule_stale",
            severity="error",
            message_hash="failsafe_released",
            context={"last_run": (schedule_state or {}).get("last_run")},
            dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
        )
    else:
        dedup.pop(("schedule_stale", "failsafe_released"), None)

    slot = status.get("emergency_blocked_slot")
    if slot is not None:
        emit(
            category="guard_emergency",
            severity="warning",
            message_hash=str(slot),
            context={
                "slot": str(slot),
                "emergency_runs": status.get("emergency_runs"),
            },
        )

    # Befehle, die quittiert wurden, aber nicht ankommen: Guard 3 hat bei der
    # Entladung aufgegeben, oder die Netzladung lädt die Batterie nicht (nur
    # gemeldet, siehe ScheduleExecutor._netzladung_pruefen). Ein „True" des
    # Treibers ist kein Beweis — ohne diese Meldung sähe man das nur am Gerät.
    action = status.get("plan_action") or {}
    if status.get("wirkung_wirkungslos"):
        emit(
            category="guard_wirkung",
            severity="warning",
            message_hash="entladung",
            context={
                "inverter_type": config.get(CONF_INVERTER_TYPE),
                "soll_kw": status.get("written_discharge_kw"),
                "ziel_soc": status.get("written_target_soc"),
                "slot": action.get("slot"),
            },
        )
    if status.get("deckel_wirkungslos"):
        # Zwei Richtungen, zwei Kennungen: „deckel" — die Batterie entlädt
        # über dem Deckel; „deckel_steht" — sie gibt trotz Deckel nichts,
        # während das Netz über der Grenze liegt. Getrennt, damit die eine
        # die andere im Dedup nicht verschluckt; die Ursachen sind andere.
        richtung = status.get("deckel_richtung")
        emit(
            category="guard_wirkung",
            severity="warning",
            message_hash="deckel_steht" if richtung == "steht" else "deckel",
            context={
                "inverter_type": config.get(CONF_INVERTER_TYPE),
                "deckel_kw": status.get("written_entladedeckel_kw"),
                "ist_kw": status.get("deckel_ist_kw"),
                "richtung": richtung,
                "slot": action.get("slot"),
            },
        )
    if status.get("deckel_fremd_w") is not None:
        # Das Gerät begrenzt die Entladung, ohne Deckel von uns (Victron
        # „Max. Wechselrichterleistung" ≥ 0) — siehe _fremddeckel_pruefen.
        emit(
            category="guard_wirkung",
            severity="warning",
            message_hash="deckel_fremd",
            context={
                "inverter_type": config.get(CONF_INVERTER_TYPE),
                "geraet_w": status.get("deckel_fremd_w"),
            },
        )
    if status.get("netzladung_wirkungslos"):
        emit(
            category="guard_wirkung",
            severity="warning",
            message_hash="netzladung",
            context={
                "inverter_type": config.get(CONF_INVERTER_TYPE),
                "soll_kw": status.get("written_grid_charge_kw"),
                "ist_kw": status.get("netzladung_ist_kw"),
                "ziel_soc": status.get("written_target_soc"),
                "slot": action.get("slot"),
            },
        )


# Eine neue Monatsspitze über der Grenze meldet ``peak_exceeded`` erneut erst,
# wenn sie die zuletzt gemeldete um so viel übersteigt (siehe unten).
PEAK_MELDUNG_ANSTIEG_KW = 0.2


def _check_spitzenkappung_health(status, mode, config, spitze, kappung, merker, soc, emit):
    """Probleme der Spitzenkappung — gemeldet nur, wenn sie wirken soll.

    Reine Funktion wie ``_check_schedule_health``: ``spitze`` ist die
    Leistungsspitze (``monat``, ``spitze``), ``kappung`` der Status der
    Verbraucher-Stufe (``Spitzenkappung.status()``), ``merker`` ein dict, das
    die zuletzt gesehene Monatsspitze hält.

    - ``peak_exceeded`` — eine neue Monatsspitze über dem Grenzwert, obwohl
      die Spitzenkappung an war (Modus Ein, keine Pause). Genau das soll sie
      verhindern; der Kontext sagt, warum es nicht gereicht hat: Ladestand
      gegen Schwelle, Deckel, Reserve, was abgeschaltet war, was der
      Executor gerade tat. Die erste Spitze eines Monats zählt ab 0, beim
      Start (leerer Merker) wird nur gemerkt — eine alte Spitze ist kein
      neues Problem.
    - ``peak_switch`` — ein Verbraucher ließ sich nicht schalten (Dienst
      fehlgeschlagen). Ohne Entität und ohne Fehlertext, nur der
      Ausnahmetyp: beides gehört der Anlage.
    """
    if not config.get("spitzenkappung_enabled") or mode != MODE_EIN or status.get("pause_bis"):
        merker.clear()
        return
    eintrag = getattr(spitze, "spitze", None) or {}
    monat = getattr(spitze, "monat", None)
    kw = eintrag.get("kw")
    if monat is not None and isinstance(kw, (int, float)):
        try:
            grenze = float(config.get("spitzenkappung_grenze_kw") or 5.0)
        except (TypeError, ValueError):
            grenze = 5.0
        if not merker:
            # Eine Spitze über der Grenze, die beim Start schon steht, gilt
            # als gemeldet: Erst ein deutlicher Anstieg ist wieder neu.
            merker.update(monat=monat, kw=float(kw),
                          gemeldet_kw=float(kw) if float(kw) > grenze else None)
        else:
            gleicher_monat = merker.get("monat") == monat
            vorher = float(merker.get("kw") or 0.0) if gleicher_monat else 0.0
            gemeldet = merker.get("gemeldet_kw") if gleicher_monat else None
            if float(kw) > vorher + 0.005:
                merker.update(monat=monat, kw=float(kw), gemeldet_kw=gemeldet)
                # Das erste Überschreiten der Grenze im Monat immer, danach
                # erst ab PEAK_MELDUNG_ANSTIEG_KW über der zuletzt gemeldeten
                # Spitze: Über der Grenze kappt die Batterie auf die
                # Monatsspitze, ein paar Watt mehr sagen nichts Neues
                # (Kloibhofer 5,46 → 5,47 kW, EWA-HAG-0013 4,36 → 4,40 kW, 08.12.2026).
                if float(kw) > grenze and (
                    gemeldet is None or float(kw) >= float(gemeldet) + PEAK_MELDUNG_ANSTIEG_KW
                ):
                    merker["gemeldet_kw"] = float(kw)
                    batterie = status.get("spitzenkappung") or {}
                    emit(
                        category="peak_exceeded",
                        severity="warning",
                        message_hash="neue_monatsspitze",
                        context={
                            "kw": round(float(kw), 2),
                            "grenze_kw": grenze,
                            "vorher_kw": round(vorher, 2),
                            "start": eintrag.get("start"),
                            "inverter_type": config.get(CONF_INVERTER_TYPE),
                            "soc": None if soc is None else round(float(soc), 1),
                            "aktiv": status.get("active_kind"),
                            "batterie": {
                                k: batterie.get(k)
                                for k in ("aktiv", "reserve_pct", "schwelle_pct", "deckel_kw", "grund")
                            } if batterie else None,
                            "abgeschaltet": len((kappung or {}).get("abgeschaltet") or []),
                        },
                    )
    fehler = (kappung or {}).get("fehler")
    if fehler:
        emit(
            category="peak_switch",
            severity="error",
            message_hash="schalten_fehlgeschlagen",
            # Nur der Ausnahmetyp: Der Fehlertext kommt von HA bzw. der
            # fremden Integration und enthält oft Entity-ID oder IP-Adresse
            # („Failed to connect to 192.168.1.40“) — die gehören der Anlage.
            context={"grund": str((kappung or {}).get("fehler_art") or "unbekannt")[:40]},
        )


# Spielraum unter der Mindestladung am Abend, bevor sie als verfehlt gilt
# (Prozentpunkte): SOC-Sensoren melden ganze Prozent, und der Plan rechnet
# mit Prognose — ein Punkt daneben ist kein Versagen.
ABENDLADUNG_TOLERANZ_PCT = 3.0
# Ein gemerkter Termin, der länger als das vorbei ist, wurde nicht geprüft,
# weil die Prüfung nicht lief (Telemetrie aus) — er wird verworfen.
ABENDLADUNG_VERFALL = timedelta(hours=1)


def _check_abendladung_health(schedule_state, mode, config, soc, merker, jetzt, emit):
    """Mindestladung am Abend verfehlt — gemeldet einmal je Termin.

    Reine Funktion wie ``_check_schedule_health``. ``merker`` hält den
    nächsten Termin aus dem jüngsten Plan (``netzladen_abend``): Jeder
    Planlauf kann ihn verschieben, weil sich das Ende der PV-Zeit mit der
    Prognose bewegt. Ist er vorbei (Ende seines Slots), wird einmal geprüft:
    gemessener Ladestand mehr als ``ABENDLADUNG_TOLERANZ_PCT`` unter dem
    Schwellwert → ``abendladung`` mit dem, was der Plan dort erwartet hatte.

    Ein gemerkter, noch ungeprüfter Termin wird nur durch einen Termin
    desselben Kalendertags ersetzt (die PV-Zeit verschiebt sich), nie durch
    einen späteren Tag.

    Nur im Modus Ein (eine Pause kommt hier schon als Aus an): Ohne
    Steuerung lädt niemand aus dem Netz, ein verfehlter Wert ist dann kein
    Versagen. Der Guard-Lauf ruft diese Prüfung nur im Telemetrie-Block auf,
    und der läuft im Modus Aus gar nicht — das Leeren des Merkers dort
    übernimmt ``_abendladung_merker_ruhe``. Erklärt, warum eine Anlage abends leerer ist als eingestellt —
    zu optimistische Prognose, keine Viertelstunde mehr frei, Netzgrenze,
    oder ein Ladebefehl ohne Wirkung (der kommt zusätzlich als
    ``guard_wirkung``/``netzladung``).
    """
    if mode != MODE_EIN:
        _abend_merker_leeren(merker)
        return
    termin = merker.get("t")
    if termin is not None:
        try:
            ende = datetime.fromisoformat(termin) + timedelta(minutes=15)
        except (TypeError, ValueError):
            ende = None
        if ende is None:
            _abend_merker_leeren(merker)
        elif jetzt >= ende + ABENDLADUNG_VERFALL:
            # Längst vorbei und nie geprüft: Diese Prüfung lief in der
            # Zwischenzeit nicht (Telemetrie aus, später eingeschaltet). Der
            # Ladestand von jetzt sagt nichts über den Termin — prüfen wäre
            # ein Fehlalarm.
            _abend_merker_leeren(merker)
        elif jetzt >= ende:
            ziel = float(merker.get("ziel_pct") or 0.0)
            if soc is not None and float(soc) < ziel - ABENDLADUNG_TOLERANZ_PCT:
                kontext = {
                    "ziel_pct": ziel,
                    "soc": round(float(soc), 1),
                    "geplant_pct": merker.get("geplant_pct"),
                    "termin": termin,
                    "inverter_type": config.get(CONF_INVERTER_TYPE),
                }
                # Deckelte eine Grenze am Zähler die Netzladung (Spitzenkappung,
                # Netzgrenze), ist das verfehlte Ziel eine Einstellungsfrage,
                # kein Versagen der Steuerung.
                if merker.get("begrenzung"):
                    kontext["begrenzung"] = merker["begrenzung"]
                emit(
                    category="abendladung",
                    severity="warning",
                    message_hash="verfehlt",
                    context=kontext,
                )
            _abend_merker_leeren(merker)
            # Höchstens eine Prüfung je Tag (Datum des Termins, Ortszeit).
            merker["geprueft_datum"] = termin[:10]
    abend = (schedule_state or {}).get("netzladen_abend") or {}
    gemerkt = None
    if merker.get("t") is not None:
        try:
            gemerkt = datetime.fromisoformat(merker["t"]).date()
        except (TypeError, ValueError):
            gemerkt = None
    for eintrag in abend.get("termine") or []:
        try:
            neu = datetime.fromisoformat(eintrag["t"])
            if neu + timedelta(minutes=15) <= jetzt:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        if neu.date().isoformat() == merker.get("geprueft_datum"):
            # Dieser Tag ist schon geprüft. Verschiebt die Prognose das Ende
            # der PV-Zeit danach noch (oder bekommt der Tag einen zweiten
            # Termin), gäbe es sonst eine zweite Meldung für denselben Abend.
            continue
        if gemerkt is not None and neu.date() > gemerkt:
            # Der gemerkte Termin ist noch ungeprüft, und der Plan nennt
            # schon morgen. Genau das ist der Fehlerfall: Endet die PV früher
            # als prognostiziert, fällt der heutige Termin aus dem Plan (er
            # liegt nicht mehr vor dem Ende der Erzeugung), und der Merker
            # sprang bisher auf morgen — geprüft wurde dann nie. Also bleibt
            # der heutige stehen, bis er vorbei ist.
            break
        merker.update(
            t=eintrag["t"], geplant_pct=eintrag.get("geplant_pct"), ziel_pct=abend.get("ziel_pct"),
            begrenzung=eintrag.get("begrenzung"),
        )
        break
    else:
        if not abend:
            _abend_merker_leeren(merker)


def _abend_merker_leeren(merker: dict) -> None:
    """Gemerkten Termin verwerfen — ``geprueft_datum`` bleibt.

    Das geprüfte Datum überlebt jedes Leeren, auch Pause und Modus Aus:
    Sonst prüfte ein Wechsel Aus → Ein am selben Abend einen zweiten Termin
    desselben Tages, und es gäbe zwei Meldungen für einen Tag.
    """
    geprueft = merker.get("geprueft_datum")
    merker.clear()
    if geprueft is not None:
        merker["geprueft_datum"] = geprueft


def _abendladung_merker_ruhe(data: dict, mode: str) -> None:
    """Merker der Mindestladung und der Monatsspitze leeren, solange nicht
    gesteuert wird.

    Läuft in jedem Guard-Lauf, außerhalb des Telemetrie-Blocks: Der ruft
    ``_check_abendladung_health`` nur mit ``mode != MODE_AUS`` auf, deren
    eigener Zweig für „nicht Ein" war dort also tot. Ging die Anlage mit einem
    gemerkten Termin in Pause oder Aus und kam erst nach ihm zurück, prüfte
    der erste Lauf im Modus Ein einen Termin, für den niemand geladen hatte —
    ein Fehlalarm.
    """
    if mode != MODE_EIN:
        merker = data.get("telemetry_abend_merker")
        if merker:
            _abend_merker_leeren(merker)
        # Dasselbe Loch hatte die Monatsspitze: Ihr Merker hielt im Modus Aus
        # die Spitze von davor, und der erste Lauf im Modus Ein meldete eine
        # Spitze, die ohne Steuerung entstanden war (Grünbach 08.11.2026:
        # 16,2 kW, absichtlich ausgelöst bei Optimierung Aus). Leer beginnt
        # der Merker wieder mit „nur merken".
        spitze_merker = data.get("telemetry_spitze_merker")
        if spitze_merker:
            spitze_merker.clear()


PLATFORMS: list[str] = ["sensor", "select"]

async def async_backfill_hausverbrauch_stats(
    hass: HomeAssistant, config: dict, entry_id: str | None = None
) -> None:
    """Backfill Hausverbrauch statistics from source sensors on every startup.

    Calculates historical Hausverbrauch = max(PV - Battery - Grid - Heizstab, 0)
    per hour from the source sensors and imports them into the HA recorder so
    that the ConsumptionCoordinator can build a consumption profile
    immediately.

    Fills only hours that have no statistic yet — the sensor's own hourly
    means are measurements and win over a reconstruction
    (``power_readings.backfill_stunden``). Once per formula change
    (``BACKFILL_FORMEL``, remembered per entry) the whole lookback window is
    rewritten, which repairs what an older formula wrote.

    Silently returns on any error to never block integration startup.
    """
    try:
        from datetime import timezone
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import (
            statistics_during_period,
            async_import_statistics,
        )
        from homeassistant.components.recorder.models import (
            StatisticMetaData,
            StatisticData,
        )
        # StatisticMeanType ist neueres HA — vor 2026.x lebt mean_type als
        # kwarg von async_import_statistics. Wir versuchen den modernen Pfad
        # und fallen sonst auf das Legacy-Verhalten zurück.
        try:
            from homeassistant.components.recorder.models import StatisticMeanType
        except ImportError:  # pragma: no cover — alte HA-Versionen
            StatisticMeanType = None  # type: ignore[assignment]

        now = datetime.now(tz=timezone.utc)
        recorder_instance = get_instance(hass)

        # --- Read source sensor IDs from config ---
        pv_id = config.get(CONF_PV_POWER_SENSOR, "")
        pv2_id = config.get(CONF_PV_POWER_SENSOR_2, "")
        # Battery: either a single signed sensor OR a charge / discharge pair
        battery_charge_id = config.get(CONF_BATTERY_POWER_CHARGE_SENSOR, "")
        battery_discharge_id = config.get(CONF_BATTERY_POWER_DISCHARGE_SENSOR, "")
        has_battery_pair = bool(battery_charge_id and battery_discharge_id)
        battery_single_id = config.get(CONF_BATTERY_POWER_SENSOR, "")
        # Grid: either a single signed sensor OR an export / import pair
        grid_export_id = config.get(CONF_GRID_POWER_EXPORT_SENSOR, "")
        grid_import_id = config.get(CONF_GRID_POWER_IMPORT_SENSOR, "")
        has_grid_pair = bool(grid_export_id and grid_import_id)
        grid_single_id = config.get(CONF_GRID_POWER_SENSOR, "")

        # Decide which entity IDs to actually load history for
        battery_source_ids = (
            [battery_charge_id, battery_discharge_id]
            if has_battery_pair
            else [battery_single_id] if battery_single_id else []
        )
        grid_source_ids = (
            [grid_export_id, grid_import_id]
            if has_grid_pair
            else [grid_single_id] if grid_single_id else []
        )

        if not pv_id or not battery_source_ids or not grid_source_ids:
            _LOGGER.warning(
                "Hausverbrauch backfill skipped — sensor IDs not configured "
                "(PV=%s, Battery=%s, Grid=%s)",
                pv_id or "(empty)",
                battery_source_ids or "(empty)",
                grid_source_ids or "(empty)",
            )
            return

        # Sign conventions per inverter type. For pair configs the synthetic
        # sensor is already canonical, so the convention is identity (1, 1)
        # for those — encoded in INVERTER_SIGN_CONVENTIONS for fronius_gen24.
        # resolve_backfill_signs berücksichtigt zusätzlich Huawei-EMMA-Sensoren
        # (invertiertes Vorzeichen) — MUSS identisch zu den Live-Pfaden sein,
        # sonst überschreibt der Backfill bei jedem Start die korrekt
        # aufgezeichnete Statistik mit falsch berechneten Werten.
        from .power_readings import resolve_backfill_signs
        battery_sign, grid_sign = resolve_backfill_signs(config)

        from .coordinator import lookback_wochen

        lookback_weeks = lookback_wochen(config)
        start_time = now - timedelta(weeks=lookback_weeks)

        # --- Determine unit conversion factors for source sensors ---
        # Statistics are stored in the unit they were recorded in; that unit
        # lives in their metadata. The live state is only a fallback — right
        # after an HA start a sensor may have none yet (backfill_faktor_kw).
        from homeassistant.components.recorder.statistics import get_metadata

        def _zustand_einheit(entity_id: str) -> str | None:
            state = hass.states.get(entity_id)
            if state is None or not hasattr(state, "attributes"):
                return None
            return state.attributes.get("unit_of_measurement") or ""

        # Heizstab: dieselbe Entität, aus der die Energiebilanz liest (über
        # die unique_id, nicht über einen geratenen Namen). Ohne Heizstab
        # oder ohne Entität bleibt die Reihe leer und zählt als 0.
        heiz_id = ""
        if entry_id and heizstab_enabled(config):
            from homeassistant.helpers import entity_registry as er

            heiz_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{DOMAIN}_{entry_id}_heizstab_leistung"
            ) or ""

        # Auto an der Ambibox: ebenfalls unser eigener Sensor (kW, Laden
        # positiv, Rückspeisen negativ). Zählt wie der Heizstab nicht zum Haus.
        auto_id = ""
        if entry_id and ambibox_enabled(config):
            from homeassistant.helpers import entity_registry as er

            auto_id = er.async_get(hass).async_get_entity_id(
                "sensor", DOMAIN, f"{DOMAIN}_{entry_id}_auto_ladeleistung"
            ) or ""

        # Der Heizstab-Sensor ist unser eigener und immer kW — er hat beim
        # ersten Start weder Zustand noch Statistik, das darf nicht abbrechen.
        faktor_ids = {pv_id, *battery_source_ids, *grid_source_ids}
        if pv2_id:
            faktor_ids.add(pv2_id)
        metadaten = await recorder_instance.async_add_executor_job(
            lambda: get_metadata(hass, statistic_ids=faktor_ids)
        )
        faktoren: dict[str, float] = {}
        history_faktoren: dict[str, float] = {}
        for eid in faktor_ids:
            meta = metadaten.get(eid)
            statistik_einheit = (
                (meta[1].get("unit_of_measurement") or "") if meta else None
            )
            history_faktoren[eid] = history_faktor_kw(_zustand_einheit(eid), statistik_einheit)
            faktor = backfill_faktor_kw(statistik_einheit, _zustand_einheit(eid))
            if faktor is None:
                # Raten hat 45 Stunden mit bis zu 46 kW erzeugt — lieber
                # beim nächsten Start noch einmal (Formelstand bleibt alt).
                _LOGGER.warning(
                    "Hausverbrauch backfill skipped — unit of %s unknown "
                    "(no statistics metadata, no state yet)", eid,
                )
                return
            faktoren[eid] = faktor

        pv_factor = faktoren[pv_id]
        pv2_factor = faktoren[pv2_id] if pv2_id else 1.0
        heiz_factor = 1.0
        battery_factors = {eid: faktoren[eid] for eid in battery_source_ids}
        grid_factors = {eid: faktoren[eid] for eid in grid_source_ids}

        _LOGGER.debug(
            "Backfill unit factors: PV=%.3f, PV2=%.3f, Battery=%s, Grid=%s",
            pv_factor, pv2_factor, battery_factors, grid_factors,
        )

        # --- Load mean statistics for all source sensors ---
        sensor_ids = set(faktor_ids)
        if heiz_id:
            sensor_ids.add(heiz_id)
        if auto_id:
            sensor_ids.add(auto_id)

        result = await recorder_instance.async_add_executor_job(
            statistics_during_period,
            hass,
            start_time,
            now,
            sensor_ids | {CONSUMPTION_SENSOR},
            "hour",
            # Ausdrücklich kW: ohne ``units`` liefert HA die Anzeige-Einheit,
            # und die weicht von der gespeicherten ab (backfill_faktor_kw).
            {"power": "kW"},
            {"mean"},
        )

        pv_entries = result.get(pv_id, [])
        pv2_entries = result.get(pv2_id, []) if pv2_id else []
        heiz_entries = result.get(heiz_id, []) if heiz_id else []
        auto_entries = result.get(auto_id, []) if auto_id else []

        # Formelstand je Entry: nach einem Wechsel einmal alles neu schreiben,
        # sonst nur Lücken füllen (Begründung in backfill_stunden).
        from homeassistant.helpers.storage import Store

        formel_store = Store(hass, 1, f"{DOMAIN}_{entry_id or 'default'}_backfill")
        gespeichert = await formel_store.async_load() or {}
        alles_neu = int(gespeichert.get("formel", 0) or 0) < BACKFILL_FORMEL

        # --- Index entries by start timestamp, converting to kW ---
        def _index_by_start(entries: list[dict], factor: float = 1.0) -> dict[float, float]:
            indexed: dict[float, float] = {}
            for e in entries:
                ts = e.get("start") or e.get("start_ts")
                mean = e.get("mean")
                if ts is None or mean is None:
                    continue
                if isinstance(ts, str):
                    ts_float = datetime.fromisoformat(ts).timestamp()
                else:
                    ts_float = float(ts)
                indexed[ts_float] = mean * factor
            return indexed

        # Battery / grid pair-or-single: produce a signed kW series per metric.
        # When a pair is configured: signed = pos − neg (canonical), then *
        # sign convention from INVERTER_SIGN_CONVENTIONS (identity for Fronius).
        # When a single sensor is configured: raw * sign convention as before.
        def _combine_pair_signed(
            entries_pos: list[dict], entries_neg: list[dict],
            factor_pos: float, factor_neg: float,
            sign: int,
        ) -> dict[float, float]:
            pos = _index_by_start(entries_pos, factor_pos)
            neg = _index_by_start(entries_neg, factor_neg)
            keys = set(pos.keys()) | set(neg.keys())
            return {ts: (pos.get(ts, 0.0) - neg.get(ts, 0.0)) * sign for ts in keys}

        def _single_signed(entries: list[dict], factor: float, sign: int) -> dict[float, float]:
            return {ts: v * sign for ts, v in _index_by_start(entries, factor).items()}

        any_battery_entries = any(result.get(eid) for eid in battery_source_ids)
        any_grid_entries = any(result.get(eid) for eid in grid_source_ids)
        use_history_fallback = (
            not pv_entries or not any_battery_entries or not any_grid_entries
        )

        if use_history_fallback:
            _LOGGER.info(
                "Backfill: no long-term statistics for source sensors "
                "(PV=%d, Battery=%s, Grid=%s), trying state history fallback",
                len(pv_entries),
                {eid: len(result.get(eid, [])) for eid in battery_source_ids},
                {eid: len(result.get(eid, [])) for eid in grid_source_ids},
            )
            # --- Fallback: read short-term state history and aggregate hourly ---
            from homeassistant.components.recorder.history import (
                get_significant_states,
            )

            def _load_history():
                return get_significant_states(
                    hass, start_time, now, list(sensor_ids),
                    significant_changes_only=False,
                )

            history = await recorder_instance.async_add_executor_job(_load_history)

            def _history_to_hourly_means(
                states: list,
            ) -> dict[float, float]:
                """Aggregate state history entries into hourly means."""
                from collections import defaultdict
                hourly: dict[float, list[float]] = defaultdict(list)
                for state in states:
                    try:
                        val = float(state.state)
                    except (ValueError, TypeError):
                        continue
                    # Truncate to hour
                    ts = state.last_updated.replace(
                        minute=0, second=0, microsecond=0
                    )
                    hour_ts = ts.timestamp()
                    hourly[hour_ts].append(val)
                result: dict[float, float] = {}
                for hour_ts, values in hourly.items():
                    result[hour_ts] = sum(values) / len(values)
                return result

            pv_by_ts = _history_to_hourly_means(history.get(pv_id, []))
            pv2_by_ts = _history_to_hourly_means(
                history.get(pv2_id, [])
            ) if pv2_id else {}

            def _apply_factor(by_ts: dict[float, float], factor: float) -> dict[float, float]:
                if factor == 1.0:
                    return by_ts
                return {ts: v * factor for ts, v in by_ts.items()}

            pv_by_ts = _apply_factor(pv_by_ts, history_faktoren[pv_id])
            pv2_by_ts = _apply_factor(pv2_by_ts, history_faktoren[pv2_id]) if pv2_by_ts else {}
            heiz_by_ts = _apply_factor(
                _history_to_hourly_means(history.get(heiz_id, [])), heiz_factor
            ) if heiz_id else {}
            auto_by_ts = _history_to_hourly_means(
                history.get(auto_id, [])
            ) if auto_id else {}

            if has_battery_pair:
                pos_h = _apply_factor(
                    _history_to_hourly_means(history.get(battery_charge_id, [])),
                    history_faktoren[battery_charge_id],
                )
                neg_h = _apply_factor(
                    _history_to_hourly_means(history.get(battery_discharge_id, [])),
                    history_faktoren[battery_discharge_id],
                )
                keys = set(pos_h) | set(neg_h)
                battery_by_ts = {
                    ts: (pos_h.get(ts, 0.0) - neg_h.get(ts, 0.0)) * battery_sign
                    for ts in keys
                }
            else:
                bat_h = _apply_factor(
                    _history_to_hourly_means(history.get(battery_single_id, [])),
                    history_faktoren[battery_single_id],
                )
                battery_by_ts = {ts: v * battery_sign for ts, v in bat_h.items()}

            if has_grid_pair:
                pos_h = _apply_factor(
                    _history_to_hourly_means(history.get(grid_export_id, [])),
                    history_faktoren[grid_export_id],
                )
                neg_h = _apply_factor(
                    _history_to_hourly_means(history.get(grid_import_id, [])),
                    history_faktoren[grid_import_id],
                )
                keys = set(pos_h) | set(neg_h)
                grid_by_ts = {
                    ts: (pos_h.get(ts, 0.0) - neg_h.get(ts, 0.0)) * grid_sign
                    for ts in keys
                }
            else:
                grid_h = _apply_factor(
                    _history_to_hourly_means(history.get(grid_single_id, [])),
                    history_faktoren[grid_single_id],
                )
                grid_by_ts = {ts: v * grid_sign for ts, v in grid_h.items()}

            if not pv_by_ts or not battery_by_ts or not grid_by_ts:
                _LOGGER.warning(
                    "Hausverbrauch backfill skipped — no state history "
                    "(PV=%d, Battery=%d, Grid=%d hours)",
                    len(pv_by_ts), len(battery_by_ts), len(grid_by_ts),
                )
                return

            _LOGGER.info(
                "Backfill: loaded state history "
                "(PV=%d, Battery=%d, Grid=%d hours)",
                len(pv_by_ts), len(battery_by_ts), len(grid_by_ts),
            )
        else:
            pv_by_ts = _index_by_start(pv_entries, pv_factor)
            pv2_by_ts = _index_by_start(pv2_entries, pv2_factor) if pv2_entries else {}
            heiz_by_ts = _index_by_start(heiz_entries, heiz_factor) if heiz_entries else {}
            auto_by_ts = _index_by_start(auto_entries) if auto_entries else {}

            if has_battery_pair:
                battery_by_ts = _combine_pair_signed(
                    result.get(battery_charge_id, []),
                    result.get(battery_discharge_id, []),
                    battery_factors[battery_charge_id],
                    battery_factors[battery_discharge_id],
                    battery_sign,
                )
            else:
                battery_by_ts = _single_signed(
                    result.get(battery_single_id, []),
                    battery_factors[battery_single_id],
                    battery_sign,
                )

            if has_grid_pair:
                grid_by_ts = _combine_pair_signed(
                    result.get(grid_export_id, []),
                    result.get(grid_import_id, []),
                    grid_factors[grid_export_id],
                    grid_factors[grid_import_id],
                    grid_sign,
                )
            else:
                grid_by_ts = _single_signed(
                    result.get(grid_single_id, []),
                    grid_factors[grid_single_id],
                    grid_sign,
                )

        # --- Calculate Hausverbrauch for each hour where all 3 have data ---
        if not set(pv_by_ts) & set(battery_by_ts) & set(grid_by_ts):
            _LOGGER.warning("Hausverbrauch backfill skipped — no overlapping timestamps")
            return

        # Stunden, für die der Sensor schon eine Statistik hat — sie bleiben
        # stehen, außer nach einem Formelwechsel.
        vorhanden = set(_index_by_start(result.get(CONSUMPTION_SENSOR, [])))

        # battery_by_ts / grid_by_ts are already in canonical signed kW
        # (positive = charging / positive = export). No further sign flip.
        # Heizstab und Auto stehen beide außerhalb des Hauses — eine Reihe.
        if auto_by_ts:
            heiz_by_ts = dict(heiz_by_ts)
            for ts, kw in auto_by_ts.items():
                heiz_by_ts[ts] = heiz_by_ts.get(ts, 0.0) + kw
        stunden, skipped = backfill_stunden(
            pv_by_ts, pv2_by_ts, battery_by_ts, grid_by_ts, heiz_by_ts,
            vorhanden=vorhanden,
            alles_neu=alles_neu,
        )
        common_timestamps = [ts for ts, *_ in stunden]
        statistics: list[StatisticData] = []
        battery_stats: list[StatisticData] = []
        grid_stats: list[StatisticData] = []
        for ts, hausverbrauch, bat, grid in stunden:
            value = round(hausverbrauch, 3)
            hour_dt = datetime.fromtimestamp(ts, tz=timezone.utc)
            statistics.append(
                StatisticData(start=hour_dt, mean=value, state=value)
            )
            # Synthetic combined sensors get their own historical statistics
            # so the Energy Dashboard / charts can show them just like a
            # native sensor with full history.
            if has_battery_pair:
                battery_stats.append(
                    StatisticData(start=hour_dt, mean=round(bat, 3), state=round(bat, 3))
                )
            if has_grid_pair:
                grid_stats.append(
                    StatisticData(start=hour_dt, mean=round(grid, 3), state=round(grid, 3))
                )
        if skipped:
            _LOGGER.info("Backfill: skipped %d entries > 50 kW (unrealistic)", skipped)

        # --- Import statistics ---
        def _import(stat_id: str, name: str, data: list[StatisticData]) -> None:
            if not data:
                return
            # Neuere HA-Versionen (2026.x+) erwarten mean_type als Feld in
            # StatisticMetaData. Auf älteren Versionen lebt es als kwarg.
            # HA 2026.11: unit_class wird Pflicht — "power" passt zur Einheit
            # kW (analog Energie/Volume/...). Ohne dieses Feld loggt
            # homeassistant.helpers.frame eine Deprecation-Warnung.
            meta_kwargs = {
                "has_mean": True,
                "has_sum": False,
                "name": name,
                "source": "recorder",
                "statistic_id": stat_id,
                "unit_of_measurement": "kW",
                "unit_class": "power",
            }
            if StatisticMeanType is not None:
                meta_kwargs["mean_type"] = StatisticMeanType.ARITHMETIC
            try:
                meta = StatisticMetaData(**meta_kwargs)
            except TypeError:
                # Älteres HA ohne unit_class- und/oder mean_type-Felder.
                # Schrittweise abwerfen, bis StatisticMetaData die Kwargs
                # akzeptiert (Legacy-Kompatibilität).
                meta_kwargs.pop("unit_class", None)
                try:
                    meta = StatisticMetaData(**meta_kwargs)
                except TypeError:
                    meta_kwargs.pop("mean_type", None)
                    meta = StatisticMetaData(**meta_kwargs)
            try:
                async_import_statistics(hass, meta, data)
            except TypeError:
                # Theoretisch unerreichbar — wenn StatisticMetaData den
                # mean_type aufgenommen hat, akzeptiert async_import_statistics
                # ihn nicht mehr als kwarg. Defensiver Fallback auf Legacy-API.
                async_import_statistics(hass, meta, data, mean_type="arithmetic")

        _import(
            CONSUMPTION_SENSOR,
            "EEG Energy Optimizer Hausverbrauch",
            statistics,
        )
        if has_battery_pair:
            _import(
                COMBINED_BATTERY_POWER_SENSOR_ID,
                "EEG Energy Optimizer Batterieleistung",
                battery_stats,
            )
        if has_grid_pair:
            _import(
                COMBINED_GRID_POWER_SENSOR_ID,
                "EEG Energy Optimizer Netzleistung",
                grid_stats,
            )

        # Erst NACH dem Import merken: bricht er ab, schreibt der nächste
        # Start das Fenster noch einmal ganz neu.
        if alles_neu:
            await formel_store.async_save({"formel": BACKFILL_FORMEL})

        if not common_timestamps:
            _LOGGER.debug("Hausverbrauch backfill: keine Lücken zu füllen")
            return

        start_date = datetime.fromtimestamp(
            common_timestamps[0], tz=timezone.utc
        ).strftime("%Y-%m-%d")
        end_date = datetime.fromtimestamp(
            common_timestamps[-1], tz=timezone.utc
        ).strftime("%Y-%m-%d")
        extra = ""
        if has_battery_pair or has_grid_pair:
            extra = (
                f" (+ {len(battery_stats)} Batterie / {len(grid_stats)} Netz "
                "synthetic statistics)"
            )
        _LOGGER.info(
            "Backfilled %d hourly statistics for Hausverbrauch from %s to %s%s%s",
            len(statistics),
            start_date,
            end_date,
            extra,
            " — Formelwechsel, Fenster komplett neu" if alles_neu else "",
        )

    except Exception:
        _LOGGER.exception("Hausverbrauch backfill failed (non-critical)")

PANEL_FRONTEND_URL = "/eeg_optimizer_panel"
PANEL_ICON = "mdi:battery-charging-high"
PANEL_TITLE = "EEG Energy Optimizer"
PANEL_URL_PATH = "eeg-optimizer"


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entry from older versions."""
    if entry.version < 3:
        new_data = {**entry.data}
        # Add Phase 3 defaults for missing keys
        new_data.setdefault("ueberschuss_schwelle", 1.25)
        new_data.setdefault("morning_end_time", "10:00")
        new_data.setdefault("discharge_start_time", "20:00")
        new_data.setdefault("discharge_power_kw", 3.0)
        new_data.setdefault("min_soc", 10)
        new_data.setdefault("safety_buffer_pct", 25)
        hass.config_entries.async_update_entry(entry, data=new_data, version=3)

    if entry.version < 4:
        new_data = {**entry.data}
        new_data.setdefault("setup_complete", False)
        hass.config_entries.async_update_entry(entry, data=new_data, version=4)

    if entry.version < 5:
        new_data = {**entry.data}
        new_data.setdefault("enable_morning_delay", True)
        new_data.setdefault("enable_night_discharge", True)
        # überschuss_schwelle no longer used — safety_buffer_pct replaces it
        new_data.pop("ueberschuss_schwelle", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=5)

    if entry.version < 6:
        new_data = {**entry.data}
        new_data.setdefault("grid_power_sensor", "sensor.power_meter_wirkleistung")
        hass.config_entries.async_update_entry(entry, data=new_data, version=6)

    if entry.version < 7:
        new_data = {**entry.data}
        new_data.setdefault("battery_power_sensor", "sensor.batteries_lade_entladeleistung")
        hass.config_entries.async_update_entry(entry, data=new_data, version=7)

    if entry.version < 8:
        new_data = {**entry.data}
        # Switch default consumption sensor to own Hausverbrauch sensor
        if new_data.get("consumption_sensor") == "sensor.power_meter_verbrauch":
            new_data["consumption_sensor"] = "sensor.eeg_energy_optimizer_hausverbrauch"
        hass.config_entries.async_update_entry(entry, data=new_data, version=8)

    if entry.version < 9:
        new_data = {**entry.data}
        new_data.pop("consumption_sensor", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=9)

    if entry.version < 10:
        new_data = {**entry.data}
        # Preserve existing expert behavior: if expert_mode was on,
        # enable both new features to maintain current dashboard
        is_expert = new_data.get("expert_mode", False)
        new_data.setdefault("enable_simulation", is_expert)
        new_data.setdefault("enable_manual_control", is_expert)
        hass.config_entries.async_update_entry(entry, data=new_data, version=10)

    if entry.version < 11:
        # v11 only bumps the schema version to mark Fronius support — no
        # data backfill needed because fronius_modbus_host/port are written
        # by the wizard when (and only when) the user actually selects
        # Fronius. Existing Huawei/SolaX entries get the bump
        # without their data dict being touched.
        hass.config_entries.async_update_entry(entry, data=entry.data, version=11)

    if entry.version < 12:
        new_data = {**entry.data}
        new_data.setdefault("enable_peakshare", True)
        new_data.setdefault("peakshare_community", "BEG")
        # Don't change existing discharge_power_kw — only default for new installs is 5.0
        hass.config_entries.async_update_entry(entry, data=new_data, version=12)

    if entry.version < 13:
        # v13 vereint zwei Migrations-Intents (gemeinsam gedraftet):
        #   1. Pair-sensor support (Fronius) — schema-only, pair keys werden
        #      vom Wizard/Auto-Detect geschrieben, wenn der User tatsächlich
        #      ein SolarNet split-sensor Setup hat.
        #   2. Phase 8 Telemetrie (D-02): CONF_TELEMETRY_ENABLED=False als
        #      sicherer Default für alle existierenden Installationen.
        new_data = {**entry.data}
        new_data.setdefault(CONF_TELEMETRY_ENABLED, False)
        hass.config_entries.async_update_entry(entry, data=new_data, version=13)

    if entry.version < 14:
        # v14 — Abend-Entladestart auf 01:00 vereinheitlichen.
        # Hard-Migration: ALLE bestehenden Entries werden auf "01:00" gesetzt,
        # unabhängig vom bisherigen Wert. Begründung:
        #   - In beiden Modi (Fixed + PeakShare) ist discharge_start_time jetzt
        #     der frühestmögliche Entladestart (PeakShare nutzt ihn als Sliding-
        #     Window-Untergrenze). Späterer Start = präzisere Verbrauchsprognose
        #     für den Restbedarf der Nacht = höhere realisierte Einspeisung.
        #   - Der zuvor empfohlene Default 20:00 produzierte zu konservative
        #     min_soc_dyn-Werte und damit kürzere Fenster.
        # User kann den Wert jederzeit im Wizard wieder ändern.
        new_data = {**entry.data}
        new_data["discharge_start_time"] = "01:00"
        hass.config_entries.async_update_entry(entry, data=new_data, version=14)

    if entry.version < 15:
        # v15 — Phase 11: Dual-Window-Entladung
        # Additive Migration: setzt neue Slot-Konfigurations-Keys mit Defaults.
        # Default-Wechsel (D-04, intendiert) — Bestands-Anlagen erhalten
        # Dual-Window automatisch beim Update. Mitigation: Pro-Slot-Hysterese
        # und PV-Tomorrow-Garantie verhindern aggressive Erstaktivierung;
        # CHANGELOG dokumentiert die Verhaltensänderung prominent
        # ("Verhaltensänderung beim Update").
        # setdefault statt Hard-Set respektiert vorhandene User-Werte (T-11-01-01).
        new_data = {**entry.data}
        new_data.setdefault("enable_dual_discharge", True)
        new_data.setdefault("enable_slot_a", True)
        new_data.setdefault("enable_slot_b", True)
        new_data.setdefault("discharge_a_start_time", "20:00")
        new_data.setdefault("discharge_b_start_time", "03:00")
        new_data.setdefault("discharge_b_end_cap", "07:00")
        hass.config_entries.async_update_entry(entry, data=new_data, version=15)

    if entry.version < 16:
        # v16 — Phase 12: Dual-Window-Master-Toggle entfernt, Slot-A/B sind
        # die einzige Discharge-Logik. discharge_start_time + enable_dual_discharge
        # werden aus der Config entfernt (Optimizer-Code liest sie nicht mehr).
        new_data = {**entry.data}
        new_data.pop("discharge_start_time", None)
        new_data.pop("enable_dual_discharge", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=16)

    if entry.version < 17:
        # v17 — Slot-B-Reserve entfernt. discharge_a_reserve_pct wird aus der
        # Config gestrichen; Slot A entlädt immer bis min_soc_dyn, Slot B
        # nutzt den verbleibenden SOC oberhalb min_soc als Budget.
        new_data = {**entry.data}
        new_data.pop("discharge_a_reserve_pct", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=17)

    if entry.version < 18:
        # v18 — Phase 12: SolaX Charge-Block via battery_charge_max_current.
        # Neuer Entity-Override-Key für das Lade-Limit (analog zu den
        # existierenden solax_remotecontrol_*-Keys). Bestehende Anlagen
        # bekommen den Default-Entity-Pfad.
        new_data = {**entry.data}
        new_data.setdefault(
            "solax_battery_charge_max_current",
            "number.solax_inverter_battery_charge_max_current",
        )
        hass.config_entries.async_update_entry(entry, data=new_data, version=18)

    if entry.version < 19:
        # v19 — betraf nur einen inzwischen entfernten Treiber (Combined-SOC).
        # Bleibt als reiner Versionssprung stehen.
        hass.config_entries.async_update_entry(entry, data=entry.data, version=19)

    if entry.version < 20:
        # v20 — Feature "Einspeisebegrenzung optimieren" (Huawei/Fronius).
        # Additive, sichere Migration: Feature standardmäßig AUS, damit sich
        # bestehende Installationen nicht verändern. Der Nutzer aktiviert es
        # bewusst im Wizard/Settings. feedin_limit_kw dient nur als sinnvoller
        # Vorbelegungswert und ist ohne aktives Feature wirkungslos.
        # Literale statt Konstanten: die Feature-Konstanten sind mit der
        # Zustands-Heuristik entfallen, die Migration bleibt historisch exakt.
        new_data = {**entry.data}
        new_data.setdefault("enable_feedin_limit", False)
        new_data.setdefault("feedin_limit_kw", 4.0)
        hass.config_entries.async_update_entry(entry, data=new_data, version=20)

    if entry.version < 21:
        # v21 — Altschlüssel der abgeschafften Zustands-Heuristik entfernen.
        # Seit dem Fahrplan-Umbau ist der LP-Fahrplan der einzige Aktor; diese
        # Schlüssel wurden von keiner Codestelle mehr gelesen und lagen nur noch
        # als eingefrorene Migrationswerte in der Konfiguration. Sie zu
        # entfernen macht sichtbar, was die Anlage tatsächlich steuert.
        # Literale statt Konstanten: die zugehörigen Konstanten sind mit der
        # Heuristik entfallen, die Migration bleibt historisch exakt.
        # discharge_a_start_time bleibt bewusst erhalten — sensor.py nutzt ihn
        # als Tag/Nacht-Trenner der Verbrauchsprofil-Anzeige.
        new_data = {**entry.data}
        for obsolete_key in (
            "min_soc",
            "safety_buffer_pct",
            "morning_end_time",
            "enable_morning_delay",
            "enable_night_discharge",
            "enable_slot_a",
            "enable_slot_b",
            "discharge_b_start_time",
            "discharge_b_end_cap",
            "enable_feedin_limit",
            "feedin_limit_kw",
            "enable_simulation",
            "enable_manual_control",
        ):
            new_data.pop(obsolete_key, None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=21)

    if entry.version < 22:
        # v22 — Mittagsabschlag („Batterie früher voll laden").
        #
        # Verhaltensänderung beim Update, bewusst: das Feature ist mit 20 %
        # und 10:00–14:00 AN. Grund ist die Messung, die dazu geführt hat —
        # ohne den Abschlag wird die Batterie an sonnigen Tagen erst am
        # späten Nachmittag voll (gemessen 16:30 statt 13:45), weil frühes
        # Laden für das LP wertlos ist, solange der Tag rechnerisch reicht.
        # Der Erlösverlust ist mit rund 2 ct pro 48 h vernachlässigbar, an
        # trüben Tagen ändert sich nichts. Wer es nicht will, stellt den
        # Abschlag im Panel auf 0.
        #
        # Literale statt Konstanten: die Werte gehören zu diesem
        # Migrationsschritt und dürfen sich nicht mitverschieben, wenn
        # später eine andere Vorgabe sinnvoll wird.
        new_data = {**entry.data}
        new_data.setdefault("schedule_midday_discount_pct", 20.0)
        new_data.setdefault("schedule_midday_discount_start", "10:00")
        new_data.setdefault("schedule_midday_discount_end", "14:00")
        hass.config_entries.async_update_entry(entry, data=new_data, version=22)

    if entry.version < 23:
        # v23 — peakshare_kind entfernen.
        #
        # Der Schlüssel unterschied EEG von BEG und stand in der
        # Konfiguration echter Anlagen, wurde aber von keiner Codestelle
        # gelesen: weder Panel noch Fahrplan noch Preisfunktion fragen ihn
        # ab, auch nicht dynamisch zusammengebaut (geprüft). Die Art der
        # Gemeinschaft steckt faktisch in den Werten — eine BEG bekommt
        # keine Netzgebührenersparnis, also 0 als Gewichtung.
        #
        # v21 hat ihn übersehen, weil er nicht auf der damaligen Liste stand.
        new_data = {**entry.data}
        new_data.pop("peakshare_kind", None)
        new_data.pop("peakshare_kind_2", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=23)

    if entry.version < 24:
        # v24 — Mittagsabschlag entfernt, der Gemeinschaftsüberschuss tritt
        # an seine Stelle.
        #
        # Das Fenster 10:00–14:00 war geraten und für jede Anlage dasselbe.
        # Seit PeakShare V2 auch den Überschuss der Gemeinschaft liefert, gibt
        # es dieselbe Aussage gemessen: hat die Gemeinschaft Überschuss,
        # findet eingespeister Strom dort keinen Abnehmer und ist weniger wert
        # als in einer Bedarfsstunde. Das senkt den Preis am Mittag von selbst
        # — mit dem Zeitprofil der jeweiligen Gemeinschaft statt einer festen
        # Uhrzeit, und ohne einen Regler, den niemand kalibrieren kann.
        #
        # Die drei Schlüssel werden entfernt statt ignoriert: sie stehen in
        # der Konfiguration echter Anlagen, und ein liegengebliebener Wert,
        # den keine Codestelle mehr liest, ist eine Falle für die nächste
        # Suche. v22 bleibt historisch unverändert stehen und setzt sie
        # weiterhin — die Kette beschreibt, was damals galt, nicht was heute
        # gilt.
        new_data = {**entry.data}
        for obsolete_key in (
            "schedule_midday_discount_pct",
            "schedule_midday_discount_start",
            "schedule_midday_discount_end",
        ):
            new_data.pop(obsolete_key, None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=24)

    if entry.version < 25:
        # v25 — der verschiebbare Überschussabschlag ist wieder entfallen.
        #
        # Der Abschlag selbst bleibt: hat die Gemeinschaft Überschuss, senkt
        # die Optimierung den gerechneten Einspeisepreis, und zwar um die
        # Tarifdifferenz — dieselbe Zahl wie der Aufschlag bei Bedarf. Was
        # entfällt, ist der Regler daneben. Gibt es keine Gemeinschaft, gibt
        # es weiterhin keinen Abschlag; auch dafür braucht es keine
        # Einstellung.
        #
        # Beide Schlüssel werden entfernt statt ignoriert — begründet wie in
        # v24: ein Wert, den keine Codestelle mehr liest, ist eine Falle für
        # die nächste Suche.
        new_data = {**entry.data}
        for obsolete_key in (
            "peakshare_surplus_override",
            "peakshare_surplus_delta",
        ):
            new_data.pop(obsolete_key, None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=25)

    if entry.version < 26:
        # v26 — die Update-Takte sind festverdrahtet (1 min Messwerte,
        # 15 min Verbrauchsprofil).
        #
        # Das schnelle Intervall stand auf dem erlaubten Minimum, das
        # zugleich die Vorgabe war — ein Regler ohne sinnvolle Stellung.
        # Das langsame betraf ein Profil, das sich nur über Wochen ändert;
        # kein bekannter Grund, je davon abzuweichen. Die Schlüssel werden
        # entfernt statt ignoriert — begründet wie in v24: ein Wert, den
        # keine Codestelle mehr liest, ist eine Falle für die nächste Suche.
        new_data = {**entry.data}
        for obsolete_key in (
            "update_interval_fast_min",
            "update_interval_slow_min",
        ):
            new_data.pop(obsolete_key, None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=26)

    if entry.version < 27:
        # v27 — der Ein/Aus-Schalter des Maximum-Ladestands (früher
        # „Ladedeckel") ist entfallen: der Zustand steckt allein im Wert,
        # 100 heißt „bis voll laden" und ist die Vorgabe.
        #
        # War der Schalter aus, blieb ein früher eingestellter Wert bewusst
        # gespeichert, wirkte aber nicht. Ohne diese Korrektur begänne er
        # nach dem Update plötzlich zu wirken — deshalb wird er dann auf 100
        # gestellt. Der Schalter-Schlüssel selbst wird entfernt statt
        # ignoriert, begründet wie in v24.
        new_data = {**entry.data}
        enabled = new_data.pop("schedule_max_soc_enabled", False)
        if not enabled and "schedule_max_soc_pct" in new_data:
            new_data["schedule_max_soc_pct"] = 100
        hass.config_entries.async_update_entry(entry, data=new_data, version=27)

    if entry.version < 28:
        # v28 — der Bezugspreis wird in zwei Teilen eingegeben (Arbeitspreis
        # der Energie + Netzgebühr) und der SNAP ist ein Haken statt eines
        # zweiten Preises; der Nachtpreis samt Fenster ist entfallen. Die
        # Netzgebühr kommt normalerweise aus der Verordnung (Netzbereich,
        # netzentgelt.py); eine Bestandsanlage kennt ihren Netzbereich aber
        # nicht — sie landet auf „manual" mit der zurückgerechneten Gebühr,
        # und der Nutzer wählt den Bereich, wenn er möchte.
        #
        # Der Fahrplan soll sich durch das Update nicht ändern: Der alte
        # Gesamtpreis wird zum Arbeitspreis. War ein SNAP-Preis eingetragen,
        # steckt darin die Netzgebühr — die Ersparnis war 20 % davon, also
        # Netzgebühr = Differenz / 0,2 — und der Arbeitspreis ist der Rest.
        # Gesamt- und SNAP-Preis kommen so exakt wieder heraus. Die alten
        # Schlüssel werden entfernt, damit kein zweiter Bezugspreis in der
        # Konfiguration liegt, den niemand mehr pflegt.
        new_data = {**entry.data}

        def _preis(wert):
            try:
                zahl = float(wert) if wert not in (None, "") else None
            except (TypeError, ValueError):
                return None
            return zahl if zahl is not None and zahl > 0 else None

        alt_gesamt = _preis(new_data.pop("schedule_consumption_price", None))
        alt_snap = _preis(new_data.pop("schedule_consumption_price_snap", None))
        for obsolete_key in (
            "schedule_consumption_price_night",
            "schedule_consumption_night_start",
            "schedule_consumption_night_end",
        ):
            new_data.pop(obsolete_key, None)
        if "schedule_energy_price" not in new_data and alt_gesamt is not None:
            if alt_snap is not None and alt_snap < alt_gesamt:
                netz = min((alt_gesamt - alt_snap) / 0.20, alt_gesamt)
                new_data["schedule_network_fee"] = round(netz, 5)
                new_data["schedule_energy_price"] = round(alt_gesamt - netz, 5)
                new_data["schedule_snap_enabled"] = True
                new_data["schedule_netzbereich"] = "manual"
            else:
                new_data["schedule_energy_price"] = alt_gesamt
                new_data["schedule_network_fee"] = 0.0
                new_data["schedule_snap_enabled"] = False
                new_data["schedule_netzbereich"] = ""
        hass.config_entries.async_update_entry(entry, data=new_data, version=28)

    if entry.version < 29:
        # v29 — „heizstab_alt_temp_c" (Temperatur der anderen Heizquelle,
        # Trennung Ersatz-/Zusatzwärme) ist seit 2.1.1-dev6 wirkungslos und
        # wurde nur noch mitgeschleppt — in Grünbach stand er weiter mit 55
        # in der Konfiguration. Er geht, damit niemand später rätselt, was er
        # bewirkt. Sonst ändert sich nichts.
        new_data = {**entry.data}
        new_data.pop("heizstab_alt_temp_c", None)
        hass.config_entries.async_update_entry(entry, data=new_data, version=29)

    if entry.version < 30:
        # v30 — Solcast-Halbstunden kommen seit 2.1.69 nur noch aus den
        # eingetragenen Prognose-Sensoren (``schedule._solcast_entity_ids``).
        # Leere Felder werden einmal aus der Solcast-Integration gefüllt:
        # „Prognose heute" und Tag 3–7 erkannte das Panel nur bei deutschen
        # Namen, und der Wechsel auf die eigene Berechnung leerte alle — für
        # den Prognosevergleich und den geliehenen p10 stand dann nichts mehr
        # da. Nur bei Solcast oder eigener Berechnung (bei Forecast.Solar
        # stehen dort dessen Sensoren), nur Plattform ``solcast_solar``.
        new_data = {**entry.data}
        quelle = new_data.get(CONF_FORECAST_SOURCE)
        if quelle in ("solcast_solar", "eigen"):
            try:
                from homeassistant.helpers import entity_registry as er

                from .schedule import solcast_sensoren_aus_registry

                gefunden = solcast_sensoren_aus_registry(
                    list(er.async_get(hass).entities.values())
                )
            except Exception:  # noqa: BLE001 — die Migration darf nie scheitern
                _LOGGER.debug("Solcast-Sensoren nicht aus der Registry lesbar", exc_info=True)
                gefunden = {}
            for schluessel, entity_id in gefunden.items():
                if not str(new_data.get(schluessel) or "").strip():
                    new_data[schluessel] = entity_id
        hass.config_entries.async_update_entry(entry, data=new_data, version=30)

    if entry.version < 31:
        # v31 — Das Panel speicherte ein leeres Feld „Abschlag“ (Energie AG,
        # leer = Vorgabe 1,5 ct) bis 2.1.104 als 0, und ``energie_ag._abschlag``
        # liest 0 als „kein Abschlag“: Die Vergütung lag 1,5 ct zu hoch. Der
        # Abschlag ist VPI-indexiert und steigt, eine gewollte 0 gibt es im
        # Tarif nicht — die 0 fällt einmal weg, das Feld zeigt wieder die
        # Vorgabe. Seit 2.1.105 bleibt ein leeres Feld leer.
        new_data = {**entry.data}
        new_options = dict(getattr(entry, "options", None) or {})
        for ablage in (new_data, new_options):
            roh = ablage.get("energie_ag_abschlag")
            try:
                null = roh is not None and roh != "" and float(roh) == 0.0
            except (TypeError, ValueError):
                null = False
            if null:
                ablage.pop("energie_ag_abschlag", None)
        if new_options != dict(getattr(entry, "options", None) or {}):
            hass.config_entries.async_update_entry(
                entry, data=new_data, options=new_options, version=31,
            )
        else:
            hass.config_entries.async_update_entry(entry, data=new_data, version=31)

    if entry.version < 32:
        # v32 — Ebenso die Kapazität des Autos („Auto als Batterie“): In
        # 2.1.104 stand das Feld leer im Reiter, und das Speichern schrieb
        # ``auto_kapazitaet_kwh: 0``. Seit 2.1.105 prüft ``save_config`` den
        # Bereich 1–250 kWh, und die 0 hätte jedes Speichern blockiert. Eine
        # Kapazität 0 gibt es nicht — sie heißt „nicht eingetragen“.
        new_data = {**entry.data}
        new_options = dict(getattr(entry, "options", None) or {})
        for ablage in (new_data, new_options):
            roh = ablage.get("auto_kapazitaet_kwh")
            try:
                leer = roh is not None and (roh == "" or float(roh) <= 0.0)
            except (TypeError, ValueError):
                leer = False
            if leer:
                ablage.pop("auto_kapazitaet_kwh", None)
        if new_options != dict(getattr(entry, "options", None) or {}):
            hass.config_entries.async_update_entry(
                entry, data=new_data, options=new_options, version=32,
            )
        else:
            hass.config_entries.async_update_entry(entry, data=new_data, version=32)

    if entry.version < 33:
        # v33 — „Hausverbrauch decken ab“ mindestens 5 Punkte über dem
        # Mindestladezustand (mit „Entladen erlauben“). Seit 22.12.2026 prüft
        # ``save_config`` das; ein Altwert ohne Abstand (SolaX-Anlage
        # 18.–21.12.2026: beide 50 %, das Auto pendelte zwischen Netz und
        # Haus) hätte jedes Speichern gesperrt. Angehoben wie im Panel: min
        # höchstens 95, haus ≥ min + 5, Ladegrenze ≥ haus.
        from .ambibox.auto_batterie import HAUS_AB_ABSTAND_PCT

        new_data = {**entry.data}
        new_options = dict(getattr(entry, "options", None) or {})
        gesamt = {**new_data, **new_options}
        schluessel = ("auto_min_pct", "auto_haus_ab_pct", "auto_max_pct")
        try:
            werte = [float(gesamt[k]) for k in schluessel]
        except (KeyError, TypeError, ValueError):
            werte = None
        if gesamt.get("ambibox_entladen") is True and werte is not None:
            lo, haus, hi = werte
            lo = min(lo, 100.0 - HAUS_AB_ABSTAND_PCT)
            haus = max(haus, lo + HAUS_AB_ABSTAND_PCT)
            hi = max(hi, haus)
            if [lo, haus, hi] != werte:
                neu = dict(zip(schluessel, (lo, haus, hi)))
                new_data.update(neu)
                if any(k in new_options for k in schluessel):
                    new_options.update(neu)
        if new_options != dict(getattr(entry, "options", None) or {}):
            hass.config_entries.async_update_entry(
                entry, data=new_data, options=new_options, version=33,
            )
        else:
            hass.config_entries.async_update_entry(entry, data=new_data, version=33)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up EEG Energy Optimizer from a config entry.

    Bricht Home Assistant das Setup ab, bleibt der Eintrag ohne eigenes
    Zutun tot: HA versucht nur ``ConfigEntryNotReady`` erneut, einen Abbruch
    nicht. Genau das passiert, wenn der Start länger dauert als die
    Bootstrap-Frist („Global task timeout: Bootstrap stage 2 timeout“) —
    Anderlik 23.11.2026: huawei_solar zog den Start auf 485 s, unser Setup
    lief erst 16 s, als HA es abbrach. Die Messsensoren liefen weiter (HA
    richtet Plattformen hinter ``asyncio.shield`` fertig ein), Fahrplan,
    Steuerung und Telemetrie nicht — und ein Entladedeckel 0 der
    Spitzenkappung blieb zweieinhalb Tage im Huawei stehen, die Batterie
    voll und das Haus am Netz. Deshalb: nach einem Abbruch selbst neu laden.
    """
    try:
        return await _async_setup_entry(hass, entry)
    except asyncio.CancelledError:
        _neu_laden_nach_abbruch(hass, entry)
        raise


def _neu_laden_nach_abbruch(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Neuladen planen, sobald HA läuft — nicht beim Herunterfahren.

    Ein Bus-Listener bzw. Timer, keine Aufgabe: Er überlebt den Abbruch,
    der gerade durch dieses Setup läuft.
    """
    if getattr(hass, "is_stopping", False) is True:
        return
    _SETUP_ABGEBROCHEN[entry.entry_id] = _now_utc().isoformat()
    _LOGGER.warning(
        "EEG Energy Optimizer: Setup von Home Assistant abgebrochen (Start "
        "dauerte zu lange) — wird nach dem Start neu geladen"
    )

    # Beide als Coroutinen: HA führt eine schlichte Funktion ohne @callback
    # als Timer oder Listener im Executor-Thread aus, und von dort darf
    # nichts an hass.config_entries.
    async def _neu_laden(_now: Any = None) -> None:
        await _aufraeumen_nach_abbruch(hass, entry)
        hass.config_entries.async_schedule_reload(entry.entry_id)

    def _planen() -> None:
        if async_call_later is not None:
            async_call_later(hass, NEUSTART_NACH_ABBRUCH_S, _neu_laden)
        else:  # pragma: no cover — Fallback ohne HA-Helper
            hass.async_create_task(_neu_laden())

    async def _nach_start(_event: Any = None) -> None:
        _planen()

    # CoreState.running hat den Wert "RUNNING" — über den Wert verglichen,
    # damit der Pfad ohne HA-Import testbar bleibt.
    zustand = getattr(hass, "state", None)
    if str(getattr(zustand, "value", zustand)).upper() == "RUNNING":
        _planen()
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _nach_start)


async def _aufraeumen_nach_abbruch(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Was das abgebrochene Setup hinterließ, vor dem Neuladen abbauen.

    HA setzt den Eintrag auf „Setup-Fehler“ und ruft beim Neuladen deshalb
    NICHT ``async_unload_entry`` — die schon eingerichteten Plattformen
    blieben stehen, und das erneute Einrichten scheiterte an „already been
    setup“. Also hier: unsere Takte stilllegen, die Sensor-Takte abmelden
    (ihr ``async_on_unload`` kam erst nach dem Abbruch und läuft nie) und
    die Plattformen direkt über ihre Komponente entladen — der Weg über
    ``async_forward_entry_unload`` verlangt die Setup-Sperre.
    """
    import importlib

    data = hass.data.get(DOMAIN, {}).get(entry.entry_id) or {}
    try:
        await _stilllegen(data)
    except Exception:  # noqa: BLE001 — Aufräumen darf das Neuladen nicht kippen
        _LOGGER.debug("Abbruch: Stilllegen fehlgeschlagen", exc_info=True)
    for abmelden in (data.pop("sensor_takte", None) or []) + (
        data.pop("ambibox_takte", None) or []
    ):
        try:
            abmelden()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Abbruch: Sensor-Takt nicht abgemeldet", exc_info=True)
    # Die Ambibox des abgebrochenen Setups: Lese- und Nachschreibtakt sind
    # oben abgemeldet, hier Handtest/Automatik auf 0 W und die Verbindung zu
    # — sonst schriebe der alte Controller neben dem neuen weiter, oder ein
    # gesetzter Sollwert bliebe ohne Nachschreiben stehen, bis die Box in
    # ihren Watchdog („Fehler“) läuft.
    ambibox = data.get("ambibox")
    if ambibox is not None:
        try:
            await ambibox.async_shutdown()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Abbruch: Ambibox nicht stillgelegt", exc_info=True)
    for plattform in PLATFORMS:
        try:
            modul = importlib.import_module(f"homeassistant.components.{plattform}")
            await modul.async_unload_entry(hass, entry)
        except Exception:  # noqa: BLE001 — nie eingerichtet: nichts zu entladen
            _LOGGER.debug("Abbruch: Plattform %s nicht entladen", plattform, exc_info=True)


async def _async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Das eigentliche Setup (siehe ``async_setup_entry``)."""
    from homeassistant.components.frontend import (
        async_register_built_in_panel,
        async_remove_panel,
    )
    from homeassistant.components.http import StaticPathConfig

    hass.data.setdefault(DOMAIN, {})
    config = {**entry.data, **entry.options}
    setup_complete = config.get("setup_complete", False)

    # Cache-Invalidate: Module-State bleibt bei Config-Entry-Reload bestehen,
    # daher würde der nach HACS-Update geänderte manifest.json-Wert nicht
    # gelesen werden, bevor HA komplett neu startet. Beim Setup-Aufruf den
    # Cache zurücksetzen, damit _load_app_version frisch von Disk liest.
    global _APP_VERSION_CACHE
    _APP_VERSION_CACHE = None

    # Register WebSocket commands (always — panel needs them even before setup)
    async_register_websocket_commands(hass)

    # Register frontend panel (always — user needs panel to complete setup)
    # Skip if already registered (e.g. during config entry reload)
    frontend_path = str(Path(__file__).parent / "frontend")
    if not hass.data.get(f"{DOMAIN}_static_registered"):
        try:
            await hass.http.async_register_static_paths(
                [StaticPathConfig(PANEL_FRONTEND_URL, frontend_path, cache_headers=False)]
            )
            hass.data[f"{DOMAIN}_static_registered"] = True
        except Exception:
            hass.data[f"{DOMAIN}_static_registered"] = True  # Already registered

    # Read version from manifest for cache-busting query parameter.
    # Cached in module state to avoid blocking disk IO on every panel load
    # (HA 2026.x detects this as a blocking_call_inside_event_loop offense
    # and the warmer-than-expected manifest.json access measurably stalls
    # the loop on slow storage).
    panel_version = await _load_app_version(hass) or "0"

    # Always re-register panel to update cache-busting version in js_url
    if PANEL_URL_PATH in hass.data.get("frontend_panels", {}):
        async_remove_panel(hass, PANEL_URL_PATH)
    async_register_built_in_panel(
        hass,
        component_name="custom",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        frontend_url_path=PANEL_URL_PATH,
        config={
            "_panel_custom": {
                "name": "eeg-optimizer-panel",
                "embed_iframe": False,
                "trust_external": False,
                "js_url": f"{PANEL_FRONTEND_URL}/eeg-optimizer-panel.js?v={panel_version}",
            }
        },
        require_admin=False,
    )

    hass.data[DOMAIN][entry.entry_id] = {
        "config": config,
        "inverter": None,
        "platforms_loaded": False,
    }

    # Preis-Anbieter VOR dem Wizard-Abbruch: Sie hängen an keiner Anlage und
    # an keinem Sensor, holen nur eine Website — der Einrichtungsassistent
    # braucht sie aber schon, weil er die Standardvergütung dort auswählen
    # lässt. Standen sie erst im vollständigen Setup, meldete das Panel im
    # Wizard „Anbieter nicht geladen", und „Jetzt holen" konnte daran nichts
    # ändern (der WebSocket-Befehl findet den Anbieter dann schlicht nicht).
    # Das traf jede Neuinstallation, weil OeMAG die Vorgabe ist.
    from .oemag import OemagProvider
    oemag_provider = OemagProvider(hass, entry.entry_id)
    await oemag_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["oemag"] = oemag_provider
    # Nicht im Setup abrufen: eine langsame Website würde den Start des
    # Integrationsaufbaus verzögern. Der erste Lauf kommt als Task.
    hass.async_create_task(oemag_provider.async_fetch())

    # Hochrechnung des laufenden Monats (oemag_schaetzung.py). Wie beim
    # Spotpreis immer angelegt (fürs Panel), aber nur dann von selbst geholt,
    # wenn sie der gewählte Basistarif ist — drei fremde Abrufe alle drei
    # Stunden sollen nur die zahlen, die sie nutzen.
    from .oemag_schaetzung import OemagSchaetzer
    oemag_schaetzer = OemagSchaetzer(hass, entry.entry_id, oemag_provider)
    await oemag_schaetzer.async_load()
    hass.data[DOMAIN][entry.entry_id]["oemag_schaetzung"] = oemag_schaetzer
    if str(config.get("schedule_feedin_source") or "manual").lower() == "oemag_estimate":
        hass.async_create_task(oemag_schaetzer.async_fetch())

    # Spotpreis (EPEX Day-Ahead über aWATTar), falls als Basistarif gewählt.
    # Immer geladen (fürs Panel), aber nur automatisch abgerufen, wenn die
    # Quelle wirklich „spot" ist — kein Dauerverkehr für Nutzer, die die
    # Börse nie gewählt haben. Der „Jetzt holen"-Knopf holt per WS trotzdem.
    from .spot import SpotProvider
    spot_provider = SpotProvider(
        hass, entry.entry_id, market=str(config.get("spot_market_area") or "at")
    )
    await spot_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["spot"] = spot_provider
    if str(config.get("schedule_feedin_source") or "manual").lower() == "spot":
        hass.async_create_task(spot_provider.async_fetch())

    # Fester Monatstarif aWATTar SUNNY (awattar_sunny.py). Dieselbe Regel:
    # immer angelegt (fürs Panel und den Assistenten), von selbst geholt nur
    # als gewählter Basistarif. Die Vertragsvariante ist keine Eigenschaft
    # des Anbieters — sie kommt bei jeder Abfrage aus der Konfiguration.
    from .awattar_sunny import AwattarSunnyProvider
    awattar_sunny_provider = AwattarSunnyProvider(hass, entry.entry_id)
    await awattar_sunny_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["awattar_sunny"] = awattar_sunny_provider
    if str(config.get("schedule_feedin_source") or "manual").lower() == "awattar_sunny":
        hass.async_create_task(awattar_sunny_provider.async_fetch())

    # Tarife der Energiegemeinschaften vom Telemetrie-Server
    # (gemeinschaftstarif.py): ohne Kennung, ganze Liste, unabhängig von der
    # Telemetrie-Zustimmung. Nur mit aktiver Gemeinschaft und eingeschaltetem
    # Schalter holen; der gespeicherte Stand wird immer geladen.
    from .gemeinschaftstarif import GemeinschaftstarifProvider, abruf_gewuenscht
    gemeinschaftstarif_provider = GemeinschaftstarifProvider(hass, entry.entry_id)
    await gemeinschaftstarif_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["gemeinschaftstarif"] = gemeinschaftstarif_provider
    if abruf_gewuenscht(config):
        hass.async_create_task(gemeinschaftstarif_provider.async_fetch())

    # Energie AG „Team Sonne Float" (energie_ag.py): der Referenzmarktwert
    # der E-Control, aus dem die Energie AG ihren Monatspreis rechnet.
    # Bekommt den Schätzer mit — dessen Rohwert IST derselbe
    # Referenzmarktwert, nur für den laufenden Monat hochgerechnet, und die
    # Hochrechnung braucht deshalb keinen eigenen Abruf. Wie die anderen
    # Anbieter immer angelegt, von selbst geholt nur als gewählte Quelle.
    from .energie_ag import EnergieAgProvider
    energie_ag_provider = EnergieAgProvider(hass, entry.entry_id, oemag_schaetzer)
    await energie_ag_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["energie_ag"] = energie_ag_provider
    _quelle_basis = str(config.get("schedule_feedin_source") or "manual").lower()
    if _quelle_basis in ("energie_ag", "energie_ag_estimate"):
        hass.async_create_task(energie_ag_provider.async_fetch())
        # Die Hochrechnung teilt sich den OeMAG-Schätzer; ohne diesen Anstoß
        # bliebe sie leer, weil er nur für „oemag_estimate" von selbst läuft.
        if _quelle_basis == "energie_ag_estimate":
            hass.async_create_task(oemag_schaetzer.async_fetch())

    # Netznutzungsentgelt je Netzbereich aus der Verordnung (netzentgelt.py,
    # RIS). Wie die Tarif-Anbieter vor dem Ausstieg angelegt, damit der
    # Assistent die Sätze zum gewählten Netzbereich zeigen kann; der erste
    # Abruf läuft als Task, bis dahin gilt der eingebaute Schnappschuss.
    from .netzentgelt import NetzentgeltProvider
    netzentgelt_provider = NetzentgeltProvider(hass, entry.entry_id)
    await netzentgelt_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["netzentgelt"] = netzentgelt_provider
    hass.async_create_task(netzentgelt_provider.async_fetch())

    # Eigene PV-Prognose (pvprognose/): Open-Meteo-Wetter, Anlage aus der
    # Konfiguration. Immer angelegt, damit Panel-Befehle sie finden; geholt
    # wird nur, wenn sie die gewählte Prognosequelle ist — sonst ginge jede
    # halbe Stunde ein Abruf für nichts hinaus. Vor dem Wizard-Abbruch, aber
    # der Abruf kommt erst mit vollständiger Einrichtung, denn ohne Flächen
    # gibt es nichts zu rechnen.
    from .pvprognose import PvPrognoseProvider
    pvprognose_provider = PvPrognoseProvider(hass, entry.entry_id, config)
    await pvprognose_provider.async_load()
    hass.data[DOMAIN][entry.entry_id]["pvprognose"] = pvprognose_provider
    from .prognosevergleich import vergleich_aktiv
    if setup_complete and (
        str(config.get(CONF_FORECAST_SOURCE) or "").lower() == FORECAST_SOURCE_EIGEN
        or vergleich_aktiv(config)
    ):
        hass.async_create_task(pvprognose_provider.async_fetch())

    # If setup not complete, register panel only — skip platforms and optimizer
    if not setup_complete:
        entry.async_on_unload(entry.add_update_listener(_async_update_listener))
        return True

    # Full setup: inverter, platforms, Fahrplan-Executor
    try:
        inverter = create_inverter(config.get("inverter_type", ""), hass, config)
    except ValueError as err:
        _LOGGER.error("Failed to create inverter: %s", err)
        from homeassistant.components.persistent_notification import async_create
        async_create(
            hass,
            f"EEG Energy Optimizer: Wechselrichter konnte nicht erstellt werden — {err}",
            title="EEG Energy Optimizer Fehler",
            notification_id="eeg_inverter_error",
        )
        return False
    hass.data[DOMAIN][entry.entry_id]["inverter"] = inverter

    # Heizstab (heizstab/): zweite Senke neben der Batterie, direkt per
    # Modbus TCP. None, wenn keiner konfiguriert ist — dann bleibt alles
    # Weitere unverändert.
    heizstab = create_heizstab(hass, config)
    hass.data[DOMAIN][entry.entry_id]["heizstab"] = heizstab
    # Ambibox (ambibox/): bidirektionale Wallbox, vorerst nur gelesen —
    # sie zeigt, welches Fahrzeug angesteckt ist. None, wenn keine
    # konfiguriert ist; dann bleibt alles Weitere unverändert.
    ambibox = create_ambibox(hass, config)
    hass.data[DOMAIN][entry.entry_id]["ambibox"] = ambibox

    # Migration: earlier builds of the synthetic Fronius pair sensors used
    # suggested_object_id without pinning entity_id. HA prefixed the device
    # slug anyway, producing IDs like
    #   sensor.eeg_energy_optimizer_eeg_energy_optimizer_battery_power
    # which do not match the canonical IDs the rest of the integration
    # writes into config (CONF_BATTERY_POWER_SENSOR / CONF_GRID_POWER_SENSOR
    # → COMBINED_*_SENSOR_ID). Result: Hausverbrauch / Netzleistung /
    # Batterieleistung read from a non-existent entity → "unknown".
    # Rename the legacy registry entries back to canonical before the
    # platforms are forwarded so the new sensor classes attach cleanly.
    try:
        from homeassistant.helpers import entity_registry as er
        ent_reg = er.async_get(hass)
        for unique_id, canonical in (
            (f"{DOMAIN}_{entry.entry_id}_battery_power_combined", COMBINED_BATTERY_POWER_SENSOR_ID),
            (f"{DOMAIN}_{entry.entry_id}_grid_power_combined", COMBINED_GRID_POWER_SENSOR_ID),
        ):
            existing = ent_reg.async_get_entity_id("sensor", DOMAIN, unique_id)
            if existing and existing != canonical:
                # Free the canonical slot if a stale entity squats on it
                blocker = ent_reg.async_get(canonical)
                if blocker and blocker.unique_id != unique_id:
                    ent_reg.async_update_entity(
                        canonical, new_entity_id=f"{canonical}_legacy"
                    )
                ent_reg.async_update_entity(existing, new_entity_id=canonical)
                _LOGGER.info(
                    "Renamed combined sensor %s -> %s", existing, canonical
                )
    except Exception:
        _LOGGER.exception("Combined-sensor entity_id migration failed (non-fatal)")

    # Netzbezug je Viertelstunde und Bezugsspitze des Monats — die
    # Bemessungsgrundlage des Leistungspreises ab 2027. Misst nur, steuert
    # nichts; Einzelheiten in leistungsspitze.py. Vor den Plattformen, damit
    # die beiden Sensoren sich beim Anlegen als Beobachter eintragen können.
    from .leistungsspitze import Leistungsspitze

    leistungsspitze = Leistungsspitze(hass, entry.entry_id, config)
    await leistungsspitze.async_load()
    leistungsspitze.async_start(entry)
    hass.data[DOMAIN][entry.entry_id]["leistungsspitze"] = leistungsspitze

    # Spitzenreserve: Nettolast-Verlauf (Haus − PV) je Viertelstunde, aus dem
    # der Fahrplan die Reserve der Spitzenkappung rechnet (spitzenreserve.py).
    # Läuft immer mit — so steht die Statistik schon bereit, wenn jemand die
    # Funktion einschaltet.
    from .spitzenreserve import Spitzenreserve

    spitzenreserve = Spitzenreserve(hass, entry.entry_id)
    await spitzenreserve.async_load()
    spitzenreserve.async_start(entry)
    hass.data[DOMAIN][entry.entry_id]["spitzenreserve"] = spitzenreserve

    # Spitzenkappung, zweite Stufe: schaltet konfigurierte Verbraucher ab,
    # wenn die Batterie die Spitze nicht mehr deckt — Einzelheiten in
    # spitzenkappung.py. Die erste Stufe (Batterie) sitzt im Executor. Läuft
    # immer mit und tut nichts, solange sie in der Konfiguration aus ist; so
    # braucht das Einschalten keinen Reload.
    from .spitzenkappung import Spitzenkappung

    def _spitzenkappung_darf() -> bool:
        """Nur im Modus Ein und ohne Pause — wie jeder andere Eingriff."""
        eintrag = hass.data[DOMAIN].get(entry.entry_id) or {}
        select = eintrag.get("select")
        if select is None or select._attr_current_option != MODE_EIN:
            return False
        override = eintrag.get("override")
        if override is not None:
            jetzt = dt_util.now() if dt_util is not None else _now_utc()
            try:
                if override.pause_bis(jetzt) is not None:
                    return False
            except Exception:  # noqa: BLE001 — im Zweifel nicht eingreifen
                return False
        return True

    def _spitzenkappung_protokoll(zustand: str, grund: str) -> None:
        eintragen = (hass.data[DOMAIN].get(entry.entry_id) or {}).get("activity_eintrag")
        if eintragen is not None:
            eintragen(zustand, grund)

    def _spitzenkappung_batterie_luft() -> float:
        """Was die Batterie zusätzlich decken könnte — der Executor weiß es."""
        executor = (hass.data[DOMAIN].get(entry.entry_id) or {}).get("executor")
        if executor is None:
            return 0.0
        return executor.batterie_luft_kw()

    spitzenkappung = Spitzenkappung(
        hass,
        entry.entry_id,
        lambda: (hass.data[DOMAIN].get(entry.entry_id) or {}).get("config") or config,
        leistungsspitze,
        _spitzenkappung_darf,
        _spitzenkappung_protokoll,
        _spitzenkappung_batterie_luft,
    )
    await spitzenkappung.async_load()
    spitzenkappung.async_start(entry)
    hass.data[DOMAIN][entry.entry_id]["spitzenkappung"] = spitzenkappung

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    hass.data[DOMAIN][entry.entry_id]["platforms_loaded"] = True

    # After platforms are set up, coordinator/provider/select are available
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator = data.get("coordinator")
    provider = data.get("provider")

    # PeakShare: Bedarfsprognose der Gemeinschaften. Seit der EEG-Preisfunktion
    # keine reine Anzeige mehr — der Fahrplan rechnet damit.
    # Mit energy agent als Bedarfsquelle liegt dessen Provider auf demselben
    # Platz — er hat dieselbe Schnittstelle (energy_agent.py).
    # OpenADR (openadr.py) ebenso: OLS und Preise vom VTN der Gemeinschaft.
    from .eeg_price import (
        DEMAND_SOURCE_ENERGY_AGENT,
        DEMAND_SOURCE_OPENADR,
        bedarfsquelle,
    )
    if bedarfsquelle(config) == DEMAND_SOURCE_ENERGY_AGENT:
        from .energy_agent import CONF_ENERGY_AGENT_KEY, EnergyAgentProvider
        peakshare_provider = EnergyAgentProvider(
            hass, entry.entry_id, config.get(CONF_ENERGY_AGENT_KEY)
        )
    elif bedarfsquelle(config) == DEMAND_SOURCE_OPENADR:
        from .openadr import OpenAdrProvider, quellen_aus_config
        peakshare_provider = OpenAdrProvider(
            hass, entry.entry_id, quellen_aus_config(config)
        )
    else:
        from .peakshare import PeakShareProvider
        peakshare_provider = PeakShareProvider(hass, entry.entry_id)
    await peakshare_provider.async_load()
    data["peakshare"] = peakshare_provider
    # Nur abrufen, wenn die Gemeinschaft aktiv ist und ihren Bedarf aus der
    # PeakShare-Prognose bezieht. Mit fester Abnahmequote (Gemeinschaften
    # ohne PeakShare) gibt es dort nichts zu holen — der Anbieter bleibt fürs
    # Panel geladen, geht aber nicht ins Netz.
    if _peakshare_gewuenscht(config):
        # Begrenzt wie das erste Verbrauchsprofil (sensor.py): Ein langsamer
        # Abruf darf das Setup nicht in die Bootstrap-Frist schieben. Er
        # läuft im Hintergrund fertig; der Cache aus async_load gilt bis dahin.
        abruf = asyncio.ensure_future(peakshare_provider.async_fetch())
        abruf.add_done_callback(
            lambda t: t.cancelled() or t.exception() is None or _LOGGER.warning(
                "Bedarfsprognose: erster Abruf fehlgeschlagen: %s", t.exception()
            )
        )
        try:
            await asyncio.wait_for(asyncio.shield(abruf), ERSTABRUF_WARTEN_S)
        except (asyncio.TimeoutError, TimeoutError):
            _LOGGER.info("Bedarfsprognose: Abruf dauert — läuft im Hintergrund weiter")
        except Exception:  # noqa: BLE001 — gemeldet im done-Callback
            pass

    if coordinator and provider:
        # ----------------------------------------------------------
        # Phase 8: Telemetry Reporter Lifecycle (D-04 .. D-06)
        # Profile und Failures laufen weiter; State-Changes, Snapshots und
        # Outcomes sind mit der Zustands-Heuristik entfallen (ihre Semantik
        # war zustandsgebunden — siehe UMBAU-FAHRPLAN.md, Risiko 5).
        # ----------------------------------------------------------
        telemetry_buffer = TelemetryBuffer(hass)
        await telemetry_buffer.load()
        def _telemetry_an() -> bool:
            """Einwilligung JETZT — aus der aktuellen Config, nicht der beim Start.

            „Deaktivieren" ist ein Hot-Reload: ``data["config"]`` wird
            ersetzt, das lokale ``config`` dieser Closures nicht. Ein
            ``config.get(...)`` hier sähe bis zum Neustart den alten Wert.
            """
            aktuell = data.get("config")
            if not isinstance(aktuell, dict):
                aktuell = config
            return bool(aktuell.get(CONF_TELEMETRY_ENABLED, False))

        reporter = TelemetryReporter(hass, telemetry_buffer, enabled=_telemetry_an)
        data["telemetry_buffer"] = telemetry_buffer
        data["telemetry_reporter"] = reporter
        # (category, message_hash) -> last-emit datetime (UTC)
        data["telemetry_failure_dedup"] = {}
        # Wie oft dieselbe Kennung im laufenden Dedup-Fenster unterdrückt
        # wurde. Ohne diese Zahl ist die Telemetrie irreführend: Bei einem
        # Dauerfehler kommt pro Stunde genau eine Meldung an, egal ob er
        # einmal oder alle 30 s auftrat. In Grünbach standen so fünf
        # Meldungen für 1258 Fehlversuche (21.09.2026).
        data["telemetry_failure_suppressed"] = {}
        data["telemetry_forecast_none_streak"] = 0
        # sensor_role -> datetime|None (None = aktuell verfügbar)
        data["telemetry_sensor_unavail_since"] = {}
        # Momentaufnahmen: gesammelt im Guard-Takt, gesendet im Flush-Timer.
        data["telemetry_snapshot_queue"] = []
        # Die Warteschlange überlebt den Neustart (Store) — sie wird nur
        # stündlich gesendet, sonst kostete jedes Update bis zu zwei
        # Momentaufnahmen.
        try:
            from homeassistant.helpers.storage import Store

            snapshot_store = Store(
                hass, 1,
                f"{DOMAIN}_{entry.entry_id}_{STORAGE_TELEMETRY_SNAPSHOTS_SUFFIX}",
            )
            gespeichert = await snapshot_store.async_load() or {}
            data["telemetry_snapshot_store"] = snapshot_store
            data["telemetry_snapshot_queue"] = [
                z for z in (gespeichert.get("queue") or []) if isinstance(z, dict)
            ][-100:]
        except Exception:  # pragma: no cover — ohne Store wie bisher im Speicher
            _LOGGER.debug("Telemetry: Snapshot-Store nicht verfügbar", exc_info=True)
        # Beginn der Schonfrist für Startfehler (``_in_start_schonfrist``).
        data["telemetry_start_ts"] = _now_utc()
        # Halbstunden-Raster (Stunde × 2 + Minute // 30) der letzten Ablage.
        # Über das Raster statt über einen eigenen Timer, damit die Zeitpunkte
        # zwischen Anlagen vergleichbar bleiben und ein Neustart den Takt nicht
        # verschiebt.
        data["telemetry_snapshot_slot"] = None

        # ----------------------------------------------------------
        # Telemetrie-Failure-Helper (closures über data + reporter)
        # ----------------------------------------------------------
        def _emit_failure_dedup(
            *, category, severity, message_hash, context,
            dedup_window_s=FAILURE_DEDUP_WINDOW_S,
        ):
            """Störung melden, höchstens einmal je Fenster und Kennung.

            Dauerzustände übergeben ``FAILURE_PERSISTENT_DEDUP_WINDOW_S`` (6 h):
            sie heilen nicht von selbst, und stündlich dieselbe Meldung wäre nur
            Lärm. Transiente Fehler behalten das Stundenfenster.
            """
            # Ohne Einwilligung nicht einmal zählen: der Executor-Callback und
            # die Watchdogs rufen hierher, auch wenn der Nutzer abgeschaltet hat.
            if not _telemetry_an():
                return
            now_ts = _now_utc()
            if _in_start_schonfrist(category, data.get("telemetry_start_ts"), now_ts):
                return
            key = (category, message_hash)
            senden, verschluckt = _dedup_pruefen(
                data["telemetry_failure_dedup"],
                data["telemetry_failure_suppressed"],
                key, now_ts, dedup_window_s,
            )
            if not senden:
                return
            # Die seit der letzten Meldung verschluckten Vorkommen mitgeben —
            # erst sie machen aus „ist passiert" ein „passiert dauernd".
            if verschluckt:
                context = {**context, "unterdrueckt": verschluckt}
            payload = {
                "ts": now_ts.isoformat(),
                "category": category,
                "severity": severity,
                "message_hash": message_hash,
                "context": context,
            }
            try:
                hass.async_create_task(reporter.send_failure(payload))
            except Exception:  # pragma: no cover — defensive
                _LOGGER.exception("Telemetry: failed to schedule send_failure")

        def _executor_failure_callback(action, grund=None):
            """W-4 — Schreibfehler des Fahrplan-Executors → /v1/failure (D-16).

            Die Treiber fangen ihre Exceptions selbst und liefern False —
            deshalb kommt hier die fehlgeschlagene Aktion an (charge_limit /
            discharge / release), kein Exception-Objekt. ``grund`` ist der
            Klartext, den der Treiber in ``last_write_error`` hinterlegt hat;
            er geht in den ``message_hash`` ein, damit sich zwei Ursachen
            derselben Aktion nicht gegenseitig wegdedupliziert. Genau das
            fehlte, als in Grünbach tagelang „executor_discharge" gemeldet
            wurde und erst das Anlagenlog verriet, dass der Wechselrichter
            einen Registerwert ablehnte (21.09.2026).
            """
            _emit_failure_dedup(
                category="inverter_write",
                severity="error",
                message_hash=(
                    f"executor_{action}" if not grund else f"executor_{action}: {grund}"
                ),
                context={
                    "inverter_type": config.get(CONF_INVERTER_TYPE),
                    "action": action,
                    "grund": grund,
                },
            )

        def _check_sensor_unavailability():
            """D-16 — 10-min Watchdog auf 5 essenzielle Sensoren."""
            roles = {
                "battery_soc": config.get(CONF_BATTERY_SOC_SENSOR, ""),
                "pv_power": config.get(CONF_PV_POWER_SENSOR, ""),
                "grid_power": config.get(CONF_GRID_POWER_SENSOR, ""),
                "battery_power": config.get(CONF_BATTERY_POWER_SENSOR, ""),
                "hausverbrauch": CONSUMPTION_SENSOR,
            }
            now_ts = _now_utc()
            for role, eid in roles.items():
                if not eid:
                    data["telemetry_sensor_unavail_since"][role] = None
                    continue
                state = hass.states.get(eid)
                unavailable = (
                    state is None
                    or getattr(state, "state", None) in ("unknown", "unavailable", "")
                )
                since = data["telemetry_sensor_unavail_since"].get(role)
                if unavailable:
                    if since is None:
                        data["telemetry_sensor_unavail_since"][role] = now_ts
                    elif (now_ts - since).total_seconds() >= SENSOR_UNAVAIL_THRESHOLD_S:
                        # Keine entity_id: sie ist frei benannt und damit
                        # identifizierend (const.py schließt sie aus). Ob
                        # die Entität fehlt oder nur keinen Wert hat, reicht
                        # für die Diagnose.
                        _emit_failure_dedup(
                            category="sensor_unavailable",
                            severity="warning",
                            message_hash=role,
                            context={
                                "sensor_role": role,
                                "zustand": (
                                    "fehlt" if state is None
                                    else (getattr(state, "state", None) or "leer")
                                ),
                            },
                            dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
                        )
                else:
                    data["telemetry_sensor_unavail_since"][role] = None
                    # Zustands-Semantik: nach einer Erholung meldet sich ein
                    # erneuter Ausfall sofort, nicht erst nach Fensterablauf.
                    data["telemetry_failure_dedup"].pop(
                        ("sensor_unavailable", role), None
                    )

        def _check_forecast_streak(forecast):
            """D-16 — 3 None-Forecasts in Folge → Failure (1 h Dedup)."""
            try:
                remaining = forecast.remaining_today_kwh
                tomorrow = forecast.tomorrow_kwh
            except AttributeError:
                return
            if remaining is None and tomorrow is None:
                data["telemetry_forecast_none_streak"] += 1
                if data["telemetry_forecast_none_streak"] >= FORECAST_NONE_STREAK_THRESHOLD:
                    _emit_failure_dedup(
                        category="forecast_provider",
                        severity="warning",
                        message_hash="all_none",
                        context={
                            "forecast_source": config.get(CONF_FORECAST_SOURCE),
                        },
                        dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
                    )
            else:
                data["telemetry_forecast_none_streak"] = 0
                data["telemetry_failure_dedup"].pop(
                    ("forecast_provider", "all_none"), None
                )

        def _collect_snapshot(schedule_state, status, mode, soc_pct):
            """Alle 30 Minuten eine Momentaufnahme in die Warteschlange legen.

            Kein eigener Timer: der Guard-Takt kommt ohnehin alle 30 Sekunden
            vorbei, und das Halbstunden-Raster hält die Zeitpunkte über alle
            Anlagen vergleichbar — auch über einen Neustart hinweg. Das
            Raster beginnt bewusst einige Minuten nach der vollen und halben
            Stunde, siehe ``_snapshot_slot_faellig``.
            """
            now_ts = _now_utc()
            slot = _snapshot_slot_faellig(now_ts, data.get("telemetry_snapshot_slot"))
            if slot is None:
                return
            data["telemetry_snapshot_slot"] = slot
            mode_str = "ein" if mode == MODE_EIN else "test"
            payload = _build_snapshot_payload(
                hass, config, schedule_state, status, mode_str, soc_pct, now_ts,
            )
            queue = data["telemetry_snapshot_queue"]
            queue.append(payload)
            # Obergrenze: bei dauerhaft unerreichbarem Backend darf die
            # Warteschlange nicht wachsen. 100 Einträge sind gut zwei Tage.
            if len(queue) > 100:
                del queue[: len(queue) - 100]
            _snapshot_queue_sichern(hass, data)

        # ----------------------------------------------------------
        # Fahrplan-Executor — der einzige Aktor. Rechnet nicht selbst,
        # sondern hält den zuletzt gerechneten Fahrplan (ScheduleRunner)
        # alle 30 Sekunden gegen die Messwerte und steuert nach.
        # ----------------------------------------------------------
        executor = ScheduleExecutor(
            hass, entry.entry_id, config, inverter,
            failure_callback=_executor_failure_callback,
            heizstab=heizstab,
        )
        data["executor"] = executor

        # ----------------------------------------------------------
        # Einspeise-Statistik: zählt, was während einer gesteuerten
        # Entladung ins Netz geht. Speicherformat und Sensor-Kennung sind
        # dieselben wie vor dem Umbau, die Quelle ist der Executor statt
        # eines Zustands — Einzelheiten in statistics.py.
        # ----------------------------------------------------------
        from .statistics import FeedinStatistics

        feedin_stats = FeedinStatistics(hass, entry.entry_id, config)
        await feedin_stats.async_load()
        data["feedin_stats"] = feedin_stats

        # ----------------------------------------------------------
        # Energiebilanz: was die PV in Geld bringt, und welcher Anteil daran
        # auf die Optimierung zurückgeht. Zeichnet 96 Viertelstunden je Tag
        # auf und friert dabei die Preise ein — Einzelheiten in bilanz.py.
        # ----------------------------------------------------------
        from .bilanz import EnergieBilanz

        bilanz = EnergieBilanz(hass, entry.entry_id, config)
        await bilanz.async_load()
        data["bilanz"] = bilanz

        # Prognosevergleich (prognosevergleich.py): zwei Prognosen und die
        # Messung je Tag. Immer angelegt, damit die Aufzeichnung beim
        # Einschalten des Schalters ohne Neustart weitergeht; geschrieben
        # wird mit pv_prognose_vergleich oder steuernder eigener Prognose
        # (im Fremddaten-Takt). Seine Tage sind die Lerndaten der
        # Kalibrierung — die greift damit schon vor dem ersten Takt.
        from .prognosevergleich import Prognosevergleich

        prognosevergleich = Prognosevergleich(hass, entry.entry_id)
        await prognosevergleich.async_load()
        data["prognosevergleich"] = prognosevergleich
        # Die Kalibrierung ist eine Verfeinerung — das Setup darf an ihr nie
        # scheitern (ein kaputter Lerntag im Store hielte sonst die ganze
        # Steuerung an). Der Takt versucht es ohnehin erneut.
        try:
            pvprognose_provider.kalibrieren(prognosevergleich.lerntage())
        except Exception:  # noqa: BLE001
            _LOGGER.debug("PV-Prognose: Kalibrierung beim Start übersprungen", exc_info=True)

        # Befristeter Eingriff (Pause). Persistent, damit ein
        # Neustart mitten in der Pause die Steuerung nicht wieder anwirft.
        from .override import SteuerOverride

        override = SteuerOverride(hass, entry.entry_id)
        await override.async_load()
        data["override"] = override

        # Diagnose der Ansteuerung (Einstellungen → System): probiert jeden
        # Schreibweg einmal aus und misst die Wirkung. Ergebnis je Bereich
        # persistent, das Protokoll des letzten Laufs geht an die Telemetrie.
        from .diagnose import AnsteuerungsDiagnose, befunde, fuer_telemetrie

        async def _diagnose_melden(protokoll: dict) -> None:
            if not (
                _telemetry_an()
                and reporter.is_configured
                and telemetry_buffer.identity_known()
            ):
                return
            for befund in befunde(protokoll):
                _emit_failure_dedup(
                    category="diagnose",
                    severity="error",
                    message_hash=f"diagnose_{befund['bereich']}: {befund['art']}",
                    # Jeder Lauf zählt: Nach einer Korrektur wird gleich
                    # wieder getestet, und genau dieser Lauf soll ankommen.
                    dedup_window_s=0,
                    context={
                        "inverter_type": config.get(CONF_INVERTER_TYPE),
                        **befund,
                    },
                )
            try:
                await reporter.send_diagnose(fuer_telemetrie(protokoll))
            except Exception:  # noqa: BLE001 — Telemetrie darf nichts kippen
                _LOGGER.debug("Telemetry: Diagnose nicht gesendet", exc_info=True)

        diagnose = AnsteuerungsDiagnose(
            hass, entry.entry_id, data, bei_ende=_diagnose_melden
        )
        await diagnose.async_load()
        data["diagnose"] = diagnose
        data["diagnose_laeuft"] = False

        # Telemetrie-Hooks im Closure-Scope für späteren Zugriff (Tests)
        data["_check_sensor_unavailability"] = _check_sensor_unavailability
        data["_check_forecast_streak"] = _check_forecast_streak
        data["_collect_snapshot"] = _collect_snapshot
        data["_emit_failure_dedup"] = _emit_failure_dedup

        # Kam dieses Setup nach einem abgebrochenen (async_setup_entry)? Dann
        # war die Integration bis zum Neuladen tot — melden, auch wenn sie
        # sich selbst gefangen hat: Ein Start, der an die Bootstrap-Frist
        # stößt, wiederholt sich bei der nächsten Gelegenheit.
        abgebrochen_um = _SETUP_ABGEBROCHEN.pop(entry.entry_id, None)
        if abgebrochen_um is not None:
            _emit_failure_dedup(
                category="setup_abgebrochen",
                severity="error",
                message_hash="setup_abgebrochen: Bootstrap-Frist",
                context={"abgebrochen_um": abgebrochen_um},
                dedup_window_s=0,
            )

        # Activity log: persistent ring buffer (last 5000 entries)
        from homeassistant.helpers.storage import Store
        ACTIVITY_STORE_KEY = f"{DOMAIN}_{entry.entry_id}_activity"
        activity_store = Store(hass, 1, ACTIVITY_STORE_KEY)
        activity_log = collections.deque(maxlen=5000)
        data["activity_log"] = activity_log
        activity_dirty = [False]

        # Load persisted entries
        try:
            stored = await activity_store.async_load()
            if stored and isinstance(stored, list):
                activity_log.extend(stored)
                _LOGGER.debug("Loaded %d activity log entries", len(stored))
        except Exception:
            _LOGGER.debug("No persisted activity log found")

        async def _save_activity_log():
            """Mark log as dirty — actual save happens at end of each cycle."""
            activity_dirty[0] = True

        async def _flush_activity_log():
            """Persist activity log to disk if dirty."""
            if not activity_dirty[0]:
                return
            activity_dirty[0] = False
            try:
                await activity_store.async_save(list(activity_log))
            except Exception as err:
                _LOGGER.warning("Failed to save activity log: %s", err)

        prev_zustand = [None]  # mutable container for closure
        last_heartbeat_hour = [None]  # track last logged hour
        first_cycle = [True]  # skip logging on first cycle (sensors not ready)

        def _read_soc():
            """Batterie-Ladestand fürs Aktivitätsprotokoll (None wenn nicht lesbar)."""
            state = hass.states.get(config.get(CONF_BATTERY_SOC_SENSOR, ""))
            if state is None or state.state in ("unknown", "unavailable", ""):
                return None
            try:
                return round(float(state.state), 1)
            except (ValueError, TypeError):
                return None

        def _log_activity(zustand, reason, status, mode):
            """Append an activity entry and fire a HA event."""
            entry_data = {
                "timestamp": _now_utc().isoformat(),
                "zustand": zustand,
                "reason": reason,
                "status": status.get("status"),
                "soc": _read_soc(),
                "plan": status.get("plan_action"),
                "schreibfehler": status.get("write_failures"),
                # Kumulativ ist "schreibfehler" — für die Zeile zählt nur, ob
                # der Schreibversuch DIESES Eintrags durchging.
                "schreibversuch_ok": status.get("last_write_ok"),
                "ausführung": mode == MODE_EIN,
                "heizstab_kw": (status.get("heizstab") or {}).get("sollwert_kw"),
            }
            activity_log.append(entry_data)
            hass.bus.async_fire("eeg_optimizer_activity", entry_data)
            hass.async_create_task(_save_activity_log())

        def _activity_eintrag(zustand, grund):
            """Eintrag von außerhalb des Guard-Laufs (Spitzenkappung)."""
            entry_data = {
                "timestamp": _now_utc().isoformat(),
                "zustand": zustand,
                "reason": grund,
                "status": grund,
                "soc": _read_soc(),
                "ausführung": True,
            }
            activity_log.append(entry_data)
            hass.bus.async_fire("eeg_optimizer_activity", entry_data)
            hass.async_create_task(_save_activity_log())

        data["activity_eintrag"] = _activity_eintrag

        # Ein Guard-Lauf zur Zeit. Er wird von fünf Stellen angestoßen (Timer,
        # Update-Listener, Pause-Service, WS set_override/clear_override,
        # Setup) und schreibt dazwischen mehrfach an den Wechselrichter —
        # zwei überlappende Läufe konnten sich gegenseitig Freigabe und
        # Entladung überschreiben und die Zustände des Executors verwirren.
        guard_lock = asyncio.Lock()
        data["guard_lock"] = guard_lock

        async def _guard_cycle(_now=None):
            """Guard-Lauf unter der Sperre (siehe ``_unter_guard_sperre``).

            Der Timer übergibt einen Zeitpunkt, direkte Aufrufe (Pause,
            Override, Einstellungen, Setup) nicht — daran hängt, ob ein
            laufender Lauf übersprungen oder abgewartet wird.
            """
            await _unter_guard_sperre(
                data, guard_lock, _guard_cycle_lauf, vom_timer=_now is not None
            )

        async def _guard_cycle_lauf():
            """30-Sekunden-Takt: Fahrplan gegen die Messwerte halten und steuern.

            Der Executor entscheidet selbst, ob geschrieben wird (Modus Ein,
            Grace Period, Failsafe, Totbänder) — hier passiert nur Verdrahtung:
            Modus aus dem Select, Fahrplan-Zustand aus dem Runner, Status in
            den Sensor, Aktivitätslog, Telemetrie-Watchdogs, Log-Flush.
            """
            select = data.get("select")
            mode = select._attr_current_option if select else MODE_AUS
            current_executor = data.get("executor")
            if current_executor is None:
                return
            runner = data.get("schedule")
            schedule_state = runner.to_dict() if runner is not None else None

            # Befristete Eingriffe: eine aktive Pause wirkt für alles
            # Folgende wie Modus Aus — Executor, Bilanz (zählt die Zeit nicht
            # als gesteuert) und Telemetrie sehen denselben Modus.
            override = data.get("override")
            pause_bis = None
            pause_soc_pct = None
            override_info = None
            if override is not None:
                try:
                    jetzt = dt_util.now() if dt_util is not None else _now_utc()
                    # Der gemessene Ladestand entscheidet über das Ende einer
                    # Pause „bis Ladestand" — derselbe Wert wie im Aktivitätslog.
                    await override.async_tick(jetzt, soc_pct=_read_soc())
                    pause_bis = override.pause_bis(jetzt)
                    pause_soc_pct = override.pause_soc_pct(jetzt)
                    override_info = override.to_dict(jetzt)
                except Exception:  # pragma: no cover — Override darf den Takt nie kippen
                    _LOGGER.exception("Override: Auswertung fehlgeschlagen")
            if pause_bis is not None:
                mode = MODE_AUS

            if data.get("diagnose_laeuft"):
                # Die Diagnose schreibt gerade selbst an den Wechselrichter.
                # Der Executor bliebe im Modus Aus nicht still — er nähme
                # Deckel und Limits zurück, die der Test gerade prüft.
                current_executor.last_status = "Diagnose läuft — der Fahrplan steuert nicht"
                status = current_executor.status()
                status["override"] = override_info
                status_sensor = data.get("decision_sensor")
                if status_sensor is not None:
                    status_sensor.update_from_executor(status)
                return

            await current_executor.async_guard_cycle(
                schedule_state, mode, pause_bis=pause_bis, pause_soc_pct=pause_soc_pct
            )
            status = current_executor.status()
            status["override"] = override_info

            status_sensor = data.get("decision_sensor")
            if status_sensor is not None:
                zustand = status_sensor.update_from_executor(status)
            else:
                zustand = status.get("status") or ""

            # ----------------------------------------------------------
            # Telemetrie-Watchdogs (D-16) — Sensor-Unavailability + Forecast
            # ----------------------------------------------------------
            cfg_enabled = _telemetry_an()
            telemetry_active = (
                cfg_enabled
                and reporter.is_configured
                and telemetry_buffer.identity_known()
            )
            if telemetry_active and not first_cycle[0] and mode != MODE_AUS:
                try:
                    _check_sensor_unavailability()
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: sensor watchdog failed")
                try:
                    current_provider = data.get("provider")
                    if current_provider is not None:
                        _check_forecast_streak(current_provider.get_forecast())
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: forecast watchdog failed")
                try:
                    _check_schedule_health(
                        schedule_state, status, mode, config,
                        data["telemetry_failure_dedup"], _emit_failure_dedup,
                    )
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: schedule watchdog failed")
                try:
                    kappung = data.get("spitzenkappung")
                    _check_spitzenkappung_health(
                        status, mode, config, data.get("leistungsspitze"),
                        kappung.status() if kappung is not None else None,
                        data.setdefault("telemetry_spitze_merker", {}),
                        _read_soc(), _emit_failure_dedup,
                    )
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: Spitzenkappung watchdog failed")
                try:
                    _check_abendladung_health(
                        schedule_state, mode, config, _read_soc(),
                        data.setdefault("telemetry_abend_merker", {}),
                        dt_util.now() if dt_util is not None else _now_utc(),
                        _emit_failure_dedup,
                    )
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: Abendladung watchdog failed")
                try:
                    _collect_snapshot(schedule_state, status, mode, _read_soc())
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: snapshot collect failed")
            elif telemetry_active and not first_cycle[0]:
                # Modus Aus / Pause: nur der Solver-Fehler — der Plan wird
                # auch hier gerechnet, und ohne Plan geht die Anlage nie auf
                # Ein. _check_schedule_health meldet in Aus nichts anderes.
                try:
                    _check_schedule_health(
                        schedule_state, status, mode, config,
                        data["telemetry_failure_dedup"], _emit_failure_dedup,
                    )
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: schedule watchdog failed")
            # Außerhalb des Blocks: Aus und Pause kommen dort nie an.
            _abendladung_merker_ruhe(data, mode)

            # Profile-Drift-Self-Heal: Wenn der Kapazitäts-Sensor beim Boot
            # noch unknown war, hat _boot_telemetry_send den manuellen
            # Fallback gesendet (z.B. 10 kWh). Sobald der Sensor jetzt
            # einen anderen Wert liefert, gleichen wir das Backend-Profil
            # einmalig nach. Läuft nur, wenn überhaupt schon ein Profil
            # gesendet wurde (Schlüssel im data-Dict vorhanden).
            if (
                telemetry_active
                and "telemetry_last_profile_capacity_kwh" in data
            ):
                try:
                    live_cap = _resolve_battery_capacity_kwh(hass, config)
                except Exception:  # pragma: no cover — defensive
                    live_cap = None
                if live_cap != data["telemetry_last_profile_capacity_kwh"]:
                    # Sofort markieren, damit ein laufender Cycle nicht
                    # mehrfach denselben Re-Send queued.
                    data["telemetry_last_profile_capacity_kwh"] = live_cap

                    async def _resend_profile_for_capacity_drift():
                        try:
                            ident = telemetry_buffer.get_identity() or {}
                            profile = _build_telemetry_profile(
                                hass, entry,
                                identity_registered_at=ident.get("registered_at"),
                            )
                            await reporter.update_profile(profile)
                            # Authoritative: was tatsächlich gesendet wurde.
                            data["telemetry_last_profile_capacity_kwh"] = (
                                profile.get("battery_capacity_kwh")
                            )
                        except Exception:  # pragma: no cover
                            _LOGGER.exception(
                                "Telemetry: capacity drift profile "
                                "re-send failed",
                            )
                    hass.async_create_task(
                        _resend_profile_for_capacity_drift()
                    )

            # Aktivitätsprotokoll: Statuswechsel + Stunden-Heartbeat.
            # Erster Zyklus wird übersprungen — Sensoren liefern noch nichts.
            if first_cycle[0]:
                first_cycle[0] = False
                prev_zustand[0] = zustand
            elif zustand != prev_zustand[0]:
                _log_activity(zustand, status.get("status") or zustand, status, mode)
                prev_zustand[0] = zustand
            else:
                from datetime import datetime as dt
                current_hour = dt.now().hour
                if current_hour != last_heartbeat_hour[0]:
                    _log_activity(zustand, "Heartbeat", status, mode)
                    last_heartbeat_hour[0] = current_hour

            # Einspeise-Statistik führen. Nach dem Aktivitätsprotokoll, weil
            # sie den Executor-Status dieses Laufs braucht, und vor dem
            # Schreiben, damit beide Dateien im selben Takt landen.
            try:
                await feedin_stats.async_update(status, mode, _now_utc())
                await feedin_stats.async_flush()
            except Exception:  # pragma: no cover — Statistik darf nie kippen
                _LOGGER.exception("Einspeise-Statistik: Takt fehlgeschlagen")

            # Energiebilanz führen. Sie zählt IMMER, auch im Modus Aus — der
            # Ertrag der PV entsteht unabhängig davon, ob gesteuert wird. Die
            # Preise kommen aus den zuletzt gesammelten Fahrplan-Inputs, damit
            # Bilanz und Fahrplan garantiert dieselben Zahlen verwenden.
            try:
                runner = data.get("schedule")
                await bilanz.async_update(
                    mode, _now_utc(), getattr(runner, "last_inputs", None)
                )
                await bilanz.async_flush()
            except Exception:  # pragma: no cover — Bilanz darf nie kippen
                _LOGGER.exception("Energiebilanz: Takt fehlgeschlagen")

            # Persist activity log to disk if changed
            await _flush_activity_log()

        data["_run_cycle"] = _guard_cycle

        _register_override_services(hass)

        # HA-Stopp: nichts stehen lassen. Beim Herunterfahren wird die
        # Integration nicht entladen — ohne diesen Listener liefe eine
        # Zwangsentladung (Huawei hat keinen Watchdog) weiter, bis nach dem
        # Neustart der erste Lauf im Modus Ein freigibt.
        async def _bei_ha_stopp(_event=None):
            await _stilllegen_und_freigeben(hass, data)

        try:
            entry.async_on_unload(
                hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _bei_ha_stopp)
            )
        except Exception:  # pragma: no cover — Testumgebung ohne Bus
            _LOGGER.debug("HA-Stopp-Listener nicht registriert", exc_info=True)

        if async_track_time_interval is not None:
            unsub = async_track_time_interval(
                hass, _guard_cycle, timedelta(seconds=30)
            )
            entry.async_on_unload(unsub)

            # ----------------------------------------------------------
            # Heizstab: eigener Schreibtakt, unabhängig vom Guard-Lauf. Der
            # Ohmpilot schaltet nach 50 s ohne Sollwert ab — der Guard-Lauf
            # setzt den Wert, dieser Takt hält ihn am Leben. Lesen alle 10 s
            # (Ist-Leistung, Temperatur), Zeitsynchronisation alle 6 h.
            # ----------------------------------------------------------
            if heizstab is not None:
                async def _heizstab_schreiben(_now=None):
                    await heizstab.async_schreiben()

                async def _heizstab_lesen(_now=None):
                    await heizstab.async_lesen()

                async def _heizstab_zeit(_now=None):
                    await heizstab.async_zeit_sync()

                entry.async_on_unload(async_track_time_interval(
                    hass, _heizstab_schreiben, timedelta(seconds=HEIZSTAB_WRITE_INTERVAL_S)
                ))
                entry.async_on_unload(async_track_time_interval(
                    hass, _heizstab_lesen, timedelta(seconds=HEIZSTAB_READ_INTERVAL_S)
                ))
                entry.async_on_unload(async_track_time_interval(
                    hass, _heizstab_zeit, timedelta(hours=HEIZSTAB_TIMESYNC_INTERVAL_H)
                ))
                hass.async_create_task(heizstab.async_lesen())
                hass.async_create_task(heizstab.async_zeit_sync())
            # Ambibox: eigener Lesetakt. Ein Zug über den EV-Charger-Block
            # je Lauf; die Sensoren bekommen den Wert per Push, sobald er
            # da ist, statt bis zum Minutentakt zu warten.
            # ----------------------------------------------------------
            if ambibox is not None:
                # Jeder Statuswechsel der Wallbox und jeder Start/Abbruch des
                # Handtests ins Aktivitätsprotokoll; ein Abbruch, weil die Box
                # aufgibt, zusätzlich in die Telemetrie (Kategorie ambibox_test).
                ambibox.set_beobachter(
                    protokoll=_activity_eintrag, stoerung=_emit_failure_dedup,
                )

                async def _ambibox_lesen(_now=None):
                    await ambibox.async_lesen()

                # Der Sollwert eines laufenden Handtests wird nachgeschrieben:
                # Wie lange die Wallbox einen Wert ohne Wiederholung hält, ist
                # nicht dokumentiert. Derselbe Takt beendet den Test, wenn
                # seine Zeit abgelaufen ist.
                async def _ambibox_keepalive(_now=None):
                    await ambibox.async_keepalive()

                # Die Abmelder zusätzlich in ``data``: Bricht HA das Setup ab,
                # meldet ``_aufraeumen_nach_abbruch`` sie selbst ab.
                ambibox_takte = [
                    async_track_time_interval(
                        hass, _ambibox_lesen, timedelta(seconds=AMBIBOX_READ_INTERVAL_S)
                    ),
                    async_track_time_interval(
                        hass, _ambibox_keepalive, timedelta(seconds=AMBIBOX_KEEPALIVE_S)
                    ),
                ]
                hass.data[DOMAIN][entry.entry_id]["ambibox_takte"] = ambibox_takte
                for abmelden in ambibox_takte:
                    entry.async_on_unload(abmelden)
                hass.async_create_task(ambibox.async_lesen())

            # Run initial cycle immediately — sensors are already populated
            # by the synchronous slow+fast update in async_setup_entry
            await _guard_cycle()

            # ----------------------------------------------------------
            # Fahrplan-Runner (chamo/): rechnet jede Minute einen LP-Fahrplan.
            # Der Guard-Lauf oben setzt den laufenden Slot am Wechselrichter
            # durch; ohne frischen Fahrplan greift dort der Failsafe.
            # ----------------------------------------------------------
            from .schedule import DEFAULT_INTERVAL_MIN, ScheduleRunner

            schedule_runner = ScheduleRunner(hass, entry.entry_id)
            data["schedule"] = schedule_runner

            # Archiv der gerechneten Fahrpläne: der Plan überschreibt sich
            # minütlich selbst, und ohne Kopie ist die Erklärung für ein
            # Verhalten von gestern abend hinterher nicht mehr auffindbar.
            from .schedule_archive import ScheduleArchive

            schedule_archive = ScheduleArchive(
                hass, entry.entry_id, await _load_app_version(hass)
            )
            data["schedule_archive"] = schedule_archive

            from .schedule_archive_view import async_register_archive_view

            async_register_archive_view(hass)

            async def _schedule_cycle(_now=None):
                await schedule_runner.async_run()
                try:
                    await schedule_archive.async_maybe_store(
                        schedule_runner.to_dict(),
                        {**entry.data, **entry.options},
                        dt_util.now(),
                        schedule_runner.last_inputs,
                    )
                except Exception:  # noqa: BLE001 - Archivieren darf den Takt nie kippen
                    _LOGGER.debug("Fahrplan-Archiv übersprungen", exc_info=True)

            # Rechnen ist nicht abschaltbar: ohne Fahrplan zeigt das Panel
            # nichts und die Steuerung fällt in den Failsafe. Ob überhaupt
            # gestellt wird, entscheidet allein der Modus-Schalter (Ein/Test).
            takt = DEFAULT_INTERVAL_MIN
            unsub_schedule = async_track_time_interval(
                hass, _schedule_cycle, timedelta(minutes=takt)
            )
            entry.async_on_unload(unsub_schedule)

            # ----------------------------------------------------------
            # Fremddaten auffrischen: Bedarfsprognose und OeMAG-Tarif. Beide
            # Provider haben eine eigene Frist (6 bzw. 12 Stunden) und gehen
            # nur dann ins Netz — der halbstündige Takt ist bloß der Anlass.
            # Vorher wurde die Bedarfsprognose nur beim Start geholt; als
            # Grundlage der Preisfunktion wäre sie damit nach einem Tag stumm.
            # ----------------------------------------------------------
            async def _fremddaten_cycle(_now=None):
                cfg = data.get("config") or {}
                # PeakShare nur mit aktiver Gemeinschaft UND Bedarfsprognose
                # als Quelle; mit fester Abnahmequote entfällt der Abruf.
                namen = ["peakshare", "oemag"] if _peakshare_gewuenscht(cfg) else ["oemag"]
                # Netzentgelte: der Abruf selbst prüft die Tagesfrist, der
                # halbstündige Takt ist nur der Anlass.
                namen.append("netzentgelt")
                # Gemeinschaftstarife: eigene Frist (6 h) im Provider.
                from .gemeinschaftstarif import abruf_gewuenscht
                if abruf_gewuenscht(cfg):
                    namen.append("gemeinschaftstarif")
                # Eigene PV-Prognose: Wetter alle 30 Minuten, aber nur als
                # gewählte Quelle oder als mitlaufende Vergleichsquelle —
                # sonst ginge der Abruf ins Leere.
                from .prognosevergleich import vergleich_aktiv
                if (
                    str(cfg.get(CONF_FORECAST_SOURCE) or "").lower() == FORECAST_SOURCE_EIGEN
                    or vergleich_aktiv(cfg)
                ):
                    namen.append("pvprognose")
                # Börse, Hochrechnungen und die festen Monatstarife nur
                # abfragen, wenn sie der gewählte Basistarif sind.
                quelle_basis = str(
                    cfg.get("schedule_feedin_source") or "manual"
                ).lower()
                # Auch als Bezugstarif, aber nur mit „aus dem Netz laden":
                # ohne den Schalter liest der Fahrplan keinen Spot-Bezug.
                if quelle_basis == "spot" or (
                    cfg.get("schedule_netzladen")
                    and str(cfg.get("schedule_bezug_quelle") or "").lower() == "spot"
                ):
                    namen.append("spot")
                if quelle_basis == "oemag_estimate":
                    namen.append("oemag_schaetzung")
                if quelle_basis == "awattar_sunny":
                    namen.append("awattar_sunny")
                if quelle_basis in ("energie_ag", "energie_ag_estimate"):
                    namen.append("energie_ag")
                    # Die Energie-AG-Hochrechnung rechnet mit dem Rohwert des
                    # OeMAG-Schätzers weiter — derselbe Abruf, zwei Tarife.
                    if quelle_basis == "energie_ag_estimate":
                        namen.append("oemag_schaetzung")
                for name in namen:
                    quelle = data.get(name)
                    if quelle is None:
                        continue
                    try:
                        await quelle.async_fetch()
                    except Exception:
                        _LOGGER.debug("%s: Abruf fehlgeschlagen", name, exc_info=True)

                # energy agent / OpenADR: ein gescheiterter Abruf (Schlüssel
                # ungültig, Prognose nicht eingerichtet, API geändert — v0 ist
                # nicht stabil; VTN nicht erreichbar, keine OLS) lässt den
                # Fahrplan still ohne Bedarfsverlauf laufen.
                bedarf = data.get("peakshare")
                grund = getattr(bedarf, "letzter_fehler", None)
                quelle_bedarf = getattr(bedarf, "QUELLE", "energy_agent")
                if "peakshare" in namen and grund:
                    _emit_failure_dedup(
                        category="eeg_bedarf",
                        severity="warning",
                        message_hash=f"{quelle_bedarf}: {grund}",
                        context={"quelle": quelle_bedarf, "grund": grund},
                        dedup_window_s=FAILURE_PERSISTENT_DEDUP_WINDOW_S,
                    )
                elif "peakshare" in namen:
                    dedup = data["telemetry_failure_dedup"]
                    for k in [k for k in dedup if k[0] == "eeg_bedarf"]:
                        dedup.pop(k, None)

                # Prognosevergleich: morgens beide Prognosen festhalten, die
                # Messung nachziehen — nach den Abrufen, damit die eigene
                # Reihe frisch ist. Auch ohne Schalter, wenn die eigene
                # Prognose steuert: sie lernt aus diesen Tagen.
                from .prognosevergleich import aufzeichnung_noetig

                vergleich = data.get("prognosevergleich")
                if vergleich is not None and aufzeichnung_noetig(cfg):
                    try:
                        await vergleich.async_tick(cfg)
                    except Exception:
                        _LOGGER.debug("Prognosevergleich: Takt fehlgeschlagen", exc_info=True)

            unsub_fremddaten = async_track_time_interval(
                hass, _fremddaten_cycle, timedelta(minutes=30)
            )
            entry.async_on_unload(unsub_fremddaten)
            # Einmal früh nach dem Start: sonst kam der erste Lauf erst nach
            # 30 Minuten, und der Prognosevergleich zeigte nach jedem Update
            # eine halbe Stunde lang „Noch keine Aufzeichnung" (Grünbach,
            # 27.09.2026). Zwei Minuten, damit Solcast, Recorder und die
            # eigene Prognose ihre Daten haben. Die Anbieter prüfen ihre
            # Frist selbst — ein früher Lauf kostet keinen zusätzlichen Abruf.
            if async_call_later is not None:
                entry.async_on_unload(
                    async_call_later(hass, FREMDDATEN_ERSTLAUF_S, _fremddaten_cycle)
                )
            # Nach dem Speichern der Einstellungen: Fremddaten sofort holen
            # und neu rechnen. Der Hot-Reload baut keinen Anbieter neu, und
            # ohne diesen Lauf kam z. B. nach dem Wechsel von der festen
            # Quote auf die PeakShare-Prognose der erste Abruf erst mit dem
            # 30-Minuten-Takt — bis dahin rechnete der Plan mit einem Cache
            # von vor drei Wochen, also ohne Bedarf (Ansfelden, 02.10.2026).
            # Die Anbieter prüfen ihre Frist selbst; was frisch ist, geht
            # nicht ins Netz.
            async def _nach_einstellungen():
                await _fremddaten_cycle()
                await _schedule_cycle()

            data["nach_einstellungen"] = _nach_einstellungen

            # Erster Lauf als Task: beim Boot sind PV-Prognose und
            # Batteriesensoren oft noch nicht da, das Setup soll nicht warten.
            hass.async_create_task(_schedule_cycle())

            # ----------------------------------------------------------
            # Phase 8: Flush-Timer (60 min) — draint den persistenten
            # Telemetrie-Buffer (Events aus Backend-Down-Phasen). Der alte
            # 30-min-Snapshot-Timer ist mit der Snapshot-Telemetrie entfallen.
            # ----------------------------------------------------------
            # Die Takte werden unabhängig von der Einwilligung angemeldet und
            # prüfen sie bei jedem Lauf live (``_telemetry_an``): Das
            # Einschalten im Panel ist ein Hot-Reload ohne neues Setup — mit
            # dem beim Setup gelesenen Flag liefen nach einem Opt-in bis zum
            # nächsten Neustart weder Flush noch Herzschlag noch Tagesbilanz,
            # die Momentaufnahmen stauten sich und gingen verloren.
            cfg_enabled = config.get(CONF_TELEMETRY_ENABLED, False)
            if reporter.is_configured:
                # Bilanztage der Einspeise-Karte (bilanz_telemetrie.py): was
                # das Backend noch nicht hat, geht stündlich hinaus — nach dem
                # Update das ganze Archiv, danach jeden Morgen der neue Tag.
                from .bilanz_telemetrie import BilanzVersand

                bilanz_versand = BilanzVersand(hass, entry.entry_id)
                # Dasselbe für den Prognosevergleich (prognose_telemetrie.py):
                # gemessene PV und die Morgenprognosen beider Quellen je Tag.
                from .prognose_telemetrie import PrognoseVersand

                prognose_versand = PrognoseVersand(hass, entry.entry_id)

                async def _bilanz_melden() -> None:
                    bilanz_obj = data.get("bilanz")
                    ident = telemetry_buffer.get_identity() or {}
                    if not _telemetry_an():
                        return
                    if bilanz_obj is not None:
                        try:
                            await bilanz_versand.async_senden(
                                reporter, ident.get("installation_id"),
                                bilanz_obj.archivierte_tage(),
                            )
                        except Exception:  # pragma: no cover
                            _LOGGER.exception("Telemetry: Bilanztage nicht gemeldet")
                    try:
                        await prognose_versand.async_melden(
                            reporter, ident.get("installation_id"),
                            data.get("prognosevergleich"),
                        )
                    except Exception:  # pragma: no cover
                        _LOGGER.exception("Telemetry: Prognosetage nicht gemeldet")

                async def _telemetry_flush(_now=None):
                    if not (
                        _telemetry_an()
                        and reporter.is_configured
                        and telemetry_buffer.identity_known()
                    ):
                        return

                    # Momentaufnahmen als Sammelpaket. Die Warteschlange wird
                    # vor dem Senden geleert: schlägt der Versand fehl, sind
                    # die Zeilen verloren (kein Puffer für Listen, siehe
                    # TelemetryReporter.send_snapshot_batch) — sie erneut
                    # mitzuschleppen würde die nächsten Pakete immer größer
                    # machen, ohne dass jemand die Lücke später vermisst.
                    queue = data.get("telemetry_snapshot_queue") or []
                    if queue:
                        data["telemetry_snapshot_queue"] = []
                        _snapshot_queue_sichern(hass, data)
                        try:
                            await reporter.send_snapshot_batch(queue)
                        except Exception:  # pragma: no cover
                            _LOGGER.exception("Telemetry: snapshot batch failed")

                    try:
                        await reporter.flush_buffer()
                    except Exception:  # pragma: no cover
                        _LOGGER.exception("Telemetry: buffer flush failed")

                    await _bilanz_melden()

                    # Herzschlag. Das Backend führt ``last_seen_at`` nur bei
                    # authentifizierten Ereignissen nach und löscht
                    # Installationen, die 90 Tage stumm waren. Eine gesunde
                    # Anlage im Modus Aus sendet weder Momentaufnahmen noch
                    # Störungen — ohne diesen Fallback verschwindet sie aus dem
                    # Bestand. Ein Profil-Update ist idempotent (COALESCE) und
                    # kostet einmal am Tag einen Request.
                    last_ok = reporter.last_success_at
                    if not last_ok:
                        return
                    try:
                        age_s = (
                            _now_utc() - datetime.fromisoformat(last_ok)
                        ).total_seconds()
                    except (TypeError, ValueError):  # pragma: no cover
                        return
                    if age_s < TELEMETRY_PROFILE_HEARTBEAT_S:
                        return
                    try:
                        ident = telemetry_buffer.get_identity() or {}
                        await reporter.update_profile(
                            _build_telemetry_profile(
                                hass, entry,
                                identity_registered_at=ident.get("registered_at"),
                            )
                        )
                    except Exception:  # pragma: no cover
                        _LOGGER.exception("Telemetry: heartbeat profile failed")

                try:
                    unsub_flush = async_track_time_interval(
                        hass, _telemetry_flush, timedelta(minutes=60),
                    )
                    entry.async_on_unload(unsub_flush)
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: failed to register flush timer")

                # ----------------------------------------------------------
                # Tagesbilanz — die Prognose des abgeschlossenen Tages gegen
                # die Messung (siehe tagesbilanz.py). Ersetzt die
                # Block-Outcomes der Zustands-Heuristik, deren Phasen es nicht
                # mehr gibt.
                #
                # 00:15 und nicht 00:00: der Recorder verdichtet seine
                # Kurzzeitstatistik erst nach Ablauf des Intervalls, um Punkt
                # Mitternacht fehlt das letzte Fünf-Minuten-Bündel des Vortags
                # noch.
                #
                # Läuft unabhängig vom Modus, anders als die Momentaufnahmen:
                # PV- und Verbrauchsprognose gelten auch für eine Anlage, die
                # gerade nicht gesteuert wird — für die Prognosegüte ist so ein
                # Tag sogar der unverfälschtere.
                #
                # Verpasste Tage werden nicht nachgeholt. Läuft Home Assistant
                # um 00:15 nicht, fehlt der Tag in der Auswertung; über dreißig
                # Tage MAE fällt das nicht auf, und die Alternative wäre ein
                # persistenter Merker für den letzten gemeldeten Tag.
                # ----------------------------------------------------------
                async def _tagesbilanz_cycle(now=None):
                    if not (
                        _telemetry_an()
                        and reporter.is_configured
                        and telemetry_buffer.identity_known()
                    ):
                        return
                    from .tagesbilanz import (
                        async_baue_tagesbilanzen, tagesfenster,
                    )

                    # Fenster über tagesfenster(), nicht selbst gerechnet: die
                    # Zeitumstellung macht diese Rechnung tückischer, als sie
                    # aussieht (siehe Docstring dort).
                    von, bis = tagesfenster(now or dt_util.now())
                    try:
                        bilanzen = await async_baue_tagesbilanzen(
                            hass, entry.entry_id,
                            data.get("schedule_archive"), von, bis,
                        )
                    except Exception:  # pragma: no cover
                        _LOGGER.exception("Tagesbilanz: Aufbau fehlgeschlagen")
                        return []
                    for bilanz in bilanzen:
                        try:
                            await reporter.send_outcome(bilanz)
                        except Exception:  # pragma: no cover
                            _LOGGER.exception("Tagesbilanz: Senden fehlgeschlagen")
                    if bilanzen:
                        _LOGGER.info(
                            "Tagesbilanz %s gesendet (%d Zeile(n))",
                            von.strftime("%Y-%m-%d"), len(bilanzen),
                        )
                    return bilanzen

                data["_tagesbilanz_cycle"] = _tagesbilanz_cycle

                try:
                    unsub_bilanz = async_track_time_change(
                        hass, _tagesbilanz_cycle, hour=0, minute=15, second=0,
                    )
                    entry.async_on_unload(unsub_bilanz)
                except Exception:  # pragma: no cover
                    _LOGGER.exception("Telemetry: failed to register balance timer")

                # Boot-Send: Profile-Update + Buffer-Drain.
                # WICHTIG — Delay von 180 s: Beim HA-Start sind Modbus-/
                # Cloud-Sensoren (z.B. sensor.batterien_akkukapazitat,
                # PV-Forecasts) häufig noch unknown/unavailable. Würden wir
                # sofort senden, ginge der Profile-Resolver auf den manuellen
                # Wizard-Default zurück (z.B. 10 kWh statt der echten 15 kWh
                # vom Huawei-Sensor) und das Backend bekäme dauerhaft den
                # falschen Wert. 3 min reichen für 1–2 Modbus-Polls.
                # Defence-in-Depth: Falls der Sensor auch nach 180 s noch
                # nicht da ist, fängt die Drift-Detection im Guard-Cycle
                # die spätere Aktualisierung ab.
                _BOOT_TELEMETRY_DELAY_S = 180

                if not cfg_enabled:
                    # Ohne Einwilligung beim Setup kein Boot-Versand und keine
                    # Registrierung — ein späteres Opt-in registriert selbst
                    # (ws_telemetry_enable), die Takte oben laufen dann an.
                    pass
                elif telemetry_buffer.identity_known():
                    async def _boot_telemetry_send(_now=None):
                        try:
                            identity = telemetry_buffer.get_identity() or {}
                            profile = _build_telemetry_profile(
                                hass, entry,
                                identity_registered_at=identity.get("registered_at"),
                            )
                            await reporter.update_profile(profile)
                            data["telemetry_last_profile_capacity_kwh"] = (
                                profile.get("battery_capacity_kwh")
                            )
                            await reporter.flush_buffer()
                        except Exception:  # pragma: no cover
                            _LOGGER.exception("Telemetry boot send failed")
                        await _bilanz_melden()
                    if async_call_later is not None:
                        unsub_boot = async_call_later(
                            hass, _BOOT_TELEMETRY_DELAY_S, _boot_telemetry_send,
                        )
                        entry.async_on_unload(unsub_boot)
                    else:  # pragma: no cover — Fallback ohne HA-Helper
                        hass.async_create_task(_boot_telemetry_send())
                else:
                    # Default-on Opt-Out: neue Installationen werden mit
                    # cfg_enabled=True angelegt (config_flow.py). Damit das Flag
                    # auch wirkt, registrieren wir hier einmalig im Hintergrund.
                    # Bestehende Installationen mit explizit gewähltem False
                    # landen nicht in diesem Block, weil cfg_enabled bereits
                    # oben gefiltert hat.
                    async def _auto_register(_now=None):
                        try:
                            profile = _build_telemetry_profile(
                                hass, entry, identity_registered_at=None,
                            )
                            ok = await reporter.register(profile)
                            if ok:
                                data["telemetry_last_profile_capacity_kwh"] = (
                                    profile.get("battery_capacity_kwh")
                                )
                        except Exception:  # pragma: no cover
                            _LOGGER.exception("Telemetry auto-register failed")
                    if async_call_later is not None:
                        unsub_reg = async_call_later(
                            hass, _BOOT_TELEMETRY_DELAY_S, _auto_register,
                        )
                        entry.async_on_unload(unsub_reg)
                    else:  # pragma: no cover — Fallback ohne HA-Helper
                        hass.async_create_task(_auto_register())
    else:
        missing = []
        if not coordinator:
            missing.append("Verbrauchsprofil (coordinator)")
        if not provider:
            missing.append("PV-Prognose (provider)")
        _LOGGER.error(
            "EEG Energy Optimizer: Optimizer konnte nicht gestartet werden — "
            "fehlende Komponenten: %s",
            ", ".join(missing),
        )
        from homeassistant.components.persistent_notification import async_create
        async_create(
            hass,
            f"EEG Energy Optimizer konnte nicht vollstaendig starten. "
            f"Fehlende Komponenten: {', '.join(missing)}. "
            f"Bitte Setup-Wizard erneut durchlaufen.",
            title="EEG Energy Optimizer Warnung",
            notification_id="eeg_init_warning",
        )

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


# Config-Schlüssel, deren Änderung einen VOLLEN Reload erfordert: Die
# Plattform-Entities (PV-Leistung, Hausverbrauch, Netz-/Batterieleistung,
# Prognosen) sowie Inverter- und Forecast-Provider-Objekte cachen ihre
# Config bei der Konstruktion. Der Hot-Reload unten tauscht nur den
# Optimizer — nach einer geänderten Sensor-Zuordnung lasen die Sensoren
# sonst bis zum nächsten HA-Neustart die alten Entity-IDs (Beta-Befund
# 19.08.2026: Optimizer nutzte den neuen PV-Sensor, Dashboard den alten).
# Erster Fremddaten-Lauf nach dem Start (Sekunden) — siehe async_setup_entry.
FREMDDATEN_ERSTLAUF_S = 120

_RELOAD_CONFIG_KEYS = frozenset({
    CONF_INVERTER_TYPE,
    CONF_BATTERY_SOC_SENSOR,
    CONF_BATTERY_CAPACITY_SENSOR,
    CONF_PV_POWER_SENSOR,
    CONF_PV_POWER_SENSOR_2,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BATTERY_POWER_SENSOR_2,
    CONF_GRID_POWER_SENSOR,
    CONF_BATTERY_POWER_CHARGE_SENSOR,
    CONF_BATTERY_POWER_DISCHARGE_SENSOR,
    CONF_GRID_POWER_EXPORT_SENSOR,
    CONF_GRID_POWER_IMPORT_SENSOR,
    # Heizstab-Anbindung: Treiber wird mit Host/Port/Maximum neu gebaut.
    # Maximaltemperatur, Mindesttemperatur, Vorrang und Wärmewert dagegen
    # nehmen den Hot-Reload-Pfad (HeizstabController.update_config).
    CONF_HEIZSTAB_ENABLED,
    CONF_HEIZSTAB_HOST,
    CONF_HEIZSTAB_PORT,
    CONF_HEIZSTAB_MAX_KW,
    # Wallbox-Anbindung: der Treiber wird mit Adresse, Port, Unit-ID und
    # Ladepunkt gebaut — geänderte Werte brauchen einen neuen Treiber.
    CONF_WALLBOX_TYPE,
    CONF_AMBIBOX_HOST,
    CONF_AMBIBOX_PORT,
    CONF_AMBIBOX_UNIT_ID,
    CONF_AMBIBOX_CONNECTOR,
    # Eigene PV-Prognose: der Provider rechnet mit Flächen und Verlusten aus
    # der Konfiguration, die er beim Bau liest — nach einer Änderung muss er
    # neu gebaut und die Reihe neu geholt werden.
    CONF_PV_FLAECHEN,
    CONF_PV_VERLUSTE_PCT,
    # Der Vergleichsschalter entscheidet, ob der Provider überhaupt holt —
    # ein Neustart des Setups stößt den ersten Abruf sofort an.
    CONF_PV_PROGNOSE_VERGLEICH,
    # energy agent: der Provider liest den Schlüssel beim Bau. Der Wechsel
    # der Bedarfsquelle selbst steht in _requires_full_reload.
    "energy_agent_api_key",
    # OpenADR: der Provider liest Adressen und Namen beim Bau.
    "openadr_url",
    "openadr_url_2",
})
# Präfixe decken Inverter-Anbindung (Modbus-Hosts/Ports, Geräte-IDs,
# Steuer-Entities) und Forecast-Quellen ab, ohne jeden Key einzeln zu pflegen.
_RELOAD_CONFIG_PREFIXES = (
    "fronius_", "huawei_", "kostal_", "sigen_", "sma_", "solax_",
    "forecast_",
)


def _requires_full_reload(old: dict, new: dict) -> bool:
    """True, wenn sich ein Reload-pflichtiger Config-Schlüssel geändert hat."""
    # PeakShare- und energy-agent-Provider sitzen auf demselben Platz
    # (data["peakshare"]) und werden nur beim Setup gewählt. Ein Hot-Reload
    # ließ nach dem Umschalten auf energy agent den PeakShare-Provider stehen,
    # der dessen Gemeinschaft nicht kennt — kein Bedarf im Fahrplan
    # (19.11.2026). PeakShare ↔ Quote braucht das nicht: derselbe Provider.
    # Dasselbe für OpenADR — und dort hängt der Provider zusätzlich an den
    # Namen der Gemeinschaften (je Name eine VTN-Adresse).
    from .eeg_price import (
        DEMAND_SOURCE_ENERGY_AGENT,
        DEMAND_SOURCE_OPENADR,
        bedarfsquelle,
    )
    for sonder in (DEMAND_SOURCE_ENERGY_AGENT, DEMAND_SOURCE_OPENADR):
        if (bedarfsquelle(old) == sonder) != (bedarfsquelle(new) == sonder):
            return True
    if bedarfsquelle(new) == DEMAND_SOURCE_OPENADR and any(
        old.get(k) != new.get(k)
        for k in ("peakshare_community", "peakshare_community_2")
    ):
        return True
    for key in set(old) | set(new):
        if key in _RELOAD_CONFIG_KEYS or key.startswith(_RELOAD_CONFIG_PREFIXES):
            if old.get(key) != new.get(key):
                return True
    return False


def _peakshare_gewuenscht(config: dict) -> bool:
    """Braucht diese Anlage PeakShare-Daten?

    Nur wenn die Gemeinschaft aktiv ist und ihren Bedarf aus der Prognose
    bezieht. Mitglieder ohne PeakShare (feste Abnahmequote, siehe
    eeg_price.py) bekommen dort keine Daten — der Abruf würde nur Fehler
    protokollieren.
    """
    from .eeg_price import DEMAND_SOURCE_QUOTE, bedarfsquelle

    if config.get("enable_peakshare") is False:
        return False
    return bedarfsquelle(config) != DEMAND_SOURCE_QUOTE


async def _async_update_listener(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Handle config entry update — hot-reload optimizer or full restart after wizard."""
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not data:
        return

    config = {**entry.data, **entry.options}

    if not data.get("platforms_loaded"):
        # Wizard just finished — need full reload to create platforms/sensors
        await hass.config_entries.async_reload(entry.entry_id)
        return

    # Sensor-Zuordnung / Inverter-Anbindung geändert → voller Reload, damit
    # Entities, Inverter und Provider mit der neuen Config neu entstehen.
    # Reine Einstellungs-Änderungen nehmen weiterhin den Hot-Reload-Pfad,
    # damit der Optimizer-Tageszustand (Hysterese, aktive Zustände) erhalten
    # bleibt.
    if _requires_full_reload(data.get("config") or {}, config):
        _LOGGER.info(
            "EEG Energy Optimizer: Sensor-/Inverter-Konfiguration geändert — "
            "voller Reload"
        )
        await hass.config_entries.async_reload(entry.entry_id)
        return

    # Hot-reload: der Executor behält seinen Zustand (Totbänder, Grace
    # Period, Not-Aus-Sperre, zuletzt geschriebene Werte) und bekommt nur
    # die neue Config — er liest sie bei jedem Zugriff. Der ScheduleRunner
    # liest die Config ohnehin je Rechenlauf aus hass.data.
    telemetrie_war_an = bool(
        (data.get("config") or {}).get(CONF_TELEMETRY_ENABLED, False)
    )
    data["config"] = config
    bilanz = data.get("bilanz")
    if bilanz is not None:
        bilanz.update_config(config)
    if telemetrie_war_an and not config.get(CONF_TELEMETRY_ENABLED, False):
        # Deaktiviert: den Puffer sofort leeren, nicht erst beim nächsten
        # Sendeversuch. Die Sendepfade prüfen die Einwilligung ohnehin live
        # (TelemetryReporter.is_enabled) — das hier räumt nur auf.
        reporter = data.get("telemetry_reporter")
        if reporter is not None and hasattr(reporter, "async_deaktiviert"):
            try:
                await reporter.async_deaktiviert()
            except Exception:  # pragma: no cover — defensive
                _LOGGER.exception("Telemetry: Puffer beim Deaktivieren nicht geleert")
        data["telemetry_snapshot_queue"] = []
        _snapshot_queue_sichern(hass, data)
    executor = data.get("executor")
    if executor is not None:
        coordinator = data.get("coordinator")
        if coordinator is not None:
            # Sync lookback_weeks into coordinator if changed; trigger
            # background refresh so profile + dependent sensors reflect new window.
            from .coordinator import lookback_wochen

            new_lookback = lookback_wochen(config)
            if getattr(coordinator, "_lookback_weeks", None) != new_lookback:
                coordinator._lookback_weeks = new_lookback
                refresh_fn = data.get("refresh_consumption_profile")
                if refresh_fn is not None:
                    hass.async_create_task(refresh_fn())

        executor.update_config(config)
        heizstab = data.get("heizstab")
        if heizstab is not None:
            heizstab.update_config(config)
        ambibox = data.get("ambibox")
        if ambibox is not None:
            ambibox.update_config(config)
        _LOGGER.info("EEG Energy Optimizer: Config hot-reloaded")
        nachlauf = data.get("nach_einstellungen")
        if nachlauf is not None:
            hass.async_create_task(nachlauf())

        # ----------------------------------------------------------
        # Phase 8: Profile-Update bei Settings-Change (D-17, W-3, I-4)
        # ----------------------------------------------------------
        reporter = data.get("telemetry_reporter")
        buffer = data.get("telemetry_buffer")
        if (
            reporter is not None
            and reporter.is_configured
            and config.get(CONF_TELEMETRY_ENABLED, False)
            and buffer is not None
            and buffer.identity_known()
        ):
            try:
                identity = buffer.get_identity() or {}
                profile = _build_telemetry_profile(
                    hass, entry,
                    identity_registered_at=identity.get("registered_at"),
                )
                await reporter.update_profile(profile)
                data["telemetry_last_profile_capacity_kwh"] = (
                    profile.get("battery_capacity_kwh")
                )
            except Exception:  # pragma: no cover — defensive
                _LOGGER.exception("Telemetry profile update failed")

        # Fahrplan sofort neu rechnen und Guard-Lauf ausführen, damit das
        # Dashboard die geänderten Einstellungen direkt widerspiegelt.
        runner = data.get("schedule")
        if runner is not None:
            hass.async_create_task(runner.async_run())
        cycle_fn = data.get("_run_cycle")
        if cycle_fn:
            await cycle_fn()


async def _unter_guard_sperre(
    data: dict, lock: asyncio.Lock, lauf: Any, *, vom_timer: bool
) -> bool:
    """Einen Guard-Lauf unter der Sperre ausführen; ``True``, wenn er lief.

    Der Timer ÜBERSPRINGT, solange ein Lauf läuft — in 30 s kommt der
    nächste, ein Stau hülfe niemandem. Direkte Aufrufe WARTEN: der Nutzer
    hat gerade geklickt, sein Lauf soll stattfinden. Die Sperre sitzt im
    aufgerufenen Lauf selbst, damit sie auch für Aufrufer greift, die ihn
    über ``data["_run_cycle"]`` holen (websocket_api.py).
    """
    if data.get("stopping"):
        return False
    if vom_timer and lock.locked():
        _LOGGER.debug("Guard-Lauf übersprungen — der vorige läuft noch")
        return False
    async with lock:
        # Nach dem Warten erneut prüfen: das Entladen kann begonnen haben,
        # während dieser Aufruf auf die Sperre wartete.
        if data.get("stopping"):
            return False
        await lauf()
        return True


async def _stilllegen(data: dict) -> None:
    """Ab sofort schreibt kein Guard-Lauf und kein Heizstab-Schritt mehr.

    Das Flag ``stopping`` greift in ``_guard_cycle`` vor UND nach dem
    Warten auf die Sperre; Executor und Heizstab legen sich zusätzlich
    selbst still, weil ihre eigenen Takte (20-s-Schreiber, Nachschreiben)
    nicht über den Guard-Lauf gehen. Danach wird auf einen gerade laufenden
    Guard-Lauf gewartet — sonst schriebe er nach der Freigabe noch einen
    Befehl hinterher.
    """
    data["stopping"] = True
    # Eine laufende Diagnose bricht ab und gibt selbst frei; auf sie warten,
    # bevor die eigentliche Freigabe unten läuft.
    diagnose = data.get("diagnose")
    if diagnose is not None:
        try:
            await diagnose.async_stilllegen(GUARD_STOPP_WARTEN_S)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("EEG Energy Optimizer: Diagnose nicht sauber beendet")
    executor = data.get("executor")
    if executor is not None:
        executor.stilllegen()
    heizstab = data.get("heizstab")
    if heizstab is not None:
        heizstab.stilllegen()
    spitzenkappung = data.get("spitzenkappung")
    if spitzenkappung is not None:
        spitzenkappung.stilllegen()
    lock = data.get("guard_lock")
    if lock is not None and lock.locked():
        async def _warten() -> None:
            async with lock:
                pass
        try:
            await asyncio.wait_for(_warten(), timeout=GUARD_STOPP_WARTEN_S)
        except (asyncio.TimeoutError, TimeoutError):
            _LOGGER.warning(
                "EEG Energy Optimizer: Guard-Lauf nach %.0f s nicht beendet — "
                "es wird trotzdem freigegeben", GUARD_STOPP_WARTEN_S,
            )
            # Der Lauf steckt in einem Treiberaufruf (Sigenergy bis 60 s).
            # Weitere Befehle hält ``_stillgelegt_abbruch`` auf, den einen,
            # der gerade unterwegs ist, nicht: Er kann nach unserer Freigabe
            # ankommen. ``_freigeben`` wartet deshalb danach noch einmal und
            # gibt ein zweites Mal frei.
            data["guard_lauf_offen"] = True


async def _freigeben(data: dict, *, nur_bei_eingriff: bool) -> None:
    """Wechselrichter freigeben, Heizstab auf 0, Wallbox-Handtest beenden.

    Jeder Schritt in eigenem try — ein Fehler beim Wechselrichter darf den
    Heizstab nicht weiterheizen lassen.
    """
    # Fahrplan-Steuerung freigeben: erzwungene Entladung stoppen und das
    # Ladelimit zurücksetzen — sonst bleibt das letzte geschriebene Limit
    # im Wechselrichter stehen (Risiko 2 des Umbauplans).
    executor = data.get("executor")
    if executor is not None and (
        not nur_bei_eingriff or getattr(executor, "hat_eingriff", True)
    ):
        try:
            await executor.async_release()
        except Exception:
            _LOGGER.exception(
                "EEG Energy Optimizer: error releasing schedule executor"
            )
        if data.pop("guard_lauf_offen", False):
            await _nach_offenem_lauf_freigeben(data, executor)
    # Heizstab: 0 W schreiben und die Modbus-Verbindung schließen — sonst
    # heizt er bis zum Watchdog des Ohmpilot (50 s) weiter.
    heizstab = data.get("heizstab")
    if heizstab is not None:
        try:
            await heizstab.async_shutdown()
        except Exception:
            _LOGGER.exception("EEG Energy Optimizer: error shutting down heizstab")
    # Ambibox: ein laufender Handtest wird beendet, dann die Verbindung
    # geschlossen — sonst lädt oder entlädt das Auto weiter.
    ambibox = data.get("ambibox")
    if ambibox is not None:
        try:
            await ambibox.async_shutdown()
        except Exception:
            _LOGGER.exception("EEG Energy Optimizer: error shutting down ambibox")


async def _nach_offenem_lauf_freigeben(data: dict, executor: Any) -> None:
    """Noch einmal auf den hängenden Guard-Lauf warten, dann erneut freigeben.

    ``_stilllegen`` gab nach ``GUARD_STOPP_WARTEN_S`` auf; der Lauf steckte in
    einem Treiberaufruf, dessen Befehl nach der ersten Freigabe ankommen
    kann. Ist er jetzt durch, nimmt die zweite Freigabe zurück, was er noch
    geschrieben hat. Bekannte Grenze: Hängt er auch nach dem zweiten Warten
    noch, wird trotzdem freigegeben — ein Befehl, der danach ankommt, bleibt
    bis zum Watchdog des Geräts oder zum nächsten Start stehen. Länger zu
    warten hielte das Herunterfahren von Home Assistant auf.
    """
    lock = data.get("guard_lock")
    if lock is not None and lock.locked():
        async def _warten() -> None:
            async with lock:
                pass
        try:
            await asyncio.wait_for(_warten(), timeout=GUARD_STOPP_WARTEN_S)
        except (asyncio.TimeoutError, TimeoutError):
            _LOGGER.warning(
                "EEG Energy Optimizer: Guard-Lauf auch nach weiteren %.0f s nicht "
                "beendet — zweite Freigabe ohne Gewähr", GUARD_STOPP_WARTEN_S,
            )
    try:
        await executor.async_release()
    except Exception:
        _LOGGER.exception("EEG Energy Optimizer: error releasing schedule executor")


async def _stilllegen_und_freigeben(hass: Any, data: dict) -> None:
    """HA fährt herunter: stilllegen, dann freigeben, was wir gesetzt haben.

    Nur bei eigenem Eingriff — im Modus Aus ist bereits freigegeben, und
    ein Stopp-Befehl träfe dann womöglich etwas, das der Nutzer selbst am
    Wechselrichter eingestellt hat. Die Integration bleibt geladen; nach
    dem Neustart stellt der erste Lauf ohnehin einen sauberen Zustand her.
    """
    _LOGGER.info("EEG Energy Optimizer: HA wird gestoppt — Steuerung wird freigegeben")
    await _stilllegen(data)
    await _freigeben(data, nur_bei_eingriff=True)
    # Der laufende Bilanztag wird im Betrieb nur alle paar Minuten gesichert
    # (bilanz.SICHERUNG_S) — beim Herunterfahren den Rest mitnehmen.
    bilanz = data.get("bilanz")
    if bilanz is not None:
        try:
            await bilanz.async_flush(erzwingen=True)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Bilanz beim HA-Stopp nicht gesichert", exc_info=True)


async def async_unload_entry(
    hass: HomeAssistant, entry: ConfigEntry
) -> bool:
    """Unload EEG Energy Optimizer config entry."""
    from homeassistant.components.frontend import async_remove_panel

    async_remove_panel(hass, PANEL_URL_PATH)

    data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    # Zuerst stilllegen: Die Timer werden erst NACH dieser Funktion
    # abgemeldet (async_on_unload), und das Entladen der Plattformen kann
    # dauern. Ein Guard-Lauf in dieser Lücke schriebe nach der Freigabe
    # unten wieder einen Befehl, der dann ohne Steuerung stehen bliebe.
    await _stilllegen(data)
    platforms_loaded = data.get("platforms_loaded", False)

    if platforms_loaded:
        unload_ok = await hass.config_entries.async_unload_platforms(
            entry, PLATFORMS
        )
    else:
        unload_ok = True

    if unload_ok:
        # Offene Einspeise-Sitzung sichern, bevor der Eintrag verschwindet.
        # Ohne das fehlt die letzte angebrochene Entladung in der Tagessumme.
        feedin_stats = data.get("feedin_stats")
        if feedin_stats is not None:
            try:
                await feedin_stats.async_flush()
            except Exception:
                _LOGGER.exception(
                    "EEG Energy Optimizer: error flushing feed-in statistics"
                )
        # Dasselbe für die Energiebilanz: der angebrochene Slot ist sonst weg.
        bilanz = data.get("bilanz")
        if bilanz is not None:
            try:
                await bilanz.async_flush(erzwingen=True)
            except Exception:
                _LOGGER.exception("EEG Energy Optimizer: error flushing bilanz")
        # Und die angebrochene Viertelstunde der Bezugsspitze.
        leistungsspitze = data.get("leistungsspitze")
        if leistungsspitze is not None:
            try:
                await leistungsspitze.async_flush()
            except Exception:
                _LOGGER.exception(
                    "EEG Energy Optimizer: error flushing Leistungsspitze"
                )

    # Freigeben IMMER, auch wenn das Entladen der Plattformen scheiterte:
    # Stillgelegt ist der Eintrag ab oben ohnehin, es steuert ihn also
    # niemand mehr — ein stehengebliebener Befehl liefe unbeaufsichtigt
    # weiter. Der Eintrag bleibt dann passiv (freigegeben, Heizstab 0), bis
    # ein erneutes Laden oder ein Neustart ihn neu aufsetzt.
    await _freigeben(data, nur_bei_eingriff=False)

    # Spitzenkappung: abgeschaltete Verbraucher zurückgeben. Nur hier, nicht
    # beim Herunterfahren von HA — dort bleibt der gemerkte Stand stehen,
    # und nach dem Neustart schaltet die Wache selbst wieder ein, sobald
    # Platz ist.
    spitzenkappung = data.get("spitzenkappung")
    if spitzenkappung is not None:
        try:
            await spitzenkappung.async_shutdown()
        except Exception:
            _LOGGER.exception("EEG Energy Optimizer: error shutting down Spitzenkappung")

    if unload_ok:
        # Close inverter resources (e.g. Fronius pymodbus TCP socket)
        # before dropping the entry. Other inverters use HA-managed
        # services/entities and do not need explicit cleanup.
        inverter = data.get("inverter")
        disconnect = getattr(inverter, "async_disconnect", None)
        if disconnect is not None:
            try:
                await disconnect()
            except Exception:
                _LOGGER.exception(
                    "EEG Energy Optimizer: error disconnecting inverter on unload"
                )
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unload_ok


# ---------------------------------------------------------------------------
# HA-Service für die Pause
# ---------------------------------------------------------------------------
# Als Service, nicht nur als Panel-Knopf: Der eigentliche Gewinn ist, dass
# Automationen ihn auslösen können — "Wallbox steckt an → Pause bis Ladestand
# 80 %" braucht dann keine Hand mehr.

def _override_entry_data(hass: Any, entry_id: str | None) -> dict | None:
    """Daten-Dict des adressierten (oder einzigen) Config-Entries."""
    alle = hass.data.get(DOMAIN, {})
    if entry_id:
        d = alle.get(entry_id)
        return d if isinstance(d, dict) and "override" in d else None
    kandidaten = [d for d in alle.values() if isinstance(d, dict) and "override" in d]
    return kandidaten[0] if len(kandidaten) >= 1 else None


def _register_override_services(hass: Any) -> None:
    """Einmal je HA-Instanz registrieren — mehrere Entries teilen die Services."""
    try:
        import voluptuous as vol
    except ImportError:  # pragma: no cover — Testumgebung
        return
    try:
        # Bis 2.0.3-devfronius.4 gab es einen Service „reserve"; nach einem
        # Reload ohne Neustart hinge er sonst mit totem Handler herum.
        if hass.services.has_service(DOMAIN, "reserve") is True:
            hass.services.async_remove(DOMAIN, "reserve")
        if hass.services.has_service(DOMAIN, "pause") is True:
            return
    except Exception:  # pragma: no cover
        return

    async def _kick(data: dict) -> None:
        # Sofort wirken lassen statt bis zu 30 s zu warten: Der Guard-Lauf
        # gibt beim Eintritt der Pause frei bzw. übernimmt nach dem Aufheben.
        try:
            lauf = data.get("_run_cycle")
            if lauf is not None:
                await lauf()
        except Exception:  # pragma: no cover
            _LOGGER.exception("Override: Sofortlauf fehlgeschlagen")

    async def _svc_pause(call: Any) -> None:
        data = _override_entry_data(hass, call.data.get("entry_id"))
        if data is None:
            _LOGGER.warning("Service pause: kein passender EEG-Optimizer gefunden")
            return
        stunden = call.data.get("stunden")
        bis_soc = call.data.get("bis_soc_pct")
        if stunden is None and bis_soc is None:
            _LOGGER.warning("Service pause: 'stunden' oder 'bis_soc_pct' angeben")
            return
        jetzt = dt_util.now() if dt_util is not None else _now_utc()
        await data["override"].async_pause(
            None if stunden is None else float(stunden),
            jetzt,
            quelle="service",
            bis_soc_pct=None if bis_soc is None else float(bis_soc),
        )
        await _kick(data)

    async def _svc_aufheben(call: Any) -> None:
        data = _override_entry_data(hass, call.data.get("entry_id"))
        if data is None:
            return
        await data["override"].async_aufheben(quelle="service")
        await _kick(data)

    from .override import (
        MAX_PAUSE_SOC_PCT,
        MAX_STUNDEN,
        MIN_PAUSE_SOC_PCT,
        MIN_STUNDEN,
    )

    hass.services.async_register(
        DOMAIN, "pause", _svc_pause,
        schema=vol.Schema({
            vol.Optional("stunden"): vol.All(
                vol.Coerce(float), vol.Range(min=MIN_STUNDEN, max=MAX_STUNDEN)
            ),
            vol.Optional("bis_soc_pct"): vol.All(
                vol.Coerce(float), vol.Range(min=MIN_PAUSE_SOC_PCT, max=MAX_PAUSE_SOC_PCT)
            ),
            vol.Optional("entry_id"): str,
        }),
    )
    hass.services.async_register(
        DOMAIN, "aufheben", _svc_aufheben,
        schema=vol.Schema({vol.Optional("entry_id"): str}),
    )
