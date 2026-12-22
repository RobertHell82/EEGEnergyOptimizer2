# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**EEG Energy Optimizer** — a Home Assistant custom integration for grid-friendly battery management, optimized for energy communities (Energiegemeinschaften / EEG) in the DACH region. It computes a 48-hour charge/discharge schedule with a linear program (Harald Geyer's `opt()`, vendored under `chamo/`) and steers the battery so that feed-in lands in the hours the community actually needs it.

This repository is the **chamo prototype** — a clone of the main integration with the same domain, so only one of the two can be installed per HA instance. Adjustments go through the parameters `schedule.py` hands to `opt()`; the exceptions that touch Harald's code are marked `LOCAL CHANGE` and listed in `chamo/README.md`.

**Language**: Python (async, Home Assistant framework) + plain JS (panel)
**Distribution**: HACS-compatible repository structure

## Architecture

All code lives in `custom_components/eeg_energy_optimizer/`. The integration runs as a Home Assistant config-flow hub with a sidebar onboarding panel.

### Two Loops: Planning (1 min) and Execution (30 s)

There is no state heuristic any more. The LP schedule is the **only** actor.
Computing and enforcing run on separate clocks because they have different
costs: solving needs a worker thread, enforcing needs live measurements.

```
__init__.py: async_setup_entry()
  → Inverter created via factory (inverter/__init__.py)
  → Platforms forwarded: sensor, select
  → WebSocket API registered for panel
  → Frontend panel registered
  → Activity log: persistent ring buffer (5000 entries, paginated API)
  → 30s timer: _guard_cycle()          — ScheduleExecutor
  → 1min timer: ScheduleRunner.async_step()
  → 30min timer: PeakShare + OeMAG + grid-tariff refresh (+ spot / OeMAG estimate / aWATTar SUNNY, when chosen as base tariff; + own PV forecast from Open-Meteo when `forecast_source = "eigen"`)

schedule.py: ScheduleRunner (planning, 1 min)
  → async_collect_inputs()  [event loop] — profile, battery, PV forecast,
       PeakShare demand, prices → ScheduleInputs (pandas-free dataclass)
  → HAConfig — the bridge to Harald's opt(); every intervention of ours
       lives in these parameters, never in the model:
        - min-SOC as *missing capacity* (opt() counts free room to full,
          a smaller capacity cuts the bottom off) → hard floor; with the
          Spitzenkappung raised by the peak reserve (`_spitzenreserve_fuer_plan`,
          capped at `max_min_soc_pct`), the plain value stays in
          `min_soc_basis_pct`
        - export limit only when enabled, else ac_limit − 0.5
        - feedin_price from eeg_price.py, capped below the purchase price
  → _solve()  [worker thread] — imports pandas, calls opt(), 15-min slots
       over 48 h; result = slots with pv / cons / battery / grid / prices
  → push() is deliberately empty — the runner never writes to the inverter

schedule_executor.py: ScheduleExecutor (execution, 30 s)
  → plan_action(result, now) — pure function: current slot → intent
       (charge limit / discharge / release), driver-neutral
  → async_guard_cycle(schedule_state, mode)
        Guard 1 — raise the charge limit when measured export sticks to the
                  limit (silent curtailment), step GUARD_CHARGE_STEP_KW
        Guard 2 — track discharge: planned export + measured house load,
                  divided by GUARD_DISCHARGE_EFFICIENCY
        Not-Aus  — grid import > 1 kW in 3 consecutive runs blocks discharge
                  until the slot changes (buying power to sell it cheaper)
        Guard 3 — does the commanded discharge actually happen? Measured
                  battery output (grid meter for `discharge_is_grid_setpoint`
                  drivers) below half the setpoint AND more than 0.3 kW short,
                  over 6 runs → stop the forced mode and set it up again;
                  at most twice per slot, never at the target SOC
        Failsafe — no fresh plan for 15 min → release the inverter
        Deadbands — 0.2 kW / 1 % SOC, so we don't write on LP noise
        Spitzenkappung — in the peak reserve (SOC ≤ min SOC + reserve curve
                  from the plan) a discharge cap: 0 = hold, else only what
                  exceeds the quarter-hour import budget (spitzenreserve.py);
                  lifted before every forced discharge / grid charge and by
                  every release; only for supports_discharge_limit drivers
        Halten — a slot with `halten_pct` (Forderungen.halten: the SOC that
                  Mindestladung / Spitzenreserve aus dem Netz demand at its
                  end) gets discharge cap 0 once the measured SOC is on it
                  (+0.5 in, +1.5 out), instead of a bare release: automatic
                  mode covered every house load from the battery and gave
                  back the grid charge (PRI_RENE_DELLER 30.11.–06.12.2026,
                  80 % missed almost daily); wins over the Spitzenkappung
                  cap, cap drivers only, not for the Ladeziel (never buys)
        Write brake — a failed write is not retried every run; the gap
                  doubles (1, 2, 4 … 10 runs) for the intent that failed
  → Netzladung (beta, every driver with `supports_grid_charge` — all seven, SolaX
    Gen4/Gen5 only): a slot whose `netzladung` column (charge
    beyond the PV **surplus** — PV ÷ η plus the house load the PV no longer
    covers because it charges, `schedule.netzladung_kw`; until 2.1.104 only
    charge beyond PV, so „PV into the battery, house from the grid“ got no
    command and automatic mode charged nothing) is ≥ 0.1 kW becomes intent
    `grid_charge` → `async_set_grid_charge(planned battery charge, slot-end
    SOC)`; any other intent stops it first (`_netzladung_beenden`), the
    heater is 0 meanwhile
  → writes only via InverterBase, only in mode "Ein", only for drivers with
    supports_schedule_control=True (Fronius, Huawei, Kostal, Sigenergy, SMA, SolaX,
    Victron).
    Guard 2 asks `discharge_is_grid_setpoint`: SMA and Victron take a GRID setpoint
    (inverter adds house load itself) → executor hands over the planned
    export; all others take battery power → plan export + house load − PV
  → _heizstab_schritt() after every run — the heater (heizstab/) is a second
    sink with two modes: (1) the running slot plans heat → regulate on
    "export ≈ 0", capped at the planned kW (the forecast says how much is
    allowed, the measurement how much is there; up only by the MEASURED
    surplus, ≤ 0.5 kW/run, settles at 0.3 kW export); (2) no planned heat → the
    surplus rule at the export limit: export sticks to the limit → +0.5 kW
    per run, below the limit → down by half the measured gap per run (one run of settling after a raise; the full gap at once on grid import). Discharge / mode
    Aus / startup → 0. Unplanned surplus is shared with the battery by SOC
    (`_heizstab_deckel_kw`: battery gets all below 20 % SOC, half from 50 %)
```

### Key Files

| File | Role |
|------|------|
| `__init__.py` | Entry setup, 30s guard timer + 1min schedule timer, activity log, panel registration, telemetry watchdogs, config migration. **Setup abort recovery** (2.1.88): HA cancels setups that run past the bootstrap deadline („Bootstrap stage 2 timeout“) and never retries them — the entry ends in SETUP_ERROR while the forwarded platforms finish behind `asyncio.shield`, so the sensors live on and nothing else does (Anderlik 23.11.2026: 2.5 days without plan or control, a Huawei discharge cap 0 stuck, full battery, house on the grid). `async_setup_entry` wraps `_async_setup_entry`; on `CancelledError` (not while stopping) it waits for `EVENT_HOMEASSISTANT_STARTED` + `NEUSTART_NACH_ABBRUCH_S`, then `_aufraeumen_nach_abbruch` (stilllegen, the sensor timers from `data["sensor_takte"]`, each platform unloaded through its component — `async_forward_entry_unload` needs the setup lock) and `async_schedule_reload`; the next setup reports telemetry `setup_abgebrochen`. To keep setup short, the first profile load (`sensor.ERSTLADEN_WARTEN_S`) and the first demand fetch (`ERSTABRUF_WARTEN_S`) are awaited only briefly and finish in the background |
| `schedule.py` | Planning — `ScheduleInputs`, `HAConfig` (the bridge to `opt()`), `ScheduleRunner` (collect in loop, solve in worker thread); battery SOC + capacity are buffered for `BATTERIE_PUFFER_MAX_S` (5 min) so a dropped Modbus connection costs no run — only a complete pair is stored, after the deadline the run aborts again as before; profit comparison (`simuliere_standardbetrieb` greedy self-consumption reference with the same physics as the LP: AC efficiency, Harald's two-step internal-resistance losses above 0.1 C / 0.2 C, the configured max-SOC cap, and the heater's buffer budget per calendar day like the LP — without it the reference heated 18.5 kWh into a buffer with room for 8.3 (Grünbach 28.09.2026); the daily balance caps it at the day's measured heat + remaining room; evaluated over at least `GEWINN_HORIZONT_H` = 24 h and then up to the next local midnight, so each day's heat budget lies wholly inside the window on both sides; `bewerte_geldfluesse` with real tariffs — community rates only for energy the community's quarter-hour saldo actually absorbs, rest at base tariff/spot series; end-of-horizon battery credit at `endbestand_satz` = base tariff × efficiency − aging) |
| `forderungen.py` | Lower bounds on the state of charge per slot — **one** computation for Ladeziel (backward on the cautious path), Mindestladung am Abend and Spitzenreserve aus dem Netz, plus the grid-charge bounds (economic and mandatory). Pure (no pandas, no hass): `HAConfig._forderungen()` fills `Lage`/`Akku`/`Vorgaben` from `opt()`'s rastered parameters once per run (cached by object identity), the hooks `HAConfig.ladeziel`/`netzladen` and the plan output (`_lp_rechnung` → `ladeziel`, `netzladen_abend`) read the same `Forderungen` object. Also the battery physics (`ladeleistung_aus_dc`, `entladeleistung_fuer_dc`, `BATTERIE_WIDERSTAND`) and the termin helpers (`pv_enden`, `pv_erzeugung_enden`, `abend_kandidaten`), re-exported by `schedule.py`. Until 2.1.64 this was eleven `HAConfig` methods calling each other with three reachability computations — the replay corpus found its bugs in those seams. The old method names (`_netz_untergrenze`, `_erreichbar`, …) remain as thin wrappers |
| `schedule_executor.py` | Execution — `plan_action()` + `ScheduleExecutor.async_guard_cycle()`; the **only** place that writes inverter commands |
| `diagnose.py` | **Diagnose der Ansteuerung** (2.1.70, Einstellungen → System → *Ansteuerung prüfen*): writes every write path of `InverterBase` once — charge limit 0 and 1 kW, forced discharge, release (`async_stop_forcible`), discharge cap 0 / 0.5 kW / lift, grid charge — and checks each on three levels: **accepted** (return value, `last_write_error`), **read back** (`async_get_charge_limit_kw`; the other control values go raw into the log via `async_get_control_values`/`get_control_entities`), **effective** (measured battery/grid power, 5-s samples, ≥ 20 s and 3 fulfilled in a row or 120 s, `urteil()`). Every effect check is built so the state BEFORE the command fails it (a stale Huawei value must not pass): discharge is judged by the *rise of export* against the pre-step baseline with setpoint = house deficit + 1 kW (battery drivers) or baseline export + 1 kW (`discharge_is_grid_setpoint`) — „battery discharges ≥ x" passed in the evening with a dead command, because automatic mode already feeds the house; the release after the limit needs charging above the 1-kW limit; at midday the discharge must also show measured battery discharge (every forced mode stops charging, so the export rises even for a command that only blocks charging), and the grid-setpoint setpoint includes what the battery was charging; non-zero limit/cap steps need the value NEAR the target (1 kW after limit 0 passed `≤ 1.25` while the battery still stood), and the cap lift is judged only when the baseline discharge clearly exceeds the 0.5-kW cap; a release is judged only when the command before it was `erfuellt`. Kostal: before each area it waits up to `RUECKFALL_WARTEN_MAX_S` while `batterie_gesperrt` (1034 hold until the watchdog fallback), else the area is skipped with that reason. Read-back waits up to `RUECKLESEN_WARTEN_S` (Victron echoes over MQTT late); a driver with `ladelimit_vom_geraet_gelesen = False` (SMA returns its own block) counts as `nicht_lesbar`. A driver's reason on a `True` (Victron `_erfolg_ausser`, Sigenergy `_teilerfolg`) goes into `hinweis`. Neutral steps (baseline release, final release, Kostal wait) never turn an area `ok`. HA cancelling the task at shutdown: the final release runs as its own shielded task, `async_stilllegen` uses `asyncio.wait` (never raises), a hang marks the executor (`nach_fremdeingriff`, `guard_lauf_offen`); a restart mid-test also calls `nach_fremdeingriff` and forces Aus (the select's restore state may predate the test). A missing precondition (no PV surplus charging, no discharge to cap, SOC near min/max, no room below the Spitzenkappung/Netzladen limit) still writes and reads back but marks the effect `nicht_pruefbar` → result `teilweise`, never `ok`. Within an area `teilweise` beside an `ok` counts as ok (`bereich_ergebnis`), for the whole run not (`gesamt_ergebnis`). Start switches the select to Aus, runs one guard cycle (executor releases, heater 0), then sets `data["diagnose_laeuft"]`, which makes `_guard_cycle_lauf` skip the executor (in Aus it would lift caps and limits the test is checking); the end calls `ScheduleExecutor.nach_fremdeingriff()` + `async_release()` (also lifts a cap it never wrote) and restores Ein only if it set Aus, the select still says Aus and the release worked. Aborts: user (`diagnose_stop`), select set to Ein, unload (`_stilllegen` awaits `async_stilllegen`), 30-min cap, internal error — each still releases. Persisted per area (`Store` `…_diagnose`): last result/time/text — `uebersprungen`/`abgebrochen` never overwrite an earlier result, `teilweise` keeps an `ok` (`zuletzt_teilweise`); plus the last full log and `laeuft_seit` (a restart mid-test leaves Aus and records „abgebrochen"). `nie_vollstaendig` drives the panel hint on switching to Ein. Telemetry: `/v1/diagnose` (`fuer_telemetrie`: no entity ids, no settings; backend table `diagnose_runs`) and failure category `diagnose` per failed step (`befunde`: `art` = `abgelehnt (<driver reason>)` / `ruecklesen` / `wirkungslos` / `intern`). Tests: `tests/test_diagnose.py` (simulated plant), `tests/js/diagnose_karte.test.mjs` |
| `eeg_price.py` | Synthetic feed-in tariff from community demand — turns PeakShare demand into a price surcharge. Quote mode (`eeg_demand_source = "quote"`, for communities without PeakShare): fixed day/night acceptance quota per community (`peakshare_quote_pct[_2]`, `peakshare_quote_night_pct[_2]`) → blended price `Anteil · Quote · (Wert − Basistarif)` instead of the demand-normalised signal; the same quota replaces the saldo in `bewerte_geldfluesse` (declared assumption, the one exception to "no invented revenue" — besides the OpenADR OLS, which is the same quota per quarter-hour (`openadr.py`)); PeakShare is not fetched in quote mode |
| `gemeinschaftstarif.py` | Community tariffs from the telemetry server (`GET {TELEMETRY_BACKEND_URL}/v1/tarife`, public, edge-cached 1 h; backend tables `community_tariffs` + `community_tariff_names`, maintained by hand via `scripts/tarife_ewa.sql` in the backend repo). Fetches the **whole** list, no id, no community name; independent of telemetry consent; only with an active community and `gemeinschaftstarif_auto` (default on), every 6 h (`CACHE_FRESH_SECONDS`), stored in a `Store`, a failure keeps the old list. Each tariff has `gueltig_ab` → the next quarter can be entered ahead and switches by itself. `ueberlagern()` is the only effect: at the top of `async_collect_inputs` it replaces `peakshare_price[_2]`, `peakshare_price_night[_2]` (None when the tariff has no night rate), `peakshare_bezug_price[_2]` and, with a night rate, `peakshare_night_start/end` (`nacht = "sonne"`: from `sun.sun` next_setting/next_rising, rounded inwards — sunset up, sunrise down; `"HH-HH"`: fixed). Share, weight, Ebene, quota stay the member's. Names match case-insensitively (PeakShare name or quote-mode free text). Panel: `_gemTarifInfo` box in the community block, fields disabled with the server values, switch via `toggle(-settings)-feature` on `gemeinschaftstarif_auto`; WS `get_gemeinschaftstarif` (takes the unsaved names) |
| `netzentgelt.py` | Grid usage tariff (Netzebene 7) per grid area, read from the regulation instead of typed in: RIS OGD API (`data.bka.gv.at`) → paragraph HTML → table `LP \| AP \| SNAP \| WiNAP`. The user picks one of the 14 grid areas (ElWG Anlage I); the provider returns AP plus the time-variable rates, net cents → gross €/kWh. Two regulations, one parser: SNE-V 2018 § 5 until 31.12.2026, SNE-T-V (to the SNE-G-V) from 2027 — columns found by name, one row per area or the 2018 sub-rows (`nicht gemessene Leistung` = household). Built-in `SNAPSHOT` (SNE-V 2018 idF BGBl. II 305/2025) covers first start and every fetch failure; `schedule_netzbereich = "manual"` keeps a hand-typed fee. Windows are fixed in `schedule.py` from the SNE-G-V (BGBl. II Nr. 299/2026, § 7 Abs. 3–4): SNAP 1.4.–30.9. 10–16 h, WiNAP 1.10.–31.3. **23–5 h, first from 1.10.2027** (§ 32 Abs. 4, `WINAP_AB`) — the consultation draft had 22–4 h from 1.1.2027. The rates come from the SN-T-V (consultation 29.10.–20.11.2026, decision expected mid-December); it publishes two tariff systems (old and new, the latter once a grid area switches to the capacity charge, 1.1.2027–1.7.2028). **TODO December 2026: check the published SN-T-V's column names (does it say "WiNAP"?) and which of the two tables the reader takes; put its `Gesetzesnummer`/paragraph into `QUELLEN` and refresh `SNAPSHOT`.** |
| `energy_agent.py` | Third demand source (`eeg_demand_source = "energy_agent"`, besides PeakShare and quote mode): energy agent API v0 (`app.energy-agent.at/api`, unstable by the vendor's own word), personal key per member (`energy_agent_api_key`, header `X-API-Key`; blocked from the plan archive by `EINSTELLUNGEN_SPERRE` „api_key“, never in telemetry). `/v0/communities` lists every community the key's owner is a member of; per community `forecast?target=generation|consumption` (15-min kWh, UTC, P10/P50/P90, 48 h) → `saldoKwh = consumption_p50 − generation_p50`, only for quarter-hours present in both series. `EnergyAgentProvider` has the `PeakShareProvider` interface and sits on the same `data["peakshare"]` slot (chosen in `async_setup_entry`), so schedule, bilanz, Netzladen and the panel chart are unchanged; cache in `Store` `…_energy_agent`, bound to the key prefix. A failed fetch or a community without saldo sets `letzter_fehler` → telemetry `eeg_bedarf` (6-h dedup, backend threshold 2). Panel: key field (`_energyAgentFeld`), `probe_energy_agent` (admin) checks it and fills the community select (`_probeEnergyAgent`: takes the communities over, wizard and settings). The API carries no tariffs and no community type — tariffs as for PeakShare (manual or `gemeinschaftstarif.py` by name), BEG detected by name (`istBeg`) |
| `openadr.py` | Fourth demand source (`eeg_demand_source = "openadr"`, beta, phase 1 = read only): OpenADR 3.1 after Harald Geyer's EEG profile („OpenADR 3.1 und EEGs“). One VTN per community (`openadr_url` / `openadr_url_2` beside the two community names, `quellen_aus_config`; `basis_url` cuts a pasted `…/events?programID=…` back to the base), programs `ec_feedin` / `ec_demand` (id from `/programs`, else id = name), per program an **OLS** event (0..1 per quarter-hour: share of my export the community takes / of my import it supplies) plus `EXPORT_PRICE` / `PRICE`. Public events only, no auth, nothing sent back. `reihe_aus_events`: own or inherited `intervalPeriod`, sequential intervals, time-weighted onto 15-min slots, lowest `priority` wins (ties → newest); a permanent value (`P9999Y` or no duration — the profile allows a single „Dauerwert“) runs from max(start, now − 1 d) to now + 7 d. **Multi-value** (`values: [v0 … vn]`): the interval's duration is split evenly over the values (`P1D` with 96 values = 96 quarter-hours). **Loops**: a `duration` on the event (calendar arithmetic for Y/M, `plus_dauer`) longer than its interval sequence repeats the sequence back to back with a fixed period (P1D = 24 h from the start in its own offset) until the event ends, rolled out only over the window now − 1 d … now + 7 d; a shorter one clips. Both from Harald's test VTN (`https://friends.ccbib.org/ec_test/OpenADR/3.1/`, fixture `tests/fixtures/openadr/ccbib_ec_test_*.json`). OLS stays a 0..1 share even under `units: PERCENT` — that is how OpenADR 3 defines it (Harald, 30.11.2026), no conversion. Robust against Harald's static VTN (github.com/haraldg/openADR-static-vtn): it ignores `programID`/`skip` → events are filtered by `programID` here and paging stops on a page without new objects (compared by content, not by `id` — the test VTN gives two different events the same id); its prices are ct/kWh under `units: KWH, currency: EUR` → `units: MWH` from the event's or program's `payloadDescriptors` divides by 1000, otherwise values > 2 count as ct (`preise_in_euro`, warning). Fetch per community (`_faellig`): hourly after a success (profile: never the same information more often; an OLS reaching < 10 h ahead only warns), 15 min after a failure, so a dead VTN does not drag the healthy one along; no feed-in OLS from now on counts as a failure (`letzter_fehler` → telemetry), even when `ec_demand` delivers; a failed fetch keeps the old series (`Store` `…_openadr`, bound to the URL). **The OLS is a per-slot acceptance quota, not a saldo**: `eeg_bedarf` carries the feed-in OLS and the tariffs `"ols": True` → `eeg_price.ols_aufschlag_reihe` (quote-mode formula per slot), `_eeg_zuteilung` (taken = offered × OLS, none without OLS), bilanz freezes it per quarter-hour with `slot["eeg_art"] = "ols"` (`_inputs_fuer` takes only values of the current kind, so a source switch mid-day never reads a kWh saldo as a quota or vice versa) and counts it as `quotenmodus` (the day flag „share from a quota“, also in telemetry), `einspeisung()` adds `ols` for the card label „an die Gemeinschaft (OpenADR)“; replay corpus restores/anonymises `eeg_ols_bezug` like `eeg_bedarf`; `ScheduleInputs.eeg_ols_bezug` carries the import OLS for `bezugsreihe_netzladen` (EEG share = Anteil × OLS) and `eeg_bezug_vorzug`. Prices: `tarife_ueberlagern` (after `gemeinschaftstarif`) takes a price that is constant over the horizon as day rate (night cleared) / `peakshare_bezug_price`; a time-varying one stays out (the plan only knows day/night per community) — logged throttled (`_preishinweis_faellig("openadr_preis")`) and shown by the probe. Telemetry `eeg_bedarf` with `quelle: openadr`. Panel: free-text name, `_openadrFeld` + `probe_openadr` (admin), required field (`openadrLuecken`). Demand chart: `get_intervals` carries `olsEinspeisung`/`olsBezug` instead of `saldoKwh`; the schedule card draws (feed-in OLS − import OLS) × 100 % on the same signed axis (by the profile one of both is 1 per slot: positive = need, negative = surplus, axis unit „%“), the tooltip shows both quotas; the job line says „OpenADR“. Colibri builds its VTN for a Vienna EEG until 20.01.2027 |
| `spot.py` | Optional base tariff: EPEX day-ahead spot price via the aWATTar API (free, no key, €/MWh); negative prices stay negative, a cent and/or percent fee on top (`spot_feedin_fee`, `spot_feedin_fee_pct`) |
| `oemag.py` | Optional base tariff: OeMAG monthly market price, scraped from the HTML table (no API), cached across restarts; also reads the per-month calculation basis + balancing-energy cost for the estimator |
| `oemag_schaetzung.py` | Estimate of the OeMAG tariff for the *current* month (source `oemag_estimate`): aWATTar day-ahead prices weighted by Austrian solar generation (Energy-Charts), clamped to 60–100 % of the E-Control quarterly price (scraped; fallback derived from clamped months of the OeMAG table), minus balancing cost. Validated 2025-01…2026-08: MAE 0.21 ct |
| `awattar_sunny.py` | Optional base tariff: aWATTar SUNNY fixed monthly feed-in price (source `awattar_sunny`). No API — reads the yearly tab of aWATTar's published price sheet (Google Sheet, gviz CSV) and falls back to the tariff page; two contract variants (`awattar_sunny_vertrag` = `neu`/`alt`, contracts after/until 25.02.2026) because the sheet carries two SUNNY columns; cached across restarts, hourly retry while the current month is missing |
| `energie_ag.py` | Optional base tariff: Energie AG „Team Sonne Float“ (sources `energie_ag` / `energie_ag_estimate`). Price = **reference market value PV § 13 EAG − 1.5 ct discount** (`energie_ag_abschlag`, VPI-indexed so it is configurable). Two price variants (`energie_ag_variante` = `float`/`loyal_float`); Loyal Float guarantees a minimum of 2 ct but requires an electricity contract with Energie AG Vertrieb. The reference market value is scraped from e-control.at/referenzmarktwert (the very page the price sheet cites), cached across restarts, hourly retry while the due month is missing. Verified against all 12 months of the price sheet's chart (0.00 ct deviation). `energie_ag_estimate` reuses `oemag_schaetzung`'s **raw** value — that raw monthly mean IS this reference market value, before corridor and balancing cost — so there is no second fetch |
| `prognosevergleich.py` | **Prognosevergleich** (`pv_prognose_vergleich`): the non-steering source runs alongside — Solcast/Forecast.Solar next to the own forecast or vice versa. Once per day after 05:00 local (first 30-min tick) it freezes both 30-min series for the local calendar day (foreign: Solcast `detailedForecast`, else Forecast.Solar wh_hours; own: `PvPrognoseProvider.halbstunden()`), then keeps pulling the measured PV as 30-min means from the recorder 5-min statistics (`schedule_archive.async_ist_verlauf`) for today and yesterday until the day is complete, plus grid export (`netz`) and SOC (`soc`) for the calibration's curtailment filter. Kept for `TAGE_AUFBEWAHRUNG` = 400 days (the calibration learns from them and should see every sun position once) in **two** `Store`s: finished days in `…_prognosevergleich_archiv`, written only when a day moves in (once a day — a year is megabytes, the tick runs every 30 min), the rest in `…_prognosevergleich`. Every statistic (overview, summary, empirical p10) uses only the last `TAGE_AUSWERTUNG` = 30 days — a year would mix summer and winter. Also records `eigen_roh` (own forecast *without* calibration) + `eigen_kennung`; recording runs with the switch on **or** while the own forecast steers (`aufzeichnung_noetig`), since otherwise it would never learn. Slot keys are UTC ISO strings (local midnight → midnight, 46/50 slots on DST days). Per day and source: forecast kWh, deviation, MAE over daylight slots; over the complete days: bias, MAE, "who was closer" count, and the **empirical p10** = 10 % quantile of measured/forecast daily ratios, only from `P10_MIN_TAGE` = 14 days on, clamped to [0.2, 1]. `schedule._eigene_prognose` uses, in this order and only with the switch on: the p10/p50 ratio borrowed from Solcast, the empirical factor, else none (60 % worst-case factor). A day whose first capture happens after `FESTHALTEN_SPAET_STUNDE` (08:00, HA was down in the morning) is flagged `spaet`: shown with † in the table, excluded from the summary and the empirical p10, since a forecast made at noon has seen half the day. Capture times are kept per source (`festgehalten_fremd` / `_eigen`). Reads and shows, never steers — but feeds the calibration after every tick with new data (`provider.kalibrieren(lerntage())`) |
| `messkorrektur.py` | **Messkorrektur** of the PV forecast („Smart Persistence“, 2.1.69), pure. Every plan run stores a probe (measured PV mean of `_messmittel` against the forecast for now, before the safety margin) in `hass.data["messkorrektur"]`; over the last `FENSTER_S` = 1 h (≥ 20 min, ≥ 10 probes, forecast mean ≥ 0.3 kW) measured ÷ forecast, clamped 0.2–2, scales the series from the second support point on, linearly fading to the plain forecast after `ABKLINGEN_H` = 3 h (capped at the AC limit; p10 path likewise, kept ≤ expectation). Probes the calibration's `_abgeregelt` flags count only when measured ≥ forecast. All sources; `schedule._messkorrektur_anwenden` runs right after the feed-in limit is known, before the Spitzenreserve and everything else reads `production`, and appends „Messkorrektur ×0,37“ to the source text (panel, archive). Why: November high fog — all three models saw 100 % low cloud and still computed 100–180 W/m² (Traun 03.11.2026: own forecast 13.0 kWh, measured 1.8; the plan relied on that sun for the Mindestladung) |
| `power_readings.py` | Shared sensor reads — house load (minus heater), PV now, grid export, heater power, battery capacity resolution |
| `heizstab/controller.py` | Heater control — `HeizstabController` (`regeln()`: comfort → discharge → max temperature → plan (`plan_kw`) → surplus rule `naechster_sollwert`; temperature hysteresis, saturation, `puffer_budget_kwh` for the LP, 20-s watchdog write (plus an immediate rewrite when the device reads 0 W under a standing setpoint), 10-s read, 6-h time sync, detection of both foreign control and a device that does not follow), `create_heizstab()` factory |
| `heizstab/ohmpilot_modbus.py` | Fronius Ohmpilot driver via direct Modbus TCP (setpoint 40599 int32 W big-endian, actual power 40800, temperature 40808 in 0.1 °C, unix time 40400; 50-s device watchdog). Taken over from HA_Optimierung_Gruenbach, registers verified on the device there |
| `leistungsspitze.py` | Measures the basis of the 2027 capacity charge (SNE-G-V § 6): grid **import** energy per fixed quarter-hour (UTC-floored, :00/:15/:30/:45) ÷ 0.25 h, commercially rounded, and the month's maximum (local calendar month, 24 months of history, `Store`). Integrates `max(0, −grid)` — export never offsets import. Sample points = every state change of the grid sensor plus a 10-s sampling; a value counts only while the source's `last_reported` is younger than `HALTEN_MAX_S` (a hung Modbus link keeps its last state without going `unavailable`). A quarter with gaps is a lower bound, still counted, flagged `vollstaendig=False`. Measures only, steers nothing. `netzkosten_monat(kw)` turns a peak into € per month incl. 20 % VAT from E-Control's **guide values** (14.07.2026, not tariffs): final stage 33.82 €/kW·a up to 10 kW, 67.64 above (the highest known rates), start 2027 ≈ 19 €/kW·a (15–26 by grid area), billed at least 2 kW; exposed as attribute `netzkosten_monat` of *Bezugsspitze Monat* and shown in the status card's ⓘ. **TODO 2027: replace with the SNE-T-V rates per grid area.** Created in `async_setup_entry` **before** the platforms so the sensors can subscribe |
| `spitzenkappung.py` | Second stage of the **Spitzenkappung** (settings tab *Spitzenkappung* for everyone, the tab badged Beta since 30.10.2026, guide `docs/guides/spitzenkappung.md`). Switches configured consumers off (`spitzenkappung_verbraucher`: name + power sensor + `switch.`/`input_boolean.` + optional `nennleistung_kw`, in switch-off order, max 10) when the running quarter-hour's **projection** (`Leistungsspitze.laufend` → `hochrechnung_kw`, measured at the grid, i.e. after the battery) **minus what the battery could still add** (`batterie_luft_kw`, from `ScheduleExecutor.batterie_luft_kw()`: max discharge + measured battery power, capped at `inverter_ac_limit_kw − (PV − battery)`, only above the min SOC and **only for cap drivers in a run that left the battery in automatic mode** — 0 for a driver without the cap (Victron without a writable −1), during grid charge or forced discharge: without the cap nobody knows why the battery is not giving more; also 0 while the driver reports `batterie_gesperrt` (Kostal: battery stands after a 1034 setpoint until the watchdog fallback — read with `getattr(…) is True`, shown briefly in the Spitzenkappung status line and the panel) exceeds `max(spitzenkappung_grenze_kw` (2–20 kW)`, month peak)` — the battery goes first, its cap follows within 30 s. Pure `entscheide()` + `Spitzenkappung` (10-s timer). Rules: only active consumers (≥ 0.2 kW), 60 s settling after each switch-off (car sensors report late), back on only after the consumer's own minimum off time **and** if it fits a full quarter-hour beside the current import (0.3 kW hysteresis, battery NOT counted — it would empty the reserve), reverse order, one per tick; only what it switched off itself is switched back on, a manual switch-on releases it; mode Aus / pause / feature off / removed from the list → everything back on; a failed service call waits 60 s. **Anti-oscillation:** the remembered power is the max of the last `SPITZE_FENSTER_S` (5 min) or the `nennleistung_kw`, whichever is larger; switched off again within `PENDEL_FENSTER_S` (15 min) after a switch-on doubles the minimum off time (5 → 10 → 20 → 40 → 60 min, `min_aus_s` per consumer), `PENDEL_RUHE_S` (1 h) calm resets it; the level is capped at `PENDEL_STUFE_MAX` and persisted with the rest. State persisted (`…_spitzenkappung`), so a restart keeps it; unload (not HA stop) switches everything back on. Status as attribute `kappung` of *Bezugsspitze Monat* (unrecorded, incl. `batterie` from `sensor._kappung_batterie`), shown in the status card's peak row; switching lands in the activity log (`data["activity_eintrag"]`) |
| `spitzenreserve.py` | First stage of the **Spitzenkappung**: the battery's peak reserve. Pure `reservekurve()`: for every 15-min slot of the horizon the energy above the limit from that slot until the next forecast PV surplus (`ueberschuss_je_slot`: PV > consumption), per quarter `min(max(0, Haus − PV − Grenze), Entladeleistung) · 0.25 h`, looked up at the same **wall-clock** time on each of the last `TAGE` = 28 days (backward sums, a surplus slot resets), `QUANTIL` = 0.9 (nearest rank — the night with the car, not the average night), ÷ 0.95 discharge efficiency. A day counts for a slot only if it covers **that slot's window** (until the next surplus) to ≥ 80 % — not the whole horizon: for yesterday the second half of a 48-h horizon is still future, and a gap exactly in tonight's window must not pass as "no peak"; slots with fewer than `MIN_TAGE` = 7 valid days are `None` (then the minimum reserve). Lookups go through `verlauf_nach_zeit` (naive datetimes, cached per fetch) — string keys cost ~10 ms a minute in the event loop. Known limit: with the `wh_hours` fallback the horizon can end before sunrise, the backward sum then starts at 0 there and the reserve is too small. `kurve_in_pct` clamps to `[spitzenkappung_reserve_min_pct` (default 0)`, spitzenkappung_reserve_max_pct` (default 30, max 80)`]`. `plan_reserve_pct`: the reserve the plan should hold — now, or in a surplus slot the **highest until midnight** (a short lunch window without surplus must not hide the evening). `schedule._spitzenreserve_fuer_plan` builds it only in mode Ein without pause (`_steuert_gerade`), with the limit **per slot**: `max(Grenze, month peak)` only in the peak's own calendar month, the plain Grenze from the 1st at midnight (one limit for the whole horizon let the October peak hide the morning of 1 November — reserve 0, battery empty at the first November peak, 01.11.2026), `async_collect_inputs` caps it at **`soc − min_soc`** (a floor above the real SOC made `opt()` start "empty at the floor" and see too little room — every morning after a night in the reserve it planned export instead of refilling) and, in a surplus slot, raises the Ladeziel to `basis + evening reserve` (`spitzenreserve.ladeziel_pct`) so the day refills it with the Ladeziel's guarantees. **Reserve from the grid** (`spitzenkappung_reserve_netz`, beta, settings tab Spitzenkappung, only drivers with discharge cap AND grid charge — all seven, SolaX Gen4/Gen5 only, Victron only with a writable −1; `schedule.spitzenreserve_netz_kw`): `HAConfig._reserve_netz_forderung` turns the curve into a minimum content per slot, demanded only at the end of the slot BEFORE a quarter that itself adds to the need (curve drops by more than `RESERVE_NETZ_BEDARF_MIN_KWH`) — until then every slot is equally good, so the cheapest may be used. A flat curve never drops, so the **minimum reserve** is demanded separately at the first sunset slot of the horizon (`Forderungen.untergaenge`, `mindestreserve_slots` for the reason text) — without it an empty battery never got back into the reserve in winter (Werenka 29.10.–04.11.2026: six days at 9–13 %, minimum reserve 10 %, not one grid charge) — or earlier, at the end of the slot before the first quarter where the curve **before the min/max clamp** (`spitzenreserve["kurve_kwh"]` → `Vorgaben.reserve_roh_kwh`, `Forderungen._mindestreserve_bedarf`) drops by more than `RESERVE_NETZ_BEDARF_MIN_KWH`: with only the sunset a reserve used up after it came back the next evening (HAG-0013 07.11.2026: lost overnight, morning on the floor, 6.08 kW at a 4-kW limit; Kloibhofer: used at 16 and 18 h, empty for the load at 19:15); old archives without `kurve_kwh` keep the sunset; it joins the Ladeziel's per-slot demand in `HAConfig.ladeziel`. `_netz_untergrenze` picks the slots greedily: the first demand not reachable without buying gets the cheapest free slot before it (ties → the latest), recompute, repeat — prices from `bezugsreihe_netzladen` (computed when either grid option is on), so a community surplus slot wins. Per slot the grid charge stays below `Grenze − SICHERHEIT_KW − house` (per-slot limits in `spitzenreserve["grenzen"]`); only chosen slots get a bound, so the LP does not stock up on the side. `HAConfig.netzladen` returns the lower of both bounds (economic and the mandatory one — reserve plus *Mindestladung am Abend*, see the Netzladen concept). The Ladeziel's own demand is capped at what is reachable **without** the mandatory slots (`HAConfig._erreichbar`, with the economic bound only): `opt()` caps the target at what ALL released slots reach, so a 0.75-kWh reserve demand used to let the Ladeziel fill to 100 % from the grid (Traun 02.11.2026). A curve value missing behind the horizon is no drop (fixed 2.1.61 — `danach = 0` turned the flat minimum reserve into a demand at the horizon end). Independent of price by decision (01.11.2026). The executor caps every grid charge at the Spitzenkappung limit − 0.3 kW when the battery stage is active. History = 15-min means of **Haus − PV** (not grid import, which the battery already shaped) from the recorder's 5-min statistics of the own *Hausverbrauch*/*PV-Leistung* sensors (`units={"power": "kW"}`), fetched 2 min after start and hourly, kept 35 days in `Store` `…_spitzenreserve` (so day one already has ~10 days). Execution side, also pure: `erlaubter_netzbezug_kw` (quarter-hour budget `(Grenze − 0.3)·0.25 − bisher` over the rest; last minute → the limit) and `entladedeckel_kw` (threshold `basis + reserve`, 1-pt exit hysteresis, at the min SOC hold, a cap below `DECKEL_MIN_KW` = 0.2 kW is a hold — otherwise it flipped 0 ↔ 0.1 kW every run on noise — with hysteresis on the written state: from a hold only at ≥ 0.4 kW (`DECKEL_HYSTERESE_KW`), missing measurement → keep the cap). The executor caps `basis + reserve` at `max_min_soc_pct` like the plan floor |
| `statistics.py` | Counter behind the *Entladung ins Netz* sensor — battery energy that reached the grid during a controlled discharge (store `…_feedin_stats`, format kept since 1.5.x). The panel card that showed it is gone (2.1.24) |
| `bilanz_telemetrie.py` | Balance days of the Einspeisung card to the telemetry (`/v1/balance`, backend table `daily_balance`): `tag_payload` whitelists the fields — energy, mode share, two flags, `ref_*`, the day's import peak (`bezug_spitze_kw` / `_zeit` from `bewerte_tag`: highest quarter-hour import ÷ 0.25 h, same grid as the grid operator; not recoverable for days archived before 2.1.30), **never money**. `BilanzVersand` remembers the dates the backend has (bound to the installation id, so a forget resends the archive), sends the rest hourly and after boot in packets of 100 — the post-update backfill (≤ 400 days) and the daily new day are the same mechanism. The backend upserts per (installation, date) |
| `prognose_telemetrie.py` | Forecast days of the Prognosevergleich to the telemetry (`/v1/forecast`, backend table `daily_forecast`): per finished day (`Prognosevergleich.abgeschlossene_tage` — complete, or two days old, so a half day is never marked as sent) measured PV, the morning forecasts of the foreign source and of the own one (calibrated and `eigen_roh`), as day sums with `statistik_tag`'s MAE and as 30-min series. `PrognoseVersand` reuses `bilanz_telemetrie.TageVersand` (sent-dates memo bound to the installation id, packets of 50, hourly + after boot), so an update backfills the whole archive (≤ 400 days). Backs the backend dashboard's *Prognose* page, which replaced *Forecast-Qualität* |
| `tagesbilanz.py` | Daily outcome for the telemetry (`/v1/outcome`): forecast vs. measurement of the finished day, with the plans of the evening before and two days before (built nightly 00:15 or via `tagesbilanz_jetzt`) |
| `schedule_archive.py` | Rolling archive of computed plans (7 days, gzip, ~8 KB each) for after-the-fact debugging. Each entry: plan (`to_dict()`), filtered settings (allowlist incl. `heizstab_*`, blocklist host/port/token/…) and, since 2.1.24, `eingaben` — the `ScheduleInputs` fields the plan does not carry (p10 path `min_production_kw`, base tariff `feedin_price_series`, `eeg_tarife`/`eeg_bedarf`, heater budget/temperature), so a plan can be replayed exactly |
| `schedule_archive_view.py` | HTTP view that packs archive + settings + measured history into a downloadable ZIP — admins only (403 otherwise, also via the signed URL; `get_schedule_archive` gives non-admins `nur_admin` and no `download_url`) |
| `chamo/` | Harald Geyer's LP optimizer — since 2.1.102 in his three-file structure from `rh_review` (`opt.py` parameters/output, `blackoutreserve.py` reserve, `model_lp_highs.py` the LP on highspy in **energy per slot**; until 2.1.101 his single `opt_highs.py`, until 2.1.96 his optlang version on our `highs_adapter.py`) — a `diff --strip-trailing-cr` against his three files shows only our blocks, plus `timetableopt`. `config_dummy.py` (unchanged upstream) documents the config API `opt()` reads and is the base class of the test configs; `HAConfig` deliberately does not subclass it, `test_haconfig_bietet_das_api_von_config_dummy` pins the API instead. Since his model takes the tiered battery losses on the AC side, `HAConfig.battery_resistance` = `BATTERIE_WIDERSTAND · ac_efficiency` (the same physics `forderungen.py` and the reference simulation use); `dcdc_efficiency` = 1.0 (no PV→battery converter loss, as before), `acdc_efficiency` = 0.95 (grid charging now has its loss — lossless until 2.1.101), `max_gridimport_cost` = 0 (his soft import limit unused so far); parameter prices are €/kWh, no longer per slot. Local additions, all marked `LOCAL CHANGE` and documented in `chamo/README.md`: the heater as a valued sink (§ 1), the blackout reserve capped at what is reachable **without buying** (§ 2–2c in `blackoutreserve.py`; § 2c: each step uses the model's own tiered losses instead of a flat 8 %), the Ladeziel hook (`c.ladeziel`, § 3), the end state capped at what PV alone reaches (§ 4), the grid-charging hook (`c.netzladen`, § 5: per-slot upper bound of `ac_to_battery`, already net of losses — the reachability in `blackoutreserve.py` does not deduct them again; `opt.py` asks both hooks once and hands them over as columns), and § 5a: in slots the hook does not release, battery and heater take only the surplus (`dc_production − consumption/η`) — Harald's model lets „PV into the battery, house buys“ through, which our executor cannot carry out; `HAConfig.netzladen` returns zeros instead of `None` when grid charging is on but no slot is free. Three bugs of his December state (§ 7 `battery_high2` clipped the wrong way, § 8 battery bound without `p2e`, § 9 price mask after the copy into `data`) were reported on 12.12.2026 and fixed by him the same day (base `rh_review` 4af69c7). The solver-status check (§ 6) is his since 655fa48 (message „Solver failed with status: …“) |
| `sensor.py` | 26 sensors (+ up to 21 conditional): consumption profile, forecasts, power flows, plan values, grid discharge energy, Fahrplan-Status, money balance, quarter-hour import / month peak |
| `bilanz.py` | Storage (2.1.105): finished days + month sums in their own `Store` `…_bilanz_archiv`, written only when a day closes; the main `…_bilanz` holds the running day, saved at most every `SICHERUNG_S` (300 s) and on unload/HA stop (it wrote ~300 kB every 30 s before); the old layout moves over by itself. A clock jumping back over 04:00 closes no day for up to `RUECKSPRUNG_MAX_S` (6 h); a date closed twice replaces its month contribution. Energy balance in money — records 96 quarter-hours per day (energy, SOC, **frozen** prices and community balances), evaluates them with `bewerte_geldfluesse`, and derives the optimiser advantage against a simulated standard operation over the measured series. The balance day runs 04:00–04:00 (night discharge stays in one day; old midnight-based records are migrated on load). Days where the battery behaved like the reference (power deviation ≤ max(1 kWh, 10 % of throughput)) report advantage 0 with `kein_eingriff`; the raw difference stays in `vorteil_roh`. Also backs the **Einspeisung** card (`einspeisung()`): per day `haus_kwh`, `batterie_export_kwh` (export in slots with PV below `BATTERIE_EXPORT_PV_SCHWELLE_KW`, `ohne_pv()` — *not* only controlled discharge, unlike `statistics.py`) and the same amounts of the reference run as `ref_*` (None without a reference). Month/year come from the 400-day archive, not `_monate`; `gesamt` adds the `_monate` sums for months *before* the oldest archived day (never overlapping, their `ref_*` dropped) and returns a gap-free series per year (months are what `jahr` shows); ratios are formed from sums at query time, and the comparison uses only days with `ref_*` on both sides. The per-slot community share comes from `schedule.eeg_aufnahme_je_slot`, which shares `_eeg_zuteilung` with `bewerte_geldfluesse` — one settlement rule |
| `override.py` | Time-boxed user override — **Pause** (behave like mode Aus) with two end conditions: expiry time (`stunden`, 0.25–48 h) and/or target SOC (`bis_soc_pct`, 50–100 %; ends when the measured SOC reaches it, 48 h cap as safety net). Persisted via `Store` so a restart mid-pause does not resume control. Evaluated in the guard cycle in `__init__.py` (`async_tick(now, soc_pct)`); exposed as HA services `pause` / `aufheben` (`services.yaml`) |
| `coordinator.py` | Loads hourly consumption averages from recorder (rolling, weekday split) |
| `forecast_provider.py` | Abstract PV forecast provider — Solcast, Forecast.Solar (entity reads) and `EigenProvider` (wraps `pvprognose/`) |
| `pvprognose/` | **Own PV forecast** (`forecast_source = "eigen"`), fully self-contained: `openmeteo.py` fetches `global_tilted_irradiance` + `temperature_2m` per surface from Open-Meteo as the **mean of three models** (`MODELLE`: `icon_seamless`, `ecmwf_ifs025`, `meteofrance_seamless`; per timestamp over the models that have a value — ICON alone ran 40 % low in Traun on clear mornings, basin haze/fog that never came) (15-min, 7 days, no key; azimuth converted from compass to Open-Meteo's 0 = south; values are means of the *preceding* interval and get shifted to slot starts), `modell.py` is the pure PVWatts-style model (γ = −0.4 %/K, cell = air + 0.03 K·m²/W, losses `pv_verluste_pct` default 14 %, DC sum over all `pv_flaechen`, an optional clip per surface at its `max_kw`, then one plant-wide AC clip at `inverter_ac_limit_kw`), `provider.py` holds the weather per surface and two 7-day 15-min AC series derived from it (raw and calibrated, see below) in a `Store` (fetched in the 30-min cycle, `FRISCH_S` 25 min; failures keep the old series, older than 48 h counts as no forecast so the schedule fails loudly), serves `halbstunden()` for the schedule (Solcast raster, **no p10 → `min_production=None` → 60 % worst-case factor like Forecast.Solar**), `rest_heute_kwh()`/`morgen_kwh()` for the sensors and `tage_kwh()` for the week chart; `berechne_einmalig()` backs the panel's "Prognose berechnen" with unsaved surfaces (uncalibrated). **Calibration** (`kalibrierung.py`): one factor per sun-position cell (10° azimuth × 5° elevation, NOAA sun position), energy-weighted Σmeasured/Σforecast, shrunk towards 1 with `SCHRUMPF_KWH` = 3 kWh, clamped 0.6–1.5, bilinear between cells *with* data, 1 where the sun was never seen. Learns from the Prognosevergleich days whose `eigen_kennung` matches (`modellkennung()` = surfaces + losses + AC limit + weather models — any change starts over); skips curtailment (export ≥ limit − 0.5 kW; below a 1-kW limit only with SOC ≥ 95 %; PV or forecast within 0.5 kW of the AC limit), weather days (day ratio outside 0.6–1.6), slots < 0.3 kW and single slots with ratio outside ⅓–3. `leistungsreihe(…, faktor)` applies it per surface **before** both clips. The provider keeps the weather per surface (`_paare`, persisted as `wetter`) and two series: calibrated for everyone, raw (`roh=True`) only for the Prognosevergleich — learning from the calibrated one would learn its own correction. No historical-forecast backfill, by decision (28.09.2026): it learns from the recorded days only |
| `config_flow.py` | Single-click config flow (full setup happens in panel) |
| `peakshare.py` | PeakShareProvider — fetches + caches community demand forecasts (half-hourly refresh; hourly values, `opt()` resamples to 15 min itself) |
| `telemetry.py`, `telemetry_buffer.py` | Reporting (on by default for new installs, `config_flow` sets `telemetry_enabled`; can be switched off) — profile, failures, half-hourly snapshots (`/v1/snapshot`: SOC, PV/house/grid/battery kW, mode, executor state, plan min-SOC) and a daily outcome (`/v1/outcome`, `tagesbilanz.py`), ring buffer with backoff. README and the panel's privacy details list all seven (incl. the balance day, the forecast day and the diagnosis run); keep them in sync when a payload changes. Snapshots are taken on the half-hour grid but **offset by `TELEMETRY_SNAPSHOT_OFFSET_MIN`**: `_collect_snapshot()` runs in the same guard cycle *after* the executor wrote, and the plain grid hit exactly the cycle that writes on a slot change (slots turn at :00/:15/:30/:45) — Huawei briefly drops the battery when `forcible_discharge_soc` is rewritten, so the power columns systematically recorded the gap we cause ourselves. Weismann, 21.09.2026: the grid meter read ~0 W at the grid start in 9 of 10 half-hours while the window averaged 271–661 W. `soc_pct` is unaffected; for power questions use the plant's own history, not the snapshots. The snapshot queue is sent hourly and lives in a `Store` (`…_telemetry_snapshots`), so a restart no longer drops the pending ones. Problems of the newer features have their own categories (`__init__._check_spitzenkappung_health`, `_check_schedule_health`): `peak_exceeded` (a new month peak above the limit while the Spitzenkappung is on, mode Ein, no pause — context SOC, reserve, cap, switched-off count; after the month's first report only a peak ≥ `PEAK_MELDUNG_ANSTIEG_KW` (0.2 kW) above the last reported one reports again — the battery caps at the month peak, +0.01 kW said nothing new (08.12.2026); a start only remembers the peak (as reported if above the limit), a new month counts from 0; mode Aus/pause clears the memo in `_abendladung_merker_ruhe` like the evening one — the telemetry block does not run in Aus, so a peak made with the optimizer off was reported on the first run back in Ein, Grünbach 08.11.2026), `peak_switch` (consumer switch failed, no entity id; context `grund` is only the exception type, `fehler_art` — never its text), `guard_wirkung` (`entladung`: Guard 3 gave up; `netzladung`: a commanded grid charge does not reach the battery — `ScheduleExecutor._netzladung_pruefen`, report only, no restart, counted only from `NETZLADUNG_ANLAUF_RUNS` (5 min) after each grid-charge write (Fronius and SMA reported exactly 3 min after the command and charged fully later, 15.11.–08.12.2026); `deckel`: a written discharge cap is acknowledged but the battery keeps discharging > cap + 0.3 kW and > 1.5 × cap for 6 runs — `_deckel_pruefen`, reports and rewrites the cap every 6 runs, at most twice per episode (a lost write stays "written" in the deadband otherwise — Werenka 10.11.2026); added in 2.1.64 because the Kostal/Sigenergy/Victron caps are unproven on the device; `deckel_fremd`: the device limits discharge without a cap of ours (Victron „Max. Wechselrichterleistung“ ≥ 0, `_fremddeckel_pruefen`); `deckel_steht`: the opposite direction — a cap ≥ 0.5 kW is written, grid import is above the Spitzenkappung limit, the battery gives < 0.1 kW at a SOC above the min SOC for 6 runs (status `deckel_richtung` = `zu_viel` / `steht`), not while the driver reports `batterie_gesperrt`; a device backup SOC above `basis + 1` reports `steht` on purpose — a configuration hint; a change of direction switches flag and direction instead of keeping the old one; the finding is cleared by every release and every lifted cap), `abendladung` (`_check_abendladung_health`: at most once per calendar day (`geprueft_datum` in the memo, kept through every clearing incl. mode Aus — a later termin of a checked day is skipped), measured SOC more than `ABENDLADUNG_TOLERANZ_PCT` = 3 points below the *Mindestladung am Abend*, mode Ein — context target, SOC, what the plan expected there; a remembered, unchecked termin is only replaced by one of the same calendar day, never by tomorrow's — otherwise a PV end earlier than forecast made today's termin vanish and it was never checked; mode Aus/pause clears the memo outside the telemetry block, `_abendladung_merker_ruhe`; a remembered termin more than `ABENDLADUNG_VERFALL` = 1 h past and still unchecked is dropped unchecked — the check did not run meanwhile (telemetry off), and the SOC of now says nothing about it). The backend's daily check (`src/pruefung.ts`) knows them with thresholds `peak_exceeded` 1, `peak_switch` 2, `guard_wirkung` 1, `abendladung` 1, `setup_abgebrochen` 1. `schedule_solver` and `inverter_write` stay silent for `TELEMETRY_START_SCHONFRIST_S` (5 min) after setup — neither reported nor counted; the source integration is not ready yet, and every update used to report "Batterie-Ladestand oder -Kapazität unbekannt" (Huawei) or a failed start release (SolaX) |
| `websocket_api.py` | 44 WebSocket commands for panel (config, schedule, control state, PeakShare, OeMAG, spot price, aWATTar SUNNY, grid tariffs, daily balance, probes, telemetry, activity log) |
| `inverter/base.py` | Abstract inverter interface (InverterBase ABC) |
| `inverter/huawei.py` | Huawei SUN2000 implementation via HA services — Single + Master/Slave (multi-device) |
| `inverter/_distribution.py` | Shared proportional discharge distribution (Huawei multi-battery) |
| `inverter/fronius.py` | Fronius Gen24 implementation via direct Modbus TCP (SunSpec Model 124, device-read scale factors, RvrtTms watchdog + keepalive task) |
| `inverter/kostal.py` | Kostal Plenticore implementation via direct Modbus TCP (proprietary registers 1034/1038, watchdog keepalive task). Discharge cap (beta) = register 1040, next to a charge limit in 1038; after a discharge or grid charge it waits for the measured watchdog fall-back (Ansfelden rule — any write would hold the 1034 setpoint). Grid charge (beta) = negative 1034 setpoint, register 210 watched for the target SOC; in Austria 1034 is locked for ~10 min after every grid connection (own failure reason). Both unproven on the device |
| `inverter/sma.py` | SMA Smart Energy / Sunny Boy Storage implementation via direct Modbus TCP (CmpBMS 6-parameter method, complete-block writes, watchdog keepalive task; `discharge_is_grid_setpoint=True`, charge limit read from the active block). Discharge cap = BatDschMaxW in the block; grid charge (beta, unproven) = OpMod 2289 with BatChaMinW = BatChaMaxW = P and GridWSpt 0, target SOC from 30845 + the SOC sensor |
| `inverter/solax.py` | SolaX Gen4+ implementation via solax_modbus Mode 1. Since 2.1.63 the driver re-triggers a running command every 4 min itself (the integration's repeat at 10 min) — newer solax_modbus ends a Mode-1 command when its repeat time runs out. Discharge cap = `battery_discharge_max_current`; grid charge (beta, unproven) = Mode 1 with positive power, target SOC watched by the driver, only where the Mode-1 entities exist (Gen4/Gen5; Gen6 → `supports_grid_charge` False) |
| `inverter/sigenergy.py` | Sigenergy SigenStor via the HA integration `sigen` (Remote EMS: switch/select/number entities). ESS Max Charging/Discharging Limit act in every mode (spec V2.9), so every release sets both back to rated power before Remote EMS goes off (2.1.63). Forced discharge = „Command Discharging (PV First)" when the select offers it (`_entlademodus`, 2.1.72), else „ESS First" — ESS First curtailed the whole PV on the device (diagnosis 05.11.2026: battery exactly 1.00 kW, PV 17.9 → 0 kW, export 4.2 → 0.45 kW), which matters for discharge slots at dusk with PV left; PV First is still to be confirmed on the device. Discharge cap (beta) = ESS Max Discharging Limit in self-consumption, hold written as 0.01 kW (0 reads as "not set"); grid charge (beta) = „Command Charging (PV First)", no device watchdog and no target SOC → the driver watches the SOC. Both unproven on the device |
| `inverter/victron.py` | Victron ESS (Multiplus/Quattro + GX device) via the built-in HA integration `victron_gx` (MQTT, HA ≥ 2026.5). Charge limit = DVCC max charge current (A = kW ÷ battery voltage), discharge = ESS grid setpoint negative (`discharge_is_grid_setpoint=True`), grid charge (beta) = DVCC current at the planned power plus a positive grid setpoint the driver re-tracks every 30 s from the measurement (battery 0.2 kW below the cap, so the ESS has no reason to curtail PV to hold the import; at the cap the setpoint drops by what the PV lost against its 5-min high (at least 0.2 kW, at most half — halving every time starved the battery at 0.8 kW PV, Vienna 06.11.2026; without a PV reading it still halves); a raise the PV paid for (PV fell by half the raise) or that neither battery nor house took (charger/BMS below the cap, night — 2.1.78 wound up 1 kW a minute there) is undone and raises pause 10 runs — the pause falls when the battery drops ≥ 0.5 kW below its level before that raise (`NETZLADEN_SPERRE_LOESEN_KW`: the ESS holds the grid at the setpoint, so a house load step lands on the battery; Vienna 08.11.2026, −1.5 kW for 3 min in a pause, `guard_wirkung netzladung`) — a raise the house took is fine, an import not yet risen waits one run and is judged again; AC-coupled PV on the output is invisible to this (DC PV only); the DVCC current is rewritten only on ≥ 2 A, it is a stored setting); both are stored GX settings, so the value before the first intervention is kept in a `Store` (`eeg_energy_optimizer.victron_state`) and written back on release. No device watchdog → the driver watches the SOC sensor itself and takes the setpoint back at the target SOC (the callback runs in the event loop since 2.1.63 — before, HA rejected it from a foreign thread and the take-back never ran). Discharge cap (beta) = ESS „Max. Wechselrichterleistung" = (cap + DC-PV) × 1.05 + 50 W, re-tracked every 30 s, previous value (usually −1) stored and restored, the last written cap kept in the same store (`entladedeckel_eigen`) so that after a restart a stale cap of ours without a stored previous value is recognised and set back to −1 instead of a silent no-op (EWA-HAG-0002 11.–26.11.2026: 500 W for two weeks after a GX outage); a foreign value ≥ 0 stays and is reported; only when the integration can write −1, else `supports_discharge_limit` False and only a wizard hint. Entities resolved via the entity registry by unique_id suffix (`_<device id>_<short_id>`), never by name. `victron_pruefung` feeds the wizard (blocks on ESS mode not „Optimiert“, Dynamic ESS on, DVCC off, feed-in limit 0 W; scheduled charging on is a `warnungen` entry — red, but „Trotzdem weitermachen“ passes it, the confirmation bound to exactly those warnings). Grid sensor = grid meter total only — a single phase was 1.4 kW off on a three-phase plant (29.10.2026). Stage „Feldtest“ |
| `inverter/__init__.py` | Factory function `create_inverter()` |
| `select.py` | Mode select entity (Ein/Aus), restores state across restarts (a stored „Test“ from before 1.5.52 maps to Aus) |
| `const.py` | All constants, defaults, mode enums, state names |
| `ambibox/modbus.py` | Ambibox (sidOS) Modbus TCP — bulk read of the EV charger block (104 registers at 4000 + 200 × connector); writes only the manual-test setpoint (holding 3000 + 100 × connector) |
| `ambibox/controller.py` | Interprets those registers into an `AutoZustand`, polls every 15 s, pushes to sensors/panel; owns the manual charge/discharge test (keepalive, time limit, stop) |
| `frontend/eeg-optimizer-panel.js` | Dashboard + onboarding panel (plain HTMLElement, Shadow DOM) |

### Sensors (26 always + up to 21 conditional)

| # | Sensor | Update | Description |
|---|--------|--------|-------------|
| 1 | Verbrauchsprofil | slow | Hourly averages per weekday for dashboard charts |
| 2–8 | Tagesverbrauchsprognose heute..Tag 6 | fast | Daily consumption forecasts (7 sensors) |
| 9 | PV-Prognose heute | fast | Remaining PV today from forecast provider. With the own forecast it also carries `tage_kwh` (7 daily sums), `heute_gesamt_kwh`, `quelle`, `geholt`, `alter_minuten`, `fehler` — the panel's week chart reads them there, since there are no foreign day sensors |
| 10 | PV-Prognose morgen | fast | PV forecast tomorrow |
| 11 | Hausverbrauch | fast | Calculated: PV − Battery − Grid − heater − car (Ambibox, charge +, feed-back −) (kW, MEASUREMENT) |
| 12 | PV-Leistung | fast | Current PV production (kW, MEASUREMENT) |
| 13 | Netzleistung | fast | Current grid power — positive = export (Einspeisung), negative = import (kW, MEASUREMENT) |
| 14 | Batterieleistung | fast | Current battery power — positive = charge, negative = discharge (kW, MEASUREMENT) |
| 15 | Fahrplan Batterieleistung | fast | **Planned** battery power for the current slot — same cadence as the measured one, so recorder history makes plan and reality comparable |
| 16 | Fahrplan Netzleistung | fast | **Planned** grid power for the current slot |
| 17 | Entladung ins Netz | fast | Battery energy that actually reached the grid (kWh, TOTAL with `last_reset`) — fed by `statistics.py`; the feed-in statistics card that read it is gone (2.1.24) |
| 18 | Fahrplan-Status | 30s | Executor state ("Laden begrenzt auf 2,0 kW", "Einspeisung 2,80 kW bis 43 %" (planned export; "Entladung …" only without a plan value), "Laden blockiert", "Normalbetrieb", "Anzeige-Modus", "Nur Anzeige") + plan/written-value attributes |
| 19–21 | Ersparnis durch PV — heute / Monat / Jahr | fast | Avoided grid purchase + feed-in revenue (MONETARY, TOTAL). A **measurement**: every kWh is metered, prices come frozen per quarter-hour from `bilanz.py` |
| 22–24 | Ersparnis durch Optimierung — heute / Monat / Jahr | fast | Actual vs. simulated standard operation over the **measured** PV/load series (MONETARY, TOTAL). A **model**, not a measurement — `None` when the day's starting SOC is unknown |
| 25 | Netzbezug Viertelstunde | quarter-hour close + fast | Mean grid import of the last **completed** quarter-hour (comparable 1:1 with the grid operator's smart-meter portal); running quarter in unrecorded attributes `laufend_bisher_kw` / `laufend_hochrechnung_kw` |
| 26 | Bezugsspitze Monat | quarter-hour close + fast | Highest quarter-hour import this month — the capacity-charge basis; without the 2 kW billing minimum (a billing rule, not a measurement); previous months in `verlauf` |

> **Never add sensors 19–21 and 22–24 together.** The optimiser advantage is
> already contained in the PV saving — it is the share of it that stems from
> the steering, exposed as attribute `davon_optimierung`. Adding both
> double-counts. The self-check: in mode "Aus" the optimiser advantage must
> approach zero, since the plant then runs standard operation itself
> (attribute `modus_ein_anteil` makes this verifiable).

Conditional, created only when the setup calls for them: with the own PV
forecast steering *or* running as comparison (`pv_prognose_vergleich`) the
nine *Eigene PV-Prognose* sensors (Leistung in kW for the running quarter
hour — the counterpart of *PV-Leistung* — plus verbleibend heute / heute /
morgen / Tag 3–7 in kWh, the Solcast day-sensor shape). They are output
only: schedule and comparison read the provider directly. The 30-min
series on the Leistung sensor is called `prognose_halbstunden` (never
`detailedForecast`, or `_solcast_detailed` would collect it as Solcast
data) and is an unrecorded attribute. With the comparison on, the panel's
week chart draws the non-steering source as a third bar per day, read from
these sensors or from the Solcast/Forecast.Solar day sensors. *Batterieleistung* /
*Netzleistung* combined-pair sensors (split-sensor inverters like Fronius),
*Batterie-Ladestand/-Kapazität kombiniert* (multi-battery drivers), with a
configured heater the four *Heizstab*-sensors (Leistung / Temperatur /
Sollwert / Energie heute), and with a configured wallbox the four
*Auto*-sensors (Status / Ladestand / Ladeleistung / Energie Ladesitzung).
Both push from their controller's read cycle. With a heater, `Hausverbrauch`
is net of it — it is a steered sink, not load the profile should learn.
The same holds for the car at the Ambibox (`power_readings.compute_auto_kw`,
signed from *Power AC*): charging is no house load, feeding back no
negative load; the backfill adds the *Auto Ladeleistung* statistic to the
heater series.

`Fahrplan-Status` keeps the unique_id of the former `Entscheidung` sensor so
the entity and its history survive — but its attributes changed completely
(`markdown`, `morning_*`, `discharge_*` are gone). Gone with the heuristic:
*Morgen-Einspeisung / Nacht-Entladung Energie heute* (1.5.1),
*Prognose bis Sonnenaufgang* and *Batterie fehlende Energie* (1.5.23 — they
were inputs of the heuristic and had no reader left). The statistics tracker
(`statistics.py`) went with them in 1.5.1 but is back: it feeds *Entladung
ins Netz*. The panel card it served (and `get_feedin_statistics`) was
removed again in 2.1.24 — the counter and the sensor stay.

### Select Entity

| Entity | Options | Description |
|--------|---------|-------------|
| `select.eeg_energy_optimizer_optimizer` | Ein / Aus | Ein executes inverter commands, Aus computes and displays only and releases what was set. „Test“ was the name of the non-writing mode until 1.5.52; `MODE_TEST` stays in `const.py` only so a stored state maps to Aus |

### Executor States

There are no named optimizer states any more — the schedule decides per
15-minute slot, and `plan_action()` translates the running slot into one of
three intents. `Fahrplan-Status` shows what actually happened:

- **Laden begrenzt auf x kW** — the plan wants surplus in the grid rather than
  in the battery, so the charge limit is capped (0 kW = charging blocked).
  Guard 1 raises the cap again when the measured export sticks to the limit,
  which is the signature of silent curtailment. A slot that charges and
  plans **no** export (≤ 0.05 kW), no heat, no curtailment, with max SOC
  100 % is a release instead (`_laedt_alles`, reason
  „Normalbetrieb (Plan lädt den ganzen Überschuss)“, 2.1.41): a cap at the
  planned power sent every kW above the forecast into the grid, and Guard 1
  never lifts it below the export limit (Winterthur 09.10.2026). Likewise a
  slot that plans **no** battery power, no export, no heat, no curtailment
  and expects no PV surplus (`PV ≤ consumption`, `_ohne_ueberschuss`) is a
  release („Normalbetrieb (kein PV-Überschuss)“): a charge limit 0 there
  protected nothing but blocked foreign grid charging (EMMA) at night and on
  dull afternoons (Winterthur, October 2026).
- **Netzladung x kW bis y %** — beta, all seven drivers (SolaX Gen4/Gen5 only): the slot charges more than
  PV delivers, so the battery is force-charged with the planned charge power
  (PV first, the rest from the grid) up to the plan's slot-end SOC.
- **Einspeisung x kW bis y %** — forced discharge, named after the *planned export*, not the battery setpoint (which includes the house load); „Entladung x kW …“ only when no plan value is known; the target SOC comes **from
  the plan**, there is no independent floor — but the executor releases
  instead of discharging once the measured SOC is
  `EXECUTOR_ZIEL_SOC_UNTERSCHRITTEN_PCT` (2) points below that target (Kostal,
  Sigenergy, SMA watch no target themselves). Guard 2 tracks the setpoint from
  planned export + measured house load.
- **Normalbetrieb** — inverter released to its own automatic mode.
- **Anzeige-Modus** / **Nur Anzeige** — mode is Aus (or a pause runs), or the
  driver has `supports_schedule_control=False` (status text „Treiber wird nicht gesteuert — Plan nur Anzeige“). Plan is computed and shown,
  nothing is written.
- **Failsafe / Not-Aus** — no fresh plan for 15 min releases the inverter;
  grid import above 1 kW in three consecutive runs blocks discharge until the
  slot changes.

### Activity Log

- **Ring buffer**: 5000 entries (`collections.deque`), persisted via `homeassistant.helpers.storage.Store`
- **Logging**: At full hours (:00) as heartbeat + on every state change
- **API**: Paginated WebSocket endpoint (`get_activity_log` with `offset`/`limit`)
- **Frontend**: Loads 100 entries initially, "Mehr laden" fetches 100 more per click, live events via subscription

### WebSocket API (44 commands)

Home Assistant hands a `websocket_command` to **every logged-in user** —
`ActiveConnection.async_handle` checks no permissions. Anything that writes
config, dials out to a caller-chosen host, drives hardware with no entity
equivalent, or changes consent therefore carries
`@websocket_api.require_admin` (topmost decorator, above `websocket_command`
and `async_response`): `save_config`, `detect_sensors`, the seven `probe_*` (`probe_pvprognose`
dials a fixed host, but with caller-chosen surfaces, `probe_energy_agent` with a
caller-chosen key, `probe_openadr` with a caller-chosen URL — same family),
`ambibox_manual`, `diagnose_start`, `refresh_consumption_profile` and the three `telemetry_*`.
The read commands stay open so the dashboard works for non-admins, and so do
`set_override` / `clear_override` / `refresh_schedule` / `tagesbilanz_jetzt`
— a non-admin reaches those through the `pause` / `aufheben` services and
`number.set_value` anyway, so gating them would restrict operation without
protecting anything. `tests/test_websocket_admin.py` pins the classification
of every single command and fails on a new, unclassified one.

| Command | Description |
|---------|-------------|
| `eeg_optimizer/get_config` | Read config entry data — for non-admins without endpoints, credentials and foreign addresses (`_nur_fuer_admins`: any `_`-separated part `host`/`port`/`ip`/`url`/`key`/`token`/`passwort`/…, so a new `…_api_key` is covered by itself) |
| `eeg_optimizer/save_config` | Update config entry |
| `eeg_optimizer/probe_ambibox` | Read-only Modbus probe of an Ambibox (settings connection test) |
| `eeg_optimizer/ambibox_manual` | Start/stop the manual charge or discharge test (the only write path to the wallbox) |
| `eeg_optimizer/check_prerequisites` | Check required integrations |
| `eeg_optimizer/detect_sensors` | Auto-detect Huawei sensors |
| `eeg_optimizer/get_entity_ids` | Resolve the integration's own entity_ids for the panel |
| `eeg_optimizer/probe_fronius` | Probe Fronius Modbus TCP during setup |
| `eeg_optimizer/probe_kostal` | Probe Kostal Modbus TCP during setup |
| `eeg_optimizer/probe_sma` | Probe SMA Modbus TCP during setup |
| `eeg_optimizer/get_schedule` | Current plan — slots, header values, prices; plus `referenz_slots` (simulated standard operation) and `gewinn` (profit breakdown vs. standard operation, real money flows) |
| `eeg_optimizer/refresh_schedule` | Recompute the plan now |
| `eeg_optimizer/get_control_state` | What the executor last wrote vs. what the driver reports — no panel card any more, kept for debugging |
| `eeg_optimizer/get_schedule_archive` | List archived plans (ZIP download goes through the HTTP view) |
| `eeg_optimizer/get_activity_log` | Paginated activity log (offset, limit) |
| `eeg_optimizer/get_peakshare_communities` | List of PeakShare community names for dropdown |
| `eeg_optimizer/get_peakshare_data` | PeakShare community demand forecast |
| `eeg_optimizer/get_oemag_tarif` | Current OeMAG market price (base tariff option); with `schaetzung: true` also computes/returns the current-month estimate under `schaetzung` |
| `eeg_optimizer/get_netzentgelte` | Grid usage tariff per grid area (net + gross, AP/SNAP/WiNAP) with regulation, effective date, age, last error (`refresh` forces a fetch) |
| `eeg_optimizer/get_bilanz` | Money balance for the "Was deine PV bringt" card — PV saving and optimiser share for today / month / year plus the day's breakdown (incl. `vorteil_begruendung` when the share is negative) |
| `eeg_optimizer/get_einspeisung` | Feed-in card (`zeitraum` = `heute`/`monat`/`jahr`/`gesamt`): exported, from the battery (quarter-hours with PV < 50 W), absorbed by the community, revenue per kWh, self-sufficiency, self-consumption; comparison with standard operation over the days that have a reference only; chart series (quarter-hours / days / months) |
| `eeg_optimizer/get_bezug` | Grid-import card, same periods and `datum` paging as `get_einspeisung` (`YYYY-MM-DD` / `YYYY-MM` / `YYYY`): import, cost (import × frozen purchase price per quarter-hour, gross, no fixed fees), cost per kWh over **priced** kWh only, `ohne_preis_kwh` (import without a frozen price — before the feature or with no plan yet — not counted as 0 €), highest quarter-hour. Evaluates today light (`_bezug_tag`), not via `bewerte_tag` |
| `eeg_optimizer/get_spitze` | Card „Bezugsspitze & Spitzenkappung" (`monat` = `YYYY-MM`, default the running one): month peak, running quarter-hour, threshold, `netzkosten_monat` (incl. `umstellung` dates and `anteil_pct`), daily peaks from `EnergieBilanz.tagesspitzen` (per Bilanztag), and in the running month the Spitzenkappung state (`Spitzenkappung.status()` + `verbraucher_status()` + `sensor._kappung_batterie` + SOC). Built by `websocket_api.spitze_karte` |
| `eeg_optimizer/get_override` | Active pause or `{aktiv: false}` |
| `eeg_optimizer/set_override` | Start a pause — `stunden` and/or `bis_soc_pct` (at least one); replaces a running one, takes effect immediately, answers with the state *after* the immediate guard run |
| `eeg_optimizer/clear_override` | End the running override |
| `eeg_optimizer/get_spot_preis` | Current exchange spot price, data range, age (base tariff option; `refresh` forces a fetch) |
| `eeg_optimizer/get_awattar_sunny` | aWATTar SUNNY monthly tariff for both contract variants (`neu`/`alt`) with month, source (`tabelle`/`tarifseite`), age, last error (base tariff option; `refresh` forces a fetch) |
| `eeg_optimizer/get_gemeinschaftstarif` | Community tariffs from the server for the chosen (possibly unsaved) communities: today's tariff, night window from today's sun, announced next tariff, age, last error (`refresh` forces a fetch) |
| `eeg_optimizer/get_energie_ag` | Energie AG feed-in tariff for both price variants with reference market value, month, age, last error, and the current-month estimate (base tariff option; `refresh` forces a fetch of both the monthly value and the estimate, `abschlag` lets the panel preview an unsaved discount) |
| `eeg_optimizer/get_pvprognose` | Own PV forecast: surfaces, location, 7 daily sums, age of the weather data, last error (`refresh` forces an Open-Meteo fetch) |
| `eeg_optimizer/probe_openadr` | Check an (unsaved) OpenADR VTN address: per direction OLS range, quarter-hours, lead time, constant price or `preis_variabel`, warnings; stores nothing (admin) |
| `eeg_optimizer/probe_energy_agent` | Check an (unsaved) energy agent API key, return the member's community names (`ok`, `communities`, `fehler`); stores nothing (admin) |
| `eeg_optimizer/probe_pvprognose` | "Prognose berechnen" — one-off fetch + model run with the *unsaved* surfaces (`flaechen` incl. optional `max_kw`, `verluste_pct`, `ac_limit_kw`), stores nothing; `invalid_config` for input/location problems, `fetch_failed` for network |
| `eeg_optimizer/get_prognosevergleich` | Prognosevergleich for the dashboard card: list of recorded days, per-day stats, summary over complete days (bias, MAE, closer-count, empirical p10), one day in detail (`datum`, else the newest) with the three 30-min series |
| `eeg_optimizer/tagesbilanz_jetzt` | Build yesterday's daily balance now instead of waiting for 00:15 |
| `eeg_optimizer/get_diagnose` | Diagnose der Ansteuerung: per area last result/time/text, `nie_vollstaendig`, live step + sample while running; `protokoll: true` returns the full last log (download) |
| `eeg_optimizer/diagnose_start` | Start the diagnosis (admin) — switches the optimizer to Aus for its duration |
| `eeg_optimizer/diagnose_stop` | Abort the running diagnosis; it releases by itself (open, like `clear_override`) |
| `eeg_optimizer/refresh_consumption_profile` | Manually recompute the consumption profile from recorder statistics |
| `eeg_optimizer/telemetry_enable` | Opt in to reporting |
| `eeg_optimizer/telemetry_disable` | Opt out |
| `eeg_optimizer/telemetry_forget` | Delete the identity at the backend |
| `eeg_optimizer/telemetry_get_status` | Reporting status |

Gone with the heuristic: the `*_test_overrides` commands (1.5.1), the
`manual_*` commands (1.5.5, when manual control was dropped), plus
`test_inverter` (the connection-test button is gone) and
`get_consumption_profile_status` (the panel reads it from sensor attributes)
in 1.5.23. `get_feedin_statistics` was dropped in 1.5.1, came back with the
feed-in statistics card and went again with it in 2.1.24; `statistics.py`
stays for the *Entladung ins Netz* sensor.

### Inverter Abstraction

```
InverterBase (ABC)
  Write path (abstract — every driver implements these; on failure each sets
  `last_write_error` via the inherited `_fehler("…")`, a short reason without
  changing numbers since it becomes the telemetry's `message_hash`):
  ├── async_set_charge_limit(power_kw) → bool
  ├── async_set_discharge(power_kw, target_soc) → bool
  ├── async_stop_forcible() → bool
  └── is_available → bool

  Schedule control (optional — the executor only steers a driver that
  offers the whole set; defaults keep the others display-only):
  ├── supports_schedule_control → bool          (default False)
  ├── async_get_charge_limit_kw() → float|None  (Guard 1 counts up from the
  │                                              limit actually set — with
  │                                              curtailment active, measured
  │                                              PV is already clipped)
  ├── get_charge_limit_max_kw() → float|None    (upper bound for Guard 1)
  ├── get_max_discharge_power_kw() → float|None (upper bound for Guard 2)
  ├── get_backup_reserve_soc_pct() → float|None (raises the min-SOC floor)
  ├── supports_grid_charge → bool               (default False; all seven True,
  │                                              SolaX only with Mode 1 — Gen6
  │                                              False)
  ├── supports_forced_discharge → bool          (default True; False = the
  │                                              executor turns a discharge
  │                                              slot into a release „Treiber
  │                                              kann nicht zwangsentladen" —
  │                                              no write, no error, no
  │                                              telemetry; SolaX without Mode 1)
  ├── netzladung_am_ziel → bool                 (default False; True while the
  │                                              driver itself paused the grid
  │                                              charge at the target (Kostal) —
  │                                              `_netzladung_pruefen` does not
  │                                              count it as ineffective)
  ├── supports_discharge_limit → bool           (default False; all seven True,
  │                                              Victron only with a writable −1
  │                                              on „Max. Wechselrichterleistung",
  │                                              SolaX only when
  │                                              battery_discharge_max_current
  │                                              exists — state or enabled in
  │                                              the registry — or a cap of ours
  │                                              is stored; a lift without the
  │                                              entity and nothing stored is a
  │                                              no-op True)
  ├── async_set_discharge_limit(kw | None)      (Spitzenkappung: cap the
  │                                              discharge in automatic mode,
  │                                              0 = hold, None = lift; coexists
  │                                              with a charge limit — Fronius
  │                                              StorCtl_Mod 3 / 2, SMA
  │                                              BatDschMaxW, SolaX
  │                                              battery_discharge_max_current, Huawei number
  │                                              „Maximale Entladeleistung",
  │                                              Kostal register 1040, Sigenergy
  │                                              ESS Max Discharging Limit (hold
  │                                              = 0.01 kW), Victron „Max.
  │                                              Wechselrichterleistung" = cap +
  │                                              DC-PV + 5 % + 50 W, re-tracked
  │                                              every 30 s;
  │                                              a forced discharge or stop
  │                                              forgets it)
  ├── async_set_grid_charge(kw, target_soc)     (beta: force charge from PV +
  │                                              grid, Huawei forcible_charge_soc, Victron
  │                                              DVCC current + tracked setpoint,
  │                                              Fronius ChaGriSet window, SMA
  │                                              CmpBMS OpMod 2289, SolaX Mode 1
  │                                              positive, Kostal 1034 negative,
  │                                              Sigenergy Command Charging (PV
  │                                              First); all but Huawei watch the
  │                                              target SOC themselves)
  └── get_control_entities() → list[dict]       (panel transparency view)

Implementations:
  ├── HuaweiInverter — via HA huawei_solar services
  ├── FroniusInverter — via direct Modbus TCP (SunSpec Model 124, pymodbus; scale factors read from the device; InOutWRte_RvrtTms armed at 300s as the inverter-side failsafe, fed by a 60s keepalive)
  ├── KostalInverter — via direct Modbus TCP (proprietary registers, port 1502, unit 71; cyclic keepalive feeds the inverter watchdog, timeout = failsafe fallback to internal automatic)
  ├── SMAInverter — via direct Modbus TCP (CmpBMS external battery management, port 502, unit 3; every command writes the complete 6-register block, 60s keepalive, 300s watchdog fallback; discharge = grid-exchange setpoint GridWSpt → house load auto-compensated, so the executor hands over the planned export (`discharge_is_grid_setpoint`))
  ├── SolaXInverter — via HA solax_modbus Mode 1
  ├── SigenergyInverter — via HA sigen integration (Remote EMS entities)
  └── VictronInverter — via HA victron_gx integration (MQTT; DVCC max charge current + ESS grid setpoint, `discharge_is_grid_setpoint=True`; previous values stored and restored; no device watchdog, target SOC watched by the driver)
```

**Multi-Inverter / Multi-Battery (Master/Slave):** Huawei supports setups
with multiple inverters + batteries. Each battery is a separate
device in the source integration (no cross-device summing), so the driver must
read **and** control every battery:

- **Huawei** addresses each battery via its `device_id` (services
  `forcible_discharge_soc` / `stop_forcible_charge`) and resolves per-device
  entities (charge-limit number, SOC, capacity) through the HA **entity
  registry** — robust against DE/EN naming. Config key `huawei_device_ids`
  (list); `huawei_device_id` remains as legacy single fallback.
- `get_combined_battery_state()` (InverterBase) returns a capacity-weighted SOC
  + summed capacity; the optimizer snapshot overrides its config-sensor values
  with it. Single-battery setups return `(None, None)` → unchanged behavior.
- Discharge power is split proportional to each battery's usable energy via the
  shared `inverter/_distribution.py` helper (equal-split fallback when a sensor
  is unavailable). On save, `ws_save_config` points `battery_soc_sensor` /
  `battery_capacity_sensor` at the synthetic combined sensors for multi-battery
  Huawei.

### Dependencies

- **recorder** — long-term hourly statistics for consumption history
- **sun** — sunrise/sunset calculations
- **http**, **frontend**, **websocket_api** — onboarding panel
- **huawei_solar** (after_dependency) — Huawei inverter control
- **fronius** (after_dependency) — Fronius sensor data via Solar API
- **kostal_plenticore** (after_dependency) — Kostal sensor data via REST
- **sma** (after_dependency) — SMA sensor data via WebConnect (directional pairs → synthetic combined sensors)
- **solax_modbus** (after_dependency) — SolaX inverter control
- **sigen** (after_dependency) — Sigenergy control (Remote EMS)
- **victron_gx** (after_dependency, built into HA since 2026.5) — Victron measurements and control (MQTT)
- **solcast_solar**, **forecast_solar** (after_dependency) — PV forecasts

Python requirements (`manifest.json`): `pymodbus>=3.6.0` for the direct-Modbus
drivers, plus `pandas>=2.3,<3`, `highspy>=1.15.1` and `holidays>=0.60` for the
LP solver. pandas is imported inside the worker thread only — importing it in
the event loop is long enough for HA to flag a blocking call.

## Key Domain Concepts

- **Fahrplan (Schedule)**: 15-minute slots over a 48-hour horizon, recomputed
  every minute. The first support point takes PV and house load as the
  **mean of the last `MESSMITTEL_S` = 300 s** (`_messmittel`, kept in
  `hass.data`), not the instant reading: on a day where charging now or later
  is worth almost the same, one cloud flipped the LP and the charge limit
  jumped 0 ↔ 2 kW every few minutes (Winterthur 09.10.2026). A slower plan
  cadence would have held the same noise longer; the mean removes it. 15 min is the settlement grid — finer costs time without
  changing decisions, coarser blurs short price and load windows. Neither the
  slot length nor the horizon is configurable. **`start` is rounded down to
  that grid** (since 2.1.1-dev36): `opt()` resamples every series to
  `time_res`, and pandas 2.3 — the version in the HA container, unlike
  pandas 3 on a dev machine — drops a support point that sits beside the
  grid. With a start on a stray minute the measured house load and PV of the
  first point (`consumption[0]`, `production[0]`) never reached the slot the
  executor actually drives; it was planned from the profile instead, in 14 of
  15 runs.
- **`HAConfig` is the almost-only lever**: every intervention of ours is
  expressed as a parameter `opt()` already understands — except for the
  `LOCAL CHANGE` topics in `chamo/` (`chamo/README.md`). Four fix
  places where the model itself was wrong: the heater (§ 1), the blackout
  reserve cap (§ 2–2c), the fixed end state, capped at what PV alone
  reaches (§ 4), and the loss step above 0.2 C, whose upper bound went
  negative for a battery slower than that (§ 7: no plan at all — Fronius,
  33 kWh at 5 kW, 29.11.2026; Harald took this fix verbatim on 01.12.2026,
  so it is no longer a divergence). Two are hooks for operator wishes no parameter can
  express — the **Ladeziel** (`schedule_ladeziel_pct`, 2.1.35, § 3:
  `c.ladeziel(parameters, surplus)` raises `bor` before the reachability
  cap) and grid charging (§ 5: `c.netzladen`, a per-slot lower bound of
  `dc_p`) — with all logic (which slot, when to drop it) in
  `HAConfig.ladeziel` / `HAConfig.netzladen`. The solver-status check (§ 6)
  is Harald's own since 655fa48; §§ 7–9 (fixes of his December state, reported
  12.12.2026) he took the same day (7a71955, 0b52c0c, 4af69c7). Reach for a parameter first: a divergence
  costs on every upstream merge, forever.
- **Ladeziel** (`schedule_ladeziel_pct`, settings only, expert mode; default
  100 since 2.1.36 — a missing key means 100, a saved 0 / cleared field = off): at the end of each day's PV time — the last slot with surplus,
  only if a non-surplus slot of the same day follows inside the horizon —
  the battery should hold at least the target. Counted in the model window
  `[min SOC, max SOC]`, clamped to `[50, max SOC]`. It enters `bor` *before*
  the cap on what is reachable without buying, so it inherits both reserve
  guarantees (never a purchase, never infeasible); a cloudy day turns 100 %
  into whatever the PV manages. A target from which the plan could not get
  back to Harald's fixed end state (half full at the horizon end, via house
  load plus allowed export in non-surplus slots) is **lowered** to what still
  gets back there — the same rule for Ladeziel, Mindestladung and reserve
  (`Forderungen._rand`, decision 03.11.2026; until 2.1.64 the Ladeziel
  dropped such a termin, the grid demands capped it). That end condition is
  why `fullcharge_try` is unusable. Why it exists: Grünbach,
  04.10.2026 — OeMAG (10.17 ct) rose above the community's day rate, feed-in
  went flat, and the plan only charged what the night needed (73–85 %).
  **Before the target slot** (`HAConfig.ladeziel_termine`) the floor is
  propagated backwards on the *cautious* path (`min_production`: Solcast p10,
  else 60 % of expectation): surplus slots lower it by what they charge in the
  bad case, deficit slots raise it by the house load. Night/morning export
  is therefore limited to what a weak day still refills. Why: a Swiss plant,
  07.10.2026 — expected 29 kWh, the plan exported 8 kWh before PV, 21 kWh
  came, evening SOC 77 % instead of 100 % before a dull day. The termin-only
  floor measured reachability on the *expected* path and could not see that.
  All floors mean the level at the END of a slot, like `battery_free[i]` —
  the reachability cap in `chamo/blackoutreserve.py` was fixed to the end level too
  (`chamo/README.md` § 2b; the start level let a floor forbid discharge and
  force a purchase in that slot). The plan carries `ladeziel` (`ziel_pct`,
  `termine` with planned SOC) for the small marker in the SOC chart.
  Every reachability step — the cap in `chamo/blackoutreserve.py`, `ladeziel`,
  `ladeziel_termine` — uses the LP's **own tiered losses** (free up to 0.1 C,
  4 % up to 0.2 C, 8 % above; `_ladeleistung_aus_dc` /
  `_entladeleistung_fuer_dc`), never a flat 8 %: the flat rate put the cap
  below what the LP reaches, and with an unreachable target the LP sold the
  difference (0.18 kW per sunny slot) — enough to turn the executor's
  release into a charge limit that sent every sun peak into the grid
  (Linz 26.10.2026, `chamo/README.md` § 2c). The one remaining flat
  `1 − 2·battery_resistance` is in `HAConfig.netzdienlich_tage`: a day-level
  heuristic that decides whether the morning bonus applies, not a cap the LP
  must meet.
  Tests: `tests/test_ladeziel.py`, `tests/test_erreichbarkeit_verluste.py`.
- **Batterie aus dem Netz laden** (`schedule_netzladen`, beta, settings
  only, expert mode, all seven drivers — `InverterBase.supports_grid_charge`, SolaX
  Gen4/Gen5 only, verified on the device for Huawei only;
  decision 12.10.2026). Two switches, always flipped together: panel
  `NETZLADEN_SICHTBAR`, backend `schedule.NETZLADEN_FREIGEGEBEN` (gate in
  `netzladen_max_kw`) — hidden but active, a box ticked in a beta could not
  be switched off. **On in stable releases too** since 30.10.2026 (from
  2.1.43 until then: off in releases, on in betas), still badged Beta in
  the settings; the two switches stay as an emergency off
  (`docs/DEVELOPMENT.md`). The tests force it on via fixture and pin the
  off state in `test_zurueckgezogen_wirkt_nicht`.
  What it does: the **Ladeziel may be reached with grid power, but
  only in slots where grid power is cheaper than what the battery replaces
  afterwards** — the load-weighted purchase price of the night after the PV
  end, compared per kWh after `ac_efficiency`², aging (`battery_cost`) and
  `schedule_netzladen_vorteil` (default 2 ct). Whether the night needs the
  energy is deliberately not asked: what is left is exported later if that
  pays, the price of "full in the evening". Slots up to each day's evening (`Forderungen.netz_abende`: sunset, or the PV end if later — until 2.1.78 the PV end, which on a dull day was noon or nothing: Vienna 06.11.2026 stopped at the 90 % Mindestladung although EEG day purchase at 19.1 ct beat the 22.8-ct night). The Ladeziel termin stays the PV end: 2.1.79 moved it to sunset and the cautious backward chain then demanded a full battery by morning (purchases before a sunny noon, no evening export before sunset, replay corpus 06.11.2026) — reverted in 2.1.80; the open window alone lets the LP fill when buying pays. With EEG purchase, `eeg_bezug_vorzug` makes slots with more community surplus up to 0.2 ct cheaper for the LP and the Pflicht pick only (`consumption_price_vorzug`; bilanz/`bezugspreis_zu` never see it) — a flat EEG price made the Pflicht pick the latest slot, right before sunset where the surplus shrinks, only with published prices (`consumption_price_fest`; spot
  never extrapolated), never above the max SOC nor faster than the battery
  power. `schedule_netzladen_max_kw` is the limit **at the meter** (house +
  battery, `netzladen_netzgrenze_kw`, empty = none; until beta.2 it capped
  the battery part only): the plan bounds the grid charge per slot by
  `limit − forecast house load` (PV already sits in `dc_p`), the executor
  re-derives the charge power every run as `min(plan, limit − measured
  house + measured PV)`, floored at 0; the house itself is never capped
  (the 2027 capacity charge is not valued by the LP). Without the
  switch the model is line for line the old one. The cheaper prices only
  exist with the switch: **spot purchase** (`schedule_bezug_quelle = "spot"`,
  `(spot + spot_bezug_aufschlag + |spot|·pct) × VAT + grid fee`) and **EEG
  purchase** per community (`peakshare_bezug_price[_2]`, `_ebene` lokal −57 %
  / regional −28 % of the Netznutzungsentgelt, without SNAP/WiNAP, which do
  not apply to community energy; Netzverlust stays, both kWh levies drop —
  Förderbeitrag per § 75 Abs. 5 EAG, Elektrizitätsabgabe per § 2 Abs. 1 Z 4
  ElAbgG with § 2 Abs. 1 ElAbg-ESBV, BGBl. II 121/2025; a BEG — `_ebene`
  `beg` — pays the full fee, § 75 Abs. 5 names the EEG only), allocated
  like feed-in (`_eeg_zuteilung`): each community gets its share
  (`peakshare_share_pct[_2]`, the same key for purchase and feed-in) of the
  purchase and delivers what its PeakShare surplus covers (quote mode: no
  surplus known → no EEG purchase).
  Both need a grid area (`bezugsreihe_netzladen` returns nothing without
  `Netzgebuehr`). **Mindestladung am Abend** (`schedule_netzladen_abend_pct`,
  0/empty = off, only with the switch; decisions 02.11. and 03.11.2026): at
  **sunset** of every day in the horizon (`Forderungen.termine_abend`: the
  slot that contains the sunset, demanded for its end; sunsets from HA's
  `get_astral_event_date` in `schedule._sonnenuntergaenge`, NOAA fallback
  `forderungen.sonnenuntergang`, Linz as stand-in location for old archives
  and tests) the battery must hold the threshold, **independent of price** —
  `abend_forderung` joins the reserve's demand in `netz_forderung`, `pflicht`
  picks the cheapest slots before it on the **expected** PV (re-planned every
  minute), so a community surplus slot wins. Only up to the threshold: the
  Ladeziel above it stays with PV and the economic bound (`erreichbar`, which
  like `chamo/blackoutreserve.py` caps only charging, never discharging). Every day has a
  termin, also one without any PV. Until 03.11.2026 the termin was the PV end
  (dark days: end of generation, plus rules for a tiny surplus and the surplus
  before the horizon start): when the surplus ended at noon the termin passed
  at noon and nothing demanded the evening any more — Traun 03.11.2026 sat at
  21 % instead of 60 %. Termine are kept until sunset — a 1-h cut-off (2.1.65–2.1.66) aborted
  a running grid charge at 16:00 (Traun 03.11.2026). Before the termin a backward chain demands what is
  still needed with only `MINDESTLADUNG_LEISTUNG_ANTEIL` (70 %) of the allowed grid charge
  power plus the expected PV (`abend_termin_je_slot` maps chain slots to their termin for the
  reason text) — without it the plan charged in exactly the last quarter-hours (Traun
  03.11.2026). The chain counts the meter limit against a **cautious house load** (`Lage.haus_vorsichtig`, from `schedule._haus_vorsichtig`: the 90 % quantile of Haus − PV at the same wall-clock time over the last 28 days, `spitzenreserve.nettolast_quantil`, never below the forecast) — with the profile's mean the plan expected 3.6 kW of room under a 6-kW limit and found 1–2 kW (Vienna 06.11.2026: 85 % instead of 90 % at sunset); `pflicht` and the LP still use the forecast. The plan carries
  `netzladen_abend` (`ziel_pct`, `termine` with planned SOC) like `ladeziel`;
  a missed evening is reported as telemetry `abendladung`. Tests:
  `tests/test_netzladen_abend.py`. The series replaces scalar and window prices in
  `bezugspreis_zu`, so bilanz and `bewerte_geldfluesse` use the same prices.
  Known artefact: on dark days the lowered end state (§ 4) makes the plan
  export bought energy on the horizon's last evening — never executed, every
  run moves that evening. Verified on a SUN2000 (Traun 12.10.2026):
  `forcible_charge_soc` charges from the grid with „Laden aus dem Netz" off. Tests: `tests/test_netzladen.py`.
- **Vormittags bevorzugt netzdienlich** (`schedule_netzdienlich`, `_bis`
  default 11:00, `_bonus` default 0.05 €/kWh; settings only, expert mode,
  default off): a pure `HAConfig` parameter, no `LOCAL CHANGE`. In slots
  before `_bis` (local hour) with forecast AC surplus (`PV·η > load`,
  `HAConfig.netzdienlich_slots`) the feed-in price gets the bonus **and**
  `feedin_limit` drops to that surplus. The limit is the essential half:
  with the bonus alone the LP discharged the battery into the grid in the
  morning to collect it and recharged at noon (Grünbach plan 04.10.2026,
  39 → 20 % SOC by 10:45) — with `export ≤ PV·η − load` the battery cannot
  discharge there at all. Why it exists: with a flat tariff Harald's
  model charges early and slowly (free below 0.1 C, plus the "use battery
  early" tie-breaker); a member wanted the Fronius-style curve (export in
  the morning, full power into the battery at noon). Replayed over 223
  archived plans of that plant (Fronius, 10 kWh, Ladeziel 100): morning
  charging median 5.1 → 0 kWh, end-of-PV SOC unchanged, no added grid
  import, real money ≈ −0.2 ct per plan. 1 ct moved too little; without
  the Ladeziel a cloudy afternoon ends up to 18 points emptier. The bonus is
  steering only — `bewerte_geldfluesse`/bilanz never see it, and the price-cap
  warning ignores slots that only the bonus pushed over the cap.
  **Only on days with real surplus** (`HAConfig.netzdienlich_tage`, 2.1.41):
  the bonus applies on a calendar day only if its surplus on the *cautious*
  path (p10, else `worst_case_factor`) exceeds the free room up to the
  Ladeziel (else the max SOC) by `NETZDIENLICH_UEBERSCHUSS_FAKTOR` = 1.2 —
  today from the measured level, later days from the floor; a day the
  horizon cuts mid-PV gets none. Why: Winterthur 09.10.2026 (34.5 kWh at
  12.3 kWp) — the whole October day barely filled the battery, the
  Ladeziel wanted charging in the morning, the bonus wanted export, and
  the LP released only the slack, which hung on the minute's measurement:
  the charge limit jumped 0 ↔ 2 kW every few minutes. Tests:
  `tests/test_netzdienlich.py`.
- **The blackout reserve must never force a purchase**: `bor`
  is capped at the fill level reachable *without buying* — house first,
  limited at empty and at full. Before that it was capped at "content + all
  PV", which let it freeze energy the house needed in the same night
  (Ansfelden 21.09.2026: 5.43 vs. 2.31 kWh grid import, −0.51 € against
  standard operation, 36 of 119 archived plans negative). The reserve still
  pushes surplus into the battery instead of the grid; it can no longer hold
  on to what is already there. Pinned by three tests in
  `tests/test_schedule.py` against real forecast series.
- **The blackout reserve must never prevent a schedule** either. The same cap
  asked whether the energy *exists*, not whether it *fits in time*: every
  surplus kWh counted as instantly stored. With a lot of PV and little
  charging power the imagined fill level outruns the real one, the reserve
  demands a state of charge the battery cannot reach, and the LP has **no
  solution** — no plan at all, not a worse one (Ansfelden 22.09.2026: 14.94
  kWh demanded for 13:45, 9.58 kWh reachable at 4.1 kW; two days of hours
  without a schedule, failsafe, plant uncontrolled). `steps` is therefore
  clamped to `battery_power_limit · p2e`, upwards only — a discharge step
  that falls too fast only lowers the level and makes the cap more
  conservative. Over 336 scenarios, 39 had no solution before; afterwards
  **all 336 solve with the full 18 h window**, so the reserve loses nothing.
  Same `LOCAL CHANGE` block, `chamo/README.md` § 2a.
  A retry cascade over a shortened lookahead was built as a safety net and
  **deliberately dropped again**: it would have caught the symptom of every
  future cause too, which is exactly the problem — a plan that quietly holds
  less in reserve looks healthy, and nobody goes looking. `infeasible` is
  supposed to be loud. What stayed from that attempt is the solver status in
  the failure report (below).
- **EEG price function** (`eeg_price.py`): the schedule steers purely on
  prices. Community demand becomes a surcharge on the base tariff —
  `surcharge_i(t) = share_i · (value_i(t) − base_tariff(t)) · demand_i(t) / peak_i`,
  summed over up to two communities. Only the **difference** to the base
  tariff enters: a kWh is worth either the utility tariff or the EEG tariff,
  never their sum. Measured: the amplitude barely matters, the time course
  decides everything (no surcharge → 4 % of feed-in lands in demand hours, up
  to 2 ct → 22 %, up to 10 ct → 24 %).
- **The cap below the purchase price is mandatory**, measured: with a feed-in
  price above it the LP buys power and sells it in the same slot for more —
  invisible in `grid_p`, which only carries the difference. Harmful because
  the battery then discharges *less*, the export limit being occupied by the
  sham trade.
- **Safety margin on the forecasts** (`schedule_sicherheitspuffer_pct`,
  0–50 %, default **0**): consumption enters the model raised by that share,
  PV lowered by it, so the plan charges sooner and discharges more
  cautiously. Applied to the forecast only — the first support point is
  overwritten with the measurement right afterwards, and a safety margin on a
  measurement would be an error, not caution (the running slot is the one
  thing there is nothing to guess about). Solcast's p10 path drops with it,
  otherwise the lower bound would sit above its own expected value. The
  default is 0 on purpose: a fixed markup is not a better estimate, it shifts
  the expected value and points the wrong way half the time, and it moves
  feed-in out of the community's demand hours into the battery. Settings
  only, expert mode only — it has no place in the wizard.
- **Own PV forecast (`forecast_source = "eigen"`, package `pvprognose/`)**:
  the third source, and the only one without a foreign HA integration or an
  account. Weather from Open-Meteo, plant from the configuration (surfaces
  with kWp / tilt / compass azimuth, losses), location from the HA core
  config. Design decisions that are not obvious from the code: (1) Open-Meteo
  does the transposition itself (`global_tilted_irradiance` with `tilt` /
  `azimuth`), one request per surface — cheaper to get right than an own
  Perez model, verified live 27.09.2026 (−90° gives the morning peak);
  (2) every value is the mean of the **preceding** interval, so the value
  stamped 08:15 is the slot 08:00–08:15 and gets shifted to the slot start
  before it meets the schedule; (3) the schedule gets 30-min means keyed
  like Solcast's `period_start`; the model has **no p10 of its own** — an
  invented percentile is none. With the Prognosevergleich switch on it
  borrows Solcast's p10/p50 ratio per half hour, or falls back to the
  empirical factor from ≥ 14 complete comparison days; without either,
  `min_production=None` and the reserve uses the 60 % factor like
  Forecast.Solar. The chosen way is spelled out in the inputs'
  `forecast_source` string (archive + panel); (3a) surfaces may carry an
  optional `max_kw` — the AC limit of *their* inverter/MPPT — clipped per
  surface after losses, before the plant-wide AC clip (two inverters clip
  separately, the sum alone would under-clip); (4) a failed fetch keeps the old series (7 days
  cover the 48-h horizon even after two days of outage), a series older
  than 48 h counts as *no forecast* so the failure is loud, and the
  "old weather" warning is throttled with the same one-shot merker as the
  price hints; (5) the model knows no shading, snow or MPPT window — the
  calibration (`kalibrierung.py`) learns those per sun position from the
  plant's own measurement; it learns from the Prognosevergleich days only
  and needs a season to have seen every sun position, so until then the
  intraday shape under shading is right only where the sun has already
  been measured; (6) the weather is the mean of three models, because ICON
  alone saw fog and haze in the Linzer Becken on clear mornings (Traun
  27./28.09.2026, −40 % in the morning). Open-Meteo is free for
  non-commercial use only.
- **Minimum state of charge** is a **hard floor**, modelled as *missing
  capacity*. **Below it the measured SOC is the floor** (`async_collect_inputs`,
  `min_soc_einstellung_pct` carries the configured value for the chart): with
  the configured floor `HAConfig` clamped the start to "empty at the floor",
  the plan showed floor + rest and capped charging of a battery that was far
  below it (30 % measured, 83 % planned, 30.10.2026). Nothing is discharged,
  the full room up to the cap is visible, and the floor rises with the SOC
  run by run (`opt()` counts free room up to full, so a smaller capacity cuts
  the bottom off). Capped at 20 percentage points below the maximum SOC
  (`schedule.py`), so a usable range is always left to carry a night. There is no separate blackout reserve — the minimum SOC
  *is* the safety reserve. The inverter's own backup SOC raises it when
  higher, otherwise the device refuses discharges the plan expects. The
  `max_blackout_reserve` route was built and discarded (it is forward-looking
  and releases the floor whenever no deficit lies ahead — deepest planned SOC
  stayed at 30.8 % for every setting); do not retry it. Note that the target
  SOC handed to the inverter comes from the plan; there is no independent
  floor, the protection lives in the plan — the only check of our own is the
  executor's release 2 points below the slot's target SOC (2.1.105).
- **Spitzenkappung (peak shaving, ElWG capacity charge from 2027)** —
  two stages, battery first (`spitzenreserve.py` + executor), then
  consumers (`spitzenkappung.py`). Decisions that are not obvious from the
  code (29.10.2026): (1) the reserve enters the plan as a **raised min SOC**
  (`HAConfig` missing capacity), *not* via the Ladeziel hook — that hook
  caps every floor at what is reachable *without buying*, and a peak
  reserve exists precisely to make the house buy its base load at night;
  `chamo/` stays untouched. `opt()` takes one scalar, so the plan uses the
  reserve of now (in a surplus slot: of the next window) and falls with
  the curve as it is re-solved every minute; the executor follows the
  exact curve (`reserve_zu`). The reference simulation and the end-state
  credit see the same raised floor, so the optimiser advantage does not
  blame the steering for a reserve the user chose. (2) The reserve is
  **computed, not a fixed percentage** — a static reserve that stays unused
  every night costs more than the capacity charge it saves; the 0.9
  quantile covers the night with the car, the falling curve releases what
  is no longer needed before sunrise. Cost is deliberately not weighed
  (operator decision: switched on means it caps). (3) In the reserve the
  battery stays in **automatic mode with a discharge cap**
  (`async_set_discharge_limit`), not a tracked forced discharge: no export
  when the load drops, and 0 is a real "hold". The cap follows a
  **quarter-hour budget** (billing is the mean): a quiet start lets the
  rest draw more. At the min SOC the battery holds even for peaks. (4) All
  seven drivers have the cap (Kostal, Sigenergy and Victron since
  02.11.2026, unproven on the device); a driver without it — Victron when
  the integration cannot write −1 — gets **no reserve in the plan** (it
  would be held back in the plan but eaten by automatic mode) — consumers
  only. (5) Huawei's number entity survives an HA crash, so for
  every driver with the cap (feature on or off — Anderlik 23.–25.11.2026: a cap 0
  outlived the switch-off and a restart) the first release after start lifts it
  (`_entladedeckel_offen` = "state on the device unknown"). A cap on the device
  that is not ours (`entladedeckel_fremd_w`, Victron only) gets one lift, then
  is reported, never overwritten (`_fremddeckel_pruefen`: status line,
  `deckel_fremd_w`, telemetry `guard_wirkung`/`deckel_fremd`). The flag is
  also set after a failed or partial cap write, and after any successful
  direct `async_stop_forcible` while a cap was written
  (`_deckel_nach_stopp`: Fronius/SMA forget the cap on stop, Huawei keeps
  it — so the executor rewrites or lifts it instead of trusting "0 is
  written"). Every `async_release` lifts it **unbraked** (it is also the unload path — a pending wait from an earlier failure must not save a Huawei cap past unload) — except the guard cycle's own release (`_apply_release(deckel_folgt=True)`), where the Spitzenkappung step follows in the same run: lift and re-cap within one second left the SolaX on the first value (30 A) while the executor believed 0 written, Werenka 10.11.2026, 2 h of 2.6 kW discharge in the reserve; in mode Aus with nothing but the cap outstanding only the (braked) lift runs, after the startup grace, not the whole stop every 30 s. A failed lift does **not**
  fail the release and does **not** block a forced discharge (on Fronius
  /SMA the command replaces the cap, on Huawei Guard 3 reports an
  ineffective discharge) — it is retried behind the same doubling brake as
  the cap write (`_deckel_bremse`). The step runs only when the action's
  kind actually arrived (`_active_kind` release/charge_limit). Huawei
  clamps each entity's target at its `max` attribute (two batteries on one
  inverter: `get_max_discharge_power_kw` counts it twice); an unavailable
  device is not written but makes the call return False — Huawei keeps the
  value, so a device that was away would otherwise come back with a stale
  cap while the executor believed it lifted. Fronius/SMA fall back via their watchdog. (5a) The
  plan holds the reserve only in mode Ein without pause — otherwise
  reference simulation and bilanz would compare against a floor the
  automatic mode does not keep, and "Ersparnis durch Optimierung" would no
  longer be ~0 in Aus. Telemetry `min_soc_dyn` is the raised floor. (6) The consumer stage counts the battery's headroom when
  switching off (cap drivers only), never when switching back on. Tests:
  `tests/test_spitzenreserve.py`, `tests/test_spitzenreserve_plan.py`,
  `tests/test_spitzenkappung_executor.py`, `tests/test_entladedeckel_treiber.py`,
  `tests/test_spitzenkappung.py`.
- **All seven drivers are steered and selectable**: every driver returns
  `supports_schedule_control=True`, and `SCHEDULE_CONTROL_INVERTERS` in the
  panel lists all seven for the wizard (`NUR_HUAWEI_WAEHLBAR` is gone). The
  first six are „freigegeben“ (since 2.1.29 — the field test is done);
  Victron (the seventh, October 2026) is in „Feldtest“, the entry stage for a
  new driver, see `docs/DEVELOPMENT.md`. Status and open points per driver: `docs/wechselrichter-status.md`,
  the single source of truth for users (no other doc keeps its own list); the
  release path for a new driver lives in `docs/DEVELOPMENT.md`.
- **Not-Aus** (`GUARD_EMERGENCY_IMPORT_KW` = 1 kW, `GUARD_EMERGENCY_IMPORT_RUNS`
  = 3): without the old grid-import watchdog, discharge would be unsecured if
  the grid sensor misreads or the house load sits permanently above the
  discharge power (buying power to sell it cheaper). Blocks discharge until
  the slot changes.
- **A driver's `True` is not proof of effect**: it only means the writes were
  acknowledged. Grünbach, 21.09.2026: from 18:15 to 20:00 the executor
  commanded 1.26 kW of discharge, partly with successful confirmation — the
  battery delivered 0.2–0.6 kW (the house load) and nothing reached the grid
  for 1¾ hours. **Guard 3** (`GUARD_WIRKUNG_*`) asks the question nobody was
  asking: measured output below half the setpoint *and* more than 0.3 kW
  short, over 6 runs → `async_release()` and a fresh command on the next run.
  Both thresholds must break together (the ratio alone trips on noise at small
  setpoints, the absolute gap alone never trips at large ones), the target SOC
  is exempt (an emptied battery is a fulfilled command, not a missing one),
  and after `GUARD_WIRKUNG_MAX_NEUVERSUCHE` per slot it stops and says so
  instead of flapping between stop and command.
- **Write failures need a brake and a reason.** After a failed write
  `_written_*` keeps the last CONFIRMED value while the setpoint drifts on, so
  the difference clears the deadband and *every* run rewrites — one rejected
  register value became 1258 failed writes in a day. `EXECUTOR_WRITE_RETRY_MAX_RUNS`
  caps a doubling backoff, keyed on the intent that failed (**not** on
  `_active_kind`: that is `None` after a failure, which would look like a state
  change and disable the brake in the only case it is for). The reason travels
  via `InverterBase.last_write_error`, set by each driver where it arises
  (`_fehler()` / `_erfolg()`), and reaches the telemetry both in the context
  and in the `message_hash` — two causes of the same action must not
  deduplicate each other away.
- **PeakShare is an input, not an actor**: the demand forecast feeds the price
  function; it no longer computes a discharge window. Hourly values suffice —
  `opt()` resamples to 15 min itself (hourly means deviate ≤ 5 %, no time
  shift). Refreshed every 30 min, because when fetched only at startup the
  timestamps age into the past within a day and the surcharge goes silent.
- **Heizstab (heater)**: A Fronius Ohmpilot as a second sink. Since
  2.1.1-dev2 it is a **valued LP variable** (`heater_p` ≤ `discard_p` in
  `chamo/model_lp_highs.py`, objective += heat × `heizstab_waermewert`, capped per slot
  by `heizstab_max_kw` and per calendar day by `heizstab_budget_kwh` from
  buffer volume × (max temperature − measured temperature)). **Hard bound since 2.1.1-dev25: `heater_p` ≤ PV production − house load/η per slot — the battery never feeds the heater.** Without it the LP fed the house from the battery and the heater from PV (Grünbach 14.09.2026: 3.38 kW heat next to 2.02 kW discharge), because it valued the stored kWh only at the feed-in price. The executor mirrors this: planned heat in a slot that also plans discharge is not executed (`_heizstab_plan_kw`). With heat value
  > feed-in price the model deliberately curtails feed-in in favour of the
  buffer; without volume or heat value it falls back to "heater takes what
  is curtailed anyway" (`_heizstab_plan_kw` from the `discard` column).
  **Execution follows the plan, bounded by the measurement** (2.1.1-dev7):
  the executor hands the running slot's `heizstab` kW to `regeln(plan_kw=…)`,
  which regulates on "export ≈ 0" but never above the planned value — weaker
  PV than forecast lets the setpoint fall back instead of burning grid power.
  Below the export limit the setpoint rises only by the **measured** surplus
  (≤ 0.5 kW per run, `naechster_sollwert(tasten=False)`) and settles at 0.3 kW
  export — the fixed 0.5-kW step there produced a limit cycle with grid import
  every second run (Grünbach 14.09.2026, fixed 2.1.1-dev26); at the export
  limit the fixed step stays (curtailment hides the surplus). A single missing
  grid reading holds the last setpoint for one run
  (`HEIZSTAB_NETZ_FEHLT_HALTEN_LAEUFE`), the second in a row means 0. **Measured battery
  discharge (> 0.1 kW) counts as grid import** for the heater
  (`HEIZSTAB_BATTERIE_ENTLADUNG_TOLERANZ_KW`): the battery covers a PV drop
  so fast that the grid meter stays at ≈ 0 and the "export ≈ 0" rule sees
  nothing — Grünbach 25.09.2026, 5 min of 3–3.8 kW discharge into the heater
  with the setpoint parked in the dead band. Battery *charging* does not count
  as surplus (that share belongs to plan and cap). Actual
  power > 2 × `heizstab_max_kw` counts as no reading (int32 read error).
  `compute_heizstab_kw` resolves the entry's OWN controller — by config-dict
  identity, else by Ohmpilot host (two entries on one instance). Only a release
  with reason "Normalbetrieb (Batterie voll)" counts as a saturated battery for
  the surplus share; a release for house-discharge does not.
  A stale plan (> 15 min, same check as the inverter part) counts as no plan.
  Without planned heat the surplus rule at the export limit applies (up in
  0.5-kW steps because curtailment hides the true surplus, down by half the
  measured gap per run after one settling run, the full gap at once on grid
  import — `HEIZSTAB_RUECKNAHME_ANTEIL`), shared with the battery by SOC.
  Never during a forced discharge, never in mode Aus ("Optimierung aus heißt
  Heizstab aus"). Minimum temperature = comfort guard: by default priority
  over feed-in (export ≈ 0, never grid or battery power); with
  `heizstab_netzbezug` (opt-in) full power from anywhere while the executor
  releases a planned discharge. `heizstab_sperr_entity` blocks the heater
  while a second heat source runs (unreachable entity = not blocked).
  Requires the Ohmpilot to be **decoupled from the Gen24**. House load,
  consumption profile, Guard 2 and the balance all subtract the heater
  (`compute_heizstab_kw`; bilanz column `heizstab`). **Every PV-fed kWh into
  the buffer counts at the full heat value** — the former "temperature of the
  other heat source" (Zusatzwärme) distinction was removed in 2.1.1-dev6
  because it contradicted the plan. Config keys `heizstab_*` live in their
  settings tab **Verbraucher** (shared with the wallbox); host/port/max/enabled trigger a full reload,
  the rest hot-reload. Foreign control (a second writer on the Ohmpilot) is
  detected after 3 min of "draws more than set"; the opposite case ("delivers
  less than set" for 2 min, `folgt_nicht`) is detected too. Both are shown in
  the status card. The heater's measured power reaches the status card through
  the Hausverbrauch sensor's attributes, not its own entity: that card must
  show one point in time (see **Status card** below).
- **The plan says why (`slot["grund"]`, 03.11.2026)**: `schedule._gruende_eintragen`
  writes a short German reason into every slot that a demand of
  `forderungen.py` explains — grid charge for a mandatory demand (Mindestladung,
  Spitzenreserve) or because it is cheap (`ersetzt_preis`), with the binding
  meter limit (`netz_begrenzung`: Spitzenkappung or Netzgrenze); "Hält
  Ladung für …" only where the plan sits **on the effective demand** (after
  `opt()`'s own reachability cap — the plan below the raw demand means the
  cap bound, not the demand), with the lowered value at the plan edge or
  "erreichbar sind x %"; and the Spitzenreserve of now (a raised floor, not a
  demand). No field otherwise — pure price decisions are not explained (that
  would need the duals). `plan_action` hands it on as `PlanAction.reason` for
  charge_limit / grid_charge / discharge (a release keeps its own reason, the
  status text is built from it) → `plan_grund` in the status card and the
  activity log; the panel shows it in the schedule tooltip (`data-grund`). Plan
  termine (`ladeziel`, `netzladen_abend`) carry `gefordert_pct` and, when
  lower than the target, `abgesenkt` = `planungsrand` | `erreichbar`; the SOC
  chart marks Ladeziel (blue circle) and Mindestladung (purple diamond).
- **Status card — one point in time**: PV, battery, grid and Hausverbrauch are
  computed together every 30 s; the heater pushes its own value every 10 s.
  Reading the four entities separately put three different timestamps in one
  card and the balance did not add up (Grünbach, 14.09.2026: 72 % of samples,
  up to 5 kW off). The panel therefore reads PV/battery/grid/heater from the
  **attributes of the Hausverbrauch sensor**, which reads them in one go, and
  the Hausverbrauch value from its state. `bilanz_unvollstaendig` marks the
  case where the formula went negative and was clamped to 0 — that 0 is a
  limit, not a measurement. Any new value on that card belongs in the same
  attribute set — the energy-flow tile's day totals too: `tag_pv_kwh` /
  `tag_bezug_kwh` / `tag_export_kwh` come from `EnergieBilanz.tageswerte()`
  (plain sums over the running balance day, no valuation), unrecorded
  attributes; the first PR draft read them from `get_bilanz`, up to a minute
  older than the power values beside them.
- **Consumption Profile**: Hourly averages from recorder in two groups — `wt` (Mon–Fri unless a holiday) and `we` (Sat, Sun, every holiday) — over a rolling window (default 4 weeks), trimmed mean. Two groups instead of seven weekdays give ~20 instead of 4 support values per weekday hour (`coordinator.py` docstring).
- **The Hausverbrauch backfill must compute exactly what the live sensor
  computes, and it fills gaps only.** It runs on every start and rebuilds
  hourly statistics from the source sensors (`power_readings.backfill_stunden`).
  Until 23.09.2026 it overwrote the whole lookback window — and it had
  forgotten the heater: the sensor measured 0.69 kW, the statistic said
  4.48 kW (Grünbach 15.09., 13–14 h), the profile learned 23.5 instead of
  10–13 kWh/day. The EMMA sign bug was the same pattern. Hours that already
  have a statistic now stay; a formula change bumps `BACKFILL_FORMEL`, which
  rewrites the window once per entry (Store `…_backfill`). **Units:** the source statistics are requested with `units={"power": "kW"}` — without it HA returns them in the sensor's *display* unit, which can differ from the stored one; formula 3 applied the metadata factor (W → 0.001) on top of values HA had already converted and wrote hourly house load 1000× too small (Traun 28.09.2026: profile 0.02 kWh/day, plan without house load). The state-history fallback uses the state's unit (`history_faktor_kw`).
- **Dual Update Timers**: Slow sensors (profile) every 15min, fast sensors (forecasts, battery, Hausverbrauch) every 1min. Hard-wired since v26 — the former config keys `update_interval_fast_min`/`update_interval_slow_min` are removed by migration.

### Wallbox / Ambibox (read-only, step 1)

`wallbox_type` selects the driver the way `inverter_type` does; currently only
`ambibox`. Configured **exclusively in the settings** (tab "Wallbox", expert
mode only) — deliberately not in the wizard: the car is an accessory, not a
prerequisite for the schedule.

The vehicle is shown **inside the status card** (`_renderAutoZeile`), not in
a card of its own — it belongs to the plant's current state. The panel reads
the *Auto* sensors rather than calling a WebSocket command: the controller
writes them on every poll and the panel is subscribed, so the display is live
without any polling of its own.

Panel layout (12/2026): the car's **power** is shown like the heater's — a
value **Auto** in the value grid (`_autoHlv`) and an **Auto node** in the
energy flow (`_autoFluss` → `_renderEnergyFlow(…, auto)`), both in
`AUTO_FARBE` (violet; blue is the house). The node sits top left, mirroring
the heater: PV→Auto a short horizontal, grid↔Auto a short vertical above the
grid node (title above the circle), Auto→Haus (V2H) a diagonal drawn only
while it flows; the day totals move to the bottom left when the node is
there. Decomposition: car after the heater and before the home battery for
PV, before the battery for the house when feeding back, grid shares capped
so no grid kW counts twice; without a wallbox the output is byte-identical
(`tests/js/energiefluss_auto.test.mjs`). The status card's **Auto box**
(`_renderAutoZeile`) carries no power: SOC and session state in the head,
bar with the departure target, kWh; with „Auto als Batterie"
`_autoBatterieZeile` adds the rows Automatik and Abfahrt — the departure
chips open via „ändern" (`_autoAbfahrtOffen`, closed again after a
successful set) and are open by themselves without a valid future departure
or while a time is being typed; `_autoTestHinweis` is only a hint with
„Beenden" while a manual test runs. Value grid and flow
read the power from `hausAttr.auto_leistung_kw` (one point in time, see
**Status card**), the `auto_ladeleistung` sensor only as fallback. The
**manual test lives in the settings** (tab Wallbox, card „Testbetrieb",
`_autoTestbetriebKarte`, expert mode). The settings page does not re-render
on hass updates, so `_setHassInner` calls `_autoTestbetriebAktualisieren()`
when the `auto_status` state object changes: it rewrites only the card's
`[data-auto-testbetrieb]` container, and while the form is shown before and
after only `[data-auto-test-rest]` (buttons, hints, „Letzter Test beendet")
— the form node stays, so unsaved values, focus and caret survive
(`tests/js/wallbox_testbetrieb_live.test.mjs`).

**sidOS leads its own charge (16.12.2026, `tests/test_ambibox_sidos_fuehrt.py`).**
`auto_verfuegbar` needs Control Mode 1 („Voll steuerbar“); with 2
(„Nur begrenzbar“, seen with ISO 15118-2) the box ignores the ESS setpoint
and charges by its own logic. `async_auto_aus` starts a Nachlauf only if
the automatic wrote a non-zero setpoint within `AMBIBOX_NACHLAUF_S`
(`_auto_nicht_null_um`) — not merely because power flows. The Nachlauf ends
without a hard stop as soon as a fresh read shows Control Mode ≠ 1. Why:
Ansfelden 16.12.2026 — a pause ended an automatic that had been at „ruhe“
for 80 min, the Nachlauf saw sidOS's tariff charge (10.4 kW) and sent Stop
Charge; the car stuck at 56 %, the box went to „Fehler“ and wanted a
replug. The genuine run-on (13.12.2026, Control Mode 1) still hard-stops.

**Entladen erlauben (`ambibox_entladen`, 18.12.2026, default off,
`tests/test_ambibox_entladen.py`).** One switch for every discharge of the
car: manual test and „Auto als Batterie“ (`controller.entladen_max_kw` → 0
without the switch in `_auto_fuer_plan` and `_auto_schritt`, so no
`plan_beitrag` and no „haus“ mode; with it the manual test's chain — smaller
of EV/ESS block, else 11 kW — so a DIN-70121 car without a reported discharge
power still counts). Second guard: `async_auto_setzen` turns a negative
setpoint into 0 „ruhe“ without the switch; `update_config` and the keepalive
end a running discharge (test or „haus“) when the switch goes off. The status
card hides the departure row without the switch (it only feeds
`plan_beitrag`). Off: the panel hides the discharge button
and the „Hausverbrauch decken ab“ slider (kept hidden in the DOM, clamped
between min and max, because save checks min ≤ haus ≤ max); turning it off
during a discharge test ends the test (`update_config`). On: discharge is
tried **regardless of the protocol** — the Ambibox's „Force Discharge“
discharges cars that negotiate only DIN 70121 (vendor, 18.12.2026; a plant
with a DIN-70121 car whose discharge test was refused). `bidirektional_faehig`
no longer blocks anything; it only drives the red warning at the button
(„Entladen (ohne Freigabe)“, short `ENTLADEN_FOLGEN`) and the activity note „Fahrzeug ohne
Rückspeise-Protokoll“. The settings show the hazard warning
(`ENTLADEN_GEFAHR`) while the switch is on. Profile telemetry carries the key.

**Auto als Batterie (Beta, `auto_batterie`, `ambibox/auto_batterie.py`)**
— Harald/Sommer idea, interim version (decision 12.12.2026). Car "present" =
connected, steerable, SOC and ESS block (`auto_verfuegbar`). Operator
decisions (13.12.2026): Mindestladung, Ladeziel and reserve count the home
battery only; the car never exports and never charges the home battery; its
grid charge below the minimum has priority at the meter limit; the home
battery never feeds it. Hence the car is **not** part of the LP battery
(until 2.1.104 it was — window added to capacity/free/power in `HAConfig`,
split LIFO after `opt()`): its usable content above `auto_haus_ab_pct`
(`plan_beitrag`, × `ENTLADE_WIRKUNGSGRAD` 0.9, only with `entladen_erlaubt`,
only mode Ein without pause) lowers the house load `opt()` sees
(`HAConfig._auto_abziehen` → `haus_deckung`: earliest deficit slots first, at
most `consumption − PV·η` **on opt()'s interpolated raster** — on the support
points alone the interpolation crossed the PV and the LP exported car energy;
until departure). Slots carry `auto_p`/`auto_kwh`; `consumption` is the rest
(balance PV + battery + grid holds). Free room in the car is unknown to the
plan. A departure already past counts as unknown (`abfahrt_abgelaufen` in
`info`). Below `auto_min_pct` `netz_bedarf` gives kW until min + 1 % →
`ScheduleInputs.auto_netz_kw/_bis` → `Vorgaben`, added to the house load in
`Forderungen.netz_begrenzung`. Executor `_auto_schritt` (after the heater, its
added setpoint `_heizstab_zuwachs_kw` is taken off the export): Aus/pause
first, then a switched-off/invalid setting ends a running automatic; grid
charge is first decided without asking (`vorab`: box minimum power, room
under the limit) and only a result „netz“ requests anything — else the cap
flipped every 30 s for a car that could not charge (review 15.12.2026); it
waits during a forced discharge, and for cap drivers until the cap step of a
run has capped the home battery to house-only and the write was confirmed
(`_auto_netz_angefragt` → `_auto_entlastung_kw` → `_auto_deckel_haelt` →
`_auto_deckel_lauf`, also outside the reserve with Spitzenkappung on);
without a cap only while the battery does not discharge — also before the
first start (20 runs blocked if it discharges while charging). During a
home-battery grid charge the car has priority: it records its wish
(`_auto_netz_vorrang_kw`), `_apply_grid_charge` makes room in the next run
(subtracts max(`_auto_netz_last_kw`, wish)), and until then the car takes
only the room beside the written command. One meter limit for both
(`_zaehlergrenze_kw`): `netzladen_netzgrenze_kw` and Spitzenkappung − 0.3 —
with the battery stage, or with the bare switch as soon as the car charges
from the grid. During a forced discharge the surplus branch rests too
(SMA/Victron export looked like surplus). `plan_action._ohne_ueberschuss`
counts a slot with `auto_p` as without surplus (PV·η stays in
`consumption`, PV DC is always a hair above). `_auto_abziehen` leaves
`AUTO_DECKUNG_REST_KW` (1 W) of the deficit, so a covered slot is clearly a
deficit for `pv_enden` (±1e-17 moved the Ladeziel termin to sunset). „Haus decken“ regulates on the meter (`ist − export −
battery − 0.1`), on ≥ 0.4 / off < 0.2 kW; surplus „hold at the minimum power“
only without import and battery discharge. Controller
`async_auto_setzen` / `async_auto_aus` (0 W + Nachlauf); the manual test
has priority. A setpoint of 0 does not end a running Nachlauf (only ≠ 0
takes over) — the executor's „ruhe“ cut every afterrun within 30 s and the
hard stop never came.

**Manual test (`ambibox_manual`)** is a second write path. Since 2.1.101 it
writes to sidOS's **ESS block** (holding 4000 + 100·n: Target Power, Wake Up;
input 6000 + 100·n with the `ESS State`), not to the EV-charger block (holding
3000). The setting `ambibox_steuerweg` (`ess` / `evcharger`) existed in
2.1.101–2.1.102 and is gone (operator decision 12.12.2026); `save_config`
drops a stored key, and without an ESS block the start is refused.
Why: Sommer, 12.12.2026 — via 3000 the car charged, but sidOS showed mode
„Inactive“ and kept its own logic running; Solar Manager writes the ESS block
and the box shows „Externe Steuerung“ with its own buttons locked. The stop writes 0 W
and starts a **Nachlauf** (`_nachlauf_schritt`, keepalive tick): 0 W rewritten
until sidOS reports `ESS State` 0 with no power flowing, at most
`AMBIBOX_NACHLAUF_S` (180 s); still ≥ 0.5 kW after 20 s on two ticks →
EV-block 0 W + `Stop Charge` once, activity entry, telemetry `ambibox_test`
`nachlauf`; a new test cancels it, shutdown during it stops hard. Why:
Ansfelden 12.12.2026 — after the stop of an 8-kW test the box charged on at
9.8 kW for ~1 min in state 3 „Laden nach Tarif“ (which is what the Ambibox UI
shows while we lead). A Nachlauf that expires after the box ran on
(`_nachlauf_treffer` ≥ 1) or never read quiet (`_nachlauf_ruhig`) reports:
activity entry, `_manuell_fehler`, telemetry `ambibox_test`/`nachlauf_offen`.
A failed start write also writes 0 W and starts a Nachlauf (the telegram may
have arrived). The vendor PDF (v1.3.0) is not in the repo. Someone standing at
the car starts charging or discharging at a chosen power for a chosen time;
the schedule never touches the wallbox. Three safeguards hang on that path,
because the device's behaviour is unknown: the setpoint is rewritten every
`AMBIBOX_KEEPALIVE_S` (unknown watchdog), it expires on its own after at most
`AMBIBOX_MANUAL_MAX_MINUTES`, and unloading the integration stops it. Entry is
refused without a plugged-in car, with `Control Mode = 0`, and for discharge
without the switch `ambibox_entladen` (below). An optional target SOC (`bis_soc_pct`, 1–100) ends the
test in the keepalive at the measured car SOC (charge ≥, discharge ≤) via
`async_manuell_stopp("Ziel-Ladestand erreicht …")` — no telemetry, it is the
wanted end; with a target the time cap is `AMBIBOX_MANUAL_MAX_MINUTES_ZIEL`
(480 min, the panel's empty duration), start is refused with an unknown or
already reached SOC, and a SOC that drops out mid-test does not abort but
caps the rest at `AMBIBOX_MANUAL_MAX_MINUTES` from the dropout (`_manuell_ende`,
status `manuell_soc_fehlt`). A running test also ends when the box gives up
(`_box_gibt_auf`): session state 9 „Fehler“ or `Control Mode = 0` — at once
if the box reported fine since the start, otherwise only after
`AMBIBOX_RICHTUNG_ANLAUF_S` (a read right after the start may be the state
from before). Sommer, 11.12.2026: the box went to „Fehler“ 53 s into a 10-kW
discharge test and the test kept writing for an hour. Every abort by the box
(and by the opposite direction) goes to the telemetry as `ambibox_test`
(`message_hash` = `box_fehler` / `nicht_steuerbar` / `gegenrichtung`,
threshold 1 in the backend).

Review fixes 12/2026 (`tests/test_ambibox_review_fixes.py`): a start clears
„Auto als Batterie“ (no 0 W — after the test it restarts with a fresh
executor value), is refused while a test runs or without a fresh read, and is
serialised against stop/keepalive/afterrun via `_start_laeuft` /
`_befehl_nr` (a stop during the start's awaits takes the setpoint back).
SoC or capacity 0.0 = not reported (None). The afterrun counts only reads
made after its grace (`_lese_nr`/`_gelesen_um`); the hard stop retries until
acknowledged, and at unload/reload it only goes out if 0 W was not confirmed
or the afterrun already saw the box run on. The auto setpoint has an age
limit (`AUTO_SOLLWERT_MAX_ALTER_S` = 120 s, telemetry `auto_batterie`/
`veraltet`); a missed read is tolerated for 45 s, a missed ESS block twice.
Modbus: `timeout=2, retries=0`, side blocks only on the open connection,
overlapping read/keepalive runs are skipped, write errors count in
`write_failures` (not `read_failures`), telemetry carries `last_error_art`
only, after 3 failures in a row. `status()` has no host/port. The aborted-setup
cleanup shuts the Ambibox down (`data["ambibox_takte"]`).

**Protocol:** every status change of the box (`_signatur`: reachable, car
plugged in, session state, control mode, direction, error flags, replug —
not power or SoC) becomes an activity-log entry „Wallbox: …“ (filter
„Wallbox“ in the panel, wired via `set_beobachter` in `__init__.py`), plus an
INFO line with the raw codes in the HA log; a box error is a WARNING with
`rohregister()`. Start and end of each manual test are logged too.

Three questions remain open, none of which the vendor document answers — the
manual test exists to settle them at the device:

1. **Watchdog** — how long does a `Target Power AC` setpoint stay valid without
   being rewritten? Unknown; 10 s (`AMBIBOX_KEEPALIVE_S`) — 30 s left gaps of 10–15 s every minute on the Skoda; tight enough for any usual
   watchdog.
2. **Sign convention** — the document does not fix it, and evcc's driver (not
   MIT-licensed, do not copy) treats setpoint and measurement in opposite
   directions. Two consequences: the controller derives the *displayed*
   direction from `Battery State` (SLEEP/IDLE/CHARGE/DISCHARGE) and keeps
   power as a magnitude, and the *setpoint* sign is a setting
   (`ambibox_charge_sign`, default "negative = charge") instead of a
   hard-coded guess.
3. **Coexistence** — sidOS optimises on its own (`ESS State`). What happens
   when we write at the same time is undocumented; the Ohmpilot/Gen24 case
   showed how that ends.

### Heizstab im Optimierungsmodell (2.1.1-dev2)

> **Achtung, Upstream-Divergenz:** Mit dieser Änderung ist `chamo/model_lp_highs.py`
> nicht mehr Haralds unveränderter Stand. Das LP hat seitdem eine
> Entscheidungsvariable (`heater_p`), zwei Nebenbedingungen (Kopplung an
> `discard_p`, Pufferbudget) und einen Term in der Zielfunktion mehr. Bei
> jedem Abgleich mit Haralds Original ist dieser Block gesondert zu
> behandeln; alles andere im Modell ist unangetastet.

Bis dahin war `discard` in der Zielfunktion nichts wert: Das Modell regelte
ab, wenn es musste, und der Heizstab bekam den Rest nachgelagert zugeteilt
(`_heizstab_plan_kw`). Damit konnte es abends entladen, obwohl dieselbe
Kilowattstunde am nächsten Tag im Puffer mehr gebracht hätte.

Jetzt wird `discard_p` in `heater_p` + `spill_p` aufgeteilt, und `heater_p`
geht mit dem Wärmewert in die Zielfunktion. Zwei Deckel begrenzen ihn:
`heizstab_max_kw` je Slot (was physikalisch durchpasst) und
`heizstab_budget_kwh` **je Kalendertag** (was der Puffer noch aufnimmt) statt
eines zweiten Speichers mit Zeitverlauf. Das Budget kommt aus der gemessenen
Puffertemperatur (`HeizstabController.puffer_budget_kwh`, 1,163 Wh/(L·K)) und
wird bei jedem Planlauf neu gebildet: Es schrumpft, während der Puffer warm
wird, und gibt die Abendentladung von selbst wieder frei.

Die Tagesschranke ist seit 2.1.1-dev17 wichtig (vorher eine Summe über den
ganzen Horizont): Der Puffer ist kein Vorrat, der einmal gefüllt wird — über
Nacht kühlt er aus und wird leergezapft. Mit einer Schranke über 48 Stunden
sparte das Modell die Kapazität für den sonnigsten Tag auf und ließ die Wärme
heute liegen, obwohl sie bis dahin ohnehin verloren geht. Für den laufenden
Tag stimmt die Schranke exakt (gemessene Temperatur), für die Folgetage ist
sie eine Annahme, die jeder neue Planlauf korrigiert.

**Alles davon hängt an drei Bedingungen** — Leistung, Wärmewert *und* Budget
müssen größer null sein. Fehlt eine, wird im LP nichts aufgebaut und das
Modell ist strukturell identisch zu vorher (Regressionstest
`test_ohne_heizstab_identisch`). Das ist bewusst so: Ein unbegrenzt bewerteter
Heizstab würde jede Entladung dauerhaft blockieren.

`heizstab_sperr_entity` sperrt den Heizstab, solange eine zweite Wärmequelle
(Holzvergaser, Kessel) den Puffer selbst heizt — an zwei Stellen, weil eine
nicht reicht: sofort im Controller (`regeln()`, noch vor der
Mindesttemperatur) und im Plan (Budget 0). Eine unerreichbare Entität gilt
als „frei": Ein ausgefallener Sensor soll den Heizstab nicht unbemerkt
stilllegen.

## Config Flow & Onboarding

The config flow is a single-click setup that creates a config entry with `setup_complete=False`. Full configuration happens through the sidebar panel (`/eeg-optimizer`), which provides:

Wizard steps (`RENDERERS` map in the panel — the step methods are called
dynamically by name, so they look unreferenced to a grep). Steps 1–3 are the
sensors (assigned once), steps 4–6 are the parameters:

1. Willkommen — prerequisite checks (inverter integration installed?)
2. Wechselrichter — type selection, auto-detection / Modbus probe, power
   sensors (PV / battery / grid, directional pairs for Fronius & SMA)
3. Batterie — SOC sensor, capacity (sensor or manual, per-device for Huawei
   Master/Slave)
4. PV-Prognose — forecast source (Solcast / Forecast.Solar / **Eigene
   Berechnung**). Solcast and Forecast.Solar take two mandatory forecast
   sensors (expert mode: day 3–7 sensors); "eigen" takes the plant instead:
   a surface table (`pv_flaechen`: name, kWp, tilt, compass azimuth, up to
   8 rows, add/remove, direction label next to the azimuth), the loss
   percentage and a "Prognose berechnen" button (`probe_pvprognose`, works
   before anything is saved). The surface inputs carry `data-flaeche` /
   `data-key` / `data-scope` instead of `data-field`, because the settings
   save re-reads every `data-field` flat and a list does not fit; the same
   renderer (`_pvPrognoseFelder`) serves the settings card in **Prognose**.
   Leaving the step pre-fills `pv_peak_kwp` with the kWp sum when empty.
   Pre-selected when neither forecast integration is installed. Each row
   also has an optional "Grenze (kW)" (`max_kw`, the AC limit of that
   surface's own inverter). The wizard's "Prognose berechnen" runs before
   the AC limit is known (it is asked one step later) and says so under
   the result; the settings preview and the live provider always clip.
   The step also carries the **Prognosevergleich** feature card; with the
   switch on and a foreign source steering, the surface table appears
   below it. Settings tab **Prognose** mirrors this step: the "PV-Prognose"
   card with the steering source as the wizard's three cards in compact form
   (`select-settings-forecast`; only a real switch fills the
   Solcast/Forecast.Solar sensors from detection), the sensors as pickers
   collapsed under "Prognose-Sensoren" (kept in the DOM with display:none,
   because the save re-reads every data-field; open by itself while a
   mandatory one is missing), in expert mode also Solcast's today/day 3–7 sensors — the one exception
   to "sensor mappings are wizard-only", because a source switch is useless
   without them — and reloads on save), plus the same feature card; the
   surface table appears there when the own forecast steers *or* runs as
   the comparison source
5. Anlage & Batterie — AC power limit, PV peak power (both mandatory, checked
   in the wizard *and* on save), export limit, battery power limit, minimum
   state of charge, maximum state of charge (always visible, no toggle —
   100 = charge to full, the value alone carries the state since v27)
6. Tarife & Gemeinschaft — base tariff (manual, OeMAG published month, OeMAG current-month estimate, spot with cent and/or percent fee, aWATTar SUNNY monthly tariff with contract variant, or Energie AG „Team Sonne Float“ (published or estimated, with discount and price variant); manual also takes a
   night rate `schedule_feedin_price_night`), consumption price, community
   shares/prices/weights, demand source PeakShare forecast or fixed acceptance
   quota (`eeg_demand_source`; quotas per community, day mandatory in quote
   mode, name becomes free text). The base tariff's night window belongs to the
   source „Fester Wert“ only (the other sources have no night rate); each
   community has its own window. Only whole hours count — the planner reads
   the hour of the time field (`_stunde_aus_zeit`). Second community collapsed
   behind a button; expert mode: battery aging cost
7. Zusammenfassung — with the checkbox „Steuerung nach dem Fertigstellen
   einschalten“ (`steuerung_einschalten`, pre-checked, only for steered
   drivers). It is a one-off operating decision, not a setting: stripped from
   the saved config; after the reload `_modusEinschalten()` sets the select to
   Ein (retried, since the select restores its last state during the reload).
   Without it a fresh install stays on **Aus** (`select.py`) — the member guide
   promised steering that never happened

Settings live in up to eight tabs (Verbraucher, Wallbox and Netzladen only in expert mode): **Tarife**, **Anlage** and **Prognose** are exactly the
parameter wizard steps (same field renderers, `settings_` prefix); **Verbraucher**
holds the *Heizstab* card, expert mode only; **Wallbox** (own tab since
2.1.105, expert mode) holds `_wallboxFields` with *Auto als Batterie*
(`_autoBatterieFelder`: one 0–100 % bar with three stacked `<input
type="range">` for min / Hausverbrauch-ab / Ladegrenze, clamped against their
neighbours in `_autoReglerEingabe` — with discharge allowed, Hausverbrauch-ab
stays ≥ 5 points above min (`HAUS_AB_ABSTAND_PCT` / `AUTO_HAUS_AB_ABSTAND`,
checked on save, old values raised at run time by `Einstellung.haus_ab_wirksam`:
with both at 50 % the car charged from the grid to 51 % and discharged into the
house again every 2 h, SolaX plant 18.–21.12.2026) — colours + legend + the car's SOC marker
redrawn in place by `_autoReglerSync` — no render while dragging) — **Netzladen**
(badged Beta on the tab, expert mode and `NETZLADEN_TREIBER` only:
`_netzladenFeld`, i.e. the switch, meter limit, minimum advantage and the *Mindestladung am Abend*; the
switch cannot be turned on while `bezugTarifLuecken` finds no cheaper purchase
price; guide `docs/guides/netzladen.md`) — the **purchase tariffs** live in tab
**Tarife** since 2.1.59, which has three cards **Einspeisung**, **Bezug** and
**Energiegemeinschaft**: `_bezugTarifFeld` (supplier fix/spot + markups, section
„Beim Laden aus dem Netz“ at the end of card Bezug) and `_gemeinschaftBezug`
(price + Ebene per community, below its feed-in fields), both for
`bezugTarifeSichtbar` = settings + `NETZLADEN_TREIBER`, no expert mode, because
the Spitzenkappung's grid reserve (for everyone) uses them too; sections are
set apart by `tarifAbschnitt` —
**Spitzenkappung** (badged Beta on the tab,
`_spitzenkappungFields`, for everyone: limit, minimum/maximum
reserve only for `SPITZENKAPPUNG_BATTERIE_TREIBER`, consumer list with
optional rated power; without a battery stage at least one consumer is
mandatory) —
`_heizstabFields` / `_wallboxFields`, settings only, not in the wizard (a
remembered `heizstab` tab maps to it); **System**
holds, top to bottom: (expert) profile lookback, **Dashboard** (hide cards
per device, `_ansichtKarte`), a read-only sensor overview (with the
restart-wizard button — sensor mappings are wizard-only by design), telemetry
opt-in, (expert) *Tagesbilanz* (`tagesbilanz_jetzt`), **Verlauf vergangener
Tage** (switch `bilanz_viertelstunden`), schedule archive and the expert-mode
switch. In the
settings, device-datasheet values (AC limit, PV peak, battery power limit) are
expert-only; in the wizard they are always visible. The settings use the full content width
(`.settings-wrap`, 900 px like the dashboard; it was 600 px and broke the
surface table in two rows); the surface table wraps on its **own** width
(`@container`, 6 → 3 → 2 columns), not the viewport's, because the HA
sidebar takes 0–256 px.

Dashboard notes: the **Einspeisung** card (below "Was deine PV bringt",
`_renderEinspeisungKarte` / `_einspeisungChart`) shows energy, not money —
apart from revenue per kWh (a ratio) it carries no € amount, so nothing
reads as a summand next to the balance card. One period at a time
(`chart-range` with `data-chart="einspeisung"`, pref `einspeisung_zeitraum`).
Bar details work by tap: the click handler maps the x position to the bar
(`svg[data-einsp-n]`), because a quarter-hour is 3 px wide on a phone and
`<title>` never shows on touch; for the same reason the "aus der Batterie"
definition is a visible note, not only a tooltip.
The **Bezug** card (below Einspeisung, `_renderBezugKarte` / `_bezugChart`)
is its counterpart for grid import, with cost — import × the quarter-hour's
frozen purchase price, which is a measurement, unlike the balance card's
model values. Both cards page through days, months and years
(`_chartDatumSetzen`, `datum` in the request) and share one loader
(`_ensureKarte` / `_loadKarte`: only while the card is shown **and** open;
the request's `zeitraum` is kept, since `{verfuegbar: false}` carries none and
an answer without it would be re-requested on every render) and one bar
skeleton (`_balkenRahmen` / `_balkenAchsen` / `_balkenSvg`) — a card only
draws its own bars. A past day shows quarter-hours from the archive
`…_bilanz_viertelstunden` (own `Store`, written once per day change, columns
instead of objects, Wh precision, ≈ 4 kB per day → < 2 MB at 400 days;
switch `bilanz_viertelstunden`, default on, hot-reloaded); days from before
it show the sum only. Dashboard cards can be hidden one by one (System →
Dashboard) — a **per-device** preference in localStorage (`ansicht_<id>`),
not a config key: a config save reloads the integration, needs admin rights
and would hide the card for everyone. The status card cannot be hidden.
The status card ends with the capacity-charge line
(`_renderSpitzeZeile`, below `_renderAutoZeile`): only "Bezugsspitze <Monat>",
the value and a chip when the Spitzenkappung acts — a tap jumps to the card
**Bezugsspitze & Spitzenkappung** (`_renderSpitzeKarte`, below Bezug, own
loader `_ensureSpitze`/`_loadSpitze` every 30 s while open, month paging via
`spitze-monat`; `_spitzeChart` reuses `_balkenRahmen`/`_balkenSvg` with
`fuss`; `_spitzeKappungBlock` shows battery and consumer stage,
`_spitzeTarifBlock` the collapsed tariff/switch-over facts). If the card is
hidden, the tap opens the sensor. The
value turns orange when the running quarter's projection exceeds the peak. It reads the two
leistungsspitze sensors, not the Hausverbrauch attributes — it is not part of
the one-point-in-time power set. During the executor's startup grace period (status
"Startphase — …") the status card shows only that hint — no setpoints,
reasons, warnings, or job line. The "Gesetzte Steuerwerte" card is gone
(2.1.24, also from expert mode — the user did not want it in the panel);
`get_control_state` stays as a WebSocket command for debugging.

Config entry version: 33 (migrations in `__init__.py`; v33 raises a saved `auto_haus_ab_pct` to `auto_min_pct` + 5 when discharge is allowed (min ≤ 95, max ≥ haus) — save_config checks the gap since 22.12.2026, an old value without it would block every save; v32 drops a saved `auto_kapazitaet_kwh` ≤ 0 — 2.1.104 stored the empty field as 0, and 2.1.105's range check then blocked every save; v31 drops a saved `energie_ag_abschlag` of 0 — the panel stored an empty field as 0 until 2.1.104, and 0 means „no discount“; v30 fills empty Solcast sensor fields once from the registry — platform `solcast_solar`, `schedule.SOLCAST_UNIQUE_IDS`, only with exactly one Solcast entry and source Solcast or eigen — because since 2.1.69 `_solcast_detailed` reads **only the configured sensors**: no registry siblings, no attribute search. Grünbach mirrors Traun's Solcast sensors via `remote_homeassistant`, and with empty fields the attribute search read Traun's series from 13.10.2026 on, also for the borrowed p10). The own forecast
added no migration: `pv_flaechen` / `pv_verluste_pct` are optional keys,
absent for every other source.

## Development Notes

- Tests in `tests/` directory, run with `pytest` (asyncio_mode=auto)
- Panel number fields where 0 means something else than „empty“ carry
  `data-leer="vorgabe"` (`leseZahl` then saves `""` and the backend takes its
  default) — without it an emptied field is saved as 0 (Energie-AG discount
  until 2.1.104). `_saveSettings` does not re-read `disabled` fields (server
  tariffs, sun night window).
- Panel tests in `tests/js/*.test.mjs` (Node's built-in runner, `node --test tests/js/<file>`; all of them: `node --test tests/js/*.test.mjs`, the bare directory fails on Node 24):
  `panel_harness.mjs` loads the real panel file into a `vm` context with DOM stubs
  and a fake HA connection whose replies the test releases one by one;
  `tests/test_panel_js.py` runs them under pytest (skipped without Node).
  `EEG_PANEL_DATEI=<path>` runs them against another version of the panel
- **Replay-Korpus** (`tests/fixtures/replay/`, `tests/test_replay_korpus.py`):
  anonymised real plans from plan archives, re-solved with today's code —
  as archived and in variants that switch on features on the real series
  (`replay_korpus.VARIANTEN`: Netzladen, Mindestladung, Spitzenreserve
  aus dem Netz, dark day, heater). Checked against invariants
  (`replay_korpus.verstoesse`), never against exact values: the LP often
  has several equally good solutions (> 1 kW apart, < 0.5 ct). Add plants
  with `python scripts/replay_korpus.py aufnehmen <plaene.zip> --kuerzel
  <treiber>-<x>`; review a fresh archive without committing it with
  `… pruefen <plaene.zip>`. A new incident → a new rule in `verstoesse`
  (plus a deliberately broken plan that trips it), not only a single test,
  and the plan that showed it into `FUNDSTELLEN` in the test (add it with
  `aufnehmen --eintraege`). Every plan runs as archived; the variants run on
  every third plan per plant plus all `FUNDSTELLEN` (`EEG_KORPUS_VOLL=1`
  runs all of them, ~4 instead of ~2 minutes).
  `_mit_spitzenreserve` mirrors `_spitzenreserve_fuer_plan` and the block
  after it in `async_collect_inputs` — change both together
- `pyproject.toml` configures pytest
- All UI strings in German (`strings.json`, `translations/de.json`), English fallback (`translations/en.json`)
- HA imports are guarded with try/except for test environment compatibility (stubs provided)
- The plan is computed and displayed in every mode; inverter commands are
  written only in mode "Ein" and only for a driver with
  `supports_schedule_control=True`
- Treat `chamo/` as upstream code: it is Harald Geyer's, and every line we
  change costs on every merge with him. Two divergences change the model
  (heater, blackout reserve) — both marked `LOCAL CHANGE`, both explained in
  `chamo/README.md`, both reported upstream; the former third (solver
  status, § 6) is upstream since 655fa48, a fourth is the Ladeziel hook (logic in
  `HAConfig.ladeziel`, `chamo/README.md` § 3), a fifth caps Harald's fixed
  end state (half full) at what PV alone can reach — without it a dark
  horizon with the battery below half had no solution (`chamo/README.md`
  § 4, `tests/test_endstand.py`), a sixth is the grid-charging hook
  (`c.netzladen`: per-slot lower bound of `dc_p`, the Ladeziel's own
  reachability with grid; logic in `HAConfig.netzladen`, § 5); the
  seventh — `battery_high2` clamped at 0 for batteries slower than 0.2 C
  (§ 7, `tests/test_batterie_unter_02c.py`) — was upstream from 01.12.2026,
  broke in his 5d3386b and is upstream again since 7a71955 (12.12.2026). Another one needs a reason of
  the same weight: the model is provably wrong, or an operator wish no
  parameter can express — and no parameter can express the fix.
  `tests/test_chamo_opt_highs.py` pins what hangs on the solver binding
  (consistent plan, loud infeasible, no solver log); the switch to his
  highspy version (2.1.97) and to his three-file structure (2.1.102) were
  each proven once over the replay corpus (`chamo/README.md`).
  `chamo/opt_test.py` and `timetableopt` are Harald's scripts (copied as they are), never imported
- Before deleting seemingly unused panel code, check for **dynamic** dispatch:
  `_renderStepWillkommen` … `_renderStepZusammenfassung` run through the `RENDERERS` map,
  `toggle-telemetry` / `forget-telemetry` are handled before the switch,
  `.toast-*` classes are assembled as `toast-${type}`, and `guide-alert`
  classes live in the generated guide HTML
- Config changes trigger full integration reload via `_async_update_listener`
- `__pycache__/` directories should be added to `.gitignore`

## Documentation Sync (docs/ ↔ Panel)

- `docs/guides/*.md` + `docs/images/**` are the **single source of truth** for the in-app guides ("Anleitung" dialogs in the panel)
- `scripts/build_guides.py` converts them to HTML fragments in `custom_components/eeg_energy_optimizer/frontend/guide/` (requires `pip install markdown`); the panel fetches these at runtime
- **Never edit `frontend/guide/*.html` directly** — edit the Markdown source and regenerate
- After changing any file in `docs/guides/` or `docs/images/`: run `python scripts/build_guides.py` and commit both sides
- CI (`.github/workflows/docs-sync.yml`) runs `build_guides.py --check` and fails on divergence
- Markdown conventions (alerts, secondary text, image paths) are documented in `docs/DEVELOPMENT.md`
- `docs/README.md` is the end-user entry page — keep it free of developer notes
- Installation docs (`docs/installation/`) exist only in `docs/` — they have no panel counterpart
