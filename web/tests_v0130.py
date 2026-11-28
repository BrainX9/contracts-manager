"""
Tests für Version 0.13.0: Freigaben für mehrere Einträge (#21), Prüfung
auf doppelte Namen beim Eigentümerwechsel, Kündigungsfrist, Verlängerung
und Erinnerungen danach (#22).
"""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from contracts import permissions as perms
from contracts import terms
from contracts.models import (
    Category,
    Consumer,
    Contract,
    CostEntry,
    PaymentMethod,
    Provider,
    Reminder,
)
from contracts.reminders import send_due_reminders


def make_contract(owner, name, provider=None):
    provider = provider or Provider.objects.get_or_create(owner=owner, name=f"Partner {owner.username}")[0]
    category = Category.objects.get_or_create(owner=owner, name="Sonstiges")[0]
    contract = Contract.objects.create(
        owner=owner, name=name, provider=provider, category=category, start_date=timezone.localdate(),
    )
    CostEntry.objects.create(contract=contract, amount=Decimal("10.00"), valid_from=timezone.localdate())
    return contract


class BulkSharingTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna")
        self.bert = User.objects.create_user("bert")
        self.carl = User.objects.create_user("carl")
        self.family = Group.objects.create(name="Familie")
        self.strom = make_contract(self.anna, "Strom")
        self.gas = make_contract(self.anna, "Gas")
        self.fremd = make_contract(self.bert, "Fremd")
        self.url = reverse("contract_bulk_sharing")
        self.client.force_login(self.anna)

    def post(self, ids, **choices):
        data = {"ids": ids, "owner": choices.pop("owner", "")}
        data.update(choices)
        return self.client.post(self.url, data)

    def test_get_shows_selection_and_choices(self):
        response = self.client.get(self.url, {"ids": [self.strom.pk, self.gas.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["objects"], [self.gas, self.strom])
        self.assertContains(response, f'name="user_{self.carl.pk}" value="keep"')
        self.assertContains(response, f'name="group_{self.family.pk}"')
        self.assertNotContains(response, perms.GROUP_AI)
        self.assertNotContains(response, perms.GROUP_SYSTEM_MAIL)

    def test_only_chosen_roles_change(self):
        perms.grant_role(self.strom, self.bert, perms.READER)
        response = self.post([self.strom.pk, self.gas.pk], **{
            f"user_{self.carl.pk}": perms.EDITOR, f"group_{self.family.pk}": perms.READER,
            f"user_{self.bert.pk}": "keep",
        })
        self.assertRedirects(response, reverse("contract_list"))
        for contract in (self.strom, self.gas):
            roles = perms.get_roles(contract)
            self.assertIn(self.carl, roles[perms.EDITOR]["users"])
            self.assertIn(self.family, roles[perms.READER]["groups"])
        # Bestehende Freigabe bleibt unverändert
        self.assertIn(self.bert, perms.get_roles(self.strom)[perms.READER]["users"])
        self.assertNotIn(self.bert, perms.get_roles(self.gas)[perms.READER]["users"])

    def test_no_access_removes_role(self):
        perms.grant_role(self.strom, self.bert, perms.EDITOR)
        self.post([self.strom.pk], **{f"user_{self.bert.pk}": "none"})
        self.assertFalse(perms.can_view(self.bert, self.strom))

    def test_nothing_chosen_is_an_error(self):
        response = self.post([self.strom.pk])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "mindestens eine Änderung")

    def test_entries_without_share_right_are_skipped(self):
        # anna sieht "Fremd" als Bearbeiterin, darf es aber nicht freigeben
        perms.grant_role(self.fremd, self.anna, perms.EDITOR)
        response = self.client.get(self.url, {"ids": [self.strom.pk, self.fremd.pk]})
        self.assertEqual(response.context["objects"], [self.strom])
        self.assertEqual(response.context["skipped"], [self.fremd])
        self.post([self.strom.pk, self.fremd.pk], **{f"user_{self.carl.pk}": perms.READER})
        self.assertTrue(perms.can_view(self.carl, self.strom))
        self.assertFalse(perms.can_view(self.carl, self.fremd))

    def test_invisible_entries_are_ignored_silently(self):
        response = self.client.get(self.url, {"ids": [self.strom.pk, self.fremd.pk]})
        self.assertEqual(response.context["skipped"], [])
        self.assertNotContains(response, "Fremd")

    def test_nothing_shareable_redirects(self):
        response = self.client.get(self.url, {"ids": [self.fremd.pk, "abc"]})
        self.assertRedirects(response, reverse("contract_list"))
        response = self.post([self.fremd.pk], **{f"user_{self.carl.pk}": perms.READER})
        self.assertRedirects(response, reverse("contract_list"))
        self.assertFalse(perms.can_view(self.carl, self.fremd))

    def test_owner_change_previous_owner_becomes_editor(self):
        self.post([self.strom.pk, self.gas.pk], owner=self.bert.pk)
        for contract in (self.strom, self.gas):
            contract.refresh_from_db()
            self.assertEqual(contract.owner, self.bert)
            self.assertIn(self.anna, perms.get_roles(contract)[perms.EDITOR]["users"])

    def test_owner_change_with_explicit_role_for_previous_owner(self):
        self.post([self.strom.pk], owner=self.bert.pk, **{f"user_{self.anna.pk}": perms.READER})
        self.assertIn(self.anna, perms.get_roles(self.strom)[perms.READER]["users"])

    def test_role_for_owner_is_ignored(self):
        self.post([self.strom.pk], **{f"user_{self.anna.pk}": "none"})
        self.assertTrue(perms.can_share(self.anna, self.strom))
        self.assertEqual(perms.get_roles(self.strom)[perms.READER]["users"], set())

    def test_superuser_may_share_everything(self):
        admin = User.objects.create_superuser("admin")
        self.client.force_login(admin)
        self.post([self.strom.pk, self.fremd.pk], **{f"user_{self.carl.pk}": perms.READER})
        self.assertTrue(perms.can_view(self.carl, self.strom))
        self.assertTrue(perms.can_view(self.carl, self.fremd))


class BulkMasterDataTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna")
        self.bert = User.objects.create_user("bert")
        self.client.force_login(self.anna)

    def test_all_kinds(self):
        objects = {
            "provider": Provider.objects.create(owner=self.anna, name="P"),
            "category": Category.objects.create(owner=self.anna, name="C"),
            "consumer": Consumer.objects.create(owner=self.anna, name="V"),
            "payment_method": PaymentMethod.objects.create(owner=self.anna, name="Z"),
        }
        for kind, obj in objects.items():
            with self.subTest(kind=kind):
                url = reverse(f"{kind}_bulk_sharing")
                self.client.post(url, {"ids": [obj.pk], f"user_{self.bert.pk}": perms.READER})
                self.assertTrue(perms.can_view(self.bert, obj))

    def test_owner_name_conflict_keeps_owner(self):
        mine = Provider.objects.create(owner=self.anna, name="Telekom")
        other = Provider.objects.create(owner=self.anna, name="Stadtwerke")
        Provider.objects.create(owner=self.bert, name="Telekom")
        response = self.client.post(
            reverse("provider_bulk_sharing"), {"ids": [mine.pk, other.pk], "owner": self.bert.pk}, follow=True,
        )
        mine.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(mine.owner, self.anna)
        self.assertEqual(other.owner, self.bert)
        self.assertContains(response, "Telekom")

    def test_category_conflict_only_with_same_parent(self):
        parent = Category.objects.create(owner=self.anna, name="Versicherung")
        child = Category.objects.create(owner=self.anna, name="KFZ", parent=parent)
        Category.objects.create(owner=self.bert, name="KFZ")
        self.assertFalse(perms.owner_name_conflict(child, self.bert))
        top = Category.objects.create(owner=self.anna, name="KFZ")
        self.assertTrue(perms.owner_name_conflict(top, self.bert))


class SingleSharingConflictTest(TestCase):
    def test_conflict_is_a_form_error(self):
        anna = User.objects.create_user("anna")
        bert = User.objects.create_user("bert")
        provider = Provider.objects.create(owner=anna, name="Telekom")
        Provider.objects.create(owner=bert, name="Telekom")
        self.client.force_login(anna)
        response = self.client.post(reverse("provider_sharing", args=[provider.pk]), {"owner": bert.pk})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["owner"])
        provider.refresh_from_db()
        self.assertEqual(provider.owner, anna)


class ListSelectionTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna")
        self.bert = User.objects.create_user("bert")
        self.mine = make_contract(self.anna, "Strom")
        self.shared = make_contract(self.bert, "Fremd")
        perms.grant_role(self.shared, self.anna, perms.READER)
        self.client.force_login(self.anna)

    def test_checkbox_only_for_shareable_rows(self):
        response = self.client.get(reverse("contract_list"))
        content = response.content.decode()
        self.assertIn(f'name="ids" value="{self.mine.pk}" form="bulk-form"', content)
        self.assertNotIn(f'name="ids" value="{self.shared.pk}"', content)
        self.assertIn(f'action="{reverse("contract_bulk_sharing")}"', content)

    def test_no_column_without_shareable_rows(self):
        self.client.force_login(User.objects.create_user("carl"))
        perms.grant_role(self.shared, User.objects.get(username="carl"), perms.READER)
        response = self.client.get(reverse("contract_list"))
        self.assertNotContains(response, "bulk-form")

    def test_master_data_lists(self):
        Provider.objects.create(owner=self.anna, name="Eigener")
        for kind in ("provider", "category", "consumer", "payment_method"):
            with self.subTest(kind=kind):
                if kind == "consumer":
                    Consumer.objects.create(owner=self.anna, name="Ich")
                if kind == "payment_method":
                    PaymentMethod.objects.create(owner=self.anna, name="Bar")
                response = self.client.get(reverse(f"{kind}_list"))
                self.assertContains(response, 'form="bulk-form"')
                self.assertContains(response, f'action="{reverse(f"{kind}_bulk_sharing")}"')


# --- #22: Kündigungsfrist, Verlängerung, Erinnerungen ------------------------



def term_contract(**values):
    data = {"start_date": date(2025, 7, 1), "term_value": 24, "term_unit": "months", "notice_value": 1,
            "notice_unit": "months", "renewal_value": 12, "renewal_unit": "months"}
    data.update(values)
    return SimpleNamespace(**data)


class TermCalculationTest(TestCase):
    def test_add_months_clamps_to_month_end(self):
        self.assertEqual(terms.add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(terms.add_months(date(2025, 1, 31), 1), date(2025, 2, 28))
        self.assertEqual(terms.add_months(date(2025, 11, 30), 3), date(2026, 2, 28))
        self.assertEqual(terms.add_months(date(2025, 3, 31), -1), date(2025, 2, 28))

    def test_first_term(self):
        term = terms.current_term(term_contract(), date(2026, 11, 28))
        self.assertEqual(term.end, date(2027, 6, 30))
        self.assertEqual(term.notice_by, date(2027, 5, 30))
        self.assertEqual(term.renewals, 0)

    def test_renewals(self):
        contract = term_contract()
        self.assertEqual(terms.current_term(contract, date(2027, 5, 30)).renewals, 0)
        term = terms.current_term(contract, date(2027, 5, 31))
        self.assertEqual((term.start, term.end, term.notice_by), (date(2027, 7, 1), date(2028, 6, 30),
                                                                  date(2028, 5, 30)))
        self.assertEqual(terms.current_term(contract, date(2031, 1, 1)).end, date(2031, 6, 30))

    def test_no_renewal_after_deadline(self):
        contract = term_contract(renewal_value=None, renewal_unit=None)
        self.assertIsNone(terms.current_term(contract, date(2027, 6, 1)))
        self.assertEqual(terms.term_end(contract, date(2030, 1, 1)), date(2027, 6, 30))

    def test_missing_values(self):
        for field in ("start_date", "term_value", "notice_value"):
            with self.subTest(field=field):
                self.assertIsNone(terms.current_term(term_contract(**{field: None}), date(2026, 1, 1)))
        self.assertIsNone(terms.term_end(term_contract(term_value=None), date(2026, 1, 1)))

    def test_units(self):
        contract = term_contract(term_value=2, term_unit="years", notice_value=6, notice_unit="weeks",
                                 renewal_value=1, renewal_unit="quarters")
        term = terms.current_term(contract, date(2025, 7, 1))
        self.assertEqual(term.end, date(2027, 6, 30))
        self.assertEqual(term.notice_by, date(2027, 5, 19))
        self.assertEqual(terms.current_term(contract, date(2027, 5, 20)).end, date(2027, 9, 30))

    def test_zero_notice_period(self):
        term = terms.current_term(term_contract(notice_value=0, notice_unit="days"), date(2027, 6, 30))
        self.assertEqual(term.notice_by, date(2027, 6, 30))


class ContractNoticeFieldsTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna")
        self.contract = make_contract(self.anna, "Handy")

    def test_pairs_must_be_complete(self):
        self.contract.notice_value = 3
        with self.assertRaises(ValidationError) as error:
            self.contract.clean()
        self.assertIn("notice_value", error.exception.message_dict)
        self.contract.notice_unit = "months"
        self.contract.renewal_unit = "years"
        with self.assertRaises(ValidationError) as error:
            self.contract.clean()
        self.assertIn("renewal_value", error.exception.message_dict)

    def test_form_and_detail_page(self):
        self.client.force_login(self.anna)
        form = self.client.get(reverse("contract_edit", args=[self.contract.pk]))
        for name in ("notice_value", "notice_unit", "renewal_value", "renewal_unit"):
            self.assertContains(form, f'name="{name}"')
        Contract.objects.filter(pk=self.contract.pk).update(
            start_date=date(2025, 7, 1), term_value=24, term_unit="months", notice_value=1, notice_unit="months",
            renewal_value=12, renewal_unit="months",
        )
        with patch("django.utils.timezone.localdate", return_value=date(2026, 11, 28)):
            page = self.client.get(reverse("contract_detail", args=[self.contract.pk]))
        self.assertContains(page, "Kündigen bis")
        self.assertContains(page, "30.05.2027")
        self.assertContains(page, "30.06.2027")


class ReminderScheduleTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna", "anna@example.com")
        self.contract = make_contract(self.anna, "Strom")
        Contract.objects.filter(pk=self.contract.pk).update(
            start_date=date(2025, 7, 1), term_value=24, term_unit="months", notice_value=1, notice_unit="months",
            renewal_value=12, renewal_unit="months",
        )
        self.contract.refresh_from_db()

    def reminder(self, **values):
        data = {"contract": self.contract, "enabled": True, "lead_days": 29, "interval_days": 7, "max_count": 3,
                "basis": Reminder.Basis.NOTICE}
        data.update(values)
        reminder = Reminder.objects.create(**data)
        reminder.recipients.add(self.anna)
        return reminder

    def test_example_from_issue(self):
        reminder = self.reminder(remind_on=date(2027, 6, 30), basis=Reminder.Basis.DATE)
        self.assertEqual(reminder.send_dates(date(2027, 1, 1)), [date(2027, 6, 1), date(2027, 6, 8),
                                                                  date(2027, 6, 15)])

    def test_old_behaviour_is_kept(self):
        # Wie bis 0.12.0: täglich ab dem Vorlauf bis einschließlich Datum
        reminder = self.reminder(basis=Reminder.Basis.DATE, remind_on=date(2027, 1, 10), lead_days=3,
                                 interval_days=1, max_count=None)
        self.assertEqual(reminder.send_dates(), [date(2027, 1, 7) + timedelta(days=n) for n in range(4)])

    def test_last_email_not_after_date(self):
        reminder = self.reminder(basis=Reminder.Basis.DATE, remind_on=date(2027, 1, 10), lead_days=10,
                                 interval_days=4, max_count=None)
        self.assertEqual(reminder.send_dates(), [date(2026, 12, 31), date(2027, 1, 4), date(2027, 1, 8)])

    def test_notice_basis_uses_cancel_by_date(self):
        reminder = self.reminder()
        self.assertEqual(reminder.target_date(date(2026, 11, 28)), date(2027, 5, 30))
        self.assertEqual(reminder.send_dates(date(2026, 11, 28)), [date(2027, 5, 1), date(2027, 5, 8),
                                                                    date(2027, 5, 15)])

    def test_notice_basis_waits_when_contract_not_active(self):
        reminder = self.reminder()
        for status in (Contract.Status.NOTICE_SENT, Contract.Status.CANCELLED):
            with self.subTest(status=status):
                Contract.objects.filter(pk=self.contract.pk).update(status=status)
                reminder.contract.refresh_from_db()
                self.assertIsNone(reminder.target_date(date(2026, 11, 28)))
                self.assertEqual(reminder.send_dates(date(2026, 11, 28)), [])

    def test_sending_continues_after_renewal(self):
        self.reminder(lead_days=0, interval_days=1, max_count=1)
        result = send_due_reminders(today=date(2027, 5, 30))
        self.assertEqual(result.sent, 1)
        self.assertIn("30.05.2027", mail.outbox[-1].subject)
        self.assertIn("Kündigen bis", mail.outbox[-1].body)
        reminder = Reminder.objects.get(contract=self.contract)
        self.assertTrue(reminder.enabled)
        # Nächste Periode: kündigen bis 30.05.2028
        self.assertEqual(reminder.target_date(date(2027, 5, 31)), date(2028, 5, 30))
        self.assertEqual(send_due_reminders(today=date(2028, 5, 30)).sent, 1)

    def test_notice_reminder_completes_without_renewal(self):
        Contract.objects.filter(pk=self.contract.pk).update(renewal_value=None, renewal_unit=None)
        self.reminder(lead_days=0, max_count=1)
        send_due_reminders(today=date(2027, 5, 30))
        send_due_reminders(today=date(2027, 5, 31))
        reminder = Reminder.objects.get(contract=self.contract)
        self.assertFalse(reminder.enabled)
        self.assertEqual(reminder.completed_on, date(2027, 5, 31))

    def test_cancelled_contract_keeps_reminder_waiting(self):
        self.reminder(lead_days=0, max_count=1)
        Contract.objects.filter(pk=self.contract.pk).update(status=Contract.Status.CANCELLED)
        result = send_due_reminders(today=date(2027, 5, 30))
        self.assertEqual(result.sent, 0)
        self.assertTrue(Reminder.objects.get(contract=self.contract).enabled)

    def test_email_text_for_last_notice_email(self):
        self.reminder(lead_days=7, interval_days=7, max_count=2)
        send_due_reminders(today=date(2027, 5, 23))
        self.assertIn("weitere E-Mails", mail.outbox[-1].body)
        send_due_reminders(today=date(2027, 5, 30))
        self.assertIn("letzte E-Mail für diese Kündigungsfrist", mail.outbox[-1].body)

    def test_clean_for_notice_basis(self):
        reminder = Reminder(contract=self.contract, enabled=True, basis=Reminder.Basis.NOTICE)
        reminder.clean()
        Contract.objects.filter(pk=self.contract.pk).update(notice_value=None, notice_unit=None)
        reminder.contract.refresh_from_db()
        with self.assertRaises(ValidationError) as error:
            reminder.clean()
        self.assertIn("basis", error.exception.message_dict)


class ReminderFormTest(TestCase):
    def setUp(self):
        self.anna = User.objects.create_user("anna", "anna@example.com")
        self.contract = make_contract(self.anna, "Strom")
        self.url = reverse("contract_reminder", args=[self.contract.pk])
        self.client.force_login(self.anna)

    def test_defaults_with_notice_period(self):
        Contract.objects.filter(pk=self.contract.pk).update(
            start_date=timezone.localdate(), term_value=24, term_unit="months", notice_value=1,
            notice_unit="months",
        )
        form = self.client.get(self.url).context["form"]
        self.assertEqual(form.initial["basis"], Reminder.Basis.NOTICE)
        self.assertEqual((form.initial["lead_days"], form.initial["interval_days"], form.initial["max_count"]),
                         (30, 7, 3))

    def test_save_notice_reminder(self):
        Contract.objects.filter(pk=self.contract.pk).update(
            start_date=timezone.localdate(), term_value=24, term_unit="months", notice_value=1,
            notice_unit="months",
        )
        response = self.client.post(self.url, {
            "enabled": "on", "basis": "notice", "lead_days": "30", "interval_days": "7", "max_count": "3",
            "reason": "cancellation", "recipients": [self.anna.pk], "note": "",
        })
        self.assertRedirects(response, reverse("contract_detail", args=[self.contract.pk]))
        reminder = Reminder.objects.get(contract=self.contract)
        self.assertEqual((reminder.basis, reminder.interval_days, reminder.max_count), ("notice", 7, 3))
        page = self.client.get(reverse("contract_detail", args=[self.contract.pk]))
        self.assertContains(page, "Kündigungsfrist des Vertrags")
        self.assertContains(page, "höchstens 3 E-Mails")

    def test_notice_without_contract_data_is_an_error(self):
        response = self.client.post(self.url, {
            "enabled": "on", "basis": "notice", "lead_days": "30", "interval_days": "7",
            "reason": "cancellation", "recipients": [self.anna.pk], "note": "",
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors["basis"])

    def test_preview(self):
        target = timezone.localdate() + timedelta(days=40)
        response = self.client.post(reverse("contract_reminder_preview", args=[self.contract.pk]), {
            "basis": "date", "remind_on": target.isoformat(), "lead_days": "20", "interval_days": "10",
            "max_count": "", "recipients": [], "reason": "other",
        }, headers={"HX-Request": "true"})
        expected = [target - timedelta(days=20), target - timedelta(days=10), target]
        self.assertEqual(response.context["preview_dates"], expected)
        self.assertEqual(Reminder.objects.count(), 0)

    def test_owner_preselected_on_rendered_page(self):
        html = self.client.get(self.url).content.decode()
        self.assertRegex(html, rf'name="recipients" value="{self.anna.pk}"[^>]*checked')

    def test_preview_requires_edit_right(self):
        bert = User.objects.create_user("bert")
        perms.grant_role(self.contract, bert, perms.READER)
        self.client.force_login(bert)
        response = self.client.post(reverse("contract_reminder_preview", args=[self.contract.pk]), {})
        self.assertEqual(response.status_code, 403)
