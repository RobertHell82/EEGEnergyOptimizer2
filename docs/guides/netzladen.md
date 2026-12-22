# Batterie aus dem Netz laden

Schafft die Sonne das **Ladeziel** nicht, darf der Fahrplan Strom aus dem Netz zukaufen, aber nur, wenn das günstiger ist als der Strom, den die Batterie danach in der Nacht ersetzt. Mit einer Energiegemeinschaft heißt das auch: laden, wenn die Gemeinschaft Strom übrig hat.

## Wo du es einschaltest

Der Schalter steht im eigenen Tab **Netzladen** (Beta). Er erscheint nur mit eingeschaltetem Expertenmodus (Tab **System**), dann aber bei allen Wechselrichtern. Bei SolaX wirkt er nur mit Gen4 und Gen5; Gen6 hat die nötige Fernsteuerung nicht, dort bleibt der Schalter ohne Wirkung. Ist der Schalter **Batterie aus dem Netz laden** aus, rechnet der Fahrplan genau wie vorher.

Die **Bezugspreise** stehen nicht hier, sondern im Tab **Tarife**: der Bezugstarif deines Lieferanten in der Karte **Bezug** (Abschnitt **Beim Laden aus dem Netz**) und der Bezug aus der Gemeinschaft im Block jeder Gemeinschaft. Einschalten lässt sich der Schalter erst, wenn dort ein günstigerer Bezugspreis eingerichtet ist (siehe unten); bis dahin steht unter der Karte, was noch fehlt.

Steht er auf **Aktiv**, darf der Fahrplan das **Ladeziel** auch mit Netzstrom erreichen, wenn die Sonne an einem trüben Tag nicht reicht. Er kauft aber nur in Viertelstunden, in denen der Netzstrom billiger ist als der Strom, den die Batterie danach ersetzt: der Bezugspreis der Nacht ab Sonnenuntergang, abzüglich Lade- und Entladeverlust, Alterungskosten und Mindestvorteil. Gekauft wird bis zum **Sonnenuntergang**: Liefert die PV an einem trüben Tag schon ab Mittag keinen Überschuss mehr, darf er am Nachmittag noch laden, wenn sich das rechnet. Mit Bezug aus der Energiegemeinschaft bevorzugt er bei gleichem Preis die Viertelstunden, in denen die Gemeinschaft mehr Strom übrig hat. Ob die Nacht die Energie wirklich braucht, fragt er nicht: Was übrig bleibt, speist er später ein, wenn sich das lohnt. Der Preis dafür ist eine volle Batterie am Abend. Höher als der **Maximum-Ladestand** (Tab **Anlage**) lädt er nie, und nie schneller als die Batterie-Leistungsgrenze.

Ohne **Ladeziel** (Tab **Anlage**, Expertenmodus; Vorgabe 100 %) kauft der Fahrplan nach dem Preis nichts zu. Unabhängig vom Preis lädt nur die **Mindestladung am Abend** (siehe unten).

Billiger als die Nacht ist Netzstrom nur in drei Fällen, und mindestens einer muss im Tab **Tarife** eingerichtet sein (Einzelheiten in der Anleitung „Tarife & Gemeinschaft“):

- **Spot-Bezug.** Karte **Bezug**, Abschnitt **Beim Laden aus dem Netz**: **Bezugstarif deines Lieferanten** auf **Börsenpreis (Spot)**, dazu die Aufschläge. Gekauft wird nur zu veröffentlichten Börsenpreisen, nie zu geschätzten.
- **Bezug aus der Gemeinschaft.** Im Block der Gemeinschaft, Abschnitt **Bezug aus der Gemeinschaft**: Bezugspreis und Art (lokal, regional, Bürgerenergiegemeinschaft). Dann lädt der Fahrplan bevorzugt dort, wo die Gemeinschaft laut Prognose (PeakShare, energy agent) Strom übrig hat, höchstens mit deinem Anteil; mit OpenADR zählt die Quote, die die Gemeinschaft für deinen Bezug meldet. Mit fester Abnahmequote gibt es keinen Gemeinschaftsbezug, weil kein Überschuss bekannt ist.
- **Zeitvariable Netzentgelte.** Karte **Bezug**, Haken **Zeitvariable Netzentgelte (SNAP und WiNAP)**: Im SNAP- bzw. WiNAP-Fenster ist die Netzgebühr niedriger.

Spot- und Gemeinschaftsbezug brauchen einen **Netzbereich** (Karte **Bezug**), sonst fehlt die Netzgebühr und der Netzstrom sähe zu billig aus.

| Feld | Bedeutung |
|---|---|
| **Höchster Netzbezug beim Laden aus dem Netz (kW)** | Gilt am Zähler, Haus und Batterie zusammen. Plan und Steuerung rechnen mit Hausverbrauch und PV (die Steuerung alle 30 s mit den Messwerten) und lassen die Batterie nur so schnell laden, dass der Bezug darunter bleibt. Das Haus wird nie begrenzt. Leer = keine Grenze, die Batterie lädt mit ihrer vollen Leistung. Ist die **Spitzenkappung** mit Batterie an, bleibt jede Netzladung ohnehin 0,3 kW unter deren Grenzwert |
| **Mindestvorteil (ct/kWh)** | Um so viel muss der Netzstrom billiger sein als die Nacht. Vorgabe 2 ct |
| **Mindestladung am Abend (%)** | So voll soll die Batterie bei Sonnenuntergang auf jeden Fall sein, unabhängig vom Preis (siehe unten). Leer = aus |

Während der Netzladung lädt der Wechselrichter mit der geplanten Leistung bis zum geplanten Ladestand, der Statussensor zeigt „Netzladung x kW bis y %“, im Diagramm ist sie violett gestrichelt. Der Heizstab bleibt dabei aus.

> [!WARNING]
> **Beta.** Im Dauerbetrieb bewährt hat sich das Laden aus dem Netz bisher bei Huawei; bei den anderen Wechselrichtern hat es die Diagnose der Ansteuerung an je einer Anlage kurz geprüft (siehe [Wechselrichter-Status](https://github.com/RobertHell82/EEGEnergyOptimizer2/blob/main/docs/wechselrichter-status.md)). Wer es ausprobiert: Bitte melde unter [GitHub-Issues](https://github.com/RobertHell82/EEGEnergyOptimizer2/issues), was Batterie- und Netzleistung während einer Netzladung zeigen, und häng das ZIP aus **Einstellungen → System → Fahrplan-Archiv → Archiv herunterladen** an.
>
> - **Huawei:** Die Zwangsladung ist an einem SUN2000 geprüft, sie braucht die Einstellung „Laden aus dem Netz“ nicht.
> - **Victron:** Der DVCC-Ladestrom lädt mit der geplanten Leistung, und ein positiver Netzsollwert erlaubt den Bezug; den führt der Optimizer alle 30 Sekunden nach. Das Gerät hat keinen eigenen Watchdog: Stürzt Home Assistant während einer Netzladung ab, bleiben DVCC-Ladestrom und positiver Netzsollwert stehen, und die Anlage bezieht weiter aus dem Netz, bis Home Assistant wieder läuft oder du beides von Hand zurückstellst (Anleitung „Victron einrichten“).
> - **Fronius Gen24:** Der Optimizer legt einen festen Ladepunkt fest und erlaubt dafür das Laden aus dem Netz; danach stellt er die Erlaubnis zurück, wie sie vorher war. Ob im Webinterface zusätzlich „Laden aus dem Netz“ erlaubt sein muss, ist offen.
> - **SMA:** Der Optimizer schaltet die Batteriesteuerung auf die Betriebsart **Laden** mit der geplanten Leistung. Mit einem Sunny Home Manager 2.0 braucht es Firmware ab 2.15.5 und ausgeschaltetes prognosebasiertes Laden.
> - **SolaX (Gen4/Gen5):** Die Fernsteuerung (Mode 1) bekommt eine positive Batterieleistung; die Integration nimmt die PV heraus und holt den Rest aus dem Netz.
> - **Kostal:** Ein negativer Batterie-Sollwert lädt die Batterie. In Österreich nimmt der Kostal nach jeder Netzzuschaltung rund 10 Minuten lang keinen Sollwert an. Ob er dafür zusätzlich das Laden aus dem Netz freigegeben haben will, ist offen. Stürzt Home Assistant ab, fällt er nach Ablauf seines Watchdog-Timeouts (beobachtet: bis 15 min) in seinen Automatikbetrieb zurück.
> - **Sigenergy:** Der Optimizer schaltet auf „Command Charging (PV First)“ mit der geplanten Leistung. Das Gerät hat kein eigenes Sicherheitsnetz: Stürzt Home Assistant während einer Netzladung ab, lädt die Anlage weiter, bis die Batterie voll ist (Anleitung „Sigenergy einrichten“).
>
> Bis auf Huawei kennt keines dieser Geräte einen Ziel-Ladestand. Den Ladestand beobachtet dort der Optimizer selbst und beendet die Ladung am Ziel.

## Gemeinschaft statt fester Zeitfenster

Mit **Bezug aus der Gemeinschaft** lädt der Fahrplan genau in den Viertelstunden, in denen die Gemeinschaft laut ihrer Prognose Strom übrig hat, und nur so viel, wie dein Anteil davon hergibt. Das ersetzt feste Ladezeiten am Wechselrichter, etwa das „Geplante Laden“ eines Victron-GX-Geräts, das für die Steuerung ohnehin aus sein muss. Wie viel geladen wird, bestimmen das **Ladeziel** (Tab **Anlage**, Expertenmodus) und die **Mindestladung am Abend**.

## Mindestladung am Abend

Das Ladeziel kauft nur zu, wenn sich das rechnet. Willst du am Abend auf jeden Fall einen bestimmten Ladestand haben, etwa für die Nacht oder als Reserve, trag ihn bei **Mindestladung am Abend** ein. Der Termin ist der **Sonnenuntergang**, jeden Tag, egal wie viel die Sonne an dem Tag liefert, auch an einem trüben Tag oder bei Schnee auf den Modulen. Die Uhrzeit kommt aus Home Assistant (dieselbe wie bei der Entität `sun.sun`). Die Mindestladung wirkt nur, solange **Batterie aus dem Netz laden** eingeschaltet ist. Mit einer Grenze am Zähler rechnet der Plan dabei vorsichtig: Er nimmt an, dass das Haus so viel braucht wie an 9 von 10 der letzten Tage zur selben Uhrzeit, und beginnt entsprechend früher.

Bei jeder Neuberechnung prüft der Fahrplan, ob die erwartete PV die Batterie bis dahin auf diesen Wert bringt. Fehlt etwas, lädt er den Rest aus dem Netz, egal was der Strom kostet, aber in den günstigsten Viertelstunden vor dem Termin. Mit Bezug aus der Gemeinschaft sind das die Viertelstunden, in denen die Gemeinschaft Strom übrig hat; gibt es an dem Tag keine, nimmt er die günstigste andere. Wird es trüber als vorhergesagt, kauft der nächste Lauf entsprechend mehr. Damit es nicht auf die letzte Viertelstunde ankommt, rechnet der Fahrplan dabei nur mit 70 % der erlaubten Netzladeleistung: Fehlt viel und liefert die Sonne wenig, beginnt er entsprechend früher, und braucht das Haus zwischendurch mehr als erwartet, bleibt noch Luft.

Ein Beispiel: 10-kWh-Batterie, Mindestladung 60 %, Ladeziel 100 %. Die Sonne geht um 16:40 unter, bis dahin bringt sie die Batterie nur auf 45 %. Es fehlen 15 %, also 1,5 kWh. Die kauft der Fahrplan in den günstigsten Viertelstunden vor 16:40, etwa zu Mittag, wenn die Gemeinschaft Überschuss hat. Die restlichen 40 % bis zum Ladeziel kauft er nur, wenn sich das rechnet.

Gekauft wird nur bis zur Mindestladung. Was darüber bis zum **Ladeziel** fehlt, kommt weiter nur von der Sonne oder aus Viertelstunden, in denen sich der Zukauf rechnet (Mindestvorteil). Die Grenze am Zähler und die der Spitzenkappung gelten auch hier.

Was für die Mindestladung schon in der Batterie ist, bleibt dort. Braucht das Haus vor dem Abend viel Strom, kommt er aus dem Netz, nicht aus der Batterie. Die Statuskarte zeigt dann „Entladung gesperrt — hält Ladung für die Mindestladung“. Dafür muss sich die Entladung am Wechselrichter begrenzen lassen. Bei SolaX und Victron ist das nicht bei jeder Anlage so; dort kann das Haus die Ladung vor dem Abend wieder verbrauchen.

