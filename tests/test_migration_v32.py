"""v32: eine gespeicherte Auto-Kapazität 0 fällt weg.

Bis 2.1.104 speicherte das Panel das leere Feld „Kapazität des Autos“ als 0;
seit 2.1.105 prüft ``save_config`` 1–250 kWh, und die 0 sperrte jedes
Speichern (Review rev2_4 Fund 1).
"""

from unittest.mock import MagicMock

import pytest


async def _migriere(data: dict, options: dict | None = None):
    from custom_components.eeg_energy_optimizer import async_migrate_entry

    hass = MagicMock()
    hass.config_entries.async_update_entry = MagicMock()
    entry = MagicMock()
    entry.version = 31
    entry.data = data
    entry.options = options or {}
    await async_migrate_entry(hass, entry)
    aufrufe = [
        c for c in hass.config_entries.async_update_entry.call_args_list
        if c.kwargs.get("version") == 32
    ]
    assert len(aufrufe) == 1
    return aufrufe[0].kwargs["data"], aufrufe[0].kwargs.get("options", entry.options)


@pytest.mark.asyncio
@pytest.mark.parametrize("null", [0, 0.0, "0", "", -5])
async def test_kapazitaet_null_faellt_weg(null):
    data, options = await _migriere(
        {"auto_kapazitaet_kwh": null, "x": 1}, {"auto_kapazitaet_kwh": null}
    )
    assert data == {"x": 1}
    assert "auto_kapazitaet_kwh" not in options


@pytest.mark.asyncio
async def test_eingetragene_kapazitaet_bleibt():
    data, _ = await _migriere({"auto_kapazitaet_kwh": 60, "auto_batterie": True})
    assert data == {"auto_kapazitaet_kwh": 60, "auto_batterie": True}


@pytest.mark.asyncio
async def test_unlesbarer_wert_bleibt():
    data, _ = await _migriere({"auto_kapazitaet_kwh": "abc"})
    assert data == {"auto_kapazitaet_kwh": "abc"}
