// Bedienung der Wallbox in der Statuskarte (Review ambi_5): Eingaben
// überleben Renders, Abbruchgrund nach Testende, Abfahrt-Fehler sichtbar,
// abgelaufene Abfahrt, Hilfetext mit „Auto als Batterie“.
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel } from "./panel_harness.mjs";

function feld(manual, value, leer) {
  const attrs = {};
  return {
    value, dataset: { manual, ...(leer ? { leer } : {}) },
    setAttribute: (k, v) => { attrs[k] = v; }, attrs,
  };
}

test("Handtest-Felder: Wert ohne Render übernommen, Dauer-Platzhalter im DOM", () => {
  const p = neuesPanel();
  let renders = 0;
  p._render = () => { renders++; };
  const dauer = feld("min", "", "vorgabe");
  p._shadow = { querySelector: () => dauer };
  p._ambiboxManualFeld(feld("kw", "7"));
  p._ambiboxManualFeld(feld("soc", "80", "vorgabe"));
  assert.equal(p._ambiboxManualKw, 7);
  assert.equal(p._ambiboxManualBisSoc, 80);
  assert.equal(renders, 0, "kein Render — sonst verpufft der Klick auf Laden");
  assert.equal(dauer.attrs.placeholder, "480");
  assert.equal(dauer.attrs.max, "480");
  // Der nächste Render zeigt die getippten Werte.
  p._config = { expert_mode: true };
  const html = p._autoHandbetrieb({ manuell_aktiv: false });
  assert.match(html, /data-manual="kw" data-leer="vorgabe" value="7"/);
});

test("Abfahrtszeit überlebt den Render und wird aus dem Zustand gesendet", async () => {
  const p = neuesPanel();
  p._config = { auto_batterie: true, ambibox_entladen: true };
  p._autoAbfahrtZeit = "06:30";
  assert.match(p._autoBatterieZeile({}), /data-auto-abfahrt-zeit value="06:30"/);
  const gesendet = [];
  p._hass = { callWS: async (m) => { gesendet.push(m); return { success: true }; } };
  p._render = () => {};
  p._shadow = { querySelector: () => ({ value: "" }) };
  await p._autoAbfahrtSetzen("zeit");
  assert.equal(gesendet.length, 1);
  assert.equal(new Date(gesendet[0].abfahrt).getMinutes(), 30);
});

test("Abfahrt-Fehler und fehlende Uhrzeit werden gezeigt", async () => {
  const p = neuesPanel();
  const fehler = [];
  p._showValidationError = (t) => fehler.push(t);
  p._render = () => {};
  p._shadow = { querySelector: () => ({ value: "" }) };
  p._hass = { callWS: async () => { throw new Error("Keine Wallbox eingerichtet."); } };
  await p._autoAbfahrtSetzen("zeit");
  assert.match(fehler[0], /Uhrzeit/);
  await p._autoAbfahrtSetzen("2h");
  assert.match(fehler[1], /Keine Wallbox eingerichtet/);
});

test("abgelaufene Abfahrt ist als abgelaufen markiert", () => {
  const p = neuesPanel();
  p._config = { auto_batterie: true, ambibox_entladen: true };
  const vorbei = p._autoBatterieZeile({ abfahrt: new Date(Date.now() - 3600e3).toISOString() });
  assert.match(vorbei, /abgelaufen/);
  const kommt = p._autoBatterieZeile({ abfahrt: new Date(Date.now() + 3600e3).toISOString() });
  assert.doesNotMatch(kommt, /abgelaufen/);
});

test("Abbruchgrund bleibt nach Testende sichtbar, alte Startmeldung verschwindet", () => {
  const p = neuesPanel();
  p._config = { expert_mode: true };
  p._ambiboxManualMeldung = { ok: true, text: "Laden mit 10,0 kW gestartet." };
  p._autoHandbetrieb({ manuell_aktiv: true, manuell_kw: 10 });
  const html = p._autoHandbetrieb({ manuell_aktiv: false, manuell_fehler: "Wallbox meldet Fehler" });
  assert.match(html, /data-manuell-fehler[^>]*>Letzter Test beendet: Wallbox meldet Fehler/);
  assert.doesNotMatch(html, /gestartet/);
  assert.doesNotMatch(p._autoHandbetrieb({ manuell_aktiv: false }), /data-manuell-fehler/);
});

test("Hilfetext: mit Auto als Batterie nicht „Plan steuert die Wallbox nicht“", () => {
  const p = neuesPanel();
  p._config = { expert_mode: true, auto_batterie: true, ambibox_entladen: true };
  assert.doesNotMatch(p._autoHandbetrieb({}), /steuert die Wallbox nicht/);
  assert.match(p._autoHandbetrieb({}), /Automatik/);
  p._config = { expert_mode: true };
  assert.match(p._autoHandbetrieb({}), /steuert die Wallbox nicht/);
});
