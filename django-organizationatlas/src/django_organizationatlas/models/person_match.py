"""Records of the same person, or of namesakes."""

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.db import connections, models, router, transaction
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from .person import OrganizationAtlasPerson
from .source import OrganizationAtlasSourceBase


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
    automatic = models.BooleanField(
        default=False,
        editable=False,
        verbose_name=_("Automatic"),
        help_text=_("Confirmed from a shared identifier, without a review"),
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

    def confirm(self, *, automatic: bool = False) -> None:
        """Link the two records. ``reject()`` undoes it."""
        with transaction.atomic():
            lock_matches()
            linked = connected_persons([self.first_id, self.second_id])
            different = (
                type(self)
                .objects.filter(status=self.Status.REJECTED, first__in=linked, second__in=linked)
                .exclude(pk=self.pk)
            )
            if different.exists():
                raise ValidationError(_("Records already linked to these two are known to be different persons."))
            self.status = self.Status.CONFIRMED
            self.automatic = automatic
            self.save()
            link_persons([self.first_id, self.second_id])

    def reject(self) -> None:
        """Remember that the two records are different persons.

        When other matches still link them, those of the second record go back to review.
        """
        with transaction.atomic():
            lock_matches()
            self.status = self.Status.REJECTED
            self.automatic = False
            self.save()
            persons = {self.first_id, self.second_id}
            if self.second_id in connected_persons([self.first_id]):
                persons |= reopen_matches(self.second_id)
            link_persons(persons)

    def reopen(self) -> None:
        """Send a confirmed match back to review. The caller links the records again."""
        self.status = self.Status.SUGGESTED
        self.automatic = False
        self.save()


def lock_matches() -> None:
    """Let one transaction at a time change the matches: each change can touch a whole group of records."""
    connection = connections[router.db_for_write(ContentType)]
    content_type = ContentType.objects.get_for_model(OrganizationAtlasPersonMatch)
    rows = ContentType.objects.select_for_update(no_key=connection.features.has_select_for_no_key_update)
    rows.get(pk=content_type.pk)


def reopen_matches(person_id: int) -> set[int]:
    """Send the confirmed matches of a record back to review, and return the records they linked."""
    persons = {person_id}
    for match in OrganizationAtlasPersonMatch.objects.filter(
        Q(first=person_id) | Q(second=person_id), status=OrganizationAtlasPersonMatch.Status.CONFIRMED
    ):
        match.reopen()
        persons |= {match.first_id, match.second_id}
    return persons


def relink_after_delete(sender, instance, **kwargs) -> None:
    """Separate the records that only a deleted match linked, however it was deleted."""
    if instance.status == instance.Status.CONFIRMED:
        lock_matches()
        link_persons([instance.first_id, instance.second_id])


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
