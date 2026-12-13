"""OpenADR 3.1 als Bedarfsquelle (``openadr.py``, Haralds EEG-Profil).

Geprüft wird:

* das Lesen der Events — so, wie Haralds Static VTN sie schreibt (jedes
  Intervall mit eigener ``intervalPeriod``), so, wie OpenADR 3 eine Reihe
  mit Kopf beschreibt, Stundenwerte auf Viertelstunden, Priorität;
* die Robustheit gegen einen statischen VTN (ignoriert ``programID`` und
  ``skip``) und gegen Preise in ct/kWh;
* dass die OLS dort ankommt, wo der Quotenmodus seine feste Quote einsetzt:
  Preisfunktion, Geldbewertung, EEG-Bezugspreis.
"""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.eeg_energy_optimizer import eeg_price
from custom_components.eeg_energy_optimizer import openadr as oa
from custom_components.eeg_energy_optimizer import schedule as sched

from .test_gewinn import MITTAG, _inputs
from .test_netzladen import NETZ, STAMPS

START = datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc)
V0 = int(START.timestamp() // 900)


def _z(t: datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def _static_event(pid: str, typ: str, werte: list[float], schritt_min: int = 15,
                  prio=0, eid=None, start=START) -> dict:
    """Wie csv2event.make_event: jedes Intervall mit eigener Periode."""
    return {
        "id": eid or f"{pid}-event-{typ}",
        "objectType": "EVENT",
        "programID": pid,
        "priority": prio,
        "modificationDateTime": "2026-11-26T00:00:00Z",
        "intervals": [
            {
                "id": i,
                "intervalPeriod": {
                    "start": _z(start + timedelta(minutes=schritt_min * i)),
                    "duration": f"PT{schritt_min}M",
                },
                "payloads": [{"type": typ, "values": [w]}],
            }
            for i, w in enumerate(werte)
        ],
    }


# ---------------------------------------------------------------------------
# Reine Hilfsfunktionen
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("roh,erwartet", [
    ("https://meine-eeg.at/OpenADR/3.1.1", "https://meine-eeg.at/OpenADR/3.1.1"),
    ("https://meine-eeg.at/OpenADR/3.1.1/", "https://meine-eeg.at/OpenADR/3.1.1"),
    ("https://meine-eeg.at/OpenADR/3.1.1/events?programID=ec_demand",
     "https://meine-eeg.at/OpenADR/3.1.1"),
    ("https://meine-eeg.at/OpenADR/3.1.1/programs/ec_feedin",
     "https://meine-eeg.at/OpenADR/3.1.1"),
    ("  http://192.168.1.5:8080  ", "http://192.168.1.5:8080"),
    ("ftp://x.at", None), ("meine-eeg.at", None), ("", None), (None, None),
])
def test_basis_url(roh, erwartet):
    assert oa.basis_url(roh) == erwartet


@pytest.mark.parametrize("roh,erwartet", [
    ("PT15M", 900), ("PT1H", 3600), ("P1D", 86400), ("PT1H30M", 5400),
    ("pt5m", 300), ("P1W", 604800), ("P9999Y", None), ("P", None), ("PT0S", None), (None, None),
])
def test_dauer(roh, erwartet):
    assert oa.dauer_s(roh) == erwartet


def test_reihe_static_vtn_viertelstunden():
    e = _static_event("ec_feedin", "OLS", [0.2, 0.5, 1.0])
    assert oa.reihe_aus_events([e], "OLS") == {V0: 0.2, V0 + 1: 0.5, V0 + 2: 1.0}
    # Ein anderer Typ im selben Event zählt nicht.
    assert oa.reihe_aus_events([e], "EXPORT_PRICE") == {}


def test_reihe_mit_kopf_und_stundenwerten():
    """OpenADR 3: Periode am Event, Intervalle ohne eigene folgen lückenlos."""
    e = {
        "programID": "ec_feedin",
        "intervalPeriod": {"start": _z(START), "duration": "PT1H"},
        "intervals": [
            {"id": 0, "payloads": [{"type": "OLS", "values": [0.4]}]},
            {"id": 1, "payloads": [{"type": "OLS", "values": [0.8]}]},
        ],
    }
    reihe = oa.reihe_aus_events([e], "OLS")
    assert [reihe[V0 + i] for i in range(8)] == [0.4] * 4 + [0.8] * 4
    assert len(reihe) == 8


def test_reihe_kurze_intervalle_werden_gemittelt():
    e = _static_event("ec_feedin", "OLS", [0.0, 0.3, 0.6], schritt_min=5)
    assert oa.reihe_aus_events([e], "OLS") == {V0: pytest.approx(0.3)}


def test_kleinere_prioritaet_gewinnt_der_rest_fuellt_auf():
    oeffentlich = _static_event("ec_feedin", "OLS", [0.5] * 4, prio=100, eid="a")
    mitglied = _static_event("ec_feedin", "OLS", [0.9] * 2, prio=50, eid="b")
    reihe = oa.reihe_aus_events([oeffentlich, mitglied], "OLS")
    assert [reihe[V0 + i] for i in range(4)] == [0.9, 0.9, 0.5, 0.5]


def test_preise_in_cent_werden_erkannt():
    """Haralds Beispieldaten: currency EUR, Werte um 22 — das sind ct/kWh."""
    reihe, war_ct = oa.preise_in_euro({V0: 22.268, V0 + 1: 18.0})
    assert war_ct and reihe == {V0: pytest.approx(0.22268), V0 + 1: pytest.approx(0.18)}
    reihe, war_ct = oa.preise_in_euro({V0: 0.12})
    assert not war_ct and reihe == {V0: 0.12}


def test_konstanter_wert():
    assert oa.konstanter_wert({V0: 0.1, V0 + 1: 0.1}, V0) == 0.1
    assert oa.konstanter_wert({V0: 0.1, V0 + 1: 0.2}, V0) is None
    # Vergangenes zählt nicht mit.
    assert oa.konstanter_wert({V0 - 1: 0.3, V0: 0.1}, V0) == 0.1
    # Ein Dauerwert, dessen einziges Intervall schon begonnen hat.
    assert oa.konstanter_wert({V0 - 5: 0.11}, V0) == 0.11
    assert oa.konstanter_wert({}, V0) is None


# ---------------------------------------------------------------------------
# Provider gegen einen statischen VTN
# ---------------------------------------------------------------------------


def _static_vtn(events: list[dict], programme: list[dict] | None = None):
    """Liefert wie lighttpd + index.json: immer ALLES, Parameter egal."""
    aufrufe: list[tuple[str, dict]] = []

    async def _get(url, params=None):
        aufrufe.append((url, params or {}))
        if url.endswith("/programs"):
            if programme is None:
                raise oa.OpenAdrFehler("Adresse nicht gefunden (HTTP 404)")
            return programme
        if url.endswith("/events"):
            return events
        raise oa.OpenAdrFehler("HTTP 404")

    return _get, aufrufe


def _provider(events, programme=None, quellen=(("EEG Wien", "https://vtn.at/oa"),)):
    p = oa.OpenAdrProvider(None, "temp", list(quellen))
    p._get, aufrufe = _static_vtn(events, programme)  # type: ignore[method-assign]
    return p, aufrufe


def _jetzt(monkeypatch, t=START):
    monkeypatch.setattr(oa, "_utcnow", lambda: t)


@pytest.mark.asyncio
async def test_static_vtn_programme_werden_selbst_getrennt(monkeypatch):
    _jetzt(monkeypatch)
    lang = 48 * 4
    p, aufrufe = _provider([
        _static_event("ec_feedin", "OLS", [0.3] * lang),
        _static_event("ec_feedin", "EXPORT_PRICE", [12.0] * lang),
        _static_event("ec_demand", "OLS", [0.7] * lang),
        _static_event("ec_demand", "PRICE", [0.15] * lang),
        _static_event("default-price", "PRICE", [99.0] * lang),
    ])
    assert await p.async_fetch() is not None
    assert p.letzter_fehler is None
    assert p.get_communities() == ["EEG Wien"]
    assert p.ols("EEG Wien", "einspeisung")[V0] == 0.3
    assert p.ols("EEG Wien", "bezug")[V0] == 0.7
    assert p.preis("EEG Wien", "einspeisung")[V0] == pytest.approx(0.12)
    assert p.preis("EEG Wien", "bezug")[V0] == pytest.approx(0.15)
    assert "ec_feedin: Preise als ct/kWh gelesen" in p.get_warnings("EEG Wien")
    # Der statische VTN ignoriert skip: dieselbe Seite beendet das Lesen.
    event_aufrufe = [a for a in aufrufe if a[0].endswith("/events")]
    assert len(event_aufrufe) == 2
    # Panel-Intervalle ohne saldoKwh (das Bedarfsdiagramm überspringt sie).
    assert "saldoKwh" not in p.get_intervals("EEG Wien")[0]


@pytest.mark.asyncio
async def test_programm_id_aus_programmliste(monkeypatch):
    """Weicht id vom programName ab, gilt die id aus /programs."""
    _jetzt(monkeypatch)
    p, _ = _provider(
        [_static_event("p-17", "OLS", [0.6] * 200)],
        programme=[{"id": "p-17", "programName": "ec_feedin"}],
    )
    await p.async_fetch()
    assert p.ols("EEG Wien", "einspeisung")[V0] == 0.6


@pytest.mark.asyncio
async def test_ohne_ols_ist_es_ein_fehler_und_der_cache_bleibt(monkeypatch):
    _jetzt(monkeypatch)
    p, _ = _provider([_static_event("ec_feedin", "OLS", [0.4] * 200)])
    await p.async_fetch()
    assert p.ols("EEG Wien", "einspeisung")[V0] == 0.4

    # Eine Stunde später liefert der VTN nichts Brauchbares.
    _jetzt(monkeypatch, START + timedelta(hours=1, minutes=1))
    p._get, _ = _static_vtn([])  # type: ignore[method-assign]
    assert await p.async_fetch() is not None
    assert p.letzter_fehler and "keine OLS" in p.letzter_fehler
    assert p.ols("EEG Wien", "einspeisung")[V0] == 0.4


@pytest.mark.asyncio
async def test_hoechstens_stuendlich_nach_fehlschlag_frueher(monkeypatch):
    _jetzt(monkeypatch)
    # Nur 6 h Vorlauf: gewarnt, aber trotzdem nicht öfter als stündlich.
    p, aufrufe = _provider([_static_event("ec_feedin", "OLS", [0.4] * 24)])
    await p.async_fetch()
    assert "reicht nur" in " ".join(p.get_warnings("EEG Wien"))
    n = len(aufrufe)
    _jetzt(monkeypatch, START + timedelta(minutes=50))
    await p.async_fetch()
    assert len(aufrufe) == n
    _jetzt(monkeypatch, START + timedelta(minutes=61))
    await p.async_fetch()
    assert len(aufrufe) > n

    # Kein Erfolg: nach 15 min wieder, nicht erst nach einer Stunde.
    _jetzt(monkeypatch)
    q, aufrufe_q = _provider([])
    await q.async_fetch()
    assert q.letzter_fehler
    n = len(aufrufe_q)
    _jetzt(monkeypatch, START + timedelta(minutes=10))
    await q.async_fetch()
    assert len(aufrufe_q) == n
    _jetzt(monkeypatch, START + timedelta(minutes=16))
    await q.async_fetch()
    assert len(aufrufe_q) > n


def test_quellen_nur_mit_name_und_adresse():
    config = {
        "peakshare_community": "EEG Wien", "openadr_url": "https://a.at/oa/",
        "peakshare_community_2": "BEG X", "openadr_url_2": "",
    }
    assert oa.quellen_aus_config(config) == [("EEG Wien", "https://a.at/oa")]


class _Preise:
    def __init__(self, reihen):
        self.reihen = reihen

    def preis(self, name, richtung):
        return self.reihen.get((name, richtung), {})


def test_konstante_preise_ueberlagern_variable_nicht():
    config = {
        "peakshare_community": "EEG Wien", "peakshare_price": 0.10,
        "peakshare_price_night": 0.08, "peakshare_bezug_price": 0.20,
    }
    prov = _Preise({
        ("EEG Wien", "einspeisung"): {V0: 0.12, V0 + 1: 0.12},
        ("EEG Wien", "bezug"): {V0: 0.15, V0 + 1: 0.18},
    })
    neu, hinweise = oa.tarife_ueberlagern(config, prov, START)
    assert neu["peakshare_price"] == 0.12
    assert neu["peakshare_price_night"] is None   # ein Dauerwert hat keine Nacht
    assert neu["peakshare_bezug_price"] == 0.20   # variabel → bleibt
    assert hinweise and "Bezugspreis" in hinweise[0]
    assert config["peakshare_price"] == 0.10      # Original unverändert


# ---------------------------------------------------------------------------
# Wo die OLS wirkt
# ---------------------------------------------------------------------------

OADR = {
    "eeg_demand_source": "openadr",
    "peakshare_community": "EEG Wien",
    "peakshare_share_pct": 100,
    "peakshare_price": 0.12,
}


def test_bedarfsquelle_und_flags():
    assert eeg_price.bedarfsquelle(OADR) == "openadr"
    (g,) = eeg_price.gemeinschaften_aus_config(OADR)
    assert g.ols and g.quote_tag is None
    (t,) = eeg_price.echte_tarife_aus_config(OADR)
    assert t["ols"] is True and "quote_tag" not in t


def test_ols_aufschlag_ist_mischpreis_je_viertelstunde():
    (g,) = eeg_price.gemeinschaften_aus_config(OADR)
    stamps = [START + timedelta(minutes=15 * i) for i in range(3)]
    ols = {"EEG Wien": {V0: 1.0, V0 + 1: 0.25}}   # dritte ohne OLS
    auf, diag = eeg_price.ols_aufschlag_reihe([g], ols, stamps, 0.08)
    assert auf == [pytest.approx(0.04), pytest.approx(0.01), 0.0]
    assert diag[0]["ols_min_pct"] == 25.0 and diag[0]["stunden"] == 2


def test_geldbewertung_nimmt_die_ols():
    viertel = int(MITTAG.timestamp() // 900)
    inputs = _inputs(
        eeg_tarife=[{"name": "EEG Wien", "anteil": 0.5, "tag": 0.12, "nacht": 0.12, "ols": True}],
        eeg_bedarf={"EEG Wien": {viertel: 0.4}},
    )
    erloes, eeg_kwh = sched._eeg_zuteilung(10.0, MITTAG, 0.06, inputs)
    # 5 kWh angeboten, 40 % aufgenommen = 2 kWh zu 12 ct, 8 kWh zu 6 ct.
    assert eeg_kwh == pytest.approx(2.0)
    assert erloes == pytest.approx(2 * 0.12 + 8 * 0.06)
    # Ohne OLS in dieser Viertelstunde: nichts aufgenommen, kein erfundener Erlös.
    leer = _inputs(eeg_tarife=inputs.eeg_tarife, eeg_bedarf={"EEG Wien": {}})
    assert sched._eeg_zuteilung(10.0, MITTAG, 0.06, leer) == (pytest.approx(0.6), 0.0)


def test_eeg_bezugspreis_mit_bezugs_ols():
    config = {**OADR, "peakshare_bezug_price": 0.10, "peakshare_share_pct": 50,
              "peakshare_bezug_ebene": "lokal"}
    v = [int(s.timestamp() // 900) for s in STAMPS]
    ols_bezug = {"EEG Wien": {v[0]: 1.0, v[1]: 0.5, v[2]: 0.0}}
    # eeg_bedarf (OLS der Einspeisung) darf hier nicht als Saldo gelesen werden.
    bedarf = {"EEG Wien": {x: 0.9 for x in v}}
    reihe, _ = sched.bezugsreihe_netzladen(
        config, STAMPS, 0.25, None, None, NETZ, None, None, bedarf,
        [0.5] * 4, [0.0] * 4, 4.0, ols_bezug,
    )
    lieferant = 0.25
    (g,) = sched.eeg_bezug_aus_config(config)
    netzanteil = NETZ.netznutzung * (1 - g["reduktion"]) + (
        NETZ.netzverlust if g["abgabenfrei"] else NETZ.ap - NETZ.netznutzung
    )
    eeg = g["preis"] + netzanteil
    assert reihe[0] == pytest.approx(0.5 * eeg + 0.5 * lieferant)
    assert reihe[1] == pytest.approx(0.25 * eeg + 0.75 * lieferant)
    assert reihe[2] == pytest.approx(lieferant)
    assert reihe[3] == pytest.approx(lieferant)   # keine OLS → Lieferant

    vorzug = sched.eeg_bezug_vorzug(config, STAMPS, bedarf, ols_bezug)
    assert vorzug[0] == pytest.approx(sched.EEG_BEZUG_VORZUG_MAX)
    assert vorzug[1] == pytest.approx(sched.EEG_BEZUG_VORZUG_MAX / 2)
    assert vorzug[2] == 0.0


def test_quellwechsel_und_namen_brauchen_reload():
    from custom_components.eeg_energy_optimizer import _requires_full_reload

    alt = {"eeg_demand_source": "peakshare", "peakshare_community": "A"}
    assert _requires_full_reload(alt, {**alt, "eeg_demand_source": "openadr"}) is True
    o = {**OADR, "openadr_url": "https://a.at"}
    assert _requires_full_reload(o, {**o, "openadr_url": "https://b.at"}) is True
    assert _requires_full_reload(o, {**o, "peakshare_community": "EEG Neu"}) is True
    assert _requires_full_reload(o, {**o, "peakshare_price": 0.2}) is False


# ---------------------------------------------------------------------------
# Feedbackrunde 26.11.2026
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("dauer", ["P9999Y", None])
def test_dauerwert_gilt_bis_auf_weiteres(dauer):
    """Profil: auch ein einzelner Dauerwert ist zulässig (OpenADR: P9999Y)."""
    periode = {"start": "2026-01-01T00:00:00Z"}
    if dauer:
        periode["duration"] = dauer
    e = {"programID": "ec_feedin", "intervals": [
        {"id": 0, "intervalPeriod": periode,
         "payloads": [{"type": "EXPORT_PRICE", "values": [0.11]}]}]}
    reihe = oa.reihe_aus_events([e], "EXPORT_PRICE", START)
    assert reihe[V0] == 0.11
    assert reihe[V0 + 6 * 96] == 0.11              # sechs Tage voraus
    assert min(reihe) >= V0 - 96                    # nicht ab Jänner ausgerollt
    assert oa.konstanter_wert(reihe, V0) == 0.11


def test_dauerwert_unterliegt_einer_reihe_mit_vorrang():
    dauer = {"programID": "ec_feedin", "priority": 100, "intervals": [
        {"id": 0, "intervalPeriod": {"start": _z(START), "duration": "P9999Y"},
         "payloads": [{"type": "OLS", "values": [0.5]}]}]}
    reihe = oa.reihe_aus_events(
        [dauer, _static_event("ec_feedin", "OLS", [0.9] * 2, prio=50)], "OLS", START)
    assert [reihe[V0 + i] for i in range(3)] == [0.9, 0.9, 0.5]


def test_einheit_mwh_aus_dem_deskriptor():
    assert oa.einheit_aus_deskriptoren(
        [{"payloadType": "PRICE", "units": "MWH", "currency": "EUR"}], "PRICE") == "MWH"
    reihe, war_ct = oa.preise_in_euro({V0: 90.0}, "MWH")
    assert reihe[V0] == pytest.approx(0.09) and not war_ct
    reihe, war_ct = oa.preise_in_euro({V0: 22.0}, "KWH")
    assert reihe[V0] == pytest.approx(0.22) and war_ct


@pytest.mark.asyncio
async def test_einheit_vom_programm(monkeypatch):
    _jetzt(monkeypatch)
    p, _ = _provider(
        [_static_event("ec_feedin", "OLS", [0.5] * 200),
         _static_event("ec_feedin", "EXPORT_PRICE", [95.0] * 200)],
        programme=[{"id": "ec_feedin", "programName": "ec_feedin", "payloadDescriptors": [
            {"payloadType": "EXPORT_PRICE", "units": "MWH", "currency": "EUR"}]}],
    )
    await p.async_fetch()
    assert p.preis("EEG Wien", "einspeisung")[V0] == pytest.approx(0.095)


@pytest.mark.asyncio
async def test_ohne_einspeise_ols_ist_es_ein_fehler(monkeypatch):
    """Nur ec_demand liefert: die Gemeinschaft wirkt nicht auf die Einspeisung."""
    _jetzt(monkeypatch)
    p, _ = _provider([_static_event("ec_demand", "OLS", [0.5] * 200)])
    await p.async_fetch()
    assert p.letzter_fehler and "ec_feedin: keine OLS ab jetzt" in p.letzter_fehler
    assert p.ols("EEG Wien", "bezug")[V0] == 0.5   # die Daten sind trotzdem da


@pytest.mark.asyncio
async def test_ein_ausfall_zieht_den_gesunden_vtn_nicht_mit(monkeypatch):
    _jetzt(monkeypatch)
    gut = [_static_event("ec_feedin", "OLS", [0.4] * 200)]
    aufrufe: list[str] = []

    async def _get(url, params=None):
        aufrufe.append(url)
        if "kaputt" in url:
            raise oa.OpenAdrFehler("HTTP 500")
        if url.endswith("/programs"):
            return []
        return gut

    p = oa.OpenAdrProvider(None, "temp", [("A", "https://gut.at/oa"), ("B", "https://kaputt.at/oa")])
    p._get = _get  # type: ignore[method-assign]
    await p.async_fetch()
    assert p.letzter_fehler and p.letzter_fehler.startswith("B:")
    assert p.ols("A", "einspeisung")[V0] == 0.4
    aufrufe.clear()
    _jetzt(monkeypatch, START + timedelta(minutes=20))
    await p.async_fetch()
    assert aufrufe and all("kaputt" in u for u in aufrufe)   # nur B erneut


def test_bilanz_liest_nur_werte_derselben_art():
    """Quellwechsel am selben Tag: Saldo-kWh werden nicht als Quote gelesen."""
    from custom_components.eeg_energy_optimizer.bilanz import EnergieBilanz

    t1, t2 = MITTAG, MITTAG + timedelta(minutes=15)
    ist = [{"t": t1.isoformat()}, {"t": t2.isoformat()}]
    roh = [{"eeg": {"EEG Wien": 7.5}},                          # PeakShare-Saldo
           {"eeg": {"EEG Wien": 0.4}, "eeg_art": "ols"}]       # OpenADR-Quote
    inputs = _inputs(eeg_tarife=[{"name": "EEG Wien", "anteil": 1.0, "tag": 0.12,
                                  "nacht": 0.12, "ols": True}])
    neu = EnergieBilanz._inputs_fuer(None, ist, roh, inputs)
    assert neu.eeg_bedarf == {"EEG Wien": {int(t2.timestamp() // 900): 0.4}}
    alt = _inputs(eeg_tarife=[{"name": "EEG Wien", "anteil": 1.0, "tag": 0.12, "nacht": 0.12}])
    assert EnergieBilanz._inputs_fuer(None, ist, roh, alt).eeg_bedarf == {
        "EEG Wien": {int(t1.timestamp() // 900): 7.5}}


# ---------------------------------------------------------------------------
# Mehrere Werte je Intervall, Schleifen, doppelte ids — Haralds Test-VTN
# (https://friends.ccbib.org/ec_test/OpenADR/3.1/, Stand 29.11.2026)
# ---------------------------------------------------------------------------

import json
from pathlib import Path

_FIX = Path(__file__).parent / "fixtures" / "openadr"
WIEN = timezone(timedelta(hours=1))


def _profil_event(werte, start, intervall_dauer="P1D", event_dauer=None, typ="OLS"):
    e = {
        "id": "x", "programID": "ec_feedin", "priority": 100,
        "intervals": [{
            "id": 0,
            "intervalPeriod": {"start": start.isoformat(), "duration": intervall_dauer},
            "payloads": [{"type": typ, "values": werte}],
        }],
    }
    if event_dauer:
        e["duration"] = event_dauer
    return e


def test_mehrere_werte_teilen_das_intervall_auf():
    tag = datetime(2026, 11, 29, tzinfo=WIEN)
    werte = [i / 100 for i in range(96)]
    reihe = oa.reihe_aus_events([_profil_event(werte, tag)], "OLS", jetzt=tag)
    v0 = int(tag.timestamp() // 900)
    assert [reihe[v0 + i] for i in range(96)] == pytest.approx(werte)
    assert len(reihe) == 96


def test_stundenwerte_als_array_gelten_je_vier_viertelstunden():
    tag = datetime(2026, 11, 29, tzinfo=WIEN)
    reihe = oa.reihe_aus_events([_profil_event([0.1 * (i % 10) for i in range(24)], tag)],
                                "OLS", jetzt=tag)
    v0 = int(tag.timestamp() // 900)
    assert [reihe[v0 + i] for i in range(8)] == pytest.approx([0.0] * 4 + [0.1] * 4)
    assert len(reihe) == 96


def test_schleife_wiederholt_das_tagesprofil_bis_heute():
    """P1D-Profil vom 01.01. unter einem Event mit P2Y gilt auch heute."""
    anfang = datetime(2026, 1, 1, tzinfo=WIEN)
    werte = [0.0] * 48 + [1.0] * 48
    jetzt = datetime(2026, 11, 29, 21, 0, tzinfo=timezone.utc)
    reihe = oa.reihe_aus_events([_profil_event(werte, anfang, event_dauer="P2Y")], "OLS", jetzt)
    heute = int(datetime(2026, 11, 30, tzinfo=WIEN).timestamp() // 900)
    assert [reihe[heute + i] for i in (0, 47, 48, 95)] == [0.0, 0.0, 1.0, 1.0]
    # Ausgerollt nur über das Fenster: gestern bis eine Woche voraus.
    assert min(reihe) * 900 >= jetzt.timestamp() - 86400 - 900
    assert max(reihe) * 900 < jetzt.timestamp() + 7 * 86400
    # Die Vergangenheit vor dem Fenster rollen wir nicht aus.
    assert int(anfang.timestamp() // 900) not in reihe


def test_schleife_endet_mit_dem_event():
    anfang = datetime(2026, 11, 27, tzinfo=WIEN)
    jetzt = datetime(2026, 11, 28, 12, tzinfo=WIEN)
    reihe = oa.reihe_aus_events(
        [_profil_event([0.5] * 96, anfang, event_dauer="P3D")], "OLS", jetzt)
    ende = int(datetime(2026, 11, 30, tzinfo=WIEN).timestamp() // 900)
    assert ende - 1 in reihe and ende not in reihe


def test_kuerzere_event_dauer_schneidet_ab():
    anfang = datetime(2026, 11, 29, tzinfo=WIEN)
    reihe = oa.reihe_aus_events(
        [_profil_event([0.5] * 96, anfang, event_dauer="PT6H")], "OLS", anfang)
    assert len(reihe) == 24


def test_ohne_event_dauer_keine_schleife():
    anfang = datetime(2026, 11, 20, tzinfo=WIEN)
    reihe = oa.reihe_aus_events([_profil_event([0.5] * 96, anfang)], "OLS",
                                datetime(2026, 11, 29, tzinfo=WIEN))
    assert len(reihe) == 96 and min(reihe) == int(anfang.timestamp() // 900)


def test_schleife_mit_mehreren_intervallen():
    """Zwei 12-h-Intervalle (eigene Perioden) bilden zusammen den Tag."""
    anfang = datetime(2026, 11, 1, tzinfo=WIEN)
    e = {
        "programID": "ec_feedin", "duration": "P1M",
        "intervals": [
            {"id": 0, "intervalPeriod": {"start": anfang.isoformat(), "duration": "PT12H"},
             "payloads": [{"type": "OLS", "values": [0.2]}]},
            {"id": 1, "intervalPeriod": {"start": (anfang + timedelta(hours=12)).isoformat(),
                                         "duration": "PT12H"},
             "payloads": [{"type": "OLS", "values": [0.8]}]},
        ],
    }
    jetzt = datetime(2026, 11, 29, 8, tzinfo=WIEN)
    reihe = oa.reihe_aus_events([e], "OLS", jetzt)
    tag = int(datetime(2026, 11, 29, tzinfo=WIEN).timestamp() // 900)
    assert reihe[tag] == 0.2 and reihe[tag + 48] == 0.8
    # P1M ab 01.11. endet am 01.12.
    dez = int(datetime(2026, 12, 1, tzinfo=WIEN).timestamp() // 900)
    assert dez - 1 in reihe and dez not in reihe


@pytest.mark.parametrize("start,roh,erwartet", [
    (datetime(2026, 1, 1, tzinfo=WIEN), "P2Y", datetime(2028, 1, 1, tzinfo=WIEN)),
    (datetime(2026, 1, 31, tzinfo=WIEN), "P1M", datetime(2026, 2, 28, tzinfo=WIEN)),
    (datetime(2026, 11, 1, tzinfo=WIEN), "P1M2DT3H", datetime(2026, 12, 3, 3, tzinfo=WIEN)),
    (datetime(2026, 11, 1, tzinfo=WIEN), "PT6H", datetime(2026, 11, 1, 6, tzinfo=WIEN)),
    (datetime(2026, 11, 1, tzinfo=WIEN), "P", None),
    (datetime(2026, 11, 1, tzinfo=WIEN), None, None),
])
def test_plus_dauer(start, roh, erwartet):
    assert oa.plus_dauer(start, roh) == erwartet


def test_ols_unter_percent_bleibt_ein_anteil():
    """OpenADR 3: OLS ist 0..1, auch mit ``units: PERCENT`` — nichts umrechnen."""
    e = _profil_event([0.5] * 96, datetime(2026, 11, 29, tzinfo=WIEN))
    e["payloadDescriptors"] = [{"payloadType": "OLS", "units": "PERCENT"}]
    reihe = oa.reihe_aus_events([e], "OLS", datetime(2026, 11, 29, tzinfo=WIEN))
    assert set(reihe.values()) == {0.5}


@pytest.mark.asyncio
async def test_gleiche_id_verschiedener_inhalt_beide_gelesen(monkeypatch):
    _jetzt(monkeypatch)
    a = _static_event("ec_demand", "OLS", [0.7] * 200, eid="ec_demand_price")
    b = _static_event("ec_demand", "PRICE", [0.15] * 200, eid="ec_demand_price")
    f = _static_event("ec_feedin", "OLS", [0.3] * 200)
    p, aufrufe = _provider([a, b, f])
    await p.async_fetch()
    assert p.ols("EEG Wien", "bezug")[V0] == 0.7
    assert p.preis("EEG Wien", "bezug")[V0] == pytest.approx(0.15)
    # Die wiederholte Seite des statischen VTN beendet das Lesen trotzdem.
    assert len([u for u, _ in aufrufe if u.endswith("/events")]) == 2


@pytest.mark.asyncio
async def test_haralds_test_vtn(monkeypatch):
    """Die echten Events von friends.ccbib.org/ec_test (29.11.2026)."""
    events = json.loads((_FIX / "ccbib_ec_test_events.json").read_text(encoding="utf-8"))
    programme = json.loads((_FIX / "ccbib_ec_test_programs.json").read_text(encoding="utf-8"))
    jetzt = datetime(2026, 11, 29, 20, 0, tzinfo=timezone.utc)
    _jetzt(monkeypatch, jetzt)
    p, _ = _provider(events, programme)
    await p.async_fetch()
    assert p.letzter_fehler is None
    morgen = datetime(2026, 11, 30, tzinfo=WIEN)
    v = int(morgen.timestamp() // 900)
    ein = p.ols("EEG Wien", "einspeisung")
    bez = p.ols("EEG Wien", "bezug")
    # Einspeise-Quote: nachts 1, Mittagsdelle bis 0,5 (Index 48 = 12:00).
    assert [ein[v + i] for i in (0, 47, 48, 54, 64)] == pytest.approx([1.0, 1.0, 0.9, 0.5, 1.0])
    # Versorgungsquote: nachts 0, mittags 1.
    assert [bez[v + i] for i in (0, 32, 48, 72, 73)] == pytest.approx([0.0, 0.1, 1.0, 0.1, 0.0])
    # Reicht eine Woche voraus.
    assert max(ein) * 900 >= jetzt.timestamp() + 6 * 86400
    assert p.preis("EEG Wien", "einspeisung")[v] == pytest.approx(0.13)
    assert p.preis("EEG Wien", "bezug")[v] == pytest.approx(0.15)
    assert not any("ct/kWh" in w for w in p.get_warnings("EEG Wien"))


# ---------------------------------------------------------------------------
# Sicherheits-Review M2/N5 (13.12.2026): ein fehlerhafter oder fremder VTN
# darf weder die Ereignisschleife blockieren noch die Abfrage umlenken.
# ---------------------------------------------------------------------------


def _ein_intervall(dauer: str, werte=(0.5,), start=START, event_dauer=None) -> dict:
    e = {
        "programID": "ec_feedin",
        "intervals": [{
            "id": 0,
            "intervalPeriod": {"start": _z(start), "duration": dauer},
            "payloads": [{"type": "OLS", "values": list(werte)}],
        }],
    }
    if event_dauer:
        e["duration"] = event_dauer
    return e


@pytest.mark.parametrize("dauer", ["P30000D", "P1000000D", "P100000W"])
def test_lange_dauer_wird_aufs_fenster_geschnitten(dauer):
    import time

    t0 = time.perf_counter()
    reihe = oa.reihe_aus_events([_ein_intervall(dauer)], "OLS", START)
    assert time.perf_counter() - t0 < 1.0
    # Fenster jetzt − 1 d … jetzt + 7 d: 8 Tage Viertelstunden, nicht mehr.
    assert len(reihe) <= 8 * 96 + 1
    assert set(reihe.values()) == {0.5}
    assert V0 in reihe and V0 + 7 * 96 - 1 in reihe


def test_ueberlauf_der_dauer_wird_nicht_zur_ausnahme():
    for dauer in ("P9999999D", "P" + "9" * 400 + "D"):
        reihe = oa.reihe_aus_events([_ein_intervall(dauer)], "OLS", START)
        assert len(reihe) <= 8 * 96 + 1
    # Event-Dauer jenseits des Jahres 9999: „unbegrenzt“, keine Ausnahme.
    reihe = oa.reihe_aus_events(
        [_ein_intervall("P1D", [0.1 * (i % 10) for i in range(96)], event_dauer="P9999Y")],
        "OLS", START,
    )
    assert len(reihe) >= 7 * 96


def test_zu_viele_werte_je_intervall_werden_uebergangen():
    reihe = oa.reihe_aus_events(
        [_ein_intervall("P1D", [0.5] * (oa.WERTE_JE_INTERVALL_MAX + 1))], "OLS", START
    )
    assert reihe == {}


def test_winzige_schleifenperiode_wird_nicht_ausgerollt():
    import time

    t0 = time.perf_counter()
    reihe = oa.reihe_aus_events(
        [_ein_intervall("PT0.001S", event_dauer="P2Y")], "OLS", START
    )
    assert time.perf_counter() - t0 < 1.0
    assert len(reihe) <= 1


def test_rasterbudget_gilt_ueber_alle_events():
    """Viele Events mit je einer Woche — es wird nach dem Budget aufgehört."""
    import time

    events = [
        {**_ein_intervall("P7D"), "id": f"e{i}", "priority": i}
        for i in range(400)
    ]
    t0 = time.perf_counter()
    oa.reihe_aus_events(events, "OLS", START)
    assert time.perf_counter() - t0 < 2.0


async def test_ausnahme_der_auswertung_wird_openadr_fehler(monkeypatch):
    p = oa.OpenAdrProvider(None, "temp", [("EEG Wien", "https://vtn.example")])
    p._get, _ = _static_vtn([_ein_intervall("PT15M")])  # type: ignore[method-assign]

    def kaputt(*args, **kwargs):
        raise OverflowError("date value out of range")

    monkeypatch.setattr(oa, "reihe_aus_events", kaputt)
    with pytest.raises(oa.OpenAdrFehler) as info:
        await p.abrufen_einzeln("https://vtn.example", START)
    assert "OverflowError" in info.value.grund
    # async_fetch behält dann den Cache und meldet den Grund.
    await p.async_fetch()
    assert "OverflowError" in (p.letzter_fehler or "")


@pytest.mark.parametrize("von,location,erwartet", [
    ("https://vtn.example/OpenADR/3.1/events", "/OpenADR/3.1/events/",
     "https://vtn.example/OpenADR/3.1/events/"),
    ("https://vtn.example/a/events", "events/", "https://vtn.example/a/events/"),
    ("http://vtn.example/events", "https://vtn.example/events",
     "https://vtn.example/events"),
    ("https://vtn.example/events", "https://VTN.example/events/",
     "https://VTN.example/events/"),
    ("https://vtn.example/events", "http://192.168.1.1/admin", None),
    ("https://vtn.example/events", "http://localhost:8123/api/", None),
    ("https://vtn.example/events", "https://vtn.example:8443/events", None),
    # Derselbe Host über http (Webserver hinter Proxy): erlaubt, kein Ausbruch.
    ("https://vtn.example/events", "http://vtn.example/events/", "http://vtn.example/events/"),
    ("https://vtn.example/events", "http://vtn.example:8080/events", None),
    ("https://vtn.example/events", "https://evil@169.254.169.254/", None),
    ("https://vtn.example/events", "//supervisor/core", None),
    ("https://vtn.example/events", "file:///etc/passwd", None),
    ("https://vtn.example/events", "https://vtn.example:99999/x", None),
    ("https://vtn.example/events", "", None),
    ("https://vtn.example/events", None, None),
])
def test_weiterleitung_nur_auf_denselben_host(von, location, erwartet):
    assert oa.weiterleitung_erlaubt(von, location) == erwartet


class _Antwort:
    def __init__(self, status=200, body=b"[]", headers=None):
        self.status = status
        self.headers = headers or {}
        self._body = body

        class _Inhalt:
            async def iter_chunked(_self, n):
                for i in range(0, len(body), n):
                    yield body[i:i + n]

        self.content = _Inhalt()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Sitzung:
    def __init__(self, antworten):
        self.antworten = list(antworten)
        self.aufrufe = []

    def get(self, url, **kwargs):
        self.aufrufe.append((url, kwargs))
        return self.antworten.pop(0)


def _mit_sitzung(monkeypatch, antworten):
    sitzung = _Sitzung(antworten)
    monkeypatch.setattr(oa, "async_get_clientsession", lambda hass: sitzung)
    return oa.OpenAdrProvider(None, "temp", []), sitzung


async def test_get_folgt_keiner_weiterleitung_ins_heimnetz(monkeypatch):
    p, sitzung = _mit_sitzung(monkeypatch, [
        _Antwort(302, headers={"Location": "http://192.168.1.1/"}),
    ])
    with pytest.raises(oa.OpenAdrFehler) as info:
        await p._get("https://vtn.example/events", {"programID": "ec_feedin"})
    assert "Weiterleitung" in info.value.grund
    assert len(sitzung.aufrufe) == 1
    assert sitzung.aufrufe[0][1]["allow_redirects"] is False


async def test_get_folgt_weiterleitung_auf_demselben_host(monkeypatch):
    p, sitzung = _mit_sitzung(monkeypatch, [
        _Antwort(301, headers={"Location": "/events/"}),
        _Antwort(200, body=b'[{"id": 1}]'),
    ])
    assert await p._get("https://vtn.example/events", {"programID": "x"}) == [{"id": 1}]
    assert sitzung.aufrufe[1][0] == "https://vtn.example/events/"
    # Das Ziel trägt keine eigene Abfrage: die Parameter gehen mit.
    assert sitzung.aufrufe[1][1]["params"] == {"programID": "x"}


async def test_get_hoert_nach_zu_vielen_weiterleitungen_auf(monkeypatch):
    p, sitzung = _mit_sitzung(monkeypatch, [
        _Antwort(302, headers={"Location": f"/r{i}"}) for i in range(oa.WEITERLEITUNG_MAX + 1)
    ])
    with pytest.raises(oa.OpenAdrFehler):
        await p._get("https://vtn.example/events")
    assert len(sitzung.aufrufe) == oa.WEITERLEITUNG_MAX + 1


async def test_get_begrenzt_die_antwortgroesse(monkeypatch):
    gross = b"[" + b"0," * (oa.ANTWORT_MAX_BYTES // 2) + b"0]"
    p, _ = _mit_sitzung(monkeypatch, [_Antwort(200, body=gross)])
    with pytest.raises(oa.OpenAdrFehler) as info:
        await p._get("https://vtn.example/events")
    assert "zu groß" in info.value.grund
    # Schon die angekündigte Länge genügt zum Abbruch.
    p, _ = _mit_sitzung(monkeypatch, [
        _Antwort(200, body=b"[]", headers={"Content-Length": str(oa.ANTWORT_MAX_BYTES + 1)}),
    ])
    with pytest.raises(oa.OpenAdrFehler):
        await p._get("https://vtn.example/events")
