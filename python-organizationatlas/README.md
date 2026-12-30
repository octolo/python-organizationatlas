# organizationatlas

Python library for organization search and enrichment. One provider interface over several data sources (INSEE, data.gouv.fr, Huwise, INPI), via ProviderKit.

The PyPI name is `python-organizationatlas`; the directory holding it in this monorepo is `python-organizationatlas/`.

## Installation

```bash
pip install python-organizationatlas
```

## Requirements

Python 3.11+.

## Persons

Two sources describe persons: `wikidata`, and `assemblee_nationale` (members of the French
parliament and government since 1997).

```python
from organizationatlas.helpers import get_person_roles, search_person

search_person("Yaël Braun-Pivet")
get_person_roles("721908")
```

`search_person_by_reference`, `get_person_data` and `get_person_identifiers` complete them.
As for organizations, the answer has one entry for each provider, with its `result` or its
`error`; `attribute_search={"name": "wikidata"}` asks only one. Each role has its dates, the
precision of these dates, the code of the office in the source and, when it is known, a
suggested role such as `minister`. `is_main` tells the main roles from committees and study
groups.

The studies that Wikidata knows are roles too, with `student` as suggested role and the school
as organization. The title gives the degree and the field, and `metadata` has them apart, with
the name of the class. Few studies have dates: a missing end does not mean that they go on.

The accounts on social networks are data too, such as `twitter`, `facebook`, `instagram` or
`linkedin`, with their address in `url`. Wikidata refuses questions about Instagram accounts, so
these only come from the Assembly. What Wikidata says of religion, family or private life is
left out.

- `ORGANIZATIONATLAS_USER_AGENT` names your project to the sites. Wikidata asks for a name and a
  way to contact you.
- `ORGANIZATIONATLAS_CACHE_DIR` is where the archive of the Assembly is kept for a day, by default
  `~/.cache/organizationatlas`. An older copy is used when the site does not answer.

A source that needs work of its own, such as Wikidata or the Assembly, is a Python class next to the
others. The shared classes hold nothing for one source in particular. A simple source, whose answers
only need to be read, needs no code: describe it in the admin with an `ApiSource` of
django-providerkit.

## Document extraction

Install the PDF reader with `pip install "python-organizationatlas[extraction]"`.
OCR and local NLP stay optional extras (`ocr`, `nlp`). Word and Excel files
are read from `.docx`/`.xlsx` XML and from legacy `.doc`/`.xls` binaries.
HTML and RTF are read as structured text. Images are read with Tesseract when
it is available.

AI enrichment is also optional and disabled by default:

```bash
pip install "python-organizationatlas[ai]"
```

Set `ORGANIZATIONATLAS_AI_ENABLED=1` and configure an `aiproviders` provider.
`enhance_extraction()` then adds verified facts on top of the deterministic
result. `summarize_pages()` can produce a document summary. Short documents are
sent in one call. Longer documents are split on page, paragraph or sentence
boundaries, each part is analyzed, then the extracted facts are merged. A long
summary is built from partial summaries of those parts. If the provider is
missing or fails, the deterministic extraction is kept. A failed AI call is
retried once before falling back.

Three comparable modes are available: `nlp_only` (default), `llm_only` and
`hybrid`. `llm_only` still reads the document, then extracts from the language
model without NLP candidates. Each result records `mode` and runtime
`metrics` such as duration, page count and token usage when AI ran.

`compare_modes()` scores the same text in `nlp_only` and `llm_only`. `score_extraction()` compares names, events and modalities with an annotated
reference set and returns precision, recall and F1. Participant tables, a vote
on the following page, and weak OCR pages are handled in the deterministic
engine.

Optional local NLI is a separate extra and stays disabled unless a verifier is
installed:

```bash
pip install "python-organizationatlas[nli]"
```

The default model is `almanach/camembertav2-base-xnli`. It needs transformers
and torch, downloads about 446 MB of weights on first use, and is meant as a
veto-only checker. It does not replace deterministic proof checks.

The gold benchmark stays off unless `--run` is set. Offline matrix runs can use
`--matrix A --matrix B --matrix C --matrix D --matrix E` with `--fixture`. Live
matrix D calls the aiproviders semantic verifier. Offline matrix E uses a
simulated NLI classifier. A live LLM comparison also needs `--live` and
`--max-cost`, plus a configured aiproviders key. Unknown cost or token usage
stops the run:

```bash
python -m organizationatlas.extraction.benchmark --run --corpus tests/corpus/gold --live --max-cost 1 --provider openai
```

A small anonymized corpus of real filing excerpts lives in `tests/corpus/`.
It is annotated independently of the engine and is used to measure quality
beyond the synthetic examples.

The default test extra does not install NLP or OCR. Corpus F1 and name-recall
floors run only when `fr_core_news_lg` is installed. Install the complete
profile with:

```bash
pip install "python-organizationatlas[test-full]"
python -m spacy download fr_core_news_lg
```
