"""Optional, expiring cache of verified public product excerpts only.

The cache is shared by runs under one DATA_DIR. It holds no question, session,
ledger, model output, account details, or private policy. A hit is reported
separately from an HTTP request, with the provider's original request IDs.
"""

import json
import re
import time
from urllib.parse import urlparse

from .runtime import atomic, digest


def catalog_digest(payload):
    return digest(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode())


def store(path, products, requests):
    if not requests or not all(isinstance(r["id"], str) and r["id"] for r in requests):
        return
    payload = {"captured_at": int(time.time()), "products": products, "requests": requests}
    atomic(
        path,
        json.dumps(
            {"sha256": catalog_digest(payload), "payload": payload}, ensure_ascii=False
        ).encode(),
    )


def read(path, ttl, parts, baseline):
    """Reject stale, partial, corrupt, or off-catalog records."""
    try:
        record = json.loads(path.read_bytes())
        payload = record["payload"]
        if catalog_digest(payload) != record["sha256"]:
            return None
        age = time.time() - payload["captured_at"]
        if not 0 <= age < ttl or set(payload["products"]) != set(parts):
            return None
        requests = payload["requests"]
        if not requests or requests[0]["operation"] != "search":
            return None
        if not all(
            r["operation"] in ("search", "extract") and re.fullmatch(r"[\w.-]{1,128}", r["id"])
            for r in requests
        ):
            return None
        for sku, part in parts.items():
            row = payload["products"][sku]
            link = urlparse(row["url"])
            if (
                row["sku"] != sku
                or link.scheme != "https"
                or link.netloc != "www.dell.com"
                or part not in link.path.lower().split("/")
                or not row["excerpt"]
                or row["ports"] != baseline[sku]["ports"]
                or row["method"] not in [r["operation"] for r in requests]
                or not re.fullmatch(r"[a-f0-9]{64}", row["section_sha256"])
            ):
                return None
        return payload
    except (ValueError, KeyError, TypeError, IndexError, OSError, AttributeError):
        return None
