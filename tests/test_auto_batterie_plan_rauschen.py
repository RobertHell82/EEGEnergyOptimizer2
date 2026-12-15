"""Auto als Batterie: gedeckte Slots bleiben eindeutig Defizit.

Review 15.12.2026: ``_auto_abziehen`` deckte bis exakt ``Verbrauch − PV·η``;
opt() rechnete danach einen „Überschuss“ von ±1e-17, und ``pv_enden`` legte
den Ladeziel-Termin je nach Vorzeichen des Rundungsfehlers von 17:15 auf
19:00. Mit dem Rest ``AUTO_DECKUNG_REST_KW`` sind die PV-Enden mit Auto
dieselben wie ohne.
"""
from __future__ import annotations

import dataclasses

import pandas as pd
import pytest

from custom_components.eeg_energy_optimizer import forderungen as fo
from custom_components.eeg_energy_optimizer import schedule as sched
from tests.test_schedule import _inputs_ansfelden


def _ueberschuss(inputs):
    c = sched.HAConfig(inputs)
    p = pd.DataFrame({
        "consumption": c.consumption(inputs.start),
        "dc_production": c.forecast.production(inputs.start),
    }).resample("900s").interpolate(limit_direction="backward").dropna()
    return c, p, p.dc_production - p.consumption / c.ac_efficiency


@pytest.mark.parametrize("inhalt", [17.0, 18.0, 19.0, 40.0])
def test_pv_enden_mit_auto_wie_ohne(inhalt):
    basis = dataclasses.replace(_inputs_ansfelden(), ladeziel_pct=100.0)
    _, _, ohne = _ueberschuss(basis)
    c, p, mit = _ueberschuss(dataclasses.replace(
        basis, auto_inhalt_kwh=inhalt, auto_leistung_kw=7.0))
    assert c.auto_deckung is not None
    tage = lambda s: [t.date() for t in s.index]  # noqa: E731
    assert fo.pv_enden(list(mit.values), tage(mit)) == fo.pv_enden(
        list(ohne.values), tage(ohne))
    gedeckt = [t for t in mit.index
               if c.auto_deckung.get(t, 0) > 1e-6 and p.dc_production[t] > 0]
    assert gedeckt, "Szenario muss gedeckte Slots mit PV haben"
    assert all(mit[t] < 0 for t in gedeckt)
