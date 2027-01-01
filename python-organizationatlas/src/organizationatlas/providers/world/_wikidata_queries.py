"""The questions that ``wikidata.py`` asks, in SPARQL. ``ITEMS`` and ``QUERY`` stand for the argument.

A question about persons gives the ``?item`` of each line, so that it can be asked for several at once.
"""

_LABELS = 'SERVICE wikibase:label { bd:serviceParam wikibase:language "fr,en,mul" .'


def _date(statement: str, path: str, name: str) -> str:
    """Read a date with its precision, when there is one."""
    return (
        f"OPTIONAL {{ {statement} {path} [ wikibase:timeValue ?{name} ; wikibase:timePrecision ?{name}_precision ] }}"
    )


def _best_date(number: str, name: str) -> str:
    return f"""
  OPTIONAL {{
    ?item p:{number} ?st_{name} .
    ?st_{name} a wikibase:BestRank ;
      psv:{number} [ wikibase:timeValue ?{name} ; wikibase:timePrecision ?{name}_precision ]
  }}"""


_PERSON = f"""
  ?item wdt:P31 wd:Q5 .
  {_best_date("P569", "birth_date")}
  {_best_date("P570", "death_date")}
  OPTIONAL {{ ?item wdt:P21 ?g }}
  OPTIONAL {{ ?item wdt:P19 ?place }}
  BIND(STRAFTER(STR(?item), "entity/") AS ?reference)
  BIND(STRAFTER(STR(?g), "entity/") AS ?gender)
  {_LABELS}
    ?item rdfs:label ?usual_name ; schema:description ?description .
    ?place rdfs:label ?birth_place
  }}
"""
_PERSON_COLUMNS = """
  ?reference ?usual_name ?description ?gender ?birth_date ?birth_date_precision ?birth_place
  ?death_date ?death_date_precision
"""

SEARCH = f"""
SELECT {_PERSON_COLUMNS} WHERE {{
  SERVICE wikibase:mwapi {{
    bd:serviceParam wikibase:api "EntitySearch" ;
      wikibase:endpoint "www.wikidata.org" ;
      mwapi:search "QUERY" ;
      mwapi:language "fr" .
    ?item wikibase:apiOutputItem mwapi:item .
    ?rank wikibase:apiOrdinal true
  }}
  {_PERSON}
}} ORDER BY ?rank LIMIT 50
"""

PERSON = f"""
SELECT ?item {_PERSON_COLUMNS} WHERE {{
  VALUES ?item {{ ITEMS }}
  {_PERSON}
}}
"""

# When the statement was true.
_PERIOD = f"""
  FILTER NOT EXISTS {{ ?s wikibase:rank wikibase:DeprecatedRank }}
  {_date("?s", "pqv:P580", "valid_from")}
  {_date("?s", "pqv:P582", "valid_to")}
  OPTIONAL {{ ?s pq:P582 ?ended }}
"""
_PERIOD_COLUMNS = "?valid_from ?valid_from_precision ?valid_to ?valid_to_precision ?ended"

# What Wikidata adds to an office or to a study, by property.
_OFFICE_DETAILS = {
    "constituency": "P768",
    "term": "P2937",
    "parliamentary_group": "P4100",
    "cabinet": "P5054",
    "election": "P2715",
    "replaces": "P1365",
    "replaced_by": "P1366",
    "end_reason": "P1534",
    "ordinal": "P1545",
}
_STUDY_DETAILS = {"degree": "P512", "field_of_study": "P812", "class_name": "P7174"}
_NAMED = ("jurisdiction", *_OFFICE_DETAILS, *_STUDY_DETAILS)


def _details(numbers: dict[str, str]) -> str:
    return "\n".join(f"  OPTIONAL {{ ?s pq:{number} ?q_{name} }}" for name, number in numbers.items())


# The organization comes from the most explicit link. A class of organizations is not one.
ROLES = f"""
SELECT DISTINCT
  ?item ?reference ?title ?role ?role_code ?body_type ?organization_code ?organization_name
  {_PERIOD_COLUMNS}
  {" ".join(f"?{name}" for name in _NAMED)} ?graduated_on ?graduated_on_precision
WHERE {{
  {{
    VALUES ?item {{ ITEMS }}
    ?item p:P39 ?s .
    ?s ps:P39 ?office .
    BIND("office" AS ?body_type)
    OPTIONAL {{ ?s pq:P642 ?of }}
    OPTIONAL {{ ?office wdt:P2389 ?directed . FILTER NOT EXISTS {{ ?directed wdt:P279 ?kind_directed }} }}
    OPTIONAL {{ ?office wdt:P361 ?part . FILTER NOT EXISTS {{ ?part wdt:P279 ?kind_part }} }}
    OPTIONAL {{ ?office wdt:P279/wdt:P361 ?above . FILTER NOT EXISTS {{ ?above wdt:P279 ?kind_above }} }}
    BIND(COALESCE(?of, ?directed, ?part, ?above) AS ?org)
    OPTIONAL {{ ?office wdt:P1001 ?q_jurisdiction }}
    OPTIONAL {{
      VALUES (?class ?role) {{
        (wd:Q1758037 "chair") (wd:Q140686 "chair")
        (wd:Q2285706 "head_of_government")
        (wd:Q116 "monarch")
        (wd:Q477406 "regent")
        (wd:Q48352 "head_of_state")
        (wd:Q30185 "mayor")
        (wd:Q83307 "minister")
        (wd:Q486839 "member_of_parliament")
        (wd:Q484876 "chief_executive")
      }}
      ?office wdt:P279* ?class
    }}
  }} UNION {{
    VALUES ?item {{ ITEMS }}
    ?item p:P102 ?s .
    ?s ps:P102 ?org .
    BIND("party" AS ?body_type) BIND("member" AS ?role) BIND(wd:P102 AS ?office)
  }} UNION {{
    VALUES ?item {{ ITEMS }}
    ?item p:P463 ?s .
    ?s ps:P463 ?org .
    BIND("membership" AS ?body_type) BIND("member" AS ?role) BIND(wd:P463 AS ?office)
  }} UNION {{
    VALUES ?item {{ ITEMS }}
    ?item p:P69 ?s .
    ?s ps:P69 ?org .
    BIND("education" AS ?body_type) BIND("student" AS ?role) BIND(wd:P69 AS ?office)
    {_details(_STUDY_DETAILS)}
    {_date("?s", "pqv:P585", "graduated_on")}
  }}
  {_PERIOD}
  {_details(_OFFICE_DETAILS)}
  BIND(STRAFTER(STR(?s), "statement/") AS ?reference)
  BIND(STRAFTER(STR(?office), "entity/") AS ?role_code)
  BIND(STRAFTER(STR(?org), "entity/") AS ?organization_code)
  {_LABELS}
    ?office rdfs:label ?title .
    ?org rdfs:label ?organization_name .
    {" ".join(f"?q_{name} rdfs:label ?{name} ." for name in _NAMED)}
  }}
}}
"""

# What is said of the person, by property. The service refuses questions about Instagram (P2003).
# Religion, family and private life are not asked.
_FACTS = {
    "occupation": "P106",
    "citizenship": "P27",
    "degree": "P512",
    "employer": "P108",
    "award": "P166",
    "language": "P1412",
    "birth_place": "P19",
    "death_place": "P20",
    "website": "P856",
    "image": "P18",
    "twitter": "P2002",
    "facebook": "P2013",
    "linkedin": "P6634",
    "youtube": "P2397",
    "tiktok": "P7085",
    "mastodon": "P4033",
    "bluesky": "P12361",
}

DATA = f"""
SELECT ?item ?reference ?field ?value ?value_code {_PERIOD_COLUMNS} WHERE {{
  VALUES (?p ?ps ?field) {{ {" ".join(f'(p:{number} ps:{number} "{name}")' for name, number in _FACTS.items())} }}
  VALUES ?item {{ ITEMS }}
  ?item ?p ?s .
  ?s ?ps ?v .
  {_PERIOD}
  BIND(STRAFTER(STR(?s), "statement/") AS ?reference)
  BIND(STRAFTER(STR(?v), "entity/") AS ?value_code)
  {_LABELS} ?v rdfs:label ?value }}
}}
"""

IDENTIFIERS = f"""
SELECT ?item ?identifier_type ?code ?label ?formatter WHERE {{
  VALUES ?item {{ ITEMS }}
  ?item ?direct ?code .
  ?property wikibase:directClaim ?direct ; wikibase:propertyType wikibase:ExternalId .
  FILTER NOT EXISTS {{ ?property wdt:P31 wd:Q105388954 }}
  OPTIONAL {{ ?property wdt:P1630 ?formatter }}
  BIND(STRAFTER(STR(?property), "entity/") AS ?identifier_type)
  {_LABELS} ?property rdfs:label ?label }}
}}
"""
