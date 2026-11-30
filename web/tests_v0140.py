"""
Tests für Version 0.14.0: neuer Name Priscoma (vorher Contracts Manager).
Backups mit dem alten Namen bleiben lesbar.
"""

import io
import json
import zipfile

from django.conf import settings
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from contracts import backup
from contracts.backup_upgrades import VERSIONS
from web import update_check, whats_new


def rewrite_manifest(data, **changes):
    """Kopie eines Backups mit geänderten Angaben in manifest.json."""
    source = zipfile.ZipFile(io.BytesIO(data))
    target_buffer = io.BytesIO()
    with zipfile.ZipFile(target_buffer, "w") as target:
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == backup.MANIFEST_NAME:
                manifest = json.loads(content)
                manifest.update(changes)
                content = json.dumps(manifest).encode()
            target.writestr(item, content)
    return target_buffer.getvalue()


class BackupNameTest(TestCase):
    def setUp(self):
        User.objects.create_superuser("admin", password="x")
        buffer = io.BytesIO()
        backup.write_backup(buffer)
        self.data = buffer.getvalue()

    def test_new_backups_use_the_new_name(self):
        manifest = json.loads(zipfile.ZipFile(io.BytesIO(self.data)).read(backup.MANIFEST_NAME))
        self.assertEqual(manifest["app"], "priscoma")
        self.assertTrue(backup.default_filename().startswith("priscoma-backup-"))

    def test_backups_with_the_old_name_can_be_read(self):
        info = backup.inspect_backup(io.BytesIO(rewrite_manifest(self.data, app="contracts-manager")))
        self.assertEqual(info.app_version, settings.APP_VERSION)

    def test_other_apps_are_rejected(self):
        with self.assertRaises(backup.BackupError):
            backup.inspect_backup(io.BytesIO(rewrite_manifest(self.data, app="something-else")))


class NameTest(TestCase):
    def test_version_is_listed_for_backups(self):
        self.assertIn(settings.APP_VERSION, [version.version for version in VERSIONS])

    def test_update_check_uses_the_new_repository(self):
        self.assertEqual(update_check.REPOSITORY, "BrainX9/priscoma")

    def test_whats_new_explains_the_new_name(self):
        entry = next(entry for entry in whats_new.ENTRIES if entry.version == "0.14.0")
        self.assertIn("Priscoma", str(entry.title))
        self.assertTrue(any(item.superuser_only for item in entry.items))

    def test_login_page_shows_name_and_acronym(self):
        User.objects.create_superuser("admin", password="x")
        page = self.client.get(reverse("login"))
        self.assertContains(page, "Priscoma")
        self.assertContains(page, "<b>Pr</b>ivate <b>I</b>nsurance, <b>S</b>ubscription &amp; <b>Co</b>ntract <b>Ma</b>nagement", html=False)
        self.assertNotContains(page, "Contracts Manager")
