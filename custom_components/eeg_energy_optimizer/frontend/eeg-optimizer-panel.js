/**
 * EEG Energy Optimizer Panel - Custom element for HA sidebar panel.
 *
 * Provides dashboard/wizard view toggle and loads config via WebSocket.
 * Wizard: 8-step setup for inverter, prerequisites, sensors, forecasts,
 * consumption, optimizer params, and summary with config save.
 */

// Guard against duplicate script loading (HA may reload after reconnect)
if (customElements.get("eeg-optimizer-panel")) {
  // Already registered — skip entire script to avoid const redeclaration errors
} else {

// Panel-Key -> unique_id-Suffix aus sensor.py. Die echten entity_ids kommen
// aus der Entity-Registry (eeg_optimizer/get_entity_ids) — sie lassen sich NICHT
// aus dem Suffix ableiten, weil HA die entity_id aus dem Anzeigenamen bildet
// (Statussensor: unique_id ..._entscheidung, entity_id ..._fahrplan_status auf
// frischen Installationen). Die Namen unten dienen nur noch als Notfall-Fallback.
const SENSOR_SUFFIXES = {
  entscheidung: "entscheidung",
  pv_heute: "pv_prognose_heute",
  pv_morgen: "pv_prognose_morgen",
  verbrauchsprofil: "verbrauchsprofil",
  prognose_heute: "tagesverbrauchsprognose_heute",
  prognose_morgen: "tagesverbrauchsprognose_morgen",
  prognose_tag2: "tagesverbrauchsprognose_tag_2",
  prognose_tag3: "tagesverbrauchsprognose_tag_3",
  prognose_tag4: "tagesverbrauchsprognose_tag_4",
  prognose_tag5: "tagesverbrauchsprognose_tag_5",
  prognose_tag6: "tagesverbrauchsprognose_tag_6",
  // Momentanwerte und Fahrplan-Sollwerte — Quelle des Ist-Verlaufs im
  // Optimierungsplan. Die entity_id bildet HA aus dem Anzeigenamen, sie muss
  // deshalb ueber die Registry aufgeloest werden (siehe _resolveEntityIds).
  hausverbrauch: "hausverbrauch",
  pv_leistung: "pv_leistung",
  netzleistung: "netzleistung",
  batterieleistung: "batterieleistung",
  fahrplan_batterieleistung: "fahrplan_batterieleistung",
  fahrplan_netzleistung: "fahrplan_netzleistung",
  // Heizstab (heizstab/) — die Sensoren gibt es nur mit konfiguriertem
  // Heizstab. Ohne ihn bleibt die geratene entity_id ohne Zustand; das
  // stört nicht, die Anzeige fragt vorher `heizstab_enabled` ab.
  heizstab_leistung: "heizstab_leistung",
  heizstab_temperatur: "heizstab_temperatur",
  // Auto an der Wallbox (ambibox/). Die Sensoren gibt es nur mit
  // eingerichteter Wallbox; ohne sie bleibt die geratene entity_id ohne
  // Zustand, was nicht stört — die Anzeige fragt vorher `wallbox_type` ab.
  auto_status: "auto_status",
  auto_ladestand: "auto_ladestand",
  auto_ladeleistung: "auto_ladeleistung",
  // Leistungspreis ab 2027 (leistungsspitze.py) — immer vorhanden.
  netzbezug_viertelstunde: "netzbezug_viertelstunde",
  bezugsspitze_monat: "bezugsspitze_monat",
  // Eigene PV-Prognose (pvprognose/) — nur mit eigener Quelle oder Vergleich.
  // Ohne sie bleibt die geratene entity_id ohne Zustand, das stört nicht.
  eigen_leistung: "eigene_prognose_leistung",
  eigen_rest_heute: "eigene_prognose_rest_heute",
  eigen_heute: "eigene_prognose_heute",
  eigen_morgen: "eigene_prognose_morgen",
  eigen_tag_3: "eigene_prognose_tag_3",
  eigen_tag_4: "eigene_prognose_tag_4",
  eigen_tag_5: "eigene_prognose_tag_5",
  eigen_tag_6: "eigene_prognose_tag_6",
  eigen_tag_7: "eigene_prognose_tag_7",
};
const SELECT_SUFFIX = "optimizer";

// Abzeichen für Funktionen im Feldtest: sie sind benutzbar, aber noch nicht
// an genug Anlagen erprobt, um sie wie den Rest zu behandeln. Steht neben
// der Überschrift, nicht im Fließtext — wer die Karte öffnet, soll es sehen,
// ohne dass es den Satz zerreißt.
const BETA_BADGE = `<span style="display:inline-block;margin-left:8px;padding:1px 7px;border-radius:9px;
  background:var(--warning-color,#ff9800);color:#fff;font-size:11px;font-weight:600;
  letter-spacing:.04em;vertical-align:middle">BETA</span>`;

// Was die Einspeise-Karte ohne Quotenmodus als „bei Gemeinschaftsbedarf“
// zählt. Bewusst nicht „an die Gemeinschaft“: PeakShare liefert nur den
// Saldo (Defizit/Überschuss), und bei Überschuss rechnen wir 0 — die
// Gemeinschaft nimmt aber auch dann anteilig auf (Verbrauch ÷ Erzeugung),
// nur lässt sich das ohne Brutto-Werte nicht beziffern.
// Länge des Datumsschlüssels je Zeitraum der Einspeise- und Bezugskarte
// (YYYY-MM-DD, YYYY-MM, YYYY); „gesamt" hat keinen.
const ZEITRAUM_LAENGE = { heute: 10, monat: 7, jahr: 4 };
const MONATSNAMEN = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli",
  "August", "September", "Oktober", "November", "Dezember"];

// Tag, Monat oder Jahr um `schritt` verschieben — gerechnet in UTC, damit
// die Zeitumstellung keinen Tag verschluckt.
function zeitraumVerschieben(schluessel, schritt) {
  const [j, m, t] = String(schluessel).split("-").map(Number);
  if (t) {
    const d = new Date(Date.UTC(j, m - 1, t + schritt));
    return d.toISOString().slice(0, 10);
  }
  if (m) {
    const d = new Date(Date.UTC(j, m - 1 + schritt, 1));
    return d.toISOString().slice(0, 7);
  }
  return String(j + schritt);
}

// „26.10.2026", „Oktober 2026" oder „2026".
function zeitraumName(schluessel) {
  const [j, m, t] = String(schluessel).split("-");
  if (t) return `${t}.${m}.${j}`;
  if (m) return `${MONATSNAMEN[Number(m) - 1]} ${j}`;
  return j;
}

const VIERTELSTUNDEN_FEHLEN = "Für diesen Tag gibt es nur die Tagessumme — die Viertelstunden vergangener Tage werden erst seit dieser Version gespeichert.";

const EINSP_BEDARF_HINWEIS = "„Bei Gemeinschaftsbedarf“ zählt die Einspeisung in Viertelstunden, in denen die Gemeinschaft laut PeakShare-Prognose unterversorgt war, höchstens ihren Restbedarf. Auch bei Überschuss nimmt sie anteilig etwas auf; wie viel, lässt sich ohne ihre Verbrauchs- und Erzeugungsdaten nicht sagen.";

// Treiber, deren Batterie die Spitzenkappung über einen Entladedeckel
// hält (InverterBase.supports_discharge_limit) — seit 2.1.64 alle sieben.
// Ob der Deckel an der konkreten Anlage geht, sagt erst der Treiber
// (Victron: nur mit schreibbarem −1); ohne ihn kappen die Verbraucher allein.
const SPITZENKAPPUNG_BATTERIE_TREIBER = [
  "huawei_sun2000", "fronius_gen24", "sma_smart_energy", "solax_gen4",
  "kostal_plenticore", "sigenergy_sigenstor", "victron_ess",
];

// Erkennungsfarbe des Autos (Wallbox) — Werte-Raster, Energiefluss und
// Auto-Box. Nicht Blau: das ist das Haus.
const AUTO_FARBE = "#7E57C2";
// Mindestabstand „Hausverbrauch decken ab“ über dem Mindestladezustand —
// derselbe Wert wie auto_batterie.HAUS_AB_ABSTAND_PCT.
const AUTO_HAUS_AB_ABSTAND = 5;

// Nur der Startwert, bis _resolveEntityIds die Registry gelesen hat. Der
// Statussensor steht in beiden Schreibweisen drin — Bestandsinstallationen
// haben ..._entscheidung, frische ..._fahrplan_status.
const DEFAULT_WATCHED = [
  "select.eeg_energy_optimizer_optimizer",
  "sensor.eeg_energy_optimizer_entscheidung",
  "sensor.eeg_energy_optimizer_fahrplan_status",
  "sensor.eeg_energy_optimizer_pv_prognose_heute",
  "sensor.eeg_energy_optimizer_pv_prognose_morgen",
  "sensor.eeg_energy_optimizer_verbrauchsprofil",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_heute",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_morgen",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_2",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_3",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_4",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_5",
  "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_6",
];

// _v2: die Schrittfolge hat sich geändert (Sensoren vorn, Parameter hinten) —
// ein gemerkter Zwischenstand aus der alten Folge würde im falschen Schritt
// landen. Der alte Schlüssel verfällt einfach (24-h-Ablauf ohnehin).
const WIZARD_KEY = "eeg_optimizer_wizard_state_v2";

// Schritte 1–3 sind die Sensoren (einmalig), 4–5 die Parameter. Die beiden
// Parameter-Schritte sind inhaltlich identisch mit den Einstellungs-Tabs
// „Anlage & Batterie" und „Tarife & Gemeinschaft" (gleiche Feld-Renderer).
const WIZARD_STEPS = [
  "Willkommen",
  "Wechselrichter",
  "Batterie",
  "PV-Prognose",
  "Anlage & Batterie",
  "Tarife & Gemeinschaft",
  "Zusammenfassung",
];

// Anzeigenamen der Wechselrichter-Typen (Zusammenfassung, Sensor-Übersicht).
const INVERTER_LABELS = {
  huawei_sun2000: "Huawei SUN2000",
  sigenergy_sigenstor: "Sigenergy SigenStor",
  solax_gen4: "SolaX Gen4+",
  fronius_gen24: "Fronius Gen24",
  kostal_plenticore: "Kostal Plenticore",
  sma_smart_energy: "SMA Smart Energy",
  victron_ess: "Victron ESS",
};

// Vom Fahrplan gesteuerte Wechselrichter — alle anderen rechnen und zeigen
// an ("nur Anzeige").
const SCHEDULE_CONTROL_INVERTERS = ["fronius_gen24", "huawei_sun2000", "kostal_plenticore", "sigenergy_sigenstor", "sma_smart_energy", "solax_gen4", "victron_ess"];

// Summe der Aufteilungsschluessel — es zaehlt nur, was auch eine gewaehlte
// Gemeinschaft hat. Der Prozentsatz bleibt im Formular stehen, wenn der
// Nutzer die Gemeinschaft wieder abwaehlt (Vorgabe 50 %); blind mitgezaehlt
// riss er eine 100-%-Grenze, die es gar nicht gibt. Das Backend sieht es
// genauso: gemeinschaften_aus_config verwirft jeden Eintrag ohne Namen,
// unabhaengig vom Anteil.
const anteilssummePct = (d) =>
  (d?.peakshare_community ? Number(d.peakshare_share_pct ?? 0) : 0)
  + (d?.peakshare_community_2 ? Number(d.peakshare_share_pct_2 ?? 0) : 0);


// Kostal ist im Wizard wieder in allen Builds auswählbar (seit 1.3.13-dev).
// Der Flag bleibt als Schalter erhalten, falls ein Treiber künftig erneut
// vorübergehend aus Release-Builds ausgeblendet werden soll (DEV-Erkennung
// über den Cache-Buster der Script-URL, siehe Git-Historie zu 1.3.11).
// energy agent: eine aktive Gemeinschaft ohne API-Schlüssel — ohne ihn kommt
// kein Bedarf, die Gemeinschaft wirkt nicht (Vienna 26.11.2026: Quelle auf
// energy agent umgestellt, Name von PeakShare stehen geblieben, kein
// Schlüssel; nur die Telemetrie merkte es).
const energyAgentLuecke = (d) => d.enable_peakshare !== false
  && d.eeg_demand_source === "energy_agent"
  && !String(d.energy_agent_api_key || "").trim()
  && [["", d.peakshare_community], ["_2", d.peakshare_community_2]]
    .some(([sfx, name]) => name && Number(d[`peakshare_share_pct${sfx}`] ?? 0) > 0);

// OpenADR: Gemeinschaften ohne VTN-Adresse — ohne sie kommt keine OLS, die
// Gemeinschaft wirkt nicht. Rückgabe wie quoteLuecken: die Namen.
const openadrLuecken = (d) => {
  if (d.enable_peakshare === false || d.eeg_demand_source !== "openadr") return [];
  return [["", d.peakshare_community], ["_2", d.peakshare_community_2]]
    .filter(([sfx, name]) => name && Number(d[`peakshare_share_pct${sfx}`] ?? 0) > 0
      && !/^https?:\/\/[^\s/]+/i.test(String(d[`openadr_url${sfx}`] || "").trim()))
    .map(([, name]) => name);
};

// Gemeinschaften im Quotenmodus, denen die Tages-Abnahmequote fehlt — nur
// aktive Einträge (Name und Anteil > 0). Ohne Quote nimmt die Gemeinschaft im
// Modell nichts auf, die Eingabe wäre wirkungslos; deshalb Pflichtfeld.
// Rückgabe: die Namen für die Meldung.
const quoteLuecken = (d) => {
  if (d.enable_peakshare === false || (d.eeg_demand_source || "peakshare") !== "quote") return [];
  return [["", d.peakshare_community], ["_2", d.peakshare_community_2]]
    .filter(([sfx, name]) => name && Number(d[`peakshare_share_pct${sfx}`] ?? 0) > 0
      && !(Number(d[`peakshare_quote_pct${sfx}`] ?? 0) > 0))
    .map(([, name]) => name);
};

// „Batterie aus dem Netz laden" (Beta): nur Einstellungen, Expertenmodus,
// seit 2.1.64 alle sieben Treiber (supports_grid_charge; SolaX nur Gen4/Gen5 —
// ohne Mode 1 wirkt der Schalter im Backend nicht).
// Notschalter, gemeinsam mit schedule.NETZLADEN_FREIGEGEBEN; seit 30.10.2026
// auch in Releases an (docs/DEVELOPMENT.md).
const NETZLADEN_SICHTBAR = true;
const NETZLADEN_TREIBER = [
  "huawei_sun2000", "victron_ess", "fronius_gen24", "sma_smart_energy",
  "solax_gen4", "kostal_plenticore", "sigenergy_sigenstor",
];
const netzladenSichtbar = (d, prefix) =>
  NETZLADEN_SICHTBAR && !!prefix && !!d.expert_mode && NETZLADEN_TREIBER.includes(d.inverter_type);

// Abschnitt „Einspeisung“ / „Bezug“ in den Tarifen — dieselbe Optik in der
// Karte „Bezug“ und im Block jeder Gemeinschaft, damit die beiden Richtungen
// nie ineinanderlaufen.
const tarifAbschnitt = (art, titel) => {
  const farbe = art === "bezug" ? "#ef6c00" : "var(--success-color,#43a047)";
  const icon = art === "bezug" ? "mdi:transmission-tower-import" : "mdi:transmission-tower-export";
  return `<div style="display:flex;align-items:center;gap:8px;margin:14px 0 8px;padding:4px 0 4px 10px;border-left:3px solid ${farbe};font-weight:500">
    <ha-icon icon="${icon}" style="--mdc-icon-size:18px;color:${farbe}"></ha-icon>${titel}</div>`;
};

// Bezugstarife fürs Laden aus dem Netz (Spot-Bezug, Bezug aus der
// Gemeinschaft): im Reiter Tarife, Karte „Bezug“ bzw. bei jeder Gemeinschaft.
// Für jeden Treiber, der aus dem Netz laden kann — auch ohne Expertenmodus,
// weil die Reserve der Spitzenkappung (für alle) sie ebenfalls nutzt.
// Bürgerenergiegemeinschaft am Namen erkennen — dieselbe Regel wie
// schedule.ist_beg im Backend.
const istBeg = (name) => !!name && /\bBEG\b|b(ü|ue)rgerenergie/i.test(String(name));

const bezugTarifeSichtbar = (d, prefix) =>
  NETZLADEN_SICHTBAR && !!prefix && NETZLADEN_TREIBER.includes(d.inverter_type);

// Was dem Netzladen an Bezugstarifen fehlt. Ohne einen Preis, der irgendwo
// billiger ist als die Nacht, kauft der Fahrplan nie — der Schalter wäre
// wirkungslos; deshalb lässt er sich ohne sie gar nicht erst einschalten.
// Spot- und Gemeinschaftsbezug brauchen die Netzgebühr.
// ``serverBezug(name)``: Bezugspreis aus dem Tarifblatt des Vereins (der
// Fahrplan überlagert ihn, gemeinschaftstarif.ueberlagern) — sonst sähe eine
// Ansfeldner Gemeinschaft mit leerem Feld wie „kein Bezug“ aus. Im
// Quotenmodus gibt es keinen Gemeinschaftsbezug (kein Überschuss bekannt).
const bezugTarifLuecken = (d, serverBezug = () => null) => {
  const spot = String(d.schedule_bezug_quelle || "fix") === "spot";
  const gemeinschaft = d.enable_peakshare !== false && (d.eeg_demand_source || "peakshare") !== "quote";
  const eeg = gemeinschaft && [["", d.peakshare_community], ["_2", d.peakshare_community_2]]
    .some(([sfx, name]) => name && (
      Number(serverBezug(name) ?? 0) > 0 || Number(d[`peakshare_bezug_price${sfx}`] ?? 0) > 0));
  const fehlt = [];
  if (!spot && !eeg && !d.schedule_snap_enabled) {
    fehlt.push("ein günstigerer Bezugspreis im Reiter Tarife (Börsenpreis, Bezug aus der Gemeinschaft oder zeitvariable Netzentgelte)");
  }
  if ((spot || eeg) && !d.schedule_netzbereich) {
    fehlt.push("Netzbereich (Spot- und Gemeinschaftsbezug brauchen die Netzgebühr)");
  }
  return fehlt;
};

// Dieselben Lücken beim Speichern — nur, wenn das Netzladen an ist.
const netzladenLuecken = (d, serverBezug) => {
  if (!NETZLADEN_SICHTBAR || !d.expert_mode || !NETZLADEN_TREIBER.includes(d.inverter_type) || !d.schedule_netzladen) return [];
  return bezugTarifLuecken(d, serverBezug);
};

// Auswaehlbar ist genau, was der Fahrplan auch steuern kann (Entscheid
// 28.08.2026): alles andere waere reine Anzeige. Die uebrigen Karten sind
// nur AUSGEBLENDET, ihr Code bleibt vollstaendig — ein Eintrag in
// SCHEDULE_CONTROL_INVERTERS holt sie unveraendert zurueck. Ein bereits
// konfigurierter Fremdtreiber bleibt sichtbar, damit eine bestehende
// Anlage im Wizard nicht ploetzlich ohne Auswahl dasteht.
const istWaehlbarerWr = (key) => SCHEDULE_CONTROL_INVERTERS.includes(key);


// Ab dieser Summe aus Mindest-Ladestand und Mindestreserve warnt die Spitzenkappung.
const KAPPUNG_RESERVE_WARNUNG_PCT = 50;

const WIZARD_DEFAULTS = {
  inverter_type: "huawei_sun2000",
  battery_soc_sensor: "",
  battery_capacity_sensor: "",
  battery_capacity_kwh: 10,
  pv_peak_kwp: "",
  pv_power_sensor: "",
  battery_power_sensor: "",
  grid_power_sensor: "",
  // Fronius / SolarNet split-sensor pairs. When both pair fields are filled
  // the backend redirects battery_power_sensor / grid_power_sensor at the
  // synthetic combined sensor on save.
  battery_power_charge_sensor: "",
  battery_power_discharge_sensor: "",
  grid_power_export_sensor: "",
  grid_power_import_sensor: "",
  huawei_device_id: "",
  // Huawei Master/Slave: alle Batteriegeräte. Bei ≥2 Geräten steuert der
  // Treiber alle Batterien und liefert einen kapazitätsgewichteten Combined-SOC.
  huawei_device_ids: [],
  // Einzelkapazität pro Batteriegerät {device_id: kwh} — für gewichteten
  // Combined-SOC + korrekte Gesamtkapazität bei Master/Slave.
  huawei_battery_capacities: {},
  pv_power_sensor_2: "",
  // Zweite Batterieleistung (Multi-Inverter, z. B. Huawei Master/Slave).
  battery_power_sensor_2: "",
  solax_remotecontrol_power_control: "",
  solax_remotecontrol_active_power: "",
  solax_remotecontrol_autorepeat_duration: "",
  solax_remotecontrol_duration: "",
  solax_remotecontrol_trigger: "",
  solax_selfuse_discharge_min_soc: "",
  // Sigenergy (HACS „sigen"): Steuerentitäten der Anlage, per Registry erkannt.
  sigen_remote_ems_switch: "",
  sigen_remote_ems_mode: "",
  sigen_ess_max_charging_limit: "",
  sigen_ess_max_discharging_limit: "",
  sigen_ess_discharge_cut_off_soc: "",
  sigen_ess_backup_soc: "",
  fronius_modbus_host: "",
  fronius_modbus_port: 502,
  kostal_modbus_host: "",
  kostal_modbus_port: 1502,
  sma_modbus_host: "",
  sma_modbus_port: 502,
  forecast_source: "solcast_solar",
  forecast_remaining_entity: "",
  forecast_tomorrow_entity: "",
  forecast_today_entity: "",
  forecast_day3_entity: "",
  forecast_day4_entity: "",
  forecast_day5_entity: "",
  forecast_day6_entity: "",
  forecast_day7_entity: "",
  // Eigene Berechnung (forecast_source "eigen"): Modulflächen {name, kwp,
  // neigung, azimut} — Azimut als Kompasswert (Süd = 180) — und die
  // pauschalen Systemverluste in Prozent.
  pv_flaechen: [],
  pv_verluste_pct: 14,
  // Prognosevergleich: die andere Quelle läuft mit, ohne zu steuern.
  pv_prognose_vergleich: false,
  // Bilanz: Viertelstunden vergangener Tage für Bezugs- und Einspeise-Karte.
  bilanz_viertelstunden: true,
  lookback_weeks: 4,
  enable_peakshare: true,
  peakshare_community: "BEG",
  // Gemeinschaften der Preisfunktion. Vorbelegt für den typischen Fall: die
  // Einspeisung teilt sich hälftig auf eine BEG und eine EEG auf. Die Namen
  // setzt _loadPeakShareCommunities aus der PeakShare-Liste ein — die API
  // kennt keinen Typ, es entscheidet also der Name. Gewichtung (Ersparnis
  // ohne Geldfluss) gibt es nur bei der EEG: sie spart Netzgebühren, die
  // BEG nicht. Diese Werte gelten NUR für Neueinrichtungen — bestehende
  // Anlagen behalten ihre gespeicherte Konfiguration.
  peakshare_share_pct: 50,
  peakshare_price: 0.082,
  peakshare_price_night: 0.102,
  peakshare_weight: 0,
  peakshare_community_2: "",
  peakshare_share_pct_2: 50,
  peakshare_price_2: 0.082,
  peakshare_price_night_2: 0.102,
  peakshare_weight_2: 0.01,
  // Fahrplan-Tarife (Vorgaben: österreichische Richtwerte, Stand 2026)
  // OeMAG als Vorgabe: der monatliche Marktpreis passt für die meisten
  // Anlagen und muss nicht abgetippt werden. Der feste Wert bleibt als
  // Rückfallwert stehen, falls die OeMAG-Seite nichts liefert.
  schedule_feedin_source: "oemag",
  schedule_feedin_price: 0.082,
  // Spotpreis als Basistarif (aWATTar-API): Marktgebiet und der Abschlag,
  // den der Vermarkter vom Börsenpreis abzieht (0 = voller Spot).
  spot_market_area: "at",
  spot_feedin_fee: 0.02,
  // Prozentualer Abschlag auf den Betrag des Börsenpreises (aWATTar SUNNY
  // Spot 60min: 19). 0 heißt: kein prozentualer Abschlag.
  spot_feedin_fee_pct: 0,
  // aWATTar SUNNY (fester Monatstarif): welche Preisspalte gilt — Verträge
  // bis zum Stichtag 25.02.2026 („alt") oder danach („neu").
  awattar_sunny_vertrag: "neu",
  // Energie AG: Preisvariante und Abschlag (VPI-wertgesichert, deshalb
  // einstellbar). Leer heisst: die Vorgabe des Preisblatts, 1,5 ct.
  energie_ag_variante: "float",
  energie_ag_abschlag: "",
  // Woher der Fahrplan weiß, wie viel die Gemeinschaft aufnimmt: aus der
  // PeakShare-Prognose (Vorgabe) oder aus einer festen Abnahmequote je
  // Gemeinschaft — für Mitglieder, deren Gemeinschaft kein PeakShare hat.
  eeg_demand_source: "peakshare",
  // Nachtsatz der Standardvergütung: 0 heißt „wie am Tag" (kein Nachttarif).
  schedule_feedin_price_night: 0,
  schedule_night_start: "20:00",
  schedule_night_end: "06:00",
  // Bezugspreis in zwei Teilen: Arbeitspreis der Energie (inkl. MwSt) plus
  // Netzgebühr. Die Netzgebühr kommt aus der Verordnung, sobald der
  // Netzbereich gewählt ist (leer = keine eigene, „manual" = Handeingabe in
  // schedule_network_fee). SNAP und WiNAP senken nur den Netzanteil — als
  // Haken, weil Fenster und Rabatt aus der Verordnung kommen.
  schedule_energy_price: 0.20,
  schedule_netzbereich: "",
  schedule_network_fee: 0,
  schedule_snap_enabled: false,
  // Alterungskosten der Batterie: derselbe Wert wie DEFAULT_BATTERY_COST im
  // Backend (schedule.py) — im Feld sichtbar statt nur als Platzhalter.
  schedule_battery_cost: 0.01,

  // Batterie-Leistungsgrenze des Fahrplans (Schlüssel bleibt discharge_power_kw)
  discharge_power_kw: 5.0,
  // Mindest-Ladestand: derselbe Wert wie DEFAULT_MIN_SOC_PCT im Backend.
  schedule_min_soc_pct: 10,
  schedule_sicherheitspuffer_pct: 0,
  // Maximum-Ladestand: 100 heisst bis voll laden (kein eigener Schalter,
  // der Zustand steckt allein im Wert — Migration v27).
  schedule_max_soc_pct: 100,
  // Ladeziel am Abend: 100 wie DEFAULT_LADEZIEL_PCT im Backend, 0 heisst aus.
  schedule_ladeziel_pct: 100,
  // „Vormittags bevorzugt netzdienlich": aus, bis 11 Uhr, 5 ct Bonus
  // (DEFAULT_NETZDIENLICH_* im Backend).
  schedule_netzdienlich: false,
  schedule_netzdienlich_bis: "11:00",
  schedule_netzdienlich_bonus: 0.05,
  // Einspeisegrenze (Guard 1 + LP-Modell). Opt-in.
  grid_export_limit_enabled: false,
  grid_export_limit_kw: 4,
  inverter_ac_limit_kw: "",
  // Heizstab (Fronius Ohmpilot per Modbus TCP) — Opt-in in den Einstellungen.
  heizstab_enabled: false,
  heizstab_host: "",
  heizstab_port: 502,
  heizstab_max_kw: 6,
  heizstab_maxtemp_c: 80,
  heizstab_mintemp_c: 0,
  heizstab_netzbezug: false,
  heizstab_waermewert: 0,
  // Volumen des Puffers und eine Entität, die den Heizstab sperrt,
  // solange eine zweite Wärmequelle den Speicher selbst heizt.
  heizstab_puffer_liter: "",
  heizstab_sperr_entity: "",
  // Wallbox (vorerst nur Ambibox) — reine Anzeige des angesteckten
  // Fahrzeugs. Nur in den Einstellungen und nur im Expertenmodus.
  wallbox_type: "",
  ambibox_host: "",
  ambibox_port: 502,
  ambibox_unit_id: 1,
  ambibox_connector: 1,
  // Welches Vorzeichen die Wallbox als Laden versteht — nicht
  // dokumentiert, deshalb einstellbar (siehe const.py).
  ambibox_charge_sign: "negative",
  // Entladen (Handtest und „Auto als Batterie“) — aus, bis man es bewusst
  // einschaltet (const.py CONF_AMBIBOX_ENTLADEN).
  ambibox_entladen: false,
  // Über welchen Block der Handtest schreibt (const.py, ambibox/modbus.py).
  expert_mode: false,
};

// Gefahren beim Entladen eines Autos, das das Rückspeisen nicht freigibt —
// in den Einstellungen und am Entlade-Knopf des Testbetriebs.
// Die Folgen allein — am Knopf, wo „Force Discharge“ schon davor steht.
const ENTLADEN_FOLGEN = "Das kann Akku, Batteriemanagement und Ladeelektronik des Autos beschädigen, Fehler im Fahrzeug auslösen und die Garantie kosten — im schlimmsten Fall überhitzt der Akku oder es kommt zum Brand.";
const ENTLADEN_GEFAHR = "Rückspeisen belastet den Akku des Autos zusätzlich. Die Ambibox kann mit „Force Discharge“ auch Autos entladen, deren Hersteller das nicht vorsieht (z. B. Ladeprotokoll DIN 70121). Das kann Akku, Batteriemanagement und Ladeelektronik des Autos beschädigen, Fehler im Fahrzeug auslösen und die Garantie kosten — im schlimmsten Fall überhitzt der Akku oder es kommt zum Brand.";

// Solcast sensor names changed across versions — support both conventions
const SOLCAST_DEFAULTS_CANDIDATES = {
  forecast_remaining_entity: [
    "sensor.solcast_pv_forecast_prognose_verbleibende_leistung_heute",
    "sensor.solcast_pv_forecast_prognose_fuer_heute",
  ],
  forecast_tomorrow_entity: [
    "sensor.solcast_pv_forecast_prognose_morgen",
    "sensor.solcast_pv_forecast_prognose_fuer_morgen",
  ],
};

const FORECAST_SOLAR_DEFAULTS = {
  forecast_remaining_entity: "sensor.energy_production_today_remaining",
  forecast_tomorrow_entity: "sensor.energy_production_tomorrow",
};

// Guide-Dialoge — Inhalte werden aus docs/guides/*.md generiert (scripts/build_guides.py)
// und zur Laufzeit von /eeg_optimizer_panel/guide/<datei> geladen.
const DIALOG_CONTENT = {
  huawei: { file: "huawei.html" },
  solcast: { file: "solcast.html" },
  forecast_solar: { file: "forecast_solar.html" },
  prognose_eigen: { file: "prognose_eigen.html" },
  capacity_sensor: { file: "capacity_sensor.html" },
  sigenergy: { file: "sigenergy.html" },
  victron: { file: "victron.html" },
  solax: { file: "solax.html" },
  fronius: { file: "fronius.html" },
  kostal: { file: "kostal.html" },
  sma: { file: "sma.html" },
  einspeisegrenze: { file: "einspeisegrenze.html" },
  heizstab: { file: "heizstab.html" },
  tarife: { file: "tarife.html" },
  anlage_batterie: { file: "anlage_batterie.html" },
  dashboard: { file: "dashboard.html" },
  wallbox: { file: "wallbox.html" },
  einstellungen: { file: "einstellungen.html" },
  spitzenkappung: { file: "spitzenkappung.html" },
  netzladen: { file: "netzladen.html" },
};

// Link auf einen Guide-Dialog — dieselbe Form wie die „Anleitung: …"-Links
// an den Feldern, damit alle Einstiege gleich aussehen.
const anleitungLink = (dialog, text) =>
  `<button class="btn-link btn-tap" data-action="show-dialog" data-dialog="${dialog}">Anleitung: ${text}</button>`;

// Suppress HA-internal unhandled promise rejections that crash the panel
window.addEventListener("unhandledrejection", (e) => {
  const msg = e.reason?.message || String(e.reason || "");
  if (msg.includes("Subscription not found") ||
      msg.includes("Transition was") ||
      msg.includes("message channel closed") ||
      msg.includes("asynchronous response")) {
    e.preventDefault();
    if (msg.includes("Transition")) {
      // Force panel recovery after View Transition failure
      const panel = document.querySelector("eeg-optimizer-panel");
      if (panel && panel._initialized && panel._shadow) {
        if (!panel._shadow.querySelector(".content")) {
          panel._render();
        }
      }
    }
  }
});

// Also suppress synchronous errors from HA internals / extensions
window.addEventListener("error", (e) => {
  const msg = e.message || "";
  if (msg.includes("message channel closed") ||
      msg.includes("asynchronous response")) {
    e.preventDefault();
  }
});

// Format a number with German decimal comma instead of dot.
const fmtDe = (value, decimals = 1) => Number(value).toFixed(decimals).replace(".", ",");

// Für innerHTML außerhalb der Klasse — dieselbe Regel wie _escapeHtml.
const escHtml = (text) => String(text ?? "").replace(/[&<>"']/g, ch => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
));
// Links aus Backend-Antworten: nur http(s), sonst kein Link (javascript: & Co.).
const sichereUrl = (url) => (/^https?:\/\//i.test(String(url ?? "")) ? escHtml(url) : null);

// Preise werden in Cent eingegeben, die Konfiguration haelt Euro je kWh.
// Die Umrechnung sitzt an genau zwei Stellen: hier beim Anzeigen und im
// Eingabepfad an `data-unit="ct"`. Gerundet wird, weil 0.082 * 100 in
// Gleitkomma 8.200000000000001 ergibt — das stand sonst im Feld.
const ctAus = (euro) => Math.round(Number(euro || 0) * 100000) / 1000;
const euroAus = (ct) => Math.round(Number(ct || 0) * 1000) / 100000;

// Ein Zahlenfeld lesen. Cent-Felder tragen data-unit="ct" und werden hier
// zurueckgerechnet — so kann kein einzelnes Feld die Umrechnung vergessen.
// kW-Angabe für Fließtext; "—" ohne Wert.
const kwOhne = (x) => (x == null || !Number.isFinite(Number(x)) ? "—" : `${fmtDe(Number(x), 2)} kW`);

// Steht ein Wert in der Konfiguration? "" und null heißen „Vorgabe“ — eine 0
// dagegen ist bei manchen Feldern eine Aussage (Energie AG: kein Abschlag).
const zahlGesetzt = (x) => x != null && String(x).trim() !== "" && Number.isFinite(Number(x));

// Ablehnung von save_config als Klartext. „unauthorized“ kommt von
// require_admin — HA schickt dazu nur „Unauthorized“.
const speicherFehlerText = (err) => (err?.code === "unauthorized"
  ? "nur für Administratoren"
  : (err?.message || String(err ?? "unbekannter Fehler")));

// WiNAP-Fenster nach der SNE-G-V (§ 7 Abs. 4, § 32 Abs. 4): 23–5 Uhr, erst ab
// 1.10.2027 — wie schedule.py rechnet. Der Begutachtungsentwurf hatte 22–4 Uhr.
const WINAP_FENSTER = "Okt–Mär, 23–5 Uhr, ab Oktober 2027";

// Höchstens so lange wartet ein Dashboard-Render, solange ein Wallbox-Feld
// der Statuskarte (Handtest, Abfahrtszeit) den Fokus hat (_render).
const WALLBOX_FELD_AUFSCHUB_MS = 60000;

const leseZahl = (el) => {
  // data-leer="vorgabe": ein geleertes Feld bleibt leer und das Backend nimmt
  // die Vorgabe. Sonst würde aus einer gelöschten Maximalreserve eine 0 —
  // und 0 schaltet die Reserve ab. Gilt für jedes Feld, bei dem 0 etwas
  // anderes heißt als „nichts eingetragen“ (Energie-AG-Abschlag: 0 = kein
  // Abschlag, leer = 1,5 ct; Systemverluste; Mindestvorteil; Bonus; …).
  if (el.dataset?.leer === "vorgabe" && String(el.value ?? "").trim() === "") return "";
  const roh = parseFloat(el.value) || 0;
  return el.dataset?.unit === "ct" ? euroAus(roh) : roh;
};

// Prognosequellen (forecast_source) mit Anzeigename. „eigen" ist die
// Berechnung in der Integration selbst (pvprognose/) — ohne fremde
// HA-Integration, mit Wetter von Open-Meteo und der Anlage aus der Konfig.
const FORECAST_LABELS = {
  solcast_solar: "Solcast Solar",
  forecast_solar: "Forecast.Solar",
  eigen: "Eigene Berechnung (Open-Meteo)",
};

// Erklärungen zur Flächentabelle der eigenen PV-Prognose — einmal über der
// Tabelle, dieselben Texte als Tooltip an jedem Feld. Kein HTML, keine
// Anführungszeichen: sie landen auch in title-Attributen.
const FLAECHE_HILFE = {
  name: "Frei wählbar, nur zur Übersicht, z. B. Dach Süd oder Garage.",
  kwp: "Summe der Modulleistung dieser Fläche laut Datenblatt, z. B. 20 Module à 450 Wp = 9 kWp.",
  neigung: "Winkel der Module gegen die Waagrechte: 0° liegt flach, 90° steht senkrecht an der Fassade. Übliche Schrägdächer haben 30–35°, aufgeständerte Module am Flachdach 10–15°.",
  azimut: "Himmelsrichtung, in die die Module zeigen, als Kompasswert: 0° Nord, 90° Ost, 180° Süd, 270° West. Die Abkürzung daneben zeigt, ob der Wert stimmt.",
  max_kw: "Nur bei mehreren Wechselrichtern nötig: die AC-Leistung des Geräts, an dem diese Fläche hängt. Beispiel: 10 kWp an einem 8-kW-Wechselrichter, dann 8 eintragen. Leer lassen, wenn alle Flächen an einem Wechselrichter hängen — dann deckelt die AC-Grenzleistung der Anlage die Summe.",
};

// Kompass-Azimut (0 = Nord, 90 = Ost, 180 = Süd, 270 = West) → Himmelsrichtung,
// als Lesehilfe neben dem Gradwert. Dieselbe Konvention wie sun.sun.
const himmelsrichtung = (azimut) => {
  const a = (((Number(azimut) || 0) % 360) + 360) % 360;
  const namen = ["N", "NO", "O", "SO", "S", "SW", "W", "NW"];
  return namen[Math.round(a / 45) % 8];
};

// Netzbereiche laut Anlage I zum ElWG, beschriftet mit dem Netzbetreiber,
// dessen Netz den Bereich bildet. Muss zu NETZBEREICHE in netzentgelt.py
// passen (ein Test vergleicht beide Listen). Die Sätze kommen nicht von
// hier, sondern vom Backend — dieses Verzeichnis trägt nur das Dropdown,
// solange die Antwort noch unterwegs ist.
const NETZBEREICHE = [
  ["burgenland", "Burgenland (Netz Burgenland)"],
  ["kaernten", "Kärnten (KNG-Kärnten Netz)"],
  ["klagenfurt", "Klagenfurt (Energie Klagenfurt)"],
  ["niederoesterreich", "Niederösterreich (Netz NÖ)"],
  ["oberoesterreich", "Oberösterreich (Netz OÖ)"],
  ["linz", "Linz (LINZ NETZ)"],
  ["salzburg", "Salzburg (Salzburg Netz)"],
  ["steiermark", "Steiermark (Energienetze Steiermark)"],
  ["graz", "Graz (Stromnetz Graz)"],
  ["tirol", "Tirol (TINETZ)"],
  ["innsbruck", "Innsbruck (IKB Innsbruck)"],
  ["vorarlberg", "Vorarlberg (Vorarlberger Energienetze)"],
  ["wien", "Wien (Wiener Netze)"],
  ["kleinwalsertal", "Kleinwalsertal (Energieversorgung Kleinwalsertal)"],
];

// Der Bezugspreis ist die Summe aus Arbeitspreis und Netzgebühr; in den
// Fenstern der Verordnung (SNAP im Sommer, ab 2027 WiNAP im Winter) gilt
// der verbilligte Netzsatz. Dieselbe Rechnung wie bezugspreise_aus_config()
// in schedule.py — hier nur für die Anzeige unter den Feldern und in der
// Zusammenfassung. `netze` ist die Antwort von get_netzentgelte; ohne sie
// (noch nicht geladen) zählt nur, was in der Konfiguration steht.
const SNAP_RABATT = 0.2;

// Die Netzsätze dieses Anschlusses in €/kWh brutto: aus der Verordnung zum
// gewählten Netzbereich, sonst die Handeingabe, sonst gar keine.
// Muss dieselbe Rechnung sein wie netzgebuehr_fuer() in netzentgelt.py:
// `ap` ist die SUMME aller kWh-Posten, `snap`/`winap` dieselbe Summe mit
// verbilligtem Netznutzungsentgelt. Die Einzelposten kommen mit, damit die
// Aufschlüsselung sie zeigen kann, ohne zweimal zu rechnen.
const netzsaetze = (d, netze) => {
  const bereich = String(d.schedule_netzbereich || "");
  // Die bundesweiten kWh-Abgaben hängen an keinem Netzbereich.
  const elektrizitaet = (Number(netze?.elektrizitaetsabgabe_netto) || 0) * (Number(netze?.mwst) || 1.2) / 100;
  const foerder = (Number(netze?.foerderbeitrag_netto) || 0) * (Number(netze?.mwst) || 1.2) / 100;
  const abgaben = elektrizitaet + foerder;
  if (bereich === "manual") {
    const nutzung = Number(d.schedule_network_fee) || 0;
    if (!(nutzung > 0)) return null;
    // Das Netzverlustentgelt hängt am Netzbereich — ohne ihn bleibt es draußen.
    return {
      ap: nutzung + abgaben,
      snap: nutzung * (1 - SNAP_RABATT) + abgaben,
      winap: null,
      manuell: true,
      netznutzung: nutzung, netzverlust: 0, elektrizitaet, foerder,
    };
  }
  if (!bereich) return null;
  const treffer = (netze?.bereiche || []).find((b) => b.key === bereich);
  if (!treffer || !(treffer.ap_brutto > 0)) return null;
  const verlust = Number(treffer.verlust_brutto) || 0;
  const fest = verlust + abgaben;
  return {
    ap: treffer.ap_brutto + fest,
    snap: treffer.snap_brutto == null ? null : treffer.snap_brutto + fest,
    winap: treffer.winap_brutto == null ? null : treffer.winap_brutto + fest,
    manuell: false,
    netznutzung: treffer.ap_brutto, netzverlust: verlust, elektrizitaet, foerder,
  };
};

const bezugspreisSumme = (d, netze) =>
  (Number(d.schedule_energy_price) || 0) + (netzsaetze(d, netze)?.ap || 0);
const bezugspreisFenster = (d, netze, welches) => {
  const netz = netzsaetze(d, netze);
  const satz = netz?.[welches];
  if (!netz || satz == null || !(satz < netz.ap)) return null;
  return (Number(d.schedule_energy_price) || 0) + satz;
};
// Woraus sich die Netzgebühr zusammensetzt — aufklappbar unter dem Feld.
// Die Verordnung nennt Nettobeträge je Netzbereich (Netzebene 7); gerechnet
// wird mit brutto, weil der Arbeitspreis daneben auch brutto eingetragen ist.
// Alle Zahlen kommen aus get_netzentgelte, es wird hier nichts geschätzt.
const netzgebuehrDetails = (d, netze) => {
  const netz = netzsaetze(d, netze);
  if (!netz) return "";
  const mwst = Number(netze?.mwst) || 1.2;
  const ustSatz = Math.round((mwst - 1) * 100);
  const ct = (v) => `${fmtDe(v * 100, 3)} ct/kWh`;
  const zeile = (label, wert, stark = false) =>
    `<div style="display:flex;justify-content:space-between;gap:16px;padding:2px 0${stark ? ";border-top:1px solid var(--divider-color);margin-top:4px;padding-top:6px" : ""}">
       <span>${label}</span>
       <span style="font-variant-numeric:tabular-nums${stark ? ";font-weight:600" : ""}">${wert}</span>
     </div>`;
  // Netto zeigen, wo die Quelle netto spricht — die Verordnungen nennen
  // durchwegs Nettobeträge, die Mehrwertsteuer kommt einmal am Ende dazu.
  const netto = netz.ap / mwst;

  // Bei Handeingabe steht schon ein Bruttobetrag im Feld — dann durchgehend
  // brutto zeigen, statt netto und brutto in einer Spalte zu mischen.
  const wie = netz.manuell ? (v) => ct(v) : (v) => `${ct(v / mwst)} netto`;
  let rechnung = zeile(
    netz.manuell ? "Netznutzungsentgelt (Handeingabe)" : "Netznutzungsentgelt, Netzebene 7",
    wie(netz.netznutzung),
  );
  if (!netz.manuell) {
    rechnung += zeile("Netzverlustentgelt", wie(netz.netzverlust));
  }
  rechnung +=
    zeile("Elektrizitätsabgabe", wie(netz.elektrizitaet)) +
    zeile("Erneuerbaren-Förderbeitrag", wie(netz.foerder));
  if (!netz.manuell) {
    rechnung +=
      zeile("Summe netto", ct(netto)) +
      zeile(`+ ${ustSatz} % Umsatzsteuer`, ct(netto * (mwst - 1)));
  }
  rechnung += zeile("= Netzgebühr brutto", ct(netz.ap), true);
  if (netz.snap != null && netz.snap < netz.ap) {
    rechnung += zeile("im SNAP-Fenster (Sommer 10–16 Uhr)", ct(netz.snap));
  }
  if (netz.winap != null && netz.winap < netz.ap) {
    rechnung += zeile(`im WiNAP-Fenster (${WINAP_FENSTER})`, ct(netz.winap));
  }

  // Herkunft je Posten — ein Satz aus der eingebauten Kopie ist nicht falsch,
  // aber er altert, und das soll man sehen.
  const quellen = [];
  if (!netz.manuell) {
    const stand = netze?.stand ? new Date(netze.stand).toLocaleDateString("de-AT") : null;
    quellen.push(
      [netze?.quelle, stand ? `gültig ab ${stand}` : null,
       netze?.aus_snapshot === false ? "aus dem RIS geholt" : "aus der eingebauten Kopie",
      ].filter(Boolean).join(" · "),
    );
    if (netze?.verlust_quelle) quellen.push(netze.verlust_quelle);
  }
  if (netze?.elektrizitaetsabgabe_quelle) quellen.push(netze.elektrizitaetsabgabe_quelle);
  if (netze?.foerderbeitrag_quelle) quellen.push(netze.foerderbeitrag_quelle);
  if (netze?.fehler) quellen.push(`Abruf zuletzt fehlgeschlagen: ${netze.fehler}`);

  let herkunft = quellen.length
    ? `<div style="margin-top:8px;padding-top:8px;border-top:1px solid var(--divider-color)">
         ${quellen.map((q) => `<div>${escHtml(q)}</div>`).join("")}
       </div>`
    : "";
  const risUrl = netz.manuell ? null : sichereUrl(netze?.url);
  if (risUrl) {
    herkunft += `<div style="margin-top:4px"><a href="${risUrl}" target="_blank" rel="noopener">Verordnung im RIS öffnen</a></div>`;
  }

  const hinweis = netz.manuell
    ? `<div style="margin-top:8px">Dein eingetragener Wert gilt als Netznutzungsentgelt. Das
       Netzverlustentgelt hängt am Netzbereich und bleibt bei Handeingabe außen vor — wähle
       deinen Netzbereich, dann kommt es aus der Verordnung dazu. Einen WiNAP gibt es hier
       nicht: ob er für deinen Anschluss schon gilt, ist von hier aus nicht zu sehen.</div>`
    : "";

  return `
    <details style="margin-top:8px">
      <summary style="cursor:pointer;font-size:13px;color:var(--secondary-text-color);user-select:none">
        Wie kommt dieser Wert zustande?
      </summary>
      <div class="help-text" style="margin-top:8px;line-height:1.6">
        ${rechnung}
        ${herkunft}
        ${hinweis}
        <div style="margin-top:8px">Der Fahrplan rechnet mit dem Bruttowert: Er zählt zum Arbeitspreis deines Lieferanten dazu und ergibt den Bezugspreis, gegen den jede gespeicherte Kilowattstunde bewertet wird. Nur das Netznutzungsentgelt wird von SNAP und WiNAP gesenkt — die übrigen Posten gelten rund um die Uhr. Beträge je Zählpunkt statt je Kilowattstunde (Erneuerbaren-Pauschale, Messentgelt, Grundpreis) zählen hier nicht mit: Sie fallen an, egal wie viel gespeichert wird.</div>
      </div>
    </details>`;
};

const bezugspreisText = (d, netze) => {
  const energie = Number(d.schedule_energy_price) || 0;
  if (!(energie > 0)) return "Bezugspreis: — (Arbeitspreis fehlt)";
  const netz = netzsaetze(d, netze);
  let text = `Bezugspreis: <strong>${fmtDe(bezugspreisSumme(d, netze) * 100, 2)} ct/kWh</strong>`;
  if (netz) {
    text += ` (${fmtDe(energie * 100, 2)} Arbeitspreis + ${fmtDe(netz.ap * 100, 2)} Netz)`;
  }
  if (d.schedule_snap_enabled) {
    if (!netz) {
      text += " — die zeitvariablen Sätze wirken erst mit Netzbereich oder Netzgebühr";
    } else {
      const snap = bezugspreisFenster(d, netze, "snap");
      const winap = bezugspreisFenster(d, netze, "winap");
      if (snap != null) {
        text += `<br>Sommer 10–16 Uhr: <strong>${fmtDe(snap * 100, 2)} ct/kWh</strong>`;
      }
      if (winap != null) {
        text += `${snap != null ? " · " : "<br>"}Winter 23–5 Uhr (ab Oktober 2027): <strong>${fmtDe(winap * 100, 2)} ct/kWh</strong>`;
      }
    }
  }
  return text;
};

// Antwortet subscribeEvents so lange nicht, gilt die Anmeldung als verloren
// und der nächste hass-Wechsel startet eine neue.
const AKTIVITAET_ABO_TIMEOUT_MS = 15000;

// Ein Abo abmelden, ohne dass eine tote Verbindung einen Fehler wirft — das
// unsub von home-assistant-js-websocket gibt ein Promise zurück, das dann
// abgelehnt wird.
const aboLoesen = (unsub) => {
  try {
    const r = unsub();
    if (r && typeof r.catch === "function") r.catch(() => { /* already gone */ });
  } catch (_) { /* already gone */ }
};

// Derselbe Protokolleintrag aus Server-Antwort und Live-Event. Der Zeitstempel
// trägt Mikrosekunden; zustand und reason trennen die zwei Quellen im Backend
// (Guard-Lauf und Spitzenkappung), falls sie doch einmal zusammenfallen.
const aktivitaetSchluessel = (e) => `${e?.timestamp}|${e?.zustand}|${e?.reason}`;

class EegOptimizerPanel extends HTMLElement {
  constructor() {
    super();
    this._shadow = this.attachShadow({ mode: "open" });
    this._hass = null;
    this._view = "dashboard";
    this._config = null;
    this._setupComplete = false;
    this._wizardStep = 0;
    this._wizardData = { ...WIZARD_DEFAULTS };
    // Block der zweiten Gemeinschaft: zugeklappt, bis der Nutzer ihn öffnet
    // oder eine zweite Gemeinschaft konfiguriert ist.
    this._gem2Open = false;
    // Home Assistant setzt `narrow` selbst, aber erst nach dem ersten Paint.
    // Bis dahin stand hier `false` — das Handy bekam fuer einen Frame das
    // Desktop-Layout und sprang danach um. Gleiche Schwelle wie HA (870 px).
    this._narrow = (typeof window !== "undefined" && window.matchMedia)
      ? window.matchMedia("(max-width: 870px)").matches : false;
    this._initialized = false;
    // Gemessene Anzeigebreite je Diagramm in CSS-Pixeln. Die Diagramme
    // zeichnen mit viewBox == Anzeigebreite; Schriftgroessen sind dadurch
    // echte Pixel und schrumpfen nicht mit der Kartenbreite. Beim ersten
    // Render ist die Breite unbekannt — dann greift die Schaetzung in _cw(),
    // und _measureCharts() korrigiert sie einen Frame spaeter.
    this._chartW = {};
    this._chartRemeasure = false;
    this._resizeObserver = null;
    // Wochentag, dessen Linie im Verbrauchsprofil hervorgehoben ist (null =
    // heute). Wird per Tipp auf die Legende gesetzt.
    this._profilHighlight = null;
    this._schedScrub = false;
    // Ausschnitt der Zeitachse im Optimierungsplan ({von, bis} in ms) —
    // null zeigt den ganzen Plan. Flüchtig: beim Umstellen von Plan oder
    // Verlauf geht er zurück auf alles.
    this._schedZoom = null;
    this._schedGeste = null;
    this._prerequisites = null;
    this._detectedSensors = null;
    this._wizardLoading = false;
    this._showDialog = null;
    this._guideCache = {};
    this._capacityMode = null;
    this._capacityModeUserSet = false;
    this._activityLog = [];
    this._activityUnsub = null;
    // Abo-Verwaltung siehe _subscribeActivityEvents
    this._activitySubGen = 0;
    this._activitySubPending = false;
    this._activitySubSeit = 0;
    this._activityLadeNr = 0;
    this._activityNachzuegler = null;
    this._activityTotal = 0;
    this._activityHasMore = false;
    this._activityLoadingMore = false;
    this._activityShowAll = false;
    this._activityFilter = ""; // "" = alle, "laden", "entladung", "normal", "wallbox"
    this._activityLogOpen = this._loadPref("activity_log_open", "0", ["0", "1"]) === "1";
    this._loadConfigPending = false;
    this._profilOpen = false;
    // Persisted in localStorage so the user's last choice survives page reloads.
    this._profilChartVariant = this._loadPref("profil_chart_variant", "hourly", ["hourly", "daynight"]);
    // Statusbild und Fahrplan-Zustand werden je Ansichtsbreite getrennt
    // gemerkt — siehe _ansichtsPrefsLaden(), das sie hier und bei jedem
    // Breitenwechsel setzt.
    this._statusViewVariant = "values";
    this._forecastOpen = this._loadPref("forecast_open", "1", ["0", "1"]) === "1";
    this._settingsTab = this._loadPref("settings_tab", "tarife",
      ["tarife", "anlage", "prognose", "verbraucher", "wallbox", "spitzenkappung", "netzladen", "system",
       // Aliasse aus Vorversionen — werden in _renderSettings abgebildet
       "fahrplan", "wechselrichter", "batterie", "gemeinschaft", "advanced",
       "einspeisegrenze", "telemetry", "heizstab"]);
    this._profileRefreshing = false;
    this._profileRefreshResult = null;
    // Welche Bedarfskurven im Fahrplan-Diagramm liegen: "all", ein
    // Gemeinschaftsname oder "off". Kein allowed-Filter — der Name ist frei.
    // Fahrplan-Archiv (Diagnose): Zustand wird beim Öffnen der Einstellungen
    // geholt, die Download-URL ist signiert und nur Minuten gültig.
    this._archivStatus = null;
    this._archivBusy = false;
    // Tagesbilanz (Diagnose, Expertenmodus): wird nur auf Knopfdruck geholt,
    // nicht beim Öffnen der Einstellungen — sie kostet eine Recorder-Abfrage
    // über einen ganzen Tag und ein Archiv-Lesen.
    this._bilanzStatus = null;
    this._bilanzBusy = false;
    // Diagnose der Ansteuerung (Einstellungen → System): Zustand je Bereich,
    // live gepollt, solange ein Test läuft. ``_diagnoseDialog`` ist
    // "start" (Bestätigung vor dem Start) oder "modus" (Hinweis beim
    // Einschalten, wenn noch nie vollständig geprüft wurde).
    this._diagnose = null;
    this._diagnoseBusy = false;
    this._diagnoseTimer = null;
    this._diagnoseDialog = null;
    // Aufgeklappte Schrittliste der laufenden Diagnose — bleibt über das
    // Neuzeichnen alle 2 s offen.
    this._diagnoseDetailsOffen = false;
    this._peakshareData = null;
    this._peakshareDataLoaded = false;

    // Fahrplan: der einzige Aktor. Wird beim Start geladen und zyklisch
    // aktualisiert — die Statuskarte zeigt daraus die Job-Laufzeiten.
    // Die Karte ist das Ergebnis der Integration — sie steht offen, bis der
    // Nutzer sie zuklappt; dann bleibt sie zu (wie das Aktivitätsprotokoll).
    this._scheduleOpen = true;
    this._scheduleData = null;
    this._scheduleLoaded = false;
    // Ambibox: Ergebnis des Verbindungstests aus den Einstellungen. Der
    // Fahrzeugzustand kommt nicht von hier, sondern aus den Sensoren —
    // die schreibt der Controller mit jedem Lesevorgang fort, und das
    // Panel bekommt sie über die State-Subscription live.
    this._ambiboxProbing = false;
    this._ambiboxProbeResult = null;
    // Handbetrieb: gewählte Leistung, Laufzeit und die letzte Rückmeldung.
    this._ambiboxManualKw = 3;
    // Leer (null) = Vorgabe des Backends: 15 min, mit Ziel-Ladestand 8 h.
    this._ambiboxManualMin = null;
    // Optionaler Ziel-Ladestand in % (null = nur nach Zeit).
    this._ambiboxManualBisSoc = null;
    this._ambiboxManualBusy = false;
    this._ambiboxManualMeldung = null;
    this._scheduleBusy = false;
    // Ist-Verlauf im Optimierungsplan: "off" | "12h" | "yesterday".
    // Standard ist der Plan allein — der Recorder wird erst auf Wunsch
    // gelesen. 12 h als Standard-Rueckblick, weil ein laengerer Rueckblick
    // die 48 h Plan auf unter die halbe Diagrammbreite stauchen wuerde.
    // Wie viel vom Plan gezeigt wird (Stunden). 48 ist der ganze Horizont;
    // kürzer gewählt wird die Achse gestaucht und der Abend deutlicher.
    this._schedPlanRange = this._loadPref("sched_plan_h", "48", ["24", "36", "48"]);
    this._schedHistRange = this._loadPref("sched_hist_range", "off",
                                          ["off", "12h", "yesterday"]);
    this._schedHist = null;
    this._schedHistBusy = false;
    this._schedHistError = null;
    // Welche Kurven des Optimierungsplans NICHT gezeichnet werden. Das
    // Diagramm trägt bis zu zwölf Verläufe auf drei Skalen; wer einen
    // einzelnen verfolgen will, kommt gegen die Überlagerung sonst nicht an.
    // Ein Klick auf die Legende nimmt eine Kurve heraus, ein zweiter holt sie
    // zurück. Die ACHSEN bleiben dabei unverändert: sonst sprängen die
    // verbliebenen Kurven bei jedem Klick auf eine andere Höhe, und der
    // Vergleich mit der Karte „Optimierungsgewinn“ (gleiche kW-Skala) wäre
    // hin. Ausnahme ist die EEG-Achse rechts — sie gehört nur diesen Kurven
    // und wird auf die verbliebenen neu gemessen.
    // Gespeichert als Liste von Kennungen, damit die Wahl den Seitenwechsel
    // überlebt; _savePref kann nur Zeichenketten.
    this._schedSerienAus = new Set(
      String(this._loadPref("sched_serien_aus", "") || "").split(",").filter(Boolean),
    );
    // Karte „Optimierungsgewinn": Kennzahl + Vergleichschart „ohne
    // Optimierung" (Auf/Zu bleibt gespeichert), die Geld-Details flüchtig.
    this._gewinnOpen = this._loadPref("gewinn_open", "1", ["0", "1"]) === "1";
    this._gewinnDetailsOpen = false;
    // Karten „Einspeisung" und „Prognosevergleich" lassen sich zuklappen
    // wie der Optimierungsgewinn; Auf/Zu bleibt gespeichert.
    this._einspeisungOpen = this._loadPref("einspeisung_open", "1", ["0", "1"]) === "1";
    this._vergleichOpen = this._loadPref("vergleich_open", "1", ["0", "1"]) === "1";
    this._bezugOpen = this._loadPref("bezug_open", "1", ["0", "1"]) === "1";
    this._lastScheduleReload = 0;
    this._lastPeakshareReload = 0;

    // Karte „Was deine PV bringt": Geldwerte aus der Energiebilanz. Details
    // flüchtig, die Karte selbst ist immer offen — sie ist die Antwort auf
    // die häufigste Frage überhaupt.
    this._bilanz = null;
    this._bilanzBusy = false;
    this._bilanzGeholt = 0;
    this._bilanzDetailsOpen = false;
    // Popup „Monat"/„Jahr" der Bilanzkarte: { zeitraum, punkte, fehler } oder null.
    this._bilanzVerlauf = null;
    // Karte „Einspeisung": Energie statt Geld — was ins Netz ging, woher
    // und wer es genommen hat. Ein Zeitraum auf einmal, gemerkt.
    this._einspeisung = null;
    this._einspeisungBusy = false;
    this._einspeisungGeholt = 0;
    this._einspeisungZeitraum = this._loadPref("einspeisung_zeitraum", "monat", ["heute", "monat", "jahr", "gesamt"]);
    // Angetippter Balken (Index im Raster des Zeitraums) oder null.
    this._einspeisungAuswahl = null;
    // Gewählter Tag, Monat oder Jahr (YYYY-MM-DD, YYYY-MM, YYYY) — null ist
    // der laufende. Flüchtig: beim Öffnen des Panels zählt das Jetzt.
    this._einspeisungDatum = null;
    // Karte „Bezug": dasselbe für den Netzbezug, mit Kosten statt Erlös.
    this._bezug = null;
    this._bezugBusy = false;
    this._bezugGeholt = 0;
    this._bezugZeitraum = this._loadPref("bezug_zeitraum", "monat", ["heute", "monat", "jahr", "gesamt"]);
    this._bezugAuswahl = null;
    this._bezugDatum = null;
    // Karte „Bezugsspitze & Spitzenkappung": ein Monat, live solange offen.
    this._spitzeOpen = this._loadPref("spitze_open", "1", ["0", "1"]) === "1";
    this._spitze = null;
    this._spitzeBusy = false;
    this._spitzeGeholt = 0;
    this._spitzeMonat = null;      // null = laufender Monat
    this._spitzeAuswahl = null;    // angetippter Tag im Diagramm
    this._spitzeTarifOpen = false; // „Was kostet die Spitze?" aufgeklappt
    // Befristeter Eingriff (Pause) — Zustand vom Backend, Dialog und
    // Eingabewerte lokal. Ohne Pause: null.
    this._override = null;
    this._overrideDialog = null;      // "pause" | null
    this._overrideModus = "dauer";    // Endbedingung: "dauer" | "soc"
    this._overrideStunden = 4;
    this._overridePct = 80;
    this._overrideBusy = false;

    this._settingsData = {};
    this._settingsFehler = null;
    // Monatlicher OeMAG-Einspeisetarif — Wert, Monat, Alter und letzter
    // Fehler. Geholt wird er über _ensureOemagTarif(), sobald ihn eine
    // Ansicht zeigt oder jemand auf OeMAG umschaltet.
    this._oemagStatus = null;
    this._oemagBusy = false;
    this._oemagRequested = false;
    // Netznutzungsentgelte je Netzbereich aus der Verordnung. Einmal je
    // Panel-Sitzung geholt — die Sätze gelten ein Jahr, das Backend hält
    // sie ohnehin zwischengespeichert.
    this._netzentgelte = null;
    this._netzentgelteBusy = false;
    this._netzentgelteRequested = false;
    // Spotpreis-Status (Quelle „Strombörse"), gleiche Mechanik wie OeMAG.
    this._spotStatus = null;
    this._spotBusy = false;
    this._spotRequested = false;
    // aWATTar-SUNNY-Status (fester Monatstarif), gleiche Mechanik.
    this._sunnyStatus = null;
    this._sunnyBusy = false;
    this._sunnyRequested = false;
    // Eigene PV-Prognose: Stand des Providers (Einstellungen, Dashboard) und
    // das Ergebnis von „Prognose berechnen" mit ungespeicherten Flächen.
    this._pvPrognoseStatus = null;
    this._pvPrognoseBusy = false;
    this._pvPrognoseRequested = false;
    this._pvProbe = { busy: false, ergebnis: null, fehler: null };
    // Prognosevergleich (Dashboard-Karte): Antwort von get_prognosevergleich,
    // gewählter Tag, Ladezeitpunkt für die halbstündige Auffrischung.
    this._vergleich = null;
    this._vergleichBusy = false;
    this._vergleichGeladen = 0;
    this._vergleichTag = null;
    // Energie AG (Team Sonne Float), gleiche Mechanik.
    this._energieAgStatus = null;
    this._energieAgBusy = false;
    this._energieAgRequested = false;
    this._peakshareCommunitiesCache = [];
    this._peakshareCommunitiesLoading = false;
    // Community-Statistik (Phase 8: Telemetrie-Opt-In)
    this._telemetryStatus = null;
    this._telemetryError = null;
    this._telemetryBusy = false;
    this._lastHassUpdate = Date.now();

    // Recover from network switches / long sleep when tab becomes visible
    this._onVisibilityChange = () => {
      if (document.visibilityState === "visible" && this._hass) {
        const elapsed = Date.now() - this._lastHassUpdate;
        // If no hass update for >30s, the connection likely dropped
        if (elapsed > 30000) {
          console.info("EEG Energy Optimizer: tab visible after " + Math.round(elapsed / 1000) + "s, refreshing");
          this._loadConfigPending = false;
          this._loadConfigWithRetry();
        }
      }
    };
    document.addEventListener("visibilitychange", this._onVisibilityChange);

    // Start watchdog for active-tab connection drops
    this._watchdogInterval = null;
    this._startWatchdog();

    this._ansichtsPrefsLaden();

    // Event delegation on shadow root
    // Legend hover: highlight matching weekday line
    // Fahrplan-Diagramm: der Tooltip folgt dem Zeiger, damit er auch beim
    // Wandern innerhalb eines Slots an der richtigen Stelle sitzt.
    this._shadow.addEventListener("mousemove", (e) => {
      const hit = e.target.closest?.(".sched-hit");
      if (hit) this._showSchedTooltip(hit, e);
    });

    this._shadow.addEventListener("mouseover", (e) => {
      // Fahrplan-Diagramm: Werte des Slots unter dem Zeiger
      const hit = e.target.closest?.(".sched-hit");
      if (hit) this._showSchedTooltip(hit, e);
      const legendItem = e.target.closest(".wl-legend");
      if (!legendItem) return;
      const idx = legendItem.dataset.idx;
      const svg = legendItem.closest("svg");
      if (!svg) return;
      svg.querySelectorAll(".wl").forEach(g => g.classList.remove("wl-legend-hover"));
      const target = svg.querySelector(`.wl[data-idx="${idx}"]`);
      if (target) target.classList.add("wl-legend-hover");
    });
    this._shadow.addEventListener("mouseout", (e) => {
      const hit = e.target.closest?.(".sched-hit");
      if (hit) {
        const tt = hit.closest(".sched-chart-card")?.querySelector(".sched-tooltip");
        if (tt) tt.style.display = "none";
        const svg = hit.ownerSVGElement;
        const cursor = svg?.querySelector(".sched-cursor");
        if (cursor) cursor.style.visibility = "hidden";
        const dot = svg?.querySelector(".sched-cursor-soc");
        if (dot) dot.style.visibility = "hidden";
      }
      const legendItem = e.target.closest(".wl-legend");
      if (!legendItem) return;
      const svg = legendItem.closest("svg");
      if (!svg) return;
      svg.querySelectorAll(".wl").forEach(g => g.classList.remove("wl-legend-hover"));
    });

    // Touch: die Werte im Fahrplan holt man sich mit dem
    // Finger. Nur Maus-Ereignisse genuegten dafuer nicht — iOS erzeugt beim
    // Tippen ein einmaliges mouseover (der Tooltip blieb danach stehen) und
    // beim Wischen gar kein mousemove. Zeiger-Ereignisse koennen beides:
    // ein Tipp zeigt den Wert, Ziehen fuehrt ihn mit (das Ziel bleibt
    // waehrend einer Beruehrung fest, deshalb wird das Element unter dem
    // Finger jedes Mal neu bestimmt).
    this._shadow.addEventListener("pointerdown", (e) => {
      if (e.pointerType === "mouse") return;
      // Zwei Finger im Optimierungsplan zoomen die Zeitachse — dann kein
      // Werte-Zeiger.
      if (this._schedGesteStart(e)) return;
      const hit = e.target.closest?.(".sched-hit");
      if (hit) { this._schedScrub = true; this._showSchedTooltip(hit, e); return; }
      // Daneben tippen raeumt die Werteanzeige wieder ab.
      this._versteckeSchedTooltip();
    }, { passive: true });

    this._shadow.addEventListener("pointermove", (e) => {
      if (e.pointerType === "mouse") return;
      if (this._schedGesteBewegen(e)) return;
      if (!this._schedScrub) return;
      const el = this._shadow.elementFromPoint
        ? this._shadow.elementFromPoint(e.clientX, e.clientY)
        : document.elementFromPoint(e.clientX, e.clientY);
      const hit = el?.closest?.(".sched-hit");
      if (hit) this._showSchedTooltip(hit, e);
    }, { passive: true });

    const scrubEnde = (e) => {
      this._schedScrub = false;
      this._schedGesteEnde(e);
    };
    this._shadow.addEventListener("pointerup", scrubEnde, { passive: true });
    this._shadow.addEventListener("pointercancel", scrubEnde, { passive: true });

    // Am PC: Trackpad-Pinch kommt als Rad mit Strg (ebenso Strg + Mausrad)
    // und zoomt; gezoomt schiebt waagrechtes Wischen bzw. Umschalt + Rad den
    // Ausschnitt. Ein normales Mausrad blättert weiter die Seite.
    //
    // Der Lauscher hängt am Element selbst, nicht am Shadow-Root: Chrome
    // zählt einen Rad-Lauscher am Shadow-Root nicht als blockierend und
    // liefert das Ereignis dann als nicht abbrechbar — preventDefault()
    // verpuffte, und mit dem Diagramm zoomte die ganze Seite mit.
    this.addEventListener("wheel", (e) => {
      const karte = e.composedPath()[0]?.closest?.(".sched-chart-card");
      if (!karte) return;
      if (e.ctrlKey) e.preventDefault();
      const svg = karte.querySelector('svg[data-cw="sched"]');
      const g = this._schedGeo;
      if (!svg || !g) return;
      const quer = Math.abs(e.deltaX) > Math.abs(e.deltaY);
      if (!e.ctrlKey && !(this._schedZoom && (quer || e.shiftKey))) return;
      e.preventDefault();
      const r = svg.getBoundingClientRect();
      const einheit = g.W / (r.width || g.W);
      const anteil = ((e.clientX - r.left) * einheit - g.padL) / g.plotW;
      let { von, breite } = this._schedAusschnitt();
      if (e.ctrlKey) {
        const anker = von + anteil * breite;
        // Firefox meldet Zeilen statt Pixel; eine Zeile ~ 16 px.
        const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
        breite *= Math.exp(Math.max(-50, Math.min(50, dy)) * 0.01);
        von = anker - anteil * breite;
      } else {
        von += ((quer ? e.deltaX : e.deltaY) * einheit / g.plotW) * breite;
      }
      this._schedZoomSetzen(von, breite);
      this._schedZoomZeichnen();
      clearTimeout(this._schedRadTimer);
      this._schedRadTimer = setTimeout(() => this._render(), 250);
    }, { passive: false });

    // Safari am Mac schickt den Trackpad-Pinch nicht als Strg + Rad, sondern
    // als eigene Gesten-Ereignisse — ohne Abfangen zoomt dort die Seite.
    // iOS schickt dieselben Ereignisse beim Zwei-Finger-Pinch zusätzlich zu
    // den Zeiger-Ereignissen; den Pinch zoomt dort schon _schedGeste, ein
    // zweiter Zoomer daneben ließe den Ausschnitt springen.
    const gesteSafari = (e) => {
      const karte = e.composedPath()[0]?.closest?.(".sched-chart-card");
      if (!karte) return;
      e.preventDefault();
      if (this._schedGeste) { this._schedSafari = null; return; }
      const svg = karte.querySelector('svg[data-cw="sched"]');
      const g = this._schedGeo;
      if (!svg || !g) return;
      if (e.type === "gesturestart") {
        const r = svg.getBoundingClientRect();
        const einheit = g.W / (r.width || g.W);
        const anteil = ((e.clientX - r.left) * einheit - g.padL) / g.plotW;
        this._schedSafari = { ...this._schedAusschnitt(), anteil };
        return;
      }
      const b = this._schedSafari;
      if (!b) return;
      if (e.type === "gestureend") {
        this._schedSafari = null;
        this._render();
        return;
      }
      const anker = b.von + b.anteil * b.breite;
      const breite = b.breite / (e.scale || 1);
      this._schedZoomSetzen(anker - b.anteil * breite, breite);
      this._schedZoomZeichnen();
    };
    for (const typ of ["gesturestart", "gesturechange", "gestureend"]) {
      this.addEventListener(typ, gesteSafari, { passive: false });
    }

    // Maus: mit gedrückter linker Taste einen Bereich aufziehen, Loslassen
    // zoomt genau dorthin. Doppelklick zeigt wieder den ganzen Plan.
    this._shadow.addEventListener("pointerdown", (e) => {
      if (e.pointerType !== "mouse" || e.button !== 0) return;
      // Eine Auswahl, deren Loslassen nie ankam, darf nicht beim nächsten
      // Klick irgendwo im Panel zoomen.
      this._schedAuswahl = null;
      const svg = e.target.closest?.('svg[data-cw="sched"]');
      const g = this._schedGeo;
      if (!svg || !g) return;
      e.preventDefault();   // sonst markiert der Browser Text
      const r = svg.getBoundingClientRect();
      const einheit = g.W / (r.width || g.W);
      const links = r.left + g.padL / einheit;
      const rechts = r.left + (g.padL + g.plotW) / einheit;
      if (e.clientX < links || e.clientX > rechts) return;
      try { svg.setPointerCapture(e.pointerId); } catch (_) { /* egal */ }
      this._schedAuswahl = {
        id: e.pointerId, svg, start: e.clientX, x: e.clientX, links, rechts,
        zuletzt: Date.now(), nachholen: false,
      };
    }, { passive: false });

    this._shadow.addEventListener("pointermove", (e) => {
      const a = this._schedAuswahl;
      if (!a || e.pointerId !== a.id) return;
      a.zuletzt = Date.now();
      a.x = Math.min(a.rechts, Math.max(a.links, e.clientX));
      if (Math.abs(a.x - a.start) < 4) return;
      const karte = a.svg.closest(".sched-chart-card");
      const feld = karte?.querySelector(".sched-auswahl");
      if (!feld) return;
      this._versteckeSchedTooltip();
      const kr = karte.getBoundingClientRect();
      const sr = a.svg.getBoundingClientRect();
      feld.style.display = "block";
      feld.style.left = `${Math.min(a.start, a.x) - kr.left}px`;
      feld.style.width = `${Math.abs(a.x - a.start)}px`;
      feld.style.top = `${sr.top - kr.top}px`;
      feld.style.height = `${sr.height}px`;
    });

    const auswahlEnde = (e) => {
      const a = this._schedAuswahl;
      if (!a || e.pointerId !== a.id) return;
      this._schedAuswahl = null;
      const feld = a.svg.closest(".sched-chart-card")?.querySelector(".sched-auswahl");
      if (feld) feld.style.display = "none";
      const g = this._schedGeo;
      if (e.type !== "pointerup" || Math.abs(a.x - a.start) < 8 || !g) {
        if (a.nachholen) this._render();
        return;
      }
      const { von, breite } = this._schedAusschnitt();
      const zeit = (x) => von + ((x - a.links) / (a.rechts - a.links)) * breite;
      const t1 = zeit(Math.min(a.start, a.x)), t2 = zeit(Math.max(a.start, a.x));
      this._schedZoomSetzen(t1, t2 - t1);
      this._render();
    };
    this._shadow.addEventListener("pointerup", auswahlEnde);
    this._shadow.addEventListener("pointercancel", auswahlEnde);
    this._shadow.addEventListener("lostpointercapture", auswahlEnde);

    this._shadow.addEventListener("dblclick", (e) => {
      if (!e.target.closest?.('svg[data-cw="sched"]') || !this._schedZoom) return;
      this._schedZoom = null;
      this._render();
    });

    // Beim Blaettern die Werteanzeige abraeumen: sonst bleibt sie an einer
    // Stelle stehen, die nicht mehr zum Diagramm darunter passt.
    this._onScrollHide = () => {
      if (this._schedScrub) return;
      this._versteckeSchedTooltip();
    };
    window.addEventListener("scroll", this._onScrollHide, { passive: true, capture: true });

    // Info popup toggle for touch devices
    this._shadow.addEventListener("click", (e) => {
      const trigger = e.target.closest(".info-popup-trigger");
      if (trigger) {
        e.stopPropagation();
        // Close any other open popups
        this._shadow.querySelectorAll(".info-popup-trigger.active").forEach(t => {
          if (t !== trigger) t.classList.remove("active");
        });
        trigger.classList.toggle("active");
        return;
      }
      // Close popups when clicking elsewhere
      this._shadow.querySelectorAll(".info-popup-trigger.active").forEach(t => t.classList.remove("active"));

      // Close dialog/info-modal when clicking overlay background (not the card itself)
      if (e.target.classList.contains("dialog-overlay")) {
        this._showDialog = null;
        this._overrideDialog = null;
        this._bilanzVerlauf = null;
        this._diagnoseDialog = null;
        this._render();
        return;
      }
      // Wochentag in der Legende des Verbrauchsprofils antippen: hebt seine
      // Linie hervor. Ohne Maus war das Hervorheben vorher nicht bedienbar.
      const legendeItem = e.target.closest?.(".wl-legend");
      if (legendeItem) {
        const idx = Number(legendeItem.dataset.idx);
        if (!isNaN(idx)) {
          this._profilHighlight = (this._profilHighlight === idx) ? null : idx;
          this._render();
        }
        return;
      }
      // Einspeise-Chart: Der Balken ergibt sich aus der x-Position, nicht aus
      // dem getroffenen Element — eine Viertelstunde ist am Handy 3 px breit,
      // die trifft kein Finger. Ein zweiter Tipp auf denselben hebt auf.
      const einspSvg = e.target.closest("svg[data-einsp-n]");
      if (einspSvg) {
        const box = einspSvg.getBoundingClientRect();
        const ds = einspSvg.dataset;
        const x = (e.clientX - box.left) * Number(ds.einspW) / Math.max(1, box.width);
        const k = Math.floor((x - Number(ds.einspL)) / Number(ds.einspSlot));
        const n = Number(ds.einspN);
        const feld = ["bezug", "spitze"].includes(ds.auswahl) ? `_${ds.auswahl}Auswahl` : "_einspeisungAuswahl";
        this[feld] = k >= 0 && k < n && this[feld] !== k ? k : null;
        this._render();
        return;
      }
      const btn = e.target.closest("[data-action]") || e.target;
      const action = btn?.dataset?.action;
      if (action === "toggle-telemetry") {
        // Checkbox: nutze den (nach Klick aktualisierten) checked-Zustand
        this._handleTelemetryToggle(!!btn.checked);
        return;
      }
      if (action === "forget-telemetry") {
        this._handleTelemetryForget();
        return;
      }
      if (action === "diagnose-details") {
        // Die Karte wird während der Diagnose alle 2 s neu gezeichnet — ein
        // natives <details> klappte dabei jedes Mal wieder zu. Der Zustand
        // liegt deshalb hier, und das native Umschalten wird unterdrückt.
        e.preventDefault();
        this._diagnoseDetailsOffen = !this._diagnoseDetailsOffen;
        this._render();
        return;
      }
      if (action) {
        this._handleAction(action, btn.dataset);
      }
    });

    // Listen for value-changed events from ha-entity-picker
    this._shadow.addEventListener("value-changed", (e) => {
      const target = e.target.closest("[data-field]");
      if (target) {
        const field = target.dataset.field;
        this._wizardData[field] = e.detail?.value || "";
      }
    });

    // Listen for input/change events for native inputs
    this._shadow.addEventListener("input", (e) => {
      // Flächentabelle der eigenen PV-Prognose: eigene Weiche, kein data-field.
      const flaeche = e.target.closest("[data-flaeche]");
      if (flaeche) {
        this._flaecheEingabe(flaeche);
        return;
      }
      // Verbraucherliste der Spitzenkappung: dieselbe Weiche wie die Flächen.
      const verbraucher = e.target.closest("[data-verbraucher]");
      if (verbraucher) {
        this._verbraucherEingabe(verbraucher);
        return;
      }
      // Handtest der Wallbox und Abfahrtszeit: schon beim Tippen übernehmen,
      // ohne Render — die Werte müssen den nächsten Dashboard-Render
      // überleben, und ein Render hier ersetzte den Knopf daneben.
      const manuell = e.target.closest("[data-manual]");
      if (manuell) {
        this._ambiboxManualFeld(manuell);
        return;
      }
      if (e.target.closest("[data-auto-abfahrt-zeit]")) {
        this._autoAbfahrtZeit = e.target.value || null;
        return;
      }
      // Ladestand-Regler „Auto als Batterie“: klemmen und live nachziehen.
      const autoRegler = e.target.closest("[data-auto-regler]");
      if (autoRegler) {
        this._autoReglerEingabe(autoRegler);
        return;
      }
      const target = e.target.closest("[data-field]");
      if (target) {
        const field = target.dataset.field;
        if (field === "override_stunden") {
          this._overrideStunden = parseFloat(target.value) || 4;
          return;
        }
        if (field === "override_pct") {
          this._overridePct = parseFloat(target.value) || 80;
          return;
        }
        // energy agent: Schlüssel übernehmen und sofort prüfen — die
        // gefundenen Gemeinschaften füllen die Auswahl darunter.
        // OpenADR: eine neue Adresse macht das alte Prüfergebnis ungültig.
        const openadrFeld = /^(settings_)?openadr_url(_2)?$/.exec(field || "");
        if (openadrFeld && this._openadrStatus) delete this._openadrStatus[openadrFeld[2] || ""];
        if (field === "energy_agent_api_key" || field === "settings_energy_agent_api_key") {
          const d = field.startsWith("settings_") ? this._settingsData : this._wizardData;
          d.energy_agent_api_key = String(target.value || "").trim();
          if (d === this._wizardData) this._saveWizardProgress();
          this._probeEnergyAgent(d);
          return;
        }
        if (field.startsWith("settings_")) {
          const realField = field.replace("settings_", "");
          const type = target.type;
          if (type === "checkbox") {
            this._settingsData[realField] = target.checked;
            this._render();
          } else if (type === "number") {
            this._settingsData[realField] = leseZahl(target);
            // Der Bezugspreis unter den Feldern rechnet live mit — ohne
            // Render, der den Speichern-Knopf austauschen würde.
            if (realField === "schedule_energy_price" || realField === "schedule_network_fee") {
              this._syncBezugspreis("settings_");
            }
            // Die Warnung zur Mindestreserve rechnet ebenso live mit.
            if (["spitzenkappung_reserve_min_pct", "spitzenkappung_reserve_max_pct",
                 "schedule_min_soc_pct", "schedule_max_soc_pct"].includes(realField)) {
              this._syncKappungWarnung();
            }
          } else {
            this._settingsData[realField] = target.value;
          }
          return;
        }
        // Huawei Master/Slave: Einzelkapazität pro Gerät → dict
        // huawei_battery_capacities[device_id]. Feld: huawei_cap_<device_id>.
        if (field.startsWith("huawei_cap_")) {
          const devId = field.slice("huawei_cap_".length);
          if (!this._wizardData.huawei_battery_capacities) {
            this._wizardData.huawei_battery_capacities = {};
          }
          const v = parseFloat(target.value);
          if (v > 0) this._wizardData.huawei_battery_capacities[devId] = v;
          else delete this._wizardData.huawei_battery_capacities[devId];
          return;
        }
        const type = target.type;
        if (type === "checkbox") {
          // Ein Haken ist an oder aus — target.value wäre immer "on". Die
          // Haken, die Blöcke ein- und ausblenden (expert_mode,
          // enable_peakshare), rendert der change-Handler unten nach.
          this._wizardData[field] = target.checked;
          if (field === "schedule_snap_enabled") this._syncBezugspreis("");
        } else if (type === "number") {
          this._wizardData[field] = leseZahl(target);
          if (field === "schedule_energy_price" || field === "schedule_network_fee") {
            this._syncBezugspreis("");
          }
        } else {
          this._wizardData[field] = target.value;
        }
        // Pflichtfeld gerade ausgefüllt? Dann muss der Weiter-Knopf sofort
        // klickbar werden, ohne dass erst irgendwo anders ein Render ausgelöst
        // wird.
        this._syncWeiterKnopf();
      }
    });

    this._shadow.addEventListener("change", (e) => {
      // Handbetrieb der Wallbox: gehört zu keiner Konfiguration, sondern
      // nur zum Knopf daneben — deshalb vor der data-field-Auswertung.
      const manuell = e.target.closest("[data-manual]");
      if (manuell) {
        this._ambiboxManualFeld(manuell);
        return;
      }
      if (e.target.closest("[data-auto-abfahrt-zeit]")) {
        this._autoAbfahrtZeit = e.target.value || null;
        return;
      }
      // Auswahlfelder über dem Diagramm — kein data-field, sie gehören zu
      // keiner Konfiguration, sondern nur zur Ansicht.
      // Tageswahl der Prognosevergleich-Karte: Ansicht, keine Konfiguration.
      const vglTag = e.target.closest("select[data-vergleich-tag]");
      if (vglTag) {
        this._vergleichTag = vglTag.value;
        this._loadPrognosevergleich(vglTag.value);
        return;
      }
      const chartWahl = e.target.closest("select[data-chart]");
      if (chartWahl) {
        this._chartBereichSetzen(chartWahl.dataset.chart, chartWahl.value);
        return;
      }
      // Flächentabelle der eigenen PV-Prognose: schon im input-Handler
      // übernommen, hier nur die Weiche, damit kein data-field-Vorfahr greift.
      if (e.target.closest("[data-flaeche]")) return;
      if (e.target.closest("[data-verbraucher]")) return;
      if (e.target.closest("[data-auto-regler]")) return;
      const target = e.target.closest("[data-field]");
      if (target) {
        const field = target.dataset.field;
        if (field === "activity_filter") {
          this._activityFilter = target.value;
          this._render();
          return;
        }
        if (field.startsWith("settings_")) {
          const realField = field.replace("settings_", "");
          const type = target.type;
          if (type === "checkbox") {
            this._settingsData[realField] = target.checked;
            if (realField === "enable_peakshare" && target.checked && this._peakshareCommunitiesCache.length === 0) {
              this._loadPeakShareCommunities(this._settingsData);
            }
            // Re-render only for toggles that change UI visibility (e.g. enable_peakshare reveals the community dropdown).
            // For simple number/text inputs we skip _render() — otherwise a click on "Speichern" right after editing
            // a value triggers blur→change→render, which replaces the save button DOM node and swallows the click.
            this._render();
          } else if (type === "number") {
            this._settingsData[realField] = leseZahl(target);
            // KEIN Render bei Zahlenfeldern. Früher wurde hier fürs
            // Nachtfenster nachgezogen, weil es nur mit eingetragenem
            // Nachtsatz sichtbar war; beide Nachtfenster stehen jetzt immer
            // da, der Nachzug ist damit weg. Das ist auch der sichere
            // Zustand: ein Render zwischen mousedown und mouseup ersetzt den
            // Speichern-Knopf, und der Klick verpufft (siehe oben).
          } else {
            this._settingsData[realField] = target.value;
            // Ein <select> ist weder checkbox noch number und landete hier
            // ohne Render: die Quelle der Standardvergütung blendet aber
            // ganze Blöcke um (OeMAG-Wert statt Eingabefeld, kein eigener
            // Nachtsatz). Das war der Grund, warum das Umschalten auf OeMAG
            // sichtbar nichts tat.
            if (realField === "schedule_feedin_source") {
              if (target.value === "oemag" || target.value === "oemag_estimate") this._ensureOemagTarif();
              if (target.value === "spot") this._ensureSpotStatus();
              if (target.value === "awattar_sunny") this._ensureSunnyStatus();
              if (target.value === "energie_ag" || target.value === "energie_ag_estimate") this._ensureEnergieAgStatus();
              this._render();
            }
            // Die Vertragsvariante blendet den angezeigten SUNNY-Wert um.
            if (realField === "awattar_sunny_vertrag") this._render();
            // Bezugstarif fürs Laden aus dem Netz: Spot blendet die Aufschläge ein.
            if (realField === "schedule_bezug_quelle") {
              if (target.value === "spot") this._ensureSpotStatus();
              this._render();
            }
            // Quellenwechsel der PV-Prognose: Sensoren vorbelegen bzw.
            // Flächen anlegen, dann die passenden Felder zeigen.
            if (realField === "forecast_source") {
              this._applyForecastDefaults(target.value, this._settingsData);
              if (target.value === "eigen") this._ensurePvPrognoseStatus();
              this._render();
            }
            // Dasselbe fuer die Energie-AG-Variante (Mindestverguetung).
            if (realField === "energie_ag_variante") this._render();
            // Die Bedarfsquelle tauscht die PeakShare-Auswahl gegen Namens-
            // und Quotenfelder.
            if (realField === "eeg_demand_source") {
              // PeakShare und energy agent kennen verschiedene Gemeinschaften.
              this._peakshareCommunitiesCache = [];
              if (!["quote", "openadr"].includes(target.value)) this._loadPeakShareCommunities(this._settingsData, true);
              this._render();
            }
            // Der Wallbox-Typ blendet Adresse, Port, Unit-ID, Ladepunkt und
            // den Verbindungstest ein. Ohne Render war die Auswahl gesetzt,
            // aber es gab kein Feld für die IP-Adresse.
            if (realField === "wallbox_type") this._render();
            // Der Netzbereich tauscht den Hinweis mit dem Satz aus der
            // Verordnung und blendet bei „Von Hand eintragen" das Feld ein.
            if (realField === "schedule_netzbereich") this._render();
          }
          return;
        }
        if (field === "expert_mode") {
          this._wizardData[field] = target.checked;
          this._saveWizardProgress();
          this._render();
          return;
        }
        if (field === "enable_peakshare") {
          this._wizardData[field] = target.checked;
          if (target.checked && this._peakshareCommunitiesCache.length === 0) {
            this._loadPeakShareCommunities(this._wizardData);
          }
          this._saveWizardProgress();
          this._render();
          return;
        }
        // Wizard-Zahlenfelder speichert der input-Handler. Hier stand früher
        // ein Render-Nachzug fürs konditionale Nachtfenster — es steht jetzt
        // immer da, und ein Render beim Verlassen des Feldes würde nur den
        // gerade angeklickten Knopf unter dem Mauszeiger austauschen.
        if (target.tagName === "SELECT") {
          this._wizardData[field] = target.value;
          if (field === "forecast_source") {
            this._applyForecastDefaults(target.value);
            this._render();
          } else if (field === "schedule_feedin_source") {
            if (target.value === "oemag" || target.value === "oemag_estimate") this._ensureOemagTarif();
            if (target.value === "spot") this._ensureSpotStatus();
            if (target.value === "awattar_sunny") this._ensureSunnyStatus();
            if (target.value === "energie_ag" || target.value === "energie_ag_estimate") this._ensureEnergieAgStatus();
            this._saveWizardProgress();
            this._render();
          } else if (field === "eeg_demand_source") {
            this._peakshareCommunitiesCache = [];
            if (!["quote", "openadr"].includes(target.value)) this._loadPeakShareCommunities(this._wizardData, true);
            this._saveWizardProgress();
            this._render();
          } else if (
            field === "awattar_sunny_vertrag"
            // Der Netzbereich tauscht den Hinweis mit dem Satz aus der
            // Verordnung und blendet bei „Von Hand eintragen" das Feld ein.
            || field === "schedule_netzbereich"
          ) {
            this._saveWizardProgress();
            this._render();
          }
        } else if (target.type === "radio") {
          this._wizardData[field] = target.value;
        }
      }
    });
  }

  // localStorage-backed UI preferences (e.g. last-selected chart variants).
  // Wrapped so SSR/test environments without window.localStorage don't crash.
  _loadPref(key, fallback, allowed) {
    try {
      const raw = window.localStorage?.getItem(`eeg_optimizer_panel_${key}`);
      if (raw && (!allowed || allowed.includes(raw))) return raw;
    } catch (e) { /* ignore */ }
    return fallback;
  }

  // Einen Tag, Monat oder Jahr vor oder zurück (schritt ±1); 0 springt
  // zurück auf den laufenden. Grenzen sind der älteste aufgezeichnete Tag
  // und heute — darüber hinaus gibt es nichts zu zeigen.
  _chartDatumSetzen(art, schritt) {
    if (art !== "einspeisung" && art !== "bezug") return;
    const d = this[`_${art}`];
    const zeitraum = this[`_${art}Zeitraum`];
    const laenge = ZEITRAUM_LAENGE[zeitraum];
    if (!d || !laenge) return;
    const neuester = String(d.neuester || d.bilanztag).slice(0, laenge);
    let ziel = null;
    if (schritt) {
      const von = this[`_${art}Datum`] || d.auswahl || neuester;
      ziel = zeitraumVerschieben(von, schritt);
      const aeltester = String(d.aeltester || neuester).slice(0, laenge);
      if (ziel < aeltester || ziel > neuester) return;
      if (ziel === neuester) ziel = null;
    }
    if (ziel === this[`_${art}Datum`]) return;
    this[`_${art}Datum`] = ziel;
    this[`_${art}Auswahl`] = null;
    this._loadKarte(art);
    this._render();
  }

  // Ausschnitt des Plans oder Umfang des Rueckblicks umstellen. Zwei
  // Bedienwege fuehren hierher: das Auswahlfeld am Handy (change) und der
  // Segmentumschalter am Desktop (Klick) — die Logik darf nur einmal
  // existieren, sonst laufen localStorage und Nachladen auseinander.
  _chartBereichSetzen(art, wert) {
    if (art === "einspeisung" || art === "bezug") {
      if (!["heute", "monat", "jahr", "gesamt"].includes(wert)) return;
      const datum = this[`_${art}Datum`];
      this[`_${art}Zeitraum`] = wert;
      this[`_${art}Auswahl`] = null;
      // Vom Tag zum Monat bleibt man im Monat dieses Tages; feiner geht
      // nicht eindeutig, dann gilt der laufende Zeitraum.
      const laenge = ZEITRAUM_LAENGE[wert];
      this[`_${art}Datum`] = datum && laenge && datum.length > laenge ? datum.slice(0, laenge) : null;
      this._savePref(`${art}_zeitraum`, wert);
      this._loadKarte(art);
      this._render();
      return;
    }
    this._schedZoom = null;
    if (art === "plan") {
      this._schedPlanRange = wert;
      this._savePref("sched_plan_h", wert);
    } else {
      this._schedHistRange = wert;
      this._savePref("sched_hist_range", wert);
      this._schedHistError = null;
      if (wert !== "off") this._loadScheduleHistory();
    }
    this._render();
  }

  // Eine Kurve des Optimierungsplans aus- oder wieder einblenden.
  // Gegenstück zu den Legendenknöpfen in _renderSchedule().
  _schedSerieUmschalten(key) {
    if (!key) return;
    if (this._schedSerienAus.has(key)) this._schedSerienAus.delete(key);
    else this._schedSerienAus.add(key);
    this._savePref("sched_serien_aus", [...this._schedSerienAus].join(","));
    this._render();
  }

  // Alle wieder einblenden — der Weg zurück, ohne jede Kurve einzeln
  // anzutippen. Der Knopf steht nur da, solange überhaupt etwas fehlt.
  _schedSerienAlleZeigen() {
    if (!this._schedSerienAus.size) return;
    this._schedSerienAus.clear();
    this._savePref("sched_serien_aus", "");
    this._render();
  }

  _savePref(key, value) {
    try {
      window.localStorage?.setItem(`eeg_optimizer_panel_${key}`, String(value));
    } catch (e) { /* ignore */ }
  }

  // Holt den Tarif einmal je Sitzung, sobald ihn jemand sehen will: beim
  // Umschalten auf OeMAG und beim Rendern einer Ansicht, die ihn zeigt.
  // Ein fehlgeschlagener Abruf wird nicht wiederholt (sonst Retry-Sturm bei
  // jedem Render) — dafür gibt es „Jetzt holen".
  // Die Netzentgelt-Tabelle holen, sobald sie jemand braucht (Tarif-Felder
  // im Assistenten oder in den Einstellungen). Ein Abruf je Sitzung genügt.
  _ensureNetzentgelte() {
    if (this._netzentgelte !== null || this._netzentgelteBusy || this._netzentgelteRequested) return;
    this._netzentgelteRequested = true;
    this._loadNetzentgelte();
  }

  async _loadNetzentgelte(refresh = false) {
    if (this._netzentgelteBusy || !this._hass) {
      // Ohne hass gab es keinen Versuch — die Sperre darf nicht stehen bleiben.
      if (!this._hass) this._netzentgelteRequested = false;
      return;
    }
    this._netzentgelteBusy = true;
    try {
      this._netzentgelte = await this._hass.callWS({
        type: "eeg_optimizer/get_netzentgelte",
        ...(refresh ? { refresh: true } : {}),
      });
    } catch (e) {
      console.warn("Netzentgelte nicht abrufbar:", e);
      // bereiche: [] statt null — sonst hielte _ensureNetzentgelte den
      // Stand für ungeholt und fragte bei jedem Render erneut an.
      this._netzentgelte = { bereiche: [], fehler: e?.message || String(e) };
    } finally {
      this._netzentgelteBusy = false;
      this._netzentgelteRequested = false;
      this._render();
    }
  }

  _ensureOemagTarif() {
    // Bei Quelle „hochgerechnet" muss der Status auch die Hochrechnung
    // tragen — ein früherer Abruf ohne sie zählt dann nicht als geladen.
    const fehlt = this._oemagStatus === null
      || (this._oemagSchaetzungGewuenscht() && this._oemagStatus.schaetzung === undefined);
    if (!fehlt || this._oemagBusy || this._oemagRequested) return;
    this._oemagRequested = true;
    this._loadOemagTarif();
  }

  // Ist irgendwo (Einstellungen, Assistent, gespeicherte Konfiguration) die
  // Hochrechnung als Quelle gewählt? Dann fragt das Panel sie beim
  // OeMAG-Status mit an — ohne diese Wahl kostet sie niemanden einen Abruf.
  _oemagSchaetzungGewuenscht() {
    return [this._settingsData, this._wizardData, this._config]
      .some((d) => d && d.schedule_feedin_source === "oemag_estimate");
  }

  // Liefert PeakShare Daten für diese Anlage? Nur bei aktiver Gemeinschaft
  // UND Bedarfsquelle „Prognose" — mit fester Abnahmequote gibt es weder
  // Bedarfskurven noch einen Cache-Stand, den man anzeigen könnte.
  _peakshareAktiv() {
    const c = this._config || {};
    return c.enable_peakshare !== false && (c.eeg_demand_source || "peakshare") !== "quote";
  }

  // Geldwerte der Energiebilanz. Kein eigener Timer: Ein Render stößt das
  // Nachladen an, wenn die Werte älter als eine Minute sind — und weil das
  // Laden den Zeitstempel setzt, kann daraus keine Schleife werden.
  _ensureBilanz() {
    if (this._bilanzBusy || !this._hass) return;
    const alter = Date.now() - this._bilanzGeholt;
    if (this._bilanz !== null && alter < 60000) return;
    this._loadBilanz();
    this._loadOverride();
  }

  // Wie _ensureBilanz: ein Render stößt das Nachladen an, höchstens einmal
  // pro Minute — und nur, solange die Karte zu sehen und aufgeklappt ist;
  // jede Abfrage bewertet im Backend den laufenden Tag. Ein Wechsel des
  // Zeitraums lädt sofort (_chartBereichSetzen). art: "einspeisung" | "bezug".
  _ensureKarte(art) {
    if (this[`_${art}Busy`] || !this._hass) return;
    if (!this._zeigt(art) || !this[`_${art}Open`]) return;
    const d = this[`_${art}`];
    const alter = Date.now() - this[`_${art}Geholt`];
    if (d !== null && alter < 60000
        && d.zeitraum === this[`_${art}Zeitraum`]
        && d.angefragt === this[`_${art}Datum`]) return;
    this._loadKarte(art);
  }

  async _loadKarte(art) {
    if (!this._hass) return;
    const zeitraum = this[`_${art}Zeitraum`];
    const datum = this[`_${art}Datum`];
    // Nur die jüngste Anfrage zählt — für Antwort, Fehler UND das Ende:
    // Eine ältere, die nach der neueren scheitert, überschrieb sonst deren
    // Daten; eine ältere, die vorher endet, gab Busy frei, und _ensureKarte
    // schickte eine dritte, doppelte Anfrage hinterher.
    const nr = (this[`_${art}Anfrage`] || 0) + 1;
    this[`_${art}Anfrage`] = nr;
    const juengste = () => nr === this[`_${art}Anfrage`];
    this[`_${art}Busy`] = true;
    try {
      const r = await this._hass.callWS({
        type: `eeg_optimizer/get_${art}`, zeitraum, ...(datum ? { datum } : {}),
      });
      // Hat der Nutzer inzwischen weitergeschaltet, gilt die neuere Anfrage.
      // zeitraum aus der Anfrage, nicht aus der Antwort: {verfuegbar: false}
      // trägt keinen, und _ensureKarte hielte die Antwort sonst für veraltet
      // und fragte bei jedem Render neu.
      if (juengste() && zeitraum === this[`_${art}Zeitraum`] && datum === this[`_${art}Datum`]) {
        this[`_${art}`] = { ...r, zeitraum, angefragt: datum };
      }
    } catch (e) {
      console.warn(`${art} nicht abrufbar:`, e);
      if (juengste()) this[`_${art}`] = { verfuegbar: false, zeitraum, angefragt: datum };
    } finally {
      if (juengste()) {
        this[`_${art}Busy`] = false;
        this[`_${art}Geholt`] = Date.now();
        this._render();
      }
    }
  }

  // Wie _ensureKarte, aber alle 30 s: Die laufende Viertelstunde und der
  // Zustand der Spitzenkappung ändern sich schneller als Tageswerte.
  _ensureSpitze() {
    if (this._spitzeBusy || !this._hass) return;
    if (!this._zeigt("spitze") || !this._spitzeOpen) return;
    const d = this._spitze;
    if (d !== null && Date.now() - this._spitzeGeholt < 30000 && d.angefragt === this._spitzeMonat) return;
    this._loadSpitze();
  }

  async _loadSpitze() {
    if (!this._hass) return;
    const monat = this._spitzeMonat;
    this._spitzeBusy = true;
    try {
      const r = await this._hass.callWS({
        type: "eeg_optimizer/get_spitze", ...(monat ? { monat } : {}),
      });
      if (monat === this._spitzeMonat) {
        if (monat && r?.verfuegbar === false) {
          this._spitzeMonat = null;
          this._spitze = null;
        } else {
          this._spitze = { ...r, angefragt: monat };
        }
      }
    } catch (e) {
      console.warn("Bezugsspitze nicht abrufbar:", e);
      // Ein Vormonat, der nicht geht, soll die Karte nicht verschwinden
      // lassen (und nicht alle 30 s erneut scheitern): zurück zum laufenden.
      this._spitze = monat ? null : { verfuegbar: false, angefragt: monat };
      if (monat && monat === this._spitzeMonat) this._spitzeMonat = null;
    } finally {
      this._spitzeBusy = false;
      this._spitzeGeholt = Date.now();
      this._render();
    }
  }

  async _loadOverride() {
    if (!this._hass) return;
    try {
      const r = await this._hass.callWS({ type: "eeg_optimizer/get_override" });
      this._override = r && r.aktiv ? r : null;
    } catch (e) {
      // nicht kritisch — der Banner fehlt dann eben bis zum naechsten Takt
    }
  }

  async _loadBilanz() {
    if (this._bilanzBusy || !this._hass) return;
    this._bilanzBusy = true;
    try {
      this._bilanz = await this._hass.callWS({ type: "eeg_optimizer/get_bilanz" });
    } catch (e) {
      console.warn("Energiebilanz nicht abrufbar:", e);
      this._bilanz = { verfuegbar: false };
    } finally {
      this._bilanzBusy = false;
      this._bilanzGeholt = Date.now();
      this._render();
    }
  }

  _ensureSpotStatus() {
    if (this._spotStatus !== null || this._spotBusy || this._spotRequested) return;
    this._spotRequested = true;
    this._loadSpotStatus();
  }

  async _loadSpotStatus(refresh = false) {
    if (this._spotBusy || !this._hass) {
      if (!this._hass) this._spotRequested = false;
      return;
    }
    this._spotBusy = true;
    if (refresh) this._render();
    try {
      this._spotStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_spot_preis",
        ...(refresh ? { refresh: true } : {}),
      });
    } catch (e) {
      console.warn("Spotpreis nicht abrufbar:", e);
      this._spotStatus = { preis: null, fehler: e?.message || String(e) };
    } finally {
      this._spotBusy = false;
      this._render();
    }
  }

  // aWATTar SUNNY (fester Monatstarif): dieselbe Mechanik wie beim Spotpreis
  // — einmal je Sitzung holen, sobald ihn eine Ansicht zeigt; „Jetzt holen"
  // erzwingt einen neuen Abruf.
  // Tarife der Gemeinschaften vom Server (gemeinschaftstarif.py). Neu
  // gefragt, sobald sich die gewählten Namen ändern — auch ungespeichert.
  _ensureGemTarif(d) {
    const schluessel = `${d.peakshare_community || ""}|${d.peakshare_community_2 || ""}`;
    if (this._gemTarifBusy || this._gemTarifSchluessel === schluessel || !this._hass) return;
    this._gemTarifSchluessel = schluessel;
    this._loadGemTarif(d);
  }

  async _loadGemTarif(d, refresh = false) {
    if (this._gemTarifBusy || !this._hass) return;
    this._gemTarifBusy = true;
    try {
      this._gemTarif = await this._hass.callWS({
        type: "eeg_optimizer/get_gemeinschaftstarif",
        peakshare_community: d.peakshare_community || "",
        peakshare_community_2: d.peakshare_community_2 || "",
        ...(refresh ? { refresh: true } : {}),
      });
    } catch (e) {
      console.warn("Gemeinschaftstarife nicht abrufbar:", e);
      this._gemTarif = { gemeinschaften: [], fehler: e?.message || String(e) };
    } finally {
      this._gemTarifBusy = false;
      this._render();
    }
  }

  // Server-Eintrag einer Gemeinschaft mit heute gültigem Tarif, oder null.
  _gemTarifEintrag(name) {
    if (!name) return null;
    const g = (this._gemTarif?.gemeinschaften || []).find(x => x.name === name);
    return g && g.tarif ? g : null;
  }

  // Derselbe, aber nur wenn er auch gilt (Schalter an).
  _gemTarifFuer(d, name) {
    return d.gemeinschaftstarif_auto === false ? null : this._gemTarifEintrag(name);
  }

  // Bezugspreis je Gemeinschaftsname aus dem Tarifblatt (für bezugTarifLuecken).
  _serverBezug(d) {
    return (name) => this._gemTarifFuer(d, name)?.tarif?.bezug ?? null;
  }

  // Kasten im Block der Gemeinschaft: was der Server sagt, und der Schalter.
  // Der Schalter ist einer für beide Gemeinschaften (gemeinschaftstarif_auto).
  _gemTarifInfo(g, aktiv, prefix) {
    const ct = (v) => `${fmtDe(Number(v) * 100, 2)} ct`;
    const datum = (iso) => { const [y, m, t] = String(iso).split("-"); return `${t}.${m}.${y}`; };
    const t = g.tarif;
    const nacht = t.einspeisung_nacht != null
      ? `, ${t.nacht === "sonne" ? "nach Sonnenuntergang" : "nachts"} ${ct(t.einspeisung_nacht)}`
      : "";
    const bezug = t.bezug != null ? ` · Bezug ${ct(t.bezug)} brutto` : "";
    // Der Link kommt vom Telemetrie-Server: nur http(s) wird ein Link,
    // javascript:/data: liefen sonst im Kontext des HA-Frontends.
    const quelleUrl = sichereUrl(t.quelle);
    const quelle = quelleUrl
      ? ` · <a href="${quelleUrl}" target="_blank" rel="noopener noreferrer">Tarifblatt</a>` : "";
    const naechster = g.naechster
      ? `<br>Ab ${datum(g.naechster.gueltig_ab)}: ${ct(g.naechster.einspeisung_tag)}${
          g.naechster.einspeisung_nacht != null ? ` / ${ct(g.naechster.einspeisung_nacht)}` : ""} — wechselt von selbst.`
      : "";
    const farbe = aktiv ? "var(--success-color, #4caf50)" : "var(--divider-color)";
    return `
      <div style="border-left:3px solid ${farbe};padding:6px 10px;margin:0 0 10px;font-size:12px;line-height:1.6">
        <strong>Tarif von ${this._escapeHtml(g.verband_name)}</strong>, gültig ab ${datum(t.gueltig_ab)}:
        Einspeisung ${ct(t.einspeisung_tag)} netto${nacht}${bezug}${quelle}
        ${t.hinweis ? `<br><span style="color:var(--secondary-text-color)">${this._escapeHtml(t.hinweis)}</span>` : ""}
        ${naechster}
        <br><span style="color:var(--secondary-text-color)">${aktiv
          ? "Wird automatisch übernommen — die Felder unten folgen dem Tarifblatt."
          : "Nicht übernommen — es gelten deine eigenen Werte."}</span>
        <div><button class="btn-secondary" style="margin-top:6px;padding:4px 10px"
          data-action="${prefix ? "toggle-settings-feature" : "toggle-feature"}"
          data-feature="gemeinschaftstarif_auto" data-on="${aktiv ? "1" : "0"}">${aktiv
            ? "Eigene Werte verwenden" : "Tarif automatisch übernehmen"}</button></div>
      </div>`;
  }

  _ensureSunnyStatus() {
    if (this._sunnyStatus !== null || this._sunnyBusy || this._sunnyRequested) return;
    this._sunnyRequested = true;
    this._loadSunnyStatus();
  }

  async _loadSunnyStatus(refresh = false) {
    if (this._sunnyBusy || !this._hass) {
      if (!this._hass) this._sunnyRequested = false;
      return;
    }
    this._sunnyBusy = true;
    if (refresh) this._render();
    try {
      this._sunnyStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_awattar_sunny",
        ...(refresh ? { refresh: true } : {}),
      });
    } catch (e) {
      console.warn("aWATTar-SUNNY-Tarif nicht abrufbar:", e);
      this._sunnyStatus = { neu: null, alt: null, fehler: e?.message || String(e) };
    } finally {
      this._sunnyBusy = false;
      this._render();
    }
  }

  // Energie AG „Team Sonne Float": dieselbe Mechanik. Der Abschlag geht mit,
  // damit die Vorschau schon beim Tippen stimmt — er ist wertgesichert und
  // deshalb einstellbar, und eine Vorschau mit dem gespeicherten statt dem
  // getippten Abschlag zeigte einen Preis, den niemand bekommt.
  _ensureEnergieAgStatus() {
    if (this._energieAgStatus !== null || this._energieAgBusy || this._energieAgRequested) return;
    this._energieAgRequested = true;
    this._loadEnergieAgStatus();
  }

  async _loadEnergieAgStatus(refresh = false) {
    if (this._energieAgBusy || !this._hass) {
      if (!this._hass) this._energieAgRequested = false;
      return;
    }
    this._energieAgBusy = true;
    if (refresh) this._render();
    try {
      // Der getippte Abschlag hat Vorrang vor dem gespeicherten: Die
      // Einstellungen tragen ihn in `_settingsData`, solange nicht
      // gespeichert ist.
      const abschlag = this._settingsData?.energie_ag_abschlag
        ?? this._config?.energie_ag_abschlag;
      this._energieAgStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_energie_ag",
        ...(refresh ? { refresh: true } : {}),
        ...(abschlag != null && abschlag !== "" && !isNaN(Number(abschlag))
          ? { abschlag: Number(abschlag) } : {}),
      });
    } catch (e) {
      console.warn("Energie-AG-Tarif nicht abrufbar:", e);
      this._energieAgStatus = {
        float: null, loyal_float: null, fehler: e?.message || String(e),
      };
    } finally {
      this._energieAgBusy = false;
      this._render();
    }
  }

  async _loadArchivStatus() {
    if (this._archivBusy || !this._hass) return;
    this._archivBusy = true;
    try {
      this._archivStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_schedule_archive",
      });
    } catch (e) {
      console.warn("Fahrplan-Archiv nicht abrufbar:", e);
      this._archivStatus = { aktiv: false, fehler: e?.message || String(e) };
    } finally {
      this._archivBusy = false;
      this._render();
    }
  }

  async _tagesbilanzJetzt() {
    if (this._bilanzBusy || !this._hass) return;
    this._bilanzBusy = true;
    this._bilanzStatus = null;
    this._render();
    try {
      this._bilanzStatus = await this._hass.callWS({
        type: "eeg_optimizer/tagesbilanz_jetzt",
      });
    } catch (e) {
      console.warn("Tagesbilanz nicht rechenbar:", e);
      this._bilanzStatus = { fehler: e?.message || String(e), bilanzen: [] };
    } finally {
      this._bilanzBusy = false;
      this._render();
    }
  }

  _bilanzKarte() {
    const b = this._bilanzStatus;
    const abw = (plan, ist) => {
      if (plan == null || ist == null) return "";
      const d = ist - plan;
      const vz = d >= 0 ? "+" : "−";
      return `<span style="color:var(--secondary-text-color)"> (${vz}${fmtDe(Math.abs(d), 1)})</span>`;
    };
    const kwh = (v) => (v == null ? "—" : `${fmtDe(v, 1)} kWh`);

    let ergebnis = "";
    if (this._bilanzBusy) {
      ergebnis = `<div class="help-text" style="margin-top:10px">Wird gerechnet…</div>`;
    } else if (b?.fehler) {
      ergebnis = `<div class="help-text" style="margin-top:10px;color:#e53935">Nicht rechenbar: ${this._escapeHtml(b.fehler)}</div>`;
    } else if (b && !b.bilanzen?.length) {
      ergebnis = `<div class="help-text" style="margin-top:10px">Für ${this._escapeHtml(b.tag || "gestern")} kam keine Bilanz zustande — meist fehlen Messwerte, weil die Anlage noch nicht lange genug läuft. Der Ladestand und die Leistungen müssen für 95 % des Tages in der Datenbank stehen.</div>`;
    } else if (b) {
      const zeilen = b.bilanzen.map(z => {
        const vorlauf = z.event_type === "fahrplan_tag_48h" ? "48 h" : "24 h";
        const ohnePlan = z.predicted_pv_kwh == null;
        return `
          <tr>
            <td style="padding:4px 10px 4px 0;white-space:nowrap">${vorlauf}</td>
            <td style="padding:4px 10px 4px 0;white-space:nowrap">${ohnePlan ? "—" : kwh(z.predicted_pv_kwh)}</td>
            <td style="padding:4px 10px 4px 0;white-space:nowrap">${kwh(z.actual_pv_kwh)}${abw(z.predicted_pv_kwh, z.actual_pv_kwh)}</td>
            <td style="padding:4px 10px 4px 0;white-space:nowrap">${ohnePlan ? "—" : kwh(z.predicted_consumption_kwh)}</td>
            <td style="padding:4px 0;white-space:nowrap">${kwh(z.actual_consumption_kwh)}${abw(z.predicted_consumption_kwh, z.actual_consumption_kwh)}</td>
          </tr>`;
      }).join("");
      const erste = b.bilanzen[0];
      const gesendet = b.telemetrie_aktiv
        ? `${b.gesendet} von ${b.bilanzen.length} an das Backend gesendet`
        : "nur gerechnet — die Telemetrie ist nicht aktiv";
      ergebnis = `
        <div style="margin-top:12px;font-size:13px;color:var(--primary-text-color)">
          <strong>${this._escapeHtml(b.tag || "")}</strong> · ${this._escapeHtml(gesendet)}
        </div>
        <div style="overflow-x:auto;margin-top:8px">
          <table style="border-collapse:collapse;font-size:13px">
            <thead>
              <tr style="color:var(--secondary-text-color);font-size:12px;text-align:left">
                <th style="padding:0 10px 4px 0;font-weight:500">Vorlauf</th>
                <th style="padding:0 10px 4px 0;font-weight:500">PV geplant</th>
                <th style="padding:0 10px 4px 0;font-weight:500">PV gemessen</th>
                <th style="padding:0 10px 4px 0;font-weight:500">Verbrauch geplant</th>
                <th style="padding:0 0 4px;font-weight:500">Verbrauch gemessen</th>
              </tr>
            </thead>
            <tbody>${zeilen}</tbody>
          </table>
        </div>
        <div class="help-text" style="margin-top:8px">
          Eingespeist ${kwh(erste?.grid_export_kwh)}, höchste Einspeiseleistung
          ${erste?.peak_power_kw == null ? "—" : `${fmtDe(erste.peak_power_kw, 2)} kW`},
          Ladestand ${erste?.soc_start_pct == null ? "—" : `${erste.soc_start_pct} %`}
          → ${erste?.soc_end_pct == null ? "—" : `${erste.soc_end_pct} %`}.
          ${b.bilanzen.length === 1
            ? "Nur eine Zeile: für den 48-Stunden-Vorlauf lag kein Plan vor, der den ganzen Tag abdeckt — bei Forecast.Solar ist das der Normalfall, die Prognose reicht dort nur bis zum Ende des Folgetags."
            : ""}
        </div>`;
    }

    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 8px">Tagesbilanz</h3>
        <div class="help-text">Stellt für den letzten abgeschlossenen Tag gegenüber, was der Fahrplan an PV-Ertrag und Verbrauch erwartet hatte und was gemessen wurde — mit zwei Prognose-Vorläufen, dem Plan vom Vorabend und dem von zwei Tagen vorher. Läuft sonst automatisch nachts um 00:15. Gerechnet wird aus der Datenbank und dem Fahrplan-Archiv, es entstehen keine neuen Aufzeichnungen.</div>
        <button class="btn-secondary" data-action="tagesbilanz-jetzt" style="margin-top:10px" ${this._bilanzBusy ? "disabled" : ""}>${this._bilanzBusy ? "Rechnet…" : "Jetzt rechnen"}</button>
        ${ergebnis}
      </div>`;
  }

  // Karten des Dashboards, die sich in den Einstellungen ausblenden lassen.
  // Eine Anzeige-Vorliebe, keine Einstellung der Anlage: gemerkt je Gerät
  // im localStorage (`ansicht_<id>` = "0"), nicht im Config-Entry — dort
  // löste jedes Umschalten ein Neuladen der Integration samt Planlauf aus,
  // verlangte Adminrechte und galt für alle Nutzer. Die Statuskarte bleibt
  // immer — sie trägt die Steuerung.
  static get ANSICHT_KARTEN() {
    return [
      ["plan", "Optimierungsplan"],
      ["bilanz", "Was deine PV bringt"],
      ["einspeisung", "Einspeisung"],
      ["bezug", "Bezug"],
      ["spitze", "Bezugsspitze & Spitzenkappung"],
      ["gewinn", "Optimierungsgewinn"],
      ["prognosevergleich", "Prognosevergleich"],
      ["prognose", "Energieprognose (7 Tage)"],
      ["profil", "Verbrauchsprofil"],
      ["aktivitaet", "Aktivitätsprotokoll"],
    ];
  }

  _zeigt(id) {
    return this._loadPref(`ansicht_${id}`, "1", ["0", "1"]) !== "0";
  }

  _ansichtUmschalten(id) {
    if (!this.constructor.ANSICHT_KARTEN.some(([k]) => k === id)) return;
    this._savePref(`ansicht_${id}`, this._zeigt(id) ? "0" : "1");
    this._render();
  }

  _ansichtKarte() {
    const zeilen = this.constructor.ANSICHT_KARTEN.map(([id, name]) => {
      const an = this._zeigt(id);
      return `
        <label class="log-checkbox" data-action="toggle-ansicht" data-karte="${id}" style="color:var(--primary-text-color)">
          <input type="checkbox" ${an ? "checked" : ""} style="pointer-events:none;margin:0;width:18px;height:18px"> ${name}
        </label>`;
    }).join("");
    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Dashboard</h3>
        <div class="help-text" style="margin-bottom:8px">Welche Karten das Dashboard zeigt — auf diesem Gerät, wirkt sofort und ohne Speichern. Ausgeblendet heißt nur nicht angezeigt: gerechnet, gesteuert und gespeichert wird weiter wie bisher. Der Status oben ist immer zu sehen.</div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));column-gap:12px">${zeilen}</div>
      </div>`;
  }

  _viertelstundenKarte(d) {
    // Die Vorgabe steht in DEFAULTS; ältere Einrichtungen kennen den
    // Schlüssel noch nicht und gelten damit als eingeschaltet.
    const an = d.bilanz_viertelstunden !== false;
    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Verlauf vergangener Tage</h3>
        ${this._featureCard({
          on: an,
          action: "toggle-settings-feature",
          feature: "bilanz_viertelstunden",
          icon: "mdi:chart-timeline-variant",
          titel: "Viertelstunden speichern",
          beschreibung: "Legt beim Tageswechsel Bezug, Einspeisung und Kosten je Viertelstunde ab. Damit zeigen die Karten „Bezug“ und „Einspeisung“ auch für einen vergangenen Tag den Verlauf, nicht nur die Summe. Aufbewahrt wird wie die Tagesbilanz (400 Tage), nach einem Jahr knapp 2 MB. Ausgeschaltet wird nichts mehr abgelegt; bereits gespeicherte Tage bleiben sichtbar.",
        })}
      </div>`;
  }

  _archivKarte() {
    const a = this._archivStatus;
    const mb = (bytes) => bytes >= 1048576
      ? `${fmtDe(bytes / 1048576, 1)} MB`
      : `${fmtDe(Math.max(bytes, 0) / 1024, 0)} kB`;
    let zeile;
    if (this._archivBusy || a === null) {
      zeile = "Zustand wird geholt…";
    } else if (a.fehler) {
      zeile = `Nicht abrufbar: ${this._escapeHtml(a.fehler)}`;
    } else if (!a.aktiv) {
      zeile = "Das Archiv läuft erst, wenn die Einrichtung abgeschlossen ist.";
    } else if (!a.eintraege) {
      zeile = "Noch keine Fahrpläne abgelegt — der erste kommt mit dem nächsten Rechenlauf.";
    } else {
      zeile = `<strong>${a.eintraege} Fahrpläne</strong> von ${this._escapeHtml(a.von || "?")}`
        + ` bis ${this._escapeHtml(a.bis || "?")} (${mb(a.bytes || 0)})`;
    }
    const knopf = a?.aktiv && a.eintraege && a.download_url
      ? `<a href="${this._escapeHtml(a.download_url)}" download
            style="display:inline-block;margin-top:10px;padding:8px 16px;border-radius:8px;background:var(--primary-color);color:#fff;text-decoration:none;font-size:14px">Archiv herunterladen</a>`
      : (a?.aktiv && a.eintraege && a.nur_admin
        ? `<div class="help-text" style="margin-top:8px">Herunterladen können nur Administratoren — das Archiv enthält Einstellungen und Messverlauf.</div>`
        : "");
    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 8px">Fahrplan-Archiv</h3>
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${zeile}</div>
        <div class="help-text" style="margin-top:6px">Alle ${a?.takt_minuten ?? 15} Minuten wird der gerechnete Fahrplan abgelegt, zusätzlich bei jeder deutlichen Planänderung. Aufbewahrt werden ${a?.aufbewahrung_tage ?? 7} Tage. Das Archiv enthält alle Eingangsgrößen des Modells, die Einstellungen und den gemessenen Verlauf — genug, um einen Lauf nachzurechnen und weiterzugeben.</div>
        ${knopf}
        <button class="btn-link" data-action="refresh-archiv" style="font-size:12px;padding:0;margin-top:8px;display:block" ${this._archivBusy ? "disabled" : ""}>Zustand aktualisieren</button>
      </div>`;
  }

  // ── Diagnose der Ansteuerung ──────────────────────────────────────
  async _loadDiagnose() {
    if (!this._hass) return null;
    try {
      this._diagnose = await this._hass.callWS({ type: "eeg_optimizer/get_diagnose" });
    } catch (e) {
      console.warn("Diagnose nicht abrufbar:", e);
      this._diagnose = { verfuegbar: false, fehler: e?.message || String(e) };
    }
    // Solange der Test läuft, alle 2 s nachfragen — nur dann, nur in den
    // Einstellungen (sonst schriebe jede Antwort das Dashboard neu) und
    // nicht in einer abgehängten Instanz (das globale Flag gehört der
    // jeweils neuesten). Beim Wiedereinhängen und Öffnen der Einstellungen
    // geht es von selbst weiter.
    if (this._diagnoseTimer) { clearTimeout(this._diagnoseTimer); this._diagnoseTimer = null; }
    if (this._diagnose?.laeuft && this.isConnected && this._view === "settings") {
      this._diagnoseTimer = setTimeout(() => {
        this._diagnoseTimer = null;
        this._loadDiagnose();
      }, 2000);
    }
    this._render();
    return this._diagnose;
  }

  async _diagnoseStarten() {
    if (this._diagnoseBusy || !this._hass) return;
    this._diagnoseBusy = true;
    this._diagnoseDialog = null;
    this._render();
    try {
      const res = await this._hass.callWS({ type: "eeg_optimizer/diagnose_start" });
      if (!res?.success) this._showToast(res?.error || "Diagnose konnte nicht starten.");
    } catch (e) {
      this._showToast(`Diagnose konnte nicht starten: ${e?.message || e}`);
    } finally {
      this._diagnoseBusy = false;
      await this._loadDiagnose();
    }
  }

  async _diagnoseAbbrechen() {
    if (!this._hass) return;
    try {
      await this._hass.callWS({ type: "eeg_optimizer/diagnose_stop" });
    } catch (e) {
      console.warn("Diagnose-Abbruch fehlgeschlagen:", e);
    }
    await this._loadDiagnose();
  }

  async _diagnoseHerunterladen() {
    if (!this._hass) return;
    try {
      const res = await this._hass.callWS({ type: "eeg_optimizer/get_diagnose", protokoll: true });
      const protokoll = res?.letztes;
      if (!protokoll) { this._showToast("Es gibt noch kein Diagnoseprotokoll."); return; }
      const datei = {
        ...protokoll,
        // Zum Weitergeben: der Stand aller Bereiche, nicht nur dieses Laufs.
        bereiche_gesamt: res.bereiche,
        heruntergeladen: new Date().toISOString(),
      };
      const blob = new Blob([JSON.stringify(datei, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const stempel = (protokoll.gestartet || "").replace(/[-:]/g, "").slice(0, 13).replace("T", "-");
      const a = document.createElement("a");
      a.href = url;
      a.download = `eeg-diagnose-${stempel || "protokoll"}.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      this._showToast(`Protokoll nicht abrufbar: ${e?.message || e}`);
    }
  }

  // Einschalten aus dem Dashboard: Wurde die Ansteuerung nie vollständig
  // geprüft (oder läuft der Test gerade), erst ein Hinweis — sonst sofort.
  async _modusEinMitHinweis() {
    // Immer frisch: Ein Test kann auf einem anderen Gerät laufen oder dort
    // längst bestanden sein — der Stand hier ist nur so alt wie der letzte
    // Besuch der Einstellungen.
    const diag = await this._loadDiagnose();
    if (diag?.verfuegbar && (diag.laeuft || diag.nie_vollstaendig)) {
      this._diagnoseDialog = "modus";
      this._render();
      return;
    }
    this._modusSetzen("Ein");
  }

  // Lehnt HA ab (keine Rechte an der Entität, Integration lädt gerade neu),
  // springt der Schalter sonst einfach nicht um — ohne Hinweis und mit einer
  // unbehandelten Promise-Ablehnung.
  async _modusSetzen(modus) {
    try {
      await this._hass.callService("select", "select_option", {
        entity_id: this._entityIds?.select || "select.eeg_energy_optimizer_optimizer",
        option: modus,
      });
    } catch (e) {
      console.warn("Modus nicht setzbar:", e);
      this._showToast(`Modus „${modus}“ ließ sich nicht setzen: ${e?.message || e}`);
    }
  }

  _diagnoseErgebnisChip(ergebnis, { ohneIcon = false } = {}) {
    const ART = {
      ok: ["mdi:check-circle", "var(--success-color,#43a047)", "bestanden"],
      teilweise: ["mdi:circle-half-full", "var(--warning-color,#ff9800)", "teilweise"],
      unklar: ["mdi:help-circle", "var(--warning-color,#ff9800)", "unklar"],
      fehler: ["mdi:close-circle", "var(--error-color,#db4437)", "fehlgeschlagen"],
      uebersprungen: ["mdi:minus-circle-outline", "var(--secondary-text-color)", "übersprungen"],
      abgebrochen: ["mdi:stop-circle-outline", "var(--secondary-text-color)", "abgebrochen"],
    };
    const [icon, farbe, text] = ART[ergebnis] || ["mdi:circle-outline", "var(--secondary-text-color)", "noch nie geprüft"];
    return `<span style="display:inline-flex;align-items:center;gap:4px;color:${farbe};white-space:nowrap">`
      + `${ohneIcon ? "" : `<ha-icon icon="${icon}" style="--mdc-icon-size:16px"></ha-icon>`}${text}</span>`;
  }

  _diagnoseZeit(iso) {
    if (!iso) return "";
    const t = new Date(iso);
    if (isNaN(t)) return "";
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(t.getDate())}.${pad(t.getMonth() + 1)}. ${pad(t.getHours())}:${pad(t.getMinutes())}`;
  }

  // Kurze Namen und Symbole der sechs Bereiche — für Kacheln und Schrittleiste.
  static get DIAG_BEREICHE() {
    return {
      vorpruefung: { kurz: "Start", icon: "mdi:clipboard-check-outline" },
      ladelimit: { kurz: "Laden", icon: "mdi:battery-lock" },
      entladung: { kurz: "Entladen", icon: "mdi:transmission-tower-export" },
      freigabe: { kurz: "Freigabe", icon: "mdi:autorenew" },
      deckel: { kurz: "Deckel", icon: "mdi:battery-arrow-down-outline" },
      netzladung: { kurz: "Netz", icon: "mdi:transmission-tower-import" },
    };
  }

  // Ergebnis eines Bereichs während des Laufs, aus seinen Schritten: der
  // schlimmste zählt, neutrale Schritte (Ausgangslage, Abschluss) nicht —
  // dieselbe Regel wie im Backend, nur ohne die Feinheiten.
  _diagnoseBereichLive(schritte) {
    const RANG = { fehler: 5, unklar: 4, abgebrochen: 3, teilweise: 2, ok: 1, uebersprungen: 0 };
    const zaehlen = schritte.filter((s) => s.ergebnis && !(s.neutral && (s.ergebnis === "ok" || s.ergebnis === "teilweise")));
    if (!zaehlen.length) return schritte.some((s) => s.ergebnis) ? "ok" : null;
    if (zaehlen.some((s) => s.ergebnis === "ok") && !zaehlen.some((s) => RANG[s.ergebnis] > 2)) return "ok";
    return zaehlen.reduce((a, s) => (RANG[s.ergebnis] > RANG[a] ? s.ergebnis : a), "uebersprungen");
  }

  // Ein Satz, was gerade passiert — statt der technischen Schrittnamen.
  _diagnoseJetztText(sch) {
    if (!sch || sch.ergebnis) {
      return ["Die Anlage beruhigt sich", "Der Ausgangszustand wird gemessen, bevor der nächste Befehl kommt."];
    }
    const t = sch.titel || "";
    if (t.startsWith("Warten auf den Watchdog")) return ["Wartet auf den Wechselrichter", "Er hält die Batterie nach dem letzten Befehl noch fest — das kann ein paar Minuten dauern."];
    switch (sch.bereich) {
      case "vorpruefung": return ["Verbindung wird geprüft", "Ist der Wechselrichter erreichbar, sind die Messwerte lesbar?"];
      case "ladelimit": return t.includes(" 0 kW")
        ? ["Laden wird gesperrt", "Die Batterie sollte aufhören zu laden."]
        : ["Laden wird auf 1 kW begrenzt", "Die Batterie sollte mit etwa 1 kW laden."];
      case "entladung": return ["Batterie speist ins Netz", "Die Einspeisung sollte um etwa 1 kW steigen."];
      case "freigabe": return t.startsWith("Abschluss")
        ? ["Alles wird freigegeben", "Der Wechselrichter geht zurück in seinen Automatikbetrieb."]
        : ["Freigabe", "Der Wechselrichter sollte in seinen Automatikbetrieb zurückkehren."];
      case "deckel":
        if (t.includes("aufheben")) return ["Deckel wird aufgehoben", "Die Batterie sollte wieder mehr hergeben."];
        if (t.includes(" 0 kW")) return ["Batterie wird angehalten", "Sie sollte nichts mehr hergeben, das Haus bezieht aus dem Netz."];
        return ["Entladung wird gedeckelt", "Die Batterie sollte höchstens etwa 0,5 kW hergeben."];
      case "netzladung": return ["Batterie lädt aus dem Netz", "Sie sollte mit etwa 1 kW laden, auch ohne Sonne."];
      default: return [t, ""];
    }
  }

  // Animationen laufen nach jedem Neuzeichnen von vorn los (das Panel
  // schreibt innerHTML neu, alle 2 s). Eine negative Verzögerung nach der
  // Uhrzeit hält den Kreisel in Phase, statt dass er springt.
  _diagnosePhase(periodeMs) {
    return `animation-delay:-${(Date.now() % periodeMs) / 1000}s`;
  }

  _diagnoseLiveWerte(p) {
    const zahl = (v) => (v == null ? "–" : Math.abs(Number(v)).toLocaleString("de-AT", { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
    const soc = p.soc == null ? null : Math.max(0, Math.min(100, Number(p.soc)));
    const socFarbe = soc == null ? "var(--disabled-text-color,#9e9e9e)"
      : soc < 20 ? "var(--error-color,#db4437)" : soc < 50 ? "var(--warning-color,#ff9800)" : "var(--success-color,#43a047)";
    const ruhe = 0.05;
    const batt = p.batt == null ? null : Number(p.batt);
    const netz = p.netz == null ? null : Number(p.netz);
    const battText = batt == null ? "–" : batt > ruhe ? "lädt" : batt < -ruhe ? "entlädt" : "ruht";
    const battIcon = batt == null ? "mdi:battery" : batt > ruhe ? "mdi:arrow-up-bold" : batt < -ruhe ? "mdi:arrow-down-bold" : "mdi:pause";
    const netzText = netz == null ? "–" : netz > ruhe ? "speist ein" : netz < -ruhe ? "bezieht" : "ausgeglichen";
    const netzIcon = netz == null ? "mdi:transmission-tower" : netz > ruhe ? "mdi:arrow-right-bold" : netz < -ruhe ? "mdi:arrow-left-bold" : "mdi:minus";
    const kachel = (icon, farbe, wert, text, richtungIcon) => `
      <div class="diag-wert">
        <ha-icon icon="${icon}" style="--mdc-icon-size:20px;color:${farbe}"></ha-icon>
        <div class="diag-wert-zahl">${wert}<small> kW</small></div>
        <div class="diag-wert-text">${richtungIcon ? `<ha-icon icon="${richtungIcon}" style="--mdc-icon-size:13px"></ha-icon>` : ""}${text}</div>
      </div>`;
    return `
      <div class="diag-live">
        <div class="diag-akku" title="Ladestand">
          <div class="diag-akku-kopf"></div>
          <div class="diag-akku-koerper">
            <div class="diag-akku-fuellung" style="height:${soc ?? 0}%;background:${socFarbe}"></div>
            <div class="diag-akku-zahl">${soc == null ? "–" : Math.round(soc) + "<small>%</small>"}</div>
          </div>
        </div>
        <div class="diag-werte">
          ${kachel("mdi:solar-power-variant", "#f9a825", zahl(p.pv), "PV", null)}
          ${kachel("mdi:home-battery", socFarbe, zahl(batt), battText, battIcon)}
          ${kachel("mdi:transmission-tower", "var(--primary-color,#03a9f4)", zahl(netz), netzText, netzIcon)}
          ${kachel("mdi:home-outline", "var(--secondary-text-color)", zahl(p.haus), "Haus", null)}
        </div>
      </div>`;
  }

  _diagnoseKarte() {
    const g = this._diagnose;
    const esc = (x) => this._escapeHtml(x == null ? "" : String(x));
    const titel = `<h3 class="settings-karte-titel" style="margin:0 0 8px">Ansteuerung prüfen</h3>`;
    if (!g) {
      return `<div class="card" style="margin-bottom:16px">${titel}
        <div class="help-text">Wird geladen…</div></div>`;
    }
    if (!g.verfuegbar) {
      return `<div class="card" style="margin-bottom:16px">${titel}
        <div class="help-text">${g.fehler ? `Nicht abrufbar: ${esc(g.fehler)}` : "Dieser Wechselrichter wird nicht gesteuert — es gibt keine Schreibbefehle zu prüfen."}</div></div>`;
    }
    const admin = this._hass?.user?.is_admin !== false;
    const META = this.constructor.DIAG_BEREICHE;
    const reihe = g.reihenfolge || Object.keys(g.bereiche || {});
    const FARBE = {
      ok: "var(--success-color,#43a047)", teilweise: "var(--warning-color,#ff9800)",
      unklar: "var(--warning-color,#ff9800)", fehler: "var(--error-color,#db4437)",
    };
    const ICON = {
      ok: "mdi:check", teilweise: "mdi:circle-half-full", unklar: "mdi:help",
      fehler: "mdi:close", uebersprungen: "mdi:minus", abgebrochen: "mdi:stop",
    };

    // ── Während des Laufs ──────────────────────────────────────────
    if (g.laeuft) {
      const schritte = g.lauf?.schritte || [];
      const sch = g.schritt;
      const aktiv = sch && !sch.ergebnis ? sch.bereich : null;
      // Der Bereich, in dem der Lauf gerade steht: der des letzten Schritts.
      const zuletzt = schritte.length ? schritte[schritte.length - 1].bereich : reihe[0];
      const posZuletzt = reihe.indexOf(zuletzt);
      const leiste = reihe.map((b, i) => {
        const meta = META[b] || { kurz: b, icon: "mdi:circle-outline" };
        const eigene = schritte.filter((s) => s.bereich === b);
        const ergebnis = this._diagnoseBereichLive(eigene);
        // Die Freigabe läuft zwischen den anderen Bereichen mit — fertig ist
        // sie erst am Ende; ein Bereich vor dem aktuellen ist abgeschlossen.
        const fertig = b !== "freigabe" && i < posZuletzt && eigene.length > 0;
        const laeuftHier = aktiv === b || (!aktiv && b === zuletzt && b !== "freigabe");
        const farbe = fertig || (b === "freigabe" && ergebnis) ? (FARBE[ergebnis] || "var(--secondary-text-color)") : null;
        let punkt;
        if (laeuftHier) {
          punkt = `<div class="diag-punkt diag-punkt-aktiv"><span class="diag-ring" style="${this._diagnosePhase(1000)}"></span>
            <ha-icon icon="${meta.icon}" style="--mdc-icon-size:18px"></ha-icon></div>`;
        } else if (farbe && b === "freigabe") {
          // Die Freigabe läuft zwischen den Bereichen mit und ist erst am
          // Ende fertig: bisheriges Ergebnis nur als Rand, nicht als Haken.
          punkt = `<div class="diag-punkt" style="border-color:${farbe};color:${farbe}">
            <ha-icon icon="${meta.icon}" style="--mdc-icon-size:18px"></ha-icon></div>`;
        } else if (farbe && fertig) {
          punkt = `<div class="diag-punkt" style="background:${farbe};border-color:${farbe};color:#fff">
            <ha-icon icon="${ICON[ergebnis] || meta.icon}" style="--mdc-icon-size:18px"></ha-icon></div>`;
        } else {
          punkt = `<div class="diag-punkt"><ha-icon icon="${meta.icon}" style="--mdc-icon-size:18px"></ha-icon></div>`;
        }
        return `<div class="diag-stufe${laeuftHier ? " aktiv" : ""}">${punkt}<div class="diag-stufe-name">${esc(meta.kurz)}</div></div>`;
      }).join("");
      const anteil = Math.max(0.04, Math.min(1, (Math.max(posZuletzt, 0) + 0.5) / reihe.length));

      const [jetzt, erklaerung] = this._diagnoseJetztText(sch);
      const p = g.probe || {};
      // Beobachtungszeit des laufenden Schritts (höchstens 120 s).
      const imSchritt = sch && !sch.ergebnis && p.t != null && sch.start != null ? Math.max(0, p.t - sch.start) : null;
      const startMs = g.lauf?.gestartet ? Date.parse(g.lauf.gestartet) : NaN;
      const dauer = isNaN(startMs) ? "" : (() => {
        const s = Math.max(0, Math.round((Date.now() - startMs) / 1000));
        return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
      })();
      const wirkung = p.ok === true
        ? `<span class="diag-status ok"><ha-icon icon="mdi:check-circle" style="--mdc-icon-size:15px"></ha-icon>wirkt wie erwartet</span>`
        : p.ok === false && imSchritt != null
          ? `<span class="diag-status warten"><ha-icon icon="mdi:timer-sand" style="--mdc-icon-size:15px"></ha-icon>wartet auf Wirkung</span>`
          : "";

      const liste = schritte.map((s) => `
        <li>${s.ergebnis ? this._diagnoseErgebnisChip(s.ergebnis)
          : `<span style="color:var(--primary-color);white-space:nowrap"><ha-icon icon="mdi:progress-clock" style="--mdc-icon-size:16px"></ha-icon> läuft</span>`}
          <span>${esc(s.titel)}${s.text ? ` <small style="color:var(--secondary-text-color)">— ${esc(s.text)}</small>` : ""}</span></li>`).join("");

      return `
        <div class="card diag-karte" style="margin-bottom:16px">
          ${titel}
          <div class="diag-kopf">
            <span class="diag-kreisel" style="${this._diagnosePhase(900)}"></span>
            <div class="diag-kopf-text">
              <div style="font-weight:600;font-size:15px">Diagnose läuft</div>
              <div class="help-text" style="margin:0">Die Optimierung ist so lange aus${dauer ? ` · ${dauer}` : ""}</div>
            </div>
            <button class="btn-secondary" data-action="diagnose-stop">Abbrechen</button>
          </div>
          <div class="diag-leiste-wrap">
            <div class="diag-leiste-linie"><div style="width:${(anteil * 100).toFixed(0)}%"></div></div>
            <div class="diag-leiste">${leiste}</div>
          </div>
          <div class="diag-jetzt">
            <div style="display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap">
              <strong style="font-size:15px">${esc(jetzt)}</strong>${wirkung}
            </div>
            ${erklaerung ? `<div class="help-text" style="margin:2px 0 0">${esc(erklaerung)}</div>` : ""}
            ${imSchritt != null ? `<div class="diag-zeit" title="Beobachtung, höchstens 2 Minuten"><div style="width:${Math.min(100, imSchritt / 120 * 100).toFixed(0)}%"></div></div>` : ""}
          </div>
          ${this._diagnoseLiveWerte(p)}
          <details class="diag-details"${this._diagnoseDetailsOffen ? " open" : ""}>
            <summary data-action="diagnose-details">Details (${schritte.length} Schritte)</summary>
            <ol>${liste}</ol>
          </details>
        </div>`;
    }

    // ── Ruhezustand: sechs Kacheln, darunter nur, was offen ist ─────
    const kacheln = reihe.map((b) => {
      const e = g.bereiche?.[b] || {};
      const meta = META[b] || { kurz: e.titel || b, icon: "mdi:circle-outline" };
      const farbe = FARBE[e.ergebnis] || "var(--disabled-text-color,#9e9e9e)";
      const voll = e.ergebnis === "ok" || e.ergebnis === "fehler";
      return `
        <div class="diag-kachel" title="${esc(e.text || "")}">
          <div class="diag-kachel-icon" style="color:${voll ? "#fff" : farbe};background:${voll ? farbe : "transparent"};border-color:${farbe}">
            <ha-icon icon="${e.ergebnis ? (ICON[e.ergebnis] || meta.icon) : meta.icon}" style="--mdc-icon-size:20px"></ha-icon>
          </div>
          <div class="diag-kachel-name">${esc(e.titel || meta.kurz)}</div>
          <div class="diag-kachel-status">${this._diagnoseErgebnisChip(e.ergebnis, { ohneIcon: true })}</div>
          ${e.zeit ? `<div class="diag-kachel-zeit">${this._diagnoseZeit(e.zeit)}</div>` : ""}
        </div>`;
    }).join("");
    const offen = reihe
      .map((b) => [b, g.bereiche?.[b] || {}])
      .filter(([, e]) => e.ergebnis && e.ergebnis !== "ok" && e.text && !e.ohne_faehigkeit)
      .map(([b, e]) => `<li><strong>${esc(e.titel || META[b]?.kurz || b)}:</strong> ${esc(e.text)}</li>`).join("");

    let banner = "";
    const l = g.letztes;
    if (l) {
      const BANNER = {
        ok: ["mdi:check-decagram", FARBE.ok, "Alles bestanden"],
        teilweise: ["mdi:progress-check", FARBE.teilweise, "Bestanden, aber nicht alles prüfbar"],
        unklar: ["mdi:help-circle", FARBE.unklar, "Uneindeutig — bitte wiederholen"],
        fehler: ["mdi:alert-circle", FARBE.fehler, "Fehler gefunden — Protokoll bitte schicken"],
        abgebrochen: ["mdi:stop-circle-outline", "var(--secondary-text-color)", "Abgebrochen"],
        uebersprungen: ["mdi:minus-circle-outline", "var(--secondary-text-color)", "Nichts prüfbar"],
      };
      const [icon, farbe, satz] = BANNER[l.ergebnis] || BANNER.abgebrochen;
      const modus = l.modus_vorher === "Ein"
        ? (l.modus_wiederhergestellt
          ? "Die Optimierung ist wieder eingeschaltet."
          : "<strong>Die Optimierung ist aus</strong> — bitte im Dashboard wieder einschalten, wenn alles passt.")
        : "";
      banner = `
        <div class="diag-banner" style="border-color:${farbe}">
          <ha-icon icon="${icon}" style="--mdc-icon-size:28px;color:${farbe};flex:none"></ha-icon>
          <div style="min-width:0">
            <div style="font-weight:600">${satz}</div>
            <div class="help-text" style="margin:0">Letzter Lauf ${this._diagnoseZeit(l.gestartet)}${l.abbruch_grund ? ` · Grund: ${esc(l.abbruch_grund)}` : ""}</div>
            ${modus ? `<div style="font-size:13px;margin-top:2px">${modus}</div>` : ""}
          </div>
        </div>`;
    }

    const knoepfe = `
      <div style="display:flex;gap:10px;flex-wrap:wrap;margin-top:14px">
        ${admin ? `<button class="btn-primary diag-knopf" data-action="diagnose-start-frage" ${this._diagnoseBusy ? "disabled" : ""}>
          <ha-icon icon="mdi:play" style="--mdc-icon-size:18px"></ha-icon>Diagnose starten</button>` : ""}
        ${l ? `<button class="btn-secondary diag-knopf" data-action="diagnose-download">
          <ha-icon icon="mdi:download" style="--mdc-icon-size:18px"></ha-icon>Protokoll herunterladen</button>` : ""}
      </div>
      ${!admin ? `<div class="help-text" style="margin-top:6px">Starten kann nur ein Administrator.</div>` : ""}`;

    return `
      <div class="card diag-karte" style="margin-bottom:16px">
        ${titel}
        <div class="help-text" style="margin-bottom:12px">Schickt jeden Steuerbefehl einmal an den Wechselrichter und misst, ob er wirkt. Dauert 5 bis 15 Minuten, die Optimierung ist so lange aus. Was zur Tageszeit nicht prüfbar ist, behält sein letztes Ergebnis — ein Lauf mittags und einer abends prüfen alles.</div>
        ${banner}
        <div class="diagnose-bereiche diag-kacheln">${kacheln}</div>
        ${offen ? `<ul class="diag-offen">${offen}</ul>` : ""}
        ${knoepfe}
        <div class="help-text" style="margin-top:8px">Das Protokoll enthält Befehle, Antworten und Messreihen — schick es bei Problemen mit. Mit eingeschalteter Datenübermittlung geht es automatisch mit.</div>
      </div>`;
  }

  _renderDiagnoseDialog() {
    if (!this._diagnoseDialog) return "";
    if (this._diagnoseDialog === "start") {
      return `
        <div class="dialog-overlay">
          <div class="dialog-card" style="max-width:460px">
            <h3 style="margin:0 0 10px">Diagnose starten?</h3>
            <p style="font-size:14px;line-height:1.5;margin:0 0 8px">Die Optimierung wird für die Dauer des Tests <strong>ausgeschaltet</strong> und danach wieder in den vorigen Modus gestellt. Der Test schreibt kleine Leistungen (etwa 1 kW über dem, was das Haus gerade braucht) für jeweils bis zu zwei Minuten: Laden sperren, ins Netz entladen, Entladung deckeln und kurz aus dem Netz laden.</p>
            <p style="font-size:13px;line-height:1.5;color:var(--secondary-text-color);margin:0">Das kostet höchstens ein paar Cent. Abbrechen geht jederzeit — danach wird alles freigegeben.</p>
            <div style="display:flex;gap:12px;margin-top:18px">
              <button class="btn-secondary" data-action="diagnose-dialog-close" style="flex:1;padding:12px">Abbrechen</button>
              <button class="btn-primary" data-action="diagnose-start" style="flex:1;padding:12px">Starten</button>
            </div>
          </div>
        </div>`;
    }
    const laeuft = this._diagnose?.laeuft;
    return `
      <div class="dialog-overlay">
        <div class="dialog-card" style="max-width:460px">
          <h3 style="margin:0 0 10px">${laeuft ? "Die Diagnose läuft gerade" : "Ansteuerung noch nicht geprüft"}</h3>
          <p style="font-size:14px;line-height:1.5;margin:0">${laeuft
            ? "Einschalten bricht den laufenden Test ab."
            : "Es wurde noch nicht jeder Steuerbefehl erfolgreich geprüft. Vor dem Einschalten lohnt sich ein Durchlauf der Diagnose unter <em>Einstellungen → System → Ansteuerung prüfen</em> — er zeigt, ob der Wechselrichter die Befehle wirklich umsetzt."}</p>
          <div style="display:flex;gap:10px;margin-top:18px;flex-wrap:wrap">
            <button class="btn-secondary" data-action="diagnose-dialog-close" style="flex:1;padding:12px">Abbrechen</button>
            ${laeuft ? "" : `<button class="btn-secondary" data-action="diagnose-oeffnen" style="flex:1;padding:12px">Zur Diagnose</button>`}
            <button class="btn-primary" data-action="diagnose-trotzdem-ein" style="flex:1;padding:12px">Trotzdem einschalten</button>
          </div>
        </div>
      </div>`;
  }


  async _loadOemagTarif(refresh = false) {
    if (this._oemagBusy || !this._hass) {
      // Ohne hass gab es keinen Versuch — die Sperre darf nicht stehen bleiben.
      if (!this._hass) this._oemagRequested = false;
      return;
    }
    this._oemagBusy = true;
    if (refresh) this._render();
    try {
      this._oemagStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_oemag_tarif",
        ...(refresh ? { refresh: true } : {}),
        ...(this._oemagSchaetzungGewuenscht() ? { schaetzung: true } : {}),
      });
    } catch (e) {
      console.warn("OeMAG-Tarif nicht abrufbar:", e);
      // schaetzung: null, nicht undefined — sonst hielte _ensureOemagTarif den
      // Status für unvollständig und fragte bei jedem Render erneut an.
      this._oemagStatus = { preis: null, fehler: e?.message || String(e), schaetzung: null };
    } finally {
      this._oemagBusy = false;
      // Ein weiterer Abruf darf folgen, wenn die Quelle später wechselt.
      this._oemagRequested = false;
      this._render();
    }
  }

  _handleAction(action, dataset) {
    switch (action) {
      case "start-wizard":
        this._startWizard();
        break;
      case "open-settings":
        this._settingsData = {...this._config};
        // Die Flächenliste wird in der Tabelle an Ort und Stelle geändert —
        // als geteilte Referenz sähe die Änderungserkennung beim Speichern
        // keinen Unterschied zur Konfiguration. Deshalb eine tiefe Kopie.
        this._settingsData.pv_flaechen = JSON.parse(JSON.stringify(this._config?.pv_flaechen || []));
        this._settingsData.spitzenkappung_verbraucher = JSON.parse(JSON.stringify(this._config?.spitzenkappung_verbraucher || []));
        this._gem2Open = false;
        this._view = "settings";
        // Der Tarif steht in den Einstellungen; ohne Wert wäre der
        // Umschalter eine Behauptung.
        if (this._oemagStatus === null) this._loadOemagTarif();
        this._loadArchivStatus();
        this._loadDiagnose();
        // Installierte Prognose-Integrationen für die Quellenwahl — nur
        // lesen; _checkPrerequisites würde den Assistenten vorbelegen.
        if (!this._prerequisites && this._hass) {
          this._hass.callWS({ type: "eeg_optimizer/check_prerequisites" })
            .then((r) => { this._prerequisites = r; this._render(); })
            .catch(() => {});
        }
        // Eigene PV-Prognose: Stand des Providers für die Anlage-Karte —
        // steuernd oder als mitlaufende Vergleichsquelle.
        if (this._settingsData.forecast_source === "eigen" || this._settingsData.pv_prognose_vergleich) {
          this._pvProbe = { busy: false, ergebnis: null, fehler: null };
          this._pvPrognoseStatus = null;
          this._pvPrognoseRequested = false;
          this._ensurePvPrognoseStatus();
        }
        if (this._settingsData.enable_peakshare !== false && this._peakshareCommunitiesCache.length === 0) {
          this._loadPeakShareCommunities(this._settingsData);
        }
        this._render();
        break;
      case "restart-wizard":
        this._clearWizardProgress();
        // Direkt zu den Sensoren: wer die Einrichtung erneut durchläuft, hat
        // die Willkommensseite schon gesehen, und die Parameter stehen in den
        // Einstellungen. Alle Felder sind mit der Konfiguration vorbefüllt.
        this._wizardStep = 1;
        this._wizardData = {...WIZARD_DEFAULTS, ...this._config};
        // Flächenliste tief kopieren (siehe open-settings).
        this._wizardData.pv_flaechen = JSON.parse(JSON.stringify(this._config?.pv_flaechen || []));
        this._gem2Open = false;
        this._view = "wizard";
        this._render();
        this._refreshStepData();
        break;
      case "save-settings":
        this._saveSettings();
        break;
      case "chart-range":
        this._chartBereichSetzen(dataset?.chart, dataset?.wert);
        break;
      case "chart-datum":
        this._chartDatumSetzen(dataset?.chart, Number(dataset?.schritt) || 0);
        break;
      case "sched-serie":
        this._schedSerieUmschalten(dataset?.serie);
        break;
      case "sched-serien-alle":
        this._schedSerienAlleZeigen();
        break;
      case "sched-zoom-reset":
        this._schedZoom = null;
        this._render();
        break;
      case "toggle-settings-feature": {
        const feat = dataset?.feature;
        if (feat) {
          // Netzladen erst mit einem günstigeren Bezugspreis — sonst kauft
          // der Fahrplan nie, und der Schalter stünde wirkungslos auf „Aktiv“.
          if (feat === "schedule_netzladen" && dataset.on !== "1") {
            const luecken = bezugTarifLuecken(this._settingsData, this._serverBezug(this._settingsData));
            if (luecken.length) {
              this._showValidationError(`Netzladen braucht zuerst ${luecken.join(" und ")}.`);
              break;
            }
          }
          this._settingsData[feat] = dataset.on !== "1";
          // Vergleich eingeschaltet, aber noch keine Flächen: eine Zeile
          // vorbelegen, damit die Tabelle nicht leer dasteht — ohne Flächen
          // lässt sich nicht speichern.
          if (feat === "pv_prognose_vergleich" && this._settingsData[feat]) {
            if (!Array.isArray(this._settingsData.pv_flaechen) || this._settingsData.pv_flaechen.length === 0) {
              this._settingsData.pv_flaechen = [this._neueFlaeche(this._settingsData)];
            }
            if (this._settingsData.pv_verluste_pct == null || this._settingsData.pv_verluste_pct === "") {
              this._settingsData.pv_verluste_pct = 14;
            }
            this._ensurePvPrognoseStatus();
            if (this._settingsData.forecast_source === "eigen") this._solcastErkennen(this._settingsData, true);
          }
          this._render();
        }
        break;
      }
      case "toggle-feature": {
        // Gegenstueck fuer den Wizard. Fehlte bisher ganz: die Karte gab die
        // Aktion aus, _handleAction kannte sie nicht — die PeakShare-Karte
        // und die Einspeisegrenze liessen sich waehrend der Ersteinrichtung
        // nicht schalten, ohne Fehlermeldung.
        const feat = dataset?.feature;
        if (feat) {
          this._wizardData[feat] = dataset.on !== "1";
          // Vergleich mit der eigenen Berechnung als Mitläufer: Flächen
          // vorbelegen, wie beim Einschalten in den Einstellungen.
          if (feat === "pv_prognose_vergleich" && this._wizardData[feat]) {
            const w = this._wizardData;
            if (!Array.isArray(w.pv_flaechen) || w.pv_flaechen.length === 0) w.pv_flaechen = [this._neueFlaeche(w)];
            if (w.pv_verluste_pct == null || w.pv_verluste_pct === "") w.pv_verluste_pct = 14;
            if (w.forecast_source === "eigen") this._solcastErkennen(w, true);
          }
          this._saveWizardProgress();
          this._render();
        }
        break;
      }
      case "back-to-dashboard":
        this._view = "dashboard";
        this._render();
        break;
      case "dismiss-toast":
        if (this._toastTimer) {
          clearTimeout(this._toastTimer);
          this._toastTimer = null;
        }
        this._toast = null;
        this._render();
        break;
      case "next-step":
        this._nextStep();
        break;
      case "prev-step":
        // Zum vorherigen sichtbaren Schritt (überspringt bedingt versteckte).
        this._wizardStep = this._seekVisibleStep(this._wizardStep, -1);
        this._saveWizardProgress();
        this._refreshStepData();
        break;
      case "finish-wizard":
        this._finishWizard();
        break;
      case "show-dialog":
        this._openGuideDialog(dataset?.dialog);
        break;
      case "close-dialog":
        this._showDialog = null;
        this._render();
        break;
      case "recheck-prerequisites":
        this._checkPrerequisites();
        // Auf dem Wechselrichter-Schritt auch die Sensor-Erkennung neu
        // anstoßen — "Erneut prüfen" soll den kompletten Zustand auffrischen,
        // nicht nur die Integrations-Badges.
        if (WIZARD_STEPS[this._wizardStep] === "Wechselrichter") {
          this._detectSensors();
        }
        break;
      case "open-gemeinschaft-2":
        // Der Block der zweiten Gemeinschaft ist zugeklappt, solange keine
        // gewählt ist — der Knopf öffnet ihn, gespeichert wird erst beim
        // Wählen eines Namens.
        this._gem2Open = true;
        this._render();
        break;
      case "redetect-sensors":
        this._detectSensors();
        break;
      case "toggle-sidebar":
        this._toggleHaSidebar();
        break;
      case "refresh-activity-log":
        this._activityLog = [];
        this._activityTotal = 0;
        this._activityHasMore = false;
        this._loadActivityLog();
        break;
      case "show-more-activity":
        this._loadMoreActivity();
        break;
      case "toggle-activity-show-all":
        this._activityShowAll = !this._activityShowAll;
        this._render();
        break;
      case "show-entity": {
        const entityId = dataset.entity;
        // Monat und Jahr: Der Standard-Dialog zeigt fix 24 Stunden — beim
        // Monatswert sieht man so nur den heutigen Anstieg. Stattdessen ein
        // eigenes Popup mit Tages- bzw. Monatsbalken aus der Statistik.
        const zeitraum = dataset.zeitraum;
        if (entityId && (zeitraum === "monat" || zeitraum === "jahr")) {
          this._bilanzVerlaufOeffnen(zeitraum, dataset.tagesEntity || entityId);
          break;
        }
        if (entityId) {
          const event = new Event("hass-more-info", { composed: true, bubbles: true });
          event.detail = { entityId };
          this._shadow.host.dispatchEvent(event);
        }
        break;
      }
      case "override-open":
        this._overrideDialog = "pause";
        this._render();
        break;
      case "override-modus":
        this._overrideModus = dataset?.modus === "soc" ? "soc" : "dauer";
        this._render();
        break;
      case "bilanz-verlauf-close":
        this._bilanzVerlauf = null;
        this._render();
        break;
      case "override-close":
        this._overrideDialog = null;
        this._render();
        break;
      case "override-preset":
        this._overrideStunden = parseFloat(dataset?.stunden) || this._overrideStunden;
        this._render();
        break;
      case "override-set": {
        const art = this._overrideDialog;
        if (!art || this._overrideBusy) break;
        this._overrideBusy = true;
        this._render();
        const msg = { type: "eeg_optimizer/set_override" };
        if (this._overrideModus === "soc") msg.bis_soc_pct = this._overridePct;
        else msg.stunden = this._overrideStunden;
        this._hass.callWS(msg).then(res => {
          this._override = res && res.aktiv ? res : null;
          this._overrideDialog = null;
        }).catch(err => {
          console.error("set_override fehlgeschlagen:", err);
          alert("Konnte nicht gesetzt werden: " + (err?.message || err));
        }).finally(() => { this._overrideBusy = false; this._render(); });
        break;
      }
      case "override-clear":
        if (this._overrideBusy) break;
        this._overrideBusy = true;
        this._render();
        this._hass.callWS({ type: "eeg_optimizer/clear_override" }).then(() => {
          this._override = null;
        }).catch(err => console.error("clear_override fehlgeschlagen:", err))
        .finally(() => { this._overrideBusy = false; this._render(); });
        break;
      case "toggle-mode": {
        const modeState = this._readState(this._entityIds?.select || "select.eeg_energy_optimizer_optimizer");
        const currentMode = modeState ? modeState.state : "Aus";
        if (currentMode === "Ein") this._modusSetzen("Aus");
        else this._modusEinMitHinweis();
        break;
      }
      case "diagnose-start-frage":
        this._diagnoseDialog = "start";
        this._render();
        break;
      case "diagnose-start":
        this._diagnoseStarten();
        break;
      case "diagnose-stop":
        this._diagnoseAbbrechen();
        break;
      case "diagnose-download":
        this._diagnoseHerunterladen();
        break;
      case "diagnose-dialog-close":
        this._diagnoseDialog = null;
        this._render();
        break;
      case "diagnose-trotzdem-ein":
        this._diagnoseDialog = null;
        this._modusSetzen("Ein");
        // Läuft die Diagnose, bricht sie am Moduswechsel ab — nachladen.
        setTimeout(() => this._loadDiagnose(), 1500);
        this._render();
        break;
      case "diagnose-oeffnen":
        this._diagnoseDialog = null;
        this._handleAction("open-settings", {});
        this._settingsTab = "system";
        this._savePref("settings_tab", "system");
        this._render();
        break;
      case "select-settings-forecast": {
        // Einstellungen: Quellenkarte statt Auswahlliste. Nur ein echter
        // Wechsel belegt die Sensoren neu — ein Klick auf die schon gewählte
        // Karte darf von Hand gesetzte Sensoren nicht überschreiben.
        const value = dataset?.value;
        if (value && value !== this._settingsData.forecast_source) {
          this._settingsData.forecast_source = value;
          this._applyForecastDefaults(value, this._settingsData);
          if (value === "eigen") this._ensurePvPrognoseStatus();
          this._render();
        }
        break;
      }
      case "toggle-prognose-sensoren":
        this._prognoseSensorenOffen = !this._prognoseSensorenOffen;
        this._render();
        break;
      case "select-forecast": {
        const value = dataset?.value;
        if (value) {
          this._wizardData.forecast_source = value;
          this._applyForecastDefaults(value);
          this._saveWizardProgress();
          this._render();
        }
        break;
      }
      case "add-verbraucher": {
        const liste = this._settingsData.spitzenkappung_verbraucher ||= [];
        if (liste.length < 10) liste.push({ name: "", leistung_entity: "", schalter_entity: "" });
        this._render();
        break;
      }
      case "remove-verbraucher":
      case "verbraucher-hoch": {
        const liste = this._settingsData.spitzenkappung_verbraucher || [];
        const idx = Number(dataset?.index);
        if (idx >= 0 && idx < liste.length) {
          if (action === "remove-verbraucher") liste.splice(idx, 1);
          else if (idx > 0) [liste[idx - 1], liste[idx]] = [liste[idx], liste[idx - 1]];
        }
        this._render();
        break;
      }
      case "victron-trotzdem": {
        // Victron-Warnungen bewusst übergehen; gilt nur für genau diese.
        const pr = this._detectedSensors && this._detectedSensors.victron_pruefung;
        this._victronTrotzdem = ((pr && pr.warnungen) || []).join("|");
        this._render();
        break;
      }
      case "add-flaeche": {
        // Eigene PV-Prognose: Zeile in der Flächentabelle (Assistent oder
        // Einstellungen, je nach data-scope).
        const fd = this._flaechenDaten(dataset?.scope || "");
        if (!Array.isArray(fd.pv_flaechen)) fd.pv_flaechen = [];
        if (fd.pv_flaechen.length < 8) fd.pv_flaechen.push(this._neueFlaeche(fd));
        if ((dataset?.scope || "") !== "settings_") this._saveWizardProgress();
        this._render();
        break;
      }
      case "remove-flaeche": {
        const fd = this._flaechenDaten(dataset?.scope || "");
        const idx = Number(dataset?.index);
        if (Array.isArray(fd.pv_flaechen) && fd.pv_flaechen.length > 1 && idx >= 0 && idx < fd.pv_flaechen.length) {
          fd.pv_flaechen.splice(idx, 1);
        }
        if ((dataset?.scope || "") !== "settings_") this._saveWizardProgress();
        this._render();
        break;
      }
      case "probe-pvprognose":
        this._probePvPrognose(dataset?.scope || "");
        break;
      case "probe-openadr":
        this._probeOpenAdr(dataset?.scope || "", dataset?.sfx || "");
        break;
      case "refresh-pvprognose":
        this._loadPvPrognoseStatus(true);
        break;
      case "vergleich-tag":
        // Zeile der Vergleichstabelle: diesen Tag ins Diagramm holen.
        if (dataset?.datum) {
          this._vergleichTag = dataset.datum;
          this._loadPrognosevergleich(dataset.datum);
        }
        break;
      case "refresh-prognosevergleich":
        this._loadPrognosevergleich(this._vergleichTag);
        break;
      case "select-inverter": {
        const invValue = dataset?.value;
        if (invValue && invValue !== this._wizardData.inverter_type) {
          this._wizardData.inverter_type = invValue;
          // Clear sensor fields so auto-detection can re-fill them
          const sensorKeys = [
            "pv_power_sensor", "battery_power_sensor", "grid_power_sensor",
            "battery_power_charge_sensor", "battery_power_discharge_sensor",
            "grid_power_export_sensor", "grid_power_import_sensor",
            "battery_soc_sensor", "battery_capacity_sensor", "huawei_device_id",
            "pv_power_sensor_2", "battery_power_sensor_2",
            "solax_remotecontrol_power_control", "solax_remotecontrol_active_power",
            "solax_remotecontrol_autorepeat_duration", "solax_remotecontrol_duration",
            "solax_remotecontrol_trigger", "solax_selfuse_discharge_min_soc",
            "sigen_remote_ems_switch", "sigen_remote_ems_mode", "sigen_ess_max_charging_limit",
            "sigen_ess_max_discharging_limit", "sigen_ess_discharge_cut_off_soc", "sigen_ess_backup_soc",
          ];
          for (const k of sensorKeys) this._wizardData[k] = "";
          this._wizardData.huawei_device_ids = [];
          this._wizardData.huawei_battery_capacities = {};
          this._detectedSensors = null;
          this._detectSensors();
        }
        break;
      }
      case "set-cap-mode-card": {
        const mode = dataset?.value;
        if (mode) {
          this._capacityMode = mode;
          this._capacityModeUserSet = true;
          if (mode === "manual") {
            this._wizardData.battery_capacity_sensor = "";
          } else {
            this._wizardData.battery_capacity_kwh = "";
          }
          this._render();
        }
        break;
      }
      case "toggle-activity-log":
        this._activityLogOpen = !this._activityLogOpen;
        this._savePref("activity_log_open", this._activityLogOpen ? "1" : "0");
        this._render();
        break;
      case "toggle-profil":
        this._profilOpen = !this._profilOpen;
        this._render();
        break;
      case "set-profil-variant": {
        const variant = dataset?.variant;
        if (variant && variant !== this._profilChartVariant) {
          this._profilChartVariant = variant;
          this._savePref("profil_chart_variant", variant);
          this._render();
        }
        break;
      }
      case "set-status-view": {
        const variant = dataset?.variant;
        if (variant && variant !== this._statusViewVariant) {
          this._statusViewVariant = variant;
          this._savePref(this._narrow ? "status_view_variant_narrow" : "status_view_variant", variant);
          this._render();
        }
        break;
      }
      case "toggle-forecast":
        this._forecastOpen = !this._forecastOpen;
        this._savePref("forecast_open", this._forecastOpen ? "1" : "0");
        this._render();
        break;
      case "set-settings-tab": {
        const tab = dataset?.tab;
        if (tab && tab !== this._settingsTab) {
          this._settingsTab = tab;
          this._savePref("settings_tab", tab);
          this._render();
        }
        break;
      }
      case "refresh-consumption-profile": {
        if (this._profileRefreshing) break;
        this._profileRefreshing = true;
        this._profileRefreshResult = null;
        this._render();
        this._hass.callWS({ type: "eeg_optimizer/refresh_consumption_profile" })
          .then(res => {
            this._profileRefreshResult = res;
          })
          .catch(err => {
            console.error("refresh_consumption_profile failed:", err);
            this._profileRefreshResult = { success: false, error: String(err?.message || err) };
          })
          .finally(() => {
            this._profileRefreshing = false;
            this._render();
            // Auto-clear das Erfolg-/Fehlerbanner nach 6 Sekunden
            if (this._profileRefreshResult) {
              const tag = this._profileRefreshResult;
              setTimeout(() => {
                if (this._profileRefreshResult === tag) {
                  this._profileRefreshResult = null;
                  this._render();
                }
              }, 6000);
            }
          });
        break;
      }
      case "ambibox-charge":
        this._ambiboxManual("charge");
        break;
      case "ambibox-discharge":
        this._ambiboxManual("discharge");
        break;
      case "ambibox-stop":
        this._ambiboxManual("stop");
        break;
      case "auto-abfahrt":
        this._autoAbfahrtSetzen(dataset.wert);
        break;
      case "auto-abfahrt-aendern":
        this._autoAbfahrtOffen = !this._autoAbfahrtOffen;
        this._render();
        break;
      case "test-ambibox":
        this._probeAmbiboxConnection(dataset.prefix || "");
        break;
      case "toggle-schedule":
        this._scheduleOpen = !this._scheduleOpen;
        this._savePref(this._narrow ? "schedule_open_narrow" : "schedule_open",
                       this._scheduleOpen ? "1" : "0");
        if (this._scheduleOpen && !this._scheduleLoaded) {
          this._loadSchedule();
        }
        if (this._scheduleOpen) this._loadScheduleHistory();
        this._render();
        break;
      case "refresh-schedule":
        this._refreshSchedule();
        break;
      case "toggle-gewinn-details":
        this._gewinnDetailsOpen = !this._gewinnDetailsOpen;
        this._render();
        break;
      case "toggle-bilanz-details":
        this._bilanzDetailsOpen = !this._bilanzDetailsOpen;
        this._render();
        break;
      case "toggle-gewinn-karte":
        this._gewinnOpen = !this._gewinnOpen;
        this._savePref("gewinn_open", this._gewinnOpen ? "1" : "0");
        this._render();
        break;
      case "toggle-einspeisung-karte":
        this._einspeisungOpen = !this._einspeisungOpen;
        this._savePref("einspeisung_open", this._einspeisungOpen ? "1" : "0");
        this._render();
        break;
      case "toggle-ansicht":
        this._ansichtUmschalten(dataset?.karte);
        break;
      case "toggle-bezug-karte":
        this._bezugOpen = !this._bezugOpen;
        this._savePref("bezug_open", this._bezugOpen ? "1" : "0");
        this._render();
        break;
      case "toggle-spitze-karte":
        this._spitzeOpen = !this._spitzeOpen;
        this._savePref("spitze_open", this._spitzeOpen ? "1" : "0");
        this._render();
        break;
      case "toggle-spitze-tarif":
        this._spitzeTarifOpen = !this._spitzeTarifOpen;
        this._render();
        break;
      case "spitze-monat": {
        // ‹ › blättern, 0 = zurück zum laufenden Monat.
        const d = this._spitze;
        const schritt = Number(dataset?.schritt) || 0;
        if (!d) break;
        let ziel = null;
        if (schritt) {
          ziel = zeitraumVerschieben(this._spitzeMonat || d.monat, schritt);
          if (ziel < d.aeltester || ziel > d.neuester) break;
          if (ziel === d.neuester) ziel = null;
        }
        if (ziel === this._spitzeMonat) break;
        this._spitzeMonat = ziel;
        this._spitzeAuswahl = null;
        this._loadSpitze();
        this._render();
        break;
      }
      case "zeige-spitze-karte": {
        // Tipp auf die Zeile der Statuskarte: zur Karte, aufgeklappt. Ist
        // sie ausgeblendet, bleibt der Sensor-Dialog wie bisher.
        if (!this._zeigt("spitze")) {
          this._handleAction("show-entity", { entity: dataset?.entity });
          break;
        }
        this._spitzeOpen = true;
        this._savePref("spitze_open", "1");
        this._render();
        requestAnimationFrame(() => {
          this._shadow?.getElementById?.("spitze-karte")?.scrollIntoView?.({ behavior: "smooth", block: "start" });
        });
        break;
      }
      case "open-spitzenkappung-settings":
        this._settingsTab = "spitzenkappung";
        this._savePref("settings_tab", "spitzenkappung");
        this._handleAction("open-settings", {});
        break;
      case "toggle-vergleich-karte":
        this._vergleichOpen = !this._vergleichOpen;
        this._savePref("vergleich_open", this._vergleichOpen ? "1" : "0");
        this._render();
        break;
      case "refresh-archiv":
        this._archivStatus = null;
        this._loadArchivStatus();
        this._render();
        break;
      case "tagesbilanz-jetzt":
        this._tagesbilanzJetzt();
        break;
      case "refresh-oemag":
        this._loadOemagTarif(true);
        break;
      case "refresh-spot":
        this._loadSpotStatus(true);
        break;
      case "refresh-sunny":
        this._loadSunnyStatus(true);
        break;
      case "refresh-energie-ag":
        this._loadEnergieAgStatus(true);
        break;
    }
  }

  /* ── Wizard lifecycle ─────────────────────────── */

  _startWizard() {
    this._view = "wizard";

    // Try restore from localStorage
    const saved = this._loadWizardProgress();
    if (saved) {
      this._wizardStep = saved.step;
      this._wizardData = { ...WIZARD_DEFAULTS, ...saved.data };
    } else if (this._config && this._config.setup_complete) {
      // Erneuter Durchlauf bei fertiger Einrichtung: direkt zu den Sensoren
      // (Schritt 1) — die Parameter stehen in den Einstellungen.
      this._wizardStep = 1;
      this._wizardData = { ...WIZARD_DEFAULTS };
      for (const key of Object.keys(WIZARD_DEFAULTS)) {
        if (this._config[key] !== undefined && this._config[key] !== null) {
          this._wizardData[key] = this._config[key];
        }
      }
    } else {
      this._wizardStep = 0;
      this._wizardData = { ...WIZARD_DEFAULTS };
    }

    this._prerequisites = null;
    this._detectedSensors = null;
    this._capacityMode = null;
    this._capacityModeUserSet = false;
    this._render();

    // Preload logos and prerequisites in background
    this._checkPrerequisites();
    // Beim Einstieg mitten im Wizard (localStorage-Restore oder erneuter
    // Durchlauf) die Daten des Einstiegs-Schritts nachladen — Entity-Picker
    // und Auto-Detection laufen sonst nur bei Step-Navigation. Ohne diesen
    // Aufruf bliebe ein restaurierter Wizard mit leeren Sensorfeldern
    // dauerhaft leer: Klick auf die bereits gewählte Wechselrichter-Karte
    // ist ein No-op und stößt keine neue Erkennung an.
    if (this._wizardStep >= 1) {
      this._refreshStepData();
    }
    const logos = [
      "https://brands.home-assistant.io/huawei_solar/logo.png",
      "https://brands.home-assistant.io/forecast_solar/logo.png",
      "https://brands.home-assistant.io/solcast_solar/logo.png",
    ];
    logos.forEach(src => { const img = new Image(); img.src = src; });
  }

  async _refreshStepData() {
    const name = WIZARD_STEPS[this._wizardStep];
    // Always refresh prerequisites on steps that show install status
    if (name === "Wechselrichter") {
      await this._checkPrerequisites();
      await this._ensureEntityPicker();
      await this._detectSensors();
      return; // _detectSensors calls _render
    }
    if (name === "PV-Prognose") {
      await this._checkPrerequisites();
      await this._ensureEntityPicker();
      this._render();
      return;
    }
    // Load entity picker for sensor steps
    if (name === "Batterie") {
      await this._ensureEntityPicker();
    }
    // Gemeinschaftsliste beim Betreten des Tarif-Schritts laden
    if (name === "Tarife & Gemeinschaft" && this._wizardData.enable_peakshare !== false && this._peakshareCommunitiesCache.length === 0) {
      this._loadPeakShareCommunities(this._wizardData);
    }
    this._render();
  }

  // Ist ein Wizard-Schritt für die aktuelle Konfiguration sichtbar? Derzeit
  // sind alle Schritte sichtbar; der Mechanismus bleibt für künftige bedingte
  // Schritte (Navigation und Fortschrittsanzeige nutzen ihn bereits).
  _stepVisible(idx) {
    void idx;
    return true;
  }

  // Nächsten sichtbaren Schritt in Richtung dir (+1/-1) finden. Randschritte
  // (0 und letzter) sind immer sichtbar und begrenzen die Suche.
  _seekVisibleStep(from, dir) {
    let s = from + dir;
    while (s > 0 && s < WIZARD_STEPS.length - 1 && !this._stepVisible(s)) {
      s += dir;
    }
    return Math.max(0, Math.min(WIZARD_STEPS.length - 1, s));
  }

  async _nextStep() {
    if (this._navigating) return;
    this._navigating = true;
    try {
      this._clearValidationError();
      const valid = this._validateCurrentStep();
      if (!valid) return;

      // Async post-validation: read-only Modbus probe to confirm the
      // entered IP belongs to a Fronius inverter before letting the
      // user move past the inverter step.
      const aufWrSchritt = WIZARD_STEPS[this._wizardStep] === "Wechselrichter";
      if (
        aufWrSchritt &&
        this._wizardData.inverter_type === "fronius_gen24" &&
        this._wizardData.fronius_modbus_host
      ) {
        const ok = await this._probeFroniusConnection();
        if (!ok) return;
      }
      if (
        aufWrSchritt &&
        this._wizardData.inverter_type === "kostal_plenticore" &&
        this._wizardData.kostal_modbus_host
      ) {
        const ok = await this._probeKostalConnection();
        if (!ok) return;
      }
      if (
        aufWrSchritt &&
        this._wizardData.inverter_type === "sma_smart_energy" &&
        this._wizardData.sma_modbus_host
      ) {
        const ok = await this._probeSmaConnection();
        if (!ok) return;
      }

      // Zum nächsten sichtbaren Schritt (überspringt bedingt versteckte).
      this._wizardStep = this._seekVisibleStep(this._wizardStep, 1);
      this._saveWizardProgress();
      await this._refreshStepData();
    } finally {
      this._navigating = false;
    }
  }

  async _probeFroniusConnection() {
    const host = (this._wizardData.fronius_modbus_host || "").trim();
    const port = parseInt(this._wizardData.fronius_modbus_port, 10) || 502;
    this._froniusProbing = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "eeg_optimizer/probe_fronius",
        host,
        port,
      });
      if (!res || !res.success) {
        this._showValidationError(
          `Fronius unter ${host}:${port} nicht erreichbar — ${res?.error || "unbekannter Fehler"}`
        );
        return false;
      }
      if (!res.is_fronius) {
        this._showValidationError(
          `Gerät unter ${host}:${port} antwortet, ist aber kein Fronius (Hersteller: ${res.manufacturer || "unbekannt"}). Bitte IP prüfen.`
        );
        return false;
      }
      return true;
    } catch (err) {
      this._showValidationError(
        `Verbindungstest fehlgeschlagen: ${err?.message || err}`
      );
      return false;
    } finally {
      this._froniusProbing = false;
      this._render();
    }
  }

  // Verbindungstest aus den Einstellungen: liest einmal den Block und zeigt,
  // was dabei herauskommt. Schreibt nichts — die Ambibox wird von uns
  // vorerst nur gelesen.
  // Laden/Entladen von Hand. Der einzige Weg, auf dem diese Integration
  // die Wallbox beschreibt — immer von jemandem ausgelöst, der davorsteht.
  // Ein Feld des Handtests übernehmen (input und change). Kein Render: der
  // ersetzte den Laden-Knopf zwischen mousedown und click, der Klick
  // verpuffte. Was am Ziel hängt (Platzhalter/max der Dauer), wird im DOM
  // nachgezogen.
  _ambiboxManualFeld(feld) {
    const roh = String(feld.value ?? "").trim();
    // data-leer="vorgabe": leer heißt „nichts eingetragen“, nicht 0.
    const wert = roh === "" && feld.dataset.leer === "vorgabe"
      ? null : Number(roh.replace(",", "."));
    if (feld.dataset.manual === "kw") this._ambiboxManualKw = wert;
    else if (feld.dataset.manual === "min") this._ambiboxManualMin = wert;
    else if (feld.dataset.manual === "soc") {
      this._ambiboxManualBisSoc = wert;
      const mitZiel = wert != null && Number(wert) > 0;
      const dauer = this._shadow?.querySelector('[data-manual="min"]');
      if (dauer) {
        dauer.setAttribute("placeholder", mitZiel ? "480" : "15");
        dauer.setAttribute("max", mitZiel ? "480" : "60");
      }
    }
  }

  // Felder des Handtests prüfen, bevor etwas hinausgeht: min/max am Feld
  // sind nur HTML-Attribute, und das Backend antwortete sonst mit der
  // englischen Schema-Meldung („value must be at least 1 …“). Gibt die
  // Nachricht oder { fehler } zurück.
  _ambiboxManualNachricht(action) {
    const msg = { type: "eeg_optimizer/ambibox_manual", action };
    const gesetzt = (x) => x != null && String(x).trim() !== "";
    if (action === "stop") {
      msg.power_kw = Number(this._ambiboxManualKw) || 0;
      return msg;
    }
    const kw = Number(this._ambiboxManualKw);
    if (!gesetzt(this._ambiboxManualKw) || !Number.isFinite(kw) || kw <= 0) {
      return { fehler: "Bitte eine Leistung in kW eintragen (größer als 0)." };
    }
    msg.power_kw = kw;
    // Leere Felder gehen nicht mit: Ziel leer = nur nach Zeit, Dauer leer =
    // Vorgabe des Backends (15 min, mit Ziel bis 8 h).
    let mitZiel = false;
    if (gesetzt(this._ambiboxManualBisSoc)) {
      const soc = Number(this._ambiboxManualBisSoc);
      if (!Number.isFinite(soc) || soc < 1 || soc > 100) {
        return { fehler: "Der Ziel-Ladestand muss zwischen 1 und 100 % liegen." };
      }
      msg.bis_soc_pct = soc;
      mitZiel = true;
    }
    if (gesetzt(this._ambiboxManualMin)) {
      const min = Math.round(Number(this._ambiboxManualMin));
      const grenze = mitZiel ? 480 : 60;
      if (!Number.isFinite(min) || min < 1 || min > grenze) {
        return { fehler: `Die Dauer muss zwischen 1 und ${grenze} Minuten liegen${mitZiel ? "" : " (mit Ziel-Ladestand bis 480)"}.` };
      }
      msg.minutes = min;
    }
    return msg;
  }

  async _ambiboxManual(action) {
    if (!this._hass || this._ambiboxManualBusy) return;
    const msg = this._ambiboxManualNachricht(action);
    if (msg.fehler) {
      this._ambiboxManualMeldung = { ok: false, text: msg.fehler };
      this._render();
      return;
    }
    this._ambiboxManualBusy = true;
    this._ambiboxManualMeldung = null;
    this._render();
    try {
      const res = await this._hass.callWS(msg);
      this._ambiboxManualMeldung = res?.success
        ? { ok: true, text: res.message || "Erledigt." }
        : { ok: false, text: res?.error || "Fehlgeschlagen." };
    } catch (e) {
      this._ambiboxManualMeldung = { ok: false, text: speicherFehlerText(e) };
    } finally {
      this._ambiboxManualBusy = false;
      this._render();
    }
  }

  async _probeAmbiboxConnection(prefix) {
    const d = prefix ? this._settingsData : this._wizardData;
    const host = String(d.ambibox_host || "").trim();
    if (!host) {
      this._showValidationError("Bitte zuerst die Adresse der Ambibox eintragen.");
      return false;
    }
    this._ambiboxProbing = true;
    this._ambiboxProbeResult = null;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "eeg_optimizer/probe_ambibox",
        host,
        port: parseInt(d.ambibox_port, 10) || 502,
        unit_id: parseInt(d.ambibox_unit_id, 10) || 1,
        connector: parseInt(d.ambibox_connector, 10) || 1,
      });
      this._ambiboxProbeResult = res;
      if (!res || !res.success) {
        this._showValidationError(
          `Ambibox unter ${host} nicht erreichbar — ${res?.error || "unbekannter Fehler"}. Ist Modbus TCP in der Ambibox freigeschaltet?`
        );
        return false;
      }
      return true;
    } catch (e) {
      this._ambiboxProbeResult = { success: false, error: e?.message || String(e) };
      this._showValidationError(`Verbindungstest fehlgeschlagen: ${e?.message || e}`);
      return false;
    } finally {
      this._ambiboxProbing = false;
      this._render();
    }
  }

  async _probeKostalConnection() {
    const host = (this._wizardData.kostal_modbus_host || "").trim();
    const port = parseInt(this._wizardData.kostal_modbus_port, 10) || 1502;
    this._kostalProbing = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "eeg_optimizer/probe_kostal",
        host,
        port,
      });
      if (!res || !res.success) {
        this._showValidationError(
          `Kostal unter ${host}:${port} nicht erreichbar — ${res?.error || "unbekannter Fehler"}. Ist Modbus TCP im Kostal-Webserver aktiviert (Port 1502)?`
        );
        this._kostalProbeResult = null;
        return false;
      }
      if (!res.is_kostal) {
        this._showValidationError(
          `Gerät unter ${host}:${port} antwortet, ist aber kein Kostal Plenticore (Produkt: ${res.product || "unbekannt"}). Bitte IP prüfen.`
        );
        this._kostalProbeResult = null;
        return false;
      }
      // Batteriesteuerung noch nicht auf "Extern über Protokoll (Modbus TCP)"
      // umgestellt (Installateur-Schritt): NICHT blockieren — der Nutzer darf
      // die Einrichtung abschließen und den Installateur-Termin nachholen.
      // Der Status wird als Hinweis im Modbus-Karten-Bereich angezeigt.
      this._kostalProbeResult = res;
      // Die Kostal-REST-Integration liefert keinen Kapazitätssensor — die
      // Kapazität aus Modbus-Register 1068 vorbefüllen, sofern der Nutzer
      // noch keinen eigenen Wert/Sensor gesetzt hat (Default = 10).
      const cap = parseFloat(res.battery_capacity_kwh);
      if (
        cap > 0 &&
        !this._wizardData.battery_capacity_sensor &&
        (!this._wizardData.battery_capacity_kwh ||
          parseFloat(this._wizardData.battery_capacity_kwh) === 10)
      ) {
        this._wizardData.battery_capacity_kwh = cap;
      }
      return true;
    } catch (e) {
      this._showValidationError(
        `Kostal-Verbindungstest fehlgeschlagen: ${e?.message || e}`
      );
      this._kostalProbeResult = null;
      return false;
    } finally {
      this._kostalProbing = false;
      this._render();
    }
  }

  async _probeSmaConnection() {
    const host = (this._wizardData.sma_modbus_host || "").trim();
    const port = parseInt(this._wizardData.sma_modbus_port, 10) || 502;
    this._smaProbing = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "eeg_optimizer/probe_sma",
        host,
        port,
      });
      if (!res || !res.success) {
        this._showValidationError(
          `SMA unter ${host}:${port} nicht erreichbar — ${res?.error || "unbekannter Fehler"}. Ist der Modbus-TCP-Server im SMA-Webinterface aktiviert (Port 502)?`
        );
        this._smaProbeResult = null;
        return false;
      }
      if (!res.is_sma) {
        this._showValidationError(
          `Gerät unter ${host}:${port} antwortet, liefert aber keine gültige SMA-Seriennummer. Bitte IP prüfen.`
        );
        this._smaProbeResult = null;
        return false;
      }
      if (!res.has_battery) {
        this._showValidationError(
          `SMA-Gerät unter ${host}:${port} erkannt (Seriennr. ${res.serial}), aber es meldet keinen Batterie-Ladezustand. Ist das der Hybrid-/Batterie-Wechselrichter?`
        );
        this._smaProbeResult = null;
        return false;
      }
      // OpMod-Register (40236) nicht lesbar: NICHT blockieren — manche
      // Firmwares nutzen 41259 (Beta-Checkliste Punkt 2). Der Status wird
      // als Hinweis im Modbus-Karten-Bereich angezeigt.
      this._smaProbeResult = res;
      return true;
    } catch (e) {
      this._showValidationError(
        `SMA-Verbindungstest fehlgeschlagen: ${e?.message || e}`
      );
      this._smaProbeResult = null;
      return false;
    } finally {
      this._smaProbing = false;
      this._render();
    }
  }

  _validateCurrentStep() {
    switch (WIZARD_STEPS[this._wizardStep]) {
      case "Wechselrichter": {
        if (!this._wizardData.inverter_type) {
          this._showValidationError("Bitte wähle einen Wechselrichter-Typ aus.");
          return false;
        }
        const invType = this._wizardData.inverter_type;
        const invP = this._prerequisites;
        if (invType === "huawei_sun2000" && invP && !invP.huawei_solar) {
          this._showValidationError("Huawei Solar ist in Home Assistant noch nicht eingerichtet (Einstellungen → Geräte & Dienste). Klicke auf 'Anleitung' für Hilfe, danach auf 'Erneut prüfen'.");
          return false;
        }
        if (invType === "solax_gen4" && invP && !invP.solax_modbus) {
          this._showValidationError("SolaX Inverter Modbus ist in Home Assistant noch nicht eingerichtet oder nicht verbunden (Einstellungen → Geräte & Dienste). Klicke auf 'Anleitung' für Hilfe, danach auf 'Erneut prüfen'.");
          return false;
        }
        if (invType === "sigenergy_sigenstor" && invP && !invP.sigen) {
          this._showValidationError("Sigenergy-Integration (sigen) nicht gefunden. Diese wird für Sensoren und Steuerung benötigt. Klicke auf 'Anleitung' für Hilfe.");
          return false;
        }
        if (invType === "sigenergy_sigenstor") {
          // Die Integration legt ihre Steuerentitäten deaktiviert an — ohne
          // die vier Pflicht-Entitäten kann der Treiber nichts stellen.
          const fehlend = (this._detectedSensors && this._detectedSensors.sigen_controls_missing) || [];
          if (fehlend.length) {
            this._showValidationError("Sigenergy: Diese Steuerentitäten sind noch deaktiviert oder fehlen: " + fehlend.join(", ") + ". Bitte in Home Assistant aktivieren (siehe Anleitung), dann den Wechselrichter hier erneut anklicken.");
            return false;
          }
        }
        if (invType === "victron_ess" && invP && !invP.victron_gx) {
          this._showValidationError("Victron GX ist in Home Assistant noch nicht eingerichtet (Einstellungen → Geräte & Dienste → Victron GX). Klicke auf 'Anleitung' für Hilfe, danach auf 'Erneut prüfen'.");
          return false;
        }
        if (invType === "victron_ess") {
          // Ohne Netzsollwert und Ladestrom kann der Treiber nichts stellen;
          // falsche ESS-Einstellungen am GX-Gerät machen die Steuerung
          // wirkungslos. Beides lässt der Assistent nicht durch.
          const pr = (this._detectedSensors && this._detectedSensors.victron_pruefung) || null;
          if (!pr) {
            this._showValidationError("Victron: Die Einstellungen am GX-Gerät sind noch nicht geprüft. Bitte den Wechselrichter hier erneut anklicken.");
            return false;
          }
          if ((pr.fehlt || []).length) {
            this._showValidationError("Victron: Diese Stellgrößen fehlen in Home Assistant: " + pr.fehlt.join(", ") + ". Ist ESS am GX-Gerät eingerichtet? Siehe Anleitung.");
            return false;
          }
          if ((pr.probleme || []).length) {
            this._showValidationError("Victron: " + pr.probleme.join(" · ") + ". Bitte am GX-Gerät ändern, dann den Wechselrichter hier erneut anklicken.");
            return false;
          }
          // Warnungen lassen sich bewusst übergehen — die Bestätigung gilt
          // nur für genau diese Warnungen, eine neue Prüfung fragt neu.
          if ((pr.warnungen || []).length && this._victronTrotzdem !== pr.warnungen.join("|")) {
            this._showValidationError("Victron: " + pr.warnungen.join(" · ") + ". Am GX-Gerät ändern und den Wechselrichter erneut anklicken, oder „Trotzdem weitermachen“.");
            return false;
          }
        }
        if (invType === "fronius_gen24" && invP && !invP.fronius) {
          this._showValidationError("Fronius Integration nicht gefunden. Diese wird f\u00fcr die Sensoren ben\u00f6tigt. Klicke auf 'Anleitung' f\u00fcr Hilfe.");
          return false;
        }
        if (invType === "fronius_gen24" && !this._wizardData.fronius_modbus_host) {
          this._showValidationError("Bitte gib die Modbus IP-Adresse des Fronius Wechselrichters ein.");
          return false;
        }
        if (invType === "kostal_plenticore" && invP && !invP.kostal_plenticore) {
          this._showValidationError("Kostal Plenticore Integration nicht gefunden. Diese wird für die Sensoren benötigt. Klicke auf 'Anleitung' für Hilfe.");
          return false;
        }
        if (invType === "kostal_plenticore" && !this._wizardData.kostal_modbus_host) {
          this._showValidationError("Bitte gib die Modbus IP-Adresse des Kostal Wechselrichters ein.");
          return false;
        }
        if (invType === "sma_smart_energy" && invP && !invP.sma) {
          this._showValidationError("SMA Solar Integration nicht gefunden. Diese wird für die Sensoren benötigt. Klicke auf 'Anleitung' für Hilfe.");
          return false;
        }
        if (invType === "sma_smart_energy" && !this._wizardData.sma_modbus_host) {
          this._showValidationError("Bitte gib die Modbus IP-Adresse des SMA Wechselrichters ein.");
          return false;
        }
        return true;
      }
      case "PV-Prognose": {
        if (!this._wizardData.forecast_source) {
          this._showValidationError("Bitte wähle eine Prognose-Quelle aus.");
          return false;
        }
        const fcSrc = this._wizardData.forecast_source;
        if (this._wizardData.pv_prognose_vergleich && fcSrc !== "eigen") {
          const fehlerV = this._flaechenFehler(this._wizardData);
          if (fehlerV) {
            this._showValidationError(`Prognosevergleich: ${fehlerV}`);
            return false;
          }
        }
        if (fcSrc === "eigen") {
          const fehler = this._flaechenFehler(this._wizardData);
          if (fehler) {
            this._showValidationError(fehler);
            return false;
          }
          // PV-Spitze vorbelegen, wenn sie noch fehlt: die Summe der Flächen
          // ist genau der Wert, den der nächste Schritt abfragt.
          if (!(parseFloat(this._wizardData.pv_peak_kwp) > 0)) {
            this._wizardData.pv_peak_kwp =
              Math.round(this._flaechenSummeKwp(this._wizardData) * 100) / 100;
          }
          return true;
        }
        const fcP = this._prerequisites;
        if (fcSrc === "solcast_solar" && fcP && !fcP.solcast_solar) {
          this._showValidationError("Solcast ist in Home Assistant noch nicht eingerichtet — der API-Key wird unter Einstellungen → Geräte & Dienste → Integration hinzufügen → Solcast PV Forecast eingetragen. Klicke auf 'Anleitung' für Hilfe.");
          return false;
        }
        if (fcSrc === "forecast_solar" && fcP && !fcP.forecast_solar) {
          this._showValidationError("Forecast.Solar ist in Home Assistant noch nicht eingerichtet (Einstellungen → Geräte & Dienste → Integration hinzufügen). Klicke auf 'Anleitung' für Hilfe.");
          return false;
        }
        if (!this._wizardData.forecast_remaining_entity) {
          this._showValidationError("PV-Prognose verbleibend heute ist erforderlich.");
          return false;
        }
        if (!this._wizardData.forecast_tomorrow_entity) {
          this._showValidationError("PV-Prognose morgen ist erforderlich.");
          return false;
        }
        return true;
      }
      case "Batterie":
        // Huawei Master/Slave (≥2 Batterien): SOC läuft über
        // den Combined-Sensor (beim Abschluss gesetzt) — daher kein SOC-Feld.
        // Stattdessen die Einzelkapazitäten je Batterie prüfen.
        {
          const huaweiIds = this._wizardData.huawei_device_ids || [];
          if (this._wizardData.inverter_type === "huawei_sun2000" && huaweiIds.length >= 2) {
            const caps = this._wizardData.huawei_battery_capacities || {};
            const missing = huaweiIds.filter((id) => !(parseFloat(caps[id]) > 0));
            if (missing.length) {
              this._showValidationError("Bitte die Kapazität beider Batterien eintragen.");
              return false;
            }
            return true;
          }
        }
        if (!this._wizardData.battery_soc_sensor) {
          this._showValidationError("SOC-Sensor ist erforderlich.");
          return false;
        }
        if (
          !this._wizardData.battery_capacity_sensor &&
          !this._wizardData.battery_capacity_kwh
        ) {
          this._showValidationError(
            "Entweder Kapazitäts-Sensor oder manuelle Kapazität ist erforderlich."
          );
          return false;
        }
        return true;
      case "Anlage & Batterie": {
        // Leistungsdaten der Anlage: beide begrenzen im Modell die Summe aus
        // Einspeisung und Hauslast. Vorher wurde die AC-Grenze aus der
        // PV-Spitze geraten — an einer 10-kWp-Anlage mit 8-kW-Gerät plant das
        // Modell dann 2 kW, die nie ankommen.
        if (!(parseFloat(this._wizardData.inverter_ac_limit_kw) > 0)) {
          this._showValidationError("Bitte die AC-Grenzleistung des Wechselrichters eintragen.");
          return false;
        }
        if (!(parseFloat(this._wizardData.pv_peak_kwp) > 0)) {
          this._showValidationError("Bitte die PV-Spitzenleistung der Anlage eintragen.");
          return false;
        }
        if (this._wizardData.grid_export_limit_enabled
            && !(parseFloat(this._wizardData.grid_export_limit_kw) > 0)) {
          this._showValidationError("Bitte eine Einspeisegrenze größer als 0 kW angeben.");
          return false;
        }
        if (!(parseFloat(this._wizardData.discharge_power_kw) > 0)) {
          this._showValidationError("Bitte die Batterie-Leistungsgrenze eintragen.");
          return false;
        }
        return true;
      }
      case "Tarife & Gemeinschaft": {
        // Bei OeMAG oder Spot als Quelle gibt es kein Eingabefeld — dann
        // darf die Prüfung es auch nicht verlangen.
        if ((this._wizardData.schedule_feedin_source || "manual") === "manual"
            && !(parseFloat(this._wizardData.schedule_feedin_price) > 0)) {
          this._showValidationError("Bitte die Standardvergütung eintragen.");
          return false;
        }
        if (!(parseFloat(this._wizardData.schedule_energy_price) > 0)) {
          this._showValidationError("Bitte den Arbeitspreis eintragen.");
          return false;
        }
        // SNAP und WiNAP senken nur die Netzgebühr — ohne sie gäbe es nichts
        // zu rabattieren, der Haken wäre wirkungslos.
        if (this._wizardData.schedule_snap_enabled
            && !netzsaetze(this._wizardData, this._netzentgelte)) {
          this._showValidationError("Für die zeitvariablen Netzentgelte bitte den Netzbereich wählen — nur die Netzgebühr wird günstiger.");
          return false;
        }
        // Dieselbe Regel wie beim Speichern der Einstellungen: der
        // Aufteilungsschlüssel ist vertraglich, über 100 % geht nicht.
        const anteile = anteilssummePct(this._wizardData);
        if (anteile > 100) {
          this._showValidationError(
            `Die Anteile der Gemeinschaften ergeben zusammen ${fmtDe(anteile, 0)} % — mehr als 100 % ist nicht möglich.`);
          return false;
        }
        // Quotenmodus: ohne Tages-Abnahmequote nimmt die Gemeinschaft im
        // Modell nichts auf — die Eingabe wäre wirkungslos.
        const quoteFehlt = quoteLuecken(this._wizardData);
        if (quoteFehlt.length) {
          this._showValidationError(`Bitte die Abnahmequote eintragen: ${quoteFehlt.join(", ")}.`);
          return false;
        }
        const adresseFehlt = openadrLuecken(this._wizardData);
        if (adresseFehlt.length) {
          this._showValidationError(`Bitte eine gültige OpenADR-Adresse (http:// oder https://) eintragen: ${adresseFehlt.join(", ")}.`);
          return false;
        }
        if (energyAgentLuecke(this._wizardData)) {
          this._showValidationError("Bitte den API-Schlüssel von energy agent eintragen.");
          return false;
        }
        return true;
      }
      default:
        return true;
    }
  }

  _showValidationError(msg) {
    this._showToast(msg, "error");
  }

  _clearValidationError() {
    if (this._toastTimer) {
      clearTimeout(this._toastTimer);
      this._toastTimer = null;
    }
    this._toast = null;
    this._render();
  }

  _showToast(msg, type = "error") {
    this._toast = { msg, type };
    if (this._toastTimer) clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      this._toast = null;
      this._toastTimer = null;
      this._render();
    }, 7000);
    this._render();
  }

  async _finishWizard() {
    this._wizardLoading = true;
    this._render();

    try {
      this._wizardData.setup_complete = true;
      // Huawei Master/Slave (≥2 Batterien): SOC + Kapazität über die
      // Driver-Combined-Sensoren — Dashboard und Optimizer sehen denselben
      // kapazitätsgewichteten Wert. Single-Huawei bleibt beim eigenen Sensor.
      if (
        this._wizardData.inverter_type === "huawei_sun2000" &&
        (this._wizardData.huawei_device_ids || []).length >= 2
      ) {
        this._wizardData.battery_soc_sensor = "sensor.eeg_energy_optimizer_combined_soc";
        this._wizardData.battery_capacity_sensor = "sensor.eeg_energy_optimizer_combined_capacity";
      }
      const saveData = { ...this._wizardData };
      delete saveData.consumption_sensor;
      // Eine Bedienentscheidung, kein Einstellwert — sie gehört nicht in die
      // Konfiguration. Der Modus liegt in der Select-Entität.
      const einschalten = saveData.steuerung_einschalten !== false
        && SCHEDULE_CONTROL_INVERTERS.includes(saveData.inverter_type);
      delete saveData.steuerung_einschalten;
      delete this._wizardData.steuerung_einschalten;
      await this._hass.callWS({
        type: "eeg_optimizer/save_config",
        config: saveData,
      });
      this._clearWizardProgress();
      this._setupComplete = true;
      this._config = { ...this._wizardData };
      this._view = "dashboard";
      this._wizardLoading = false;
      this._render();

      // Integration reloads after config save — poll until optimizer is ready
      this._waitForOptimizer(0, einschalten);
    } catch (err) {
      console.error("Failed to save config:", err);
      this._wizardData.setup_complete = false;
      this._wizardLoading = false;
      // Sonst tut „Fertigstellen“ sichtbar nichts — beliebig oft.
      this._showToast(`Speichern fehlgeschlagen: ${speicherFehlerText(err)}`);
      this._render();
    }
  }

  _settingsPflichtLuecken() {
    // Dieselbe Prüfung wie im Wizard: Ohne AC-Grenzleistung und
    // PV-Spitzenleistung müsste das Modell raten, und der Ratewert begrenzt
    // die geplante Einspeisung. Was im Wizard Pflicht ist, darf man in den
    // Einstellungen nicht wieder leeren können.
    const d = this._settingsData || {};
    const fehlt = [];
    if (!(Number(d.inverter_ac_limit_kw) > 0)) fehlt.push("AC-Grenzleistung des Wechselrichters");
    if (!(Number(d.pv_peak_kwp) > 0)) fehlt.push("PV-Spitzenleistung");
    if (d.grid_export_limit_enabled && !(Number(d.grid_export_limit_kw) > 0)) {
      fehlt.push("Höhe der Einspeisegrenze");
    }
    // Fremde Prognosequelle: ohne ihre zwei Sensoren kein Tageswert und —
    // bei Forecast.Solar — keine Reihe für den Fahrplan.
    if (d.forecast_source === "solcast_solar" || d.forecast_source === "forecast_solar") {
      if (!String(d.forecast_remaining_entity || "").trim()) fehlt.push("Sensor PV-Prognose verbleibend heute");
      if (!String(d.forecast_tomorrow_entity || "").trim()) fehlt.push("Sensor PV-Prognose morgen");
      const pq = this._prerequisites;
      if (pq && !pq[d.forecast_source]) fehlt.push(`${FORECAST_LABELS[d.forecast_source]} ist nicht installiert`);
    }
    // Eigene PV-Prognose: ohne gültige Flächen rechnet der Provider nichts —
    // auch als mitlaufende Vergleichsquelle.
    if (d.forecast_source === "eigen" || d.pv_prognose_vergleich) {
      const flaechenFehler = this._flaechenFehler(d);
      if (flaechenFehler) fehlt.push(flaechenFehler);
    }
    if (d.spitzenkappung_enabled) {
      const g = Number(d.spitzenkappung_grenze_kw);
      if (!(g >= 2 && g <= 20)) fehlt.push("Grenzwert der Spitzenkappung (2 bis 20 kW)");
      const liste = Array.isArray(d.spitzenkappung_verbraucher) ? d.spitzenkappung_verbraucher : [];
      // Ohne Batterie-Stufe (Treiber ohne Entladedeckel) kappt sie nur über
      // Verbraucher — ohne einen täte sie gar nichts.
      if (liste.length === 0 && !this._kappungMitBatterie(d)) {
        fehlt.push("mindestens ein Verbraucher für die Spitzenkappung (dieser Wechselrichter kappt nicht über die Batterie)");
      }
      const rMin = this._optZahl(d.spitzenkappung_reserve_min_pct);
      const rMax = this._optZahl(d.spitzenkappung_reserve_max_pct);
      if (rMin != null && !(rMin >= 0 && rMin <= 80)) fehlt.push("Mindestreserve der Spitzenkappung (0 bis 80 %)");
      if (rMax != null && !(rMax >= 0 && rMax <= 80)) fehlt.push("Maximalreserve der Spitzenkappung (0 bis 80 %)");
      if (rMin != null && rMax != null && rMin > rMax) fehlt.push("Mindestreserve der Spitzenkappung über der Maximalreserve");
      liste.forEach((v, i) => {
        if (!String(v.leistung_entity || "").trim() || !String(v.schalter_entity || "").trim()) {
          fehlt.push(`Leistungssensor und Schalter für Verbraucher ${i + 1} (Spitzenkappung)`);
        }
        const nenn = this._optZahl(v.nennleistung_kw);
        if (nenn != null && !(nenn >= 0 && nenn <= 50)) {
          fehlt.push(`Nennleistung von Verbraucher ${i + 1} (0 bis 50 kW, Spitzenkappung)`);
        }
      });
    }
    if (d.heizstab_enabled) {
      if (!String(d.heizstab_host || "").trim()) fehlt.push("Adresse des Ohmpilot (Heizstab)");
      if (!(Number(d.heizstab_max_kw) > 0)) fehlt.push("Leistung des Heizstabs");
      if (!(Number(d.heizstab_maxtemp_c) > 0)) fehlt.push("Maximaltemperatur des Heizstabs");
    }
    // Wallbox: ohne Adresse gibt es nichts zu lesen. Die Prüfung hier statt
    // erst im Backend, damit die Meldung am Feld steht und nicht als
    // Speicherfehler zurückkommt.
    if (d.wallbox_type === "ambibox" && !String(d.ambibox_host || "").trim()) {
      fehlt.push("Adresse der Ambibox");
    }
    // Unit-ID 0 (Modbus-Broadcast) machte das Backend stumm zur 1 — lieber
    // am Feld sagen. Leer heißt Vorgabe 1.
    if (d.wallbox_type === "ambibox" && zahlGesetzt(d.ambibox_unit_id)) {
      const uid = Number(d.ambibox_unit_id);
      if (!(Number.isInteger(uid) && uid >= 1 && uid <= 247)) fehlt.push("Modbus-Unit-ID der Ambibox (1 bis 247)");
    }
    // Rückblick des Verbrauchsprofils: 0 Wochen hieße „keine Statistik“ —
    // leeres Profil, Fahrplan ohne Hausverbrauch. Das Feld zeigt danach
    // wieder 4 (`|| 4`), der Fehler wäre unsichtbar.
    // Nur im Expertenmodus — nur dort gibt es das Feld.
    if (d.expert_mode && d.lookback_weeks != null) {
      const w = Number(d.lookback_weeks);
      if (!(Number.isFinite(w) && w >= 1 && w <= 52)) fehlt.push("Rückblick des Verbrauchsprofils (1 bis 52 Wochen)");
    }
    if ((d.schedule_feedin_source || "manual") === "manual"
        && !(Number(d.schedule_feedin_price) > 0)) fehlt.push("Standardvergütung");
    if (!(Number(d.schedule_energy_price) > 0)) fehlt.push("Arbeitspreis");
    if (d.schedule_snap_enabled && !netzsaetze(d, this._netzentgelte)) {
      fehlt.push("Netzbereich (nur die Netzgebühr wird zeitvariabel günstiger)");
    }
    if (!(Number(d.discharge_power_kw) > 0)) fehlt.push("Batterie-Leistungsgrenze");
    // Zwei getrennte Nachtfenster: das der Standardvergütung braucht nur
    // deren Nachtsatz (und nur bei festem Wert — bei OeMAG und Spot wirkt
    // er nicht); das der Gemeinschaften nur deren Nachtsätze bei aktivem
    // EEG (das Backend ignoriert sie sonst komplett). Für die Gemeinschaften
    // genügt auch das Standard-Fenster — leer fällt das Backend darauf
    // zurück.
    if ((d.schedule_feedin_source || "manual") === "manual"
        && Number(d.schedule_feedin_price_night ?? 0) > 0
        && (!d.schedule_night_start || !d.schedule_night_end)) {
      fehlt.push("Nachtfenster der Standardvergütung");
    }
    const eegAktiv = d.enable_peakshare !== false;
    const gemeinschaftsNacht = eegAktiv && (
      Number(d.peakshare_price_night ?? 0) > 0
      || Number(d.peakshare_price_night_2 ?? 0) > 0);
    if (gemeinschaftsNacht
        && (!d.peakshare_night_start || !d.peakshare_night_end)
        && (!d.schedule_night_start || !d.schedule_night_end)) {
      fehlt.push("Nachtfenster der Gemeinschaften");
    }
    // Der Aufteilungsschlüssel ist eine vertragliche Größe: über 100 % kann er
    // nicht gehen. Darunter ist erlaubt — der Rest geht an den Energieversorger.
    const anteile = anteilssummePct(d);
    if (anteile > 100) {
      fehlt.push(`Anteile der Gemeinschaften (Summe ${fmtDe(anteile, 0)} % statt maximal 100 %)`);
    }
    for (const name of quoteLuecken(d)) fehlt.push(`Abnahmequote der Gemeinschaft ${name}`);
    for (const name of openadrLuecken(d)) fehlt.push(`gültige OpenADR-Adresse (http/https) der Gemeinschaft ${name}`);
    if (energyAgentLuecke(d)) fehlt.push("API-Schlüssel von energy agent");
    for (const luecke of netzladenLuecken(d, this._serverBezug(d))) fehlt.push(luecke);
    return fehlt;
  }

  async _saveSettings() {
    // save_config ist nur für Administratoren. Sonst verlangte die Prüfung
    // unten Felder, die get_config einem Nicht-Admin gar nicht schickt
    // (Adressen, API-Schlüssel), bevor das eigentliche Nein käme.
    if (this._hass?.user?.is_admin === false) {
      this._showToast("Einstellungen speichern dürfen nur Administratoren.");
      return;
    }
    try {
      // Re-read all settings inputs to catch values not yet captured by events
      for (const el of this._shadow.querySelectorAll("[data-field^='settings_']")) {
        // Gesperrte Felder zeigen fremde Werte (Tarif der Gemeinschaft vom
        // Server, Nachtfenster nach dem heutigen Sonnenstand). Nachgelesen
        // überschrieben sie die eigenen Werte des Mitglieds — die gelten
        // wieder, sobald der Server-Tarif wegfällt.
        if (el.disabled) continue;
        const realField = el.dataset.field.replace("settings_", "");
        if (el.type === "checkbox") {
          this._settingsData[realField] = el.checked;
        } else if (el.type === "number" || el.type === "range") {
          // leseZahl, nicht parseFloat: Preisfelder stehen in Cent, die
          // Konfiguration haelt Euro. Ohne die Umrechnung landeten hier 8,2
          // als 8,20 EUR/kWh — dieser Pfad liest das DOM noch einmal
          // vollstaendig nach und traegt deshalb dasselbe Risiko.
          this._settingsData[realField] = leseZahl(el);
        } else {
          this._settingsData[realField] = el.value;
        }
      }
      // Erst nach dem Nachlesen prüfen — sonst zählt ein gerade getippter
      // Wert noch nicht mit.
      const luecken = this._settingsPflichtLuecken();
      if (luecken.length) {
        this._settingsFehler = luecken;
        this._render();
        return;
      }
      this._settingsFehler = null;

      const changed = {};
      const cfg = this._config || {};
      for (const [k, v] of Object.entries(this._settingsData)) {
        if (JSON.stringify(v) !== JSON.stringify(cfg[k])) changed[k] = v;
      }
      // Kam der API-Schlüssel nicht mit der Konfiguration (get_config lässt
      // Geheimnisse für manche Nutzer weg), steht das Feld leer — ein leerer
      // Wert hieße dann „Schlüssel löschen“, ohne dass ihn jemand angefasst hat.
      if (changed.energy_agent_api_key === "" && cfg.energy_agent_api_key === undefined) {
        delete changed.energy_agent_api_key;
      }
      if (Object.keys(changed).length === 0) {
        this._view = "dashboard"; this._render(); return;
      }
      await this._hass.callWS({ type: "eeg_optimizer/save_config", config: changed });
      // Update local config immediately (no full reload anymore)
      this._config = {...this._config, ...changed};
      // Reload PeakShare data if community or enable_peakshare changed
      if ("peakshare_community" in changed || "peakshare_community_2" in changed
          || "enable_peakshare" in changed || "eeg_demand_source" in changed) {
        this._peakshareDataLoaded = false;
        this._peakshareData = null;
        if (this._peakshareAktiv()) this._loadPeakShareData();
      }
      // Quelle oder Schlüssel gewechselt: die Integration lädt dafür neu
      // (anderer Provider), der Abruf oben kommt ihr zuvor. Nachholen, statt
      // bis zur 5-Minuten-Auffrischung ohne Bedarfskurve zu bleiben.
      if ("eeg_demand_source" in changed || "energy_agent_api_key" in changed
          || "openadr_url" in changed || "openadr_url_2" in changed) {
        setTimeout(() => { if (this._peakshareAktiv()) this._loadPeakShareData(); }, 15000);
      }
      this._view = "dashboard";
      this._render();
    } catch (err) {
      console.error("Settings save error:", err);
      alert("Fehler beim Speichern: " + speicherFehlerText(err));
    }
  }

  /* ── localStorage persistence ─────────────────── */

  _saveWizardProgress() {
    // Der API-Schlüssel bleibt nicht im Browser liegen: Der 24-h-Ablauf greift
    // erst beim nächsten Laden, ein abgebrochener Assistent ließe ihn sonst
    // unbegrenzt im localStorage. Nach einem Neuladen ist er neu einzutragen.
    const { energy_agent_api_key: _schluessel, ...data } = this._wizardData || {};
    localStorage.setItem(
      WIZARD_KEY,
      JSON.stringify({
        step: this._wizardStep,
        data,
        ts: Date.now(),
      })
    );
  }

  _loadWizardProgress() {
    const raw = localStorage.getItem(WIZARD_KEY);
    if (!raw) return null;
    try {
      const state = JSON.parse(raw);
      if (Date.now() - state.ts > 86400000) {
        // 24h expiry
        localStorage.removeItem(WIZARD_KEY);
        return null;
      }
      return state;
    } catch {
      localStorage.removeItem(WIZARD_KEY);
      return null;
    }
  }

  _clearWizardProgress() {
    localStorage.removeItem(WIZARD_KEY);
  }

  _toggleHaSidebar() {
    // Fire the hass-toggle-menu event that HA's shell listens for.
    // This works on both desktop (toggle sidebar) and mobile (open drawer).
    const ev = new Event("hass-toggle-menu", { bubbles: true, composed: true });
    this.dispatchEvent(ev);
  }

  async _waitForOptimizer(attempt = 0, einschalten = false) {
    // Poll config every 2s until setup_complete is reflected (max 15 attempts = 30s)
    if (attempt >= 15) {
      this._loadConfig();
      if (einschalten) this._modusEinschalten();
      return;
    }
    try {
      const res = await this._hass.callWS({ type: "eeg_optimizer/get_config" });
      // get_config antwortet flach (wie in _loadConfig), nicht unter `config`.
      // setup_complete steht schon direkt nach dem Speichern drin; bereit
      // ist die Integration erst, wenn ihre Modus-Entität wieder einen
      // Zustand hat — sonst liefen Entitätsauflösung und „Ein“ ins Leere.
      let bereit = false;
      if (res?.setup_complete) {
        const ids = await this._hass.callWS({ type: "eeg_optimizer/get_entity_ids" });
        const select = ids?.entity_ids?.[SELECT_SUFFIX];
        const zustand = select ? this._hass.states?.[select]?.state : null;
        bereit = !!zustand && zustand !== "unavailable";
      }
      if (bereit) {
        await this._loadConfig();
        this._loadActivityLog();
        this._subscribeActivityEvents();
        if (einschalten) this._modusEinschalten();
        return;
      }
    } catch (_) { /* integration still reloading */ }
    setTimeout(() => this._waitForOptimizer(attempt + 1, einschalten), 2000);
  }

  // Nach dem Assistenten auf „Ein“ schalten (Haken in der Zusammenfassung).
  // Die Integration lädt nach dem Speichern neu, und die Select-Entität
  // stellt dabei ihren letzten Zustand wieder her — ein Schalten mitten im
  // Neuladen ginge verloren. Deshalb: schalten, nach 3 s nachsehen, bis zu
  // fünfmal wiederholen. Scheitert es, bleibt der Schalter im Dashboard.
  async _modusEinschalten(versuch = 0) {
    if (!this._hass || versuch >= 5) return;
    const entity = this._entityIds?.select || "select.eeg_energy_optimizer_optimizer";
    if (this._readState(entity)?.state === "Ein") return;
    try {
      if (this._readState(entity)) {
        await this._hass.callService("select", "select_option", { entity_id: entity, option: "Ein" });
      }
    } catch (e) {
      console.warn("Modus Ein nicht setzbar:", e);
    }
    setTimeout(() => this._modusEinschalten(versuch + 1), 3000);
  }

  async _loadActivityLog() {
    if (!this._hass) return;
    // Nur die zuletzt gestartete Ladung zählt (_loadConfig und
    // _waitForOptimizer laden kurz hintereinander). Live-Einträge, die
    // während der Anfrage eintreffen, sammelt _aktivitaetEintragen in
    // _activityNachzuegler — die Antwort ersetzt die Liste, sie wären sonst
    // verloren, falls der Server sie erst nach dem Lesen angehängt hat.
    const nr = (this._activityLadeNr || 0) + 1;
    this._activityLadeNr = nr;
    this._activityNachzuegler = [];
    try {
      const result = await this._hass.callWS({
        type: "eeg_optimizer/get_activity_log",
        offset: 0,
        limit: 100,
      });
      if (nr !== this._activityLadeNr) return;
      const eintraege = result?.entries || [];
      const bekannt = new Set(eintraege.map(aktivitaetSchluessel));
      const fehlend = this._activityNachzuegler
        .filter(e => !bekannt.has(aktivitaetSchluessel(e)));
      this._activityLog = fehlend.concat(eintraege);
      this._activityTotal = (result?.total || 0) + fehlend.length;
      this._activityHasMore = result?.has_more || false;
      this._render();
    } catch (e) {
      // Silently ignore — log may not be available yet
    } finally {
      if (nr === this._activityLadeNr) this._activityNachzuegler = null;
    }
  }

  async _loadPeakShareCommunities(d, nachQuellwechsel = false) {
    const daten = d || (this._view === "settings" ? this._settingsData : this._wizardData);
    if ((daten?.eeg_demand_source || "peakshare") === "energy_agent") {
      return this._probeEnergyAgent(daten);
    }
    // OpenADR: jede Gemeinschaft hat ihre eigene Adresse, eine Liste gibt es nicht.
    if (daten?.eeg_demand_source === "openadr") return;
    if (!this._hass || this._peakshareCommunitiesLoading) return;
    this._peakshareCommunitiesLoading = true;
    try {
      const result = await this._hass.callWS({
        type: "eeg_optimizer/get_peakshare_communities",
      });
      const liste = result?.communities || [];
      this._peakshareCommunitiesCache = liste;
      // Nach dem Wechsel von energy agent stehen dort noch dessen Namen —
      // PeakShare kennt sie nicht, und ohne passenden Namen bleibt der
      // Bedarf leer (19.11.2026). Ersetzen (BEG zuerst) bzw. leeren.
      if (nachQuellwechsel && daten && liste.length) {
        if (!liste.includes(daten.peakshare_community)) {
          daten.peakshare_community = liste.find(n => istBeg(n)) || "";
        }
        if (daten.peakshare_community_2 && !liste.includes(daten.peakshare_community_2)) {
          daten.peakshare_community_2 = "";
        }
        if (daten === this._wizardData) this._saveWizardProgress();
      }
      this._gemeinschaftenVorbelegen();
      this._render();
    } catch (e) {
      console.error("Failed to load PeakShare communities:", e);
    } finally {
      this._peakshareCommunitiesLoading = false;
    }
  }

  // energy agent: Gemeinschaften kommen aus dem Schlüssel des Mitglieds.
  // Sie werden übernommen (Wizard UND Einstellungen) — es gibt nichts zu
  // wählen, solange der Schlüssel nicht mehr als zwei kennt. Ein Name, den
  // der Schlüssel nicht (mehr) kennt, fliegt raus.
  async _probeEnergyAgent(d) {
    if (!this._hass || !d) return;
    const key = String(d.energy_agent_api_key || "").trim();
    if (!key) {
      this._peakshareCommunitiesCache = [];
      this._energyAgentStatus = null;
      this._render();
      return;
    }
    const nr = (this._energyAgentNr = (this._energyAgentNr || 0) + 1);
    this._energyAgentStatus = { busy: true };
    this._render();
    let r;
    try {
      r = await this._hass.callWS({ type: "eeg_optimizer/probe_energy_agent", api_key: key });
    } catch (e) {
      r = { ok: false, communities: [], fehler: e?.message || "Abfrage fehlgeschlagen" };
    }
    if (nr !== this._energyAgentNr) return;
    const liste = r?.communities || [];
    this._peakshareCommunitiesCache = liste;
    this._energyAgentStatus = { busy: false, ok: !!r?.ok, fehler: r?.fehler || null, anzahl: liste.length };
    if (r?.ok && liste.length) {
      if (!liste.includes(d.peakshare_community)) d.peakshare_community = liste[0];
      if (d.peakshare_community_2 && !liste.includes(d.peakshare_community_2)) d.peakshare_community_2 = "";
      if (!d.peakshare_community_2 && liste.length === 2) {
        d.peakshare_community_2 = liste.find(n => n !== d.peakshare_community) || "";
      }
      if (d === this._wizardData) this._saveWizardProgress();
    }
    this._render();
  }

  // Vorauswahl im WIZARD: Gemeinschaft 1 die BEG, Gemeinschaft 2 die erste
  // EEG der Liste. Die PeakShare-API liefert nur Namen und keinen Typ —
  // entschieden wird deshalb am Namen, und nur solange der Nutzer noch
  // nichts gewählt hat. In den Einstellungen (_settingsData) wird nie
  // vorbelegt: dort gilt, was gespeichert ist.
  _gemeinschaftenVorbelegen() {
    const liste = this._peakshareCommunitiesCache || [];
    if (!liste.length || !this._wizardData) return;
    const passt = (name, wort) => String(name).toUpperCase().includes(wort);
    const d = this._wizardData;

    // Gemeinschaft 1: der vorbelegte Platzhalter "BEG" steht selten so in
    // der Liste — durch den echten Namen ersetzen, sonst zeigt das
    // Auswahlfeld einen Eintrag, den es gar nicht gibt.
    if (!d.peakshare_community || !liste.includes(d.peakshare_community)) {
      const beg = liste.find(n => passt(n, "BEG"));
      if (beg) d.peakshare_community = beg;
    }
    if (!d.peakshare_community_2) {
      const eeg = liste.find(
        n => passt(n, "EEG") && n !== d.peakshare_community
      );
      if (eeg) d.peakshare_community_2 = eeg;
    }
  }

  async _loadPeakShareData() {
    if (!this._hass) return;
    try {
      const result = await this._hass.callWS({
        type: "eeg_optimizer/get_peakshare_data",
      });
      this._peakshareData = result;
      this._peakshareDataLoaded = true;
      this._render();
    } catch (e) {
      console.error("Failed to load PeakShare data:", e);
    }
  }


  async _loadSchedule() {
    if (!this._hass) return;
    try {
      this._scheduleData = await this._hass.callWS({ type: "eeg_optimizer/get_schedule" });
      this._scheduleLoaded = true;
      this._render();
    } catch (e) {
      console.error("Fahrplan konnte nicht geladen werden:", e);
    }
  }

  async _refreshSchedule() {
    if (!this._hass || this._scheduleBusy) return;
    this._scheduleBusy = true;
    this._render();
    try {
      this._scheduleData = await this._hass.callWS({ type: "eeg_optimizer/refresh_schedule" });
      this._scheduleLoaded = true;
    } catch (e) {
      console.error("Fahrplan-Neuberechnung fehlgeschlagen:", e);
      this._scheduleData = { available: false, error: e.message || String(e) };
    } finally {
      this._scheduleBusy = false;
      this._render();
    }
  }

  /* ── Ist-Verlauf aus dem Recorder ───────────────── */

  // Welche Entitäten der Verlauf braucht. Die IDs kommen aus der Registry
  // (this._entityIds) bzw. der Konfiguration — Home Assistant bildet die
  // entity_id aus dem ANZEIGENAMEN, sie ist also nicht ratbar.
  _schedHistEntities() {
    const ids = {};
    const put = (feld, key, muster) => {
      const eid = this._entityIds?.[key] || muster;
      if (eid) ids[feld] = eid;
    };
    put("pv", "pv_leistung", "sensor.eeg_energy_optimizer_pv_leistung");
    put("grid", "netzleistung", "sensor.eeg_energy_optimizer_netzleistung");
    put("bat", "batterieleistung", "sensor.eeg_energy_optimizer_batterieleistung");
    put("planBat", "fahrplan_batterieleistung", "sensor.eeg_energy_optimizer_fahrplan_batterieleistung");
    put("planGrid", "fahrplan_netzleistung", "sensor.eeg_energy_optimizer_fahrplan_netzleistung");
    const soc = this._config?.battery_soc_sensor;
    if (soc) ids.soc = soc;
    // Gemessene Puffertemperatur — neben der Prognose im Ladestandsfeld.
    if (this._config?.heizstab_enabled) {
      put("heiztemp", "heizstab_temperatur", "sensor.eeg_energy_optimizer_heizstab_temperatur");
    }
    return ids;
  }

  _schedHistStart(range, endMs) {
    if (range === "yesterday") {
      const dt = new Date(endMs);
      dt.setHours(0, 0, 0, 0);
      dt.setDate(dt.getDate() - 1);
      return dt.getTime();
    }
    return endMs - 12 * 3600000;   // Standard-Rückblick
  }

  async _loadScheduleHistory(force = false) {
    const range = this._schedHistRange || "off";
    if (range === "off" || !this._hass) return;
    if (this._schedHistBusy) return;
    if (!force && this._schedHist?.range === range
        && Date.now() - this._schedHist.loadedAt < 60000) return;

    this._schedHistBusy = true;
    this._schedHistError = null;
    this._render();

    try {
      const endMs = Date.now();
      const startMs = this._schedHistStart(range, endMs);
      const ids = this._schedHistEntities();
      const resMs = Math.max(1, Number(this._scheduleData?.time_res_min) || 15) * 60000;
      // minimal_response + no_attributes: 48 h Leistungsdaten sind sonst ein
      // Vielfaches an Nutzlast, gebraucht wird nur Wert + Zeitstempel.
      const raw = await this._hass.callWS({
        type: "history/history_during_period",
        start_time: new Date(startMs).toISOString(),
        end_time: new Date(endMs).toISOString(),
        entity_ids: Object.values(ids),
        minimal_response: true,
        no_attributes: true,
      });
      this._schedHist = {
        range, startMs, endMs,
        loadedAt: Date.now(),
        rows: this._bucketHistory(raw || {}, ids, startMs, endMs, resMs),
      };
    } catch (e) {
      console.error("Verlauf konnte nicht geladen werden:", e);
      this._schedHist = null;
      this._schedHistError = e?.message || String(e);
    } finally {
      this._schedHistBusy = false;
      this._render();
      // Wurde während der Abfrage weitergeschaltet, gleich das Richtige
      // holen — sonst bliebe das Diagramm bis zum nächsten Zyklus leer.
      if ((this._schedHistRange || "off") !== range) this._loadScheduleHistory();
    }
  }

  // Recorder-Zustände auf das Slot-Raster des Fahrplans mitteln.
  // Zeitgewichtet, nicht als einfacher Mittelwert: die Sensoren schreiben
  // unregelmäßig (nur bei Änderung), ein Wert gilt bis zum nächsten. Ohne
  // Gewichtung zöge eine Minute mit vielen kleinen Änderungen den Mittelwert
  // eines Viertelstundenblocks nach sich.
  _bucketHistory(raw, ids, startMs, endMs, resMs) {
    const feldVon = {};
    for (const [feld, eid] of Object.entries(ids)) feldVon[eid] = feld;
    const b0 = Math.floor(startMs / resMs) * resMs;
    const eimer = new Map();   // Index -> {feld: {summe, dauer}}

    const eintragen = (idx, feld, wert, dauer) => {
      let e = eimer.get(idx);
      if (!e) { e = {}; eimer.set(idx, e); }
      const f = e[feld] || (e[feld] = { summe: 0, dauer: 0 });
      f.summe += wert * dauer;
      f.dauer += dauer;
    };

    for (const [eid, zustaende] of Object.entries(raw)) {
      const feld = feldVon[eid];
      if (!feld || !Array.isArray(zustaende)) continue;
      const pkte = [];
      for (const z of zustaende) {
        const rohWert = z?.s != null ? z.s : z?.state;
        const wert = parseFloat(rohWert);
        const ts = z?.lu != null
          ? Number(z.lu) * 1000
          : Date.parse(z?.last_updated || z?.last_changed || "");
        if (!isFinite(ts)) continue;
        pkte.push({ ts, wert: isFinite(wert) ? wert : null });
      }
      pkte.sort((a, b) => a.ts - b.ts);
      for (let i = 0; i < pkte.length; i++) {
        if (pkte[i].wert == null) continue;      // unavailable/unknown
        const von = Math.max(pkte[i].ts, startMs);
        const bis = Math.min(i + 1 < pkte.length ? pkte[i + 1].ts : endMs, endMs);
        if (bis <= von) continue;
        let t = von;
        while (t < bis) {
          const idx = Math.floor((t - b0) / resMs);
          const ende = Math.min(bis, b0 + (idx + 1) * resMs);
          eintragen(idx, feld, pkte[i].wert, ende - t);
          t = ende;
        }
      }
    }

    const mittel = (e, feld) => {
      const f = e[feld];
      return f && f.dauer > 0 ? f.summe / f.dauer : null;
    };
    const zeilen = [];
    for (const [idx, e] of [...eimer.entries()].sort((a, b) => a[0] - b[0])) {
      const pv = mittel(e, "pv");
      const grid = mittel(e, "grid");
      // Kein Drehen: Sensoren und Diagramm zählen beide positiv = LADEN.
      const bat = mittel(e, "bat");
      const planBat = mittel(e, "planBat");
      // Hausverbrauch braucht keine eigene Abfrage: er folgt aus der
      // Leistungsbilanz — PV minus Batterie minus Netz, genau die Identität
      // aus der Sensordefinition (Netz positiv = Einspeisung).
      const cons = (pv == null || bat == null || grid == null) ? null : pv - bat - grid;
      zeilen.push({
        t: b0 + idx * resMs,
        pv, grid, bat, cons,
        soc: mittel(e, "soc"),
        planBat,
        planGrid: mittel(e, "planGrid"),
        heiztemp: mittel(e, "heiztemp"),
      });
    }
    return zeilen;
  }

  _showSchedTooltip(hit, ev) {
    // Der Tooltip hängt bewusst NICHT im scrollenden Container: dort schnitt
    // ihn `overflow-x:auto` oben ab (setzt overflow-y implizit ebenfalls auf
    // auto), er wurde gesetzt und war trotzdem nie zu sehen.
    const wrapper = hit.closest(".sched-chart-card");
    const tt = wrapper?.querySelector(".sched-tooltip");
    if (!tt) return;
    const d = hit.dataset;

    if (tt.dataset.slot !== d.key) {
      const chip = (colour) => colour
        ? `<span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${colour};margin-right:5px"></span>`
        : "";
      if (d.past === "1") {
        // Links von „jetzt": gemessener Ist-Wert neben dem Wert, der damals
        // geplant war. Genau dafür stehen die Fahrplan-Sensoren im Recorder.
        const kopf = (t) => `<span style="color:var(--secondary-text-color);font-size:11px;text-align:right">${t}</span>`;
        const zelle = (v, stark) => `<span style="text-align:right${stark ? ";font-weight:600" : ";color:var(--secondary-text-color)"}">${v}</span>`;
        const zeile = (colour, label, ist, plan) =>
          `<span style="color:var(--secondary-text-color)">${chip(colour)}${label}</span>`
          + zelle(ist, true) + zelle(plan, false);
        tt.innerHTML =
          `<div style="font-weight:600;margin-bottom:4px">${d.time}</div>`
          + `<div style="display:grid;grid-template-columns:auto auto auto;gap:2px 12px;align-items:baseline">`
          + `<span></span>${kopf("Ist")}${kopf("geplant")}`
          + zeile("#fbc02d", "PV", d.ipv, d.ppv)
          + zeile("#616161", "Verbrauch", d.icons, d.pcons)
          + zeile("#43a047", "Netz", d.igrid, d.pgrid)
          + zeile("#1e88e5", "Batterie", d.ibat, d.pbat)
          + zeile("#7cb342", "Ladestand", d.isoc, d.psoc)
          + (d.ptemp != null ? zeile("#8e24aa", "Puffer \u00b0C", d.itemp ?? "---", d.ptemp) : "")
          + `</div>`
          + `<div style="margin-top:5px;color:var(--secondary-text-color);font-size:10.5px">kW bzw. %  &middot;  Netz + = Einspeisung, Batterie + = laden</div>`;
      } else {
        const line = (label, value, unit, colour) =>
          `<div style="display:flex;gap:8px;justify-content:space-between">
             <span style="color:var(--secondary-text-color)">${chip(colour)}${label}</span>
             <strong>${value} ${unit}</strong>
           </div>`;
        const bat = parseFloat(String(d.pbat).replace(",", "."));
        const batText = !isFinite(bat)
          ? "---"
          : Math.abs(bat) < 0.005
            ? "halten"
            : `${bat > 0 ? "laden" : "entladen"} ${fmtDe(Math.abs(bat), 2)} kW`;
        tt.innerHTML =
          `<div style="font-weight:600;margin-bottom:4px">${d.time}</div>`
          + line("PV", d.ppv, "kW", "#fbc02d")
          + line("Verbrauch", d.pcons, "kW", "#616161")
          + line("Netz", d.pgrid, "kW", "#43a047")
          + line("Batterie", batText, "", bat > 0 ? "#1e88e5" : "#ef6c00")
          + line("Ladestand", d.psoc, "%", "#7cb342")
          + (d.pheiz != null ? line("Heizstab", d.pheiz, "kW", "#c62828") : "")
          + (d.pnetzl != null ? line("Netzladung", d.pnetzl, "kW", "#6a1b9a") : "")
          + (d.ptemp != null ? line("Puffertemperatur", d.ptemp, "\u00b0C", "#8e24aa") : "");
      }
      if (d.preis != null) {
        tt.innerHTML +=
          `<div style="display:flex;gap:8px;justify-content:space-between;margin-top:2px">
             <span style="color:var(--secondary-text-color)">${chip("#43a047")}Einspeisepreis</span>
             <strong>${d.preis} ct/kWh</strong>
           </div>`;
      }
      if (d.eegj) {
        let serien = [];
        try { serien = JSON.parse(d.eegj); } catch (e) { serien = []; }
        for (const e of serien) {
          tt.innerHTML += e.t
            ? `<div style="display:flex;gap:8px;justify-content:space-between;margin-top:2px">
               <span style="color:var(--secondary-text-color)">${chip(e.f)}${this._escapeHtml(e.n)}</span>
               <strong>${this._escapeHtml(e.t)}</strong>
             </div>`
            : `<div style="display:flex;gap:8px;justify-content:space-between;margin-top:2px">
               <span style="color:var(--secondary-text-color)">${chip(e.f)}${e.u ? "Überschuss" : "Bedarf"} ${this._escapeHtml(e.n)}</span>
               <strong>${e.v} kWh</strong>
             </div>`;
        }
      }
      if (d.grund) {
        tt.innerHTML +=
          `<div style="margin-top:5px;padding-top:4px;border-top:1px solid var(--divider-color);max-width:240px;white-space:normal;font-size:11px">${this._escapeHtml(d.grund)}</div>`;
      }
      tt.dataset.slot = d.key;
    }

    // Fadenkreuz durch beide Felder: zeigt, welcher Zeitpunkt gelesen wird.
    const svg = hit.ownerSVGElement;
    const cursor = svg?.querySelector(".sched-cursor");
    if (cursor && d.cx) {
      cursor.setAttribute("x1", d.cx);
      cursor.setAttribute("x2", d.cx);
      cursor.style.visibility = "visible";
    }
    const dot = svg?.querySelector(".sched-cursor-soc");
    if (dot) {
      if (d.cx && d.socy) {
        dot.setAttribute("cx", d.cx);
        dot.setAttribute("cy", d.socy);
        dot.style.visibility = "visible";
      } else {
        dot.style.visibility = "hidden";
      }
    }

    tt.style.display = "block";
    const r = hit.getBoundingClientRect();
    const wr = wrapper.getBoundingClientRect();
    const tw = tt.offsetWidth || 0;
    // Neben die Zeigerlinie statt mittig darüber, auf der Seite mit mehr
    // Platz, und oben an den Feldrand statt auf Fingerhöhe: Linie, Punkt
    // und die Kurven daneben bleiben sichtbar, der Finger verdeckt nichts.
    // Mittig über dem Zeitpunkt deckte das Fenster genau die Stelle zu, die
    // man gerade lesen wollte.
    const sr = svg ? svg.getBoundingClientRect() : r;
    const massstab = svg?.viewBox?.baseVal?.width ? sr.width / svg.viewBox.baseVal.width : 1;
    const linieX = d.cx ? sr.left - wr.left + Number(d.cx) * massstab
      : r.left - wr.left + r.width / 2;
    const abstand = 12;
    const links = linieX < wr.width / 2 ? linieX + abstand : linieX - abstand - tw;
    tt.style.left = `${Math.min(Math.max(links, 4), Math.max(4, wr.width - tw - 4))}px`;
    tt.style.top = `${r.top - wr.top}px`;
  }

  _renderSchedule() {
    const d = this._scheduleData;
    if (!d) {
      return `<p style="color:var(--secondary-text-color);font-size:14px">Lade Optimierungsplan…</p>`;
    }
    if (!d.available) {
      return `<div style="font-size:14px">
        <p style="color:var(--secondary-text-color);margin:8px 0">
          Noch kein Optimierungsplan: ${d.error ? this._escapeHtml(d.error) : "unbekannter Grund"}
        </p>
        <button class="btn" data-action="refresh-schedule" ${this._scheduleBusy ? "disabled" : ""}>
          ${this._scheduleBusy ? "Rechne..." : "Jetzt rechnen"}
        </button>
      </div>`;
    }

    const alleSlots = d.slots || [];
    if (!alleSlots.length) return `<p style="font-size:14px">Der Optimierungsplan ist leer.</p>`;
    // Gezeigt wird nur der gewählte Ausschnitt des Plans. Gerechnet wird
    // weiterhin über den vollen Horizont — was hinten wegfällt, fehlt der
    // Optimierung nicht, es steht nur nicht im Bild.
    // Der Ausschnitt gilt auf jedem Gerät — 24/36/48 h sind auch am Handy
    // wählbar. Bis 1.5.21 war er dort fest auf 24 h gedeckelt, weil längere
    // Spannen querscrollen mussten; seit die Zeichenbreite der Kartenbreite
    // folgt (unten) passt jede Spanne ins Bild. Der Preis ist die zeitliche
    // Auflösung: bei 48 h auf 300 px fasst `bucket` mehrere Slots zu einem
    // Balken zusammen, sonst wären es Haarlinien. `narrow` setzt HA.
    const schmal = !!this._narrow;
    const planStunden = Number(this._schedPlanRange) || 48;
    const planEnde = new Date(alleSlots[0].t).getTime() + planStunden * 3600000;
    const slots = alleSlots.filter(s => new Date(s.t).getTime() <= planEnde);
    // Referenz „ohne Optimierung" (Standardbetrieb, siehe schedule.py):
    // derselbe Ausschnitt, dieselben Achsen — nur so sind die Bilder
    // vergleichbar.
    const refSlots = (d.referenz_slots || []).filter(
      s => new Date(s.t).getTime() <= planEnde);

    // --- Zeitachse ------------------------------------------------------
    // Bis 1.5.11 rechnete x() mit dem Slot-INDEX. Mit dem gemessenen Verlauf
    // geht das nicht mehr: Vergangenheit und Plan haben unterschiedlich viele
    // Punkte und unterschiedliche Raster. x() ist seither eine echte
    // Zeitachse in Millisekunden — vom Beginn des Rückblicks bis zum Ende
    // des letzten Slots.
    const resMs = Math.max(1, Number(d.time_res_min) || 15) * 60000;
    const slotT = slots.map(s => new Date(s.t).getTime());
    // Batterie im Diagramm: positiv = LADEN, negativ = entladen. Haralds
    // Modell zählt umgekehrt (positiv = entladen); gedreht wird genau hier,
    // an der Anzeigegrenze. So zeigen Diagramm, Tooltip und die Sensoren
    // „Batterieleistung" / „Fahrplan Batterieleistung" dasselbe Vorzeichen —
    // vorher widersprach die Karte den eigenen Sensoren.
    const slotBat = slots.map(s => (s.battery_p == null ? null : -s.battery_p));
    // Heizstab: die Serie nur zeichnen, wenn der Plan ihm etwas zuweist —
    // eine flache Nulllinie wäre Rauschen. Legende und Kennzahl aber immer,
    // sobald ein Heizstab konfiguriert ist: sonst sieht man einem Plan ohne
    // Überschuss nicht an, ob der Heizstab überhaupt mitgedacht wird.
    const hatHeizstab = slots.some(s => Number(s.heizstab) > 0.01);
    // „Batterie aus dem Netz laden" (Beta): Spalte nur in Plänen mit Netzladen.
    const hatNetzladung = slots.some(s => Number(s.netzladung) > 0.01);
    const heizstabKonfiguriert = !!this._config?.heizstab_enabled;
    const heizstabPlanKwh = slots.reduce((sum, s) => sum + (Number(s.heizstab) || 0), 0)
      * (Math.max(1, Number(d.time_res_min) || 15) / 60);
    // Puffertemperatur: schedule.py rechnet sie aus der geplanten Wärme nach
    // (kein Teil des LP). Gezeichnet im Ladestandsfeld — dessen Skala
    // 0..100 % deckt sich mit 0..100 °C, es braucht keine zweite Achse.
    const hatPufferTemp = slots.some(s => s.puffer_temp_c != null);
    const pufferMaxC = Number(d.puffer_maxtemp_c) || 0;
    const histRange = this._schedHistRange || "off";
    const hist = (histRange !== "off" && this._schedHist?.range === histRange)
      ? this._schedHist : null;
    const rows = hist?.rows || [];
    const nowMs = Date.now();
    const t0 = hist ? Math.min(hist.startMs, slotT[0]) : slotT[0];
    const t1 = Math.max(slotT[slotT.length - 1] + resMs, hist ? hist.endMs : 0);
    const span = Math.max(resMs, t1 - t0);
    // Gezoomt zeichnet die Achse nur den Ausschnitt; alles darüber hinaus
    // schneidet der clipPath ab. Mindestens zwei Stunden, sonst stehen nur
    // noch acht Viertelstunden quer über dem Handy.
    const zoomMin = Math.min(span, Math.max(4 * resMs, 2 * 3600000));
    const zoom = this._schedZoomKlemmen(this._schedZoom, t0, t1, zoomMin);
    const vt0 = zoom ? zoom.von : t0;
    const vspan = zoom ? zoom.bis - zoom.von : span;

    // --- Skalierung -----------------------------------------------------
    // Ein SVG, zwei Felder: oben die Leistungen (kW, Null in der Mitte) und
    // der Gemeinschaftsbedarf (kWh/h, rechte Achse), unten der Ladestand (%).
    // Getrennte Wertachsen, EINE Zeitachse — drei Einheiten in einem
    // Achsensystem waeren unlesbar, zwei getrennte SVGs koennen beim
    // Querscrollen auseinanderlaufen und teilen keinen Zeiger.
    // Zeichenbreite = gemessene Anzeigebreite der Karte (siehe _cw()). Damit
    // ist eine SVG-Einheit genau ein Pixel: `font-size="10"` sind 10 px, auf
    // jedem Gerät. Vorher folgte die Breite der Zeitspanne (17,5 px/h) und
    // die viewBox stauchte alles auf die Kartenbreite — am Handy landeten die
    // Achsen bei 6–8 px, am Desktop wurde ein 24-h-Ausschnitt auf das
    // Doppelte gestreckt. Querscrollen entfällt dadurch ganz.
    const W = this._cw("sched");
    // EEG-Bedarfskurve (PeakShare) — Kontext hinter dem Fahrplan, eigene
    // rechte Achse: die Gemeinschaft rechnet in kWh je Stunde, das hat mit
    // der kW-Skala der eigenen Anlage nichts zu tun.
    // Beide Gemeinschaften: der Fahrplan rechnet mit beiden Saldokurven,
    // also stehen auch beide zur Wahl (Pillen über dem Diagramm).
    const rohSerien = this._peakshareData?.communities?.length
      ? this._peakshareData.communities
      : (this._peakshareData?.intervals
        ? [{ name: this._peakshareData.community || "Gemeinschaft",
             intervals: this._peakshareData.intervals }]
        : []);
    // Eine Farbe je Gemeinschaft, die Richtung trägt die Aussage: Bedarf
    // über der Nulllinie, Überschuss darunter. So bleibt auf einen Blick
    // erkennbar, welche Gemeinschaft gemeint ist, ohne dass sich die Farben
    // verdoppeln.
    const eegFarben = ["#8e24aa", "#00897b"];
    let eegSerien = [];
    if (this._peakshareAktiv()) {
      eegSerien = rohSerien.map((serie, i) => {
        // Viertelstundenraster wie die API (V2): 192 Intervalle über 48 h.
        const jeViertel = new Map();
        let ols = false;
        for (const h of (serie?.intervals || [])) {
          // OpenADR liefert statt des Saldos die beiden Abnahmequoten (OLS).
          const mitOls = h?.olsEinspeisung != null || h?.olsBezug != null;
          if (!h?.timestamp || (h.saldoKwh == null && !mitOls)) continue;
          const t = new Date(h.timestamp).getTime();
          if (isNaN(t)) continue;
          if (mitOls) {
            // Nach Haralds Profil ist je Viertelstunde eine der beiden 1:
            // braucht die Gemeinschaft Strom, nimmt sie alles auf (Einspeise-
            // OLS 1) und liefert nur einen Teil des Bezugs — und umgekehrt.
            // Die Differenz ist damit dieselbe Aussage wie der Saldo:
            // positiv Bedarf, negativ Überschuss, in Prozent. Fehlt eine
            // Richtung, gilt sie als 1 (die andere bestimmt die Lage).
            ols = true;
            const ein = h.olsEinspeisung != null ? Number(h.olsEinspeisung) : 1;
            const bez = h.olsBezug != null ? Number(h.olsBezug) : 1;
            const signal = (ein - bez) * 100;
            jeViertel.set(Math.floor(t / 900000), {
              v: Math.abs(signal), ueber: signal < 0,
              ein: h.olsEinspeisung != null ? ein : null,
              bez: h.olsBezug != null ? bez : null,
            });
            continue;
          }
          const saldo = Number(h.saldoKwh);
          // Betrag zeichnen, Vorzeichen merken: positiv ist Bedarf,
          // negativ Überschuss (siehe peakshare.py).
          jeViertel.set(Math.floor(t / 900000), {
            v: Math.abs(saldo),
            ueber: saldo < 0,
          });
        }
        // Punkte im dargestellten Zeitraum — je Viertelstunde, nicht je
        // Slot: die Kurve reicht damit auch in den Rückblick hinein.
        const punkte = [];
        for (const [viertel, eintrag] of jeViertel) {
          const t = viertel * 900000;
          if (t >= t0 - 900000 && t <= t1) {
            punkte.push({ t, v: eintrag.v, ueber: eintrag.ueber });
          }
        }
        punkte.sort((a, b) => a.t - b.t);
        return { name: serie?.name || `Gemeinschaft ${i + 1}`,
                 farbe: eegFarben[i % eegFarben.length],
                 punkte, jeViertel, ols };
      }).filter(s => s.punkte.some(p => p.v > 0));
    }
    // Gemeinsame Skala über beide Kurven — zwei Gemeinschaften sind nur
    // vergleichbar, wenn sie dieselbe Achse benutzen. Nach oben und unten
    // wird aber GETRENNT skaliert: die Nulllinie liegt durch das
    // Leistungsfeld fest, und der Überschuss einer PV-starken Gemeinschaft
    // ist ein Vielfaches ihres Bedarfs (gemessen 321 gegen 45 kWh). Auf
    // einer gemeinsamen Skala bliebe vom Bedarf ein Strich von wenigen
    // Pixeln — und der Bedarf ist die Größe, um die es geht. Die
    // Achsenbeschriftung nennt beide Enden, damit der Maßstabswechsel
    // sichtbar ist.
    // Liegt diese Kurve im Bild? Siehe _schedSerienAus im Konstruktor.
    // Nicht „an“: der Segmentumschalter weiter unten führt schon ein eigenes
    // `an` und würde diesen Helfer in seinem Block verschatten.
    const imBild = (key) => !this._schedSerienAus.has(key);
    // Kennung einer Gemeinschaft aus ihrem NAMEN, nicht aus dem Index:
    // eegSerien wirft Serien ohne Werte heraus, damit verschiebt sich der
    // Index, sobald eine Gemeinschaft eine Weile nichts liefert — und der
    // gespeicherte Schalter träfe plötzlich die andere. Das Komma entfällt
    // bei der Bereinigung, es trennt die Kennungen im localStorage.
    const eegKey = (name) =>
      "eeg_" + String(name || "").replace(/[^A-Za-z0-9]+/g, "_").slice(0, 32);
    // Ausgeblendete Gemeinschaften fallen hier heraus und damit aus Kurve,
    // Fläche UND Achsenmessung — anders als bei den kW-Kurven, denn diese
    // Achse gehört allein ihnen. Die Legende baut weiter auf eegSerien auf,
    // sonst verschwände mit der Kurve der Knopf, der sie zurückholt.
    const sichtbareSerien = eegSerien.filter(serie => imBild(eegKey(serie.name)));
    const eegMaxBedarf = Math.max(
      0, ...sichtbareSerien.flatMap(s => s.punkte.filter(p => !p.ueber).map(p => p.v)));
    const eegMaxUeber = Math.max(
      0, ...sichtbareSerien.flatMap(s => s.punkte.filter(p => p.ueber).map(p => p.v)));
    const hasEeg = eegMaxBedarf > 0 || eegMaxUeber > 0;

    // Schriftgrößen sind jetzt echte Pixel. Am Desktop etwas größer, weil
    // die alte viewBox dort nach oben skalierte und der Eindruck bleibt.
    const fsAchse = schmal ? 10 : 12;
    const fsKlein = schmal ? 10 : 11;
    const padL = schmal ? 30 : 44, padT = 14;
    // Einspeisepreis bei Quelle „Spotpreis": als Linie IM Leistungsfeld mit
    // eigener rechter ct-Achse — spart das separate Feld (Nutzerwunsch).
    // Sind EEG-Kurven sichtbar, gehört die rechte Achse dem Preis; deren
    // Salden stehen weiter exakt im Tooltip. Sonst bleibt das schmale Band.
    const preise = slots.map(sl => sl.feedin_price).filter(v => v != null);
    const pMin = preise.length ? Math.min(...preise) : 0;
    const pMax = preise.length ? Math.max(...preise) : 0;
    // Drei Größen, nicht eine. Ob es überhaupt einen Preisverlauf gibt
    // (steuert den Legendenknopf), und in welcher der beiden Darstellungen er
    // gerade liegt: als Linie im Leistungsfeld mit eigener ct-Achse, oder als
    // schmales Band darunter. Die Quelle entscheidet über die Form, der
    // Legendenknopf über beide — sonst tauscht ein Klick auf „Einspeisepreis“
    // nur die Darstellung, statt den Verlauf aus dem Bild zu nehmen (der Fall
    // wurde beim Durchschalten aller Kennungen sichtbar).
    // Ausgeblendet fällt die rechte Achse an die EEG-Kurven zurück, denen
    // sie sonst der Preis wegnimmt.
    const preisVorhanden = preise.length > 0 && pMax - pMin > 0.0005;
    const preisAusSpot = (this._config?.schedule_feedin_source || "manual") === "spot";
    const preisImFeld = preisVorhanden && preisAusSpot && imBild("preis");
    const preisAlsBand = preisVorhanden && !preisAusSpot && imBild("preis");
    const padR = (hasEeg || preisImFeld) ? (schmal ? 34 : 46) : (schmal ? 8 : 16);
    const plotW = W - padL - padR;
    const plotH = schmal ? 150 : 200;        // Leistungsfeld
    const socTop = padT + plotH + 34;        // Luecke fuer Preisband und Ladestand-Beschriftung
    const socH = schmal ? 52 : 70;           // Ladestandsfeld
    const socBottom = socTop + socH;
    const H = socBottom + (schmal ? 32 : 35); // Zeitachse + Datumszeile

    // Die Leistungsachse ist absichtlich unsymmetrisch: unter der Nulllinie
    // steht nur, was wirklich negativ wird (Netzbezug, Laden), und das ist
    // meist deutlich weniger als die Einspeisespitzen darüber. Die gewonnene
    // Höhe geht an den positiven Bereich — und an den Gemeinschaftsbedarf,
    // der auf der Nulllinie aufsetzt statt am unteren Rand.
    let maxPos = 0.5, maxNeg = 0.5;
    const messen = (v) => {
      if (v == null || !isFinite(v)) return;
      if (v > maxPos) maxPos = v;
      if (-v > maxNeg) maxNeg = -v;
    };
    slots.forEach((s, i) => {
      for (const key of ["PV", "consumption", "grid_p"]) messen(s[key] ?? 0);
      messen(slotBat[i] ?? 0);
      if (hatHeizstab) messen(s.heizstab ?? 0);
      if (hatNetzladung) messen(s.netzladung ?? 0);
    });
    // Der Ist-Verlauf gehört auf dieselbe Achse — sonst wird er abgeschnitten.
    for (const r of rows) {
      for (const key of ["pv", "cons", "bat", "grid", "planBat", "planGrid"]) messen(r[key]);
    }
    // Die Referenz „ohne Optimierung" auch: beide Diagramme teilen die
    // Skala, sonst zeigten sie gleiche Kurven in verschiedenem Maßstab.
    for (const s of refSlots) {
      messen(s.grid_p ?? 0);
      messen(s.battery_p == null ? null : -s.battery_p);
    }
    const halbeKw = (v) => Math.ceil(v * 1.05 * 2) / 2;   // auf halbe kW aufrunden
    maxPos = halbeKw(maxPos);
    maxNeg = halbeKw(maxNeg);
    // Der negative Teil bekommt höchstens die Hälfte der Fläche, damit ein
    // einzelner Bezugsausschlag das Diagramm nicht kippt.
    const negAnteil = Math.min(0.5, maxNeg / (maxPos + maxNeg));
    const zeroY = padT + plotH * (1 - negAnteil);

    const x = (t) => padL + (plotW * (t - vt0)) / vspan;
    const xw = (ms) => (plotW * ms) / vspan;
    // Für die Gesten: wie Zeit und SVG-Einheiten zusammenhängen.
    this._schedGeo = { t0, t1, vt0, vspan, padL, plotW, W, zoomMin };
    const y = (kw) => kw >= 0
      ? zeroY - (kw / maxPos) * (zeroY - padT)
      : zeroY + (-kw / maxNeg) * (padT + plotH - zeroY);

    const path = (key) => {
      let out = "";
      slots.forEach((s, i) => {
        const v = s[key];
        if (v == null) return;
        out += `${out ? "L" : "M"}${x(slotT[i]).toFixed(1)},${y(v).toFixed(1)}`;
      });
      return out;
    };

    // Ist-Verlauf: dieselbe Farbe wie der Plan, aber dünn und halbtransparent.
    // Lücken im Recorder (Neustart, Sensorausfall) brechen die Linie, statt
    // quer durch das Diagramm zu ziehen.
    const histPath = (key, yFn) => {
      let out = "", vorher = null;
      for (const r of rows) {
        const v = r[key];
        if (v == null) { vorher = null; continue; }
        const cmd = (out && vorher != null && r.t - vorher <= resMs * 2.5) ? "L" : "M";
        out += `${cmd}${x(r.t).toFixed(1)},${yFn(v).toFixed(1)}`;
        vorher = r.t;
      }
      return out;
    };

    // Batterie als Balken um die Nulllinie: positiv = laden.
    // Ein Slot ist bei 48 h auf ~300 px nur 1,3 px breit — als Balken eine
    // Haarlinie. Deshalb werden so viele Slots zu einem Balken gebündelt,
    // dass er gut 4 px misst; die Kurven bleiben in voller Auflösung.
    const slotPx = xw(resMs);
    const bucket = Math.max(1, Math.ceil(4.5 / Math.max(0.1, slotPx)));
    const bucketMs = bucket * resMs;
    const mittel = (werte) => {
      const gute = werte.filter(v => v != null && isFinite(v));
      return gute.length ? gute.reduce((a, b) => a + b, 0) / gute.length : null;
    };
    const barW = Math.max(1, xw(bucketMs) - 0.6);
    const balken = (t, v, deckkraft) => {
      if (v == null || Math.abs(v) < 0.001) return "";
      // Das Vorzeichen entscheidet, welcher Legendenknopf diesen Balken
      // besitzt — gilt für den gültigen Plan wie für den Rückblick.
      if (!imBild(v > 0 ? "bat_laden" : "bat_entladen")) return "";
      const yTop = v > 0 ? y(v) : y(0);
      const h = Math.abs(y(v) - y(0));
      const colour = v > 0 ? "#1e88e5" : "#ef6c00";   // laden / entladen
      return `<rect x="${(x(t) - barW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0.6, h).toFixed(1)}" fill="${colour}" fill-opacity="${deckkraft}"/>`;
    };
    let bars = "";
    for (let i = 0; i < slots.length; i += bucket) {
      const v = mittel(slotBat.slice(i, i + bucket));
      bars += balken(slotT[i] + (bucketMs - resMs) / 2, v ?? 0, "0.55");
    }
    // Was im Rückblick geplant WAR — aus dem Recorder, blasser als der
    // gültige Plan. Nur links vom ersten Slot, sonst liegen zwei Balken
    // desselben Zeitraums übereinander.
    let histBars = "";
    if (bucket === 1) {
      for (const r of rows) {
        if (r.t >= slotT[0]) continue;
        histBars += balken(r.t, r.planBat, "0.26");
      }
    } else {
      // Gleiche Bündelung wie beim gültigen Plan, sonst überlagern sich im
      // Rückblick viele Haarlinien zu einem dunklen Streifen.
      const gruppen = new Map();
      for (const r of rows) {
        if (r.t >= slotT[0] || r.planBat == null) continue;
        const k = Math.floor(r.t / bucketMs);
        const g = gruppen.get(k) || [];
        g.push(r.planBat);
        gruppen.set(k, g);
      }
      for (const [k, werte] of gruppen) {
        histBars += balken(k * bucketMs + bucketMs / 2, mittel(werte) ?? 0, "0.26");
      }
    }

    // PV als Flaeche
    let pvArea = `M${x(slotT[0]).toFixed(1)},${y(0).toFixed(1)}`;
    slots.forEach((s, i) => { pvArea += `L${x(slotT[i]).toFixed(1)},${y(s.PV ?? 0).toFixed(1)}`; });
    pvArea += `L${x(slotT[slots.length - 1]).toFixed(1)},${y(0).toFixed(1)}Z`;

    // EEG-Bedarf: Fläche + Linie auf eigener Skala (0 unten, Maximum oben).
    // Zusammenhängende Läufe getrennt zeichnen, damit fehlende Stunden nicht
    // überbrückt werden.
    // Je Serie ein Satz Pfade — Fläche nur für die erste, sonst überdecken
    // sich zwei Flächen zu Matsch; die zweite bleibt eine Linie.
    const eegPfade = [];
    let eegAxis = "";
    // Bedarf nach oben, Überschuss nach unten — jeweils auf den Platz, den
    // das Leistungsfeld auf dieser Seite der Nulllinie hergibt.
    const eegUnten = padT + plotH;
    const yEeg = (p) => (p.ueber
      ? zeroY + (p.v / (eegMaxUeber * 1.05 || 1)) * (eegUnten - zeroY)
      : zeroY - (p.v / (eegMaxBedarf * 1.05 || 1)) * (zeroY - padT));
    if (hasEeg) {
      sichtbareSerien.forEach((serie, idx) => {
        // Getrennt wird nur an Lücken, sonst überbrückt die Linie fehlende
        // Intervalle. Ein Vorzeichenwechsel braucht keine Trennung mehr: die
        // Kurve läuft durch die Nulllinie, und die Fläche hat dort ohnehin
        // ihre Basis — sie kippt von selbst auf die andere Seite.
        const laeufe = [];
        let lauf = [];
        for (const p of serie.punkte) {
          const vorher = lauf[lauf.length - 1];
          if (vorher && p.t - vorher.t > 900000 * 1.5) {
            laeufe.push(lauf);
            lauf = [];
          }
          lauf.push(p);
        }
        if (lauf.length) laeufe.push(lauf);
        let area = "", line = "";
        for (const l of laeufe) {
          let linie = "";
          l.forEach(p => {
            linie += `${linie ? "L" : "M"}${x(p.t).toFixed(1)},${yEeg(p).toFixed(1)}`;
          });
          line += linie;
          area += `M${x(l[0].t).toFixed(1)},${zeroY.toFixed(1)}`
            + l.map(p => `L${x(p.t).toFixed(1)},${yEeg(p).toFixed(1)}`).join("")
            + `L${x(l[l.length - 1].t).toFixed(1)},${zeroY.toFixed(1)}Z`;
        }
        eegPfade.push({ farbe: serie.farbe, mitFlaeche: idx === 0, area, line });
      });
      // Die Achse gehört zur Skala, nicht zu einer Kurve — bei zwei Serien
      // in neutralem Grau, sonst behauptet sie eine Zugehörigkeit.
      const achsFarbe = sichtbareSerien.length > 1
        ? "var(--secondary-text-color,#727272)" : sichtbareSerien[0].farbe;
      // Oben der Bedarf, unten der Überschuss — jede Seite mit ihrem
      // eigenen Endwert, weil getrennt skaliert wird.
      const marken = [];
      if (eegMaxBedarf > 0) {
        marken.push({ v: eegMaxBedarf, ueber: false, text: fmtDe(eegMaxBedarf, eegMaxBedarf >= 100 ? 0 : 1) });
        marken.push({ v: eegMaxBedarf / 2, ueber: false, text: fmtDe(eegMaxBedarf / 2, eegMaxBedarf >= 100 ? 0 : 1) });
      }
      if (eegMaxUeber > 0) {
        marken.push({ v: eegMaxUeber / 2, ueber: true, text: "-" + fmtDe(eegMaxUeber / 2, eegMaxUeber >= 100 ? 0 : 1) });
        marken.push({ v: eegMaxUeber, ueber: true, text: "-" + fmtDe(eegMaxUeber, eegMaxUeber >= 100 ? 0 : 1) });
      }
      marken.forEach(m => {
        eegAxis += `<text x="${(W - padR + 4).toFixed(1)}" y="${(yEeg(m) + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsAchse}" fill="${achsFarbe}">${m.text}</text>`;
      });
      // Einheit direkt an die Nulllinie, wo auf beiden Seiten Platz ist.
      const eegEinheit = sichtbareSerien.every(serie => serie.ols) ? "%" : "kWh";
      eegAxis += `<text x="${(W - padR + 4).toFixed(1)}" y="${(zeroY + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsKlein}" fill="${achsFarbe}">${eegEinheit}</text>`;
    }

    // Raster und Achsen
    let grid = "";
    for (const kw of [maxPos, maxPos / 2, 0, -maxNeg / 2, -maxNeg]) {
      const yy = y(kw);
      const strong = kw === 0;
      grid += `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${W - padR}" y2="${yy.toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="${strong ? 1.4 : 0.7}"/>`;
      grid += `<text x="${padL - 5}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${fmtDe(kw, 1)}</text>`;
    }

    // Stundenmarken — die Linien laufen durch BEIDE Felder, die Uhrzeit steht
    // einmal unten. Das bindet die Felder optisch zusammen. Der Abstand
    // richtet sich nach der Breite: mit Rückblick wird die Achse länger, alle
    // 6 h wäre dann Beschriftungssalat.
    // Gezoomt dürfen die Marken dichter stehen, bis hinunter zur Stunde.
    const stepH = zoom
      ? ([1, 2, 3, 6].find(h => xw(h * 3600000) >= 55) || 12)
      : (xw(6 * 3600000) >= 55 ? 6 : 12);
    let xLabels = "";
    const marke = new Date(vt0);
    marke.setMinutes(0, 0, 0);
    while (marke.getHours() % stepH !== 0 || marke.getTime() < vt0) {
      marke.setHours(marke.getHours() + 1);
    }
    for (let dt = marke; dt.getTime() <= vt0 + vspan; dt.setHours(dt.getHours() + stepH)) {
      const px = x(dt.getTime()).toFixed(1);
      const mitternacht = dt.getHours() === 0;
      xLabels += `<line x1="${px}" y1="${padT}" x2="${px}" y2="${socBottom.toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="${mitternacht ? 1 : 0.7}" stroke-dasharray="2 3"/>`;
      xLabels += `<text x="${px}" y="${(socBottom + 14).toFixed(1)}" text-anchor="middle" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${String(dt.getHours()).padStart(2, "0")}:00</text>`;
      if (mitternacht) {
        // Am Handy nur Tag und Monat — der Wochentag davor macht die Marke
        // ~70 px breit und sie stoesst an die Nachbarmarke.
        const datum = schmal
          ? dt.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })
          : dt.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
        xLabels += `<text x="${px}" y="${(socBottom + 27).toFixed(1)}" text-anchor="middle" font-size="${fsKlein}" fill="var(--secondary-text-color,#727272)">${datum}</text>`;
      }
    }

    // Trennlinie „jetzt" — links davon Messwerte, rechts der Plan.
    let jetztLinie = "";
    if (hist && nowMs > Math.max(t0, vt0) && nowMs < Math.min(t1, vt0 + vspan)) {
      const px = x(nowMs).toFixed(1);
      jetztLinie = `<line x1="${px}" y1="${padT}" x2="${px}" y2="${socBottom.toFixed(1)}" stroke="var(--primary-text-color,#212121)" stroke-opacity="0.5" stroke-width="1.2"/>`
        + `<text x="${(Number(px) - 4).toFixed(1)}" y="${(padT + 9).toFixed(1)}" text-anchor="end" font-size="${fsKlein}" fill="var(--primary-text-color,#212121)" fill-opacity="0.65">jetzt</text>`;
    }

    // Einspeisepreis. Bei Quelle „Spotpreis" als Linie IM Leistungsfeld mit
    // eigener rechter ct-Achse (Nutzerwunsch: kein zweites Feld) — die
    // Achsentexte tragen die Linienfarbe, damit klar ist, wozu sie gehören.
    // Sonst als schmales Band in der Lücke (dunkel = teuer, hell = billig).
    let preisBand = "";
    let preisFeld = "";
    let preisLinie = "";
    if (preisImFeld) {
      // Eigene Spanne über die volle Feldhöhe, unabhängig von der
      // kW-Nulllinie; bei negativen Börsenpreisen eine gestrichelte
      // Preis-Nulllinie, denn genau dort kippt Einspeisen in Abregeln.
      const yPreis = (v) =>
        padT + 4 + (plotH - 8) * (1 - (v - pMin) / (pMax - pMin));
      const preisMarken = [pMax, (pMax + pMin) / 2, pMin];
      preisMarken.forEach((wert, i) => {
        preisFeld += `<text x="${(W - padR + 4).toFixed(1)}" y="${(yPreis(wert) + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsAchse}" fill="#d81b60">${fmtDe(wert * 100, 1)}${i === 0 ? " ct" : ""}</text>`;
      });
      if (pMin < 0 && pMax > 0) {
        preisFeld += `<line x1="${padL}" y1="${yPreis(0).toFixed(1)}" x2="${W - padR}" y2="${yPreis(0).toFixed(1)}" stroke="#d81b60" stroke-width="1" stroke-dasharray="4 3" stroke-opacity="0.4"/>`;
        preisFeld += `<text x="${(W - padR + 4).toFixed(1)}" y="${(yPreis(0) + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsAchse}" fill="#d81b60">0</text>`;
      }
      let preisPfad = "";
      slots.forEach((s, i) => {
        if (s.feedin_price == null) return;
        preisPfad += `${preisPfad ? "L" : "M"}${x(slotT[i]).toFixed(1)},${yPreis(s.feedin_price).toFixed(1)}`;
      });
      preisLinie = `<path d="${preisPfad}" fill="none" stroke="#d81b60" stroke-width="1.8"/>`;
    } else if (preisAlsBand) {
      const bandY = padT + plotH + 4;
      const bandH = schmal ? 6 : 7;
      for (let i = 0; i < slots.length; i += bucket) {
        const v = mittel(slots.slice(i, i + bucket).map(sl => sl.feedin_price));
        if (v == null) continue;
        const anteil = (v - pMin) / (pMax - pMin);
        preisBand += `<rect x="${(x(slotT[i] + (bucketMs - resMs) / 2) - barW / 2).toFixed(1)}" y="${bandY}"`
          + ` width="${barW.toFixed(1)}" height="${bandH}" fill="#43a047"`
          + ` fill-opacity="${(0.12 + 0.73 * anteil).toFixed(2)}"/>`;
      }
    }

    // Ladestandsfeld darunter — eigene Skala 0..100 %
    const ys = (pct) => socTop + socH * (1 - Math.max(0, Math.min(100, pct)) / 100);
    let socPath = "";
    slots.forEach((s, i) => {
      if (s.soc == null) return;
      socPath += `${socPath ? "L" : "M"}${x(slotT[i]).toFixed(1)},${ys(s.soc).toFixed(1)}`;
    });
    const socIstPath = hist ? histPath("soc", ys) : "";
    let tempPath = "";
    if (hatPufferTemp && imBild("temp")) {
      slots.forEach((s, i) => {
        if (s.puffer_temp_c == null) return;
        tempPath += `${tempPath ? "L" : "M"}${x(slotT[i]).toFixed(1)},${ys(s.puffer_temp_c).toFixed(1)}`;
      });
    }
    const tempIstPath = (hatPufferTemp && imBild("temp") && hist) ? histPath("heiztemp", ys) : "";
    // Gemessener Verlauf. Jede Linie trägt die Kennung IHRER Plankurve: ein
    // Legendenknopf schaltet Plan und Messung gemeinsam, denn sie zu
    // vergleichen ist der Zweck des Rückblicks — getrennte Knöpfe wären
    // doppelt so viele für nichts. Die gemessene Batterieleistung ist eine
    // Linie durch beide Richtungen; sie bleibt, solange eine davon im Bild
    // ist.
    const histLinien = !hist ? "" : [
      imBild("grid") ? `<path d="${histPath("planGrid", y)}" fill="none" stroke="#43a047" stroke-width="1.6" stroke-opacity="0.75"/>` : "",
      imBild("pv") ? `<path d="${histPath("pv", y)}" fill="none" stroke="#fbc02d" stroke-width="1.1" stroke-opacity="0.55"/>` : "",
      imBild("cons") ? `<path d="${histPath("cons", y)}" fill="none" stroke="#616161" stroke-width="1.1" stroke-opacity="0.5" stroke-dasharray="3 2"/>` : "",
      imBild("grid") ? `<path d="${histPath("grid", y)}" fill="none" stroke="#43a047" stroke-width="1.2" stroke-opacity="0.55"/>` : "",
      (imBild("bat_laden") || imBild("bat_entladen")) ? `<path d="${histPath("bat", y)}" fill="none" stroke="#1e88e5" stroke-width="1.2" stroke-opacity="0.55"/>` : "",
    ].join("");
    // Mit Spitzenkappung rechnet der Plan mit Mindest-Ladestand + Reserve;
    // als rote Linie steht der eingestellte Mindestwert, die Reserve kommt
    // darüber als eigene Kurve (sie fällt über die Nacht).
    const minSoc = Number(d.min_soc_einstellung_pct ?? d.min_soc_basis_pct ?? d.min_soc_pct ?? 0);
    // Kopfzeile des Ladestandsfeldes. Am Handy steht der Mindestwert hier mit
    // drin — als Beschriftung im Bild lag er quer ueber der Kurve.
    const socTitel = (hist ? "Ladestand (%) — Plan und Ist" : "Geplanter Ladestand (%)")
      + (schmal && minSoc > 0 ? ` \u00b7 min. ${fmtDe(minSoc, 0)} %` : "")
      + (hatPufferTemp
        ? (schmal ? " \u00b7 Puffer \u00b0C" : " \u00b7 Puffertemperatur (\u00b0C, Prognose ohne Zapfung)")
        : "");
    // Titel getrennt vom Raster: das Vergleichsdiagramm „ohne Optimierung"
    // nutzt dasselbe Raster, braucht aber eine eigene Überschrift.
    const socTitelText = (text) =>
      `<text x="${padL}" y="${(socTop - 10).toFixed(1)}" font-size="${fsKlein}" fill="var(--secondary-text-color,#727272)">${text}</text>`;
    let socGrid = "";   // Raster ohne Titel — beide Diagramme nutzen es
    // Mindest-Ladestand als Untergrenze sichtbar machen
    if (minSoc > 0) {
      socGrid += `<line x1="${padL}" y1="${ys(minSoc).toFixed(1)}" x2="${W - padR}" y2="${ys(minSoc).toFixed(1)}" stroke="#e53935" stroke-width="1" stroke-dasharray="4 3" stroke-opacity="0.8"/>`;
      if (!schmal) {
        socGrid += `<text x="${(W - padR - 2).toFixed(1)}" y="${(ys(minSoc) - 4).toFixed(1)}" text-anchor="end" font-size="${fsKlein}" fill="#e53935">Mindest-Ladestand ${fmtDe(minSoc, 0)} %</text>`;
      }
    }
    // Spitzenreserve (spitzenreserve.py): Mindest-Ladestand + Reserve je
    // Viertelstunde, als Stufenlinie. Unter ihr deckt die Batterie nur noch,
    // was über der Grenze der Spitzenkappung liegt.
    const reserveKurve = Array.isArray(d.spitzenreserve?.kurve) ? d.spitzenreserve.kurve : [];
    if (reserveKurve.length && reserveKurve.some(([, pct]) => Number(pct) > 0)) {
      // Nur der sichtbare Ausschnitt: socGrid liegt außerhalb des Clip-Pfads,
      // beim Zoomen liefe die Linie sonst über die Achsenbeschriftung.
      const viertel = 15 * 60 * 1000;
      const von = Math.max(slotT[0], vt0);
      const bis = Math.min(slotT[slotT.length - 1] + viertel, vt0 + vspan);
      let pfad = "";
      let hoechstY = null;
      reserveKurve.forEach(([iso, pct]) => {
        const t = new Date(iso).getTime();
        if (!Number.isFinite(t)) return;
        const a = Math.max(t, von);
        const e = Math.min(t + viertel, bis);
        if (e <= a) return;
        const yy = ys(Math.min(100, minSoc + Number(pct || 0)));
        if (hoechstY == null || yy < hoechstY) hoechstY = yy;
        pfad += `${pfad ? "L" : "M"}${x(a).toFixed(1)},${yy.toFixed(1)}L${x(e).toFixed(1)},${yy.toFixed(1)}`;
      });
      if (pfad) {
        socGrid += `<path d="${pfad}" fill="none" stroke="#fb8c00" stroke-width="1.2" stroke-dasharray="2 2" stroke-opacity="0.9"/>`;
        if (!schmal && hoechstY != null) {
          socGrid += `<text x="${(padL + 4).toFixed(1)}" y="${(hoechstY - 4).toFixed(1)}" font-size="${fsKlein}" fill="#fb8c00">Spitzenreserve</text>`;
        }
      }
    }
    // Maximaltemperatur des Puffers als Obergrenze der Temperaturkurve —
    // links beschriftet, der Mindest-Ladestand steht rechts.
    if (hatPufferTemp && pufferMaxC > 0 && pufferMaxC <= 100) {
      socGrid += `<line x1="${padL}" y1="${ys(pufferMaxC).toFixed(1)}" x2="${W - padR}" y2="${ys(pufferMaxC).toFixed(1)}" stroke="#8e24aa" stroke-width="1" stroke-dasharray="4 3" stroke-opacity="0.7"/>`;
      if (!schmal) {
        socGrid += `<text x="${padL + 4}" y="${(ys(pufferMaxC) - 4).toFixed(1)}" font-size="${fsKlein}" fill="#8e24aa">Maximaltemperatur ${fmtDe(pufferMaxC, 0)} \u00b0C</text>`;
      }
    }
    // Ladeziel: ein kleiner offener Kreis je Tag am Ende der PV-Zeit, auf der
    // H\u00f6he des Ziels. Bleibt die Kurve darunter, gab die Sonne nicht mehr
    // her \u2014 das steht im Tooltip des Kreises.
    const ladeziel = d.ladeziel;
    if (ladeziel && Array.isArray(ladeziel.termine)) {
      for (const termin of ladeziel.termine) {
        const tz = Date.parse(termin.t);
        if (!Number.isFinite(tz)) continue;
        const cx = x(tz);
        if (cx < padL || cx > W - padR) continue;
        const dt = new Date(tz);
        const hhmm = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
        const knapp = Number(termin.geplant_pct) < Number(ladeziel.ziel_pct) - 0.5;
        // Am Planungsrand (kurz vor dem Ende der 48 Stunden) ist das Ziel
        // abgesenkt \u2014 dort liegt es nicht an der Sonne.
        const rand = termin.abgesenkt === "planungsrand";
        socGrid += `<circle cx="${cx.toFixed(1)}" cy="${ys(ladeziel.ziel_pct).toFixed(1)}" r="3.5" fill="none" stroke="#1e88e5" stroke-width="1.2" stroke-opacity="0.8">`
          + `<title>Ladeziel ${fmtDe(ladeziel.ziel_pct, 0)} % um ${hhmm}`
          + (knapp && rand
            ? ` \u2014 am Ende des Planungszeitraums auf ${fmtDe(termin.gefordert_pct, 0)} % abgesenkt, jeder neue Plan r\u00fcckt das nach hinten`
            : knapp ? ` \u2014 geplant ${fmtDe(termin.geplant_pct, 0)} %, mehr gibt die Sonne nicht her` : "")
          + `</title></circle>`;
      }
    }
    // Mindestladung am Abend: eine kleine Raute je Termin auf der H\u00f6he des
    // Schwellwerts, violett wie die Netzladung, die sie notfalls ausl\u00f6st.
    const abend = d.netzladen_abend;
    if (abend && Array.isArray(abend.termine)) {
      for (const termin of abend.termine) {
        const tz = Date.parse(termin.t);
        if (!Number.isFinite(tz)) continue;
        const cx = x(tz);
        if (cx < padL || cx > W - padR) continue;
        const dt = new Date(tz);
        const hhmm = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
        const cy = ys(abend.ziel_pct);
        const r = 3.5;
        const rand = termin.abgesenkt === "planungsrand";
        socGrid += `<path d="M${cx.toFixed(1)},${(cy - r).toFixed(1)} L${(cx + r).toFixed(1)},${cy.toFixed(1)} L${cx.toFixed(1)},${(cy + r).toFixed(1)} L${(cx - r).toFixed(1)},${cy.toFixed(1)} Z" fill="none" stroke="#6a1b9a" stroke-width="1.2" stroke-opacity="0.8">`
          + `<title>Mindestladung ${fmtDe(abend.ziel_pct, 0)} % um ${hhmm}`
          + (rand ? ` \u2014 am Ende des Planungszeitraums auf ${fmtDe(termin.gefordert_pct, 0)} % abgesenkt` : "")
          + `</title></path>`;
      }
    }
    [0, 50, 100].forEach(pct => {
      socGrid += `<line x1="${padL}" y1="${ys(pct).toFixed(1)}" x2="${W - padR}" y2="${ys(pct).toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="0.7"/>`;
      socGrid += `<text x="${padL - 5}" y="${(ys(pct) + 3.5).toFixed(1)}" text-anchor="end" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${pct}</text>`;
    });

    // Unsichtbare Hover-Streifen, einer je Zeitpunkt des Rasters — sie
    // liefern die Werte für den Tooltip und liegen über den Pfaden, damit sie
    // überall im Diagramm greifen. Vergangenheit und Plan teilen dasselbe
    // Raster, deshalb eine gemeinsame Spaltenliste.
    const spalten = new Map();
    for (const r of rows) spalten.set(r.t, { t: r.t, ist: r, plan: null });
    slots.forEach((s, i) => {
      const t = slotT[i];
      const sp = spalten.get(t) || { t, ist: null, plan: null };
      sp.plan = s;
      sp.planBatKw = slotBat[i];
      spalten.set(t, sp);
    });
    // Trefferspalten: eine Spalte je Slot waere bei 48 h auf 300 px 1,3 px
    // breit — mit dem Finger nicht zu treffen. Mehrere Slots teilen sich
    // deshalb eine Spalte von mindestens 7 px; gezeigt wird der Slot aus
    // deren Mitte, und das Fadenkreuz sitzt auf dessen Zeitpunkt.
    const spaltenListe = [...spalten.values()].sort((a, b) => a.t - b.t);
    const hitBucket = Math.max(1, Math.ceil(7 / Math.max(0.1, xw(resMs))));
    const hitW = Math.max(2, xw(resMs) * hitBucket);
    let hits = "";
    for (let hi = 0; hi < spaltenListe.length; hi += hitBucket) {
      const gruppe = spaltenListe.slice(hi, hi + hitBucket);
      const sp = gruppe[Math.floor((gruppe.length - 1) / 2)];
      const spaltenLinks = x(gruppe[0].t) - xw(resMs) / 2;
      // Gezoomt: nur Spalten im Ausschnitt, an dessen Rändern beschnitten.
      const hitL = Math.max(padL, spaltenLinks);
      const hitR = Math.min(W - padR, spaltenLinks + hitW);
      if (hitR - hitL < 0.5) continue;
      const dt = new Date(sp.t);
      const hhmm = `${String(dt.getHours()).padStart(2, "0")}:${String(dt.getMinutes()).padStart(2, "0")}`;
      const tag = dt.toLocaleDateString("de-DE", { weekday: "short" });
      const p = sp.plan, ist = sp.ist;
      const kw = (v) => (v == null ? "---" : fmtDe(v, 2));
      const pct = (v) => (v == null ? "---" : fmtDe(v, 0));
      // Geplant: der gültige Slot, wenn es einen gibt — sonst der Wert, den
      // die Fahrplan-Sensoren damals gemeldet haben.
      const pBat = p ? sp.planBatKw : (ist ? ist.planBat : null);
      const pGrid = p ? p.grid_p : (ist ? ist.planGrid : null);
      const socY = ist?.soc != null ? ys(ist.soc) : (p?.soc != null ? ys(p.soc) : null);
      const preisSlot = p && p.feedin_price != null ? p.feedin_price : null;
      // Saldo aller sichtbaren Gemeinschaften zu dieser Viertelstunde — als
      // JSON, weil die Zahl der Serien nicht feststeht.
      // Bewusst eegSerien, nicht sichtbareSerien: Ausblenden räumt das Bild
      // auf, es soll die Zahl nicht unerreichbar machen. Im Tooltip
      // überlagert sich nichts — dort stehen alle Werte des Slots.
      const eegHier = eegSerien
        .map(serie => {
          const e = serie.jeViertel.get(Math.floor(sp.t / 900000));
          if (e == null) return null;
          if (serie.ols) {
            // OpenADR: die beiden Quoten selbst, nicht die Differenz.
            const teile = [];
            if (e.ein != null) teile.push(`nimmt ${fmtDe(e.ein * 100, 0)} %`);
            if (e.bez != null) teile.push(`liefert ${fmtDe(e.bez * 100, 0)} %`);
            return { n: serie.name, f: serie.farbe, t: teile.join(", ") };
          }
          return { n: serie.name, f: serie.farbe,
                   v: fmtDe(e.v, e.v >= 100 ? 0 : 1), u: e.ueber ? 1 : 0 };
        })
        .filter(Boolean);
      hits += `<rect class="sched-hit" x="${hitL.toFixed(1)}" y="${padT}" width="${(hitR - hitL).toFixed(1)}" height="${(socBottom - padT).toFixed(1)}" fill="transparent"`
        + ` data-key="${sp.t}" data-cx="${x(sp.t).toFixed(1)}" data-socy="${socY == null ? "" : socY.toFixed(1)}"`
        + ` data-time="${tag} ${hhmm}"`
        + ` data-ppv="${kw(p ? p.PV : null)}" data-pcons="${kw(p ? p.consumption : null)}"`
        + ` data-pgrid="${kw(pGrid)}" data-pbat="${kw(pBat)}" data-psoc="${pct(p ? p.soc : null)}"`
        + (hatHeizstab ? ` data-pheiz="${kw(p ? p.heizstab : null)}"` : "")
        + (hatNetzladung ? ` data-pnetzl="${kw(p ? p.netzladung : null)}"` : "")
        + (hatPufferTemp ? ` data-ptemp="${p && p.puffer_temp_c != null ? fmtDe(p.puffer_temp_c, 1) : "---"}"` : "")
        + (ist
          ? ` data-past="1" data-ipv="${kw(ist.pv)}" data-icons="${kw(ist.cons)}"`
            + ` data-igrid="${kw(ist.grid)}" data-ibat="${kw(ist.bat)}" data-isoc="${pct(ist.soc)}"`
            + (hatPufferTemp ? ` data-itemp="${ist.heiztemp == null ? "---" : fmtDe(ist.heiztemp, 1)}"` : "")
          : "")
        + (eegHier.length === 0 ? "" : ` data-eegj="${this._escapeHtml(JSON.stringify(eegHier))}"`)
        + (preisSlot == null ? "" : ` data-preis="${fmtDe(preisSlot * 100, 2)}"`)
        // Warum der Plan hier lädt oder Ladung hält (schedule._gruende_eintragen).
        + (p && p.grund ? ` data-grund="${this._escapeHtml(p.grund)}"` : "")
        + `/>`;
    }

    // Kennzahl und Vergleichsdiagramm „ohne Optimierung" wohnen seit der
    // eigenen Karte „Optimierungsgewinn" in _renderGewinnKarte(). Die
    // Referenzwerte fließen hier oben trotzdem in die Achsenmessung ein,
    // damit beide Karten dieselbe kW-Skala zeigen.

    // --- Kopfzeile ------------------------------------------------------
    // Nur noch die Rechenzeit und der Knopf. Start, Slot-Anzahl, Start-SOC
    // und "berechnet" standen hier, ohne etwas zu erklaeren: der Start ist
    // per Definition jetzt, die Slot-Anzahl folgt aus Fenster und Auflösung,
    // der Ladestand steht im Diagramm darunter — und wann gerechnet wurde,
    // zeigt die Statuskarte oben bereits als "Plan HH:MM:SS".
    // Jeder Eintrag ist ein Schalter: Farbe, Beschriftung, Kennung. Die
    // Kennungen hängen an _schedSerienAus und müssen stabil bleiben — sie
    // stehen im localStorage des Nutzers.
    //
    // Gezeigt wird ein Knopf, sobald es die Kurve GEBEN könnte
    // (heizstabKonfiguriert, hatPufferTemp, preisVorhanden, eegSerien),
    // nicht erst wenn sie im Bild liegt: sonst verschwände mit der Kurve der
    // Knopf, der sie zurückholt.
    const legendEintraege = [
      ["#fbc02d", "PV (Prognose)", "pv"],
      ["#616161", "Verbrauch (Prognose)", "cons"],
      ["#43a047", "Netz geplant", "grid"],
      ...((hatHeizstab || heizstabKonfiguriert) ? [["#c62828", "Heizstab geplant", "heiz"]] : []),
      ...(hatNetzladung ? [["#6a1b9a", "Netzladung geplant", "netzl"]] : []),
      ...(hatPufferTemp ? [["#8e24aa", "Puffertemperatur (Prognose)", "temp"]] : []),
      // Farbe und Beschriftung nach Darstellung: die Börsenlinie ist rot mit
      // eigener Achse, das Band grün in der Lücke (dunkel = teuer).
      ...(preisVorhanden
        ? [[preisAusSpot ? "#d81b60" : "#43a047",
            preisAusSpot ? "Einspeisepreis (Börse)" : "Einspeisepreis (Band)",
            "preis"]]
        : []),
      ["#1e88e5", "Batterie laden", "bat_laden"],
      ["#ef6c00", "Batterie entladen", "bat_entladen"],
      // Ein Eintrag je Gemeinschaft: die Farbe sagt, WER gemeint ist. Was
      // die Richtung bedeutet, sagt die beschriftete Achse rechts. Der Name
      // ist im Quotenmodus freier Text aus der Konfiguration.
      ...eegSerien.map(serie =>
        [serie.farbe, this._escapeHtml(serie.name), eegKey(serie.name)]),
    ];
    // Ausgeblendet bleibt der Eintrag stehen, nur leer und durchgestrichen:
    // das Bild verliert die Kurve, die Legende behält den Weg zurück.
    const legend = legendEintraege.map(([c, label, key]) => {
      const sichtbar = imBild(key);
      return `<button type="button" class="sched-legend" data-action="sched-serie" data-serie="${key}"
          aria-pressed="${sichtbar ? "true" : "false"}"
          title="${sichtbar ? "Ausblenden" : "Einblenden"}"
          style="${sichtbar ? "" : "opacity:0.5"}">
         <span style="width:11px;height:11px;border-radius:2px;display:inline-block;flex-shrink:0;
                      background:${sichtbar ? c : "transparent"};box-shadow:inset 0 0 0 1.5px ${c}"></span>
         <span style="${sichtbar ? "" : "text-decoration:line-through"}">${label}</span>
       </button>`;
    }).join("")
    + (hist
      ? `<span style="display:inline-flex;align-items:center;gap:5px;margin-right:14px;font-size:12px;color:var(--secondary-text-color);white-space:nowrap">
           <span style="width:11px;height:0;border-top:2px solid var(--primary-text-color);opacity:0.45;display:inline-block;flex-shrink:0"></span>dünn und blass = gemessener Verlauf
         </span>`
      : "")
    + (this._schedSerienAus.size
      ? `<button type="button" class="sched-legend" data-action="sched-serien-alle"
           style="color:var(--primary-color)" title="Alle Kurven wieder einblenden">
           <ha-icon icon="mdi:eye-outline" style="--mdc-icon-size:15px"></ha-icon>alle zeigen
         </button>`
      : "");

    // --- Ansicht: Ausschnitt des Plans und Rückblick ---------------------
    // Zwei Darstellungen, je nach Platz. Am Handy Auswahlfelder: sie öffnen
    // den systemeigenen Picker, statt kleine Knöpfe zum Zielen anzubieten,
    // und ein 44-px-Tippziel muss dort sein. Am Desktop ist genau das zu
    // schwer — zwei hohe Selects mit Pfeilkästchen für je drei kurze Werte.
    // Dort deshalb ein Segmentumschalter: alle Werte sichtbar, ein Klick
    // statt zwei, und die aktive Wahl ist zu sehen, ohne sie zu lesen.
    let histHinweis = "";
    if (this._schedHistBusy) {
      histHinweis = `<span style="font-size:12px;color:var(--secondary-text-color)">Lade Verlauf…</span>`;
    } else if (this._schedHistError) {
      histHinweis = `<span style="font-size:12px;color:#e53935">Verlauf nicht ladbar: ${this._escapeHtml(this._schedHistError)}</span>`;
    } else if (hist) {
      const von = new Date(hist.startMs);
      histHinweis = `<span style="font-size:12px;color:var(--secondary-text-color)">ab ${von.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" })} ${String(von.getHours()).padStart(2, "0")}:${String(von.getMinutes()).padStart(2, "0")}</span>`;
    }
    const wahlStil = "padding:0 28px 0 10px;min-height:44px;border:1px solid var(--divider-color);"
      + "border-radius:8px;background:var(--card-background-color,#fff);"
      + "color:var(--primary-text-color);font-size:16px;font-family:inherit;cursor:pointer";
    const wahlFeld = (art, aktiv, optionen) => `
      <select data-chart="${art}" style="${wahlStil}">
        ${optionen.map(([wert, text]) =>
          `<option value="${wert}" ${String(aktiv) === wert ? "selected" : ""}>${text}</option>`
        ).join("")}
      </select>`;
    // Ein Rahmen um die Gruppe, Trennlinien zwischen den Feldern, keine
    // eigenen Ränder je Knopf — sonst summieren sich die Linien zu Kästchen.
    const segmente = (art, aktiv, optionen) => `
      <span style="display:inline-flex;border:1px solid var(--divider-color);border-radius:7px;overflow:hidden">
        ${optionen.map(([wert, text], i) => {
          const an = String(aktiv) === wert;
          return `<button type="button" data-action="chart-range" data-chart="${art}" data-wert="${wert}"
            style="appearance:none;border:0;${i ? "border-left:1px solid var(--divider-color);" : ""}
                   padding:5px 11px;font:inherit;font-size:12px;line-height:1.5;cursor:pointer;
                   background:${an ? "var(--primary-color)" : "transparent"};
                   color:${an ? "var(--text-primary-color,#fff)" : "var(--primary-text-color)"};
                   font-weight:${an ? "500" : "400"}"
            ${an ? 'aria-pressed="true"' : 'aria-pressed="false"'}>${text}</button>`;
        }).join("")}
      </span>`;
    const wahl = schmal ? wahlFeld : segmente;
    const planWerte = [["24", "24 h"], ["36", "36 h"], ["48", "48 h"]];
    const histWerte = [["off", "aus"], ["12h", "12 h"], ["yesterday", "ab gestern"]];
    const wahlGruppen = `
      <label style="display:inline-flex;align-items:center;gap:${schmal ? "6px" : "8px"};font-size:12px;color:var(--secondary-text-color)">
        Plan${wahl("plan", planStunden, planWerte)}
      </label>
      <label style="display:inline-flex;align-items:center;gap:${schmal ? "6px" : "8px"};font-size:12px;color:var(--secondary-text-color)">
        Verlauf${wahl("hist", histRange, histWerte)}
      </label>`;
    // Am PC stehen die Segmente in der Kopfzeile: dort ist neben Rechenzeit
    // und Knopf eine ganze Zeile frei, und eine eigene Zeile nur für zwei
    // flache Umschalter schiebt das Diagramm ohne Gewinn nach unten. Am Handy
    // geht das nicht — die Auswahlfelder sind 44 px hoch und brauchen die
    // Breite, dort bleibt die eigene Zeile.
    const umschalter = schmal
      ? `<div style="display:flex;gap:8px;margin:12px 0 8px;flex-wrap:wrap;align-items:center">
           ${wahlGruppen}
           <span style="margin-left:auto">${histHinweis}</span>
         </div>`
      : "";

    return `
      <div style="margin-top:10px">
        <div style="display:flex;flex-wrap:wrap;gap:${schmal ? "8px" : "14px"};align-items:center;margin-bottom:8px;font-size:12px;color:var(--secondary-text-color)">
          ${d.duration_ms == null ? "" : `<span>Rechenzeit ${d.duration_ms} ms</span>`}
          ${schmal ? "" : `${wahlGruppen}${histHinweis}`}
          ${zoom ? `<button class="btn-link btn-tap" data-action="sched-zoom-reset" style="margin-left:auto">
            <ha-icon icon="mdi:magnify-minus-outline" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
            Ganzer Plan
          </button>` : ""}
          <button class="btn-link btn-tap" data-action="refresh-schedule" style="${zoom ? "" : "margin-left:auto"}" ${this._scheduleBusy ? "disabled" : ""}>
            <ha-icon icon="mdi:refresh" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
            ${this._scheduleBusy ? "Rechne…" : "Neu rechnen"}
          </button>
        </div>

        ${umschalter}

        <div style="margin-bottom:6px">${legend}</div>
        ${heizstabKonfiguriert ? `
        <div style="display:flex;align-items:center;gap:6px;margin:0 0 8px;font-size:12px;color:var(--secondary-text-color)">
          <ha-icon icon="mdi:heating-coil" style="--mdc-icon-size:15px;color:#c62828;flex-shrink:0"></ha-icon>
          <span>Heizstab im Plan: <strong style="color:var(--primary-text-color)">${hatHeizstab ? `${fmtDe(heizstabPlanKwh, 1)}&nbsp;kWh` : "kein Überschuss"}</strong></span>
          <ha-icon icon="mdi:information-outline" style="--mdc-icon-size:15px;flex-shrink:0;cursor:help;opacity:0.8"
                   title="${hatHeizstab
                     ? `Überschuss über der Einspeisegrenze, den laut Prognose weder Batterie noch Netz aufnehmen — so viel würde der Heizstab in den nächsten ${planStunden} Stunden bekommen.`
                     : `Laut Prognose nehmen Batterie und Einspeisung in den nächsten ${planStunden} Stunden alles auf. Gesteuert wird trotzdem nach der Messung: Klebt die Einspeisung real an der Grenze, heizt er.`}"></ha-icon>
        </div>` : ""}

        <div class="sched-chart-card" style="position:relative">
          <div class="sched-scroll">
            <svg data-cw="sched" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">
              ${zoom ? `<defs><clipPath id="sched-clip"><rect x="${padL}" y="0" width="${plotW}" height="${H}"/></clipPath></defs>` : ""}
              ${grid}${socTitelText(socTitel)}${socGrid}${xLabels}
              <g${zoom ? ' clip-path="url(#sched-clip)"' : ""}>
              ${eegPfade.filter(p => p.mitFlaeche && p.area).map(p =>
                `<path d="${p.area}" fill="${p.farbe}" fill-opacity="0.10"/>`).join("")}
              ${imBild("pv") ? `<path d="${pvArea}" fill="#fbc02d" fill-opacity="0.18"/>` : ""}
              ${histBars}${bars}
              ${eegPfade.filter(p => p.line).map(p =>
                `<path d="${p.line}" fill="none" stroke="${p.farbe}" stroke-width="1.4" stroke-dasharray="5 3" stroke-opacity="0.85"/>`).join("")}
              ${imBild("pv") ? `<path d="${path("PV")}" fill="none" stroke="#fbc02d" stroke-width="1.8"/>` : ""}
              ${imBild("cons") ? `<path d="${path("consumption")}" fill="none" stroke="#616161" stroke-width="1.5" stroke-dasharray="4 3"/>` : ""}
              ${imBild("grid") ? `<path d="${path("grid_p")}" fill="none" stroke="#43a047" stroke-width="2"/>` : ""}
              ${hatHeizstab && imBild("heiz") ? `<path d="${path("heizstab")}" fill="none" stroke="#c62828" stroke-width="1.8" stroke-dasharray="6 3"/>` : ""}
              ${hatNetzladung && imBild("netzl") ? `<path d="${path("netzladung")}" fill="none" stroke="#6a1b9a" stroke-width="1.8" stroke-dasharray="3 2"/>` : ""}
              ${histLinien}
              <path d="${socPath}" fill="none" stroke="#7cb342" stroke-width="2"/>
              ${socIstPath ? `<path d="${socIstPath}" fill="none" stroke="#7cb342" stroke-width="1.2" stroke-opacity="0.55"/>` : ""}
              ${tempPath ? `<path d="${tempPath}" fill="none" stroke="#8e24aa" stroke-width="1.6" stroke-dasharray="6 3"/>` : ""}
              ${tempIstPath ? `<path d="${tempIstPath}" fill="none" stroke="#8e24aa" stroke-width="1.1" stroke-opacity="0.55"/>` : ""}
              ${preisBand}${preisLinie}
              </g>
              ${preisFeld}${preisImFeld ? "" : eegAxis}${jetztLinie}
              <line class="sched-cursor" x1="0" y1="${padT}" x2="0" y2="${socBottom.toFixed(1)}"
                    stroke="var(--primary-text-color,#212121)" stroke-opacity="0.45" stroke-width="1"
                    stroke-dasharray="3 3" style="visibility:hidden"/>
              <circle class="sched-cursor-soc" r="3.5" cx="0" cy="0" fill="#7cb342" style="visibility:hidden"/>
              ${hits}
            </svg>
          </div>
          <div class="sched-auswahl" style="position:absolute;display:none;pointer-events:none;background:rgba(3,169,244,0.15);border-left:1px solid var(--primary-color,#03a9f4);border-right:1px solid var(--primary-color,#03a9f4)"></div>
          <div class="sched-tooltip" style="position:absolute;display:none;pointer-events:none;background:var(--card-background-color,#fff);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:8px;padding:8px 10px;font-size:12px;box-shadow:0 2px 8px rgba(0,0,0,0.18);white-space:nowrap;z-index:10"></div>
        </div>

      </div>`;
  }

  // Karte „Optimierungsgewinn": was die Optimierung gegenüber dem
  // Standardbetrieb desselben Geräts voraussichtlich bringt — Kennzahl im
  // Kartenkopf (auch zugeklappt sichtbar), aufklappbare Geld-Details und
  // das simulierte Einspeisemuster ohne Optimierung als eigenes Diagramm.
  // Eigenständig gerechnet (eigene gemessene Breite, kein Rückblick, keine
  // EEG-Serien), aber mit derselben Messregel für die kW-Achse wie der
  // Optimierungsplan (Plan- UND Referenzwerte), damit beide Karten dieselbe
  // Skala zeigen, solange dort kein Verlauf eingeblendet ist.
  // Was die PV gebracht hat — heute, diesen Monat, dieses Jahr.
  //
  // Bewusst NUR gemessene Betraege: was die Anlage eingebracht hat. Der
  // Anteil der Optimierung stand hier frueher als „davon"-Zeile, war aber
  // keine Messung, sondern ein Vergleich mit einem simulierten Betrieb ohne
  // Vorausschau — neben drei gemessenen Zahlen las er sich wie eine vierte.
  // Vorausgeschaut wird in der Karte „Optimierungsgewinn"; die Sensoren
  // „Ersparnis durch Optimierung" gibt es unveraendert weiter.
  // Popup „Monat"/„Jahr": Zuwachs des Heute-Sensors je Tag bzw. Monat aus der
  // Langzeitstatistik des Recorders. Beginnt beim ersten vorhandenen Wert —
  // wer die Integration erst im Februar eingerichtet hat, sieht kein leeres
  // Jänner-Feld.
  async _bilanzVerlaufOeffnen(zeitraum, entityId) {
    this._bilanzVerlauf = { zeitraum, punkte: null, fehler: null };
    this._render();
    const jetzt = new Date();
    // Bilanztag 04:00–04:00: um 02:00 am 1. läuft noch der Vormonat.
    const bezug = new Date(jetzt.getTime() - 4 * 3600 * 1000);
    const start = zeitraum === "monat"
      ? new Date(bezug.getFullYear(), bezug.getMonth(), 1)
      : new Date(bezug.getFullYear(), 0, 1);
    try {
      const r = await this._hass.callWS({
        type: "recorder/statistics_during_period",
        start_time: start.toISOString(),
        end_time: jetzt.toISOString(),
        statistic_ids: [entityId],
        period: zeitraum === "monat" ? "day" : "month",
        types: ["change"],
      });
      const zeilen = (r && r[entityId]) || [];
      let punkte = zeilen.map((z) => ({
        start: new Date(typeof z.start === "number" ? z.start : Date.parse(z.start)),
        wert: z.change == null ? null : Number(z.change),
      }));
      // Bis zum ersten echten Wert abschneiden.
      const erster = punkte.findIndex((p) => p.wert != null && p.wert !== 0);
      punkte = erster < 0 ? [] : punkte.slice(erster);
      if (this._bilanzVerlauf?.zeitraum === zeitraum) this._bilanzVerlauf.punkte = punkte;
    } catch (e) {
      console.warn("Bilanz-Verlauf nicht abrufbar:", e);
      if (this._bilanzVerlauf?.zeitraum === zeitraum) {
        this._bilanzVerlauf.fehler = e?.message || String(e);
      }
    }
    this._render();
  }

  _renderBilanzVerlauf() {
    const v = this._bilanzVerlauf;
    if (!v) return "";
    const monat = v.zeitraum === "monat";
    const waehrung = this._bilanz?.waehrung === "EUR" || !this._bilanz?.waehrung
      ? "€" : this._escapeHtml(this._bilanz.waehrung);
    const titel = monat ? "Ersparnis durch PV diesen Monat" : "Ersparnis durch PV dieses Jahr";
    let body;
    if (v.fehler) {
      body = `<p style="color:var(--error-color,#db4437)">Verlauf nicht ladbar: ${this._escapeHtml(v.fehler)}</p>`;
    } else if (v.punkte == null) {
      body = `<p style="color:var(--secondary-text-color)">Lade Verlauf…</p>`;
    } else if (v.punkte.length === 0) {
      body = `<p style="color:var(--secondary-text-color)">Für diesen Zeitraum gibt es noch keine Werte.</p>`;
    } else {
      const p = v.punkte;
      const schmal = !!this._narrow;
      const W = schmal ? Math.max(260, Math.min(440, (window.innerWidth || 400) - 72)) : 440;
      const H = schmal ? 190 : 220;
      const pad = { top: 22, right: 6, bottom: 24, left: 6 };
      const cw = W - pad.left - pad.right;
      const ch = H - pad.top - pad.bottom;
      const max = Math.max(...p.map((x) => Math.max(0, x.wert || 0)), 0.01) * 1.12;
      const slot = cw / p.length;
      const bw = Math.max(2, slot * 0.7);
      const fs = 10;
      // Werte über den Balken nur, solange sie nebeneinander Platz haben.
      const mitWerten = slot >= 26;
      const jedes = Math.max(1, Math.ceil(p.length / (schmal ? 8 : 12)));
      const monate = ["Jän", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
      let bars = "";
      p.forEach((x, i) => {
        const w = Math.max(0, x.wert || 0);
        const h = (w / max) * ch;
        const bx = pad.left + i * slot + (slot - bw) / 2;
        const by = pad.top + ch - h;
        bars += `<rect x="${bx}" y="${by}" width="${bw}" height="${h}" rx="2" fill="var(--success-color,#0f9d58)"/>`;
        if (mitWerten && x.wert != null) {
          bars += `<text x="${bx + bw / 2}" y="${by - 4}" text-anchor="middle" font-size="${fs}" fill="var(--primary-text-color)">${fmtDe(x.wert, monat ? 2 : 0)}</text>`;
        }
        if (i % jedes === 0) {
          const lab = monat ? `${x.start.getDate()}.` : monate[x.start.getMonth()];
          bars += `<text x="${bx + bw / 2}" y="${H - 8}" text-anchor="middle" font-size="${fs}" fill="var(--secondary-text-color)">${lab}</text>`;
        }
      });
      const summe = p.reduce((a, x) => a + (x.wert || 0), 0);
      const ab = monat
        ? `${p[0].start.getDate()}.${p[0].start.getMonth() + 1}.`
        : `${monate[p[0].start.getMonth()]}`;
      body = `
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">${bars}</svg>
        <div style="font-size:13px;color:var(--secondary-text-color);margin-top:8px;line-height:1.5">
          ${p.length} ${monat ? (p.length === 1 ? "Tag" : "Tage") : (p.length === 1 ? "Monat" : "Monate")} ab ${ab},
          zusammen <strong>${fmtDe(summe, 2)}&nbsp;${waehrung}</strong>.
          Tage zählen nach Kalendertag, der Kartenwert nach Bilanztag (ab 04:00) — kleine Abweichungen sind deshalb normal.
        </div>`;
    }
    return `
      <div class="dialog-overlay">
        <div class="dialog-card" style="max-width:480px">
          <h3 style="margin:0 0 12px">${titel}</h3>
          ${body}
          <div style="text-align:right;margin-top:16px">
            <button class="btn-primary" data-action="bilanz-verlauf-close">Schließen</button>
          </div>
        </div>
      </div>`;
  }

  // €-Symbol in der Kopfzeile von „Was deine PV bringt": die Sätze, mit
  // denen die Beträge darunter bewertet sind — kurz, ohne Herleitung (die
  // steht in den Einstellungen unter Tarife). Dieselben Zeilen wie die
  // Zusammenfassung des Assistenten (_tarifZeilen), nur knapper beschriftet.
  _renderTarifPopup() {
    const d = this._config;
    if (!d) return "";
    // Was die Zeilen brauchen, nachladen — je Quelle nur den einen Abruf.
    this._ensureNetzentgelte();
    const quelle = d.schedule_feedin_source || "manual";
    if (quelle === "oemag" || quelle === "oemag_estimate") this._ensureOemagTarif();
    if (quelle === "spot") this._ensureSpotStatus();
    if (quelle === "awattar_sunny") this._ensureSunnyStatus();
    if (quelle === "energie_ag" || quelle === "energie_ag_estimate") this._ensureEnergieAgStatus();

    const KURZ = {
      "Bezugspreis": "Bezugspreis gesamt",
      "Bezugspreis Sommer mittags": "Sommer mittags",
      "Bezugspreis Winter nachts": "Winter nachts",
      "Standardvergütung Nacht": "nachts",
    };
    const zeilen = this._tarifZeilen(d);
    const block = (titel, gruppen) => {
      const inhalt = zeilen.filter((z) => gruppen.includes(z.gruppe)).map((z) => {
        const summe = z.label === "Bezugspreis";
        return `
          <div style="display:flex;justify-content:space-between;gap:12px;padding:2px 0${summe ? ";border-top:1px solid var(--divider-color,#e0e0e0);margin-top:3px;padding-top:5px;font-weight:600" : ""}">
            <span style="color:${summe ? "inherit" : "var(--secondary-text-color)"}">${this._escapeHtml(KURZ[z.label] || z.label)}</span>
            <span style="text-align:right;font-variant-numeric:tabular-nums">${this._escapeHtml(z.wert)}</span>
          </div>`;
      }).join("");
      return `<div style="font-weight:600;margin:10px 0 2px">${titel}</div>${inhalt}`;
    };
    return `
      <span class="info-popup-trigger">
        <ha-icon icon="mdi:currency-eur" style="--mdc-icon-size:18px;color:var(--secondary-text-color);cursor:pointer"></ha-icon>
        <div class="info-popup">
          <strong>Deine Tarife</strong>
          ${block("Strombezug", ["bezug"])}
          ${block("Einspeisung", ["einspeisung", "gemeinschaft"])}
          <p style="color:var(--secondary-text-color);margin-top:10px">Mit diesen Sätzen sind die Beträge dieser Karte bewertet. Ändern unter Einstellungen → Tarife.</p>
        </div>
      </span>`;
  }

  _renderBilanzKarte() {
    const b = this._bilanz;
    if (!b || !b.verfuegbar) return "";
    const pv = b.pv_ersparnis || {};
    const heute = b.heute || {};
    const waehrung = b.waehrung === "EUR" ? "€" : this._escapeHtml(b.waehrung || "€");
    const eur = (v) =>
      v == null ? "—" : `${v < 0 ? "−" : ""}${fmtDe(Math.abs(Number(v)), 2)}&nbsp;${waehrung}`;

    // Jede Spalte haengt an einem eigenen Sensor — ein Klick oeffnet dessen
    // Verlauf. Entity-IDs kommen aufgeloest aus dem Backend (die Entitaeten
    // koennen umbenannt worden sein), verlinkt wird nur, was auch da ist.
    const ent = b.entities || {};
    // Die Tageswerte kommen aus dem Heute-Sensor: Er setzt mit last_reset
    // täglich zurück, seine Statistik liefert je Tag bzw. Monat den Zuwachs.
    // Monat- und Jahr-Sensor springen beim Periodenwechsel zurück.
    const tagesEntity = ent.pv_ersparnis?.heute || "";
    const schmal = !!this._narrow;
    const spalte = (titel, wert, entity, zeitraum = "heute") => {
      const klickbar = entity && this._readState(entity);
      const attrs = klickbar
        ? ` class="bilanz-zeile-klickbar" data-action="show-entity" data-entity="${entity}" data-zeitraum="${zeitraum}" data-tages-entity="${tagesEntity}" title="Verlauf anzeigen"`
        : "";
      return `
      <div${attrs} style="flex:1;min-width:0;text-align:center;border-radius:8px;padding:4px 2px">
        <div style="font-size:${schmal ? "18px" : "22px"};font-weight:600;color:var(--success-color,#0f9d58);white-space:nowrap">${eur(wert)}</div>
        <div style="font-size:12px;color:var(--secondary-text-color);margin-top:2px">${titel}</div>
      </div>`;
    };

    // Ohne abgeschlossenen Tag sind Monat und Jahr rechnerisch dasselbe wie
    // heute. Die drei gleichen Betraege nebeneinander lesen sich wie ein
    // Fehler — also erst zeigen, wenn sie sich unterscheiden koennen.
    const archivVorhanden = !!(b.archiv && (b.archiv.monat || b.archiv.jahr));
    const davon = archivVorhanden ? "" : `
      <div style="font-size:12px;color:var(--secondary-text-color);text-align:center;margin-top:10px;line-height:1.5">
        Monats- und Jahreswerte wachsen erst mit jedem abgeschlossenen Tag — heute ist der erste.
      </div>`;

    let details = "";
    if (this._bilanzDetailsOpen) {
      // Die kWh-Zeilen stammen aus je einem unserer Sensoren — ein Klick
      // oeffnet dessen Verlauf. Nur verlinken, wenn die Entitaet auch da
      // ist: ein Klick ins Leere waere schlimmer als kein Klick. Die
      // Geldzeilen bleiben stumm, hinter ihnen steht kein Sensor.
      const zeile = (name, wert, einheit, entity) => {
        const klickbar = entity && this._readState(entity);
        const attrs = klickbar
          ? ` class="bilanz-zeile-klickbar" data-action="show-entity" data-entity="${entity}" title="Verlauf anzeigen"`
          : "";
        const icon = klickbar
          ? ` <ha-icon icon="mdi:chart-line" style="--mdc-icon-size:14px;vertical-align:-2px;opacity:.5"></ha-icon>`
          : "";
        return `
        <tr${attrs}>
          <td style="padding:3px 0;color:var(--secondary-text-color)">${name}${icon}</td>
          <td style="padding:3px 0;text-align:right;white-space:nowrap">${wert == null ? "—" : fmtDe(Number(wert), einheit === "kWh" ? 1 : 2)}&nbsp;${einheit === "kWh" ? "kWh" : waehrung}</td>
        </tr>`;
      };
      const sPv = "sensor.eeg_energy_optimizer_pv_leistung";
      const sNetz = "sensor.eeg_energy_optimizer_netzleistung";
      const sHaus = "sensor.eeg_energy_optimizer_hausverbrauch";
      const eegKwh = Number(heute.eeg_kwh || 0);
      const exportKwh = Number(heute.export_kwh || 0);
      const eegZeile = exportKwh > 0 ? `
        <div style="font-size:12px;color:var(--secondary-text-color);margin-top:8px;line-height:1.5">
          Zum Satz der Energiegemeinschaft vergütet: <strong>${fmtDe(eegKwh, 1)} kWh</strong>
          von ${fmtDe(exportKwh, 1)} kWh Einspeisung.
          Das beruht auf der Bedarfsprognose der Gemeinschaft — endgültig steht es erst mit der EEG-Abrechnung fest.
        </div>` : "";
      details = `
        <table style="width:100%;border-collapse:collapse;font-size:13px;margin-top:12px">
          ${zeile("Nicht gekaufter Strom", heute.vermieden, "eur")}
          ${zeile("Einspeiseerlös", heute.erloes, "eur")}
          ${Number(heute.waerme) > 0 ? zeile("Wärme aus dem Heizstab", heute.waerme, "eur") : ""}
          ${zeile("Selbst verbraucht", heute.eigen_kwh, "kWh", sHaus)}
          ${Number(heute.heizstab_kwh) > 0 ? zeile("In den Heizstab", heute.heizstab_kwh, "kWh") : ""}
          ${zeile("Eingespeist", heute.export_kwh, "kWh", sNetz)}
          ${zeile("Aus dem Netz bezogen", heute.bezug_kwh, "kWh", sNetz)}
          ${zeile("Erzeugt", heute.pv_kwh, "kWh", sPv)}
        </table>
        ${eegZeile}
        <div style="font-size:12px;color:var(--secondary-text-color);margin-top:8px;line-height:1.5">
          Ein Bilanztag läuft von 04:00 bis 04:00, damit ein Abend samt Nacht-Entladung in einem Tag
          bleibt; „heute" beginnt deshalb um 04:00.
        </div>`;
    }

    return `
      <div class="card">
        <h3 style="margin:0 0 4px">
          <ha-icon icon="mdi:piggy-bank-outline" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
          Was deine PV bringt
          ${this._renderTarifPopup()}
        </h3>
        <div style="display:flex;gap:8px;align-items:flex-end;margin-top:14px">
          ${spalte("heute", pv.heute, ent.pv_ersparnis?.heute)}
          ${spalte("diesen Monat", pv.monat, ent.pv_ersparnis?.monat, "monat")}
          ${spalte("dieses Jahr", pv.jahr, ent.pv_ersparnis?.jahr, "jahr")}
        </div>
        ${davon}
        <div data-action="toggle-bilanz-details" style="margin-top:12px;font-size:13px;color:var(--primary-color,#03a9f4);cursor:pointer;user-select:none;text-align:center">
          ${this._bilanzDetailsOpen ? "Weniger anzeigen" : "Woraus setzt sich das zusammen?"}
        </div>
        ${details}
      </div>`;
  }

  // Zeitraumwahl der Einspeise- und Bezugskarte: Auswahlfeld am Handy,
  // Segmentumschalter am Desktop.
  _zeitraumWahl(art, zeitraum) {
    const wahlWerte = [["heute", "Tag"], ["monat", "Monat"], ["jahr", "Jahr"], ["gesamt", "Gesamt"]];
    if (this._narrow) {
      return `<select data-chart="${art}" style="padding:0 28px 0 10px;min-height:44px;border:1px solid var(--divider-color);border-radius:8px;background:var(--card-background-color,#fff);color:var(--primary-text-color);font-size:16px;font-family:inherit">
          ${wahlWerte.map(([w, t]) => `<option value="${w}" ${w === zeitraum ? "selected" : ""}>${t}</option>`).join("")}
        </select>`;
    }
    return `<span style="display:inline-flex;border:1px solid var(--divider-color);border-radius:7px;overflow:hidden">
          ${wahlWerte.map(([w, t], i) => {
            const an = w === zeitraum;
            return `<button type="button" data-action="chart-range" data-chart="${art}" data-wert="${w}"
              style="appearance:none;border:0;${i ? "border-left:1px solid var(--divider-color);" : ""}padding:5px 11px;font:inherit;font-size:12px;line-height:1.5;cursor:pointer;background:${an ? "var(--primary-color)" : "transparent"};color:${an ? "var(--text-primary-color,#fff)" : "var(--primary-text-color)"};font-weight:${an ? "500" : "400"}"
              aria-pressed="${an}">${t}</button>`;
          }).join("")}
        </span>`;
  }

  // Blätterzeile ‹ Oktober 2026 › unter dem Kopf. Bei „Gesamt" gibt es
  // nichts zu blättern. Ein Tipp auf den Namen springt zurück zum laufenden
  // Zeitraum, solange man nicht schon dort ist.
  _zeitraumNav(art, d, zeitraum) {
    const laenge = ZEITRAUM_LAENGE[zeitraum];
    if (!laenge) return "";
    const datum = this[`_${art}Datum`];
    const neuester = String(d.neuester || d.bilanztag || "").slice(0, laenge);
    const aeltester = String(d.aeltester || neuester).slice(0, laenge);
    // Während des Ladens steht schon das Ziel da, nicht der alte Zeitraum.
    const zeigt = datum || (d.zeitraum === zeitraum && d.auswahl) || neuester;
    if (!zeigt) return "";
    const zurueck = zeitraumVerschieben(zeigt, -1) >= aeltester;
    const vor = zeitraumVerschieben(zeigt, 1) <= neuester;
    const laufend = zeigt === neuester;
    const knopf = (schritt, icon, an, titel) => `
          <button type="button" ${an ? `data-action="chart-datum" data-chart="${art}" data-schritt="${schritt}"` : "disabled"}
            title="${titel}" aria-label="${titel}"
            style="appearance:none;border:0;background:transparent;padding:0;width:${this._narrow ? 44 : 32}px;height:${this._narrow ? 44 : 32}px;border-radius:50%;cursor:${an ? "pointer" : "default"};color:${an ? "var(--primary-text-color)" : "var(--disabled-text-color,#bdbdbd)"};display:inline-flex;align-items:center;justify-content:center">
            <ha-icon icon="${icon}" style="--mdc-icon-size:22px;pointer-events:none"></ha-icon>
          </button>`;
    const einheit = { heute: "Tag", monat: "Monat", jahr: "Jahr" }[zeitraum];
    const name = laufend
      ? `<span style="font-size:14px;font-weight:500">${zeitraumName(zeigt)}</span>`
      : `<button type="button" data-action="chart-datum" data-chart="${art}" data-schritt="0"
            title="Zurück zum laufenden ${einheit}"
            style="appearance:none;border:0;background:transparent;padding:4px 6px;font:inherit;font-size:14px;font-weight:500;color:var(--primary-text-color);cursor:pointer">
            ${zeitraumName(zeigt)}
            <span style="display:block;font-size:11px;font-weight:400;color:var(--primary-color,#03a9f4)">zurück zu heute</span>
          </button>`;
    return `
        <div style="display:flex;align-items:center;justify-content:center;gap:6px;margin-top:8px;text-align:center">
          ${knopf(-1, "mdi:chevron-left", zurueck, `${einheit} davor`)}
          <div style="min-width:${this._narrow ? 120 : 150}px">${name}</div>
          ${knopf(1, "mdi:chevron-right", vor, `${einheit} danach`)}
        </div>`;
  }

  // Karte „Einspeisung": was ins Netz ging, woher, und wer es genommen hat.
  // Energie statt Geld — die Geldwerte stehen in „Was deine PV bringt", ein
  // zweiter Euro-Betrag hier läse sich wie ein Summand. Einzige Ausnahme ist
  // der Erlös je kWh: eine Quote, kein Betrag, und er zeigt als einzige Zahl,
  // ob die Verschiebung in bessere Stunden wirkt.
  _renderEinspeisungKarte() {
    const d = this._einspeisung;
    if (d?.verfuegbar === false) return "";
    // Titel und Pfeil klappen, die Zeitraumwahl dazwischen nicht — sonst
    // klappte jeder Tipp auf „Monat" die Karte zu.
    const offen = this._einspeisungOpen;
    // Zugeklappt wird nichts geladen (_ensureKarte) — der Kopf steht trotzdem.
    if (!d && offen) return "";
    const kopf = (wahlHtml) => `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <h3 data-action="toggle-einspeisung-karte" style="margin:0;flex:1;cursor:pointer;user-select:none">
            <ha-icon icon="mdi:transmission-tower-export" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
            Einspeisung
          </h3>
          ${wahlHtml}
          <ha-icon data-action="toggle-einspeisung-karte" icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0;cursor:pointer"></ha-icon>
        </div>`;
    if (!offen) return `<div class="card">${kopf("")}</div>`;
    const schmal = !!this._narrow;
    const zeitraum = this._einspeisungZeitraum;
    const k = d.kennzahlen || {};
    const v = d.vergleich;
    const alleTage = v && v.tage === d.tage;
    const kwh = (x) => (x == null ? "—" : `${fmtDe(x, x >= 100 ? 0 : 1)}&nbsp;kWh`);
    const pct = (x) => (x == null ? "—" : `${fmtDe(x * 100, 0)}&nbsp;%`);
    const ct = (x) => (x == null ? "—" : `${fmtDe(x * 100, 1)}&nbsp;ct`);

    // Zeile unter der Kennzahl: der Standardbetrieb. Deckt der Vergleich
    // nicht alle Tage ab (Referenz erst seit Einführung aufgezeichnet),
    // steht der Ist-Wert derselben Tage daneben — sonst verglichen wir
    // 30 Tage mit 12.
    const vergleichZeile = (feld, fmt) => {
      if (!v || !v.ref || v.ref[feld] == null) return "";
      const ref = fmt(v.ref[feld]);
      if (alleTage) return `ohne Optimierung ${ref}`;
      return `an ${v.tage} Tag${v.tage === 1 ? "" : "en"}: ${fmt(v.ist[feld])} statt ${ref}`;
    };
    const kachel = (wert, titel, unter = "", hinweis = "") => `
      <div class="einsp-kachel"${hinweis ? ` title="${this._escapeHtml(hinweis)}"` : ""}>
        <div class="einsp-wert">${wert}</div>
        <div class="einsp-titel">${titel}</div>
        ${unter ? `<div class="einsp-unter">${unter}</div>` : ""}
      </div>`;

    const batterieAnteil = k.export_kwh > 0 && k.batterie_export_kwh != null
      ? `${fmtDe((k.batterie_export_kwh / k.export_kwh) * 100, 0)}&nbsp;% der Einspeisung` : "";
    const kacheln = [
      kachel(kwh(k.export_kwh), "eingespeist"),
      kachel(kwh(k.batterie_export_kwh), "aus der Batterie",
        [batterieAnteil, vergleichZeile("batterie_export_kwh", kwh)].filter(Boolean).join("<br>"),
        "Einspeisung in Viertelstunden ohne PV-Leistung."),
      d.gemeinschaft ? kachel(pct(k.eeg_anteil),
        d.ols ? "an die Gemeinschaft (OpenADR)"
          : d.quotenmodus ? "an die Gemeinschaft (Quote)" : "bei Gemeinschaftsbedarf",
        vergleichZeile("eeg_anteil", pct),
        d.ols
          ? "Nach der Abnahmequote, die deine Gemeinschaft je Viertelstunde meldet (OpenADR) — eine Prognose, keine Messung."
          : d.quotenmodus
          ? "Nach der eingestellten Abnahmequote — eine Annahme aus deiner EEG-Abrechnung, keine Messung."
          : EINSP_BEDARF_HINWEIS) : "",
      kachel(ct(k.erloes_je_kwh), "Erlös je kWh", vergleichZeile("erloes_je_kwh", ct)),
      kachel(pct(k.autarkie), "Autarkie", "",
        "Anteil des Verbrauchs (Haus und Heizstab), der nicht aus dem Netz kam."),
      kachel(pct(k.eigenverbrauch), "Eigenverbrauch", "",
        "Anteil der erzeugten PV-Energie, der nicht ins Netz ging."),
    ].filter(Boolean);
    // Am Handy zwei Spalten: bei ungerader Zahl geht die letzte Kachel über
    // die ganze Breite, statt allein in einer halben Zeile zu stehen.
    const kachelnHtml = kacheln.map((html, i) =>
      schmal && kacheln.length % 2 && i === kacheln.length - 1
        ? html.replace('class="einsp-kachel"', 'class="einsp-kachel" style="grid-column:1 / -1"')
        : html).join("");

    // Hinweise unter der Karte — nur, wenn es etwas zu sagen gibt.
    const datumKurz = (iso) => {
      const [j, m, t] = String(iso).split("-");
      return `${t}.${m}.${zeitraum === "jahr" || zeitraum === "gesamt" ? j : ""}`;
    };
    // Die Erklärungen der Kacheln stehen im title — den zeigt ein Handy nie.
    // Die eine, ohne die die Zahl missverständlich ist, steht deshalb hier.
    const hinweise = ["„Aus der Batterie“ ist die Einspeisung in Viertelstunden ohne PV-Leistung."];
    if (d.gemeinschaft && d.ols) {
      hinweise.push("„An die Gemeinschaft“ folgt der Abnahmequote, die deine Gemeinschaft je Viertelstunde meldet (OpenADR) — eine Prognose, keine Messung.");
    } else if (d.gemeinschaft && d.quotenmodus) {
      hinweise.push("„An die Gemeinschaft“ folgt der eingestellten Abnahmequote — eine Annahme, keine Messung.");
    } else if (d.gemeinschaft) {
      hinweise.push(EINSP_BEDARF_HINWEIS);
    }
    if (zeitraum !== "heute" && d.batterie_seit && d.erster_tag && d.batterie_seit > d.erster_tag) {
      hinweise.push(`Der Batterie-Anteil wird erst seit ${datumKurz(d.batterie_seit)} erfasst; die Tage davor zählen nur zur Einspeisung.`);
    }
    if (v && !alleTage) {
      hinweise.push(`Der Vergleich mit dem Standardbetrieb liegt für ${v.tage} von ${d.tage} Tagen vor — er wird erst seit dieser Version mitgeschrieben.`);
    } else if (!v && d.tage > 0) {
      hinweise.push("Für diesen Zeitraum gibt es noch keinen Vergleich mit dem Standardbetrieb — er braucht den Ladestand zu Beginn des Bilanztags.");
    }

    const wahl = this._zeitraumWahl("einspeisung", zeitraum);
    const laedt = d.zeitraum !== zeitraum || d.angefragt !== this._einspeisungDatum;
    return `
      <div class="card">
        ${kopf(wahl)}
        ${this._zeitraumNav("einspeisung", d, zeitraum)}
        <div style="opacity:${laedt ? 0.5 : 1};transition:opacity .2s">
          <div class="einsp-kacheln" style="grid-template-columns:repeat(${schmal ? 2 : 3},minmax(0,1fr))">${kachelnHtml}</div>
          ${this._einspeisungChart(d)}
          ${hinweise.length ? `<div style="font-size:12px;color:var(--secondary-text-color);margin-top:8px;line-height:1.5">${hinweise.join("<br>")}</div>` : ""}
        </div>
      </div>`;
  }

  // Gestapelte Balken: unten, was die Gemeinschaft genommen hat, darüber der
  // Rest zum Basistarif; der Batterie-Anteil schraffiert darüber gelegt (er
  // ist ein „davon" quer zu dieser Aufteilung, kein dritter Stapel). Heute
  // je Viertelstunde mit dem Bedarf der Gemeinschaft als Hintergrund, Monat
  // je Tag, Jahr je Monat.
  // Gemeinsames Gerüst der Balkendiagramme von Einspeise- und Bezugskarte:
  // Raster, Achsen, Antipp-Auswahl und Detailbox. Die Karten liefern nur
  // ihre Balken. `max` ist der größte Balkenwert.
  _balkenRahmen(d, art, max) {
    const schmal = !!this._narrow;
    const zeitraum = d.zeitraum;
    const W = this._cw(art);
    const H = schmal ? 190 : 220;
    const padL = schmal ? 30 : 40, padR = 8, padT = 10, padB = 22;
    const plotW = W - padL - padR, plotH = H - padT - padB;
    // Heute: das volle Raster des Bilanztags (04:00–04:00), auch wenn erst
    // ein Teil gelaufen ist — sonst wüchse die Achse über den Tag.
    let n = (d.reihe || []).length;
    let index = (r, i) => i;
    if (zeitraum === "heute") {
      n = 96;
      const start = new Date(`${d.auswahl || d.bilanztag}T04:00:00`).getTime();
      index = (r) => Math.round((new Date(r.t).getTime() - start) / 900000);
    } else if (zeitraum === "monat") {
      const [j, m] = String(d.auswahl || d.bilanztag).split("-").map(Number);
      n = new Date(j, m, 0).getDate();
      index = (r) => Number(String(r.datum).slice(8, 10)) - 1;
    } else if (zeitraum === "jahr") {
      n = 12;
      index = (r) => Number(String(r.monat).slice(5, 7)) - 1;
    }
    // Gesamt: das Backend liefert die Jahre lückenlos — der Index ist die
    // Position.
    const jeJahr = zeitraum === "gesamt";
    const oben = Math.max(max, 0.001) * 1.1;
    const slotW = plotW / n;
    // Höchstens 64 px: „Gesamt" hat im ersten Jahr genau einen Balken, der
    // sonst über die halbe Karte liefe.
    const bw = Math.min(64, Math.max(1, slotW * (zeitraum === "heute" ? 0.9 : 0.7)));
    const y = (val) => padT + plotH - (val / oben) * plotH;
    return {
      art, schmal, zeitraum, W, H, padL, padR, padT, plotH, n, index, jeJahr, oben, slotW, bw, y,
      fs: schmal ? 10 : 11,
      stellen: zeitraum === "heute" ? 2 : 1,
      auswahl: this[`_${art}Auswahl`],
      // Linke Kante des Balkens im Slot k
      x: (k) => padL + k * slotW + (slotW - bw) / 2,
      // Hinterlegung über die ganze Höhe des Slots k
      band: (k, fill, deckkraft, minBreite = 0) =>
        `<rect x="${(padL + k * slotW).toFixed(1)}" y="${padT}" width="${Math.max(slotW, minBreite).toFixed(2)}" height="${plotH}" fill="${fill}" fill-opacity="${deckkraft}"/>`,
      // Balken von unten bis oben (Werte in kWh)
      saeule: (k, unten, oben2, fill, extra = "") =>
        `<rect x="${(padL + k * slotW + (slotW - bw) / 2).toFixed(1)}" y="${y(oben2).toFixed(1)}" width="${bw.toFixed(2)}" height="${(y(unten) - y(oben2)).toFixed(1)}" fill="${fill}"${extra}/>`,
      // Erste Zeile der Details: Uhrzeit, Tag, Monat oder Jahr
      name: (r) => zeitraum === "heute" ? new Date(r.t).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })
        : zeitraum === "monat" ? new Date(r.datum).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })
        : jeJahr ? String(r.jahr)
        : new Date(`${r.monat}-01T00:00:00`).toLocaleDateString("de-DE", { month: "long" }),
    };
  }

  // Achsen: drei Stufen in kWh, darunter Uhrzeit, Tag, Monat oder Jahr.
  _balkenAchsen(g, reihe) {
    const { W, H, padL, padR, fs, slotW, n, y, oben, zeitraum, schmal } = g;
    let achsen = "";
    [0, 0.5, 1].forEach(f => {
      const wert = (oben / 1.1) * f;
      const yy = y(wert).toFixed(1);
      achsen += `<line x1="${padL}" y1="${yy}" x2="${W - padR}" y2="${yy}" stroke="var(--divider-color,#e0e0e0)" stroke-width="0.7" stroke-dasharray="${f ? "3 3" : "0"}"/>`;
      achsen += `<text x="${padL - 4}" y="${(Number(yy) + 3.5).toFixed(1)}" text-anchor="end" font-size="${fs}" fill="var(--secondary-text-color)">${fmtDe(wert, wert >= 10 ? 0 : 1)}</text>`;
    });
    const beschrift = (x, text) => {
      achsen += `<text x="${x.toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="${fs}" fill="var(--secondary-text-color)">${text}</text>`;
    };
    const mitte = (k) => padL + k * slotW + slotW / 2;
    if (zeitraum === "heute") {
      // Die 04:00 am rechten Ende entfällt — sie stünde halb außerhalb.
      for (let k = 0; k < 96; k += schmal ? 24 : 16) {
        beschrift(padL + k * slotW, `${String((4 + k / 4) % 24).padStart(2, "0")}:00`);
      }
    } else if (zeitraum === "monat") {
      const schritt = schmal ? 7 : 5;
      for (let k = 0; k < n; k++) if (k === 0 || (k + 1) % schritt === 0) beschrift(mitte(k), String(k + 1));
    } else if (zeitraum === "jahr") {
      const namen = ["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"];
      const lang = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
      for (let k = 0; k < 12; k++) beschrift(mitte(k), schmal ? namen[k] : lang[k]);
    } else {
      reihe.forEach((r, k) => beschrift(mitte(k), String(r.jahr)));
    }
    return achsen;
  }

  // SVG samt Fußzeile und Detailbox des angetippten Balkens. Der Klick wird
  // über data-einsp-* auf den Balken abgebildet (siehe Klick-Handler):
  // `<title>` erreicht Touch nicht, und eine Viertelstunde ist 3 px breit.
  _balkenSvg(g, { legende = "", defs = "", hinter = "", rects = "", details = {}, leer, fuss = null }) {
    const { art, W, H, padL, slotW, n, schmal, zeitraum, jeJahr, auswahl } = g;
    return `
      <div style="margin-top:14px">
        ${legende ? `<div style="margin-bottom:6px">${legende}</div>` : ""}
        <svg data-cw="${art}" data-auswahl="${art}" data-einsp-n="${n}" data-einsp-w="${W}" data-einsp-l="${padL}" data-einsp-slot="${slotW}"
             viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;cursor:pointer;-webkit-tap-highlight-color:transparent">
          ${defs ? `<defs>${defs}</defs>` : ""}
          ${hinter}${this._balkenAchsen(g, g.reihe)}${rects}
        </svg>
        <div style="display:flex;justify-content:space-between;gap:8px;font-size:11px;color:var(--secondary-text-color)">
          <span>${schmal ? "Balken antippen für Details" : "Balken anklicken für Details"}</span>
          <span style="white-space:nowrap">${fuss ?? `kWh je ${zeitraum === "heute" ? "Viertelstunde" : zeitraum === "monat" ? "Tag" : jeJahr ? "Jahr" : "Monat"}`}</span>
        </div>
        ${auswahl != null ? `
        <div style="margin-top:6px;padding:8px 10px;border-radius:8px;background:var(--secondary-background-color,#f5f5f5);font-size:13px;line-height:1.5">
          ${details[auswahl]
            ? `<strong>${this._escapeHtml(details[auswahl][0])}</strong><br>${details[auswahl].slice(1).map(t => this._escapeHtml(t)).join("<br>")}`
            : leer}
        </div>` : ""}
      </div>`;
  }

  _einspeisungChart(d) {
    const reihe = d.reihe || [];
    if (!reihe.some(r => (r.export || 0) > 0)) {
      const nurSumme = d.zeitraum === "heute" && (d.kennzahlen?.export_kwh || 0) > 0;
      return `<p style="margin:14px 0 0;font-size:13px;color:var(--secondary-text-color);text-align:center">${nurSumme
        ? VIERTELSTUNDEN_FEHLEN : "Noch keine Einspeisung in diesem Zeitraum."}</p>`;
    }
    const g = this._balkenRahmen(d, "einspeisung", Math.max(...reihe.map(r => r.export || 0)));
    g.reihe = reihe;
    const { zeitraum, n, index, stellen } = g;
    const mitEeg = d.gemeinschaft;

    const farbeEeg = "#43a047", farbeRest = "#90a4ae", farbeAlle = "#1e88e5";
    const details = {};
    let hinter = "", rects = "";
    reihe.forEach((r, i) => {
      const k = index(r, i);
      if (k < 0 || k >= n) return;
      if (zeitraum === "heute" && r.bedarf) hinter += g.band(k, farbeEeg, 0.08);
      const exp = r.export || 0;
      if (exp <= 0) return;
      const eeg = mitEeg ? Math.min(exp, r.eeg || 0) : 0;
      const bat = Math.min(exp, r.batterie || 0);
      const titel = [
        g.name(r),
        `${fmtDe(exp, stellen)} kWh eingespeist`,
        mitEeg ? `davon ${fmtDe(eeg, stellen)} kWh ${d.quotenmodus ? "an die Gemeinschaft" : "bei Gemeinschaftsbedarf"}` : "",
        r.batterie != null ? `davon ${fmtDe(bat, stellen)} kWh aus der Batterie` : "",
      ].filter(Boolean);
      details[k] = titel;
      if (k === g.auswahl) hinter += g.band(k, "var(--primary-color,#03a9f4)", 0.15, 3);
      rects += `<g><title>${this._escapeHtml(titel.join("\n"))}</title>`;
      if (mitEeg) {
        if (eeg > 0) rects += g.saeule(k, 0, eeg, farbeEeg);
        if (exp > eeg) rects += g.saeule(k, eeg, exp, farbeRest);
      } else {
        rects += g.saeule(k, 0, exp, farbeAlle);
      }
      if (bat > 0) rects += g.saeule(k, 0, bat, "url(#einsp-schraffur)", ` stroke="#ef6c00" stroke-width="0.8"`);
      rects += `</g>`;
    });

    const legendeEintrag = (stil, text) =>
      `<span style="display:inline-flex;align-items:center;gap:5px;margin-right:14px;font-size:12px;color:var(--secondary-text-color);white-space:nowrap">
         <span style="width:11px;height:11px;border-radius:2px;display:inline-block;flex-shrink:0;${stil}"></span>${text}
       </span>`;
    const schraffurCss = "background:repeating-linear-gradient(135deg,#ef6c00 0 1.5px,transparent 1.5px 4px);border:1px solid #ef6c00;box-sizing:border-box";
    const legende = [
      mitEeg ? legendeEintrag(`background:${farbeEeg}`, d.quotenmodus ? "an die Gemeinschaft" : "bei Gemeinschaftsbedarf") : "",
      mitEeg ? legendeEintrag(`background:${farbeRest}`, d.quotenmodus ? "zum Basistarif" : "übrige Einspeisung") : legendeEintrag(`background:${farbeAlle}`, "eingespeist"),
      legendeEintrag(schraffurCss, "davon aus der Batterie"),
      zeitraum === "heute" && mitEeg && !d.quotenmodus
        ? legendeEintrag(`background:${farbeEeg};opacity:.2`, "Bedarf der Gemeinschaft") : "",
    ].join("");

    return this._balkenSvg(g, {
      legende, hinter, rects, details, leer: "Keine Einspeisung.",
      defs: `<pattern id="einsp-schraffur" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="4" height="4" fill="#ef6c00" fill-opacity="0.15"/>
              <line x1="0" y1="0" x2="0" y2="4" stroke="#ef6c00" stroke-width="1.6"/>
            </pattern>`,
    });
  }

  // Karte „Bezug": was aus dem Netz kam und was es gekostet hat. Gebaut wie
  // die Einspeise-Karte, mit Kosten statt Erlös. Die Kosten sind Netzbezug
  // mal Bezugspreis der Viertelstunde, brutto — ohne Grundgebühr und
  // Leistungspreis, die hängen nicht an der Menge.
  _renderBezugKarte() {
    const d = this._bezug;
    if (d?.verfuegbar === false) return "";
    const offen = this._bezugOpen;
    // Zugeklappt wird nichts geladen (_ensureKarte) — der Kopf steht trotzdem.
    if (!d && offen) return "";
    const kopf = (wahlHtml) => `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
          <h3 data-action="toggle-bezug-karte" style="margin:0;flex:1;cursor:pointer;user-select:none">
            <ha-icon icon="mdi:transmission-tower-import" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
            Bezug
          </h3>
          ${wahlHtml}
          <ha-icon data-action="toggle-bezug-karte" icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0;cursor:pointer"></ha-icon>
        </div>`;
    if (!offen) return `<div class="card">${kopf("")}</div>`;
    const schmal = !!this._narrow;
    const zeitraum = this._bezugZeitraum;
    const k = d.kennzahlen || {};
    const kwh = (x) => (x == null ? "—" : `${fmtDe(x, x >= 100 ? 0 : 1)}&nbsp;kWh`);
    const eur = (x) => (x == null ? "—" : `${fmtDe(x, 2)}&nbsp;€`);
    const ct = (x) => (x == null ? "—" : `${fmtDe(x * 100, 1)}&nbsp;ct`);
    const kachel = (wert, titel, unter = "", hinweis = "") => `
      <div class="einsp-kachel"${hinweis ? ` title="${this._escapeHtml(hinweis)}"` : ""}>
        <div class="einsp-wert">${wert}</div>
        <div class="einsp-titel">${titel}</div>
        ${unter ? `<div class="einsp-unter">${unter}</div>` : ""}
      </div>`;
    const datumKurz = (iso) => {
      const [j, m, t] = String(iso).split("-");
      return `${t}.${m}.${zeitraum === "jahr" || zeitraum === "gesamt" ? j : ""}`;
    };
    // Kosten gibt es erst seit dieser Version; davor nur die Menge.
    const kostenTeil = zeitraum !== "heute" && d.kosten_seit && d.erster_tag && d.kosten_seit > d.erster_tag;
    let spitze = "";
    if (k.spitze_kw != null && k.spitze_zeit) {
      const z = new Date(k.spitze_zeit);
      spitze = zeitraum === "heute"
        ? z.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })
        : z.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })
          + ", " + z.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    }
    const kacheln = [
      kachel(kwh(k.bezug_kwh), "bezogen"),
      kachel(eur(k.kosten), "Kosten", kostenTeil ? `seit ${datumKurz(d.kosten_seit)}` : "",
        "Netzbezug mal Bezugspreis der Viertelstunde, brutto. Ohne Grundgebühr und Leistungspreis."),
      kachel(ct(k.kosten_je_kwh), "Kosten je kWh", "",
        "Mittlerer Bezugspreis, gewichtet mit der bezogenen Menge."),
      kachel(k.spitze_kw == null ? "—" : `${fmtDe(k.spitze_kw, 1)}&nbsp;kW`, "höchste Viertelstunde", spitze,
        "Höchste mittlere Bezugsleistung einer Viertelstunde."),
    ];
    const kachelnHtml = kacheln.join("");

    const hinweise = ["Kosten: Netzbezug mal Bezugspreis der Viertelstunde, brutto, ohne Grundgebühr und Leistungspreis."];
    if (!d.kosten_seit && (k.bezug_kwh || 0) > 0) {
      hinweise.push("Für diesen Zeitraum gibt es noch keine Kosten — sie werden erst seit dieser Version mitgeschrieben.");
    } else if ((k.ohne_preis_kwh || 0) >= 0.05) {
      // Tage vor der Einführung und Viertelstunden ohne Fahrplan (etwa nach
      // einem Neustart) haben keinen Preis — sie zählen nicht als 0 €.
      hinweise.push(`${fmtDe(k.ohne_preis_kwh, 1)} kWh ohne erfassten Bezugspreis${kostenTeil ? ` (vor allem vor dem ${datumKurz(d.kosten_seit)})` : ""} sind in den Kosten nicht enthalten; der Preis je kWh gilt für den Rest.`);
    }

    const laedt = d.zeitraum !== zeitraum || d.angefragt !== this._bezugDatum;
    return `
      <div class="card">
        ${kopf(this._zeitraumWahl("bezug", zeitraum))}
        ${this._zeitraumNav("bezug", d, zeitraum)}
        <div style="opacity:${laedt ? 0.5 : 1};transition:opacity .2s">
          <div class="einsp-kacheln" style="grid-template-columns:repeat(${schmal ? 2 : 4},minmax(0,1fr))">${kachelnHtml}</div>
          ${this._bezugChart(d)}
          <div style="font-size:12px;color:var(--secondary-text-color);margin-top:8px;line-height:1.5">${hinweise.join("<br>")}</div>
        </div>
      </div>`;
  }

  // Karte „Bezugsspitze & Spitzenkappung" (websocket_api.spitze_karte).
  // Oben die Zahlen, die zählen (Monatsspitze, laufende Viertelstunde,
  // Grenze, Kosten), darunter die Tagesspitzen des Monats und — im
  // laufenden Monat — was die Spitzenkappung gerade tut, getrennt nach
  // Batterie und Verbrauchern. Die Tarifdetails stehen zugeklappt darunter:
  // Wer sie braucht, klappt auf; alle anderen sehen nur die Zahlen.
  _renderSpitzeKarte() {
    const d = this._spitze;
    if (d?.verfuegbar === false) return "";
    const offen = this._spitzeOpen;
    const kopf = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <h3 data-action="toggle-spitze-karte" style="margin:0;flex:1;cursor:pointer;user-select:none">
            <ha-icon icon="mdi:chart-bell-curve-cumulative" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
            Bezugsspitze &amp; Spitzenkappung
          </h3>
          <ha-icon data-action="toggle-spitze-karte" icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0;cursor:pointer"></ha-icon>
        </div>`;
    if (!offen || !d) return `<div class="card" id="spitze-karte">${kopf}</div>`;

    const schmal = !!this._narrow;
    const esc = (v) => this._escapeHtml(v ?? "");
    const kw = (x, st = 2) => (x == null || !Number.isFinite(Number(x)) ? "—" : `${fmtDe(Number(x), st)}&nbsp;kW`);
    const uhr = (iso) => {
      const t = iso ? new Date(iso) : null;
      return t && !isNaN(t) ? t.toLocaleTimeString("de-AT", { hour: "2-digit", minute: "2-digit" }) : "";
    };
    const tagUhr = (iso) => {
      const t = iso ? new Date(iso) : null;
      if (!t || isNaN(t)) return "";
      return `${t.toLocaleDateString("de-AT", { day: "2-digit", month: "2-digit" })} um ${uhr(iso)}`;
    };
    const laufenderMonat = d.monat === d.laufend_monat;
    const spitze = d.spitze?.kw;
    const kosten = d.netzkosten;
    const lv = d.laufend;
    const schwelle = d.schwelle_kw;
    const mitGrenze = d.kappung_an !== false;
    const ueberTage = mitGrenze ? (d.tage || []).filter(t => t.spitze_kw > (d.grenze_kw || 0)).length : null;

    // --- Navigation ‹ Monat › ---
    const vor = zeitraumVerschieben(d.monat, 1) <= d.neuester;
    const zurueck = zeitraumVerschieben(d.monat, -1) >= d.aeltester;
    const knopf = (schritt, icon, an, titel) => `
          <button type="button" ${an ? `data-action="spitze-monat" data-schritt="${schritt}"` : "disabled"}
            title="${titel}" aria-label="${titel}"
            style="appearance:none;border:0;background:transparent;padding:0;width:${schmal ? 44 : 32}px;height:${schmal ? 44 : 32}px;border-radius:50%;cursor:${an ? "pointer" : "default"};color:${an ? "var(--primary-text-color)" : "var(--disabled-text-color,#bdbdbd)"};display:inline-flex;align-items:center;justify-content:center">
            <ha-icon icon="${icon}" style="--mdc-icon-size:22px;pointer-events:none"></ha-icon>
          </button>`;
    const monatName = laufenderMonat
      ? `<span style="font-size:14px;font-weight:500">${zeitraumName(d.monat)}</span>`
      : `<button type="button" data-action="spitze-monat" data-schritt="0" title="Zurück zum laufenden Monat"
            style="appearance:none;border:0;background:transparent;padding:4px 6px;font:inherit;font-size:14px;font-weight:500;color:var(--primary-text-color);cursor:pointer">
            ${zeitraumName(d.monat)}
            <span style="display:block;font-size:11px;font-weight:400;color:var(--primary-color,#03a9f4)">zurück zum laufenden Monat</span>
          </button>`;
    const nav = `
        <div style="display:flex;align-items:center;justify-content:center;gap:6px;margin-top:8px;text-align:center">
          ${knopf(-1, "mdi:chevron-left", zurueck, "Monat davor")}
          <div style="min-width:${schmal ? 120 : 150}px">${monatName}</div>
          ${knopf(1, "mdi:chevron-right", vor, "Monat danach")}
        </div>`;

    // --- Kennzahlen ---
    const kachel = (wert, titel, unter = "", extra = "") => `
      <div class="einsp-kachel">
        <div class="einsp-wert">${wert}</div>
        <div class="einsp-titel">${titel}</div>
        ${extra}
        ${unter ? `<div class="einsp-unter">${unter}</div>` : ""}
      </div>`;
    const kacheln = [];
    kacheln.push(kachel(
      kw(spitze), "Monatsspitze",
      spitze == null ? "noch keine Viertelstunde abgeschlossen"
        : `${tagUhr(d.spitze.start)}${d.spitze.vollstaendig === false ? " · mit Messlücken (Untergrenze)" : ""}`,
    ));
    if (laufenderMonat) {
      // Laufende Viertelstunde als Balken gegen die Schwelle: hochgerechnet,
      // was sie wird, wenn der jetzige Bezug anhält.
      const hoch = Number(lv?.hochrechnung_kw);
      const bisher = Number(lv?.bisher_kw);
      const anteil = Number.isFinite(hoch) && schwelle > 0 ? Math.min(hoch / schwelle, 1.2) : 0;
      const ueber = Number.isFinite(hoch) && hoch > schwelle;
      const farbe = ueber ? "var(--error-color,#db4437)" : anteil > 0.8 ? "var(--warning-color,#ff9800)" : "var(--success-color,#43a047)";
      const balken = `
        <div style="position:relative;height:6px;border-radius:3px;background:var(--divider-color,#e0e0e0);margin-top:6px;overflow:hidden">
          <div style="position:absolute;left:0;top:0;bottom:0;width:${(Math.min(anteil, 1) * 100).toFixed(1)}%;background:${farbe}"></div>
        </div>`;
      kacheln.push(kachel(
        Number.isFinite(hoch) ? kw(hoch) : kw(bisher), "Laufende Viertelstunde",
        Number.isFinite(hoch)
          ? `hochgerechnet${Number.isFinite(bisher) ? `, bisher ${fmtDe(bisher, 2)} kW` : ""}${ueber ? " — <strong style=\"color:var(--error-color,#db4437)\">über der Schwelle</strong>" : ""}`
          : "keine frische Messung",
        balken,
      ));
      if (mitGrenze) {
        kacheln.push(kachel(
          kw(schwelle), "Schwelle",
          schwelle > (d.grenze_kw || 0) ? `Monatsspitze liegt über der Grenze (${fmtDe(d.grenze_kw, 1)} kW)` : "eingestellte Grenze",
        ));
      } else {
        kacheln.push(kachel(kw(d.letzte?.kw), "Letzte Viertelstunde", "abgeschlossen"));
      }
    } else if (mitGrenze) {
      kacheln.push(kachel(String(ueberTage), "Tage über der Grenze", `gemessen an der heutigen Grenze (${fmtDe(d.grenze_kw, 1)} kW)`));
    }
    if (kosten && Number.isFinite(Number(kosten.endstufe_eur))) {
      kacheln.push(kachel(
        `${fmtDe(Number(kosten.start_eur), 0)}–${fmtDe(Number(kosten.endstufe_eur), 0)}&nbsp;€`, "Leistungspreis je Monat",
        "Richtwerte, ab Umstellung deines Netzbereichs",
      ));
    }
    const spalten = schmal ? 2 : kacheln.length;

    return `
      <div class="card" id="spitze-karte">
        ${kopf}
        ${nav}
        <div style="opacity:${d.angefragt !== this._spitzeMonat ? 0.5 : 1};transition:opacity .2s">
          <div class="einsp-kacheln" style="grid-template-columns:repeat(${spalten},minmax(0,1fr))">${kacheln.join("")}</div>
          ${this._spitzeChart(d)}
          ${laufenderMonat ? this._spitzeKappungBlock(d) : ""}
          ${this._spitzeTarifBlock(kosten, d.tarif)}
        </div>
      </div>`;
  }

  // Tagesspitzen des Monats mit den beiden Linien, um die es geht: der
  // Grenze (ab hier wird gekappt) und der Monatsspitze (das wird bezahlt).
  _spitzeChart(d) {
    const reihe = d.tage || [];
    if (!reihe.length) {
      return `<p style="margin:14px 0 0;font-size:13px;color:var(--secondary-text-color);text-align:center">Für diesen Monat gibt es noch keine Tageswerte.</p>`;
    }
    const grenze = d.kappung_an !== false ? Number(d.grenze_kw) || 0 : 0;
    const spitze = Number(d.spitze?.kw) || 0;
    const g = this._balkenRahmen(
      { zeitraum: "monat", auswahl: d.monat, bilanztag: d.monat, reihe }, "spitze",
      Math.max(grenze, spitze, ...reihe.map(r => r.spitze_kw || 0)),
    );
    g.reihe = reihe;
    const { n, index, W, padL, padR } = g;
    const details = {};
    let hinter = "", rects = "";
    reihe.forEach((r, i) => {
      const k = index(r, i);
      if (k < 0 || k >= n) return;
      const wert = r.spitze_kw || 0;
      const ueber = grenze > 0 && wert > grenze;
      const zeit = r.zeit ? new Date(r.zeit).toLocaleTimeString("de-AT", { hour: "2-digit", minute: "2-digit" }) : "";
      const titel = [
        g.name(r),
        `höchste Viertelstunde ${fmtDe(wert, 2)} kW${zeit ? ` um ${zeit}` : ""}`,
        grenze > 0 ? (ueber ? `${fmtDe(wert - grenze, 2)} kW über der Grenze` : "unter der Grenze") : "",
      ].filter(Boolean);
      details[k] = titel;
      if (k === g.auswahl) hinter += g.band(k, "var(--primary-color,#03a9f4)", 0.15, 3);
      rects += `<g><title>${this._escapeHtml(titel.join("\n"))}</title>${g.saeule(k, 0, wert, ueber ? "#ef6c00" : "#90a4ae")}</g>`;
    });
    const linie = (wert, farbe, strich) => wert > 0
      ? `<line x1="${padL}" y1="${g.y(wert).toFixed(1)}" x2="${W - padR}" y2="${g.y(wert).toFixed(1)}" stroke="${farbe}" stroke-width="1.4"${strich ? ` stroke-dasharray="${strich}"` : ""}/>`
      : "";
    rects += linie(grenze, "#fb8c00", "5 4") + linie(spitze, "#e53935", "");
    const eintrag = (stil, text) =>
      `<span style="display:inline-flex;align-items:center;gap:5px;margin-right:14px;font-size:12px;color:var(--secondary-text-color);white-space:nowrap">
         <span style="width:14px;height:0;display:inline-block;flex-shrink:0;${stil}"></span>${text}
       </span>`;
    const legende = [
      eintrag("border-top:2px solid #e53935", "Monatsspitze"),
      grenze > 0 ? eintrag("border-top:2px dashed #fb8c00", d.monat === d.laufend_monat ? "Grenze" : "Grenze (heutige)") : "",
      grenze > 0 ? eintrag("border-top:8px solid #ef6c00", "Tag über der Grenze") : "",
    ].join("");
    return this._balkenSvg(g, {
      legende, hinter, rects, details, leer: "Kein Wert für diesen Tag.",
      fuss: "höchste Viertelstunde je Tag, kW",
    });
  }

  // Gegen welchen Wert die Reserve rechnet: die eingestellte Grenze oder die
  // schon höhere Monatsspitze (schwelle_kw = das Größere von beiden). Ohne
  // Wert die allgemeine Fassung.
  _reserveGegen(schwelleKw, grenzeKw) {
    const s = Number(schwelleKw);
    const g = Number(grenzeKw);
    if (!Number.isFinite(s)) return "über der Schwelle (Grenze oder höhere Monatsspitze)";
    const wert = `${fmtDe(s, 2)} kW`;
    return Number.isFinite(g) && s > g + 0.005
      ? `über der aktuellen Monatsspitze (${wert})`
      : `über deiner Grenze (${wert})`;
  }

  // Was die Spitzenkappung gerade tut: Batterie und Verbraucher getrennt,
  // jede Stufe in einer Zeile. Ohne Funktion ein Hinweis zum Einschalten.
  _spitzeKappungBlock(d) {
    const k = d.kappung;
    const esc = (v) => this._escapeHtml(v ?? "");
    const rahmen = (inhalt) => `
      <div style="margin-top:14px;padding:12px 14px;border-radius:8px;background:var(--secondary-background-color,#f5f5f5)">${inhalt}</div>`;
    if (!k) {
      return rahmen(`
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;font-size:13px;color:var(--secondary-text-color)">
          <ha-icon icon="mdi:shield-off-outline" style="--mdc-icon-size:20px;flex-shrink:0"></ha-icon>
          <span style="flex:1;min-width:180px">Die Spitzenkappung ist aus — die Monatsspitze wird nur gemessen.</span>
          <button class="btn-secondary" data-action="open-spitzenkappung-settings" style="padding:6px 12px">Einschalten …</button>
        </div>`);
    }
    const b = k.batterie;
    const soc = Number(k.soc_pct);
    const zeile = (icon, titel, inhalt) => `
      <div style="display:flex;gap:10px;align-items:flex-start;padding:8px 0;border-top:1px solid var(--divider-color,#e0e0e0)">
        <ha-icon icon="${icon}" style="--mdc-icon-size:20px;color:var(--secondary-text-color);flex-shrink:0;margin-top:1px"></ha-icon>
        <div style="flex:1;min-width:0">
          <div style="font-size:13px;font-weight:500;margin-bottom:2px">${titel}</div>
          <div style="font-size:12px;line-height:1.5;color:var(--secondary-text-color)">${inhalt}</div>
        </div>
      </div>`;

    // Stufe 1: Batterie — Ladestandsbalken mit Mindest-Ladestand und Schwelle.
    let batterie;
    if (!b) {
      batterie = "Dieser Wechselrichter kappt hier nicht über die Batterie (bei Victron etwa, wenn die Integration die Wechselrichtergrenze nicht zurücksetzen kann) — es wirken nur die Verbraucher.";
    } else {
      const basis = b.basis_pct != null ? Number(b.basis_pct) : Number(b.schwelle_pct) - Number(b.reserve_pct);
      const schwelleP = Number(b.schwelle_pct);
      // Der Strich ist 2 px breit — zum Zeigen mit der Maus zu schmal, deshalb
      // eine 12 px breite, unsichtbare Fläche darum, die den Tooltip trägt.
      const marke = (pct, farbe, titel) => Number.isFinite(pct)
        ? `<div title="${esc(titel)}" style="position:absolute;top:-5px;bottom:-5px;left:calc(${Math.max(0, Math.min(100, pct)).toFixed(1)}% - 5px);width:12px;cursor:help;display:flex;justify-content:center"><div style="width:2px;background:${farbe}"></div></div>`
        : "";
      const aktiv = !!b.aktiv;
      // Schwelle in % = Mindest-Ladestand + Reserve; bei Reserve 0 nur der
      // Mindest-Ladestand unter zweitem Namen — dann nicht anzeigen.
      const mitReserve = Number.isFinite(schwelleP) && Number.isFinite(basis) && schwelleP > basis + 0.5;
      // Die Reserve als Differenz, nicht aus reserve_pct: die Schwelle ist am
      // höchsten Mindest-Ladestand gedeckelt, und die Formel muss aufgehen.
      const formel = mitReserve
        ? `${fmtDe(basis, 0)} % Mindest-Ladestand + ${fmtDe(schwelleP - basis, 0)} % Spitzenreserve`
        : "";
      const titelBasis = `Mindest-Ladestand ${fmtDe(basis, 0)} % — darunter entlädt die Batterie nie`;
      const titelSchwelle = `Reserve bis ${fmtDe(schwelleP, 0)} % = ${formel} — darunter deckt die Batterie nur noch, was ${this._reserveGegen(d.schwelle_kw, d.grenze_kw)} liegt`;
      const balken = Number.isFinite(soc) ? `
        <div style="position:relative;height:10px;border-radius:5px;background:var(--divider-color,#e0e0e0);margin:6px 0 4px">
          <div style="position:absolute;left:0;top:0;bottom:0;border-radius:5px;width:${Math.max(0, Math.min(100, soc)).toFixed(1)}%;background:${aktiv ? "#fb8c00" : "var(--success-color,#43a047)"}"></div>
          ${Number.isFinite(schwelleP) && schwelleP > basis ? `<div title="${esc(mitReserve ? titelSchwelle : "Spitzenreserve")}" style="cursor:help;position:absolute;top:0;bottom:0;left:${Math.max(0, basis).toFixed(1)}%;width:${Math.max(0, schwelleP - basis).toFixed(1)}%;background:repeating-linear-gradient(135deg,rgba(251,140,0,.35) 0 3px,transparent 3px 6px)"></div>` : ""}
          ${marke(basis, "#e53935", titelBasis)}
          ${mitReserve ? marke(schwelleP, "#fb8c00", titelSchwelle) : ""}
        </div>
        <div style="display:flex;justify-content:space-between;font-size:11px">
          <span>Ladestand <strong style="color:var(--primary-text-color)">${fmtDe(soc, 0)} %</strong></span>
          <span>${mitReserve ? `Reserve bis ${fmtDe(schwelleP, 0)} % · ` : ""}${Number.isFinite(basis) ? `Mindest-Ladestand ${fmtDe(basis, 0)} %` : ""}</span>
        </div>` : "";
      let satz;
      if (k.steuert === false) {
        satz = "Inaktiv — die Optimierung ist aus oder pausiert, die Batterie läuft im Automatikbetrieb.";
      } else if (k.plan_aktion === "discharge" || k.plan_aktion === "grid_charge") {
        satz = k.plan_aktion === "discharge"
          ? "Ruht — gerade läuft eine geplante Einspeisung; der Plan hält die Reserve dabei ein."
          : "Ruht — gerade lädt die Batterie aus dem Netz.";
      } else if (b.reserve_pct == null) {
        satz = "Wartet auf den nächsten Planlauf.";
      } else if (aktiv && b.deckel_kw != null) {
        satz = b.deckel_kw > 0
          ? `Hält die Reserve und deckt nur, was ${this._reserveGegen(d.schwelle_kw, d.grenze_kw)} liegt — höchstens <strong>${fmtDe(Number(b.deckel_kw), 2)} kW</strong>.`
          : "Hält die Reserve — die Grundlast kommt aus dem Netz.";
      } else if (aktiv) {
        satz = "In der Reserve — die Entladegrenze ist noch nicht gesetzt, wird wiederholt.";
      } else if (Number(b.reserve_pct) <= 0) {
        satz = b.statistik === false
          ? `Keine Reserve: Die Statistik reicht noch nicht (${b.tage ?? 0} von 7 Tagen). Die Batterie arbeitet normal und hält erst am Mindest-Ladestand.`
          : `Keine Reserve nötig — in den letzten vier Wochen lag kein Verbrauch ${this._reserveGegen(d.schwelle_kw, d.grenze_kw)}. Die Batterie arbeitet normal und hält erst am Mindest-Ladestand.`;
      } else {
        // Die Formel auch sichtbar: ein title-Tooltip erscheint auf dem Handy nie.
        // „Reserve jetzt" ist dieselbe gedeckelte Differenz wie in der Formel
        // (Schwelle − Mindest-Ladestand), nicht reserve_pct: am höchsten
        // Mindest-Ladestand gedeckelt stünden sonst zwei Werte nebeneinander.
        const reserveJetzt = Number.isFinite(basis) && Number.isFinite(schwelleP)
          ? Math.max(0, schwelleP - basis) : Number(b.reserve_pct);
        satz = `Arbeitet normal. Reserve jetzt <strong>${fmtDe(reserveJetzt, 0)} %</strong> — unter <strong>${fmtDe(schwelleP, 0)} %</strong> Ladestand${formel ? ` (${formel})` : ""} deckt sie nur noch Spitzen.`;
      }
      if (b.batterie_gesperrt) {
        // Kostal nach einem Sollwert: die Batterie steht bis zum
        // Watchdog-Rückfall des Wechselrichters (schedule_executor).
        satz += " Die Batterie ist gerade gesperrt, bis der Wechselrichter zurückfällt — Spitzen kommen bis dahin aus dem Netz oder von den Verbrauchern.";
      }
      batterie = `${balken}<div style="margin-top:4px">${satz}</div>`;
    }

    // Stufe 2: Verbraucher — Name, Zustand, Leistung.
    const liste = k.verbraucher || [];
    const jetzt = Date.now();
    const zustand = (v) => {
      if (v.zustand === "abgeschaltet") {
        const frei = v.frei_ab ? new Date(v.frei_ab) : null;
        const rest = frei ? Math.max(0, Math.ceil((frei.getTime() - jetzt) / 60000)) : 0;
        return `<span style="color:var(--warning-color,#ff9800);font-weight:500">abgeschaltet</span>${rest > 0 ? ` · frühestens in ${rest} min zurück` : " · kommt zurück, sobald Platz ist"}`;
      }
      if (v.zustand === "an") return `<span style="color:var(--success-color,#43a047)">an</span>`;
      if (v.zustand === "aus") return "aus";
      return "Zustand unbekannt";
    };
    const verbraucher = liste.length
      ? liste.map(v => `
          <div style="display:flex;justify-content:space-between;gap:8px">
            <span style="color:var(--primary-text-color);overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(v.name)}</span>
            <span style="white-space:nowrap">${zustand(v)}${v.leistung_kw != null && v.zustand === "an" ? ` · ${fmtDe(v.leistung_kw, 1)} kW` : ""}</span>
          </div>`).join("")
      : "Keine eingetragen — abgeschaltet wird nichts.";

    const ruhig = !(b?.aktiv) && !liste.some(v => v.zustand === "abgeschaltet");
    const inaktiv = k.steuert === false;
    const punkt = inaktiv ? "var(--disabled-text-color,#9e9e9e)" : ruhig ? "var(--success-color,#43a047)" : "#fb8c00";
    return rahmen(`
      <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
        <span style="width:9px;height:9px;border-radius:50%;background:${punkt};flex-shrink:0"></span>
        <span style="font-size:14px;font-weight:500;flex:1">Spitzenkappung ${inaktiv ? "inaktiv (Optimierung aus oder pausiert)" : ruhig ? "bereit" : "greift gerade"}</span>
        <span style="font-size:12px;color:var(--secondary-text-color)">ab ${kwOhne(d.schwelle_kw)}</span>
      </div>
      ${zeile("mdi:home-battery-outline", "Stufe 1 · Batterie", batterie)}
      ${zeile("mdi:power-plug-off-outline", "Stufe 2 · Verbraucher abschalten", verbraucher)}
      ${k.fehler ? `<div style="font-size:12px;color:var(--error-color,#db4437);margin-top:6px">Letzter Schaltfehler: ${esc(k.fehler)}</div>` : ""}`);
  }

  // Zugeklappt: was die Spitze kostet und ab wann. Richtwerte, keine
  // Tarife — die Verordnung mit den Beträgen kommt im Dezember 2026.
  _spitzeTarifBlock(kosten, tarif) {
    const offen = this._spitzeTarifOpen;
    const kopf = `
      <div data-action="toggle-spitze-tarif" style="display:flex;align-items:center;gap:6px;margin-top:14px;cursor:pointer;user-select:none;font-size:13px;color:var(--primary-color,#03a9f4)">
        <ha-icon icon="mdi:chevron-${offen ? "down" : "right"}" style="--mdc-icon-size:18px;pointer-events:none"></ha-icon>
        Was kostet die Spitze — und ab wann?
      </div>`;
    if (!offen) return kopf;
    const datum = (iso) => {
      const [j, m, t] = String(iso || "").split("-");
      return j ? `${Number(t)}.${Number(m)}.${j}` : "";
    };
    const u = kosten?.umstellung || tarif?.umstellung || {};
    const anteil = (kosten?.anteil_pct || tarif?.anteil_pct || []).map(a => `${a.pct}:${100 - a.pct} ab ${a.ab}`).join(", ");
    const quelle = kosten?.quelle || tarif?.quelle || "";
    const z = [];
    if (kosten && Number.isFinite(Number(kosten.endstufe_eur))) {
      z.push(`<li>Für diese Spitze${Number(kosten.verrechnet_kw) > 0 ? ` (verrechnet ${fmtDe(Number(kosten.verrechnet_kw), 2)} kW, mindestens 2 kW)` : ""}: zur Einführung etwa <strong>${fmtDe(Number(kosten.start_eur), 2)} €</strong> im Monat (rund ${fmtDe(Number(kosten.start_satz_eur_kw_monat), 2)} € je kW, je Netzbereich ${fmtDe(Number(kosten.start_spanne_eur_kw_monat?.[0]), 2)} bis ${fmtDe(Number(kosten.start_spanne_eur_kw_monat?.[1]), 2)} €), im Endausbau bis zu <strong>${fmtDe(Number(kosten.endstufe_eur), 2)} €</strong> (${fmtDe(Number(kosten.satz_bis_eur_kw_monat), 2)} € je kW bis ${fmtDe(Number(kosten.stufe_kw), 0)} kW, ${fmtDe(Number(kosten.satz_darueber_eur_kw_monat), 2)} € darüber). Inklusive 20 % USt.</li>`);
    }
    if (u.vorgabe) {
      z.push(`<li><strong>Ab wann:</strong> Gemessen und verrechnet wird ab der Umstellung deines Netzbereichs. Der Netzbetreiber legt den Termin fest: frühestens ${datum(u.fruehestens)}, ohne eigene Meldung ${datum(u.vorgabe)}, spätestens ${datum(u.spaetestens)}. Bis dahin zahlt ein Haushalt eine Pauschale — die Spitze kostet dann noch nichts.</li>`);
    }
    if (anteil) z.push(`<li><strong>Aufteilung</strong> Leistungs- zu Arbeitspreis: ${anteil}. Je höher der Anteil, desto mehr zählt die Spitze.</li>`);
    z.push(`<li><strong>Flexible Entnahme:</strong> Für Leistung, die der Netzbetreiber zweimal täglich bis zu 2 Stunden begrenzen darf, zahlt man derzeit nur 25 % des Leistungspreises; Haushalte haben Anspruch auf diesen Tarif (E-Control, Folie 7 vom 14.10.2026).</li>`);
    return `${kopf}
      <ul style="margin:6px 0 0;padding-left:20px;font-size:12px;line-height:1.55;color:var(--secondary-text-color)">${z.join("")}</ul>
      <div style="font-size:11px;color:var(--secondary-text-color);margin-top:6px">${quelle ? `Richtwerte der E-Control (${this._escapeHtml(quelle)}), keine Tarife.` : "Keine Tarife, nur Richtwerte."} Die Beträge je Netzbereich kommen mit der Tarifverordnung (Erlass im Dezember 2026). Termine: ${this._escapeHtml(u.quelle || "")}.</div>`;
  }

  // Balken je Viertelstunde, Tag, Monat oder Jahr; die Kosten stehen im
  // Detail unter dem Diagramm. Gerüst aus _balkenRahmen wie die Einspeisung.
  _bezugChart(d) {
    const reihe = d.reihe || [];
    if (!reihe.some(r => (r.bezug || 0) > 0)) {
      const nurSumme = d.zeitraum === "heute" && (d.kennzahlen?.bezug_kwh || 0) > 0;
      return `<p style="margin:14px 0 0;font-size:13px;color:var(--secondary-text-color);text-align:center">${nurSumme
        ? VIERTELSTUNDEN_FEHLEN : "Kein Netzbezug in diesem Zeitraum."}</p>`;
    }
    const g = this._balkenRahmen(d, "bezug", Math.max(...reihe.map(r => r.bezug || 0)));
    g.reihe = reihe;
    const { n, index, stellen } = g;
    const details = {};
    let hinter = "", rects = "";
    reihe.forEach((r, i) => {
      const k = index(r, i);
      if (k < 0 || k >= n) return;
      const menge = r.bezug || 0;
      if (menge <= 0) return;
      const titel = [
        g.name(r),
        `${fmtDe(menge, stellen)} kWh bezogen`,
        r.kosten != null ? `${fmtDe(r.kosten, 2)} € Kosten` : "",
        r.kosten != null ? `${fmtDe((r.kosten / menge) * 100, 1)} ct je kWh` : "",
      ].filter(Boolean);
      details[k] = titel;
      if (k === g.auswahl) hinter += g.band(k, "var(--primary-color,#03a9f4)", 0.15, 3);
      rects += `<g><title>${this._escapeHtml(titel.join("\n"))}</title>${g.saeule(k, 0, menge, "#e53935")}</g>`;
    });
    return this._balkenSvg(g, { hinter, rects, details, leer: "Kein Bezug." });
  }

  _renderGewinnKarte() {
    const d = this._scheduleData;
    const gewinn = d && d.gewinn;
    if (!d || !d.available || !gewinn || !gewinn.mit || !gewinn.ohne) return "";
    const m = gewinn.mit, o = gewinn.ohne;
    const vorteil = Number(gewinn.vorteil) || 0;
    const stunden = Math.round(Number(gewinn.horizont_h) || 48);
    const farbe = vorteil >= 0 ? "var(--success-color,#0f9d58)" : "#e53935";
    const eur = (v) => `${v < 0 ? "−" : ""}${fmtDe(Math.abs(v), 2)}`;
    const eurSigniert = (v) => `${v < 0 ? "−" : "+"}${fmtDe(Math.abs(v), 2)}`;
    const offen = this._gewinnOpen;

    const kopf = `
      <div data-action="toggle-gewinn-karte" style="display:flex;align-items:center;gap:10px;cursor:pointer;user-select:none">
        <h3 style="margin:0;flex:1;min-width:0">
          <ha-icon icon="mdi:scale-balance" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
          Optimierungsgewinn
          <span style="font-weight:400;font-size:13px;color:var(--secondary-text-color);white-space:nowrap">(${stunden}&nbsp;h)</span>
        </h3>
        <span style="font-size:15px;font-weight:600;color:${farbe};white-space:nowrap">${eurSigniert(vorteil)}&nbsp;€</span>
        <ha-icon icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
      </div>`;
    if (!offen) return `<div class="card">${kopf}</div>`;

    // --- Kennzahl + Geld-Details -----------------------------------------
    let details = "";
    if (this._gewinnDetailsOpen) {
      // Die Zuteilungszeile zeigt, wo der Zeitvorteil herkommt: wie viel
      // der Einspeisung wirklich zum Gemeinschaftssatz vergütet wurde.
      // Nur mit aktiver Gemeinschaft — bei Spot/OeMAG ohne EEG sagt sie nichts.
      const eegAktiv = this._config?.enable_peakshare !== false
        && !!this._config?.peakshare_community;
      const quelleEeg = this._config?.eeg_demand_source || "peakshare";
      const quoteModus = quelleEeg === "quote";
      const eegZuteilung = (eegAktiv && m.eeg_kwh != null && o.eeg_kwh != null)
        ? ` Zur Gemeinschaft vergütet${quoteModus ? " (angenommene Abnahmequote)" : quelleEeg === "openadr" ? " (Abnahmequote der Gemeinschaft)" : ""}: mit Optimierung ${fmtDe(m.eeg_kwh, 1)}&nbsp;von&nbsp;${fmtDe(m.export_kwh ?? 0, 1)}&nbsp;kWh, ohne ${fmtDe(o.eeg_kwh, 1)}&nbsp;von&nbsp;${fmtDe(o.export_kwh ?? 0, 1)}&nbsp;kWh.`
        : "";
      // Kosten stehen als negative Beträge in der Tabelle, damit die
      // Summenzeile schlicht die Spaltensumme ist.
      const zeilen = [
        ["Einspeise-Erlös", m.erloes, o.erloes],
        ["Netzbezug", -m.bezug, -o.bezug],
        ["Batteriealterung", -m.alterung, -o.alterung],
        ["Endbestand (Gutschrift)", m.endbestand, o.endbestand],
        ...((Number(m.waerme) || Number(o.waerme)) ? [["Wärme (Heizstab)", m.waerme || 0, o.waerme || 0]] : []),
        ["Summe", m.summe, o.summe],
      ];
      const zellenStil = "padding:3px 10px;text-align:right;white-space:nowrap";
      const summeStil = ";font-weight:600;border-top:1px solid var(--divider-color)";
      const tabellenzeilen = zeilen.map(([label, mitWert, ohneWert], i) => {
        const zusatz = i === zeilen.length - 1 ? summeStil : "";
        return `<tr>
          <td style="padding:3px 0;white-space:nowrap${zusatz}">${label}</td>
          <td style="${zellenStil}${zusatz}">${eur(mitWert)}</td>
          <td style="${zellenStil}${zusatz}">${eur(ohneWert)}</td>
          <td style="${zellenStil}${zusatz}">${eurSigniert(mitWert - ohneWert)}</td>
        </tr>`;
      }).join("");
      details = `
        <div style="overflow-x:auto;margin-top:8px">
          <table style="border-collapse:collapse;font-size:12px;color:var(--primary-text-color)">
            <thead><tr style="color:var(--secondary-text-color)">
              <th style="text-align:left;font-weight:400;padding:3px 0">in €</th>
              <th style="text-align:right;font-weight:400;padding:3px 10px">mit</th>
              <th style="text-align:right;font-weight:400;padding:3px 10px">ohne</th>
              <th style="text-align:right;font-weight:400;padding:3px 10px">Differenz</th>
            </tr></thead>
            <tbody>${tabellenzeilen}</tbody>
          </table>
        </div>
        <p style="margin:8px 0 0;font-size:12px;color:var(--secondary-text-color)">
          Bewertet mit den echten Tarifen, je Viertelstunde: den
          Gemeinschaftssatz gibt es nur für Energie, die die Gemeinschaft
          laut Bedarfsprognose auch aufnimmt — der Rest geht zum Basistarif
          bzw. Börsenpreis an den Restabnehmer.${eegZuteilung}
          Gezählt werden die nächsten ${stunden}&nbsp;h: mindestens 24, dann bis
          Mitternacht, damit jeder Tag ganz drin ist (der Puffer des Heizstabs
          nimmt je Tag nur eine bestimmte Wärme auf). Weiter draußen ist der
          Geldwert eines Slots mehr Prognose als Plan. Das Diagramm zeigt den
          ganzen gerechneten Fahrplan.
          Endbestand: Restenergie über dem Mindest-Ladestand am Ende dieser
          ${stunden}&nbsp;h (mit Optimierung ${fmtDe(m.rest_kwh ?? 0, 1)}&nbsp;kWh,
          ohne ${fmtDe(o.rest_kwh ?? 0, 1)}&nbsp;kWh), gutgeschrieben mit dem
          Basistarif abzüglich Wandlungsverlust und Alterung${gewinn.endbestand_tarif != null ? ` (${fmtDe(Number(gewinn.endbestand_tarif) * 100, 2)}&nbsp;ct/kWh)` : ""}.
          Der Standardbetrieb muss denselben Ladestand erreichen wie der
          Fahrplan — sonst verglichen die Pläne ungleiche Endzustände, und der
          Fahrplan müsste sich anrechnen lassen, dass er die Nacht danach aus
          dem Netz deckt.
        </p>`;
    }
    const kennzahl = `
      <div style="margin-top:10px">
        <div data-action="toggle-gewinn-details" style="display:flex;align-items:flex-start;gap:8px;cursor:pointer;user-select:none">
          <div style="flex:1;min-width:0">
            <div style="font-size:14px;font-weight:500">Optimierung bringt voraussichtlich
              <span style="color:${farbe};white-space:nowrap">${eurSigniert(vorteil)}&nbsp;€</span>
              in ${stunden}&nbsp;h gegenüber Standardbetrieb</div>
            <div style="font-size:12px;color:var(--secondary-text-color);margin-top:2px">Erwarteter Mehrerlös auf Prognosebasis — kein Messwert.</div>
          </div>
          <ha-icon icon="mdi:chevron-${this._gewinnDetailsOpen ? "up" : "down"}" style="--mdc-icon-size:22px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
        </div>
        ${details}
      </div>`;

    // --- Diagramm: das unoptimierte Einspeisemuster -----------------------
    const alleSlots = d.slots || [];
    const alleRef = d.referenz_slots || [];
    let chart = "";
    if (alleSlots.length && alleRef.length) {
      const schmal = !!this._narrow;
      const planStunden = Number(this._schedPlanRange) || 48;
      const planEnde = new Date(alleSlots[0].t).getTime() + planStunden * 3600000;
      const slots = alleSlots.filter(s => new Date(s.t).getTime() <= planEnde);
      const refSlots = alleRef.filter(s => new Date(s.t).getTime() <= planEnde);
      const resMs = Math.max(1, Number(d.time_res_min) || 15) * 60000;
      const slotT = slots.map(s => new Date(s.t).getTime());
      const refT = refSlots.map(s => new Date(s.t).getTime());
      const t0 = slotT[0];
      const t1 = slotT[slotT.length - 1] + resMs;
      const span = Math.max(resMs, t1 - t0);
      const W = this._cw("gewinn");
      const fsAchse = schmal ? 10 : 12;
      const fsKlein = schmal ? 10 : 11;
      const padL = schmal ? 30 : 44, padT = 14;
      // Einspeisepreis bei Quelle „Spotpreis": Linie im Leistungsfeld mit
      // rechter ct-Achse — wie im Optimierungsplan.
      const preise = slots.map(sl => sl.feedin_price).filter(v => v != null);
      const pMin = preise.length ? Math.min(...preise) : 0;
      const pMax = preise.length ? Math.max(...preise) : 0;
      const preisImFeld = (this._config?.schedule_feedin_source || "manual") === "spot"
        && preise.length > 0 && pMax - pMin > 0.0005;
      const padR = preisImFeld ? (schmal ? 34 : 46) : (schmal ? 8 : 16);
      const plotW = W - padL - padR;
      const plotH = schmal ? 150 : 200;
      const socTop = padT + plotH + 34;
      const socH = schmal ? 52 : 70;
      const socBottom = socTop + socH;
      const H = socBottom + (schmal ? 32 : 35);

      let maxPos = 0.5, maxNeg = 0.5;
      const messen = (v) => {
        if (v == null || !isFinite(v)) return;
        if (v > maxPos) maxPos = v;
        if (-v > maxNeg) maxNeg = -v;
      };
      slots.forEach(s => {
        for (const key of ["PV", "consumption", "grid_p"]) messen(s[key] ?? 0);
        messen(s.battery_p == null ? null : -s.battery_p);
      });
      refSlots.forEach(s => {
        messen(s.grid_p ?? 0);
        messen(s.battery_p == null ? null : -s.battery_p);
      });
      const halbeKw = (v) => Math.ceil(v * 1.05 * 2) / 2;
      maxPos = halbeKw(maxPos);
      maxNeg = halbeKw(maxNeg);
      const negAnteil = Math.min(0.5, maxNeg / (maxPos + maxNeg));
      const zeroY = padT + plotH * (1 - negAnteil);
      const x = (t) => padL + (plotW * (t - t0)) / span;
      const xw = (ms) => (plotW * ms) / span;
      const y = (kw) => kw >= 0
        ? zeroY - (kw / maxPos) * (zeroY - padT)
        : zeroY + (-kw / maxNeg) * (padT + plotH - zeroY);
      const ys = (pct) => socTop + socH * (1 - Math.max(0, Math.min(100, pct)) / 100);

      let grid = "";
      for (const kw of [maxPos, maxPos / 2, 0, -maxNeg / 2, -maxNeg]) {
        const yy = y(kw);
        grid += `<line x1="${padL}" y1="${yy.toFixed(1)}" x2="${W - padR}" y2="${yy.toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="${kw === 0 ? 1.4 : 0.7}"/>`;
        grid += `<text x="${padL - 5}" y="${(yy + 3.5).toFixed(1)}" text-anchor="end" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${fmtDe(kw, 1)}</text>`;
      }
      const stepH = xw(6 * 3600000) >= 55 ? 6 : 12;
      let xLabels = "";
      const marke = new Date(t0);
      marke.setMinutes(0, 0, 0);
      while (marke.getHours() % stepH !== 0 || marke.getTime() < t0) {
        marke.setHours(marke.getHours() + 1);
      }
      for (let dt = marke; dt.getTime() <= t1; dt.setHours(dt.getHours() + stepH)) {
        const px = x(dt.getTime()).toFixed(1);
        const mitternacht = dt.getHours() === 0;
        xLabels += `<line x1="${px}" y1="${padT}" x2="${px}" y2="${socBottom.toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="${mitternacht ? 1 : 0.7}" stroke-dasharray="2 3"/>`;
        xLabels += `<text x="${px}" y="${(socBottom + 14).toFixed(1)}" text-anchor="middle" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${String(dt.getHours()).padStart(2, "0")}:00</text>`;
        if (mitternacht) {
          const datum = schmal
            ? dt.toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" })
            : dt.toLocaleDateString("de-DE", { weekday: "short", day: "2-digit", month: "2-digit" });
          xLabels += `<text x="${px}" y="${(socBottom + 27).toFixed(1)}" text-anchor="middle" font-size="${fsKlein}" fill="var(--secondary-text-color,#727272)">${datum}</text>`;
        }
      }

      const minSoc = Number(d.min_soc_pct ?? 0);
      let socGrid = `<text x="${padL}" y="${(socTop - 10).toFixed(1)}" font-size="${fsKlein}" fill="var(--secondary-text-color,#727272)">Ladestand (%) — Standardbetrieb</text>`;
      if (minSoc > 0) {
        socGrid += `<line x1="${padL}" y1="${ys(minSoc).toFixed(1)}" x2="${W - padR}" y2="${ys(minSoc).toFixed(1)}" stroke="#e53935" stroke-width="1" stroke-dasharray="4 3" stroke-opacity="0.8"/>`;
      }
      [0, 50, 100].forEach(pct => {
        socGrid += `<line x1="${padL}" y1="${ys(pct).toFixed(1)}" x2="${W - padR}" y2="${ys(pct).toFixed(1)}" stroke="var(--divider-color,#e0e0e0)" stroke-width="0.7"/>`;
        socGrid += `<text x="${padL - 5}" y="${(ys(pct) + 3.5).toFixed(1)}" text-anchor="end" font-size="${fsAchse}" fill="var(--secondary-text-color,#727272)">${pct}</text>`;
      });

      let preisFeld = "";
      if (preisImFeld) {
        const yPreis = (v) =>
          padT + 4 + (plotH - 8) * (1 - (v - pMin) / (pMax - pMin));
        const preisMarken = [pMax, (pMax + pMin) / 2, pMin];
        preisMarken.forEach((wert, i) => {
          preisFeld += `<text x="${(W - padR + 4).toFixed(1)}" y="${(yPreis(wert) + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsAchse}" fill="#d81b60">${fmtDe(wert * 100, 1)}${i === 0 ? " ct" : ""}</text>`;
        });
        if (pMin < 0 && pMax > 0) {
          preisFeld += `<line x1="${padL}" y1="${yPreis(0).toFixed(1)}" x2="${W - padR}" y2="${yPreis(0).toFixed(1)}" stroke="#d81b60" stroke-width="1" stroke-dasharray="4 3" stroke-opacity="0.4"/>`;
          preisFeld += `<text x="${(W - padR + 4).toFixed(1)}" y="${(yPreis(0) + 3.5).toFixed(1)}" text-anchor="start" font-size="${fsAchse}" fill="#d81b60">0</text>`;
        }
        let preisPfad = "";
        slots.forEach((s, i) => {
          if (s.feedin_price == null) return;
          preisPfad += `${preisPfad ? "L" : "M"}${x(slotT[i]).toFixed(1)},${yPreis(s.feedin_price).toFixed(1)}`;
        });
        preisFeld += `<path d="${preisPfad}" fill="none" stroke="#d81b60" stroke-width="1.8"/>`;
      }

      // PV-Fläche und Prognose-Linien aus den Plan-Slots — dieselben
      // Prognosen gelten für beide Pläne.
      let pvArea = `M${x(slotT[0]).toFixed(1)},${y(0).toFixed(1)}`;
      slots.forEach((s, i) => { pvArea += `L${x(slotT[i]).toFixed(1)},${y(s.PV ?? 0).toFixed(1)}`; });
      pvArea += `L${x(slotT[slots.length - 1]).toFixed(1)},${y(0).toFixed(1)}Z`;
      const planPfad = (key) => {
        let out = "";
        slots.forEach((s, i) => {
          const v = s[key];
          if (v == null) return;
          out += `${out ? "L" : "M"}${x(slotT[i]).toFixed(1)},${y(v).toFixed(1)}`;
        });
        return out;
      };
      const refLinie = (werte, yFn) => {
        let out = "";
        werte.forEach((v, i) => {
          if (v == null) return;
          out += `${out ? "L" : "M"}${x(refT[i]).toFixed(1)},${yFn(v).toFixed(1)}`;
        });
        return out;
      };
      // Batterie-Balken wie im Plan-Diagramm gebündelt (positiv = laden).
      const slotPx = xw(resMs);
      const bucket = Math.max(1, Math.ceil(4.5 / Math.max(0.1, slotPx)));
      const bucketMs = bucket * resMs;
      const barW = Math.max(1, xw(bucketMs) - 0.6);
      const mittel = (werte) => {
        const gute = werte.filter(v => v != null && isFinite(v));
        return gute.length ? gute.reduce((a, b) => a + b, 0) / gute.length : null;
      };
      const refBat = refSlots.map(s => (s.battery_p == null ? null : -s.battery_p));
      let refBars = "";
      for (let i = 0; i < refSlots.length; i += bucket) {
        const v = mittel(refBat.slice(i, i + bucket));
        if (v == null || Math.abs(v) < 0.001) continue;
        const yTop = v > 0 ? y(v) : y(0);
        const h = Math.abs(y(v) - y(0));
        refBars += `<rect x="${(x(refT[i] + (bucketMs - resMs) / 2) - barW / 2).toFixed(1)}" y="${yTop.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(0.6, h).toFixed(1)}" fill="${v > 0 ? "#1e88e5" : "#ef6c00"}" fill-opacity="0.55"/>`;
      }

      const legende = [
        ["#fbc02d", "PV (Prognose)"],
        ["#616161", "Verbrauch (Prognose)"],
        ["#43a047", "Netz ohne Optimierung"],
        ...(preisImFeld ? [["#d81b60", "Einspeisepreis (Börse)"]] : []),
        ["#1e88e5", "Batterie laden"],
        ["#ef6c00", "Batterie entladen"],
      ].map(([c, label]) =>
        `<span style="display:inline-flex;align-items:center;gap:5px;margin-right:14px;font-size:12px;color:var(--secondary-text-color);white-space:nowrap">
           <span style="width:11px;height:11px;border-radius:2px;background:${c};display:inline-block;flex-shrink:0"></span>${label}
         </span>`
      ).join("");

      chart = `
        <div style="margin-top:14px">
          <p style="margin:0 0 6px;font-size:12px;color:var(--secondary-text-color)">
            So sähe die Einspeisung ohne Optimierung aus — simuliertes
            Standardverhalten über dieselben Prognosen: PV-Überschuss lädt
            zuerst die Batterie, ein Defizit entlädt sie bis zum
            Mindest-Ladestand. Gleiche Achsen wie im Optimierungsplan.
          </p>
          <div style="margin-bottom:6px">${legende}</div>
          <div class="sched-chart-card">
            <div class="sched-scroll">
              <svg data-cw="gewinn" viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">
                ${grid}${socGrid}${xLabels}${preisFeld}
                <path d="${pvArea}" fill="#fbc02d" fill-opacity="0.18"/>
                ${refBars}
                <path d="${planPfad("PV")}" fill="none" stroke="#fbc02d" stroke-width="1.8"/>
                <path d="${planPfad("consumption")}" fill="none" stroke="#616161" stroke-width="1.5" stroke-dasharray="4 3"/>
                <path d="${refLinie(refSlots.map(s => s.grid_p), y)}" fill="none" stroke="#43a047" stroke-width="2"/>
                <path d="${refLinie(refSlots.map(s => s.soc), ys)}" fill="none" stroke="#7cb342" stroke-width="2"/>
              </svg>
            </div>
          </div>
        </div>`;
    }

    return `<div class="card">${kopf}${kennzahl}${chart}</div>`;
  }


  _escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, ch => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
    ));
  }

  async _loadMoreActivity() {
    if (this._activityLoadingMore || !this._activityHasMore) return;
    this._activityLoadingMore = true;
    this._render();
    try {
      const result = await this._hass.callWS({
        type: "eeg_optimizer/get_activity_log",
        offset: this._activityLog.length,
        limit: 100,
      });
      this._activityLog = this._activityLog.concat(result?.entries || []);
      this._activityTotal = result?.total || this._activityTotal;
      this._activityHasMore = result?.has_more || false;
    } catch (e) {
      console.error("Failed to load more activity:", e);
    }
    this._activityLoadingMore = false;
    this._render();
  }

  // Live-Abo des Aktivitätsprotokolls. Es darf immer nur EIN Abo Einträge
  // anhängen — sonst erscheint jeder Eintrag doppelt oder dreifach (Daniel,
  // 26.10.2026). Jede Anmeldung bekommt eine Generation; Callback, Bestätigung
  // und Fehler einer älteren Generation bewirken nichts mehr, und ein Abo, das
  // erst nach seiner Ablösung bestätigt wird, meldet sich selbst wieder ab.
  // set hass ruft das bei jeder Zustandsänderung auf, solange _activityUnsub
  // leer ist — die Sperre _activitySubPending hält das bis zur Antwort auf.
  // Darf jetzt (wieder) angemeldet werden? Nein für Nicht-Admins: HA erlaubt
  // ihnen subscribe_events nur für die Ereignisse seiner SUBSCRIBE_ALLOWLIST,
  // lehnt mit „unauthorized“ ab und schreibt je Versuch eine ERROR-Zeile ins
  // HA-Log. Eine Ablehnung gilt je Verbindung; andere Fehler warten mit
  // Verdopplung, statt beim nächsten hass-Update (mehrmals pro Sekunde)
  // gleich wieder zu fragen.
  _aktivitaetAboMoeglich() {
    if (this._hass?.user?.is_admin === false) return false;
    const conn = this._hass?.connection;
    if (conn && this._activityAboVerweigert === conn) return false;
    return Date.now() >= (this._activityAboNaechsterVersuch || 0);
  }

  _subscribeActivityEvents() {
    // Abgehängtes Panel: connectedCallback lädt neu und meldet dann an
    if (!this.isConnected) return;
    if (!this._aktivitaetAboMoeglich()) return;
    if (this._activitySubPending
        && Date.now() - this._activitySubSeit < AKTIVITAET_ABO_TIMEOUT_MS) return;
    // Hängt eine Anmeldung zu lange (Socket weg, Antwort kommt nie), wird sie
    // hier abgelöst — eine späte Bestätigung löst sie dann selbst wieder.
    this._unsubscribeActivityEvents();
    const conn = this._hass?.connection;
    if (!conn) return;
    const gen = this._activitySubGen;
    this._activitySubPending = true;
    this._activitySubSeit = Date.now();
    try {
      conn.subscribeEvents((ev) => {
        if (gen !== this._activitySubGen) return;
        try {
          if (ev.data) this._aktivitaetEintragen(ev.data);
        } catch (err) {
          console.warn("EEG: error in activity event handler:", err);
        }
      }, "eeg_optimizer_activity").then(unsub => {
        if (gen !== this._activitySubGen) {
          aboLoesen(unsub);
          return;
        }
        this._activitySubPending = false;
        this._activityUnsub = unsub;
        this._activityAboWartezeit = 0;
        this._activityAboNaechsterVersuch = 0;
      }).catch((err) => {
        if (gen !== this._activitySubGen) return;
        this._activitySubPending = false;
        if (err?.code === "unauthorized") {
          // Nicht noch einmal fragen, solange diese Verbindung lebt.
          this._activityAboVerweigert = conn;
          console.info("EEG: activity subscription refused (no admin), no live entries");
          return;
        }
        const warte = Math.min(Math.max(5000, (this._activityAboWartezeit || 0) * 2), 300000);
        this._activityAboWartezeit = warte;
        this._activityAboNaechsterVersuch = Date.now() + warte;
        console.warn(`EEG: activity subscription failed, retry in ${Math.round(warte / 1000)} s:`, err);
      });
    } catch (err) {
      console.warn("EEG: could not subscribe to activity events:", err);
      this._activitySubPending = false;
    }
  }

  // Beendet das laufende Abo und macht jede noch offene Anmeldung ungültig.
  _unsubscribeActivityEvents() {
    this._activitySubGen = (this._activitySubGen || 0) + 1;
    this._activitySubPending = false;
    const unsub = this._activityUnsub;
    this._activityUnsub = null;
    if (unsub) aboLoesen(unsub);
  }

  _aktivitaetEintragen(eintrag) {
    // Prepend new event (newest first)
    this._activityLog.unshift(eintrag);
    this._activityTotal += 1;
    if (this._activityNachzuegler) this._activityNachzuegler.push(eintrag);
    this._render();
  }

  /* ── Async data loading ───────────────────────── */

  async _checkPrerequisites() {
    this._wizardLoading = true;
    this._render();
    try {
      this._prerequisites = await this._hass.callWS({
        type: "eeg_optimizer/check_prerequisites",
      });
    } catch (err) {
      console.error("Failed to check prerequisites:", err);
      this._prerequisites = {
        huawei_solar: false,
        solcast_solar: false,
        forecast_solar: false,
      };
    }
    // Auto-select inverter type: first detected (alphabetically by label)
    const p = this._prerequisites;
    if (p) {
      const detected = [
        p.fronius && { key: "fronius_gen24", label: "Fronius" },
        p.huawei_solar && { key: "huawei_sun2000", label: "Huawei" },
        p.kostal_plenticore && { key: "kostal_plenticore", label: "Kostal" },
        p.sma && { key: "sma_smart_energy", label: "SMA" },
        p.sigen && { key: "sigenergy_sigenstor", label: "Sigenergy" },
        p.solax_modbus && { key: "solax_gen4", label: "SolaX" },
        p.victron_gx && { key: "victron_ess", label: "Victron" },
      ].filter(Boolean)
        .filter((inv) => istWaehlbarerWr(inv.key))
        .sort((a, b) => a.label.localeCompare(b.label));
      if (detected.length > 0) {
        this._wizardData.inverter_type = detected[0].key;
      }
      // Auto-select forecast source — always prefer Solcast when installed
      if (p.solcast_solar) {
        this._wizardData.forecast_source = "solcast_solar";
        this._applyForecastDefaults("solcast_solar");
      } else if (p.forecast_solar) {
        this._wizardData.forecast_source = "forecast_solar";
        this._applyForecastDefaults("forecast_solar");
      } else if (this._wizardData.forecast_source !== "eigen") {
        // Keine Prognose-Integration installiert: die eigene Berechnung
        // braucht keine — sie ist dann der Weg ohne Umweg.
        this._wizardData.forecast_source = "eigen";
        this._applyForecastDefaults("eigen");
      }
    }

    this._wizardLoading = false;
    this._render();
  }

  async _detectSensors() {
    this._wizardLoading = true;
    this._render();
    try {
      const anfrage = { type: "eeg_optimizer/detect_sensors" };
      // Victron steht in der Erkennung hinter Huawei/SolaX/Sigenergy — den
      // gewählten Typ mitgeben, sonst fehlt bei einer zweiten geladenen
      // Integration die Prüfung des GX-Geräts.
      if (this._wizardData.inverter_type) anfrage.inverter_type = this._wizardData.inverter_type;
      this._detectedSensors = await this._hass.callWS(anfrage);
      if (this._detectedSensors.detected && this._detectedSensors.sensors) {
        // Pre-fill detected sensors only if user hasn't already chosen values
        const sensors = this._detectedSensors.sensors;
        // Huawei Master/Slave (≥2 Batteriegeräte): SOC + Kapazität laufen über
        // die Driver-Combined-Sensoren — den Einzelsensor nicht eintragen,
        // sonst untergräbt das den Combined-Save-Pfad.
        const huaweiDevices = this._detectedSensors.huawei_device_ids || [];
        const isHuaweiMulti = huaweiDevices.length >= 2;
        const skipKeys = isHuaweiMulti
          ? new Set(["battery_soc_sensor", "battery_capacity_sensor"])
          : new Set();
        for (const [key, val] of Object.entries(sensors)) {
          if (skipKeys.has(key)) continue;
          if (!this._wizardData[key]) {
            this._wizardData[key] = val;
          }
        }
        if (
          this._detectedSensors.huawei_device_id &&
          !this._wizardData.huawei_device_id
        ) {
          this._wizardData.huawei_device_id =
            this._detectedSensors.huawei_device_id;
        }
        // Multi-Device-Liste immer übernehmen (steuert alle Batterien).
        if (huaweiDevices.length) {
          this._wizardData.huawei_device_ids = huaweiDevices;
        }
        // Huawei: auto-erkannte Multi-Inverter-Sensoren IMMER übernehmen — für
        // diese gibt es kein manuelles Wizard-Feld, daher dürfen veraltete/
        // falsche Werte (z. B. ein zuvor erkannter LUNA-Sensor) überschrieben
        // werden, sobald die korrekte Erkennung sie liefert.
        if (isHuaweiMulti) {
          for (const key of ["pv_power_sensor_2", "battery_power_sensor_2"]) {
            if (sensors[key]) this._wizardData[key] = sensors[key];
          }
        }
        // Modbus-Host aus der Quell-Integration (fronius / kostal_plenticore /
        // sma) vorbefüllen — deren Config-Entry kennt die Geräteadresse
        // bereits, der Nutzer muss sie nicht erneut abtippen. Nur wenn das
        // Feld noch leer ist, damit eine bewusste Eingabe erhalten bleibt.
        for (const key of ["fronius_modbus_host", "kostal_modbus_host", "sma_modbus_host"]) {
          if (this._detectedSensors[key] && !this._wizardData[key]) {
            this._wizardData[key] = this._detectedSensors[key];
          }
        }
        // SolaX-Steuer-Entities: Server löst sie per Suffix-Scan auf (auch bei
        // neueren solax_modbus-Versionen mit Mode-Suffixen wie _mode_1_7) —
        // daher direkt übernehmen, ohne solax_prefix vorauszusetzen.
        const solaxKeys = [
          "solax_remotecontrol_power_control",
          "solax_remotecontrol_active_power",
          "solax_remotecontrol_autorepeat_duration",
          "solax_remotecontrol_duration",
          "solax_remotecontrol_trigger",
          "solax_selfuse_discharge_min_soc",
        ];
        for (const key of solaxKeys) {
          if (this._detectedSensors[key] && !this._wizardData[key]) {
            this._wizardData[key] = this._detectedSensors[key];
          }
        }
        // Sigenergy-Steuer-Entities: Server löst sie über die Entity-Registry
        // auf (auch deaktivierte) — direkt übernehmen.
        for (const key of ["sigen_remote_ems_switch", "sigen_remote_ems_mode",
          "sigen_ess_max_charging_limit", "sigen_ess_max_discharging_limit",
          "sigen_ess_discharge_cut_off_soc", "sigen_ess_backup_soc"]) {
          if (this._detectedSensors[key] && !this._wizardData[key]) {
            this._wizardData[key] = this._detectedSensors[key];
          }
        }
      }
    } catch (err) {
      console.error("Failed to detect sensors:", err);
      this._detectedSensors = { detected: false, sensors: {} };
    }
    this._wizardLoading = false;
    this._render();
  }

  async _ensureEntityPicker() {
    // We use our own autocomplete, no HA component loading needed
  }

  _applyForecastDefaults(source, d = this._wizardData) {
    // Zielobjekt: der Assistent oder die Einstellungen (Quellenwechsel).
    if (source === "eigen") {
      // Eigene Berechnung: Die Solcast-Sensoren bleiben stehen — der
      // Prognosevergleich und der geliehene p10 lesen genau sie, und seit
      // 2.1.69 nur noch die eingetragenen. Bis dahin leerte der Wechsel alle
      // (Grünbach, Traun). Leere Felder füllt die Erkennung, soweit es die
      // Sensoren gibt. Eine erste Fläche wird vorbelegt, damit die Tabelle
      // nicht leer startet — mit der PV-Spitze, wenn sie schon bekannt ist.
      this._solcastErkennen(d, true);
      if (!Array.isArray(d.pv_flaechen) || d.pv_flaechen.length === 0) {
        d.pv_flaechen = [this._neueFlaeche(d)];
      }
      if (d.pv_verluste_pct == null || d.pv_verluste_pct === "") {
        d.pv_verluste_pct = 14;
      }
      return;
    }
    if (source === "solcast_solar") {
      this._solcastErkennen(d, false);
    } else {
      d.forecast_remaining_entity =
        FORECAST_SOLAR_DEFAULTS.forecast_remaining_entity;
      d.forecast_tomorrow_entity =
        FORECAST_SOLAR_DEFAULTS.forecast_tomorrow_entity;
      d.forecast_today_entity = "";
      d.forecast_day3_entity = "";
      d.forecast_day4_entity = "";
      d.forecast_day5_entity = "";
      d.forecast_day6_entity = "";
      d.forecast_day7_entity = "";
    }
  }

  _solcastErkennen(d, nurLeere) {
    // Solcast-Sensoren über die deutschen Standardnamen erkennen. Gespiegelte
    // Sensoren einer anderen Instanz (Plattform remote_homeassistant) zählen
    // nie — hass.entities kennt die Plattform. nurLeere: nur leere Felder
    // füllen und nur mit Sensoren, die es gibt. Englische Namen füllt die
    // Migration auf v30 über die unique_id.
    const states = this._hass?.states || {};
    const plattform = (id) => this._hass?.entities?.[id]?.platform;
    const echt = (id) => !!states[id] && (plattform(id) === undefined || plattform(id) === "solcast_solar");
    const setze = (k, id) => {
      if (nurLeere && (String(d[k] || "").trim() || !id)) return;
      d[k] = id;
    };
    const pick = (candidates) => candidates.find(echt) || (nurLeere ? "" : candidates[0]);
    setze("forecast_remaining_entity", pick(SOLCAST_DEFAULTS_CANDIDATES.forecast_remaining_entity));
    setze("forecast_tomorrow_entity", pick(SOLCAST_DEFAULTS_CANDIDATES.forecast_tomorrow_entity));
    // Heute und Tag 3–7 über das Präfix des Morgen-Sensors
    const morgen = d.forecast_tomorrow_entity || SOLCAST_DEFAULTS_CANDIDATES.forecast_tomorrow_entity[0];
    const prefix = morgen.replace(/morgen$/, "");
    // Handle old "fuer_" prefix — tag sensors don't have "fuer_"
    const tagPrefix = prefix.endsWith("fuer_") && !states[prefix + "tag_3"]
      ? prefix.replace(/fuer_$/, "") : prefix;
    const tryFind = (id) => echt(id) ? id : "";
    setze("forecast_today_entity", tryFind(tagPrefix + "heute"));
    for (const n of [3, 4, 5, 6, 7]) setze(`forecast_day${n}_entity`, tryFind(tagPrefix + `tag_${n}`));
  }

  /* ── Hass / panel setters ─────────────────────── */

  set hass(hass) {
    try {
      this._setHassInner(hass);
    } catch (err) {
      console.error("EEG Energy Optimizer: error in set hass():", err);
    }
  }

  _setHassInner(hass) {
    const firstLoad = this._hass === null;
    const oldHass = this._hass;
    this._hass = hass;
    this._lastHassUpdate = Date.now();

    if (firstLoad) {
      this._loadConfigWithRetry();
      return;
    }

    // Detect reconnect: if we lost connection and hass is back, reload
    if (!this._initialized && !this._loadConfigPending) {
      this._loadConfigWithRetry();
      return;
    }

    // Detect connection object change (HA reconnect after network switch)
    if (oldHass && hass && oldHass.connection !== hass.connection) {
      console.info("EEG Energy Optimizer: connection changed (network switch?), reloading");
      // Das alte Abo abmelden, nicht nur vergessen: Ist der alte Socket noch
      // offen, liefert er sonst jeden Eintrag ein zweites Mal.
      this._unsubscribeActivityEvents();
      this._loadConfigPending = false;
      this._loadConfigWithRetry();
      return;
    }

    // Recover silently-dead activity subscription
    if (this._setupComplete && !this._activityUnsub && this._initialized
        && this._aktivitaetAboMoeglich()) {
      console.info("EEG Energy Optimizer: activity subscription missing, re-subscribing");
      this._subscribeActivityEvents();
    }

    // Update entity pickers in shadow DOM with new hass
    if (this._view === "wizard") {
      const pickers = this._shadow.querySelectorAll("ha-entity-picker");
      pickers.forEach((p) => (p.hass = hass));
    }

    // Recover from blank panel (View Transition may wipe or corrupt shadow DOM)
    // Check for the .content div — every successful render produces one.
    if (this._initialized && this._shadow) {
      if (!this._shadow.querySelector(".content")) {
        this._render();
        return;
      }
    }

    // Selective re-render for dashboard: only if watched entities changed
    if (oldHass && this._view === "dashboard") {
      let changed = false;
      const watchList = [...(this._watchedEntities || DEFAULT_WATCHED)];
      if (this._config?.battery_soc_sensor) watchList.push(this._config.battery_soc_sensor);
      // Watch Solcast/Forecast.Solar original sensors for PV chart updates
      const fTomorrow = this._config?.forecast_tomorrow_entity;
      if (fTomorrow && fTomorrow.includes("solcast")) {
        const pfx = fTomorrow.replace(/morgen$/, "");
        ["heute", "morgen", "tag_3", "tag_4", "tag_5", "tag_6", "tag_7"].forEach(s => watchList.push(pfx + s));
      } else if (fTomorrow && fTomorrow.includes("energy_production")) {
        const pfx = fTomorrow.replace(/tomorrow$/, "");
        ["today", "tomorrow"].forEach(s => watchList.push(pfx + s));
      }
      for (const eid of watchList) {
        if (oldHass.states[eid] !== hass.states[eid]) {
          changed = true;
          break;
        }
      }
      if (changed) {
        const now = Date.now();
        // Fahrplan periodisch nachladen (max. alle 60 s) — Quelle für die
        // Fahrplan-Karte und die Job-Laufzeiten in der Statuskarte.
        if (now - this._lastScheduleReload > 60000) {
          this._lastScheduleReload = now;
          this._loadSchedule();
          // Der Verlauf waechst mit der Zeit; die eigene Frist in
          // _loadScheduleHistory verhindert Abfragen im Leerlauf.
          if (this._scheduleOpen) this._loadScheduleHistory();
        }
        // PeakShare-Cache-Alter gelegentlich auffrischen (max. alle 5 min)
        if (this._peakshareAktiv() &&
            now - this._lastPeakshareReload > 300000) {
          this._lastPeakshareReload = now;
          this._loadPeakShareData();
        }
        this._render();
      }
    }

    // Einstellungen: kein Neurendern der Seite (ungespeicherte Eingaben,
    // Fokus) — nur die Testbetrieb-Karte im Reiter Wallbox zieht nach.
    if (oldHass && this._view === "settings") {
      const eid = this._entityIds?.auto_status;
      if (eid && oldHass.states?.[eid] !== hass?.states?.[eid]) {
        this._autoTestbetriebAktualisieren();
      }
    }
  }

  set panel(panel) {
    this._panel = panel;
  }

  set narrow(narrow) {
    const vorher = this._narrow;
    this._narrow = narrow;
    if (!!vorher !== !!narrow) this._ansichtsPrefsLaden();
    this._render();
  }

  // Zwei Voreinstellungen unterscheiden sich zwischen Handy und Desktop:
  // Am Handy zeigt die Statuskarte das Flussbild — es ist dort die
  // uebersichtlichste Darstellung — und der Fahrplan startet zugeklappt,
  // weil er sonst zwei Drittel des Bildschirms belegt, bevor irgendetwas
  // anderes kommt. Beides wird je Ansichtsbreite getrennt gemerkt, damit
  // eine Wahl am Desktop die am Handy nicht ueberschreibt.
  _ansichtsPrefsLaden() {
    if (this._narrow) {
      this._statusViewVariant = this._loadPref("status_view_variant_narrow", "flow", ["values", "flow"]);
      this._scheduleOpen = this._loadPref("schedule_open_narrow", "0", ["0", "1"]) === "1";
    } else {
      this._statusViewVariant = this._loadPref("status_view_variant", "values", ["values", "flow"]);
      this._scheduleOpen = this._loadPref("schedule_open", "1", ["0", "1"]) === "1";
    }
  }

  async _loadConfigWithRetry(attempt = 0) {
    if (this._loadConfigPending) return;
    this._loadConfigPending = true;
    try {
      await this._loadConfig();
    } catch (_) {
      // Retry up to 5 times with increasing delay (2s, 4s, 6s, 8s, 10s)
      if (attempt < 5) {
        this._loadConfigPending = false;
        const delay = (attempt + 1) * 2000;
        console.warn(`EEG Energy Optimizer: config load failed, retry ${attempt + 1}/5 in ${delay}ms`);
        setTimeout(() => this._loadConfigWithRetry(attempt + 1), delay);
        return;
      }
      console.error("EEG Energy Optimizer: config load failed after 5 retries");
    }
    this._loadConfigPending = false;
  }

  async _loadConfig() {
    try {
      const result = await this._hass.callWS({
        type: "eeg_optimizer/get_config",
      });
      this._config = result;
      this._setupComplete = !!result.setup_complete;
      await this._resolveEntityIds();
    } catch (err) {
      if (err.code === "not_configured") {
        this._setupComplete = false;
      } else {
        // Connection error — rethrow so retry logic kicks in
        throw err;
      }
      this._config = null;
    }
    if (this._setupComplete) {
      // Telemetrie-Status laden (Community-Statistik). Fire-and-forget — Fehler dürfen
      // den Settings-Load nicht blockieren.
      this._hass.callWS({ type: "eeg_optimizer/telemetry_get_status" })
        .then(s => { this._telemetryStatus = s; this._render(); })
        .catch(err => {
          console.warn("EEG Optimizer: telemetry status load failed", err);
          this._telemetryStatus = { configured: false, enabled: false, registered: false };
          this._render();
        });
    }

    this._initialized = true;
    this._render();

    // Load activity log, schedule, and subscribe to live events
    if (this._setupComplete) {
      this._loadActivityLog();
      // Fahrplan sofort laden — die Statuskarte zeigt daraus die Laufzeit
      // des Rechen-Jobs, ohne dass die Fahrplan-Karte offen sein muss.
      this._loadSchedule();
      // Steht die Karte schon offen, den gewählten Verlauf gleich mitholen —
      // sonst stünde dort bis zum ersten Zyklus „Kein Verlauf geladen".
      if (this._scheduleOpen) this._loadScheduleHistory();
      if (this._peakshareAktiv()) {
        this._loadPeakShareData();
      }
      // Re-subscribe if previous subscription was lost (e.g. after reconnect)
      if (!this._activityUnsub) {
        this._subscribeActivityEvents();
      }
    }
  }

  async _resolveEntityIds() {
    if (!this._config?.entry_id) return;

    // Die Registry ist die einzige verlässliche Quelle: HA bildet die entity_id
    // aus dem Anzeigenamen, nicht aus der unique_id. Schlägt der Befehl fehl
    // (alte Backend-Version, Verbindungsfehler), greift die Namenssuche unten.
    let registry = null;
    try {
      const result = await this._hass.callWS({ type: "eeg_optimizer/get_entity_ids" });
      registry = result?.entity_ids || null;
    } catch (err) {
      console.warn("EEG Energy Optimizer: Entity-Registry nicht lesbar, Fallback auf Namensmuster", err);
    }

    this._entityIds = {};
    for (const [key, suffix] of Object.entries(SENSOR_SUFFIXES)) {
      this._entityIds[key] = registry?.[suffix] || this._guessEntityId("sensor", suffix);
    }
    this._entityIds.select =
      registry?.[SELECT_SUFFIX] || this._guessEntityId("select", SELECT_SUFFIX);

    // Build watched list for state subscriptions
    this._watchedEntities = [
      this._entityIds.select,
      ...Object.values(this._entityIds).filter(id => id.startsWith("sensor."))
    ];
  }

  _guessEntityId(domain, suffix) {
    // Fallback ohne Registry: nach dem Namensmuster suchen. Trifft nur zu,
    // solange Anzeigename und unique_id-Suffix übereinstimmen.
    const pattern = `${domain}.eeg_energy_optimizer_${suffix}`;
    if (this._hass?.states?.[pattern]) return pattern;
    const found = Object.keys(this._hass?.states || {}).find(
      eid => eid === pattern || eid.startsWith(pattern + "_")
    );
    return found || pattern;
  }

  /* ── Entity picker helper ─────────────────────── */

  _entityPickerHtml(field, value, label, helpText, domain) {
    // Show current sensor value if entity exists in HA
    let valuePreview = "";
    if (value && this._hass?.states?.[value]) {
      const stateObj = this._hass.states[value];
      const stateVal = stateObj.state;
      const unit = stateObj.attributes?.unit_of_measurement || "";
      const friendly = stateObj.attributes?.friendly_name || "";
      if (stateVal !== "unavailable" && stateVal !== "unknown") {
        // Zustand, Einheit und Name stammen aus beliebigen HA-Entitäten — escapen.
        valuePreview = `<div class="ep-value-preview" data-preview-for="${field}">Aktuell: <strong>${this._escapeHtml(stateVal)}${unit ? " " + this._escapeHtml(unit) : ""}</strong>${friendly ? ` — ${this._escapeHtml(friendly)}` : ""}</div>`;
      } else {
        valuePreview = `<div class="ep-value-preview unavailable" data-preview-for="${field}">Sensor nicht verfügbar</div>`;
      }
    }
    return `
      <div class="field-group entity-picker-wrap">
        <label>${label}</label>
        <div class="ep-container">
          <input type="text" class="entity-input" data-field="${field}" data-domain="${domain || ""}"
                 value="${this._escapeHtml(value || "")}" placeholder="Tippen zum Suchen..." autocomplete="off">
          <svg class="ep-chevron" viewBox="0 0 24 24" width="20" height="20">
            <path fill="currentColor" d="M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6z"/>
          </svg>
          <div class="ep-dropdown" data-for="${field}"></div>
        </div>
        ${valuePreview}
        ${helpText ? `<div class="help-text">${helpText}</div>` : ""}
      </div>`;
  }

  /** Bind focus/input events to entity picker inputs for custom dropdown. */
  _bindEntityPickers() {
    if (!this._hass) return;
    const inputs = this._shadow.querySelectorAll("input.entity-input");
    inputs.forEach((input) => {
      const domain = input.dataset.domain;
      const field = input.dataset.field;
      const dropdown = this._shadow.querySelector(`.ep-dropdown[data-for="${field}"]`);
      if (!dropdown) return;

      const states = this._hass.states || {};
      const allEntities = Object.keys(states)
        .filter((eid) => !domain || eid.startsWith(domain + "."))
        .sort()
        .map((eid) => ({
          id: eid,
          name: states[eid]?.attributes?.friendly_name || "",
        }));

      const showDropdown = (filter) => {
        const q = (filter || "").toLowerCase();
        const matches = allEntities
          .filter((e) => !q || e.id.includes(q) || e.name.toLowerCase().includes(q))
          .slice(0, 50);
        if (matches.length === 0) {
          dropdown.style.display = "none";
          return;
        }
        dropdown.innerHTML = matches
          .map((e) => `<div class="ep-option" data-value="${this._escapeHtml(e.id)}">
            <span class="ep-name">${this._escapeHtml(e.name || e.id)}</span>
            <span class="ep-id">${this._escapeHtml(e.id)}</span>
          </div>`)
          .join("");
        dropdown.style.display = "block";
      };

      input.addEventListener("focus", () => showDropdown(input.value));
      input.addEventListener("input", () => {
        this._wizardData[field] = input.value;
        showDropdown(input.value);
        // Sensorfelder sind im Wechselrichter-Schritt Pflicht — Knopf nachziehen.
        this._syncWeiterKnopf();
      });

      const updatePreview = (entityId) => {
        const preview = this._shadow.querySelector(`.ep-value-preview[data-preview-for="${field}"]`);
        const stateObj = entityId && states[entityId];
        if (stateObj) {
          const sv = stateObj.state;
          const unit = stateObj.attributes?.unit_of_measurement || "";
          const friendly = stateObj.attributes?.friendly_name || "";
          const unavail = sv === "unavailable" || sv === "unknown";
          const text = unavail ? "Sensor nicht verfügbar" : `Aktuell: <strong>${this._escapeHtml(sv)}${unit ? " " + this._escapeHtml(unit) : ""}</strong>${friendly ? ` — ${this._escapeHtml(friendly)}` : ""}`;
          if (!preview) {
            // Insert preview after ep-container
            const container = input.closest(".ep-container");
            const div = document.createElement("div");
            div.className = "ep-value-preview" + (unavail ? " unavailable" : "");
            div.setAttribute("data-preview-for", field);
            div.innerHTML = text;
            container.parentNode.insertBefore(div, container.nextSibling);
          } else {
            preview.className = "ep-value-preview" + (unavail ? " unavailable" : "");
            preview.innerHTML = text;
          }
        } else if (preview) {
          preview.remove();
        }
      };

      dropdown.addEventListener("mousedown", (ev) => {
        ev.preventDefault(); // Prevent blur before click registers
        const opt = ev.target.closest(".ep-option");
        if (opt) {
          input.value = opt.dataset.value;
          // Auch in den Einstellungen (Quellenwechsel der PV-Prognose).
          if (field.startsWith("settings_")) {
            this._settingsData[field.replace("settings_", "")] = opt.dataset.value;
          } else {
            this._wizardData[field] = opt.dataset.value;
          }
          dropdown.style.display = "none";
          updatePreview(opt.dataset.value);
          this._syncWeiterKnopf();
        }
      });

      input.addEventListener("blur", () => {
        setTimeout(() => {
          dropdown.style.display = "none";
          updatePreview(input.value);
        }, 150);
      });
    });
  }

  /* ── Wizard step rendering ────────────────────── */

  _renderWizard() {
    const step = this._wizardStep;
    // Fortschritt nur über die aktuell sichtbaren Schritte (bedingte Steps wie
    // Expert/Einspeisebegrenzung werden nicht mitgezählt).
    const visibleSteps = WIZARD_STEPS
      .map((_, i) => i)
      .filter((i) => this._stepVisible(i));
    const total = visibleSteps.length;
    const displayStep = Math.max(0, visibleSteps.indexOf(step));
    const progress = ((displayStep + 1) / total) * 100;

    // Namensbasiertes Renderer-Mapping — robust gegen Einfügen neuer Schritte.
    const RENDERERS = {
      "Willkommen": "_renderStepWillkommen",
      "Wechselrichter": "_renderStepWechselrichter",
      "Batterie": "_renderStepBatterie",
      "PV-Prognose": "_renderStepPrognose",
      "Anlage & Batterie": "_renderStepAnlage",
      "Tarife & Gemeinschaft": "_renderStepTarife",
      "Zusammenfassung": "_renderStepZusammenfassung",
    };
    const rendererName = RENDERERS[WIZARD_STEPS[step]];
    const stepContent = rendererName ? this[rendererName]() : "";

    const backBtn =
      step > 0
        ? `<button class="btn-secondary" data-action="prev-step">Zurück</button>`
        : `<div></div>`;

    let forwardBtn = "";
    if (step === WIZARD_STEPS.length - 1) {
      forwardBtn = `<button class="btn-primary" data-action="finish-wizard"${
        this._wizardLoading ? " disabled" : ""
      }>Fertig</button>`;
    } else {
      const probing = !!this._froniusProbing || !!this._kostalProbing || !!this._smaProbing;
      const disabled = (this._isNextDisabled() || probing) ? " btn-disabled" : "";
      const label = this._froniusProbing
        ? "Prüfe Fronius-Verbindung…"
        : this._kostalProbing
        ? "Prüfe Kostal-Verbindung…"
        : this._smaProbing
        ? "Prüfe SMA-Verbindung…"
        : "Weiter";
      forwardBtn = `<button class="btn-primary${disabled}" data-action="next-step">${label}</button>`;
    }

    return `
      <div class="step-indicator">
        <span>Schritt ${displayStep + 1} von ${total} — ${WIZARD_STEPS[step]}</span>
        <label class="expert-toggle">
          <input type="checkbox" data-field="expert_mode"
                 ${this._wizardData.expert_mode ? "checked" : ""}>
          <span>Expertenmodus</span>
        </label>
      </div>
      <div class="progress-bar">
        <div class="progress-bar-fill" style="width:${progress}%"></div>
      </div>
      <div class="card">
        <h2>${WIZARD_STEPS[step]}</h2>
        ${this._wizardLoading ? '<div class="loading">Laden...</div>' : stepContent}
        <div class="wizard-nav">
          ${backBtn}
          ${forwardBtn}
        </div>
      </div>`;
  }

  _isNextDisabled() {
    const name = WIZARD_STEPS[this._wizardStep];
    // Wechselrichter: sperren, solange keine unterstützte Integration
    // installiert ist oder Hausverbrauch-Sensoren fehlen.
    if (name === "Wechselrichter") {
      const p = this._prerequisites;
      if (p && !p.huawei_solar && !p.solax_modbus && !p.fronius && !p.kostal_plenticore && !p.sma && !p.sigen && !p.victron_gx) return true;
      const d = this._wizardData;
      if (!d.inverter_type) return true;
      if (!d.pv_power_sensor) return true;
      // Fronius and SMA require the directional pair (charge/discharge,
      // export/import). Other inverters use a single signed sensor each.
      if (d.inverter_type === "fronius_gen24" || d.inverter_type === "sma_smart_energy") {
        if (!d.battery_power_charge_sensor || !d.battery_power_discharge_sensor) return true;
        if (!d.grid_power_export_sensor || !d.grid_power_import_sensor) return true;
      } else {
        if (!d.battery_power_sensor || !d.grid_power_sensor) return true;
      }
    }
    // Anlage & Batterie: Leistungsdaten sind Pflicht — beide begrenzen das
    // Modell, ein Rateversuch aus der PV-Spitze war zu oft daneben.
    if (name === "Anlage & Batterie") {
      const d = this._wizardData;
      if (!(Number(d.inverter_ac_limit_kw) > 0)) return true;
      if (!(Number(d.pv_peak_kwp) > 0)) return true;
      if (d.grid_export_limit_enabled && !(Number(d.grid_export_limit_kw) > 0)) return true;
    }
    // PV-Prognose: die eigene Berechnung braucht mindestens eine Fläche mit
    // Leistung; die beiden Integrationen müssen installiert sein.
    if (name === "PV-Prognose") {
      if (this._wizardData.forecast_source === "eigen") {
        return !!this._flaechenFehler(this._wizardData);
      }
      if (this._wizardData.pv_prognose_vergleich && this._flaechenFehler(this._wizardData)) {
        return true;
      }
      if (
        this._prerequisites &&
        !this._prerequisites.solcast_solar &&
        !this._prerequisites.forecast_solar
      ) {
        return true;
      }
    }
    return false;
  }

  // Der Weiter-Knopf haengt an den Pflichtfeldern des Schritts, sein Zustand
  // entsteht aber nur beim Rendern — und Wizard-Zahlenfelder rendern bewusst
  // nicht (ein Render beim Tippen kostet den Fokus, und ein Render zwischen
  // mousedown und mouseup verschluckt den Klick). Ohne diesen Nachzug blieb
  // der Knopf nach der letzten Pflichteingabe noch gesperrt: btn-disabled
  // traegt pointer-events:none, der Knopf ist dann wirklich tot und nicht nur
  // ausgegraut. Hier wird deshalb NUR die Klasse getauscht, kein Neuaufbau.
  _syncWeiterKnopf() {
    const btn = this._shadow?.querySelector('button[data-action="next-step"]');
    if (!btn) return;
    const probing = !!this._froniusProbing || !!this._kostalProbing || !!this._smaProbing;
    btn.classList.toggle("btn-disabled", this._isNextDisabled() || probing);
  }

  // Die Bezugspreis-Zeile unter Arbeitspreis, Netzgebühr und SNAP-Haken
  // nachziehen, ohne die Ansicht neu zu rendern. `prefix` sagt, ob die
  // Zeile im Wizard ("") oder in den Einstellungen ("settings_") steht.
  _syncBezugspreis(prefix) {
    const el = this._shadow?.querySelector(`[data-bezugspreis="${prefix}"]`);
    if (!el) return;
    const d = prefix === "settings_" ? (this._settingsData || {}) : this._wizardData;
    el.innerHTML = bezugspreisText(d, this._netzentgelte);
  }

  /* ── Schritt: Willkommen ──────────────────────── */

  _renderStepWillkommen() {
    return `
      <div style="text-align:center;margin-bottom:20px">
        <img src="/eeg_optimizer_panel/logo.png" alt="EEG Energy Optimizer" style="max-width:180px;height:auto">
      </div>
      <p style="line-height:1.6;margin-bottom:20px">
        Diese Home Assistant Integration optimiert deine Hausbatterie für die Energiegemeinschaft (EEG).
        Jede Minute wird der erlösbeste Lade- und Entladeplan über 48 Stunden gerechnet — allein nach dem
        Preis je Viertelstunde. Braucht deine Energiegemeinschaft gerade Strom, ist deine Kilowattstunde
        dort mehr wert, und der Fahrplan speist ein. Zeigt der Preisverlauf keinen Mehrwert, passiert nichts.
      </p>
      <h3 style="margin-bottom:8px">Was du brauchst</h3>
      <ul style="line-height:1.8;margin-bottom:20px;padding-left:20px">
        <li>Einen Wechselrichter mit Batteriespeicher: Fronius Gen24, Huawei SUN2000,
            Kostal Plenticore, Sigenergy SigenStor, SMA Smart Energy,
            SolaX Gen4+ oder Victron ESS (Multiplus/Quattro mit GX-Gerät)</li>
        <li>Eine PV-Prognose: Solcast Solar oder Forecast.Solar als Integration — oder die eigene Berechnung, die ohne Integration auskommt</li>
      </ul>
      <h3 style="margin-bottom:8px">Getestete Setups</h3>
      <ul style="line-height:1.8;padding-left:20px">
        <li>Fronius Gen24 mit BYD Batteriespeicher</li>
        <li>Huawei SUN2000 mit LUNA2000 Batteriespeicher</li>
        <li>Kostal Plenticore mit Batteriespeicher</li>
        <li>Sigenergy SigenStor</li>
        <li>SMA Smart Energy mit Batteriespeicher</li>
        <li>SolaX Gen4+ mit Triple Power Batteriespeicher</li>
        <li>Victron Multiplus-II mit Cerbo GX (im Feldtest)</li>
      </ul>`;
  }

  /* ── Schritt: Wechselrichter (Typ + Sensoren) ──── */

  _renderStepWechselrichter() {
    const p = this._prerequisites;
    const huaweiOk = p && p.huawei_solar;
    const solaxOk = p && p.solax_modbus;
    const froniusOk = p && p.fronius;
    const kostalOk = p && p.kostal_plenticore;
    const smaOk = p && p.sma;
    const sigenOk = p && p.sigen;
    const victronOk = p && p.victron_gx;
    const selected = this._wizardData.inverter_type || "";
    const huaweiSelected = selected === "huawei_sun2000";
    const solaxSelected = selected === "solax_gen4";
    const froniusSelected = selected === "fronius_gen24";
    const kostalSelected = selected === "kostal_plenticore";
    const smaSelected = selected === "sma_smart_energy";
    const sigenSelected = selected === "sigenergy_sigenstor";
    const victronSelected = selected === "victron_ess";

    const huaweiBadge = huaweiOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const solaxBadge = solaxOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const froniusBadge = froniusOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const kostalBadge = kostalOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const smaBadge = smaOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const sigenBadge = sigenOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const victronBadge = victronOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';


    const pvHelp = huaweiSelected
      ? "Aktuelle PV-Produktion in W oder kW (Huawei: sensor.inverter_eingangsleistung)."
      : froniusSelected
      ? "Aktuelle PV-Produktion in W (Fronius: sensor.*_power_photovoltaics oder *_pv_leistung)."
      : kostalSelected
      ? "Aktuelle PV-Produktion in W (Kostal: sensor.*_sum_power_of_all_pv_dc_inputs — Summe aller PV-Eingänge. Achtung: *_solar_power enthält auch die Batterieentladung und ist ungeeignet)."
      : smaSelected
      ? "Aktuelle PV-Produktion in W (SMA: sensor.*_pv_power)."
      : sigenSelected
      ? "Aktuelle PV-Produktion in kW (Sigenergy: sensor.sigen_plant_pv_power — Anlagenwert, nicht der einzelne Wechselrichter)."
      : victronSelected
      ? "PV-Leistung der Laderegler in W (Victron: „PV power“ des Systems, Summe aller MPPT). Ein PV-Wechselrichter am Wechselstrom kommt als zweiter PV-Sensor dazu."
      : "Aktuelle PV-Produktion in W (SolaX: sensor.solax_energy_dashboard_solax_solar_power).";
    const batteryHelp = huaweiSelected
      ? "Lade- und Entladeleistung der Batterie in W oder kW (Huawei: sensor.batteries_lade_entladeleistung)."
      : froniusSelected
      ? "Lade- und Entladeleistung der Batterie in W (Fronius: sensor.*_power_battery oder *_leistung_batterie). Bei Fronius-Installationen mit getrennten Lade-/Entladesensoren bitte den signed Sensor wählen."
      : kostalSelected
      ? "Lade- und Entladeleistung der Batterie in W (Kostal: sensor.*_battery_power — positiv = Entladen, wird automatisch umgerechnet)."
      : sigenSelected
      ? "Lade- und Entladeleistung der Batterie in kW (Sigenergy: sensor.sigen_plant_battery_power — positiv = Laden)."
      : victronSelected
      ? "Lade- und Entladeleistung der Batterie in W (Victron: „DC battery power“ des Systems — positiv = Laden)."
      : "Lade- und Entladeleistung der Batterie in W (SolaX: sensor.solax_energy_dashboard_solax_battery_power).";
    const gridHelp = huaweiSelected
      ? "Wirkleistung am Netzanschluss in W oder kW (Huawei: sensor.power_meter_wirkleistung)."
      : froniusSelected
      ? "Wirkleistung am Netzanschluss in W (Fronius: sensor.*_power_grid oder *_leistung_netz). Bei Fronius-Installationen mit getrennten Bezugs-/Einspeisesensoren bitte den signed Sensor wählen."
      : kostalSelected
      ? "Wirkleistung am Netzanschluss in W (Kostal: sensor.*_grid_power — positiv = Bezug, wird automatisch umgerechnet)."
      : sigenSelected
      ? "Wirkleistung am Netzanschluss in kW (Sigenergy: sensor.sigen_plant_grid_active_power — positiv = Bezug, wird automatisch umgerechnet)."
      : victronSelected
      ? "Wirkleistung am Netzanschluss in W (Victron: „Power“ des Netzzählers, Summe aller Phasen — positiv = Bezug, wird automatisch umgerechnet)."
      : "Wirkleistung am Netzanschluss in W (SolaX: sensor.solax_energy_dashboard_solax_grid_power).";

    // Build inverter cards, sort: detected first (alphabetically), then undetected (alphabetically)
    const inverterDefs = [
      { key: "huawei_sun2000", label: "Huawei SUN2000", subtitle: "", detected: huaweiOk, badge: huaweiBadge, dialog: "huawei",
        logo: `<img src="https://brands.home-assistant.io/huawei_solar/logo.png" alt="Huawei" style="max-width:120px;max-height:60px;height:auto" onerror="this.style.display='none'">` },
      { key: "solax_gen4", label: "SolaX Gen4+", subtitle: "Gen4, Gen5, Gen6", detected: solaxOk, badge: solaxBadge, dialog: "solax",
        logo: `<span style="font-size:32px">SolaX</span>` },
      { key: "sigenergy_sigenstor", label: "Sigenergy SigenStor", subtitle: "SigenStor mit Batteriespeicher", detected: sigenOk, badge: sigenBadge, dialog: "sigenergy",
        logo: `<img src="https://brands.home-assistant.io/_/sigen/logo.png" alt="Sigenergy" style="max-width:120px;max-height:60px;height:auto" onerror="this.outerHTML='<span style=font-size:26px>Sigenergy</span>'">` },
      { key: "fronius_gen24", label: "Fronius Gen24", subtitle: "mit BYD Batteriespeicher", detected: froniusOk, badge: froniusBadge, dialog: "fronius",
        logo: `<img src="https://brands.home-assistant.io/fronius/logo.png" alt="Fronius" style="max-width:120px;max-height:60px;height:auto" onerror="this.outerHTML='<span style=font-size:32px>Fronius</span>'">` },
      { key: "kostal_plenticore", label: "Kostal Plenticore", subtitle: "mit Batteriespeicher · Steuerung über Modbus TCP", detected: kostalOk, badge: kostalBadge, dialog: "kostal",
        logo: `<img src="https://brands.home-assistant.io/kostal_plenticore/logo.png" alt="Kostal" style="max-width:120px;max-height:60px;height:auto" onerror="this.outerHTML='<span style=font-size:32px>Kostal</span>'">` },
      { key: "sma_smart_energy", label: "SMA Smart Energy", subtitle: "Tripower/Sunny Boy mit Batteriespeicher · Steuerung über Modbus TCP", detected: smaOk, badge: smaBadge, dialog: "sma",
        logo: `<img src="https://brands.home-assistant.io/sma/logo.png" alt="SMA" style="max-width:120px;max-height:60px;height:auto" onerror="this.outerHTML='<span style=font-size:32px>SMA</span>'">` },
      { key: "victron_ess", label: "Victron ESS", subtitle: "Multiplus/Quattro mit GX-Gerät · Steuerung über die Integration Victron GX", detected: victronOk, badge: victronBadge, dialog: "victron",
        logo: `<img src="https://brands.home-assistant.io/victron_gx/logo.png" alt="Victron" style="max-width:120px;max-height:60px;height:auto" onerror="this.outerHTML='<span style=font-size:30px>Victron</span>'">` },
    ].filter(inv =>
      istWaehlbarerWr(inv.key) || inv.key === selected
    );
    inverterDefs.sort((a, b) => {
      if (a.detected !== b.detected) return a.detected ? -1 : 1;
      return a.label.localeCompare(b.label);
    });

    const inverterCards = inverterDefs.map(inv => {
      const isSel = selected === inv.key;
      const sub = inv.subtitle ? `<p style="font-size:11px;color:var(--secondary-text-color);margin:0 0 8px">${inv.subtitle}</p>` : "";
      const guide = inv.dialog ? `<button class="btn-secondary" style="margin-top:8px" data-action="show-dialog" data-dialog="${inv.dialog}">Anleitung</button>` : "";
      return `<div class="card forecast-option ${isSel ? "selected" : ""}" style="padding:16px;cursor:pointer;text-align:center;display:flex;flex-direction:column;align-items:center" data-action="select-inverter" data-value="${inv.key}">
          <div style="height:60px;display:flex;align-items:center;justify-content:center;margin-bottom:8px">${inv.logo}</div>
          <h3 style="margin:0 0 ${inv.subtitle ? "4px" : "8px"}">${inv.label}</h3>
          ${sub}${inv.badge}${guide}
        </div>`;
    }).join("\n        ");

    return `
      <p style="margin-bottom:12px;color:var(--secondary-text-color)">Wähle deinen Wechselrichter-Typ:</p>
      <div class="prereq-cards" style="display:grid;grid-template-columns:repeat(auto-fit, minmax(150px, 1fr));gap:16px;margin-bottom:16px">
        ${inverterCards}
      </div>
      ${huaweiSelected || solaxSelected || froniusSelected || kostalSelected || smaSelected || sigenSelected || victronSelected ? `
      <div class="card" style="padding:16px;margin-bottom:16px">
        <h3 style="margin:0 0 4px">Hausverbrauch-Sensoren</h3>
        <p style="font-size:13px;color:var(--secondary-text-color);margin:0 0 12px">
          Diese Sensoren werden f&uuml;r die Berechnung des Hausverbrauchs verwendet (PV &minus; Batterie &minus; Netz).
        </p>
        ${this._renderHuaweiMultiInfo()}
        ${sigenSelected ? this._renderSigenControlInfo() : ""}
        ${victronSelected ? this._renderVictronPruefung() : ""}
        ${this._entityPickerHtml(
          "pv_power_sensor",
          this._wizardData.pv_power_sensor,
          "PV-Eingangsleistung *",
          pvHelp,
          "sensor"
        )}
        ${froniusSelected ? `
          <p style="font-size:12px;color:var(--secondary-text-color);margin:8px 0 4px;line-height:1.5">
            Fronius liefert Batterie- und Netzleistung als <strong>zwei getrennte, immer positive Sensoren</strong>
            (Lade-/Entladeleistung bzw. Bezug/Einspeisung). Trage je beide ein &mdash; die Integration kombiniert sie automatisch
            zu signed Werten und legt die kombinierten Sensoren mit Verlaufsdaten an.
          </p>
          ${this._entityPickerHtml(
            "battery_power_charge_sensor",
            this._wizardData.battery_power_charge_sensor,
            "Batterie-Ladeleistung *",
            "Positiver W-Wert beim Laden, 0 sonst (Fronius: sensor.*_battery_power_charging oder *_ladeleistung).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "battery_power_discharge_sensor",
            this._wizardData.battery_power_discharge_sensor,
            "Batterie-Entladeleistung *",
            "Positiver W-Wert beim Entladen, 0 sonst (Fronius: sensor.*_battery_power_discharging oder *_entladeleistung).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "grid_power_export_sensor",
            this._wizardData.grid_power_export_sensor,
            "Netzeinspeisung *",
            "Positiver W-Wert bei Einspeisung, 0 sonst (Fronius: sensor.*_leistung_netzeinspeisung).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "grid_power_import_sensor",
            this._wizardData.grid_power_import_sensor,
            "Netzbezug *",
            "Positiver W-Wert bei Bezug, 0 sonst (Fronius: sensor.*_leistung_netzbezug).",
            "sensor"
          )}
        ` : smaSelected ? `
          <p style="font-size:12px;color:var(--secondary-text-color);margin:8px 0 4px;line-height:1.5">
            SMA liefert Batterie- und Netzleistung als <strong>zwei getrennte, immer positive Sensoren</strong>
            (Lade-/Entladeleistung bzw. Einspeisung/Bezug). Trage je beide ein &mdash; die Integration kombiniert sie automatisch
            zu signed Werten und legt die kombinierten Sensoren mit Verlaufsdaten an.
            Hinweis: <code>sensor.*_grid_power</code> ist bei SMA die AC-Ausgangsleistung des Wechselrichters, NICHT der Netzanschluss &mdash; nicht verwenden.
          </p>
          ${this._entityPickerHtml(
            "battery_power_charge_sensor",
            this._wizardData.battery_power_charge_sensor,
            "Batterie-Ladeleistung *",
            "Positiver W-Wert beim Laden, 0 sonst (SMA: sensor.*_battery_power_charge_total).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "battery_power_discharge_sensor",
            this._wizardData.battery_power_discharge_sensor,
            "Batterie-Entladeleistung *",
            "Positiver W-Wert beim Entladen, 0 sonst (SMA: sensor.*_battery_power_discharge_total).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "grid_power_export_sensor",
            this._wizardData.grid_power_export_sensor,
            "Netzeinspeisung *",
            "Positiver W-Wert bei Einspeisung, 0 sonst (SMA: sensor.*_metering_power_supplied).",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "grid_power_import_sensor",
            this._wizardData.grid_power_import_sensor,
            "Netzbezug *",
            "Positiver W-Wert bei Bezug, 0 sonst (SMA: sensor.*_metering_power_absorbed).",
            "sensor"
          )}
        ` : `
          ${this._entityPickerHtml(
            "battery_power_sensor",
            this._wizardData.battery_power_sensor,
            "Batterie Lade-/Entladeleistung *",
            batteryHelp,
            "sensor"
          )}
          ${this._entityPickerHtml(
            "grid_power_sensor",
            this._wizardData.grid_power_sensor,
            "Netzbezug/-einspeisung *",
            gridHelp,
            "sensor"
          )}
        `}
        ${solaxSelected && this._wizardData.expert_mode ? this._entityPickerHtml(
          "pv_power_sensor_2",
          this._wizardData.pv_power_sensor_2,
          "Zweiter PV-Sensor (optional)",
          "Für Anlagen mit Generator-Wechselrichter über Meter 2 (sensor.solax_inverter_meter_2_measured_power).",
          "sensor"
        ) : ""}
        ${victronSelected ? this._entityPickerHtml(
          "pv_power_sensor_2",
          this._wizardData.pv_power_sensor_2,
          "Zweiter PV-Sensor (optional)",
          "Nur bei einem PV-Wechselrichter am Wechselstrom: ein Sensor mit seiner GESAMTEN Leistung (alle Phasen), etwa aus seiner eigenen Integration — wird zur PV-Leistung addiert. Das GX-Gerät meldet AC-PV nur je Phase, deshalb keine automatische Erkennung. Bei reiner MPPT-Anlage leer lassen.",
          "sensor"
        ) : ""}
        ${kostalSelected && this._wizardData.expert_mode ? this._entityPickerHtml(
          "pv_power_sensor_2",
          this._wizardData.pv_power_sensor_2,
          "Zweiter PV-Sensor (optional)",
          "Für Anlagen mit zweitem Kostal-Wechselrichter ohne Batterie (sensor.<name2>_sum_power_of_all_pv_dc_inputs) — wird automatisch erkannt und zur PV-Leistung addiert.",
          "sensor"
        ) : ""}
        ${this._wizardData.inverter_type === "huawei_sun2000"
          && (this._wizardData.huawei_device_ids || []).length >= 2
          && this._wizardData.expert_mode ? `
          ${this._entityPickerHtml(
            "pv_power_sensor_2",
            this._wizardData.pv_power_sensor_2,
            "PV-Eingangsleistung zweiter Wechselrichter",
            "Nur ändern, wenn die Auto-Erkennung den zweiten Sensor nicht findet.",
            "sensor"
          )}
          ${this._entityPickerHtml(
            "battery_power_sensor_2",
            this._wizardData.battery_power_sensor_2,
            "Batterieleistung zweiter Wechselrichter",
            "Nur ändern, wenn die Auto-Erkennung den zweiten Sensor nicht findet.",
            "sensor"
          )}` : ""}
      </div>
      ${froniusSelected ? `
      <div class="card" style="padding:16px;margin-bottom:16px">
        <h3 style="margin:0 0 4px">Modbus TCP Verbindung</h3>
        <p style="font-size:13px;color:var(--secondary-text-color);margin:0 0 12px">
          IP-Adresse und Port f\u00fcr die direkte Modbus-Verbindung zum Wechselrichter (f\u00fcr Batterie-Steuerung).
        </p>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus IP-Adresse *</label>
          <input type="text" value="${this._escapeHtml(this._wizardData.fronius_modbus_host || "")}"
                 data-field="fronius_modbus_host" placeholder="z.B. 192.168.1.100"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Die IP-Adresse des Fronius Wechselrichters (gleiche wie im Fronius Web-Interface).</div>
        </div>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus Port</label>
          <input type="number" value="${this._wizardData.fronius_modbus_port || 502}"
                 data-field="fronius_modbus_port" min="1" max="65535"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Standard: 502. Manche Installationen nutzen 1502.</div>
        </div>
      </div>` : ""}
      ${kostalSelected ? `
      <div class="card" style="padding:16px;margin-bottom:16px">
        <h3 style="margin:0 0 4px">Modbus TCP Verbindung</h3>
        <p style="font-size:13px;color:var(--secondary-text-color);margin:0 0 12px">
          IP-Adresse und Port für die direkte Modbus-Verbindung zum Wechselrichter (für Batterie-Steuerung).
          Modbus TCP muss im Kostal-Webserver aktiviert sein (Einstellungen &rarr; Modbus/SunSpec) &mdash; siehe Anleitung.
        </p>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus IP-Adresse *</label>
          <input type="text" value="${this._escapeHtml(this._wizardData.kostal_modbus_host || "")}"
                 data-field="kostal_modbus_host" placeholder="z.B. 192.168.1.100"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Die IP-Adresse des Kostal Wechselrichters (gleiche wie im Kostal-Webserver).</div>
        </div>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus Port</label>
          <input type="number" value="${this._wizardData.kostal_modbus_port || 1502}"
                 data-field="kostal_modbus_port" min="1" max="65535"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Standard bei Kostal: 1502 (nicht 502).</div>
        </div>
        ${this._kostalProbeResult ? (this._kostalProbeResult.battery_control_external ? `
        <div style="padding:8px 12px;border-radius:4px;background:rgba(76,175,80,.12);color:var(--primary-text-color);font-size:13px">
          &#10003; ${this._escapeHtml(this._kostalProbeResult.product || "Kostal")} erkannt &mdash; externe Batteriesteuerung (Modbus) ist aktiv.
        </div>` : `
        <div style="padding:8px 12px;border-radius:4px;background:rgba(255,152,0,.15);color:var(--primary-text-color);font-size:13px">
          &#9888; ${this._escapeHtml(this._kostalProbeResult.product || "Kostal")} erkannt, aber die Batteriesteuerung steht noch auf <strong>Intern</strong>.
          Die Umstellung auf &bdquo;Extern &uuml;ber Protokoll (Modbus TCP)&ldquo; erfordert den Installateur (siehe Anleitung, Schritt 3).
          Du kannst die Einrichtung trotzdem abschlie&szlig;en &mdash; die Batterie-Steuerung funktioniert erst nach der Umstellung.
        </div>`) : ""}
      </div>` : ""}
      ${smaSelected ? `
      <div class="card" style="padding:16px;margin-bottom:16px">
        <h3 style="margin:0 0 4px">Modbus TCP Verbindung</h3>
        <p style="font-size:13px;color:var(--secondary-text-color);margin:0 0 12px">
          IP-Adresse und Port für die direkte Modbus-Verbindung zum Wechselrichter (für Batterie-Steuerung).
          Der Modbus-TCP-Server muss im SMA-Webinterface aktiviert sein (Ger&auml;teparameter &rarr; Externe Kommunikation &rarr; Modbus &rarr; TCP-Server) &mdash; siehe Anleitung.
          Falls ein <strong>Sunny Home Manager 2.0</strong> verbaut ist, muss dessen &bdquo;prognosebasiertes Laden&ldquo; deaktiviert werden.
        </p>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus IP-Adresse *</label>
          <input type="text" value="${this._escapeHtml(this._wizardData.sma_modbus_host || "")}"
                 data-field="sma_modbus_host" placeholder="z.B. 192.168.1.100"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Die IP-Adresse des SMA Wechselrichters (gleiche wie im SMA-Webinterface).</div>
        </div>
        <div style="margin-bottom:12px">
          <label style="display:block;font-weight:500;margin-bottom:4px">Modbus Port</label>
          <input type="number" value="${this._wizardData.sma_modbus_port || 502}"
                 data-field="sma_modbus_port" min="1" max="65535"
                 style="width:100%;padding:8px;border:1px solid var(--divider-color);border-radius:4px;background:var(--card-background-color);color:var(--primary-text-color)">
          <div class="help-text">Standard: 502 (Unit-ID 3 ist fest hinterlegt).</div>
        </div>
        ${this._smaProbeResult ? (this._smaProbeResult.opmod_register_ok ? `
        <div style="padding:8px 12px;border-radius:4px;background:rgba(76,175,80,.12);color:var(--primary-text-color);font-size:13px">
          &#10003; SMA-Ger&auml;t erkannt (Seriennr. ${this._escapeHtml(this._smaProbeResult.serial)}${this._smaProbeResult.soc != null ? `, Batterie-SOC ${this._escapeHtml(this._smaProbeResult.soc)}%` : ""}) &mdash; Steuerregister (CmpBMS) verf&uuml;gbar.
        </div>` : `
        <div style="padding:8px 12px;border-radius:4px;background:rgba(255,152,0,.15);color:var(--primary-text-color);font-size:13px">
          &#9888; SMA-Ger&auml;t erkannt (Seriennr. ${this._escapeHtml(this._smaProbeResult.serial)}), aber das Steuerregister 40236 (CmpBMS.OpMod) ist nicht lesbar.
          Manche Firmwares nutzen eine abweichende Adresse &mdash; bitte melde dich beim Support, bevor du die Steuerung aktivierst.
        </div>`) : ""}
      </div>` : ""}
      ` : ""}
      <button class="btn-secondary" data-action="recheck-prerequisites">Erneut prüfen</button>`;
  }

  /* ── Schritt: PV-Prognose ─────────────────────── */

  _renderStepPrognose() {
    const p = this._prerequisites;
    const solcastOk = p && p.solcast_solar;
    const forecastOk = p && p.forecast_solar;

    const solcastBadge = solcastOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';
    const forecastBadge = forecastOk
      ? '<span class="status-badge installed">Eingerichtet</span>'
      : '<span class="status-badge missing">Nicht eingerichtet</span>';

    const selected = this._wizardData.forecast_source || "";
    const solcastSelected = selected === "solcast_solar";
    const forecastSelected = selected === "forecast_solar";
    const eigenSelected = selected === "eigen";

    // Auto-suggest sensor defaults when source is selected
    const allSolcastCandidates = [
      ...SOLCAST_DEFAULTS_CANDIDATES.forecast_remaining_entity,
      ...SOLCAST_DEFAULTS_CANDIDATES.forecast_tomorrow_entity,
    ];
    const isDefaultOrEmpty = !this._wizardData.forecast_remaining_entity
      || allSolcastCandidates.includes(this._wizardData.forecast_remaining_entity)
      || this._wizardData.forecast_remaining_entity === FORECAST_SOLAR_DEFAULTS.forecast_remaining_entity;
    if (selected && isDefaultOrEmpty) {
      this._applyForecastDefaults(selected);
    }

    // Sensor fields shown below cards when a source is selected
    const solcastRemainingHint = "Verbleibende PV-Produktion f\u00fcr den heutigen Tag in kWh. "
      + "Solcast-Sensornamen variieren je nach Version, z.B.: "
      + "sensor.solcast_pv_forecast_prognose_verbleibende_leistung_heute oder "
      + "sensor.solcast_pv_forecast_prognose_fuer_heute.";
    const solcastTomorrowHint = "Prognostizierte PV-Produktion f\u00fcr morgen in kWh. "
      + "Solcast-Sensornamen variieren je nach Version, z.B.: "
      + "sensor.solcast_pv_forecast_prognose_morgen oder "
      + "sensor.solcast_pv_forecast_prognose_fuer_morgen.";
    const eigenFields = eigenSelected ? `
      <div style="margin-top:16px">
        <h3 style="margin:0 0 12px;font-size:15px">Deine Anlage</h3>
        ${this._pvPrognoseFelder(this._wizardData, "")}
      </div>` : "";
    const sensorFields = selected && !eigenSelected ? `
      <div style="margin-top:16px">
        ${this._entityPickerHtml(
          "forecast_remaining_entity",
          this._wizardData.forecast_remaining_entity,
          "Sensor f\u00fcr PV-Prognose verbleibend heute *",
          solcastSelected
            ? solcastRemainingHint
            : "Verbleibende PV-Produktion f\u00fcr den heutigen Tag in kWh (Forecast.Solar: sensor.energy_production_today_remaining).",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_tomorrow_entity",
          this._wizardData.forecast_tomorrow_entity,
          "Sensor f\u00fcr PV-Prognose morgen *",
          solcastSelected
            ? solcastTomorrowHint
            : "Prognostizierte PV-Produktion f\u00fcr morgen in kWh (Forecast.Solar: sensor.energy_production_tomorrow).",
          "sensor"
        )}
      </div>` : "";

    return `
      <p style="margin-bottom:12px;color:var(--secondary-text-color)">Wähle deine PV-Prognose-Quelle:</p>
      <div class="prereq-cards" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:16px;margin-bottom:16px">
        <div class="card forecast-option ${solcastSelected ? "selected" : ""}" style="padding:16px;cursor:pointer;text-align:center;display:flex;flex-direction:column;align-items:center" data-action="select-forecast" data-value="solcast_solar">
          <div style="height:60px;display:flex;align-items:center;justify-content:center;margin-bottom:8px">
            <img src="https://brands.home-assistant.io/solcast_solar/logo.png" alt="Solcast" style="max-width:100px;max-height:60px;height:auto" onerror="this.style.display='none'">
          </div>
          <h3 style="margin:0 0 8px">Solcast Solar (empfohlen)</h3>
          ${solcastBadge}
          <p style="font-size:13px;color:var(--secondary-text-color);margin:8px 0">Genauere Prognosen, kostenloser API-Key erforderlich.</p>
          <button class="btn-secondary" data-action="show-dialog" data-dialog="solcast">Anleitung</button>
        </div>
        <div class="card forecast-option ${forecastSelected ? "selected" : ""}" style="padding:16px;cursor:pointer;text-align:center;display:flex;flex-direction:column;align-items:center" data-action="select-forecast" data-value="forecast_solar">
          <div style="height:60px;display:flex;align-items:center;justify-content:center;margin-bottom:8px">
            <img src="https://brands.home-assistant.io/forecast_solar/logo.png" alt="Forecast.Solar" style="max-width:100px;max-height:60px;height:auto" onerror="this.style.display='none'">
          </div>
          <h3 style="margin:0 0 8px">Forecast.Solar</h3>
          ${forecastBadge}
          <p style="font-size:13px;color:var(--secondary-text-color);margin:8px 0">Einfachere Einrichtung, keine Registrierung n\u00f6tig.</p>
          <button class="btn-secondary" data-action="show-dialog" data-dialog="forecast_solar">Anleitung</button>
        </div>
        <div class="card forecast-option ${eigenSelected ? "selected" : ""}" style="padding:16px;cursor:pointer;text-align:center;display:flex;flex-direction:column;align-items:center" data-action="select-forecast" data-value="eigen">
          <div style="height:60px;display:flex;align-items:center;justify-content:center;margin-bottom:8px">
            <img src="/eeg_optimizer_panel/logo.png" alt="Verein Energiewende Ansfelden" style="max-width:120px;max-height:60px;height:auto">
          </div>
          <h3 style="margin:0 0 8px">Eigene Berechnung<span style="display:inline-block;margin-left:6px;padding:1px 6px;border-radius:8px;font-size:11px;font-weight:600;vertical-align:middle;letter-spacing:0.03em;color:#fff;background:var(--warning-color,#ff9800)">BETA</span></h3>
          <span class="status-badge installed">Keine Zusatz-Integration</span>
          <p style="font-size:13px;color:var(--secondary-text-color);margin:8px 0">Wetter von Open-Meteo, Anlage hier eintragen. Kein Konto, kein Schl\u00fcssel, mehrere Ausrichtungen.</p>
          <button class="btn-secondary" data-action="show-dialog" data-dialog="prognose_eigen">Anleitung</button>
        </div>
      </div>
      ${eigenSelected ? "" : `<button class="btn-secondary" data-action="recheck-prerequisites">Erneut pr\u00fcfen</button>`}
      ${sensorFields}
      ${eigenFields}
      ${selected ? `<div style="margin-top:16px">${this._vergleichFeature(this._wizardData, "")}</div>` : ""}
      ${selected && !eigenSelected && this._wizardData.pv_prognose_vergleich ? `
      <div style="margin-top:16px">
        <h3 style="margin:0 0 12px;font-size:15px">Deine Anlage (für die eigene Berechnung)</h3>
        ${this._pvPrognoseFelder(this._wizardData, "")}
      </div>` : ""}
      ${selected && this._wizardData.expert_mode && solcastSelected ? `
      <div style="margin-top:16px">
        <h3 style="margin:0 0 12px;font-size:15px">Weitere Prognose-Sensoren (optional)</h3>
        <p style="font-size:13px;color:var(--secondary-text-color);margin-bottom:12px">
          Diese Sensoren werden automatisch erkannt. Nur \u00e4ndern wenn die Auto-Erkennung nicht funktioniert.
        </p>
        ${this._entityPickerHtml(
          "forecast_today_entity",
          this._wizardData.forecast_today_entity,
          "PV-Prognose heute (gesamt)",
          "Gesamte PV-Produktion f\u00fcr heute in kWh, z.B. sensor.solcast_pv_forecast_prognose_heute.",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_day3_entity",
          this._wizardData.forecast_day3_entity,
          "PV-Prognose Tag 3",
          "z.B. sensor.solcast_pv_forecast_prognose_tag_3",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_day4_entity",
          this._wizardData.forecast_day4_entity,
          "PV-Prognose Tag 4",
          "z.B. sensor.solcast_pv_forecast_prognose_tag_4",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_day5_entity",
          this._wizardData.forecast_day5_entity,
          "PV-Prognose Tag 5",
          "z.B. sensor.solcast_pv_forecast_prognose_tag_5",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_day6_entity",
          this._wizardData.forecast_day6_entity,
          "PV-Prognose Tag 6",
          "z.B. sensor.solcast_pv_forecast_prognose_tag_6",
          "sensor"
        )}
        ${this._entityPickerHtml(
          "forecast_day7_entity",
          this._wizardData.forecast_day7_entity,
          "PV-Prognose Tag 7",
          "z.B. sensor.solcast_pv_forecast_prognose_tag_7",
          "sensor"
        )}
      </div>` : ""}`;
  }

  // Huawei Master/Slave: zeigt direkt bei der Sensor-Auswahl, welche Sensoren
  // je Wechselrichter erkannt wurden — damit der User sieht "der hat beide
  // gecheckt" (oder eben nicht). Leerer String bei Single-Inverter.
  _renderSigenControlInfo() {
    // Die Sigenergy-Integration legt alle Steuerentitäten deaktiviert an.
    // Die Erkennung liefert ihren Registry-Zustand — hier sieht der Nutzer
    // sofort, was er noch einschalten muss, statt später an einem stummen
    // Service-Call zu scheitern.
    const st = (this._detectedSensors && this._detectedSensors.sigen_control_status) || null;
    if (!st || !Object.keys(st).length) return "";
    const fehlend = (this._detectedSensors.sigen_controls_missing || []).length;
    const zeilen = Object.values(st).map((e) => {
      const ok = e.enabled === true;
      const text = e.enabled === null || e.enabled === undefined ? "nicht vorhanden" : ok ? "aktiv" : "deaktiviert";
      const farbe = ok ? "var(--success-color, #4caf50)" : "var(--warning-color, #ffa600)";
      const id = e.entity_id ? ` <code style="font-size:11px;opacity:.8">${this._escapeHtml(e.entity_id)}</code>` : "";
      return `<li><span style="color:${farbe};font-weight:500">${text}</span> — ${this._escapeHtml(e.name ?? "")}${id}</li>`;
    }).join("");
    const rand = fehlend ? "var(--warning-color, #ffa600)" : "var(--success-color, #4caf50)";
    const hinweis = fehlend
      ? "Die Integration legt ihre Steuerentitäten <strong>deaktiviert</strong> an. Der Optimizer braucht die ersten vier &mdash; die Anleitung zeigt, wie sie aktiviert werden. Danach den Wechselrichter hier erneut anklicken, die Erkennung läuft dann noch einmal."
      : "Alle Pflicht-Entitäten sind aktiv &mdash; der Optimizer kann steuern.";
    return `<div class="card" style="padding:12px;margin:0 0 12px;border-left:3px solid ${rand}">
      <strong>Sigenergy-Steuerentitäten</strong>
      <p style="font-size:12px;color:var(--secondary-text-color);margin:4px 0 8px;line-height:1.5">${hinweis}</p>
      <ul style="font-size:12px;margin:0;padding-left:18px;line-height:1.7">${zeilen}</ul>
    </div>`;
  }

  _renderVictronPruefung() {
    // Was am GX-Gerät stimmen muss, damit der Treiber wirkt — die Erkennung
    // prüft die ESS-Einstellungen über die Entitäten der Integration.
    // Probleme sperren den Assistenten, Warnungen bis „Trotzdem
    // weitermachen“, Hinweise nicht.
    const pr = (this._detectedSensors && this._detectedSensors.victron_pruefung) || null;
    if (!pr) return "";
    const fehlt = pr.fehlt || [];
    const probleme = pr.probleme || [];
    const warnungen = pr.warnungen || [];
    const hinweise = pr.hinweise || [];
    const zeilen = (eintraege, farbe, vorsatz) => eintraege.map((t) =>
      `<li><span style="color:${farbe}">${vorsatz}${this._escapeHtml(t)}</span></li>`).join("");
    const gesperrt = fehlt.length || probleme.length;
    const ok = !gesperrt && !warnungen.length;
    const bestaetigt = !gesperrt && warnungen.length && this._victronTrotzdem === warnungen.join("|");
    const rand = !ok
      ? "var(--error-color, #db4437)"
      : hinweise.length ? "var(--warning-color, #ffa600)" : "var(--success-color, #4caf50)";
    const kopf = ok
      ? "Netzsollwert und DVCC-Ladestrom gefunden, die ESS-Einstellungen passen &mdash; der Optimizer kann steuern."
      : gesperrt
        ? "Am GX-Gerät passt noch etwas nicht. Bitte dort ändern (siehe Anleitung), dann den Wechselrichter hier erneut anklicken."
        : bestaetigt
          ? "Du machst trotz der Warnung weiter. Der Fahrplan kann in diesen Zeitfenstern nicht wirken."
          : "Am GX-Gerät ist etwas eingestellt, das dem Fahrplan in die Quere kommt. Am besten dort ändern und den Wechselrichter erneut anklicken &mdash; oder bewusst so weitermachen.";
    const liste = fehlt.length || probleme.length || warnungen.length || hinweise.length
      ? `<ul style="font-size:12px;margin:0;padding-left:18px;line-height:1.7">${
          zeilen(fehlt, "var(--error-color, #db4437)", "fehlt: ")}${
          zeilen(probleme, "var(--error-color, #db4437)", "")}${
          zeilen(warnungen, "var(--error-color, #db4437)", "")}${
          zeilen(hinweise, "var(--warning-color, #ffa600)", "")}</ul>`
      : "";
    const knopf = !gesperrt && warnungen.length && !bestaetigt
      ? `<button class="btn-secondary" style="margin-top:8px" data-action="victron-trotzdem">Trotzdem weitermachen</button>`
      : "";
    return `<div class="card" style="padding:12px;margin:0 0 12px;border-left:3px solid ${rand}">
      <strong>Victron ESS am GX-Gerät</strong>
      <p style="font-size:12px;color:var(--secondary-text-color);margin:4px 0 8px;line-height:1.5">${kopf}</p>
      ${liste}
      ${knopf}
    </div>`;
  }

  _renderHuaweiMultiInfo() {
    if (this._wizardData.inverter_type !== "huawei_sun2000") return "";
    const ids = this._wizardData.huawei_device_ids || [];
    if (ids.length < 2) return "";
    const d = this._wizardData;
    const line = (label, primary, second) => {
      const sec = second
        ? `<span style="color:var(--success-color,#43a047)">+ ${this._escapeHtml(second)}</span>`
        : `<span style="color:var(--warning-color,#ffa600)">(zweiter nicht erkannt)</span>`;
      return `<li style="margin:2px 0"><strong>${label}:</strong> ${this._escapeHtml(primary || "—")} ${primary ? sec : ""}</li>`;
    };
    const allOk = d.pv_power_sensor_2 && d.battery_power_sensor_2;
    const col = allOk ? "var(--primary-color)" : "var(--warning-color,#ffa600)";
    return `
      <div style="display:flex;gap:12px;padding:12px 14px;border-left:3px solid ${col};background:var(--secondary-background-color);border-radius:6px;margin-bottom:14px">
        <ha-icon icon="mdi:${allOk ? "check-circle" : "alert"}" style="--mdc-icon-size:24px;color:${col};flex-shrink:0"></ha-icon>
        <div>
          <strong>${ids.length} Wechselrichter erkannt (Master/Slave)</strong>
          <div class="help-text" style="margin-top:4px">
            Beide Batterien werden angesteuert. Automatisch erkannte Sensoren:
            <ul style="margin:6px 0 2px 16px;padding:0">
              ${line("PV-Eingangsleistung", d.pv_power_sensor, d.pv_power_sensor_2)}
              ${line("Batterieleistung", d.battery_power_sensor, d.battery_power_sensor_2)}
            </ul>
            ${!allOk ? `<div style="margin-top:6px;color:var(--warning-color,#ffa600)">Ein zweiter Sensor wurde nicht gefunden — auf „Erneut prüfen" klicken oder im Experten-Modus manuell ergänzen.</div>` : ""}
          </div>
          <button class="btn-secondary" data-action="redetect-sensors" style="margin-top:8px">Erneut prüfen</button>
        </div>
      </div>`;
  }

  /* ── Schritt: Batterie (SOC + Kapazität) ──────── */

  _renderStepBatterie() {
    const detected = this._detectedSensors && this._detectedSensors.detected;

    let detectionInfo = "";

    // Huawei: ohne "Enable battery control" registriert huawei_solar keine
    // Steuer-Dienste — dann kann der Optimizer die Batterie nicht ansteuern.
    // Sofort sichtbar warnen (huawei_battery_control === false aus detect).
    if (
      this._wizardData.inverter_type === "huawei_sun2000" &&
      this._detectedSensors &&
      this._detectedSensors.huawei_battery_control === false
    ) {
      detectionInfo += `
        <div style="display:flex;gap:12px;padding:14px;border-left:3px solid var(--error-color,#db4437);background:var(--secondary-background-color);border-radius:6px;margin-bottom:16px">
          <ha-icon icon="mdi:alert-circle" style="--mdc-icon-size:28px;color:var(--error-color,#db4437);flex-shrink:0"></ha-icon>
          <div>
            <strong>Batteriesteuerung in „Huawei Solar" nicht aktiviert</strong>
            <div class="help-text" style="margin-top:6px">
              Die Steuer-Dienste der <code>huawei_solar</code>-Integration fehlen.
              Ohne sie kann der Optimizer die Batterie <strong>nicht ansteuern</strong>
              (weder Laden blockieren noch entladen). Richte die
              <code>huawei_solar</code>-Integration mit der Option
              <strong>„Enable battery control"</strong> ein (erfordert den
              Installer-Login) und prüfe dann erneut.
            </div>
            <button class="btn-secondary" data-action="redetect-sensors" style="margin-top:10px">Erneut prüfen</button>
          </div>
        </div>`;
    }

    // Huawei Master/Slave: SOC wird treiberseitig kombiniert.
    // Da die Anlage keinen Kapazitäts-Sensor liefert, wird die Kapazität je
    // Batterie manuell eingetragen → gewichteter SOC + korrekte Gesamtkapazität.
    const huaweiDevs = (this._detectedSensors && this._detectedSensors.huawei_battery_devices) || [];
    if (this._wizardData.inverter_type === "huawei_sun2000" && huaweiDevs.length >= 2) {
      const caps = this._wizardData.huawei_battery_capacities || {};
      const fields = huaweiDevs.map(dev => `
        <div class="field-group" style="margin-bottom:10px">
          <label>Kapazität „${this._escapeHtml(dev.name ?? "")}" (kWh) *</label>
          <input type="number" data-field="huawei_cap_${dev.id}"
                 value="${caps[dev.id] || ""}" min="1" max="100" step="0.5" placeholder="z.B. 10">
        </div>`).join("");
      const sum = huaweiDevs.reduce((a, d) => a + (parseFloat(caps[d.id]) || 0), 0);
      return `
        ${detectionInfo}
        <div style="display:flex;gap:12px;padding:14px;border-left:3px solid var(--primary-color);background:var(--secondary-background-color);border-radius:6px;margin-bottom:16px">
          <ha-icon icon="mdi:battery-sync" style="--mdc-icon-size:28px;color:var(--primary-color);flex-shrink:0"></ha-icon>
          <div>
            <strong>${huaweiDevs.length} Batterien — SOC wird kombiniert.</strong>
            <div class="help-text" style="margin-top:6px">
              Der Ladestand wird kapazitätsgewichtet aus beiden Batterien berechnet
              (<code>sensor.eeg_energy_optimizer_combined_soc</code>). Diese Anlage
              liefert keinen Kapazitäts-Sensor — trage daher die nutzbare Kapazität
              je Batterie ein (steht meist im Gerätenamen):
            </div>
          </div>
        </div>
        ${fields}
        ${sum > 0
          ? `<div class="help-text">Gesamtkapazität: <strong>${sum} kWh</strong></div>`
          : `<div class="help-text" style="color:var(--warning-color,#ffa600)">Bitte die Kapazität beider Batterien eintragen.</div>`}`;
    }

    // Auto-select capacity mode: if sensor was detected, pick "sensor"; else "manual"
    // Re-evaluate after detection (don't cache stale pre-detection default)
    // SolaX has no capacity sensor — always default to manual
    if ((this._wizardData.inverter_type === "solax_gen4" || this._wizardData.inverter_type === "victron_ess") && !this._capacityModeUserSet) {
      this._capacityMode = "manual";
    } else if (!this._capacityMode || (detected && !this._capacityModeUserSet)) {
      this._capacityMode = this._wizardData.battery_capacity_sensor ? "sensor" : "manual";
    }
    const capSensor = this._capacityMode === "sensor";

    const capSensorHtml = capSensor ? this._entityPickerHtml(
      "battery_capacity_sensor",
      this._wizardData.battery_capacity_sensor,
      "Sensor für Batteriekapazität",
      this._wizardData.inverter_type === "huawei_sun2000"
        ? "Gesamtkapazität der Batterie in kWh oder Wh (Huawei: sensor.batterien_akkukapazitat)."
        : "Gesamtkapazität der Batterie in kWh oder Wh.",
      "sensor"
    ) : "";

    const capManualHtml = !capSensor ? `
      <div class="field-group">
        <label>Batteriekapazität (in kWh)</label>
        <input type="number" data-field="battery_capacity_kwh"
               value="${this._wizardData.battery_capacity_kwh || ""}"
               min="1" max="100" step="0.5"
               placeholder="z.B. 10">
        <div class="help-text">${this._wizardData.inverter_type === "huawei_sun2000"
          ? "z.B. 10 für LUNA2000-10, 15 für LUNA2000-15"
          : this._wizardData.inverter_type === "solax_gen4"
          ? "z.B. 5.8 für Triple Power T58, 11.6 für zwei Module"
          : this._wizardData.inverter_type === "sma_smart_energy"
          ? "z.B. 10.2 für BYD Battery-Box Premium HVS 10.2 (SMA liefert keinen Kapazitätssensor)"
          : this._wizardData.inverter_type === "sigenergy_sigenstor"
          ? "Sigenergy liefert die Kapazität normalerweise als Sensor (Rated Energy Capacity) — manuell nur, wenn er fehlt"
          : this._wizardData.inverter_type === "victron_ess"
          ? "Victron meldet die Kapazität nur in Ah — hier die Nennkapazität in kWh eintragen, z.B. 20.48 für vier Pytes V5 mit je 5,12 kWh"
          : "Nutzbare Gesamtkapazität deines Batteriespeichers in kWh"}</div>
      </div>` : "";

    return `
      ${detectionInfo}
      ${this._entityPickerHtml(
        "battery_soc_sensor",
        this._wizardData.battery_soc_sensor,
        "Sensor für Batterieladezustand (SOC) *",
        this._wizardData.inverter_type === "huawei_sun2000"
          ? "Der SOC-Sensor zeigt den aktuellen Ladestand deiner Batterie in Prozent (Huawei: sensor.batteries_batterieladung)."
          : "Der SOC-Sensor zeigt den aktuellen Ladestand deiner Batterie in Prozent.",
        "sensor"
      )}
      <div class="field-group">
        <label>Batteriekapazität *</label>
        <div class="cap-mode-cards">
          <div class="cap-mode-card ${!capSensor ? "selected" : ""}" data-action="set-cap-mode-card" data-value="manual">
            <ha-icon icon="mdi:pencil-box-outline"></ha-icon>
            <span>Manuell eingeben</span>
          </div>
          <div class="cap-mode-card ${capSensor ? "selected" : ""}" data-action="set-cap-mode-card" data-value="sensor">
            <ha-icon icon="mdi:auto-fix"></ha-icon>
            <span>Über Sensor</span>
          </div>
        </div>
        ${capSensor && this._wizardData.inverter_type === "huawei_sun2000" ? `<div class="help-text" style="margin-top:8px;margin-bottom:8px">
          Bei Huawei ist der Kapazitätssensor standardmäßig deaktiviert.
          <button class="btn-link" data-action="show-dialog" data-dialog="capacity_sensor">Anleitung zur Aktivierung</button>
        </div>` : ""}
      </div>
      ${capSensorHtml}
      ${capManualHtml}`;
  }

  /* ── Schritte: Anlage & Batterie, Tarife & Gemeinschaft ── */

  _featureCard(opts) {
    // Einheitliche Optik für alle Ein/Aus-Optionen: anklickbare Karte mit
    // Titel, Erklärung und Zustandsabzeichen — wie bisher schon bei der
    // Einspeisegrenze. Die Felder der Option erscheinen nur, wenn sie an ist.
    const { on, action, target, feature, icon, titel, beschreibung, params } = opts;
    // data-on tragt den Zustand mit, den die Karte ANZEIGT. Die Schalter
    // invertieren ihn, statt den Datensatz selbst zu befragen — dort steht
    // der Schluessel bei einer frischen Einrichtung noch gar nicht, und die
    // Vorgaben sind je Option verschieden (PeakShare an, Einspeisegrenze aus).
    const zustand = `data-on="${on ? "1" : "0"}"`;
    const attrs = feature
      ? `data-action="${action}" data-feature="${feature}" ${zustand}`
      : `data-action="${action}" data-target="${target}" ${zustand}`;
    return `
      <div class="feature-toggle">
        <div class="feature-card ${on ? "selected" : ""}" ${attrs} style="cursor:pointer">
          <div class="feature-card-header">
            <ha-icon icon="${icon}"></ha-icon>
            <div class="feature-card-text">
              <span class="feature-title">${titel}</span>
              <span class="feature-desc">${beschreibung}</span>
            </div>
            <div class="feature-badge ${on ? "on" : "off"}">${on ? "Aktiv" : "Aus"}</div>
          </div>
          <div style="text-align:center;font-size:12px;color:var(--secondary-text-color);margin-top:4px">Zum ${on ? "Deaktivieren" : "Aktivieren"} hier klicken</div>
        </div>
        ${on && params ? `<div class="feature-params">${params}</div>` : ""}
      </div>`;
  }

  _wallboxFields(d, prefix) {
    // Wallbox-Anbindung. Vorerst kennt die Integration nur die Ambibox, der
    // Typ steht trotzdem als Auswahl da — wie beim Wechselrichter, damit
    // weitere Fabrikate dazukommen können, ohne die Einstellungen umzubauen.
    // Gelesen wird nur: angestecktes Fahrzeug anzeigen. Laden und Entladen
    // steuert die Optimierung (noch) nicht.
    const typ = d.wallbox_type || "";
    const res = this._ambiboxProbeResult;
    const probeBox = !res ? "" : (res.success
      ? `<div class="help-text" style="margin-top:8px;padding:10px 12px;background:var(--success-color,#4caf50)18;border-left:3px solid var(--success-color,#4caf50);border-radius:4px">
           <strong>Verbindung steht.</strong><br>
           ${res.verbunden
             ? `Fahrzeug angesteckt — ${this._escapeHtml(res.session_text || "Zustand unbekannt")}${res.soc_pct != null ? `, Ladestand ${fmtDe(res.soc_pct, 0)} %` : ""}${res.kapazitaet_kwh ? `, Kapazität ${fmtDe(res.kapazitaet_kwh, 1)} kWh` : ""}.`
             : "Kein Fahrzeug angesteckt — die Wallbox antwortet trotzdem."}
           ${res.protokoll ? `<br>Ladeprotokoll: ${this._escapeHtml(res.protokoll)}` : ""}
           ${res.control_mode_text ? `<br>Steuerbarkeit laut Wallbox: ${this._escapeHtml(res.control_mode_text)}` : ""}
         </div>`
      : `<div class="help-text" style="margin-top:8px;padding:10px 12px;background:var(--error-color,#f44336)18;border-left:3px solid var(--error-color,#f44336);border-radius:4px">
           ${this._escapeHtml(res.error || "Verbindung fehlgeschlagen.")}
         </div>`);

    return `
      <div class="field-group">
        <label>Typ der Wallbox</label>
        <select data-field="${prefix}wallbox_type">
          <option value="" ${typ === "" ? "selected" : ""}>Keine</option>
          <option value="ambibox" ${typ === "ambibox" ? "selected" : ""}>Ambibox (ambiCHARGE)</option>
        </select>
        <div class="help-text">Bindet eine Wallbox per Modbus TCP an, um das angesteckte Fahrzeug anzuzeigen — Ladestand, Ladeleistung und Zustand der Ladesitzung. Gesteuert wird sie nur mit „Auto als Batterie“ weiter unten.</div>
      </div>
      ${typ === "ambibox" ? `
      <div style="display:flex;gap:12px;flex-wrap:wrap">
      <div class="field-group" style="flex:3;min-width:220px">
        <label>Adresse der Ambibox (IP oder Hostname) *</label>
        <input type="text" data-field="${prefix}ambibox_host" value="${this._escapeHtml(d.ambibox_host || "")}" placeholder="z.B. 192.168.1.70">
        <div class="help-text">Nur die Adresse, keine URL — also <code>192.168.1.70</code> statt <code>http://192.168.1.70/</code> (eine URL wird beim Speichern automatisch gekürzt). Modbus TCP muss in der Ambibox freigeschaltet sein.</div>
      </div>
      <div class="field-group" style="flex:1;min-width:110px">
        <label>Modbus-Port</label>
        <input type="number" data-field="${prefix}ambibox_port" value="${d.ambibox_port ?? 502}" min="1" max="65535" step="1">
      </div>
      </div>
      <div style="display:flex;gap:12px;flex-wrap:wrap">
      <div class="field-group" style="flex:1;min-width:220px">
        <label>Modbus-Unit-ID</label>
        <input type="number" data-field="${prefix}ambibox_unit_id" data-leer="vorgabe" value="${zahlGesetzt(d.ambibox_unit_id) ? d.ambibox_unit_id : 1}" min="1" max="247" step="1" placeholder="1">
        <div class="help-text">Bleibt üblicherweise auf 1. Nur ändern, wenn die Ambibox hinter einem Gateway hängt, das die Geräte durchnummeriert.</div>
      </div>
      <div class="field-group" style="flex:1;min-width:220px">
        <label>Ladepunkt</label>
        <input type="number" data-field="${prefix}ambibox_connector" value="${d.ambibox_connector ?? 1}" min="1" max="10" step="1">
        <div class="help-text">Die Ambibox führt bis zu zehn Ladepunkte. Bei einer einzelnen Wallbox ist es der erste.</div>
      </div>
      </div>
      <div class="field-group">
        <label>Vorzeichen des Leistungssollwerts</label>
        <select data-field="${prefix}ambibox_charge_sign">
          <option value="negative" ${(d.ambibox_charge_sign || "negative") === "negative" ? "selected" : ""}>Negativ = laden (Vorgabe)</option>
          <option value="positive" ${d.ambibox_charge_sign === "positive" ? "selected" : ""}>Positiv = laden</option>
        </select>
        <div class="help-text">Welche Richtung die Wallbox als Laden versteht, steht in keiner Unterlage. Die Vorgabe folgt der einzigen bekannten fremden Umsetzung. Lädt das Auto beim Handbetrieb in die falsche Richtung oder gar nicht, hier umstellen.</div>
      </div>
      ${this._autoEntladenFeld(d, prefix)}
      ${this._autoBatterieFelder(d, prefix)}
      <button class="btn-secondary btn-tap" data-action="test-ambibox" data-prefix="${prefix}" ${this._ambiboxProbing ? "disabled" : ""} style="margin-top:4px">
        <ha-icon icon="mdi:lan-connect" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
        ${this._ambiboxProbing ? "Teste…" : "Verbindung testen"}
      </button>
      ${probeBox}` : ""}`;
  }

  // Entladen erlauben: ein Schalter für Handtest und „Auto als Batterie“.
  // Aus, bis man ihn bewusst einschaltet — die Ambibox kann mit „Force
  // Discharge“ auch Autos entladen, deren Hersteller das nicht freigibt
  // (DIN 70121). Eingeschaltet steht die Warnung dauerhaft darunter.
  _autoEntladenFeld(d, prefix) {
    const an = d.ambibox_entladen === true;
    return `
      <div class="field-group">
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
          <input type="checkbox" data-field="${prefix}ambibox_entladen" ${an ? "checked" : ""}>
          <div>
            <div style="font-weight:500">Entladen erlauben</div>
            <div class="help-text" style="margin-top:4px">Das Auto darf Strom ans Haus zurückgeben — im Testbetrieb und mit „Auto als Batterie“. Aus: Das Auto wird nur geladen, nie entladen.</div>
          </div>
        </label>
        ${an ? `<div class="help-text" data-entladen-warnung style="margin-top:8px;padding:10px 12px;background:var(--error-color,#f44336)18;border-left:3px solid var(--error-color,#f44336);border-radius:4px">
          <strong>Entladen auf eigene Gefahr.</strong> ${ENTLADEN_GEFAHR}
          Nur einschalten, wenn der Hersteller des Autos das Rückspeisen freigibt oder du dieses Risiko bewusst trägst.
        </div>` : ""}
      </div>`;
  }

  _autoBatterieFelder(d, prefix) {
    // Auto als Batterie: ein Ladestand-Balken 0–100 % mit drei Reglern statt
    // drei Zahlenfeldern. Die Regler sind übereinandergelegte <input
    // type="range"> — bedienbar mit Maus, Finger und Tastatur, gespeichert
    // über data-field wie jedes andere Feld. Während des Ziehens wird nicht
    // gerendert (das risse den Regler aus der Hand), _autoReglerSync zieht
    // Farben und Beschriftung direkt im DOM nach.
    const an = !!d.auto_batterie;
    const kopf = `
      <div class="field-group">
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
          <input type="checkbox" data-field="${prefix}auto_batterie" ${an ? "checked" : ""}>
          <div>
            <div style="font-weight:500">Auto als Batterie (Beta)</div>
            <div class="help-text" style="margin-top:4px">Solange das Auto angesteckt ist, steuert der Optimizer die Wallbox selbst. Was er mit dem Auto tut, hängt von dessen Ladestand ab — eingestellt mit den ${d.ambibox_entladen === true ? "drei" : "zwei"} Reglern. Ins Netz speist das Auto nicht${d.ambibox_entladen === true ? "" : ", und ohne „Entladen erlauben“ gibt es auch dem Haus nichts ab"}.</div>
          </div>
        </label>
      </div>`;
    if (!an) return kopf;
    const w = this._autoReglerWerte(d);
    const regler = (key, wert, titel, versteckt = false) => `
          <input type="range" class="auto-regler-input" data-auto-regler="${key}" data-prefix="${prefix}"
                 data-field="${prefix}${key}" min="0" max="100" step="1" value="${wert}"
                 aria-label="${titel}" title="${titel}"${versteckt ? " hidden" : ""}>`;
    return `${kopf}
      <div class="field-group">
        <label>Kapazität des Autos (kWh) *</label>
        <input type="number" data-field="${prefix}auto_kapazitaet_kwh" data-leer="vorgabe" value="${zahlGesetzt(d.auto_kapazitaet_kwh) && Number(d.auto_kapazitaet_kwh) > 0 ? d.auto_kapazitaet_kwh : ""}" min="1" max="250" step="1">
        <div class="help-text">Die meisten Autos melden sie der Wallbox nicht. Nutzbare Kapazität laut Datenblatt.</div>
      </div>
      <div class="field-group auto-regler" data-auto-regler-box="${prefix}">
        <label>Was der Optimizer bei welchem Ladestand tut</label>
        <div class="auto-regler-leiste">
          <div class="auto-regler-spur" data-auto-spur></div>
          <div class="auto-regler-soc" data-auto-soc hidden></div>
          ${regler("auto_min_pct", w.min, "Mindestladezustand")}
          ${regler("auto_haus_ab_pct", w.haus, "Hausverbrauch decken ab", !w.entladen)}
          ${regler("auto_max_pct", w.max, "Ladegrenze")}
        </div>
        <div class="auto-regler-skala"><span>0 %</span><span>50 %</span><span>100 %</span></div>
        <div class="auto-regler-legende" data-auto-legende></div>
      </div>
      <div class="field-group">
        <label>Ladeleistung unter dem Mindestladezustand (kW)</label>
        <input type="number" data-field="${prefix}auto_netz_kw" data-leer="vorgabe" value="${zahlGesetzt(d.auto_netz_kw) ? d.auto_netz_kw : 6}" min="1.4" max="22" step="0.1" placeholder="6">
        <div class="help-text">Liegt das Auto unter dem Mindestladezustand, lädt es mit dieser Leistung, auch aus dem Netz — die Hausbatterie gibt dafür nichts her. 3,7 kW entspricht einphasig 16 A, 11 kW dreiphasig 16 A.</div>
      </div>`;
  }

  _autoReglerWerte(d) {
    const zahl = (v, vorgabe) => {
      const x = parseFloat(v);
      return Number.isFinite(x) ? Math.min(100, Math.max(0, x)) : vorgabe;
    };
    const entladen = d.ambibox_entladen === true;
    const min = zahl(d.auto_min_pct, 50);
    if (!entladen) {
      // Ohne Entladen gibt es keinen Bereich „Hausbatterie“: zwei Regler,
      // „Hausverbrauch ab“ bleibt nur zwischen ihnen eingeklemmt erhalten
      // (Speichern prüft min ≤ haus ≤ max), angezeigt wird er nicht.
      const max = Math.max(min, zahl(d.auto_max_pct, 100));
      const haus = Math.min(Math.max(min, zahl(d.auto_haus_ab_pct, 85)), max);
      return { min, haus, max, entladen };
    }
    // Mit Entladen liegt „Hausverbrauch ab“ mindestens AUTO_HAUS_AB_ABSTAND
    // über dem Mindestladezustand (wie einstellung_pruefen): sonst lädt das
    // Auto unter min aus dem Netz und entlädt es gleich wieder ins Haus.
    const minE = Math.min(min, 100 - AUTO_HAUS_AB_ABSTAND);
    const haus = Math.max(minE + AUTO_HAUS_AB_ABSTAND, zahl(d.auto_haus_ab_pct, 85));
    const max = Math.max(haus, zahl(d.auto_max_pct, 100));
    return { min: minE, haus, max, entladen };
  }

  _autoReglerEingabe(el) {
    // Ein Regler darf seine Nachbarn nicht überholen: Mindestladezustand ≤
    // Hausverbrauch-ab ≤ Ladegrenze. Er bleibt am Nachbarn stehen, statt ihn
    // mitzuschieben — so ändert ein Zug immer nur den Wert, den man anfasst.
    const prefix = el.dataset.prefix || "";
    const d = prefix === "settings_" ? this._settingsData : this._wizardData;
    const key = el.dataset.autoRegler;
    const w = this._autoReglerWerte(d);
    let v = parseFloat(el.value) || 0;
    // Ohne Entladen ist „Hausverbrauch ab“ unsichtbar: Mindestladezustand
    // und Ladegrenze klemmen nur aneinander.
    const untenNachbar = w.entladen ? w.haus : w.min;
    const obenNachbar = w.entladen ? w.haus - AUTO_HAUS_AB_ABSTAND : w.max;
    if (key === "auto_min_pct") v = Math.min(v, obenNachbar);
    if (key === "auto_haus_ab_pct") v = Math.min(Math.max(v, w.min + AUTO_HAUS_AB_ABSTAND), w.max);
    if (key === "auto_max_pct") v = Math.max(v, untenNachbar);
    if (String(v) !== el.value) el.value = String(v);
    d[key] = v;
    if (!w.entladen) {
      // Den unsichtbaren Regler mitziehen, damit min ≤ haus ≤ max gilt.
      const n = this._autoReglerWerte(d);
      d.auto_haus_ab_pct = n.haus;
      const haus = el.closest("[data-auto-regler-box]")?.querySelector('[data-auto-regler="auto_haus_ab_pct"]');
      if (haus) haus.value = String(n.haus);
    }
    this._autoReglerSync(prefix);
  }

  // Welcher der drei Regler (0 min, 1 haus, 2 max) bei gleichen Werten oben
  // liegen soll, oder null. Je Gruppe gleicher Werte: der unterste darf nur
  // nach unten, der oberste nur nach oben. Über 50 % ist „nach unten“ der
  // wahrscheinliche Weg, sonst „nach oben“ — wer davon nicht wegkann (am
  // Rand 0/100 oder am Nachbarn außerhalb der Gruppe), gibt an den anderen ab.
  _autoReglerOben(werte) {
    for (let lo = 0; lo < 2; lo++) {
      if (werte[lo] !== werte[lo + 1]) continue;
      const hi = werte[2] === werte[lo] ? 2 : lo + 1;
      const v = werte[lo];
      // „Hausverbrauch ab“ kann nur bis Mindestladezustand + Abstand hinunter.
      const runterGrenze = lo === 0 ? 0 : werte[lo - 1] + AUTO_HAUS_AB_ABSTAND;
      const raufGrenze = hi === 2 ? 100 : werte[hi + 1];
      const runter = v > runterGrenze;
      const rauf = v < raufGrenze;
      if (v > 50) return runter ? lo : (rauf ? hi : lo);
      return rauf ? hi : (runter ? lo : hi);
    }
    return null;
  }

  _autoReglerSync(prefix) {
    const box = this._shadow?.querySelector(`[data-auto-regler-box="${prefix}"]`);
    if (!box) return;
    const d = prefix === "settings_" ? this._settingsData : this._wizardData;
    const { min, max, entladen } = this._autoReglerWerte(d);
    // Ohne Entladen kein grüner Bereich: alles bis zur Ladegrenze ist
    // „nur mit PV-Überschuss laden“.
    const haus = entladen ? this._autoReglerWerte(d).haus : max;
    const FARBE = { netz: "#ef6c00", pv: "#fbc02d", haus: "#43a047", aus: "var(--divider-color,#bbb)" };
    const spur = box.querySelector("[data-auto-spur]");
    if (spur) {
      spur.style.background = `linear-gradient(to right,
        ${FARBE.netz} 0% ${min}%, ${FARBE.pv} ${min}% ${haus}%,
        ${FARBE.haus} ${haus}% ${max}%, ${FARBE.aus} ${max}% 100%)`;
    }
    // Regler auf demselben Wert: oben (greifbar) muss einer liegen, der noch
    // wegkann — sonst klemmt z. B. „Hausverbrauch ab" zwischen seinen
    // Nachbarn fest und die anderen beiden liegen darunter (85/85/85).
    const inputs = [...box.querySelectorAll("[data-auto-regler]")];
    inputs.forEach((el, i) => { el.style.zIndex = String(i + 2); });
    if (entladen) {
      const oben = this._autoReglerOben([min, haus, max]);
      if (oben != null && inputs[oben]) inputs[oben].style.zIndex = "10";
    } else if (min === max) {
      // Zwei Regler auf demselben Wert: über 50 % muss der untere weg können.
      const el = inputs.find(i => i.dataset.autoRegler === (min > 50 ? "auto_min_pct" : "auto_max_pct"));
      if (el) el.style.zIndex = "10";
    }
    // Ladestand des angesteckten Autos als Marke — zeigt, in welchem Bereich
    // es gerade steht.
    const socEl = box.querySelector("[data-auto-soc]");
    const soc = parseFloat(this._readState?.(this._entityIds?.auto_ladestand)?.state);
    if (socEl) {
      if (Number.isFinite(soc)) {
        socEl.hidden = false;
        socEl.style.left = `${Math.min(100, Math.max(0, soc))}%`;
        socEl.title = `Auto jetzt: ${fmtDe(soc, 0)} %`;
      } else {
        socEl.hidden = true;
      }
    }
    const kap = parseFloat(d.auto_kapazitaet_kwh);
    const kwh = (von, bis) => (kap > 0 && bis > von ? ` · ${fmtDe(kap * (bis - von) / 100, 0)} kWh` : "");
    const zeile = (farbe, von, bis, titel, text) => bis > von || (von === bis && titel === "") ? `
      <div class="auto-regler-zeile">
        <span class="auto-regler-punkt" style="background:${farbe}"></span>
        <div><strong>${fmtDe(von, 0)}–${fmtDe(bis, 0)} %: ${titel}</strong>${kwh(von, bis)}<br>
        <span class="help-text">${text}</span></div>
      </div>` : "";
    const legende = box.querySelector("[data-auto-legende]");
    if (legende) {
      const bereich = !Number.isFinite(soc) ? null
        : soc < min ? "aus dem Netz laden" : soc < haus ? "nur mit PV-Überschuss laden"
        : soc < max ? "Hausbatterie" : "nicht laden";
      legende.innerHTML =
        (bereich ? `<div class="help-text">Auto jetzt: <strong>${fmtDe(soc, 0)} %</strong> (Strich) — ${bereich}.</div>` : "") +
        zeile(FARBE.netz, 0, min, "aus dem Netz laden",
          "Bis zum Mindestladezustand wird sofort geladen, auch mit Netzstrom. Die Hausbatterie gibt dafür nichts her.") +
        zeile(FARBE.pv, min, haus, "nur mit PV-Überschuss laden",
          "Das Auto bekommt, was sonst ins Netz ginge. Die Hausbatterie lädt zuerst.") +
        zeile(FARBE.haus, haus, max, "Hausbatterie",
          "Lädt mit PV-Überschuss und deckt den Hausverbrauch, wenn der Plan entladen will — speist nie ins Netz und lädt nie die Hausbatterie.") +
        zeile(FARBE.aus, max, 100, "nicht laden",
          "Über der Ladegrenze lädt der Optimizer das Auto nicht weiter.");
    }
  }

  _controlHint(inverterType) {
    // Nur der Sonderfall wird gemeldet. Die Bestaetigung „wird gesteuert" war
    // Rauschen: dass gesteuert wird, ist der Normalfall, und ob gerade
    // gestellt wird, sagt der Modus-Schalter im Dashboard.
    if (SCHEDULE_CONTROL_INVERTERS.includes(inverterType)) return "";
    return `<div class="help-text" style="margin-bottom:16px;padding:10px 12px;background:var(--info-color,#2196f3)18;border-left:3px solid var(--info-color,#2196f3);border-radius:4px">
           <ha-icon icon="mdi:information-outline" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
           Für diesen Wechselrichter wird der Optimierungsplan nur berechnet und angezeigt — die Steuerung ist derzeit nur für Fronius, Huawei, Kostal, Sigenergy, SMA, SolaX und Victron verfügbar.
         </div>`;
  }

  _verguetungFields(d, prefix) {
    // Nur die Vergütungsseite: was eine eingespeiste Kilowattstunde bringt.
    // Was sie kostet, steht in _kostenFields. Wizard (prefix="") und
    // Einstellungen (prefix="settings_") zeigen dasselbe.
    // Bei festem Wert gibt es auch einen Nachtsatz — mancher Einspeisevertrag
    // vergütet nachts anders, auch ganz ohne Gemeinschaft. Die OeMAG kennt
    // keinen Nachtsatz, dort entfällt das Feld (das Backend ignoriert einen
    // gespeicherten Wert bei Quelle OeMAG ohnehin).
    const quelle = d.schedule_feedin_source || "manual";
    const quelleOemagSchaetzung = quelle === "oemag_estimate";
    const quelleOemag = quelle === "oemag" || quelleOemagSchaetzung;
    const quelleSpot = quelle === "spot";
    const quelleSunny = quelle === "awattar_sunny";
    const quelleEagSchaetzung = quelle === "energie_ag_estimate";
    const quelleEag = quelle === "energie_ag" || quelleEagSchaetzung;

    // Ansicht mit OeMAG-/Spot-/SUNNY-Wert geöffnet (Wizard-Rücksprung,
    // gespeicherte Auswahl): den Tarif holen, statt „Noch kein Tarif
    // geholt" zu zeigen.
    if (quelleOemag) this._ensureOemagTarif();
    if (quelleSpot) this._ensureSpotStatus();
    if (quelleSunny) this._ensureSunnyStatus();
    if (quelleEag) this._ensureEnergieAgStatus();

    // Der OeMAG-Wert kommt aus einer HTML-Tabelle. Deshalb steht hier immer
    // dabei, aus welchem Monat er ist und wie alt der Abruf — bricht das
    // Lesen, bleibt der letzte Wert stehen, und nur das Alter verrät es.
    const o = this._oemagStatus;
    const monate = ["", "Jänner", "Februar", "März", "April", "Mai", "Juni",
                    "Juli", "August", "September", "Oktober", "November", "Dezember"];
    let oemagZeile;
    if (this._oemagBusy) {
      oemagZeile = "Tarif wird geholt…";
    } else if (o && o.preis) {
      const alter = o.alter_minuten == null
        ? ""
        : o.alter_minuten < 60
          ? `, geholt vor ${o.alter_minuten} min`
          : `, geholt vor ${Math.round(o.alter_minuten / 60)} h`;
      oemagZeile = `<strong>${fmtDe(o.preis * 100, 3)} ct/kWh</strong>`
        + (o.monat ? ` (Stand ${monate[o.monat] || o.monat})` : "") + alter
        + (o.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(o.fehler)}` : "");
    } else if (o && o.fehler) {
      oemagZeile = `Kein Tarif gelesen (${this._escapeHtml(o.fehler)}) — es gilt der fest eingetragene Wert.`;
    } else {
      oemagZeile = "Noch kein Tarif geholt.";
    }
    // Hochrechnung des laufenden Monats (oemag_schaetzung.py): Wert, Monat,
    // Datenstand und Korridor — die Herleitung steht dabei, weil der Wert
    // eine Schätzung ist und man sehen soll, worauf sie fußt.
    let schaetzZeile = "";
    if (quelleOemagSchaetzung) {
      const sch = o?.schaetzung;
      if (this._oemagBusy) {
        schaetzZeile = "Hochrechnung läuft…";
      } else if (sch && sch.preis) {
        const stand = sch.solar_bis
          ? `, Daten bis ${new Date(sch.solar_bis).toLocaleString("de-AT", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}`
          : "";
        const korridor = sch.korridor_von != null
          ? `, Korridor ${fmtDe(sch.korridor_von * 100, 3)}–${fmtDe(sch.korridor_bis * 100, 3)} ct (${this._escapeHtml(sch.anker_quelle ?? "")})`
          : ", ohne Korridor — Quartalspreis der E-Control nicht lesbar";
        schaetzZeile = `<strong>${fmtDe(sch.preis * 100, 3)} ct/kWh</strong> für ${monate[sch.monat] || "den laufenden Monat"}`
          + ` — aus ${sch.slots} Viertelstunden${stand}${korridor}`
          + (sch.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(sch.fehler)}` : "");
      } else if (sch && sch.fehler) {
        schaetzZeile = `Hochrechnung nicht möglich (${this._escapeHtml(sch.fehler)}) — es gilt der zuletzt veröffentlichte Monat.`;
      } else {
        schaetzZeile = "Noch nicht hochgerechnet — bis dahin gilt der zuletzt veröffentlichte Monat.";
      }
    }
    const schaetzBlock = quelleOemagSchaetzung ? `
        <label>OeMAG-Einspeisetarif, laufender Monat hochgerechnet</label>
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${schaetzZeile}</div>
        <div class="help-text">Rechnet den laufenden Monat so, wie die OeMAG ihn am Monatsende festlegt: Day-Ahead-Stundenpreise (aWATTar), gewichtet mit der österreichischen PV-Erzeugung (Energy-Charts), begrenzt auf 60–100 % des Quartalspreises der E-Control, abzüglich Ausgleichsenergie. Im Rückblick trifft das den veröffentlichten Wert auf rund 0,2 ct; in der ersten Monatswoche schwankt die Hochrechnung noch um bis zu 1,5 ct. Aktualisiert alle drei Stunden.</div>
        <label style="margin-top:8px">Zuletzt veröffentlicht</label>` : `
        <label>OeMAG-Einspeisetarif</label>`;
    const oemagBlock = `
      <div class="field-group">${schaetzBlock}
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${oemagZeile}</div>
        <div class="help-text">Wird zweimal täglich von oem-ag.at gelesen und wechselt monatlich; der laufende Monat erscheint dort erst zu Beginn des Folgemonats, bis dahin gilt ${quelleOemagSchaetzung ? "die Hochrechnung, ohne sie" : ""} der letzte veröffentlichte. Antwortet die Seite nicht, bleibt der zuletzt gelesene Wert stehen — und wenn es nie einen gab, der fest eingetragene.</div>
        <button class="btn-link" data-action="refresh-oemag" style="font-size:12px;padding:0" ${this._oemagBusy ? "disabled" : ""}>Jetzt holen</button>
      </div>`;
    // Spot-Status (aWATTar): aktueller Börsenpreis, Datenreichweite, Alter.
    const sp = this._spotStatus;
    let spotZeile;
    if (this._spotBusy) {
      spotZeile = "Preise werden geholt…";
    } else if (sp && sp.preis != null) {
      const alter = sp.alter_minuten == null
        ? ""
        : sp.alter_minuten < 60
          ? `, geholt vor ${sp.alter_minuten} min`
          : `, geholt vor ${Math.round(sp.alter_minuten / 60)} h`;
      const bis = sp.daten_bis
        ? `, Preise bis ${new Date(sp.daten_bis).toLocaleString("de-AT", { weekday: "short", hour: "2-digit", minute: "2-digit" })}`
        : "";
      spotZeile = `Jetzt <strong>${fmtDe(sp.preis * 100, 2)} ct/kWh</strong> an der Börse${bis}${alter}`
        + (sp.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(sp.fehler)}` : "");
    } else if (sp && sp.fehler) {
      spotZeile = `Keine Preise gelesen (${this._escapeHtml(sp.fehler)}) — es gilt der fest eingetragene Wert.`;
    } else {
      spotZeile = "Noch keine Preise geholt.";
    }
    const spotBlock = `
      <div class="field-group">
        <label>Marktgebiet</label>
        <select data-field="${prefix}spot_market_area">
          <option value="at" ${(d.spot_market_area || "at") === "de" ? "" : "selected"}>Österreich (EPEX Spot AT)</option>
          <option value="de" ${(d.spot_market_area || "at") === "de" ? "selected" : ""}>Deutschland (EPEX Spot DE)</option>
        </select>
      </div>
      <div class="field-group">
        <label>Spotpreis der Strombörse</label>
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${spotZeile}</div>
        <div class="help-text">Stündliche Day-Ahead-Preise über die freie aWATTar-API, aktualisiert stündlich; die Preise für morgen erscheinen am frühen Nachmittag. Bis dahin schreibt die Optimierung den Vortagsverlauf fort. Negative Börsenpreise gelten wirklich — der Fahrplan speist dann nicht ein, sondern speichert oder regelt ab. Antwortet die API nicht, gelten die zuletzt geholten Preise, ohne solche der fest eingetragene Wert.</div>
        <button class="btn-link" data-action="refresh-spot" style="font-size:12px;padding:0" ${this._spotBusy ? "disabled" : ""}>Jetzt holen</button>
      </div>
      <div class="field-group">
        <label>Abschlag des Vermarkters (ct/kWh)</label>
        <input type="number" data-field="${prefix}spot_feedin_fee" data-unit="ct"
               value="${Number(d.spot_feedin_fee ?? 0) !== 0 ? ctAus(d.spot_feedin_fee) : ""}"
               min="-20" max="20" step="0.01" placeholder="0 — voller Spotpreis">
        <div class="help-text">Was dein Abnahmevertrag je Kilowattstunde vom Börsenpreis abzieht (steht im Vertrag, oft 1–2 ct). Leer oder 0 heißt: du bekommst den vollen Spotpreis.</div>
      </div>
      <div class="field-group">
        <label>Abschlag des Vermarkters (% vom Börsenpreis)</label>
        <input type="number" data-field="${prefix}spot_feedin_fee_pct"
               value="${Number(d.spot_feedin_fee_pct ?? 0) !== 0 ? Number(d.spot_feedin_fee_pct) : ""}"
               min="0" max="100" step="0.1" placeholder="0 — kein prozentualer Abschlag">
        <div class="help-text">Zieht dein Vertrag einen Prozentsatz vom Börsenpreis ab, trage ihn hier ein. aWATTar SUNNY Spot 60min: <strong>19</strong> — 19 % auf den Betrag des Stundenpreises; bei negativen Börsenpreisen wird die Einspeisung dadurch noch teurer, der Fahrplan regelt dann ab. Cent- und Prozent-Abschlag wirken zusammen.</div>
      </div>`;
    // aWATTar SUNNY (fester Monatstarif): Wert der gewählten Vertragsvariante
    // mit Monat, Herkunft und Alter. Der Wert kommt aus einer Google-Tabelle
    // oder von der Tarifseite — beides kann brechen, deshalb steht immer
    // dabei, woher er ist und wie alt der Abruf. Vorschau und Fahrplan
    // nehmen dieselbe Variante (awattar_sunny_vertrag), auch ungespeichert.
    const sunnyVertrag = d.awattar_sunny_vertrag === "alt" ? "alt" : "neu";
    const su = this._sunnyStatus;
    const suWert = su ? su[sunnyVertrag] : null;
    let sunnyZeile;
    if (this._sunnyBusy) {
      sunnyZeile = "Tarif wird geholt…";
    } else if (suWert && suWert.preis != null) {
      const alter = su.alter_minuten == null
        ? ""
        : su.alter_minuten < 60
          ? `, geholt vor ${su.alter_minuten} min`
          : `, geholt vor ${Math.round(su.alter_minuten / 60)} h`;
      const stand = suWert.monat
        ? ` (Stand ${monate[suWert.monat] || suWert.monat}${suWert.jahr ? " " + suWert.jahr : ""})`
        : "";
      const herkunft = su.quelle === "tarifseite" ? ", von der Tarifseite" : "";
      sunnyZeile = `<strong>${fmtDe(suWert.preis * 100, 3)} ct/kWh</strong>${stand}${herkunft}${alter}`
        + (su.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(su.fehler)}` : "");
    } else if (su && su.fehler) {
      sunnyZeile = `Kein Tarif gelesen (${this._escapeHtml(su.fehler)}) — es gilt der fest eingetragene Wert.`;
    } else {
      sunnyZeile = "Noch kein Tarif geholt.";
    }
    const altBis = su?.alt_bis || "25.02.2026";
    const sunnyBlock = `
      <div class="field-group">
        <label>Vertragsabschluss</label>
        <select data-field="${prefix}awattar_sunny_vertrag">
          <option value="neu" ${sunnyVertrag === "neu" ? "selected" : ""}>nach dem ${altBis} (aktueller Tarif)</option>
          <option value="alt" ${sunnyVertrag === "alt" ? "selected" : ""}>bis ${altBis} (Altvertrag)</option>
        </select>
        <div class="help-text">aWATTar führt seit dem ${altBis} zwei SUNNY-Preisspalten, die je Monat um mehrere Cent auseinanderliegen können. Maßgeblich ist das Datum deines Vertragsabschlusses — es steht in der Vertragsbestätigung.</div>
      </div>
      <div class="field-group">
        <label>aWATTar SUNNY — Einspeisevergütung</label>
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${sunnyZeile}</div>
        <div class="help-text">Fester Netto-Preis je Monat: EEX-Monatsfuture der ersten zehn Handelstage des Vormonats, gewichtet mit dem PV-Lastprofil, abzüglich 9 % Vermarktung. aWATTar veröffentlicht ihn spätestens am 1. des Monats; gelesen wird zweimal täglich aus der Preistabelle „Berechnungsmethodik &amp; Preise" von aWATTar, zur Not von der Tarifseite. Fehlt der laufende Monat noch, gilt der jüngste veröffentlichte. Antwortet keine Quelle, bleibt der zuletzt gelesene Wert stehen — und wenn es nie einen gab, der fest eingetragene.</div>
        <button class="btn-link" data-action="refresh-sunny" style="font-size:12px;padding:0" ${this._sunnyBusy ? "disabled" : ""}>Jetzt holen</button>
      </div>`;
    // Energie AG „Team Sonne Float": Referenzmarktwert Photovoltaik § 13 EAG
    // minus Abschlag. Der Referenzmarktwert kommt von der E-Control —
    // derselben Stelle, auf die auch das Preisblatt der Energie AG verweist.
    // Angezeigt wird die gewählte Variante, auch ungespeichert; die
    // Mindestvergütung von 2 ct gibt es nur mit Stromliefervertrag.
    const eagVariante = d.energie_ag_variante === "loyal_float" ? "loyal_float" : "float";
    const ea = this._energieAgStatus;
    const eaWert = ea ? ea[eagVariante] : null;
    let eagZeile;
    if (this._energieAgBusy) {
      eagZeile = "Tarif wird geholt…";
    } else if (eaWert && eaWert.preis != null) {
      const alter = ea.alter_minuten == null
        ? ""
        : ea.alter_minuten < 60
          ? `, geholt vor ${ea.alter_minuten} min`
          : `, geholt vor ${Math.round(ea.alter_minuten / 60)} h`;
      const stand = eaWert.monat
        ? ` (Stand ${monate[eaWert.monat] || eaWert.monat}${eaWert.jahr ? " " + eaWert.jahr : ""})`
        : "";
      const referenz = ea.referenzwert != null
        ? ` — Referenzmarktwert ${fmtDe(ea.referenzwert * 100, 2)} ct abzüglich ${fmtDe((ea.abschlag ?? 0.015) * 100, 2)} ct`
        : "";
      eagZeile = `<strong>${fmtDe(eaWert.preis * 100, 3)} ct/kWh</strong>${stand}${referenz}${alter}`
        + (ea.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(ea.fehler)}` : "");
    } else if (ea && ea.fehler) {
      eagZeile = `Kein Tarif gelesen (${this._escapeHtml(ea.fehler)}) — es gilt der fest eingetragene Wert.`;
    } else {
      eagZeile = "Noch kein Tarif geholt.";
    }
    // Hochrechnung des laufenden Monats: derselbe Rohwert wie bei der
    // OeMAG-Schätzung, nur ohne Korridor und ohne Ausgleichsenergie.
    let eagSchaetzZeile = "";
    if (quelleEagSchaetzung) {
      const sch = ea?.schaetzung;
      if (this._energieAgBusy) {
        eagSchaetzZeile = "Hochrechnung läuft…";
      } else if (sch && sch[eagVariante] != null) {
        eagSchaetzZeile = `<strong>${fmtDe(sch[eagVariante] * 100, 3)} ct/kWh</strong>`
          + ` — hochgerechneter Referenzmarktwert ${fmtDe(sch.referenzwert * 100, 2)} ct`;
      } else {
        eagSchaetzZeile = "Noch keine Hochrechnung — es gilt der zuletzt veröffentlichte Monat.";
      }
    }
    const eagBlock = `
      <div class="field-group">
        <label>Preisvariante</label>
        <select data-field="${prefix}energie_ag_variante">
          <option value="float" ${eagVariante === "float" ? "selected" : ""}>Team Sonne Float</option>
          <option value="loyal_float" ${eagVariante === "loyal_float" ? "selected" : ""}>Team Sonne Loyal Float (mind. 2 ct)</option>
        </select>
        <div class="help-text">Die Mindestvergütung von 2 ct/kWh gilt nur mit aufrechtem Stromliefervertrag bei der Energie AG Vertrieb. Ohne ihn gilt „Team Sonne Float": derselbe Preis, aber ohne Untergrenze — er sinkt nie unter 0 ct. Im April 2026 war das der ganze Unterschied (0,20 gegen 2,00 ct).</div>
      </div>
      <div class="field-group">
        <label>Abschlag (ct/kWh)</label>
        <input type="number" data-field="${prefix}energie_ag_abschlag" data-unit="ct" data-leer="vorgabe"
               value="${zahlGesetzt(d.energie_ag_abschlag) ? ctAus(d.energie_ag_abschlag) : ""}"
               min="0" max="20" step="0.1" placeholder="1,5 — laut Preisblatt">
        <div class="help-text">Was die Energie AG vom Referenzmarktwert abzieht. Laut Preisblatt 1,5 ct/kWh, aber VPI-wertgesichert — steigt der Wert, trägst du ihn hier ein. Leer heißt 1,5 ct.</div>
      </div>
      <div class="field-group">
        <label>Energie AG — Einspeisevergütung</label>
        <div class="help-text" style="font-size:13px;color:var(--primary-text-color)">${eagZeile}</div>
        ${quelleEagSchaetzung ? `<div class="help-text" style="font-size:13px;color:var(--primary-text-color);margin-top:4px">Laufender Monat: ${eagSchaetzZeile}</div>` : ""}
        <div class="help-text">Die Energie AG rechnet den Preis für jeden Monat im Nachhinein: Referenzmarktwert Photovoltaik nach § 13 EAG, abzüglich des Abschlags. Der Referenzmarktwert ist der mit der österreichischen PV-Erzeugung gewichtete Mittelwert der Börsenpreise des Monats; veröffentlicht wird er von der E-Control, auf die auch das Preisblatt verweist — gelesen wird zweimal täglich von dort.${quelleEagSchaetzung ? " Weil ein Monat erst Anfang des Folgemonats erscheint, rechnet diese Auswahl den laufenden Monat aus Börsenpreis und PV-Erzeugung hoch und fällt auf den veröffentlichten zurück, solange sie das nicht kann." : " Ein Monat erscheint erst Anfang des Folgemonats — bis dahin gilt der davor. Wer stattdessen mit dem laufenden Monat rechnen will, wählt oben die Hochrechnung."} Antwortet die Quelle nicht, bleibt der zuletzt gelesene Wert stehen.</div>
        <button class="btn-link" data-action="refresh-energie-ag" style="font-size:12px;padding:0" ${this._energieAgBusy ? "disabled" : ""}>Jetzt holen</button>
      </div>`;
    return `
      <div class="field-group">
        <label>Standardvergütung — Quelle *</label>
        <select data-field="${prefix}schedule_feedin_source">
          <option value="manual" ${quelle === "manual" ? "selected" : ""}>Fester Wert</option>
          <option value="oemag" ${quelle === "oemag" ? "selected" : ""}>OeMAG-Einspeisetarif (zuletzt veröffentlichter Monat)</option>
          <option value="oemag_estimate" ${quelleOemagSchaetzung ? "selected" : ""}>OeMAG-Einspeisetarif (laufender Monat, hochgerechnet)</option>
          <option value="spot" ${quelleSpot ? "selected" : ""}>Spotpreis der Strombörse (stündlich, z. B. aWATTar SUNNY Spot 60min)</option>
          <option value="awattar_sunny" ${quelleSunny ? "selected" : ""}>aWATTar SUNNY (fester Monatstarif)</option>
          <option value="energie_ag" ${quelle === "energie_ag" ? "selected" : ""}>Energie AG Team Sonne Float (zuletzt veröffentlichter Monat)</option>
          <option value="energie_ag_estimate" ${quelleEagSchaetzung ? "selected" : ""}>Energie AG Team Sonne Float (laufender Monat, hochgerechnet)</option>
        </select>
        <div class="help-text">Was du bekommst, wenn die Energie nicht in einer Gemeinschaft landet. Der Fahrplan hält diesen Wert gegen den Bezugspreis und gegen die Vergütung der Gemeinschaften.</div>
      </div>
      ${quelleOemag ? oemagBlock : quelleSpot ? spotBlock : quelleSunny ? sunnyBlock : quelleEag ? eagBlock : `
      <div style="display:flex;gap:12px;flex-wrap:wrap">
        <div class="field-group" style="flex:1;min-width:140px">
          <label>Einspeisevergütung Tag (ct/kWh) *</label>
          <input type="number" data-field="${prefix}schedule_feedin_price" data-unit="ct"
                 value="${ctAus(d.schedule_feedin_price ?? 0.082)}" min="0" max="200" step="0.1">
        </div>
        <div class="field-group" style="flex:1;min-width:140px">
          <label>Einspeisevergütung Nacht (ct/kWh)</label>
          <input type="number" data-field="${prefix}schedule_feedin_price_night" data-unit="ct"
                 value="${Number(d.schedule_feedin_price_night ?? 0) > 0 ? ctAus(d.schedule_feedin_price_night) : ""}"
                 min="0" max="200" step="0.1" placeholder="wie am Tag">
        </div>
      </div>
      <div class="help-text" style="margin-bottom:16px">Was du für eingespeiste Energie bekommst. Die Optimierung hält sie gegen den Bezugspreis und entscheidet danach, ob eine Kilowattstunde besser ins Netz geht oder in die Batterie. Vergütet dein Vertrag nachts anders, trage den Nachtsatz ein — mit eingetragenem Nachtsatz erscheint darunter das Nachtfenster.</div>`}
      ${this._nachtfensterFelder(d, prefix)}`;
  }

  // Das Nachtfenster gilt für ALLE Nachtsätze gleichermaßen — den der
  // Standardvergütung wie die der Gemeinschaften (verglichen wird immer, was
  // zum selben Zeitpunkt gilt). Es steht deshalb genau EINMAL hier bei der
  // Vergütung und erscheint, sobald irgendwo ein Nachtsatz eingetragen ist.
  // Zwei Eingabefelder für denselben Schlüssel darf es nicht geben: beim
  // Speichern liest das Panel das komplette DOM nach, und das unveränderte
  // Zweitfeld würde die Eingabe im ersten überschreiben.
  _nachtfensterFelder(d, prefix) {
    // Der Nachtsatz der Standardvergütung zählt nur bei Quelle „Fester
    // Wert": bei OeMAG und Spot wirkt er nicht (das Backend setzt ihn dort
    // auf „kein Nachttarif"), ein gespeicherter Altwert darf das Fenster
    // dann auch nicht einblenden. Die Nachtsätze der Gemeinschaften gelten
    // unabhängig von der Quelle.
    // Seit die Gemeinschaften ihr EIGENES Nachtfenster haben (in der
    // Gemeinschafts-Sektion, peakshare_night_*), gehört dieses Fenster
    // allein dem Nachtsatz der Standardvergütung — und der wirkt nur bei
    // Quelle „Fester Wert". Bei Spot/OeMAG erscheint hier nichts mehr.
    const quelleManual = (d.schedule_feedin_source || "manual") === "manual";
    if (!quelleManual) return "";
    // Das Fenster steht IMMER da, sobald die Quelle „Fester Wert" ist — auch
    // ohne eingetragenen Nachtsatz. Früher hing es zusätzlich am Nachtsatz
    // (> 0) und musste beim Tippen per Render nachgezogen werden; blieb der
    // Nachzug aus, fehlte das Fenster scheinbar grundlos und tauchte erst
    // beim nächsten Render auf (z. B. beim Umschalten des Expertenmodus).
    // Ein dauerhaft sichtbares Feld kann nicht klemmen. Pflicht ist es nur
    // mit Nachtsatz — nur dann trägt es den Stern.
    const nachtsatz = Number(d.schedule_feedin_price_night ?? 0) > 0;
    const stern = nachtsatz ? " *" : "";
    return `
      <div style="display:flex;gap:12px">
        <div class="field-group" style="flex:1">
          <label>Nachtfenster von${stern}</label>
          <input type="time" step="3600" data-field="${prefix}schedule_night_start" value="${d.schedule_night_start || "20:00"}">
        </div>
        <div class="field-group" style="flex:1">
          <label>Nachtfenster bis${stern}</label>
          <input type="time" step="3600" data-field="${prefix}schedule_night_end" value="${d.schedule_night_end || "06:00"}">
        </div>
      </div>
      <div class="help-text" style="margin-bottom:16px">Wann der Nachtsatz der Standardvergütung gilt. Darf über Mitternacht gehen. ${nachtsatz ? "" : "Ohne eingetragenen Nachtsatz wirkt das Fenster nicht — es gilt dann rund um die Uhr die Tagvergütung. "}Das Nachtfenster der Gemeinschaften stellst du bei deren Nachtsätzen ein.</div>`;
  }

  _kostenFields(d, prefix) {
    // Die Kostenseite: was Energie kostet, wenn sie nicht vom Dach kommt,
    // und was das Zwischenspeichern die Batterie kostet.
    //
    // Die Alterungskosten sind seit 13.09.2026 wieder einstellbar, aber nur
    // im Expertenmodus: Bei knappen Preisabständen entscheiden allein sie,
    // ob die Nacht-Entladung überhaupt zustande kommt — die Schwelle ist
    // Tagesvergütung + Alterungskosten. Vorgabe bleibt 1 ct/kWh
    // (DEFAULT_BATTERY_COST in schedule.py).
    // Netzgebühr: Die Sätze stehen in der Verordnung und kommen vom Backend
    // (get_netzentgelte). Bis die Antwort da ist, steht im Hinweis nur die
    // Erklärung — die Auswahl selbst funktioniert schon.
    this._ensureNetzentgelte();
    const bereich = String(d.schedule_netzbereich || "");
    const netze = this._netzentgelte;
    const satz = netzsaetze(d, netze);
    let netzHinweis;
    if (bereich === "manual") {
      netzHinweis = "Trag die Netzgebühr selbst ein — etwa für einen Anschluss, der nicht auf Netzebene 7 hängt, oder wenn dein Preisblatt von der Verordnung abweicht.";
    } else if (!bereich) {
      netzHinweis = "Ohne Netzbereich rechnet der Fahrplan nur mit dem Arbeitspreis. Die zeitvariablen Sätze brauchen aber eine getrennte Netzgebühr — wähle deinen Netzbereich, dann kommt sie aus der Verordnung.";
    } else if (satz) {
      const stand = netze?.stand ? new Date(netze.stand).toLocaleDateString("de-AT") : "—";
      const quelle = netze?.aus_snapshot === false ? "aus dem Rechtsinformationssystem" : "aus der eingebauten Kopie der Verordnung";
      netzHinweis = `<strong>${fmtDe(satz.ap * 100, 2)} ct/kWh</strong> inklusive Mehrwertsteuer — Netznutzung, Netzverlust, Elektrizitätsabgabe und Erneuerbaren-Förderbeitrag zusammen, Netzebene 7, Haushalt, gültig ab ${stand}, ${quelle}.`
        + (satz.snap != null ? ` Im SNAP-Fenster ${fmtDe(satz.snap * 100, 2)} ct` : "")
        + (satz.winap != null ? `, im WiNAP-Fenster ${fmtDe(satz.winap * 100, 2)} ct` : "")
        + (satz.snap != null ? "." : "")
        + " Alle Netzbetreiber eines Bereichs verrechnen denselben Satz.";
    } else {
      netzHinweis = "Die Sätze werden geholt …";
    }
    return `
      <div class="field-group">
        <label>Arbeitspreis (ct/kWh) *</label>
        <input type="number" data-field="${prefix}schedule_energy_price" data-unit="ct"
               value="${Number(d.schedule_energy_price) > 0 ? ctAus(d.schedule_energy_price) : ""}" min="0" max="200" step="0.1">
        <div class="help-text">Was dein Lieferant je Kilowattstunde verlangt, inklusive Mehrwertsteuer — nur der Arbeitspreis auf der Stromrechnung. Netzverlustentgelt, Elektrizitätsabgabe und Erneuerbaren-Förderbeitrag <strong>nicht</strong> dazurechnen: Die kommen aus der Verordnung und stecken schon in der Netzgebühr darunter. Solange der Bezug klar über der Einspeisevergütung liegt, ist die genaue Höhe unwichtig.</div>
      </div>
      <div class="field-group">
        <label>Netzgebühr — Netzbereich</label>
        <select data-field="${prefix}schedule_netzbereich">
          <option value="" ${!bereich ? "selected" : ""}>Keine eigene Netzgebühr (im Arbeitspreis enthalten)</option>
          ${NETZBEREICHE.map(([key, label]) =>
            `<option value="${key}" ${bereich === key ? "selected" : ""}>${label}</option>`).join("")}
          <option value="manual" ${bereich === "manual" ? "selected" : ""}>Von Hand eintragen</option>
        </select>
        <div class="help-text">${netzHinweis}</div>
        ${bereich === "manual" ? "" : netzgebuehrDetails(d, netze)}
      </div>
      ${bereich === "manual" ? `
      <div class="field-group">
        <label>Netzgebühr (ct/kWh)</label>
        <input type="number" data-field="${prefix}schedule_network_fee" data-unit="ct"
               value="${Number(d.schedule_network_fee) > 0 ? ctAus(d.schedule_network_fee) : ""}"
               min="0" max="200" step="0.1" placeholder="z. B. 7,55">
        <div class="help-text">Das Netznutzungsentgelt je Kilowattstunde inklusive Mehrwertsteuer — die Zeile „Netznutzung Arbeitspreis" im Preisblatt deines Netzbetreibers (Netzebene 7). Nur dieser Teil wird von den zeitvariablen Sätzen gesenkt.</div>
        ${netzgebuehrDetails(d, netze)}
      </div>` : ""}
      <div class="field-group">
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
          <input type="checkbox" data-field="${prefix}schedule_snap_enabled" ${d.schedule_snap_enabled ? "checked" : ""}>
          <div>
            <div style="font-weight:500">Zeitvariable Netzentgelte (SNAP und WiNAP)</div>
            <div class="help-text" style="margin-top:4px">Österreich: Der <strong>Sommer-Nieder-Arbeitspreis (SNAP)</strong> macht die Netzgebühr vom 1. April bis 30. September täglich zwischen 10 und 16 Uhr günstiger (2026 um 20 %). Ab 1. Oktober 2027 kommt der <strong>Winter-Nieder-Arbeitspreis (WiNAP)</strong> dazu: 1. Oktober bis 31. März, 23 bis 5 Uhr. Zeiträume und Uhrzeiten stehen in der Verordnung und sind deshalb fest, die Sätze kommen aus der Tarifverordnung deines Netzbereichs. Voraussetzung ist die viertelstündliche Messung beim Netzbetreiber; für Mengen, die einer Energiegemeinschaft zugeordnet sind, gilt der Rabatt nicht.</div>
          </div>
        </label>
      </div>
      <div class="help-text" data-bezugspreis="${prefix}" style="margin-bottom:16px">${bezugspreisText(d, this._netzentgelte)}</div>
      ${d.expert_mode ? `
      <div class="field-group">
        <label>Alterungskosten der Batterie (ct/kWh)</label>
        <input type="number" data-field="${prefix}schedule_battery_cost" data-unit="ct"
               value="${ctAus(Number(d.schedule_battery_cost) > 0 ? d.schedule_battery_cost : 0.01)}" min="0.1" max="100" step="0.1">
        <div class="help-text">Was eine durchgesetzte Kilowattstunde die Batterie an Lebensdauer kostet. Höhere Werte machen die Optimierung zurückhaltender: sie speichert nur, wenn sich der Umweg lohnt. Ein leeres Feld gilt als 1 ct — ohne Alterungskosten lädt und entlädt die Optimierung ohne jede Zurückhaltung. Bei der Entladung in die Gemeinschaft ist der Wert die Schwelle: Sie kommt erst zustande, wenn der Nachtsatz über der Einspeisevergütung plus Alterungskosten liegt.</div>
      </div>` : ""}
      ${this._bezugTarifFeld(d, prefix)}`;
  }

  // „Batterie aus dem Netz laden" (Beta): eigener Reiter der Einstellungen,
  // nur im Expertenmodus, für alle Treiber mit Netzladen (schedule.py:
  // CONF_SCHEDULE_NETZLADEN, InverterBase.supports_grid_charge). Die
  // Bezugspreise, die ein billigeres Fenster sichtbar machen, stehen im
  // Reiter Tarife (_bezugTarifFeld, _gemeinschaftBezug) — ohne einen davon
  // lässt sich der Schalter nicht einschalten (bezugTarifLuecken).
  _netzladenFeld(d, prefix) {
    if (!netzladenSichtbar(d, prefix)) return "";
    const an = !!d.schedule_netzladen;
    const vorteilRoh = d.schedule_netzladen_vorteil;
    const vorteil = (vorteilRoh === undefined || vorteilRoh === null || vorteilRoh === "") ? 0.02 : Number(vorteilRoh);
    const maxKw = Number(d.schedule_netzladen_max_kw) > 0 ? d.schedule_netzladen_max_kw : "";
    const abendPct = Number(d.schedule_netzladen_abend_pct) > 0 ? d.schedule_netzladen_abend_pct : "";
    const batterieKw = Number(d.discharge_power_kw) > 0 ? fmtDe(Number(d.discharge_power_kw), 1) : "der Batterie";
    // Ohne günstigeren Bezugspreis lässt sich der Schalter nicht einschalten
    // (toggle-settings-feature) — hier steht, was dafür fehlt.
    const luecken = an ? [] : bezugTarifLuecken(d, this._serverBezug(d));
    const sperre = luecken.length ? `
      <div class="help-text" style="margin:-4px 0 12px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">
        Zum Einschalten fehlt noch ${luecken.map(l => this._escapeHtml(l)).join(" und ")}.
      </div>` : "";
    return this._featureCard({
      on: an,
      action: prefix ? "toggle-settings-feature" : "toggle-feature",
      feature: "schedule_netzladen",
      icon: "mdi:battery-charging-high",
      titel: "Batterie aus dem Netz laden",
      beschreibung: "Schafft die Sonne das Ladeziel bis zum Ende der PV-Zeit nicht, darf der Fahrplan Strom zukaufen — aber nur in Viertelstunden, in denen Netzstrom billiger ist als der Strom, den die Batterie danach in der Nacht ersetzt. Gerechnet wird je Kilowattstunde, nach den Verlusten beim Laden und Entladen, mit den Bezugspreisen aus dem Reiter Tarife. Was die Nacht nicht braucht, speist der Fahrplan später ein, wenn es sich lohnt; das kann Geld kosten und ist der Preis für eine abends volle Batterie. Nur mit Ladeziel (Reiter Anlage); unabhängig vom Preis lädt allein die Mindestladung am Abend unten.",
      params: `
      <div class="field-group">
        <label>Höchster Netzbezug beim Laden aus dem Netz (kW)</label>
        <input type="number" data-field="${prefix}schedule_netzladen_max_kw"
               value="${maxKw}" min="0" max="100" step="0.1" placeholder="keine Grenze">
        <div class="help-text">Gilt am Zähler, für Haus und Batterie zusammen. Der Fahrplan rechnet dafür mit Hausverbrauch und PV-Prognose, die Steuerung führt die Ladeleistung alle 30 Sekunden an den Messwerten nach: Läuft der Herd oder kommt weniger Sonne, lädt die Batterie langsamer. Das Haus selbst wird nie begrenzt. Leer heißt: keine eigene Grenze — die Batterie lädt mit bis zu ${batterieKw} kW, das Haus kommt dazu. Ist die Spitzenkappung an, bleibt die Ladung ohnehin unter deren Grenzwert.</div>
      </div>
      <div class="field-group">
        <label>Mindestvorteil (ct/kWh)</label>
        <input type="number" data-field="${prefix}schedule_netzladen_vorteil" data-unit="ct" data-leer="vorgabe"
               value="${ctAus(vorteil)}" min="0" max="20" step="0.5">
        <div class="help-text">Um so viel muss Netzstrom billiger sein als der Strom, den er später ersetzt. Vorgabe 2 ct. Die PV-Prognose ist unsicher: Ein Kauf um einen Zehntelcent Vorteil, den die Sonne dann doch geliefert hätte, ist ein Verlust.</div>
      </div>
      <div class="field-group">
        <label>Mindestladung am Abend (%)</label>
        <input type="number" data-field="${prefix}schedule_netzladen_abend_pct"
               value="${abendPct}" min="0" max="100" step="5" placeholder="aus">
        <div class="help-text">So voll soll die Batterie bei Sonnenuntergang auf jeden Fall sein, jeden Tag. Schafft die Sonne das laut Prognose nicht, lädt der Fahrplan den Rest aus dem Netz — unabhängig vom Preis, aber in den günstigsten Viertelstunden davor, also bevorzugt, wenn die Gemeinschaft Strom übrig hat. Gekauft wird nur bis zu diesem Wert; was darüber bis zum Ladeziel fehlt, bleibt der Sonne und dem Mindestvorteil oben überlassen. Leer heißt aus.</div>
      </div>`,
    }) + sperre;
  }

  // Bezugstarif des Lieferanten fürs Laden aus dem Netz — Karte „Bezug“
  // im Reiter Tarife, unter den festen Kosten. Wirkt nur, wenn aus dem Netz
  // geladen wird (Netzladen oder Reserve der Spitzenkappung).
  _bezugTarifFeld(d, prefix) {
    if (!bezugTarifeSichtbar(d, prefix)) return "";
    const quelle = String(d.schedule_bezug_quelle || "fix");
    const arbeitspreis = Number(d.schedule_energy_price) > 0 ? `${fmtDe(Number(d.schedule_energy_price) * 100, 2)} ct` : "oben";
    return `
      ${tarifAbschnitt("bezug", "Beim Laden aus dem Netz")}
      <div class="field-group">
        <label>Bezugstarif deines Lieferanten</label>
        <select data-field="${prefix}schedule_bezug_quelle">
          <option value="fix" ${quelle !== "spot" ? "selected" : ""}>Fester Arbeitspreis (${arbeitspreis})</option>
          <option value="spot" ${quelle === "spot" ? "selected" : ""}>Börsenpreis (Spot, stündlich)</option>
        </select>
        <div class="help-text">Zählt nur, wenn die Batterie aus dem Netz lädt — mit „Batterie aus dem Netz laden“ (Reiter Netzladen) oder der Reserve der Spitzenkappung. Mit einem Spot-Tarif ist der Strom in manchen Stunden deutlich billiger. Gekauft wird nur auf veröffentlichte Börsenpreise, nie auf eine Schätzung für morgen. Spot- und Gemeinschaftsbezug brauchen den Netzbereich oben.</div>
      </div>
      ${quelle === "spot" ? `
      <div style="display:flex;gap:12px;flex-wrap:wrap">
        <div class="field-group" style="flex:1;min-width:160px">
          <label>Aufschlag auf den Börsenpreis (ct/kWh, netto)</label>
          <input type="number" data-field="${prefix}spot_bezug_aufschlag" data-unit="ct"
                 value="${d.spot_bezug_aufschlag ? ctAus(d.spot_bezug_aufschlag) : ""}" min="-50" max="50" step="0.01" placeholder="z. B. 1,5">
          <div class="help-text">Der feste Aufschlag deines Lieferanten je Kilowattstunde, ohne Mehrwertsteuer, so wie er im Preisblatt steht.</div>
        </div>
        <div class="field-group" style="flex:1;min-width:160px">
          <label>Aufschlag in Prozent vom Börsenpreis</label>
          <input type="number" data-field="${prefix}spot_bezug_aufschlag_pct"
                 value="${d.spot_bezug_aufschlag_pct ? d.spot_bezug_aufschlag_pct : ""}" min="0" max="100" step="0.1" placeholder="z. B. 3">
          <div class="help-text">Vom Betrag des Börsenpreises, auch bei negativen Preisen. Danach kommen Mehrwertsteuer und die Netzgebühr dazu.</div>
        </div>
      </div>` : ""}`;
  }

  // Bezug aus einer Gemeinschaft — im Block der Gemeinschaft (Reiter
  // Tarife), getrennt von ihrer Einspeisung. Nur mit PeakShare: im
  // Quotenmodus kennt der Fahrplan keinen Überschuss der Gemeinschaft.
  _gemeinschaftBezug(d, prefix, s, name) {
    if (!bezugTarifeSichtbar(d, prefix) || !name) return "";
    if ((d.eeg_demand_source || "peakshare") === "quote") {
      return `
          ${tarifAbschnitt("bezug", "Bezug aus der Gemeinschaft")}
          <div class="help-text" style="margin-bottom:8px">Mit fester Abnahmequote statt PeakShare kennt der Fahrplan keinen Überschuss der Gemeinschaft und rechnet beim Laden aus dem Netz ohne Gemeinschaftsbezug.</div>`;
    }
    // Bezugspreis aus dem Tarifblatt, wenn der Server ihn kennt.
    const server = this._gemTarifFuer(d, name)?.tarif;
    const vomServer = server && server.bezug != null;
    const bezug = vomServer ? server.bezug : d[`peakshare_bezug_price${s}`];
    // Eine BEG (am Namen erkannt, wie schedule.ist_beg) zahlt die volle
    // Netzgebühr — dann steht die Art fest und ist gesperrt.
    const beg = istBeg(name);
    const ebene = beg ? "beg" : (d[`peakshare_bezug_ebene${s}`] || "lokal");
    return `
          ${tarifAbschnitt("bezug", "Bezug aus der Gemeinschaft")}
          <div style="display:flex;gap:12px;flex-wrap:wrap">
            <div class="field-group" style="flex:1;min-width:140px">
              <label>Bezugspreis (ct/kWh)</label>
              <input type="number" data-field="${prefix}peakshare_bezug_price${s}" data-unit="ct"
                     value="${Number(bezug ?? 0) > 0 ? ctAus(bezug) : ""}"
                     min="0" max="200" step="0.1" placeholder="leer = kein Bezug"
                     ${vomServer ? "disabled" : ""}>
              ${vomServer ? `<div class="help-text">Aus dem Tarifblatt der Gemeinschaft.</div>` : ""}
            </div>
            <div class="field-group" style="flex:1;min-width:140px">
              <label>Gemeinschaft ist</label>
              <select data-field="${prefix}peakshare_bezug_ebene${s}" ${beg ? "disabled" : ""}>
                <option value="lokal" ${ebene === "lokal" ? "selected" : ""}>lokal (−57 % Netznutzung)</option>
                <option value="regional" ${ebene === "regional" ? "selected" : ""}>regional (−28 % Netznutzung)</option>
                <option value="beg" ${ebene === "beg" ? "selected" : ""}>Bürgerenergiegemeinschaft (volle Netzgebühr)</option>
              </select>
              ${beg ? `<div class="help-text">Am Namen als Bürgerenergiegemeinschaft erkannt.</div>` : ""}
            </div>
          </div>
          <div class="help-text" style="margin-bottom:8px">Zählt nur, wenn die Batterie aus dem Netz lädt. Energiepreis der Gemeinschaft inklusive Mehrwertsteuer; die Netzgebühr rechnet der Fahrplan selbst dazu, ohne SNAP und WiNAP. Aus der Gemeinschaft kommt höchstens dein Anteil, und nur so viel, wie sie laut Prognose übrig hat — der Rest kostet den Preis deines Lieferanten. Leer = kein Bezug aus dieser Gemeinschaft.</div>`;
  }

  // Boden und Deckel des Ladestands — genau die Regeln aus dem Backend
  // (schedule.py: `_max_soc_pct`, `max_min_soc_pct`, `_min_soc_pct`).
  // Nachgerechnet statt nur angezeigt: Sagt ein Feld etwas anderes, als die
  // Optimierung rechnet, ist es schlimmer als kein Feld. Am 14.09.2026 stand
  // an einer Anlage ein Mindest-Ladestand von 60 % im Feld, während die
  // Optimierung mit 50 % plante und die Grafik ebendiese 50 % zeichnete.
  _socGrenzen(d) {
    const rohDeckel = Number(d.schedule_max_soc_pct ?? 100);
    // Eine 0 ist ein geleertes Feld und keine Angabe; gekappt auf [70, 100].
    const deckel = rohDeckel > 0 ? Math.max(70, Math.min(100, rohDeckel)) : 100;
    // Zwischen Boden und Deckel bleiben immer SOC_BAND_MIN_PCT Punkte.
    const maxBoden = Math.max(0, deckel - 20);
    const rohBoden = d.schedule_min_soc_pct;
    const zahl = (rohBoden === undefined || rohBoden === null || rohBoden === "")
      ? 10 : Number(rohBoden);
    const boden = Number.isFinite(zahl) ? Math.max(0, Math.min(maxBoden, zahl)) : 10;
    return { deckel, boden, maxBoden };
  }

  _maxSocFeld(d, prefix) {
    // Maximum-Ladestand — Gegenstück zum Mindest-Ladestand, immer sichtbar
    // und ohne eigenen Schalter: der Zustand steckt allein im Wert, 100 ist
    // die Vorgabe und heißt „bis voll laden" (Migration v27 hat den
    // früheren Ein/Aus-Schlüssel entfernt).
    const { deckel, boden } = this._socGrenzen(d);
    const kap = Number(d.battery_capacity_kwh) || 0;
    // Was nutzbar bleibt — die Zahl, die der Nutzer wirklich wissen will.
    const nutzbarPct = Math.max(0, deckel - boden);
    const nutzbar = kap > 0
      ? `<strong>${fmtDe(kap * nutzbarPct / 100, 1)} kWh</strong> von ${fmtDe(kap, 1)} kWh`
      : `<strong>${fmtDe(nutzbarPct, 0)} %</strong> der Kapazität`;
    // Das Feld zeigt den EFFEKTIVEN Wert, nicht den gespeicherten Rohwert:
    // ein leer gelassenes oder zu tief eingetragenes Feld füllt sich beim
    // nächsten Rendern mit dem Wert, der wirklich gilt.
    const wirkung = deckel >= 100
      ? `Die Optimierung darf bis voll laden. Nutzbar sind ${nutzbar}.`
      : `Die Optimierung plant nie über <strong>${fmtDe(deckel, 0)} %</strong>. Zusammen mit dem`
        + ` Mindest-Ladestand von ${fmtDe(boden, 0)} % bleiben ${nutzbar} nutzbar.`;

    return `
      <div class="field-group">
        <label>Maximum-Ladestand (%)</label>
        <input type="number" data-field="${prefix}schedule_max_soc_pct"
               value="${deckel}" min="70" max="100" step="1">
        <div class="help-text">100 heißt: bis voll laden — die Vorgabe. Ein Wert darunter lässt
          oben einen Rest frei; manche Zellchemien altern nahe der Vollladung schneller, wie viel
          eine solche Grenze im Einzelfall tatsächlich bringt, ist offen. An der Testanlage
          kostete ein Maximum von 90 % kaum Erlös. Mindestens 70 % — darunter bliebe zu wenig
          nutzbarer Bereich.</div>
        <div class="help-text">${wirkung}</div>
        <div class="help-text" style="margin-top:8px">
          Das begrenzt den <em>Plan</em>, nicht das Gerät: steht die Optimierung auf Aus
          oder in Pause, startet Home Assistant neu, oder drückt bei aktiver Einspeisegrenze mehr
          PV-Leistung nach als ins Netz darf, lädt der Wechselrichter weiterhin bis voll. Als
          echter Zellschutz gehört die Grenze zusätzlich ins Gerät.
        </div>
      </div>`;
  }

  _batterieOptFields(d, prefix) {
    const maxSocFeld = this._maxSocFeld(d, prefix);
    // Sicherheitspuffer: nur in den Einstellungen und nur im Expertenmodus.
    // Er ist kein Gerätedatum und keine Notwendigkeit, sondern eine bewusste
    // Abweichung von der Prognose — im Wizard hätte er nichts verloren.
    const pufferWert = Number(d.schedule_sicherheitspuffer_pct ?? 0) || 0;
    const puffer = (prefix && d.expert_mode) ? `
      <div class="field-group">
        <label>Sicherheitspuffer auf die Prognose (%)</label>
        <input type="number" data-field="${prefix}schedule_sicherheitspuffer_pct"
               value="${pufferWert}" min="0" max="50" step="1">
        <div class="help-text">Der Fahrplan rechnet mit ${fmtDe(pufferWert, 0)} % mehr Verbrauch und ${fmtDe(pufferWert, 0)} % weniger PV-Ertrag, als die Prognose sagt. Er lädt dadurch eher und entlädt zurückhaltender — die Batterie ist abends wahrscheinlicher voll und nachts seltener leer.</div>
        <div class="help-text">0 % heißt: Prognose unverändert, so ist es vorgesehen. Ein Aufschlag macht die Vorhersage nicht besser, er verschiebt sie nur — und weil er Einspeisung aus den Bedarfsstunden der Gemeinschaft in den Speicher verlagert, kostet er Ertrag. Der laufende Slot bleibt immer bei den Messwerten, der Puffer wirkt nur auf die Vorausschau.</div>
      </div>` : "";
    // Ladeziel: wie der Sicherheitspuffer nur in den Einstellungen und nur im
    // Expertenmodus. Nie gesetzt heißt Vorgabe 100 %, leer oder 0 heißt aus —
    // dann entscheidet der Fahrplan allein nach Preisen. Sonst geklemmt wie
    // im Backend (schedule.py: `_ladeziel_pct`): mindestens 50 %, höchstens
    // der Maximum-Ladestand.
    const zielRoh = Number(d.schedule_ladeziel_pct ?? 100) || 0;
    const zielDeckel = this._socGrenzen(d).deckel;
    const zielWirkt = zielRoh > 0 ? Math.max(50, Math.min(zielDeckel, zielRoh)) : 0;
    const ladeziel = (prefix && d.expert_mode) ? `
      <div class="field-group">
        <label>Ladeziel am Abend (%)</label>
        <input type="number" data-field="${prefix}schedule_ladeziel_pct"
               value="${zielWirkt || ""}" min="0" max="${zielDeckel}" step="1" placeholder="aus">
        <div class="help-text">${zielWirkt
          ? `Zum Ende der PV-Zeit soll die Batterie jeden Tag mindestens <strong>${fmtDe(zielWirkt, 0)} %</strong> haben — soweit die Sonne das hergibt. Wann sie tagsüber lädt, entscheidet der Fahrplan weiter selbst. Nachts und vormittags gibt sie nur ab, was auch ein schwächerer Tag als vorhergesagt wieder hereinbringt.`
          : `Aus: Der Fahrplan lädt nur so weit, wie es sich nach den Preisen lohnt. Das kann heißen, dass die Batterie abends nicht voll wird.`}</div>
        <div class="help-text">Vorgabe 100 %, leer lassen heißt aus. Das Ziel erzwingt nie Strom aus dem Netz: An einem trüben Tag wird daraus, was die PV schafft. Es kostet etwas Einspeisung oder Wärme im Heizstab, die sonst aus demselben Überschuss gekommen wäre. 50 bis ${fmtDe(zielDeckel, 0)} %.</div>
      </div>` : "";
    const { deckel, boden, maxBoden } = this._socGrenzen(d);
    // Grenzen der Batterie für die Optimierung. Die frühere Notstromreserve
    // mit eigener kWh-Angabe und Überbrückungsdauer ist entfallen: sie folgt
    // jetzt aus dem Mindest-Ladestand (Kapazität × Prozent). Eine
    // vorausschauende Reserve gibt es nicht mehr — sie ist im Modell
    // abgeschaltet, nicht auf 18 Stunden gestellt.
    // Die Leistungsgrenze ist ein Gerätedatum (Datenblatt) — im Wizard immer
    // sichtbar, in den Einstellungen (prefix) nur im Expertenmodus.
    const leistungsgrenze = (!prefix || d.expert_mode) ? `
      <div class="field-group">
        <label>Batterie-Leistungsgrenze (kW) *</label>
        <input type="number" data-field="${prefix}discharge_power_kw"
               value="${d.discharge_power_kw ?? 5.0}" min="0.5" max="20" step="0.5">
        <div class="help-text">Wie viel Leistung die Batterie höchstens aufnehmen oder abgeben kann. Die Optimierung plant nie darüber — ein zu kleiner Wert verschenkt Möglichkeiten, ein zu großer erzeugt Pläne, die der Wechselrichter nicht erfüllt.</div>
      </div>` : "";
    return `
      ${leistungsgrenze}
      <div class="field-group">
        <label>Mindest-Ladestand (%) *</label>
        <input type="number" data-field="${prefix}schedule_min_soc_pct"
               value="${boden}" min="0" max="${maxBoden}" step="1">
        <div class="help-text">Wie viel im Speicher bleiben soll: ${fmtDe(boden, 0)} % von ${d.battery_capacity_kwh ? fmtDe(Number(d.battery_capacity_kwh), 1) + " kWh" : "der Kapazität"} sind die Sicherheitsreserve, die die Optimierung vorhält. Schont die Zellen und lässt einen Puffer für Lastspitzen — 0 erlaubt die Entladung bis leer. Wie viel sinnvoll ist, hängt von der Größe des Speichers ab.</div>
        <div class="help-text">Höchstens <strong>${fmtDe(maxBoden, 0)} %</strong> — 20 Prozentpunkte unter dem Maximum-Ladestand von ${fmtDe(deckel, 0)} %, damit der Optimierung ein nutzbarer Bereich bleibt. Ein höherer Wert wird auf diese Grenze gesetzt.</div>
      </div>
      ${maxSocFeld}
      ${puffer}
      ${ladeziel}
      ${this._netzdienlichFeld(d, prefix)}
`;
  }

  // „Vormittags bevorzugt netzdienlich": wie Puffer und Ladeziel nur in den
  // Einstellungen und nur im Expertenmodus, Vorgabe aus. Der Bonus ist eine
  // Steuergröße (schedule.py: CONF_SCHEDULE_NETZDIENLICH) — er taucht in
  // keiner Bilanz auf, deshalb sagt der Hilfetext, was er kostet.
  _netzdienlichFeld(d, prefix) {
    if (!prefix || !d.expert_mode) return "";
    const an = !!d.schedule_netzdienlich;
    const bis = d.schedule_netzdienlich_bis || "11:00";
    const bonusRoh = d.schedule_netzdienlich_bonus;
    const bonus = (bonusRoh === undefined || bonusRoh === null || bonusRoh === "") ? 0.05 : Number(bonusRoh);
    return `
      <div class="field-group">
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
          <input type="checkbox" data-field="${prefix}schedule_netzdienlich" ${an ? "checked" : ""}>
          <div>
            <div style="font-weight:500">Vormittags bevorzugt netzdienlich</div>
            <div class="help-text" style="margin-top:4px">Bis zur eingestellten Uhrzeit geht der PV-Überschuss lieber ins Netz als in die Batterie. Sie lädt dann mittags mit voller Leistung, also dann, wenn das Netz die Einspeisung am wenigsten braucht. Das gilt nur an Tagen, an denen die Sonne auch bei vorsichtiger Rechnung deutlich mehr bringt, als in die Batterie passt. Reicht der Tag gerade zum Vollladen, geht alles in die Batterie.</div>
          </div>
        </label>
      </div>
      ${an ? `
      <div class="field-group">
        <label>Einspeisen bevorzugt bis</label>
        <input type="time" step="3600" data-field="${prefix}schedule_netzdienlich_bis" value="${bis}">
        <div class="help-text">Nur die volle Stunde zählt.</div>
      </div>
      <div class="field-group">
        <label>Bonus für die Einspeisung am Vormittag (ct/kWh)</label>
        <input type="number" data-field="${prefix}schedule_netzdienlich_bonus" data-unit="ct" data-leer="vorgabe"
               value="${ctAus(bonus)}" min="0" max="20" step="0.5">
        <div class="help-text">Um so viel wertet der Fahrplan eine Kilowattstunde aus der PV am Vormittag auf, wenn er rechnet. Ausgezahlt wird der Bonus nicht, er dient nur der Steuerung. Vorgabe 5 ct. Ein kleiner Wert verschiebt kaum etwas, denn langsames Laden spart im Modell Batterieverluste. Die Batterie selbst bekommt den Bonus nie: In diesen Stunden speist der Fahrplan nur Sonnenstrom ein und entlädt nicht ins Netz.</div>
        <div class="help-text">Die Option kostet wenig: Schnelleres Laden bringt etwas mehr Verlust, und an einem Tag, an dem es mittags zuzieht, ist die Batterie abends weniger voll. Das Ladeziel fängt das zum Teil ab. Was die Option kostet, steht ehrlich in der Bilanz.</div>
      </div>` : ""}`;
  }

  // energy agent: persönlicher API-Schlüssel (anlegen auf der Startseite von
  // energy agent) und das Ergebnis der Prüfung. Die Gemeinschaften füllt
  // _probeEnergyAgent in die Auswahl darunter.
  _energyAgentFeld(d, prefix) {
    const st = this._energyAgentStatus;
    let status = "Den Schlüssel legst du auf deiner energy-agent-Startseite an (beginnt mit „ea_“). Er gilt für dich, nicht für die Gemeinschaft — alle Gemeinschaften, in denen du Mitglied bist, werden übernommen.";
    let farbe = "";
    if (st?.busy) status = "Schlüssel wird geprüft…";
    else if (st && !st.ok) { status = `✗ ${this._escapeHtml(st.fehler || "Prüfung fehlgeschlagen")}`; farbe = "color:var(--error-color,#db4437)"; }
    else if (st?.ok && st.anzahl === 0) { status = "Schlüssel gültig, aber keine aktive Mitgliedschaft gefunden."; farbe = "color:var(--warning-color,#ffa600)"; }
    else if (st?.ok) {
      const namen = (this._peakshareCommunitiesCache || []).map(n => this._escapeHtml(n)).join(", ");
      status = `✓ ${namen}${st.anzahl > 2 ? " — die Integration rechnet mit höchstens zwei, wähle sie unten aus." : ""}`;
      farbe = "color:var(--success-color,#43a047)";
    }
    return `
        <div class="field-group">
          <label>API-Schlüssel energy agent</label>
          <input type="password" autocomplete="off" data-field="${prefix}energy_agent_api_key"
                 value="${this._escapeHtml(d.energy_agent_api_key || "")}" placeholder="ea_…">
          <div class="help-text" style="${farbe}">${status}</div>
        </div>`;
  }

  // OpenADR: Adresse des VTN dieser Gemeinschaft prüfen (probe_openadr, mit
  // dem ungespeicherten Feldinhalt). Ergebnis je Gemeinschaft (sfx).
  async _probeOpenAdr(scope, sfx) {
    if (!this._hass) return;
    const d = scope === "settings_" ? this._settingsData : this._wizardData;
    const url = String(d?.[`openadr_url${sfx}`] || "").trim();
    this._openadrStatus = this._openadrStatus || {};
    if (!url) {
      this._openadrStatus[sfx] = { ok: false, fehler: "Erst die Adresse eintragen." };
      this._render();
      return;
    }
    // Ein Zähler je Gemeinschaft: zwei Prüfungen nebeneinander dürfen sich
    // nicht gegenseitig verwerfen.
    this._openadrNr = this._openadrNr || {};
    const nr = (this._openadrNr[sfx] = (this._openadrNr[sfx] || 0) + 1);
    this._openadrStatus[sfx] = { busy: true };
    this._render();
    let r;
    try {
      r = await this._hass.callWS({ type: "eeg_optimizer/probe_openadr", url });
    } catch (e) {
      r = { ok: false, fehler: e?.message || "Abfrage fehlgeschlagen" };
    }
    if (nr !== this._openadrNr[sfx]) return;
    this._openadrStatus[sfx] = { busy: false, ...r };
    this._render();
  }

  _openadrFeld(d, prefix, s) {
    const st = (this._openadrStatus || {})[s];
    let status = "Adresse des OpenADR-Servers (VTN) deiner Gemeinschaft, z. B. https://meine-eeg.at/OpenADR/3.1.1 — steht in der Anleitung deiner Gemeinschaft. Abgerufen werden nur öffentliche Daten, ohne Anmeldung.";
    let farbe = "";
    if (st?.busy) status = "Verbindung wird geprüft…";
    else if (st && !st.ok) {
      status = `✗ ${this._escapeHtml(st.fehler || "Prüfung fehlgeschlagen")}`;
      farbe = "color:var(--error-color,#db4437)";
    } else if (st?.ok) {
      const richtung = (r, wort) => {
        if (!r || !r.ols_viertel) return `${wort}: keine Abnahmequote`;
        const spanne = r.ols_min_pct === r.ols_max_pct
          ? `${fmtDe(r.ols_min_pct, 0)} %`
          : `${fmtDe(r.ols_min_pct, 0)}–${fmtDe(r.ols_max_pct, 0)} %`;
        const preis = r.preis != null ? `, ${fmtDe(r.preis * 100, 2)} ct/kWh`
          : r.preis_variabel ? ", zeitvariabler Preis (wird noch nicht übernommen)" : "";
        return `${wort}: Quote ${spanne}, ${fmtDe(r.vorlauf_h, 0)} h voraus${preis}`;
      };
      status = `✓ ${richtung(st.einspeisung, "Einspeisung")} · ${richtung(st.bezug, "Bezug")}`
        + ((st.warnungen || []).length ? `<br>Hinweis: ${st.warnungen.map(w => this._escapeHtml(w)).join("; ")}` : "");
      farbe = "color:var(--success-color,#43a047)";
    }
    return `
          <div class="field-group">
            <label>OpenADR-Adresse *</label>
            <div style="display:flex;gap:8px;align-items:center">
              <input type="url" style="flex:1" data-field="${prefix}openadr_url${s}"
                     value="${this._escapeHtml(d[`openadr_url${s}`] || "")}" placeholder="https://…/OpenADR/3.1.1">
              <button class="btn-secondary" data-action="probe-openadr" data-scope="${prefix}" data-sfx="${s}" ${st?.busy ? "disabled" : ""}>Verbindung prüfen</button>
            </div>
            <div class="help-text" style="${farbe}">${status}</div>
          </div>`;
  }

  _gemeinschaftFields(d, prefix) {
    const on = d.enable_peakshare !== false;
    if (on) this._ensureGemTarif(d);
    const communities = this._peakshareCommunitiesCache || [];
    // Feste Abnahmequote statt PeakShare-Prognose: Name als Freitext, je
    // Gemeinschaft eine Quote für Tag und Nacht, Vorschau als Mischpreis.
    const quoten = (d.eeg_demand_source || "peakshare") === "quote";
    const energyAgent = d.eeg_demand_source === "energy_agent";
    const openadr = d.eeg_demand_source === "openadr";
    if (on && energyAgent && d.energy_agent_api_key && !this._energyAgentStatus
        && communities.length === 0) {
      this._energyAgentStatus = { busy: true };
      queueMicrotask(() => this._probeEnergyAgent(d));
    }
    // Basistarif wie im Backend bestimmen (schedule.py): bei Quelle OeMAG
    // zählt der geholte Tarif, nicht die Handeingabe — sonst zeigt die
    // Vorschau einen Aufschlag, den der Fahrplan so nie rechnet. Ohne
    // geholten Wert gilt auch dort die Handeingabe.
    const gemQuelle = d.schedule_feedin_source || "manual";
    const gemOemag = gemQuelle === "oemag" || gemQuelle === "oemag_estimate";
    if (gemOemag) this._ensureOemagTarif();
    if (gemQuelle === "spot") this._ensureSpotStatus();
    if (gemQuelle === "awattar_sunny") this._ensureSunnyStatus();
    if (gemQuelle === "energie_ag" || gemQuelle === "energie_ag_estimate") this._ensureEnergieAgStatus();
    // Basistarif für die Vorschau wie im Backend: OeMAG-Wert, bei Spot der
    // aktuelle Börsenpreis abzüglich Vermarkter-Abschlag (zeitvariabel — die
    // Vorschau nimmt den Augenblickswert als Näherung), sonst Handeingabe.
    let basis = Number(d.schedule_feedin_price ?? 0.082);
    if (gemQuelle === "oemag_estimate" && Number(this._oemagStatus?.schaetzung?.preis ?? 0) > 0) {
      basis = Number(this._oemagStatus.schaetzung.preis);
    } else if (gemOemag && Number(this._oemagStatus?.preis ?? 0) > 0) {
      basis = Number(this._oemagStatus.preis);
    } else if (gemQuelle === "awattar_sunny") {
      const su = this._sunnyStatus?.[d.awattar_sunny_vertrag === "alt" ? "alt" : "neu"];
      if (su && su.preis != null) basis = Number(su.preis);
    } else if (gemQuelle === "energie_ag" || gemQuelle === "energie_ag_estimate") {
      // Wie im Backend: die Hochrechnung hat Vorrang, sonst der zuletzt
      // veroeffentlichte Monat.
      const v = d.energie_ag_variante === "loyal_float" ? "loyal_float" : "float";
      const hoch = this._energieAgStatus?.schaetzung?.[v];
      const eaw = this._energieAgStatus?.[v];
      if (gemQuelle === "energie_ag_estimate" && hoch != null) basis = Number(hoch);
      else if (eaw && eaw.preis != null) basis = Number(eaw.preis);
    } else if (gemQuelle === "spot" && this._spotStatus?.preis != null) {
      // Cent- und Prozentabschlag wie im Backend (schedule.py): der
      // Prozentsatz geht vom Betrag des Börsenpreises ab.
      const p = Number(this._spotStatus.preis);
      basis = p - Number(d.spot_feedin_fee ?? 0) - Math.abs(p) * Number(d.spot_feedin_fee_pct ?? 0) / 100;
    }
    // Nachts steht die Gemeinschaft gegen den Nachtsatz der Standardvergütung,
    // wenn einer gesetzt ist (nur bei festem Wert — OeMAG und Spot kennen
    // keinen); sonst gegen denselben Wert wie am Tag. Genau die Regel des
    // Backends (feedin_nacht in async_collect_inputs) — rechnete die Vorschau
    // anders, zeigte sie einen Aufschlag, den der Fahrplan so nie rechnet.
    const basisNacht = (gemQuelle === "manual" && Number(d.schedule_feedin_price_night ?? 0) > 0)
      ? Number(d.schedule_feedin_price_night)
      : basis;

    // Bis zu zwei Gemeinschaften. Der Aufteilungsschlüssel darf sich auf beide
    // verteilen (z. B. 40 % EEG, 60 % BEG); was keiner zugeordnet ist, geht
    // zum Basistarif an den Energieversorger. Die Summe ist deshalb nach oben
    // begrenzt, aber nicht vorgeschrieben.
    const anteil = (nr) => Number(d[`peakshare_share_pct${nr === 2 ? "_2" : ""}`] ?? 0);
    // Gezählt wird nur, was zu einer gewählten Gemeinschaft gehört. Der
    // Vorgabewert 50 % der zweiten steht auch dann im Formular, wenn gar keine
    // zweite Gemeinschaft gewählt ist — mitgezählt ergab das eine Summe von
    // 150 % samt Warnung „lässt sich nicht speichern", obwohl der Speicher-
    // Check (und das Backend) einen Eintrag ohne Namen längst verwerfen und
    // das Speichern funktionierte. Eine Wahrheit: anteilssummePct.
    const summe = anteilssummePct(d);

    // Die Tarifzahlen einer Gemeinschaft an einer Stelle: der Block unten
    // zeigt sie, und die Karte für den Überschussabschlag rechnet mit
    // denselben Werten weiter. Getrennt gerechnet wären es zwei Wahrheiten.
    const tarifWerte = (nr) => {
      const s = nr === 2 ? "_2" : "";
      const pct = anteil(nr);
      // Mit Server-Tarif rechnet die Vorschau wie der Fahrplan mit dessen
      // Sätzen (gemeinschaftstarif.ueberlagern).
      const server = this._gemTarifFuer(d, d[`peakshare_community${s}`])?.tarif;
      const preis = server ? Number(server.einspeisung_tag) : Number(d[`peakshare_price${s}`] ?? 0.102);
      // Leeres Nachtfeld (0) heißt: derselbe Satz wie am Tag.
      const preisNacht = server
        ? (Number(server.einspeisung_nacht ?? 0) || preis)
        : (Number(d[`peakshare_price_night${s}`] ?? 0) || preis);
      // Fehlt der Wert, rechnet das Backend mit 0 (eeg_price._zahl) — die
      // Vorschau muss dasselbe tun, sonst zeigt sie einen Aufschlag, den der
      // Fahrplan nicht kennt.
      const gewicht = Number(d[`peakshare_weight${s}`] ?? 0);
      // Abnahmequote (Quotenmodus): leeres Nachtfeld heißt wie am Tag, über
      // 100 % wird geklemmt — dieselben Regeln wie eeg_price._quoten.
      const quoteTag = Math.min(100, Math.max(0, Number(d[`peakshare_quote_pct${s}`] ?? 0)));
      const quoteNachtRoh = Number(d[`peakshare_quote_night_pct${s}`] ?? 0);
      const quoteNacht = quoteNachtRoh > 0 ? Math.min(100, quoteNachtRoh) : quoteTag;
      // Mischpreis mit den ECHTEN Sätzen (ohne Gewichtung), wie ihn
      // bewerte_geldfluesse rechnet: Anteil × Quote zum Gemeinschaftssatz,
      // der Rest zur Standardvergütung — Tag und Nacht getrennt.
      const mischTag = basis + (pct / 100) * (quoteTag / 100) * (preis - basis);
      const mischNacht = basisNacht + (pct / 100) * (quoteNacht / 100) * (preisNacht - basisNacht);
      // Höchster Aufschlag dieser Gemeinschaft: zur Bedarfsspitze erreicht er
      // genau ihren Anteil an der Differenz zum Basistarif. Tag und Nacht
      // getrennt, weil beide Sätze verschieden sein können.
      return {
        s,
        name: d[`peakshare_community${s}`] || "",
        pct,
        preis,
        preisNacht,
        gewicht,
        quoteTag,
        quoteNacht,
        mischTag,
        mischNacht,
        aufTag: Math.max(0, (pct / 100) * (preis + gewicht - basis)),
        aufNacht: Math.max(0, (pct / 100) * (preisNacht + gewicht - basisNacht)),
      };
    };

    const block = (nr) => {
      const { s, name, pct, preis, preisNacht, gewicht, aufTag, aufNacht,
              quoteTag, quoteNacht, mischTag, mischNacht } = tarifWerte(nr);
      const aufschlag = Math.max(aufTag, aufNacht);
      const eintrag = this._gemTarifEintrag(name);
      const server = this._gemTarifFuer(d, name);
      const gesperrt = server ? "disabled" : "";

      // Einen konfigurierten Namen immer anbieten, auch wenn die Liste ihn
      // (noch) nicht kennt — sonst leert das Speichern das Feld. Im
      // Quotenmodus ist der Name nur ein Etikett: Freitext statt Liste.
      const namen = !name || communities.includes(name) ? communities : [name, ...communities];
      const auswahl = quoten || openadr
        ? `<input type="text" data-field="${prefix}peakshare_community${s}" value="${this._escapeHtml(name)}" maxlength="60"
                  placeholder="${nr === 2 ? "Name der zweiten Gemeinschaft (optional)" : "Name der Gemeinschaft, z. B. EEG Musterdorf"}">`
        : communities.length === 0 && !name
        ? `<div class="help-text">${energyAgent && !d.energy_agent_api_key
            ? "Erst oben den API-Schlüssel von energy agent eintragen."
            : "Gemeinschaften werden geladen…"}</div>`
        : `<select data-field="${prefix}peakshare_community${s}">
             <option value="" ${name ? "" : "selected"}>${nr === 2 ? "— keine —" : "— bitte wählen —"}</option>
             ${namen.map(c => `<option value="${this._escapeHtml(c)}" ${c === name ? "selected" : ""}>${this._escapeHtml(c)}</option>`).join("")}
           </select>`;

      let wirkung;
      if (!name) {
        wirkung = nr === 2
          ? "Keine zweite Gemeinschaft — der Rest des Aufteilungsschlüssels geht an den Energieversorger."
          : (quoten ? "Noch kein Name eingetragen." : "Noch keine Gemeinschaft gewählt.");
      } else if (pct <= 0) {
        wirkung = "Anteil 0 % — diese Gemeinschaft wirkt nicht auf den Fahrplan.";
      } else if (quoten && quoteTag <= 0 && quoteNacht <= 0) {
        wirkung = "Abnahmequote fehlt — ohne sie nimmt die Gemeinschaft im Modell nichts auf und wirkt nicht.";
      } else if (openadr) {
        wirkung = `Die Gemeinschaft sagt je Viertelstunde selbst, welchen Teil deiner Einspeisung sie aufnimmt`
          + ` (Abnahmequote, OpenADR). Der Fahrplan rechnet mit ${fmtDe(pct, 0)} % Anteil × dieser Quote`
          + ` zum Gemeinschaftssatz, der Rest zur Standardvergütung (${fmtDe(basis * 100, 2)} ct).`
          + ` Liefert die Gemeinschaft einen festen Preis mit, ersetzt er die Vergütung unten.`;
      } else if (quoten) {
        // Vorschau rechnet die Backend-Formel nach (bewerte_geldfluesse):
        // was eine eingespeiste Kilowattstunde im Mittel wirklich bringt.
        wirkung = `Mischpreis: <strong>${fmtDe(mischTag * 100, 2)} ct/kWh</strong> am Tag,`
          + ` <strong>${fmtDe(mischNacht * 100, 2)} ct/kWh</strong> nachts`
          + ` (${fmtDe(pct, 0)} % Anteil, Abnahmequote ${fmtDe(quoteTag, 0)} %/${fmtDe(quoteNacht, 0)} %,`
          + ` Standardvergütung ${fmtDe(basis * 100, 2)} ct).`
          + (gewicht > 0 ? ` Die Gewichtung von ${fmtDe(gewicht * 100, 1)} ct zählt zusätzlich im Steuersignal, nicht im Geld.` : "");
      } else if (aufschlag <= 0) {
        wirkung = "Vergütung liegt nicht über dem Basistarif — kein Anreiz, Energie hierher zu verschieben.";
      } else if (Math.abs(aufTag - aufNacht) < 1e-9) {
        wirkung = `Höchster Aufschlag zur Bedarfsspitze: <strong>${fmtDe(aufTag * 100, 2)} ct/kWh</strong>`
          + ` (${fmtDe(pct, 0)} % von ${fmtDe((preis + gewicht - basis) * 100, 2)} ct).`;
      } else {
        wirkung = `Höchster Aufschlag zur Bedarfsspitze: <strong>${fmtDe(aufTag * 100, 2)} ct/kWh</strong> am Tag,`
          + ` <strong>${fmtDe(aufNacht * 100, 2)} ct/kWh</strong> nachts (je ${fmtDe(pct, 0)} % der Differenz zur Standardvergütung`
          + ` von ${fmtDe(basis * 100, 2)} ct).`;
      }

      return `
        <div style="border:1px solid var(--divider-color);border-radius:8px;padding:12px 12px 4px;margin-bottom:12px">
          <div style="font-weight:500;margin-bottom:10px">Gemeinschaft ${nr}${nr === 2 ? " (optional)" : ""}</div>
          <div class="field-group">
            <label>Gemeinschaft</label>
            ${auswahl}
          </div>
          <div class="field-group">
            <label>Anteil (%)</label>
            <input type="number" data-field="${prefix}peakshare_share_pct${s}"
                   value="${pct}" min="0" max="100" step="1">
            <div class="help-text">Dein Aufteilungsschlüssel — gilt für Einspeisung und Bezug.</div>
          </div>
          ${openadr ? this._openadrFeld(d, prefix, s) : ""}
          ${this._gemeinschaftBezug(d, prefix, s, name) ? tarifAbschnitt("einspeisung", "Einspeisung in die Gemeinschaft") : ""}
          <div style="display:flex;gap:12px;flex-wrap:wrap">
            <div class="field-group" style="flex:1;min-width:120px">
              <label>Vergütung Tag (ct/kWh)</label>
              <input type="number" data-field="${prefix}peakshare_price${s}" data-unit="ct"
                     value="${ctAus(preis)}" min="0" max="200" step="0.1" ${gesperrt}>
            </div>
            <div class="field-group" style="flex:1;min-width:120px">
              <label>Vergütung Nacht (ct/kWh)</label>
              <input type="number" data-field="${prefix}peakshare_price_night${s}" data-unit="ct"
                     value="${server
                       ? (server.tarif.einspeisung_nacht != null ? ctAus(preisNacht) : "")
                       : (d[`peakshare_price_night${s}`] ? ctAus(d[`peakshare_price_night${s}`]) : "")}"
                     min="0" max="200" step="0.1" placeholder="wie am Tag" ${gesperrt}>
            </div>
            <div class="field-group" style="flex:1;min-width:120px">
              <label>Gewichtung (ct/kWh)</label>
              <input type="number" data-field="${prefix}peakshare_weight${s}" data-unit="ct"
                     value="${ctAus(gewicht)}" min="0" max="100" step="0.1">
            </div>
          </div>
          ${quoten ? `
          <div style="display:flex;gap:12px;flex-wrap:wrap">
            <div class="field-group" style="flex:1;min-width:140px">
              <label>Abnahmequote Tag (%) *</label>
              <input type="number" data-field="${prefix}peakshare_quote_pct${s}"
                     value="${Number(d[`peakshare_quote_pct${s}`] ?? 0) > 0 ? Number(d[`peakshare_quote_pct${s}`]) : ""}"
                     min="0" max="100" step="1" placeholder="z. B. 40">
            </div>
            <div class="field-group" style="flex:1;min-width:140px">
              <label>Abnahmequote Nacht (%)</label>
              <input type="number" data-field="${prefix}peakshare_quote_night_pct${s}"
                     value="${Number(d[`peakshare_quote_night_pct${s}`] ?? 0) > 0 ? Number(d[`peakshare_quote_night_pct${s}`]) : ""}"
                     min="0" max="100" step="1" placeholder="wie am Tag">
            </div>
          </div>
          <div class="help-text" style="margin-bottom:8px">Welcher Teil deiner angebotenen Einspeisung erfahrungsgemäß in der Gemeinschaft landet — steht in der EEG-Monatsabrechnung als Anteil der Einspeisung, der in der Gemeinschaft verbraucht wurde. Mittags im Sommer ist die Quote niedrig, weil alle einspeisen; nachts liegt sie nahe 100 %, solange die Gemeinschaft nachts mehr verbraucht, als eingespeist wird.</div>` : ""}
          <div class="help-text" style="margin-bottom:8px">${wirkung}</div>
          ${this._gemeinschaftBezug(d, prefix, s, name)}
          ${eintrag ? this._gemTarifInfo(eintrag, !!server, prefix) : ""}
        </div>`;
    };

    const summeFarbe = summe > 100 ? "#e53935" : "var(--secondary-text-color)";
    const summeText = summe > 100
      ? `Summe der Anteile: ${fmtDe(summe, 0)} % — mehr als 100 % ist nicht möglich, so lässt sich das nicht speichern.`
      : summe === 100
        ? `Summe der Anteile: 100 % — die ganze Einspeisung ist zugeordnet.`
        : `Summe der Anteile: ${fmtDe(summe, 0)} % — die restlichen ${fmtDe(100 - summe, 0)} % gehen zum Basistarif an den Energieversorger.`;

    // Der Block der zweiten Gemeinschaft erscheint erst auf Knopfdruck oder
    // wenn schon eine konfiguriert ist — ein leerer Block wäre für die
    // Mehrheit mit nur einer Gemeinschaft totes Formular.
    const zweiteOffen = !!d.peakshare_community_2 || this._gem2Open;
    const zweiterBlock = zweiteOffen
      ? block(2)
      : `<button class="btn-secondary" data-action="open-gemeinschaft-2" style="margin-bottom:12px">Zweite Gemeinschaft hinzufügen</button>`;

    // Eigenes Nachtfenster der Gemeinschaften: EEG/BEG-Verträge können ein
    // anderes Fenster haben als der Einspeisevertrag der Standardvergütung
    // (Nutzerwunsch 27.08.). Vorbelegt mit dem bisher wirksamen Fenster
    // (Fallback des Backends ist das Standard-Fenster), damit sich
    // Bestandsanlagen beim bloßen Speichern nicht ändern.
    // Wie beim Nachtfenster der Standardvergütung steht es IMMER da, sobald
    // die Gemeinschafts-Sektion sichtbar ist — nicht erst mit eingetragenem
    // Nachtsatz. Ein konditionales Feld muss beim Tippen nachgezogen werden,
    // und genau dieser Nachzug klemmte.
    // Ein Server-Tarif mit Nachtsatz setzt auch das Fenster (bei „Sonne"
    // nach dem heutigen Sonnenstand); die Felder zeigen es dann gesperrt.
    const serverNacht = [d.peakshare_community, d.peakshare_community_2]
      .map(n => this._gemTarifFuer(d, n))
      .find(g => g && g.tarif.einspeisung_nacht != null && g.fenster);
    const zweistellig = (h) => `${String(h).padStart(2, "0")}:00`;
    const fensterVon = serverNacht ? zweistellig(serverNacht.fenster[0]) : null;
    const fensterBis = serverNacht ? zweistellig(serverNacht.fenster[1]) : null;
    const fensterGesperrt = serverNacht ? "disabled" : "";
    const nachtGesetzt = !!serverNacht || Number(d.peakshare_price_night ?? 0) > 0
      || Number(d.peakshare_price_night_2 ?? 0) > 0;
    const gemStern = nachtGesetzt ? " *" : "";
    const nachtfenster = `
        <div style="display:flex;gap:12px;margin-top:8px">
          <div class="field-group" style="flex:1">
            <label>Nachtfenster der Gemeinschaften von${gemStern}</label>
            <input type="time" step="3600" data-field="${prefix}peakshare_night_start"
                   value="${fensterVon || d.peakshare_night_start || d.schedule_night_start || "20:00"}" ${fensterGesperrt}>
          </div>
          <div class="field-group" style="flex:1">
            <label>Nachtfenster bis${gemStern}</label>
            <input type="time" step="3600" data-field="${prefix}peakshare_night_end"
                   value="${fensterBis || d.peakshare_night_end || d.schedule_night_end || "06:00"}" ${fensterGesperrt}>
          </div>
        </div>
        <div class="help-text" style="margin-bottom:8px">${serverNacht
          ? (serverNacht.tarif.nacht === "sonne"
            ? "Vom Tarif der Gemeinschaft: von Sonnenuntergang bis Sonnenaufgang, nach dem heutigen Sonnenstand auf volle Stunden gerundet. Wandert mit den Jahreszeiten von selbst mit."
            : "Vom Tarif der Gemeinschaft.")
          : `Wann die Nachtvergütung der Gemeinschaften gilt. Darf über Mitternacht gehen — und darf sich vom Nachtfenster der Standardvergütung unterscheiden.${nachtGesetzt ? "" : " Ohne eingetragenen Nachtsatz wirkt es nicht."}`}</div>`;

    return this._featureCard({
      on,
      action: prefix ? "toggle-settings-feature" : "toggle-feature",
      feature: "enable_peakshare",
      icon: "mdi:account-group-outline",
      titel: "Energiegemeinschaft",
      beschreibung: "Bist du Mitglied einer Energiegemeinschaft, bekommt ein Teil deiner Einspeisung deren Vergütung statt der Standardvergütung. Der Fahrplan rechnet damit — und mit dem, was die Gemeinschaft davon wirklich aufnimmt: aus einer Prognose der Gemeinschaft (PeakShare, energy agent, OpenADR) oder aus einer festen Abnahmequote. Ohne Anteil (0 %) ist es reine Anzeige.",
      params: `
        <div class="field-group">
          <label>Bedarfsdaten der Gemeinschaft</label>
          <select data-field="${prefix}eeg_demand_source">
            <option value="peakshare" ${quoten || energyAgent || openadr ? "" : "selected"}>PeakShare-Prognose (EW Ansfelden)</option>
            <option value="energy_agent" ${energyAgent ? "selected" : ""}>energy agent</option>
            <option value="openadr" ${openadr ? "selected" : ""}>OpenADR (Beta)</option>
            <option value="quote" ${quoten ? "selected" : ""}>Feste Abnahmequote (Gemeinschaft ohne PeakShare)</option>
          </select>
          <div class="help-text">${openadr
            ? "Für Gemeinschaften mit OpenADR-3.1-Schnittstelle (EEG-Profil von Harald Geyer). Die Gemeinschaft liefert je Viertelstunde, welchen Teil deiner Einspeisung sie aufnimmt und welchen Teil deines Bezugs sie liefert, oft auch ihre Preise. Je Gemeinschaft eine eigene Adresse; abgerufen wird höchstens stündlich."
            : energyAgent
            ? "Holt Erzeugung und Verbrauch deiner Gemeinschaft von energy agent und rechnet daraus, wann sie Strom braucht und wann sie Überschuss hat — wie bei PeakShare. Tarife kommen weiter aus den Feldern unten."
            : quoten
            ? "Ohne Bedarfsprognose rechnet der Fahrplan mit einem Mischpreis: Anteil × Abnahmequote zum Gemeinschaftssatz, der Rest zur Standardvergütung — getrennt für Tag und Nacht. Das ist eine erklärte Annahme aus deiner Abrechnung, kein Steuersignal nach Stunden; auch die Gewinn- und Bilanzkarten rechnen damit."
            : "Holt die Bedarfsprognose der Gemeinschaften. Der Fahrplan rechnet daraus einen Preisaufschlag: Stunden mit hohem Bedarf werden wertvoller, dorthin verschiebt er die Einspeisung. Das funktioniert nur für Gemeinschaften, die über PeakShare der EW Ansfelden abgewickelt werden — für alle anderen die feste Abnahmequote wählen."}</div>
        </div>
        ${energyAgent ? this._energyAgentFeld(d, prefix) : ""}
        ${block(1)}
        ${zweiterBlock}
        <div class="help-text" style="color:${summeFarbe}">${summeText}</div>
        ${nachtfenster}
        <div class="help-text" style="margin-top:8px">
          <strong>Anteil</strong>: dein Aufteilungsschlüssel, also welcher Teil der Einspeisung
          dieser Gemeinschaft zugeordnet ist.
          <strong>Vergütung</strong>: was sie je Kilowattstunde zahlt — für eine
          Nachtvergütung gilt das Nachtfenster der Gemeinschaften oben.
          <strong>Gewichtung</strong>: ein Zuschlag ohne Geldfluss — der EEG-Bezieher spart
          Netzgebühren, das kommt nicht bei dir an, soll im Fahrplan aber zählen. Für eine
          BEG gibt es diesen Vorteil nicht, dort 0 eintragen.
        </div>`,
    });
  }

  /* ── Eigene PV-Prognose (forecast_source "eigen") ───────────── */

  _neueFlaeche(d) {
    // Vorbelegung einer neuen Zeile: was von der PV-Spitze noch nicht auf
    // Flächen verteilt ist, Neigung 30°, Süd — der häufigste Fall.
    const rest = Math.max(0, (Number(d?.pv_peak_kwp) || 0) - this._flaechenSummeKwp(d));
    return { name: "", kwp: rest > 0 ? Math.round(rest * 100) / 100 : "", neigung: 30, azimut: 180 };
  }

  _flaechenSummeKwp(d) {
    return (d?.pv_flaechen || []).reduce((s, f) => s + (Number(f?.kwp) || 0), 0);
  }

  _flaechenFehler(d) {
    // Dieselbe Prüfung wie pruefe_flaechen im Backend — damit die Meldung
    // am Feld steht und nicht als Speicherfehler zurückkommt.
    const liste = d?.pv_flaechen;
    if (!Array.isArray(liste) || liste.length === 0) {
      return "Mindestens eine PV-Fläche (kWp, Neigung, Azimut)";
    }
    if (liste.length > 8) return "Höchstens 8 PV-Flächen";
    for (let i = 0; i < liste.length; i++) {
      const f = liste[i] || {};
      const kwp = Number(f.kwp);
      if (!(kwp >= 0.05 && kwp <= 500)) return `PV-Fläche ${i + 1}: Leistung in kWp (0,05 bis 500)`;
      const neigung = f.neigung === "" || f.neigung == null ? 30 : Number(f.neigung);
      if (!(neigung >= 0 && neigung <= 90)) return `PV-Fläche ${i + 1}: Neigung zwischen 0 und 90 Grad`;
      const azimut = f.azimut === "" || f.azimut == null ? 180 : Number(f.azimut);
      if (!(azimut >= 0 && azimut <= 360)) return `PV-Fläche ${i + 1}: Azimut zwischen 0 und 360 Grad`;
      if (f.max_kw !== "" && f.max_kw != null) {
        const grenze = Number(f.max_kw);
        if (!(grenze >= 0.1 && grenze <= 500)) return `PV-Fläche ${i + 1}: Grenze in kW (0,1 bis 500) oder leer`;
      }
    }
    const verluste = d.pv_verluste_pct === "" || d.pv_verluste_pct == null ? 14 : Number(d.pv_verluste_pct);
    if (!(verluste >= 0 && verluste <= 60)) return "Systemverluste der PV-Prognose zwischen 0 und 60 %";
    return null;
  }

  _flaechenDaten(scope) {
    return scope === "settings_" ? (this._settingsData || {}) : this._wizardData;
  }

  _flaecheEingabe(el) {
    // Felder der Flächentabelle: data-flaeche = Index, data-key = Feld,
    // data-scope = "" (Assistent) oder "settings_" (Einstellungen). Bewusst
    // ohne data-field: die Speichern-Logik der Einstellungen liest alle
    // data-field-Elemente flach nach, eine Liste passt da nicht hinein.
    const scope = el.dataset.scope || "";
    const d = this._flaechenDaten(scope);
    const idx = Number(el.dataset.flaeche);
    if (!Array.isArray(d.pv_flaechen) || !d.pv_flaechen[idx]) return;
    const key = el.dataset.key;
    if (key === "name") {
      d.pv_flaechen[idx].name = el.value;
    } else {
      d.pv_flaechen[idx][key] = el.value === "" ? "" : Number(String(el.value).replace(",", "."));
    }
    if (key === "azimut") {
      // Himmelsrichtung neben dem Feld nachziehen — ohne Render, der den
      // Fokus kosten würde.
      const label = this._shadow?.querySelector(`[data-richtung="${scope}${idx}"]`);
      if (label) label.textContent = himmelsrichtung(d.pv_flaechen[idx].azimut);
    }
    if (scope !== "settings_") {
      this._saveWizardProgress();
      this._syncWeiterKnopf();
    }
  }

  _pvPrognoseFelder(d, prefix) {
    const liste = Array.isArray(d.pv_flaechen) ? d.pv_flaechen : [];
    const esc = (v) => this._escapeHtml(String(v ?? ""));
    const zeilen = liste.map((f, i) => `
      <div class="flaeche-zeile">
        <div class="field-group" style="margin:0">
          <label>Name</label>
          <input type="text" data-flaeche="${i}" data-key="name" data-scope="${prefix}" value="${esc(f.name)}" placeholder="z.B. Dach Süd" maxlength="40" title="${FLAECHE_HILFE.name}">
        </div>
        <div class="field-group" style="margin:0">
          <label>Leistung (kWp) *</label>
          <input type="number" data-flaeche="${i}" data-key="kwp" data-scope="${prefix}" value="${esc(f.kwp)}" min="0.05" max="500" step="0.01" placeholder="z.B. 5.5" title="${FLAECHE_HILFE.kwp}">
        </div>
        <div class="field-group" style="margin:0">
          <label>Neigung (°)</label>
          <input type="number" data-flaeche="${i}" data-key="neigung" data-scope="${prefix}" value="${esc(f.neigung ?? 30)}" min="0" max="90" step="1" title="${FLAECHE_HILFE.neigung}">
        </div>
        <div class="field-group" style="margin:0">
          <label>Azimut (°) <span style="color:var(--secondary-text-color)">— <span data-richtung="${prefix}${i}">${himmelsrichtung(f.azimut ?? 180)}</span></span></label>
          <input type="number" data-flaeche="${i}" data-key="azimut" data-scope="${prefix}" value="${esc(f.azimut ?? 180)}" min="0" max="360" step="1" title="${FLAECHE_HILFE.azimut}">
        </div>
        <div class="field-group" style="margin:0">
          <label>Grenze (kW)</label>
          <input type="number" data-flaeche="${i}" data-key="max_kw" data-scope="${prefix}" value="${esc(f.max_kw ?? "")}" min="0.1" max="500" step="0.1" placeholder="keine" title="${FLAECHE_HILFE.max_kw}">
        </div>
        <button class="btn-secondary" data-action="remove-flaeche" data-index="${i}" data-scope="${prefix}" title="Fläche entfernen" ${liste.length <= 1 ? "disabled" : ""} style="padding:8px 12px">
          <ha-icon icon="mdi:close" style="--mdc-icon-size:18px"></ha-icon>
        </button>
      </div>`).join("");
    const summe = this._flaechenSummeKwp(d);
    return `
      <div class="help-text" style="margin-bottom:8px">
        Eine Zeile je Modulfläche mit gleicher Ausrichtung — ein Süddach ist
        eine Zeile, ein Ost-West-Dach sind zwei. Der Standort kommt
        automatisch aus Home Assistant.
      </div>
      <dl class="help-text flaechen-hilfe" style="display:grid;grid-template-columns:max-content 1fr;gap:4px 12px;margin:0 0 12px">
        <dt style="font-weight:600">Name</dt><dd style="margin:0">${FLAECHE_HILFE.name}</dd>
        <dt style="font-weight:600">Leistung (kWp)</dt><dd style="margin:0">${FLAECHE_HILFE.kwp}</dd>
        <dt style="font-weight:600">Neigung (°)</dt><dd style="margin:0">${FLAECHE_HILFE.neigung}</dd>
        <dt style="font-weight:600">Azimut (°)</dt><dd style="margin:0">${FLAECHE_HILFE.azimut}</dd>
        <dt style="font-weight:600">Grenze (kW)</dt><dd style="margin:0">${FLAECHE_HILFE.max_kw}</dd>
      </dl>
      <div class="help-text" style="margin-bottom:12px">
        <button class="btn-link btn-tap" data-action="show-dialog" data-dialog="prognose_eigen">Anleitung: Eigene Prognose</button>
      </div>
      <div class="flaechen">${zeilen}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px">
        <button class="btn-secondary" data-action="add-flaeche" data-scope="${prefix}" ${liste.length >= 8 ? "disabled" : ""}>
          <ha-icon icon="mdi:plus" style="--mdc-icon-size:18px"></ha-icon> Fläche hinzufügen
        </button>
        <span class="help-text" style="margin:0">Summe ${fmtDe(summe, 2)} kWp${Number(d.pv_peak_kwp) > 0 && Math.abs(summe - Number(d.pv_peak_kwp)) > 0.05 ? ` — PV-Spitzenleistung ist mit ${fmtDe(Number(d.pv_peak_kwp), 2)} kWp eingetragen` : ""}</span>
      </div>
      <div class="field-group">
        <label>Systemverluste (%)</label>
        <input type="number" data-field="${prefix}pv_verluste_pct" data-leer="vorgabe"
               value="${zahlGesetzt(d.pv_verluste_pct) ? d.pv_verluste_pct : 14}" min="0" max="60" step="1" placeholder="14">
        <div class="help-text">Was zwischen Modul und Netz verloren geht: Verschmutzung, Kabel, ungleiche Module, Wechselrichter und Alterung. 14 % ist der übliche Richtwert. Neue, saubere Anlage eher 10 %, ältere oder verschattete eher 18 %. Liegt die Prognose im Vergleich dauerhaft zu hoch oder zu niedrig, lässt sich hier nachjustieren.</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:8px">
        <button class="btn-secondary" data-action="probe-pvprognose" data-scope="${prefix}" ${this._pvProbe.busy ? "disabled" : ""}>
          <ha-icon icon="mdi:weather-sunny" style="--mdc-icon-size:18px"></ha-icon> ${this._pvProbe.busy ? "Wird berechnet…" : "Prognose berechnen"}
        </button>
        ${prefix ? `<button class="btn-link" data-action="refresh-pvprognose" style="font-size:12px;padding:0" ${this._pvPrognoseBusy ? "disabled" : ""}>Gespeicherte Prognose jetzt holen</button>` : ""}
      </div>
      ${this._pvPrognoseErgebnis(prefix)}`;
  }

  _pvPrognoseErgebnis(prefix) {
    // Ergebnis von „Prognose berechnen" (ungespeicherte Flächen) hat Vorrang;
    // in den Einstellungen steht darunter der Stand des laufenden Providers.
    const tageZeile = (tage, spitze) => {
      if (!Array.isArray(tage) || tage.length === 0) return "";
      const heute = new Date();
      const zellen = tage.slice(0, 7).map((kwh, i) => {
        let label;
        if (i === 0) label = "Heute";
        else if (i === 1) label = "Morgen";
        else {
          const dd = new Date(heute);
          dd.setDate(dd.getDate() + i);
          label = this._getWeekdayShort(dd);
        }
        return `<div style="text-align:center;min-width:64px"><div style="font-size:12px;color:var(--secondary-text-color)">${label}</div><div style="font-weight:600">${fmtDe(Number(kwh) || 0, 1)}</div></div>`;
      }).join("");
      return `<div style="display:flex;gap:12px;flex-wrap:wrap;margin:8px 0 4px">${zellen}</div>
        <div class="help-text">kWh je Tag${spitze != null ? `, Spitze ${fmtDe(Number(spitze), 2)} kW` : ""}</div>`;
    };
    const warn = (text) => `<div class="help-text" style="margin-top:8px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">${this._escapeHtml(text)}</div>`;
    let html = "";
    const pr = this._pvProbe;
    if (pr.fehler) {
      html += warn(`Berechnung fehlgeschlagen: ${pr.fehler}`);
    } else if (pr.ergebnis) {
      const e = pr.ergebnis;
      html += `<div class="help-text" style="color:var(--primary-text-color)">Berechnet für ${fmtDe(Number(e.kwp_gesamt) || 0, 2)} kWp am Standort ${fmtDe(Number(e.standort?.breite) || 0, 3)} / ${fmtDe(Number(e.standort?.laenge) || 0, 3)}${e.ac_limit_kw ? `, gedeckelt auf ${fmtDe(Number(e.ac_limit_kw), 1)} kW` : ""}:</div>`
        + tageZeile(e.tage_kwh, e.spitze_kw);
      if (!e.ac_limit_kw) {
        // Im Assistenten kommt die AC-Grenze erst im nächsten Schritt —
        // die Vorschau zeigt deshalb ungedeckelte Spitzen.
        html += `<div class="help-text">${prefix
          ? "Ohne AC-Deckel gerechnet — die AC-Grenzleistung des Wechselrichters fehlt in der Anlage."
          : "Ohne AC-Deckel gerechnet: die AC-Grenzleistung des Wechselrichters kommt im nächsten Schritt „Anlage &amp; Batterie“. Im Betrieb wird die Summe darauf gedeckelt; nur diese Vorschau zeigt die Spitzen ungedeckelt."}</div>`;
      }
    }
    if (prefix) {
      const st = this._pvPrognoseStatus;
      if (this._pvPrognoseBusy) {
        html += `<div class="help-text">Prognose wird geholt…</div>`;
      } else if (st && Array.isArray(st.tage_kwh)) {
        const alter = st.alter_minuten == null ? "" : st.alter_minuten < 60
          ? `, geholt vor ${st.alter_minuten} min` : `, geholt vor ${Math.round(st.alter_minuten / 60)} h`;
        html += `<div class="help-text" style="margin-top:8px;color:var(--primary-text-color)">Gespeicherte Prognose (${fmtDe(Number(st.kwp_gesamt) || 0, 2)} kWp${alter})${st.fehler ? ` — letzter Abruf fehlgeschlagen: ${this._escapeHtml(st.fehler)}` : ""}:</div>`
          + tageZeile(st.tage_kwh, st.spitze_kw);
      } else if (st && st.fehler) {
        html += warn(`Noch keine Prognose geholt: ${st.fehler}`);
      }
    }
    return html;
  }

  async _probePvPrognose(scope) {
    const d = this._flaechenDaten(scope);
    const fehler = this._flaechenFehler(d);
    if (fehler) {
      this._showValidationError(fehler);
      return;
    }
    if (!this._hass) return;
    this._pvProbe = { busy: true, ergebnis: null, fehler: null };
    this._render();
    try {
      const ergebnis = await this._hass.callWS({
        type: "eeg_optimizer/probe_pvprognose",
        flaechen: (d.pv_flaechen || []).map((f) => ({
          name: f.name || "",
          kwp: Number(f.kwp),
          neigung: f.neigung === "" || f.neigung == null ? 30 : Number(f.neigung),
          azimut: f.azimut === "" || f.azimut == null ? 180 : Number(f.azimut),
          max_kw: f.max_kw === "" || f.max_kw == null ? null : Number(f.max_kw),
        })),
        verluste_pct: d.pv_verluste_pct === "" || d.pv_verluste_pct == null ? null : Number(d.pv_verluste_pct),
        ac_limit_kw: Number(d.inverter_ac_limit_kw) > 0 ? Number(d.inverter_ac_limit_kw) : null,
      });
      this._pvProbe = { busy: false, ergebnis, fehler: null };
    } catch (e) {
      this._pvProbe = { busy: false, ergebnis: null, fehler: e?.message || String(e) };
    }
    this._render();
  }

  async _loadPvPrognoseStatus(refresh = false) {
    if (this._pvPrognoseBusy || !this._hass) {
      if (!this._hass) this._pvPrognoseRequested = false;
      return;
    }
    this._pvPrognoseBusy = true;
    if (refresh) this._render();
    try {
      this._pvPrognoseStatus = await this._hass.callWS({
        type: "eeg_optimizer/get_pvprognose",
        ...(refresh ? { refresh: true } : {}),
      });
    } catch (e) {
      console.warn("Eigene PV-Prognose nicht abrufbar:", e);
      this._pvPrognoseStatus = { tage_kwh: null, fehler: e?.message || String(e) };
    } finally {
      this._pvPrognoseBusy = false;
      this._render();
    }
  }

  _ensurePvPrognoseStatus() {
    if (this._pvPrognoseStatus !== null || this._pvPrognoseBusy || this._pvPrognoseRequested) return;
    this._pvPrognoseRequested = true;
    this._loadPvPrognoseStatus();
  }

  /* ── Prognosevergleich (Dashboard-Karte) ────────────────────── */

  _vergleichWoche() {
    // Die nicht steuernde Quelle, sieben Tage aus ihren Sensoren. Steuert
    // Solcast, sind das die Sensoren der eigenen Berechnung; steuert die
    // eigene Berechnung, die Tagessensoren von Solcast (sonst Forecast.Solar).
    const states = this._hass?.states || {};
    const zahl = (id) => {
      const st = id ? states[id] : null;
      const v = st ? parseFloat(st.state) : NaN;
      return Number.isFinite(v) ? v : null;
    };
    if (this._config?.forecast_source !== "eigen") {
      const e = this._entityIds || {};
      const id = (k) => e[`eigen_${k}`] || `sensor.eeg_energy_optimizer_eigene_pv_prognose_${k}`;
      const werte = ["heute", "morgen", "tag_3", "tag_4", "tag_5", "tag_6", "tag_7"].map((k) => zahl(id(k)));
      if (werte.every((v) => v == null)) return null;
      return { label: "Eigene Berechnung", werte };
    }
    const kandidat = SOLCAST_DEFAULTS_CANDIDATES.forecast_tomorrow_entity.find((i) => states[i]);
    if (kandidat) {
      let prefix = kandidat.replace(/morgen$/, "");
      if (prefix.endsWith("fuer_") && !states[prefix + "tag_3"]) prefix = prefix.replace(/fuer_$/, "");
      const werte = [
        zahl(prefix + "heute"), zahl(kandidat),
        ...[3, 4, 5, 6, 7].map((t) => zahl(`${prefix}tag_${t}`)),
      ];
      return { label: "Solcast", werte };
    }
    if (states["sensor.energy_production_tomorrow"]) {
      return {
        label: "Forecast.Solar",
        werte: [zahl("sensor.energy_production_today"), zahl("sensor.energy_production_tomorrow"), null, null, null, null, null],
      };
    }
    return null;
  }

  _ensurePrognosevergleich() {
    if (!this._config?.pv_prognose_vergleich || !this._hass) return;
    // Halbstündlich nachziehen — so oft schreibt das Backend.
    const alt = !this._vergleich || Date.now() - (this._vergleichGeladen || 0) > 30 * 60 * 1000;
    if (alt && !this._vergleichBusy) this._loadPrognosevergleich(this._vergleichTag);
  }

  async _loadPrognosevergleich(datum = null) {
    if (this._vergleichBusy || !this._hass) return;
    this._vergleichBusy = true;
    try {
      this._vergleich = await this._hass.callWS({
        type: "eeg_optimizer/get_prognosevergleich",
        ...(datum ? { datum } : {}),
      });
      if (this._vergleich?.tag?.datum) this._vergleichTag = this._vergleich.tag.datum;
    } catch (e) {
      console.warn("Prognosevergleich nicht abrufbar:", e);
      this._vergleich = { aktiv: true, tage: [], uebersicht: [], tag: null, fehler: e?.message || String(e) };
    } finally {
      this._vergleichGeladen = Date.now();
      this._vergleichBusy = false;
      this._render();
    }
  }

  _renderVergleichChart(tag, fremdName) {
    const slots = tag.slots || [];
    const n = slots.length;
    if (n < 2) return "";
    const serien = [
      { label: fremdName, color: "#2196F3", data: tag.fremd, sw: 2 },
      { label: "Eigene Berechnung", color: "#FF9800", data: tag.eigen, sw: 2 },
      { label: "Gemessen", color: "#4CAF50", data: tag.gemessen, sw: 2.5 },
    ].filter((s) => s.data && Object.keys(s.data).length > 0);
    if (!serien.length) return "";
    const schmal = !!this._narrow;
    const width = this._cw("vgl");
    const height = schmal ? 230 : 280;
    const padding = { top: 12, right: schmal ? 8 : 16, bottom: schmal ? 46 : 44, left: schmal ? 32 : 46 };
    const chartW = width - padding.left - padding.right;
    const chartH = height - padding.top - padding.bottom;
    const fs = schmal ? 10 : 12;
    const maxVal = Math.max(0.5, ...serien.flatMap((s) => slots.map((t) => Number(s.data[t]) || 0))) * 1.1;
    const x = (i) => padding.left + (i / (n - 1)) * chartW;
    const y = (v) => padding.top + chartH - (v / maxVal) * chartH;

    let yLines = "";
    const stufen = schmal ? 2 : 4;
    for (let i = 0; i <= stufen; i++) {
      const yy = padding.top + (chartH / stufen) * i;
      yLines += `<line x1="${padding.left}" y1="${yy}" x2="${width - padding.right}" y2="${yy}" stroke="var(--divider-color)" stroke-dasharray="4"/>`;
      yLines += `<text x="${padding.left - 5}" y="${yy + 4}" text-anchor="end" font-size="${fs}" fill="var(--secondary-text-color)">${fmtDe(maxVal * (stufen - i) / stufen, 1)}</text>`;
    }
    let xLabels = "";
    const stepH = schmal ? 6 : 3;
    slots.forEach((iso, i) => {
      const d = new Date(iso);
      if (d.getMinutes() === 0 && d.getHours() % stepH === 0) {
        xLabels += `<text x="${x(i)}" y="${padding.top + chartH + 14}" text-anchor="middle" font-size="${fs}" fill="var(--secondary-text-color)">${d.getHours()}:00</text>`;
      }
    });
    let linien = "";
    serien.forEach((s) => {
      // Fehlende Slots unterbrechen die Linie, statt sie zu überbrücken.
      const segmente = [];
      let akt = [];
      slots.forEach((iso, i) => {
        const v = s.data[iso];
        if (v == null) {
          if (akt.length) segmente.push(akt);
          akt = [];
          return;
        }
        akt.push(`${x(i).toFixed(1)},${y(Number(v)).toFixed(1)}`);
      });
      if (akt.length) segmente.push(akt);
      segmente.forEach((seg) => {
        linien += `<polyline points="${seg.join(" ")}" fill="none" stroke="${s.color}" stroke-width="${s.sw}" stroke-linejoin="round"/>`;
      });
    });
    let legende = "";
    const ly = padding.top + chartH + (schmal ? 36 : 34);
    const itemW = chartW / 3;
    serien.forEach((s, idx) => {
      const lx = padding.left + idx * itemW;
      legende += `<line x1="${lx}" y1="${ly - 4}" x2="${lx + 16}" y2="${ly - 4}" stroke="${s.color}" stroke-width="${s.sw}"/>`;
      legende += `<text x="${lx + 20}" y="${ly}" font-size="${fs}" fill="var(--primary-text-color)">${this._escapeHtml(s.label)}</text>`;
    });
    return `<svg data-cw="vgl" viewBox="0 0 ${width} ${height}" style="width:100%;height:auto">${yLines}${xLabels}${linien}${legende}</svg>`;
  }

  _vergleichFeature(d, prefix) {
    const eigen = d.forecast_source === "eigen";
    const pq = this._prerequisites;
    const fremdDa = !pq || pq.solcast_solar || pq.forecast_solar;
    const hinweis = eigen && !fremdDa && d.pv_prognose_vergleich
      ? `<div class="help-text" style="margin-top:8px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">Weder Solcast noch Forecast.Solar ist installiert — ohne eine der beiden gibt es nichts zu vergleichen, und der p10 kommt erst nach 14 Tagen aus der eigenen Historie.</div>`
      : "";
    return this._featureCard({
      on: !!d.pv_prognose_vergleich,
      action: prefix ? "toggle-settings-feature" : "toggle-feature",
      feature: "pv_prognose_vergleich",
      icon: "mdi:compare-horizontal",
      titel: "Prognosevergleich",
      beschreibung: eigen
        ? `Solcast oder Forecast.Solar wird mitgelesen (muss installiert sein), ohne zu steuern. Jeden Morgen werden beide Prognosen festgehalten und gegen die Messung gestellt — die Karte „Prognosevergleich“ im Dashboard zeigt Verlauf und Fehler der letzten 30 Tage. Ist Solcast da, leiht sich die Notstrom-Reserve dessen p10; sonst kommt er nach 14 Tagen aus der eigenen Historie.`
        : `Die eigene Berechnung (Open-Meteo) läuft mit, ohne zu steuern — dafür die Flächen der Anlage eintragen. Jeden Morgen werden beide Prognosen festgehalten und gegen die Messung gestellt; die Karte „Prognosevergleich“ im Dashboard zeigt Verlauf und Fehler der letzten 30 Tage.`,
    }) + hinweis;
  }

  _prognoseQuelleFelder(d) {
    // Einstellungen: die steuernde Quelle als dieselben Karten wie im
    // Assistenten, nur kompakter. Für Solcast und Forecast.Solar folgen die
    // Sensoren dazu (vorbelegt aus der Erkennung) — zugeklappt, weil man sie
    // selten ändert; für die eigene Berechnung die Flächenkarte darunter.
    const pq = this._prerequisites;
    const karte = (wert, bild, titel) => {
      const gewaehlt = d.forecast_source === wert;
      const fehlt = pq && wert !== "eigen" && !pq[wert];
      // Ohne Prüfergebnis kein Urteil — „Eingerichtet" wäre geraten.
      const badge = wert === "eigen"
        ? `<span class="status-badge installed">Ohne Zusatz</span>`
        : !pq ? ""
          : fehlt
            ? `<span class="status-badge missing">Nicht eingerichtet</span>`
            : `<span class="status-badge installed">Eingerichtet</span>`;
      return `
        <div class="card forecast-option ${gewaehlt ? "selected" : ""}" data-action="select-settings-forecast" data-value="${wert}"
             role="button" aria-pressed="${gewaehlt}"
             style="padding:10px 8px;margin:0;cursor:pointer;text-align:center;display:flex;flex-direction:column;align-items:center;gap:6px">
          <div style="height:36px;display:flex;align-items:center;justify-content:center">${bild}</div>
          <div style="font-weight:500;font-size:14px;line-height:1.2">${titel}</div>
          ${badge}
        </div>`;
    };
    const logo = (name, alt) => `<img src="https://brands.home-assistant.io/${name}/logo.png" alt="${alt}" style="max-width:80px;max-height:36px;height:auto" onerror="this.style.display='none'">`;
    const fremd = d.forecast_source === "solcast_solar" || d.forecast_source === "forecast_solar";

    // Zugeklappt nur, solange die Pflichtsensoren stehen — fehlt einer,
    // gehören die Felder sofort in den Blick.
    const pflichtFehlt = fremd && (!String(d.forecast_remaining_entity || "").trim()
      || !String(d.forecast_tomorrow_entity || "").trim());
    const offen = this._prognoseSensorenOffen || pflichtFehlt;
    const kurz = (id) => {
      if (!id) return "—";
      return this._escapeHtml(this._hass?.states?.[id]?.attributes?.friendly_name || id);
    };
    const zusatz = d.forecast_source === "solcast_solar" && d.expert_mode;
    // Eigene Berechnung mit Vergleich: Gelesen wird nur, was hier steht.
    const vergleich = d.forecast_source === "eigen" && d.pv_prognose_vergleich;
    const heuteFeld = this._entityPickerHtml("settings_forecast_today_entity", d.forecast_today_entity, "PV-Prognose heute (gesamt)", "Gesamte PV-Produktion für heute in kWh, z.B. sensor.solcast_pv_forecast_prognose_heute. Trägt die Halbstunden von heute.", "sensor");
    const offenV = this._prognoseSensorenOffen;

    // Die Felder bleiben zugeklappt im DOM (display:none): das Speichern
    // liest alle data-field-Eingaben nach, auch die nicht sichtbaren.
    const sensoren = vergleich ? `
      <div style="margin-top:12px;border-top:1px solid var(--divider-color,#e0e0e0);padding-top:8px">
        <div data-action="toggle-prognose-sensoren" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none;gap:8px">
          <div style="min-width:0">
            <div style="font-weight:500">Solcast-Sensoren für den Vergleich</div>
            ${offenV ? "" : `<div class="help-text" style="margin:2px 0 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">Heute: ${kurz(d.forecast_today_entity)} · Morgen: ${kurz(d.forecast_tomorrow_entity)}</div>`}
          </div>
          <ha-icon icon="mdi:chevron-${offenV ? "up" : "down"}" style="--mdc-icon-size:22px;color:var(--secondary-text-color);flex:none"></ha-icon>
        </div>
        <div style="${offenV ? "" : "display:none;"}margin-top:12px">
          <div class="help-text" style="margin-bottom:12px">Gelesen werden nur diese Sensoren. Leer lassen, wenn mit Forecast.Solar verglichen werden soll.</div>
          ${heuteFeld}
          ${this._entityPickerHtml("settings_forecast_tomorrow_entity", d.forecast_tomorrow_entity, "PV-Prognose morgen", "Prognostizierte PV-Produktion für morgen in kWh.", "sensor")}
          ${this._entityPickerHtml("settings_forecast_remaining_entity", d.forecast_remaining_entity, "PV-Prognose verbleibend heute", "Verbleibende PV-Produktion für heute in kWh.", "sensor")}
        </div>
      </div>` : fremd ? `
      <div style="margin-top:12px;border-top:1px solid var(--divider-color,#e0e0e0);padding-top:8px">
        <div data-action="toggle-prognose-sensoren" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none;gap:8px">
          <div style="min-width:0">
            <div style="font-weight:500">Prognose-Sensoren</div>
            ${offen ? "" : `<div class="help-text" style="margin:2px 0 0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">Heute: ${kurz(d.forecast_remaining_entity)} · Morgen: ${kurz(d.forecast_tomorrow_entity)}</div>`}
          </div>
          <ha-icon icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:22px;color:var(--secondary-text-color);flex:none"></ha-icon>
        </div>
        <div style="${offen ? "" : "display:none;"}margin-top:12px">
          ${this._entityPickerHtml("settings_forecast_remaining_entity", d.forecast_remaining_entity, "Sensor PV-Prognose verbleibend heute *", "Verbleibende PV-Produktion für heute in kWh.", "sensor")}
          ${this._entityPickerHtml("settings_forecast_tomorrow_entity", d.forecast_tomorrow_entity, "Sensor PV-Prognose morgen *", "Prognostizierte PV-Produktion für morgen in kWh.", "sensor")}
          ${d.forecast_source === "solcast_solar" ? heuteFeld : ""}
          ${zusatz ? `
            <div style="margin:16px 0 8px;font-weight:500">Weitere Prognose-Sensoren (optional)</div>
            <div class="help-text" style="margin-bottom:12px">Werden beim Quellenwechsel automatisch erkannt. Nur ändern, wenn die Erkennung nicht passt.</div>
            ${[3, 4, 5, 6, 7].map(n => this._entityPickerHtml(`settings_forecast_day${n}_entity`, d[`forecast_day${n}_entity`], `PV-Prognose Tag ${n}`, `z.B. sensor.solcast_pv_forecast_prognose_tag_${n}`, "sensor")).join("")}
          ` : ""}
        </div>
      </div>` : "";

    return `
      <div class="field-group" style="margin-bottom:0">
        <label>Steuernde Quelle</label>
        <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px">
          ${karte("solcast_solar", logo("solcast_solar", "Solcast"), "Solcast Solar")}
          ${karte("forecast_solar", logo("forecast_solar", "Forecast.Solar"), "Forecast.Solar")}
          ${karte("eigen", `<img src="/eeg_optimizer_panel/logo.png" alt="Verein Energiewende Ansfelden" style="max-width:80px;max-height:36px;height:auto">`, `Eigene Berechnung<span style="display:inline-block;margin-left:6px;padding:1px 6px;border-radius:8px;font-size:11px;font-weight:600;vertical-align:middle;letter-spacing:0.03em;color:#fff;background:var(--warning-color,#ff9800)">BETA</span>`)}
        </div>
        <div class="help-text">Aus dieser Quelle rechnet der Fahrplan. Ein Wechsel lädt die Integration nach dem Speichern neu.</div>
      </div>
      ${sensoren}
      <div style="margin-top:12px">${this._vergleichFeature(d, "settings_")}</div>`;
  }

  _vergleichUrteil(z, fremdKurz) {
    // Die Antwort auf „welche war richtiger?" ganz oben, in einem Satz.
    // Maßstab ist der mittlere Tagesfehler in Prozent der Messung — er sagt,
    // wie weit eine Prognose im Schnitt danebenlag, egal in welche Richtung.
    // Unter drei Tagen gibt es kein Urteil, unter 14 nur ein vorläufiges.
    const n = z?.tage || 0;
    const kasten = (text, farbe) => `<div style="margin:4px 0 12px;padding:10px 12px;border-radius:6px;border-left:4px solid ${farbe};background:${farbe}1f;font-size:14px">${text}</div>`;
    const f = z?.quellen?.fremd;
    const e = z?.quellen?.eigen;
    if (n < 3 || !f || !e || f.mae_pct == null || e.mae_pct == null) {
      return kasten(`<strong>Noch kein Urteil</strong> — nach drei vollständigen Tagen steht hier, welche Prognose genauer war (bisher ${n}).`, "var(--secondary-text-color,#888)");
    }
    const fehler = (q) => `${fmtDe(q.mae_pct, 0)} %`;
    const naeher = z.naeher?.tage
      ? ` Näher an der Messung: ${fremdKurz} an ${z.naeher.fremd}, Eigene an ${z.naeher.eigen} von ${z.naeher.tage} Tagen.`
      : "";
    const vorlaeufig = n < 14 ? " (vorläufig)" : "";
    const abstand = Math.abs(f.mae_pct - e.mae_pct);
    if (abstand < 1) {
      return kasten(`<strong>Gleichauf${vorlaeufig}</strong> — beide liegen im Mittel um ${fehler(f)} daneben (${n} Tage).${naeher}`, "var(--info-color,#2196F3)");
    }
    const siegerEigen = e.mae_pct < f.mae_pct;
    const sieger = siegerEigen ? "Eigene Berechnung" : fremdKurz;
    return kasten(`<strong>Genauer${vorlaeufig}: ${sieger}</strong> — im Mittel ${fehler(siegerEigen ? e : f)} daneben, ${siegerEigen ? fremdKurz : "Eigene Berechnung"} ${fehler(siegerEigen ? f : e)} (${n} Tage).${naeher}`, "var(--success-color,#4CAF50)");
  }

  _renderPrognosevergleichKarte() {
    if (!this._config?.pv_prognose_vergleich) return "";
    const v = this._vergleich;
    const offen = this._vergleichOpen;
    const karte = (inhalt) => `
      <div class="card" style="margin-bottom:16px">
        <div data-action="toggle-vergleich-karte" style="display:flex;justify-content:space-between;align-items:center;gap:8px;cursor:pointer;user-select:none;margin:0 0 ${offen ? 4 : 0}px">
          <h3 class="settings-karte-titel" style="margin:0">Prognosevergleich</h3>
          <ha-icon icon="mdi:chevron-${offen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
        </div>
        ${offen ? inhalt : ""}
      </div>`;
    if (!offen) return karte("");
    if (!v) return karte(`<div class="help-text">Wird geladen…</div>`);
    const tage = v.tage || [];
    if (!tage.length) {
      return karte(`<div class="help-text">Noch keine Aufzeichnung. Beide Prognosen werden ab 5 Uhr morgens festgehalten, die Messung kommt im Lauf des Tages dazu.${v.fehler ? ` Letzter Fehler: ${this._escapeHtml(v.fehler)}` : ""}</div>`);
    }
    const tag = v.tag || {};
    const st = v.tag_statistik || {};
    const fremdName = FORECAST_LABELS[tag.fremd_name] || "Fremdprognose";
    const fremdKurz = tag.fremd_name === "forecast_solar" ? "Forecast.Solar" : "Solcast";
    const zwei = (n) => String(n).padStart(2, "0");
    const datumKurz = (d) => {
      const dd = new Date(`${d}T12:00:00`);
      return `${this._getWeekdayShort(dd)} ${zwei(dd.getDate())}.${zwei(dd.getMonth() + 1)}.`;
    };
    const kwh = (val) => (val == null ? "—" : fmtDe(Number(val), 1));
    const vz = (a) => (a > 0 ? "+" : a < 0 ? "−" : "");
    const abwText = (q) => {
      if (!q || q.abweichung_kwh == null) return "—";
      const a = q.abweichung_kwh;
      const p = q.abweichung_pct;
      return `${vz(a)}${fmtDe(Math.abs(a), 1)}${p != null ? ` (${vz(p)}${fmtDe(Math.abs(p), 0)} %)` : ""}`;
    };
    const auswahl = `<select data-vergleich-tag style="max-width:180px">${tage.slice().reverse().map((d) =>
      `<option value="${this._escapeHtml(d)}" ${d === tag.datum ? "selected" : ""}>${datumKurz(d)}</option>`).join("")}</select>`;
    const qf = st.quellen?.fremd;
    const qe = st.quellen?.eigen;
    const festgehalten = tag.festgehalten ? new Date(tag.festgehalten) : null;
    const tagZeile = `<div class="help-text" style="margin:6px 0 0">
      ${tag.vollstaendig ? "Ganzer Tag" : "Bisher"}: gemessen <strong>${kwh(st.gemessen_kwh)} kWh</strong>${qf ? `, ${fremdKurz} ${kwh(tag.vollstaendig ? qf.prognose_kwh : qf.prognose_bisher_kwh)} kWh` : ""}${qe ? `, Eigene ${kwh(tag.vollstaendig ? qe.prognose_kwh : qe.prognose_bisher_kwh)} kWh` : ""}${festgehalten ? ` — Prognosen festgehalten um ${zwei(festgehalten.getHours())}:${zwei(festgehalten.getMinutes())}` : ""}${st.spaet ? " (spät — zählt nicht in die Zusammenfassung)" : ""}
    </div>`;
    const z = v.zusammenfassung || {};
    const zq = (q, name) => q
      ? `${name}: Abweichung im Mittel ${q.bias_pct != null ? `${vz(q.bias_pct)}${fmtDe(Math.abs(q.bias_pct), 0)} %` : `${fmtDe(q.bias_kwh, 1)} kWh`}, Fehler ${fmtDe(q.mae_kwh, 1)} kWh je Tag${q.mae_kw != null ? ` (${fmtDe(q.mae_kw, 2)} kW je Halbstunde)` : ""}`
      : "";
    const naeher = z.naeher?.tage
      ? ` Näher an der Messung: ${fremdKurz} an ${z.naeher.fremd}, Eigene an ${z.naeher.eigen} von ${z.naeher.tage} Tagen.`
      : "";
    const ze = z.quellen?.eigen;
    const p10 = ze
      ? (ze.p10_faktor != null
        ? ` Empirischer p10 der eigenen Prognose: Faktor ${fmtDe(ze.p10_faktor, 2)} aus ${ze.p10_tage} Tagen.`
        : ` Empirischer p10 ab ${v.p10_min_tage || 14} vollständigen Tagen (bisher ${ze.p10_tage || 0}).`)
      : "";
    const kal = v.kalibrierung;
    const kalZeile = kal
      ? `<div class="help-text" style="margin-top:6px">${kal.aktiv
        ? `Kalibrierung der eigenen Prognose: gelernt aus ${kal.tage} ${kal.tage === 1 ? "Tag" : "Tagen"} (${kal.slots} Halbstunden), Faktor je Sonnenstand ${fmtDe(kal.faktor_min, 2)} bis ${fmtDe(kal.faktor_max, 2)}.`
        : "Kalibrierung der eigenen Prognose: noch keine Lerndaten — sie beginnt mit dem ersten gemessenen Tag."}</div>`
      : "";
    const zusammen = (z.tage
      ? `<div class="help-text" style="margin-top:10px"><strong>${z.tage} vollständige Tage${z.spaet_ausgelassen ? `, ${z.spaet_ausgelassen} spät festgehaltene ausgelassen` : ""}.</strong> ${[zq(z.quellen?.fremd, fremdKurz), zq(ze, "Eigene")].filter(Boolean).join(" · ")}.${naeher}${p10}</div>`
      : `<div class="help-text" style="margin-top:10px">Noch kein vollständiger Tag — die Auswertung beginnt mit der ersten ganzen Messung.</div>`) + kalZeile;
    const zelle = `style="padding:4px 6px;border-bottom:1px solid var(--divider-color);white-space:nowrap"`;
    const rechts = `style="padding:4px 6px;border-bottom:1px solid var(--divider-color);text-align:right;white-space:nowrap"`;
    const zeilen = (v.uebersicht || []).slice(0, 14).map((u) => {
      const f = u.quellen?.fremd;
      const e = u.quellen?.eigen;
      let naeherZ = "";
      if (f && e && f.abweichung_kwh != null && e.abweichung_kwh != null) {
        naeherZ = Math.abs(f.abweichung_kwh) < Math.abs(e.abweichung_kwh) ? fremdKurz : "Eigene";
      }
      return `<tr data-action="vergleich-tag" data-datum="${u.datum}" style="cursor:pointer${u.datum === tag.datum ? ";font-weight:600" : ""}">
        <td ${zelle}>${datumKurz(u.datum)}</td>
        <td ${rechts}>${kwh(f?.prognose_kwh)}</td>
        <td ${rechts}>${kwh(e?.prognose_kwh)}</td>
        <td ${rechts}>${kwh(u.gemessen_kwh)}${u.vollstaendig ? "" : " *"}${u.spaet ? " †" : ""}</td>
        <td ${rechts}>${abwText(f)}</td>
        <td ${rechts}>${abwText(e)}</td>
        <td ${zelle}>${naeherZ}</td>
      </tr>`;
    }).join("");
    const kopf = (t, r) => `<th style="padding:4px 6px;text-align:${r ? "right" : "left"};font-weight:normal;color:var(--secondary-text-color)">${t}</th>`;
    const tabelle = `
      <div style="overflow-x:auto;margin-top:10px">
        <table style="width:100%;border-collapse:collapse;font-size:13px">
          <thead><tr>${kopf("Tag")}${kopf(fremdKurz, true)}${kopf("Eigene", true)}${kopf("Gemessen", true)}${kopf(`Abw. ${fremdKurz}`, true)}${kopf("Abw. Eigene", true)}${kopf("Näher")}</tr></thead>
          <tbody>${zeilen}</tbody>
        </table>
        <div class="help-text">kWh je Tag; Abweichung = Prognose minus Messung. * Messung noch nicht vollständig. † Prognose erst nach 8 Uhr festgehalten (Home Assistant lief am Morgen nicht) — zählt nicht in die Zusammenfassung. Ein Tipp auf eine Zeile zeigt den Tag im Diagramm.</div>
      </div>`;
    return karte(`
      ${this._vergleichUrteil(z, fremdKurz)}
      <div class="help-text" style="margin-bottom:8px">Beide Prognosen, wie sie am Morgen standen, gegen die gemessene PV-Leistung. Steuernd ist ${this._config?.forecast_source === "eigen" ? "die eigene Berechnung" : fremdKurz}.</div>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px">
        <label style="margin:0">Tag</label>${auswahl}
        <button class="btn-link" data-action="refresh-prognosevergleich" style="font-size:12px;padding:0" ${this._vergleichBusy ? "disabled" : ""}>Aktualisieren</button>
      </div>
      ${this._renderVergleichChart(tag, fremdName)}
      ${tagZeile}${zusammen}${tabelle}`);
  }

  _anlageFields(d, prefix) {
    // Anlagendaten des Wechselrichters: was er netzseitig kann und ob eine
    // Einspeisegrenze gilt. Beides begrenzt im Modell die Summe aus
    // Einspeisung und Hauslast, gehört also zusammen — und zum Gerät, nicht
    // zur Optimierung. Im Wizard sind AC-Grenze und PV-Spitze Pflicht und
    // immer sichtbar; in den Einstellungen (prefix) sind es Gerätedaten, die
    // sich nie ändern — dort nur im Expertenmodus.
    const geraetedaten = (!prefix || d.expert_mode) ? `
      <div class="field-group">
        <label>AC-Grenzleistung des Wechselrichters (kW) *</label>
        <input type="number" data-field="${prefix}inverter_ac_limit_kw"
               value="${d.inverter_ac_limit_kw || ""}" min="0.1" max="200" step="0.1" placeholder="z.B. 8">
        <div class="help-text">Nennleistung auf der Netzseite, aus dem Datenblatt. Begrenzt in der Optimierung die Summe aus Einspeisung und Hausverbrauch — ein zu großer Wert erzeugt Pläne, die das Gerät nicht liefern kann.</div>
      </div>
      <div class="field-group">
        <label>PV-Spitzenleistung (kWp) *</label>
        <input type="number" data-field="${prefix}pv_peak_kwp"
               value="${d.pv_peak_kwp || ""}" min="0.1" max="200" step="0.1" placeholder="z.B. 9.9">
        <div class="help-text">Summe der Modulleistung. Ersatzwert, falls die AC-Grenzleistung fehlt, und Obergrenze für die Plausibilitätsprüfung der Tageswerte in der EEG-Statistik.</div>
      </div>` : "";
    return `
      ${geraetedaten}
      ${this._featureCard({
        on: !!d.grid_export_limit_enabled,
        action: prefix ? "toggle-settings-feature" : "toggle-feature",
        feature: "grid_export_limit_enabled",
        icon: "mdi:transmission-tower-export",
        titel: "Einspeisegrenze beachten",
        beschreibung: "Einschalten, wenn der Netzbetreiber die Einspeiseleistung begrenzt. Die Optimierung plant dann so, dass möglichst nichts abgeregelt wird, und die Steuerung hebt das Ladelimit an, wenn die Einspeisung trotzdem an der Grenze klebt.",
        params: `
          <div class="field-group">
            <label>Höhe der Grenze (kW) *</label>
            <input type="number" data-field="${prefix}grid_export_limit_kw"
                   value="${d.grid_export_limit_kw ?? 4}" min="0.1" max="100" step="0.1" placeholder="z.B. 4">
            <div class="help-text">Maximale Einspeiseleistung am Netzanschlusspunkt. Muss dem Wert im Wechselrichter entsprechen — eine Grenze, die es dort nicht gibt, verschenkt Einspeisung; eine, die wir nicht kennen, kostet Ertrag durch stille Abregelung.
              <button class="btn-link btn-tap" data-action="show-dialog" data-dialog="einspeisegrenze">Anleitung: Einspeisegrenze</button>
            </div>
          </div>`,
      })}
      ${this._exportLimitPlausibility(d)}`;
  }

  _exportLimitPlausibility(d) {
    // Huawei verrät über sensor.inverter_active_power_control, ob im Gerät
    // eine Exportbegrenzung aktiv ist. Weicht das von der Konfiguration ab,
    // sucht man sonst lange, warum abgeregelt wird oder Guard 1 grundlos anhebt.
    const state = this._readState("sensor.inverter_active_power_control")
      || this._readState("sensor.wechselrichter_active_power_control");
    if (!state) return "";
    const raw = String(state.state || "").toLowerCase();
    const deviceLimited = !(raw.startsWith("unlimited") || raw.startsWith("unbegrenzt") || raw === "");
    const configured = !!d.grid_export_limit_enabled;
    if (deviceLimited === configured) return "";
    const text = deviceLimited
      ? `Der Wechselrichter meldet eine aktive Exportbegrenzung („${this._escapeHtml(state.state)}“), hier ist aber keine Einspeisegrenze konfiguriert — die Optimierung plant dann Einspeisung, die still abgeregelt wird.`
      : `Hier ist eine Einspeisegrenze konfiguriert, der Wechselrichter meldet aber „${this._escapeHtml(state.state)}“ — die Ladelimit-Nachführung würde das Ladelimit grundlos anheben.`;
    return `<div class="help-text" style="margin-top:12px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">
      <ha-icon icon="mdi:alert-outline" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon> ${text}
    </div>`;
  }

  // Entitäten, die als Ein/Aus-Kriterium taugen — für die Auswahlliste
  // des Sperr-Felds. Reine Bequemlichkeit: Eingetragen werden darf alles,
  // die Liste schlägt nur das Naheliegende vor.
  _schalterEntitaeten() {
    const states = this._hass?.states || {};
    return Object.keys(states)
      .filter(e => e.startsWith("switch.") || e.startsWith("binary_sensor.") || e.startsWith("input_boolean."))
      .sort()
      .slice(0, 400);
  }

  _verbraucherEingabe(el) {
    // data-verbraucher = Index, data-key = Feld. Ohne data-field aus
    // demselben Grund wie die Flächentabelle (siehe _flaecheEingabe).
    const liste = this._settingsData?.spitzenkappung_verbraucher;
    const idx = Number(el.dataset.verbraucher);
    if (!Array.isArray(liste) || !liste[idx]) return;
    liste[idx][el.dataset.key] = String(el.value || "").trim();
  }

  _optZahl(v) {
    // Leeres Feld = nicht gesetzt (Vorgabe greift), sonst die Zahl.
    if (v === undefined || v === null || String(v).trim() === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : NaN;
  }

  _kappungMitBatterie(d) {
    const typ = d?.inverter_type || this._config?.inverter_type;
    if (!SPITZENKAPPUNG_BATTERIE_TREIBER.includes(typ)) return false;
    // Die Typliste nennt alle sieben — ob der Deckel an dieser Anlage geht,
    // weiß erst der Treiber (Victron ohne schreibbares −1 nicht). Läuft die
    // Spitzenkappung schon, steht es im Attribut ``kappung`` der
    // Bezugsspitze: ``batterie`` null = kein Entladedeckel
    // (sensor._kappung_batterie). Nur für den Treiber, der gerade läuft —
    // ein Typwechsel im Assistenten hat noch keinen Laufzeitwert.
    if (this._kappungOhneDeckel(typ)) return false;
    return true;
  }

  // true, wenn die laufende Spitzenkappung meldet, dass der Treiber keinen
  // Entladedeckel kann. Ohne Laufzeitwert (Funktion aus, Sensor fehlt): false.
  _kappungOhneDeckel(typ) {
    if (this._config?.inverter_type && typ !== this._config.inverter_type) return false;
    const kappung = this._readState(this._entityIds?.bezugsspitze_monat)?.attributes?.kappung;
    return !!kappung && typeof kappung === "object" && "batterie" in kappung && kappung.batterie == null;
  }

  _kappungReserveNetz(d) {
    // Reserve aus dem Netz nachladen: braucht Entladedeckel UND Netzladen
    // (schedule.spitzenreserve_netz_kw) — seit 2.1.64 alle Treiber.
    const typ = d?.inverter_type || this._config?.inverter_type;
    return NETZLADEN_SICHTBAR && this._kappungMitBatterie(d) && NETZLADEN_TREIBER.includes(typ);
  }

  _kappungBatterieZustand(b, grenzeKw) {
    // Was die Batterie-Stufe gerade tut — aus Plan und Executor (sensor.py
    // _kappung_batterie). Leer, solange noch kein Lauf da ist.
    if (!b) return "";
    const pct = (v) => fmtDe(Number(v), 0);
    const teile = [];
    if (b.statistik === false) {
      teile.push(`Die Statistik reicht noch nicht (${b.tage ?? 0} von 7 vergleichbaren Tagen) — bis dahin gilt die Mindestreserve.`);
    }
    if (b.reserve_pct != null && b.schwelle_pct != null && Number(b.reserve_pct) <= 0) {
      teile.push(`Keine Reserve nötig — in den letzten vier Wochen lag kein Verbrauch ${this._reserveGegen(b.schwelle_kw, grenzeKw)}. Die Batterie arbeitet normal und hält erst am Mindest-Ladestand (<strong>${pct(b.basis_pct ?? b.schwelle_pct)} %</strong>).`);
    } else if (b.reserve_pct != null && b.schwelle_pct != null) {
      const basis = b.basis_pct != null ? Number(b.basis_pct) : Number(b.schwelle_pct) - Number(b.reserve_pct);
      const formel = Number.isFinite(basis) && Number(b.schwelle_pct) > basis + 0.5
        ? ` (${pct(basis)} % Mindest-Ladestand + ${pct(Number(b.schwelle_pct) - basis)} % Spitzenreserve)`
        : "";
      // Wie in der Karte: die gedeckelte Differenz, damit „Reserve jetzt"
      // und die Formel daneben dieselbe Zahl nennen.
      const reserveJetzt = Number.isFinite(basis) ? Math.max(0, Number(b.schwelle_pct) - basis) : Number(b.reserve_pct);
      teile.push(`Reserve jetzt <strong>${pct(reserveJetzt)} %</strong> — unter <strong>${pct(b.schwelle_pct)} %</strong> Ladestand${formel} deckt die Batterie nur noch, was ${this._reserveGegen(b.schwelle_kw, grenzeKw)} liegt.`);
    } else if (b.plan_pct != null) {
      teile.push(`Der Fahrplan hält <strong>${pct(b.plan_wirksam_pct ?? b.plan_pct)} %</strong> für Spitzen zurück.`);
    }
    if (b.aktiv && b.deckel_kw != null) {
      teile.push(b.deckel_kw > 0
        ? `Gerade aktiv: Die Batterie gibt höchstens <strong>${fmtDe(Number(b.deckel_kw), 2)} kW</strong> ab.`
        : "Gerade aktiv: Die Batterie hält ihre Reserve, die Grundlast kommt aus dem Netz.");
    } else if (b.aktiv) {
      teile.push("Gerade aktiv, aber der Entladedeckel ist noch nicht gesetzt — wird wiederholt.");
    }
    if (b.batterie_gesperrt) {
      teile.push("Die Batterie ist gerade gesperrt, bis der Wechselrichter zurückfällt.");
    }
    return teile.join(" ");
  }

  _spitzenkappungFields(d, prefix) {
    // Zwei Stufen (spitzenreserve.py, spitzenkappung.py): Die Batterie hält
    // eine Reserve und deckt darin nur, was über der Grenze liegt; reicht das
    // nicht, werden Verbraucher abgeschaltet. Geschaltet wird switch.* und
    // input_boolean.*, die Leistung kommt aus einem Sensor.
    const esc = (v) => this._escapeHtml(v ?? "");
    const mitBatterie = this._kappungMitBatterie(d);
    const liste = Array.isArray(d.spitzenkappung_verbraucher) ? d.spitzenkappung_verbraucher : [];
    const states = this._hass?.states || {};
    const schalter = Object.keys(states)
      .filter(e => e.startsWith("switch.") || e.startsWith("input_boolean.")).sort().slice(0, 400);
    const leistung = Object.keys(states)
      .filter(e => e.startsWith("sensor.")
        && ["w", "kw"].includes(String(states[e]?.attributes?.unit_of_measurement || "").toLowerCase()))
      .sort().slice(0, 400);

    // Was gerade abgeschaltet ist — aus den Attributen der Bezugsspitze.
    const kappung = this._readState(this._entityIds?.bezugsspitze_monat)?.attributes?.kappung;
    const ab = kappung?.abgeschaltet || [];
    const batterieText = this._kappungBatterieZustand(kappung?.batterie, d.spitzenkappung_grenze_kw ?? 5);
    const zustand = !kappung ? "" : `
      <div class="help-text" style="margin-bottom:12px">
        ${kappung.schwelle_kw != null
          ? `Gekappt wird über <strong>${fmtDe(Number(kappung.schwelle_kw), 2)} kW</strong> im Viertelstundenmittel. `
          : "Gerade nicht aktiv — die Optimierung ist aus oder pausiert. "}
        ${batterieText ? `${batterieText} ` : ""}
        ${ab.length ? `Abgeschaltet: ${ab.map(x => `<strong>${esc(x.name || x.entity)}</strong>`).join(", ")}.` : "Abgeschaltet ist nichts."}
        ${kappung.fehler ? `<br><span style="color:var(--error-color,#db4437)">Letzter Schaltfehler: ${esc(kappung.fehler)}</span>` : ""}
      </div>`;

    const zeilen = liste.map((v, i) => `
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-end;padding:10px 0;border-top:1px solid var(--divider-color,#e0e0e0)">
        <div class="field-group" style="flex:1;min-width:120px;margin:0">
          <label>${i + 1}. Name</label>
          <input type="text" data-verbraucher="${i}" data-key="name" value="${esc(v.name)}" placeholder="z.B. Tesla" maxlength="40">
        </div>
        <div class="field-group" style="flex:2;min-width:200px;margin:0">
          <label>Leistung (Sensor in W oder kW) *</label>
          <input type="text" list="eeg-kappung-leistung" data-verbraucher="${i}" data-key="leistung_entity" value="${esc(v.leistung_entity)}" placeholder="sensor.tesla_charger_power">
        </div>
        <div class="field-group" style="flex:2;min-width:200px;margin:0">
          <label>Schalter *</label>
          <input type="text" list="eeg-kappung-schalter" data-verbraucher="${i}" data-key="schalter_entity" value="${esc(v.schalter_entity)}" placeholder="switch.tesla_charge">
        </div>
        <div class="field-group" style="flex:1;min-width:110px;margin:0">
          <label>Nennleistung (kW)</label>
          <input type="number" data-verbraucher="${i}" data-key="nennleistung_kw" value="${esc(v.nennleistung_kw)}" min="0" max="50" step="0.1" placeholder="optional">
        </div>
        <div style="display:flex;gap:4px">
          <button class="btn-secondary" data-action="verbraucher-hoch" data-index="${i}" title="Früher abschalten" ${i === 0 ? "disabled" : ""} style="padding:8px 10px">
            <ha-icon icon="mdi:arrow-up" style="--mdc-icon-size:18px"></ha-icon>
          </button>
          <button class="btn-secondary" data-action="remove-verbraucher" data-index="${i}" title="Verbraucher entfernen" style="padding:8px 10px">
            <ha-icon icon="mdi:delete-outline" style="--mdc-icon-size:18px"></ha-icon>
          </button>
        </div>
      </div>`).join("");

    return this._featureCard({
      on: !!d.spitzenkappung_enabled,
      action: prefix ? "toggle-settings-feature" : "toggle-feature",
      feature: "spitzenkappung_enabled",
      icon: "mdi:transmission-tower-import",
      titel: "Bezugsspitzen kappen",
      beschreibung: mitBatterie
        ? "Mit der neuen Tarifstruktur (je nach Netzbereich ab 2027 oder 2028) kostet der höchste Viertelstunden-Bezug des Monats extra. Solange die Batterie genug hat, deckt sie Spitzen ohnehin. Wird sie knapp, hält sie eine Reserve zurück: Darin gibt sie nur noch ab, was über dem Grenzwert liegt, die Grundlast kommt aus dem Netz. Wie groß die Reserve ist, rechnet die Integration aus dem Verbrauch der letzten vier Wochen. Reicht die Batterie nicht, schaltet sie die Verbraucher unten der Reihe nach ab. Ist die Optimierung aus oder pausiert, greift nichts davon."
        : "Mit der neuen Tarifstruktur (je nach Netzbereich ab 2027 oder 2028) kostet der höchste Viertelstunden-Bezug des Monats extra. Droht die laufende Viertelstunde über den Grenzwert und über die bisherige Monatsspitze zu steigen, schaltet die Integration die Verbraucher unten der Reihe nach ab — und wieder ein, sobald sie eine volle Viertelstunde lang Platz hätten. Gemessen wird am Netz, also nach der Batterie: Was sie deckt, zählt gar nicht erst. Über die Batterie kappt dieser Wechselrichter hier nicht (bei Victron etwa, wenn die Integration die Wechselrichtergrenze nicht zurücksetzen kann) — deshalb braucht es mindestens einen Verbraucher. Ist die Optimierung aus oder pausiert, wird alles wieder eingeschaltet.",
      params: `
        ${zustand}
        <div class="field-group">
          <label>Grenzwert (kW) *</label>
          <input type="number" data-field="${prefix}spitzenkappung_grenze_kw" value="${d.spitzenkappung_grenze_kw ?? 5}" min="2" max="20" step="0.1">
          <div class="help-text">Bis hierher darf eine Viertelstunde im Mittel gehen — darunter wird nichts gekappt. Wer ohnehin regelmäßig so viel braucht (etwa ein Auto, das mit 5 kW lädt), trägt diesen Wert ein. Liegt die Monatsspitze schon höher, gilt sie — bis dorthin kostet es nichts mehr. Unter 2 kW geht es nicht: So viel wird ohnehin mindestens verrechnet.</div>
        </div>
        ${mitBatterie ? `
        <div style="display:flex;gap:12px;flex-wrap:wrap">
          <div class="field-group" style="flex:1;min-width:160px">
            <label>Mindestreserve (%)</label>
            <input type="number" data-field="${prefix}spitzenkappung_reserve_min_pct" data-leer="vorgabe" value="${d.spitzenkappung_reserve_min_pct ?? 0}" min="0" max="80" step="1">
            <div class="help-text">Hält die Batterie immer für Spitzen zurück, auch wenn die Statistik weniger sagt. 0 = nur, was die Statistik verlangt.</div>
          </div>
          <div class="field-group" style="flex:1;min-width:160px">
            <label>Maximalreserve (%)</label>
            <input type="number" data-field="${prefix}spitzenkappung_reserve_max_pct" data-leer="vorgabe" value="${d.spitzenkappung_reserve_max_pct ?? 30}" min="0" max="80" step="1">
            <div class="help-text">Mehr hält sie nie zurück, egal was die Statistik sagt. 0 schaltet die Reserve ab, leer heißt 30. Beide Werte liegen über dem Mindest-Ladestand.</div>
          </div>
        </div>
        ${this._kappungReserveWarnung(d)}
        ${this._kappungReserveNetz(d) ? `
        <div class="field-group">
          <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
            <input type="checkbox" data-field="${prefix}spitzenkappung_reserve_netz" ${d.spitzenkappung_reserve_netz ? "checked" : ""}>
            <div>
              <div style="font-weight:500">Reserve notfalls aus dem Netz nachladen <span style="display:inline-block;margin-left:4px;padding:1px 6px;border-radius:8px;font-size:11px;font-weight:600;color:#fff;background:var(--warning-color,#ff9800)">BETA</span></div>
              <div class="help-text" style="margin-top:4px">Reicht die Sonne nicht, lädt der Fahrplan die Reserve vor der nächsten erwarteten Spitze aus dem Netz nach, unabhängig vom Preis, aber in den günstigsten Viertelstunden davor. Mit Bezug aus der Gemeinschaft oder Börsenpreis (Reiter Tarife, Bezug) sind das die Viertelstunden, in denen sie Strom übrig hat bzw. die billigsten. Das Nachladen selbst bleibt unter dem Grenzwert. Es kostet die Lade- und Entladeverluste und Strom, der auch dann gekauft ist, wenn die Spitze ausbleibt. Wirkt nur, wenn der Wechselrichter aus dem Netz laden kann (SolaX Gen6 etwa nicht).</div>
            </div>
          </label>
        </div>` : ""}` : ""}
        <datalist id="eeg-kappung-leistung">${leistung.map(e => `<option value="${esc(e)}"></option>`).join("")}</datalist>
        <datalist id="eeg-kappung-schalter">${schalter.map(e => `<option value="${esc(e)}"></option>`).join("")}</datalist>
        <div class="help-text" style="margin-bottom:4px">Verbraucher in der Reihenfolge, in der abgeschaltet wird${mitBatterie ? " — erst, wenn die Batterie die Spitze nicht mehr deckt" : ""}. Der Leistungssensor zeigt, ob der Verbraucher gerade läuft und wie viel das Abschalten bringt — geschaltet wird nur, was läuft. Wieder eingeschaltet wird er, wenn er neben dem übrigen Haus unter die Grenze passt; die Nennleistung (optional) sagt, wie viel er dann zieht, falls der Sensor beim Abschalten weniger zeigte. Muss er kurz danach wieder aus, bleibt er jedes Mal doppelt so lange aus (bis 60 min). Was jemand von Hand wieder einschaltet, bleibt an, bis die nächste Spitze droht.</div>
        ${zeilen}
        <div style="padding-top:10px;border-top:1px solid var(--divider-color,#e0e0e0)">
          <button class="btn-secondary" data-action="add-verbraucher" ${liste.length >= 10 ? "disabled" : ""}>
            <ha-icon icon="mdi:plus" style="--mdc-icon-size:18px"></ha-icon> Verbraucher hinzufügen
          </button>
        </div>`,
    });
  }

  _kappungReserveWarnung(d) {
    // Hülle immer da: _syncKappungWarnung tauscht nur ihren Inhalt, ohne
    // Render (der den Speichern-Knopf austauschen würde).
    return `<div data-kappung-warnung>${this._kappungReserveWarnungText(d)}</div>`;
  }

  _kappungReserveWarnungText(d) {
    // Mindest-Ladestand + Mindestreserve über der Hälfte: Die Batterie steht
    // dann fast immer still, und mit „aus dem Netz nachladen“ wird die
    // Reserve jeden Abend gekauft (Häusler, Nov. 2026: 35 % + 40 Punkte,
    // 34,5 kWh — das Haus lief nachts ganz aus dem Netz, nachmittags wurden
    // 6 kWh nur für die Reserve gekauft). Gerechnet wie im Backend: der
    // Boden mit seinem Deckel (_socGrenzen), die Mindestreserve höchstens so
    // groß wie die Maximalreserve (Vorgabe 30), die Summe höchstens bis zum
    // höchsten Boden. Nur ein Hinweis, kein Verbot.
    const { boden, maxBoden } = this._socGrenzen(d);
    const rMax = this._optZahl(d.spitzenkappung_reserve_max_pct) ?? 30;
    const rMin = Math.min(this._optZahl(d.spitzenkappung_reserve_min_pct) ?? 0, rMax);
    if (!(rMin > 0)) return "";
    const summe = Math.min(boden + rMin, Math.max(boden, maxBoden));
    if (!(summe > KAPPUNG_RESERVE_WARNUNG_PCT)) return "";
    const netz = d.spitzenkappung_reserve_netz && this._kappungReserveNetz(d);
    return `<div class="help-text" style="margin:-4px 0 12px;color:var(--error-color,#db4437)">Mindest-Ladestand und Mindestreserve zusammen ergeben ${summe} %: Darunter gibt die Batterie nur noch für Spitzen über dem Grenzwert etwas ab, die übrige Zeit kommt das Haus aus dem Netz.${netz ? " Weil die Reserve aus dem Netz nachgeladen wird, wird sie zudem jeden Abend vor Sonnenuntergang zugekauft, auch wenn keine Spitze kommt." : ""} Die Statistik rechnet die nötige Reserve selbst aus, meist reicht eine Mindestreserve von 0 bis 10 %.</div>`;
  }

  _syncKappungWarnung() {
    const el = this._shadow?.querySelector("[data-kappung-warnung]");
    if (el) el.innerHTML = this._kappungReserveWarnungText(this._settingsData || {});
  }

  _heizstabFields(d, prefix) {
    // Heizstab (Fronius Ohmpilot per Modbus TCP) als Senke für Überschuss,
    // den weder Batterie noch Netz aufnehmen. Nur in den Einstellungen —
    // wer keinen hat, sieht eine ausgeschaltete Karte und sonst nichts.
    // Die Regel dahinter steht in heizstab/controller.py.
    return this._featureCard({
      on: !!d.heizstab_enabled,
      action: prefix ? "toggle-settings-feature" : "toggle-feature",
      feature: "heizstab_enabled",
      icon: "mdi:heating-coil",
      titel: `Heizstab steuern — nur Fronius Ohmpilot${BETA_BADGE}`,
      beschreibung: "Überschuss, den weder Batterie noch Netz aufnehmen, geht in den Heizstab statt abgeregelt zu werden. Gesteuert wird direkt per Modbus TCP — der Ohmpilot muss dafür vom Wechselrichter entkoppelt sein. Ist die Optimierung aus, ist auch der Heizstab aus.",
      params: `
        ${d.grid_export_limit_enabled ? "" : `
        <div class="help-text" style="margin-bottom:12px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">
          <ha-icon icon="mdi:alert-outline" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
          <strong>Keine Einspeisegrenze konfiguriert.</strong> Der Heizstab nimmt nur, was über die Einspeisegrenze hinausgeht — ohne sie gilt die AC-Grenzleistung des Wechselrichters minus 0,5 kW als Grenze, und der Heizstab startet praktisch nie. Unter „Anlage" die Einspeisegrenze einschalten (z. B. 4 kW).
        </div>`}
        <div style="display:flex;gap:12px;flex-wrap:wrap">
        <div class="field-group" style="flex:3;min-width:220px">
          <label>Adresse des Ohmpilot (IP oder Hostname) *</label>
          <input type="text" data-field="${prefix}heizstab_host" value="${this._escapeHtml(d.heizstab_host || "")}" placeholder="z.B. 192.168.1.58">
          <div class="help-text">Nur die Adresse, keine URL — also <code>192.168.1.58</code> statt <code>http://192.168.1.58/</code> (eine URL wird beim Speichern automatisch gekürzt). Der Ohmpilot hat einen eigenen Modbus-TCP-Server. Die Kopplung zum Gen24 im Wechselrichter lösen — sonst schreiben zwei Steuerungen auf dasselbe Register, und der Gen24 regelt die Einspeisung auf null.
            <button class="btn-link btn-tap" data-action="show-dialog" data-dialog="heizstab">Anleitung: Heizstab</button>
          </div>
        </div>
        <div class="field-group" style="flex:1;min-width:110px">
          <label>Modbus-Port</label>
          <input type="number" data-field="${prefix}heizstab_port" value="${d.heizstab_port ?? 502}" min="1" max="65535" step="1">
        </div>
        </div>
        <div class="field-group">
          <label>Leistung des Heizstabs (kW) *</label>
          <input type="number" data-field="${prefix}heizstab_max_kw" value="${d.heizstab_max_kw ?? 6}" min="0.5" max="30" step="0.5">
          <div class="help-text">Nennleistung des angeschlossenen Heizstabs — 3 kW einphasig, 6 oder 9 kW dreiphasig. Mehr kann der Ohmpilot nicht vorgeben.</div>
        </div>
        <div style="display:flex;gap:12px;flex-wrap:wrap">
        <div class="field-group" style="flex:1;min-width:220px">
          <label>Maximaltemperatur (°C) *</label>
          <input type="number" data-field="${prefix}heizstab_maxtemp_c" value="${d.heizstab_maxtemp_c ?? 80}" min="30" max="95" step="1">
          <div class="help-text">Bis zu dieser Wassertemperatur darf der Heizstab heizen; darüber bleibt er aus, weiter geht es 3 K darunter. Der Ohmpilot hat zusätzlich seinen eigenen Übertemperaturschutz.</div>
        </div>
        <div class="field-group" style="flex:1;min-width:220px">
          <label>Mindesttemperatur (°C)</label>
          <input type="number" data-field="${prefix}heizstab_mintemp_c" value="${d.heizstab_mintemp_c ?? 0}" min="0" max="90" step="1">
          <div class="help-text">Darunter hat der Heizstab Vorrang vor der Einspeisung: Er nimmt allen PV-Überschuss, auch den unterhalb der Einspeisegrenze, bis 5 K darüber — aber weder Netz- noch Batteriestrom. 0 = keine Mindesttemperatur; der Heizstab heizt dann nach Plan und nimmt darüber hinaus, was an der Einspeisegrenze abgeregelt würde.</div>
        </div>
        </div>
        ${Number(d.heizstab_mintemp_c) > 0 ? `
        <div class="field-group">
          <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
            <input type="checkbox" data-field="${prefix}heizstab_netzbezug" ${d.heizstab_netzbezug ? "checked" : ""}>
            <div>
              <div style="font-weight:500">Unter der Mindesttemperatur auch aus dem Netz heizen</div>
              <div class="help-text" style="margin-top:4px">Eingeschaltet heizt der Heizstab unter der Mindesttemperatur mit voller Leistung, egal woher der Strom kommt — und die Optimierung entlädt derweil nicht ins Netz. Ausgeschaltet (Vorgabe) wird nie Netzstrom verheizt; ohne Sonne bleibt das Wasser dann kalt.</div>
            </div>
          </label>
        </div>` : ""}
        <div class="help-text" style="margin:4px 0 12px;padding:10px 12px;background:var(--info-color,#2196f3)14;border-left:3px solid var(--info-color,#2196f3);border-radius:4px">
          <strong>Aufteilung des Überschusses:</strong> Geplante Wärme kommt aus dem Fahrplan — dort sind Batterie und Heizstab schon gemeinsam geplant. Für den <em>ungeplanten</em> Überschuss regeln beide gemeinsam, gewichtet nach Ladestand — unter 20 % bekommt die Batterie alles (ihre Energie trägt durch die Nacht, die Wärme nicht), ab 50 % ist es die Hälfte, dazwischen gleitend. Unter der Mindesttemperatur hat der Heizstab Vorrang mit voller Leistung.
        </div>
        <div style="display:flex;gap:12px;flex-wrap:wrap">
        <div class="field-group" style="flex:1;min-width:220px">
          <label>Puffervolumen (Liter)</label>
          <input type="number" data-field="${prefix}heizstab_puffer_liter" value="${d.heizstab_puffer_liter || ""}" min="0" max="10000" step="10" placeholder="z.B. 600">
          <div class="help-text">Wie groß der Speicher ist, den der Heizstab erwärmt. Daraus rechnet der Optimierungsplan, wie viel Wärme noch hineinpasst — und hält abends die Batterie zurück, solange diese Wärme mehr wert ist als die Einspeisung. Bei Schichtspeichern nur den Teil angeben, der tatsächlich warm wird (oft weniger als das Typenschild sagt). Auf ein paar hundert Liter kommt es nicht an. Leer = der Heizstab bekommt wie bisher nur, was ohnehin abgeregelt würde.</div>
        </div>
        <div class="field-group" style="flex:1;min-width:220px">
          <label>Wärmewert (ct/kWh)</label>
          <input type="number" data-field="${prefix}heizstab_waermewert" data-unit="ct"
                 value="${ctAus(d.heizstab_waermewert ?? 0)}" min="0" max="100" step="0.1">
          <div class="help-text">Was eine Kilowattstunde Wärme ersetzt — der Preis der Energie, mit der du sonst heizen würdest (Gas, Wärmepumpe, Strom). Jede Kilowattstunde in den Puffer zählt mit diesem Wert — in „Ersparnis durch PV" wie im Optimierungsgewinn. 0 = Wärme wird gezählt, aber nicht bewertet.</div>
        </div>
        </div>
        <div class="field-group">
          <label>Heizstab sperren, solange diese Entität eingeschaltet ist</label>
          <input type="text" list="eeg-sperr-entities" data-field="${prefix}heizstab_sperr_entity" value="${this._escapeHtml(d.heizstab_sperr_entity || "")}" placeholder="z.B. switch.holzvergaser">
          <datalist id="eeg-sperr-entities">
            ${this._schalterEntitaeten().map(e => `<option value="${this._escapeHtml(e)}"></option>`).join("")}
          </datalist>
          <div class="help-text">Für eine zweite Wärmequelle — Holzvergaser, Kessel, Wärmepumpe —, die den Puffer selbst heizt. Solange die Entität „ein" meldet, bleibt der Heizstab aus, und der Plan rechnet nicht mit ihm. Ist sie nicht erreichbar, gilt der Heizstab als frei: Ein ausgefallener Sensor soll ihn nicht unbemerkt stilllegen.</div>
        </div>`,
    });
  }

  _renderStepAnlage() {
    // Alle physikalischen Grenzen an einem Ort: was die Anlage netzseitig
    // kann (AC-Grenze, PV-Spitze, Einspeisegrenze) und was die Batterie darf
    // (Leistungsgrenze, Mindest-Ladestand, Expertenmodus: Ladedeckel).
    // Inhaltlich identisch mit dem Einstellungs-Tab „Anlage & Batterie".
    const d = this._wizardData;
    return `
      <p style="margin-bottom:16px;color:var(--secondary-text-color)">
        Diese Grenzen kommen aus den Datenblättern von Wechselrichter und
        Batterie — die Optimierung plant nie darüber hinaus.
        ${anleitungLink("anlage_batterie", "Anlage & Batterie")}
      </p>
      <h3 style="margin:4px 0 12px;font-size:16px">Anlage</h3>
      ${this._anlageFields(d, "")}
      <h3 style="margin:24px 0 12px;font-size:16px">Batterie</h3>
      ${this._batterieOptFields(d, "")}`;
  }

  _renderStepTarife() {
    const d = this._wizardData;
    return `
      <p style="margin-bottom:16px;color:var(--secondary-text-color)">
        Die Optimierung rechnet laufend den wirtschaftlich besten Lade- und
        Entladeplan. Diese Preise sind ihre Grundlage.
        ${anleitungLink("tarife", "Tarife & Gemeinschaft")}
      </p>
      ${this._controlHint(d.inverter_type)}
      <h3 style="margin:4px 0 12px;font-size:16px">Einspeisung</h3>
      ${this._verguetungFields(d, "")}
      <h3 style="margin:24px 0 12px;font-size:16px">Bezug</h3>
      ${this._kostenFields(d, "")}
      <h3 style="margin:24px 0 12px;font-size:16px">Energiegemeinschaft</h3>
      ${this._gemeinschaftFields(d, "")}`;
  }

  /* ── Schritt: Zusammenfassung ─────────────────── */

  _renderStepZusammenfassung() {
    const d = this._wizardData;
    const forecastName = FORECAST_LABELS[d.forecast_source] || "Forecast.Solar";
    const gesteuert = SCHEDULE_CONTROL_INVERTERS.includes(d.inverter_type);

    // Reiner Text: Sensornamen, Flächen- und Gemeinschaftsnamen (PeakShare-API)
    // landen hier — row() escapt beides, die Aufrufer übergeben kein HTML.
    const row = (label, value) =>
      `<div class="summary-row"><span class="label">${this._escapeHtml(label)}</span><span class="value">${this._escapeHtml(value)}</span></div>`;

    return `
      <p style="margin-bottom:16px;color:var(--secondary-text-color)">
        Überprüfe deine Einstellungen und klicke auf &ldquo;Fertig&rdquo; zum Speichern.
      </p>

      <div class="summary-section">
        <h3>Wechselrichter</h3>
        ${row("Typ", INVERTER_LABELS[d.inverter_type] || d.inverter_type)}
        ${row("Steuerung", gesteuert ? "Ladelimit + Entladung nach Fahrplan" : "Nur Anzeige — Steuerung derzeit nur Fronius, Huawei, Kostal, Sigenergy, SMA, SolaX und Victron")}
      </div>

      ${gesteuert ? `
      <div class="summary-section">
        <label style="display:flex;gap:10px;align-items:flex-start;cursor:pointer">
          <input type="checkbox" data-field="steuerung_einschalten" style="margin-top:3px"
                 ${d.steuerung_einschalten !== false ? "checked" : ""}>
          <span>
            <strong>Steuerung nach dem Fertigstellen einschalten</strong>
            <span class="help-text" style="display:block">
              Stellt den Optimizer auf <strong>Ein</strong> — ab dann steuert er deinen Speicher.
              Ohne Haken bleibt er auf <strong>Aus</strong>: Er rechnet und zeigt den Fahrplan,
              schreibt aber nichts an den Wechselrichter. Umschalten kannst du jederzeit im Dashboard.
              Ob der Wechselrichter die Befehle wirklich umsetzt, zeigt danach
              <em>Einstellungen → System → Ansteuerung prüfen</em>.
            </span>
          </span>
        </label>
      </div>` : ""}

      <div class="summary-section">
        <h3>Batterie &amp; PV</h3>
        ${row("Batterieladezustand (SOC)", d.battery_soc_sensor || "—")}
        ${row(
          "Kapazität",
          d.battery_capacity_sensor
            ? d.battery_capacity_sensor
            : d.battery_capacity_kwh + " kWh (manuell)"
        )}
        ${((d.huawei_device_ids || []).length >= 2)
          ? row("Wechselrichter", `${(d.huawei_device_ids || []).length} Geräte (Master/Slave) — alle Batterien werden gesteuert`)
          : ""}
        ${row("PV-Sensor", d.pv_power_sensor || "—")}
        ${d.pv_power_sensor_2 ? row("PV-Sensor 2", d.pv_power_sensor_2) : ""}
        ${(d.battery_power_charge_sensor && d.battery_power_discharge_sensor)
          ? row("Batterie-Leistung", `${d.battery_power_charge_sensor} − ${d.battery_power_discharge_sensor}`)
          : row("Batterie-Leistung", d.battery_power_sensor || "—")}
        ${d.battery_power_sensor_2 ? row("Batterie-Leistung 2", d.battery_power_sensor_2) : ""}
        ${(d.grid_power_export_sensor && d.grid_power_import_sensor)
          ? row("Netz-Leistung", `${d.grid_power_export_sensor} − ${d.grid_power_import_sensor}`)
          : row("Netz-Leistung", d.grid_power_sensor || "—")}
      </div>

      <div class="summary-section">
        <h3>Prognose</h3>
        ${row("Quelle", forecastName)}
        ${d.forecast_source === "eigen"
          ? (d.pv_flaechen || []).map((f, i) => row(
              f.name || `Fläche ${i + 1}`,
              `${fmtDe(Number(f.kwp) || 0, 2)} kWp, ${fmtDe(Number(f.neigung) || 0, 0)}° Neigung, Azimut ${fmtDe(Number(f.azimut) || 0, 0)}° (${himmelsrichtung(f.azimut)})`
            )).join("")
            + row("Systemverluste", fmtDe(zahlGesetzt(d.pv_verluste_pct) ? Number(d.pv_verluste_pct) : 14, 0) + " %")
          : row("Verbleibend heute", d.forecast_remaining_entity || "—")
            + row("Morgen", d.forecast_tomorrow_entity || "—")}
        ${row("Prognosevergleich", d.pv_prognose_vergleich
          ? (d.forecast_source === "eigen" ? "Aktiv — Solcast/Forecast.Solar läuft mit" : "Aktiv — eigene Berechnung läuft mit")
          : "Aus")}
      </div>

      <div class="summary-section">
        <h3>Anlage &amp; Batterie</h3>
        ${d.inverter_ac_limit_kw ? row("AC-Grenzleistung", fmtDe(Number(d.inverter_ac_limit_kw), 1) + " kW") : ""}
        ${d.pv_peak_kwp ? row("PV-Spitzenleistung", fmtDe(Number(d.pv_peak_kwp), 1) + " kWp") : ""}
        ${row("Einspeisegrenze", d.grid_export_limit_enabled ? `Aktiv — ${fmtDe(Number(d.grid_export_limit_kw ?? 4), 1)} kW` : "Deaktiviert")}
        ${row("Batterie-Leistungsgrenze", fmtDe(Number(d.discharge_power_kw ?? 5), 1) + " kW")}
        ${row("Mindest-Ladestand", fmtDe(this._socGrenzen(d).boden, 0) + " %"
          + (d.battery_capacity_kwh
            ? ` (${fmtDe(Number(d.battery_capacity_kwh) * this._socGrenzen(d).boden / 100, 2)} kWh Reserve)`
            : ""))}
      </div>

      <div class="summary-section">
        <h3>Tarife &amp; Gemeinschaft</h3>
        ${this._tarifZeilen(d).map((z) => row(z.label, z.wert)).join("")}
      </div>

      <div class="summary-section">
        <h3>Allgemein</h3>
        ${row("Expertenmodus", d.expert_mode ? "Aktiviert" : "Deaktiviert")}
      </div>`;
  }

  // Die Tarife einer Konfiguration als Zeilen {gruppe, label, wert}, reiner
  // Text (der Aufrufer escapt). Zusammenfassung des Assistenten und die
  // €-Übersicht im Dashboard zeigen dieselben Zahlen — gerechnet wie
  // bezugspreise_aus_config() in schedule.py. `gruppe` ist "einspeisung",
  // "bezug" oder "gemeinschaft".
  _tarifZeilen(d) {
    const preis = (v, fallback) => `${fmtDe(ctAus(v ?? fallback), 2)} ct/kWh`;
    const quelle = d.schedule_feedin_source || "manual";
    const netze = this._netzentgelte;
    const zeilen = [];
    const zeile = (gruppe, label, wert) => zeilen.push({ gruppe, label, wert });

    let basis;
    if (quelle === "oemag") {
      basis = this._oemagStatus?.preis
        ? `OeMAG — ${fmtDe(this._oemagStatus.preis * 100, 3)} ct/kWh`
        : "OeMAG (noch nicht geholt)";
    } else if (quelle === "oemag_estimate") {
      basis = this._oemagStatus?.schaetzung?.preis
        ? `OeMAG hochgerechnet — ${fmtDe(this._oemagStatus.schaetzung.preis * 100, 3)} ct/kWh`
        : this._oemagStatus?.preis
          ? `OeMAG hochgerechnet (noch nicht berechnet, vorerst ${fmtDe(this._oemagStatus.preis * 100, 3)} ct/kWh)`
          : "OeMAG hochgerechnet (noch nicht berechnet)";
    } else if (quelle === "spot") {
      basis = `Spotpreis ${(d.spot_market_area || "at") === "de" ? "EPEX DE" : "EPEX AT"}`
        + (Number(d.spot_feedin_fee ?? 0) !== 0 ? ` − ${fmtDe(ctAus(d.spot_feedin_fee), 2)} ct Abschlag` : "")
        + (Number(d.spot_feedin_fee_pct ?? 0) !== 0 ? ` − ${fmtDe(Number(d.spot_feedin_fee_pct), 1)} % vom Betrag` : "")
        + (this._spotStatus?.preis != null ? ` (jetzt ${fmtDe(this._spotStatus.preis * 100, 2)} ct/kWh)` : "");
    } else if (quelle === "awattar_sunny") {
      // Der Wert der gewählten Vertragsvariante, falls geholt.
      const sunnyWert = this._sunnyStatus?.[d.awattar_sunny_vertrag === "alt" ? "alt" : "neu"];
      basis = sunnyWert && sunnyWert.preis != null
        ? `aWATTar SUNNY — ${fmtDe(sunnyWert.preis * 100, 3)} ct/kWh${d.awattar_sunny_vertrag === "alt" ? " (Altvertrag)" : ""}`
        : "aWATTar SUNNY (noch nicht geholt)";
    } else if (quelle === "energie_ag" || quelle === "energie_ag_estimate") {
      // Der Wert der gewählten Preisvariante, bei der Hochrechnung deren
      // Wert — genau das, womit der Fahrplan rechnet.
      const eagVar = d.energie_ag_variante === "loyal_float" ? "loyal_float" : "float";
      const eagQuelle = quelle === "energie_ag_estimate";
      const eagHoch = this._energieAgStatus?.schaetzung?.[eagVar];
      const eagWert = eagQuelle && eagHoch != null ? eagHoch : this._energieAgStatus?.[eagVar]?.preis;
      basis = eagWert != null
        ? `Energie AG ${eagVar === "loyal_float" ? "Loyal Float" : "Float"} — ${fmtDe(eagWert * 100, 3)} ct/kWh${eagQuelle ? " (laufender Monat, hochgerechnet)" : ""}`
        : "Energie AG Team Sonne Float (noch nicht geholt)";
    } else {
      basis = preis(d.schedule_feedin_price, 0.082);
    }
    zeile("einspeisung", "Standardvergütung", basis);
    if (quelle === "manual" && Number(d.schedule_feedin_price_night ?? 0) > 0) {
      zeile("einspeisung", "Standardvergütung Nacht",
        `${preis(d.schedule_feedin_price_night, 0)} (${d.schedule_night_start || "20:00"}–${d.schedule_night_end || "06:00"})`);
    }

    zeile("bezug", "Arbeitspreis", preis(d.schedule_energy_price, 0.20));
    const satz = netzsaetze(d, netze);
    if (satz) {
      const bereichName = satz.manuell
        ? "von Hand"
        : (NETZBEREICHE.find(([k]) => k === d.schedule_netzbereich)?.[1] || "");
      zeile("bezug", "Netzgebühr", `${preis(satz.ap, 0)} (${bereichName})`);
    }
    zeile("bezug", "Bezugspreis", preis(bezugspreisSumme(d, netze), 0.26));
    if (d.schedule_snap_enabled) {
      const snap = bezugspreisFenster(d, netze, "snap");
      if (snap != null) zeile("bezug", "Bezugspreis Sommer mittags", `${preis(snap, 0)} (Apr–Sep, 10:00–16:00)`);
      const winap = bezugspreisFenster(d, netze, "winap");
      if (winap != null) zeile("bezug", "Bezugspreis Winter nachts", `${preis(winap, 0)} (${WINAP_FENSTER})`);
    }

    const quote = (d.eeg_demand_source || "peakshare") === "quote";
    zeile("gemeinschaft", "Energiegemeinschaft", d.enable_peakshare !== false
      ? `${d.peakshare_community || "BEG"} — ${quote ? "feste Abnahmequote"
          : d.eeg_demand_source === "energy_agent" ? "energy-agent-Prognose"
          : d.eeg_demand_source === "openadr" ? "OpenADR" : "PeakShare-Prognose"}`
      : "Aus");
    for (const [sfx, name] of [["", d.peakshare_community], ["_2", d.peakshare_community_2]]) {
      if (!name || !(Number(d[`peakshare_share_pct${sfx}`] ?? 0) > 0)) continue;
      zeile("gemeinschaft", `Anteil ${name}`,
        `${fmtDe(Number(d[`peakshare_share_pct${sfx}`]), 0)} % zu ${preis(d[`peakshare_price${sfx}`], 0.102)}`
        + (Number(d[`peakshare_weight${sfx}`] ?? 0) > 0
          ? ` + ${fmtDe(Number(d[`peakshare_weight${sfx}`]) * 100, 1)} ct Gewichtung`
          : "")
        + (quote
          ? `, Abnahmequote ${fmtDe(Number(d[`peakshare_quote_pct${sfx}`] ?? 0), 0)} %`
            + (Number(d[`peakshare_quote_night_pct${sfx}`] ?? 0) > 0
              ? ` / nachts ${fmtDe(Number(d[`peakshare_quote_night_pct${sfx}`]), 0)} %` : "")
          : ""));
    }
    return zeilen;
  }

  /* Einstellungs-Screen */

  _renderSettings() {
    const d = this._settingsData;
    const isExpert = d.expert_mode;

    // Sechs Tabs (Verbraucher nur im Expertenmodus): „Tarife", „Anlage" und
    // „Prognose" entsprechen den Parameter-Schritten des Wizards (gleiche
    // Feld-Renderer), „System" trägt
    // alles Übrige. Aus Vorversionen gemerkte Tab-Namen werden auf die neuen
    // abgebildet, statt stumm auf den ersten Tab zu springen.
    const TAB_ALIAS = {
      fahrplan: "tarife", gemeinschaft: "tarife",
      // Telemetrie-Karte und Sensor-Übersicht wohnen im System-Tab —
      // wer zuletzt dort war, soll dort wieder landen.
      telemetry: "system", wechselrichter: "system",
      batterie: "anlage", einspeisegrenze: "anlage",
      advanced: "system",
      // Heizstab und Wallbox teilen sich seit 2.1.18 den Tab „Verbraucher".
      heizstab: "verbraucher",
    };
    let activeTab = TAB_ALIAS[this._settingsTab] || this._settingsTab || "tarife";
    // Den Expertenmodus abzuschalten, während man im Verbraucher-Tab steht,
    // ließe sonst einen Inhalt ohne Reiter stehen.
    if ((activeTab === "verbraucher" || activeTab === "wallbox") && !isExpert) activeTab = "tarife";
    const netzladenReiter = netzladenSichtbar(d, "settings_");
    if (activeTab === "netzladen" && !netzladenReiter) activeTab = "tarife";

    const tabBar = `
      <div class="settings-tabs" role="tablist">
        <button class="settings-tab ${activeTab === "tarife" ? "active" : ""}" data-action="set-settings-tab" data-tab="tarife" role="tab">
          <ha-icon icon="mdi:cash-multiple" style="--mdc-icon-size:18px"></ha-icon>
          <span>Tarife</span>
        </button>
        <button class="settings-tab ${activeTab === "anlage" ? "active" : ""}" data-action="set-settings-tab" data-tab="anlage" role="tab">
          <ha-icon icon="mdi:battery-charging-medium" style="--mdc-icon-size:18px"></ha-icon>
          <span>Anlage</span>
        </button>
        <button class="settings-tab ${activeTab === "prognose" ? "active" : ""}" data-action="set-settings-tab" data-tab="prognose" role="tab">
          <ha-icon icon="mdi:weather-partly-cloudy" style="--mdc-icon-size:18px"></ha-icon>
          <span>Prognose</span>
        </button>
        ${isExpert ? `
        <button class="settings-tab ${activeTab === "verbraucher" ? "active" : ""}" data-action="set-settings-tab" data-tab="verbraucher" role="tab">
          <ha-icon icon="mdi:power-plug-outline" style="--mdc-icon-size:18px"></ha-icon>
          <span>Verbrau&shy;cher</span>
        </button>
        <button class="settings-tab ${activeTab === "wallbox" ? "active" : ""}" data-action="set-settings-tab" data-tab="wallbox" role="tab">
          <ha-icon icon="mdi:ev-station" style="--mdc-icon-size:18px"></ha-icon>
          <span>Wallbox</span><sup class="tab-beta">Beta</sup>
        </button>` : ""}
        <button class="settings-tab ${activeTab === "spitzenkappung" ? "active" : ""}" data-action="set-settings-tab" data-tab="spitzenkappung" role="tab">
          <ha-icon icon="mdi:transmission-tower-import" style="--mdc-icon-size:18px"></ha-icon>
          <span>Spitzen&shy;kappung</span><sup class="tab-beta">Beta</sup>
        </button>
        ${netzladenReiter ? `
        <button class="settings-tab ${activeTab === "netzladen" ? "active" : ""}" data-action="set-settings-tab" data-tab="netzladen" role="tab">
          <ha-icon icon="mdi:transmission-tower-export" style="--mdc-icon-size:18px"></ha-icon>
          <span>Netzladen</span><sup class="tab-beta">Beta</sup>
        </button>` : ""}
        <button class="settings-tab ${activeTab === "system" ? "active" : ""}" data-action="set-settings-tab" data-tab="system" role="tab">
          <ha-icon icon="mdi:tune" style="--mdc-icon-size:18px"></ha-icon>
          <span>System</span>
        </button>
      </div>`;

    // --- Tab: Tarife & Gemeinschaft (== Wizard-Schritt) ---
    const tarifeTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Einspeisung</h3>
        <div class="help-text" style="margin-bottom:16px">
          Die Optimierung rechnet laufend den wirtschaftlich besten Lade- und
          Entladeplan. Diese Preise sind ihre Grundlage.
          ${anleitungLink("tarife", "Tarife & Gemeinschaft")}
        </div>
        ${this._controlHint(d.inverter_type)}
        ${this._verguetungFields(d, "settings_")}
      </div>
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Bezug</h3>
        ${this._kostenFields(d, "settings_")}
      </div>
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Energiegemeinschaft</h3>
        ${this._gemeinschaftFields(d, "settings_")}
      </div>`;

    // --- Tab: Anlage & Batterie (== Wizard-Schritt) ---
    const anlageTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Anlage</h3>
        ${this._anlageFields(d, "settings_")}
      </div>
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Batterie</h3>
        <div class="help-text" style="margin-bottom:16px">${anleitungLink("anlage_batterie", "Anlage & Batterie")}</div>
        ${this._batterieOptFields(d, "settings_")}
      </div>`;

    // --- Tab: Verbraucher (nur Expertenmodus, nicht im Assistenten) ---
    // Heizstab und Wallbox sind Zubehör, keine Voraussetzung für den
    // Fahrplan — sie teilen sich einen Tab, damit „Anlage" für alle
    // anderen schlank bleibt.
    const verbraucherTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Heizstab${BETA_BADGE}</h3>
        ${this._heizstabFields(d, "settings_")}
      </div>
</div>`;

    // --- Tab: Wallbox (nur Expertenmodus) ---
    // Seit 2.1.105 ein eigener Reiter: mit „Auto als Batterie" ist die
    // Wallbox mehr als ein Verbraucher, und die Regler brauchen Platz.
    const wallboxTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Wallbox${BETA_BADGE}</h3>
        <div class="help-text" style="margin-bottom:16px">
          Zeigt das angesteckte Fahrzeug an und lädt es auf Wunsch als zweite
          Batterie. ${anleitungLink("wallbox", "Wallbox")}
        </div>
        ${this._wallboxFields(d, "settings_")}
      </div>
      ${this._autoTestbetriebKarte()}`;

    // --- Tab: Spitzenkappung ---
    const spitzenkappungTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Spitzenkappung</h3>
        <div class="help-text" style="margin-bottom:12px">${anleitungLink("spitzenkappung", "Spitzenkappung")}</div>
        ${this._spitzenkappungFields(d, "settings_")}
      </div>`;

    // --- Tab: Netzladen (Beta, Expertenmodus, NETZLADEN_TREIBER) ---
    const netzladenTab = netzladenReiter ? `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Batterie aus dem Netz laden</h3>
        <div class="help-text" style="margin-bottom:12px">Wirkt nur, wenn der Wechselrichter aus dem Netz laden kann — SolaX Gen6 etwa nicht, dort bleibt der Schalter ohne Wirkung. ${anleitungLink("netzladen", "Batterie aus dem Netz laden")}</div>
        ${this._netzladenFeld(d, "settings_")}
      </div>` : "";

    // --- Tab: Prognose (== Wizard-Schritt PV-Prognose) ---
    // Steuernde Quelle mit ihren Sensoren, Prognosevergleich und — wenn die
    // eigene Berechnung steuert oder mitläuft — die Flächen der Anlage.
    const prognoseTab = `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">PV-Prognose</h3>
        ${this._prognoseQuelleFelder(d)}
      </div>
      ${d.forecast_source === "eigen" || d.pv_prognose_vergleich ? `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">${d.forecast_source === "eigen" ? "PV-Prognose (eigene Berechnung)" : "Eigene Berechnung (Vergleichsquelle)"}</h3>
        <div class="help-text" style="margin-bottom:16px">
          Wetter von Open-Meteo, Anlage von hier. Geänderte Flächen gelten
          nach dem Speichern; „Prognose berechnen" zeigt vorher, was sie ergeben.
        </div>
        ${this._pvPrognoseFelder(d, "settings_")}
      </div>` : ""}`;

    // --- Tab: System ---
    // Reihenfolge auf Nutzerwunsch: Verbrauchsprofil (Experte) ganz oben,
    // Tagesbilanz vor dem Archiv, der Expertenmodus-Schalter ganz unten.
    const systemTab = `
      ${isExpert ? `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 16px">Verbrauchsprofil</h3>
        <div class="field-group">
          <label>Rückblick (Wochen)</label>
          <input type="number" data-field="settings_lookback_weeks"
                 value="${d.lookback_weeks || 4}" min="1" max="52">
          <div class="help-text">Wie weit zurück der Verbrauch gemittelt wird. Gemittelt wird über zwei Gruppen — Werktage (Mo–Fr) und Wochenende samt Feiertagen —, nicht über einzelne Wochentage: Vier Wochen ergeben so rund 20 Vergleichswerte je Werktagsstunde, und ein einzelner Ausreißer wie eine E-Auto-Ladung fällt kaum mehr auf. Der höchste Wert je Stunde wird zusätzlich verworfen.</div>
        </div>
      </div>` : ""}
      ${this._diagnoseKarte()}
      ${this._ansichtKarte()}
      ${this._sensorUebersichtKarte(d)}
      ${this._renderTelemetrySection()}
      ${isExpert ? this._bilanzKarte() : ""}
      ${this._viertelstundenKarte(d)}
      ${this._archivKarte()}
      <div class="card" style="margin-bottom:16px">
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer">
          <input type="checkbox" data-field="settings_expert_mode" ${isExpert ? "checked" : ""}>
          <div>
            <div style="font-weight:500">Expertenmodus</div>
            <div class="help-text" style="margin-top:4px">Zeigt zusätzliche Optionen und Diagnose-Details — hier und in den anderen Tabs</div>
          </div>
        </label>
      </div>
      `;

    let tabContent;
    switch (activeTab) {
      case "anlage":  tabContent = anlageTab; break;
      case "prognose": tabContent = prognoseTab; break;
      case "verbraucher": tabContent = verbraucherTab; break;
      case "wallbox": tabContent = wallboxTab; break;
      case "spitzenkappung": tabContent = spitzenkappungTab; break;
      case "netzladen": tabContent = netzladenTab; break;
      case "system":  tabContent = systemTab; break;
      case "tarife":
      default:        tabContent = tarifeTab; break;
    }

    const luecken = this._settingsFehler || [];
    const fehlerHinweis = luecken.length
      ? `<div class="help-text" style="margin-bottom:12px;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px">
           <ha-icon icon="mdi:alert-outline" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon>
           Nicht gespeichert \u2014 bitte pr\u00fcfen: ${luecken.map(f => this._escapeHtml(f)).join(", ")}.
         </div>`
      : "";

    return `
      <div class="settings-wrap">
        ${tabBar}
        <div class="help-text" style="margin:-4px 0 12px;text-align:right">${anleitungLink("einstellungen", "Einstellungen & Expertenmodus")}</div>
        ${tabContent}
        ${fehlerHinweis}
        <button class="btn-primary" data-action="save-settings" style="width:100%;padding:12px">Speichern</button>
      </div>`;
  }

  // Sensor-Übersicht im System-Tab: nur Anzeige. Sensor-Zuordnungen werden
  // bewusst nicht in den Einstellungen geändert — sie ändern sich praktisch
  // nie, und der Wizard bringt Auto-Erkennung und Verbindungstests mit. Der
  // Knopf startet ihn mit allen bestehenden Werten vorbefüllt.
  _sensorUebersichtKarte(d) {
    const row = (label, value) => value
      ? `<div class="summary-row"><span class="label">${label}</span><span class="value">${this._escapeHtml(String(value))}</span></div>`
      : "";
    const paar = (a, b) => (a && b ? `${a} − ${b}` : "");
    const modbusHost =
      d.inverter_type === "fronius_gen24" ? (d.fronius_modbus_host ? `${d.fronius_modbus_host}:${d.fronius_modbus_port || 502}` : "")
      : d.inverter_type === "kostal_plenticore" ? (d.kostal_modbus_host ? `${d.kostal_modbus_host}:${d.kostal_modbus_port || 1502}` : "")
      : d.inverter_type === "sma_smart_energy" ? (d.sma_modbus_host ? `${d.sma_modbus_host}:${d.sma_modbus_port || 502}` : "")
      : "";
    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 8px">Anlage und Sensoren</h3>
        <div class="help-text" style="margin-bottom:12px">
          Einmalig im Einrichtungsassistenten zugeordnet. Zum Ändern den
          Assistenten erneut durchlaufen — alle Felder sind vorbefüllt.
        </div>
        <div class="summary-section" style="margin-bottom:12px">
          ${row("Wechselrichter", INVERTER_LABELS[d.inverter_type] || d.inverter_type)}
          ${row("Modbus", modbusHost)}
          ${row("PV-Leistung", d.pv_power_sensor)}
          ${row("PV-Leistung 2", d.pv_power_sensor_2)}
          ${row("Batterie-Leistung", paar(d.battery_power_charge_sensor, d.battery_power_discharge_sensor) || d.battery_power_sensor)}
          ${row("Batterie-Leistung 2", d.battery_power_sensor_2)}
          ${row("Netz-Leistung", paar(d.grid_power_export_sensor, d.grid_power_import_sensor) || d.grid_power_sensor)}
          ${row("Batterie-SOC", d.battery_soc_sensor)}
          ${row("Kapazität", d.battery_capacity_sensor
            || (d.battery_capacity_kwh ? `${fmtDe(Number(d.battery_capacity_kwh), 1)} kWh (manuell)` : ""))}
          ${row("Prognose", FORECAST_LABELS[d.forecast_source] || "Solcast Solar")}
          ${d.forecast_source === "eigen"
            ? row("PV-Flächen", (d.pv_flaechen || []).map((f, i) =>
                `${f.name || `Fläche ${i + 1}`} ${fmtDe(Number(f.kwp) || 0, 2)} kWp / ${fmtDe(Number(f.neigung) || 0, 0)}° / ${himmelsrichtung(f.azimut)}`
              ).join(", "))
            : row("Prognose heute (Rest)", d.forecast_remaining_entity)
              + row("Prognose morgen", d.forecast_tomorrow_entity)}
        </div>
        <button class="btn-secondary" data-action="restart-wizard" style="width:100%;display:flex;align-items:center;justify-content:center;gap:8px;padding:12px">
          <ha-icon icon="mdi:refresh" style="--mdc-icon-size:20px"></ha-icon> Einrichtung erneut durchlaufen
        </button>
      </div>`;
  }

  /* ── EEG-Statistik (Telemetrie-Opt-In) ───── */

  _renderTelemetrySection() {
    const s = this._telemetryStatus || { configured: false, enabled: false, registered: false };
    const enabled = !!s.enabled;
    const registered = !!s.registered;
    const notConfigured = !s.configured;
    const hasIdentity = !!(s.installation_id || s.installation_id_prefix);
    const fullId = s.installation_id || s.installation_id_prefix || "";
    // GUID auf die ersten drei Abschnitte kürzen (z.B. "8fcb4c46-ab80-4b2b…").
    const idParts = fullId.split("-");
    const shortId = idParts.length >= 3 ? `${idParts.slice(0, 3).join("-")}…` : fullId;

    let statusText;
    if (notConfigured) {
      statusText = "Backend-URL noch nicht eingerichtet (DEV-Build)";
    } else if (registered && s.registered_at) {
      const d = new Date(s.registered_at);
      const dStr = isNaN(d.getTime()) ? s.registered_at : d.toLocaleDateString("de-DE");
      statusText = `Registriert als anonyme Anlage <code title="${this._escapeHtml(fullId)}">${this._escapeHtml(shortId)}</code> seit ${this._escapeHtml(dStr)}`;
    } else if (hasIdentity && !enabled) {
      statusText = "Pausiert — Identität bleibt gespeichert";
    } else if (enabled && !registered) {
      statusText = "Registrierung läuft …";
    } else {
      statusText = "Nicht registriert";
    }

    const errorRow = this._telemetryError
      ? `<div class="help-text" style="color:var(--error-color,#d33);margin-bottom:12px">${this._escapeHtml(this._telemetryError)}</div>`
      : "";

    const showDeleteBtn = registered || hasIdentity;
    const deleteBtn = showDeleteBtn
      ? `<button class="btn-secondary"
                 data-action="forget-telemetry"
                 ${this._telemetryBusy ? "disabled" : ""}
                 style="background:var(--error-color,#d33);color:#fff;border:0;width:100%;padding:12px;border-radius:8px;cursor:pointer;display:flex;align-items:center;justify-content:center;gap:8px">
           <ha-icon icon="mdi:delete-forever"></ha-icon>Daten löschen
         </button>`
      : "";

    return `
      <div class="card" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 8px">EEG-Statistik</h3>
        <div class="help-text" style="margin-bottom:12px">
          Hilf Deiner EEG: deine Anlage sendet anonymisierte Diagnose- und
          Wirksamkeits-Daten an die EEG. Keine personenbezogenen Daten, keine
          IP-Adressen. Du kannst jederzeit aussteigen und die übermittelten
          Daten auch löschen.
        </div>
        <label style="display:flex;align-items:center;gap:12px;cursor:pointer;margin-bottom:12px">
          <input type="checkbox"
                 data-action="toggle-telemetry"
                 ${enabled ? "checked" : ""}
                 ${notConfigured || this._telemetryBusy ? "disabled" : ""}>
          <div>
            <div style="font-weight:500">EEG-Statistik aktivieren</div>
          </div>
        </label>
        <div class="help-text" style="margin-bottom:12px;word-break:break-all">${statusText}</div>
        <details style="margin-bottom:12px">
          <summary style="cursor:pointer;font-size:13px;color:var(--secondary-text-color);user-select:none">
            Datenschutz-Details (was wird gesendet?)
          </summary>
          <div class="help-text" style="margin-top:10px;line-height:1.5">
            <strong>Übermittelt:</strong>
            <ul style="margin:6px 0 10px 18px;padding:0">
              <li><strong>Profil</strong> (bei Setup, Restart, Settings-Change): App-/HA-Version, Wechselrichter-Typ, Batterie-Kapazität, PV-Peak, Prognose-Quelle, Land, Name der EEG-Community und Bedarfsquelle (sofern eine Gemeinschaft aktiv ist; keine OpenADR-Adresse, kein API-Schlüssel), Whitelist-Settings (numerische/kategorische Werte, keine Entity-IDs)</li>
              <li><strong>Failure</strong> (bei Auftreten): Kategorie, Schweregrad, gehashte Fehlermeldung, technischer Kontext (z. B. Wechselrichter-Typ, Grund)</li>
              <li><strong>Momentaufnahme</strong> (alle 30 Minuten): Ladestand, PV-, Haus-, Netz- und Batterieleistung, Modus, was die Steuerung gerade tut, Mindest-Ladestand des Fahrplans</li>
              <li><strong>Bilanztag</strong> (einmal täglich; nach dem Update einmalig das Archiv bis 400 Tage): die Energiemengen der Einspeise-Karte — eingespeist, davon aus der Batterie und an die Gemeinschaft, PV, Netzbezug, Haus- und Heizstabverbrauch, Eigenverbrauch, Anteil im Modus Ein, ob die Batterie wie im Standardbetrieb lief, ob der Gemeinschaftsanteil aus einer Abnahmequote stammt (fest eingestellt oder per OpenADR), die höchste Viertelstunde Netzbezug mit Uhrzeit, dieselben Mengen im simulierten Standardbetrieb. Keine Geldbeträge</li>
              <li><strong>Prognosetag</strong> (einmal täglich, nur mit Prognosevergleich oder eigener Prognose; nach dem Update einmalig das Archiv bis 400 Tage): gemessene PV-Erzeugung und die Morgenprognosen der Fremdquelle (mit ihrem Namen, z. B. Solcast) und der eigenen Berechnung (mit und ohne Kalibrierung), als Tagessumme mit mittlerer Abweichung und in Halbstunden, dazu wann die Prognosen festgehalten wurden und ob der Tag vollständig gemessen bzw. erst spät festgehalten ist</li>
                <li><strong>Tagesbilanz</strong> (einmal täglich): PV-Erzeugung, Verbrauch und Einspeisung des Vortags, höchste Leistung, Ladestand am Anfang und Ende, PV- und Verbrauchsprognose für denselben Tag aus dem Fahrplan des Vorabends und dem von zwei Tagen davor</li>
                <li><strong>Diagnoselauf</strong> (nur nach einer von Hand gestarteten Diagnose der Ansteuerung): gesendete Befehle und die Antwort des Wechselrichters, zurückgelesene Stellwerte (ohne Entity-IDs), die Messreihe je Schritt (Ladestand, PV-, Batterie-, Netz- und Hausleistung) und das Ergebnis je Bereich</li>
            </ul>
            <strong>Nicht übermittelt:</strong>
            <ul style="margin:6px 0 10px 18px;padding:0">
              <li>Keine Entity-IDs / Sensor-Namen</li>
              <li>Keine IP-Adressen (serverseitig nicht persistiert)</li>
              <li>Kein Anlagenname, keine Adresse, keine Geokoordinaten</li>
              <li>Keine EEG-Mitgliedsdaten, keine personenbezogenen Daten</li>
            </ul>
            <strong>Identifikation:</strong> einmalig erzeugte UUIDv4 + API-Key, lokal gespeichert. Beim Löschen werden alle Daten serverseitig kaskadiert entfernt und die UUID lokal verworfen.
          </div>
        </details>
        ${errorRow}
        ${deleteBtn}
      </div>
    `;
  }

  async _handleTelemetryToggle(checked) {
    if (this._telemetryBusy) return;
    this._telemetryBusy = true;
    this._telemetryError = null;
    this._render();
    try {
      const cmd = checked ? "eeg_optimizer/telemetry_enable" : "eeg_optimizer/telemetry_disable";
      const res = await this._hass.callWS({ type: cmd });
      if (!res || res.success === false) {
        const errKey = res && res.error ? `: ${res.error}` : "";
        this._telemetryError = `Aktivieren fehlgeschlagen${errKey}`;
      }
    } catch (err) {
      this._telemetryError = `Aktivieren fehlgeschlagen: ${err && err.message ? err.message : err}`;
    } finally {
      // Status nach jedem Toggle frisch holen — Quelle der Wahrheit ist das Backend.
      try {
        this._telemetryStatus = await this._hass.callWS({ type: "eeg_optimizer/telemetry_get_status" });
      } catch (_) { /* ignore */ }
      this._telemetryBusy = false;
      this._render();
    }
  }

  async _handleTelemetryForget() {
    if (this._telemetryBusy) return;
    const ok = window.confirm(
      "Wirklich alle Daten löschen?\n\n" +
      "Alle gesendeten Telemetriedaten werden vom Server entfernt und die lokale " +
      "Anmeldung wird gelöscht. Diese Aktion kann nicht rückgängig gemacht werden."
    );
    if (!ok) return;
    this._telemetryBusy = true;
    this._telemetryError = null;
    this._render();
    try {
      const res = await this._hass.callWS({ type: "eeg_optimizer/telemetry_forget" });
      if (res && res.backend_deleted === false) {
        this._telemetryError = "Backend-Aufruf fehlgeschlagen — lokale Daten wurden trotzdem gelöscht.";
      }
    } catch (err) {
      this._telemetryError = "Backend-Aufruf fehlgeschlagen — lokale Daten wurden trotzdem gelöscht.";
    } finally {
      try {
        this._telemetryStatus = await this._hass.callWS({ type: "eeg_optimizer/telemetry_get_status" });
      } catch (_) { /* ignore */ }
      this._telemetryBusy = false;
      this._render();
    }
  }

  /* ── Info modal overlay ─────────────────────────── */

  _openGuideDialog(key) {
    const meta = DIALOG_CONTENT[key];
    if (!meta) {
      this._showDialog = null;
      this._render();
      return;
    }
    this._showDialog = { key };
    this._render();
    if (this._guideCache[key]) return;
    fetch(`/eeg_optimizer_panel/guide/${meta.file}`)
      .then((r) => (r.ok ? r.text() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((html) => {
        this._guideCache[key] = html;
        if (this._showDialog?.key === key) this._render();
      })
      .catch(() => {
        // Nicht cachen — erneutes Öffnen versucht den Download noch einmal
        if (this._showDialog?.key === key) {
          this._showDialog.error = true;
          this._render();
        }
      });
  }

  /* ── Befristeter Eingriff: Pause ────────────────────────────────── */

  // Ablaufzeit lesbar machen — aus "bis" gerechnet, nicht aus dem
  // Backend-Wert, damit der Banner zwischen zwei Abfragen nicht steht.
  _overrideRestText(ovr) {
    if (!ovr || !ovr.bis) return "";
    const bis = new Date(ovr.bis);
    const restMin = Math.max(0, Math.round((bis - Date.now()) / 60000));
    const uhr = bis.toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" });
    const h = Math.floor(restMin / 60), m = restMin % 60;
    const rest = h > 0 ? `${h} h ${m} min` : `${m} min`;
    const heute = new Date().toDateString() === bis.toDateString();
    return `bis ${heute ? "" : bis.toLocaleDateString("de-DE", { weekday: "short" }) + " "}${uhr} Uhr (noch ${rest})`;
  }

  // Kapazität für die kWh-Angabe neben Prozentwerten — aus dem Sensor,
  // sonst aus der Konfiguration; ohne beides null.
  _batterieKapKwh() {
    return this._readFloat(this._config?.battery_capacity_sensor)
      ?? (parseFloat(this._config?.battery_capacity_kwh) || null);
  }

  _renderOverrideButtons() {
    if (!this._config?.setup_complete) return "";
    const aktiv = !!this._override;
    return `
      <div class="override-btns">
        <button class="override-btn${aktiv ? " active" : ""}"
                data-action="override-open" title="Steuerung aussetzen — für eine Dauer oder bis die Batterie einen Ladestand erreicht hat">
          <ha-icon icon="mdi:pause-circle-outline" style="--mdc-icon-size:16px"></ha-icon><span>Pause</span>
        </button>
      </div>`;
  }

  _renderOverrideBanner() {
    const ovr = this._override;
    if (!ovr) return "";
    const farbe = "#ff9800";
    let text;
    if (ovr.bis_soc_pct != null) {
      const socNow = this._readFloat(this._config?.battery_soc_sensor);
      const kap = this._batterieKapKwh();
      const ziel = Math.round(ovr.bis_soc_pct);
      const kwh = kap ? ` (≈ ${fmtDe(kap * ziel / 100, 1)} kWh)` : "";
      const jetzt = socNow != null ? `, aktuell ${Math.round(socNow)} %` : "";
      text = `Pause bis Ladestand ${ziel} %${kwh}${jetzt} — der Wechselrichter läuft in seiner Automatik, danach übernimmt der Fahrplan wieder.`;
    } else {
      text = `Pause ${this._overrideRestText(ovr)} — der Wechselrichter läuft in seiner Automatik, danach übernimmt der Fahrplan wieder.`;
    }
    return `
      <div style="display:flex;align-items:center;gap:8px;background:color-mix(in srgb, ${farbe} 12%, transparent);border-left:3px solid ${farbe};border-radius:6px;padding:8px 12px;margin-bottom:12px;font-size:13px;color:var(--primary-text-color)">
        <ha-icon icon="mdi:pause-circle" style="--mdc-icon-size:18px;color:${farbe};flex-shrink:0"></ha-icon>
        <span style="flex:1;min-width:0">${text}</span>
        <button class="override-btn" data-action="override-clear" ${this._overrideBusy ? "disabled" : ""} style="flex-shrink:0">aufheben</button>
      </div>`;
  }

  _renderOverrideDialog() {
    if (!this._overrideDialog) return "";
    const busy = this._overrideBusy;
    const soc = this._overrideModus === "soc";
    const stunden = this._overrideStunden;
    const pct = this._overridePct;
    const socNow = this._readFloat(this._config?.battery_soc_sensor);
    const kapKwh = this._batterieKapKwh();
    const kwhText = (p) => kapKwh ? `≈ ${fmtDe(kapKwh * p / 100, 1)} kWh` : "";
    const preset = (h) => `<button class="override-btn${stunden === h ? " active" : ""}" data-action="override-preset" data-stunden="${h}">${h} h</button>`;
    const modusBtn = (m, label) => `<button class="override-btn${(soc ? "soc" : "dauer") === m ? " active" : ""}" data-action="override-modus" data-modus="${m}" style="flex:1;justify-content:center;padding:9px 10px">${label}</button>`;
    const input = (field, val, min, max, step, unit) => `
      <span style="display:inline-flex;align-items:center;gap:6px">
        <input type="number" inputmode="decimal" data-field="${field}" min="${min}" max="${max}" step="${step}" value="${val}"
               style="width:90px;border-radius:8px;border:1px solid var(--divider-color);padding:9px 10px;background:var(--card-background-color);color:var(--primary-text-color);font-size:15px;text-align:right">
        <span style="color:var(--secondary-text-color)">${unit}</span>
      </span>`;
    // Ziel schon erreicht? Dann würde die Pause im nächsten Takt sofort
    // wieder enden — lieber gleich sagen als einen leeren Klick zulassen.
    const zielErreicht = soc && socNow != null && socNow >= pct;
    const dauerBlock = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:15px">
            <span>Dauer</span>
            ${input("override_stunden", stunden, 0.25, 48, 0.25, "h")}
          </div>
          <div style="display:flex;gap:6px;margin-top:8px;flex-wrap:wrap">${[2, 4, 8, 12, 24].map(preset).join("")}</div>`;
    const socBlock = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;font-size:15px">
            <span>Ladestand${socNow != null ? ` <small style="color:var(--secondary-text-color)">(aktuell ${Math.round(socNow)} %${kapKwh ? `, ${kwhText(socNow)}` : ""})</small>` : ""}</span>
            <span style="display:inline-flex;flex-direction:column;align-items:flex-end;gap:2px">
              ${input("override_pct", pct, 50, 100, 5, "%")}
              ${kapKwh ? `<small style="color:var(--secondary-text-color)">${kwhText(pct)} von ${fmtDe(kapKwh, 1)} kWh</small>` : ""}
            </span>
          </div>
          ${zielErreicht
            ? `<p style="margin:10px 0 0;font-size:13px;color:var(--warning-color,#ff9800)">Die Batterie steht bereits bei ${Math.round(socNow)} % — das Ziel ist schon erreicht.</p>`
            : `<p style="margin:10px 0 0;font-size:12px;color:var(--secondary-text-color)">Endet, sobald der Ladestand erreicht ist — spätestens nach 48 h.</p>`}`;
    return `
      <div class="dialog-overlay">
        <div class="dialog-card" style="max-width:440px">
          <h3 style="margin:0 0 6px;display:flex;align-items:center;gap:8px">
            <ha-icon icon="mdi:pause-circle-outline" style="--mdc-icon-size:22px;color:var(--primary-color,#03a9f4)"></ha-icon>
            Pause
          </h3>
          <p style="color:var(--secondary-text-color);font-size:13px;margin:0 0 14px;line-height:1.5">Der Fahrplan setzt aus, der Wechselrichter läuft in seiner eigenen Eigenverbrauchs-Automatik — die Batterie lädt also wie gewohnt aus dem PV-Überschuss. Danach übernimmt der Fahrplan von selbst wieder, auch nach einem Neustart.</p>
          <div style="display:flex;gap:6px;margin-bottom:14px">
            ${modusBtn("dauer", "Für eine Dauer")}
            ${modusBtn("soc", "Bis Ladestand")}
          </div>
          ${soc ? socBlock : dauerBlock}
          <div style="display:flex;gap:12px;margin-top:20px">
            <button class="btn-secondary" data-action="override-close" style="flex:1;padding:12px" ${busy ? "disabled" : ""}>Abbrechen</button>
            <button class="btn-primary" data-action="override-set" style="flex:1;padding:12px" ${busy || zielErreicht ? "disabled" : ""}>
              ${busy ? "Setze…" : "Pause starten"}
            </button>
          </div>
        </div>
      </div>`;
  }

  _renderDialog() {
    if (!this._showDialog) return "";
    const html = this._guideCache[this._showDialog.key];
    const body = html != null
      ? `<div class="guide-content">${html}</div>`
      : this._showDialog.error
        ? `<p style="color:var(--error-color,#db4437)">Anleitung konnte nicht geladen werden. Bitte Dialog schließen und erneut öffnen.</p>`
        : `<p style="color:var(--secondary-text-color)">Anleitung wird geladen…</p>`;
    return `
      <div class="dialog-overlay">
        <div class="dialog-card">
          ${body}
          <div style="text-align:right;margin-top:16px">
            <button class="btn-primary" data-action="close-dialog">Schließen</button>
          </div>
        </div>
      </div>`;
  }

  _getWeekdayKey(date) {
    return ["so", "mo", "di", "mi", "do", "fr", "sa"][date.getDay()];
  }

  _getWeekdayShort(date) {
    return ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"][date.getDay()];
  }

  _readState(entityId) {
    if (!this._hass || !entityId) return null;
    const s = this._hass.states[entityId];
    if (!s) return null;
    if (s.state === "unavailable" || s.state === "unknown") return null;
    return s;
  }


  _readFloat(entityId) {
    const s = this._readState(entityId);
    if (!s) return null;
    const v = parseFloat(s.state);
    return isNaN(v) ? null : v;
  }

  _renderSteuerungZeilen(decisionState) {
    // Früher eine eigene Karte „Steuerung". Sie stand direkt unter dem Status
    // und sagte in anderen Worten dasselbe — jetzt sind es die Detailzeilen
    // der Statuskarte: der Zustand steht oben, hier steht, was daraus folgt.
    const a = decisionState?.attributes || {};
    if (!a.letzte_aktualisierung) {
      return `<div style="font-size:13px;color:var(--secondary-text-color);margin-top:6px">Steuerung startet\u2026</div>`;
    }

    const zustand = decisionState?.state || "---";
    const gesteuert = a.gesteuert === true;

    // Was am Wechselrichter steht. Der Batterie-Sollwert liegt über der
    // Einspeisung im Zustand oben: er enthält die Hauslast (Plan + Haus − PV).
    const gesetzt = [];
    if (a.aktiv === "discharge" && a.entladeleistung_kw != null) {
      gesetzt.push(`Batterie-Sollwert <strong>${fmtDe(a.entladeleistung_kw, 2)} kW</strong>`);
      if (a.ziel_soc != null) gesetzt.push(`Ziel-Ladestand <strong>${Math.round(a.ziel_soc)} %</strong>`);
    } else if (a.aktiv === "grid_charge" && a.netzladeleistung_kw != null) {
      gesetzt.push(`Netzladung <strong>${fmtDe(a.netzladeleistung_kw, 2)} kW</strong> (PV zuerst, Rest aus dem Netz)`);
      if (a.ziel_soc != null) gesetzt.push(`Ziel-Ladestand <strong>${Math.round(a.ziel_soc)} %</strong>`);
    } else if (a.aktiv === "charge_limit" && a.ladelimit_kw != null) {
      gesetzt.push(Number(a.ladelimit_kw) <= 0.05
        ? "Ladelimit <strong>0 kW</strong> (Laden blockiert)"
        : `Ladelimit <strong>${fmtDe(a.ladelimit_kw, 2)} kW</strong>`);
    } else if (a.plan_aktion === "release") {
      gesetzt.push("kein Eingriff, Eigenverbrauch des Wechselrichters");
    }
    // Heizstab: Sollwert und Wassertemperatur — was die Steuerung vorgibt.
    // Die gemessene Leistung steht in der Statuskarte oben; hier stünde sie
    // aus einem anderen Zeitstand (Snapshot des letzten Steuerungslaufs) und
    // widerspräche der Karte. Weicht sie dauerhaft ab, sagt das eine eigene
    // Warnzeile weiter unten, statt beide Zahlen nebeneinanderzustellen.
    if (a.heizstab_sollwert_kw != null) {
      let hz = Number(a.heizstab_sollwert_kw) > 0.05
        ? `Heizstab <strong>${fmtDe(a.heizstab_sollwert_kw, 2)} kW</strong>`
        : "Heizstab <strong>aus</strong>";
      if (a.heizstab_temperatur_c != null) hz += `, ${fmtDe(a.heizstab_temperatur_c, 0)} °C`;
      gesetzt.push(hz);
    }
    if (a.plan_slot) gesetzt.push(`Slot ${String(a.plan_slot).slice(11, 16)}`);

    // Klartext des letzten Laufs, aber ohne den Zustand zu wiederholen.
    let statusText = a.status ? String(a.status) : "";
    if (statusText === zustand) {
      statusText = "";
    } else if (statusText.startsWith(zustand)) {
      statusText = statusText.slice(zustand.length);
      const trimChars = " -" + String.fromCharCode(0x2014);
      while (statusText && trimChars.indexOf(statusText.charAt(0)) >= 0) {
        statusText = statusText.slice(1);
      }
      // Bleibt nur eine Klammer übrig — „Normalbetrieb (Batterie voll)" ohne
      // „Normalbetrieb" —, ist die Klammer der ganze Inhalt: ohne sie lesen.
      const klammer = statusText.match(/^\((.*)\)$/);
      if (klammer) statusText = klammer[1];
      if (statusText) statusText = statusText.charAt(0).toUpperCase() + statusText.slice(1);
    }
    // Der Grund der Plan-Absicht steht bei einer Freigabe wörtlich schon im
    // Status („Normalbetrieb (Batterie voll)" in beiden) — dann nicht noch
    // einmal. In Grünbach stand „Batterie voll" dreimal untereinander.
    const planGrund = a.plan_grund && !String(a.status || "").includes(String(a.plan_grund))
      ? String(a.plan_grund) : "";

    // Startphase (erste 90 s nach dem Start): es gibt noch nichts zu
    // berichten — nur der Hinweis, sonst nichts. Sollwerte, Gründe und
    // Warnungen wären in diesem Moment Rauschen oder schlicht veraltet.
    if (this._istStartphase(decisionState)) {
      return `<div style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${this._escapeHtml(statusText || String(a.status))}</div>`;
    }

    const warnRow = (icon, color, text) => `
      <div style="display:flex;align-items:center;gap:8px;background:${color}22;border-left:3px solid ${color};border-radius:6px;padding:8px 12px;margin-top:10px;font-size:13px">
        <ha-icon icon="${icon}" style="--mdc-icon-size:18px;color:${color};flex-shrink:0"></ha-icon>
        <span>${text}</span>
      </div>`;

    let warnings = "";
    if (a.failsafe) {
      warnings += warnRow("mdi:shield-alert-outline", "#f44336",
        "Failsafe aktiv \u2014 kein brauchbarer Optimierungsplan, der Wechselrichter l\u00e4uft im Automatikmodus.");
    }
    if (a.notaus_gesperrt) {
      warnings += warnRow("mdi:alert-octagon-outline", "#f44336",
        "Not-Aus: anhaltender Netzbezug w\u00e4hrend der Entladung \u2014 gesperrt bis zum n\u00e4chsten Slot.");
    }
    if ((a.schreibfehler || 0) > 0 && a.letzter_schreibversuch_ok === false) {
      warnings += warnRow("mdi:alert-outline", "#ff9800",
        `Letzter Steuerbefehl fehlgeschlagen (${a.schreibfehler} Schreibfehler seit Start).`);
    }
    // Reserve im Wechselrichter über dem Mindest-Ladestand: Darunter entlädt
    // das Gerät nicht, auch nicht fürs Haus. Beim Fronius steht MinRsvPct
    // nicht im Webinterface — in Graz blieben dort 49 % aus der
    // Vorgängerversion drei Wochen unbemerkt stehen (Oktober 2026).
    if (a.geraete_reserve_pct != null && a.geraete_reserve_einstellung_pct != null) {
      // Klar sagen, WO der Wert steht: am Gerät, nicht hier — die
      // Integration hat ihn nicht gesetzt und setzt ihn auch nicht zurück
      // (Victron 06.11.2026: ESS-Mindest-SOC 20 % gegen 10 % hier, die
      // Meldung las sich wie eine Einstellung der Integration).
      const typ = this._config?.inverter_type;
      const ort = {
        fronius_gen24: "Beim Fronius ist das der Modbus-Wert MinRsvPct, der im Webinterface nicht angezeigt wird; eine ältere Version des Optimizers kann ihn angehoben zurückgelassen haben.",
        victron_ess: "Beim Victron ist das am GX-Gerät „Einstellungen → ESS → Minimum SoC“ (bei „Optimiert mit BatteryLife“ hebt das Gerät die Grenze zusätzlich an).",
        huawei_sun2000: "Beim Huawei ist das der Backup- bzw. Entladeschluss-SOC in der FusionSolar-App.",
      }[typ] || "Er steht in den Einstellungen bzw. der App des Wechselrichters.";
      const geraet = fmtDe(a.geraete_reserve_pct, 0), hier = fmtDe(a.geraete_reserve_einstellung_pct, 0);
      warnings += warnRow("mdi:battery-lock", "#ff9800",
        `<strong>Am Wechselrichter selbst</strong> ist eine Reserve von <strong>${geraet} %</strong> eingestellt, `
        + `hier in der Integration ein Mindest-Ladestand von ${hier} %. Darunter entlädt das Gerät die Batterie nicht, `
        + `auch nicht fürs Haus — der Plan rechnet deshalb mit ${geraet} %. `
        + `Diesen Wert hat nicht die Integration gesetzt, sie ändert ihn auch nicht. ${ort} `
        + `Ist die Reserve gewollt, den Mindest-Ladestand hier ebenfalls auf ${geraet} % stellen; sonst sie am Gerät senken.`);
    }
    if (!gesteuert) {
      warnings += warnRow("mdi:information-outline", "var(--info-color, #2196f3)",
        "Dieser Wechselrichter wird nicht gesteuert \u2014 der Optimierungsplan ist nur Anzeige (Steuerung derzeit nur Fronius, Huawei, Kostal, Sigenergy, SMA, SolaX und Victron).");
    }
    if (a.heizstab_sollwert_kw != null && a.heizstab_verfuegbar === false) {
      warnings += warnRow("mdi:heating-coil", "#ff9800",
        "Heizstab nicht erreichbar \u2014 der Ohmpilot antwortet nicht auf Modbus, es wird nicht geheizt.");
    }
    // Der Ohmpilot kennt keine Zugriffsrechte: Wer zuletzt auf das Register
    // schreibt, gewinnt. Ohne diese Zeile behauptet die Karte „Heizstab aus",
    // waehrend das Geraet heizt \u2014 gesehen an einer Anlage, auf der die
    // Vorgaenger-Integration weiterlief.
    if (a.heizstab_fremdsteuerung) {
      const gemessen = a.heizstab_leistung_kw != null
        ? `${fmtDe(a.heizstab_leistung_kw, 2)} kW gemessen gegen ${fmtDe(a.heizstab_sollwert_kw, 2)} kW vorgegeben \u2014 `
        : "";
      warnings += warnRow("mdi:account-multiple-outline", "var(--error-color, #f44336)",
        `Der Heizstab folgt der Vorgabe nicht (${gemessen}seit Minuten). `
        + "Sehr wahrscheinlich schreibt eine zweite Steuerung auf denselben "
        + "Ohmpilot \u2014 eine alte Automatisierung, eine zweite Integration "
        + "oder die noch nicht geloeste Kopplung zum Gen24. Solange das so "
        + "ist, greift weder die Maximaltemperatur noch der Schutz vor dem "
        + "Verheizen von Batteriestrom.");
    }
    // Die Gegenrichtung: Die Vorgabe steht, Schreibfehler gibt es keine, und
    // trotzdem kommt beim Geraet weniger an. In Gruenbach (14.09.2026) fiel
    // die Ist-Leistung bei unveraendertem Sollwert minutenlang auf 0 und
    // schoss danach ueber den Wert hinaus — 70-mal an einem Vormittag,
    // ohne dass irgendetwas es gemeldet haette.
    else if (a.heizstab_folgt_nicht) {
      const gemessen = a.heizstab_leistung_kw != null
        ? `${fmtDe(a.heizstab_leistung_kw, 2)} kW gemessen gegen ${fmtDe(a.heizstab_sollwert_kw, 2)} kW vorgegeben — `
        : "";
      warnings += warnRow("mdi:heating-coil", "var(--error-color, #f44336)",
        `Der Heizstab heizt weniger als vorgegeben (${gemessen}seit Minuten). `
        + "Die Steuerung schreibt den Sollwert sofort nach, wenn das Geraet "
        + "auf 0 faellt. Haelt es trotzdem an, fuehrt der Ohmpilot die "
        + "Vorgabe nicht aus — zu pruefen sind seine Uebertemperatur"
        + "abschaltung, der Fuehler am Puffer und die Verkabelung des "
        + "Heizstabs. Die geplante Waerme kommt so nicht in den Puffer.");
    }
    if (a.heizstab_komfort_netz) {
      warnings += warnRow("mdi:thermometer-alert", "var(--info-color, #2196f3)",
        "Heizstab unter der Mindesttemperatur \u2014 heizt mit voller Leistung, auch aus dem Netz; solange das dauert, wird nicht ins Netz entladen.");
    } else if (a.heizstab_komfort) {
      warnings += warnRow("mdi:thermometer-alert", "var(--info-color, #2196f3)",
        "Heizstab unter der Mindesttemperatur \u2014 nimmt allen PV-\u00dcberschuss vor der Einspeisung, aber keinen Netz- oder Batteriestrom.");
    }

    const trenner = " " + String.fromCharCode(0x00B7) + " ";
    return `
      ${gesetzt.length ? `<div style="font-size:13px;color:var(--secondary-text-color);margin-top:4px">${gesetzt.join(trenner)}</div>` : ""}
      ${statusText ? `<div style="font-size:12px;color:var(--secondary-text-color);margin-top:4px;opacity:0.85">${this._escapeHtml(statusText)}</div>` : ""}
      ${planGrund ? `<div style="font-size:12px;color:var(--secondary-text-color);margin-top:2px;opacity:0.85">${this._escapeHtml(planGrund)}</div>` : ""}
      ${warnings}`;
  }

  // Startphase des Executors (erste 90 s nach dem Start, nur Modus "Ein"):
  // der Status ist die einzige verlässliche Quelle, ein eigenes Attribut
  // gibt es nicht.
  _istStartphase(decisionState) {
    return String(decisionState?.attributes?.status || "").startsWith("Startphase");
  }

  // Dauer in Klartext — für „Abfahrt in ...". Sekundengenau wäre hier
  // Scheingenauigkeit: Die Angabe kommt aus einer Planung, nicht aus einer
  // Messung.
  _dauerText(sekunden) {
    const s = Number(sekunden);
    if (!Number.isFinite(s) || s <= 0) return null;
    // Erst auf ganze Minuten runden, dann teilen — sonst „8 h 60 min“.
    const ges = Math.round(s / 60);
    const std = Math.floor(ges / 60);
    const min = ges % 60;
    if (std >= 24) return `${Math.round(std / 24)} Tage`;
    if (std > 0) return min > 0 ? `${std} h ${min} min` : `${std} h`;
    return `${Math.max(min, 1)} min`;
  }

  _renderAutoZeile() {
    // Das angesteckte Fahrzeug als Teil der Statuskarte — es gehört zum
    // aktuellen Zustand der Anlage, nicht in eine eigene Karte weiter unten.
    // Quelle sind die Auto-Sensoren: Der Controller schreibt sie mit jedem
    // Lesevorgang fort (alle 15 s), und das Panel hängt an der
    // State-Subscription. Damit ist die Anzeige live, ohne eigenen Abruf.
    // Die Leistung steht nicht hier, sondern wie beim Heizstab bei den
    // Messwerten (Werte-Raster, Energiefluss) — dort aus demselben Zeitstand
    // wie PV, Batterie und Netz. Hier: Ladestand, Ziel, Automatik, Abfahrt.
    if (!this._config?.wallbox_type) return "";

    const box = (klasse, kopfRechts, inhalt = "") => `
      <div class="auto-box${klasse ? ` ${klasse}` : ""}">
        <div class="auto-kopf">
          <ha-icon class="auto-icon" icon="mdi:car-electric"></ha-icon>
          <span class="auto-titel">Auto</span>
          ${kopfRechts}
        </div>${inhalt}
      </div>`;

    const statusState = this._readState(this._entityIds?.auto_status);
    if (!statusState) {
      return box("ruhig", `<span class="auto-zustand">Sensoren fehlen noch — nach dem Einrichten einmal neu starten</span>`);
    }

    const a = statusState.attributes || {};
    const zustand = statusState.state || "";

    // Die Wallbox antwortet nicht: Das ist eine Aussage über die Anlage und
    // gehört genauso in die Statuskarte wie ein Fahrzeug.
    if (zustand === "Ambibox nicht erreichbar" || zustand === "unavailable") {
      return box("warnung", `<span class="auto-zustand">Wallbox nicht erreichbar</span>`,
        a.letzter_fehler ? `<div class="auto-sub">${this._escapeHtml(String(a.letzter_fehler))}</div>` : "");
    }

    const stoerungen = Array.isArray(a.fehler) && a.fehler.length
      ? `<div class="auto-stoerung">${a.fehler.map(f => this._escapeHtml(String(f))).join(", ")}</div>`
      : "";

    if (!a.verbunden) {
      return box("ruhig", `<span class="auto-zustand">Kein Fahrzeug angesteckt</span>`,
        (a.neu_anstecken_noetig ? `<div class="auto-sub vorbei">Stecker ziehen und neu anstecken</div>` : "")
        + stoerungen);
    }

    // Angestecktes Fahrzeug: Ladestand im Kopf, Balken mit Strich am
    // Abfahrtsziel, darunter Energie und Ziel. Mit „Auto als Batterie“ dazu
    // Automatik und Abfahrt; läuft ein Testbetrieb (Einstellungen → Wallbox),
    // ein Hinweis mit „Beenden“.
    const soc = parseFloat(this._readState(this._entityIds?.auto_ladestand)?.state);
    const socBekannt = Number.isFinite(soc);
    const ziel = Number(a.abfahrt_soc_pct);
    const zielBekannt = Number.isFinite(ziel) && ziel > 0;
    const abfahrt = this._dauerText(a.abfahrt_in_s);
    const zielText = zielBekannt ? `Ziel ${fmtDe(ziel, 0)} %${abfahrt ? ` in ${abfahrt}` : ""}` : "";
    const unterzeile = [
      a.energie_kwh != null ? `${fmtDe(a.energie_kwh, 1)} kWh im Akku` : "",
      zielText,
    ].filter(Boolean).join(" · ");
    const balken = socBekannt ? `
        <div class="auto-balken">
          <div class="auto-balken-fuell" style="width:${Math.max(0, Math.min(100, soc))}%"></div>
          ${zielBekannt ? `<div class="auto-balken-ziel" style="left:${Math.max(0, Math.min(100, ziel))}%" title="${this._escapeHtml(zielText)}"></div>` : ""}
        </div>` : "";
    const aktiv = a.richtung === "laden" || a.richtung === "entladen";

    return box(aktiv ? "aktiv" : "",
      `<span class="auto-soc">${socBekannt ? `${fmtDe(soc, 0)} %` : "—"}</span>
          <span class="auto-zustand">${this._escapeHtml(zustand)}</span>`,
      `${balken}${unterzeile ? `<div class="auto-sub">${unterzeile}</div>` : ""}${stoerungen}${this._autoBatterieZeile(a)}${this._autoTestHinweis(a)}`);
  }

  _renderSpitzeZeile() {
    // Bezugsspitze des Monats in der Statuskarte: nur Monat, Wert und —
    // wenn gerade etwas passiert — ein Chip. Alles Weitere steht in der
    // Karte „Bezugsspitze & Spitzenkappung"; ein Tipp springt dorthin (ist
    // sie ausgeblendet, öffnet sich der Sensor). Orange wird der Wert, wenn
    // die Hochrechnung der laufenden Viertelstunde über der Monatsspitze
    // liegt — dann entsteht gerade eine neue.
    const spitzeState = this._readState(this._entityIds?.bezugsspitze_monat);
    if (!spitzeState) return "";
    const vsState = this._readState(this._entityIds?.netzbezug_viertelstunde);
    const a = spitzeState.attributes || {};
    const v = vsState?.attributes || {};
    const spitze = parseFloat(spitzeState.state);
    const spitzeBekannt = Number.isFinite(spitze);
    let monat = "Monat";
    if (a.monat) {
      const [j, m] = String(a.monat).split("-").map(Number);
      if (j && m) monat = new Date(j, m - 1, 1).toLocaleString("de-AT", { month: "long" });
    }
    const hoch = Number(v.laufend_hochrechnung_kw);
    const droht = spitzeBekannt && Number.isFinite(hoch) && hoch > spitze;
    const wertFarbe = droht ? "var(--warning-color,#ff9800)" : "var(--primary-text-color)";

    const kappung = a.kappung;
    const kb = kappung?.batterie;
    const gekappt = (kappung?.abgeschaltet || []).map(x => this._escapeHtml(x.name || x.entity));
    const chip = (text, farbe) => `
        <span style="display:inline-flex;align-items:center;padding:1px 8px;border-radius:10px;font-size:11px;font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0;color:${farbe};border:1px solid ${farbe}">${text}</span>`;
    const chips = [];
    if (kb?.aktiv && kb.deckel_kw != null) {
      chips.push(chip(kb.deckel_kw > 0 ? "Batterie deckt nur Spitzen" : "Batterie hält Reserve", "#ef6c00"));
    }
    if (gekappt.length) chips.push(chip(`${gekappt.join(", ")} aus`, "var(--warning-color,#ff9800)"));
    if (droht && !chips.length) chips.push(chip("neue Spitze droht", "var(--warning-color,#ff9800)"));

    const entity = this._entityIds?.bezugsspitze_monat;
    return `
      <div data-action="zeige-spitze-karte" data-entity="${entity}" title="Details in der Karte „Bezugsspitze &amp; Spitzenkappung“"
           style="display:flex;align-items:center;gap:8px;margin-top:10px;padding:6px 12px;border-radius:6px;cursor:pointer;
                  background:var(--secondary-background-color,#f5f5f5);font-size:13px;min-width:0">
        <ha-icon icon="mdi:transmission-tower-import" style="--mdc-icon-size:18px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
        <span style="white-space:nowrap">Bezugsspitze ${this._escapeHtml(monat)}</span>
        <strong style="color:${wertFarbe};white-space:nowrap">${spitzeBekannt ? `${fmtDe(spitze, 2)} kW` : "—"}</strong>
        <span style="display:flex;gap:6px;flex:1;min-width:0;overflow:hidden">${chips.join("")}</span>
        <ha-icon icon="mdi:chevron-right" style="--mdc-icon-size:18px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
      </div>`;
  }

  // Auto als Batterie (Beta): was die Automatik gerade tut, und die Abfahrt.
  // Die Auswahl der Abfahrt (Schnellwahl, eigene Uhrzeit, „weiß nicht“)
  // steht nur offen, wenn etwas zu tun ist — keine oder eine abgelaufene
  // Abfahrt, eine halb getippte Uhrzeit — oder nach „ändern“. Sonst nähme
  // sie der Statuskarte den Platz für etwas, das einmal am Tag passiert.
  _autoBatterieZeile(a) {
    if (!this._config?.auto_batterie) return "";
    const abfahrt = a.abfahrt ? new Date(a.abfahrt) : null;
    const gueltig = abfahrt && Number.isFinite(abfahrt.getTime());
    // Eine vorbeigegangene Abfahrt zählt im Plan nicht mehr — nicht so tun,
    // als wäre sie noch aktiv.
    const jetzt = Date.now();
    const vorbei = gueltig && abfahrt.getTime() <= jetzt;
    const kommend = gueltig && !vorbei;
    const wert = gueltig
      ? abfahrt.toLocaleString("de-AT", { weekday: "short", hour: "2-digit", minute: "2-digit" })
      : "unbekannt";
    const inDauer = kommend ? this._dauerText((abfahrt.getTime() - jetzt) / 1000) : null;
    const zusatz = !gueltig ? "Plan rechnet ohne Abfahrt"
      : vorbei ? "abgelaufen, bitte neu setzen"
      : [inDauer ? `in ${inDauer}` : "", a.abfahrt_quelle === "box" ? "laut Wallbox" : ""].filter(Boolean).join(" · ");
    const um7 = kommend && abfahrt.getHours() === 7 && abfahrt.getMinutes() === 0
      && abfahrt.getTime() - jetzt <= 24 * 3600 * 1000;
    const eigeneAktiv = kommend && !um7;
    const offen = !kommend || !!this._autoAbfahrtOffen || !!this._autoAbfahrtZeit;
    const busy = this._autoAbfahrtBusy ? "disabled" : "";
    // Nicht voll steuerbar („Nur begrenzbar“): Die Automatik greift nicht
    // ein, sidOS führt — sonst stünde hier der Grund ihres letzten Laufs.
    const automatik = !a.automatik && a.verbunden && a.steuerbar === false
      ? `greift nicht ein — Wallbox meldet „${a.steuermodus || "nicht steuerbar"}“`
      : (a.automatik_grund || "wartet");
    const chip = (w, text, aktiv, icon) => `
          <button class="auto-chip${aktiv ? " aktiv" : ""}" data-action="auto-abfahrt" data-wert="${w}" aria-pressed="${aktiv ? "true" : "false"}" ${busy}>
            ${icon ? `<ha-icon icon="${icon}"></ha-icon>` : ""}${text}
          </button>`;
    return `
      <div class="auto-abschnitt">
        <div class="auto-zeile">
          <span class="auto-label">Automatik</span>
          <span class="auto-zeile-wert">${this._escapeHtml(String(automatik))}</span>
        </div>
        ${this._config?.ambibox_entladen !== true ? "" : `
        <div class="auto-zeile">
          <span class="auto-label">Abfahrt</span>
          <span class="auto-zeile-wert">
            <strong class="auto-abfahrt-wert${vorbei ? " vorbei" : ""}"${vorbei ? " data-abfahrt-vorbei" : ""}>${this._escapeHtml(wert)}</strong>
            ${zusatz ? `<span class="auto-sub${vorbei ? " vorbei" : ""}">${this._escapeHtml(zusatz)}</span>` : ""}
          </span>
          ${kommend ? `<button class="auto-link" data-action="auto-abfahrt-aendern" aria-expanded="${offen ? "true" : "false"}">${offen ? "schließen" : "ändern"}</button>` : ""}
        </div>
        ${offen ? `
        <div class="auto-wahl">
          ${chip("morgen7", `${new Date().getHours() < 7 ? "heute" : "morgen"} 7:00`, um7, "mdi:weather-sunset-up")}
          ${chip("2h", "in 2 h", false, "mdi:timer-outline")}
          <div class="auto-zeit${eigeneAktiv ? " aktiv" : ""}">
            <ha-icon icon="mdi:clock-outline"></ha-icon>
            <input type="time" data-auto-abfahrt-zeit value="${this._escapeHtml(this._autoAbfahrtZeit || "")}" aria-label="Eigene Abfahrtszeit">
            <button data-action="auto-abfahrt" data-wert="zeit" ${busy}>Setzen</button>
          </div>
          ${chip("keine", "weiß nicht", !gueltig, "mdi:help-circle-outline")}
        </div>` : ""}`}
      </div>`;
  }

  // Läuft ein Testbetrieb (Einstellungen → Wallbox), zeigt die Statuskarte
  // nur einen kompakten Hinweis mit „Beenden“ — stoppen soll man ihn auch
  // vom Dashboard aus können.
  _autoTestHinweis(a) {
    if (!this._config?.expert_mode || !a?.manuell_aktiv) return "";
    const admin = this._hass?.user?.is_admin !== false;
    const rest = this._dauerText(a.manuell_restsekunden);
    const richtung = a.manuell_richtung === "entladen" ? "Entladen" : "Laden";
    return `
      <div class="auto-test-hinweis" data-auto-test-hinweis>
        <ha-icon icon="mdi:test-tube"></ha-icon>
        <span style="flex:1;min-width:0">Testbetrieb: ${richtung} mit ${fmtDe(Number(a.manuell_kw) || 0, 1)} kW${rest ? ` · noch ${rest}` : ""}</span>
        ${admin ? `<button class="auto-chip klein" data-action="ambibox-stop" ${this._ambiboxManualBusy ? "disabled" : ""}>
          <ha-icon icon="mdi:stop"></ha-icon>Beenden</button>` : ""}
      </div>`;
  }

  // Einstellungen → Wallbox: der Testbetrieb als eigene Karte.
  _autoTestbetriebKarte() {
    if (!this._config?.expert_mode || !this._config?.wallbox_type) return "";
    const inhalt = this._autoTestbetriebInhalt();
    this._autoTestbetriebStand = this._autoTestbetriebStandVon(inhalt);
    return `
      <div class="card auto-testkarte" style="margin-bottom:16px">
        <h3 class="settings-karte-titel" style="margin:0 0 4px">Testbetrieb</h3>
        <div class="help-text" style="margin-bottom:12px">
          ${this._config?.ambibox_entladen === true
            ? "Das Auto von Hand laden oder zurückspeisen lassen, um die Wallbox zu prüfen."
            : `Das Auto von Hand laden, um die Wallbox zu prüfen. Entladen ist ausgeschaltet (oben, „Entladen erlauben“)${this._settingsData?.ambibox_entladen === true ? " — der Haken wirkt erst nach dem Speichern" : ""}.`}
        </div>
        <div data-auto-testbetrieb>${inhalt}</div>
      </div>`;
  }

  _autoTestbetriebInhalt() {
    const st = this._readState(this._entityIds?.auto_status);
    const a = st?.attributes || {};
    return !st
      ? `<div class="help-text">Die Auto-Sensoren fehlen noch — nach dem Einrichten einmal neu starten.</div>`
      : (!a.verbunden && !a.manuell_aktiv)
        ? `<div class="help-text">Kein Fahrzeug angesteckt — zum Testen ein Auto anstecken.</div>`
        : this._autoHandbetrieb(a);
  }

  // Was sich an der Karte ändern kann, ohne das Formular anzufassen: Mit
  // Formular nur der Teil darunter (Knöpfe, Hinweise, „Letzter Test
  // beendet“) — die Feldwerte stehen ohnehin im DOM und in _ambiboxManual*,
  // ein Vergleich darüber löste bei jedem Tastendruck aus.
  _autoTestbetriebStandVon(inhalt) {
    const i = inhalt.indexOf("<div data-auto-test-rest>");
    return i < 0 ? { form: false, html: inhalt } : { form: true, html: inhalt.slice(i) };
  }

  // Die Einstellungsseite rendert bei hass-Updates nicht neu (sie hielte
  // ungespeicherte Eingaben und den Fokus nicht). Damit Restzeit, Zustand
  // und das Testende (Ziel erreicht, Zeit um, Box-Fehler) trotzdem ohne
  // Reiterwechsel erscheinen, wird nur diese Karte nachgezogen — und läuft
  // das Formular vorher wie nachher, nur der Teil darunter: Felder, Fokus
  // und Cursor bleiben, wie sie sind.
  _autoTestbetriebAktualisieren() {
    const box = this._shadow?.querySelector?.("[data-auto-testbetrieb]");
    if (!box) return false;
    const inhalt = this._autoTestbetriebInhalt();
    const neu = this._autoTestbetriebStandVon(inhalt);
    const alt = this._autoTestbetriebStand;
    if (alt && alt.form === neu.form && alt.html === neu.html) return false;
    const rest = neu.form && alt?.form ? box.querySelector("[data-auto-test-rest]") : null;
    if (rest) {
      // neu.html ist der Rest-Container samt Inhalt — nur der Inhalt hinein.
      rest.innerHTML = neu.html.slice("<div data-auto-test-rest>".length, -"</div>".length);
    } else {
      box.innerHTML = inhalt;
    }
    this._autoTestbetriebStand = neu;
    return true;
  }

  async _autoAbfahrtSetzen(wert) {
    if (!this._hass || this._autoAbfahrtBusy) return;
    const jetzt = new Date();
    let wann = null;
    if (wert === "morgen7") {
      // Das nächste 7:00 — kurz nach Mitternacht ist „heute früh“ gemeint,
      // nicht 30 h voraus (der Plan rechnete das Auto eine Nacht zu lang).
      wann = new Date(jetzt); wann.setHours(7, 0, 0, 0);
      if (wann <= jetzt) wann.setDate(wann.getDate() + 1);
    } else if (wert === "2h") {
      wann = new Date(jetzt.getTime() + 2 * 3600 * 1000);
    } else if (wert === "zeit") {
      // Zustand statt DOM: das Feld kann seit der Eingabe neu gerendert sein.
      const feld = this._shadow?.querySelector("[data-auto-abfahrt-zeit]");
      const [h, m] = String(this._autoAbfahrtZeit || feld?.value || "").split(":").map(Number);
      if (!Number.isFinite(h) || !Number.isFinite(m)) {
        this._showValidationError("Bitte zuerst eine Uhrzeit für die Abfahrt eintragen.");
        return;
      }
      wann = new Date(jetzt); wann.setHours(h, m, 0, 0);
      if (wann <= jetzt) wann.setDate(wann.getDate() + 1);
    }
    this._autoAbfahrtBusy = true;
    this._render();
    try {
      const res = await this._hass.callWS({
        type: "eeg_optimizer/ambibox_abfahrt",
        abfahrt: wann ? wann.toISOString() : null,
      });
      if (res && res.success === false) {
        this._showValidationError(`Abfahrt nicht gesetzt: ${res.error || "Fehlgeschlagen."}`);
      } else {
        // Gesetzt: Auswahl wieder zu, die Abfahrt steht in der Zeile.
        this._autoAbfahrtOffen = false;
        if (wert === "zeit") this._autoAbfahrtZeit = null;
      }
    } catch (e) {
      this._showValidationError(`Abfahrt nicht gesetzt: ${e?.message || e}`);
    } finally {
      this._autoAbfahrtBusy = false;
      this._render();
    }
  }

  // Laden und Entladen von Hand (Testbetrieb). Nur im Expertenmodus: Es ist
  // ein Testweg, kein Alltagsknopf — steht deshalb in den Einstellungen
  // (Reiter Wallbox), nicht in der Statuskarte.
  _autoHandbetrieb(a) {
    if (!this._config?.expert_mode) return "";
    // ambibox_manual ist require_admin — ein Nicht-Admin bekäme nur
    // „Unauthorized“. Ein laufender Test bleibt sichtbar, ohne Knopf.
    const admin = this._hass?.user?.is_admin !== false;
    const laeuft = !!a.manuell_aktiv;
    // Test endet von selbst (Box „Fehler“, Gegenrichtung, Ziel): die alte
    // grüne Startmeldung gilt dann nicht mehr.
    if (this._ambiboxManualWarAktiv && !laeuft && this._ambiboxManualMeldung?.ok) {
      this._ambiboxManualMeldung = null;
    }
    this._ambiboxManualWarAktiv = laeuft;
    const busy = this._ambiboxManualBusy;
    const meldung = this._ambiboxManualMeldung;
    const meldungBox = meldung
      ? `<div style="font-size:12px;margin-top:10px;color:${meldung.ok ? "var(--success-color,#4caf50)" : "var(--error-color,#f44336)"}">
           ${this._escapeHtml(meldung.text)}
         </div>`
      : "";

    if (laeuft) {
      const rest = this._dauerText(a.manuell_restsekunden);
      const richtung = a.manuell_richtung === "entladen" ? "Entladen" : "Laden";
      return `
        <div class="auto-test-laeuft">
          <ha-icon icon="mdi:test-tube"></ha-icon>
          <div style="flex:1;min-width:0">
            <strong>Handbetrieb läuft:</strong> ${richtung} mit ${fmtDe(Number(a.manuell_kw) || 0, 1)} kW${a.manuell_bis_soc_pct != null ? ` bis ${fmtDe(Number(a.manuell_bis_soc_pct), 0)} %` : ""}${rest ? `, endet ${a.manuell_bis_soc_pct != null ? "spätestens " : ""}in ${rest}` : ""}
            ${a.manuell_sollwert_w != null ? `<span style="color:var(--secondary-text-color)"> (Sollwert ${a.manuell_sollwert_w} W)</span>` : ""}
          </div>
          ${admin ? `<button class="auto-chip" data-action="ambibox-stop" ${busy ? "disabled" : ""}>
            <ha-icon icon="mdi:stop"></ha-icon>Stoppen
          </button>` : ""}
        </div>
        ${a.manuell_soc_fehlt ? `<div style="font-size:12px;color:var(--warning-color,#ff9800);margin-top:8px">Ladestand des Autos nicht lesbar — das Ziel ist nicht prüfbar, der Test endet spätestens nach 60 min.</div>` : ""}
        ${a.manuell_fehler ? `<div style="font-size:12px;color:var(--error-color,#f44336);margin-top:8px">${this._escapeHtml(String(a.manuell_fehler))}</div>` : ""}
        ${meldungBox}`;
    }

    if (!admin) return "";
    const mitZiel = this._ambiboxManualBisSoc != null && Number(this._ambiboxManualBisSoc) > 0;
    // Entladen nur mit „Entladen erlauben“ (Backend prüft dasselbe). Ohne
    // Rückspeise-Protokoll (DIN 70121) geht es trotzdem — die Ambibox
    // erzwingt es mit „Force Discharge“ —, dann mit Warnung am Knopf.
    const entladen = this._config?.ambibox_entladen === true;
    const ohneFreigabe = entladen && a.verbunden && a.bidirektional_faehig === false;
    return `
      <div class="auto-test-form">
        <label class="auto-test-feld">Leistung
          <span class="eingabe">
            <input type="number" data-manual="kw" data-leer="vorgabe" value="${this._ambiboxManualKw ?? ""}" min="0.5" max="22" step="0.5" placeholder="3">kW
          </span>
        </label>
        <label class="auto-test-feld">Dauer
          <span class="eingabe">
            <input type="number" data-manual="min" data-leer="vorgabe" value="${this._ambiboxManualMin ?? ""}" min="1" max="${mitZiel ? 480 : 60}" step="1" placeholder="${mitZiel ? "480" : "15"}">min
          </span>
        </label>
        <label class="auto-test-feld" title="Optional: endet, sobald das Auto diesen Ladestand erreicht">Bis Ladestand (optional)
          <span class="eingabe">
            <input type="number" data-manual="soc" data-leer="vorgabe" value="${this._ambiboxManualBisSoc ?? ""}" min="1" max="100" step="1" placeholder="–">%
          </span>
        </label>
      </div>
      <div data-auto-test-rest>
      <div class="auto-test-knoepfe">
        <button class="auto-chip" data-action="ambibox-charge" ${busy ? "disabled" : ""}>
          <ha-icon icon="mdi:battery-charging"></ha-icon>Laden
        </button>
        ${entladen ? `<button class="auto-chip" data-action="ambibox-discharge" ${busy ? "disabled" : ""}>
          <ha-icon icon="mdi:home-battery"></ha-icon>Entladen${ohneFreigabe ? " (ohne Freigabe)" : ""}
        </button>` : ""}
      </div>
      ${ohneFreigabe ? `<div class="help-text" data-entladen-din-warnung style="margin-top:10px;padding:10px 12px;background:var(--error-color,#f44336)18;border-left:3px solid var(--error-color,#f44336);border-radius:4px">
        <strong>Achtung: Dieses Auto meldet keine Freigabe fürs Rückspeisen</strong> (Ladeprotokoll ${this._escapeHtml(a.ladeprotokoll || "unbekannt")}). Entladen geht dann nur, wenn die Ambibox es erzwingt („Force Discharge“). ${ENTLADEN_FOLGEN} Nur unter Aufsicht testen.
      </div>` : ""}
      <div class="help-text" style="margin-top:10px">
        Endet nach der eingestellten Zeit von selbst; mit „bis … %“ schon beim Ladestand — die Zeit bleibt das Sicherheitsnetz (leer: bis 8 h). ${this._config?.auto_batterie
          ? "Solange der Test läuft, ruht die Automatik „Auto als Batterie“; danach übernimmt sie wieder."
          : "Der Optimierungsplan steuert die Wallbox nicht."}
      </div>
      ${a.manuell_fehler ? `<div data-manuell-fehler style="font-size:12px;margin-top:8px;color:var(--error-color,#f44336)">Letzter Test beendet: ${this._escapeHtml(String(a.manuell_fehler))}</div>` : ""}
      ${meldungBox}</div>`;
  }

  // Auto-Knoten im Energieflussdiagramm: dieselbe Quelle wie _autoHlv
  // (nur mit Wallbox und vorhandenem Status-Sensor). Die Leistung kommt aus
  // dem Hausverbrauchs-Attribut — derselbe Zeitstand wie PV/Batterie/Netz,
  // mit dem sensor.py den Hausverbrauch ohne Auto rechnet; fehlt es, aus
  // dem Ladeleistungs-Sensor (Laden +, Rückspeisen −).
  _autoFluss(hausAttr = {}) {
    if (!this._config?.wallbox_type) return null;
    const st = this._readState(this._entityIds?.auto_status);
    if (!st) return null;
    const a = st.attributes || {};
    const verbunden = !!a.verbunden;
    let kw = hausAttr.auto_leistung_kw != null ? Number(hausAttr.auto_leistung_kw)
      : parseFloat(this._readState(this._entityIds?.auto_ladeleistung)?.state);
    if (!Number.isFinite(kw) || !verbunden) kw = 0;
    const soc = parseFloat(this._readState(this._entityIds?.auto_ladestand)?.state);
    return { kw, soc: Number.isFinite(soc) ? soc : null, verbunden };
  }

  // Auto als eigener Wert im Werte-Raster der Statuskarte. Die Leistung
  // kommt wie im Energiefluss aus dem Hausverbrauchs-Attribut (ein
  // Zeitpunkt mit PV/Batterie/Netz, Laden +, Rückspeisen −); der
  // Ladeleistungs-Sensor nur, wenn das Attribut fehlt.
  _autoHlv(hausAttr = {}) {
    if (!this._config?.wallbox_type) return "";
    const st = this._readState(this._entityIds?.auto_status);
    if (!st) return "";
    const a = st.attributes || {};
    const soc = parseFloat(this._readState(this._entityIds?.auto_ladestand)?.state);
    const kw = hausAttr?.auto_leistung_kw != null ? Number(hausAttr.auto_leistung_kw)
      : parseFloat(this._readState(this._entityIds?.auto_ladeleistung)?.state);
    const ent = this._entityIds?.auto_ladeleistung || this._entityIds?.auto_status;
    let wert = "—", zusatz = "kein Auto", farbe = "";
    if (a.verbunden) {
      const fliesst = Number.isFinite(kw) && Math.abs(kw) > 0.01;
      const laedt = kw > 0;
      wert = `${fmtDe(fliesst ? Math.abs(kw) : 0, 2)} kW`;
      zusatz = !fliesst ? "steht" : laedt ? "lädt" : "speist zurück";
      if (fliesst) farbe = "val-auto";
      if (Number.isFinite(soc)) zusatz += ` · ${fmtDe(soc, 0)} %`;
    }
    return `<div class="hlv hlv-clickable" data-action="show-entity" data-entity="${ent}"><span class="hlv-label">Auto</span><span class="hlv-val ${farbe}">${wert} <small>(${zusatz})</small></span></div>`;
  }

  _renderActivityTimeline() {
    if (!this._activityLog || this._activityLog.length === 0) {
      return `<p style="color:var(--secondary-text-color);font-size:14px;text-align:center;margin:16px 0">
        Noch keine Eintr\u00e4ge. Das Protokoll f\u00fcllt sich automatisch, w\u00e4hrend die Steuerung l\u00e4uft.
      </p>`;
    }

    // Kategorie eines Eintrags — deckt neue Kurzformen ("Laden begrenzt auf
    // 2,0 kW", "Entladung 2,8 kW bis 43 %", "Normalbetrieb", "Anzeige-Modus")
    // und Legacy-Zustände der alten Heuristik (Storage bleibt erhalten) ab.
    const kategorie = (z) => {
      const s = String(z || "");
      // Vor „Laden…“ prüfen: „Wallbox: Lädt“ ist das Auto, nicht die Hausbatterie.
      if (s.startsWith("Wallbox")) return "wallbox";
      if (s.startsWith("Einspeisung") || s.startsWith("Entladung")
        || s === "Nacht-Entladung" || s === "Abend-Entladung") return "entladung";
      if (s.startsWith("Laden") || s === "Morgen-Einspeisung" || s === "Einspeisebegrenzung") return "laden";
      if (s.startsWith("Normal")) return "normal";
      return "sonstig";
    };
    const zustandIcon = (z) => {
      const k = kategorie(z);
      if (k === "laden") return "\u2600\uFE0F";
      if (k === "entladung") return "\uD83C\uDF19";
      if (k === "normal") return "\u26A1";
      if (k === "wallbox") return "\uD83D\uDE97";
      return "\u2139\uFE0F";
    };
    const zustandColor = (z) => {
      const k = kategorie(z);
      if (k === "laden") return "var(--info-color, #2196F3)";
      if (k === "entladung") return "#FF9800";
      if (k === "normal") return "var(--success-color, #4CAF50)";
      if (k === "wallbox") {
        return /Fehler|abgebrochen|nicht steuerbar|nicht erreichbar|Gegenrichtung/i.test(z)
          ? "var(--error-color, #f44336)" : "#7E57C2";
      }
      return "var(--secondary-text-color, #888)";
    };

    // Already sorted newest-first from server
    const baseEntries = this._activityShowAll
      ? this._activityLog
      : this._activityLog.filter(e => e.reason !== "Heartbeat");

    const entries = this._activityFilter
      ? baseEntries.filter(e => kategorie(e.zustand) === this._activityFilter)
      : baseEntries;

    if (entries.length === 0) {
      const emptyMsg = this._activityFilter
        ? `Keine Eintr\u00e4ge f\u00fcr diesen Filter.`
        : `Keine Status\u00e4nderungen vorhanden. Aktiviere "Alle Eintr\u00e4ge", um auch Heartbeats zu sehen.`;
      return `<p style="color:var(--secondary-text-color);font-size:14px;text-align:center;margin:16px 0">${emptyMsg}</p>`;
    }

    const rows = entries.map(e => {
      const ts = e.timestamp ? new Date(e.timestamp) : null;
      const timeStr = ts ? `${String(ts.getHours()).padStart(2,"0")}:${String(ts.getMinutes()).padStart(2,"0")}` : "---";
      const dateStr = ts ? `${String(ts.getDate()).padStart(2,"0")}.${String(ts.getMonth()+1).padStart(2,"0")}` : "";
      const icon = zustandIcon(e.zustand);
      const color = zustandColor(e.zustand);
      const zustandLabel = this._escapeHtml(e.zustand || "---");
      const reason = e.reason === "Heartbeat" ? `<span style="opacity:0.5">${zustandLabel}</span>` : `<strong>${zustandLabel}</strong>`;
      const changeBadge = e.reason === "Heartbeat" ? "" : `<span class="activity-badge" style="background:${color}">\u00C4nderung</span>`;
      const testBadge = e.ausführung === false ? `<span class="activity-badge" style="background:var(--warning-color,#ff9800)">Anzeige-Modus</span>` : "";
      // Nur der Eintrag, dessen eigener Schreibversuch scheiterte, wird
      // markiert. "schreibfehler" ist ein Zähler seit dem Start und stünde
      // sonst in jeder Folgezeile — genau das las sich wie viele Fehler.
      const writeBadge = e.schreibversuch_ok === false ? `<span class="activity-badge" style="background:var(--error-color,#f44336)">Schreibfehler</span>` : "";
      // Details: neue Einträge tragen den Executor-Status; alte Einträge der
      // Zustands-Heuristik ihre historischen Felder (best effort).
      const details = [];
      if (e.soc != null) details.push(`SOC ${this._escapeHtml(e.soc)}%`);
      if (e.status && e.status !== e.zustand) details.push(this._escapeHtml(e.status));
      if (e.plan && e.plan.kind === "discharge") details.push(`Plan: Einspeisung ${fmtDe(e.plan.power_kw ?? 0, 1)} kW`);
      else if (e.plan && e.plan.kind === "charge_limit") details.push(`Plan: Ladelimit ${fmtDe(e.plan.power_kw ?? 0, 1)} kW`);
      else if (e.plan && e.plan.kind === "grid_charge") details.push(`Plan: Netzladung ${fmtDe(e.plan.power_kw ?? 0, 1)} kW`);
      // Legacy-Felder (Einträge vor dem Umbau)
      if (e.bedarf != null && e.status == null) details.push(`Gesamtbedarf ${fmtDe(e.bedarf, 1)} kWh`);
      return `<div class="activity-entry">
        <div class="activity-time">${dateStr}<br>${timeStr}</div>
        <div class="activity-dot" style="background:${color}">${icon}</div>
        <div class="activity-content">
          <div class="activity-header">${reason} ${changeBadge} ${testBadge} ${writeBadge}</div>
          <div class="activity-details">${details.join(" \u00b7 ") || "\u2014"}</div>
        </div>
      </div>`;
    }).join("");

    const remaining = this._activityTotal - this._activityLog.length;
    let moreBtn = "";
    if (this._activityLoadingMore) {
      moreBtn = `<div style="text-align:center;padding:12px;color:var(--secondary-text-color)">Laden\u2026</div>`;
    } else if (this._activityHasMore && remaining > 0) {
      moreBtn = `<div style="text-align:center;padding:8px">
        <button class="btn-secondary" data-action="show-more-activity" style="font-size:13px">
          Mehr laden (${remaining} weitere)
        </button>
      </div>`;
    }

    return `<div class="activity-timeline">${rows}</div>${moreBtn}`;
  }

  _renderBarChart(data, pvData = null, pvData2 = null, pvLabels = null) {
    if (!data || data.length === 0) return "<p>Keine Daten verfügbar</p>";
    const schmal = !!this._narrow;
    // Gezeichnet wird in echten Pixeln: viewBox-Breite == Anzeigebreite
    // (siehe _cw()). Vorher stand hier fest 700 — die viewBox stauchte das
    // Diagramm am Handy auf 45 % und mit ihm jede Schrift auf ~5 px.
    const width = this._cw("bar");
    const height = schmal ? 210 : 320;
    // Oben reicht Platz für die Zahl über dem höchsten Balken — die
    // Legende steht seit dem Umbau als HTML darüber.
    const padding = { top: schmal ? 18 : 22, right: schmal ? 10 : 20,
                      bottom: schmal ? 26 : 40, left: schmal ? 32 : 50 };
    const chartW = width - padding.left - padding.right;
    const chartH = height - padding.top - padding.bottom;
    // Schriftgroessen sind jetzt Pixel. Am Desktop etwas groesser, weil die
    // alte viewBox dort nach oben skalierte und der Eindruck bleiben soll.
    const fsVal = schmal ? 10 : 13;
    const fsAxis = schmal ? 10 : 12;
    const fsDay = schmal ? 11 : 13;
    const fsLegend = schmal ? 10 : 12;
    const maxVal = Math.max(...data.map(d => d.value), ...(pvData || []).map(d => d.value || 0),
      ...(pvData2 || []).map(d => d.value || 0), 1) * 1.1;
    const slotW = chartW / data.length;
    const grouped = pvData != null;
    // Dritte Reihe: die mitlaufende Prognosequelle (Prognosevergleich).
    const drei = grouped && pvData2 != null;
    const barW = drei ? slotW * 0.26 : grouped ? slotW * 0.35 : slotW * 0.7;
    const gap = grouped ? 2 : slotW * 0.3;

    let bars = "";
    data.forEach((d, i) => {
      const slotX = padding.left + i * slotW;
      if (grouped) {
        // Consumption bar (left)
        const x1 = slotX + (slotW - barW * (drei ? 3 : 2) - gap * (drei ? 2 : 1)) / 2;
        const barH1 = (d.value / maxVal) * chartH;
        const y1 = padding.top + chartH - barH1;
        const pvVal = pvData[i]?.value || 0;
        const barH2 = (pvVal / maxVal) * chartH;
        const y2 = padding.top + chartH - barH2;
        // Am Handy stehen die beiden Zahlen eines Paares nur ~15 px
        // auseinander. Liegen die Balken gleich hoch, ueberschreiben sie
        // sich — dann wandert die PV-Zahl eine Zeile hoeher.
        const dyPv = (schmal && pvVal > 0 && Math.abs(y1 - y2) < fsVal + 4) ? -(fsVal + 4) : 0;
        bars += `<rect x="${x1}" y="${y1}" width="${barW}" height="${barH1}" fill="var(--primary-color)" rx="3"/>`;
        bars += `<text x="${x1 + barW/2}" y="${y1 - 4}" text-anchor="middle" font-size="${fsVal}" fill="var(--primary-text-color)">${fmtDe(d.value, 1)}</text>`;

        // PV bar (right)
        if (pvVal > 0) {
          const x2 = x1 + barW + gap;
          bars += `<rect x="${x2}" y="${y2}" width="${barW}" height="${barH2}" fill="#FF9800" rx="3"/>`;
          bars += `<text x="${x2 + barW/2}" y="${y2 - 4 + dyPv}" text-anchor="middle" font-size="${fsVal}" fill="var(--primary-text-color)">${fmtDe(pvVal, 1)}</text>`;
        }
        // Vergleichsquelle (rechts daneben). Werte nur am Desktop — am
        // Handy stünden drei Zahlen auf 40 px und überschrieben sich.
        if (drei) {
          const v3 = pvData2[i]?.value || 0;
          if (v3 > 0) {
            const x3 = x1 + (barW + gap) * 2;
            const h3 = (v3 / maxVal) * chartH;
            const y3 = padding.top + chartH - h3;
            bars += `<rect x="${x3}" y="${y3}" width="${barW}" height="${h3}" fill="#FFCC80" stroke="#FF9800" stroke-width="1" rx="3"/>`;
            if (!schmal) {
              bars += `<text x="${x3 + barW/2}" y="${y3 - 4}" text-anchor="middle" font-size="${fsVal - 1}" fill="var(--secondary-text-color)">${fmtDe(v3, 1)}</text>`;
            }
          }
        }

        // Day label centered under group
        bars += `<text x="${slotX + slotW/2}" y="${height - 8}" text-anchor="middle" font-size="${fsDay}" fill="var(--secondary-text-color)">${d.label}</text>`;
      } else {
        // Original single-bar rendering
        const x = slotX + (slotW - barW) / 2;
        const barH = (d.value / maxVal) * chartH;
        const y = padding.top + chartH - barH;
        bars += `<rect x="${x}" y="${y}" width="${barW}" height="${barH}" fill="var(--primary-color)" rx="3"/>`;
        bars += `<text x="${x + barW/2}" y="${y - 4}" text-anchor="middle" font-size="${fsVal}" fill="var(--primary-text-color)">${fmtDe(d.value, 1)}</text>`;
        bars += `<text x="${x + barW/2}" y="${height - 8}" text-anchor="middle" font-size="${fsDay}" fill="var(--secondary-text-color)">${d.label}</text>`;
      }
    });

    let yLines = "";
    const stufen = schmal ? 2 : 4;
    for (let i = 0; i <= stufen; i++) {
      const y = padding.top + (chartH / stufen) * i;
      const val = (maxVal * (stufen - i) / stufen).toFixed(0);
      yLines += `<line x1="${padding.left}" y1="${y}" x2="${width - padding.right}" y2="${y}" stroke="var(--divider-color)" stroke-dasharray="4"/>`;
      yLines += `<text x="${padding.left - 5}" y="${y + 4}" text-anchor="end" font-size="${fsAxis}" fill="var(--secondary-text-color)">${val}</text>`;
    }

    // Legende als HTML über dem Diagramm statt im SVG. Im SVG standen die
    // Einträge in festen Spalten — „Eigene Berechnung (Open-Meteo)“ lief
    // dort in „Solcast“ hinein. So bricht sie bei Platzmangel einfach um.
    let legend = "";
    if (grouped) {
      const eintraege = [
        ["background:var(--primary-color)", "Verbrauch"],
        ["background:#FF9800", drei ? (pvLabels?.[0] || "PV-Prognose") : "PV-Prognose"],
      ];
      if (drei) eintraege.push(["background:#FFCC80;border:1px solid #FF9800;box-sizing:border-box", pvLabels?.[1] || "Vergleich"]);
      legend = `<div style="display:flex;flex-wrap:wrap;justify-content:flex-end;gap:4px 16px;margin:4px 0 2px;font-size:${fsLegend}px;color:var(--primary-text-color)">
        ${eintraege.map(([stil, text]) => `<span style="display:inline-flex;align-items:center;gap:6px;white-space:nowrap">
          <span style="width:10px;height:10px;border-radius:2px;display:inline-block;flex-shrink:0;${stil}"></span>${this._escapeHtml(text)}</span>`).join("")}
      </div>`;
    }

    return `${legend}<svg data-cw="bar" viewBox="0 0 ${width} ${height}" style="width:100%;height:auto;">${yLines}${bars}</svg>`;
  }

  _renderEnergyFlow(pvKw, batKw, gridKw, hausKw, socVal, ids = {}, heiz = null, hausGeklemmt = false, tag = null, auto = null) {
    // --- Decompose flows from the four signed values ---
    const pv = Math.max(pvKw, 0);
    const batCharge = Math.max(batKw, 0);          // battery charging (sink)
    const batDischarge = Math.max(-batKw, 0);      // battery discharging (source)
    const gridExport = Math.max(gridKw, 0);        // feed-in to grid
    const gridImport = Math.max(-gridKw, 0);       // import from grid
    const haus = Math.max(hausKw, 0);
    // Heizstab: eigene Senke neben dem Haus, kein Teil davon — der Sensor
    // „Hausverbrauch" rechnet ihn heraus (sensor.py). Ohne eigenen Knoten
    // fehlte seine Leistung im Bild, und die PV-Aufteilung ginge nicht auf:
    // PV = Haus + Heizstab + Ladung − Entladung + Einspeisung − Bezug.
    const heizAn = !!heiz;
    const heizKw = Math.max(Number(heiz?.kw) || 0, 0);
    // Auto an der Wallbox: wie der Heizstab nicht im Hausverbrauch
    // (sensor.py: roh = PV − Batterie − Netz − Heizstab − Auto). Lädt es,
    // ist es eine Senke, speist es zurück, eine Quelle. Ohne Wallbox sind
    // beide 0 — dann rechnet alles unten exakt wie vorher.
    const autoAn = !!auto;
    const autoKwRoh = Number(auto?.kw) || 0;
    const autoCharge = autoAn ? Math.max(autoKwRoh, 0) : 0;
    const autoDischarge = autoAn ? Math.max(-autoKwRoh, 0) : 0;

    // Priority: PV → Haus → Heizstab → Batterie → Netz. Der Heizstab steht
    // vor der Batterie, weil die Steuerung ihn nur aus Überschuss speist
    // (heizstab/controller.py) — die Reihenfolge „erst die Batterie" aus den
    // Einstellungen betrifft das Nachfuehren, nicht diese Momentaufnahme.
    const pvToHaus = Math.min(pv, haus);
    let pvLeft = pv - pvToHaus;
    const pvToHeiz = Math.min(pvLeft, heizKw);
    pvLeft -= pvToHeiz;
    // Das Auto nach dem Heizstab und vor der Hausbatterie: es lädt nur aus
    // Überschuss oder gezielt aus dem Netz, nie aus der Hausbatterie.
    const pvToAuto = Math.min(pvLeft, autoCharge);
    pvLeft -= pvToAuto;
    const pvToBat = Math.min(pvLeft, batCharge);
    pvLeft -= pvToBat;
    const pvToGrid = Math.min(pvLeft, gridExport);

    // Remaining demand on the house side. Der Netzanteil ist auf den
    // gemessenen Bezug gedeckelt: Stammen die Werte aus verschiedenen
    // Sekunden, bliebe sonst ein Rest, den Ring und Liste als Netzbezug
    // zeigten, während der Netzkreis „Einspeisung" sagt.
    // Ein rückspeisendes Auto deckt das Haus vor der Batterie — so plant es
    // auch „Auto als Batterie“ (haus_deckung).
    const hausFromAuto = Math.min(haus - pvToHaus, autoDischarge);
    const hausFromBat = Math.min(haus - pvToHaus - hausFromAuto, batDischarge);
    const hausFromGrid = Math.min(Math.max(haus - pvToHaus - hausFromAuto - hausFromBat, 0), gridImport);
    // Rest des Heizstabs aus dem Netz — das gibt es nur beim Komfortheizen
    // unter der Mindesttemperatur. Aus der Batterie heizt die Steuerung nie,
    // deshalb gedeckelt auf den Bezug, der nach dem Haus übrig ist: sonst
    // zeichnete eine Rundungsdifferenz einen Netzfluss, den es nicht gibt.
    const heizFromGrid = Math.min(Math.max(heizKw - pvToHeiz, 0),
                                  Math.max(gridImport - hausFromGrid, 0));
    // Rest des Autos aus dem Netz (Netzladen unter der Mindestladung),
    // gedeckelt auf den Bezug, der nach Haus und Heizstab übrig ist.
    const autoFromGrid = Math.min(Math.max(autoCharge - pvToAuto, 0),
                                  Math.max(gridImport - hausFromGrid - heizFromGrid, 0));
    // Battery filled by something other than PV (rare: from grid). Mit Auto
    // auf den restlichen Bezug gedeckelt, damit kein Netz-kW doppelt zählt.
    const batFromGrid = autoAn
      ? Math.min(Math.max(batCharge - pvToBat, 0),
                 Math.max(gridImport - hausFromGrid - heizFromGrid - autoFromGrid, 0))
      : Math.max(batCharge - pvToBat, 0);
    // Battery discharge beyond house demand feeds the grid (Nacht-Entladung)
    const batToGrid = Math.min(Math.max(batDischarge - hausFromBat, 0), Math.max(gridExport - pvToGrid, 0));
    // Rückspeisung über den Hausbedarf hinaus ginge ins Netz — die
    // Steuerung tut das nie, gezeigt wird aber, was gemessen ist.
    const autoToGrid = Math.min(Math.max(autoDischarge - hausFromAuto, 0),
                                Math.max(gridExport - pvToGrid - batToGrid, 0));

    // --- Layout ---
    // Kreuz wie die Energieverteilung von Home Assistant: PV oben, Netz
    // links, Haus rechts, Batterie unten, jeder Knoten ein Kreis. Die
    // Leitungen laufen auf eigenen Spuren aus den Kreisen und biegen mit
    // runden Ecken ab, so liegen sie nicht übereinander.
    // Narrow (Smartphone): kompaktere viewBox, damit die SVG-Skalierung nahe 1:1
    // bleibt und Schriften lesbar sind.
    const narrow = !!this._narrow;
    const W = narrow ? 360 : 600;
    const H = narrow ? 420 : 408;
    const R = narrow ? 44 : 48;
    // Spurabstand neben der Mittellinie und Radius der Ecken
    const L = narrow ? 14 : 16;
    const RR = 22;
    // Der Heizstab sitzt oben rechts neben der PV, kleiner, weil er nur
    // Senke ist. Unten rechts stand das Haus genau zwischen PV und Heizstab:
    // die Leitung streifte den Hauskreis und lief anfangs mit PV→Haus
    // zusammen. Hier ist PV→Heizstab eine kurze Waagrechte; nur der seltene
    // Bezug beim Komfortheizen läuft schräg vom Netz herauf.
    // Oben bleibt Platz für den Titel über der PV, sonst schneidet die
    // viewBox die Oberlängen ab.
    const positions = narrow ? {
      pv:    { cx: 180, cy: 70,  r: R },
      grid:  { cx: 64,  cy: 212, r: R },
      house: { cx: 296, cy: 212, r: R },
      bat:   { cx: 180, cy: 350, r: R },
      heiz:  { cx: 300, cy: 70,  r: 34 },
    } : {
      pv:    { cx: 300, cy: 74,  r: R },
      grid:  { cx: 150, cy: 204, r: R },
      house: { cx: 450, cy: 204, r: R },
      bat:   { cx: 300, cy: 334, r: R },
      heiz:  { cx: 460, cy: 74,  r: 36 },
    };
    // Auto oben links, gespiegelt zum Heizstab: PV→Auto ist eine kurze
    // Waagrechte, Netz↔Auto (Netzladen unter der Mindestladung, nachts
    // häufig) eine kurze Senkrechte genau über dem Netz. Nur die
    // Rückspeisung ins Haus läuft schräg — und nur, solange sie fließt.
    // Die Tageswerte, die sonst dort stehen, rücken nach unten links.
    if (autoAn) {
      positions.auto = narrow ? { cx: 64, cy: 70, r: 34 } : { cx: 150, cy: 74, r: 36 };
    }
    Object.entries(positions).forEach(([k, p]) => { p.key = k; });

    // MDI-Pfade (24×24) nativ eingebettet — <foreignObject> mit ha-icon wird von
    // iOS Safari in skalierten SVGs falsch positioniert (WebKit-Bug).
    const ICON_PATHS = {
      solar: "M11.45,2V5.55L15,3.77L11.45,2M10.45,8L8,10.46L11.75,11.71L10.45,8M2,11.45L3.77,15L5.55,11.45H2M10,2H2V10C2.57,10.17 3.17,10.25 3.77,10.25C7.35,10.26 10.26,7.35 10.27,3.75C10.26,3.16 10.17,2.57 10,2M17,22V16H14L19,7V13H22L17,22Z",
      battery: "M16.67,4H15V2H9V4H7.33A1.33,1.33 0 0,0 6,5.33V20.67C6,21.4 6.6,22 7.33,22H16.67A1.33,1.33 0 0,0 18,20.67V5.33C18,4.6 17.4,4 16.67,4Z",
      home: "M10,20V14H14V20H19V12H22L12,3L2,12H5V20H10Z",
      grid: "M8.28,5.45L6.5,4.55L7.76,2H16.23L17.5,4.55L15.72,5.44L15,4H9L8.28,5.45M18.62,8H14.09L13.3,5H10.7L9.91,8H5.38L4.1,10.55L5.89,11.44L6.62,10H17.38L18.1,11.45L19.89,10.56L18.62,8M17.77,22H15.7L15.46,21.1L12,15.9L8.53,21.1L8.3,22H6.23L9.12,11H11.19L10.83,12.35L12,14.1L13.16,12.35L12.81,11H14.88L17.77,22M11.4,15L10.5,13.65L9.32,18.13L11.4,15M14.68,18.12L13.5,13.64L12.6,15L14.68,18.12Z",
      // mdi:car-electric — wie in der Auto-Box darunter
      auto: "M18,10H6L7.5,5.5H16.5M16.5,16A1.5,1.5 0 0,1 15,14.5A1.5,1.5 0 0,1 16.5,13A1.5,1.5 0 0,1 18,14.5A1.5,1.5 0 0,1 16.5,16M7.5,16A1.5,1.5 0 0,1 6,14.5A1.5,1.5 0 0,1 7.5,13A1.5,1.5 0 0,1 9,14.5A1.5,1.5 0 0,1 7.5,16M18.92,5C18.72,4.42 18.16,4 17.5,4H6.5C5.84,4 5.28,4.42 5.08,5L3,11V19A1,1 0 0,0 4,20H5A1,1 0 0,0 6,19V18H18V19A1,1 0 0,0 19,20H20A1,1 0 0,0 21,19V11L18.92,5M12.5,11V13H15L11.5,19V17H9L12.5,11Z",
      // mdi:heating-coil — dasselbe Symbol wie an den Sensoren und im
      // Einstellungs-Tab, damit der Heizstab überall gleich aussieht.
      heizstab: "M19 17C20.21 17 22 16.2 22 14S20.21 11 19 11H17V9H19C21.2 9 22 7.21 22 6C22 3.8 20.21 3 19 3H17V2H16V3H8V2H7V3H2V5H7V7H5C3.79 7 2 7.8 2 10S3.79 13 5 13H7V15H5C3.79 15 2 15.8 2 18S3.79 21 5 21H7V22H8V21H16V22H17V21H22V19H17V17H19M19 13C19.45 13 20 13.19 20 14S19.45 15 19 15H17V13H19M16 11H8V9H16V11M19 5C19.45 5 20 5.2 20 6C20 6.45 19.81 7 19 7H17V5H19M8 5H16V7H8V5M5 11C4.55 11 4 10.81 4 10S4.55 9 5 9H7V11H5M8 13H16V15H8V13M5 19C4.55 19 4 18.81 4 18S4.55 17 5 17H7V19H5M16 19H8V17H16V19Z",
    };

    // Austrittspunkt am Kreis: PV und Batterie schicken ihre Leitungen
    // senkrecht (unten bzw. oben) raus, Netz und Haus waagrecht. Die Spur
    // hängt vom Gegenüber ab — links/oben, Mitte, rechts/unten.
    const senkrecht = n => n.key === "pv" || n.key === "bat";
    const port = (n, peer) => {
      if (senkrecht(n)) {
        const off = peer.key === "grid" ? -L : peer.key === "house" ? L : 0;
        const side = n.key === "pv" ? 1 : -1;
        return { x: n.cx + off, y: n.cy + side * Math.sqrt(n.r * n.r - off * off) };
      }
      const off = peer.key === "pv" ? -L : peer.key === "bat" ? L : 0;
      const side = n.key === "grid" ? 1 : -1;
      return { x: n.cx + side * Math.sqrt(n.r * n.r - off * off), y: n.cy + off };
    };
    const r1 = v => Math.round(v * 10) / 10;
    const strecke = (p, q) => Math.hypot(q.x - p.x, q.y - p.y);
    // Liefert den Pfad und seine Länge in viewBox-Pixeln (für das Tempo
    // der Punkte) aus derselben Geometrie.
    const bahnVon = (from, to) => {
      // Heizstab und Auto: gerade Linie von Kreisrand zu Kreisrand
      if (from.key === "heiz" || to.key === "heiz" || from.key === "auto" || to.key === "auto") {
        const dx = to.cx - from.cx, dy = to.cy - from.cy;
        const abstand = Math.hypot(dx, dy) || 1;
        const ux = dx / abstand, uy = dy / abstand;
        const a = { x: from.cx + ux * from.r, y: from.cy + uy * from.r };
        const b = { x: to.cx - ux * to.r, y: to.cy - uy * to.r };
        return { d: `M${r1(a.x)} ${r1(a.y)} L${r1(b.x)} ${r1(b.y)}`, len: strecke(a, b) };
      }
      const a = port(from, to), b = port(to, from);
      if (senkrecht(from) === senkrecht(to)) {
        return { d: `M${r1(a.x)} ${r1(a.y)} L${r1(b.x)} ${r1(b.y)}`, len: strecke(a, b) };
      }
      // Eine Ecke mit Rundung: erst in Austrittsrichtung, dann abbiegen
      const c = senkrecht(from) ? { x: a.x, y: b.y } : { x: b.x, y: a.y };
      const p1 = { x: c.x - Math.sign(c.x - a.x) * RR, y: c.y - Math.sign(c.y - a.y) * RR };
      const p2 = { x: c.x + Math.sign(b.x - c.x) * RR, y: c.y + Math.sign(b.y - c.y) * RR };
      // Die Rundung (quadratische Bézierkurve) über ein paar Stützpunkte
      let kurve = 0, vor = p1;
      for (let i = 1; i <= 8; i++) {
        const t = i / 8, u = 1 - t;
        const p = { x: u * u * p1.x + 2 * u * t * c.x + t * t * p2.x,
                    y: u * u * p1.y + 2 * u * t * c.y + t * t * p2.y };
        kurve += strecke(vor, p);
        vor = p;
      }
      return {
        d: `M${r1(a.x)} ${r1(a.y)} L${r1(p1.x)} ${r1(p1.y)} Q${r1(c.x)} ${r1(c.y)} ${r1(p2.x)} ${r1(p2.y)} L${r1(b.x)} ${r1(b.y)}`,
        len: strecke(a, p1) + kurve + strecke(p2, b),
      };
    };

    // --- Flow lines ---
    // Alle Verbindungen sind immer als dünne Spur da; aktive Flüsse
    // bekommen Farbe und wandernde Punkte in Flussrichtung. Batterie↔Netz
    // teilen sich eine Spur, die leere Spur wird nur einmal gezeichnet.
    // Ausnahme Netz→Heizstab (nurAktiv): Den Bezug gibt es nur beim
    // Komfortheizen, und seine Schräge kreuzt drei PV-Leitungen — als
    // ständige graue Spur schnitte sie den ganzen Tag durchs Kreuz.
    const flows = [
      { from: positions.pv,    to: positions.house, value: pvToHaus,      color: "#FFC107" },
      { from: positions.pv,    to: positions.bat,   value: pvToBat,       color: "#FFC107" },
      { from: positions.pv,    to: positions.grid,  value: pvToGrid,      color: "#4CAF50" },
      { from: positions.bat,   to: positions.house, value: hausFromBat,   color: "#FF9800" },
      { from: positions.bat,   to: positions.grid,  value: batToGrid,     color: "#4CAF50" },
      { from: positions.grid,  to: positions.house, value: hausFromGrid,  color: "#F44336" },
      { from: positions.grid,  to: positions.bat,   value: batFromGrid,   color: "#F44336" },
      ...(heizAn ? [
        { from: positions.pv,   to: positions.heiz, value: pvToHeiz,     color: "#FFC107" },
        { from: positions.grid, to: positions.heiz, value: heizFromGrid, color: "#F44336", nurAktiv: true },
      ] : []),
      // Auto: PV→Auto und Netz↔Auto sind kurz und immer als Spur da;
      // Auto→Haus (Rückspeisung) kreuzt das Kreuz und erscheint wie
      // Netz→Heizstab nur, solange etwas fließt. Farbe = Quelle.
      ...(autoAn ? [
        { from: positions.pv,   to: positions.auto,  value: pvToAuto,     color: "#FFC107" },
        { from: positions.grid, to: positions.auto,  value: autoFromGrid, color: "#F44336" },
        { from: positions.auto, to: positions.grid,  value: autoToGrid,   color: AUTO_FARBE },
        { from: positions.auto, to: positions.house, value: hausFromAuto, color: AUTO_FARBE, nurAktiv: true },
      ] : []),
    ];

    // Bei „Bewegung reduzieren" gar keine Punkte anlegen.
    const ruhig = !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    // Die Punkte bewegt _efAnimiere() per JavaScript, nicht SMIL: Das
    // Panel baut das SVG bei jeder Sensoränderung neu, und iOS Safari
    // startet die Animationen eines frisch eingesetzten SVG nicht
    // verlässlich — die Punkte blieben links oben am Nullpunkt stehen.

    let activeLines = "";
    const spuren = new Map();
    flows.forEach(f => {
      const { d: bahn, len } = bahnVon(f.from, f.to);
      const aktiv = f.value > 0.02;
      const paar = [f.from.key, f.to.key].sort().join("-");
      if (!spuren.has(paar) && (aktiv || !f.nurAktiv)) spuren.set(paar, bahn);
      if (!aktiv) return;
      const sw = Math.min(Math.max(2, f.value * 0.7), 4.5);
      activeLines += `<path class="flow-line" data-fluss="${f.from.key}-${f.to.key}" d="${bahn}" stroke="${f.color}" stroke-width="${sw}" stroke-opacity="0.45" fill="none"/>`;
      if (ruhig) return;
      // Wandernde Punkte zeigen die Richtung; je mehr Leistung, desto
      // schneller. Das Tempo ist in Pixel je Sekunde festgelegt, nicht als
      // Dauer je Bahn — sonst wirkten lange Bahnen bei gleicher Leistung
      // schneller. Ohne Filter: Weichzeichner auf bewegten Punkten
      // zeichnet jedes Bild neu, auf einem Wandtablet den ganzen Tag.
      // Halbes Tempo gegenüber früher: Ab rund 4 kW lief alles am Anschlag
      // und war bei 11 kW nur noch Flimmern.
      const tempo = Math.min(27.5 + 17.5 * f.value, 90);
      const dur = len / tempo;
      const start = bahn.match(/^M(\S+) (\S+)/);
      // Ein Punkt je rund 70 px, damit lange Bahnen nicht leer wirken und
      // kurze nicht überladen
      const n = Math.max(2, Math.round(len / 70));
      for (let k = 0; k < n; k++) {
        activeLines += `<circle class="ef-punkt" r="${(sw / 2 + 1.2).toFixed(1)}" fill="${f.color}" cx="${start[1]}" cy="${start[2]}"
          data-fluss="${f.from.key}-${f.to.key}" data-dur="${dur.toFixed(3)}" data-versatz="${(k / n).toFixed(4)}"/>`;
      }
    });
    if (activeLines.includes("ef-punkt")) this._efAnimiere();

    // Leistung je Leitung als Text unter dem Diagramm: ein <title> zeigt
    // sich auf Touch-Geräten nie, und Beschriftungen auf den Leitungen
    // überdecken sich im Kreuz, wo die Spuren eng nebeneinander laufen.
    const NAMEN = { pv: "PV", house: "Haus", bat: "Batterie", grid: "Netz", heiz: "Heizstab", auto: "Auto" };
    const flussListe = flows.filter(f => f.value > 0.02).map(f =>
      `<span class="ef-fluss"><span class="ef-fluss-punkt" style="background:${f.color}"></span>${NAMEN[f.from.key]} → ${NAMEN[f.to.key]} <b>${fmtDe(f.value, 2)} kW</b></span>`
    ).join("");
    let inactiveLines = "";
    spuren.forEach(d => {
      inactiveLines += `<path d="${d}" stroke="var(--divider-color, #e0e0e0)" stroke-width="1.5" fill="none" opacity="0.7"/>`;
    });

    // --- Node renderer ---
    // ring: Liste von { anteil (0..1), color } für den Kreisrand — beim Haus
    // die Herkunft des Verbrauchs, bei der Batterie der Ladestand. Ohne
    // Liste ist der Rand voll in der Akzentfarbe. Die Bögen rechnen mit dem
    // echten Umfang statt pathLength, das Safari auf <circle> nicht immer kann.
    const node = (pos, iconPath, title, mainText, subText, accent, active, entityId,
                  { ring = null, subColor = null } = {}) => {
      const { cx, cy, r } = pos;
      const klein = r < 40;
      const opacity = active ? 1 : 0.55;
      const clickable = entityId ? `data-action="show-entity" data-entity="${entityId}" style="cursor:pointer"` : "";
      const iconSize = klein ? 20 : 24;
      const iconX = cx - iconSize / 2;
      const iconY = cy - (klein ? 24 : 30);
      const icon = `<path d="${iconPath}" fill="${accent}" transform="translate(${iconX} ${iconY}) scale(${iconSize / 24})"/>`;
      const sw = active ? 3 : 2;
      let rand = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${accent}" stroke-width="${sw}"/>`;
      if (ring) {
        // Bögen beginnend oben im Uhrzeigersinn
        const umfang = 2 * Math.PI * r;
        let start = 0;
        rand = `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${accent}" stroke-opacity="0.22" stroke-width="${sw}"/>`;
        ring.forEach(t => {
          const len = Math.min(Math.max(t.anteil, 0), 1) * umfang;
          if (len < 0.5) return;
          rand += `<circle cx="${cx}" cy="${cy}" r="${r}" fill="none" stroke="${t.color}" stroke-width="${sw}"
            stroke-dasharray="${len.toFixed(2)} ${umfang.toFixed(2)}" stroke-dashoffset="${(-start).toFixed(2)}"
            transform="rotate(-90 ${cx} ${cy})"/>`;
          start += len;
        });
      }
      // Titel wie bei HA außerhalb: PV darüber, alle anderen darunter. Das
      // Auto auch darüber — unter ihm läuft die Leitung zum Netz.
      const titleY = pos.key === "pv" || pos.key === "auto" ? cy - r - 9 : cy + r + 17;
      // Schein um aktive Kreise als breiter, blasser Rand statt
      // Weichzeichner: das SVG wird bei jeder Sensoränderung neu gebaut, ein
      // Filter jedes Mal neu gerastert.
      return `<g class="ef-node" opacity="${opacity}" ${clickable}>
        ${active ? `<circle cx="${cx}" cy="${cy}" r="${r + 4}" fill="none" stroke="${accent}" stroke-width="7" stroke-opacity="0.14"/>` : ""}
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="var(--card-background-color, #fff)"/>
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="${accent}" fill-opacity="${active ? 0.1 : 0.04}"/>
        ${rand}
        ${icon}
        <text class="ef-node-main${klein ? " klein" : ""}" x="${cx}" y="${cy + (klein ? 10 : 12)}" text-anchor="middle" fill="var(--primary-text-color)">${mainText}</text>
        ${subText ? `<text class="ef-node-sub" x="${cx}" y="${cy + (klein ? 23 : 27)}" text-anchor="middle" fill="${subColor || "var(--secondary-text-color)"}">${subText}</text>` : ""}
        <text class="ef-node-title" x="${cx}" y="${titleY}" text-anchor="middle" fill="var(--secondary-text-color)">${title}</text>
      </g>`;
    };

    // PV
    const pvNode = node(positions.pv, ICON_PATHS.solar, "Photovoltaik", `${fmtDe(pv, 2)} kW`, "", "#FFC107", pv > 0.02, ids.pvEntity);

    // Battery — Rand zeigt den Ladestand, Unterzeile Lade-/Entladeleistung
    const soc = socVal != null && isFinite(Number(socVal)) ? Number(socVal) : null;
    // Gerundet wie in der Werte-Ansicht — der Sensor liefert auch 67.300003
    let batMain = soc != null ? `${Math.round(soc)} %` : "—";
    let batSub = "Idle";
    let batAccent = "#9E9E9E";
    if (batCharge > 0.02) {
      batSub = `↓ ${fmtDe(batCharge, 2)} kW`;
      batAccent = "#4CAF50";
    } else if (batDischarge > 0.02) {
      batSub = `↑ ${fmtDe(batDischarge, 2)} kW`;
      batAccent = "#FF9800";
    }
    const batAktiv = batCharge > 0.02 || batDischarge > 0.02;
    const batNode = node(positions.bat, ICON_PATHS.battery, "Batterie", batMain, batSub, batAccent, batAktiv, ids.batEntity,
                         { subColor: batAktiv ? batAccent : null,
                           ring: soc != null ? [{ anteil: soc / 100, color: batAccent }] : null });

    // House — Rand zeigt, woher der Verbrauch gerade kommt. Geht die Bilanz
    // nicht auf (Werte aus verschiedenen Sekunden), bleibt ein Teil blass:
    // eine Herkunft, die die Messung nicht hergibt, wird nicht erfunden.
    const hausRing = haus > 0.02 ? [
      { anteil: pvToHaus / haus, color: "#FFC107" },
      ...(autoAn ? [{ anteil: hausFromAuto / haus, color: AUTO_FARBE }] : []),
      { anteil: hausFromBat / haus, color: "#FF9800" },
      { anteil: hausFromGrid / haus, color: "#F44336" },
    ] : null;
    // Auf 0 begrenzt (bilanz_unvollstaendig): Stern wie in der Werte-Ansicht
    // und ein sichtbarer Hinweis im Kreis, denn ein Tooltip erreicht Touch
    // nicht — diese 0 ist eine Grenze, kein Messwert.
    const houseNode = node(positions.house, ICON_PATHS.home, hausGeklemmt ? "Haus *" : "Haus", `${fmtDe(haus, 2)} kW`,
                           hausGeklemmt ? "begrenzt" : "", "#2196F3", haus > 0.02, ids.hausEntity,
                           { ring: hausRing });

    // Grid
    let gridMain = "0 kW";
    let gridSub = "";
    let gridAccent = "#9E9E9E";
    if (gridExport > 0.02) {
      gridMain = `${fmtDe(gridExport, 2)} kW`;
      gridSub = "Einspeisung";
      gridAccent = "#4CAF50";
    } else if (gridImport > 0.02) {
      gridMain = `${fmtDe(gridImport, 2)} kW`;
      gridSub = "Bezug";
      gridAccent = "#F44336";
    }
    const gridAktiv = gridExport > 0.02 || gridImport > 0.02;
    const gridNode = node(positions.grid, ICON_PATHS.grid, "Netz", gridMain, gridSub, gridAccent, gridAktiv, ids.gridEntity,
                          { subColor: gridAktiv ? gridAccent : null });

    // Heizstab — Leistung groß, Wassertemperatur klein darunter (wie die
    // Batterie Ladestand und Leistung zeigt). Antwortet der Ohmpilot nicht,
    // steht ein Strich statt einer 0: nichts zu wissen ist nicht dasselbe
    // wie zu wissen, dass er aus ist.
    const heizNode = heizAn
      ? node(positions.heiz, ICON_PATHS.heizstab, "Heizstab",
             heiz.kw == null ? "—" : `${fmtDe(heizKw, 2)} kW`,
             heiz.tempC == null ? "" : `${fmtDe(heiz.tempC, 0)} °C`,
             "#c62828", heizKw > 0.02, ids.heizEntity)
      : "";

    // Auto — wie der Heizstab: Leistung groß, darunter der Ladestand, der
    // auch als Rand umläuft (wie bei der Batterie). Richtung als Pfeil wie
    // bei der Batterie (↓ lädt, ↑ speist zurück). Ohne Auto blass.
    let autoNode = "";
    if (autoAn) {
      const aSoc = auto.verbunden && auto.soc != null && isFinite(Number(auto.soc)) ? Number(auto.soc) : null;
      const aAktiv = autoCharge > 0.02 || autoDischarge > 0.02;
      const aMain = !auto.verbunden ? "—"
        : autoCharge > 0.02 ? `↓ ${fmtDe(autoCharge, 1)} kW`
        : autoDischarge > 0.02 ? `↑ ${fmtDe(autoDischarge, 1)} kW` : "0 kW";
      const aSub = !auto.verbunden ? "kein Auto" : aSoc != null ? `${Math.round(aSoc)} %` : "";
      autoNode = node(positions.auto, ICON_PATHS.auto, "Auto", aMain, aSub,
                      aAktiv ? AUTO_FARBE : "#9E9E9E", aAktiv, ids.autoEntity,
                      { ring: aSoc != null ? [{ anteil: aSoc / 100, color: aAktiv ? AUTO_FARBE : "#9E9E9E" }] : null });
    }

    // Tageswerte oben links neben der PV — dort laufen keine Leitungen;
    // sitzt dort das Auto, unten links unter dem Netz (ebenfalls frei).
    // Sie kommen aus der Energiebilanz (Bilanztag ab 04:00); fehlt die,
    // bleibt das Feld weg statt Nullen zu zeigen.
    let tagNode = "";
    if (tag) {
      const tw = 176, zh = narrow ? 36 : 24;
      const tx = narrow ? 8 : 28;
      const ty = !autoAn ? (narrow ? 12 : 22) : H - 3 * zh - (narrow ? 2 : 8);
      const zeilen = [
        ["Produktion", tag.pv, "#fbc02d"],
        ["Netzbezug", tag.bezug, "#F44336"],
        ["Einspeisung", tag.export, "#4CAF50"],
      ];
      tagNode = `<g class="ef-tag"><title>Heute seit 04:00 — ein Bilanztag läuft von 04:00 bis 04:00</title>
        ${zeilen.map(([name, wert, farbe], i) => {
          const y = ty + zh * i + zh / 2;
          const zahl = `<tspan class="ef-tag-wert">${wert == null ? "—" : fmtDe(Number(wert), 2)}</tspan><tspan class="ef-tag-einheit" dx="3">kWh</tspan>`;
          // Am Handy ist links neben der PV zu wenig Breite für Name und
          // Wert nebeneinander — der Wert rückt unter den Namen.
          if (narrow) {
            return `<circle cx="${tx + 5}" cy="${y - 7}" r="4" fill="${farbe}"/>
        <text class="ef-tag-name" x="${tx + 15}" y="${y - 3}" fill="var(--secondary-text-color)">${name}</text>
        <text x="${tx + 15}" y="${y + 12}" fill="var(--primary-text-color)">${zahl}</text>`;
          }
          return `<circle cx="${tx + 5}" cy="${y}" r="4.5" fill="${farbe}"/>
        <text class="ef-tag-name" x="${tx + 16}" y="${y + 4.5}" fill="var(--primary-text-color)">${name}</text>
        <text x="${tx + tw}" y="${y + 4.5}" text-anchor="end" fill="var(--primary-text-color)">${zahl}</text>`;
        }).join("")}
      </g>`;
    }

    return `<svg class="energy-flow-svg${narrow ? " narrow" : ""}" viewBox="0 0 ${W} ${H}">
      ${tagNode}
      ${inactiveLines}
      ${activeLines}
      ${pvNode}
      ${batNode}
      ${houseNode}
      ${gridNode}
      ${heizNode}
      ${autoNode}
    </svg>${flussListe ? `<div class="ef-fluesse">${flussListe}</div>` : ""}`;
  }

  // Sonnenauf-/-untergang waren früher Parameter, werden im Diagramm aber
  // nicht mehr gezeichnet — die Nachtgrenzen kommen aus dischargeStartHour
  // und nightEndDecimal. Der Aufrufer braucht sunriseHour weiterhin als
  // Fallback für nightEndDecimal.
  _renderDayNightChart(data, dischargeStartHour, nightEndDecimal) {
    if (!data || data.length === 0) return "<p>Keine Daten verfügbar</p>";

    // Format end-of-night time from decimal hours (e.g. 6.77 → "06:46")
    const fmtDecimal = (dec) => {
      const h = Math.floor(dec);
      const m = Math.round((dec - h) * 60);
      const hh = m === 60 ? h + 1 : h;
      const mm = m === 60 ? 0 : m;
      return `${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}`;
    };
    const nightStart = `${String(dischargeStartHour).padStart(2, "0")}:00`;
    const nightEnd = fmtDecimal(nightEndDecimal);

    // Die frühere Entlade-Schwelle (min_soc/safety_buffer der alten
    // Zustands-Heuristik) ist mit dem Fahrplan entfallen — deshalb gibt es
    // hier keine Limit-Linie und keinen Hinweis darauf mehr.
    const schmal = !!this._narrow;
    // viewBox == Anzeigebreite (siehe _cw()), Schrift also in echten Pixeln.
    const width = this._cw("daynight");
    const height = schmal ? 250 : 330;
    // Am Handy steht die Legende zweizeilig — die Nacht-Beschriftung mit
    // Zeitfenster ist allein schon ~190 px breit.
    const padding = { top: schmal ? 40 : 30, right: schmal ? 10 : 20,
                      bottom: schmal ? 28 : 50, left: schmal ? 32 : 50 };
    const chartW = width - padding.left - padding.right;
    const chartH = height - padding.top - padding.bottom;
    const fsVal = schmal ? 10 : 13;
    const fsAxis = schmal ? 10 : 12;
    const fsDay = schmal ? 11 : 13;
    const fsLegend = schmal ? 11 : 12;
    const allValues = data.flatMap(d => [d.tag, d.nacht]);
    const maxVal = Math.max(...allValues, 1) * 1.1;
    const slotW = chartW / data.length;
    const barW = slotW * 0.35;
    const gap = 2;

    let bars = "";
    data.forEach((d, i) => {
      const slotX = padding.left + i * slotW;

      // Day bar (left, orange)
      const x1 = slotX + (slotW - barW * 2 - gap) / 2;
      const barH1 = (d.tag / maxVal) * chartH;
      const y1 = padding.top + chartH - barH1;
      const x2 = x1 + barW + gap;
      const barH2 = (d.nacht / maxVal) * chartH;
      const y2 = padding.top + chartH - barH2;
      // Gleich hohe Balken: die zweite Zahl eine Zeile hoeher setzen, sonst
      // ueberschreiben sich die beiden bei schmaler Karte.
      const dyNacht = (schmal && d.nacht > 0 && Math.abs(y1 - y2) < fsVal + 4) ? -(fsVal + 4) : 0;
      bars += `<rect x="${x1}" y="${y1}" width="${barW}" height="${barH1}" fill="#FF9800" rx="3">
        <title>${d.label} Tag-Verbrauch (Rest des Tages außerhalb der Nachtperiode): ${fmtDe(d.tag, 2)} kWh</title>
      </rect>`;
      if (d.tag > 0) {
        bars += `<text x="${x1 + barW/2}" y="${y1 - 4}" text-anchor="middle" font-size="${fsVal}" fill="var(--primary-text-color)">${fmtDe(d.tag, 1)}</text>`;
      }

      // Night bar (right)
      bars += `<rect x="${x2}" y="${y2}" width="${barW}" height="${barH2}" fill="#2196F3" rx="3">
        <title>${d.label} Nacht-Verbrauch (${nightStart} → ${nightEnd} Folgetag): ${fmtDe(d.nacht, 2)} kWh</title>
      </rect>`;
      if (d.nacht > 0) {
        bars += `<text x="${x2 + barW/2}" y="${y2 - 4 + dyNacht}" text-anchor="middle" font-size="${fsVal}" fill="var(--primary-text-color)">${fmtDe(d.nacht, 1)}</text>`;
      }

      // Day label centered under the group
      bars += `<text x="${slotX + slotW/2}" y="${height - 8}" text-anchor="middle" font-size="${fsDay}" fill="var(--secondary-text-color)">${d.label}</text>`;
    });

    // Y-axis grid + label
    let yLines = `<text x="${padding.left - (schmal ? 26 : 36)}" y="${padding.top - 8}" font-size="${fsAxis}" fill="var(--secondary-text-color)">kWh</text>`;
    const stufen = schmal ? 2 : 4;
    for (let i = 0; i <= stufen; i++) {
      const y = padding.top + (chartH / stufen) * i;
      const val = fmtDe(maxVal * (stufen - i) / stufen, 1);
      yLines += `<line x1="${padding.left}" y1="${y}" x2="${width - padding.right}" y2="${y}" stroke="var(--divider-color)" stroke-dasharray="4"/>`;
      yLines += `<text x="${padding.left - 5}" y="${y + 4}" text-anchor="end" font-size="${fsAxis}" fill="var(--secondary-text-color)">${val}</text>`;
    }

    // Legende: am Handy zwei Zeilen, sonst eine.
    const lx = padding.left;
    const ly1 = schmal ? 12 : 14;
    const ly2 = schmal ? 28 : 14;
    const nachtX = schmal ? lx : lx + 60;
    let legend = `
      <rect x="${lx}" y="${ly1 - 8}" width="9" height="9" fill="#FF9800" rx="2"/>
      <text x="${lx + 13}" y="${ly1}" font-size="${fsLegend}" fill="var(--primary-text-color)">Tag</text>
      <rect x="${nachtX}" y="${ly2 - 8}" width="9" height="9" fill="#2196F3" rx="2"/>
      <text x="${nachtX + 13}" y="${ly2}" font-size="${fsLegend}" fill="var(--primary-text-color)">Nacht (${nightStart} → ${nightEnd} Folgetag)</text>`;

    return `<svg data-cw="daynight" viewBox="0 0 ${width} ${height}" style="width:100%;height:auto;">${yLines}${bars}${legend}</svg>`;
  }

  _renderConsumptionProfileStatus(profilState) {
    const attrs = profilState?.attributes || {};
    const statsCount = attrs.stats_count ?? 0;
    const lookback = attrs.lookback_weeks ?? this._config?.lookback_weeks ?? "?";
    const lastRefresh = attrs.last_refresh;
    const durationMs = attrs.last_duration_ms;

    const fmtRefresh = (iso) => {
      if (!iso) return "noch nie";
      try {
        return new Date(iso).toLocaleString("de-DE", {
          day: "2-digit", month: "2-digit", year: "numeric",
          hour: "2-digit", minute: "2-digit", second: "2-digit",
        });
      } catch { return "---"; }
    };

    let resultBanner = "";
    const r = this._profileRefreshResult;
    if (r) {
      if (r.success) {
        const dur = r.duration_ms != null ? `${fmtDe(r.duration_ms / 1000, 1)} s` : "";
        const cnt = r.stats_count != null ? `${r.stats_count} Datenpunkte` : "";
        const parts = [cnt, dur].filter(Boolean).join(", ");
        resultBanner = `<div class="inverter-test-result success" style="margin-top:8px">
          <ha-icon icon="mdi:check-circle"></ha-icon> Verbrauchsprofil aktualisiert${parts ? ` (${parts})` : ""}.
        </div>`;
      } else if (r.busy) {
        resultBanner = `<div class="inverter-test-result error" style="margin-top:8px">
          <ha-icon icon="mdi:timer-sand"></ha-icon> Eine Neuberechnung läuft bereits — bitte kurz warten.
        </div>`;
      } else {
        resultBanner = `<div class="inverter-test-result error" style="margin-top:8px">
          <ha-icon icon="mdi:alert-circle"></ha-icon> ${this._escapeHtml(r.error || "Neuberechnung fehlgeschlagen.")}
        </div>`;
      }
    }

    const running = this._profileRefreshing;
    const btnLabel = running ? "Wird neu berechnet…" : "Verbrauchsprofil neu berechnen";
    const durationHint = durationMs != null ? ` · letzte Dauer: ${fmtDe(durationMs / 1000, 1)} s` : "";

    return `
      <div style="margin-top:12px;padding:12px;background:var(--secondary-background-color);border-radius:8px">
        <div style="display:flex;flex-wrap:wrap;gap:12px 24px;font-size:13px;color:var(--secondary-text-color)">
          <div><strong style="color:var(--primary-text-color)">Datenpunkte:</strong> ${statsCount}</div>
          <div><strong style="color:var(--primary-text-color)">Fenster:</strong> ${lookback} Wochen (laut gespeicherter Konfig)</div>
          <div><strong style="color:var(--primary-text-color)">Letzte Berechnung:</strong> ${fmtRefresh(lastRefresh)}${durationHint}</div>
        </div>
        <div style="margin-top:10px;display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <button data-action="refresh-consumption-profile"
            ${running ? "disabled" : ""}
            style="padding:8px 14px;border-radius:8px;border:none;cursor:${running ? "default" : "pointer"};
              background:var(--primary-color,#03a9f4);color:#fff;font-size:14px;font-weight:500;
              opacity:${running ? "0.6" : "1"};display:inline-flex;align-items:center;gap:8px">
            ${running
              ? `<div class="manual-spinner" style="width:14px;height:14px;border-width:2px"></div>`
              : `<ha-icon icon="mdi:refresh" style="--mdc-icon-size:18px"></ha-icon>`}
            <span>${btnLabel}</span>
          </button>
          <span style="font-size:12px;color:var(--secondary-text-color)">
            Liest die Verbrauchsstatistik der letzten ${lookback} Wochen aus dem Recorder neu ein.
          </span>
        </div>
        ${resultBanner}
      </div>`;
  }

  _renderLineChart(datasets, highlightIndex = 0) {
    if (!datasets || datasets.length === 0) return "<p>Keine Daten verfügbar</p>";
    const schmal = !!this._narrow;
    // viewBox == Anzeigebreite, damit die Schrift in Pixeln stimmt (_cw()).
    const width = this._cw("line");
    const height = schmal ? 290 : 340;
    const padding = { top: schmal ? 14 : 20, right: schmal ? 10 : 20,
                      bottom: schmal ? 78 : 80, left: schmal ? 34 : 55 };
    const chartW = width - padding.left - padding.right;
    const chartH = height - padding.top - padding.bottom;
    const fsAxis = schmal ? 10 : 12;
    const fsLegend = schmal ? 11 : 12;
    const allVals = datasets.flatMap(ds => ds.data);
    const maxVal = Math.max(...allVals, 0.1) * 1.1;

    // Y-axis grid
    let yLines = "";
    const stufen = schmal ? 2 : 4;
    for (let i = 0; i <= stufen; i++) {
      const y = padding.top + (chartH / stufen) * i;
      const val = fmtDe(maxVal * (stufen - i) / stufen, 1);
      yLines += `<line x1="${padding.left}" y1="${y}" x2="${width - padding.right}" y2="${y}" stroke="var(--divider-color)" stroke-dasharray="4"/>`;
      yLines += `<text x="${padding.left - 5}" y="${y + 4}" text-anchor="end" font-size="${fsAxis}" fill="var(--secondary-text-color)">${val}</text>`;
    }

    // X-Achse — am Handy alle 6 h, sonst alle 3 h: mehr Marken haetten bei
    // ~300 px Breite keinen Platz mehr zwischen den Beschriftungen.
    let xLabels = "";
    const stepH = schmal ? 6 : 3;
    for (let h = 0; h < 24; h += stepH) {
      const x = padding.left + (h / 23) * chartW;
      xLabels += `<text x="${x}" y="${padding.top + chartH + 15}" text-anchor="middle" font-size="${fsAxis}" fill="var(--secondary-text-color)">${h}:00</text>`;
    }

    // Weekday colors (7 distinct colors)
    const weekdayColors = ["#4CAF50", "#2196F3", "#FF9800", "#9C27B0", "#F44336", "#00BCD4", "#FF5722"];

    // All lines as hoverable groups
    let allLines = "";
    datasets.forEach((ds, idx) => {
      const color = weekdayColors[idx % weekdayColors.length];
      const isHighlight = idx === highlightIndex;
      let pts = "";
      let areaPts = `${padding.left},${padding.top + chartH} `;
      ds.data.forEach((val, i) => {
        const x = padding.left + (i / 23) * chartW;
        const y = padding.top + chartH - (val / maxVal) * chartH;
        pts += `${x},${y} `;
        areaPts += `${x},${y} `;
      });
      areaPts += `${padding.left + chartW},${padding.top + chartH}`;

      // Die nicht hervorgehobenen Linien lagen bei stroke-width 1 und 0.3
      // Deckkraft — nach der alten viewBox-Stauchung real 0,4 px und damit
      // unsichtbar. Jetzt echte Pixel, am Handy einen Hauch kraeftiger.
      const baseOpacity = isHighlight ? "1" : (schmal ? "0.4" : "0.3");
      const baseSw = isHighlight ? "2.5" : (schmal ? "1.4" : "1");
      allLines += `<g class="wl${isHighlight ? " wl-today" : ""}" data-idx="${idx}">`;
      // Invisible wide hit area for easier hover/touch
      allLines += `<polyline points="${pts}" fill="none" stroke="transparent" stroke-width="16" style="pointer-events:stroke"/>`;
      // Area fill (visible on highlight or hover)
      allLines += `<polygon class="wl-area" points="${areaPts}" fill="${color}" opacity="${isHighlight ? '0.12' : '0'}"/>`;
      // Visible line
      allLines += `<polyline class="wl-line" points="${pts}" fill="none" stroke="${color}" stroke-width="${baseSw}" opacity="${baseOpacity}"/>`;
      allLines += `</g>`;
    });

    // Legende — zwei Reihen. Die Flaeche je Eintrag ist zugleich das
    // Tipp-Ziel: ein Tipp hebt den Wochentag hervor (auf dem Handy gibt es
    // kein Hover, das war vorher die einzige Bedienung).
    let legend = "";
    const legendRow1Y = padding.top + chartH + (schmal ? 38 : 40);
    const legendRow2Y = legendRow1Y + (schmal ? 26 : 22);
    const itemsPerRow = 4;
    const legendItemW = chartW / itemsPerRow;
    datasets.forEach((ds, idx) => {
      const row = Math.floor(idx / itemsPerRow);
      const col = idx % itemsPerRow;
      const lx = padding.left + col * legendItemW;
      const ly = row === 0 ? legendRow1Y : legendRow2Y;
      const isHighlight = idx === highlightIndex;
      const color = weekdayColors[idx % weekdayColors.length];
      const fw = isHighlight ? "bold" : "normal";
      const opacity = isHighlight ? "1" : "0.6";
      const sw = isHighlight ? "2.5" : "1.5";
      const trefferH = schmal ? 30 : 22;
      legend += `<g class="wl-legend" data-idx="${idx}" style="cursor:pointer">`;
      // Invisible wider hit area for easier hover/touch
      legend += `<rect x="${lx - 4}" y="${ly - trefferH / 2 - 4}" width="${legendItemW}" height="${trefferH}" fill="transparent"/>`;
      legend += `<line x1="${lx}" y1="${ly - 4}" x2="${lx + 16}" y2="${ly - 4}" stroke="${color}" stroke-width="${sw}" opacity="${opacity}"/>`;
      legend += `<text x="${lx + 20}" y="${ly}" font-size="${fsLegend}" font-weight="${fw}" fill="var(--primary-text-color)" opacity="${opacity}">${ds.label}</text>`;
      legend += `</g>`;
    });

    return `<svg data-cw="line" viewBox="0 0 ${width} ${height}" style="width:100%;height:auto;">
      <style>
        .wl { cursor: pointer; }
        .wl.wl-legend-hover .wl-line { stroke-width: 2.5 !important; opacity: 1 !important; }
        .wl.wl-legend-hover .wl-area { opacity: 0.12 !important; }
        svg:has(.wl-legend-hover) .wl:not(.wl-legend-hover):not(.wl-today) .wl-line { opacity: 0.12 !important; }
        svg:has(.wl-legend-hover) .wl-today:not(.wl-legend-hover) .wl-line { opacity: 0.4 !important; }
        @media (hover: hover) {
          .wl:hover .wl-line { stroke-width: 2.5 !important; opacity: 1 !important; }
          .wl:hover .wl-area { opacity: 0.12 !important; }
          svg:has(.wl:hover) .wl:not(:hover):not(.wl-today) .wl-line { opacity: 0.12 !important; }
          svg:has(.wl:hover) .wl-today:not(:hover) .wl-line { opacity: 0.4 !important; }
        }
      </style>
      ${yLines}
      ${allLines}
      ${xLabels}
      ${legend}
    </svg>`;
  }


  _renderJobStatusLine(decisionState, profilState) {
    // Letzte Laufzeiten der vier Jobs; rot, wenn ein Job deutlich länger als
    // sein Takt nicht gelaufen ist (Fahrplan 1 min, Steuerung 30 s,
    // Verbrauchsprofil 15 min, PeakShare-Cache bis 6 h frisch).
    const now = Date.now();
    const ageSec = (iso) => {
      if (!iso) return null;
      const t = new Date(iso).getTime();
      return isNaN(t) ? null : Math.max(0, (now - t) / 1000);
    };
    const fmtClock = (iso) => {
      try { return new Date(iso).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" }); }
      catch { return "---"; }
    };

    const jobs = [];
    const scheduleIso = this._scheduleData?.last_run;
    const scheduleTakt = 60;   // Rechentakt ist fest: jede Minute
    const scheduleAge = ageSec(scheduleIso);
    jobs.push({
      label: "Plan",
      text: scheduleIso ? fmtClock(scheduleIso) : "\u2014",
      stale: scheduleAge != null && scheduleAge > Math.max(scheduleTakt * 2, 180),
      error: !!(this._scheduleData && this._scheduleData.available === false),
      hint: this._scheduleData?.error || "",
    });

    const execIso = decisionState?.attributes?.letzte_aktualisierung;
    const execAge = ageSec(execIso);
    jobs.push({
      label: "Steuerung",
      text: execIso ? fmtClock(execIso) : "\u2014",
      stale: execAge != null && execAge > 90,
    });

    const profilIso = profilState?.attributes?.last_refresh;
    // Der Profil-Takt ist festverdrahtet (15 min) — kein Konfigschlüssel mehr.
    const slowTakt = 15 * 60;
    const profilAge = ageSec(profilIso);
    jobs.push({
      label: "Verbrauchsprofil",
      text: profilIso ? fmtClock(profilIso) : "\u2014",
      stale: profilAge != null && profilAge > slowTakt * 2 + 300,
    });

    if (this._peakshareAktiv()) {
      const ageMin = this._peakshareData?.cache_age_minutes;
      const quelleBedarf = this._config?.eeg_demand_source;
      jobs.push({
        label: quelleBedarf === "openadr" ? "OpenADR"
          : quelleBedarf === "energy_agent" ? "energy agent" : "PeakShare",
        text: ageMin != null ? (ageMin < 60 ? `vor ${ageMin} min` : `vor ${Math.round(ageMin / 60)} h`) : "\u2014",
        stale: ageMin != null && ageMin > 420,
      });
    }

    const span = (j) => {
      const warn = j.error || j.stale;
      if (!warn) return `<span>${j.label}: ${j.text}</span>`;
      // Der Grund stand nur im title-Attribut — am Handy gibt es kein Hover,
      // dort war die Fehlerursache damit unerreichbar. Jetzt antippbar.
      const grund = j.error
        ? `Planfehler: ${this._escapeHtml(j.hint || "unbekannt")}`
        : "Dieser Job l\u00e4uft nicht im erwarteten Takt. Bleibt es dabei, hilft ein Blick ins Protokoll von Home Assistant.";
      return `<span class="info-popup-trigger" style="color:var(--error-color,#db4437);font-weight:600;cursor:pointer">
        <span>${j.label}: ${j.text} \u26A0</span>
        <div class="info-popup"><strong>${j.label}</strong><p>${grund}</p></div>
      </span>`;
    };
    return `<div class="header-timestamps">${jobs.map(span).join("")}</div>`;
  }

  _renderDashboard() {
    const h = this._hass;
    if (!h) return "<p>Lade...</p>";

    // Geldwerte nachziehen, wenn sie älter als eine Minute sind.
    this._ensureBilanz();
    this._ensureKarte("einspeisung");
    this._ensureKarte("bezug");
    this._ensureSpitze();
    // Prognosevergleich nachziehen (nur mit eingeschaltetem Vergleich).
    this._ensurePrognosevergleich();

    // --- Status card ---
    const modeState = this._readState(this._entityIds?.select || "select.eeg_energy_optimizer_optimizer");
    const modeValue = modeState ? modeState.state : "---";
    const modeToggleClass = modeValue === "Ein" ? "ein" : "test";

    const decisionState = this._readState(this._entityIds?.entscheidung || "sensor.eeg_energy_optimizer_entscheidung");

    // Connection lost banner
    if (!decisionState && !modeState) {
      return `<div class="connection-lost">
        <div class="connection-lost-icon">&#9888;</div>
        <h2>Verbindung verloren</h2>
        <p>Warte auf Verbindung zum Home Assistant Server...</p>
        <div class="connection-lost-spinner"></div>
      </div>`;
    }

    // Kurzform der Steuerung ("Laden begrenzt auf 2,0 kW", "Entladung 2,8 kW
    // bis 43 %", "Normalbetrieb", "Anzeige-Modus"). Einzige Stelle im
    // Dashboard, die den Zustand nennt - die Steuerungskarte darunter zeigt
    // nur noch, was daraus folgt.
    const zustand = decisionState?.state || "---";
    const zaGesteuert = decisionState?.attributes?.gesteuert === true;
    const zaAnzeige = !zaGesteuert || decisionState?.attributes?.modus !== "Ein";
    const zustandBadgeClass = zaAnzeige ? "gray" :
      (zustand.startsWith("Einspeisung") || zustand.startsWith("Entladung")) ? "orange" :
      zustand.startsWith("Laden") ? "blue" : "green";
    // Gefüllter Punkt = wird gesetzt, offener Punkt = nur gerechnet,
    // Strich = dieser Wechselrichter wird gar nicht gesteuert.
    const zustandSymbol = !zaAnzeige
      ? String.fromCharCode(0x25CF) + " "
      : zaGesteuert ? String.fromCharCode(0x25CB) + " " : String.fromCharCode(0x2014) + " ";

    // --- Metrics ---
    const socSensor = this._config?.battery_soc_sensor;
    const socVal = socSensor ? this._readFloat(socSensor) : null;
    const socText = socVal != null ? `${Math.round(socVal)}` : (socSensor ? "---" : "Nicht konfiguriert");

    // --- PV forecast: read from original Solcast/Forecast.Solar sensors ---
    const forecastTomorrowId = this._config?.forecast_tomorrow_entity || "";

    // Derive prefix from configured sensors
    // Solcast new: "sensor.solcast_pv_forecast_prognose_morgen" → prefix "sensor.solcast_pv_forecast_prognose_"
    // Solcast old: "sensor.solcast_pv_forecast_prognose_fuer_morgen" → prefix "sensor.solcast_pv_forecast_prognose_fuer_"
    // Forecast.Solar: "sensor.energy_production_tomorrow" → prefix "sensor.energy_production_"
    let solcastPrefix = "";
    let forecastSolarPrefix = "";
    if (forecastTomorrowId.includes("solcast")) {
      solcastPrefix = forecastTomorrowId.replace(/morgen$/, "");
      // If old "fuer_" prefix doesn't find tag sensors, try without "fuer_"
      const states = this._hass?.states || {};
      if (solcastPrefix.endsWith("fuer_") && !states[solcastPrefix + "tag_3"]) {
        solcastPrefix = solcastPrefix.replace(/fuer_$/, "");
      }
    } else if (forecastTomorrowId.includes("energy_production")) {
      forecastSolarPrefix = forecastTomorrowId.replace(/tomorrow$/, "");
    }

    // Eigene Berechnung: keine fremden Tagessensoren — die sieben
    // Tagessummen hängen als Attribut am eigenen Sensor „PV-Prognose heute".
    const eigenState = this._config?.forecast_source === "eigen"
      ? this._readState(this._entityIds?.pv_heute || "sensor.eeg_energy_optimizer_pv_prognose_heute")
      : null;
    const eigenTage = Array.isArray(eigenState?.attributes?.tage_kwh)
      ? eigenState.attributes.tage_kwh.map((v) => Number(v) || 0)
      : null;

    // PV total today — prefer configured sensor, then auto-detect
    let pvHeute = null;
    if (eigenTage) {
      pvHeute = eigenTage[0];
    } else if (this._config?.forecast_today_entity) {
      pvHeute = this._readFloat(this._config.forecast_today_entity);
    }
    if (pvHeute == null && solcastPrefix) {
      pvHeute = this._readFloat(solcastPrefix + "heute");
    } else if (pvHeute == null && forecastSolarPrefix) {
      pvHeute = this._readFloat(forecastSolarPrefix + "today");
    }
    if (pvHeute == null) {
      pvHeute = this._readFloat(this._entityIds?.pv_heute || "sensor.eeg_energy_optimizer_pv_prognose_heute");
    }

    // PV tomorrow
    let pvMorgen = null;
    if (eigenTage) {
      pvMorgen = eigenTage[1] ?? null;
    } else if (solcastPrefix) {
      pvMorgen = this._readFloat(solcastPrefix + "morgen");
    } else if (forecastSolarPrefix) {
      pvMorgen = this._readFloat(forecastSolarPrefix + "tomorrow");
    }
    if (pvMorgen == null) {
      pvMorgen = this._readFloat(this._entityIds?.pv_morgen || "sensor.eeg_energy_optimizer_pv_prognose_morgen");
    }

    // 7-day PV forecast array — prefer configured sensors, then auto-detect from prefix
    const _pvDay = (dayNum) => {
      if (eigenTage) return eigenTage[dayNum - 1] || 0;
      const cfgKey = `forecast_day${dayNum}_entity`;
      if (this._config?.[cfgKey]) return this._readFloat(this._config[cfgKey]) || 0;
      if (solcastPrefix) return this._readFloat(solcastPrefix + `tag_${dayNum}`) || 0;
      return 0;
    };
    const pvWeek = [
      pvHeute || 0,
      pvMorgen || 0,
      _pvDay(3), _pvDay(4), _pvDay(5), _pvDay(6), _pvDay(7),
    ];

    // --- 7-day forecast chart ---
    const forecastSensors = [
      this._entityIds?.prognose_heute || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_heute",
      this._entityIds?.prognose_morgen || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_morgen",
      this._entityIds?.prognose_tag2 || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_2",
      this._entityIds?.prognose_tag3 || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_3",
      this._entityIds?.prognose_tag4 || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_4",
      this._entityIds?.prognose_tag5 || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_5",
      this._entityIds?.prognose_tag6 || "sensor.eeg_energy_optimizer_tagesverbrauchsprognose_tag_6",
    ];
    const today = new Date();
    const forecastData = forecastSensors.map((eid, i) => {
      let val;
      if (i === 0) {
        // Today: use full-day total from attribute instead of remaining
        const s = this._readState(eid);
        val = s?.attributes?.tagesverbrauch_gesamt_kwh != null
          ? Number(s.attributes.tagesverbrauch_gesamt_kwh) : this._readFloat(eid);
      } else {
        val = this._readFloat(eid);
      }
      let label;
      if (i === 0) label = "Heute";
      else if (i === 1) label = "Morgen";
      else {
        const d = new Date(today);
        d.setDate(d.getDate() + i);
        label = this._getWeekdayShort(d);
      }
      return { label, value: val || 0 };
    });

    // --- PV forecast data for grouped bar chart (all 7 days if Solcast) ---
    const pvForecastData = forecastData.map((d, i) => {
      return { label: d.label, value: pvWeek[i] || 0 };
    });
    // Prognosevergleich: die mitlaufende Quelle als dritte Balkenreihe.
    const vglWoche = this._config?.pv_prognose_vergleich ? this._vergleichWoche() : null;
    const pvVergleichData = vglWoche
      ? forecastData.map((d, i) => ({ label: d.label, value: vglWoche.werte[i] || 0 }))
      : null;
    const pvLegende = vglWoche
      ? [FORECAST_LABELS[this._config?.forecast_source] || "PV-Prognose", vglWoche.label]
      : null;
    const _solcastDay37Missing = solcastPrefix && pvWeek.slice(2).every(v => v === 0);

    // --- Hourly profile chart (all weekdays) ---
    const profilState = this._readState(this._entityIds?.verbrauchsprofil || "sensor.eeg_energy_optimizer_verbrauchsprofil");
    const dayKey = this._getWeekdayKey(today);
    const weekdayKeys = ["mo", "di", "mi", "do", "fr", "sa", "so"];
    const weekdayLabels = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
    const weekdayDatasets = [];
    weekdayKeys.forEach((key, idx) => {
      const watts = profilState?.attributes?.[`${key}_watts`];
      if (watts && Array.isArray(watts) && watts.length === 24) {
        weekdayDatasets.push({
          data: watts.map(w => w / 1000),
          label: weekdayLabels[idx],
          key: key
        });
      }
    });
    const highlightIdx = weekdayDatasets.findIndex(ds => ds.key === dayKey);

    // --- Day/Night dataset for the alternative chart variant ---
    // sunrise_hour trägt nur noch den Fallback für nightEndDecimal.
    const sunriseHour = Number(profilState?.attributes?.sunrise_hour ?? 6);
    const dischargeStartHour = Number(profilState?.attributes?.discharge_start_hour
      ?? (this._config?.discharge_a_start_time
        ? parseInt(String(this._config.discharge_a_start_time).split(":")[0], 10)
        : 20));
    const nightEndDecimal = Number(profilState?.attributes?.night_end_decimal
      ?? (sunriseHour + 1));
    const daynightData = weekdayKeys.map((key, idx) => ({
      key,
      label: weekdayLabels[idx],
      tag: Number(profilState?.attributes?.[`${key}_tag_kwh`] ?? 0),
      nacht: Number(profilState?.attributes?.[`${key}_nacht_kwh`] ?? 0),
    }));

    const narrowClass = this._narrow ? " narrow" : "";

    // --- Live values for header card ---
    // EIN Zeitstand für die ganze Karte. PV, Batterie, Netz und Heizstab
    // hängen als Attribute am Hausverbrauchs-Sensor, der sie in einem Zug
    // liest — die vier Einzelsensoren dagegen aktualisieren in
    // verschiedenen Takten (Heizstab alle 10 s per Push, der Rest alle
    // 30 s). Gemischt ergab das eine Karte, deren Werte einander
    // widersprachen: an der Anlage Grünbach am 14.09.2026 in 72 % der
    // Momente, mit Abweichungen bis 5 kW — PV 5,18 kW neben Batterie
    // 1,77 + Netz 0,72 + Haus 0,00 + Heizstab 0,00. Jeder Wert stimmte,
    // nur galten sie nie gleichzeitig.
    const hausEntity = this._entityIds?.hausverbrauch
      || "sensor.eeg_energy_optimizer_hausverbrauch";
    const hausAttr = this._readState(hausEntity)?.attributes || {};
    // Fallback auf die Einzelsensoren, solange die Attribute fehlen (erster
    // Lauf nach dem Start, ältere Integration).
    const einZeitstand = hausAttr.pv_leistung_kw != null;
    const pvKw = einZeitstand ? Number(hausAttr.pv_leistung_kw)
      : (this._readFloat("sensor.eeg_energy_optimizer_pv_leistung") || 0);
    const batKw = einZeitstand ? Number(hausAttr.batterie_leistung_kw)
      : (this._readFloat("sensor.eeg_energy_optimizer_batterieleistung") || 0);
    let gridKw = einZeitstand ? Number(hausAttr.netz_leistung_kw)
      : (this._readFloat("sensor.eeg_energy_optimizer_netzleistung") || 0);
    const hausKw = this._readFloat(hausEntity) || 0;
    // Geht die Bilanz nicht auf, wurde der Hausverbrauch auf 0 begrenzt —
    // die Karte sagt das, statt eine glatte Null als Messwert auszugeben.
    const hausGeklemmt = hausAttr.bilanz_unvollstaendig === true;
    // Heizstab: eigene Größe neben dem Hausverbrauch, der ihn herausrechnet.
    // Die Zahl kommt aus demselben Zeitstand wie der Rest; ob überhaupt ein
    // Messwert da ist, sagt der Live-Sensor (null = „Ohmpilot antwortet
    // nicht"). Die entity_id kommt aus der Registry, weil HA sie aus dem
    // Anzeigenamen bildet.
    const heizAktiv = !!this._config?.heizstab_enabled;
    const heizEntity = this._entityIds?.heizstab_leistung
      || "sensor.eeg_energy_optimizer_heizstab_leistung";
    const heizMesswert = heizAktiv ? this._readFloat(heizEntity) : null;
    const heizKw = !heizAktiv || heizMesswert == null ? null
      : (hausAttr.heizstab_leistung_kw != null
        ? Number(hausAttr.heizstab_leistung_kw) : heizMesswert);
    const heizTempC = heizAktiv
      ? this._readFloat(this._entityIds?.heizstab_temperatur
        || "sensor.eeg_energy_optimizer_heizstab_temperatur")
      : null;
    const batLabel = batKw >= 0 ? "Ladung" : "Entladung";
    const batColor = "val-orange";
    const gridLabel = gridKw >= 0 ? "Einspeisung" : "Bezug";
    const gridColor = gridKw >= 0 ? "val-green" : "val-red";
    const socColor = socVal == null ? "" : socVal > 50 ? "val-green" : socVal >= 25 ? "val-orange" : "val-red";

    // Entity IDs for clickable live values — all our own calculated sensors
    const pvEntity = "sensor.eeg_energy_optimizer_pv_leistung";
    const batEntity = "sensor.eeg_energy_optimizer_batterieleistung";
    const gridEntity = "sensor.eeg_energy_optimizer_netzleistung";
    const socEntity = this._config?.battery_soc_sensor || "";

    return `
      <div class="dashboard-grid${narrowClass}">
        <!-- Header Card: Live Values Grid OR Energy Flow + Mode Toggle + Timestamps -->
        <div class="card header-card">
          <div class="header-card-top">
            <h3 class="status-card-title" style="margin:0;display:flex;align-items:center;gap:8px;flex:1;min-width:0">
              <ha-icon icon="mdi:pulse" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);flex-shrink:0"></ha-icon>
              <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">Status</span>
            </h3>
            <div class="status-view-pills">
              <button class="view-pill ${this._statusViewVariant === "values" ? "active" : ""}" data-action="set-status-view" data-variant="values" title="Werte-Anzeige">
                <ha-icon icon="mdi:view-grid-outline" style="--mdc-icon-size:16px"></ha-icon>
              </button>
              <button class="view-pill ${this._statusViewVariant === "flow" ? "active" : ""}" data-action="set-status-view" data-variant="flow" title="Energieflu\u00dfdiagramm">
                <ha-icon icon="mdi:transit-connection-variant" style="--mdc-icon-size:16px"></ha-icon>
              </button>
            </div>
            <div class="header-mode-toggle">
              <div class="mode-toggle ${modeToggleClass}" data-action="toggle-mode">
                <div class="toggle-knob"></div>
              </div>
              <span class="mode-toggle-label">${modeValue === "Ein" ? "Ein" : "Aus"}</span>
            </div>
            ${this._renderOverrideButtons()}
          </div>
          ${this._renderOverrideBanner()}
          ${this._statusViewVariant === "flow"
            ? this._renderEnergyFlow(pvKw, batKw, gridKw, hausKw, socVal,
                {pvEntity, batEntity, gridEntity, hausEntity, socEntity, heizEntity,
                 autoEntity: this._entityIds?.auto_ladeleistung || this._entityIds?.auto_status},
                heizAktiv ? { kw: heizKw, tempC: heizTempC } : null, hausGeklemmt,
                // Aus demselben Attributsatz wie die Leistungen (ein Zeitpunkt)
                hausAttr.tag_pv_kwh != null
                  ? { pv: hausAttr.tag_pv_kwh, bezug: hausAttr.tag_bezug_kwh, export: hausAttr.tag_export_kwh }
                  : null,
                this._autoFluss(hausAttr))
            : `<div class="header-grid">
                <div class="hlv${pvEntity ? " hlv-clickable" : ""}" ${pvEntity ? `data-action="show-entity" data-entity="${pvEntity}"` : ""}><span class="hlv-label">PV</span><span class="hlv-val val-green">${fmtDe(pvKw, 2)} kW</span></div>
                <div class="hlv${batEntity ? " hlv-clickable" : ""}" ${batEntity ? `data-action="show-entity" data-entity="${batEntity}"` : ""}><span class="hlv-label">Batterie</span><span class="hlv-val ${batColor}">${fmtDe(Math.abs(batKw), 2)} kW <small>(${batLabel})</small></span></div>
                <div class="hlv${socEntity ? " hlv-clickable" : ""}" ${socEntity ? `data-action="show-entity" data-entity="${socEntity}"` : ""}><span class="hlv-label">SOC</span><span class="hlv-val ${socColor}">${socText}%</span></div>
                <div class="hlv${gridEntity ? " hlv-clickable" : ""}" ${gridEntity ? `data-action="show-entity" data-entity="${gridEntity}"` : ""}><span class="hlv-label">Netz</span><span class="hlv-val ${gridColor}">${fmtDe(Math.abs(gridKw), 2)} kW <small>(${gridLabel})</small></span></div>
                <div class="hlv hlv-clickable" data-action="show-entity" data-entity="${hausEntity}"${hausGeklemmt ? ` title="Die Leistungsbilanz geht gerade nicht auf — die Messwerte des Wechselrichters stammen aus verschiedenen Sekunden. Der Hausverbrauch ist deshalb auf 0 kW begrenzt."` : ""}><span class="hlv-label">Haus${hausGeklemmt ? " *" : ""}</span><span class="hlv-val val-blue">${fmtDe(hausKw, 2)} kW</span></div>
                ${heizAktiv ? `<div class="hlv hlv-clickable" data-action="show-entity" data-entity="${heizEntity}"><span class="hlv-label">Heizstab</span><span class="hlv-val ${heizKw == null ? "" : "val-heiz"}">${heizKw == null ? "\u2014" : `${fmtDe(heizKw, 2)} kW`}${heizTempC == null ? "" : ` <small>(${fmtDe(heizTempC, 0)} °C)</small>`}</span></div>` : ""}
                ${this._autoHlv(hausAttr)}
              </div>`}
          <div style="margin-top:12px">
            <span class="status-indicator ${zustandBadgeClass}" style="display:inline-block">${zustandSymbol}${this._escapeHtml(zustand)}</span>
            ${this._renderSteuerungZeilen(decisionState)}
            ${this._renderAutoZeile()}
            ${this._renderSpitzeZeile()}
          </div>
          ${this._istStartphase(decisionState) ? "" : this._renderJobStatusLine(decisionState, profilState)}
        </div>


        <!-- Optimierungsplan (der einzige Aktor) -->
        ${!this._zeigt("plan") ? "" : `
        <div class="card">
          <div data-action="toggle-schedule" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none">
            <h3 style="margin:0">
              <ha-icon icon="mdi:chart-timeline-variant" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
              Optimierungsplan
            </h3>
            <ha-icon icon="mdi:chevron-${this._scheduleOpen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color)"></ha-icon>
          </div>
          ${this._scheduleOpen ? this._renderSchedule() : ""}
        </div>`}

        <!-- Was die PV gebracht hat: Rückblick auf Gemessenes -->
        ${this._zeigt("bilanz") ? this._renderBilanzKarte() : ""}

        <!-- Einspeisung: was ins Netz ging, woher, und wer es genommen hat -->
        ${this._zeigt("einspeisung") ? this._renderEinspeisungKarte() : ""}

        <!-- Bezug: was aus dem Netz kam und was es gekostet hat -->
        ${this._zeigt("bezug") ? this._renderBezugKarte() : ""}

        <!-- Bezugsspitze & Spitzenkappung: Monatsspitze, laufende
             Viertelstunde, Tagesspitzen und was die Kappung gerade tut -->
        ${this._zeigt("spitze") ? this._renderSpitzeKarte() : ""}

        <!-- Optimierungsgewinn: was die Optimierung gegenüber Standardbetrieb bringt -->
        ${this._zeigt("gewinn") ? this._renderGewinnKarte() : ""}
        ${this._zeigt("prognosevergleich") ? this._renderPrognosevergleichKarte() : ""}


        <!-- Charts (or loading hint if no consumption data yet) -->
        ${!this._zeigt("prognose") && !this._zeigt("profil") ? "" : (profilState?.attributes?.stats_count || 0) === 0 ? `
        <div class="card" style="text-align:center;padding:32px">
          <ha-icon icon="mdi:chart-line" style="--mdc-icon-size:48px;color:var(--secondary-text-color);opacity:0.5"></ha-icon>
          <h3 style="margin:16px 0 8px;color:var(--secondary-text-color)">Verbrauchsdaten werden berechnet...</h3>
          <p style="color:var(--secondary-text-color);font-size:14px;margin:0">
            Die historischen Verbrauchsdaten werden aus deinen Sensoren berechnet. Das dauert beim ersten Start üblicherweise unter zwei Minuten. Ohne vorhandene Sensor-Historie füllt sich das Profil erst nach und nach — die Anzeige aktualisiert sich automatisch.
          </p>
        </div>
        ` : `
        <!-- 7-Day Forecast Chart -->
        ${!this._zeigt("prognose") ? "" : `
        <div class="card chart-card">
          <div data-action="toggle-forecast" style="display:flex;justify-content:space-between;align-items:center;gap:8px;cursor:pointer;user-select:none">
          <h3 class="status-card-title" style="margin:0;flex:1;min-width:0">
            <ha-icon icon="mdi:chart-bar" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);flex-shrink:0"></ha-icon>
            <span>Energieprognose (7 Tage)</span>
            <span class="info-popup-trigger">
              <ha-icon icon="mdi:information-outline" style="--mdc-icon-size:18px;color:var(--secondary-text-color);cursor:pointer"></ha-icon>
              <div class="info-popup">
                <strong>Energieprognose</strong>
                <p>Das Diagramm zeigt f\u00fcr die n\u00e4chsten 7 Tage den durchschnittlichen Energieverbrauch sowie den von der Prognosesoftware gesch\u00e4tzten PV-Ertrag des jeweiligen Tages. Gemittelt wird über zwei Gruppen — Werktage (Mo–Fr) und Wochenende samt Feiertagen — über die letzten Wochen (konfigurierbar, Standard: 4 Wochen). Der höchste Wert je Stunde wird verworfen, damit einmalige Verbräuche wie eine E-Auto-Ladung die Prognose nicht prägen.</p>
              </div>
            </span>
          </h3>
            <ha-icon icon="mdi:chevron-${this._forecastOpen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color);flex-shrink:0"></ha-icon>
          </div>
          ${!this._forecastOpen ? "" : `
          ${this._renderBarChart(forecastData, pvForecastData, pvVergleichData, pvLegende)}
          ${_solcastDay37Missing ? `<p style="margin:8px 0 0;padding:10px 12px;background:var(--warning-color,#ff9800)22;border-left:3px solid var(--warning-color,#ff9800);border-radius:4px;font-size:0.85em;color:var(--primary-text-color)">
            <ha-icon icon="mdi:alert-outline" style="--mdc-icon-size:16px;vertical-align:middle;margin-right:4px;color:var(--warning-color,#ff9800)"></ha-icon>
            Bitte die Sensoren f\u00fcr die Tage 3\u20137 in der Solcast Integration aktivieren, um die fehlenden Prognosedaten anzeigen zu lassen.</p>` : ""}`}
        </div>`}

        <!-- Hourly Profile Chart (collapsible) -->
        ${!this._zeigt("profil") ? "" : `
        <div class="card">
          <div data-action="toggle-profil" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none">
            <h3 style="margin:0">
              <ha-icon icon="mdi:chart-line" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
              Verbrauchsprofil (Werktag / Wochenende)
            </h3>
            <ha-icon icon="mdi:chevron-${this._profilOpen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color)"></ha-icon>
          </div>
          ${this._profilOpen && this._config?.expert_mode ? this._renderConsumptionProfileStatus(profilState) : ""}
          ${this._profilOpen ? (() => {
            const variant = this._profilChartVariant || "hourly";
            // Angetippter Wochentag gewinnt, sonst der heutige.
            const hervorgehoben = (this._profilHighlight != null && this._profilHighlight < weekdayDatasets.length)
              ? this._profilHighlight : (highlightIdx >= 0 ? highlightIdx : 0);
            const pillStyle = (active) => `padding:10px 16px;min-height:44px;border:1px solid var(--divider-color);background:${active ? "var(--primary-color)" : "var(--card-background-color,#fff)"};color:${active ? "#fff" : "var(--primary-text-color)"};border-radius:22px;font-size:13px;cursor:pointer`;
            const toggleBar = `
              <div style="display:flex;gap:8px;margin:12px 0;flex-wrap:wrap">
                <button data-action="set-profil-variant" data-variant="hourly" style="${pillStyle(variant === "hourly")}">Stundenverlauf</button>
                <button data-action="set-profil-variant" data-variant="daynight" style="${pillStyle(variant === "daynight")}">Tag / Nacht</button>
              </div>`;
            const chart = variant === "daynight"
              ? this._renderDayNightChart(daynightData, dischargeStartHour, nightEndDecimal)
              : this._renderLineChart(weekdayDatasets, hervorgehoben);
            return toggleBar + chart;
          })() : ""}
        </div>`}

        `}

        <!-- Activity Timeline (collapsible) -->
        ${!this._zeigt("aktivitaet") ? "" : `
        <div class="card">
          <div data-action="toggle-activity-log" style="display:flex;justify-content:space-between;align-items:center;cursor:pointer;user-select:none">
            <h3 style="margin:0">
              <ha-icon icon="mdi:history" style="--mdc-icon-size:20px;color:var(--primary-color,#03a9f4);vertical-align:middle"></ha-icon>
              Aktivit\u00e4tsprotokoll
            </h3>
            <ha-icon icon="mdi:chevron-${this._activityLogOpen ? "up" : "down"}" style="--mdc-icon-size:24px;color:var(--secondary-text-color)"></ha-icon>
          </div>
          ${this._activityLogOpen ? `
          <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;justify-content:flex-end;margin-top:12px">
            <select class="log-filter" data-field="activity_filter">
              <option value="" ${this._activityFilter === "" ? "selected" : ""}>Alle Zust\u00e4nde</option>
              <option value="laden" ${this._activityFilter === "laden" ? "selected" : ""}>Laden begrenzt / blockiert</option>
              <option value="entladung" ${this._activityFilter === "entladung" ? "selected" : ""}>Entladung</option>
              <option value="normal" ${this._activityFilter === "normal" ? "selected" : ""}>Normalbetrieb</option>
              ${this._config?.wallbox_type || this._activityFilter === "wallbox" ? `<option value="wallbox" ${this._activityFilter === "wallbox" ? "selected" : ""}>Wallbox</option>` : ""}
            </select>
            <label class="log-checkbox" data-action="toggle-activity-show-all">
              <input type="checkbox" ${this._activityShowAll ? "checked" : ""} style="pointer-events:none;margin:0;width:18px;height:18px"> Alle Eintr\u00e4ge
            </label>
            <button class="btn-link btn-tap" data-action="refresh-activity-log">
              <ha-icon icon="mdi:refresh" style="--mdc-icon-size:16px;vertical-align:middle"></ha-icon> Aktualisieren
            </button>
          </div>
          ${this._renderActivityTimeline()}
          ` : ""}
        </div>`}

        <div style="text-align:center;margin-top:32px;padding:16px 0 8px;font-size:11px;color:var(--secondary-text-color,#999);line-height:1.6">
          <div style="font-size:13px;margin-bottom:12px">${anleitungLink("dashboard", "Dashboard & Bedienung")}</div>
          <img src="/eeg_optimizer_panel/logo.png" alt="EEG Energy Optimizer" style="max-height:36px;width:auto;display:block;margin:0 auto 8px;filter:brightness(1) saturate(1.2) hue-rotate(-10deg)">
          <div style="opacity:0.35">EEG Energy Optimizer${this._config?.version ? " v" + this._config.version : ""}</div>
          <div style="max-width:480px;margin:4px auto 0;font-size:10px;opacity:0.35">Diese Software steuert Batteriespeicher automatisch. Nutzung auf eigene Verantwortung \u2014 keine Haftung f\u00fcr Sch\u00e4den an Ger\u00e4ten, Ertragsausf\u00e4lle oder fehlerhafte Steuerung.</div>
        </div>

      </div>`;
  }

  // Werteanzeige des Fahrplans abraeumen (Tooltip, Fadenkreuz, SOC-Punkt).
  _versteckeSchedTooltip() {
    const tt = this._shadow.querySelector(".sched-tooltip");
    if (tt) tt.style.display = "none";
    this._shadow.querySelectorAll(".sched-cursor").forEach(el => { el.style.visibility = "hidden"; });
    this._shadow.querySelectorAll(".sched-cursor-soc").forEach(el => { el.style.visibility = "hidden"; });
  }

  // --- Zoom der Zeitachse im Optimierungsplan -------------------------
  // Zwei Finger: der Abstand bestimmt den Ausschnitt, die Mitte zwischen
  // ihnen bleibt am selben Zeitpunkt — Auseinanderziehen zoomt also dorthin,
  // wo man hinzeigt, und Verschieben beider Finger schiebt mit. Gezoomt
  // schiebt auch ein Finger, sobald er deutlich waagrecht zieht; ein Tipp
  // zeigt weiter die Werte.

  // Ausschnitt auf den Plan begrenzen; null, wenn er ohnehin alles zeigt.
  _schedZoomKlemmen(z, t0, t1, minBreite) {
    if (!z) return null;
    const voll = t1 - t0;
    const breite = Math.min(voll, Math.max(minBreite, z.bis - z.von));
    if (breite >= voll - 1000) return null;
    const von = Math.min(Math.max(z.von, t0), t1 - breite);
    return { von, bis: von + breite };
  }

  // Der gerade gezeigte Ausschnitt. Aus dem Zustand, nicht aus der letzten
  // Zeichnung — die hinkt während der Geste bis zu einem Bild hinterher.
  _schedAusschnitt() {
    const z = this._schedZoom, g = this._schedGeo;
    return z ? { von: z.von, breite: z.bis - z.von }
      : { von: g.t0, breite: g.t1 - g.t0 };
  }

  _schedZoomSetzen(von, breite) {
    const g = this._schedGeo;
    if (!g) return;
    this._schedZoom = this._schedZoomKlemmen(
      { von, bis: von + breite }, g.t0, g.t1, g.zoomMin);
  }

  // Während der Geste nur das Diagramm selbst neu zeichnen, einmal je Bild.
  // Das svg-Element bleibt stehen (nur sein Inhalt wechselt), damit es den
  // Finger behält.
  _schedZoomZeichnen() {
    if (this._schedZoomRaf) return;
    this._schedZoomRaf = requestAnimationFrame(() => {
      this._schedZoomRaf = null;
      const alt = this._shadow.querySelector('svg[data-cw="sched"]');
      if (!alt) return;
      const tpl = document.createElement("template");
      tpl.innerHTML = this._renderSchedule();
      const neu = tpl.content.querySelector('svg[data-cw="sched"]');
      if (neu) alt.innerHTML = neu.innerHTML;
    });
  }

  // Bezugspunkt der Geste: aktueller Ausschnitt und Lage der Finger.
  _schedGesteBasis(geste) {
    const g = this._schedGeo;
    const p = [...geste.finger.values()];
    const r = geste.svg.getBoundingClientRect();
    geste.einheit = g.W / (r.width || g.W);
    geste.links = r.left;
    ({ von: geste.von, breite: geste.breite } = this._schedAusschnitt());
    if (p.length >= 2) {
      geste.mitte = (p[0].x + p[1].x) / 2;
      geste.abstand = Math.max(20, Math.abs(p[0].x - p[1].x));
    } else if (p.length === 1) {
      geste.startX = p[0].x;
      geste.startY = p[0].y;
    }
  }

  // true, wenn die Berührung zur Zoom-Geste gehört und der Werte-Zeiger
  // sie nicht bekommen soll.
  _schedGesteStart(e) {
    const svg = e.target.closest?.('svg[data-cw="sched"]');
    if (!svg || !this._schedGeo) return false;
    let geste = this._schedGeste;
    if (!geste || geste.svg !== svg) {
      geste = this._schedGeste = {
        svg, finger: new Map(), modus: "tipp", geaendert: false,
        nachholen: false, zuletzt: Date.now(),
      };
    }
    geste.finger.set(e.pointerId, { x: e.clientX, y: e.clientY });
    geste.zuletzt = Date.now();
    // Den Finger am Diagramm festhalten, auch wenn sein Inhalt wechselt.
    try { svg.setPointerCapture(e.pointerId); } catch (_) { /* egal */ }
    if (geste.finger.size >= 2) {
      geste.modus = "pinch";
      this._schedScrub = false;
      this._versteckeSchedTooltip();
      this._schedGesteBasis(geste);
      return true;
    }
    this._schedGesteBasis(geste);
    return false;
  }

  _schedGesteBewegen(e) {
    const geste = this._schedGeste;
    if (!geste || !geste.finger.has(e.pointerId)) return false;
    geste.finger.set(e.pointerId, { x: e.clientX, y: e.clientY });
    geste.zuletzt = Date.now();
    const g = this._schedGeo;
    const p = [...geste.finger.values()];
    if (geste.modus === "pinch" && p.length >= 2) {
      const mitte = (p[0].x + p[1].x) / 2;
      const abstand = Math.max(20, Math.abs(p[0].x - p[1].x));
      const anteil = (x) => ((x - geste.links) * geste.einheit - g.padL) / g.plotW;
      const anker = geste.von + anteil(geste.mitte) * geste.breite;
      const breite = geste.breite * (geste.abstand / abstand);
      this._schedZoomSetzen(anker - anteil(mitte) * breite, breite);
      geste.geaendert = true;
      this._schedZoomZeichnen();
      return true;
    }
    if (p.length !== 1) return geste.modus === "pinch";
    const dx = p[0].x - geste.startX;
    const dy = p[0].y - geste.startY;
    if (geste.modus === "tipp" && this._schedZoom
        && Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy)) {
      geste.modus = "schieben";
      this._schedScrub = false;
      this._versteckeSchedTooltip();
    }
    if (geste.modus !== "schieben") return geste.modus === "pinch";
    this._schedZoomSetzen(
      geste.von - (dx * geste.einheit / g.plotW) * geste.breite, geste.breite);
    geste.geaendert = true;
    this._schedZoomZeichnen();
    return true;
  }

  _schedGesteEnde(e) {
    const geste = this._schedGeste;
    if (!geste || !e || !geste.finger.has(e.pointerId)) return;
    geste.finger.delete(e.pointerId);
    if (geste.finger.size > 0) {
      // Vom Pinch bleibt ein Finger übrig: ab hier schiebt er, ohne Sprung.
      geste.modus = "schieben";
      this._schedGesteBasis(geste);
      return;
    }
    this._schedGeste = null;
    // Kopfzeile (Knopf „Ganzer Plan") und alles, was inzwischen liegen
    // blieb, einmal sauber nachziehen.
    if (geste.geaendert || geste.nachholen) this._render();
  }

  /* ── Diagrammbreiten ──────────────────────────── */

  // Verfuegbare Zeichenbreite eines Diagramms in CSS-Pixeln. Die Diagramme
  // setzen sie als viewBox-Breite ein, damit eine SVG-Einheit genau einem
  // Pixel entspricht — nur so bleibt `font-size="11"` auch am Handy 11 px.
  // Vorher stand die Breite fest (700 bzw. 840 Einheiten) und wurde von der
  // viewBox auf die Kartenbreite gestaucht: auf dem iPhone landeten alle
  // Achsen- und Werteschriften bei 4–8 px.
  _cw(key) {
    const gemessen = this._chartW[key];
    if (gemessen > 120) return gemessen;
    // Erster Render: Panelbreite minus content- und Kartenpolster schaetzen
    // (siehe .content / .card im Style-Block). _measureCharts() korrigiert.
    const vw = Math.min(900, (typeof window !== "undefined" && window.innerWidth) || 900);
    const schmal = vw <= 600;
    return Math.max(260, vw - 2 * (schmal ? 8 : 16) - 2 * (schmal ? 16 : 24));
  }

  // Nach dem Rendern die tatsaechliche Breite jedes Diagramms messen und bei
  // Abweichung EINEN weiteren Render anstossen. Danach stimmen viewBox und
  // Anzeigebreite ueberein, die Messung ergibt denselben Wert und es bleibt
  // stabil. Die 3-px-Toleranz verhindert Zappeln durch Rundung.
  _measureCharts() {
    let geaendert = false;
    this._shadow.querySelectorAll("svg[data-cw]").forEach(svg => {
      const key = svg.getAttribute("data-cw");
      const w = Math.round(svg.getBoundingClientRect().width);
      if (w > 120 && Math.abs((this._chartW[key] || 0) - w) > 3) {
        this._chartW[key] = w;
        geaendert = true;
      }
    });
    if (geaendert && !this._chartRemeasure) {
      this._chartRemeasure = true;
      requestAnimationFrame(() => { this._chartRemeasure = false; this._render(); });
    }
  }

  // Geraet drehen, Sidebar ein-/ausklappen, Fenster ziehen: die gemessenen
  // Breiten sind dann veraltet. `narrow` bleibt unberuehrt — das setzt HA.
  _startResizeObserver() {
    if (this._resizeObserver || typeof ResizeObserver === "undefined") return;
    let letzte = 0;
    this._resizeObserver = new ResizeObserver(entries => {
      const w = Math.round(entries[0]?.contentRect?.width || 0);
      if (!w || Math.abs(w - letzte) < 4) return;
      letzte = w;
      if (this._resizeTimer) clearTimeout(this._resizeTimer);
      this._resizeTimer = setTimeout(() => {
        this._chartW = {};
        this._render();
      }, 150);
    });
    this._resizeObserver.observe(this);
  }

  /* ── Main render ──────────────────────────────── */

  _render() {
    // Mitten in einer Zoom-Geste nicht das ganze Panel neu aufbauen: das
    // ersetzte Diagramm verlöre den Finger. Nachgeholt am Gestenende; eine
    // hängengebliebene Geste (kein pointerup) blockiert höchstens 3 s.
    if (this._schedGeste && Date.now() - this._schedGeste.zuletzt < 3000) {
      this._schedGeste.nachholen = true;
      return;
    }
    // Ebenso beim Aufziehen eines Bereichs mit der Maus: das neue Diagramm
    // hätte weder das Auswahlrechteck noch den Zeiger.
    if (this._schedAuswahl && Date.now() - this._schedAuswahl.zuletzt < 3000) {
      this._schedAuswahl.nachholen = true;
      return;
    }
    // Wallbox-Felder der Statuskarte (Handtest, Abfahrtszeit): Das Dashboard
    // rendert bei jeder Sensoränderung neu (Auto alle 15 s, Heizstab 10 s).
    // Ein neu erzeugtes Zahlenfeld bekommt den Cursor an den Anfang („1“
    // getippt → „10 kW“), ein halb getipptes Zeitfeld ist leer (value "").
    // Solange eines davon den Fokus hat, wird nicht gerendert — höchstens
    // WALLBOX_FELD_AUFSCHUB_MS lang, damit ein vergessener Fokus das
    // Dashboard nicht einfriert. Knöpfe daneben rendern selbst (der Fokus
    // ist dann beim Knopf), sonst holt der nächste Sensor-Render nach.
    const fokus = this._shadow?.activeElement;
    const fokusSel = fokus?.dataset?.manual
      ? `[data-manual="${fokus.dataset.manual}"]`
      : fokus?.hasAttribute?.("data-auto-abfahrt-zeit") ? "[data-auto-abfahrt-zeit]" : null;
    if (fokusSel) {
      const jetzt = Date.now();
      if (!this._wallboxFeldAufschub) this._wallboxFeldAufschub = { seit: jetzt };
      if (jetzt - this._wallboxFeldAufschub.seit < WALLBOX_FELD_AUFSCHUB_MS) return;
    }
    this._wallboxFeldAufschub = null;
    try {
      this._renderInner();
      if (fokusSel) {
        // Nach Ablauf des Aufschubs doch gerendert: Fokus zurück und den
        // Cursor ans Ende (Wert neu setzen — setSelectionRange gibt es bei
        // type="number" nicht).
        const neu = this._shadow.querySelector(fokusSel);
        neu?.focus?.();
        if (neu && neu.type !== "time") {
          const v = neu.value;
          neu.value = "";
          neu.value = v;
        }
      }
      this._measureCharts();
      // Verify render succeeded
    } catch (outerErr) {
      console.error("EEG Energy Optimizer fatal render error:", outerErr);
      try {
        this._shadow.innerHTML = `
          <div style="padding:24px;font-family:sans-serif">
            <h3 style="color:#db4437;margin-top:0">Dashboard-Fehler</h3>
            <p>Ein unerwarteter Fehler ist aufgetreten.</p>
            <pre style="font-size:12px;overflow:auto;background:#f5f5f5;padding:12px;border-radius:4px">${escHtml(outerErr?.message)}\n${escHtml(outerErr?.stack)}</pre>
            <button onclick="location.reload()" style="margin-top:12px;padding:8px 16px;cursor:pointer">Seite neu laden</button>
          </div>`;
      } catch (_) { /* truly fatal */ }
    }
  }

  _renderInner() {
    if (!this._initialized) {
      // Show loading indicator instead of blank white screen
      this._shadow.innerHTML = `
        <style>
          :host { display:block; height:100%; background:var(--primary-background-color,#fafafa); }
          .loading-screen { display:flex; flex-direction:column; align-items:center; justify-content:center; height:100%; gap:16px; color:var(--secondary-text-color,#666); }
          .loading-spinner { width:40px; height:40px; border:3px solid var(--divider-color,#e0e0e0); border-top-color:var(--primary-color,#03a9f4); border-radius:50%; animation:spin 1s linear infinite; }
          @keyframes spin { to { transform:rotate(360deg); } }
        </style>
        <div class="loading-screen">
          <div class="loading-spinner"></div>
          <div>Verbindung wird hergestellt\u2026</div>
        </div>`;
      return;
    }

    let headerRight = "";
    if (this._setupComplete && this._view === "dashboard") {
      headerRight = `
        <button data-action="open-settings" title="Einstellungen">
          <ha-icon icon="mdi:cog"></ha-icon>
        </button>`;
    } else if (this._view === "settings") {
      headerRight = `
        <button data-action="back-to-dashboard" title="Zur\u00fcck">
          <ha-icon icon="mdi:arrow-left"></ha-icon>
        </button>`;
    } else if (this._view === "wizard") {
      headerRight = `
        <button data-action="back-to-dashboard" title="Zur\u00fcck">
          <ha-icon icon="mdi:arrow-left"></ha-icon>
        </button>`;
    }

    let content = "";
    try {
      if (this._view === "wizard") {
        content = `
          <div class="content">
            ${this._renderWizard()}
          </div>`;
      } else if (this._view === "settings") {
        content = `
          <div class="content">
            ${this._renderSettings()}
          </div>`;
      } else if (!this._setupComplete) {
        content = `
          <div class="content">
            <div class="card setup-card">
              <img src="/eeg_optimizer_panel/logo.png" alt="EEG Energy Optimizer" class="setup-logo">
              <h2>Die Einrichtung wurde noch nicht abgeschlossen</h2>
              <p>Richte den EEG Energy Optimizer ein, um die Batteriesteuerung für deine Energiegemeinschaft zu optimieren.</p>
              <button class="btn-primary" data-action="start-wizard">Einrichtung starten</button>
            </div>
          </div>`;
      } else {
        content = `
          <div class="content">
            <div id="dashboard-root">
              ${this._renderDashboard()}
            </div>
          </div>
`;
      }
    } catch (err) {
      console.error("EEG Energy Optimizer render error:", err);
      content = `
        <div class="content">
          <div class="card" style="border-left:4px solid var(--error-color, #db4437); margin:16px">
            <h3 style="color:var(--error-color, #db4437); margin-top:0">Render-Fehler</h3>
            <p style="color:var(--secondary-text-color)">Das Dashboard konnte nicht gerendert werden. Details:</p>
            <pre style="font-size:12px; overflow:auto; background:var(--secondary-background-color, #f5f5f5); padding:12px; border-radius:4px">${escHtml(err?.message)}\n${escHtml(err?.stack)}</pre>
          </div>
        </div>`;
    }

    // Der Guide-Dialog gehoert in jede Ansicht: er haengt nur an _showDialog,
    // und ein „Anleitung"-Knopf kann ueberall stehen.
    content += this._renderDialog();
    content += this._renderOverrideDialog();
    content += this._renderBilanzVerlauf();
    content += this._renderDiagnoseDialog();

    this._shadow.innerHTML = `
      <style>
        :host {
          display: block;
          height: 100%;
          background: var(--primary-background-color, #fafafa);
          color: var(--primary-text-color, #212121);
          font-family: var(--paper-font-body1_-_font-family, "Roboto", sans-serif);
        }
        .toolbar {
          display: flex;
          align-items: center;
          justify-content: space-between;
          padding: 0 16px;
          height: 56px;
          background: var(--app-header-background-color, var(--primary-color));
          color: var(--app-header-text-color, var(--text-primary-color));
        }
        .toolbar h1 { font-size: 20px; font-weight: 400; margin: 0; flex: 1; }
        .toolbar .menu-btn { margin-right: 8px; }
        .toolbar button {
          background: none; border: none; color: inherit;
          cursor: pointer; padding: 8px; border-radius: 50%;
        }
        .toolbar button:hover { background: rgba(255, 255, 255, 0.1); }
        .toolbar ha-icon { --mdc-icon-size: 24px; }
        .content { padding: 16px; max-width: 900px; margin: 0 auto; }
        /* Die Einstellungen nutzen die volle Inhaltsbreite. Mit 600 px brach
           die Flächentabelle der PV-Prognose in zwei Zeilen um, obwohl
           daneben Platz war. Auf dem Telefon ist .content ohnehin schmaler. */
        .settings-wrap { margin: 0 auto; }
        /* Eine Fläche = eine Zeile: Name breiter, vier Zahlen, Entfernen.
           Umgebrochen wird nach der Breite der Tabelle, nicht des Fensters —
           die HA-Seitenleiste nimmt je nach Gerät 0 bis 256 px weg. Unter
           760 px drei Spalten, unter 460 px zwei; der Knopf füllt die Lücke
           neben „Grenze". */
        .flaechen { container-type: inline-size; }
        .flaeche-zeile {
          display: grid;
          grid-template-columns: minmax(0, 1.6fr) repeat(4, minmax(0, 1fr)) auto;
          gap: 8px; align-items: end; margin-bottom: 8px; padding: 8px;
          border: 1px solid var(--divider-color); border-radius: 6px;
        }
        .flaeche-zeile label { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
        @container (max-width: 760px) {
          .flaeche-zeile { grid-template-columns: repeat(3, minmax(0, 1fr)); }
        }
        @container (max-width: 460px) {
          .flaeche-zeile { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        .card {
          background: var(--card-background-color, #fff);
          border-radius: var(--ha-card-border-radius, 12px);
          box-shadow: var(--ha-card-box-shadow, 0 2px 6px rgba(0,0,0,0.1));
          /* Vertikal bewusst schlanker als seitlich: zugeklappte Karten
             bestehen nur aus der Titelzeile, und 24 px ober- und unterhalb
             ließen sie aufgebläht wirken (Nutzer-Feedback 27.08.). */
          padding: 14px 24px;
        }
        /* Einspeise-Karte: Kennzahlen als Kacheln, 3 je Zeile am Desktop,
           2 am Handy (Spaltenzahl inline, sie haengt an _narrow). Ein
           auto-fill brach die Kacheln unregelmaessig um. */
        .einsp-kacheln {
          display: grid;
          gap: 8px;
          margin-top: 14px;
        }
        .einsp-kachel {
          border: 1px solid var(--divider-color, #e0e0e0);
          border-radius: 8px;
          padding: 8px 10px;
          min-width: 0;
        }
        .einsp-wert { font-size: 20px; font-weight: 600; white-space: nowrap; }
        .einsp-titel { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
        .einsp-unter { font-size: 11px; color: var(--secondary-text-color); margin-top: 4px; line-height: 1.4; }
        .setup-card { text-align: center; padding: 48px 24px; }
        .setup-card .setup-logo {
          max-width: 200px; height: auto; margin-bottom: 24px;
        }
        .setup-card h2 {
          color: var(--primary-text-color); margin-bottom: 16px;
          font-size: 24px; font-weight: 400;
        }
        .setup-card p {
          color: var(--secondary-text-color); margin-bottom: 24px; line-height: 1.5;
        }
        .btn-primary {
          background: var(--primary-color); color: var(--text-primary-color);
          border: none; border-radius: 4px; padding: 12px 32px;
          cursor: pointer; font-size: 16px; font-weight: 500; transition: opacity 0.2s;
        }
        .btn-primary:hover { opacity: 0.9; }
        /* Wizard styles */
        .wizard-nav { display: flex; justify-content: space-between; margin-top: 24px; }
        .step-indicator { display: flex; justify-content: space-between; align-items: center; margin-bottom: 16px; color: var(--secondary-text-color); font-size: 14px; }
        .expert-toggle { display: flex; align-items: center; gap: 4px; font-size: 12px; cursor: pointer; opacity: 0.7; transition: opacity 0.2s; white-space: nowrap; }
        .expert-toggle:hover { opacity: 1; }
        .expert-toggle input { margin: 0; cursor: pointer; }
        .progress-bar { height: 4px; background: var(--divider-color); border-radius: 2px; margin-bottom: 24px; }
        .progress-bar-fill { height: 100%; background: var(--primary-color); border-radius: 2px; transition: width 0.3s; }
        .field-group { margin-bottom: 16px; }
        .field-group label { display: block; font-weight: 500; margin-bottom: 4px; color: var(--primary-text-color); }
        .field-group .help-text { font-size: 12px; color: var(--secondary-text-color); margin-top: 4px; }
        .field-group input:not([type="checkbox"]):not([type="range"]), .field-group select {
          width: 100%; padding: 8px 12px; border: 1px solid var(--divider-color);
          border-radius: 4px; background: var(--card-background-color); color: var(--primary-text-color);
          font-size: 14px; box-sizing: border-box;
        }
        .field-group ha-entity-picker { display: block; width: 100%; }
        .dialog-overlay {
          position: fixed; top: 0; left: 0; right: 0; bottom: 0;
          background: rgba(0,0,0,0.5); z-index: 999;
          display: flex; align-items: center; justify-content: center;
        }
        .dialog-card {
          background: var(--card-background-color); border-radius: 12px;
          padding: 24px; max-width: 700px; width: 92%; max-height: 85vh; overflow-y: auto;
        }
        /* Guide-Inhalte (generiert aus docs/guides/*.md) */
        .guide-content h2.guide-title { margin-top: 0; }
        .guide-content h3 { margin: 16px 0 8px; }
        .guide-content h4 { margin: 12px 0 4px; }
        .guide-content ol, .guide-content ul { padding-left: 20px; line-height: 1.8; margin: 8px 0; }
        .guide-content li > p { margin: 4px 0; }
        .guide-content table { width: 100%; border-collapse: collapse; font-size: 13px; margin: 8px 0 16px; }
        .guide-content th, .guide-content td { padding: 4px 8px; border-bottom: 1px solid var(--divider-color); text-align: left; }
        .guide-content img { max-width: 100%; border-radius: 8px; margin: 8px 0 12px; border: 1px solid var(--divider-color); }
        .guide-content em { color: var(--secondary-text-color); font-style: normal; }
        .guide-content code { font-size: 13px; }
        .guide-alert { padding: 8px 12px; border-radius: 8px; margin: 12px 0; font-size: 13px; color: #fff; }
        .guide-alert p { margin: 0; }
        .guide-alert.warning { background: var(--warning-color, #ff9800); }
        .guide-alert.note { background: var(--info-color, #2196f3); }
        .guide-alert.caution { background: var(--error-color, #db4437); }
        .guide-alert em, .guide-alert code { color: inherit; }
        .summary-section { margin-bottom: 16px; }
        .summary-section h3 { font-size: 16px; color: var(--primary-color); margin-bottom: 8px; }
        .summary-row {
          display: flex; justify-content: space-between; padding: 4px 0; font-size: 14px;
        }
        .summary-row .label { color: var(--secondary-text-color); }
        .summary-row .value { color: var(--primary-text-color); font-weight: 500; max-width: 60%; text-align: right; word-break: break-all; }
        .btn-secondary {
          background: transparent; border: 1px solid var(--primary-color);
          color: var(--primary-color); border-radius: 4px; padding: 12px 32px;
          cursor: pointer; font-size: 16px; font-weight: 500;
        }
        .btn-secondary:hover { background: var(--primary-color); color: var(--text-primary-color); }
        .btn-disabled { opacity: 0.5; cursor: not-allowed; pointer-events: none; }
        .status-badge {
          display: inline-block; padding: 4px 12px; border-radius: 12px;
          font-size: 12px; font-weight: 500; margin-right: 8px;
        }
        .status-badge.installed { background: var(--success-color, #4caf50); color: white; }
        .status-badge.missing { background: var(--error-color, #f44336); color: white; }
        .loading { text-align: center; padding: 24px; color: var(--secondary-text-color); }
        .feature-toggle { margin-bottom: 4px; }
        .feature-card {
          border: 2px solid var(--divider-color); border-radius: 8px;
          padding: 16px; cursor: pointer; transition: border-color 0.2s, background 0.2s;
        }
        .feature-card:hover { border-color: var(--primary-color); }
        .feature-card.selected {
          border-color: var(--primary-color);
          background: var(--primary-color-light, rgba(3,169,244,0.08));
        }
        .feature-card-header {
          display: flex; align-items: flex-start; gap: 12px;
        }
        .feature-card-header ha-icon { --mdc-icon-size: 28px; color: var(--secondary-text-color); flex-shrink: 0; margin-top: 2px; }
        .feature-card.selected ha-icon { color: var(--primary-color); }
        .feature-card-text { flex: 1; }
        .feature-title { display: block; font-weight: 500; font-size: 14px; margin-bottom: 4px; }
        .feature-desc { display: block; font-size: 12px; color: var(--secondary-text-color); line-height: 1.4; }
        .feature-badge {
          flex-shrink: 0; padding: 4px 10px; border-radius: 12px; font-size: 12px; font-weight: 500;
        }
        .feature-badge.on { background: var(--success-color, #4caf50); color: white; }
        .feature-badge.off { background: var(--disabled-color, #bdbdbd); color: white; }
        .feature-params { padding: 12px 0 0 40px; }
        .cap-mode-cards { display: flex; gap: 12px; margin: 8px 0; }
        .cap-mode-card {
          flex: 1; display: flex; flex-direction: column; align-items: center; gap: 8px;
          padding: 16px 12px; border: 2px solid var(--divider-color); border-radius: 8px;
          cursor: pointer; transition: border-color 0.2s, background 0.2s;
          background: var(--card-background-color);
        }
        .cap-mode-card:hover { border-color: var(--primary-color); }
        .cap-mode-card.selected {
          border-color: var(--primary-color);
          background: var(--primary-color-light, rgba(3,169,244,0.08));
        }
        .cap-mode-card ha-icon { --mdc-icon-size: 28px; color: var(--secondary-text-color); }
        .cap-mode-card.selected ha-icon { color: var(--primary-color); }
        .cap-mode-card span { font-size: 13px; font-weight: 500; text-align: center; }
        .btn-link {
          background: none; border: none; color: var(--primary-color); cursor: pointer;
          font-size: 12px; text-decoration: underline; padding: 0;
        }
        .btn-link:hover { opacity: 0.8; }
        .inverter-test-result {
          display: flex; align-items: center; gap: 8px; padding: 12px;
          border-radius: 8px; font-size: 14px; font-weight: 500;
        }
        .inverter-test-result.success {
          background: rgba(76, 175, 80, 0.1); color: var(--success-color, #4caf50);
        }
        .inverter-test-result.error {
          background: rgba(244, 67, 54, 0.1); color: var(--error-color, #f44336);
        }
        .inverter-test-result ha-icon { --mdc-icon-size: 20px; }
        .ep-value-preview {
          font-size: 12px; color: var(--success-color, #4caf50); margin-top: 4px;
          display: flex; align-items: center; gap: 4px;
        }
        .ep-value-preview.unavailable { color: var(--error-color, #f44336); }
        .ep-container { position: relative; }
        .ep-chevron {
          position: absolute; right: 10px; top: 50%; transform: translateY(-50%);
          color: var(--secondary-text-color); pointer-events: none;
        }
        .ep-container input.entity-input { padding-right: 32px; }
        .ep-dropdown {
          display: none; position: absolute; top: 100%; left: 0; right: 0; z-index: 10;
          max-height: 200px; overflow-y: auto;
          background: var(--card-background-color); border: 1px solid var(--divider-color);
          border-top: none; border-radius: 0 0 4px 4px;
          box-shadow: 0 4px 8px rgba(0,0,0,0.15);
        }
        .ep-option {
          padding: 8px 12px; cursor: pointer; display: flex; flex-direction: column;
        }
        .ep-option:hover { background: var(--primary-color-light, rgba(3,169,244,0.08)); }
        .ep-name { font-size: 14px; color: var(--primary-text-color); }
        .ep-id { font-size: 11px; color: var(--secondary-text-color); }
        .prereq-cards .card { box-shadow: none; border: 2px solid var(--divider-color); transition: border-color 0.2s; }
        .forecast-option.selected { border-color: var(--primary-color); background: var(--primary-color-light, rgba(3,169,244,0.08)); }
        /* Dashboard styles */
        .dashboard-grid { display: grid; gap: 16px; }
        /* Grid-Items dürfen unter ihre min-content-Breite schrumpfen. Ohne
           das weitet EIN breites Kind (z. B. die Steuerwerte-Tabelle mit
           langen Entity-IDs) die Grid-Spalte über den Viewport hinaus, und
           am Handy scrollt der ganze Panel-Inhalt quer — breite Tabellen
           sollen stattdessen in ihrem eigenen overflow-x-Wrapper scrollen. */
        .dashboard-grid > * { min-width: 0; }
        .mode-toggle-label { font-size: 14px; font-weight: 500; color: var(--primary-text-color); }
        .mode-toggle { position: relative; width: 56px; height: 28px; border-radius: 14px; cursor: pointer; transition: background 0.2s; }
        .mode-toggle.ein { background: var(--success-color, #4caf50); }
        .mode-toggle.test { background: var(--warning-color, #ff9800); }
        .mode-toggle .toggle-knob { position: absolute; top: 3px; width: 22px; height: 22px; border-radius: 50%; background: white; transition: left 0.2s; box-shadow: 0 1px 3px rgba(0,0,0,0.3); }
        .mode-toggle.ein .toggle-knob { left: 31px; }
        .mode-toggle.test .toggle-knob { left: 3px; }
        .badge { display: inline-block; padding: 4px 12px; border-radius: 12px; font-size: 12px; font-weight: 500; color: white; }
        .badge.green { background: var(--success-color, #4caf50); }
        .badge.blue { background: var(--info-color, #2196f3); }
        .badge.orange { background: #ff5722; }
        .badge.gray { background: var(--disabled-color, #9e9e9e); }
        .chart-card { padding: 16px; }
        .chart-card h3 { font-size: 16px; margin: 0 0 12px; color: var(--primary-text-color); }
        .activity-timeline { max-height: 400px; overflow-y: auto; }
        .activity-entry { display: flex; align-items: flex-start; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--divider-color); }
        .activity-entry:last-child { border-bottom: none; }
        .activity-time { font-size: 13px; font-weight: 500; color: var(--secondary-text-color); min-width: 40px; padding-top: 2px; }
        .activity-dot { width: 24px; height: 24px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; flex-shrink: 0; }
        .activity-content { flex: 1; min-width: 0; }
        .activity-header { font-size: 14px; color: var(--primary-text-color); }
        .activity-details { font-size: 12px; color: var(--secondary-text-color); margin-top: 2px; }
        .activity-badge { font-size: 10px; color: white; padding: 1px 6px; border-radius: 8px; margin-left: 6px; vertical-align: middle; }
        .status-indicator { font-weight: 600; margin-bottom: 8px; font-size: 15px; }
        .status-indicator.green { color: var(--success-color, #4caf50); }
        .status-indicator.blue { color: var(--info-color, #2196f3); }
        .status-indicator.orange { color: #ef6c00; }
        .status-indicator.gray { color: var(--secondary-text-color, #999); }
        .header-card { padding: 16px; }
        .header-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
        .hlv { display: flex; flex-direction: column; gap: 2px; }
        .bilanz-zeile-klickbar { cursor: pointer; transition: background 0.15s; }
        .bilanz-zeile-klickbar:hover { background: var(--secondary-background-color, rgba(0,0,0,0.05)); }
        .bilanz-zeile-klickbar:active { background: var(--secondary-background-color, rgba(0,0,0,0.08)); }
        .hlv-clickable { cursor: pointer; border-radius: 8px; padding: 4px 6px; margin: -4px -6px; transition: background 0.15s; }
        .hlv-clickable:hover { background: var(--secondary-background-color, rgba(0,0,0,0.05)); }
        .hlv-label { font-size: 11px; color: var(--secondary-text-color, #999); text-transform: uppercase; letter-spacing: 0.5px; }
        .hlv-val { font-size: 15px; font-weight: 600; }
        .hlv-val small { font-weight: 400; font-size: 12px; opacity: 0.7; }
        /* Auto in der Statuskarte (Wallbox) und Testbetrieb in den Einstellungen */
        .val-auto { color: #7E57C2; }
        .auto-box { margin-top: 10px; padding: 10px 12px; border-radius: 8px; background: var(--secondary-background-color, #f5f5f5); border-left: 3px solid var(--divider-color, #e0e0e0); font-size: 13px; }
        .auto-box.aktiv { border-left-color: #7E57C2; }
        .auto-box.warnung { border-left-color: var(--warning-color, #ff9800); }
        .auto-kopf { display: flex; align-items: center; gap: 8px; min-width: 0; }
        .auto-icon { --mdc-icon-size: 18px; color: var(--secondary-text-color); flex-shrink: 0; }
        .auto-box.aktiv .auto-icon { color: #7E57C2; }
        .auto-box.warnung .auto-icon { color: var(--warning-color, #ff9800); }
        .auto-titel { font-weight: 500; }
        .auto-soc { font-weight: 600; white-space: nowrap; }
        .auto-zustand { margin-left: auto; color: var(--secondary-text-color); text-align: right; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
        .auto-box.ruhig .auto-zustand, .auto-box.warnung .auto-zustand { margin-left: 0; text-align: left; white-space: normal; }
        .auto-sub { font-size: 12px; color: var(--secondary-text-color); }
        .auto-sub.vorbei, .auto-abfahrt-wert.vorbei { color: var(--warning-color, #ff9800); }
        .auto-stoerung { font-size: 12px; color: var(--error-color, #f44336); margin-top: 4px; }
        .auto-balken { position: relative; height: 6px; border-radius: 3px; background: var(--divider-color, #e0e0e0); overflow: hidden; margin: 8px 0 4px; }
        .auto-balken-fuell { position: absolute; inset: 0 auto 0 0; background: #7cb342; border-radius: 3px; }
        .auto-balken-ziel { position: absolute; top: 0; bottom: 0; width: 2px; background: var(--primary-text-color); opacity: .55; }
        .auto-abschnitt { margin-top: 8px; padding-top: 8px; border-top: 1px solid var(--divider-color, #e0e0e0); display: flex; flex-direction: column; gap: 4px; }
        .auto-zeile { display: flex; align-items: baseline; gap: 8px; min-width: 0; }
        .auto-label { flex: 0 0 72px; font-size: 11px; text-transform: uppercase; letter-spacing: .5px; color: var(--secondary-text-color); }
        .auto-zeile-wert { flex: 1; min-width: 0; }
        .auto-abfahrt-wert { font-weight: 600; margin-right: 6px; }
        .auto-link { border: 0; background: none; padding: 0 2px; color: var(--primary-color, #03a9f4); font: inherit; font-size: 12px; cursor: pointer; flex-shrink: 0; }
        .auto-wahl { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }
        .auto-chip { min-height: 36px; padding: 0 12px; border-radius: 18px; border: 1px solid var(--divider-color, #e0e0e0); background: var(--card-background-color, #fff); color: var(--primary-text-color); font: inherit; font-size: 13px; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; gap: 6px; white-space: nowrap; box-sizing: border-box; }
        .auto-chip.klein { min-height: 30px; padding: 0 10px; }
        .auto-chip ha-icon { --mdc-icon-size: 16px; }
        .auto-chip:hover:not(:disabled) { border-color: var(--primary-color, #03a9f4); }
        .auto-chip.aktiv { background: var(--primary-color, #03a9f4); border-color: var(--primary-color, #03a9f4); color: var(--text-primary-color, #fff); }
        .auto-chip:disabled { opacity: .5; cursor: default; }
        .auto-zeit { display: inline-flex; align-items: stretch; height: 36px; border-radius: 18px; border: 1px solid var(--divider-color, #e0e0e0); background: var(--card-background-color, #fff); padding-left: 12px; overflow: hidden; box-sizing: border-box; }
        .auto-zeit:focus-within, .auto-zeit.aktiv { border-color: var(--primary-color, #03a9f4); }
        .auto-zeit ha-icon { --mdc-icon-size: 16px; color: var(--secondary-text-color); align-self: center; }
        .auto-zeit input { border: 0; background: transparent; color: var(--primary-text-color); font: inherit; font-size: 13px; padding: 0 6px; width: 92px; min-width: 0; outline: none; }
        .auto-zeit button { border: 0; border-left: 1px solid var(--divider-color, #e0e0e0); background: transparent; color: var(--primary-color, #03a9f4); font: inherit; font-size: 13px; font-weight: 600; padding: 0 12px; cursor: pointer; }
        .auto-zeit button:hover:not(:disabled) { background: rgba(127, 127, 127, .12); }
        .auto-zeit button:disabled { opacity: .5; cursor: default; }
        .auto-test-hinweis { display: flex; align-items: center; gap: 8px; margin-top: 8px; padding: 3px 3px 3px 10px; border-radius: 18px; background: rgba(239, 108, 0, .14); font-size: 12px; }
        .auto-test-hinweis ha-icon, .auto-test-laeuft > ha-icon { --mdc-icon-size: 18px; color: #ef6c00; flex-shrink: 0; }
        .auto-test-laeuft { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; padding: 8px 8px 8px 14px; border-radius: 12px; background: rgba(239, 108, 0, .12); font-size: 13px; }
        .auto-testkarte .help-text { font-size: 12px; color: var(--secondary-text-color); }
        .auto-test-form { display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; }
        .auto-test-feld { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--secondary-text-color); }
        .auto-test-feld .eingabe { display: flex; align-items: center; height: 44px; box-sizing: border-box; border: 1px solid var(--divider-color, #e0e0e0); border-radius: 8px; background: var(--card-background-color, #fff); padding-right: 12px; color: var(--secondary-text-color); font-size: 13px; }
        .auto-test-feld .eingabe:focus-within { border-color: var(--primary-color, #03a9f4); }
        .auto-test-feld input { border: 0; background: transparent; color: var(--primary-text-color); font: inherit; font-size: 14px; padding: 0 8px 0 12px; height: 100%; width: 100%; min-width: 0; outline: none; }
        .auto-test-knoepfe { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
        @media (max-width: 520px) {
          .auto-wahl .auto-chip { flex: 1 1 auto; }
          .auto-zeit { flex: 1 1 100%; order: 3; }
          .auto-zeit input { flex: 1; }
          .auto-wahl .auto-chip[data-wert="keine"] { order: 2; }
        }
        .val-green { color: #4caf50; }
        .val-orange { color: #ff9800; }
        .val-red { color: #f44336; }
        .val-blue { color: #2196f3; }
        /* Heizstab wie im Optimierungsplan. Eigene Klasse, weil val-red in
           dieser Karte den Netzbezug meint — der Heizstab ist keine Warnung. */
        .val-heiz { color: #c62828; }
        .header-card-top { display: flex; align-items: center; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }
        .header-mode-toggle { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
        .override-btns { display: inline-flex; gap: 6px; flex-shrink: 0; }
        .override-btn { display: inline-flex; align-items: center; gap: 5px; cursor: pointer;
          background: transparent; border: 1px solid var(--divider-color); color: var(--secondary-text-color);
          border-radius: 999px; padding: 5px 11px; font-size: 13px; font-weight: 500; transition: background 0.15s, color 0.15s, border-color 0.15s; }
        .override-btn:hover { background: var(--secondary-background-color, rgba(0,0,0,0.05)); color: var(--primary-text-color); }
        .override-btn.active { background: var(--primary-color, #03a9f4); border-color: var(--primary-color, #03a9f4); color: #fff; }
        .override-btn:disabled { opacity: .5; cursor: default; }
        .status-view-pills { display: inline-flex; background: var(--secondary-background-color, rgba(0,0,0,0.05)); border-radius: 999px; padding: 3px; gap: 0; flex-shrink: 0; }
        .view-pill { background: transparent; border: none; cursor: pointer; padding: 6px 12px; border-radius: 999px; color: var(--secondary-text-color, #666); display: inline-flex; align-items: center; justify-content: center; transition: background 0.15s, color 0.15s; }
        .view-pill:hover { color: var(--primary-text-color); }
        .view-pill.active { background: var(--card-background-color, #fff); color: var(--primary-color, #03a9f4); box-shadow: 0 1px 3px rgba(0,0,0,0.1); }
        .settings-tabs {
          display: flex; gap: 4px; margin-bottom: 16px; padding: 4px;
          background: var(--secondary-background-color, rgba(0,0,0,0.05));
          border-radius: 12px; overflow-x: auto; scrollbar-width: thin;
        }
        .auto-regler-leiste { position: relative; height: 36px; margin: 6px 10px 0; }
        .auto-regler-spur { position: absolute; left: 0; right: 0; top: 13px; height: 10px; border-radius: 5px; }
        .auto-regler-soc { position: absolute; top: 4px; width: 3px; height: 28px; margin-left: -1px;
          background: var(--primary-text-color,#212121); border-radius: 2px; pointer-events: none; }
        .auto-regler-input[hidden] { display: none; }
        .auto-regler-input { position: absolute; left: -10px; width: calc(100% + 20px); top: 0; height: 36px; margin: 0;
          background: transparent; pointer-events: none; -webkit-appearance: none; appearance: none; }
        .auto-regler-input::-webkit-slider-runnable-track { background: transparent; height: 36px; }
        .auto-regler-input::-moz-range-track { background: transparent; }
        .auto-regler-input::-webkit-slider-thumb { -webkit-appearance: none; pointer-events: auto; cursor: grab;
          width: 22px; height: 22px; margin-top: 7px; border-radius: 50%; background: #fff;
          border: 3px solid var(--primary-color); box-shadow: 0 1px 3px rgba(0,0,0,.35); }
        .auto-regler-input::-moz-range-thumb { pointer-events: auto; cursor: grab; width: 16px; height: 16px;
          border-radius: 50%; background: #fff; border: 3px solid var(--primary-color); box-shadow: 0 1px 3px rgba(0,0,0,.35); }
        .auto-regler-input:focus-visible::-webkit-slider-thumb { outline: 2px solid var(--primary-color); outline-offset: 2px; }
        .auto-regler-skala { display: flex; justify-content: space-between; margin: 2px 10px 8px;
          font-size: 11px; color: var(--secondary-text-color); }
        .auto-regler-legende { display: grid; gap: 8px; }
        .auto-regler-zeile { display: flex; gap: 10px; align-items: flex-start; font-size: 14px; }
        .auto-regler-punkt { flex: none; width: 12px; height: 12px; border-radius: 3px; margin-top: 4px; }
        .settings-tab {
          flex: 1 1 0; min-width: max-content; background: transparent; border: none; cursor: pointer;
          padding: 10px 12px; border-radius: 8px; color: var(--secondary-text-color, #666);
          display: inline-flex; align-items: center; justify-content: center; gap: 6px;
          font-size: 13px; font-weight: 500; white-space: nowrap;
          transition: background 0.15s, color 0.15s;
        }
        .settings-tab:hover { color: var(--primary-text-color); }
        /* Beta am Reiter: ein <sup>, kein <span> — die Spans (Beschriftung)
           blendet das Handy-Layout aus, die Kennzeichnung soll bleiben. */
        .tab-beta {
          align-self: flex-start; padding: 0 5px; border-radius: 7px;
          background: var(--warning-color, #ff9800); color: #fff;
          font-size: 9px; font-weight: 600; letter-spacing: .04em; line-height: 14px;
          text-transform: uppercase;
        }
        .settings-tab.active {
          background: var(--card-background-color, #fff);
          color: var(--primary-color, #03a9f4);
          box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }
        /* Handy: bis zu sieben Reiter passen nicht in eine Zeile, und Icons
           allein sagen nicht, was dahinter liegt. Deshalb ein Raster mit
           vier Spalten, Icon über kurzer Beschriftung (lange Wörter trennen
           am &shy;), Beta als Ecke. */
        @media (max-width: 540px) {
          .settings-tabs {
            display: grid; grid-template-columns: repeat(4, minmax(0, 1fr));
            overflow-x: visible;
          }
          .settings-tab {
            position: relative; min-width: 0; flex-direction: column; gap: 2px;
            padding: 8px 2px; font-size: 11px; line-height: 1.2;
            white-space: normal; text-align: center; hyphens: manual;
          }
          .settings-tab span { overflow-wrap: anywhere; }
          .tab-beta { position: absolute; top: 2px; right: 2px; font-size: 8px; line-height: 12px; padding: 0 4px; }
        }
        /* Karten-Überschriften der Einstellungen: im EEG-Grün und etwas
           größer, damit die Abschnitte beim Scrollen Halt geben. */
        .settings-karte-titel {
          color: var(--success-color, #43a047);
          font-size: 17px;
          font-weight: 600;
        }
        /* Auch die Kartentitel des Dashboards im EEG-Grün (Nutzerwunsch
           27.08.) — Ausnahmen setzen ihre Farbe inline und bleiben. */
        .card h3 { color: var(--success-color, #43a047); }
        /* Diagnose der Ansteuerung (Einstellungen → System) */
        .diag-kopf { display: flex; align-items: center; gap: 12px; margin: 4px 0 14px; }
        .diag-kopf-text { flex: 1; min-width: 0; }
        /* Symbol und Text im Knopf mittig auf einer Linie — vertical-align
           lag in HA (ha-icon ist ein Block mit eigener Höhe) zu tief. */
        .diag-knopf { display: inline-flex; align-items: center; gap: 6px; }
        .diag-knopf ha-icon { display: flex; }
        .diag-kreisel {
          width: 28px; height: 28px; border-radius: 50%; flex: none;
          border: 3px solid var(--divider-color, #e0e0e0);
          border-top-color: var(--success-color, #43a047);
          border-right-color: var(--success-color, #43a047);
          animation: spin 0.9s linear infinite;
        }
        .diag-leiste-wrap { position: relative; margin: 0 0 14px; }
        .diag-leiste-linie {
          position: absolute; left: 8%; right: 8%; top: 17px; height: 4px; border-radius: 2px;
          background: var(--divider-color, #e0e0e0); overflow: hidden;
        }
        .diag-leiste-linie > div { height: 100%; background: var(--success-color, #43a047); border-radius: 2px; }
        .diag-leiste { position: relative; display: grid; grid-template-columns: repeat(6, 1fr); gap: 2px; }
        .diag-stufe { display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0; }
        .diag-punkt {
          position: relative; width: 38px; height: 38px; border-radius: 50%;
          display: flex; align-items: center; justify-content: center;
          background: var(--card-background-color, #fff); color: var(--secondary-text-color);
          border: 2px solid var(--divider-color, #e0e0e0);
        }
        .diag-punkt-aktiv { color: var(--success-color, #43a047); border-color: transparent; }
        .diag-ring {
          position: absolute; inset: -3px; border-radius: 50%;
          border: 3px solid rgba(67, 160, 71, 0.18);
          border-top-color: var(--success-color, #43a047);
          animation: spin 1s linear infinite;
        }
        .diag-stufe-name { font-size: 11px; color: var(--secondary-text-color); text-align: center;
          overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 100%; }
        .diag-stufe.aktiv .diag-stufe-name { color: var(--primary-text-color); font-weight: 600; }
        .diag-jetzt {
          padding: 12px 14px; border-radius: 10px; margin-bottom: 12px;
          background: var(--secondary-background-color, rgba(127, 127, 127, 0.08));
        }
        .diag-zeit { height: 4px; border-radius: 2px; margin-top: 10px; overflow: hidden;
          background: var(--divider-color, #e0e0e0); }
        .diag-zeit > div { height: 100%; background: var(--primary-color, #03a9f4); }
        .diag-status { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; white-space: nowrap; }
        .diag-status.ok { color: var(--success-color, #43a047); }
        .diag-status.warten { color: var(--secondary-text-color); }
        .diag-live { display: flex; gap: 14px; align-items: stretch; }
        .diag-akku { display: flex; flex-direction: column; align-items: center; flex: none; }
        .diag-akku-kopf { width: 18px; height: 6px; border-radius: 3px 3px 0 0;
          background: var(--divider-color, #bdbdbd); }
        .diag-akku-koerper {
          position: relative; width: 58px; flex: 1; min-height: 104px; border-radius: 9px;
          border: 3px solid var(--divider-color, #bdbdbd); overflow: hidden;
          background: var(--card-background-color, #fff);
        }
        .diag-akku-fuellung { position: absolute; left: 0; right: 0; bottom: 0; opacity: 0.85; }
        .diag-akku-zahl {
          position: absolute; inset: 0; display: flex; align-items: center; justify-content: center;
          font-size: 17px; font-weight: 700; color: var(--primary-text-color);
          text-shadow: 0 0 4px var(--card-background-color, #fff);
        }
        .diag-akku-zahl small, .diag-wert-zahl small { font-size: 11px; font-weight: 500; }
        .diag-werte { flex: 1; display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; min-width: 0; }
        .diag-wert {
          padding: 8px 10px; border-radius: 10px; border: 1px solid var(--divider-color, #e0e0e0);
          display: flex; flex-direction: column; gap: 1px; min-width: 0;
        }
        .diag-wert-zahl { font-size: 18px; font-weight: 700; font-variant-numeric: tabular-nums; }
        .diag-wert-text { display: inline-flex; align-items: center; gap: 2px; font-size: 12px;
          color: var(--secondary-text-color); white-space: nowrap; }
        .diag-details { margin-top: 12px; font-size: 13px; }
        .diag-details summary { cursor: pointer; color: var(--secondary-text-color); }
        .diag-details ol { list-style: none; margin: 8px 0 0; padding: 0; }
        .diag-details li { display: flex; gap: 8px; align-items: baseline; padding: 2px 0; }
        .diag-kacheln { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; }
        @media (max-width: 480px) { .diag-kacheln { grid-template-columns: repeat(2, 1fr); } }
        .diag-kachel {
          display: flex; flex-direction: column; align-items: center; text-align: center; gap: 3px;
          padding: 12px 6px 10px; border-radius: 12px; border: 1px solid var(--divider-color, #e0e0e0);
          min-width: 0;
        }
        .diag-kachel-icon { width: 40px; height: 40px; border-radius: 50%; border: 2px solid;
          display: flex; align-items: center; justify-content: center; margin-bottom: 2px; }
        .diag-kachel-name { font-weight: 600; font-size: 13px; }
        .diag-kachel-status { font-size: 12px; }
        .diag-kachel-zeit { font-size: 11px; color: var(--secondary-text-color); }
        .diag-banner { display: flex; gap: 12px; align-items: center; padding: 10px 12px; margin-bottom: 12px;
          border-radius: 10px; border-left: 4px solid; background: var(--secondary-background-color, rgba(127,127,127,0.06)); }
        .diag-offen { margin: 12px 0 0; padding-left: 18px; font-size: 13px; line-height: 1.5;
          color: var(--secondary-text-color); }
        .diag-offen strong { color: var(--primary-text-color); }
        @media (prefers-reduced-motion: reduce) {
          .diag-kreisel, .diag-ring { animation-duration: 3s; }
        }
        /* Sehr schmal (iPhone SE, 320 px): kleinere Punkte, und nur der
           laufende Schritt trägt seinen Namen — sechs Namen passen dort
           nicht nebeneinander, gekürzt („Entla…") hilft keinem. */
        @media (max-width: 420px) {
          .diag-kopf { flex-wrap: wrap; }
          .diag-kopf-text { flex: 1 0 150px; }
          .diag-punkt { width: 30px; height: 30px; }
          .diag-punkt ha-icon { --mdc-icon-size: 15px !important; }
          .diag-leiste-linie { top: 13px; }
          .diag-stufe-name { display: none; }
          .diag-stufe.aktiv .diag-stufe-name { display: block; overflow: visible; }
          .diag-live { gap: 10px; }
          .diag-akku-koerper { width: 48px; }
          .diag-wert { padding: 6px 8px; }
          .diag-wert-zahl { font-size: 16px; }
        }
        .energy-flow-svg { width: 100%; height: auto; max-height: 420px; display: block; }
        .energy-flow-svg.narrow { max-height: 460px; margin: 0 auto; }
        .energy-flow-svg .flow-line { stroke-linecap: round; }
        @media (prefers-reduced-motion: reduce) {
          .energy-flow-svg .flow-line { stroke-opacity: 0.85; }
        }
        .ef-fluesse { display: flex; flex-wrap: wrap; justify-content: center; gap: 4px 14px;
          margin-top: 4px; font-size: 12px; color: var(--secondary-text-color); }
        .ef-fluss { display: inline-flex; align-items: center; gap: 5px; white-space: nowrap; }
        .ef-fluss b { color: var(--primary-text-color); font-weight: 600; }
        .ef-fluss-punkt { width: 8px; height: 8px; border-radius: 50%; flex: none; }
        .energy-flow-svg .ef-node { cursor: pointer; }
        @media (hover: hover) {
          .energy-flow-svg .ef-node { transition: transform 0.15s; }
          .energy-flow-svg .ef-node:hover { transform: scale(1.04); transform-origin: center; transform-box: fill-box; }
        }
        .energy-flow-svg .ef-node-title { font-size: 13px; }
        .energy-flow-svg .ef-node-main { font-size: 15px; font-weight: 700; }
        .energy-flow-svg .ef-node-main.klein { font-size: 12px; }
        .energy-flow-svg .ef-node-sub { font-size: 10.5px; font-weight: 500; }
        .energy-flow-svg.narrow .ef-node-title { font-size: 12px; }
        .energy-flow-svg .ef-tag-name { font-size: 13px; }
        .energy-flow-svg .ef-tag-wert { font-size: 14px; font-weight: 700; }
        .energy-flow-svg .ef-tag-einheit { font-size: 11px; }
        .energy-flow-svg.narrow .ef-tag-name { font-size: 11px; }
        .energy-flow-svg.narrow .ef-tag-wert { font-size: 12px; }
        .energy-flow-svg.narrow .ef-tag-einheit { font-size: 9.5px; }
        .header-timestamps { display: flex; justify-content: space-between; flex-wrap: wrap; gap: 4px 12px; margin-top: 10px; padding-top: 8px; border-top: 1px solid var(--divider-color, #e0e0e0); font-size: 11px; color: var(--secondary-text-color, #999); }
        .status-card-title { display: flex; align-items: center; gap: 8px; margin: 0 0 8px; font-size: 16px; }
        .info-popup-trigger {
          position: relative; display: inline-flex; align-items: center;
        }
        .info-popup {
          display: none; position: absolute; top: calc(100% + 8px); left: 50%;
          transform: translateX(-50%); z-index: 100; width: 380px; max-width: 90vw;
          max-height: 70vh; overflow-y: auto;
          background: var(--card-background-color, #fff); color: var(--primary-text-color, #212121);
          border: 1px solid var(--divider-color, #e0e0e0); border-radius: 12px;
          padding: 16px; box-shadow: 0 4px 24px rgba(0,0,0,0.15);
          font-size: 13px; font-weight: normal; line-height: 1.5; text-align: left;
        }
        .info-popup strong { display: block; font-size: 14px; margin-bottom: 6px; }
        .info-popup p { margin: 6px 0; }
        .info-popup ul { margin: 6px 0; padding-left: 20px; }
        .info-popup li { margin: 3px 0; }
        .info-popup-trigger:hover .info-popup,
        .info-popup-trigger:focus-within .info-popup,
        .info-popup-trigger.active .info-popup { display: block; }
        .info-modal {
          background: var(--card-background-color, #fff); color: var(--primary-text-color, #212121);
          border-radius: 16px; width: 850px; max-width: 100%;
          max-height: calc(100vh - 32px); overflow-y: auto;
          padding: 28px; position: relative;
          box-shadow: 0 8px 40px rgba(0,0,0,0.3);
          font-size: 14px; line-height: 1.6;
        }
        @media (max-width: 600px) {
          .info-modal {
            width: 100%; height: 100%; max-height: 100%;
            border-radius: 0; padding: 16px;
          }
        }
        @keyframes spin { to { transform: rotate(360deg); } }
        .manual-spinner {
          width: 40px; height: 40px; border-radius: 50%;
          border: 4px solid var(--divider-color, #e0e0e0);
          border-top-color: var(--primary-color, #03a9f4);
          animation: spin 0.8s linear infinite;
        }
        .connection-lost { display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: 60vh; text-align: center; }
        .connection-lost-icon { font-size: 48px; color: var(--warning-color, #ffa726); margin-bottom: 8px; }
        .connection-lost h2 { color: var(--primary-text-color); font-weight: 500; margin: 8px 0; }
        .connection-lost p { color: var(--secondary-text-color, #666); font-size: 14px; margin: 4px 0 24px; }
        .connection-lost-spinner { width: 32px; height: 32px; border: 3px solid var(--divider-color, #e0e0e0); border-top-color: var(--warning-color, #ffa726); border-radius: 50%; animation: conn-spin 1s linear infinite; }
        @keyframes conn-spin { to { transform: rotate(360deg); } }

        /* Energy Flow Diagram */

        /* Live Values Card */
        .val-green { color: #4CAF50; }
        .val-red { color: #f44336; }
        .val-orange { color: #FF9800; }
        .val-blue { color: #2196F3; }
        .toast {
          position: fixed;
          left: 50%;
          bottom: 32px;
          transform: translateX(-50%);
          max-width: min(90vw, 560px);
          padding: 14px 20px;
          border-radius: 10px;
          color: #fff;
          font-size: 14px;
          line-height: 1.45;
          box-shadow: 0 8px 24px rgba(0,0,0,0.25);
          z-index: 9999;
          display: flex;
          align-items: flex-start;
          gap: 12px;
          animation: toast-in 0.22s ease-out;
        }
        .toast-error { background: #c62828; }
        .toast-info { background: #1976d2; }
        .toast-success { background: #2e7d32; }
        .toast-close {
          background: transparent;
          border: none;
          color: rgba(255,255,255,0.9);
          font-size: 18px;
          line-height: 1;
          cursor: pointer;
          padding: 0 0 0 4px;
          margin-left: auto;
        }
        .toast-close:hover { color: #fff; }
        @keyframes toast-in {
          from { opacity: 0; transform: translate(-50%, 12px); }
          to   { opacity: 1; transform: translate(-50%, 0); }
        }
        /* ── Handy / Touch ─────────────────────────────────────────────
           Gebündelt am Ende, damit diese Regeln die darüberstehenden
           Grundwerte überschreiben. Grundlage: Apple gibt 44 px als
           kleinstes Tipp-Ziel vor, iOS hält Hover-Zustände nach einem Tipp
           fest, und der Bereich hinter dem Home-Indikator gehört nicht dem
           Inhalt. Home Assistant liefert die sichere Fläche als
           --safe-area-inset-*; env() steht als Rückfall daneben, damit es
           auch in älteren HA-Versionen stimmt. */
        :host { -webkit-tap-highlight-color: transparent; }
        /* Ein zu breites Element (Info-Blase, Diagramm) darf nie die ganze
           Seite querscrollbar machen. */
        .content { overflow-x: clip; }
        .activity-timeline { overscroll-behavior-y: contain; }
        /* Der Fahrplan zeichnet in Kartenbreite und braucht keinen
           Querscroll mehr; bleibt als Netz für Extremfälle. pan-y hält das
           vertikale Blättern der Seite frei, während waagrechtes Wischen im
           Diagramm den Werte-Zeiger führt. contain verhindert, dass ein
           Wischen am Rand die Zurück-Geste der App auslöst. */
        .sched-scroll { overflow-x: auto; overscroll-behavior-x: contain; touch-action: pan-x pan-y; }
        .sched-chart-card svg { touch-action: pan-y; }
        @media (pointer: fine) { .sched-chart-card svg { cursor: crosshair; } }
        /* Legende des Optimierungsplans: jeder Eintrag schaltet seine Kurve.
           Kein .btn-tap — dessen 44 px Mindesthöhe würden bei bis zu zwölf
           Einträgen drei Zeilen Leerraum über das Diagramm legen. Das
           Tippziel wächst stattdessen über das Innenmaß. */
        .sched-legend {
          appearance: none; border: 0; background: none;
          padding: 6px 4px; margin: 0 10px 0 0; border-radius: 5px;
          font: inherit; font-size: 12px; color: var(--secondary-text-color);
          display: inline-flex; align-items: center; gap: 5px;
          white-space: nowrap; cursor: pointer;
        }
        .sched-legend:hover { background: var(--divider-color); }
        .sched-legend:focus-visible {
          outline: 2px solid var(--primary-color); outline-offset: 1px;
        }
        .toast { bottom: calc(32px + var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px))); }
        .dialog-overlay {
          box-sizing: border-box;
          padding: var(--safe-area-inset-top, env(safe-area-inset-top, 0px)) 0
                   var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
        }
        .dialog-card { max-height: 85dvh; }

        /* Tipp-Ziele: sichtbar bleibt alles gleich groß, die Trefferfläche
           wächst auf 44 px. */
        .mode-toggle { position: relative; }
        .mode-toggle::before { content: ""; position: absolute; inset: -8px -6px; border-radius: 22px; }
        .toolbar button { min-width: 44px; min-height: 44px; display: inline-flex; align-items: center; justify-content: center; }
        .status-view-pills { align-items: center; padding: 2px; }
        .view-pill { min-height: 44px; min-width: 44px; }
        .btn-secondary { min-height: 44px; }
        /* Karten-Köpfe: die 44-px-Trefferfläche nur dort, wo wirklich
           getippt wird — mit der Maus machte sie zugeklappte Karten zu
           hoch (Nutzer-Feedback 27.08.). */
        @media (pointer: coarse) {
          .card > [data-action^="toggle-"] { min-height: 44px; }
        }
        .btn-tap { min-height: 44px; display: inline-flex; align-items: center; gap: 4px; font-size: 13px; }
        .log-filter {
          font-size: 14px; padding: 8px 10px; min-height: 44px;
          background: var(--card-background-color); color: var(--primary-text-color);
          border: 1px solid var(--divider-color); border-radius: 8px; font-family: inherit;
        }
        .log-checkbox {
          display: flex; align-items: center; gap: 6px; min-height: 44px; padding: 0 4px;
          font-size: 13px; color: var(--secondary-text-color); cursor: pointer; user-select: none;
        }
        .info-popup-trigger { min-width: 34px; min-height: 34px; justify-content: center; }

        /* Tipp-Rückmeldung statt Hover-Rückmeldung */
        .card > [data-action^="toggle-"]:active { background: var(--secondary-background-color, rgba(0,0,0,0.05)); border-radius: 8px; }
        .hlv-clickable:active { background: var(--secondary-background-color, rgba(0,0,0,0.08)); }
        .view-pill:active, .btn-link:active, .btn-primary:active, .btn-secondary:active { opacity: 0.75; }

        @media (hover: none) {
          /* Ohne Maus bleibt ein Hover-Zustand nach dem Tippen hängen, bis
             woanders getippt wird. Deshalb hier zurücknehmen. */
          .toolbar button:hover { background: none; }
          .hlv-clickable:hover { background: transparent; }
          .view-pill:hover { color: var(--secondary-text-color, #666); }
          .view-pill.active:hover { color: var(--primary-color, #03a9f4); }
          .btn-link:hover { opacity: 1; }
          .toast-close:hover { color: rgba(255,255,255,0.9); }
          .info-popup-trigger:hover .info-popup { display: none; }
          .info-popup-trigger.active .info-popup { display: block; }
        }

        @media (max-width: 600px) {
          /* Polster: 16 px Seitenrand plus 24 px Kartenrand haben von 390 px
             Bildschirmbreite 80 px gekostet — ein Fünftel, das den
             Diagrammen fehlte. */
          .content { padding: 8px; }
          .card { padding: 10px 16px; }
          .chart-card { padding: 12px; }
          .header-card { padding: 14px; }
          /* Drei Spalten ergaben ~100 px je Zelle; „2,50 kW (Entladung)"
             braucht 130 px und lief über den Kartenrand hinaus. */
          .header-grid { grid-template-columns: repeat(2, 1fr); gap: 10px; }
          /* Der negative Rand zog die Zellen 12 px breiter als ihre Spalte
             und schob die rechte Spalte ueber das Raster hinaus. */
          .hlv-clickable { margin: 0; padding: 4px 0; }
          .header-timestamps { font-size: 12px; }
          .hlv-label { font-size: 11px; }
          .activity-badge { font-size: 11px; }
          .log-filter { font-size: 16px; }
          /* Unter 16 px zoomt iOS beim Hineintippen in ein Feld und bleibt
             gezoomt. */
          select, input:not([type="checkbox"]), textarea { font-size: 16px; }
          /* Zweiter Scrollbereich in der Seite: am Handy fängt er das
             Blättern ab. Die Liste lädt ohnehin über „Mehr laden" nach. */
          .activity-timeline { max-height: none; }
          /* Die 380 px breite Blase ragte neben dem Auslöser aus dem Bild.
             Am Handy steht sie deshalb als Blatt am unteren Rand. */
          .info-popup {
            position: fixed; left: 8px; right: 8px; top: auto;
            bottom: calc(12px + var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px)));
            width: auto; max-width: none; transform: none; max-height: 60dvh;
          }
        }
      </style>
      <div class="toolbar">
        <button class="menu-btn" data-action="toggle-sidebar" title="Men\u00fc">
          <ha-icon icon="mdi:menu"></ha-icon>
        </button>
        <h1>EEG Energy Optimizer</h1>
        <div class="toolbar-actions">${headerRight}</div>
      </div>
      ${content}
      ${this._toast ? `
        <div class="toast toast-${this._toast.type}" role="alert">
          <ha-icon icon="mdi:${this._toast.type === "error" ? "alert-circle" : this._toast.type === "success" ? "check-circle" : "information"}"></ha-icon>
          <span>${this._escapeHtml(this._toast.msg)}</span>
          <button class="toast-close" data-action="dismiss-toast" title="Schlie\u00dfen">\u00d7</button>
        </div>
      ` : ""}
    `;

    // After innerHTML, populate entity datalists
    // Auch in den Einstellungen: beim Quellenwechsel der PV-Prognose stehen
    // dort die Prognose-Sensoren zur Wahl.
    if ((this._view === "wizard" || this._view === "settings") && this._hass) {
      requestAnimationFrame(() => this._bindEntityPickers());
    }
    // Ladestand-Regler „Auto als Batterie": Farben, Marke und Legende.
    if (this._view === "settings") this._autoReglerSync("settings_");
  }

  // Bewegt die Punkte im Energieflussdiagramm (siehe _renderEnergyFlow).
  // Die Lage eines Punkts hängt nur von der Uhr und seinem Fluss ab, darum
  // laufen die Punkte über das Neuzeichnen hinweg ruhig weiter; ändert
  // sich mit der Leistung das Tempo, geht es von der aktuellen Stelle aus
  // weiter. Rund 30 Bilder je Sekunde reichen und schonen Wandtablets.
  _efAnimiere() {
    if (this._efRaf) return;
    let zuletzt = 0;
    const schritt = jetzt => {
      this._efRaf = null;
      const punkte = this._shadow?.querySelectorAll?.("circle.ef-punkt");
      if (!punkte || !punkte.length || !this.isConnected) { this._efFluesse = null; return; }
      this._efRaf = requestAnimationFrame(schritt);
      if (jetzt - zuletzt < 30) return;
      zuletzt = jetzt;
      const t = jetzt / 1000;
      const fluesse = this._efFluesse || (this._efFluesse = new Map());
      const gesehen = new Set();
      const bahnen = new Map();
      punkte.forEach(c => {
        const key = c.dataset.fluss, dur = +c.dataset.dur || 1;
        gesehen.add(key);
        let fl = fluesse.get(key);
        if (!fl) fluesse.set(key, fl = { f0: 0, t0: t, dur });
        else if (fl.dur !== dur) {
          fl.f0 = (fl.f0 + (t - fl.t0) / fl.dur) % 1;
          fl.t0 = t;
          fl.dur = dur;
        }
        const anteil = (fl.f0 + (t - fl.t0) / fl.dur + (+c.dataset.versatz || 0)) % 1;
        let b = bahnen.get(key);
        if (!b) {
          const el = this._shadow.querySelector(`path.flow-line[data-fluss="${key}"]`);
          if (!el) return;
          bahnen.set(key, b = { el, len: el.getTotalLength() });
        }
        const pt = b.el.getPointAtLength(anteil * b.len);
        c.setAttribute("cx", pt.x.toFixed(1));
        c.setAttribute("cy", pt.y.toFixed(1));
      });
      fluesse.forEach((_, k) => { if (!gesehen.has(k)) fluesse.delete(k); });
    };
    this._efRaf = requestAnimationFrame(schritt);
  }

  disconnectedCallback() {
    window.__eegPanelConnected = false;
    this._disconnectedAt = Date.now();
    this._unsubscribeActivityEvents();
    if (this._onVisibilityChange) {
      document.removeEventListener("visibilitychange", this._onVisibilityChange);
    }
    if (this._resizeObserver) {
      try { this._resizeObserver.disconnect(); } catch (_) { /* schon weg */ }
      this._resizeObserver = null;
    }
    if (this._onScrollHide) {
      window.removeEventListener("scroll", this._onScrollHide, { capture: true });
    }
    if (this._resizeTimer) { clearTimeout(this._resizeTimer); this._resizeTimer = null; }
    if (this._diagnoseTimer) { clearTimeout(this._diagnoseTimer); this._diagnoseTimer = null; }
    this._stopTelemetryRefresh();
  }

  connectedCallback() {
    this._disconnectedAt = null;
    window.__eegPanelConnected = true;
    // Re-register visibilitychange listener (disconnectedCallback removes it)
    if (this._onVisibilityChange) {
      document.addEventListener("visibilitychange", this._onVisibilityChange);
    }
    // If already initialized before detach, re-init data + subscription
    if (this._hass && this._initialized) {
      console.info("EEG Energy Optimizer: panel reattached, refreshing");
      this._loadConfigPending = false;
      this._loadConfigWithRetry();
      // Eine laufende Diagnose weiter verfolgen — das Abhängen hat ihren
      // Abfrage-Timer abgeräumt.
      if (this._diagnose?.laeuft) this._loadDiagnose();
    }
    // Start watchdog
    this._startWatchdog();
    this._startTelemetryRefresh();
    this._startResizeObserver();
  }

  _startTelemetryRefresh() {
    this._stopTelemetryRefresh();
    // Backend flusht alle 60 min — wir refreshen den Status alle 60 s,
    // damit Dashboard ("EEG-Statistik: HH:MM:SS") nicht hängenbleibt.
    this._telemetryRefreshInterval = setInterval(() => {
      if (!this._hass || !this._initialized) return;
      this._hass.callWS({ type: "eeg_optimizer/telemetry_get_status" })
        .then(s => {
          const old = this._telemetryStatus || {};
          if (
            old.last_send_at !== s.last_send_at ||
            old.queue_size !== s.queue_size ||
            old.registered !== s.registered
          ) {
            this._telemetryStatus = s;
            this._render();
          } else {
            this._telemetryStatus = s;
          }
        })
        .catch(() => { /* ignore — UI bleibt mit altem Status */ });
    }, 60000);
  }

  _stopTelemetryRefresh() {
    if (this._telemetryRefreshInterval) {
      clearInterval(this._telemetryRefreshInterval);
      this._telemetryRefreshInterval = null;
    }
  }

  _startWatchdog() {
    this._stopWatchdog();
    this._watchdogInterval = setInterval(() => {
      // Disconnection recovery: element was removed from DOM by HA.
      // Check URL NOW (not at disconnect time) — HA updates the URL
      // after removing the element, so we must wait before checking.
      if (!this.isConnected && this._disconnectedAt) {
        const disconnectedFor = Date.now() - this._disconnectedAt;
        if (disconnectedFor > 3000) {
          // User navigated away → URL changed → stop watchdog, no recovery
          if (window.location.pathname !== "/eeg-optimizer") {
            this._disconnectedAt = null;
            this._stopWatchdog();
            return;
          }
          // Check if a new panel instance has connected in the meantime
          if (window.__eegPanelConnected) {
            this._disconnectedAt = null;
            this._stopWatchdog();
            return;
          }
          // No active panel on /eeg-optimizer → reload to recover
          console.warn("EEG: panel removed while on /eeg-optimizer — reloading");
          this._stopWatchdog();
          window.location.reload();
          return;
        }
      }

      // Remaining checks only when tab is visible
      if (document.visibilityState !== "visible" || !this._initialized) return;

      // Check for missing content
      if (this._shadow && !this._shadow.querySelector(".content")) {
        console.warn("EEG: content missing, re-rendering");
        this._render();
      }

      const elapsed = Date.now() - this._lastHassUpdate;
      if (elapsed > 120000) {
        console.warn("EEG: no hass update for " + Math.round(elapsed / 1000) + "s, reloading config");
        this._loadConfigPending = false;
        this._loadConfigWithRetry();
      }
    }, 5000);
  }

  _stopWatchdog() {
    if (this._watchdogInterval) {
      clearInterval(this._watchdogInterval);
      this._watchdogInterval = null;
    }
  }
}

customElements.define("eeg-optimizer-panel", EegOptimizerPanel);

} // end duplicate-load guard
