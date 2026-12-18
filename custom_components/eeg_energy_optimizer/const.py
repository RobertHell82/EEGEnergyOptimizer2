"""Constants for EEG Energy Optimizer integration."""

DOMAIN = "eeg_energy_optimizer"

CONF_INVERTER_TYPE = "inverter_type"
CONF_BATTERY_SOC_SENSOR = "battery_soc_sensor"
CONF_BATTERY_CAPACITY_SENSOR = "battery_capacity_sensor"
CONF_BATTERY_CAPACITY_KWH = "battery_capacity_kwh"
# Optional: Anlagen-Spitzenleistung in kWp. Wird ins Profile-Payload an
# das Telemetrie-Backend mitgesendet (Sanity-Caps gegen unrealistische
# predicted_pv_kwh-Werte). Wenn nicht gesetzt → null im Payload.
CONF_PV_PEAK_KWP = "pv_peak_kwp"
# AC-Grenzleistung des Wechselrichters in kW. Leer/0 = aus CONF_PV_PEAK_KWP
# abgeleitet. Begrenzt im Fahrplan die Summe aus Einspeisung und Hauslast.
CONF_INVERTER_AC_LIMIT_KW = "inverter_ac_limit_kw"
CONF_PV_POWER_SENSOR = "pv_power_sensor"
CONF_GRID_POWER_SENSOR = "grid_power_sensor"
CONF_BATTERY_POWER_SENSOR = "battery_power_sensor"
# Optional split-sensor pairs — used when an inverter exposes only directional
# (positive-only) sensors instead of one signed sensor (e.g. Fronius).
# When both *_export/*_charge AND *_import/*_discharge are set, the signed
# value is computed as (export − import) / (charge − discharge).
# The single-sensor convention (with INVERTER_SIGN_CONVENTIONS) still
# applies whenever the pair is incomplete.
CONF_GRID_POWER_EXPORT_SENSOR = "grid_power_export_sensor"
CONF_GRID_POWER_IMPORT_SENSOR = "grid_power_import_sensor"
CONF_BATTERY_POWER_CHARGE_SENSOR = "battery_power_charge_sensor"
CONF_BATTERY_POWER_DISCHARGE_SENSOR = "battery_power_discharge_sensor"
CONF_HUAWEI_DEVICE_ID = "huawei_device_id"
# Multi-Inverter (Master/Slave): Liste aller huawei_solar-Batteriegeräte.
# Jedes Gerät hat eine eigene Batterie mit eigenem SOC/Kapazität/Ladelimit
# und eigenen forcible_charge/discharge-Services. CONF_HUAWEI_DEVICE_ID
# bleibt als Legacy-Single-Key bestehen (Fallback für Bestandsanlagen).
CONF_HUAWEI_DEVICE_IDS = "huawei_device_ids"
# Manuelle Einzelkapazität pro Batteriegerät: {device_id: kwh}. Nötig, weil
# huawei_solar bei manchen Anlagen keinen Akkukapazitäts-Sensor mit Wert
# liefert — ohne Einzelkapazitäten kann der kapazitätsgewichtete Combined-SOC
# nicht berechnet werden. Sensorwert (falls vorhanden) hat Vorrang.

INVERTER_TYPE_HUAWEI = "huawei_sun2000"
INVERTER_TYPE_SOLAX = "solax_gen4"
INVERTER_TYPE_FRONIUS = "fronius_gen24"
INVERTER_TYPE_KOSTAL = "kostal_plenticore"
INVERTER_TYPE_SMA = "sma_smart_energy"
INVERTER_TYPE_SIGENERGY = "sigenergy_sigenstor"
INVERTER_TYPE_VICTRON = "victron_ess"

# Sign conventions per inverter type for battery and grid power sensors.
# battery_sign: +1 = positive means charging (Huawei), -1 = positive means discharging (SolaX)
# grid_sign:    +1 = positive means export (Huawei),   -1 = positive means import (SolaX)
INVERTER_SIGN_CONVENTIONS = {
    "huawei_sun2000": {"battery_sign": 1, "grid_sign": 1},
    "solax_gen4":     {"battery_sign": -1, "grid_sign": -1},
    # Fronius exposes only directional sensors (charging/discharging,
    # netzeinspeisung/netzbezug) — never a single signed value. The setup
    # therefore creates synthetic combined sensors that are *already canonical*
    # (positive = charging / positive = export). Sign convention = identity.
    "fronius_gen24": {"battery_sign": 1, "grid_sign": 1},
    # Kostal REST sensors (kostal_plenticore): "Battery Power" positive =
    # discharging (matches Modbus register 582), "Grid Power" positive =
    # Bezug/import (matches Modbus register 252) → both inverted to our
    # canonical convention. AM GERÄT VERIFIZIEREN (Beta-Checkliste Punkt 4).
    "kostal_plenticore": {"battery_sign": -1, "grid_sign": -1},
    # SMA (`sma` WebConnect integration) exposes only directional pairs
    # (battery_power_charge_total/…_discharge_total, metering_power_supplied/
    # …_absorbed) — same situation as Fronius: the setup creates synthetic
    # combined sensors that are already canonical. Sign convention = identity.
    "sma_smart_energy": {"battery_sign": 1, "grid_sign": 1},
    # Sigenergy (HACS-Integration `sigen`, TypQxQ): Anlagen-Sensoren in kW,
    # roh aus den Registern. 30037 ESS-Leistung positiv = laden (wie bei uns,
    # an der Testanlage bestätigt), 30005 Netzleistung positiv = BEZUG →
    # Netz-Vorzeichen gedreht. Am Gerät bei Einspeisung gegenprüfen
    # (binary_sensor …exporting_to_grid muss dann „on" sein).
    "sigenergy_sigenstor": {"battery_sign": 1, "grid_sign": -1},
    # Victron (HA-Integration `victron_gx`, MQTT): Venus-OS-D-Bus-Werte in W,
    # roh durchgereicht. Dc/Battery/Power positiv = laden (wie bei uns),
    # Netzleistung (Netzzähler Ac/Power bzw. Ac/Grid/L1/Power) positiv =
    # BEZUG → Netz-Vorzeichen gedreht. Am Gerät bei Einspeisung gegenprüfen.
    "victron_ess": {"battery_sign": 1, "grid_sign": -1},
}

# Huawei EMMA-Energiemanagement: Die Einspeiseleistung des EMMA-Geräts
# (entity_id-Präfix "sensor.emma…", z. B. sensor.emma_einspeiseleistung)
# liefert das Netz-Vorzeichen umgekehrt gegenüber der normalen SUN2000-
# Konvention. Wird ein solcher Sensor bei einem Huawei-Setup als Netz-Sensor
# konfiguriert, dreht resolve_sign das grid_sign um (siehe
# power_readings.resolve_sign). Die EMMA-Batterieleistung folgt der normalen
# Konvention und wird NICHT invertiert.
EMMA_SENSOR_PREFIX = "sensor.emma"

# Entity IDs of the synthetic combined sensors created at setup time when
# the user (or auto-detect) configures pair sensors. Held as constants so
# wizard, backfill, and sensor platform agree on the names.
COMBINED_BATTERY_POWER_SENSOR_ID = "sensor.eeg_energy_optimizer_battery_power"
COMBINED_GRID_POWER_SENSOR_ID = "sensor.eeg_energy_optimizer_grid_power"
# Multi-battery driver-side combined sensors (currently Huawei Master/Slave).
# Pinned so Wizard, Optimizer-Snapshot, and frontend dashboard agree on the
# entity names without depending on HA's slugify rules.
COMBINED_BATTERY_SOC_SENSOR_ID = "sensor.eeg_energy_optimizer_combined_soc"
COMBINED_BATTERY_CAPACITY_SENSOR_ID = "sensor.eeg_energy_optimizer_combined_capacity"

CONF_FRONIUS_MODBUS_HOST = "fronius_modbus_host"
CONF_FRONIUS_MODBUS_PORT = "fronius_modbus_port"
DEFAULT_FRONIUS_MODBUS_PORT = 502

CONF_KOSTAL_MODBUS_HOST = "kostal_modbus_host"
CONF_KOSTAL_MODBUS_PORT = "kostal_modbus_port"
DEFAULT_KOSTAL_MODBUS_PORT = 1502

CONF_SMA_MODBUS_HOST = "sma_modbus_host"
CONF_SMA_MODBUS_PORT = "sma_modbus_port"
DEFAULT_SMA_MODBUS_PORT = 502

CONF_PV_POWER_SENSOR_2 = "pv_power_sensor_2"
# Optionaler zweiter Batterieleistungs-Sensor (Multi-Inverter, z. B. Huawei
# Master/Slave mit je einer Batterie). Wird in Hausverbrauch- und
# Batterieleistung-Sensor zur ersten Batterie addiert, damit der berechnete
# Hausverbrauch (→ Verbrauchsprofil) das Gesamtsystem abbildet.
CONF_BATTERY_POWER_SENSOR_2 = "battery_power_sensor_2"

# Phase 2: Forecast & Consumption
CONF_FORECAST_SOURCE = "forecast_source"
CONF_FORECAST_REMAINING_ENTITY = "forecast_remaining_entity"
CONF_FORECAST_TOMORROW_ENTITY = "forecast_tomorrow_entity"
CONF_LOOKBACK_WEEKS = "lookback_weeks"

CONSUMPTION_SENSOR = "sensor.eeg_energy_optimizer_hausverbrauch"

FORECAST_SOURCE_SOLCAST = "solcast_solar"
FORECAST_SOURCE_FORECAST_SOLAR = "forecast_solar"
# Eigene Berechnung (pvprognose/): Wetterdaten von Open-Meteo, Anlage aus der
# Konfiguration — keine fremde HA-Integration, kein Schlüssel, kein Konto.
FORECAST_SOURCE_EIGEN = "eigen"
# Modulflächen der eigenen Prognose: Liste aus {name, kwp, neigung, azimut}.
# Azimut als Kompasswert (0 = Nord, 90 = Ost, 180 = Süd, 270 = West) — die
# Konvention von sun.sun und Forecast.Solar in HA; die Umrechnung auf
# Open-Meteo (0 = Süd) passiert in pvprognose/openmeteo.py.
CONF_PV_FLAECHEN = "pv_flaechen"
# Pauschale Systemverluste in Prozent (Verschmutzung, Leitung, Mismatch,
# Wechselrichter, Alterung). 14 % ist der PVWatts-Richtwert.
CONF_PV_VERLUSTE_PCT = "pv_verluste_pct"
DEFAULT_PV_VERLUSTE_PCT = 14.0
# Prognosevergleich (prognosevergleich.py): die jeweils andere Quelle läuft
# mit, ohne zu steuern — Solcast/Forecast.Solar neben der eigenen Berechnung
# oder umgekehrt. Beide werden morgens festgehalten und gegen die Messung
# gestellt; mit eigener Berechnung leiht sich die Reserve den p10 von Solcast.
CONF_PV_PROGNOSE_VERGLEICH = "pv_prognose_vergleich"

DEFAULT_LOOKBACK_WEEKS = 4
# Die Update-Takte sind festverdrahtet (v26 entfernt die alten Konfig-
# Schlüssel): 1 min war ohnehin Minimum und Vorgabe, 15 min genügt für ein
# Profil, das sich nur über Wochen ändert.
DEFAULT_UPDATE_INTERVAL_FAST = 1   # minutes
DEFAULT_UPDATE_INTERVAL_SLOW = 15  # minutes

WEEKDAY_KEYS = ["mo", "di", "mi", "do", "fr", "sa", "so"]

# Batterie-Leistungsgrenze des Fahrplans (battery_power_limit). Historisch
# die Entladeleistung der Zustands-Heuristik — der Schlüssel bleibt gleich
# (gespeicherte Werte werden nie gelöscht), die Bedeutung ist jetzt: maximale
# Lade-/Entladeleistung, mit der der LP-Fahrplan plant.
CONF_DISCHARGE_POWER_KW = "discharge_power_kw"
DEFAULT_DISCHARGE_POWER_KW = 5.0

# Optimizer modes (D-17)
MODE_EIN = "Ein"
# „Test" hieß der nicht steuernde Modus bis 1.5.52 — er rechnete den Plan,
# schrieb aber nichts. Genau das tut jetzt „Aus", und der Name sagt es auch:
# beim Umschalten werden gesetzte Steuerwerte zurückgenommen, das Gerät läuft
# im Automatikmodus. Die Konstante bleibt, damit ein gespeicherter Zustand
# aus einer Vorsession weiter erkannt (und auf „Aus" abgebildet) wird.
MODE_TEST = "Test"
MODE_AUS = "Aus"
OPTIMIZER_MODES = [MODE_EIN, MODE_AUS]

# Startup grace period: delay inverter commands after HA restart
# to let sensors (PV forecast, sun.sun) settle with valid data
STARTUP_GRACE_SECONDS = 90

# ---------------------------------------------------------------------------
# Fahrplan-Executor (schedule_executor.py)
# ---------------------------------------------------------------------------
# Einspeisegrenze für den Fahrplan. Bewusst NICHT der alte Schlüssel
# enable_feedin_limit — der meinte den eigenen Einspeisebegrenzungs-Regler.
# Diese Grenze fließt ins LP-Modell ein und aktiviert Guard 1 (Ladelimit
# anheben, wenn die gemessene Einspeisung am Limit klebt = stille Abregelung).
CONF_GRID_EXPORT_LIMIT_ENABLED = "grid_export_limit_enabled"
CONF_GRID_EXPORT_LIMIT_KW = "grid_export_limit_kw"
DEFAULT_GRID_EXPORT_LIMIT_ENABLED = False
DEFAULT_GRID_EXPORT_LIMIT_KW = 4.0

# Guard 1 — Ladelimit anheben, wenn die Einspeisung am Limit klebt.
GUARD_EXPORT_STICKY_BAND_KW = 0.1   # „klebt am Limit“-Band (±100 W)
# Anhebeschritt: im 30-s-Takt 1 kW/min Aufholrate — klein genug, dass ein
# Überschwinger im nächsten Takt korrigierbar bleibt.
GUARD_CHARGE_STEP_KW = 0.5
GUARD_EXPORT_RELEASE_KW = 0.3       # Rücknahme erst unter Grenze − 0,3 kW
# Rücknahme: Anteil des Abstands zum Fahrplanwert, der je Lauf abgebaut wird.
# Anders als beim Anheben ist das Ziel hier bekannt — es gibt nichts zu
# ertasten. Mit festen 0,5-kW-Schritten brauchte ein Limit, das sich bis ans
# Hardware-Maximum hochgearbeitet hat, über 13 Minuten zurück; ein Slot dauert
# 15. Halbierend sind es rund 7 Läufe (3,5 min), und weil jeder Schritt
# kleiner wird als der vorige, nähert sich das Limit an, statt zu überschwingen
# — ein Sprung direkt auf den Planwert würde den ganzen Überschuss auf einmal
# ins Netz schicken und eine Abregelung auslösen.
GUARD_CHARGE_RELEASE_FACTOR = 0.5

# Guard 2 — Wirkungsgradkorrektur. Sollwert = benötigte Leistung / Wert.
#
# BLEIBT AUF 1.0 — gemessen, nicht geraten (Nacht 24./25.08.2026, 63
# eingeschwungene Abschnitte): der Wechselrichter liefert konstant 59 W
# weniger als befohlen, UNABHÄNGIG von der befohlenen Leistung. Bei 0,86 kW
# fehlen 0,059 kW, bei 1,71 kW fehlen 0,057 kW. Ein Wirkungsgrad würde
# proportional wachsen (bei 1,71 kW wären es 0,12 kW) — er tut es nicht.
# Theil-Sen über alle Abschnitte: Steigung 0,987, also ≈ 1.
#
# Ein fester Abzug lässt sich mit dieser Konstante nicht abbilden: eine
# Division durch 0,93 schlüge bei 5 kW 317 W auf, wo 59 W fehlen. Und
# 59 W liegen unter dem Totband (EXECUTOR_DISCHARGE_DEADBAND_KW = 0,2),
# die Korrektur würde also meist nicht einmal geschrieben.
#
# Offen bleibt: alle Messpunkte lagen zwischen 0,47 und 1,86 kW. Ein
# zusätzlicher Faktor oberhalb 2 kW ist damit nicht ausgeschlossen.
# Details in CHAMO.md, Abschnitt „Gemessen: Entlade-Nachführung".
GUARD_DISCHARGE_EFFICIENCY = 1.0

# Not-Aus für Guard 2: Ohne den alten Grid-Import-Watchdog wäre eine
# Entladung ungesichert, wenn der Netz-Sensor falsch liest oder die Hauslast
# dauerhaft über der Entladeleistung liegt (Strom kaufen um ihn billiger zu
# verkaufen). Netzbezug über 1 kW in drei aufeinanderfolgenden Guard-Läufen
# (~90 s) → Freigabe, Sperre bis zum nächsten Slotwechsel.
GUARD_EMERGENCY_IMPORT_KW = 1.0
GUARD_EMERGENCY_IMPORT_RUNS = 3
# Zweite, zeitliche Sperre nach einem Not-Aus. Der Not-Aus überwacht bewusst
# auch dann, wenn gerade kein Fahrplan vorliegt — dann gibt es aber keinen
# Slot, an den sich die Sperre hängen kann. Eine Slotlänge deckt genau den
# Zeitraum ab, für den die Slot-Sperre gedacht ist.
GUARD_EMERGENCY_BLOCK_MINUTES = 15

# Totbänder: Schreiben nur bei relevanter Änderung — der Guard-Lauf kommt
# alle 30 s, geschrieben werden soll aber nur, was den Wechselrichter
# wirklich bewegen würde (NVRAM-Verschleiß-Lektion aus der Hauptintegration).
EXECUTOR_CHARGE_DEADBAND_KW = 0.2
EXECUTOR_DISCHARGE_DEADBAND_KW = 0.2
EXECUTOR_TARGET_SOC_DEADBAND_PCT = 1.0

# Bremse für fehlgeschlagene Schreibvorgänge. Nach einem Fehlschlag bleibt
# der zuletzt BESTÄTIGTE Wert in _written_* stehen, während der Sollwert
# weiterwandert — ab der ersten verfehlten Schreibung liegt die Differenz
# über dem Totband und JEDER Guard-Lauf schreibt neu. Aus einem abgelehnten
# Wert wurden so 1258 Fehlversuche an einem Tag (Grünbach, 21.09.2026), und
# das Log war nicht mehr lesbar. Der Abstand verdoppelt sich mit jedem
# Fehlschlag (1, 2, 4, …) bis zu diesem Deckel; ein Zustandswechsel
# (Slot, Art des Eingriffs) versucht es immer sofort wieder.
EXECUTOR_WRITE_RETRY_MAX_RUNS = 10

# Guard 3 — Wirkungskontrolle der erzwungenen Entladung.
#
# Ein ``True`` vom Treiber heißt nur „die Modbus-Schreibvorgänge wurden
# quittiert", nicht „das Gerät tut es". In Grünbach (21.09.2026) hat der
# Executor von 18:15 bis 20:00 durchgehend 1,26 kW Entladung befohlen,
# teilweise mit erfolgreicher Rückmeldung — die Batterie lieferte 0,2–0,6 kW
# (die Hauslast), ins Netz ging in 1¾ Stunden nichts. Niemand hat die Frage
# gestellt, ob der Befehl überhaupt wirkt.
#
# Guard 3 stellt sie: Liefert die Batterie über mehrere Läufe deutlich
# weniger als befohlen, wird der erzwungene Modus einmal gestoppt und frisch
# aufgesetzt — ein halb angekommener Registersatz ist die wahrscheinlichste
# Ursache, und dagegen hilft nur ein sauberer Neuanfang.
#
# Beide Schwellen müssen zusammen greifen: der Anteil allein schlüge bei
# kleinen Sollwerten schon auf Messrauschen an, die absolute Lücke allein
# bei großen Sollwerten nie.
GUARD_WIRKUNG_MIN_ANTEIL = 0.5
GUARD_WIRKUNG_MIN_LUECKE_KW = 0.3
# Sechs Läufe à 30 s = 3 min. Kürzer wäre eine Rampe oder ein träger
# Sensor, länger bliebe von einem 15-Minuten-Slot nichts mehr übrig.
GUARD_WIRKUNG_RUNS = 6
# Eine Netzladung braucht länger, bis sie in der Batterie ankommt: Nach
# jedem Ladebefehl zählt die Prüfung erst nach zehn Läufen (5 min). Fronius
# (Krenn, Kloibhofer, EWA-HAG-0013) und SMA (PRI_RENE_DELLER) meldeten
# „Netzladung kommt nicht an" immer genau 3 min nach dem Befehl, eine
# halbe Stunde später lud die Batterie mit voller Leistung (15.11.–08.12.2026).
NETZLADUNG_ANLAUF_RUNS = 10
# Mehr als zwei Neuanfänge je Slot sind kein Neuanfang mehr, sondern ein
# Flattern zwischen Stopp und Befehl. Danach bleibt es beim Befehl, und der
# Status sagt, dass er wirkungslos ist.
GUARD_WIRKUNG_MAX_NEUVERSUCHE = 2
# Am Ziel-Ladestand DARF die Batterie nichts mehr liefern — das ist kein
# ausbleibender Befehl, sondern ein erfüllter.
GUARD_WIRKUNG_SOC_ABSTAND_PCT = 1.0

# Failsafe: Fahrplan fehlt, ist fehlerhaft oder älter als diese Spanne →
# einmalig async_release(), der Wechselrichter läuft im Automatikmodus weiter.
# Ab diesem Plan-SOC gilt die Batterie als voll. Plant der Fahrplan dann kein
# Laden, ist das keine Blockierabsicht, sondern Platzmangel — wir greifen nicht
# ein und lassen den Standardwert des Wechselrichters stehen.
SCHEDULE_BATTERY_FULL_SOC_PCT = 99.0

SCHEDULE_FAILSAFE_MINUTES = 15

# Über wie viele Stunden der ausgewiesene Optimierungsgewinn MINDESTENS
# gerechnet wird. Der Fahrplan selbst schaut weiter voraus (er braucht die
# zweite Nacht, um heute richtig zu entscheiden) — der Gewinn wird aber nur
# über den Teil ausgewiesen, den die Prognosen tragen: je weiter hinten ein
# Slot liegt, desto mehr ist sein Geldwert Prognose und nicht Plan. Beide
# Seiten des Vergleichs werden über dasselbe Fenster bewertet.
#
# Das Fenster endet an der ersten Mitternacht nach diesen 24 Stunden
# (``_gewinn_slotzahl``): Das Pufferbudget des Heizstabs gilt je
# Kalendertag, und ein Schnitt mitten im Tag zählte die Wärme dessen, der
# sie früher am Tag erzeugt. Grünbach, 28.09.2026, Schnitt 11:45: das LP
# entlud nachts, lud morgens die Batterie und heizte erst am Nachmittag;
# der Standardbetrieb mit voller Batterie heizte 5,5 kWh am Vormittag — im
# Fenster, das LP draußen. Mit dem Tagesende sind beide Tagesbudgets ganz
# drin.
GEWINN_HORIZONT_H = 24.0

# ---------------------------------------------------------------------------
# Heizstab (heizstab/) — ein Fronius Ohmpilot als steuerbare Senke für
# PV-Überschuss, den weder Batterie noch Netz aufnehmen. Direkt per Modbus TCP
# gesteuert; Voraussetzung ist ein vom Gen24 ENTKOPPELTER Ohmpilot, sonst
# schreiben zwei Master auf dasselbe Register.
# ---------------------------------------------------------------------------
CONF_HEIZSTAB_ENABLED = "heizstab_enabled"
CONF_HEIZSTAB_HOST = "heizstab_host"
CONF_HEIZSTAB_PORT = "heizstab_port"
# Maximale Leistung des Heizstabs in kW (Ohmpilot: 3 kW einphasig, 6 bzw.
# 9 kW dreiphasig — der Wert steht auf dem Heizstab, nicht am Ohmpilot).
CONF_HEIZSTAB_MAX_KW = "heizstab_max_kw"
# Maximaltemperatur: bis hierher darf der Heizstab heizen (Hysterese darunter).
CONF_HEIZSTAB_MAXTEMP_C = "heizstab_maxtemp_c"
# Mindesttemperatur: darunter hat der Heizstab Vorrang vor der Einspeisung —
# er nimmt allen PV-Überschuss, auch den unterhalb der Einspeisegrenze, aber
# weder Netz- noch Batteriestrom. 0 = keine Mindesttemperatur.
CONF_HEIZSTAB_MINTEMP_C = "heizstab_mintemp_c"
# Unter der Mindesttemperatur auch aus dem Netz heizen (volle Leistung, eine
# geplante Entladung ins Netz wird derweil unterdrückt). Opt-in — wer keinen
# Netzstrom verheizen will, lässt es aus; die Mindesttemperatur wirkt dann
# nur als Vorrang vor der Einspeisung.
CONF_HEIZSTAB_NETZBEZUG = "heizstab_netzbezug"
# Vorrang bei ungeplantem Überschuss (Einspeisung klebt an der Grenze):
# True = zuerst der Heizstab, das Ladelimit der Batterie wird erst angehoben,
# wenn er gesättigt ist; False = zuerst die Batterie (Guard 1 wie bisher),
# der Heizstab bekommt, was sie nicht mehr aufnimmt.
# Entfallen mit 2.1.1-dev5: Der Überschuss wird immer geteilt, gewichtet
# nach Ladestand (HEIZSTAB_TEILUNG_*). Der Schlüssel bleibt nur stehen,
# damit gespeicherte Konfigurationen nicht stolpern — gelesen wird er
# nicht mehr.
CONF_HEIZSTAB_VORRANG = "heizstab_vorrang"
# Was eine Kilowattstunde Wärme wert ist (EUR/kWh) — der Preis der Energie,
# die sie ersetzt (Gas, Wärmepumpe, Strom). 0 = Wärme bleibt unbewertet.
CONF_HEIZSTAB_WAERMEWERT = "heizstab_waermewert"
DEFAULT_HEIZSTAB_ENABLED = False
DEFAULT_HEIZSTAB_PORT = 502
DEFAULT_HEIZSTAB_MAX_KW = 6.0
DEFAULT_HEIZSTAB_MAXTEMP_C = 80.0
DEFAULT_HEIZSTAB_MINTEMP_C = 0.0
DEFAULT_HEIZSTAB_NETZBEZUG = False
DEFAULT_HEIZSTAB_WAERMEWERT = 0.0
# Entität, die den Heizstab sperrt, solange sie „ein" meldet — gedacht für
# eine zweite Wärmequelle (Holzvergaser, Kessel), die den Puffer selbst
# heizt. Leer = keine Sperre. Bewusst ein einziges Kriterium ohne
# Temperatur- oder PV-Bedingung: Der Schalter sagt alles.
CONF_HEIZSTAB_SPERR_ENTITY = "heizstab_sperr_entity"
# Volumen des Puffers in Litern — die einzige neue Angabe, aus der sich
# berechnet, wie viel Wärme er noch aufnehmen kann. Gemeint ist der Teil,
# den der Heizstab tatsächlich erwärmt (bei Schichtspeichern oft weniger
# als das Typenschild sagt). 0 = unbekannt, dann plant der Fahrplan den
# Heizstab nicht ein (er bekommt weiterhin, was abgeregelt wird).
CONF_HEIZSTAB_PUFFER_LITER = "heizstab_puffer_liter"
DEFAULT_HEIZSTAB_PUFFER_LITER = 0.0

# Spezifische Wärmekapazität von Wasser in Gebrauchseinheiten: 1,163 Wh
# erwärmen einen Liter um ein Kelvin (4,182 kJ/(kg·K) ÷ 3,6 kJ/Wh).
WASSER_WH_PRO_LITER_KELVIN = 1.163

# Verlustaufschlag auf die Wärme, die der Heizstab einbringt: Verluste am
# Heizstab selbst, Wärme, die nicht bis zum Fühler kommt, Schichtung. Ein
# Puffer braucht damit rund ein Zehntel mehr Energie je Kelvin als die reine
# Wasserrechnung sagt. Der Aufschlag wirkt an genau zwei Stellen aus derselben
# Zahl — Pufferbudget (der Plan darf so viel mehr Wärme einplanen) und
# Temperaturprognose (sie steigt entsprechend langsamer) —, damit die Kurve
# genau dann die Maximaltemperatur erreicht, wenn das Budget verheizt ist.
HEIZSTAB_WAERMEVERLUST_PCT = 10.0
PUFFER_WH_PRO_LITER_KELVIN_EFFEKTIV = WASSER_WH_PRO_LITER_KELVIN * (
    1.0 + HEIZSTAB_WAERMEVERLUST_PCT / 100.0
)

# Bereitschaftsverlust des Puffers an die Umgebung, NUR für die
# Temperaturprognose im Fahrplan (das LP kennt keinen Wärmezustand): rund
# 0,12 kW sind bei 600 Litern etwa 0,04 K je Viertelstunde, gut 4 K am Tag —
# so fällt die Kurve über Nacht sichtbar ab, statt flach zu bleiben. Unter
# die Umgebungstemperatur kühlt der Puffer dadurch nicht.
PUFFER_BEREITSCHAFTSVERLUST_KW = 0.12
PUFFER_UMGEBUNG_C = 20.0

# Nachführung: klebt die Einspeisung an der Grenze, ist die wahre Höhe des
# Überschusses unsichtbar (der Wechselrichter regelt bereits ab) — deshalb
# in Schritten nach oben. Dieselben Bänder wie Guard 1 (GUARD_EXPORT_*).
# Nur dort: Liegt das Ziel UNTER der Grenze (Komfort, Fahrplan), ist der
# Überschuss messbar, und angehoben wird um genau ihn — der Schritt ist dann
# bloß die Obergrenze je Lauf (siehe naechster_sollwert, ``tasten``).
HEIZSTAB_STEP_KW = 0.5
# Nach unten ist die Lücke zwar messbar, aber sie sagt nicht, WER sie
# verursacht hat. An einer Anlage mit 4-kW-Einspeisegrenze (Grünbach,
# 13.09.2026) hat genau diese Annahme den Heizstab lahmgelegt: Guard 1 und
# der Heizstab sahen dieselbe Lücke und zogen sie JEDER voll ab — bei 822 W
# Lücke verschwanden 1463 W Last, die Einspeisung schoss auf 4763 W, der
# Wechselrichter regelte ab, und im nächsten Takt klebte es wieder an der
# Grenze. Ergebnis: ein Sägezahn 0 → 1,9 → 0 kW, im Mittel 0,97 statt
# 3,0 kW. Solange noch eingespeist wird, kostet ein zu hoher Sollwert nur
# Ertrag, kein Geld — deshalb anteilig zurück. Erst bei Netzbezug wird
# gekauft, dann geht es weiter sofort und ganz hinunter.
HEIZSTAB_RUECKNAHME_ANTEIL = 0.5
# Ein Aufwärtsschritt braucht Zeit, bis der Wechselrichter die PV nachgeführt
# hat (gemessen 10–30 s). Die Messung im Takt danach zeigt deshalb eine
# Lücke, die keine ist — sie wird einmal übergangen. Bei Netzbezug nicht:
# der ist echt, egal wie frisch der letzte Schritt war.
HEIZSTAB_EINSCHWING_LAEUFE = 1
# Fehlt der Netz-Messwert (Modbus-Timeout des Zählers, Neustart der
# Quell-Integration), bleibt der Sollwert so viele Läufe stehen, bevor er
# auf 0 geht. Sofort abzuschalten kostete Wärme, die nicht wiederkommt: Der
# Weg zurück geht in Schritten von höchstens 0,5 kW je 30 s — bei 3,4 kW
# Plan 3,5 Minuten für einen Messwert, der einen Takt später wieder da war.
# Länger blind weiterzuheizen wäre umgekehrt Netzbezug ohne Zeuge.
HEIZSTAB_NETZ_FEHLT_HALTEN_LAEUFE = 1
# Watchdog des Ohmpilot: 50 s ohne Sollwert → Heizstab aus. Geschrieben
# wird deshalb alle 20 s, unabhängig davon, ob sich der Wert geändert hat.
# Bei den früheren 30 s riss der Watchdog schon, wenn ein einziger Takt
# ausfiel (30 + 30 = 60 > 50) — und ausfallen kann er: Schreiben und Lesen
# teilen sich denselben Modbus-Lock, ein hängendes Lesen kostet bis zu 5 s
# je Register. Mit 20 s übersteht der Heizstab einen verpassten Takt.
HEIZSTAB_WRITE_INTERVAL_S = 20
HEIZSTAB_READ_INTERVAL_S = 10
HEIZSTAB_TIMESYNC_INTERVAL_H = 6
# Steht der Sollwert über null und misst der Ohmpilot trotzdem nichts, ist
# sein Watchdog gerissen (oder jemand hat ihn auf 0 gesetzt). Dann sofort
# nachschreiben, statt bis zum nächsten Schreibtakt zu warten — höchstens
# aber in diesem Abstand, damit ein Gerät, das aus einem anderen Grund nicht
# heizt (Übertemperatur, Defekt), keine Dauerschleife auslöst.
HEIZSTAB_NACHSCHREIBEN_ABSTAND_S = 10
# Maximaltemperatur: gesperrt ab Maximum, frei erst wieder unter Maximum − Hysterese.
HEIZSTAB_TEMP_HYSTERESE_K = 3.0
# Mindesttemperatur: Komfortheizen ab unter Minimum, Ende bei Minimum + Hysterese.
HEIZSTAB_MINTEMP_HYSTERESE_K = 5.0
# Komfort ohne Netzbezug: der Heizstab regelt auf „Einspeisung ≈ 0" — mit
# dieser Marke als Grenze bleibt zwischen 0 und 0,2 kW Einspeisung ein totes
# Band, und ein dauerhafter kleiner Netzbezug ist ausgeschlossen.
HEIZSTAB_KOMFORT_EXPORT_ZIEL_KW = 0.3
# Fahrplan-Betrieb: Sieht der laufende Slot Wärme vor, regelt der Heizstab
# nicht auf die Einspeisegrenze, sondern ebenfalls auf „Einspeisung ≈ 0" —
# gedeckelt auf die geplante Leistung. Das LP hat die Kilowattstunde der
# Wärme zugeschlagen, weil sie mehr bringt als die Einspeisung; die Messung
# entscheidet nur noch, ob sie auch wirklich da ist. Dieselbe Marke wie beim
# Komfortheizen: darunter bliebe ein dauerhafter kleiner Netzbezug möglich.
# Angehoben wird auf dem Weg dorthin um den GEMESSENEN Überschuss, nicht in
# festen Schritten: Mit festen 0,5 kW pendelte der Heizstab um genau einen
# Schritt (Einspeisung 0,25 ≥ 0,2 → +0,5 → Bezug → volle Lücke zurück → …)
# und zog jeden zweiten Takt rund 0,2 kW aus dem Netz — Grünbach,
# 14.09.2026, Ist-Leistung 2,69 ↔ 3,20 kW.
HEIZSTAB_PLAN_EXPORT_ZIEL_KW = 0.3
# Ab diesem Abstand zum Maximum gilt der Heizstab als gesättigt.
HEIZSTAB_SATT_TOLERANZ_KW = 0.05
# Batterieentladung zählt für den Heizstab wie Netzbezug: Die Batterie deckt
# eine Lücke so schnell, dass der Netzzähler bei ≈ 0 bleibt, und die Regel
# auf „Einspeisung ≈ 0" sieht dann nichts. Grünbach, 25.09.2026: PV von 11,5
# auf 3,2 kW, Heizstab 5,4–5,9 kW, Batterie 3–3,8 kW Entladung über fünf
# Minuten, Netz 0,0 kW — der Sollwert stand im toten Band. Darunter ist es
# Standby-Rauschen des Batteriesensors (gemessen bis ~0,06 kW).
HEIZSTAB_BATTERIE_ENTLADUNG_TOLERANZ_KW = 0.1
# Fremdsteuerung: Zieht der Heizstab dauerhaft mehr, als vorgegeben ist,
# schreibt jemand anderes auf dasselbe Modbus-Register — an einer Anlage war
# es die Vorgänger-Integration, deren Keepalive den Sollwert im Sekundentakt
# überschrieb, während unsere 0 alle 30 s kurz durchschlug. Toleranz gegen
# Regelrauschen und die Trägheit beim Herunterfahren, Dauer gegen den
# normalen Rampenvorgang: Der Ohmpilot ist in weit unter einer Minute unten.
HEIZSTAB_KONFLIKT_TOLERANZ_KW = 0.3
HEIZSTAB_KONFLIKT_MINUTEN = 3.0
# Die Gegenprobe: Das Gerät zieht dauerhaft deutlich WENIGER als vorgegeben.
# In Grünbach (14.09.2026) fiel die Ist-Leistung bei unverändertem Sollwert
# von 2,62 kW minutenlang auf 0 und schoss danach auf 3,2 kW — 70-mal an
# einem Vormittag, die längste Phase 13 Minuten. Gemeldet hat das nichts:
# `fremdsteuerung` prüft nur die andere Richtung, und Schreibfehler gab es
# keine. Das kostet direkt Wärme, deshalb kürzer als die Karenz oben — aber
# lang genug, dass die Rampe nach einem Sprung nicht als Fehler zählt.
HEIZSTAB_FOLGT_NICHT_TOLERANZ_KW = 0.5
HEIZSTAB_FOLGT_NICHT_MINUTEN = 2.0

# Aufteilung des Überschusses ohne Heizstab-Vorrang. Nicht „erst die Batterie,
# dann der Heizstab", sondern beide gleichzeitig — mit einem Anteil, der vom
# Ladestand abhängt: Eine fast leere Batterie hat Vorrang, denn ihre Energie
# trägt durch die Nacht, die Wärme nicht. Ab HEIZSTAB_TEILUNG_SOC_VOLL_PCT
# teilen sich beide den Überschuss hälftig.
# Unterhalb der Mindesttemperatur gilt nichts davon: Dann hat der Heizstab
# Vorrang, mit voller Leistung (siehe HeizstabController.komfort_aktiv).
HEIZSTAB_TEILUNG_SOC_LEER_PCT = 20.0
HEIZSTAB_TEILUNG_SOC_VOLL_PCT = 50.0
HEIZSTAB_TEILUNG_MAX_ANTEIL = 0.5
# Über HEIZSTAB_TEILUNG_SOC_VOLL_PCT hinaus wächst der Anteil weiter, bis der
# Heizstab bei vollem Speicher alles bekommt: Was die Batterie nicht mehr
# aufnehmen kann, ihr trotzdem zu reservieren, verschenkt den Überschuss. In
# Grünbach stand der Deckel bei 94 % Ladestand immer noch auf 3 von 6 kW,
# während die Batterie nur mit 0,7 kW lud und die PV abgeregelt wurde. Der
# Deckel entfiel erst bei „gesättigt" — also am Ladelimit-Maximum, das bei
# gedrosselter Ladung nie erreicht wird.

# ------------------------------------------------------------------
# Phase 8: Telemetry (v1.1)
# ------------------------------------------------------------------
# Backend-URL und Bootstrap-Token werden nur im RELEASE-Repo gefüllt.
# Im DEV-Repo bleiben sie leer → TelemetryReporter ist ein No-Op.
# Siehe .planning/milestones/v1.1-phases/08-ha-reporter-modul/08-CONTEXT.md, D-01.
TELEMETRY_BACKEND_URL = "https://telemetry.ew-ansfelden.cc"
# Siehe 08-CONTEXT.md D-01 — Bootstrap-Token gibt Anlagen das Recht, sich am Backend
# einmalig zu registrieren. Pro Anlage wird ein eigener api_key generiert; der hardcoded
# Bootstrap-Token dient nur als IP-Rate-Limit-Schutz, nicht als echte Authentifizierung.
TELEMETRY_BOOTSTRAP_TOKEN = "4c604d119e5e4c08f0a020e3d2aab487bcd05ab62de3fcaf0dd9138185744fa6"

# Storage-Keys (D-04, D-06). Identity und Buffer nutzen GETRENNTE Dateien,
# damit ein korrupter Buffer die Identity nicht zerstören kann.
STORAGE_TELEMETRY = f"{DOMAIN}.telemetry"
STORAGE_TELEMETRY_BUFFER = f"{DOMAIN}.telemetry_buffer"
# Warteschlange der Momentaufnahmen (je Eintrag, Schlüssel
# ``{DOMAIN}_{entry_id}_telemetry_snapshots``). Sie wird nur stündlich
# gesendet; im Speicher allein ging bei jedem Neustart bis zu eine Stunde
# verloren — nach dem Update auf 2.1.30 fehlte der 13:03-Snapshot fast der
# ganzen Flotte (29.09.2026).
STORAGE_TELEMETRY_SNAPSHOTS_SUFFIX = "telemetry_snapshots"

# Schonfrist nach dem Start. In den ersten Minuten liefern die Quell-
# Integrationen noch nichts: ``huawei_solar`` hat keinen Ladestand, also
# scheitert der erste Planlauf ("Batterie-Ladestand oder -Kapazität
# unbekannt" — der Batteriepuffer ist nach dem Start leer), und
# ``solax_modbus`` lehnt die Freigabe beim Start ab (HomeAssistantError).
# Jedes Update meldete so auf halber Flotte Störungen, die nie welche waren
# (Traun 18 von 18 zwischen 27. und 29.09.2026). Innerhalb der Frist wird
# nicht gemeldet und nicht gezählt — ein Fehler, der danach noch besteht,
# meldet sich also sofort. 300 s = ``BATTERIE_PUFFER_MAX_S`` und reicht für
# die Startfreigabe des Executors (STARTUP_GRACE_SECONDS + drei Versuche).
TELEMETRY_START_SCHONFRIST_S = 300
TELEMETRY_START_SCHONFRIST_KATEGORIEN = frozenset({"schedule_solver", "inverter_write"})

# Config-Entry-Flag, default False (08-03 ergänzt es via async_migrate_entry v12→v13).
CONF_TELEMETRY_ENABLED = "telemetry_enabled"

# Bilanz: die Viertelstunden abgeschlossener Tage mitspeichern, damit Bezugs-
# und Einspeise-Karte auch einen vergangenen Tag je Viertelstunde zeigen.
# Aus: es wird nichts mehr abgelegt, vergangene Tage zeigen nur die Summe.
CONF_BILANZ_VIERTELSTUNDEN = "bilanz_viertelstunden"
DEFAULT_BILANZ_VIERTELSTUNDEN = True

# Buffer- und HTTP-Defaults
TELEMETRY_BUFFER_MAX = 100        # D-06: Ringbuffer-Maximum
TELEMETRY_HTTP_TIMEOUT = 10       # D-34: Per-Request-Timeout in Sekunden
TELEMETRY_BACKOFF_MIN_S = 60      # D-36: 1 min initialer Backoff
TELEMETRY_BACKOFF_MAX_S = 1800    # D-36: 30 min Maximum
TELEMETRY_FLUSH_BATCH = 10        # D-35: maximal Events pro erfolgreichem Send-Drain

# Settings-Whitelist für /v1/profile (D-18, D-19). NICHTS außerhalb dieses
# Tupels wird gesendet — entity_ids, IPs, Gerätenamen etc. können nicht leaken.
# Kennung der Steuerungsvariante, gesendet als ``settings.steuerung``. Das
# Backend wertet beide Varianten parallel aus: die produktive Integration mit
# der Zustands-Heuristik sendet den Schluessel NICHT, ihr Fehlen bedeutet dort
# "heuristik". So braucht die bestehende Flotte kein Update, und das Dashboard
# weiss trotzdem, welche Zustands- und Ereignis-Semantik eine Anlage liefert.
TELEMETRY_STEUERUNG = "fahrplan"

TELEMETRY_SETTINGS_KEYS = (
    # Auto als Batterie (Beta) — Schwellen und Kapazität, keine Abfahrtszeiten
    "auto_batterie", "auto_kapazitaet_kwh", "auto_min_pct", "auto_haus_ab_pct",
    "auto_max_pct", "auto_netz_kw", "ambibox_entladen",
    # Bis 1.5.22 standen hier 15 Schluessel der abgeschafften
    # Zustands-Heuristik (enable_morning_delay, min_soc, enable_slot_*,
    # enable_feedin_limit ...). Sie existierten in der Konfiguration nur noch
    # als eingefrorene Migrationswerte und sagten nichts ueber die Anlage;
    # ihre Nachfolger aus dem Fahrplan fehlten dagegen. Jetzt: nur was
    # tatsaechlich wirkt.
    "steuerung",
    "enable_peakshare",
    "peakshare_community",
    # Prognose (PeakShare) oder feste Abnahmequote — erklaert, warum ein Plan
    # keinen Bedarfsverlauf kennt.
    "eeg_demand_source",
    "discharge_power_kw",
    "forecast_source",
    "schedule_min_soc_pct",
    # Gehoert in die Auswertung, weil ein Maximum-Ladestand erklaert, warum
    # eine Anlage nie voll wird. Seit v27 traegt der Wert allein den Zustand
    # (100 = bis voll laden), der fruehere Ein/Aus-Schluessel ist entfallen.
    "schedule_max_soc_pct",
    # Ebenso das Ladeziel: es erklärt, warum eine Anlage abends voll ist,
    # obwohl die Preise das nicht verlangen. 0 = aus.
    "schedule_ladeziel_pct",
    # Und „Vormittags bevorzugt netzdienlich": erklärt, warum ein Plan
    # vormittags einspeist und erst mittags lädt.
    "schedule_netzdienlich",
    "schedule_netzdienlich_bis",
    "schedule_netzdienlich_bonus",
    "grid_export_limit_enabled",
    "grid_export_limit_kw",
    # Die Zielfunktion des Fahrplans. Ohne diese Werte sieht das Backend das
    # Ergebnis einer Optimierung, deren Zielfunktion es nicht kennt — jede
    # Aussage darueber, ob ein Plan sinnvoll war, waere Raten. Tarife und
    # Alterungskosten sind keine personenbezogenen Daten.
    "schedule_feedin_source",
    "schedule_feedin_price",
    "schedule_feedin_price_night",
    "spot_market_area",
    "spot_feedin_fee",
    "spot_feedin_fee_pct",
    "awattar_sunny_vertrag",
    "energie_ag_variante",
    "energie_ag_abschlag",
    # Bezugspreis seit v28 in zwei Teilen (Arbeitspreis + Netzgebuehr aus dem
    # Netzbereich oder von Hand) plus Haken fuer die zeitvariablen Saetze;
    # der Gesamtpreis wird im Profil daraus zusammengesetzt, damit das Backend
    # die Zielfunktion weiter als einen Wert sieht.
    "schedule_energy_price",
    "schedule_netzbereich",
    "schedule_network_fee",
    "schedule_snap_enabled",
    "schedule_consumption_price",
    "schedule_grid_fee",
    "schedule_battery_cost",
    "schedule_night_start",
    "schedule_night_end",
    # Eigenes Nachtfenster der Gemeinschaften (leer = wie schedule_night_*).
    "peakshare_night_start",
    "peakshare_night_end",
    "schedule_ac_limit_kw",
    # Heizstab als Senke — erklaert, warum ein Plan abgeregelte Energie nutzt.
    # Bewusst OHNE Host und Port.
    "heizstab_enabled",
    "heizstab_max_kw",
    "heizstab_maxtemp_c",
    "heizstab_mintemp_c",
    "heizstab_netzbezug",
    "heizstab_waermewert",
    # Puffergroesse erklaert, warum ein Plan Waerme einplant. Die
    # Sperr-Entitaet bleibt draussen, sie ist anlagenspezifisch.
    "heizstab_puffer_liter",
    # Wallbox als zweiter Speicher — erklaert spaeter, warum ein Plan mit
    # dem Auto rechnet. Bewusst OHNE Adresse.
    "wallbox_type",
    # Eigene PV-Prognose und Prognosevergleich: wer die eigene Berechnung
    # nutzt und womit. Die Flaechenliste selbst bleibt draussen — Anzahl und
    # Summe reichen fuer die Auswertung und werden in __init__.py abgeleitet
    # (wie "steuerung"). Der Standort kommt ohnehin nie mit.
    "pv_prognose_vergleich",
    "pv_verluste_pct",
    "pv_flaechen_anzahl",
    "pv_flaechen_kwp",
    # Spitzenkappung und Netzladen: wer sie nutzt und wie eingestellt —
    # erklärt eine Meldung „peak_exceeded" oder eine Netzladung. Die
    # Verbraucherliste selbst bleibt draußen (Entitäten), nur ihre Anzahl
    # (in __init__.py abgeleitet).
    "spitzenkappung_enabled",
    "spitzenkappung_grenze_kw",
    "spitzenkappung_reserve_min_pct",
    "spitzenkappung_reserve_max_pct",
    "spitzenkappung_reserve_netz",
    "spitzenkappung_verbraucher_anzahl",
    "schedule_netzladen",
    "schedule_netzladen_max_kw",
    "schedule_netzladen_vorteil",
    "schedule_netzladen_abend_pct",
    "schedule_bezug_quelle",
    "peakshare_bezug_ebene",
    "peakshare_bezug_ebene_2",
)
# ``discharge_a_start_time`` steht bewusst nicht mehr drin: der Schluessel
# bleibt in der Konfiguration (Rueckwechsel-Garantie), verschiebt aber nur
# noch eine Trennlinie im Dashboard-Diagramm und steuert nichts.

# Einspeise-Statistik: Ab wann die Abschnittslisten alter Tage gelöscht
# werden. Die Tagessummen bleiben, nur die Einzelabschnitte fallen weg —
# sonst wächst die Speicherdatei unbegrenzt.
STATS_COMPACT_AFTER_DAYS = 90

# Phase 8 — Runtime Watchdog-Schwellen (08-03, D-16)
SENSOR_UNAVAIL_THRESHOLD_S = 600        # Sensor 10 min unverfügbar → Failure
FORECAST_NONE_STREAK_THRESHOLD = 3      # 3 aufeinanderfolgende None-Forecasts → Failure
FAILURE_DEDUP_WINDOW_S = 3600           # 1 h Dedup pro (category, message_hash)
# Dauerzustände (sensor_unavailable, forecast_provider, inverter_unsupported)
# melden sich sonst jede Stunde neu — eine komplett tote Quell-Integration
# erzeugte so ~120 Events/Tag (5 Rollen × 24), und ein nicht gesteuerter
# Treiber meldete rund um die Uhr dasselbe. 6 h Reminder reicht; bei Recovery
# wird der Dedup-Key gelöscht, ein erneuter Ausfall meldet sich also sofort
# wieder. Übernommen aus der produktiven Integration (8c24343).
FAILURE_PERSISTENT_DEDUP_WINDOW_S = 21600

# Snapshot-Telemetrie. Gesammelt wird im Guard-Takt (30 s), abgelegt aber nur
# alle SNAPSHOT_INTERVAL_MIN Minuten und gesendet im Sammelpaket des
# Flush-Timers — 48 Zeilen pro Tag, wie in der produktiven Integration, damit
# die Auswertung über beide Varianten dieselbe Auflösung hat.
TELEMETRY_SNAPSHOT_INTERVAL_MIN = 30
# Versatz gegen den Rasterbeginn. Die Momentaufnahme entsteht im Guard-Lauf
# NACH dem Steuerbefehl — und das Halbstundenraster traf genau den Lauf, in
# dem der Executor zum Slotwechsel neu schreibt (Slots wechseln zu :00, :15,
# :30, :45, das Raster liegt auf :00 und :30). Huawei setzt die Batterie
# beim Neuschreiben von forcible_discharge_soc kurz aus, also maß die
# Telemetrie systematisch den Aussetzer, den wir selbst verursachen: Bei
# Weismann stand der Netzzähler am 21.09.2026 in 9 von 10 Halbstunden zum
# Rasterbeginn bei ~0 W, während das Fenstermittel 271–661 W betrug. Drei
# Wochen Leistungsdaten der Flotte behaupten deshalb, dass Entladungen nie
# ins Netz gelangen.
#
# Drei Minuten sind sechs Guard-Läufe Abstand zum Schreibvorgang und immer
# noch zwölf Minuten vor dem nächsten Slotwechsel; das Raster bleibt über
# alle Anlagen vergleichbar, es beginnt nur später.
TELEMETRY_SNAPSHOT_OFFSET_MIN = 3
# Herzschlag: ohne regelmäßiges authentifiziertes Ereignis bleibt
# ``installations.last_seen_at`` im Backend auf dem letzten Neustart stehen —
# und der Cron-Job dort löscht Installationen, die 90 Tage nichts gesendet
# haben. Ein tägliches Profil-Update ist idempotent (COALESCE-UPDATE) und
# hält die Anlage sichtbar, auch wenn sie monatelang fehlerfrei läuft.
TELEMETRY_PROFILE_HEARTBEAT_S = 86400

# ---------------------------------------------------------------------------
# Ambibox (ambibox/) — bidirektionale DC-Wallbox mit eigenem
# Energiemanagement (sidOS), gelesen über Modbus TCP. Schritt 1 zeigt nur
# an, welches Fahrzeug angesteckt ist und wie es dasteht; Laden und
# Entladen folgen in einem zweiten Schritt.
# ---------------------------------------------------------------------------
# Typ der Wallbox — wie CONF_INVERTER_TYPE die Auswahl des Treibers, damit
# weitere Fabrikate dazukommen können, ohne dass jede für sich einen eigenen
# Ein/Aus-Schalter mitbringt. Leer heißt: keine Wallbox angebunden.
CONF_WALLBOX_TYPE = "wallbox_type"
WALLBOX_TYPE_NONE = ""
WALLBOX_TYPE_AMBIBOX = "ambibox"
WALLBOX_TYPES = (WALLBOX_TYPE_AMBIBOX,)

CONF_AMBIBOX_HOST = "ambibox_host"
CONF_AMBIBOX_PORT = "ambibox_port"
# Modbus-Unit-ID der Ambibox. Das Herstellerdokument nennt keine — 1 ist der
# Wert, mit dem fremde Umsetzungen arbeiten, und bleibt einstellbar.
CONF_AMBIBOX_UNIT_ID = "ambibox_unit_id"
# sidOS führt bis zu zehn Ladepunkte; der erste ist die Regel.
CONF_AMBIBOX_CONNECTOR = "ambibox_connector"
DEFAULT_WALLBOX_TYPE = WALLBOX_TYPE_NONE
DEFAULT_AMBIBOX_PORT = 502
DEFAULT_AMBIBOX_UNIT_ID = 1
DEFAULT_AMBIBOX_CONNECTOR = 1

# Lesetakt. Ein Zug über 104 Register je Lauf; enger getaktet gäbe es nur
# mehr Verkehr, denn Ladestand und Ladeleistung ändern sich in Minuten,
# nicht in Sekunden.
AMBIBOX_READ_INTERVAL_S = 15

# Manueller Test der Wallbox (Laden/Entladen von Hand starten). Der Fahrplan
# steuert die Wallbox nicht — dieser Weg existiert, um am Gerät die Fragen zu
# klären, die das Herstellerdokument offenlässt.
#
# Vorzeichen des Leistungssollwerts: nirgends dokumentiert. Die einzige fremde
# Umsetzung lädt mit negativen Werten; genau das ist hier die Vorgabe, aber
# umstellbar — zeigt der Test, dass die Box es andersherum meint, kostet das
# eine Einstellung statt eines neuen Releases.
CONF_AMBIBOX_CHARGE_SIGN = "ambibox_charge_sign"
AMBIBOX_SIGN_NEGATIVE = "negative"   # negativer Sollwert = laden
AMBIBOX_SIGN_POSITIVE = "positive"   # positiver Sollwert = laden
DEFAULT_AMBIBOX_CHARGE_SIGN = AMBIBOX_SIGN_NEGATIVE
# Entladen (Rückspeisen aus dem Auto) erlauben — Handtest und „Auto als
# Batterie“. Aus als Vorgabe: Die Ambibox kann mit „Force Discharge“ auch
# Autos entladen, die das nicht freigeben (DIN 70121, Hersteller 18.12.2026);
# ob das Auto das verträgt, weiß nur sein Hersteller. Wer es einschaltet,
# hat die Warnung in den Einstellungen gesehen.
CONF_AMBIBOX_ENTLADEN = "ambibox_entladen"

# Der Sollwert wird zyklisch nachgeschrieben, solange der manuelle Test läuft.
# Gemessen in Ansfelden (05.11.2026): Ein einmal geschriebener Wert startet
# keine Sitzung, nach ~60 s meldet die Box „Fehler“ (Watchdog). Mit 30 s
# setzte das Auto jede Minute 10–15 s aus — 10 s ist der Versuch, ob ein
# engerer Takt die Pausen beseitigt.
AMBIBOX_KEEPALIVE_S = 10
# Harte Obergrenze für einen manuellen Lauf. Ein Testknopf darf nichts
# hinterlassen, das unbeaufsichtigt weiterläuft: Nach Ablauf wird gestoppt,
# auch wenn niemand mehr hinsieht.
AMBIBOX_MANUAL_MAX_MINUTES = 60
# Mit Ziel-Ladestand ("bis 80 %") endet der Test am gemessenen Ladestand des
# Autos; die Zeit ist dann nur noch das Sicherheitsnetz. 60 min reichen dafür
# nicht: 11 kW über 60 min sind 11 kWh, ein Auto mit 60 kWh von 20 auf 80 %
# braucht 36 kWh — gut 3 h. 8 h decken bei 11 kW 88 kWh, also jede übliche
# Ladung, und bleiben begrenzt: Ein vergessener Test endet trotzdem.
AMBIBOX_MANUAL_MAX_MINUTES_ZIEL = 480

# Auto als Batterie (Beta, ambibox/auto_batterie.py). Drei Schwellen am
# Ladestand des Autos: darunter aus dem Netz laden, bis zur Ladegrenze mit
# PV-Überschuss, über „Hausverbrauch decken ab“ zählt das Fenster bis zur
# Ladegrenze im Fahrplan zur Hausbatterie. Die Kapazität ist eine Einstellung,
# weil Autos über ISO 15118-2 keine melden (Ansfelden: 0,0 kWh).
CONF_AUTO_BATTERIE = "auto_batterie"
CONF_AUTO_KAPAZITAET_KWH = "auto_kapazitaet_kwh"
CONF_AUTO_MIN_PCT = "auto_min_pct"
CONF_AUTO_HAUS_AB_PCT = "auto_haus_ab_pct"
CONF_AUTO_MAX_PCT = "auto_max_pct"
CONF_AUTO_NETZ_KW = "auto_netz_kw"
DEFAULT_AUTO_MIN_PCT = 50.0
DEFAULT_AUTO_HAUS_AB_PCT = 85.0
DEFAULT_AUTO_MAX_PCT = 100.0
DEFAULT_AUTO_NETZ_KW = 6.0
DEFAULT_AMBIBOX_MANUAL_MINUTES = 15
