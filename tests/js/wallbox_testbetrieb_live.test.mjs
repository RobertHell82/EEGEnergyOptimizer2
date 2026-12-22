// Testbetrieb in den Einstellungen (Reiter Wallbox) bleibt live: Die
// Einstellungsseite rendert bei hass-Updates nicht neu, also zieht set hass
// nur die Karte nach — Formularfelder (Werte, Fokus) bleiben unangetastet.
// Dazu: das Auto im Werte-Raster liest seine Leistung aus dem
// Hausverbrauchs-Attribut (ein Zeitpunkt mit PV/Batterie/Netz).
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel } from "./panel_harness.mjs";

const ST = "sensor.auto_status";
const conn = {};

function hassMit(attrs, extra = {}) {
  return {
    connection: conn,
    states: { [ST]: { state: "verbunden", attributes: attrs }, ...extra },
    callWS: async () => ({}),
  };
}

// Karte im Schatten-DOM nachgebaut: der Container und (mit Formular) der
// Rest-Container darunter; innerHTML-Schreibvorgänge werden gezählt.
function karte(p) {
  const rest = { _html: "", schreibt: 0 };
  Object.defineProperty(rest, "innerHTML", {
    get() { return this._html; },
    set(v) { this._html = v; this.schreibt += 1; },
  });
  const box = { _html: "", schreibt: 0, rest };
  Object.defineProperty(box, "innerHTML", {
    get() { return this._html; },
    set(v) { this._html = v; this.schreibt += 1; },
  });
  box.querySelector = (sel) =>
    sel === "[data-auto-test-rest]" && box._html.includes("data-auto-test-rest") ? rest : null;
  p._shadow = {
    querySelector: (sel) => sel === "[data-auto-testbetrieb]" ? box
      : sel === ".content" ? {} : null,
  };
  return box;
}

function panelInEinstellungen(attrs) {
  const p = neuesPanel();
  p._config = { expert_mode: true, wallbox_type: "ambibox" };
  p._entityIds = { auto_status: ST };
  p._initialized = true;
  p._setupComplete = false;
  p._view = "settings";
  p._hass = hassMit(attrs);
  p._hass.user = { is_admin: true };
  // So wie _renderSettings die Karte ins DOM legt.
  const box = karte(p);
  const html = p._autoTestbetriebKarte();
  box._html = html.slice(html.indexOf("<div data-auto-testbetrieb>") + "<div data-auto-testbetrieb>".length,
    html.lastIndexOf("</div>", html.lastIndexOf("</div>") - 1));
  return { p, box };
}

function update(p, attrs) {
  const h = hassMit(attrs);
  h.user = { is_admin: true };
  p.hass = h;
}

test("laufender Test: Restzeit zieht ohne Neurendern der Seite nach", () => {
  const { p, box } = panelInEinstellungen({
    verbunden: true, manuell_aktiv: true, manuell_kw: 7, manuell_restsekunden: 600,
  });
  assert.match(box.innerHTML, /Handbetrieb läuft/);
  assert.match(box.innerHTML, /10 min/);
  update(p, { verbunden: true, manuell_aktiv: true, manuell_kw: 7, manuell_restsekunden: 300 });
  assert.equal(p.renders, 0, "die Einstellungsseite wird nicht neu gerendert");
  assert.equal(box.schreibt, 1);
  assert.match(box.innerHTML, /5 min/);
});

test("Testende (Box-Fehler): Formular und Grund erscheinen ohne Reiterwechsel", () => {
  const { p, box } = panelInEinstellungen({
    verbunden: true, manuell_aktiv: true, manuell_kw: 7, manuell_restsekunden: 300,
  });
  update(p, { verbunden: true, manuell_aktiv: false, manuell_fehler: "Wallbox meldet Fehler" });
  assert.equal(p.renders, 0);
  assert.match(box.innerHTML, /data-manual="kw"/);
  assert.match(box.innerHTML, /Letzter Test beendet: Wallbox meldet Fehler/);
});

test("Formular bleibt stehen: nur der Teil darunter wird ersetzt (Fokus, Eingaben)", () => {
  const { p, box } = panelInEinstellungen({ verbunden: true, manuell_aktiv: false });
  assert.match(box.innerHTML, /auto-test-form/);
  // Jemand tippt — der Wert steht im Zustand, ein Update allein schreibt nichts.
  p._ambiboxManualKw = 11;
  update(p, { verbunden: true, manuell_aktiv: false, ladestand: 50 });
  assert.equal(box.schreibt, 0, "nichts geändert, das sichtbar ist");
  assert.equal(box.rest.schreibt, 0);
  // Ein Test, der vom Ziel beendet wurde: nur der Rest-Container ändert sich.
  update(p, { verbunden: true, manuell_aktiv: false, manuell_fehler: "Ziel-Ladestand erreicht (80 %)" });
  assert.equal(box.schreibt, 0, "Formular (und damit Fokus/Cursor) unangetastet");
  assert.equal(box.rest.schreibt, 1);
  assert.match(box.rest.innerHTML, /Letzter Test beendet: Ziel-Ladestand erreicht/);
  assert.doesNotMatch(box.rest.innerHTML, /^<div data-auto-test-rest>/);
  assert.doesNotMatch(box.rest.innerHTML, /data-manual=/);
});

test("Auto abgesteckt: Karte zeigt den Hinweis statt des Formulars", () => {
  const { p, box } = panelInEinstellungen({ verbunden: true, manuell_aktiv: false });
  update(p, { verbunden: false, manuell_aktiv: false });
  assert.equal(box.schreibt, 1);
  assert.match(box.innerHTML, /Kein Fahrzeug angesteckt/);
  assert.doesNotMatch(box.innerHTML, /data-manual=/);
});

test("ohne Änderung am Status-Sensor und im Dashboard: nichts nachgezogen", () => {
  const { p, box } = panelInEinstellungen({ verbunden: true, manuell_aktiv: true, manuell_restsekunden: 60 });
  // gleicher Zustand (dasselbe Objekt) → kein Aufruf
  const h = { ...p._hass };
  p.hass = h;
  assert.equal(box.schreibt, 0);
  p._view = "dashboard";
  p._watchedEntities = [];
  update(p, { verbunden: true, manuell_aktiv: true, manuell_restsekunden: 30 });
  assert.equal(box.schreibt, 0);
});

test("_autoHlv: Leistung aus hausAttr.auto_leistung_kw, Sensor nur als Rückfall", () => {
  const p = neuesPanel();
  const states = {
    "sensor.st": { state: "verbunden", attributes: { verbunden: true, richtung: "laden" } },
    "sensor.lst": { state: "2.0", attributes: {} },
    "sensor.soc": { state: "61", attributes: {} },
  };
  p._readState = (id) => states[id];
  p._entityIds = { auto_status: "sensor.st", auto_ladeleistung: "sensor.lst", auto_ladestand: "sensor.soc" };
  p._config = { wallbox_type: "ambibox" };
  // Attribut gewinnt, auch gegen den Sensor und die Richtung des Status
  let html = p._autoHlv({ auto_leistung_kw: -3.5 });
  assert.match(html, /3,50 kW/);
  assert.match(html, /speist zurück · 61 %/);
  html = p._autoHlv({ auto_leistung_kw: 0 });
  assert.match(html, /0,00 kW <small>\(steht · 61 %\)/);
  // ohne Attribut: Ladeleistungs-Sensor
  html = p._autoHlv({});
  assert.match(html, /2,00 kW <small>\(lädt · 61 %\)/);
  html = p._autoHlv();
  assert.match(html, /2,00 kW/);
});

test("Auto-Box: keine Leistung (steht bei den Messwerten), Ladestand und Zustand im Kopf", () => {
  const p = neuesPanel();
  const states = {
    [ST]: { state: "Lädt", attributes: { verbunden: true, richtung: "laden", energie_kwh: 30 } },
    "sensor.lst": { state: "4.2", attributes: {} },
    "sensor.soc": { state: "57", attributes: {} },
  };
  p._readState = (id) => states[id];
  p._entityIds = { auto_status: ST, auto_ladeleistung: "sensor.lst", auto_ladestand: "sensor.soc" };
  p._config = { wallbox_type: "ambibox" };
  const html = p._renderAutoZeile();
  assert.match(html, /class="auto-box aktiv"/);
  assert.match(html, /auto-soc">57 %/);
  assert.match(html, /auto-zustand">Lädt/);
  assert.doesNotMatch(html, /4,20 kW|4,2 kW/);
});

test("Abfahrt: Auswahl nur offen, wenn nötig oder nach „ändern“", () => {
  const p = neuesPanel();
  p._config = { auto_batterie: true, ambibox_entladen: true };
  const kommt = { abfahrt: new Date(Date.now() + 5 * 3600e3).toISOString() };
  let html = p._autoBatterieZeile(kommt);
  assert.doesNotMatch(html, /data-auto-abfahrt-zeit/);
  assert.match(html, /data-action="auto-abfahrt-aendern"[^>]*>ändern</);
  p._autoAbfahrtOffen = true;
  html = p._autoBatterieZeile(kommt);
  assert.match(html, /data-auto-abfahrt-zeit/);
  assert.match(html, />schließen</);
  p._autoAbfahrtOffen = false;
  // keine oder abgelaufene Abfahrt: offen, ohne „ändern“
  assert.match(p._autoBatterieZeile({}), /data-auto-abfahrt-zeit/);
  const vorbei = p._autoBatterieZeile({ abfahrt: new Date(Date.now() - 60e3).toISOString() });
  assert.match(vorbei, /data-auto-abfahrt-zeit/);
  assert.doesNotMatch(vorbei, /auto-abfahrt-aendern/);
});

test("Automatik: bei „Nur begrenzbar“ kein veralteter Grund, sondern der Hinweis", () => {
  const p = neuesPanel();
  p._config = { auto_batterie: true };
  const alt = { verbunden: true, steuerbar: false, steuermodus: "Nur begrenzbar",
    automatik: null, automatik_grund: "Ladegrenze 50 % erreicht" };
  let html = p._autoBatterieZeile(alt);
  assert.match(html, /greift nicht ein — Wallbox meldet „Nur begrenzbar“/);
  assert.doesNotMatch(html, /Ladegrenze 50/);
  html = p._autoBatterieZeile({ ...alt, steuerbar: true, automatik: "ruhe" });
  assert.match(html, /Ladegrenze 50 % erreicht/);
});

test("_dauerText rundet erst auf Minuten: kein „8 h 60 min“", () => {
  const p = neuesPanel();
  assert.equal(p._dauerText(9 * 3600 - 1), "9 h");
  assert.equal(p._dauerText(3600 + 89), "1 h 1 min");
  assert.equal(p._dauerText(20), "1 min");
});

// Schalter „Entladen erlauben“ (18.12.2026): der Entlade-Knopf nur mit ihm;
// handelt das Auto kein Rückspeisen aus (DIN 70121), steht die Warnung
// am Knopf.
test("Entladen-Knopf nur mit „Entladen erlauben“, bei DIN 70121 mit Warnung", () => {
  const attrs = { verbunden: true, ladeprotokoll: "DIN 70121", bidirektional_faehig: false };
  const aus = panelInEinstellungen(attrs);
  assert.doesNotMatch(aus.p._autoTestbetriebKarte(), /ambibox-discharge/);
  assert.match(aus.p._autoTestbetriebKarte(), /ambibox-charge/);
  assert.match(aus.p._autoTestbetriebKarte(), /Entladen ist ausgeschaltet/);

  const an = panelInEinstellungen(attrs);
  an.p._config.ambibox_entladen = true;
  const html = an.p._autoTestbetriebKarte();
  assert.match(html, /ambibox-discharge/);
  assert.match(html, /Entladen \(ohne Freigabe\)/);
  assert.match(html, /data-entladen-din-warnung/);
  assert.match(html, /DIN 70121/);
  assert.match(html, /überhitzt/);

  const iso = panelInEinstellungen({ verbunden: true, ladeprotokoll: "ISO 15118-20", bidirektional_faehig: true });
  iso.p._config.ambibox_entladen = true;
  const html2 = iso.p._autoTestbetriebKarte();
  assert.match(html2, /ambibox-discharge/);
  assert.doesNotMatch(html2, /data-entladen-din-warnung/);
});

test("Haken „Entladen erlauben“ ungespeichert: Hinweis aufs Speichern", () => {
  const { p } = panelInEinstellungen({ verbunden: true, bidirektional_faehig: false });
  p._settingsData = { ambibox_entladen: true };
  const html = p._autoTestbetriebKarte();
  assert.doesNotMatch(html, /ambibox-discharge/);
  assert.match(html, /erst nach dem Speichern/);
});

test("Statuskarte: Abfahrt nur mit „Entladen erlauben“", () => {
  const p = neuesPanel();
  p._config = { auto_batterie: true };
  const a = { verbunden: true, steuerbar: true, automatik: true, automatik_grund: "ruhe" };
  const aus = p._autoBatterieZeile(a);
  assert.match(aus, /Automatik/);
  assert.doesNotMatch(aus, /Abfahrt/);
  p._config.ambibox_entladen = true;
  assert.match(p._autoBatterieZeile(a), /Abfahrt/);
});
