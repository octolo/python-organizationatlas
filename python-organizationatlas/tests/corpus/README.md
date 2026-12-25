# Annotated extraction corpus

This folder holds anonymized excerpts from real French company filings.
The annotations are independent of the extractor: they record the identities,
events and modalities a reviewer would expect, not the labels currently emitted
by the engine.

Original PDFs are not stored here. Names, company identifiers and addresses were
replaced. OCR noise from a scanned minute page was kept so the quality of
reading and extraction can be scored together.

## Cases

| Id | Family | What it checks |
| --- | --- | --- |
| `bodacc_capital_increase` | BODACC B | Completed capital increase announced as `capital (augmentation)` |
| `bodacc_accounts_filing` | BODACC C | Accounts filing and company identity |
| `president_capital_increase` | Decision | Completed BSPCE capital increase and acting president |
| `ag_no_dissolution` | Minutes | Assembly decides that early dissolution is not required |
| `ag_equity_rebuilt` | Minutes | Ordinary assembly recording restored equity |
| `age_meeting_held` | OCR | Extraordinary meeting that was held, despite convocation wording |
| `bodacc_a_partial_contribution` | BODACC A | Planned partial asset contribution between two companies |
| `bodacc_administration_nomination` | BODACC B | Strategic committee member leaving and a new appointment |
| `bodacc_capital_and_nomination` | BODACC B | Capital increase together with appointments |
| `president_mandate_expired` | Decision | Committee mandate expired after a held assembly |
| `unanimous_partial_contribution` | Minutes | Planned contribution and appointment of a contribution auditor |
| `statuts_updated` | Statutes | Updated articles of association |

## Gold assertions

`gold/` is a synthetic assertion-level set used by the benchmark. Each case
records actors, predicates, modality, polarity, evidence, dates, holding basis
and the business actions that must stay forbidden. Native PDF and OCR-like
texts are included, together with the Audit 3 sources S01–S14, the Audit 4
relation sources T01–T14, and simulated LLM error fixtures in
`gold/fixtures.json`. Every gold case has a simulated LLM fixture. The live LLM
benchmark stays off until it is explicitly enabled with a cost budget. Live
matrix D calls the aiproviders semantic verifier, and unknown usage stops the
run. An optional token budget can also be set with `--max-tokens`. Offline
matrix configurations A–E use `--matrix` and fixtures; they never need a
provider key. Offline E uses a simulated NLI classifier.

`reserved/` holds paraphrases that were not used to tune rules or prompts.
They only check that false promotions stay blocked and that a few true facts
remain extractable.

```bash
python -m organizationatlas.extraction.benchmark --run --corpus tests/corpus/gold
python -m organizationatlas.extraction.benchmark --run --corpus tests/corpus/gold --matrix A --matrix B --matrix C --matrix D --matrix E --fixture tests/corpus/gold/fixtures.json
```

## Scoring

`score_extraction()` compares names, events and modalities. Officers are scored
when the annotation includes them. Accents and trailing legal forms are folded
so `assemblée générale` matches `assemblee generale`, and `ALTAIR Société`
matches `ALTAIR`.

Run:

```bash
pytest tests/test_extraction_corpus.py tests/test_extraction_evaluate.py tests/test_extraction_holdout.py
```

## Baseline measured on the beta engine

The locked floors are mean F1 `0.85`, event recall `0.80` and name recall `0.90`.
They were measured with the French spaCy large model. The regression test runs
only when `fr_core_news_lg` is installed; a smaller model or a rules-only
environment is a different profile and must not lower those floors.

On 24 December 2026, commit `fa51bb0` scored:

| Profile | Mean F1 | Name recall | Event recall |
| --- | --- | --- | --- |
| Rules only, no spaCy | not locked | 0.80 | not used as the NLP floor |
| `fr_core_news_sm` | 0.84 | 0.89 | 0.83 |
| `fr_core_news_lg` | 0.88 | 0.94 | 0.83 |

With `fr_core_news_lg`, the original six cases still scored a mean F1 of 1.00.
Event recall stayed at 0.83, mainly because a planned partial asset contribution
is not yet extracted, and because a statutes reference can be counted as a
statutes event.

## Holdout on other companies

`holdout/` is a separate verification set. It was not used to tune the engine. The
excerpts come from other companies and legal forms: SAS, SARL, SA, SCI and SCIC.
Names, identifiers and addresses were replaced.

With `fr_core_news_lg`, the eight holdout cases scored a mean F1 of 0.81. SA and
SARL notices stayed close to the original corpus. SCI managers, a permanent
representative, a feminine director title and some legal-form suffixes were missed
or extracted as extra names. The holdout floor stays at 0.75 so the rules-only
profile can still run the holdout set; the 0.81 figure is the NLP measurement.
