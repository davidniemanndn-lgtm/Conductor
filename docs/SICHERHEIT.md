# Sicherheit und Funktionsweise (Prüfung zum Abschluss von Phase 1)

Stand 0.2.0. Diese Seite beschreibt, wie Conductor arbeitet, wovor es schützt, wovor nicht,
und was vor dem Einsatz auf echten PCs noch zu prüfen ist.

## Aufbau

```
Home Assistant ──HTTP :8765, signiert + verschlüsselt──▶ Conductor Agent (Dienst, LocalSystem)
                                                          │  Named Pipes (nur lokal)
                                                          ▼
                                       Conductor Helper (je Benutzersitzung, Benutzerrechte)
```

- Der **Agent** läuft als Windows-Dienst unter LocalSystem, also auch ohne angemeldeten Benutzer. Er
  liefert Systeminfos, Hardware, Sitzungen und Prozesse und führt Herunterfahren und Neustart aus.
- Der **Helper** läuft in jeder Benutzersitzung mit den Rechten des Benutzers. Nur er sieht Fenster,
  Dialoge und den Bildschirm. Ohne angemeldeten Benutzer gibt es deshalb weder Fensterliste noch Screenshot.

## Schutzmaßnahmen

| Bedrohung | Maßnahme |
|---|---|
| Fremde senden Befehle | Jede Anfrage trägt eine HMAC-SHA256-Signatur mit dem 256-Bit-Schlüssel. Der Vergleich läuft in konstanter Zeit. |
| Mithören im Netz | Alle Nutzdaten (Status, Fenstertitel, Screenshots, Befehle) sind mit AES-256-CBC verschlüsselt, Encrypt-then-MAC. Entschlüsselt wird erst nach geprüfter Signatur, damit gibt es kein Padding-Orakel. |
| Antworten fälschen | Auch die Antworten sind signiert und an die Nonce der Anfrage gebunden. Die Integration verwirft unsignierte oder unverschlüsselte Antworten. |
| Mitgeschnittene Anfragen wiederholen | Zeitstempel ±5 min, jede Nonce nur einmal. Befehle, die vor dem Start des Agents signiert wurden, werden abgelehnt. So lässt sich z. B. ein "Neustart" nach einem Neustart nicht erneut abspielen. |
| Zugriff aus anderen Netzen | Firewall-Regel standardmäßig nur `LocalSubnet`, einschränkbar mit `-RemoteAddress`. |
| Schlüssel auslesen auf dem PC | `HKLM\SOFTWARE\Conductor` ist nur für SYSTEM und Administratoren lesbar. |
| Programmdateien austauschen | `C:\Program Files\Conductor` ist nur für Administratoren beschreibbar, Benutzer dürfen nur lesen und ausführen. Dort liegt auch das Protokoll (`logs\agent.log`). Ein Ordner unter ProgramData wäre für Benutzer beschreibbar und würde Link-Angriffe auf den Dienst erlauben. |
| Ein Benutzer gibt sich als Helper aus | Der Dienst bestimmt die Sitzung über die Prozess-ID des Pipe-Clients, nicht über die Angaben in der Nachricht. Ein Benutzer kann damit höchstens Daten **seiner eigenen** Sitzung fälschen. Pro Sitzung hält der Dienst nur eine Befehlsverbindung offen. |
| Ein Programm gibt sich als Dienst aus (Pipe-Squatting) | Bevor der Helper etwas sendet oder einen Befehl annimmt, prüft er, ob der Pipe-Server `ConductorAgent.exe` aus seinem Installationsordner ist. Benutzer können dort nichts ablegen. |
| Benutzer legen weitere Pipe-Server an | Die Pipe-ACL erlaubt Benutzern Lesen und Schreiben, aber kein Anlegen neuer Instanzen. |
| Ungespeicherte Arbeit geht verloren | Herunterfahren ist standardmäßig **nicht** erzwungen (`InitiateSystemShutdownEx`; `shutdown.exe /t` würde `/f` erzwingen). Laufen überwachte Programme, wartet das Herunterfahren auf sie. |
| Steckdose schaltet einen laufenden PC ab | Siehe unten: mehrere unabhängige Bedingungen und eine letzte direkte Abfrage des Agents. |

## Steckdose: Regeln

Abgeschaltet wird nur, wenn **alle** Bedingungen erfüllt sind:

1. Steckdose und Leistungssensor sind eingerichtet, die Steckdose ist an.
2. Die Leistung liegt seit der Haltezeit (Standard 120 s) **ununterbrochen** unter der Schwelle.
   Ein nicht verfügbarer oder unbekannter Wert zählt nie als niedrig.
3. Der Agent hat seit der Haltezeit nicht geantwortet, und eine letzte direkte Abfrage schlägt ebenfalls fehl.
4. Modus "Nach Herunterfahren über HA" (Standard): Innerhalb der letzten 2 h wurde über HA
   heruntergefahren, und das Herunterfahren wurde nicht am PC abgebrochen. Modus "Immer": jederzeit.
5. Es läuft gerade kein Startvorgang.

Eingeschaltet wird frühestens nach der Mindest-Auszeit. Der Zeitpunkt des Abschaltens wird gespeichert und
übersteht einen Neustart von Home Assistant. Ist er unbekannt, gilt "gerade eben", die volle Wartezeit läuft
also neu. Zieht der PC beim Start mehr als die Schwelle, wird die Steckdose **nicht** aus- und eingeschaltet.

**Wichtig:**
- Im BIOS muss "Restore on AC Power Loss" auf **Power On** stehen, nicht auf "Last State".
- Die Schwelle muss zwischen der Leistung im ausgeschalteten Zustand und der Leistung im Leerlauf liegen.
  Beides einmal am Leistungssensor ablesen.
- Modus "Immer" schaltet auch einen PC im Energiesparmodus (S3) ab. Was dort ungespeichert ist, geht verloren.

## Bekannte Grenzen (bewusst in Kauf genommen)

- **Wer Home Assistant bedienen darf, kann alle PCs herunterfahren und ihre Bildschirme sehen.** So war es
  gewünscht. Für einzelne HA-Benutzer lässt sich das nur über die Rechte in HA einschränken.
- Der Schlüssel liegt im Klartext in der Konfiguration von Home Assistant (`.storage`), denn HA braucht ihn
  zum Verbinden. Wer Dateizugriff auf HA hat, hat damit den Schlüssel. Die Diagnosedaten schwärzen ihn.
- Es gibt keine Perfect Forward Secrecy: Wer den Schlüssel erbeutet, kann auch früher mitgeschnittenen
  Verkehr entschlüsseln. Abhilfe: einen neuen Schlüssel mit `install.ps1 -NewKey` erzeugen und in HA neu eintragen.
- Ohne passende Uhrzeit (Abweichung über 5 min) lehnt der Agent ab. HA meldet das deutlich.
- Herunterfahren, das am PC selbst ausgelöst oder abgebrochen wurde, sieht der Agent nicht als "geplant".
- Die unsignierte Startseite `http://pc:8765/` verrät, dass ein Conductor Agent läuft, aber keine Version.
- Lokale Administratoren können alles sehen und ändern. Das ist auf Windows ohnehin so.

## Datenschutz

Screenshots und Fenstertitel können personenbezogene Daten enthalten. Auf Arbeitsplätzen von Beschäftigten
gelten in Deutschland DSGVO und § 26 BDSG, und ein Betriebsrat hat bei technischer Überwachung ein
Mitbestimmungsrecht (§ 87 Abs. 1 Nr. 6 BetrVG). Vor dem Einsatz klären. Screenshots lassen sich je PC
abschalten: `install.ps1 -DisableScreenshots`.

## Noch auf einem echten PC zu prüfen

Der CI-Lauf auf Windows Server prüft Installation, Signatur, Verschlüsselung, Wiederholungsschutz, Hardware,
Screenshot, Warten auf Programme und Abbrechen. Nicht geprüft werden können dort:

- tatsächliches Herunterfahren und Neustarten, auch bei gesperrtem Bildschirm und mit mehreren angemeldeten Benutzern
- Verzögerung 0 s (der CI-Test nutzt eine Stunde und bricht dann ab)
- Screenshot bei Skalierung über 100 % und mit mehreren Monitoren
- die Steckdosen-Kette mit echtem Netzteil (Schwelle, Haltezeit, BIOS-Einstellung)
- Windows 10/11 Home und Pro mit Schnellstart
