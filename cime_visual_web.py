"""Busca visual opcional por páginas que contêm a mesma imagem."""
import html
import re
from urllib.parse import unquote, urlparse
import requests


def catalog_candidate(page):
    """Extrai uma hipótese de título de páginas de catálogos conhecidos."""
    url = urlparse(str(page.get("url") or ""))
    host = (url.hostname or "").lower().removeprefix("www.")
    parts = [unquote(p) for p in url.path.split("/") if p]
    category = ""
    title = ""
    if host == "myanimelist.net" and len(parts) >= 3 and parts[0] == "anime":
        title = parts[2].replace("_", " ")
        category = "Anime"
    elif host in ("themoviedb.org", "themoviedb.com") and len(parts) >= 2 and parts[0] in ("movie", "tv"):
        title = re.sub(r"^\d+-?", "", parts[1]).replace("-", " ")
        category = "Filme" if parts[0] == "movie" else "Série"
    elif host == "imdb.com" and len(parts) >= 2 and parts[0] == "title":
        title = html.unescape(re.sub(r"<[^>]+>", "", str(page.get("pageTitle") or "")))
        title = re.sub(r"\s*[-|–]\s*IMDb.*$", "", title, flags=re.I)
        title = re.sub(r"\s*\((?:\d{4}(?:[–-].*)?|TV Series.*|TV Mini Series.*|TV Movie.*)\)\s*$", "", title, flags=re.I)
    if not title or len(title) > 160:
        return None
    return {"title": title.strip(), "category": category, "url": str(page.get("url") or "")}


def web_visual_candidates(image_bytes, api_key):
    """Envia a imagem ao Cloud Vision somente quando configurado."""
    if not api_key:
        return []
    import base64
    try:
        response = requests.post(
            "https://vision.googleapis.com/v1/images:annotate",
            headers={"X-Goog-Api-Key": api_key},
            json={"requests": [{"image": {"content": base64.b64encode(image_bytes).decode("ascii")},
                                "features": [{"type": "WEB_DETECTION", "maxResults": 12}]}]},
            timeout=(3, 10),
        )
        response.raise_for_status()
        result = (response.json().get("responses") or [{}])[0].get("webDetection") or {}
        pages = result.get("pagesWithMatchingImages") or []
        pages = sorted(pages, key=lambda p: bool(p.get("fullMatchingImages")), reverse=True)
        candidates, seen = [], set()
        for page in pages:
            candidate = catalog_candidate(page)
            if not candidate:
                continue
            key = candidate["title"].casefold()
            if key in seen:
                continue
            seen.add(key)
            candidate["full_match"] = bool(page.get("fullMatchingImages"))
            candidates.append(candidate)
            if len(candidates) >= 4:
                break
        return candidates
    except (requests.RequestException, ValueError, TypeError, KeyError):
        return []
