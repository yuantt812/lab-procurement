"""Provider boundaries and negative end-to-end cases. No external network access."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from fastapi.testclient import TestClient

from lab import agents, ledger, policy, runtime, server, sources

RULES = (ledger.ROOT / "data/LAB-RULE-V1.md").read_text(encoding="utf-8")
CLAUSES = [s for s in RULES.splitlines() if s.startswith("R0")]
RAG = {
    "RULE_PROVIDER": "ragflow",
    "RAGFLOW_BASE_URL": "https://example.invalid/api/v1/",
    "RAGFLOW_API_KEY": "test-rag-key",
    "RAGFLOW_CHAT_ID": "procurement",
    "RAGFLOW_DATASET_ID": "rules",
}
CHUNK = {
    "id": "chunk-1",
    "document_id": "doc-1",
    "dataset_id": "rules",
    "document_keyword": "LAB-RULE-V1.md",
    "content": RULES,
}
PAGE = "# Dell E2425H\n## Ports\nOne DisplayPort 1.2\nOne VGA\n## Cables\n1x HDMI"
URL = sources.PRODUCT_URLS["E2425H"]


class Providers(unittest.TestCase):
    def test_frozen_policy(self):
        self.assertEqual({s[:3]: policy.fingerprint(s) for s in CLAUSES}, policy.V1)
        rows = {s[:3]: {"text": s, "ref": "LAB-RULE-V1/" + s[:3]} for s in CLAUSES}
        self.assertEqual(policy.assess("V1", rows, "local"), ([], []))
        self.assertTrue(policy.assess("V2", rows, "local")[1])
        rows["R02"]["text"] += "库存不得优先。"
        rows["R03"]["ref"] = "LAB-RULE-V1/R02"
        self.assertEqual(len(policy.assess("V1", rows, "local")[1]), 2)

    def test_wrong_page_or_partial_table_is_not_usable(self):
        self.assertEqual(sources.parse_spec("E2425H", URL, PAGE, "search")["ports"], ["DP", "VGA"])
        for url, body in (
            (URL.replace("www.dell.com", "www.dell.com.example.invalid"), PAGE),
            (URL.replace("210-bnhs", "210-bnhs-plus"), PAGE),
            (URL, PAGE.replace("E2425H", "E2425HS")),
            (URL, PAGE.replace("One VGA", "One VGA cable")),
            (URL, PAGE.replace("One VGA", "...")),
            (URL, PAGE.replace("## Cables", "## Specs")),
            (URL, PAGE.replace("One VGA", "One HDMI\nOne VGA")),
        ):
            with self.subTest(url=url, body=body):
                self.assertIsNone(sources.parse_spec("E2425H", url, body, "search"))

    @patch.dict(os.environ, {"WEB_PROVIDER": "tavily", "TAVILY_API_KEY": ""})
    @patch("lab.sources.request_json")
    def test_keyless_search_then_extract(self, request):
        request.side_effect = [
            {"results": [{"url": URL, "content": PAGE}]},
            {"results": [{"url": URL, "raw_content": PAGE}]},
        ]
        item = sources.lookup("E2425H")
        self.assertEqual((item["method"], item["ports"]), ("extract", ["DP", "VGA"]))
        self.assertEqual(
            [c.args[0] for c in request.call_args_list],
            ["https://api.tavily.com/search", "https://api.tavily.com/extract"],
        )
        self.assertEqual(request.call_args.args[1]["urls"], [URL])
        self.assertEqual(request.call_args.args[2], {"X-Tavily-Access-Mode": "keyless"})

    @patch.dict(os.environ, {"WEB_PROVIDER": "tavily", "TAVILY_API_KEY": "test-key"})
    @patch("lab.sources.request_json")
    def test_tavily_rejected_key_is_not_silently_replaced(self, request):
        request.side_effect = HTTPError("https://example.invalid", 401, "rejected", {}, None)
        with self.assertRaises(HTTPError):
            sources.lookup("E2425H")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(request.call_args.args[2], {"Authorization": "Bearer test-key"})

    @patch.dict(os.environ, RAG)
    @patch("lab.sources.request_json")
    def test_wrong_source_or_invalid_citation(self, request):
        request.return_value = {
            "code": 0,
            "data": {
                "chunks": [
                    dict(CHUNK, document_id="bad/id"),
                    dict(CHUNK, id=""),
                    dict(CHUNK, dataset_id="other"),
                    dict(CHUNK, document_keyword="LAB-RULE-V2.md"),
                ]
            },
        }
        assistant = {"id": "procurement", "dataset": "rules", "edition": "V1"}
        self.assertEqual(sources.retrieve(assistant, "V1"), {})
        with self.assertRaises(ValueError):
            sources.retrieve(assistant, "V2")
        self.assertEqual(request.call_args.args[0], "https://example.invalid/api/v1/retrieval")

    @patch.dict(
        os.environ,
        {
            "ROUTER_PROVIDER": "deepseek",
            "DEEPSEEK_API_KEY": "test-ds-key",
            "MODEL_BASE_URL": "https://example.invalid/v1",
        },
    )
    @patch("lab.sources.request_json")
    def test_deepseek_only_uses_official_endpoint_and_validated_actions(self, request):
        run = Mock()

        def choose(content, reason="stop"):
            request.return_value = {
                "choices": [{"message": {"content": content}, "finish_reason": reason}]
            }
            return agents.choose("选一个型号", "核对显示器", ["E2425H", "P2425H"], "sku")

        with runtime.scope(run):
            self.assertEqual(choose('{"sku":"E2425H"}'), "E2425H")
            url, body, headers = request.call_args.args
            self.assertEqual(url, "https://api.deepseek.com/chat/completions")
            self.assertEqual(headers, {"Authorization": "Bearer test-ds-key"})
            self.assertEqual(body["model"], "deepseek-flash")
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertIn("JSON", body["messages"][0]["content"])
            self.assertNotIn("test-ds-key", repr(run.emit.call_args_list))
            for bad in ("", "null", '{"sku":"P2425HS"}', '{"sku":"E2425H","qty":2}'):
                with self.assertRaises(ValueError):
                    choose(bad)
            with self.assertRaises(ValueError):
                choose('{"sku":"E2425H"}', "length")
            with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}), self.assertRaises(ValueError):
                choose('{"sku":"E2425H"}')
            self.assertEqual(run.emit.call_count, 1)


class CheckBeforeSolving(unittest.TestCase):
    """Exercise the real graph, event stream, file tools, solver and finance endpoint."""

    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    **RAG,
                    "DB_PROVIDER": "portable",
                    "WEB_PROVIDER": "snapshot",
                    "ROUTER_PROVIDER": "rules",
                },
            )
        )
        self.enterContext(patch.object(runtime, "DATA", self.data))
        self.enterContext(patch.object(sources, "DATA", self.data))
        self.client = self.enterContext(TestClient(server.app))

    def verify(self, responses, accepted):
        def provider(url, body=None, headers=None):
            self.assertEqual(headers["Authorization"], "Bearer test-rag-key")
            if "/chats?" in url:
                data = [{"id": "procurement", "dataset_ids": ["rules"]}]
            else:
                self.assertTrue(url.endswith("/retrieval"))
                self.assertEqual(body["dataset_ids"], ["rules"])
                data = {"chunks": responses.pop(0)}
            return {"code": 0, "data": data}

        with patch("lab.sources.request_json", side_effect=provider):
            thread = self.client.post("/api/sessions").json()["thread_id"]
            runs = f"/api/sessions/{thread}/runs"
            rid = self.client.post(runs, json={"question": "核验 LAB-001 采购预算并出分单"}).json()[
                "run_id"
            ]
            with self.client.websocket_connect(f"/ws/{thread}/{rid}") as socket:
                while True:
                    evt = socket.receive_json()
                    self.assertNotIn("test-rag-key", json.dumps(evt))
                    if evt["event"] == "task_result":
                        self.assertEqual(evt["state"], "done", evt)
                        break
        self.assertFalse(responses)
        folder = self.data / "sessions" / thread / "runs" / rid
        check = json.loads((folder / "work/policy-check.json").read_text())
        self.assertEqual(check["accepted"], accepted)
        self.assertEqual((folder / "work/allocation.json").exists(), accepted)
        finance = self.client.get(f"{runs}/{rid}/finance.csv")
        self.assertEqual(finance.status_code, 200 if accepted else 409)
        text = next((folder / "output").glob("*.md")).read_text()
        if accepted:
            self.assertIn("12,082.00", text)
            for code in policy.CLAUSES:
                self.assertIn(f"doc-1/chunk-1#{code}", text)
        else:
            self.assertIn("待核验", evt["answer"])
            self.assertNotIn("12,082.00", text)
            self.assertNotIn("供应商分单", text)
        return check

    def test_complete_document(self):
        self.verify([[CHUNK]], True)

    def test_same_code_changed_fee_then_clean_retry(self):
        changed = dict(CHUNK, content=RULES.replace(CLAUSES[3], "R04 免除运费与安装费。"))
        result = self.verify([[changed], [CHUNK]], False)
        self.assertIn("R04", str(result["conflicts"]))

    def test_contradictory_duplicate_even_if_valid_chunk_is_last(self):
        bad = dict(CHUNK, id="other-chunk", content="R04 费用全免。")
        result = self.verify([[bad, CHUNK], [CHUNK, bad]], False)
        self.assertIn("R04", str(result["conflicts"]))

    def test_missing_clause(self):
        partial = dict(CHUNK, content=RULES.replace(CLAUSES[4], ""))
        self.assertIn("R05 制度原文", self.verify([[partial], [partial]], False)["missing"])
