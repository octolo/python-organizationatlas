import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse

from django_organizationatlas.managers.party_role import party_role
from django_organizationatlas.models import (
    OrganizationAtlasOrganization,
    OrganizationAtlasPartyRole,
    OrganizationAtlasPerson,
    OrganizationAtlasReference,
)
from django_organizationatlas.services.imports import imported_metadata
from django_organizationatlas.services.reference import import_library_fixture, resolve_fixture
from django_organizationatlas.services.role_variants import RoleTranslator, apply_role_variants, find_reference

pytestmark = pytest.mark.django_db


def variants(code, *lines):
    reference = party_role(code)
    reference.variants = "\n".join(lines)
    reference.full_clean()
    reference.save()
    return reference


def load_library():
    return import_library_fixture(resolve_fixture("autres/party_role_ref.csv", "_ref.csv"), "_ref.csv")


def imported(title, code, *, name="Acme"):
    """Return a role as an import stores it when nobody knows what its code means."""
    person = OrganizationAtlasPerson.objects.create(first_name="Jeanne", last_name="Martin", source="a")
    values = {"role": party_role("officer"), "title": title}
    return OrganizationAtlasPartyRole.objects.create(
        party=person,
        subject=OrganizationAtlasOrganization.objects.create(denomination=name, code=name, source="a"),
        source="a",
        metadata=imported_metadata(values, {"role_code": code}),
        **values,
    )


def test_the_most_precise_translation_wins():
    variants("chair", "Président")
    variants("mayor", "a:TOWN:Président")
    find = RoleTranslator().find

    assert find("a", "TOWN:Président", "", "minister").code == "MAYOR"
    assert find("b", "TOWN:Président", "", "minister").code == "MINISTER"
    assert find("b", "TOWN:Président", "", "").code == "CHAIR"
    # The provider has nothing to say when it answers officer.
    assert find("b", "X1", "PRESIDENT", "officer").code == "CHAIR"
    assert find("b", "X1", "Juge", "").code == "OFFICER"


def test_a_title_leads_to_its_reference():
    load_library()
    for title in ("Présidente de droit", "PRESIDENT DE DROIT", "chair"):
        assert find_reference(title).display_code == "chair"
    assert find_reference("vice-chair") == find_reference("VICE_CHAIR") == party_role("vice_chair")
    assert find_reference("Juge") is None

    variants("mayor", "a:Président")
    assert find_reference("Président", source="a").code == "MAYOR"
    assert find_reference("Président", source="b").code == "CHAIR"
    assert find_reference("Président", "Gender") is None


def test_two_references_cannot_have_the_same_variant():
    chair = variants("chair", "Président", " president ", "", "Vice-président")
    assert chair.variant_list == ["Président", "Vice-président"]
    assert chair.variants == "Président\nVice-président"
    with pytest.raises(ValidationError, match="already stands for chair"):
        variants("mayor", "PRÉSIDENT")
    party_role("vice_chair")
    with pytest.raises(ValidationError, match="already stands for vice_chair"):
        variants("mayor", "Vice-chair")
    # A reference created later under a word that was a variant has the last word.
    variants("chair", "Head")
    assert find_reference("head") == chair
    assert party_role("head") == find_reference("head")
    # Two sources may give it two meanings.
    variants("mayor", "a:Président")


def test_imported_roles_follow_new_variants_except_the_corrected_ones():
    followed, corrected = imported("Whip", "W"), imported("Whip", "W", name="Other")
    corrected.role = party_role("representative")
    corrected.save()
    by_hand = OrganizationAtlasPartyRole.objects.create(
        party=followed.party, subject=corrected.subject, role=party_role("officer"), title="Whip", source="manual"
    )

    variants("chair", "a:W")
    assert apply_role_variants() == 1
    variants("chair")
    variants("manager", "whip")
    assert apply_role_variants() == 1

    for role, code in ((followed, "MANAGER"), (corrected, "REPRESENTATIVE"), (by_hand, "OFFICER")):
        role.refresh_from_db()
        assert role.role.code == code
    assert apply_role_variants() == 0


def test_a_library_update_keeps_the_variants_of_the_project():
    role = imported("Vice-Présidente", "X")
    load_library()
    role.refresh_from_db()
    assert role.role.code == "VICE_CHAIR"

    secretary = OrganizationAtlasReference.objects.get(code="SECRETARY")
    variants("secretary", "Greffier")
    variants("officer", "Secrétaire")
    load_library()

    secretary.refresh_from_db()
    assert secretary.variant_list[:2] == ["Greffier", "Secrétaire du bureau"]
    assert "Secrétaire" not in secretary.variant_list
    assert party_role("officer").variant_list == ["Secrétaire"]


def test_the_admin_edits_variants(client):
    client.force_login(get_user_model().objects.create_superuser("admin", password="x"))
    role = imported("Whip", "W")
    chair, _mayor = party_role("chair"), variants("mayor", "Maire")
    url = reverse("admin:django_organizationatlas_organizationatlasreference_change", args=[chair.pk])
    page = client.get(url)
    form = {name: "" if value is None else value for name, value in page.context["adminform"].form.initial.items()}
    form |= {"metadata": "{}", "requirement_links-TOTAL_FORMS": 0, "requirement_links-INITIAL_FORMS": 0}

    refused = client.post(url, {**form, "variants": "maire"})
    assert "already stands for mayor" in refused.content.decode()

    answer = client.post(url, {**form, "variants": "Whip"}, follow=True)
    assert "1 roles follow the new variants" in answer.content.decode()
    role.refresh_from_db()
    assert role.role == chair
