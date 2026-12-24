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

With local NLP available, the original six cases still scored a mean F1 of 1.00.
The twelve cases scored a mean F1 of 0.88. Name recall stayed at 0.94. Event
recall fell to 0.83, mainly because a planned partial asset contribution is not
yet extracted, and because a statutes reference can be counted as a statutes
event. The regression test keeps both baselines from dropping.

## Holdout on other companies

`holdout/` is a separate verification set. It was not used to tune the engine. The
excerpts come from other companies and legal forms: SAS, SARL, SA, SCI and SCIC.
Names, identifiers and addresses were replaced.

With local NLP available, the eight holdout cases scored a mean F1 of 0.81. SA and
SARL notices stayed close to the original corpus. SCI managers, a permanent
representative, a feminine director title and some legal-form suffixes were missed
or extracted as extra names. The holdout test keeps that measured baseline from
dropping.
