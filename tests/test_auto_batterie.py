"""Auto als Batterie (Beta): Rechenkern, Aufteilung im Plan, Ausführung."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.eeg_energy_optimizer.ambibox import auto_batterie as ab

E = ab.Einstellung(an=True, kapazitaet_kwh=80.0, min_pct=50.0, haus_ab_pct=85.0,
                   max_pct=100.0, netz_kw=3.7)


def _entscheiden(**over):
    args = dict(
        soc_pct=70.0, auto_ist_kw=0.0, export_kw=0.0, batterie_kw=0.0, haus_kw=0.5,
        pv_kw=0.0, plan_auto_p=None, entladung_erzwungen=False, min_laden_kw=1.4,
        max_laden_kw=11.0, max_entladen_kw=11.0,
    )
    args.update(over)
    return ab.entscheiden(E, **args)


# -- Einstellung ---------------------------------------------------------------

def test_einstellung_pruefen():
    assert ab.einstellung_pruefen({}) is None
    assert "Kapazität" in ab.einstellung_pruefen({"auto_batterie": True})
    assert "≤" in ab.einstellung_pruefen({
        "auto_batterie": True, "auto_kapazitaet_kwh": 60,
        "auto_min_pct": 90, "auto_haus_ab_pct": 85,
    })
    assert ab.einstellung_pruefen({"auto_batterie": True, "auto_kapazitaet_kwh": 60}) is None


# -- Plan-Beitrag --------------------------------------------------------------

def test_unter_der_schwelle_zaehlt_das_auto_nicht():
    assert ab.plan_beitrag(E, 84.0, 11, 11, None, [], [], []) is None
    assert ab.plan_beitrag(E, None, 11, 11, None, [], [], []) is None


def test_fenster_ueber_der_schwelle():
    b = ab.plan_beitrag(E, 95.0, 11, 7, None, [], [], [])
    assert b.kapazitaet_kwh == pytest.approx(12.0)  # 15 % von 80
    assert b.inhalt_kwh == pytest.approx(8.0)       # 10 % von 80
    assert b.leistung_kw == 7


def test_ohne_rueckspeisen_zaehlt_nur_der_freie_platz():
    b = ab.plan_beitrag(E, 95.0, 11, 0, None, [], [], [])
    assert b.inhalt_kwh == 0
    assert b.kapazitaet_kwh == pytest.approx(4.0)


def test_abfahrt_begrenzt_auf_bedarf_und_ueberschuss_bis_dahin():
    t0 = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
    stempel = [t0 + timedelta(hours=h) for h in range(24)]
    haus = [0.5] * 24
    pv = [0.0] * 24
    # Abfahrt nach 6 h: Haus braucht 3 kWh, kein PV bis dahin
    b = ab.plan_beitrag(E, 95.0, 11, 11, t0 + timedelta(hours=6), stempel, haus, pv)
    assert b.inhalt_kwh == pytest.approx(3.0)
    assert b.kapazitaet_kwh == pytest.approx(3.0)
    assert b.info["bedarf_bis_abfahrt_kwh"] == pytest.approx(3.0)


# -- Aufteilung ----------------------------------------------------------------

def test_lifo_auto_zuerst_entladen_zuletzt_laden():
    # Haus 5/10 kWh, Auto 2 kWh; erst 3 kWh raus, dann 8 kWh rein
    haus, auto, hp, ap = ab.lifo_aufteilen([4.0, 12.0], [3.0, -8.0], 10.0, 5.0, 2.0)
    assert auto[0] == pytest.approx(0.0) and haus[0] == pytest.approx(4.0)
    assert haus[1] == pytest.approx(10.0) and auto[1] == pytest.approx(2.0)
    assert ap[0] == pytest.approx(2.0) and hp[0] == pytest.approx(1.0)
    assert hp[1] == pytest.approx(-6.0) and ap[1] == pytest.approx(-2.0)


# -- Ausführung ----------------------------------------------------------------

def test_unter_mindest_laedt_aus_dem_netz():
    ent = _entscheiden(soc_pct=40.0)
    assert ent.modus == "netz" and ent.kw == pytest.approx(3.7)


def test_netzladen_bleibt_unter_der_spitzenkappung():
    assert _entscheiden(soc_pct=40.0, netz_obergrenze_kw=2.0).kw == pytest.approx(2.0)
    assert _entscheiden(soc_pct=40.0, netz_obergrenze_kw=1.0).modus == "ruhe"


def test_ueberschuss_regelt_auf_einspeisung_null():
    ent = _entscheiden(export_kw=4.3)
    assert ent.modus == "ueberschuss" and ent.kw == pytest.approx(4.0)
    # läuft schon mit 4 kW, Einspeisung 0,3 → bleibt
    assert _entscheiden(auto_ist_kw=4.0, export_kw=0.3).kw == pytest.approx(4.0)
    # zu wenig Überschuss → nichts
    assert _entscheiden(export_kw=0.8).modus == "ruhe"


def test_hausbatterie_speist_das_auto_nie():
    ent = _entscheiden(auto_ist_kw=3.0, export_kw=0.0, batterie_kw=-2.0)
    assert ent.kw == pytest.approx(1.4) or ent.modus == "ruhe"
    assert ent.kw < 3.0


def test_ueber_schwelle_deckt_das_auto_den_hausverbrauch_wenn_der_plan_entlaedt():
    ent = _entscheiden(soc_pct=95.0, plan_auto_p=1.0, haus_kw=1.8, pv_kw=0.3)
    assert ent.modus == "haus" and ent.kw == pytest.approx(-1.5)
    # in einer erzwungenen Einspeisung nicht
    assert _entscheiden(soc_pct=95.0, plan_auto_p=1.0, entladung_erzwungen=True).kw == 0
    # an der Schwelle nicht mehr
    assert _entscheiden(soc_pct=85.0, plan_auto_p=1.0, haus_kw=1.8).modus != "haus"


def test_ladegrenze():
    assert _entscheiden(soc_pct=100.0, export_kw=5.0).modus == "ruhe"


# -- Fahrplan: gemeinsame Batterie, aufgeteilt ---------------------------------

def test_plan_mit_auto_haelt_hausbatterie_im_fenster():
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")
    from custom_components.eeg_energy_optimizer import schedule as sched
    from tests.test_schedule import _inputs_for_solve

    basis = _inputs_for_solve()
    mit = sched.solve(dataclasses.replace(
        basis, auto_kapazitaet_kwh=12.0, auto_inhalt_kwh=8.0, auto_leistung_kw=7.0,
        auto_info={"gezaehlt": True},
    ))
    assert mit["auto"] == {"gezaehlt": True}
    for s in mit["slots"]:
        assert -0.1 <= s["soc"] <= 100.1
        assert -0.01 <= s["auto_kwh"] <= 12.01
    # Das Auto gibt zuerst ab: Solange es Inhalt hat, sinkt die Hausbatterie nicht.
    erste = mit["slots"][0]
    if erste["auto_p"] > 0.05:
        assert erste["soc"] >= basis.soc_pct - 0.2
    ohne = sched.solve(basis)
    assert "auto_p" not in ohne["slots"][0]


# -- Controller ----------------------------------------------------------------

async def test_controller_automatik_schreibt_und_endet_mit_nachlauf():
    from tests.test_ambibox import _bereiter_controller

    c = await _bereiter_controller()
    c._zustand.soc_pct = 70.0
    assert c.auto_verfuegbar
    await c.async_auto_setzen(4.0, "ueberschuss", "test")
    c._treiber.async_write_ess_target_power.assert_awaited_with(-4000)
    await c.async_keepalive()
    c._treiber.async_write_ess_target_power.assert_awaited_with(-4000)
    await c.async_auto_aus("Ende")
    c._treiber.async_write_ess_target_power.assert_awaited_with(0)
    assert c._nachlauf_bis is not None and not c.auto_aktiv


async def test_handtest_hat_vorrang_vor_der_automatik():
    from tests.test_ambibox import _bereiter_controller

    c = await _bereiter_controller()
    c._zustand.soc_pct = 70.0
    await c.async_manuell_start("laden", 3.0, 15)
    c._treiber.async_write_ess_target_power.reset_mock()
    await c.async_auto_setzen(5.0, "ueberschuss", "test")
    c._treiber.async_write_ess_target_power.assert_not_awaited()


async def test_abfahrt_aus_panel_vor_box_und_weg_beim_abstecken():
    from tests.test_ambibox import _bereiter_controller

    c = await _bereiter_controller()
    wann = datetime(2026, 12, 13, 7, tzinfo=timezone.utc)
    c.abfahrt_setzen(wann)
    assert c.abfahrt() == wann
    c._zustand.verbunden = False
    regs = c._roh_eingang
    c._treiber.async_read_block = AsyncMock(return_value=regs)
    c._deuten = MagicMock(return_value=dataclasses.replace(c._zustand, verbunden=False))
    await c.async_lesen()
    assert c._abfahrt_manuell is None


async def test_ws_abfahrt_setzt_und_loescht():
    from custom_components.eeg_energy_optimizer import websocket_api as wsa

    ambibox = MagicMock()
    ambibox.status.return_value = {}
    conn = MagicMock()
    hass = MagicMock()
    orig = wsa._get_entry_data
    wsa._get_entry_data = lambda h, c, m: (MagicMock(), {"ambibox": ambibox})
    try:
        handler = getattr(wsa.ws_ambibox_abfahrt, "__wrapped__", wsa.ws_ambibox_abfahrt)
        await handler(hass, conn, {"id": 1, "abfahrt": "2026-12-13T07:00:00+01:00"})
        wann = ambibox.abfahrt_setzen.call_args.args[0]
        assert wann.hour == 7 and wann.tzinfo is not None
        await handler(hass, conn, {"id": 2, "abfahrt": None})
        assert ambibox.abfahrt_setzen.call_args.args[0] is None
        await handler(hass, conn, {"id": 3, "abfahrt": "morgen"})
        conn.send_error.assert_called_once()
    finally:
        wsa._get_entry_data = orig


async def test_schreibfehler_der_automatik_geht_an_die_telemetrie():
    from tests.test_ambibox import _bereiter_controller

    c = await _bereiter_controller()
    c._zustand.soc_pct = 70.0
    stoerung = MagicMock()
    c.set_beobachter(stoerung=stoerung)
    c._treiber.async_write_ess_target_power = AsyncMock(return_value=False)
    await c.async_auto_setzen(4.0, "ueberschuss", "test")
    kw = stoerung.call_args.kwargs
    assert kw["category"] == "auto_batterie" and kw["message_hash"] == "schreibfehler"
    assert kw["context"]["modus"] == "ueberschuss"


def test_auto_einstellungen_im_telemetrie_profil():
    from custom_components.eeg_energy_optimizer.const import TELEMETRY_SETTINGS_KEYS

    for k in ("auto_batterie", "auto_kapazitaet_kwh", "auto_min_pct",
              "auto_haus_ab_pct", "auto_max_pct", "auto_netz_kw"):
        assert k in TELEMETRY_SETTINGS_KEYS
