# Document extraction

OrganizationAtlas extracts structured facts from organization documents.
The deterministic engine is the default and remains usable without a language
model. Optional OCR, local NLP, and generative AI can improve coverage. They
never write business records on their own.

## Goals

- Keep extraction local and deterministic unless an optional service is enabled.
- Tie every extracted fact to a source page and a source excerpt.
- Keep raw text, normalized values, and business writes separate.
- Abstain when a citation, relation, value, date, or identity is not demonstrated.
- Require human review before a proposal becomes an organization record.

## Pipeline

1. Read the stored file. Native text is kept when it is usable. OCR runs only
   on pages that need it.
2. Build a versioned canonical representation: pages, blocks, and reading
   method. Later reprocessing can reuse this representation without rereading
   the file, unless a reread is requested.
3. Run deterministic rules, and optional spaCy NER when the `nlp` extra is
   installed.
4. Optionally enrich the result through aiproviders. Modes are `nlp_only`
   (default), `llm_only`, and `hybrid`.
5. Finalize assertions: locate each citation, then verify subject, predicate,
   object, modality, holding basis, and date against the source.
6. Plan Django proposals from verified assertions.
7. A reviewer accepts, rejects, changes destination, or chooses an identity.
8. Application rechecks the source. A stored `payload.verification` is not
   enough to authorize a write.

## Extracted information

| Category | Examples |
|---|---|
| Amounts | Capital, percentages, quantities |
| Events | Meetings, nominations, capital increases, filings |
| People | Natural persons and legal entities |
| Roles | Chair, director, manager, secretary of the meeting |
| Dates | Meeting date, appointment date, publication date |
| Places | City, address, country |
| Organizations | Companies, institutions, administrations |

A citation is only a candidate proof. Presence of a name, role, or number in
the same sentence is not enough to promote a business write.

Example source:

> Jean Dupont, directeur général, a annoncé le 15 septembre 2025 à Paris un investissement de 2,5 millions d'euros.

Expected structured facts keep the person, role, event, date, place, amount,
source document, and original excerpt.

## Assertions and promotion

Assertions carry subject, predicate, object, modality, polarity, location, and
verification. Compatibility views such as `facts` and `officers` are derived
from those claims. They are not a write authority.

| Verification | Meaning | Promotion |
|---|---|---|
| `supported_by_source` | Required fields are supported by the cited source | Eligible only if the citation is `located` and the source is rechecked |
| `unverified` | Incomplete proof | Kept for review, never applied |
| `unsupported` / `contradicted` / `invalid` | The source does not support the claim, or the item is malformed | Blocked |
| location `ambiguous` / `unlocated` | Several spans, or no span | Blocked |

Promotion is fail-closed:

- Percentages are compared as complete Decimal tokens, with capital and voting
  rights kept distinct.
- A guest, invitee, or negated mandate is not an officer.
- An authorization or rejected resolution is not a realized event.
- A last-name-only mention is not a complete natural-person identity.
- Homonyms with conflicting birth years stay separate. Homonyms without a
  birth year need a human choice.
- Nearby legal names such as `HOLDING SAS` and `HOLDING GROUP SAS` stay
  distinct.
- Unmapped claims stay as `keep_fact` proposals.

`force=True`, a destination change, or a group accept cannot bypass the guard.
A human correction must be an explicit new attested version, not a reuse of an
invalid extractor status.

## Optional services

Install extras only when needed:

```bash
pip install "python-organizationatlas[extraction]"
pip install "python-organizationatlas[ocr]"
pip install "python-organizationatlas[nlp]"
pip install "python-organizationatlas[ai]"
```

Django settings:

```python
ORGANIZATIONATLAS_AI_ENABLED = True
ORGANIZATIONATLAS_AI_PROVIDER = "mistral"  # optional
ORGANIZATIONATLAS_EXTRACTION_MODE = "hybrid"  # nlp_only, llm_only, or hybrid
ORGANIZATIONATLAS_EXTRACTION_SHADOW = False
```

Rules:

- No document is sent to a provider unless AI is enabled and a provider is
  configured.
- An AI citation is kept only when it is found in the source text.
- Invalid LLM items are quarantined. A valid sibling in the same chunk is kept.
- If the provider is missing, fails, or returns an invalid payload, the
  deterministic result is kept.
- Shadow mode stores a candidate result without creating proposals or
  replacing the live extraction.
- Reviewed rejections, destination changes, and identity choices can be sent
  back as compact examples, without the source excerpt.

## Review and identity

- One person mentioned several times produces one person proposal, then the
  related mandates or holdings.
- Two homonyms already stored in the organization leave identity ambiguous
  until a person is chosen.
- Choosing one mention does not propagate that choice to another mention.
- A proposal can be rejected with a reason. Dependent proposals stay blocked.
- Reviewers can open the original file at the source page.

## Cache, reread, and history

Extraction cache is split by stage: representation, NLP candidates, LLM
analysis, and planning. It depends on the file hash, engine/rule/schema
versions, mode, provider, resolved model, and prompt fingerprint.

- `force` reruns analysis and reuses the canonical representation unless a
  reread is requested.
- `reread=True` rereads the file even when the cache is current.
- Applied or rejected proposals are kept.
- `search_data.extraction_history` keeps JSON snapshots of representation,
  claims, and evidence. A reset keeps that history.
- There is no dedicated evidence table yet. A later store would need a
  compatible migration, backfill, and rollback path.

## Quality

The anonymized filing corpus lives in `python-organizationatlas/tests/corpus/`.
The gold set scores assertions independently of the extractor. The live LLM
benchmark stays off unless `--run`, `--live`, and `--max-cost` are set.

Measure separately:

- assertion precision and recall
- false promotions
- abstentions
- quote location and instance attachment
- invalid provider payloads and fallbacks

## Security

- Process documents locally by default.
- Check MIME type and file size.
- Do not copy full meeting text into application logs.
- Keep AI traces in django-aiproviders Handles when that app is installed.
- Do not treat uploaded files as executable content.
