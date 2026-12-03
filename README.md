# Conductor

Überwacht und steuert Windows-PCs aus Home Assistant: Wer ist angemeldet, welche Programme und Fenster sind offen,
wartet ein Dialog auf eine Eingabe? Nach Feierabend lassen sich die PCs aus der Ferne herunterfahren, neu starten
oder per Wake-on-LAN wecken.

Conductor besteht aus zwei Teilen:

| Teil | Wo | Aufgabe |
|---|---|---|
| **Conductor Agent** (`windows/`) | Windows-Dienst auf jedem PC | liefert den Zustand, führt Befehle aus |
| **Conductor Helper** (`windows/Helper.cs`) | unsichtbar in jeder Benutzersitzung | meldet Fenster und offene Dialoge an den Dienst |
| **Integration** (`custom_components/conductor/`) | Home Assistant | Entitäten, Knöpfe, Aktion `conductor.power` |

> **Stand 0.1.0:** neu aufgebaut. Die Windows-Teile werden bei jedem Push von GitHub Actions auf einem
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

Erneut ausführen aktualisiert den Agent und behält den Schlüssel. Entfernen: `uninstall.ps1`.
Protokoll: `C:\ProgramData\Conductor\agent.log`.

## 2. Integration in Home Assistant

Repository als benutzerdefiniertes Repository hinzufügen (HACS bzw. Marketplace), **Conductor** installieren,
Home Assistant neu starten. Dann *Einstellungen → Geräte & Dienste → Integration hinzufügen → Conductor* und
Host, Port und Schlüssel eintragen.

In den **Optionen** stellst du ein:
- **Überwachte Programme**, z. B. `excel, winword, notepad`
- **Verzögerung beim Herunterfahren** (Standard 60 s, der Benutzer am PC sieht eine Warnung)
- **Meldung am PC**
- **Programme zwangsweise schließen** (Standard aus: ungespeicherte Arbeit hält das Herunterfahren auf)
- **Broadcast-Adresse** für Wake-on-LAN

## Entitäten

| Entität | Inhalt |
|---|---|
| Online | Agent antwortet (bleibt verfügbar, wenn der PC aus ist) |
| Benutzer angemeldet / Benutzer | aktive Sitzung, alle Sitzungen als Attribut |
| Wartet auf Eingabe | ein Dialog blockiert ein Programm, mit Titel, Text und Knöpfen |
| Offene Fenster | Anzahl, Liste als Attribut |
| Überwachte Programme laufen | nur wenn Programme in den Optionen stehen |
| Inaktiv seit | Zeit seit der letzten Eingabe |
| CPU-Last, Arbeitsspeicher, Systemlaufwerk, Letzter Start, Betriebssystem | Systeminfos |
| Remotedesktop aktiviert / Remotedesktop-Sitzung | RDP-Zustand |
| Herunterfahren geplant / Herunterfahren um | geplanter Termin |
| Knöpfe | Herunterfahren, Neu starten, Herunterfahren abbrechen, Aufwecken |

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

- Der Agent lauscht per HTTP auf Port 8765. Anfragen und Antworten sind mit HMAC-SHA256 und dem gemeinsamen
  Schlüssel **signiert**, aber **nicht verschlüsselt**: Wer im Netz mithört, sieht Fenstertitel und
  Benutzernamen, kann aber keine Befehle fälschen oder wiederholen.
- Die Uhren von Home Assistant und PC dürfen höchstens 5 Minuten voneinander abweichen.
- Der Schlüssel liegt in `HKLM\SOFTWARE\Conductor`, lesbar nur für SYSTEM und Administratoren.
- Die Firewall-Regel erlaubt standardmäßig nur das lokale Subnetz.

## Entwicklung

- C# 5 (`csc.exe` aus .NET Framework 4), Windows PowerShell 5.1, Dateien in `windows/` nur ASCII.
- Tests: `pip install pytest-homeassistant-custom-component && pytest`
- `.github/workflows/validate.yml`: Python-Tests, hassfest, HACS-Prüfung und ein echter Durchlauf auf Windows
  (installieren, abfragen, neu installieren, deinstallieren).

## Geplant

1. Auf einem echten PC testen und Fehler beheben.
2. Sauberes Schließen: nur ausdrücklich freigegebene Dialoge (Fenstertitel und Knopftext) automatisch
   bestätigen. Unbekannte Dialoge bleiben offen, Home Assistant meldet sie.
3. Fernsteuerung des laufenden Desktops aus Home Assistant heraus, ohne den Bildschirm am PC zu sperren.
