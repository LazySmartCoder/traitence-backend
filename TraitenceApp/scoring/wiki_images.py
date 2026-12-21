from __future__ import annotations

from typing import Any
from urllib.parse import quote

import requests

_API = "https://en.wikipedia.org/w/api.php"
_HEADERS = {"User-Agent": "Traitence/1.0 (https://traitence.me)"}
_CACHE: dict[str, str | None] = {}
_VERIFY_CACHE: dict[str, dict[str, Any] | None] = {}
_SEARCH_CACHE: dict[str, dict[str, Any] | None] = {}


def _get(params: dict[str, Any]) -> dict[str, Any] | None:
    try:
        response = requests.get(_API, params=params, headers=_HEADERS, timeout=8)
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, dict) else None
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def _page_details(page: dict[str, Any], fallback_title: str) -> dict[str, Any] | None:
    if page.get("missing"):
        return None
    image_url = (page.get("thumbnail") or {}).get("source")
    if not image_url:
        return None
    title = str(page.get("title") or fallback_title).strip()
    return {
        "title": title,
        "image_url": image_url,
        "page_url": page.get("fullurl") or f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}",
    }


def search_wikipedia_page(query: str) -> dict[str, Any] | None:
    """Find a Wikipedia page the way a user would search Wikipedia.

    ``query`` can be a partial or descriptive name (for example ``Einstein`` or
    ``memory``) rather than an exact page title. The first result with a lead
    image is returned.
    """
    key = (query or "").strip()
    if not key:
        return None
    if key in _SEARCH_CACHE:
        cached = _SEARCH_CACHE[key]
        return dict(cached) if cached else None

    payload = _get(
        {
            "action": "query",
            "generator": "search",
            "gsrsearch": key,
            "gsrnamespace": 0,
            "gsrlimit": 5,
            "prop": "pageimages|info",
            "piprop": "thumbnail|name",
            "pithumbsize": 500,
            "pilicense": "free",
            "inprop": "url",
            "formatversion": 2,
            "format": "json",
        }
    )
    pages = ((payload or {}).get("query") or {}).get("pages") or []
    pages = sorted(
        (page for page in pages if isinstance(page, dict)),
        key=lambda page: page.get("index", 999),
    )
    result: dict[str, Any] | None = None
    for page in pages:
        if not isinstance(page, dict):
            continue
        details = _page_details(page, key)
        if details:
            result = details
            break

    _SEARCH_CACHE[key] = dict(result) if result else None
    return dict(result) if result else None


def verify_wikipedia_page(name: str) -> dict[str, Any] | None:
    """Resolve a name to a Wikipedia page with a lead photo.

    Exact-title lookup is tried first; a normal Wikipedia search is used when
    the supplied name is not itself a page title.
    """
    key = (name or "").strip()
    if not key:
        return None
    if key in _VERIFY_CACHE:
        cached = _VERIFY_CACHE[key]
        return dict(cached) if cached else None

    result: dict[str, Any] | None = None
    payload = _get(
        {
            "action": "query",
            "titles": key,
            "prop": "pageimages|info",
            "piprop": "thumbnail|name",
            "pithumbsize": 500,
            "pilicense": "free",
            "inprop": "url",
            "redirects": 1,
            "formatversion": 2,
            "format": "json",
        }
    )
    for page in ((payload or {}).get("query") or {}).get("pages") or []:
        if not isinstance(page, dict):
            continue
        details = _page_details(page, key)
        if details:
            result = details
            break

    if not result:
        result = search_wikipedia_page(key)

    _VERIFY_CACHE[key] = dict(result) if result else None
    return dict(result) if result else None


def fetch_wikipedia_image_url(name: str) -> str | None:
    key = (name or "").strip()
    if not key:
        return None
    if key in _CACHE:
        return _CACHE[key]

    titles = [key]
    if key.lower().startswith("the "):
        titles.append(key[4:])
    for suffix in (" (archetype)", " (symbol)", " (concept)"):
        if not any(suffix in title.lower() for title in titles):
            titles.append(key + suffix)

    result: str | None = None
    for title in titles:
        payload = _get(
            {
                "action": "query",
                "titles": title,
                "prop": "pageimages",
                "piprop": "thumbnail|name",
                "pithumbsize": 500,
                "pilicense": "free",
                "redirects": 1,
                "formatversion": 2,
                "format": "json",
            }
        )
        for page in ((payload or {}).get("query") or {}).get("pages") or []:
            if not isinstance(page, dict):
                continue
            url = (page.get("thumbnail") or {}).get("source")
            if url:
                result = url
                break
        if result:
            break

    if not result:
        found = search_wikipedia_page(key)
        result = found.get("image_url") if found else None

    _CACHE[key] = result
    return result


def build_media_urls(
    archetype: dict[str, Any] | None,
    figure: dict[str, Any] | None,
) -> dict[str, Any]:
    media: dict[str, Any] = {}
    if archetype:
        media["archetype"] = {
            "id": archetype.get("id"),
            "name": archetype.get("name"),
            "image_url": fetch_wikipedia_image_url(
                str(archetype.get("image_search") or archetype.get("image_query") or archetype.get("name") or "")
            ),
        }
    if figure:
        media["historical_figure"] = {
            "id": figure.get("id"),
            "name": figure.get("name"),
            "image_url": fetch_wikipedia_image_url(str(figure.get("image_search") or figure.get("name") or "")),
        }
    return media
