"""Records of the same person, or of namesakes."""

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from ..organization_codes import normalize_organization_code
from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase


class OrganizationAtlasPersonCode(OrganizationAtlasSourceBase):
    """Identifier of a person in a register, such as Wikidata.

    Only store identifiers that a register gives to one person: two records that
    share one are linked without review.
    """

    person = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="codes",
        verbose_name=_("Person"),
        help_text=_("Person identified by this code"),
    )
    scheme = models.SlugField(
        max_length=50,
        db_index=False,
        verbose_name=_("Scheme"),
        help_text=_("Register or identifier system, such as wikidata"),
    )
    code = models.CharField(
        max_length=255,
        verbose_name=_("Code"),
        help_text=_("Code as the register writes it, without spaces"),
    )

    class Meta:
        verbose_name = _("Person code")
        verbose_name_plural = _("Person codes")
        ordering = ["scheme", "code", "pk"]
        indexes = [
            models.Index(fields=["scheme", "code"], name="oa_person_code_scheme_code"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["person", "scheme", "code"], name="unique_person_code"),
        ]

    def __str__(self) -> str:
        return f"{self.scheme}: {self.code}"

    def clean(self) -> None:
        self._normalize()
        super().clean()

    def save(self, *args, **kwargs) -> None:
        self._normalize()
        super().save(*args, **kwargs)

    def _normalize(self) -> None:
        self.scheme = (self.scheme or "").strip().lower()
        self.code = normalize_organization_code(self.code)


class OrganizationAtlasPersonMatch(OrganizationAtlasSourceBase):
    """Whether two records describe the same person.

    A rejected match is kept, so that the same two records are not suggested again.
    """

    class Status(models.TextChoices):
        SUGGESTED = "suggested", _("To review")
        CONFIRMED = "confirmed", _("Same person")
        REJECTED = "rejected", _("Different persons")

    first = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="matches_as_first",
        verbose_name=_("First record"),
        help_text=_("Older of the two records"),
    )
    second = models.ForeignKey(
        OrganizationAtlasPerson,
        on_delete=models.CASCADE,
        related_name="matches_as_second",
        verbose_name=_("Second record"),
        help_text=_("Newer of the two records"),
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUGGESTED,
        verbose_name=_("Status"),
        help_text=_("Answer given for these two records"),
    )
    reasons = models.JSONField(
        default=list,
        blank=True,
        verbose_name=_("Reasons"),
        help_text=_("What the two records have in common"),
    )

    class Meta:
        verbose_name = _("Person match")
        verbose_name_plural = _("Person matches")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status"], name="oa_person_match_status"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["first", "second"], name="unique_person_match"),
            models.CheckConstraint(condition=Q(first__lt=F("second")), name="ordered_person_match"),
        ]

    def __str__(self) -> str:
        return f"{self.first} / {self.second}"

    def clean(self) -> None:
        super().clean()
        if self.first_id and self.second_id and self.first_id > self.second_id:
            self.first, self.second = self.second, self.first

    def confirm(self) -> None:
        """Link the two records. ``reject()`` undoes it."""
        with transaction.atomic():
            self._lock()
            linked = connected_persons([self.first_id, self.second_id])
            different = (
                type(self)
                .objects.filter(status=self.Status.REJECTED, first__in=linked, second__in=linked)
                .exclude(pk=self.pk)
            )
            if different.exists():
                raise ValidationError(_("Records already linked to these two are known to be different persons."))
            self.status = self.Status.CONFIRMED
            self.save()
            link_persons([self.first_id, self.second_id])

    def reject(self) -> None:
        """Remember that the two records are different persons."""
        with transaction.atomic():
            self._lock()
            self.status = self.Status.REJECTED
            self.save()
            link_persons([self.first_id, self.second_id])

    def delete(self, *args, **kwargs):
        with transaction.atomic():
            persons = [self.first_id, self.second_id]
            result = super().delete(*args, **kwargs)
            link_persons(persons)
        return result

    def _lock(self) -> None:
        list(
            OrganizationAtlasPerson.objects.select_for_update()
            .filter(pk__in=[self.first_id, self.second_id])
            .order_by("pk")
        )


def connected_persons(person_ids) -> set[int]:
    """Ids reached from some persons through confirmed matches, themselves included."""
    found = set()
    pending = set(person_ids)
    while pending:
        found |= pending
        pairs = OrganizationAtlasPersonMatch.objects.filter(
            Q(first__in=pending) | Q(second__in=pending),
            status=OrganizationAtlasPersonMatch.Status.CONFIRMED,
        ).values_list("first_id", "second_id")
        pending = {person_id for pair in pairs for person_id in pair} - found
    return found


def link_persons(person_ids) -> None:
    """Point every record of a person to its first one, from the confirmed matches."""
    remaining = set(person_ids)
    # The records that were linked to them may have to be linked otherwise now.
    roots = OrganizationAtlasPerson.objects.filter(pk__in=remaining).values_list("same_as_id", flat=True)
    known = remaining | {root for root in roots if root}
    remaining |= set(
        OrganizationAtlasPerson.objects.filter(Q(pk__in=known) | Q(same_as__in=known)).values_list("pk", flat=True)
    )
    while remaining:
        group = connected_persons([remaining.pop()])
        remaining -= group
        root = min(group)
        for person in OrganizationAtlasPerson.objects.filter(pk__in=group):
            expected = None if person.pk == root else root
            if person.same_as_id != expected:
                person.same_as_id = expected
                person.save(update_fields=["same_as", "updated_at"])
