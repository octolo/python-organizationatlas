"""Records that describe the same person or organization, whatever their kind."""

from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.db import connections, models, router, transaction
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from .source import OrganizationAtlasSourceBase


class OrganizationAtlasMatchBase(OrganizationAtlasSourceBase):
    """Whether two records describe the same thing.

    A rejected match is kept, so that the same two records are not suggested again.
    A concrete model gives ``first`` and ``second``, to a model that has ``same_as``.
    """

    class Status(models.TextChoices):
        SUGGESTED = "suggested", _("To review")
        CONFIRMED = "confirmed", _("Same")
        REJECTED = "rejected", _("Different")

    if TYPE_CHECKING:
        first: Any
        second: Any
        first_id: int
        second_id: int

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
        abstract = True
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.first} / {self.second}"

    def clean(self) -> None:
        super().clean()
        if self.first_id and self.second_id and self.first_id > self.second_id:
            self.first, self.second = self.second, self.first

    @classmethod
    def record_model(cls) -> Any:
        return cls._meta.get_field("first").related_model

    def confirm(self, *, automatic: bool = False) -> None:
        """Link the two records. ``reject()`` undoes it."""
        with transaction.atomic():
            self.lock()
            linked = self.connected([self.first_id, self.second_id])
            different = (
                type(self)
                .objects.filter(status=self.Status.REJECTED, first__in=linked, second__in=linked)
                .exclude(pk=self.pk)
            )
            if different.exists():
                raise ValidationError(_("Records already linked to these two are known to be different."))
            self.status = self.Status.CONFIRMED
            self.automatic = automatic
            self.save()
            self.link([self.first_id, self.second_id])

    def reject(self) -> None:
        """Remember that the two records are different.

        When other matches still link them, those of the second record go back to review.
        """
        with transaction.atomic():
            self.lock()
            self.status = self.Status.REJECTED
            self.automatic = False
            self.save()
            records = {self.first_id, self.second_id}
            if self.second_id in self.connected([self.first_id]):
                records |= self.reopen_all(self.second_id)
            self.link(records)

    def reopen(self) -> None:
        """Send a confirmed match back to review. The caller links the records again."""
        self.status = self.Status.SUGGESTED
        self.automatic = False
        self.save()

    @classmethod
    def lock(cls) -> None:
        """Let one transaction at a time change the matches: each change can touch a whole group of records."""
        connection = connections[router.db_for_write(ContentType)]
        content_type = ContentType.objects.get_for_model(cls)
        rows = ContentType.objects.select_for_update(no_key=connection.features.has_select_for_no_key_update)
        rows.get(pk=content_type.pk)

    @classmethod
    def reopen_all(cls, record_id: int) -> set[int]:
        """Send the confirmed matches of a record back to review, and return the records they linked."""
        records = {record_id}
        for match in cls.objects.filter(Q(first=record_id) | Q(second=record_id), status=cls.Status.CONFIRMED):
            match.reopen()
            records |= {match.first_id, match.second_id}
        return records

    @classmethod
    def connected(cls, record_ids) -> set[int]:
        """Ids reached from some records through confirmed matches, themselves included."""
        found = set()
        pending = set(record_ids)
        while pending:
            found |= pending
            pairs = cls.objects.filter(
                Q(first__in=pending) | Q(second__in=pending),
                status=cls.Status.CONFIRMED,
            ).values_list("first_id", "second_id")
            pending = {record_id for pair in pairs for record_id in pair} - found
        return found

    @classmethod
    def link(cls, record_ids) -> None:
        """Point every record to the first one of its group, from the confirmed matches."""
        records = cls.record_model()._default_manager
        remaining = set(record_ids)
        # The records that were linked to them may have to be linked otherwise now.
        roots = records.filter(pk__in=remaining).values_list("same_as_id", flat=True)
        known = remaining | {root for root in roots if root}
        remaining |= set(records.filter(Q(pk__in=known) | Q(same_as__in=known)).values_list("pk", flat=True))
        while remaining:
            group = cls.connected([remaining.pop()])
            remaining -= group
            root = min(group)
            for record in records.filter(pk__in=group):
                expected = None if record.pk == root else root
                if record.same_as_id != expected:
                    record.same_as_id = expected
                    record.save(update_fields=["same_as", "updated_at"])


def relink_after_delete(sender, instance, **kwargs) -> None:
    """Separate the records that only a deleted match linked, however it was deleted."""
    if instance.status == instance.Status.CONFIRMED:
        instance.lock()
        instance.link([instance.first_id, instance.second_id])
