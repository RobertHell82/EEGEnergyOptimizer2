"""SMA Smart Energy / Sunny Boy Storage inverter control via direct Modbus TCP.

Uses pymodbus AsyncModbusTcpClient against SMA's external battery management
("6-Parameter-Methode", CmpBMS registers) — the same productive control path
evcc's sma-hybrid/sma-sbs templates use. Sensors are read via the native HA
`sma` (WebConnect) integration; because it only exposes directional pairs
(charge/discharge, supplied/absorbed), the setup creates synthetic combined
sensors — identical to the Fronius pair infrastructure.

SMA Modbus profile (SMA_Modbus-TB, evcc templates, PV-Forum 251643):
  Port 502, Unit-ID 3, writes via FC16 (writemultiple), U32 big-endian
  (high word first), GridWSpt is S32.

  40236  CmpBMS.OpMod       U32 enum — 2424=Default, 2289=Laden,
         2290=Entladen, 303=Aus, 1438=Automatik.
         ⚠️ some firmwares use 41259 instead — beta checklist item 2.
  40793  CmpBMS.BatChaMinW  U32 W — min charge power
  40795  CmpBMS.BatChaMaxW  U32 W — max charge power (0 = charging blocked)
  40797  CmpBMS.BatDschMinW U32 W — min discharge power
  40799  CmpBMS.BatDschMaxW U32 W — max discharge power
  40801  CmpBMS.GridWSpt    S32 W — grid-exchange setpoint at the grid
         connection point: POSITIVE = feed-in (export), NEGATIVE = draw
         from grid. ⚠️ sign is beta checklist item 1.

Protocol rules (SMA doc):
  - All 6 registers must be (re)written as a block within 10 s, otherwise
    the values are ignored. We write 40236 first, then 40793–40802 in a
    single contiguous FC16 multi-write — well inside the window.
  - The block must be refreshed at least every 300 s; on timeout the
    inverter falls back to its internal automatic battery management —
    a built-in failsafe if HA dies mid-discharge (identical semantics to
    the Kostal watchdog). The driver keepalive rewrites every 60 s
    (evcc uses the same interval).

Flash wear: the CmpBMS registers are volatile setpoints (not persisted) —
cyclic writing is required and harmless. Static parameters (SelfCsmp.*,
WMax, …) ARE flash-persisted; this driver never touches any register
outside {40236, 40793, 40795, 40797, 40799, 40801} in the write path.
Any other write address is a review-blocking bug.

Central conceptual difference to Fronius/Kostal: a forced discharge is
expressed as a GRID setpoint, not a battery setpoint. The inverter itself
regulates the grid connection point to +P W export and compensates house
consumption on top — the exported power is directly the EEG-effective
power. There is no hardware target-SOC: the optimizer supervises SOC every
30 s; the watchdog covers the HA-crash case.

Netzladung (Beta, „Batterie aus dem Netz laden"): derselbe 6er-Block mit
OpMod 2289 (Laden), BatChaMinW = BatChaMaxW = P, beide Entladegrenzen 0 und
GridWSpt 0 — keine neue Registeradresse, der Schreibumfang bleibt die
geschlossene Menge oben. Vorgegeben wird die BATTERIEleistung, nicht der
Netzbezug: Der Executor rechnet die Netzladung in Batterieleistung (PV +
Netz), der Wechselrichter nimmt die PV zuerst, was fehlt, kommt aus dem
Netz. Einen Ziel-Ladestand kennt das CmpBMS nicht — der Treiber liest
30845 bei jedem Schreiben und in jedem Keepalive und beobachtet zusätzlich
den SOC-Sensor; am Ziel (ohne Ziel 100 %) geht es zurück in den Normal-
Block. Die Beschreibung des Mechanismus stammt aus den evcc-Templates
sma-hybrid / sma-sbs-modbus (nur gelesen, kein Code übernommen — evcc ist
nicht MIT) und PV-Forum 251643 / 206718.

VERIFY AT DEVICE (beta checklist, .planning/research/SMA-KONZEPT.md §8):
  1. GridWSpt sign + does it really force export beyond house consumption
  2. OpMod address 40236 vs 41259 on the target firmware (probe reads it)
  3. Coexistence with Sunny Home Manager 2 (prognosebasiertes Laden OFF)
  5. Fallback behavior after watchdog timeout
  6. Block-write timing (contiguous multi-write used here)
  7. Netzladung (2289, ChaMin = ChaMax = P): lädt sie wirklich aus dem
     Netz? Eine Forennotiz sagt „nur bei Einspeisung am NAP" — vermutlich
     nur mit ChaMin = 0. Wirkt BatChaMinW als erzwungene Leistung?
     Unterschiede SBS (AC-gekoppelt) gegen STP SE / SB SE. Mit Sunny Home
     Manager 2: Firmware ≥ 2.15.5, „Prognosebasiertes Laden" aus.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from .base import InverterBase
from ..const import CONF_BATTERY_SOC_SENSOR

_LOGGER = logging.getLogger(__name__)


def _slave_kw(client: Any, slave_id: int) -> dict:
    """Return the slave/device-id kwarg matching the active pymodbus API.

    pymodbus 3.9+ renamed ``slave`` to ``device_id`` — same probing approach
    as the Fronius/Kostal drivers so the code runs on both.
    """
    import inspect
    try:
        sig = inspect.signature(client.read_holding_registers)
        if "device_id" in sig.parameters:
            return {"device_id": slave_id}
    except (TypeError, ValueError):
        pass
    return {"slave": slave_id}


# SMA Modbus endpoint
SMA_UNIT_ID = 3

# CmpBMS control registers (write path — closed set, see module docstring)
REG_CMPBMS_OPMOD = 40236      # U32 enum
REG_BAT_CHA_MIN_W = 40793     # U32 W — start of the contiguous 5-value block
REG_BAT_CHA_MAX_W = 40795     # U32 W
REG_BAT_DSCH_MIN_W = 40797    # U32 W
REG_BAT_DSCH_MAX_W = 40799    # U32 W
REG_GRID_W_SPT = 40801        # S32 W — positive = export (verify at device!)

# Read registers (probe / diagnostics only)
REG_DEVICE_TYPE = 30053       # U32 — SMA device type id
REG_SERIAL = 30057            # U32 — serial number
REG_BATTERY_SOC = 30845       # U32 %
REG_BATTERY_CHARGE_W = 31393  # U32 W — current charge power
REG_BATTERY_DISCHARGE_W = 31395  # U32 W — current discharge power

# CmpBMS.OpMod enum values (SMA taglist)
OPMOD_DEFAULT = 2424   # "Voreinstellung" — limits + GridWSpt apply
OPMOD_CHARGE = 2289    # Laden erzwingen — nur für die Netzladung (Beta)
OPMOD_DISCHARGE = 2290  # force discharge — only discharges on grid DRAW,
#                         goes standby on export → useless for EEG feed-in;
#                         forced export works via GridWSpt under 2424.
OPMOD_OFF = 303
OPMOD_AUTO = 1438

# SMA NaN markers
U32_NAN = 0xFFFFFFFF
S32_NAN = 0x80000000

# Keepalive rewrite interval. SMA requires a refresh at least every 300 s;
# evcc uses 60 s — we match it (5× margin before the watchdog lapses).
KEEPALIVE_INTERVAL = 60.0

# Neutral upper power limit written to BatChaMaxW/BatDschMaxW when the mode
# does not restrict that direction. 10 kW covers the largest v1 target
# (STP10.0-SE battery path); devices clamp to their own hardware limit.
# Beta checklist: verify a value above the device limit is accepted.
DEFAULT_POWER_LIMIT_W = 10000

# Unter dieser Ladeleistung ist eine Netzladung keine: Die Netzgrenze lässt
# gerade nichts zu, und ein Block mit 0 W in OpMod 2289 sperrte auch das
# Laden aus PV. Dann wird wie eine Freigabe behandelt (wie Fronius/Victron).
NETZLADEN_MIN_KW = 0.05


def u32_to_registers(value: int) -> list[int]:
    """Encode U32 big-endian (SMA standard: high word first)."""
    value = int(value) & 0xFFFFFFFF
    return [(value >> 16) & 0xFFFF, value & 0xFFFF]


def s32_to_registers(value: int) -> list[int]:
    """Encode S32 (two's complement) big-endian."""
    return u32_to_registers(int(value) & 0xFFFFFFFF)


def registers_to_u32(regs: list[int]) -> int:
    """Decode U32 from big-endian register pair."""
    return ((regs[0] & 0xFFFF) << 16) | (regs[1] & 0xFFFF)


def registers_to_s32(regs: list[int]) -> int:
    """Decode S32 (two's complement) from big-endian register pair."""
    raw = registers_to_u32(regs)
    return raw - 0x100000000 if raw >= 0x80000000 else raw


@dataclass(frozen=True)
class CmpBmsBlock:
    """One complete 6-parameter CmpBMS setpoint block."""

    op_mod: int
    cha_min_w: int
    cha_max_w: int
    dsch_min_w: int
    dsch_max_w: int
    grid_w_spt: int

    def power_registers(self) -> list[int]:
        """The contiguous register block 40793–40802 (5 × U32/S32)."""
        return (
            u32_to_registers(self.cha_min_w)
            + u32_to_registers(self.cha_max_w)
            + u32_to_registers(self.dsch_min_w)
            + u32_to_registers(self.dsch_max_w)
            + s32_to_registers(self.grid_w_spt)
        )


def _block_normal() -> CmpBmsBlock:
    """evcc 'normal': default mode, full limits, no grid setpoint."""
    return CmpBmsBlock(
        OPMOD_DEFAULT, 0, DEFAULT_POWER_LIMIT_W, 0, DEFAULT_POWER_LIMIT_W, 0
    )


def _block_charge_limit(
    watts: int, dsch_max_w: int = DEFAULT_POWER_LIMIT_W
) -> CmpBmsBlock:
    """Charging limited to `watts` (0 = blocked); discharge for the house
    stays available (evcc 'HoldCharge' semantics — same as Kostal 1038=0),
    up to `dsch_max_w` — the Spitzenkappung's discharge cap, if one is set."""
    return CmpBmsBlock(
        OPMOD_DEFAULT, 0, watts, 0, dsch_max_w, 0
    )


def _block_entladedeckel(dsch_max_w: int) -> CmpBmsBlock:
    """Only the discharge cap (Spitzenkappung): charging free, discharge for
    the house up to `dsch_max_w` (0 = the battery holds its reserve)."""
    return CmpBmsBlock(
        OPMOD_DEFAULT, 0, DEFAULT_POWER_LIMIT_W, 0, dsch_max_w, 0
    )


def _block_discharge(export_watts: int) -> CmpBmsBlock:
    """Forced feed-in: grid setpoint +`export_watts`, charging blocked.

    GridWSpt regulates the grid connection point — the inverter adds house
    consumption on top of the export setpoint by itself, limited by
    BatDschMaxW. Positive = export (beta checklist item 1).
    """
    return CmpBmsBlock(
        OPMOD_DEFAULT, 0, 0, 0, DEFAULT_POWER_LIMIT_W, export_watts
    )


def _block_grid_charge(watts: int) -> CmpBmsBlock:
    """Netzladung: OpMod 2289, Laden mit genau `watts`, Entladen gesperrt.

    BatChaMinW = BatChaMaxW = `watts` legt die Ladeleistung fest — die PV
    deckt davon, was sie kann, der Rest kommt aus dem Netz. Beide
    Entladegrenzen 0: Während der Ladung soll die Batterie nichts abgeben
    (ein Entladedeckel der Spitzenkappung hat hier keinen Platz), GridWSpt 0.
    Ob 2289 mit ChaMin = ChaMax wirklich aus dem Netz zieht, ist am Gerät
    noch offen (Checkliste Punkt 7).
    """
    return CmpBmsBlock(OPMOD_CHARGE, watts, watts, 0, 0, 0)


class SMAInverter(InverterBase):
    """SMA battery control via the CmpBMS 6-parameter Modbus method.

    The active block is held in ``self._active`` and rewritten by the
    keepalive task every KEEPALIVE_INTERVAL seconds until
    async_stop_forcible() clears it.
    """

    def __init__(self, hass: Any, config: dict) -> None:
        super().__init__(hass, config)
        self._host: str = config.get("sma_modbus_host", "")
        self._port: int = int(config.get("sma_modbus_port", 502))
        self._client: Any = None  # AsyncModbusTcpClient (lazy)
        self._slave_id: int = SMA_UNIT_ID
        # Active CmpBMS block the keepalive rewrites (None = inactive)
        self._active: CmpBmsBlock | None = None
        # Entladedeckel der Spitzenkappung in W (None = keiner). Steckt in
        # BatDschMaxW jedes Blocks außer dem der Zwangseinspeisung.
        self._entladedeckel_w: int | None = None
        # Ladelimit des laufenden Blocks in W (None = keins) — damit ein
        # Deckel das Ladelimit im selben Block mitschreiben kann.
        self._ladelimit_w: int | None = None
        # Ziel-Ladestand der laufenden Netzladung (None = keine) und der
        # Abmelder des SOC-Beobachters — siehe _beobachte_ziel_soc().
        self._netzladung_ziel: float | None = None
        self._ziel_abmelden: Any = None
        # Die Netzladung ist am Ziel, die Freigabe aber gescheitert. Dann
        # wiederholt der Keepalive NUR noch die Freigabe, egal was 30845
        # inzwischen meldet — siehe _keepalive_loop(). Abgeräumt von jedem
        # neuen Befehl, jeder gelungenen Freigabe und dem Trennen.
        self._freigabe_offen: bool = False
        self._keepalive_task: asyncio.Task | None = None
        # Serializes Modbus operations between the 30-second optimizer
        # cycle, manual WebSocket commands, and the keepalive task (the
        # direct Modbus TCP path has no HA service-call serialization).
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Connection handling (mirrors the Fronius/Kostal drivers)
    # ------------------------------------------------------------------

    def _close_client(self) -> None:
        """Close and discard the Modbus TCP client (releases the socket)."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                _LOGGER.debug("SMA: error closing Modbus client")
            self._client = None

    async def _ensure_connected(self) -> bool:
        """Ensure Modbus TCP connection is established (3 attempts)."""
        if self._client is not None and self._client.connected:
            return True

        try:
            from pymodbus.client import AsyncModbusTcpClient
        except ImportError:
            _LOGGER.error("SMA: pymodbus not installed")
            return False

        for attempt in range(3):
            try:
                if self._client is None or not self._client.connected:
                    self._close_client()
                    self._client = AsyncModbusTcpClient(
                        self._host, port=self._port
                    )
                    await self._client.connect()
                if self._client.connected:
                    _LOGGER.debug(
                        "SMA: Modbus TCP connected to %s:%s (attempt %d)",
                        self._host, self._port, attempt + 1,
                    )
                    return True
            except Exception:
                _LOGGER.debug(
                    "SMA: connection attempt %d failed", attempt + 1
                )
                self._close_client()
            if attempt < 2:
                await asyncio.sleep(0.2)

        _LOGGER.error(
            "SMA: failed to connect to %s:%s after 3 attempts",
            self._host, self._port,
        )
        return False

    # ------------------------------------------------------------------
    # Register primitives
    # ------------------------------------------------------------------

    async def _write_block(self, block: CmpBmsBlock) -> bool:
        """Write a complete CmpBMS block: OpMod, then 40793–40802 in one FC16.

        The SMA spec requires all 6 parameters within 10 s; the contiguous
        multi-write keeps the power block atomic (beta checklist item 6).
        """
        try:
            result = await self._client.write_registers(
                address=REG_CMPBMS_OPMOD,
                values=u32_to_registers(block.op_mod),
                **_slave_kw(self._client, self._slave_id),
            )
            if result.isError():
                _LOGGER.error(
                    "SMA: write error at OpMod register %d (value=%d)",
                    REG_CMPBMS_OPMOD, block.op_mod,
                )
                return self._fehler("Modbus lehnt OpMod ab")
            await asyncio.sleep(0.2)

            result = await self._client.write_registers(
                address=REG_BAT_CHA_MIN_W,
                values=block.power_registers(),
                **_slave_kw(self._client, self._slave_id),
            )
            if result.isError():
                _LOGGER.error(
                    "SMA: write error at power block %d–%d (%s)",
                    REG_BAT_CHA_MIN_W, REG_GRID_W_SPT + 1, block,
                )
                return self._fehler("Modbus lehnt den Leistungsblock ab")
            await asyncio.sleep(0.2)
            _LOGGER.debug("SMA: wrote CmpBMS block %s", block)
            return True
        except Exception:
            _LOGGER.exception("SMA: exception writing CmpBMS block %s", block)
            self._close_client()
            return self._fehler("Verbindungsfehler beim CmpBMS-Block")

    async def _read_u32(self, address: int) -> int | None:
        """Read a U32 holding register pair (None on error or SMA-NaN)."""
        try:
            result = await self._client.read_holding_registers(
                address=address, count=2,
                **_slave_kw(self._client, self._slave_id),
            )
            if result.isError():
                _LOGGER.error("SMA: read error at register %d", address)
                return None
            value = registers_to_u32(result.registers)
            return None if value == U32_NAN else value
        except Exception:
            _LOGGER.exception("SMA: exception reading register %d", address)
            self._close_client()
            return None

    async def _read_s32(self, address: int) -> int | None:
        """Read an S32 holding register pair (None on error or SMA-NaN)."""
        try:
            result = await self._client.read_holding_registers(
                address=address, count=2,
                **_slave_kw(self._client, self._slave_id),
            )
            if result.isError():
                _LOGGER.error("SMA: read error at register %d", address)
                return None
            if registers_to_u32(result.registers) == S32_NAN:
                return None
            return registers_to_s32(result.registers)
        except Exception:
            _LOGGER.exception("SMA: exception reading register %d", address)
            self._close_client()
            return None

    # ------------------------------------------------------------------
    # Keepalive (watchdog feeding)
    # ------------------------------------------------------------------

    def _start_keepalive(self) -> None:
        if self._keepalive_task is None or self._keepalive_task.done():
            self._keepalive_task = asyncio.create_task(self._keepalive_loop())

    def _cancel_keepalive(self) -> None:
        if self._keepalive_task is not None:
            self._keepalive_task.cancel()
            self._keepalive_task = None

    async def _keepalive_loop(self) -> None:
        """Rewrite the active CmpBMS block until cancelled.

        Failures are logged but tolerated: a lapse only means temporary
        fallback to the inverter's internal automatic management; the next
        successful rewrite re-arms external control.
        """
        try:
            while True:
                await asyncio.sleep(KEEPALIVE_INTERVAL)
                async with self._lock:
                    active = self._active
                    if active is None:
                        return
                    if not await self._ensure_connected():
                        _LOGGER.warning(
                            "SMA: keepalive write skipped — not connected"
                        )
                        continue
                    # Beobachter (SOC-Sensor) und Keepalive (zuerst 30845)
                    # sehen das Ziel nicht immer gleich: Meldet der Sensor
                    # 80 %, das Register 79 %, und scheitert die Freigabe des
                    # Beobachters, hielte die Prüfung unten die Ladung für
                    # unfertig und schriebe den Ladeblock neu — das fütterte
                    # den Watchdog, und die Netzladung liefe über das Ziel
                    # weiter. Einmal am Ziel erkannt, bleibt es am Ziel.
                    if self._freigabe_offen or (
                        active.op_mod == OPMOD_CHARGE
                        and await self._netzladung_am_ziel()
                    ):
                        # Am Ziel: Normal-Block statt Ladeblock. Scheitert
                        # er, wird der Ladeblock trotzdem nicht mehr
                        # erneuert — der nächste Takt versucht es wieder,
                        # spätestens nach 300 s endet die Ladung im Gerät.
                        if await self._freigeben_locked(keepalive_stoppen=False):
                            return
                        self._freigabe_offen = True
                        continue
                    # Ein gescheitertes Lesen von 30845 schließt die
                    # Verbindung (``_client`` ist dann None). Ohne neuen
                    # Aufbau liefe das Schreiben in einen AttributeError mit
                    # Stacktrace, und genau dieser Takt fütterte den Watchdog
                    # nicht — die Ladung fiele für eine Runde aus.
                    if not await self._ensure_connected():
                        _LOGGER.warning(
                            "SMA: keepalive write skipped — not connected"
                        )
                        continue
                    # Der Grund eines Keepalive-Fehlschlags gehört nicht in
                    # ``last_write_error``: Der Executor liest ihn nach SEINEM
                    # nächsten Fehlschlag, und der letzte Befehl gelang.
                    grund = self.last_write_error
                    if not await self._write_block(active):
                        self.last_write_error = grund
                        _LOGGER.warning(
                            "SMA: keepalive rewrite failed (%s) — will retry "
                            "next interval; watchdog may fall back to "
                            "internal mode until then",
                            active,
                        )
        except asyncio.CancelledError:
            pass
        except Exception:
            _LOGGER.exception("SMA: keepalive loop crashed")

    # ------------------------------------------------------------------
    # InverterBase implementation
    # ------------------------------------------------------------------

    async def async_set_charge_limit(self, power_kw: float) -> bool:
        """Set battery max charge power / block charging.

        power_kw=0: block charging (Morgen-Einspeisung) — BatChaMaxW = 0,
        discharge for house consumption stays available (evcc 'HoldCharge').
        power_kw>0: partial charge limit (Einspeisebegrenzung).
        The keepalive rewrites the block until stop. No stuck-register
        guards needed: every write is a complete 6-parameter block.
        """
        if self._nicht_endlich(power_kw):
            return False
        async with self._lock:
            watts = int(max(power_kw, 0.0) * 1000.0)
            block = _block_charge_limit(watts, self._dsch_max_w())
            if not await self._ensure_connected():
                return self._fehler("Modbus nicht verbunden")
            if not await self._write_block(block):
                return False
            self._netzladung_vergessen()
            self._active = block
            self._ladelimit_w = watts
            self._start_keepalive()
            _LOGGER.info(
                "SMA: charge limit set (%.2f kW) — keepalive active", power_kw
            )
            return self._erfolg()

    async def async_set_discharge(
        self, power_kw: float, target_soc: float | None = None
    ) -> bool:
        """Force feed-in at the given power via the grid setpoint.

        GridWSpt = +power_kw regulates the GRID CONNECTION POINT: the
        exported power is directly the EEG-effective power, house
        consumption is compensated on top by the inverter (up to
        BatDschMaxW). SMA has no hardware target-SOC: `target_soc` is
        accepted for interface compatibility only. The plan re-solves every
        minute from the measured SOC, and the executor releases once the
        measured SOC lies ``EXECUTOR_ZIEL_SOC_UNTERSCHRITTEN_PCT`` below the
        target; the watchdog covers the HA-crash case.
        """
        if self._nicht_endlich(power_kw, target_soc):
            return False
        async with self._lock:
            watts = int(max(power_kw, 0.0) * 1000.0)
            block = _block_discharge(watts)
            if not await self._ensure_connected():
                return self._fehler("Modbus nicht verbunden")
            if not await self._write_block(block):
                return False
            # BatDschMaxW gehört jetzt der Einspeisung — kein Deckel mehr.
            self._entladedeckel_w = None
            self._ladelimit_w = None
            self._netzladung_vergessen()
            self._active = block
            self._start_keepalive()
            _LOGGER.info(
                "SMA: grid feed-in setpoint set (%.2f kW) — keepalive active",
                power_kw,
            )
            return self._erfolg()

    async def async_stop_forcible(self) -> bool:
        """Stop forced control, return to automatic mode.

        Writes one neutral block (default mode, full limits, setpoint 0),
        then stops feeding the watchdog — the inverter falls back to its
        internal automatic management within 300 s.
        """
        async with self._lock:
            return await self._freigeben_locked()

    async def _freigeben_locked(self, keepalive_stoppen: bool = True) -> bool:
        """Normal-Block schreiben und das Füttern des Watchdogs beenden.

        Aufrufer hält den Lock. Aus dem Keepalive selbst (Netzladung am Ziel)
        kommt ``keepalive_stoppen=False``: Die Schleife bricht sich nicht
        mitten im Schreiben selbst ab, sondern endet danach von allein.
        """
        if keepalive_stoppen:
            # Clear the active block FIRST so a failed write below cannot
            # race with a concurrent keepalive rewrite of the old block.
            self._vergessen()
            self._cancel_keepalive()
        if not await self._ensure_connected():
            return self._fehler("Modbus nicht verbunden")
        if not await self._write_block(_block_normal()):
            # False → optimizer retries stop next cycle. Even a
            # persistent failure resolves once the watchdog lapses.
            # Aus dem Keepalive bleibt der Ladeblock vermerkt, damit der
            # nächste Takt die Freigabe wiederholt — neu geschrieben wird
            # er nicht mehr, der Watchdog beendet ihn also ohnehin.
            return False
        if not keepalive_stoppen:
            self._vergessen()
        self._freigabe_offen = False
        _LOGGER.info(
            "SMA: stopped forcible mode — watchdog will hand back "
            "to internal automatic management"
        )
        return self._erfolg()

    def _vergessen(self) -> None:
        """Kein Block mehr aktiv — Deckel, Ladelimit, Netzladungsziel weg."""
        self._active = None
        self._entladedeckel_w = None
        self._ladelimit_w = None
        self._netzladung_vergessen()

    # ------------------------------------------------------------------
    # Fahrplan-Steuerschnittstelle (Schedule-Executor)
    # ------------------------------------------------------------------

    @property
    def supports_schedule_control(self) -> bool:
        """Der Fahrplan-Executor darf den SMA stellen."""
        return True

    def _dsch_max_w(self) -> int:
        return DEFAULT_POWER_LIMIT_W if self._entladedeckel_w is None else self._entladedeckel_w

    @property
    def supports_discharge_limit(self) -> bool:
        """Über BatDschMaxW im CmpBMS-Block."""
        return True

    async def async_set_discharge_limit(self, power_kw: float | None) -> bool:
        """Entladedeckel setzen oder aufheben — als vollständiger Block.

        Ein laufendes Ladelimit bleibt im selben Block stehen. Während einer
        Zwangseinspeisung wird der Wert nur gemerkt (der Executor hebt den
        Deckel vor jeder Entladung auf). Ohne anderen Modus ist der Deckel
        ein eigener Block mit Keepalive; aufgehoben geht es zurück in den
        Automatikbetrieb. Fällt Home Assistant aus, gibt der Watchdog
        (300 s) die Batterie frei.
        """
        if power_kw is not None and self._nicht_endlich(power_kw):
            return False
        async with self._lock:
            vorher = self._entladedeckel_w
            self._entladedeckel_w = (
                None if power_kw is None else int(max(power_kw, 0.0) * 1000.0)
            )
            aktiv = self._active
            # Während Zwangseinspeisung oder Netzladung gehört BatDschMaxW
            # dem laufenden Befehl — nur vormerken. Die Netzladung schreibt
            # GridWSpt 0, an ihm allein wäre sie nicht zu erkennen.
            if aktiv is not None and (
                aktiv.grid_w_spt > 0 or aktiv.op_mod == OPMOD_CHARGE
            ):
                return self._erfolg()
            if aktiv is not None and self._ladelimit_w is not None:
                block = _block_charge_limit(self._ladelimit_w, self._dsch_max_w())
            elif self._entladedeckel_w is not None:
                block = _block_entladedeckel(self._entladedeckel_w)
            else:
                block = None
            if not await self._ensure_connected():
                self._entladedeckel_w = vorher
                return self._fehler("Modbus nicht verbunden")
            if block is None:
                self._active = None
                self._cancel_keepalive()
                if not await self._write_block(_block_normal()):
                    self._entladedeckel_w = vorher
                    return False
                return self._erfolg()
            if not await self._write_block(block):
                self._entladedeckel_w = vorher
                return False
            self._active = block
            self._start_keepalive()
            _LOGGER.info(
                "SMA: Entladedeckel %s — keepalive active",
                "aufgehoben" if power_kw is None else f"{power_kw:.2f} kW",
            )
            return self._erfolg()

    # ------------------------------------------------------------------
    # Netzladung (Beta): Batterie aus PV und Netz laden
    # ------------------------------------------------------------------

    @property
    def supports_grid_charge(self) -> bool:
        """Über OpMod 2289 im CmpBMS-Block (Beta, am Gerät noch nicht geprüft).

        Offen (Modulkopf, Punkt 7): ob 2289 mit ChaMin = ChaMax = P wirklich
        aus dem Netz lädt oder nur bei Einspeisung am Netzanschlusspunkt,
        und ob sich SBS und STP SE / SB SE dabei gleich verhalten.
        """
        return True

    async def async_set_grid_charge(
        self, power_kw: float, target_soc: float | None = None
    ) -> bool:
        """Batterie mit ``power_kw`` laden, PV zuerst, den Rest aus dem Netz.

        Vorgegeben wird die Batterieleistung (``_block_grid_charge``) — so
        rechnet auch der Executor, der die Leistung bei jeder Änderung neu
        schreibt. Anders als bei der Entladung ist hier KEIN Netz-Sollwert
        im Spiel (GridWSpt 0): Was die PV nicht liefert, fehlt am
        Netzanschluss und kommt von dort.

        Einen Ziel-Ladestand kennt das CmpBMS nicht, und der Executor
        schreibt nur bei einer Änderung. Der Treiber liest deshalb 30845 bei
        jedem Schreiben und im Keepalive (60 s) und beobachtet dazwischen den
        SOC-Sensor; am Ziel (ohne Ziel 100 %) geht es in den Normal-Block.
        Steht der Ladestand schon dort oder liegt die Leistung unter
        ``NETZLADEN_MIN_KW``, wird nur freigegeben.
        """
        if self._nicht_endlich(power_kw, target_soc):
            return False
        async with self._lock:
            return await self._netzladung_schreiben(power_kw, target_soc)

    async def _netzladung_schreiben(
        self, power_kw: float, target_soc: float | None
    ) -> bool:
        """Netzladung schreiben oder freigeben. Aufrufer hält den Lock."""
        ziel = 100.0 if target_soc is None else min(100.0, float(target_soc))
        leistung = max(0.0, float(power_kw))
        if leistung < NETZLADEN_MIN_KW:
            # Die Netzgrenze lässt gerade nichts zu: wie eine Freigabe. Ein
            # Ladeblock mit 0 W sperrte sonst auch das Laden aus PV.
            return await self._freigeben_locked()
        if not await self._ensure_connected():
            return self._fehler("Modbus nicht verbunden")
        self._netzladung_ziel = ziel
        if await self._netzladung_am_ziel():
            _LOGGER.info(
                "SMA: Netzladung — Ladestand schon am Ziel %.0f %%, nur Freigabe",
                ziel,
            )
            return await self._freigeben_locked()
        # Ein gescheitertes Lesen von 30845 schließt die Verbindung.
        if not await self._ensure_connected():
            # Wie beim Schreibfehler unten: Ein Ziel ohne laufenden Ladeblock
            # gehört zu nichts — sonst hielte ein späterer Keepalive oder
            # Beobachter ein Ziel für eine Ladung, die nie begonnen hat.
            if self._active is None or self._active.op_mod != OPMOD_CHARGE:
                self._netzladung_ziel = None
            return self._fehler("Modbus nicht verbunden")
        watts = int(leistung * 1000.0)
        block = _block_grid_charge(watts)
        if not await self._write_block(block):
            if self._active is None or self._active.op_mod != OPMOD_CHARGE:
                self._netzladung_ziel = None
            return False
        # BatDschMaxW gehört jetzt der Ladung — Deckel und Ladelimit sind
        # Werte eines anderen Blocks (wie bei der Zwangseinspeisung).
        self._entladedeckel_w = None
        self._ladelimit_w = None
        self._active = block
        # Ein neuer Ladeblock ist ein neuer Befehl — eine Freigabe, die für
        # den alten offen war, gilt nicht mehr.
        self._freigabe_offen = False
        self._beobachte_ziel_soc()
        self._start_keepalive()
        _LOGGER.info(
            "SMA: Netzladung %.2f kW bis %.0f %% — keepalive active",
            leistung, ziel,
        )
        return self._erfolg()

    def _soc_sensor_pct(self) -> float | None:
        entity_id = self._config.get(CONF_BATTERY_SOC_SENSOR)
        if not entity_id:
            return None
        try:
            state = self._hass.states.get(entity_id)
            return float(state.state) if state is not None else None
        except (TypeError, ValueError, AttributeError):
            return None

    async def _netzladung_am_ziel(self) -> bool:
        """Ist der Ladestand am Ziel der laufenden Netzladung?

        Zuerst Register 30845 — der Wert, den das Gerät selbst sieht; ist es
        nicht lesbar, der SOC-Sensor. Ohne beide: nicht am Ziel, es bleiben
        der Sensor-Beobachter, der nächste Lauf und der Watchdog. Aufrufer
        hält den Lock und ist verbunden.
        """
        ziel = self._netzladung_ziel
        if ziel is None:
            return False
        soc = await self._read_u32(REG_BATTERY_SOC)
        if soc is None:
            soc = self._soc_sensor_pct()
        return soc is not None and soc >= ziel

    def _beobachte_ziel_soc(self) -> None:
        """Den SOC-Sensor während der Netzladung beobachten.

        Der Executor schreibt nur bei einer Änderung, der Keepalive liest
        30845 nur alle 60 s — dazwischen lüde die Batterie aus dem Netz über
        das Ziel hinaus. Deshalb meldet sich der Treiber wie der
        Victron-Treiber am SOC-Sensor an und gibt am Ziel sofort frei.
        """
        if self._ziel_abmelden is not None:
            return
        soc_sensor = self._config.get(CONF_BATTERY_SOC_SENSOR)
        if not soc_sensor:
            return
        try:
            from homeassistant.helpers.event import async_track_state_change_event
        except ImportError:  # pragma: no cover — Testumgebung
            return
        try:
            from homeassistant.core import callback
        except ImportError:  # pragma: no cover — Testumgebung
            def callback(func: Any) -> Any:
                func._hass_callback = True
                return func

        # @callback ist Pflicht: Eine schlichte Funktion führt HA im
        # Executor-Thread aus, und ``hass.async_create_task`` aus einem
        # fremden Thread weist HA ab — die Freigabe am Ziel-SOC liefe nie,
        # die Batterie lüde bis zum nächsten Keepalive (60 s) weiter aus dem
        # Netz, und jede SOC-Änderung hinterließe einen Fehler im Log.
        # Dasselbe Muster wie im Victron-Treiber und in leistungsspitze.py.
        @callback
        def _soc_geaendert(_event: Any) -> None:
            ziel = self._netzladung_ziel
            soc = self._soc_sensor_pct()
            if ziel is not None and soc is not None and soc >= ziel:
                self._hass.async_create_task(self._ziel_erreicht())

        self._ziel_abmelden = async_track_state_change_event(
            self._hass, [soc_sensor], _soc_geaendert
        )

    async def _ziel_erreicht(self) -> None:
        """Aus dem SOC-Beobachter: unter dem Lock und erst nach erneuter
        Prüfung — ein Befehl dazwischen kann die Netzladung beendet haben."""
        async with self._lock:
            aktiv = self._active
            ziel = self._netzladung_ziel
            if aktiv is None or aktiv.op_mod != OPMOD_CHARGE or ziel is None:
                return
            soc = self._soc_sensor_pct()
            if soc is None or soc < ziel:
                return
            # keepalive_stoppen=False wie im Keepalive selbst: Scheitert die
            # Freigabe, bleiben Ladeblock und Ziel vermerkt und der Keepalive
            # läuft weiter — er schreibt den Ladeblock nicht neu, sondern
            # wiederholt alle 60 s die Freigabe. Mit dem Standard wären Block
            # und Ziel schon vergessen und der Keepalive abgebrochen; der
            # Executor schreibt bei gleicher Leistung nicht neu, das Gerät
            # lüde also bis zum Watchdog (300 s) aus dem Netz weiter.
            if await self._freigeben_locked(keepalive_stoppen=False):
                # Erst nach dem Erfolg: Der Keepalive hat nichts mehr zu tun.
                self._cancel_keepalive()
                _LOGGER.info("SMA: Netzladung am Ziel %.0f %% — Normal-Block", ziel)
            else:
                self._freigabe_offen = True
                _LOGGER.warning(
                    "SMA: Netzladung am Ziel, Freigabe fehlgeschlagen — "
                    "der Keepalive wiederholt sie in 60 s"
                )

    def _netzladung_vergessen(self) -> None:
        # Mit der Netzladung ist auch eine offene Freigabe erledigt: Wer
        # das hier ruft, hat einen anderen Block geschrieben oder trennt.
        self._freigabe_offen = False
        self._netzladung_ziel = None
        if self._ziel_abmelden is not None:
            try:
                self._ziel_abmelden()
            except Exception:  # noqa: BLE001 — Abmelden darf nie werfen
                pass
            self._ziel_abmelden = None

    @property
    def discharge_is_grid_setpoint(self) -> bool:
        """GridWSpt regelt den Netzanschlusspunkt — der Executor gibt den
        Export vor, die Hauslast legt der Wechselrichter selbst obendrauf."""
        return True

    @property
    def ladelimit_vom_geraet_gelesen(self) -> bool:
        """Nein — ``async_get_charge_limit_kw`` gibt den eigenen Block zurück."""
        return False

    async def async_get_charge_limit_kw(self) -> float | None:
        """Aktuell wirksames Ladelimit in kW — aus dem aktiven Block.

        Die CmpBMS-Register sind flüchtige Sollwerte ohne eigenes Modus-Bit:
        Ist kein Block aktiv, läuft das interne Batteriemanagement, und was
        in 40795 steht, sagt nichts über eine Begrenzung aus — es kann der
        letzte Wert vor dem Watchdog-Rückfall sein. Deshalb kein Register-
        lesen, sondern die eigene Wahrheit: der zuletzt geschriebene Block,
        oder None. Guard 1 fällt bei None auf sein letztes Limit bzw. den
        Planwert zurück.
        """
        if self._active is None:
            return None
        return self._active.cha_max_w / 1000.0

    def get_charge_limit_max_kw(self) -> float | None:
        """Unbekannt — die SMA-Register nennen kein Hardware-Maximum.

        Der Block schreibt DEFAULT_POWER_LIMIT_W als "keine Grenze"; das
        Gerät deckelt selbst. Guard 1 hebt deshalb ungeclampt an.
        """
        return None

    def get_max_discharge_power_kw(self) -> float | None:
        """Unbekannt — der Executor nimmt die konfigurierte Entladeleistung."""
        return None

    async def async_get_control_values(self) -> list[dict]:
        """Stellgrößen für die Transparenz-Ansicht — direkt aus den Registern.

        Der SMA wird nicht über HA-Entitäten gestellt, sondern per Modbus;
        get_control_entities() bleibt deshalb leer. Fehlschläge liefern eine
        leere Liste statt zu werfen — die Ansicht ist Diagnose, kein
        Steuerpfad.
        """
        async with self._lock:
            if not await self._ensure_connected():
                return []
            op_mod = await self._read_u32(REG_CMPBMS_OPMOD)
            cha_max = await self._read_u32(REG_BAT_CHA_MAX_W)
            dsch_max = await self._read_u32(REG_BAT_DSCH_MAX_W)
            grid_spt = await self._read_s32(REG_GRID_W_SPT)

        modus = {
            OPMOD_DEFAULT: "Voreinstellung (Limits + Netz-Sollwert gelten)",
            OPMOD_CHARGE: "Laden erzwungen",
            OPMOD_DISCHARGE: "Entladen erzwungen",
            OPMOD_OFF: "Aus",
            OPMOD_AUTO: "Automatik",
        }.get(op_mod, None if op_mod is None else f"OpMod {op_mod}")
        richtung = ""
        if grid_spt is not None:
            if grid_spt > 0:
                richtung = " (Einspeisung)"
            elif grid_spt < 0:
                richtung = " (Bezug)"
        return [
            {
                "label": f"Betriebsart CmpBMS (Register {REG_CMPBMS_OPMOD})",
                "value": modus,
                "unit": None,
                "role": "mode",
            },
            {
                "label": f"Max. Ladeleistung (Register {REG_BAT_CHA_MAX_W})",
                "value": cha_max,
                "unit": "W",
                "role": "charge_limit",
            },
            {
                "label": f"Max. Entladeleistung (Register {REG_BAT_DSCH_MAX_W})",
                "value": dsch_max,
                "unit": "W",
                "role": "discharge_limit",
            },
            {
                "label": f"Netz-Sollwert (Register {REG_GRID_W_SPT}){richtung}",
                "value": grid_spt,
                "unit": "W",
                "role": "forcible",
            },
        ]

    @property
    def is_available(self) -> bool:
        """Whether the inverter is reachable.

        Connection is opened lazily (same rationale as Fronius/Kostal):
        as long as a host is configured, report available — the real TCP
        probe happens inside _ensure_connected when an operation runs.
        """
        return bool(self._host)

    async def async_disconnect(self) -> None:
        """Stop keepalive and disconnect (called on entry unload)."""
        self._cancel_keepalive()
        self._active = None
        self._netzladung_vergessen()
        self._close_client()
