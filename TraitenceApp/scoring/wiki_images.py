from __future__ import annotations

from typing import Any

import requests

_API = "https://en.wikipedia.org/w/api.php"
_HEADERS = {"User-Agent": "Traitence/1.0 (https://traitence.me)"}
_CACHE: dict[str, str | None] = {}


def fetch_wikipedia_image_url(name: str) -> str | None:
    key = (name or "").strip()
    if not key:
        return None
    if key in _CACHE:
        return _CACHE[key]

    titles = [key]
    if key.lower().startswith("the "):
        titles.append(key[4:])

    result: str | None = None
    for title in titles:
        params = {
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
        try:
            response = requests.get(_API, params=params, headers=_HEADERS, timeout=8)
            response.raise_for_status()
            pages = response.json().get("query", {}).get("pages", [])
            for page in pages:
                url = (page.get("thumbnail") or {}).get("source")
                if url:
                    result = url
                    break
        except (requests.RequestException, ValueError, KeyError, IndexError):
            result = None
        if result:
            break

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
            "image_url": fetch_wikipedia_image_url(str(archetype.get("name") or "")),
        }
    if figure:
        media["historical_figure"] = {
            "id": figure.get("id"),
            "name": figure.get("name"),
            "image_url": fetch_wikipedia_image_url(str(figure.get("name") or "")),
        }
    return media
