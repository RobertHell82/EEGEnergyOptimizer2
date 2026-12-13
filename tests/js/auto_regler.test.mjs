// Auto als Batterie: drei Ladestand-Regler auf einer Leiste statt drei
// Zahlenfeldern (2.1.105, Wunsch Robert). Die Regler sind <input type="range">
// mit data-field — sie werden gespeichert wie jedes andere Feld.
import { test } from "node:test";
import assert from "node:assert/strict";
import { neuesPanel } from "./panel_harness.mjs";

test("ohne Haken nur der Schalter, mit Haken Kapazität, drei Regler, Netzleistung", () => {
  const p = neuesPanel();
  const aus = p._autoBatterieFelder({ auto_batterie: false }, "settings_");
  assert.match(aus, /Auto als Batterie/);
  assert.doesNotMatch(aus, /type="range"/);
  const an = p._autoBatterieFelder(
    { auto_batterie: true, auto_min_pct: 40, auto_haus_ab_pct: 80, auto_max_pct: 90 }, "settings_");
  assert.equal((an.match(/type="range"/g) || []).length, 3);
  assert.match(an, /data-field="settings_auto_min_pct"[^>]*value="40"/);
  assert.match(an, /data-field="settings_auto_haus_ab_pct"[^>]*value="80"/);
  assert.match(an, /data-field="settings_auto_max_pct"[^>]*value="90"/);
  assert.match(an, /data-field="settings_auto_kapazitaet_kwh"/);
  assert.match(an, /Ladeleistung unter dem Mindestladezustand/);
});

test("Vorgaben 50 / 85 / 100, ungeordnete Werte werden aufsteigend gemacht", () => {
  const p = neuesPanel();
  assert.deepEqual({ ...p._autoReglerWerte({}) }, { min: 50, haus: 85, max: 100 });
  assert.deepEqual({ ...p._autoReglerWerte({ auto_min_pct: 70, auto_haus_ab_pct: 60, auto_max_pct: 50 }) },
    { min: 70, haus: 70, max: 70 });
});

test("ein Regler bleibt am Nachbarn stehen und schreibt eine Zahl", () => {
  const p = neuesPanel();
  p._settingsData = { auto_min_pct: 50, auto_haus_ab_pct: 85, auto_max_pct: 100 };
  const el = (key, value) => ({ dataset: { autoRegler: key, prefix: "settings_" }, value: String(value) });
  const min = el("auto_min_pct", 95);
  p._autoReglerEingabe(min);
  assert.equal(p._settingsData.auto_min_pct, 85);
  assert.equal(min.value, "85");
  const max = el("auto_max_pct", 60);
  p._autoReglerEingabe(max);
  assert.equal(p._settingsData.auto_max_pct, 85);
  const haus = el("auto_haus_ab_pct", 90);
  p._autoReglerEingabe(haus);
  assert.equal(p._settingsData.auto_haus_ab_pct, 85);
  assert.equal(typeof p._settingsData.auto_haus_ab_pct, "number");
});
