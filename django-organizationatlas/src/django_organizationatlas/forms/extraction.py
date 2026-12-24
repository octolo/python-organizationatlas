"""Admin forms for extraction proposal review."""

from django import forms
from django.utils.translation import gettext_lazy as _


class RejectProposalForm(forms.Form):
    reason = forms.CharField(
        label=_("Reject reason"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text=_("Why this proposal should not be applied."),
    )


def destination_form(action: str):
    """Build a form that selects a compatible destination."""
    from ..services.capabilities import compatible_destinations

    choices = [(item, item) for item in compatible_destinations(action)]

    class DestinationForm(forms.Form):
        destination = forms.ChoiceField(label=_("Destination"), choices=choices)

    return DestinationForm


def choose_person_form(candidates: list[dict]):
    """Build a form that selects one identity candidate."""
    choices = [
        (str(item["id"]), f"{item.get('name') or item['id']} — {item.get('role') or ''}".strip(" —"))
        for item in candidates
        if item.get("id")
    ]

    class ChoosePersonForm(forms.Form):
        person_id = forms.ChoiceField(label=_("Person"), choices=choices)

    return ChoosePersonForm
