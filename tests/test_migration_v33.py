"""v33: „Hausverbrauch decken ab“ mindestens 5 Punkte über dem Mindestladezustand.

SolaX-Anlage 18.–21.12.2026: beide auf 50 %, das Auto lud alle 2 h aus dem
Netz bis 51 % und entlud gleich wieder ins Haus. Seit dem Mindestabstand
prüft ``save_config`` ihn — ein Altwert darf nicht jedes Speichern sperren.
"""

from unittest.mock import MagicMock

import pytest


async def _migriere(data: dict, options: dict | None = None):
    from custom_components.eeg_energy_optimizer import async_migrate_entry
    from custom_components.eeg_energy_optimizer.ambibox import auto_batterie as ab

    hass = MagicMock()
    hass.config_entries.async_update_entry = MagicMock()
    entry = MagicMock()
    entry.version = 32
    entry.data = data
    entry.options = options or {}
    await async_migrate_entry(hass, entry)
    aufrufe = [
        c for c in hass.config_entries.async_update_entry.call_args_list
        if c.kwargs.get("version") == 33
    ]
    assert len(aufrufe) == 1
    neu_data = aufrufe[0].kwargs["data"]
    neu_options = aufrufe[0].kwargs.get("options", entry.options)
    gesamt = {**neu_data, **neu_options, "auto_kapazitaet_kwh": 64}
    if gesamt.get("auto_batterie"):
        assert ab.einstellung_pruefen(gesamt) is None
    return neu_data, neu_options


BASIS = {"auto_batterie": True, "ambibox_entladen": True,
         "auto_min_pct": 50, "auto_haus_ab_pct": 50, "auto_max_pct": 90}


@pytest.mark.asyncio
async def test_ohne_abstand_wird_angehoben():
    data, _ = await _migriere(dict(BASIS))
    assert (data["auto_min_pct"], data["auto_haus_ab_pct"], data["auto_max_pct"]) == (50, 55, 90)


@pytest.mark.asyncio
async def test_am_oberen_rand_auch_min_und_ladegrenze():
    data, _ = await _migriere({**BASIS, "auto_min_pct": 98, "auto_haus_ab_pct": 99,
                               "auto_max_pct": 99})
    assert (data["auto_min_pct"], data["auto_haus_ab_pct"], data["auto_max_pct"]) == (95, 100, 100)


@pytest.mark.asyncio
async def test_werte_in_options_werden_dort_angehoben():
    data, options = await _migriere({"auto_batterie": True}, dict(BASIS))
    assert options["auto_haus_ab_pct"] == 55
    assert data["auto_haus_ab_pct"] == 55


@pytest.mark.asyncio
@pytest.mark.parametrize("cfg", [
    {**BASIS, "auto_haus_ab_pct": 60},          # Abstand reicht
    {**BASIS, "ambibox_entladen": False},       # ohne Entladen kein Abstand
    {"auto_batterie": True},                    # nichts gespeichert
    {**BASIS, "auto_haus_ab_pct": "abc"},       # unlesbar bleibt
])
async def test_sonst_unveraendert(cfg):
    data, _ = await _migriere(dict(cfg))
    assert data == cfg
