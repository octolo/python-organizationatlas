"""Find the reference that the words of a source stand for.

The code of a reference is one stable English word, such as ``chair``. Its variants are the
codes and words that sources use for it, and anybody can add some in the admin.
"""

from django.db import IntegrityError, transaction

from ..category_names import category_name
from ..managers.party_role import OFFICER, PARTY_ROLE_CATEGORY, party_role
from ..models import OrganizationAtlasPartyRole, OrganizationAtlasReference
from ..reference_codes import normalize_reference_code, normalize_variant
from .imports import IMPORTED, imported_values


class VariantIndex:
    """Finds the references of a category from the codes and words of the sources."""

    def __init__(self, category: str) -> None:
        self.codes: dict[str, OrganizationAtlasReference] = {}
        self._words: dict[str, OrganizationAtlasReference] = {}
        for reference in OrganizationAtlasReference.objects.filter(category__name=category_name(category)):
            self.codes[reference.code] = reference
            for variant in reference.variant_list:
                self._words.setdefault(normalize_variant(variant), reference)
        for code, reference in self.codes.items():
            # A code always stands for its own reference.
            self._words[normalize_variant(code.replace("_", " "))] = reference

    def of_source(self, source: str, word: str) -> OrganizationAtlasReference | None:
        return self._words.get(normalize_variant(f"{source}:{word}")) if source and word else None

    def anywhere(self, word: str) -> OrganizationAtlasReference | None:
        return self._words.get(normalize_variant(word.replace("_", " ")))


def find_reference(word: str, category: str = PARTY_ROLE_CATEGORY, *, source: str = ""):
    """Return the reference that a word stands for, or nothing when no code nor variant is known for it."""
    index = VariantIndex(category)
    return index.of_source(source, word) or index.anywhere(word)


class RoleTranslator:
    """Translates the roles of sources with the references as they are now."""

    def __init__(self) -> None:
        self._index = VariantIndex(PARTY_ROLE_CATEGORY)

    def find(self, source: str, code: str, title: str, suggested: str) -> OrganizationAtlasReference:
        """Return the most precise translation known, and ``officer`` when there is none.

        A variant written for this source comes first, then what the provider suggests, since it
        knows the context, then a variant that holds for every source.
        """
        found = self._index.of_source(source, code) or self._index.of_source(source, title)
        if found is None and suggested and normalize_reference_code(suggested) != OFFICER:
            found = self._reference(suggested)
        for word in (code, code.rpartition(":")[2], title):
            found = found or self._index.anywhere(word)
        return found or self._reference(OFFICER)

    def _reference(self, code: str) -> OrganizationAtlasReference:
        code = normalize_reference_code(code)
        if code not in self._index.codes:
            self._index.codes[code] = party_role(code)
        return self._index.codes[code]


def set_translation(role: OrganizationAtlasPartyRole, reference: OrganizationAtlasReference) -> bool:
    """Give a role its new translation, without saving it. A role corrected by hand keeps its correction.

    ``services.persons`` used to give ``officer`` to every officer, and did not write it down.
    """
    known = {"role": str(party_role(OFFICER).pk), **imported_values(role)}
    if known["role"] == str(reference.pk):
        return False
    if str(role.role_id) == known["role"]:
        role.role = reference
    role.metadata = {**role.metadata, IMPORTED: {**known, "role": str(reference.pk)}}
    return True


def save_translation(role: OrganizationAtlasPartyRole, reference: OrganizationAtlasReference) -> bool:
    """Give a role its new translation and save it. Return whether the role has changed."""
    before = role.role
    metadata = role.metadata
    if not set_translation(role, reference):
        return False
    try:
        with transaction.atomic():
            role.save(update_fields=["role", "metadata", "updated_at"])
    except IntegrityError:
        # The same open role is already there under this reference.
        role.role, role.metadata = before, metadata
        return False
    return role.role_id != before.pk


def apply_role_variants() -> int:
    """Translate again the roles already imported, and return how many have changed."""
    translator = RoleTranslator()
    rows = OrganizationAtlasPartyRole.objects.filter(metadata__has_key="role_code").values_list(
        "pk",
        "source",
        "metadata__role_code",
        "metadata__imported__title",
        "metadata__suggested_role",
        "metadata__imported__role",
    )
    found = {}
    for pk, source, code, title, suggested, known in rows.order_by().iterator():
        # SQLite gives a text such as "73" back as a number.
        reference = translator.find(source, str(code or ""), str(title or ""), str(suggested or ""))
        if str(known) != str(reference.pk):
            found[pk] = reference
    changed = 0
    for pk, reference in found.items():
        changed += save_translation(OrganizationAtlasPartyRole.objects.get(pk=pk), reference)
    return changed
