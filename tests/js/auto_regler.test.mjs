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
  const E = { ambibox_entladen: true };
  assert.deepEqual({ ...p._autoReglerWerte(E) }, { min: 50, haus: 85, max: 100, entladen: true });
  assert.deepEqual({ ...p._autoReglerWerte({ ...E, auto_min_pct: 70, auto_haus_ab_pct: 60, auto_max_pct: 50 }) },
    { min: 70, haus: 75, max: 75, entladen: true });
  // Mindestabstand 5 Punkte (22.12.2026): ein Altwert min = haus wird
  // auseinandergezogen, ein Mindestladezustand über 95 % gekappt.
  assert.deepEqual({ ...p._autoReglerWerte({ ...E, auto_min_pct: 50, auto_haus_ab_pct: 50, auto_max_pct: 90 }) },
    { min: 50, haus: 55, max: 90, entladen: true });
  assert.deepEqual({ ...p._autoReglerWerte({ ...E, auto_min_pct: 98, auto_haus_ab_pct: 99, auto_max_pct: 100 }) },
    { min: 95, haus: 100, max: 100, entladen: true });
  // Ohne Entladen gilt kein Abstand — der Regler ist unsichtbar.
  assert.deepEqual({ ...p._autoReglerWerte({ auto_min_pct: 50, auto_haus_ab_pct: 50, auto_max_pct: 90 }) },
    { min: 50, haus: 50, max: 90, entladen: false });
});

test("ein Regler bleibt am Nachbarn stehen und schreibt eine Zahl", () => {
  const p = neuesPanel();
  p._settingsData = { ambibox_entladen: true, auto_min_pct: 50, auto_haus_ab_pct: 85, auto_max_pct: 100 };
  const el = (key, value) => ({ dataset: { autoRegler: key, prefix: "settings_" }, value: String(value) });
  const min = el("auto_min_pct", 95);
  p._autoReglerEingabe(min);
  assert.equal(p._settingsData.auto_min_pct, 80, "5 Punkte unter Hausverbrauch ab");
  assert.equal(min.value, "80");
  const max = el("auto_max_pct", 60);
  p._autoReglerEingabe(max);
  assert.equal(p._settingsData.auto_max_pct, 85);
  const haus = el("auto_haus_ab_pct", 90);
  p._autoReglerEingabe(haus);
  assert.equal(p._settingsData.auto_haus_ab_pct, 85);
  assert.equal(typeof p._settingsData.auto_haus_ab_pct, "number");
  p._autoReglerEingabe(el("auto_haus_ab_pct", 81));
  assert.equal(p._settingsData.auto_haus_ab_pct, 85, "nicht näher als 5 Punkte an den Mindestladezustand");
});

// Schalter „Entladen erlauben“ (18.12.2026): ohne ihn gibt es keinen
// Bereich „Hausbatterie“ — zwei sichtbare Regler, der dritte bleibt
// unsichtbar im DOM und zwischen ihnen eingeklemmt (Speichern prüft
// min ≤ haus ≤ max).
test("ohne Entladen: Hausverbrauch-Regler unsichtbar, zwei Regler im Text", () => {
  const p = neuesPanel();
  const html = p._autoBatterieFelder(
    { auto_batterie: true, auto_min_pct: 40, auto_haus_ab_pct: 80, auto_max_pct: 90 }, "settings_");
  assert.match(html, /data-field="settings_auto_haus_ab_pct"[^>]*hidden>/);
  assert.doesNotMatch(html, /data-field="settings_auto_min_pct"[^>]*hidden>/);
  assert.match(html, /zwei Reglern/);
  const an = p._autoBatterieFelder(
    { ambibox_entladen: true, auto_batterie: true, auto_min_pct: 40, auto_haus_ab_pct: 80, auto_max_pct: 90 }, "settings_");
  assert.doesNotMatch(an, /type="range"[^>]*hidden>/);
  assert.match(an, /drei Reglern/);
});

test("ohne Entladen: Regler klemmen aneinander, der unsichtbare wird mitgezogen", () => {
  const p = neuesPanel();
  p._settingsData = { auto_min_pct: 20, auto_haus_ab_pct: 30, auto_max_pct: 90 };
  const haus = { value: "30" };
  const el = (key, value) => ({
    dataset: { autoRegler: key, prefix: "settings_" }, value: String(value),
    closest: () => ({ querySelector: () => haus }),
  });
  p._autoReglerEingabe(el("auto_min_pct", 70));
  assert.equal(p._settingsData.auto_min_pct, 70, "nicht am unsichtbaren Regler (30) hängen");
  assert.equal(p._settingsData.auto_haus_ab_pct, 70);
  assert.equal(haus.value, "70");
  p._autoReglerEingabe(el("auto_max_pct", 50));
  assert.equal(p._settingsData.auto_max_pct, 70);
});

test("ohne Entladen: Legende ohne Bereich Hausbatterie", () => {
  const p = neuesPanel();
  const legende = { innerHTML: "" };
  const box = {
    querySelector: (s) => (s === "[data-auto-legende]" ? legende : null),
    querySelectorAll: () => [],
  };
  p._shadow = { querySelector: (s) => (s.includes("data-auto-regler-box") ? box : null) };
  p._settingsData = { auto_min_pct: 50, auto_haus_ab_pct: 50, auto_max_pct: 90 };
  p._autoReglerSync("settings_");
  assert.match(legende.innerHTML, /50–90 %: nur mit PV-Überschuss laden/);
  assert.doesNotMatch(legende.innerHTML, /Hausbatterie<\/strong>/);
  p._settingsData.ambibox_entladen = true;
  p._autoReglerSync("settings_");
  // Mit Entladen beginnt der Bereich Hausbatterie 5 Punkte über dem Minimum.
  assert.match(legende.innerHTML, /55–90 %: Hausbatterie/);
});

test("Schalter „Entladen erlauben“: Warnung nur eingeschaltet", () => {
  const p = neuesPanel();
  const aus = p._autoEntladenFeld({}, "settings_");
  assert.match(aus, /data-field="settings_ambibox_entladen"/);
  assert.doesNotMatch(aus, /data-entladen-warnung/);
  const an = p._autoEntladenFeld({ ambibox_entladen: true }, "settings_");
  assert.match(an, /data-entladen-warnung/);
  assert.match(an, /überhitzt/);
  assert.match(an, /Garantie/);
});
