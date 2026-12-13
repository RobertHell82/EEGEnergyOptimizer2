"""Tests for Huawei SUN2000 inverter implementation (INF-02).

Charge limiting now writes the max charge power via the `number.set_value`
service on the `number.batteries_maximale_ladeleistung` entity (or its
`batterien_…` variant, or any number entity matching a known DE/EN suffix).
A missing charge entity no longer fails construction — it is re-resolved
lazily on each control call, and charge limiting degrades to a no-op with
warning. Forced discharge still goes via the huawei_solar service
`forcible_discharge_soc`. Stopping is a two-call sequence:
stop_forcible_charge first, then restore the max charge power.
"""

import time
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.eeg_energy_optimizer.inverter.base import InverterBase
from custom_components.eeg_energy_optimizer.inverter.huawei import (
    HUAWEI_DOMAIN,
    SOC_CACHE_MAX_AGE_S,
    MAX_CHARGE_POWER_CANDIDATES,
    HuaweiInverter,
)


CHARGE_ENTITY = MAX_CHARGE_POWER_CANDIDATES[0]


def _state_with_max(value):
    state = MagicMock()
    state.attributes = {"max": value}
    return state


@pytest.fixture
def huawei_config():
    """Standard config for Huawei inverter tests."""
    return {"huawei_device_id": "test_device"}


@pytest.fixture
def inverter(mock_hass, huawei_config):
    """HuaweiInverter instance — needs the charge entity to exist for construction."""
    mock_hass.states.get = MagicMock(
        side_effect=lambda eid: _state_with_max(5000.0) if eid == CHARGE_ENTITY else None
    )
    return HuaweiInverter(mock_hass, huawei_config)


class TestConstruction:
    """Construction-time validations."""

    def test_requires_device_id(self, mock_hass):
        """Missing huawei_device_id raises ValueError before resolving entities."""
        with pytest.raises(ValueError, match="huawei_device_id"):
            HuaweiInverter(mock_hass, {})

    def test_missing_charge_entity_does_not_raise(self, mock_hass):
        """No matching charge-power entity → construction succeeds (degraded mode)."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert inv._charge_entities.get(inv._device_ids[0]) is None

    def test_suffix_fallback_resolves_entity(self, mock_hass):
        """Differently prefixed entity is found via the DE/EN suffix scan."""
        mock_hass.states.get = MagicMock(return_value=None)
        state = MagicMock()
        state.entity_id = "number.luna2000_maximum_charging_power"
        decoy = MagicMock()
        decoy.entity_id = "number.luna2000_maximum_discharging_power"
        mock_hass.states.async_all = MagicMock(return_value=[decoy, state])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert inv._charge_entities[inv._device_ids[0]] == "number.luna2000_maximum_charging_power"

    def test_falls_back_to_alt_charge_entity(self, mock_hass):
        """Alternate naming `batterien_…` is also accepted."""
        alt_entity = MAX_CHARGE_POWER_CANDIDATES[1]
        mock_hass.states.get = MagicMock(
            side_effect=lambda eid: _state_with_max(7000.0) if eid == alt_entity else None
        )
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert inv._charge_entities[inv._device_ids[0]] == alt_entity


class TestHuaweiInverterBase:
    """Verify HuaweiInverter inherits from InverterBase."""

    def test_is_instance_of_inverter_base(self, inverter):
        assert isinstance(inverter, InverterBase)

    def test_is_subclass_of_inverter_base(self):
        assert issubclass(HuaweiInverter, InverterBase)


class TestAsyncSetChargeLimit:
    """Charge limit writes the W value to the max-charge-power number entity."""

    async def test_writes_number_set_value(self, inverter, mock_hass):
        """power_kw=5.0 → number.set_value with entity_id and value=5000."""
        result = await inverter.async_set_charge_limit(5.0)
        assert result is True
        mock_hass.services.async_call.assert_called_once_with(
            "number",
            "set_value",
            {"entity_id": CHARGE_ENTITY, "value": 5000},
            blocking=True,
        )

    async def test_zero_blocks_charging(self, inverter, mock_hass):
        """power_kw=0 writes value=0 (Morgen-Einspeisung block)."""
        result = await inverter.async_set_charge_limit(0)
        assert result is True
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][2]["value"] == 0

    async def test_kw_to_w_conversion(self, inverter, mock_hass):
        """Fractional kW values are converted to integer W."""
        await inverter.async_set_charge_limit(2.5)
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][2]["value"] == 2500

    async def test_returns_false_on_exception(self, inverter, mock_hass):
        mock_hass.services.async_call = AsyncMock(side_effect=Exception("boom"))
        result = await inverter.async_set_charge_limit(5.0)
        assert result is False

    async def test_returns_false_without_charge_entity(self, mock_hass):
        """No charge entity → no service call, returns False instead of crashing."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        result = await inv.async_set_charge_limit(0)
        assert result is False
        mock_hass.services.async_call.assert_not_called()

    async def test_lazy_resolution_after_entity_appears(self, mock_hass):
        """Entity missing at construction but present later → call succeeds."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert inv._charge_entities.get(inv._device_ids[0]) is None

        # huawei_solar finished its slow start — entity exists now
        mock_hass.states.get = MagicMock(
            side_effect=lambda eid: _state_with_max(5000.0) if eid == CHARGE_ENTITY else None
        )
        result = await inv.async_set_charge_limit(0)
        assert result is True
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][2]["entity_id"] == CHARGE_ENTITY


class TestAsyncSetDischarge:
    """Forced discharge still goes via the huawei_solar service."""

    async def test_calls_correct_service_with_target_soc(self, inverter, mock_hass):
        """power_kw=3.0, target_soc=20 → forcible_discharge_soc with all params."""
        result = await inverter.async_set_discharge(3.0, target_soc=20)
        assert result is True
        mock_hass.services.async_call.assert_called_once_with(
            HUAWEI_DOMAIN,
            "forcible_discharge_soc",
            {
                "device_id": "test_device",
                "power": "3000",
                "target_soc": 20,
            },
            blocking=True,
        )

    async def test_target_soc_floor_is_12(self, inverter, mock_hass):
        """Huawei refuses target_soc<12, so the driver clamps to 12."""
        await inverter.async_set_discharge(3.0, target_soc=5)
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][2]["target_soc"] == 12

    async def test_default_target_soc_is_12(self, inverter, mock_hass):
        """No target_soc → driver default 12 (matches inverter floor)."""
        await inverter.async_set_discharge(3.0)
        call_args = mock_hass.services.async_call.call_args
        assert call_args[0][2]["target_soc"] == 12

    async def test_power_is_string(self, inverter, mock_hass):
        """huawei_solar expects power as a string."""
        await inverter.async_set_discharge(2.5)
        call_args = mock_hass.services.async_call.call_args
        power_value = call_args[0][2]["power"]
        assert isinstance(power_value, str)
        assert power_value == "2500"

    async def test_returns_false_on_exception(self, inverter, mock_hass):
        mock_hass.services.async_call = AsyncMock(side_effect=Exception("boom"))
        result = await inverter.async_set_discharge(3.0, target_soc=20)
        assert result is False


class TestAsyncStopForcible:
    """Stop is a two-call sequence: stop_forcible_charge, then restore max charge power."""

    async def test_stops_forcible_then_restores_max(self, inverter, mock_hass):
        """First call stops the forced mode, second restores the entity max value."""
        result = await inverter.async_stop_forcible()
        assert result is True

        calls = mock_hass.services.async_call.call_args_list
        assert len(calls) == 2

        # Call 1: huawei_solar service to stop forcible discharge
        assert calls[0].args == (
            HUAWEI_DOMAIN,
            "stop_forcible_charge",
            {"device_id": "test_device"},
        )
        assert calls[0].kwargs == {"blocking": True}

        # Call 2: number.set_value back to the entity's hardware max
        assert calls[1].args == (
            "number",
            "set_value",
            {"entity_id": CHARGE_ENTITY, "value": 5000.0},
        )
        assert calls[1].kwargs == {"blocking": True}

    async def test_abgelehntes_ladelimit_haelt_den_stopp_nicht_auf(self, inverter, mock_hass):
        """Scheitert number.set_value, ist die Zwangsentladung trotzdem gestoppt.

        Bisher standen beide Aufrufe in einem try, das Ladelimit zuerst —
        ein abgelehnter Wert ließ die Entladung bis zum Ziel-Ladestand laufen.
        Die Freigabe meldet trotzdem False, damit der Executor das Limit
        erneut versucht.
        """
        async def _call(domain, service, data, blocking=True):
            if domain == "number":
                raise RuntimeError("abgelehnt")

        mock_hass.services.async_call = AsyncMock(side_effect=_call)
        result = await inverter.async_stop_forcible()
        assert result is False
        services = [c.args[1] for c in mock_hass.services.async_call.call_args_list]
        assert services == ["stop_forcible_charge", "set_value"]
        assert inverter.last_write_error == "number.set_value: RuntimeError"

    async def test_gescheiterter_stopp_ist_der_gemeldete_grund(self, inverter, mock_hass):
        """Stopp scheitert → False; der Grund nennt den Stopp, nicht das Limit."""
        async def _call(domain, service, data, blocking=True):
            raise RuntimeError("weg")

        mock_hass.services.async_call = AsyncMock(side_effect=_call)
        result = await inverter.async_stop_forcible()
        assert result is False
        assert inverter.last_write_error == "stop_forcible_charge: RuntimeError"

    async def test_returns_false_on_exception(self, inverter, mock_hass):
        mock_hass.services.async_call = AsyncMock(side_effect=Exception("boom"))
        result = await inverter.async_stop_forcible()
        assert result is False

    async def test_stops_forcible_without_charge_entity(self, mock_hass):
        """Kein Charge-Entity → Rückgabe False, stop_forcible_charge trotzdem.

        Das Ladelimit kann ohne die Number-Entität nicht auf den Standardwert
        zurückgesetzt werden. Würde das als Erfolg gemeldet, merkte sich der
        Executor „freigegeben" und versuchte es nie erneut — ein zuvor
        geschriebenes Limit 0 bliebe stehen und die Batterie lädt nicht mehr.
        """
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        result = await inv.async_stop_forcible()
        assert result is False

        calls = mock_hass.services.async_call.call_args_list
        assert len(calls) == 1
        assert calls[0].args == (
            HUAWEI_DOMAIN,
            "stop_forcible_charge",
            {"device_id": "dev"},
        )


def _reg_entry(entity_id, device_id):
    e = MagicMock()
    e.entity_id = entity_id
    e.device_id = device_id
    return e


def _state(state_val=None, max_attr=None):
    s = MagicMock()
    s.state = state_val
    s.attributes = {"max": max_attr} if max_attr is not None else {}
    return s


# Master ("M") + Slave ("S") setup: je ein Lade-/Entlade-Number-Entity und
# SOC-/Kapazitäts-Sensor pro Gerät. Slave-Entities tragen ein "_2"-Segment.
_CHARGE_M = "number.batteries_maximale_ladeleistung"
_CHARGE_S = "number.batteries_2_maximale_ladeleistung"
_DISCHARGE_M = "number.batteries_maximale_entladeleistung"
_DISCHARGE_S = "number.batteries_2_maximale_entladeleistung"
_SOC_M = "sensor.batteries_batterieladung"
_SOC_S = "sensor.batteries_2_batterieladung"
_CAP_M = "sensor.batterien_akkukapazitat"
_CAP_S = "sensor.batterien_2_akkukapazitat"

_REG_ENTRIES = [
    _reg_entry(_CHARGE_M, "M"), _reg_entry(_DISCHARGE_M, "M"),
    _reg_entry(_SOC_M, "M"), _reg_entry(_CAP_M, "M"),
    _reg_entry(_CHARGE_S, "S"), _reg_entry(_DISCHARGE_S, "S"),
    _reg_entry(_SOC_S, "S"), _reg_entry(_CAP_S, "S"),
]

# SOC: Master 80 % / Slave 40 %; Kapazität 10 / 5 kWh; max Entladeleistung 5 kW.
_STATES = {
    _CHARGE_M: _state("5000", max_attr=5000), _CHARGE_S: _state("5000", max_attr=5000),
    _DISCHARGE_M: _state(max_attr=5000), _DISCHARGE_S: _state(max_attr=5000),
    _SOC_M: _state("80"), _SOC_S: _state("40"),
    _CAP_M: _state("10"), _CAP_S: _state("5"),
}


@contextmanager
def _registry(entries=_REG_ENTRIES):
    reg = MagicMock()
    reg.entities.values.return_value = entries
    with patch(
        "homeassistant.helpers.entity_registry.async_get", return_value=reg
    ):
        yield


def _multi_inverter(mock_hass):
    """Construct a 2-device Huawei inverter with the registry + states mocked."""
    mock_hass.states.get = MagicMock(side_effect=lambda eid: _STATES.get(eid))
    with _registry():
        return HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})


class TestMultiDevice:
    """Master/Slave: alle Batterien werden gesteuert + gewichteter Combined-SOC."""

    def test_resolves_charge_entity_per_device(self, mock_hass):
        inv = _multi_inverter(mock_hass)
        assert inv._charge_entities == {"M": _CHARGE_M, "S": _CHARGE_S}

    def test_combined_soc_capacity_weighted(self, mock_hass):
        """Σ(SOC×Kap)/Σ(Kap) = (80·10 + 40·5)/15 = 66.67 %, Kapazität 15 kWh."""
        inv = _multi_inverter(mock_hass)
        with _registry():
            soc, cap = inv.get_combined_battery_state()
        assert soc == pytest.approx(1000 / 15)
        assert cap == pytest.approx(15.0)

    def test_combined_soc_uses_manual_capacity_when_sensor_empty(self, mock_hass):
        """Kein Kapazitäts-Sensorwert → manuelle Einzelkapazität greift.

        Reale Huawei-Anlagen liefern teils keinen akkukapazitat-Wert; dann muss
        die pro Gerät konfigurierte Kapazität die Gewichtung tragen.
        """
        states = dict(_STATES)
        states[_CAP_M] = _state("unknown")  # Sensor ohne Wert
        states[_CAP_S] = _state("unknown")
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            inv = HuaweiInverter(mock_hass, {
                "huawei_device_ids": ["M", "S"],
                "huawei_battery_capacities": {"M": 10, "S": 15},
            })
            soc, cap = inv.get_combined_battery_state()
        # (80·10 + 40·15) / 25 = 56 %, Kapazität 25 kWh
        assert soc == pytest.approx((80 * 10 + 40 * 15) / 25)
        assert cap == pytest.approx(25.0)

    def test_combined_soc_falls_back_to_unweighted_without_capacity(self, mock_hass):
        """Ohne Kapazitäten (Sensor fehlt, keine manuelle) → ungewichteter SOC.

        Reale Huawei-Anlagen liefern teils gar keinen akkukapazitat-Sensor; der
        Combined-SOC darf dann nicht verschwinden, sondern mittelt ungewichtet.
        """
        states = dict(_STATES)
        states[_CAP_M] = _state("unknown")
        states[_CAP_S] = _state("unknown")
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})
            soc, cap = inv.get_combined_battery_state()
        assert soc == pytest.approx((80 + 40) / 2)  # ungewichtet
        assert cap is None  # keine Kapazität gemeldet → Optimizer nutzt Fallback

    def test_combined_state_unknown_when_one_device_soc_missing(self, mock_hass):
        """Fehlt der SOC eines Geräts (Review 3, Befund 3), ist der Zustand
        unbekannt — nicht SOC und Kapazität des anderen Geräts allein (der
        Plan rechnete sonst still mit einer halben Batterie)."""
        states = dict(_STATES)
        states[_SOC_S] = _state("unknown")
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})
            soc, cap = inv.get_combined_battery_state()
        assert (soc, cap) == (None, None)

    def test_combined_state_none_when_all_soc_missing(self, mock_hass):
        """Erst wenn KEIN Gerät einen SOC liefert → (None, None)."""
        inv = _multi_inverter(mock_hass)
        states = dict(_STATES)
        states[_SOC_M] = _state("unknown")
        states[_SOC_S] = _state("unknown")
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            assert inv.get_combined_battery_state() == (None, None)

    def test_slave_sensors_with_trailing_index_suffix(self, mock_hass):
        """Slave-Sensoren enden bei huawei_solar auf _2 (batterien_…_2) —
        die Registry-Auflösung muss diesen Geräte-Index am Ende ignorieren."""
        soc_s_end = "sensor.batterien_batterieladung_2"
        cap_s_end = "sensor.batterien_akkukapazitat_2"
        reg = [
            _reg_entry(_CHARGE_M, "M"), _reg_entry(_SOC_M, "M"), _reg_entry(_CAP_M, "M"),
            _reg_entry("number.batterien_maximale_ladeleistung_2", "S"),
            _reg_entry(soc_s_end, "S"), _reg_entry(cap_s_end, "S"),
        ]
        states = {
            _CHARGE_M: _state(max_attr=5000), _SOC_M: _state("80"), _CAP_M: _state("10"),
            soc_s_end: _state("40"), cap_s_end: _state("5"),
        }
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry(reg):
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})
            soc, cap = inv.get_combined_battery_state()
        # Slave (…_2) gefunden → gewichtet (80·10 + 40·5)/15
        assert soc == pytest.approx((80 * 10 + 40 * 5) / 15)
        assert cap == pytest.approx(15.0)

    def test_single_device_returns_no_combined_state(self, mock_hass):
        """Single-Inverter → (None, None): Optimizer nutzt den Config-Sensor."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "M"})
        assert inv.get_combined_battery_state() == (None, None)

    def test_has_combined_state_structural(self, mock_hass):
        """has_combined_battery_state ist strukturell (≥2 Geräte), NICHT wertbasiert.

        Entscheidend gegen die Race-Condition: huawei_solar exponiert die
        Sensoren beim Start teils erst nach >10s. Der Combined-Sensor muss
        trotzdem angelegt werden — also auch wenn gerade KEIN State da ist.
        """
        # Keine States verfügbar (wie kurz nach dem Start)
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        with _registry():
            multi = HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})
            single = HuaweiInverter(mock_hass, {"huawei_device_id": "M"})
        assert multi.has_combined_battery_state is True   # trotz fehlender States
        assert single.has_combined_battery_state is False
        # Wertbasiert wäre hier (None, None) → Sensor würde fälschlich entfallen
        assert multi.get_combined_battery_state() == (None, None)

    async def test_charge_limit_writes_all_devices(self, mock_hass):
        inv = _multi_inverter(mock_hass)
        with _registry():
            result = await inv.async_set_charge_limit(0)
        assert result is True
        targets = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert targets == {_CHARGE_M: 0, _CHARGE_S: 0}

    async def test_charge_limit_is_split_not_duplicated(self, mock_hass):
        """4 kW Systemlimit auf zwei Geräte: Σ = 4 kW, nicht 4 kW je Gerät.

        Der Feldfall: zwei Wechselrichter bekamen beide 4000 W und luden
        zusammen ~7 kW, obwohl der Fahrplan 4 kW deckeln wollte.
        Freier Platz: M 10 kWh × (100−80)% = 2, S 5 kWh × (100−40)% = 3
        → 1,6 / 2,4 kW. Die vollere Batterie bekommt den kleineren Anteil.
        """
        inv = _multi_inverter(mock_hass)
        with _registry():
            result = await inv.async_set_charge_limit(4.0)
        assert result is True
        targets = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert sum(targets.values()) == 4000
        assert targets == {_CHARGE_M: 1600, _CHARGE_S: 2400}

    async def test_control_entities_show_per_device_value(self, mock_hass):
        """Die Transparenzansicht zeigt je Zeile, was auf DEM Gerät steht.

        Vorher trug jede Ladelimit-Zeile den Systemwert — bei zwei Geräten
        summierte sich die Anzeige damit auf das Doppelte des Gesetzten.
        """
        inv = _multi_inverter(mock_hass)
        with _registry():
            await inv.async_set_charge_limit(4.0)
            rows = inv.get_control_entities()
        geschrieben = {
            r["entity_id"]: r["written_device_kw"]
            for r in rows if r["role"] == "charge_limit"
        }
        assert geschrieben == {_CHARGE_M: pytest.approx(1.6), _CHARGE_S: pytest.approx(2.4)}
        assert sum(geschrieben.values()) == pytest.approx(4.0)

    async def test_soc_dropout_keeps_proportional_split(self, mock_hass):
        """Ein SOC-Aussetzer darf die Verteilung nicht auf gleich kippen.

        huawei_solar setzt die Sensoren bei jedem Modbus-Aussetzer kurz auf
        "unavailable" — auf einer Anlage mehrmals je Stunde. Der Füllstand
        ändert sich dabei nicht, also gilt der letzte Wert weiter.
        """
        states = dict(_STATES)
        inv = _multi_inverter(mock_hass)
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            await inv.async_set_charge_limit(4.0)   # füllt den Cache
            states[_SOC_M] = _state("unavailable")  # Master setzt aus
            mock_hass.services.async_call.reset_mock()
            await inv.async_set_charge_limit(4.0)
        targets = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert targets == {_CHARGE_M: 1600, _CHARGE_S: 2400}   # nicht 2000/2000

    async def test_soc_cache_expires(self, mock_hass):
        """Nach SOC_CACHE_MAX_AGE_S gilt der Sensor als tot → Gleichverteilung."""
        states = dict(_STATES)
        inv = _multi_inverter(mock_hass)
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            await inv.async_set_charge_limit(4.0)
            states[_SOC_M] = _state("unavailable")
            with patch(
                "custom_components.eeg_energy_optimizer.inverter.huawei.time.monotonic",
                return_value=time.monotonic() + SOC_CACHE_MAX_AGE_S + 1,
            ):
                mock_hass.services.async_call.reset_mock()
                await inv.async_set_charge_limit(4.0)
        targets = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert targets == {_CHARGE_M: 2000, _CHARGE_S: 2000}

    async def test_charge_limit_equal_split_without_sensors(self, mock_hass):
        """Fehlt ein Batteriesensor, wird gleich geteilt — nie verdoppelt."""
        inv = _multi_inverter(mock_hass)
        with _registry(), patch.object(
            HuaweiInverter, "_read_battery_soc_pct", return_value=None
        ):
            result = await inv.async_set_charge_limit(4.0)
        assert result is True
        targets = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert targets == {_CHARGE_M: 2000, _CHARGE_S: 2000}

    async def test_discharge_proportional_split(self, mock_hass):
        """6 kW: usable 8 / 2 kWh → 4.8 / 1.2 kW (beide unter 5-kW-Cap)."""
        inv = _multi_inverter(mock_hass)
        with _registry():
            result = await inv.async_set_discharge(6.0)
        assert result is True
        by_device = {
            c.args[2]["device_id"]: c.args[2]["power"]
            for c in mock_hass.services.async_call.call_args_list
        }
        assert by_device == {"M": "4800", "S": "1200"}

    async def test_stop_forcible_all_devices(self, mock_hass):
        inv = _multi_inverter(mock_hass)
        with _registry():
            result = await inv.async_stop_forcible()
        assert result is True
        calls = mock_hass.services.async_call.call_args_list
        # 2 restore (number.set_value) + 2 stop (huawei_solar service)
        assert len(calls) == 4
        stop_devices = {
            c.args[2]["device_id"]
            for c in calls if c.args[0] == HUAWEI_DOMAIN
        }
        assert stop_devices == {"M", "S"}


class TestScheduleControlReads:
    """Fahrplan-Steuerschnittstelle: Huawei liest Ladelimit + Maxima.

    Guard 1 rechnet vom AKTUELL gesetzten Ladelimit aus weiter und darf nie
    über das Hardware-Maximum anheben; Guard 2 begrenzt die Entladeleistung
    auf die Summe der Gerätemaxima.
    """

    def test_supports_schedule_control(self, inverter):
        assert inverter.supports_schedule_control is True

    async def test_charge_limit_read_single_device(self, mock_hass, huawei_config):
        """Number-Entität steht auf 2500 W → 2,5 kW; max-Attribut 5000 → 5,0 kW."""
        mock_hass.states.get = MagicMock(
            side_effect=lambda eid: _state("2500", 5000) if eid == CHARGE_ENTITY else None
        )
        inv = HuaweiInverter(mock_hass, huawei_config)
        assert await inv.async_get_charge_limit_kw() == pytest.approx(2.5)
        assert inv.get_charge_limit_max_kw() == pytest.approx(5.0)

    async def test_charge_limit_read_is_summed_across_devices(self, mock_hass):
        """Master 2,5 kW / Slave 4,0 kW → 6,5 kW: Jedes Gerät lädt bis zu
        seinem eigenen Limit, das System also bis zur Summe. Das Minimum wäre
        der Stand, von dem Guard 1 weiterrechnet — und würde die reale
        Ladeleistung um Faktor Gerätezahl unterschätzen."""
        states = dict(_STATES)
        states[_CHARGE_M] = _state("2500", 5000)
        states[_CHARGE_S] = _state("4000", 6000)
        inv = _multi_inverter(mock_hass)
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        assert await inv.async_get_charge_limit_kw() == pytest.approx(6.5)
        # Systemgrenze = Summe der Entity-Maxima, analog zur Entladung.
        assert inv.get_charge_limit_max_kw() == pytest.approx(11.0)

    async def test_charge_limit_unreadable_returns_none(self, mock_hass):
        """Kein Ladeleistungs-Entity (degraded mode) → None statt Phantomwert."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert await inv.async_get_charge_limit_kw() is None
        assert inv.get_charge_limit_max_kw() is None

    def test_max_discharge_is_summed_across_devices(self, mock_hass):
        """Entladung wird proportional verteilt → Systemgrenze = Summe (2×5 kW)."""
        inv = _multi_inverter(mock_hass)
        with _registry():
            assert inv.get_max_discharge_power_kw() == pytest.approx(10.0)

    def test_max_discharge_unreadable_returns_none(self, mock_hass):
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        with _registry([]):
            assert inv.get_max_discharge_power_kw() is None

    def test_backup_reserve_soc_maximum_ueber_geraete(self, mock_hass):
        """Notstrom-Ladestand: die strengste Reserve (Maximum) gewinnt."""
        backup_m = "number.batteries_backup_power_ladestand"
        backup_s = "number.batteries_2_backup_power_soc"
        states = dict(_STATES)
        states[backup_m] = _state("5")
        states[backup_s] = _state("15")
        reg = _REG_ENTRIES + [_reg_entry(backup_m, "M"), _reg_entry(backup_s, "S")]
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry(reg):
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})
            assert inv.get_backup_reserve_soc_pct() == pytest.approx(15.0)

    def test_backup_reserve_soc_legacy_scan_ohne_registry(self, mock_hass):
        """Single-Device ohne Registry → globaler States-Scan findet das Number."""
        backup = MagicMock()
        backup.entity_id = "number.batteries_backup_power_ladestand"
        state = _state("10")
        mock_hass.states.get = MagicMock(
            side_effect=lambda eid: state if eid == backup.entity_id
            else (_state(max_attr=5000.0) if eid == CHARGE_ENTITY else None)
        )
        mock_hass.states.async_all = MagicMock(return_value=[backup])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        with _registry([]):
            assert inv.get_backup_reserve_soc_pct() == pytest.approx(10.0)

    def test_backup_reserve_soc_unbekannt_gibt_none(self, mock_hass):
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        with _registry([]):
            assert inv.get_backup_reserve_soc_pct() is None


# Lade-Limit-Number am WR-Gerät (nicht am Batterie-Gerät) — reales Master/Slave-
# Huawei-Layout. huawei_device_ids zeigen auf die Batterien (BM/BS), das
# maximale_ladeleistung-Number hängt am Eltern-Wechselrichter (WRM/WRS).
_CHARGE_WRM = "number.wechselrichter_maximale_ladeleistung"
_CHARGE_WRS = "number.solar_power_wr_slave_maximale_ladeleistung"
_DISCHARGE_WRM = "number.wechselrichter_maximale_entladeleistung"
_DISCHARGE_WRS = "number.solar_power_wr_slave_maximale_entladeleistung"


@contextmanager
def _device_registry(parents):
    """Mock der device_registry: parents = {batterie_device_id: wr_device_id}.

    Der Code löst per ``from homeassistant.helpers import device_registry`` das
    Attribut am ``homeassistant.helpers``-Stub-Modul (sys.modules) auf — daher
    wird genau dort das ``device_registry``-Attribut gepatcht.
    """
    import sys

    helpers_mod = sys.modules["homeassistant.helpers"]

    def _get(dev_id):
        d = MagicMock()
        d.via_device_id = parents.get(dev_id)
        return d

    reg = MagicMock()
    reg.async_get = MagicMock(side_effect=_get)
    dr_mod = MagicMock()
    dr_mod.async_get = MagicMock(return_value=reg)
    with patch.object(helpers_mod, "device_registry", dr_mod):
        yield


class TestChargeLimitOnParentInverter:
    """Regression: Lade-Limit hängt am WR-Gerät, nicht am Batterie-Gerät.

    Reproduziert den Bug, bei dem Morgen-Einspeisung auf einer 2-Wechselrichter-
    Huawei-Anlage NICHTS blockierte: Die per-Batterie-Auflösung fand das
    Lade-Limit-Number nicht (es sitzt am Eltern-WR). Die Auflösung muss dem
    via_device-Link zum Wechselrichter folgen.
    """

    def _build(self, mock_hass):
        states = {
            _CHARGE_WRM: _state("5000", max_attr=5000),
            _CHARGE_WRS: _state("5000", max_attr=5000),
        }
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        entries = [
            _reg_entry(_CHARGE_WRM, "WRM"),
            _reg_entry(_CHARGE_WRS, "WRS"),
        ]
        with _registry(entries), _device_registry({"BM": "WRM", "BS": "WRS"}):
            return HuaweiInverter(mock_hass, {"huawei_device_ids": ["BM", "BS"]})

    def test_resolves_charge_entity_via_parent_inverter(self, mock_hass):
        inv = self._build(mock_hass)
        assert inv._charge_entities == {"BM": _CHARGE_WRM, "BS": _CHARGE_WRS}

    async def test_block_charging_writes_both_inverters(self, mock_hass):
        """async_set_charge_limit(0) schreibt 0 an beide WR-Lade-Limits."""
        inv = self._build(mock_hass)
        result = await inv.async_set_charge_limit(0)
        assert result is True
        written = {
            c.args[2]["entity_id"]: c.args[2]["value"]
            for c in mock_hass.services.async_call.call_args_list
            if c.args[0] == "number"
        }
        assert written == {_CHARGE_WRM: 0, _CHARGE_WRS: 0}


class TestDischargeLimitOnParentInverter:
    """Regression: Auch die Entladeleistungs-Grenze hängt am WR-Gerät.

    Auf der Master/Slave-Anlage lief die proportionale Verteilung 244-mal in
    Folge in den Gleich-Split: ``_read_max_discharge_power_w`` suchte nur am
    Batterie-Gerät, ``number.wechselrichter_maximale_entladeleistung`` sitzt
    aber am Eltern-WR. Die 10-kWh- und die 15-kWh-Batterie bekamen dadurch
    denselben Sollwert.
    """

    def _build(self, mock_hass):
        states = {
            _CHARGE_WRM: _state("5000", max_attr=5000),
            _CHARGE_WRS: _state("5000", max_attr=5000),
            _DISCHARGE_WRM: _state(max_attr=5000),
            _DISCHARGE_WRS: _state(max_attr=5000),
            # SOC + Kapazität sitzen an den Batterie-Geräten
            "sensor.batterien_batterieladung": _state("20"),
            "sensor.batterien_batterieladung_2": _state("20"),
        }
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        entries = [
            _reg_entry(_CHARGE_WRM, "WRM"), _reg_entry(_DISCHARGE_WRM, "WRM"),
            _reg_entry(_CHARGE_WRS, "WRS"), _reg_entry(_DISCHARGE_WRS, "WRS"),
            _reg_entry("sensor.batterien_batterieladung", "BM"),
            _reg_entry("sensor.batterien_batterieladung_2", "BS"),
        ]
        ctx = (_registry(entries), _device_registry({"BM": "WRM", "BS": "WRS"}))
        with ctx[0], ctx[1]:
            return HuaweiInverter(mock_hass, {
                "huawei_device_ids": ["BM", "BS"],
                "huawei_battery_capacities": {"BM": 10, "BS": 15},
            })

    def test_max_discharge_summed_via_parent_inverter(self, mock_hass):
        """Systemgrenze = Summe beider WR-Maxima (2×5 kW), nicht None."""
        inv = self._build(mock_hass)
        with _registry([
            _reg_entry(_DISCHARGE_WRM, "WRM"), _reg_entry(_DISCHARGE_WRS, "WRS"),
        ]), _device_registry({"BM": "WRM", "BS": "WRS"}):
            assert inv.get_max_discharge_power_kw() == pytest.approx(10.0)

    async def test_discharge_splits_proportional_not_equal(self, mock_hass):
        """5 kW auf 10/15 kWh bei gleichem SOC → 2 kW / 3 kW statt 2,5/2,5."""
        inv = self._build(mock_hass)
        entries = [
            _reg_entry(_CHARGE_WRM, "WRM"), _reg_entry(_DISCHARGE_WRM, "WRM"),
            _reg_entry(_CHARGE_WRS, "WRS"), _reg_entry(_DISCHARGE_WRS, "WRS"),
            _reg_entry("sensor.batterien_batterieladung", "BM"),
            _reg_entry("sensor.batterien_batterieladung_2", "BS"),
        ]
        with _registry(entries), _device_registry({"BM": "WRM", "BS": "WRS"}):
            assert await inv.async_set_discharge(5.0) is True
        by_device = {
            c.args[2]["device_id"]: c.args[2]["power"]
            for c in mock_hass.services.async_call.call_args_list
            if c.args[0] == HUAWEI_DOMAIN
        }
        assert by_device == {"BM": "2000", "BS": "3000"}


class TestIsAvailable:
    """is_available depends on whether huawei_solar has a loaded config entry."""

    def test_returns_true_when_huawei_solar_loaded(self, inverter, mock_hass):
        entry = MagicMock()
        entry.state = MagicMock()
        entry.state.value = "loaded"
        mock_hass.config_entries.async_entries = MagicMock(return_value=[entry])
        assert inverter.is_available is True

    def test_returns_false_when_no_entries(self, inverter, mock_hass):
        mock_hass.config_entries.async_entries = MagicMock(return_value=[])
        assert inverter.is_available is False

    def test_returns_false_when_not_loaded(self, inverter, mock_hass):
        entry = MagicMock()
        entry.state = MagicMock()
        entry.state.value = "setup_error"
        mock_hass.config_entries.async_entries = MagicMock(return_value=[entry])
        assert inverter.is_available is False


class TestGetControlEntities:
    """Stellgrößen für die Transparenz-Ansicht im Panel."""

    def test_liefert_ladeleistung(self, inverter):
        """Die Ladelimit-Entität ist die wichtigste Zeile — Rolle muss passen."""
        rows = inverter.get_control_entities()
        charge = [r for r in rows if r["role"] == "charge_limit"]
        assert len(charge) == 1
        assert charge[0]["entity_id"] == CHARGE_ENTITY
        assert "Ladeleistung" in charge[0]["label"]

    def test_ohne_entitaeten_leere_liste(self, mock_hass):
        """Kein Absturz, wenn nichts auflösbar ist — die Ansicht bleibt leer."""
        mock_hass.states.get = MagicMock(return_value=None)
        mock_hass.states.async_all = MagicMock(return_value=[])
        inv = HuaweiInverter(mock_hass, {"huawei_device_id": "dev"})
        assert inv.get_control_entities() == []

    def test_jede_zeile_hat_label_entity_und_rolle(self, inverter):
        """Das Panel verlässt sich auf diese drei Schlüssel."""
        for row in inverter.get_control_entities():
            assert row["label"]
            assert row["entity_id"]
            assert row["role"]

    def test_base_default_ist_leer(self):
        """Treiber ohne Fahrplan-Steuerung haben nichts zu zeigen."""

        class Dummy(InverterBase):
            async def async_set_charge_limit(self, power_kw):
                return True

            async def async_set_discharge(self, power_kw, target_soc=None):
                return True

            async def async_stop_forcible(self):
                return True

            @property
            def is_available(self):
                return True

        assert Dummy(MagicMock(), {}).get_control_entities() == []


class TestReview3Steuerung:
    """Befunde aus Review 3 (Steuerung): Einheiten, Verfügbarkeit,
    gemeinsame Entität, Verteilung relativ zum Ziel."""

    def _inv(self, mock_hass, states):
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        with _registry():
            return HuaweiInverter(mock_hass, {"huawei_device_ids": ["M", "S"]})

    @pytest.mark.parametrize("wert, einheit", [("10000", "Wh"), ("10000", None)])
    def test_kapazitaet_in_wh_wird_kwh(self, mock_hass, wert, einheit):
        """Befund 2: huawei_solar liefert die Kapazität in Wh — dieselbe Regel
        wie power_readings.resolve_battery_capacity_kwh."""
        states = dict(_STATES)
        cap_m = _state(wert)
        cap_s = _state("5000")
        if einheit:
            cap_m.attributes = {"unit_of_measurement": einheit}
            cap_s.attributes = {"unit_of_measurement": einheit}
        states[_CAP_M] = cap_m
        states[_CAP_S] = cap_s
        inv = self._inv(mock_hass, states)
        with _registry():
            soc, cap = inv.get_combined_battery_state()
        assert cap == pytest.approx(15.0)
        assert soc == pytest.approx(1000 / 15)

    def test_kapazitaet_in_kwh_bleibt(self, mock_hass):
        states = dict(_STATES)
        cap = _state("10")
        cap.attributes = {"unit_of_measurement": "kWh"}
        states[_CAP_M] = cap
        inv = self._inv(mock_hass, states)
        with _registry():
            assert inv._read_battery_capacity_kwh("M") == pytest.approx(10.0)

    @pytest.mark.parametrize("zustand", ["unavailable", "unknown"])
    async def test_ladelimit_auf_nicht_verfuegbarer_entitaet_ist_fehlschlag(
        self, mock_hass, zustand
    ):
        """Befund 4: number.set_value auf eine unavailable-Entität schreibt
        nichts — ein True danach wäre eines ohne Wirkung."""
        states = dict(_STATES)
        states[_CHARGE_S] = _state(zustand, max_attr=5000)
        inv = self._inv(mock_hass, states)
        with _registry():
            assert await inv.async_set_charge_limit(0.0) is False
        assert inv.last_write_error == "Ladeleistungs-Entität nicht verfügbar"
        geschrieben = [
            c.args[2]["entity_id"] for c in mock_hass.services.async_call.call_args_list
            if c.args[0] == "number"
        ]
        assert geschrieben == [_CHARGE_M]

    async def test_freigabe_mit_nicht_verfuegbarem_ladelimit_ist_fehlschlag(self, mock_hass):
        states = dict(_STATES)
        states[_CHARGE_M] = _state("unavailable", max_attr=5000)
        inv = self._inv(mock_hass, states)
        with _registry():
            assert await inv.async_stop_forcible() is False
        assert inv.last_write_error == "Ladeleistungs-Entität nicht verfügbar"
        stopps = [
            c for c in mock_hass.services.async_call.call_args_list
            if c.args[1] == "stop_forcible_charge"
        ]
        assert len(stopps) == 2  # der Stopp selbst geht an beide Geräte

    async def test_netzladung_mit_nicht_verfuegbarem_ladelimit_ist_fehlschlag(self, mock_hass):
        states = dict(_STATES)
        states[_CHARGE_S] = _state("unavailable", max_attr=5000)
        inv = self._inv(mock_hass, states)
        with _registry():
            assert await inv.async_set_grid_charge(3.0, target_soc=90) is False
        assert inv.last_write_error == "Ladeleistungs-Entität nicht verfügbar"

    async def test_ruecklesen_mit_unlesbarem_geraet_ist_unbekannt(self, mock_hass):
        """Eine Teilsumme ließe Guard 1 von der halben Basis rechnen."""
        states = dict(_STATES)
        states[_CHARGE_S] = _state("unavailable", max_attr=5000)
        inv = self._inv(mock_hass, states)
        with _registry():
            assert await inv.async_get_charge_limit_kw() is None

    def _gemeinsam(self, mock_hass, wert="2000"):
        """Zwei Batterien (BM, BS) an EINEM Wechselrichter (WR)."""
        states = {
            _CHARGE_WRM: _state(wert, max_attr=5000),
            "sensor.bm_batterieladung": _state("50"),
            "sensor.bs_batterieladung": _state("50"),
            "sensor.bm_akkukapazitat": _state("10"),
            "sensor.bs_akkukapazitat": _state("10"),
        }
        mock_hass.states.get = MagicMock(side_effect=lambda eid: states.get(eid))
        entries = [
            _reg_entry(_CHARGE_WRM, "WR"),
            _reg_entry("sensor.bm_batterieladung", "BM"),
            _reg_entry("sensor.bs_batterieladung", "BS"),
            _reg_entry("sensor.bm_akkukapazitat", "BM"),
            _reg_entry("sensor.bs_akkukapazitat", "BS"),
        ]
        return entries, {"BM": "WR", "BS": "WR"}

    async def test_gemeinsame_ladeentitaet_bekommt_die_summe_einmal(self, mock_hass):
        """Befund 5: zweimal geschrieben gälte nur der letzte Anteil (2 kW
        statt 4 kW), und das Rücklesen zählte doppelt."""
        entries, parents = self._gemeinsam(mock_hass, wert="4000")
        with _registry(entries), _device_registry(parents):
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["BM", "BS"]})
            assert await inv.async_set_charge_limit(4.0) is True
            gelesen = await inv.async_get_charge_limit_kw()
            maximum = inv.get_charge_limit_max_kw()
        schreibe = [
            c.args[2] for c in mock_hass.services.async_call.call_args_list
            if c.args[0] == "number"
        ]
        assert schreibe == [{"entity_id": _CHARGE_WRM, "value": 4000}]
        assert gelesen == pytest.approx(4.0)
        assert maximum == pytest.approx(5.0)

    async def test_gemeinsame_ladeentitaet_am_maximum_geklemmt(self, mock_hass):
        entries, parents = self._gemeinsam(mock_hass)
        with _registry(entries), _device_registry(parents):
            inv = HuaweiInverter(mock_hass, {"huawei_device_ids": ["BM", "BS"]})
            assert await inv.async_set_charge_limit(9.0) is True
        werte = [
            c.args[2]["value"] for c in mock_hass.services.async_call.call_args_list
            if c.args[0] == "number"
        ]
        assert werte == [5000]

    async def test_entladung_verteilt_relativ_zum_ziel(self, mock_hass):
        """Befund 20: A 80 %, B 40 %, Ziel 50 % — B liegt unter dem Ziel und
        entlädt nicht; die ganze Leistung geht an A."""
        inv = self._inv(mock_hass, dict(_STATES))
        with _registry():
            assert await inv.async_set_discharge(3.0, target_soc=50) is True
        leistung = {
            c.args[2]["device_id"]: c.args[2]["power"]
            for c in mock_hass.services.async_call.call_args_list
            if c.args[1] == "forcible_discharge_soc"
        }
        assert leistung == {"M": "3000", "S": "0"}

    async def test_netzladung_verteilt_bis_zum_ziel(self, mock_hass):
        """Spiegelbildlich: A 80 %, B 40 %, Ziel 70 % — A liegt darüber."""
        inv = self._inv(mock_hass, dict(_STATES))
        with _registry():
            assert await inv.async_set_grid_charge(2.0, target_soc=70) is True
        leistung = {
            c.args[2]["device_id"]: c.args[2]["power"]
            for c in mock_hass.services.async_call.call_args_list
            if c.args[1] == "forcible_charge_soc"
        }
        assert leistung == {"M": "0", "S": "2000"}
