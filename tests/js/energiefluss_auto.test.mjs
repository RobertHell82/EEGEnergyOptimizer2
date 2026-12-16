// Auto als eigener Knoten im Energieflussdiagramm der Statuskarte.
// Geprüft wird das echte Panel: die Zerlegung der Flüsse muss mit
// sensor.py zusammenpassen (Hausverbrauch = PV − Batterie − Netz −
// Heizstab − Auto), und ohne Wallbox bleibt das Diagramm wie bisher.
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel } from "./panel_harness.mjs";

// "PV → Auto <b>4,00 kW</b>" → { "pv-auto": 4 } (Namen wie im Panel)
const KEY = { PV: "pv", Haus: "house", Batterie: "bat", Netz: "grid", Heizstab: "heiz", Auto: "auto" };
function fluesse(html) {
  const out = {};
  for (const m of html.matchAll(/<\/span>(\S+) → (\S+) <b>([\d.,]+) kW<\/b>/g)) {
    out[`${KEY[m[1]]}-${KEY[m[2]]}`] = Number(m[3].replace(/\./g, "").replace(",", "."));
  }
  return out;
}

function panel(narrow = false) {
  const p = neuesPanel();
  p._narrow = narrow;
  return p;
}

test("ohne Auto: kein Auto-Knoten, Ausgabe gleich wie ohne Parameter", () => {
  const p = panel();
  const ohne = p._renderEnergyFlow(3, 1, 0.5, 1.5, 60, {}, null, false, null);
  const mitNull = p._renderEnergyFlow(3, 1, 0.5, 1.5, 60, {}, null, false, null, null);
  assert.equal(ohne, mitNull);
  assert.ok(!ohne.includes("auto"));
  assert.ok(!ohne.includes(">Auto<"));
  assert.deepEqual(fluesse(ohne), { "pv-house": 1.5, "pv-bat": 1, "pv-grid": 0.5 });
});

test("Auto lädt aus PV und Netz: Summen gehen auf", () => {
  const p = panel();
  // PV 5, Haus 1, Netzbezug 2, Auto 6 kW → PV 5 = Haus 1 + Auto 4, Netz 2 → Auto
  const html = p._renderEnergyFlow(5, 0, -2, 1, 50, {}, null, false, null,
    { kw: 6, soc: 42, verbunden: true });
  assert.deepEqual(fluesse(html), { "pv-house": 1, "pv-auto": 4, "grid-auto": 2 });
  assert.match(html, />Auto</);
  assert.match(html, />42 %</);
  assert.match(html, /↓ 6,0 kW/);
  assert.match(html, /data-fluss="pv-auto"/);
});

test("Auto speist zurück: deckt das Haus vor der Batterie", () => {
  const p = panel(true);
  const html = p._renderEnergyFlow(0, -0.5, 0, 3, 50, {}, null, false, null,
    { kw: -2.5, soc: 70, verbunden: true });
  assert.deepEqual(fluesse(html), { "auto-house": 2.5, "bat-house": 0.5 });
  assert.match(html, /↑ 2,5 kW/);
});

test("Netzbezug zählt nicht doppelt: Batterie bekommt nur den Rest", () => {
  const p = panel();
  // Bezug 3: Haus 1 + Auto 1,5 → für die Batterie (2 kW Ladung) bleiben 0,5
  const html = p._renderEnergyFlow(0, 2, -3, 1, 50, {}, null, false, null,
    { kw: 1.5, soc: 30, verbunden: true });
  const f = fluesse(html);
  assert.deepEqual(f, { "grid-house": 1, "grid-auto": 1.5, "grid-bat": 0.5 });
});

test("kein Auto verbunden: blasser Knoten mit „kein Auto“", () => {
  const p = panel();
  const html = p._renderEnergyFlow(2, 0, 0, 2, 50, {}, null, false, null,
    { kw: 0, soc: null, verbunden: false });
  assert.match(html, /kein Auto/);
  assert.deepEqual(fluesse(html), { "pv-house": 2 });
});

test("_autoFluss: nur mit Wallbox, Leistung aus dem Hausverbrauchs-Attribut", () => {
  const p = panel();
  const states = {
    "sensor.st": { state: "lädt", attributes: { verbunden: true } },
    "sensor.lst": { state: "-1.0", attributes: {} },
    "sensor.soc": { state: "55.4", attributes: {} },
  };
  p._readState = (id) => states[id];
  p._entityIds = { auto_status: "sensor.st", auto_ladeleistung: "sensor.lst", auto_ladestand: "sensor.soc" };
  p._config = {};
  assert.equal(p._autoFluss({ auto_leistung_kw: 3 }), null);
  p._config = { wallbox_type: "ambibox" };
  assert.deepEqual({ ...p._autoFluss({ auto_leistung_kw: 3 }) }, { kw: 3, soc: 55.4, verbunden: true });
  // ohne Attribut: Ladeleistungs-Sensor (Rückspeisen negativ)
  assert.equal(p._autoFluss({}).kw, -1);
  states["sensor.st"].attributes.verbunden = false;
  assert.equal(p._autoFluss({ auto_leistung_kw: 3 }).kw, 0);
});

test("Auto sitzt oben links: kurze Spuren zu PV und Netz, Auto→Haus nur aktiv", () => {
  const p = panel();
  const ruhig = p._renderEnergyFlow(2, 0, 0, 2, 50, {}, null, false,
    { pv: 1, bezug: 2, export: 3 }, { kw: 0, soc: 40, verbunden: true });
  // Spuren: PV–Auto und Netz–Auto als graue Linie, Auto–Haus nicht
  const spuren = [...ruhig.matchAll(/<path d="M(\S+) (\S+) L(\S+) (\S+)" stroke="var\(--divider-color/g)];
  const autoKreis = { x: 150, y: 74 };
  const nahAuto = (x, y) => Math.hypot(x - autoKreis.x, y - autoKreis.y) < 40;
  const anAuto = spuren.filter(m => nahAuto(+m[1], +m[2]) || nahAuto(+m[3], +m[4]));
  assert.equal(anAuto.length, 2, "PV–Auto und Netz–Auto");
  // Tageswerte rücken nach unten (sonst lägen sie unter dem Auto)
  const tagY = Number(ruhig.match(/<g class="ef-tag">[\s\S]*?<circle cx="\S+" cy="(\S+)"/)[1]);
  assert.ok(tagY > 300, `Tageswerte unten, nicht y=${tagY}`);
  // Ohne Auto bleiben sie oben
  const ohne = p._renderEnergyFlow(2, 0, 0, 2, 50, {}, null, false, { pv: 1, bezug: 2, export: 3 });
  assert.ok(Number(ohne.match(/<g class="ef-tag">[\s\S]*?<circle cx="\S+" cy="(\S+)"/)[1]) < 100);
  // Titel „Auto“ über dem Kreis
  assert.match(ruhig, /<text class="ef-node-title" x="150" y="29"[^>]*>Auto</);
});

test("Auto-Kreis: Leistung groß, Ladestand darunter, Auto-Farbe", () => {
  const p = panel();
  const html = p._renderEnergyFlow(0, 0, -3, 0.5, 50, {}, null, false, null,
    { kw: 2.5, soc: 30, verbunden: true });
  assert.match(html, />↓ 2,5 kW</);
  assert.match(html, />30 %</);
  assert.match(html, /#7E57C2/);
});
