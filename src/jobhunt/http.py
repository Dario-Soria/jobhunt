"""Cliente HTTP con rate limit por host, reintentos y caché ETag en disco."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) jobhunt/0.1 (personal job search agent)"

# Intervalo mínimo entre requests por host (segundos).
HOST_MIN_INTERVAL = {
    "api.lever.co": 1.0,          # Lever pide <= 1 req/s
    "remoteok.com": 2.0,
    "hn.algolia.com": 0.2,
    "www.getonbrd.com": 1.0,
    "himalayas.app": 1.0,
    "www.ycombinator.com": 1.0,
    "www.linkedin.com": 4.0,      # página pública de un aviso: con pedidos seguidos responde 429
}
DEFAULT_INTERVAL = 0.3


class Http:
    def __init__(self, cache_dir: Optional[Path] = None, timeout: float = 30.0, transport: httpx.BaseTransport | None = None):
        self.client = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en-US,en;q=0.8"},
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
        )
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        interval = HOST_MIN_INTERVAL.get(host, DEFAULT_INTERVAL)
        with self._lock:
            wait = self._last.get(host, 0) + interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def _cache_file(self, method: str, url: str, body: Any) -> Optional[Path]:
        if not self.cache_dir:
            return None
        key = hashlib.sha256(f"{method} {url} {json.dumps(body, sort_keys=True) if body else ''}".encode()).hexdigest()
        return self.cache_dir / f"{key}.json"

    def request(self, method: str, url: str, *, json_body: Any = None, retries: int = 2, **kw) -> httpx.Response:
        cache = self._cache_file(method, url, json_body) if method == "GET" else None
        headers = dict(kw.pop("headers", {}) or {})
        cached = None
        if cache and cache.exists():
            try:
                cached = json.loads(cache.read_text(encoding="utf-8"))
                if cached.get("etag"):
                    headers["If-None-Match"] = cached["etag"]
                if cached.get("last_modified"):
                    headers["If-Modified-Since"] = cached["last_modified"]
            except (OSError, ValueError):
                cached = None
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            self._throttle(url)
            try:
                r = self.client.request(method, url, json=json_body, headers=headers, **kw)
            except httpx.TransportError as e:
                last_exc = e
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 304 and cached:
                return httpx.Response(200, content=cached["body"].encode("utf-8"), headers={"content-type": cached.get("ct", "")}, request=r.request)
            if r.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                retry_after = r.headers.get("retry-after")
                time.sleep(min(float(retry_after), 30) if retry_after and retry_after.isdigit() else 2.0 * (attempt + 1))
                continue
            if cache and r.status_code == 200 and (r.headers.get("etag") or r.headers.get("last-modified")):
                try:
                    cache.write_text(
                        json.dumps({"etag": r.headers.get("etag"), "last_modified": r.headers.get("last-modified"), "ct": r.headers.get("content-type", ""), "body": r.text}),
                        encoding="utf-8",
                    )
                except OSError:
                    pass
            return r
        raise last_exc or RuntimeError(f"fallo HTTP en {url}")

    def get(self, url: str, **kw) -> httpx.Response:
        return self.request("GET", url, **kw)

    def get_json(self, url: str, **kw) -> Any:
        r = self.get(url, **kw)
        r.raise_for_status()
        return r.json()

    def get_text(self, url: str, **kw) -> str:
        r = self.get(url, **kw)
        r.raise_for_status()
        return r.text

    def close(self) -> None:
        self.client.close()
