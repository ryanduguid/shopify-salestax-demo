import contextlib
import io
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ["OA_MCP_TOKEN"] = ""
os.environ["OA_MCP_URL"] = "https://example.invalid"

import pipeline
import shopify_client
from oa_client import OAClient


class JsonContractTests(unittest.TestCase):
    def test_oversized_integer_preserves_other_input_fields(self):
        prior_limit = sys.get_int_max_str_digits()
        self.addCleanup(sys.set_int_max_str_digits, prior_limit)
        limit = sys.int_info.str_digits_check_threshold
        sys.set_int_max_str_digits(limit)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "oversized.json"
            source.write_text('{"state":"IL","period_orders":' + "9" * (limit + 1) + "}", encoding="utf-8")
            summary = shopify_client.extract(str(source))[0]
        facts = shopify_client.normalize(summary, partial=True)
        self.assertEqual(facts["state"], "IL")
        self.assertIsNone(facts["orders"])
        self.assertIn("period_orders must be a decimal number", facts["input_errors"])

    def test_duplicate_provider_properties_fail_at_both_boundaries(self):
        skill = '{"rules":{},"rules":{"different":true}}'
        responses = [
            '{"jsonrpc":"2.0","id":1,"result":{"structuredContent":' + skill + '}}',
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": skill}]}}),
            '{"jsonrpc":"2.0","id":2,"id":1,"result":{"structuredContent":{}}}',
        ]
        for payload in responses:
            with self.subTest(payload=payload):
                with patch("urllib.request.urlopen", return_value=io.BytesIO(payload.encode("utf-8"))):
                    with self.assertRaisesRegex(ValueError, "duplicate JSON"):
                        OAClient(token="synthetic-test-token").get_skill("example")

    def test_duplicate_input_properties_are_never_silently_overwritten(self):
        for payload in ('{"period_sales":140000,"period_sales":0}',
                        '{"full_time_exclusive":true,"full_time_exclusive":false}',
                        '{"metadata":{"same":1,"same":2}}'):
            with self.subTest(payload=payload), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "duplicate.json"
                source.write_text(payload, encoding="utf-8")
                output, error = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                    self.assertEqual(pipeline.main(["pipeline.py", str(source)]), 2)
                self.assertIn("duplicate JSON", error.getvalue())
                self.assertNotIn("unverified sample rules", output.getvalue())

    def test_unrepresentable_independent_amount_keeps_the_known_comparison(self):
        sample = Path(pipeline.__file__).parent / "samples/sales_by_state.json"
        row = next(row for row in json.loads(sample.read_text(encoding="utf-8")) if row["state"] == "IL")
        row["tax_collected"] = "REPLACE_NUMERIC_TOKEN"
        payload = json.dumps(row).replace('"REPLACE_NUMERIC_TOKEN"', "1e999999999999999999999")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid-number.json"
            source.write_text(payload, encoding="utf-8")
            output, error = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
                self.assertEqual(pipeline.main(["pipeline.py", str(source)]), 2)
        self.assertIn("tax_collected", output.getvalue())
        self.assertIn("Supplied totals meet the modelled threshold", output.getvalue())
        self.assertIn("Tax collected reported: unknown", output.getvalue())
        self.assertEqual(error.getvalue(), "")
