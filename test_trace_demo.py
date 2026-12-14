import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from trace_demo import Recorder, checkout


ROOT = Path(__file__).resolve().parent


def run(*args):
    return subprocess.run([sys.executable, str(ROOT / "trace_demo.py"), *args],
                          capture_output=True, text=True, check=False, timeout=8)


def spans(payload):
    return payload["resourceSpans"][0]["scopeSpans"][0]["spans"]


class TraceTests(unittest.TestCase):
    def test_actual_checkout_computes_total_and_independent_root_ids(self):
        recorder = Recorder()
        self.assertEqual(checkout(recorder, 2), 900)
        self.assertEqual(checkout(recorder, 1), 450)
        rows = spans(recorder.export())
        self.assertNotEqual(rows[0]["traceId"], rows[3]["traceId"])
        self.assertNotIn("parentSpanId", rows[3])

    def test_success_otlp_structure_nesting_and_types(self):
        proc = run("--quantity", "2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        attrs = data["resourceSpans"][0]["resource"]["attributes"]
        self.assertIn({"key": "service.name", "value": {"stringValue": "local-checkout"}},
                      attrs)
        root, inventory, quote = spans(data)
        self.assertEqual([root["name"], inventory["name"], quote["name"]],
                         ["checkout", "inventory.check", "quote.total"])
        self.assertRegex(root["traceId"], r"^[a-f0-9]{32}$")
        self.assertNotEqual(root["traceId"], "0" * 32)
        self.assertEqual(len({row["spanId"] for row in (root, inventory, quote)}), 3)
        for row in (root, inventory, quote):
            self.assertRegex(row["spanId"], r"^[a-f0-9]{16}$")
            self.assertIsInstance(row["startTimeUnixNano"], str)
            self.assertIsInstance(row["endTimeUnixNano"], str)
        for child in (inventory, quote):
            self.assertEqual(child["traceId"], root["traceId"])
            self.assertEqual(child["parentSpanId"], root["spanId"])
            self.assertLessEqual(int(root["startTimeUnixNano"]), int(child["startTimeUnixNano"]))
            self.assertLessEqual(int(child["endTimeUnixNano"]), int(root["endTimeUnixNano"]))
        self.assertEqual(quote["attributes"][0]["value"], {"intValue": "900"})

    def test_failure_still_exports_trace_without_quote(self):
        proc = run("--quantity", "3")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("insufficient inventory", proc.stderr)
        root, inventory = spans(json.loads(proc.stdout))
        self.assertEqual(inventory["name"], "inventory.check")
        for span in (root, inventory):
            self.assertEqual(span["status"], {"code": 2})
            self.assertEqual(span["events"][0]["name"], "exception")
            self.assertNotIn("insufficient inventory", json.dumps(span))

    def test_output_is_created_once_without_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            first = run("--output", str(path))
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout, "")
            before = path.read_bytes()
            self.assertEqual(len(spans(json.loads(before))), 3)
            retry = run("--quantity", "3", "--output", str(path))
            self.assertEqual(retry.returncode, 2)
            self.assertEqual(path.read_bytes(), before)

    def test_invalid_input_does_not_write(self):
        for value in ("a", "0", "101"):
            with self.subTest(value=value):
                proc = run("--quantity", value)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")

    def test_bundled_fixture_has_parented_error_trace(self):
        data = json.loads((ROOT / "failed-checkout.otlp.json").read_text())
        root, child = spans(data)
        self.assertEqual(child["parentSpanId"], root["spanId"])
        self.assertEqual(child["status"]["code"], 2)


if __name__ == "__main__":
    unittest.main()
