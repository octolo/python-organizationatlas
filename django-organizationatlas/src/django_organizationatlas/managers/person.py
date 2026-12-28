from django.db import models, transaction


class OrganizationAtlasPersonQuerySet(models.QuerySet):
    def with_code(self, scheme: str, code: str):
        """Records that a register identifies by this code."""
        from ..organization_codes import normalize_organization_code

        return self.filter(codes__scheme=scheme.strip().lower(), codes__code=normalize_organization_code(code))


class OrganizationAtlasPersonRoleManager(models.Manager):
    def create_with_person(self, *, person: dict, **values):
        """Create a new person along with its first role."""
        from ..models.person import OrganizationAtlasPerson

        shared = {name: values[name] for name in ("source", "country_code") if name in values}
        with transaction.atomic(using=self.db):
            record = OrganizationAtlasPerson.objects.using(self.db).create(**{**shared, **person})
            return self.create(person=record, **values)
