# Changelog

Alle nennenswerten Änderungen am EEG Energy Optimizer.

Format orientiert sich an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/).
Versionierung folgt [SemVer](https://semver.org/lang/de/).

> Dieses Repository beginnt mit der 2.0.0. Die Vorgeschichte — die 1.x-Reihe mit
> der zustandsbasierten Steuerung und die Prototyp-Iterationen der
> Fahrplan-Optimierung — liegt im vorherigen, nicht öffentlichen Repository
> `EEGEnergyOptimizer-chamo`.

## [Unreleased]

## [2.1.110] - 2026-12-22

Das Auto pendelt nicht mehr zwischen Netz und Haus, und die Anleitungen sind durchgesehen und an den heutigen Stand angepasst.

### Behoben

- **Wallbox: „Hausverbrauch decken ab“ liegt mindestens 5 Prozentpunkte über dem Mindestladezustand.** Mit beiden Reglern auf 50 % lud das Auto unter 50 % mit 6 kW aus dem Netz bis 51 % und gab dieselbe Energie gleich wieder ans Haus ab. Das wiederholte sich alle zwei bis zweieinhalb Stunden, Tag und Nacht, mit doppelten Lade- und Entladeverlusten (eine SolaX-Anlage, 18.–21.12.2026: 30 Netzladungen in vier Tagen, jede gefolgt von einer Entladung ins Haus). Mit „Entladen erlauben“ halten die Regler jetzt 5 Punkte Abstand, das Speichern prüft ihn, und ein gespeicherter Wert ohne Abstand wird beim Update angehoben (Mindestladezustand höchstens 95 %, Ladegrenze mindestens „Hausverbrauch decken ab“).

### Geändert

- **Anleitungen durchgesehen.** Alle Anleitungen und Dokumente wurden gegen den Code geprüft. Korrigiert ist unter anderem: Die Ladeleistung unter dem Mindestladezustand ist 6 kW, nicht 3,7 kW. Der Heizstab bekommt über 50 % Ladestand mehr als die Hälfte des Überschusses, nicht „halb und halb“. Die Wallbox hat einen eigenen Tab, und der Testbetrieb liegt dort. Der Archiv-Download ist nur für Administratoren. Die Modbus-Adresse wird bei Kostal und SMA aus der Integration vorbefüllt. Das Winter-Niedrigtarif-Fenster (WiNAP) gilt erst ab 1. Oktober 2027, von 23 bis 5 Uhr. Neu beschrieben sind die Diagnose der Ansteuerung, die Bedarfsquelle energy agent, die Karte „Bezugsspitze & Spitzenkappung“ und das Verhalten bei Victron und SMA, die einen Netz-Sollwert statt einer Batterieleistung bekommen. Der Wechselrichter-Status stützt sich für Netzladung und Entladedeckel jetzt auf die Diagnose-Ergebnisse statt auf ältere Einschätzungen.

## [2.1.109] - 2026-12-18

Entladen des Autos nur noch auf ausdrücklichen Wunsch, dann aber auch bei Autos ohne Rückspeise-Protokoll; der Optimizer stoppt keine Ladung mehr, die die Ambibox selbst führt.

### Geändert

- **Wallbox: Schalter „Entladen erlauben“** (Einstellungen → Wallbox, Vorgabe aus). Ohne ihn wird das Auto nur geladen: Im Testbetrieb gibt es keinen Knopf **Entladen**, und bei „Auto als Batterie“ fällt der Bereich weg, in dem das Auto das Haus versorgt (zwei statt drei Regler). **Wer bisher entladen hat, muss den Schalter nach dem Update einschalten.** Eingeschaltet steht eine Warnung zu den Gefahren darunter (Akku, Ladeelektronik, Garantie, im schlimmsten Fall Brand).
- **Entladen auch ohne Rückspeise-Protokoll des Autos.** Mit „Force Discharge“ entlädt die Ambibox auch Autos, die nur DIN 70121 aushandeln (Hersteller, 18.12.2026). Mit dem Schalter versucht der Optimizer das jetzt auch; bisher sperrte er das Entladen ohne ISO 15118-20, VW VAS oder eine gemeldete Entladeleistung. Der Knopf heißt dann **Entladen (ohne Freigabe)**, darüber steht eine rote Warnung, und das Aktivitätsprotokoll vermerkt es beim Start. Auch „Auto als Batterie“ nutzt ein solches Auto fürs Haus, wenn es keine Entladeleistung meldet — mit der Grenze aus dem Speicherblock der Wallbox, sonst 11 kW, wie beim Handtest.
- **Ausschalten wirkt sofort.** Wird „Entladen erlauben“ ausgeschaltet, endet ein laufender Entladetest oder das Decken des Hausverbrauchs sofort, nicht erst nach Testende oder dem nächsten Regellauf. Ohne den Schalter schreibt die Automatik keinen Entlade-Sollwert, auch nicht über einen anderen Weg. Die Zeile **Abfahrt** in der Statuskarte erscheint nur noch mit dem Schalter, denn ohne ihn wirkt sie nicht.

### Behoben

- **Wallbox: Der Optimizer stoppt keine Ladung mehr, die die Ambibox selbst führt.** Ende einer Automatik mit 0 W nach langer Ruhe, etwa durch eine Pause: Bisher sah der Nachlauf die Tarifladung von sidOS mit 10,4 kW als Weiterlaufen an und stoppte die Ladestation hart. Das Auto blieb bei 56 % stehen, die Box meldete danach „Fehler“ und verlangte, das Auto neu anzustecken (Ansfelden, 16.12.2026). Der Nachlauf folgt jetzt nur noch, wenn die Automatik in den letzten drei Minuten selbst Leistung geschrieben hat. Einen harten Stopp gibt es nur noch, solange die Box das Auto als voll steuerbar meldet.
- **Auto als Batterie nur bei „Voll steuerbar“.** Bei „Nur begrenzbar“ nimmt die Ambibox keinen Sollwert an; die Box ignorierte die 6 kW der Automatik und lud nach Tarif mit 10,5 kW. Die Automatik und der Plananteil des Autos setzen dann aus. Die Statuskarte zeigt das unter „Automatik“, statt des Grunds vom letzten Lauf.

## [2.1.108] - 2026-12-16

Das Auto an der Wallbox im Dashboard: Leistung wie beim Heizstab, kompaktere Auto-Box, Testbetrieb in den Einstellungen.

### Geändert

- **Autoleistung in der Statuskarte wie beim Heizstab.** In der Werte-Ansicht ein eigener Wert **Auto**, im Energiefluss ein Kreis **Auto** oben links (gegenüber dem Heizstab) mit kurzen Leitungen zu PV und Netz; die Rückspeisung ins Haus erscheint nur, solange sie fließt. Die Tageswerte rücken mit Wallbox nach unten links. Die Leistung kommt aus derselben Messung wie PV, Batterie und Netz. Das Auto hat eine eigene Farbe (violett) statt des Haus-Blaus.
- **Auto-Box kompakter.** Ladestand, Zustand, Balken mit Ziel-Strich und Energie; die Leistung steht bei den Messwerten. Mit „Auto als Batterie“ je eine Zeile Automatik und Abfahrt — die Abfahrt-Knöpfe öffnen sich mit „ändern“ (offen, solange keine oder eine abgelaufene Abfahrt gesetzt ist).
- **Testbetrieb der Wallbox in den Einstellungen** (Reiter Wallbox, Karte „Testbetrieb“, Expertenmodus) statt in der Statuskarte; dort steht während eines Tests nur ein Hinweis mit „Beenden“. Die Karte zeigt Restzeit, Zustand und das Testende live, ohne Reiterwechsel und ohne ungespeicherte Eingaben oder den Fokus in den Testfeldern zu verlieren.

### Behoben

- **„in 8 h 60 min“** bei Zeitangaben knapp unter einer vollen Stunde (Abfahrt, Restzeit des Tests) — jetzt „9 h“.

## [2.1.107] - 2026-12-15

### Geändert

- **Ladeleistung unter dem Mindestladezustand: Vorgabe 6 kW** statt 3,7 kW. Ein schon gespeicherter Wert bleibt.

### Behoben

- **Auto als Batterie: nur ein Regler sichtbar.** Die allgemeine Gestaltung der Eingabefelder gab den drei übereinanderliegenden Reglern Hintergrund und Rahmen; der oberste verdeckte die beiden anderen und die Farbleiste.

## [2.1.106] - 2026-12-15

Zweites Review von „Auto als Batterie“ und der Wallbox-Anbindung.

### Geändert

- **Neue Einstellungsversion 32:** Eine gespeicherte Auto-Kapazität von 0 kWh wird einmalig entfernt, siehe unten.

### Behoben

- **Einstellungen ließen sich nicht mehr speichern**, wenn in 2.1.104 die Akkugröße des Autos leer geblieben war: gespeichert war dann 0 kWh, und 2.1.105 lehnte damit jedes Speichern ab, auch bei ausgeschaltetem „Auto als Batterie“. 0 und leer gelten jetzt als „nicht eingetragen“; geprüft wird der Bereich nur noch mit eingeschalteter Automatik.
- **Auto als Batterie: Hausbatterie lud das Auto mit.** Bei Wechselrichtern ohne Entladedeckel startete das Netzladen des Autos auch, während die Hausbatterie entlud, und die Prüfung griff erst einen Lauf später; nach jeder Sperre wiederholte sich das. Jetzt startet es erst, wenn die Hausbatterie nicht entlädt. Mit Entladedeckel zählt der Deckel erst, wenn er wirklich geschrieben ist.
- **Auto als Batterie: Entladedeckel wechselte alle 30 Sekunden**, wenn das Auto unter dem Mindestladezustand stand, aber nicht laden konnte (kein Platz unter der Zählergrenze oder Mindestleistung der Wallbox zu hoch). Der Deckel wird jetzt nur angefragt, wenn das Auto auch laden kann.
- **Auto als Batterie bei SMA und Victron:** Während einer geplanten Einspeisung nahm das Auto vermeintlichen PV-Überschuss, den die Hausbatterie nachlieferte. Das Auto wartet jetzt.
- **Zählergrenze beim gleichzeitigen Netzladen:** Startete das Auto während einer Netzladung der Hausbatterie, lagen einen Lauf lang beide über der Grenze. Jetzt macht die Hausbatterie zuerst Platz, dann startet das Auto. Ist die Spitzenkappung nur über Verbraucher eingeschaltet, gilt ihre Grenze jetzt auch für die Netzladung der Hausbatterie, solange das Auto aus dem Netz lädt.
- **Dämmerung mit „Auto als Batterie“:** Slots, in denen das Auto einen Teil des Hauses deckt, wurden zu „Laden blockiert“ statt „Normalbetrieb“.
- **Ladeziel-Termin sprang mit „Auto als Batterie“** auf den Sonnenuntergang: In vom Auto gedeckten Slots entschied ein Rundungsfehler, ob dort noch PV-Überschuss ist. Das Auto lässt jetzt 1 W des Defizits stehen.
- **Wallbox-Nachlauf nach dem Handtest:** „Auto als Batterie“ beendete ihn nach spätestens 30 Sekunden, der harte Stopp bei einer weiterladenden Box war damit kaum erreichbar. Der Nachlauf läuft jetzt zu Ende, erst ein Sollwert ungleich 0 löst ihn ab. Läuft er nach 3 Minuten aus, obwohl die Box weiterlief oder nie ruhig gemeldet wurde, gibt es einen Eintrag im Aktivitätsprotokoll, einen Hinweis in der Statuskarte und eine Telemetriemeldung (`ambibox_test` / `nachlauf_offen`).
- **Wallbox: gescheiterter Start** wird jetzt mit 0 W und Nachlauf zurückgenommen, weil der Befehl die Box trotzdem erreicht haben kann. Ein harter Stopp schickt kein „Stop Charge“ mehr, wenn währenddessen ein neuer Test begonnen hat. Ein einzelner Lesefehler beendet einen Test mit Ziel nicht mehr sofort.
- **Keine Geräteadressen mehr** im Aktivitätsprotokoll („Wallbox: nicht erreichbar“) und im Fehlertext des Heizstabs.
- **Wallbox-Bedienung im Panel:** Der Cursor springt beim Tippen nicht mehr an den Anfang (aus „1“ wurde „10 kW“), eine halb getippte Abfahrt bleibt stehen. Die drei Regler blockieren sich nicht mehr, wenn sie auf demselben Wert stehen, und rasten in 1-%-Schritten. Der Handtest prüft Leistung, Dauer und Ziel vor dem Senden mit deutscher Meldung. Nicht-Admins sehen keine Testknöpfe mehr. „morgen 7:00“ nimmt nach Mitternacht das nächste 7:00.

## [2.1.105] - 2026-12-15

### Neu

- **Wallbox-Handtest bis zu einem Ladestand.** Neben Leistung und Dauer gibt es das Feld „bis … %“: Laden endet, sobald das Auto den Ladestand erreicht, Entladen, sobald es darauf gefallen ist. Die Dauer bleibt das Sicherheitsnetz und darf mit Ziel bis 8 Stunden gehen (ohne Ziel weiter höchstens 60 Minuten). Meldet die Wallbox keinen Ladestand oder ist das Ziel schon erreicht, startet der Test nicht. Fällt der Ladestand mitten im Test aus, läuft er weiter, endet dann aber spätestens 60 Minuten später.

### Geändert

- **Wallbox hat einen eigenen Reiter** in den Einstellungen (Expertenmodus), statt mit dem Heizstab unter „Verbraucher“ zu stehen.
- **Auto als Batterie: drei Regler auf einer Leiste.** Mindestladezustand, „Hausverbrauch decken ab“ und Ladegrenze stellt man jetzt auf einem Ladestand-Balken von 0 bis 100 % ein. Die Farben zeigen, was in welchem Bereich passiert, mit kWh bei eingetragener Kapazität, und eine Marke den aktuellen Ladestand des Autos. Die Felder erscheinen erst mit eingeschaltetem „Auto als Batterie“. „Ladeleistung aus dem Netz“ heißt jetzt „Ladeleistung unter dem Mindestladezustand“.
- **Entladen hört am Ziel des Plans auf.** Liegt der gemessene Ladestand zwei Punkte oder mehr unter dem Ziel-SOC des laufenden Slots, gibt die Steuerung frei, statt weiter einzuspeisen. Bei Kostal, Sigenergy und SMA hat das bisher niemand überwacht.
- **Neue Einstellungsversion 31:** Ein gespeicherter Energie-AG-Abschlag von 0 wird einmalig auf die Vorgabe (1,5 ct) zurückgesetzt, siehe unten.
- **Energiebilanz speichert seltener.** Das Archiv der vergangenen Tage liegt jetzt in einer eigenen Datei und wird nur beim Tageswechsel geschrieben, der laufende Tag höchstens alle 5 Minuten und beim Beenden. Bisher wurden alle 30 Sekunden rund 300 kB geschrieben. Die alte Datei zieht beim ersten Start von selbst um. Wer danach auf eine ältere Version zurückgeht, sieht dort keine vergangenen Bilanztage mehr; die Daten bleiben aber erhalten.

### Behoben

- **Wallbox-Handtest: Eingaben gingen beim nächsten Dashboard-Update verloren.** Leistung, Dauer, „bis %“ und die Abfahrtszeit werden jetzt schon beim Tippen übernommen und behalten den Fokus; „bis %“ eintippen und sofort „Laden“ klicken startet jetzt wirklich (vorher verpuffte der Klick).
- **Abbruchgrund eines Handtests** (Box meldet „Fehler“, Gegenrichtung) bleibt nach Testende in der Statuskarte stehen; die grüne Startmeldung verschwindet.
- **Abfahrt:** Fehler beim Setzen erscheinen als Meldung statt nur in der Browser-Konsole; eine vorbeigegangene Abfahrt steht als „abgelaufen“ da; Zeiten in der Vergangenheit oder mehr als 7 Tage voraus lehnt das Backend ab. Der Hilfetext des Handtests sagt mit „Auto als Batterie“ nicht mehr, der Plan steuere die Wallbox nicht.
- **Wallbox- und Heizstab-Adresse für Nicht-Admins:** Die Antwort auf das Setzen der Abfahrt und die Sensoren *Auto Status* und *Heizstab Leistung* tragen keinen Host/Port mehr (auch nicht im letzten Fehlertext); die mitlaufenden Attribute (Abfahrt, Restzeit) gehen nicht mehr in die Datenbank.
- **Wallbox nach dem Handtest:** Nach dem Stopp schrieb die Wallbox-Steuerung kurz den Sollwert von „Auto als Batterie“ von vor dem Test zurück (womöglich in Gegenrichtung) und ließ die Absicherung danach aus. Jetzt löst der Test die Automatik ab; sie beginnt danach mit einer frischen Entscheidung.
- **Wallbox-Handtest robuster:** Ein Stopp, der in einen noch laufenden Start fällt, geht nicht mehr verloren. Ein zweiter Start während eines Tests wird abgelehnt („erst stoppen“), ebenso ein Start, solange die Wallbox gerade nicht lesbar ist. Ein Ziel über der Ladegrenze (oder unter dem Mindest-Ladestand) des Autos wird abgelehnt; nimmt das Auto 10 Minuten lang nichts mehr an, endet ein Test mit Ziel. Das Ziel gilt erst nach zwei Messungen in Folge als erreicht. Die Höchstleistung richtet sich nach dem kleineren gemeldeten Stellbereich, höchstens 22 kW.
- **Wallbox meldet Ladestand 0 %:** Das heißt „nicht gemeldet“ und gilt nicht mehr als Messwert (vorher konnte das Auto deshalb aus dem Netz laden oder ein Test mit Ziel bis 8 Stunden blind laufen). Dasselbe für eine Kapazität von 0 kWh.
- **Wallbox: harter Stopp nur nach echter Messung.** Der Notstopp an der Ladestation nach dem Stopp zählt jetzt zwei Messungen, die nach der Frist gelesen wurden, statt eine Messung doppelt oder einen alten Wert; scheitert er, wird er wiederholt. Beim Neuladen der Integration (jedes Speichern) geht er nur noch raus, wenn die 0 W nicht ankamen oder die Box schon nachweislich weiterlief.
- **Wallbox antwortet nicht:** Ein Zugriff wartet höchstens 2 Sekunden statt bis zu 12; ein Stopp hängt nicht mehr hinter einem Stau. Ein einzelner verfehlter Lesevorgang beendet „Auto als Batterie“ nicht mehr, ein abgewiesener Sollwert lässt die Auto-Sensoren nicht mehr auf „nicht verfügbar“ fallen. Bekommt „Auto als Batterie“ zwei Minuten keinen neuen Sollwert vom Plan, endet die Automatik von selbst (0 W), statt den alten Wert weiterzuschreiben.
- **Wallbox nach einem abgebrochenen Start** (Home Assistant bricht ein zu langsames Setup ab): Die alte Wallbox-Anbindung wird jetzt stillgelegt, statt neben der neuen weiterzuschreiben.
- **Wallbox-Telemetrie:** Schreibfehler gehen erst nach drei in Folge raus, ohne Adresse der Wallbox, jetzt auch beim Handtest.
- **„Auto als Batterie“: Ladeleistung und Akkugröße** werden beim Speichern auf 1,4–22 kW und 1–250 kWh geprüft (vorher nahm das Backend auch 0 oder 9999).
- **Mindestladung am Abend ohne Ladebefehl.** Der Plan konnte die Mindestladung über „PV in die Batterie, Haus aus dem Netz“ erfüllen. Dafür gab es keinen Ladebefehl, und im Automatikmodus deckt der Wechselrichter zuerst das Haus: Der Plan stieg, die Batterie nicht. Seit 2.1.102 wählte das Modell diesen Weg sogar bevorzugt. Jetzt zählt jede Ladung über den PV-Überschuss hinaus als Netzladung und bekommt einen Ladebefehl. Außerhalb freigegebener Slots lädt das Modell nur noch aus dem Überschuss.
- **Mindestladung 1,5–3 Punkte zu tief geplant.** Die Verluste beim Netzladen wurden zweimal abgezogen. Bei 80 % stand der Termin bei 76,7 %, ohne Hinweis.
- **Netzladen ohne Zählergrenze** plante 4–10 % unter der möglichen Ladeleistung.
- **Huawei mit mehreren Batterien:** Kapazitätssensoren in Wh wurden als kWh gelesen. Fehlt einem Gerät der Ladestand, gilt der gemeinsame Ladestand als unbekannt (bisher zählte nur die Teilkapazität). Zwei Batterien an einer Lade-Entität werden zusammengezählt, die Entladeleistung wird relativ zum Ziel verteilt.
- **Treiber melden Fehler statt Erfolg,** wenn eine Entität nicht verfügbar ist (Huawei, Sigenergy, SolaX). Bisher blieb ein Befehl dann still im Gerät stehen. Die Telemetrie kann deshalb anfangs mehr Schreibfehler melden.
- **Fronius:** Das Aufheben des Entladedeckels beendet keine laufende Netzladung mehr.
- **Kostal:** Folgeslots einer Netzladung laden weiter, auch wenn sie das Ziel nur um wenig anheben.
- **Victron:** Ein Entladedeckel gleich dem Wert des Betreibers wird nicht als eigener gemerkt und nicht auf −1 zurückgesetzt.
- **SolaX:** Eine Freigabe setzt den Ladestrom nur noch zurück, wenn der Optimizer ihn selbst verändert hat. Die Batteriespannung wird auch bei anderem Entitätspräfix gefunden.
- **Steuerung:** Nach einer gescheiterten Freigabe stoppt ein folgendes Ladelimit zuerst die laufende Entladung. Ein Plan-Slot mit unlesbaren Werten wird nicht mehr als Ladelimit 0 oder als Entladung mit unbekanntem Ziel ausgeführt.
- **Energie-AG-Abschlag:** Ein leeres Feld wurde als 0 gespeichert, die Vergütung lag damit 1,5 ct zu hoch. Dasselbe gilt für weitere Felder, bei denen leer „Vorgabe“ heißt (PV-Verluste, Mindestvorteil Netzladen, Bonus netzdienlich, Auto-Netzleistung, Wallbox-Unit-ID).
- **Gemeinschaftstarif vom Server** überschreibt beim Speichern nicht mehr die eigenen Sätze und das Nachtfenster.
- **Assistent:** Fehler beim Fertigstellen werden angezeigt, die Steuerung geht ohne 30 Sekunden Wartezeit auf „Ein“.
- **Telemetrie:** Nach dem Einschalten im Panel laufen Versand und Tagesbilanz sofort, nicht erst nach einem Neustart. Ein vom Server abgelehnter Eintrag blockiert den Puffer nicht mehr. Gleichzeitige Sendungen schicken nichts doppelt und verlieren nichts. Abgelehnte Bilanz- und Prognosetage werden nachgeliefert.
- **Spitzenkappung:** Ein hängender Leistungssensor eines abgeschalteten Verbrauchers verhindert nicht mehr das Abschalten des nächsten.
- **Bezugsspitze:** In der Nacht der Zeitumstellung nicht mehr doppelt. Ein Rücksprung der Systemuhr zählt keine Energie doppelt und schließt keinen Bilanztag ab. Nach einem Neustart fehlen die Preise des laufenden Slots nicht mehr.
- **Wallbox-Handtest:** Ein Umstellen des Vorzeichens dreht einen laufenden Test nicht um. Nach dem Entladen der Integration bleibt kein Sollwert stehen. Das Zeitlimit hängt nicht mehr an der Systemuhr. Scheitert der Stopp, meldet das Panel nicht mehr „Gestoppt.“.
- **OpenADR:** Ein Event mit sehr langer Dauer blockiert Home Assistant nicht mehr und bricht den Abruf nicht ab. Übergroße Antworten werden abgewiesen.
- **Aktivitätsprotokoll für Nicht-Admins:** Das Panel versucht das Abo nicht mehr bei jeder Aktualisierung neu.
- Die Zusammenfassung des Assistenten nennt für den WiNAP 23–5 Uhr ab 1.10.2027.
- **Auto als Batterie (Beta):** Das Auto ist im Fahrplan kein Teil der Hausbatterie mehr. Sein Inhalt über „Hausverbrauch decken ab“ senkt nur den Hausverbrauch der nächsten Stunden. Damit plant der Optimizer keine Einspeisung aus dem Auto, und Mindestladung am Abend, Ladeziel und Reserve zählen nur die Hausbatterie. Ein Auto ohne Rückspeisen hebt die Batterieleistung im Plan nicht mehr. Eine abgelaufene Abfahrtszeit nimmt das Auto nicht mehr still aus dem Plan.
- **Auto als Batterie:** Laden unter dem Mindestladezustand startet erst, wenn die Hausbatterie per Entladedeckel aufs Haus begrenzt ist. Während einer Einspeisung wartet es. Ohne Entladedeckel lädt es nur, solange die Hausbatterie nicht entlädt. An der Netzgrenze und der Grenze der Spitzenkappung hat es Vorrang: Die Netzladung der Hausbatterie bekommt nur den Rest, im Plan wie in der Steuerung. Einmal gestartet, lädt es bis einen Punkt über den Mindestladezustand.
- **Auto als Batterie:** „Hausverbrauch decken“ regelt auf den Netzzähler (0,1 kW Bezug bleibt stehen). Das Auto speist nicht mehr ein und lädt die Hausbatterie nicht, wenn die Last fällt. Es schaltet erst ab 0,4 kW ein und unter 0,2 kW aus. Knapp unter der Mindestleistung der Wallbox hält es nur, solange weder Netzbezug noch Entladung der Hausbatterie gemessen wird. Heizstab und Auto nehmen im selben Lauf nicht mehr denselben Überschuss.
- **Auto als Batterie:** Wer die Funktion abschaltet, beendet eine laufende Ansteuerung sofort. Bisher schrieb die Wallbox den letzten Wert weiter, auch im Modus „Aus“. Liegt die eingestellte Ladeleistung unter der Mindestleistung der Wallbox, nennt die Statuszeile das jetzt als Grund statt der Spitzenkappung. Gespeichert werden nur noch Ladeleistungen ab 1,4 kW und Kapazitäten bis 250 kWh.

### Sicherheit

- Nicht-Admins sehen über die Einstellungen keine API-Schlüssel, Tokens und Adressen fremder Dienste mehr (vorher nur Hosts und Ports ausgeblendet), keine volle Installations-ID und keine Geräteadressen in den Diagnosetexten.
- Das Fahrplan-Archiv können nur noch Admins herunterladen.
- OpenADR folgt Weiterleitungen nur noch auf denselben Host.
- Der Tarifblatt-Link vom Server wird nur als http(s)-Adresse übernommen.
- Telemetrie: Diagnosetexte ohne Hostnamen, Schaltfehler der Spitzenkappung nur mit dem Fehlertyp.
- Die PeakShare-Namensliste wird zwischengespeichert statt bei jedem Aufruf neu geholt.

## [2.1.104] - 2026-12-12

### Neu

- **Auto als Batterie (Beta, Expertenmodus).** Idee von Harald Geyer und Hans Georg Sommer. Ist das Auto an der Ambibox angesteckt und steuerbar, steuert der Optimizer es nach drei einstellbaren Schwellen: unter dem Mindestladezustand Laden aus dem Netz (die Hausbatterie gibt dafür nichts her), bis zur Ladegrenze Laden mit PV-Überschuss, und über „Hausverbrauch decken ab“ zählt der Teil darüber im Fahrplan zur Hausbatterie und versorgt das Haus. Ins Netz speist das Auto noch nicht. In der Statuskarte lässt sich die Abfahrt angeben; der Plan rechnet dann vom Auto nur so viel mit, wie bis dahin gebraucht wird.

## [2.1.103] - 2026-12-12

### Entfernt

- **Wallbox: Einstellung „Steuerweg“.** Der Handtest steuert die Ambibox nur noch über sidOS als Speicher. Den Weg direkt an die Ladestation (bis 2.1.100 der einzige, danach als Einstellung „Ladestation direkt“) gibt es nicht mehr. Meldet eine Box keinen Speicher-Block, startet der Test nicht.

### Behoben

- **Wallbox: Der Stopp des Handtests wird überwacht.** Beim Test am 12.12.2026 lud die Ambibox nach dem Stopp noch etwa eine Minute mit 9,8 kW weiter, bis sidOS die Führung abgab. Jetzt schreibt der Optimizer nach dem Stopp bis zu drei Minuten weiter 0 W, bis sidOS wieder „steuerbar“ meldet. Fließt 20 Sekunden nach dem Stopp noch mehr als 0,5 kW, beendet er den Ladevorgang hart an der Ladestation, trägt das ins Aktivitätsprotokoll ein und meldet es an die Telemetrie.

## [2.1.102] - 2026-12-12

### Geändert

- **Der Optimierer läuft auf Haralds neuem Stand.** Harald Geyer hat sein Rechenmodell in drei Dateien aufgeteilt: Eingaben und Ausgabe, Notstromreserve und das eigentliche Rechenmodell. Das Modell rechnet jetzt in Energie je Viertelstunde statt in Leistung. Diesen Stand übernehmen wir jetzt fast unverändert. Was wir zusätzlich brauchen, steht in eigenen, markierten Blöcken: Heizstab, Grenze für die Reserve, Ladeziel, Endstand am Ende des Planungszeitraums und Netzladen. Drei Fehler in seinem neuen Stand haben wir ihm gemeldet, er hat sie am selben Tag behoben. Über 91 echte Pläne aus dem Replay-Korpus rechnet der neue Stand ohne Netzladen dasselbe wie der alte. Nur ein Plan kauft 0,22 kWh mehr zu. Die Berechnung ist etwa 30 % schneller.
- **Laden aus dem Netz rechnet jetzt mit Verlusten.** Bisher galt dem Modell eine Kilowattstunde aus dem Netz als verlustfrei in der Batterie. Jetzt gehen 5 % im Wechselrichter verloren, und die Verluste der Batterie zählen beim Netzbezug mit. Wer Netzladen, Mindestladung am Abend oder Spitzenreserve aus dem Netz nutzt, sieht im Plan deshalb etwa 8 % mehr Netzbezug für dieselbe Ladung. Ist der günstige Strom nur knapp billiger, lädt der Plan lieber mit PV und kauft dafür den Strom fürs Haus zu, statt die Batterie aus dem Netz zu laden.

### Behoben

- **Die Netzgrenze beim Laden aus dem Netz hält auch mittags.** Die Batterieverluste gehen jetzt über den Zähler, auch die der gleichzeitigen PV-Ladung. Die erlaubte Ladeleistung zieht sie deshalb ab. Ohne das lag der geplante Netzbezug im Replay-Korpus bei 3,14 kW statt höchstens 3,0 kW.

## [2.1.101] - 2026-12-12

### Geändert

- **Der Handtest der Ambibox steuert über sidOS statt an ihm vorbei.** sidOS führt die Ambibox zweimal: als Ladestation und als Speicher (ESS). Bisher schrieb der Optimizer den Sollwert direkt an die Ladestation. Das Auto lud, aber die Box stand unter „Modus“ auf „Inactive“, und sidOS regelte mit seiner eigenen Logik daneben weiter. Jetzt geht der Sollwert an den Speicher-Block (Holding-Register 4000), so wie bei Solar Manager. Die Box zeigt dann „Externe Steuerung“ und sperrt ihre eigenen Knöpfe, solange der Test läuft. Der alte Weg bleibt als Einstellung „Steuerweg: Ladestation direkt“ (Tab Verbraucher), falls der neue an einer Box nicht funktioniert.

### Neu

- **Der Zustand der sidOS-Speicherebene wird gelesen** (ESS State: steuerbar, Sofort laden, Laden bis Abfahrt …). Er steht als „sidOS: …“ im Aktivitätsprotokoll und als Attribut `sidos_modus` am Sensor *Auto Status*. In den Rohregistern stehen auch die ESS-Blöcke, und jeder Wechsel bekommt einen Protokolleintrag.
- **Telemetrie:** Ein abgebrochener Handtest meldet zusätzlich Steuerweg und ESS State.

## [2.1.100] - 2026-12-12

### Behoben

- **Der Handtest der Ambibox endet, wenn die Wallbox aufgibt.** Meldet die Box während eines Lade- oder Entladetests „Fehler“ oder das Fahrzeug als „nicht steuerbar“, beendet der Optimizer den Test sofort und nennt den Grund im Panel. Bisher lief der Test bis zum Ablauf seiner Zeit weiter: Im Panel stand eine Stunde lang „Test läuft“, und alle 10 Sekunden ging ein Sollwert an eine Box, die nichts mehr tat. So geschah es am 11.12. knapp eine Minute nach dem Start eines Entladetests mit 10 kW. Meldet die Box den Fehler schon beim Start, bekommt sie eine Minute Zeit, sich zu fangen.

### Neu

- **Die Wallbox schreibt ins Aktivitätsprotokoll.** Jeder Statuswechsel der Ambibox steht dort mit Uhrzeit: Lädt, Entlädt, Pausiert, Fehler, Fahrzeug abgesteckt, nicht erreichbar. Dazu kommen Leistung, Ladestand des Autos, Steuerbarkeit und gemeldete Fehler. Start und Ende jedes Handtests stehen ebenfalls darin. Der Filter „Wallbox“ zeigt nur diese Einträge. Leistung und Ladestand allein erzeugen keinen Eintrag.
- **Ein Fehler der Wallbox steht mit den Rohregistern im Home-Assistant-Log**, als Warnung zusammen mit den Zustandscodes der Box. Genau diese Werte fehlten bisher, um so einen Fehler hinterher einzuordnen.
- **Telemetrie:** Ein Handtest, den die Box mit „Fehler“, „nicht steuerbar“ oder in Gegenrichtung beendet, wird gemeldet (Kategorie `ambibox_test`).

## [2.1.99] - 2026-12-12

### Geändert

- **Weniger Fehlalarme in der Telemetrie.** „Netzladung kommt nicht an“ wird erst geprüft, wenn seit dem Ladebefehl 5 Minuten vergangen sind. Fronius- und SMA-Anlagen meldeten das immer genau 3 Minuten nach dem Befehl, obwohl die Batterie kurz darauf mit voller Leistung lud. Eine neue Monatsspitze über der Grenze der Spitzenkappung wird nach der ersten Meldung im Monat erst wieder gemeldet, wenn sie um mindestens 0,2 kW höher liegt. Ein Anstieg um ein paar Watt sagte nichts Neues.

## [2.1.98] - 2026-12-07

### Behoben

- **Die Mindestladung am Abend gibt die eben gekaufte Energie nicht mehr ans Haus zurück.** Zwischen zwei Viertelstunden mit Netzladung gab der Optimizer den Wechselrichter frei, etwa wenn die Hauslast die Netzgrenze schon ausfüllte und für die Batterie nichts übrig blieb. Im Automatikmodus versorgte die Batterie dann das Haus und verbrauchte, was sie gerade aus dem Netz geladen hatte. Eine Anlage mit 8 kWh und 3 kW Netzgrenze stand am 30.11. mittags bei 51 %, entlud danach in der Freigabe mit bis zu 5,2 kW und hatte am Abend 41 % statt 80 %. So lief es dort an fast jedem Tag seit Ende November. Jetzt kennt der Fahrplan für jede Viertelstunde den Ladestand, den Mindestladung oder Spitzenreserve aus dem Netz an ihrem Ende verlangen. Liegt die Batterie darauf, sperrt ein Entladedeckel 0 die Entladung, und das Haus bezieht aus dem Netz, wie der Plan es vorsieht. Darüber versorgt die Batterie das Haus weiter. Die Statuskarte zeigt dann „Entladung gesperrt — hält Ladung für die Mindestladung“. Das wirkt bei allen Wechselrichtern, deren Entladung sich begrenzen lässt, bei SolaX und Victron nicht bei jeder Anlage. Das Ladeziel ist davon nicht betroffen: Es kauft nie zu, und ein Haus, das mehr braucht als vorhergesagt, bekommt den Strom weiter aus der Batterie.

## [2.1.97] - 2026-12-02

### Geändert

- **Der Optimierer baut jetzt auf Harald Geyers aktueller Fassung auf.** Bisher lief bei uns seine ältere Fassung über eine eigene Zwischenschicht auf dem Solver HiGHS. Harald arbeitet inzwischen in einer eigenen HiGHS-Fassung, und seine Korrekturen entstehen dort zuerst. Jetzt ist genau diese Datei unsere Grundlage, die Zwischenschicht ist weg. Von seiner Datei unterscheidet sich unsere nur noch durch die sechs markierten eigenen Abweichungen. Künftige Änderungen von Harald lassen sich so direkt übernehmen, unsere Vorschläge an ihn passen ohne Umschreiben. An den Fahrplänen ändert sich nichts: Über alle 277 Rechnungen aus echten Plänen sind Ergebnis, Netzbezug und Einspeisung gleich. Wo zwei Verteilungen gleich gut sind, kann das LP jetzt die andere wählen. Ein Planlauf dauert etwas länger, rund 0,1 Sekunden auf einem PC.
- Seine Hilfsdateien (`config_dummy.py`, `opt_test.py`, `timetableopt`) sind auf seinem aktuellen Stand.
- **Harald hat das Problem mit dem Endstand auf seine Art gelöst.** Unser Vorschlag (halb voll am Horizontende nur, soweit die PV hinkommt; ohne das war ein dunkler Horizont mit Batterie unter halb unlösbar) ging als Merge Request an ihn. Er hat es eleganter gemacht: Das Endziel läuft jetzt durch dieselbe Lösbarkeitsgarantie wie die Notstrom-Reserve. Wir übernehmen seine Fassung. Bei uns bleibt dazu nur eine Zeile, weil unsere Reserve-Schranke anders rechnet als seine. Ohne diese Zeile wäre das Endziel an trüben Tagen von halb voll auf fast leer gefallen. Am Verhalten ändert sich nichts.

### Behoben

- **Ein unlösbares Modell kann keinen leeren Fahrplan mehr liefern.** In Haralds HiGHS-Fassung gibt ein Modell ohne Lösung still einen Fahrplan aus lauter Nullen zurück, der wie ein gültiger Plan aussieht. Unsere Statusprüfung fängt das ab: Der Lauf scheitert laut und wird wie bisher als „Solver-Status: infeasible“ gemeldet. Ein Test hält beides fest.

## [2.1.96] - 2026-12-01

### Geändert

- **Harald Geyer hat unsere Korrektur für Batterien unter 0,2 C übernommen.** Die Klemmung aus 2.1.94 (große Batterie an kleinem Wechselrichter, sonst kein Fahrplan) steht jetzt wortgleich in seinem Optimierer. Bei uns trägt die Zeile seitdem seinen Wortlaut und ist keine eigene Abweichung mehr, es bleiben sechs. An der Rechnung ändert sich nichts. Seine zweite Änderung vom selben Tag, die Notstrom-Reserve auf die Ladeleistung zu begrenzen, haben wir nachgerechnet und nicht übernommen: Sie liefert über 612 Szenarien aus echten Plänen zwar immer einen Fahrplan, zwingt aber in 146 von 408 Szenarien zum Zukauf, zusammen 738 kWh und bis zu 27 kWh an einem Tag. Unsere Reserve-Schranke bleibt deshalb.

### Hinzugefügt

- **Nachweis für jede Änderung am Optimierer.** Neue Tests halten für jede Stelle, an der wir von Harald abweichen, fest, was sie sicherstellt: immer ein Fahrplan, kein erzwungener Zukauf, keine Einspeisung vor einem verfehlten Ladeziel, Heizstab nur aus PV-Überschuss. Geprüft wird über echte Pläne mit verschiedenem Wetter, Ladestand und Ladeleistung. Dazu kommt je Abweichung ein echter Fall, in dem ihr Rückbau die Regel bricht. So lässt sich bei jedem Abgleich mit Harald zeigen, welche unserer Änderungen er schon gelöst hat und welche wir weiter brauchen. Die Vollmessung über alle Pläne macht `scripts/modell_nachweis.py`.

## [2.1.95] - 2026-11-29

### Behoben

- **Telemetrie: Ein Fahrplan, der sich nicht rechnen lässt, wird auch im Modus Aus gemeldet.** Bisher kam der Fehler nur im Modus Ein an. Der Plan wird aber in jedem Modus gerechnet und angezeigt, und eine Anlage, die nie einen bekommt, schaltet auch niemand auf Ein. Der Fronius mit 33 kWh an 5 kW, den 2.1.94 behebt, rechnete deshalb tagelang keinen einzigen Plan, ohne dass eine Meldung ankam. Die Meldung trägt jetzt den Modus mit. Failsafe, Not-Aus und „Treiber wird nicht gesteuert“ bleiben im Modus Aus still, dort sind sie der gewollte Zustand.

## [2.1.94] - 2026-11-29

### Behoben

- **Große Batterie an kleinem Wechselrichter: wieder ein Fahrplan.** Ein Fronius Gen24 mit 33,2 kWh, 5 kW Batterieleistung und 20 % Mindest-Ladestand bekam keinen einzigen Plan, das Panel zeigte „ValueError: Variable 'battery_high2_p_0' hat lb=0 > ub=-0.414486“. Ursache ist eine Annahme im Optimierer von Harald Geyer: Er rechnet die Batterieverluste in drei Stufen (bis 0,1 C frei, bis 0,2 C 4 %, darüber 8 %) und setzt stillschweigend voraus, dass jede Batterie mindestens 0,2 C schafft. Das Fenster zwischen Mindest- und Maximal-Ladestand war 26,5 kWh groß, 0,2 C wären also 5,3 kW gewesen. Bei 5 kW wurde die Obergrenze der obersten Stufe negativ, und das Modell ließ sich gar nicht erst aufbauen. Jetzt hat diese Stufe dann die Breite null. Für jede Batterie ab 0,2 C ist das Modell unverändert; die Leistungsgrenze selbst halten Laden und Entladen wie bisher.

## [2.1.93] - 2026-11-30

### Behoben

- **OpenADR: Tagesprofile als Werteliste und Schleifen werden gelesen.** Ein Intervall darf mehrere Werte tragen (`values: [...]`); seine Dauer verteilt sich gleichmäßig auf sie — `P1D` mit 96 Werten sind 96 Viertelstunden. Bisher galt nur der erste Wert für das ganze Intervall. Ist die `duration` am Event länger als die Intervalle, wiederholt sich die Folge bis zum Event-Ende; ein Tagesprofil unter einem Event mit `P2Y` gilt also jeden Tag. Bisher galt es nur am Starttag, danach fehlte die Einspeise-OLS. Beides verwendet der Test-VTN von Harald Geyer, und Netzbetreiber wollen es auch nutzen.
- **OpenADR: Zwei Events mit derselben id gehen nicht mehr verloren.** Doppelte Events werden am Inhalt erkannt, nicht an der id; vorher fiel das zweite weg.

## [2.1.92] - 2026-11-27

### Behoben

- **Fronius: Große Batterien über 25 kWh werden wieder gesteuert.** Der Gen24 meldet im Register WChaMax die Kapazität der Batterie in Wh. Die Integration verwarf Werte über 25 000 als Lesefehler. Bei einer Anlage mit 33,2 kWh war WChaMax deshalb „unbekannt“, und jedes Ladelimit, jede Entladung und jede Netzladung scheiterte; die Diagnose am 26.11. zeigte das. Die Grenze liegt jetzt bei 100 000.

## [2.1.91] - 2026-11-27

### Behoben

- **energy agent: Der API-Schlüssel ist jetzt Pflichtfeld.** Wer die Bedarfsquelle auf energy agent umstellte, konnte ohne Schlüssel speichern, solange noch ein Gemeinschaftsname eingetragen war. Die Gemeinschaft wirkte dann nicht, und das fiel nur in der Telemetrie auf. Assistent und Einstellungen verlangen den Schlüssel jetzt, sobald eine Gemeinschaft aktiv ist.
- **Fronius: Ein gescheitertes Ladelimit nennt jetzt den Grund.** Als einziger Schreibpfad gab das Ladelimit bei einem Fehlschlag keinen Grund an, etwa bei fehlender Verbindung, nicht gefundenem SunSpec-Model 124 oder unbekanntem WChaMax. Die Diagnose meldete deshalb nur „Treiber meldet Fehlschlag“. Ein erfolgreiches Ladelimit löscht jetzt auch einen alten Fehlergrund.

## [2.1.90] - 2026-11-26

### Hinzugefügt

- **OpenADR als Bedarfsquelle der Energiegemeinschaft (Beta).** Eine Wiener EEG wird nicht über PeakShare abgewickelt, sondern über Colibri, und hat mit Colibri den Datenaustausch über OpenADR 3.1 vereinbart (der VTN soll bis 20.01.2027 stehen). Die Integration liest jetzt Gemeinschaften, die das EEG-Profil von Harald Geyer umsetzen. Je Gemeinschaft trägt man im Panel die OpenADR-Adresse ein und prüft sie mit „Verbindung prüfen“. Abgeholt werden die Programme `ec_feedin` und `ec_demand`: je Viertelstunde die Abnahmequote (OLS), also welchen Teil der Einspeisung die Gemeinschaft aufnimmt und welchen Teil des Bezugs sie liefert, dazu ihre Preise. Die Einspeise-Quote wirkt wie die feste Abnahmequote, nur mit Zeitverlauf: im Preissignal des Fahrplans, in der Geldbewertung und in der Bilanz. Die Bezugs-Quote fließt in den Gemeinschaftsbezug beim Laden aus dem Netz ein; das geht damit erstmals ohne PeakShare. Ein konstanter Preis der Gemeinschaft ersetzt die eingetragenen Sätze, ein zeitvariabler wird noch nicht übernommen. Die Bedarfskurve im Fahrplan zeigt die Lage der Gemeinschaft in Prozent. Gelesen werden nur öffentliche Daten, höchstens stündlich, und es wird nichts an die Gemeinschaft geschickt. Getestet ist das gegen einen lokalen Server im Format von Haralds Static VTN, noch nicht gegen einen echten VTN. Ein gescheiterter Abruf oder eine fehlende Einspeise-Quote geht an die Telemetrie (`eeg_bedarf`, `quelle: openadr`).

## [2.1.89] - 2026-11-26

### Behoben

- **Victron: Ein alter Entladedeckel bleibt nicht mehr unbemerkt im Gerät stehen.** Auf einer Victron-Anlage stand die „Max. Wechselrichterleistung“ nach einem Ausfall des GX am 11.11. zwei Wochen lang auf 500 W. Die Batterie gab dem Haus nie mehr als 0,7 kW, Spitzen kamen aus dem Netz, und die Monatsspitze stieg auf 22 kW. Die Integration meldete dabei „kein Entladedeckel“: Das Aufheben fand keinen gespeicherten Vorwert und endete still mit Erfolg. Jetzt merkt sich der Treiber den zuletzt geschriebenen Deckel über Neustarts hinweg. Steht dieser Wert noch im Gerät, setzt das Aufheben ihn auf „unbegrenzt“ (−1) zurück. Einen anderen Wert, den der Betreiber selbst eingestellt hat, lässt er stehen. Die Integration zeigt ihn dann aber in der Statuszeile („Gerät begrenzt die Entladung auf … W“) und meldet ihn an die Telemetrie (`guard_wirkung`/`deckel_fremd`).
- **Nach jedem Start wird ein stehender Entladedeckel aufgehoben, auch bei ausgeschalteter Spitzenkappung.** Bisher galt der Deckel nach dem Start nur dann als „Zustand unbekannt“, wenn die Spitzenkappung eingeschaltet war. Wer sie ausschaltete, während die Batterie gedeckelt war, behielt den Deckel über jeden Neustart hinweg. Bei einer Huawei-Anlage scheiterte so am 25.11. die Diagnose der Entladung an einem Deckel von 0 W.

## [2.1.88] - 2026-11-25

### Behoben

- **Nach einem langsamen Start von Home Assistant lädt sich die Integration selbst neu, statt tot liegen zu bleiben.** Dauert der Start zu lange, bricht Home Assistant die Integrationen ab, die noch einrichten, und versucht es bei ihnen nicht noch einmal. Bei einer Huawei-Anlage zog die Huawei-Integration den Start nach einem Absturz am 23.11. auf 485 s, und das Setup des Optimizers wurde nach 16 s abgebrochen. Die Messsensoren liefen weiter, Fahrplan, Steuerung und Telemetrie aber zweieinhalb Tage lang nicht. Weil die Spitzenkappung vor dem Absturz die Batterie mit einem Entladedeckel von 0 W gehalten hatte und Huawei diesen Wert behält, blieb die Batterie gesperrt: Sie lud aus der PV bis 95 %, und das Haus lief trotzdem ganz aus dem Netz. Jetzt erkennt die Integration den Abbruch, räumt auf und lädt sich 30 s nach dem Start von Home Assistant neu. Der Neustart hebt dann den Deckel auf. Der Abbruch wird an die Telemetrie gemeldet (`setup_abgebrochen`).
- **Schnellerer Start.** Das erste Verbrauchsprofil und der erste Abruf der Bedarfsprognose halten das Setup höchstens 8 bzw. 5 Sekunden auf und laden danach im Hintergrund fertig. Nach einem Absturz brauchte allein das Profil 22 Sekunden, weil die Datenbank beim Start langsam war.

## [2.1.87] - 2026-11-22

### Behoben

- **SolaX ohne Entladestrom-Entität: kein stündlicher Fehlversuch mehr beim Aufheben des Entladedeckels.** Auf einer SolaX-Anlage, deren solax_modbus-Integration die Entität `battery_discharge_max_current` nicht anbietet, meldete der Treiber trotzdem, er könne den Entladedeckel der Spitzenkappung setzen. Nach der ersten Diagnose der Ansteuerung galt der Deckel als „Zustand unbekannt“, und der Executor versuchte von da an jede Stunde, ihn aufzuheben – vergeblich, weil es nichts zu schreiben gab (EWA-HAG-0012, 21.11. 19:42 bis 22.11.). Jetzt bietet der SolaX-Treiber den Deckel nur an, wenn die Entität existiert (Zustand vorhanden oder aktiviert in der Entitätsregistrierung) oder ein von uns gesetzter Deckel gespeichert ist. Fehlt sie und haben wir nie gedeckelt, gilt das Aufheben als erledigt; die Diagnose überspringt den Bereich.

## [2.1.86] - 2026-11-19

### Behoben

- **Zurück von energy agent auf PeakShare: Die Gemeinschaft stimmt wieder, der Bedarf erscheint im Fahrplan.** Beim Zurückschalten bot die Auswahl weiter nur die Gemeinschaft von energy agent an, weil die Liste noch vom energy-agent-Abruf kam. Gespeichert wurde damit ein Name, den PeakShare nicht kennt, und der Fahrplan zeigte keinen Bedarf, auch nicht nach dem Neustart. Jetzt kommt die Liste immer von PeakShare, und nach einem Wechsel der Quelle werden Namen, die die neue Quelle nicht kennt, ersetzt: Gemeinschaft 1 durch die BEG der Liste, Gemeinschaft 2 wird geleert.

## [2.1.85] - 2026-11-19

### Behoben

- **energy agent: Der Bedarf der Gemeinschaft erscheint nach dem Umschalten sofort im Fahrplan.** Wer in den Einstellungen von PeakShare auf energy agent umschaltete, sah im Fahrplan keinen Bedarf und keinen Überschuss der Gemeinschaft, bis Home Assistant neu startete. Die Einstellungen wurden im laufenden Betrieb übernommen, dabei blieb der PeakShare-Abruf aktiv, und der kennt die energy-agent-Gemeinschaft nicht. Jetzt startet die Integration beim Wechsel zu oder weg von energy agent und bei einem neuen Schlüssel neu, und das Panel holt die Bedarfskurve kurz danach nach. Der Wechsel zwischen PeakShare und fester Abnahmequote bleibt ohne Neustart.

## [2.1.84] - 2026-11-19

### Hinzugefügt

- **energy agent als Quelle für den Bedarf der Gemeinschaft.** Neben der PeakShare-Prognose und der festen Abnahmequote lässt sich jetzt „energy agent“ wählen. Man trägt seinen persönlichen API-Schlüssel ein (anzulegen auf der energy-agent-Startseite, beginnt mit „ea_“), die Integration prüft ihn sofort und übernimmt die Gemeinschaften, in denen man Mitglied ist. energy agent liefert Erzeugung und Verbrauch der ganzen Gemeinschaft je Viertelstunde; daraus entsteht derselbe Saldo wie bei PeakShare (Bedarf oder Überschuss), und der Fahrplan legt die Einspeisung wie gewohnt in die Stunden, in denen die Gemeinschaft Strom braucht. Getestet mit einer BEG: 192 Viertelstunden über 48 Stunden. Tarife, Anteil und Gewichtung trägt man weiter selbst ein, wie bei PeakShare; die Schnittstelle liefert sie nicht. Steht „BEG“ im Namen, ist die Art der Gemeinschaft für das Laden aus dem Netz vorbelegt. Der Schlüssel landet weder im Plan-Archiv noch in der Telemetrie. Schlägt der Abruf fehl, etwa weil der Schlüssel abgelaufen ist oder die noch nicht stabile Schnittstelle sich geändert hat, meldet die Telemetrie das.

## [2.1.83] - 2026-11-11

### Behoben

- **Spitzenkappung: Der Entladedeckel geht beim Wechsel auf Normalbetrieb nicht mehr verloren.** Wechselte der Fahrplan von „Laden blockiert“ zurück auf Normalbetrieb, während die Batterie in der Reserve stand, hob die Freigabe den Deckel auf, und gleich danach setzte die Spitzenkappung ihn wieder. Am Wechselrichter lagen damit zwei Schreibvorgänge auf dasselbe Register in derselben Sekunde. Eine SolaX behielt den ersten Wert (30 A, also kein Deckel), die Integration hielt den zweiten (0 A, halten) für gesetzt und schrieb ihn nie neu. Die Batterie entlud zwei Stunden lang mit 2,6 kW aus der Reserve, bis 12 % und damit unter den Mindest-Ladestand von 15 %. Jetzt schreibt in diesem Fall nur noch die Spitzenkappung, einmal.
- **Spitzenkappung: Ein Entladedeckel, der nachweislich nicht wirkt, wird neu geschrieben.** Entlädt die Batterie drei Minuten lang deutlich über dem Deckel, wird er jetzt erneut an den Wechselrichter geschickt, höchstens zweimal hintereinander. Bisher wurde das nur gemeldet, und ein Wert, der am Gerät verloren ging, blieb verloren, solange sich der Deckel nicht änderte. Hält ein Gerät den Deckel grundsätzlich nicht, bleibt es bei der Meldung.

## [2.1.82] - 2026-11-09

### Behoben

- **Spitzenkappung mit Reserve aus dem Netz: Die Mindestreserve steht vor der nächsten Spitze, nicht erst beim Sonnenuntergang.** Bisher verlangte der Plan die Mindestreserve nur zum nächsten Sonnenuntergang. War sie danach aufgebraucht, holte er sie erst am nächsten Abend zurück. Eine Anlage verlor sie über Nacht, stand morgens am Boden und bezog 6,08 kW bei 4 kW Grenze. Eine andere brauchte sie um 16 und 18 Uhr auf und war für die Last um 19:15 leer. Jetzt gilt als Termin die Viertelstunde vor der ersten Spitze, die die Verlaufsdaten der letzten vier Wochen kennen. Liegt sie später als der Sonnenuntergang, bleibt der Sonnenuntergang der Termin. Bis dahin lädt der Plan im günstigsten freien Slot, meist in der Nacht. Im Fahrplan steht dann der Grund „Mindestreserve der Spitzenkappung (Spitze um 09:30)“.
- **Victron: Die Netzladung trägt einen Lastsprung im Haus nicht mehr minutenlang aus der Batterie.** Das ESS hält den Netzbezug auf dem Sollwert, die Batterie gleicht jede Änderung der Hauslast aus. Wurde eine kleine Anhebung des Sollwerts als wirkungslos zurückgenommen, waren weitere Anhebungen fünf Minuten gesperrt. Schaltete in dieser Zeit ein großer Verbraucher zu, entlud die Batterie drei Minuten lang mit 1,5 kW, statt mit 1,8 kW zu laden. Fällt die Batterie in der Sperre um mehr als 0,5 kW, gilt die Sperre jetzt als überholt, und der Sollwert zieht sofort nach.
- **Telemetrie: Keine Meldung „Monatsspitze überschritten“ mehr für eine Spitze, die im Modus Aus entstand.** Im Modus Aus prüft die Telemetrie nichts. Beim ersten Lauf zurück in Ein meldete sie die neue Monatsspitze trotzdem, als hätte die Spitzenkappung versagt. Jetzt merkt sie sich die Spitze dann nur, wie nach einem Neustart. Gemessen und abgerechnet wird die Spitze unverändert.

## [2.1.81] - 2026-11-06

### Behoben

- **Mindestladung am Abend: Mit einer Netzgrenze fängt der Plan früh genug an.** Die Netzgrenze gilt für Haus und Batterie zusammen. Der Plan schätzte den Hausverbrauch aus dem Profil, einem Mittelwert, und rechnete deshalb mit mehr Platz für die Batterie, als an Nachmittagen mit Kochen oder Autoladen übrig bleibt. Eine Anlage mit 6 kW Grenze erwartete 2,4 kW Hausverbrauch, gemessen wurden oft 4–5 kW, und bei Sonnenuntergang standen 85 % statt 90 %. Für die Mindestladung rechnet der Plan jetzt mit dem Hausverbrauch, der an 9 von 10 der letzten vier Wochen zur selben Uhrzeit nicht überschritten wurde. Diese Statistik führt die Integration für die Spitzenkappung ohnehin. Er beginnt dann früher. Zusätzlich gekauft wird nichts, und der übrige Plan rechnet weiter mit dem Profil.

### Geändert

- **Statuskarte: Der Hinweis auf eine höhere Reserve am Wechselrichter sagt, wo sie steht.** Er klang, als käme der Wert aus der Integration. Jetzt steht ausdrücklich da, dass er am Gerät eingestellt ist, die Integration ihn nicht gesetzt hat und nicht ändert, und wo man ihn findet: bei Victron am GX-Gerät unter ESS → Minimum SoC, bei Huawei in der FusionSolar-App, bei Fronius als Modbus-Wert MinRsvPct. Dazu kommt, was zu tun ist: entweder den Mindest-Ladestand in der Integration gleich setzen oder die Reserve am Gerät senken.

## [2.1.80] - 2026-11-06

Ergebnisse eines unabhängigen Reviews der Versionen 2.1.77 bis 2.1.79 (sechs parallele Prüfungen samt vollem Replay-Korpus).

### Behoben

- **Victron: Der Netzsollwert konnte bei der Netzladung hochlaufen (seit 2.1.78).** Hielten Lader oder BMS die Batterie unter der geplanten Leistung, etwa nachts, in der Absorptionsphase oder bei Kälte, stieg der erlaubte Netzbezug um 1 kW je Minute, simuliert auf über 11 kW nach zehn Minuten. Eine Anhebung, die weder Batterie noch Haus aufnehmen, wird jetzt wieder zurückgenommen und für fünf Minuten gesperrt. Zieht der Bezug nur langsam nach, wird ein Takt gewartet und dieselbe Anhebung danach noch einmal beurteilt.
- **Netzladen: Das Ladeziel steht wieder am Ende der Sonne (Rücknahme aus 2.1.79).** 2.1.79 legte den Termin auf den Sonnenuntergang, sobald danach noch günstiger Strom kam. Die vorsichtige Rückwärtsrechnung verlangte dann schon morgens eine volle Batterie: Netzkauf vor einem sonnigen Mittag, keine Einspeisung zwischen dem Ende der Sonne und dem Sonnenuntergang, an dunklen Tagen mehr Kauf am Ende des Planungszeitraums. Das Fenster zum günstigen Laden bis Sonnenuntergang bleibt, und es reicht: Der Plan füllt die Batterie von sich aus, wenn sich der Kauf rechnet.
- **Solcast mit lauter Nullen auch in der Steuerung als fehlend.** 2.1.77 hatte nur den Prognosevergleich repariert. Mit eigener Prognose wurde der vorsichtige Wert (p10) von Solcast geliehen und war dann gleich der Erwartung, ohne jeden Abschlag. Mit Solcast als steuernder Quelle plante der Fahrplan ohne PV, statt auf die Ersatzwerte zurückzufallen.
- **Huawei: keine Zwangsladung mit 0 kW mehr.** Ließ die Netzgrenze gerade nichts zu, etwa beim Kochen an der Grenze der Spitzenkappung, ging trotzdem eine Zwangsladung mit 0 kW ans Gerät. Jetzt gibt der Treiber frei wie die anderen sechs.
- **Telemetrie: kein Fehlalarm „Netzladung wirkungslos“ nach dem Ziel-Ladestand.** Victron, SolaX, SMA, Fronius und Sigenergy geben am Ziel selbst frei. Sank der Ladestand danach, sah das aus wie eine Netzladung ohne Wirkung.
- **Prognosevergleich: Eine spät nachgekommene Fremdprognose nimmt der eigenen Prognose den Tag nicht mehr.** Der Tag zählt im Vergleich weiter als spät, für den empirischen p10 der eigenen Prognose aber mit.
- **Spitzenkappung: Die Warnung zur Mindestreserve rechnet wie die Steuerung und läuft beim Tippen mit.** Die Mindestreserve gilt höchstens bis zur Maximalreserve, der Mindest-Ladestand mit seinem Deckel. Bei 35 % plus 40 Punkten und Maximalreserve 30 sind das 65 %, nicht 75 %.

### Geändert

- **Netzladen mit Bezug aus der Energiegemeinschaft: Die Batterie lädt dort, wo die Gemeinschaft mehr übrig hat.** Der Bezugspreis fragt nur, ob ihr Überschuss den eigenen Bezug deckt. Untertags ist das fast überall so, der Preis ist dann flach, und der Plan lud bei Gleichstand möglichst spät, kurz vor Sonnenuntergang, wo der Überschuss schrumpft. Jetzt bevorzugt er die Viertelstunden mit dem größeren Überschuss. Der Vorzug beträgt höchstens 0,2 ct, entscheidet also nur bei gleichem Preis, und geht nie in die Geldbilanz ein.

## [2.1.79] - 2026-11-06

### Behoben

- **Netzladen: Günstig laden geht jetzt bis zum Sonnenuntergang, nicht nur bis zum Ende der Sonne.** Das Ladeziel durfte aus dem Netz nur bis zum Ende des PV-Überschusses erreicht werden. An einem trüben Novembertag ist das mittags oder gar nicht, danach lud nur noch die Mindestladung am Abend. An einer Anlage mit Bezug aus der Energiegemeinschaft (19,1 ct untertags, 22,8 ct in der Nacht) blieb die Batterie so bei 91 % statt 100 %, obwohl jede Kilowattstunde vom Nachmittag billiger war als die der Nacht. Jetzt gilt der ganze Tag bis zum Sonnenuntergang. Lohnt sich das Laden nach dem Ende der Sonne noch, soll das Ladeziel bei Sonnenuntergang erreicht sein. Lohnt es sich nicht, bleibt alles wie bisher.

## [2.1.78] - 2026-11-06

### Behoben

- **Victron: Die Netzladung brach bei wenig Sonne für Minuten ein.** Erreichte die Batterie ihre Ladeleistung, halbierte der Treiber den erlaubten Netzbezug, weil man nicht sieht, ob gerade PV abgeregelt wird. An einer Anlage mit 0,8 kW PV fiel der Bezug von 5,8 auf 2,9 kW, und die Batterie lud 0,6 statt 2,4 kW. Hob der Treiber danach wieder an und nahm gerade das Haus mehr, galt das als Abregelung und sperrte jede Anhebung für 5 Minuten. Jetzt entscheidet die gemessene PV: Zurückgenommen wird höchstens so viel, wie die PV unter ihrem Höchstwert der letzten 5 Minuten liegt (mindestens 0,2 kW), und gesperrt wird nur, wenn die PV bei einer Anhebung wirklich fällt. Was das Haus nimmt, ist kein Fehler. Ohne PV-Sensor bleibt es beim bisherigen, vorsichtigen Verhalten.
- **Victron: Der DVCC-Ladestrom wird seltener geschrieben.** Er ist eine gespeicherte Einstellung des GX-Geräts. Weil sich die geplante Ladeleistung bei einer Netzgrenze jede Minute mit dem Hausverbrauch ändert, wurde er in 14 Minuten neunmal geschrieben. Jetzt erst ab 2 A Unterschied.

## [2.1.77] - 2026-11-06

### Behoben

- **Prognosevergleich: Solcast mit lauter Nullen gilt als fehlend.** Liefert die Solcast-Integration für den Tag nur Nullen, wurde das als „Solcast 0 kWh“ festgehalten. An einer Anlage war das vier Wochen lang jeden Tag so: Die Karte zeigte 0, und „wer lag näher“ zählte immer für die eigene Prognose. Jetzt gilt eine solche Reihe als fehlend, dann wird Forecast.Solar versucht, sonst bleibt die Spalte leer. Bereits gespeicherte Nullreihen werden beim Start verworfen.

### Geändert

- **Spitzenkappung: Warnung bei zu großer Mindestreserve.** Ergeben Mindest-Ladestand und Mindestreserve zusammen mehr als 50 %, warnen die Einstellungen: Die Batterie gibt darunter nur noch für Spitzen etwas ab, das Haus läuft die übrige Zeit aus dem Netz, und mit „Reserve aus dem Netz nachladen“ wird die Reserve jeden Abend zugekauft. An einer Anlage mit 35 % plus 40 Punkten lief das Haus nachts ganz aus dem Netz, nachmittags wurden rund 6 kWh nur für die Reserve gekauft. Die Anleitung zur Spitzenkappung sagt dasselbe.

## [2.1.76] - 2026-11-05

### Behoben

- **Hausverbrauch zählt das Auto an der Ambibox nicht mehr mit.** Bisher rechnete die Integration PV − Batterie − Netz − Heizstab, das ladende Auto landete also im Hausverbrauch und im Verbrauchsprofil, und ein zurückspeisendes Auto drückte die Rechnung ins Negative: In Ansfelden speiste ein Skoda Enyaq 4,9 kW zurück, die Hausbatterie lud damit, und der Hausverbrauch stand auf 0 mit „Bilanz unvollständig“. Jetzt wird die Leistung am Auto abgezogen, Laden positiv, Rückspeisen negativ — im Sensor, in der Live-Hauslast für Fahrplan und Executor und im Backfill der Stundenwerte. Das Attribut `auto_leistung_kw` am Hausverbrauch zeigt sie.
- **Wallbox Ambibox: Ladeleistung und Richtung stimmen** (aus den Betas 2.1.76-beta.1 bis 3). Meldet das Auto keinen Batteriezustand, kommt die Richtung aus dem Vorzeichen von *Power AC* (gemessen: Laden −2965 W, Rückspeisen +4970 W, Leerlauf −170 W). Beim Rückspeisen heißt der Status „Entlädt“, und die Prüfung auf Gegenrichtung greift.

### Geändert

- **Wallbox Ambibox: Der Handtest schreibt den Sollwert alle 10 s nach statt alle 30 s.** Ohne Nachschreiben startet die Box keine Sitzung und meldet nach rund 60 s „Fehler“; mit 30 s setzte das Auto beim Rückspeisen jede Minute 10–15 s aus, mit 10 s lieferte es fünf Minuten lang konstant 4,97 kW.
- **Wallbox Ambibox: Rohregister zur Fehlersuche** am Sensor *Auto Status* (Attribut `rohregister`, nicht aufgezeichnet).

## [2.1.76-beta.3] - 2026-11-05

### Geändert

- **Wallbox Ambibox (Beta): Sollwert wieder nachschreiben, jetzt alle 10 s.** Der Versuch aus beta.2 ist beantwortet: Ein einmal geschriebener Wert startet keine Sitzung, nach rund 60 s meldet die Box „Fehler“ — das ist ihr Watchdog. Mit 30 s Takt setzte das Auto beim Rückspeisen jede Minute 10–15 s aus; der engere Takt zeigt, ob das am Takt lag.

## [2.1.76-beta.2] - 2026-11-05

### Behoben

- **Wallbox Ambibox (Beta): Ladeleistung und Richtung stimmen.** Bisher hing die Richtung am *Battery State*, und den meldet nicht jedes Auto: Ein Skoda Enyaq stand durchgehend auf 0, also zeigte die Integration 0 kW, auch beim Laden mit 5 kW. Meldet das Fahrzeug keinen Batteriezustand, kommt die Richtung jetzt aus dem Vorzeichen von *Power AC* (positiv = Rückspeisen, gemessen +4970 W; ab 0,3 kW, darunter liegt der Eigenbedarf der Box). Der Status heißt beim Rückspeisen „Entlädt“ statt „Lädt“, und die Prüfung auf Gegenrichtung sieht endlich etwas.

### Geändert

- **Handtest schreibt den Sollwert nur noch einmal (Versuch).** Mit Nachschreiben alle 30 s setzte das Auto beim Rückspeisen jede Minute 10–15 s aus, Power AC fiel von 4970 auf −170 W. Der Versuch zeigt, ob die Pausen verschwinden und ob die Box einen Watchdog hat. Das Zeitlimit stoppt weiter aktiv.

## [2.1.76-beta.1] - 2026-11-05

### Hinzugefügt

- **Wallbox Ambibox (Beta): Rohregister zur Fehlersuche.** Der Sensor *Auto Status* trägt ein Attribut `rohregister`: jeder Wert des letzten Lesevorgangs mit seiner Modbus-Adresse, dreifach gedeutet (u32, i32, f32), dazu die zurückgelesenen Holding-Register. Anlass ist Ansfelden: Beim Laden mit 5 kW und beim Rückspeisen mit 4,5 kW zeigte *Auto Ladeleistung* 0 kW und der Batteriezustand blieb auf „Ruhezustand“; damit sieht auch die Prüfung auf Gegenrichtung nichts. Das Rückwärtslesen zeigt, ob die Box unseren Sollwert behält oder ein zweiter Regler ihn überschreibt. Das Attribut landet nicht in der Datenbank.

## [2.1.75] - 2026-11-05

### Geändert

- **Wallbox Ambibox (Beta): Entladetest auch für Autos ohne ISO 15118-20.** Der Handtest gab das Rückspeisen bisher nur frei, wenn das Fahrzeug über ISO 15118-20 lädt. In Ansfelden steckte ein Skoda Enyaq von 2021, der zurückspeisen kann, aber über ISO 15118-2 mit VWs eigener Erweiterung VAS — 15118-20 gab es damals noch nicht. Das Auto meldete der Box 10 kW Entladeleistung, der Knopf blieb trotzdem gesperrt. Jetzt genügt ISO 15118-20, ISO 15118-2 VAS oder eine vom Fahrzeug gemeldete Entladeleistung; DIN 70121 bleibt gesperrt. Die Anleitung nennt den Schalter „VW VAS“ in der Ambibox-Oberfläche.
- **Am selben Abend am Gerät geprüft:** Laden mit vorgegebener Leistung wirkt (5 kW bestellt, +5,0 kW im Hausverbrauch), Start aus „Gestoppt“ und Stopp ebenso; das Vorzeichen „negativ = laden“ stimmt, positiv brachte die Box in den Fehlerzustand. Die ersten Versuche luden fix mit 3 kW, weil ein zweites Energiemanagement (Solar Manager) die Box parallel steuerte — die Ambibox verträgt nur einen Regler.

## [2.1.74] - 2026-11-05

### Behoben

- **Diagnose: „Bestanden“ nur noch, wenn jeder Schritt wirkte.** Bisher machte ein bestandener Schritt einen nicht prüfbaren daneben wett: Beim Entladedeckel stand „bestanden“, obwohl nur das Halten zu sehen war, nicht die 0,5 kW und nicht das Aufheben. Jetzt heißt ein solcher Bereich „teilweise“.
- **Diagnose: keine falschen Fehler mehr, wenn der Hausverbrauch springt.** An einem Huawei stieg während der Zwangsentladung der Hausverbrauch auf 4,4 kW. Die Batterie lieferte die befohlenen 1,9 kW, die Einspeisung konnte aber nicht steigen, und die Diagnose meldete einen Fehler. Bleibt die Batterie bei hohem Hausverbrauch genau beim Sollwert, gilt die Entladung jetzt als wirksam, denn im Automatikbetrieb hätte sie das ganze Haus gedeckt. Ebenso ist das Aufheben eines Entladedeckels nicht bewertbar, solange nichts aus dem Netz bezogen wird: An einem Huawei und einer Victron deckte die Batterie danach einfach den ganzen, kleinen Hausverbrauch.

## [2.1.73] - 2026-11-05

### Behoben

- **Diagnose: Ein Ladelimit ohne Überschuss galt als Fehler.** Beim ersten Lauf an einem Kostal stieg während des 1-kW-Limits der Hausverbrauch auf 3,5 kW, für die Batterie blieben aus der PV nur 0,3 kW übrig, und die nahm sie auch, ins Netz ging nichts. Das Limit hat also gar nicht begrenzt, die Diagnose verlangte trotzdem 0,7 bis 1,25 kW und meldete einen Fehler. Lädt die Batterie weniger als das Limit und geht dabei nichts ins Netz, ist die Messung jetzt nicht bewertbar statt falsch. Beim Entladedeckel gilt dasselbe spiegelbildlich, wenn nichts aus dem Netz bezogen wird.

## [2.1.72] - 2026-11-05

### Geändert

- **Sigenergy entlädt mit „Command Discharging (PV First)“.** Die Diagnose zeigte an einer Anlage, dass der bisherige Modus „ESS First“ die ganze PV abregelt: Die Batterie lieferte die befohlenen 1,00 kW, die PV fiel dabei von 17,9 auf 0 kW, die Einspeisung von 4,2 auf 0,45 kW. Nachts spielt das keine Rolle, an einem Sommerabend, an dem um 19:30 noch 1 kW aus der PV kommt und der Fahrplan schon entlädt, ginge dieses Kilowatt verloren. „PV First“ lässt laut Spezifikation zuerst die PV liefern und die Batterie dazulegen; am Gerät ist das noch zu bestätigen. Bietet die Integration den Modus nicht an, bleibt es bei „ESS First“.
- **Diagnose: Regelt ein Gerät während eines Zwangsmodus die PV ab, heißt das „teilweise“, nicht „Fehler“.** Die Batterie liefert ja, nur steigt die Einspeisung nicht. Der Hinweis sagt, was passiert ist, und empfiehlt, nachts zu wiederholen; ein früheres „bestanden“ bleibt stehen. Jede andere Fehlwirkung nennt jetzt die gemessenen Werte statt nur „keine Wirkung gemessen“.

### Behoben

- **Diagnose-Ansicht:** Die aufgeklappten Details der laufenden Diagnose klappten alle zwei Sekunden wieder zu, sie bleiben jetzt offen. Die Symbole in den Knöpfen sitzen mittig, und auf sehr schmalen Handys (320 px) zeigt die Schrittleiste nur den Namen des laufenden Schritts, die Kopfzeile bricht sauber um.

## [2.1.71] - 2026-11-05

### Behoben

- **Diagnose: Ein Befehl, der nicht sofort wirkte, war „unklar“.** Der erste echte Lauf (Traun, Huawei, 05.11.) zeigte eine Zwangsentladung, die genau tat, was sie sollte: Die Batterie gab 0,97 kW ab, die Einspeisung stieg von 3,38 auf 4,33 kW. Im Messwert kam das nach rund 35 Sekunden an, weil die Huawei-Sensoren nur alle 30 Sekunden kommen. Die Beobachtung endete nach drei erfüllten Messungen, das Urteil verlangte aber vier, und davor lag eine ohne Wirkung. So wäre auf jedem Gerät mit Verzögerung fast jede Prüfung „unklar“ geworden. Beide verwenden jetzt dieselbe Regel.
- **Diagnose: treffendere Hinweise.** Bei voller Batterie heißt es jetzt „Batterie ist voll – bei niedrigerem Ladestand wiederholen“ statt „zur Mittagszeit wiederholen“, auch wenn gerade Mittag ist. Beim Entladedeckel steht da, dass die PV das Haus deckt oder die Batterie am Mindest-Ladestand steht. Nach einer Freigabe wartet das Zurücklesen, bis der Wechselrichter das zurückgesetzte Ladelimit meldet; beim Huawei stand direkt danach noch der alte Wert.

### Geändert

- **Diagnose: neue Fortschrittsanzeige.** Während des Tests zeigt eine Schrittleiste die sechs Bereiche, der laufende dreht sich. Darunter steht in einem Satz, was gerade passiert, etwa „Batterie speist ins Netz – die Einspeisung sollte um etwa 1 kW steigen“, mit einem Zeitbalken und dem Hinweis, ob die Wirkung schon da ist. Der Ladestand erscheint als Batterie mit Füllstand, PV, Batterie, Netz und Haus als Kacheln mit Richtung („lädt“, „speist ein“). Im Ruhezustand stehen die Bereiche als sechs Kacheln da, darüber das Ergebnis des letzten Laufs und darunter nur, was noch offen ist.

## [2.1.70] - 2026-11-05

### Hinzugefügt

- **Diagnose der Ansteuerung.** Ob ein Wechselrichter die Befehle wirklich umsetzt, zeigte bisher erst der Betrieb, Tage später und nur in den Lagen, die der Fahrplan zufällig erzeugte. In Grünbach lief am 21.09. eine Entladung 1¾ Stunden lang „erfolgreich“, ohne dass etwas ins Netz kam, und mehrere Treiberwege (Kostal- und Sigenergy-Deckel, Netzladung außer Huawei, Victron ganz) sind am Gerät noch nie gelaufen. Unter **Einstellungen → System → Ansteuerung prüfen** schickt die Integration jetzt der Reihe nach jeden Steuerbefehl an den Wechselrichter: Ladelimit 0 und 1 kW, Zwangsentladung, Freigabe, Entladedeckel 0 und 0,5 kW und dessen Aufheben, Netzladung. Für jeden Befehl prüft sie drei Dinge: ob er angenommen wurde, ob der Wert danach im Gerät steht und ob sich die gemessene Batterie- und Netzleistung so bewegt, wie er es verlangt. Während des Tests ist die Optimierung aus, danach wird der vorige Modus wiederhergestellt; nach einem Abbruch, Fehler oder Neustart wird immer freigegeben. Was sich gerade nicht prüfen lässt — das Ladelimit braucht PV-Überschuss, der Deckel einen Abend, an dem das Haus mehr braucht als die PV liefert —, wird geschrieben und zurückgelesen, aber als „teilweise“ ausgewiesen, nie als bestanden, und überschreibt kein früheres Ergebnis. Je Bereich sieht man, wann er zuletzt lief und mit welchem Ergebnis; wer die Steuerung einschaltet, bevor jeder Bereich geprüft ist, bekommt einen Hinweis. Das Protokoll mit allen Befehlen, Antworten und Messreihen lässt sich herunterladen und geht mit eingeschalteter Datenübermittlung automatisch mit, ohne Entity-IDs, Einstellungen und Adressen; ein gescheiterter Schritt erscheint in der täglichen Prüfung.

## [2.1.69] - 2026-11-04

### Hinzugefügt

- **Messkorrektur der PV-Prognose.** Bei Hochnebel rechnen die Wettermodelle zu hell: Sie sehen die Wolkendecke, nehmen darunter aber weit mehr Licht an, als im November durchkommt. In Traun lag die eigene Prognose am 3.11. bei 13,0 kWh, gemessen wurden 1,8; in Grünbach kam am 4.11. den ganzen Tag nur gut ein Drittel der Prognose. Der Fahrplan verließ sich auf diese Sonne, auch bei der Mindestladung am Abend. Jetzt vergleicht er laufend die gemessene PV-Leistung der letzten Stunde mit der Prognose und rechnet die nächsten drei Stunden mit diesem Verhältnis, gleich nach jetzt voll, danach abnehmend. Morgens, abends und während einer Abregelung korrigiert er nicht nach unten. Das gilt für jede Prognosequelle; der Faktor steht bei der Quelle im Fahrplan, etwa „Messkorrektur ×0,37“.

### Behoben

- **Prognosevergleich las die Solcast-Prognose einer anderen Anlage.** Steuert die eigene Berechnung, waren die Solcast-Felder leer, weil der Wechsel dorthin sie geleert hatte, und der Vergleich suchte sich die Solcast-Daten selbst. Spiegelt die Home-Assistant-Instanz Sensoren einer zweiten Anlage, wie es in Grünbach mit Traun der Fall ist, erwischte er deren Reihe; auch der von Solcast geliehene p10 kam von dort. Gelesen werden jetzt nur noch die eingetragenen Prognose-Sensoren. Leere Felder füllt das Update einmal aus der Solcast-Integration, auch bei englischen Sensornamen. Der Wechsel auf die eigene Berechnung leert die Sensoren nicht mehr, und bei eingeschaltetem Vergleich lassen sie sich unter **Solcast-Sensoren für den Vergleich** einsehen und ändern. Steuert Solcast, ist „PV-Prognose heute“ jetzt immer sichtbar: Dieser Sensor trägt die Halbstunden des laufenden Tages.

## [2.1.68] - 2026-11-04

### Behoben

- **Spitzenkappung: Eine leere Batterie kam im Winter nie wieder in die Mindestreserve.** Mit „Reserve notfalls aus dem Netz nachladen“ lud der Fahrplan nur vor einer Viertelstunde nach, in der die Statistik eine Spitze erwartet. Die Mindestreserve gilt aber immer, ihre Kurve fällt nirgends, und so forderte sie nie etwas. War die Batterie einmal leer, kam sie nur über die Sonne zurück in die Reserve, und die bringt im November nicht mehr, als das Haus braucht. Eine Anlage mit 23,5 kWh, 10 % Mindestreserve und 6 kW Grenze stand sechs Tage lang bei 9–13 %, ohne eine einzige Netzladung, während das Haus täglich Spitzen von 9 bis 12 kW zog. Jetzt lädt der Fahrplan eine unterschrittene Mindestreserve spätestens bis zum nächsten Sonnenuntergang wieder auf, in der günstigsten Viertelstunde davor, und nennt im Fahrplan den Grund.

## [2.1.67] - 2026-11-04

### Behoben

- **Mindestladung am Abend: Netzladung brach eine Stunde vor Sonnenuntergang ab.** Seit 2.1.65 entfiel ein Termin, dessen Viertelstunde weniger als eine Stunde in der Zukunft lag. Gedacht war das gegen einen Sofortkauf für einen Termin, der überraschend „jetzt“ ist; mit dem Sonnenuntergang als Termin traf es aber genau die letzte Stunde einer laufenden Netzladung. Traun am 03.11.2026: Freigabe um 16:00 bei 30 % statt der eingestellten 60 %. Der Termin bleibt jetzt bis zum Sonnenuntergang stehen.

### Geändert

- **Telemetrie: Eine verfehlte Mindestladung sagt, ob eine Grenze am Zähler sie verhindert hat.** Deckelte die Spitzenkappung oder die Netzgrenze des Netzladens die Netzladung bis zum Sonnenuntergang, nennt die Meldung jetzt die Grenze und wie viel bis dahin überhaupt aus dem Netz in die Batterie gepasst hätte. Anlass war eine Anlage mit rund 4,5 kW Dauerlast im Haus und einer Spitzenkappung von 5 kW: Für die Mindestladung von 50 % blieben 0,2 kW, der Abend endete bei 7 %. Das sah aus wie ein Versagen der Steuerung, war aber ein Widerspruch zweier Einstellungen, bei dem die Spitzenkappung gewollt Vorrang hat.

## [2.1.66] - 2026-11-03

### Geändert

- **Mindestladung am Abend lädt mit Puffer.** Der Fahrplan rechnete mit der vollen Netzladeleistung und lud genau in den letzten Viertelstunden vor dem Sonnenuntergang (Traun 03.11.2026: 6 kWh fehlten, geplant 14:45–16:30, keine Viertelstunde Luft). Braucht das Haus dann mehr, bleibt unter der Netzgrenze weniger für die Batterie. Jetzt rechnet er mit 70 % der erlaubten Netzladeleistung und beginnt bei großem Fehlbetrag und wenig PV entsprechend früher.

## [2.1.65] - 2026-11-03

### Behoben

- **Wallbox Ambibox: Ladestand 0 % und „Zustand 524288“.** Die Ambibox liefert ihre 32-Bit-Werte mit dem niedrigen Wort zuerst, gelesen wurde mit dem hohen zuerst. Damit stand jede Ganzzahl um 16 Bit verschoben (Sitzungszustand 524288 statt 8 = „Gestoppt“, höchste Ladeleistung 668 467 kW statt 10,2 kW), und jeder Gleitkommawert, also Ladestand, Kapazität und Batteriegesundheit, kam als winzige Zahl an, also 0. Gelesen und geschrieben wird jetzt in der Reihenfolge des Geräts. Der Schreibweg des Handtests hatte denselben Fehler: 3 kW wären als rund 196 MW angekommen; der Test lief nur deshalb nicht los, weil auch der Steuermodus verdreht gelesen wurde und das Auto als nicht steuerbar galt.
- **Kein Fahrplan an dunklen Tagen mit „Reserve notfalls aus dem Netz“.** Endete der Planungszeitraum kurz nach der Abendspitze des nächsten Tages, verlangte die Spitzenreserve davor noch Energie, die die Batterie bis zum Ende des Zeitraums nicht mehr abbauen konnte. Der Optimierer fand dann keine Lösung, und nach 15 Minuten gab der Failsafe den Wechselrichter frei — an solchen Tagen jeden Abend für eine Weile. Die Forderung wird jetzt auf das begrenzt, wovon der Plan noch auf seinen Endstand kommt, wie es das Ladeziel schon tat.
- **Mindestladung am Abend für den nächsten Tag.** Lag der erste Termin so früh, dass er nicht mehr erreichbar war (etwa wenn der PV-Überschuss gerade endete), bekam auch jeder spätere Termin keine Pflichtladung mehr; der Plan entlud dann vor dem Termin, statt auf die Mindestladung zu laden. Jetzt wird nur der unerreichbare Termin übersprungen.
- **Netzladung unter der Grenze der Spitzenkappung auch im Plan.** Der Executor begrenzte jede Netzladung auf die Grenze der Spitzenkappung, der Plan aber nur die Pflichtladung, nicht das Laden zu günstigen Preisen. Die Batterie lud dann weniger als geplant. Beide rechnen jetzt mit derselben Grenze.
- **Heizstab im Plan nur, wo das Modell ihn einplant.** Hatte das Modell in einem Slot keine Wärme vorgesehen, etwa weil das Haus die PV braucht oder das Tagesbudget aufgebraucht ist, zeigte der Plan trotzdem Wärme aus abgeregelter PV.
- **WiNAP nach der endgültigen Verordnung.** Der Winter-Nieder-Arbeitspreis gilt laut Systemnutzungsentgelte-Grundsatzverordnung (BGBl. II Nr. 299/2026) von 23 bis 5 Uhr statt 22 bis 4 Uhr wie im Entwurf, und erstmals ab 1. Oktober 2027 (§ 32 Abs. 4). Wirksam war er bisher nicht, weil die Tarifverordnung noch keinen Satz enthält; jetzt greift er auch dann nicht vor Oktober 2027, wenn eine Tabelle früher einen liefert.

### Hinzugefügt

- **Der Fahrplan sagt, warum er lädt oder Ladung hält.** Je Viertelstunde steht der Grund im Plan, im Tooltip des Diagramms und für die laufende Viertelstunde in der Statuskarte, zum Beispiel „Netzladung für die Mindestladung (90 % um 16:15); Bezug begrenzt durch die Spitzenkappung (4,0 kW)“, „Netzladung, weil günstig: 12,1 ct statt 19,4 ct danach“, „Hält Ladung für das Ladeziel (100 % um 15:00), auch bei schwacher Sonne“ oder „Hält die Spitzenreserve“. Reine Preisentscheidungen ohne Ziel (etwa Einspeisen in Bedarfsstunden der Gemeinschaft) erklärt er noch nicht. Das Diagnose-ZIP enthält die Gründe mit.
- **Mindestladung im Ladestands-Diagramm** als violette Raute, wie das Ladeziel als blauer Kreis. Am Ende des Planungszeitraums abgesenkte Ziele sagt der Tooltip dazu.

### Geändert

- **Mindestladung am Abend gilt beim Sonnenuntergang.** Bisher war ihr Termin das Ende der PV-Zeit, also die letzte Viertelstunde, in der die Sonne mehr lieferte, als das Haus brauchte. An einem trüben Herbsttag lag das schon zu Mittag: Traun am 03.11.2026 lud bis 13:15 aus dem Netz, kam bis dahin nur auf 21 %, und danach forderte für den Abend nichts mehr, obwohl 60 % eingestellt waren. Jetzt steht die Mindestladung jeden Tag beim Sonnenuntergang (Uhrzeit aus Home Assistant, wie `sun.sun`), auch an einem Tag ganz ohne PV. Die Sonderregeln für dunkle Tage, winzigen Überschuss und Überschuss vor dem Planstart fallen damit weg. Das Ladeziel bleibt am Ende der PV-Zeit.
- **Mindestladung am Abend: kein Sofortkauf mehr für einen Termin, der praktisch jetzt ist.** Liegt der Sonnenuntergang weniger als eine Stunde in der Zukunft und der Ladestand unter der Mindestladung, kaufte der Plan bisher sofort mit voller Leistung (3–10 kW), ohne den Wert noch erreichen zu können. Termine weniger als eine Stunde ab jetzt entfallen; die Mindestladung gilt dann ab dem nächsten Tag.
- **Am Ende des Planungszeitraums gilt für Ladeziel, Mindestladung und Spitzenreserve dieselbe Regel.** Passt ein Termin kurz vor dem Ende von 48 Stunden nicht mehr zum festen Endstand des Optimierers, wird er abgesenkt statt gestrichen. Für den letzten Plan-Tag zeigt der Plan damit auch beim Ladeziel einen (niedrigeren) Termin.
- **Interner Umbau**: Ladeziel, Mindestladung, Spitzenreserve aus dem Netz und die Netzlade-Grenzen rechnet jetzt ein Modul an einer Stelle, statt elf Methoden, die einander aufriefen. Über alle Pläne des Replay-Korpus verhaltensgleich geprüft, bevor die beiden Änderungen oben dazukamen.
- **Replay-Korpus**: 58 echte Fahrpläne von fünf Anlagen (Fronius, Huawei, Kostal, SolaX, Sigenergy) werden bei jedem Testlauf mit dem aktuellen Code nachgerechnet und gegen feste Regeln geprüft. Die vier Fehler oben hat er gefunden.

## [2.1.64] - 2026-11-02

### Hinzugefügt

- **„Batterie aus dem Netz laden“ und die Mindestladung am Abend für alle Wechselrichter** (Beta). Neu dabei sind SMA (CmpBMS-Betriebsart „Laden“ mit der geplanten Batterieleistung), SolaX Gen4/Gen5 (Fernsteuerung Mode 1 mit positiver Leistung; Gen6 hat diese Fernsteuerung nicht), Kostal (negativer Batterie-Sollwert, Register 1034; in Österreich nach jeder Netzzuschaltung zehn Minuten gesperrt) und Sigenergy („Command Charging (PV First)“). Die Sonne lädt zuerst, der Rest kommt aus dem Netz. Kennt das Gerät keinen Ziel-Ladestand, beobachtet der Treiber ihn selbst und gibt am Ziel frei. Am Gerät erprobt ist das Laden aus dem Netz weiterhin nur bei Huawei.
- **Spitzenkappung mit der Batterie für alle Wechselrichter** (Beta). Neu sind Kostal (Register 1040, wartet nach einem Sollwert den Rückfall des Wechselrichters ab), Sigenergy („ESS Max Discharging Limit“, „halten“ als 0,01 kW) und Victron („Max. Wechselrichterleistung“ = Batteriedeckel plus gemessene DC-PV, nachgeführt, damit die Sonne der MPPT-Laderegler weiter ins Haus kommt; nur mit einer Integration, die −1 schreiben kann). Damit gibt es auch „Reserve notfalls aus dem Netz nachladen“ für alle.
- **Telemetrie: Ein Entladedeckel, der nicht wirkt, wird gemeldet** (`guard_wirkung`). Gibt die Batterie trotz Deckel über sechs Läufe deutlich mehr ab, oder steht sie trotz Netzbezug über der Grenze, kommt das in der täglichen Prüfung an — nicht erst, wenn die Monatsspitze schon da ist. Die neuen Deckel sind bei Kostal, Sigenergy und Victron am Gerät noch unbelegt.
- **Spitzenkappungs-Karte erklärt die Reserve-Schwelle**: „unter 35 % (20 % Mindest-Ladestand + 15 % Spitzenreserve)“, als Satz und als Tooltip an den Strichen im Balken.

### Behoben

- **Mindestladung am Abend an dunklen Tagen.** Liegt die PV den ganzen Tag unter der Hauslast, gab es kein „Ende der PV-Zeit“ und damit keinen Termin — die Mindestladung wirkte genau an den Tagen nicht, für die sie gedacht ist. Jetzt gilt dann das Ende der erwarteten Erzeugung. Ein Tag, dessen Überschuss schon vorbei ist, bekommt keinen zweiten Termin, und ein winziger Überschuss zu Mittag zieht den Termin nicht mehr auf Mittag.
- **Telemetrie der Mindestladung**: Endet die PV früher als prognostiziert, wird der heutige Termin trotzdem geprüft; nach einer Pause, „Aus“ oder ausgeschalteter Telemetrie kommt kein Fehlalarm, und gemeldet wird höchstens einmal am Tag.
- **Das Ladeziel füllt die Batterie nicht über Pflicht-Viertelstunden aus dem Netz.** Gab die Reserve der Spitzenkappung Viertelstunden zum Nachladen frei, nutzte das Ladeziel sie mit und lud bis 100 %. Diese Viertelstunden gehören jetzt allein der Reserve und der Mindestladung.
- **Victron: eigene Werte nie als Einstellung des Betreibers.** Kam das MQTT-Echo verzögert, konnte ein eigener Wert — etwa ein Entlade-Sollwert — als Wert „von vorher“ gesichert werden, und jede spätere Freigabe hätte ihn zurückgeschrieben. Betraf auch Netzsollwert und DVCC-Ladestrom. Eine echte Änderung am GX bleibt dagegen erhalten.
- **Sigenergy: Freigabe vervollständigt (Nachtrag zu 2.1.63).** Die Freigabe setzt Lade- und Entladelimit auch bei ausgeschaltetem Remote EMS zurück — aber nur Werte, die nachweislich vom Optimizer stammen; ein vom Betreiber gesetztes Limit bleibt. Scheitert nach dem Moduswechsel nur ein Nebenschritt, gilt der Befehl und bleibt überwacht; ein verspäteter Befehlsmodus wird zurückgerollt.
- **SolaX und SMA: Rücknahme am Ziel-Ladestand.** Der Rückruf lief im falschen Thread, die Netzladung endete erst mit dem nächsten Takt (bis vier Minuten bzw. eine Minute später). Scheitert die Rücknahme, wiederholt der Treiber nur sie, statt weiterzuladen.
- **SolaX Gen6** (ohne Mode 1) meldet keine Zwangsentladung mehr an, die nie stattfand; die Steuerung gibt in solchen Slots frei.
- **Kostal**: Eine nach Entladung oder Netzladung stillstehende Batterie gilt nicht mehr als Reserve der Spitzenkappung; die Netzladung pendelt nicht mehr am Ziel; ein nach einem Neustart stehen gebliebener Deckel gilt nicht als Grenze der Batterie.
- **Beim Entladen der Integration** setzt ein noch laufender Steuerlauf nach der Freigabe keine neuen Befehle mehr.

### Geändert

- **Die Anleitungen nennen einen Meldeweg** (GitHub-Issues mit dem Diagnose-ZIP aus Einstellungen → System → Fahrplan-Archiv), sagen je Wechselrichter, was bei einem Absturz von Home Assistant stehen bleibt, und erklären Mindestladung und Reserve aus dem Netz mit Zahlenbeispielen. Neue Übersicht „Funktionen je Wechselrichter“.
- **Spitzenkappung im Panel**: Kann der Wechselrichter die Entladung nicht begrenzen, verlangt das Panel mindestens einen Verbraucher.

## [2.1.63] - 2026-11-02

### Behoben

- **SolaX: Eine geplante Entladung endet nicht mehr nach einer Minute.** Seit etwa solax_modbus 2026.10 schaltet die SolaX-Integration einen Fernsteuerbefehl (Mode 1) ausdrücklich ab, sobald ihre Wiederholungszeit abläuft. Der Optimizer setzte diese Zeit auf 60 s und schreibt nur, wenn sich der Plan ändert — eine Entladung, die eine Stunde laufen sollte, hörte nach etwa einer Minute auf. Der Treiber löst einen laufenden Befehl jetzt alle 4 Minuten selbst erneut aus, die Wiederholung der Integration steht auf 10 Minuten. Fällt Home Assistant aus, endet der Befehl am Gerät weiterhin spätestens 5 Minuten nach dem letzten Schreiben.
- **Sigenergy: Lade- und Entladelimit gehen bei der Freigabe zurück.** Laut Sigenergy-Spezifikation V2.9 gelten „ESS Max Charging Limit“ und „ESS Max Discharging Limit“ in jedem Betriebsmodus, auch nachdem Remote EMS wieder aus ist. Der Treiber ging noch von V2.7 aus („nur in den Befehlsmodi“) und ließ beide bei der Freigabe stehen: Ein „Laden gesperrt“ aus dem Fahrplan hätte so im eigenen EMS des Geräts weitergegolten, ein Entladelimit aus einer Einspeisung den Eigenverbrauch gedeckelt. Jetzt setzt jede Freigabe beide auf die Nennleistung zurück, bevor Remote EMS ausgeht, und jeder Befehl stellt das Limit, das er nicht braucht, ebenfalls auf die Nennleistung.
- **Victron: Die Rücknahme am Ziel-Ladestand läuft wieder.** Der Treiber beobachtet den Ladestand während einer Entladung oder Netzladung selbst und nimmt den Netzsollwert am Ziel zurück, weil das GX-Gerät keinen Ziel-Ladestand kennt. Der Rückruf dafür war aber so angemeldet, dass Home Assistant ihn in einem fremden Thread ausführte und den Auftrag daraus abwies. Die Rücknahme lief deshalb nie: Eine Entladung ging bis zum ESS-Mindest-Ladestand, eine Netzladung lief weiter bis zum nächsten Takt.

## [2.1.62] - 2026-11-02

### Hinzugefügt

- **Mindestladung am Abend** (Reiter **Netzladen**, mit „Batterie aus dem Netz laden“). Ein Ladestand, den die Batterie am Ende der PV-Zeit auf jeden Fall haben soll. Schafft die erwartete PV das nicht, lädt der Fahrplan den Rest aus dem Netz, unabhängig vom Preis, aber in den günstigsten Viertelstunden davor, also bevorzugt dann, wenn die Gemeinschaft Strom übrig hat. Gekauft wird nur bis zu diesem Wert; was darüber bis zum Ladeziel fehlt, kommt weiter nur von der Sonne oder aus Viertelstunden, in denen sich der Zukauf rechnet. Liegt der Ladestand am Ende der PV-Zeit trotzdem mehr als 3 Prozentpunkte darunter, meldet die Telemetrie das als **abendladung**, mit Schwellwert, gemessenem und geplantem Ladestand.

### Behoben

- **Das Ladeziel füllt die Batterie nicht mehr über Pflicht-Viertelstunden aus dem Netz.** Gab die Reserve der Spitzenkappung Viertelstunden zum Nachladen frei, nutzte das Ladeziel sie mit und lud bis 100 %, auch wenn die Reserve nur eine kleine Menge brauchte. Diese Viertelstunden gehören jetzt allein der Reserve und der Mindestladung am Abend.

### Geändert

- **Eine Bürgerenergiegemeinschaft wird beim Bezug automatisch als solche gerechnet.** Heißt die Gemeinschaft „BEG …“ oder „Bürgerenergiegemeinschaft …“, steht die Art im Abschnitt **Bezug aus der Gemeinschaft** fest auf **Bürgerenergiegemeinschaft (volle Netzgebühr)** und ist gesperrt. Ein früher gespeichertes „lokal“ gilt nicht mehr: Eine BEG bekommt keine Ermäßigung der Netznutzung, der Fahrplan hätte ihren Strom sonst zu billig gesehen.

## [2.1.61] - 2026-11-02

### Behoben

- **Spitzenkappung, „Reserve aus dem Netz“: kein Netzladen mehr wegen des Horizontendes.** Lag der Ladestand innerhalb der Mindestreserve, sah die Planung das Ende des 48‑h‑Horizonts als Bedarf: Dort fehlte ihr der nächste Wert der Reservekurve, und sie rechnete mit 0. Die Mindestreserve wurde so zu einer Forderung am letzten Slot, die ohne Zukauf nicht erreichbar war. Das gab die billigsten Netzslots frei, und das Ladeziel füllte die Batterie dann mittags bis 100 % aus dem Netz, auch wenn sich das nicht rechnete (eine Anlage plante am 02.11.2026 5,8 kWh Netzladung zu 17,6 ct). Gefordert wird jetzt nur noch, wo die Kurve im Horizont wirklich fällt.

## [2.1.60] - 2026-11-01

### Hinzugefügt

- **Die Telemetrie meldet jetzt Probleme der Spitzenkappung und des Netzladens.** Bisher kamen dort nur Schreibfehler an; ob die Kappung versagt oder eine Netzladung gar nicht in der Batterie landet, sah man nur an der Anlage. Neu sind drei Meldungen, nur im Modus Ein und nur mit Einwilligung: **peak_exceeded**, wenn trotz eingeschalteter Spitzenkappung eine neue Monatsspitze über dem Grenzwert entsteht, mit Ladestand, Reserve, Entladedeckel und abgeschalteten Verbrauchern im Kontext (die erste Novemberspitze vom 1.11. wäre so sofort aufgefallen); **guard_wirkung**, wenn eine befohlene Netzladung nicht ankommt (weniger als die Hälfte über drei Minuten, nur gemeldet, nicht abgebrochen) oder Guard 3 bei einer Entladung aufgibt; **peak_switch**, wenn sich ein Verbraucher nicht schalten lässt (ohne Entitätsnamen). Das Profil enthält jetzt auch die Einstellungen von Spitzenkappung und Netzladen (Grenzwert, Reserven, Anzahl der Verbraucher, Bezugsquelle), nie die Verbraucher selbst.

## [2.1.59] - 2026-11-01

### Geändert

- **Der Reiter Tarife trennt Einspeisung und Bezug.** Statt einer Karte „Vergütung und Kosten“ gibt es die Karten **Einspeisung** und **Bezug**, und im Block jeder Gemeinschaft stehen **Einspeisung in die Gemeinschaft** und **Bezug aus der Gemeinschaft** als eigene, farbig abgesetzte Abschnitte. Die Bezugstarife fürs Laden aus dem Netz sind aus dem Reiter Netzladen hierher zurückgezogen: der Bezugstarif deines Lieferanten (fest oder Börsenpreis samt Aufschlägen) am Ende der Karte **Bezug**, der Bezugspreis und die Art der Gemeinschaft bei jeder Gemeinschaft. Sichtbar sind sie bei Huawei, Victron und Fronius, auch ohne Expertenmodus, weil auch die Reserve der Spitzenkappung sie nutzt. Der Reiter Netzladen hat nur noch Schalter, Grenze am Zähler und Mindestvorteil.
- **„Batterie aus dem Netz laden“ lässt sich erst einschalten, wenn ein günstigerer Bezugspreis eingerichtet ist** (Börsenpreis, Bezug aus der Gemeinschaft oder zeitvariable Netzentgelte, bei den ersten beiden mit Netzbereich). Bis dahin steht unter dem Schalter, was fehlt. Ein Bezugspreis aus dem Tarifblatt des Vereins zählt dabei mit.

## [2.1.58] - 2026-11-01

### Hinzugefügt

- **Spitzenkappung: Reserve notfalls aus dem Netz nachladen** (Beta, Reiter Spitzenkappung, Huawei und Fronius). Bisher holte die Batterie ihre Reserve nur aus der Sonne und ging nach einem trüben Tag womöglich leer in eine Nacht mit Spitze. Mit der Option lädt der Fahrplan nach, was zur Reserve fehlt, unabhängig vom Preis, aber in den günstigsten Viertelstunden vor der ersten erwarteten Spitze. Mit Bezug aus der Gemeinschaft sind das die Viertelstunden, in denen sie Strom übrig hat. Gefordert wird die Reserve erst vor der Viertelstunde, die sie braucht, etwa vor der Wärmepumpe am Morgen, damit der Plan die Wahl hat. Haus und Ladung bleiben zusammen 0,3 kW unter dem Grenzwert, und gekauft wird nur in den dafür gewählten Viertelstunden. Jede Netzladung, auch die wirtschaftliche, hält jetzt bei eingeschalteter Spitzenkappung deren Grenze ein.

- **„Batterie aus dem Netz laden“ jetzt auch beim Fronius Gen24** (Beta, Expertenmodus, Reiter Netzladen). Der Treiber legt über Modbus einen festen Ladepunkt fest, das Spiegelbild der erzwungenen Entladung, und erlaubt dafür mit `ChaGriSet` das Laden aus dem Netz. Den Vorwert von `ChaGriSet` sichert er, auch über einen Neustart hinweg, und schreibt ihn bei jeder Freigabe zurück. Einen Ziel-Ladestand fürs Laden kennt der Gen24 nicht; der Treiber liest dafür den Ladestand des Geräts und gibt am Ziel frei. Am Gerät ist das noch nicht erprobt: Offen ist, ob im Webinterface zusätzlich „Laden aus dem Netz“ erlaubt sein muss, ob die Ladeleistung bei schwankender PV hält und ob die Freigabe sauber in den Automatikbetrieb zurückführt.

### Behoben

- **Die Legende der Energieprognose überlappt nicht mehr** (#9). Eine lange Bezeichnung wie „Eigene Berechnung (Open-Meteo)“ lief in „Solcast“ hinein, weil die Legende im Diagramm in festen Spalten stand. Sie steht jetzt über dem Diagramm und bricht bei Platzmangel um.
- **Die Spitzenkappung hielt am Monatsende keine Reserve für den Morgen des Monatsersten.** Der Plan rechnete die Reserve über den ganzen 48-Stunden-Horizont mit einer Grenze: der eingestellten oder der schon erreichten Monatsspitze, je nachdem, welche höher war. Am 31. Oktober abends lag die Oktoberspitze über jeder Nacht, also hielt der Plan nichts zurück, auch nicht für den 1. November, an dem die Spitze wieder bei null beginnt. Die Batterie war leer, als die Wärmepumpe um 07:30 vor dem PV-Start die erste Novemberspitze setzte: 4,24 kW bei einer Grenze von 3,5 kW. Die Monatsspitze gilt jetzt nur in ihrem eigenen Monat. Ab Mitternacht des Monatsersten rechnet die Reserve wieder mit der eingestellten Grenze, und der Abend davor hält zurück, was der Morgen braucht.

## [2.1.57] - 2026-10-30

### Hinzugefügt

- **Die Statuskarte warnt, wenn der Wechselrichter mehr Reserve hält als eingestellt.** Darunter entlädt er die Batterie nicht, auch nicht fürs Haus, und der Plan übernimmt den höheren Wert als Untergrenze. Bisher war das nirgends zu sehen. Beim Fronius ist das der Modbus-Wert MinRsvPct, den das Webinterface nicht anzeigt. Auf einer Anlage stand er drei Wochen lang auf 49 %, eine Vorgängerversion hatte ihn angehoben zurückgelassen. Eingestellt waren 20 %, und die Batterie blieb jede Nacht bei 49 % stehen, während das Haus Netzstrom kaufte. Der Fronius-Treiber liest den Wert jetzt stündlich statt täglich, damit die Warnung nach dem Zurücksetzen bald verschwindet.

## [2.1.56] - 2026-10-30

### Hinzugefügt

- **Tarife der Energiegemeinschaft kommen automatisch vom Verein.** Für alle Gemeinschaften der Energiewende Ansfelden in PeakShare stehen die Sätze des Tarifblatts jetzt am Server. Die Integration übernimmt Einspeisung Tag und Nacht, das Nachtfenster und den Bezugspreis fürs Netzladen. Ein neues Quartal greift am Stichtag von selbst, auch wenn es vorab eingetragen wird. Seit Q4/2026: 9,80 ct für PV, 10,80 ct für Speicherstrom nach Sonnenuntergang, Bezug 13,70 ct brutto. Das Nachtfenster „nach Sonnenuntergang“ rechnet der Fahrplan jeden Tag aus dem Sonnenstand. Geholt wird die ganze Liste ohne Kennung, unabhängig von der Telemetrie; mit **Eigene Werte verwenden** gelten wieder die eingetippten Zahlen.

## [2.1.55] - 2026-10-30

### Geändert

- **Victron: Eingeschaltetes „Geplantes Laden“ sperrt den Einrichtungsassistenten nicht mehr.** Die Meldung bleibt rot, aber ein Knopf **„Trotzdem weitermachen“** lässt weiter, für Betreiber, die ihre Ladezeitfenster behalten wollen. In diesen Zeitfenstern wirkt der Fahrplan nicht. Alle anderen Probleme am GX-Gerät sperren weiter.
- **Netzladen wird wie „Bezugsspitzen kappen“ geschaltet:** Statt des Hakens eine Schalterkarte mit „Aktiv“/„Aus“. Die Auswahl des Bezugstarifs nennt den festen Arbeitspreis jetzt mit Wert und Reiter („Fester Arbeitspreis (25,00 ct, Reiter Tarife)“) statt „wie oben“, was seit dem eigenen Reiter nirgends mehr hinzeigte.

## [2.1.54] - 2026-10-30

### Behoben

- **Liegt der Ladestand unter dem Mindest-Ladestand, rechnet der Plan jetzt vom gemessenen Ladestand aus.** Bisher sah das Optimierungsmodell die Batterie dann „leer am Mindest-Ladestand“: Bei einem Boden von 80 % und gemessenen 30 % zeigte der Plan 83 %, sah kaum Platz und begrenzte das Laden, sodass die Sonne ins Netz ging statt in die Batterie. Jetzt gilt unterhalb des eingestellten Werts der Ladestand selbst als Boden. Es wird nichts entladen, der Plan sieht den ganzen freien Platz und lädt nach. Die rote Linie im Diagramm zeigt weiter den eingestellten Wert.

### Hinzugefügt

- **Victron ESS als siebter Wechselrichter (Feldtest).** Multiplus oder Quattro mit GX-Gerät (Cerbo GX, Venus GX, Ekrano GX), ein- oder dreiphasig, über die in Home Assistant eingebaute Integration **Victron GX** (MQTT im Heimnetz, ab Home Assistant 2026.5). Messwerte und Steuerung laufen über dieselbe Integration, ohne HACS und ohne eigenes Modbus. Das Ladelimit setzt den DVCC-Ladestrom, die Einspeisung den ESS-Netzsollwert. Die Freigabe schreibt die Werte zurück, die vorher am GX-Gerät standen, auch nach einem Neustart. Den Ziel-Ladestand einer Entladung überwacht die Integration selbst, weil das GX-Gerät für den Netzsollwert keinen kennt.
- **Der Einrichtungsassistent prüft die Einstellungen am GX-Gerät.** Er lässt erst weiter, wenn der ESS-Modus „Optimiert“ ist, Dynamic ESS und „Geplantes Laden“ aus sind, DVCC an ist und die Einspeisung nicht unter 100 W begrenzt ist. Die Messwerte erkennt er selbst, die Netzleistung immer vom Netzzähler: Eine einzelne Phase lag an einer dreiphasigen Anlage um 1,4 kW daneben.
- **Batterie aus dem Netz laden (Beta) auch mit Victron.** Der Fahrplan lädt dann mit dem DVCC-Ladestrom als Ladeleistung und einem positiven Netzsollwert, PV zuerst, den Rest aus dem Netz, bis zum geplanten Ladestand. Den Sollwert führt die Integration alle 30 Sekunden an der Messung nach und hält die Batterie dabei knapp unter der geplanten Leistung: Ein zu hoher Sollwert ließe das GX-Gerät die PV abregeln, um den Bezug zu halten. Nimmt die Batterie gegen Ende der Ladung weniger auf, wird der Bezug deshalb zurückgenommen statt erhöht. Am Gerät ist das noch nicht erprobt. Mit Bezug aus der Energiegemeinschaft lädt der Plan genau dann, wenn die Gemeinschaft laut PeakShare Strom übrig hat, und ersetzt so feste Zeitfenster („Geplantes Laden“).
- **„Batterie aus dem Netz laden“ gibt es jetzt auch in den Releases**, nicht mehr nur in den Betas. In den Einstellungen bleibt die Option als Beta gekennzeichnet.
- **„Batterie aus dem Netz laden“ hat einen eigenen Reiter „Netzladen“** (Expertenmodus, Huawei und Victron), gekennzeichnet als Beta wie der Reiter „Spitzenkappung“. Dort stehen alle Felder, die nur das Netzladen betreffen, auch der Bezugspreis aus der Gemeinschaft, der bisher bei der Gemeinschaft stand. Dazu gibt es eine eigene Anleitung „Batterie aus dem Netz laden“.
- **Die Reiter der Einstellungen sind am Handy beschriftet.** Bisher zeigte die schmale Ansicht nur Symbole in einer Zeile. Jetzt stehen bis zu sieben Reiter in einem Raster mit vier Spalten, Symbol über Beschriftung, die Beta-Kennzeichnung in der Ecke.
- **Anleitungen** „Victron einrichten“ (auch im Assistenten) und „Victron vorbereiten“, mit der Einrichtung der Integration je Sicherheitsprofil. „Ungültige Authentifizierung“ heißt: Das GX-Gerät lehnt das Passwort ab, der Benutzername spielt keine Rolle.

## [2.1.53] - 2026-10-29

### Geändert

- **Karte „Bezugsspitze & Spitzenkappung“ sagt, wogegen die Reserve rechnet.** „Keine Reserve nötig“ nennt jetzt den Maßstab mit Wert: die aktuelle Monatsspitze, wenn sie schon über der Grenze liegt, sonst die Grenze. In Grünbach stand dort „keine Spitze über die Schwelle“, gemeint waren 7,43 kW Oktoberspitze, gelesen wurden die eingestellten 2 kW. Der Ladestand-Balken zeigt „Reserve bis x %“ statt „Schwelle x %“ und bei Reserve 0 nur den Mindest-Ladestand; vorher stand derselbe Wert (20 %) unter zwei Namen da.
- **Anwender-Doku kürzer und einfacher**, Fakten und Zahlen unverändert. Neu ist eine Grafik in der Anleitung „Spitzenkappung“, die zeigt, wie die Reserve aus den letzten vier Wochen entsteht und über die Nacht fällt.
- **Batterie-Stufe der Spitzenkappung an einem Fronius geprüft** (Grünbach, 29.10.2026): Reserve gesetzt → Entladelimit 0 am Gerät, Haus aus dem Netz; 6,4 kW Last unter der Schwelle → Batterie hält weiter; Reserve zurück → Automatik, Batterie übernimmt das Haus nach rund 40 Sekunden.
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.53-beta.1] - 2026-10-29

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.52 mit der Karte „Bezugsspitze & Spitzenkappung“ und der Spitzenkappung für SolaX. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.52] - 2026-10-29

### Hinzugefügt

- **Spitzenkappung mit der Batterie jetzt auch bei SolaX.** Die Batterie hält ihre Reserve über den maximalen Entladestrom (`battery_discharge_max_current`), das Gegenstück zum Ladelimit, das der Treiber schon nutzt. Der eingestellte Wert wird gesichert und beim Aufheben wiederhergestellt. Am Gerät noch nicht geprüft.
- **Karte „Bezugsspitze & Spitzenkappung".** Die Angaben, die bisher in einer Zeile der Statuskarte und einem langen ⓘ-Text steckten, haben eine eigene Karte: Monatsspitze, laufende Viertelstunde als Balken gegen die Schwelle, Leistungspreis je Monat, die Tagesspitzen des Monats als Diagramm mit Grenze und Monatsspitze, und im laufenden Monat, was die Spitzenkappung gerade tut, getrennt nach Batterie (Ladestand, Schwelle, Reserve) und Verbrauchern (an, aus, abgeschaltet bis wann). Frühere Monate lassen sich durchblättern. Die Zeile in der Statuskarte zeigt nur noch Wert und Hinweis und springt per Tipp zur Karte.

### Geändert

- **Leistungspreis: Stand der Grundsatzverordnung.** Der gemessene Leistungspreis gilt für Haushalte erst ab der Umstellung des Netzbereichs: frühestens 1.1.2027, ohne Meldung des Netzbetreibers 1.12.2027, spätestens 1.7.2028; bis dahin gilt eine Pauschale. Der Anteil am Netznutzungsentgelt liegt 2027 und 2028 bei 40 %, ab 2029 bei 50 % (E-Control, 14.10.2026). Die Beträge bleiben Richtwerte, bis die Tarifverordnung im Dezember erscheint.
- **„Reserve 0 %" heißt jetzt, was es ist:** keine Reserve nötig, die Batterie arbeitet normal und hält erst am Mindest-Ladestand.
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.52-beta.1] - 2026-10-29

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.51 mit der Spitzenkappung über die Batterie. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung. Mit ihr darf der Plan die Abendreserve der Spitzenkappung auch mit günstigem Netzstrom auffüllen, wie jedes andere Ladeziel.

## [2.1.51] - 2026-10-29

### Hinzugefügt

- **Spitzenkappung mit der Batterie** (Huawei, Fronius, SMA). Ab 2027 kostet die höchste Viertelstunde Netzbezug im Monat extra. Wird die Batterie knapp, hält sie jetzt eine Reserve für Spitzen zurück. Darin gibt sie nur noch ab, was über dem eingestellten Grenzwert liegt, den Grundverbrauch bezieht das Haus aus dem Netz. Wie groß die Reserve ist, rechnet die Integration aus dem Verbrauch der letzten vier Wochen. Gezählt wird, was über der Grenze lag, so viel, wie 9 von 10 Tagen nicht überschritten haben, und nur bis zur nächsten Sonne, sodass die Reserve über die Nacht fällt. Einstellbar sind Mindest- und Maximalreserve (Vorgabe 0 und 30 %). Der Fahrplan rechnet die Reserve mit ein und verkauft sie am Abend nicht mehr; Haralds Optimierungsmodell bleibt dabei unverändert. Anzeige in der Statuskarte (Zeile „Bezugsspitze“), als Linie im Ladestandsdiagramm und im Fahrplan-Status.
- **Spitzenkappung ist keine Beta mehr.** Der Tab „Spitzenkappung“ steht in den Einstellungen für alle, mit eigener Anleitung. Verbraucher abzuschalten bleibt die zweite Stufe und geht weiterhin mit jedem Wechselrichter; abgeschaltet wird erst, wenn die Batterie die Spitze nicht mehr deckt.

### Geändert

- **Spitzenkappung pendelt nicht mehr.** Beim Abschalten merkt sich die Integration die höchste Leistung der letzten fünf Minuten oder die neu eintragbare Nennleistung des Verbrauchers. Muss ein Verbraucher kurz nach dem Wiedereinschalten erneut aus, bleibt er jedes Mal doppelt so lange aus (5 bis 60 Minuten).
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.51-beta.1] - 2026-10-28

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.50 mit dem Fix für das unerreichbare Ladeziel. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.50] - 2026-10-28

### Behoben

- **Kein Verkauf mehr, wenn das Ladeziel nicht erreichbar ist.** An einem Tag, an dem die Sonne nicht für 100 % reichte, plante der Fahrplan trotzdem rund 0,2 kW Einspeisung in jedem sonnigen Slot. Die Steuerung begrenzte dafür das Laden auf die geplante Leistung, und bei wechselhaftem Wetter ging jede Sonnenspitze darüber ins Netz. Bei einem Mitglied waren das 1,9 kWh statt der geplanten 0,36, und die Batterie endete bei 81 % statt bei geschätzt rund 90 % (rund 1,5 kWh mehr bei 15,8 kWh). Ursache: Die Grenze „so voll, wie die Sonne es noch schafft“ rechnete beim Laden pauschal mit 8 % Verlust; das Rechenmodell verliert bei langsamem Laden weniger und verkaufte den Unterschied. Jetzt rechnen beide gleich. Plant ein Slot dann nur noch Laden (keine Einspeisung, keine Wärme, keine Abregelung, maximaler Ladestand 100 %), gibt die Steuerung den Wechselrichter frei, und er lädt alles, was da ist. Nachgerechnet über 875 archivierte Pläne der betroffenen Anlage: kein Plan wird unlösbar, keiner kauft mehr Strom zu.

### Dokumentation

- Steuerungsbeschreibung, Karte „Bezug“, Dashboard-Funktionen und Entwickler-Doku (Release-Ablauf, Tests, Treiber-Schnittstelle, Abweichungen von Haralds Optimierer) auf den Stand des Codes gebracht.

### Geändert

- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.50-beta.1] - 2026-10-26

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.49 mit dem korrigierten Aktivitätsprotokoll und der Karte „Bezug“. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.49] - 2026-10-26

### Behoben

- **Das Aktivitätsprotokoll zeigt neue Einträge nur noch einmal.** Ein Mitglied sah jeden neuen Eintrag zwei- bis dreimal, etwa dreimal „Laden begrenzt auf 3.1 kW“ um 09:15; nach „Aktualisieren“ waren die Duplikate weg. Ursache waren mehrere parallele Live-Abos: Solange Home Assistant die Anmeldung noch nicht bestätigt hatte, startete jede Zustandsänderung eine weitere. Jetzt hängt nur das jeweils neueste Abo Einträge an. Bei einem Verbindungswechsel wird das alte abgemeldet statt vergessen, und eine Anmeldung, die nach 15 Sekunden noch hängt, wird ersetzt. Einträge, die eintreffen, während die Liste gerade lädt, gehen nicht mehr verloren. 30 neue Panel-Tests laufen gegen die echte Panel-Datei; gegen den alten Stand schlagen 20 davon fehl, darunter das gemeldete Fehlerbild. Beitrag von andi-arbeit-agent (#7), überarbeitet.

### Hinzugefügt

- **Neue Karte „Bezug“:** was aus dem Netz kam und was es gekostet hat. Die Kosten sind Netzbezug mal Bezugspreis der jeweiligen Viertelstunde, brutto, ohne Grundgebühr und Leistungspreis. Viertelstunden ohne erfassten Preis (etwa kurz nach einem Neustart, bevor ein Fahrplan steht) zählen nicht als 0 €. Die Karte nennt diese Menge, und der Preis je kWh gilt für den Rest. Dazu die höchste Viertelstunde des Zeitraums. Beitrag von andi-arbeit-agent (#8), überarbeitet.
- **„Einspeisung“ und „Bezug“ lassen sich durchblättern**, Tag für Tag, Monat für Monat, Jahr für Jahr. Ein vergangener Tag zeigt die Viertelstunden aus einem neuen Archiv. Es wird beim Tageswechsel geschrieben, braucht rund 4 kB je Tag und nach einem Jahr knapp 2 MB. Abschaltbar unter System → „Verlauf vergangener Tage“; Tage von vor dieser Version zeigen nur die Summe.
- **Tageswerte im Energiefluss:** Produktion, Netzbezug und Einspeisung seit 04:00 stehen oben links im Bild. Sie kommen aus demselben Messzeitpunkt wie die Leistungen daneben.
- **Dashboard-Karten einzeln ausblenden** unter System → „Dashboard“. Das gilt je Gerät und sofort, ohne Speichern und ohne Neuladen der Integration; der Status bleibt immer sichtbar.

### Geändert

- **Die Punkte im Energiefluss laufen halb so schnell.** Ab rund 4 kW lief vorher alles am Anschlag und war bei 11 kW nur noch Flimmern.
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.49-beta.1] - 2026-10-22

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.48 mit dem Maus-Zoom im Optimierungsplan. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.48] - 2026-10-22

### Behoben

- **Strg + Mausrad zoomt nur noch das Diagramm.** Am Laptop zoomte mit dem Optimierungsplan die ganze Webseite mit. Chrome lieferte das Rad-Ereignis als nicht abbrechbar, weil der Lauscher am Shadow-Root hing; jetzt hängt er am Panel selbst. In Headless-Chromium waren vorher 12 von 12 Strg-Rad-Ereignissen nicht abbrechbar, jetzt keines. Firefox meldet das Rad in Zeilen statt in Pixeln, das wird umgerechnet, damit ein Rastschritt dort nicht viel zu weit zoomt.

### Hinzugefügt

- **Bereich mit der Maus aufziehen.** Mit gedrückter linker Maustaste einen Zeitraum im Optimierungsplan markieren, Loslassen zoomt genau darauf. Ein einfacher Klick ändert nichts, ein Doppelklick zeigt wieder den ganzen Plan. Safari am Mac schickt den Trackpad-Pinch als eigene Gesten-Ereignisse; auch die zoomen jetzt das Diagramm statt der Seite. Auf iPhone und iPad bleibt es beim Zwei-Finger-Zoom aus 2.1.47, ohne dass die Gesten-Ereignisse ein zweites Mal zoomen. Beitrag von andi-arbeit-agent (#6).

### Geändert

- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.48-beta.1] - 2026-10-20

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.47 mit dem Zoom im Optimierungsplan. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.47] - 2026-10-20

### Hinzugefügt

- **Der Optimierungsplan lässt sich zoomen.** Mit zwei Fingern auseinanderziehen zoomt in die Zeitachse, um den Punkt zwischen den Fingern; am PC geht das mit Trackpad-Pinch oder Strg + Mausrad über dem Diagramm. Ist gezoomt, schiebt ein waagrecht wischender Finger den Ausschnitt (am PC waagrecht wischen oder Umschalt + Rad), senkrecht scrollt die Seite wie gewohnt. Der kleinste Ausschnitt sind zwei Stunden, die Zeitmarken stehen dann bis zur vollen Stunde dicht. „Ganzer Plan“ über dem Diagramm zeigt wieder alles, ebenso das Umstellen von Plan oder Verlauf. Beitrag von andi-arbeit-agent (#5).
- **Die Karten „Einspeisung“ und „Prognosevergleich“ lassen sich zuklappen** wie der Optimierungsgewinn; der Zustand bleibt gespeichert.

### Geändert

- **Die Werteanzeige im Optimierungsplan verdeckt den Zeitpunkt nicht mehr.** Sie stand genau über der Stelle, die man lesen wollte, auf Fingerhöhe. Jetzt sitzt sie oben im Diagramm neben der Cursorlinie, auf der Seite mit mehr Platz.
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.47-beta.1] - 2026-10-19

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.46 mit den Energiefluss-Punkten per Skript statt SMIL. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.46] - 2026-10-19

### Behoben

- **Die Punkte im Energieflussdiagramm laufen auch auf iPhones, auf denen sie stehen blieben.** Auf einem iPhone lief kein Punkt, einer klebte links oben in der Ecke des Diagramms; auf anderen iPhones lief alles. Das Panel baut das Diagramm bei jeder Sensoränderung neu, und die SVG-Animationen (SMIL) des frisch eingesetzten Diagramms starteten dort nicht. Die Punkte bewegt jetzt ein eigenes Skript mit rund 30 Bildern je Sekunde; neue Punkte beginnen am Anfang ihrer Leitung statt in der Ecke, und beim Neuzeichnen laufen sie weiter, wo sie waren. Beitrag von andi-arbeit-agent (#4).

### Geändert

- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.46-beta.1] - 2026-10-19

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.45, also ohne „Laden blockiert“ in Viertelstunden ohne PV-Überschuss. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung.

## [2.1.45] - 2026-10-19

### Behoben

- **Kein „Laden blockiert“ mehr, wenn gar keine Sonne da ist.** Plante eine Viertelstunde weder Laden noch Entladen, setzte die Steuerung das Ladelimit auf 0, damit PV-Überschuss ins Netz geht statt in die Batterie. Nachts und an trüben Nachmittagen gibt es aber keinen Überschuss: Das Limit hielt dort nichts frei und sperrte nur jedes Laden, das ein anderer Regler auslöst. Eine Anlage in Winterthur mit Huawei EMMA, die an trüben Tagen nachts aus dem Netz laden sollte, endete so immer wieder bei „Laden blockiert“; der Betreiber musste die Erweiterung dafür pausieren. Erwartet eine Viertelstunde laut Prognose keinen PV-Überschuss und plant sie weder Einspeisung noch Heizstab, gibt die Steuerung jetzt frei („Normalbetrieb (kein PV-Überschuss)“). Die Entladung fürs Haus ist dieselbe wie vorher.

### Geändert

- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten**, im Release ausgeblendet und ohne Wirkung.

## [2.1.45-beta.1] - 2026-10-18

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder an.** Inhaltlich entspricht diese Beta dem Release 2.1.44 mit der neuen Beschriftung der Einspeise-Karte. Dazu kommt die Option in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei), samt Beschreibung in der Tarife-Anleitung. Ein in früheren Betas gesetzter Haken wirkt wieder.

## [2.1.44] - 2026-10-18

### Geändert

- **Die Einspeise-Karte sagt, was sie wirklich zählt.** Die Kachel hieß „an die Gemeinschaft“ und zählte nur die Einspeisung in Viertelstunden, in denen die Gemeinschaft laut PeakShare-Prognose unterversorgt war, höchstens ihren Restbedarf. Mittags, wenn die Gemeinschaft Überschuss hat, ergab das 0 kWh. Tatsächlich bekommt aber auch dann jeder Erzeuger anteilig etwas zugeteilt, ungefähr im Verhältnis Verbrauch zu Erzeugung der Gemeinschaft. Wie viel, lässt sich nicht berechnen, weil PeakShare nur den Saldo liefert und nicht Verbrauch und Erzeugung getrennt. Die Kachel heißt deshalb jetzt „bei Gemeinschaftsbedarf“, der Rest im Diagramm „übrige Einspeisung“ statt „zum Basistarif“, und ein Hinweis unter der Karte erklärt das, auch am Handy lesbar. Im Quotenmodus bleibt alles wie bisher.
- **„Batterie aus dem Netz laden“ bleibt den Betas vorbehalten.** Wie in 2.1.43 ist die Option im Release ausgeblendet und ohne Wirkung; wer sie testen will, nimmt die Beta.

## [2.1.44-beta.1] - 2026-10-18

### Geändert

- **„Batterie aus dem Netz laden“ ist in der Beta wieder da.** Im Release 2.1.43 war die Option ausgeblendet und ohne Wirkung; in dieser Beta steht sie wieder in den Einstellungen (Tab Tarife, Expertenmodus, nur Huawei) und arbeitet wie in 2.1.43-beta.3, samt der Grenze am Zähler und der Zuteilung des Gemeinschaftsbezugs nach Anteil. Ein in den früheren Betas gesetzter Haken wirkt damit wieder. Die Beschreibung steht wieder in der Tarife-Anleitung.

## [2.1.43] - 2026-10-18

### Geändert

- **Neues Energieflussdiagramm in der Statuskarte.** Daniel war das alte Diagramm zu fad; Vorbild ist die Karte „Energieverteilung“ von Home Assistant. Die Knoten sind jetzt Kreise im Kreuz: PV oben, Netz links, Haus rechts, Batterie unten, der Heizstab klein oben rechts neben der PV. Jede Leitung hat ihre eigene Spur mit runden Ecken. Wandernde Punkte zeigen, wohin Strom fließt, je mehr Leistung, desto schneller, und gleich schnell auf jeder Leitung. Beim Neuzeichnen laufen sie dort weiter, wo sie standen, auch nach einem Tab im Hintergrund. Der Ring ums Haus zeigt, woher der Verbrauch kommt, der Ring um die Batterie ihren Ladestand. Wie viel über jede Leitung fließt, steht in einer Zeile unter dem Diagramm, auch am Handy lesbar. Ein auf 0 begrenzter Hausverbrauch ist wie in der Werte-Ansicht mit „Haus *“ markiert. Mit „Bewegung reduzieren“ gibt es durchgezogene Linien statt Punkte. Beitrag von andi-arbeit-agent (#3), nach zwei Review-Runden überarbeitet.

### Entfernt

- **„Batterie aus dem Netz laden“ ist vorerst zurückgezogen.** Die Option aus den Betas 2.1.43-beta.1 bis beta.3 ist in den Einstellungen nicht mehr zu sehen, und ein dort gesetzter Haken wirkt nicht mehr: Der Fahrplan kauft keinen Strom für die Batterie. Ausgeblendet und trotzdem aktiv hätte er sich nicht mehr abschalten lassen. Die Berechnung bleibt im Code und kann später wieder freigegeben werden.

### Aus den Betas übernommen

- **Ein dunkler Horizont hat wieder einen Fahrplan** (aus beta.1). Haralds Modell verlangt am Ende der 48 Stunden eine halb volle Batterie. Stand sie darunter und brachte die Prognose zu wenig Sonne, gab es keine Lösung. Der Endstand ist jetzt auf das begrenzt, was die PV allein erreicht; Pläne, die schon lösbar waren, bleiben gleich.

## [2.1.43-beta.3] - 2026-10-13

### Geändert

- **Die Leistungsgrenze beim Netzladen gilt jetzt am Zähler.** Das Feld heißt „Höchster Netzbezug beim Laden aus dem Netz“ und begrenzt Haus und Batterie zusammen, bisher nur den Anteil der Batterie — der Hausverbrauch kam obendrauf. Der Fahrplan rechnet dafür mit Hausverbrauch und PV-Prognose, die Steuerung führt die Ladeleistung alle 30 Sekunden an den gemessenen Werten nach: Läuft der Herd oder kommt weniger Sonne als geplant, lädt die Batterie langsamer, statt dass der Bezug über die Grenze steigt. Das Haus selbst wird nie begrenzt. Leer heißt jetzt: keine eigene Grenze. **Wer in beta.1/beta.2 einen Wert eingetragen hat, prüft ihn** — er meint jetzt den ganzen Bezug.

## [2.1.43-beta.2] - 2026-10-12

### Geändert

- **Gemeinschaftsbezug beim Netzladen wird zugeteilt wie die Einspeisung.** Bisher nahm der Fahrplan beim Bezug die billigere Gemeinschaft zuerst, so weit sie laut PeakShare Überschuss hatte, und ließ den Aufteilungsschlüssel außer Acht. Jetzt bekommt jede Gemeinschaft wie bei der Einspeisung deinen Anteil am Bezug angeboten und liefert davon, was sie übrig hat; der Rest kostet den Preis deines Lieferanten. Anlass war eine Anlage in zwei Gemeinschaften, BEG zu 1 % und EEG zu 99 %: Mit einem eingetragenen BEG-Preis hätte der Plan einen Großteil des Bezugs der BEG zugerechnet.

### Hinzugefügt

- **Bürgerenergiegemeinschaft als dritte Art beim Bezugspreis.** Neben „lokal“ und „regional“ gibt es „Bürgerenergiegemeinschaft (volle Netzgebühr)“. Eine BEG reicht über Netzgebiete hinweg, hat keinen Ortstarif und keine Befreiung vom Förderbeitrag, billiger kann dort nur der Energiepreis sein. Mit den Netz-OÖ-Sätzen sind das 9,0 ct Netzanteil je kWh statt 3,9 ct bei einer lokalen EEG.

### Bestätigt

- **Die Huawei-Zwangsladung braucht „Laden aus dem Netz“ nicht.** Am 12.10. lud ein SUN2000 mit ausgeschaltetem Schalter 5 kW aus dem Netz, drei Sekunden nach dem Befehl.

## [2.1.43-beta.1] - 2026-10-12

### Hinzugefügt

- **Batterie aus dem Netz laden (Beta, nur Huawei).** Ein Mitglied wollte in den Monaten, in denen die PV den Speicher nicht füllt, aus dem Netz nachladen. Die neue Option in den Einstellungen (Tab Tarife, Expertenmodus) lässt den Fahrplan das Ladeziel auch mit Netzstrom erreichen, aber nur in Viertelstunden, in denen der Netzstrom billiger ist als der Strom, den die Batterie danach in der Nacht ersetzt, nach Lade- und Entladeverlust, Alterungskosten und einem Mindestvorteil (Vorgabe 2 ct). Billiger ist er mit Spot-Bezug, mit Bezug aus der Energiegemeinschaft (verringertes Netznutzungsentgelt, lokal −57 % bzw. regional −28 %, ohne Elektrizitätsabgabe und Erneuerbaren-Förderbeitrag nach § 75 Abs. 5 EAG und § 2 Abs. 1 Z 4 ElAbgG, nur so weit die Gemeinschaft laut PeakShare Überschuss hat) oder mit einem eigenen SNAP-/WiNAP-Arbeitspreis. Die neuen Preisfelder erscheinen erst mit dem Haken und sind erst dann Pflicht; ohne Haken rechnet der Fahrplan genau wie vorher. Am Grünbach-Plan: an einem sonnigen Tag kein Kauf, an einem trüben Tag mit 15 ct mittags gegen 20 ct nachts rund 7 kWh Zukauf und abends voll, ohne Preisvorteil kein Kauf. Der Wechselrichter lädt dann per `forcible_charge_soc` mit der geplanten Leistung bis zum geplanten Ladestand („Netzladung x kW bis y %“, violett im Diagramm); jeder andere Befehl, Modus Aus und der Failsafe beenden das zuerst, der Heizstab bleibt währenddessen aus. Offen für den Feldtest: ob der Huawei dafür „Laden aus dem Netz“ eingeschaltet braucht.

### Behoben

- **Ein dunkler Horizont hat wieder einen Fahrplan.** Haralds Modell verlangt am Ende der 48 Stunden eine halb volle Batterie. Stand die Batterie darunter und brachte die Prognose zu wenig Sonne, gab es dafür keine Lösung, und mit erlaubtem Netzladen hätte das Modell nur dafür Strom gekauft. Der Endstand ist jetzt auf das begrenzt, was die PV allein erreicht. Pläne, die schon lösbar waren, bleiben gleich.

## [2.1.42] - 2026-10-11

### Behoben

- **„Monat“ und „Jahr“ in „Was deine PV bringt“ öffnen wieder etwas, auch am iPhone.** Seit 2.1.34 sprang ein Tipp auf die beiden Beträge ins Verlauf-Panel von Home Assistant. In der iPhone-App und im Safari kam dieser Sprung nie an, der Tipp blieb ohne Wirkung. Jetzt öffnet sich ein eigenes Fenster im Panel: beim Monat ein Balken pro Tag, beim Jahr einer pro Monat, mit der Summe darunter. Die Werte kommen aus der Langzeitstatistik des Sensors „Ersparnis durch PV heute“ und beginnen beim ersten vorhandenen Wert, wer erst im Februar eingerichtet hat, sieht also kein leeres Jänner-Feld. Die Statistik zählt nach Kalendertag, die Karte nach Bilanztag ab 04:00, deshalb kann die Summe im Fenster leicht vom Kartenwert abweichen; das Fenster sagt das dazu. Beitrag von andi-arbeit-agent (#2).

### Geändert

- **Heute, Monat und Jahr gleich groß.** „heute“ stand mit 26 px neben 17 px für Monat und Jahr und wirkte am Handy zu dominant. Alle drei Beträge stehen jetzt gleichrangig nebeneinander, 18 px am Handy und 22 px am Desktop.

## [2.1.41] - 2026-10-09

### Geändert

- **„Vormittags bevorzugt netzdienlich“ nur noch an Tagen mit echtem Überschuss.** Der Vormittagsbonus gilt an einem Tag nur noch, wenn die Sonne dort auch bei vorsichtiger Rechnung (Solcast-p10, sonst 60 % der Prognose) mindestens 1,2-mal so viel Überschuss bringt, wie in der Batterie Platz ist, bis zum Ladeziel. Heute zählt der gemessene Ladestand, an Folgetagen der Platz ab dem Mindest-Ladestand. Anlass war eine Anlage mit 34,5 kWh Batterie an 12,3 kWp am 09.10.: Der ganze Oktobertag reichte gerade, die Batterie zu füllen. Das Ladeziel verlangte deshalb schon am Vormittag Ladung, der Bonus wollte einspeisen, und das Ladelimit sprang zwischen 8:30 und 9:41 alle paar Minuten zwischen 0 und 2 kW. An sonnigen Tagen bleibt die Funktion, wie sie war; am Grünbach-Plan vom 05.10. gilt der Bonus bei voller Prognose weiter und fällt bei 80 % der Prognose weg.
- **Gemittelte Messwerte für den laufenden Slot.** Der Fahrplan wird weiter jede Minute gerechnet, nimmt PV und Hauslast für den laufenden Slot aber als Mittel der letzten 5 Minuten statt als Augenblickswert. Eine einzelne Wolke kippt den Plan dadurch nicht mehr; ein echter Anstieg ist nach zwei Minuten zur Hälfte im Plan angekommen und nach fünf Minuten ganz.

### Behoben

- **Sonne über der Prognose geht wieder in die Batterie.** Plante ein Slot Laden ohne Einspeisung, setzte die Steuerung das Ladelimit auf die geplante Ladeleistung. Was die Sonne darüber hinaus lieferte, ging ins Netz, denn Guard 1 hebt das Limit nur an der Einspeisegrenze an, und die erreicht ein Herbsttag nie. Solche Slots geben den Wechselrichter jetzt frei („Normalbetrieb (Plan lädt den ganzen Überschuss)“), und er lädt den ganzen Überschuss selbst. Das Ladelimit bleibt, wo der Plan einen Teil ins Netz oder in den Heizstab schicken will und wo ein maximaler Ladestand unter 100 % eingestellt ist.

## [2.1.40] - 2026-10-08

### Behoben

- **Nach Sonnenuntergang kein Herunterzählen des Ladelimits mehr.** Will der Fahrplan abends „nicht laden“, nachdem der Wechselrichter vorher freigegeben war, stand das Ladelimit noch auf dem Maximum. Guard 1 nahm es dann in halbierenden Schritten zurück, wie mittags, wenn ein zu schneller Sprung den ganzen PV-Überschuss auf einmal ins Netz schicken und eine Abregelung auslösen würde. Ohne Sonne schützt diese Vorsicht nichts: Auf einer Anlage liefen am 08.10. um 19:48 bei null PV fünf Schreibvorgänge in drei Minuten über das Aktivitätsprotokoll (6 → 3 → 1,5 → 0,75 → 0,25 → 0 kW). Liegt die gemessene PV-Leistung schon unter der Einspeisegrenze, kann auch ein Ladelimit von 0 keine Abregelung auslösen. Dann wird der Planwert jetzt in einem Schritt gesetzt.

## [2.1.39] - 2026-10-08

### Geändert

- **Das Ladeziel hält auch, wenn die Prognose zu gut war.** Bisher galt das Ladeziel nur am Ende der PV-Zeit, und ob es erreichbar ist, rechnete der Fahrplan mit der erwarteten Prognose. Davor durfte er beliebig einspeisen, solange die Prognose versprach, es mittags wieder hereinzuholen. Bei einem Mitglied (34,5 kWh Batterie, 12,3 kWp) sagte die Prognose am 07.10. 29 kWh voraus. Der Fahrplan speiste nachts 5,5 kWh aus der Batterie und vormittags 2,5 kWh PV ins Netz. Es kamen 21 kWh, und die Batterie stand abends bei 77 % statt 100 %, vor einem trüben Tag. Jetzt muss die Batterie vor dem Termin so viel halten, dass sie das Ziel auch dann erreicht, wenn nur die vorsichtige Prognose eintrifft (das untere Band von Solcast, sonst 60 % der Erwartung). Nachts und vormittags geht nur noch hinaus, was auch ein schwacher Tag sicher wieder hereinbringt. An klaren Tagen ändert sich wenig, an unsicheren wird deutlich weniger eingespeist. Nachgerechnet an einem nachgebauten Fall dieser Größe: Ist die Prognose 30 % zu hoch, sinkt die nächtliche Einspeisung von 9,6 auf 0,6 kWh, und die Batterie geht mit 63 % statt 36 % in den Tag. Zusätzlicher Netzbezug entsteht dabei keiner.

### Behoben

- **Die Reserve konnte im laufenden Slot Netzbezug erzwingen.** Die Schranke, die Reserve und Ladeziel auf das ohne Netzbezug Erreichbare begrenzt, rechnete mit dem Ladestand am Beginn eines Viertelstunden-Slots. Gefordert wird im Modell aber der Stand am Ende. Lag eine Forderung genau auf dem Stand am Beginn, durfte die Batterie in diesem Slot nichts abgeben, und das Haus bezog seine Last aus dem Netz. Die Schranke rechnet jetzt mit dem Stand am Ende des Slots.

## [2.1.38] - 2026-10-06

### Hinzugefügt

- **Der Prognosevergleich geht an die EEG-Statistik.** Ob die eigene PV-Prognose so gut ist wie Solcast, war bisher nur auf jeder Anlage einzeln zu sehen, in der Karte „Prognosevergleich“. Die Statistik kannte nur die Prognose der steuernden Quelle, und das nur als Tagessumme. Jetzt meldet die Anlage jeden abgeschlossenen Tag: die gemessene Erzeugung und was Solcast (oder Forecast.Solar) und die eigene Berechnung am Morgen für den Tag vorhergesagt haben – die eigene auch ohne Kalibrierung, damit sichtbar wird, was die Kalibrierung bringt. Gesendet werden Tagessummen und Halbstundenwerte, wie sie die Karte zeigt. Nach dem Update kommt einmalig das ganze Archiv nach, seit dem 27.09. also jeder aufgezeichnete Tag. Das betrifft nur Anlagen mit eingeschaltetem Prognosevergleich oder steuernder eigener Prognose, und nur mit eingeschalteter EEG-Statistik. Die Datenschutz-Liste im Panel und im README nennt die neuen Daten.

## [2.1.37] - 2026-10-05

### Hinzugefügt

- **Vormittags bevorzugt netzdienlich.** Bei gleichem Einspeisepreis über den Tag lud der Fahrplan die Batterie schon ab dem Morgen langsam und gleichmäßig. Langsames Laden kostet im Modell weniger Batterieverluste. Ein Mitglied wünschte sich das Bild, das es von seinem Fronius kannte: vormittags ins Netz, ab Mittag mit voller Leistung in den Speicher. Genau dann braucht das Netz die Einspeisung am wenigsten. In den Einstellungen (Tab „Anlage“, Expertenmodus) lässt sich das jetzt einschalten, mit einer Uhrzeit „bis“ (Vorgabe 11 Uhr). Der Fahrplan rechnet dann mit einem Bonus auf die Vormittags-Einspeisung (Vorgabe 5 ct/kWh). Ausgezahlt wird dieser Bonus nicht, die Bilanz bleibt beim echten Tarif. Den Bonus bekommt nur Sonnenstrom: In diesen Stunden entlädt die Batterie nicht ins Netz. Ohne diese Sperre hätte der Fahrplan den Speicher vormittags geleert, um den Bonus mitzunehmen. An 223 echten Plänen der Anlage nachgerechnet sank die Ladung vor 11 Uhr im Median von 5,1 auf 0 kWh. Am Ende der PV-Zeit war die Batterie gleich voll, zusätzlichen Netzbezug gab es keinen. Das Ladeziel sollte dafür eingeschaltet bleiben. Ohne Ladeziel ist die Batterie an einem Tag, an dem es mittags zuzieht, abends weniger voll. Vorgabe ist aus, so bleibt alles wie bisher.

## [2.1.36] - 2026-10-05

### Geändert

- **Einrichtungsanleitungen für Solcast und SolaX überarbeitet.** Ein Mitglied kam bei der Inbetriebnahme nicht weiter: Es fand nicht, wo der Solcast-API-Key eingetragen wird, und die SolaX-Einrichtung brach mit einer Fehlermeldung ab. Die Inbetriebnahme erklärt das Eintragen des Keys jetzt direkt in Schritt 4 mit allen Klicks (Einstellungen → Geräte & Dienste → „+ Integration hinzufügen“ → Solcast PV Forecast), statt nur auf eine andere Anleitung zu verweisen. Die SolaX-Anleitung sagt nun, welche Sticks sich überhaupt per Modbus TCP verbinden lassen (der ältere Pocket WiFi 2.0 nicht), wo man die IP-Adresse findet, wie man prüft, ob die Integration schon installiert ist, und was die typischen Fehlermeldungen bedeuten.
- **Der Assistent sagt „Eingerichtet“ statt „Installiert“.** Geprüft wird, ob die Integration in Home Assistant eingerichtet und verbunden ist, nicht nur, ob sie installiert ist. Eine installierte Solcast-Integration ohne API-Key stand deshalb als „Nicht installiert“ da, obwohl nur noch der Key fehlte. Die Meldungen beim Weiterklicken sagen jetzt auch, wo man die Integration einrichtet.
- **Das Ladeziel steht ab Werk auf 100 %.** Die Batterie soll damit zum Ende der PV-Zeit voll sein, soweit die Sonne es hergibt. Wer das nicht will, leert das Feld in den Einstellungen (Tab „Anlage“, Expertenmodus).

## [2.1.35] - 2026-10-04

### Hinzugefügt

- **Ladeziel am Abend.** In den Einstellungen (Tab „Anlage“, Expertenmodus) lässt sich ein Ladestand festlegen, den die Batterie zum Ende der PV-Zeit erreichen soll. Wann sie tagsüber lädt, entscheidet der Fahrplan weiter selbst. Das Ziel holt nie Strom aus dem Netz – an trüben Tagen wird daraus, was die PV schafft. Leer heißt aus, so bleibt alles wie bisher.

## [2.1.34] - 2026-10-03

### Geändert

- **Monat und Jahr zeigen ihren ganzen Verlauf.** In der Karte „Was deine PV bringt“ öffnete ein Klick auf „diesen Monat“ oder „dieses Jahr“ bisher den Standarddialog von Home Assistant, und der zeigt immer nur die letzten 24 Stunden – man sah den heutigen Anstieg, nicht den Monat. Jetzt führt der Klick in den Verlauf ab dem Monats- bzw. Jahresersten um 04:00, dem Beginn des Bilanztags. „heute“ öffnet weiter den gewohnten Dialog. Angeregt von Daniel Mitgutsch, beigetragen als erster Pull Request von außen.

## [2.1.33] - 2026-10-03

### Geändert

- **Die Spitzenkappung ist vorerst ausgeblendet.** Der Reiter „Spitzenkappung“ erscheint in den Einstellungen nicht mehr, auch nicht im Expertenmodus. Die Funktion war als Beta gekennzeichnet und kommt zurück, wenn sie fertig erprobt ist. Wer zuletzt auf diesem Reiter stand, landet bei „Tarife“.

## [2.1.32] - 2026-10-03

### Hinzugefügt

- **Die Tarife auf einen Blick.** In der Kopfzeile der Karte „Was deine PV bringt“ steht jetzt ein €-Symbol. Beim Darüberfahren (am Handy beim Antippen) zeigt es die Sätze, mit denen die Karte rechnet: beim Strombezug Arbeitspreis, Netzgebühr samt Netzbereich und den Bezugspreis gesamt, mit verbilligtem Netzentgelt auch die Sätze für Sommer mittags und Winter nachts; bei der Einspeisung die Standardvergütung aus der gewählten Quelle mit ihrem aktuellen Wert und die Energiegemeinschaft mit Anteil, Preis und gegebenenfalls Abnahmequote. Die Zeilen stammen aus derselben Rechnung wie die Zusammenfassung des Assistenten.

### Behoben

- **Geänderte Einstellungen wirken sofort.** Nach dem Speichern holt die Integration die Fremddaten (Gemeinschaftsbedarf, Tarife) gleich neu und rechnet den Fahrplan neu. Bisher blieb das bis zum nächsten 30-Minuten-Takt liegen: Ansfelden wechselte von der festen Abnahmequote auf die PeakShare-Prognose, und der Plan rechnete weiter mit einem Bedarf der Gemeinschaft, der seit dem 11.09. im Zwischenspeicher lag.

## [2.1.31] - 2026-09-29

### Behoben

- **Ein Update meldet keine Störungen mehr, die keine sind.** In den ersten Minuten nach dem Start liefern die Quell-Integrationen noch nichts: Bei Huawei scheiterte der erste Planlauf mit „Batterie-Ladestand oder -Kapazität unbekannt“, bei SolaX die Freigabe beim Start. Zwischen dem 27. und 29.09. waren das bei Traun alle 18 Solver-Meldungen, bei Weismann, Marter und Häusler ebenso — die Zeitpunkte fielen auf die Minute mit den Updates zusammen. Planlauf- und Schreibfehler werden jetzt in den ersten fünf Minuten nach dem Start weder gemeldet noch gezählt; besteht der Fehler danach noch, meldet er sich sofort.
- **Ein Neustart kostet keine Momentaufnahmen mehr.** Die Warteschlange der Snapshots wird nur stündlich gesendet und lag bisher nur im Speicher; nach dem Update auf 2.1.30 fehlte fast der ganzen Flotte der Snapshot von 13:03. Sie liegt jetzt zusätzlich auf der Platte und geht nach dem Neustart mit dem nächsten Versand hinaus.

## [2.1.30] - 2026-09-29

### Hinzugefügt

- **Die EEG-Statistik meldet die Bezugsspitze.** Jeder Bilanztag trägt jetzt die höchste Viertelstunde Netzbezug mit Uhrzeit. Die Energiebilanz zählt den Bezug je Viertelstunde im Raster des Netzbetreibers, die Spitze ist dessen Energie geteilt durch 0,25 h; Einspeisung verrechnet sich nicht. Das ist die Grundlage des Leistungspreises ab 2027. Im Backend-Dashboard steht sie als Kachel: bei einer Anlage deren Spitze im Zeitraum mit Zeitpunkt, über die Flotte die Summe der Einzelspitzen und die höchste einzelne. Tage, die vor diesem Stand archiviert wurden, haben keine Viertelstunden mehr — für sie gibt es keine Spitze, nachgeliefert wird sie nicht.

## [2.1.29] - 2026-09-29

### Hinzugefügt

- **Die EEG-Statistik meldet die Zahlen der Einspeise-Karte.** Bisher kannte das Backend von der Einspeisung nur die Tagessumme aus dem Recorder. Jetzt geht jeder abgeschlossene Bilanztag (04:00–04:00) an den neuen Endpunkt `/v1/balance`:
  - eingespeist, davon aus der Batterie, davon an die Gemeinschaft
  - PV, Netzbezug, Haus- und Heizstabverbrauch, Eigenverbrauch
  - Anteil im Modus Ein, ob die Batterie wie im Standardbetrieb lief und ob der Gemeinschaftsanteil aus der Abnahmequote stammt
  - dieselben Mengen im simulierten Standardbetrieb

  **Geldbeträge gehen nicht hinaus.** Nach dem Update schickt die Anlage einmal ihr ganzes Archiv nach, bis zu 400 Tage. Danach meldet sie jeden Morgen den neuen Tag. Einen Tag, dessen Versand ausfiel, holt sie beim nächsten stündlichen Durchlauf nach. Das Backend-Dashboard zeigt daraus dieselbe Einspeise-Ansicht über alle Anlagen summiert. Die Datenschutztexte in Panel, README und Inbetriebnahme nennen die neue Kategorie.

- **Der Assistent schaltet die Steuerung beim Fertigstellen ein.** Bisher stand der Optimizer nach dem Assistenten auf „Aus“ und rechnete nur, während die Inbetriebnahme versprach, er steuere nun den Speicher; die Zusammenfassung zeigte dazu „Steuerung: Aktiv“. Jetzt steht dort der Haken „Steuerung nach dem Fertigstellen einschalten“, vorausgewählt. Er stellt den Modus auf „Ein“, sobald die Integration nach dem Speichern neu geladen ist. Ohne Haken bleibt es bei „Aus“, und die Zusammenfassung sagt, was das heißt.

### Geändert

- **Die Inbetriebnahme folgt dem Begleitschreiben.** Sie führt über die Fernzugangs-Adresse vom Blatt statt über `homeassistant.local` (das bleibt der Weg, wenn die Adresse nicht geht). Neu sind die Hinweise, wie man den Fernzugang abschaltet und was die EEG-Statistik sendet und wo sie abzuschalten ist. Das war bei neuen Installationen schon immer aktiv, stand dort aber nicht.
- **Die Anleitungen für Fronius, Kostal und SMA erklären den Schritt „Wechselrichter“ im Assistenten**: Die Core-Integration ist Pflicht, auch wenn gesteuert per Modbus wird, die Modbus-IP ist Pflicht und wird bei „Weiter“ geprüft, und Fronius und SMA brauchen vier Richtungssensoren. Installationsanleitung und README behaupteten bisher, diese drei bräuchten keine Integration.
- **Die Dokumentation ist auf dem Stand von 2.1.28**:
  - Das Dashboard beschreibt die Einspeise-Karte, die Reihenfolge der Karten und die Startfreigabe.
  - Die README-Dateien nennen Einspeise-Karte, Bezugsspitze und Prognosevergleich.
  - Wallbox: Stellbereich und Abbruch bei falscher Richtung.
  - Die Gerätereserve bei Fronius und Sigenergy ist beschrieben.
  - Die Pflichtfelder beim Speichern der Einstellungen sind vollständig aufgeführt.
  - Heizstab: Sicherung bei hängender Regelung sowie Vorgaben und Grenzen der Felder.
  - HACS 2.x ohne Reiter „Integrationen“; Home Assistant Supervised fällt weg.
  - Forecast.Solar: API-Key in den Optionen, kürzerer Horizont.
  - Datenschutztext in Panel und README einheitlich.
  - Im Panel sind der Willkommenstext (eigene Berechnung als PV-Quelle) und der Hilfetext zum Maximum-Ladestand korrigiert: den Modus „Test“ gibt es nicht mehr.
- **Alle sechs Wechselrichter sind freigegeben.** Der Feldtest von Fronius, Kostal, Sigenergy, SMA und SolaX ist abgeschlossen. Der Stand der Unterstützung führt alle sechs als „freigegeben“, und „Feldtest“ bleibt nur die Einstiegsstufe für einen neu hinzukommenden Treiber. Was je Gerät zu beachten ist, steht weiter dort.

### Behoben

- **Sachliche Fehler in der Dokumentation:**
  - **Sigenergy:** Das Laden wird nicht über „Command Charging“ begrenzt — das wurde entfernt, weil es aus dem Netz lud —, sondern im Modus „Maximum Self Consumption“ mit dem Ladelimit. Das wirkt laut Anwenderberichten erst ab Firmware SPC113.
  - **Heizstab:** Beim Zurückregeln unter der Einspeisegrenze gibt er je Lauf die halbe Lücke frei, nicht die ganze.
  - **Steuerung:** Ein Lauf kann mehrere Schreibvorgänge brauchen, nicht nur einen. Neu beschrieben sind der Wartelauf nach dem Anheben des Ladelimits und die Wirkungskontrolle am Netzzähler bei SMA.
  - **Richtige Namen aus Integrationen und Geräte-Webinterfaces:**
    - Huawei: die Option „Enable battery control“ und der Ladestand-Sensor `batterien_batterieladung`
    - Solcast: „verbleibende Leistung heute“
    - SMA: „Geräteparameter“
    - SolaX: der zweite PV-Sensor nur im Expertenmodus, die Trigger-Namen mit Modus-Suffix
    - Huawei-Akkukapazität: „Rated capacity“
    - Eigene Prognose: das Feld „Leistung (kWp)“
  - **Kleinere Korrekturen:**
    - Der Willkommensschritt des Assistenten prüft keine Integrationen.
    - Fronius: „Connection refused“ und abgelehnte Steuerbefehle haben verschiedene Ursachen.
    - Die Fernzugang-Beispiele nennen eine zufällige Kennung.

## [2.1.28] - 2026-09-29

### Geändert

- **„Gesamt“ in der Einspeise-Karte zeigt einen Balken je Jahr.** Bisher liefen dort bis zu zwei Jahre lang die Monate, wie beim Zeitraum „Jahr“. Die Monate zeigt aber schon „Jahr“, „Gesamt“ stellt jetzt die Jahre nebeneinander. Ein Jahr ohne Aufzeichnung steht als leerer Balken da.

## [2.1.27] - 2026-09-29

### Hinzugefügt

- **Die Einspeise-Karte hat einen Zeitraum „Gesamt“.** Neben Heute, Monat und Jahr zeigt er alles, was die Bilanz seit ihrem Start aufgezeichnet hat. Das Chart läuft je Monat, lückenlos vom ersten bis zum letzten, und über mehr als zwei Jahre je Jahr. Die Bilanz hält 400 Tage einzeln, davor nur Monatssummen. „Gesamt“ nimmt beides, ohne einen Monat doppelt zu zählen. Der Vergleich mit dem Standardbetrieb läuft weiterhin nur über einzelne Tage.

### Entfernt

- **Die Batterie-Zyklen sind wieder aus der Einspeise-Karte verschwunden**, samt der Entlade-Mengen, die die Bilanz dafür je Tag mitschrieb. Die Karte hat damit sechs Kacheln, am Desktop in zwei Reihen zu drei.

### Geändert

- **Der Hinweis zu „aus der Batterie“ ist kürzer.** Er lautet nur noch „Einspeisung in Viertelstunden ohne PV-Leistung“.

## [2.1.26] - 2026-09-29

### Hinzugefügt

- **Karte „Einspeisung“ im Dashboard: was ins Netz ging, woher, und wer es genommen hat.** Unter „Was deine PV bringt“ stehen für Heute, Monat oder Jahr (umschaltbar, gemerkt) sieben Kennzahlen: eingespeist, davon aus der Batterie, Anteil, den die Gemeinschaft aufgenommen hat, Erlös je kWh, Batterie-Zyklen, Autarkie und Eigenverbrauch. Wo es sinnvoll ist, steht der simulierte Standardbetrieb klein darunter. Das Chart zeigt die Einspeisung als gestapelte Balken (an die Gemeinschaft / zum Basistarif, der Batterie-Anteil schraffiert). Heute läuft es je Viertelstunde, mit dem Bedarf der Gemeinschaft als Hintergrund, im Monat je Tag, im Jahr je Monat. Ein Tipp oder Klick auf einen Balken zeigt seine Werte, auch am Handy. „Aus der Batterie“ ist die Einspeisung in Viertelstunden ohne PV-Leistung (unter 50 W), gleich, ob die Optimierung dabei entladen hat. Der Sensor „Entladung ins Netz“ zählt weiterhin nur die gesteuerte Entladung und bleibt unverändert. Alles kommt aus der Tagesbilanz, die schon aufgezeichnet wird. Neu gespeichert werden je Tag nur Hausverbrauch, Entladung, Batterie-Einspeisung und dieselben Mengen der Standardbetrieb-Simulation, die bisher nach der Geldrechnung verworfen wurden. Tage vor diesem Stand haben diese Felder nicht: Der Batterie-Anteil und der Vergleich beginnen mit dieser Version, und die Karte sagt, über wie viele Tage verglichen wird. Quoten werden aus Summen gebildet, nicht aus Tagesmitteln, und der Vergleich läuft auf beiden Seiten nur über Tage mit Referenz.

## [2.1.25] - 2026-09-28

### Geändert

- **Die eigene PV-Prognose trägt das Logo des Vereins Energiewende Ansfelden und ist als Beta gekennzeichnet.** In der Quellenwahl des Assistenten und in den Einstellungen (Tab „Prognose“) steht statt des Rechner-Symbols das Vereinslogo, am Titel „Eigene Berechnung“ ein Kennzeichen „BETA“ — die Berechnung ist neu, ihre Kalibrierung lernt noch.

## [2.1.24] - 2026-09-28

Eine Runde Sicherheit und Robustheit: Drei unabhängige Prüfungen haben den Code auf Schwachstellen, Fehler und veraltete Doku durchgesehen, vier Umsetzungen haben die Befunde behoben, und eine Gegenlesung sowie das Nachrechnen aller 2100 archivierten Fahrpläne aus Grünbach und Traun haben sie geprüft. Mit den echten Eingaben rechnet die neue Version exakt denselben Fahrplan wie die alte.

### Behoben

- **Das Panel setzt fremde Texte nicht mehr ungeprüft ein.** Namen von Energiegemeinschaften aus PeakShare, Namen und Zustände beliebiger Entitäten in der Sensorauswahl, Antworten der Modbus-Geräte beim Verbindungstest und Fehlermeldungen landeten als HTML im Panel. Ein präparierter Name hätte dort Code ausführen können, in der Sitzung eines Admins. Alle 25 Stellen escapen jetzt; der Link zur Verordnung lässt nur http und https zu.
- **Huawei stoppt eine Zwangsentladung auch, wenn das Zurücksetzen des Ladelimits scheitert.** Beide Befehle standen im selben Block: Lehnte das Gerät das Ladelimit ab, wurde der Stopp nie gesendet — bei Not-Aus, Failsafe, Modus Aus und beim Entladen der Integration. Jetzt kommt der Stopp zuerst und für sich.
- **Der Heizstab heizt nicht mehr ungeregelt weiter, wenn die Regelung hängt.** Der Ohmpilot bekam alle 20 Sekunden den letzten Sollwert, egal wie alt er war. Ist die letzte Vorgabe älter als 90 Sekunden oder wirft der Regelschritt, geht er auf 0.
- **Die Steuerung läuft nicht mehr doppelt.** Timer, Pause und Einstellungsänderung konnten den Steuerungslauf gleichzeitig starten; jetzt schützt ihn eine Sperre. Beim Entladen der Integration und beim Herunterfahren von Home Assistant wird zuerst stillgelegt und ein eigener Eingriff freigegeben, damit kein Befehl im Gerät stehen bleibt. Nach einem Neustart gibt der erste Lauf einmal frei, damit keine Zwangsentladung aus der vorigen Sitzung unbeaufsichtigt weiterläuft.
- **„Telemetrie deaktivieren“ stoppt jetzt alles.** Störungsmeldungen gingen nach dem Abschalten weiter, bis Home Assistant neu startete. Die Einwilligung wird jetzt in jedem Sendepfad geprüft, beim Abschalten wird der Puffer geleert. Störungsmeldungen enthalten keine Entitäts-ID mehr. Standardmäßig bleibt die Telemetrie eingeschaltet.
- **Unplausible Tarife werden verworfen statt gespeichert.** Ein Tabellen- oder Kommafehler bei OeMAG, aWATTar SUNNY, Energie AG, der Börse oder den Netzentgelten konnte den Fahrplan tagelang mit einem falschen Preis steuern. Jede Quelle hat jetzt einen Wertebereich (Monatstarife −5 bis 60 ct, Börse −0,50 bis 5 €/kWh, Netzentgelt 0,5 bis 40 ct); was außerhalb liegt, wird nicht übernommen, der letzte gültige Wert bleibt. Werte wie „NaN“ oder „unendlich“ werden überall abgewiesen, und der Fahrplan rechnet mit ihnen nicht mehr still einen falschen Plan, sondern meldet den Fehler.
- **Der Einspeisepreis liegt für jede Quelle unter dem Bezugspreis, je Viertelstunde.** Die Pflicht-Grenze galt bisher nicht für Monatstarife und echte Börsenpreise und rechnete mit dem Tagesbezugspreis statt mit dem Sommer-Niedertarif. Ohne sie „kauft“ das Modell Strom und verkauft ihn im selben Slot teurer. Die Gewinnrechnung bewertet weiter mit dem echten Preis.
- **Ein hängender Netzzähler gilt nicht mehr als Messung.** Bricht die Verbindung ab, bleibt der letzte Wert stehen, ohne als „nicht verfügbar“ zu gelten — ein eingefrorenes „Einspeisung am Limit“ trieb Heizstab und Ladelimit hoch. Hat der Netzzähler seit fünf Minuten nichts geschrieben, zählt er als fehlend.
- **Die Tagesbilanz friert das Pufferbudget des Heizstabs je Tag ein.** Der Vergleich mit dem Standardbetrieb erlaubte ihm so viel Wärme, wie beim Tageswechsel um 04:00 im ausgekühlten Puffer Platz war.
- **Die Kalibrierung der PV-Prognose erkennt Abregelung zuverlässiger.** Sie prüfte das Halbstundenmittel der Einspeisung; klebte die Einspeisung nur eine Viertelstunde an der Grenze, lernte sie einen zu kleinen Faktor. Jetzt zählt das Maximum, bei Nulleinspeisung auch eine Batterie an ihrer Ladeleistung. Am Rand der gelernten Sonnenstände läuft der Faktor stetig auf 1.
- **Weitere Absicherungen:** Die Wallbox-Leistung im Handtest ist nach oben begrenzt, und der Test bricht ab, wenn das Fahrzeug in die Gegenrichtung arbeitet. Fronius verwirft eine unplausible Nennladeleistung. Für Nicht-Admins liefert die Konfiguration keine Geräteadressen mehr, und sie können Abrufe bei fremden Diensten nicht in Schleife auslösen. Antworten externer Dienste sind auf 5 MB begrenzt.

### Hinzugefügt

- **Das Fahrplan-Archiv enthält alles, um einen Plan exakt nachzurechnen:** den unteren Prognosepfad, den Basistarif vor dem Deckel, Tarife und Bedarf der Gemeinschaften und den Zustand des Heizstabs samt seinen Einstellungen (ohne Adresse).

### Geändert

- **Die Netzkosten im ⓘ der Bezugsspitze stehen je Monat,** nicht mehr je Jahr: 3,38 € je kW bis 10 kW und 6,76 € darüber im Endausbau, zum Start 2027 rund 1,90 € (je Netzbereich 1,50 bis 2,60 €), inklusive USt.

### Entfernt

- **Die Karten „Einspeise-Statistik“ und „Gesetzte Steuerwerte“** sind weg, auch aus dem Expertenmodus. Der Sensor „Entladung ins Netz“ läuft weiter.

## [2.1.23] - 2026-09-28

### Behoben

- **Der Hausverbrauch aus der Vergangenheit war 1000-fach zu klein.** Beim Start baut die Integration die Stundenwerte des Hausverbrauchs aus den Statistiken von PV, Batterie und Netz nach. Speichert ein Wechselrichter diese Statistiken in W und zeigt sie in kW an (Huawei), liefert Home Assistant sie bereits in kW aus — der Nachbau teilte trotzdem noch einmal durch 1000. In Traun standen so 0,005 kW in der Statistik, wo das Haus 4,7 kW aus dem Netz bezog; das Verbrauchsprofil lernte 0,02 kWh am Tag. Der Fahrplan rechnete dadurch mit einem Haus ohne Verbrauch und verkaufte abends die Batterie, und der Standardbetrieb in der Karte „Optimierungsgewinn“ blieb flach auf einem Ladestand, weil er ohne Verbrauch nie entladen konnte. Die Statistik wird jetzt ausdrücklich in kW angefordert; der nächste Start schreibt die Stundenwerte des Rückblicks einmal neu, danach lernt das Profil wieder den echten Verbrauch. Der Fehler kam mit 2.1.17.

### Hinzugefügt

- **Das ⓘ neben der Bezugsspitze zeigt, was sie an Netzkosten bedeutet.** Leistungspreis je Monat inklusive Umsatzsteuer: höchstens mit den Sätzen im Endausbau (33,82 €/kW im Jahr bis 10 kW, 67,64 €/kW darüber), zum Start 2027 mit rund 19 €/kW im Jahr, jeweils mit mindestens 2 kW. Eine Spitze von 5 kW kostet danach höchstens 16,91 € im Monat, zum Start etwa 9,50 €. Das sind Richtwerte der E-Control vom Juli 2026; die Tarife je Netzbereich folgen mit der Tarifverordnung Ende 2026.

### Entfernt

- **Die Karte „Energiebedarf“ ist weg.** Bedarf und Überschuss der Gemeinschaften stehen als Kurve im Optimierungsplan; die eigene Karte zeigte dasselbe noch einmal.

## [2.1.22] - 2026-09-28

### Behoben

- **Der Optimierungsgewinn rechnet dem Standardbetrieb keine Wärme mehr gut, die der Puffer nicht aufnehmen kann.** Die Referenz „ohne“ gab dem Heizstab alles, was sie sonst abregeln müsste, ohne auf die Maximaltemperatur zu achten. In Grünbach stand der Puffer am 28.09. bei 68,5 von 75 °C, also 8,3 kWh Platz; die Referenz rechnete für den Folgetag 18,5 kWh Wärme. Der Vorteil der Optimierung stand dadurch bei −0,23 €, fast ausschließlich wegen der Wärme. Jetzt gilt für die Referenz dieselbe Schranke wie für den Fahrplan, das Pufferbudget je Kalendertag. Auch die Sensoren „Ersparnis durch Optimierung“ begrenzen die Referenz auf die gemessene Wärme des Tages plus den Platz, der im Puffer noch frei ist.
- **Der Optimierungsgewinn wird bis Mitternacht gezählt.** Bisher endete das Fenster genau 24 Stunden nach dem Planlauf, etwa morgen um 11:45. Wer am nächsten Tag früher heizte, bekam die Wärme ins Fenster, wer später heizte, nicht: Der Fahrplan leert die Batterie nachts, lädt sie morgens und heizt erst am Nachmittag, der Standardbetrieb mit voller Batterie heizt schon am Vormittag. Jetzt zählen mindestens 24 Stunden und dann bis zur nächsten Mitternacht, mittags also rund 36 Stunden. So liegt jeder Tag mit seinem Pufferbudget auf beiden Seiten ganz im Fenster.

## [2.1.21] - 2026-09-28

### Geändert

- **Die eigene PV-Prognose rechnet mit drei Wettermodellen statt einem.** Bisher kam die Einstrahlung allein aus ICON vom Deutschen Wetterdienst. In Traun (Linzer Becken) hat ICON am 27.09. Hochnebel vorhergesagt, der nie kam, und am 28.09. bei wolkenlosem Himmel Dunst angenommen. Die Prognose lag morgens 40 % unter der Messung, mittags noch 15 %; die Kurve wirkte dadurch verschoben. ECMWF und Météo-France lagen am selben Morgen deutlich näher. Jetzt zählt der Mittelwert aus ICON, ECMWF und Météo-France. Fällt ein Modell aus oder endet sein Vorhersagezeitraum (Météo-France nach gut vier Tagen), mitteln die übrigen weiter.
- **Der Prognosevergleich hält gut ein Jahr fest statt 30 Tage.** Abgeschlossene Tage stehen in einem eigenen Speicher, der nur einmal am Tag geschrieben wird. Abweichung, Fehler und der empirische p10 rechnen weiter über die letzten 30 Tage, sonst mischten sich Sommer und Winter. Aufgezeichnet wird jetzt auch, wenn die eigene Prognose steuert und der Vergleich ausgeschaltet ist.

### Hinzugefügt

- **Die eigene PV-Prognose kalibriert sich an der Messung.** Sie merkt sich je Sonnenstand einen Korrekturfaktor, also was Verschattung, Horizont oder Dunst am Standort ausmachen. Ein Baum im Südosten verschattet immer dieselbe Himmelsgegend, egal zu welcher Uhrzeit die Sonne dort steht. Gelernt wird aus den Tagen des Prognosevergleichs, vorsichtig: wenige Daten verschieben den Faktor nur ein Stück, er bleibt zwischen 0,6 und 1,5, und Sonnenstände, die noch nie gemessen wurden, bleiben unverändert. Zeiten mit Abregelung (Einspeisegrenze, AC-Grenze) und Tage mit ganz anderem Wetter zählen nicht. Nach dem heutigen Vormittag in Traun hebt sie den Morgen um 7 bis 10 % an; Mittag und Nachmittag bleiben, bis sie dort gemessen hat. Ändern sich Flächen, Verluste, AC-Grenze oder Wettermodelle, beginnt sie von vorn. Wie weit sie ist, zeigt die Karte „Prognosevergleich“.

## [2.1.20] - 2026-09-28

### Behoben

- **Die Einstellungen nutzen die ganze Breite.** Sie waren auf 600 px begrenzt, das Dashboard daneben auf 900. Die Flächentabelle der eigenen PV-Prognose brach dadurch in zwei Zeilen um, „Grenze“ und der Entfernen-Knopf rutschten nach unten, obwohl rechts und links Platz war. Jetzt steht eine Fläche in einer Zeile. Auf schmalen Bildschirmen bricht die Tabelle nach ihrer eigenen Breite um, in drei und dann zwei Spalten; das gilt auch im Assistenten.
- **Im Tab „Verbraucher“ stand der Einleitungssatz zum Heizstab doppelt.** Er steht jetzt nur noch im Schalter.

### Geändert

- **Kurze Felder bei Heizstab und Wallbox stehen nebeneinander.** Adresse und Port, Maximal- und Mindesttemperatur, Puffervolumen und Wärmewert, Unit-ID und Ladepunkt teilen sich je eine Zeile, statt einzeln die volle Breite zu belegen.

## [2.1.19] - 2026-09-28

### Geändert

- **Die Prognosequelle wählt man in den Einstellungen wie im Assistenten.** Statt einer Auswahlliste stehen im Tab „Prognose“ die drei Karten Solcast, Forecast.Solar und Eigene Berechnung, kompakt in einer Reihe, mit Logo und dem Hinweis, ob die Integration installiert ist. Ein Klick auf die schon gewählte Karte ändert nichts; nur ein echter Wechsel belegt die Sensoren neu.
- **Die Prognose-Sensoren sind zugeklappt.** Eine Zeile zeigt, welche Sensoren zugeordnet sind, ein Klick öffnet die Felder. Fehlt ein Pflichtsensor, ist der Bereich von selbst offen.

## [2.1.18] - 2026-09-28

### Geändert

- **Die PV-Prognose hat in den Einstellungen einen eigenen Tab.** Bisher stand sie im Tab „Anlage“ zwischen Einspeisegrenze und Batterie, wo man sie kaum vermutete. Der Tab „Prognose“ entspricht dem Assistentenschritt: die steuernde Quelle mit ihren Sensoren, der Prognosevergleich und die Flächen der eigenen Berechnung samt „Prognose berechnen“. Bei Solcast lassen sich im Expertenmodus jetzt auch die Sensoren für heute gesamt und Tag 3 bis 7 ändern, das ging bisher nur im Assistenten.
- **Heizstab und Wallbox stehen gemeinsam im Tab „Verbraucher“.** Der Heizstab hatte einen eigenen Tab, die Wallbox eine Karte im Tab „Anlage“. Beide sind Zubehör und keine Voraussetzung für den Fahrplan; der Tab erscheint wie bisher nur im Expertenmodus.

### Behoben

- **Die Einstellungen merken sich den zuletzt offenen Tab.** Nach einem Neuladen sprang das Panel vom Heizstab-Tab zurück auf „Tarife“, weil die Merkliste ihn nicht kannte.

## [2.1.17] - 2026-09-27

### Behoben

- **Der Hausverbrauch-Backfill rechnete Watt als Kilowatt, wenn ein Sensor beim Start noch keinen Zustand hatte.** Die Einheit kam aus dem Live-Zustand; fehlte der, galt kW. In Ansfelden ist der zweite Kostal beim HA-Start noch nicht geladen, seine Watt wurden zu Kilowatt. Mittags verwarf der 50-kW-Filter das, in der Dämmerung aber nicht: 10–45 W PV wurden zu 10–45 kW Hausverbrauch. Zwischen 29.08. und 22.09. standen so 45 Stunden mit 13 bis 46 kW in der Statistik, gemessen waren 0,6 bis 5,5 kW. Das Profil lernte daraus 6,8 kW um 6 Uhr und 8,5 kW um 19 Uhr, der Plan sah jeden Tag zweimal 8 bis 10 kW Netzbezug vor und nahm an, die Batterie werde nachts ohnehin leer. Die Einheit kommt jetzt aus den Metadaten der Statistik, in der sie gespeichert ist; fehlt beides, bricht der Backfill ab und versucht es beim nächsten Start wieder. Der erste Start nach dem Update schreibt das Rückblickfenster einmal neu und entfernt die falschen Stunden.

## [2.1.16] - 2026-09-27

### Hinzugefügt

- **Fünf neue Anleitungen, direkt im Panel.** „Tarife & Gemeinschaft" erklärt jede Quelle der Standardvergütung, Arbeitspreis und Netzbereich, SNAP und WiNAP, die Nachtfenster und die Energiegemeinschaft mit PeakShare oder fester Abnahmequote samt Gewichtung. „Anlage & Batterie" erklärt Gerätedaten, Batterie-Leistungsgrenze, Mindest- und Maximum-Ladestand, wie die Reserve des Wechselrichters den Mindest-Ladestand anhebt, und den Sicherheitspuffer mit dem Grund, warum er auf 0 steht. „Dashboard & Bedienung" beschreibt Statuskarte, Modus und Pause samt den Diensten für Automationen, „Was deine PV bringt" mit der Regel, dass die beiden Ersparnis-Werte nie addiert werden dürfen, die Bezugsspitze und was bei Failsafe oder Not-Aus zu tun ist. „Einstellungen & Expertenmodus" zeigt, was nur im Expertenmodus erscheint, was beim Speichern neu lädt und wer was darf. Dazu die Wallbox Ambibox mit dem manuellen Test und seinen Sicherungen. Die Knöpfe sitzen dort, wo die Frage entsteht: in den Schritten „Anlage & Batterie" und „Tarife & Gemeinschaft", unter den Tabs der Einstellungen, in der Wallbox-Karte und ganz unten im Dashboard.

### Behoben

- **Die Tarif-Vorschau zeigte bei der ersten Gemeinschaft einen Aufschlag, den der Fahrplan nicht kannte.** Fehlte die Gewichtung in der Konfiguration, rechnete die Vorschau mit 1 ct, der Fahrplan mit 0. Jetzt rechnen beide mit 0.
- **Die Nachtfenster lassen nur volle Stunden zu.** Die Zeitfelder nahmen Minuten an, der Fahrplan liest aber nur die Stunde — 21:30 galt als 21:00.
- **Der Hilfetext der PV-Spitzenleistung sagt, wofür der Wert dient.** Er ist Ersatz, falls die AC-Grenzleistung fehlt, und Obergrenze für die Plausibilitätsprüfung in der EEG-Statistik, nicht eine Prüfung der Prognose.

## [2.1.15] - 2026-09-27

### Behoben

- **Die Beschreibung der EEG-Statistik war unvollständig.** README und die Datenschutz-Details im Panel nannten nur Anlagenprofil und Störungsmeldungen und sagten ausdrücklich, Momentaufnahmen und Tagesbilanz gebe es nicht mehr. Beide werden aber gesendet: alle 30 Minuten Ladestand, PV-, Haus-, Netz- und Batterieleistung, Modus und was die Steuerung gerade tut, einmal täglich die Bilanz des Vortags mit Prognose gegen Messung. Beides steht jetzt dort, wo man es nachliest.
- **Die Anleitungen sprechen von allen sechs Wechselrichtern.** Installationsanleitung, Inbetriebnahme, Steuerung und die Anleitung zur Einspeisegrenze schrieben noch „nur Huawei“, die Inbetriebnahme zählte vier Geräte auf. Gesteuert werden alle sechs. Huawei ist freigegeben, die übrigen fünf sind im Feldtest; diese eine Einteilung gilt jetzt überall, und nur noch eine Seite führt die Liste.
- **Die Schritte des Assistenten stimmen.** Drei Seiten beschrieben einen Verbindungstest und einen eigenen Schritt „Einspeisegrenze“, die es beide nicht mehr gibt, die Inbetriebnahme dazu in falscher Reihenfolge. Die sieben tatsächlichen Schritte stehen jetzt einmal in der Installationsanleitung, mit dem, was jeder abfragt.
- **Die Inbetriebnahme nennt die eigene PV-Prognose.** Für vorbereitete Geräte ist sie der Weg ohne Konto. Das Verbrauchsprofil ist dort richtig beschrieben: zwei Gruppen, Werktag und Wochenende/Feiertag, nicht sieben Wochentage.
- **Die Steuerung ist vollständig beschrieben.** Wirkungskontrolle, Schreibbremse, Pause, die Ausnahme bei SMA und der Heizstab-Schritt fehlten; die Rücknahme des Ladelimits halbiert den Abstand je Lauf, statt in festen 0,5-kW-Schritten zu gehen.
- **Kleinere Korrekturen in den Anleitungen.** AC-Grenzleistung und PV-Spitzenleistung sind Pflichtfelder, nicht optional. Der Heizstab-Tab erscheint nur im Expertenmodus. Bei Kostal kann die Batterie nach einer Entladung bis zu 15 Minuten stehen, bis der Wechselrichter in seine Automatik zurückfällt; das steht jetzt im Guide.

### Geändert

- **Version 1 zeigt auf Version 2.** Das Repository der 1.x trägt auf jeder Seite einen Hinweis mit Link auf dieselbe Seite hier und wird archiviert. Die Kurzadresse `ew-ansfelden.cc/anleitung` auf dem Begleitschreiben führt jetzt auf die Inbetriebnahme dieser Version; bereits gedruckte Blätter bleiben gültig.

## [2.1.14] - 2026-09-27

### Geändert

- **Der Prognosevergleich sagt oben, welche Prognose genauer war.** Ein farbiger Kasten ganz oben in der Karte nennt die genauere Quelle und wie weit beide im Mittel danebenlagen, gemessen am tatsächlichen Tagesertrag. Dazu steht, an wie vielen Tagen welche näher lag. Ab drei vollständigen Tagen gibt es ein vorläufiges Urteil, ab 14 ein festes. Liegen beide weniger als einen Prozentpunkt auseinander, heißt es „Gleichauf".
- **Der Vergleich rechnet gleich nach dem Start.** Bisher kam der erste Lauf erst nach 30 Minuten, und die Karte zeigte nach jedem Update eine halbe Stunde lang „Noch keine Aufzeichnung". Jetzt läuft er zwei Minuten nach dem Start.

## [2.1.13] - 2026-09-27

### Hinzugefügt

- **Die eigene PV-Prognose als Sensoren.** Steuert die eigene Berechnung oder läuft sie als Vergleich mit, legt die Integration neun Sensoren an. „Eigene PV-Prognose Leistung" zeigt in kW die laufende Viertelstunde, das Gegenstück zu „PV-Leistung". Dazu kommen „verbleibend heute", „heute", „morgen" und „Tag 3" bis „Tag 7" in kWh, in derselben Form wie die Tagessensoren von Solcast. Damit liegen beide Prognosen im Verlauf und lassen sich in jedem Home-Assistant-Diagramm neben Solcast und die gemessene PV legen. Der Fahrplan rechnet weiter direkt aus der eigenen Berechnung, nicht über die Sensoren.
- **Das Wochendiagramm zeigt beide Prognosen.** Mit eingeschaltetem Vergleich hat jeder Tag einen dritten Balken für die mitlaufende Quelle. Steuert Solcast, ist das die eigene Berechnung, steuert die eigene Berechnung, ist es Solcast oder Forecast.Solar.

## [2.1.12] - 2026-09-27

### Behoben

- **„Prognose berechnen" meldete „Unknown command".** In 2.1.11 waren die drei neuen Befehle der eigenen PV-Prognose zwar geschrieben, aber nicht bei Home Assistant angemeldet. Deshalb gingen die Vorschau, der Stand der Prognose in den Einstellungen und die Dashboard-Karte „Prognosevergleich" nicht. Aufgefallen ist es in Grünbach bei der ersten Einrichtung. Ein neuer Test prüft jetzt, dass jeder Befehl auch angemeldet ist.

### Geändert

- **Die Flächentabelle erklärt ihre Felder.** Über der Tabelle steht je Spalte, was einzutragen ist: Leistung mit Rechenbeispiel, Neigung mit typischen Werten, Azimut als Kompasswert. Bei der Grenze steht, dass sie nur bei mehreren Wechselrichtern nötig ist und sonst leer bleibt. Dieselben Texte erscheinen als Tooltip an jedem Feld. Die Systemverluste haben Richtwerte für neue und ältere Anlagen bekommen.

## [2.1.11] - 2026-09-27

### Hinzugefügt

- **Eigene PV-Prognose, ganz ohne Zusatz-Integration.** Neben Solcast und Forecast.Solar gibt es jetzt eine dritte Quelle: Die Integration rechnet die Prognose selbst. Das Wetter kommt von Open-Meteo, kostenlos, ohne Konto und ohne Schlüssel. Die Anlage trägst du im Panel ein, als Tabelle mit bis zu acht Flächen: Leistung, Neigung und Himmelsrichtung, bei Bedarf auch die Grenze des Wechselrichters, an dem die Fläche hängt. Ein Ost-West-Dach sind zwei Zeilen, und ein Süddach mit 10 kWp an einem 8-kW-Gerät wird für sich bei 8 kW abgeschnitten. Die AC-Grenze der ganzen Anlage deckelt zusätzlich die Summe. „Prognose berechnen" zeigt schon vor dem Speichern die Tagessummen der nächsten sieben Tage. Aufgefrischt wird alle 30 Minuten. Fällt Open-Meteo aus, rechnet der Fahrplan mit den letzten Werten weiter, erst nach 48 Stunden gibt es keinen Plan mehr. Ist weder Solcast noch Forecast.Solar installiert, ist die eigene Berechnung im Assistenten vorausgewählt.
- **Prognosevergleich.** Ein Schalter im Assistenten und in den Einstellungen lässt die jeweils andere Quelle mitlaufen, ohne dass sie steuert. Jeden Morgen ab 5 Uhr werden beide Prognosen für den Tag festgehalten, über den Tag kommt die gemessene PV-Leistung dazu. Die neue Dashboard-Karte zeigt für einen wählbaren Tag drei Linien: Solcast, eigene Berechnung und Messung. Darunter stehen die letzten Tage mit Tagessumme, Abweichung und welche Quelle näher lag, dazu mittlere Abweichung und Fehler über alle vollständigen Tage. Aufgehoben werden 30 Tage. Lief Home Assistant am Morgen nicht und wurde erst nach 8 Uhr festgehalten, ist der Tag markiert und zählt nicht in die Auswertung.
- **Worst-Case-Pfad für die eigene Prognose.** Die Notstrom-Reserve rechnet mit einem p10. Mit eingeschaltetem Vergleich leiht sich die eigene Berechnung Solcasts Verhältnis von p10 zu Erwartung je Halbstunde. Ohne Solcast kommt der p10 nach 14 vollständigen Vergleichstagen aus der eigenen Historie. Bis dahin bleibt es bei 60 % der Erwartung, wie bei Forecast.Solar.

### Geändert

- **Die Prognosequelle lässt sich in den Einstellungen wechseln.** Die Karte „PV-Prognose" unter „Anlage" hat eine Auswahl für die steuernde Quelle. Beim Wechsel auf Solcast oder Forecast.Solar werden die beiden Sensoren vorbelegt und sind dort wählbar. Bisher ging das nur über „Einrichtung erneut durchlaufen".
- **Die Telemetrie meldet die Prognosequelle genauer:** ob der Vergleich läuft, die Systemverluste und Anzahl und Leistung der Flächen. Die Flächenliste selbst und der Standort gehen nicht mit.

## [2.1.10] - 2026-09-25

### Geändert

- **Wechselrichter ohne Beta- und Feldtest-Vermerk.** Sigenergy, Kostal und SMA laufen seit Wochen im Betrieb, zusammen mit Fronius, Huawei und SolaX. Die Karten im Einrichtungsassistenten zeigen deshalb keinen Zusatz „Beta“ oder „Feldtest“ mehr. Die Willkommensseite führt Kostal und SMA jetzt unter den getesteten Setups.

### Entfernt

- **SolarEdge StorEdge.** Den Treiber gibt es nicht mehr. Er war seit der 2.0 stillgelegt: Er stand nicht zur Auswahl und wurde nicht gesteuert. Entfernt sind der Treiber, die Erkennung im Assistenten, die PV-Korrektur für `ac_power` und die Anleitung.

## [2.1.9] - 2026-09-25

### Behoben

- **Kostal: Die Batterie lädt wieder, wenn der Fahrplan ein Ladelimit setzt.** Nach einem kurzen „Normalbetrieb" hielt der Wechselrichter einen 0-W-Sollwert fest, weil ihn das Ladelimit am Leben hielt. In Ansfelden stand die Batterie so einen ganzen Vormittag, obwohl 4,2 kW erlaubt waren.
- **Heizstab: Er regelt zurück, sobald die Batterie für ihn einspringt.** Bei einem PV-Einbruch deckte bisher die Batterie den Heizstab, und am Netzzähler war nichts zu sehen. In Grünbach flossen so 5 Minuten lang 3–3,8 kW aus der Batterie in den Puffer.
- **Bezugsspitze: Die Sensoren werden wieder genau zum Viertelstundenwechsel aktualisiert.**

## [2.1.8] - 2026-09-25

### Geändert

- **Die Bezugsspitze in der Statuskarte ist auf eine kurze Zeile geschrumpft.** In 2.1.7 stand dort ein ganzer Satz: Monatsspitze, Zeitpunkt, laufende Viertelstunde, Hochrechnung. Das war für eine Karte, die auf einen Blick lesbar sein soll, zu viel. Jetzt steht nur noch „Bezugsspitze September" und der Wert. Die Einzelheiten — wann die Spitze gemessen wurde, wie die laufende Viertelstunde steht und wohin sie läuft, die letzte abgeschlossene Viertelstunde und die Vormonate — liegen hinter einem ⓘ daneben. Am Computer reicht es, mit der Maus darüberzufahren, am Handy tippt man darauf und bekommt die Details als Blatt am unteren Rand, wie bei den anderen Info-Symbolen im Panel. Ein Tipp auf den Rest der Zeile öffnet weiterhin den Sensor mit seinem Verlauf. Setzt die laufende Viertelstunde gerade eine neue Monatsspitze, wird der Wert orange.

## [2.1.7] - 2026-09-25

### Hinzugefügt

- **Die Bezugsspitze des Monats steht jetzt in der Statuskarte.** Seit 2.1.6 misst die Integration den Netzbezug je Viertelstunde und das Monatsmaximum, zu sehen war beides aber nur in den Sensoren. Die Statuskarte zeigt jetzt ganz unten eine eigene Zeile mit der Spitze des laufenden Monats und ihrem Zeitpunkt, daneben die laufende Viertelstunde: was sie bisher sicher zählt und wohin sie läuft, wenn der Bezug so bleibt. Das ist die einzige Zahl, auf die man im Moment noch Einfluss hat — liegt die Hochrechnung über der Monatsspitze, färbt sich die Zeile orange und sagt, dass gerade eine neue gesetzt wird. Ein Klick öffnet den Verlauf. Die Zeile ist ohne Expertenmodus sichtbar.

## [2.1.6] - 2026-09-25

### Hinzugefügt

- **Die Integration misst jetzt den Netzbezug je Viertelstunde und die Bezugsspitze des Monats.** Ab 1. Jänner 2027 zahlt jeder Haushalt auf Netzebene 7 neben dem Arbeitspreis einen Leistungspreis, und der richtet sich nicht nach dem Verbrauch, sondern nach einer einzigen Zahl: dem höchsten Viertelstunden-Mittelwert des Netzbezugs im Kalendermonat. Laut Begutachtungsentwurf der Grundsatzverordnung kostet in der Endstufe jedes Kilowatt bis 10 kW im Österreich-Schnitt 33,82 Euro im Jahr und jedes weitere 67,64 Euro; eine Monatsspitze von 4 statt 8 kW macht damit rund 135 Euro im Jahr aus. Bevor der Fahrplan darauf Rücksicht nehmen kann, muss man sehen, wann die Spitzen entstehen. Dafür gibt es zwei neue Sensoren. „Netzbezug Viertelstunde" zeigt den Mittelwert der zuletzt abgeschlossenen Viertelstunde — die abgeschlossene und nicht die laufende, weil sie sich so eins zu eins mit dem Smart-Meter-Portal des Netzbetreibers vergleichen lässt; wie die laufende steht und wohin sie läuft, steht in den Attributen. „Bezugsspitze Monat" hält das Maximum samt Zeitpunkt fest, beginnt mit jedem Monat neu und führt die Vormonate im Verlauf. Gezählt wird nur Bezug: Der Zähler führt beide Richtungen getrennt, zehn Minuten Einspeisung rechnen eine Kochspitze in derselben Viertelstunde nicht glatt. Jede Änderung des Netzsensors ist ein Messpunkt, dazu wird alle zehn Sekunden abgelesen, und ein Wert zählt nur, solange ihn die Quelle frisch schreibt — eine hängende Modbus-Verbindung lässt ihren letzten Wert stehen, ohne sich abzumelden, und ohne diese Grenze würde eine eingefrorene Kochspitze zur Monatsspitze. Viertelstunden mit Lücken zählen als Untergrenze mit und sind als unvollständig markiert. Die Sensoren messen nur, gesteuert wird damit noch nichts.

## [2.1.5] - 2026-09-23

### Behoben

- **Ein Fronius Gen24 ließ sich eine laufende Entladung nicht erhöhen.** Eine erzwungene Entladung besteht aus zwei Grenzen, der unteren (InWRte, negativ) und der oberen (OutWRte), die beide auf denselben Wert gelegt werden. Der Treiber schrieb immer zuerst die untere, und der Wechselrichter prüft nach jedem einzelnen Schritt, ob zwischen beiden Grenzen noch Platz ist. Beim Senken ist das so, beim Erhöhen nicht: Stand die obere Grenze auf 3,49 Prozent und kam die untere mit 5,17, verlangte das Gerät für einen Augenblick mehr Entladung, als es erlaubte, und wies den Wert als „Illegal Data Value" zurück. Gezeigt hat das die Diagnose aus 2.1.4 gleich beim ersten Mal, heute um 14:23 in Grünbach. Damit ist auch das Muster seit Mitte September erklärt: Jede Senkung ging durch, jede Erhöhung scheiterte, und das Gerät behielt den alten Wert — in der Nacht auf heute blieb die Entladung von 22:01 bis 22:27 bei 0,66 kW stehen, während die Nachführung für die gestiegene Hauslast bis 0,93 kW wollte. Der Treiber liest jetzt vor dem Schreiben die geltende obere Grenze und weitet sie beim Erhöhen zuerst; beim Senken und aus dem Automatikmodus heraus bleibt es bei der bisherigen Reihenfolge.

## [2.1.4] - 2026-09-23

### Behoben

- **Das Verbrauchsprofil lernte den Heizstab als Hausverbrauch.** Der Sensor „Hausverbrauch" zieht den Heizstab seit seiner Einführung ab, die Langzeitstatistik, aus der das Profil lernt, aber nicht. Bei jedem Start rechnet ein Nachtrag die Stundenwerte des ganzen Rückblicks aus PV, Batterie und Netz neu und überschrieb dabei die gemessenen — und in dieser Rechnung fehlte der Heizstab. In Grünbach hatte der Sensor am 15.09. zwischen 13 und 14 Uhr 0,69 kW gemessen, in der Statistik stand für dieselbe Stunde 4,48 kW, weil der Heizstab 4,17 kW zog. Das Profil kam so auf 23,5 kWh am Tag und mittags auf fast 3 kW, tatsächlich verbraucht das Haus 10 bis 13 kWh; die Prognose lag seit Mitte September jeden Tag beim Doppelten. Dass die Werte seit dem Abend des 22.09. wieder stimmten, war kein Zeichen der Besserung: Es waren nur die Stunden seit dem letzten Neustart, die der nächste wieder überschrieben hätte. Der Nachtrag zieht den Heizstab jetzt ab, und er ersetzt keine gemessenen Stunden mehr, sondern füllt nur noch Lücken — zum zweiten Mal hatte er anders gerechnet als der Sensor, nach den Vorzeichen der Huawei-EMMA, und beide Male machte das Überschreiben aus richtigen Daten falsche. Einmal nach diesem Update schreibt er den Rückblick noch vollständig neu, damit die falschen Stunden verschwinden; danach bleibt, was gemessen ist.
- **Nach jedem Abruf der Gemeinschaftsprognose lud die Batterie für ein paar Minuten, um dieselbe Energie gleich darauf zu verkaufen.** Die PeakShare-Prognose wird alle 30 Minuten neu geholt, und ihre Antwort beginnt mit der nächsten Viertelstunde — die laufende fehlt. Der Fahrplan beginnt aber genau mit ihr, und ohne Bedarfswert fiel ihr Einspeisepreis auf den Basistarif, während der nächste Slot den Aufschlag behielt. Auf einer Anlage in Linz waren das 4,5 gegen 7,2 Cent, und das Modell tat, was man bei so einem Preissprung tut: Es lud den Rest der Viertelstunde mit 1,7 kW und entlud zum Slotwechsel wieder, heute Morgen um 07:26, 07:59, 08:26 und 08:56, jedes Mal zur Abrufzeit. Abends hätte derselbe Fehler eine laufende Entladung für den Rest des Slots angehalten. Der Abruf übernimmt die laufende Viertelstunde jetzt aus dem bisherigen Stand, solange sie nicht vorbei ist und die neue Antwort sie nicht selbst enthält.

### Hinzugefügt

- **Lehnt ein Fronius einen Entladebefehl ab, steht jetzt im Log, in welchem Zustand er das tat.** Ein Gen24 in Grünbach weist den negativen Ladegrenzwert, mit dem eine Entladung befohlen wird, seit Mitte September jede Nacht zeitweise zurück. Dabei nimmt er denselben Wert an und lehnt ihn wenige Minuten später ab, beim Auffrischen wie beim Nachführen, bis ein neuer Befehl kommt. Am Wert liegt es also nicht, sondern an einem Zustand im Gerät, und den sieht man nur im Moment der Ablehnung. Die Folge ist spürbar: Das Gerät behält den zuletzt angenommenen Wert, und von 22:01 bis 22:27 blieb die Entladung bei 0,66 kW, während der Plan bis 0,93 kW wollte. Nach jedem „Illegal Data Value" liest der Treiber jetzt den ganzen Speicherblock aus — Betriebsmodus, beide Raten, Mindestreserve, Ladezustand, Batteriestatus, Rückfallzeit — und schreibt ihn in eine Zeile. Er liest dabei nur, und der Grund, der in die Telemetrie geht, bleibt unverändert.

## [2.1.3] - 2026-09-22

### Behoben

- **Eine Notstrom-Reserve, die niemand erreichen kann, verhinderte den ganzen Fahrplan.** Die Reserve verlangt für jeden Zeitpunkt einen Mindest-Ladestand, und damit sie nichts Unmögliches fordert, wird sie seit 2.1.2 auf das gedeckelt, was ohne Stromkauf erreichbar ist. Dieser Deckel rechnete allerdings nur die Energiebilanz: Er nahm an, jede überschüssige Kilowattstunde lande im selben Augenblick im Speicher. Wie schnell die Batterie sie aufnehmen kann, kam in der Rechnung nicht vor. Auf einer Anlage in Ansfelden mit 16,5 kWp, deren Speicher am kleineren der beiden Wechselrichter hängt und 4,1 kW aufnimmt, eilte der gedachte Füllstand dem wirklichen um das Dreifache davon: Für 13:45 Uhr verlangte die Reserve 14,94 kWh, erreichbar waren bis dahin 9,58 kWh. Zwischen diesen beiden Zahlen liegt kein zulässiger Punkt, der Solver meldete `infeasible`, und statt eines schlechteren Plans gab es gar keinen — am 21. und am 22. September jeweils stundenlang, immer um die Mittagszeit, mit Failsafe und ungesteuerter Anlage als Folge. Der Deckel begrenzt den Zuwachs jetzt auf das, was die Batterie in einer Viertelstunde wirklich aufnimmt, und zwar nur nach oben: Ein Entladeschritt, der schneller fällt, als das Gerät kann, senkt den gerechneten Stand und macht die Schranke damit vorsichtiger, nie großzügiger. Über 336 durchgerechnete Konstellationen aus Startzeit, Ladestand, PV-Spitze und Nachtlast hatten 39 keine Lösung; nach der Korrektur lösen alle 336, und zwar mit dem vollen Vorschaufenster von 18 Stunden. Die Reserve verliert dabei nichts.
- **Der Grund eines gescheiterten Fahrplans war in der Telemetrie nicht mehr zu erkennen.** Gemeldet wurde nur der Name der Ausnahme, also `RuntimeError` — ein Wort, das eine unlösbare Optimierung, ein unbeschränktes Modell und ein Zeitlimit gleichermaßen abdeckt, obwohl die drei nichts miteinander zu tun haben. Der Ausfall in Ansfelden stand einen halben Tag lang mit genau diesem Wort in den Daten, und erst das Nachstellen des Modells zeigte, woran es lag. Der Solver-Status bleibt jetzt erhalten, aus `RuntimeError` wird `RuntimeError: infeasible`. Er ist ein festes Wort aus dem Solver und enthält nichts, was die Anlage nicht verlassen dürfte; für fremde Ausnahmen bleibt es bei der bisherigen Kürzung auf den Namen, weil dort ein Dateipfad folgen kann. Drei verschiedene Status ergeben damit auch drei verschiedene Kennungen und verdrängen einander nicht mehr gegenseitig aus der Meldungsunterdrückung.

## [2.1.2] - 2026-09-22

### Behoben

- **Die Telemetrie maß systematisch den Aussetzer, den sie selbst auslöste.** Die Momentaufnahme für die Flotten-Auswertung entsteht im Guard-Lauf unmittelbar nach dem Steuerbefehl, und ihr Halbstundenraster traf damit genau den Lauf, in dem der Executor zum Slotwechsel neu schreibt — die Slots wechseln zu :00, :15, :30 und :45, das Raster lag auf :00 und :30. Ein Huawei-Wechselrichter setzt die Batterie kurz aus, wenn `forcible_discharge_soc` neu geschrieben wird, und genau in diesem Moment wurden Netz-, Batterie- und PV-Leistung abgelesen. Auf der Anlage in Gmunden stand der Stromzähler am 21.09. in neun von zehn Halbstunden zum Rasterbeginn bei ungefähr null Watt, während dieselbe Halbstunde im Mittel 271 bis 661 Watt einspeiste; über hundert Messpunkte je Stunde zeigen eine Entladung von 475 Watt, die Momentaufnahme sah 100 bis 270. Die Auswertung schloss daraus, die Anlage bringe keine Kilowattstunde ins Netz — tatsächlich waren es an dem Tag 1,34 kWh, und der Ladestandsverlauf passte exakt zur hinterlegten Kapazität. Drei Wochen Leistungsdaten der Flotte behaupten deshalb, dass Entladungen nie ins Netz gelangen, und ein Befund, der darauf beruhte, war frei erfunden. Das Raster beginnt jetzt drei Minuten nach der vollen und halben Stunde: sechs Guard-Läufe Abstand zum Schreibvorgang und immer noch zwölf Minuten vor dem nächsten Slotwechsel. Es bleibt über alle Anlagen vergleichbar und liefert weiterhin 48 Aufnahmen am Tag, sie entstehen nur später. Der Ladestand war von alldem nie betroffen, er ändert sich nicht sprunghaft; für Fragen nach Leistung taugt künftig der Verlauf der Anlage selbst, nicht die Momentaufnahme.

### Hinzugefügt

- **Ein Sicherheitspuffer auf die Prognose, einstellbar von 0 bis 50 Prozent.** Wer möchte, lässt den Fahrplan mit mehr Verbrauch und weniger Sonne rechnen, als die Prognose hergibt: Der Verbrauch geht um den eingestellten Anteil erhöht ins Modell, die PV-Erzeugung um denselben Anteil verringert. Der Plan lädt dadurch eher und entlädt zurückhaltender, die Batterie ist abends wahrscheinlicher voll und nachts seltener leer. Die Vorgabe ist bewusst 0, und dann passiert nichts: Ein fester Aufschlag ist kein besserer Schätzer, er verschiebt nur den Erwartungswert und zeigt in der Hälfte der Fälle in die falsche Richtung — und weil er Einspeisung aus den Bedarfsstunden der Gemeinschaft in den Speicher verlagert, kostet er Ertrag. Wer bewusst konservativer fahren will, stellt ihn ein; von allein tut er niemandem etwas. Drei Dinge sind dabei geregelt: Der Puffer wirkt ausschließlich auf die Vorausschau, denn der erste Stützpunkt wird unmittelbar danach mit den Messwerten überschrieben — ein Sicherheitsaufschlag auf eine Messung wäre keine Vorsicht, sondern ein Fehler, und gerade dieser Stützpunkt beschreibt den Slot, der wirklich gefahren wird. Solcasts pessimistischer p10-Pfad sinkt mit, sonst läge die Untergrenze der Erzeugung über ihrem eigenen Erwartungswert. Und ein unlesbarer Wert nimmt die Vorgabe statt des letzten Stands, damit ein Tippfehler nicht den ganzen Fahrplan verzieht. Die Einstellung steht in den Einstellungen unter „Anlage" und nur im Expertenmodus — im Einrichtungsassistenten hätte sie nichts verloren.

## [2.1.1-dev37] - 2026-09-21

### Behoben

- **Eine befohlene Entladung, die am Gerät nicht ankommt, fiel niemandem auf.** Auf der Anlage in Grünbach befahl der Executor am 21.09. von 18:15 bis 20:00 durchgehend 1,26 kW Entladung — teils mit erfolgreicher Rückmeldung des Treibers. Die Batterie lieferte in dieser Zeit 0,2 bis 0,6 kW, also genau die Hauslast, und der Netzzähler stand eindreiviertel Stunden lang auf null: von der geplanten Einspeisung kam nichts an. Sichtbar war davon nichts, denn ein `True` des Treibers heißt nur, dass die Modbus-Schreibvorgänge quittiert wurden, nicht dass das Gerät sie ausführt. Die Frage, ob ein Befehl überhaupt wirkt, hat bis jetzt niemand gestellt — Guard 2 führt den Sollwert an der Messung nach, aber er prüft nie, ob der Sollwert ankommt. Das tut jetzt Guard 3: Liefert die Batterie über sechs Läufe, also drei Minuten, weniger als die Hälfte des Befohlenen und fehlen dabei mehr als 0,3 kW, wird der erzwungene Modus gestoppt und im nächsten Lauf frisch aufgesetzt. Beide Schwellen müssen zusammen reißen, sonst schlüge der Anteil bei kleinen Sollwerten schon auf Messrauschen an und die absolute Lücke bei großen nie. Am Ziel-Ladestand ruht die Prüfung — eine leergefahrene Batterie ist ein erfüllter Befehl, kein ausbleibender. Bei einem Treiber mit Netz-Sollwert (SMA) wird der Netzzähler geprüft statt der Batterie, denn dort ist die geplante Einspeisung der Sollwert und die Hauslast legt das Gerät selbst darauf. Nach zwei Neuanfängen je Slot hört Guard 3 auf und schreibt „Entladung wirkungslos" in den Status, statt zwischen Stopp und Befehl zu flattern: Eine ehrliche Anzeige ist mehr wert als ein dritter Versuch, der genauso ins Leere geht.
- **Ein vom Wechselrichter abgelehnter Wert wurde 1258-mal an einem Tag geschrieben.** Grünbachs Gen24 quittiert das Register 40356 (`InWRte`) mit „Modbus-Ausnahme 3 (Illegal Data Value)", sobald dort der negative untere Rand einer Zwangsentladung steht — mal ja, mal nein, derselbe Wert von −8,2 % wurde um 18:45 angenommen und um 18:55 abgelehnt. Schlimmer als die Ablehnung war, was danach geschah: Nach einem Fehlschlag bleibt in den gemerkten Steuerwerten der zuletzt bestätigte Wert stehen, während der Sollwert weiterwandert. Die Differenz liegt damit dauerhaft über dem Totband, und jeder Guard-Lauf schrieb erneut — zwei Fehlversuche pro Minute, über Stunden, 67 allein in den 78 Minuten nach dem letzten Neustart und 1258 am Tag davor. Das Systemprotokoll der Anlage war damit unbrauchbar und das Gerät unter Dauerbeschuss. Ein Fehlschlag verdoppelt jetzt den Abstand bis zum nächsten Versuch (ein Lauf, zwei, vier, höchstens zehn), und zwar nur für die Absicht, die gescheitert ist — wechselt der Fahrplan von Entladung auf Ladebegrenzung, wird sofort geschrieben. Die Unterscheidung darf dabei nicht am zuletzt gesetzten Zustand hängen: Der steht nach einem Fehlschlag auf „nichts gesetzt", womit jeder Folgelauf wie ein Zustandswechsel aussähe und die Bremse ausgerechnet im Dauerfehler nie griffe.
- **Jeder dieser Fehlversuche zog der laufenden Entladung ihren Boden weg.** Scheitert das Setzen einer Entladung, nimmt der Fronius-Treiber eine zuvor angehobene Mindestreserve zurück — richtig so, seit dem 13.09., als eine verwaiste Reserve von 78,1 % die Batterie eine Nacht lang stillgelegt hatte. Nur galt das auch dann, wenn die Entladung längst lief und der fehlgeschlagene Schreibvorgang sie bloß nachjustieren wollte: Dann gehört die Reserve zu ihr, und sie zurückzusetzen hebt den geplanten Ladestand-Boden auf. Zurückgenommen wird sie jetzt nur noch, wenn gar kein Entladekommando aktiv ist — der Fall vom 13.09. ist genau dieser, dort war nie eines gesetzt worden.

### Hinzugefügt

- **Die Telemetrie meldet jetzt, warum ein Schreibvorgang scheiterte, und wie oft.** Bisher kam bei einem Schreibfehler nur die Aktion an — `{"action": "discharge"}`, tagelang, von mehreren Anlagen. Dass Grünbachs Wechselrichter einen Registerwert ablehnte, stand ausschließlich im Systemprotokoll der Anlage; ohne Zugang dorthin war die Ursache nicht zu finden. Die Treiber halten den Grund jetzt dort fest, wo er entsteht: Fronius nennt Registername und Modbus-Ausnahme, Kostal und SMA das abgelehnte Register, Huawei und die dienstbasierten Treiber den Ausnahmetyp des Service-Aufrufs. Der Text ist bewusst kurz und frei von veränderlichen Zahlen, denn er geht in die Kennung der Meldung ein — ein eingebetteter Sollwert machte aus jedem Versuch einen eigenen Fall. Zwei verschiedene Ursachen derselben Aktion verdrängen sich dadurch nicht mehr gegenseitig. Dazu zählt die Meldungssperre, was sie verschluckt: Eine Störung wird höchstens einmal je Stunde gemeldet, was einen Dauerfehler wie einen Ausrutscher aussehen ließ — für Grünbachs 1258 Fehlversuche kamen fünf Meldungen an. Die nächste durchgelassene Meldung trägt die Zahl der unterdrückten Vorkommen jetzt mit, und zwar für alle Störungsarten, auch für die Abbrüche des Solvers.

## [2.1.1-dev36] - 2026-09-21

### Behoben

- **Der Fahrplan kaufte nachts Strom, während die Energie im Akku lag.** Auf der Anlage in Ansfelden stand der geplante Ladestand ab 22:30 bei 30 % fest, und von 5 Uhr früh bis zum Sonnenaufgang kamen 2,25 kW aus dem Netz — 5,43 kWh am Tag gegen 2,31 kWh, die dieselbe Anlage ohne jede Optimierung gebraucht hätte. Rechnerisch war der Fahrplan damit 0,51 € schlechter als Standardbetrieb; im Archiv der Anlage wiesen 36 von 119 Plänen aus sieben Tagen einen negativen Vorteil aus. Ursache ist die dynamische Notstrom-Reserve im Modell. Sie schaut 18 Stunden voraus und schreibt einen Mindest-Ladestand fest — für den 22.09. um 9 Uhr früh 4,14 kWh. Um diese Zeit geht die Sonne gerade auf, die Energie muss also aus der Nacht davor stammen: Was der Speicher dann nicht liefern darf, kommt aus dem Netz. Begrenzt wird diese Forderung durch eine Schranke, die prüft, ob der Speicher den geforderten Stand überhaupt erreichen kann. Sie rechnete mit „Inhalt plus gesamte PV-Erzeugung" — ohne den Hausverbrauch abzuziehen, der von derselben Energie lebt, und ohne zu berücksichtigen, dass ein voller Speicher den Rest ohnehin ins Netz abgibt. Die Schranke ließ deshalb Forderungen durch, die zwar erreichbar waren, aber nur mit Zukauf: erreichbar ohne Netzbezug waren an jenem Morgen 0,87 kWh statt 4,14. Die Schranke fragt jetzt nicht mehr „kann der Speicher das haben?", sondern „kann er das haben, ohne dass jemand Strom kauft?" — der Stand wird dafür Slot für Slot fortgeschrieben, Batterie zuerst, begrenzt bei leer und bei voll. An denselben Prognosereihen sinkt der Netzbezug von 5,43 auf 2,25 kWh und der Speicher wird wieder bis zum Mindest-Ladestand genutzt. Die Reserve bleibt in Kraft: Sie band vorher in 19 Slots, jetzt in 18, und zwingt weiterhin Überschuss in den Speicher statt ins Netz — sie kann nur nicht mehr verlangen, dass vorhandene Energie liegen bleibt, während das Haus sie braucht. Es ist die zweite Änderung an Haralds Modell nach dem Heizstab; Begründung, Messwerte und der Weg beim Upstream-Abgleich stehen in `chamo/README.md`, der Befund ist an Harald gemeldet.
- **Der erste Stützpunkt des Fahrplans trug nur in jedem fünfzehnten Lauf die Messung.** Er gehört absichtlich zu dem Slot, den die Steuerung gerade fährt, und enthält deshalb den gemessenen Verbrauch statt der Prognose. Der Planstart lag aber auf der laufenden Minute, während `opt()` alle Reihen auf 15 Minuten resampelt — und pandas 2.3, der Stand im HA-Container, verwirft einen Stützpunkt neben diesem Raster. Der erste Slot bekam seinen Wert dann rückwärts aus dem Verbrauchsprofil: auf der Anlage in Traun abends 2,6 kW statt real 9 bis 12 kW. Der Planstart wird jetzt auf das Raster gerundet. Sichtbar war es an den Abbrüchen des Solvers — am 20.09. lag die Hauslast in 29 von 45 Läufen über der AC-Grenze, gescheitert sind genau die zwei, die auf einer Viertelstunde begannen.
- **Ein Sensorausfall der Batterie kostete jedes Mal einen ganzen Planlauf.** Die Modbus-Verbindung zum Wechselrichter setzt regelmäßig aus — in Traun 92 Timeouts in zwei Wochen, 45 davon am Batterie-Koordinator. Ladestand und Kapazität standen dabei gemeinsam 30 bis 90 Sekunden auf „unavailable", und jeder dieser Aussetzer verwarf die Planung dieser Minute mit „Batterie-Ladestand oder -Kapazität unbekannt", obwohl der Ladestand eine Minute zuvor bekannt war. Das zuletzt gelesene Paar wird jetzt fünf Minuten lang gepuffert; nur vollständige Paare kommen hinein, ein noch lesbarer Sensor gewinnt immer gegen den Puffer, und nach Ablauf der Frist bricht der Lauf ab wie bisher — ein dauerhaft toter Sensor soll auffallen.
- **Zwei Dauerzustände fluteten das Systemprotokoll.** Deckel und Boden des Einspeisepreises hängen an der Konfiguration und bleiben deshalb tage- bis wochenlang bestehen. In Traun liegt der Basistarif bei 2 ct und die Gemeinschaftswerte reichen bis 10,2 ct — der Überschussabschlag drückte den Preis in jedem Lauf unter null, was bei minütlicher Planung rund 1.400 Warnungen am Tag ergab, 20.000 in zwei Wochen. Gemeldet wird jetzt wie im Aktivitätsprotokoll: einmal beim Einsetzen, danach höchstens alle sechs Stunden, und sobald der Zustand sich löst, verfällt der Merker. Am Eingriff selbst ändert sich nichts.
- **Home Assistant meldete beim Start zwei Verstöße gegen seine eigenen Regeln.** Der Feiertagskalender wurde im Event Loop gebaut — `country_holidays()` lädt das Länder-Modul beim ersten Aufruf nach, und HA verweigert solche Importe schrittweise ganz; er entsteht jetzt im Executor. Und der Backfill der Verbrauchsstatistik wartet auf den Recorder und lief damit Minuten: Als gewöhnlicher Task zählte HA ihn zur Startphase und wartete auf ihn, bis der Bootstrap in seinen Timeout lief. Er hängt jetzt als Hintergrundaufgabe am Config-Entry und wird beim Entladen sauber abgebrochen.

## [2.1.1-dev35] - 2026-09-21

### Behoben

- **Eine Profilstunde über der AC-Grenzleistung ließ den Fahrplan bei jedem Lauf abbrechen.** Auf einer Fronius-Anlage stand in der Plankarte „Noch kein Optimierungsplan: ValueError: Variable 'grid_p_pos_84' hat lb=0 > ub=-1.78125", der Failsafe gab den Wechselrichter frei, und nur ein Rückblick von 0 Wochen brachte den Plan zurück. Ursache ist eine stille Annahme im Modell: Die Einspeisung je Slot ist auf „AC-Grenze minus Hauslast" begrenzt, und das setzt voraus, dass die Hauslast unter der AC-Grenzleistung des Wechselrichters bleibt. Das Wochenendprofil dieser Anlage hatte um 19 Uhr eine 23-kW-Stunde bei 10 kW AC-Grenze — nach zehn Tagen Betrieb liegen erst zwei Wochenendwerte je Stunde vor, das getrimmte Mittel greift erst ab fünf, und eine einzelne Stunde prägt die Gruppe voll. Slot 84 war der Samstag 18:45, halb zwischen Grundlast und Spitze interpoliert: 11,78 kW Hauslast, Schranke −1,78. Schon eine 11-kW-Wallbox an einem 10-kW-Gerät reicht dafür; die Samstagslinie liegt im Profildiagramm unsichtbar unter der Sonntagslinie, weil beide Tage dieselbe Gruppe teilen. Die Hauslast wird jetzt auf die AC-Grenze gekappt, bevor sie ins Modell geht. Das ist exakt, nicht nur pragmatisch: Was über der AC-Grenze liegt, kann der Wechselrichter ohnehin nicht liefern, es kommt in jedem Fall aus dem Netz — ein konstanter Kostenanteil, der keine Entscheidung verändert. Im Plan steht in einer solchen Stunde die AC-Grenze als Hauslast und keine Einspeisung; die Referenzsimulation schützte dieselbe Formel schon bisher. Ein Rückblick von 0 Wochen ist kein Ausweg: Er liest gar keine Statistik und plant ohne jede Hauslast.

## [2.1.1-dev34] - 2026-09-17

### Behoben

- **Die Tarifseite meldete eine Anteilssumme von 150 %, obwohl nur eine Gemeinschaft eingetragen war.** Der Aufteilungsschlüssel darf sich auf zwei Gemeinschaften verteilen, in Summe höchstens 100 % — die Zeile unter den Eingabefeldern zeigt, wie viel davon vergeben ist. Sie addierte aber beide Anteilsfelder blind, und im Feld der zweiten Gemeinschaft steht der Vorgabewert 50 % auch dann, wenn gar keine zweite gewählt ist. Wer wie üblich eine Gemeinschaft mit 100 % einträgt, bekam deshalb „Summe der Anteile: 150 % — mehr als 100 % ist nicht möglich, so lässt sich das nicht speichern" in Rot zu sehen. Der zweite Halbsatz stimmte nicht einmal: Die Prüfung vor dem Speichern zählt nur Einträge mit Gemeinschaftsnamen, genau wie die Auswertung im Fahrplan, die einen namenlosen Eintrag ohnehin verwirft. Für sie waren es 100 %, das Speichern ging durch, und auf die Preisberechnung wirkten die 50 % nie. Es waren zwei Wahrheiten über dieselbe Summe; die Anzeige rechnet jetzt mit derselben Funktion wie die Prüfung.

## [2.1.1-dev33] - 2026-09-16

### Behoben

- **Eine fehlgeschlagene Freigabe des Wechselrichters wurde auf drei Wegen nie wiederholt.** Beim Umschalten auf „Aus" oder in eine Pause, beim Failsafe und beim Not-Aus wurde die Freigabe genau einmal versucht und das Ergebnis verworfen. Ging sie daneben — ein Modbus-Aussetzer der Huawei-Integration reicht, die kommen mehrmals pro Stunde vor —, blieb unser letzter Steuerwert im Gerät stehen. Am schwersten wog das beim üblichen Fall „Laden blockiert", also Ladelimit 0 kW: Wer eine Pause mit Ziel-Ladestand startet, damit die Batterie vor einem Ausfall volläuft, bekam das Gegenteil. Die Batterie lud nie, die Pause konnte nicht per Ladestand enden und lief in die 48-Stunden-Obergrenze — während die Statuskarte „der Wechselrichter läuft im Automatikmodus" meldete. Gemeldet wurde der Fehlschlag nirgends: die Zeile „Letzter Steuerbefehl fehlgeschlagen" hängt an einem Merker, den die Freigabe gar nicht anfasste, übrig blieb eine Zeile im Systemprotokoll. Ursache war, dass ein misslungener Versuch denselben Zustand hinterließ wie „es wurde nie etwas geschrieben" — jede Prüfung „steht noch etwas im Gerät?" antwortete danach mit Nein. Das ist jetzt ein eigener Merker, und alle drei Wege versuchen es im nächsten Lauf erneut. Der Failsafe gilt erst als erledigt, wenn die Freigabe wirklich durchging; der Not-Aus lässt die Entladung in der Überwachung, solange er sie nicht stoppen konnte. Ebenfalls behoben: Beim Wechsel von einer Entladung auf ein Ladelimit wurde der Stopp der Entladung nicht geprüft — das Ladelimit ging raus, die Zwangsentladung lief unbeobachtet weiter, denn ein Ladelimit stoppt sie nicht.

### Geändert

- **Schreibende WebSocket-Befehle des Panels sind jetzt Admins vorbehalten.** Home Assistant reicht einen WebSocket-Befehl an jeden angemeldeten Benutzer weiter — geprüft wird nichts, wer eine Berechtigung will, muss sie ausdrücklich verlangen. Das Panel ist bewusst auch für Nicht-Admins sichtbar, seine schreibenden Befehle standen damit aber ebenfalls offen: `save_config` mischt die übergebenen Werte ungefiltert in die Konfiguration, darüber ließen sich Wechselrichtertyp, Modbus-Adresse, Mindest-Ladestand und Einspeisegrenze dauerhaft verstellen. Dazu kamen die vier Verbindungstests, die eine Modbus-Verbindung zu einer frei wählbaren Adresse im Heimnetz aufbauen, die Wallbox-Handsteuerung und die Einwilligung in die Datenübermittlung. Home Assistant selbst behandelt Änderungen an einer Integration als Admin-Sache. Elf Befehle sind jetzt entsprechend abgesichert; die lesenden bleiben offen, damit das Dashboard für alle funktioniert. Offen bleiben auch Pause, Neuberechnung und Tagesbilanz — die erreicht ein Nicht-Admin über die Dienste `pause` / `aufheben` und die Entitäten des Wechselrichters ohnehin, eine Sperre dort schränkte nur die Bedienung ein, ohne etwas zu schützen.

## [2.1.1-dev32] - 2026-09-16

### Hinzugefügt

- **Die Legende des Optimierungsplans schaltet jetzt die Kurven.** Das Diagramm trägt bis zu zwölf Verläufe auf drei Skalen — Prognosen, Plan, gemessener Rückblick, Einspeisepreis und je Gemeinschaft eine Bedarfskurve. Wer einen einzelnen davon verfolgen wollte, kam gegen die Überlagerung nicht an. Ein Klick auf einen Legendeneintrag nimmt seine Kurve aus dem Bild, ein zweiter holt sie zurück; der Eintrag bleibt dabei stehen, nur leer und durchgestrichen, damit der Weg zurück sichtbar ist. Laden und Entladen sind getrennt schaltbar, die PV nimmt ihre Fläche mit, und im Rückblick gehört die gemessene Linie zur selben Kennung wie ihre Plankurve — die beiden zu vergleichen ist ja der Zweck des Rückblicks. Die kW-Achse bleibt unverändert: sonst sprängen die verbliebenen Kurven bei jedem Klick auf eine andere Höhe, und die Karte „Optimierungsgewinn" zeigte nicht mehr denselben Maßstab. Nur die Gemeinschaftsachse rechts misst sich neu, sie gehört allein diesen Kurven. Die Auswahl überlebt den Seitenwechsel; sobald etwas fehlt, erscheint am Ende der Legende „alle zeigen". Der Tooltip zeigt weiterhin alle Werte des Slots — Ausblenden räumt das Bild auf, es soll die Zahl nicht unerreichbar machen.

## [2.1.1-dev31] - 2026-09-15

### Behoben

- **Die Steuerwert-Ansicht zeigte in jeder Zeile den Fahrplanwert statt dem, was auf dem Gerät steht.** Seit der dev30 wird die Ladebegrenzung auf die Wechselrichter aufgeteilt — die Ansicht listete aber weiter den Systemwert je Zeile. Auf einer Anlage standen tatsächlich 0 W und 1289 W, angezeigt wurden zweimal 1,29 kW. Damit behauptete ausgerechnet die Kontrollansicht genau die Verdopplung, die behoben worden war. Jetzt steht in jeder Zeile der Wert dieses Geräts, und ihre Summe ergibt den Fahrplanwert.
- **Ein kurzer Sensoraussetzer warf die Aufteilung auf Batteriegröße zurück.** Die Huawei-Integration setzt die Ladestandssensoren bei jedem Modbus-Aussetzer für ein paar Sekunden auf „nicht verfügbar" — auf einer Anlage mehrmals pro Stunde. Ohne Ladestand teilt die Steuerung vorsichtshalber gleichmäßig auf, und das ging nach hinten los: Bei einer vollen und einer zu 95 % geladenen Batterie bekam die volle die Hälfte der erlaubten Ladeleistung zugeteilt, wo sie nichts mehr aufnehmen kann — die Anlage lud nur halb so stark, wie der Fahrplan erlaubte. Ein Füllstand ändert sich nicht sprunghaft, also gilt der zuletzt gelesene Wert jetzt bis zu 15 Minuten weiter. Danach zählt der Sensor als ausgefallen, damit ein wirklich totes Gerät nicht unbemerkt eine Aufteilung trägt. Das hilft genauso der Entladeverteilung und dem gemeinsamen Ladestand beider Batterien.

## [2.1.1-dev30] - 2026-09-15

### Behoben

- **Bei zwei Wechselrichtern lud die Batterie doppelt so stark, wie der Fahrplan erlaubte.** Die Ladebegrenzung ist ein Deckel je Gerät, kein Wert für die ganze Anlage — geschrieben wurde aber der Fahrplanwert unverändert an jeden Wechselrichter. Aus „höchstens 4 kW laden" wurden so zweimal 4 kW: Auf einer Anlage lud die Batterie mit 6,8 bis 7,0 kW, während die Statuskarte „Laden begrenzt auf 4,00 kW" meldete. Genau das ist der Fall, für den die Begrenzung gedacht ist — der Überschuss sollte in der Nachbarschaft landen, nicht im Akku. Unbemerkt blieb es, weil die Steuerung beim Nachlesen den kleinsten Gerätewert nahm und damit exakt das zurückbekam, was sie geschrieben hatte: 4 kW, „unverändert". Jetzt wird der Fahrplanwert auf die Geräte aufgeteilt, und zwar nach freiem Platz in der jeweiligen Batterie — eine fast volle gibt ihren Anteil an die andere ab, statt ihn ungenutzt zu binden. Fehlt ein Batteriesensor, wird gleichmäßig geteilt; verdoppelt wird nie. Dieselbe Aufteilung nutzt die Entladung seit der dev29. Nebenbei kennt die Steuerung nun auch die Gesamt-Ladeleistung der Anlage (bei zwei Geräten mit je 5 kW nun 10 kW statt 5 kW), sodass die Nachführung bei abgeregelter Einspeisung wieder bis zum echten Maximum anheben darf.

## [2.1.1-dev29] - 2026-09-15

### Behoben

- **Bei zwei Wechselrichtern bekamen beide Batterien denselben Entladewert, egal wie groß sie sind.** Die Entladung soll sich nach der nutzbaren Energie richten: Eine 15-kWh-Batterie trägt mehr als eine 10-kWh-Batterie. Dafür braucht die Aufteilung die Entladeleistungs-Grenze jedes Geräts — und die wurde an der Batterie gesucht, während Huawei sie am Wechselrichter führt. Sie war damit nie zu finden, und jeder Entladebefehl fiel auf die Gleichverteilung zurück: auf einer Anlage 244-mal in Folge, ohne einen einzigen Treffer. Die kleine Batterie erreichte so ihre Abschaltschwelle früher als die große. Die Suche folgt jetzt demselben Weg zum Wechselrichter, den die Ladebegrenzung schon nimmt. Nebenbei kannte die Steuerung dadurch auch die Gesamt-Entladeleistung der Anlage nicht (bei zwei Geräten mit je 5 kW nun 10 kW statt „unbekannt").
- **Ein einzelner Schreibfehler stand in jeder folgenden Zeile des Aktivitätsprotokolls.** Angezeigt wurde ein Zähler, der seit dem Start mitläuft — nach einem Fehlschlag trug jeder weitere Eintrag den Hinweis „1 Schreibfehler", auch wenn seither alles durchging. Das las sich wie eine Serie. Jetzt wird nur der Eintrag markiert, dessen eigener Schreibversuch scheiterte; die Gesamtzahl steht weiterhin in der Statuskarte, wo sie hingehört.

### Entfernt

- **Der Sensor „Register-Schreibvorgänge" ist entfallen.** Er zählte Schreibzugriffe in den NVRAM-Speicher, weil SolarEdge davon nur eine begrenzte Zahl verträgt. SolarEdge wird vom Fahrplan nicht gesteuert, und bei allen gesteuerten Wechselrichtern gibt es diese Begrenzung nicht — bei Huawei und SolaX stand der Zähler ohnehin dauerhaft auf 0. Mit ihm entfällt der Hinweistext im Panel.

## [2.1.1-dev28] - 2026-09-15

### Hinzugefügt

- **Das Fahrplan-Diagramm zeigt die voraussichtliche Puffertemperatur.** Im Ladestandsfeld läuft eine violette Linie mit — die gemessene Temperatur, fortgeschrieben mit der geplanten Heizstab-Wärme je Viertelstunde, gedeckelt an der Maximaltemperatur, die als Marke eingezeichnet ist. Die Kurve ist eine Nachrechnung für die Anzeige, die Optimierung selbst bleibt unangetastet. Sie rechnet bewusst vorsichtig: Ein Bereitschaftsverlust von rund 0,12 kW an die Umgebung lässt sie über Nacht sichtbar abfallen (bei 600 Litern gut 4 K am Tag), unter 20 °C jedoch nicht. Die Zapfung kennt sie nicht, das sagt die Beschriftung. Im Tooltip steht der Wert je Viertelstunde, mit eingeblendetem Verlauf auch die gemessene Temperatur.

### Geändert

- **Das Pufferbudget rechnet mit 10 % Verlustaufschlag.** Bisher galt die reine Wasserwärme (1,163 Wh je Liter und Kelvin). Heizstabverluste, Schichtung und Wärme, die nicht bis zum Fühler kommt, brauchen in Wirklichkeit mehr — der Plan darf jetzt entsprechend mehr Wärme einplanen: 600 Liter von 45 auf 80 °C sind statt 24,4 kWh nun 26,9 kWh. Derselbe Aufschlag steckt in der Temperaturkurve, damit sie genau dann die Maximaltemperatur erreicht, wenn das Budget verheizt ist. Überhitzen kann nichts, der Heizstab stoppt weiterhin an der Maximaltemperatur.

## [2.1.1-dev27] - 2026-09-14

### Behoben

- **Die Statuskarte nannte den Grund einer Freigabe dreimal.** Unter „kein Eingriff, Eigenverbrauch des Wechselrichters“ standen „(Batterie voll)“ und darunter noch einmal „Normalbetrieb (Batterie voll)“ — der Klartext des letzten Laufs und der Grund der Plan-Absicht sind bei einer Freigabe derselbe Satz. Jetzt steht er einmal, ohne die Klammer: „Batterie voll“.

## [2.1.1-dev26] - 2026-09-14

### Behoben

- **Der Heizstab pendelte im Planbetrieb um einen Schritt und zog jeden zweiten Takt Netzstrom.** Die Nachführung war für die Einspeisegrenze gebaut: Dort regelt der Wechselrichter ab, der wahre Überschuss ist unsichtbar, also ein fester Schritt von 0,5 kW. Dieselbe Regel lief aber auch nach Fahrplan und unter der Mindesttemperatur mit dem Ziel „Einspeisung ≈ 0,3 kW" — wo der Überschuss messbar ist. Ab 0,2 kW Einspeisung kamen 0,5 kW dazu, die Einspeisung kippte in Netzbezug, die Rücknahme holte die ganze Lücke zurück, und alles begann von vorn. In Grünbach pendelte die Ist-Leistung so zwischen 2,69 und 3,20 kW — die Differenz ist genau ein Schritt — und jeder zweite Takt zog rund 0,2 kW aus dem Netz. Unter der Grenze wird jetzt nur um die gemessene Einspeisung angehoben (höchstens 0,5 kW je Lauf); der Sollwert läuft auf 0,3 kW Einspeisung zu und bleibt dort stehen. An der Einspeisegrenze bleibt der feste Schritt, und die Rücknahme bei Netzbezug bleibt als Notbremse für Wolken.
- **Ein einzelner Aussetzer des Netzsensors kostete Minuten Wärme.** Fehlte der Netz-Messwert einen Lauf lang, ging der Sollwert sofort auf 0 — und danach in Schritten von 0,5 kW je 30 Sekunden wieder hinauf: bei 3,4 kW Plan 3,5 Minuten. Jetzt hält der Heizstab seinen Sollwert einen Lauf; erst der zweite fehlende Messwert in Folge schaltet ab.
- **Bei zwei Anlagen auf einer Home-Assistant-Instanz zog die eine den Heizstab der anderen vom Hausverbrauch ab.** Die Heizstab-Leistung kam vom ersten gefundenen Heizstab, egal zu welchem Konfigurationseintrag er gehörte. Jetzt zählt der eigene — erkannt an der Konfiguration, sonst an der Adresse des Ohmpilot.
- **Ein Lesefehler im Leistungsregister des Ohmpilot galt als Messwert.** Das Register wurde ungeprüft übernommen; ein unplausibler Wert hätte den Hausverbrauch auf 0 gekippt und die Meldung „zweite Steuerung am Ohmpilot" ausgelöst. Werte über dem Doppelten der Nennleistung gelten jetzt als „kein Messwert".
- **Die Freigabe des Wechselrichters galt pauschal als „Batterie voll".** Überlässt der Fahrplan die Entladung fürs Haus dem Automatikmodus, entfiel damit die Aufteilung des ungeplanten Überschusses, und der Heizstab durfte alles nehmen — obwohl die Batterie Platz hat. Jetzt zählt nur die Freigabe wegen voller Batterie.

### Geändert

- **Der Altschlüssel „Temperatur der anderen Heizquelle" wird aus der Konfiguration entfernt.** Er ist seit 2.1.1-dev6 wirkungslos und stand in Bestandskonfigurationen nur noch herum. Konfigurationsversion 29.

## [2.1.1-dev25] - 2026-09-14

### Behoben

- **Der Optimierungsplan schickte Batteriestrom in den Heizstab.** In Grünbach sah der Plan im laufenden Slot 3,38 kW Wärme neben 2,02 kW Batterieentladung vor; der Ladestand fiel darin von 82,7 % auf 51,5 %, während der Heizstab lief. Formal ging die PV in den Puffer und die Batterie deckte das Haus — netto wanderte gespeicherte Energie in die Wärme. Das Modell hielt das für ein Plus, weil es die gespeicherte Kilowattstunde nur mit der Einspeisevergütung bewertete (8,81 ct gegen 12 ct Wärmewert): Bei 71 kWh PV-Prognose für morgen war ihr aus Modellsicht nichts Besseres mehr zugedacht. Trifft die Prognose nicht, kostet dieselbe kWh abends den vollen Bezugspreis (20,13 ct) — 3 ct Chance gegen 8 ct Risiko. Der Heizstab bekommt jetzt im Plan höchstens, was die PV über den Hausverbrauch hinaus liefert; die Batterie speist ihn nie. Bei echtem Überschuss läuft er weiter wie bisher (im nachgestellten Szenario 35 statt 38,5 kWh Wärme — der Unterschied ist genau der Anteil aus der Batterie). Als zweite Sicherung führt die Steuerung geplante Wärme nicht aus, wenn derselbe Slot eine Entladung vorsieht.
- **Dieser Plan legte den Heizstab zugleich komplett lahm.** Weil der Slot Entladung ohne Netzeinspeisung vorsah, griff die Steuerung nicht ein („Entladung nur für den Hausverbrauch"), und der Wechselrichter lud im Automatikmodus die Batterie mit dem ganzen Überschuss. Damit gab es keine Einspeisung mehr, der Heizstab-Regler sah Netzbezug und blieb bei 0 — „Fahrplan: 3.4 kW Wärme — Netzbezug — Heizstab aus". Mit der Schranke entsteht diese Kombination nicht mehr.

## [2.1.1-dev24] - 2026-09-14

### Hinzugefügt

- **Der Einspeisetarif der Energie AG wird gelesen und hält sich selbst aktuell.** Neue Quellen der Standardvergütung: `energie_ag` (zuletzt veröffentlichter Monat) und `energie_ag_estimate` (laufender Monat, hochgerechnet). Die Energie AG rechnet „Team Sonne Float" nach einer veröffentlichten Formel — Referenzmarktwert Photovoltaik § 13 EAG minus 1,5 ct Abschlag —, und der Referenzmarktwert kommt von der E-Control, auf die auch das Preisblatt verweist. Gelesen wird zweimal täglich von dort, stündlich solange der fällige Monat fehlt; fällt die Quelle aus, bleibt der zuletzt gelesene Wert stehen. Beide Preisvarianten sind wählbar: „Team Sonne Float" (sinkt nie unter 0 ct) und „Team Sonne Loyal Float" (mindestens 2 ct, nur mit Stromliefervertrag bei der Energie AG Vertrieb) — im April 2026 war das der ganze Unterschied, 0,20 gegen 2,00 ct. Der Abschlag ist einstellbar, weil er VPI-wertgesichert ist. Die Rechnung wurde gegen alle zwölf Monate der Preisgrafik des Preisblatts geprüft und traf jeden auf 0,00 ct.
- **Hochrechnung für den laufenden Monat, ohne zusätzlichen Abruf.** Ein Monat erscheint erst Anfang des Folgemonats (August 2026 am 4. September) — die Quelle liefe also immer einen Monat hinterher. Der Rohwert der OeMAG-Hochrechnung IST dieser Referenzmarktwert, gerechnet nach derselben Vorschrift, nur vor Korridor und Ausgleichsenergie: `energie_ag_estimate` rechnet damit weiter und teilt sich den Abruf, statt dieselben Daten ein zweites Mal zu holen.

### Geändert

- **README und CHAMO.md beschreiben keinen Prototyp mehr** — und nennen wieder, was die Integration wirklich kann. Beide sprachen noch vom „Prototyp-Zweig"; das README kannte außerdem nur einen einzigen Wechselrichter (Huawei), obwohl sechs gesteuert werden, führte die Alterungskosten als „nicht einstellbar" (sie sind es seit 2.1.1-dev21 wieder), verschwieg Heizstab und Wallbox und versprach eine manuelle Wechselrichtersteuerung, die es nicht mehr gibt. CHAMO.md behauptete, nur Huawei werde gesteuert.

## [2.1.1-dev23] - 2026-09-14

### Behoben

- **Die Statuskarte zeigte Werte, die nie gleichzeitig galten.** PV, Batterie, Netz und Hausverbrauch werden gemeinsam alle 30 Sekunden berechnet, die Heizstab-Leistung dagegen alle 10 Sekunden per Push nachgereicht. In der Karte standen damit drei verschiedene Zeitstände nebeneinander, und die Bilanz ging nicht auf: An einer Anlage mit Heizstab in 72 % der Momente, in der Spitze um 5 kW — etwa PV 5,18 kW neben Batterie 1,77 + Netz 0,72 + Haus 0,00 + Heizstab 0,00 kW. Jeder einzelne Wert stimmte. Die Karte liest jetzt alle fünf Werte aus einem Messzeitpunkt (den Attributen des Hausverbrauch-Sensors, der sie in einem Zug liest).
- **Ein Hausverbrauch von 0,00 kW konnte eine stumme Begrenzung sein.** Die Formel PV − Batterie − Netz − Heizstab wird auf 0 begrenzt, weil es keine negative Hauslast gibt. Passten die Messwerte nicht zusammen, stand dort eine glatte Null, die wie ein Messwert aussah. Jetzt weist der Sensor aus, dass die Bilanz nicht aufgeht, und die Karte kennzeichnet den Wert.
- **Ein Mindest-Ladestand über 50 % wurde stumm gekappt.** Die Grenze soll nur verhindern, dass Boden und Deckel sich kreuzen, war aber auf den tiefstmöglichen Deckel (70 %) gerechnet und galt dann für jede Anlage. Wer bei Deckel 100 % einen Boden von 60 % einstellte, bekam 50 % — die Optimierung plante damit, die Grafik zeichnete sie, und das Eingabefeld zeigte weiter die eingetippten 60 %. Die Grenze richtet sich jetzt nach dem eingestellten Deckel (bei 100 % sind bis zu 80 % möglich), und das Feld zeigt wie das Maximum-Feld den wirksamen Wert samt seiner Obergrenze.
- **Die Warnung „zweite Steuerung am Ohmpilot" erschien nie im Protokoll.** Sie hing an einem Vorher/Nachher-Vergleich rund um die Prüfung — die Flanke entsteht aber durch Zeitablauf, und beide Seiten fragten dieselbe, schon vorgerückte Uhr. Die Anzeige in der Statuskarte war davon nicht betroffen.

### Geändert

- **Der Heizstab-Sollwert geht alle 20 statt alle 30 Sekunden an den Ohmpilot** und wird zusätzlich sofort nachgeschrieben, wenn das Gerät 0 W meldet, obwohl ein Sollwert ansteht. Der Watchdog des Ohmpilot schaltet nach 50 Sekunden ab; bei 30 Sekunden Takt genügte dafür ein einziger ausgefallener Schreibvorgang, und Schreiben wie Lesen teilen sich denselben Modbus-Lock.

### Hinzugefügt

- **Meldung, wenn der Heizstab weniger liefert als vorgegeben.** Bisher wurde nur der umgekehrte Fall erkannt. An einer Anlage fiel die gemessene Leistung bei unverändertem Sollwert von 2,62 kW minutenlang auf 0 und schoss danach auf 3,2 kW — 70-mal an einem Vormittag, die längste Phase 13 Minuten, ohne Schreibfehler und ohne jede Meldung. Bleibt die Ist-Leistung länger als zwei Minuten deutlich unter dem Sollwert, sagt es die Statuskarte, und das Protokoll zählt mit, wie oft das seit dem Start passiert ist.

## [2.1.1-dev22] - 2026-09-13

### Behoben

- **Nach jedem Speichern plante der Fahrplan bis zu 15 Minuten mit dem alten Verbrauchsprofil.** Jedes Speichern im Panel lädt die Integration neu. Dabei entsteht das Verbrauchsprofil aus den Statistiken, wie sie gerade dastehen — erst danach rechnet der Backfill sie aus den Quellsensoren neu. Die Schleife, die das Ergebnis nachladen sollte, brach ab, sobald überhaupt Daten da waren; dieser Zustand galt aber schon vom ersten Laden, und der Import über die Recorder-Queue war da noch gar nicht sichtbar. Bis zum nächsten Turnus (15 Minuten) rechnete der Fahrplan also mit Zahlen, die der Backfill gerade ersetzt hatte — und steuerte dabei echt. An einer Anlage standen so 43,3 statt 17,5 kWh Tagesverbrauch: Der Fahrplan sah keinen PV-Überschuss, bewertete die Batterie mit dem Bezugspreis statt der Einspeisevergütung und unterließ die ganze Nacht jede Entladung in die Gemeinschaft. Jetzt wird auf die Recorder-Queue gewartet und danach gezielt nachgeladen, bis sich die Werte tatsächlich geändert haben.

## [2.1.1-dev21] - 2026-09-13

### Geändert

- **Die Alterungskosten der Batterie sind im Expertenmodus wieder einstellbar.** Sie waren seit Ende August ausgeblendet und wirkten still mit ihrer Vorgabe von 1 ct/kWh. Bei knappen Preisabständen entscheidet aber allein dieser Wert, ob die Entladung in die Gemeinschaft überhaupt zustande kommt: Die Schwelle ist Einspeisevergütung plus Alterungskosten. An einer Anlage mit 9,0 ct Vergütung und 10,2 ct Nachtsatz der Gemeinschaft lagen so nur wenige Viertelstunden der Nacht über der Schwelle — mit niedrigeren Alterungskosten wäre es die halbe Nacht. Das Feld steht wieder bei den Kosten, Vorgabe unverändert 1 ct/kWh.

## [2.1.1-dev20] - 2026-09-13

### Behoben

- **SolaX: Ein abgesenkter Entladeboden konnte als Gerätegrenze durchgehen.** Dieselbe Konstruktion wie beim Fronius in der Vorversion, mit umgekehrter Wirkung: Für eine erzwungene Entladung senkt der Treiber den Entladeboden des Geräts ab, geschützt war das Zurücklesen bisher allein über ein Flag, das erst nach dem letzten Befehl gesetzt wird. Bricht etwas dazwischen ab, steht der abgesenkte Boden schon im Gerät — und der Fahrplan bekommt ihn als Gerätegrenze zurückgemeldet. Nicht ein Stillstand wäre die Folge, sondern dass der Wechselrichter im Automatikbetrieb tiefer entlädt als eingestellt. Jetzt gilt der gesicherte Vorwert unabhängig vom Flag, und eine gescheiterte Entladung schreibt ihn zurück.

## [2.1.1-dev19] - 2026-09-13

### Behoben

- **Eine angehobene Mindestreserve konnte die Batterie dauerhaft sperren.** Für eine erzwungene Entladung hebt der Treiber die Mindestreserve des Wechselrichters auf den Ziel-Ladestand — scheiterte die Entladung danach am Schreiben, blieb der angehobene Wert stehen, und der Fahrplan las ihn als Geräte-Reserve zurück. Auf einer Anlage standen so 78,1 % statt 10 % im Wechselrichter: Bei 84,3 % Ladestand blieb 1 kWh nutzbar statt 11,5, die Batterie stand die ganze Nacht still und das Haus kaufte Strom. Der gelesene Wert gilt jetzt nur noch dann als Geräte-Reserve, wenn wir sie nicht selbst angehoben haben; der gesicherte Vorwert wird nach einem Neustart auch aus dem Speicher geholt, und eine gescheiterte Entladung schreibt ihn zurück.

### Geändert

- **Die Willkommensseite nennt alle Wechselrichter.** Bei den Voraussetzungen fehlten Kostal Plenticore und SMA Smart Energy, bei den getesteten Setups Sigenergy SigenStor. Beide Listen sind jetzt vollständig, mit einem Satz zum Stand: Kostal und SMA werden gesteuert, sind aber im Feldtest; SolarEdge wird nur angezeigt.

## [2.1.1-dev18] - 2026-09-13

### Geändert

- **Ein abgelehnter Schreibversuch am Fronius sagt jetzt, was abgelehnt wurde.** Bisher stand nur „write error at register 40356 (value=64664)" im Protokoll — dass 40356 das Register `InWRte` ist und 64664 die Zweierkomplement-Darstellung von −872, also ein negativer Entlade-Sollwert, musste man sich ausrechnen. Die Meldung nennt jetzt Registernamen, vorzeichenbehafteten Wert und die Modbus-Ausnahme im Klartext.

### Dokumentation

- **Richtiggestellt, dass der Heizstab eine Variable im Optimierungsmodell ist.** Modul-Docstring und Entwicklerdoku behaupteten beide noch das Gegenteil; seit 2.1.1-dev2 hat das Modell eine Entscheidungsvariable, zwei Nebenbedingungen und einen Term in der Zielfunktion mehr. Die Entwicklerdoku weist jetzt ausdrücklich auf diese Abweichung vom Upstream-Modell hin.

## [2.1.1-dev17] - 2026-09-13

### Behoben

- **Der Fahrplan sparte die Pufferkapazität für den sonnigsten Tag auf, statt heute zu heizen.** Das Aufnahmebudget des Puffers war eine einzige Schranke über den ganzen 48-Stunden-Horizont — das Modell behandelte den Puffer damit wie einen Vorrat, der nur einmal gefüllt wird, und legte die Wärme dorthin, wo sie am wenigsten kostete. Auf einer Anlage fiel so von 18,4 geplanten Kilowattstunden keine einzige auf den laufenden Tag, während nachmittags eingespeist wurde. Rechnerisch stimmte das, praktisch nicht: Der Puffer kühlt über Nacht aus und wird leergezapft, der Wärmebedarf entsteht trotzdem und muss dann aus einer anderen Quelle gedeckt werden. Die Schranke gilt jetzt je Kalendertag — für heute aus der gemessenen Puffertemperatur, für die Folgetage als Annahme, die jeder neue Planlauf korrigiert.

## [2.1.1-dev16] - 2026-09-13

### Behoben

- **Das Netzverlustentgelt blieb nach dem Update auf null.** Bei Netz Oberösterreich standen 0,000 statt 0,528 ct: Der gespeicherte Tabellenstand stammte aus der Vorversion und kannte das Feld nicht — und weil er erst Stunden alt war, hielt die Tagesfrist genau den Abruf auf, der ihn ergänzt hätte. Ein Stand ohne die neuen Posten gilt jetzt als nicht geholt und wird beim nächsten Lauf vervollständigt. Zusätzlich fällt jeder Posten einzeln auf die eingebaute Kopie zurück: Kennt eine Tabelle den Arbeitspreis, aber nicht das Netzverlustentgelt, kommt dieser eine Wert aus dem Schnappschuss, statt den Bezugspreis zu niedrig zu rechnen.

## [2.1.1-dev15] - 2026-09-13

### Behoben

- **Geplante Wärme deckelte den Heizstab, auch wenn viel mehr Überschuss da war.** Sobald der Fahrplan Wärme vorsah, galt sein Wert als Obergrenze — selbst dann, wenn die Einspeisung am Limit klebte und der Wechselrichter die PV bereits beschnitt. Auf einer Anlage mit 4 kW Einspeisegrenze standen so 0,63 kW Wärme im Plan, und genau dort blieb der Sollwert stehen, während die restlichen Kilowatt abgeregelt wurden. Klebt die Einspeisung an der Grenze, ist der Planwert jetzt nur noch die Untergrenze: Die Prognose kannte den Überschuss nicht, die Messung schon. Bleibt die Einspeisung darunter, deckelt der Plan wie bisher.

### Hinzugefügt

- **Die Netzgebühr enthält jetzt alle vier Posten, die je Kilowattstunde anfallen.** Bisher zählte allein das Netznutzungsentgelt; auf einer Anlage in Oberösterreich fehlten dadurch rund 1,5 ct je Kilowattstunde, und der Fahrplan bewertete jede gespeicherte Kilowattstunde zu niedrig. Dazu kommen jetzt das **Netzverlustentgelt** (§ 6 derselben Verordnung, je Netzbereich), die **Elektrizitätsabgabe** (Elektrizitätsabgabegesetz — Regelsatz 1,5 ct aus § 4 Abs. 2, für 2026 auf 0,1 ct gesenkt laut § 7) und der **Erneuerbaren-Förderbeitrag** (jährliche Förderbeitragsverordnung, § 2). Alle drei kommen wie der Arbeitspreis täglich aus dem Rechtsinformationssystem; nichts davon ist eingetippt. Die Befristung der Elektrizitätsabgabe wird mitgelesen — am 1. Jänner 2027 fällt der Satz ohne Zutun auf den Regelsatz zurück. Gesenkt wird von SNAP und WiNAP weiterhin nur das Netznutzungsentgelt. Beträge je Zählpunkt statt je Kilowattstunde (Erneuerbaren-Pauschale, Messentgelt, Grundpreis) bleiben außen vor: Für den Wert einer gespeicherten Kilowattstunde zählen sie nicht.
- **Die Aufschlüsselung im Panel zeigt die ganze Rechnung.** Jeder Posten netto, die Summe, die Umsatzsteuer, der Bruttowert — dazu die Fenster von SNAP und WiNAP und die Herkunft jedes einzelnen Postens mit RIS-Link. Bei Handeingabe steht dort, dass nur die bundesweiten Abgaben dazukommen und das Netzverlustentgelt einen Netzbereich braucht.

### Geändert

- **Der Hilfetext beim Arbeitspreis sagt jetzt das Gegenteil von vorher:** Netzverlustentgelt und Abgaben nicht selbst dazurechnen — sie kommen aus der Verordnung. Wer sie bisher dem Arbeitspreis zugeschlagen hat, trägt sie jetzt doppelt und sollte das Feld auf den reinen Arbeitspreis des Lieferanten zurücksetzen.

## [2.1.1-dev14] - 2026-09-13

### Behoben

- **Der Fahrplan rechnete mit der PV-Prognose einer fremden Anlage, wenn zwei Solcast-Integrationen in derselben Instanz liefen.** Die Halbstundenwerte wurden über alle Sensoren mit dem Attribut `detailedForecast` gesammelt und je Zeitpunkt überschrieben — der zuletzt gelesene gewann. Betroffen war, wer eine zweite Anlage oder ein zweites Solcast-Konto in derselben Home-Assistant-Instanz betreibt; auf einer Anlage mit 15 kWp und 4 kW Einspeisegrenze rechnete der Plan dadurch mit 10,2 statt 23,6 kWh Tagesertrag, sah nie Überschuss, plante keine Wärme und ließ die PV am Einspeiselimit abregeln. Die Prognose kommt jetzt aus der Solcast-Installation, zu der die im Assistenten gewählten Prognose-Sensoren gehören. Lässt sich das nicht zuordnen, bleibt es bei der bisherigen Suche — kollidieren dabei zwei Quellen, steht das als Warnung im Protokoll.
- **Der Heizstab nahm sich an einer abgeregelten Anlage selbst aus dem Rennen.** Fiel die Einspeisung unter die Grenze, zog er die gesamte Lücke vom Sollwert ab — im selben Takt, in dem Guard 1 das Ladelimit nach derselben Lücke zurücknahm. Zusammen verschwand mehr Last, als fehlte: Die Einspeisung schoss über die Grenze, der Wechselrichter regelte ab, und im nächsten Takt klebte sie wieder am Limit. Der Heizstab pendelte so zwischen 0 und 2 kW und nahm im Mittel 0,97 statt der erlaubten 3,0 kW auf. Solange noch eingespeist wird, geht er jetzt nur anteilig zurück; bei Netzbezug bleibt es bei der vollen Lücke, sofort. Zusätzlich wartet die Rücknahme einen Takt, wenn gerade angehoben wurde — der Wechselrichter braucht 10 bis 30 Sekunden, um die PV nachzuführen, und die Lücke bis dahin ist keine.
- **Bei fast voller Batterie bekam der Heizstab weiterhin nur die Hälfte des Überschusses.** Der Anteil wuchs bis zum halbvollen Speicher und blieb dann stehen, sodass bei 94 % Ladestand noch immer 3 von 6 kW für die Batterie reserviert waren, während sie mit 0,7 kW lud und der Rest abgeregelt wurde. Jetzt wächst der Anteil bis zum vollen Speicher weiter, bis dem Heizstab alles zusteht.

### Hinzugefügt

- **Die Netzgebühr lässt sich aufklappen und zeigt, woraus sie sich zusammensetzt.** Arbeitspreis der Netzebene 7 netto, die Umsatzsteuer als eigene Zeile, der Bruttowert, mit dem der Fahrplan rechnet, darunter SNAP und WiNAP jeweils netto wie brutto — dazu die Fundstelle in der Verordnung, der Stand des Satzes und ob er frisch aus dem Rechtsinformationssystem stammt oder aus der eingebauten Kopie, mit Link. Bei Handeingabe steht dort, dass aus der Verordnung nur der pauschale SNAP-Abschlag kommt und es keinen WiNAP gibt.

## [2.1.1-dev13] - 2026-09-12

### Hinzugefügt

- **Die Netzgebühr kommt aus der Verordnung — man wählt nur den Netzbereich.** Das Netznutzungsentgelt legt die E-Control per Verordnung fest, und alle Netzbetreiber eines Netzbereichs verrechnen denselben Satz. Statt den Wert aus dem Preisblatt abzutippen, wählt man jetzt einen der 14 Netzbereiche (Anlage I zum Elektrizitätswirtschaftsgesetz, beschriftet mit dem jeweiligen Netzbetreiber); die Integration holt den Arbeitspreis der Netzebene 7 für Haushalte samt den zeitvariablen Sätzen täglich aus dem Rechtsinformationssystem des Bundes, rechnet die Mehrwertsteuer dazu und zeigt Satz, Stand und Herkunft im Panel an. Für Sonderfälle bleibt „Von Hand eintragen". Fällt der Abruf aus, gilt die zuletzt gelesene Tabelle, und vor dem ersten Abruf eine eingebaute Kopie der Verordnung — der Fahrplan steht nie ohne Netzgebühr da.
- **Der Winter-Nieder-Arbeitspreis (WiNAP) ist vorbereitet.** Ab 1. Jänner 2027 ersetzt die Tarifverordnung zur neuen Grundsatzverordnung die heutige Systemnutzungsentgelte-Verordnung; sie bringt neben dem SNAP ein zweites verbilligtes Fenster: 1. Oktober bis 31. März, 22 bis 4 Uhr des Folgetags. Der Fahrplan rechnet damit, sobald die Verordnung den Satz nennt — der Tabellenleser sucht die Spalten nach Namen und kommt mit beiden Verordnungen zurecht. Bis dahin bleibt das Fenster still, weil es in der geltenden Verordnung keinen WiNAP-Satz gibt. Am Saisonrand zählt der Beginn der Nacht: Die Nacht vom 31. März auf den 1. April gehört noch dazu, die Stunden vor 4 Uhr am 1. Oktober noch nicht.

### Geändert

- **Bezugspreis in zwei Teilen: Arbeitspreis + Netzgebühr, zeitvariable Sätze als Haken.** Bisher stand ein Gesamtpreis im Feld, und wer den SNAP nutzt, musste sich den Sommer-Mittagspreis selbst ausrechnen und in ein zweites Feld tippen. Jetzt trägt man nur noch den Arbeitspreis des Lieferanten ein (inklusive Mehrwertsteuer), wählt den Netzbereich und setzt den Haken „Zeitvariable Netzentgelte". Der Bezugspreis ergibt sich als Summe und steht live unter den Feldern, mit den Preisen der beiden Fenster darunter. Ohne Netzgebühr bleibt der Haken wirkungslos, das Panel sagt es dazu. Bestehende Einstellungen werden umgerechnet (Migration v28): Der alte Gesamtpreis wird zum Arbeitspreis; war ein SNAP-Preis eingetragen, wird daraus die Netzgebühr zurückgerechnet und als Handeingabe hinterlegt, sodass Gesamt- und SNAP-Preis exakt gleich bleiben — den Netzbereich wählt man, wenn man mag. Die Telemetrie meldet den Bezugspreis weiter als einen Gesamtwert und zusätzlich die Teile samt Netzbereich.

### Entfernt

- **Der Bezugspreis für die Nacht samt Zeitfenster** aus 2.1.1-dev8. Ein frei eingestellter zweiter Preis für die Nacht wird nicht gebraucht (Nutzerentscheid 12.09.2026) — die Preisunterschiede, auf die der Fahrplan reagiert, stehen in der Verordnung und heißen SNAP und WiNAP. Gespeicherte Nachtpreise werden bei der Migration entfernt.

## [2.1.1-dev12] - 2026-09-11

### Hinzugefügt

- **SMA Smart Energy / Sunny Boy Storage wird jetzt vom Fahrplan gesteuert (Beta).** Wie Kostal zwei Versionen zuvor: Der Treiber konnte längst schreiben (Ladeblockierung, Netz-Sollwert und Stopp sind am Gerät verifiziert), es fehlte die Schnittstelle zum Fahrplan-Executor. Das wirksame Ladelimit kommt aus dem zuletzt geschriebenen CmpBMS-Block — bewusst nicht aus dem Register, denn ohne aktiven Block läuft das interne Management, und was dann in 40795 steht, sagt nichts über eine Begrenzung aus. Die Steuerwerte-Ansicht zeigt Betriebsart, beide Leistungsgrenzen und den Netz-Sollwert mit Richtung. Damit stehen Fronius, Huawei, Kostal, Sigenergy, SMA und SolaX gleichrangig nebeneinander; nur SolarEdge bleibt im Anzeigemodus.
- **Die Steuerung unterscheidet jetzt Batterie- und Netz-Sollwert.** Fronius, Huawei und Kostal bekommen gesagt, mit wie viel die Batterie entladen soll — davon deckt das Gerät zuerst das Haus. Der SMA bekommt gesagt, wie viel ins Netz gehen soll, und legt die Hauslast selbst obendrauf. Hätte die Entlade-Nachführung ihm wie bisher „Plan + Hauslast" geschickt, wäre die Hauslast doppelt gezählt worden. Ein neues Treiber-Merkmal (`discharge_is_grid_setpoint`) sagt dem Executor, welche Art er vor sich hat; beim Netz-Sollwert gibt er die geplante Einspeisung vor und senkt sie um das Fehlende, wenn die Batterie für Haus plus Einspeisung nicht reicht. Ob überhaupt entladen werden muss, entscheidet in beiden Fällen der Bedarf der Batterie — deckt die PV den Plan, wird auch kein Netz-Sollwert erzwungen, der den Anschlusspunkt auf genau diesen Export zwänge.

## [2.1.1-dev11] - 2026-09-11

### Behoben

- **Ein Fahrplan ohne Lösung nennt jetzt den Grund.** Fand der Solver keine optimale Lösung, standen in den Variablen keine Werte, und die Ergebnistabelle scheiterte an „None − None" — im Panel stand ein `TypeError`, der nichts erklärte. Jetzt wird der Solver-Status direkt nach dem Optimieren geprüft und als Fehler ausgewiesen („Optimierung ohne Lösung — Solver-Status: infeasible").

### Entfernt

- **Reste des Vorrang-Schalters aus 2.1.1-dev5:** die Wartemethode für Guard 1 im Executor, die Vorgabe des Schalters und ein Import im Heizstab-Controller. Der Konfigurationsschlüssel selbst bleibt liegen, damit gespeicherte Einstellungen nicht stolpern.
- **Toter Code ohne Aufrufer:** `mit_deckel` in der Preisfunktion (der Deckel wird seit dem Spotpreis slotweise in `HAConfig.feedin_price` gesetzt), ein Sortierhelfer in der Bilanz, eine Auswahlmethode im aWATTar-Parser, Lesezähler im Ohmpilot-Treiber, die nie jemand las, und ein Sigenergy-Attribut, das nur gesetzt wurde. Dazu drei unbenutzte Importe und ein in `__init__.py` nur zur Typprüfung importierter Name, der in Signaturen stand.
- **Panel:** das Flag `KOSTAL_UI_ENABLED` — seit 2.1.1-dev9 ohne Funktion, die Auswahl folgt allein `SCHEDULE_CONTROL_INVERTERS`.

### Geändert

- **Doku auf den Stand des Codes gebracht.** `CLAUDE.md`, `README.md`, `docs/README.md` und `docs/wechselrichter-status.md` nannten Kostal noch als stillgelegt, beschrieben den Heizstab als reine Abregelungs-Senke „nach Messung, nicht nach Plan" und kannten den Vorrang-Schalter samt Zusatzwärme-Schwelle noch. Der Heizstab-Guide führte den Schalter in der Konfigurationstabelle, aber weder Puffervolumen noch Sperr-Entität. Die Hilfetexte zur Mindesttemperatur und zur Überschussteilung im Panel erklären jetzt, dass geplante Wärme aus dem Fahrplan kommt.

## [2.1.1-dev10] - 2026-09-11

### Hinzugefügt

- **Sommer-Nieder-Arbeitspreis (SNAP) als eigenes Preisfenster.** In Österreich senkt der SNAP seit 1. April 2026 das Netznutzungsentgelt auf der Netzebene 7 um 20 % — vom 1. April bis 30. September täglich zwischen 10 und 16 Uhr (SNE-V 2018 idF Novelle 2026, § 2 Abs. 1 Z 9 und § 5 Abs. 1b). Das neue Feld „Bezugspreis im Sommer mittags" nimmt den Preis auf, der in diesem Fenster gilt; Zeitraum und Uhrzeit stehen in der Verordnung und sind deshalb fest verdrahtet statt einstellbar. Der Preis wirkt wie die übrigen: als Zeitreihe im Optimierungsmodell, slotweise in der Gewinnrechnung und eingefroren in der Tagesbilanz. Überschneidet sich das Fenster mit einem ungewöhnlich gesetzten Nachtfenster, gewinnt die Verordnung. Leeres Feld oder eine 0 heißen weiterhin „gibt es nicht".

## [2.1.1-dev9] - 2026-09-11

### Hinzugefügt

- **Der Kostal Plenticore wird jetzt vom Fahrplan gesteuert (Beta).** Bisher lief er im Anzeigemodus mit: Der Optimierungsplan wurde gerechnet, aber nie ausgeführt. Der Treiber selbst konnte längst schreiben — es fehlte die Schnittstelle, über die der Fahrplan-Executor einen Wechselrichter stellt. Sie ist jetzt da: Das wirksame Ladelimit kommt aus Register 1038, die Hardware-Grenzen für Lade- und Entladeleistung lernt der Treiber aus ungestörten Lesevorgängen (sein eigenes gesetztes Limit zählt ausdrücklich nicht als Gerätegrenze, sonst käme die Ladelimit-Anhebung nie wieder darüber hinaus), und die Steuerwerte-Ansicht im Panel zeigt die drei Register direkt an. Damit stehen Kostal, Fronius, Huawei, Sigenergy und SolaX gleichrangig nebeneinander.
- **Selbstprüfung der Register-Kodierung.** Für den Blockierwert 0 W sind Float32 und U32 bitgleich, ein Teil-Ladelimit unterscheidet sie — und genau solche Teil-Limits schreibt der Fahrplan ständig. Der Treiber liest deshalb den ersten geschriebenen Teilwert einmal zurück: Weicht er um mehr als 10 % (mindestens 100 W) ab, steht eine Warnung im Protokoll, statt dass die Anlage still mit einem unsinnigen Limit lädt. Der Schreibvorgang gilt trotzdem als erfolgreich — die Abweichung kann auch eine geräteeigene Deckelung sein.

## [2.1.1-dev8] - 2026-09-11

### Hinzugefügt

- **Zweiter Bezugspreis für die Nacht, mit eigenem Zeitfenster.** Bisher rechnete der Fahrplan rund um die Uhr mit einem einzigen Bezugspreis. Wer nachts weniger zahlt — durch einen Doppeltarif beim Netzentgelt (in Österreich DTAP/DNAP, 06–22 und 22–06 Uhr laut Systemnutzungsentgelte-Verordnung) oder einen Energievertrag mit Nachtsatz —, trägt den zweiten Preis jetzt ein; das Fenster ist frei einstellbar und unabhängig vom Nachtfenster der Einspeisung, weil Netz- und Energievertrag selten dieselben Stunden teilen. Der Preis wirkt überall gleich: Das Optimierungsmodell bekommt ihn als Zeitreihe statt als einzelnen Wert, die Gewinnrechnung bewertet jeden Slot mit dem Preis seiner Stunde, und die Tagesbilanz friert ihn zum Zeitpunkt der Messung ein. Ein leeres Feld heißt weiterhin „ein Preis rund um die Uhr" — ausdrücklich auch eine eingetragene Null, denn sonst lüde das Modell die Batterie jede Nacht gratis aus dem Netz.

## [2.1.1-dev7] - 2026-09-11

### Behoben

- **Der Heizstab führt den Optimierungsplan jetzt aus.** Seit 2.1.1-dev2 rechnet das Modell die Wärme mit ihrem Wärmewert und plant deshalb Heizen statt Einspeisen, sobald die Wärme mehr bringt — die Steuerung hat davon aber nie erfahren. Sie regelte weiter allein gegen die Einspeisegrenze: Nur was der Wechselrichter ohnehin abgeregelt hätte, ging in den Puffer. An einer Anlage mit 18,5 ct Wärmewert und 8,2 ct Einspeisung plante der Fahrplan 11,4 kWh Wärme für den nächsten Tag, während der Heizstab nachmittags bei voller Batterie und 2 kW Einspeisung ausblieb. Jetzt ist die geplante Leistung die Vorgabe: Geregelt wird auf „Einspeisung ≈ 0", gedeckelt auf den Planwert. Die Prognose sagt, wie viel erlaubt ist, die Messung, wie viel da ist — liefert die PV weniger als vorhergesagt, fällt der Sollwert von selbst zurück, statt Netzstrom zu verheizen. Ein veralteter Plan zählt nicht (dieselbe Frischeprüfung wie beim Wechselrichter), und ohne geplante Wärme greift weiter die Regel an der Einspeisegrenze für Überschuss, den keine Prognose kannte.

### Geändert

- **Der Optimierungsgewinn zählt nur noch die nächsten 24 Stunden.** Gerechnet und gezeichnet wird weiterhin der ganze Horizont — der Plan braucht die zweite Nacht, um heute richtig zu entscheiden. Der ausgewiesene Betrag stand aber für 48 Stunden, und je weiter hinten ein Slot liegt, desto mehr ist sein Geldwert Prognose statt Plan. Der Vergleichsbetrieb für die Bewertung wird eigens gerechnet und auf den Plan-Ladestand am 24-Stunden-Schnitt festgelegt: Nur mit gleichem Endstand kürzt sich der Randeffekt heraus, den das Festlegen des Endstands gerade beseitigen soll.
- **Wärme im Puffer zählt immer zum Wärmewert.** Die „Temperatur der anderen Heizquelle" ist entfallen und mit ihr die Trennung in Ersatz- und Zusatzwärme. Sie hat sich gegen den Plan gestellt: Das Optimierungsmodell bewertete geplante Wärme mit dem vollen Wärmewert und heizte deshalb, während dieselbe Kilowattstunde in der Geld-Anzeige mit null Euro verbucht wurde, sobald der Puffer über der Schwelle lag. Jetzt gilt eine Regel für beide Seiten. Die Obergrenze ist allein die Maximaltemperatur. Der alte Konfigurationsschlüssel bleibt liegen und wird nur nicht mehr gelesen.

### Entfernt

- **Die Zeile „davon durch die Optimierung" in der Karte „Was deine PV bringt".** Die Karte zeigt jetzt nur noch gemessene Beträge; der Optimierungsvorteil war dort eine Rechnung gegen einen simulierten Betrieb und las sich neben drei gemessenen Zahlen wie eine vierte. Vorausgeschaut wird weiterhin in der Karte „Optimierungsgewinn", und die Sensoren „Ersparnis durch Optimierung" gibt es unverändert.

## [2.1.1-dev5] - 2026-09-11

### Entfernt

- **Der Schalter „Überschuss zuerst in den Heizstab" ist entfallen.** Die geteilte Aufteilung nach Ladestand gilt jetzt immer: Unter 20 % bekommt die Batterie den ganzen Überschuss, ab 50 % teilen sich beide hälftig, dazwischen gleitend. Unter der Mindesttemperatur hat der Heizstab davon unabhängig Vorrang mit voller Leistung. Damit fällt auch das Warten weg — bisher hielt Guard 1 das Ladelimit der Batterie zurück, solange der Heizstab noch aufnehmen konnte. An seine Stelle tritt die Karte mit der Erklärung, wie geteilt wird. Gespeicherte Konfigurationen stolpern nicht: Der alte Schlüssel bleibt liegen und wird nur nicht mehr gelesen.

## [2.1.1-dev4] - 2026-09-11

### Geändert

- **Ohne Heizstab-Vorrang teilen sich Batterie und Heizstab den Überschuss, statt nacheinander dranzukommen.** Bisher hieß „Überschuss zuerst in den Heizstab: aus" strikt „erst die Batterie, dann der Heizstab" — der Heizstab wartete, bis das Ladelimit am Hardware-Maximum stand. Jetzt regeln beide gleichzeitig hoch, und der Anteil des Heizstabs hängt vom Ladestand ab: Unter 20 % bekommt die Batterie alles, ab 50 % ist es die Hälfte, dazwischen gleitend. Das alte Verhalten steckt darin — bei fast leerer Batterie ist der Anteil des Heizstabs null —, aber es kippt nicht mehr abrupt. Unter der Mindesttemperatur hat der Heizstab davon unabhängig Vorrang und volle Leistung.

## [2.1.1-dev3] - 2026-09-11

### Geändert

- **Der Mindest-Ladestand lässt sich jetzt bis 50 % stellen** (vorher 30 %). Die alte Grenze war mit „darüber bliebe zu wenig für eine Nacht" begründet — das ist aber eine Frage der Anlagengröße und nicht des Prinzips: Wer 40 kWh Speicher hat, trägt jede Nacht auch mit der Hälfte im Speicher. Geblieben ist die Grenze nur, damit Mindest- und Maximum-Ladestand sich nie kreuzen können; zwischen beiden bleiben mindestens 20 Prozentpunkte nutzbarer Bereich.

## [2.1.1-dev2] - 2026-09-11

### Hinzugefügt

- **Der Optimierungsplan rechnet den Heizstab jetzt mit, statt ihm nur Reste zu lassen.** Bisher war abgeregelte Energie dem Modell nichts wert — der Heizstab bekam hinterher zugeteilt, was ohnehin übrig blieb. Dadurch konnte der Plan abends die Batterie ins Netz entladen, obwohl dieselbe Kilowattstunde am nächsten Tag im Warmwasserpuffer deutlich mehr gebracht hätte. Jetzt steht die Wärme mit ihrem Wärmewert in der Rechnung: Bei 18 ct Wärmewert und 9,7 ct Einspeisung bleibt die Energie im Speicher, weil die Wärme mehr bringt. Ist der Puffer dagegen schon warm, schrumpft der Spielraum gegen null und die Abendentladung findet wieder statt — ohne Schalter, ohne Regel.
- **Neues Feld „Puffervolumen" (Liter).** Daraus und aus der gemessenen Puffertemperatur ergibt sich, wie viel Wärme noch hineinpasst (1,163 Wh je Liter und Grad). Bei Schichtspeichern nur den Teil angeben, den der Heizstab tatsächlich erwärmt. Leer = der Heizstab bekommt wie bisher nur, was abgeregelt würde.
- **Neues Feld „Heizstab sperren, solange diese Entität eingeschaltet ist".** Für eine zweite Wärmequelle — Holzvergaser, Kessel, Wärmepumpe —, die den Puffer selbst heizt. Solange sie „ein" meldet, bleibt der Heizstab aus, und der Plan rechnet nicht mit ihm. Die Sperre greift sofort, noch vor der Mindesttemperatur. Ist die Entität nicht erreichbar, gilt der Heizstab als frei: Ein ausgefallener Sensor soll ihn nicht unbemerkt wochenlang stilllegen.

### Hinweise

- **Ohne Heizstab ändert sich nichts.** Das Optimierungsmodell wird nur erweitert, wenn Heizstab-Leistung, Wärmewert und Puffervolumen zusammen gesetzt sind. Fehlt eines davon, ist der Fahrplan Zeile für Zeile derselbe wie vorher — ein Regressionstest hält das fest.
- Wer keinen Wärmewert angibt, sagt damit „die Wärme ist mir nichts wert": Dann bleibt es beim bisherigen Verhalten, der Heizstab nimmt nur abgeregelten Überschuss.

## [2.1.1-dev1] - 2026-09-11

### Behoben

- **Sigenergy: Das Ladelimit lud die Batterie aus dem Netz.** Um ein Limit zu setzen, schaltete der Treiber in den Modus „Command Charging (PV First)". Der ist aber ein Ladebefehl, kein Limit — „PV First" heißt nur: PV zuerst nehmen, den Rest aus dem Netz. An einer Anlage lief das am 11. September von 06:35 bis 09:15 bei einer PV-Leistung von 0,00 kW: Die Batterie stieg von 8,5 % auf 22 %, 5,35 kWh kamen aus dem Netz, und im Panel stand die ganze Zeit „Laden begrenzt auf 3,8 kW". Aus „höchstens X laden" war „genau X laden, notfalls aus dem Netz" geworden. Das Limit wird jetzt im Eigenverbrauchsmodus gesetzt, in dem kein Netzbezug entstehen kann. Sollte das Register auf älterer Firmware dort nicht greifen, bleibt das Limit wirkungslos und die Anlage lädt mit Überschuss weiter — harmlos, verglichen mit gekauftem Strom.

### Geändert

- **Heizstab und Wallbox sind als BETA gekennzeichnet.** Beide funktionieren, sind aber erst an einzelnen Anlagen erprobt. Das Abzeichen steht an den Überschriften der jeweiligen Einstellungskarten.
- **Der Heizstab-Tab erscheint nur noch im Expertenmodus.** Ein Heizstab ist die Ausnahme, nicht die Regel — im Einrichtungsassistenten stand er ohnehin nie, jetzt bleibt er auch in den Einstellungen unsichtbar, solange man ihn nicht sucht. Wer den Expertenmodus abschaltet, während er im Heizstab-Tab steht, landet auf „Tarife" statt auf einer Seite ohne Reiter.
- **Heizstab- und Wallbox-Zweig sind zusammengeführt.** Beide Funktionen stecken ab dieser Version in derselben Ausgabe.

## [2.1.0-ambibox3] - 2026-09-10

### Geändert

- **Das Auto steht jetzt in der Statuskarte, nicht mehr in einer eigenen Karte.** Es gehört zum aktuellen Zustand der Anlage — Ladestand, Richtung, Leistung und Zielladestand stehen dort in einer Zeile unter den Steuerungsangaben, samt schmalem Ladestandsbalken.
- **Die Anzeige läuft von selbst mit.** Sie liest die Auto-Sensoren statt einmalig einen WebSocket-Befehl; die schreibt der Controller mit jedem Lesevorgang fort (alle 15 s), und das Panel hängt an deren Zustandsmeldungen. Vorher aktualisierte sich die Karte nur im Takt des Steuerungslaufs.

### Hinzugefügt

- **Laden und Entladen von Hand starten** (Statuskarte, nur im Expertenmodus): Leistung und Laufzeit wählen, dann „Laden" oder „Entladen". Der Sollwert wird laufend nachgeschrieben und endet nach der eingestellten Zeit von selbst; „Stoppen" gibt die Wallbox sofort wieder frei. Der Optimierungsplan steuert die Wallbox weiterhin nicht — dieser Weg ist zum Ausprobieren am Gerät gedacht.
- **Vorzeichen des Leistungssollwerts einstellbar** (Wallbox-Einstellungen). Welche Richtung die Ambibox als Laden versteht, steht in keiner Unterlage; die Vorgabe folgt der einzigen bekannten fremden Umsetzung. Lädt das Auto in die falsche Richtung oder gar nicht, kostet die Korrektur eine Einstellung statt eines neuen Releases.

### Hinweise

- Der Handbetrieb wird abgelehnt, wenn kein Fahrzeug angesteckt ist, die Wallbox das Fahrzeug als nicht steuerbar meldet oder für das Rückspeisen das nötige Protokoll (ISO 15118-20) fehlt — mit einer Meldung, die den Grund nennt. Beim Beenden der Integration wird ein laufender Handbetrieb gestoppt.

## [2.1.0-ambibox2] - 2026-09-10

### Behoben

- **Die Wallbox ließ sich nicht einrichten.** Nach der Auswahl „Ambibox" erschien kein Feld für die IP-Adresse — das Panel zeichnete die Karte nach dem Umschalten nicht neu, und ohne Adresse, Port, Unit-ID und Ladepunkt war die Anbindung gar nicht zu konfigurieren.
- **Fehlende Adresse wird jetzt am Formular gemeldet.** Bisher kam die Meldung erst beim Speichern aus dem Backend; jetzt steht die Lücke wie bei den anderen Pflichtfeldern in der Liste über dem Speichern-Knopf.

## [2.1.0-ambibox] - 2026-09-10

### Hinzugefügt

- **Das angesteckte Auto wird angezeigt.** Neue Karte „Auto" im Dashboard: Ladestand als Balken samt Energie im Akku, Ladeleistung mit Richtung, Zustand der Ladesitzung, Zielladestand, Zeit bis zur Abfahrt, Ladeprotokoll und Störungen der Wallbox. Sie erscheint nur, wenn eine Wallbox eingerichtet ist, und sagt es deutlich, wenn keine erreichbar ist oder kein Fahrzeug hängt.
- **Wallbox-Einstellungen (Einstellungen → Anlage, nur im Expertenmodus).** Auswahl des Typs — vorerst nur Ambibox (ambiCHARGE) —, dazu Adresse, Modbus-Port, Unit-ID und Ladepunkt sowie ein Verbindungstest, der einmal liest und zeigt, was dabei herauskommt. Bewusst nicht im Einrichtungsassistenten: Das Auto ist Zubehör, keine Voraussetzung für den Fahrplan.
- **Vier neue Sensoren mit eingerichteter Wallbox:** Auto Status, Auto Ladestand, Auto Ladeleistung und Auto Energie Ladesitzung. Sie stehen auf „nicht verfügbar", solange die Wallbox nicht antwortet — der zuletzt gelesene Ladestand eines längst weggefahrenen Autos wäre schlimmer als gar kein Wert.

### Hinweise

- **Gelesen wird nur.** Laden und Entladen des Autos steuert die Optimierung noch nicht. Drei Fragen sind dafür offen, die das Herstellerdokument nicht beantwortet: Wie lange ein Leistungssollwert ohne Nachschreiben gilt (Watchdog), mit welchem Vorzeichen geladen wird, und was passiert, wenn die Ambibox gleichzeitig selbst regelt. Die Anzeige umgeht die Vorzeichenfrage, indem sie die Richtung aus dem Batteriezustand der Wallbox nimmt statt aus dem Vorzeichen der Leistung.
## [2.1.0-heizstab5] - 2026-09-10

### Hinzugefügt

- **Die Statuskarte meldet jetzt, wenn der Heizstab der Vorgabe nicht folgt.** An einer Anlage lief der Heizstab mit 2,4 kW, während das Panel „Heizstab aus" anzeigte — und es hatte recht: Der Sollwert stand auf 0, wurde alle 30 Sekunden geschrieben und kam auch am Gerät an. Nur überschrieb die Vorgänger-Integration ihn im Sekundentakt wieder. Der Ohmpilot kennt keine Zugriffsrechte: Wer zuletzt schreibt, gewinnt. Sichtbar war der Konflikt nur als Sägezahn in der gemessenen Leistung, im Takt unserer eigenen Schreibvorgänge. Zieht der Heizstab jetzt länger als drei Minuten deutlich mehr, als vorgegeben ist, steht das als Warnung in der Statuskarte, samt Hinweis auf die möglichen Verursacher (alte Automatisierung, zweite Integration, nicht gelöste Kopplung zum Gen24) und darauf, dass in diesem Zustand weder die Maximaltemperatur noch der Schutz vor dem Verheizen von Batteriestrom greift. Der Zustand steht auch als Attribut `fremdsteuerung` am Sensor „Heizstab Sollwert".

## [2.1.0-heizstab4] - 2026-09-10

### Hinzugefügt

- **Der Heizstab steht jetzt auch in der Statuskarte.** Bisher tauchte er nur im Optimierungsplan und in den Detailzeilen auf — die Werteliste und das Energieflussdiagramm oben kannten ihn nicht. Das war nicht nur eine Lücke, sondern eine falsche Bilanz: Der Sensor „Hausverbrauch" rechnet den Heizstab heraus, seine Leistung fehlte im Bild also komplett, und die PV-Aufteilung ging um genau diesen Betrag nicht auf. Die Werteliste hat nun eine Kachel „Heizstab" mit Leistung und Wassertemperatur, das Flussdiagramm einen eigenen Kasten neben dem Haus samt der Linie, über die er seine Energie bekommt — gelb aus der PV, rot aus dem Netz beim Komfortheizen unter der Mindesttemperatur. Antwortet der Ohmpilot nicht, steht ein Gedankenstrich statt einer 0: nichts zu wissen ist nicht dasselbe wie zu wissen, dass er aus ist. Ohne konfigurierten Heizstab sieht die Karte unverändert aus.

## [2.1.0-heizstab3] - 2026-09-10

### Behoben

- **Eine URL im Feld „Adresse des Ohmpilot“ verhinderte jede Verbindung.** Der Ohmpilot hat ein Webinterface, also liegt es nahe, dessen Adresse einzutragen — an einer Anlage stand `http://192.168.100.58/`, und der Treiber scheiterte bei jedem Versuch mit einer Meldung, die wie ein Netzwerkproblem aussah. Der Heizstab heizte nie, ohne dass es jemand als Konfigurationsfehler erkennen konnte. Jetzt werden Schema, Pfad, Zugangsdaten und Port-Anhang beim Speichern und beim Verbinden abgeschält — bestehende Konfigurationen laufen ohne erneutes Speichern.
- **Die Karte „Gesetzte Steuerwerte“ zieht mit jedem Steuerungslauf nach** (aus 2.1.0-dev5). Bisher war sie eine Momentaufnahme vom Öffnen des Dashboards und widersprach nach einem Moduswechsel minutenlang der Statuskarte darüber.

### Geändert

- **Die Heizstab-Kennzahl im Optimierungsplan ist kurz, die Erklärung steckt im Info-Symbol.** Unter der Legende steht „Heizstab im Plan: x kWh“ bzw. „kein Überschuss“; warum, sagt der Tooltip.

## [2.1.0-heizstab2] - 2026-09-10

### Geändert

- **Der Heizstab ist im Optimierungsplan immer sichtbar, sobald er konfiguriert ist.** Bisher erschien die Serie „Heizstab geplant“ nur, wenn der Plan in den nächsten 48 Stunden tatsächlich Überschuss über der Einspeisegrenze sah — ohne solchen Überschuss zeigte die Karte nichts, und man konnte nicht erkennen, ob der Heizstab überhaupt mitgedacht wird. Jetzt steht unter der Legende eine Kennzahl: die geplante Wärme in kWh, oder „kein Überschuss“ mit dem Hinweis, dass die Steuerung trotzdem nach der Messung heizt, sobald die Einspeisung real an der Grenze klebt.
- **Warnung im Heizstab-Tab ohne Einspeisegrenze.** Der Heizstab nimmt nur, was über die Einspeisegrenze hinausgeht; ist unter „Anlage“ keine konfiguriert, gilt die AC-Grenzleistung minus 0,5 kW, und er startet praktisch nie. Der Tab sagt das jetzt deutlich.

## [2.1.0-heizstab1] - 2026-09-10

> Vorabversion auf dem Branch `feature/heizstab` — der Heizstab ist gebaut und getestet, aber noch nicht an einer Anlage im Feld nachgewiesen. Ohne konfigurierten Heizstab verhält sich diese Version wie 2.1.0-dev4.

### Hinzugefügt

- **Heizstab (Fronius Ohmpilot) als Senke für Überschuss.** Eine bewusst groß gebaute Anlage erzeugt an guten Tagen mehr, als Batterie, Haus und Einspeisegrenze aufnehmen — bisher hat der Wechselrichter den Rest abgeregelt. Jetzt steuert die Optimierung einen Ohmpilot direkt per Modbus TCP und gibt ihm genau diesen Überschuss: Klebt die gemessene Einspeisung an der Grenze, bekommt der Heizstab alle 30 Sekunden 0,5 kW mehr; fällt sie darunter, gibt er die Lücke in einem Schritt zurück, bei Netzbezug sofort alles. Während einer Entladung ins Netz, im Modus Aus und in der Startphase steht er auf 0 — Einspeisung an die Gemeinschaft wird nie weggeheizt, und aus der Batterie wird nie geheizt. Einstellungen unter „Anlage → Heizstab": Adresse und Port des Ohmpilot, Leistung des Heizstabs, Maximaltemperatur (bis hierher wird geheizt, 3 K Hysterese), Mindesttemperatur (darunter Vorrang vor der Einspeisung: aller PV-Überschuss, aber kein Netz- und kein Batteriestrom), der eigene Schalter „auch aus dem Netz heizen" (Vorgabe aus — eingeschaltet volle Leistung unter der Mindesttemperatur und keine Entladung ins Netz, solange das dauert), die Reihenfolge „Überschuss zuerst in den Heizstab" (sonst zuerst die Batterie) und ein Wärmewert in ct/kWh. Voraussetzung: der Ohmpilot ist vom Gen24 entkoppelt — dessen eigenes Energiemanagement regelt die Einspeisung auf null. Anleitung „Heizstab" im Panel und in `docs/guides/`.
- **Vier neue Sensoren mit konfiguriertem Heizstab:** „Heizstab Leistung", „Heizstab Temperatur", „Heizstab Sollwert" (samt Begründung als Attribut) und „Heizstab Energie heute" (seit 04:00, wie die Bilanz). Der Optimierungsplan zeigt die geplante Heizstab-Leistung als rote gestrichelte Linie — das, was das Modell sonst abregeln müsste. Die Statuskarte nennt Sollwert, Ist-Leistung und Wassertemperatur; die Steuerwerte-Ansicht führt den Heizstab mit auf.
- **Wärme in Bilanz und Gewinnkarte.** „Ersparnis durch PV" zählt die aus PV geheizte Energie zum Wärmewert, die Gewinnkarte bewertet Plan und Standardbetrieb mit derselben Regel (auch der Standardbetrieb gibt dem Heizstab, was er abregeln würde). Ohne Wärmewert wird die Energie gezählt, aber nicht bewertet.
- **Ersatzwärme und Zusatzwärme.** Wer eine zweite Heizquelle hat, die den Puffer nur bis zu einer Temperatur heizt (Fernwärme bis 55 °C), trägt diese unter „Temperatur der anderen Heizquelle" ein. Wärme bis dorthin ersetzt die andere Quelle und zählt zum Wärmewert; Wärme darüber ist Zusatzwärme — der Sensor „Heizstab Energie heute" weist beides getrennt aus, die Bilanzkarte zeigt „davon Zusatzwärme", bewertet wird nur die Ersatzwärme. Leer = keine Unterscheidung.
- **Eigener Einstellungs-Tab „Heizstab".** Der Heizstab steht nicht unter „Anlage" und nicht im Einrichtungsassistenten, sondern in einem eigenen Tab — und sagt im Titel, dass derzeit nur der Fronius Ohmpilot unterstützt wird.

### Geändert

- **Der Hausverbrauch ist ohne den Heizstab.** Sensor, Verbrauchsprofil, erster Stützpunkt des Fahrplans und Entlade-Nachführung rechnen den Heizstab heraus — er ist eine gesteuerte Senke, kein Verbrauch, den das Profil an jedem Sonnentag als Mittagslast lernen soll. Ohne konfigurierten Heizstab ändert sich nichts.

## [2.1.0-dev5] - 2026-09-10

### Behoben

- **Die Karte „Gesetzte Steuerwerte“ zieht jetzt mit jedem Steuerungslauf nach.** Bisher wurde sie genau einmal beim Öffnen des Dashboards geladen und danach nur über den Knopf „Aktualisieren“ — eine Momentaufnahme. Nach dem Umschalten von „Aus“ auf „Ein“ stand in der Statuskarte binnen 30 Sekunden „Laden begrenzt“, in der Steuerwerte-Karte darunter aber minutenlang noch der Standardwert aus dem Anzeige-Modus. Jetzt lädt die Karte bei jedem Guard-Lauf neu, solange sie sichtbar ist; der Knopf bleibt für sofort.

## [2.1.0-dev4] - 2026-09-09

### Behoben

- **Einstellungen: Überschrift „Energiegemeinschaft (EW Ansfelden – PeakShare)" hieß noch nach PeakShare.** Die Karte gilt seit 2.1.0-dev3 für jede Gemeinschaft, mit oder ohne PeakShare — sie heißt jetzt wie im Assistenten schlicht „Energiegemeinschaft".

## [2.1.0-dev3] - 2026-09-09

### Hinzugefügt

- **Energiegemeinschaft ohne PeakShare: feste Abnahmequote.** Unter „Energiegemeinschaft" gibt es die Wahl der Bedarfsdaten: PeakShare-Prognose wie bisher oder eine feste Abnahmequote je Gemeinschaft (Tag und Nacht, in Prozent). Die Quote ist der Anteil der angebotenen Einspeisung, den die Gemeinschaft erfahrungsgemäß aufnimmt — er steht in jeder EEG-Monatsabrechnung. Der Fahrplan rechnet daraus einen Mischpreis: Anteil × Quote zum Gemeinschaftssatz, der Rest zur Standardvergütung. Bisher fiel eine Gemeinschaft ohne PeakShare komplett heraus, jede Kilowattstunde zählte zum Basistarif — für einen aWATTar-SUNNY-Kunden in einer EEG im Sommer also 1,2 statt rund 9 Cent. Der Name der Gemeinschaft ist im Quotenmodus ein Freitext; PeakShare wird dann nicht mehr abgefragt, die Bedarfskarte im Dashboard entfällt.
- **Gewinn- und Bilanzkarten rechnen mit der Quote.** Die Zuteilung zur Gemeinschaft folgt im Quotenmodus der erklärten Annahme statt des Saldos und ist als solche beschriftet. Die Regel „keine Prognose, kein erfundener Erlös" bleibt für PeakShare unverändert.

## [2.1.0-dev2] - 2026-09-09

### Hinzugefügt

- **aWATTar SUNNY als Standardvergütung.** Neue Quelle „aWATTar SUNNY (fester Monatstarif)" im Einrichtungsassistenten und in den Einstellungen. Der Optimizer liest den Monatspreis zweimal täglich aus der Preistabelle „Berechnungsmethodik & Preise", die aWATTar auf der Tarifseite veröffentlicht, zur Not von der Tarifseite selbst, und zeigt Wert, Monat, Herkunft und Alter an — am Monatsanfang, solange der neue Wert fehlt, stündlich. Seit dem 25.02.2026 führt aWATTar zwei Preisspalten (Vertragsabschluss bis dahin bzw. danach), die je Monat um mehrere Cent auseinanderliegen können; welche gilt, wählt man unter „Vertragsabschluss", ein Wechsel wirkt sofort. Fehlt der laufende Monat noch, gilt der jüngste veröffentlichte; antwortet keine Quelle, bleibt der zuletzt gelesene Wert stehen, ohne einen solchen der fest eingetragene. Wie bei der OeMAG gibt es keinen Nachtsatz.
- **Prozent-Abschlag beim Spotpreis — für aWATTar SUNNY Spot 60min.** Neben dem Cent-Abschlag lässt sich jetzt ein Prozentsatz vom Betrag des Stundenpreises abziehen (SUNNY Spot 60min: 19 %). Bei negativen Börsenpreisen wird die Einspeisung dadurch noch teurer — genau wie im Tarif; der Fahrplan regelt dann ab. Cent- und Prozent-Abschlag wirken zusammen, die Vorschau der Gemeinschaftsaufschläge rechnet beide mit.

## [2.1.0-dev1] - 2026-09-08

### Hinzugefügt

- **Sigenergy SigenStor wird gesteuert (Feldtest).** Neuer Wechselrichtertyp im Einrichtungsassistenten, Steuerung über die HACS-Integration [Sigenergy Local Modbus](https://github.com/TypQxQ/Sigenergy-Local-Modbus) (`sigen`) — Remote EMS per Schalter, Modus-Auswahl und Leistungslimits, ohne eigenes Modbus. Eine Verbindung steuert die ganze Anlage, auch mit mehreren Wechselrichtern; alle Sensoren kommen in kW vom Gerät „Sigen Plant", die Speicherkapazität als Sensor (keine manuelle Eingabe nötig). Ladelimit → „Command Charging (PV First)", Entladung → „Command Discharging (ESS First)", Freigabe → „Maximum Self Consumption" und Remote EMS aus.
- **Der Assistent zeigt, welche Sigenergy-Steuerentitäten noch zu aktivieren sind.** Die Integration legt alle Schreib-Entitäten deaktiviert an; der Optimizer liest ihren Zustand aus der Entity-Registry, listet die vier Pflicht-Entitäten mit Status auf und lässt erst weiter, wenn sie aktiv sind. Die Modus-Auswahl ist erst mit eingeschaltetem Remote EMS verfügbar — der Treiber schaltet ein, wartet darauf und setzt dann den Modus, weil Home Assistant Service-Aufrufe an nicht verfügbare Entitäten sonst stillschweigend überspringt.
- **Anleitung „Sigenergy einrichten"** im Panel und in `docs/guides/`: Modbus am Gerät freischalten, Integration installieren, Steuerentitäten aktivieren, was der Optimizer am Gerät tut, offene Punkte des Feldtests.

> Sigenergy kennt kein geräteseitiges Sicherheitsnetz (weder Watchdog noch Rückfallzeit). Der Optimizer gibt bei „Aus", fehlendem Plan und Neustart aktiv frei; nach einem harten Absturz von Home Assistant bleibt der letzte Befehl am Gerät stehen — dann den Schalter „Remote EMS" manuell ausschalten. Am Gerät noch zu bestätigen: ob die Ladesperre die Hausentladung mit einschränkt, ob die Entladung ins Netz liefert und ob der Entlade-Cut-Off eine befohlene Entladung stoppt.

## [2.0.4-dev2] - 2026-09-08

### Behoben

- **Der Fahrplan kaufte nachts Strom, obwohl die Energie im Akku lag.** An einer Testanlage 5,08 kWh für 1,17 € in einer einzigen Nacht — der Ladestand fror bei 51,7 % ein, statt das Haus zu versorgen. Dahinter steckt die Notstrom-Reserve: sie schaut 18 Stunden voraus und schreibt einen Mindest-Ladestand fest, gerechnet mit dem Schlechtwetter-Pfad der Prognose. Solcasts p10 wird für spätere Tage aber immer pessimistischer (an der Anlage: morgen 44 %, übermorgen 28 %, dann 14 % der Erwartung) — das ist keine Wetteraussage mehr, sondern die Unsicherheit der Prognose selbst. Lag die Vorgabe über dem, was aus PV nachzuladen war, blieb nur der Netzbezug. Der Schlechtwetter-Pfad wird jetzt nach unten begrenzt: schlechtestenfalls 60 % der Erwartung, derselbe Wert, mit dem Forecast.Solar ohne p10 längst rechnet. Die Reserve selbst bleibt unverändert und schützt den Speicher weiter gegen die Einspeisung ins Netz — nur den eigenen Verbrauch kann sie nicht mehr ins Netz verlagern.
- **Gewinnkarte: der Vergleich hielt den Endstand nur nach unten fest.** Endet der Vorschau-Horizont mittags, lud der simulierte Standardbetrieb mit voller Leistung weiter und stand am Ende bei 98 % gegen 57 % des Fahrplans — die Schieflage aus `2.0.4-dev1` kippte damit auf die andere Seite. Beide Seiten enden jetzt auf demselben Ladestand, die Endbestands-Gutschrift kürzt sich vollständig heraus.

## [2.0.4-dev1] - 2026-09-08

### Behoben

- **Gewinnkarte rechnete der Optimierung einen Verlust an, der keiner war.** Der Fahrplan muss am Ende seines Vorschau-Horizonts einen bestimmten Ladestand vorweisen — eine Modellvorgabe, damit er die Batterie nicht in den letzten Stunden verkauft. Fällt dieses Ende in die Nacht, deckt er den Hausverbrauch aus dem Netz, weil er die Reserve halten muss. Der simulierte Standardbetrieb kannte diese Vorgabe nicht, fuhr die Batterie leer und stand damit scheinbar besser da. Verglichen wurden ungleiche Endzustände: an einer Testanlage 1,33 von 1,73 € ausgewiesenem „Verlust". Der Standardbetrieb hält jetzt denselben Endstand wie der Fahrplan — und zwar so spät wie möglich, damit ihm die Vorgabe nicht den ganzen Horizont über Energie abzwingt, die die Sonne noch nachliefert. Der Tagesrückblick („Ersparnis durch Optimierung") ist unverändert: dort ist der Endstand gemessen, nicht vorgegeben.

## [2.0.3] - 2026-09-07

> Fasst die Entwicklungsstände `2.0.3-devfronius.1` bis `.9` zusammen (Einzelheiten in den Abschnitten darunter). An dieser Version ist gegenüber `.9` inhaltlich nichts neu.

### Hinzugefügt

- **Fronius Gen24 wird gesteuert, nicht nur angezeigt.** Der Treiber bietet die vollständige Fahrplan-Steuerschnittstelle und ist im Einrichtungsassistenten auswählbar. Mit Sicherheitsnetz: Ladesperre und Entladung laufen mit der Fronius-Rückfallzeit (`InOutWRte_RvrtTms`, 5 Minuten) und werden im Minutentakt aufgefrischt — fällt Home Assistant mitten in einem Slot aus, kehrt der Wechselrichter selbst zu seiner Batteriesteuerung zurück. Skalierungsfaktoren werden vom Gerät gelesen statt angenommen, und der geräteeigene Mindest-Ladestand (`MinRsvPct`) fließt als Untergrenze in die Planung ein.
- **SolaX Gen4+ wird gesteuert.** Vollständige Steuerschnittstelle, im Assistenten auswählbar.
- **Pause als befristeter Eingriff neben dem Ein/Aus-Schalter.** Setzt die Steuerung für eine wählbare Dauer aus oder „bis Ladestand xx %" — der Fall „Auto kommt um 14 Uhr, Batterie soll bis dahin voll sein". Läuft von selbst ab, überlebt einen Neustart, auch als Services `eeg_energy_optimizer.pause` und `.aufheben` für Automationen.
- **OeMAG-Einspeisetarif für den laufenden Monat hochgerechnet.** Neue Quelle der Standardvergütung neben dem zuletzt veröffentlichten Monat. Rechnet den Monat so nach, wie die OeMAG ihn am Monatsende festlegt: Day-Ahead-Stundenpreise, gewichtet mit der österreichischen PV-Erzeugung, begrenzt auf 60–100 % des Quartalspreises der E-Control, abzüglich Ausgleichsenergie. Trifft den veröffentlichten Wert im Rückblick über 20 Monate im Mittel auf 0,21 ct.
- **„Was deine PV bringt" führt zum Sensorverlauf.** Beträge und kWh-Zeilen öffnen per Klick den jeweiligen Sensor. Ein negativer Optimierungs-Vorteil wird begründet, aufgeschlüsselt nach Netzbezug, Einspeiseerlös, Restenergie und Batterienutzung.

### Geändert

- **Optimierungs-Vorteil fairer gerechnet.** Fünf Schieflagen zugunsten der Vergleichsrechnung sind raus: der Bilanztag läuft von 04:00 bis 04:00, damit ein Abend samt Nacht-Entladung in einem Tag bleibt; Tage ohne Eingriff zeigen 0,00 € statt Modellrauschen; die Restenergie in der Batterie wird mit Wandlungsverlust und Alterung bewertet statt zum vollen Basistarif; und der simulierte Standardbetrieb zahlt jetzt dieselben Innenwiderstandsverluste und hält denselben Maximum-Ladestand ein wie der Fahrplan.

### Behoben

- **Ladelimit kam nach der Einspeisegrenzen-Regelung viel zu langsam auf den Fahrplanwert zurück** (rund 7 statt 27 Läufe).
- **SolaX: Entladung blieb am geräteeigenen Entladeboden stehen**, ohne das zu melden. Der Treiber senkt den Wert für die Dauer der Entladung ab und schreibt ihn danach zurück.
- **Panel:** kein „null" mehr in der Transparenz-Ansicht bei Modbus-Treibern; der Anteil einer abgewählten zweiten Gemeinschaft wird nicht mehr mitgezählt.

## [2.0.3-devfronius.9] - 2026-09-07

### Behoben

- **Neuauflage von .6 bis .8 unter einer Versionsnummer.** Der Release `v2.0.3-devfronius.8` war fehlerhaft veröffentlicht: das Tag entstand über die GitHub-Oberfläche und landete dadurch auf dem Standard-Branch `main` (Stand 2.0.2) statt auf dem Entwicklungsstand. HACS installierte damit die alte 2.0.2 — die zweite OeMAG-Quelle und die faire Vorteilsrechnung fehlten. Inhaltlich neu ist an dieser Version nichts, sie trägt nur den Stand aus .6 bis .8 mit einem korrekt gesetzten Tag aus.

## [2.0.3-devfronius.8] - 2026-09-07

### Geändert

- **Referenz „Standardbetrieb“ mit derselben Physik wie der Fahrplan.** Der simulierte Betrieb ohne Vorausschau, gegen den Gewinnkarte und Tagesbilanz den Optimierungs-Vorteil messen, war in zwei Punkten bevorteilt: Er lud ohne Innenwiderstandsverluste (der Fahrplan zahlt über 0,1 C 4 %, über 0,2 C 8 % der Leistung darüber und lädt deshalb gern langsam) und ohne den eingestellten Maximum-Ladestand (der eine Vorgabe des Nutzers ist, keine Entscheidung des Fahrplans). Beides gilt jetzt auch für die Referenz. Der ausgewiesene Vorteil steigt dadurch je nach Anlage um einige Cent pro Tag — nicht, weil der Fahrplan besser wurde, sondern weil der Vergleich fair ist.

## [2.0.3-devfronius.7] - 2026-09-07

### Geändert

- **Optimierungs-Vorteil („davon durch die Optimierung“) fairer gerechnet.** Drei Schieflagen zugunsten der Referenz sind raus:
  - *Bilanztag 04:00 bis 04:00.* Bisher endete der Tag um Mitternacht und zerschnitt die Nacht-Entladung: zurückgehaltene Energie stand um 23:59 nur als Endbestand zum Basistarif da, der Gemeinschaftserlös fiel auf den Folgetag, wo die Referenz mit demselben Ladestand startete und ihn einfach behielt. Jetzt gehört ein Abend samt Nacht in einen Tag; „heute“ beginnt um 04:00. Vorhandene Aufzeichnungen werden beim Update umsortiert.
  - *Tage ohne Eingriff zeigen 0,00 €.* Hat sich die Batterie wie im Standardbetrieb verhalten (kein Entladen ins Netz, kein gebremstes Laden), gibt es nichts, was der Fahrplan bewirkt hätte — die Karte sagt „kein Eingriff“ statt eines zufälligen Plus oder Minus aus Modellrauschen. Die rohe Differenz bleibt in den Attributen des Sensors sichtbar.
  - *Endbestand mit Wirkungsgrad und Alterung bewertet.* Restenergie in der Batterie zählte zum vollen Basistarif; die Referenz lädt bis 100 % und endet meist voller — sie bekam die Differenz verlustfrei angerechnet. Jetzt gilt Basistarif × 0,95 minus Alterungskosten, in der Gewinnkarte wie in der Tagesbilanz.

## [2.0.3-devfronius.6] - 2026-09-07

### Hinzugefügt

- **OeMAG-Einspeisetarif für den laufenden Monat hochgerechnet.** Die OeMAG veröffentlicht ihren Monatstarif erst am ersten Werktag des Folgemonats — wer ihn als Standardvergütung nutzt, rechnete bisher den ganzen Monat mit dem Vormonat (im September 2026: 8,997 ct statt der absehbaren 10,515 ct). Die neue Quelle „OeMAG-Einspeisetarif (laufender Monat, hochgerechnet)" rechnet den Monat so nach, wie die OeMAG ihn am Monatsende festlegt: Day-Ahead-Stundenpreise (aWATTar), gewichtet mit der österreichischen PV-Erzeugung (Energy-Charts), begrenzt auf 60–100 % des Quartalspreises der E-Control, abzüglich Ausgleichsenergie. Im Rückblick über 20 Monate trifft das den veröffentlichten Wert im Mittel auf 0,21 ct (größte Abweichung 0,57 ct); in der ersten Monatswoche schwankt die Hochrechnung noch um bis zu 1,5 ct. Aktualisiert alle drei Stunden. Ohne Hochrechnung gilt weiter der zuletzt veröffentlichte Monat, ohne den die Handeingabe. Das Panel zeigt Monat, Datenstand, Korridor und Herkunft des Quartalspreises dazu. Die bisherige Quelle heißt jetzt „OeMAG-Einspeisetarif (zuletzt veröffentlichter Monat)" und verhält sich unverändert.

## [2.0.3-devfronius.5] - 2026-08-29

### Geändert

- **Pause bis Ladestand.** Die Pause kann jetzt statt für eine Dauer auch „bis Ladestand xx %" gesetzt werden (50 bis 100 %): Die Steuerung setzt aus, die Batterie lädt in der Wechselrichter-Automatik aus dem PV-Überschuss, und sobald der gemessene Ladestand das Ziel erreicht, übernimmt der Fahrplan wieder — der Fall „Auto kommt um 14 Uhr, Batterie soll bis dahin voll sein". Als Sicherheitsnetz endet auch eine Ladestand-Pause spätestens nach 48 h (trüber Tag, Sensor ausgefallen). Läuft nach einem Neustart weiter und wird dann korrekt beendet. Im Service `eeg_energy_optimizer.pause` heißt das Feld `bis_soc_pct`; `stunden` ist jetzt optional (beides zusammen = was zuerst eintritt).
- **Reserve entfernt.** Der Eingriff „Reserve" (befristet höherer Mindest-Ladestand) ist wieder weg — er hielt nur zurück, lud aber nicht aktiv nach, und genau das wollte man in der Praxis. Die Pause bis Ladestand deckt den Fall ab. Der Service `eeg_energy_optimizer.reserve` entfällt; eine noch gespeicherte Reserve wird beim Update still verworfen.
- **Kürzere Begründung bei negativem Optimierungs-Vorteil.** Höchstens zwei Posten, je ein Satz; das Gewitter-Beispiel aus den Texten ist raus.

## [2.0.3-devfronius.4] - 2026-08-29

### Hinzugefügt

- **Pause und Reserve — befristete Eingriffe neben dem Ein/Aus-Schalter.** *Pause* setzt die Steuerung für eine wählbare Zeit aus (der Wechselrichter läuft in seiner eigenen Automatik); *Reserve* hält für eine wählbare Zeit einen höheren Mindest-Ladestand — der Fahrplan optimiert weiter, entlädt aber nicht darunter. Beides läuft von selbst ab und überlebt einen Neustart. Die Reserve wird in Prozent Ladestand eingegeben, die ungefähren kWh stehen daneben. Auch als Services `eeg_energy_optimizer.pause`, `.reserve` und `.aufheben`, damit Automationen sie auslösen können („Wallbox steckt an → Reserve 50 % für 4 h").
- **Negativer Optimierungs-Vorteil wird begründet.** Unter „davon durch die Optimierung" steht bei einem Minus, woher es kommt — abgeleitet aus den Bestandteilen der Differenz (mehr Netzbezug, weniger Einspeiseerlös, weniger Restenergie, mehr Batterienutzung), mit der typischen Ursache je Posten und dem Hinweis, dass ein laufender Tag nur ein Zwischenstand ist.
- **SolaX Gen4+ wird wieder gesteuert.** Der Treiber bietet die vollständige Fahrplan-Steuerschnittstelle an und ist im Einrichtungsassistenten wieder auswählbar.

### Behoben

- **SolaX: Entladung blieb am Entladeboden des Geräts stehen.** Der Wechselrichter stoppt die Batterieentladung bei `selfuse_discharge_min_soc` — auch mitten in einer befohlenen Zwangsentladung, ohne das zu melden: Der Befehl läuft weiter, die Batterie liefert 0,00 kW. An einer Anlage gemessen: 40 Sekunden Einspeisung, dann 1 h 47 Stillstand, während das Haus 2,6 kW aus dem Netz zog. Der Treiber senkt den Wert jetzt für die Dauer der Entladung ab und schreibt danach den Vorwert zurück; der Fahrplan kennt ihn außerdem als Untergrenze und plant nicht tiefer.

## [2.0.3-devfronius.3] - 2026-08-29

### Behoben

- **Ladelimit kam viel zu langsam auf den Fahrplanwert zurück.** Hatte die Einspeisegrenzen-Regelung das Ladelimit hochgezogen (an der Testanlage bis 14,86 kW bei einem Planwert von 1,49 kW), baute sie den Abstand in festen 0,5-kW-Schritten je 30 Sekunden ab — über 13 Minuten, während ein Fahrplan-Slot nur 15 dauert. Der Planwert wurde so kaum je wirksam. Die Rücknahme halbiert jetzt den Abstand je Lauf (rund 7 Läufe statt 27); das Anheben tastet sich weiter vorsichtig heran, weil dort die richtige Höhe unbekannt ist.
- **„null" in der Transparenz-Ansicht.** Unter jedem Label stand „null", wenn der Wechselrichter direkt über Modbus gestellt wird (Fronius) — dort gibt es keine Entität, deren ID die Zeile anzeigen könnte. Außerdem werden kW-Werte in beiden Spalten mit zwei Nachkommastellen dargestellt.
- **Anteil einer abgewählten Gemeinschaft wurde mitgezählt.** Wer als zweite Gemeinschaft „keine" wählte, bekam beim Speichern trotzdem „Anteile zusammen über 100 %" — der Prozentsatz der zweiten Gemeinschaft blieb im Formular stehen und wurde mitgerechnet, obwohl er ohne Gemeinschaft nirgends wirkt.

### Hinzugefügt

- **Beträge in „Was deine PV bringt" führen zum Sensorverlauf.** Die drei Zeitraum-Beträge, die „davon durch die Optimierung"-Zeile und die kWh-Zeilen der Aufschlüsselung öffnen per Klick den jeweiligen Sensor. Monats- und Jahreswert erscheinen erst, sobald ein Tag abgeschlossen ist — vorher sind sie zwangsläufig identisch mit „heute" und sahen wie ein Fehler aus.

## [2.0.3-devfronius.2] - 2026-08-29

### Hinzugefügt

- **Aufschlüsselung unter „Was deine PV bringt" führt zum Sensorverlauf.** Die kWh-Zeilen (Erzeugt, Eingespeist, Netzbezug, Selbst verbraucht) öffnen per Klick den jeweiligen Sensor mit seinem Verlauf — bisher standen dort Zahlen ohne Weg dahin. Die beiden Geldzeilen bleiben bewusst stumm: hinter ihnen steht kein Sensor, sondern eine Rechnung.

## [2.0.3-devfronius.1] - 2026-08-29

### Hinzugefügt

- **Fronius: Sicherheitsnetz gegen eingefrorene Batterie.** Ladesperre und Entladung werden jetzt mit der Fronius-Rückfallzeit (`InOutWRte_RvrtTms`, 5 Minuten) scharfgeschaltet und im Minutentakt aufgefrischt. Fällt Home Assistant mitten in einem Fahrplan-Slot aus, beendet der Wechselrichter den erzwungenen Betrieb selbst und kehrt zu seiner eigenen Batteriesteuerung zurück — bisher blieb die Batterie blockiert, bis jemand eingriff. Damit haben Fronius, Kostal und SMA dasselbe Failsafe-Verhalten. Hinweis: Ein zweites Programm, das denselben Wechselrichter über Modbus abfragt, hält die Rückfallzeit mit am Leben.

- **Fronius: Mindest-Ladestand des Geräts fließt in den Fahrplan ein.** `MinRsvPct` wird jetzt als Untergrenze zurückgemeldet (wie der Notstrom-Ladestand bei Huawei) — sonst plant der Fahrplan Entladungen, die der Wechselrichter verweigert, und Plan und Ist laufen dauerhaft auseinander.
- **Fronius Gen24 wird jetzt gesteuert, nicht nur angezeigt.** Der Treiber bietet die vollständige Fahrplan-Steuerschnittstelle an (Ladelimit lesen für Guard 1, Hardware-Obergrenzen für beide Guards, Stellgrößen für die Transparenz-Ansicht) und ist im Einrichtungsassistenten wieder auswählbar — gemeinsam mit Huawei. Die übrigen Wechselrichter bleiben ausgeblendet.

### Geändert

- **Fronius: Skalierungsfaktoren werden vom Gerät gelesen** statt fest angenommen (`WChaMax_SF`, `MinRsvPct_SF`, `InOutWRte_SF`). Auf Geräten, die Leistungen nicht in ganzen Watt melden, waren Lade- und Entladeleistung bisher um den Faktor 10 oder 100 daneben. Unplausible oder fehlende Werte fallen auf die bisherigen SunSpec-Vorgaben zurück.

## [2.0.2] - 2026-08-28

### Hinzugefügt

- **Sechs neue Sensoren: was die PV in Geld bringt.** *Ersparnis durch PV*
  (vermiedener Netzbezug plus Einspeiseerlös) und *Ersparnis durch
  Optimierung* (Vergleich mit einem simulierten Standardbetrieb), jeweils für
  heute, diesen Monat und dieses Jahr. Dazu die Dashboard-Karte
  **„Was deine PV bringt"**.
  > Der Anteil der Optimierung ist in der PV-Ersparnis **enthalten** und darf
  > nicht dazugezählt werden — die Karte weist ihn deshalb als „davon"-Zeile
  > aus.

  Grundlage ist das neue Modul `bilanz.py`: Es zeichnet 96 Viertelstunden je
  Tag auf und friert dabei die Preise ein, die zu dieser Viertelstunde galten.
  Bewertet wird mit derselben Funktion, die auch den Fahrplan bewertet.
  Der Anteil, der zum Satz der Energiegemeinschaft vergütet wird, beruht auf
  deren Bedarfsprognose — Sensor und Karte weisen das aus, endgültig steht er
  erst mit der EEG-Abrechnung fest.

  **Die Aufzeichnung beginnt bei null:** Monat und Jahr füllen sich erst mit
  der Zeit, es gibt keine Rückrechnung aus der Datenbank.

### Behoben

- **Im Einrichtungsassistenten war der OeMAG-Tarif nicht abrufbar** („Kein
  Tarif gelesen (Anbieter nicht geladen)", auch nach Klick auf *Jetzt holen*).
  Die Preis-Anbieter für OeMAG und Spotpreis wurden erst nach abgeschlossener
  Einrichtung geladen — der Assistent lässt die Standardvergütung aber schon
  vorher auswählen, und OeMAG ist die Vorgabe. Beide werden jetzt geladen,
  bevor die Einrichtung abgeschlossen ist; sie hängen an keiner Anlage und an
  keinem Sensor.

## [2.0.1] - 2026-08-28

### Behoben

- **Das Nachtfenster fehlte, obwohl ein Nachtsatz eingetragen war.** Es wurde
  erst eingeblendet, wenn die Oberfläche aus anderem Anlass neu gezeichnet
  wurde — etwa beim Umschalten des Expertenmodus. Beide Nachtfenster (Standard­
  vergütung und Gemeinschaften) stehen jetzt dauerhaft da; ein Pflicht-Stern
  erscheint nur, wenn ein Nachtsatz eingetragen ist. Bei den Quellen OeMAG und
  Spotpreis bleibt das Fenster der Standardvergütung wie bisher ausgeblendet,
  weil dort kein eigener Nachtsatz wirkt.
- **Der „Weiter"-Knopf im Einrichtungsassistenten blieb nach der letzten
  Pflichteingabe gesperrt** (z. B. nach der PV-Spitzenleistung). Sein Zustand
  entstand nur beim Neuzeichnen, und Zahlenfelder zeichnen bewusst nicht neu.
  Er wird jetzt bei jeder Eingabe nachgezogen — auch bei den Sensorfeldern.

## [2.0.0] - 2026-08-28

Erste 2.0: Die Steuerung ist gegenüber der 1.x-Reihe **vollständig ersetzt**.
Statt fester Zustände („Morgen-Einspeisung", „Nacht-Entladung") und Zeitfenster
plant ein linearer Optimierer jede Minute einen 48-Stunden-Fahrplan aus dem
Preis je Viertelstunde. Der Fahrplan ist der einzige Aktor.

### Hinzugefügt

- **Fahrplan-Optimierung über 48 Stunden** im 15-Minuten-Raster — auf Basis des
  gelernten Verbrauchsprofils, des Batteriezustands, der PV-Prognose (bei
  Solcast inklusive p10-Worst-Case-Pfad) und der konfigurierten Preise.
- **Steuerung über Preise statt über Zeitfenster.** Die Einspeisevergütung ist
  eine Zeitreihe aus Basistarif plus Auf- bzw. Abschlag der Energiegemeinschaft:
  Hat die Gemeinschaft in einer Viertelstunde Bedarf, steigt der Preis; hat sie
  Überschuss, sinkt er. Erkennt die Optimierung keinen Mehrwert, passiert
  nichts — eine feste Nachtentladung gibt es nicht mehr.
- **Drei Quellen für den Basistarif**: fester Wert, OeMAG-Monatstarif oder
  Börsen-Spotpreis (aWATTar AT/DE), jeweils mit eigenem Nachtsatz und
  Nachtfenster; für die Energiegemeinschaften getrennt davon ein eigenes
  Nachtfenster.
- **Optimierungsgewinn (48 h)** — eigene Karte im Dashboard: Was bringt der
  Fahrplan gegenüber dem Standardbetrieb des Wechselrichters, bewertet an den
  echten Geldflüssen inklusive Batteriealterung und Endbestand.
- **Maximum-Ladestand** — Obergrenze der Planung (Vorgabe 100 = bis voll laden).
- **Fahrplan-Steuerung mit Nachführung**: Ladelimit-Nachführung bei stiller
  Abregelung an der Einspeisegrenze, Entlade-Nachführung auf die gemessene
  Hauslast, Not-Aus bei Netzbezug während der Entladung, Failsafe nach
  15 Minuten ohne brauchbaren Fahrplan.

### Geändert

- **Unterstützt wird derzeit ausschließlich Huawei SUN2000.** Die Treiber für
  Fronius, Kostal, SMA, SolarEdge und SolaX sind vollständig erhalten, aber
  stillgelegt: Sie stehen nicht mehr zur Auswahl und werden nicht gesteuert.
  Grund: Die Steuerverifikation der 1.x-Reihe galt der alten Zustandslogik und
  überträgt sich nicht auf die minütliche Nachführung. Sie werden Schritt für
  Schritt wieder freigeschaltet — Stand, offene Punkte je Treiber und der
  Freischaltweg stehen in `docs/wechselrichter-status.md`. Ein bereits
  konfigurierter Fremdtreiber bleibt im Assistenten sichtbar.
- **Modus „Test" heißt jetzt „Aus".** Beim Umschalten auf Aus werden gesetzte
  Steuerwerte sofort zurückgenommen — der Wechselrichter läuft wieder in seinem
  Automatikmodus, es bleibt kein Ladelimit stehen.
- **Nachtfenster-Vorgabe 20:00–06:00** statt 22:00 — es deckt damit die
  Abendspitze der Gemeinschaften mit ab.
- **Neue Vorgaben für die Ersteinrichtung** (bestehende Anlagen bleiben
  unverändert): Standardvergütung vom OeMAG-Monatstarif, Bezugspreis 26 ct,
  Vermarkter-Abschlag beim Spotpreis 2 ct, beide Energiegemeinschaften mit je
  50 % vorbelegt.
- **Dokumentation durchgängig auf die Preissteuerung umgestellt** — README,
  Doku-Startseite, Steuerungs-Beschreibung, Inbetriebnahme und
  Installationsanleitung. Neu: `docs/wechselrichter-status.md` als einzige
  Wahrheitsquelle für den Stand der Wechselrichter-Unterstützung.

### Entfernt

- Die zustandsbasierte Optimierung der 1.x-Reihe samt Morgen-Einspeisung,
  Nacht-Entladung, Einspeisebegrenzung als Zustand und den zugehörigen
  Zeitfenster-Einstellungen.
- Die Alterungskosten der Batterie sind nicht mehr einstellbar; sie wirken
  unverändert mit 1 ct/kWh.
