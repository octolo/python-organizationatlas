"""Find logo candidates and extract visual identity colors."""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import re
import socket
from html import escape
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import unquote, urljoin, urlparse

import requests
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, UnidentifiedImageError

from ..domain import normalize_domain
from ..models.data import OrganizationAtlasData, OrganizationAtlasDataType
from ..models.reference import OrganizationAtlasReference
from ..visual_identity import VISUAL_IDENTITY_CATEGORY

IDENTITY_RESULT_LIMIT = 10
IDENTITY_SOURCE = "identity_search"
_CACHE_TTL = 5 * 60
_FETCH_TIMEOUT = 10
_HTML_LIMIT = 1_000_000
_IMAGE_LIMIT = 2_000_000
_USER_AGENT = "organizationatlas-identity/0.2"
_HEX_COLOR = 6
_VOID_TAGS = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
)
_SVG_COLOR = re.compile(
    r"""(?:fill|stroke|stop-color)\s*[:=]\s*["']?\s*(#[0-9A-Fa-f]{3,8}|rgba?\([^)]+\))""",
    re.IGNORECASE,
)
_SVG_CASE = {
    name.lower(): name
    for name in (
        "animateColor",
        "animateMotion",
        "animateTransform",
        "attributeName",
        "baseFrequency",
        "calcMode",
        "clipPath",
        "clipPathUnits",
        "diffuseConstant",
        "feBlend",
        "feColorMatrix",
        "feComponentTransfer",
        "feComposite",
        "feConvolveMatrix",
        "feDiffuseLighting",
        "feDisplacementMap",
        "feDistantLight",
        "feDropShadow",
        "feFlood",
        "feFuncA",
        "feFuncB",
        "feFuncG",
        "feFuncR",
        "feGaussianBlur",
        "feImage",
        "feMerge",
        "feMergeNode",
        "feMorphology",
        "feOffset",
        "fePointLight",
        "feSpecularLighting",
        "feSpotLight",
        "feTile",
        "feTurbulence",
        "filterUnits",
        "foreignObject",
        "gradientTransform",
        "gradientUnits",
        "kernelMatrix",
        "kernelUnitLength",
        "keySplines",
        "keyTimes",
        "lengthAdjust",
        "limitingConeAngle",
        "linearGradient",
        "markerHeight",
        "markerUnits",
        "markerWidth",
        "maskContentUnits",
        "maskUnits",
        "numOctaves",
        "pathLength",
        "patternContentUnits",
        "patternTransform",
        "patternUnits",
        "pointsAtX",
        "pointsAtY",
        "pointsAtZ",
        "preserveAspectRatio",
        "primitiveUnits",
        "radialGradient",
        "refX",
        "refY",
        "repeatCount",
        "repeatDur",
        "requiredExtensions",
        "requiredFeatures",
        "specularConstant",
        "specularExponent",
        "spreadMethod",
        "startOffset",
        "stdDeviation",
        "surfaceScale",
        "systemLanguage",
        "tableValues",
        "targetX",
        "targetY",
        "textLength",
        "textPath",
        "viewBox",
        "xChannelSelector",
        "yChannelSelector",
        "zoomAndPan",
    )
}


def _collect_identity_images(ranked: list[dict]) -> tuple:
    logo = None
    favicon = None
    logo_bytes = None
    favicon_bytes = None
    seen = set()
    for candidate in ranked:
        image_url = candidate.get("image_url") or ""
        marker = image_url or candidate.get("svg") or ""
        if not marker or marker in seen:
            continue
        seen.add(marker)
        downloaded = _download_image(image_url) if image_url else None
        if candidate.get("kind") == "favicon":
            if favicon is None and downloaded is not None:
                favicon = candidate
                favicon_bytes = downloaded
        elif logo is None:
            logo_bytes = downloaded or _download_logo(candidate)
            if logo_bytes is None:
                continue
            logo = candidate
        if logo is not None and favicon is not None:
            break
    return logo, favicon, logo_bytes, favicon_bytes


def _identity_search_rows(logo, favicon, logo_bytes, favicon_bytes) -> list[dict]:
    primary, secondary = _identity_colors(logo_bytes, favicon_bytes)
    results: list[dict] = []
    if logo is not None:
        results.append(_identity_image_row("logo", logo, len(results) + 1))
    if favicon is not None:
        results.append(_identity_image_row("favicon", favicon, len(results) + 1))
    if primary:
        results.append(_identity_color_row("primary_color", primary, len(results) + 1))
    if secondary and secondary != primary:
        results.append(_identity_color_row("secondary_color", secondary, len(results) + 1))
    return results


def search_identity_candidates(organization, *, limit: int = IDENTITY_RESULT_LIMIT) -> list[dict]:
    """Return logo, favicon and colors found on the organization website."""
    cache_key = _cache_key(organization)
    cached = cache.get(cache_key)
    if isinstance(cached, list):
        return cached[:limit]
    website = (organization.website or "").strip()
    domain = normalize_domain(website)
    ranked = _rank_candidates(_website_candidates(website), [domain] if domain else [])
    logo, favicon, logo_bytes, favicon_bytes = _collect_identity_images(ranked)
    results = _identity_search_rows(logo, favicon, logo_bytes, favicon_bytes)
    cache.set(cache_key, results, _CACHE_TTL)
    return results[:limit]


def identity_search_warning(organization) -> str:
    """Return a warning when identity search cannot use a website."""
    if (organization.website or "").strip():
        return ""
    return "This organization has no website."


def save_identity_candidates(organization, candidates: list[dict]) -> tuple[int, int]:
    """Store selected identity rows as visual identity logo, favicon and colors."""
    created = skipped = 0
    for candidate in candidates:
        kind = candidate.get("kind") or ""
        if kind in {"logo", "favicon"}:
            content = _download_image(candidate.get("image_url") or "") or _download_logo(candidate)
            if content is None:
                skipped += 1
                continue
            try:
                _save_identity_file(
                    organization,
                    "FAVICON" if kind == "favicon" else "LOGO",
                    content,
                    candidate.get("image_url") or "",
                    main=kind == "logo",
                )
            except ValidationError:
                skipped += 1
                continue
            created += 1
            continue
        if kind in {"primary_color", "secondary_color"}:
            value = candidate.get("value") or ""
            if not value:
                skipped += 1
                continue
            try:
                _save_identity_color(
                    organization,
                    "PRIMARY_COLOR" if kind == "primary_color" else "SECONDARY_COLOR",
                    value,
                )
            except ValidationError:
                skipped += 1
                continue
            created += 1
            continue
        skipped += 1
    return created, skipped


def extract_image_colors(content: bytes) -> tuple[str, str]:
    """Return the primary and secondary hex colors of an image."""
    try:
        with Image.open(BytesIO(content)) as opened:
            opened.load()
            image = opened.convert("RGBA")
    except (UnidentifiedImageError, OSError, ValueError):
        return "", ""
    image.thumbnail((64, 64))
    opaque = Image.new("RGBA", image.size)
    opaque.paste(image, mask=image.getchannel("A"))
    quantized = opaque.convert("RGB").quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    palette = [int(value) for value in (quantized.getpalette() or [])]
    counts = sorted(quantized.getcolors() or [], reverse=True)
    colors = []
    for _count, index in counts:
        if not isinstance(index, int):
            continue
        offset = index * 3
        if offset + 2 >= len(palette):
            continue
        rgb = (palette[offset], palette[offset + 1], palette[offset + 2])
        colors.append(rgb)
    chromatic = [color for color in colors if not _is_neutral(color)]
    ordered = chromatic or colors
    if not ordered:
        return "", ""
    primary = _hex_color(ordered[0])
    secondary = _hex_color(ordered[1]) if len(ordered) > 1 else primary
    return primary, secondary


def _cache_key(organization) -> str:
    return f"organizationatlas:identity:v5:{organization.pk}"


def _identity_id(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def _identity_image_row(kind: str, candidate: dict, rank: int) -> dict:
    image_url = candidate.get("image_url") or ""
    svg = candidate.get("svg") or ""
    if svg and not image_url:
        image_url = "data:image/svg+xml;base64," + base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return {
        "identity_id": _identity_id(f"{kind}:{image_url or svg}"),
        "kind": kind,
        "image_url": image_url,
        "page_url": candidate.get("page_url") or "",
        "value": image_url,
        "rank": rank,
    }


def _identity_color_row(kind: str, value: str, rank: int) -> dict:
    return {
        "identity_id": _identity_id(f"{kind}:{value}"),
        "kind": kind,
        "image_url": "",
        "page_url": "",
        "value": value,
        "rank": rank,
    }


def _website_candidates(website: str) -> list[dict]:
    pages = _website_pages(website)
    if not pages:
        return []
    domain = normalize_domain(website)
    found = []
    seen_pages = set()
    for page_url in pages:
        html, final_url = _download_html(page_url)
        if html is None and page_url.startswith("https://"):
            html, final_url = _download_html("http://" + page_url[len("https://") :])
        base = final_url or page_url
        if base in seen_pages:
            continue
        seen_pages.add(base)
        found.append(
            {
                "image_url": urljoin(base, "/favicon.ico"),
                "page_url": base,
                "domain": domain,
                "source": "website",
                "kind": "favicon",
                "search_rank": 0,
            }
        )
        if not html:
            continue
        parser = _IdentityHTMLParser(base)
        parser.feed(html)
        parser.close()
        for item in parser.images:
            found.append(
                {
                    "image_url": item["image_url"],
                    "page_url": base,
                    "domain": domain,
                    "source": item.get("source") or "website",
                    "kind": item["kind"],
                    "priority": item.get("priority") or 0,
                    "svg": item.get("svg") or "",
                    "search_rank": 0,
                }
            )
    return found


def _website_pages(website: str) -> list[str]:
    raw = (website or "").strip()
    if not raw:
        return []
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return []
    pages = [parsed.geturl()]
    origin = f"{parsed.scheme}://{parsed.netloc}/"
    if origin.rstrip("/") != parsed.geturl().rstrip("/"):
        pages.append(origin)
    return pages


def _rank_candidates(candidates: list[dict], domains: list[str]) -> list[dict]:
    scored = []
    seen = set()
    for candidate in candidates:
        image_url = str(candidate.get("image_url") or "").strip()
        marker = image_url or str(candidate.get("svg") or "")
        if not marker or marker in seen:
            continue
        seen.add(image_url or candidate.get("svg") or "")
        scored.append((_candidate_score(candidate, domains), candidate.get("search_rank") or 0, candidate))
    scored.sort(key=lambda item: (-item[0], item[1], item[2].get("image_url") or ""))
    return [item[2] for item in scored]


def _candidate_score(candidate: dict, domains: list[str]) -> int:
    score = int(candidate.get("priority") or 0)
    image_url = candidate.get("image_url") or ""
    image_host = normalize_domain(image_url)
    page_host = normalize_domain(candidate.get("page_url") or "")
    if candidate.get("svg") or image_url.startswith("data:"):
        score += 100
    elif _host_matches(image_host, domains):
        score += 100
    if _host_matches(page_host, domains):
        score += 40
    path = urlparse(image_url).path.lower()
    if _brand_logo_filename(path):
        score += 20
    if candidate.get("source") == "website":
        score += 15
    if candidate.get("kind") == "favicon":
        score += 5
        if path.endswith((".ico", ".png")):
            score += 10
    score += max(0, 10 - int(candidate.get("search_rank") or 0))
    return score


def _host_matches(host: str, domains: list[str]) -> bool:
    return bool(host) and any(host == domain or host.endswith(f".{domain}") for domain in domains)


def _download_html(url: str) -> tuple[str | None, str]:
    response = _fetch(url, _HTML_LIMIT)
    if response is None:
        return None, url
    content, content_type, final_url = response
    if "html" not in content_type and not content.lstrip().startswith((b"<!DOCTYPE", b"<html", b"<HTML")):
        return None, final_url
    return content.decode("utf-8", errors="replace"), final_url


def _download_image(url: str) -> bytes | None:
    content = _download_logo({"image_url": url})
    if content is None or _is_svg(content, url):
        return None
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    return content


def _download_logo(candidate: dict) -> bytes | None:
    svg = candidate.get("svg") or ""
    if svg:
        return svg.encode("utf-8")
    url = candidate.get("image_url") or ""
    if url.startswith("data:"):
        return _data_url_bytes(url)
    response = _fetch(url, _IMAGE_LIMIT)
    if response is None:
        return None
    content, content_type, final_url = response
    if _is_svg(content, final_url) or "svg" in content_type:
        return content
    try:
        with Image.open(BytesIO(content)) as image:
            image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    return content


def _identity_colors(logo_bytes: bytes | None, favicon_bytes: bytes | None) -> tuple[str, str]:
    if logo_bytes and _is_svg(logo_bytes):
        colors = extract_svg_colors(logo_bytes)
        if colors[0]:
            return colors
    if logo_bytes and not _is_svg(logo_bytes):
        colors = extract_image_colors(logo_bytes)
        if colors[0]:
            return colors
    if favicon_bytes:
        return extract_image_colors(favicon_bytes)
    return "", ""


def extract_svg_colors(content: bytes) -> tuple[str, str]:
    """Return the primary and secondary hex colors declared in an SVG."""
    text = content.decode("utf-8", errors="replace")
    colors = []
    seen = set()
    for raw in _SVG_COLOR.findall(text):
        color = _normalize_color(raw)
        if not color or color in seen:
            continue
        seen.add(color)
        colors.append(color)
    chromatic = [color for color in colors if not _is_neutral(_rgb_color(color))]
    ordered = chromatic or colors
    if not ordered:
        return "", ""
    primary = ordered[0]
    secondary = ordered[1] if len(ordered) > 1 else primary
    return primary, secondary


def _fetch(url: str, limit: int) -> tuple[bytes, str, str] | None:
    if not _public_http_url(url):
        return None
    try:
        response = requests.get(
            url,
            headers={"User-Agent": _USER_AGENT},
            timeout=_FETCH_TIMEOUT,
            stream=True,
            allow_redirects=True,
        )
        response.raise_for_status()
    except requests.RequestException:
        return None
    final_url = str(response.url or url)
    if not _public_http_url(final_url):
        return None
    chunks = []
    size = 0
    try:
        for chunk in response.iter_content(64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > limit:
                return None
            chunks.append(chunk)
    except requests.RequestException:
        return None
    content_type = str(response.headers.get("Content-Type") or "").lower()
    return b"".join(chunks), content_type, final_url


def _public_http_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except OSError:
        return False
    for info in infos:
        try:
            address = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (
            address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_reserved
            or address.is_multicast
            or address.is_unspecified
        ):
            return False
    return True


def _save_identity_file(organization, code: str, content: bytes, image_url: str, *, main: bool) -> None:
    reference = _visual_identity_reference(code)
    data_type = OrganizationAtlasDataType.objects.for_reference(reference)
    filename = _image_filename(image_url, code.lower(), content)
    row = OrganizationAtlasData(
        organization=organization,
        data_type=data_type,
        source=IDENTITY_SOURCE,
        country_code=organization.country_code,
        main=main,
        metadata={"image_url": image_url},
    )
    row.file.save(filename, ContentFile(content), save=False)
    with transaction.atomic():
        row.clean()
        row.save()
        row.reference.add(reference)


def _save_identity_color(organization, code: str, value: str) -> None:
    color = (value or "").strip().upper()
    if not _is_hex_color(color):
        return
    reference = _visual_identity_reference(code)
    data_type = OrganizationAtlasDataType.objects.for_reference(reference)
    row = OrganizationAtlasData(
        organization=organization,
        data_type=data_type,
        value=color,
        source=IDENTITY_SOURCE,
        country_code=organization.country_code,
        main=True,
    )
    row.clean()
    row.save()
    row.reference.add(reference)


def _visual_identity_reference(code: str) -> OrganizationAtlasReference:
    return OrganizationAtlasReference.objects.get(
        category__name=VISUAL_IDENTITY_CATEGORY,
        code=code,
    )


def _image_filename(image_url: str, prefix: str, content: bytes | None = None) -> str:
    if content is not None and _is_svg(content, image_url):
        return f"{prefix}.svg"
    if image_url.startswith("data:"):
        return f"{prefix}.png"
    path = urlparse(image_url).path
    name = path.rsplit("/", 1)[-1] if path else ""
    if "." not in name:
        return f"{prefix}.png"
    return name[:80]


def _hex_color(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _is_hex_color(value: str) -> bool:
    if len(value) != _HEX_COLOR + 1 or not value.startswith("#"):
        return False
    try:
        int(value[1:], 16)
    except ValueError:
        return False
    return True


def _brand_logo_filename(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].split("?", 1)[0]
    stem = name.rsplit(".", 1)[0]
    return stem == "logo" or stem.startswith(("logo-", "logo_"))


def _is_svg(content: bytes, url: str = "") -> bool:
    path = urlparse(url).path.lower()
    head = content.lstrip()[:200].lower()
    return path.endswith(".svg") or head.startswith(b"<svg") or b"<svg" in head


def _data_url_bytes(url: str) -> bytes | None:
    header, separator, payload = url.partition(",")
    if not separator:
        return None
    try:
        if ";base64" in header:
            return base64.b64decode(payload)
        return unquote(payload).encode("utf-8")
    except (ValueError, TypeError):
        return None


def _normalize_color(value: str) -> str:
    raw = (value or "").strip()
    if raw.startswith("#"):
        hex_value = raw[1:]
        if len(hex_value) == 3:
            hex_value = "".join(char * 2 for char in hex_value)
        if len(hex_value) >= 6:
            return f"#{hex_value[:6].upper()}"
        return ""
    match = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", raw, flags=re.IGNORECASE)
    if not match:
        return ""
    return _hex_color((int(match.group(1)), int(match.group(2)), int(match.group(3))))


def _rgb_color(value: str) -> tuple[int, int, int]:
    hex_value = value.lstrip("#")
    return int(hex_value[0:2], 16), int(hex_value[2:4], 16), int(hex_value[4:6], 16)


def _svg_name(name: str) -> str:
    return _SVG_CASE.get(name.lower(), name)


def _is_neutral(rgb: tuple[int, int, int]) -> bool:
    red, green, blue = rgb
    if max(rgb) - min(rgb) < 18:
        return True
    if red > 240 and green > 240 and blue > 240:
        return True
    if red < 15 and green < 15 and blue < 15:
        return True
    return False


class _IdentityHTMLParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.images: list[dict] = []
        self._stack: list[str] = []
        self._svg_parts: list[str] | None = None
        self._svg_priority = 0
        self._in_ld = False
        self._ld_parts: list[str] = []

    def _handle_link_tag(self, tag, values: dict) -> None:
        if tag != "link":
            return
        rel = values.get("rel", "").lower()
        href = values.get("href", "")
        if href and "icon" in rel:
            kind = "logo" if "apple-touch-icon" in rel else "favicon"
            priority = 60 if kind == "logo" else 0
            self._add_image(urljoin(self.base_url, href), kind, priority)

    def _handle_meta_tag(self, tag, values: dict) -> None:
        if tag != "meta":
            return
        prop = (values.get("property") or values.get("name") or "").lower()
        content = values.get("content", "")
        if prop in {"og:image", "twitter:image"} and content:
            self._add_image(urljoin(self.base_url, content), "logo", 20)

    def _handle_img_tag(self, tag, values: dict, marker: str) -> None:
        if tag != "img":
            return
        src = values.get("src", "")
        if src and self._is_logo_image(values):
            self._add_image(urljoin(self.base_url, src), "logo", self._logo_priority(marker))

    def _start_svg_if_needed(self, tag, attrs, marker: str) -> bool:
        if tag != "svg" or not self._in_logo_context():
            return False
        self._svg_parts = [self._serialize_start(tag, attrs)]
        self._svg_priority = self._logo_priority(marker)
        return True

    def handle_starttag(self, tag, attrs):
        values = {key.lower(): value or "" for key, value in attrs}
        marker = " ".join([values.get("class", ""), values.get("id", ""), tag]).lower()
        if tag not in _VOID_TAGS:
            self._stack.append(marker)
        if tag == "script" and "ld+json" in values.get("type", "").lower():
            self._in_ld = True
            self._ld_parts = []
        self._handle_link_tag(tag, values)
        self._handle_meta_tag(tag, values)
        self._handle_img_tag(tag, values, marker)
        if self._start_svg_if_needed(tag, attrs, marker):
            return
        if self._svg_parts is not None:
            self._svg_parts.append(self._serialize_start(tag, attrs))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self._svg_parts is not None:
            self._svg_parts.append(f"</{_svg_name(tag)}>")
            if tag == "svg":
                svg = "".join(self._svg_parts)
                self.images.append(
                    {
                        "image_url": "",
                        "kind": "logo",
                        "priority": self._svg_priority,
                        "svg": svg,
                        "source": "website",
                    }
                )
                self._svg_parts = None
        if tag == "script" and self._in_ld:
            self._read_json_ld("".join(self._ld_parts))
            self._in_ld = False
            self._ld_parts = []
        if tag not in _VOID_TAGS and self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._svg_parts is not None:
            self._svg_parts.append(escape(data))
        if self._in_ld:
            self._ld_parts.append(data)

    def _add_image(self, image_url: str, kind: str, priority: int) -> None:
        self.images.append(
            {
                "image_url": image_url,
                "kind": kind,
                "priority": priority,
                "source": "website",
            }
        )

    def _is_logo_image(self, values: dict) -> bool:
        path = urlparse(values.get("src", "")).path
        blob = " ".join([values.get("alt", ""), values.get("class", ""), values.get("id", "")]).lower()
        return self._in_logo_context() or "logo" in blob or _brand_logo_filename(path)

    def _in_logo_context(self) -> bool:
        return any("logo" in item and "logo-arrow" not in item for item in self._stack)

    def _logo_priority(self, marker: str = "") -> int:
        context = " ".join([*self._stack, marker])
        if "footer" in context:
            return 50
        if any(token in context for token in ("header", "nav", "navbar", "navigation")):
            return 90
        return 70

    def _serialize_start(self, tag, attrs) -> str:
        rendered = "".join(
            f' {_svg_name(key)}="{escape(value, quote=True)}"' if value is not None else f" {_svg_name(key)}"
            for key, value in attrs
        )
        return f"<{_svg_name(tag)}{rendered}>"

    def _read_json_ld(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return
        for item in payload if isinstance(payload, list) else [payload]:
            if not isinstance(item, dict):
                continue
            logo = item.get("logo")
            url = logo.get("url") if isinstance(logo, dict) else logo
            if isinstance(url, str) and url:
                self._add_image(urljoin(self.base_url, url), "logo", 40)
