"""Classify requests by their effects on the durable Cime data."""

# These POST routes query external catalogs or analyze an image without
# modifying the user's library. Unknown routes remain writes by default.
_READ_POSTS = frozenset({
    "/api/anime/catalog-batch",
    "/api/anime/search",
    "/api/vision/analyze",
    "/api/vision/identify",
})
_GET_WRITES = frozenset({
    "/api/auth/status",
    "/api/bootstrap",
    "/api/library/enrich",
    "/api/library/covers",
    "/api/import/history/consolidate",
    "/oauth/google/start",
    "/oauth/google/callback",
    "/api/google_oauth_callback",
    "/api/google_oauth_callback.py",
})


def is_write_request(method: str, path: str) -> bool:
    method = str(method).upper().removeprefix("DO_")
    path = str(path).rstrip("/") or "/"
    if method == "GET":
        return path in _GET_WRITES
    if method == "POST" and path in _READ_POSTS:
        return False
    return method in {"POST", "PUT", "DELETE", "PATCH"}
