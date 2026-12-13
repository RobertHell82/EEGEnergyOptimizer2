# Herkunft dieses Ordners

Der Fahrplan-Optimierer in diesem Ordner stammt aus dem Projekt
**[EngagePV/chamo](https://gitlab.com/EngagePV/chamo)** und wurde vollständig
von **Harald Geyer** geschrieben. Übernommen mit seiner Zustimmung; das
Urheberrecht bleibt bei ihm.

Ursprungs-Commit:
[`de2570bf`](https://gitlab.com/EngagePV/chamo/-/commit/de2570bf01b57fa21235e832b1cc5c779d7b2f3c)
(„Draft: Add optimization layer", 23.08.2026). Er liegt in der Git-Historie
dieses Repos unverändert und unter seiner Autorschaft vor — eingespielt per
`git am`, danach folgen unsere Änderungen als getrennte Commits.

## Was von Harald ist

| Datei | Zustand |
|-------|---------|
| `opt.py` | Haralds `opt.py` (Stand `rh_review` 4af69c7) mit Abweichungen (`LOCAL CHANGE`): Paketimport (§ 0), die beiden Hooks (§ 3, 5), Ausgabe `heater` und ungeclipptes `battery_ub` |
| `blackoutreserve.py` | Haralds Reserve-Rechnung; seine Lösbarkeitsschranke ersetzt durch unsere (§ 2–2c, 4, Ladeziel § 3, Netzladen § 5, 5a) |
| `model_lp_highs.py` | Haralds LP auf highspy (Stand `rh_review` 4af69c7); Heizstab (§ 1), Netzladen je Slot (§ 5), nur Überschuss ohne Freigabe (§ 5a) |
| `config_dummy.py` | unverändert (Stand `rh_review` 4af69c7) |
| `opt_test.py` | unverändert (Stand `rh_review`) |
| `timetableopt` | unverändert (Stand `rh_review`) |

## Was wir geändert haben

Alle Abweichungen sind im Code mit `LOCAL CHANGE (see README.md n)` markiert
(`grep -n "LOCAL CHANGE" *.py`). Ein `diff` gegen Haralds drei Dateien zeigt
genau diese Blöcke und sonst nichts.

### Basis seit 2.1.102: Haralds Drei-Dateien-Struktur

Harald hat `opt_highs.py` im Dezember 2026 zerlegt: `opt.py` (Parameter,
Ausgabe, pandas), `blackoutreserve.py` (Reserve) und `model_lp_highs.py` (das
LP, pandas-frei, in **Energie je Slot** statt Leistung — b97bc31). Dazu kamen
Netzladen mit Verlusten (`ac_to_battery`, `dcdc_efficiency`,
`acdc_efficiency`, 39a5f6b/77cb5f6), ein konfigurierbares Endziel
(`battery_end_target`, 4189c5e), das weiche Bezugslimit
(`max_gridimport_cost`, `free_gridimport_limit`, 0e7cbe0) und die
Umbenennung `max_grid_cost` → `max_gridexport_cost`. Seit 2.1.102 ist das
unsere Basis; `opt_highs.py` ist weg.

Was sich in der Physik geändert hat und wie `HAConfig` es auffängt:

* **Verluste auf der AC-Seite.** Die gestuften Batterieverluste zieht das
  Modell jetzt im `ac_constr` ab, vorher auf der DC-Seite (also mal
  `ac_efficiency`). `HAConfig.battery_resistance` ist deshalb
  `BATTERIE_WIDERSTAND · ac_efficiency` — derselbe Verlust wie vorher, mit dem
  `forderungen.py` und die Vergleichsrechnung rechnen. Unsere Schranke in
  `blackoutreserve.py` rechnet auf DC zurück (`r / ac_efficiency`).
* **PV → Batterie** geht bei Harald durch `dcdc_efficiency` (Vorgabe 0,97).
  `HAConfig` setzt 1,0 wie bisher; einen eigenen Wandlerverlust kennen weder
  `forderungen.py` noch die Vergleichsrechnung.
* **Netz → Batterie** geht durch `acdc_efficiency` = 0,95. Vorher war Laden
  aus dem Netz im Modell verlustfrei (siehe § 5).
  Weil die Batterieverluste jetzt über den Zähler gehen, rechnet
  `forderungen.ladeleistung_aus_netz` die Netzgrenze je Slot auf die
  Ladeleistung zurück, inklusive der Verluste einer gleichzeitigen PV-Ladung.
  Sonst lag der Bezug um die Verluste über der Grenze (bis 0,14 kW).
  Netzladen lohnt sich jetzt erst, wenn der Strom nach Wandlung und
  Verluststufe billiger ist. Bei knappem Preisabstand lädt der Plan lieber
  aus der PV und kauft dafür das Haus zu — seit 2.1.105 nur noch in den
  freigegebenen Slots (§ 5a).
* Die Preise in `parameters` sind €/kWh, nicht mehr € je Slot.
  `HAConfig._lage` teilt deshalb nicht mehr durch `p2e`.

Nachweis über den Replay-Korpus: siehe „Umstieg 2.1.102“ unten.

### 0. Paketimport

`opt.py` importiert `blackoutreserve` und `model_lp_highs` bei Harald als
flache Module. In Home Assistant ist `chamo/` ein Package, also zuerst
relativ, flach nur als Rückfall (Haralds Skripte laufen weiter).

### Basis seit 2.1.97: Haralds HiGHS-Fassung

Bis 2.1.96 war `opt_highs.py` Haralds **optlang**-Fassung (`opt-optlang.py`,
später `opt_optlang.py`), die über einen eigenen Adapter (`highs_adapter.py`)
auf HiGHS lief — optlang braucht `swiglpk`, das es für Alpine/musl (HA OS)
nicht gibt ([`../../../CHAMO.md`](../../../CHAMO.md)). Harald schreibt seit
05.09.2026 eine eigene Fassung direkt auf `highspy`, und dort entstehen seine
Korrekturen zuerst (84e65ed „highs only“). Mit der alten Basis war jede davon
erst aus seiner Schreibweise in unsere zu übersetzen und jeder Vorschlag an
ihn zurück. Seit 2.1.97 ist seine `opt_highs.py` die Basis, der Adapter ist
weg.

Nachgewiesen vor dem Wechsel, alt (Adapter) gegen neu, über den ganzen
Replay-Korpus (91 Pläne wie archiviert, jeder dritte in allen Varianten —
277 Rechnungen): keine Rechnung ohne Fahrplan, keine Regelverletzung mehr
oder weniger, **Zielwert, Netzbezug und Einspeisung gleich** in jeder
Rechnung. In 45 Rechnungen verteilt das LP die Batterieleistung anders —
gleich gute Lösungen, die der Solver über einen anderen Weg findet (die
Variablen liegen in anderer Reihenfolge im Modell). `battery_ub` zeigt im
letzten Slot jetzt die Endstand-Grenze (§ 4), vorher die Reserve.

Rechenzeit von `opt()`: etwa das Zwei- bis Dreifache (48 → 144 ms auf dem
Entwicklungsrechner, 192 Slots). Der Solver ist nicht langsamer, der
Modellaufbau ist es — je Slot ein `addVariable` mit `.loc[Zeitstempel]`.
Variablen gesammelt anzulegen (`addVariables` mit Arrays) holt etwa zwei
Drittel davon auf, bitgleich; das ist ein Vorschlag an Harald, keine eigene
Abweichung. Eine Fehlermeldung ist schlechter geworden: Eine Variable mit
`lb > ub` (so § 7) meldet highspy nur noch als „Failed to add variable to
the model.“, der Adapter nannte Variable und Schranken.

### 1. Heizstab als bewertete Senke

`heater` (DC-Energie je Slot) steht in der DC-Schranke neben `pv_to_ac` und
der Batterieladung, nimmt also nur, was sonst abgeregelt würde. Er geht mit
dem Wärmewert (AC-seitig, mal `ac_efficiency`) in die Zielfunktion und ist
doppelt gedeckelt: je Slot durch Leistung und PV-Überschuss, je Kalendertag
durch das Pufferbudget (`data['day']` aus `opt.py`). Die Ausgabespalte
`heater` ist ein Teil von `discard`.

Ohne Leistung, Wärmewert **und** Budget wird nichts davon gebaut — dann ist
das Modell Zeile für Zeile das alte (Regressionstest
`test_ohne_heizstab_identisch`). Ausführlich in `../../../CLAUDE.md`.

### 2. Reserve nur aus Überschuss, nie aus dem Bestand

Die dynamische Notstrom-Reserve (`bor`) wird auf das gedeckelt, was der
Speicher haben *kann*. Diese Schranke war eine reine Lösbarkeitsgarantie
(„Make sure, that the system remains solveable") und rechnete mit *Inhalt +
gesamter PV-Erzeugung*. Das ist zu großzügig: Das Haus lebt von derselben
Energie, und was nicht mehr in den vollen Speicher passt, geht ohnehin ins
Netz. Die Schranke ließ deshalb Reserve-Forderungen durch, die zwar
erreichbar waren — aber nur, wenn man den Hausverbrauch **zukauft**, statt
ihn aus dem Speicher zu nehmen.

Gemessen an der Anlage Ansfelden am 21.09.2026 (16,6 kWh, Mindest-Ladestand
10 %, Bezug 21,05 ct, Einspeisung 3,9 ct):

| | |
|---|---|
| Reserve-Forderung für den nächsten Morgen | 4,14 kWh |
| ohne Netzbezug erreichbar | 0,87 kWh |
| Netzbezug im Plan / im Standardbetrieb | 5,43 / 2,31 kWh |
| tiefster geplanter Ladestand | 30,2 % (Boden: 10 %) |
| Ergebnis gegen Standardbetrieb | **−0,51 €** |

Im Archiv der Anlage wiesen 36 von 119 Plänen aus sieben Tagen einen
negativen Vorteil aus, und zwar synchron dazu, wie oft die Reserve band.

Verschärft ist die Frage, nicht der Mechanismus: nicht mehr „kann der
Speicher das haben?", sondern „kann er das haben, ohne dass jemand Strom
kauft?". Der Stand wird dafür Slot für Slot fortgeschrieben — Batterie
zuerst, Rest aus dem Netz, begrenzt bei leer und bei voll. Eine kumulierte
Summe genügt nicht: Sobald der Speicher einmal voll war, ist der übrige
Überschuss ins Netz gegangen und darf nicht weiter mitgezählt werden.

Die Reserve bleibt in Kraft — sie verlangt weiterhin, dass Überschuss in den
Speicher geht statt ins Netz (an denselben Reihen bindet sie in 18 Slots).
Sie kann nur nicht mehr verlangen, dass vorhandene Energie liegen bleibt,
während das Haus sie braucht. Die Schranke kann die Reserve ausschließlich
**senken**.

Nebenbefund, der nicht mit korrigiert ist: `bor_limit` setzt den Deckel in
Slots mit PV-Überschuss auf die volle Batteriekapazität und nur in
Defizit-Slots auf den eingestellten `max_blackout_reserve`. Ein eingestelltes
„keine Reserve" gilt damit nur in der Hälfte der Slots, und die Grenze
zwischen beiden Fällen ist scharf: Am 22.09.2026 um 09:00 lag der
Worst-Case-Pfad **37 W** über der Hauslast — hätte er 37 W darunter gelegen,
wäre der Deckel 0 statt 14,94 kWh gewesen. Nach der Korrektur ist das
folgenlos, weil die Schranke dahinter greift; gemeldet ist es trotzdem.

### 2a. Die Schranke rechnet auch die Ladeleistung (22.09.2026)

Dieselbe Schranke, ein zweiter Durchgang. Sie prüfte, ob die geforderte
Energie **da** ist, nicht ob sie **rechtzeitig hineinpasst**: Jede
überschüssige Kilowattstunde galt als sofort im Speicher. Bei viel PV und
wenig Ladeleistung eilt der gedachte Füllstand dem wirklichen davon, und die
Reserve fordert einen Ladestand, den die Batterie bis dahin nicht erreichen
kann. Anders als beim ersten Fall bekommt man dann keinen teuren Plan,
sondern **gar keinen**: Das Modell ist unlösbar.

Anlage Ansfelden, 16,5 kWp PV — die Batterie hängt am kleineren der beiden
Wechselrichter und nimmt 4,1 kW auf:

| | |
|---|---|
| Reserve-Forderung für 13:45 | 14,94 kWh |
| mit 4,1 kW bis dahin erreichbar | 9,58 kWh |
| Folge | `Solver-Status: infeasible`, kein Fahrplan |

Am 21. und 22.09.2026 stand die Anlage deshalb stundenlang ungesteuert, an
beiden Tagen um die Mittagszeit — nur dann läuft der gedachte Füllstand
schnell nach oben, und nur dann ist die Nacht weit genug weg, dass die
Reserve das ganze Nachtdefizit verlangt.

`steps` wird jetzt nach oben auf `battery_power_limit · p2e` geklemmt.
Bewusst nur nach oben: Ein Entladeschritt, der schneller fällt, als die
Batterie kann, senkt den Stand und macht die Schranke damit konservativer —
er kann nie eine unerreichbare Forderung durchlassen.

Gemessen über 336 Szenarien (Startzeit × Ladestand × PV-Spitze × Nachtlast):
39 hatten keine Lösung, nach der Korrektur lösen **alle 336 mit vollem
18-Stunden-Fenster**. Die Reserve verliert nichts.

Tests: `test_reserve_verlangt_nie_mehr_als_ohne_netzbezug_erreichbar`,
`test_fahrplan_kauft_nicht_mehr_als_der_standardbetrieb`,
`test_reserve_bleibt_wirksam`, `test_viel_pv_wenig_ladeleistung_ergibt_einen_plan`
und `test_reserve_verlangt_nie_mehr_als_die_ladeleistung_schafft` in
`tests/test_schedule.py`, mit den echten Prognosereihen der Anlage als Fixture.

### 2b. Die Schranke gilt für das Ende des Slots (08.10.2026)

`bor[i]` begrenzt `battery_free[i]`, und das ist laut Bilanz-Nebenbedingung
(`battery_free = battery_free.shift(fill_value=c.battery_free) + Fluss`) der
Stand **nach** Slot i. Die Schranke aus Abschnitt 2 schrieb aber den Stand
**vor** dem Schritt in `reachable`. In einem Defizit-Slot liegt der Stand am
Beginn um die Hauslast des Slots über dem am Ende. Eine Forderung genau auf
dem Stand am Beginn verbot deshalb jede Entladung in diesem Slot, und das Haus
kaufte seine Last zu. Das ist genau das, was Abschnitt 2 ausschließen soll.

Sichtbar wurde es mit der Untergrenze des Ladeziels vor dem Termin
(Abschnitt 3), die nachts in jedem Slot greift: Im ersten Slot des Plans
kaufte das Haus 0,52 kW, obwohl die Batterie bei 70 % stand. Die Schranke
hängt jetzt den Stand nach dem Schritt an. In Überschuss-Slots lässt sie
damit eine Viertelstunde Laden mehr zu, was die Batterie in diesem Slot
tatsächlich schafft (der Schritt ist weiter auf die Ladeleistung gedeckelt).

Die beiden Eigenschaftstests aus Abschnitt 2/2a vergleichen jetzt mit dem
Stand nach dem Schritt.

### 2c. Die Schranke rechnet mit den Verlusten des Modells (28.10.2026)

Der dritte Durchgang an derselben Schranke. Sie rechnete jeden Schritt mit
pauschal `2 · battery_resistance` Verlust (8 %). Das Modell selbst verliert
weniger: bis 0,1 C nichts, bis 0,2 C `battery_resistance` der Leistung
darüber, oberhalb das Doppelte (`battery_high1_p` / `battery_high2_p` in
`dc_p`). Die Schranke lag damit unter dem, was das Modell tatsächlich
erreicht, und das Modell verkaufte die Differenz.

Schädlich wird das, wenn die Schranke bindet, also beim unerreichbaren
Ladeziel (Abschnitt 3). Anlage Linz, 26.10.2026, 15,8 kWh: ab 10 Uhr war das
Ziel 100 % nicht mehr zu schaffen. Jeder Plan wollte trotzdem 0,18 kW je
sonnigem Slot einspeisen, rund 0,3 kWh bis zum Termin. Der Executor setzte
dafür ein Ladelimit auf die Planleistung, statt freizugeben, und bei
wechselhafter Sonne ging jede Spitze darüber ins Netz: 1,9 kWh statt der
geplanten 0,36. Die Batterie endete bei 81 %.

Der Schritt nimmt jetzt die Umkehrung der Verlustfunktion: die
Batterieleistung `p` mit `p + Verluste(p)` = Überschuss beim Laden und
`p − Verluste(p)` = Fehlbetrag beim Entladen. Das ist genau der Weg, den das
Modell gehen kann (Netz 0, jeder Überschuss in die Batterie), also nie mehr,
als es erreicht. Die Klemmung auf die Batterieleistung aus 2a bleibt, ebenso
die Netzlade-Erreichbarkeit aus Abschnitt 5, die dieselbe Funktion nutzt.

Nachgerechnet über alle 875 Pläne aus dem Archiv der Anlage (20.–27.10.2026):
54 Pläne mit unerreichbarem Ziel speisten vorher bis zum Termin ein
(21,2 kWh), danach 8, und diese erreichen jetzt 100 %. Kein Plan wurde
unlösbar, keiner kauft mehr zu, kein Termin liegt tiefer.

`HAConfig.ladeziel` und `ladeziel_termine` rechnen mit denselben gestuften
Verlusten (`_ladeleistung_aus_dc` / `_entladeleistung_fuer_dc` in
`schedule.py`). Tests: `tests/test_erreichbarkeit_verluste.py`, geprüft gegen
eine eigene Bisektion über die Verlustfunktion.

Nebenbefund, damals nicht mit korrigiert: Liegt `battery_power_limit` unter
0,2 C des Modellfensters, war die Obergrenze von `battery_high2_p` negativ —
seit 29.11.2026 behoben, siehe § 7.

### 3. Ladeziel zum Ende der PV-Zeit (04.10.2026)

Eine Vorgabe des Betreibers, kein Modellfehler: „Abends soll die Batterie
voll sein, auch wenn es sich nach den Preisen nicht lohnt.“ In Grünbach lag
OeMAG ab dem 01.10.2026 über dem Tagessatz der Gemeinschaft; eine
gespeicherte Kilowattstunde war nachts nichts mehr wert als mittags, und der
Fahrplan lud nur noch, was das Haus über Nacht braucht (73–85 % statt voll).
Das ist aus Sicht der Preise richtig — es gibt nur keinen Parameter, der die
Vorgabe ausdrückt:

* `bor` verlangt den größten Fehlbetrag der nächsten 18 Stunden, also gerade
  die Nacht.
* `max_blackout_reserve` hält die Reserve auch in Defizit-Slots und sperrt
  damit die Nachteinspeisung — der verworfene Weg (siehe `CLAUDE.md`).
* `fullcharge_try` kommt dem am nächsten, hängt aber eine Endbedingung an:
  `battery_free` im letzten Slot = 0, also voll am Horizontende, wann immer
  das ist — um 3 Uhr früh ohne Netzladen unlösbar.

Die Änderung sind vier Zeilen direkt vor der Schranke aus Abschnitt 2: Hat
die Konfiguration eine Methode `ladeziel(parameters, surplus)`, geht deren
Mindestinhalt je Slot als Untergrenze in `bor` ein — **vor** der Kappung auf
das ohne Netzbezug Erreichbare. Damit gelten dieselben Garantien wie für die
Reserve: kein Zukauf, keine unerreichbare Forderung. Welcher Slot das Ziel
trägt (je Kalendertag der letzte mit Überschuss), steht in `HAConfig.ladeziel`
in `schedule.py`, nicht hier. Dort fällt auch ein Ziel weg, von dem aus der
Plan bis zum Horizontende nicht mehr auf Haralds Endstand (halb voll) käme —
sonst wäre das LP unlösbar.

Ohne die Methode, oder mit Ladeziel aus (überall 0), ist `bor` unverändert,
denn `bor` ist schon nach unten bei 0 geklemmt. Upstream wäre das sauberer als
Aufteilung von `fullcharge_try` in „voll zum Ende der PV-Zeit“ und
„voll am Horizontende“; vorgeschlagen ist das.

Nachgerechnet an allen archivierten Plänen von Grünbach (27.09.–04.10.2026)
mit Ladeziel 100 %: alle **1004 Pläne lösbar**, in keinem mehr Netzbezug als
ohne Ladeziel. 1462 Ziel-Termine, geplanter Ladestand dort im Median 100 %,
am tiefsten 59,8 % — an trüben Tagen das, was die PV hergab.

Seit 08.10.2026 liefert `HAConfig.ladeziel` nicht nur am Termin einen Wert,
sondern auch davor: den Inhalt, der nötig ist, damit das Ziel auch auf dem
vorsichtigen Pfad (`parameters.min_production`) noch erreicht wird, rückwärts
vom Termin gerechnet. Der Hook hier bleibt unverändert, nur die Werte sind
andere. Anlass war eine Anlage in der Schweiz: Erwartet waren 29 kWh, der Plan
speiste davor 8 kWh ein, es kamen 21 kWh, und abends standen 77 % statt 100 %.

Tests: `tests/test_ladeziel.py`.

### 4. Endstand nur, soweit die PV hinkommt (12.10.2026)

Ohne `fullcharge_try` legt `opt()` den letzten Slot auf halben Inhalt fest
(`battery_free.iloc[-1] = battery_capacity / 2`). Das ist eine Gleichung, keine
Untergrenze: Startet die Batterie unter halb und bringt die Sonne sie im
Horizont nicht dorthin, gibt es ohne Netzladen keinen Weg — das LP ist
unlösbar, es gibt keinen Fahrplan, nach 15 Minuten greift der Failsafe.

Nachgerechnet am Grünbach-Plan vom 04.10.2026 (16,6 kWh, Mindest-Ladestand
20 %, Endstand also 60 %), PV skaliert, Start bei 25 %:

| PV im Horizont | vorher | mit `no_grid_charging = False` | jetzt |
|---|---|---|---|
| 101 / 20 kWh | lösbar | identisch | identisch |
| 5 kWh | `infeasible` | kauft 5,8 kWh **nur für den Endstand** | lösbar, hält 25 % |
| 0 kWh | `infeasible` | kauft 5,8 kWh **nur für den Endstand** | lösbar, hält 25 % |

Aufgefallen ist es nicht, weil das LP noch keinen Winter erlebt hat: Es
braucht zwei fast sonnenlose Tage und eine Batterie unter der Mitte des
Modellfensters — Dezembernebel.

Der Endstand ist jetzt *min(halb, PV-erreichbar)*. PV-erreichbar heißt: Die
Batterie hält, was sie hat, und nimmt jeden Überschuss-Schritt auf (dieselben
`steps` und dieselbe Ladeleistungsgrenze wie in Abschnitt 2a); das Haus darf
dabei aus dem Netz leben. Bewusst nicht der Stand aus `reachable`
(„Haus zuerst aus der Batterie“): Der liegt an trüben Tagen auch dann unter
halb, wenn halb erreichbar wäre, und hätte Pläne geändert, die heute lösbar
sind. So ändert sich nur, was vorher keine Lösung hatte.

Gleichzeitig Voraussetzung für Netzladen (`no_grid_charging = False`):
Sonst wird die Endbedingung zum Kaufbefehl.

**Seit 02.12.2026 bei Harald gelöst** (9c5fa9a, Antwort auf unseren MR !1):
Das Endziel ist keine Gleichung mehr, sondern eine Forderung an `bor` im
letzten Slot (`bor.iloc[-1] = battery_end_target`). Es läuft damit durch die
vorhandene Lösbarkeitsgarantie, statt sie ein zweites Mal zu rechnen; nach
oben begrenzt `battery_free_lb.iloc[-1]` auf das Endziel. Mit seiner eigenen
Schranke („Inhalt + PV“, sinkt nie) ist das genau *min(halb, PV-erreichbar)*.

Bei uns bleibt davon eine Zeile Abweichung: Unsere Schranke (§ 2) ersetzt
seine und rechnet „Haus zuerst aus der Batterie“. Durch sie gekappt fiel das
Endziel an trüben Tagen von halb auf fast leer — über 277 Rechnungen aus dem
Replay-Korpus in 147 ein anderer Endstand (typisch 50 → 5–15 %), in 8 ein
anderer laufender Slot, mehr Einspeisung am Horizontende. Der LOCAL-CHANGE-
Block setzt das Endziel deshalb nach unserer Kappung auf *min(halb,
PV-erreichbar)* wie bei Harald. Übernähme Harald unsere Schranke, bräuchte
er dieselbe Zeile.

Tests: `tests/test_endstand.py`; die Gegenprobe (`RUECKBAU["4"]`) setzt den
alten festen Endstand wieder ein und muss unlösbar werden.

### 5. Netzladen in ausgewählten Slots (12.10.2026, Beta)

„Batterie aus dem Netz laden": Schafft die Sonne das Ladeziel nicht, darf der
Plan zukaufen — nur in Slots, in denen Netzstrom billiger ist als der Strom,
den die Batterie danach ersetzt. Haralds Modell kennt dafür nur den globalen
Schalter `no_grid_charging` (`dc_p ≥ 0` in jedem Slot oder in keinem). Ein
Parameter, der „in diesen Slots, bis zu dieser Leistung" ausdrückt, fehlt.

Die Änderung hat drei Teile, alle hinter einer Methode
`netzladen(parameters, surplus)` der Konfiguration. Sie liefert je Slot, wie
viel die Batterie über die PV hinaus laden darf (≤ 0, kW DC), oder `None`.
`opt.py` fragt beide Hooks einmal ab (gleiches `surplus`-Objekt, der Cache in
`HAConfig` rechnet die Forderungen nur einmal) und reicht sie als Spalten
`ladeziel` / `netzladen` weiter:

* **Obergrenze von `ac_to_battery` je Slot** (AC-Energie, aus der DC-Grenze
  mal `dcdc / acdc`), auch unter `no_grid_charging`. Wo sie 0 ist, lädt der
  Slot nicht aus dem Netz. Haralds Schalter `no_grid_charging = False` allein
  hieße „in jedem Slot, beliebig viel“.
* **Ladeziel mit eigener Erreichbarkeit.** Das Ladeziel wird gegen einen
  zweiten Füllstandsverlauf gekappt, der in den erlaubten Slots das Haus aus
  dem Netz und die Batterie aus PV plus Netz rechnet. Die Reserve bleibt beim
  Verlauf ohne Kauf — sie kauft nie.
* Liefert die Methode `None` (oder fehlt sie), ist das Modell Zeile für Zeile
  das ohne Netzladen: Das Ladeziel geht wie in Abschnitt 3 vor der Kappung in
  `bor` ein (`test_aus_ist_identisch` in `tests/test_netzladen.py`).

Welcher Slot erlaubt ist, steht in `HAConfig.netzladen` in `schedule.py`:
vor dem Ende der PV-Zeit, Bezugspreis + Alterung + Mindestvorteil unter dem
lastgewichteten Bezugspreis der folgenden Nacht × `ac_efficiency`², und nur
mit veröffentlichtem Preis.

Bis 2.1.101 galt Laden aus dem Netz dem Modell als verlustfrei (die AC-Bilanz
rechnete `dc_p · η` auch für negatives `dc_p`: aus 0,95 kWh Netzbezug wurden
1 kWh in der Batterie). Harald hat das mit `ac_to_battery` behoben
(39a5f6b, korrigiert in 77cb5f6 nach unserem Hinweis auf #4): 1 kWh in der
Batterie kostet jetzt 1/0,95 kWh Netzbezug.

Die Grenze des Hooks ist **netto**: `forderungen.netz_dc_kw` rechnet die
Verluste der ganzen Ladung schon heraus, wo eine Zählergrenze bindet (der
Zähler zahlt sie, `ac_constr`), sonst gilt nur der Wandler (`max_kw · acdc`).
Das Modell lädt in so einem Slot also genau `pv − lb`. Die eigene
Erreichbarkeit des Ladeziels (`blackoutreserve.py`) rechnet deshalb
`step = (pv − lb) · p2e` ohne zweiten Abzug — bis 2.1.104 stand dort
`charge_from(pv − lb)`, und die Mindestladung landete im Plan 1,5–3,3
Punkte unter der Forderung, ohne `abgesenkt` (Review 13.12.2026: 76,7 statt
80 %). `Forderungen.erreichbar` rechnet genauso.

Tests: `tests/test_netzladen.py`, `tests/test_netzladen_abend.py`
(`test_mindestladung_steht_am_termin_ganz`).

### 5a. Außerhalb der freigegebenen Slots nur Überschuss (13.12.2026)

Seit Haralds `ac_to_battery` (2.1.102) gibt es zwei Wege, die Batterie mit
Netzstrom zu füllen: durch den Wechselrichter (`ac_to_battery`, ÷ 0,95)
oder „PV in die Batterie, Haus aus dem Netz“ — die PV bleibt auf dem DC-Bus,
das ist um 5 % billiger und physikalisch das, was ein Hybrid-Wechselrichter
beim Zwangsladen tut. Der zweite Weg war in **jedem** Slot offen, auch ohne
Freigabe und an der Mindestvorteils-Schwelle vorbei (19 ct gegen 20,1 ct:
5,5 kWh), und der Executor führte ihn nie aus: Die Spalte `netzladung`
zählte nur Ladung über die PV hinaus, der Slot wurde zur Freigabe, und der
Automatikmodus deckt zuerst das Haus. Der Plan stieg von 25 auf 50 %, die
Batterie nicht.

Darum, nur wenn der Hook eine Grenze liefert (`ac_to_battery_ub` gesetzt):
In jedem Slot **ohne** Freigabe (`ub ≤ 0`) gilt
`battery_neg + heater ≤ max(0, dc_production − consumption / ac_efficiency)`
— Batterie und Heizstab nehmen dort nur den Überschuss, wie der
Automatikmodus. In freigegebenen Slots bleibt beides offen. `HAConfig`
liefert bei eingeschaltetem Netzladen ohne freien Slot eine Grenze aus
Nullen statt `None`, damit die Schranke auch dann gilt; `blackoutreserve`
behandelt eine Grenze ohne negativen Wert wie keine. Ohne Netzladen (Hook
`None`) bleibt das Modell Haralds — dort ist der Weg weiter offen (an Harald
gemeldet, siehe unten im Bericht 13.12.2026) und wird einfach nicht
ausgeführt.

Ausführungsseite: `schedule.netzladung_kw` zählt seit 2.1.105 alles, was
der Plan über den Überschuss hinaus lädt (Ladung über die PV ÷ η plus die
Hauslast, die die PV wegen der Ladung nicht mehr deckt). Ab 0,1 kW gibt der
Executor den Ladebefehl mit der ganzen Ladeleistung.

Tests: `test_ohne_freien_slot_laedt_die_batterie_nur_den_ueberschuss`
(`tests/test_netzladen.py`), `test_mindestladung_wird_mit_ladebefehl_geplant`
(`tests/test_netzladen_abend.py`), Replay-Regel „ohne Ladebefehl“.

### 6. Solver-Status nach dem Lösen — von Harald übernommen

Keine Abweichung mehr: Harald hat Prüfung und `output_flag` aus unserem MR !3
übernommen (655fa48). Seine Meldung lautet „Solver failed with status:
Infeasible“; `__init__.py` liest das Wort danach für die Telemetrie (und
weiter „Solver-Status:“ aus Meldungen von vor 2.1.102). Zur Herkunft:

In Haralds highspy-Fassung ist das ein echter Fehler, nicht nur eine
schlechte Meldung: Ohne die Prüfung liest `opt()` nach einem unlösbaren
Modell die Spalten einfach aus und gibt **einen Fahrplan aus lauter Nullen**
zurück — `battery` = 0 heißt „voll“, kein Netzfluss, keine Batterieleistung.
Die Steuerung hätte das als gültigen Plan ausgeführt. In der
optlang-Fassung scheiterte die Tabelle wenigstens an `None - None`.

Im selben Block: `model.setOptionValue('output_flag', False)`. HiGHS druckt
sonst sein ganzes Protokoll auf stdout, jede Minute.

### 7. Batterien unter 0,2 C (29.11.2026) — von Harald übernommen

Seit 7a71955 (12.12.2026) wieder upstream, keine Abweichung mehr. Harald hatte die Korrektur am 01.12.2026 wortgleich übernommen. Beim Umbau
auf Energie je Slot (5d3386b, p2e als Array) wurde aus `max(0, …)` aber
`.clip(max = 0)` statt `.clip(min = 0)`. Damit ist die Obergrenze nie
positiv: Für Batterien ab 0,2 C ist die oberste Verluststufe geschlossen,
die Batterie lädt und entlädt **höchstens mit 0,2 C** (gemessen: 10 kWh an
5 kW, Ziel 5 kWh in 4 Slots — infeasible, in 10 Slots maximal 2 kW); für
Batterien darunter wird sie negativ, und highspy baut das Modell gar nicht
(„Failed to add columns to the model.“). An Harald gemeldet, von ihm
in 7a71955 behoben. Zur Herkunft:

Ein Modellfehler bei Harald. Die Verluste sind dreistufig: bis 0,1 C frei,
bis 0,2 C `battery_resistance`, darüber das Doppelte. Die oberste Stufe
reicht von 0,2 C bis zur Batterieleistung — ihre Obergrenze ist
`battery_power_limit − battery_capacity / 5`. Stillschweigend angenommen ist
dabei, dass jede Batterie mindestens 0,2 C kann (in `config_dummy.py`: 7 kW
an 12,5 kWh, 0,56 C). Für Heimspeicher stimmt das nicht: Eine große Batterie
an einem kleinen Wechselrichter liegt darunter, die Obergrenze wird negativ,
und das Modell lässt sich gar nicht erst aufbauen — kein Fahrplan, nicht ein
schlechterer:

    ValueError: Variable 'battery_high2_p_0' hat lb=0 > ub=-0.414486

So am 29.11.2026 an einem Fronius Gen24 mit 33,2 kWh, 5 kW und
Mindest-Ladestand 20 % (Modellfenster 26,5 kWh, 0,2 C = 5,3 kW); vorher
schon in Linz mit 2,5 statt 5 kW (`ub=-0.34`). Unser Modellfenster
(Mindest- bis Maximal-Ladestand) ist kleiner als die volle Kapazität und
macht den Fall seltener, nicht häufiger — mit Haralds voller Kapazität wäre
die Obergrenze dort −1,6 kW.

Die Korrektur: `max(0, …)`. Über 0,2 C kommt eine solche Batterie nie, die
Stufe hat dann die Breite null. Die Leistungsgrenze selbst tragen
`battery_pos` / `battery_neg` (§ 8), nicht diese Variable. Wo die
Obergrenze nicht negativ ist, ist `max(0, x) = x`.

Über `HAConfig` ginge es nur mit einer Falschangabe: die Leistung auf 0,2 C
anheben (das LP plant dann mehr, als die Batterie kann) oder das Fenster
verkleinern (es hält dann Kapazität zurück, die es gibt).

Tests: `tests/test_batterie_unter_02c.py`.

### 8. Batterieleistung je Slot (12.12.2026) — von Harald behoben

Seit der Energie-Formulierung (b97bc31) sind `battery_pos` / `battery_neg`
Energie je Slot, ihre Obergrenze ist aber `battery_power_limit` geblieben —
kW statt kWh. Im 15-Minuten-Raster darf die Batterie damit viermal so viel
laden oder entladen, wie sie kann. Aufgefallen ist es nicht, weil § 7 bei
Harald die Batterie ohnehin auf 0,2 C deckelt. An Harald gemeldet, von ihm
in 0b52c0c/4af69c7 behoben (`battery_delta_limit = p2e · battery_power_limit`).

### 9. Preismaske vor dem Kopieren der Preise (12.12.2026) — von Harald behoben

Die Maske („use battery early“: Einspeisung je Slot um 1e-6 teurer,
Bezug billiger) wird in Haralds `opt.py` erst angewendet, nachdem `data` die
Preise als Arrays kopiert hat; `parameters.feedin_price += …` ersetzt die
Spalte, die Kopie bleibt unverändert. Die Maske erreicht das Modell nie.
An Harald gemeldet, von ihm in 0b52c0c behoben: Die Maske steht wieder vor
`data`. Unsere Hooks (§ 3, 5) werden davor abgefragt, sehen also die
ungemaskierten Preise wie bisher.

## Was von uns ist

* `__init__.py` — hält den Ordner als Python-Package zusammen, ohne pandas in
  den Event-Loop zu ziehen.

## Upstream nachziehen

Haralds Arbeitsstand liegt in seinem Repo
`gitlab.com/HaraldG/fahrplanoptimierer` (privat, Branch `rh_review`; Zugang
mit Token). `config_dummy.py`, `opt_test.py` und `timetableopt` werden
unverändert kopiert.

Seit 2.1.102 ist der Abgleich ein Vergleich dreier fast gleicher Dateien:
`diff --strip-trailing-cr <Haralds Datei> <unsere>` für `opt.py`,
`blackoutreserve.py` und `model_lp_highs.py` zeigt nur die
`LOCAL CHANGE`-Blöcke. Steht dort mehr, hat Harald etwas geändert, das wir
noch nicht haben — oder eine unserer Stellen angefasst. Die Blöcke verteilen
sich so:

1. **Heizstab** (Abschnitt 1) — `model_lp_highs.py`: Variable `heater` mit
   Schranken und Tagesbudget, in der DC-Schranke, Ausgabe; `opt.py`:
   `data['day']`, Spalte `heater`, Docstring.
2. **Reserve-Schranke** (2, 2a, 2b, 2c) — `blackoutreserve.py` unter „Make
   sure, that the system remains solveable": `steps` mit den gestuften
   Verlusten (`charge_from` / `discharge_for`), die Klemmung auf `max_step`
   und der Füllstand am Slot-Ende in `reachable`. Ersetzt Haralds
   `min_available_energy`.
3. **Ladeziel-Hook** (3) — `opt.py` fragt `c.ladeziel(parameters, surplus)`
   ab, `blackoutreserve.py` hebt `bor` vor der Kappung an; `battery_ub` in der
   Ausgabe ungeclippt (`capacity − bor`; Haralds Fassung hebt sie auf
   `capacity − max_blackout_reserve` an — bei uns 0, die Spalte zeigte dann nur
   volle Kapazität statt Ladeziel und Netzforderungen).
4. **Endstand** (4) — `blackoutreserve.py`, direkt nach der Reserve-Kappung:
   `bor.iloc[-1]` neu bemessen, höchstens was die PV allein erreicht.
5. **Netzladen-Hook** (5) — `opt.py` fragt `c.netzladen` ab und rechnet
   `data['ac_to_battery_ub']`; `blackoutreserve.py` die Erreichbarkeit
   `reachable_netz`; `model_lp_highs.py` die Obergrenze von `ac_to_battery`.
Die Korrekturen an seinem Stand (7, 8, 9) hat Harald am 12.12.2026
übernommen; seitdem gibt es keine.
`HAConfig` (`schedule.py`) ist keine Unterklasse von `config_dummy.Config`;
`test_haconfig_bietet_das_api_von_config_dummy` meldet, wenn Harald das
Config-API erweitert (zuletzt `battery_end_target`, `dcdc_efficiency`,
`acdc_efficiency`, `max_gridimport_cost`, `free_gridimport_limit`).

Die Reserve-Korrektur wäre idealerweise upstream aufgehoben; ist sie das,
entfällt sie hier ersatzlos.

### Nachweis vor und nach einem Abgleich

`tests/test_modell_nachweis.py` hält für jede Abweichung fest, **was** sie
sicherstellt, unabhängig davon, **wie** der Code es tut:

* **Regeln** über echte Pläne aus dem Replay-Korpus × Wetter × Ladestand ×
  Ladeleistung: immer ein Fahrplan, kein Zukaufzwang durch Reserve, Ladeziel
  oder Endstand, keine Einspeisung vor einem verfehlten Ladeziel, Heizstab nur
  aus PV-Überschuss. Sie müssen nach jedem Abgleich grün bleiben, egal wie
  Harald eine Stelle löst.
* **Gegenproben**: Je Abschnitt ein echtes Szenario, in dem der Rückbau der
  Änderung (`tests/modell_nachweis.py`, `RUECKBAU`) die Regel verletzt. Ist
  eine Rückbau-Stelle nach dem Abgleich verschwunden, wird die Gegenprobe
  übersprungen. Dann ist zu prüfen, ob Haralds neuer Stand die Regel von sich
  aus einhält (dann entfällt unsere Abweichung) oder ob sie neu zu fassen ist.

Die Vollmessung über alle Pläne druckt `python scripts/modell_nachweis.py`.
Seit Haralds 84e65ed klemmt seine eigene Schranke auf die Ladeleistung, die
Gegenprobe „§ 2 → immer ein Fahrplan“ trägt deshalb nicht mehr (Zeile unten
historisch); „kein Zukaufzwang“ verletzt sein Stand weiterhin. Stand
01.12.2026: Unser Code verletzt keine Regel in keinem Szenario. Die
Rückbauten verletzen sie so oft:

| Abschnitt | Regel | Verletzt |
|---|---|---|
| § 1 | Heizstab nur aus PV-Überschuss | 11 von 552 |
| § 2 | kein Zukaufzwang | 79 von 192 (jeder 15. Plan) |
| § 2 | immer ein Fahrplan | 9 von 288 |
| § 2a | immer ein Fahrplan | 4 von 288 |
| § 2b | kein Zukaufzwang | 18 von 192 |
| § 2c | keine Einspeisung vor verfehltem Ladeziel | 7 von 72 |
| § 4 | immer ein Fahrplan | 30 von 288 |
| § 7 | immer ein Fahrplan | 84 von 288 |

Eine bekannte Grenze von § 2: Die Schranke verhindert, dass die Reserve zum
Kauf **zwingt**. Sie verhindert nicht, dass das LP freiwillig kauft, weil das
billiger ist, als die Reserve verlustbehaftet über 0,1 C zu füllen
(Sigenergy 40 kWh, 01.11.2026: 3,2 kWh Nachtbezug bei 20 ct gegen
18,4 ct Einspeisung). Das ist eine Preisentscheidung, kein Zwang. Die Regel
rechnet deshalb mit verbotenem Netzbezug.

Haralds Stand (01.12.2026, seit 2.1.97 unsere Basis): `opt.py` heißt
`opt_optlang.py`, daneben steht `opt_highs.py` direkt auf `highspy`. In
beiden hat er § 7 übernommen und die
Reserve-Schranke um die Ladeleistung ergänzt
(`dc_production.clip(upper=battery_power_limit)`, sinngemäß unser § 2a).
Nachgerechnet über 17 Korpus-Pläne: Seine Schranke liefert immer einen
Fahrplan (0 von 612 Szenarien ohne, vorher 13), erzwingt aber weiter Zukauf
(146 von 408 Szenarien, zusammen 738 kWh, bis 27 kWh je Plan) — sie zieht den
Hausverbrauch nicht ab und kann nicht sinken. Unsere Schranke (§ 2–2c) bleibt
deshalb; sie ersetzt seine Zeile vollständig. Ebenfalls nicht übernommen: das
Anheben von `battery_ub` auf `capacity − max_blackout_reserve` in der
Ausgabe (§ 3). Abschnitte 1–6 sind bei ihm offen; seine HiGHS-Fassung prüft
den Solver-Status nicht und liefert bei einem unlösbaren Modell still einen
Nullplan (§ 6).
