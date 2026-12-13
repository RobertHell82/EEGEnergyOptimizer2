"""Huawei SUN2000 inverter control via HA Huawei Solar services.

Unterstützt Single-Inverter und Master/Slave-Setups mit mehreren
Wechselrichtern + Batterien. Jede Batterie ist in huawei_solar ein eigenes
Gerät (device_id) mit eigenem SOC/Kapazität/Ladelimit und eigenen
forcible_charge/discharge-Services — die Integration summiert nichts über
Geräte hinweg. Dieser Treiber:

- steuert **alle** konfigurierten Batteriegeräte (Laden blockieren / entladen
  / stoppen) statt nur des ersten,
- verteilt die Entladeleistung proportional zur nutzbaren Energie je Batterie,
- liefert über get_combined_battery_state() einen kapazitätsgewichteten
  Gesamt-SOC + Summenkapazität (nur bei ≥2 Geräten; Single-Inverter bleibt
  bit-identisch zum bisherigen Verhalten).

Pro-Gerät-Entities (Ladelimit, SOC, Kapazität) werden über die HA-Entity-
Registry aufgelöst (device_id → Entities) — robust gegen DE/EN-Namen und
abweichende Gerätenamen. Nur im Single-Device-Legacy-Modus greift zusätzlich
der alte globale States-Scan als Fallback.
"""

from __future__ import annotations

import logging
import math
import re
import time
from typing import Any

from .base import InverterBase
from ._distribution import distribute_proportional

_LOGGER = logging.getLogger(__name__)

HUAWEI_DOMAIN = "huawei_solar"
# Wie lange ein zuletzt gelesener SOC weiterverwendet wird, wenn der Sensor
# gerade "unavailable" meldet. huawei_solar setzt die Sensoren bei jedem
# Modbus-Aussetzer kurz aus — auf einer Anlage mehrmals je Stunde. Ohne
# Überbrückung kippt die Leistungsverteilung dann auf Gleichverteilung,
# obwohl sich am Füllstand nichts geändert hat. 15 Minuten sind lang genug
# für diese Lücken und kurz genug, dass ein wirklich toter Sensor auffällt.
SOC_CACHE_MAX_AGE_S = 900
MAX_CHARGE_POWER_CANDIDATES = [
    "number.batteries_maximale_ladeleistung",
    "number.batterien_maximale_ladeleistung",
]
# Die Entity-ID hängt von HA-Sprache und Gerätename zum Erstellzeitpunkt ab —
# Fallback-Suche über sprachtypische Suffixe (DE/EN) statt exakter IDs.
MAX_CHARGE_POWER_SUFFIXES = (
    "maximale_ladeleistung",
    "maximum_charging_power",
)
MAX_DISCHARGE_POWER_SUFFIXES = (
    "maximale_entladeleistung",
    "maximum_discharging_power",
)
# Per-Batterie-Sensoren (für Combined-SOC + proportionale Entladung). Innerhalb
# eines Geräts (registry-gefiltert) eindeutig, daher reicht Suffix-Matching.
SOC_SUFFIXES = (
    "batterieladung",
    "battery_state_of_capacity",
    "state_of_capacity",
)
CAPACITY_SUFFIXES = (
    "akkukapazitat",
    "rated_capacity",
    "nutzbare_kapazitat",
)
# Notstrom-Ladestand (Backup Power SOC) — der Wechselrichter hält diesen
# Anteil hardwareseitig zurück; der Fahrplan liest ihn als Untergrenze ein.
BACKUP_SOC_SUFFIXES = (
    "backup_power_ladestand",
    "backup_power_soc",
    "backup_power_state_of_charge",
)


# Darunter ist eine Netzladung eine Freigabe (wie in den anderen Treibern).
NETZLADEN_MIN_KW = 0.05

class HuaweiInverter(InverterBase):
    """Huawei SUN2000 inverter control via HA Huawei Solar services."""

    def __init__(self, hass: Any, config: dict) -> None:
        super().__init__(hass, config)
        # Multi-Device: Liste aller Batteriegeräte. Fallback auf Legacy-Single-
        # Key, damit Bestandsanlagen ohne Neukonfiguration weiterlaufen.
        ids = list(config.get("huawei_device_ids") or [])
        if not ids:
            single = config.get("huawei_device_id")
            if single:
                ids = [single]
        if not ids:
            raise ValueError(
                "HuaweiInverter requires 'huawei_device_id' in config — "
                "device was not auto-detected. Re-run setup wizard to detect the Huawei device."
            )
        self._device_ids: list[str] = ids
        # Zuletzt je Gerät geschriebenes Ladelimit (kW) — nur Anzeige.
        self._last_charge_split: dict[str, float] = {}
        # Letzter gültiger SOC je Gerät: (wert_pct, monotonic_s)
        self._soc_cache: dict[str, tuple[float, float]] = {}
        # Pro Gerät das Ladeleistungs-Entity auflösen (None = noch nicht da).
        self._charge_entities: dict[str, str | None] = {
            did: self._resolve_charge_entity(did) for did in ids
        }
        if all(v is None for v in self._charge_entities.values()):
            _LOGGER.warning(
                "Huawei: Kein Ladeleistungs-Entity gefunden (erwartet: %s). "
                "Laden-Blockieren (Morgen-Einspeisung) bleibt deaktiviert, bis das "
                "Entity verfügbar ist. Prüfe, ob die huawei_solar-Integration mit "
                "erweiterten Berechtigungen (Installer-Login) eingerichtet ist.",
                MAX_CHARGE_POWER_CANDIDATES,
            )

    # ------------------------------------------------------------------
    # Backwards-compat: erstes (oder einziges) Ladeleistungs-Entity.
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Entity-Auflösung
    # ------------------------------------------------------------------
    def _registry_entities_for_device(self, device_id: str) -> list[str]:
        """Alle Entity-IDs, die in der HA-Registry diesem Gerät zugeordnet sind."""
        try:
            from homeassistant.helpers import entity_registry as er

            ent_reg = er.async_get(self._hass)
            return [
                e.entity_id
                for e in ent_reg.entities.values()
                if e.device_id == device_id
            ]
        except Exception:
            # Keine Registry verfügbar (z. B. Test-Umgebung) → leer, Aufrufer
            # fällt auf den globalen States-Scan zurück.
            return []

    def _parent_device_id(self, device_id: str) -> str | None:
        """Eltern-Wechselrichter (via_device) eines Batterie-Geräts, falls vorhanden.

        Huawei exponiert das Lade-Limit-Number am WR-Gerät, ``huawei_device_ids``
        zeigen aber auf die BATTERIE-Geräte. Die Batterie hängt in der Device-
        Registry per ``via_device`` an ihrem Wechselrichter.
        """
        try:
            from homeassistant.helpers import device_registry as dr

            dev_reg = dr.async_get(self._hass)
            dev = dev_reg.async_get(device_id)
            parent = getattr(dev, "via_device_id", None) if dev else None
            return parent if isinstance(parent, str) else None
        except Exception:
            return None

    def _device_entity_by_suffix(
        self, device_id: str, domain: str, suffixes: tuple[str, ...]
    ) -> str | None:
        """Entity dieses Geräts in `domain`, dessen Name auf ein Suffix endet.

        Word-Boundary-Check (Suffix beginnt an einer ``_``-Grenze), damit
        z. B. ``maximale_entladeleistung`` nicht als Lade-Entity durchgeht.

        huawei_solar hängt bei Master/Slave einen Geräte-Index an das ENDE des
        Namens (``batterien_batterieladung_2`` für den Slave). Dieses optionale
        ``_<zahl>``-Suffix wird vor dem Vergleich entfernt, damit der Slave-
        Sensor genauso gefunden wird wie der des Masters.
        """
        for eid in self._registry_entities_for_device(device_id):
            if not eid.startswith(f"{domain}."):
                continue
            name = eid.split(".", 1)[1]
            core = re.sub(r"_\d+$", "", name)
            for suf in suffixes:
                for cand in (name, core):
                    if cand.endswith(suf) and (
                        cand == suf or cand[: -len(suf)].endswith("_")
                    ):
                        return eid
        return None

    def _device_or_parent_entity_by_suffix(
        self, device_id: str, domain: str, suffixes: tuple[str, ...]
    ) -> str | None:
        """Wie ``_device_entity_by_suffix``, sucht aber auch am Eltern-WR.

        Huawei hängt die Leistungsgrenzen — Lade- wie Entladeleistung — als
        Number-Entities ans Wechselrichter-Gerät, ``huawei_device_ids`` zeigen
        dagegen auf die Batterie-Geräte. Wer nur am Batterie-Gerät sucht,
        findet sie bei Master/Slave nie.
        """
        eid = self._device_entity_by_suffix(device_id, domain, suffixes)
        if eid and self._hass.states.get(eid) is not None:
            return eid
        parent_id = self._parent_device_id(device_id)
        if parent_id:
            eid = self._device_entity_by_suffix(parent_id, domain, suffixes)
            if eid and self._hass.states.get(eid) is not None:
                return eid
        return None

    def _resolve_charge_entity(self, device_id: str) -> str | None:
        """Find this device's max-charge-power entity, or None if not (yet) there."""
        # 1. Registry: number-Entity dieses Geräts mit Lade-Suffix.
        eid = self._device_entity_by_suffix(
            device_id, "number", MAX_CHARGE_POWER_SUFFIXES
        )
        if eid and self._hass.states.get(eid) is not None:
            _LOGGER.debug("Huawei: Using charge power entity %s (registry)", eid)
            return eid
        # 2. Eltern-Wechselrichter: Das Lade-Limit-Number hängt bei Huawei am
        #    WR-Gerät, nicht am Batterie-Gerät — huawei_device_ids zeigen aber auf
        #    die Batterien. Über via_device das Eltern-WR-Gerät auflösen. Nötig für
        #    Master/Slave, wo Schritt 1 (Batterie-Gerät) leer ausgeht (sonst bleibt
        #    Laden-Blockieren / Morgen-Einspeisung wirkungslos).
        parent_id = self._parent_device_id(device_id)
        if parent_id:
            eid = self._device_entity_by_suffix(
                parent_id, "number", MAX_CHARGE_POWER_SUFFIXES
            )
            if eid and self._hass.states.get(eid) is not None:
                _LOGGER.debug(
                    "Huawei: Using charge power entity %s (via parent inverter %s)",
                    eid, parent_id,
                )
                return eid
        # 3. Single-Device-Fallback: globaler States-Scan (Legacy-Bestandsanlagen).
        #    Bei Multi-Device unzulässig — würde beiden Geräten dasselbe Entity
        #    zuweisen.
        if len(self._device_ids) <= 1:
            for entity_id in MAX_CHARGE_POWER_CANDIDATES:
                if self._hass.states.get(entity_id) is not None:
                    _LOGGER.debug("Huawei: Using charge power entity %s", entity_id)
                    return entity_id
            for state in self._hass.states.async_all("number"):
                if any(
                    state.entity_id.endswith(f"_{suffix}")
                    for suffix in MAX_CHARGE_POWER_SUFFIXES
                ):
                    _LOGGER.debug(
                        "Huawei: Using charge power entity %s (suffix match)",
                        state.entity_id,
                    )
                    return state.entity_id
        return None

    def _ensure_charge_entity(self, device_id: str) -> str | None:
        """Re-resolve lazily — the entity may appear after a slow huawei_solar start."""
        if self._charge_entities.get(device_id) is None:
            resolved = self._resolve_charge_entity(device_id)
            if resolved is not None:
                self._charge_entities[device_id] = resolved
                _LOGGER.info(
                    "Huawei: Ladeleistungs-Entity nachträglich gefunden: %s",
                    resolved,
                )
        return self._charge_entities.get(device_id)

    # ------------------------------------------------------------------
    # Sensor-Reads (pro Gerät)
    # ------------------------------------------------------------------
    def _read_sensor_float(self, entity_id: str | None) -> float | None:
        """Read an entity state and parse as float. Returns None if unavailable."""
        if not entity_id:
            return None
        state = self._hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown", None):
            return None
        try:
            return float(state.state)
        except (ValueError, TypeError):
            return None

    def _entity_verfuegbar(self, entity_id: str | None) -> bool:
        """Steht die Entität mit einem Wert da? ``number.set_value`` auf eine
        ``unavailable``-Entität kommt ohne Ausnahme zurück und schreibt nichts
        — ein ``True`` danach wäre eines ohne Wirkung."""
        if not entity_id:
            return False
        state = self._hass.states.get(entity_id)
        return state is not None and state.state not in ("unavailable", "unknown", None)

    def _get_max_charge_power(self, entity_id: str) -> float:
        """Read the hardware max of the charge power number entity."""
        state = self._hass.states.get(entity_id)
        if state is None:
            return 5000.0
        return float(state.attributes.get("max", 5000))

    def _read_battery_soc_pct(self, device_id: str) -> float | None:
        """SOC dieses Geräts in %, kurze Sensoraussetzer überbrückt.

        Ein Füllstand ändert sich nicht sprunghaft; ein fehlender Messwert
        bedeutet fast immer einen Modbus-Aussetzer, nicht eine leere
        Batterie. Der letzte gelesene Wert gilt daher bis
        SOC_CACHE_MAX_AGE_S weiter — danach None, damit ein dauerhaft
        toter Sensor nicht unbemerkt eine Verteilung trägt.
        """
        eid = self._device_entity_by_suffix(device_id, "sensor", SOC_SUFFIXES)
        val = self._read_sensor_float(eid)
        now = time.monotonic()
        if val is not None:
            self._soc_cache[device_id] = (val, now)
            return val
        gepuffert = self._soc_cache.get(device_id)
        if gepuffert is not None and now - gepuffert[1] <= SOC_CACHE_MAX_AGE_S:
            _LOGGER.debug(
                "Huawei: SOC von %s nicht lesbar — letzter Wert %.1f %% "
                "(%.0f s alt) wird weiterverwendet",
                device_id, gepuffert[0], now - gepuffert[1],
            )
            return gepuffert[0]
        return None

    def _read_battery_capacity_kwh(self, device_id: str) -> float | None:
        """Battery capacity (kWh) for a device.

        Sensor value wins; falls back to the per-device manual capacity from
        config (``huawei_battery_capacities``) — required on installations
        where huawei_solar exposes no akkukapazitat value.
        """
        eid = self._device_entity_by_suffix(device_id, "sensor", CAPACITY_SUFFIXES)
        cap = None
        if eid:
            # Dieselbe Regel wie der Fahrplan für den Kapazitäts-Sensor
            # (power_readings): Einheit Wh — oder ohne Einheit über 1000 —
            # heißt Wh. huawei_solar liefert die Kapazität in Wh (15000 für
            # 15 kWh); ungeprüft übernommen rechnete der Plan bei
            # Master/Slave mit einer 25-MWh-Batterie, und im Mischfall
            # (Sensor + manueller Wert) hing die Verteilung fast ganz an
            # einem Gerät.
            from ..const import CONF_BATTERY_CAPACITY_SENSOR
            from ..power_readings import resolve_battery_capacity_kwh

            cap = resolve_battery_capacity_kwh(
                self._hass, {CONF_BATTERY_CAPACITY_SENSOR: eid}
            )
        if cap is not None and cap > 0:
            return cap
        manual = (self._config.get("huawei_battery_capacities") or {}).get(device_id)
        if manual:
            try:
                val = float(manual)
                if val > 0:
                    return val
            except (ValueError, TypeError):
                pass
        return None

    def _read_max_discharge_power_w(self, device_id: str) -> float | None:
        """Hardware-Maximum der Entladeleistung (W) aus der Number-Entität.

        Die Entität hängt am Wechselrichter, nicht an der Batterie — deshalb
        über ``_device_or_parent_entity_by_suffix``. Ohne den Eltern-Fallback
        lief die proportionale Verteilung bei Master/Slave immer in den
        Gleich-Split (``_compute_discharge_distribution`` → None).
        """
        eid = self._device_or_parent_entity_by_suffix(
            device_id, "number", MAX_DISCHARGE_POWER_SUFFIXES
        )
        if not eid:
            return None
        state = self._hass.states.get(eid)
        if state is None:
            return None
        try:
            return float(state.attributes.get("max", state.state))
        except (ValueError, TypeError):
            return None

    # ------------------------------------------------------------------
    # Combined battery state (Multi-Device)
    # ------------------------------------------------------------------
    def get_combined_battery_state(self) -> tuple[float | None, float | None]:
        """Capacity-weighted SOC + total capacity across all battery devices.

        Nur bei ≥2 Geräten aktiv — Single-Inverter liefert (None, None), sodass
        der Optimizer wie bisher den konfigurierten battery_soc_sensor nutzt.

        Liegen alle Einzelkapazitäten vor (Sensor oder manuell), wird der SOC
        kapazitätsgewichtet und die Summenkapazität zurückgegeben. Fehlt eine
        Kapazität (manche Huawei-Anlagen liefern keinen akkukapazitat-Wert),
        wird auf den ungewichteten SOC-Mittelwert zurückgegriffen und keine
        Kapazität gemeldet (Optimizer nutzt dann battery_capacity_kwh). So geht
        der SOC nie verloren, nur weil die Kapazität fehlt.

        Fehlt dagegen der SOC eines Geräts (auch nach dem SOC-Puffer von
        ``SOC_CACHE_MAX_AGE_S``), gilt der ganze Zustand als unbekannt:
        (None, None). Sonst plante der Fahrplan mit der Kapazität und dem
        SOC des anderen Geräts allein — einer halben Batterie, ohne dass es
        jemand merkt. Unbekannt dagegen greift der 5-Minuten-Puffer des
        Fahrplans und danach sein lauter Abbruch.
        """
        if len(self._device_ids) < 2:
            return (None, None)
        socs: list[float] = []
        total_cap = 0.0
        weighted = 0.0
        all_caps = True
        for did in self._device_ids:
            soc = self._read_battery_soc_pct(did)
            if soc is None:
                _LOGGER.debug(
                    "Huawei: kein SOC für %s — kombinierter Zustand unbekannt", did
                )
                return (None, None)
            socs.append(soc)
            cap = self._read_battery_capacity_kwh(did)
            if cap is not None and cap > 0:
                total_cap += cap
                weighted += soc * cap
            else:
                all_caps = False
        if not socs:
            return (None, None)
        if all_caps and total_cap > 0:
            return (weighted / total_cap, total_cap)
        _LOGGER.debug(
            "Huawei: Combined-SOC ohne vollständige Kapazitäten — ungewichteter "
            "Mittelwert über %d Batterie(n)", len(socs),
        )
        return (sum(socs) / len(socs), None)

    @property
    def has_combined_battery_state(self) -> bool:
        """≥2 Batteriegeräte → Combined-Sensoren anlegen (strukturell).

        Bewusst nicht wertbasiert: huawei_solar exponiert die SOC-Sensoren beim
        Start teils erst nach >10s. Der Combined-Sensor wird trotzdem angelegt
        und füllt sich, sobald die Quell-Sensoren verfügbar sind.
        """
        return len(self._device_ids) >= 2

    def _compute_discharge_distribution(
        self, total_kw: float, ziel_soc: float | None = None
    ) -> dict | None:
        """Per-device discharge power proportional to usable energy.

        usable_kwh = (soc% − Ziel-SOC) × capacity. Ohne Ziel (Entladedeckel)
        ist die Reserve 0 — relevant ist nur das Verhältnis der Batterien.
        Mit Ziel zählt nur, was über ihm liegt: Jedes Gerät bekommt denselben
        Ziel-SOC, und ein Gerät, das schon darunter liegt, entlädt nicht —
        sein Anteil fehlte an der Einspeisung (A 80 %, B 30 %, Ziel 50 %).
        Returns None, wenn ein Sensor fehlt → Aufrufer nutzt Gleichverteilung.
        """
        boden = float(ziel_soc) if ziel_soc is not None else 0.0
        units = []
        for did in self._device_ids:
            soc = self._read_battery_soc_pct(did)
            cap = self._read_battery_capacity_kwh(did)
            max_w = self._read_max_discharge_power_w(did)
            if soc is None or cap is None or max_w is None:
                _LOGGER.debug(
                    "Huawei: %s missing sensor for proportional split "
                    "(soc=%s cap=%s max_w=%s) — fallback to equal",
                    did, soc, cap, max_w,
                )
                return None
            units.append({
                "device_id": did,
                "usable_kwh": max(0.0, cap * (soc - boden) / 100.0),
                "max_kw": max_w / 1000.0,
            })
        return distribute_proportional(total_kw, units, id_key="device_id")

    def _compute_charge_distribution(
        self, total_kw: float, ziel_soc: float | None = None
    ) -> dict | None:
        """Per-device charge limit proportional to free room, capped at its max.

        Das Ladelimit ist ein Deckel je Gerät, kein Systemwert: Derselbe Wert
        auf beide Geräte geschrieben ergibt die doppelte Systemleistung (zwei
        Wechselrichter mit je 4 kW laden 8 kW, obwohl der Fahrplan 4 kW will).
        Aufgeteilt wird nach freiem Platz ((100 − SOC) × Kapazität), damit eine
        fast volle Batterie ihren Anteil an die andere abgibt, statt ihn
        ungenutzt zu binden.

        Mit Ziel-SOC (Netzladung) zählt der Platz bis zum Ziel statt bis 100:
        Ein Gerät, das schon darüber liegt, nimmt nichts mehr auf.

        Returns None, wenn ein Sensor fehlt → Aufrufer nutzt Gleichverteilung.
        """
        decke = float(ziel_soc) if ziel_soc is not None else 100.0
        units = []
        for did in self._device_ids:
            soc = self._read_battery_soc_pct(did)
            cap = self._read_battery_capacity_kwh(did)
            eid = self._ensure_charge_entity(did)
            if soc is None or cap is None or eid is None:
                _LOGGER.debug(
                    "Huawei: %s missing sensor for charge split "
                    "(soc=%s cap=%s entity=%s) — fallback to equal",
                    did, soc, cap, eid,
                )
                return None
            units.append({
                "device_id": did,
                "usable_kwh": max(0.0, cap * (decke - soc) / 100.0),
                "max_kw": self._get_max_charge_power(eid) / 1000.0,
            })
        return distribute_proportional(total_kw, units, id_key="device_id")

    # ------------------------------------------------------------------
    # Fahrplan-Steuerschnittstelle (Schedule-Executor)
    # ------------------------------------------------------------------
    @property
    def supports_schedule_control(self) -> bool:
        """Huawei ist der einzige Treiber, den der Fahrplan-Executor steuert."""
        return True

    def get_control_entities(self) -> list[dict]:
        """Alle Entitäten, über die wir dieses Gerät stellen — samt Rolle.

        Nur was tatsächlich existiert; Master/Slave liefert pro Batterie eine
        eigene Zeile, damit im Panel sichtbar wird, wenn ein Gerät abweicht.
        """
        rows: list[dict] = []
        multi = len(self._device_ids) > 1
        for idx, did in enumerate(self._device_ids, start=1):
            tag = f" (Batterie {idx})" if multi else ""
            charge = self._ensure_charge_entity(did)
            if charge:
                rows.append(
                    {
                        "label": f"Ladeleistung max{tag}",
                        "entity_id": charge,
                        "role": "charge_limit",
                        # Systemwert ÷ Geräte: Ohne das zeigte die Ansicht in
                        # jeder Zeile den Fahrplanwert und behauptete damit,
                        # er stünde auf jedem Gerät.
                        "written_device_kw": self._last_charge_split.get(did),
                    }
                )
            discharge = self._device_entity_by_suffix(
                did, "number", MAX_DISCHARGE_POWER_SUFFIXES
            )
            if discharge:
                rows.append(
                    {
                        "label": f"Entladeleistung max{tag}",
                        "entity_id": discharge,
                        "role": "discharge_limit",
                    }
                )
            backup = self._device_entity_by_suffix(did, "number", BACKUP_SOC_SUFFIXES)
            if backup:
                rows.append(
                    {
                        "label": f"Notstrom-Ladestand{tag}",
                        "entity_id": backup,
                        "role": "backup_soc",
                    }
                )
            forcible = self._device_entity_by_suffix(
                did, "sensor", ("forcible_charge", "forcible_charge_discharge")
            )
            if forcible:
                rows.append(
                    {
                        "label": f"Zwangsladung/-entladung{tag}",
                        "entity_id": forcible,
                        "role": "forcible",
                    }
                )
            mode = self._device_entity_by_suffix(
                did, "select", ("betriebsmodus", "working_mode")
            )
            if mode:
                rows.append(
                    {"label": f"Betriebsmodus{tag}", "entity_id": mode, "role": "mode"}
                )
        return rows

    async def async_get_charge_limit_kw(self) -> float | None:
        """Aktuell gesetztes Ladelimit in kW aus der Number-Entität (W→kW).

        Bei mehreren Batterien die SUMME: Jedes Gerät lädt bis zu seinem
        eigenen Limit, das System also bis zur Summe. async_set_charge_limit
        teilt den Systemwert auf die Geräte auf — der gelesene Systemstand,
        von dem Guard 1 weiterrechnet, ist entsprechend die Summe.

        Hängen zwei Batterien an DERSELBEN Entität, zählt sie einmal. Ist
        eine Entität nicht lesbar, ist der Systemstand unbekannt (None) — eine
        Teilsumme ließe Guard 1 von der halben Basis weiterrechnen.
        """
        values: dict[str, float] = {}
        for did in self._device_ids:
            eid = self._ensure_charge_entity(did)
            if eid in values:
                continue
            val = self._read_sensor_float(eid)
            if val is None:
                return None
            values[eid] = val / 1000.0
        return sum(values.values()) if values else None

    def get_charge_limit_max_kw(self) -> float | None:
        """Hardware-Maximum des Ladelimits in kW — SUMME über alle Geräte.

        Das Limit wird auf die Geräte verteilt (async_set_charge_limit),
        also ist die Systemgrenze die Summe der Einzelmaxima — analog zu
        get_max_discharge_power_kw.
        """
        values: dict[str, float] = {}
        for did in self._device_ids:
            eid = self._ensure_charge_entity(did)
            if eid is None or eid in values or self._hass.states.get(eid) is None:
                # Eine gemeinsame Entität zählt einmal (sonst hob Guard 1
                # über das Doppelte des Geräts hinaus).
                continue
            values[eid] = self._get_max_charge_power(eid) / 1000.0
        return sum(values.values()) if values else None

    def get_max_discharge_power_kw(self) -> float | None:
        """Maximale Entladeleistung in kW — SUMME über alle Batteriegeräte.

        Die Entladung wird proportional über die Geräte verteilt
        (async_set_discharge), also ist die Systemgrenze die Summe der
        Einzelmaxima.
        """
        total = 0.0
        found = False
        for did in self._device_ids:
            max_w = self._read_max_discharge_power_w(did)
            if max_w is not None:
                total += max_w / 1000.0
                found = True
        return total if found else None

    def get_backup_reserve_soc_pct(self) -> float | None:
        """Hardwareseitig zurückgehaltener Notstrom-Ladestand in %.

        Quelle ist die Number-Entität backup_power_ladestand/-soc des
        Batteriegeräts. Bei mehreren Geräten gewinnt das MAXIMUM — die
        strengste Reserve bestimmt, wie tief real entladen werden kann.
        """
        values: list[float] = []
        for did in self._device_ids:
            eid = self._device_entity_by_suffix(did, "number", BACKUP_SOC_SUFFIXES)
            val = self._read_sensor_float(eid)
            if val is None and len(self._device_ids) <= 1:
                # Legacy-Fallback ohne Registry (analog _resolve_charge_entity)
                try:
                    for state in self._hass.states.async_all("number"):
                        if any(
                            state.entity_id.endswith(f"_{suf}")
                            for suf in BACKUP_SOC_SUFFIXES
                        ):
                            val = self._read_sensor_float(state.entity_id)
                            break
                except Exception:
                    val = None
            if val is not None:
                values.append(val)
        return max(values) if values else None

    # ------------------------------------------------------------------
    # Control
    # ------------------------------------------------------------------
    async def async_set_charge_limit(self, power_kw: float) -> bool:
        """Set the SYSTEM max charge power, split across all devices.

        power_kw ist der Fahrplanwert fürs Gesamtsystem. Bei mehreren Geräten
        wird er proportional zum freien Batterieplatz aufgeteilt (gedeckelt am
        Gerätemaximum) — denselben Wert auf jedes Gerät zu schreiben würde die
        Systemleistung vervielfachen. Fällt auf Gleichverteilung zurück, wenn
        ein Batteriesensor fehlt.

        power_kw=0 blocks charging, any other value sets the limit. A device
        without a resolvable charge entity is skipped (logged); a partial
        failure returns False so the optimizer treats it conservatively.
        """
        if self._nicht_endlich(power_kw):
            return False
        if len(self._device_ids) > 1:
            distribution = self._compute_charge_distribution(power_kw)
            if distribution is None:
                per = power_kw / len(self._device_ids)
                distribution = {did: per for did in self._device_ids}
                _LOGGER.info(
                    "Huawei: Ladelimit gleich verteilt (Sensor-Fallback): "
                    "%.2f kW × %d", per, len(self._device_ids),
                )
            else:
                _LOGGER.info(
                    "Huawei: Ladelimit proportional verteilt (gesamt %.2f kW): %s",
                    power_kw,
                    {did: f"{kw:.2f}kW" for did, kw in distribution.items()},
                )
        else:
            distribution = {did: power_kw for did in self._device_ids}
        # Für die Transparenzansicht: Was steht je Gerät, nicht was der
        # Fahrplan als Systemwert wollte.
        self._last_charge_split = dict(distribution)
        any_ok = False
        all_ok = True
        # Je ENTITÄT einmal schreiben: Hängen zwei Batterien an derselben
        # (ein Wechselrichter, zwei Pakete), bekommt sie die Summe ihrer
        # Anteile, geklemmt an ihr Maximum — zweimal geschrieben gälte nur
        # der letzte Anteil, und das Rücklesen zählte doppelt (wie beim
        # Entladedeckel).
        ziele: dict[str, float] = {}
        for did in self._device_ids:
            entity_id = self._ensure_charge_entity(did)
            if entity_id is None:
                _LOGGER.warning(
                    "Huawei: Ladelimit %.1f kW für %s nicht gesetzt — "
                    "kein Ladeleistungs-Entity verfügbar",
                    power_kw, did,
                )
                all_ok = False
                self._fehler("Ladeleistungs-Entität nicht auflösbar")
                continue
            if not self._entity_verfuegbar(entity_id):
                # Ein Limit, das nicht ankam, darf nicht als geschrieben
                # gelten — schon gar nicht „Laden blockiert".
                all_ok = False
                self._fehler("Ladeleistungs-Entität nicht verfügbar")
                continue
            ziele[entity_id] = ziele.get(entity_id, 0.0) + distribution.get(did, 0.0) * 1000
        for entity_id, watt in ziele.items():
            power_w = int(min(watt, self._get_max_charge_power(entity_id)))
            try:
                await self._hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": entity_id, "value": power_w},
                    blocking=True,
                )
                any_ok = True
            except Exception as exc:
                _LOGGER.exception(
                    "Huawei: Failed to set charge limit via %s", entity_id
                )
                all_ok = False
                self._fehler(f"number.set_value: {type(exc).__name__}")
        return self._erfolg() if (any_ok and all_ok) else False

    async def async_set_discharge(
        self, power_kw: float, target_soc: float | None = None
    ) -> bool:
        """Start forced battery discharge across all devices.

        Total power is distributed proportional to each battery's usable
        energy, capped at its max discharge power. Falls back to an equal
        split when any battery sensor is unavailable.
        """
        if self._nicht_endlich(power_kw, target_soc):
            return False
        soc = max(int(target_soc) if target_soc is not None else 12, 12)
        distribution = self._compute_discharge_distribution(power_kw, target_soc)
        if distribution is None:
            per = power_kw / len(self._device_ids)
            distribution = {did: per for did in self._device_ids}
            _LOGGER.info(
                "Huawei: discharge equal split (sensor fallback): %.2f kW × %d",
                per, len(self._device_ids),
            )
        else:
            _LOGGER.info(
                "Huawei: discharge proportional split (total %.2f kW): %s",
                power_kw,
                {did: f"{kw:.2f}kW" for did, kw in distribution.items()},
            )
        any_ok = False
        all_ok = True
        for did in self._device_ids:
            power_w = str(int(distribution.get(did, 0.0) * 1000))
            try:
                await self._hass.services.async_call(
                    HUAWEI_DOMAIN,
                    "forcible_discharge_soc",
                    {
                        "device_id": did,
                        "power": power_w,
                        "target_soc": soc,
                    },
                    blocking=True,
                )
                any_ok = True
            except Exception as exc:
                _LOGGER.exception("Huawei: Failed to set discharge on %s", did)
                all_ok = False
                # Nur der Ausnahmetyp, nie die Meldung: Sie trägt die
                # device_id und machte aus jeder Anlage einen eigenen Fall.
                self._fehler(f"forcible_discharge_soc: {type(exc).__name__}")
        return self._erfolg() if (any_ok and all_ok) else False

    @property
    def supports_grid_charge(self) -> bool:
        """„Batterie aus dem Netz laden" (Beta) — über forcible_charge_soc."""
        return True

    async def async_set_grid_charge(
        self, power_kw: float, target_soc: float | None = None
    ) -> bool:
        """Zwangsladung mit ``power_kw`` bis ``target_soc`` auf allen Geräten.

        Aufgeteilt wie das Ladelimit, nach freiem Platz. Vorher geht das
        Ladelimit je Gerät auf sein Maximum: Steht vom vorigen Slot noch
        „Laden begrenzt auf 0 kW", liefe die Zwangsladung sonst gegen diesen
        Deckel. Beendet wird sie mit ``async_stop_forcible()``
        (``stop_forcible_charge`` stoppt Laden wie Entladen).

        Feldtest offen: ob das Gerät dafür „Laden aus dem Netz" eingeschaltet
        braucht (Netzlade-Abschalt-SOC, maximale Netzladeleistung).
        """
        if self._nicht_endlich(power_kw, target_soc):
            return False
        if float(power_kw) < NETZLADEN_MIN_KW:
            # Nichts aus dem Netz (die Netzgrenze lässt gerade nichts zu, etwa
            # beim Kochen an der Spitzenkappungsgrenze): eine Freigabe wie bei
            # den anderen sechs Treibern. Eine Zwangsladung mit 0 kW hielte die
            # Batterie fest, und das Haus käme ganz aus dem Netz — über die
            # Grenze, die gerade geschützt werden soll (Review 06.11.2026).
            return await self.async_stop_forcible()
        soc = 100 if target_soc is None else int(math.ceil(float(target_soc)))
        soc = max(12, min(100, soc))
        distribution = self._compute_charge_distribution(power_kw, soc)
        if distribution is None:
            per = power_kw / len(self._device_ids)
            distribution = {did: per for did in self._device_ids}
        _LOGGER.info(
            "Huawei: Netzladung %.2f kW bis %d %%: %s",
            power_kw, soc, {did: f"{kw:.2f}kW" for did, kw in distribution.items()},
        )
        any_ok = False
        all_ok = True
        for did in self._device_ids:
            eid = self._ensure_charge_entity(did)
            if eid is not None and not self._entity_verfuegbar(eid):
                # Das Ladelimit (womöglich 0 vom vorigen Slot) lässt sich
                # gerade nicht aufheben — die Zwangsladung liefe dagegen.
                all_ok = False
                self._fehler("Ladeleistungs-Entität nicht verfügbar")
                continue
            if eid is not None:
                try:
                    await self._hass.services.async_call(
                        "number",
                        "set_value",
                        {"entity_id": eid, "value": self._get_max_charge_power(eid)},
                        blocking=True,
                    )
                except Exception as exc:
                    _LOGGER.exception("Huawei: Ladelimit vor der Netzladung auf %s", did)
                    all_ok = False
                    self._fehler(f"number.set_value: {type(exc).__name__}")
                    continue
            try:
                await self._hass.services.async_call(
                    HUAWEI_DOMAIN,
                    "forcible_charge_soc",
                    {
                        "device_id": did,
                        "power": str(int(distribution.get(did, 0.0) * 1000)),
                        "target_soc": soc,
                    },
                    blocking=True,
                )
                any_ok = True
            except Exception as exc:
                _LOGGER.exception("Huawei: Netzladung auf %s fehlgeschlagen", did)
                all_ok = False
                self._fehler(f"forcible_charge_soc: {type(exc).__name__}")
        return self._erfolg() if (any_ok and all_ok) else False

    async def async_stop_forcible(self) -> bool:
        """Stop forced charge/discharge on all devices, return to automatic mode.

        Per device: stop any forcible charge/discharge FIRST, then restore
        max charge power (if entity available). Each step has its own try —
        a rejected charge-limit value must never keep a running forced
        discharge alive. Each device is handled independently so a partial
        Modbus failure does not block the rest. The release counts as failed
        if either step fails on any device (the caller retries).
        """
        all_ok = True
        stopp_fehler: str | None = None
        for did in self._device_ids:
            # Zuerst der Stopp, in eigenem try: Er ist der Teil, der Energie
            # bewegt. Scheiterte bisher das Zurücksetzen des Ladelimits davor,
            # lief die Zwangsentladung bis zum Ziel-Ladestand weiter.
            try:
                await self._hass.services.async_call(
                    HUAWEI_DOMAIN,
                    "stop_forcible_charge",
                    {"device_id": did},
                    blocking=True,
                )
            except Exception as exc:
                _LOGGER.exception("Huawei: Failed to stop forcible mode on %s", did)
                all_ok = False
                stopp_fehler = f"stop_forcible_charge: {type(exc).__name__}"
                self._fehler(stopp_fehler)
            entity_id = self._ensure_charge_entity(did)
            if entity_id is None:
                # Ohne Number-Entität bleibt ein zuvor gesetztes Ladelimit
                # stehen — als Erfolg gemeldet würde es nie erneut versucht
                # und die Batterie lädt dauerhaft nicht mehr.
                _LOGGER.warning(
                    "Huawei: Ladelimit auf %s nicht zurücksetzbar — Entität nicht auflösbar", did
                )
                all_ok = False
                self._fehler("Ladeleistungs-Entität nicht auflösbar")
                continue
            if not self._entity_verfuegbar(entity_id):
                # Das Zurücksetzen ginge ins Leere: Ein „Laden begrenzt auf
                # 0 kW" bliebe stehen, und der Executor hielte „freigegeben"
                # fest, ohne je zurückzulesen. Als Fehlschlag wird die
                # Freigabe wiederholt.
                all_ok = False
                self._fehler("Ladeleistungs-Entität nicht verfügbar")
                continue
            try:
                max_power = self._get_max_charge_power(entity_id)
                await self._hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": entity_id, "value": max_power},
                    blocking=True,
                )
            except Exception as exc:
                _LOGGER.exception("Huawei: Failed to restore charge limit on %s", did)
                all_ok = False
                self._fehler(f"number.set_value: {type(exc).__name__}")
        if stopp_fehler is not None:
            # Der gescheiterte Stopp ist der schwerere Grund — er soll in der
            # Telemetrie stehen, nicht ein späterer Ladelimit-Fehler.
            self._fehler(stopp_fehler)
        return self._erfolg() if all_ok else False

    # ------------------------------------------------------------------
    # Entladedeckel (Spitzenkappung)
    # ------------------------------------------------------------------
    @property
    def supports_discharge_limit(self) -> bool:
        """Über die Number-Entität „Maximale Entladeleistung" je Gerät."""
        return True

    def _discharge_entity(self, device_id: str) -> str | None:
        """Entladeleistungs-Number dieses Geräts (oder seines Wechselrichters)."""
        eid = self._device_or_parent_entity_by_suffix(
            device_id, "number", MAX_DISCHARGE_POWER_SUFFIXES
        )
        if eid is None and len(self._device_ids) <= 1:
            # Legacy-Einzelgerät ohne Registry-Zuordnung, wie beim Ladelimit.
            for state in self._hass.states.async_all("number"):
                if any(
                    state.entity_id.endswith(f"_{suffix}")
                    for suffix in MAX_DISCHARGE_POWER_SUFFIXES
                ):
                    return state.entity_id
        return eid

    async def async_set_discharge_limit(self, power_kw: float | None) -> bool:
        """Maximale Entladeleistung je Gerät setzen; ``None`` = Hardware-Maximum.

        Bei mehreren Batterien wird der Systemwert wie die Entladung nach
        nutzbarer Energie verteilt. Hängen zwei Batterien an DERSELBEN
        Entität (ein Wechselrichter, zwei Pakete), bekommt sie die Summe ihrer
        Anteile einmal — zweimal geschrieben gälte nur der letzte Anteil.
        """
        if power_kw is not None and self._nicht_endlich(power_kw):
            return False
        ziele: dict[str, float] = {}
        if power_kw is not None:
            total = max(0.0, float(power_kw))
            verteilung = (
                self._compute_discharge_distribution(total)
                if len(self._device_ids) > 1 and total > 0
                else None
            )
            if verteilung is None:
                per = total / len(self._device_ids)
                verteilung = {did: per for did in self._device_ids}
        alle_ok = True
        geschrieben: dict[str, float] = {}
        maxima: dict[str, float | None] = {}
        for did in self._device_ids:
            eid = self._discharge_entity(did)
            if eid is None:
                alle_ok = False
                self._fehler("Entladeleistungs-Entität nicht auflösbar")
                continue
            state = self._hass.states.get(eid)
            if state is None or state.state in ("unavailable", "unknown"):
                # Gerät gerade nicht erreichbar: nicht schreiben (es scheiterte
                # ohnehin), die anderen schon — aber als Fehlschlag melden.
                # Huawei behält den Wert: Ein Gerät, das gerade weg ist,
                # stünde sonst nach seiner Rückkehr still mit dem alten
                # Deckel da, während der Executor „aufgehoben" glaubt. Der
                # Executor merkt sich den Stand als unbekannt und versucht es
                # gebremst erneut.
                alle_ok = False
                self._fehler("Entladeleistungs-Entität nicht verfügbar")
                continue
            try:
                maxima[eid] = float(state.attributes.get("max"))
            except (TypeError, ValueError):
                maxima[eid] = None
            if power_kw is None:
                if maxima[eid] is None:
                    alle_ok = False
                    self._fehler("Entladeleistung: Maximum unbekannt")
                    continue
                ziele[eid] = maxima[eid]
                continue
            geschrieben[eid] = geschrieben.get(eid, 0.0) + verteilung.get(did, 0.0) * 1000.0
        if power_kw is not None:
            # Zwei Batterien an einer Entität: die Summe, aber nie über deren
            # Maximum — get_max_discharge_power_kw zählt sie doppelt.
            ziele = {
                eid: min(watt, maxima[eid]) if maxima.get(eid) is not None else watt
                for eid, watt in geschrieben.items()
            }
        for eid, watt in ziele.items():
            try:
                await self._hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": eid, "value": int(round(watt))},
                    blocking=True,
                )
            except Exception as exc:
                _LOGGER.exception("Huawei: Entladedeckel auf %s fehlgeschlagen", eid)
                alle_ok = False
                self._fehler(f"number.set_value: {type(exc).__name__}")
        if not ziele:
            return False
        return self._erfolg() if alle_ok else False

    @property
    def is_available(self) -> bool:
        """Whether the Huawei Solar integration is loaded and available."""
        entries = self._hass.config_entries.async_entries(HUAWEI_DOMAIN)
        return any(entry.state.value == "loaded" for entry in entries)
