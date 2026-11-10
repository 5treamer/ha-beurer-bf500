# Beurer BF 500 Installer

Installiert die Integration **Beurer BF 500** nach `/config/custom_components/beurer_bf500` und
beendet sich danach. Dieses Add-on ist nur ein Installer, die Waage liest die Integration selbst.

## Installieren
1. Einstellungen → Add-ons → Add-on-Store → ⋮ → **Repositories** → dieses Repository eintragen.
2. „Beurer BF 500 Installer" installieren und **starten**.
3. Im Log steht „installiert". Danach **Home Assistant neu starten**.
4. Integration einrichten: siehe README des Repositorys.

## Updates
Zeigt Home Assistant ein Update des Add-ons an, ist eine neue Version der Integration da:
1. Update installieren.
2. Add-on **starten** (es kopiert die neue Version).
3. **Home Assistant neu starten.**

Das Add-on startet auch bei jedem Hochfahren des Pi kurz und prüft die Integration. Ist sie
aktuell, tut es nichts.

## Was es darf
- Schreiben im Home-Assistant-Konfigurationsordner. Es ändert dort nur
  `custom_components/beurer_bf500` und lässt alles andere unangetastet.
- Kein Netzwerk, keine Home-Assistant-API, kein Zugriff auf andere Ordner.

## Deinstallieren
Das Add-on zu entfernen lässt die Integration stehen. Um sie zu entfernen: erst die Integration
unter Geräte & Dienste löschen, dann den Ordner `custom_components/beurer_bf500` löschen und
Home Assistant neu starten.
