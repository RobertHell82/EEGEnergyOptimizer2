# Wallbox Ambibox (Beta)

Mit einer **Ambibox** (ambiCHARGE) zeigt der Optimizer das angesteckte Auto in der Statuskarte: Ladestand, Ladeleistung und was die Ladesitzung gerade tut. Die Verbindung läuft über Modbus TCP (ein Netzwerkprotokoll für Geräte) und ist noch Beta.

## Was es kann — und was nicht

- **Anzeigen:** Zustand der Ladesitzung, Ladestand, Ladeleistung und Energie der laufenden Sitzung, alle 15 Sekunden neu gelesen.
- **Von Hand testen:** Laden (und mit **Entladen erlauben** auch Entladen) mit gewählter Leistung für eine gewählte Zeit oder bis zu einem Ladestand starten und stoppen.
- **Auto als Batterie (Beta):** Nur mit diesem Schalter steuert der Optimizer das Auto selbst. Sonst schreibt er außer im manuellen Test nichts an die Ambibox.

## Voraussetzungen

- Eine **Ambibox** im selben Netzwerk wie Home Assistant, mit **freigeschaltetem Modbus TCP**
- Für den manuellen Test: ein **angestecktes Fahrzeug**, das die Wallbox nicht als „Nicht steuerbar“ meldet
- Fürs Entladen zusätzlich: der Schalter **Entladen erlauben** (siehe unten). Freigegeben ist das Rückspeisen bei Autos, die über **ISO 15118-20** laden; Autos des VW-Konzerns (etwa Skoda Enyaq ab 2021) speisen über ISO 15118-2 mit der Erweiterung **VW VAS** zurück — die muss in der Ambibox-Oberfläche unter den Ladeprotokollen eingeschaltet sein. Ist in der Ambibox **„Force Discharge“** aktiv, entlädt sie auch Autos, die das nicht freigeben, etwa über **DIN 70121**

## Einrichtung

Du findest die Wallbox unter **Einstellungen** → Tab **Wallbox**. Den Tab gibt es nur, wenn im Tab **System** der **Expertenmodus** eingeschaltet ist. Im Einrichtungsassistenten kommt sie nicht vor.

| Feld | Bedeutung |
|---|---|
| **Typ der Wallbox** | „Keine“ oder „Ambibox (ambiCHARGE)“. Erst mit der Ambibox erscheinen die übrigen Felder |
| **Adresse der Ambibox (IP oder Hostname)** | Pflichtfeld. Nur die Adresse, z.B. `192.168.1.70` statt `http://192.168.1.70/`. Eine URL wird beim Speichern automatisch gekürzt |
| **Modbus-Port** | Vorgabe 502 |
| **Modbus-Unit-ID** | Vorgabe 1. Nur ändern, wenn die Ambibox hinter einem Gateway hängt, das die Geräte durchnummeriert |
| **Ladepunkt** | 1 bis 10, Vorgabe 1. Bei einer einzelnen Wallbox ist es der erste |
| **Vorzeichen des Leistungssollwerts** | „Negativ = laden (Vorgabe)“ oder „Positiv = laden“. Gilt für alles, was der Optimizer an die Wallbox schreibt: den manuellen Test und „Auto als Batterie“. Die Anzeige hängt nicht davon ab |
| **Entladen erlauben** | Vorgabe aus. Erst damit darf das Auto Strom zurückgeben: im Testbetrieb der Knopf **Entladen**, bei „Auto als Batterie“ der Bereich, in dem das Auto das Haus versorgt. Ausgeschaltet wird das Auto nur geladen |

> [!WARNING]
> **Entladen auf eigene Gefahr.** Rückspeisen belastet den Akku des Autos zusätzlich. Mit **„Force Discharge“** entlädt die Ambibox auch Autos, deren Hersteller das Rückspeisen nicht vorsieht (etwa über DIN 70121). Das kann Akku, Batteriemanagement und Ladeelektronik des Autos beschädigen, Fehler im Fahrzeug auslösen und die Garantie kosten. Im schlimmsten Fall überhitzt der Akku oder es kommt zum Brand. Schalte **Entladen erlauben** nur ein, wenn der Hersteller des Autos das Rückspeisen freigibt oder du dieses Risiko bewusst trägst.

**Verbindung testen** liest die Wallbox einmal mit den eingetragenen, noch nicht gespeicherten Werten und schreibt nichts. Klappt es, siehst du: ob ein Fahrzeug angesteckt ist, Ladestand und Kapazität, Ladeprotokoll und die „Steuerbarkeit laut Wallbox“. Vergleiche das mit der Anzeige der Ambibox. Schlägt der Test fehl, prüfe zuerst, ob Modbus TCP in der Ambibox freigeschaltet ist.

_Typ, Adresse, Port, Unit-ID und Ladepunkt starten die Integration beim Speichern neu. Das Vorzeichen gilt sofort._

## Anzeige in der Statuskarte

Das Auto hat eine eigene Box in der Statuskarte:

- **Angesteckt:** „Auto“ mit Ladestand in %, rechts der Zustand der Ladesitzung („Lädt“, „Pausiert“ …). Darunter ein Balken mit dem Ladestand und die Energie im Akku. Meldet das Auto einen Zielladestand, steht er als Strich im Balken und als „Ziel … %“, wenn bekannt mit der Zeit bis zur Abfahrt. Die Leistung steht nicht in der Box, sondern wie beim Heizstab bei den Messwerten (siehe unten).
- **Nicht angesteckt:** „Kein Fahrzeug angesteckt“, wenn nötig mit „Stecker ziehen und neu anstecken“.
- **Wallbox antwortet nicht:** „Wallbox nicht erreichbar“ mit Adresse und letztem Fehler.
- **Störungen** der Wallbox oder der Fahrzeugbatterie stehen rot darunter.
- **Mit „Auto als Batterie“** kommen zwei Zeilen dazu: **Automatik** (was sie gerade tut) und **Abfahrt**. Mit **ändern** öffnen sich die Knöpfe „morgen 7:00“, „in 2 h“, eine eigene Uhrzeit und „weiß nicht“ (siehe unten). Ist keine Abfahrt gesetzt oder ist sie abgelaufen, stehen die Knöpfe gleich offen.
- **Läuft ein Testbetrieb**, steht unten in der Box ein Hinweis mit Richtung, Leistung und Restzeit und dem Knopf **Beenden**.

Auch die übrige Statuskarte kennt das Auto:

- **Werte-Ansicht:** ein eigener Wert **Auto** (violett) mit der Leistung und „lädt“, „speist zurück“ oder „steht“, dazu der Ladestand.
- **Energiefluss:** ein Kreis **Auto** oben links, gegenüber dem Heizstab, mit der Leistung (↓ lädt, ↑ speist zurück) und dem Ladestand, der auch als Rand umläuft. Kurze Leitungen führen zur PV und zum Netz darunter; versorgt das Auto das Haus, erscheint dafür eine eigene Leitung. Die Tageswerte stehen mit Wallbox unten links. Ohne angestecktes Auto bleibt der Kreis blass mit „kein Auto“.

Die Leistung des Autos stammt in Werte-Ansicht und Energiefluss aus derselben Messung wie PV, Batterie und Netz, damit die Summe zum Hausverbrauch passt. Ob das Auto lädt oder zurückspeist, liest der Optimizer aus dem Batteriezustand, den die Ambibox meldet. Die Anzeige stimmt also, egal welches Vorzeichen das Gerät verwendet.

Dazu gibt es vier Sensoren:

| Sensor | Inhalt |
|---|---|
| **Auto Status** | Zustand der Ladesitzung als Text („Lädt“, „Pausiert“, „Kein Fahrzeug angesteckt“ …) oder „Ambibox nicht erreichbar“. Details (Ladeprotokoll, Steuermodus, Kapazität, Batteriegesundheit, Temperatur, Ladezyklen, Höchstleistungen, Abfahrt) stehen in den Attributen |
| **Auto Ladestand** | Ladestand in %. Ohne angestecktes Auto „nicht verfügbar“ — sonst stünde dort der Wert des letzten Fahrzeugs |
| **Auto Ladeleistung** | Leistung in kW — positiv beim Laden, negativ beim Rückspeisen, wie bei der Hausbatterie |
| **Auto Energie Ladesitzung** | Geladene Energie der laufenden Sitzung in kWh, beginnt bei jeder Sitzung bei null. Die zurückgespeiste Energie steht im Attribut |

_Antwortet die Ambibox nicht, stehen die drei Messwert-Sensoren auf „nicht verfügbar“. So bleibt kein alter Ladestand stehen, wenn das Auto weg ist._

## Manueller Lade- und Entladetest

Den Test findest du unter **Einstellungen** → Tab **Wallbox**, in der Karte **Testbetrieb** unter den Wallbox-Einstellungen. Die Karte gibt es nur im **Expertenmodus**; ohne angestecktes Fahrzeug steht dort nur „Kein Fahrzeug angesteckt“.

- **Leistung** in kW: ab 0,5, höchstens so viel, wie die Wallbox als Stellbereich meldet (ohne Angabe 11 kW)
- **Dauer** in Minuten: 1 bis 60, Vorgabe 15. Mit Ziel-Ladestand bis 480 (8 Stunden), leer = 8 Stunden
- **Bis Ladestand** (optional): Ziel-Ladestand des Autos. Laden endet, sobald das Auto ihn erreicht, Entladen, sobald es darauf gefallen ist. Leer = nur nach Zeit. Der Test startet nicht, wenn die Wallbox keinen Ladestand des Autos meldet oder das Ziel schon erreicht ist. Fällt der Ladestand während des Tests aus, läuft er weiter, endet dann aber spätestens 60 Minuten nach dem Ausfall
- Knöpfe **Laden** und **Entladen**. **Entladen** gibt es nur mit **Entladen erlauben**. Handelt das Auto kein Rückspeisen aus (etwa DIN 70121), heißt der Knopf **Entladen (ohne Freigabe)**, und darüber steht eine rote Warnung. Der Test läuft dann trotzdem, weil die Ambibox das Entladen erzwingt; im Aktivitätsprotokoll steht beim Start „Fahrzeug ohne Rückspeise-Protokoll“

Während des Tests zeigt die Karte „Handbetrieb läuft“ mit Richtung, Leistung, Ziel-Ladestand, Restzeit und dem geschriebenen Sollwert in Watt, dazu den Knopf **Stoppen**. Die Karte bleibt dabei aktuell: Restzeit, Zustand und das Ende des Tests (Ziel erreicht, Zeit um, Fehler der Wallbox) erscheinen von selbst, ohne den Tab zu wechseln. Noch nicht gespeicherte Eingaben auf der Einstellungsseite bleiben dabei erhalten.

In der Statuskarte steht während des Tests nur ein kurzer Hinweis mit dem Knopf **Beenden** — so lässt sich der Test auch vom Dashboard aus stoppen.

Starten und stoppen dürfen nur **Administratoren** von Home Assistant.

Fünf Sicherungen, weil das Verhalten des Geräts nicht ganz bekannt ist:

- **Nachschreiben:** Der Sollwert wird alle 10 Sekunden neu geschrieben. Ein einmal geschriebener Wert startet keine Sitzung, nach rund einer Minute meldet die Wallbox „Fehler“.
- **Höchstdauer:** Nach der eingestellten Zeit, spätestens nach 60 Minuten (mit Ziel-Ladestand nach 8 Stunden), stoppt der Test von selbst. Er endet auch, wenn das Auto abgesteckt wird.
- **Ende mit der Integration:** Wird die Integration beendet oder neu geladen, stoppt der Test.
- **Falsche Richtung:** Arbeitet die Wallbox nach einer Minute in die Gegenrichtung (sie entlädt, obwohl du **Laden** gedrückt hast, oder umgekehrt), bricht der Test ab: „Die Wallbox arbeitet in Gegenrichtung — Vorzeichen-Einstellung prüfen.“
- **Wallbox gibt auf:** Meldet die Wallbox während des Tests „Fehler“ oder das Fahrzeug als „nicht steuerbar“, endet der Test sofort, und der Grund steht unter den Knöpfen. Meldet sie den Fehler schon beim Start, bekommt sie eine Minute Zeit. Beim bisher einzigen beobachteten Fall kam die Ambibox aus „Fehler“ erst wieder heraus, als das Auto neu angesteckt wurde.

Beim Stoppen schreibt der Optimizer 0 W und danach bis zu drei Minuten weiter 0 W, bis sidOS wieder „steuerbar“ meldet. Lädt oder entlädt die Box 20 Sekunden nach dem Stopp noch mit mehr als 0,5 kW, beendet der Optimizer den Ladevorgang hart an der Ladestation. Das steht dann als „Wallbox: weitergelaufen nach dem Stopp“ im Aktivitätsprotokoll. Bei einem Test am 12.12.2026 lud die Box nach dem Stopp noch eine Minute mit 9,8 kW weiter. Meldet die Wallbox das Fahrzeug im Nachlauf nicht mehr als voll steuerbar, entscheidet sidOS selbst über das Laden: Dann endet der Nachlauf ohne harten Stopp.

Der Start wird verweigert, wenn kein Fahrzeug angesteckt ist, wenn die Wallbox es als nicht steuerbar meldet und — nur beim Entladen — wenn **Entladen erlauben** aus ist. Der Grund steht unter den Knöpfen. Schaltest du **Entladen erlauben** während eines Entladetests aus, endet der Test beim Speichern.

> [!WARNING]
> **Der Test ist für jemanden, der am Auto steht.** Er ist keine Ladesteuerung für den Alltag. Starte ihn nur, wenn du Wallbox und Fahrzeug dabei beobachtest.

## Auto als Batterie (Beta)

Mit dem Schalter **Auto als Batterie** in den Wallbox-Einstellungen steuert der Optimizer das Auto selbst, solange es angesteckt ist und die Wallbox es als **voll steuerbar** meldet. Bei „Nur begrenzbar“ nimmt die Wallbox keinen Sollwert an und lädt nach ihrer eigenen Logik, etwa nach Tarif; die Automatik greift dann nicht ein, und in der Statuskarte steht das bei „Automatik“. Endet die Automatik, hält der Optimizer nur dann 0 W nach, wenn er in den letzten drei Minuten selbst Leistung angefordert hat. Eine Ladung, die sidOS selbst führt, stoppt er nicht. Was er tut, hängt vom Ladestand des Autos ab. Eingestellt wird das mit Reglern auf einer Leiste von 0 bis 100 %: drei mit **Entladen erlauben**, sonst zwei (ohne „Hausverbrauch decken ab“). Die Farben zeigen die Bereiche, ein Strich den Ladestand des angesteckten Autos:

| Ladestand | Was passiert |
|---|---|
| unter **Mindestladezustand** (Vorgabe 50 %) | Das Auto lädt sofort, auch aus dem Netz, mit der **Ladeleistung unter dem Mindestladezustand** (Vorgabe 6 kW, einstellbar von 1,4 bis 22 kW), bis es 1 Prozentpunkt über dem Mindestladezustand steht. Die Hausbatterie gibt dafür nichts her, sie versorgt weiter nur das Haus. |
| bis zur **Ladegrenze** (Vorgabe 100 %) | Das Auto lädt nur mit PV-Überschuss, also mit dem, was die Hausbatterie nicht nimmt und sonst ins Netz ginge. |
| über **„Hausverbrauch decken ab“** (Vorgabe 85 %, mindestens 5 Prozentpunkte über dem Mindestladezustand, nur mit **Entladen erlauben**) | Die Energie über dieser Schwelle darf das Haus versorgen. Der Fahrplan rechnet sie ein: Reicht die PV nicht für den Hausverbrauch, deckt zuerst das Auto den Rest, erst danach die Hausbatterie. Entladen wird nur so viel, wie das Haus gerade braucht. Die Hausbatterie lädt das Auto dabei nie. Meldet das Auto der Wallbox keine Entladeleistung, gilt der Wert der Wallbox, sonst 11 kW. |

Ins Netz speist das Auto nicht. Speist die Hausbatterie nach Plan ins Netz ein, wartet das Auto so lange: Es lädt nicht und entlädt nicht.

„Hausverbrauch decken ab“ muss mindestens 5 Prozentpunkte über dem Mindestladezustand liegen; der Regler lässt sich nicht näher heranschieben. Sonst würde das Auto aus dem Netz geladen und gleich wieder ins Haus entladen.

Die **Kapazität des Autos** (kWh, Pflichtfeld) musst du eintragen, die meisten Autos melden sie der Wallbox nicht. Nimm die nutzbare Kapazität laut Datenblatt.

**Abfahrt** (nur mit **Entladen erlauben**, ohne den Schalter fehlt die Zeile in der Statuskarte): In der Statuskarte kannst du angeben, wann das Auto wieder wegfährt („morgen 7:00“, „in 2 h“ oder eine Uhrzeit). Ist eine Abfahrt bekannt, rechnet der Plan vom Auto nur so viel Energie mit, wie das Haus bis dahin braucht. So verlässt er sich nicht auf Energie, die morgens mit dem Auto wegfährt. Eine Abfahrt, die du in der Ambibox-App eingestellt hast, gilt auch. Ohne Angabe oder nach einer abgelaufenen Abfahrt rechnet der Plan, als bliebe das Auto da. Die Angabe gilt bis zum Abstecken.

Die Automatik läuft nur im Modus **Ein** ohne Pause. Ein Handtest hat Vorrang. Beim Abstecken, im Modus Aus oder bei einer Pause schreibt der Optimizer 0 W und überwacht den Stopp wie beim Handtest. Was die Automatik gerade tut, steht in der Statuskarte und im Aktivitätsprotokoll.

Damit die Hausbatterie das Auto beim Laden aus dem Netz nicht mitversorgt, begrenzt der Optimizer ihre Entladung so lange auf den Hausverbrauch. Das können alle sieben Wechselrichter, Victron nur, wenn die Integration „Max. Wechselrichterleistung“ auf −1 setzen kann; bei Kostal, Sigenergy und Victron ist es am Gerät noch nicht nachgewiesen. Geht das bei deinem Gerät nicht, startet das Netzladen des Autos nur, solange die Hausbatterie nicht entlädt.

## Offene Punkte

Drei Fragen beantwortet der Hersteller nicht. Dafür gibt es den manuellen Test:

1. **Wie lange gilt ein Sollwert?** Ob die Ambibox einen Wert ohne Nachschreiben verwirft, ist nicht dokumentiert. Gemessen: ohne Nachschreiben nach rund 60 Sekunden „Fehler“.
2. **Welches Vorzeichen heißt Laden?** Steht nirgends. Die Vorgabe „Negativ = laden“ folgt der einzigen bekannten anderen Umsetzung. Bei falscher Richtung bricht der Test nach einer Minute selbst ab. Passiert gar nichts oder kommt diese Meldung, stell das Vorzeichen in den Einstellungen um und teste noch einmal.
3. **Was macht die Ambibox selbst?** Sie regelt mit ihrem eigenen Energiemanagement (sidOS). Was passiert, wenn der Optimizer gleichzeitig einen Sollwert schreibt, ist nicht beschrieben.

**Wie der Optimizer die Box führt:** sidOS führt die Ambibox zweimal, als Ladestation und als Speicher. Der Test schreibt den Sollwert an den **Speicher**. So machen es auch andere Energiemanager, etwa Solar Manager. Die Ambibox zeigt dann unter „Modus“ **„Externe Steuerung“**, und ihre eigenen Knöpfe („Sofort Laden“ usw.) sind gesperrt, solange der Optimizer führt. Bis 2.1.100 ging der Sollwert direkt an die Ladestation. Das Auto lud zwar, aber sidOS stand auf „Inactive“ und regelte daneben mit seiner eigenen Logik weiter. Diesen Weg gibt es seit 2.1.103 nicht mehr. Meldet eine Box keinen Speicher-Block, startet der Test nicht. Was sidOS gerade tut, steht im Aktivitätsprotokoll als „sidOS: …“.

Achte beim Test darauf:

- Lädt oder entlädt das Auto in die gewählte Richtung, mit ungefähr der gewählten Leistung?
- Fällt die Leistung zwischen zwei Nachschreib-Zeitpunkten weg oder springt sie?
- Ändert die Ambibox die Leistung von sich aus?
- Hört das Auto nach **Stoppen** oder nach Ablauf der Zeit wirklich auf?
- Was zeigt die Ambibox unter „Modus“ während und nach dem Test?

Was die Wallbox wann gemeldet hat, steht im **Aktivitätsprotokoll** am Ende des Dashboards (Filter „Wallbox“). Dort steht jeder Statuswechsel mit Uhrzeit, Leistung, Ladestand des Autos und Steuerbarkeit, außerdem Start und Ende jedes Tests mit dem Grund.
