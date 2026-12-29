"""Link the records that describe the same person or organization.

Only an identifier shared in a register links two records by itself. Anything
else gives a suggestion to review.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..managers.data import normalize_code
from ..managers.reference import IDENTIFIER_CATEGORY
from ..models import OrganizationAtlasData, OrganizationAtlasDataType, OrganizationAtlasReferenceCategory
from ..models.match import OrganizationAtlasMatchBase
from ..validity import possibly_valid_on

_SOURCE = "organizationatlas"


class RecordMatcher:
    """Matching rules shared by every kind of record. A subclass says what is special to one."""

    match_model: type[OrganizationAtlasMatchBase]
    data_model: type[OrganizationAtlasData]
    # Name of the relation from a record to its data.
    data_relation: str
    # Registers that can give several identifiers to one record.
    plural_schemes: frozenset[str] = frozenset()

    def own_codes(self, record) -> set[tuple[str, str]]:
        """Identifiers stored on the record itself."""
        return {(record.source.lower(), normalize_code(record.code))} if record.source and record.code else set()

    def contradictions(self, record, other) -> list[str]:
        """Return what proves that two records are different, besides their identifiers."""
        return []

    def common_points(self, record, other) -> list[str]:
        """Return what two records have in common, besides their identifiers."""
        return []

    def suggestions(self, record, codes, excluded):
        """Yield the records to suggest without a shared identifier, with the reasons."""
        return ()

    def add_code(self, record, scheme: str, code: str, *, source: str, country_code: str = "") -> None:
        """Store an identifier given by a register, and link the records that share it."""
        scheme, code = scheme.strip().lower(), normalize_code(code)
        if not scheme or not code:
            return
        with transaction.atomic():
            if (scheme, code) not in self.codes(record):
                category = OrganizationAtlasReferenceCategory.for_name(IDENTIFIER_CATEGORY, "")
                self.data_model.objects.create(
                    owner=record,
                    data_type=OrganizationAtlasDataType.for_key(scheme, category=category),
                    value=code,
                    source=source,
                    country_code=country_code,
                )
            self.match(record)

    def codes(self, record) -> set[tuple[str, str]]:
        """Codes that registers give to a record: its own ones, and its data of the Identifier category."""
        rows = (
            getattr(record, self.data_relation)
            .active()
            .filter(possibly_valid_on(timezone.localdate()), data_type__category__name=IDENTIFIER_CATEGORY)
        )
        return self.own_codes(record) | {
            (scheme.lower(), normalize_code(code)) for scheme, code in rows.values_list("data_type__data_type", "value")
        }

    def match(self, record) -> list:
        """Link or suggest the other records of the same thing, and return the new matches."""
        self._review_contradicted_links(record)
        self._drop_excluded_suggestions(record)
        created = []
        for other, reasons in self._candidates(record):
            first, second = sorted((record, other), key=lambda item: item.pk)
            match, is_new = self.match_model.objects.get_or_create(
                first=first,
                second=second,
                defaults={"reasons": reasons, "source": _SOURCE},
            )
            if is_new:
                created.append(match)
            if "code" in reasons and match.status == match.Status.SUGGESTED:
                self._confirm_automatically(match, reasons)
        return created

    def has_other_code(self, codes, other) -> bool:
        """Whether the same register gives the two records different identifiers."""
        schemes = {scheme for scheme, _code in codes} - self.plural_schemes
        return any(scheme in schemes for scheme, _code in self.codes(other))

    def _candidates(self, record):
        codes = self.codes(record)
        records = self.match_model.record_model()._default_manager
        linked = set(record.records().values_list("pk", flat=True))
        same_code = set()
        for scheme, code in codes:
            same_code.update(records.with_code(scheme, code).values_list("pk", flat=True))
        for other in records.filter(pk__in=same_code - linked).order_by("pk"):
            yield other, ["code", *self.common_points(record, other)]
        yield from self.suggestions(record, codes, linked | same_code)

    def _confirm_automatically(self, match, reasons=None) -> None:
        """Link two records that share an identifier, unless something excludes it or a person answered."""
        with transaction.atomic():
            match.lock()
            match.refresh_from_db()
            if match.status != match.Status.SUGGESTED or self._contradicted(match.first, match.second):
                return
            match.reasons = reasons or match.reasons
            try:
                match.confirm(automatic=True)
            except ValidationError:
                # A rejected match between their other records wins: leave it to review.
                pass

    def _contradicted(self, record, other) -> bool:
        """Whether two records, or the records already linked to them, exclude each other."""
        others = [(item, self.codes(item)) for item in self._linked_records(other)]
        return any(
            self.contradictions(linked, item) or self._exclusive_codes(codes, item_codes)
            for linked, codes in ((linked, self.codes(linked)) for linked in self._linked_records(record))
            for item, item_codes in others
        )

    def _exclusive_codes(self, codes, others) -> bool:
        """Whether a register gives only different identifiers to two records."""
        shared = {scheme for scheme, _code in codes} & {scheme for scheme, _code in others} - self.plural_schemes
        return any(not {item for item in codes & others if item[0] == scheme} for scheme in shared)

    def _linked_records(self, record) -> list:
        records = self.match_model.record_model()._default_manager
        return list(records.filter(pk__in=self.match_model.connected([record.pk])))

    def _review_contradicted_links(self, record) -> None:
        """Send back to review the automatic links that newer facts about a record rule out."""
        codes = self.codes(record)
        group = self._linked_records(record)
        if not any(
            self.contradictions(record, other) or self._exclusive_codes(codes, self.codes(other)) for other in group
        ):
            return
        with transaction.atomic():
            self.match_model.lock()
            ids = [linked.pk for linked in group]
            reopened = list(
                self.match_model.objects.filter(
                    first__in=ids, second__in=ids, status=self.match_model.Status.CONFIRMED, automatic=True
                ).order_by("pk")
            )
            for match in reopened:
                match.reopen()
            self.match_model.link(ids)
            for match in reopened:
                self._confirm_automatically(match)
        record.refresh_from_db(fields=["same_as"])

    def _drop_excluded_suggestions(self, record) -> None:
        """Remove the unanswered suggestions that newer facts rule out."""
        codes = self.codes(record)
        suggestions = self.match_model.objects.filter(
            Q(first=record) | Q(second=record), status=self.match_model.Status.SUGGESTED, source=_SOURCE
        ).select_related("first", "second")
        for match in suggestions:
            other = match.second if match.first_id == record.pk else match.first
            if "code" not in match.reasons and (
                self.contradictions(record, other) or self.has_other_code(codes, other)
            ):
                match.delete()
