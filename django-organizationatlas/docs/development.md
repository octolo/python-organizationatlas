## Development Guidelines

### General Rules

- Always execute project tooling through `python dev.py <command>`.
- Default to English for all code artifacts (comments, docstrings, logging, error strings, documentation snippets, etc.) regardless of the language used in discussions.
- Keep comments minimal and only when they clarify non-obvious logic.
- Avoid reiterating what the code already states clearly.
- Add comments only when they resolve likely ambiguity or uncertainty.

### Simplicity and Dependencies

- **Keep functions simple**: Always write the simplest possible functions. Avoid unnecessary complexity unless it's clearly evident or necessary.
- **Minimize dependencies**: Limit dependencies to the absolute minimum. Only add new dependencies when they provide essential functionality that cannot be reasonably implemented otherwise.
- **Prefer standard library**: Use Python standard library whenever possible before adding external dependencies.
- **Avoid over-engineering**: Don't add abstractions, patterns, or layers unless they solve a real problem or are clearly needed.

### Code Quality

- **Testing**: Use pytest for all tests. Place tests in `tests/` directory.
- **Type Hints**: All public functions and methods must have complete type hints.
- **Docstrings**: Use Google-style docstrings for all public classes, methods, and functions.
- **Linting**: Follow PEP 8 and use the configured linters (ruff, mypy, etc.).
- **Formatting**: Use the configured formatter (ruff format, etc.).

### Module Organization

- Keep related functionality grouped together in logical modules
- Maintain clear separation of concerns between modules
- Use `__init__.py` to define clean public APIs
- Avoid circular dependencies

### ProviderKit Integration

- **providerkit is an installed package**: Always use standard Python imports from `providerkit`
- **No path manipulation**: Never manipulate `sys.path` or use file paths to import providerkit modules
- **Direct imports only**: Use `from providerkit import ProviderBase` or `from providerkit.helpers import ...`
- **Standard library imports**: Use `importlib.import_module()` from the standard library if needed for dynamic imports
- **Works everywhere**: Since providerkit is installed in the virtual environment, imports work consistently across all projects

### Django Integration

- **Django models**: Define Django models for organization data (Organization, OrganizationData, OrganizationDocument, OrganizationEvent)
- **Django admin**: Provide Django admin interfaces for organization models
- **OrganizationAtlas integration**: Use OrganizationAtlas providers for data lookup and enrichment
- **Virtual querysets**: Use virtual querysets for provider-based data access
- **Configuration**: Use environment variables for provider configuration

### Organization Format Standardization

- **Consistent fields**: All providers must return organizations in the standardized format defined by `ORGANIZATIONATLAS_SEARCH_ORGANIZATION_FIELDS`
- **Field mapping**: Each provider should map its native response format to the standard organization format
- **Missing fields**: Use `None` or empty strings for missing optional fields, never omit required fields
- **Data types**: Store organization data with appropriate types and precision

### Error Handling

- Always handle errors gracefully
- Provide clear, actionable error messages
- Use appropriate exception types
- Document exceptions in docstrings
- Handle API rate limits and failures with proper retry logic when appropriate
- Support provider fallback mechanisms for resilience

### Configuration and Secrets

- Never hardcode API keys, credentials, or sensitive information
- Use environment variables or configuration files for settings
- Provide clear documentation on required configuration
- Use provider-specific configuration prefixes (e.g., `INSEE_`, `INPI_`, `ENTDATAGOUV_`, etc.)

### Versioning

- Follow semantic versioning (SemVer)
- Update version numbers appropriately for changes
- Document breaking changes clearly

