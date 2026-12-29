"""Find the reference that the words of a source stand for.

The code of a reference is one stable English word, such as ``chair``. Its variants are the
codes and words that sources use for it, and anybody can add some in the admin.
"""

from django.db import IntegrityError, transaction

from ..managers.party_role import OFFICER, PARTY_ROLE_CATEGORY, party_role
from ..models import OrganizationAtlasPartyRole, OrganizationAtlasReference
from ..reference_codes import normalize_reference_code, normalize_variant
from .imports import IMPORTED, imported_values


class RoleTranslator:
    """Translates the roles of sources with the references as they are now."""

    def __init__(self) -> None:
        self._variants: dict[str, OrganizationAtlasReference] = {}
        self._codes: dict[str, OrganizationAtlasReference] = {}
        for reference in OrganizationAtlasReference.objects.filter(category__name=PARTY_ROLE_CATEGORY):
            self._codes[reference.code] = reference
            for variant in reference.variant_list:
                self._variants.setdefault(normalize_variant(variant), reference)

    def find(self, source: str, code: str, title: str, suggested: str) -> OrganizationAtlasReference:
        """Return the most precise translation known, and ``officer`` when there is none.

        A variant written for this source comes first, then what the provider suggests, since it
        knows the context, then a variant that holds for every source.
        """
        found = self._variants.get(normalize_variant(f"{source}:{code}")) if code else None
        if found is None and suggested and normalize_reference_code(suggested) != OFFICER:
            found = self._reference(suggested)
        if found is None:
            words = (code, code.rpartition(":")[2], title)
            found = next(
                (self._variants[word] for word in map(normalize_variant, words) if word in self._variants), None
            )
        return found or self._reference(OFFICER)

    def _reference(self, code: str) -> OrganizationAtlasReference:
        code = normalize_reference_code(code)
        if code not in self._codes:
            self._codes[code] = party_role(code)
        return self._codes[code]


def set_translation(role: OrganizationAtlasPartyRole, reference: OrganizationAtlasReference) -> bool:
    """Give a role its new translation, without saving it. A role corrected by hand keeps its correction."""
    known = imported_values(role)
    if known.get("role") in (None, str(reference.pk)):
        return False
    if str(role.role_id) == known["role"]:
        role.role = reference
    role.metadata = {**role.metadata, IMPORTED: {**known, "role": str(reference.pk)}}
    return True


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
        reference = translator.find(source, code or "", title or "", suggested or "")
        if known != str(reference.pk):
            found[pk] = reference
    changed = 0
    for pk, reference in found.items():
        role = OrganizationAtlasPartyRole.objects.get(pk=pk)
        before = role.role_id
        if not set_translation(role, reference):
            continue
        try:
            with transaction.atomic():
                role.save(update_fields=["role", "metadata", "updated_at"])
        except IntegrityError:
            # The same open role is already there under this reference.
            continue
        changed += role.role_id != before
    return changed
