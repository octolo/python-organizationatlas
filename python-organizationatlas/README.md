# organizationatlas

Python library for organization search and enrichment. One provider interface over several data sources (INSEE, data.gouv.fr, Huwise, INPI), via ProviderKit.

The PyPI name is `python-organizationatlas`; the directory holding it in this monorepo is `python-organizationatlas/`.

## Installation

```bash
pip install python-organizationatlas
```

## Requirements

Python 3.11+.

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
