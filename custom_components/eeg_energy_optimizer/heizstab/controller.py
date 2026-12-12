"""Heizstab-Steuerung: wann heizt der Heizstab, mit wie viel, und warum.

Der Heizstab ist eine Senke für Überschuss, den weder Batterie noch Netz
aufnehmen. Der Fahrplan kennt diesen Überschuss als Spalte ``discard`` je
Viertelstunde (Prognose, für Anzeige und Bilanz) — geregelt wird aber nach
der MESSUNG, nicht nach der Prognose: Ist die PV real niedriger als geplant,
zöge ein fest geschriebener Sollwert Netzstrom.

Die Regel je Guard-Lauf (30 s), siehe ``naechster_sollwert``:

* Nicht erlaubt (Optimierung aus, Startphase, Entladung) → 0. Fehlt der
  Netz-Messwert, bleibt der Sollwert einen Lauf stehen — erst der zweite
  Aussetzer in Folge heißt 0 (ein einzelner kostete sonst Minuten Wärme).
* Unter der Mindesttemperatur → Vorrang vor der Einspeisung: der Heizstab
  nimmt allen PV-Überschuss, auch den unterhalb der Einspeisegrenze (Regel
  auf „Einspeisung ≈ 0"), aber weder Netz- noch Batteriestrom. Nur wenn
  „auch aus dem Netz heizen" erlaubt ist, läuft er mit voller Leistung —
  dann unterdrückt der Executor derweil jede erzwungene Entladung, sonst
  landete die Batterie im Boiler.
* Maximaltemperatur erreicht → 0 (bis hierher darf geheizt werden), frei erst wieder 3 K darunter.
* Der laufende Fahrplan-Slot sieht Wärme vor → Regel auf „Einspeisung ≈ 0",
  gedeckelt auf die geplante Leistung. Das LP hat die Kilowattstunde dem
  Puffer zugeschlagen, weil die Wärme mehr bringt als die Einspeisung —
  ausgeführt wird sie trotzdem nur so weit, wie die Messung sie hergibt.
  Ist die PV schwächer als prognostiziert, fällt der Sollwert von selbst
  zurück, statt Netzstrom zu verheizen. Unter der Grenze ist der Überschuss
  MESSBAR: Angehoben wird nur um genau ihn (höchstens 0,5 kW je Lauf), bis
  die Einspeisung am Ziel steht — nicht in festen Schritten, sonst pendelt
  der Heizstab um einen Schritt und zieht jeden zweiten Takt Netzstrom
  (Grünbach, 14.09.2026). Dasselbe gilt für das Komfortheizen. Klebt die
  Einspeisung dagegen an der Grenze, ist MEHR Überschuss da als geplant:
  Dann ist der Planwert nur
  die Untergrenze und es gilt die Grenz-Regel mit dem vollen Anteil — sonst
  hielte eine zu niedrige Prognose den Heizstab fest, während der
  Wechselrichter die PV beschneidet.
* Einspeisung klebt an der Grenze → ein Schritt (0,5 kW) hinauf. Die wahre
  Höhe des Überschusses ist dann unsichtbar, der Wechselrichter regelt schon
  ab — deshalb tasten statt springen.
* Netzbezug → sofort 0. Gekaufter Strom ist der eine Fall, der wehtut.
* Einspeisung deutlich unter der Grenze → anteilig hinunter (halbe Lücke),
  und im Takt direkt nach einem Aufwärtsschritt gar nicht: Der
  Wechselrichter führt die PV dann noch nach, die Lücke ist keine. Die volle
  Lücke abzuziehen war falsch, solange Guard 1 dasselbe tut — beide zusammen
  nahmen mehr weg, als fehlte, und der Heizstab pendelte zwischen 0 und
  2 kW (Grünbach, 13.09.2026).
* Dazwischen (totes Band) → halten.

Vorrang gegenüber der Batterie steckt in ``vorrang_frei``: der Executor
gibt den Heizstab frei, wenn er nach der Konfiguration an der Reihe ist —
bei „Überschuss zuerst in den Heizstab" immer, bei Batterie-Vorrang erst,
wenn das Ladelimit am Maximum steht oder die Batterie voll ist. Umgekehrt
wartet Guard 1 (Ladelimit anheben) auf ``gesaettigt``.

Der Heizstab IST eine Variable im LP (``heater_p`` in
``chamo/model_lp_highs.py``, seit 2.1.1-dev2) und geht mit dem Wärmewert in die
Zielfunktion — das Modell wirft Einspeisung bewusst weg, wenn die Wärme mehr
bringt. Die frühere Aussage, Haralds Modell bleibe unverändert, gilt seitdem
nicht mehr; siehe „Heizstab im Optimierungsmodell" in CLAUDE.md. Hier im
Controller steht nur noch die Ausführung: Der Plan sagt, wie viel erlaubt
ist, die Messung, wie viel wirklich da ist.
"""

from __future__ import annotations

import logging
import math
import time
from typing import Any, Callable

from ..const import (
    CONF_HEIZSTAB_ENABLED,
    CONF_HEIZSTAB_HOST,
    CONF_HEIZSTAB_MAX_KW,
    CONF_HEIZSTAB_MINTEMP_C,
    CONF_HEIZSTAB_NETZBEZUG,
    CONF_HEIZSTAB_PORT,
    CONF_HEIZSTAB_WAERMEWERT,
    CONF_HEIZSTAB_MAXTEMP_C,
    CONF_HEIZSTAB_PUFFER_LITER,
    CONF_HEIZSTAB_SPERR_ENTITY,
    DEFAULT_HEIZSTAB_ENABLED,
    DEFAULT_HEIZSTAB_MAX_KW,
    DEFAULT_HEIZSTAB_MINTEMP_C,
    DEFAULT_HEIZSTAB_NETZBEZUG,
    DEFAULT_HEIZSTAB_PORT,
    DEFAULT_HEIZSTAB_WAERMEWERT,
    DEFAULT_HEIZSTAB_MAXTEMP_C,
    DEFAULT_HEIZSTAB_PUFFER_LITER,
    GUARD_EXPORT_RELEASE_KW,
    GUARD_EXPORT_STICKY_BAND_KW,
    HEIZSTAB_EINSCHWING_LAEUFE,
    HEIZSTAB_FOLGT_NICHT_MINUTEN,
    HEIZSTAB_FOLGT_NICHT_TOLERANZ_KW,
    HEIZSTAB_KOMFORT_EXPORT_ZIEL_KW,
    HEIZSTAB_KONFLIKT_MINUTEN,
    HEIZSTAB_KONFLIKT_TOLERANZ_KW,
    HEIZSTAB_MINTEMP_HYSTERESE_K,
    HEIZSTAB_NACHSCHREIBEN_ABSTAND_S,
    HEIZSTAB_NETZ_FEHLT_HALTEN_LAEUFE,
    HEIZSTAB_PLAN_EXPORT_ZIEL_KW,
    HEIZSTAB_RUECKNAHME_ANTEIL,
    HEIZSTAB_SATT_TOLERANZ_KW,
    HEIZSTAB_STEP_KW,
    HEIZSTAB_TEMP_HYSTERESE_K,
    PUFFER_WH_PRO_LITER_KELVIN_EFFEKTIV,
)

_LOGGER = logging.getLogger(__name__)

# Unter dieser Änderung wird nicht sofort geschrieben — der 20-s-Schreiber
# bringt den Wert ohnehin mit dem nächsten Watchdog-Takt.
_SOFORT_SCHREIBEN_AB_KW = 0.05

# So alt darf die letzte Vorgabe des Guard-Laufs höchstens sein, bevor der
# Schreibtakt sie nicht mehr erneuert, sondern 0 schreibt. Der Guard-Lauf
# kommt alle 30 s; 90 s sind drei verpasste Läufe. Ohne diese Schranke hält
# der 20-s-Takt einen Sollwert beliebig lange am Leben, auch wenn niemand
# mehr regelt (Guard-Lauf hängt oder wirft) — der Heizstab heizte dann
# ungeregelt weiter, notfalls aus Netz oder Batterie.
HEIZSTAB_SOLLWERT_MAX_ALTER_S = 90.0


def normalisiere_host(roh: Any) -> str:
    """Aus einer Eingabe die reine Modbus-Adresse machen.

    Der Ohmpilot hat ein Webinterface, also trägt man naheliegend dessen URL
    ein („http://192.168.100.58/"). pymodbus braucht aber Host oder IP allein
    — mit der URL scheitert jeder Verbindungsversuch, und die Meldung
    („Verbindung fehlgeschlagen http://192.168.100.58/:502") liest sich wie
    ein Netzwerkproblem. Deshalb wird hier geschält statt abgelehnt:
    Schema, Pfad, Port-Anhang und Leerzeichen fallen weg.
    """
    text = str(roh or "").strip()
    if not text:
        return ""
    if "//" in text:
        text = text.split("//", 1)[1]
    text = text.split("/", 1)[0].strip()
    if "@" in text:  # user:pass@host
        text = text.rsplit("@", 1)[1]
    # Port abtrennen — aber nicht in einer IPv6-Adresse (die trägt Doppelpunkte
    # und steht dann in eckigen Klammern).
    if text.startswith("["):
        text = text.split("]", 1)[0].lstrip("[")
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    return text


def heizstab_host(config: dict) -> str:
    """Konfigurierte Adresse des Ohmpilot, normalisiert."""
    return normalisiere_host(config.get(CONF_HEIZSTAB_HOST))


def heizstab_enabled(config: dict) -> bool:
    return bool(config.get(CONF_HEIZSTAB_ENABLED, DEFAULT_HEIZSTAB_ENABLED))


def heizstab_max_kw(config: dict) -> float:
    """Maximale Heizstab-Leistung in kW; 0, wenn der Heizstab aus ist.

    Ein leeres Panel-Zahlenfeld kommt als 0 an und heißt „nicht gesetzt":
    dann gilt die Vorgabe, denn ein Heizstab mit 0 kW wäre keiner.
    """
    if not heizstab_enabled(config):
        return 0.0
    try:
        wert = float(config.get(CONF_HEIZSTAB_MAX_KW) or 0.0)
    except (TypeError, ValueError):
        wert = 0.0
    return wert if wert > 0 else DEFAULT_HEIZSTAB_MAX_KW


def heizstab_puffer_liter(config: dict) -> float:
    """Volumen des Puffers in Litern; 0, wenn nicht angegeben."""
    try:
        wert = float(config.get(CONF_HEIZSTAB_PUFFER_LITER) or DEFAULT_HEIZSTAB_PUFFER_LITER)
    except (TypeError, ValueError):
        return DEFAULT_HEIZSTAB_PUFFER_LITER
    return max(0.0, wert)


def heizstab_sperr_entity(config: dict) -> str:
    """Entität, die den Heizstab sperrt; leer, wenn keine gesetzt ist."""
    return str(config.get(CONF_HEIZSTAB_SPERR_ENTITY) or "").strip()


def heizstab_waermewert(config: dict) -> float:
    """Wert einer Kilowattstunde Wärme in EUR/kWh; 0 = unbewertet."""
    if not heizstab_enabled(config):
        return 0.0
    try:
        return max(0.0, float(config.get(CONF_HEIZSTAB_WAERMEWERT) or DEFAULT_HEIZSTAB_WAERMEWERT))
    except (TypeError, ValueError):
        return 0.0


def naechster_sollwert(
    alt_kw: float,
    export_kw: float | None,
    grenze_kw: float,
    max_kw: float,
    vorrang_frei: bool,
    einschwingen: bool = False,
    tasten: bool = True,
) -> tuple[float, str]:
    """Die Überschuss-Regel als reine Funktion (siehe Modul-Docstring).

    ``export_kw`` positiv = Einspeisung, negativ = Bezug, None = kein
    Messwert (→ 0; die Karenz für einen einzelnen Aussetzer liegt im
    Controller, ``_regel``). Liefert den neuen Sollwert in kW und die
    Begründung.

    ``einschwingen`` sagt, dass der letzte Lauf angehoben hat und der
    Wechselrichter die PV noch nachführt. Eine Lücke ist dann kein Beweis für
    einen zu hohen Sollwert, sondern meistens nur Trägheit — sie wird einmal
    übergangen. Netzbezug bleibt davon unberührt (siehe
    ``HEIZSTAB_EINSCHWING_LAEUFE``).

    ``tasten`` sagt, dass ``grenze_kw`` die EINSPEISEGRENZE ist: Klebt die
    Einspeisung dort, regelt der Wechselrichter ab, und die wahre Höhe des
    Überschusses ist unsichtbar — deshalb ein fester Schritt hinauf. Ist das
    Ziel dagegen eine Marke UNTER der Grenze (Komfort, Fahrplan: 0,3 kW), ist
    der Überschuss messbar, und ``tasten=False`` hebt nur um genau ihn an
    (höchstens einen Schritt). Mit dem festen Schritt entstand dort ein
    Grenzzyklus: Einspeisung 0,25 ≥ 0,2 → +0,5 kW → Netzbezug → volle Lücke
    zurück → wieder 0,25 → … Grünbach, 14.09.2026: Ist-Leistung 2,69 ↔
    3,20 kW (genau ein Schritt), jeder zweite Takt rund 0,2 kW Bezug.
    """
    if export_kw is None:
        return 0.0, "kein Netz-Messwert"
    if max_kw <= 0:
        return 0.0, "keine Leistung konfiguriert"
    if export_kw >= grenze_kw - GUARD_EXPORT_STICKY_BAND_KW:
        lage = "an der Grenze" if tasten else "über dem Ziel"
        if not vorrang_frei:
            return alt_kw, f"Einspeisung {lage} — Batterie hat Vorrang"
        if alt_kw >= max_kw - HEIZSTAB_SATT_TOLERANZ_KW:
            return max_kw, f"Einspeisung {lage} — Heizstab am Maximum"
        if tasten:
            neu = min(max_kw, alt_kw + HEIZSTAB_STEP_KW)
            return round(neu, 3), "Einspeisung an der Grenze — Heizstab angehoben"
        # Ziel unter der Einspeisegrenze: Der Überschuss steht in der Messung.
        # Genau ihn nehmen — nicht mehr, sonst kippt die Einspeisung in Bezug,
        # und die Bezugs-Rücknahme unten holt alles wieder zurück (Zyklus).
        # Im Band Ziel − 0,1 … Ziel ist nichts zu holen: stehen bleiben.
        schritt = min(HEIZSTAB_STEP_KW, export_kw - grenze_kw)
        if schritt <= 0.0:
            return alt_kw, "Einspeisung am Ziel — Heizstab bleibt"
        neu = min(max_kw, alt_kw + schritt)
        return round(neu, 3), "Einspeisung über dem Ziel — Heizstab um den Überschuss angehoben"
    if export_kw < grenze_kw - GUARD_EXPORT_RELEASE_KW:
        luecke = grenze_kw - export_kw
        if export_kw < 0:
            # Gekaufter Strom — der eine Fall, der wirklich wehtut: volle
            # Lücke, sofort, ohne Einschwingfrist. Bei einem Ziel von 0,3 kW
            # (Komfort, Fahrplan) ist die Lücke klein und der Heizstab weicht
            # nur zurück; an der Einspeisegrenze wird sie größer als der
            # Sollwert und er geht ganz aus.
            neu = max(0.0, alt_kw - luecke)
        elif einschwingen:
            return alt_kw, "Einspeisung unter der Grenze — Nachführung abwarten"
        else:
            neu = max(0.0, alt_kw - luecke * HEIZSTAB_RUECKNAHME_ANTEIL)
        if neu <= 0.0:
            grund = (
                "Netzbezug — Heizstab aus"
                if export_kw < 0
                else "Einspeisung unter der Grenze — Heizstab aus"
            )
            return 0.0, grund
        return round(neu, 3), "Einspeisung unter der Grenze — Heizstab zurückgenommen"
    return alt_kw, "totes Band — Heizstab bleibt"


class HeizstabController:
    """Hält den Sollwert, die Temperatur-Hysteresen und schreibt an den Treiber.

    ``treiber`` ist ein ``OhmpilotModbus`` (oder None, dann gibt es nichts
    zu schreiben — der Controller rechnet trotzdem, für Tests und Anzeige).
    Die Messwerte (Ist-Leistung, Temperatur) kommen aus dem Cache des
    Treibers, den ``async_lesen`` alle 10 s füllt.
    """

    def __init__(self, hass: Any, config: dict, treiber: Any = None) -> None:
        self._hass = hass
        self._config = config
        self._treiber = treiber

        self.sollwert_kw = 0.0
        self.grund = "noch kein Lauf"
        # Hysteresen
        self._max_gesperrt = False
        self._komfort_aktiv = False
        # Schreibpfad
        self.last_write_ok: bool | None = None
        self.write_failures = 0
        # Seit wann zieht das Gerät mehr, als vorgegeben ist? None = passt.
        self._konflikt_seit: float | None = None
        # Die Gegenrichtung: seit wann zieht es deutlich weniger? None = passt.
        self._folgt_nicht_seit: float | None = None
        # Schon gemeldet? Die Flanke entsteht durch ZEITABLAUF, nicht durch
        # einen neuen Messwert — ein Vorher/Nachher-Vergleich um die Prüfung
        # herum sieht sie deshalb nie (beide Seiten fragen dieselbe Uhr).
        self._konflikt_gemeldet = False
        self._folgt_nicht_gemeldet = False
        # Wann zuletzt außer der Reihe nachgeschrieben (gerissener Watchdog)?
        self._letztes_nachschreiben: float = 0.0
        # Wie oft heute schon? Zählt für die Diagnose, nicht für die Regelung.
        self._folgt_nicht_zaehler = 0
        # Hat der letzte Lauf angehoben? Dann führt der Wechselrichter die PV
        # noch nach, und eine Lücke im nächsten Takt ist keine Aussage.
        self._einschwing_laeufe = 0
        # Wie viele Läufe in Folge fehlt der Netz-Messwert? Der erste wird
        # überbrückt (Sollwert gehalten), siehe ``_regel``.
        self._netz_fehlt_laeufe = 0
        # Wer bei neuen Messwerten Bescheid haben will (Sensoren, Push-Modell).
        self._listener: list[Callable[[], None]] = []
        # Wann kam die letzte Vorgabe aus dem Guard-Lauf? Ab dem Anlegen
        # gezählt, damit die Frist auch greift, wenn nie ein Lauf kommt.
        self._vorgabe_um: float = time.time()
        # Stillgelegt (Entladen / HA-Stopp läuft): nur noch 0 W. Beendet
        # (Verbindung geschlossen): gar nicht mehr schreiben, sonst öffnete
        # ein verspäteter Takt die Verbindung neu.
        self._stillgelegt = False
        self._beendet = False

    # ------------------------------------------------------------------
    # Konfiguration
    # ------------------------------------------------------------------
    def update_config(self, config: dict) -> None:
        """Hot-Reload: Maximaltemperatur, Mindesttemperatur, Vorrang, Wärmewert.

        Host, Port und Maximalleistung brauchen einen vollen Reload (der
        Treiber wird dann neu gebaut) — das regelt ``_requires_full_reload``.
        """
        self._config = config

    @property
    def enabled(self) -> bool:
        return heizstab_enabled(self._config)

    @property
    def max_kw(self) -> float:
        return heizstab_max_kw(self._config)

    @property
    def maxtemp_c(self) -> float:
        try:
            wert = float(self._config.get(CONF_HEIZSTAB_MAXTEMP_C) or 0.0)
        except (TypeError, ValueError):
            wert = 0.0
        return wert if wert > 0 else DEFAULT_HEIZSTAB_MAXTEMP_C

    @property
    def mintemp_c(self) -> float:
        """0 = keine Mindesttemperatur."""
        try:
            return max(0.0, float(self._config.get(CONF_HEIZSTAB_MINTEMP_C) or DEFAULT_HEIZSTAB_MINTEMP_C))
        except (TypeError, ValueError):
            return 0.0

    @property
    def netzbezug_erlaubt(self) -> bool:
        """Unter der Mindesttemperatur auch aus dem Netz heizen? Opt-in."""
        return bool(self._config.get(CONF_HEIZSTAB_NETZBEZUG, DEFAULT_HEIZSTAB_NETZBEZUG))

    @property
    def puffer_liter(self) -> float:
        return heizstab_puffer_liter(self._config)

    @property
    def gesperrt(self) -> bool:
        """Heizt eine zweite Wärmequelle den Puffer gerade selbst?

        Ein einziges Kriterium: der Zustand der konfigurierten Entität. Ist
        keine gesetzt oder ist sie nicht erreichbar, gilt der Heizstab als
        frei — ein ausgefallener Sensor soll ihn nicht unbemerkt wochenlang
        stilllegen. Läuft er umgekehrt einmal versehentlich mit, begrenzt
        ihn die Maximaltemperatur ohnehin.
        """
        entity = heizstab_sperr_entity(self._config)
        if not entity or self._hass is None:
            return False
        try:
            state = self._hass.states.get(entity)
        except Exception:  # noqa: BLE001 — eine kaputte Abfrage sperrt nicht
            # Nicht stillschweigend: Sonst wäre die Sperre wirkungslos, ohne
            # dass es je jemand merkt.
            _LOGGER.debug("Heizstab: Sperr-Entität %s nicht lesbar", entity, exc_info=True)
            return False
        if state is None:
            return False
        return str(state.state).strip().lower() in ("on", "true", "1", "heizt", "ein")

    @property
    def puffer_budget_kwh(self) -> float:
        """Wärme, die der Puffer bis zur Maximaltemperatur noch aufnimmt.

        Das ist die Schranke, mit der der Fahrplan rechnet: Solange hier
        etwas übrig ist, konkurriert die Wärme mit der Einspeisung um jede
        Kilowattstunde — und eine Abendentladung lohnt sich nur, wenn sie
        mehr bringt als der Wärmewert.

        0 bedeutet „nicht einplanen": kein Volumen angegeben, keine
        Temperatur messbar, Puffer bereits warm, oder eine zweite Wärmequelle
        heizt gerade. Der Fahrplan fällt dann auf das bisherige Verhalten
        zurück (der Heizstab bekommt, was abgeregelt wird).

        Gerechnet wird mit der effektiven Wärmekapazität — Wasser plus
        HEIZSTAB_WAERMEVERLUST_PCT Verlustaufschlag. Dieselbe Zahl treibt
        die Temperaturprognose im Fahrplan (schedule.py), damit deren Kurve
        genau dann die Maximaltemperatur erreicht, wenn dieses Budget
        verheizt ist.
        """
        if not self.enabled or self.gesperrt:
            return 0.0
        liter = self.puffer_liter
        temp = self.temperatur_c
        if liter <= 0 or temp is None:
            return 0.0
        hub_k = self.maxtemp_c - temp
        if hub_k <= 0:
            return 0.0
        return round(liter * hub_k * PUFFER_WH_PRO_LITER_KELVIN_EFFEKTIV / 1000.0, 3)

    @property
    def waermewert(self) -> float:
        return heizstab_waermewert(self._config)

    # ------------------------------------------------------------------
    # Messwerte (aus dem Treiber-Cache)
    # ------------------------------------------------------------------
    @property
    def leistung_kw(self) -> float | None:
        """Gemessene Leistungsaufnahme in kW; None ohne Messwert."""
        if self._treiber is None:
            return None
        watt = getattr(self._treiber, "last_power_w", None)
        if watt is None:
            return None
        try:
            kw = float(watt) / 1000.0
        except (TypeError, ValueError):
            return None
        # Plausibilität: Das Register ist ein int32 und kam bis 2.1.1-dev25
        # ungeprüft hier an. Ein Lesefehler (0x7FFFFFFF, verrutschte Wortfolge)
        # stünde sonst als Ist-Leistung im Hausverbrauch — der kippt dann auf
        # 0 — und ließe die Fremdsteuerungs-Meldung anlaufen. Mehr als das
        # Doppelte seiner Nennleistung zieht kein Heizstab: kein Messwert.
        deckel_kw = 2.0 * self.max_kw
        if deckel_kw > 0.0 and kw > deckel_kw:
            return None
        return max(0.0, kw)

    @property
    def temperatur_c(self) -> float | None:
        if self._treiber is None:
            return None
        wert = getattr(self._treiber, "last_temperature", None)
        if wert is None:
            return None
        try:
            wert = float(wert)
        except (TypeError, ValueError):
            return None
        # Der Ohmpilot meldet ohne Fühler 0,0 °C — das ist kein Messwert.
        return wert if wert > 0.0 else None

    @property
    def verfuegbar(self) -> bool:
        """Treiber vorhanden und zuletzt erreichbar."""
        if self._treiber is None:
            return False
        return bool(getattr(self._treiber, "connected", False)) or self.leistung_kw is not None

    # ------------------------------------------------------------------
    # Temperatur-Hysteresen
    # ------------------------------------------------------------------
    def pruefe_temperaturen(self) -> None:
        """Hysteresen fortschreiben — einmal je Guard-Lauf, VOR der Absicht.

        Der Executor braucht ``komfort_aktiv`` schon beim Übersetzen des
        Slots (eine Entladung wird dann unterdrückt), also läuft das hier
        getrennt vom Regeln.
        """
        temp = self.temperatur_c
        if temp is None:
            # Ohne Fühlerwert keine Aussage — der Ohmpilot hat seinen eigenen
            # Übertemperaturschutz, die Regel darf weiterlaufen. Komfort ohne
            # Messwert wäre Heizen ins Blaue.
            self._komfort_aktiv = False
            return
        maximum = self.maxtemp_c
        if temp >= maximum:
            self._max_gesperrt = True
        elif temp < maximum - HEIZSTAB_TEMP_HYSTERESE_K:
            self._max_gesperrt = False

        minimum = self.mintemp_c
        if minimum <= 0:
            self._komfort_aktiv = False
        elif temp < minimum:
            self._komfort_aktiv = True
        elif temp >= minimum + HEIZSTAB_MINTEMP_HYSTERESE_K:
            self._komfort_aktiv = False

    @property
    def komfort_aktiv(self) -> bool:
        """Unter der Mindesttemperatur (mit Hysterese)."""
        return self.enabled and self._komfort_aktiv

    @property
    def komfort_aus_netz(self) -> bool:
        """Unter der Mindesttemperatur UND Netzbezug erlaubt: volle Leistung,
        egal woher der Strom kommt — der Executor unterdrückt dann Entladungen."""
        return self.komfort_aktiv and self.netzbezug_erlaubt

    @property
    def max_erreicht(self) -> bool:
        return self._max_gesperrt

    @property
    def gesaettigt(self) -> bool:
        """Kann der Heizstab gerade nichts (mehr) aufnehmen?

        Dann darf Guard 1 das Ladelimit der Batterie anheben, obwohl der
        Heizstab Vorrang hat. Gesättigt heißt: nicht steuerbar, Ziel
        erreicht, oder Sollwert am Maximum.
        """
        if not self.enabled or not self.verfuegbar:
            return True
        if self._max_gesperrt:
            return True
        return self.sollwert_kw >= self.max_kw - HEIZSTAB_SATT_TOLERANZ_KW

    # ------------------------------------------------------------------
    # Regeln
    # ------------------------------------------------------------------
    def regeln(
        self,
        *,
        entladung: bool,
        export_kw: float | None,
        grenze_kw: float,
        vorrang_frei: bool,
        deckel_kw: float | None = None,
        plan_kw: float = 0.0,
    ) -> tuple[float, str]:
        """Nächsten Sollwert bestimmen (ohne zu schreiben).

        ``deckel_kw`` begrenzt den Sollwert für diesen Lauf auf den Anteil
        am Überschuss, der dem Heizstab zusteht (siehe
        ``ScheduleExecutor._heizstab_deckel_kw``). Er gilt nur im normalen
        Überschussbetrieb: Unter der Mindesttemperatur hat der Heizstab
        Vorrang und bekommt die volle Leistung — sonst wäre die Mindest-
        temperatur keine.

        ``plan_kw`` ist die Wärme, die der laufende Fahrplan-Slot vorsieht
        (0 = keine). Sie ersetzt die Einspeisegrenze als Ziel: Geregelt wird
        auf „Einspeisung ≈ 0", gedeckelt auf die geplante Leistung — solange
        die Einspeisung unter der Grenze bleibt. Klebt sie an der Grenze, ist
        mehr Überschuss da, als die Prognose kannte; dann ist der Planwert nur
        die Untergrenze und es gilt die Grenz-Regel mit dem vollen Anteil.
        Beides zusammen führt den Plan aus, ohne ihn blind zu schreiben — die
        Prognose sagt, wie viel erlaubt ist, die Messung, wie viel da ist.
        Der Anteil aus ``deckel_kw`` gilt hier NICHT: Das LP hat Batterie und
        Heizstab gemeinsam geplant, die Aufteilung steckt schon im Plan.

        Reihenfolge: Komfort mit erlaubtem Netzbezug schlägt alles (der
        Executor unterdrückt dann die Entladung); dann die Entladung ins Netz
        (kein Überschuss — alles, was der Heizstab zöge, käme aus der
        Batterie); dann Komfort ohne Netzbezug (Vorrang vor der Einspeisung,
        Regel auf Einspeisung ≈ 0); dann die Maximaltemperatur; dann der
        Fahrplan; zuletzt die Überschuss-Regel an der Einspeisegrenze — sie
        greift für Überschuss, den keine Prognose kannte. Modus Aus und
        Startphase entscheidet der Executor selbst — dort ist der Sollwert 0,
        ohne diese Funktion.
        """
        # Aussetzer des Netzsensors zählen — die Karenz sitzt in ``_regel``.
        if export_kw is None:
            self._netz_fehlt_laeufe += 1
        else:
            self._netz_fehlt_laeufe = 0
        if not self.enabled:
            return 0.0, "Heizstab deaktiviert"
        # Vor allem anderen, auch vor der Mindesttemperatur: Heizt eine
        # zweite Quelle den Puffer, hat der Heizstab dort nichts zu suchen.
        if self.gesperrt:
            return 0.0, "Gesperrt — andere Wärmequelle heizt den Puffer"
        temp_text = (
            f"({self.temperatur_c:.0f} °C < {self.mintemp_c:.0f} °C)"
            if self.temperatur_c is not None else ""
        )
        if self.komfort_aus_netz:
            return self.max_kw, (
                f"Mindesttemperatur unterschritten {temp_text} — Heizstab auf "
                "volle Leistung, auch aus dem Netz"
            )
        if entladung:
            return 0.0, "Entladung ins Netz — kein Überschuss für den Heizstab"
        if self.komfort_aktiv:
            # Komfort ohne Netzbezug: die ganze Einspeisung nehmen, aber
            # keinen Netzstrom — geregelt wird auf Einspeisung ≈ 0 statt auf
            # die Einspeisegrenze. Die Maximaltemperatur ist hier ohne Belang,
            # sie liegt über der Mindesttemperatur.
            soll, grund = self._regel(
                export_kw, HEIZSTAB_KOMFORT_EXPORT_ZIEL_KW, self.max_kw, True, tasten=False,
            )
            return soll, f"Mindesttemperatur unterschritten {temp_text} — Vorrang vor der Einspeisung: {grund}"
        if self._max_gesperrt:
            return 0.0, f"Maximaltemperatur erreicht ({self.maxtemp_c:.0f} °C)"
        if plan_kw > 0:
            ziel_kw = min(float(plan_kw), self.max_kw)
            # Klebt die Einspeisung an der Grenze, ist mehr Überschuss da, als
            # der Plan kannte — der Wechselrichter regelt gerade ab. Dann ist
            # der Planwert nur noch die Untergrenze und es gilt die Grenz-Regel
            # mit dem vollen Anteil. Sonst deckelte eine zu niedrige Prognose
            # den Heizstab fest, während die PV beschnitten wird: In Grünbach
            # standen am 13.09.2026 bei 4 kW Einspeisung am Limit ganze 0,63 kW
            # Wärme im Plan, und genau dort blieb der Sollwert stehen.
            if export_kw is not None and export_kw >= grenze_kw - GUARD_EXPORT_STICKY_BAND_KW:
                obergrenze = self.max_kw if deckel_kw is None else min(deckel_kw, self.max_kw)
                obergrenze = max(ziel_kw, obergrenze)
                soll, grund = self._regel(
                    export_kw, grenze_kw, obergrenze, vorrang_frei, tasten=True,
                )
                return soll, (
                    f"Fahrplan: {ziel_kw:.1f} kW Wärme, dazu ungeplanter "
                    f"Überschuss bis {obergrenze:.1f} kW — {grund}"
                )
            soll, grund = self._regel(
                export_kw, HEIZSTAB_PLAN_EXPORT_ZIEL_KW, ziel_kw, True, tasten=False,
            )
            return soll, f"Fahrplan: {ziel_kw:.1f} kW Wärme — {grund}"
        max_kw = self.max_kw
        zusatz = ""
        if deckel_kw is not None and deckel_kw < max_kw:
            max_kw = max(0.0, deckel_kw)
            zusatz = f" (Anteil am Überschuss: {max_kw:.1f} kW)"
            if max_kw <= 0:
                return 0.0, "Batterie hat Vorrang — sie ist fast leer"
        soll, grund = self._regel(export_kw, grenze_kw, max_kw, vorrang_frei, tasten=True)
        return soll, grund + zusatz

    def _regel(
        self,
        export_kw: float | None,
        grenze_kw: float,
        max_kw: float,
        vorrang_frei: bool,
        *,
        tasten: bool,
    ) -> tuple[float, str]:
        """``naechster_sollwert`` mit dem Zustand des Controllers — und der
        Karenz bei fehlendem Netz-Messwert.

        Ein einzelner Aussetzer des Netzsensors (Modbus-Timeout des Zählers,
        Neustart der Quell-Integration) ist kein Grund, den Heizstab
        abzuschalten. Bis 2.1.1-dev25 ging der Sollwert sofort auf 0, und der
        Weg zurück kostete höchstens 0,5 kW je 30 s — bei 3,4 kW Plan 3,5
        Minuten Wärme für einen Messwert, der einen Takt später wieder da
        war. Deshalb bleibt der letzte Sollwert so viele Läufe stehen, wie
        ``HEIZSTAB_NETZ_FEHLT_HALTEN_LAEUFE`` sagt (gedeckelt auf das aktuelle
        Maximum, falls der Plan inzwischen weniger vorsieht); erst danach
        heißt „kein Messwert" wieder 0 — länger blind weiterzuheizen wäre
        Netzbezug ohne Zeuge.

        Gilt nur hier, wo die Messung entscheidet: Entladung, Maximal-
        temperatur und Sperre heißen 0, mit oder ohne Messwert.
        """
        if export_kw is None and self._netz_fehlt_laeufe <= HEIZSTAB_NETZ_FEHLT_HALTEN_LAEUFE:
            return (
                round(min(self.sollwert_kw, max(0.0, max_kw)), 3),
                "kein Netz-Messwert — letzter Sollwert gehalten",
            )
        return naechster_sollwert(
            self.sollwert_kw, export_kw, grenze_kw, max_kw, vorrang_frei,
            self._einschwingt, tasten,
        )

    # ------------------------------------------------------------------
    # Schreiben / Lesen (Treiber)
    # ------------------------------------------------------------------
    @property
    def _einschwingt(self) -> bool:
        """Läuft die Einschwingfrist nach einem Aufwärtsschritt noch?"""
        return self._einschwing_laeufe > 0

    async def async_set_sollwert(self, kw: float, grund: str) -> None:
        """Sollwert übernehmen; bei relevanter Änderung sofort schreiben.

        Unabhängig davon schreibt der 20-s-Takt (``async_schreiben``) den
        aktuellen Wert immer wieder — das ist der Watchdog des Ohmpilot.
        """
        kw = max(0.0, float(kw))
        if not math.isfinite(kw) or self._stillgelegt:  # NaN/Inf oder stillgelegt → aus
            kw = 0.0
        self._vorgabe_um = time.time()
        # Frist neu setzen, wenn dieser Lauf angehoben hat; sonst abbauen.
        # Der Wechselrichter bekommt so einen Takt Zeit, die PV nachzuführen,
        # bevor eine Lücke wieder als „zu viel Heizstab" gilt.
        if kw > self.sollwert_kw + _SOFORT_SCHREIBEN_AB_KW:
            self._einschwing_laeufe = HEIZSTAB_EINSCHWING_LAEUFE
        elif self._einschwing_laeufe > 0:
            self._einschwing_laeufe -= 1
        geaendert = abs(kw - self.sollwert_kw) >= _SOFORT_SCHREIBEN_AB_KW
        if geaendert:
            # Neuer Sollwert, neue Beweislage: Das Gerät darf jetzt erst
            # einmal nachziehen, bevor wieder von Fremdsteuerung oder einer
            # nicht ausgeführten Vorgabe die Rede ist.
            self._konflikt_seit = None
            self._folgt_nicht_seit = None
            self._konflikt_gemeldet = False
            self._folgt_nicht_gemeldet = False
        self.sollwert_kw = kw
        self.grund = grund
        if geaendert:
            _LOGGER.debug("Heizstab: Sollwert %.2f kW (%s)", kw, grund)
            await self.async_schreiben()

    async def async_schreiben(self) -> bool:
        """Aktuellen Sollwert an den Treiber schreiben (Watchdog-Takt)."""
        if self._treiber is None or self._beendet:
            return False
        if self._stillgelegt:
            self.sollwert_kw = 0.0
        elif self.sollwert_kw > 0.0 and self.vorgabe_veraltet:
            _LOGGER.warning(
                "Heizstab: seit %.0f s keine Vorgabe aus dem Guard-Lauf — "
                "Sollwert %.2f kW wird nicht mehr erneuert, 0 W geschrieben",
                time.time() - self._vorgabe_um, self.sollwert_kw,
            )
            self.sollwert_kw = 0.0
            self.grund = "Regelung ausgefallen — keine aktuelle Vorgabe"
        try:
            ok = bool(await self._treiber.async_set_power(int(round(self.sollwert_kw * 1000))))
        except Exception:  # noqa: BLE001 — der Takt darf nie sterben
            _LOGGER.exception("Heizstab: Schreiben fehlgeschlagen")
            ok = False
        self.last_write_ok = ok
        if not ok:
            self.write_failures += 1
        return ok

    @property
    def vorgabe_veraltet(self) -> bool:
        """Ist die letzte Vorgabe des Guard-Laufs älter als die Frist?"""
        return time.time() - self._vorgabe_um > HEIZSTAB_SOLLWERT_MAX_ALTER_S

    def stilllegen(self) -> None:
        """Ab sofort nur noch 0 W — beim Entladen und beim HA-Stopp.

        Synchron und ohne Schreiben, damit es am Anfang des Entladens
        sofort greift: Jeder Takt, der danach noch läuft (Guard-Lauf,
        20-s-Schreiber, Nachschreiben), schreibt nur noch 0.
        """
        self._stillgelegt = True
        self.sollwert_kw = 0.0
        self.grund = "Integration gestoppt"

    @property
    def fremdsteuerung(self) -> bool:
        """Zieht der Heizstab seit Minuten mehr, als vorgegeben ist?

        Dann schreibt eine zweite Steuerung auf dasselbe Modbus-Register —
        der Ohmpilot kennt keine Zugriffsrechte, wer zuletzt schreibt,
        gewinnt. Ohne diese Meldung behauptet die Karte „Heizstab aus",
        während das Gerät heizt: Der Sollwert stimmt, nur folgt ihm niemand.
        """
        if self._konflikt_seit is None:
            return False
        return (time.time() - self._konflikt_seit) >= HEIZSTAB_KONFLIKT_MINUTEN * 60

    def _konflikt_pruefen(self) -> None:
        """Nach jedem Lesen: Ist-Leistung gegen den eigenen Sollwert halten."""
        ist = self.leistung_kw
        if ist is None:
            # Ohne Messwert keine Aussage — der Ausfall wird über
            # `verfuegbar` gemeldet, nicht hier.
            self._konflikt_seit = None
            self._konflikt_gemeldet = False
            return
        if ist <= self.sollwert_kw + HEIZSTAB_KONFLIKT_TOLERANZ_KW:
            self._konflikt_seit = None
            self._konflikt_gemeldet = False
            return
        if self._konflikt_seit is None:
            self._konflikt_seit = time.time()
            _LOGGER.debug(
                "Heizstab: %.2f kW gemessen bei Sollwert %.2f kW — beobachte",
                ist, self.sollwert_kw,
            )

    @property
    def folgt_nicht(self) -> bool:
        """Bleibt der Heizstab seit Minuten deutlich hinter dem Sollwert?

        Das Gegenstück zu ``fremdsteuerung``. Ohne diese Meldung sieht
        niemand, wenn das Gerät eine Vorgabe schlicht nicht ausführt: Der
        Sollwert steht, Schreibfehler gibt es keine, und trotzdem bleibt der
        Puffer kalt (Grünbach, 14.09.2026 — 70 solcher Phasen an einem
        Vormittag, die längste 13 Minuten).
        """
        if self._folgt_nicht_seit is None:
            return False
        return (time.time() - self._folgt_nicht_seit) >= HEIZSTAB_FOLGT_NICHT_MINUTEN * 60

    def _folgen_pruefen(self) -> None:
        """Nach jedem Lesen: Kommt beim Gerät an, was vorgegeben ist?"""
        ist = self.leistung_kw
        if ist is None or self.sollwert_kw <= _SOFORT_SCHREIBEN_AB_KW:
            # Ohne Messwert oder ohne Vorgabe gibt es nichts zu erfüllen.
            self._folgt_nicht_seit = None
            self._folgt_nicht_gemeldet = False
            return
        if ist >= self.sollwert_kw - HEIZSTAB_FOLGT_NICHT_TOLERANZ_KW:
            self._folgt_nicht_seit = None
            self._folgt_nicht_gemeldet = False
            return
        if self._folgt_nicht_seit is None:
            self._folgt_nicht_seit = time.time()
            _LOGGER.debug(
                "Heizstab: nur %.2f kW gemessen bei Sollwert %.2f kW — beobachte",
                ist, self.sollwert_kw,
            )

    async def _watchdog_nachschreiben(self) -> bool:
        """Sollwert über null, Gerät misst nichts → sofort neu vorgeben.

        Der wahrscheinlichste Grund ist der gerissene Watchdog des Ohmpilot:
        Er hat abgeschaltet und wartet auf den nächsten Sollwert. Bis zum
        regulären Schreibtakt vergehen sonst bis zu 20 s, in denen die Wärme
        verloren geht. Der Mindestabstand hält das bei einem Gerät, das aus
        einem anderen Grund nicht heizt, beim Lesetakt — nicht darunter.
        """
        if self._treiber is None or self.sollwert_kw <= _SOFORT_SCHREIBEN_AB_KW:
            return False
        ist = self.leistung_kw
        if ist is None or ist > _SOFORT_SCHREIBEN_AB_KW:
            return False
        jetzt = time.time()
        if jetzt - self._letztes_nachschreiben < HEIZSTAB_NACHSCHREIBEN_ABSTAND_S:
            return False
        self._letztes_nachschreiben = jetzt
        _LOGGER.debug(
            "Heizstab: 0 kW gemessen bei Sollwert %.2f kW — Sollwert wird "
            "sofort nachgeschrieben (Watchdog?)",
            self.sollwert_kw,
        )
        return await self.async_schreiben()

    async def async_lesen(self) -> None:
        """Ist-Leistung und Temperatur aus dem Gerät holen, Sensoren anstoßen."""
        if self._treiber is None:
            return
        try:
            await self._treiber.async_read_sensors()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Heizstab: Lesen fehlgeschlagen")
        self._konflikt_pruefen()
        if self.fremdsteuerung and not self._konflikt_gemeldet:
            self._konflikt_gemeldet = True
            _LOGGER.warning(
                "Heizstab: zieht seit %.0f Minuten mehr als vorgegeben "
                "(%.2f kW gemessen, %.2f kW vorgegeben) — schreibt eine "
                "zweite Steuerung auf den Ohmpilot?",
                HEIZSTAB_KONFLIKT_MINUTEN, self.leistung_kw or 0.0,
                self.sollwert_kw,
            )
        self._folgen_pruefen()
        if self.folgt_nicht and not self._folgt_nicht_gemeldet:
            self._folgt_nicht_gemeldet = True
            self._folgt_nicht_zaehler += 1
            _LOGGER.warning(
                "Heizstab: liefert seit %.0f Minuten weniger als vorgegeben "
                "(%.2f kW gemessen, %.2f kW vorgegeben, Schreiben %s) — "
                "%d. Mal seit dem Start. Führt der Ohmpilot die Vorgabe "
                "nicht aus?",
                HEIZSTAB_FOLGT_NICHT_MINUTEN, self.leistung_kw or 0.0,
                self.sollwert_kw,
                "ok" if self.last_write_ok else "fehlgeschlagen",
                self._folgt_nicht_zaehler,
            )
        # Erst melden, dann handeln: Ein gerissener Watchdog kostet Wärme,
        # solange niemand den Sollwert erneuert.
        await self._watchdog_nachschreiben()
        for melden in list(self._listener):
            try:
                melden()
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Heizstab: Listener fehlgeschlagen")

    async def async_zeit_sync(self) -> None:
        if self._treiber is None:
            return
        try:
            await self._treiber.async_sync_time()
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Heizstab: Zeitsynchronisation fehlgeschlagen")

    async def async_shutdown(self) -> None:
        """Beim Entladen der Integration: 0 W schreiben, Verbindung schließen.

        Ohne das liefe der Heizstab noch bis zum Watchdog (50 s) weiter.
        """
        self.stilllegen()
        if self._treiber is None or self._beendet:
            return
        self._beendet = True
        try:
            await self._treiber.async_set_power(0)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Heizstab: 0 W beim Stopp nicht geschrieben", exc_info=True)
        try:
            await self._treiber.async_close()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Heizstab: Verbindung nicht sauber geschlossen", exc_info=True)

    def add_listener(self, melden: Callable[[], None]) -> Callable[[], None]:
        self._listener.append(melden)

        def entfernen() -> None:
            if melden in self._listener:
                self._listener.remove(melden)

        return entfernen

    # ------------------------------------------------------------------
    # Zustand für Panel, Statussensor und Steuerwerte-Ansicht
    # ------------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        temp = self.temperatur_c
        return {
            "enabled": self.enabled,
            "verfuegbar": self.verfuegbar,
            "host": heizstab_host(self._config),
            "port": self._config.get(CONF_HEIZSTAB_PORT, DEFAULT_HEIZSTAB_PORT),
            "sollwert_kw": round(self.sollwert_kw, 3),
            "leistung_kw": None if self.leistung_kw is None else round(self.leistung_kw, 3),
            "temperatur_c": None if temp is None else round(temp, 1),
            "max_kw": self.max_kw,
            "maxtemp_c": self.maxtemp_c,
            "mintemp_c": self.mintemp_c,
            "netzbezug_erlaubt": self.netzbezug_erlaubt,
            "waermewert": self.waermewert,
            "gesperrt": self.gesperrt,
            "puffer_liter": self.puffer_liter or None,
            "puffer_budget_kwh": self.puffer_budget_kwh or None,
            "komfort_aktiv": self.komfort_aktiv,
            "komfort_aus_netz": self.komfort_aus_netz,
            "max_erreicht": self.max_erreicht,
            "gesaettigt": self.gesaettigt,
            "grund": self.grund,
            "last_write_ok": self.last_write_ok,
            "write_failures": self.write_failures,
            "fremdsteuerung": self.fremdsteuerung,
            "folgt_nicht": self.folgt_nicht,
            "folgt_nicht_zaehler": self._folgt_nicht_zaehler,
            "last_error": None if self._treiber is None else getattr(self._treiber, "last_error", None),
        }


def create_heizstab(hass: Any, config: dict) -> HeizstabController | None:
    """Controller samt Treiber bauen — None, wenn der Heizstab aus ist.

    Der Treiber braucht pymodbus; fehlt es, gibt es den Controller ohne
    Treiber (rechnet und zeigt an, schreibt nichts) und eine Warnung.
    """
    if not heizstab_enabled(config):
        return None
    host = heizstab_host(config)
    if not host:
        _LOGGER.warning("Heizstab aktiviert, aber kein Host konfiguriert — es wird nicht gesteuert")
        return HeizstabController(hass, config, None)
    try:
        port = int(config.get(CONF_HEIZSTAB_PORT) or DEFAULT_HEIZSTAB_PORT)
    except (TypeError, ValueError):
        port = DEFAULT_HEIZSTAB_PORT
    try:
        from .ohmpilot_modbus import OhmpilotModbus
    except ImportError:  # pragma: no cover — pymodbus fehlt
        _LOGGER.warning("pymodbus nicht verfügbar — Heizstab wird nicht gesteuert")
        return HeizstabController(hass, config, None)
    treiber = OhmpilotModbus(host, port, int(round(heizstab_max_kw(config) * 1000)))
    return HeizstabController(hass, config, treiber)
