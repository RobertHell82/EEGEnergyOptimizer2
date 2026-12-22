"""Auto als Batterie (Beta) — der reine Rechenkern, ohne hass.

Idee von Harald Geyer und Hans Georg Sommer (12.12.2026), Zwischenversion:
Ein angestecktes Auto an der Ambibox hat drei Bereiche, nach seinem Ladestand:

* unter ``min_pct`` (Mindestladezustand): laden, aus dem Netz — die
  Hausbatterie gibt dafür nichts her (Entladedeckel, siehe Executor);
* bis ``max_pct``: laden nur mit PV-Überschuss, also mit dem, was sonst ins
  Netz ginge — die Hausbatterie lädt zuerst, das Auto zuletzt;
* über ``haus_ab_pct``: der Inhalt darüber deckt den Hausverbrauch
  (``plan_beitrag`` / ``haus_deckung``) — nie mehr: das Auto speist nicht ins
  Netz und lädt die Hausbatterie nicht.

„Angesteckt" heißt: verbunden, von der Box als steuerbar gemeldet, mit
Ladestand und lesbarem ESS-Block. Die Abfahrtszeit (Box oder Panel) begrenzt,
was der Plan vom Auto verwenden darf: höchstens den Hausbedarf bzw. den
PV-Überschuss bis zur Abfahrt — Haralds Modell kennt nur eine Batteriegröße
für den ganzen Horizont, und Energie, die um 7 Uhr wegfährt, darf der Plan
nicht am Abend verkaufen.

Im Plan ist das Auto KEIN Teil der Hausbatterie (bis 2.1.104 war es das,
Review 13.12.2026): sein nutzbarer Inhalt senkt den Hausverbrauch der
nächsten Defizit-Slots (``haus_deckung``, frühestens zuerst, bis zur Abfahrt,
höchstens mit der Entladeleistung). Damit kann der Plan keine Auto-Energie
exportieren, und Ladeziel, Mindestladung am Abend und Reserve zählen nur die
Hausbatterie (Entscheidung des Betreibers). Den freien Platz im Auto kennt
der Plan nicht — es lädt nur mit dem, was gemessen sonst ins Netz ginge.
Laden unter dem Mindestladezustand (``netz_bedarf``) zieht der Plan von der
Zählergrenze der Netzladung ab: das Auto hat dort Vorrang.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..const import (
    CONF_AMBIBOX_ENTLADEN,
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
# Entladung fürs Haus: ein ab dieser Leistung, aus darunter (Hysterese —
# die Nachtgrundlast liegt oft genau um 0,3 kW).
MIN_ENTLADELEISTUNG_KW = 0.4
AUS_ENTLADELEISTUNG_KW = 0.2
# Beim Hausdecken bleibt so viel Bezug stehen: das Auto speist nie ein.
BEZUG_RESERVE_KW = 0.1
# Mindestladezustand: einmal geladen wird bis min + so viel weitergeladen.
MIN_HYSTERESE_PCT = 1.0
# Wirkungsgrad Auto → Haus (Bordlader rückwärts), für den Plan.
ENTLADE_WIRKUNGSGRAD = 0.9
# Mindestabstand „Hausverbrauch decken ab“ über dem Mindestladezustand. Ohne
# ihn pendelte das Auto: unter min aus dem Netz bis min + 1 % geladen, darüber
# gleich wieder ins Haus entladen — alle 2 h, Tag und Nacht, Netzstrom mit
# doppelten Verlusten durchs Auto (SolaX-Anlage 18.–21.12.2026, beide auf 50 %).
HAUS_AB_ABSTAND_PCT = 5.0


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

    @property
    def haus_ab_wirksam(self) -> float:
        """Ab hier deckt das Auto das Haus — mindestens
        ``HAUS_AB_ABSTAND_PCT`` über dem Mindestladezustand, auch für einen
        Altwert, der vor der Prüfung beim Speichern gespeichert wurde."""
        return max(self.haus_ab_pct, self.min_pct + HAUS_AB_ABSTAND_PCT)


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
    if e.kapazitaet_kwh > 250:
        return "Auto als Batterie: Die Kapazität des Autos ist größer als 250 kWh."
    if not (0 <= e.min_pct <= e.haus_ab_pct <= e.max_pct <= 100):
        return (
            "Auto als Batterie: Es muss gelten Mindestladezustand ≤ "
            "„Hausverbrauch decken ab“ ≤ Ladegrenze ≤ 100 %."
        )
    if (
        config.get(CONF_AMBIBOX_ENTLADEN) is True
        and e.haus_ab_pct < e.min_pct + HAUS_AB_ABSTAND_PCT
    ):
        return (
            "Auto als Batterie: „Hausverbrauch decken ab“ muss mindestens "
            f"{HAUS_AB_ABSTAND_PCT:.0f} Prozentpunkte über dem Mindestladezustand "
            "liegen — sonst lädt das Auto aus dem Netz und entlädt es gleich "
            "wieder ins Haus."
        )
    if e.min_pct > 0 and e.netz_kw < MIN_LADELEISTUNG_KW:
        return (
            "Auto als Batterie: Die Ladeleistung unter dem Mindestladezustand "
            f"muss mindestens {MIN_LADELEISTUNG_KW:.1f} kW sein."
        )
    return None


# ---------------------------------------------------------------------------
# Fahrplan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanBeitrag:
    """Was der Plan vom Auto verwenden darf (kWh am Auto, kW am Netzanschluss).

    ``kapazitaet_kwh`` bleibt aus Kompatibilität (Archiv, Telemetrie) und ist
    seit dem Review 13.12.2026 gleich dem Inhalt: Den freien Platz rechnet
    der Plan nicht mehr zur Hausbatterie.
    """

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
    """Der Inhalt über ``haus_ab_pct``, den das Haus verwenden darf.

    None, wenn das Auto nicht mitzählt (aus, Ladestand unbekannt oder unter
    der Schwelle). Ohne Rückspeisen zählt nichts (Kapazität 0 — bis 2.1.104
    hob es trotzdem die Batterieleistung im Plan). Mit Abfahrtszeit zählt
    nur, was das Haus bis dahin braucht; eine Abfahrt, die schon vorbei ist,
    gilt als unbekannt (das Auto steht ja noch da) und steht in ``info``.
    """
    if not e.gueltig or soc_pct is None or not math.isfinite(soc_pct):
        return None
    if soc_pct < e.haus_ab_wirksam:
        return None
    fenster = e.kapazitaet_kwh * (e.max_pct - e.haus_ab_wirksam) / 100.0
    if fenster <= 0.05:
        return None
    inhalt = max(0.0, min(fenster, e.kapazitaet_kwh * (soc_pct - e.haus_ab_wirksam) / 100.0))
    entladen = max_entladen_kw if max_entladen_kw and max_entladen_kw > 0 else 0.0
    info: dict[str, Any] = {
        "soc_pct": round(soc_pct, 1),
        "fenster_kwh": round(fenster, 2),
        "inhalt_kwh": round(inhalt, 2),
        "frei_kwh": round(fenster - inhalt, 2),
    }
    if entladen <= 0:
        # Ohne „Entladen erlauben“ (oder ohne Entladeleistung der Box) kann
        # das Haus nichts nutzen.
        info.update(gezaehlt=False, grund="Entladen nicht erlaubt")
        return PlanBeitrag(0.0, 0.0, 0.0, info)
    if abfahrt is not None and stempel and abfahrt <= stempel[0]:
        info["abfahrt_abgelaufen"] = abfahrt.isoformat()
        abfahrt = None
    if abfahrt is not None and stempel:
        n = min(len(stempel), len(verbrauch_kw), len(pv_kw))
        bedarf = [float(verbrauch_kw[i]) - float(pv_kw[i]) for i in range(n)]
        haus_bis = _bis_abfahrt(stempel[:n], bedarf, abfahrt)
        inhalt = min(inhalt, haus_bis / ENTLADE_WIRKUNGSGRAD)
        info.update(
            abfahrt=abfahrt.isoformat(),
            bedarf_bis_abfahrt_kwh=round(haus_bis, 2),
        )
    if inhalt <= 0.05:
        info["gezaehlt"] = False
        return PlanBeitrag(0.0, 0.0, 0.0, info)
    info.update(gezaehlt=True, kapazitaet_kwh=round(inhalt, 2),
                gezaehlter_inhalt_kwh=round(inhalt, 2), leistung_kw=round(entladen, 2))
    return PlanBeitrag(inhalt, inhalt, entladen, info)


def haus_deckung(
    stempel: list[datetime],
    verbrauch_kw: list[float],
    pv_kw: list[float],
    inhalt_kwh: float,
    leistung_kw: float,
    schritt_s: float,
    abfahrt: datetime | None = None,
) -> list[float]:
    """Wie viel kW das Auto je Stützpunkt vom Hausdefizit deckt.

    Frühestens zuerst (das Auto wird zuerst entladen), nie mehr als
    ``Verbrauch − PV`` (kein Export, kein Laden der Hausbatterie aus dem
    Auto), höchstens ``leistung_kw``, bis der Inhalt (am Auto, mal
    ``ENTLADE_WIRKUNGSGRAD``) aufgebraucht oder die Abfahrt erreicht ist.
    """
    n = min(len(stempel), len(verbrauch_kw), len(pv_kw))
    rest = max(0.0, float(inhalt_kwh)) * ENTLADE_WIRKUNGSGRAD
    leistung = max(0.0, float(leistung_kw or 0.0))
    deckung = [0.0] * n
    for i in range(n):
        if rest <= 1e-6 or leistung <= 0:
            break
        t = stempel[i]
        if abfahrt is not None and t >= abfahrt:
            break
        ende = stempel[i + 1] if i + 1 < n else t + timedelta(seconds=schritt_s)
        if abfahrt is not None:
            ende = min(ende, abfahrt)
        dauer_h = (ende - t).total_seconds() / 3600.0
        if dauer_h <= 0:
            continue
        bedarf = max(0.0, float(verbrauch_kw[i]) - float(pv_kw[i]))
        kw = min(bedarf, leistung, rest / dauer_h)
        deckung[i] = kw
        rest -= kw * dauer_h
    return deckung


def netz_bedarf(
    e: Einstellung,
    soc_pct: float | None,
    max_laden_kw: float | None,
    jetzt: datetime,
) -> tuple[float, datetime] | None:
    """Laden aus dem Netz unter dem Mindestladezustand: (kW, bis wann).

    Für den Plan: Diese Leistung hat an der Zählergrenze Vorrang vor der
    Netzladung der Hausbatterie (Entscheidung des Betreibers).
    """
    if not e.gueltig or soc_pct is None or not math.isfinite(soc_pct):
        return None
    if soc_pct >= e.min_pct:
        return None
    laden = max_laden_kw if max_laden_kw and max_laden_kw > 0 else 11.0
    kw = min(e.netz_kw, laden)
    if kw <= 0:
        return None
    kwh = e.kapazitaet_kwh * (e.min_pct + MIN_HYSTERESE_PCT - soc_pct) / 100.0
    stunden = kwh / (kw * 0.9)
    return kw, jetzt + timedelta(hours=stunden)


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
    war_modus: str | None = None,
    netz_wartet: str | None = None,
) -> Entscheidung:
    """Ein Regelschritt (alle 30 s, nach Wechselrichter und Heizstab).

    ``auto_ist_kw`` gemessen am Auto (positiv = laden), ``export_kw`` am
    Netz (positiv = Einspeisung, ohne das, was der Heizstab in diesem Lauf
    zusätzlich nimmt), ``batterie_kw`` an der Hausbatterie (positiv =
    laden), ``plan_auto_p`` die geplante Auto-Leistung des laufenden Slots
    (positiv = entladen, None ohne Plananteil). ``war_modus`` ist der Modus
    des letzten Laufs (Hysteresen), ``netz_wartet`` ein Grund, warum das
    Laden aus dem Netz gerade nicht starten darf (die Hausbatterie ist nicht
    gegen das Auto gedeckelt), None = darf.
    """
    max_laden = max_laden_kw if max_laden_kw and max_laden_kw > 0 else 11.0
    min_laden = min_laden_kw if min_laden_kw and min_laden_kw > 0 else MIN_LADELEISTUNG_KW
    max_entladen = max_entladen_kw if max_entladen_kw and max_entladen_kw > 0 else 0.0

    grenze_pct = e.min_pct + (MIN_HYSTERESE_PCT if war_modus == "netz" else 0.0)
    if soc_pct < min(grenze_pct, e.max_pct):
        if entladung_erzwungen:
            # Bei Netz-Sollwert-Treibern (SMA, Victron) hielte der
            # Wechselrichter die Einspeisung, und die Hausbatterie lüde das Auto.
            return Entscheidung(0.0, "ruhe", (
                f"Unter {e.min_pct:.0f} % — wartet auf das Ende der Einspeisung"
            ))
        if netz_wartet:
            return Entscheidung(0.0, "ruhe", f"Unter {e.min_pct:.0f} % — {netz_wartet}")
        kw = min(e.netz_kw, max_laden)
        if kw < min_laden:
            return Entscheidung(0.0, "ruhe", (
                f"Unter {e.min_pct:.0f} % — die eingestellte Ladeleistung "
                f"{kw:.1f} kW liegt unter der Mindestleistung {min_laden:.1f} kW der Wallbox"
            ))
        if netz_obergrenze_kw is not None and netz_obergrenze_kw < kw:
            kw = max(0.0, netz_obergrenze_kw)
            if kw < min_laden:
                return Entscheidung(0.0, "ruhe", (
                    f"Unter {e.min_pct:.0f} % — unter der Grenze am Zähler ist "
                    f"kein Platz für {min_laden:.1f} kW"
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
        and soc_pct > e.haus_ab_wirksam
        and max_entladen > 0
    ):
        if entladung_erzwungen:
            return Entscheidung(0.0, "ruhe", "Plan speist aus der Hausbatterie ein — Auto wartet")
        ist_entladen = max(0.0, -auto_ist_kw)
        if export_kw is not None and batterie_kw is not None:
            # Auf die Netzmessung geregelt: was das Haus gerade aus Netz und
            # Hausbatterie zieht, plus was das Auto schon gibt, abzüglich
            # einer kleinen Bezugsreserve. Lädt die Hausbatterie, ist das
            # Auto zu viel — es lädt sie nie, es speist nie ein.
            kw = ist_entladen - export_kw - batterie_kw - BEZUG_RESERVE_KW
        elif haus_kw is not None and pv_kw is not None:
            kw = max(0.0, haus_kw - pv_kw) - BEZUG_RESERVE_KW
        else:
            return Entscheidung(0.0, "ruhe", "Hausverbrauch nicht lesbar — Auto wartet")
        kw = min(kw, max_entladen)
        schwelle = AUS_ENTLADELEISTUNG_KW if war_modus == "haus" else MIN_ENTLADELEISTUNG_KW
        if kw < schwelle:
            return Entscheidung(0.0, "ruhe", "Plan entlädt, aber PV deckt das Haus")
        return Entscheidung(-round(kw, 2), "haus", (
            f"Über {e.haus_ab_wirksam:.0f} % — deckt {kw:.1f} kW Hausverbrauch"
        ))

    if soc_pct >= e.max_pct:
        return Entscheidung(0.0, "ruhe", f"Ladegrenze {e.max_pct:.0f} % erreicht")

    # PV-Überschuss: was die Hausbatterie nicht nimmt und sonst ins Netz ginge.
    # Der Plan kennt das nicht — das Auto nimmt auch Einspeisung, die der
    # Plan für die Gemeinschaft vorgesehen hat (bewusst: es ist der Speicher
    # mit dem größten Nutzen, sobald es mitfährt).
    if entladung_erzwungen:
        # Bei Netz-Sollwert-Treibern (SMA, Victron) hält der Wechselrichter
        # die Einspeisung fest — was das Auto nähme, entlüde die Hausbatterie
        # zusätzlich, und der gemessene Export bliebe gleich (kein Signal).
        return Entscheidung(0.0, "ruhe", "Plan speist aus der Hausbatterie ein — Auto wartet")
    if export_kw is None:
        return Entscheidung(0.0, "ruhe", "Netzleistung nicht lesbar — Auto wartet")
    ist = max(0.0, auto_ist_kw)
    frei = export_kw - EXPORT_RESERVE_KW
    batterie_entlaedt = (
        batterie_kw is not None and -batterie_kw > BATTERIE_ENTLADUNG_TOLERANZ_KW
    )
    if batterie_entlaedt:
        # Die Hausbatterie speist das Auto nie.
        frei += batterie_kw
    soll = min(max_laden, max(0.0, ist + frei))
    if soll < min_laden:
        if (
            ist > 0 and ist + frei > 0.5 * min_laden
            and export_kw > -BEZUG_RESERVE_KW and not batterie_entlaedt
        ):
            # Halten statt flattern: knapp unter der Mindestleistung bleibt
            # das Auto an der Mindestleistung — aber nur, solange weder Bezug
            # noch Entladung der Hausbatterie gemessen wird.
            soll = min_laden
        else:
            return Entscheidung(0.0, "ruhe", "Kein PV-Überschuss für das Auto")
    return Entscheidung(round(soll, 2), "ueberschuss", f"Lädt {soll:.1f} kW mit PV-Überschuss")
