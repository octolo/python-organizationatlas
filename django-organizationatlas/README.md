# django-organizationatlas

Django integration for organizationatlas: models, admin and the search-then-create flow.

## Installation

```bash
pip install django-organizationatlas
```

```python
INSTALLED_APPS = [
    # ...
    "django_boosted",
    "django_providerkit",  # required since django-providerkit 1.1.8
    "django_geoaddress",
    "simple_history",
    "django_organizationatlas",
]
```

Optional AI enrichment of document extraction and summaries:

```bash
pip install "django-organizationatlas[ai]"
```

The deterministic extractor remains the default. Enable the optional service only when a provider is configured. Add `django_aiproviders` to `INSTALLED_APPS`, include its URLs, and run its migrations so each extract/summarize call is stored as a Handle with provider, model and tokens. Those traces appear in the Django admin under AI Providers → Handles.

```python
INSTALLED_APPS = [
    # ...
    "django_boosted",
    "django_aiproviders",
    "django_organizationatlas",
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("aiproviders/", include("django_aiproviders.urls")),
]

ORGANIZATIONATLAS_AI_ENABLED = True
ORGANIZATIONATLAS_AI_PROVIDER = "mistral"  # optional; otherwise the first ready provider is used
ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"  # nlp_only, llm_only or hybrid
```

A live gold comparison stays off unless explicitly requested. Live matrix D
uses the aiproviders semantic verifier, and unknown usage stops the run.
Optional local NLI stays off unless `ORGANIZATIONATLAS_NLI_ENABLED` is true.
Offline scoring can use `--fixture` and `--matrix A --matrix B --matrix C --matrix D --matrix E`:

```bash
python manage.py benchmark_extraction --run --live --max-cost 1 --provider mistral
```

Handle context keeps the intent, business context, chunk index and truncation flag. The document text itself is not copied into the trace. Long documents are split into page-sized parts for the optional AI extract and summary.

Reviewers can open the original file at the source page, choose an identity, change a compatible destination, reject a proposal with a reason, and apply a group in dependency order. A person mentioned several times produces one person proposal, then the related mandates. Facts without a business destination stay as unclassified proposals. `extract_documents --limit` and `--offset` backfill documents in batches. Set `ORGANIZATIONATLAS_EXTRACTION_SHADOW = True` to extract a nested candidate result without creating proposals or replacing the live extraction. Default reference fixtures load after migrate.

## Requirements

Python 3.11+ and Django 5.2+ (CI covers Django 5.2, 6.0, and 6.1).

## Translations

The admin texts are in English, with a French translation. Django chooses the language as usual, from `LANGUAGE_CODE` or `LocaleMiddleware`.

After changing a text, update the translation with gettext installed, fill in the new entries of `django.po`, then compile it:

```bash
cd src/django_organizationatlas
django-admin makemessages -l fr --add-location file --no-wrap --no-obsolete
django-admin compilemessages
```

The labels that come from `organizationatlas` are listed in `library_texts.py`, because that package does not depend on Django. Reference data and the titles of extraction proposals are stored as they were written, so they are not translated.

## Organization data files

`ORGANIZATIONATLAS_DATA_FILE_STORAGE` selects an alias from Django's
`STORAGES` setting. It defaults to `default` and is resolved when models load.
`ORGANIZATIONATLAS_DATA_FILE_UPLOAD_TO` accepts a relative path with Django's
usual date formatting, or a callable taking `(instance, filename)`. It defaults
to `organizationatlas/data/%Y/%m/`.

```python
ORGANIZATIONATLAS_DATA_FILE_STORAGE = "organization_data"
ORGANIZATIONATLAS_DATA_FILE_UPLOAD_TO = "organizations/%Y/%m/"
```

Configure the `organization_data` alias in `STORAGES` before starting Django.
Changing either setting does not move existing files; changing the storage
also requires making existing files available in the new storage.

Reference categories have a `unique` flag, enabled by default. The built-in
visual identity category is created with it disabled through `for_name`.
Data types may optionally belong to a reference category. For a categorized
type, saving an active row is rejected when another active row for the same
organization and data type already has the same value or file, even if that
row comes from another source. API traces keep one active row per source.
For a unique category, saving an active data row with a different value
closes other active rows for the same organization and data type. For
other categories, saving an active row with `main=True` clears `main` on the
other active rows of that type. A row is active when its end date is empty or
later than today. Data types without a category retain the existing per-source
open-row behavior.
When a matching category is added after uncategorized provider data already
exists for that country, the existing type remains uncategorized until it is
explicitly associated or migrated.

The transition is rejected if it would close a future period before it
starts. Changing a category or making it unique is rejected when existing
active rows conflict. Create and update data through model `save()`; bulk
creation and bulk updates of validity, identity or `main` are not supported.

## Duplicating an organization

An existing provider result offers **Duplicate Organization** to users with
organization add permission. It creates a separate organization from the
provider result, not a copy of local changes, relationships or documents.
The duplicate retains the official code and country, receives a distinct
named ID and is marked as a duplicate. The original remains unique per
country and code. Duplicates are independent organizations, not isolated
test environments.

The `refresh` and `load_history` commands accept `--organization-id` to select
one organization when several share a code. Selecting by `--code` reports an
ambiguity instead of choosing one. Bulk operations include duplicates.

When `DEBUG` is enabled, the organization list shows **Load test organizations**.
It creates the public SIREN and RNA panel and skips identifiers already stored.
It does not run refresh, history or zone actions. Select organizations in the
list and use **Run actions** to queue those operations.

The organization admin shows the count beside the duplicate indicator. It
counts all organizations with the same exact code, including the current row
and organizations in other countries. Click the count to see those
organizations, or use the shared-code filter to list all shared or unique
codes. The count remains global when the list is searched or filtered.

## Multi-provider refresh and tasks

The organization admin refresh form accepts multiple providers. Leave the
selection empty to use all providers supporting reference lookup in the
organization's country. The same operation can be called from Python:

```python
from django_organizationatlas.services.refresh import (
    preferred_data,
    refresh_from_providers,
)

result = refresh_from_providers(organization, ["insee", "inpi"])
values = preferred_data(organization)
french_activity = values.get(("FR", "ape"))
```

The result contains `refreshed` provider names and `errors`. Refresh merges
provider observations into one current data row per type and country. The
row's `source` is the winning provider; `metadata["provider_observations"]`
retains each provider's value and known validity date. The winner is selected
by the most recent known provider validity date, then provider priority.
A value entered by hand competes with its own `valid_from`, like any provider.
When a provider then changes its value without a date, that change is more recent.
Missing dates remain unknown; missing fields and failed providers do not
delete previous observations. Changes on the same day replace that day's
value. Existing duplicate rows are not deleted or closed automatically; if
they prevent a merge, an error is reported. `preferred_data` selects the best
current row for each `(country_code, data_type)` pair, using the data row's
country code, including `XX` for manual entries. Search results are checked
against the organization's identifiers; its code and source are not replaced.
The organization admin displays these preferred rows read-only in its main
section for users permitted to view data, excluding visual identity types.
Those types appear together in a Visual identity field: favicon, logo,
primary color, secondary color when it differs, and font. File-backed
preferred rows show the file name.

For display and database ordering, annotate data with
`OrganizationAtlasData.objects.with_start_at().order_by('start_at')`.
`start_at` is `valid_from` when known, otherwise the local date of
`created_at`. The admin and timeline mark the latter as recorded, not as a
confirmed validity date. Supplying `valid_from` later automatically updates
the displayed date and its position. This fallback does not affect provider
ranking or change stored validity dates.

Providers offering history are queried for dates; their response is retained
in the history trace. This does not import historical periods: use the
separate Load history action for that. When both task actions are selected,
refresh runs before history import. Headquarters candidates are tracked by
source and selected with the same date and priority rule. Provider failures
are logged and reported without stopping the other providers.
Existing provider source names are reused. If both the provider's name and
display name already exist as source labels, resolve the ambiguity before
refreshing that provider.

To enqueue a refresh of every organization:

```python
from django_organizationatlas.task.refresh import (
    enqueue_refresh_all_organizations,
)

enqueue_refresh_all_organizations()  # All applicable providers.
enqueue_refresh_all_organizations(["insee", "inpi"])
enqueue_refresh_all_organizations(actions=["history"])
enqueue_refresh_all_organizations(actions=["refresh", "history"])
```

The default action is `refresh`. `history` imports available historical
periods; when both are selected, the history response is reused for refresh.
An ambiguous conflict with existing current data is reported rather than
overwriting that data. The organization admin view **Run actions** lists
refresh, history, and the zone actions available for that country. Checked
actions are queued on the configured task backend and saved for that
organization.

`ORGANIZATIONATLAS_TASK_BACKEND` selects `sync` (default), `thread`, `celery`,
or `rq`. Install the matching optional Celery or RQ dependency when needed.
Celery workers must import `django_organizationatlas.task.celery`; RQ uses its
default queue. No periodic schedule is created automatically. The all-
organizations task attempts every organization and fails after completion if
any provider or organization failed. Generic work can also be submitted with
`get_task_backend().enqueue(callable, *args, **kwargs)`; asynchronous callables
must be importable by workers.

## Uncertain dates and UUID

Every record with `valid_from` and `valid_to` accepts uncertain dates:

```python
from django_organizationatlas.partial_dates import PartialDate
from django_organizationatlas.validity import certainly_valid_on, possibly_valid_on

data.start = PartialDate.parse("1919")  # or "1919-05", or PartialDate.between(a, b)
data.end = PartialDate.unknown()  # open() means still valid
data.save()
OrganizationAtlasData.objects.filter(certainly_valid_on(date(1930, 1, 1)))
```

`valid_from` and `valid_to` keep the widest possible period, `valid_to` being the
last valid day, so existing queries still work. An empty precision keeps the
previous meaning of the dates. Writing only `valid_from` or `valid_to` in code
makes that date exact again.

`organization.uuid` is a stable public identifier. The migrations give one to
each existing organization.

## Data owners and identifiers

`OrganizationAtlasData` belongs to any object, through a content type. A proxy
narrows it to one kind of owner:

```python
OrganizationAtlasOrganizationData.objects.filter(organization=organization)
OrganizationAtlasPersonData.objects.create(person=person, data_type=data_type, value="...")
```

To store data on another model, give it a relation, and a proxy if you need one:

```python
from django_organizationatlas.fields import OwnedRelation


class Place(models.Model):
    data = OwnedRelation("django_organizationatlas.OrganizationAtlasData", related_query_name="place")


class PlaceData(OrganizationAtlasData):
    owner_model = Place
    objects = OrganizationAtlasOwnerDataManager()  # from managers.data

    class Meta:
        proxy = True
```

Use `ProtectedGenericRelation` instead to forbid deleting an object that has data.

The code of an organization in another register is a data row whose type is the
register. Give that type the "Identifier" category when an organization can have
several codes from one source. `OrganizationAtlasOrganization.objects.with_code("lei",
"969500KMUQ2B6CBAF162")` looks in the data and, for a French code, in
`organization.code`.

### Upgrading from data tied to an organization

Back up the database first: once data is stored, the migrations cannot be reversed.

- `OrganizationAtlasData(organization=...)`, `filter(organization=...)`,
  `filter(organization__...=...)` and `organization.to_organizationatlasdata` still work.
- `data.organization_id`, `filter(organization_id=...)` and `values("organization_id")`
  become `object_id`, on `OrganizationAtlasOrganizationData`.
- `select_related("organization")` becomes `prefetch_related("owner")`.
- `update(organization=...)` stays forbidden. Raw SQL has to use `content_type_id` and `object_id`.

## People, roles and namesakes

A person exists on its own. What it does in an organization is a party role, with
its exact title, its dates and its source:

```python
from django_organizationatlas.managers.party_role import party_role

alice = OrganizationAtlasPerson.objects.create(first_name="Alice", last_name="Martin", source="wikidata", code="Q42")
OrganizationAtlasPartyRole.objects.create(
    party=alice, subject=organization, role=party_role("chair"), title="Présidente de SAS", source="inpi"
)
alice.roles.all()
organization.party_roles.of_people()
```

Roles are references of the "Party role" category: add your own in the admin. The
library fixture `autres/party_role_ref.csv` has the usual ones, from `chair` to
`monarch`. Registers only give `officer` and `beneficial_owner`, and their words go to
the title. `OrganizationAtlasPartyRole.objects.create_with_person(person={...},
subject=..., role="officer")` creates a person and its role at once.

Nothing here needs a provider: people, roles, dates and data can be entered and changed
by hand in the admin. Providers and people fill the same fields, and what is known can
change over time, whoever gave it first.

Importing officers, beneficial owners, events or documents again applies what is new at
the provider. A provider that only repeats its last answer does not undo a correction
made since. A new title gives a new role, with its own dates. Records imported before
this version have no trace of that last answer: their first import applies every value
given, but never erases one.

`person.uuid` is a stable public identifier. `person.code` is the code of the person
in the source of the record; codes of other registers are data of the "Identifier"
category.

Each source keeps its own record of a person. `person.records()` returns all the
records known to describe the same one.

- `add_person_code(person, "wikidata", "Q42", source="assemblee")`, from
  `services.person_matches`, links the records that share the identifier.
- The same full name, with the same birth month or an organization in common, only
  suggests a match. Review it in the admin, under "Person matches".
- The same name alone suggests nothing.
- Birth dates, death dates or identifiers that exclude each other block a
  suggestion. A missing or less precise date never does, nor does a birth place.
- A link made from an identifier goes back to review when later dates contradict it.
  A link confirmed by a person stays.
- Refusing a match is remembered. A confirmed match can be refused later, which
  separates the records again. If other matches still linked them, those of the second
  record go back to review.

`python manage.py match_persons` reviews the people already stored; it can run
again safely. Run it once after the upgrade.

Birth, death, birth place and gender tell namesakes apart. Leave what
`ORGANIZATIONATLAS_FIELDS_PERSON_PRIVATE` and
`ORGANIZATIONATLAS_DATA_TYPES_PERSON_PRIVATE` (`models.person`) list out of any public
output.

### Persons from the sources

`python-organizationatlas` finds persons in Wikidata and in the open data of the French
National Assembly. An API described in the admin (`ApiSource` of django-providerkit) that
offers the same services is used too. None of them is needed: they only fill the tables
that people also fill by hand.

```python
from django_organizationatlas.services.person_sources import (
    import_person,
    import_persons,
    refresh_person,
    search_persons,
)

search_persons("Yaël Braun-Pivet")  # nothing is stored
result = import_person("wikidata", "Q30339422")  # follows its identifiers to the other sources
refresh_person(alice)  # reads again every source that knows one of her codes
```

For many persons, `import_persons(source, codes)` stores them one after the other and gives
`(code, result)` for each. The result is an exception when that person could not be read.
Wikidata then describes 25 persons in one answer instead of being asked four times for each.
Another provider can do so with a `read_ahead(codes)` method.

The admin does the same from "Persons of the sources" and from the page of a person, and
so does `python manage.py import_person` (`--search`, `--refresh`, or a source and codes).

- Every role is kept with its dates. For a deputy the role starts on the election day given
  by the Assembly, and `metadata["took_office_on"]` has the day of taking office.
- The role is a reference of the "Party role" category, found with its variants (see
  [Variants](#variants)). The title and the code (`metadata["role_code"]`) of the source stay
  on the role. Correct a role by hand like any other: the next import keeps the correction.
- `role.is_main` tells the main roles from committees and study groups, and
  `metadata["body_type"]` has the kind of body.
- Studies are roles of the person in a school, with the reference `student`. The title gives
  the degree and the field. Add the reference with the fixture `autres/party_role_ref.csv`, or
  let the first import create it.
- Accounts on social networks are data of the person, such as `twitter` or `linkedin`, with
  their address in `metadata["url"]`.
- A role without a clear organization is not guessed. It is stored with its dates and an
  empty organization, until somebody chooses it: `role.subject` can be `None`. Find these
  roles with `OrganizationAtlasPartyRole.objects.to_complete()`, or with the filter "To
  complete" of the party roles in the admin.
- What a source no longer gives is never deleted: `metadata["not_given_since"]` says since
  when.
- When a source or one of its services fails, the others are still stored and
  `result.errors` says what is missing.

An import runs while the page waits. The first one from the Assembly downloads its whole
archive (about 14 MB), kept for a day in `ORGANIZATIONATLAS_CACHE_DIR`.

### Records of the same organization

Organizations follow the same scheme. Each source can keep its own record, and
`organization.records()` returns all those known to describe the same one.

- `add_organization_code(organization, "lei", "...", source="gleif")`, from
  `services.organization_matches`, links the records that share the identifier. A
  French main code counts as one.
- When a register gives them different identifiers, the link goes to review. SIRET
  numbers do not count, since each establishment has its own.
- The same name suggests nothing. A link can also be added by hand in the admin, under
  "Organization matches", then confirmed or refused there.
- An organization created as a separate copy is never linked by itself.

`python manage.py match_organizations` links the organizations already stored.

`organization.to_organizationatlasaddress.headquarters()` returns the headquarters
that each source gives. `is_headquarters` only marks the preferred one.

### Upgrading from people tied to an organization

Back up the database first: once people are stored, the migrations cannot be
reversed. Each officer or beneficial owner keeps its ID and gets one party role with
the same dates, source and history. Nobody is merged.

| Before | Now |
| --- | --- |
| `person.organization` | `role.organization`, for each of `person.roles` |
| `person.role` | `role.title` |
| `person.officer_or_owner` | `role.role`, `officer` or `beneficial_owner` |
| `person.valid_from`, `person.valid_to` | the same fields on the role |
| `organization.to_organizationatlasperson` | `organization.party_roles.of_people()` |
| `OrganizationAtlasPerson.objects.create(organization=..., ...)` | `OrganizationAtlasPartyRole.objects.create_with_person(person={...}, subject=..., role=...)` |
| `accept_proposal()` on an officer returns the person | it returns the role: use `role.person` |

An organization that has or holds party roles can no longer be deleted. Staff users
also need permissions on party roles, data and matches.

## Catalog JSON

`/organizations/catalog/?type=ape` returns the reference catalog as JSON.
Several `type` values are combined with OR. `country` is optional.

By default the view requires a logged-in user with permission to view
references. Set `ORGANIZATIONATLAS_CATALOG_PUBLIC = True` to leave it open
without authentication.

## Reference codes and data values

### Reference library

Library files ending in `_ref.csv` contain references; files ending in
`_cat.csv` contain categories. The reference and category admin pages each
offer **Import from library**, limited to their respective files.
The category lists include every category used in the corresponding folder.
Blank category descriptions do not overwrite existing descriptions.
Category CSVs accept `unique` values `true` and `false`. A missing or blank
value preserves an existing setting, or uses the category default on creation.

Built-in category names are human-readable. Provider data keys such as `ape`
remain unchanged and are matched to their built-in category names, such as
`APE code`. Imports also recognize the former built-in category names.
Databases that already applied the previous initial migration must be
recreated or manually adapted, including their existing category names and
the new fields and global country code `XG`; changing the initial migration
does not update those databases.

External CSV imports keep their existing behavior: the management command
identifies categories by their columns, and the reference admin upload imports
references regardless of filename.

### Variants

The code of a reference is one stable English word, such as `chair`. Its `variants` are the
codes and words that sources use for it, one per line, and are edited in the admin:

```text
Président
Présidente
assemblee_nationale:BUREAU:Président
```

A variant that starts with a source holds only there. Without a source, it holds everywhere.
Case, accents and hyphens do not matter, and a category cannot have the same variant twice.
Imported roles use the first answer among:

1. the variant written for this source, with its code or its title;
2. the role that the provider suggests, since it knows the context;
3. a variant that holds everywhere, looked for in the code then in the title;
4. `officer`, when nothing is known.

A title or a code can also be looked up on its own. The answer is `None` when no code nor
variant matches:

```python
from django_organizationatlas.services.role_variants import find_reference

find_reference("Présidente de droit").display_code  # "chair"
find_reference("BUREAU:Président", source="assemblee_nationale")  # variants of this source first
find_reference("Présidente", "Another category")
```

The officers of the INPI are translated the same way, from the code of their office such as
`inpi:73`, or from its title. What has no reference of its own, such as a tax representative,
stays an `officer` with its title. A mere member is a `member`, which
`of_kind("officer")` leaves out. In a project that already has its references,
`python manage.py reference --import` adds the new ones, and translates the officers already
imported.

Saving other variants for a party role translates again the roles already imported, except
those corrected by hand; `services.role_variants.apply_role_variants()` does the same.
Library files have a `variants` column, separated by `|`. Loading one again adds to the
variants already there and removes none; a variant that you moved to another reference stays
where you put it.

### Visual identity and files

The built-in `Visual identity` references include `logo`, `favicon`, `font`,
`primary_color` and `secondary_color`. Use the organization's **Add data**
action to enter them. Logos and favicons use the `image` value type, fonts use
`file`, and colors remain text values. Each reference has a separate data type,
so multiple identity elements can coexist.

The organization **Search identity** action lists the identity found on the
organization website in a Django Boosted admin list: logo, favicon, primary
color and, when it differs, secondary color. Save the selected rows to write
the existing visual identity data. The organization change page then shows
those current values together in the Visual identity field.

For `image` and `file` data, store the upload in `file` and leave `value` empty;
other data types use `value` and must not include a file. `typed_value` returns
the Django `FieldFile` for file-backed data. Raster images are validated by
Pillow, and SVG images are accepted when the file contains an SVG root. Other
file types are not content-validated. Files use
Django's configured default storage and are not deleted automatically when a
record is replaced or deleted, because historical records may refer to them.
Configure media storage and URLs appropriately and serve untrusted uploads from
a separate domain; uploaded files must not be trusted as executable content.
Other references can use file uploads by first creating a corresponding data
type with value type `file` or `image`.

Reference codes are compared after trimming, removing periods and converting
to uppercase. This applies to every reference category; underscores and other
characters are preserved. For example, `62.01Z` and `6201z` both become
`6201Z`. `display_code` retains the form used for display.

Known string-coded data values are stored using the reference's `display_code`.
Values with a non-string data type are not converted.
Reference lookup uses the data type, country and display value. If there is no
country-specific category, the global `XG` category is used.
For manually entered data, the organization's country is used instead of the
`XX` source marker. Provider data is linked to a matching value reference when
created or refreshed; unknown values remain unchanged without a link.
Importing references later reconciles existing matching display values but does
not automatically link existing data. Refreshing provider data can add the link.

`default_value` remains separate from the display code. Rules such as
`ORDINARY_MAJORITY` can have a default of `50%` and an explicitly linked data
value of `66%`. Reference category, code and display code cannot be changed
while the reference is used by data.
Some built-in French organization rules use `to complete` as a placeholder, not a
verified legal value.

The current initial migration defines the schema but does not normalize data
in existing databases. Existing deployments need an explicit data conversion
and collision resolution before using normalized codes. Existing direct
queries on `Reference.code` must use the normalized uppercase form. Reference
CSV imports accept an optional `display_code`, and exports include
`display_code` and `default_value`.
