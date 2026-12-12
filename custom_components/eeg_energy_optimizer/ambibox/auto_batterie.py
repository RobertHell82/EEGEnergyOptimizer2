"""Auto als Batterie (Beta) — der reine Rechenkern, ohne hass.

Idee von Harald Geyer und Hans Georg Sommer (12.12.2026), Zwischenversion:
Ein angestecktes Auto an der Ambibox hat drei Bereiche, nach seinem Ladestand:

* unter ``min_pct`` (Mindestladezustand): laden, aus dem Netz — die
  Hausbatterie gibt dafür nichts her (Entladedeckel, siehe Executor);
* bis ``max_pct``: laden nur mit PV-Überschuss, also mit dem, was sonst ins
  Netz ginge — die Hausbatterie lädt zuerst, das Auto zuletzt;
* über ``haus_ab_pct``: das Fenster ``[haus_ab_pct, max_pct]`` zählt im
  Fahrplan zur Hausbatterie dazu (``plan_beitrag``), und das Auto deckt den
  Hausverbrauch, wenn der Plan Entladung vorsieht.

„Angesteckt" heißt: verbunden, von der Box als steuerbar gemeldet, mit
Ladestand und lesbarem ESS-Block. Die Abfahrtszeit (Box oder Panel) begrenzt,
was der Plan vom Auto verwenden darf: höchstens den Hausbedarf bzw. den
PV-Überschuss bis zur Abfahrt — Haralds Modell kennt nur eine Batteriegröße
für den ganzen Horizont, und Energie, die um 7 Uhr wegfährt, darf der Plan
nicht am Abend verkaufen.

Reihenfolge zwischen den beiden Speichern: das Auto zuletzt laden und zuerst
entladen (``lifo_aufteilen``). Die Ausführung macht es genauso — die
Hausbatterie im Automatikbetrieb nimmt den Überschuss zuerst, das Auto regelt
auf den Rest; beim Entladen deckt das Auto den Bedarf, bevor die Hausbatterie
etwas tun muss.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..const import (
    CONF_AUTO_BATTERIE,
    CONF_AUTO_HAUS_AB_PCT,
    CONF_AUTO_KAPAZITAET_KWH,
    CONF_AUTO_MAX_PCT,
    CONF_AUTO_MIN_PCT,
    CONF_AUTO_NETZ_KW,
    DEFAULT_AUTO_HAUS_AB_PCT,
    DEFAULT_AUTO_MAX_PCT,
    DEFAULT_AUTO_MIN_PCT,
    DEFAULT_AUTO_NETZ_KW,
)

# Regelung auf den Überschuss: so viel Einspeisung bleibt stehen, damit das
# Auto nicht aus dem Netz nachzieht, wenn eine Wolke kommt.
EXPORT_RESERVE_KW = 0.3
# Entlädt die Hausbatterie mehr als das, fehlt dem Auto der Überschuss —
# wie beim Heizstab (HEIZSTAB_BATTERIE_ENTLADUNG_TOLERANZ_KW).
BATTERIE_ENTLADUNG_TOLERANZ_KW = 0.1
# Ohne gemeldete Mindestleistung: AC-Laden dreiphasig mit 6 A.
MIN_LADELEISTUNG_KW = 1.4
# Kleinste Entladung, die sich lohnt zu schreiben.
MIN_ENTLADELEISTUNG_KW = 0.3


@dataclass(frozen=True)
class Einstellung:
    an: bool
    kapazitaet_kwh: float
    min_pct: float
    haus_ab_pct: float
    max_pct: float
    netz_kw: float

    @property
    def gueltig(self) -> bool:
        return (
            self.an
            and self.kapazitaet_kwh > 0
            and 0 <= self.min_pct <= self.haus_ab_pct <= self.max_pct <= 100
        )


def _zahl(config: dict, key: str, default: float) -> float:
    try:
        wert = config.get(key)
        wert = default if wert in (None, "") else float(wert)
    except (TypeError, ValueError):
        return default
    return wert if math.isfinite(wert) else default


def einstellung(config: dict) -> Einstellung:
    return Einstellung(
        an=bool(config.get(CONF_AUTO_BATTERIE)),
        kapazitaet_kwh=max(0.0, _zahl(config, CONF_AUTO_KAPAZITAET_KWH, 0.0)),
        min_pct=_zahl(config, CONF_AUTO_MIN_PCT, DEFAULT_AUTO_MIN_PCT),
        haus_ab_pct=_zahl(config, CONF_AUTO_HAUS_AB_PCT, DEFAULT_AUTO_HAUS_AB_PCT),
        max_pct=_zahl(config, CONF_AUTO_MAX_PCT, DEFAULT_AUTO_MAX_PCT),
        netz_kw=max(0.0, _zahl(config, CONF_AUTO_NETZ_KW, DEFAULT_AUTO_NETZ_KW)),
    )


def einstellung_pruefen(config: dict) -> str | None:
    """Fehlertext für das Speichern, None wenn in Ordnung."""
    e = einstellung(config)
    if not e.an:
        return None
    if e.kapazitaet_kwh <= 0:
        return "Auto als Batterie: Die Kapazität des Autos fehlt."
    if not (0 <= e.min_pct <= e.haus_ab_pct <= e.max_pct <= 100):
        return (
            "Auto als Batterie: Es muss gelten Mindestladezustand ≤ "
            "„Hausverbrauch decken ab“ ≤ Ladegrenze ≤ 100 %."
        )
    return None


# ---------------------------------------------------------------------------
# Fahrplan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanBeitrag:
    """Was der Plan vom Auto zur Hausbatterie dazurechnet (kWh, kW)."""

    kapazitaet_kwh: float
    inhalt_kwh: float
    leistung_kw: float
    info: dict[str, Any]


def _bis_abfahrt(
    stempel: list[datetime], werte: list[float], abfahrt: datetime
) -> float:
    """Summe kW·h von ``stempel[0]`` bis ``abfahrt`` (Stufenfunktion)."""
    summe = 0.0
    for i, t in enumerate(stempel):
        if t >= abfahrt:
            break
        ende = stempel[i + 1] if i + 1 < len(stempel) else t
        if ende <= t:
            break
        ende = min(ende, abfahrt)
        summe += max(0.0, float(werte[i])) * (ende - t).total_seconds() / 3600.0
    return summe


def plan_beitrag(
    e: Einstellung,
    soc_pct: float | None,
    max_laden_kw: float | None,
    max_entladen_kw: float | None,
    abfahrt: datetime | None,
    stempel: list[datetime],
    verbrauch_kw: list[float],
    pv_kw: list[float],
) -> PlanBeitrag | None:
    """Das Fenster über ``haus_ab_pct`` als Zusatz zur Hausbatterie.

    None, wenn das Auto nicht mitzählt (aus, Ladestand unbekannt oder unter
    der Schwelle). Mit Abfahrtszeit zählt vom Inhalt nur, was das Haus bis
    dahin braucht, und vom freien Platz nur, was bis dahin an PV-Überschuss
    kommt.
    """
    if not e.gueltig or soc_pct is None or not math.isfinite(soc_pct):
        return None
    if soc_pct < e.haus_ab_pct:
        return None
    fenster = e.kapazitaet_kwh * (e.max_pct - e.haus_ab_pct) / 100.0
    if fenster <= 0.05:
        return None
    inhalt = min(fenster, e.kapazitaet_kwh * (soc_pct - e.haus_ab_pct) / 100.0)
    frei = fenster - inhalt
    laden = max_laden_kw if max_laden_kw and max_laden_kw > 0 else 11.0
    entladen = max_entladen_kw if max_entladen_kw and max_entladen_kw > 0 else 0.0
    if entladen <= 0:
        # Ohne Rückspeisen (kein ISO 15118-20) kann das Haus den Inhalt
        # nicht nutzen — er zählt nicht, nur der freie Platz.
        inhalt = 0.0
        frei = fenster - e.kapazitaet_kwh * max(0.0, soc_pct - e.haus_ab_pct) / 100.0
        frei = max(0.0, frei)
        leistung = laden
    else:
        leistung = min(laden, entladen)
    info: dict[str, Any] = {
        "soc_pct": round(soc_pct, 1),
        "fenster_kwh": round(fenster, 2),
        "inhalt_kwh": round(inhalt, 2),
        "frei_kwh": round(frei, 2),
    }
    if abfahrt is not None and stempel:
        n = min(len(stempel), len(verbrauch_kw), len(pv_kw))
        bedarf = [float(verbrauch_kw[i]) - float(pv_kw[i]) for i in range(n)]
        haus_bis = _bis_abfahrt(stempel[:n], bedarf, abfahrt)
        pv_bis = _bis_abfahrt(stempel[:n], [-b for b in bedarf], abfahrt)
        inhalt = min(inhalt, haus_bis)
        frei = min(frei, pv_bis)
        info.update(
            abfahrt=abfahrt.isoformat(),
            bedarf_bis_abfahrt_kwh=round(haus_bis, 2),
            ueberschuss_bis_abfahrt_kwh=round(pv_bis, 2),
        )
    kapazitaet = inhalt + frei
    if kapazitaet <= 0.05:
        info["gezaehlt"] = False
        return PlanBeitrag(0.0, 0.0, 0.0, info)
    info.update(gezaehlt=True, kapazitaet_kwh=round(kapazitaet, 2),
                gezaehlter_inhalt_kwh=round(inhalt, 2), leistung_kw=round(leistung, 2))
    return PlanBeitrag(kapazitaet, inhalt, leistung, info)


def lifo_aufteilen(
    gesamt_inhalt: list[float],
    gesamt_p: list[float],
    haus_kapazitaet: float,
    haus_start: float,
    auto_start: float,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Den Plan der gemeinsamen Batterie auf Haus und Auto aufteilen.

    ``gesamt_inhalt`` ist der Inhalt am Ende jedes Slots (kWh, im Fenster des
    Modells), ``gesamt_p`` die Leistung (positiv = entladen). Das Auto wird
    zuerst entladen und zuletzt geladen. Rückgabe: Haus-Inhalt, Auto-Inhalt,
    Haus-Leistung, Auto-Leistung — die Leistung im Verhältnis der Änderung
    geteilt, damit die Verluste des Modells anteilig mitgehen.
    """
    haus, auto = haus_start, auto_start
    h_liste, a_liste, hp, ap = [], [], [], []
    for inhalt, p in zip(gesamt_inhalt, gesamt_p):
        delta = float(inhalt) - (haus + auto)
        if delta < 0:
            aus_auto = min(auto, -delta)
            auto -= aus_auto
            haus = max(0.0, haus + delta + aus_auto)
            anteil_auto = aus_auto / -delta if delta else 0.0
        else:
            ins_haus = min(max(0.0, haus_kapazitaet - haus), delta)
            haus += ins_haus
            auto += delta - ins_haus
            anteil_auto = (delta - ins_haus) / delta if delta else 0.0
        h_liste.append(haus)
        a_liste.append(auto)
        ap.append(float(p) * anteil_auto)
        hp.append(float(p) - float(p) * anteil_auto)
    return h_liste, a_liste, hp, ap


# ---------------------------------------------------------------------------
# Ausführung
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entscheidung:
    """Sollwert fürs Auto: kW positiv = laden, negativ = entladen."""

    kw: float
    modus: str  # "netz" | "ueberschuss" | "haus" | "ruhe"
    grund: str


def entscheiden(
    e: Einstellung,
    soc_pct: float,
    auto_ist_kw: float,
    export_kw: float | None,
    batterie_kw: float | None,
    haus_kw: float | None,
    pv_kw: float | None,
    plan_auto_p: float | None,
    entladung_erzwungen: bool,
    min_laden_kw: float | None,
    max_laden_kw: float | None,
    max_entladen_kw: float | None,
    netz_obergrenze_kw: float | None = None,
) -> Entscheidung:
    """Ein Regelschritt (alle 30 s, nach dem Wechselrichter-Teil).

    ``auto_ist_kw`` gemessen am Auto (positiv = laden), ``export_kw`` am
    Netz (positiv = Einspeisung), ``batterie_kw`` an der Hausbatterie
    (positiv = laden), ``plan_auto_p`` die geplante Auto-Leistung des
    laufenden Slots (positiv = entladen, None ohne Plananteil).
    """
    max_laden = max_laden_kw if max_laden_kw and max_laden_kw > 0 else 11.0
    min_laden = min_laden_kw if min_laden_kw and min_laden_kw > 0 else MIN_LADELEISTUNG_KW
    max_entladen = max_entladen_kw if max_entladen_kw and max_entladen_kw > 0 else 0.0

    if soc_pct < e.min_pct:
        kw = min(e.netz_kw, max_laden)
        if netz_obergrenze_kw is not None:
            kw = min(kw, max(0.0, netz_obergrenze_kw))
        if kw < min_laden:
            return Entscheidung(0.0, "ruhe", (
                f"Unter {e.min_pct:.0f} % — Laden aus dem Netz hätte unter der "
                "Grenze der Spitzenkappung keinen Platz"
            ))
        return Entscheidung(round(kw, 2), "netz", (
            f"Unter {e.min_pct:.0f} % — lädt {kw:.1f} kW aus dem Netz"
        ))

    # Plan sieht Entladung des Autos vor: den Hausbedarf decken, nicht mehr.
    # In einer erzwungenen Einspeisung bleibt es still — die Ausführung der
    # Hausbatterie (Guard 2) rechnet mit der gemessenen Hauslast, ein
    # zusätzlich entladendes Auto würde die Einspeisung verdoppeln.
    if (
        plan_auto_p is not None and plan_auto_p > 0.05
        and soc_pct > e.haus_ab_pct
        and max_entladen > 0
    ):
        if entladung_erzwungen:
            return Entscheidung(0.0, "ruhe", "Plan speist aus der Hausbatterie ein — Auto wartet")
        if haus_kw is None or pv_kw is None:
            return Entscheidung(0.0, "ruhe", "Hausverbrauch nicht lesbar — Auto wartet")
        bedarf = max(0.0, haus_kw - pv_kw)
        kw = min(bedarf, max_entladen)
        if kw < MIN_ENTLADELEISTUNG_KW:
            return Entscheidung(0.0, "ruhe", "Plan entlädt, aber PV deckt das Haus")
        return Entscheidung(-round(kw, 2), "haus", (
            f"Über {e.haus_ab_pct:.0f} % — deckt {kw:.1f} kW Hausverbrauch"
        ))

    if soc_pct >= e.max_pct:
        return Entscheidung(0.0, "ruhe", f"Ladegrenze {e.max_pct:.0f} % erreicht")

    # PV-Überschuss: was die Hausbatterie nicht nimmt und sonst ins Netz ginge.
    if export_kw is None:
        return Entscheidung(0.0, "ruhe", "Netzleistung nicht lesbar — Auto wartet")
    ist = max(0.0, auto_ist_kw)
    frei = export_kw - EXPORT_RESERVE_KW
    if batterie_kw is not None and -batterie_kw > BATTERIE_ENTLADUNG_TOLERANZ_KW:
        # Die Hausbatterie speist das Auto nie.
        frei += batterie_kw
    soll = min(max_laden, max(0.0, ist + frei))
    if soll < min_laden:
        if ist > 0 and ist + frei > 0.5 * min_laden:
            # Halten statt flattern: knapp unter der Mindestleistung bleibt
            # das Auto an der Mindestleistung, bis wirklich Bezug entsteht.
            soll = min_laden
        else:
            return Entscheidung(0.0, "ruhe", "Kein PV-Überschuss für das Auto")
    return Entscheidung(round(soll, 2), "ueberschuss", f"Lädt {soll:.1f} kW mit PV-Überschuss")
