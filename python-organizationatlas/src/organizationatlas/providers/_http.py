"""Ask a source over the web."""

from __future__ import annotations

import os
from collections.abc import Mapping

from providerkit.api import ApiError, Client
from providerkit.api.description import Authentication

# Some sites refuse a client that does not say what it is.
_USER_AGENT = "python-organizationatlas (https://github.com/octolo/python-organizationatlas)"


def ask(url: str, params: Mapping[str, str] | None = None, *, accept: str = "*/*") -> bytes:
    """Return the answer of an address. Raises ``ApiError`` when there is none.

    ``ORGANIZATIONATLAS_USER_AGENT`` names the project that asks.
    """
    agent = os.environ.get("ORGANIZATIONATLAS_USER_AGENT") or _USER_AGENT
    with Client(Authentication(), headers={"User-Agent": agent, "Accept": accept}) as client:
        answer = client.get(url, params)
    if answer.status >= 400:
        start = answer.content[:300].decode("utf-8", "replace").strip()
        raise ApiError(f"{url}: HTTP {answer.status}. {start}")
    return answer.content
