"""Energiebilanz in Geld — was die PV bringt, und was davon die Optimierung ist.

Zwei Fragen, die sich grundlegend unterscheiden:

* **Ersparnis durch die PV** ist eine MESSUNG. Jede selbst verbrauchte
  Kilowattstunde hätte sonst gekauft werden müssen, jede eingespeiste bringt
  Geld. Beides ist gemessen, nichts daran ist unterstellt.
* **Ersparnis durch die Optimierung** ist eine MODELLRECHNUNG. Sie ist die
  Differenz zu einem Betrieb, den es nicht gegeben hat — den muss man
  simulieren, messen kann man ihn nicht.

Beides beruht auf derselben aufgezeichneten Reihe: 96 Viertelstunden je Tag
mit Energie, Ladestand und den Preisen, die zu dieser Viertelstunde galten.

**Warum die Preise EINGEFROREN werden statt später rekonstruiert.** Zwei
harte Gründe, beide beim Bauen geprüft:

1. ``_basistarif_je_slot`` in ``schedule.py`` sucht den letzten Stützpunkt,
   der nicht in der Zukunft liegt. Die Preisreihe des Fahrplans beginnt aber
   bei JETZT — für einen Slot von heute Vormittag fiele sie auf den ersten
   Stützpunkt zurück, also auf den aktuellen Preis. Bei Quelle Spotpreis
   wäre die Rückschau damit schlicht falsch.
2. Die Bedarfssalden der Gemeinschaften stehen in einem wandernden
   48-Stunden-Fenster. Die Viertelstunden von heute früh sind heute Abend
   nicht mehr abrufbar.

Nebeneffekt, der erwünscht ist: Wer morgen seinen Bezugspreis korrigiert,
schreibt damit nicht die Geldwerte der vergangenen Tage um.

**Bewertet wird mit ``bewerte_geldfluesse``** — derselben Funktion, die auch
Plan und Referenz der Gewinnkarte bewertet. Sie fragt nicht, woher eine
Slot-Liste kommt; die gemessene Reihe geht genauso hinein wie ein Plan. Das
ist Absicht: Eine zweite Geldlogik daneben würde bei der nächsten
Tarifänderung auseinanderlaufen.

**Der Bilanztag läuft von 04:00 bis 04:00**, nicht von Mitternacht bis
Mitternacht. Um 04:00 endet die Nacht-Entladung (harte Abschaltung des
Fahrplans) — ein Abend samt seiner Nacht gehört damit in EINEN Tag. Mit der
Mitternachtsgrenze war der Zyklus zerschnitten: Energie, die der Fahrplan um
23:59 für die Gemeinschaft zurückhielt, stand nur als Endbestand zum
Basistarif da; der Gemeinschaftserlös fiel auf den nächsten Tag, wo die
Referenz mit demselben hohen Ladestand startete und ihn einfach behielt. Tag
eins zeigte die Kosten, Tag zwei kaum den Gewinn. Der Slot-Index zählt
deshalb Viertelstunden seit 04:00, das Datum eines Tages ist das seines
Beginns. Aufzeichnungen aus der Zeit vor dieser Grenze werden beim Laden
umsortiert (``_migriere_auf_bilanztag``).

**Tage ohne Eingriff zeigen null.** Der Optimierungs-Vorteil ist der Wert
dessen, was die Batterie ANDERS gemacht hat als ein Standardgerät. Hat sie
sich wie die Referenz verhalten — kein Entladen ins Netz, kein gebremstes
Laden — dann ist dieser Wert null, und was die Geldrechnung trotzdem an
Differenz zeigt, ist Modellrauschen zwischen Messung und Simulation
(Wirkungsgrad, Standby, Sensorrundung). Gemessen wird das an der Abweichung
der Batterieleistung je Viertelstunde; die rohe Differenz bleibt als
``vorteil_roh`` sichtbar.

**Zur Zeitumstellung.** Der Slot-Index kommt aus der Wanduhrzeit. Im Herbst
wird die doppelte Stunde deshalb in dieselben vier Slots addiert, im Frühjahr
bleiben vier Slots leer. Für die Geldsummen ist das folgenlos — sie sind
Summen, und es geht keine Kilowattstunde verloren oder kommt hinzu. Nur die
Zuordnung einzelner Viertelstunden ist an diesen zwei Tagen im Jahr
ungenau. Der Fahrplan darf das NICHT so machen (dort brach ``resample()`` an
doppelten Zeitstempeln), hier ist es unkritisch.

**Die Messwerte kommen aus den Sensoren der Integration**, nicht aus den
Rohsensoren des Wechselrichters. Der Hausverbrauch-Sensor trägt bereits die
Vorzeichen-Normalisierung und die Summe über mehrere Batterien. Ein zweiter Nachbau
hier wäre die klassische zweite Wahrheit.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

from .const import (
    CONF_BILANZ_VIERTELSTUNDEN,
    DEFAULT_BILANZ_VIERTELSTUNDEN,
    DOMAIN,
    MODE_EIN,
    PUFFER_WH_PRO_LITER_KELVIN_EFFEKTIV,
)

try:  # pragma: no cover - im Test nicht vorhanden
    from homeassistant.helpers.storage import Store
except ImportError:  # pragma: no cover
    Store = None  # type: ignore[assignment]

try:  # pragma: no cover - im Test nicht vorhanden
    from homeassistant.util import dt as dt_util
except ImportError:  # pragma: no cover
    dt_util = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)

# Ein Slot ist eine Viertelstunde — dasselbe Raster wie der Fahrplan.
SLOT_SEKUNDEN = 900
SLOTS_PRO_TAG = 96

# Tage mit voller Aufschlüsselung. Darüber hinaus bleiben die Monatssummen,
# die für „dieses Jahr" genügen — 12 Einträge je Jahr statt 365.
TAGE_ROH = 400

# Größer Sprung zwischen zwei Takten (Neustart, Schlaf) — dann wird nicht
# hochgerechnet. Lieber eine Lücke als eine erfundene Kilowattstunde.
MAX_TAKT_SEKUNDEN = 300
# So lange (Monotonzeit) darf die Uhr vor dem laufenden Bilanztag stehen, bevor
# sie gilt — siehe ``EnergieBilanz.async_update``.
RUECKSPRUNG_MAX_S = 6 * 3600.0
# Höchstens so oft wird der laufende Tag gesichert (siehe ``async_flush``).
SICHERUNG_S = 300.0

# Felder, die sich NICHT ueber Tage aufsummieren lassen: ein_anteil ist ein
# Anteil zwischen 0 und 1, seine Monatssumme waere 30 statt eines Anteils;
# kein_eingriff ist ein Ja/Nein je Tag (bool zaehlt sonst als int mit).
NICHT_SUMMIERBAR = {
    "ein_anteil", "kein_eingriff", "batterie_abweichung_kwh", "quotenmodus",
    # Eine Spitze ist ein Maximum, keine Menge — die Monatssumme wäre Unsinn.
    "bezug_spitze_kw",
}

# Beginn des Bilanztags (Stunde, Ortszeit) — siehe Modul-Docstring.
BILANZTAG_START_STUNDE = 4

# Unterhalb dieser Abweichung der Batterieleistung zwischen Messung und
# Referenz gilt ein Tag als „kein Eingriff": das Groessere aus einem festen
# Sockel (Standby, Sensorrundung, Wirkungsgradmodell summieren sich ueber
# 96 Viertelstunden auf einige Zehntel kWh) und einem Anteil am Durchsatz.
KEIN_EINGRIFF_MIN_KWH = 1.0
KEIN_EINGRIFF_ANTEIL = 0.10

# Eine Viertelstunde „ohne PV": mittlere PV-Leistung darunter. Was dann ins
# Netz geht, kam aus der Batterie — die Einspeise-Karte weist es als eigenen
# Anteil aus. Die Schwelle schluckt das Rauschen des Wechselrichters in der
# Nacht; in der Daemmerung (etwas PV, dazu Entladung) zaehlt dadurch nichts
# als Batterie, die Zahl ist also eher zu klein als zu gross.
BATTERIE_EXPORT_PV_SCHWELLE_KW = 0.05

# Unique-ID-Endungen der Sensoren, aus denen die Bilanz liest. Sie sind
# bereits normalisiert (Vorzeichen, Multi-Batterie).
_QUELLEN = {
    "pv": "pv_leistung",
    "netz": "netzleistung",
    "batterie": "batterieleistung",
    "haus": "hausverbrauch",
}
# Optionale Quellen: gibt es die Entität nicht (kein Heizstab konfiguriert),
# zählt der Wert als 0 — die Bilanz läuft trotzdem.
_QUELLEN_OPTIONAL = {
    "heizstab": "heizstab_leistung",
}


def _heizstab_bewertet(inputs: Any) -> bool:
    """Heizstab mit Leistung, Wärmewert, Puffervolumen und Temperatur?"""
    try:
        return (
            float(getattr(inputs, "heizstab_max_kw", 0.0) or 0.0) > 0
            and float(getattr(inputs, "heizstab_waermewert", 0.0) or 0.0) > 0
            and float(getattr(inputs, "heizstab_puffer_liter", 0.0) or 0.0) > 0
            and getattr(inputs, "heizstab_temp_c", None) is not None
        )
    except (TypeError, ValueError):
        return False


def _puffer_platz_kwh(inputs: Any) -> float | None:
    """Wärme, die der Puffer bis zur Maximaltemperatur noch aufnimmt (kWh).

    Aus Volumen, gemessener und maximaler Temperatur — nicht aus
    ``heizstab_budget_kwh``: Das ist 0, solange eine zweite Wärmequelle den
    Heizstab sperrt, und eine halbe Stunde Holzvergaser am Morgen hätte die
    Schranke für den ganzen Tag auf null gedrückt. Ohne Maximaltemperatur
    bleibt nur das Budget.
    """
    try:
        maxtemp = float(getattr(inputs, "heizstab_maxtemp_c", 0.0) or 0.0)
        temp = getattr(inputs, "heizstab_temp_c", None)
        liter = float(getattr(inputs, "heizstab_puffer_liter", 0.0) or 0.0)
        if maxtemp > 0 and temp is not None:
            hub_k = max(0.0, maxtemp - float(temp))
            return liter * hub_k * PUFFER_WH_PRO_LITER_KELVIN_EFFEKTIV / 1000.0
        return max(0.0, float(getattr(inputs, "heizstab_budget_kwh", 0.0) or 0.0))
    except (TypeError, ValueError):
        return None


def _jetzt_lokal(now_utc: datetime) -> datetime:
    if dt_util is not None:
        return dt_util.as_local(now_utc)
    return now_utc.astimezone()


def bilanz_datum(now_local: datetime) -> str:
    """Datum des Bilanztags, zu dem dieser Zeitpunkt gehoert (Tag des Beginns)."""
    return (now_local - timedelta(hours=BILANZTAG_START_STUNDE)).strftime("%Y-%m-%d")


def slot_index(now_local: datetime) -> int:
    """Viertelstunde seit Beginn des Bilanztags, 0..95."""
    verschoben = now_local - timedelta(hours=BILANZTAG_START_STUNDE)
    return (verschoben.hour * 3600 + verschoben.minute * 60) // SLOT_SEKUNDEN


def bilanztag_start(datum: str) -> datetime:
    """Erster Zeitpunkt eines Bilanztags als naive Ortszeit."""
    return datetime.fromisoformat(datum) + timedelta(hours=BILANZTAG_START_STUNDE)


def _leerer_slot() -> dict[str, Any]:
    return {
        "pv": 0.0,          # kWh erzeugt
        "haus": 0.0,        # kWh verbraucht (Hauslast)
        "bezug": 0.0,       # kWh aus dem Netz
        "export": 0.0,      # kWh ins Netz
        "laden": 0.0,       # kWh in die Batterie
        "entladen": 0.0,    # kWh aus der Batterie
        "heizstab": 0.0,    # kWh in den Heizstab (nicht in "haus" enthalten)
        "soc_a": None,      # Ladestand am Slot-Anfang (%)
        "soc_e": None,      # Ladestand am Slot-Ende (%)
        "basis": None,      # eingefrorener Basistarif (EUR/kWh)
        "kwp": None,        # eingefrorener Bezugspreis (EUR/kWh)
        "eeg": {},          # eingefrorene Salden je Gemeinschaft (kWh)
        "ein_s": 0.0,       # Sekunden im Modus Ein
        "s": 0.0,           # gezählte Sekunden gesamt
    }


def _leerer_tag(datum: str) -> dict[str, Any]:
    # ``start`` kennzeichnet das Schema: Tage ohne den Schluessel stammen aus
    # der Zeit vor dem 04:00-Bilanztag und werden beim Laden umsortiert.
    return {"datum": datum, "slots": {}, "start": BILANZTAG_START_STUNDE}


def ohne_pv(slot: dict[str, Any]) -> bool:
    """Lief in diesem Slot keine PV (siehe ``BATTERIE_EXPORT_PV_SCHWELLE_KW``)?

    Gemessen an der Dauer, die der Slot wirklich gezaehlt hat — ein Slot mit
    Luecke hat weniger Energie, aber nicht weniger Leistung.
    """
    sekunden = float(slot.get("s") or 0.0) or float(SLOT_SEKUNDEN)
    pv_kw = max(float(slot.get("pv") or 0.0), 0.0) / (sekunden / 3600.0)
    return pv_kw < BATTERIE_EXPORT_PV_SCHWELLE_KW


# Felder einer archivierten Viertelstunde, gespeichert als Spalten — eine
# Liste je Feld statt eines Objekts je Slot hält die Datei klein.
_VS_SPALTEN = {
    "i": "i", "e": "export", "b": "batterie", "g": "eeg", "d": "bedarf",
    "z": "bezug", "k": "kosten",
}


# Gespeicherte Nachkommastellen: kWh auf die Wattstunde, Kosten auf den
# Hundertstel-Cent. Mehr trägt keine Anzeige, und jede Stelle kostet über
# 400 Tage × 96 Viertelstunden rund 40 kB.
_VS_STELLEN = {"export": 3, "batterie": 3, "eeg": 3, "bezug": 3, "kosten": 4}


def _packe_viertelstunden(reihe: list[dict[str, Any]]) -> dict[str, list]:
    def wert(r: dict[str, Any], lang: str) -> Any:
        v = r.get(lang)
        stellen = _VS_STELLEN.get(lang)
        return round(v, stellen) if stellen is not None and isinstance(v, (int, float)) else v

    return {kurz: [wert(r, lang) for r in reihe] for kurz, lang in _VS_SPALTEN.items()}


def _entpacke_viertelstunden(gepackt: Any, datum: str) -> list[dict[str, Any]]:
    """Gespeicherte Spalten zurück in eine Liste je Viertelstunde.

    Eine fehlende oder zu kurze Spalte (ein Feld, das erst eine spätere
    Version schreibt) liefert None statt einer Ausnahme; ein unlesbarer
    Index fällt weg. Die Anzeige eines alten Tages soll nie die ganze
    Karte kippen.
    """
    if not isinstance(gepackt, dict) or not isinstance(gepackt.get("i"), list):
        return []
    try:
        start = bilanztag_start(datum)
    except (TypeError, ValueError):
        return []
    spalten = {
        lang: spalte if isinstance(spalte := gepackt.get(kurz), list) else []
        for kurz, lang in _VS_SPALTEN.items()
    }
    reihe = []
    for pos, index in enumerate(gepackt["i"]):
        try:
            versatz = int(index) * SLOT_SEKUNDEN
        except (TypeError, ValueError):
            continue
        r = {lang: spalte[pos] if pos < len(spalte) else None for lang, spalte in spalten.items()}
        r["i"] = int(index)
        r["t"] = (start + timedelta(seconds=versatz)).isoformat(timespec="seconds")
        reihe.append(r)
    return reihe


def _bezug_spitze(
    paare: list[tuple[int, dict[str, Any]]], datum: str | None
) -> tuple[float | None, str | None]:
    """Höchste Viertelstunde Netzbezug (kW) und ihr Beginn (Ortszeit, ISO).

    Dasselbe Raster wie der Netzbetreiber: Bezugsenergie der Viertelstunde
    geteilt durch 0,25 h, Einspeisung verrechnet sich nicht.

    Ausnahme: ein Slot, der länger als eine Viertelstunde gezählt hat. Das
    gibt es nur in der doppelten Stunde der Herbst-Zeitumstellung — der
    Slot-Index kommt aus der Wanduhr, beide 02:xx-Viertelstunden landen im
    selben Slot. Durch 0,25 h geteilt stünde dort die doppelte Leistung
    (Netzladen-Fenster liegen nachts); geteilt wird dann durch die gezählte
    Dauer, also der Mittelwert beider Viertelstunden.
    """
    spitze_kw: float | None = None
    spitze_index: int | None = None
    for index, slot in paare:
        try:
            sekunden = max(float(slot.get("s") or 0.0), float(SLOT_SEKUNDEN))
        except (TypeError, ValueError):
            sekunden = float(SLOT_SEKUNDEN)
        kw = max(float(slot.get("bezug") or 0.0), 0.0) / (sekunden / 3600.0)
        if spitze_kw is None or kw > spitze_kw:
            spitze_kw, spitze_index = kw, index
    spitze_zeit = None
    if spitze_index is not None and datum:
        try:
            spitze_zeit = (
                bilanztag_start(str(datum)) + timedelta(seconds=spitze_index * SLOT_SEKUNDEN)
            ).isoformat(timespec="minutes")
        except (TypeError, ValueError):
            spitze_zeit = None
    return spitze_kw, spitze_zeit


def _bezug_kosten(slots: list[dict[str, Any]]) -> tuple[float, float | None, float]:
    """(Netzbezug kWh, Kosten €, davon bepreiste kWh) einer Slot-Reihe.

    Die Kosten sind Netzbezug mal eingefrorenem Bezugspreis des Slots
    (``kwp``). Ein Slot ohne Preis (noch kein Fahrplan, etwa nach einem
    Neustart) hat keine Kosten — er zählt auch nicht als 0 €. Deshalb geht
    die bepreiste Menge mit: Der Preis je kWh teilt durch sie, nicht durch
    den ganzen Bezug. Hatte der Tag Bezug, aber keinen einzigen Preis,
    sind die Kosten None statt 0.
    """
    bezug = bepreist = kosten = 0.0
    for slot in slots:
        menge = max(float(slot.get("bezug") or 0.0), 0.0)
        bezug += menge
        if slot.get("kwp") is not None:
            bepreist += menge
            kosten += menge * float(slot["kwp"])
    if bepreist <= 0 and bezug > 0:
        return bezug, None, 0.0
    return bezug, kosten, bepreist


class EnergieBilanz:
    """Zeichnet die Energiereihe auf und bewertet sie in Geld."""

    def __init__(self, hass: Any, entry_id: str, config: dict) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._config = config

        store_key = f"{DOMAIN}_{entry_id}_bilanz"
        self._store: Any = Store(hass, 1, store_key) if Store is not None else None
        # Die Viertelstunden der abgeschlossenen Tage, damit die Karten auch
        # einen vergangenen Tag je Viertelstunde zeigen können. Eigene Datei:
        # Sie wächst in 400 Tagen auf knapp 2 MB (rund 4 kB je Tag, siehe
        # test_archiv_nach_400_tagen_bleibt_unter_zwei_megabyte) und ändert
        # sich nur beim Tageswechsel — im Haupt-Store würde sie bei jedem
        # Takt mitgeschrieben.
        self._vs_store: Any = (
            Store(hass, 1, f"{store_key}_viertelstunden") if Store is not None else None
        )
        self._viertelstunden: dict[str, dict[str, list]] = {}
        self._vs_dirty = False
        # Tagesarchiv und Monatssummen, ebenfalls eigene Datei: bis zu 400
        # Tagesergebnisse sind rund 300 kB, im Haupt-Store wurden sie mit
        # jedem 30-s-Takt neu geschrieben (fast 1 GB am Tag auf die SD-Karte).
        # Sie ändern sich nur beim Tagesabschluss. Der Haupt-Store trägt nur
        # noch den laufenden und die wartenden Tage und wird höchstens alle
        # ``SICHERUNG_S`` geschrieben (sofort beim Entladen und beim HA-Stopp).
        self._archiv_store: Any = (
            Store(hass, 1, f"{store_key}_archiv") if Store is not None else None
        )
        self._archiv_dirty = False
        self._letzte_sicherung: float | None = None

        self._heute: dict[str, Any] = _leerer_tag("")
        # Abgelaufene Tage, die noch auf ihre Bewertung warten (siehe
        # _schliesse_offene). Sie werden mitgespeichert — sonst ginge ein
        # wartender Tag beim naechsten Neustart verloren, und genau der
        # Neustart ist der Grund, warum er wartet.
        self._offen: list[dict[str, Any]] = []
        self._tage: dict[str, dict] = {}
        self._monate: dict[str, dict] = {}
        self._letzter_takt_utc: datetime | None = None
        self._dirty = False
        self._erster_takt = True
        # Monotonzeit des ersten Takts, in dem die Uhr vor dem laufenden
        # Bilanztag lag (siehe ``async_update``).
        self._rueckwaerts_seit: float | None = None
        # Aufgelöste Entity-IDs der Quellsensoren, einmal ermittelt.
        self._quellen: dict[str, str] | None = None

    # ------------------------------------------------------------------
    # Speicher
    # ------------------------------------------------------------------
    async def async_load(self) -> None:
        """Gespeicherte Bilanz laden."""
        if self._store is None:
            return
        try:
            stored = await self._store.async_load()
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Keine gespeicherte Bilanz gefunden")
            return
        if not stored or not isinstance(stored, dict):
            return

        self._heute = stored.get("heute") or _leerer_tag("")
        self._offen = stored.get("offen") or []
        archiv = None
        if self._archiv_store is not None:
            try:
                archiv = await self._archiv_store.async_load()
            except Exception:  # noqa: BLE001
                archiv = None
        if isinstance(archiv, dict) and isinstance(archiv.get("tage"), dict):
            self._tage = archiv.get("tage") or {}
            self._monate = archiv.get("monate") or {}
        else:
            # Stand vor der eigenen Archivdatei: aus dem Haupt-Store übernehmen
            # und beim nächsten Flush umziehen (erst das Archiv, dann der
            # Haupt-Store ohne es).
            self._tage = stored.get("tage") or {}
            self._monate = stored.get("monate") or {}
            if self._tage or self._monate:
                self._archiv_dirty = True
                self._dirty = True
        if self._vs_store is not None:
            try:
                vs = await self._vs_store.async_load()
            except Exception:  # noqa: BLE001
                vs = None
            if isinstance(vs, dict) and isinstance(vs.get("tage"), dict):
                self._viertelstunden = vs["tage"]
        self._migriere_auf_bilanztag()
        self._verdichte_alte_tage()

    def _migriere_auf_bilanztag(self) -> None:
        """Aufzeichnungen aus der Zeit vor dem 04:00-Bilanztag umsortieren.

        Alte Tage begannen um Mitternacht. Ihre Slots 0–15 (00:00–04:00)
        gehoeren im neuen Schema zum Vortag und ruecken dort ans Ende
        (80–95); der Rest rueckt um 16 Slots nach vorn. Was zu einem Tag
        gehoert, der bereits als Kalendertag bewertet im Archiv liegt, wird
        verworfen — es steckt dort schon im Geld, ein zweites Mal zaehlen
        waere doppelt. Der juengste umsortierte Tag wird der laufende, alle
        anderen warten auf ihre Bewertung wie ein normaler Tageswechsel.
        """
        alte = [
            tag
            for tag in [*self._offen, self._heute]
            if tag.get("datum") and tag.get("start") != BILANZTAG_START_STUNDE
        ]
        if not alte:
            return

        grenze = BILANZTAG_START_STUNDE * 4
        neu: dict[str, dict[str, Any]] = {}
        for tag in alte:
            datum = str(tag["datum"])
            try:
                vortag = (date.fromisoformat(datum) - timedelta(days=1)).isoformat()
            except ValueError:
                continue
            for schluessel, slot in (tag.get("slots") or {}).items():
                try:
                    i = int(schluessel)
                except (TypeError, ValueError):
                    continue
                if i < grenze:
                    ziel, neu_i = vortag, i + SLOTS_PRO_TAG - grenze
                else:
                    ziel, neu_i = datum, i - grenze
                if ziel in self._tage:
                    continue
                neu.setdefault(ziel, _leerer_tag(ziel))["slots"][str(neu_i)] = slot

        self._offen = [
            tag for tag in self._offen if tag.get("start") == BILANZTAG_START_STUNDE
        ]
        if neu:
            juengster = max(neu)
            self._heute = neu.pop(juengster)
            self._offen.extend(neu[k] for k in sorted(neu))
        else:
            self._heute = _leerer_tag("")
        self._dirty = True
        _LOGGER.info(
            "Bilanz auf den 04:00-Bilanztag umgestellt: %d Tag(e) umsortiert",
            len(alte),
        )

    def _verdichte_alte_tage(self) -> None:
        """Tage über der Aufbewahrungsfrist verwerfen — Monate bleiben."""
        grenze = (date.today() - timedelta(days=TAGE_ROH)).isoformat()
        alt = [tag for tag in self._tage if tag < grenze]
        for tag in alt:
            del self._tage[tag]
            self._archiv_dirty = True
        for tag in [t for t in self._viertelstunden if t < grenze]:
            del self._viertelstunden[tag]
            self._vs_dirty = True

    @property
    def viertelstunden_speichern(self) -> bool:
        """Schalter in den Einstellungen: Viertelstunden vergangener Tage ablegen?"""
        return bool(self._config.get(CONF_BILANZ_VIERTELSTUNDEN, DEFAULT_BILANZ_VIERTELSTUNDEN))

    def update_config(self, config: dict) -> None:
        """Neue Einstellungen ohne Neustart übernehmen (Hot-Reload)."""
        self._config = config

    async def async_flush(self, erzwingen: bool = False) -> None:
        """Schreiben, wenn sich etwas geändert hat.

        Archiv und Viertelstunden sofort (sie ändern sich nur beim
        Tagesabschluss), den laufenden Tag höchstens alle ``SICHERUNG_S`` —
        außer mit ``erzwingen`` (Entladen, HA-Stopp) oder direkt nach einem
        Tagesabschluss. Ein Absturz kostet so höchstens diese Spanne.
        """
        if self._vs_dirty and self._vs_store is not None:
            self._vs_dirty = False
            try:
                await self._vs_store.async_save({"version": 1, "tage": self._viertelstunden})
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Bilanz-Viertelstunden nicht speicherbar: %s", err)
        archiv_gesichert = False
        if self._archiv_dirty and self._archiv_store is not None:
            try:
                await self._archiv_store.async_save({
                    "version": 1, "tage": self._tage, "monate": self._monate,
                })
                self._archiv_dirty = False
                archiv_gesichert = True
            except Exception as err:  # noqa: BLE001
                _LOGGER.warning("Bilanz-Archiv nicht speicherbar: %s", err)
                # Den Haupt-Store nicht ohne das Archiv schreiben — sonst
                # verschwände beim Umzug das Archiv aus beiden Dateien.
                return
        if not self._dirty or self._store is None:
            return
        jetzt = time.monotonic()
        if not (
            erzwingen
            or archiv_gesichert
            or self._letzte_sicherung is None
            or jetzt - self._letzte_sicherung >= SICHERUNG_S
        ):
            return
        self._dirty = False
        self._letzte_sicherung = jetzt
        try:
            await self._store.async_save({
                "version": 1,
                "heute": self._heute,
                "offen": self._offen,
            })
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Bilanz nicht speicherbar: %s", err)

    # ------------------------------------------------------------------
    # Takt
    # ------------------------------------------------------------------
    async def async_update(
        self, mode: str, now_utc: datetime, inputs: Any = None
    ) -> None:
        """Im Guard-Takt aufgerufen: Energie aufsummieren, Preise einfrieren.

        Gezählt wird IMMER, auch im Modus Aus — anders als die
        Einspeise-Statistik, die nur zählt, was die Steuerung selbst tut. Der
        Ertrag der PV entsteht schließlich unabhängig davon, ob der Fahrplan
        gerade eingreift. Der Modus wird je Slot als Sekundenanteil
        mitgeschrieben; er ist die Grundlage für die Selbstprüfung: Im Modus
        Aus fährt die Anlage Standardbetrieb, dort MUSS der ausgewiesene
        Optimierungs-Vorteil gegen null gehen.
        """
        now_local = _jetzt_lokal(now_utc)
        heute = bilanz_datum(now_local)

        # Uhr rückwärts über die 04:00-Grenze (Start ohne RTC vor dem
        # NTP-Abgleich, geänderte Zeitzone): kein Tagesabschluss. Sonst wurde
        # der laufende Tag archiviert, ein leerer Vortag begonnen, der nach
        # dem Abgleich den echten Vortag im Archiv überschrieb — und
        # ``_monate`` zählte beide. Bis die Uhr wieder stimmt, wird nichts
        # gebucht (eine Lücke ist ehrlicher als Energie im falschen Tag).
        # Hält der Rücksprung länger als ``RUECKSPRUNG_MAX_S`` an, war der
        # gespeicherte Tag der falsche (Uhr stand vorher in der Zukunft) —
        # dann gilt die Uhr.
        bisher = self._heute.get("datum") or ""
        if bisher and heute < bisher:
            jetzt_mono = time.monotonic()
            if self._rueckwaerts_seit is None:
                self._rueckwaerts_seit = jetzt_mono
                _LOGGER.warning(
                    "Bilanz: Uhr zeigt %s, der laufende Bilanztag ist %s — "
                    "kein Tagesabschluss, bis die Uhr wieder stimmt", heute, bisher,
                )
            if jetzt_mono - self._rueckwaerts_seit < RUECKSPRUNG_MAX_S:
                self._letzter_takt_utc = None
                return
        else:
            self._rueckwaerts_seit = None

        # Tageswechsel um 04:00 (auch nach einem Neustart darüber hinweg).
        # Der alte Tag wird NICHT sofort bewertet: Ohne Fahrplan-Inputs
        # fehlen Tarife und Kapazität, und er läge dauerhaft ohne
        # Einspeiseerlös im Archiv. Genau das passiert nach einem Neustart
        # über Mitternacht — der erste Bilanz-Takt kommt dann vor dem ersten
        # Fahrplan-Lauf. Er wandert deshalb in die Warteschlange und wird
        # bewertet, sobald die Inputs da sind (in aller Regel eine Minute
        # später).
        if self._heute.get("datum") and self._heute["datum"] != heute:
            self._offen.append(self._heute)
            self._heute = _leerer_tag(heute)
            self._dirty = True
        if self._heute.get("datum") != heute:
            self._heute = _leerer_tag(heute)
            self._dirty = True
        self._schliesse_offene(inputs, heute)

        # Erster Takt nach dem Start: nur die Uhr stellen.
        if self._erster_takt:
            self._erster_takt = False
            self._letzter_takt_utc = now_utc
            return

        sekunden = 0.0
        if self._letzter_takt_utc is not None:
            sekunden = (now_utc - self._letzter_takt_utc).total_seconds()
        self._letzter_takt_utc = now_utc
        if sekunden <= 0 or sekunden > MAX_TAKT_SEKUNDEN:
            return

        messwerte = self._lies_messwerte()
        if messwerte is None:
            return

        index = slot_index(now_local)
        self._summiere(str(index), messwerte, sekunden, mode, inputs, now_local)
        self._dirty = True

    def _lies_messwerte(self) -> dict[str, float] | None:
        """PV, Netz, Batterie, Hauslast in kW und der Ladestand in Prozent.

        Aus den Sensoren der Integration, siehe Modul-Docstring. Fehlt einer,
        wird dieser Takt übersprungen: eine Lücke ist ehrlicher als eine mit
        Nullen aufgefüllte Reihe.
        """
        from .power_readings import read_power_kw

        quellen = self._entity_ids()
        if quellen is None:
            return None

        werte: dict[str, float] = {}
        for name, entity_id in quellen.items():
            roh = read_power_kw(self._hass, entity_id)
            if roh is None:
                # Die PV meldet sich nachts ab — das ist kein Fehler,
                # sondern 0 kW. Der Heizstab ist optional: ohne Messwert
                # zieht er nichts (Watchdog). Alle anderen müssen liefern.
                if name == "pv" or name in _QUELLEN_OPTIONAL:
                    roh = 0.0
                else:
                    return None
            werte[name] = roh

        soc = self._lies_soc()
        if soc is not None:
            werte["soc"] = soc
        return werte

    def _entity_ids(self) -> dict[str, str] | None:
        """Entity-IDs der Quellsensoren über die Registry auflösen (einmalig).

        Über die unique_id statt über einen geratenen Namen: Die Entitäten
        können vom Benutzer umbenannt worden sein, die unique_id nicht.
        """
        if self._quellen is not None:
            return self._quellen or None

        try:
            from homeassistant.helpers import entity_registry as er

            registry = er.async_get(self._hass)
        except Exception:  # noqa: BLE001 - ohne Registry keine Bilanz
            return None

        gefunden: dict[str, str] = {}
        for name, endung in _QUELLEN.items():
            unique_id = f"{DOMAIN}_{self._entry_id}_{endung}"
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            if entity_id:
                gefunden[name] = entity_id

        if len(gefunden) < len(_QUELLEN):
            fehlend = sorted(set(_QUELLEN) - set(gefunden))
            _LOGGER.debug("Bilanz: Sensoren fehlen noch: %s", ", ".join(fehlend))
            # Nicht merken — die Plattformen sind beim ersten Takt
            # moeglicherweise noch nicht fertig.
            return None

        for name, endung in _QUELLEN_OPTIONAL.items():
            unique_id = f"{DOMAIN}_{self._entry_id}_{endung}"
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            if entity_id:
                gefunden[name] = entity_id

        self._quellen = gefunden
        return gefunden

    def _lies_soc(self) -> float | None:
        """Ladestand in Prozent. Bei mehreren Batterien zeigt der konfigurierte
        Sensor auf den kombinierten Wert — deshalb genügt dieser eine."""
        entity_id = self._config.get("battery_soc_sensor") or ""
        if not entity_id:
            return None
        zustand = self._hass.states.get(entity_id)
        if zustand is None:
            return None
        try:
            return float(zustand.state)
        except (TypeError, ValueError):
            return None

    def _summiere(
        self,
        index: str,
        werte: dict[str, float],
        sekunden: float,
        mode: str,
        inputs: Any,
        now_local: datetime,
    ) -> None:
        """Energie dieses Takts in den Slot der laufenden Viertelstunde buchen."""
        slots = self._heute.setdefault("slots", {})
        slot = slots.get(index)
        if slot is None:
            slot = _leerer_slot()
            slots[index] = slot
        # Preise EINMAL je Slot einfrieren, beim ersten Takt darin, der sie
        # hat. Nach einem Neustart fehlen die Fahrplan-Eingaben bis zum ersten
        # Planlauf; nur beim Anlegen versucht, blieb der Slot dann bis zu
        # seinem Ende ohne Preise (Eigenverbrauch 0 €, Bezug „ohne Preis“),
        # obwohl sie 30 s später vorlagen. ``kwp`` wird als Letztes gesetzt
        # und nur bei Erfolg — es ist die Marke „eingefroren“.
        if slot.get("kwp") is None:
            self._friere_preise_ein(slot, inputs, now_local)

        stunden = sekunden / 3600.0
        netz = werte.get("netz", 0.0)
        batterie = werte.get("batterie", 0.0)

        slot["pv"] += max(werte.get("pv", 0.0), 0.0) * stunden
        slot["haus"] += max(werte.get("haus", 0.0), 0.0) * stunden
        # Netz: positiv = Einspeisung, negativ = Bezug.
        slot["export"] += max(netz, 0.0) * stunden
        slot["bezug"] += max(-netz, 0.0) * stunden
        # Batterie: positiv = Laden, negativ = Entladen.
        slot["laden"] += max(batterie, 0.0) * stunden
        slot["entladen"] += max(-batterie, 0.0) * stunden
        # Heizstab: eigene Spalte, denn "haus" ist bereits um ihn bereinigt.
        heizstab_kwh = max(werte.get("heizstab", 0.0), 0.0) * stunden
        slot["heizstab"] = slot.get("heizstab", 0.0) + heizstab_kwh
        slot["s"] += sekunden
        if mode == MODE_EIN:
            slot["ein_s"] += sekunden

        soc = werte.get("soc")
        if soc is not None:
            if slot["soc_a"] is None:
                slot["soc_a"] = round(soc, 1)
            slot["soc_e"] = round(soc, 1)

        self._friere_heizstab_schranke_ein(inputs)

    def _friere_heizstab_schranke_ein(self, inputs: Any) -> None:
        """Was der Puffer an diesem Tag höchstens aufnehmen konnte, festhalten.

        Je Takt ``Wärme bisher + Platz jetzt``, im Tagesdatensatz das Minimum
        davon. Bis 28.09.2026 wurde die Schranke erst bei der Bewertung aus
        dem Budget DIESES Augenblicks gebildet — um 04:00, beim Abschluss, ist
        der Puffer über Nacht ausgekühlt, die Referenz durfte also mehr heizen,
        als tagsüber Platz war, und der laufende Tag stieg abends ohne Grund.
        Das Minimum ist die engste Aussage des Tages; wurde tagsüber Wasser
        gezapft, ist es zu eng — dagegen hilft die gemessene Wärme als
        Untergrenze in ``_heizstab_budget_tag``.
        """
        if inputs is None or not _heizstab_bewertet(inputs):
            return
        platz = _puffer_platz_kwh(inputs)
        if platz is None:
            return
        schranke = round(self._heute_summe("heizstab") + platz, 3)
        bisher = self._heute.get("heizstab_schranke_kwh")
        if bisher is None or schranke < float(bisher):
            self._heute["heizstab_schranke_kwh"] = schranke

    def _friere_preise_ein(
        self, slot: dict[str, Any], inputs: Any, now_local: datetime
    ) -> None:
        """Basistarif, Bezugspreis und EEG-Salden dieser Viertelstunde sichern.

        Der Basistarif kommt über ``_basistarif_je_slot`` — dieselbe Funktion,
        die der Fahrplan benutzt, aufgerufen für genau einen Slot: jetzt. Weil
        die Preisreihe des Fahrplans bei jetzt beginnt, trifft sie hier exakt.
        Später ginge das nicht mehr (siehe Modul-Docstring).
        """
        if inputs is None:
            return
        try:
            from .schedule import _basistarif_je_slot, bezugspreis_zu

            marke = {"t": now_local.isoformat()}
            slot["basis"] = _basistarif_je_slot([marke], inputs)[0]
            # Auch der Bezugspreis gilt nur für diesen Augenblick: Mit einem
            # Nachttarif ist er um 23 Uhr ein anderer als um 12.
            slot["kwp"] = float(bezugspreis_zu(inputs, now_local))
        except Exception:  # noqa: BLE001 - ohne Preise bleibt der Slot roh
            _LOGGER.debug("Bilanz: Preise nicht einfrierbar", exc_info=True)
            return

        # Saldo je Gemeinschaft fuer die laufende Viertelstunde.
        bedarf = getattr(inputs, "eeg_bedarf", None) or {}
        viertel = int(now_local.timestamp() // SLOT_SEKUNDEN)
        salden: dict[str, float] = {}
        for name, reihe in bedarf.items():
            wert = (reihe or {}).get(viertel)
            if wert is not None:
                salden[name] = round(float(wert), 3)
        slot["eeg"] = salden
        # OpenADR: die Werte sind Abnahmequoten (0..1), kein Saldo in kWh.
        # Markiert, damit ein Quellwechsel am selben Tag sie nicht als die
        # jeweils andere Größe liest (_inputs_fuer).
        if any(t.get("ols") for t in (getattr(inputs, "eeg_tarife", None) or [])):
            slot["eeg_art"] = "ols"
        else:
            slot.pop("eeg_art", None)

    # ------------------------------------------------------------------
    # Tagesabschluss
    # ------------------------------------------------------------------
    def _schliesse_offene(self, inputs: Any, heute: str) -> None:
        """Wartende Tage bewerten, sobald Fahrplan-Inputs vorliegen.

        Nicht ewig warten: Kommt zwei Tage lang kein Fahrplan zustande, wird
        mit dem bewertet, was da ist. Ein unbewerteter Tag im Archiv ist
        ärgerlich, eine unbegrenzt wachsende Warteschlange wäre schlimmer.
        """
        if not self._offen:
            return
        try:
            grenze = (date.fromisoformat(heute) - timedelta(days=1)).isoformat()
        except (ValueError, TypeError):
            grenze = ""

        rest: list[dict[str, Any]] = []
        for tag in self._offen:
            datum = tag.get("datum") or ""
            if inputs is None and datum >= grenze:
                rest.append(tag)
                continue
            if inputs is None:
                _LOGGER.warning(
                    "Bilanz: %s wird ohne Fahrplan-Daten abgeschlossen — "
                    "ohne Tarife bleibt der Einspeiseerlös aus",
                    datum,
                )
            self._archiviere(tag, inputs)
        self._offen = rest
        self._dirty = True

    def _archiviere(self, tag: dict[str, Any], inputs: Any) -> None:
        """Einen abgelaufenen Tag bewerten und ins Archiv legen."""
        datum = tag.get("datum")
        if not datum:
            return
        ergebnis = self.bewerte_tag(tag, inputs)
        monat = datum[:7]
        summe = self._monate.setdefault(monat, {})
        # Liegt das Datum schon im Archiv (zweimal abgeschlossen), zählt sein
        # alter Beitrag nicht weiter in der Monatssumme — sonst passten
        # Monat/Jahr und Tagesarchiv nie wieder zusammen.
        alt = self._tage.get(datum)
        if isinstance(alt, dict):
            _LOGGER.warning("Bilanz: %s wird ein zweites Mal abgeschlossen", datum)
            for feld, wert in alt.items():
                if feld in NICHT_SUMMIERBAR or isinstance(wert, bool):
                    continue
                if isinstance(wert, (int, float)) and feld in summe:
                    summe[feld] = round(float(summe[feld]) - float(wert), 4)
        self._tage[datum] = ergebnis
        self._archiv_dirty = True
        if self.viertelstunden_speichern:
            try:
                self._viertelstunden[datum] = _packe_viertelstunden(
                    self._viertelstunden_von(tag, inputs)
                )
                self._vs_dirty = True
            except Exception:  # noqa: BLE001 - das Chart ist kein Grund, den Abschluss zu kippen
                _LOGGER.debug("Bilanz: Viertelstunden nicht archivierbar", exc_info=True)
        for feld, wert in ergebnis.items():
            # Anteile sind keine Betraege: ein_anteil ueber 30 Tage
            # aufzusummieren ergaebe 30 statt eines Anteils.
            if feld in NICHT_SUMMIERBAR:
                continue
            if isinstance(wert, (int, float)):
                summe[feld] = round(float(summe.get(feld, 0.0)) + float(wert), 4)
        self._dirty = True
        self._verdichte_alte_tage()

    # ------------------------------------------------------------------
    # Bewertung
    # ------------------------------------------------------------------
    def bewerte_tag(
        self, tag: dict[str, Any], inputs: Any, abgeschlossen: bool = True
    ) -> dict[str, Any]:
        """Geldwerte eines Tages aus seiner aufgezeichneten Reihe.

        ``abgeschlossen`` False = der laufende Tag: die Begründung eines
        negativen Vorteils nennt dann zuerst, dass es ein Zwischenstand ist.

        Liefert beide Größen samt Zwischenwerten. ``pv_ersparnis`` enthält den
        Optimierungs-Vorteil bereits — er ist kein zusätzlicher Betrag,
        sondern der Anteil daran, der auf die Steuerung zurückgeht. Wer beides
        addiert, zählt doppelt.
        """
        paare = self._sortierte_paare(tag)
        slots = [slot for _, slot in paare]
        leer = {
            "pv_ersparnis": 0.0,
            "opt_vorteil": None,
            "vermieden": 0.0,
            "erloes": 0.0,
            "eigen_kwh": 0.0,
            "export_kwh": 0.0,
            "bezug_kwh": 0.0,
            # Netzbezug mal eingefrorenem Bezugspreis des Slots, und die
            # Menge, für die es einen Preis gab (siehe ``_bezug_kosten``).
            # Grund- und Zählpunktpauschalen stecken nicht im Bezugspreis.
            # Ein Tag ohne Aufzeichnung behauptet keine Kosten: None.
            "bezug_kosten": None,
            "bezug_bepreist_kwh": None,
            "pv_kwh": 0.0,
            "eeg_kwh": 0.0,
            "heizstab_kwh": 0.0,
            "haus_kwh": 0.0,
            "batterie_export_kwh": 0.0,
            "waerme": 0.0,
            "ein_anteil": 0.0,
            # Dieselben Groessen im simulierten Standardbetrieb — fuer den
            # Vergleich der Einspeise-Karte. None, wenn es keine Referenz gibt
            # (kein Start-Ladestand, keine Fahrplan-Inputs).
            "ref_export_kwh": None,
            "ref_eeg_kwh": None,
            "ref_erloes": None,
            "ref_batterie_export_kwh": None,
            # Kam der Gemeinschaftsanteil aus der Abnahmequote (eine Annahme)
            # statt aus PeakShare-Salden? None = ohne Fahrplan-Inputs unbekannt.
            "quotenmodus": None,
            # Höchste Viertelstunde Netzbezug des Bilanztags (kW) und ihr Beginn
            # (Ortszeit, ISO) — Grundlage des Leistungspreises ab 2027. Dasselbe
            # Raster wie der Netzbetreiber: Bezugsenergie der Viertelstunde
            # geteilt durch 0,25 h, Einspeisung verrechnet sich nicht.
            "bezug_spitze_kw": None,
            "bezug_spitze_zeit": None,
            "ist_summe": None,
            "ref_summe": None,
            "vorteil_begruendung": None,
            "vorteil_details": None,
            # Rohe Differenz Ist − Referenz, auch wenn oben null steht.
            "vorteil_roh": None,
            "kein_eingriff": False,
            "batterie_abweichung_kwh": None,
        }
        if not slots:
            return leer

        eigen_kwh = 0.0
        vermieden = 0.0
        pv_kwh = export_kwh = bezug_kwh = 0.0
        haus_kwh = batterie_export_kwh = 0.0
        heizstab_kwh = heizstab_pv_kwh = 0.0
        netzgeladen_kwh = 0.0
        ein_s = gesamt_s = 0.0
        for slot in slots:
            pv_kwh += slot.get("pv", 0.0)
            export_kwh += slot.get("export", 0.0)
            bezug_kwh += slot.get("bezug", 0.0)
            haus_kwh += max(slot.get("haus", 0.0), 0.0)
            if ohne_pv(slot):
                batterie_export_kwh += max(slot.get("export", 0.0), 0.0)
            ein_s += slot.get("ein_s", 0.0)
            gesamt_s += slot.get("s", 0.0)
            heizstab = max(slot.get("heizstab", 0.0), 0.0)
            heizstab_kwh += heizstab
            # Eigenverbrauch: was Haus UND Heizstab verbraucht haben, ohne
            # den Anteil aus dem Netz. Was aus der Batterie kam, zaehlt mit —
            # es war PV. Der Netzbezug wird zuerst dem Haus zugerechnet: der
            # Heizstab heizt nur aus Ueberschuss, ausser die Mindesttemperatur
            # verlangt es — und dann ist es sein Bezug, nicht der des Hauses.
            lokal = max(slot.get("haus", 0.0) + heizstab - slot.get("bezug", 0.0), 0.0)
            heizstab_pv = min(heizstab, lokal)
            heizstab_pv_kwh += heizstab_pv
            eigen = lokal - heizstab_pv
            eigen_kwh += eigen
            preis = slot.get("kwp")
            if preis is not None:
                vermieden += eigen * float(preis)
            # Was im selben Slot aus dem Netz kam UND in die Batterie ging,
            # war nie PV-Strom. Es spaeter beim Entladen als Eigenverbrauch
            # zu zaehlen waere doppelt gerechnet: einmal als Netzbezug
            # bezahlt, einmal als Ersparnis gutgeschrieben. Der kleinere der
            # beiden Werte ist die obere Schranke fuer den netzgeladenen
            # Anteil. In der Praxis ist das null — bei 26 ct Bezug gegen
            # gut 10 ct Verguetung laedt kein Fahrplan aus dem Netz.
            netzgeladen_kwh += min(
                slot.get("laden", 0.0), slot.get("bezug", 0.0)
            )

        # Netzgeladene Energie herausrechnen. Bewusst ohne Wirkungsgrad, also
        # etwas zu viel abgezogen: Die ausgewiesene Ersparnis soll im Zweifel
        # zu klein sein, nicht zu gross.
        if netzgeladen_kwh > 0 and eigen_kwh > 0:
            anteil = min(netzgeladen_kwh, eigen_kwh)
            if eigen_kwh > 0:
                vermieden *= max(0.0, (eigen_kwh - anteil)) / eigen_kwh
            eigen_kwh -= anteil

        # Waerme aus PV-Ueberschuss, bewertet mit dem Waermewert (eine
        # Einstellung, wie die Alterungskosten — nicht je Slot eingefroren).
        # Der aus dem Netz geheizte Anteil ist keine PV-Ersparnis.
        waermewert = 0.0
        if inputs is not None:
            try:
                waermewert = max(0.0, float(getattr(inputs, "heizstab_waermewert", 0.0) or 0.0))
            except (TypeError, ValueError):
                waermewert = 0.0
        # Bewertet wird, was aus PV in den Puffer ging — jede Kilowattstunde
        # zum vollen Wärmewert. Netzstrom im Heizstab (Mindesttemperatur)
        # steckt nicht in ``heizstab_pv_kwh`` und bleibt draußen.
        waerme = heizstab_pv_kwh * waermewert

        spitze_kw, spitze_zeit = _bezug_spitze(paare, tag.get("datum"))
        _, bezug_kosten, bezug_bepreist = _bezug_kosten(slots)

        ergebnis = dict(leer)
        ergebnis.update({
            "bezug_spitze_kw": None if spitze_kw is None else round(spitze_kw, 3),
            "bezug_spitze_zeit": spitze_zeit,
            "eigen_kwh": round(eigen_kwh, 3),
            "pv_kwh": round(pv_kwh, 3),
            "export_kwh": round(export_kwh, 3),
            "bezug_kwh": round(bezug_kwh, 3),
            "bezug_kosten": None if bezug_kosten is None else round(bezug_kosten, 4),
            "bezug_bepreist_kwh": round(bezug_bepreist, 3),
            "heizstab_kwh": round(heizstab_kwh, 3),
            "haus_kwh": round(haus_kwh, 3),
            "batterie_export_kwh": round(batterie_export_kwh, 3),
            "waerme": round(waerme, 4),
            "vermieden": round(vermieden, 4),
            "ein_anteil": round(ein_s / gesamt_s, 3) if gesamt_s > 0 else 0.0,
        })

        if inputs is None:
            # Ohne Fahrplan-Inputs fehlen Tarife und Kapazitaet — der
            # gemessene Teil steht trotzdem.
            ergebnis["pv_ersparnis"] = ergebnis["vermieden"]
            return ergebnis

        # OpenADR (``ols``) zählt dazu: auch dort ist der Gemeinschaftsanteil
        # Einspeisung × Quote, nur kommt die Quote je Viertelstunde vom VTN.
        ergebnis["quotenmodus"] = any(
            t.get("quote_tag") is not None or t.get("ols")
            for t in (getattr(inputs, "eeg_tarife", None) or [])
        )
        datum = tag.get("datum") or bilanz_datum(datetime.now())
        ist_slots = self._als_slots(paare, datum)
        bewertung = self._bewerte(ist_slots, slots, inputs)
        if bewertung is None:
            ergebnis["pv_ersparnis"] = round(ergebnis["vermieden"] + ergebnis["waerme"], 4)
            return ergebnis

        ergebnis["erloes"] = bewertung.get("erloes", 0.0)
        ergebnis["eeg_kwh"] = bewertung.get("eeg_kwh", 0.0)
        ergebnis["pv_ersparnis"] = round(
            ergebnis["vermieden"] + ergebnis["erloes"] + ergebnis["waerme"], 4
        )

        vorteil, referenz = self._optimierungs_vorteil(
            ist_slots, slots, inputs, bewertung,
            heizstab_schranke=tag.get("heizstab_schranke_kwh"),
        )
        ergebnis["opt_vorteil"] = vorteil
        # Beide Seiten der Differenz mit ausweisen — sonst steht im Panel eine
        # Zahl, die niemand nachrechnen kann.
        ergebnis["ist_summe"] = round(float(bewertung.get("summe", 0.0)), 4)
        ergebnis["ref_summe"] = (
            None if referenz is None else round(float(referenz.get("summe", 0.0)), 4)
        )
        if referenz is not None:
            for feld in (
                "export_kwh", "eeg_kwh", "erloes", "batterie_export_kwh",
            ):
                if referenz.get(feld) is not None:
                    ergebnis[f"ref_{feld}"] = round(float(referenz[feld]), 4)
        if vorteil is not None and referenz is not None:
            ergebnis["vorteil_roh"] = vorteil
            ergebnis["vorteil_details"] = vorteil_details(bewertung, referenz)
            abweichung = referenz.get("batterie_abweichung_kwh")
            durchsatz = float(referenz.get("batterie_durchsatz_kwh") or 0.0)
            if abweichung is not None:
                ergebnis["batterie_abweichung_kwh"] = round(float(abweichung), 2)
            if abweichung is not None and float(abweichung) <= max(
                KEIN_EINGRIFF_MIN_KWH, KEIN_EINGRIFF_ANTEIL * durchsatz
            ):
                # Die Batterie lief wie im Standardbetrieb — es gibt nichts,
                # was der Fahrplan bewirkt haette. Siehe Modul-Docstring.
                ergebnis["opt_vorteil"] = 0.0
                ergebnis["kein_eingriff"] = True
                ergebnis["vorteil_begruendung"] = begruende_kein_eingriff(
                    float(abweichung), durchsatz, vorteil, abgeschlossen
                )
            elif vorteil < 0:
                ergebnis["vorteil_begruendung"] = begruende_vorteil(
                    ergebnis["vorteil_details"],
                    ein_anteil=float(ergebnis.get("ein_anteil") or 0.0),
                    abgeschlossen=abgeschlossen,
                )
        return ergebnis

    def _sortierte_paare(self, tag: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
        """(Index, Slot) in Zeitreihenfolge. Unlesbare Schluessel fallen weg."""
        roh = tag.get("slots") or {}
        paare: list[tuple[int, dict[str, Any]]] = []
        for schluessel, slot in roh.items():
            try:
                paare.append((int(schluessel), slot))
            except (TypeError, ValueError):
                continue
        paare.sort(key=lambda p: p[0])
        return paare

    def _als_slots(
        self, paare: list[tuple[int, dict[str, Any]]], datum: str
    ) -> list[dict[str, Any]]:
        """Die gemessene Reihe in der Form, die ``bewerte_geldfluesse`` erwartet.

        Vorzeichen wie im Fahrplan: ``grid_p`` positiv = Einspeisung,
        ``battery_p`` positiv = Entladen. Leistung ist Energie je Slot geteilt
        durch die Slotdauer — die Bewertung multipliziert sie wieder mit
        derselben Dauer, der Umweg hebt sich exakt auf und hält die Funktion
        unveraendert nutzbar. Der Zeitstempel kommt aus dem Slot-INDEX (nicht
        aus der Position in der Liste): Viertelstunden seit Beginn des
        Bilanztags — so stimmen Nachtfenster und Gemeinschaftssalden auch
        bei einem Tag mit Luecken.
        """
        stunden = SLOT_SEKUNDEN / 3600.0
        start = bilanztag_start(datum)
        gebaut: list[dict[str, Any]] = []
        for i, slot in paare:
            stempel = (start + timedelta(seconds=i * SLOT_SEKUNDEN)).isoformat(
                timespec="seconds"
            )
            netz = (slot.get("export", 0.0) - slot.get("bezug", 0.0)) / stunden
            batterie = (slot.get("entladen", 0.0) - slot.get("laden", 0.0)) / stunden
            gebaut.append({
                "t": stempel,
                "grid_p": round(netz, 4),
                "battery_p": round(batterie, 4),
                "PV": round(slot.get("pv", 0.0) / stunden, 4),
                "consumption": round(slot.get("haus", 0.0) / stunden, 4),
                "soc": slot.get("soc_e"),
                "heizstab": round(slot.get("heizstab", 0.0) / stunden, 4),
            })
        return gebaut

    def heizstab_kwh_heute(self) -> float:
        """Energie in den Heizstab seit Beginn des Bilanztags (kWh)."""
        return self._heute_summe("heizstab")

    def _heute_summe(self, feld: str) -> float:
        return round(
            sum(
                max(float(slot.get(feld, 0.0) or 0.0), 0.0)
                for slot in (self._heute.get("slots") or {}).values()
            ),
            3,
        )

    def _inputs_fuer(
        self, ist_slots: list[dict[str, Any]], slots: list[dict[str, Any]], inputs: Any
    ) -> Any:
        """Fahrplan-Inputs auf die gemessene Reihe umgestellt.

        ``replace`` statt Neubau: Tarife, Kapazitaet, Mindest-Ladestand und
        Alterungskosten bleiben, wie der Fahrplan sie sieht. Ausgetauscht wird
        nur, was zeitgebunden ist — die eingefrorenen Basistarife und Salden.
        """
        zeiten = [datetime.fromisoformat(s["t"]) for s in ist_slots]
        basis = [
            s.get("basis") if s.get("basis") is not None else inputs.feedin_price
            for s in slots
        ]
        bedarf: dict[str, dict[int, float]] = {}
        # Nur Werte derselben Art wie die heutigen Tarife: Quote (OpenADR)
        # oder Saldo. Nach einem Quellwechsel zählt der Rest des Tages ohne
        # Gemeinschaft — kein erfundener Erlös aus der falschen Größe.
        art = "ols" if any(
            t.get("ols") for t in (getattr(inputs, "eeg_tarife", None) or [])
        ) else None
        for slot, stempel in zip(slots, zeiten):
            if slot.get("eeg_art") != art:
                continue
            viertel = int(stempel.timestamp() // SLOT_SEKUNDEN)
            for name, wert in (slot.get("eeg") or {}).items():
                bedarf.setdefault(name, {})[viertel] = wert

        return replace(
            inputs,
            timestamps=zeiten,
            feedin_price_series=basis,
            eeg_bedarf=bedarf or None,
            time_res_s=SLOT_SEKUNDEN,
        )

    @staticmethod
    def _heizstab_budget_tag(
        ist_slots: list[dict[str, Any]],
        inputs: Any,
        eingefroren: float | None = None,
    ) -> float | None:
        """Was der Puffer an diesem Tag aufnehmen konnte. Die Referenz darf
        nicht mehr verheizen — sonst schreibt sie sich Wärme über der
        Maximaltemperatur gut (siehe ``simuliere_standardbetrieb``). Ohne
        Heizstab mit Wärmewert und Puffervolumen keine Schranke (None).

        ``eingefroren`` ist die während des Tages festgehaltene Schranke
        (``_friere_heizstab_schranke_ein``), nie kleiner als die gemessene
        Wärme — was tatsächlich hineinging, hat hineingepasst. Tage, die vor
        dem Einfrieren aufgezeichnet wurden, haben keine: dann wie bisher die
        gemessene Wärme plus das Budget des Bewertungszeitpunkts.
        """
        if not _heizstab_bewertet(inputs):
            return None
        dt_h = SLOT_SEKUNDEN / 3600.0
        gemessen = sum(max(0.0, float(s.get("heizstab") or 0.0)) for s in ist_slots) * dt_h
        if eingefroren is not None:
            return max(float(eingefroren), gemessen)
        return gemessen + max(0.0, float(getattr(inputs, "heizstab_budget_kwh", 0.0) or 0.0))

    def _bewerte(
        self, ist_slots: list[dict[str, Any]], slots: list[dict[str, Any]], inputs: Any
    ) -> dict[str, float] | None:
        try:
            from .schedule import bewerte_geldfluesse

            return bewerte_geldfluesse(
                ist_slots, self._inputs_fuer(ist_slots, slots, inputs)
            )
        except Exception:  # noqa: BLE001 - Geldwerte duerfen nie den Takt kippen
            _LOGGER.debug("Bilanz: Ist-Bewertung fehlgeschlagen", exc_info=True)
            return None

    def _optimierungs_vorteil(
        self,
        ist_slots: list[dict[str, Any]],
        slots: list[dict[str, Any]],
        inputs: Any,
        ist_bewertung: dict[str, float],
        heizstab_schranke: float | None = None,
    ) -> tuple[float | None, dict[str, float] | None]:
        """Ist gegen simulierten Standardbetrieb — beide am selben Tag gemessen.

        Der Referenzlauf bekommt die GEMESSENEN PV- und Verbrauchsreihen, nicht
        die Prognose. Damit faellt der Wetterfehler heraus, den die Gewinnkarte
        zwangslaeufig mittraegt: simuliert wird nur noch das Verhalten der
        Batterie, und das ist ein simples Greedy-Verfahren ohne Vorausschau.

        Beide starten beim Ladestand des Tagesbeginns; den Endbestand bewertet
        ``bewerte_geldfluesse`` selbst — ohne das verglichen wir ungleiche
        Endzustaende.
        """
        start_soc = None
        for slot in slots:
            if slot.get("soc_a") is not None:
                start_soc = float(slot["soc_a"])
                break
        if start_soc is None:
            return None, None

        try:
            from .schedule import bewerte_geldfluesse, simuliere_standardbetrieb

            angepasst = self._inputs_fuer(ist_slots, slots, inputs)
            referenz_slots = simuliere_standardbetrieb(
                ist_slots,
                replace(angepasst, soc_pct=start_soc),
                heizstab_budget_gesamt_kwh=self._heizstab_budget_tag(
                    ist_slots, inputs, heizstab_schranke
                ),
            )
            referenz = bewerte_geldfluesse(referenz_slots, angepasst)
        except Exception:  # noqa: BLE001
            _LOGGER.debug("Bilanz: Referenzlauf fehlgeschlagen", exc_info=True)
            return None, None

        ref_summe = round(float(referenz.get("summe", 0.0)), 4)
        vorteil = round(float(ist_bewertung.get("summe", 0.0)) - ref_summe, 4)

        # Hat die Batterie etwas ANDERES getan als die Referenz? Summe der
        # Leistungsabweichung je Viertelstunde in kWh, dazu der Durchsatz
        # als Massstab — die Entscheidung faellt in bewerte_tag.
        dt_h = SLOT_SEKUNDEN / 3600.0
        abweichung = durchsatz = 0.0
        # Die Einspeise-Karte vergleicht dieselbe Menge: Einspeisung ohne PV.
        # „Ohne PV" entscheidet der gemessene Slot — die Referenz faehrt
        # dieselbe gemessene PV-Reihe.
        ref_batterie_export = 0.0
        for ist, ref, roh in zip(ist_slots, referenz_slots, slots):
            bat_ist = float(ist.get("battery_p") or 0.0)
            bat_ref = float(ref.get("battery_p") or 0.0)
            abweichung += abs(bat_ist - bat_ref) * dt_h
            durchsatz += abs(bat_ist) * dt_h
            if ohne_pv(roh):
                ref_batterie_export += max(float(ref.get("grid_p") or 0.0), 0.0) * dt_h
        ergebnis = dict(referenz)
        ergebnis["batterie_abweichung_kwh"] = round(abweichung, 3)
        ergebnis["batterie_durchsatz_kwh"] = round(durchsatz, 3)
        ergebnis["batterie_export_kwh"] = round(ref_batterie_export, 3)
        return vorteil, ergebnis

    # ------------------------------------------------------------------
    # Abfrage (fuer die Sensoren)
    # ------------------------------------------------------------------
    def heute(self, inputs: Any = None) -> dict[str, Any]:
        """Bewertung des laufenden Tages."""
        return self.bewerte_tag(self._heute, inputs, abgeschlossen=False)

    def summe(self, feld: str, monat: str | None = None, jahr: str | None = None) -> float:
        """Summe eines Feldes ueber Monat (``YYYY-MM``) oder Jahr (``YYYY``).

        Der laufende Tag steckt noch nicht im Archiv — die Sensoren addieren
        ihn selbst dazu, damit „diesen Monat" auch heute schon stimmt.
        """
        gesamt = 0.0
        if monat:
            eintrag = self._monate.get(monat) or {}
            gesamt = float(eintrag.get(feld, 0.0) or 0.0)
        elif jahr:
            for schluessel, eintrag in self._monate.items():
                if schluessel.startswith(jahr):
                    gesamt += float(eintrag.get(feld, 0.0) or 0.0)
        return round(gesamt, 4)

    def hat_archiv(self, monat: str | None = None, jahr: str | None = None) -> bool:
        """Gibt es abgeschlossene Tage in diesem Zeitraum?

        Ohne Archiv sind „diesen Monat" und „dieses Jahr" zwangsläufig
        derselbe Wert wie „heute" — die Karte soll das benennen können,
        statt drei gleiche Zahlen zu zeigen, die wie ein Fehler aussehen.
        """
        if monat:
            return monat in self._monate
        if jahr:
            return any(k.startswith(jahr) for k in self._monate)
        return bool(self._monate)

    def _zeitraum_tage(
        self, zeitraum: str, now_local: datetime, inputs: Any, datum: str | None,
        heute: Any = None,
    ) -> tuple[dict[str, dict[str, Any]], str, str | None]:
        """Die Tage eines Zeitraums samt laufendem Tag: (Tage, heute, Auswahl).

        ``datum`` wählt, WELCHER Tag, Monat oder Jahr — ``YYYY-MM-DD``,
        ``YYYY-MM`` oder ``YYYY`` passend zum Zeitraum. Fehlt es oder passt
        es nicht, gilt der laufende. Der laufende Tag kommt nur dazu, wenn
        er im gewählten Zeitraum liegt; bewertet wird er nur dann — mit
        ``heute()`` (der vollen Bewertung samt Referenzlauf) oder, wer weniger
        braucht, mit der übergebenen Funktion.
        """
        heute_datum = self.datum_heute or bilanz_datum(now_local)
        laenge = {"heute": 10, "monat": 7, "jahr": 4}.get(zeitraum)
        auswahl = None
        if laenge is not None:
            auswahl = datum if datum and len(datum) == laenge else heute_datum[:laenge]
        if zeitraum == "heute":
            tage: dict[str, dict[str, Any]] = {}
            if auswahl in self._tage:
                tage[auswahl] = self._tage[auswahl]
        elif zeitraum == "gesamt":
            tage = self._gesamt_eintraege()
        else:
            tage = {d: e for d, e in self._tage.items() if d.startswith(auswahl)}
        if auswahl is None or heute_datum.startswith(auswahl):
            tage[heute_datum] = heute() if heute is not None else self.heute(inputs)
        return tage, heute_datum, auswahl

    def _zeitraum_rahmen(self, heute_datum: str) -> dict[str, Any]:
        """Ältester und neuester Tag mit Aufzeichnung — die Grenzen fürs Blättern."""
        aeltester = min([*self._tage, *(f"{m}-01" for m in self._monate), heute_datum])
        return {"aeltester": aeltester, "neuester": heute_datum}

    def einspeisung(
        self, zeitraum: str, now_local: datetime, inputs: Any = None,
        datum: str | None = None,
    ) -> dict[str, Any]:
        """Was ins Netz ging — für die Einspeise-Karte.

        ``zeitraum`` ist ``heute``, ``monat``, ``jahr`` oder ``gesamt`` (nach
        Bilanztag, siehe ``zeitraum_schluessel``). Monat und Jahr kommen aus
        dem Tagesarchiv, nicht aus den Monatssummen: 400 Tage decken ein Jahr
        ab, und nur die Tage wissen, ob sie eine Referenz haben. ``gesamt``
        nimmt davor die Monatssummen dazu (``_gesamt_eintraege``).

        Quoten werden hier aus Summen gebildet, nie gespeichert — ein Mittel
        aus Tagesprozenten wäre nach Tagen gewichtet statt nach Energie.
        Der Vergleich mit dem Standardbetrieb läuft NUR über Tage mit
        Referenz, auf beiden Seiten; ``vergleich.tage`` sagt, über wie viele.
        """
        tage, heute_datum, auswahl = self._zeitraum_tage(zeitraum, now_local, inputs, datum)
        eintraege = [tage[d] for d in sorted(tage)]

        def summe(liste: list[dict[str, Any]], feld: str) -> float:
            return sum(float(e.get(feld) or 0.0) for e in liste)

        def quote(zaehler: float, nenner: float) -> float | None:
            return round(zaehler / nenner, 4) if nenner > 0 else None

        def kennzahlen(liste: list[dict[str, Any]], vorsilbe: str = "") -> dict[str, Any]:
            export = summe(liste, f"{vorsilbe}export_kwh")
            eeg = summe(liste, f"{vorsilbe}eeg_kwh")
            erloes = summe(liste, f"{vorsilbe}erloes")
            return {
                "export_kwh": round(export, 2),
                "batterie_export_kwh": round(
                    summe(liste, f"{vorsilbe}batterie_export_kwh"), 2
                ),
                "eeg_kwh": round(eeg, 2),
                "eeg_anteil": quote(eeg, export),
                "erloes": round(erloes, 2),
                "erloes_je_kwh": quote(erloes, export),
            }

        ist = kennzahlen(eintraege)
        pv = summe(eintraege, "pv_kwh")
        verbrauch = summe(eintraege, "haus_kwh") + summe(eintraege, "heizstab_kwh")
        bezug = summe(eintraege, "bezug_kwh")
        autarkie = quote(verbrauch - bezug, verbrauch)
        eigen = quote(pv - summe(eintraege, "export_kwh"), pv)
        ist.update({
            "pv_kwh": round(pv, 2),
            "bezug_kwh": round(bezug, 2),
            "verbrauch_kwh": round(verbrauch, 2),
            "autarkie": None if autarkie is None else max(0.0, min(1.0, autarkie)),
            "eigenverbrauch": None if eigen is None else max(0.0, min(1.0, eigen)),
        })

        mit_ref = [e for e in eintraege if e.get("ref_export_kwh") is not None]
        vergleich = None
        if mit_ref:
            vergleich = {
                "tage": len(mit_ref),
                "ist": kennzahlen(mit_ref),
                "ref": kennzahlen(mit_ref, "ref_"),
            }

        # Tage vor der Einführung der Batterie-Zuordnung kennen das Feld nicht.
        mit_batterie = sorted(d for d, e in tage.items() if "batterie_export_kwh" in e)
        tarife = list(getattr(inputs, "eeg_tarife", None) or []) if inputs is not None else []
        return {
            "zeitraum": zeitraum,
            "bilanztag": heute_datum,
            "auswahl": auswahl,
            **self._zeitraum_rahmen(heute_datum),
            # Nur echte Tage — ein Monatsposten aus der Zeit vor dem
            # Tagesarchiv ist kein Tag.
            "tage": sum(1 for e in eintraege if not e.get("_monatssumme")),
            "kennzahlen": ist,
            "vergleich": vergleich,
            "batterie_seit": mit_batterie[0] if mit_batterie else None,
            "erster_tag": min(tage) if tage else None,
            "gemeinschaft": bool(tarife),
            "quotenmodus": any(t.get("quote_tag") is not None or t.get("ols") for t in tarife),
            # OpenADR: die Quote kommt je Viertelstunde von der Gemeinschaft.
            "ols": any(t.get("ols") for t in tarife),
            "reihe": self._einspeise_reihe(zeitraum, tage, inputs, auswahl, heute_datum),
        }

    def bezug(
        self, zeitraum: str, now_local: datetime, inputs: Any = None,
        datum: str | None = None,
    ) -> dict[str, Any]:
        """Was aus dem Netz kam und was es gekostet hat — für die Bezugs-Karte.

        Dieselben Zeiträume wie ``einspeisung``. Die Kosten sind Netzbezug mal
        eingefrorenem Bezugspreis je Viertelstunde (``bezug_kosten``); Tage
        von vor der Einführung kennen das Feld nicht — ``kosten_seit`` sagt,
        ab wann es Kosten gibt. Der Preis je kWh teilt nur durch die Menge,
        für die es einen Preis gab; was ohne Preis bezogen wurde, steht in
        ``ohne_preis_kwh`` und fehlt in den Kosten.

        Der laufende Tag wird nur für den Bezug ausgewertet — die volle
        Tagesbewertung mit Referenzlauf und Gemeinschaftsaufteilung braucht
        diese Karte nicht.
        """
        tage, heute_datum, auswahl = self._zeitraum_tage(
            zeitraum, now_local, inputs, datum, heute=lambda: self._bezug_tag(self._heute)
        )
        eintraege = [tage[d] for d in sorted(tage)]
        bezug = sum(float(e.get("bezug_kwh") or 0.0) for e in eintraege)
        mit_kosten = [e for e in eintraege if e.get("bezug_kosten") is not None]
        kosten = sum(float(e["bezug_kosten"]) for e in mit_kosten)
        bepreist = sum(float(e.get("bezug_bepreist_kwh") or 0.0) for e in mit_kosten)
        spitze_kw = spitze_zeit = None
        for e in eintraege:
            kw = e.get("bezug_spitze_kw")
            if kw is not None and (spitze_kw is None or kw > spitze_kw):
                spitze_kw, spitze_zeit = kw, e.get("bezug_spitze_zeit")
        kosten_tage = sorted(
            d for d, e in tage.items() if e.get("bezug_kosten") is not None
        )
        return {
            "zeitraum": zeitraum,
            "bilanztag": heute_datum,
            "auswahl": auswahl,
            **self._zeitraum_rahmen(heute_datum),
            "tage": sum(1 for e in eintraege if not e.get("_monatssumme")),
            "kennzahlen": {
                "bezug_kwh": round(bezug, 2),
                "kosten": round(kosten, 2) if mit_kosten else None,
                "kosten_je_kwh": round(kosten / bepreist, 4) if bepreist > 0 else None,
                "ohne_preis_kwh": round(max(bezug - bepreist, 0.0), 2),
                "spitze_kw": spitze_kw,
                "spitze_zeit": spitze_zeit,
            },
            "kosten_seit": kosten_tage[0] if kosten_tage else None,
            "erster_tag": min(tage) if tage else None,
            "reihe": self._bezug_reihe(zeitraum, tage, auswahl, heute_datum),
        }

    def tagesspitzen(self, monat: str) -> list[dict[str, Any]]:
        """Höchste Viertelstunde Netzbezug je Tag eines Monats (``JJJJ-MM``).

        Für die Karte „Bezugsspitze & Spitzenkappung". Je Bilanztag
        (04:00–04:00) — eine Spitze um 02:00 am Monatsersten zählt also zum
        letzten Tag des Vormonats; für die Monatsspitze selbst gilt die
        Messung der Leistungsspitze (Kalendermonat). Der laufende Tag kommt
        aus der laufenden Reihe, ältere aus dem Archiv (seit 2.1.30 mit
        Spitze).
        """
        tage: dict[str, dict[str, Any]] = {
            d: e for d, e in self._tage.items() if str(d).startswith(monat)
        }
        heute = self._heute.get("datum") or ""
        if heute.startswith(monat):
            tage[heute] = self._bezug_tag(self._heute)
        reihe = []
        for datum in sorted(tage):
            e = tage[datum]
            kw = e.get("bezug_spitze_kw")
            if kw is None:
                continue
            reihe.append({
                "datum": datum,
                "spitze_kw": round(float(kw), 2),
                "zeit": e.get("bezug_spitze_zeit"),
            })
        return reihe

    def _bezug_tag(self, tag: dict[str, Any]) -> dict[str, Any]:
        """Die Bezugs-Felder von ``bewerte_tag`` — ohne den Rest der Bewertung."""
        paare = self._sortierte_paare(tag)
        bezug, kosten, bepreist = _bezug_kosten([slot for _, slot in paare])
        spitze_kw, spitze_zeit = _bezug_spitze(paare, tag.get("datum"))
        if not paare:
            kosten = bepreist = None
        return {
            "bezug_kwh": round(bezug, 3),
            "bezug_kosten": None if kosten is None else round(kosten, 4),
            "bezug_bepreist_kwh": None if bepreist is None else round(bepreist, 3),
            "bezug_spitze_kw": None if spitze_kw is None else round(spitze_kw, 3),
            "bezug_spitze_zeit": spitze_zeit,
        }

    def tageswerte(self) -> dict[str, float] | None:
        """PV, Netzbezug und Einspeisung seit Beginn des Bilanztags (kWh).

        Für die Statuskarte: Der Hausverbrauch-Sensor liest sie im selben
        Zug wie die Leistungen. Nur Summen über die laufende Reihe — keine
        Bewertung. None, solange noch kein Bilanztag läuft.
        """
        if not self.datum_heute:
            return None
        return {
            "pv_kwh": self._heute_summe("pv"),
            "bezug_kwh": self._heute_summe("bezug"),
            "export_kwh": self._heute_summe("export"),
        }

    def _bezug_reihe(
        self, zeitraum: str, tage: dict[str, dict[str, Any]],
        auswahl: str | None, heute_datum: str,
    ) -> list[dict[str, Any]]:
        """Balken der Bezugs-Karte — dieselbe Einteilung wie ``_einspeise_reihe``."""
        if zeitraum == "heute":
            # Ohne inputs: Die Gemeinschaftsaufteilung je Slot braucht der
            # Bezug nicht.
            return [
                {"t": r["t"], "bezug": r["bezug"], "kosten": r["kosten"]}
                for r in self._tages_viertelstunden(auswahl, heute_datum, None)
            ]

        def posten(e: dict[str, Any]) -> tuple[float, float | None]:
            kosten = e.get("bezug_kosten")
            return float(e.get("bezug_kwh") or 0.0), None if kosten is None else float(kosten)

        def addiere(ziel: dict[str, Any], e: dict[str, Any]) -> None:
            menge, kosten = posten(e)
            ziel["bezug"] += menge
            if kosten is not None:
                ziel["kosten"] = (ziel["kosten"] or 0.0) + kosten

        if zeitraum == "monat":
            reihe = []
            for d, e in sorted(tage.items()):
                menge, kosten = posten(e)
                reihe.append({"datum": d, "bezug": menge, "kosten": kosten})
        else:
            schluessel = 4 if zeitraum == "gesamt" else 7
            feld = "jahr" if zeitraum == "gesamt" else "monat"
            gruppen: dict[str, dict[str, Any]] = {}
            for d, e in sorted(tage.items()):
                g = gruppen.setdefault(d[:schluessel], {feld: d[:schluessel], "bezug": 0.0, "kosten": None})
                addiere(g, e)
            if zeitraum == "gesamt" and gruppen:
                erstes, letztes = int(min(gruppen)), int(max(gruppen))
                reihe = [
                    gruppen.get(str(j)) or {"jahr": str(j), "bezug": 0.0, "kosten": None}
                    for j in range(erstes, letztes + 1)
                ]
            else:
                reihe = list(gruppen.values())
        for r in reihe:
            r["bezug"] = round(r["bezug"], 3 if zeitraum == "monat" else 2)
            if r["kosten"] is not None:
                r["kosten"] = round(r["kosten"], 3 if zeitraum == "monat" else 2)
        return reihe

    def _gesamt_eintraege(self) -> dict[str, dict[str, Any]]:
        """Alle Tage des Archivs, davor die Monatssummen.

        Die Tage reichen ``TAGE_ROH`` zurück, die Monatssummen bis zum Anfang.
        Genommen werden nur Monate VOR dem Monat des ältesten Tages — sonst
        zählte ein Monat doppelt. Der Grenzmonat ist dadurch nur so weit
        drin, wie seine Tage noch im Archiv stehen: eine kleine Untergrenze,
        erst nach 400 Tagen Laufzeit. Die ``ref_*``-Summen der Monate bleiben
        weg — der Vergleich läuft nur über Tage (siehe ``einspeisung``).
        """
        eintraege = dict(self._tage)
        grenze = min(eintraege)[:7] if eintraege else None
        for monat, summe in self._monate.items():
            if grenze is not None and monat >= grenze:
                continue
            posten = {k: v for k, v in summe.items() if not k.startswith("ref_")}
            posten["_monatssumme"] = True
            eintraege[f"{monat}-01"] = posten
        return eintraege

    def _einspeise_reihe(
        self, zeitraum: str, tage: dict[str, dict[str, Any]], inputs: Any,
        auswahl: str | None = None, heute_datum: str = "",
    ) -> list[dict[str, Any]]:
        """Balken für das Chart: Viertelstunden, Tage, Monate oder Jahre.

        ``jahr`` liefert je Monat, ``gesamt`` je Jahr — lückenlos vom ersten
        bis zum letzten (ein Jahr ohne Aufzeichnung ist ein leerer Balken,
        keine Lücke in der Achse). Die Monate zeigt schon ``jahr``; ``gesamt``
        stellt die Jahre nebeneinander.
        """
        if zeitraum == "heute":
            return [
                {k: r[k] for k in ("t", "export", "batterie", "eeg", "bedarf")}
                for r in self._tages_viertelstunden(auswahl, heute_datum, inputs)
            ]
        if zeitraum == "monat":
            return [
                {
                    "datum": d,
                    "export": round(float(e.get("export_kwh") or 0.0), 3),
                    "batterie": e.get("batterie_export_kwh"),
                    "eeg": round(float(e.get("eeg_kwh") or 0.0), 3),
                }
                for d, e in sorted(tage.items())
            ]
        monate: dict[str, dict[str, Any]] = {}
        for d, e in sorted(tage.items()):
            m = monate.setdefault(
                d[:7], {"monat": d[:7], "export": 0.0, "batterie": None, "eeg": 0.0}
            )
            m["export"] += float(e.get("export_kwh") or 0.0)
            m["eeg"] += float(e.get("eeg_kwh") or 0.0)
            if e.get("batterie_export_kwh") is not None:
                m["batterie"] = (m["batterie"] or 0.0) + float(e["batterie_export_kwh"])
        if zeitraum == "gesamt" and monate:
            jahre: dict[str, dict[str, Any]] = {}
            for m in monate.values():
                j = jahre.setdefault(
                    m["monat"][:4],
                    {"jahr": m["monat"][:4], "export": 0.0, "batterie": None, "eeg": 0.0},
                )
                j["export"] += m["export"]
                j["eeg"] += m["eeg"]
                if m["batterie"] is not None:
                    j["batterie"] = (j["batterie"] or 0.0) + m["batterie"]
            erstes, letztes = int(min(jahre)), int(max(jahre))
            reihe = [
                jahre.get(str(j))
                or {"jahr": str(j), "export": 0.0, "batterie": None, "eeg": 0.0}
                for j in range(erstes, letztes + 1)
            ]
        else:
            reihe = list(monate.values())
        for m in reihe:
            m["export"] = round(m["export"], 2)
            m["eeg"] = round(m["eeg"], 2)
            if m["batterie"] is not None:
                m["batterie"] = round(m["batterie"], 2)
        return reihe

    def _tages_viertelstunden(
        self, datum: str | None, heute_datum: str, inputs: Any
    ) -> list[dict[str, Any]]:
        """Die Viertelstunden eines Bilanztags: der laufende aus der Reihe,
        ein abgeschlossener aus dem Archiv (leer, wenn er von vor dessen
        Einführung stammt)."""
        if not datum or datum == heute_datum:
            return self._viertelstunden_von(self._heute, inputs)
        return _entpacke_viertelstunden(self._viertelstunden.get(datum), datum)

    def _viertelstunden_von(self, tag: dict[str, Any], inputs: Any) -> list[dict[str, Any]]:
        """Ein Bilanztag je Viertelstunde.

        ``eeg`` kommt aus derselben Zuteilung wie der Tageserlös
        (``eeg_aufnahme_je_slot``); ``bedarf`` sagt, ob mindestens eine
        Gemeinschaft in diesem Slot Bedarf hatte (None: keine Saldodaten,
        etwa im Quotenmodus). ``kosten`` ist der Netzbezug zum eingefrorenen
        Bezugspreis (None ohne Preis).
        """
        paare = self._sortierte_paare(tag)
        if not paare:
            return []
        slots = [slot for _, slot in paare]
        ist_slots = self._als_slots(paare, tag.get("datum") or "")
        aufnahme: list[float | None] = [None] * len(slots)
        if inputs is not None:
            try:
                from .schedule import eeg_aufnahme_je_slot

                aufnahme = list(eeg_aufnahme_je_slot(
                    ist_slots, self._inputs_fuer(ist_slots, slots, inputs)
                ))
            except Exception:  # noqa: BLE001 - Anzeige darf nie den Takt kippen
                _LOGGER.debug("Bilanz: EEG-Aufteilung je Slot fehlgeschlagen", exc_info=True)
        reihe = []
        for (index, roh), ist, eeg in zip(paare, ist_slots, aufnahme):
            export = max(float(roh.get("export") or 0.0), 0.0)
            bezug = max(float(roh.get("bezug") or 0.0), 0.0)
            salden = roh.get("eeg") or {}
            kwp = roh.get("kwp")
            reihe.append({
                "i": index,
                "t": ist["t"],
                "export": round(export, 4),
                "batterie": round(export, 4) if ohne_pv(roh) else 0.0,
                "eeg": None if eeg is None else round(eeg, 4),
                "bedarf": any(float(v) > 0 for v in salden.values()) if salden else None,
                "bezug": round(bezug, 4),
                "kosten": None if kwp is None else round(bezug * float(kwp), 5),
            })
        return reihe

    def archivierte_tage(self) -> dict[str, dict[str, Any]]:
        """Die abgeschlossenen, bewerteten Tage (Datum → Tagesergebnis).

        Für die Telemetrie (``bilanz_telemetrie``) — eine Kopie, damit der
        Versand das Archiv nicht versehentlich verändert.
        """
        return dict(self._tage)

    @property
    def datum_heute(self) -> str:
        return self._heute.get("datum") or ""

    def zeitraum_schluessel(self, now_local: datetime) -> tuple[str, str]:
        """(``YYYY-MM``, ``YYYY``) des laufenden Bilanztags.

        Um 02:00 am 1. Oktober laeuft noch der Bilanztag vom 30. September —
        „diesen Monat" ist dann der September, nicht der Oktober.
        """
        datum = self.datum_heute or bilanz_datum(now_local)
        return datum[:7], datum[:4]


# ---------------------------------------------------------------------------
# Begründung eines negativen Optimierungs-Vorteils
# ---------------------------------------------------------------------------
# Eine rote Zahl ohne Erklärung ist schlimmer als keine Zahl: Der Nutzer
# weiß nicht, ob die Optimierung versagt hat oder nur der Tag ungewöhnlich
# war. Die Begründung wird aus den Bestandteilen der Differenz abgeleitet —
# was hat mehr gekostet, was weniger gebracht — und für jeden Bestandteil
# steht, wodurch das typischerweise passiert. Unter 2 Cent zählt ein Posten
# nicht: das ist Rauschen zwischen Messwert und Simulation.

_BEGRUENDUNG_SCHWELLE_EUR = 0.02


def vorteil_details(ist: dict[str, float], ref: dict[str, float]) -> dict[str, float]:
    """Differenz Ist − Referenz je Bestandteil (positiv = Ist besser).

    Die Summe ist erloes − bezug − alterung + endbestand; damit jeder Posten
    dasselbe Vorzeichen hat wie sein Beitrag zum Vorteil, werden Kosten
    negiert: ``bezug`` hier = ref.bezug − ist.bezug.
    """
    def _d(feld: str, kosten: bool = False) -> float:
        a = float(ist.get(feld, 0.0) or 0.0)
        b = float(ref.get(feld, 0.0) or 0.0)
        return round((b - a) if kosten else (a - b), 4)

    return {
        "erloes": _d("erloes"),
        "bezug": _d("bezug", kosten=True),
        "alterung": _d("alterung", kosten=True),
        "endbestand": _d("endbestand"),
    }


def begruende_kein_eingriff(
    abweichung_kwh: float, durchsatz_kwh: float, vorteil_roh: float, abgeschlossen: bool
) -> list[str]:
    """Saetze fuer einen Tag, an dem die Batterie wie im Standardbetrieb lief."""
    def kwh(v: float) -> str:
        return f"{v:.1f}".replace(".", ",") + " kWh"

    def eur(v: float) -> str:
        return ("−" if v < 0 else "+") + f"{abs(v):.2f}".replace(".", ",") + " €"

    saetze = [
        "Kein Eingriff: Die Batterie lief wie im Standardbetrieb — kein Entladen "
        "ins Netz, kein gebremstes Laden. Es gibt daher weder Vorteil noch "
        "Nachteil."
        + (" Der Tag läuft noch." if not abgeschlossen else ""),
        f"Abweichung der Batterieleistung zur Referenz: {kwh(abweichung_kwh)} bei "
        f"{kwh(durchsatz_kwh)} Durchsatz. Die rechnerische Differenz von "
        f"{eur(vorteil_roh)} ist Modellrauschen zwischen Messung und Simulation.",
    ]
    return saetze


def begruende_vorteil(
    details: dict[str, float], ein_anteil: float, abgeschlossen: bool
) -> list[str]:
    """Sätze, die einen negativen Vorteil erklären — der größte Posten zuerst."""
    def eur(v: float) -> str:
        return f"{abs(v):.2f}".replace(".", ",") + " €"

    saetze: list[str] = []

    if not abgeschlossen:
        saetze.append(
            "Zwischenstand — der Tag läuft noch; zurückgehaltene Energie zählt "
            "erst beim Einspeisen."
        )

    posten = sorted(
        ((k, v) for k, v in details.items() if v < -_BEGRUENDUNG_SCHWELLE_EUR),
        key=lambda kv: kv[1],
    )
    texte = {
        "bezug": (
            "Mehr Netzbezug als im Standardbetrieb ({v}) — meist ungeplanter "
            "Verbrauch (z. B. Elektroauto), für den der Fahrplan Energie "
            "zurückhielt."
        ),
        "erloes": (
            "Weniger Einspeiseerlös ({v}) — Energie blieb in der Batterie, "
            "oder die Gemeinschaft brauchte weniger als vorhergesagt."
        ),
        "endbestand": (
            "Am Tagesende weniger Energie in der Batterie ({v}) — der "
            "Fahrplan hat Energie eingespeist oder für den Abend "
            "zurückgehalten, die der Standardbetrieb gespeichert hätte."
        ),
        "alterung": "Mehr Batterienutzung ({v} Alterungskosten).",
    }
    for feld, wert in posten[:2]:
        saetze.append(texte[feld].format(v=eur(wert)))

    if 0.0 < ein_anteil < 0.9:
        saetze.append(
            f"Die Steuerung war nur {round(ein_anteil * 100)} % des Tages aktiv."
        )

    if not posten:
        saetze.append("Die Abweichung liegt im Bereich der Messungenauigkeit.")

    saetze.append(
        "Vergleich mit einem simulierten Betrieb ohne Vorausschau über dieselben "
        "Messwerte — die Referenz kennt den echten Verbrauch, der Fahrplan nur "
        "die Prognose."
    )
    return saetze
