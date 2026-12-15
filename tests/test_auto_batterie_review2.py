"""Auto als Batterie — zweites Review der Ausführung (15.12.2026).

F1 Deckel pendelt, wenn das Auto unter Min nicht laden kann; F2 ohne Deckel
startet das Laden bei entladender Hausbatterie; F3 Deckel-Merker vor dem
Schreiben; F4 Überschuss während einer Zwangsentladung; F5 Autostart während
der Netzladung der Hausbatterie über der Zählergrenze; Dämmerungs-Slot, den
das Auto deckt.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer import schedule_executor as sx
from custom_components.eeg_energy_optimizer.ambibox import auto_batterie as ab
from custom_components.eeg_energy_optimizer.const import MODE_EIN
from custom_components.eeg_energy_optimizer.schedule_executor import plan_action

from .test_auto_batterie_executor import (  # noqa: F401 — Fixture inverter
    CFG,
    NOW,
    _Auto,
    _executor,
    _messung,
    _slot,
    _state,
    inverter,
)


def _deckel_werte(inverter, ab_index=0):
    return [c.args[0] for c in inverter.async_set_discharge_limit.await_args_list[ab_index:]]


# -- F1: kein Deckel-Pendeln, wenn das Auto nicht laden kann ------------------------

async def test_f1_mindestleistung_der_box_zu_hoch_kein_deckel(mock_hass, inverter):
    auto = _Auto(soc=15.0)
    auto.zustand.min_charge_kw = 4.2  # > auto_netz_kw 3.7
    ex = _executor(mock_hass, inverter)
    with _messung(auto, export=-0.6, batt=0.0):
        for i in range(8):
            await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30 * i))
            assert auto._auto_modus == "ruhe"
            assert "Mindestleistung" in auto.grund
    assert [w for w in _deckel_werte(inverter) if w is not None] == []
    assert ex._written_entladedeckel_kw is None


async def test_f1_kein_platz_unter_der_netzgrenze_kein_deckel(mock_hass, inverter):
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter, {**CFG, "schedule_netzladen_max_kw": 4.0})
    with _messung(auto, export=-3.0, batt=0.0, haus=3.0):
        for i in range(6):
            await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30 * i))
            assert auto._auto_modus == "ruhe" and "kein Platz" in auto.grund
    assert [w for w in _deckel_werte(inverter) if w is not None] == []


async def test_f1_deckel_bleibt_stehen_solange_das_auto_laedt(mock_hass, inverter):
    """Gegenprobe: Kann das Auto laden, steht der Deckel und bleibt stehen."""
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    for i in range(6):
        laedt = auto._auto_modus == "netz"
        auto.zustand.richtung = "laden" if laedt else "aus"
        auto.zustand.leistung_kw = auto._auto_soll_kw if laedt else 0.0
        export = -(0.6 + (auto._auto_soll_kw if laedt else 0.0))
        with _messung(auto, export=export, batt=0.0):
            await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30 * i))
        if i >= 1:
            assert auto._auto_modus == "netz"
            assert ex._written_entladedeckel_kw == pytest.approx(0.6)
    assert None not in _deckel_werte(inverter)


# -- F2: ohne Deckel nie starten, solange die Hausbatterie entlädt ---------------

async def test_f2_ohne_deckel_kein_start_bei_entladender_batterie(mock_hass, inverter):
    inverter.supports_discharge_limit = False
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    starts = []
    # 25 Läufe (12,5 min): länger als die alte Sperre, kürzer als die
    # Frischegrenze des Plans.
    for i in range(25):
        laedt = auto._auto_modus == "netz"
        auto.zustand.richtung = "laden" if laedt else "aus"
        auto.zustand.leistung_kw = 3.7 if laedt else 0.0
        # Abends deckt die Batterie das Haus; lädt das Auto, deckt sie es mit.
        batt = -4.3 if laedt else -0.6
        with _messung(auto, export=0.0, batt=batt):
            await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW + timedelta(seconds=30 * i))
        if auto._auto_modus == "netz":
            starts.append(i)
    assert starts == []
    assert "nicht deckeln" in auto.grund


async def test_f2_ohne_deckel_startet_bei_ruhender_batterie(mock_hass, inverter):
    inverter.supports_discharge_limit = False
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    with _messung(auto, export=-0.6, batt=0.0):
        await ex.async_guard_cycle(_state(), MODE_EIN, now=NOW)
    assert auto._auto_modus == "netz" and auto._auto_soll_kw == pytest.approx(3.7)


async def test_f2_nach_der_sperre_kein_neuer_start(mock_hass, inverter):
    inverter.supports_discharge_limit = False
    auto = _Auto(soc=15.0, richtung="laden", leistung=3.7, modus="netz", soll=3.7)
    ex = _executor(mock_hass, inverter)
    ex._active_kind = "release"
    with _messung(auto, export=0.0, batt=-4.3):
        await ex._auto_schritt(MODE_EIN, NOW, None, _state())
    assert auto._auto_soll_kw == 0.0 and ex._auto_netz_sperre == 20
    auto.zustand.richtung, auto.zustand.leistung_kw = "aus", 0.0
    with _messung(auto, export=0.0, batt=-0.6):
        for _ in range(25):
            await ex._auto_schritt(MODE_EIN, NOW, None, _state())
            assert auto._auto_modus == "ruhe"


# -- F3: Merker erst nach erfolgreichem Schreiben ------------------------------

async def test_f3_schreibfehler_im_reservezweig_haelt_das_auto(mock_hass, inverter):
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    ex._auto_netz_angefragt = True
    ex._written_entladedeckel_kw = 3.0
    ex._active_kind = "release"
    inverter.async_set_discharge_limit = AsyncMock(return_value=False)
    st = {**_state(), "spitzenreserve": {"kurve": [], "min_pct": 10}, "min_soc_basis_pct": 10}
    with _messung(auto, export=-0.6, batt=0.0), \
         patch.object(sx, "spitzenkappung_batterie_aktiv", return_value=True), \
         patch.object(sx, "entladedeckel_kw", return_value=(True, 3.0, "Reserve")), \
         patch.object(sx, "reserve_zu", return_value=10.0):
        await ex._spitzenkappung_schritt(st, NOW)
        assert ex._auto_deckel_lauf is False
        await ex._auto_schritt(MODE_EIN, NOW, None, st)
    assert auto._auto_modus == "ruhe" and auto._auto_soll_kw == 0.0


async def test_f3_erfolg_im_reservezweig_startet_im_selben_lauf(mock_hass, inverter):
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter)
    ex._auto_netz_angefragt = True
    ex._active_kind = "release"
    st = {**_state(), "spitzenreserve": {"kurve": [], "min_pct": 10}, "min_soc_basis_pct": 10}
    with _messung(auto, export=-0.6, batt=0.0), \
         patch.object(sx, "spitzenkappung_batterie_aktiv", return_value=True), \
         patch.object(sx, "entladedeckel_kw", return_value=(True, 3.0, "Reserve")), \
         patch.object(sx, "reserve_zu", return_value=10.0):
        await ex._spitzenkappung_schritt(st, NOW)
        assert ex._written_entladedeckel_kw == pytest.approx(0.6)
        assert ex._auto_deckel_lauf is True
        await ex._auto_schritt(MODE_EIN, NOW, None, st)
    assert auto._auto_modus == "netz"


# -- F4: kein „Überschuss“ während einer Zwangsentladung ------------------------

def test_f4_ueberschuss_wartet_bei_erzwungener_entladung():
    e = ab.Einstellung(an=True, kapazitaet_kwh=60.0, min_pct=20.0, haus_ab_pct=60.0,
                       max_pct=90.0, netz_kw=3.7)
    ent = ab.entscheiden(
        e, soc_pct=50.0, auto_ist_kw=0.0, export_kw=3.5, batterie_kw=-1.0,
        haus_kw=0.5, pv_kw=3.0, plan_auto_p=None, entladung_erzwungen=True,
        min_laden_kw=1.4, max_laden_kw=11.0, max_entladen_kw=10.0,
    )
    assert ent.kw == 0.0 and ent.modus == "ruhe"


async def test_f4_netzsollwert_treiber_laedt_das_auto_nicht(mock_hass, inverter):
    """SMA/Victron halten den Export — jede kW fürs Auto käme aus der Batterie."""
    auto = _Auto(soc=50.0)
    ex = _executor(mock_hass, inverter)
    ex._active_kind = "discharge"
    pv, haus, export = 3.0, 0.5, 3.5
    for _ in range(4):
        car = auto._auto_soll_kw or 0.0
        auto.zustand.richtung = "laden" if car > 0 else "aus"
        auto.zustand.leistung_kw = car
        batt = -(export + haus + car - pv)
        with _messung(auto, export=export, batt=batt, haus=haus, pv=pv):
            await ex._auto_schritt(MODE_EIN, NOW, None, _state())
        assert auto._auto_soll_kw == 0.0


# -- F5: Autostart während der Netzladung der Hausbatterie ------------------------

async def test_f5_autostart_bleibt_unter_der_zaehlergrenze(mock_hass, inverter):
    cfg = {**CFG, "schedule_netzladen_max_kw": 6.0, "auto_netz_kw": 11.0}
    auto = _Auto(soc=15.0)
    ex = _executor(mock_hass, inverter, cfg)
    inverter.supports_grid_charge = True
    inverter.get_charge_limit_max_kw = MagicMock(return_value=5.0)
    st = _state(_slot(battery_p=-5.0, grid_p=-6.0, netzladung=5.0, soc=60.0), _slot(15))
    haus = 1.0
    for i in range(5):
        car = auto._auto_soll_kw or 0.0
        auto.zustand.richtung = "laden" if car > 0 else "aus"
        auto.zustand.leistung_kw = car
        b = ex._written_grid_charge_kw or 0.0
        with _messung(auto, export=-(haus + b + car), batt=b, haus=haus, pv=0.0):
            await ex.async_guard_cycle(st, MODE_EIN, now=NOW + timedelta(seconds=30 * i))
        bezug = haus + (ex._written_grid_charge_kw or 0.0) + (auto._auto_soll_kw or 0.0)
        assert bezug <= 6.0 + 1e-6, (i, bezug)
    # Vorrang: am Ende lädt das Auto mit dem ganzen Platz, die Batterie nichts.
    assert auto._auto_modus == "netz" and auto._auto_soll_kw == pytest.approx(5.0)
    assert ex._written_grid_charge_kw == pytest.approx(0.0)


async def test_f5_spitzenkappung_nur_verbraucher_kuerzt_die_hausbatterie(mock_hass, inverter):
    """Spitzenkappung an, aber ohne Batterie-Stufe und ohne Netzgrenze: Lädt
    das Auto, gilt die Grenze der Spitzenkappung auch für die Hausbatterie."""
    cfg = {**CFG, "spitzenkappung_enabled": True}
    auto = _Auto(soc=15.0, richtung="laden", leistung=3.7, modus="netz", soll=3.7)
    ex = _executor(mock_hass, inverter, cfg)
    inverter.supports_grid_charge = True
    inverter.get_charge_limit_max_kw = MagicMock(return_value=5.0)
    inverter.async_set_grid_charge = AsyncMock(return_value=True)
    with _messung(auto, haus=1.0, pv=0.0), \
         patch.object(sx, "spitzenkappung_batterie_aktiv", return_value=False), \
         patch.object(ex, "_grenze_jetzt_kw", return_value=(6.3, None)):
        await ex._apply_grid_charge(sx.PlanAction(
            "grid_charge", power_kw=5.0, target_soc=80.0, slot_t=NOW.isoformat(),
            consumption_kw=1.0,
        ))
        # Auto und Hausbatterie rechnen mit derselben Grenze (6,3 − 0,3).
        assert ex._auto_netz_obergrenze_kw(3.7, vorrang=True) == pytest.approx(5.0)
    aufruf = inverter.async_set_grid_charge.await_args
    power = (list(aufruf.args) + list(aufruf.kwargs.values()))[0]
    assert power == pytest.approx(6.0 - 1.0 - 3.7)


async def test_f5_ohne_auto_bleibt_die_hausbatterie_ungekuerzt(mock_hass, inverter):
    """Ohne Auto und ohne Batterie-Stufe wie bisher: keine Grenze."""
    cfg = {**CFG, "spitzenkappung_enabled": True}
    auto = _Auto(soc=50.0)
    ex = _executor(mock_hass, inverter, cfg)
    inverter.supports_grid_charge = True
    inverter.get_charge_limit_max_kw = MagicMock(return_value=5.0)
    inverter.async_set_grid_charge = AsyncMock(return_value=True)
    with _messung(auto, haus=4.0, pv=0.0), \
         patch.object(sx, "spitzenkappung_batterie_aktiv", return_value=False), \
         patch.object(ex, "_grenze_jetzt_kw", return_value=(6.3, None)):
        await ex._apply_grid_charge(sx.PlanAction(
            "grid_charge", power_kw=5.0, target_soc=80.0, slot_t=NOW.isoformat(),
            consumption_kw=4.0,
        ))
    aufruf = inverter.async_set_grid_charge.await_args
    power = (list(aufruf.args) + list(aufruf.kwargs.values()))[0]
    assert power == pytest.approx(5.0)


# -- Dämmerung: vom Auto gedeckter Slot ------------------------------------------

def test_daemmerungsslot_vom_auto_gedeckt_ist_freigabe():
    """PV 0,4 kW, Haus 1,5 kW, das Auto deckt alles über PV·η: Rest 0,38 kW.
    Kein Laden, kein Export geplant — das ist eine Freigabe, kein Ladelimit 0."""
    slot = {**_slot(0, battery_p=0.0, grid_p=0.0), "PV": 0.4, "consumption": 0.38,
            "auto_p": 1.12}
    action = plan_action({"slots": [slot]}, NOW)
    assert action.kind == "release"
    assert action.reason == sx.RELEASE_GRUND_KEIN_UEBERSCHUSS
    # Gegenprobe ohne Auto: derselbe Rest mit PV darüber bleibt beim Ladelimit.
    ohne = {**slot, "auto_p": 0.0}
    assert plan_action({"slots": [ohne]}, NOW).kind == "charge_limit"
