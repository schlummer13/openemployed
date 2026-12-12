# Belege und Lieferanten
> Belegpostfach, Handy-Erfassung, Lieferanten-Regeln, KI-Erkennung und das Buchen per Klick.

## Wie Belege hereinkommen
- **Belegpostfach:** Rechnungen an euer Belegpostfach (IMAP) werden alle 15 Minuten abgeholt. E-Rechnungen (ZUGFeRD/XRechnung)
  werden sofort exakt gelesen, andere PDFs und Fotos von der KI. Verarbeitete Mails wandern in den Ordner „openemployed-verarbeitet“.
- **Handy:** Unter **Beleg erfassen** (Kamerasymbol) fotografiert ihr Kassenbons und Rechnungen; das Bild wird verkleinert hochgeladen.
- **Upload:** Unter **Belege** per Datei auswählen.

## Lieferanten-Regeln
Jeder Lieferant hat eine Regel: Standardkategorie, Standardkonto und Steuerfall. Hat ein Lieferant ein Standardkonto, werden
neue Belege von ihm automatisch kontiert und stehen unter **Bereit zum Buchen**. Neue Lieferanten aus dem Postfach erscheinen
zuerst unter **Bitte prüfen** – einmal einsortieren, danach läuft es automatisch. Für SEPA-Überweisungen hinterlegt ihr hier auch
die IBAN.

## Buchen per Klick
Gebucht wird nie automatisch. **Bereit zum Buchen** zeigt Belege, bei denen alles passt; mit einem Klick (einzeln oder alle)
werden sie gebucht. Hinweise erscheinen bei Auffälligkeiten, etwa wenn ein Betrag stark vom üblichen Wert des Lieferanten
abweicht oder ein Gegenstand über 800 € netto als Anlagegut gelten könnte.

## KI & feste MCP-Module
E-Rechnungen (ZUGFeRD/XRechnung) werden immer deterministisch und ohne KI ausgelesen. Für externe KI-Assistenten
(Claude, Cursor, Antigravity, n8n …) stehen unter **System & Integrationen → KI & MCP-Server** sechs feste MCP-Module
bereit, die sich einzeln ein- und ausschalten lassen. Die Kontierung kommt aus euren Lieferanten-Regeln; ohne KI
funktioniert alles vollständig weiter.
