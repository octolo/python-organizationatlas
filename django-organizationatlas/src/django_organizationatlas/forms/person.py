from django import forms
from django.utils.translation import gettext_lazy as _

from ..models.person import GENDER_CATEGORIES, ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE, OrganizationAtlasPerson
from ..models.reference import OrganizationAtlasReference


class OrganizationAtlasPersonForm(forms.ModelForm):
    """Form with select lists for the person kind and gender."""

    person_kind = forms.ChoiceField(
        choices=OrganizationAtlasPerson._meta.get_field("person_kind").choices or (),
        widget=forms.Select,
        label=_("Type"),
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
            "code",
            "person_kind",
            "denomination",
            "first_name",
            "last_name",
            "usual_name",
            *ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE,
            "metadata",
        ]
