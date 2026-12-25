# OrganizationAtlas

Monorepo containing **organizationatlas** (Python library for organization
lookup) and **django-organizationatlas** (Django integration).

## Packages

### organizationatlas — `python-organizationatlas/`

Python library for organization search and enrichment. One provider interface
over several data sources via ProviderKit.

- **Search**: by name, domain, or identifier
- **Enrichment**: documents, events, officers, beneficial owners
- **Normalized format**: a consistent field structure across providers

Docs: [python-organizationatlas/docs/](python-organizationatlas/docs/)

### django-organizationatlas — `django-organizationatlas/`

Django integration for OrganizationAtlas: models, admin, search-then-create,
and document extraction review.

Docs: [django-organizationatlas/docs/](django-organizationatlas/docs/)
Extraction: [django-organizationatlas/docs/extractdata.md](django-organizationatlas/docs/extractdata.md)

## Repository structure

```
organizationatlas/
├── python-organizationatlas/   # Core library
├── django-organizationatlas/   # Django integration
└── README.md
```

## Development

CI also checks dependencies and runs Bandit separately for the Python and
Django packages.

Each package has its own `service.py`:

```bash
# In python-organizationatlas/ or django-organizationatlas/
./service.py dev install-dev
./service.py dev test
./service.py quality lint
```

## License

MIT

## CI packaging check

CI also installs the built wheel(s) in a clean environment and checks their
dependencies and imports without publishing. This installation check is
non-blocking during the initial rollout.

## Local audit

Install the project's development/test dependencies (including both local
packages where applicable), plus the audit tools:

```bash
python -m pip install ruff mypy bandit pip-audit vulture radon xenon pytest pytest-django pytest-cov build twine
make audit
```

Use the activated environment's Python, or pass `make audit PYTHON=/path/to/python`.
On systems without Make, run `python scripts/audit.py` directly. Git is required;
the geoaddress widget tests also require Node.js. The audit reports missing test
suites and runs all available checks even when earlier checks fail.
Xenon checks the absolute C, module B, and average A complexity thresholds. Existing
lint, typing, security, dependency, or test findings can make the audit fail.
CI also runs this audit as a non-blocking job and separately reports Radon maintainability without imposing a threshold.
