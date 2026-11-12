# Changelog

## 0.2.0
- Bluetooth-Kopplung: Die BF 500 gibt ohne gekoppelte Verbindung nichts heraus. Die
  Integration koppelt jetzt beim ersten Wiegen. Dafür einmal die SET-Taste an der Waage
  drücken, wenn sie den sechsstelligen Code zeigt.
- Ablauf an einer echten BF 500 geprüft: gespeicherte Wiegungen kommen direkt nach der
  Anmeldung, eine laufende Wiegung wird abgewartet.
- Körperwerte (Fett, Wasser, Muskeln, BMR, Impedanz) werden der richtigen Wiegung zugeordnet.
- Debug-Log zeigt jede Nachricht der Waage als Hex, nie den PIN.
- Neuer Platz: Aktivitätsgrad wird mitgeschrieben.
- Nach dem Update Home Assistant neu starten.

## 0.1.0
- Erste Version: installiert die Integration Beurer BF 500 0.1.0.
