"""Zustand des angesteckten Fahrzeugs — gelesen über die Ambibox.

Der Controller pollt den EV-Charger-Block (``modbus.py``), deutet die
Rohregister und hält das Ergebnis als :class:`AutoZustand`. Sensoren und
Panel lesen daraus.

Geschrieben wird ausschließlich im manuellen Test (``async_manuell_start``),
den jemand im Panel auslöst. Der Fahrplan rührt die Wallbox nicht an. Drei
Sicherungen hängen an dem Weg, weil das Verhalten des Geräts unbekannt ist:
der Sollwert wird zyklisch nachgeschrieben (unbekannter Watchdog), er endet
nach einer festen Zeit von selbst, und beim Entladen der Integration wird
gestoppt.

Zur Richtung des Leistungsflusses: Das Herstellerdokument legt die
Vorzeichenkonvention von ``Power AC`` nicht fest, und die einzige fremde
Umsetzung (evcc) behandelt sie beim Sollwert genau andersherum als beim
Messwert. Deshalb kommt die Richtung hier ausschließlich aus ``Battery
State`` (Offset 70, dokumentiert als SLEEP/IDLE/CHARGE/DISCHARGE) und die
Leistung wird als Betrag geführt. So stimmt die Anzeige unabhängig davon,
wie das Gerät das Vorzeichen setzt.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import Any, Callable

from ..const import (
    AMBIBOX_MANUAL_MAX_MINUTES,
    AMBIBOX_MANUAL_MAX_MINUTES_ZIEL,
    AMBIBOX_SIGN_NEGATIVE,
    AMBIBOX_SIGN_POSITIVE,
    CONF_AMBIBOX_CHARGE_SIGN,
    CONF_AMBIBOX_CONNECTOR,
    CONF_AMBIBOX_ENTLADEN,
    CONF_AMBIBOX_HOST,
    CONF_AMBIBOX_PORT,
    CONF_AMBIBOX_UNIT_ID,
    CONF_WALLBOX_TYPE,
    DEFAULT_AMBIBOX_CHARGE_SIGN,
    DEFAULT_AMBIBOX_CONNECTOR,
    DEFAULT_AMBIBOX_PORT,
    DEFAULT_AMBIBOX_UNIT_ID,
    WALLBOX_TYPE_AMBIBOX,
)
from . import modbus as mb

_LOGGER = logging.getLogger(__name__)

# --------------------------------------------------------------------------
# Aufzählungen aus dem Herstellerdokument
# --------------------------------------------------------------------------
SESSION_STATES = {
    0: "Sitzung wird aufgebaut",
    1: "Autorisierung",
    2: "Ladeparameter werden ausgehandelt",
    3: "Kabelprüfung",
    4: "Vorladen",
    5: "Lädt",
    6: "Ladeende",
    7: "Pausiert",
    8: "Gestoppt",
    9: "Fehler",
}
SESSION_STATE_CHARGE_LOOP = 5
SESSION_STATE_FEHLER = 9

BATTERY_STATES = {0: "Ruhezustand", 1: "Bereit", 2: "Lädt", 3: "Entlädt"}
BATTERY_STATE_CHARGE = 2
BATTERY_STATE_DISCHARGE = 3
SESSION_STATE_LAEDT = 5
# Ab diesem Betrag zählt Power AC als Energiefluss; darunter liegt der
# Eigenbedarf der Box (~170 W).
AMBIBOX_RICHTUNG_SCHWELLE_W = 300

# Obergrenze des Handtests, wenn die Wallbox ihren Stellbereich (Max
# Charge/Discharge Power) nicht meldet: 11 kW, die Nennleistung der Box.
# Das Panel begrenzt zwar schon, aber der WebSocket-Befehl nimmt jede Zahl.
AMBIBOX_MANUAL_FALLBACK_MAX_KW = 11.0
# So lange nach dem Start darf der Battery State noch in die Gegenrichtung
# zeigen (Anlauf, ein Lesetakt Verzug). Danach heißt Gegenrichtung: die Box
# versteht das Vorzeichen anders als eingestellt — dann sofort abbrechen,
# statt den Test in die falsche Richtung zu Ende laufen zu lassen.
AMBIBOX_RICHTUNG_ANLAUF_S = 60.0

# Nachlauf nach dem Stopp am ESS-Block. Ansfelden, 12.12.2026: Nach dem Ende
# eines 8-kW-Ladetests schrieben wir einmal 0 W — die Box lud danach noch
# rund eine Minute mit 9,8 kW weiter, bis sidOS von „Laden nach Tarif“ auf
# „steuerbar“ fiel. Darum nach dem Stopp weiter 0 W nachschreiben, bis sidOS
# die Führung abgegeben hat (höchstens ``AMBIBOX_NACHLAUF_S``). Fließt nach
# ``AMBIBOX_NACHLAUF_FRIST_S`` noch mehr als ``AMBIBOX_NACHLAUF_SCHWELLE_KW``,
# zweimal hintereinander gemessen, folgt der harte Stopp an der Ladestation
# (Stop Charge, Holding 3006) — einmal, mit Eintrag und Telemetrie.
AMBIBOX_NACHLAUF_S = 180.0
AMBIBOX_NACHLAUF_FRIST_S = 20.0
AMBIBOX_NACHLAUF_SCHWELLE_KW = 0.5
AMBIBOX_NACHLAUF_TREFFER = 2
# Gezählt werden nur Messungen, die nach der Frist gelesen wurden, je
# Lesevorgang eine — nicht Keepalive-Takte (10 s) gegen einen Zustand, der
# nur alle 15 s neu ist; ohne frische Messung kein harter Stopp.

# Ein einzelner verfehlter Lesevorgang des ESS-Blocks verwirft ihn nicht:
# Der letzte gute Stand gilt bis zum AMBIBOX_ESS_FEHL_MAX-ten Fehlschlag in
# Folge. Sonst beendete ein Timeout die Automatik und sperrte den Handtest.
AMBIBOX_ESS_FEHL_MAX = 3
# Auto als Batterie: Der Zustand gilt noch als gelesen, solange der letzte
# gute Lesevorgang höchstens so alt ist (drei Lesetakte). Ein einzelner
# Lesefehler beendete sonst die Automatik samt Nachlauf und Protokolleintrag.
AMBIBOX_LESE_TOLERANZ_S = 45.0
# Altersfrist des Automatik-Sollwerts, wie beim Heizstab: Der Executor
# erneuert ihn alle 30 s. Bleibt das aus (Schalter aus, Guard-Lauf hängt,
# Setup abgebrochen), schreibt der Keepalive ihn nicht unbegrenzt weiter,
# sondern beendet die Automatik (0 W und Nachlauf).
AUTO_SOLLWERT_MAX_ALTER_S = 120.0
# Telemetrie erst nach so vielen Schreibfehlern in Folge — ein einzelner
# Aussetzer oder ein Neustart der Box ist Normalbetrieb.
AMBIBOX_SCHREIBFEHLER_MELDEN_AB = 3
# Feste Obergrenze des Handtests, unabhängig davon, was die Box meldet.
AMBIBOX_MANUAL_HARD_MAX_KW = 22.0
# Test mit Ziel-Ladestand: Fließt so lange nichts in Testrichtung, ist das
# Auto an seiner eigenen Grenze (Ladegrenze, Mindest-SoC) — Test beendet,
# statt die Box bis zu 8 h in externer Führung zu halten.
AMBIBOX_ZIEL_STILLSTAND_S = 600.0

# ESS State der sidOS-Speicherebene (Input 6000 + 12). Zeigt, wer die Box
# gerade führt: ihre eigene Logik (Abfahrt, Mindest-SOC, Tarif …) oder ein
# externer Regler.
ESS_STATES = {
    0: "steuerbar",
    1: "Laden bis Abfahrt",
    2: "Laden auf Mindest-SOC",
    3: "Laden nach Tarif",
    4: "Regelleistung (FCR)",
    5: "Kalibrierladung",
    6: "OOC",
    7: "Sofort laden",
    8: "Manuell",
    9: "PLS",
    10: "Energiehandel",
}

CONTROL_MODES = {
    0: "Nicht steuerbar",
    1: "Voll steuerbar",
    2: "Nur begrenzbar",
}
CONTROL_MODE_CONTROLLABLE = 1
CONTROL_MODE_NICHT_STEUERBAR = 0

CHARGE_PROTOCOLS = {
    0: "Sonstiges",
    1: "CHAdeMO",
    2: "DIN 70121",
    3: "ISO 15118-2",
    4: "ISO 15118-2 VAS",
    5: "ISO 15118-20",
}
# Rückspeisen ins Haus oder Netz ist in ISO 15118-20 genormt. Es ist aber
# nicht die einzige Spur: Manche Fahrzeuge speisen über ISO 15118-2 mit
# Herstellererweiterungen zurück — siehe ``_rueckspeisen_moeglich``. DIN 70121
# kann nur laden.
CHARGE_PROTOCOL_BIDIREKTIONAL = 5
CHARGE_PROTOCOL_DIN_70121 = 2
# VW-Konzern (z. B. Skoda Enyaq 2021): Rückspeisen über ISO 15118-2 mit der
# herstellereigenen Erweiterung VAS — älter als ISO 15118-20.
CHARGE_PROTOCOL_VAS = 4

EVCHARGER_ERROR_BITS = {
    0: "Kommunikation mit dem Fahrzeug",
    1: "Kommunikation mit der Ladeelektronik",
    2: "Lastabwurf",
    3: "Steckertemperatur",
    4: "Kabelprüfung",
    5: "Not-Aus",
}

BATTERY_ERROR_BITS = {
    0: "Spannung zu niedrig",
    1: "Spannung zu hoch",
    2: "Ladestrom zu hoch",
    3: "Entladestrom zu hoch",
    4: "Temperatur zu niedrig",
    5: "Temperatur zu hoch",
    6: "Zellspannung zu niedrig",
    7: "Zellspannung zu hoch",
    8: "Modulspannung zu niedrig",
    9: "Modulspannung zu hoch",
    10: "BMS-Temperatur zu hoch",
    11: "Relais",
    12: "Vorladung",
}


def _flags(wert: int | None, namen: dict[int, str]) -> list[str]:
    """Ein Flagset in Klartext auflösen (mehrere Fehler in einer Zahl)."""
    if not wert:
        return []
    treffer = [text for bit, text in namen.items() if wert & (1 << bit)]
    # Bits ohne Namen nicht verschlucken — sonst meldet die Karte „kein
    # Fehler", während das Gerät einen hat.
    bekannt = 0
    for bit in namen:
        bekannt |= 1 << bit
    if wert & ~bekannt:
        treffer.append(f"Unbekannter Fehlercode {wert}")
    return treffer


def _wh_to_kwh(wert: float | int | None) -> float | None:
    return None if wert is None else round(float(wert) / 1000.0, 3)


def normalisiere_host(roh: Any) -> str:
    """Aus einer Eingabe die reine Modbus-Adresse machen.

    Die Ambibox hat ein Webinterface, also liegt es nahe, dessen URL
    einzutragen. pymodbus braucht Host oder IP allein — mit der URL scheitert
    jeder Verbindungsversuch, und die Meldung liest sich wie ein
    Netzwerkproblem. Deshalb wird geschält statt abgelehnt.
    """
    text = str(roh or "").strip()
    if not text:
        return ""
    if "//" in text:
        text = text.split("//", 1)[1]
    text = text.split("/", 1)[0].strip()
    if "@" in text:  # user:pass@host
        text = text.rsplit("@", 1)[1]
    if text.startswith("["):  # IPv6 in eckigen Klammern
        text = text.split("]", 1)[0].lstrip("[")
    elif text.count(":") == 1:
        text = text.split(":", 1)[0]
    return text


def ambibox_enabled(config: dict) -> bool:
    """True, wenn als Wallbox eine Ambibox eingestellt ist."""
    return str(config.get(CONF_WALLBOX_TYPE) or "").strip().lower() == WALLBOX_TYPE_AMBIBOX


def ambibox_host(config: dict) -> str:
    return normalisiere_host(config.get(CONF_AMBIBOX_HOST))


def ambibox_port(config: dict) -> int:
    try:
        return int(config.get(CONF_AMBIBOX_PORT) or DEFAULT_AMBIBOX_PORT)
    except (TypeError, ValueError):
        return DEFAULT_AMBIBOX_PORT


def ambibox_unit_id(config: dict) -> int:
    try:
        return int(config.get(CONF_AMBIBOX_UNIT_ID) or DEFAULT_AMBIBOX_UNIT_ID)
    except (TypeError, ValueError):
        return DEFAULT_AMBIBOX_UNIT_ID


def ambibox_connector(config: dict) -> int:
    try:
        wert = int(config.get(CONF_AMBIBOX_CONNECTOR) or DEFAULT_AMBIBOX_CONNECTOR)
    except (TypeError, ValueError):
        return DEFAULT_AMBIBOX_CONNECTOR
    return wert if 1 <= wert <= mb.MAX_CONNECTOR else DEFAULT_AMBIBOX_CONNECTOR


def ambibox_charge_sign(config: dict) -> str:
    """Welches Vorzeichen des Sollwerts die Wallbox als Laden versteht."""
    wert = str(config.get(CONF_AMBIBOX_CHARGE_SIGN) or DEFAULT_AMBIBOX_CHARGE_SIGN).strip().lower()
    return wert if wert in (AMBIBOX_SIGN_NEGATIVE, AMBIBOX_SIGN_POSITIVE) else DEFAULT_AMBIBOX_CHARGE_SIGN


ENTLADEN_AUS_GRUND = "Entladen in den Einstellungen ausgeschaltet"


def ambibox_entladen(config: dict) -> bool:
    """Darf das Auto entladen werden (Handtest und „Auto als Batterie“)?

    Nur mit dem Schalter in den Einstellungen, dann aber unabhängig vom
    Ladeprotokoll: Die Ambibox kann mit „Force Discharge“ auch über DIN 70121
    entladen (Hersteller, 18.12.2026). Ohne Schalter nie — auch nicht über
    ISO 15118-20.
    """
    return config.get(CONF_AMBIBOX_ENTLADEN) is True


@dataclass
class AutoZustand:
    """Was die Ambibox über das angesteckte Fahrzeug weiß.

    Alle Felder dürfen None sein: Je nach Ladeprotokoll und Ladephase
    liefert das Fahrzeug nur einen Teil der Werte, und vor der ersten
    erfolgreichen Abfrage ist gar nichts bekannt.
    """

    verbunden: bool = False
    # Ladesitzung
    session_state: int | None = None
    session_text: str = "Unbekannt"
    charge_protocol: int | None = None
    protokoll_text: str | None = None
    bidirektional_faehig: bool = False
    replug_required: bool = False
    # Fahrzeugbatterie
    soc_pct: float | None = None
    kapazitaet_kwh: float | None = None
    energie_kwh: float | None = None
    soh_pct: float | None = None
    min_soc_pct: float | None = None
    max_soc_pct: float | None = None
    temperatur_c: float | None = None
    zyklen: int | None = None
    zeit_bis_voll_s: int | None = None
    # Leistung — Betrag, Richtung getrennt (siehe Modul-Docstring)
    leistung_kw: float | None = None
    richtung: str = "aus"  # "laden" | "entladen" | "aus"
    battery_state: int | None = None
    battery_text: str | None = None
    # Stellbereich (für Schritt 2)
    min_charge_kw: float | None = None
    max_charge_kw: float | None = None
    min_discharge_kw: float | None = None
    max_discharge_kw: float | None = None
    control_mode: int | None = None
    control_mode_text: str | None = None
    steuerbar: bool = False
    # Abfahrtsplanung
    abfahrt_in_s: int | None = None
    abfahrt_soc_pct: float | None = None
    abfahrt_energie_kwh: float | None = None
    # Energie dieser Ladesitzung
    session_geladen_kwh: float | None = None
    session_entladen_kwh: float | None = None
    # Störungen
    fehler: list[str] = field(default_factory=list)
    # sidOS-Speicherebene (ESS-Block) — None, wenn nicht lesbar
    ess_state: int | None = None
    ess_state_text: str | None = None
    ess_leistung_w: int | None = None
    ess_max_charge_kw: float | None = None
    ess_max_discharge_kw: float | None = None


class AmbiboxController:
    """Hält den zuletzt gelesenen Fahrzeugzustand und meldet Änderungen.

    Push-Modell wie beim Heizstab: Nach jedem Lesevorgang werden die
    registrierten Listener gerufen, damit die Sensoren nicht bis zum
    nächsten Minutentakt auf veralteten Werten stehen.
    """

    def __init__(self, hass: Any, config: dict, treiber: Any = None) -> None:
        self._hass = hass
        self._config = dict(config or {})
        self._treiber = treiber
        self._zustand = AutoZustand()
        self._listener: list[Callable[[], None]] = []
        self._gelesen = False
        # Rohregister des letzten Lesevorgangs (Beta-Diagnose, siehe
        # ``rohregister``).
        self._roh_eingang: list[int] | None = None
        self._roh_holding: list[int] | None = None
        self._roh_ess: list[int] | None = None
        self._roh_ess_holding: list[int] | None = None
        # Manueller Test: Richtung ("laden"/"entladen"), Sollwert in kW und
        # der Zeitpunkt, zu dem von selbst gestoppt wird.
        self._manuell_richtung: str | None = None
        self._manuell_kw: float = 0.0
        self._manuell_bis: float | None = None
        self._manuell_seit: float | None = None
        self._manuell_fehler: str | None = None
        # Ziel-Ladestand des Handtests (None = nur nach Zeit). Fällt der
        # Ladestand des Autos aus, merkt ``_manuell_soc_weg_seit`` seit wann:
        # Ab da gilt höchstens das gewöhnliche Zeitmaß (siehe
        # ``_manuell_ende``), das Ziel ist ja nicht mehr prüfbar.
        self._manuell_bis_soc: float | None = None
        self._manuell_soc_weg_seit: float | None = None
        # Sollwert des laufenden Handtests in W, beim Start festgehalten: Das
        # Vorzeichen ist eine Hot-Reload-Einstellung, und ein Umstellen
        # mitten im Test darf die Leistung nicht ohne Stopp umdrehen.
        self._manuell_watt: int | None = None
        self._letzter_sollwert_w: int | None = None
        # Nach ``async_shutdown``: keine neuen Sollwerte mehr. Ein Start, der
        # das Entladen überholt, nimmt seinen Sollwert selbst zurück.
        self._stillgelegt = False
        # Hat die Box seit dem Start schon einmal ohne Fehler gemeldet? Erst
        # dann ist ein Fehler eindeutig einer, der WÄHREND des Tests kam —
        # davor kann es der Zustand von vorher sein (siehe ``_box_gibt_auf``).
        self._manuell_box_ok = False
        # Nachlauf nach einem Stopp am ESS-Block (siehe AMBIBOX_NACHLAUF_S):
        # Beginn, Ende, Zähler der Messungen über der Schwelle, und ob der
        # harte Stopp schon geschickt wurde.
        self._nachlauf_seit: float | None = None
        self._nachlauf_bis: float | None = None
        self._nachlauf_treffer = 0
        self._nachlauf_hart = False
        # Hat der Nachlauf nach der Frist eine frische Messung ohne Fluss
        # gesehen? Ohne sie ist beim Ablauf offen, ob die Box aufgehört hat.
        self._nachlauf_ruhig = False
        # Auto als Batterie (Beta): Sollwert der Automatik in kW (positiv =
        # laden), gesetzt vom Executor alle 30 s, nachgeschrieben im
        # Keepalive. None = Automatik führt nicht. Ein Handtest hat Vorrang.
        self._auto_soll_kw: float | None = None
        self._auto_modus: str | None = None
        self._auto_grund: str | None = None
        # Abfahrt, im Panel eingegeben; gilt bis zum Abstecken.
        self._abfahrt_manuell: datetime | None = None
        # Beobachter für Protokoll und Telemetrie, gesetzt von __init__.py.
        # Ohne sie (Tests, Setup-Reihenfolge) läuft alles wie zuvor.
        self._protokoll: Callable[[str, str], None] | None = None
        self._stoerung: Callable[..., None] | None = None
        self._letzte_signatur: tuple | None = None
        # Lesevorgänge: Zähler und Zeitpunkt (monotonic) des letzten guten,
        # Fehlschläge des ESS-Blocks in Folge; ein Lauf, der noch hängt,
        # wird vom nächsten Takt übersprungen statt sich dahinter zu stauen.
        self._lese_nr = 0
        self._gelesen_um: float | None = None
        self._ess_fehl = 0
        self._lesen_laeuft = False
        self._keepalive_laeuft = False
        # Start/Stopp: Ein Stopp erhöht ``_befehl_nr``; ein Start, der in
        # seinen awaits überholt wurde, nimmt seinen Sollwert zurück.
        self._befehl_nr = 0
        self._start_laeuft = False
        # Nachlauf: Lesevorgang, der zuletzt als Treffer gewertet wurde.
        self._nachlauf_lese_nr = 0
        # Handtest: Ziel zweimal in Folge erreicht, Fluss in Testrichtung,
        # Schreibfehler in Folge, Grund des letzten Endes (fürs Panel).
        self._ziel_treffer = 0
        self._ziel_lese_nr = 0
        self._manuell_fluss_um: float | None = None
        self._manuell_schreibfehler = 0
        self._manuell_ende_grund: str | None = None
        # Automatik: wann der Executor den Sollwert zuletzt erneuert hat,
        # Schreibfehler in Folge.
        self._auto_gesetzt_um: float | None = None
        self._auto_schreibfehler = 0
        # Wann die Automatik zuletzt eine Leistung ≠ 0 geschrieben hat — nur
        # dann führt ein Ende der Automatik zum Nachlauf (siehe async_auto_aus).
        self._auto_nicht_null_um: float | None = None

    # -- Konfiguration ----------------------------------------------------

    def update_config(self, config: dict) -> None:
        """Konfiguration übernehmen, die keinen neuen Treiber braucht.

        Host, Port, Unit-ID und Anschluss lösen einen vollen Reload aus
        (``_RELOAD_CONFIG_KEYS``) — hier kommt nur an, was sich im Betrieb
        ändern darf.
        """
        self._config = dict(config or {})
        # Entladen ausgeschaltet, während entladen wird (Handtest oder
        # Automatik „Haus decken“): sofort beenden, nicht bis zum Zeitende
        # bzw. bis zum nächsten Executor-Lauf weiterlaufen lassen. Der
        # Keepalive fängt denselben Fall ab, falls hier kein hass da ist.
        if not self.entladen_erlaubt and self._hass is not None:
            if self.manuell_aktiv and self._manuell_richtung == "entladen":
                self._hass.async_create_task(
                    self.async_manuell_stopp(ENTLADEN_AUS_GRUND)
                )
            elif (self._auto_soll_kw or 0.0) < 0:
                self._hass.async_create_task(self.async_auto_aus(ENTLADEN_AUS_GRUND))

    def set_beobachter(
        self,
        protokoll: Callable[[str, str], None] | None = None,
        stoerung: Callable[..., None] | None = None,
    ) -> None:
        """Aktivitätsprotokoll und Telemetrie anhängen.

        ``protokoll(zustand, grund)`` bekommt jede Statusänderung der Wallbox
        und jeden Start/Abbruch des Handtests. ``stoerung`` ist
        ``_emit_failure_dedup`` (nur Schlüsselwort-Argumente).
        """
        self._protokoll = protokoll
        self._stoerung = stoerung

    @property
    def enabled(self) -> bool:
        return ambibox_enabled(self._config)

    @property
    def host(self) -> str:
        return ambibox_host(self._config)

    @property
    def entladen_erlaubt(self) -> bool:
        """Schalter „Entladen erlauben“ (Einstellungen → Wallbox)."""
        return ambibox_entladen(self._config)

    @property
    def entladen_max_kw(self) -> float:
        """Höchste Entladeleistung für „Auto als Batterie“ — 0 ohne Schalter.

        Dieselbe Kette wie beim Handtest: der kleinere Wert aus EV- und
        ESS-Block, ohne Meldung der Ersatzwert. Ein Auto über DIN 70121
        meldet oft keine Entladeleistung; mit dem Schalter soll die Box es
        trotzdem entladen („Force Discharge“), also darf 0 hier nicht
        „kein Rückspeisen“ heißen.
        """
        if not self.entladen_erlaubt:
            return 0.0
        z = self._zustand
        gemeldet = [
            w for w in (z.max_discharge_kw, z.ess_max_discharge_kw)
            if w is not None and w > 0
        ]
        if gemeldet:
            return min(gemeldet + [AMBIBOX_MANUAL_HARD_MAX_KW])
        return min(AMBIBOX_MANUAL_FALLBACK_MAX_KW, AMBIBOX_MANUAL_HARD_MAX_KW)

    @property
    def connector(self) -> int:
        return ambibox_connector(self._config)

    @property
    def verfuegbar(self) -> bool:
        """True, wenn zuletzt erfolgreich gelesen wurde."""
        return bool(self._treiber is not None and self._gelesen
                    and getattr(self._treiber, "read_failures", 0) == 0)

    @property
    def zustand(self) -> AutoZustand:
        return self._zustand

    @property
    def last_error(self) -> str | None:
        return None if self._treiber is None else getattr(self._treiber, "last_error", None)

    # -- Lesen ------------------------------------------------------------

    async def async_lesen(self) -> None:
        """Einen Lesevorgang ausführen und den Zustand nachführen."""
        if self._treiber is None or self._lesen_laeuft:
            return
        self._lesen_laeuft = True
        try:
            await self._lesen()
        finally:
            self._lesen_laeuft = False

    @property
    def _lesen_frisch(self) -> bool:
        """Zuletzt gelesen, oder der letzte gute Lesevorgang ist jung genug."""
        if self._gelesen:
            return True
        return (
            self._gelesen_um is not None
            and time.monotonic() - self._gelesen_um <= AMBIBOX_LESE_TOLERANZ_S
        )

    async def _lesen(self) -> None:
        regs = await self._treiber.async_read_block()
        if regs is None:
            # Verbindung weg: den letzten Zustand nicht als aktuell stehen
            # lassen — sonst zeigt die Karte stundenlang ein Auto an, das
            # längst weggefahren ist.
            if self._gelesen:
                self._gelesen = False
                self._statuswechsel_protokollieren()
                self._melden()
            return
        # Den neuen Zustand erst fertig bauen, dann zuweisen: Wer in die
        # awaits der Zusatzblöcke fällt (Keepalive, Executor), sah sonst
        # einen Zustand ohne ESS-Teil.
        zustand = self._deuten(regs)
        holding = await self._nebenlesen("async_read_holding")
        ess = await self._nebenlesen("async_read_ess")
        ess_holding = await self._nebenlesen("async_read_ess_holding")
        if ess is not None:
            self._ess_fehl = 0
        elif self._roh_ess is not None:
            self._ess_fehl += 1
            if self._ess_fehl < AMBIBOX_ESS_FEHL_MAX:
                ess = self._roh_ess
        self._ess_deuten(zustand, ess)
        self._zustand = zustand
        self._roh_eingang = regs
        self._roh_holding = holding
        self._roh_ess = ess
        self._roh_ess_holding = ess_holding
        self._lese_nr += 1
        self._gelesen_um = time.monotonic()
        if not self._zustand.verbunden:
            # Abgesteckt: Die eingegebene Abfahrt gehört zu diesem Besuch.
            self._abfahrt_manuell = None
        self._gelesen = True
        self._statuswechsel_protokollieren()
        self._melden()

    async def _nebenlesen(self, methode: str) -> list[int] | None:
        """Ein Zusatzblock (Diagnose, ESS) — fehlt er, läuft alles weiter."""
        lesen = getattr(self._treiber, methode, None)
        if lesen is None:
            return None
        try:
            return await lesen()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Ambibox: %s fehlgeschlagen", methode, exc_info=True)
            return None

    @staticmethod
    def _ess_deuten(z: AutoZustand, regs: list[int] | None) -> None:
        if not regs:
            return
        z.ess_state = mb.read_u32(regs, mb.ESS_OFF_STATE)
        if z.ess_state is not None:
            z.ess_state_text = ESS_STATES.get(z.ess_state, f"Zustand {z.ess_state}")
        z.ess_leistung_w = mb.read_i32(regs, mb.ESS_OFF_POWER_AC)
        z.ess_max_charge_kw = _w_to_kw(mb.read_u32_leistung(regs, mb.ESS_OFF_MAX_CHARGE_POWER))
        z.ess_max_discharge_kw = _w_to_kw(
            mb.read_u32_leistung(regs, mb.ESS_OFF_MAX_DISCHARGE_POWER)
        )

    # -- Protokoll ----------------------------------------------------------
    #
    # Sommer, 11.12.2026: Ein Handtest lief in einen Fehler der Box, und
    # hinterher war nur aus dem Recorder-Verlauf der Auto-Sensoren mühsam zu
    # rekonstruieren, wann die Box was gemeldet hatte. Deshalb steht jeder
    # Statuswechsel im Aktivitätsprotokoll (für den Anwender sichtbar) und im
    # HA-Log (mit Codes, für die Fehlersuche).

    def _signatur(self) -> tuple:
        """Was einen Protokolleintrag wert ist — nicht Leistung oder Ladestand,
        die ändern sich mit jedem Lesevorgang."""
        if not self._gelesen:
            return ("nicht erreichbar",)
        z = self._zustand
        return (
            z.verbunden, z.session_state, z.control_mode, z.richtung,
            tuple(z.fehler), z.replug_required, z.ess_state,
        )

    def _statustext(self) -> tuple[str, str]:
        """(Zustand, Einzelheiten) für Protokoll und Log."""
        if not self._gelesen:
            # Das Protokoll lesen auch Nicht-Admins (und es geht als Event
            # auf den Bus) — der rohe Treiberfehler nennt Host und Port.
            grund = (
                _ohne_adresse(self.last_error, self.host, ambibox_port(self._config))
                if self.last_error else "keine Antwort"
            )
            return "Wallbox: nicht erreichbar", grund
        z = self._zustand
        teile: list[str] = []
        if z.leistung_kw is not None and z.richtung != "aus":
            teile.append(f"{_de(z.leistung_kw, 1)} kW")
        if z.soc_pct is not None:
            teile.append(f"Auto {_de(z.soc_pct, 0)} %")
        if z.control_mode_text:
            teile.append(z.control_mode_text)
        if z.ess_state_text:
            teile.append(f"sidOS: {z.ess_state_text}")
        if z.fehler:
            teile.append("Fehler: " + ", ".join(z.fehler))
        if z.replug_required:
            teile.append("neu anstecken nötig")
        if self.manuell_aktiv:
            rest = self.manuell_restsekunden
            teile.append(
                f"Handtest {self._manuell_richtung} {_de(self._manuell_kw, 1)} kW"
                + (f" bis {_de(self._manuell_bis_soc, 0)} %"
                   if self._manuell_bis_soc is not None else "")
                + (f", noch {rest // 60} min" if rest is not None else "")
            )
        return f"Wallbox: {z.session_text}", " · ".join(teile) or "—"

    def _log_codes(self) -> str:
        """Die Rohcodes hinter dem Klartext — fürs HA-Log."""
        z = self._zustand
        return (
            f"session_state={z.session_state} control_mode={z.control_mode} "
            f"battery_state={z.battery_state} leistung_kw={z.leistung_kw} "
            f"richtung={z.richtung} soc={z.soc_pct} protokoll={z.charge_protocol} "
            f"fehler={z.fehler or None} replug={z.replug_required} "
            f"ess_state={z.ess_state} ess_leistung_w={z.ess_leistung_w} "
            f"sollwert_w={self._letzter_sollwert_w if self.manuell_aktiv else None}"
        )

    def _eintragen(self, zustand: str, grund: str) -> None:
        if self._protokoll is None:
            return
        try:
            self._protokoll(zustand, grund)
        except Exception:  # noqa: BLE001 — das Protokoll darf den Takt nicht kippen
            _LOGGER.exception("Ambibox: Protokolleintrag fehlgeschlagen")

    def _statuswechsel_protokollieren(self) -> None:
        signatur = self._signatur()
        if signatur == self._letzte_signatur:
            return
        erster = self._letzte_signatur is None
        self._letzte_signatur = signatur
        zustand, grund = self._statustext()
        if not self._gelesen:
            _LOGGER.info("Ambibox: nicht erreichbar (%s)", grund)
        else:
            # Ein Fehler der Box ist eine Warnung wert — mit den Rohregistern,
            # denn genau die fehlten, um ihn hinterher einzuordnen.
            fehler = (
                self._zustand.session_state == SESSION_STATE_FEHLER
                or bool(self._zustand.fehler)
            )
            if fehler:
                _LOGGER.warning(
                    "Ambibox: %s — %s | %s | Rohregister: %s",
                    zustand, grund, self._log_codes(), self.rohregister(),
                )
            else:
                _LOGGER.info("Ambibox: %s — %s | %s", zustand, grund, self._log_codes())
        # Der erste Lesevorgang nach dem Start ist kein Wechsel, aber der
        # Ausgangspunkt — ohne ihn fehlt dem Protokoll der Anfang.
        self._eintragen(zustand, grund if not erster else f"{grund} (Start)")

    def _deuten(self, regs: list[int]) -> AutoZustand:
        """Rohregister in den Fahrzeugzustand übersetzen."""
        z = AutoZustand()

        z.verbunden = bool(mb.read_bool(regs, mb.OFF_EV_CONNECTED))
        z.replug_required = bool(mb.read_bool(regs, mb.OFF_REPLUG_REQUIRED))

        session = mb.read_u32(regs, mb.OFF_SESSION_STATE)
        z.session_state = session
        z.session_text = SESSION_STATES.get(
            session, "Unbekannt" if session is None else f"Zustand {session}"
        )
        if not z.verbunden:
            z.session_text = "Kein Fahrzeug angesteckt"

        protokoll = mb.read_u32(regs, mb.OFF_CHARGE_PROTOCOL)
        z.charge_protocol = protokoll
        z.protokoll_text = CHARGE_PROTOCOLS.get(protokoll) if protokoll is not None else None

        # Fahrzeugbatterie
        # 0,0 heißt „nicht gemeldet“: Die Box schreibt dort 0 statt NaN, wenn
        # das Fahrzeug keinen Wert liefert (für die Kapazität belegt —
        # Ansfelden, ISO 15118-2: 0,0 kWh). Ein Ladestand von exakt 0 % kommt
        # bei einem fahrbereiten Auto nicht vor; als Messwert gelesen startete
        # er Netzladen und hielt einen Ziel-Test bis 8 h blind am Laufen.
        soc = mb.read_f32(regs, mb.OFF_SOC)
        z.soc_pct = _runden(soc, 1) if soc is not None and 0 < soc <= 100 else None
        kapazitaet = mb.read_f32(regs, mb.OFF_CAPACITY)
        z.kapazitaet_kwh = _wh_to_kwh(kapazitaet) if kapazitaet and kapazitaet > 0 else None
        if z.soc_pct is not None and z.kapazitaet_kwh:
            z.energie_kwh = round(z.kapazitaet_kwh * z.soc_pct / 100.0, 2)
        z.soh_pct = _runden(mb.read_f32(regs, mb.OFF_SOH), 1)
        z.min_soc_pct = _runden(mb.read_f32(regs, mb.OFF_MIN_SOC), 1)
        z.max_soc_pct = _runden(mb.read_f32(regs, mb.OFF_MAX_SOC), 1)
        z.temperatur_c = _runden(mb.read_f32(regs, mb.OFF_BATTERY_TEMP), 1)
        z.zyklen = mb.read_u32(regs, mb.OFF_CYCLES)
        z.zeit_bis_voll_s = mb.read_u32(regs, mb.OFF_TIME_TO_FULL)

        # Leistung als Betrag. Die Richtung kommt aus dem Batteriezustand,
        # wenn das Fahrzeug ihn meldet, sonst aus dem Vorzeichen von Power AC
        # (positiv = Rückspeisen). Ansfelden, 05.11.2026: Der Skoda meldete
        # durchgehend Battery State 0, Power AC stand beim Rückspeisen auf
        # +4970 W, im Leerlauf auf −170 W (Eigenbedarf der Box).
        leistung_w = mb.read_i32(regs, mb.OFF_POWER_AC)
        z.leistung_kw = None if leistung_w is None else round(abs(leistung_w) / 1000.0, 3)
        battery_state = mb.read_u32(regs, mb.OFF_BATTERY_STATE)
        z.battery_state = battery_state
        z.battery_text = BATTERY_STATES.get(battery_state) if battery_state is not None else None
        if battery_state == BATTERY_STATE_CHARGE:
            z.richtung = "laden"
        elif battery_state == BATTERY_STATE_DISCHARGE:
            z.richtung = "entladen"
        elif battery_state in (None, 0) and leistung_w is not None and (
            abs(leistung_w) >= AMBIBOX_RICHTUNG_SCHWELLE_W
        ):
            z.richtung = "entladen" if leistung_w > 0 else "laden"
        else:
            z.richtung = "aus"
            # Ohne Ladevorgang ist eine Restleistung Messrauschen der
            # Ladeelektronik, kein Energiefluss ins Auto.
            if z.leistung_kw is not None and z.leistung_kw < AMBIBOX_RICHTUNG_SCHWELLE_W / 1000:
                z.leistung_kw = 0.0

        # „Lädt" ist der Sitzungszustand der Box (die Ladeschleife läuft),
        # in beide Richtungen.
        if z.richtung == "entladen" and session == SESSION_STATE_LAEDT:
            z.session_text = "Entlädt"

        # Stellbereich — für Schritt 2, aber schon jetzt aussagekräftig:
        # daran sieht man, ob die Box das Fahrzeug überhaupt regeln darf.
        # Platzhalter (0xFFFFFFFF …) gelten als „nicht gemeldet“ — sonst
        # stünde die Obergrenze des Handtests bei 4 Mio. kW.
        z.min_charge_kw = _w_to_kw(mb.read_u32_leistung(regs, mb.OFF_MIN_CHARGE_POWER))
        z.max_charge_kw = _w_to_kw(mb.read_u32_leistung(regs, mb.OFF_MAX_CHARGE_POWER))
        z.min_discharge_kw = _w_to_kw(mb.read_u32_leistung(regs, mb.OFF_MIN_DISCHARGE_POWER))
        z.max_discharge_kw = _w_to_kw(mb.read_u32_leistung(regs, mb.OFF_MAX_DISCHARGE_POWER))
        z.bidirektional_faehig = _rueckspeisen_moeglich(protokoll, z.max_discharge_kw)
        control_mode = mb.read_u32(regs, mb.OFF_CONTROL_MODE)
        z.control_mode = control_mode
        z.control_mode_text = (
            CONTROL_MODES.get(control_mode) if control_mode is not None else None
        )
        z.steuerbar = control_mode == CONTROL_MODE_CONTROLLABLE

        # Abfahrtsplanung
        z.abfahrt_in_s = mb.read_u32(regs, mb.OFF_SECONDS_TO_DEPARTURE)
        z.abfahrt_soc_pct = _runden(mb.read_f32(regs, mb.OFF_DEPARTURE_SOC), 1)
        z.abfahrt_energie_kwh = _wh_to_kwh(mb.read_u32(regs, mb.OFF_DEPARTURE_ENERGY))

        # Energie dieser Sitzung
        z.session_geladen_kwh = _wh_to_kwh(mb.read_f32(regs, mb.OFF_SESSION_IMPORT))
        z.session_entladen_kwh = _wh_to_kwh(mb.read_f32(regs, mb.OFF_SESSION_EXPORT))

        # Störungen aus beiden Flagsets zusammen — für die Anzeige ist es
        # eine Liste, die Herkunft interessiert erst bei der Fehlersuche.
        z.fehler = (
            _flags(mb.read_u32(regs, mb.OFF_EVCHARGER_ERROR), EVCHARGER_ERROR_BITS)
            + _flags(mb.read_u32(regs, mb.OFF_BATTERY_ERROR), BATTERY_ERROR_BITS)
        )
        return z

    # -- Manueller Lade-/Entladetest --------------------------------------
    #
    # Der Fahrplan steuert die Wallbox nicht. Dieser Weg existiert, um am
    # Gerät zu klären, was das Herstellerdokument offenlässt: mit welchem
    # Vorzeichen geladen wird, wie lange ein Sollwert ohne Nachschreiben
    # gilt, und ob sidOS dazwischenfunkt.

    @property
    def manuell_aktiv(self) -> bool:
        return self._manuell_richtung is not None

    def _manuell_ende(self) -> float | None:
        """Wann der Test spätestens endet (monotonic).

        Mit Ziel-Ladestand darf er bis ``AMBIBOX_MANUAL_MAX_MINUTES_ZIEL``
        laufen — aber nur, solange der Ladestand gelesen wird. Ohne ihn läuft
        der Test weiter (ein Lesefehler ist kein Abbruchgrund), blind aber
        höchstens so lange wie ein Test ohne Ziel: ``AMBIBOX_MANUAL_MAX_MINUTES``
        ab dem Ausfall. Kommt der Ladestand zurück, gilt wieder die volle Zeit.
        """
        if self._manuell_bis is None:
            return None
        if self._manuell_soc_weg_seit is None:
            return self._manuell_bis
        return min(
            self._manuell_bis,
            self._manuell_soc_weg_seit + AMBIBOX_MANUAL_MAX_MINUTES * 60,
        )

    @property
    def manuell_restsekunden(self) -> int | None:
        ende = self._manuell_ende()
        if ende is None:
            return None
        return max(0, int(ende - time.monotonic()))

    # Geschrieben wird nur am ESS-Block: Er macht die Box zum extern
    # geführten Speicher („Externe Steuerung“ in ihrer Oberfläche). Der Weg
    # direkt an die Ladestation (Holding 3000, bis 2.1.102 als Einstellung
    # „Ladestation direkt“) ließ sidOS daneben weiterregeln und ist entfernt;
    # von ihm bleibt nur der Notstopp im Nachlauf (``_nachlauf_schritt``).

    async def _sollwert_schreiben(self, watt: int) -> bool:
        return await self._treiber.async_write_ess_target_power(watt)

    async def _wecken(self) -> None:
        try:
            await self._treiber.async_ess_wake_up()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Ambibox: Weckruf fehlgeschlagen", exc_info=True)

    def _sollwert_watt(self, richtung: str, kw: float) -> int:
        """Sollwert mit dem Vorzeichen, das die Wallbox als Richtung versteht."""
        betrag = int(round(abs(kw) * 1000))
        laden_negativ = ambibox_charge_sign(self._config) == AMBIBOX_SIGN_NEGATIVE
        if richtung == "laden":
            return -betrag if laden_negativ else betrag
        return betrag if laden_negativ else -betrag

    async def async_manuell_start(
        self, richtung: str, kw: float, minuten: int,
        bis_soc_pct: float | None = None,
    ) -> tuple[bool, str]:
        """Laden oder Entladen von Hand starten.

        Mit ``bis_soc_pct`` endet der Test, sobald der gemessene Ladestand
        des Autos das Ziel erreicht (laden: ≥, entladen: ≤; zweimal in Folge
        gelesen); ``minuten`` bleibt das Sicherheitsnetz, dann bis
        ``AMBIBOX_MANUAL_MAX_MINUTES_ZIEL``.

        Gibt (Erfolg, Klartext) zurück — der Text landet im Panel, damit ein
        abgelehnter Versuch seinen Grund nennt statt nur zu scheitern.
        """
        if richtung not in ("laden", "entladen"):
            return False, f"Unbekannte Richtung: {richtung}"
        if self._treiber is None:
            return False, "Keine Verbindung zur Wallbox konfiguriert."
        if self._stillgelegt:
            return False, "Die Integration wird gerade beendet."
        # Ein zweiter Start (zweiter Browser, Doppelklick) drehte sonst die
        # Richtung ohne 0 W dazwischen und umging die Zeitgrenze.
        if self.manuell_aktiv or self._start_laeuft:
            return False, "Es läuft schon ein Test — erst stoppen."
        # Nach einem Lesefehler stammt der Zustand unten vom letzten guten
        # Lesen — angesteckt, steuerbar, Stellbereich können längst anders sein.
        if not self._gelesen:
            return False, "Die Wallbox ist gerade nicht erreichbar — gleich noch einmal versuchen."
        try:
            kw = float(kw)
        except (TypeError, ValueError):
            return False, "Die Leistung muss eine Zahl sein."
        if not math.isfinite(kw) or kw <= 0:
            return False, "Die Leistung muss größer als 0 kW sein."
        # Serverseitig begrenzen: auf den Stellbereich, den die Wallbox für
        # diese Richtung meldet (EV-Block und ESS-Block, der kleinere), nie
        # über die feste Obergrenze. Ablehnen statt stillschweigend kappen —
        # bei einem Test soll klar sein, was lief.
        z = self._zustand
        gemeldet = [
            w for w in (
                (z.max_charge_kw, z.ess_max_charge_kw) if richtung == "laden"
                else (z.max_discharge_kw, z.ess_max_discharge_kw)
            )
            if w is not None and w > 0
        ]
        obergrenze = min(gemeldet + [AMBIBOX_MANUAL_HARD_MAX_KW]) if gemeldet else min(
            AMBIBOX_MANUAL_FALLBACK_MAX_KW, AMBIBOX_MANUAL_HARD_MAX_KW
        )
        if kw > obergrenze + 1e-9:
            return False, (
                f"Höchstens {obergrenze:.1f} kW — "
                + ("so viel meldet die Wallbox für diese Richtung."
                   if gemeldet else "die Wallbox meldet keinen Stellbereich.")
            )
        # Ohne angestecktes Fahrzeug gibt es nichts zu steuern. Das ist keine
        # Förmlichkeit: Ein Sollwert ins Leere ließe sich nicht auswerten,
        # und genau die Auswertung ist der Zweck dieses Wegs.
        if not z.verbunden:
            return False, "Kein Fahrzeug angesteckt."
        if z.control_mode == 0:
            return False, "Die Wallbox meldet das Fahrzeug als nicht steuerbar."
        # Entladen nur mit dem Schalter — dann aber auch, wenn das Fahrzeug
        # kein Rückspeise-Protokoll aushandelt (DIN 70121): Die Ambibox kann
        # mit „Force Discharge“ trotzdem entladen. Die Warnung dazu steht in
        # den Einstellungen und am Knopf.
        if richtung == "entladen" and not self.entladen_erlaubt:
            return False, (
                "Entladen ist ausgeschaltet — in den Einstellungen (Reiter Wallbox) "
                "unter „Entladen erlauben“."
            )

        if self._roh_ess is None:
            return False, (
                "Die Wallbox liefert keinen ESS-Block (Speicherebene von sidOS) — "
                "ohne ihn lässt sie sich nicht steuern."
            )

        ziel: float | None = None
        if bis_soc_pct is not None:
            try:
                ziel = float(bis_soc_pct)
            except (TypeError, ValueError):
                return False, "Der Ziel-Ladestand muss eine Zahl sein."
            if not math.isfinite(ziel) or not 1 <= ziel <= 100:
                return False, "Der Ziel-Ladestand muss zwischen 1 und 100 % liegen."
            soc = z.soc_pct
            if soc is None:
                return False, (
                    "Der Ladestand des Autos ist unbekannt — ohne ihn lässt sich "
                    "kein Ziel-Ladestand prüfen. Ohne Ziel starten oder warten, "
                    "bis die Wallbox ihn meldet."
                )
            if self._ziel_erreicht(richtung, soc, ziel):
                return False, (
                    f"Das Auto steht schon bei {_de(soc, 0)} % — das Ziel "
                    f"{_de(ziel, 0)} % ist beim "
                    f"{'Laden' if richtung == 'laden' else 'Entladen'} schon erreicht."
                )
            # Ein Ziel jenseits der Grenzen, die das Fahrzeug meldet, erreicht
            # der Test nie — er hielte die Box bis zu 8 h in externer Führung.
            if richtung == "laden" and z.max_soc_pct and 0 < z.max_soc_pct < ziel:
                return False, (
                    f"Das Auto lädt höchstens bis {_de(z.max_soc_pct, 0)} % "
                    "(Ladegrenze im Fahrzeug) — Ziel darunter wählen."
                )
            if richtung == "entladen" and z.min_soc_pct and ziel < z.min_soc_pct <= 100:
                return False, (
                    f"Das Auto gibt höchstens bis {_de(z.min_soc_pct, 0)} % ab "
                    "(Mindest-Ladestand im Fahrzeug) — Ziel darüber wählen."
                )

        hoechstens = (
            AMBIBOX_MANUAL_MAX_MINUTES_ZIEL if ziel is not None
            else AMBIBOX_MANUAL_MAX_MINUTES
        )
        minuten = max(1, min(int(minuten or 1), hoechstens))
        watt = self._sollwert_watt(richtung, kw)

        # Ab hier bis zum Setzen des Zustands: Keepalive, Nachlauf und
        # Automatik halten still (``_start_laeuft``) — ein Nachlauf-Schritt in
        # den awaits schrieb sonst 0 W oder gar Stop Charge NACH dem
        # Startsollwert. Ein Stopp in dieser Zeit erhöht ``_befehl_nr``.
        befehl = self._befehl_nr
        self._start_laeuft = True
        try:
            # Aufwecken vor dem ersten Sollwert: Schläft die Box, ginge der
            # Wert sonst ins Leere. Ein Fehlschlag ist kein Abbruchgrund —
            # nicht jedes Gerät braucht den Weckruf.
            await self._wecken()
            geschrieben = await self._sollwert_schreiben(watt)
        finally:
            self._start_laeuft = False

        if not geschrieben:
            # „Nicht bestätigt“ heißt nicht „nicht angekommen“: Bei einem
            # Timeout (2 s, keine Wiederholung) kann die Box den Sollwert
            # übernommen haben — dann lüde das Auto ohne laufenden Test, bis
            # der Watchdog der Box greift. Also immer zurücknehmen, mit
            # Nachlauf (der endet von selbst, sobald sidOS freigibt).
            fehler = self._fehlertext()
            if self._stillgelegt:
                await self._null_nach_ueberholtem_start()
            else:
                try:
                    await self._treiber.async_write_ess_target_power(0)
                except Exception:  # noqa: BLE001
                    _LOGGER.debug("Ambibox: 0 W nach gescheitertem Start fehlgeschlagen",
                                  exc_info=True)
                self._letzter_sollwert_w = 0
                # Ein Test oder die Automatik kann in diesem await übernommen
                # haben — dann gilt deren Sollwert, kein Nachlauf.
                if not (self.manuell_aktiv or self._start_laeuft
                        or self._auto_soll_kw is not None or self._stillgelegt):
                    self._nachlauf_starten()
            self._manuell_fehler = fehler
            self._handtest_melden("start_schreibfehler", {"richtung": richtung})
            self._melden()
            return False, f"Sollwert nicht angekommen: {self._manuell_fehler}"

        # Hat das Entladen der Integration den Start überholt (es lief
        # während der beiden awaits oben), ist niemand mehr da, der den
        # Sollwert nachschreibt oder zurücknimmt — also gleich selbst.
        if self._stillgelegt:
            await self._null_nach_ueberholtem_start()
            return False, "Die Integration wird gerade beendet."

        # Ein Stopp kam, während der Start noch schrieb: Er hat 0 W vor
        # unserem Sollwert geschrieben — also jetzt zurücknehmen, mit
        # Nachlauf, statt den Test für die volle Dauer laufen zu lassen.
        if self._befehl_nr != befehl:
            ok = await self._treiber.async_write_ess_target_power(0)
            self._letzter_sollwert_w = 0
            self._nachlauf_starten()
            if not ok:
                self._manuell_fehler = self._fehlertext()
            self._melden()
            return False, "Der Test wurde während des Starts gestoppt."

        # Ein neuer Test löst den Nachlauf des vorigen ab: Ab jetzt gilt sein
        # Sollwert, nicht mehr die 0 W. Ebenso die Automatik — ohne 0 W, ihr
        # Sollwert ist eben überschrieben. Nach dem Test beginnt sie mit einer
        # frischen Entscheidung des Executors, nie mit dem Wert von vorher.
        self._nachlauf_seit = self._nachlauf_bis = None
        if self._auto_soll_kw is not None:
            _LOGGER.info("Ambibox: Automatik vom Handtest abgelöst (%s)", self._auto_modus)
        self._auto_soll_kw = None
        self._auto_modus = None
        self._auto_gesetzt_um = None
        jetzt = time.monotonic()
        self._manuell_richtung = richtung
        self._manuell_kw = abs(float(kw))
        self._manuell_watt = watt
        self._manuell_bis = jetzt + minuten * 60
        self._manuell_seit = jetzt
        self._manuell_fehler = None
        self._manuell_ende_grund = None
        self._manuell_box_ok = False
        self._manuell_bis_soc = ziel
        self._manuell_soc_weg_seit = None
        self._manuell_fluss_um = jetzt
        self._manuell_schreibfehler = 0
        self._ziel_treffer = 0
        self._ziel_lese_nr = self._lese_nr
        self._letzter_sollwert_w = watt
        bis_text = "" if ziel is None else f" bis {_de(ziel, 0)} %"
        dauer_text = f"für {minuten} min" if ziel is None else f"höchstens {minuten} min"
        _LOGGER.info(
            "Ambibox: manueller Test %s mit %.2f kW (Sollwert %d W) für %d min, Ziel %s | vorher %s",
            richtung, self._manuell_kw, watt, minuten, ziel, self._log_codes(),
        )
        self._eintragen(
            f"Wallbox: Handtest {richtung.capitalize()} gestartet",
            f"{_de(self._manuell_kw, 1)} kW{bis_text} {dauer_text}, Sollwert {watt} W"
            f" · Box vorher: {self._zustand.session_text}"
            + (
                f" · Fahrzeug ohne Rückspeise-Protokoll ({self._zustand.protokoll_text or 'unbekannt'})"
                if richtung == "entladen" and not self._zustand.bidirektional_faehig else ""
            ),
        )
        self._melden()
        return True, (
            f"{richtung.capitalize()} mit {_de(self._manuell_kw, 1)} kW{bis_text} "
            f"{dauer_text} gestartet."
        )

    async def _null_nach_ueberholtem_start(self) -> None:
        """Das Entladen hat einen Start überholt: 0 W, abgesichert wie jedes
        andere Beenden (harter Stopp, wenn die 0 W nicht bestätigt sind),
        dann die Verbindung schließen, die der Start neu aufgebaut hat."""
        try:
            ok = bool(await self._treiber.async_write_ess_target_power(0))
        except Exception:  # noqa: BLE001
            ok = False
            _LOGGER.debug("Ambibox: 0 W nach überholtem Start fehlgeschlagen", exc_info=True)
        self._letzter_sollwert_w = 0
        await self._beim_beenden_absichern(ok)
        try:
            await self._treiber.async_close()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Ambibox: Fehler beim Schließen der Verbindung", exc_info=True)

    def _fehlertext(self) -> str:
        """Letzter Treiberfehler ohne Host/Port (Panel, Status)."""
        return _ohne_adresse(
            getattr(self._treiber, "last_error", None) or "Schreiben fehlgeschlagen",
            self.host, ambibox_port(self._config),
        )

    def _fehlerart(self) -> str:
        """Art des letzten Treiberfehlers (connect/read/write) — für die
        Telemetrie, die keinen Fehlertext mit Adresse tragen darf."""
        art = getattr(self._treiber, "last_error_art", None)
        return art if isinstance(art, str) else "unbekannt"

    def _handtest_melden(self, kennung: str, kontext: dict | None = None) -> None:
        """Störung des Handtests an die Telemetrie (Kategorie ambibox_test)."""
        if self._stoerung is None:
            return
        z = self._zustand
        try:
            self._stoerung(
                category="ambibox_test",
                severity="warning",
                message_hash=kennung,
                context={
                    "grund": kennung,
                    "art": self._fehlerart(),
                    "session_state": z.session_state,
                    "control_mode": z.control_mode,
                    "ess_state": z.ess_state,
                    **(kontext or {}),
                },
            )
        except Exception:  # noqa: BLE001 — Telemetrie darf nichts kippen
            _LOGGER.debug("Ambibox: Telemetrie-Meldung fehlgeschlagen", exc_info=True)

    @staticmethod
    def _ziel_erreicht(richtung: str | None, soc: float, ziel: float) -> bool:
        if richtung == "laden":
            return soc >= ziel
        if richtung == "entladen":
            return soc <= ziel
        return False

    def _ziel_pruefen(self) -> str | None:
        """Grund zum Beenden, wenn der Ziel-Ladestand erreicht ist.

        Erreicht heißt: zwei Lesevorgänge in Folge am Ziel — ein einzelner
        Ausreißer beendet nichts. Fällt der Ladestand aus, läuft der Test
        weiter — einmal ins Log und ins Protokoll, und die Restzeit schrumpft
        auf das gewöhnliche Maß (``_manuell_ende``). Ein einzelner Lesefehler
        beendet nichts.
        """
        ziel = self._manuell_bis_soc
        if ziel is None:
            return None
        # Ein einzelner verfehlter Lesevorgang (2 s, keine Wiederholung) ist
        # kein Ausfall des Ladestands — erst nach ``AMBIBOX_LESE_TOLERANZ_S``,
        # wie bei der Automatik. Gezählt wird ohnehin nur eine neue Messung.
        soc = self._zustand.soc_pct if self._lesen_frisch else None
        if soc is None:
            if self._manuell_soc_weg_seit is None:
                jetzt = time.monotonic()
                # Die Zeitrechnung läuft ab dem letzten guten Lesen, nicht ab
                # dem Ablauf der Toleranz.
                self._manuell_soc_weg_seit = (
                    jetzt if self._gelesen or self._gelesen_um is None
                    else min(jetzt, self._gelesen_um)
                )
                ende = self._manuell_ende()
                rest_min = (
                    AMBIBOX_MANUAL_MAX_MINUTES if ende is None
                    else max(0, math.ceil((ende - jetzt) / 60))
                )
                text = (
                    f"Ladestand des Autos nicht lesbar — Ziel {_de(ziel, 0)} % "
                    f"nicht prüfbar, Test endet spätestens in {rest_min} min"
                )
                _LOGGER.warning("Ambibox: %s | %s", text, self._log_codes())
                self._eintragen("Wallbox: Handtest ohne Ladestand", text)
                self._melden()
            return None
        if self._manuell_soc_weg_seit is not None:
            self._manuell_soc_weg_seit = None
            _LOGGER.info("Ambibox: Ladestand des Autos wieder lesbar (%s %%)", soc)
            self._eintragen(
                "Wallbox: Handtest mit Ladestand",
                f"Ladestand wieder lesbar ({_de(soc, 0)} %), Ziel {_de(ziel, 0)} %",
            )
        if self._lese_nr == self._ziel_lese_nr:
            return None  # keine neue Messung seit der letzten Prüfung
        self._ziel_lese_nr = self._lese_nr
        if not self._ziel_erreicht(self._manuell_richtung, soc, ziel):
            self._ziel_treffer = 0
            return None
        self._ziel_treffer += 1
        if self._ziel_treffer < 2:
            return None
        return f"Ziel-Ladestand erreicht ({_de(soc, 0)} %, Ziel {_de(ziel, 0)} %)"

    def _stillstand_pruefen(self) -> str | None:
        """Test mit Ziel: Fließt seit ``AMBIBOX_ZIEL_STILLSTAND_S`` nichts in
        Testrichtung, steht das Auto an einer eigenen Grenze."""
        if self._manuell_bis_soc is None or self._manuell_fluss_um is None:
            return None
        jetzt = time.monotonic()
        if self._gelesen and self._zustand.richtung == self._manuell_richtung:
            self._manuell_fluss_um = jetzt
            return None
        if jetzt - self._manuell_fluss_um < AMBIBOX_ZIEL_STILLSTAND_S:
            return None
        return (
            f"Das Auto nimmt seit {int(AMBIBOX_ZIEL_STILLSTAND_S // 60)} min nichts "
            "mehr an — vermutlich eine Grenze im Fahrzeug. Test beendet."
        )

    async def async_manuell_stopp(self, grund: str = "Von Hand beendet") -> bool:
        """Den manuellen Test beenden und die Wallbox freigeben."""
        war_aktiv = self.manuell_aktiv
        # Auch ein Start, der gerade noch schreibt, gilt als gestoppt.
        self._befehl_nr += 1
        self._manuell_richtung = None
        self._manuell_kw = 0.0
        self._manuell_watt = None
        self._manuell_bis = None
        self._manuell_seit = None
        self._manuell_bis_soc = None
        self._manuell_soc_weg_seit = None
        self._manuell_fluss_um = None
        if war_aktiv:
            self._manuell_ende_grund = grund
        if self._treiber is None:
            return False
        # 0 W am ESS-Block. Kein Stop Charge an der Ladestation: Das wäre der
        # Griff an sidOS vorbei. Wann die Box die externe Führung wieder
        # abgibt, sagt das Dokument nicht — darum der Nachlauf: 0 W weiter
        # nachschreiben, bis sidOS wieder „steuerbar“ meldet, und hart
        # stoppen, falls die Box trotzdem weiterlädt (``_nachlauf_schritt``).
        ok = await self._treiber.async_write_ess_target_power(0)
        if war_aktiv:
            if self._stillgelegt:
                # Das Entladen kam während des Schreibens: Den Nachlauf führt
                # niemand mehr — absichern wie ``async_shutdown``.
                await self._beim_beenden_absichern(ok)
            else:
                self._nachlauf_starten()
        self._letzter_sollwert_w = 0
        if war_aktiv:
            _LOGGER.info("Ambibox: manueller Test beendet (%s) | %s", grund, self._log_codes())
            self._eintragen("Wallbox: Handtest beendet", grund)
        self._melden()
        return ok

    async def async_keepalive(self) -> None:
        """Den Sollwert nachschreiben, solange der Test läuft.

        Läuft die Zeit ab, wird gestoppt. Beides gehört zusammen: Der
        Nachschreib-Takt ist auch die Uhr, die den Test beendet. Ohne
        Nachschreiben gibt die Box nach ~60 s mit „Fehler“ auf (Ansfelden,
        05.11.2026); den Takt setzt ``AMBIBOX_KEEPALIVE_S``. Ein Lauf, der
        noch an der Box hängt, und ein laufender Start werden übersprungen.
        """
        if self._treiber is None or self._keepalive_laeuft or self._start_laeuft:
            return
        self._keepalive_laeuft = True
        try:
            await self._keepalive()
        finally:
            self._keepalive_laeuft = False

    async def _keepalive(self) -> None:
        # Entladen ohne Schalter: nie weiterschreiben — auch wenn ein Start
        # noch in seinen awaits steckte, als der Schalter ausging.
        if not self.entladen_erlaubt:
            if self.manuell_aktiv and self._manuell_richtung == "entladen":
                await self.async_manuell_stopp(ENTLADEN_AUS_GRUND)
                return
            if not self.manuell_aktiv and (self._auto_soll_kw or 0.0) < 0:
                await self.async_auto_aus(ENTLADEN_AUS_GRUND)
                return
        if not self.manuell_aktiv:
            if self._auto_soll_kw is not None:
                if (
                    self._auto_gesetzt_um is not None
                    and time.monotonic() - self._auto_gesetzt_um > AUTO_SOLLWERT_MAX_ALTER_S
                ):
                    self.auto_melden("veraltet", {
                        "alter_s": int(time.monotonic() - self._auto_gesetzt_um),
                    })
                    await self.async_auto_aus(
                        "Sollwert nicht mehr erneuert (Automatik abgeschaltet oder Regelung steht)"
                    )
                elif not self.auto_verfuegbar:
                    await self.async_auto_aus(
                        "Auto abgesteckt oder nicht steuerbar" if self._lesen_frisch
                        else "Wallbox nicht erreichbar"
                    )
                else:
                    await self._auto_schreiben()
                return
            if self._nachlauf_bis is not None:
                await self._nachlauf_schritt()
            return
        # Das Ziel zuerst: Es setzt bei einem Ausfall des Ladestands auch die
        # Restzeit herab, die die Zeile danach prüft. Ein erreichtes Ziel ist
        # das gewollte Ende, keine Störung — keine Telemetrie.
        ziel_grund = self._ziel_pruefen()
        if ziel_grund is not None:
            await self.async_manuell_stopp(ziel_grund)
            return
        ende = self._manuell_ende()
        if ende is not None and time.monotonic() >= ende:
            await self.async_manuell_stopp(
                "Zeit abgelaufen" if self._manuell_soc_weg_seit is None
                else "Zeit abgelaufen (Ladestand des Autos nicht lesbar)"
            )
            return
        # Fährt das Auto weg oder meldet die Box einen Fehler, hat der Test
        # sich erledigt — weiterzuschreiben brächte nichts.
        if self._gelesen and not self._zustand.verbunden:
            await self.async_manuell_stopp("Fahrzeug nicht mehr angesteckt")
            return
        aufgabe = self._box_gibt_auf()
        if aufgabe is not None:
            kennung, text = aufgabe
            await self._abbrechen(kennung, text)
            return
        if self._gegenrichtung():
            await self._abbrechen(
                "gegenrichtung",
                "Die Wallbox arbeitet in Gegenrichtung — Vorzeichen-Einstellung prüfen.",
            )
            return
        stillstand = self._stillstand_pruefen()
        if stillstand is not None:
            # Eine Beobachtung, keine Störung: im Panel, ohne Telemetrie.
            self._manuell_fehler = stillstand
            await self.async_manuell_stopp(stillstand)
            return
        watt = self._manuell_watt
        if watt is None:
            watt = self._sollwert_watt(self._manuell_richtung or "laden", self._manuell_kw)
        if not await self._sollwert_schreiben(watt):
            self._manuell_fehler = self._fehlertext()
            self._manuell_schreibfehler += 1
            if self._manuell_schreibfehler == AMBIBOX_SCHREIBFEHLER_MELDEN_AB:
                self._handtest_melden("schreibfehler", {
                    "richtung": self._manuell_richtung,
                    "in_folge": self._manuell_schreibfehler,
                })
            self._melden()
        else:
            self._manuell_schreibfehler = 0
            self._letzter_sollwert_w = watt

    def _nachlauf_starten(self) -> None:
        jetzt = time.monotonic()
        self._nachlauf_seit = jetzt
        self._nachlauf_bis = jetzt + AMBIBOX_NACHLAUF_S
        self._nachlauf_treffer = 0
        self._nachlauf_hart = False
        self._nachlauf_ruhig = False
        self._nachlauf_lese_nr = self._lese_nr

    # -- Auto als Batterie (Beta) -----------------------------------------

    @property
    def auto_verfuegbar(self) -> bool:
        """Angesteckt, voll steuerbar, mit Ladestand und ESS-Block — nur dann
        zählt das Auto im Plan und wird geregelt. Ein einzelner verfehlter
        Lesevorgang zählt nicht (``AMBIBOX_LESE_TOLERANZ_S``).

        „Nur begrenzbar“ (Control Mode 2) zählt nicht: Die Box nimmt dann
        keinen Sollwert an, sidOS führt selbst. Ansfelden 16.12.2026: Die
        Automatik schrieb 6 kW, die Box lud nach Tarif mit 10,5 kW weiter —
        und ihr Ende stoppte diese Ladung hart."""
        z = self._zustand
        return (
            self._lesen_frisch
            and z.verbunden
            and z.control_mode == CONTROL_MODE_CONTROLLABLE
            and z.soc_pct is not None
            and self._roh_ess is not None
        )

    @property
    def auto_aktiv(self) -> bool:
        return self._auto_soll_kw is not None

    def abfahrt(self, jetzt: datetime | None = None) -> datetime | None:
        """Wann das Auto wegfährt: Panel-Eingabe, sonst die der Box."""
        if self._abfahrt_manuell is not None:
            return self._abfahrt_manuell
        s = self._zustand.abfahrt_in_s
        if self._gelesen and s and 0 < s < 7 * 86400:
            return (jetzt or datetime.now(timezone.utc)) + timedelta(seconds=int(s))
        return None

    def abfahrt_setzen(self, wann: datetime | None) -> None:
        self._abfahrt_manuell = wann
        self._eintragen(
            "Wallbox: Abfahrt",
            "unbekannt" if wann is None else f"um {wann.astimezone().strftime('%d.%m. %H:%M')}",
        )
        self._melden()

    async def async_auto_setzen(self, kw: float, modus: str, grund: str) -> None:
        """Sollwert der Automatik übernehmen und sofort schreiben."""
        if (self._treiber is None or self.manuell_aktiv or self._start_laeuft
                or self._stillgelegt):
            return
        if not self.auto_verfuegbar:
            await self.async_auto_aus("Auto nicht steuerbar oder abgesteckt")
            return
        if float(kw) < 0 and not self.entladen_erlaubt:
            # Zweite Sicherung neben dem Executor (max_entladen 0): ohne
            # Schalter wird nie ein Entlade-Sollwert geschrieben.
            kw, modus, grund = 0.0, "ruhe", ENTLADEN_AUS_GRUND
        if self._auto_soll_kw is None:
            if self._nachlauf_bis is not None and abs(float(kw)) < 0.05:
                # Ruhe ändert am Gerät nichts gegenüber dem Nachlauf, der
                # ohnehin 0 W hält — er läuft weiter, samt Trefferzählung und
                # hartem Stopp. Bis 2.1.105 löste schon „ruhe“ ihn ab: Der
                # Executor ruft alle 30 s, der harte Stopp braucht ~35 s, und
                # eine Box, die nach dem Handtest weiterlud, blieb unbemerkt.
                return
            # Ein laufender Nachlauf endet: ab jetzt führt die Automatik
            # mit einem eigenen Sollwert.
            self._nachlauf_seit = self._nachlauf_bis = None
            await self._wecken()
            # Ein Handtest, der in den Weckruf fiel, hat Vorrang.
            if self._stillgelegt or self.manuell_aktiv or self._start_laeuft:
                return
        if modus != self._auto_modus:
            _LOGGER.info("Ambibox: Automatik %s → %s (%s) | %s",
                         self._auto_modus, modus, grund, self._log_codes())
            self._eintragen("Wallbox: Auto als Batterie", grund)
        self._auto_soll_kw = float(kw)
        self._auto_modus = modus
        self._auto_grund = grund
        self._auto_gesetzt_um = time.monotonic()
        await self._auto_schreiben()
        self._melden()

    async def _auto_schreiben(self) -> None:
        kw = self._auto_soll_kw or 0.0
        watt = 0 if abs(kw) < 0.05 else self._sollwert_watt(
            "laden" if kw > 0 else "entladen", abs(kw)
        )
        if await self._sollwert_schreiben(watt):
            self._letzter_sollwert_w = watt
            self._auto_schreibfehler = 0
            if watt != 0:
                self._auto_nicht_null_um = time.monotonic()
        else:
            _LOGGER.debug("Ambibox: Automatik-Sollwert nicht geschrieben: %s",
                          self._treiber.last_error)
            # Erst nach mehreren Fehlschlägen in Folge, und nur die Art des
            # Fehlers — der Text nennt Host und Port der Wallbox.
            self._auto_schreibfehler += 1
            if self._auto_schreibfehler == AMBIBOX_SCHREIBFEHLER_MELDEN_AB:
                self.auto_melden("schreibfehler", {
                    "art": self._fehlerart(), "in_folge": self._auto_schreibfehler,
                    "soll_w": watt,
                })

    def auto_melden(self, kennung: str, kontext: dict | None = None) -> None:
        """Störung der Automatik an die Telemetrie (Kategorie auto_batterie)."""
        if self._stoerung is None:
            return
        z = self._zustand
        try:
            self._stoerung(
                category="auto_batterie",
                severity="warning",
                message_hash=kennung,
                context={
                    "grund": kennung,
                    "modus": self._auto_modus,
                    "soc_pct": z.soc_pct,
                    "session_state": z.session_state,
                    "control_mode": z.control_mode,
                    "ess_state": z.ess_state,
                    **(kontext or {}),
                },
            )
        except Exception:  # noqa: BLE001 — Telemetrie darf nichts kippen
            _LOGGER.debug("Ambibox: Telemetrie-Meldung fehlgeschlagen", exc_info=True)

    async def async_auto_aus(self, grund: str) -> bool:
        """Automatik beenden: 0 W und Nachlauf wie nach einem Handtest.

        Gibt zurück, ob die 0 W angekommen sind (True ohne Automatik)."""
        if self._auto_soll_kw is None:
            return True
        # Hat die Automatik die Box zuletzt selbst bewegt? Nur dann kann ein
        # Fluss nach dem Ende von uns stammen. Fließt Strom, obwohl wir seit
        # dem Nachlauf-Fenster nur 0 W geschrieben haben, lädt sidOS aus
        # eigener Logik (Tarif, Abfahrt) — das ist nicht unser Nachlauf.
        # Ansfelden 16.12.2026: Eine Pause beendete die Automatik (seit 80 min
        # „ruhe“), der Nachlauf sah sidOS' Tarifladung mit 10,4 kW und stoppte
        # die Ladestation hart; danach „Fehler“, neu anstecken nötig.
        war_laufend = abs(self._auto_soll_kw) >= 0.05 or (
            self._auto_nicht_null_um is not None
            and time.monotonic() - self._auto_nicht_null_um < AMBIBOX_NACHLAUF_S
        )
        self._auto_soll_kw = None
        self._auto_modus = None
        self._auto_grund = grund
        self._auto_gesetzt_um = None
        self._auto_schreibfehler = 0
        ok = True
        if self._treiber is not None and not self.manuell_aktiv and not self._start_laeuft:
            try:
                ok = bool(await self._treiber.async_write_ess_target_power(0))
            except Exception:  # noqa: BLE001
                ok = False
                _LOGGER.debug("Ambibox: 0 W beim Ende der Automatik fehlgeschlagen", exc_info=True)
            self._letzter_sollwert_w = 0
            if war_laufend and not (
                self.manuell_aktiv or self._auto_soll_kw is not None
            ):
                if self._stillgelegt:
                    # Shutdown kam während des Schreibens (oder ruft uns
                    # selbst): Den Nachlauf führt niemand mehr.
                    await self._beim_beenden_absichern(ok)
                else:
                    self._nachlauf_starten()
        _LOGGER.info("Ambibox: Automatik beendet (%s) | %s", grund, self._log_codes())
        self._eintragen("Wallbox: Auto als Batterie beendet", grund)
        self._melden()
        return ok

    async def _nachlauf_schritt(self) -> None:
        """Nach dem Stopp am ESS-Block: 0 W halten, bis sidOS freigibt.

        Endet, sobald sidOS wieder „steuerbar“ meldet und kein Strom mehr
        fließt, spätestens nach ``AMBIBOX_NACHLAUF_S``. Lädt oder entlädt die
        Box nach der Frist weiter, geht ein Stop Charge an die Ladestation —
        der Griff an sidOS vorbei ist hier das kleinere Übel als ein Auto,
        das ungewollt mit voller Leistung weiterlädt.

        Gewertet werden nur Messungen, die nach der Frist gelesen wurden, je
        Lesevorgang einmal; ohne frische Messung weder Treffer noch „frei“.
        """
        if self._start_laeuft:
            return
        jetzt = time.monotonic()
        z = self._zustand
        frist_ab = (
            None if self._nachlauf_seit is None
            else self._nachlauf_seit + AMBIBOX_NACHLAUF_FRIST_S
        )
        frisch = (
            self._gelesen
            and frist_ab is not None
            and self._gelesen_um is not None
            and self._gelesen_um >= frist_ab
        )
        fliesst = (
            z.leistung_kw is not None
            and z.richtung != "aus"
            and z.leistung_kw >= AMBIBOX_NACHLAUF_SCHWELLE_KW
        )
        if frisch and not fliesst and z.ess_state == 0:
            _LOGGER.info("Ambibox: Nachlauf beendet, sidOS wieder steuerbar | %s", self._log_codes())
            self._nachlauf_seit = self._nachlauf_bis = None
            return
        if frisch and z.control_mode != CONTROL_MODE_CONTROLLABLE:
            # Die Box nimmt keinen Sollwert mehr an („Nur begrenzbar“ oder
            # „Nicht steuerbar“): Was jetzt fließt, entscheidet sidOS selbst.
            # Kein harter Stopp — der beendete am 16.12.2026 eine Tarifladung
            # endgültig (Ansfelden, Box danach „Fehler“, neu anstecken nötig).
            _LOGGER.info("Ambibox: Nachlauf beendet, Box nicht mehr voll steuerbar | %s",
                         self._log_codes())
            self._nachlauf_seit = self._nachlauf_bis = None
            return
        if self._nachlauf_bis is not None and jetzt >= self._nachlauf_bis:
            offen = self._nachlauf_treffer >= 1 or not self._nachlauf_ruhig
            self._nachlauf_seit = self._nachlauf_bis = None
            if not offen:
                _LOGGER.info("Ambibox: Nachlauf nach %d s beendet | %s",
                             int(AMBIBOX_NACHLAUF_S), self._log_codes())
                return
            self._nachlauf_offen_melden(fliesst)
            return

        try:
            await self._treiber.async_write_ess_target_power(0)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Ambibox: 0 W im Nachlauf fehlgeschlagen", exc_info=True)
        if self._nachlauf_abgeloest():
            return

        if frisch and self._lese_nr != self._nachlauf_lese_nr:
            self._nachlauf_lese_nr = self._lese_nr
            self._nachlauf_treffer = self._nachlauf_treffer + 1 if fliesst else 0
            if not fliesst:
                self._nachlauf_ruhig = True
        if self._nachlauf_hart or self._nachlauf_treffer < AMBIBOX_NACHLAUF_TREFFER:
            return

        laufzeit_s = None if self._nachlauf_seit is None else int(jetzt - self._nachlauf_seit)
        text = (
            f"Die Wallbox {'lädt' if z.richtung == 'laden' else 'entlädt'} "
            f"{laufzeit_s} s nach dem Stopp noch mit {_de(z.leistung_kw, 1)} kW "
            f"(sidOS: {z.ess_state_text or z.ess_state}) — Ladestation hart gestoppt."
        )
        ok = await self._hart_stoppen(im_nachlauf=True)
        if self._nachlauf_abgeloest():
            return
        if not ok:
            # Nicht angekommen: im nächsten Lauf wieder versuchen, statt den
            # einzigen harten Stopp zu verbrauchen und „gestoppt“ zu melden.
            _LOGGER.debug("Ambibox: harter Stopp nicht angekommen — nächster Lauf versucht es erneut")
            return
        self._nachlauf_hart = True
        _LOGGER.warning("Ambibox: %s | %s | Rohregister: %s", text, self._log_codes(), self.rohregister())
        self._eintragen("Wallbox: weitergelaufen nach dem Stopp", text)
        if self._stoerung is not None:
            try:
                self._stoerung(
                    category="ambibox_test",
                    severity="warning",
                    message_hash="nachlauf",
                    context={
                        "grund": "nachlauf",
                        "laufzeit_s": laufzeit_s,
                        "richtung": z.richtung,
                        "kw": z.leistung_kw,
                        "session_state": z.session_state,
                        "ess_state": z.ess_state,
                    },
                )
            except Exception:  # noqa: BLE001 — Telemetrie darf nichts kippen
                _LOGGER.debug("Ambibox: Telemetrie-Meldung fehlgeschlagen", exc_info=True)
        self._melden()

    def _nachlauf_offen_melden(self, fliesst: bool) -> None:
        """Der Nachlauf ist abgelaufen, ohne dass die Box freigegeben hat —
        und sie lief zuletzt weiter oder war nach der Frist nie ohne Fluss
        zu sehen. Still auslaufen ließe ein Auto, das weiterlädt, unbemerkt."""
        z = self._zustand
        minuten = int(AMBIBOX_NACHLAUF_S // 60)
        if self._nachlauf_treffer >= 1 and fliesst:
            text = (
                f"Die Wallbox {'lädt' if z.richtung == 'laden' else 'entlädt'} "
                f"{minuten} min nach dem Stopp noch mit {_de(z.leistung_kw, 1)} kW"
                + (" — trotz hartem Stopp" if self._nachlauf_hart else "")
                + ". Bitte an der Wallbox prüfen."
            )
        else:
            text = (
                f"Die Wallbox hat {minuten} min nach dem Stopp nicht gemeldet, "
                "dass sie aufgehört hat — bitte an der Wallbox prüfen."
            )
        _LOGGER.warning("Ambibox: %s | %s | Rohregister: %s",
                        text, self._log_codes(), self.rohregister())
        self._eintragen("Wallbox: Nachlauf ohne Freigabe", text)
        self._manuell_fehler = text
        self._handtest_melden("nachlauf_offen", {
            "treffer": self._nachlauf_treffer,
            "hart": self._nachlauf_hart,
            "ruhig_gesehen": self._nachlauf_ruhig,
            "gelesen": self._gelesen,
            "richtung": z.richtung,
            "kw": z.leistung_kw,
        })
        self._melden()

    def _nachlauf_abgeloest(self) -> bool:
        """Hat während eines awaits ein Test, die Automatik oder das Ende
        des Nachlaufs übernommen? Dann darf der Schritt nichts mehr tun —
        sonst träfe sein Stop Charge den neuen Test."""
        return (
            self._nachlauf_bis is None or self.manuell_aktiv
            or self._start_laeuft or self._auto_soll_kw is not None
        )

    async def _hart_stoppen(self, im_nachlauf: bool = False) -> bool:
        """Target Power 0 und Stop Charge an der Ladestation (EV-Block).

        Aus dem Nachlauf: Hat im ersten await ein neuer Test oder die
        Automatik übernommen, geht kein Stop Charge mehr hinaus — er landete
        sonst zwischen Weckruf und Sollwert des neuen Tests.
        """
        try:
            ok_null = await self._treiber.async_write_target_power(0)
            if im_nachlauf and self._nachlauf_abgeloest():
                return False
            ok_stopp = await self._treiber.async_stop_charge()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Ambibox: harter Stopp fehlgeschlagen", exc_info=True)
            return False
        return bool(ok_null) and bool(ok_stopp)

    def _box_gibt_auf(self) -> tuple[str, str] | None:
        """Meldet die Box „Fehler“ oder „Nicht steuerbar“? Dann ist der Test vorbei.

        Sommer, 11.12.2026: 53 s nach dem Start eines Entladetests meldete die
        Box Sitzungszustand 9 („Fehler“) und Control Mode 0, ohne Fehlerbit —
        und blieb so bis zum Abstecken am Morgen. Der Test lief bis zum
        Zeitablauf weiter und schrieb alle 10 s 10 kW an eine Box, die nichts
        mehr tat; im Panel stand eine Stunde lang „Test läuft“.

        Gezählt wird ein Fehler, sobald die Box seit dem Start einmal ohne
        gemeldet hat (dann kam er während des Tests), sonst erst nach der
        Anlaufzeit: Ein Lesewert direkt nach dem Start kann noch der Zustand
        von vorher sein, und ob ein Sollwert eine Box aus „Fehler“ holt, ist
        nicht bekannt — das soll der Test zeigen dürfen.
        """
        if not self._gelesen or self._manuell_seit is None:
            return None
        z = self._zustand
        fehler = z.session_state == SESSION_STATE_FEHLER
        nicht_steuerbar = z.control_mode == CONTROL_MODE_NICHT_STEUERBAR
        if not (fehler or nicht_steuerbar):
            self._manuell_box_ok = True
            return None
        if not self._manuell_box_ok and (
            time.monotonic() - self._manuell_seit < AMBIBOX_RICHTUNG_ANLAUF_S
        ):
            return None
        if fehler:
            text = "Die Wallbox meldet „Fehler“"
            if z.fehler:
                text += " (" + ", ".join(z.fehler) + ")"
            text += " — Test beendet."
            if nicht_steuerbar:
                text += " Das Fahrzeug gilt dabei als nicht steuerbar."
            return "box_fehler", text
        return "nicht_steuerbar", (
            "Die Wallbox meldet das Fahrzeug als nicht steuerbar — Test beendet."
        )

    async def _abbrechen(self, kennung: str, text: str) -> None:
        """Test wegen eines Problems beenden: Panel, Protokoll, Log, Telemetrie."""
        z = self._zustand
        laufzeit_s = (
            None if self._manuell_seit is None
            else int(time.monotonic() - self._manuell_seit)
        )
        richtung, kw = self._manuell_richtung, self._manuell_kw
        _LOGGER.warning(
            "Ambibox: Handtest abgebrochen — %s | nach %s s | %s | Rohregister: %s",
            text, laufzeit_s, self._log_codes(), self.rohregister(),
        )
        self._manuell_fehler = text
        await self.async_manuell_stopp(text)
        if self._stoerung is not None:
            try:
                self._stoerung(
                    category="ambibox_test",
                    severity="warning",
                    message_hash=kennung,
                    context={
                        "grund": kennung,
                        "richtung": richtung,
                        "kw": round(kw, 1),
                        "laufzeit_s": laufzeit_s,
                        "session_state": z.session_state,
                        "control_mode": z.control_mode,
                        "battery_state": z.battery_state,
                        "protokoll": z.charge_protocol,
                        "fehler": list(z.fehler),
                        "ess_state": z.ess_state,
                    },
                )
            except Exception:  # noqa: BLE001 — Telemetrie darf nichts kippen
                _LOGGER.debug("Ambibox: Telemetrie-Meldung fehlgeschlagen", exc_info=True)

    def _gegenrichtung(self) -> bool:
        """Meldet die Box nach der Anlaufzeit die entgegengesetzte Richtung?

        Nur die Gegenrichtung zählt, nicht Ruhe/Bereit: Dass eine Vorgabe
        nicht ausgeführt wird, ist eine Beobachtung, die der Test liefern
        soll. Gegenrichtung dagegen bewegt Energie, die niemand wollte.
        """
        if not self._gelesen or self._manuell_seit is None:
            return False
        if time.monotonic() - self._manuell_seit < AMBIBOX_RICHTUNG_ANLAUF_S:
            return False
        richtung = self._zustand.richtung
        if self._manuell_richtung == "laden":
            return richtung == "entladen"
        if self._manuell_richtung == "entladen":
            return richtung == "laden"
        return False

    # -- Beobachter -------------------------------------------------------

    def add_listener(self, melden: Callable[[], None]) -> Callable[[], None]:
        self._listener.append(melden)

        def entfernen() -> None:
            if melden in self._listener:
                self._listener.remove(melden)

        return entfernen

    def _melden(self) -> None:
        for melden in list(self._listener):
            try:
                melden()
            except Exception:  # noqa: BLE001 — ein Zuhörer darf den Takt nicht kippen
                _LOGGER.exception("Ambibox: Listener hat einen Fehler geworfen")

    # -- Aufräumen --------------------------------------------------------

    async def _beim_beenden_absichern(self, null_ok: bool) -> None:
        """Nach dem letzten 0 W beim Entladen: Nachlauf gibt es keinen mehr.

        Hart gestoppt (Stop Charge an der Ladestation) wird nur, wenn die 0 W
        nicht bestätigt sind oder ein laufender Nachlauf schon gemessen hat,
        dass die Box nach der Frist weiterlief. Bis 2.1.103 ging der harte
        Stopp bei jedem Entladen mit laufender Automatik raus — also bei
        jedem Speichern der Einstellungen; ob die Sitzung danach von selbst
        wieder anläuft, ist am Gerät nicht belegt. Mit bestätigten 0 W endet
        die externe Führung spätestens mit dem Watchdog der Box.
        """
        weiterlauf = self._nachlauf_bis is not None and self._nachlauf_treffer >= 1
        self._nachlauf_seit = self._nachlauf_bis = None
        if self._treiber is None or (null_ok and not weiterlauf):
            return
        if not await self._hart_stoppen():
            _LOGGER.debug("Ambibox: harter Stopp beim Beenden nicht angekommen")

    async def async_shutdown(self) -> None:
        # Ein laufender Test darf die Integration nicht überleben: Sonst
        # lädt oder entlädt das Auto weiter, und niemand schreibt den
        # Sollwert mehr zurück.
        self._stillgelegt = True
        if self.manuell_aktiv:
            try:
                await self.async_manuell_stopp("Integration wird beendet")
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Ambibox: manueller Test ließ sich nicht beenden")
        if self.auto_aktiv:
            try:
                await self.async_auto_aus("Integration wird beendet")
            except Exception:  # noqa: BLE001
                _LOGGER.exception("Ambibox: Automatik ließ sich nicht beenden")
        # Läuft noch ein Nachlauf von vorher, kann ihn nach dem Entladen
        # niemand mehr zu Ende führen: noch einmal 0 W, hart gestoppt nur
        # nach den Regeln von ``_beim_beenden_absichern``.
        if self._nachlauf_bis is not None and self._treiber is not None:
            try:
                ok = bool(await self._treiber.async_write_ess_target_power(0))
            except Exception:  # noqa: BLE001
                ok = False
            await self._beim_beenden_absichern(ok)
        if self._treiber is not None:
            try:
                await self._treiber.async_close()
            except Exception:  # noqa: BLE001
                _LOGGER.debug("Ambibox: Fehler beim Schließen der Verbindung", exc_info=True)

    # -- Zustand für Panel und Sensoren -----------------------------------

    def rohregister(self) -> dict[str, Any] | None:
        """Beta-Diagnose: jeder 32-Bit-Wert des letzten Lesevorgangs.

        Je Adresse (Basis + Offset) dreimal gedeutet — u32, i32, f32 —, weil
        offen ist, welche Deutung stimmt: In Ansfelden (05.11.2026) stand
        *Power AC* beim Laden mit 5 kW auf 0, der Batteriezustand auf
        Ruhezustand. Nullwerte bleiben weg, damit das Attribut kurz bleibt.
        """
        if self._roh_eingang is None:
            return None

        def tabelle(regs: list[int] | None, basis: int) -> dict[str, list] | None:
            if regs is None:
                return None
            werte: dict[str, list] = {}
            for offset in range(0, len(regs) - 1, 2):
                if not (regs[offset] or regs[offset + 1]):
                    continue
                f32 = mb.read_f32(regs, offset)
                werte[str(basis + offset)] = [
                    mb.read_u32(regs, offset),
                    mb.read_i32(regs, offset),
                    None if f32 is None else float(f"{f32:.6g}"),
                ]
            return werte

        return {
            "eingang": tabelle(self._roh_eingang, mb.input_base(self.connector)),
            "holding": tabelle(self._roh_holding, mb.holding_base(self.connector)),
            "ess_eingang": tabelle(self._roh_ess, mb.ess_input_base(self.connector)),
            "ess_holding": tabelle(self._roh_ess_holding, mb.ess_holding_base(self.connector)),
        }

    def status(self) -> dict[str, Any]:
        """Vollständiger Zustand als einfaches dict (Panel, WebSocket)."""
        z = self._zustand
        return {
            "enabled": self.enabled,
            "verfuegbar": self.verfuegbar,
            # Ohne Host und Port: ``ambibox_abfahrt`` ist für jeden
            # angemeldeten Benutzer offen, und der Sensor trägt den Status
            # in die States (vgl. ``_ohne_endpunkte`` in websocket_api).
            "unit_id": ambibox_unit_id(self._config),
            "connector": self.connector,
            "last_error": (
                None if self.last_error is None
                else _ohne_adresse(self.last_error, self.host, ambibox_port(self._config))
            ),
            "verbunden": z.verbunden,
            "session_state": z.session_state,
            "session_text": z.session_text,
            "protokoll": z.protokoll_text,
            "bidirektional_faehig": z.bidirektional_faehig,
            "entladen_erlaubt": self.entladen_erlaubt,
            "replug_required": z.replug_required,
            "soc_pct": z.soc_pct,
            "kapazitaet_kwh": z.kapazitaet_kwh,
            "energie_kwh": z.energie_kwh,
            "soh_pct": z.soh_pct,
            "min_soc_pct": z.min_soc_pct,
            "max_soc_pct": z.max_soc_pct,
            "temperatur_c": z.temperatur_c,
            "zyklen": z.zyklen,
            "zeit_bis_voll_s": z.zeit_bis_voll_s,
            "leistung_kw": z.leistung_kw,
            "richtung": z.richtung,
            "battery_text": z.battery_text,
            "min_charge_kw": z.min_charge_kw,
            "max_charge_kw": z.max_charge_kw,
            "min_discharge_kw": z.min_discharge_kw,
            "max_discharge_kw": z.max_discharge_kw,
            "control_mode": z.control_mode,
            "control_mode_text": z.control_mode_text,
            "steuerbar": z.steuerbar,
            "abfahrt_in_s": z.abfahrt_in_s,
            "abfahrt_soc_pct": z.abfahrt_soc_pct,
            "abfahrt_energie_kwh": z.abfahrt_energie_kwh,
            "session_geladen_kwh": z.session_geladen_kwh,
            "session_entladen_kwh": z.session_entladen_kwh,
            "fehler": list(z.fehler),
            "ess_state": z.ess_state,
            "ess_state_text": z.ess_state_text,
            "ess_leistung_kw": _w_to_kw(z.ess_leistung_w),
            # Manueller Test
            "auto_aktiv": self.auto_aktiv,
            "auto_modus": self._auto_modus,
            "auto_grund": self._auto_grund,
            "auto_soll_kw": self._auto_soll_kw,
            "abfahrt": None if self.abfahrt() is None else self.abfahrt().isoformat(),
            "abfahrt_quelle": (
                "panel" if self._abfahrt_manuell is not None
                else ("box" if self.abfahrt() is not None else None)
            ),
            "manuell_aktiv": self.manuell_aktiv,
            "manuell_richtung": self._manuell_richtung,
            "manuell_kw": self._manuell_kw or None,
            "manuell_restsekunden": self.manuell_restsekunden,
            "manuell_bis_soc_pct": self._manuell_bis_soc,
            "manuell_soc_fehlt": self._manuell_soc_weg_seit is not None,
            "manuell_sollwert_w": self._letzter_sollwert_w,
            # Bleibt nach dem Testende stehen (bis zum nächsten Start), damit
            # das Panel den Abbruchgrund zeigen kann.
            "manuell_fehler": self._manuell_fehler,
            "manuell_ende_grund": self._manuell_ende_grund,
            "vorzeichen": ambibox_charge_sign(self._config),
            "schreibvorgaenge": None if self._treiber is None else getattr(self._treiber, "writes", 0),
        }


def _rueckspeisen_moeglich(protokoll: int | None, max_discharge_kw: float | None) -> bool:
    """Handelt das Fahrzeug ein Rückspeisen aus (``bidirektional_faehig``)?

    Seit 18.12.2026 sperrt das nichts mehr: Ob entladen wird, entscheidet der
    Schalter „Entladen erlauben“ (``ambibox_entladen``), denn die Ambibox kann
    mit „Force Discharge“ auch ohne Freigabe des Fahrzeugs entladen. Das
    Ergebnis bestimmt nur noch die Warnung im Panel und den Protokollvermerk.

    ISO 15118-20 genügt, ebenso VWs Erweiterung VAS auf ISO 15118-2. Sonst
    entscheidet, was das Fahrzeug selbst als
    höchste Entladeleistung meldet: Ansfelden, 05.11.2026 — ein Auto, das
    zurückspeisen kann, handelte ISO 15118-2 aus und meldete 10 kW
    Entladeleistung; die Sperre auf das Protokoll allein ließ den Test nicht
    zu. DIN 70121 kennt kein Rückspeisen, dort zählt die Meldung nicht.
    """
    if protokoll in (CHARGE_PROTOCOL_BIDIREKTIONAL, CHARGE_PROTOCOL_VAS):
        return True
    if protokoll == CHARGE_PROTOCOL_DIN_70121:
        return False
    return max_discharge_kw is not None and max_discharge_kw > 0


def _ohne_adresse(text: str, host: str | None, port: int | None) -> str:
    """Host und Port aus einem Fehlertext nehmen (Panel, Status, Sensor)."""
    text = str(text)
    if host:
        if port:
            text = text.replace(f"{host}:{port}", "Wallbox")
        text = text.replace(host, "Wallbox")
    return text


def _de(wert: float, stellen: int) -> str:
    """Zahl mit deutschem Dezimalkomma fürs Protokoll."""
    return f"{wert:.{stellen}f}".replace(".", ",")


def _runden(wert: float | None, stellen: int) -> float | None:
    return None if wert is None else round(wert, stellen)


def _w_to_kw(wert: int | float | None) -> float | None:
    return None if wert is None else round(float(wert) / 1000.0, 3)


def create_ambibox(hass: Any, config: dict) -> AmbiboxController | None:
    """Controller samt Treiber bauen — None, wenn keine Ambibox konfiguriert ist.

    Ohne Host oder ohne pymodbus gibt es den Controller ohne Treiber: Die
    Sensoren existieren dann und stehen auf „nicht verfügbar", statt dass die
    Integration mit einem Fehler stehen bleibt.
    """
    if not ambibox_enabled(config):
        return None
    host = ambibox_host(config)
    if not host:
        _LOGGER.warning("Ambibox aktiviert, aber keine Adresse konfiguriert — es wird nicht gelesen")
        return AmbiboxController(hass, config, None)
    if mb.AsyncModbusTcpClient is None:  # pragma: no cover — pymodbus fehlt
        _LOGGER.warning("pymodbus nicht verfügbar — Ambibox wird nicht gelesen")
        return AmbiboxController(hass, config, None)
    treiber = mb.AmbiboxModbus(
        host,
        port=ambibox_port(config),
        unit_id=ambibox_unit_id(config),
        connector=ambibox_connector(config),
    )
    return AmbiboxController(hass, config, treiber)
