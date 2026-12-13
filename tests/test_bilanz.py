"""Tests für die Energiebilanz — was die PV bringt, was davon die Optimierung ist.

Der wichtigste Test steht am Ende: Fährt die Anlage Standardbetrieb, MUSS der
ausgewiesene Optimierungs-Vorteil gegen null gehen. Er ist die eingebaute
Selbstprüfung des Verfahrens — jede Abweichung dort ist Modellfehler.
"""

from datetime import datetime, timedelta, timezone

import pytest

from custom_components.eeg_energy_optimizer import bilanz as bilanz_modul
from custom_components.eeg_energy_optimizer.bilanz import (
    SLOT_SEKUNDEN,
    EnergieBilanz,
)
from custom_components.eeg_energy_optimizer.schedule import ScheduleInputs

TAG = "2026-08-27"


def _inputs(**ueberschreiben):
    """Fahrplan-Inputs, wie sie die Bewertung braucht (Traun-nahe Zahlen)."""
    start = datetime(2026, 8, 27, 0, 0)
    basis = dict(
        start=start,
        time_res_s=SLOT_SEKUNDEN,
        timestamps=[start],
        consumption_kw=[0.4],
        production_kw=[0.0],
        min_production_kw=None,
        worst_case_factor=1.0,
        battery_free_kwh=7.5,
        battery_capacity_kwh=15.0,
        battery_power_limit_kw=5.0,
        soc_pct=50.0,
        ac_limit_kw=10.0,
        feedin_limit_kw=9.5,
        feedin_price=0.06146,
        feedin_price_night=None,
        night_start_hour=20,
        night_end_hour=6,
        consumption_price=0.26,
        battery_cost=0.01,
        min_soc_pct=5.0,
    )
    basis.update(ueberschreiben)
    return ScheduleInputs(**basis)


@pytest.fixture(autouse=True)
def _echte_zeitquelle(monkeypatch):
    """``homeassistant.util.dt`` ist in den Tests ein MagicMock — dessen
    ``strftime`` liefert keinen String, und der Tageswechsel liefe ins Leere.
    Hier gilt deshalb: lokale Zeit = die uebergebene Zeit."""
    monkeypatch.setattr(bilanz_modul, "_jetzt_lokal", lambda now_utc: now_utc)


def _bilanz(config=None):
    """EnergieBilanz ohne Home Assistant — nur die Rechenwege werden geprüft."""
    b = EnergieBilanz.__new__(EnergieBilanz)
    b._hass = None
    b._entry_id = "test"
    b._config = config or {}
    b._store = None
    b._vs_store = None
    b._archiv_store = None
    b._archiv_dirty = False
    b._letzte_sicherung = None
    b._viertelstunden = {}
    b._vs_dirty = False
    b._heute = {"datum": TAG, "slots": {}}
    b._offen = []
    b._tage = {}
    b._monate = {}
    b._letzter_takt_utc = None
    b._dirty = False
    b._erster_takt = True
    b._rueckwaerts_seit = None
    b._quellen = None
    return b


def _slot(**werte):
    slot = bilanz_modul._leerer_slot()
    slot.update(werte)
    return slot


def _tag_mit(slots: dict[int, dict], datum: str = TAG) -> dict:
    return {"datum": datum, "slots": {str(k): v for k, v in slots.items()}}


# ---------------------------------------------------------------------------
# Aufzeichnung
# ---------------------------------------------------------------------------


def test_energie_wird_als_rechteck_gebucht():
    b = _bilanz()
    b._erster_takt = False
    b._letzter_takt_utc = None
    now = datetime(2026, 8, 27, 12, 5, tzinfo=timezone.utc)

    # 2 kW Einspeisung über 30 Sekunden = 0,0167 kWh
    b._summiere(
        "48",
        {"pv": 3.0, "haus": 1.0, "netz": 2.0, "batterie": 0.0, "soc": 61.0},
        30.0,
        "Ein",
        None,
        now,
    )
    slot = b._heute["slots"]["48"]

    assert slot["export"] == pytest.approx(2.0 * 30 / 3600)
    assert slot["bezug"] == 0.0
    assert slot["pv"] == pytest.approx(3.0 * 30 / 3600)
    assert slot["soc_a"] == 61.0 and slot["soc_e"] == 61.0
    assert slot["ein_s"] == 30.0


def test_netzbezug_und_entladung_landen_in_eigenen_feldern():
    b = _bilanz()
    now = datetime(2026, 8, 27, 21, 0, tzinfo=timezone.utc)
    b._summiere(
        "84",
        {"pv": 0.0, "haus": 0.6, "netz": -0.6, "batterie": -1.5, "soc": 40.0},
        60.0,
        "Aus",
        None,
        now,
    )
    slot = b._heute["slots"]["84"]

    assert slot["bezug"] == pytest.approx(0.6 / 60)
    assert slot["export"] == 0.0
    assert slot["entladen"] == pytest.approx(1.5 / 60)
    assert slot["laden"] == 0.0
    # Modus Aus zählt Zeit, aber nicht als Ein-Zeit.
    assert slot["s"] == 60.0 and slot["ein_s"] == 0.0


async def test_grosse_luecke_wird_nicht_hochgerechnet():
    """Nach einem Neustart darf kein Takt eine Stunde Energie erfinden."""
    b = _bilanz()
    b._erster_takt = False
    b._letzter_takt_utc = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
    b._lies_messwerte = lambda: {
        "pv": 5.0, "haus": 1.0, "netz": 4.0, "batterie": 0.0, "soc": 60.0
    }

    # Eine ganze Stunde spaeter — weit ueber MAX_TAKT_SEKUNDEN.
    await b.async_update("Ein", datetime(2026, 8, 27, 11, 0, tzinfo=timezone.utc))

    assert b._heute["slots"] == {}, "Die Luecke darf keine Energie erzeugen"

    # Der naechste normale Takt zaehlt dann wieder.
    await b.async_update("Ein", datetime(2026, 8, 27, 11, 0, 30, tzinfo=timezone.utc))

    assert b._heute["slots"], "Nach der Luecke muss es normal weitergehen"


# ---------------------------------------------------------------------------
# Tageswechsel
# ---------------------------------------------------------------------------


async def test_tag_wartet_auf_die_fahrplan_daten():
    """Nach einem Neustart ueber die 04:00-Grenze fehlen die Tarife noch.

    Der Vortag darf dann NICHT unbewertet ins Archiv wandern — sonst fehlt
    ihm dauerhaft der Einspeiseerloes. Er wartet, bis die Inputs da sind.
    """
    b = _bilanz()
    b._erster_takt = False
    b._letzter_takt_utc = None
    b._heute = _tag_mit(
        {48: _slot(export=2.0, basis=0.10, kwp=0.26, s=900.0)}, datum="2026-08-26"
    )
    b._lies_messwerte = lambda: {
        "pv": 0.0, "haus": 0.2, "netz": -0.2, "batterie": 0.0, "soc": 50.0
    }

    # Erster Takt am neuen Bilanztag (04:00), noch ohne Fahrplan-Inputs.
    await b.async_update("Ein", datetime(2026, 8, 27, 4, 0, 30, tzinfo=timezone.utc), None)

    assert "2026-08-26" not in b._tage, "Ohne Tarife darf nichts archiviert werden"
    assert len(b._offen) == 1, "Der Vortag muss warten"
    assert b._heute["datum"] == "2026-08-27", "Der neue Tag laeuft trotzdem"

    # Eine Minute spaeter steht der Fahrplan.
    await b.async_update(
        "Ein", datetime(2026, 8, 27, 4, 1, 30, tzinfo=timezone.utc), _inputs()
    )

    assert b._offen == [], "Jetzt ist der Vortag abgeschlossen"
    assert b._tage["2026-08-26"]["erloes"] == pytest.approx(0.20, abs=1e-3), (
        "Mit Tarifen muss der Einspeiseerloes drinstehen"
    )


async def test_wartender_tag_wird_nach_zwei_tagen_notgeschlossen():
    """Kommt nie ein Fahrplan, darf die Warteschlange nicht ewig wachsen."""
    b = _bilanz()
    b._erster_takt = False
    b._letzter_takt_utc = None
    b._offen = [
        _tag_mit({48: _slot(haus=1.0, kwp=0.26, s=900.0)}, datum="2026-08-20")
    ]
    b._lies_messwerte = lambda: None

    await b.async_update("Ein", datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc), None)

    assert b._offen == []
    assert "2026-08-20" in b._tage
    # Der gemessene Teil steht auch ohne Tarife.
    assert b._tage["2026-08-20"]["vermieden"] == pytest.approx(0.26)


def test_wartende_tage_werden_mitgespeichert():
    """Sonst waere der wartende Tag nach dem naechsten Neustart weg —
    und der Neustart ist gerade der Grund, warum er wartet."""
    quelle = (
        __import__("pathlib").Path(bilanz_modul.__file__)
    ).read_text(encoding="utf-8")

    assert '"offen": self._offen' in quelle, "offen fehlt beim Speichern"
    assert 'stored.get("offen")' in quelle, "offen fehlt beim Laden"


# ---------------------------------------------------------------------------
# Bilanztag 04:00–04:00
# ---------------------------------------------------------------------------


def test_bilanztag_beginnt_um_vier():
    """03:59 gehoert noch zum Vortag, 04:00 beginnt der neue Tag."""
    assert bilanz_modul.bilanz_datum(datetime(2026, 8, 27, 3, 59)) == "2026-08-26"
    assert bilanz_modul.bilanz_datum(datetime(2026, 8, 27, 4, 0)) == "2026-08-27"
    assert bilanz_modul.slot_index(datetime(2026, 8, 27, 4, 0)) == 0
    assert bilanz_modul.slot_index(datetime(2026, 8, 27, 12, 0)) == 32
    assert bilanz_modul.slot_index(datetime(2026, 8, 28, 3, 45)) == 95


async def test_nacht_entladung_bleibt_im_selben_bilanztag():
    """Ein Takt um 02:00 bucht in den Tag, der am Vortag um 04:00 begann —
    Abend und Nacht-Entladung gehoeren zusammen, nicht in zwei Tage."""
    b = _bilanz()
    b._erster_takt = False
    b._letzter_takt_utc = datetime(2026, 8, 28, 1, 59, 30, tzinfo=timezone.utc)
    b._lies_messwerte = lambda: {
        "pv": 0.0, "haus": 0.3, "netz": 2.0, "batterie": -2.3, "soc": 40.0
    }

    await b.async_update("Ein", datetime(2026, 8, 28, 2, 0, 0, tzinfo=timezone.utc))

    assert b._heute["datum"] == TAG, "Kalender sagt 28.08., der Bilanztag ist der 27."
    assert "88" in b._heute["slots"], "02:00 ist die 88. Viertelstunde seit 04:00"
    assert b._offen == []


def test_als_slots_traegt_die_uhrzeit_ab_vier_und_nach_index():
    b = _bilanz()
    paare = [(0, _slot(s=900.0)), (88, _slot(s=900.0))]

    ist = b._als_slots(paare, TAG)

    assert ist[0]["t"] == "2026-08-27T04:00:00"
    # Index, nicht Position: ein Tag mit Luecken bleibt auf der Uhr.
    assert ist[1]["t"] == "2026-08-28T02:00:00"


def test_alte_aufzeichnung_wird_auf_den_bilanztag_umsortiert():
    """Vor der Umstellung begann der Tag um Mitternacht: Slots 0–15 gehoeren
    zum Vortag (dort ans Ende), der Rest rueckt um 16 nach vorn. Was schon
    als Kalendertag bewertet im Archiv liegt, wird nicht noch einmal gezaehlt."""
    b = _bilanz()
    b._tage = {"2026-08-25": {"pv_ersparnis": 1.0}}
    b._offen = [{"datum": "2026-08-26",
                 "slots": {"4": _slot(haus=0.1), "20": _slot(haus=0.2)}}]
    b._heute = {"datum": "2026-08-27",
                "slots": {"8": _slot(haus=0.3), "48": _slot(haus=0.4)}}

    b._migriere_auf_bilanztag()

    # Slot 4 vom 26. (01:00) gehoerte zum 25. — der ist archiviert: verworfen.
    # Slot 20 vom 26. (05:00) → 26., Index 4. Slot 8 vom 27. (02:00) → 26., Index 88.
    assert len(b._offen) == 1 and b._offen[0]["datum"] == "2026-08-26"
    assert set(b._offen[0]["slots"]) == {"4", "88"}
    assert b._offen[0]["slots"]["88"]["haus"] == 0.3
    assert b._offen[0]["start"] == bilanz_modul.BILANZTAG_START_STUNDE
    # Slot 48 vom 27. (12:00) → 27., Index 32; der 27. ist der laufende Tag.
    assert b._heute["datum"] == "2026-08-27"
    assert set(b._heute["slots"]) == {"32"}
    assert b._dirty is True


def test_neue_aufzeichnung_bleibt_bei_der_migration_unberuehrt():
    b = _bilanz()
    b._heute = bilanz_modul._leerer_tag("2026-08-27")
    b._heute["slots"]["5"] = _slot(haus=0.1)

    b._migriere_auf_bilanztag()

    assert set(b._heute["slots"]) == {"5"}
    assert b._offen == []


def test_zeitraum_schluessel_folgt_dem_bilanztag():
    """Um 02:00 am 1. Oktober laeuft noch der September-Tag."""
    b = _bilanz()
    b._heute = bilanz_modul._leerer_tag("2026-09-30")
    assert b.zeitraum_schluessel(datetime(2026, 10, 1, 2, 0)) == ("2026-09", "2026")
    b._heute = bilanz_modul._leerer_tag("")
    assert b.zeitraum_schluessel(datetime(2026, 10, 1, 2, 0)) == ("2026-09", "2026")
    assert b.zeitraum_schluessel(datetime(2026, 10, 1, 5, 0)) == ("2026-10", "2026")


# ---------------------------------------------------------------------------
# Ersparnis durch PV
# ---------------------------------------------------------------------------


def test_eigenverbrauch_wird_mit_dem_bezugspreis_bewertet():
    """Was nicht aus dem Netz kam, hätte gekauft werden müssen."""
    b = _bilanz()
    # Eine Viertelstunde: 1 kWh Hauslast, davon 0,25 kWh aus dem Netz.
    tag = _tag_mit({
        48: _slot(pv=2.0, haus=1.0, bezug=0.25, export=0.75, kwp=0.26, s=900.0),
    })

    ergebnis = b.bewerte_tag(tag, None)

    assert ergebnis["eigen_kwh"] == pytest.approx(0.75)
    assert ergebnis["vermieden"] == pytest.approx(0.75 * 0.26)
    # Ohne Inputs gibt es keinen Einspeiseerlös — nur der gemessene Teil.
    assert ergebnis["pv_ersparnis"] == pytest.approx(0.75 * 0.26)


def test_batterieentladung_zaehlt_als_eigenverbrauch():
    """Strom aus der Batterie war vorher PV — er zählt zur Ersparnis."""
    b = _bilanz()
    tag = _tag_mit({
        84: _slot(pv=0.0, haus=0.5, bezug=0.0, entladen=0.55, kwp=0.26, s=900.0),
    })

    ergebnis = b.bewerte_tag(tag, None)

    assert ergebnis["eigen_kwh"] == pytest.approx(0.5)
    assert ergebnis["vermieden"] == pytest.approx(0.5 * 0.26)


def test_einspeiseerloes_kommt_aus_der_geldfunktion():
    b = _bilanz()
    tag = _tag_mit({
        48: _slot(pv=4.0, haus=0.0, export=1.0, kwp=0.26, basis=0.08, s=900.0),
    })

    ergebnis = b.bewerte_tag(tag, _inputs())

    # 1 kWh zum eingefrorenen Basistarif von 8 ct.
    assert ergebnis["erloes"] == pytest.approx(0.08, abs=1e-3)
    assert ergebnis["export_kwh"] == pytest.approx(1.0)


def test_eingefrorener_preis_schlaegt_den_aktuellen():
    """Eine spätere Tarifänderung schreibt die Vergangenheit nicht um."""
    b = _bilanz()
    tag = _tag_mit({
        48: _slot(export=1.0, basis=0.20, kwp=0.26, s=900.0),
    })

    # Inputs sagen 6,146 ct — der Slot hat 20 ct eingefroren.
    ergebnis = b.bewerte_tag(tag, _inputs(feedin_price=0.06146))

    assert ergebnis["erloes"] == pytest.approx(0.20, abs=1e-3)


# ---------------------------------------------------------------------------
# Ersparnis durch die Optimierung
# ---------------------------------------------------------------------------


def _tagesreihe_standardbetrieb(inputs) -> dict:
    """Ein Tag, der WIRKLICH Standardbetrieb ist.

    Von Hand nachgebaut wäre er es nicht: Beim ersten Versuch lud die Reihe
    0,6 kWh je Viertelstunde aus 0,225 kWh verfügbarem Überschuss — die
    Selbstprüfung hat das sofort als knappen Euro Abweichung gemeldet. Deshalb
    erzeugt hier ``simuliere_standardbetrieb`` selbst die Reihe, die dann als
    „gemessen" in die Bilanz geht. Das prüft zugleich die Umrechnung in
    ``_als_slots`` in beide Richtungen: Vorzeichen, Einheiten, Ladestand.
    """
    from custom_components.eeg_energy_optimizer.schedule import (
        simuliere_standardbetrieb,
    )

    stunden = SLOT_SEKUNDEN / 3600.0
    roh = []
    for i in range(96):
        stunde = i // 4
        pv = 1.0 if 9 <= stunde < 15 else 0.0
        haus = 0.25 if 18 <= stunde < 23 else 0.1
        roh.append({
            "t": f"{TAG}T{(i * 15) // 60:02d}:{(i * 15) % 60:02d}:00",
            "PV": pv,
            "consumption": haus,
        })

    gefahren = simuliere_standardbetrieb(roh, inputs)

    slots: dict[int, dict] = {}
    vorheriger_soc = float(inputs.soc_pct)
    for i, (basis_slot, ergebnis) in enumerate(zip(roh, gefahren)):
        netz = ergebnis["grid_p"]
        batterie = ergebnis["battery_p"]
        slots[i] = _slot(
            pv=basis_slot["PV"] * stunden,
            haus=basis_slot["consumption"] * stunden,
            export=max(netz, 0.0) * stunden,
            bezug=max(-netz, 0.0) * stunden,
            entladen=max(batterie, 0.0) * stunden,
            laden=max(-batterie, 0.0) * stunden,
            kwp=0.26,
            basis=0.06146,
            s=900.0,
            ein_s=0.0,
            soc_a=round(vorheriger_soc, 1),
            soc_e=ergebnis["soc"],
        )
        vorheriger_soc = ergebnis["soc"]
    return _tag_mit(slots)


def test_standardbetrieb_ergibt_praktisch_keinen_vorteil():
    """DIE Selbstprüfung: Ohne Steuerung darf kein Vorteil ausgewiesen werden.

    Der Tag ist so aufgezeichnet, wie ihn ein Gerät ohne Vorausschau fährt.
    Die Referenzsimulation bildet genau das nach — Ist und Referenz müssen
    zusammenfallen. Was übrig bleibt, ist Modellfehler, und der muss klein
    gegen den Tagesumsatz sein.
    """
    b = _bilanz()
    inputs = _inputs()
    tag = _tagesreihe_standardbetrieb(inputs)

    ergebnis = b.bewerte_tag(tag, inputs)

    assert ergebnis["opt_vorteil"] is not None
    assert abs(ergebnis["opt_vorteil"]) < 0.02, (
        "Ohne Steuerung darf kein nennenswerter Optimierungs-Vorteil "
        f"entstehen, ausgewiesen wurden {ergebnis['opt_vorteil']} EUR"
    )


def test_standardbetrieb_zeigt_kein_eingriff():
    """Lief die Batterie wie die Referenz, ist der Vorteil per Definition null
    — und die Karte sagt „kein Eingriff" statt ein Rauschen zu zeigen. Die
    rohe Differenz bleibt sichtbar."""
    b = _bilanz()
    inputs = _inputs()
    tag = _tagesreihe_standardbetrieb(inputs)

    ergebnis = b.bewerte_tag(tag, inputs)

    assert ergebnis["kein_eingriff"] is True
    assert ergebnis["opt_vorteil"] == 0.0
    assert ergebnis["vorteil_roh"] is not None
    assert abs(ergebnis["vorteil_roh"]) < 0.02
    assert ergebnis["batterie_abweichung_kwh"] == pytest.approx(0.0, abs=0.05)
    assert ergebnis["vorteil_begruendung"][0].startswith("Kein Eingriff")
    assert "Modellrauschen" in ergebnis["vorteil_begruendung"][1]


def test_kein_eingriff_wird_nicht_ueber_den_monat_summiert():
    """Ein Ja/Nein je Tag ist keine Summe — als bool zaehlte es sonst als 1."""
    assert "kein_eingriff" in bilanz_modul.NICHT_SUMMIERBAR
    assert "batterie_abweichung_kwh" in bilanz_modul.NICHT_SUMMIERBAR


def test_abendeinspeisung_zum_hoeheren_satz_bringt_vorteil():
    """Wer einspeist, wenn es mehr wert ist, muss besser dastehen.

    Derselbe Energieinhalt, aber abends ins Netz statt mittags — bei einem
    Nachtsatz über dem Tagsatz muss der Vorteil positiv sein.
    """
    b = _bilanz()
    slots: dict[int, dict] = {}
    for i in range(96):
        stunde = i // 4
        if 9 <= stunde < 15:
            # PV läuft, aber es wird NICHT geladen: alles geht ins Netz …
            slots[i] = _slot(
                pv=1.0, haus=0.1, export=0.85, kwp=0.26, basis=0.06,
                s=900.0, ein_s=900.0, soc_a=50.0, soc_e=50.0,
            )
        elif 20 <= stunde < 23:
            # … abends wird die Batterie ins Netz entladen, zum Nachtsatz.
            slots[i] = _slot(
                pv=0.0, haus=0.1, entladen=1.0, export=0.85, kwp=0.26,
                basis=0.12, s=900.0, ein_s=900.0, soc_a=50.0, soc_e=45.0,
            )
        else:
            slots[i] = _slot(
                pv=0.0, haus=0.1, bezug=0.1, kwp=0.26, basis=0.06,
                s=900.0, ein_s=900.0, soc_a=50.0, soc_e=50.0,
            )
    ergebnis = b.bewerte_tag(_tag_mit(slots), _inputs())

    assert ergebnis["opt_vorteil"] is not None
    assert ergebnis["opt_vorteil"] > 0, (
        "Abendeinspeisung zum höheren Satz muss einen Vorteil ergeben"
    )
    # Die Batterie hat etwas anderes getan als die Referenz — ein Eingriff.
    assert ergebnis["kein_eingriff"] is False
    assert ergebnis["batterie_abweichung_kwh"] > bilanz_modul.KEIN_EINGRIFF_MIN_KWH
    assert ergebnis["vorteil_roh"] == ergebnis["opt_vorteil"]


def test_ohne_ladestand_kein_vorteil_sondern_none():
    """Ohne Start-Ladestand ist die Referenz nicht rechenbar — dann kein Wert.

    Lieber gar keine Zahl als eine erfundene: Der Sensor zeigt dann
    „nicht verfügbar" statt einer Null, die wie ein Messwert aussähe.
    """
    b = _bilanz()
    tag = _tag_mit({48: _slot(export=1.0, basis=0.08, kwp=0.26, s=900.0)})

    ergebnis = b.bewerte_tag(tag, _inputs())

    assert ergebnis["opt_vorteil"] is None
    # Der gemessene Teil steht trotzdem.
    assert ergebnis["pv_ersparnis"] > 0


# ---------------------------------------------------------------------------
# Archiv
# ---------------------------------------------------------------------------


def test_tagesabschluss_schreibt_tag_und_monat_fort():
    b = _bilanz()
    b._heute = _tag_mit(
        {48: _slot(pv=2.0, haus=1.0, bezug=0.25, export=0.75, kwp=0.26, s=900.0)}
    )

    b._archiviere(b._heute, None)

    assert TAG in b._tage
    assert b._tage[TAG]["vermieden"] == pytest.approx(0.75 * 0.26)
    assert b._monate["2026-08"]["vermieden"] == pytest.approx(0.75 * 0.26)


def test_zweiter_tag_addiert_sich_im_monat():
    b = _bilanz()
    for datum in ("2026-08-26", "2026-08-27"):
        b._heute = _tag_mit(
            {48: _slot(haus=1.0, bezug=0.0, kwp=0.26, s=900.0)}, datum=datum
        )
        b._archiviere(b._heute, None)

    assert b._monate["2026-08"]["vermieden"] == pytest.approx(2 * 0.26)
    assert b.summe("vermieden", monat="2026-08") == pytest.approx(2 * 0.26)
    assert b.summe("vermieden", jahr="2026") == pytest.approx(2 * 0.26)


def test_alte_tage_fallen_raus_monatssummen_bleiben():
    b = _bilanz()
    alt = (datetime.now() - timedelta(days=bilanz_modul.TAGE_ROH + 10)).date()
    b._tage[alt.isoformat()] = {"vermieden": 1.0}
    b._monate[alt.strftime("%Y-%m")] = {"vermieden": 1.0}

    b._verdichte_alte_tage()

    assert alt.isoformat() not in b._tage
    assert b._monate[alt.strftime("%Y-%m")]["vermieden"] == 1.0


# ---------------------------------------------------------------------------
# Sonderfaelle der Bewertung
# ---------------------------------------------------------------------------


def test_netzgeladene_energie_zaehlt_nicht_als_ersparnis():
    """Aus dem Netz geladener Strom ist keine PV-Ersparnis.

    Sonst waere er doppelt gerechnet: einmal als Netzbezug bezahlt, einmal
    beim Entladen als vermiedener Einkauf gutgeschrieben.
    """
    b = _bilanz()
    # Nachts 2 kWh aus dem Netz in die Batterie, danach 2 kWh ins Haus.
    tag = _tag_mit({
        8: _slot(haus=0.1, bezug=2.1, laden=2.0, kwp=0.26, s=900.0),
        40: _slot(haus=2.0, bezug=0.0, entladen=2.0, kwp=0.26, s=900.0),
    })

    ergebnis = b.bewerte_tag(tag, None)

    # Ohne Abzug staenden hier 2,0 kWh Eigenverbrauch — sie kamen aber
    # aus dem Netz und sind laengst bezahlt.
    assert ergebnis["eigen_kwh"] == pytest.approx(0.0, abs=0.01)
    assert ergebnis["vermieden"] == pytest.approx(0.0, abs=0.01)


def test_normaler_tag_bleibt_vom_netzlade_abzug_unberuehrt():
    """Der Abzug darf nur greifen, wenn wirklich aus dem Netz geladen wurde."""
    b = _bilanz()
    tag = _tag_mit({
        48: _slot(pv=3.0, haus=1.0, laden=1.5, export=0.4, kwp=0.26, s=900.0),
    })

    ergebnis = b.bewerte_tag(tag, None)

    assert ergebnis["eigen_kwh"] == pytest.approx(1.0)
    assert ergebnis["vermieden"] == pytest.approx(0.26)


def test_modus_anteil_wird_nicht_ueber_den_monat_summiert():
    """ein_anteil ist ein Anteil — 30 Tage lang addiert ergaebe er 30."""
    b = _bilanz()
    for tag_nr in (25, 26, 27):
        b._heute = _tag_mit(
            {48: _slot(haus=1.0, kwp=0.26, s=900.0, ein_s=900.0)},
            datum=f"2026-08-{tag_nr}",
        )
        b._archiviere(b._heute, None)

    assert b._tage["2026-08-27"]["ein_anteil"] == pytest.approx(1.0)
    assert "ein_anteil" not in b._monate["2026-08"]
    # Die Geldfelder summieren sich weiterhin.
    assert b._monate["2026-08"]["vermieden"] == pytest.approx(3 * 0.26)


# ---------------------------------------------------------------------------
# Begruendung eines negativen Optimierungs-Vorteils
# ---------------------------------------------------------------------------

from custom_components.eeg_energy_optimizer.bilanz import (  # noqa: E402
    begruende_vorteil,
    vorteil_details,
)


def test_vorteil_details_haben_das_vorzeichen_des_beitrags():
    """Kosten werden negiert: mehr Bezug im Ist = negativer Beitrag."""
    ist = {"erloes": 1.0, "bezug": 0.8, "alterung": 0.1, "endbestand": 0.5}
    ref = {"erloes": 1.2, "bezug": 0.3, "alterung": 0.05, "endbestand": 0.9}
    d = vorteil_details(ist, ref)
    assert d == {"erloes": -0.2, "bezug": -0.5, "alterung": -0.05, "endbestand": -0.4}


def test_begruendung_nennt_den_groessten_posten_zuerst():
    d = {"erloes": -0.05, "bezug": -0.30, "alterung": 0.0, "endbestand": -0.10}
    saetze = begruende_vorteil(d, ein_anteil=1.0, abgeschlossen=True)
    assert saetze[0].startswith("Mehr Netzbezug")
    assert "0,30 €" in saetze[0]
    assert saetze[1].startswith("Am Tagesende weniger Energie")
    # hoechstens zwei Posten, dann der Schlusssatz
    assert not any(t.startswith("Weniger Einspeiseerlös") for t in saetze)
    # generischer Schlusssatz immer dabei
    assert "ohne Vorausschau" in saetze[-1]


def test_laufender_tag_beginnt_mit_zwischenstand():
    d = {"erloes": 0.0, "bezug": -0.2, "alterung": 0.0, "endbestand": 0.0}
    saetze = begruende_vorteil(d, ein_anteil=1.0, abgeschlossen=False)
    assert saetze[0].startswith("Zwischenstand")


def test_rauschen_wird_als_solches_benannt():
    """Unter 2 Cent je Posten gibt es keinen Schuldigen — dann steht das da."""
    d = {"erloes": -0.01, "bezug": -0.01, "alterung": 0.0, "endbestand": 0.0}
    saetze = begruende_vorteil(d, ein_anteil=1.0, abgeschlossen=True)
    assert any("Messungenauigkeit" in t for t in saetze)
    assert not any("Netzbezug" in t for t in saetze)


def test_teilweise_gesteuerter_tag_wird_erwaehnt():
    d = {"erloes": 0.0, "bezug": -0.2, "alterung": 0.0, "endbestand": 0.0}
    saetze = begruende_vorteil(d, ein_anteil=0.4, abgeschlossen=True)
    assert any("nur 40 % des Tages" in t for t in saetze)


def test_begruendung_kein_eingriff_nennt_abweichung_und_rauschen():
    saetze = bilanz_modul.begruende_kein_eingriff(0.42, 17.3, -0.07, abgeschlossen=False)
    assert saetze[0].startswith("Kein Eingriff")
    assert "Der Tag läuft noch." in saetze[0]
    assert "0,4 kWh" in saetze[1] and "17,3 kWh" in saetze[1]
    assert "−0,07 €" in saetze[1] and "Modellrauschen" in saetze[1]


def test_bewerte_tag_liefert_begruendung_nur_bei_negativem_vorteil(monkeypatch):
    """Integration: der Tageswert traegt Details immer, die Begruendung nur
    wenn der Vorteil negativ ist."""
    b = _bilanz()
    tag = {
        "datum": "2026-08-27",
        "slots": {
            "40": {"pv": 0.0, "export": 0.0, "bezug": 0.5, "haus": 0.5, "laden": 0.0,
                   "entladen": 0.0, "soc_a": 50.0, "soc_e": 50.0, "s": 900, "ein_s": 900,
                   "kwp": 0.26, "basis": 0.06},
        },
    }
    # Referenz kuenstlich besser stellen, damit der Vorteil sicher negativ ist.
    monkeypatch.setattr(
        b, "_optimierungs_vorteil",
        lambda *a, **k: (-0.5, {"erloes": 0.0, "bezug": 0.0, "alterung": 0.0,
                                "endbestand": 0.5, "summe": 0.5}),
    )
    ergebnis = b.bewerte_tag(tag, _inputs(), abgeschlossen=False)
    assert ergebnis["opt_vorteil"] == -0.5
    assert ergebnis["vorteil_details"] is not None
    assert ergebnis["vorteil_begruendung"]
    assert ergebnis["vorteil_begruendung"][0].startswith("Zwischenstand")

    monkeypatch.setattr(
        b, "_optimierungs_vorteil",
        lambda *a, **k: (0.3, {"erloes": 0.0, "bezug": 0.0, "alterung": 0.0,
                               "endbestand": 0.0, "summe": 0.0}),
    )
    ergebnis = b.bewerte_tag(tag, _inputs())
    assert ergebnis["vorteil_begruendung"] is None
    assert ergebnis["vorteil_details"] is not None


# ---------------------------------------------------------------------------
# Heizstab in der Bilanz
# ---------------------------------------------------------------------------


def test_heizstab_wird_in_eigener_spalte_gebucht():
    b = _bilanz()
    now = datetime(2026, 8, 27, 12, 5, tzinfo=timezone.utc)
    b._summiere(
        "32",
        {"pv": 9.0, "haus": 0.5, "netz": 4.0, "batterie": 2.0, "heizstab": 2.5, "soc": 80.0},
        60.0,
        "Ein",
        None,
        now,
    )
    slot = b._heute["slots"]["32"]
    assert slot["heizstab"] == pytest.approx(2.5 / 60)
    assert slot["haus"] == pytest.approx(0.5 / 60)
    assert b.heizstab_kwh_heute() == pytest.approx(2.5 / 60, abs=1e-3)


def test_alte_slots_ohne_heizstab_feld_bleiben_lesbar():
    b = _bilanz()
    slot = _slot(pv=1.0, haus=0.5, export=0.5, kwp=0.26)
    del slot["heizstab"]
    tag = _tag_mit({40: slot})
    ergebnis = b.bewerte_tag(tag, None)
    assert ergebnis["heizstab_kwh"] == 0.0
    assert ergebnis["waerme"] == 0.0
    assert ergebnis["eigen_kwh"] == pytest.approx(0.5)


def test_waerme_aus_pv_zaehlt_zur_ersparnis_netzbezug_nicht():
    """Mittags 1 kWh in den Heizstab aus PV → Wärme zum Wärmewert; nachts
    1 kWh aus dem Netz (Mindesttemperatur) → keine PV-Ersparnis."""
    b = _bilanz()
    inputs = _inputs(heizstab_max_kw=6.0, heizstab_waermewert=0.10)
    tag = _tag_mit({
        32: _slot(pv=3.0, haus=0.5, export=1.5, heizstab=1.0, kwp=0.26, basis=0.06),
        80: _slot(pv=0.0, haus=0.2, bezug=1.2, heizstab=1.0, kwp=0.26, basis=0.06),
    })
    ergebnis = b.bewerte_tag(tag, inputs)
    assert ergebnis["heizstab_kwh"] == pytest.approx(2.0)
    assert ergebnis["waerme"] == pytest.approx(0.10)          # nur die PV-Kilowattstunde
    assert ergebnis["eigen_kwh"] == pytest.approx(0.5)        # Haus mittags; nachts alles Bezug
    assert ergebnis["pv_ersparnis"] == pytest.approx(
        ergebnis["vermieden"] + ergebnis["erloes"] + 0.10, abs=1e-4
    )


def test_als_slots_traegt_heizstab_leistung():
    b = _bilanz()
    paare = [(32, _slot(pv=1.0, haus=0.25, heizstab=0.5))]
    slots = b._als_slots(paare, TAG)
    assert slots[0]["heizstab"] == pytest.approx(2.0)       # 0,5 kWh je Viertelstunde = 2 kW
    assert slots[0]["consumption"] == pytest.approx(1.0)


def test_waerme_zaehlt_unabhaengig_von_der_puffertemperatur():
    """Zwei Takte je 60 s mit 3 kW in den Heizstab. Beide zählen voll zum
    Wärmewert — wie warm der Puffer dabei ist, spielt keine Rolle mehr."""
    b = _bilanz()
    now = datetime(2026, 8, 27, 12, 5, tzinfo=timezone.utc)
    for _ in range(2):
        b._summiere("32", {"pv": 6.0, "haus": 0.5, "netz": 2.5, "batterie": 0.0,
                           "heizstab": 3.0, "soc": 90.0}, 60.0, "Ein", None, now)
    slot = b._heute["slots"]["32"]
    assert slot["heizstab"] == pytest.approx(2 * 3.0 / 60)
    assert "heizstab_ueber" not in slot

    inputs = _inputs(heizstab_max_kw=6.0, heizstab_waermewert=0.10)
    slot["kwp"] = 0.26
    slot["basis"] = 0.06
    ergebnis = b.bewerte_tag(b._heute, inputs)
    assert ergebnis["heizstab_kwh"] == pytest.approx(0.1)
    assert "heizstab_ueber_kwh" not in ergebnis
    assert ergebnis["waerme"] == pytest.approx(0.01)


# ---------------------------------------------------------------------------
# Heizstab-Schranke der Referenz — je Tag eingefroren
# ---------------------------------------------------------------------------


def _heiz_inputs(temp_c: float, budget: float = 0.0):
    # 500 L, 60 °C maximal: je Kelvin 500 · 1,163 · 1,1 / 1000 = 0,6397 kWh
    return _inputs(
        heizstab_max_kw=3.0, heizstab_waermewert=0.10, heizstab_puffer_liter=500.0,
        heizstab_temp_c=temp_c, heizstab_maxtemp_c=60.0, heizstab_budget_kwh=budget,
    )


_JE_KELVIN = 500 * 1.163 * 1.1 / 1000


def test_heizstab_schranke_ist_das_minimum_ueber_den_tag():
    """Morgens 40 °C (12,8 kWh Platz), mittags 2 kWh geheizt, abends auf
    35 °C ausgekühlt: Die Schranke bleibt beim Morgen — um 04:00 beim
    Abschluss zählt nicht, was die Nacht an Platz geschaffen hat."""
    b = _bilanz()
    now = datetime(2026, 8, 27, 6, 0, tzinfo=timezone.utc)
    werte = {"pv": 0.0, "haus": 0.3, "netz": -0.3, "batterie": 0.0, "soc": 50.0}
    b._summiere("8", werte, 30.0, "Ein", _heiz_inputs(40.0), now)
    assert b._heute["heizstab_schranke_kwh"] == pytest.approx(20 * _JE_KELVIN, abs=1e-3)

    # Mittags: 2 kWh in den Heizstab, der Puffer steht bei 43 °C
    b._heute["slots"]["8"]["heizstab"] = 2.0
    b._summiere("32", werte, 30.0, "Ein", _heiz_inputs(43.0), now)
    assert b._heute["heizstab_schranke_kwh"] == pytest.approx(
        min(20 * _JE_KELVIN, 2.0 + 17 * _JE_KELVIN), abs=1e-3
    )
    frueh = b._heute["heizstab_schranke_kwh"]
    # Abends ausgekühlt: mehr Platz, die Schranke steigt NICHT
    b._summiere("70", werte, 30.0, "Ein", _heiz_inputs(35.0), now)
    assert b._heute["heizstab_schranke_kwh"] == frueh


def test_heizstab_schranke_ignoriert_die_sperre_der_zweiten_waermequelle():
    """Gesperrt ist das Budget 0 — der Platz im Puffer ist trotzdem da."""
    b = _bilanz()
    now = datetime(2026, 8, 27, 6, 0, tzinfo=timezone.utc)
    werte = {"pv": 0.0, "haus": 0.3, "netz": -0.3, "batterie": 0.0, "soc": 50.0}
    b._summiere("8", werte, 30.0, "Ein", _heiz_inputs(50.0, budget=0.0), now)
    assert b._heute["heizstab_schranke_kwh"] == pytest.approx(10 * _JE_KELVIN, abs=1e-3)


def test_ohne_heizstab_keine_schranke():
    b = _bilanz()
    now = datetime(2026, 8, 27, 6, 0, tzinfo=timezone.utc)
    werte = {"pv": 0.0, "haus": 0.3, "netz": -0.3, "batterie": 0.0, "soc": 50.0}
    b._summiere("8", werte, 30.0, "Ein", _inputs(), now)
    b._summiere("9", werte, 30.0, "Ein", None, now)
    assert "heizstab_schranke_kwh" not in b._heute


def test_heizstab_budget_tag_eingefroren_nie_unter_der_messung():
    ist = [{"heizstab": 8.0}, {"heizstab": 8.0}]  # 2 × 8 kW × ¼ h = 4 kWh
    inputs = _heiz_inputs(55.0, budget=3.0)
    b = EnergieBilanz
    # Alter Tag ohne Feld: wie bisher, Messung + Budget jetzt
    assert b._heizstab_budget_tag(ist, inputs) == pytest.approx(7.0)
    # Eingefroren: das Minimum des Tages …
    assert b._heizstab_budget_tag(ist, inputs, 5.5) == pytest.approx(5.5)
    # … aber was hineinging, hat hineingepasst
    assert b._heizstab_budget_tag(ist, inputs, 1.0) == pytest.approx(4.0)
    # Ohne Heizstab keine Schranke, eingefroren oder nicht
    assert b._heizstab_budget_tag(ist, _inputs(), 5.5) is None


def test_bewertung_reicht_die_eingefrorene_schranke_an_die_referenz(monkeypatch):
    from custom_components.eeg_energy_optimizer import schedule as sched

    gesehen = []
    echt = sched.simuliere_standardbetrieb

    def _spion(*args, **kwargs):
        gesehen.append(kwargs.get("heizstab_budget_gesamt_kwh"))
        return echt(*args, **kwargs)

    monkeypatch.setattr(sched, "simuliere_standardbetrieb", _spion)
    b = _bilanz()
    tag = _tag_mit({
        32: _slot(pv=2.0, haus=0.3, export=1.0, heizstab=0.5, kwp=0.26, basis=0.06,
                  soc_a=50.0, soc_e=50.0, s=900.0),
    })
    inputs = _heiz_inputs(30.0, budget=19.0)  # abends ausgekühlt: viel Budget
    b.bewerte_tag(tag, inputs)
    tag["heizstab_schranke_kwh"] = 2.5
    b.bewerte_tag(tag, inputs)
    assert gesehen[0] == pytest.approx(0.5 + 19.0)  # Altbestand: bisheriges Verhalten
    assert gesehen[1] == pytest.approx(2.5)


# ---------------------------------------------------------------------------
# Review 12/2026: Zeitumstellung, Preise nachholen, Uhr rückwärts, Schreiblast
# ---------------------------------------------------------------------------


def test_doppelte_herbststunde_verdoppelt_die_bezugsspitze_nicht():
    """In der doppelten Stunde der Herbst-Zeitumstellung zählt ein Slot zwei
    Viertelstunden (Index aus der Wanduhr). Durch 0,25 h geteilt stünde dort
    die doppelte Leistung — 22 statt 11 kW bei Netzladen in der Nacht."""
    paare = [
        (0, _slot(bezug=11.0 * 0.5, s=1800.0)),   # zwei Viertelstunden à 11 kW
        (1, _slot(bezug=2.0 * 0.25, s=900.0)),
    ]
    kw, _zeit = bilanz_modul._bezug_spitze(paare, TAG)
    assert kw == pytest.approx(11.0)


def test_normale_viertelstunde_bleibt_beim_raster_des_netzbetreibers():
    # Eine Lücke (weniger gezählte Sekunden) ändert nichts: Energie durch 0,25 h.
    paare = [(0, _slot(bezug=1.0, s=600.0))]
    kw, _zeit = bilanz_modul._bezug_spitze(paare, TAG)
    assert kw == pytest.approx(4.0)


def test_preise_werden_nachgeholt_wenn_beim_ersten_takt_noch_keine_da_waren():
    """Nach einem Neustart kommen die Fahrplan-Eingaben erst mit dem ersten
    Planlauf. Ohne Nachholen blieb der Slot bis zu seinem Ende ohne Preise."""
    b = _bilanz()
    now = datetime(2026, 8, 27, 12, 5, tzinfo=timezone.utc)
    werte = {"pv": 3.0, "haus": 1.0, "netz": -0.5, "batterie": 0.0, "soc": 61.0}

    b._summiere("48", werte, 30.0, "Ein", None, now)
    assert b._heute["slots"]["48"]["kwp"] is None

    b._summiere("48", werte, 30.0, "Ein", _inputs(), now + timedelta(seconds=30))
    slot = b._heute["slots"]["48"]
    assert slot["kwp"] is not None
    assert slot["basis"] is not None


def test_eingefrorener_preis_wird_im_slot_nicht_ueberschrieben():
    b = _bilanz()
    now = datetime(2026, 8, 27, 12, 5, tzinfo=timezone.utc)
    werte = {"pv": 3.0, "haus": 1.0, "netz": -0.5, "batterie": 0.0, "soc": 61.0}
    b._summiere("48", werte, 30.0, "Ein", _inputs(), now)
    vorher = b._heute["slots"]["48"]["kwp"]
    b._summiere("48", werte, 30.0, "Ein", _inputs(consumption_price=9.99),
                now + timedelta(seconds=30))
    assert b._heute["slots"]["48"]["kwp"] == vorher


async def test_uhr_rueckwaerts_schliesst_den_tag_nicht_ab(monkeypatch):
    """Start ohne RTC vor dem NTP-Abgleich: Die Uhr steht vor dem laufenden
    Bilanztag. Der Tag darf nicht archiviert werden — ein leerer Vortag
    überschrieb danach den echten im Archiv, ``_monate`` zählte doppelt."""
    b = _bilanz()
    b._erster_takt = False
    b._lies_messwerte = lambda: {"pv": 0.0, "haus": 1.0, "netz": -1.0, "batterie": 0.0}
    t = datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc)
    b._letzter_takt_utc = t
    await b.async_update("Ein", t + timedelta(seconds=30))
    assert b._heute["datum"] == TAG

    # Uhr springt zwei Tage zurück.
    await b.async_update("Ein", t - timedelta(days=2))
    assert b._heute["datum"] == TAG
    assert b._offen == [] and b._tage == {} and b._monate == {}

    # NTP stellt die Uhr: es geht im selben Tag weiter.
    await b.async_update("Ein", t + timedelta(seconds=60))
    await b.async_update("Ein", t + timedelta(seconds=90))
    assert b._heute["datum"] == TAG
    assert b._offen == []


async def test_dauerhafter_ruecksprung_gilt_nach_der_frist(monkeypatch):
    """Stand die Uhr vorher in der Zukunft, ist der gespeicherte Tag der
    falsche — nach ``RUECKSPRUNG_MAX_S`` gilt die Uhr."""
    mono = [1000.0]
    monkeypatch.setattr(bilanz_modul.time, "monotonic", lambda: mono[0])
    b = _bilanz()
    b._erster_takt = False
    b._heute = {"datum": "2026-09-30", "slots": {}, "start": 4}
    b._lies_messwerte = lambda: {"pv": 0.0, "haus": 1.0, "netz": -1.0, "batterie": 0.0}
    t = datetime(2026, 8, 27, 12, 0, tzinfo=timezone.utc)

    await b.async_update("Ein", t)
    assert b._heute["datum"] == "2026-09-30"
    mono[0] += bilanz_modul.RUECKSPRUNG_MAX_S + 1
    await b.async_update("Ein", t + timedelta(seconds=30))
    assert b._heute["datum"] == TAG


def test_zweimal_abgeschlossenes_datum_zaehlt_im_monat_nur_einmal():
    b = _bilanz()
    tag = _tag_mit({48: _slot(pv=1.0, haus=0.5, export=0.5, s=900.0, ein_s=900.0)})
    b._archiviere(tag, None)
    einmal = dict(b._monate["2026-08"])
    b._archiviere(_tag_mit({48: _slot(pv=1.0, haus=0.5, export=0.5, s=900.0, ein_s=900.0)}), None)
    assert b._monate["2026-08"] == pytest.approx(einmal)


class _Speicher:
    def __init__(self, inhalt=None):
        self.inhalt = inhalt
        self.schreibvorgaenge = 0

    async def async_load(self):
        return self.inhalt

    async def async_save(self, daten):
        self.schreibvorgaenge += 1
        self.inhalt = daten


async def test_archiv_wird_nicht_mit_jedem_takt_geschrieben(monkeypatch):
    """Bis zu 400 Tagesergebnisse (~300 kB) wurden alle 30 s geschrieben —
    fast 1 GB am Tag. Das Archiv geht nur beim Tagesabschluss auf die Platte,
    der laufende Tag höchstens alle ``SICHERUNG_S``."""
    mono = [1000.0]
    monkeypatch.setattr(bilanz_modul.time, "monotonic", lambda: mono[0])
    b = _bilanz()
    b._store, b._archiv_store = _Speicher(), _Speicher()
    b._tage = {"2026-08-01": {"export_kwh": 1.0}}

    for _ in range(20):           # 10 Minuten Guard-Takte
        b._dirty = True
        await b.async_flush()
        mono[0] += 30
    assert b._archiv_store.schreibvorgaenge == 0
    assert b._store.schreibvorgaenge <= 3
    assert "tage" not in b._store.inhalt

    b._dirty = True
    await b.async_flush(erzwingen=True)
    assert b._store.schreibvorgaenge <= 4

    b._archiviere(_tag_mit({48: _slot(pv=1.0, s=900.0)}, datum="2026-08-26"), None)
    await b.async_flush()
    assert b._archiv_store.schreibvorgaenge == 1
    assert "2026-08-26" in b._archiv_store.inhalt["tage"]


async def test_altes_archiv_im_haupt_store_zieht_um():
    b = EnergieBilanz(None, "t", {})
    b._store = _Speicher({"version": 1, "heute": {"datum": TAG, "slots": {}, "start": 4},
                          "offen": [], "tage": {"2026-08-01": {"export_kwh": 1.0}},
                          "monate": {"2026-08": {"export_kwh": 1.0}}})
    b._archiv_store = _Speicher(None)
    b._vs_store = None
    await b.async_load()
    assert "2026-08-01" in b._tage

    await b.async_flush()
    assert b._archiv_store.inhalt["tage"] == {"2026-08-01": {"export_kwh": 1.0}}
    assert b._archiv_store.inhalt["monate"] == {"2026-08": {"export_kwh": 1.0}}
    assert "tage" not in b._store.inhalt

    # Neu geladen: aus der Archivdatei.
    c = EnergieBilanz(None, "t", {})
    c._store, c._archiv_store, c._vs_store = b._store, b._archiv_store, None
    await c.async_load()
    assert c._tage == {"2026-08-01": {"export_kwh": 1.0}}
