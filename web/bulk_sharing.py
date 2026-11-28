"""
Freigaben für mehrere Einträge auf einmal (Version 0.13.0, Issue #21).

In den Listen von Verträgen, Vertragspartnern, Kategorien, Verbrauchern und
Zahlungsmethoden wählt man Einträge per Kästchen aus und legt auf einer
Seite fest, was sich ändern soll: je Benutzer und Gruppe "unverändert"
(Vorgabe), kein Zugriff, Leser oder Bearbeiter, dazu optional ein neuer
Eigentümer. Geändert wird nur, was ausgewählt ist; alle anderen Freigaben
bleiben. Rechte prüft ausschließlich ``contracts.permissions``.
"""

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views import View

from contracts import permissions as perms
from contracts.models import Category, Consumer, Contract, PaymentMethod, Provider

from .forms import BootstrapFormMixin

KEEP = "keep"
NO_ACCESS = "none"
CHOICES = [
    (KEEP, _("Unchanged")),
    (NO_ACCESS, _("No access")),
    (perms.READER, _("Reader")),
    (perms.EDITOR, _("Editor")),
]

# Typ in der URL -> Modell, Liste, Bezeichnung
KINDS = {
    "contract": (Contract, "contract_list", _("Contracts")),
    "provider": (Provider, "provider_list", _("Contract partners")),
    "category": (Category, "category_list", _("Categories")),
    "consumer": (Consumer, "consumer_list", _("Consumers")),
    "payment_method": (PaymentMethod, "payment_method_list", _("Payment methods")),
}


def selected_ids(data):
    """IDs aus ``ids`` (GET oder POST); ungültige Werte werden ignoriert."""
    return sorted({int(value) for value in data.getlist("ids") if value.isdigit()})


class BulkSharingForm(BootstrapFormMixin, forms.Form):
    owner = forms.ChoiceField(label=_("New owner"), required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        users = get_user_model().objects.filter(is_active=True).order_by("username")
        self.fields["owner"].choices = [("", _("Unchanged"))] + [(str(u.pk), u.get_username()) for u in users]
        self.users = {u.pk: u for u in users}
        self.user_rows = []
        for user in users:
            name = f"user_{user.pk}"
            self.fields[name] = forms.ChoiceField(
                choices=CHOICES, initial=KEEP, required=False, widget=forms.RadioSelect,
                label=user.get_username(),
            )
            self.user_rows.append((user, name))
        # Ohne "KI" und "Systemmail" (regeln nur Zugang bzw. E-Mails)
        self.group_rows = []
        for group in perms.shareable_groups():
            name = f"group_{group.pk}"
            self.fields[name] = forms.ChoiceField(
                choices=CHOICES, initial=KEEP, required=False, widget=forms.RadioSelect, label=group.name,
            )
            self.group_rows.append((group, name))

    def user_fields(self):
        return [(user, self[name]) for user, name in self.user_rows]

    def group_fields(self):
        return [(group, self[name]) for group, name in self.group_rows]

    def changes(self):
        """{Benutzer oder Gruppe: Rolle oder None} für alles außer "unverändert"."""
        result = {}
        for target, name in self.user_rows + self.group_rows:
            value = self.cleaned_data.get(name) or KEEP
            if value != KEEP:
                result[target] = None if value == NO_ACCESS else value
        return result

    def new_owner(self):
        value = self.cleaned_data.get("owner")
        return self.users.get(int(value)) if value else None

    def clean(self):
        cleaned = super().clean()
        if not self.errors and not self.changes() and self.new_owner() is None:
            raise forms.ValidationError(_("Choose at least one change."))
        return cleaned


def apply(objects, user, changes, new_owner):
    """
    Wendet die Änderungen auf alle Einträge an, die ``user`` freigeben darf
    (erneut geprüft). Zuerst der Eigentümer (der bisherige wird Bearbeiter),
    danach die Rollen, damit eine ausdrückliche Wahl für den bisherigen
    Eigentümer gilt. Ergebnis: (geänderte, übersprungene, Namenskonflikte).
    """
    changed, skipped, conflicts = [], [], []
    with transaction.atomic():
        for obj in objects:
            if not perms.can_share(user, obj):
                skipped.append(obj)
                continue
            if new_owner is not None:
                if perms.owner_name_conflict(obj, new_owner):
                    conflicts.append(obj)
                else:
                    perms.transfer_ownership(obj, new_owner)
            perms.change_roles(obj, changes)
            changed.append(obj)
    return changed, skipped, conflicts


class BulkSharingView(LoginRequiredMixin, View):
    """
    Seite "Freigaben für mehrere Einträge" (``kind`` aus der URL). Nicht
    sichtbare Einträge werden stillschweigend ignoriert, sichtbare ohne
    Recht zum Freigeben genannt und übersprungen.
    """
    kind = None
    template_name = "web/bulk_sharing.html"

    def setup(self, request, *args, **kwargs):
        super().setup(request, *args, **kwargs)
        self.model, self.list_url_name, self.list_label = KINDS[self.kind]

    def objects(self, data):
        ids = selected_ids(data)
        visible = perms.visible_to(self.request.user, self.model.objects.filter(pk__in=ids))
        objects = list(visible.select_related("owner").order_by("name", "pk"))
        shareable = [obj for obj in objects if perms.can_share(self.request.user, obj)]
        skipped = [obj for obj in objects if obj not in shareable]
        return shareable, skipped

    def render_form(self, form, shareable, skipped):
        return render(self.request, self.template_name, {
            "form": form,
            "objects": shareable,
            "skipped": skipped,
            "list_url": reverse(self.list_url_name),
            "list_label": self.list_label,
        })

    def nothing_selected(self):
        messages.warning(self.request, gettext("Select at least one entry that you may share."))
        return redirect(self.list_url_name)

    def get(self, request):
        shareable, skipped = self.objects(request.GET)
        if not shareable:
            return self.nothing_selected()
        return self.render_form(BulkSharingForm(), shareable, skipped)

    def post(self, request):
        shareable, skipped = self.objects(request.POST)
        if not shareable:
            return self.nothing_selected()
        form = BulkSharingForm(request.POST)
        if not form.is_valid():
            return self.render_form(form, shareable, skipped)
        changed, not_allowed, conflicts = apply(shareable, request.user, form.changes(), form.new_owner())
        messages.success(request, gettext("The sharing settings of %(count)s entries have been saved.") % {
            "count": len(changed),
        })
        skipped = skipped + not_allowed
        if skipped:
            messages.warning(request, gettext("Skipped because you may not share them: %(names)s") % {
                "names": ", ".join(str(obj) for obj in skipped),
            })
        if conflicts:
            messages.warning(request, gettext(
                "Ownership was not transferred because the new owner already has an entry with the same "
                "name: %(names)s"
            ) % {"names": ", ".join(str(obj) for obj in conflicts)})
        return redirect(self.list_url_name)
