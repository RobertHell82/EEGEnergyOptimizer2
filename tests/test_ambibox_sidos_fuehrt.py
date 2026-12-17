"""Ambibox: Lädt sidOS aus eigener Logik, greift die Integration nicht ein.

Ansfelden, 16.12.2026: Auto mit ISO 15118-2, Box „Nur begrenzbar“ (Control
Mode 2), sidOS lud „nach Tarif“ mit 10,5 kW. Die Automatik schrieb 6 kW (die
Box ignorierte das), dann 80 min „ruhe“ (0 W). Eine Pause beendete sie, der
Nachlauf sah die Tarifladung und stoppte die Ladestation hart — Auto bei
56 % stehen geblieben, Box danach „Fehler“, neu anstecken nötig.
"""

from __future__ import annotations

import pytest

from custom_components.eeg_energy_optimizer.ambibox import controller as mod

from tests.test_ambibox import _bereiter_controller, _nachlauf_box


@pytest.fixture
def uhr(monkeypatch):
    jetzt = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: jetzt[0])
    return jetzt


async def test_nur_begrenzbar_ist_fuer_die_automatik_nicht_verfuegbar():
    c = await _bereiter_controller()
    assert c.auto_verfuegbar
    c._zustand.control_mode = 2
    assert not c.auto_verfuegbar
    c._treiber.async_write_ess_target_power.reset_mock()
    await c.async_auto_setzen(6.0, "netz", "Unter 35 %")
    assert not c.auto_aktiv
    # Weder Weckruf noch Sollwert an eine Box, die keinen annimmt.
    c._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_ende_nach_langer_ruhe_stoppt_die_tarifladung_nicht(uhr):
    c = await _bereiter_controller()
    await c.async_auto_setzen(6.0, "netz", "Unter 35 %")
    uhr[0] += 26 * 60
    await c.async_auto_setzen(0.0, "ruhe", "Kein PV-Überschuss für das Auto")
    uhr[0] += 80 * 60
    c._auto_gesetzt_um = uhr[0]
    # sidOS lädt selbst nach Tarif
    _nachlauf_box(c, kw=10.4, ess_state=3)
    await c.async_auto_aus("Optimierung aus")
    assert c._nachlauf_bis is None
    for _ in range(6):
        uhr[0] += 15
        _nachlauf_box(c, kw=10.4, ess_state=3)
        await c.async_keepalive()
    c._treiber.async_stop_charge.assert_not_awaited()


async def test_ende_kurz_nach_eigener_leistung_startet_den_nachlauf(uhr):
    """Unser Sollwert kann noch nachwirken: Wer eben 6 kW schrieb und dann
    auf ruhe ging, hält beim Ende weiter 0 W nach."""
    c = await _bereiter_controller()
    await c.async_auto_setzen(6.0, "netz", "Unter 35 %")
    uhr[0] += 60
    await c.async_auto_setzen(0.0, "ruhe", "Ladegrenze erreicht")
    uhr[0] += 30
    _nachlauf_box(c, kw=6.0, ess_state=3)
    await c.async_auto_aus("Optimierung aus")
    assert c._nachlauf_bis is not None


async def test_ende_mit_laufendem_sollwert_startet_den_nachlauf(uhr):
    c = await _bereiter_controller()
    await c.async_auto_setzen(-4.0, "haus", "Haus decken")
    _nachlauf_box(c, kw=4.0, richtung="entladen", ess_state=0)
    await c.async_auto_aus("Optimierung aus")
    assert c._nachlauf_bis is not None


async def test_nachlauf_stoppt_nicht_hart_wenn_die_box_nur_begrenzbar_ist(uhr):
    c = await _bereiter_controller()
    await c.async_manuell_start("laden", 8.0, 15)
    await c.async_manuell_stopp()
    assert c._nachlauf_bis is not None
    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 1
    c._zustand.control_mode = 2
    for _ in range(4):
        uhr[0] += 15
        _nachlauf_box(c, kw=9.8, ess_state=3)
        await c.async_keepalive()
    c._treiber.async_stop_charge.assert_not_awaited()
    assert c._nachlauf_bis is None


async def test_nachlauf_stoppt_weiter_hart_wenn_die_box_voll_steuerbar_ist(uhr):
    """Der echte Fall (Ansfelden 13.12.2026, Control Mode 1): bleibt."""
    c = await _bereiter_controller()
    await c.async_manuell_start("entladen", 5.0, 15)
    await c.async_manuell_stopp()
    uhr[0] += mod.AMBIBOX_NACHLAUF_FRIST_S + 1
    for _ in range(3):
        uhr[0] += 15
        _nachlauf_box(c, kw=5.1, richtung="entladen", ess_state=1)
        await c.async_keepalive()
    c._treiber.async_stop_charge.assert_awaited_once()
