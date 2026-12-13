"""v31: ein gespeicherter Energie-AG-Abschlag 0 fällt auf die Vorgabe zurück.

Bis 2.1.104 speicherte das Panel ein leeres Abschlagsfeld als 0, und
``energie_ag._abschlag`` liest 0 als „kein Abschlag“ — 1,5 ct zu viel.
"""

from unittest.mock import MagicMock

import pytest

from custom_components.eeg_energy_optimizer import energie_ag
from custom_components.eeg_energy_optimizer.coordinator import lookback_wochen
from custom_components.eeg_energy_optimizer.const import DEFAULT_LOOKBACK_WEEKS


async def _migriere(data: dict, options: dict | None = None):
    from custom_components.eeg_energy_optimizer import async_migrate_entry

    hass = MagicMock()
    hass.config_entries.async_update_entry = MagicMock()
    entry = MagicMock()
    entry.version = 30
    entry.data = data
    entry.options = options or {}
    await async_migrate_entry(hass, entry)
    aufruf = next(
        c for c in hass.config_entries.async_update_entry.call_args_list
        if c.kwargs.get("version") == 31
    )
    return aufruf.kwargs["data"], aufruf.kwargs.get("options", entry.options)


@pytest.mark.asyncio
@pytest.mark.parametrize("null", [0, 0.0, "0"])
async def test_abschlag_null_faellt_auf_die_vorgabe(null):
    data, options = await _migriere({"energie_ag_abschlag": null}, {"energie_ag_abschlag": null})
    assert "energie_ag_abschlag" not in data
    assert "energie_ag_abschlag" not in options
    assert energie_ag._abschlag(data.get("energie_ag_abschlag")) == energie_ag.DEFAULT_ABSCHLAG_EUR


@pytest.mark.asyncio
async def test_eingetragener_abschlag_bleibt():
    data, _ = await _migriere({"energie_ag_abschlag": 0.018, "anderes": 1})
    assert data == {"energie_ag_abschlag": 0.018, "anderes": 1}


@pytest.mark.parametrize("roh, erwartet", [
    (None, DEFAULT_LOOKBACK_WEEKS), ("", DEFAULT_LOOKBACK_WEEKS), (0, DEFAULT_LOOKBACK_WEEKS),
    (-3, DEFAULT_LOOKBACK_WEEKS), ("abc", DEFAULT_LOOKBACK_WEEKS), (6, 6), ("8", 8), (400, 52),
])
def test_lookback_wochen(roh, erwartet):
    assert lookback_wochen({"lookback_weeks": roh}) == erwartet
