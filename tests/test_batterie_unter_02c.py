"""Batterien, die langsamer als 0,2 C laden und entladen (chamo/README.md § 7).

Haralds oberste Verluststufe reicht von 0,2 C bis zur Batterieleistung. Lag
die Leistung darunter, war ihre Obergrenze negativ und ``opt()`` scheiterte
schon beim Aufbau:

    ValueError: Variable 'battery_high2_p_0' hat lb=0 > ub=-0.414486

So an einem Fronius Gen24 mit 33,2 kWh, 5 kW und Mindest-Ladestand 20 %
(29.11.2026) — die Anlage bekam keinen einzigen Fahrplan.
"""

import dataclasses

import pytest

from custom_components.eeg_energy_optimizer import schedule as sched

from .test_ladeziel import _inputs_gruenbach

pytest.importorskip("pandas")
pytest.importorskip("highspy")


def _inputs(kapazitaet: float, leistung: float, min_soc: float = 20.0, pv_faktor: float = 1.0):
    inputs = _inputs_gruenbach(pv_faktor=pv_faktor)
    soc = 50.0
    return dataclasses.replace(
        inputs,
        battery_capacity_kwh=kapazitaet,
        battery_power_limit_kw=leistung,
        min_soc_pct=min_soc,
        max_soc_pct=100.0,
        soc_pct=soc,
        battery_free_kwh=kapazitaet * (1 - soc / 100),
    )


def _tabelle(inputs):
    from custom_components.eeg_energy_optimizer.chamo import opt as chamo_opt

    return chamo_opt.opt(sched.HAConfig(inputs), inputs.start)


@pytest.mark.parametrize(
    "kapazitaet, leistung",
    [
        (33.177, 5.0),   # der Fronius vom 29.11.2026: Fenster 26,5 kWh, 0,2 C = 5,3 kW
        (33.84, 5.0),    # genau die gemeldete Obergrenze −0,414486
        (40.0, 2.5),     # unter 0,1 C des Fensters: auch die erste Stufe nie voll
    ],
)
def test_langsame_batterie_ergibt_einen_plan(kapazitaet, leistung):
    config = sched.HAConfig(_inputs(kapazitaet, leistung))
    assert config.battery_power_limit < config.battery_capacity / 5  # der Fall selbst

    tabelle = _tabelle(_inputs(kapazitaet, leistung))
    assert len(tabelle) > 0
    # Die Leistungsgrenze hält, obwohl die Verluststufe sie nicht mehr trägt.
    assert float(tabelle["battery_p"].abs().max()) <= leistung + 1e-6


@pytest.mark.parametrize("pv_faktor", [1.0, 3.0])
def test_langsame_batterie_nutzt_ihre_leistung(pv_faktor):
    """Die Stufe mit Breite null legt die Batterie nicht still: an einem
    sonnigen Tag lädt sie mit voller Leistung, wenn der Überschuss reicht."""
    tabelle = _tabelle(_inputs(33.177, 5.0, pv_faktor=pv_faktor))
    assert float(tabelle["battery_p"].abs().max()) > 1.0
