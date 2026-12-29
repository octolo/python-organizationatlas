"""Link the records of one organization, from the identifiers that they share."""

from ..managers.data import normalize_code
from ..managers.organization import FRENCH_CODES, french_code
from ..models import OrganizationAtlasOrganizationData, OrganizationAtlasOrganizationMatch
from .matches import RecordMatcher


class OrganizationMatcher(RecordMatcher):
    match_model = OrganizationAtlasOrganizationMatch
    data_model = OrganizationAtlasOrganizationData
    data_relation = "to_organizationatlasdata"
    # One for each establishment.
    plural_schemes = frozenset({"siret"})

    def own_codes(self, organization):
        code = normalize_code(organization.code)
        if organization.country_code == "FR":
            schemes = {(scheme, code) for scheme in FRENCH_CODES if french_code(scheme, code)}
            if schemes:
                return schemes
        return super().own_codes(organization)

    def contradictions(self, organization, other):
        # Somebody asked for a separate copy.
        return ["is_duplicate"] if organization.is_duplicate or other.is_duplicate else []


_matcher = OrganizationMatcher()
add_organization_code = _matcher.add_code
organization_codes = _matcher.codes
match_organization = _matcher.match
