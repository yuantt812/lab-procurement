"""A public catalog hit cannot replace a missing or mismatched official response."""

import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from lab import agents, catalog, runtime, sources


class Catalog(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(sources, "DATA", self.data))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "WEB_PROVIDER": "tavily",
                    "TAVILY_API_KEY": "catalog-test-only",
                    "TAVILY_CACHE_SECONDS": "900",
                },
            )
        )
        self.request = self.enterContext(patch("lab.sources.request_json"))
        self.request.return_value = {
            "request_id": "test-id",
            "results": [
                {
                    "url": sources.PRODUCT_URLS[sku],
                    "raw_content": f"Dell {sku}\n## Ports\n{ports}\n## Cables\nHDMI",
                }
                for sku, ports in (
                    ("P2425H", "1x HDMI\n1x DP\n1x VGA"),
                    ("E2425H", "One DP\nOne VGA"),
                )
            ],
        }
        self.cache = self.data / "public/tavily-dell.json"

    def run_context(self):
        run = runtime.Run("s-private", "r-private", "LAB-001", "private question", self.data)
        run.emit = Mock()
        return runtime.scope(run)

    def test_single_product_does_not_query_or_cache_a_second_model(self):
        with self.run_context() as run:
            run.intent = "web"
            run.question = "不查 E2425H，只查 P2425H 的原生接口。"
            with patch("lab.sources._tavily_batch", return_value={}) as batch:
                sources.tavily_specs("P2425H")
                batch.assert_called_once_with(["P2425H"])
        self.assertFalse(self.cache.exists())

    def test_fresh_cache_is_disclosed_and_holds_only_public_evidence(self):
        with self.run_context():
            first = sources.lookup("P2425H")
            sources.lookup("E2425H")
        self.assertNotIn("cached_at", first)
        with self.run_context() as run:
            second = sources.lookup("P2425H")
            self.assertEqual(run.emit.call_args.kwargs["operation"], "cache_hit")
        self.assertIn("cached_at", second)
        self.assertEqual(first["section_sha256"], second["section_sha256"])
        self.assertEqual(self.request.call_count, 1)
        for text in ("private", "catalog-test-only", "LAB-001"):
            self.assertNotIn(text, self.cache.read_text())

    def test_expiry_or_modification_forces_new_request(self):
        with self.run_context(), patch("time.time", return_value=100):
            sources.lookup("P2425H")
        with self.run_context():
            sources.lookup("E2425H")
        self.assertEqual(self.request.call_count, 2)
        entry = json.loads(self.cache.read_text())
        entry["payload"]["products"]["P2425H"]["ports"] = []
        entry["sha256"] = catalog.catalog_digest(entry["payload"])
        self.cache.write_text(json.dumps(entry))
        with self.run_context():
            sources.lookup("P2425H")
        self.cache.write_text("{")
        with self.run_context():
            sources.lookup("P2425H")
        with self.run_context(), patch.dict(os.environ, {"TAVILY_CACHE_SECONDS": "0"}):
            sources.lookup("P2425H")
        self.assertEqual(self.request.call_count, 5)

    def test_long_cooldown_stops_retry_and_never_substitutes_an_archive(self):
        self.request.side_effect = urllib.error.HTTPError(
            "https://example.invalid", 429, "rate limit", {"Retry-After": "600"}, None
        )
        with self.run_context() as run:
            run.intent = "web"
            run.attempts = {"web": 1}
            with self.assertRaises(urllib.error.HTTPError):
                sources.lookup("E2425H")
            self.assertEqual(run.skills["_tavily_delay"], 600)
            self.assertEqual(
                agents.ProcurementPolicy().supervise(run).tool_calls[0]["name"], "publish_result"
            )
            self.assertEqual(self.request.call_count, 1)
        self.assertFalse(self.cache.exists())
