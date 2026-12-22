// Review 2.1.105 der Wallbox-Bedienung (rev2_4): Kapazität leer statt 0,
// kein Render während der Eingabe, Regler-Ebenen bei gleichen Werten,
// deutsche Prüfung des Handtests, keine Testknöpfe für Nicht-Admins,
// „nächstes 7:00“, Regler ohne 5-%-Raster.
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel, panelKlasse } from "./panel_harness.mjs";

test("Kapazitätsfeld: data-leer, eine gespeicherte 0 erscheint als leer", () => {
  const p = neuesPanel();
  const html = p._autoBatterieFelder({ auto_batterie: true, auto_kapazitaet_kwh: 0 }, "settings_");
  assert.match(html, /data-field="settings_auto_kapazitaet_kwh" data-leer="vorgabe" value=""/);
  const mit = p._autoBatterieFelder({ auto_batterie: true, auto_kapazitaet_kwh: 60 }, "settings_");
  assert.match(mit, /data-field="settings_auto_kapazitaet_kwh" data-leer="vorgabe" value="60"/);
});

test("Regler rasten auf 1 % (ein Altwert 82 bleibt 82)", () => {
  const p = neuesPanel();
  const html = p._autoBatterieFelder({ auto_batterie: true, auto_haus_ab_pct: 82 }, "settings_");
  assert.doesNotMatch(html, /type="range"[^>]*step="5"/);
  assert.match(html, /data-field="settings_auto_haus_ab_pct"[^>]*step="1" value="82"/);
});

function zSync(p, min, haus, max) {
  const inputs = ["auto_min_pct", "auto_haus_ab_pct", "auto_max_pct"]
    .map(k => ({ dataset: { autoRegler: k }, style: {} }));
  const box = { querySelector: () => null, querySelectorAll: () => inputs };
  p._settingsData = { ambibox_entladen: true, auto_min_pct: min, auto_haus_ab_pct: haus, auto_max_pct: max };
  p._shadow = { querySelector: (s) => (s.includes("data-auto-regler-box") ? box : null) };
  p._autoReglerSync("settings_");
  const z = inputs.map(i => Number(i.style.zIndex));
  return z.indexOf(Math.max(...z));
}

test("gleiche Werte: oben liegt ein Regler, der noch wegkann", () => {
  const p = neuesPanel();
  // Mit Entladen liegt „Hausverbrauch ab“ ≥ 5 Punkte über dem Mindest-
  // ladezustand: gleich sein können nur noch Hausverbrauch ab und Ladegrenze.
  // Über 50 %: Hausverbrauch ab (kann nach unten), solange der Abstand es zulässt.
  assert.equal(zSync(p, 50, 100, 100), 1, "Ladegrenze kann über 100 nicht hinaus");
  assert.equal(zSync(p, 20, 80, 80), 1);
  assert.equal(zSync(p, 60, 85, 85), 1);
  // Steht Hausverbrauch ab am Abstand, muss die Ladegrenze oben liegen.
  assert.equal(zSync(p, 80, 85, 85), 2, "Hausverbrauch ab kann nicht unter 85");
  // Bis 50 %: die Ladegrenze (kann nach oben).
  assert.equal(zSync(p, 10, 30, 30), 2);
  // Altwerte min = haus werden beim Anzeigen auseinandergezogen.
  assert.equal(zSync(p, 85, 85, 85), 2, "wird 85 / 90 / 90");
  assert.equal(zSync(p, 50, 50, 50), 2, "wird 50 / 55 / 55");
});

test("Handtest: Grenzwerte werden deutsch abgewiesen, nichts geht hinaus", async () => {
  const p = neuesPanel();
  const gesendet = [];
  p._hass = { callWS: async (m) => { gesendet.push(m); return { success: true }; } };
  const fall = async (kw, min, soc) => {
    p._ambiboxManualKw = kw; p._ambiboxManualMin = min; p._ambiboxManualBisSoc = soc;
    p._ambiboxManualMeldung = null;
    await p._ambiboxManual("charge");
    return p._ambiboxManualMeldung;
  };
  assert.match((await fall(3, 0.4, null)).text, /Dauer muss zwischen 1 und 60/);
  assert.match((await fall(3, null, 0.5)).text, /Ziel-Ladestand muss zwischen 1 und 100/);
  assert.match((await fall(3, null, 150)).text, /Ziel-Ladestand/);
  assert.match((await fall(3, 600, null)).text, /zwischen 1 und 60 Minuten/);
  assert.match((await fall(null, null, null)).text, /Leistung/);
  assert.match((await fall(0, null, null)).text, /Leistung/);
  assert.equal(gesendet.length, 0);
  await fall(3, 300, 80);
  assert.deepEqual(JSON.parse(JSON.stringify(gesendet[0])), {
    type: "eeg_optimizer/ambibox_manual", action: "charge",
    power_kw: 3, bis_soc_pct: 80, minutes: 300,
  });
  // Stopp geht immer, auch mit leerer Leistung.
  p._ambiboxManualKw = null;
  await p._ambiboxManual("stop");
  assert.equal(gesendet[1].action, "stop");
});

test("Handtest: Unauthorized wird als „nur für Administratoren“ gezeigt", async () => {
  const p = neuesPanel();
  p._ambiboxManualKw = 3;
  p._hass = { callWS: async () => { const e = new Error("Unauthorized"); e.code = "unauthorized"; throw e; } };
  await p._ambiboxManual("charge");
  assert.equal(p._ambiboxManualMeldung.text, "nur für Administratoren");
});

test("Nicht-Admin sieht keine Testknöpfe", () => {
  const p = neuesPanel();
  p._config = { expert_mode: true };
  p._hass = { user: { is_admin: false } };
  assert.equal(p._autoHandbetrieb({ manuell_aktiv: false }), "");
  const laeuft = p._autoHandbetrieb({ manuell_aktiv: true, manuell_kw: 3 });
  assert.match(laeuft, /Handbetrieb/);
  assert.doesNotMatch(laeuft, /ambibox-stop/);
  p._hass = { user: { is_admin: true } };
  assert.match(p._autoHandbetrieb({ manuell_aktiv: false }), /ambibox-charge/);
});

test("Leeres kW-Feld bleibt leer statt 0", () => {
  const p = neuesPanel();
  p._ambiboxManualFeld({ value: "", dataset: { manual: "kw", leer: "vorgabe" } });
  assert.equal(p._ambiboxManualKw, null);
  p._config = { expert_mode: true };
  assert.match(p._autoHandbetrieb({}), /data-manual="kw" data-leer="vorgabe" value=""/);
});

test("„7:00“ ist das nächste 7:00 — nie mehr als 24 h voraus", async () => {
  // Der vm-Kontext hat sein eigenes Date; geprüft wird die Eigenschaft, die
  // zu jeder Uhrzeit gelten muss (um 00:30 war es vorher 30,5 h voraus).
  const p = neuesPanel();
  const gesendet = [];
  p._hass = { callWS: async (m) => { gesendet.push(m); return { success: true }; } };
  const vorher = Date.now();
  await p._autoAbfahrtSetzen("morgen7");
  const wann = new Date(gesendet[0].abfahrt);
  assert.equal(wann.getHours(), 7);
  assert.equal(wann.getMinutes(), 0);
  assert.ok(wann.getTime() > vorher);
  assert.ok(wann.getTime() - vorher <= 24 * 3600 * 1000);
});

test("kein Dashboard-Render, solange ein Wallbox-Feld den Fokus hat", () => {
  const p = neuesPanel();
  const render = panelKlasse().prototype._render;
  let inner = 0;
  p._renderInner = () => { inner++; };
  p._measureCharts = () => {};
  const feld = { dataset: { manual: "kw" }, hasAttribute: () => false };
  p._shadow = { activeElement: feld, querySelector: () => null };
  render.call(p);
  render.call(p);
  assert.equal(inner, 0, "aufgeschoben");
  // Nach Ablauf des Aufschubs doch, mit Fokus zurück und Cursor ans Ende.
  p._wallboxFeldAufschub.seit -= 61000;
  const neu = { type: "number", value: "1", focus() { this.fokus = true; } };
  p._shadow.querySelector = () => neu;
  render.call(p);
  assert.equal(inner, 1);
  assert.equal(neu.fokus, true);
  assert.equal(neu.value, "1");
  // Fokus woanders: sofort.
  p._shadow = { activeElement: null, querySelector: () => null };
  render.call(p);
  assert.equal(inner, 2);
  assert.equal(p._wallboxFeldAufschub, null);
});

test("Regler: die allgemeine Feld-Regel trifft keine Range-Regler", async () => {
  // Bis 2.1.106 gab `.field-group input:not([type=checkbox])` (spezifischer
  // als .auto-regler-input) jedem Regler Hintergrund, Rahmen und Breite —
  // der oberste verdeckte die anderen beiden und die Farbleiste.
  const fs = await import("node:fs");
  const datei = process.env.EEG_PANEL_DATEI
    ?? new URL("../../custom_components/eeg_energy_optimizer/frontend/eeg-optimizer-panel.js", import.meta.url);
  const src = fs.readFileSync(datei, "utf8");
  const regeln = [...src.matchAll(/([^{}]*\.field-group input[^{}]*)\{/g)].map((m) => m[1]);
  assert.ok(regeln.length > 0);
  for (const r of regeln) {
    if (/background|border|padding/.test(src.slice(src.indexOf(r) + r.length, src.indexOf("}", src.indexOf(r))))) {
      assert.match(r, /:not\(\[type="range"\]\)/, `Regel trifft Range-Regler: ${r.trim()}`);
    }
  }
});

test("Ladeleistung unter dem Mindestladezustand: Vorgabe 6 kW", () => {
  const p = neuesPanel();
  const html = p._autoBatterieFelder({ auto_batterie: true }, "settings_");
  assert.match(html, /data-field="settings_auto_netz_kw" data-leer="vorgabe" value="6"/);
});
