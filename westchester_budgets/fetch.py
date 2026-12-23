"""Download files, keep the raw copy, and record where each came from."""
from __future__ import annotations

import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = "westchester-budgets/0.1"
RETRY_STATUS = {429, 500, 502, 503, 504}


class Fetcher:
    """Raw files go in `raw_dir`; `sources` holds a record for each one."""

    def __init__(self, raw_dir: Path):
        self.raw_dir = Path(raw_dir)
        self.sources: dict[str, dict] = {}

    def get(self, name: str, url: str, data: dict | None = None) -> tuple[Path, str]:
        """Return (local path, final URL after redirects)."""
        body = urllib.parse.urlencode(data).encode() if data else None
        request = urllib.request.Request(url, body, {"User-Agent": USER_AGENT})
        for attempt in range(4):
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    content, final = response.read(), response.url
                break
            except urllib.error.HTTPError as error:
                if error.code not in RETRY_STATUS or attempt == 3:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 3:
                    raise
            time.sleep(2**attempt)
        path = self.raw_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.sources[name] = {
            "url": final,
            "fetched": datetime.now(timezone.utc).date().isoformat(),
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        return path, final

    def write_sources(self, path: Path) -> None:
        path.write_text(json.dumps(dict(sorted(self.sources.items())), indent=1) + "\n")
