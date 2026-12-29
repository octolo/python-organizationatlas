"""Providers whose services are described in a JSON file."""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from providerkit.api import ApiProvider

from . import OrganizationAtlasProvider

# Some sites refuse a client that does not say what it is.
_USER_AGENT = "python-organizationatlas (https://github.com/octolo/python-organizationatlas)"


@cache
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class OrganizationAtlasApiProvider(OrganizationAtlasProvider, ApiProvider):
    """Provider described by ``description_file``.

    ``ORGANIZATIONATLAS_USER_AGENT`` names the project that asks. What a service returns
    beyond the fields of OrganizationAtlas is kept in ``metadata``.
    """

    abstract = True
    config_keys = list(ApiProvider.config_keys)
    description_file: Path | None = None

    def __init__(self, **kwargs: Any) -> None:
        if kwargs.get("config") is None and self.description_file is not None:
            config = json.loads(_read(self.description_file))
            agent = os.environ.get("ORGANIZATIONATLAS_USER_AGENT") or _USER_AGENT
            config["headers"] = {"User-Agent": agent, **config.get("headers", {})}
            kwargs["config"] = config
        super().__init__(**kwargs)

    def run_service(self, name: str, *args: Any, **kwargs: Any) -> Any:
        rows = super().run_service(name, *args, **kwargs)
        known = (type(self).services_cfg.get(name) or {}).get("fields")
        if not known or not isinstance(rows, list):
            return rows
        return [_with_metadata(row, known) for row in rows]


def _with_metadata(row: dict[str, Any], known: Any) -> dict[str, Any]:
    extra = {key: value for key, value in row.items() if key not in known and value not in (None, "", [], {})}
    if not extra:
        return row
    kept = {key: value for key, value in row.items() if key in known}
    return {**kept, "metadata": {**extra, **(row.get("metadata") or {})}}
