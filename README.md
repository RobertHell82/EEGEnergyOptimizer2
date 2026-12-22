# EEG Energy Optimizer

> Gesteuert wird ausschließlich über einen **LP-Fahrplan-Optimierer** (aus [EngagePV/chamo](https://gitlab.com/EngagePV/chamo) von Harald Geyer): Er rechnet jede Minute einen Plan über 48 Stunden und setzt ihn am Wechselrichter durch. Feste Zeitfenster und Zustandsregeln gibt es nicht — das Verhalten entsteht aus den Preisen. Technische Details: [CHAMO.md](CHAMO.md).

HACS-kompatible Home Assistant Integration für vorausschauendes Batteriemanagement, optimiert für Energiegemeinschaften (EEG) im DACH-Raum.

## Funktionen

- **Fahrplan-Optimierung** — rechnet jede Minute aus den Einspeisepreisen den erlösbesten Lade- und Entladeplan über 48 Stunden. Feste Zeitfenster gibt es nicht: Zeigt der Preisverlauf keinen Mehrwert, plant der Fahrplan auch keine Einspeisung
- **Einspeisetarife, die sich selbst aktualisieren** — OeMAG, Energie AG „Team Sonne Float“, aWATTar SUNNY oder der Börsen-Spotpreis; die Monatstarife auch als Hochrechnung für den laufenden Monat, statt einen Monat hinterherzulaufen
- **Fahrplan-Steuerung** — setzt den Plan alle 30 Sekunden am Wechselrichter durch: Ladelimit und erzwungene Entladung, nachgeführt an den Messwerten, mit Not-Aus und Failsafe
- **Einspeisegrenze** — plant um die Exportgrenze des Netzbetreibers herum und hebt das Ladelimit an, wenn die Einspeisung trotzdem an der Grenze klebt
- **Energiegemeinschaften** — die Bedarfsprognose deiner EEG-Community (PeakShare, energy agent oder OpenADR 3.1 nach dem EEG-Profil, Beta) wird zum Auf- bzw. Abschlag auf den Basistarif und geht so direkt in den Fahrplan ein; im Dashboard ist die Bedarfskurve sichtbar. Ohne Prognose rechnet der Fahrplan mit einer festen Abnahmequote
- **Heizstab** (Beta) — ein Fronius Ohmpilot als zweite Senke: Der Optimierer plant die Wärme mit, wenn sie mehr bringt als die Einspeisung, und die Steuerung führt den Heizstab dem Plan nach. Statt abgeregelt zu werden, geht der Überschuss in den Puffer — aber nur echter PV-Überschuss, nie Strom aus der Batterie
- **Wallbox** (Beta) — eine bidirektionale Ambibox wird ausgelesen: Ladezustand und Ladeleistung des Fahrzeugs stehen in der Statuskarte, ein manueller Ladetest ist möglich (Entladen nur mit dem Schalter „Entladen erlauben“). Der Optimizer steuert das Auto nur mit der Option „Auto als Batterie“ (Beta); sonst schreibt er außer im manuellen Test nichts an die Wallbox
- **PV-Prognose** — Solcast Solar, Forecast.Solar oder eigene Berechnung (Open-Meteo-Wetter als Mittel aus drei Wettermodellen, Anlage mit mehreren Ausrichtungen und Grenze je Wechselrichter direkt im Panel, ohne Konto, kalibriert sich an der eigenen Messung) mit 7-Tage-Ausblick
- **Prognosevergleich** — die zweite Quelle läuft mit, ohne zu steuern; jeden Morgen werden beide Prognosen festgehalten und im Dashboard gegen die Messung gestellt (Diagramm je Tag, Abweichung der letzten 30 Tage)
- **Verbrauchsprofil** — lernt den stündlichen Verbrauch aus den HA-Recorder-Daten, getrennt nach Werktag und Wochenende/Feiertag
- **Live-Dashboard** — Sidebar-Panel mit Energiefluss, Fahrplan und Ist-Verlauf, Bedarfskurve der Gemeinschaft, Geldbilanz, Einspeise-Karte (was ins Netz ging, wie viel davon aus der Batterie, wie viel die Gemeinschaft genommen hat), Bezug-Karte (Netzbezug, Kosten zum Bezugspreis der Viertelstunde, höchste Viertelstunde) — beide je Tag, Monat, Jahr oder gesamt, mit Blättern in vergangene Zeiträume — und Aktivitätsprotokoll. Die Steuerung lässt sich pausieren — für eine Dauer oder bis die Batterie einen Ladestand erreicht hat
- **Batterie aus dem Netz laden** (Beta, alle Wechselrichter, bei SolaX nur Gen4/Gen5; Expertenmodus) — schafft die Sonne das Ladeziel nicht, darf der Fahrplan Netzstrom zukaufen, aber nur in Viertelstunden, in denen er billiger ist als der Strom, den die Batterie danach in der Nacht ersetzt (Spot-Bezug, Bezug aus der Gemeinschaft oder zeitvariable Netzentgelte)
- **Bezugsspitze** — misst den Netzbezug je Viertelstunde und die Monatsspitze, nach der sich ab 2027 der Leistungspreis des Netzentgelts richtet, samt Richtwert der Netzkosten (die Messung selbst steuert nichts)
- **Spitzenkappung** (Beta) — hält den Netzbezug je Viertelstunde unter einer eingestellten Grenze: zuerst mit einer Spitzenreserve in der Batterie, die aus dem Verbrauch der letzten Wochen berechnet wird, danach durch Abschalten eingetragener Verbraucher
- **Diagnose der Ansteuerung** — schreibt auf Knopfdruck jeden Steuerbefehl einmal an den Wechselrichter und prüft, ob er angenommen wird, sich zurücklesen lässt und an den Messwerten wirkt (*Einstellungen → System → Ansteuerung prüfen*)
- **Einrichtungsassistent** — schrittweises Onboarding mit automatischer Sensorerkennung

### EEG-Statistik

Der EEG Energy Optimizer sendet anonymisierte Diagnose- und Wirksamkeitsdaten an die EEG (ein Backend auf Cloudflare, das der Verein Energiewende Ansfelden betreibt). Damit lassen sich Schwachstellen schneller finden und die Wirksamkeit der EEG-Steuerung über mehrere Anlagen hinweg auswerten — ohne Personenbezug. Die Funktion ist bei **neuen Installationen standardmäßig aktiv**; deaktivieren und vollständig löschen lässt sie sich jederzeit im Panel unter *Einstellungen → System → EEG-Statistik*. Bestehende Installationen behalten ihre vorherige Einstellung (Default war zuvor *aus*).

#### Was übermittelt wird

| Kategorie | Frequenz | Inhalt |
|-----------|----------|--------|
| **Profil** | bei Setup, Restart, Settings-Change | App-Version, HA-Version, Wechselrichter-Typ, Batterie-Kapazität, PV-Peak, Prognose-Quelle, Länder-ISO-Code, Name der EEG-Community und Bedarfsquelle (sofern eine Gemeinschaft aktiv ist; keine OpenADR-Adresse, kein API-Schlüssel), gefilterte Settings (Whitelist) |
| **Failure** | bei Auftreten (mit Dedup) | Zeitstempel, Kategorie, Schweregrad, gehashte Fehlermeldung, Kontext-JSON |
| **Momentaufnahme** | alle 30 Minuten (gesammelt übertragen) | Zeitstempel, Ladestand, PV-, Haus-, Netz- und Batterieleistung, Modus (Ein/Aus — im Datensatz als `ein` bzw. `test`, der alte Name von Aus), was die Steuerung gerade tut (Laden begrenzt, Entladung, Netzladung, Freigabe, Not-Aus, Failsafe), der Mindest-Ladestand des Fahrplans |
| **Bilanztag** | einmal täglich nach 04:00; nach dem Update einmalig das Archiv (bis 400 Tage) | Die Energiemengen der Einspeise-Karte je Bilanztag (04:00–04:00): eingespeist, davon aus der Batterie, davon an die Gemeinschaft, PV, Netzbezug, Haus- und Heizstabverbrauch, Eigenverbrauch, Anteil im Modus Ein, ob die Batterie wie im Standardbetrieb lief, ob der Gemeinschaftsanteil aus einer Abnahmequote stammt (fest eingestellt oder per OpenADR), die höchste Viertelstunde Netzbezug des Tages mit Uhrzeit (Bezugsspitze), dazu die drei Einspeisemengen (eingespeist, aus der Batterie, an die Gemeinschaft) im simulierten Standardbetrieb — **keine Geldbeträge** |
| **Prognosetag** | einmal täglich, nur mit eingeschaltetem Prognosevergleich oder steuernder eigener Prognose; nach dem Update einmalig das Archiv (bis 400 Tage) | Der Prognosevergleich je Kalendertag: gemessene PV-Erzeugung und was die Fremdquelle (mit ihrem Namen, Solcast oder Forecast.Solar) und die eigene Berechnung am Morgen vorhergesagt haben (mit und ohne Kalibrierung), als Tagessumme mit mittlerer Abweichung je Quelle und in Halbstunden, dazu wann die Prognosen festgehalten wurden, ob der Tag vollständig gemessen ist und ob er erst spät festgehalten wurde |
| **Tagesbilanz** | einmal täglich | PV-Erzeugung, Verbrauch und Einspeisung des Vortags, höchste Leistung, Ladestand am Anfang und Ende, dazu PV- und Verbrauchsprognose für denselben Tag aus dem Fahrplan des Vorabends und dem von zwei Tagen davor |
| **Diagnoselauf** | nur nach einer von Hand gestarteten Diagnose der Ansteuerung | Das Protokoll des Laufs: welche Befehle an den Wechselrichter gingen (Art, Leistung, Ziel-Ladestand), ob er sie annahm (mit dem Fehlergrund des Treibers), zurückgelesene Stellwerte (Bezeichnung und Wert, **ohne Entity-IDs**), die Messreihe je Schritt (Ladestand, PV-, Batterie-, Netz- und Hausleistung im 5-s-Raster) und das Ergebnis je Bereich — ohne Einstellungen |

Die Settings-Whitelist enthält ausschließlich numerische/kategorische Konfigurationswerte (Tarife, Batterie-Leistungsgrenze, Anzahl und kWp-Summe der PV-Flächen etc.) — **keine Entity-IDs**, keine Sensor-Namen.

#### Was nicht übermittelt wird

- Keine Entity-IDs / Sensor-Namen
- Keine IP-Adressen (werden serverseitig nicht persistiert)
- Kein Anlagenname, keine Adresse, keine Geokoordinaten
- Keine Mitgliedsdaten der Energiegemeinschaft
- Keine sonstigen personenbezogenen Daten

#### Identifikation

Pro Anlage wird einmalig eine zufällige **UUIDv4** + ein **API-Key** erzeugt und lokal gespeichert. Es gibt keinen Bezug zu HA-Account, IP, Hardware-ID oder sonstigen Identifikatoren. Beim Klick auf „Daten löschen“ werden alle Daten dieser Anlage serverseitig kaskadiert gelöscht und die UUID lokal entfernt.

#### Tarife der Energiegemeinschaften (kein Teil der Telemetrie)

Mit aktiver Energiegemeinschaft holt die Integration alle sechs Stunden die Tarifliste vom selben Server (`/v1/tarife`). Steht deine Gemeinschaft darin (derzeit die Gemeinschaften der Energiewende Ansfelden), übernimmt der Fahrplan deren Sätze automatisch, auch einen schon angekündigten nächsten Quartalstarif zum Stichtag. Geholt wird immer die **ganze** Liste, ohne Kennung und ohne Namen deiner Gemeinschaft — der Server sieht nur, dass eine Anlage Tarife abruft. Das läuft unabhängig von der Zustimmung zur Telemetrie; abschalten lässt es sich im Block der Gemeinschaft mit **Eigene Werte verwenden**.

## Unterstützte Wechselrichter

Alle sieben werden vom Fahrplan **gesteuert** (Ladelimit und erzwungene Entladung), nicht nur ausgelesen. Victron läuft noch als Feldtest:

| Wechselrichter | Anbindung | Guide |
|---|---|---|
| **Fronius Gen24** | direkt per Modbus TCP (SunSpec Model 124) | [Guide](docs/guides/fronius.md) |
| **Huawei SUN2000** | via [Huawei Solar](https://github.com/wlcrs/huawei_solar); Single oder Master/Slave (mehrere Wechselrichter + Batterien), direkt am Dongle oder über EMMA | [Guide](docs/guides/huawei.md) |
| **Kostal Plenticore** | direkt per Modbus TCP | [Guide](docs/guides/kostal.md) |
| **Sigenergy SigenStor** | via [Sigenergy-Integration](https://github.com/TypQxQ/Sigenergy-Local-Modbus) | [Guide](docs/guides/sigenergy.md) |
| **SMA Smart Energy** | direkt per Modbus TCP (externes Batteriemanagement) | [Guide](docs/guides/sma.md) |
| **SolaX Gen4+** | via [solax_modbus](https://github.com/wills106/homeassistant-solax-modbus) | [Guide](docs/guides/solax.md) |
| **Victron ESS** (Feldtest) | via eingebaute Integration [Victron GX](https://www.home-assistant.io/integrations/victron_gx/) (MQTT); Multiplus/Quattro mit GX-Gerät, ein- oder dreiphasig | [Guide](docs/guides/victron.md) |

Wie weit jedes Gerät erprobt ist und was noch offen ist, steht in [docs/wechselrichter-status.md](docs/wechselrichter-status.md).

## Installation

1. HACS in Home Assistant öffnen
2. Oben rechts auf die drei Punkte klicken
3. „Benutzerdefinierte Repositories“ auswählen
4. Repository-URL `https://github.com/RobertHell82/EEGEnergyOptimizer2` eingeben und als Kategorie „Integration“ wählen
5. „Hinzufügen“ klicken und „EEG Energy Optimizer“ installieren
6. Home Assistant neu starten

Ausführliche Schritt-für-Schritt-Anleitungen (inkl. HACS-Installation, Wechselrichter-Anbindung und PV-Prognose-Einrichtung) gibt es in der **[Dokumentation](docs/README.md)**.

## Konfiguration

Nach der Installation die Integration hinzufügen:

**Einstellungen > Geräte & Dienste > Integration hinzufügen > EEG Energy Optimizer**

Das Sidebar-Panel **EEG Energy Optimizer** führt in sieben Schritten durch die Einrichtung — was in jedem Schritt abgefragt wird, steht in der [Installationsanleitung](docs/installation/eeg-integration.md#4-einrichtungsassistent):

Willkommen · Wechselrichter · Batterie · PV-Prognose · Anlage & Batterie · Tarife & Gemeinschaft · Zusammenfassung

## Funktionsweise

### Fahrplan

Jede Minute rechnet die Integration einen **linearen Optimierungs-Fahrplan** über 48 Stunden (15-Minuten-Raster): Welche Viertelstunde lädt, hält oder entlädt die Batterie, und was geht dabei ins Netz. Grundlage sind das gelernte Verbrauchsprofil, der Batteriezustand, die PV-Prognose (bei Solcast inklusive echtem p10-Worst-Case-Pfad; die eigene Berechnung übernimmt bei eingeschaltetem Prognosevergleich das p10-Verhältnis von Solcast oder, nach 14 Vergleichstagen, einen aus der eigenen Messung gelernten Faktor) und die konfigurierten Preise.

### Gesteuert wird über Preise

Der Fahrplan kennt keine Zeitfenster und keine Zustände — er kennt nur einen **Preis je Viertelstunde**. Die Einspeisevergütung ist eine Zeitreihe aus zwei Teilen:

1. **Basistarif** — was du bekommst, wenn die Energie nicht in einer Gemeinschaft landet. Zur Wahl stehen ein fester Wert und vier Quellen, die sich selbst aktualisieren:
   - **OeMAG-Monatstarif** — zuletzt veröffentlicht oder für den laufenden Monat hochgerechnet (aus Börsenpreis und österreichischer PV-Erzeugung, Abweichung im Mittel 0,2 ct)
   - **Energie AG „Team Sonne Float“** — Referenzmarktwert Photovoltaik § 13 EAG minus Abschlag, ebenfalls veröffentlicht oder hochgerechnet; die Variante *Loyal Float* mit ihrer Mindestvergütung von 2 ct ist wählbar
   - **aWATTar SUNNY** — fester Monatstarif, beide Vertragsvarianten
   - **Börsen-Spotpreis** (EPEX AT/DE über die aWATTar-API) — als Zeitreihe je Stunde, mit Cent- und Prozentabschlag des Vermarkters
2. **Auf- und Abschlag der Energiegemeinschaften** — hat eine Gemeinschaft in einer Viertelstunde Bedarf, steigt der Preis; hat sie Überschuss, sinkt er.

Der Optimierer maximiert daraus den Erlös über 48 Stunden: Wo eine Kilowattstunde mehr wert ist, wird eingespeist; wo sie weniger wert ist, wird geladen oder gehalten.

**Mit aktiver Energiegemeinschaft heißt das konkret:** Die Integration holt
die Bedarfsprognose der Gemeinschaft (PeakShare, energy agent oder OpenADR) und
rechnet sie in den Preis ein. Braucht die Gemeinschaft in einer Viertelstunde Strom, ist deine
Kilowattstunde dort mehr wert — der Fahrplan hält sie bis dahin zurück und
speist dann ein. Hat die Gemeinschaft dagegen selbst Überschuss, sinkt der
Wert, und es lohnt sich eher, die Batterie zu laden. Genau daraus entsteht
das Verhalten, das man von außen als „abends einspeisen“ kennt: nicht als
Uhrzeit, sondern weil dann der Bedarf da ist.

Vergütet wird ohnehin nur, was die Gemeinschaft tatsächlich abnimmt: Der
Anteil, den sie in dieser Viertelstunde nicht braucht, geht zum Basistarif an
den Reststromlieferanten. Deshalb bringt es nichts, in eine Überschussstunde
der Gemeinschaft einzuspeisen — und der Fahrplan tut es auch nicht.

> **Erkennt die Optimierung keinen Mehrwert, passiert nichts.** Ist der Einspeisepreis nachts nicht besser als tagsüber, wird nachts **nicht** eingespeist. Es gibt keine feste Nachtentladung, kein Zeitfenster und keine Automatik „abends entladen“ — ohne Preisunterschied bleibt die Batterie, wo sie ist.

Auf die absolute Höhe der Preise kommt es dabei kaum an, auf ihren **zeitlichen Verlauf** sehr: Gemessen genügen rund zwei Cent Unterschied, um Energie in die richtige Viertelstunde zu verschieben.

Weitere Steuergrößen im Fahrplan:

| Größe | Wirkung |
|---|---|
| **Mindest-Ladestand** | Harte Untergrenze — darunter wird nicht entladen. Höchstens 20 Prozentpunkte unter dem Maximum-Ladestand, damit ein nutzbarer Bereich bleibt. Hält der Wechselrichter selbst eine höhere Reserve zurück (Backup-Ladestand), gilt diese |
| **Maximum-Ladestand** | Obergrenze der Planung (Vorgabe 100 = bis voll laden) |
| **Ladeziel am Abend** | Optional, Expertenmodus: Zum Ende der PV-Zeit soll die Batterie mindestens so voll sein, soweit die Sonne es ohne Netzbezug hergibt (Vorgabe 100 %, leer = aus) |
| **Vormittags bevorzugt netzdienlich** | Optional, Expertenmodus: Bis zur eingestellten Uhrzeit (Vorgabe 11 Uhr) geht PV-Überschuss lieber ins Netz, die Batterie lädt mittags mit voller Leistung, soweit es sich ausgeht. Gesteuert über einen Bonus auf die Vormittags-Einspeisung (Vorgabe 5 ct, nur im Plan, nicht in der Bilanz) |
| **Einspeisegrenze** | Maximale Leistung am Netzanschluss, um die herum geplant wird |
| **Alterungskosten der Batterie** | Preis pro umgesetzter kWh — ein zu kleiner Preisunterschied lohnt den Zyklus nicht. Vorgabe 1 ct, im Expertenmodus einstellbar; bei der Entladung in die Gemeinschaft ist der Wert die Schwelle (Vergütung plus Alterungskosten) |
| **Arbeitspreis** | Was der Lieferant je kWh verlangt (inkl. MwSt) — bewertet Strom, der sonst aus dem Netz gekauft werden müsste |
| **Netzbereich** | Bestimmt die Netzgebühr: Das Netznutzungsentgelt der Netzebene 7 kommt aus der Systemnutzungsentgelte-Verordnung (Rechtsinformationssystem des Bundes), täglich aktualisiert. Für Sonderfälle lässt sich die Gebühr auch von Hand eintragen |
| **Zeitvariable Netzentgelte** | Der Sommer-Nieder-Arbeitspreis (SNAP, April–September 10–16 Uhr) und ab 1. Oktober 2027 der Winter-Nieder-Arbeitspreis (WiNAP, Oktober–März 23–5 Uhr) senken die Netzgebühr. Voraussetzung ist die viertelstündliche Messung beim Netzbetreiber |

Für die Standardvergütung (der Basistarif — Nachtsatz nur bei der Quelle „Fester Wert“) und getrennt davon für die Gemeinschaften lässt sich je ein **Nachtsatz** mit eigenem Nachtfenster hinterlegen.

### Steuerung

Alle 30 Sekunden hält die **Steuerung** den zuletzt gerechneten Fahrplan gegen die Messwerte und setzt ihn am Wechselrichter durch. Rechnen und Steuern sind strikt getrennt: Der Optimierer schreibt nie selbst, nur die Steuerung.

- **Plant der Slot Laden und keine Einspeisung** (ohne Wärme und Abregelung, Maximum-Ladestand 100 %), wird der Wechselrichter freigegeben: Sein Automatikmodus lädt ohnehin den ganzen Überschuss, auch den über der Prognose („Normalbetrieb (Plan lädt den ganzen Überschuss)“).
- **Plant der Slot sonst Laden**, wird das Ladelimit auf die Planleistung gesetzt. Die **Ladelimit-Nachführung** hebt es schrittweise an, wenn die gemessene Einspeisung an der Einspeisegrenze klebt (stille Abregelung), und nimmt es mit Hysterese wieder auf den Planwert zurück.
- **Plant der Slot Einspeisung aus der Batterie**, wird eine erzwungene Entladung gestartet. Die **Entlade-Nachführung** rechnet die gemessene Hauslast auf die geplante Netzleistung auf, damit die geplante Einspeisung tatsächlich am Netzanschluss ankommt.
- **Plant der Slot nur Entladung für das Haus**, wird der Wechselrichter freigegeben — das erledigt sein Automatikmodus selbst.
- **Plant der Slot nichts**, kommt es auf die Sonne an: Erwartet er keinen PV-Überschuss (Nacht, trüber Nachmittag), wird freigegeben — ein Ladelimit hielte nichts frei und sperrte nur fremdes Laden („Normalbetrieb (kein PV-Überschuss)“). Mit Überschuss und Platz in der Batterie bleibt das Laden blockiert (Ladelimit 0) — sonst würde der Automatikmodus Überschuss laden, den der Plan einspeisen will. Ist die Batterie voll, wird gar nicht eingegriffen.
- **Plant der Slot Laden aus dem Netz** (Beta, alle Wechselrichter, bei SolaX nur Gen4/Gen5), lädt der Wechselrichter mit der geplanten Leistung bis zum geplanten Ladestand, PV zuerst, den Rest aus dem Netz („Netzladung x kW bis y %“).
- **Ist ein Heizstab eingerichtet**, führt die Steuerung ihn im selben Takt nach: geregelt auf „Einspeisung ≈ 0“, gedeckelt auf die geplante Wärme. Der Sollwert geht alle 20 Sekunden an den Ohmpilot, weil dessen Watchdog nach 50 Sekunden abschaltet.

Sicherheitsnetze:

- **Not-Aus:** Netzbezug über 1 kW in drei aufeinanderfolgenden Läufen während einer Entladung → die Entladung wird gestoppt und bis zum nächsten Slotwechsel gesperrt.
- **Wirkungskontrolle:** Liefert die Batterie während einer befohlenen Entladung sechs Läufe lang (drei Minuten) weniger als die Hälfte der Vorgabe, wird die Entladung gestoppt und neu gesetzt — höchstens zweimal je Viertelstunde, danach meldet die Statuskarte das Problem.
- **Failsafe:** Fehlt länger als 15 Minuten ein brauchbarer Fahrplan, wird der Wechselrichter einmalig in den Automatikmodus freigegeben.
- **Totbänder:** Geschrieben wird nur bei relevanter Änderung (> 200 W bzw. ≥ 1 Prozentpunkt Ziel-SOC) — das minimiert Schreibzugriffe.
- **Schreibbremse:** Lehnt der Wechselrichter einen Befehl ab, wird er nicht in jedem Lauf wiederholt, sondern mit wachsendem Abstand (bis zu fünf Minuten).

### Modus

Der Schalter im Dashboard entscheidet, ob gesteuert wird:

| Modus | Rechnen | Schreiben |
|---|---|---|
| **Ein** | jede Minute | Ladelimit und Entladung werden gesetzt |
| **Aus** | jede Minute | nichts — der Fahrplan wird nur angezeigt |

Beim Wechsel von Ein auf Aus werden gesetzte Steuerwerte zurückgenommen: Der Wechselrichter wird freigegeben und läuft wieder in seinem Automatikmodus, es bleibt kein Ladelimit stehen.

Für eine begrenzte Zeit geht das auch ohne den Schalter anzufassen: Die **Pause** im Dashboard verhält sich wie „Aus“ und endet von selbst — nach einer gewählten Dauer (¼ bis 48 Stunden) oder sobald die Batterie einen Ladestand erreicht hat. Sie übersteht einen Neustart; in Automationen gibt es dafür die Dienste `eeg_energy_optimizer.pause` und `eeg_energy_optimizer.aufheben`.

**Der vollständige Ablauf eines Steuerungslaufs — mit Diagrammen zum Herzeigen — steht in [docs/steuerung.md](docs/steuerung.md).**

### Einspeisegrenze

Viele Netzbetreiber begrenzen die maximale Einspeiseleistung (z. B. 4 kW). Kennt der Fahrplan diese Grenze, plant er so, dass möglichst nichts abgeregelt wird: Der Überschuss geht bis zur Grenze ins Netz, die Batterie lädt bevorzugt in den Stunden, in denen die Erzeugung über der Grenze liegt. Klebt die gemessene Einspeisung trotzdem an der Grenze, hebt die Ladelimit-Nachführung das Ladelimit an. Details in der Anleitung [Einspeisegrenze](docs/guides/einspeisegrenze.md), im Panel im Schritt „Anlage & Batterie“.

## Voraussetzungen

- Home Assistant 2025.1.0 oder neuer
- Einer der oben genannten **Wechselrichter mit Batteriespeicher**. Jeder braucht die passende Integration in Home Assistant: Fronius, Kostal Plenticore und SMA Solar sind eingebaut und liefern die Messwerte, gesteuert wird bei diesen drei zusätzlich direkt per Modbus TCP (am Wechselrichter zu aktivieren). Huawei Solar, Sigenergy und SolaX Modbus kommen über HACS. Victron GX ist eingebaut (ab Home Assistant 2026.5) und übernimmt Messen und Steuern
- Eine PV-Prognose: Solcast Solar, Forecast.Solar oder die eigene Berechnung der Integration (braucht nur den Standort in Home Assistant)

## Lizenz

MIT
