import gettext
from pathlib import Path

import django_organizationatlas
import pytest
from django.core.exceptions import ValidationError
from django.core.management.base import CommandError
from django.utils.translation import gettext as translate
from django.utils.translation import override
from django_organizationatlas.models import (
    OrganizationAtlasOrganization,
    OrganizationAtlasReference,
    OrganizationAtlasReferenceCategory,
)
from django_organizationatlas.models.virtuals.organization import OrganizationAtlasVirtualOrganization
from django_organizationatlas.services.reference import import_category_rows, import_reference_rows
from organizationatlas.helpers import ADD_FIELDS
from organizationatlas.providers import get_search_organization_fields, get_zone_actions

FOLDER = Path(django_organizationatlas.__file__).parent / "locale" / "fr" / "LC_MESSAGES"


def _catalog():
    with (FOLDER / "django.mo").open("rb") as compiled:
        return gettext.GNUTranslations(compiled)._catalog


def test_english_is_the_default_and_french_is_available():
    label = OrganizationAtlasOrganization._meta.get_field("website").help_text

    assert str(label) == "Organization website"
    identifier = OrganizationAtlasVirtualOrganization._meta.pk.verbose_name
    with override("fr"):
        assert str(identifier) == "Identifiant Organizationatlas"
        assert str(label) == "Site web de l’organisation"
        assert translate("Apply this proposal?") == "Appliquer cette proposition ?"


def test_the_labels_of_organizationatlas_are_translated():
    catalog = _catalog()
    actions = get_zone_actions("FR")
    assert actions

    for action in actions:
        assert action["label"] in catalog
    for fields in [ADD_FIELDS, get_search_organization_fields(), *(action["fields"] for action in actions)]:
        for field in fields.values():
            assert field["label"] in catalog
            assert field["description"] in catalog


def test_every_text_has_a_compiled_translation():
    source = (FOLDER / "django.po").read_text(encoding="utf-8")
    texts = source.split("\n\n")[1:]
    plurals = sum("msgid_plural" in text for text in texts)

    for text in texts:
        assert 'msgstr ""' not in text.splitlines(), text
        assert "#, fuzzy" not in text, text
    # A text with a plural has one entry for each of the three French forms.
    assert len(_catalog()) == len(texts) + 2 * plurals + 1


@pytest.mark.django_db
def test_an_invalid_row_gives_a_translated_error(monkeypatch):
    def refuse(**_kwargs):
        raise ValidationError("refused")

    row = {"category": "ape", "code": "0112Z", "description": "Rice", "country_code": "FR", "source": "sample"}
    monkeypatch.setattr(OrganizationAtlasReference.objects, "update_or_create", refuse)
    with override("fr"), pytest.raises(CommandError, match="Référence ape/0112Z non valide"):
        import_reference_rows([row])

    row = {"name": "ape", "country_code": "FR", "description": "APE", "unique": True}
    monkeypatch.setattr(OrganizationAtlasReferenceCategory.objects, "update_or_create", refuse)
    with override("fr"), pytest.raises(CommandError, match="Catégorie 'ape' non valide"):
        import_category_rows([row])
