"""Zentrale Helfer für das Lesen + Normalisieren von Power-Sensoren (kW).

Eine Quelle der Wahrheit für drei Aufrufer:
  - sensor.PVLeistungSensor / HausverbrauchSensor / etc. (HA-Dashboard)
  - schedule.async_collect_inputs (Messwerte für den ersten Stützpunkt)
  - schedule_executor.ScheduleExecutor (Guard 1/2, Not-Aus)

Damit sehen Dashboard, Fahrplan und Steuerung denselben Wert — kein Drift
durch divergente Lokalkopien.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any

try:  # pragma: no cover - im Test nicht vorhanden
    from homeassistant.util import dt as dt_util
except ImportError:  # pragma: no cover
    dt_util = None  # type: ignore[assignment]

from .const import (
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_CAPACITY_SENSOR,
    CONF_BATTERY_POWER_CHARGE_SENSOR,
    CONF_BATTERY_POWER_DISCHARGE_SENSOR,
    CONF_BATTERY_POWER_SENSOR,
    CONF_BATTERY_POWER_SENSOR_2,
    CONF_GRID_POWER_EXPORT_SENSOR,
    CONF_GRID_POWER_IMPORT_SENSOR,
    CONF_GRID_POWER_SENSOR,
    CONF_HEIZSTAB_ENABLED,
    CONF_INVERTER_TYPE,
    CONF_PV_POWER_SENSOR,
    CONF_PV_POWER_SENSOR_2,
    DOMAIN,
    EMMA_SENSOR_PREFIX,
    INVERTER_SIGN_CONVENTIONS,
    INVERTER_TYPE_HUAWEI,
)
from .ambibox.controller import ambibox_enabled, ambibox_host
from .heizstab.controller import heizstab_host


def resolve_battery_capacity_kwh(hass: Any, config: dict) -> float | None:
    """Nutzbare Batteriekapazität in kWh — Sensor zuerst, dann der Fixwert.

    Reihenfolge: Kapazitäts-Sensor (mit Wh→kWh-Normalisierung) → manuell
    eingetragener Wert → None. Der Sensor gewinnt, weil der Fixwert beim
    Setup oft nur eingetragen wurde, solange der Sensor noch ``unknown``
    war (Huawei meldet die Kapazität erst nach dem ersten Poll) — er bleibt
    danach als veraltete Zahl stehen. Genau daran hat der Fahrplan mit
    10 kWh gerechnet, während die Anlage 15 kWh hatte.
    """
    cap_id = config.get(CONF_BATTERY_CAPACITY_SENSOR, "")
    if cap_id and hass is not None and hasattr(hass, "states"):
        state = hass.states.get(cap_id)
        if state is not None and state.state not in ("unknown", "unavailable", "", None):
            try:
                raw = float(state.state)
            except (ValueError, TypeError):
                raw = None
            if raw is not None:
                unit = ""
                if hasattr(state, "attributes"):
                    unit = state.attributes.get("unit_of_measurement", "") or ""
                # Ohne Einheit entscheidet die Größenordnung: eine Hausbatterie
                # mit über 1000 kWh gibt es nicht, 15000 sind also Wh.
                if unit.lower() in ("wh", "w·h") or (not unit and raw > 1000):
                    return raw / 1000.0
                return raw
    manual = config.get(CONF_BATTERY_CAPACITY_KWH)
    try:
        return float(manual) if manual is not None else None
    except (ValueError, TypeError):
        return None


def resolve_sign(inv_type: str, entity_id: str | None, kind: str) -> int:
    """Effektives Vorzeichen (+1/-1) für einen grid-/battery-Leistungssensor.

    Einzige Anwendungsstelle der Vorzeichen-Konvention — alle Aufrufer
    (Sensoren, Optimizer-Snapshot, Feed-in-Statistik) leiten ihr Vorzeichen
    hierüber ab.

    Basis ist ``INVERTER_SIGN_CONVENTIONS[inv_type][kind]`` (pro Inverter-Typ).
    Sonderfall Huawei-EMMA: Die Einspeiseleistung des EMMA-Energiemanagements
    (entity_id-Präfix ``sensor.emma…``) liefert das Netz-Vorzeichen umgekehrt
    gegenüber der SUN2000-Konvention — NUR für ``grid_sign`` wird das
    Basis-Vorzeichen invertiert. Die EMMA-Batterieleistung folgt der normalen
    SUN2000-Konvention und bleibt unverändert.

    Args:
        inv_type: Konfigurierter Inverter-Typ (CONF_INVERTER_TYPE).
        entity_id: entity_id des konkreten Sensors (kann None/leer sein).
        kind: ``"grid_sign"`` oder ``"battery_sign"``.
    """
    base = INVERTER_SIGN_CONVENTIONS.get(inv_type, {}).get(kind, 1)
    if (
        kind == "grid_sign"
        and inv_type == INVERTER_TYPE_HUAWEI
        and entity_id
        and entity_id.lower().startswith(EMMA_SENSOR_PREFIX)
    ):
        return -base
    return base


def resolve_backfill_signs(config: dict) -> tuple[int, int]:
    """Vorzeichen ``(battery_sign, grid_sign)`` für den Statistik-Backfill.

    Identische Vorzeichen-Logik wie die Live-Pfade (``resolve_sign`` inkl.
    Huawei-EMMA-Erkennung), erweitert um Paar-Konfigurationen: Ein Lade-/
    Entlade- bzw. Export-/Import-Paar wird im Backfill per Konstruktion
    kanonisch kombiniert (``pos − neg``) — dort gilt das Basis-Vorzeichen
    des Inverter-Typs (Identität für Fronius; EMMA liefert keine Paare).

    Historie: Der Backfill nutzte INVERTER_SIGN_CONVENTIONS direkt und
    übersprang damit die EMMA-Inversion — bei EMMA-Anlagen überschrieb er
    so bei jedem HA-Start die Hausverbrauch-Statistik mit falsch (invertiert)
    berechneten Werten. Dieser Helper hält Backfill und Live-Sensoren
    zwangsweise konsistent.
    """
    inv_type = config.get(CONF_INVERTER_TYPE, "")
    signs = INVERTER_SIGN_CONVENTIONS.get(inv_type, {})

    has_battery_pair = bool(
        config.get(CONF_BATTERY_POWER_CHARGE_SENSOR)
        and config.get(CONF_BATTERY_POWER_DISCHARGE_SENSOR)
    )
    has_grid_pair = bool(
        config.get(CONF_GRID_POWER_EXPORT_SENSOR)
        and config.get(CONF_GRID_POWER_IMPORT_SENSOR)
    )

    battery_sign = (
        signs.get("battery_sign", 1)
        if has_battery_pair
        else resolve_sign(
            inv_type, config.get(CONF_BATTERY_POWER_SENSOR, ""), "battery_sign"
        )
    )
    grid_sign = (
        signs.get("grid_sign", 1)
        if has_grid_pair
        else resolve_sign(
            inv_type, config.get(CONF_GRID_POWER_SENSOR, ""), "grid_sign"
        )
    )
    return battery_sign, grid_sign


# Stand der Backfill-Formel. Steigt er, schreibt der nächste Start das ganze
# Rückblickfenster EINMAL neu — sonst füllt der Backfill nur Stunden, die
# noch keine Statistik haben. 2 = Heizstab wird abgezogen (23.09.2026).
# 3 = Einheit aus den Statistik-Metadaten statt aus dem Live-Zustand
# (27.09.2026, siehe ``backfill_faktor_kw``).
# 4 = Statistik ausdrücklich in kW angefordert (28.09.2026) — Stand 3 rechnete
# Leistungsstatistiken in W doppelt um und schrieb 1000-fach zu kleine Werte.
BACKFILL_FORMEL = 4


def backfill_faktor_kw(
    statistik_einheit: str | None, zustand_einheit: str | None
) -> float | None:
    """Umrechnungsfaktor auf kW für eine Quellstatistik des Backfills.

    Der Backfill fordert die Statistik mit ``units={"power": "kW"}`` an:
    Steht in den Metadaten eine Leistungseinheit (W, kW, MW), rechnet
    Home Assistant selbst um, und der Faktor ist 1. Nur eine Einheit, die
    Home Assistant nicht kennt, rechnen wir selbst — dann wie
    ``read_power_kw``. Ohne Metadaten zählt die Einheit des Live-Zustands.
    ``None`` heißt: nicht vorhanden (Sensor ohne Zustand, keine Metadaten),
    ``""`` heißt: ohne Einheit.

    Bis 28.09.2026 galt der Faktor der Metadaten-Einheit auch für
    umgerechnete Werte: Home Assistant liefert Statistiken ohne ``units`` in
    der ANZEIGE-Einheit des Sensors. In Traun speichern die Huawei-Sensoren
    in W und zeigen kW — geliefert wurde kW, der Backfill teilte noch einmal
    durch 1000. Aus 4,2 kW Hausverbrauch wurden 0,004 kW, das Profil lernte
    einen Tagesverbrauch von 0,02 kWh, der Fahrplan plante ohne Haus, und
    der Standardbetrieb der Gewinnkarte blieb flach auf einem Ladestand.

    Bis 27.09.2026 las der Backfill nur den Live-Zustand und nahm ohne ihn kW
    an. In Ansfelden war der zweite Kostal beim HA-Start noch nicht geladen:
    seine W wurden als kW gerechnet. Mittags ergab das Tausende kW (vom
    50-kW-Filter verworfen), in der Dämmerung aber 10–45 W → 10–45 „kW“ —
    45 Stunden mit bis zu 46 kW Hausverbrauch, ein Profil mit 8,5 kW um 19 Uhr
    und ein Plan, der jeden Abend 8 kW Netzbezug vorsah.

    Rückgabe ``None`` = Einheit unbekannt → der Aufrufer bricht ab, statt zu
    raten. Leere Einheit = kW, wie in ``read_power_kw``.
    """
    if statistik_einheit is not None:
        # Exakt, ohne strip/lower: Home Assistant rechnet nur um, wenn die
        # Metadaten-Einheit genau ein Schlüssel seines Konverters ist. „w“
        # oder „ kW“ liefert es unverändert in der gespeicherten Einheit.
        if statistik_einheit in _HA_LEISTUNGSEINHEITEN:
            return 1.0  # Home Assistant hat schon auf kW umgerechnet
        return _UNIT_FACTORS_TO_KW.get(statistik_einheit.strip().lower(), 1.0)
    if zustand_einheit is None:
        return None
    return _UNIT_FACTORS_TO_KW.get(zustand_einheit.strip().lower(), 1.0)


def history_faktor_kw(
    zustand_einheit: str | None, statistik_einheit: str | None
) -> float:
    """Umrechnungsfaktor für die ZUSTANDSHISTORIE (Fallback ohne Statistik).

    Zustände stehen in der Einheit des Zustands, nicht der Statistik — also
    gewinnt hier die Zustandseinheit, die Metadaten sind nur Ersatz.
    """
    einheit = zustand_einheit if zustand_einheit is not None else statistik_einheit
    return _UNIT_FACTORS_TO_KW.get((einheit or "").strip().lower(), 1.0)


def backfill_stunden(
    pv_by_ts: dict[float, float],
    pv2_by_ts: dict[float, float],
    battery_by_ts: dict[float, float],
    grid_by_ts: dict[float, float],
    heizstab_by_ts: dict[float, float],
    *,
    vorhanden: set[float] | frozenset[float] = frozenset(),
    alles_neu: bool = True,
) -> tuple[list[tuple[float, float, float, float]], int]:
    """Stündlicher Hausverbrauch aus den Quellstatistiken, wie der Live-Sensor.

    Rückgabe: ``([(ts, haus, batterie, netz), …], übersprungen > 50 kW)``.

    **Der Heizstab wird abgezogen** — dieselbe Formel wie
    ``compute_house_load_kw``. Bis 23.09.2026 fehlte er hier: Der Live-Sensor
    rechnete richtig, aber jeder Start überschrieb die Stundenwerte des
    Rückblicks mit PV − Batterie − Netz, also MIT Heizstab. In Grünbach stand
    dadurch am 15.09. 13–14 Uhr 4,48 kW Hausverbrauch in der Statistik, der
    Sensor selbst hatte 0,69 kW gemessen; das Profil lernte 23,5 kWh pro Tag
    statt 10–13.

    **Gemessene Stunden bleiben stehen** (``vorhanden``), außer ``alles_neu``
    (einmalig nach einem Formelwechsel, ``BACKFILL_FORMEL``). Eine
    Rekonstruktion aus Stundenmitteln soll keinen Messwert ersetzen — zweimal
    schon (EMMA-Vorzeichen, Heizstab) rechnete der Backfill anders als der
    Sensor, und beide Male machte das Überschreiben aus richtigen Daten
    falsche. Fehlt eine Heizstab-Stunde, zählt sie als 0: vor der Einrichtung
    gab es keinen. ``heizstab_by_ts`` trägt auch das Auto (Ambibox, Laden
    positiv, Rückspeisen negativ) — beides sind Senken bzw. Quellen außerhalb
    des Hauses, der Aufrufer summiert sie.
    """
    stunden: list[tuple[float, float, float, float]] = []
    zu_hoch = 0
    gemeinsam = sorted(set(pv_by_ts) & set(battery_by_ts) & set(grid_by_ts))
    for ts in gemeinsam:
        if not alles_neu and ts in vorhanden:
            continue
        pv = pv_by_ts[ts] + pv2_by_ts.get(ts, 0.0)
        bat = battery_by_ts[ts]
        grid = grid_by_ts[ts]
        haus = max(pv - bat - grid - heizstab_by_ts.get(ts, 0.0), 0.0)
        # Unrealistische Werte (falsche Vorzeichen in Altdaten) verwerfen.
        if haus > 50.0:
            zu_hoch += 1
            continue
        stunden.append((ts, haus, bat, grid))
    return stunden, zu_hoch


# Einheiten, die Home Assistant als Leistung kennt und beim Lesen der
# Statistik selbst umrechnet — die Schlüssel von PowerConverter in
# STATISTIC_UNIT_TO_UNIT_CONVERTER, Groß-/Kleinschreibung wie dort
# („mW“ ist Milliwatt, „MW“ Megawatt).
_HA_LEISTUNGSEINHEITEN = frozenset({"mW", "W", "kW", "MW", "GW", "TW"})

# Bekannte Einheiten-Aliase, alle in der KEY in lowercase. Deckt die in HA-
# Sensoren beobachteten Schreibweisen ab — bewusst defensiv, weil HA-Custom-
# Integrationen selten den `homeassistant.const.UnitOfPower`-Constraint nutzen.
_UNIT_FACTORS_TO_KW: dict[str, float] = {
    # → kW
    "kw": 1.0,
    "kilowatt": 1.0,
    "kilowatts": 1.0,
    # → W
    "w": 0.001,
    "watt": 0.001,
    "watts": 0.001,
    # → MW (selten in PV/Hausanlagen, aber gerne in Industriesensoren)
    "mw": 1000.0,
    "megawatt": 1000.0,
    "megawatts": 1000.0,
}


# Wie alt der Zustand einer Live-Messung höchstens sein darf, bevor er als
# fehlend gilt. Eine hängende Modbus-Verbindung lässt den letzten Wert stehen,
# ohne ``unavailable`` zu melden — Guard 1, Not-Aus und Heizstab regelten dann
# auf einen eingefrorenen Netzzähler. Großzügig statt knapp: Die Quellen
# schreiben unterschiedlich oft (Huawei ~5–30 s, SMA 5 s, Kostal 10 s,
# Fronius-Zähler 1 min, die kombinierten Paar-Sensoren dieser Integration im
# Minutentakt), und ein Koordinator mit ``always_update=False`` schreibt einen
# unveränderten Wert gar nicht neu — nachts steht die Batterie auf 0 W. Ein
# falsch „veralteter“ Batteriesensor nähme dem Executor die Hauslast; fünf
# Minuten eingefroren sind dagegen gut zehn Guard-Läufe, nicht Stunden.
# ``leistungsspitze.HALTEN_MAX_S`` (120 s) ist bewusst knapper: Dort wird
# Energie integriert, jede zu lang gehaltene Sekunde erfindet Bezug.
MESSWERT_MAX_ALTER_S = 300.0


def _jetzt_utc() -> datetime:
    if dt_util is not None:
        jetzt = dt_util.utcnow()
        if isinstance(jetzt, datetime):  # im Test ist dt_util ein Mock
            return jetzt
    return datetime.now(tz=timezone.utc)


def zustand_alter_s(state: Any, jetzt: datetime) -> float | None:
    """Sekunden seit die Quelle den Zustand zuletzt geschrieben hat.

    ``last_reported`` wandert auch bei gleichbleibendem Wert weiter, sobald
    die Quelle neu schreibt — ein stehender Wert ist also gemessen, ein
    eingefrorener nicht. ``last_updated`` ist der Ersatz für ältere HA-
    Versionen. ``None`` = nicht prüfbar (kein Zeitstempel, Test-Mock); das
    gilt als frisch, denn ohne Beleg soll kein Messwert verschwinden.
    """
    zuletzt = getattr(state, "last_reported", None)
    if not isinstance(zuletzt, datetime):
        zuletzt = getattr(state, "last_updated", None)
    if not isinstance(zuletzt, datetime):
        return None
    try:
        return (jetzt - zuletzt).total_seconds()
    except TypeError:  # naiv gegen zonenbehaftet
        return None


def read_power_kw(
    hass: Any,
    entity_id: str,
    *,
    max_alter_s: float | None = None,
    jetzt: datetime | None = None,
) -> float | None:
    """Liest einen Power-Sensor und normalisiert auf kW.

    Returns None für nicht konfigurierte / nicht verfügbare Sensoren —
    NICHT 0.0, weil das Backend zwischen "0 W" und "konnte nicht gelesen
    werden" unterscheidet. Ebenso None für nicht-endliche Werte (``nan``,
    ``inf`` — ``float()`` nimmt beide an, und ein NaN vergiftet jede Summe,
    in die es gerät) und, mit ``max_alter_s``, für einen Zustand, den die
    Quelle länger nicht geschrieben hat.

    Die Altersprüfung ist eine Option, kein Standard: Nennwerte wie die
    Nennladeleistung eines Speichers schreiben manche Integrationen nur alle
    paar Minuten, sie sind trotzdem gültig. Die Live-Pfade unten
    (``compute_*``) prüfen mit ``MESSWERT_MAX_ALTER_S``.

    Einheiten-Erkennung ist case-insensitive und akzeptiert die gängigen
    Aliase (W/Watt/Watts, kW/kilowatt, MW/Megawatt). Eine fehlende oder
    unbekannte Einheit wird konservativ als kW interpretiert (Default-
    Verhalten der HA-Integration vor diesem Refactoring).
    """
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None:
        return None
    raw_state = state.state
    if raw_state in (None, "unknown", "unavailable", ""):
        return None
    try:
        val = float(raw_state)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(val):
        return None
    if max_alter_s is not None:
        alter = zustand_alter_s(state, jetzt if jetzt is not None else _jetzt_utc())
        if alter is not None and alter > max_alter_s:
            return None

    attrs = getattr(state, "attributes", None) or {}
    unit_raw = attrs.get("unit_of_measurement") if hasattr(attrs, "get") else None
    unit = (unit_raw or "").strip().lower()

    factor = _UNIT_FACTORS_TO_KW.get(unit)
    if factor is None:
        # Unbekannt oder leer → Sensor wird so behandelt, als sei er bereits
        # in kW. Das ist die historische Default-Annahme der Integration.
        return val
    return val * factor


def _live_kw(hass: Any, entity_id: str) -> float | None:
    """``read_power_kw`` mit Altersgrenze — NUR für den Netzzähler.

    Ein Netzzähler steht im Betrieb nie minutenlang auf demselben Wert; tut er
    es doch, hängt die Verbindung, und ein eingefrorenes „Einspeisung am
    Limit“ täuscht Guard 1, Not-Aus und Heizstab. PV und Batterie stehen
    dagegen nachts legitim still, und Template-/MQTT-Sensoren schreiben einen
    unveränderten Wert nicht neu — mit derselben Grenze wurde dort der
    Hausverbrauch 0 oder unbekannt (Gegenlesung 28.09.2026).
    """
    return read_power_kw(hass, entity_id, max_alter_s=MESSWERT_MAX_ALTER_S)


def compute_pv_now_kw(hass: Any, config: dict) -> float | None:
    """Live-PV-Leistung in kW — identisch zu sensor.PVLeistungSensor.

    Wendet dieselben zwei Korrekturen an, die das HA-Integration-Dashboard
    verwendet:
      1. Optionalen zweiten PV-Sensor summieren (Multi-Inverter-Setups,
         z.B. SolaX-Generator über Meter 2).
      2. Clipping auf ``>= 0`` — kleine negative Werte aus
         Wandlungsverlusten / Inverter-Eigenverbrauch werden zu 0, statt
         als Phantom-Negativ-Erzeugung ans Backend zu gehen.

    Liefert ``None`` nur dann, wenn weder primärer noch sekundärer
    PV-Sensor lesbar ist — andernfalls wird die jeweilige fehlende Quelle
    als 0 behandelt (Konsistenz mit ``PVLeistungSensor.async_update``).
    """
    pv_id = config.get(CONF_PV_POWER_SENSOR, "")
    pv_2_id = config.get(CONF_PV_POWER_SENSOR_2, "")

    pv_raw = read_power_kw(hass, pv_id) if pv_id else None
    pv_2_raw = read_power_kw(hass, pv_2_id) if pv_2_id else None

    # Beide Quellen unverfügbar → kein Wert (Backend bekommt None, nicht 0)
    if pv_raw is None and pv_2_raw is None:
        return None

    pv_combined = (pv_raw or 0.0) + (pv_2_raw or 0.0)

    return max(pv_combined, 0.0)


def compute_grid_export_kw(hass: Any, config: dict) -> float | None:
    """Live-Netzleistung in kW — identisch zu sensor.NetzleistungSensor.

    Positiv = Einspeisung, negativ = Bezug (Vorzeichen über ``resolve_sign``
    inkl. Huawei-EMMA-Sonderfall). Liefert ``None``, wenn der Netz-Sensor
    nicht lesbar ist. Guard 1 prüft damit, ob die Einspeisung am Limit
    klebt; der Not-Aus erkennt anhaltenden Netzbezug während einer Entladung.
    """
    grid_id = config.get(CONF_GRID_POWER_SENSOR, "")
    grid = _live_kw(hass, grid_id)
    if grid is None:
        return None
    return grid * resolve_sign(config.get(CONF_INVERTER_TYPE, ""), grid_id, "grid_sign")


def compute_battery_now_kw(hass: Any, config: dict) -> float | None:
    """Live-Batterieleistung in kW — positiv = laden, negativ = entladen.

    Gleiche Vorzeichen- und Mehrgeräte-Behandlung wie in
    ``compute_house_load_kw``: roher Wert plus optionale zweite Batterie
    (Huawei Master/Slave), danach ``resolve_sign``. Liefert ``None``, wenn der
    Batterie-Sensor nicht lesbar ist.

    Dieselben Zeilen stehen in ``compute_house_load_kw`` — wer eines ändert,
    ändert beides.
    """
    inv_type = config.get(CONF_INVERTER_TYPE, "")
    bat_id = config.get(CONF_BATTERY_POWER_SENSOR, "")
    bat_2_id = config.get(CONF_BATTERY_POWER_SENSOR_2, "")

    battery_power = read_power_kw(hass, bat_id)
    if battery_power is None:
        return None

    if bat_2_id:
        bat2 = read_power_kw(hass, bat_2_id)
        if bat2 is not None:
            battery_power += bat2

    return battery_power * resolve_sign(inv_type, bat_id, "battery_sign")


def compute_heizstab_kw(hass: Any, config: dict) -> float:
    """Live-Leistung des Heizstabs in kW; 0, wenn keiner konfiguriert ist.

    Quelle ist der ``HeizstabController`` in ``hass.data`` (Modbus-Cache,
    alle 10 s frisch) — nicht ein HA-Sensor, dessen entity_id der Nutzer
    umbenennen kann. Ohne Messwert 0: dann ist der Heizstab aus oder nicht
    erreichbar, und in beiden Fällen zieht er nichts (Watchdog des Ohmpilot).

    Welcher Controller gehört zu ``config``? Bis 2.1.1-dev25 der ERSTE in
    ``hass.data`` — auf einer Instanz mit zwei Config-Entries (Grünbach +
    Testaufbau) zog damit der eine Entry den Heizstab des anderen vom
    Hausverbrauch ab. Zuerst zählt die Objektidentität des Config-Dicts; die
    trägt aber nicht überall: ``schedule.py`` reicht eine Kopie weiter, und
    die Sensoren halten nach einem Hot-Reload das alte Dict. Dann entscheidet
    die Adresse des Ohmpilot — sie ist es, die einen Controller zu einer
    Konfiguration macht (ihre Änderung löst ohnehin einen vollen Reload aus).
    """
    if not config.get(CONF_HEIZSTAB_ENABLED):
        return 0.0
    try:
        eintraege = [
            data for data in (hass.data.get(DOMAIN) or {}).values()
            if isinstance(data, dict)
        ]
        eigener = next((d for d in eintraege if d.get("config") is config), None)
        if eigener is None:
            host = heizstab_host(config)
            eigener = next(
                (
                    d for d in eintraege
                    if d.get("heizstab") is not None
                    and heizstab_host(d.get("config") or {}) == host
                ),
                None,
            )
        if eigener is None:
            return 0.0
        controller = eigener.get("heizstab")
        if controller is None:
            return 0.0
        kw = getattr(controller, "leistung_kw", None)
        kw = float(kw) if kw else 0.0
        return kw if math.isfinite(kw) else 0.0
    except (AttributeError, TypeError):
        return 0.0


def finde_ambibox(hass: Any, config: dict) -> Any:
    """Der Ambibox-Controller dieses Eintrags (über die Config-Identität,
    sonst über den Host) — None ohne Wallbox."""
    if not ambibox_enabled(config):
        return None
    eintraege = [
        data for data in (hass.data.get(DOMAIN) or {}).values()
        if isinstance(data, dict)
    ]
    eigener = next((d for d in eintraege if d.get("config") is config), None)
    if eigener is None:
        host = ambibox_host(config)
        eigener = next(
            (
                d for d in eintraege
                if d.get("ambibox") is not None
                and ambibox_host(d.get("config") or {}) == host
            ),
            None,
        )
    return None if eigener is None else eigener.get("ambibox")


def compute_auto_kw(hass: Any, config: dict) -> float:
    """Leistung am Auto in kW — positiv beim Laden, negativ beim Rückspeisen.

    Gegenstück zu ``compute_heizstab_kw`` für die Ambibox: Das Auto ist kein
    Hausverbrauch. Ein ladendes Auto ist eine Senke wie der Heizstab, ein
    rückspeisendes eine Quelle, die PV − Batterie − Netz sonst als negativen
    Verbrauch zeigt (Ansfelden, 05.11.2026: 4,9 kW Rückspeisung → Hausverbrauch
    auf 0 geklemmt, „Bilanz unvollständig“). Quelle ist der Controller in
    ``hass.data`` (alle 15 s gelesen). Ohne Wallbox, ohne Verbindung oder
    ohne Energiefluss 0 — dann bleibt die Formel die alte.
    """
    if not ambibox_enabled(config):
        return 0.0
    try:
        controller = finde_ambibox(hass, config)
        if controller is None or not controller.verfuegbar:
            return 0.0
        z = controller.zustand
        kw = float(z.leistung_kw) if z.leistung_kw else 0.0
        if not math.isfinite(kw):
            return 0.0
        if z.richtung == "laden":
            return kw
        if z.richtung == "entladen":
            return -kw
        return 0.0
    except (AttributeError, TypeError, ValueError):
        return 0.0


def compute_house_load_kw(hass: Any, config: dict) -> float | None:
    """Live-Hauslast in kW — identisch zu sensor.HausverbrauchSensor.

    Formel: Hausverbrauch = PV − Batterie − Netz − Heizstab − Auto (Auto
    positiv beim Laden, negativ beim Rückspeisen), Vorzeichen über
    ``resolve_sign`` normalisiert (Batterie positiv = laden, Netz positiv =
    Einspeisung), Ergebnis auf ≥ 0 begrenzt. Der Heizstab wird abgezogen,
    weil er kein Hausverbrauch ist, sondern eine gesteuerte Senke: bliebe er
    drin, lernte das Verbrauchsprofil an jedem Sonnentag einen Mittagsverbrauch
    von mehreren Kilowatt, den es gar nicht gibt — und die Entlade-Nachführung
    hielte ihn für Last, die die Batterie decken muss.

    Direkt lesbar im 30-Sekunden-Takt — der Fahrplan braucht die Hauslast als
    Messwert für den ersten Stützpunkt und der Executor für die Nachführung
    der Entladeleistung; der HA-Sensor aktualisiert dafür zu langsam.

    Liefert ``None``, wenn Batterie- oder Netz-Sensor nicht lesbar sind
    (gleiche Semantik wie der Sensor: ohne diese beiden ist die Bilanz nicht
    rechenbar). Ein nicht lesbarer PV-Sensor zählt als 0 kW — der Inverter
    ist nachts schlicht offline.
    """
    inv_type = config.get(CONF_INVERTER_TYPE, "")

    pv_id = config.get(CONF_PV_POWER_SENSOR, "")
    pv_2_id = config.get(CONF_PV_POWER_SENSOR_2, "")
    bat_id = config.get(CONF_BATTERY_POWER_SENSOR, "")
    bat_2_id = config.get(CONF_BATTERY_POWER_SENSOR_2, "")
    grid_id = config.get(CONF_GRID_POWER_SENSOR, "")

    pv_power = read_power_kw(hass, pv_id)
    battery_power = read_power_kw(hass, bat_id)
    grid_power = _live_kw(hass, grid_id)

    # PV-Sensor nachts nicht verfügbar (Inverter offline) → PV = 0 kW
    if pv_power is None:
        pv_power = 0.0
    if battery_power is None or grid_power is None:
        return None

    # Optionaler zweiter PV-Sensor (z. B. SolaX-Generator über Meter 2)
    if pv_2_id:
        pv2 = read_power_kw(hass, pv_2_id)
        if pv2 is not None:
            pv_power += pv2

    # Zweite Batterie (Huawei Master/Slave): roher, vorzeichenbehafteter Wert,
    # exakt wie im HausverbrauchSensor.
    if bat_2_id:
        bat2 = read_power_kw(hass, bat_2_id)
        if bat2 is not None:
            battery_power += bat2

    battery_power *= resolve_sign(inv_type, bat_id, "battery_sign")
    grid_power *= resolve_sign(inv_type, grid_id, "grid_sign")

    haus = pv_power - battery_power - grid_power
    heizstab = compute_heizstab_kw(hass, config)
    if heizstab:
        haus -= heizstab
    haus -= compute_auto_kw(hass, config)
    return max(haus, 0.0)
