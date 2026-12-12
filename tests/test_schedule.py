"""Tests für die Fahrplan-Anbindung (schedule.py).

Deckt die beiden Teile getrennt ab: das Sammeln der Eingangsdaten aus Home
Assistant (mit Mock-hass) und die Rechnung selbst (echtes pandas, echtes
HiGHS). Damit ist belegt, dass Verbrauchsprofil, PV-Prognose und
Batteriezustand richtig in Haralds ``opt()`` ankommen.
"""

import dataclasses
import json
import logging
import math
import pathlib
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import schedule as sched

TZ = timezone(timedelta(hours=2))  # Sommerzeit Wien, ausreichend für die Tests
NOW = datetime(2026, 8, 24, 5, 7, tzinfo=TZ)  # Montag, krumme Minute


def _profile_coordinator(watts_per_hour: float = 400.0):
    """Coordinator-Attrappe mit flachem Verbrauchsprofil.

    ``hourly_for()`` ist der Weg, den schedule.py nimmt (Gruppen statt
    Wochentage — nur der Coordinator kennt Feiertage); ``hourly_avg`` bleibt
    gesetzt, weil dort noch die "Profil vorhanden?"-Prüfung hängt.
    """
    coordinator = MagicMock()
    coordinator.bucket_avg = {
        bucket: {hour: watts_per_hour for hour in range(24)}
        for bucket in ("wt", "we")
    }
    coordinator.hourly_avg = {
        day: {hour: watts_per_hour for hour in range(24)}
        for day in ("mo", "di", "mi", "do", "fr", "sa", "so")
    }
    coordinator.hourly_for = lambda stamp: watts_per_hour
    return coordinator


def _wh_hours(start: datetime, hours: int = 48) -> dict[str, float]:
    """Stündliche PV-Prognose wie async_get_solar_forecast sie liefert."""
    result = {}
    cursor = start.replace(minute=0, second=0, microsecond=0)
    for offset in range(hours):
        stamp = cursor + timedelta(hours=offset)
        # Tagesgang: 6–20 Uhr, Spitze mittags bei 6000 Wh
        hour = stamp.hour
        wh = 0.0 if hour < 6 or hour > 20 else 6000.0 * (1 - abs(13 - hour) / 7)
        result[stamp.isoformat()] = round(max(0.0, wh), 1)
    return result


# ---------------------------------------------------------------------------
# Bausteine
# ---------------------------------------------------------------------------


def test_zeitpunkte_beginnen_exakt_am_start():
    stamps = sched._grid_timestamps(NOW, hours=4)

    assert stamps[0] == NOW                      # 05:07 bleibt erhalten
    assert stamps[1] == NOW.replace(minute=30)   # dann ins Halbstundenraster
    assert all(b > a for a, b in zip(stamps, stamps[1:]))
    assert all(t.minute in (0, 30) for t in stamps[1:])
    assert stamps[-1] <= NOW + timedelta(hours=4)


def test_verbrauchsprofil_wird_zu_kilowatt():
    stamps = sched._grid_timestamps(NOW, hours=3)
    values = sched._consumption_from_profile(_profile_coordinator(750.0), stamps)

    assert values == [0.75] * len(stamps)


def test_fehlendes_verbrauchsprofil_gibt_none():
    leer = MagicMock()
    leer.hourly_avg = {}
    assert sched._consumption_from_profile(leer, [NOW]) is None


def test_pv_prognose_wird_zu_kilowatt():
    stamps = sched._grid_timestamps(NOW, hours=6)
    values = sched._production_from_wh(_wh_hours(NOW), stamps)

    assert len(values) == len(stamps)
    # 05:07 fällt in die Stunde 05:00 — vor Sonnenaufgang, also 0
    assert values[0] == 0.0
    # Mittags muss Leistung anliegen
    mittag = next(i for i, s in enumerate(stamps) if s.hour == 11)
    assert values[mittag] > 1.0


def test_pv_prognose_matcht_ueber_zeitpunkt_nicht_ueber_darstellung():
    """Prognose in UTC, Zeitpunkte lokal — muss trotzdem zusammenfinden."""
    stamps = sched._grid_timestamps(NOW, hours=3)
    lokal = _wh_hours(NOW)
    in_utc = {
        datetime.fromisoformat(k).astimezone(timezone.utc).isoformat(): v
        for k, v in lokal.items()
    }

    assert sched._production_from_wh(in_utc, stamps) == sched._production_from_wh(
        lokal, stamps
    )


# ---------------------------------------------------------------------------
# Sammeln
# ---------------------------------------------------------------------------


def _hass_with(config: dict, coordinator=None, forecast=True):
    hass = MagicMock()
    hass.data = {
        sched.DOMAIN: {
            "entry1": {
                "config": config,
                "coordinator": coordinator or _profile_coordinator(),
                "inverter": None,
            }
        }
    }

    def state_for(entity_id):
        if entity_id == "sensor.soc":
            state = MagicMock()
            state.state = "40"
            return state
        return None

    hass.states.get.side_effect = state_for
    hass.states.async_all.return_value = []   # kein Solcast, also Rückfallweg
    return hass


BASE_CONFIG = {
    "battery_soc_sensor": "sensor.soc",
    "battery_capacity_kwh": 12.5,
    "discharge_power_kw": 5.0,
    "forecast_source": "solcast_solar",
    # Gelesen wird nur, was eingetragen ist (seit 2.1.69).
    "forecast_today_entity": "sensor.solcast_pv_forecast_prognose_heute",
}


async def test_inputs_werden_vollstaendig_gesammelt():
    hass = _hass_with(BASE_CONFIG)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs is not None
    # Start liegt auf dem Slot-Raster — nur dort überlebt der Messwert des
    # ersten Stützpunkts das Resample in opt()
    assert inputs.start == NOW.replace(minute=0, second=0, microsecond=0)
    assert inputs.time_res_s == 900
    # SOC 40 % von 12,5 kWh → 7,5 kWh freie Kapazität
    assert inputs.battery_free_kwh == pytest.approx(7.5)
    assert inputs.battery_capacity_kwh == 12.5
    assert inputs.battery_power_limit_kw == 5.0
    assert len(inputs.consumption_kw) == len(inputs.timestamps)
    assert len(inputs.production_kw) == len(inputs.timestamps)


async def test_kapazitaets_sensor_schlaegt_den_fixwert():
    """Der Sensor gewinnt gegen den manuell eingetragenen Wert.

    Regression: Der Fahrplan las ausschliesslich ``battery_capacity_kwh`` und
    rechnete deshalb mit dem Wert, der beim Setup eingetragen wurde, solange
    der Kapazitaets-Sensor noch ``unknown`` war (an einer 15-kWh-Anlage waren
    das 10 kWh). Wh werden dabei zu kWh normalisiert.
    """
    config = dict(BASE_CONFIG)
    config["battery_capacity_sensor"] = "sensor.kapazitaet"

    hass = _hass_with(config)
    original = hass.states.get.side_effect

    def state_for(entity_id):
        if entity_id == "sensor.kapazitaet":
            state = MagicMock()
            state.state = "15000"
            state.attributes = {"unit_of_measurement": "Wh"}
            return state
        return original(entity_id)

    hass.states.get.side_effect = state_for

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.battery_capacity_kwh == pytest.approx(15.0)
    # SOC 40 % von 15 kWh -> 9 kWh frei (mit dem Fixwert waeren es 7,5)
    assert inputs.battery_free_kwh == pytest.approx(9.0)


def test_preishinweise_wiederholen_sich_nicht_bei_jedem_lauf(caplog):
    """Deckel und Boden sind Dauerzustände und dürfen das Log nicht fluten.

    Anlage Traun, 07.-21.09.2026: Der Überschussabschlag der Gemeinschaften
    (Basistarif 2 ct gegen Werte bis 10,2 ct) drückte den Preis in jedem Lauf
    unter null. Bei minütlicher Planung standen dafür rund 20.000 Warnungen
    in zwei Wochen im Log — die Meldung verlor genau die Aufmerksamkeit, für
    die sie gedacht ist. Gemeldet wird jetzt der Eintritt, danach höchstens
    alle sechs Stunden.
    """
    pytest.importorskip("pandas")
    sched._preishinweise.clear()

    basis = _inputs_for_solve(horizon_hours=4)
    n = len(basis.timestamps)
    inputs = dataclasses.replace(
        basis, feedin_price=0.02, eeg_bonus=[-0.05] * n
    )

    with caplog.at_level(logging.WARNING, logger=sched._LOGGER.name):
        for _ in range(5):
            preise = sched.HAConfig(inputs).feedin_price(inputs.start)

    # Der Eingriff selbst bleibt: kein Preis unter null.
    assert min(preise) >= 0.0
    treffer = [r for r in caplog.records if "auf null angehoben" in r.message]
    assert len(treffer) == 1


def test_preishinweis_meldet_nach_erholung_sofort_wieder():
    """Löst sich der Zustand, zählt der nächste Eintritt wieder als neu.

    Sonst bliebe ein echter Konfigurationsfehler bis zu sechs Stunden lang
    unsichtbar, nur weil er kurz zuvor schon einmal bestand.
    """
    sched._preishinweise.clear()

    assert sched._preishinweis_faellig("boden", True) is True
    assert sched._preishinweis_faellig("boden", True) is False

    # Sechs Stunden später darf derselbe Dauerzustand erneut erinnern.
    sched._preishinweise["boden"] -= sched.PREISHINWEIS_WIEDERHOLUNG_S + 1
    assert sched._preishinweis_faellig("boden", True) is True

    # Erholung löscht den Merker, der nächste Eintritt meldet sofort.
    assert sched._preishinweis_faellig("boden", False) is False
    assert sched._preishinweis_faellig("boden", True) is True

    # Deckel und Boden haben getrennte Merker.
    assert sched._preishinweis_faellig("deckel", True) is True


def _hass_mit_batteriesensoren():
    """hass, dessen Batteriesensoren sich zur Laufzeit abschalten lassen.

    Ladestand und Kapazität kommen beide aus Sensoren — an der echten Anlage
    hängen sie am selben Modbus-Koordinator und fallen deshalb gemeinsam aus.
    """
    config = dict(BASE_CONFIG)
    del config["battery_capacity_kwh"]
    config["battery_capacity_sensor"] = "sensor.kapazitaet"

    hass = _hass_with(config)
    schalter = {"lesbar": True}

    def state_for(entity_id):
        if entity_id not in ("sensor.soc", "sensor.kapazitaet"):
            return None
        state = MagicMock()
        if not schalter["lesbar"]:
            state.state = "unavailable"
            state.attributes = {}
            return state
        if entity_id == "sensor.soc":
            state.state = "40"
            state.attributes = {}
        else:
            state.state = "15000"
            state.attributes = {"unit_of_measurement": "Wh"}
        return state

    hass.states.get.side_effect = state_for
    return hass, schalter


async def _sammeln(hass, jetzt):
    with (
        patch.object(sched, "_now_local", return_value=jetzt),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        return await sched.async_collect_inputs(hass, "entry1")


async def test_puffer_ueberbrueckt_kurzen_ausfall_der_batteriesensoren():
    """Ein Modbus-Aussetzer darf den Planlauf nicht mehr kosten.

    Anlage Traun, 07.-21.09.2026: 92 Timeouts der huawei_solar-Verbindung,
    jeder setzte Ladestand UND Kapazität für 30 bis 90 Sekunden auf
    "unavailable". Jedes Mal fiel der Fahrplan dieser Minute ersatzlos aus
    und meldete "Batterie-Ladestand oder -Kapazität unbekannt" — obwohl der
    Ladestand eine Minute zuvor bekannt war und sich seither um Bruchteile
    eines Prozents bewegt hat.
    """
    hass, schalter = _hass_mit_batteriesensoren()

    inputs, problem = await _sammeln(hass, NOW)
    assert problem is None
    assert inputs.battery_capacity_kwh == pytest.approx(15.0)

    schalter["lesbar"] = False
    inputs, problem = await _sammeln(hass, NOW + timedelta(minutes=1))

    assert problem is None
    assert inputs is not None
    assert inputs.soc_pct == pytest.approx(40.0)
    assert inputs.battery_capacity_kwh == pytest.approx(15.0)
    assert inputs.battery_free_kwh == pytest.approx(9.0)


async def test_puffer_laeuft_ab_und_meldet_dann_wieder():
    """Nach fünf Minuten ist Schluss — ein toter Sensor soll auffallen.

    Der Puffer ist die Überbrückung eines Aussetzers, kein Ersatz für eine
    Messung: Wer den Wechselrichter dauerhaft verliert, soll das im
    Aktivitätsprotokoll sehen und nicht stumm auf einem alten Ladestand
    weiterfahren.
    """
    hass, schalter = _hass_mit_batteriesensoren()
    await _sammeln(hass, NOW)

    schalter["lesbar"] = False
    _, problem = await _sammeln(hass, NOW + timedelta(seconds=299))
    assert problem is None

    _, problem = await _sammeln(hass, NOW + timedelta(seconds=301))
    assert problem == "Batterie-Ladestand oder -Kapazität unbekannt"


async def test_ohne_vorherige_messung_kein_puffer():
    """Beim ersten Lauf nach dem Start gibt es nichts zu überbrücken."""
    hass, schalter = _hass_mit_batteriesensoren()
    schalter["lesbar"] = False

    inputs, problem = await _sammeln(hass, NOW)

    assert inputs is None
    assert problem == "Batterie-Ladestand oder -Kapazität unbekannt"


async def test_puffer_ergaenzt_nur_den_fehlenden_wert():
    """Antwortet die Kapazität noch, gewinnt sie gegen den Puffer.

    Der Puffer ist die zweite Wahl, nicht die erste — sonst würde eine
    nachträglich erweiterte Batterie fünf Minuten lang mit der alten
    Kapazität geplant.
    """
    hass, _ = _hass_mit_batteriesensoren()
    await _sammeln(hass, NOW)

    def nur_kapazitaet(entity_id):
        state = MagicMock()
        if entity_id == "sensor.kapazitaet":
            state.state = "20000"
            state.attributes = {"unit_of_measurement": "Wh"}
            return state
        if entity_id == "sensor.soc":
            state.state = "unavailable"
            state.attributes = {}
            return state
        return None

    hass.states.get.side_effect = nur_kapazitaet
    inputs, problem = await _sammeln(hass, NOW + timedelta(minutes=1))

    assert problem is None
    assert inputs.soc_pct == pytest.approx(40.0)          # aus dem Puffer
    assert inputs.battery_capacity_kwh == pytest.approx(20.0)  # frisch gelesen


def _puffer_inputs(**abweichungen):
    """ScheduleInputs mit runden Werten — 10 kWh Kapazität, 5 kWh frei."""
    basis = dict(
        start=NOW,
        time_res_s=900,
        timestamps=[NOW],
        consumption_kw=[1.0],
        production_kw=[0.0],
        min_production_kw=None,
        worst_case_factor=0.6,
        battery_free_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_power_limit_kw=5.0,
        soc_pct=50.0,
        ac_limit_kw=8.0,
        feedin_limit_kw=7.5,
        feedin_price=0.082,
        feedin_price_night=0.102,
        night_start_hour=22,
        night_end_hour=6,
        consumption_price=0.25,
        battery_cost=0.0,
    )
    basis.update(abweichungen)
    return sched.ScheduleInputs(**basis)


def test_mindest_ladestand_kuerzt_die_nutzbare_kapazitaet():
    """10 % Puffer heißt: das Modell sieht 90 % der Kapazität.

    So entsteht die harte Untergrenze — opt() zählt in „freier Platz bis voll",
    eine kleinere Kapazität schneidet unten ab, und zwar in jedem Slot. Der Weg
    über die Reserve wurde gemessen und verworfen: siehe
    ``test_mindest_ladestand_ist_eine_harte_untergrenze``.
    """
    c = sched.HAConfig(_puffer_inputs(min_soc_pct=10.0))

    assert c.battery_capacity == pytest.approx(9.0)      # 10 kWh - 10 %
    assert c.battery_free == pytest.approx(5.0)          # unverändert, passt noch
    # Keine getrennte Reserve mehr — der Ladestand ist die Sicherheitsreserve
    assert c.max_blackout_reserve == 0.0

    c0 = sched.HAConfig(_puffer_inputs(min_soc_pct=0.0))
    assert c0.battery_capacity == pytest.approx(10.0)


def test_ladestand_unter_dem_puffer_bleibt_rechenbar():
    """Steht die Batterie unter dem Puffer, wird von „leer" aus gerechnet."""
    c = sched.HAConfig(_puffer_inputs(min_soc_pct=50.0, battery_free_kwh=9.5, soc_pct=5.0))

    assert c.battery_capacity == pytest.approx(5.0)
    assert c.battery_free == pytest.approx(5.0)   # geklemmt, nicht 9,5


def test_mindest_ladestand_wird_gelesen_wie_eingetragen():
    assert sched._min_soc_pct({}) == sched.DEFAULT_MIN_SOC_PCT
    assert sched._min_soc_pct({"schedule_min_soc_pct": ""}) == sched.DEFAULT_MIN_SOC_PCT
    assert sched._min_soc_pct({"schedule_min_soc_pct": "keine Zahl"}) == sched.DEFAULT_MIN_SOC_PCT
    assert sched._min_soc_pct({"schedule_min_soc_pct": 0}) == 0.0
    assert sched._min_soc_pct({"schedule_min_soc_pct": "15"}) == 15.0
    assert sched._min_soc_pct({"schedule_min_soc_pct": -3}) == 0.0
    # Gekappt am eingestellten Deckel, nicht an einer festen Zahl: Bei Deckel
    # 100 (Vorgabe) sind 60 oder 80 % Boden erlaubt. Vorher kappte jede
    # Anlage stumm bei 50 % — an einer Anlage waren 60 % eingestellt, wirksam
    # und angezeigt wurden 50 % (14.09.2026).
    assert sched._min_soc_pct({"schedule_min_soc_pct": 60}) == 60.0
    assert sched._min_soc_pct({"schedule_min_soc_pct": 99}) == 80.0
    # Je tiefer der Deckel, desto tiefer auch die Obergrenze des Bodens.
    assert sched._min_soc_pct({"schedule_min_soc_pct": 99, "schedule_max_soc_pct": 70}) == 50.0
    assert sched._min_soc_pct({"schedule_min_soc_pct": 60, "schedule_max_soc_pct": 70}) == 50.0
    # Boden und Deckel dürfen sich nie kreuzen — das ist der Grund der Grenze.
    assert sched.MAX_MIN_SOC_PCT < sched.MIN_MAX_SOC_PCT
    assert sched.MAX_MIN_SOC_PCT == sched.MIN_MAX_SOC_PCT - sched.SOC_BAND_MIN_PCT
    # Zwischen Boden und Deckel bleibt immer das volle Band, egal wie beides
    # eingestellt ist.
    for deckel in (70, 80, 90, 100):
        cfg = {"schedule_min_soc_pct": 100, "schedule_max_soc_pct": deckel}
        assert sched._max_soc_pct(cfg) - sched._min_soc_pct(cfg) == sched.SOC_BAND_MIN_PCT


async def test_ohne_pv_prognose_kein_fahrplan():
    hass = _hass_with(BASE_CONFIG)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(sched, "_async_solar_forecast_wh", AsyncMock(return_value=None)),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert inputs is None
    assert "PV-Prognose" in problem


async def test_ohne_batteriedaten_kein_fahrplan():
    config = {**BASE_CONFIG, "battery_soc_sensor": "sensor.fehlt"}
    hass = _hass_with(config)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert inputs is None
    assert "Ladestand" in problem


# ---------------------------------------------------------------------------
# Rechnen
# ---------------------------------------------------------------------------


def _inputs_for_solve(horizon_hours: int = 36) -> sched.ScheduleInputs:
    stamps = sched._grid_timestamps(NOW, hours=horizon_hours)
    return sched.ScheduleInputs(
        start=NOW.replace(minute=0),
        time_res_s=900,
        timestamps=stamps,
        consumption_kw=sched._consumption_from_profile(_profile_coordinator(600), stamps),
        production_kw=sched._production_from_wh(_wh_hours(NOW, horizon_hours + 2), stamps),
        min_production_kw=None,
        worst_case_factor=0.6,
        battery_free_kwh=7.5,
        battery_capacity_kwh=12.5,
        battery_power_limit_kw=5.0,
        soc_pct=40.0,
        ac_limit_kw=10.0,
        feedin_limit_kw=9.5,
        feedin_price=0.0973,
        feedin_price_night=None,
        night_start_hour=22,
        night_end_hour=6,
        consumption_price=0.2620,
        battery_cost=0.01,
        forecast_source="solcast_solar",
    )


def test_mindest_ladestand_ist_eine_harte_untergrenze():
    """Der ganze Weg durch den Solver: kein Slot plant unter den Puffer.

    Gegenprobe zur verworfenen Variante: als vorausschauende Reserve
    (``max_blackout_reserve``) blieb der tiefste geplante Ladestand
    unverändert bei 30,8 % — bei 0 wie bei 30 % Vorgabe —, weil ``bor`` die
    Füllung freigibt, sobald kein Defizit mehr in Sicht ist. Als fehlende
    Kapazität greift die Grenze dagegen in jedem Slot.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    ohne = sched.solve(_inputs_for_solve())
    tiefster_ohne = min(s["soc"] for s in ohne["slots"])

    mit = sched.solve(dataclasses.replace(_inputs_for_solve(), min_soc_pct=35.0))
    tiefster_mit = min(s["soc"] for s in mit["slots"])

    assert mit["min_soc_pct"] == 35.0
    # Rundung des Prozentwerts im Payload: eine Zehntelstelle Toleranz
    assert tiefster_mit >= 34.9, f"Puffer verletzt: {tiefster_mit} %"
    assert tiefster_mit > tiefster_ohne, (
        f"Puffer wirkungslos: ohne {tiefster_ohne} %, mit {tiefster_mit} %"
    )


DEFAULT_MIN_SOC = sched.DEFAULT_MIN_SOC_PCT   # 10 %, wie an einer echten Anlage


def test_ladedeckel_ist_eine_harte_obergrenze():
    """Der ganze Weg durch den Solver: kein Slot plant über den Deckel.

    Spiegelbild zum Mindest-Ladestand, aber mit einem Schritt mehr: nach unten
    abschneiden genügt hier nicht, weil ``battery_free`` in opt() bei 0 endet
    und dafür kein Parameter existiert. Das Modell rechnet deshalb im
    verschobenen Fenster [Boden, Deckel] — greift der Deckel nicht bis auf die
    Zehntelstelle, ist die Verschiebung falsch gerechnet.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    # Mit dem üblichen Boden (10 %), sonst lädt der Plan nur auf 89,6 % und
    # ein Deckel von 90 wäre gar nicht bindend — der Test würde nichts zeigen.
    basis = dataclasses.replace(_inputs_for_solve(), min_soc_pct=DEFAULT_MIN_SOC)
    ohne = sched.solve(basis)
    assert max(s["soc"] for s in ohne["slots"]) > 90.0, "Testdaten laden nicht voll genug"

    for deckel in (90.0, 80.0, 70.0):
        plan = sched.solve(dataclasses.replace(basis, max_soc_pct=deckel))
        hoechster = max(s["soc"] for s in plan["slots"])
        assert plan["max_soc_pct"] == deckel
        # Rundung des Prozentwerts im Payload: eine Zehntelstelle Toleranz
        assert hoechster <= deckel + 0.1, f"Deckel {deckel} verletzt: {hoechster} %"
        # Und er wird auch erreicht — ein Deckel, unter dem der Plan ohnehin
        # bleibt, wäre kein Beweis.
        assert hoechster >= deckel - 0.1, f"Deckel {deckel} nicht erreicht: {hoechster} %"


def test_ladedeckel_100_aendert_nichts():
    """Die Vorgabe. Ein Update darf keinen Plan verschieben.

    Bitgleich, nicht nur ähnlich: die Koordinatenverschiebung ist bei einem
    Deckel von 100 % die Identität, und das muss sie exakt sein.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    ohne = sched.solve(_inputs_for_solve())
    mit = sched.solve(dataclasses.replace(_inputs_for_solve(), max_soc_pct=100.0))

    assert [s["soc"] for s in mit["slots"]] == [s["soc"] for s in ohne["slots"]]
    assert [s["battery_p"] for s in mit["slots"]] == [s["battery_p"] for s in ohne["slots"]]
    assert [s["grid_p"] for s in mit["slots"]] == [s["grid_p"] for s in ohne["slots"]]


def test_ladedeckel_und_mindestladestand_zusammen():
    """Beide Grenzen gelten gleichzeitig, das Fenster liegt dazwischen.

    Die Einstellungen sind so gekappt (Boden ≤ 30 %, Deckel ≥ 70 %), dass sie
    sich nicht kreuzen können — geprüft wird, dass die Verschiebung beide
    Enden trifft und nicht eines gegen das andere verrechnet.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    plan = sched.solve(dataclasses.replace(
        _inputs_for_solve(), min_soc_pct=25.0, max_soc_pct=85.0))
    werte = [s["soc"] for s in plan["slots"]]

    assert max(werte) <= 85.1, f"Deckel verletzt: {max(werte)} %"
    assert min(werte) >= 24.9, f"Boden verletzt: {min(werte)} %"
    # Der Deckel wird ausgefahren — er ist die bindende Grenze. Der Boden
    # nicht zwangsläufig: er ist eine Schranke, keine Vorgabe, und dieser
    # Plan bleibt von selbst bei 29,9 % (gemessen).
    assert max(werte) >= 84.9


def test_ladestand_ueber_dem_deckel_wird_geklemmt():
    """Batterie steht bei 95 %, Deckel ist 90 % — das Modell sieht „voll".

    Der Fall entsteht, wenn der Deckel gerade gesenkt wurde oder das Gerät
    selbst voll geladen hat. Es darf keine Zwangsentladung geben (der Deckel
    begrenzt das Laden, er wirft nichts weg) und keine widersprüchlichen
    Schranken. Der geplante Ladestand startet dabei UNTER dem wirklichen —
    das ist die konservative Richtung.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    hoch = dataclasses.replace(
        _inputs_for_solve(), soc_pct=95.0,
        battery_free_kwh=12.5 * 0.05, min_soc_pct=10.0, max_soc_pct=90.0)
    config = sched.HAConfig(hoch)

    # Modell sieht keinen Platz mehr, aber eine gültige Kapazität.
    assert config.battery_free == pytest.approx(0.0)
    assert config.battery_capacity == pytest.approx(12.5 * 0.80)

    plan = sched.solve(hoch)
    assert max(s["soc"] for s in plan["slots"]) <= 90.1


def test_max_soc_pct_wird_gelesen_und_gekappt():
    # Seit v27 gibt es keinen Ein/Aus-Schlüssel mehr: der Wert allein trägt
    # den Zustand, 100 (oder keine Angabe) heißt „bis voll laden".
    assert sched._max_soc_pct({}) == 100.0
    assert sched._max_soc_pct({"schedule_max_soc_pct": 90}) == 90.0
    assert sched._max_soc_pct({"schedule_max_soc_pct": ""}) == 100.0
    assert sched._max_soc_pct({"schedule_max_soc_pct": "kaputt"}) == 100.0
    # Nach unten gekappt: darunter bliebe zu wenig nutzbarer Bereich, und
    # zusammen mit der 30-%-Kappung des Bodens kreuzen sie sich nie.
    assert sched._max_soc_pct({"schedule_max_soc_pct": 20}) == sched.MIN_MAX_SOC_PCT
    assert sched._max_soc_pct({"schedule_max_soc_pct": 140}) == 100.0


def test_geleertes_deckel_feld_ist_neutral():
    """Ein geleertes Panel-Zahlenfeld kommt als 0 an.

    Gekappt würde daraus ein Deckel von 70 % — die drastischste erlaubte
    Einstellung, aus einem Versehen. Dieselbe Lehre wie beim
    Überschussabschlag: prüfen, was die Panel-Null bedeutet.
    """
    assert sched._max_soc_pct({"schedule_max_soc_pct": 0}) == 100.0
    assert sched._max_soc_pct({"schedule_max_soc_pct": -5}) == 100.0


def test_solve_liefert_fahrplan_fuer_das_panel():
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    result = sched.solve(_inputs_for_solve())

    assert result["slots"], "Fahrplan darf nicht leer sein"
    assert result["time_res_min"] == 15
    assert result["duration_ms"] >= 0

    erster = result["slots"][0]
    for feld in ("t", "PV", "consumption", "battery_p", "battery", "grid_p", "soc"):
        assert feld in erster, f"Feld '{feld}' fehlt im Slot"

    # SOC bleibt in physikalischen Grenzen
    soc_werte = [s["soc"] for s in result["slots"]]
    assert all(-1.0 <= v <= 101.0 for v in soc_werte), f"SOC ausserhalb: {min(soc_werte)}..{max(soc_werte)}"

    # Start-SOC muss zur freien Kapazität passen (40 % bei 12,5 kWh)
    assert result["soc_start_pct"] == pytest.approx(40.0)

    # Zeitstempel aufsteigend und im 15-Minuten-Raster
    stamps = [datetime.fromisoformat(s["t"]) for s in result["slots"]]
    abstaende = {(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])}
    assert abstaende == {900.0}, f"Unerwartete Slot-Abstände: {abstaende}"


def test_solver_ohne_loesung_meldet_den_status(monkeypatch):
    """Ohne optimale Lösung nennt die Meldung den Solver-Status, und der
    Runner trägt sie als Fehler des Fahrplans. Ohne die Prüfung (§ 6) gäbe
    highspy still einen Plan aus lauter Nullen zurück; vor 2.1.97 scheiterte
    die Tabelle an "None - None", ein TypeError, der nichts erklärt."""
    pytest.importorskip("pandas")
    highspy = pytest.importorskip("highspy")

    monkeypatch.setattr(
        highspy.Highs, "getModelStatus",
        lambda self: highspy.HighsModelStatus.kInfeasible)
    with pytest.raises(RuntimeError, match="Solver failed with status: Infeasible"):
        sched.solve(_inputs_for_solve(horizon_hours=4))


def test_hauslast_ueber_der_ac_grenze_bricht_den_plan_nicht_ab():
    """Fronius-Anlage, 18.09.2026: Das Wochenendprofil hatte um 19 Uhr eine
    23-kW-Stunde (nach zehn Tagen erst zwei Wochenendwerte je Stunde, das
    getrimmte Mittel greift erst ab fünf), die AC-Grenze lag bei 10 kW. opt()
    begrenzt die Einspeisung je Slot auf ``ac_limit − consumption`` — die
    Schranke wurde negativ, der Adapter brach mit "grid_p_pos_84 hat lb=0 >
    ub=-1.78125" ab, und solange die Stunde im Horizont lag, gab es bei
    jedem Lauf keinen Plan (Failsafe). Die Hauslast wird jetzt auf die
    AC-Grenze gekappt: Was darüber liegt, kommt ohnehin aus dem Netz."""
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    basis = _inputs_for_solve()
    verbrauch = list(basis.consumption_kw)
    spitze = 40  # Stützpunkt im Horizont; zwei Halbstunden Spitze
    verbrauch[spitze] = 23.0
    verbrauch[spitze + 1] = 23.0
    inputs = dataclasses.replace(basis, consumption_kw=verbrauch)

    result = sched.solve(inputs)

    slots = result["slots"]
    assert slots
    # Kein Slot plant mehr Hauslast als die AC-Grenze …
    assert max(s["consumption"] for s in slots) <= inputs.ac_limit_kw + 1e-9
    # … in der Spitzenstunde steht genau die AC-Grenze, und eingespeist wird
    # dort nichts — mehr als die AC-Grenze geht nicht durch das Gerät.
    slot = next(s for s in slots if s["t"] == inputs.timestamps[spitze].isoformat())
    assert slot["consumption"] == pytest.approx(inputs.ac_limit_kw)
    assert slot["grid_p"] <= 1e-9


def test_haconfig_kappt_die_hauslast_auf_die_ac_grenze():
    """Die Kappung sitzt in HAConfig, nicht in Haralds Modell — und sie
    lässt alles unter der Grenze unangetastet."""
    pytest.importorskip("pandas")

    basis = _inputs_for_solve(horizon_hours=4)
    verbrauch = list(basis.consumption_kw)
    verbrauch[2] = 23.0
    config = sched.HAConfig(dataclasses.replace(basis, consumption_kw=verbrauch))

    serie = config.consumption(basis.start)

    assert serie.max() == pytest.approx(basis.ac_limit_kw)
    assert serie.iloc[0] == pytest.approx(0.6)
    assert serie.iloc[3] == pytest.approx(0.6)


def test_haconfig_bietet_das_api_von_config_dummy():
    """Wenn Harald das Config-API erweitert, soll das hier auffallen."""
    pytest.importorskip("pandas")

    from custom_components.eeg_energy_optimizer.chamo import config_dummy

    haconfig = sched.HAConfig(_inputs_for_solve(horizon_hours=4))
    fehlend = [
        name
        for name in dir(config_dummy.Config)
        if not name.startswith("__") and not hasattr(haconfig, name)
    ]
    assert not fehlend, f"HAConfig fehlen Teile des chamo-API: {fehlend}"


# ---------------------------------------------------------------------------
# Solcast-Halbstundenwerte (echtes Format aus einer laufenden Anlage)
# ---------------------------------------------------------------------------


def _solcast_state(
    tag: datetime,
    werte: list[tuple[str, float, float]],
    entity_id: str = "sensor.solcast_pv_forecast_prognose_heute",
):
    """Sensor-Attrappe mit detailedForecast im Format von solcast_solar."""
    state = MagicMock()
    state.entity_id = entity_id
    state.attributes = {
        "detailedForecast": [
            {
                "period_start": tag.replace(
                    hour=int(uhrzeit[:2]), minute=int(uhrzeit[3:]), second=0, microsecond=0
                ).isoformat(),
                "pv_estimate": est,
                "pv_estimate10": p10,
                "pv_estimate90": est * 1.05,
            }
            for uhrzeit, est, p10 in werte
        ]
    }
    return state


SOLCAST_TAG = [
    ("05:00", 0.0, 0.0),
    ("05:30", 0.12, 0.05),
    ("06:00", 0.48, 0.21),
    ("06:30", 1.10, 0.52),
    ("07:00", 1.95, 0.98),
    ("07:30", 2.80, 1.42),
]


def test_solcast_detailed_wird_eingelesen():
    hass = MagicMock()
    hass.states.async_all.return_value = [
        MagicMock(attributes={"friendly_name": "irgendwas"}),  # ohne Prognose
        _solcast_state(NOW, SOLCAST_TAG),
    ]

    detailed = sched._solcast_detailed(hass, BASE_CONFIG)

    assert len(detailed) == len(SOLCAST_TAG)
    sechs_uhr = NOW.replace(hour=6, minute=0, second=0, microsecond=0)
    assert detailed[sechs_uhr] == (0.48, 0.21)


def test_solcast_nur_mit_nullen_gilt_als_leer():
    """Traun 68ef86a6, 10.10.–05.11.2026: Solcast lieferte nur Nullen. Der
    geliehene p10 war dann gleich der Erwartung — kein vorsichtiger Pfad —,
    und die Steuerung plante ohne PV statt auf wh_hours zurückzufallen."""
    hass = MagicMock()
    nullen = [(uhr, 0.0, 0.0) for uhr, _, _ in SOLCAST_TAG]
    hass.states.async_all.return_value = [_solcast_state(NOW, nullen)]
    assert sched._solcast_detailed(hass, BASE_CONFIG) == {}


def test_worst_case_kommt_aus_p10_nicht_aus_faktor():
    hass = MagicMock()
    hass.states.async_all.return_value = [_solcast_state(NOW, SOLCAST_TAG)]
    stamps = sched._grid_timestamps(NOW, hours=2)

    erwartung, p10 = sched._production_from_detailed(sched._solcast_detailed(hass, BASE_CONFIG), stamps)

    assert len(erwartung) == len(p10) == len(stamps)
    # p10 liegt überall unter dem Erwartungswert, wo überhaupt Leistung anliegt
    assert all(a <= b for a, b in zip(p10, erwartung))
    assert any(a < b for a, b in zip(p10, erwartung))
    # und es ist wirklich der p10 der Prognose, nicht 60 % davon
    index_0700 = next(i for i, t in enumerate(stamps) if (t.hour, t.minute) == (7, 0))
    assert p10[index_0700] == pytest.approx(0.98)


# Zweite Anlage: dieselben Zeitstempel, andere Leistung. So sah es auf der
# Instanz in Grünbach aus, wo neben der eigenen Solcast-Integration eine
# zweite für eine Testanlage lief.
SOLCAST_FREMD = [(uhr, est / 2, p10 / 2) for uhr, est, p10 in SOLCAST_TAG]


def _registry_stub(monkeypatch, zuordnung: dict[str, str], plattform: dict | None = None):
    """Minimale entity_registry-Attrappe: entity_id → config_entry_id.

    Über ``monkeypatch`` gesetzt, damit der Stub am Testende verschwindet —
    andere Testdateien (Sigenergy, Huawei) patchen dieselben Modulnamen.
    ``plattform`` setzt die Plattform je Entity (sonst ``solcast_solar``).
    """
    import sys
    import types

    eintraege = {
        eid: types.SimpleNamespace(
            entity_id=eid, config_entry_id=entry,
            platform=(plattform or {}).get(eid, "solcast_solar"),
        )
        for eid, entry in zuordnung.items()
    }
    registry = MagicMock()
    registry.async_get = lambda eid: eintraege.get(eid)
    registry.entities = eintraege

    modul = types.ModuleType("homeassistant.helpers.entity_registry")
    modul.async_get = lambda hass: registry
    modul.async_entries_for_config_entry = lambda reg, entry: [
        e for e in eintraege.values() if e.config_entry_id == entry
    ]
    for name in ("homeassistant", "homeassistant.helpers"):
        if name not in sys.modules:
            monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setattr(
        sys.modules["homeassistant.helpers"], "entity_registry", modul, raising=False
    )
    monkeypatch.setitem(sys.modules, "homeassistant.helpers.entity_registry", modul)


def test_zweite_solcast_integration_wird_nicht_mitgelesen(monkeypatch):
    """Nur die Prognose der EIGENEN Anlage zählt.

    Läuft eine zweite Solcast-Integration in derselben Instanz, tragen ihre
    Tagessensoren dasselbe Zeitraster. Ohne Zuordnung gewann schlicht der
    zuletzt gelesene Sensor — in Grünbach fuhr der Fahrplan dadurch die
    Prognose einer fremden Anlage (13.09.2026), sah nie Überschuss und plante
    keine Wärme, während die PV am Einspeiselimit abgeregelt wurde.
    """
    _registry_stub(monkeypatch, {
        "sensor.solcast_pv_forecast_prognose_morgen": "eigene",
        "sensor.solcast_pv_forecast_prognose_heute": "eigene",
        "sensor.fremd_solcast_prognose_heute": "fremde",
    })
    hass = MagicMock()
    hass.states.async_all.return_value = [
        _solcast_state(NOW, SOLCAST_TAG),
        # kommt nach der eigenen und hätte sie früher überschrieben
        _solcast_state(NOW, SOLCAST_FREMD, "sensor.fremd_solcast_prognose_heute"),
    ]
    config = {
        "forecast_tomorrow_entity": "sensor.solcast_pv_forecast_prognose_morgen",
        "forecast_remaining_entity": "sensor.solcast_pv_forecast_prognose_heute",
    }

    detailed = sched._solcast_detailed(hass, config)

    sechs_uhr = NOW.replace(hour=6, minute=0, second=0, microsecond=0)
    assert detailed[sechs_uhr] == (0.48, 0.21), "Werte der eigenen Anlage"


def test_gespiegelte_solcast_sensoren_zaehlen_nicht():
    """Grünbach, seit 13.10.2026: Die eigene Berechnung steuert, daneben
    spiegelt ``remote_homeassistant`` die Solcast-Sensoren aus Traun. Gelesen
    wurde die Traun-Reihe. Jetzt zählen nur die eingetragenen Sensoren."""
    hass = MagicMock()
    hass.states.async_all.return_value = [
        _solcast_state(NOW, SOLCAST_TAG),
        _solcast_state(NOW, SOLCAST_FREMD, "sensor.traun_solcast_pv_forecast_prognose_heute"),
    ]

    detailed = sched._solcast_detailed(
        hass, {"forecast_today_entity": "sensor.solcast_pv_forecast_prognose_heute"}
    )

    sechs_uhr = NOW.replace(hour=6, minute=0, second=0, microsecond=0)
    assert detailed[sechs_uhr] == (0.48, 0.21), "Werte der eigenen Anlage"


def test_ohne_eingetragene_sensoren_keine_halbstunden():
    """Keine Suche über das Attribut mehr: Was nicht eingetragen ist, wird
    nicht gelesen."""
    hass = MagicMock()
    hass.states.async_all.return_value = [_solcast_state(NOW, SOLCAST_TAG)]

    assert sched._solcast_detailed(hass, {}) == {}


def test_p10_wird_nach_unten_auf_den_worst_case_faktor_begrenzt():
    """Der p10-Pfad steuert im LP allein die Notstrom-Reserve.

    Ein zu tiefer Wert lässt sie einen Mindest-Ladestand verlangen, der nur
    mit Netzbezug zu halten ist — gemessen an der Testanlage 5,08 kWh für
    1,17 Euro gekauft, während die Energie im Akku lag. Deshalb gilt derselbe
    Boden wie für eine Quelle ohne p10: schlechtestenfalls
    ``worst_case_factor`` der Erwartung.
    """
    pytest.importorskip("pandas")
    stamps = [NOW + timedelta(minutes=15 * i) for i in range(3)]
    inputs = dataclasses.replace(
        _inputs_for_solve(),
        timestamps=stamps,
        production_kw=[10.0, 10.0, 0.0],
        # 10 %, 80 % und (nachts) 0 % der Erwartung
        min_production_kw=[1.0, 8.0, 0.0],
        consumption_kw=[0.5, 0.5, 0.5],
        worst_case_factor=0.6,
    )

    serie = sched._Forecast(inputs).min_production(stamps[0])

    # angehoben, unangetastet, und ohne Erzeugung bleibt es bei null
    assert list(serie) == pytest.approx([6.0, 8.0, 0.0])


def test_ohne_p10_bleibt_der_skalierte_erwartungswert():
    """Quellen ohne p10-Pfad (Forecast.Solar) rechnen unverändert weiter."""
    pytest.importorskip("pandas")
    stamps = [NOW + timedelta(minutes=15 * i) for i in range(2)]
    inputs = dataclasses.replace(
        _inputs_for_solve(),
        timestamps=stamps,
        production_kw=[10.0, 4.0],
        min_production_kw=None,
        consumption_kw=[0.5, 0.5],
        worst_case_factor=0.6,
    )

    serie = sched._Forecast(inputs).min_production(stamps[0])

    assert list(serie) == pytest.approx([6.0, 2.4])


async def test_solcast_hat_vorrang_vor_der_energy_plattform():
    hass = _hass_with(BASE_CONFIG)
    hass.states.async_all.return_value = [_solcast_state(NOW, SOLCAST_TAG)]
    energy = AsyncMock(return_value=_wh_hours(NOW))

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(sched, "_async_solar_forecast_wh", energy),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.min_production_kw is not None, "p10 muss übernommen werden"
    assert "detailedForecast" in inputs.forecast_source
    energy.assert_not_awaited()


# ---------------------------------------------------------------------------
# Grenzleistungen
# ---------------------------------------------------------------------------


async def _collect(config: dict):
    hass = _hass_with(config)
    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        return await sched.async_collect_inputs(hass, "entry1")


async def test_ac_grenze_hat_drei_stufen():
    """Konfigurierter Parameter, dann Altschlüssel, dann PV-Spitzenleistung."""
    inputs, _ = await _collect({**BASE_CONFIG, "pv_peak_kwp": 8.4})
    assert inputs.ac_limit_kw == pytest.approx(8.4)

    inputs, _ = await _collect(
        {**BASE_CONFIG, "pv_peak_kwp": 8.4, "schedule_ac_limit_kw": 6.0}
    )
    assert inputs.ac_limit_kw == pytest.approx(6.0)

    inputs, _ = await _collect(
        {
            **BASE_CONFIG,
            "pv_peak_kwp": 8.4,
            "schedule_ac_limit_kw": 6.0,
            "inverter_ac_limit_kw": 10.0,
        }
    )
    assert inputs.ac_limit_kw == pytest.approx(10.0)

    # Leeres Feld im Panel wird zu 0 — darf nicht als Grenze gelten
    inputs, _ = await _collect(
        {**BASE_CONFIG, "pv_peak_kwp": 8.4, "inverter_ac_limit_kw": 0}
    )
    assert inputs.ac_limit_kw == pytest.approx(8.4)


async def test_einspeisegrenze_gilt_nur_wenn_eingeschaltet():
    """Der konfigurierte Wert darf den Fahrplan nicht fesseln, solange die
    Einspeisegrenze aus ist — sonst deckelt er den Export auf 4 kW."""
    aus, _ = await _collect(
        {**BASE_CONFIG, "pv_peak_kwp": 10.0, "grid_export_limit_kw": 4.0}
    )
    assert aus.feedin_limit_kw == pytest.approx(9.5)

    ein, _ = await _collect(
        {
            **BASE_CONFIG,
            "pv_peak_kwp": 10.0,
            "grid_export_limit_kw": 4.0,
            "grid_export_limit_enabled": True,
        }
    )
    assert ein.feedin_limit_kw == pytest.approx(4.0)


async def test_alter_einspeisebegrenzungs_schluessel_wirkt_nicht_mehr():
    """enable_feedin_limit gehörte zum alten Einspeisebegrenzungs-Regler und
    bleibt in entry.data liegen (Rückwechsel-Garantie) — den Fahrplan darf
    er nicht mehr beeinflussen."""
    inputs, _ = await _collect(
        {
            **BASE_CONFIG,
            "pv_peak_kwp": 10.0,
            "enable_feedin_limit": True,
            "feedin_limit_kw": 3.0,
        }
    )
    assert inputs.feedin_limit_kw == pytest.approx(9.5)


async def test_notstromparameter_wirken_nicht_mehr():
    """Ein Regler statt drei: die getrennte Reserve ist entfallen. Die Felder
    gibt es nicht mehr, und HAConfig setzt den Reserve-DECKEL fest auf null —
    ein Altwert in der Konfiguration kann also nicht weiterwirken.

    Das Vorschau-FENSTER ist davon unberührt: es steht fest auf 18 Stunden
    (siehe test_vorschaufenster_steht_auf_18_stunden) und lässt sich ebenfalls
    nicht mehr konfigurieren.
    """
    inputs, _ = await _collect({**BASE_CONFIG, "schedule_min_soc_pct": 10})
    assert not hasattr(inputs, "blackout_reserve_kwh")
    assert not hasattr(inputs, "blackout_hours")
    assert inputs.min_soc_pct == pytest.approx(10.0)

    inputs, _ = await _collect({
        **BASE_CONFIG,
        "schedule_min_soc_pct": 10,
        "schedule_blackout_reserve_kwh": 9.0,
        "schedule_blackout_hours": 3,
    })
    assert inputs.min_soc_pct == pytest.approx(10.0)
    hacfg = sched.HAConfig(inputs)
    assert hacfg.max_blackout_reserve == pytest.approx(0.0)
    # Der Altwert 3 h wirkt NICHT — das Fenster ist hartkodiert.
    assert hacfg.blackout_time == "18h"


async def test_vorschaufenster_steht_auf_18_stunden():
    """Das Fenster der dynamischen Reserve ist 18 h, nicht ein Slot.

    Bis 1.5.27 stand hier ein einziger Slot, begründet damit, die Reserve
    falle „in jedem Slot auf null". Das galt nur für den sonnigen Tag, an dem
    es geprüft worden war. An wechselhaften Tagen hält der Fahrplan mit dem
    18-Stunden-Fenster deutlich mehr im Speicher — bei unverändertem Erlös
    und Netzbezug (Messung an echten Anlagendaten, siehe schedule.py).
    """
    inputs, _ = await _collect(BASE_CONFIG)
    hacfg = sched.HAConfig(inputs)

    assert hacfg.blackout_time == sched.BLACKOUT_LOOKAHEAD == "18h"
    assert hacfg.blackout_time != f"{int(inputs.time_res_s)}s"


async def test_kombinierter_batteriezustand_wird_wirklich_gelesen():
    """``has_combined_battery_state`` ist eine PROPERTY, keine Methode.

    Bis 1.5.50 stand in async_collect_inputs ein Aufruf mit Klammern. Bei
    genau den Treibern, die True melden (Huawei Master/Slave),
    warf das „'bool' object is not callable"; der except-Zweig schluckte den
    Fehler still, und statt des kapazitätsgewichteten Zustands landete immer
    der Sensor-Fallback im Fahrplan. Der Test baut die Attrappe deshalb wie
    die echten Treiber — Property, nicht Methode.
    """
    class _Treiber:
        has_combined_battery_state = True    # Property-Wert, kein Callable

        def get_combined_battery_state(self):
            return 61.0, 24.0                 # zwei Batterien, gewichtet

    hass = _hass_with(BASE_CONFIG)
    hass.data[sched.DOMAIN]["entry1"]["inverter"] = _Treiber()
    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    # Der kombinierte Zustand gewinnt gegen den Sensor (40 % / 12,5 kWh).
    assert inputs.soc_pct == pytest.approx(61.0)
    assert inputs.battery_capacity_kwh == pytest.approx(24.0)


async def test_backup_ladestand_des_geraets_hebt_die_untergrenze():
    """Der Wechselrichter hält seinen Backup-Ladestand hardwareseitig zurück —
    planen wir darunter, verweigert das Gerät. Der höhere Wert gewinnt."""
    # Gerät reserviert 20 %, konfiguriert sind 8 %
    inverter = MagicMock()
    inverter.has_combined_battery_state = None
    inverter.get_backup_reserve_soc_pct = MagicMock(return_value=20.0)

    hass = _hass_with({**BASE_CONFIG, "schedule_min_soc_pct": 8})
    hass.data[sched.DOMAIN]["entry1"]["inverter"] = inverter
    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.min_soc_pct == pytest.approx(20.0)

    # Konfigurierter Ladestand über dem des Geräts → Konfiguration gewinnt
    inverter.get_backup_reserve_soc_pct = MagicMock(return_value=4.0)
    hass = _hass_with({**BASE_CONFIG, "schedule_min_soc_pct": 8})
    hass.data[sched.DOMAIN]["entry1"]["inverter"] = inverter
    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, _ = await sched.async_collect_inputs(hass, "entry1")
    assert inputs.min_soc_pct == pytest.approx(8.0)
    # Und in keinem Fall entsteht daraus eine getrennte Reserve
    assert sched.HAConfig(inputs).max_blackout_reserve == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# Preise: zwei Einspeisetarife und Bezugspreis
# ---------------------------------------------------------------------------


def test_nachtfenster_geht_ueber_mitternacht():
    assert sched._ist_im_nachtfenster(23, 22, 6)
    assert sched._ist_im_nachtfenster(3, 22, 6)
    assert not sched._ist_im_nachtfenster(12, 22, 6)
    assert not sched._ist_im_nachtfenster(6, 22, 6)
    # Fenster innerhalb eines Tages
    assert sched._ist_im_nachtfenster(19, 18, 22)
    assert not sched._ist_im_nachtfenster(23, 18, 22)
    # Leeres Fenster
    assert not sched._ist_im_nachtfenster(5, 6, 6)


def test_zeitangaben_werden_tolerant_gelesen():
    assert sched._stunde_aus_zeit("22:00", 0) == 22
    assert sched._stunde_aus_zeit("6:30", 0) == 6
    assert sched._stunde_aus_zeit(20, 0) == 20
    assert sched._stunde_aus_zeit("", 22) == 22
    assert sched._stunde_aus_zeit(None, 22) == 22
    assert sched._stunde_aus_zeit("Unsinn", 22) == 22


def test_ein_tarif_bleibt_ein_skalar():
    pytest.importorskip("pandas")
    config = sched.HAConfig(_inputs_for_solve(horizon_hours=6))
    assert config.feedin_price(NOW) == pytest.approx(0.0973)


def test_zwei_tarife_werden_zur_zeitreihe():
    """8,2 ct tags, 10,2 ct nachts — genau Roberts Tarifmodell."""
    pytest.importorskip("pandas")

    inputs = _inputs_for_solve(horizon_hours=24)
    inputs.feedin_price = 0.082
    inputs.feedin_price_night = 0.102
    inputs.night_start_hour = 22
    inputs.night_end_hour = 6

    reihe = sched.HAConfig(inputs).feedin_price(inputs.start)

    werte = {stamp.hour: preis for stamp, preis in reihe.items()}
    assert werte[23] == pytest.approx(0.102)
    assert werte[3] == pytest.approx(0.102)
    assert werte[12] == pytest.approx(0.082)


def test_gleiche_tarife_bleiben_skalar():
    """Kein Umweg über eine Zeitreihe, wenn Tag und Nacht gleich sind."""
    pytest.importorskip("pandas")
    inputs = _inputs_for_solve(horizon_hours=6)
    inputs.feedin_price_night = inputs.feedin_price
    assert sched.HAConfig(inputs).feedin_price(inputs.start) == pytest.approx(
        inputs.feedin_price
    )


async def test_bezugspreis_direkt_oder_aus_grid_fee():
    # Ohne Angabe: Einspeisung + grid_fee, wie bei Harald
    inputs, _ = await _collect({**BASE_CONFIG, "schedule_feedin_price": 0.082})
    assert inputs.consumption_price == pytest.approx(0.082 + 0.1647)

    # Der alte Gesamtpreis (vor v28) gilt weiter, solange kein Arbeitspreis da ist
    inputs, _ = await _collect(
        {
            **BASE_CONFIG,
            "schedule_feedin_price": 0.082,
            "schedule_consumption_price": 0.22,
        }
    )
    assert inputs.consumption_price == pytest.approx(0.22)
    assert inputs.consumption_price_snap is None


# Die bundesweiten kWh-Abgaben (Elektrizitätsabgabe + Erneuerbaren-
# Förderbeitrag) in €/kWh brutto, Stand 2026 — sie hängen an keinem
# Netzbereich und stecken seit 2.1.1-dev15 in jeder Netzgebühr.
ABGABEN_BRUTTO = (0.1 + 0.62) * 1.2 / 100


async def test_bezugspreis_aus_arbeitspreis_und_netzgebuehr():
    """Seit v28: Bezugspreis = Arbeitspreis + Netzgebühr; der Haken für die
    zeitvariablen Sätze senkt allein das Netznutzungsentgelt."""
    basis = {
        **BASE_CONFIG,
        "schedule_energy_price": 0.19,
        "schedule_netzbereich": "manual",
        "schedule_network_fee": 0.06,
    }

    inputs, _ = await _collect(basis)
    assert inputs.consumption_price == pytest.approx(0.25 + ABGABEN_BRUTTO)
    assert inputs.consumption_price_snap is None

    inputs, _ = await _collect({**basis, "schedule_snap_enabled": True})
    assert inputs.consumption_price == pytest.approx(0.25 + ABGABEN_BRUTTO)
    # Der SNAP senkt nur das Netznutzungsentgelt, nicht die Abgaben
    assert inputs.consumption_price_snap == pytest.approx(
        0.25 - 0.06 * 0.20 + ABGABEN_BRUTTO
    )
    # Handeingabe kennt keinen WiNAP — er steht nur in der Verordnung.
    assert inputs.consumption_price_winap is None

    # Haken ohne Netzgebühr: nichts zu rabattieren — kein SNAP-Preis, sonst
    # trüge das Modell eine Reihe, die nichts unterscheidet.
    inputs, _ = await _collect(
        {**basis, "schedule_network_fee": 0, "schedule_snap_enabled": True}
    )
    assert inputs.consumption_price == pytest.approx(0.19)
    assert inputs.consumption_price_snap is None

    # Arbeitspreis schlägt den Altschlüssel; ein leerer Arbeitspreis (0)
    # lässt den Altschlüssel gelten.
    inputs, _ = await _collect({**basis, "schedule_consumption_price": 0.30})
    assert inputs.consumption_price == pytest.approx(0.25 + ABGABEN_BRUTTO)
    inputs, _ = await _collect(
        {**BASE_CONFIG, "schedule_energy_price": 0, "schedule_consumption_price": 0.30}
    )
    assert inputs.consumption_price == pytest.approx(0.30)


async def test_netzgebuehr_kommt_aus_dem_netzbereich():
    """Mit gewähltem Netzbereich holt der Fahrplan die Netzgebühr aus der
    Verordnung — brutto, denn die Verordnung nennt Nettowerte."""
    from custom_components.eeg_energy_optimizer import netzentgelt

    netz_oo = netzentgelt.SNAPSHOT.tarife["oberoesterreich"]
    basis = {
        **BASE_CONFIG,
        "schedule_energy_price": 0.19,
        "schedule_netzbereich": "oberoesterreich",
    }

    inputs, _ = await _collect(basis)
    assert inputs.consumption_price == pytest.approx(
        0.19 + (netz_oo.ap + netz_oo.verlust) * 1.2 / 100 + ABGABEN_BRUTTO
    )
    assert inputs.consumption_price_snap is None

    inputs, _ = await _collect({**basis, "schedule_snap_enabled": True})
    assert inputs.consumption_price_snap == pytest.approx(
        0.19 + (netz_oo.snap + netz_oo.verlust) * 1.2 / 100 + ABGABEN_BRUTTO
    )


async def test_winap_wirkt_sobald_die_verordnung_ihn_kennt():
    """Der Winter-Nieder-Arbeitspreis kommt aus der Tabelle, nicht aus der
    Konfiguration — steht dort eine WiNAP-Spalte, rechnet der Fahrplan damit."""
    from custom_components.eeg_energy_optimizer import netzentgelt

    class _Provider:
        tabelle = netzentgelt.Tariftabelle(
            stand="2027-01-01",
            quelle="SNE-T-V § 9 (RIS NOR9)",
            url=None,
            tarife={"wien": netzentgelt.Netztarif(5.30, 4.24, 4.24)},
        )

    config = {
        **BASE_CONFIG,
        "schedule_energy_price": 0.19,
        "schedule_netzbereich": "wien",
        "schedule_snap_enabled": True,
    }
    hass = _hass_with(config)
    hass.data[sched.DOMAIN]["entry1"]["netzentgelt"] = _Provider()

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, _ = await sched.async_collect_inputs(hass, "entry1")

    # Die Attrappe kennt kein Netzverlustentgelt — dafür gilt dann der
    # Schnappschuss (Wien: 0,700 ct netto), die Abgaben kommen dazu.
    fest = (0.700 * 1.2 / 100) + ABGABEN_BRUTTO
    assert inputs.consumption_price == pytest.approx(0.19 + 5.30 * 1.2 / 100 + fest)
    assert inputs.consumption_price_snap == pytest.approx(
        0.19 + 4.24 * 1.2 / 100 + fest
    )
    assert inputs.consumption_price_winap == pytest.approx(
        0.19 + 4.24 * 1.2 / 100 + fest
    )


def test_bezugspreis_gesamt_liest_beide_schreibweisen():
    from custom_components.eeg_energy_optimizer.netzentgelt import netzgebuehr_fuer

    assert sched.bezugspreis_gesamt({}) is None
    assert sched.bezugspreis_gesamt({"schedule_consumption_price": "0.22"}) == pytest.approx(0.22)
    netz = netzgebuehr_fuer(
        {"schedule_netzbereich": "manual", "schedule_network_fee": "0.06"}
    )
    assert sched.bezugspreis_gesamt(
        {"schedule_energy_price": 0.19}, netz
    ) == pytest.approx(0.25 + ABGABEN_BRUTTO)
    # Ohne Netzgebühr zählt nur der Arbeitspreis
    assert sched.bezugspreis_gesamt({"schedule_energy_price": 0.19}) == pytest.approx(0.19)
    # Unsinn im Feld ist „nicht gesetzt", nicht ein Absturz
    assert sched.bezugspreis_gesamt({"schedule_energy_price": "abc"}) is None


async def test_standardverguetung_nachtsatz_wird_gelesen():
    """Der Nachtsatz der Standardvergütung wirkt bei Quelle „Fester Wert".

    Seit 1.5.42 bietet das Panel ihn wieder an — mancher Einspeisevertrag
    vergütet nachts anders, auch ganz ohne Gemeinschaft. Das Nachtfenster
    bestimmt, wann er gilt.
    """
    inputs, _ = await _collect(
        {
            **BASE_CONFIG,
            "schedule_feedin_price": 0.082,
            "schedule_feedin_price_night": 0.102,
            "schedule_night_start": "21:30",
            "schedule_night_end": "05:00",
        }
    )
    assert inputs.feedin_price == pytest.approx(0.082)
    assert inputs.feedin_price_night == pytest.approx(0.102)
    assert inputs.night_start_hour == 21
    assert inputs.night_end_hour == 5


def test_nachttarif_verschiebt_energie_in_die_nacht():
    """Der Nachtbonus muss im Fahrplan tatsächlich ankommen."""
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    def nacht_export(nachtpreis):
        inputs = _inputs_for_solve()
        inputs.feedin_price = 0.082
        inputs.feedin_price_night = nachtpreis
        inputs.consumption_price = 0.247
        slots = sched.solve(inputs)["slots"]
        return sum(
            s["grid_p"]
            for s in slots
            if s["grid_p"] > 0
            and sched._ist_im_nachtfenster(datetime.fromisoformat(s["t"]).hour, 22, 6)
        ) * 0.25

    ohne = nacht_export(0.082)
    mit = nacht_export(0.102)
    assert mit > ohne + 1.0, f"Nachtbonus wirkt nicht: {ohne:.1f} -> {mit:.1f} kWh"


async def test_leere_zahlenfelder_fallen_auf_defaults_zurueck():
    """Das Panel schickt für ein leeres Zahlenfeld eine 0."""
    inputs, problem = await _collect(
        {
            **BASE_CONFIG,
            "schedule_time_res_min": 0,    # wird ignoriert, Auflösung ist fix
            "schedule_horizon_hours": 0,   # wird ignoriert, Horizont ist fix
            "schedule_feedin_price_night": 0,
            "schedule_consumption_price": 0,
            "schedule_feedin_price": 0,
            "discharge_power_kw": 0,
        }
    )

    assert problem is None
    assert inputs.time_res_s == 900               # nicht 0
    assert len(inputs.timestamps) > 24            # Horizont nicht leer
    assert inputs.feedin_price_night is None      # kein Nachttarif
    assert inputs.consumption_price == pytest.approx(0.082 + 0.1647)
    # Tagestarif 0 wäre einspeisefeindlich, Leistungsgrenze 0 legte die
    # Batterie still — beide fallen auf den Default zurück.
    assert inputs.feedin_price == pytest.approx(0.082)
    assert inputs.battery_power_limit_kw == pytest.approx(5.0)


async def test_defaults_bringen_einen_tarif_und_das_nachtfenster():
    """Ohne jede Preis-Konfiguration gelten 8,2 ct rund um die Uhr, 22-06 Uhr."""
    inputs, problem = await _collect(BASE_CONFIG)

    assert problem is None
    assert inputs.feedin_price == pytest.approx(0.082)
    assert inputs.feedin_price_night is None
    # Vorgabe des Nachtfensters seit 1.5.54: 20:00-06:00 (Nutzerentscheid,
    # deckt die Abendspitze der Gemeinschaften mit ab).
    assert inputs.night_start_hour == 20
    assert inputs.night_end_hour == 6
    assert inputs.consumption_price == pytest.approx(0.2467)


# ---------------------------------------------------------------------------
# Erster Stützpunkt: Messwerte statt Prognose
# ---------------------------------------------------------------------------


async def test_erster_stuetzpunkt_nutzt_messwerte():
    """PV und Hauslast des ersten Punkts kommen aus der Messung — für die
    nächsten Minuten ist die aktuelle Messung der beste Schätzer, und nur der
    erste Slot wird gefahren."""
    hass = _hass_with(BASE_CONFIG)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
        patch.object(sched, "compute_pv_now_kw", return_value=2.345),
        patch.object(sched, "compute_house_load_kw", return_value=0.789),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.production_kw[0] == pytest.approx(2.345)
    assert inputs.consumption_kw[0] == pytest.approx(0.789)
    # Die späteren Stützpunkte bleiben Prognose (Profil: 400 W überall)
    assert inputs.consumption_kw[1] == pytest.approx(0.4)
    # 05:07 → nächster Stützpunkt 05:30, vor Sonnenaufgang also 0
    assert inputs.production_kw[1] == pytest.approx(0.0)


async def test_erster_stuetzpunkt_ueberschreibt_auch_den_worst_case():
    """Mit Solcast-p10 muss auch min_production[0] die Messung übernehmen —
    zum Messzeitpunkt gibt es keine Prognoseunsicherheit."""
    hass = _hass_with(BASE_CONFIG)
    hass.states.async_all.return_value = [_solcast_state(NOW, SOLCAST_TAG)]

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(sched, "compute_pv_now_kw", return_value=1.5),
        patch.object(sched, "compute_house_load_kw", return_value=None),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.production_kw[0] == pytest.approx(1.5)
    assert inputs.min_production_kw[0] == pytest.approx(1.5)
    # p10 der Folge-Stützpunkte bleibt aus der Prognose (05:30 → 0.05)
    assert inputs.min_production_kw[1] == pytest.approx(0.05)


async def test_nicht_lesbare_messwerte_lassen_die_prognose_stehen():
    """Fail-open: ohne Messwert rechnet der Fahrplan wie bisher mit der
    Prognose — er darf nicht an fehlenden Power-Sensoren scheitern."""
    hass = _hass_with(BASE_CONFIG)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
        patch.object(sched, "compute_pv_now_kw", return_value=None),
        patch.object(sched, "compute_house_load_kw", return_value=None),
    ):
        inputs, problem = await sched.async_collect_inputs(hass, "entry1")

    assert problem is None
    assert inputs.consumption_kw[0] == pytest.approx(0.4)   # Profilwert
    assert inputs.production_kw[0] == pytest.approx(0.0)    # Prognose 05:07


# ---------------------------------------------------------------------------
# slot_for: gemeinsamer Slot-Lookup für Sensoren und Executor
# ---------------------------------------------------------------------------


def _slots_ab(start: datetime, minuten: int = 15, anzahl: int = 4) -> list[dict]:
    return [
        {"t": (start + timedelta(minutes=i * minuten)).isoformat(), "nr": i}
        for i in range(anzahl)
    ]


def test_slot_for_nimmt_den_laufenden_slot():
    slots = _slots_ab(NOW.replace(minute=0))
    # 05:07 liegt im Slot 05:00 (Slot 0), 05:31 im Slot 05:30 (Slot 2)
    assert sched.slot_for(slots, NOW)["nr"] == 0
    assert sched.slot_for(slots, NOW.replace(minute=31))["nr"] == 2
    # Nach dem letzten Slot-Start bleibt der letzte Slot der laufende
    assert sched.slot_for(slots, NOW + timedelta(hours=3))["nr"] == 3


def test_slot_for_vor_dem_ersten_slot_gibt_none():
    slots = _slots_ab(NOW.replace(minute=30))
    assert sched.slot_for(slots, NOW) is None


def test_slot_for_uebersteht_kaputte_und_leere_slots():
    assert sched.slot_for(None, NOW) is None
    assert sched.slot_for([], NOW) is None
    slots = [{"kein_t": True}, {"t": "Unsinn"}, {"t": NOW.isoformat(), "nr": 99}]
    assert sched.slot_for(slots, NOW)["nr"] == 99


async def test_start_liegt_auf_dem_slot_raster():
    """Der erste Stützpunkt muss auf dem Raster liegen, auf das opt() resampled.

    Bis 2.1.1-dev35 begann der Fahrplan auf der laufenden Minute, damit der
    Ladestand "jetzt" gilt. Wirksam wurde das nie: ``opt()`` resampled auf
    ``time_res``, und pandas 2.3 (der Stand im HA-Container) verwirft dabei
    einen Stützpunkt neben dem Raster. Der erste Slot — genau der, den die
    Steuerung fährt — bekam seinen Verbrauch dann aus dem Profil statt aus
    der Messung, in 14 von 15 Läufen.
    """
    krumm = NOW.replace(minute=7, second=41, microsecond=500)

    with (
        patch.object(sched, "_now_local", return_value=krumm),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        inputs, _ = await sched.async_collect_inputs(_hass_with(BASE_CONFIG), "entry1")

    assert inputs.start.minute % (inputs.time_res_s // 60) == 0
    assert inputs.start == krumm.replace(minute=0, second=0, microsecond=0)
    assert inputs.timestamps[0] == inputs.start


def test_messwert_erreicht_den_gefahrenen_slot():
    """Die Messung des ersten Stützpunkts muss im ersten Plan-Slot ankommen.

    Der Gegentest zum Raster: Er prüft nicht die Uhrzeit, sondern die
    Wirkung — und er ist von der pandas-Version unabhängig, weil ein
    Stützpunkt auf dem Raster in jeder Version erhalten bleibt.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    start = NOW.replace(minute=0, second=0, microsecond=0)
    stamps = sched._grid_timestamps(start, hours=12)
    verbrauch = sched._consumption_from_profile(_profile_coordinator(600), stamps)
    verbrauch[0] = 9.1          # gemessene Hauslast, weit über dem Profil
    inputs = dataclasses.replace(
        _inputs_for_solve(),
        start=start,
        timestamps=stamps,
        consumption_kw=verbrauch,
        production_kw=sched._production_from_wh(_wh_hours(start, 14), stamps),
    )

    result = sched.solve(inputs)

    erster = result["slots"][0]
    assert erster["t"] == start.isoformat()
    assert erster["consumption"] == pytest.approx(9.1)


# ---------------------------------------------------------------------------
# EEG-Preisfunktion im Zusammenspiel mit dem Fahrplan
# ---------------------------------------------------------------------------


def _bonus_fuer_stunden(inputs, stunden, hoehe):
    """Aufschlag nur in den genannten Ortsstunden — wie es die Bedarfsprognose
    einer Gemeinschaft erzeugt (dort ist der Bedarf konzentriert)."""
    return [hoehe if stamp.hour in stunden else 0.0 for stamp in inputs.timestamps]


def test_feedin_price_addiert_den_eeg_aufschlag():
    pytest.importorskip("pandas")
    inputs = _inputs_for_solve(horizon_hours=6)
    bonus = _bonus_fuer_stunden(inputs, {7}, 0.03)
    config = sched.HAConfig(dataclasses.replace(inputs, eeg_bonus=bonus))

    reihe = config.feedin_price(inputs.start)

    # Ohne Bedarf der Basistarif, in der Bedarfsstunde plus Aufschlag
    assert reihe.min() == pytest.approx(inputs.feedin_price)
    assert reihe.max() == pytest.approx(inputs.feedin_price + 0.03)
    treffer = [v for stamp, v in reihe.items() if stamp.hour == 7]
    assert treffer and all(v == pytest.approx(inputs.feedin_price + 0.03) for v in treffer)


def test_feedin_price_bleibt_ohne_aufschlag_ein_skalar():
    """Kein Nachttarif, keine Gemeinschaft: dann bleibt es ein einziger Wert —
    das erspart opt() eine Zeitreihe."""
    inputs = _inputs_for_solve(horizon_hours=6)
    config = sched.HAConfig(dataclasses.replace(inputs, eeg_bonus=[0.0] * len(inputs.timestamps)))

    assert config.feedin_price(inputs.start) == pytest.approx(inputs.feedin_price)


def test_feedin_price_wird_unter_dem_bezugspreis_gedeckelt():
    """Über dem Bezugspreis kauft das LP Strom, um ihn teurer zu verkaufen
    (gemessen: 5,49 kW Kauf gegen 9,40 kW Verkauf bei 0,60 kW Hauslast)."""
    pytest.importorskip("pandas")
    inputs = _inputs_for_solve(horizon_hours=6)
    # Aufschlag absichtlich absurd hoch — so wirkt eine Fehlkonfiguration.
    bonus = _bonus_fuer_stunden(inputs, {7}, 0.5)
    config = sched.HAConfig(dataclasses.replace(inputs, eeg_bonus=bonus))

    reihe = config.feedin_price(inputs.start)

    assert reihe.max() < inputs.consumption_price
    assert reihe.max() == pytest.approx(
        inputs.consumption_price - sched.eeg_price.DECKEL_ABSTAND
    )


def test_aufschlag_verschiebt_die_einspeisung_in_die_bedarfsstunden():
    """Der eigentliche Zweck: mit Aufschlag landet mehr Einspeisung dort, wo
    die Gemeinschaft Bedarf hat — und der Gesamtexport bleibt praktisch gleich.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_for_solve(horizon_hours=36)
    bedarfsstunden = {18, 19, 20}

    def export_in_bedarfsstunden(bonus):
        ergebnis = sched.solve(dataclasses.replace(inputs, eeg_bonus=bonus))
        gesamt = sum(max(0.0, s["grid_p"]) for s in ergebnis["slots"])
        gezielt = sum(
            max(0.0, s["grid_p"])
            for s in ergebnis["slots"]
            if int(s["t"][11:13]) in bedarfsstunden
        )
        return gesamt, gezielt

    ohne_gesamt, ohne_gezielt = export_in_bedarfsstunden(None)
    mit_gesamt, mit_gezielt = export_in_bedarfsstunden(
        _bonus_fuer_stunden(inputs, bedarfsstunden, 0.02)
    )

    assert mit_gezielt > ohne_gezielt * 1.5, (
        f"Aufschlag wirkt nicht: {ohne_gezielt:.2f} -> {mit_gezielt:.2f} kW"
    )
    # Umverteilung, nicht Verzicht: der Gesamtexport darf kaum sinken.
    assert mit_gesamt > ohne_gesamt * 0.97


# ---------------------------------------------------------------------------
# Basistarif von der Strombörse (Spot)
# ---------------------------------------------------------------------------


class _FakeSpot:
    def __init__(self, werte):
        self._werte = werte

    def reihe_fuer(self, stamps):
        if self._werte is None:
            return None, 0
        return [self._werte] * len(stamps), 3


async def _collect_spot(config, spot):
    hass = _hass_with(config)
    hass.data[sched.DOMAIN]["entry1"]["spot"] = spot
    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
    ):
        return await sched.async_collect_inputs(hass, "entry1")


async def test_spotquelle_liefert_preisreihe_mit_abschlag():
    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "spot_feedin_fee": 0.015,
        },
        _FakeSpot(0.09),
    )
    assert inputs.feedin_price_series is not None
    assert all(p == pytest.approx(0.075) for p in inputs.feedin_price_series)
    assert inputs.feedin_series_extrapolated == 3
    # Kein Nachtsatz bei Spot; der Skalar trägt das Reihenmittel.
    assert inputs.feedin_price_night is None
    assert inputs.feedin_price == pytest.approx(0.075)


async def test_spotquelle_ohne_daten_faellt_auf_handeingabe_zurueck():
    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "schedule_feedin_price": 0.082,
        },
        _FakeSpot(None),
    )
    assert inputs.feedin_price_series is None
    assert inputs.feedin_price == pytest.approx(0.082)


def test_negative_spotpreise_verhindern_die_einspeisung():
    """Bei echt negativem Preis speist der Fahrplan nicht ein."""
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_for_solve()
    inputs.consumption_price = 0.247
    # Erste sechs Stunden negativ, danach ordentlich vergütet.
    inputs.feedin_price_series = [
        -0.02 if i < 6 else 0.09 for i in range(len(inputs.timestamps))
    ]
    slots = sched.solve(inputs)["slots"]
    negativ = [s for s in slots if s["feedin_price"] is not None and s["feedin_price"] < 0]
    assert negativ, "kein Slot mit negativem Preis im Fahrplan"
    assert all(s["grid_p"] <= 0.001 for s in negativ), (
        "der Fahrplan speist trotz negativem Börsenpreis ein"
    )

# ---------------------------------------------------------------------------
# Zeitumstellung
# ---------------------------------------------------------------------------


def _wien():
    from zoneinfo import ZoneInfo

    return ZoneInfo("Europe/Vienna")


def test_zeitraster_ueberlebt_die_fruehjahrs_umstellung():
    """Wanduhr-Arithmetik erzeugte an der Umstellung doppelte Zeitpunkte.

    Ortszeit + timedelta rechnet den Offset nicht mit: 02:00 (CET, die
    Stunde gibt es nicht) und 03:00 (CEST) sind derselbe UTC-Zeitpunkt. Die
    doppelten Labels ließen ``resample()`` in ``opt()`` abbrechen — zwei
    Tage lang (Horizont 48 h) gar kein Fahrplan, danach Failsafe.
    """
    start = datetime(2027, 3, 27, 21, 0, tzinfo=_wien())
    stamps = sched._grid_timestamps(start, hours=48)

    epochen = [s.timestamp() for s in stamps]
    assert len(set(epochen)) == len(epochen), "doppelte Zeitpunkte im Raster"
    assert epochen == sorted(epochen), "Raster nicht monoton"
    # Die Umstellungsnacht ist wirklich enthalten und überspringt 02:00–03:00.
    stunden = {s.astimezone(_wien()).strftime("%d.%m %H:%M") for s in stamps}
    assert "28.03 01:30" in stunden
    assert "28.03 02:00" not in stunden and "28.03 02:30" not in stunden
    assert "28.03 03:00" in stunden


def test_zeitraster_ueberlebt_die_herbst_umstellung():
    """Im Herbst gab es keinen Absturz, aber einen 90-Minuten-Sprung: die
    doppelte Stunde fehlte als Stützpunkt, ``opt()`` lieferte 197 statt 193
    Slots. Über die Epoche geschritten liegt zwischen allen Punkten genau
    ein Schritt."""
    start = datetime(2026, 10, 24, 22, 0, tzinfo=_wien())
    stamps = sched._grid_timestamps(start, hours=48)

    abstaende = {
        round(b.timestamp() - a.timestamp())
        for a, b in zip(stamps[1:], stamps[2:])
    }
    assert abstaende == {sched.GRID_STEP_MIN * 60}, f"Sprünge im Raster: {abstaende}"
    # Die doppelte Stunde kommt zweimal vor — als zwei echte Zeitpunkte.
    zweimal = [s for s in stamps if s.strftime("%d.%m %H:%M") == "25.10 02:00"]
    assert len(zweimal) == 2
    assert zweimal[0].utcoffset() != zweimal[1].utcoffset()


def test_solve_rechnet_ueber_die_umstellung_hinweg():
    """Der ganze Weg: an der Frühjahrs-Umstellung muss ein Plan entstehen."""
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    start = datetime(2027, 3, 27, 21, 0, tzinfo=_wien())
    stamps = sched._grid_timestamps(start, hours=36)
    inputs = dataclasses.replace(
        _inputs_for_solve(),
        start=start,
        timestamps=stamps,
        consumption_kw=sched._consumption_from_profile(
            _profile_coordinator(600), stamps),
        production_kw=sched._production_from_wh(_wh_hours(start, 40), stamps),
        min_production_kw=None,
    )

    result = sched.solve(inputs)

    assert result["slots"], "an der Zeitumstellung entstand kein Fahrplan"


async def test_spotquelle_prozentabschlag_geht_vom_betrag_ab():
    """aWATTar SUNNY Spot 60min: 19 % auf |Preis| — aus 9 ct werden 7,29 ct,
    ein negativer Preis wird negativer (die Einspeisung kostet dann mehr)."""
    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "spot_feedin_fee": 0,
            "spot_feedin_fee_pct": 19,
        },
        _FakeSpot(0.09),
    )
    assert all(p == pytest.approx(0.0729) for p in inputs.feedin_price_series)
    assert inputs.feedin_price == pytest.approx(0.0729)

    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "spot_feedin_fee_pct": 19,
        },
        _FakeSpot(-0.02),
    )
    assert all(p == pytest.approx(-0.0238) for p in inputs.feedin_price_series)


async def test_spotquelle_cent_und_prozentabschlag_wirken_zusammen():
    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "spot_feedin_fee": 0.01,
            "spot_feedin_fee_pct": 10,
        },
        _FakeSpot(0.10),
    )
    assert all(p == pytest.approx(0.08) for p in inputs.feedin_price_series)


async def test_spotquelle_unsinniger_prozentabschlag_zaehlt_als_null():
    inputs, _ = await _collect_spot(
        {
            **BASE_CONFIG,
            "schedule_feedin_source": "spot",
            "spot_feedin_fee": 0,
            "spot_feedin_fee_pct": "abc",
        },
        _FakeSpot(0.09),
    )
    assert all(p == pytest.approx(0.09) for p in inputs.feedin_price_series)


# ---------------------------------------------------------------------------
# Notstrom-Reserve: sie darf keinen Stromkauf erzwingen
# ---------------------------------------------------------------------------

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _inputs_ansfelden() -> sched.ScheduleInputs:
    """Echte Prognosereihen der Anlage Ansfelden vom 21.09.2026.

    Synthetische Profile taugen für diesen Fall nicht: Die Reserve kippte
    dort an einer Differenz von 37 W zwischen Worst-Case-PV und Hauslast in
    einem einzigen Slot. Solche Grenzlagen entstehen nur in echten Reihen,
    deshalb liegen sie als Fixture bei.
    """
    daten = json.loads((FIXTURES / "fahrplan_ansfelden_2026-09-21.json").read_text())
    start = datetime.fromisoformat(daten["start"])
    stunden = len(daten["consumption_kw"])
    return sched.ScheduleInputs(
        start=start,
        time_res_s=900,
        timestamps=[start + timedelta(hours=i) for i in range(stunden)],
        consumption_kw=daten["consumption_kw"],
        production_kw=daten["production_kw"],
        min_production_kw=None,
        worst_case_factor=daten["worst_case_factor"],
        battery_free_kwh=daten["battery_capacity_kwh"] * (1 - daten["soc_pct"] / 100.0),
        battery_capacity_kwh=daten["battery_capacity_kwh"],
        battery_power_limit_kw=daten["battery_power_limit_kw"],
        soc_pct=daten["soc_pct"],
        ac_limit_kw=daten["ac_limit_kw"],
        feedin_limit_kw=daten["feedin_limit_kw"],
        feedin_price=daten["feedin_price"],
        feedin_price_night=None,
        night_start_hour=20,
        night_end_hour=6,
        consumption_price=daten["consumption_price"],
        battery_cost=daten["battery_cost"],
        min_soc_pct=daten["min_soc_pct"],
        max_soc_pct=daten["max_soc_pct"],
        forecast_source="solcast_solar",
    )


def _netzbezug_kwh(slots: list[dict], stunden: int = 24) -> float:
    ende = stunden * 4
    return sum(max(-s["grid_p"], 0.0) for s in slots[:ende]) * 0.25


def _schritt_gestuft(bilanz_kw: float, kapazitaet_kwh: float) -> float:
    """Batterieleistung zu einem DC-Überschuss (+) oder -Fehlbetrag (−).

    Haralds Verluste im LP: bis 0,1 C frei, bis 0,2 C ``battery_resistance``
    der Leistung darüber, oberhalb das Doppelte (``dc_p`` in opt_highs.py).
    Bewusst NICHT über die Umkehrfunktionen aus schedule.py oder
    opt_highs.py, sondern per Bisektion über die Verlustfunktion selbst —
    sonst prüfte der Test die Formel mit sich selbst (chamo/README.md § 2c).
    """
    r = sched.BATTERIE_WIDERSTAND  # DC-seitig; HAConfig gibt dem Modell r · η (AC-seitig)
    stufe = kapazitaet_kwh / 10.0

    def verluste(p):
        return r * min(max(p - stufe, 0.0), stufe) + 2 * r * max(p - 2 * stufe, 0.0)

    ziel = abs(bilanz_kw)
    vorzeichen = 1.0 if bilanz_kw > 0 else -1.0
    unten, oben = 0.0, 2.0 * ziel + 1.0
    for _ in range(200):
        mitte = (unten + oben) / 2
        wert = mitte + vorzeichen * verluste(mitte)
        if wert < ziel:
            unten = mitte
        else:
            oben = mitte
    return vorzeichen * (unten + oben) / 2


def test_reserve_verlangt_nie_mehr_als_ohne_netzbezug_erreichbar():
    """Die Reserve darf nur aus Überschuss wachsen, nie aus dem Bestand.

    Die Schranke in ``opt_highs.py`` deckelte die Reserve auf "Inhalt +
    gesamte PV" — die PV zählte ungeteilt, obwohl das Haus von derselben
    Energie lebt, und ein voller Speicher verliert den Rest ohnehin ins
    Netz. Dadurch ließ sie Forderungen durch, die nur mit ZUKAUF zu halten
    waren: am 21.09.2026 verlangte sie 4,14 kWh für den nächsten Morgen,
    ohne Netzbezug erreichbar waren 0,87 kWh.

    Der Test rechnet die erreichbare Füllung unabhängig nach — Batterie
    zuerst, Rest aus dem Netz, begrenzt bei leer und bei voll — und prüft
    sie gegen die Forderung, die im Plan steht (``battery_ub``). Bewusst
    die EIGENSCHAFT und keine Zahl: ein anderer Prognosepfad verschiebt die
    Werte, die Aussage bleibt.

    ``battery_ub`` begrenzt den Stand am ENDE des Slots (``battery_free[i]``
    in opt_highs.py), also gilt der Vergleich nach dem Schritt des Slots.
    Bis 2.1.38 rechnete die Schranke mit dem Stand am Beginn — eine
    Forderung in Höhe dieses Standes verbot dann jede Entladung im Slot,
    und das Haus kaufte seine Last zu (chamo/README.md § 2b).
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_ansfelden()
    plan = sched.solve(inputs)
    slots = plan["slots"]

    boden = inputs.battery_capacity_kwh * inputs.min_soc_pct / 100.0
    deckel = inputs.battery_capacity_kwh * inputs.max_soc_pct / 100.0
    kapazitaet = deckel - boden
    stand = kapazitaet - inputs.battery_free_kwh

    # Der letzte Slot trägt Haralds Endziel (chamo/README.md § 4), bemessen
    # „PV-erreichbar, Haus aus dem Netz“ — keine Reserve-Forderung.
    for slot in slots[:-1]:
        bilanz = slot["PV"] - slot["consumption"] / sched.HAConfig.ac_efficiency
        schritt = _schritt_gestuft(bilanz, kapazitaet) * 0.25
        schritt = min(schritt, inputs.battery_power_limit_kw * 0.25)
        stand = min(kapazitaet, max(0.0, stand + schritt))
        gefordert = kapazitaet - slot["battery_ub"]
        assert gefordert <= stand + 0.01, (
            f"{slot['t']}: Reserve verlangt {gefordert:.2f} kWh, ohne Netzbezug "
            f"erreichbar sind {stand:.2f} kWh"
        )


def test_fahrplan_kauft_nicht_mehr_als_der_standardbetrieb():
    """Gegenprobe am Ergebnis, mit echten Reihen.

    Vor der Korrektur kaufte der Fahrplan an diesem Tag 5,43 kWh gegen
    2,31 kWh im Standardbetrieb und fror den Ladestand bei 30,2 % ein —
    0,51 EUR schlechter als das Gerät ohne Optimierung. Ein Fahrplan, der
    mehr zukauft als die Anlage von selbst, ist immer ein Fehler.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_ansfelden()
    plan = sched.solve(inputs)
    referenz = sched.simuliere_standardbetrieb(
        plan["slots"], inputs, ziel_soc_pct=plan["slots"][-1]["soc"]
    )

    assert _netzbezug_kwh(plan["slots"]) <= _netzbezug_kwh(referenz) + 0.1
    # Und der Speicher wird auch wirklich genutzt, statt auf Vorrat zu liegen.
    assert min(s["soc"] for s in plan["slots"][:96]) <= inputs.min_soc_pct + 1.0


def test_reserve_bleibt_wirksam():
    """Die Korrektur senkt die Reserve, sie schaltet sie nicht ab.

    Ohne diesen Test wäre "kein Zukauf" auch dadurch zu erreichen, dass die
    Reserve gar nichts mehr verlangt. Sie soll aber weiterhin Überschuss in
    den Speicher zwingen, statt ihn zu verkaufen — an denselben Reihen
    bindet sie in mehr als zehn Slots.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_ansfelden()
    slots = sched.solve(inputs)["slots"]
    kapazitaet = inputs.battery_capacity_kwh * (
        inputs.max_soc_pct - inputs.min_soc_pct
    ) / 100.0

    bindend = sum(
        1
        for s in slots
        if abs(s["battery"] - s["battery_ub"]) < 1e-6 and s["battery_ub"] < kapazitaet - 0.01
    )
    assert bindend > 10, f"Reserve wirkt nur noch in {bindend} Slots"


# ---------------------------------------------------------------------------
# Sicherheitspuffer auf die Prognose
# ---------------------------------------------------------------------------
#
# Opt-in, Vorgabe 0: Der Fahrplan rechnet auf Wunsch mit mehr Verbrauch und
# weniger Sonne, als die Prognose hergibt — er lädt dann eher und entlädt
# zurückhaltender. Ein Aufschlag ist kein besserer Schätzer, deshalb tut er
# ohne ausdrückliche Einstellung nichts.


def test_puffer_ist_ohne_einstellung_wirkungslos():
    assert sched._sicherheitspuffer_pct({}) == 0.0
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": ""}) == 0.0
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": None}) == 0.0
    verbrauch, erzeugung, minimum = sched._puffer_anwenden(
        0.0, [1.0, 2.0], [3.0, 4.0], [2.0, 3.0]
    )
    assert (verbrauch, erzeugung, minimum) == ([1.0, 2.0], [3.0, 4.0], [2.0, 3.0])


def test_puffer_wird_auf_null_bis_fuenfzig_geklemmt():
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": -5}) == 0.0
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": 80}) == 50.0
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": 12}) == 12.0
    # Ein Tippfehler darf den Fahrplan nicht verziehen.
    assert sched._sicherheitspuffer_pct({"schedule_sicherheitspuffer_pct": "viel"}) == 0.0


def test_puffer_hebt_verbrauch_und_senkt_erzeugung():
    verbrauch, erzeugung, minimum = sched._puffer_anwenden(
        10.0, [1.0, 2.0], [4.0, 6.0], [3.0, 5.0]
    )
    assert verbrauch == [1.1, 2.2]
    assert erzeugung == [3.6, 5.4]
    # Der p10-Pfad sinkt mit, sonst läge die Untergrenze der Erzeugung
    # über ihrem Erwartungswert.
    assert minimum == [2.7, 4.5]


def test_puffer_laesst_fehlenden_p10_pfad_in_ruhe():
    _, _, minimum = sched._puffer_anwenden(20.0, [1.0], [2.0], None)
    assert minimum is None


async def test_puffer_verschont_den_gemessenen_ersten_stuetzpunkt():
    """Der laufende Slot ist der einzige, über den es nichts zu mutmaßen
    gibt — ein Sicherheitsaufschlag auf eine Messung wäre keine Vorsicht,
    sondern ein Fehler."""
    config = dict(BASE_CONFIG, schedule_sicherheitspuffer_pct=25)
    hass = _hass_with(config)

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
        patch.object(sched, "compute_pv_now_kw", return_value=3.0),
        patch.object(sched, "compute_house_load_kw", return_value=0.8),
    ):
        mit_puffer, problem = await sched.async_collect_inputs(hass, "entry1")
    assert problem is None

    with (
        patch.object(sched, "_now_local", return_value=NOW),
        patch.object(
            sched, "_async_solar_forecast_wh", AsyncMock(return_value=_wh_hours(NOW))
        ),
        patch.object(sched, "compute_pv_now_kw", return_value=3.0),
        patch.object(sched, "compute_house_load_kw", return_value=0.8),
    ):
        ohne_puffer, _ = await sched.async_collect_inputs(
            _hass_with(dict(BASE_CONFIG)), "entry1"
        )

    # Erster Stützpunkt: unverändert die Messung, in beiden Läufen.
    assert mit_puffer.consumption_kw[0] == pytest.approx(0.8)
    assert mit_puffer.production_kw[0] == pytest.approx(3.0)
    assert ohne_puffer.consumption_kw[0] == pytest.approx(0.8)

    # Alle weiteren Punkte tragen den Puffer.
    for i in range(1, len(mit_puffer.consumption_kw)):
        assert mit_puffer.consumption_kw[i] == pytest.approx(
            round(ohne_puffer.consumption_kw[i] * 1.25, 4)
        ), i
    for i in range(1, len(mit_puffer.production_kw)):
        assert mit_puffer.production_kw[i] == pytest.approx(
            round(ohne_puffer.production_kw[i] * 0.75, 4)
        ), i


# ---------------------------------------------------------------------------
# Notstrom-Reserve: sie darf keinen Fahrplan verhindern
# ---------------------------------------------------------------------------


def _inputs_viel_pv_wenig_ladeleistung(
    start_h: int = 12, soc: float = 15.0, pv_peak: float = 10.0, nachtlast: float = 3.0
) -> sched.ScheduleInputs:
    """Die Konstellation, an der die Reserve Unerfüllbares verlangt.

    Nachgebaut nach der Anlage Ansfelden (22.09.2026): 16,5 kWp PV, aber die
    Batterie hängt am kleineren der beiden Wechselrichter und nimmt nur
    ~4 kW auf. Mittags eilt der aus der Energiebilanz gerechnete Füllstand
    dem wirklichen um das Dreifache davon, und die Reserve fordert einen
    Ladestand, den die Batterie bis dahin nicht erreichen kann.
    """
    stunden = 49
    consumption, production = [], []
    for i in range(stunden):
        h = (start_h + i) % 24
        consumption.append(nachtlast if (18 <= h or h < 6) else 0.6)
        production.append(
            round(pv_peak * max(0.0, math.sin(math.pi * (h - 6) / 13)) ** 1.3, 3)
            if 6 <= h <= 19
            else 0.0
        )
    start = datetime(2026, 9, 22, start_h, 0)
    kapazitaet = 16.6
    return sched.ScheduleInputs(
        start=start,
        time_res_s=900,
        timestamps=[start + timedelta(hours=i) for i in range(stunden)],
        consumption_kw=consumption,
        production_kw=production,
        min_production_kw=None,
        worst_case_factor=0.6,
        battery_free_kwh=kapazitaet * (1 - soc / 100.0),
        battery_capacity_kwh=kapazitaet,
        battery_power_limit_kw=5.0,
        soc_pct=soc,
        ac_limit_kw=16.5,
        feedin_limit_kw=16.0,
        feedin_price=0.039,
        feedin_price_night=None,
        night_start_hour=20,
        night_end_hour=6,
        consumption_price=0.21046,
        battery_cost=0.01,
        min_soc_pct=10.0,
        max_soc_pct=100.0,
        forecast_source="solcast_solar",
    )


def test_viel_pv_wenig_ladeleistung_ergibt_einen_plan():
    """Die Konstellation, die zwei Tage lang gar keinen Fahrplan ergab.

    Die Anlage stand am 21. und 22.09.2026 stundenlang ungesteuert da: kein
    Plan, nach 15 Minuten Failsafe, und das bei jedem Lauf aufs Neue — der
    Solver meldete ``infeasible``, weil die Reserve einen Ladestand verlangte,
    den die Batterie mit ihrer Ladeleistung nicht rechtzeitig erreicht. Seit
    der Deckel in ``opt_highs.py`` die Ladeleistung kennt, löst dieselbe
    Konstellation mit dem vollen Vorschaufenster.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    plan = sched.solve(_inputs_viel_pv_wenig_ladeleistung())
    assert plan["slots"], "kein Fahrplan"


def test_reserve_verlangt_nie_mehr_als_die_ladeleistung_schafft():
    """Die Eigenschaft hinter dem Ausfall, unabhängig nachgerechnet.

    Der Deckel prüfte nur die Energiebilanz: Er nahm an, jede überschüssige
    Kilowattstunde lande sofort im Speicher. Bei 16,5 kWp PV und einer
    Batterie, die 4 kW aufnimmt, eilte der gedachte Füllstand dem wirklichen
    um das Dreifache davon — und die Reserve forderte einen Ladestand, den
    die Batterie nicht rechtzeitig erreichen kann. Für 13:45 verlangte sie
    14,94 kWh, erreichbar waren 9,58 kWh.

    Bewusst die EIGENSCHAFT und keine Zahl: Der Test rechnet den erreichbaren
    Stand mit Leistungsgrenze nach und hält ihn gegen die Forderung im Plan.
    """
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")

    inputs = _inputs_viel_pv_wenig_ladeleistung()
    slots = sched.solve(inputs)["slots"]

    boden = inputs.battery_capacity_kwh * inputs.min_soc_pct / 100.0
    deckel = inputs.battery_capacity_kwh * inputs.max_soc_pct / 100.0
    kapazitaet = deckel - boden
    max_schritt = inputs.battery_power_limit_kw * 0.25
    stand = kapazitaet - inputs.battery_free_kwh

    # Stand am Ende des Slots — das begrenzt battery_ub (chamo/README.md § 2b).
    # Der letzte Slot trägt Haralds Endziel (chamo/README.md § 4), bemessen
    # „PV-erreichbar, Haus aus dem Netz“ — keine Reserve-Forderung.
    for slot in slots[:-1]:
        bilanz = slot["PV"] - slot["consumption"] / sched.HAConfig.ac_efficiency
        schritt = _schritt_gestuft(bilanz, kapazitaet) * 0.25
        stand = min(kapazitaet, max(0.0, stand + min(schritt, max_schritt)))
        gefordert = kapazitaet - slot["battery_ub"]
        assert gefordert <= stand + 0.01, (
            f"{slot['t']}: Reserve verlangt {gefordert:.2f} kWh, mit "
            f"{inputs.battery_power_limit_kw:.1f} kW erreichbar sind "
            f"{stand:.2f} kWh"
        )
