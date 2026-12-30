"""Accounts of people on social networks, as sources write them."""

from __future__ import annotations

import re

#: Address of an account, by network.
_PAGES = {
    "twitter": "https://x.com/{}",
    "facebook": "https://www.facebook.com/{}",
    "instagram": "https://www.instagram.com/{}/",
    "linkedin": "https://www.linkedin.com/in/{}/",
    "youtube": "https://www.youtube.com/channel/{}",
    "tiktok": "https://www.tiktok.com/@{}",
    "bluesky": "https://bsky.app/profile/{}",
}
NETWORKS = frozenset({*_PAGES, "mastodon"})
_NAME = re.compile(r"[\w.%-]+")
_NUMBERED = re.compile(r"profile\.php\?id=\d+")
_MASTODON = re.compile(r"@?([\w.-]+)@([\w-]+(?:\.[\w-]+)+)")


def account(network: str, written: str) -> tuple[str, str | None]:
    """Return the name of an account and its address.

    What does not look like the name of an account, such as a full name with spaces, is kept as it is
    written, without an address.
    """
    written = written.strip()
    if network == "mastodon":
        found = _MASTODON.fullmatch(written)
        return written, f"https://{found[2]}/@{found[1]}" if found else None
    name = written.rstrip("/").rpartition("/")[2]
    if not (network == "facebook" and _NUMBERED.fullmatch(name)):
        name = written.partition("?")[0].rstrip("/").rpartition("/")[2].removeprefix("@")
        if not _NAME.fullmatch(name):
            return written, None
    return name, _PAGES[network].format(name)
