# Projekt: Priscoma (bis 0.13.0: Contracts Manager)

## Ziel
Eine selbst gehostete Webanwendung zur Verwaltung privater Verträge, Abos und Versicherungen.
Betrieb als Docker-Container auf einer Synology (Docker Compose), Datenbank PostgreSQL.

## Arbeitsweise (wichtig)
Mit „Maintainer“ ist die Person gemeint, die das Repository betreut (GitHub: BrainX9).

- Arbeite strikt phasenweise. Beginne erst mit der nächsten Phase, wenn der Maintainer sie freigibt.
- Erstelle vor jeder Phase einen kurzen Plan (Dateien, die du anlegst oder änderst) und warte auf die Bestätigung des Maintainers.
- Ändere pro Schritt nur wenige Dateien. Keine großen Umbauten ohne Rückfrage.
- Füge keine Abhängigkeiten hinzu, die hier nicht genannt sind, ohne vorher zu fragen.
- Halte dich an Django-Konventionen (Apps, Models, Admin, Migrationen). Keine selbstgebauten Ersatzlösungen für Dinge, die Django bereits mitbringt (Auth, Admin, Formulare, ORM).
- Code, Kommentare und Commit-Messages auf Deutsch, Bezeichner (Variablen, Modelle, Funktionen) auf Englisch.
- README und Dokumentation in `docs/` auf Englisch (das Repository ist für die Öffentlichkeit gedacht). Screenshots in `docs/screenshots/` nur mit erfundenen Demodaten.
- Technische Begriffe auf Englisch: Pfade (URLs), URL-Namen, Templates, Dateinamen, CSS-Klassen. Sichtbare Texte im Code als englische Ausgangstexte (`gettext`, `{% translate %}`), deutsche Übersetzung in `locale/de`. Die Oberfläche ist standardmäßig deutsch.
- Keine Secrets im Code. Zugangsdaten über Umgebungsvariablen (`.env`, nicht im Repository) oder, seit 0.3.0/0.4.0, in der Verwaltung (`web.SiteSettings.SECRET_FIELDS`: nie anzeigen, nie ins Backup).

## Tech-Stack
- Python 3.12, Django 5.x (LTS-Version bevorzugen)
- PostgreSQL 17 über das Image `pgvector/pgvector:pg17` (pgvector wird erst für RAG später genutzt)
- `psycopg` (Version 3) als Datenbanktreiber
- `gunicorn` als Server, `whitenoise` für statische Dateien
- `django-guardian` für Berechtigungen pro Objekt (ab Version 0.3a)
- Konfiguration über Umgebungsvariablen (z. B. mit `django-environ`)
- Docker Compose mit den Services `app` und `db`, seit Version 0.5 zusätzlich `worker` (django-q2); `app` und `worker` nutzen das veröffentlichte Image von Docker Hub (seit 0.3.0, zusätzlich `ghcr.io`)
- Oberfläche: eigene Django-Templates mit HTMX (`django-htmx`) und Bootstrap 5 in der App `web`, inklusive Verwaltung von Benutzern und Gruppen (`/manage/`, seit 0.6); Django-Admin nur für Superuser
- htmx, Bootstrap und Bootstrap Icons liegen lokal in `web/static/web/vendor/` (kein CDN)
- `Pillow` für Logos, `mozilla-django-oidc` für Single Sign-on (ab Version 0.4)
- `django-q2` (ORM-Broker, kein Redis) für Hintergrund-Aufgaben (ab Version 0.5)
- `openai` und `anthropic` (offizielle SDKs) für den KI-Assistenten (ab Version 0.8a); OpenAI-kompatible Anbieter (IONOS) über `AI_BASE_URL`, Ollama (seit 0.5.0) und Mistral AI (seit 0.8.0) als eigene Anbieter
- `markdown-it-py` für Markdown in Notizen (ab Version 0.4.0)
- `django-axes` (mit `ipware`) gegen zu viele Fehlversuche bei der Anmeldung; die App läuft als Benutzer `APP_UID:APP_GID` (Standard 1000), nicht als root (seit 0.9.0 startet der Container als root und wechselt mit `setpriv`)

## Datenmodell
Lege eine Django-App `contracts` an.

### Contract (Vertrag)
- `id` (automatisch)
- `name` (Vertragsname)
- `provider` -> ForeignKey auf Provider (Vertragspartner)
- `start_date` (Vertragsbeginn)
- `category` -> ForeignKey auf Category (Kategorie)
- `consumer` -> ForeignKey auf Consumer (Verbraucher)

### CostEntry (Kosten mit Startdatum)
- `contract` -> ForeignKey auf Contract (related_name `costs`)
- `amount` (DecimalField, 2 Nachkommastellen)
- `valid_from` (DateField, ab dem dieser Betrag gilt)
- Ein Vertrag kann mehrere Einträge haben (Preisänderungen). Der aktuell gültige Betrag ist der Eintrag mit dem jüngsten `valid_from`, das nicht in der Zukunft liegt. Implementiere das als Methode oder Property am Contract-Modell.

### Stammdaten-Modelle (jeweils `name`, eindeutig)
- `Provider` (Vertragspartner)
- `Category` (Kategorie)
- `Consumer` (Verbraucher, z. B. Person, Fahrzeug, Haushalt)

## Phasen

### Phase 1: Grundgerüst
- Django-Projekt `config` mit App `contracts`
- `Dockerfile`, `docker-compose.yml`, `.env.example`
- Settings für PostgreSQL über Umgebungsvariablen, `ALLOWED_HOSTS` und `CSRF_TRUSTED_ORIGINS` konfigurierbar
- Alle Modelle oben, erste Migration
- Superuser-Anlage dokumentieren (`createsuperuser` im Container, seit 0.9.1 auch über `ADMIN_*` in der `.env`)

### Phase 1b: Erweiterung des Datenmodells (Version 0.1 beta)
Nur Modelle, Migration, Admin und Tests. Keine neuen Abhängigkeiten ohne Rückfrage.

**Category (Haupt- und Unterkategorie)**
- Neues Feld `parent` (ForeignKey auf sich selbst, `null=True`, `blank=True`, `on_delete=PROTECT`, `related_name="children"`).
- Hauptkategorie: `parent` leer (z. B. "Versicherung"). Unterkategorie: `parent` zeigt auf eine Hauptkategorie (z. B. "KFZ-Versicherung"). Nur zwei Ebenen, per `clean()` prüfen.
- Name nur innerhalb desselben `parent` eindeutig, auch bei Hauptkategorien (`UniqueConstraint(fields=["parent", "name"], nulls_distinct=False)`).
- `__str__` zeigt "Versicherung / KFZ-Versicherung".
- `Contract.category` darf auf eine Unter- oder Hauptkategorie zeigen.

**Contract (Vertrag), neue Felder, alle optional außer `reference`**
- `reference`: CharField, eindeutig, `editable=False`. Wird automatisch vergeben im Format Jahr (YYYY) + 4-stelliger Zähler, z. B. `20260001`. Der Zähler beginnt jedes Jahr bei `0001`. Die Vergabe muss auch bei gleichzeitigem Speichern eindeutig bleiben (Transaktion mit Sperre). Der automatische Primärschlüssel `id` bleibt unverändert.
- `contract_number`: CharField (Vertragsnummer des Anbieters), `blank=True`.
- `short_description`: CharField (max. 255), `blank=True`.
- `notes`: TextField (Informationen), `blank=True`.
- `term_value`: PositiveIntegerField, `null=True`, `blank=True`. `term_unit`: CharField mit Auswahl Tage, Wochen, Monate, Quartale, Jahre. Beide Felder müssen zusammen gesetzt oder leer sein (Validierung).

**CostEntry**
- Neues Feld `payment_interval` mit Auswahl: wöchentlich, monatlich, quartalsweise, jährlich. Standard: monatlich.
- Methode am CostEntry, die den Betrag auf einen Monat umrechnet (wöchentlich x 52 / 12, quartalsweise / 3, jährlich / 12).

**Provider (Vertragspartner), neue Felder, alle optional**
- `street`, `postal_code`, `city`, `country` (Auswahlfeld, Standard Deutschland), `email` (EmailField), `customer_number`, `contact_person`, `notes` (TextField).

**Admin**
- `reference` im Vertrag schreibgeschützt anzeigen und in der Liste als erste Spalte.
- Felder in Gruppen (fieldsets) ordnen: Stammdaten, Laufzeit, Informationen.
- Kategorie-Auswahl zeigt "Haupt / Unter". Filter nach Hauptkategorie ergänzen.
- Die Summe aller aktuellen Kosten (Phase 2) wird auf Basis des monatlichen Betrags berechnet und pro Monat und pro Jahr ausgewiesen.

**Migration und Tests**
- Neue Migration `0002`. Falls schon Verträge existieren, vergibt eine Datenmigration `reference` nachträglich.
- Tests für: Format und Jahreszähler von `reference`, Zwei-Ebenen-Regel der Kategorie, Umrechnung der Zahlweise, Validierung der Laufzeit.

### Phase 2: Kern-Funktionen (MVP)
- Admin-Konfiguration für alle Modelle:
  - Verträge mit CostEntry als Inline
  - Spalten in der Liste: Name, Partner, Kategorie, Verbraucher, aktueller Betrag
  - Filter nach Kategorie, Verbraucher und Partner, Suche nach Name
- Admin-Ansicht oder Auswertung mit der Summe aller aktuellen Kosten

### Phase 3: Betrieb
- Volume-Pfade für Synology (Datenbank und Uploads außerhalb des Containers, auf verschlüsseltem Volume)
- Backup-Hinweis (`pg_dump`)
- README mit Installations- und Update-Anleitung

### Version 0.2 beta: Paperless-Verknüpfung und Erweiterungen
Nur Modelle, Migration, Admin, Tests und Doku. Keine neuen Abhängigkeiten.

**Provider (Vertragspartner)**
- `paperless_correspondent_id`: PositiveIntegerField (ab 1), `null=True`, `blank=True`. ID des Korrespondenten in Paperless-ngx. Liegt beim Partner, nicht beim Vertrag, da ein Korrespondent in Paperless der Firma entspricht.

**CostEntry**
- `notes`: TextField, `blank=True`.
- `paperless_document_id`: PositiveIntegerField (ab 1), `null=True`, `blank=True`. ID des Dokuments in Paperless-ngx (z. B. Rechnung, Preisanpassung).

**Consumer (Verbraucher)**
- `number`: CharField (max. 100), `blank=True`. Text statt Zahl, damit auch Kennzeichen oder Nummern mit führender Null passen.
- `notes`: TextField, `blank=True`.

**Links nach Paperless**
- Optionale Einstellung `PAPERLESS_URL` (Umgebungsvariable). Ist sie gesetzt, zeigt das Admin die IDs als Links (neuer Tab): Dokument unter `/documents/<id>/details`, Korrespondent als gefilterte Dokumentenliste `/documents?correspondent__id__in=<id>`.
- Contracts Manager greift nicht auf Paperless zu, sondern erzeugt nur Links.

**Migration und Tests**
- Neue Migration `0004`, nur neue Felder.
- Tests für: optionale Felder, IDs ab 1, Links mit und ohne `PAPERLESS_URL`, Admin-Seiten.

### Version 0.3a beta: Berechtigungen
Umsetzung mit `django-guardian` (3.5). Gilt für Vertrag, Vertragspartner, Kategorie und Verbraucher. Kosteneinträge haben keine eigenen Rechte, sie folgen immer ihrem Vertrag (lesen mit Leserecht, anlegen/ändern/löschen mit Bearbeitungsrecht am Vertrag).

**Rollen**
| Rolle | Umsetzung | Rechte |
|---|---|---|
| Eigentümer | Feld `owner` (ForeignKey auf User, `on_delete=PROTECT`), genau einer pro Objekt | lesen, ändern, löschen, Freigaben und Eigentümer ändern |
| Bearbeiter | guardian-Rechte `view_<modell>` + `change_<modell>` für beliebig viele Benutzer und Gruppen | lesen, ändern |
| Leser | guardian-Recht `view_<modell>` für beliebig viele Benutzer und Gruppen | lesen |

- Der Eigentümer wird beim Anlegen auf den anlegenden Benutzer gesetzt und ist danach änderbar. Ein Benutzer, dem Objekte gehören, kann nicht gelöscht werden (`PROTECT`).
- `contracts.backends.OwnerBackend` gibt dem Eigentümer alle Rechte am eigenen Objekt. Dadurch gilt überall `user.has_perm("contracts.change_contract", obj)`.
- `contracts.permissions` ist die einzige Stelle für Rechte: `can_view`, `can_change`, `can_delete`, `can_share`, `visible_to`, `editable_by`, `grant_role`, `revoke_roles`, `get_roles`, `set_roles`. Rollen werden immer als vollständiges Bündel gesetzt. Admin, Frontend, API und MCP-Server nutzen diese Funktionen.
- guardian mit direkten Fremdschlüssel-Tabellen je Modell (`<Modell>UserObjectPermission`, `<Modell>GroupObjectPermission`), damit Freigaben mit dem Objekt gelöscht werden. `ANONYMOUS_USER_NAME = None`.
- Superuser darf alles. Eigentümer und Freigaben ändern nur Eigentümer und Superuser.
- Anlegen erfordert das globale Django-Recht `add_<modell>`, vergeben über die Gruppe **„Benutzer“**. Globale `view`/`change`-Rechte werden nicht vergeben und gelten nicht für Objekte.
- Gruppe **„Alle“**: Jeder neue Benutzer kommt automatisch hinein. Freigabe an „Alle“ macht ein Objekt für alle sichtbar.
- Namen von Vertragspartner und Verbraucher sind pro Eigentümer eindeutig, Kategorien pro Eigentümer und Hauptkategorie.
- Verweise auf Stammdaten, die man nicht lesen darf, werden als Name angezeigt. Auswahllisten zeigen nur lesbare Objekte (plus den aktuellen Wert).
- Admin: Listen, Filter und Kostensumme nur über sichtbare Objekte; Leser sehen Formulare schreibgeschützt; Freigaben als Formularfelder „Leser/Bearbeiter (Benutzer/Gruppen)“, kein `GuardedModelAdmin`.

**Migrationen und Tests**
- `0005` Eigentümer (vorerst optional) und Rechte-Tabellen, `0006` Datenmigration (vorhandene Objekte gehören dem ersten Superuser, Gruppen „Benutzer“ und „Alle“), `0007` Eigentümer verpflichtend.
- Tests pro Rolle und Aktion, für Gruppen, Kosteneinträge, Löschschutz, Summen und das Admin.

### Version 0.3b beta: Oberfläche (Frontend)
Neue App `web`, Fachlogik und Berechtigungen bleiben in `contracts` (`contracts.permissions`).

**Technik**
- Django-Templates + HTMX 2 (`django-htmx`) + Bootstrap 5.3, lokal abgelegt, kein Node-Build.
- Englische Pfade, Oberfläche auf Deutsch über Django i18n. Sprache pro Benutzer (`web.UserPreferences.language`, Deutsch oder Englisch), aktiviert durch `web.middleware.UserLanguageMiddleware`, gilt auch im Admin; die Browsersprache wird nicht ausgewertet. `gettext` im Image, Übersetzungen werden beim Start kompiliert.
- Nutzbar für jeden aktiven Benutzer, auch ohne Mitarbeiter-Status. Link zur Verwaltung nur mit Mitarbeiter-Status (seit 0.3d: nur Superuser).
- Helles und dunkles Design nach Systemeinstellung, responsiv.

**Seiten**
| Pfad | Inhalt |
|---|---|
| `/` | Übersicht: Summen pro Monat/Jahr, nach Hauptkategorie, teuerste Verträge |
| `/contracts/` | Liste mit Live-Suche, Filtern und Sortierung (HTMX), Summe passend zum Filter |
| `/contracts/<id>/` | Detail mit Kostenverlauf, Paperless-Links, Zugriff |
| `/contracts/new/`, `/<id>/edit/`, `/<id>/delete/` | Vertrag anlegen (Recht `add_contract`), bearbeiten (Bearbeiter), löschen (Eigentümer) |
| `/contracts/<id>/costs/new/`, `/costs/<id>/edit/`, `/costs/<id>/delete/` | Kosteneinträge per HTMX (Bearbeitungsrecht am Vertrag), ohne JavaScript als eigene Seiten |
| `/contracts/<id>/sharing/` | Eigentümer und Freigaben (Eigentümer, Superuser), je Benutzer/Gruppe genau eine Rolle |
| `/accounts/login/`, `/accounts/logout/`, `/accounts/settings/`, `/accounts/password/` | Anmeldung, Sprache, Passwort |

**Regeln**
- Nicht sichtbare Objekte liefern 404, sichtbare ohne Recht 403.
- Filter- und Auswahllisten zeigen nur lesbare Objekte (Auswahl plus aktueller Wert: `perms.visible_or_current`). Kategorien als Baum sortiert (`category_tree_order`).
- Bei einer Übergabe des Eigentums wird der bisherige Eigentümer automatisch Bearbeiter (`perms.transfer_ownership`), auch im Admin.
- Stammdaten (Partner, Kategorien, Verbraucher) werden vorerst im Admin gepflegt (seit 0.3c/0.3d im Frontend).

### Version 0.3c beta: Vertragspartner im Frontend
Keine neuen Abhängigkeiten. Gleiche Regeln wie in 0.3b.

| Pfad | Inhalt |
|---|---|
| `/providers/` | Liste mit Live-Suche (Name, Ort, Kundennummer, Ansprechpartner, E-Mail) und Sortierung, Anzahl und Monatssumme der sichtbaren Verträge |
| `/providers/<id>/` | Detail mit Adresse, Kontakt, Paperless-Link, sichtbaren Verträgen samt Summe, Zugriff |
| `/providers/new/`, `/<id>/edit/`, `/<id>/delete/` | Anlegen (Recht `add_provider`), bearbeiten (Bearbeiter), löschen (Eigentümer) |
| `/providers/<id>/sharing/` | Eigentümer und Freigaben (Eigentümer, Superuser) |

- Löschen eines Partners, der noch in Verträgen verwendet wird, wird abgelehnt (`PROTECT`), ohne die Anzahl der Verträge zu nennen.
- Gleicher Name beim selben Eigentümer ergibt eine Formularmeldung.
- Vertragsseite verlinkt den Partner, wenn er lesbar ist; das Vertragsformular verlinkt „Neuer Vertragspartner“.
- Gemeinsame Bausteine in `web` für Kategorien und Verbraucher: `get_owned_object`/`OwnedObjectMixin` (404/403), `HtmxResultsMixin`, `OwnedSharingView` mit `web/sharing.html`, `OwnedModelFormMixin` (Eigentümer setzen, Eindeutigkeit pro Eigentümer, Auswahllisten), `web/includes/access_card.html`, `web/includes/sort_link.html`.

### Version 0.3d beta: Kategorien und Verbraucher im Frontend
Keine neuen Abhängigkeiten. Gleiche Regeln wie in 0.3b/0.3c.

| Pfad | Inhalt |
|---|---|
| `/consumers/`, `/consumers/<id>/`, `new/`, `edit/`, `delete/`, `sharing/` | Verbraucher wie Vertragspartner; Suche über Name und Nummer |
| `/categories/`, `/categories/<id>/`, `new/` (`?parent=<id>` für Unterkategorie), `edit/`, `delete/`, `sharing/` | Kategorien als Baum; Hauptkategorien zählen Verträge ihrer Unterkategorien mit |

- Kategorie: Als Hauptkategorie sind nur lesbare Hauptkategorien wählbar, nie die Kategorie selbst. `Category.clean()` verhindert, dass eine Kategorie mit Unterkategorien selbst Unterkategorie wird. Löschen nur ohne Verträge und Unterkategorien.
- Menü „Stammdaten“ (Vertragspartner, Kategorien, Verbraucher). Vertragsseite verlinkt lesbare Stammdaten, das Vertragsformular hat Links zum Anlegen.
- Verwaltung (`/admin/`) nur für Superuser: `config.admin.AdminSite` (`has_permission`), eingebunden über `config.apps.AdminConfig`. Andere angemeldete Benutzer werden zur Übersicht weitergeleitet. Link „Verwaltung“ im Benutzermenü nur für Superuser. Die Rechteprüfung je Objekt im Admin bleibt als zweite Absicherung.
- Gemeinsame Ansichten für Stammdaten in `web.views`: `MasterDataListView`, `MasterDataDetailView`, `MasterDataCreateView`, `MasterDataUpdateView`, `MasterDataDeleteView`; Templates `web/includes/object_actions.html`, `web/includes/contract_table.html`.

### Version 0.4 beta: Logos, Design, Single Sign-on
Neue Abhängigkeiten (freigegeben): `Pillow`, `mozilla-django-oidc` (5.x); Bootstrap Icons 1.11.3 lokal in `web/static/web/vendor/bootstrap-icons/`.

**Logo beim Vertragspartner**
- `Provider.logo` (ImageField, optional, Migration `0009`). Logik in `contracts.logos`: PNG, JPEG, WebP bis 2 MB, kein SVG; beim Speichern auf 256 px verkleinert und als PNG ohne Metadaten mit zufälligem Namen unter `logos/` abgelegt. Alte Dateien werden beim Ersetzen, Entfernen und Löschen gelöscht (Signale, nach erfolgreicher Transaktion).
- Ausgabe über `web.views.provider_logo` unter `/media/logos/<datei>` (= `Provider.logo.url`), nur mit Leserecht am Partner, sonst 404. Andere Mediendateien werden nicht ausgeliefert.
- Anzeige über `web/includes/provider_logo.html` (Platzhalter: Anfangsbuchstabe). In Vertragslisten nur, wenn der Partner lesbar ist (`contract_rows(..., user)` liefert `provider_visible`).

**Design**
- Gerüst mit Seitenleiste (`offcanvas-lg`, auf dem Handy ausklappbar), Benutzermenü unten in der Seitenleiste; eigenes Farbschema über CSS-Variablen in `web/static/web/app.css`, hell und dunkel; Tabellen als Karten (`card-table`); Anmeldeseite ohne Seitenleiste (Block `auth_content`).

**Single Sign-on (OpenID Connect, Synology SSO Server)**
- `web.oidc`: `SSOBackend`, `SSORequestView`, `SSOCallbackView`; URLs unter `/oidc/` (404, solange `OIDC_ENABLED` aus ist). Konfiguration nur über Umgebungsvariablen (`OIDC_*`), Endpunkte aus `OIDC_OP_BASE_URL` (Synology `/webman/sso/…`).
- Zuordnung über den Claim `OIDC_USERNAME_CLAIM` (Standard `username`), ohne Groß-/Kleinschreibung, nicht über die E-Mail. Unbekannte Benutzer nur mit `OIDC_CREATE_USERS=True` anlegen (Gruppen „Benutzer“ und „Alle“, kein lokales Passwort, nie Superuser/Mitarbeiter). Deaktivierte Benutzer werden abgewiesen. Lokale Anmeldung bleibt möglich.
- Benutzer ohne lokales Passwort sehen „Passwort ändern“ nicht.

### Version 0.5 beta: E-Mail, Passwort-Reset, Erinnerungen
Neue Abhängigkeit (freigegeben): `django-q2` 1.11. Neuer Service `worker` (`python manage.py qcluster`, gleiches Image, startet nach `app`).

**E-Mail**
- SMTP nur über Umgebungsvariablen (`EMAIL_*`, `DEFAULT_FROM_EMAIL`, `APP_BASE_URL`), erster Anbieter IONOS. Ohne `EMAIL_HOST` Console-Backend.
- `contracts.mail`: `build_mail(name, context, to, language)` und `send_mail_to_user(name, context, user)`; Vorlagen `contracts/templates/emails/<name>_subject.txt`, `<name>.txt`, `<name>.html` (gemeinsames Layout `emails/base.html`), Sprache des Empfängers (`UserPreferences.language`).

**Passwort-Reset und E-Mail-Adresse**
- Djangos Passwort-Reset unter `/accounts/password/reset/…` mit eigenen Templates (`web/password_reset/`, ohne Seitenleiste über `auth_layout`). Link „Passwort vergessen?“ auf der Anmeldeseite.
- E-Mail-Adresse pflegt jeder Benutzer unter Einstellungen (eindeutig, ohne Groß-/Kleinschreibung).

**Erinnerung (`contracts.Reminder`, Migration `0010`)**
- Genau eine pro Vertrag (OneToOne `contract.reminder`). Felder: `enabled`, `remind_on`, `lead_days` (0–60), `reason` (Kündigung, Vertragsüberprüfung, Sonstiges), `note`, `recipients` (Benutzer), intern `last_sent_on`, `completed_on`.
- Rechte folgen dem Vertrag (ändern mit Bearbeitungsrecht). Empfänger nur aus `perms.users_who_can_view(contract)`; beim Versand erneut geprüft (aktiv, E-Mail, Leserecht).
- Versand (`contracts.reminders.send_due_reminders`): täglich von `remind_on - lead_days` bis einschließlich `remind_on`, höchstens einmal pro Tag; ab `remind_on` aus und erledigt; verpasste Tage nicht nachholen. Zeitplan in django-q2 (`ensure_reminder_schedule`, täglich `REMINDER_SEND_TIME`), manuell `manage.py send_reminders`.
- Frontend: Karte auf der Vertragsseite, Formular `/contracts/<id>/reminder/`. Admin: Inline am Vertrag.

### Version 0.6 beta: Verwaltung im Frontend
Keine neuen Abhängigkeiten. Bereich unter `/manage/` (`web.manage_views`, `web.manage_forms`, Templates `web/manage/`), Abschnitt „Verwaltung“ in der Seitenleiste.

**Rolle Administrator**
- Neue Standardgruppe **„Administratoren“** (angelegt in `ensure_default_groups`) mit den globalen Rechten `auth.{view,add,change,delete}_{user,group}`. Prüfung über `perms.can_manage(user, action, model)`.
- Grenzen in `contracts.permissions`: keine Superuser bearbeiten (`can_edit_user`), eigene Gruppen/Status nie ändern (`can_change_status`), „Administratoren“ und Superuser-Status nur durch Superuser (`assignable_groups`), Löschen nur ohne eigene Objekte (`can_delete_user`). „Alle“ automatisch, Standardgruppen (`PROTECTED_GROUPS`) nicht umbenennen oder löschen.
- Django-Backend (`/admin/`) bleibt nur für Superuser; Link „Django-Verwaltung“ im Benutzermenü.

**Seiten**
| Pfad | Inhalt | Wer |
|---|---|---|
| `/manage/users/`, `new/`, `<id>/`, `<id>/edit/`, `<id>/mail/`, `<id>/active/`, `<id>/delete/` | Benutzer: Liste, anlegen mit Einladung, bearbeiten, Einladung/Reset-Link, deaktivieren, löschen | Administratoren, Superuser |
| `/manage/users/<id>/transfer/` | Alle Objekte übertragen (`perms.transfer_all_ownership`, Namenskonflikte vorher prüfen) | nur Superuser |
| `/manage/groups/`, `new/`, `<id>/`, `<id>/delete/` | Gruppen und Mitglieder | Administratoren, Superuser |
| `/manage/reminders/` | Erinnerungen aller Verträge | nur Superuser |
| `/manage/system/` | Version (`APP_VERSION`), Worker, E-Mail, SSO, Test-E-Mail | Administratoren, Superuser |

- Neue Benutzer ohne lokales Passwort; Einladung (`emails/invitation*`) mit Link zum Passwort wählen. `PASSWORD_RESET_TIMEOUT` 7 Tage für Einladung und Reset.

### Version 0.7 beta: Dokumente, SSO-Beschriftung
Keine neuen Abhängigkeiten.

**Dokumente (`contracts.Document`, Migrationen `0011`–`0013`)**
- Pro Vertrag beliebig viele (`contract.documents`), Quelle `upload` (Datei) oder `paperless` (Name und Dokument-ID, eindeutig pro Vertrag); genau eine Quelle (CheckConstraint und `clean()`).
- Logik in `contracts.documents`: PDF, JPG, PNG, WebP, DOCX, XLSX, ODT, ODS, TXT, EML bis 20 MB. Ablage `documents/<Jahr>/<Referenz>/<Dateiname>` (Jahr aus der Referenz), Originalname bereinigt, bei Kollision `_2`, `_3` … Datei und leere Ordner werden mit dem Dokument gelöscht (Signal, nach erfolgreicher Transaktion).
- Rechte folgen dem Vertrag wie bei Kosteneinträgen (`perms.CONTRACT_CHILD_MODELS`). Ausgabe über `web.document_views.document_file` unter `/media/documents/<pfad>` (= `Document.file.url`), nur mit Leserecht, sonst 404; PDF und Bilder inline, sonst Download.
- `CostEntry.document` (ForeignKey, `SET_NULL`, nur Dokumente desselben Vertrags) ersetzt `CostEntry.paperless_document_id`; `0012` wandelt vorhandene IDs in Paperless-Dokumente um.
- Frontend: Karte „Dokumente“ auf der Vertragsseite mit Symbol für die Quelle, `/contracts/<id>/documents/new/` (`?source=upload|paperless`), `/documents/<id>/edit/`, `/documents/<id>/delete/` per HTMX (ohne JavaScript als eigene Seiten). Admin: Inline am Vertrag.

**SSO-Beschriftung**
- `web.SiteSettings` (genau ein Datensatz, `SiteSettings.load()`, Migration `web/0002`): `sso_login_label`, leer = „SSO Login“. Pflege unter Verwaltung › System (Administratoren, Superuser). `OIDC_LOGIN_LABEL` entfällt.

**Betrieb**
- `LOGGING`: Fehler (500) mit Traceback in `docker compose logs`; gunicorn mit `--no-control-socket`.

### Version 0.8a beta: KI-Assistent (Grundlage, Fragen zu Verträgen)
Neue Abhängigkeiten (freigegeben): `openai`, `anthropic`. Neue App `assistant`.

- Einstellungen nur über `.env`: `AI_ENABLED`, `AI_PROVIDER` (`openai` | `anthropic`), `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL`, `AI_MAX_TOOL_ROUNDS`, `AI_TIMEOUT`. Ohne `AI_ENABLED` liefern die Seiten 404 und der Link fehlt.
- Nutzung nur mit Recht `assistant.use_assistant` über die Standardgruppe **„KI“** (`perms.GROUP_AI`, geschützt) oder als Superuser: `perms.can_use_assistant`.
- `assistant.providers`: eine Schnittstelle (`complete(system, messages, tools, allow_tools)`), anbieterneutrales Nachrichtenformat; `OpenAIProvider` (Chat Completions mit Werkzeugen), `AnthropicProvider` (Messages API, Standardmodell `claude-sonnet-5-5`).
- Claude: Antworten im Originalformat speichern (`Message.provider_content`, mit Denkschritten) und unverändert zurückgeben; System-Prompt pro Unterhaltung festschreiben (`Conversation.system_prompt`, Datum an der Benutzer-Nachricht); Werkzeugliste nie ändern (letzte Runde mit `tool_choice: none`); `AI_EFFORT`, `AI_MAX_TOKENS` (16000); Ablehnungen (`stop_reason: refusal`) als Hinweis im Chat; ohne `AI_BASE_URL` serverseitiger Fallback (`fallbacks: "default"`).
- `assistant.tools`: nur lesende Werkzeuge mit den Rechten des Benutzers (`search_contracts`, `get_contract`, `cost_overview`, `search_master_data`). **Keine Werkzeuge zum Löschen**, auch später nicht; Änderungen später nur als Vorschlag mit Freigabe durch den Benutzer.
- `assistant.agent.answer` läuft im Worker (`assistant.tasks`), Verlauf in `Conversation`/`Message`; Chat unter `/assistant/` mit HTMX-Abfrage alle 2 Sekunden. Jeder sieht nur seine Unterhaltungen.
- Worker: `poll` 2 s, `workers` 2.
- Fehler aus 0.7 behoben: Abbrechen im Kostenformular (Feld `document` verdeckte im `onclick` das globale `document`).

### Version 0.8b beta: KI-Assistent – neue Verträge aus Dokumenten
Neue Abhängigkeiten (freigegeben): `pypdf`; im Image `tesseract-ocr` (`deu`, `eng`) und `poppler-utils`. Keine Internetsuche (Kosten).

- Upload im Chat (PDF, JPG, PNG, WebP, TXT, EML bis 20 MB) als `assistant.Attachment` unter `assistant/<Unterhaltung>/`; Text wird im Worker lokal erkannt (`assistant.extraction`: pypdf, sonst `pdftoppm` + `tesseract`; EML mit angehängten PDFs). Erkannte Daten speichert der Assistent mit `save_document_facts` am Anhang. Nur wenn lokal nichts erkannt wird, geht die Datei an das Modell (nur Claude, PDF/Bild bis 10 MB).
- Änderungen nur als Vorschlag (`assistant.Proposal`, `assistant.proposals`): Vertragspartner, Kategorie, Verbraucher, Vertrag (mit erstem Kosteneintrag und Dokument) anlegen, Dokument einem Vertrag zuordnen. Karte mit allen Werten, „Freigeben“/„Ablehnen“ (`/assistant/proposals/<id>/<approve|reject>/`). Prüfung beim Erstellen und erneut bei der Freigabe, mit den Rechten des Benutzers; danach Ereignis (`Message.Role.EVENT`) an das Modell und neue Antwort. **Keine Vorschläge zum Löschen.**
- Werkzeuge pro Unterhaltung festgelegt (`Conversation.toolset`: `read` aus 0.8a, `documents` ab 0.8b), weil Claude keine Änderung der Werkzeugliste erlaubt.

### Version 0.9 beta: Backup und Import, optionale Vertragsfelder
Keine neuen Abhängigkeiten. Letzte Beta vor der öffentlichen Version.

- `contracts.backup`: ein Backup ist eine ZIP-Datei mit `manifest.json` (Format, Version, Migrationsstand, Anzahl je Modell), `data.json` (alle Modelle aus `BACKUP_MODELS`, Verweise auf Benutzer und Gruppen als Namen) und `media/…` (Logos, Dokumente, Anhänge des Assistenten). Nicht enthalten: Sitzungen, Login-Sperren, Aufgaben des Workers, `.env`.
- **Passwörter werden nie exportiert**, nur ob ein Benutzer eines hatte (`""` oder `"!"`). Nach dem Import hat kein Benutzer ein Passwort; wer eines hatte, bekommt `PASSWORD_RESET_MARKER` und wählt über „Passwort vergessen?“ ein neues (`WebPasswordResetForm.get_users`). Benutzer nur mit SSO bleiben ohne lokales Passwort.
- Der Import ersetzt den gesamten Bestand (kein Zusammenführen); Datenbank in einer Transaktion, Dateien erst danach; alle Sitzungen enden. Die ursprüngliche Regel „nur bei gleicher `APP_VERSION` und gleichem Migrationsstand“ ist seit Version 0.2.0 abgelöst (siehe dort).
- Oberfläche nur für Superuser: `/manage/backup/` (herunterladen, hochladen und prüfen), `/manage/backup/download/`, `/manage/backup/import/` (bestätigen oder abbrechen). Der Upload wird bis zur Bestätigung abgelegt (`store_upload`).
- Kommandozeile: `manage.py export_backup [--output Datei|-]`, `manage.py import_backup Datei [--yes]`.
- Neue Modelle müssen in `BACKUP_MODELS` (und Dateifelder in `FILE_FIELDS`) eingetragen werden.
- Fehler behoben: Chat des Assistenten folgt neuen Nachrichten.
- `Contract.consumer` und `Contract.start_date` sind optional (Migration `0014`). Anzeige „–“; im Assistenten sind `consumer_id` und `start_date` keine Pflichtangaben mehr, ohne Vertragsbeginn gilt der erste Kosteneintrag ab heute.

### Docker-Image (nach 0.9 beta)
- `.github/workflows/docker-image.yml`: bei einem Tag `v…` Image bauen, Tests im Image gegen PostgreSQL ausführen, dann für `amd64` und `arm64` nach `ghcr.io/brainx9/priscoma` schieben (`<Version>` und `latest`). Manuell gestartet: nur Bauen und Tests. Docker Hub erst, wenn das Repository öffentlich ist (im Workflow vorbereitet).
- `docker-compose.yml` lädt das fertige Image (`APP_IMAGE_TAG`, Standard `latest`), gebaut wird nur noch in der Entwicklung (`docker-compose.dev.yml`: `build: .`, Image `priscoma-app`).
- Betrieb nur mit Docker Compose: Ordner `/volume1/docker/priscoma` mit `docker-compose.yml`, `.env`, `db/`, `media/` und `backups/` (relative Pfade `${DATA_PATH:-.}/…`, `DATA_PATH` nur noch optional für bestehende Installationen mit `app/` und `data/`). Dateien per `curl` von GitHub (raw-Adresse), kein git auf der Synology.
- Container heißen `priscoma-app`, `priscoma-db` und `priscoma-worker` (`container_name`); die Compose-Dienste bleiben `app`, `db`, `worker`.
- Backup auf der Synology als Skript in der Aufgabenplanung mit `docker exec priscoma-db pg_dump …`; `scripts/backup.sh` nur noch für Installationen mit Repository.
- Veröffentlichung: `APP_VERSION` setzen, nach `main` mergen, Tag `vX.Y.Z` setzen und pushen (nur auf Anweisung).

### Version 0.9.1 beta: Administrator aus der .env
Keine neuen Abhängigkeiten, keine Migration. Änderung steckt im Image (`docker/entrypoint.sh`), daher neuer Tag `v0.9.1-beta`; Backups aus 0.9 beta lassen sich wegen der Versionsregel nicht importieren.

- `manage.py ensure_admin` (aufgerufen im Startskript nach den Migrationen): legt aus `ADMIN_USERNAME`, `ADMIN_PASSWORD` und optional `ADMIN_EMAIL` einen Superuser an, **nur wenn noch keiner existiert**. Spätere Änderungen der Variablen bleiben wirkungslos, es wird nie ein Passwort überschrieben. Prüfung mit Djangos Passwortregeln und Feldvalidierung; Fehler stehen im Log (nie das Passwort) und brechen den Start nicht ab. `createsuperuser` bleibt als Alternative.
- `.env.example` ist seit 0.9.1 englisch und für die Veröffentlichung bereinigt (keine Hinweise auf einzelne Entwicklungsumgebungen, neutrale Beispieladressen). Neue Variablen dort englisch dokumentieren.

### Version 0.1.0: erste öffentliche Version
- Fasst die Beta-Versionen 0.2 bis 0.9.1 der privaten Entwicklung zusammen. Das Repository ist öffentlich, mit frischer Historie (ein Anfangs-Commit). Das bisherige private Repository liegt als Archiv (`contracts-manager-archive`).
- `APP_VERSION` ist `0.1.0`, Tag `v0.1.0`, Image `ghcr.io/brainx9/contracts-manager:0.1.0` und `latest`. Für Compose-Datei und Image ist kein Token mehr nötig (Paket auf `ghcr.io` öffentlich). Backups aus den Beta-Versionen lassen sich wegen der Versionsregel nicht importieren.
- Die Abschnitte „Version 0.x beta“ oben beschreiben die Entstehung und bleiben als Spezifikation erhalten.

### Version 0.2.0: Zahlungsmethode, Import älterer Backups, Favicon
Keine neuen Abhängigkeiten. Die Werkzeuge des KI-Assistenten (`assistant/tools.py`) sind unverändert.

**Zahlungsmethode (`contracts.PaymentMethod`, Migration `0015`)**
- Stammdaten wie Vertragspartner, Kategorie und Verbraucher: `OwnedModel` mit `name` (eindeutig pro Eigentümer) und optionalem `icon`; Rechte-Tabellen `PaymentMethodUserObjectPermission`/`PaymentMethodGroupObjectPermission`; in `perms.owned_models()` und `ownership_conflicts`; Gruppe „Benutzer“ hat `add_paymentmethod`. Deutsche Bezeichnung „Zahlungsmethode“ („Zahlweise“ ist `CostEntry.payment_interval`).
- `Contract.payment_method`: optional, `PROTECT`.
- `contracts.logos` gilt für `Provider.logo` und `PaymentMethod.icon` (`validate_image`, `process_image`, `connect_file_cleanup(model, field)`); Icons liegen unter `payment_icons/`.
- Frontend: `/payment-methods/` mit den `MasterData…`-Ansichten, Menü „Stammdaten“; Icon über `web.views.payment_method_icon` unter `/media/payment_icons/<datei>` nur mit Leserecht, sonst 404; Anzeige über `web/includes/payment_method_icon.html`. Vertrag: Auswahl im Formular (`visible_or_current`, Link „Neue Zahlungsmethode“), Anzeige auf der Vertragsseite, Filter in der Vertragsliste (nur wenn sichtbare Verträge eine Zahlungsmethode haben), keine Spalte.
- Standardwerte PayPal, American Express, Visa, Lastschrift (`contracts.payment_defaults`): normale Datensätze, Eigentümer ist der erste Superuser, Gruppe „Alle“ als Leser. Einmalig, gemerkt in `web.SiteSettings.default_payment_methods_created` (Migration `web/0003`): nach den Migrationen, beim Speichern eines Superusers und nach einem Import. Ein gelöschter Standardwert kommt nicht wieder. Icons sind selbst gezeichnete Kacheln in `contracts/payment_icons/` (keine Logos der Anbieter, Markenrecht).

**Backup**
- `PaymentMethod`, die beiden Rechte-Tabellen und `payment_icons/` sind im Backup.
- Import älterer Versionen (`contracts.backup_upgrades`): `VERSIONS` nennt je unterstützter Version den Migrationsstand der eigenen Apps (`contracts`, `web`, `assistant`) und den Schritt zur nächsten Version; vor dem Laden durchläuft `data.json` die Kette (0.1.0 → 0.2.0 → …). 0.2.0 importiert Backups aus 0.1.0 und 0.2.0; neuere Versionen, Beta-Versionen und ein unpassender Migrationsstand werden mit eigener Meldung abgelehnt. Der Stand von `auth`, `contenttypes` und `guardian` wird nicht mehr verglichen.
- **Jede neue Version ergänzt einen Eintrag in `VERSIONS`** (und bei der vorherigen den Schritt, notfalls `no_changes`); ein Test prüft, dass `APP_VERSION` und der Migrationsstand dort stehen.
- Testdatei `contracts/test_data/backup-0.1.0.zip`: echtes Backup aus dem Image 0.1.0, nur erfundene Demodaten.
- Bestätigungsseite und `import_backup` zeigen die Version des Backups und weisen auf eine ältere hin.

**Weiteres**
- Favicon aus `docs/logo.svg`: `web/static/web/favicon.svg`, `favicon.ico` (16/32/48 px), `apple-touch-icon.png` (180 px), eingebunden in `base.html`; `/favicon.ico` leitet auf die statische Datei weiter (Django-Admin).
- GitHub-Issue-Formulare unter `.github/ISSUE_TEMPLATE/` (englisch, feste Feld-IDs), leere Issues aus, Links zur Doku und zur privaten Sicherheitsmeldung.
- README „Configuration“ nennt alle Variablen; `config/tests.py` vergleicht die in `config/settings.py` gelesenen Variablen mit README und `.env.example` (läuft nur, wenn das README vorhanden ist, also nicht im Image). Neue Variablen an beiden Stellen eintragen.
- `APP_VERSION` ist `0.2.0`; Tag `v0.2.0` und Push nur auf Anweisung.

### Version 0.3.0: KI-Einstellungen in der Verwaltung, Gruppe „KI“, Docker Hub
Keine neuen Abhängigkeiten. Die Werkzeuge des KI-Assistenten (`assistant/tools.py`) sind unverändert.

**KI-Einstellungen (`/manage/ai/`, nur Superuser)**
- `web.SiteSettings` (Migration `web/0004`): `ai_enabled` (leer, `on`, `off`), `ai_provider`, `ai_model`, `ai_base_url`, `ai_api_key`, `ai_system_prompt`. Ein leeres Feld bedeutet „Wert aus der `.env`“. `AI_EFFORT`, `AI_MAX_TOKENS`, `AI_MAX_TOOL_ROUNDS` und `AI_TIMEOUT` bleiben nur in der `.env`.
- `assistant.config` ist die einzige Stelle, die Verwaltung und `.env` zusammenführt (`current()`, `enabled()`, `merge()`); Anbieter (`get_provider(config=None)`), Agent, `perms.can_use_assistant` und die Ansichten lesen nur von dort, nie direkt `settings.AI_ENABLED`/`AI_PROVIDER`/`AI_MODEL`/`AI_BASE_URL`/`AI_API_KEY`.
- **API-Schlüssel:** einzige Zugangsdaten in der Datenbank (Entscheidung des Maintainers). Er wird nie angezeigt (leeres Feld = behalten, Kästchen zum Entfernen), nie ins Backup geschrieben (`contracts.backup.serialize_objects`) und nie aus einem Backup übernommen; beim Import bleibt der Schlüssel der Installation (`installed_ai_api_key`). Fehlermeldungen der Anbieter ersetzen ihn durch `***`.
- **System-Prompt:** `assistant.agent.DEFAULT_PROMPT` ist der änderbare allgemeine Teil (eigener Text in `ai_system_prompt`, unveränderter Standard wird nicht gespeichert, „Auf Standard zurücksetzen“). `FIXED_RULES` (Sprache, Datum, Sichtbarkeit, reiner Text, nie löschen, Änderungen nur als Vorschlag) wird immer angehängt und ist nicht änderbar. Ein geänderter Prompt gilt für neue Unterhaltungen (`Conversation.system_prompt` bleibt festgeschrieben).
- **Test** (`assistant.selftest`): prüft die eingegebenen, nicht gespeicherten Werte (`AISettingsForm.candidate()`) in vier Schritten: `connection`, `tools`, `local` (pypdf und Tesseract mit erzeugten Testdateien), `file` (PDF als Werkzeug-Ergebnis an das Modell, nur Claude, sonst „nicht verfügbar“). Läuft im Webserver, nicht im Worker, damit ein ungespeicherter Schlüssel nirgends abgelegt wird: per HTMX ein Schritt je Anfrage (Zeitgrenze 25 s, gunicorn 60 s), ohne JavaScript alle nacheinander mit 8 s. Ohne Verbindung enden die weiteren Schritte.

**Gruppe „KI“**
- `perms.GROUP_DESCRIPTIONS`/`group_description` beschreiben die vier Standardgruppen (Gruppenliste, Gruppenseite, Benutzerformular; Filter `group_description` in `web_format`).
- `perms.shareable_groups(obj)`: Freigaben im Frontend und im Django-Admin bieten „KI“ nicht an; hat die Gruppe an einem Objekt schon eine Rolle, bleibt sie dort sichtbar und entfernbar.

**Docker Hub**
- Der Workflow veröffentlicht an Docker Hub (`brainx9/contracts-manager`, Secrets `DOCKERHUB_USERNAME` und `DOCKERHUB_TOKEN`) und zusätzlich wie bisher an `ghcr.io`. `docker-compose.yml` und die Doku nennen Docker Hub; ältere Compose-Dateien mit `ghcr.io` funktionieren weiter. Ohne die Secrets wird nichts veröffentlicht.

**Weiteres**
- Backup: Eintrag `0.3.0` in `backup_upgrades.VERSIONS`, Schritt von 0.2.0 ist `no_changes`.
- `APP_VERSION` ist `0.3.0`; Tag `v0.3.0`, Push und GitHub-Release nur auf Anweisung.

### Version 0.3.1: Sicherheitsupdate (Pillow)
Keine neuen Abhängigkeiten, keine Migration, keine Änderung an der Oberfläche.

- `Pillow>=13.0,<14` (bisher `<13`): Pillow 12.3.0 hat zahlreiche Sicherheitsmeldungen, die erst 13.0.0 behebt. Die App öffnet hochgeladene Bilder mit Pillow (`contracts.logos`, `assistant.extraction`). **Obergrenzen in `requirements.txt` bei Sicherheitsmeldungen prüfen**, sie können ein Update verhindern.
- `Dockerfile`: `pip` wird vor der Installation aktualisiert (das Basis-Image bringt eine ältere Version mit).
- Backup: Eintrag `0.3.1` in `backup_upgrades.VERSIONS`, Schritt von 0.3.0 ist `no_changes`.
- `APP_VERSION` ist `0.3.1`; Tag `v0.3.1`, Push und GitHub-Release nur auf Anweisung.

### Version 0.4.0: E-Mail und SSO in der Verwaltung, Markdown in Notizen, Sicherheitsupdates
Neue Abhängigkeit (freigegeben): `markdown-it-py` (4.x). Die Werkzeuge des KI-Assistenten (`assistant/tools.py`) sind unverändert.

**Richtung (Entscheidung des Maintainers):** Einstellungen langfristig in der Verwaltung statt in der `.env`. Die `.env` wird weiter unterstützt; dort bleiben muss nur, was vor der Datenbank oder von Docker gebraucht wird (`SECRET_KEY`, `POSTGRES_*`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `USE_HTTPS`, Ports, `APP_IMAGE_TAG`, `APP_UID`/`APP_GID`, `ADMIN_*`). Noch nur in der `.env`: `PAPERLESS_URL`, `AI_EFFORT`, `AI_MAX_TOKENS`, `AI_MAX_TOOL_ROUNDS`, `AI_TIMEOUT`, `AXES_*`, `SECURE_HSTS_SECONDS`, `DJANGO_LOG_LEVEL`.

**Gemeinsame Regeln für Einstellungen in der Verwaltung**
- Felder in `web.SiteSettings` (Migration `web/0005`), ein leeres Feld bedeutet „Wert aus der `.env`“. `web.site_config` ist die einzige Stelle, die beides zusammenführt: `mail()`, `reminder_time()`, `sso()` (wie `assistant.config` für den Assistenten). Kein Code liest `settings.EMAIL_*`, `DEFAULT_FROM_EMAIL`, `APP_BASE_URL`, `REMINDER_SEND_TIME` oder `settings.OIDC_*` direkt.
- Zugangsdaten stehen in `SiteSettings.SECRET_FIELDS` (`ai_api_key`, `email_password`, `sso_client_secret`): nie anzeigen (leeres Feld = behalten, Kästchen zum Entfernen; `SecretFieldMixin`), nie ins Backup, beim Import bleiben die Werte der Installation (`contracts.backup.installed_secrets`). Neue Zugangsdaten dort eintragen.
- Seiten nur für Superuser, mit „Testen“ der eingegebenen, nicht gespeicherten Werte (`candidate()` am Formular). Änderungen gelten ohne Neustart, auch im Worker.

**E-Mail (`/manage/email/`)**
- Felder: `email_host`, `email_port`, `email_security` (`starttls`, `ssl`, `none`), `email_user`, `email_password`, `email_sender` (auch mit Anzeigename), `app_base_url`, `reminder_send_time` (`HH:MM`).
- `EMAIL_BACKEND` ist immer `web.mail_backend.SiteEmailBackend`: liest bei jedem Versand die gültigen Werte, ohne Server Ausgabe ins Log. `contracts.mail.build_mail` setzt Absender und Adresse der App aus `site_config.mail()`.
- Der Test schickt eine E-Mail an die eigene Adresse (`smtp_backend(candidate)`). Nach dem Speichern und nach einem Import passt `ensure_reminder_schedule()` den Zeitplan des Workers an.

**Single Sign-on (`/manage/sso/`)**
- Felder: `sso_enabled`, `sso_create_users` (leer, `on`, `off`), `sso_base_url`, `sso_client_id`, `sso_client_secret`, `sso_username_claim`, `sso_scopes`, `sso_sign_algo`, die vier Endpunkte, dazu `sso_login_label`. Endpunkt: eigener Wert, sonst Synology-Pfad unter der Adresse aus der Verwaltung, sonst `.env`.
- `web.oidc.SSOBackend` ist immer in `AUTHENTICATION_BACKENDS` und meldet ausgeschaltet niemanden an. mozilla-django-oidc liest über `get_settings`; Backend und Ansichten überschreiben das (`ConfiguredMixin`). **Das Backend darf beim Erzeugen nichts aus der Datenbank lesen** (Django erzeugt alle Backends bei jeder Rechteprüfung; ein Test prüft das).
- Einschalten nur mit vollständigen Angaben; die lokale Anmeldung bleibt immer möglich. Der Test (`web.sso_check`) prüft Vollständigkeit und die Erreichbarkeit von JWKS-, Token- und Benutzerdaten-Endpunkt; ob Client-ID und Secret stimmen, zeigt erst eine Anmeldung.

**Markdown in Notizen**
- `web.markdown.render` (Filter `markdown` in `web_format`) für die Notizen von Vertrag, Vertragspartner und Verbraucher; Kosteneinträge und Dokumente bleiben reiner Text. Gespeichert wird weiter der eingegebene Text.
- Sicherheit: kein HTML aus der Eingabe (`html: False`), keine Bilder, Links nur mit unbedenklichem Schema und mit `rel="noopener noreferrer nofollow"`. Einfache Zeilenumbrüche bleiben erhalten (`breaks`), damit ältere Notizen gleich aussehen.

**Sicherheitsupdates (Docker Scout)**
- `Dockerfile`: `apt-get upgrade` (Korrekturen von Debian, z. B. zlib) und `pip` nach der Installation entfernen (bringt eine Kopie von Teilen von setuptools mit; im Betrieb unnötig). Im Container gibt es daher kein `pip`.
- `docker-compose.yml` (nach 0.3.1): Healthcheck der App in der Shell (`bash`, `/dev/tcp`) statt mit Python.

**Doku nach 0.4.0 (Entscheidung des Maintainers)**
- `.env.example` und die Anleitungen in `docs/` nennen die Variablen für E-Mail, Single Sign-on und die Verbindung des KI-Assistenten nicht mehr (`EMAIL_*`, `DEFAULT_FROM_EMAIL`, `APP_BASE_URL`, `REMINDER_SEND_TIME`, `OIDC_*`, `AI_ENABLED`, `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL`, `AI_BASE_URL`); sie wirken weiter. Das README führt sie in einer eigenen Tabelle „Settings that moved to the app“ mit dem Hinweis, sie nicht mehr zu nutzen. `config/tests.py` (`MOVED_TO_APP`) prüft beides. Wandert eine weitere Einstellung in die Verwaltung: dort eintragen, aus `.env.example` entfernen, im README in die zweite Tabelle verschieben.

**Weiteres**
- Backup: Eintrag `0.4.0` in `backup_upgrades.VERSIONS`, Schritt von 0.3.1 ist `no_changes`.
- `APP_VERSION` ist `0.4.0`; Tag `v0.4.0`, Push und GitHub-Release nur auf Anweisung.

### Version 0.5.0: Ollama, Versionsanzeige und Update-Hinweis
Keine neuen Abhängigkeiten. Die Werkzeuge des KI-Assistenten (`assistant/tools.py`) sind unverändert.

**Ollama (Anbieter `ollama`)**
- Eigener Eintrag in `SiteSettings.AI_PROVIDER_CHOICES` und `assistant.providers.PROVIDERS`, technisch derselbe `OpenAIProvider` (OpenAI-Schnittstelle von Ollama), ohne API-Schlüssel. Ohne Adresse gilt `assistant.config.OLLAMA_DEFAULT_URL` (`http://host.docker.internal:11434/v1`, der Docker-Host); eine Adresse der `.env` gilt nur, wenn dort auch Ollama der Anbieter ist. Ein Ollama auf einem anderen Rechner: dessen Adresse in der Verwaltung eintragen.
- `docker-compose.yml`: `extra_hosts: host.docker.internal:host-gateway` bei `app` und `worker`, damit der Name im Container auf den Docker-Host zeigt (Änderung der Compose-Datei, in den Release-Notes erwähnen).
- Der KI-Test hängt bei einem Fehler mit Ollama eine Ursachenliste an (`selftest.ollama_hint`); Dateien gehen wie bei allen Anbietern außer Claude nie an das Modell.

**Versionsanzeige und Update-Hinweis (`web.update_check`, nur Superuser)**
- Seitenleiste: Version und, wenn neuer, „Update x.y.z“ mit Link auf die Release-Notes (`web.context_processors.version_notice`, nur Superuser, eine Abfrage, kein Netzzugriff). Karte „Version und Updates“ unter Verwaltung › System (nur Superuser) mit „Jetzt prüfen“ und Schalter.
- Der Worker fragt täglich `api.github.com/repos/BrainX9/priscoma/releases/latest` (Zeitplan `web.check_for_updates`, `web.apps.ensure_update_schedule`, erste Prüfung 5 Minuten nach dem Anlegen; Aufgabe `web.tasks.check_for_updates`). Ergebnis in `SiteSettings.latest_version` und `update_checked_at`; Seiten fragen nie selbst. Anonyme Anfrage, nur Standardbibliothek (`urllib`), allgemeiner User-Agent. **Standardmäßig an** (Entscheidung des Maintainers), abschaltbar (`SiteSettings.update_check`). Versionen werden numerisch verglichen, Beta-Namen ignoriert, Fehler lassen den letzten Stand stehen.
- Neue Migration `web/0006`.

**Sicherheit (Docker Scout)**
- Gemeldet waren libxml2, poppler, expat, krb5, openjpeg2 und tar (Debian trixie), alle „Fix available: No“. `apt-get upgrade` fand nichts; die Pakete hängen an Tesseract, Poppler (Texterkennung) bzw. `dpkg` und lassen sich nicht entfernen. Nichts geändert; vor jedem Release das gebaute Image erneut prüfen.

**Weiteres**
- Backup: Eintrag `0.5.0` in `backup_upgrades.VERSIONS`, Schritt von 0.4.0 ist `no_changes`.
- `APP_VERSION` ist `0.5.0`; Tag `v0.5.0`, Push und GitHub-Release nur auf Anweisung.

### Version 0.6.0: Dokument-KI für Scans und Fotos
Keine neuen Abhängigkeiten (OpenAI-SDK, Pillow und poppler sind vorhanden). Die Werkzeuge des KI-Assistenten (`assistant/tools.py`) sind unverändert.

**Ziel (Auftrag des Maintainers, Fokus IONOS):** Bilderkennung für OpenAI-kompatible Anbieter und Ollama. Umgesetzt als zusätzliche „Dokument-KI“, weil bei IONOS die Modelle für Werkzeugaufrufe und die für Bilder/OCR verschiedene sind und die OpenAI-Schnittstelle Bilder nur in Benutzer-Nachrichten erlaubt (nicht in Werkzeug-Ergebnissen wie bei Claude).

- `web.SiteSettings` (Migration `web/0007`): `reader_provider` (leer = wie Hauptmodell, `openai`, `ollama`), `reader_model` (leer = aus), `reader_base_url`, `reader_api_key` (in `SECRET_FIELDS`), `reader_kind` (`vision`: Bild mit Anweisung; `ocr`: nur das Bild, z. B. `lightonai/LightOnOCR-2-1B`). Keine `.env`-Variablen.
- `assistant.config.ReaderConfig` und `merge_reader`; `AIConfig.reader` (None = nur lokal). Adresse und Schlüssel des Hauptmodells gelten nur bei gleichem Anbieter; Claude als Hauptmodell braucht einen eigenen Anbieter für die Dokument-KI.
- `assistant.vision`: Seiten mit `pdftoppm` (200 dpi, höchstens 8) in JPEG umwandeln, mit Pillow auf 2400 px verkleinern (Transparenz auf Weiß, EXIF-Drehung), je Seite eine Anfrage (`image_url` als Base64, `max_tokens` 4096, `temperature` 0), Zeitbudget 240 s (Worker-Timeout 300 s), Fehler als `ProviderError` ohne Schlüssel.
- `assistant.extraction.extract(path, name, reader=None)`: Die Dokument-KI liest nur Dateien ohne Text (Scans, Fotos, gescannte PDFs auch in E-Mails), statt Tesseract; bei Fehler oder leerem Ergebnis Tesseract wie bisher. Neues Verfahren `Attachment.Method.VISION` (Migration `assistant/0004`). `agent.read_pending_attachments` holt die Konfiguration einmal.
- KI-Test: neuer Schritt `reader` (erzeugtes Bild mit Zahl, ohne Dokument-KI „nicht verfügbar“); `local` prüft weiter nur Tesseract.
- Backup: Eintrag `0.6.0` in `backup_upgrades.VERSIONS`, Schritt von 0.5.0 ist `no_changes`.
- `APP_VERSION` ist `0.6.0`; Tag `v0.6.0`, Push und GitHub-Release nur auf Anweisung. GitHub-Themen um `ai-assistant`, `ollama`, `ocr` ergänzt (Freigabe des Maintainers).

### Version 0.7.0: Vertragsstatus, Compose ohne .env, Variablentabelle
Keine neuen Abhängigkeiten.

**Status und „Gekündigt zum“ (`contracts.Contract`, Migration `0016`)**
- `Contract.Status`: `active` (grün, „Aktiv“), `notice_sent` (orange, „Kündigung verschickt“), `cancelled` (rot, „Gekündigt“), `archived` (grau, „Archiviert“); Standard `active`. `cancelled_as_of`: Datum, zu dem die Kündigung wirkt (optional). Namen vom Maintainer bestätigt.
- Anzeige als Ampel-Punkt (`web/includes/status_dot.html`, CSS `.status-dot.status-<wert>`, Text als Tooltip und für Screenreader): erste Spalte der Vertragsliste (sortierbar), Vertragstabellen der Stammdaten, Vertragsseite. Formular: Status optional (ohne Angabe bleibt er), Django-Admin mit Filter.
- **Archivierte Verträge ruhen** (Entscheidung des Maintainers): nicht in der Übersicht, standardmäßig nicht in der Vertragsliste (Statusfilter: leer = alle außer archivierten, ein Status, `all`), nie in Summen (`total_current_costs`, Monatssummen der Stammdatenlisten), keine Erinnerungen (`reminders.send_due_reminders`). Gekündigte, nicht archivierte Verträge zählen weiter.
- KI-Werkzeuge: `_contract_summary` liefert `status` und `cancelled_as_of` (nur lesend, keine neuen Werkzeuge).

**Compose-Dateien**
- `docker-compose.yml` (mit `.env`, unverändert), `docker-compose.no-env.yml` (alle Werte in der Datei, optionale auskommentiert), `docker-compose.no-env-minimal.yml` (nur Pflichtwerte und erster Administrator). Die beiden `no-env`-Dateien sind wie `.env.example` englisch kommentiert, nutzen YAML-Anker (`x-app-settings`, Datenbankwerte einmal) und reichen `$$` an den Container weiter; `config/tests.py` (`NoEnvComposeTest`) prüft Pflichtwerte und dass nichts aus einer `.env` ersetzt wird.
- `config/settings.py`: Ohne `DATABASE_URL` wird die Adresse aus `POSTGRES_DB`/`POSTGRES_USER`/`POSTGRES_PASSWORD` gebildet (Server `db`, Passwort URL-kodiert, Sonderzeichen erlaubt). Neue Variablen in einer `no-env`-Datei ergänzen.

**Doku**
- README: Tabelle 1 „Variables in `.env`“ mit Spalte Pflicht/optional (zuerst Pflicht) und Standardwert; Tabelle 2 „Settings that moved to the app“ unverändert. Schnellstart mit den drei Compose-Dateien.
- `docs/docker-hub.md`: Text für die Docker-Hub-Übersicht (Maintainer kopiert ihn nach jedem Release; absolute Links). Bei Änderungen an Funktionen oder Variablen mitpflegen.

**Weiteres**
- Backup: Eintrag `0.7.0` in `backup_upgrades.VERSIONS`, Schritt von 0.6.0 ist `no_changes`.
- `APP_VERSION` ist `0.7.0`; Tag `v0.7.0`, Push und GitHub-Release nur auf Anweisung.

### Version 0.8.0: Vorgänger/Nachfolger, erster Administrator im Browser, Mistral
Keine neuen Abhängigkeiten.

**Fehler aus 0.7.0 behoben:** `web/contracts/form.html` gab die Felder `status` und `cancelled_as_of` nicht aus (die Tests hatten das Formular nur direkt abgeschickt). Neue Felder im Vertragsformular immer auch in die Vorlage eintragen; ein Test prüft die gerenderte Seite.

**Vorgänger und Nachfolger (`Contract.predecessor`, Migration `contracts/0017`)**
- `OneToOneField("self", SET_NULL, related_name="successor")`: eine Verknüpfung, von beiden Seiten sichtbar (`contract.successor_contract`), höchstens ein Vorgänger und ein Nachfolger. `Contract.clean()` verhindert Kreise.
- Formular: Feld `predecessor` und Formularfeld `successor` (setzt beim anderen Vertrag `predecessor`). Wählbar nur Verträge mit **Bearbeitungsrecht** (Entscheidung des Maintainers) und freier Gegenseite (`web.forms.link_candidates`); ist der verknüpfte Vertrag nicht bearbeitbar, bleibt das Feld gesperrt. Suchmaske: HTMX filtert die Auswahlliste (`contract_link_options`, `/contracts/link-options/`), ohne JavaScript bleibt die volle Liste.
- Vertragsseite zeigt beide Verknüpfungen nur, wenn sichtbar; Django-Admin, KI-Werkzeug `get_contract` (nur sichtbare).

**Erster Administrator im Browser**
- Ohne einen einzigen Benutzer leitet die Anmeldung auf `/setup/` (`web.views.FirstAdminView`, `FirstAdminForm`): Benutzername, E-Mail (optional), Passwort mit den üblichen Regeln; danach angemeldet, die Seite liefert 404. Gleichzeitige Anfragen über eine Sperre auf `SiteSettings`.
- `ADMIN_USERNAME`/`ADMIN_PASSWORD`/`ADMIN_EMAIL` legen **keinen** Administrator mehr an; `manage.py ensure_admin` weist beim Start nur noch auf gesetzte Variablen hin. Bestehende Administratoren bleiben. Aus README, `.env.example`, Compose-Dateien, Doku und `docs/docker-hub.md` entfernt; `createsuperuser` bleibt.
- Ohne Schutzcode (Entscheidung des Maintainers, als spätere Option vorgemerkt: Einrichtungscode im Protokoll). Die Doku rät, den Administrator vor der Freigabe ins Internet anzulegen.

**`ALLOWED_HOSTS` und `CSRF_TRUSTED_ORIGINS` optional (empfohlen)**
- Ohne `ALLOWED_HOSTS` gilt `["*"]` (`settings.ALLOWED_HOSTS_SET` = False, Hinweis unter Verwaltung › System). Links mit Zugang zum Konto (Einladung, Passwort-Reset) bilden sich über `contracts.mail.link_url` immer aus der „Adresse der App“, nur ohne sie aus der Anfrage.
- `CSRF_TRUSTED_ORIGINS` braucht man nur, wenn der Reverse Proxy Adresse oder Schema ändert.

**Mistral AI (Wunsch des Maintainers: statt IONOS)**
- Anbieter `mistral` (`OpenAIProvider`, Standardadresse `assistant.config.MISTRAL_DEFAULT_URL` = `https://api.mistral.ai/v1`, `DEFAULT_URLS`); Nachrichten für Mistral mit Werkzeugname im Werkzeug-Ergebnis und leerem Text statt `null` (`convert_messages(..., mistral=True)`).
- Dokument-KI: Art `mistral_ocr` (`assistant.vision.mistral_ocr`, `POST <adresse>/ocr`, Modell z. B. `mistral-ocr-latest`): PDFs direkt als Base64 (höchstens 8 Seiten), Fotos als Bild; nur mit Anbieter Mistral (Formularprüfung). Migration `web/0008`.
- Nicht gegen die echte API geprüft; Werkzeugaufrufe über die OpenAI-Schnittstelle von Mistral zeigt der Test-Knopf.

**Weiteres**
- Backup: Eintrag `0.8.0` in `backup_upgrades.VERSIONS`, Schritt von 0.7.0 ist `no_changes`.
- `APP_VERSION` ist `0.8.0`; Tag `v0.8.0`, Push und GitHub-Release nur auf Anweisung.

### Version 0.9.0 (Teil 1): Paperless über die API
Keine neuen Abhängigkeiten (API mit `urllib`). Zwei Pull Requests, Veröffentlichung als 0.9.0 nach Teil 2.

**Verwaltung › Paperless (`/manage/paperless/`, nur Superuser)**
- `web.SiteSettings` (Migration `web/0009`): `paperless_mode` (`off` Standard, `links`, `api`), `paperless_url`, `paperless_token` (in `SECRET_FIELDS`), `paperless_tags` (kommagetrennt), `paperless_user_tag` und `paperless_user_tag_prefix` (Standard `CM-`, ergibt z. B. `CM-anna`). „Testen“ (`paperless.check`) prüft Adresse, Token und Tags, legt nichts an; eine Weiterleitung (meist Anmeldeseite) gilt als falsche Adresse.
- `contracts.paperless` ist die einzige Stelle: `config()`/`merge()` (`PaperlessConfig.links`, `.api`), Links (`document_url`, `correspondent_url`, nur in `links`/`api`), API-Client (`check`, `tag_ids` legt fehlende Tags ohne Zuordnung an, `upload` = `post_document`, `task_state` für Paperless 2.x und 3.x, `open_document`). Fehler als `PaperlessError` ohne Token.
- `PAPERLESS_URL` wird einmalig übernommen (`web.env_import`, nach jeder Migration, Merker `SiteSettings.env_imported`): Modus „Nur Links“; danach ignoriert (Hinweis im Protokoll). README: Tabelle „Settings that moved to the app“.

**Dokumente (Migration `contracts/0018`)**
- Uploads dürfen zusätzlich eine `paperless_document_id` haben (CheckConstraint `document_source_matches_v2`); nachtragen im Bearbeitungsformular (nicht bei Modus `off`, nicht während einer Übertragung). Eindeutig pro Vertrag wie bisher.
- Modus `api`: Paperless-Dokumente öffnen über `web.document_views.paperless_document` (`/documents/<id>/paperless/`, Leserecht am Vertrag, sonst 404; PDF-Fassung inline, `?original=1` Download; Fehlerseite 502). Es zählen nur die Rechte in Contracts Manager. `Document.paperless_url` liefert je nach Modus diese Adresse oder den Link in Paperless; `paperless_web_url` immer den Link.
- „An Paperless übertragen“ (`/documents/<id>/paperless/sync/`, Bearbeitungsrecht, nur Uploads ohne ID): `web.paperless_sync` im Worker; Upload mit Titel, Tags, Benutzer-Tag und Korrespondent (vom Vertragspartner), dann Stand der Aufgabe abfragen (120 s, danach alle 2 Minuten per `Schedule.ONCE`, höchstens eine Stunde). Felder `paperless_sync` (`pending`/`failed`), `paperless_sync_task`, `paperless_sync_error`, `paperless_sync_started`. Die Liste fragt währenddessen `document_section` (`/contracts/<id>/documents/`) alle 3 s ab.
- Modus `off`: im Dokumentformular nur Uploads.
- Gegen Paperless-ngx 3.5.1 lokal geprüft (Tags, Benutzer-Tag, Korrespondent, Aufgabenstand, PDF-Fassung, Original, Fehlerfälle).

**Weiteres**
- Tests: `contracts.testing.paperless_settings` statt `override_settings(PAPERLESS_URL=…)`.
- Backup: Eintrag `0.9.0` in `backup_upgrades.VERSIONS`, Schritt von 0.8.0 ist `no_changes`. `APP_VERSION` ist `0.9.0`.

### Version 0.9.0 (Teil 2): Einstieg ohne .env, Variablen in vier Gruppen
Keine neuen Abhängigkeiten (`setpriv` aus util-linux ist im Basis-Image).

**Einstellungen nur noch in der Verwaltung**
- `web.env_import` übernimmt KI, E-Mail, SSO und Paperless einmalig aus der `.env` (`FIELDS`: Name in settings, Variable, Feld, Umwandlung): nur tatsächlich gesetzte Variablen (`os.environ`), nur in leere Felder; Gruppen in `SiteSettings.env_imported`. Danach Hinweis im Protokoll bei jedem Start. Läuft nach jeder Migration, legt ohne alte Variablen keinen Datensatz an; passt den Zeitplan der Erinnerungen an.
- `web.site_config` (`mail_defaults`, `sso_defaults`, `REMINDER_DEFAULT`) und `assistant.config.defaults()` lesen die alten Variablen nicht mehr; leeres Feld = Standardwert, leere Adresse = Standard des gewählten Anbieters. Formulare ohne Auswahl „wie in der .env“ (Schalter vorbelegt mit „Aus“, Verschlüsselung mit STARTTLS).
- Tests: `contracts.testing.env_settings(**alte_variablen)` setzt Variablen und Verwaltung wie nach der Übernahme; `site_settings(**felder)`. `config.test_runner.TestRunner` entfernt die archivierten Variablen aus der Umgebung, damit Tests nicht von der Entwicklungs-`.env` abhängen.

**`SECRET_KEY` optional**
- Ohne `SECRET_KEY` erzeugt `config.secret_key.load_or_create` den Schlüssel in `CONFIG_DIR` (Container `/config`, Host-Ordner `config` neben der Compose-Datei; Entscheidung des Maintainers): Rechte 600, atomar per `os.link` (App und Worker gleichzeitig), nicht im Backup. Verlust = alle abgemeldet, keine Daten weg. `/app/config` ist das Django-Projekt, deshalb `/config`.

**Start ohne `chown`**
- Dockerfile ohne `USER`; `docker/entrypoint.sh` als root: Besitzer von `media` und `config` auf `APP_UID:APP_GID` (nur abweichende Einträge, Fehler brechen nicht ab), `config` 700, dann `setpriv --reuid --regid --clear-groups --inh-caps=-all`. Mit `user:` in alten Compose-Dateien läuft es wie bisher ohne root.
- `manage.py` wechselt im Image (`PRISCOMA_IMAGE=1`) als root ebenfalls zum App-Benutzer (`docker compose exec app python manage.py …`); der Bauschritt im Dockerfile setzt die Variable leer.

**Compose-Dateien und Port**
- `docker-compose.yml` = Standard ohne `.env`: nur Pflicht- (`POSTGRES_*`) und optionale Werte (auskommentiert), Port `8010:8000`, Ordner `db`, `media` (müssen existieren) und `config` (entsteht von selbst). Die bisherige Datei heißt `docker-compose.env.yml` (Port-Standard `8010`, ohne `user:`, mit `config`); die `no-env`-Dateien sind entfallen. Entwicklung: `COMPOSE_FILE=docker-compose.env.yml:docker-compose.dev.yml`, Schlüssel in `./config-data`.
- Port 8010 (Host): bei der IANA nicht vergeben, nur inoffiziell genutzt; 8000 ist oft belegt.

**Variablen in vier Gruppen** (`config/tests.py`: `REQUIRED`, `OPTIONAL`, `ADVANCED`, `ARCHIVED`, dazu `INTERNAL`)
- Pflicht: `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` (bleiben, Entscheidung des Maintainers). Optional: `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `USE_HTTPS`, `APP_UID`, `APP_GID`, `SECRET_KEY`. Erweitert und archiviert: siehe `docs/variables.md`.
- README: kurzer Quick start (Container Manager und Kommandozeile) und nur Pflicht/optional; alle Variablen in `docs/variables.md`; `.env.example` gehört zu `docker-compose.env.yml`. Synology-Anleitungen auf Container Manager ohne SSH umgestellt.

### Version 0.9.1: Fehler bei der Übertragung an Paperless
Keine neuen Abhängigkeiten, keine Migration.

- **Fehler aus 0.9.0:** Ein Paperless-Benutzer ohne Recht auf Aufgaben bekommt bei `/api/tasks/` HTTP 403; das Dokument kam an, die Übertragung galt aber als fehlgeschlagen (lokal war nur mit dem Paperless-Administrator geprüft worden). Jetzt sucht `web.paperless_sync.follow` bei 403 das Dokument über die Prüfsumme der Originaldatei.
- `contracts.paperless.checksums` (SHA-256 für Paperless 3.x, MD5 für 2.x) und `find_by_checksum` (Filter `checksum__iexact`, jeder Treffer über `/documents/<id>/metadata/` → `original_checksum` bestätigt). `PaperlessError.status` enthält den HTTP-Status.
- Vor dem Hochladen: Liegt die Datei schon in Paperless, wird dieses Dokument verknüpft, ohne neu hochzuladen (auch bei „Erneut versuchen“; Paperless 3.x nimmt Dubletten an).
- „Testen“ meldet ein fehlendes Recht auf Aufgaben (empfohlen: PaperlessTask anzeigen). Gegen Paperless-ngx 3.5.1 mit einem eingeschränkten Benutzer lokal geprüft.
- Backup: Eintrag `0.9.1` in `backup_upgrades.VERSIONS`, Schritt von 0.9.0 ist `no_changes`. `APP_VERSION` ist `0.9.1`.

### Version 0.9.2: Mistral mit Denkschritten, ähnliche Stammdaten, kurze Paperless-Meldung
Keine neuen Abhängigkeiten, keine Migration.

- **Fehler aus 0.8.0:** Modelle mit Denkschritten (z. B. Magistral bei Mistral) liefern über die OpenAI-Schnittstelle statt eines Textes eine Liste aus Bausteinen (`thinking`, `text`); der Chat zeigte sie roh an. `assistant.providers.message_text` übernimmt nur die Textbausteine. Bereits gespeicherte Nachrichten bleiben, wie sie sind (Entscheidung des Maintainers).
- **Ähnliche Stammdaten** (Wunsch des Maintainers): feste Regel für alle Unterhaltungen (`FIXED_RULES`): vermutliche Dubletten (Rechtsform, Zusätze, Standort, Schreibweise) nennen und erklären, wie man sie in der App zusammenführt (zusammenführen kann der Assistent nicht, weil dabei gelöscht wird). In `DOCUMENTS_RULES`: vor dem Vorschlag eines neuen Vertragspartners, einer Kategorie oder eines Verbrauchers nach ähnlichen Einträgen suchen und den vorhandenen vorschlagen. Gilt für neue Unterhaltungen.
- `search_master_data` sucht bei mehreren Wörtern jedes Wort einzeln (ab 3 Zeichen, ohne Füllwörter wie „GmbH“), beste Treffer zuerst; liest weiter nur sichtbare Objekte.
- Paperless: Meldet eine Aufgabe eine Python-Fehlerausgabe, zeigt das Dokument nur den Text nach der letzten Ausnahme (`contracts.paperless.short_error`); die volle Meldung steht im Protokoll. Anlass: Tika 4 wird von Paperless nicht unterstützt (HTTP 406 bei E-Mails und Office-Dateien), Abhilfe ist Tika 3.x in Paperless.
- Backup: Eintrag `0.9.2` in `backup_upgrades.VERSIONS`, Schritt von 0.9.1 ist `no_changes`. `APP_VERSION` ist `0.9.2`.

### Version 0.10.0: Neuigkeiten nach einem Update, Pfadprüfung beim Backup
Keine neuen Abhängigkeiten.

**Neuigkeiten (`web.whats_new`)**
- Einträge je Version in `ENTRIES` (`Entry(version, title, items)`, `Item(text, superuser_only=False)`, Texte mit `gettext_lazy`, deutsch in `locale/de`). Eine Version ohne Eintrag zeigt nichts. **Jede Version mit sichtbaren Neuerungen bekommt einen Eintrag** (kurz, für Benutzer verständlich; Punkte nur für Administratoren mit `superuser_only`).
- `UserPreferences.seen_version` (Migration `web/0010`): leer = noch nichts gesehen. Neue Benutzer bekommen beim Anlegen `APP_VERSION` (Signal `set_for_new_user`, nicht beim Import eines Backups).
- Nach dem Anmelden: Fenster (Bootstrap-Modal, `web/includes/whats_new_modal.html`) mit allen Versionen seit `seen_version`, höchstens drei, neueste zuerst (Entscheidung des Maintainers). Schließen jeder Art zählt als gesehen (`web/static/web/app.js`, POST an `/whats-new/seen/`); ohne JavaScript ein Hinweis mit Knopf „Verstanden“. Den Stand liest `UserLanguageMiddleware` mit (eine Abfrage), Context Processor `whats_new_notice`.
- `/whats-new/` (Benutzermenü „Neuigkeiten“): alle Einträge bis zur installierten Version, mit Link auf die Release-Notes.
- Versionen werden immer als Zahlen verglichen (`update_check.parse_version`), damit 0.10.0 nach 0.9.2 kommt.

**CodeQL `py/path-injection`** (Meldungen #1–#4 in `contracts/backup.py`)
- `contracts.backup.safe_path(root, name)`: `os.path.realpath` und Prüfung, dass der Pfad unter `root` liegt (auch bei symbolischen Links). Genutzt beim Entpacken der Dateien (`extract_media`) und für abgelegte Uploads (`upload_path`: Kennung genau 32 Hex-Zeichen). Die bisherigen Prüfungen (`is_safe_media_name`) bleiben; ausnutzbar war es vorher nicht (nur Superuser, Namen geprüft).

**Weiteres**
- Backup: Eintrag `0.10.0` in `backup_upgrades.VERSIONS`, Schritt von 0.9.2 ist `no_changes` (neues Feld mit Standardwert). `APP_VERSION` ist `0.10.0`.

### Version 0.10.1: CodeQL-Meldung zur Weiterleitung
Keine neuen Abhängigkeiten, keine Migration, kein Eintrag in `web.whats_new` (nichts Sichtbares).

- CodeQL `py/url-redirection` (#5, `WhatsNewSeenView`): `url_has_allowed_host_and_scheme` steht jetzt direkt als Bedingung vor `redirect(target)`, sonst Übersicht. Vorher schon geprüft, aber über eine neu zugewiesene Variable, die CodeQL nicht als Absicherung erkennt. **Weiterleitungen auf Adressen aus der Anfrage immer so schreiben.**
- Backup: Eintrag `0.10.1` in `backup_upgrades.VERSIONS`, Schritt von 0.10.0 ist `no_changes`. `APP_VERSION` ist `0.10.1`.

### Version 0.11.0: System-E-Mails, einfachere Issue-Formulare
Keine neuen Abhängigkeiten.

**System-E-Mails (`web.system_mail`)**
- Neue Standardgruppe **„Systemmail“** (`perms.GROUP_SYSTEM_MAIL`, in `PROTECTED_GROUPS`, Beschreibung, angelegt in `ensure_default_groups`). Bei Freigaben nicht angeboten (`perms.NOT_SHAREABLE_GROUPS`, wie „KI“). Mitglieder pflegen nur Administratoren (Entscheidung des Maintainers), keine Einstellung für Benutzer.
- Empfänger: aktive Mitglieder mit E-Mail-Adresse, in ihrer Sprache. Fehler beim Versand an einen Empfänger werden protokolliert, die anderen bekommen die E-Mail trotzdem.
- **Neue Version verfügbar** (`emails/system_update*`): nur an Superuser der Gruppe (Entscheidung des Maintainers), einmal je Version nach der täglichen Prüfung (`web.tasks.check_for_updates` → `notify_update`); nicht bei ausgeschalteter Prüfung und nicht über „Jetzt prüfen“. Gemerkt in `SiteSettings.update_notified_version`.
- **Neuigkeiten nach einem Update** (`emails/system_whats_new*`): Inhalt wie das Fenster (`whats_new.entries_for`, höchstens drei Versionen, `superuser_only` beachtet), an alle Mitglieder. Einmalige Aufgabe `web.announce_release` (`ensure_announce_schedule`, nach jeder Migration, 2 Minuten später); gemerkt in `SiteSettings.announced_version`. Leer (neue Installation) oder neuer als die installierte Version: nur merken, nichts senden. Versionen ohne Eintrag senden nichts.
- Beide Merker werden vor dem Versand per bedingtem `update()` gesetzt (`claim`), damit nie doppelt verschickt wird.
- Migration `web/0011`: Felder; bei bestehenden Installationen (es gibt Benutzer) alle Superuser und Mitglieder von „Administratoren“ in die Gruppe, `announced_version = "0.10.1"`. Neue Installation: der erste Benutzer, wenn er Superuser ist, kommt in die Gruppe (Signal `add_first_admin`, Einrichtungsseite und `createsuperuser`); spätere Benutzer nicht (Entscheidung des Maintainers).
- Weitere System-E-Mails später: Vorlage `emails/system_<name>*`, Versand über `system_mail.send_each`.

**Issue-Formulare**
- `feature_request.yml` und `bug_report.yml` haben nur noch ein Pflichtfeld (Wunsch des Maintainers); Titel-Präfix `[Feature]: `/`[Bug]: ` und Labels bleiben. Ein Test prüft das (ohne YAML-Bibliothek).

**Weiteres**
- Backup: Schritt `upgrade_0_10_1` (Gruppe „Systemmail“ vor den Benutzern einfügen, Superuser und Administratoren als Mitglieder, `announced_version = "0.11.0"`, damit ein Import keine E-Mail auslöst); Eintrag `0.11.0` in `backup_upgrades.VERSIONS`. `APP_VERSION` ist `0.11.0`.

### Version 0.12.0: Mehrfachfilter, Reverse-Proxy-Anleitung, Sicherheitskorrekturen
Keine neuen Abhängigkeiten, keine Migration. Anlass: Issue #19 (erstes Issue eines Nutzers), aufgeteilt in #20–#22; umgesetzt ist #20.

**Mehrere Werte je Filter in der Vertragsliste (#20)**
- Hauptkategorie, Kategorie, Verbraucher, Zahlungsmethode und Vertragspartner nehmen mehrere Werte (`?consumer=1&consumer=3`, `web.views._selected_ids`); innerhalb eines Filters ODER, zwischen den Filtern UND. Links mit einem Wert gelten weiter. Der Status bleibt eine Einzelauswahl (Entscheidung des Maintainers, Sonderwerte „alle außer archivierten“ und „alle“).
- Oberfläche: Klappfeld mit Kästchen (`web/includes/multi_filter.html`, `<details>`, Angaben aus `_multi_filter`), funktioniert ohne JavaScript; `app.js` passt nur die Beschriftung an, schließt bei Klick daneben oder Esc und richtet das Menü rechtsbündig aus, wenn es sonst aus dem Bild ragt. Angeboten werden weiter nur Werte aus sichtbaren Verträgen.

**Reverse Proxy**
- `docs/configuration.md#reverse-proxy`: Ziel (`<host>:8010` bzw. `priscoma-app:8000` im selben Docker-Netz), Header (`Host` mit Port, `X-Forwarded-Proto`), `USE_HTTPS`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, 21 MB, Beispiele für Nginx, Caddy, Traefik und Nginx Proxy Manager, typische Fehler. Nginx und Caddy lokal geprüft (Anmeldung über HTTPS, Upload-Grenze). Bei Nginx `proxy_set_header Host $http_host` (mit Port), sonst schlägt die CSRF-Prüfung bei einem Port außer 443 fehl.

**Sicherheitskorrekturen (Docker Scout „Fixable“)**
- CVE-2026-135901 (shadow/passwd) und CVE-2026-124851 (libzstd): Korrekturen in Debian `stable-security`. Der Workflow baut mit `pull: true` und dem Build-Argument `APT_REFRESH` (Run-ID), das der `RUN`-Schritt mit `apt-get upgrade` nutzt; sonst nimmt `cache-from: type=gha` die alte Schicht ohne Korrekturen.
- **Vor jedem Release das gebaute Image in Docker Scout mit dem Filter „Fixable“ prüfen** und die Paketversionen im Image kontrollieren (`dpkg -l`).

**Weiteres**
- Backup: Eintrag `0.12.0` in `backup_upgrades.VERSIONS`, Schritt von 0.11.0 ist `no_changes`. `APP_VERSION` ist `0.12.0`.

### Version 0.13.0: Freigaben für mehrere Einträge, Kündigungsfrist und Erinnerungen
Keine neuen Abhängigkeiten. Umgesetzt: #21 und #22 (aus #19).

**Freigaben für mehrere Einträge (#21, `web.bulk_sharing`)**
- Kästchen in den Listen von Verträgen, Vertragspartnern, Kategorien, Verbrauchern und Zahlungsmethoden, nur bei Einträgen mit `perms.can_share`; Knopf „Auswahl freigeben“ (`web/includes/bulk_toolbar.html`, Formular `bulk-form`, Kästchen über das `form`-Attribut). Ohne JavaScript nutzbar; `app.js` ergänzt „alle auswählen“ und die Anzahl. Suche oder Filter heben die Auswahl auf.
- Seite je Typ (`/contracts/sharing/`, `/providers/sharing/`, `/categories/sharing/`, `/consumers/sharing/`, `/payment-methods/sharing/`, URL-Namen `<typ>_bulk_sharing`): je Benutzer und Gruppe **unverändert** (Vorgabe), kein Zugriff, Leser, Bearbeiter; optional neuer Eigentümer (Entscheidung des Maintainers). Nur Gewähltes wird geändert (`perms.change_roles`), alles in einer Transaktion, Recht je Eintrag erneut geprüft. Erst der Eigentümerwechsel (bisheriger wird Bearbeiter), dann die Rollen, damit eine ausdrückliche Wahl für den bisherigen Eigentümer gilt. Unsichtbare Einträge werden ignoriert, sichtbare ohne Recht genannt und übersprungen.
- `perms.owner_name_conflict`: Namen von Stammdaten sind pro Eigentümer eindeutig (Kategorien pro Hauptkategorie). Bei Konflikt behält der Eintrag seinen Eigentümer (Meldung). **Fehler behoben:** Die einzelne Freigabe-Seite lieferte in diesem Fall Fehler 500 (`IntegrityError`); jetzt Formularfehler (`SharingForm.clean_owner`).

**Kündigungsfrist und Verlängerung (#22, Migration `contracts/0019`)**
- `Contract.notice_value`/`notice_unit` (Tage, Wochen, Monate) und `renewal_value`/`renewal_unit` (wie die Laufzeit), jeweils paarweise. `contracts.terms` berechnet (nie gespeichert): Periode = Beginn + Dauer − 1 Tag (ab 01.07. für 2 Jahre bis 30.06.), danach Verlängerungen ab dem Beginn der Periode; „kündigen bis“ = Ende − Kündigungsfrist; Monate nach Kalender (fehlender Tag = Monatsende), ohne neue Abhängigkeit. Vertragsseite: „Laufzeit bis“, „Kündigen bis“. KI-Werkzeug `get_contract` liefert die Werte lesend mit.

**Erinnerungen (#22)**
- `Reminder.basis`: `date` (festes Datum) oder `notice` („kündigen bis“ der laufenden Periode). Gemeinsamer Ablauf (Entscheidung des Maintainers): erste E-Mail `lead_days` vorher (jetzt bis 180, vorher 60), dann alle `interval_days`, höchstens `max_count` (leer = bis zum Datum); keine E-Mail nach dem Datum (`Reminder.send_dates`).
- Festes Datum: nach dem Datum erledigt wie bisher. Kündigungsfrist: bleibt aktiv und gilt nach einer Verlängerung für die nächste Periode; wartet, solange der Vertrag nicht aktiv ist (Status „waiting“); erledigt, wenn es kein Kündigungsdatum mehr gibt.
- Bestehende Erinnerungen: Standardwerte (festes Datum, alle 1 Tag, ohne Höchstzahl) = Verhalten bis 0.12.0. Fehlen Art oder Abstand im Formular, gelten dieselben Werte.
- Formular mit Vorschau der Versandtage (HTMX, `contract_reminder_preview`, Bearbeitungsrecht, speichert nichts). Mit Kündigungsfrist am Vertrag schlägt eine neue Erinnerung „Kündigungsfrist, 30 Tage vorher, alle 7 Tage, 3-mal“ vor. E-Mail nennt „kündigen bis“ und „Laufzeit bis“ (`emails/_reminder_intro.txt`, `_reminder_footer.txt`).

**Weiteres**
- Reverse-Proxy-Anleitung: Fehlerzeile „Port an eine IP gebunden, Proxy zeigt auf `localhost`“ (Zusage aus #19); Inhaltsverzeichnis von `docs/configuration.md` um „Payment methods“ und „Reverse proxy“ ergänzt.
- Backup: Eintrag `0.13.0` in `backup_upgrades.VERSIONS`, Schritt von 0.12.0 ist `no_changes` (neue Felder mit Standardwerten). `APP_VERSION` ist `0.13.0`.

### Version 0.14.0: neuer Name Priscoma
Keine neuen Abhängigkeiten, keine Migration. Anlass: gleichnamige App „Contracts Manager“ eines anderen Anbieters (Entscheidung des Maintainers, um sicherzugehen).

- Name **Priscoma**, Unterzeile **Private Insurance, Subscription & Contract Management** (seit 0.14.1, vorher ohne „Subscription“) mit hervorgehobenem Akronym (**Pr**ivate **I**nsurance, **S**ubscription & **Co**ntract **Ma**nagement): README, `docs/docker-hub.md`, Anmeldeseiten (`web/includes/auth_brand.html`, `.app-brand-tagline`). Schreibweise im Text „Priscoma“, nicht übersetzt.
- Alle sichtbaren Texte, E-Mails (Betreff-Präfix `[Priscoma]`), System-Prompt des Assistenten, Doku und Übersetzungen nutzen den neuen Namen. Das Paperless-Tag-Präfix `CM-` bleibt (vorhandene Tags).
- Technische Namen (Entscheidung des Maintainers: alle ändern): Repository `BrainX9/priscoma` (GitHub leitet alte Links weiter), Image `brainx9/priscoma` und `ghcr.io/brainx9/priscoma`, Container `priscoma-db`/`-app`/`-worker`, Beispielordner `/volume1/docker/priscoma`, `PRISCOMA_IMAGE` im Image, Update-Prüfung `api.github.com/repos/BrainX9/priscoma/…`, Backup-Datei `priscoma-backup-….zip`.
- **Übergangszeit:** Der Workflow veröffentlicht jede Version zusätzlich unter `brainx9/contracts-manager` und `ghcr.io/brainx9/contracts-manager`, damit alte Compose-Dateien Updates bekommen. Ende in den Release-Notes ankündigen und dann `*_IMAGE_OLD` aus dem Workflow entfernen.
- Backups: Manifest `"app": "priscoma"`; `contracts.backup.BACKUP_APP_NAMES` akzeptiert auch `contracts-manager`.
- Umstieg bestehender Installationen: `docs/operations.md#moving-to-the-new-name-0140`, deutsch in `docs/installation-synology-de.md`.
- Backup: Eintrag `0.14.0` in `backup_upgrades.VERSIONS`, Schritt von 0.13.0 ist `no_changes`. `APP_VERSION` ist `0.14.0`.

### Version 0.14.1: Unterzeile mit „Subscription“
Keine neuen Abhängigkeiten, keine Migration. Kurzer Eintrag in `web.whats_new` (ein Test verlangt einen Eintrag je Version); der Eintrag 0.14.0 nennt ebenfalls die neue Unterzeile.

- Unterzeile **Private Insurance, Subscription & Contract Management**, Akronym **Pr**ivate **I**nsurance, **S**ubscription & **Co**ntract **Ma**nagement (Wunsch des Maintainers): Anmeldeseiten, README, `docs/docker-hub.md`, Doku, Wiki, GitHub-Beschreibung, Social Preview.
- Backup: Eintrag `0.14.1` in `backup_upgrades.VERSIONS`, Schritt von 0.14.0 ist `no_changes`. `APP_VERSION` ist `0.14.1`.

### Version 0.15.0: mehrere KI-Profile und Markdown im Assistenten
- `web.AIConfiguration` speichert zusätzliche Anbieterprofile. Schlüssel werden nie angezeigt oder exportiert; `contracts.backup` erhält passende installierte Schlüssel beim Import nach Profilname. Die frühere Einzelkonfiguration bleibt unter `SiteSettings` als Standard verfügbar.
- `assistant.Conversation.ai_configuration` speichert das fürs nächste Chat-Turn ausgewählte Profil; `NULL` nutzt weiterhin die frühere Einzelkonfiguration. Provider-Konfiguration wird im Worker über `assistant.config.conversation_config` geladen.
- Markdown-Ausgabe verwendet den bestehenden sicheren Renderer `web.markdown` (HTML aus Eingaben bleibt deaktiviert); Notiztext wird unverändert als Markdown gespeichert.
- ChatGPT-Kontoanmeldung ist nicht integriert: OpenAI dokumentiert „Sign in with ChatGPT“ für Codex, aber keine OAuth-Integration für beliebige Drittanbieter-Apps; die ChatGPT-Plan-Nutzung ist an Codex gebunden.
- Backup: Eintrag `0.15.0` in `backup_upgrades.VERSIONS`; `APP_VERSION` ist `0.15.0`.

### Spätere Phasen (noch nicht umsetzen, nur Schnittstellen nicht verbauen)
- REST-API mit `django-ninja` (automatische OpenAPI/Swagger-Doku)
- MCP-Server auf Basis derselben Modelle
- E-Mail-Client (IMAP, über den vorhandenen Worker `django-q2`)
- RAG über Vertragsdokumente mit pgvector
- KI-Funktionen (z. B. Zusammenfassungen, Kündigungsfristen erkennen)

## Qualität
- Jede Phase endet mit lauffähigem `docker compose up` und einer kurzen Anleitung, wie das Ergebnis geprüft wird.
- Schreibe für die Kernlogik (aktueller Betrag, Summenbildung) einfache Tests mit `pytest-django` oder dem Django-Testrunner.
- Wenn Anforderungen unklar sind, frage nach, statt zu raten.

## Git
- Das Repository ist initialisiert (Branch `main`), Remote `origin` ist `https://github.com/BrainX9/priscoma.git` (GitHub).
- Arbeite pro Phase auf einem eigenen Branch (`phase-1`, `phase-2`, ...).
- Committe nur nach Freigabe des Maintainers, in kleinen Schritten, Commit-Messages auf Deutsch im Format "Phase 1: ...".
- Committe niemals `.env`, Datenbankdateien oder Secrets. Prüfe vor jedem Commit `git status`.
- Kein `git push --force` und kein `git reset --hard` ohne Rückfrage.
- Pushe nur auf ausdrückliche Anweisung des Maintainers.
