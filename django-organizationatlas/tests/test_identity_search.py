import base64
from io import BytesIO
from unittest.mock import Mock, patch

import pytest
from PIL import Image
from django.contrib.auth.models import Permission, User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from django_organizationatlas.models import OrganizationAtlasData, OrganizationAtlasOrganization
from django_organizationatlas.services.identity import (
    extract_image_colors,
    extract_svg_colors,
    save_identity_candidates,
    search_identity_candidates,
)


def _organization(**kwargs):
    values = {
        "denomination": "Boursorama",
        "code": "351058151",
        "source": "insee",
        "country_code": "FR",
        "website": "https://www.boursorama.com",
    }
    values.update(kwargs)
    return OrganizationAtlasOrganization.objects.create(**values)


def _client():
    user = User.objects.create_superuser("ada", "ada@example.com", "password")
    client = Client()
    client.force_login(user)
    return client


def _url(name, organization):
    return reverse(
        f"admin:django_organizationatlas_organizationatlasorganization_{name}",
        args=[organization.pk],
    )


def _png(color, size=(8, 8)):
    content = BytesIO()
    Image.new("RGB", size, color).save(content, format="PNG")
    return content.getvalue()


def _two_color_png():
    image = Image.new("RGB", (8, 8), (220, 20, 20))
    for x in range(4, 8):
        for y in range(8):
            image.putpixel((x, y), (20, 40, 200))
    content = BytesIO()
    image.save(content, format="PNG")
    return content.getvalue()


def _public_addrinfo(*_args, **_kwargs):
    return [(None, None, None, None, ("1.1.1.1", 0))]


def _response(content, content_type, url):
    response = Mock()
    response.url = url
    response.headers = {"Content-Type": content_type}
    response.iter_content.return_value = [content]
    response.raise_for_status.return_value = None
    return response


def _identity_rows():
    return [
        {
            "identity_id": "logo1",
            "kind": "logo",
            "image_url": "https://www.boursorama.com/logo.png",
            "page_url": "https://www.boursorama.com/",
            "value": "https://www.boursorama.com/logo.png",
            "rank": 1,
        },
        {
            "identity_id": "favicon1",
            "kind": "favicon",
            "image_url": "https://www.boursorama.com/favicon.png",
            "page_url": "https://www.boursorama.com/",
            "value": "https://www.boursorama.com/favicon.png",
            "rank": 2,
        },
        {
            "identity_id": "primary1",
            "kind": "primary_color",
            "image_url": "",
            "page_url": "",
            "value": "#DC1414",
            "rank": 3,
        },
        {
            "identity_id": "secondary1",
            "kind": "secondary_color",
            "image_url": "",
            "page_url": "",
            "value": "#1428C8",
            "rank": 4,
        },
    ]


@pytest.fixture(autouse=True)
def _clear_identity_cache():
    cache.clear()
    yield
    cache.clear()


def test_extract_image_colors_returns_primary_and_secondary():
    primary, secondary = extract_image_colors(_two_color_png())

    assert primary in {"#DC1414", "#1428C8"}
    assert secondary in {"#DC1414", "#1428C8"}
    assert primary != secondary


def test_extract_svg_colors_returns_declared_brand_color():
    svg = b'<svg><path fill="#ff008c" d="M0 0h1v1z"/></svg>'

    assert extract_svg_colors(svg) == ("#FF008C", "#FF008C")


@pytest.mark.django_db
def test_search_identity_returns_logo_favicon_and_colors():
    organization = _organization()
    logo = _two_color_png()
    favicon = _png((10, 80, 10))
    homepage = (
        b"<html><head>"
        b'<link rel="icon" href="/favicon.png">'
        b'<meta property="og:image" content="https://www.boursorama.com/logo.png">'
        b"</head><body>"
        b'<img src="/assets/logo.png" alt="Logo">'
        b"</body></html>"
    )

    def fake_get(url, **_kwargs):
        if url.endswith("/favicon.ico") or url.endswith("/favicon.png"):
            return _response(favicon, "image/png", url)
        if url.rstrip("/").endswith("boursorama.com"):
            return _response(homepage, "text/html", "https://www.boursorama.com/")
        return _response(logo, "image/png", url)

    with (
        patch("django_organizationatlas.services.identity.socket.getaddrinfo", side_effect=_public_addrinfo),
        patch("django_organizationatlas.services.identity.requests.get", side_effect=fake_get),
    ):
        results = search_identity_candidates(organization)

    assert [row["kind"] for row in results] == ["logo", "favicon", "primary_color", "secondary_color"]
    assert "boursorama.com" in results[0]["image_url"]
    assert "favicon" in results[1]["image_url"]
    assert results[2]["value"].startswith("#")
    assert results[3]["value"].startswith("#")


@pytest.mark.django_db
def test_search_identity_prefers_header_logo_over_unrelated_product_logo():
    organization = _organization(website="https://www.boursobank.com")
    favicon = _png((10, 80, 10))
    product_logo = _png((20, 180, 40))
    homepage = (
        b"<html><body>"
        b'<header class="c-navigation-bar">'
        b'<svg class="c-navigation-bar__logo" viewBox="0 0 10 10">'
        b'<path fill="#ff008c" d="M0 0h10v10z"/>'
        b"</svg>"
        b"</header>"
        b'<img alt="" src="https://www.boursorama.com/content/branding/the-corner-logo-90x90.png">'
        b'<footer><img class="c-footer__logo" src="/logo-bourso-white.svg" alt=""></footer>'
        b'<link rel="icon" href="/favicon.png">'
        b"</body></html>"
    )

    def fake_get(url, **_kwargs):
        if url.endswith("/favicon.ico") or url.endswith("/favicon.png"):
            return _response(favicon, "image/png", url)
        if "the-corner-logo" in url:
            return _response(product_logo, "image/png", url)
        if url.rstrip("/").endswith("boursobank.com"):
            return _response(homepage, "text/html", "https://www.boursobank.com/")
        return _response(product_logo, "image/png", url)

    with (
        patch("django_organizationatlas.services.identity.socket.getaddrinfo", side_effect=_public_addrinfo),
        patch("django_organizationatlas.services.identity.requests.get", side_effect=fake_get),
    ):
        results = search_identity_candidates(organization)

    assert [row["kind"] for row in results] == ["logo", "favicon", "primary_color"]
    assert results[0]["image_url"].startswith("data:image/svg+xml;base64,")
    svg = base64.b64decode(results[0]["image_url"].split(",", 1)[1]).decode()
    assert 'viewBox="0 0 10 10"' in svg
    assert "the-corner-logo" not in results[0]["image_url"]
    assert results[2]["value"] == "#FF008C"


@pytest.mark.django_db
def test_search_identity_returns_nothing_without_a_website():
    organization = _organization(website="")

    assert search_identity_candidates(organization) == []

    html = _client().get(_url("search_identity", organization)).content.decode()
    assert "This organization has no website." in html


@pytest.mark.django_db
def test_search_identity_list_shows_simple_identity_rows():
    organization = _organization()
    client = _client()
    change = client.get(_url("change", organization)).content.decode()
    assert _url("search_identity", organization) in change
    assert "Search identity" in change

    with (
        patch(
            "django_organizationatlas.admin.organization.search_identity_candidates",
            return_value=_identity_rows(),
        ),
        patch(
            "django_organizationatlas.admin.organization.identity_search_warning",
            return_value="",
        ),
    ):
        response = client.get(_url("search_identity", organization))

    html = response.content.decode()
    assert response.status_code == 200
    assert html.index("Logo") < html.index("Favicon") < html.index("Primary color") < html.index("Secondary color")
    assert "https://www.boursorama.com/logo.png" in html
    assert "https://www.boursorama.com/favicon.png" in html
    assert "max-width:240px" in html
    assert "#DC1414" in html
    assert "#1428C8" in html
    assert "Save selected" in html
    assert 'name="_selected_action"' in html
    assert 'value="logo1"' in html


@pytest.mark.django_db
def test_search_identity_saves_selected_identity_rows(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    client = _client()
    logo = _png((200, 10, 10))

    def fake_get(url, **_kwargs):
        return _response(logo, "image/png", url)

    with (
        patch(
            "django_organizationatlas.admin.organization.search_identity_candidates",
            return_value=_identity_rows(),
        ),
        patch("django_organizationatlas.services.identity.socket.getaddrinfo", side_effect=_public_addrinfo),
        patch("django_organizationatlas.services.identity.requests.get", side_effect=fake_get),
    ):
        response = client.post(
            _url("search_identity", organization),
            {
                "action": "save_selected_identity_candidates",
                "_selected_action": ["logo1", "favicon1", "primary1", "secondary1"],
            },
        )

    assert response.status_code == 302
    logo_row = OrganizationAtlasData.objects.get(data_type__data_type="visual_identity_logo")
    favicon_row = OrganizationAtlasData.objects.get(data_type__data_type="visual_identity_favicon")
    primary = OrganizationAtlasData.objects.get(data_type__data_type="visual_identity_primary_color")
    secondary = OrganizationAtlasData.objects.get(data_type__data_type="visual_identity_secondary_color")
    assert logo_row.main is True
    assert logo_row.source == "identity_search"
    assert logo_row.file
    assert favicon_row.file
    assert primary.value == "#DC1414"
    assert secondary.value == "#1428C8"
    assert logo_row.reference.filter(code="LOGO").exists()


@pytest.mark.django_db
def test_view_only_user_cannot_search_identity():
    organization = _organization()
    user = User.objects.create_user("reader", "reader@example.com", "password", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="view_organizationatlasorganization"),
    )
    client = Client()
    client.force_login(user)

    response = client.get(_url("search_identity", organization))

    assert response.status_code == 403


@pytest.mark.django_db
def test_save_identity_candidates_stores_svg_logo(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization(website="https://www.boursobank.com")
    svg = '<svg viewBox="0 0 10 10"><path fill="#ff008c" d="M0 0h10v10z"/></svg>'
    image_url = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()

    created, skipped = save_identity_candidates(
        organization,
        [
            {
                "identity_id": "logo-svg",
                "image_url": image_url,
                "kind": "logo",
                "value": image_url,
            }
        ],
    )

    row = OrganizationAtlasData.objects.get(data_type__data_type="visual_identity_logo")
    assert created == 1
    assert skipped == 0
    assert row.file.name.endswith("logo.svg")
    row.file.open("rb")
    stored = row.file.read()
    row.file.close()
    assert b"<svg" in stored
    row.full_clean()


@pytest.mark.django_db
def test_save_identity_candidates_skips_identical_logo_and_color(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    organization = _organization()
    logo = _png((200, 10, 10))

    def fake_get(url, **_kwargs):
        return _response(logo, "image/png", url)

    candidates = [
        {
            "identity_id": "logo1",
            "kind": "logo",
            "image_url": "https://www.boursorama.com/logo.png",
            "value": "https://www.boursorama.com/logo.png",
        },
        {
            "identity_id": "primary1",
            "kind": "primary_color",
            "image_url": "",
            "value": "#DC1414",
        },
    ]
    with (
        patch("django_organizationatlas.services.identity.socket.getaddrinfo", side_effect=_public_addrinfo),
        patch("django_organizationatlas.services.identity.requests.get", side_effect=fake_get),
    ):
        first = save_identity_candidates(organization, candidates)
        second = save_identity_candidates(organization, candidates)

    assert first == (2, 0)
    assert second == (0, 2)
    assert OrganizationAtlasData.objects.filter(data_type__data_type="visual_identity_logo").count() == 1
    assert OrganizationAtlasData.objects.filter(data_type__data_type="visual_identity_primary_color").count() == 1


@pytest.mark.django_db
def test_save_identity_candidates_skips_undownloadable_images():
    organization = _organization()
    created, skipped = save_identity_candidates(
        organization,
        [
            {
                "identity_id": "missing",
                "image_url": "https://127.0.0.1/logo.png",
                "kind": "logo",
                "value": "https://127.0.0.1/logo.png",
            }
        ],
    )

    assert created == 0
    assert skipped == 1
    assert not OrganizationAtlasData.objects.exists()
