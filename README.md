<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/conductor/brand/dark_logo.png">
    <img src="custom_components/conductor/brand/logo.png" alt="Conductor" width="420">
  </picture>
</p>

# Conductor

Überwacht und steuert Windows-PCs aus Home Assistant: Systeminfos und Hardware, angemeldete Benutzer, offene
Programme und Fenster, Dialoge, die auf eine Eingabe warten, und ein Screenshot des Hauptmonitors. Nach Feierabend
lassen sich die PCs aus der Ferne herunterfahren, auf Wunsch erst, wenn bestimmte Programme geschlossen sind.
Gestartet wird per Wake-on-LAN oder über eine schaltbare Steckdose.

Conductor besteht aus zwei Teilen:

| Teil | Wo | Aufgabe |
|---|---|---|
| **Conductor Agent** (`windows/`) | Windows-Dienst auf jedem PC | liefert den Zustand, führt Befehle aus |
| **Conductor Helper** (`windows/Helper.cs`) | unsichtbar in jeder Benutzersitzung | meldet Fenster und offene Dialoge an den Dienst |
| **Integration** (`custom_components/conductor/`) | Home Assistant | Entitäten, Knöpfe, Aktion `conductor.power` |

> **Stand 0.2.0:** neu aufgebaut. Die Windows-Teile werden bei jedem Push von GitHub Actions auf einem
> Windows-Rechner übersetzt, installiert und abgefragt. Auf einem echten Arbeitsplatz-PC und in einem echten
> Home Assistant ist Conductor noch nicht erprobt.

## 1. Agent auf dem PC installieren

Voraussetzung: Windows 10 oder 11. Zusätzliche Software ist nicht nötig, übersetzt wird mit dem `csc.exe` aus dem
.NET Framework 4, das zu Windows gehört.

1. Den Ordner `windows` auf den PC kopieren.
2. Windows PowerShell **als Administrator** öffnen und ausführen:
   ```powershell
   cd C:\Pfad\zu\windows
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```
3. Am Ende zeigt das Skript **Host, Port und Schlüssel** an. Die braucht Home Assistant.

Optionen von `install.ps1`:

| Option | Bedeutung |
|---|---|
| `-Port 8765` | anderer Port |
| `-RemoteAddress 192.168.1.10` | nur diese Adresse darf zugreifen (Standard: `LocalSubnet`) |
| `-NewKey` | neuen Schlüssel erzeugen |
| `-EnableRdp` | Remotedesktop einschalten (nicht unter Windows Home) |
| `-DisableScreenshots` | Home Assistant darf keine Screenshots machen |

Erneut ausführen aktualisiert den Agent und behält den Schlüssel. Entfernen: `uninstall.ps1`.
Protokoll: `C:\Program Files\Conductor\logs\agent.log`.

## 2. Integration in Home Assistant

Repository als benutzerdefiniertes Repository hinzufügen (HACS bzw. Marketplace), **Conductor** installieren,
Home Assistant neu starten. Dann *Einstellungen → Geräte & Dienste → Integration hinzufügen → Conductor* und
Host, Port und Schlüssel eintragen.

In den **Optionen** stellst du ein:

**Herunterfahren**
- **Überwachte Programme**, z. B. `excel, winword, notepad`
- **Auf überwachte Programme warten**: Solange eines läuft, wird das Herunterfahren zurückgehalten.
  **Höchstens warten** (0 = unbegrenzt), danach fährt der PC trotzdem herunter.
- **Verzögerung** (Standard 60 s, der Benutzer am PC sieht eine Warnung) und **Meldung am PC**
- **Programme zwangsweise schließen** (Standard aus: Ungespeichertes hält das Herunterfahren auf)

**Screenshot**: Breite des Bildes.

**Steckdose** (optional, z. B. eine Matter-Steckdose mit Leistungsmessung)
- **Steckdose** (Switch-Entität) und **Leistungssensor**
- **PC ist aus unter** … W und **Mindestens so lange darunter** … s
- **Mindest-Auszeit**: so lange bleibt die Steckdose mindestens aus, damit sich das Netzteil entlädt
- **Automatisch abschalten**: nach Herunterfahren über HA (Standard), immer oder nie
- **Broadcast-Adresse** für Wake-on-LAN, falls keine Steckdose genutzt wird

So läuft es ab: Nach dem Herunterfahren fällt der Verbrauch unter die Schwelle, und der Agent antwortet nicht mehr.
Dann schaltet HA die Steckdose ab. **Starten** wartet, bis die Mindest-Auszeit vorbei ist, und schaltet die
Steckdose ein. Im BIOS muss dafür "Restore on AC Power Loss" auf **Power On** stehen. Ist die Steckdose noch an
und der PC im Standby, schaltet "Starten" sie aus, wartet und schaltet sie wieder ein. Die Sicherheitsregeln
stehen in [docs/SICHERHEIT.md](docs/SICHERHEIT.md).

## Karte

Die Integration bringt eine eigene Karte mit, die ohne weitere Einrichtung verfügbar ist: Vorschaubild des
Bildschirms, Zustand und die Knöpfe **Herunterfahren** und **Starten** (bei geplantem Herunterfahren zusätzlich
**Abbrechen**).

```yaml
type: custom:conductor-card
entity: camera.buero_pc_bildschirm   # irgendeine Entität des PCs
refresh: 10                          # Sekunden zwischen zwei Screenshots
```

## Entitäten

| Entität | Inhalt |
|---|---|
| Energiezustand | An, Fährt herunter, Wartet auf Programme, Startet, Entlädt, Aus, Standby, Nicht erreichbar |
| Bildschirm (Kamera) | Screenshot des Hauptmonitors (nur mit angemeldetem Benutzer, nicht bei gesperrtem Bildschirm) |
| Online | Agent antwortet (bleibt verfügbar, wenn der PC aus ist) |
| Benutzer angemeldet / Benutzer | aktive Sitzung, alle Sitzungen als Attribut |
| Wartet auf Eingabe | ein Dialog blockiert ein Programm, mit Titel, Text und Knöpfen |
| Offene Fenster | Anzahl, Liste als Attribut |
| Überwachte Programme laufen | nur wenn Programme in den Optionen stehen |
| Inaktiv seit | Zeit seit der letzten Eingabe |
| CPU-Last, Arbeitsspeicher belegt, Systemlaufwerk belegt, Läuft seit, Betriebssystem | Systeminfos |
| Freier Speicher C:, D:, … | ein Sensor pro Laufwerk |
| Prozessor, Arbeitsspeicher, Grafik, Modell, Laufwerkszustand | Hardware (Kerne, Module, Mainboard, BIOS, SSD/HDD, Zustand) |
| Remotedesktop aktiviert / Remotedesktop-Sitzung | RDP-Zustand |
| Herunterfahren geplant / Herunterfahren um | geplanter Termin |
| Knöpfe | Herunterfahren, Neu starten, Herunterfahren abbrechen, Starten, Aufwecken (Wake-on-LAN) |

Aktion für Automationen:

```yaml
action: conductor.power
data:
  device_id: <PC>
  action: shutdown   # shutdown | restart | abort
  delay: 300
  message: "Feierabend: Der PC fährt in 5 Minuten herunter."
```

## Sicherheit

- Der Agent lauscht per HTTP auf Port 8765. Anfragen und Antworten sind mit HMAC-SHA256 **signiert** und mit
  AES-256 **verschlüsselt**. Wer im Netz mithört, sieht weder Fenstertitel noch Screenshots und kann keine
  Befehle fälschen oder wiederholen.
- Die Uhren von Home Assistant und PC dürfen höchstens 5 Minuten voneinander abweichen.
- Wer Home Assistant bedienen darf, kann die PCs steuern und ihre Bildschirme sehen.
- Ausführlich, mit bekannten Grenzen und Hinweisen zum Datenschutz: [docs/SICHERHEIT.md](docs/SICHERHEIT.md)

## Entwicklung

- C# 5 (`csc.exe` aus .NET Framework 4), Windows PowerShell 5.1, Dateien in `windows/` nur ASCII.
- Tests: `pip install pytest-homeassistant-custom-component && pytest`
- `.github/workflows/validate.yml`: Python-Tests, hassfest, HACS-Prüfung und ein echter Durchlauf auf Windows
  (installieren, abfragen, neu installieren, deinstallieren).

## Geplant

1. Auf einem echten PC testen und Fehler beheben (Liste in docs/SICHERHEIT.md).
2. Sauberes Schließen: nur ausdrücklich freigegebene Dialoge (Fenstertitel und Knopftext) automatisch
   bestätigen. Unbekannte Dialoge bleiben offen, Home Assistant meldet sie.
3. Fernsteuerung des laufenden Desktops aus Home Assistant heraus, ohne den Bildschirm am PC zu sperren.
