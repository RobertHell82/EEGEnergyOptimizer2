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



def test_hausverbrauch_ab_mindestens_5_punkte_ueber_dem_minimum():
    """SolaX-Anlage 18.–21.12.2026: Mindestladezustand und „Hausverbrauch
    decken ab“ beide 50 % — das Auto lud alle 2 h aus dem Netz bis 51 % und
    entlud gleich wieder ins Haus. Speichern verlangt 5 Punkte Abstand (nur
    mit Entladen, sonst ist der Regler unsichtbar und ohne Wirkung)."""
    basis = {"auto_batterie": True, "auto_kapazitaet_kwh": 64,
             "auto_min_pct": 50, "auto_haus_ab_pct": 54, "auto_max_pct": 90}
    fehler = ab.einstellung_pruefen({**basis, "ambibox_entladen": True})
    assert fehler and "5 Prozentpunkte" in fehler
    assert ab.einstellung_pruefen({**basis, "ambibox_entladen": True,
                                   "auto_haus_ab_pct": 55}) is None
    assert ab.einstellung_pruefen(basis) is None


def test_altwert_ohne_abstand_wird_zur_laufzeit_angehoben():
    e = ab.Einstellung(an=True, kapazitaet_kwh=64.0, min_pct=50.0, haus_ab_pct=50.0,
                       max_pct=90.0, netz_kw=6.0)
    assert e.haus_ab_wirksam == 55.0
    # 51 % (gerade aus dem Netz geladen) deckt das Haus nicht.
    assert ab.plan_beitrag(e, 51.0, 11, 11, None, [], [], []) is None
    r = ab.entscheiden(e, soc_pct=51.0, auto_ist_kw=0.0, export_kw=-2.0, batterie_kw=0.0,
                       haus_kw=2.0, pv_kw=0.0, plan_auto_p=2.0, entladung_erzwungen=False,
                       min_laden_kw=1.4, max_laden_kw=11.0, max_entladen_kw=11.0)
    assert r.modus != "haus"
    b = ab.plan_beitrag(e, 60.0, 11, 11, None, [], [], [])
    assert b is not None and b.info["fenster_kwh"] == round(64 * 0.35, 2)
    r = ab.entscheiden(e, soc_pct=60.0, auto_ist_kw=0.0, export_kw=-2.0, batterie_kw=0.0,
                       haus_kw=2.0, pv_kw=0.0, plan_auto_p=2.0, entladung_erzwungen=False,
                       min_laden_kw=1.4, max_laden_kw=11.0, max_entladen_kw=11.0)
    assert r.modus == "haus" and "Über 55 %" in r.grund


# -- Plan-Beitrag --------------------------------------------------------------

def test_unter_der_schwelle_zaehlt_das_auto_nicht():
    assert ab.plan_beitrag(E, 84.0, 11, 11, None, [], [], []) is None
    assert ab.plan_beitrag(E, None, 11, 11, None, [], [], []) is None


def test_fenster_ueber_der_schwelle():
    b = ab.plan_beitrag(E, 95.0, 11, 7, None, [], [], [])
    # Nur der Inhalt zählt (10 % von 80), der freie Platz nicht mehr.
    assert b.kapazitaet_kwh == pytest.approx(8.0)
    assert b.inhalt_kwh == pytest.approx(8.0)
    assert b.leistung_kw == 7
    assert b.info["frei_kwh"] == pytest.approx(4.0)


def test_ohne_rueckspeisen_zaehlt_nichts():
    # Review 13.12.2026 Fund 7: bis 2.1.104 hob es die Batterieleistung.
    b = ab.plan_beitrag(E, 95.0, 11, 0, None, [], [], [])
    assert b.inhalt_kwh == 0 and b.kapazitaet_kwh == 0 and b.leistung_kw == 0


def test_abfahrt_begrenzt_auf_bedarf_bis_dahin():
    t0 = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
    stempel = [t0 + timedelta(hours=h) for h in range(24)]
    haus = [0.5] * 24
    pv = [0.0] * 24
    # Abfahrt nach 6 h: Haus braucht 3 kWh (am Auto 3/0,9), kein PV bis dahin
    b = ab.plan_beitrag(E, 95.0, 11, 11, t0 + timedelta(hours=6), stempel, haus, pv)
    assert b.inhalt_kwh == pytest.approx(3.0 / ab.ENTLADE_WIRKUNGSGRAD)
    assert b.info["bedarf_bis_abfahrt_kwh"] == pytest.approx(3.0)


def test_abgelaufene_abfahrt_nimmt_das_auto_nicht_aus_dem_plan():
    t0 = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
    stempel = [t0 + timedelta(hours=h) for h in range(24)]
    b = ab.plan_beitrag(E, 95.0, 11, 11, t0 - timedelta(hours=1), stempel,
                        [0.5] * 24, [0.0] * 24)
    assert b.inhalt_kwh == pytest.approx(8.0)
    assert "abfahrt_abgelaufen" in b.info and "abfahrt" not in b.info


def test_haus_deckung_nie_ueber_dem_defizit_und_bis_zur_abfahrt():
    t0 = datetime(2026, 12, 12, 10, tzinfo=timezone.utc)
    stempel = [t0 + timedelta(hours=h) for h in range(6)]
    verbrauch = [1.0, 0.5, 2.0, 3.0, 1.0, 1.0]
    pv = [2.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    d = ab.haus_deckung(stempel, verbrauch, pv, 10.0, 2.5, 3600)
    assert d[0] == 0.0                      # PV-Überschuss: das Auto gibt nichts
    assert d[1] == pytest.approx(0.5)
    assert d[2] == pytest.approx(2.0)
    assert d[3] == pytest.approx(2.5)       # Entladeleistung
    assert sum(d) == pytest.approx(7.0)     # das ganze Defizit
    assert sum(ab.haus_deckung(stempel, verbrauch, pv, 5.0, 2.5, 3600)) == pytest.approx(4.5)
    for v, p, x in zip(verbrauch, pv, d):
        assert x <= max(0.0, v - p) + 1e-9
    d = ab.haus_deckung(stempel, verbrauch, pv, 10.0, 2.5, 3600, t0 + timedelta(hours=2))
    assert d[2:] == [0.0] * 4


def test_netz_bedarf_bis_zum_mindestladezustand():
    jetzt = datetime(2026, 12, 12, 18, tzinfo=timezone.utc)
    assert ab.netz_bedarf(E, 60.0, 11, jetzt) is None
    kw, bis = ab.netz_bedarf(E, 40.0, 11, jetzt)
    assert kw == pytest.approx(3.7)
    # 11 % von 80 kWh (bis min + 1) mit 3,7 kW × 0,9
    assert (bis - jetzt).total_seconds() / 3600 == pytest.approx(8.8 / 3.33, rel=1e-3)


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
    ent = _entscheiden(soc_pct=95.0, plan_auto_p=1.0, haus_kw=1.8, pv_kw=0.3, export_kw=-1.5)
    assert ent.modus == "haus" and ent.kw == pytest.approx(-1.4)
    # in einer erzwungenen Einspeisung nicht
    assert _entscheiden(soc_pct=95.0, plan_auto_p=1.0, entladung_erzwungen=True).kw == 0
    # an der Schwelle nicht mehr
    assert _entscheiden(soc_pct=85.0, plan_auto_p=1.0, haus_kw=1.8).modus != "haus"


def test_ladegrenze():
    assert _entscheiden(soc_pct=100.0, export_kw=5.0).modus == "ruhe"


# -- Fahrplan: gemeinsame Batterie, aufgeteilt ---------------------------------

def _solve_mit_auto(**over):
    pytest.importorskip("pandas")
    pytest.importorskip("highspy")
    from custom_components.eeg_energy_optimizer import schedule as sched
    from tests.test_schedule import _inputs_for_solve

    basis = _inputs_for_solve()
    mit = sched.solve(dataclasses.replace(
        basis, auto_kapazitaet_kwh=8.0, auto_inhalt_kwh=8.0, auto_leistung_kw=7.0,
        auto_info={"gezaehlt": True}, **over,
    ))
    return sched, basis, mit


def test_plan_mit_auto_deckt_nur_den_hausbedarf():
    sched, basis, mit = _solve_mit_auto()
    assert mit["auto"] == {"gezaehlt": True}
    for s in mit["slots"]:
        assert -0.1 <= s["soc"] <= 100.1
        assert -0.01 <= s["auto_kwh"] <= 8.01
        assert s["auto_p"] >= 0.0
        # Fund 6: das Auto deckt nie mehr als das, was das Haus nach PV
        # braucht — also keine Einspeisung und kein Laden der Hausbatterie
        # aus dem Auto.
        assert s["consumption"] >= s["PV"] * 0.95 - 0.01 or s["auto_p"] < 1e-6
    assert sum(s["auto_p"] for s in mit["slots"]) * 0.25 == pytest.approx(7.2, abs=0.05)
    # Der Inhalt sinkt mit der Deckung, nie darunter.
    assert mit["slots"][-1]["auto_kwh"] == pytest.approx(0.0, abs=0.05)
    ohne = sched.solve(basis)
    assert "auto_p" not in ohne["slots"][0]


def test_ladeziel_und_mindestladung_zaehlen_nur_die_hausbatterie():
    # Fund 5: Die Forderungen rechnen in kWh der Hausbatterie — das Auto
    # vergrößert sie nicht mehr.
    from custom_components.eeg_energy_optimizer import schedule as sched
    from tests.test_schedule import _inputs_for_solve

    basis = dataclasses.replace(_inputs_for_solve(), ladeziel_pct=90.0, netzladen_abend_pct=80.0)
    mit = dataclasses.replace(basis, auto_kapazitaet_kwh=12.0, auto_inhalt_kwh=9.0,
                              auto_leistung_kw=7.0)
    a, b = sched.HAConfig(basis), sched.HAConfig(mit)
    assert b.battery_capacity == a.battery_capacity
    assert b.battery_free == a.battery_free
    assert b.battery_power_limit == a.battery_power_limit
    assert b.ladeziel_kwh == a.ladeziel_kwh and b.abend_kwh == a.abend_kwh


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
        # Die Abfahrt muss in der Zukunft liegen (vergangen → abgelehnt).
        morgen = (datetime.now(timezone(timedelta(hours=1))) + timedelta(days=1)).date()
        await handler(hass, conn, {"id": 1, "abfahrt": f"{morgen}T07:00:00+01:00"})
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
    # Erst der dritte Fehlschlag in Folge geht an die Telemetrie.
    for _ in range(3):
        await c.async_auto_setzen(4.0, "ueberschuss", "test")
    kw = stoerung.call_args.kwargs
    assert kw["category"] == "auto_batterie" and kw["message_hash"] == "schreibfehler"
    assert kw["context"]["modus"] == "ueberschuss"


def test_auto_einstellungen_im_telemetrie_profil():
    from custom_components.eeg_energy_optimizer.const import TELEMETRY_SETTINGS_KEYS

    for k in ("auto_batterie", "auto_kapazitaet_kwh", "auto_min_pct",
              "auto_haus_ab_pct", "auto_max_pct", "auto_netz_kw"):
        assert k in TELEMETRY_SETTINGS_KEYS
