from django import forms
from django.utils.translation import gettext_lazy as _

from ..models.person import GENDER_CATEGORIES, OrganizationAtlasPerson
from ..models.reference import OrganizationAtlasReference


class OrganizationAtlasPersonForm(forms.ModelForm):
    """Form with select lists for the person kind, role and gender."""

    person_kind = forms.ChoiceField(
        choices=OrganizationAtlasPerson._meta.get_field("person_kind").choices or (),
        widget=forms.Select,
        label=_("Type"),
    )
    officer_or_owner = forms.ChoiceField(
        choices=OrganizationAtlasPerson._meta.get_field("officer_or_owner").choices or (),
        widget=forms.Select,
        label=_("Person Type"),
    )
    gender = forms.ModelChoiceField(
        queryset=OrganizationAtlasReference.objects.filter(
            category__name__in=GENDER_CATEGORIES,
        ).order_by("category__name", "-priority"),
        widget=forms.Select,
        label=_("Gender"),
        required=False,
        empty_label=_("Not specified"),
    )

    class Meta:
        model = OrganizationAtlasPerson
        fields = [
            "organization",
            "person_kind",
            "officer_or_owner",
            "role",
            "valid_from",
            "valid_to",
            "denomination",
            "first_name",
            "last_name",
            "birth_date",
            "gender",
            "metadata",
        ]
