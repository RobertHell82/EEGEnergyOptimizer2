"""Nachweis der Modelländerungen in ``chamo/`` über viele Szenarien.

Jede ``LOCAL CHANGE`` (``chamo/README.md`` § 1–8) lässt sich hier einzeln
**zurückbauen** — auf Haralds Stand bzw. auf den Stand vor unserer Korrektur.
Daraus entstehen zwei Arten von Aussagen:

* **Regel:** Mit unserem Code hält jeder Plan in jedem Szenario die Regel ein.
* **Gegenprobe:** Mit dem Rückbau verletzen echte Szenarien dieselbe Regel.
  Erst das belegt, dass die Änderung gebraucht wird und dass die Regel den
  Fehler überhaupt sieht.

Die Szenarien kommen aus dem Replay-Korpus (echte Pläne mehrerer Anlagen) und
der Ansfelden-Fixture, variiert über Wetter, Start-Ladestand und
Ladeleistung. Genutzt von ``tests/test_modell_nachweis.py`` und
``scripts/modell_nachweis.py`` (ganzes Raster, Bericht).

Der Rückbau ersetzt Quelltext. Ändert sich eine Stelle in ``chamo/``
(etwa bei einem Abgleich mit Harald), schlägt ``rueckbau_quelle`` mit
``RueckbauUnmoeglich`` fehl — die Gegenprobe ist dann neu zu fassen, die
Regeln gelten weiter.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import json
import pathlib
import types
from datetime import datetime, timedelta
from typing import Any, Iterator

from custom_components.eeg_energy_optimizer import schedule as sched
from custom_components.eeg_energy_optimizer.chamo import opt as chamo_opt

from . import replay_korpus as rk

FIXTURES = pathlib.Path(__file__).parent / "fixtures"

# ---------------------------------------------------------------------------
# Rückbau einzelner LOCAL CHANGEs
# ---------------------------------------------------------------------------

_SCHRITT = (
    "\t\tlevel = min(c.battery_capacity, max(0.0, level + min(step, max_step)))\n"
    "\t\treachable.append(level)\n"
)

#: Abschnitt in chamo/README.md → (Datei in chamo/, [(alt, neu)-Paare]).
RUECKBAU: dict[str, tuple[str, list[tuple[str, str]]]] = {
    # § 2–2c auf einmal: Haralds Schranke „Inhalt + gesamte PV (bis zur
    # Ladeleistung)“.
    "2": ("blackoutreserve.py", [(
        "\tbor.clip(upper=pd.Series(reachable, index=parameters.index), inplace=True)\n",
        "\tmin_available_energy = parameters.dc_production.clip(upper=c.battery_power_limit)"
        ".shift(fill_value=0).cumsum() * (p2e * (1 - 2 * c.battery_resistance))\n"
        "\tbor.clip(upper=bat_content + min_available_energy, inplace=True)\n",
    )]),
    # § 2a: der Schritt ohne Klemmung auf die Ladeleistung.
    "2a": ("blackoutreserve.py", [(_SCHRITT, _SCHRITT.replace("min(step, max_step)", "step"))]),
    # § 2b: die Schranke mit dem Stand am BEGINN des Slots.
    "2b": ("blackoutreserve.py", [(
        _SCHRITT,
        "\t\treachable.append(level)\n"
        "\t\tlevel = min(c.battery_capacity, max(0.0, level + min(step, max_step)))\n",
    )]),
    # § 2c: pauschal 2 · battery_resistance Verlust statt der Stufen des LP.
    "2c": ("blackoutreserve.py", [(
        "\tsteps = pd.Series(\n"
        "\t\t[(charge_from(s) if s > 0 else -discharge_for(-s)) * p2e for s in surplus.values],\n"
        "\t\tindex=surplus.index)\n",
        "\tefficiency = 1 - 2 * c.battery_resistance\n"
        "\tsteps = (surplus.clip(lower=0) * efficiency + surplus.clip(upper=0) / efficiency) * p2e\n",
    )]),
    # § 4: der alte, fest auf „halb voll“ gesetzte Endstand — auch die
    # Untergrenze.
    "4": ("model_lp_highs.py", [(
        "\tbattery_free_lb[-1] = c.battery_capacity - battery_end_target\n",
        "\tbattery_free_lb[-1] = c.battery_capacity - battery_end_target\n"
        "\tbattery_free_ub[-1] = c.battery_capacity - battery_end_target\n",
    )]),
    # § 7: Haralds Fehler in 5d3386b (behoben in 7a71955) — die zweite
    # Verluststufe von oben statt von unten geklemmt.
    "7": ("model_lp_highs.py", [(
        ".clip(min = 0)), obj = -c.battery_cost)",
        ".clip(max = 0)), obj = -c.battery_cost)",
    )]),
    # § 1 (2.1.1-dev25): Heizstab ohne die Schranke „nur aus PV-Überschuss“.
    "1": ("model_lp_highs.py", [(
        "heater_ub = np.minimum(np.minimum(dc_production, p2e * heizstab_max_kw / c.ac_efficiency), ueberschuss_dc)",
        "heater_ub = np.minimum(dc_production, p2e * heizstab_max_kw / c.ac_efficiency)",
    )]),
}

_CHAMO = pathlib.Path(chamo_opt.__file__).parent
#: Name, unter dem opt.py das Modul hält.
_IN_OPT = {"blackoutreserve.py": "blackoutreserve", "model_lp_highs.py": "model"}


class RueckbauUnmoeglich(RuntimeError):
    """Die Stelle steht nicht mehr so in ``chamo/``."""


def rueckbau_quelle(abschnitt: str) -> str:
    datei, paare = RUECKBAU[abschnitt]
    quelle = (_CHAMO / datei).read_text(encoding="utf-8")
    for alt, neu in paare:
        if quelle.count(alt) != 1:
            raise RueckbauUnmoeglich(
                f"§ {abschnitt}: Stelle {quelle.count(alt)}× statt 1× in {datei}"
            )
        quelle = quelle.replace(alt, neu)
    return quelle


@functools.lru_cache(maxsize=None)
def opt_mit_rueckbau(abschnitt: str):
    """``opt()`` mit genau einem zurückgebauten Abschnitt."""
    datei, _ = RUECKBAU[abschnitt]
    paket = chamo_opt.__package__
    geaendert = types.ModuleType(f"{paket}.{datei[:-3]}_ohne_{abschnitt}")
    geaendert.__file__ = str(_CHAMO / datei)
    geaendert.__package__ = paket
    exec(compile(rueckbau_quelle(abschnitt), geaendert.__file__, "exec"), geaendert.__dict__)
    modul = types.ModuleType(f"{chamo_opt.__name__}_ohne_{abschnitt}")
    modul.__file__ = chamo_opt.__file__
    modul.__package__ = paket
    exec(compile(pathlib.Path(chamo_opt.__file__).read_text(encoding="utf-8"),
                 chamo_opt.__file__, "exec"), modul.__dict__)
    name = _IN_OPT[datei]
    setattr(modul, name, getattr(geaendert, name) if name == "blackoutreserve" else geaendert)
    return modul.opt


class _OhneReserve(sched.HAConfig):
    """Reserve ganz aus: Vorschaufenster ein Slot (wie bis 1.5.27)."""

    def __init__(self, inputs):
        super().__init__(inputs)
        self.blackout_time = f"{int(inputs.time_res_s)}s"


@contextlib.contextmanager
def _modell(rueckbau: str | None, reserve: bool) -> Iterator[None]:
    alt_opt, alt_cfg = chamo_opt.opt, sched.HAConfig
    try:
        if rueckbau:
            chamo_opt.opt = opt_mit_rueckbau(rueckbau)
        if not reserve:
            sched.HAConfig = _OhneReserve
        yield
    finally:
        chamo_opt.opt, sched.HAConfig = alt_opt, alt_cfg


def rechne(inputs: sched.ScheduleInputs, rueckbau: str | None = None,
           reserve: bool = True) -> dict[str, Any]:
    """Plan rechnen; wirft wie ``schedule.solve`` bei fehlender Lösung."""
    with _modell(rueckbau, reserve):
        return sched.solve(inputs)


def unloesbar(fehler: BaseException) -> bool:
    text = str(fehler)
    return "Solver failed with status" in text or "nfeasible" in text


# ---------------------------------------------------------------------------
# Szenarien
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class Szenario:
    plan: str                 # Dateiname im Korpus oder "fixture:<datei>"
    wetter: float = 1.0       # Faktor auf PV und p10-Pfad
    soc: float | None = None  # Start-Ladestand, None = wie archiviert
    c_rate: float | None = None  # Ladeleistung als Vielfaches der Kapazität
    ladeziel: float = 0.0
    heizstab: bool = False

    @property
    def name(self) -> str:
        teile = [self.plan.replace(".json.gz", "").replace("fixture:", "")]
        if self.wetter != 1.0:
            teile.append(f"pv×{self.wetter:g}")
        if self.soc is not None:
            teile.append(f"soc{self.soc:g}")
        if self.c_rate is not None:
            teile.append(f"{self.c_rate:g}C")
        if self.ladeziel:
            teile.append(f"ziel{self.ladeziel:g}")
        if self.heizstab:
            teile.append("heizstab")
        return " ".join(teile)


def _ansfelden(datei: str) -> sched.ScheduleInputs:
    d = json.loads((FIXTURES / datei).read_text())
    start = datetime.fromisoformat(d["start"])
    n = len(d["consumption_kw"])
    return sched.ScheduleInputs(
        start=start, time_res_s=900,
        timestamps=[start + timedelta(hours=k) for k in range(n)],
        consumption_kw=d["consumption_kw"], production_kw=d["production_kw"],
        min_production_kw=None, worst_case_factor=d["worst_case_factor"],
        battery_free_kwh=d["battery_capacity_kwh"] * (1 - d["soc_pct"] / 100.0),
        battery_capacity_kwh=d["battery_capacity_kwh"],
        battery_power_limit_kw=d["battery_power_limit_kw"], soc_pct=d["soc_pct"],
        ac_limit_kw=d["ac_limit_kw"], feedin_limit_kw=d["feedin_limit_kw"],
        feedin_price=d["feedin_price"], feedin_price_night=None,
        night_start_hour=20, night_end_hour=6,
        consumption_price=d["consumption_price"], battery_cost=d["battery_cost"],
        min_soc_pct=d["min_soc_pct"], max_soc_pct=d["max_soc_pct"],
        forecast_source="solcast_solar",
    )


@functools.lru_cache(maxsize=None)
def _archiv(plan: str) -> sched.ScheduleInputs:
    if plan.startswith("fixture:"):
        return _ansfelden(plan.split(":", 1)[1])
    return rk.inputs_aus_eintrag(rk.eintrag_laden(rk.KORPUS / plan))


def inputs_fuer(s: Szenario) -> sched.ScheduleInputs:
    """Eingänge des Szenarios — alles abgeschaltet, was nicht dazugehört.

    Netzladen, Spitzenreserve und Heizstab sind aus, Ladeziel nur auf
    Wunsch: Jede Regel soll an der Änderung hängen, die sie prüft, nicht an
    einer Funktion, die zufällig mitläuft.
    """
    i = _archiv(s.plan)
    boden = i.min_soc_basis_pct if i.min_soc_basis_pct is not None else i.min_soc_pct
    i = dataclasses.replace(
        i,
        ladeziel_pct=s.ladeziel,
        netzladen_max_kw=0.0,
        netzladen_abend_pct=0.0,
        spitzenreserve=None,
        spitzenreserve_netz_kw=0.0,
        min_soc_pct=boden,
        min_soc_basis_pct=None,
        heizstab_max_kw=0.0,
    )
    if s.wetter != 1.0:
        f = s.wetter
        i = dataclasses.replace(
            i,
            production_kw=[v * f for v in i.production_kw],
            min_production_kw=None if i.min_production_kw is None
            else [v * f for v in i.min_production_kw],
        )
    if s.soc is not None:
        soc = max(s.soc, i.min_soc_pct + 5.0)
        i = dataclasses.replace(
            i, soc_pct=soc, battery_free_kwh=i.battery_capacity_kwh * (1 - soc / 100.0)
        )
    if s.c_rate is not None:
        i = dataclasses.replace(
            i, battery_power_limit_kw=min(i.battery_power_limit_kw, s.c_rate * i.battery_capacity_kwh)
        )
    if s.heizstab:
        i = rk._mit_heizstab(i)
    return i


def mit_verbotenem_bezug(i: sched.ScheduleInputs) -> sched.ScheduleInputs:
    """Strom aus dem Netz kostet 5 €/kWh: Was das LP dann noch kauft, MUSS es kaufen.

    So trennt sich „das LP kauft lieber, weil es billiger ist“ (erlaubt, eine
    Preisentscheidung) von „eine Vorgabe zwingt zum Kauf“ (der Fehler aus
    Ansfelden 21.09.2026).
    """
    return dataclasses.replace(
        i,
        consumption_price=5.0,
        consumption_price_series=None,
        consumption_price_fest=None,
        consumption_price_vorzug=None,
        consumption_price_snap=None,
        consumption_price_winap=None,
    )


def korpus_plaene(jeder: int = 1) -> list[str]:
    plaene = [p.name for p in rk.korpus_dateien()]
    return plaene[::jeder] + ["fixture:fahrplan_ansfelden_2026-09-21.json"]


# ---------------------------------------------------------------------------
# Regeln
# ---------------------------------------------------------------------------

def bezug_kwh(plan: dict[str, Any], stunden: int = 48) -> float:
    return sum(max(-float(s["grid_p"]), 0.0) for s in plan["slots"][: stunden * 4]) * 0.25


def zukaufzwang_kwh(s: Szenario, rueckbau: str | None = None) -> float:
    """Wie viel die Vorgaben (Reserve, Ladeziel, Endstand) zukaufen lassen.

    Beide Pläne mit verbotenem Netzbezug: einmal mit allen Vorgaben, einmal
    ohne Reserve und ohne Ladeziel. Der Unterschied ist Strom, den nur die
    Vorgaben verlangen. Soll 0 sein.
    """
    i = mit_verbotenem_bezug(inputs_fuer(s))
    mit = bezug_kwh(rechne(i, rueckbau))
    ohne = bezug_kwh(rechne(dataclasses.replace(i, ladeziel_pct=0.0), rueckbau, reserve=False))
    return mit - ohne


def einspeisung_trotz_verfehltem_ladeziel_kwh(plan: dict[str, Any],
                                               i: sched.ScheduleInputs) -> float:
    """Einspeisung vor einem Ladeziel-Termin, den der Plan verfehlt.

    Linz 26.10.2026 (§ 2c): Ziel 100 % nicht mehr erreichbar, und trotzdem
    speiste jeder Plan in sonnigen Slots 0,18 kW ein — Energie, die der
    Batterie am Termin fehlte. Gezählt wird nur, was die Batterie noch hätte
    aufnehmen können (Ladung unter der Leistungsgrenze, Ladestand unter dem
    Deckel).
    """
    ladeziel = plan.get("ladeziel") or {}
    slots = plan["slots"]
    menge = 0.0
    vorher = ""  # nur die Slots seit dem vorigen Termin gehören zu diesem
    for termin in ladeziel.get("termine") or []:
        gefordert = float(termin.get("gefordert_pct", ladeziel.get("ziel_pct", 0.0)))
        von, vorher = vorher, termin["t"]
        if float(termin["geplant_pct"]) >= gefordert - 1.0:
            continue
        for slot in slots:
            if slot["t"] <= von:
                continue
            if slot["t"] > termin["t"]:
                break
            netz = float(slot["grid_p"])
            ladung = -float(slot["battery_p"])
            if (
                netz > 0.05
                and ladung < i.battery_power_limit_kw * 0.95
                and float(slot["soc"]) < i.max_soc_pct - 1.0
            ):
                menge += netz * 0.25
    return menge


def heizstab_ohne_ueberschuss_kw(plan: dict[str, Any]) -> float:
    """Größte Heizleistung über dem PV-Überschuss eines Slots (§ 1, Grünbach 14.09.2026)."""
    eta = sched.HAConfig.ac_efficiency
    schlimmst = 0.0
    for slot in plan["slots"]:
        heiz = float(slot.get("heizstab") or 0.0)
        frei = max(0.0, float(slot["PV"]) - float(slot["consumption"]) / eta)
        schlimmst = max(schlimmst, heiz - frei)
    return schlimmst
