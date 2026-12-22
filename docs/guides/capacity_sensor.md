# Huawei Akkukapazität-Sensor aktivieren

Bei Huawei Solar ist der Sensor für die Akkukapazität ab Werk ausgeschaltet (ein „Diagnostic-Sensor“). So schaltest du ihn ein:

1. Gehe zu **Einstellungen → Geräte & Dienste**.
2. Klicke auf **Huawei Solar**.
3. Klicke auf dein **Batterie-Gerät** (z. B. „LUNA2000“).
4. Scrolle nach unten zur Liste der Entitäten (einzelne Werte und Schalter).
5. Klicke auf **„+ x Entitäten sind deaktiviert“**.
6. Suche **„Akkukapazität“** (englisch benannt: **„Rated capacity“**).
7. Klicke auf die Entität und dann auf **„Aktivieren“**.
8. Warte ca. 30 Sekunden, bis der Sensor Daten liefert.

_Der Sensor heißt meist `sensor.batterien_akkukapazitat` oder `sensor.batteries_akkukapazitat` und zeigt die Kapazität in Wh (z. B. 15000 für 15 kWh)._

_**Tipp:** Findest du den Sensor nicht, kannst du die Kapazität im Assistenten auch von Hand eingeben („Manuell eingeben“)._
