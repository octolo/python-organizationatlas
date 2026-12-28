from django.db import models

from django_organizationatlas.models import (
    OrganizationAtlasAddress,
    OrganizationAtlasData,
    OrganizationAtlasDocument,
    OrganizationAtlasEvent,
    OrganizationAtlasOrganizationRelation,
    OrganizationAtlasPersonRole,
    OrganizationAtlasRelatedObject,
    OrganizationAtlasStakeholderRelation,
)


def test_organization_facts_are_protected_from_deletion():
    protected = [
        OrganizationAtlasData,
        OrganizationAtlasAddress,
        OrganizationAtlasDocument,
        OrganizationAtlasEvent,
        OrganizationAtlasPersonRole,
        OrganizationAtlasRelatedObject,
    ]
    for model in protected:
        assert model._meta.get_field("organization").remote_field.on_delete is models.PROTECT

    relation = OrganizationAtlasOrganizationRelation
    assert relation._meta.get_field("from_organization").remote_field.on_delete is models.PROTECT
    assert relation._meta.get_field("to_organization").remote_field.on_delete is models.PROTECT
    assert (
        OrganizationAtlasStakeholderRelation._meta.get_field("to_organization").remote_field.on_delete is models.PROTECT
    )


def test_organization_relation_reads_from_the_subject_to_the_object():
    field = OrganizationAtlasOrganizationRelation._meta.get_field("from_organization")
    assert "from this organization toward the other" in field.help_text
