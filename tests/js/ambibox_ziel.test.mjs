// Handtest der Wallbox bis zu einem Ziel-Ladestand: optionales Feld
// „bis … %“ neben Leistung und Dauer. Leer = kein Ziel (data-leer="vorgabe"),
// leere Dauer = Vorgabe des Backends (15 min, mit Ziel 8 h).
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel } from "./panel_harness.mjs";

function mitWs(p) {
  const gesendet = [];
  p._hass = { callWS: async (m) => { gesendet.push(m); return { success: true, message: "ok" }; } };
  p._render = () => {};
  return gesendet;
}

test("Formular hat das Zielfeld, leer und mit data-leer", () => {
  const p = neuesPanel();
  p._config = { expert_mode: true };
  const html = p._autoHandbetrieb({ manuell_aktiv: false });
  assert.match(html, /data-manual="soc" data-leer="vorgabe" value=""/);
  assert.match(html, /data-manual="min"[^>]*max="60"[^>]*placeholder="15"/);
  p._ambiboxManualBisSoc = 80;
  const mitZiel = p._autoHandbetrieb({ manuell_aktiv: false });
  assert.match(mitZiel, /data-manual="soc"[^>]*value="80"/);
  assert.match(mitZiel, /data-manual="min"[^>]*max="480"[^>]*placeholder="480"/);
});

test("ohne Ziel und ohne Dauer gehen beide Felder nicht mit", async () => {
  const p = neuesPanel();
  const gesendet = mitWs(p);
  await p._ambiboxManual("charge");
  assert.equal(gesendet.length, 1);
  assert.equal("bis_soc_pct" in gesendet[0], false);
  assert.equal("minutes" in gesendet[0], false);
});

test("mit Ziel und Dauer gehen beide mit, Stopp ohne Ziel", async () => {
  const p = neuesPanel();
  const gesendet = mitWs(p);
  p._ambiboxManualBisSoc = 80;
  p._ambiboxManualMin = 120;
  await p._ambiboxManual("discharge");
  assert.equal(gesendet[0].bis_soc_pct, 80);
  assert.equal(gesendet[0].minutes, 120);
  await p._ambiboxManual("stop");
  assert.equal("bis_soc_pct" in gesendet[1], false);
});

test("laufender Test zeigt das Ziel und einen fehlenden Ladestand", () => {
  const p = neuesPanel();
  p._config = { expert_mode: true };
  const html = p._autoHandbetrieb({
    manuell_aktiv: true, manuell_richtung: "laden", manuell_kw: 3,
    manuell_bis_soc_pct: 80, manuell_restsekunden: 3600, manuell_soc_fehlt: true,
  });
  assert.match(html, /bis 80 %/);
  assert.match(html, /spätestens/);
  assert.match(html, /Ladestand des Autos nicht lesbar/);
  const ohne = p._autoHandbetrieb({
    manuell_aktiv: true, manuell_richtung: "laden", manuell_kw: 3, manuell_restsekunden: 600,
  });
  assert.doesNotMatch(ohne, /bis \d+ %/);
  assert.doesNotMatch(ohne, /nicht lesbar/);
});
