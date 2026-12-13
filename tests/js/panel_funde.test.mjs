// Funde aus dem Panel-Review (Dezember 2026): leere Zahlenfelder, gesperrte
// Felder beim Speichern, Fehler beim Fertigstellen, Warten auf die
// Integration, Abo für Nicht-Admins, WiNAP-Fenster, Tarifblatt-Link,
// Moduswechsel, Kartenanfragen und der API-Schlüssel im localStorage.
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  neuesPanel, warten, offen, speicher, gestartet, FakeVerbindung, FakeHass,
} from "./panel_harness.mjs";

// ── DOM aus dem gerenderten HTML ───────────────────────────────────────
// _saveSettings liest jedes [data-field^='settings_'] nach. Statt eines
// echten DOM baut das hier die Felder aus dem HTML, das der Reiter rendert.
const entities = (s) => s.replace(/&quot;/g, '"').replace(/&#39;/g, "'")
  .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

function attribute(roh) {
  const a = {};
  for (const m of roh.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) a[m[1]] = m[2] === undefined ? true : entities(m[2]);
  return a;
}

function datensatz(a) {
  const ds = {};
  for (const [k, v] of Object.entries(a)) {
    if (k.startsWith("data-")) {
      ds[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
    }
  }
  return ds;
}

function felderAus(html) {
  const felder = [];
  for (const m of html.matchAll(/<input\b([^>]*)>/g)) {
    const a = attribute(m[1]);
    if (!a["data-field"]) continue;
    felder.push({
      type: a.type || "text", value: a.value ?? "", checked: !!a.checked,
      disabled: !!a.disabled, dataset: datensatz(a),
    });
  }
  for (const m of html.matchAll(/<select\b([^>]*)>([\s\S]*?)<\/select>/g)) {
    const a = attribute(m[1]);
    if (!a["data-field"]) continue;
    const opts = [...m[2].matchAll(/<option\b([^>]*)>/g)].map(o => attribute(o[1]));
    const gew = opts.find(o => o.selected) || opts[0] || {};
    felder.push({
      type: "select-one", value: gew.value ?? "", disabled: !!a.disabled, dataset: datensatz(a),
    });
  }
  return felder;
}

function domSetzen(p, felder) {
  p._shadow = {
    ...p._shadow,
    querySelectorAll: (sel) => (sel === "[data-field^='settings_']"
      ? felder.filter(f => f.dataset.field?.startsWith("settings_")) : []),
    querySelector: () => null,
  };
}

const BASIS = {
  expert_mode: true, inverter_type: "huawei_sun2000",
  inverter_ac_limit_kw: 8, pv_peak_kwp: 10, discharge_power_kw: 5,
  schedule_feedin_source: "manual", schedule_feedin_price: 0.08,
  schedule_energy_price: 0.25, enable_peakshare: false,
  forecast_source: "solcast_solar",
  forecast_remaining_entity: "sensor.a", forecast_tomorrow_entity: "sensor.b",
};

function einstellungen(daten, reiter, { gemeinschaften = [], admin = true } = {}) {
  const p = neuesPanel();
  p.anfragen = [];
  p._hass = {
    states: {}, user: { is_admin: admin },
    callWS: async (m) => { p.anfragen.push(m); return { gemeinschaften }; },
  };
  p._config = { ...BASIS, ...daten };
  p._settingsData = { ...BASIS, ...daten };
  p._settingsTab = reiter;
  p._peakshareCommunitiesCache = ["BEG"];
  p._prerequisites = { solcast_solar: true, forecast_solar: true };
  return p;
}

const gespeichert = (p) => p.anfragen.filter(m => m.type === "eeg_optimizer/save_config");
const feld = (felder, name) => felder.find(f => f.dataset.field === `settings_${name}`);

// ── Fund 1/6: leere Zahlenfelder ───────────────────────────────────────

test("Energie AG: geleertes Abschlag-Feld geht als „Vorgabe“ (\"\") weg, nicht als 0", async () => {
  const p = einstellungen({ schedule_feedin_source: "energie_ag", energie_ag_abschlag: 0.02 }, "tarife");
  const felder = felderAus(p._renderSettings());
  const abschlag = feld(felder, "energie_ag_abschlag");
  assert.ok(abschlag, "Feld fehlt im Reiter Tarife");
  assert.equal(abschlag.value, "2");
  abschlag.value = "";
  domSetzen(p, felder);
  await p._saveSettings();
  const s = gespeichert(p);
  assert.equal(s.length, 1);
  assert.equal(s[0].config.energie_ag_abschlag, "");
});

test("Energie AG: eine gespeicherte 0 (kein Abschlag) steht als 0 im Feld", () => {
  const p = einstellungen({ schedule_feedin_source: "energie_ag", energie_ag_abschlag: 0 }, "tarife");
  const abschlag = feld(felderAus(p._renderSettings()), "energie_ag_abschlag");
  // Vorher leer — und das nächste Speichern machte daraus die Vorgabe 1,5 ct
  assert.equal(abschlag.value, "0");
});

test("Felder, bei denen 0 etwas anderes heißt als leer, tragen data-leer=vorgabe", () => {
  const faelle = [
    ["prognose", { forecast_source: "eigen", pv_flaechen: [{ name: "S", kwp: 5, neigung: 30, azimut: 180 }] }, "pv_verluste_pct"],
    ["anlage", { schedule_netzdienlich: true }, "schedule_netzdienlich_bonus"],
    ["netzladen", { schedule_netzladen: true }, "schedule_netzladen_vorteil"],
    ["wallbox", { wallbox_type: "ambibox", ambibox_host: "10.0.0.5", auto_batterie: true }, "ambibox_unit_id"],
    ["wallbox", { wallbox_type: "ambibox", ambibox_host: "10.0.0.5", auto_batterie: true }, "auto_netz_kw"],
  ];
  for (const [reiter, daten, name] of faelle) {
    const p = einstellungen(daten, reiter);
    const f = feld(felderAus(p._renderSettings()), name);
    assert.ok(f, `${name} nicht im Reiter ${reiter}`);
    assert.equal(f.dataset.leer, "vorgabe", name);
  }
});

test("Systemverluste: geleert → \"\" (Backend nimmt 14 %), nicht 0", async () => {
  const p = einstellungen({
    forecast_source: "eigen", pv_verluste_pct: 18,
    pv_flaechen: [{ name: "S", kwp: 5, neigung: 30, azimut: 180 }],
  }, "prognose");
  const felder = felderAus(p._renderSettings());
  feld(felder, "pv_verluste_pct").value = "";
  domSetzen(p, felder);
  await p._saveSettings();
  assert.equal(gespeichert(p)[0]?.config.pv_verluste_pct, "");
});

test("Rückblick 0 Wochen: Pflichtlücke statt leerem Verbrauchsprofil", async () => {
  const p = einstellungen({ lookback_weeks: 4 }, "system");
  domSetzen(p, [{ type: "number", value: "", disabled: false, dataset: { field: "settings_lookback_weeks" } }]);
  await p._saveSettings();
  assert.equal(gespeichert(p).length, 0);
  assert.ok(p._settingsFehler?.some(t => /Rückblick/.test(t)), JSON.stringify(p._settingsFehler));
});

test("Ambibox-Unit-ID 0: Pflichtlücke statt stummer 1", async () => {
  const p = einstellungen({ wallbox_type: "ambibox", ambibox_host: "10.0.0.5", ambibox_unit_id: 1 }, "wallbox");
  domSetzen(p, [{ type: "number", value: "0", disabled: false, dataset: { field: "settings_ambibox_unit_id", leer: "vorgabe" } }]);
  await p._saveSettings();
  assert.equal(gespeichert(p).length, 0);
  assert.ok(p._settingsFehler?.some(t => /Unit-ID/.test(t)), JSON.stringify(p._settingsFehler));
});

// ── Fund 3: gesperrte Felder ───────────────────────────────────────────

const EWA = {
  name: "BEG", verband_name: "Energiewende Ansfelden",
  tarif: {
    gueltig_ab: "2026-10-01", einspeisung_tag: 0.098, einspeisung_nacht: null,
    nacht: "sonne", bezug: 0.137, quelle: "https://www.ew-ansfelden.at/about-7",
  },
  fenster: [17, 7], naechster: null,
};

test("Speichern übernimmt keine gesperrten Server-Werte in die eigene Konfiguration", async () => {
  const daten = {
    enable_peakshare: true, peakshare_community: "BEG", peakshare_share_pct: 100,
    peakshare_price: 0.12, peakshare_price_night: 0.15,
    peakshare_night_start: "20:00", peakshare_night_end: "06:00",
  };
  const p = einstellungen(daten, "tarife", { gemeinschaften: [EWA] });
  p._renderSettings();
  await warten();
  const felder = felderAus(p._renderSettings());
  assert.ok(feld(felder, "peakshare_price").disabled, "Server-Satz nicht gesperrt — Testaufbau stimmt nicht");
  // Etwas anderes ändern, damit gespeichert wird
  feld(felder, "schedule_energy_price").value = "30";
  domSetzen(p, felder);
  await p._saveSettings();
  const s = gespeichert(p);
  assert.equal(s.length, 1);
  assert.equal(s[0].config.schedule_energy_price, 0.3);
  assert.ok(!("peakshare_price" in s[0].config), JSON.stringify(s[0].config));
  assert.ok(!("peakshare_price_night" in s[0].config), JSON.stringify(s[0].config));
});

// ── N4: Tarifblatt-Link nur mit http(s) ────────────────────────────────

test("Tarifblatt-Link: javascript:-Adresse vom Server wird kein Link", async () => {
  const boese = { ...EWA, tarif: { ...EWA.tarif, quelle: "javascript:alert(document.cookie)" } };
  const daten = { enable_peakshare: true, peakshare_community: "BEG", peakshare_share_pct: 100 };
  const p = einstellungen(daten, "tarife", { gemeinschaften: [boese] });
  p._renderSettings();
  await warten();
  const html = p._renderSettings();
  assert.match(html, /Tarif von Energiewende Ansfelden/);
  assert.doesNotMatch(html, /javascript:/);
  const gut = einstellungen(daten, "tarife", { gemeinschaften: [EWA] });
  gut._renderSettings();
  await warten();
  assert.match(gut._renderSettings(), /href="https:\/\/www\.ew-ansfelden\.at\/about-7"[^>]*>Tarifblatt/);
});

// ── Fund 9: API-Schlüssel ──────────────────────────────────────────────

test("Speichern leert keinen API-Schlüssel, der nicht mit der Konfiguration kam", async () => {
  const p = einstellungen({ schedule_energy_price: 0.25 }, "tarife");
  domSetzen(p, [
    { type: "password", value: "", disabled: false, dataset: { field: "settings_energy_agent_api_key" } },
    { type: "number", value: "30", disabled: false, dataset: { field: "settings_schedule_energy_price", unit: "ct" } },
  ]);
  await p._saveSettings();
  const s = gespeichert(p);
  assert.equal(s.length, 1);
  assert.ok(!("energy_agent_api_key" in s[0].config), JSON.stringify(s[0].config));
});

test("Nicht-Admin: Speichern fragt gar nicht erst, sondern sagt warum", async () => {
  const p = einstellungen({}, "tarife", { admin: false });
  domSetzen(p, [{ type: "number", value: "30", disabled: false, dataset: { field: "settings_schedule_energy_price", unit: "ct" } }]);
  await p._saveSettings();
  assert.equal(gespeichert(p).length, 0);
  assert.match(p._toast?.msg || "", /Administrator/);
});

test("Assistent-Fortschritt im localStorage ohne API-Schlüssel", () => {
  speicher.clear();
  const p = neuesPanel();
  p._wizardStep = 5;
  p._wizardData = { eeg_demand_source: "energy_agent", energy_agent_api_key: "ea_geheim", inverter_type: "sma" };
  p._saveWizardProgress();
  const roh = speicher.get("eeg_optimizer_wizard_state_v2");
  assert.ok(roh);
  assert.doesNotMatch(roh, /ea_geheim/);
  assert.equal(JSON.parse(roh).data.inverter_type, "sma");
  // Im laufenden Assistenten bleibt er
  assert.equal(p._wizardData.energy_agent_api_key, "ea_geheim");
});

// ── Fund 4: Fehler beim Fertigstellen ──────────────────────────────────

test("Fertigstellen: Ablehnung von save_config wird angezeigt", async () => {
  speicher.clear();
  const p = neuesPanel();
  p._wizardData = { inverter_type: "sma" };
  p._hass = {
    states: {},
    callWS: async (m) => {
      if (m.type === "eeg_optimizer/save_config") {
        throw { code: "unauthorized", message: "Unauthorized" };
      }
      return {};
    },
  };
  await p._finishWizard();
  assert.equal(p._wizardLoading, false);
  assert.equal(p._wizardData.setup_complete, false);
  assert.match(p._toast?.msg || "", /Speichern fehlgeschlagen: nur für Administratoren/);

  const q = neuesPanel();
  q._wizardData = { inverter_type: "sma" };
  q._hass = { states: {}, callWS: async () => { throw { code: "invalid_config", message: "Invalid Fronius Modbus host" }; } };
  await q._finishWizard();
  assert.match(q._toast?.msg || "", /Invalid Fronius Modbus host/);
});

// ── Fund 5: Warten auf die Integration ─────────────────────────────────

function wartendesPanel(zustand) {
  const p = neuesPanel();
  p.geladen = 0;
  p._loadConfig = async () => { p.geladen += 1; };
  p._loadActivityLog = () => {};
  p._subscribeActivityEvents = () => {};
  p._hass = {
    states: zustand ? { "select.eeg_optimizer": { state: zustand } } : {},
    callWS: async (m) => {
      if (m.type === "eeg_optimizer/get_config") return { setup_complete: true, entry_id: "e1" };
      if (m.type === "eeg_optimizer/get_entity_ids") return { entity_ids: { optimizer: "select.eeg_optimizer" } };
      return {};
    },
  };
  return p;
}

test("Warten auf die Integration: flache get_config-Antwort und Modus-Entität da → sofort laden", async () => {
  const p = wartendesPanel("Aus");
  await p._waitForOptimizer(0, false);
  assert.equal(p.geladen, 1);
});

test("Warten auf die Integration: Modus-Entität noch nicht da → weiter warten", async () => {
  const p = wartendesPanel(null);
  await p._waitForOptimizer(0, false);
  assert.equal(p.geladen, 0);
  const q = wartendesPanel("unavailable");
  await q._waitForOptimizer(0, false);
  assert.equal(q.geladen, 0);
});

// ── Fund 2: Abo des Aktivitätsprotokolls ───────────────────────────────

test("Nicht-Admin: kein Abo-Versuch für eeg_optimizer_activity", async () => {
  const conn = new FakeVerbindung();
  const hass = new FakeHass(conn);
  hass.user = { is_admin: false };
  const p = neuesPanel();
  p._angehaengt = true;
  p.hass = hass;
  await warten();
  for (let i = 0; i < 5; i++) {
    const h = hass.kopie();
    h.user = hass.user;
    p.hass = h;
    await warten();
  }
  assert.equal(conn.abos.length, 0);
});

test("Ablehnung „unauthorized“: auf dieser Verbindung nie wieder, auf einer neuen schon", async () => {
  const { p, conn, hass } = await gestartet();
  assert.equal(conn.abos.length, 1);
  conn.ablehnen(0, { code: "unauthorized", message: "Unauthorized" });
  await warten();
  for (let i = 0; i < 5; i++) {
    p._activityAboNaechsterVersuch = 0;
    p.hass = hass.kopie();
    await warten();
  }
  assert.equal(conn.abos.length, 1);
  // Neue Verbindung (Netzwechsel) → neuer Versuch
  const neu = new FakeVerbindung("neu");
  p.hass = hass.kopie(neu);
  await warten();
  assert.equal(neu.abos.length, 1);
});

test("Andere Ablehnung: Wartezeit verdoppelt sich", async () => {
  const { p, conn, hass } = await gestartet();
  conn.ablehnen(0);
  await warten();
  const erste = p._activityAboWartezeit;
  assert.ok(erste >= 5000, String(erste));
  p._activityAboNaechsterVersuch = 0;
  p.hass = hass.kopie();
  await warten();
  assert.equal(conn.abos.length, 2);
  conn.ablehnen(1);
  await warten();
  assert.equal(p._activityAboWartezeit, erste * 2);
});

// ── Fund 7: WiNAP-Fenster ──────────────────────────────────────────────

test("Tarifzeilen: WiNAP 23–5 Uhr ab Oktober 2027, nicht 22–4 Uhr", () => {
  const p = neuesPanel();
  p._netzentgelte = { bereiche: [{ key: "ooe", ap_brutto: 0.08, snap_brutto: 0.064, winap_brutto: 0.064 }] };
  const zeilen = p._tarifZeilen({
    schedule_energy_price: 0.2, schedule_snap_enabled: true, schedule_netzbereich: "ooe",
  });
  const winap = zeilen.find(z => z.label === "Bezugspreis Winter nachts");
  assert.ok(winap, JSON.stringify(zeilen));
  assert.match(winap.wert, /23–5 Uhr/);
  assert.match(winap.wert, /Oktober 2027/);
  assert.doesNotMatch(winap.wert, /22/);
});

// ── Fund 9: Moduswechsel und Kartenanfragen ────────────────────────────

test("Moduswechsel abgelehnt: Hinweis statt unbehandelter Ablehnung", async () => {
  const p = neuesPanel();
  p._hass = { states: {}, callService: async () => { throw new Error("Unauthorized"); } };
  await p._modusSetzen("Ein");
  assert.match(p._toast?.msg || "", /Unauthorized/);
});

test("Karte: eine ältere Anfrage, die später scheitert, überschreibt die neuere nicht", async () => {
  const p = neuesPanel();
  const antworten = [];
  p._hass = { callWS: () => { const o = offen(); antworten.push(o); return o.promise; } };
  p._einspeisungZeitraum = "heute";
  p._einspeisungDatum = null;
  const alt = p._loadKarte("einspeisung");
  p._einspeisungDatum = "2026-12-01";
  const neu = p._loadKarte("einspeisung");
  antworten[1].erfuellen({ verfuegbar: true, wert: 2 });
  await neu;
  assert.equal(p._einspeisung.wert, 2);
  antworten[0].ablehnen(new Error("timeout"));
  await alt;
  assert.equal(p._einspeisung.wert, 2);
  assert.equal(p._einspeisung.verfuegbar, true);
});

test("Karte: eine ältere Anfrage, die zuerst endet, gibt Busy nicht frei", async () => {
  const p = neuesPanel();
  const antworten = [];
  p._hass = { callWS: () => { const o = offen(); antworten.push(o); return o.promise; } };
  p._bezugZeitraum = "heute";
  p._bezugDatum = null;
  const alt = p._loadKarte("bezug");
  p._bezugZeitraum = "monat";
  const neu = p._loadKarte("bezug");
  antworten[0].erfuellen({ verfuegbar: true, wert: 1 });
  await alt;
  assert.equal(p._bezugBusy, true);
  antworten[1].erfuellen({ verfuegbar: true, wert: 2 });
  await neu;
  assert.equal(p._bezugBusy, false);
  assert.equal(p._bezug.wert, 2);
});
