"""Validate external adapters using synthetic service responses and defensive schema checks."""

import os
import unittest
from unittest.mock import patch
from lab import sources


class Contracts(unittest.TestCase):
    @patch.dict(os.environ, {"WEB_PROVIDER": "tavily", "TAVILY_API_KEY": "example"})
    @patch("lab.sources.request_json")
    def test_model_match_and_raw_content(self, request):
        def item(code, txt):
            return {
                "url": f"https://www.dell.com/en-us/shop/apd/{code}/x",
                "raw_content": "# Dell E2425H\n## Ports\n" + txt + "\n## Cables\n1x HDMI",
            }

        request.return_value = {
            "results": [
                item("wrong-id", "One HDMI"),
                item("210-bnhs", "One DisplayPort 1.2\nOne VGA connector"),
            ]
        }
        self.assertEqual(sources.lookup("E2425H")["ports"], ["DP", "VGA"])
        self.assertEqual(request.call_args.args[1]["include_domains"], ["dell.com"])
        request.return_value = {"results": [item("wrong-id", "HDMI")]}
        with self.assertRaises(ValueError):
            sources.lookup("E2425H")

    @patch.dict(
        os.environ,
        {
            "RULE_PROVIDER": "ragflow",
            "RAGFLOW_BASE_URL": "https://example.invalid",
            "RAGFLOW_API_KEY": "example",
            "RAGFLOW_CHAT_ID": "chat",
            "RAGFLOW_DATASET_ID": "rules",
        },
    )
    @patch("lab.sources.request_json")
    def test_binding_edition_and_citations(self, request):
        request.return_value = {"code": 0, "data": [{"id": "chat", "dataset_ids": ["different"]}]}
        self.assertEqual(sources.assistants("V1"), [])
        request.return_value = {"code": 0, "data": [{"id": "chat", "dataset_ids": ["rules"]}]}
        assistant = sources.assistants("V1")[0]
        request.return_value = {
            "code": 0,
            "data": {
                "chunks": [
                    {
                        "document_keyword": "LAB-RULE-V1.md",
                        "id": "c",
                        "document_id": "d",
                        "content": "R01 匹配。 R02 调拨。",
                    },
                    {
                        "document_keyword": "LAB-RULE-V2.md",
                        "id": "z",
                        "document_id": "e",
                        "content": "R05 其他版本。",
                    },
                ]
            },
        }
        result = sources.retrieve(assistant, "V1")
        self.assertEqual(set(result), {"R01", "R02"})
        self.assertEqual(result["R02"]["ref"], "d/c#R02")
        self.assertEqual(request.call_args.args[1]["dataset_ids"], ["rules"])
        request.return_value = {"code": 102, "message": "example"}
        with self.assertRaises(ValueError):
            sources.assistants("V1")


if __name__ == "__main__":
    unittest.main()
