"""Grenzfälle der Steuerung (schedule_executor.py).

Ergänzt test_schedule_executor.py, test_spitzenkappung_executor.py und
test_halten_netzforderung.py um die Ränder: Zeitpunkte genau auf der
Slotgrenze, Schwellen genau auf dem Wert (>= gegen >), kaputte Slotwerte,
die genaue Folge der Schreibbremse und die Reihenfolge Deckel-Aufheben →
Netzladung. Die Fakes und Helfer kommen aus diesen Dateien; was dort schon
geprüft ist, wird hier nicht wiederholt.

Nagelt das heutige Verhalten fest. Die zwei Befunde, die hier zuerst als
``xfail`` standen (NaN in battery_p bzw. soc), sind behoben und gewöhnliche
Tests.
"""

import math
from datetime import timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from custom_components.eeg_energy_optimizer import schedule_executor as sx
from custom_components.eeg_energy_optimizer.const import MODE_AUS, MODE_EIN
from custom_components.eeg_energy_optimizer.schedule_executor import (
    _voll_ab,
    plan_action,
)

from . import test_halten_netzforderung as hm
from . import test_spitzenkappung_executor as sk
from .test_schedule_executor import (
    CFG_LIMIT,
    NOW,
    _make_executor,
    _messwerte,
    _slot,
    _state,
)


def _netzslot(offset_min=0, battery_p=-3.0, netzladung=2.5, soc=60.0, grund=None):
    slot = _slot(offset_min, battery_p=battery_p, grid_p=-2.6, soc=soc)
    slot["netzladung"] = netzladung
    slot["PV"] = 0.5
    if grund:
        slot["grund"] = grund
    return slot


# ---------------------------------------------------------------------------
# plan_action: Slotgrenzen
# ---------------------------------------------------------------------------


def _zwei_slots():
    return {"slots": [
        _slot(0, battery_p=-2.0, grid_p=0.5),               # 19:00 Ladelimit
        _slot(15, battery_p=2.6, grid_p=2.0, soc=38.0),     # 19:15 Entladung
    ]}


@pytest.mark.parametrize("versatz, erwartet", [
    (timedelta(minutes=15) - timedelta(microseconds=1), "charge_limit"),
    (timedelta(minutes=15), "discharge"),                    # genau auf :15
    (timedelta(minutes=15, microseconds=1), "discharge"),
])
def test_slotgrenze_genau_auf_der_viertelstunde(versatz, erwartet):
    """Der Slot beginnt MIT seiner Startzeit (<=): um 19:15:00 läuft schon
    der 19:15-Slot, eine Mikrosekunde davor noch der vorige."""
    assert plan_action(_zwei_slots(), NOW + versatz).kind == erwartet


def test_slotgrenze_ueber_zeitzonen_hinweg():
    """Slots in UTC, ``now`` in Ortszeit: verglichen wird der Zeitpunkt,
    nicht die Uhrzeit-Ziffern."""
    utc = {"slots": [
        {**s, "t": (NOW + timedelta(minutes=m)).astimezone(timezone.utc).isoformat()}
        for s, m in zip(_zwei_slots()["slots"], (0, 15))
    ]}
    assert plan_action(utc, NOW + timedelta(minutes=15)).kind == "discharge"
    assert plan_action(utc, NOW + timedelta(minutes=14, seconds=59)).kind == "charge_limit"


def test_slot_mit_kaputtem_zeitstempel_wird_uebersprungen():
    slots = [
        _slot(0, battery_p=-2.0, grid_p=0.5),
        {**_slot(5, battery_p=2.6, grid_p=2.0), "t": "kaputt"},
        {**_slot(10, battery_p=2.6, grid_p=2.0), "t": None},
    ]
    action = plan_action({"slots": slots}, NOW + timedelta(minutes=12))
    assert action.kind == "charge_limit"
    assert action.slot_t == slots[0]["t"]


def test_ergebnis_ohne_brauchbare_slotliste():
    assert plan_action({}, NOW) is None
    assert plan_action({"slots": None}, NOW) is None
    assert plan_action({"available": True}, NOW) is None


# ---------------------------------------------------------------------------
# plan_action: None-, NaN- und Textwerte im Slot
# ---------------------------------------------------------------------------


def test_none_werte_zaehlen_als_null():
    """``battery_p``/``grid_p`` None heißt 0 (``or 0.0``): kein Laden, keine
    Einspeisung — mit Platz in der Batterie und ohne PV-Spalte bleibt es
    beim Ladelimit 0, wie bei einem Altplan."""
    slot = {**_slot(0), "battery_p": None, "grid_p": None}
    action = plan_action({"slots": [slot]}, NOW)
    assert action.kind == "charge_limit"
    assert action.power_kw == 0.0


def test_textwert_in_der_leistung_heisst_kein_slot():
    slot = {**_slot(0), "battery_p": "abc"}
    assert plan_action({"slots": [slot]}, NOW) is None
    slot = {**_slot(0, battery_p=-2.0), "grid_p": "abc"}
    assert plan_action({"slots": [slot]}, NOW) is None


def test_nan_in_der_batterieleistung_heisst_kein_slot():
    slot = {**_slot(0, grid_p=1.0), "battery_p": math.nan, "PV": 3.0}
    assert plan_action({"slots": [slot]}, NOW) is None


def test_nan_in_der_einspeisung_beim_laden_gibt_frei():
    """grid_p NaN ist nie „> 0,05“ — der Ladeslot gilt als „lädt alles“."""
    slot = {**_slot(0, battery_p=-2.0), "grid_p": math.nan}
    action = plan_action({"slots": [slot]}, NOW)
    assert action.kind == "release"
    assert action.reason == sx.RELEASE_GRUND_ALLES_LADEN


def test_nan_in_der_netzladung_ist_keine_netzladung():
    slot = _netzslot(netzladung=math.nan)
    assert plan_action({"slots": [slot]}, NOW).kind != "grid_charge"
    slot = _netzslot(netzladung="viel")
    assert plan_action({"slots": [slot]}, NOW).kind != "grid_charge"


def test_nan_pv_bleibt_beim_ladelimit():
    """PV NaN ist nicht „≤ Verbrauch“ — kein Release wegen fehlenden
    Überschusses, es bleibt beim Ladelimit 0."""
    slot = {**_slot(0, battery_p=0.0, grid_p=0.0), "PV": math.nan}
    assert plan_action({"slots": [slot]}, NOW).kind == "charge_limit"


async def test_nan_ziel_soc_schreibt_nicht_dauernd(mock_hass, mock_inverter):
    ex = _make_executor(mock_hass, mock_inverter)
    plan = _state({**_slot(0, battery_p=2.6, grid_p=2.0), "soc": math.nan})
    with _messwerte(haus=0.8):
        for i in range(3):
            await ex.async_guard_cycle(plan, MODE_EIN, now=NOW + timedelta(seconds=30 * i))
    assert mock_inverter.async_set_discharge.call_count == 1
    ziel = mock_inverter.async_set_discharge.call_args.kwargs["target_soc"]
    assert ziel is None or math.isfinite(ziel)


def test_entladung_ohne_soc_hat_kein_ziel():
    slot = {**_slot(0, battery_p=2.6, grid_p=2.0), "soc": None}
    action = plan_action({"slots": [slot]}, NOW)
    assert action.kind == "discharge"
    assert action.target_soc is None


@pytest.mark.parametrize("deckel, schwelle", [
    (150.0, 99.0),     # unplausibel hoch → auf 100 begrenzt
    ("abc", 99.0),     # unlesbar → ohne Deckel
    (0, 99.0),         # 0 gilt wie fehlend (``or 100``)
    (None, 99.0),
    (-5.0, -1.0),      # negativ → 0, Schwelle 1 Punkt darunter
])
def test_voll_ab_bei_seltsamen_deckeln(deckel, schwelle):
    assert _voll_ab({"max_soc_pct": deckel}) == pytest.approx(schwelle)


# ---------------------------------------------------------------------------
# plan_action: Schwellen von _laedt_alles, _ohne_ueberschuss und Netzladung
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("grid_p, erwartet", [
    (0.05, "release"),          # genau die Rauschschwelle: noch „lädt alles“
    (0.0501, "charge_limit"),
])
def test_alles_laden_an_der_exportschwelle(grid_p, erwartet):
    action = plan_action({"slots": [_slot(0, battery_p=-2.0, grid_p=grid_p)]}, NOW)
    assert action.kind == erwartet


def test_alles_laden_mit_deckel_genau_100():
    action = plan_action(
        {"max_soc_pct": 100.0, "slots": [_slot(0, battery_p=-2.0, grid_p=0.0)]}, NOW
    )
    assert action.kind == "release"
    action = plan_action(
        {"max_soc_pct": 99.9, "slots": [_slot(0, battery_p=-2.0, grid_p=0.0)]}, NOW
    )
    assert action.kind == "charge_limit"


@pytest.mark.parametrize("pv, verbrauch, erwartet", [
    (0.6, 0.6, "release"),          # PV == Verbrauch: kein Überschuss (<=)
    (0.61, 0.6, "charge_limit"),
    (0.0, None, "release"),         # Verbrauch fehlt → 0, PV 0 ≤ 0
])
def test_ohne_ueberschuss_an_der_grenze(pv, verbrauch, erwartet):
    slot = {**_slot(0, battery_p=0.0, grid_p=0.0), "PV": pv, "consumption": verbrauch}
    action = plan_action({"slots": [slot]}, NOW)
    assert action.kind == erwartet
    if erwartet == "release":
        assert action.reason == sx.RELEASE_GRUND_KEIN_UEBERSCHUSS


@pytest.mark.parametrize("netzladung, erwartet", [
    (0.1, "grid_charge"),           # genau die Schwelle zählt (>=)
    (0.0999, "release"),            # darunter: Laden ohne Export → lädt alles
])
def test_netzladung_an_der_schwelle(netzladung, erwartet):
    assert plan_action({"slots": [_netzslot(netzladung=netzladung)]}, NOW).kind == erwartet


def test_netzladung_ohne_geplantes_laden_ist_keine():
    """Die Spalte allein reicht nicht — der Slot muss auch laden."""
    for battery_p in (0.0, 1e-4, 1.0):
        slot = _netzslot(battery_p=battery_p, netzladung=2.0)
        assert plan_action({"slots": [slot]}, NOW).kind != "grid_charge", battery_p


# ---------------------------------------------------------------------------
# plan_action: Grund (reason) je Absicht
# ---------------------------------------------------------------------------

GRUND = "Netzladung für die Mindestladung (80 % um 16:00)"


def test_grund_reist_mit_netzladung_und_entladung():
    assert plan_action({"slots": [_netzslot(grund=GRUND)]}, NOW).reason == GRUND
    entladen = {**_slot(0, battery_p=2.6, grid_p=2.0), "grund": GRUND}
    action = plan_action({"slots": [entladen]}, NOW)
    assert (action.kind, action.reason) == ("discharge", GRUND)


def test_freigaben_behalten_ihren_eigenen_grund():
    """Eine Freigabe trägt nie den Plangrund — aus ihrem Grund wird der
    Statustext. Die Freigabe für die Hausentladung hat gar keinen."""
    haus = {**_slot(0, battery_p=0.5, grid_p=-0.1), "grund": GRUND}
    assert plan_action({"slots": [haus]}, NOW).reason is None
    alles = {**_slot(0, battery_p=-2.0, grid_p=0.0), "grund": GRUND}
    assert plan_action({"slots": [alles]}, NOW).reason == sx.RELEASE_GRUND_ALLES_LADEN
    nacht = {**_slot(0, battery_p=0.0, grid_p=0.0), "PV": 0.0, "grund": GRUND}
    assert plan_action({"slots": [nacht]}, NOW).reason == sx.RELEASE_GRUND_KEIN_UEBERSCHUSS


async def test_grund_steht_im_status_des_executors(mock_hass, mock_inverter):
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(
            _state({**_slot(0, battery_p=2.6, grid_p=2.0, soc=43.0), "grund": GRUND}),
            MODE_EIN, now=NOW,
        )
    assert ex.status()["plan_action"]["reason"] == GRUND


async def test_ohne_zwangsentladung_bleibt_die_netzladung(mock_hass, mock_inverter):
    """``supports_forced_discharge = False`` betrifft nur die Entladung."""
    mock_inverter.supports_forced_discharge = False
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.6, pv=0.5):
        await ex.async_guard_cycle(_state(_netzslot()), MODE_EIN, now=NOW)
    mock_inverter.async_set_grid_charge.assert_awaited_once_with(3.0, target_soc=60.0)


async def test_ohne_zwangsentladung_kein_neustart_durch_guard3(mock_hass, mock_inverter):
    """Ohne Befehl gibt es nichts, was Guard 3 prüfen könnte — auch über
    viele Läufe mit null Batterieleistung kein Stopp."""
    mock_inverter.supports_forced_discharge = False
    ex = _make_executor(mock_hass, mock_inverter)
    plan = _state(_slot(0, battery_p=2.6, grid_p=2.0, soc=43.0))
    for _ in range(sx.GUARD_WIRKUNG_RUNS + 2):
        with _messwerte(export=0.0, haus=0.8, pv=0.0, batt=0.0):
            await ex.async_guard_cycle(plan, MODE_EIN, now=NOW)
    mock_inverter.async_set_discharge.assert_not_called()
    assert mock_inverter.async_stop_forcible.call_count == 1   # die eine Freigabe
    assert ex._wirkung_runs == 0


# ---------------------------------------------------------------------------
# Guard 1: Schwellen der Einspeisegrenze, Obergrenze
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("export, geschrieben, text", [
    (3.9, 2.5, "angehoben"),          # genau Grenze − 0,1: klebt (>=)
    (3.89, 2.0, "totes Band"),
    (3.7, 2.0, "totes Band"),         # genau Grenze − 0,3: noch totes Band
    (3.69, 2.0, "Planwert"),          # darunter: Rücknahme, hier schon am Plan
])
async def test_guard1_an_den_baendern(mock_hass, mock_inverter, export, geschrieben, text):
    mock_inverter.async_get_charge_limit_kw.return_value = 2.0
    ex = _make_executor(mock_hass, mock_inverter, dict(CFG_LIMIT))
    with _messwerte(export=export):
        await ex.async_guard_cycle(_state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW)
    mock_inverter.async_set_charge_limit.assert_called_once_with(pytest.approx(geschrieben))
    assert text in ex.last_status


async def test_guard1_bleibt_am_maximum_ohne_neu_zu_schreiben(mock_hass, mock_inverter):
    mock_inverter.async_get_charge_limit_kw.return_value = 3.0
    mock_inverter.get_charge_limit_max_kw.return_value = 3.0
    ex = _make_executor(mock_hass, mock_inverter, dict(CFG_LIMIT))
    for i in range(4):
        with _messwerte(export=3.95):
            await ex.async_guard_cycle(
                _state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW + timedelta(seconds=30 * i)
            )
    mock_inverter.async_set_charge_limit.assert_called_once_with(3.0)
    assert ex._ladelimit_am_maximum is True


async def test_guard1_mit_grenze_null_ist_aus(mock_hass, mock_inverter):
    cfg = {**CFG_LIMIT, "grid_export_limit_kw": 0.0}
    ex = _make_executor(mock_hass, mock_inverter, cfg)
    with _messwerte(export=0.0):
        await ex.async_guard_cycle(_state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW)
    mock_inverter.async_set_charge_limit.assert_called_once_with(2.0)
    mock_inverter.async_get_charge_limit_kw.assert_not_called()


# ---------------------------------------------------------------------------
# Guard 2: Wirkungsgrad und Mindestbedarf
# ---------------------------------------------------------------------------


async def test_guard2_teilt_durch_den_wirkungsgrad(mock_hass, mock_inverter):
    """Batterie-Treiber: (Plan 2,0 + Haus 0,7 − PV 0) / 0,9 = 3,0 kW."""
    ex = _make_executor(mock_hass, mock_inverter)
    with patch.object(sx, "GUARD_DISCHARGE_EFFICIENCY", 0.9), _messwerte(haus=0.7, pv=0.0):
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=2.6, grid_p=2.0, soc=43.0)), MODE_EIN, now=NOW
        )
    mock_inverter.async_set_discharge.assert_called_once_with(
        pytest.approx(3.0), target_soc=43.0
    )


@pytest.mark.parametrize("cap, erwartet", [
    (None, 2.0),     # Batterie reicht: der Plan-Export, unabhängig vom Wirkungsgrad
    (2.5, 1.55),     # Bedarf 3,0 > 2,5: Export sinkt um 0,5 · 0,9
])
async def test_guard2_netz_sollwert_mit_wirkungsgrad(mock_hass, mock_inverter, cap, erwartet):
    mock_inverter.discharge_is_grid_setpoint = True
    mock_inverter.get_max_discharge_power_kw.return_value = cap
    ex = _make_executor(mock_hass, mock_inverter, {"discharge_power_kw": 0.0})
    with patch.object(sx, "GUARD_DISCHARGE_EFFICIENCY", 0.9), _messwerte(haus=0.7, pv=0.0):
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=2.6, grid_p=2.0, soc=43.0)), MODE_EIN, now=NOW
        )
    mock_inverter.async_set_discharge.assert_called_once_with(
        pytest.approx(erwartet), target_soc=43.0
    )


@pytest.mark.parametrize("grid_p, entladen", [(0.05, True), (0.049, False)])
async def test_guard2_mindestbedarf(mock_hass, mock_inverter, grid_p, entladen):
    """Bedarf genau 0,05 kW wird noch befohlen (``<`` gibt frei)."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.0, pv=0.0):
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=0.5, grid_p=grid_p, soc=43.0)), MODE_EIN, now=NOW
        )
    assert mock_inverter.async_set_discharge.called is entladen
    assert mock_inverter.async_stop_forcible.called is not entladen


# ---------------------------------------------------------------------------
# Not-Aus
# ---------------------------------------------------------------------------

_ENTLADEN = (
    _slot(0, battery_p=2.6, grid_p=2.0, soc=43.0),
    _slot(15, battery_p=2.6, grid_p=2.0, soc=38.0),
)


async def _entladung_mit_bezug(ex, exporte):
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(_state(*_ENTLADEN), MODE_EIN, now=NOW)
    for i, export in enumerate(exporte, start=1):
        with _messwerte(export=export, haus=0.8):
            await ex.async_guard_cycle(
                _state(*_ENTLADEN), MODE_EIN, now=NOW + timedelta(seconds=30 * i)
            )


async def test_notaus_genau_ein_kilowatt_zaehlt_nicht(mock_hass, mock_inverter):
    ex = _make_executor(mock_hass, mock_inverter)
    await _entladung_mit_bezug(ex, [-1.0] * 6)
    mock_inverter.async_stop_forcible.assert_not_called()
    assert ex._emergency_runs == 0


async def test_notaus_knapp_ueber_einem_kilowatt_zaehlt(mock_hass, mock_inverter):
    ex = _make_executor(mock_hass, mock_inverter)
    await _entladung_mit_bezug(ex, [-1.01, -1.01])
    assert ex._emergency_runs == 2
    mock_inverter.async_stop_forcible.assert_not_called()
    await _entladung_mit_bezug(ex, [-1.01])
    # der erneute Start zählt nichts (Export None), der eine Lauf danach 1
    assert ex._emergency_runs == 1


async def test_notaus_fehlender_messwert_setzt_zurueck(mock_hass, mock_inverter):
    """Ein unlesbarer Netzsensor ist fail-open: der Zähler beginnt neu."""
    ex = _make_executor(mock_hass, mock_inverter)
    await _entladung_mit_bezug(ex, [-1.5, -1.5, None, -1.5, -1.5])
    mock_inverter.async_stop_forcible.assert_not_called()
    assert ex._emergency_runs == 2


async def test_notaus_greift_nicht_bei_netzladung(mock_hass, mock_inverter):
    """Netzladung kauft absichtlich — 5 kW Bezug sind dort kein Notfall."""
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    for i in range(sx.GUARD_EMERGENCY_IMPORT_RUNS + 3):
        with _messwerte(export=-5.0, haus=0.6, pv=0.5):
            await ex.async_guard_cycle(
                _state(_netzslot()), MODE_EIN, now=NOW + timedelta(seconds=30 * i)
            )
    mock_inverter.async_stop_forcible.assert_not_called()
    assert ex._emergency_runs == 0


async def test_notaus_sperre_haelt_bis_zum_letzten_lauf_im_slot(mock_hass, mock_inverter):
    """Kurz vor dem Slotende (19:14:59) ist die Sperre noch aktiv."""
    ex = _make_executor(mock_hass, mock_inverter)
    await _entladung_mit_bezug(ex, [-1.5] * 3)
    assert mock_inverter.async_stop_forcible.call_count == 1
    knapp = NOW + timedelta(minutes=14, seconds=59)
    with _messwerte(export=0.0, haus=0.8):
        await ex.async_guard_cycle(_state(*_ENTLADEN, last_run=knapp), MODE_EIN, now=knapp)
    assert mock_inverter.async_set_discharge.call_count == 1
    assert "gesperrt" in ex.last_status


# ---------------------------------------------------------------------------
# Guard 3: Schwellen, Ziel-SOC, Neuversuche
# ---------------------------------------------------------------------------


def _entlade_plan(grid_p=2.0, soc=43.0, offset=0, last_run=NOW):
    return _state(_slot(offset, battery_p=2.6, grid_p=grid_p, soc=soc), last_run=last_run)


async def _laeufe(ex, n, batt, plan=None, now=NOW, haus=0.4):
    for _ in range(n):
        with _messwerte(export=0.1, haus=haus, pv=0.0, batt=batt):
            await ex.async_guard_cycle(plan or _entlade_plan(), MODE_EIN, now=now)


async def test_guard3_genau_die_haelfte_ist_erfuellt(mock_hass, mock_inverter):
    """Soll 2,4 kW, Ist 1,2 kW: der Anteil reißt nicht (>=)."""
    ex = _make_executor(mock_hass, mock_inverter)
    await _laeufe(ex, 1, batt=None)
    assert ex._written_discharge_kw == pytest.approx(2.4)
    await _laeufe(ex, sx.GUARD_WIRKUNG_RUNS + 2, batt=-1.2)
    assert ex._wirkung_runs == 0
    mock_inverter.async_stop_forcible.assert_not_called()


@pytest.mark.parametrize("grid_p, zaehlt", [
    (0.25, False),    # Soll ≤ 0,3 kW: unprüfbar, Guard 3 ruht
    (0.35, True),     # Soll 0,35 kW, Ist 0: beide Schwellen gerissen
])
async def test_guard3_kleiner_sollwert(mock_hass, mock_inverter, grid_p, zaehlt):
    ex = _make_executor(mock_hass, mock_inverter)
    plan = _entlade_plan(grid_p=grid_p)
    await _laeufe(ex, 1, batt=None, plan=plan, haus=0.0)
    assert ex._written_discharge_kw == pytest.approx(grid_p)
    await _laeufe(ex, 3, batt=0.0, plan=plan, haus=0.0)
    assert ex._wirkung_runs == (3 if zaehlt else 0)


@pytest.mark.parametrize("soc, zaehlt", [(44.0, False), (44.1, True)])
async def test_guard3_ziel_soc_mit_einem_punkt_abstand(mock_hass, mock_inverter, soc, zaehlt):
    """Ziel 43 %: bis 44,0 % gilt der Befehl als erfüllt, darüber zählt er."""
    ex = _make_executor(mock_hass, mock_inverter)
    await _laeufe(ex, 1, batt=None)
    with patch.object(ex, "_batterie_soc_pct", return_value=soc):
        await _laeufe(ex, sx.GUARD_WIRKUNG_RUNS, batt=-0.1)
    assert mock_inverter.async_stop_forcible.call_count == (1 if zaehlt else 0)


async def test_guard3_slotwechsel_gibt_die_neuversuche_wieder_frei(mock_hass, mock_inverter):
    """Nach dem Aufgeben im einen Slot darf der nächste wieder neu aufsetzen."""
    ex = _make_executor(mock_hass, mock_inverter)
    await _laeufe(ex, 1, batt=None)
    await _laeufe(ex, (sx.GUARD_WIRKUNG_MAX_NEUVERSUCHE + 2) * sx.GUARD_WIRKUNG_RUNS, batt=-0.3)
    assert ex._wirkung_wirkungslos is True
    stopps = mock_inverter.async_stop_forcible.call_count
    assert stopps == sx.GUARD_WIRKUNG_MAX_NEUVERSUCHE

    spaeter = NOW + timedelta(minutes=15)
    plan = _entlade_plan(offset=15, last_run=spaeter)
    await _laeufe(ex, 1, batt=-0.3, plan=plan, now=spaeter)
    assert ex._wirkung_wirkungslos is False
    assert ex._wirkung_neuversuche == 0
    await _laeufe(ex, sx.GUARD_WIRKUNG_RUNS, batt=-0.3, plan=plan, now=spaeter)
    assert mock_inverter.async_stop_forcible.call_count == stopps + 1


# ---------------------------------------------------------------------------
# Failsafe und Planfrische
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("alter, frisch", [
    (timedelta(minutes=14, seconds=59), True),
    (timedelta(minutes=15), False),          # genau 15 min: schon zu alt
])
async def test_failsafe_an_der_15_minuten_grenze(mock_hass, mock_inverter, alter, frisch):
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte():
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=-2.0), last_run=NOW - alter), MODE_EIN, now=NOW
        )
    assert mock_inverter.async_set_charge_limit.called is frisch
    assert mock_inverter.async_stop_forcible.called is not frisch
    if not frisch:
        assert "Failsafe" in ex.last_status


async def test_frischer_plan_der_erst_spaeter_beginnt_loest_failsafe_aus(
    mock_hass, mock_inverter
):
    """Ein verfügbarer, frischer Plan ohne laufenden Slot zählt sofort als
    „überfällig“ (``available`` im Zustand) — keine Gnadenfrist wie beim
    fehlenden Plan, sondern gleich die Freigabe."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte():
        await ex.async_guard_cycle(_state(_slot(30, battery_p=-2.0)), MODE_EIN, now=NOW)
    mock_inverter.async_stop_forcible.assert_called_once()
    assert "Failsafe" in ex.last_status


@pytest.mark.parametrize("last_run", [None, "gestern"])
async def test_plan_ohne_lesbaren_zeitstempel_gilt_als_frisch(
    mock_hass, mock_inverter, last_run
):
    ex = _make_executor(mock_hass, mock_inverter)
    plan = _state(_slot(0, battery_p=-2.0))
    plan["last_run"] = last_run
    with _messwerte():
        await ex.async_guard_cycle(plan, MODE_EIN, now=NOW)
    mock_inverter.async_set_charge_limit.assert_called_once_with(2.0)


# ---------------------------------------------------------------------------
# Totbänder an der Grenze
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("soc2, schreibt", [(43.99, False), (44.0, True)])
async def test_ziel_soc_totband_genau_ein_punkt(mock_hass, mock_inverter, soc2, schreibt):
    """1,0 Punkte Abstand schreiben schon (``<`` im Totband)."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entlade_plan(soc=43.0), MODE_EIN, now=NOW)
        await ex.async_guard_cycle(
            _entlade_plan(soc=soc2), MODE_EIN, now=NOW + timedelta(seconds=30)
        )
    assert mock_inverter.async_set_discharge.call_count == (2 if schreibt else 1)


@pytest.mark.parametrize("ladung, schreibt", [(2.19, False), (2.21, True)])
async def test_ladelimit_totband_knapp(mock_hass, mock_inverter, ladung, schreibt):
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte():
        await ex.async_guard_cycle(_state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW)
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=-ladung)), MODE_EIN, now=NOW + timedelta(seconds=30)
        )
    assert mock_inverter.async_set_charge_limit.call_count == (2 if schreibt else 1)


async def test_netzladung_totband(mock_hass, mock_inverter):
    """Netzladung: 0,15 kW und 0,5 Punkte bleiben, 1 Punkt schreibt."""
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.6, pv=0.5):
        await ex.async_guard_cycle(_state(_netzslot()), MODE_EIN, now=NOW)
        await ex.async_guard_cycle(
            _state(_netzslot(battery_p=-3.15, soc=60.5)), MODE_EIN,
            now=NOW + timedelta(seconds=30),
        )
        assert mock_inverter.async_set_grid_charge.await_count == 1
        await ex.async_guard_cycle(
            _state(_netzslot(soc=61.0)), MODE_EIN, now=NOW + timedelta(seconds=60)
        )
    assert mock_inverter.async_set_grid_charge.await_count == 2
    assert mock_inverter.async_set_grid_charge.await_args.kwargs["target_soc"] == 61.0


# ---------------------------------------------------------------------------
# Schreibbremse: genaue Folge, Schlüssel = Absicht
# ---------------------------------------------------------------------------


async def test_bremse_verdoppelt_bis_zehn_laeufe(mock_hass, mock_inverter):
    """Dauerhaft abgelehnt: Versuche in Lauf 1, 3, 6, 11, 20, 31, 42 —
    Abstände 1, 2, 4, 8, dann 10 (gedeckelt)."""
    mock_inverter.async_set_charge_limit.return_value = False
    ex = _make_executor(mock_hass, mock_inverter)
    versuche = []
    with _messwerte():
        for lauf in range(1, 43):
            vorher = mock_inverter.async_set_charge_limit.call_count
            await ex.async_guard_cycle(_state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW)
            if mock_inverter.async_set_charge_limit.call_count > vorher:
                versuche.append(lauf)
    assert versuche == [1, 3, 6, 11, 20, 31, 42]
    assert ex.write_failures == len(versuche)


async def test_bremse_gilt_nur_fuer_die_gescheiterte_absicht(mock_hass, mock_inverter):
    """Ladelimit scheitert dreimal; eine Entladung wird sofort versucht und
    beginnt ihre eigene Bremse bei 1 — und danach ist das Ladelimit nicht
    mehr gebremst, weil zuletzt die Entladung scheiterte."""
    mock_inverter.async_set_charge_limit.return_value = False
    mock_inverter.async_set_discharge.return_value = False
    ex = _make_executor(mock_hass, mock_inverter)
    laden = _state(_slot(0, battery_p=-2.0))
    with _messwerte(haus=0.4):
        for _ in range(3):   # Versuch, Pause, Versuch → wartet jetzt 2 Läufe
            await ex.async_guard_cycle(laden, MODE_EIN, now=NOW)
        assert mock_inverter.async_set_charge_limit.call_count == 2
        assert ex._write_retry_wait == 2

        await ex.async_guard_cycle(_entlade_plan(), MODE_EIN, now=NOW)
        assert mock_inverter.async_set_discharge.call_count == 1
        assert (ex._write_fail_kind, ex._write_fail_runs, ex._write_retry_wait) == (
            "discharge", 1, 1
        )

        await ex.async_guard_cycle(laden, MODE_EIN, now=NOW)
    assert mock_inverter.async_set_charge_limit.call_count == 3


# ---------------------------------------------------------------------------
# Modus Aus / Pause
# ---------------------------------------------------------------------------


async def test_pause_beendet_die_netzladung_genau_einmal(mock_hass, mock_inverter):
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    bis = NOW + timedelta(hours=1)
    with _messwerte(haus=0.6, pv=0.5):
        await ex.async_guard_cycle(_state(_netzslot()), MODE_EIN, now=NOW)
        for i in range(1, 4):
            await ex.async_guard_cycle(
                _state(_netzslot()), MODE_EIN, now=NOW + timedelta(seconds=30 * i),
                pause_bis=bis,
            )
    mock_inverter.async_stop_forcible.assert_awaited_once()
    mock_inverter.async_set_grid_charge.assert_awaited_once()
    assert ex._active_kind == "release"
    assert ex._written_grid_charge_kw is None
    assert "Pause bis 20:00" in ex.last_status


async def test_zurueck_auf_ein_schreibt_sofort_neu(mock_hass, mock_inverter):
    """Aus vergisst alle geschriebenen Werte — zurück auf Ein wird der
    gleiche Slot sofort wieder befohlen, kein Totband dazwischen."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entlade_plan(), MODE_EIN, now=NOW)
        await ex.async_guard_cycle(_entlade_plan(), MODE_AUS, now=NOW + timedelta(seconds=30))
        assert ex._written_discharge_kw is None
        await ex.async_guard_cycle(_entlade_plan(), MODE_EIN, now=NOW + timedelta(seconds=60))
    assert mock_inverter.async_set_discharge.call_count == 2
    assert mock_inverter.async_stop_forcible.call_count == 1


# ---------------------------------------------------------------------------
# Spitzenkappung: Deckel vor der Netzladung aufheben
# ---------------------------------------------------------------------------


@pytest.fixture
def deckel_inverter(mock_inverter):
    mock_inverter.supports_discharge_limit = True
    mock_inverter.supports_grid_charge = True
    mock_inverter.get_max_discharge_power_kw = MagicMock(return_value=5.0)
    return mock_inverter


def _sk_netzslot():
    return {**sk._slot(battery_p=-3.0, grid_p=-3.6, soc=30.0), "netzladung": 2.5, "PV": 0.0}


async def test_vor_der_netzladung_ist_der_deckel_weg(mock_hass, deckel_inverter):
    """In der Reserve steht Deckel 0; der nächste Slot lädt aus dem Netz:
    erst aufheben, dann laden — und kein Deckel daneben."""
    ex = sk._executor(sk._hass(mock_hass, soc=25.0), deckel_inverter)
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(sk._state(), MODE_EIN, now=sk.NOW)
    assert ex._written_entladedeckel_kw == 0.0

    manager = MagicMock()
    manager.attach_mock(deckel_inverter.async_set_discharge_limit, "deckel")
    manager.attach_mock(deckel_inverter.async_set_grid_charge, "laden")
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(
            sk._state(_sk_netzslot()), MODE_EIN, now=sk.NOW + timedelta(seconds=30)
        )
    assert [c[0] for c in manager.mock_calls] == ["deckel", "laden"]
    assert manager.mock_calls[0] == call.deckel(None)
    assert ex._written_entladedeckel_kw is None
    assert ex.spitzenkappung is None


async def test_nach_der_netzladung_kommt_der_deckel_wieder(mock_hass, deckel_inverter):
    """Endet die Netzladung in der Reserve, stoppt der Executor sie und
    setzt im selben Lauf den Deckel 0 neu."""
    ex = sk._executor(sk._hass(mock_hass, soc=25.0), deckel_inverter)
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(sk._state(_sk_netzslot()), MODE_EIN, now=sk.NOW)
        assert ex._active_kind == "grid_charge"
        await ex.async_guard_cycle(sk._state(), MODE_EIN, now=sk.NOW + timedelta(seconds=30))
    deckel_inverter.async_stop_forcible.assert_awaited_once()
    assert deckel_inverter.async_set_discharge_limit.await_args == call(0.0)
    assert ex._written_entladedeckel_kw == 0.0


async def test_gebremstes_aufheben_haelt_die_netzladung_nicht_auf(mock_hass, deckel_inverter):
    """Wartet die Deckel-Bremse noch, wird der Deckel in diesem Lauf nicht
    angefasst — die Netzladung kommt trotzdem."""
    ex = sk._executor(sk._hass(mock_hass, soc=25.0), deckel_inverter)
    ex._written_entladedeckel_kw = 0.0
    ex._deckel_warten = 2
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(sk._state(_sk_netzslot()), MODE_EIN, now=sk.NOW)
    deckel_inverter.async_set_discharge_limit.assert_not_awaited()
    deckel_inverter.async_set_grid_charge.assert_awaited_once()
    assert ex._deckel_warten == 1


# ---------------------------------------------------------------------------
# Halten (halten_pct): genaue Schwellen
# ---------------------------------------------------------------------------


@pytest.fixture
def halten_inverter(mock_inverter):
    mock_inverter.supports_discharge_limit = True
    mock_inverter.supports_grid_charge = True
    mock_inverter.get_max_discharge_power_kw = MagicMock(return_value=5.0)
    return mock_inverter


@pytest.mark.parametrize("soc, haelt", [(60.5, True), (60.6, False)])
async def test_halten_eintritt_genau_bei_einem_halben_punkt(
    mock_hass, halten_inverter, soc, haelt
):
    ex = hm._executor(hm._hass(mock_hass, soc=soc), halten_inverter)
    with hm._messung():
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW)
    assert (ex._written_entladedeckel_kw == 0.0) is haelt


async def test_halten_austritt_erst_ueber_anderthalb_punkten(mock_hass, halten_inverter):
    hass = hm._hass(mock_hass, soc=60.0)
    ex = hm._executor(hass, halten_inverter)
    with hm._messung():
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW)
        hass.zustand["soc"] = 61.5
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW + timedelta(seconds=30))
        assert ex._written_entladedeckel_kw == 0.0
        assert halten_inverter.async_set_discharge_limit.await_count == 1
        hass.zustand["soc"] = 61.6
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW + timedelta(seconds=60))
    assert halten_inverter.async_set_discharge_limit.await_args == call(None)


async def test_halten_ohne_messung_behaelt_den_zustand(mock_hass, halten_inverter):
    hass = hm._hass(mock_hass, soc=60.0)
    ex = hm._executor(hass, halten_inverter)
    with hm._messung():
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW)
        hass.zustand["soc"] = None
        await ex.async_guard_cycle(hm._state(), MODE_EIN, now=hm.NOW + timedelta(seconds=30))
    assert ex._halten_aktiv is True
    assert halten_inverter.async_set_discharge_limit.await_count == 1


@pytest.mark.parametrize("halten", ["viel", math.nan])
async def test_halten_mit_unlesbarer_forderung_haelt_nicht(mock_hass, halten_inverter, halten):
    ex = hm._executor(hm._hass(mock_hass, soc=40.0), halten_inverter)
    with hm._messung():
        await ex.async_guard_cycle(hm._state(hm._slot(halten=halten)), MODE_EIN, now=hm.NOW)
    halten_inverter.async_set_discharge_limit.assert_not_awaited()
    assert ex._halten_aktiv is False


# ---------------------------------------------------------------------------
# Review 3 (Steuerung): Befunde 11, 13, 14, 15, 16
# ---------------------------------------------------------------------------


def _entladeslot(soc=40.0):
    return _state(_slot(0, battery_p=2.6, grid_p=2.0, soc=soc))


async def test_nach_gescheiterter_freigabe_stoppt_das_ladelimit_zuerst(
    mock_hass, mock_inverter
):
    """Befund 11: Guard 3/Failsafe gaben frei, der Stopp scheiterte —
    ``_active_kind`` None, die Zwangsentladung läuft womöglich weiter. Das
    folgende Ladelimit muss sie erst stoppen, sonst liefe sie unbeobachtet
    (Not-Aus und Guard 3 sähen „charge_limit")."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entladeslot(), MODE_EIN, now=NOW)
    assert ex._active_kind == "discharge"
    mock_inverter.async_stop_forcible.return_value = False
    assert await ex.async_release() is False
    assert ex._active_kind is None and ex._release_pending is True

    mock_inverter.async_stop_forcible.reset_mock(return_value=True)
    mock_inverter.async_stop_forcible.return_value = True
    manager = MagicMock()
    manager.attach_mock(mock_inverter.async_stop_forcible, "stopp")
    manager.attach_mock(mock_inverter.async_set_charge_limit, "limit")
    with _messwerte():
        await ex.async_guard_cycle(
            _state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW + timedelta(seconds=30)
        )
    assert [c[0] for c in manager.mock_calls] == ["stopp", "limit"]
    assert ex._active_kind == "charge_limit"
    assert ex._release_pending is False


async def test_nach_gescheiterter_freigabe_scheitert_auch_der_stopp(mock_hass, mock_inverter):
    """Geht der Stopp vor dem Ladelimit wieder nicht durch, wird kein
    Ladelimit geschrieben — der nächste Lauf versucht es erneut."""
    ex = _make_executor(mock_hass, mock_inverter)
    ex._release_pending = True
    mock_inverter.async_stop_forcible.return_value = False
    with _messwerte():
        await ex.async_guard_cycle(_state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW)
    mock_inverter.async_set_charge_limit.assert_not_called()
    assert ex._active_kind is None


async def test_gestoppte_entladung_gilt_auch_bei_gescheitertem_ladelimit(
    mock_hass, mock_inverter
):
    """Befund 14: Stopp gelingt, das Ladelimit scheitert — der Zustand ist
    „freigegeben", nicht weiter „Entladung". Sonst stoppte jeder Folgelauf
    erneut und der Not-Aus überwachte eine Entladung, die es nicht gibt."""
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entladeslot(), MODE_EIN, now=NOW)
    mock_inverter.async_set_charge_limit.return_value = False
    ladeslot = _state(_slot(0, battery_p=-2.0))
    with _messwerte(export=-1.5):
        for i in range(1, 5):
            await ex.async_guard_cycle(ladeslot, MODE_EIN, now=NOW + timedelta(seconds=30 * i))
    assert mock_inverter.async_stop_forcible.call_count == 1
    assert ex._active_kind == "release"
    assert ex._emergency_runs == 0


async def test_gestoppte_netzladung_gilt_auch_bei_gescheitertem_ladelimit(
    mock_hass, mock_inverter
):
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.6, pv=0.5):
        await ex.async_guard_cycle(_state(_netzslot()), MODE_EIN, now=NOW)
    assert ex._active_kind == "grid_charge"
    mock_inverter.async_set_charge_limit.return_value = False
    with _messwerte():
        for i in range(1, 4):
            await ex.async_guard_cycle(
                _state(_slot(0, battery_p=-2.0)), MODE_EIN, now=NOW + timedelta(seconds=30 * i)
            )
    assert mock_inverter.async_stop_forcible.call_count == 1
    assert ex._active_kind == "release"


@pytest.mark.parametrize("soc, entlaedt", [(39.0, True), (38.0, False), (30.0, False)])
async def test_entladung_unter_dem_ziel_soc_gibt_frei(mock_hass, mock_inverter, soc, entlaedt):
    """Befund 13: Kostal, Sigenergy und SMA werten den Ziel-SOC nicht aus.
    Liegt der Ladestand 2 Punkte oder mehr unter dem Ziel, gibt der
    Executor frei statt weiter einzuspeisen."""
    ex = _make_executor(mock_hass, mock_inverter)
    with patch.object(ex, "_batterie_soc_pct", return_value=soc), _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entladeslot(soc=40.0), MODE_EIN, now=NOW)
        await ex.async_guard_cycle(
            _entladeslot(soc=40.0), MODE_EIN, now=NOW + timedelta(seconds=30)
        )
    assert mock_inverter.async_set_discharge.call_count == (1 if entlaedt else 0)
    if not entlaedt:
        assert ex._active_kind == "release"
        assert "Ziel-SOC 40 % erreicht" in ex.last_status
        # Freigabe einmal, nicht in jedem Lauf.
        assert mock_inverter.async_stop_forcible.call_count == 1


async def test_laufende_entladung_endet_unter_dem_ziel(mock_hass, mock_inverter):
    ex = _make_executor(mock_hass, mock_inverter)
    with patch.object(ex, "_batterie_soc_pct", return_value=45.0), _messwerte(haus=0.8):
        await ex.async_guard_cycle(_entladeslot(soc=40.0), MODE_EIN, now=NOW)
    assert ex._active_kind == "discharge"
    with patch.object(ex, "_batterie_soc_pct", return_value=37.5), _messwerte(haus=0.8):
        await ex.async_guard_cycle(
            _entladeslot(soc=40.0), MODE_EIN, now=NOW + timedelta(seconds=30)
        )
    mock_inverter.async_stop_forcible.assert_awaited_once()
    assert ex._active_kind == "release"


async def test_netzladung_nachfuehren_setzt_den_anlauf_nicht_zurueck(
    mock_hass, mock_inverter
):
    """Befund 15: Folgt die Ladeleistung der Hauslast (Netzgrenze), wird
    in jedem Lauf neu geschrieben. Das ist kein neuer Befehl — die
    Wirkungskontrolle muss trotzdem zum Zählen kommen."""
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    laeufe = sx.NETZLADUNG_ANLAUF_RUNS + sx.GUARD_WIRKUNG_RUNS + 2
    with _messwerte(haus=0.6, pv=0.5, batt=0.0):
        for i in range(laeufe):
            leistung = 3.0 if i % 2 == 0 else 2.5
            await ex.async_guard_cycle(
                _state(_netzslot(battery_p=-leistung)), MODE_EIN,
                now=NOW + timedelta(seconds=30 * i),
            )
    assert mock_inverter.async_set_grid_charge.await_count == laeufe
    assert ex._netzladung_wirkungslos is True


async def test_netzladung_neues_ziel_startet_den_anlauf_neu(mock_hass, mock_inverter):
    mock_inverter.supports_grid_charge = True
    ex = _make_executor(mock_hass, mock_inverter)
    with _messwerte(haus=0.6, pv=0.5, batt=0.0):
        for i in range(5):
            await ex.async_guard_cycle(
                _state(_netzslot()), MODE_EIN, now=NOW + timedelta(seconds=30 * i)
            )
        assert ex._netzladung_anlauf == 4
        await ex.async_guard_cycle(
            _state(_netzslot(soc=65.0)), MODE_EIN, now=NOW + timedelta(seconds=150)
        )
    assert ex._netzladung_anlauf == 0


async def test_startfreigabe_ueberlaesst_den_deckel_dem_schritt(mock_hass, deckel_inverter):
    """Befund 16: In der Reserve schrieb die Startfreigabe erst „aufheben",
    der Schritt der Spitzenkappung gleich danach 0 — dasselbe Register
    zweimal in einer Sekunde (Werenka 10.11.2026). Jetzt nur der Deckel."""
    ex = sk._executor(sk._hass(mock_hass, soc=25.0), deckel_inverter, offen=True)
    ex._start_release_pending = True
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(sk._state(), MODE_EIN, now=sk.NOW)
    deckel_inverter.async_stop_forcible.assert_awaited_once()
    assert deckel_inverter.async_set_discharge_limit.await_args_list == [call(0.0)]
    assert ex._written_entladedeckel_kw == 0.0


async def test_startfreigabe_vor_einer_entladung_hebt_den_deckel_auf(
    mock_hass, deckel_inverter
):
    ex = sk._executor(sk._hass(mock_hass, soc=25.0), deckel_inverter, offen=True)
    ex._start_release_pending = True
    with sk._messung(export=-1.0, batt=0.0):
        await ex.async_guard_cycle(
            sk._state(sk._slot(battery_p=3.0, grid_p=2.0, soc=20.0)), MODE_EIN, now=sk.NOW
        )
    assert deckel_inverter.async_set_discharge_limit.await_args_list == [call(None)]
    deckel_inverter.async_set_discharge.assert_awaited_once()
