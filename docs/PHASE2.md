# Phase 2: Fernsteuerung (Entwurf und Entscheidungen)

## Aufbau

VNC-Server (RFB) im Conductor Agent, noVNC im Browser. Die Verbindung läuft immer über Home Assistant:

```
Browser (HA-Seite mit noVNC) ──WebSocket, HA-Anmeldung──▶ Home Assistant
Home Assistant ──TCP 8765, verschlüsselt (Schlüssel je Sitzung abgeleitet)──▶ Conductor Agent
Conductor Agent ──Pipe──▶ Bildschirm-Prozess (SYSTEM) in der gewählten Sitzung
```

Zielsysteme: Windows 10/11 bis Windows Server 2025 (CI: Server 2022 und 2025). Server Core: keine Fernsteuerung.

## Entscheidungen

| Frage | Entscheidung |
|---|---|
| Zustimmung am PC | **Einstellbar je PC**: Benutzer muss bestätigen, oder nur Hinweis (farbiger Rahmen + Fenster "Fernsteuerung aktiv" mit Knopf **Beenden**). Den Hinweis gibt es immer. |
| Wer in HA | **Administratoren immer. Normale HA-Benutzer schaltet ein Administrator je PC frei** (Auswahl in den Optionen der Integration). Geprüft wird serverseitig in HA beim Aufbau der Verbindung. |
| Anmeldebildschirm, Sperre, UAC, Strg+Alt+Entf | **Ja, immer**, sobald die Fernsteuerung auf dem PC eingeschaltet ist (SYSTEM-Prozess in der Sitzung). |
| Von unterwegs | **Nein, nur im Heimnetz.** HA lehnt Verbindungen über Nabu Casa und von nicht lokalen Adressen ab. |
| Fremde Sitzungen auf Servern | **Ja, je PC einschaltbar** (Standard: nur Konsole). In HA wählt man die Sitzung aus. |
| Grundsätzlich | Fernsteuerung ist **standardmäßig aus** und wird je PC mit `install.ps1 -EnableRemoteControl` eingeschaltet. Jede Verbindung wird protokolliert: Windows-Ereignisanzeige und HA-Logbuch. Trennen nach Inaktivität. |

## Stufen

1. **2a** Live-Ansicht (nur ansehen): RFB-Server mit Tight/JPEG, Streaming-Kanal HA ⇄ Agent, noVNC-Seite in HA, Rechteprüfung, nur Heimnetz
2. **2b** Steuern: Maus und Tastatur (SendInput), Hinweis und Bestätigung am PC, Logbuch, Inaktivitäts-Timeout
3. **2c** SYSTEM-Prozess in der Sitzung: Anmeldebildschirm, UAC, Strg+Alt+Entf (SendSAS), Sitzungsauswahl auf Servern, mehrere Monitore, Zwischenablage
4. **2d** Leistung: Desktop Duplication API, adaptive Qualität

Jede Stufe bekommt automatische Tests im Windows-CI (verbinden, Bild empfangen, Eingabe senden und Wirkung prüfen).

Voraussetzung für den Start: Test von Phase 1 auf einem echten PC.
