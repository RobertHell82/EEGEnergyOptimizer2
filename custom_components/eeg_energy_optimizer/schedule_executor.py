"""Fahrplan-Executor: hält den Fahrplan alle 30 Sekunden gegen die Messwerte.

Der ScheduleRunner (schedule.py) rechnet jede Minute einen Fahrplan über
36 Stunden. Dieser Executor läuft im 30-Sekunden-Timer (__init__.py) und
setzt den laufenden Slot am Wechselrichter durch — er ist der einzige Ort,
der Steuerbefehle schreibt.

Entscheiden und Setzen sind strikt getrennt:

* ``plan_action()`` übersetzt den laufenden Slot treiberneutral in eine
  Absicht (Ladelimit / Entladung / Freigabe) — reine Funktion ohne hass.
* ``ScheduleExecutor.async_guard_cycle()`` legt die Absicht gegen die
  Messwerte (Guard 1, Guard 2, Not-Aus, Totbänder) und schreibt
  ausschließlich über das ``InverterBase``-API.

Gesteuert wird nur ein Treiber mit ``supports_schedule_control=True``
(derzeit alle sechs). Ein Treiber ohne das Flag rechnet und zeigt nur an.

Spitzenkappung (spitzenreserve.py): Nach jedem Lauf, der den
Automatikbetrieb oder ein Ladelimit hinterlässt, prüft
``_spitzenkappung_schritt``, ob der Ladestand in der Spitzenreserve liegt.
Dort deckelt er die Entladeleistung auf den Teil des Verbrauchs über der
Grenze — 0 heißt, die Batterie hält die Reserve, und das Haus bezieht seine
Grundlast aus dem Netz. Vor einer erzwungenen Entladung oder Netzladung wird
der Deckel aufgehoben, jede Freigabe hebt ihn ebenfalls auf.

Heizstab (heizstab/): eine zweite Senke neben der Batterie. Nach jedem
Guard-Lauf bestimmt ``_heizstab_schritt`` den Sollwert des Heizstabs aus der
gemessenen Einspeisung — klebt sie an der Einspeisegrenze, nimmt der
Heizstab den Überschuss in Schritten auf; bei einer Entladung ins Netz, im
Modus Aus und in der Startphase steht er auf 0. Wer bei ungeplantem
Überschuss zuerst an der Reihe ist (Heizstab oder Batterie), sagt die
Aufteilung: Guard 1 wartet auf einen gesättigten
Heizstab, oder der Heizstab wartet auf eine gesättigte Batterie.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .const import (
    CONF_DISCHARGE_POWER_KW,
    CONF_GRID_EXPORT_LIMIT_ENABLED,
    CONF_GRID_EXPORT_LIMIT_KW,
    CONF_INVERTER_AC_LIMIT_KW,
    CONF_PV_PEAK_KWP,
    DEFAULT_DISCHARGE_POWER_KW,
    DEFAULT_GRID_EXPORT_LIMIT_ENABLED,
    DEFAULT_GRID_EXPORT_LIMIT_KW,
    EXECUTOR_CHARGE_DEADBAND_KW,
    EXECUTOR_DISCHARGE_DEADBAND_KW,
    EXECUTOR_TARGET_SOC_DEADBAND_PCT,
    EXECUTOR_WRITE_RETRY_MAX_RUNS,
    GUARD_CHARGE_RELEASE_FACTOR,
    GUARD_CHARGE_STEP_KW,
    GUARD_DISCHARGE_EFFICIENCY,
    GUARD_EMERGENCY_BLOCK_MINUTES,
    GUARD_EMERGENCY_IMPORT_KW,
    GUARD_EMERGENCY_IMPORT_RUNS,
    GUARD_EXPORT_RELEASE_KW,
    GUARD_EXPORT_STICKY_BAND_KW,
    GUARD_WIRKUNG_MAX_NEUVERSUCHE,
    GUARD_WIRKUNG_MIN_ANTEIL,
    GUARD_WIRKUNG_MIN_LUECKE_KW,
    GUARD_WIRKUNG_RUNS,
    GUARD_WIRKUNG_SOC_ABSTAND_PCT,
    HEIZSTAB_BATTERIE_ENTLADUNG_TOLERANZ_KW,
    HEIZSTAB_EINSCHWING_LAEUFE,
    MODE_AUS,
    MODE_EIN,
    NETZLADUNG_ANLAUF_RUNS,
    SCHEDULE_BATTERY_FULL_SOC_PCT,
    SCHEDULE_FAILSAFE_MINUTES,
    STARTUP_GRACE_SECONDS,
)
from .const import (
    CONF_BATTERY_SOC_SENSOR,
    HEIZSTAB_TEILUNG_MAX_ANTEIL,
    HEIZSTAB_TEILUNG_SOC_LEER_PCT,
    HEIZSTAB_TEILUNG_SOC_VOLL_PCT,
)
from .power_readings import (
    compute_battery_now_kw,
    compute_grid_export_kw,
    compute_house_load_kw,
    compute_pv_now_kw,
)
from .schedule import (
    DEFAULT_AC_LIMIT_KW,
    _min_soc_pct,
    _now_local,
    netzladen_netzgrenze_kw,
    slot_for,
    spitzenkappung_batterie_aktiv,
)
from .spitzenreserve import SICHERHEIT_KW, entladedeckel_kw, reserve_zu

_LOGGER = logging.getLogger(__name__)

# Gegenrichtung der Deckel-Wirkungskontrolle (``_deckel_steht``): ab diesem
# geschriebenen Deckel soll die Batterie sichtbar etwas abgeben, und unter
# dieser Entladung gilt sie als stehend.
DECKEL_STEHT_MIN_KW = 0.5
DECKEL_STEHT_MAX_ENTLADUNG_KW = 0.1

# Halten für eine Netzforderung (``_plan_halten``): Der Deckel 0 greift ab
# ``halten_pct + HALTEN_EINTRITT_PCT`` und fällt erst über
# ``halten_pct + HALTEN_HYSTERESE_PCT`` — ganzzahlige Ladestände sollen ihn
# nicht mit jeder Messung schalten.
HALTEN_EINTRITT_PCT = 0.5
HALTEN_HYSTERESE_PCT = 1.5

# LP-Rauschen: |Werte| unterhalb dieser Schwelle gelten als 0.
_EPS_KW = 0.001
# Klartext der Freigabe bei voller Batterie. Der Executor fragt ihn ab
# (``_batterie_gesaettigt``): Nur DIESE Freigabe heißt „die Batterie nimmt
# nichts mehr auf" — die Freigabe für die Entladung fürs Haus heißt es nicht.
RELEASE_GRUND_BATTERIE_VOLL = "Normalbetrieb (Batterie voll)"
# Freigabe statt Zwangsentladung, wenn der Treiber keine kann
# (``InverterBase.supports_forced_discharge``).
RELEASE_GRUND_KEINE_ZWANGSENTLADUNG = "Normalbetrieb (Treiber kann nicht zwangsentladen)"
# Freigabe, weil der Slot den ganzen Überschuss laden will (``_laedt_alles``).
RELEASE_GRUND_ALLES_LADEN = "Normalbetrieb (Plan lädt den ganzen Überschuss)"
# Freigabe, weil der Slot gar keinen PV-Überschuss erwartet
# (``_ohne_ueberschuss``) — ein Ladelimit 0 schützte dort nichts.
RELEASE_GRUND_KEIN_UEBERSCHUSS = "Normalbetrieb (kein PV-Überschuss)"
# Geplante Einspeisung bis hierher gilt als LP-Rauschen, nicht als Absicht.
_ALLES_LADEN_EXPORT_KW = 0.05
# Unter dieser Entladeleistung lohnt keine erzwungene Entladung — die
# gemessene PV deckt die geplante Einspeisung bereits, der Automatikmodus
# speist den Überschuss von selbst ein.
_MIN_DISCHARGE_KW = 0.05
# Geplante Netzladung darunter ist LP-Rauschen — kein Ladebefehl dafür.
_MIN_NETZLADUNG_KW = 0.1
# Geräte-Reserve erst so weit über dem Mindest-Ladestand eine Warnung wert —
# Rundung der Register (Fronius-Skalenfaktor, ganze Prozent bei SolaX).
GERAETE_RESERVE_TOLERANZ_PCT = 0.5

# Fehlgeschlagene Freigaben beim Start, nach denen der Fahrplan trotzdem
# übernimmt (siehe ``_start_release_pending``).
START_RELEASE_MAX_VERSUCHE = 3

# Erzwungene Entladung: Liegt der gemessene Ladestand so weit UNTER dem
# Ziel-SOC des Slots, gibt der Executor frei. Kostal, Sigenergy und SMA
# werten den Ziel-SOC nicht aus, Fronius hält erst bei Ziel − 5 % an; ohne
# frischen Plan („letzter Zustand bleibt") liefe die Entladung bis zum
# Failsafe weiter. Der Abstand, weil der Plan jede Minute neu rechnet und
# das Ziel dabei mit dem Ladestand nachrückt — am Ziel selbst freizugeben,
# schaltete im Minutentakt zwischen Freigabe und Entladung.
EXECUTOR_ZIEL_SOC_UNTERSCHRITTEN_PCT = 2.0


@dataclass
class PlanAction:
    """Treiberneutrale Absicht des laufenden Fahrplan-Slots."""

    kind: str  # "charge_limit" | "discharge" | "grid_charge" | "release"
    # charge_limit: geplante Ladeleistung (Obergrenze, 0 = Laden blockiert);
    # discharge: geplante Netzeinspeisung (grid_p) des Slots;
    # grid_charge: geplante Ladeleistung der Batterie (PV + Netz).
    power_kw: float = 0.0
    # discharge: SOC am ENDE des laufenden Slots (chamo-Batteriebilanz:
    # battery_free[t] = battery_free[t-1] + battery_p[t]·dt — der Wert eines
    # Slots beschreibt den Zustand an seinem Ende).
    target_soc: float | None = None
    slot_t: str | None = None
    # Prognose-Hauslast des Slots — Rückfall für Guard 2, wenn der
    # Hauslast-Messwert nicht lesbar ist.
    consumption_kw: float | None = None
    # Klartext für Statussensor und Aktivitätslog: bei „release", wenn es
    # mehr bedeutet als Normalbetrieb (volle Batterie); sonst der Grund des
    # Slots aus dem Plan (``slot["grund"]``), wo eine Forderung ihn erklärt.
    reason: str | None = None


def _voll_ab(result: dict | None) -> float:
    """Ab welchem geplanten Ladestand „nicht laden" eine Feststellung ist.

    Ohne Ladedeckel ist das ``SCHEDULE_BATTERY_FULL_SOC_PCT`` (99 %) wie
    bisher. Mit Deckel rückt die Schwelle um denselben Abstand unter ihn —
    bei einem Deckel von 90 % also 89 %.
    """
    try:
        deckel = float((result or {}).get("max_soc_pct") or 100.0)
    except (TypeError, ValueError):
        deckel = 100.0
    # Ein unplausibler Wert (Altplan, fremdes Archiv) darf die Schwelle nicht
    # nach oben schieben und damit die Erkennung ausschalten.
    deckel = max(0.0, min(100.0, deckel))
    return deckel - (100.0 - SCHEDULE_BATTERY_FULL_SOC_PCT)


def _laedt_alles(slot: dict, result: dict | None, grid_p: float) -> bool:
    """Plant der Slot, den ganzen Überschuss in die Batterie zu laden?

    Nur dann ist Freigeben dasselbe wie der Plan. Drei Fälle brauchen das
    Ladelimit weiter: geplante Einspeisung (der Plan will einen Teil im
    Netz), geplante Wärme oder Abregelung (der Heizstab bekommt seinen Teil
    nur, wenn die Batterie gedeckelt ist) und ein Ladedeckel unter 100 %
    (der Automatikmodus des Geräts lüde darüber hinaus).
    """
    if grid_p > _ALLES_LADEN_EXPORT_KW:
        return False
    try:
        if float(slot.get("heizstab") or 0.0) > _EPS_KW:
            return False
        if float(slot.get("discard") or 0.0) > _EPS_KW:
            return False
        deckel = float((result or {}).get("max_soc_pct") or 100.0)
    except (TypeError, ValueError):
        return False
    return deckel >= 100.0


def _ohne_ueberschuss(slot: dict, grid_p: float) -> bool:
    """Erwartet der Slot keinen PV-Überschuss, den ein Ladelimit lenken müsste?

    Das Ladelimit 0 eines Slots ohne Laden hält Überschuss für die geplante
    Einspeisung frei. Ohne Überschuss (Nacht, trüber Nachmittag) hält es
    nichts frei, sperrt aber jedes Laden, das ein anderer Regler auslöst —
    eine Anlage mit EMMA, die nachts aus dem Netz laden sollte, endete so
    immer wieder bei „Laden blockiert" (Winterthur, Oktober 2026). Die
    Entladung fürs Haus ist in beiden Fällen dieselbe. Fehlt die PV-Spalte
    (Altplan), bleibt es beim Ladelimit.
    """
    if grid_p > _ALLES_LADEN_EXPORT_KW:
        return False
    try:
        if float(slot.get("heizstab") or 0.0) > _EPS_KW:
            return False
        if float(slot.get("discard") or 0.0) > _EPS_KW:
            return False
        pv = slot.get("PV")
        if pv is None:
            return False
        # Deckt das Auto einen Teil des Hauses (Auto als Batterie), ist
        # ``consumption`` nur der Rest — der Plan gibt dem Auto höchstens,
        # was über PV·η hinausgeht, also bleibt PV·η stehen und PV (DC) läge
        # immer knapp darüber. Überschuss gibt es in so einem Slot keinen.
        if float(slot.get("auto_p") or 0.0) > _EPS_KW:
            return True
        return float(pv) <= float(slot.get("consumption") or 0.0)
    except (TypeError, ValueError):
        return False


def _ziel_soc(slot: dict) -> float | None:
    """Slot-End-SOC als Ziel eines Befehls — None, wenn er nicht endlich ist.

    Ein NaN ginge sonst als ``target_soc`` an den Treiber, und weil
    ``abs(NaN − NaN) < 1`` nie gilt, griffe das SOC-Totband nie: die
    Entladung würde in jedem Guard-Lauf neu geschrieben.
    """
    soc = slot.get("soc")
    if soc is None:
        return None
    try:
        wert = float(soc)
    except (TypeError, ValueError):
        return None
    return wert if math.isfinite(wert) else None


def plan_action(result: dict | None, now: datetime) -> PlanAction | None:
    """Übersetzt den laufenden Slot in eine Absicht. None = kein Slot.

    Vorzeichen wie im Fahrplan (chamo-Konvention): ``battery_p`` positiv =
    entladen, negativ = laden; ``grid_p`` positiv = Einspeisung.
    """
    slot = slot_for((result or {}).get("slots"), now)
    if slot is None:
        return None
    try:
        battery_p = float(slot.get("battery_p") or 0.0)
        grid_p = float(slot.get("grid_p") or 0.0)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(battery_p):
        # NaN fiele durch jeden Vergleich in den Zweig „battery_p ≈ 0" und
        # würde zum Ladelimit 0 — ein kaputter Slot sperrte das Laden für die
        # ganze Viertelstunde. Wie ein unlesbarer Wert: kein Slot.
        return None
    slot_t = slot.get("t")
    consumption = slot.get("consumption")
    # Warum der Plan hier lädt oder Ladung hält (schedule._gruende_eintragen)
    # — für die Statuskarte (``plan_grund``) und das Aktivitätslog. Eine
    # Freigabe behält ihren eigenen Grund: aus ihm wird der Statustext.
    grund = slot.get("grund") or None

    try:
        netzladung = float(slot.get("netzladung") or 0.0)
    except (TypeError, ValueError):
        netzladung = 0.0
    if battery_p < -_EPS_KW and netzladung >= _MIN_NETZLADUNG_KW:
        # „Aus dem Netz laden": Der Slot lädt mehr, als die PV liefert. Der
        # Automatikmodus nähme nur den Überschuss — es braucht einen Ladebefehl
        # mit der ganzen geplanten Ladeleistung, den Rest holt das Gerät aus
        # dem Netz. Nur in Plänen mit Netzladen gibt es die Spalte.
        return PlanAction(
            "grid_charge",
            power_kw=-battery_p,
            target_soc=_ziel_soc(slot),
            slot_t=slot_t,
            consumption_kw=consumption,
            reason=grund,
        )
    if battery_p < -_EPS_KW:
        if _laedt_alles(slot, result, grid_p):
            # Der Slot plant Laden und keine Einspeisung: Alles, was übrig
            # ist, soll in die Batterie. Ein Ladelimit auf die Planleistung
            # schickte jede Sonne über der Prognose ins Netz — Guard 1 hebt
            # nur an der Einspeisegrenze an, und die erreicht ein Herbsttag
            # nie. Der Automatikmodus lädt den ganzen Überschuss von selbst.
            # Winterthur, 09.10.2026: Planwerte von 0–2 kW, je nach Minute,
            # an einem Tag, der gerade zum Vollladen reichte.
            return PlanAction(
                "release",
                slot_t=slot_t,
                consumption_kw=consumption,
                reason=RELEASE_GRUND_ALLES_LADEN,
            )
        # Slot plant Laden → Ladelimit auf die Planleistung. Guard 1 hebt es
        # bei stiller Abregelung an.
        return PlanAction(
            "charge_limit", power_kw=-battery_p, slot_t=slot_t, consumption_kw=consumption,
            reason=grund,
        )
    if battery_p > _EPS_KW and grid_p > _EPS_KW:
        # Slot plant Einspeisung aus der Batterie → erzwungene Entladung.
        return PlanAction(
            "discharge",
            power_kw=grid_p,
            target_soc=_ziel_soc(slot),
            slot_t=slot_t,
            consumption_kw=consumption,
            reason=grund,
        )
    if battery_p > _EPS_KW:
        # Entladung nur für den Hausverbrauch — das erledigt der
        # Wechselrichter im Automatikmodus (maximise_self_consumption) selbst.
        return PlanAction("release", slot_t=slot_t, consumption_kw=consumption)
    # battery_p ≈ 0: kein Laden geplant. Zwei sehr verschiedene Fälle.
    soc = slot.get("soc")
    try:
        soc_val = None if soc is None else float(soc)
    except (TypeError, ValueError):
        soc_val = None
    # Die Schwelle wandert mit dem Ladedeckel: ist er auf 90 gesetzt, plant
    # der Fahrplan nie darüber, und eine feste 99er-Schwelle würde nie mehr
    # greifen — die Anlage stünde dauerhaft unter „Ladelimit 0" statt im
    # Automatikmodus, mit entsprechend vielen Registerschreibvorgängen. Was
    # gleich bleibt, ist der ABSTAND: das letzte Prozent vor „voll".
    if soc_val is not None and soc_val >= _voll_ab(result):
        # Die Batterie ist voll — „nicht laden" ist hier keine Absicht,
        # sondern eine Feststellung. Ein Ladelimit 0 bewirkt nichts (es ist
        # kein Platz) und stünde nur im Weg, sobald wieder Platz entsteht
        # oder die Integration neu startet. Also kein Eingriff.
        return PlanAction(
            "release",
            slot_t=slot_t,
            consumption_kw=consumption,
            reason=RELEASE_GRUND_BATTERIE_VOLL,
        )
    if _ohne_ueberschuss(slot, grid_p):
        return PlanAction(
            "release",
            slot_t=slot_t,
            consumption_kw=consumption,
            reason=RELEASE_GRUND_KEIN_UEBERSCHUSS,
        )
    # Batterie hat Platz: Freigeben wäre falsch — der Automatikmodus würde
    # PV-Überschuss in die Batterie laden, den der Plan einspeisen will
    # (Morgen-Einspeisung entsteht genau hier). Ladelimit 0 blockiert nur das
    # Laden; Entladung für den Hausverbrauch bleibt möglich.
    return PlanAction(
        "charge_limit", power_kw=0.0, slot_t=slot_t, consumption_kw=consumption, reason=grund
    )


class ScheduleExecutor:
    """Setzt den Fahrplan am Wechselrichter durch — Guards, Totbänder, Failsafe.

    Schreibt Limits statt Zustände: Absicherung gegen stehenbleibende Limits
    über async_release() beim Entladen der Integration, beim Wechsel
    Ein → Aus und über den Failsafe (kein brauchbarer Fahrplan seit
    SCHEDULE_FAILSAFE_MINUTES). Nach einem harten Absturz bleibt ein Limit
    bis zum ersten Guard-Lauf nach dem Neustart stehen (Grace Period).
    """

    def __init__(
        self,
        hass: Any,
        entry_id: str,
        config: dict,
        inverter: Any,
        failure_callback: Any = None,
        heizstab: Any = None,
    ) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._config = config
        self._inverter = inverter
        # Heizstab-Controller (heizstab/controller.py) oder None. Der Executor
        # bestimmt seinen Sollwert je Lauf, geschrieben wird dort.
        self._heizstab = heizstab
        # Guard 1 stand zuletzt am Hardware-Maximum des Ladelimits — dann ist
        # die Batterie gesättigt und der Heizstab darf nachrücken (bei
        # Batterie-Vorrang).
        self._ladelimit_am_maximum = False
        # Wie der Heizstab: nach einem Anheben einen Takt Nachführung
        # abwarten, bevor eine Lücke wieder als „zu viel" gilt.
        self._guard_einschwing_laeufe = 0
        # Wird bei Schreibfehlern mit der Aktion ("charge_limit" / "discharge"
        # / "grid_charge" / "release") aufgerufen — Telemetrie-Anbindung aus __init__.py.
        self._failure_callback = failure_callback
        self._created_at = _now_local()

        # Zuletzt geschriebene Werte (Totbänder + Wechsel-Erkennung).
        self._active_kind: str | None = None
        self._written_charge_limit_kw: float | None = None
        self._written_discharge_kw: float | None = None
        self._written_target_soc: float | None = None
        # „Aus dem Netz laden": zuletzt befohlene Ladeleistung (Ziel-SOC teilt
        # sich ``_written_target_soc`` mit der Entladung — es läuft nur eins).
        self._written_grid_charge_kw: float | None = None

        # Spitzenkappung: zuletzt geschriebener Entladedeckel (None = keiner
        # von uns). ``_entladedeckel_offen`` heißt „ob einer steht, ist
        # unbekannt" — nach jedem Start bei einem Treiber mit Deckel: Ein
        # Huawei behält die Number-Entität über einen Absturz hinweg, und die
        # erste Freigabe muss sie dann zurücksetzen. Nicht nur bei
        # eingeschalteter Spitzenkappung: Wer sie ausschaltet, während ein
        # Deckel steht, und dann neu startet, behielt ihn sonst für immer
        # (Anderlik 23.–25.11.2026, Huawei-Deckel 0 nach abgebrochenem Setup).
        self._written_entladedeckel_kw: float | None = None
        self._entladedeckel_offen = bool(
            getattr(inverter, "supports_discharge_limit", False)
        ) if inverter is not None else False
        self._kappung_aktiv = False
        # Auto als Batterie: hat der Deckel-Schritt dieses Laufs die
        # Hausbatterie gegen das Auto gedeckelt? Was der Heizstab in diesem
        # Lauf zusätzlich nahm? Wie lange das Netzladen ohne Deckel gesperrt
        # ist (Läufe)?
        self._auto_deckel_lauf = False
        self._heizstab_zuwachs_kw = 0.0
        self._auto_netz_sperre = 0
        self._auto_netz_angefragt = False
        # Was das Auto unter seinem Mindestladezustand aus dem Netz laden
        # will (kW, aus dem letzten Lauf) — die Netzladung der Hausbatterie
        # macht ihm im nächsten Lauf Platz, bevor es startet.
        self._auto_netz_vorrang_kw = 0.0
        self._deckel_fehlversuche = 0
        self._deckel_warten = 0
        # Für Status und Panel: was die Spitzenkappung in diesem Lauf sah.
        self.spitzenkappung: dict[str, Any] | None = None

        # Fahrplan-Frische (Failsafe).
        self._plan_seen_at: datetime | None = None
        self._failsafe_released = False

        # Schreibbremse: aufeinanderfolgende Fehlschläge und wie viele
        # Läufe der nächste Versuch noch wartet (siehe _write_quittieren).
        self._write_fail_runs = 0
        self._write_retry_wait = 0
        # Welche Absicht zuletzt scheiterte ("charge_limit" / "discharge").
        self._write_fail_kind: str | None = None

        # Guard 3 (Wirkungskontrolle): Läufe, in denen die Batterie deutlich
        # weniger lieferte als befohlen; Neuanfänge im laufenden Slot; und ob
        # wir aufgegeben haben (nur noch Anzeige).
        self._wirkung_runs = 0
        self._wirkung_neuversuche = 0
        self._wirkung_wirkungslos = False
        # Wirkungskontrolle der Netzladung (nur melden, siehe async_guard_cycle).
        self._netzladung_runs = 0
        self._netzladung_wirkungslos = False
        self._netzladung_ziel_erreicht = False
        self._netzladung_ist_kw: float | None = None
        self._netzladung_anlauf = 0  # Läufe seit dem letzten Ladebefehl
        # Wirkungskontrolle des Entladedeckels (nur melden, _deckel_pruefen),
        # in beide Richtungen: „zu_viel" (entlädt über dem Deckel) und
        # „steht" (gibt trotz Deckel nichts, obwohl das Netz über der Grenze
        # liegt).
        self._deckel_runs = 0
        self._deckel_steht_runs = 0
        self._deckel_wirkungslos = False
        self._deckel_richtung: str | None = None
        self._deckel_ist_kw: float | None = None
        # Wie oft ein wirkungsloser Deckel („zu_viel") neu geschrieben wurde.
        self._deckel_neu_geschrieben = 0
        # Ein Entladedeckel im Gerät, den wir nicht geschrieben haben
        # (``_fremddeckel_pruefen``): einmal aufheben versucht, Läufe seither,
        # gemeldeter Wert in W.
        self._fremddeckel_versucht = False
        self._fremddeckel_runs = 0
        self._fremddeckel_w: float | None = None

        # Not-Aus (Guard 2): anhaltender Netzbezug während einer Entladung.
        self._emergency_runs = 0
        self._emergency_blocked_slot: str | None = None
        # Zeitliche Not-Aus-Sperre — greift, wenn beim Zuschlagen kein
        # Fahrplan vorlag und es deshalb keinen Slot zum Anhängen gab.
        self._emergency_blocked_until: datetime | None = None
        self._current_slot_t: str | None = None
        # Der Plan hält die Batterie für eine Netzforderung (``halten_pct``
        # im Slot, ``_plan_halten``) — Hysterese des Entladedeckels 0.
        self._halten_aktiv = False

        self._last_mode: str | None = None
        # Freigabe im Anzeige-Modus nachholen (Limit aus einer Vorsession).
        self._display_release_pending = False
        # Eine FEHLGESCHLAGENE Freigabe. Eigenes Merkmal, weil ``_active_kind``
        # nach einem Fehlschlag ``None`` ist — und ``None`` heißt im Rest der
        # Datei „nie etwas geschrieben“. Ohne dieses Flag könnte kein Gate
        # unterscheiden, ob nichts zurückzunehmen ist oder ob der Versuch
        # misslang, und die Wiederholung unterbliebe (siehe async_release).
        self._release_pending = False
        # Erster Lauf im Modus Ein nach einem Neustart: einmal freigeben,
        # bevor der Plan geschrieben wird. ``_active_kind`` ist nach dem
        # Start ``None`` und weiß nichts von einer Zwangsentladung der
        # Vorsession — bei Huawei liefe sie weiter, denn ein Ladelimit
        # stoppt sie nicht, und ``_apply_charge_limit`` stoppt nur, was es
        # selbst begonnen hat. Das Gegenstück im Modus Aus ist
        # ``_display_release_pending``.
        self._start_release_pending = True
        self._start_release_versuche = 0
        # Entladen / HA-Stopp läuft: kein Guard-Lauf schreibt mehr etwas.
        # ``async_release`` bleibt erlaubt, sie ist genau dafür da.
        self._stillgelegt = False
        # Aktive Pause (Ablaufzeit, ggf. Ziel-Ladestand) — nur für den
        # Statustext; die Wirkung ist dieselbe wie Modus Aus.
        self._pause_bis: datetime | None = None
        self._pause_soc_pct: float | None = None

        # Status für Panel, Statussensor und Aktivitätslog.
        self.last_run_iso: str | None = None
        self.last_action: PlanAction | None = None
        self.last_status: str = "noch kein Lauf"
        self.last_write_ok: bool | None = None
        self.write_failures = 0

    # ------------------------------------------------------------------
    # Öffentliches API
    # ------------------------------------------------------------------
    @property
    def _supported(self) -> bool:
        return self._inverter is not None and bool(
            getattr(self._inverter, "supports_schedule_control", False)
        )

    def stilllegen(self) -> None:
        """Ab sofort schreibt kein Guard-Lauf mehr (Entladen, HA-Stopp).

        Synchron, damit es am Anfang von ``async_unload_entry`` sofort
        greift — ein Timer-Lauf, der während des Entladens noch feuert,
        darf nach der Freigabe keinen neuen Befehl setzen.
        """
        self._stillgelegt = True
        if self._heizstab is not None:
            self._heizstab.stilllegen()

    @property
    def stillgelegt(self) -> bool:
        return self._stillgelegt

    def nach_fremdeingriff(self) -> None:
        """Jemand hat am Executor vorbei direkt am Treiber geschrieben.

        Die Diagnose (``diagnose.py``) setzt Ladelimit, Entladung, Deckel und
        Netzladung selbst. Danach stimmt nichts von dem, was der Executor zu
        wissen glaubt — also alles als unbekannt markieren, damit die nächste
        Freigabe auch einen Deckel aufhebt, den er nie geschrieben hat.
        """
        self._written_charge_limit_kw = None
        self._written_discharge_kw = None
        self._written_grid_charge_kw = None
        self._written_target_soc = None
        self._written_entladedeckel_kw = None
        self._entladedeckel_offen = bool(
            getattr(self._inverter, "supports_discharge_limit", False)
        )
        self._deckel_warten = 0
        self._active_kind = None
        self._release_pending = True
        self._wirkung_zuruecksetzen()
        self._deckel_zuruecksetzen()

    def _stillgelegt_abbruch(self) -> bool:
        """Wurde während dieses Laufs stillgelegt? Dann nichts mehr schreiben.

        ``async_guard_cycle`` prüft ``_stillgelegt`` nur am Anfang. Ein Lauf,
        der schon im ersten Treiberaufruf wartet (Sigenergy-Schritte bis
        60 s, ``_stilllegen`` wartet nur 20 s), überholte sonst die
        Freigabe beim Entladen: Danach rief er noch etwa
        ``_spitzenkappung_schritt`` → ``async_set_discharge_limit`` und
        schaltete Remote EMS wieder ein — und niemand gab mehr frei. Deshalb
        vor jedem weiteren Schreibbefehl erneut fragen. Stopps und Freigaben
        brauchen das nicht, sie sind genau das, was das Entladen will.
        """
        if self._stillgelegt:
            self.last_status = "Integration wird gestoppt — keine Steuerbefehle"
            return True
        return False

    def _batterie_gesperrt(self) -> bool:
        """Steht die Batterie gerade geräteseitig (Kostal-Rückfall)?

        Der Kostal-Treiber meldet ``batterie_gesperrt``, solange die Batterie
        nach einem 1034-Sollwert bis zum Watchdog-Rückfall steht. Dann gibt
        sie nichts für Spitzen her, egal was der Deckel sagt. ``is True``
        statt Wahrheitswert: Ein Treiber ohne das Merkmal (oder ein Mock)
        darf nicht als gesperrt gelten.
        """
        return getattr(self._inverter, "batterie_gesperrt", False) is True

    @property
    def hat_eingriff(self) -> bool:
        """Steht (vermutlich) ein Befehl von uns im Gerät?

        Auch eine fehlgeschlagene Freigabe und die noch ausstehenden
        Freigaben nach dem Start zählen: in diesen Fällen ist unbekannt, ob
        etwas steht, und Freigeben ist die sichere Seite.
        """
        return (
            self._active_kind not in (None, "release")
            or self._release_pending
            or self._start_release_pending
            or self._display_release_pending
            or self._written_entladedeckel_kw is not None
            or self._entladedeckel_offen
        )

    def update_config(self, config: dict) -> None:
        """Hot-Reload: neue Config übernehmen, Zustand behalten.

        Totbänder, Grace Period, Not-Aus-Sperre und die zuletzt geschriebenen
        Werte überleben eine reine Einstellungs-Änderung — nur die Config-
        Referenz wird getauscht (der Executor liest sie bei jedem Zugriff).
        """
        self._config = config

    def _notify_failure(self, action: str) -> None:
        """Schreibfehler an die Telemetrie melden (fail-safe, nie werfend).

        Der Grund kommt vom Treiber (``last_write_error``), der ihn dort
        setzt, wo er entsteht. Ohne ihn stand in der Telemetrie monatelang
        nur ``{"action": "discharge"}`` — dass etwas nicht ging, aber nie
        was. Ein Treiber ohne diese Angabe meldet ``None``, das ist kein
        Fehler, nur weniger Information.
        """
        if self._failure_callback is None:
            return
        grund = getattr(self._inverter, "last_write_error", None)
        try:
            self._failure_callback(action, grund)
        except Exception:  # pragma: no cover — defensiv
            _LOGGER.exception("Executor: failure_callback fehlgeschlagen")

    # ------------------------------------------------------------------
    # Schreibbremse
    # ------------------------------------------------------------------
    def _bremse_greift(self, kind: str) -> bool:
        """Soll dieser Lauf das Schreiben überspringen?

        Nach einem Fehlschlag bleibt in ``_written_*`` der zuletzt
        BESTÄTIGTE Wert stehen, während der Sollwert weiterwandert — ab dann
        liegt die Differenz dauerhaft über dem Totband und jeder Guard-Lauf
        schreibt erneut. In Grünbach wurden aus einem vom Wechselrichter
        abgelehnten Registerwert so 1258 Fehlversuche an einem Tag
        (21.09.2026), das Log war unlesbar und das Gerät unter Dauerbeschuss.

        Gebremst wird nur die Absicht, die zuletzt gescheitert IST. Eine
        andere Art des Eingriffs beschreibt eine andere Lage und wird sofort
        versucht. Die Unterscheidung darf dabei nicht über ``_active_kind``
        laufen: Der steht nach einem Fehlschlag auf ``None``, womit jeder
        Folgelauf wie ein Zustandswechsel aussähe und die Bremse genau im
        Dauerfehler — ihrem einzigen Anwendungsfall — nie griffe.
        """
        if self._write_fail_kind != kind or self._write_retry_wait <= 0:
            return False
        self._write_retry_wait -= 1
        return True

    def _write_quittieren(self, ok: bool, kind: str) -> None:
        """Erfolg oder Fehlschlag verbuchen und den Abstand fortschreiben.

        Verdopplung statt fester Wartezeit: Ein einmaliger Modbus-Hänger
        soll im nächsten Lauf (30 s) wieder versucht werden, ein dauerhaft
        abgelehnter Wert höchstens alle EXECUTOR_WRITE_RETRY_MAX_RUNS Läufe.
        """
        if ok:
            self._write_fail_runs = 0
            self._write_retry_wait = 0
            self._write_fail_kind = None
            return
        self._write_fail_runs = (
            self._write_fail_runs + 1 if self._write_fail_kind == kind else 1
        )
        self._write_fail_kind = kind
        self._write_retry_wait = min(
            2 ** (self._write_fail_runs - 1), EXECUTOR_WRITE_RETRY_MAX_RUNS
        )

    # ------------------------------------------------------------------
    # Guard 3 — Wirkungskontrolle
    # ------------------------------------------------------------------
    def _wirkung_soll_ist(self) -> tuple[float, float] | None:
        """Befohlene und tatsächlich erbrachte Leistung; None = unprüfbar.

        Was gemessen werden muss, hängt davon ab, wie der Treiber den Befehl
        entgegennimmt: Ein Treiber mit Netz-Sollwert (SMA) bekommt die
        geplante EINSPEISUNG und legt die Hauslast selbst drauf — prüfbar ist
        dort der Netzzähler. Alle anderen bekommen die Batterieleistung, und
        genau die ist zu messen.
        """
        soll = self._written_discharge_kw
        if soll is None or soll <= GUARD_WIRKUNG_MIN_LUECKE_KW:
            # Unter der Mindestlücke kann die Prüfung nie anschlagen —
            # dann auch nicht zählen.
            return None
        if bool(getattr(self._inverter, "discharge_is_grid_setpoint", False)):
            ist = compute_grid_export_kw(self._hass, self._config)
        else:
            batt = compute_battery_now_kw(self._hass, self._config)
            # Positiv = Laden. Für die Wirkung zählt nur die Entladerichtung.
            ist = None if batt is None else max(-batt, 0.0)
        if ist is None:
            return None
        return soll, ist

    def _wirkung_erfuellt(self, soll: float, ist: float) -> bool:
        """Liefert das Gerät genug, um den Befehl als wirksam zu werten?

        Beide Schwellen müssen gerissen sein. Der Anteil allein schlüge bei
        kleinen Sollwerten auf Messrauschen an, die absolute Lücke allein bei
        großen Sollwerten nie.
        """
        if ist >= soll * GUARD_WIRKUNG_MIN_ANTEIL:
            return True
        return (soll - ist) < GUARD_WIRKUNG_MIN_LUECKE_KW

    def _wirkung_am_ziel(self) -> bool:
        """Ist der Ziel-Ladestand erreicht? Dann DARF nichts mehr kommen.

        Ohne diese Ausnahme meldete Guard 3 jede sauber zu Ende gelaufene
        Entladung als wirkungslos — der Befehl steht dann noch, die Batterie
        ist aber am Boden angekommen.
        """
        ziel = self._written_target_soc
        if ziel is None:
            return False
        soc = self._batterie_soc_pct()
        return soc is not None and soc <= ziel + GUARD_WIRKUNG_SOC_ABSTAND_PCT

    def _netzladung_pruefen(self) -> None:
        """Kommt die befohlene Netzladung in der Batterie an? Nur zum Melden."""
        if self._active_kind != "grid_charge":
            self._netzladung_runs = 0
            self._netzladung_wirkungslos = False
            self._netzladung_ziel_erreicht = False
            return
        soll = float(self._written_grid_charge_kw or 0.0)
        ist = compute_battery_now_kw(self._hass, self._config)
        ziel = self._written_target_soc
        soc = self._batterie_soc_pct()
        am_ziel = (
            ziel is not None and soc is not None
            and soc >= ziel - GUARD_WIRKUNG_SOC_ABSTAND_PCT
        )
        # Hat der Treiber die Netzladung selbst angehalten, weil das Ziel
        # erreicht ist (Kostal: ``netzladung_am_ziel``), steht der Befehl
        # bei uns noch, die Batterie lädt aber zu Recht nicht mehr. Der
        # SOC-Vergleich oben fängt das nicht immer: Der Treiber hält mit
        # eigener Hysterese an, und der Sensor kann einen Punkt nachhinken.
        am_ziel = am_ziel or getattr(self._inverter, "netzladung_am_ziel", False) is True
        # Victron, SolaX, SMA, Fronius und Sigenergy geben am Ziel selbst
        # frei; der Befehl steht bei uns weiter, und sinkt der Ladestand
        # danach, sah es aus wie eine wirkungslose Netzladung (Review
        # 06.11.2026). Einmal am Ziel gilt für diesen Befehl als erfüllt.
        if am_ziel:
            self._netzladung_ziel_erreicht = True
        am_ziel = am_ziel or getattr(self, "_netzladung_ziel_erreicht", False)
        # Nach jedem Ladebefehl braucht das Gerät Zeit, bis die Leistung in
        # der Batterie ankommt (``NETZLADUNG_ANLAUF_RUNS``).
        self._netzladung_anlauf = getattr(self, "_netzladung_anlauf", 0) + 1
        if self._netzladung_anlauf <= NETZLADUNG_ANLAUF_RUNS:
            self._netzladung_runs = 0
            return
        if soll < 0.5 or ist is None or am_ziel or self._wirkung_erfuellt(soll, max(0.0, ist)):
            self._netzladung_runs = 0
            self._netzladung_wirkungslos = False
            return
        self._netzladung_runs += 1
        if self._netzladung_runs >= GUARD_WIRKUNG_RUNS and not self._netzladung_wirkungslos:
            _LOGGER.warning(
                "Executor: Netzladung wirkungslos — befohlen %.2f kW, gemessen %.2f kW "
                "über %d Läufe", soll, ist, self._netzladung_runs,
            )
            self._netzladung_wirkungslos = True
            self._netzladung_ist_kw = round(float(ist), 2)

    def _deckel_pruefen(self) -> None:
        """Hält der Entladedeckel? Nur zum Melden, wie ``_netzladung_pruefen``.

        Ein „True" des Treibers heißt nur, dass das Gerät den Wert
        angenommen hat. Ob es die Batterie danach wirklich drosselt, sieht nur
        die Messung — und genau das ist bei den meisten Treibern am Gerät noch
        unbelegt (Kostal 1040, Sigenergy im Eigenverbrauch, Victron über die
        Wechselrichterleistung). Ohne diese Prüfung fiele ein wirkungsloser
        Deckel erst auf, wenn die Monatsspitze schon da ist (peak_exceeded).
        Wirkungslos heißt: mehr als ``GUARD_WIRKUNG_MIN_LUECKE_KW`` UND mehr
        als das Anderthalbfache über dem Deckel, ``GUARD_WIRKUNG_RUNS`` Läufe
        lang — beide Schwellen, damit weder Messrauschen beim Halten (0 kW)
        noch eine knappe Regelung bei großem Deckel anschlagen.

        Die Gegenrichtung (``_deckel_steht``): Ein Gerät, das jeden Deckel
        als „halten" liest, fällt hier nie auf — es entlädt ja nicht zu viel.
        Teuer wird es trotzdem: Die Spitze, die die Batterie decken sollte,
        kommt aus dem Netz.
        """
        deckel = self._written_entladedeckel_kw
        if deckel is None or self._active_kind not in ("release", "charge_limit"):
            self._deckel_zuruecksetzen()
            return
        batterie = compute_battery_now_kw(self._hass, self._config)
        if batterie is None:
            return
        entladung = max(0.0, -float(batterie))
        if self._deckel_steht(deckel, entladung):
            return
        if entladung <= deckel + GUARD_WIRKUNG_MIN_LUECKE_KW or entladung <= deckel * 1.5:
            self._deckel_runs = 0
            # Der Deckel hält (wieder): Ein späterer Verlust darf erneut
            # geheilt werden — die Reserve kann tagelang stehen.
            self._deckel_neu_geschrieben = 0
            if self._deckel_richtung == "zu_viel":
                self._deckel_wirkungslos = False
                self._deckel_richtung = None
            return
        self._deckel_runs += 1
        # Neu schreiben, nicht nur melden: Was am Gerät steht, kann ein
        # anderer Wert sein als der, den der Executor für geschrieben hält
        # (ein verlorener Schreibvorgang, ein Gerät, das zurücksetzt) — im
        # Totband schriebe er ihn sonst nie neu. Je ``GUARD_WIRKUNG_RUNS``
        # Läufe einmal, höchstens ``GUARD_WIRKUNG_MAX_NEUVERSUCHE``-mal, dann
        # bleibt es bei der Meldung (ein Gerät, das den Deckel nie hält).
        if (
            self._deckel_runs % GUARD_WIRKUNG_RUNS == 0
            and self._deckel_neu_geschrieben < GUARD_WIRKUNG_MAX_NEUVERSUCHE
        ):
            self._deckel_neu_geschrieben += 1
            self._entladedeckel_offen = True
            _LOGGER.warning(
                "Executor: Entladedeckel %.2f kW wirkt nicht (%.2f kW Entladung) "
                "— wird neu geschrieben", deckel, entladung,
            )
        # Nach der Richtung fragen, nicht nach dem Flag: Stand der Befund
        # schon auf „steht", gilt jetzt das Gegenteil — sonst bliebe die
        # alte Richtung (und ihre Telemetrie-Kennung) stehen.
        if self._deckel_runs >= GUARD_WIRKUNG_RUNS and self._deckel_richtung != "zu_viel":
            _LOGGER.warning(
                "Executor: Entladedeckel wirkungslos — gedeckelt %.2f kW, gemessen "
                "%.2f kW Entladung über %d Läufe", deckel, entladung, self._deckel_runs,
            )
            self._deckel_wirkungslos = True
            self._deckel_richtung = "zu_viel"
            self._deckel_ist_kw = round(entladung, 2)

    def _deckel_steht(self, deckel: float, entladung: float) -> bool:
        """Gibt die Batterie trotz Deckel nichts her? Zählt mit; True = Befund.

        Alle Bedingungen zusammen, ``GUARD_WIRKUNG_RUNS`` Läufe lang: ein
        Deckel ab ``DECKEL_STEHT_MIN_KW`` (darunter ist Halten gemeint oder
        Rauschen), ein Netzbezug über der Grenze der Spitzenkappung (sonst
        muss die Batterie nichts decken), weniger als
        ``DECKEL_STEHT_MAX_ENTLADUNG_KW`` aus der Batterie und ein Ladestand
        über dem Mindest-Ladestand (``basis_pct``; dort hält sie zu Recht,
        auch gegen Spitzen). Die Schwelle ``basis + reserve`` selbst taugt
        nicht als Bedingung: Ein Deckel über 0 steht überhaupt nur, solange
        der Ladestand IN der Reserve liegt (``entladedeckel_kw``). Nicht
        während ``batterie_gesperrt`` (Kostal bis zum Watchdog-Rückfall) —
        dort steht sie bekannt und aus einem anderen Grund.

        Ein geräteeigener Mindest-Ladestand über ``basis + 1`` (Backup-SOC am
        Wechselrichter höher als der Mindest-Ladestand der Integration) meldet
        hier ebenfalls „steht" — gewollt: Die Batterie hält dann an einem
        Boden, den der Plan nicht kennt, und genau diesen Konfigurations-
        widerspruch soll die Meldung zeigen.

        Wechselt der Befund die Richtung (erst „zu_viel", dann „steht" oder
        umgekehrt), werden Flag und Richtung umgestellt; gemeldet wird die
        neue Richtung unter ihrer eigenen Kennung.
        """
        info = self.spitzenkappung or {}
        grenze = info.get("grenze_kw")
        basis = info.get("basis_pct")
        export = compute_grid_export_kw(self._hass, self._config)
        soc = self._batterie_soc_pct()
        steht = (
            deckel >= DECKEL_STEHT_MIN_KW
            and not self._batterie_gesperrt()
            and isinstance(grenze, (int, float))
            and isinstance(basis, (int, float))
            and export is not None
            and -export > float(grenze)
            and entladung < DECKEL_STEHT_MAX_ENTLADUNG_KW
            and soc is not None
            and soc > float(basis) + GUARD_WIRKUNG_SOC_ABSTAND_PCT
        )
        if not steht:
            self._deckel_steht_runs = 0
            if self._deckel_richtung == "steht":
                self._deckel_wirkungslos = False
                self._deckel_richtung = None
            return False
        self._deckel_runs = 0
        self._deckel_steht_runs += 1
        if self._deckel_steht_runs >= GUARD_WIRKUNG_RUNS and self._deckel_richtung != "steht":
            _LOGGER.warning(
                "Executor: Entladedeckel wirkungslos — %.2f kW erlaubt, Netzbezug "
                "%.2f kW über %.2f kW, die Batterie gibt %.2f kW über %d Läufe",
                deckel, -export, float(grenze), entladung, self._deckel_steht_runs,
            )
            self._deckel_wirkungslos = True
            self._deckel_richtung = "steht"
            self._deckel_ist_kw = round(entladung, 2)
        return True

    def _deckel_zuruecksetzen(self) -> None:
        """Wirkungskontrolle des Deckels zurück auf null (kein Deckel mehr)."""
        self._deckel_runs = 0
        self._deckel_neu_geschrieben = 0
        self._deckel_steht_runs = 0
        self._deckel_wirkungslos = False
        self._deckel_richtung = None
        self._deckel_ist_kw = None

    def _wirkung_zuruecksetzen(self) -> None:
        """Zähler von Guard 3 zurückstellen (Slotwechsel, Ende der Entladung)."""
        self._wirkung_runs = 0
        self._wirkung_neuversuche = 0
        self._wirkung_wirkungslos = False
        # Wirkungskontrolle der Netzladung (nur melden, siehe async_guard_cycle).
        self._netzladung_runs = 0
        self._netzladung_wirkungslos = False
        self._netzladung_ist_kw: float | None = None
        # Wirkungskontrolle des Entladedeckels (nur melden, _deckel_pruefen).
        self._deckel_zuruecksetzen()

    async def async_release(self, deckel_aufheben: bool = True) -> bool:
        """Wechselrichter freigeben: erzwungene Modi stoppen, Automatik läuft.

        ``deckel_aufheben=False`` nur aus dem Guard-Lauf, wenn der Schritt der
        Spitzenkappung im selben Lauf folgt: Er setzt den Deckel neu oder hebt
        ihn selbst auf. Aufheben und gleich danach wieder deckeln schrieb
        dasselbe Register zweimal in einer Sekunde — die SolaX behielt den
        ERSTEN Wert (30 A), der Executor hielt 0 für geschrieben, und die
        Batterie entlud zwei Stunden lang 2,6 kW in der Reserve, bis unter den
        Mindest-Ladestand (Werenka 10.11.2026, 12:25:49 UTC).

        Bei Huawei stellt ``async_stop_forcible`` das Ladelimit auf das
        Maximum der Number-Entität zurück — also auf den anlagenspezifischen
        Standardwert. Freigeben heißt damit: kein Eingriff mehr.

        Der Zustand wird nur bei Erfolg auf ``release`` gesetzt. Nach einem
        Fehlschlag steht im Gerät weiter unser letztes Limit; würde der
        Executor sich trotzdem als freigegeben merken, stiege
        ``_apply_release`` künftig früh aus und die Batterie bliebe dauerhaft
        blockiert.

        Der Fehlschlag wird zusätzlich in ``_release_pending`` festgehalten.
        ``_active_kind`` allein reicht dafür nicht: es steht danach auf
        ``None``, und genau dieser Wert bedeutet überall sonst „nie etwas
        geschrieben". Die Gates im Guard-Lauf konnten den Fehlschlag deshalb
        nicht von einem unbeschriebenen Gerät unterscheiden und haben die
        Freigabe nie wiederholt — auf den drei Pfaden, die keinen Fahrplan
        haben, der sie ohnehin neu setzt (Moduswechsel/Pause, Failsafe,
        Not-Aus). ``last_write_ok`` wird hier mitgeführt, sonst trägt die
        Statuskarte nach einer misslungenen Freigabe weiter das ``True`` des
        letzten erfolgreichen Schreibvorgangs und meldet den Fehler nie.
        """
        if not self._supported:
            return True
        ok = await self._inverter.async_stop_forcible()
        # Fronius und SMA vergessen den Deckel beim Stopp, Huawei nicht (die
        # Number-Entität bleibt). Also danach eigens aufheben. Scheitert das,
        # bleibt ``_entladedeckel_offen`` stehen — Aus, Freigabe und der
        # nächste Schritt versuchen es gebremst erneut. Die Freigabe selbst
        # gilt trotzdem: Ein Stopp, der durchging, wird nicht wiederholt.
        self._deckel_nach_stopp(ok)
        # Ungebremst: Die Freigabe ist auch der Weg beim Entladen der
        # Integration — eine Wartezeit aus einem früheren Fehlschlag darf
        # einen Huawei-Deckel dort nicht über das Entladen retten. Scheitert
        # der Stopp, folgt kein Schritt der Spitzenkappung — dann hier.
        if deckel_aufheben or not ok:
            await self._entladedeckel_aufheben(bremse=False)
        self._kappung_aktiv = False
        if deckel_aufheben or not ok:
            # Der Deckel ist weg (oder soll es sein) — der Guard-Lauf mit
            # ``deckel_folgt`` entscheidet im selben Lauf neu.
            self._halten_aktiv = False
        self.spitzenkappung = None
        # Ohne Deckel gibt es nichts mehr zu melden. Failsafe, Not-Aus und
        # Modus Aus kehren vor ``_deckel_pruefen`` zurück — ohne das hier
        # stünde ein „wirkungslos" sonst weiter im Status und in der
        # Telemetrie, obwohl der Deckel längst weg ist.
        self._deckel_zuruecksetzen()
        self._written_charge_limit_kw = None
        self._written_discharge_kw = None
        self._written_grid_charge_kw = None
        self._written_target_soc = None
        self.last_write_ok = ok
        self._release_pending = not ok
        if ok:
            self._active_kind = "release"
        else:
            self._active_kind = None
            self.write_failures += 1
            self._notify_failure("release")
            _LOGGER.warning("Executor: Freigabe (stop_forcible) fehlgeschlagen")
        return ok

    async def async_guard_cycle(
        self,
        schedule_state: dict | None,
        mode: str,
        now: datetime | None = None,
        pause_bis: datetime | None = None,
        pause_soc_pct: float | None = None,
    ) -> None:
        """Ein Guard-Lauf: Absicht bestimmen, gegen Messwerte halten, setzen.

        ``schedule_state`` ist das ``ScheduleRunner.to_dict()``-Payload,
        ``mode`` der Wert des Optimizer-Selects (nur MODE_EIN schreibt).
        ``now`` ist injizierbar für Tests.

        Der Heizstab kommt nach dem Wechselrichter dran — in jedem Fall, auch
        wenn der Lauf früh aussteigt (Treiber nicht steuerbar, Startphase,
        Failsafe): sein Sollwert muss dann 0 werden, sonst stünde er bis zum
        Watchdog des Ohmpilot mit dem letzten Wert da.
        """
        now = now or _now_local()
        if self._stillgelegt:
            self.last_status = "Integration wird gestoppt — keine Steuerbefehle"
            return
        self._auto_deckel_lauf = False
        self._heizstab_zuwachs_kw = 0.0
        if self._heizstab is not None:
            # Hysteresen fortschreiben, BEVOR die Absicht übersetzt wird —
            # unter der Mindesttemperatur wird eine Entladung unterdrückt.
            self._heizstab.pruefe_temperaturen()
        try:
            await self._guard_cycle_wechselrichter(
                schedule_state, mode, now, pause_bis, pause_soc_pct
            )
        finally:
            await self._heizstab_schritt(mode, now, pause_bis, schedule_state)
            await self._auto_schritt(mode, now, pause_bis, schedule_state)

    async def _guard_cycle_wechselrichter(
        self,
        schedule_state: dict | None,
        mode: str,
        now: datetime,
        pause_bis: datetime | None,
        pause_soc_pct: float | None,
    ) -> None:
        """Der Wechselrichter-Teil des Guard-Laufs (siehe async_guard_cycle)."""
        self.last_run_iso = now.isoformat()

        # Eine Pause ist ein Aus mit Ablaufzeit: dieselbe Freigabe beim
        # Eintritt, derselbe Verzicht auf Schreibbefehle — nur der Status
        # sagt, wann es weitergeht. Der Modus-Wechsel unten sieht deshalb
        # einfach "Aus" und macht das Richtige.
        self._pause_bis = pause_bis
        self._pause_soc_pct = pause_soc_pct if pause_bis is not None else None
        if pause_bis is not None:
            mode = MODE_AUS

        if not self._supported:
            self.last_status = "Treiber wird nicht gesteuert — Plan nur Anzeige"
            return

        # Wechsel Ein → Test/Aus: einmalig freigeben, sonst bleibt das letzte
        # Ladelimit im Wechselrichter stehen.
        if self._last_mode == MODE_EIN and mode != MODE_EIN:
            _LOGGER.info(
                "Executor: Modus %s → %s — Freigabe angefordert",
                self._last_mode, mode,
            )
            self._release_pending = True
        elif self._last_mode is None and mode != MODE_EIN:
            # Erster Lauf nach einem Neustart, und wir steuern nicht. Ein in
            # der Vorsession geschriebenes Limit steht dann weiter im Gerät —
            # im Anzeige-Modus würde es NIE zurückgenommen (der Lauf steigt
            # unten aus, bevor geschrieben wird). Nachgeholt wird die Freigabe
            # erst nach Startphase und Verfügbarkeitsprüfung, siehe unten.
            self._display_release_pending = True
        if self._last_mode is None and mode != MODE_EIN:
            # Die Startfreigabe übernimmt dann der Pfad des Modus Aus.
            self._start_release_pending = False
        self._last_mode = mode

        # Fahrplan-Frische und Absicht (auch im Test-Modus, für die Anzeige).
        fresh = self._plan_is_fresh(schedule_state, now)
        if fresh:
            self._plan_seen_at = now
            self._failsafe_released = False
            action = plan_action(schedule_state, now)
        else:
            action = None
        if (
            action is not None
            and action.kind == "discharge"
            and self._heizstab is not None
            and self._heizstab.komfort_aus_netz
        ):
            # Unter der Mindesttemperatur MIT erlaubtem Netzbezug heizt der
            # Heizstab mit voller Leistung — eine erzwungene Entladung landete
            # jetzt im Boiler statt in der Gemeinschaft. Also Freigabe: der
            # Automatikmodus deckt Haus und Heizstab aus PV und Batterie, den
            # Rest holt sich der Heizstab aus dem Netz. Das ist der Preis des
            # Komforts. Ohne erlaubten Netzbezug bleibt die Entladung — der
            # Heizstab steht dann auf 0 (siehe HeizstabController.regeln).
            action = PlanAction(
                "release",
                slot_t=action.slot_t,
                consumption_kw=action.consumption_kw,
                reason="Normalbetrieb (Heizstab unter Mindesttemperatur — keine Entladung ins Netz)",
            )
        if (
            action is not None
            and action.kind == "discharge"
            and getattr(self._inverter, "supports_forced_discharge", True) is False
        ):
            # Der Treiber kann nicht zwangsentladen (SolaX Gen6 ohne Mode 1).
            # Der Plan rechnet trotzdem mit der Entladung — er weiß nichts von
            # Treibergrenzen. Statt eines Befehls, der scheitern muss (jeder
            # Lauf ein Schreibfehler, eine Telemetrie-Meldung, die Bremse),
            # gibt der Executor frei: Die Automatik deckt das Haus aus der
            # Batterie, nur die Einspeisung aus ihr entfällt. Das ist kein
            # Fehler, sondern die Grenze des Geräts.
            action = PlanAction(
                "release",
                slot_t=action.slot_t,
                consumption_kw=action.consumption_kw,
                reason=RELEASE_GRUND_KEINE_ZWANGSENTLADUNG,
            )
        self.last_action = action

        # Slotwechsel: Not-Aus-Sperre gilt nur bis zum nächsten Slot. Ein
        # FEHLENDER Plan ist dabei kein Slotwechsel — sonst hob ein einzelner
        # Lauf ohne Fahrplan (SOC-Sensor kurz unavailable, Prognose-Hiccup)
        # die Sperre auf und setzte zugleich _current_slot_t auf None, womit
        # die Entladung im nächsten Lauf sofort wieder in denselben Netzbezug
        # startete.
        slot_t = action.slot_t if action else None
        if slot_t is not None and slot_t != self._current_slot_t:
            self._current_slot_t = slot_t
            if (
                self._emergency_blocked_slot is not None
                and slot_t != self._emergency_blocked_slot
            ):
                _LOGGER.info("Executor: Slotwechsel — Not-Aus-Sperre aufgehoben")
                self._emergency_blocked_slot = None
                self._emergency_blocked_until = None
            # Guard 3 zählt je Slot: Ein neuer Slot bringt einen neuen
            # Sollwert, und der kann sehr wohl ankommen, auch wenn der
            # vorige es nicht tat.
            self._wirkung_zuruecksetzen()

        if mode != MODE_EIN:
            # Umschalten auf „Aus" nimmt die gesetzten Steuerwerte SOFORT
            # zurück — sonst liefe der Wechselrichter mit dem letzten Limit
            # oder einer laufenden Zwangsentladung weiter, obwohl die
            # Optimierung aus ist. Bis 1.5.51 geschah das nur nach einem
            # Neustart (_display_release_pending), nicht beim Umschalten im
            # Betrieb.
            # ``_release_pending`` heißt „eine Freigabe steht aus“ — gesetzt
            # vom Moduswechsel oben und von jedem fehlgeschlagenen Versuch.
            # Es gehört in dieselbe Bedingung, weil ``_active_kind`` nach
            # einem Fehlschlag auf ``None`` steht: die Prüfung allein wäre
            # für den Rest der Aus-Phase falsch, das Limit bliebe im Gerät,
            # obwohl die Statuszeile Automatikbetrieb behauptet.
            if (
                self._active_kind not in (None, "release")
                or self._release_pending
            ) and getattr(self._inverter, "is_available", False):
                if await self.async_release():
                    _LOGGER.info(
                        "Executor: Modus 'Aus' — Steuerwerte zurückgenommen, "
                        "der Wechselrichter läuft im Automatikmodus"
                    )
            elif (
                self._written_entladedeckel_kw is not None or self._entladedeckel_offen
            ) and (
                (now - self._created_at).total_seconds() >= STARTUP_GRACE_SECONDS
                and getattr(self._inverter, "is_available", False)
            ):
                # Nur der Deckel der Spitzenkappung steht noch aus: ihn
                # aufheben (gebremst), nicht jedes Mal den ganzen Stopp
                # wiederholen. Erst nach der Startphase — vorher sind die
                # Huawei-Entitäten womöglich noch nicht geladen.
                await self._entladedeckel_aufheben()
            # Nachgeholte Freigabe nach einem Neustart: ein Limit aus der
            # Vorsession darf nicht stehenbleiben, nur weil wir gerade nicht
            # steuern — es käme sonst nie zurück. Erst nach der Startphase,
            # damit die Wechselrichter-Entitäten geladen sind. Bei Fehlschlag
            # bleibt das Flag stehen und der nächste Lauf versucht es erneut.
            if (
                self._display_release_pending
                and (now - self._created_at).total_seconds() >= STARTUP_GRACE_SECONDS
                and getattr(self._inverter, "is_available", False)
            ):
                if await self.async_release():
                    self._display_release_pending = False
                    _LOGGER.info(
                        "Executor: Modus 'Aus' — Steuerwerte aus der Vorsession "
                        "auf Standard zurückgenommen"
                    )
            if self._pause_bis is not None and self._pause_soc_pct is not None:
                self.last_status = (
                    f"Pause bis Ladestand {self._pause_soc_pct:.0f} % — "
                    "der Wechselrichter läuft im Automatikmodus"
                )
            elif self._pause_bis is not None:
                self.last_status = (
                    f"Pause bis {self._pause_bis.strftime('%H:%M')} — "
                    "der Wechselrichter läuft im Automatikmodus"
                )
            else:
                self.last_status = "Aus — es wird nicht gesteuert"
            return

        if (now - self._created_at).total_seconds() < STARTUP_GRACE_SECONDS:
            self.last_status = "Startphase — noch keine Steuerbefehle"
            return

        if not getattr(self._inverter, "is_available", False):
            self.last_status = "Wechselrichter nicht verfügbar"
            return

        # Sauberer Ausgangszustand nach dem Start: erst freigeben, dann den
        # Plan schreiben — im selben Lauf, damit nach der Startphase kein
        # zusätzlicher Takt ohne Steuerung vergeht. Scheitert die Freigabe,
        # wird der Plan in diesem Lauf NICHT geschrieben: Eine jetzt
        # begonnene Entladung würde der nächste Versuch sonst gleich wieder
        # stoppen. Nach START_RELEASE_MAX_VERSUCHE Fehlschlägen wird ohne
        # weitergesteuert — ein Treiber, dessen Stopp dauerhaft scheitert,
        # soll nicht die ganze Steuerung lahmlegen (jeder Fehlschlag ist
        # über async_release gemeldet).
        if self._start_release_pending:
            # Den Deckel überlässt die Startfreigabe dem Schritt der
            # Spitzenkappung, wenn der Plan im selben Lauf als Freigabe oder
            # Ladelimit übernimmt (``_entladedeckel_offen`` steht seit dem
            # Start, der Schritt hebt ihn auf oder deckelt neu). Aufheben und
            # gleich wieder deckeln schrieb dasselbe Register zweimal in einer
            # Sekunde — das Muster, das ``deckel_folgt`` vermeidet (Werenka
            # 10.11.2026). Vor Entladung/Netzladung und ohne Plan wird er wie
            # bisher hier aufgehoben.
            deckel_folgt = action is not None and action.kind in (
                "release", "charge_limit"
            )
            if await self.async_release(deckel_aufheben=not deckel_folgt):
                self._start_release_pending = False
                _LOGGER.info(
                    "Executor: Start im Modus Ein — Steuerwerte der Vorsession "
                    "zurückgenommen, der Fahrplan übernimmt"
                )
            else:
                self._start_release_versuche += 1
                if self._start_release_versuche < START_RELEASE_MAX_VERSUCHE:
                    self.last_status = (
                        "Startphase: Freigabe fehlgeschlagen — wird wiederholt"
                    )
                    return
                self._start_release_pending = False
                _LOGGER.warning(
                    "Executor: Freigabe beim Start %d-mal fehlgeschlagen — "
                    "der Fahrplan übernimmt ohne sauberen Ausgangszustand",
                    self._start_release_versuche,
                )

        # Not-Aus: läuft eine Entladung, wird der Netzbezug IMMER überwacht —
        # auch wenn der Fahrplan gerade fehlt. Sensor nicht lesbar → fail-open
        # (kein Zähler), die Freigabe übernimmt notfalls der Failsafe.
        if self._active_kind == "discharge":
            export = compute_grid_export_kw(self._hass, self._config)
            if export is not None and export < -GUARD_EMERGENCY_IMPORT_KW:
                self._emergency_runs += 1
            else:
                self._emergency_runs = 0
            if self._emergency_runs >= GUARD_EMERGENCY_IMPORT_RUNS:
                _LOGGER.warning(
                    "Executor: Not-Aus — Netzbezug > %.1f kW in %d Guard-Läufen, "
                    "Entladung gestoppt (Sperre bis zum nächsten Slot)",
                    GUARD_EMERGENCY_IMPORT_KW,
                    GUARD_EMERGENCY_IMPORT_RUNS,
                )
                if not await self.async_release():
                    # Der Stopp ging nicht durch — die Entladung LÄUFT WEITER.
                    # Weder die Sperre setzen noch den Zähler zurückstellen:
                    # beides hieße „erledigt". ``_active_kind`` bleibt auf
                    # Entladung, damit die Überwachung oben im nächsten Lauf
                    # wieder greift und es erneut versucht. Ohne das stünde
                    # dort ``None``, die Überwachung fiele aus und eine nie
                    # gestoppte Zwangsentladung liefe unbeobachtet weiter.
                    self._active_kind = "discharge"
                    self.last_status = (
                        "Not-Aus: Stopp der Entladung fehlgeschlagen — wird wiederholt"
                    )
                    return
                # Zweite Sperre über die Uhr: der Not-Aus überwacht bewusst
                # auch ohne Fahrplan, dann ist _current_slot_t aber None —
                # und eine Sperre auf None trifft in der Prüfung unten keinen
                # Slot, die Entladung startete sofort wieder.
                self._emergency_blocked_slot = self._current_slot_t
                self._emergency_blocked_until = now + timedelta(
                    minutes=GUARD_EMERGENCY_BLOCK_MINUTES
                )
                self._emergency_runs = 0
                self.last_status = (
                    "Not-Aus: anhaltender Netzbezug — Entladung bis zum Slotwechsel gesperrt"
                )
                return
        else:
            self._emergency_runs = 0

        # Guard 3 — Wirkungskontrolle. Nach dem Not-Aus, weil der Vorrang
        # hat: dort geht es um Netzbezug, hier nur um verlorene Einspeisung.
        if self._active_kind == "discharge":
            soll_ist = self._wirkung_soll_ist()
            if soll_ist is None or self._wirkung_am_ziel():
                self._wirkung_runs = 0
            elif self._wirkung_erfuellt(*soll_ist):
                self._wirkung_runs = 0
                # Es kommt wieder an — ein früheres „wirkungslos" gilt nicht
                # mehr, und die Neuversuche sind wieder frei.
                self._wirkung_neuversuche = 0
                self._wirkung_wirkungslos = False
            else:
                self._wirkung_runs += 1

            if self._wirkung_runs >= GUARD_WIRKUNG_RUNS:
                soll, ist = soll_ist  # oben geprüft: hier nie None
                if self._wirkung_neuversuche >= GUARD_WIRKUNG_MAX_NEUVERSUCHE:
                    # Aufgeben statt flattern. Der Befehl bleibt stehen (er
                    # schadet nicht), aber der Status sagt die Wahrheit,
                    # statt eine Einspeisung zu behaupten, die nicht kommt.
                    if not self._wirkung_wirkungslos:
                        _LOGGER.warning(
                            "Executor: Guard 3 — Entladung bleibt wirkungslos "
                            "(befohlen %.2f kW, gemessen %.2f kW), %d Neuanfänge "
                            "ohne Erfolg; keine weiteren bis zum Slotwechsel",
                            soll, ist, self._wirkung_neuversuche,
                        )
                    self._wirkung_wirkungslos = True
                    self._wirkung_runs = 0
                else:
                    _LOGGER.warning(
                        "Executor: Guard 3 — befohlen %.2f kW, gemessen %.2f kW "
                        "über %d Läufe; erzwungener Modus wird gestoppt und "
                        "neu aufgesetzt",
                        soll, ist, GUARD_WIRKUNG_RUNS,
                    )
                    if await self.async_release():
                        # Freigegeben. Der nächste Lauf sieht den Wechsel
                        # release → discharge und schreibt frisch — auch die
                        # Schreibbremse ist damit aus dem Weg.
                        self._wirkung_neuversuche += 1
                        self._wirkung_runs = 0
                        self.last_status = (
                            f"Guard 3: Entladung wirkungslos ({ist:.2f} statt "
                            f"{soll:.2f} kW) — neu aufgesetzt"
                        )
                        return
                    # Stopp misslungen. async_release setzt _active_kind
                    # dann auf None — der nächste Lauf sieht daher ohnehin
                    # einen Zustandswechsel und schreibt frisch, womit das
                    # Ziel auch ohne sauberen Stopp erreicht ist. Gemeldet
                    # hat den Fehlschlag async_release bereits selbst.
                    self.last_status = (
                        "Guard 3: Neuaufsetzen fehlgeschlagen — wird wiederholt"
                    )
                    return
        else:
            self._wirkung_runs = 0

        # Wirkungskontrolle der Netzladung — nur beobachten und melden. Ein
        # Neuaufsetzen wie bei Guard 3 ist hier nicht erprobt (Fronius und
        # Victron im Feldtest); erst sehen, ob und wie oft es vorkommt. Kommt
        # weniger als die Hälfte des Ladebefehls in der Batterie an (und mehr
        # als 0,3 kW fehlen), über GUARD_WIRKUNG_RUNS Läufe, gilt sie als
        # wirkungslos — bis sie wieder ankommt oder der Slot wechselt.
        self._netzladung_pruefen()

        # Failsafe: kein brauchbarer Fahrplan → einmalig freigeben.
        if action is None:
            overdue = (
                self._plan_seen_at is None
                or now - self._plan_seen_at
                >= timedelta(minutes=SCHEDULE_FAILSAFE_MINUTES)
                or bool((schedule_state or {}).get("available"))  # verfügbar, aber zu alt
            )
            if overdue and not self._failsafe_released:
                # Nur beim ERSTEN Versuch warnen — async_release meldet jeden
                # Fehlschlag selbst, sonst stünden zwei Warnungen je 30 s im
                # Log, solange der Runner hängt.
                if not self._release_pending:
                    _LOGGER.warning(
                        "Executor: Failsafe — kein brauchbarer Fahrplan, "
                        "Wechselrichter freigegeben"
                    )
                # Als erledigt gilt der Failsafe erst, wenn die Freigabe
                # wirklich durchging. Sonst bliebe ein Limit genau in der Lage
                # stehen, für die es den Failsafe gibt: der Runner hängt, es
                # kommt kein Plan mehr, der es überschreiben würde.
                self._failsafe_released = await self.async_release()
                self.last_status = (
                    "Failsafe: kein Plan — Wechselrichter freigegeben"
                    if self._failsafe_released
                    else "Failsafe: Freigabe fehlgeschlagen — wird wiederholt"
                )
            elif self._failsafe_released:
                self.last_status = "Failsafe aktiv — warte auf neuen Plan"
            else:
                self.last_status = "Plan fehlt kurzzeitig — letzter Zustand bleibt"
            return

        # Not-Aus-Sperre: im gesperrten Slot keine neue Entladung starten —
        # und keine, solange die Zeitsperre läuft (sie greift, wenn der
        # Not-Aus ohne gültigen Plan zuschlug und es keinen Slot gab).
        if action.kind == "discharge" and (
            self._emergency_blocked_slot == action.slot_t
            or (
                self._emergency_blocked_until is not None
                and now < self._emergency_blocked_until
            )
        ):
            self.last_status = "Not-Aus aktiv — Entladung bis zum Slotwechsel gesperrt"
            return

        if self._stillgelegt_abbruch():
            return
        if action.kind in ("grid_charge", "discharge"):
            # Eine erzwungene Entladung oder Netzladung liefe gegen den
            # Deckel (Huawei: Number-Entität „Maximale Entladeleistung").
            # Scheitert das Aufheben, wird trotzdem befohlen: Bei Fronius und
            # SMA ersetzt der Befehl den Deckel ohnehin, bei Huawei bleibt die
            # Entladung schlimmstenfalls wirkungslos (Guard 3 meldet es) —
            # sie zu sperren, solange eine Entität klemmt, wäre schlimmer.
            self._kappung_aktiv = False
            self._halten_aktiv = False
            self.spitzenkappung = None
            await self._entladedeckel_aufheben()
            if self._stillgelegt_abbruch():
                return
        if action.kind == "release":
            await self._apply_release(action.reason or "Normalbetrieb", deckel_folgt=True)
        elif action.kind == "charge_limit":
            await self._apply_charge_limit(action)
        elif action.kind == "grid_charge":
            await self._apply_grid_charge(action)
        else:
            await self._apply_discharge(action)
        if action.kind in ("release", "charge_limit") and self._active_kind in (
            "release", "charge_limit"
        ):
            # Nur, wenn die Absicht auch angekommen ist: Scheiterte etwa der
            # Stopp einer Entladung, läuft sie noch, und ein Deckel
            # daneben würde vom späteren Stopp still mitgenommen.
            if self._stillgelegt_abbruch():
                return
            await self._spitzenkappung_schritt(schedule_state, now)
        self._deckel_pruefen()
        self._fremddeckel_pruefen()

    def _fremddeckel_pruefen(self) -> None:
        """Begrenzt das Gerät die Entladung, ohne dass wir einen Deckel halten?

        Der Treiber sagt es (``entladedeckel_fremd_w``, bisher nur Victron:
        „Max. Wechselrichterleistung" ≥ 0, kein Deckel von uns, kein Vorwert
        offen). Zuerst einmal aufheben — ist es ein alter Deckel von uns,
        nimmt der Treiber ihn zurück. Steht er danach noch
        ``GUARD_WIRKUNG_RUNS`` Läufe, ist es ein Wert des Betreibers: nur
        melden (Statuszeile, Telemetrie ``guard_wirkung``/``deckel_fremd``),
        nie überschreiben. EWA-HAG-0002, 11.–26.11.2026: 500 W standen zwei
        Wochen im Gerät, der Status sagte „kein Deckel".
        """
        wert = None
        if self._written_entladedeckel_kw is None and not self._entladedeckel_offen:
            try:
                wert = getattr(self._inverter, "entladedeckel_fremd_w", None)
            except Exception:  # noqa: BLE001 — nur lesen, nie den Lauf stören
                wert = None
        if not isinstance(wert, (int, float)) or isinstance(wert, bool):
            self._fremddeckel_versucht = False
            self._fremddeckel_runs = 0
            self._fremddeckel_w = None
            return
        if not self._fremddeckel_versucht:
            self._fremddeckel_versucht = True
            self._entladedeckel_offen = True  # der nächste Lauf hebt auf
            return
        self._fremddeckel_runs += 1
        if self._fremddeckel_runs >= GUARD_WIRKUNG_RUNS and self._fremddeckel_w is None:
            self._fremddeckel_w = round(float(wert))
            _LOGGER.warning(
                "Executor: Das Gerät begrenzt die Entladung auf %.0f W, ohne "
                "Entladedeckel der Integration — Wert bleibt stehen",
                float(wert),
            )
        if self._fremddeckel_w is not None:
            self.last_status = (
                f"{self.last_status} · Gerät begrenzt die Entladung auf "
                f"{self._fremddeckel_w:.0f} W (nicht von der Integration)"
            )

    def status(self) -> dict[str, Any]:
        """Zustand für Panel, Statussensor und WebSocket."""
        action = self.last_action
        return {
            "supported": self._supported,
            "mode": self._last_mode,
            "status": self.last_status,
            "last_run": self.last_run_iso,
            "active_kind": self._active_kind,
            "written_charge_limit_kw": self._written_charge_limit_kw,
            "written_discharge_kw": self._written_discharge_kw,
            "written_target_soc": self._written_target_soc,
            "written_grid_charge_kw": self._written_grid_charge_kw,
            "plan_action": None
            if action is None
            else {
                "kind": action.kind,
                "power_kw": round(action.power_kw, 3),
                "target_soc": action.target_soc,
                "slot": action.slot_t,
                "reason": action.reason,
            },
            "failsafe_released": self._failsafe_released,
            "pause_bis": None if self._pause_bis is None else self._pause_bis.isoformat(),
            "pause_soc_pct": self._pause_soc_pct,
            "emergency_runs": self._emergency_runs,
            "emergency_blocked_slot": self._emergency_blocked_slot,
            "write_failures": self.write_failures,
            "last_write_ok": self.last_write_ok,
            "last_write_error": getattr(self._inverter, "last_write_error", None),
            # Guard 3: läuft die befohlene Entladung auch wirklich?
            "wirkung_runs": self._wirkung_runs,
            "wirkung_neuversuche": self._wirkung_neuversuche,
            "wirkung_wirkungslos": self._wirkung_wirkungslos,
            "netzladung_wirkungslos": self._netzladung_wirkungslos,
            "netzladung_ist_kw": self._netzladung_ist_kw,
            "deckel_wirkungslos": self._deckel_wirkungslos,
            # "zu_viel" (entlädt über dem Deckel) oder "steht" (gibt trotz
            # Deckel und Netzbezug über der Grenze nichts) — None ohne Befund.
            "deckel_richtung": self._deckel_richtung,
            "deckel_ist_kw": self._deckel_ist_kw,
            # Entladegrenze im Gerät, die nicht von uns ist (W), siehe
            # _fremddeckel_pruefen.
            "deckel_fremd_w": self._fremddeckel_w,
            "batterie_gesperrt": self._batterie_gesperrt(),
            "heizstab": None if self._heizstab is None else self._heizstab.status(),
            "written_entladedeckel_kw": self._written_entladedeckel_kw,
            "spitzenkappung": self.spitzenkappung,
            "geraete_reserve": self.geraete_reserve(),
        }

    def geraete_reserve(self) -> dict[str, float] | None:
        """Reserve des Wechselrichters, wenn sie über dem Mindest-Ladestand liegt.

        Darunter entlädt das Gerät die Batterie nicht, auch nicht fürs Haus,
        und der Plan übernimmt den höheren Wert als Boden. Sichtbar ist das
        sonst nirgends — beim Fronius steht MinRsvPct nicht einmal im
        Webinterface. Graz, 07.–30.10.2026: 49 % aus der Vorgängerversion
        standen im Register, eingestellt waren 20 %, die Batterie blieb jede
        Nacht bei 49 % stehen und das Haus kaufte Netzstrom.
        """
        getter = getattr(self._inverter, "get_backup_reserve_soc_pct", None)
        if getter is None:
            return None
        try:
            geraet = getter()
            geraet = None if geraet is None else float(geraet)
        except Exception:
            return None
        if geraet is None or not math.isfinite(geraet):
            return None
        einstellung = _min_soc_pct(self._config)
        if geraet <= einstellung + GERAETE_RESERVE_TOLERANZ_PCT:
            return None
        return {"pct": round(geraet, 1), "einstellung_pct": round(einstellung, 1)}

    # ------------------------------------------------------------------
    # Spitzenkappung — Entladedeckel in der Reserve
    # ------------------------------------------------------------------
    def _deckel_nach_stopp(self, gestoppt: bool) -> None:
        """Nach einem Stopp ist ein geschriebener Deckel ein unbekannter.

        Fronius und SMA vergessen ihn beim Stopp, Huawei behält ihn. Der
        Executor weiß also nicht mehr, was steht — ``_entladedeckel_offen``
        heißt: beim nächsten Schritt neu schreiben oder aufheben. Ohne das
        hielte er „0 ist geschrieben" fest, während Fronius längst wieder
        frei entlädt, und schriebe ihn im Totband nie neu.
        """
        if gestoppt and self._written_entladedeckel_kw is not None:
            self._written_entladedeckel_kw = None
            self._entladedeckel_offen = True

    def _deckel_bremse(self, ok: bool) -> None:
        """Schreibbremse des Deckels: gleiche Verdopplung wie beim Ladelimit."""
        if ok:
            self._deckel_fehlversuche = 0
            self._deckel_warten = 0
            return
        self._deckel_fehlversuche += 1
        self._deckel_warten = min(
            2 ** (self._deckel_fehlversuche - 1), EXECUTOR_WRITE_RETRY_MAX_RUNS
        )
        self.write_failures += 1
        self.last_write_ok = False
        self._notify_failure("entladedeckel")

    async def _entladedeckel_aufheben(self, bremse: bool = True) -> bool:
        """Einen Deckel von uns (oder einen unbekannten) aufheben, gebremst."""
        if self._written_entladedeckel_kw is None and not self._entladedeckel_offen:
            return True
        if not getattr(self._inverter, "supports_discharge_limit", False):
            self._written_entladedeckel_kw = None
            self._entladedeckel_offen = False
            self._deckel_zuruecksetzen()
            return True
        if bremse and self._deckel_warten > 0:
            self._deckel_warten -= 1
            return False
        ok = await self._inverter.async_set_discharge_limit(None)
        self._deckel_bremse(ok)
        if ok:
            self._written_entladedeckel_kw = None
            self._entladedeckel_offen = False
            self._deckel_zuruecksetzen()
        else:
            # Was jetzt am Gerät steht, weiß niemand — freigeben bleibt das Ziel.
            self._entladedeckel_offen = True
            _LOGGER.warning("Executor: Entladedeckel der Spitzenkappung nicht aufgehoben")
        return ok

    def _grenze_jetzt_kw(self) -> tuple[float, dict[str, Any] | None]:
        """Grenze ``max(Einstellung, Monatsspitze)`` und die laufende Viertelstunde.

        Live und nicht aus dem Plan: Die Monatsspitze kann seit dem letzten
        Planlauf gestiegen sein, und eine Viertelstunde bis zur schon
        bezahlten Spitze kostet nichts mehr.
        """
        from .const import DOMAIN
        from .spitzenkappung import grenze_aus_config

        grenze = grenze_aus_config(self._config)
        spitze = None
        laufend = None
        try:
            ls = (self._hass.data.get(DOMAIN, {}).get(self._entry_id) or {}).get(
                "leistungsspitze"
            )
            if ls is not None:
                spitze = (ls.spitze or {}).get("kw")
                laufend = ls.laufend(datetime.now(timezone.utc))
        except Exception:  # noqa: BLE001 — eine Messung darf den Lauf nie kippen
            _LOGGER.debug("Executor: Leistungsspitze nicht lesbar", exc_info=True)
        if isinstance(spitze, (int, float)):
            grenze = max(grenze, float(spitze))
        return grenze, laufend

    def _entlade_max_kw(self) -> float | None:
        try:
            cap = self._inverter.get_max_discharge_power_kw()
        except Exception:  # noqa: BLE001
            cap = None
        if not cap:
            cap = float(
                self._config.get(CONF_DISCHARGE_POWER_KW, DEFAULT_DISCHARGE_POWER_KW)
                or 0.0
            ) or None
        return cap

    def _plan_halten(self, schedule_state: dict | None, now: datetime) -> str | None:
        """Hält der Plan hier Ladung für eine Netzforderung? Klartext oder None.

        Der Slot trägt ``halten_pct`` (``Forderungen.halten``): den Ladestand,
        den Mindestladung oder Spitzenreserve aus dem Netz an seinem Ende
        fordern. Liegt der gemessene Ladestand darauf (oder darunter), hält
        der Entladedeckel 0 die Batterie — das Haus bezieht aus dem Netz, wie
        der Plan es vorsieht. Die Freigabe allein ließ den Automatikmodus jede
        Hauslast aus der Batterie decken, auch die eben aus dem Netz geladene
        Energie (PRI_RENE_DELLER, 30.11.–06.12.2026). Darüber darf die
        Batterie das Haus weiter versorgen, bis sie die Untergrenze erreicht.

        Hysterese ``HALTEN_HYSTERESE_PCT``: Ganzzahlige Ladestände (SMA,
        SolaX) sollen den Deckel nicht im Takt einer Messung schalten.
        """
        if not getattr(self._inverter, "supports_discharge_limit", False):
            self._halten_aktiv = False
            return None
        slot = slot_for((schedule_state or {}).get("slots"), now)
        try:
            grenze = None if slot is None else slot.get("halten_pct")
            grenze = None if grenze is None else float(grenze)
        except (TypeError, ValueError):
            grenze = None
        soc = self._batterie_soc_pct()
        if grenze is None or soc is None:
            # Ohne Messung bleibt der Zustand, wie er ist — wie beim Deckel
            # der Spitzenkappung; ohne Forderung gibt es nichts zu halten.
            if grenze is None:
                self._halten_aktiv = False
            return self._halten_text(slot) if self._halten_aktiv else None
        schwelle = grenze + (HALTEN_HYSTERESE_PCT if self._halten_aktiv else HALTEN_EINTRITT_PCT)
        self._halten_aktiv = soc <= schwelle
        return self._halten_text(slot) if self._halten_aktiv else None

    @staticmethod
    def _halten_text(slot: dict | None) -> str:
        grund = (slot or {}).get("grund")
        if isinstance(grund, str) and grund.startswith("Hält Ladung"):
            return f"Entladung gesperrt — {grund[0].lower()}{grund[1:]}"
        return f"Entladung gesperrt — hält {float((slot or {}).get('halten_pct') or 0):.0f} %"

    async def _spitzenkappung_schritt(
        self, schedule_state: dict | None, now: datetime
    ) -> None:
        """Entladedeckel setzen, nachführen oder aufheben (siehe Moduldoku).

        Hält der Plan Ladung für eine Netzforderung (``_plan_halten``), steht
        der Deckel auf 0 — mit oder ohne Spitzenkappung.
        """
        halten = self._plan_halten(schedule_state, now)
        info = (schedule_state or {}).get("spitzenreserve")
        basis = (schedule_state or {}).get("min_soc_basis_pct")
        if (
            not spitzenkappung_batterie_aktiv(self._config, self._inverter)
            or not isinstance(info, dict)
            or not isinstance(basis, (int, float))
        ):
            # Ohne Spitzenkappung, oder ein Plan ohne Reserve (gerechnet,
            # bevor die Funktion an war).
            self._kappung_aktiv = False
            self.spitzenkappung = None
            entlastung = (
                self._auto_entlastung_kw()
                if getattr(self._inverter, "supports_discharge_limit", False) else None
            )
            if halten:
                await self._entladedeckel_setzen(0.0, halten)
                self._auto_deckel_lauf = self._auto_deckel_haelt(entlastung)
            elif entlastung is not None:
                await self._entladedeckel_setzen(
                    entlastung, "Auto lädt aus dem Netz — Hausbatterie nur fürs Haus"
                )
                self._auto_deckel_lauf = self._auto_deckel_haelt(entlastung)
            else:
                await self._entladedeckel_aufheben()
            return
        reserve = reserve_zu(info.get("kurve"), now)
        if reserve is None:
            reserve = float(info.get("min_pct") or 0.0)
        # Dieselbe Obergrenze wie der Boden im Plan (max_min_soc_pct): Sonst
        # erwartete der Plan Entladung in einem Band, das hier gesperrt ist.
        from .schedule import max_min_soc_pct

        reserve = min(reserve, max(0.0, max_min_soc_pct(self._config) - float(basis)))
        grenze, laufend = self._grenze_jetzt_kw()
        soc = self._batterie_soc_pct()
        export = compute_grid_export_kw(self._hass, self._config)
        batt = compute_battery_now_kw(self._hass, self._config)
        # Haus + Heizstab − PV, ohne Batterie: Netzbezug plus Entladung.
        bedarf = None if export is None or batt is None else -export - batt
        aktiv, deckel, grund = entladedeckel_kw(
            soc_pct=soc,
            basis_pct=float(basis),
            reserve_pct=reserve,
            war_aktiv=self._kappung_aktiv,
            grenze_kw=grenze,
            laufend=laufend,
            bedarf_kw=bedarf,
            entlade_max_kw=self._entlade_max_kw(),
            bisher_kw=self._written_entladedeckel_kw,
        )
        self._kappung_aktiv = aktiv
        gesperrt = self._batterie_gesperrt()
        if gesperrt:
            # Kurz in der Statuszeile: Der Deckel sagt dann nichts — die
            # Batterie steht bis zum Watchdog-Rückfall des Geräts.
            grund = f"{grund} — Batterie gesperrt bis zum Rückfall des Wechselrichters"
        self.spitzenkappung = {
            "aktiv": aktiv,
            "batterie_gesperrt": gesperrt,
            "grenze_kw": round(grenze, 2),
            "reserve_pct": round(reserve, 1),
            "schwelle_pct": round(float(basis) + reserve, 1),
            "basis_pct": float(basis),
            "deckel_kw": self._written_entladedeckel_kw,
            "grund": grund,
        }
        entlastung = self._auto_entlastung_kw()
        if halten:
            # Der Plan hält für eine Netzforderung: 0 liegt unter jedem
            # Deckel der Spitzenkappung, die Reserve bleibt also gewahrt.
            await self._entladedeckel_setzen(0.0, halten)
            self.spitzenkappung["deckel_kw"] = self._written_entladedeckel_kw
            self._auto_deckel_lauf = self._auto_deckel_haelt(entlastung)
            return
        if not aktiv:
            if entlastung is not None:
                # Außerhalb der Reserve, aber das Auto lädt aus dem Netz:
                # Die Hausbatterie deckt nur das Haus (bis 2.1.104 hob dieser
                # Zweig den Deckel auf, und die Batterie lud das Auto).
                await self._entladedeckel_setzen(
                    entlastung, "Auto lädt aus dem Netz — Hausbatterie nur fürs Haus"
                )
                self._auto_deckel_lauf = self._auto_deckel_haelt(entlastung)
            else:
                await self._entladedeckel_aufheben()
            self.spitzenkappung["deckel_kw"] = self._written_entladedeckel_kw
            return
        if deckel is None:
            # Messung fehlt: Der Deckel bleibt, wie er ist.
            self.last_status = f"{self.last_status} · Spitzenkappung: {grund}"
            return
        if entlastung is not None and entlastung < deckel:
            deckel = entlastung
            grund = f"{grund}; Auto lädt aus dem Netz"
        await self._entladedeckel_setzen(deckel, f"Spitzenkappung: {grund}")
        # Erst nach dem Schreiben (bis 2.1.105 davor): Ein Schreibfehler ließ
        # sonst das Auto starten, während am Gerät der alte, höhere Deckel
        # stand — die Hausbatterie lud das Auto bis dorthin mit.
        self._auto_deckel_lauf = self._auto_deckel_haelt(entlastung)
        self.spitzenkappung["deckel_kw"] = self._written_entladedeckel_kw

    def _auto_deckel_haelt(self, entlastung: float | None) -> bool:
        """Steht ein Deckel, der die Hausbatterie aufs Haus begrenzt?

        Nur ein in diesem Lauf bestätigter Wert zählt, und er darf nicht
        über der Entlastung liegen (bis aufs Totband, in dem ein älterer
        Wert stehen bleibt).
        """
        geschrieben = self._written_entladedeckel_kw
        return (
            entlastung is not None
            and geschrieben is not None
            and geschrieben <= entlastung + EXECUTOR_DISCHARGE_DEADBAND_KW
        )

    async def _entladedeckel_setzen(self, deckel: float, text: str) -> None:
        """Entladedeckel schreiben — mit Totband, Bremse und Statuszeile.

        ``text`` wird an die Statuszeile gehängt (Spitzenkappung oder das
        Halten des Plans für eine Netzforderung).
        """
        geschrieben = self._written_entladedeckel_kw
        gleich = (
            geschrieben is not None
            and abs(deckel - geschrieben) <= EXECUTOR_DISCHARGE_DEADBAND_KW
            # 0 heißt halten — ein Rest von 0,1 kW ist kein Halten.
            and (deckel > 0) == (geschrieben > 0)
        )
        if gleich and not self._entladedeckel_offen:
            self.last_status = f"{self.last_status} · {text}"
            return
        if self._deckel_warten > 0:
            self._deckel_warten -= 1
            self.last_status = (
                f"{self.last_status} · {text} — Entladedeckel "
                f"{deckel:.2f} kW nicht gesetzt, nächster Versuch in "
                f"{self._deckel_warten + 1} Läufen"
            )
            return
        if self._stillgelegt_abbruch():
            return
        ok = await self._inverter.async_set_discharge_limit(deckel)
        # Eigene Bremse statt _write_quittieren: Ein Erfolg des Ladelimits im
        # selben Lauf soll die Bremse des Deckels nicht lösen.
        self._deckel_bremse(ok)
        if ok:
            self._written_entladedeckel_kw = deckel
            self._entladedeckel_offen = False
            self.last_status = f"{self.last_status} · {text}"
            return
        # Teilweise geschrieben (Huawei mit zwei Geräten) oder verspätet
        # angekommen: Der Stand am Gerät ist unbekannt — Aus und Freigabe
        # heben ihn dann sicher auf.
        self._written_entladedeckel_kw = None
        self._entladedeckel_offen = True
        self.last_status = (
            f"{self.last_status} · {text} — Schreibfehler, "
            f"Entladedeckel {deckel:.2f} kW nicht gesetzt"
        )
        _LOGGER.warning("Executor: Entladedeckel %.2f kW nicht gesetzt", deckel)

    def batterie_luft_kw(self) -> float:
        """Wie viel mehr die Batterie gerade für das Haus abgeben könnte.

        Für das Abschalten von Verbrauchern (spitzenkappung.py): Solange die
        Batterie eine Spitze noch decken kann, wird nichts abgeschaltet — der
        Deckel folgt im nächsten Lauf (≤ 30 s), und die Viertelstunde zählt
        im Mittel. Ladeleistung zählt mit, denn eine Spitze nimmt zuerst dem
        Laden etwas weg. Am Mindest-Ladestand bleibt nur sie.

        Nur, wo diese Zusage stimmt: ein Treiber mit Entladedeckel, die
        Funktion an und ein Lauf, der die Batterie im Automatikbetrieb ließ
        (``self.spitzenkappung`` gesetzt). Ohne Deckel weiß niemand, warum
        die Batterie trotz Netzbezug nicht mehr gibt (eigener Boden des
        Geräts, AC-Grenze) — dann zählt sie nicht. Während einer Netzladung
        oder Zwangsentladung ebenso nicht. Gedeckelt an der AC-Grenze: Ein
        Hybrid-Wechselrichter, der schon PV am Limit abgibt, kann die
        Batterie nicht zusätzlich durchreichen.
        """
        if self._stillgelegt or self.spitzenkappung is None:
            return 0.0
        if not spitzenkappung_batterie_aktiv(self._config, self._inverter):
            return 0.0
        if self._batterie_gesperrt():
            # Kostal nach einem 1034-Sollwert: Die Batterie steht bis zum
            # Watchdog-Rückfall, auch für eine Spitze. Mit ihr zu rechnen
            # hieße, Verbraucher anzulassen, deren Spitze dann aus dem Netz
            # kommt.
            return 0.0
        batt = compute_battery_now_kw(self._hass, self._config)
        if batt is None:
            return 0.0
        laden = max(batt, 0.0)
        if self._halten_aktiv:
            # Der Plan hält für eine Netzforderung (Deckel 0) — die Batterie
            # gibt für eine Spitze nichts her, wie am Mindest-Ladestand.
            return laden
        soc = self._batterie_soc_pct()
        basis = self.spitzenkappung.get("basis_pct")
        if soc is None or basis is None or soc <= float(basis) + 0.5:
            return laden
        luft = max(0.0, (self._entlade_max_kw() or 0.0) + batt)
        ac = float(self._config.get(CONF_INVERTER_AC_LIMIT_KW) or 0.0)
        pv = compute_pv_now_kw(self._hass, self._config)
        if ac > 0 and pv is not None:
            # AC-Abgabe jetzt: PV minus Laden plus Entladen.
            luft = min(luft, max(0.0, ac - (pv - batt)))
        return luft

    # ------------------------------------------------------------------
    # Heizstab — zweite Senke neben der Batterie
    # ------------------------------------------------------------------
    def _heizstab_grenze_kw(self) -> float:
        """Die Einspeisegrenze, auf die der Heizstab regelt.

        Dieselbe Schranke wie im LP (schedule.py): die konfigurierte
        Einspeisegrenze, sonst die AC-Grenzleistung abzüglich 0,5 kW — ohne
        Netzbetreiber-Grenze begrenzt allein der Wechselrichter, und alles
        darüber wäre abgeregelt.
        """
        enabled = bool(
            self._config.get(CONF_GRID_EXPORT_LIMIT_ENABLED, DEFAULT_GRID_EXPORT_LIMIT_ENABLED)
        )
        try:
            limit_kw = float(
                self._config.get(CONF_GRID_EXPORT_LIMIT_KW, DEFAULT_GRID_EXPORT_LIMIT_KW) or 0.0
            )
        except (TypeError, ValueError):
            limit_kw = 0.0
        if enabled and limit_kw > 0:
            return limit_kw
        ac = (
            self._config.get(CONF_INVERTER_AC_LIMIT_KW)
            or self._config.get("schedule_ac_limit_kw")
            or self._config.get(CONF_PV_PEAK_KWP)
        )
        try:
            ac_kw = float(ac) if ac else DEFAULT_AC_LIMIT_KW
        except (TypeError, ValueError):
            ac_kw = DEFAULT_AC_LIMIT_KW
        return max(0.5, ac_kw - 0.5)

    def _batterie_gesaettigt(self) -> bool:
        """Kann die Batterie gerade nichts (mehr) aufnehmen?

        Dann ist der Heizstab auch bei Batterie-Vorrang an der Reihe. Ein
        nicht steuerbarer Treiber zählt als gesättigt — sein Ladelimit lässt
        sich nicht anheben, der Überschuss ginge sonst verloren.
        """
        if not self._supported:
            return True
        action = self.last_action
        if (
            action is not None
            and action.kind == "release"
            and action.reason == RELEASE_GRUND_BATTERIE_VOLL
        ):
            # Nur die volle Batterie zählt. Bis 2.1.1-dev25 galt JEDE Freigabe
            # als gesättigt — auch die für die Entladung fürs Haus, bei der
            # die Batterie Platz hat. Dann entfiel der Deckel, und der
            # Heizstab durfte ungeplanten Überschuss ganz nehmen, der der
            # Batterie anteilig zusteht.
            return True
        return self._ladelimit_am_maximum

    def _heizstab_vorrang_frei(self) -> bool:
        """Darf der Heizstab jetzt Überschuss aufnehmen?

        Immer, sobald einer da ist — begrenzt wird er nicht über die
        Reihenfolge, sondern über seinen Anteil (``_heizstab_deckel_kw``).
        Das alte „erst die Batterie, dann der Heizstab" ist darin enthalten:
        Bei fast leerer Batterie ist sein Anteil null.
        """
        return self._heizstab is not None

    def _batterie_soc_pct(self) -> float | None:
        """Ladestand für die Aufteilung; None, wenn nicht lesbar."""
        entity = self._config.get(CONF_BATTERY_SOC_SENSOR)
        if not entity:
            return None
        try:
            state = self._hass.states.get(entity)
        except Exception:  # noqa: BLE001
            return None
        if state is None:
            return None
        try:
            return float(state.state)
        except (TypeError, ValueError):
            return None

    def _heizstab_deckel_kw(self) -> float | None:
        """Anteil des Heizstabs am Überschuss — None heißt „kein Deckel".

        Batterie und Heizstab teilen sich den Überschuss, gewichtet nach
        dem Ladestand:
        Unter ``HEIZSTAB_TEILUNG_SOC_LEER_PCT`` bekommt die Batterie alles —
        ihre Energie trägt durch die Nacht, die Wärme nicht. Ab
        ``HEIZSTAB_TEILUNG_SOC_VOLL_PCT`` ist es die Hälfte, dazwischen
        linear. Ist die Batterie gesättigt oder der Ladestand unbekannt,
        entfällt der Deckel — der Überschuss soll nicht verfallen.
        """
        hz = self._heizstab
        if hz is None or not hz.enabled:
            return None
        if self._batterie_gesaettigt():
            return None
        soc = self._batterie_soc_pct()
        if soc is None:
            return None
        spanne = HEIZSTAB_TEILUNG_SOC_VOLL_PCT - HEIZSTAB_TEILUNG_SOC_LEER_PCT
        if spanne <= 0:
            anteil = HEIZSTAB_TEILUNG_MAX_ANTEIL
        else:
            anteil = (soc - HEIZSTAB_TEILUNG_SOC_LEER_PCT) / spanne
            anteil = max(0.0, min(1.0, anteil)) * HEIZSTAB_TEILUNG_MAX_ANTEIL
        # Oberhalb der Vollmarke steigt der Anteil weiter bis auf alles: Je
        # näher die Batterie an 100 %, desto weniger nimmt sie noch auf, und
        # desto weniger ist ihr zu reservieren.
        rest_spanne = 100.0 - HEIZSTAB_TEILUNG_SOC_VOLL_PCT
        if soc > HEIZSTAB_TEILUNG_SOC_VOLL_PCT and rest_spanne > 0:
            darueber = min(1.0, (soc - HEIZSTAB_TEILUNG_SOC_VOLL_PCT) / rest_spanne)
            anteil = HEIZSTAB_TEILUNG_MAX_ANTEIL + darueber * (
                1.0 - HEIZSTAB_TEILUNG_MAX_ANTEIL
            )
        return round(hz.max_kw * anteil, 3)

    def _heizstab_plan_kw(self, schedule_state: dict | None, now: datetime) -> float:
        """Wärme, die der laufende Fahrplan-Slot vorsieht (kW). 0 = keine.

        Nur aus einem frischen Plan — ein eingefrorener Runner soll den
        Heizstab nicht stundenlang nach veralteter Prognose heizen lassen.
        Dieselbe Frischeprüfung wie beim Wechselrichter-Teil.
        """
        if not self._plan_is_fresh(schedule_state, now):
            return 0.0
        slot = slot_for((schedule_state or {}).get("slots"), now)
        if slot is None:
            return 0.0
        try:
            waerme = max(0.0, float(slot.get("heizstab") or 0.0))
            battery_p = float(slot.get("battery_p") or 0.0)
        except (TypeError, ValueError):
            return 0.0
        # Die Batterie speist den Heizstab nie. Das Modell hat dafür eine
        # Schranke (chamo/model_lp_highs.py: Wärme nur aus dem PV-Überschuss über dem
        # Hausverbrauch); dies ist die zweite Sicherung dahinter — für einen
        # Plan aus einer älteren Version oder einen, der die Schranke sonst
        # umgeht. Sieht der Slot Wärme UND Entladung vor (battery_p positiv =
        # entladen), gilt die Wärme als nicht geplant: Der Heizstab bekommt
        # dann nur, was die Regel an der Einspeisegrenze als echten Überschuss
        # misst. Grünbach, 14.09.2026: 3,38 kW Wärme neben 2,02 kW Entladung.
        if waerme > 0.0 and battery_p > _EPS_KW:
            _LOGGER.debug(
                "Heizstab: Slot plant %.2f kW Wärme neben %.2f kW Entladung — "
                "Wärme aus der Batterie wird nicht ausgeführt",
                waerme, battery_p,
            )
            return 0.0
        return waerme

    async def _heizstab_schritt(
        self,
        mode: str,
        now: datetime,
        pause_bis: datetime | None,
        schedule_state: dict | None = None,
    ) -> None:
        """Sollwert des Heizstabs für diesen Lauf bestimmen und übergeben.

        Läuft nach dem Wechselrichter-Teil, mit dessen Ergebnis: ob gerade
        entladen wird (dann 0), ob die Batterie gesättigt ist (dann darf der
        Heizstab bei Batterie-Vorrang nachrücken). Mode Aus, Pause und
        Startphase heißen 0 — „wenn die Optimierung aus ist, ist der Heizstab
        aus", auch unter der Mindesttemperatur.

        Sieht der laufende Slot Wärme vor, ist sie die Vorgabe (``plan_kw``);
        sonst bleibt es bei der Regel an der Einspeisegrenze, die ungeplanten
        Überschuss auffängt.
        """
        hz = self._heizstab
        if hz is None or not hz.enabled:
            return
        if self._stillgelegt:
            # Stilllegen hat den Controller selbst schon angehalten
            # (``HeizstabController.stilllegen``) — kein Sollwert mehr.
            return
        try:
            if pause_bis is not None or mode != MODE_EIN:
                await hz.async_set_sollwert(0.0, "Optimierung aus")
                return
            if (now - self._created_at).total_seconds() < STARTUP_GRACE_SECONDS:
                await hz.async_set_sollwert(0.0, "Startphase")
                return
            # Netzladung: Es gibt keinen Überschuss, die Batterie nimmt PV und
            # Netz. Gekauften Strom bekommt der Heizstab nie — die
            # Komfortgrenze (Mindesttemperatur) auch nicht, sie dürfte sonst
            # gegen die Zwangsladung um denselben Netzbezug ringen.
            if self._active_kind == "grid_charge" or (
                self.last_action is not None and self.last_action.kind == "grid_charge"
            ):
                await hz.async_set_sollwert(0.0, "Netzladung — kein Überschuss")
                return
            entladung = self._active_kind == "discharge" or (
                self.last_action is not None and self.last_action.kind == "discharge"
            )
            export = compute_grid_export_kw(self._hass, self._config)
            # Die Batterie speist den Heizstab nie — auch nicht in der
            # Messung. Entlädt sie, fehlt dem Heizstab genau so viel PV,
            # und das zählt wie Netzbezug (HEIZSTAB_BATTERIE_ENTLADUNG_*).
            # Laden zählt NICHT als Überschuss: Das ist der Anteil der
            # Batterie, die Aufteilung regeln Plan und Deckel.
            batterie = compute_battery_now_kw(self._hass, self._config)
            entladung_kw = 0.0
            if batterie is not None and -batterie > HEIZSTAB_BATTERIE_ENTLADUNG_TOLERANZ_KW:
                entladung_kw = -batterie
            if export is not None and entladung_kw > 0.0:
                export -= entladung_kw
            plan_kw = self._heizstab_plan_kw(schedule_state, now)
            soll, grund = hz.regeln(
                entladung=entladung,
                export_kw=export,
                grenze_kw=self._heizstab_grenze_kw(),
                vorrang_frei=self._heizstab_vorrang_frei(),
                deckel_kw=self._heizstab_deckel_kw(),
                plan_kw=plan_kw,
            )
            if entladung_kw > 0.0 and export is not None:
                grund = f"{grund} (Batterie entlädt {entladung_kw:.1f} kW)"
            try:
                vorher = float(getattr(hz, "sollwert_kw", 0.0) or 0.0)
            except (TypeError, ValueError):
                vorher = 0.0
            await hz.async_set_sollwert(soll, grund)
            # Das Auto regelt im selben Lauf auf dieselbe Messung — was der
            # Heizstab gerade dazunahm, ist für das Auto schon weg.
            self._heizstab_zuwachs_kw = max(0.0, float(soll) - vorher)
        except Exception:  # noqa: BLE001 — der Heizstab darf den Takt nie kippen
            _LOGGER.exception("Executor: Heizstab-Schritt fehlgeschlagen")
            # Ohne gültige Regelung kein Sollwert: sonst hielte der 20-s-Takt
            # den letzten Wert am Leben, bis die Altersfrist greift.
            try:
                await hz.async_set_sollwert(0.0, "Regelung fehlgeschlagen")
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Heizstab: 0 nach Fehler nicht gesetzt", exc_info=True)

    # ------------------------------------------------------------------
    # Auto als Batterie (Beta, ambibox/auto_batterie.py)
    # ------------------------------------------------------------------
    def _auto_controller(self):
        """(Controller, Einstellung) — der Controller auch bei ungültiger
        oder abgeschalteter Einstellung, damit ``_auto_schritt`` eine
        laufende Automatik dann beenden kann."""
        from .ambibox.auto_batterie import einstellung
        from .power_readings import finde_ambibox

        e = einstellung(self._config)
        try:
            return finde_ambibox(self._hass, self._config), e
        except Exception:  # noqa: BLE001
            return None, e

    def _auto_im_netzmodus(self):
        controller, e = self._auto_controller()
        if controller is None or not e.gueltig:
            return None
        if getattr(controller, "_auto_modus", None) != "netz":
            return None
        return controller

    def _auto_netz_last_kw(self) -> float:
        """Was das Auto gerade aus dem Netz lädt (Sollwert oder Messung, das
        Größere) — 0, wenn es nicht im Netzmodus ist."""
        controller = self._auto_im_netzmodus()
        if controller is None:
            return 0.0
        try:
            soll = float(getattr(controller, "_auto_soll_kw", 0.0) or 0.0)
            z = controller.zustand
            ist = float(z.leistung_kw or 0.0) if z.richtung == "laden" else 0.0
        except (TypeError, ValueError, AttributeError):
            return 0.0
        return max(0.0, soll, ist)

    def _auto_entlastung_kw(self) -> float | None:
        """Entladedeckel der Hausbatterie, solange das Auto aus dem Netz lädt
        (oder laden will, ``_auto_netz_angefragt``).

        Die Hausbatterie deckt dann nur das Haus: Netzbezug + Entladung −
        Ladeleistung des Autos. None = keine Netzladung des Autos.
        """
        controller = self._auto_im_netzmodus()
        if controller is None and not self._auto_netz_angefragt:
            return None
        export = compute_grid_export_kw(self._hass, self._config)
        batt = compute_battery_now_kw(self._hass, self._config)
        if export is None or batt is None:
            # Ohne Messung: halten — lieber das Haus aus dem Netz als das
            # Auto aus der Hausbatterie.
            return 0.0
        auto_laden = 0.0
        if controller is not None:
            z = controller.zustand
            auto_laden = float(z.leistung_kw or 0.0) if z.richtung == "laden" else 0.0
        return round(max(0.0, -export - batt - auto_laden), 2)

    def _zaehlergrenze_kw(self, auto_beteiligt: bool) -> float | None:
        """Grenze am Zähler für Netzladung von Hausbatterie und Auto.

        Die Netzgrenze des Netzladens, und die Spitzenkappung (− 0,3 kW) —
        für die Hausbatterie mit deren Batterie-Stufe, sobald das Auto aus
        dem Netz lädt aber schon mit dem bloßen Schalter: Sonst nahm das
        Auto die ganze Grenze der Spitzenkappung, und die Hausbatterie, die
        sie ohne Batterie-Stufe nicht kannte, lud ungekürzt daneben.
        Dieselbe Grenze für beide, damit der Vorrang des Autos aufgeht.
        """
        grenzen = []
        if spitzenkappung_batterie_aktiv(self._config, self._inverter) or (
            auto_beteiligt and self._spitzenkappung_an()
        ):
            grenzen.append(max(0.0, self._grenze_jetzt_kw()[0] - SICHERHEIT_KW))
        netzgrenze = netzladen_netzgrenze_kw(self._config) or None
        if netzgrenze:
            grenzen.append(float(netzgrenze))
        return min(grenzen) if grenzen else None

    def _auto_netz_obergrenze_kw(
        self, ist_laden_kw: float, vorrang: bool = True
    ) -> float | None:
        """Platz für das Netzladen des Autos unter der Zählergrenze.

        Lädt die Hausbatterie gerade aus dem Netz, hat das Auto Vorrang:
        Mit ``vorrang`` zählt ihr Anteil als frei — das ist, was das Auto
        bekommt, sobald sie Platz gemacht hat (``_auto_netz_vorrang_kw``).
        Ohne ``vorrang`` nur, was neben dem in diesem Lauf geschriebenen
        Befehl der Hausbatterie frei ist: Sie gibt erst im nächsten Lauf
        nach, und bis dahin lägen beide über der Grenze (bis 2.1.105 ein
        Lauf mit Haus + Hausbatterie + Auto am Zähler).
        """
        grenze = self._zaehlergrenze_kw(auto_beteiligt=True)
        if grenze is None:
            return None
        if self._active_kind == "grid_charge":
            haus = compute_house_load_kw(self._hass, self._config)
            pv = compute_pv_now_kw(self._hass, self._config)
            if haus is not None:
                batterie = 0.0 if vorrang else float(self._written_grid_charge_kw or 0.0)
                return grenze - max(0.0, haus + batterie - (pv or 0.0))
        export = compute_grid_export_kw(self._hass, self._config)
        if export is None:
            return 0.0
        return grenze + export + max(0.0, ist_laden_kw)

    def _auto_netz_wartet(self, controller, e, soc: float) -> str | None:
        """Warum das Laden aus dem Netz gerade nicht laufen darf, oder None.

        Die Hausbatterie darf das Auto nie laden (Entscheidung des
        Betreibers): mit Deckel-Treiber erst, wenn der Deckel-Schritt dieses
        Laufs sie gedeckelt hat (der Lauf davor fragt an); während einer
        Netzladung der Hausbatterie entlädt sie nicht. Ohne Deckel nur,
        solange sie gemessen nicht entlädt — auch vor dem ersten Start (bis
        2.1.105 erst im laufenden Netzmodus: jeder Start lud das Auto 30 s
        aus der Hausbatterie, nach jeder Sperre wieder); entlädt sie während
        des Ladens, 20 Läufe Sperre.

        Nur aufrufen, wenn das Laden sonst starten könnte — eine Anfrage
        stellt den Deckel.
        """
        if self._active_kind == "grid_charge":
            return None
        if getattr(self._inverter, "supports_discharge_limit", False):
            if self._auto_deckel_lauf:
                return None
            if self._active_kind in ("release", "charge_limit"):
                self._auto_netz_angefragt = True
                return "wartet auf den Entladedeckel der Hausbatterie"
            return "Hausbatterie ist nicht gedeckelt"
        if self._auto_netz_sperre > 0:
            self._auto_netz_sperre -= 1
            return "Hausbatterie entlädt und lässt sich nicht deckeln"
        batt = compute_battery_now_kw(self._hass, self._config)
        if batt is None:
            return "Batterieleistung nicht lesbar"
        if -batt > 0.1:
            if getattr(controller, "_auto_modus", None) == "netz":
                self._auto_netz_sperre = 20
            return "Hausbatterie entlädt und lässt sich nicht deckeln"
        return None

    async def _auto_schritt(
        self,
        mode: str,
        now: datetime,
        pause_bis: datetime | None,
        schedule_state: dict | None,
    ) -> None:
        """Sollwert fürs Auto bestimmen — nach Wechselrichter und Heizstab."""
        from .ambibox.auto_batterie import Entscheidung, entscheiden

        controller, e = self._auto_controller()
        # Jeder Lauf bestimmt den Vorrang neu; jeder frühe Ausstieg heißt 0.
        self._auto_netz_vorrang_kw = 0.0
        if controller is None:
            self._auto_netz_angefragt = False
            return
        try:
            if self._stillgelegt or pause_bis is not None or mode != MODE_EIN:
                self._auto_netz_angefragt = False
                await controller.async_auto_aus("Optimierung aus")
                return
            if not e.gueltig:
                # Abgeschaltet oder ungültig gespeichert: Eine laufende
                # Automatik endet aktiv (bis 2.1.104 schrieb der Keepalive
                # den letzten Sollwert weiter, auch im Modus Aus).
                self._auto_netz_angefragt = False
                if controller.auto_aktiv:
                    await controller.async_auto_aus("Auto als Batterie abgeschaltet")
                return
            if (now - self._created_at).total_seconds() < STARTUP_GRACE_SECONDS:
                return
            if not controller.auto_verfuegbar or controller.manuell_aktiv:
                self._auto_netz_angefragt = False
                if controller.auto_aktiv and not controller.manuell_aktiv:
                    await controller.async_auto_aus("Auto abgesteckt oder nicht steuerbar")
                return
            if not self._plan_is_fresh(schedule_state, now):
                self._auto_netz_angefragt = False
                await controller.async_auto_aus("Kein frischer Fahrplan")
                return
            slot = slot_for((schedule_state or {}).get("slots"), now) or {}
            try:
                plan_auto_p = float(slot["auto_p"]) if slot.get("auto_p") is not None else None
            except (TypeError, ValueError):
                plan_auto_p = None
            z = controller.zustand
            ist = float(z.leistung_kw or 0.0)
            ist = ist if z.richtung == "laden" else (-ist if z.richtung == "entladen" else 0.0)
            soc = float(z.soc_pct)
            war_modus = getattr(controller, "_auto_modus", None)
            erzwungen = self._active_kind == "discharge"
            unter_min = soc < e.min_pct + (1.0 if war_modus == "netz" else 0.0)
            export = compute_grid_export_kw(self._hass, self._config)
            if export is not None:
                export -= self._heizstab_zuwachs_kw

            def _entscheiden(obergrenze, netz_wartet):
                return entscheiden(
                    e,
                    soc_pct=soc,
                    auto_ist_kw=ist,
                    export_kw=export,
                    batterie_kw=compute_battery_now_kw(self._hass, self._config),
                    haus_kw=compute_house_load_kw(self._hass, self._config),
                    pv_kw=compute_pv_now_kw(self._hass, self._config),
                    plan_auto_p=plan_auto_p,
                    entladung_erzwungen=erzwungen,
                    min_laden_kw=z.min_charge_kw,
                    max_laden_kw=z.max_charge_kw,
                    max_entladen_kw=z.max_discharge_kw if z.bidirektional_faehig else 0.0,
                    netz_obergrenze_kw=obergrenze,
                    war_modus=war_modus,
                    netz_wartet=netz_wartet,
                )

            if not unter_min:
                self._auto_netz_angefragt = False
                ent = _entscheiden(None, None)
            else:
                # Erst rechnen, ob das Laden aus dem Netz überhaupt starten
                # könnte (Mindestleistung der Box, Platz unter der Grenze —
                # mit Vorrang vor der Netzladung der Hausbatterie). Nur dann
                # Deckel anfragen bzw. Platz verlangen: Bis 2.1.105 stand die
                # Anfrage auch, wenn das Auto danach aus einem anderen Grund
                # nicht lud, und der Deckel wechselte alle 30 s zwischen
                # gesetzt und aufgehoben.
                vorab = _entscheiden(self._auto_netz_obergrenze_kw(max(0.0, ist)), None)
                if vorab.modus != "netz":
                    self._auto_netz_angefragt = False
                    ent = vorab
                else:
                    self._auto_netz_vorrang_kw = vorab.kw
                    netz_wartet = self._auto_netz_wartet(controller, e, soc)
                    if netz_wartet is None:
                        self._auto_netz_angefragt = False
                    ent = _entscheiden(
                        self._auto_netz_obergrenze_kw(max(0.0, ist), vorrang=False),
                        netz_wartet,
                    )
                    if (
                        ent.modus != "netz" and netz_wartet is None
                        and self._active_kind == "grid_charge"
                    ):
                        # Platz wäre da, sobald die Hausbatterie nachgibt —
                        # das tut sie im nächsten Lauf.
                        ent = Entscheidung(0.0, "ruhe", (
                            f"Unter {e.min_pct:.0f} % — wartet, bis die Netzladung "
                            "der Hausbatterie Platz macht"
                        ))
            await controller.async_auto_setzen(ent.kw, ent.modus, ent.grund)
        except Exception:  # noqa: BLE001 — das Auto darf den Takt nie kippen
            _LOGGER.exception("Executor: Auto-Schritt fehlgeschlagen")
            import sys

            controller.auto_melden("regelung", {"fehler": type(sys.exc_info()[1]).__name__})
            try:
                await controller.async_auto_aus("Regelung fehlgeschlagen")
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Auto: Ende nach Fehler fehlgeschlagen", exc_info=True)

    def _spitzenkappung_an(self) -> bool:
        try:
            from .spitzenkappung import CONF_SPITZENKAPPUNG_ENABLED
            return bool(self._config.get(CONF_SPITZENKAPPUNG_ENABLED))
        except Exception:  # noqa: BLE001
            return False

    # ------------------------------------------------------------------
    # Fahrplan-Frische
    # ------------------------------------------------------------------
    def _plan_is_fresh(self, schedule_state: dict | None, now: datetime) -> bool:
        """Brauchbarer Fahrplan: verfügbar und jünger als der Failsafe-Horizont.

        Wichtig gegen einen eingefrorenen Runner: dessen letztes Ergebnis
        bleibt in hass.data „verfügbar“ stehen — die Slots reichen 36 Stunden
        weit, ohne Frische-Prüfung würde der Executor stundenlang einen
        veralteten Plan fahren.
        """
        if not schedule_state or not schedule_state.get("available"):
            return False
        raw = schedule_state.get("last_run")
        if raw:
            try:
                age = now - datetime.fromisoformat(raw)
                return age < timedelta(minutes=SCHEDULE_FAILSAFE_MINUTES)
            except (TypeError, ValueError):
                pass
        # Runner setzt last_run immer — ohne Zeitstempel nicht bewertbar,
        # verfügbar zählt dann als frisch.
        return True

    # ------------------------------------------------------------------
    # Ausführung (nur hier wird geschrieben — ausschließlich via InverterBase)
    # ------------------------------------------------------------------
    async def _apply_release(self, status_text: str, deckel_folgt: bool = False) -> None:
        """Freigeben; ``deckel_folgt``: der Schritt der Spitzenkappung kommt
        im selben Lauf und kümmert sich um den Deckel (``async_release``)."""
        if self._active_kind == "release":
            self.last_status = status_text
            return
        # setzt last_write_ok selbst
        ok = await self.async_release(deckel_aufheben=not deckel_folgt)
        self.last_status = (
            f"{status_text} — Wechselrichter freigegeben"
            if ok
            else f"Schreibfehler: Freigabe fehlgeschlagen ({status_text})"
        )

    async def _apply_charge_limit(self, action: PlanAction) -> None:
        # Wechsel von Einspeisung auf keine Einspeisung → erzwungene
        # Entladung zuerst stoppen (stop_forcible stellt bei Huawei auch das
        # Ladelimit auf Maximum zurück; direkt danach wird der Planwert gesetzt).
        if self._active_kind == "grid_charge":
            if not await self._netzladung_beenden("Ladelimit"):
                return
        # Nach einer GESCHEITERTEN Freigabe (Guard 3, Failsafe, Not-Aus,
        # Fremdeingriff) steht ``_active_kind`` auf None und
        # ``_release_pending`` auf True — eine Zwangsentladung oder
        # -ladung kann noch laufen. Ein Ladelimit stoppt sie nicht, und
        # mit ``_active_kind = "charge_limit"`` fielen Not-Aus und Guard 3
        # aus. Also auch dann zuerst stoppen.
        if self._active_kind == "discharge" or (
            self._active_kind is None and self._release_pending
        ):
            gestoppt = await self._inverter.async_stop_forcible()
            self._deckel_nach_stopp(gestoppt)
            if not gestoppt:
                # Ergebnis nicht ignorieren: sonst wird gleich ein Ladelimit
                # geschrieben und ``_active_kind`` auf "charge_limit" gesetzt,
                # während die Zwangsentladung weiterläuft — ein Ladelimit
                # stoppt sie nicht. Sie liefe dann unbeobachtet bis zum
                # geräteseitigen Ziel-Ladestand. Also abbrechen, in der
                # Entladung bleiben und im nächsten Lauf erneut versuchen.
                self.write_failures += 1
                self.last_write_ok = False
                self._notify_failure("release")
                _LOGGER.warning(
                    "Executor: Entladung vor dem Ladelimit zu stoppen ist "
                    "fehlgeschlagen — Ladelimit wird nicht geschrieben"
                )
                self.last_status = (
                    "Schreibfehler: Entladung konnte nicht gestoppt werden — "
                    "wird wiederholt"
                )
                return
            self._written_discharge_kw = None
            self._written_target_soc = None
            # Gestoppt ist gestoppt — auch wenn das Ladelimit gleich an der
            # Bremse hängt oder scheitert. Sonst stoppte jeder Folgelauf
            # erneut (Huawei: Ladelimit jedes Mal auf Maximum), der Not-Aus
            # überwachte eine Entladung, die es nicht mehr gibt, und der
            # Heizstab bliebe wegen „Entladung" auf 0.
            self._active_kind = "release"
            self._release_pending = False

        ziel, grund = await self._resolve_charge_limit(action.power_kw)

        kind_change = self._active_kind != "charge_limit"
        if (
            not kind_change
            and self._written_charge_limit_kw is not None
            and abs(ziel - self._written_charge_limit_kw) <= EXECUTOR_CHARGE_DEADBAND_KW
        ):
            self.last_status = (
                f"Laden begrenzt auf {self._written_charge_limit_kw:.2f} kW ({grund}, unverändert)"
            )
            return

        if self._bremse_greift("charge_limit"):
            self.last_status = (
                f"Ladelimit {ziel:.2f} kW nicht gesetzt — nächster Versuch in "
                f"{self._write_retry_wait + 1} Läufen"
            )
            return

        if self._stillgelegt_abbruch():
            return
        ok = await self._inverter.async_set_charge_limit(ziel)
        self.last_write_ok = ok
        self._write_quittieren(ok, "charge_limit")
        if ok:
            self._active_kind = "charge_limit"
            self._written_charge_limit_kw = ziel
            self.last_status = f"Laden begrenzt auf {ziel:.2f} kW ({grund})"
        else:
            self.write_failures += 1
            self._notify_failure("charge_limit")
            self.last_status = f"Schreibfehler: Ladelimit {ziel:.2f} kW nicht gesetzt"
            _LOGGER.warning("Executor: Ladelimit %.2f kW nicht gesetzt", ziel)

    async def _netzladung_beenden(self, wofuer: str) -> bool:
        """Laufende Netzladung stoppen, bevor ein anderer Befehl kommt.

        Wie beim Wechsel aus der Entladung: Ein Ladelimit oder ein
        Entladebefehl hält eine Zwangsladung nicht sicher an — sie liefe bis
        zum Ziel-Ladestand weiter und kaufte Strom, den der Plan nicht mehr
        will. Scheitert der Stopp, bleibt es bei der Netzladung, und der
        nächste Lauf versucht es erneut.
        """
        if await self._inverter.async_stop_forcible():
            self._deckel_nach_stopp(True)
            self._written_grid_charge_kw = None
            self._written_target_soc = None
            # Gestoppt — scheitert der folgende Befehl, darf der Zustand
            # nicht auf „Netzladung" stehen bleiben (Heizstab: „Netzladung —
            # kein Überschuss", jeder Folgelauf stoppte erneut).
            self._active_kind = "release"
            self._release_pending = False
            return True
        self.write_failures += 1
        self.last_write_ok = False
        self._notify_failure("release")
        _LOGGER.warning(
            "Executor: Netzladung vor %s zu stoppen ist fehlgeschlagen", wofuer
        )
        self.last_status = (
            "Schreibfehler: Netzladung konnte nicht gestoppt werden — wird wiederholt"
        )
        return False

    async def _apply_grid_charge(self, action: PlanAction) -> None:
        """„Aus dem Netz laden": Batterie mit der geplanten Leistung laden.

        Die Leistung ist die ganze geplante Ladeleistung — PV und Netz
        zusammen, das Gerät nimmt zuerst die PV und den Rest aus dem Netz.
        Gedeckelt durch die Ladeleistung des Geräts (bzw. die konfigurierte
        Batterieleistung). Das Ziel ist der Ladestand am Slotende aus dem Plan,
        wie bei der Entladung — eine eigene Obergrenze gibt es nicht.

        Mit einer Netzgrenze (``netzladen_netzgrenze_kw``) wird die Leistung
        in jedem Lauf an der GEMESSENEN Hauslast und PV nachgeführt:
        Batterie ≤ Grenze − Haus + PV. Kommt weniger Sonne als geplant oder
        läuft der Herd, lädt die Batterie langsamer, statt dass der Zähler
        über die Grenze geht. Fehlt die Hauslast, gilt die des Plans.

        Ein Treiber ohne Netzladen bekommt stattdessen das Ladelimit: Der Plan
        enthält Netzladung nur, wenn der Treiber sie kann, aber ein Plan aus
        der Zeit davor soll nicht zu einem Fehler führen.
        """
        if not getattr(self._inverter, "supports_grid_charge", False):
            await self._apply_charge_limit(
                PlanAction(
                    "charge_limit",
                    power_kw=action.power_kw,
                    slot_t=action.slot_t,
                    consumption_kw=action.consumption_kw,
                )
            )
            return
        if self._active_kind == "discharge":
            gestoppt = await self._inverter.async_stop_forcible()
            self._deckel_nach_stopp(gestoppt)
            if not gestoppt:
                self.write_failures += 1
                self.last_write_ok = False
                self._notify_failure("release")
                self.last_status = (
                    "Schreibfehler: Entladung konnte nicht gestoppt werden — wird wiederholt"
                )
                return
            self._written_discharge_kw = None
            self._written_target_soc = None
            self._active_kind = "release"
            self._release_pending = False

        cap = self._inverter.get_charge_limit_max_kw()
        if cap is None:
            cap = float(
                self._config.get(CONF_DISCHARGE_POWER_KW, DEFAULT_DISCHARGE_POWER_KW)
                or 0.0
            ) or None
        power = max(0.0, action.power_kw)
        if cap is not None:
            power = min(power, cap)
        # Mit der Batterie-Stufe der Spitzenkappung darf auch eine Netzladung
        # den Zähler nicht über deren Grenze heben — sonst schüfe gerade das
        # Nachladen der Reserve die Spitze, gegen die sie vorsorgt.
        # Lädt das Auto unter seinem Mindestladezustand aus dem Netz (oder
        # will es), hat es Vorrang: Die Hausbatterie bekommt nur den Rest
        # der Grenze, die das Auto auch sieht (``_zaehlergrenze_kw``).
        auto_kw = max(self._auto_netz_last_kw(), self._auto_netz_vorrang_kw)
        netzgrenze = self._zaehlergrenze_kw(auto_beteiligt=auto_kw > 0)
        grenz_text = ""
        if netzgrenze is not None:
            haus = compute_house_load_kw(self._hass, self._config)
            if haus is None:
                haus = float(action.consumption_kw or 0.0)
            pv = compute_pv_now_kw(self._hass, self._config) or 0.0
            erlaubt = max(0.0, netzgrenze - haus + pv - auto_kw)
            if erlaubt < power:
                power = erlaubt
                grenz_text = f", Netzbezug ≤ {netzgrenze:.1f} kW"
        ziel_soc = action.target_soc

        kind_change = self._active_kind != "grid_charge"
        power_same = (
            self._written_grid_charge_kw is not None
            and abs(power - self._written_grid_charge_kw) <= EXECUTOR_DISCHARGE_DEADBAND_KW
        )
        soc_same = ziel_soc is None or (
            self._written_target_soc is not None
            and abs(ziel_soc - self._written_target_soc) < EXECUTOR_TARGET_SOC_DEADBAND_PCT
        )
        soc_text = f" bis {ziel_soc:.0f} %" if ziel_soc is not None else ""
        if not kind_change and power_same and soc_same:
            self.last_status = (
                f"Netzladung {self._written_grid_charge_kw:.2f} kW{soc_text} (unverändert)"
            )
            return

        if self._bremse_greift("grid_charge"):
            self.last_status = (
                f"Netzladung {power:.2f} kW nicht gesetzt — nächster Versuch in "
                f"{self._write_retry_wait + 1} Läufen"
            )
            return

        if self._stillgelegt_abbruch():
            return
        ok = await self._inverter.async_set_grid_charge(power, target_soc=ziel_soc)
        self.last_write_ok = ok
        self._write_quittieren(ok, "grid_charge")
        if ok:
            # Neuer Befehl (Artwechsel oder neues Ziel): das Gerät braucht
            # wieder seine Anlaufzeit, und ein „am Ziel" gilt nicht mehr. Eine
            # bloße Nachführung der Leistung (Netzgrenze, Spitzenkappung —
            # sie folgt der gemessenen Hauslast) ist kein neuer Befehl: Sonst
            # setzte jede Laständerung über 0,2 kW den Anlauf zurück, und die
            # Kontrolle käme genau dort nie zum Zählen, wo die Grenze bindet.
            if kind_change or not soc_same:
                self._netzladung_ziel_erreicht = False
                self._netzladung_anlauf = 0
            self._active_kind = "grid_charge"
            self._written_grid_charge_kw = power
            self._written_target_soc = ziel_soc
            self.last_status = f"Netzladung {power:.2f} kW{soc_text} (Plan aus PV und Netz{grenz_text})"
        else:
            self.write_failures += 1
            self._notify_failure("grid_charge")
            self.last_status = f"Schreibfehler: Netzladung {power:.2f} kW nicht gesetzt"
            _LOGGER.warning("Executor: Netzladung %.2f kW nicht gesetzt", power)

    async def _resolve_charge_limit(self, plan_kw: float) -> tuple[float, str]:
        """Zielwert für das Ladelimit: Fahrplanwert oder Guard-1-Anpassung.

        Guard 1 läuft nur mit aktivierter Einspeisegrenze. Er rechnet
        schrittweise vom aktuell gesetzten Limit aus weiter — bei aktiver
        Abregelung ist die gemessene PV bereits beschnitten, „PV − Hauslast −
        Grenze“ fiele systematisch zu klein aus und würde im nächsten Takt
        wieder kleben.
        """
        enabled = bool(
            self._config.get(
                CONF_GRID_EXPORT_LIMIT_ENABLED, DEFAULT_GRID_EXPORT_LIMIT_ENABLED
            )
        )
        limit_kw = float(
            self._config.get(CONF_GRID_EXPORT_LIMIT_KW, DEFAULT_GRID_EXPORT_LIMIT_KW)
            or 0.0
        )
        if not enabled or limit_kw <= 0:
            return plan_kw, "Planwert"

        export = compute_grid_export_kw(self._hass, self._config)
        if export is None:
            # Ohne Netz-Messwert kein Guard — fail-open auf den Planwert.
            return plan_kw, "Planwert (Netz-Messwert fehlt)"

        aktuell = await self._inverter.async_get_charge_limit_kw()
        basis = aktuell
        if basis is None:
            basis = self._written_charge_limit_kw
        if basis is None:
            basis = plan_kw

        if export >= limit_kw - GUARD_EXPORT_STICKY_BAND_KW:
            # Klebt am Limit (oder liegt darüber) → ein Schritt hoch. Deckt
            # alle drei Fälle ab: aktuell > Plan → aktuell + Schritt;
            # aktuell == Plan → + Schritt; Plan > aktuell → Planwert.
            # Guard 1 wartet auf nichts mehr: Heizstab und Batterie regeln
            # im selben Lauf hoch, der Heizstab nur bis zu seinem Anteil
            # (_heizstab_deckel_kw). Bis 2.1.1-dev4 gab es hier einen
            # Wartezweig für den Heizstab-Vorrang — der Schalter ist entfallen.
            neu = max(plan_kw, basis + GUARD_CHARGE_STEP_KW)
            self._guard_einschwing_laeufe = HEIZSTAB_EINSCHWING_LAEUFE
            max_kw = self._inverter.get_charge_limit_max_kw()
            if max_kw is not None:
                neu = min(neu, max_kw)
                self._ladelimit_am_maximum = neu >= max_kw - 0.01
            else:
                self._ladelimit_am_maximum = False
            return neu, "Guard 1: Einspeisung am Limit — Ladelimit angehoben"
        self._ladelimit_am_maximum = False
        if export >= 0 and self._guard_einschwing_laeufe > 0:
            # Der Wechselrichter führt die PV nach dem letzten Schritt noch
            # nach. Zusammen mit der Rücknahme des Heizstabs verschwände
            # sonst mehr Last, als tatsächlich fehlt — genau das hat die
            # Anlage in Grünbach zwischen 0 und 2 kW pendeln lassen.
            self._guard_einschwing_laeufe -= 1
            return basis, "Guard 1: Nachführung abwarten"
        if export < limit_kw - GUARD_EXPORT_RELEASE_KW:
            # Reicht schon die ganze PV-Leistung nicht an die Grenze heran,
            # kann auch Ladelimit 0 keine Abregelung auslösen — die
            # Rücknahme in Schritten schützt dann nichts. Ohne diese Abkürzung
            # lief sie nach Sonnenuntergang vom freigegebenen Maximum in fünf
            # Schreibvorgängen auf 0 (6 → 3 → 1,5 → 0,75 → 0,25 → 0).
            pv = compute_pv_now_kw(self._hass, self._config)
            if pv is not None and pv < limit_kw - GUARD_EXPORT_RELEASE_KW:
                return plan_kw, "Planwert"
            # Deutlich unter der Grenze → zurück Richtung Fahrplanwert, nie
            # darunter. Je Lauf wird der halbe Abstand abgebaut, mindestens
            # aber ein voller Schritt: das Ziel ist bekannt (siehe
            # GUARD_CHARGE_RELEASE_FACTOR), und mit festen Schritten wäre ein
            # Slot vorbei, bevor sein Planwert wirkt.
            abstand = basis - plan_kw
            schritt = max(abstand * GUARD_CHARGE_RELEASE_FACTOR, GUARD_CHARGE_STEP_KW)
            neu = max(plan_kw, basis - schritt)
            if neu < basis:
                return neu, "Guard 1: Rücknahme Richtung Planwert"
            return neu, "Planwert"
        # Asymmetrisches totes Band (Grenze − 0,3 … − 0,1 kW): nichts tun,
        # das verhindert Pendeln zwischen Anheben und Rücknahme.
        return basis, "Guard 1: totes Band — Ladelimit bleibt"

    async def _apply_discharge(self, action: PlanAction) -> None:
        """Guard 2: erzwungene Entladung an der gemessenen Hauslast nachführen.

        forcible_discharge gibt die Leistung an, die die Batterie abgibt;
        davon deckt der Wechselrichter zuerst den Hausverbrauch, nur der Rest
        wird eingespeist. In battery_p steckt bereits die PROGNOSTIZIERTE
        Hauslast — deshalb grid_p + GEMESSENE Hauslast, nicht battery_p.
        Läuft noch PV, liefert sie einen Teil der Einspeisung selbst und wird
        abgezogen (nachts 0, dann exakt die Formel aus dem Umbauplan).
        """
        if self._active_kind == "grid_charge":
            if not await self._netzladung_beenden("Entladung"):
                return
        ziel_soc = action.target_soc
        soc_jetzt = self._batterie_soc_pct() if ziel_soc is not None else None
        if (
            soc_jetzt is not None
            and math.isfinite(soc_jetzt)
            and soc_jetzt <= ziel_soc - EXECUTOR_ZIEL_SOC_UNTERSCHRITTEN_PCT
        ):
            # Das Ziel ist unterschritten — mehr Entladung wollte der Plan
            # nicht. Freigeben statt weiter einspeisen (siehe Konstante).
            await self._apply_release(f"Ziel-SOC {ziel_soc:.0f} % erreicht")
            return
        haus = compute_house_load_kw(self._hass, self._config)
        haus_quelle = "gemessen"
        if haus is None:
            # Fail-open, geloggt: Rückfall auf die Prognose-Hauslast des Slots.
            haus = float(action.consumption_kw or 0.0)
            haus_quelle = "Prognose (Messwert fehlt)"
            _LOGGER.debug(
                "Executor: Hauslast nicht lesbar — Rückfall auf Prognose %.2f kW", haus
            )
        pv = compute_pv_now_kw(self._hass, self._config) or 0.0

        # Was die Batterie liefern muss, damit die geplante Einspeisung
        # zustande kommt — unabhängig davon, wie der Treiber es entgegennimmt.
        bedarf = (action.power_kw + haus - pv) / GUARD_DISCHARGE_EFFICIENCY
        cap = self._inverter.get_max_discharge_power_kw()
        if cap is None:
            cap = float(
                self._config.get(CONF_DISCHARGE_POWER_KW, DEFAULT_DISCHARGE_POWER_KW)
                or 0.0
            ) or None
        if bedarf < _MIN_DISCHARGE_KW:
            # PV deckt die geplante Einspeisung — keine erzwungene Entladung.
            # Gilt für beide Treiberarten: Ein Netz-Sollwert bei gedecktem
            # Plan hieße, den Netzanschlusspunkt auf genau diesen Export zu
            # zwingen und PV-Überschuss darüber wegzuregeln.
            await self._apply_release("Entladung nicht nötig (PV deckt den Plan)")
            return

        netz_sollwert = bool(
            getattr(self._inverter, "discharge_is_grid_setpoint", False)
        )
        if netz_sollwert:
            # Der Wechselrichter regelt den Netzanschlusspunkt selbst und
            # legt die Hauslast obendrauf — wir geben den Export vor. Reicht
            # die Batterie dafür nicht (cap), sinkt der Export um das
            # Fehlende, statt dass das Gerät still weniger liefert.
            power = action.power_kw
            if cap is not None and bedarf > cap:
                power -= (bedarf - cap) * GUARD_DISCHARGE_EFFICIENCY
        else:
            power = bedarf
            if cap is not None:
                power = min(power, cap)
        power = max(power, 0.0)

        ziel_soc = action.target_soc
        kind_change = self._active_kind != "discharge"
        power_same = (
            self._written_discharge_kw is not None
            and abs(power - self._written_discharge_kw) <= EXECUTOR_DISCHARGE_DEADBAND_KW
        )
        soc_same = ziel_soc is None or (
            self._written_target_soc is not None
            and abs(ziel_soc - self._written_target_soc) < EXECUTOR_TARGET_SOC_DEADBAND_PCT
        )
        if not kind_change and power_same and soc_same:
            self.last_status = (
                f"Entladung {self._written_discharge_kw:.2f} kW auf Ziel-SOC "
                f"{self._written_target_soc:.0f} % (unverändert)"
                if self._written_target_soc is not None
                else f"Entladung {self._written_discharge_kw:.2f} kW (unverändert)"
            )
            return

        if self._bremse_greift("discharge"):
            self.last_status = (
                f"Entladung {power:.2f} kW nicht gesetzt — nächster Versuch in "
                f"{self._write_retry_wait + 1} Läufen"
            )
            return

        if self._stillgelegt_abbruch():
            return
        ok = await self._inverter.async_set_discharge(power, target_soc=ziel_soc)
        self.last_write_ok = ok
        self._write_quittieren(ok, "discharge")
        if ok:
            self._active_kind = "discharge"
            self._written_discharge_kw = power
            self._written_target_soc = ziel_soc
            soc_text = f" auf Ziel-SOC {ziel_soc:.0f} %" if ziel_soc is not None else ""
            if netz_sollwert:
                self.last_status = (
                    f"Einspeisung {power:.2f} kW als Netz-Sollwert{soc_text} "
                    f"(Plan {action.power_kw:.2f} kW; Hauslast {haus:.2f} kW "
                    f"[{haus_quelle}] gleicht der Wechselrichter selbst aus)"
                )
            else:
                self.last_status = (
                    f"Entladung {power:.2f} kW{soc_text} "
                    f"(Plan {action.power_kw:.2f} kW Einspeisung + Hauslast {haus:.2f} kW "
                    f"[{haus_quelle}] − PV {pv:.2f} kW)"
                )
        else:
            self.write_failures += 1
            self._notify_failure("discharge")
            self.last_status = f"Schreibfehler: Entladung {power:.2f} kW nicht gesetzt"
            _LOGGER.warning("Executor: Entladung %.2f kW nicht gesetzt", power)
