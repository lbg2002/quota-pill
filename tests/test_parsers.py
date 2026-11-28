"""Unit tests of the pure parsers without importing GTK or starting a display."""
import ast
import json
import math
import os
import re
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

# Extract only UI-independent functions to allow CI without system GTK packages.
MODULE = ast.parse((Path(__file__).resolve().parents[1] / "quota_pill.py").read_text(encoding="utf-8"))
PURE = {"make_empty_slot", "parse_pct_value", "parse_text_output", "infer_period_label", "_parse_codex_json", "_parse_agy_usage_json", "_find_agy_binary", "format_reset_time"}
nodes = [n for n in MODULE.body if isinstance(n, ast.FunctionDef) and n.name in PURE]
namespace = {"json": json, "math": math, "os": os, "re": re, "shutil": shutil, "datetime": datetime, "timedelta": timedelta}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "quota_pill.py", "exec"), namespace)


def slots():
    empty = namespace["make_empty_slot"]
    return {"codex": empty(), "agy_g": empty(), "agy_c": empty()}


class ParserTests(unittest.TestCase):
    def test_percentage_decimal(self):
        parse = namespace["parse_pct_value"]
        self.assertEqual(parse("Session: 23.5% left"), 23.5)
        self.assertEqual(parse("Session: 99.9% left"), 99.9)
        self.assertEqual(parse("unknown"), None)

    def test_codex_json_remaining_not_used(self):
        res = slots()
        data = [{"provider": "codex", "usage": {
            "primary": {"usedPercent": 28, "windowMinutes": 300, "resetsAt": "2026-11-11T20:00:00Z"},
            "secondary": {"usedPercent": 4, "windowMinutes": 10080, "resetsAt": "2026-11-14T20:00:00Z"},
            "resetCredits": {"available": 2, "nextExpiresAt": "2026-12-01T03:50:00Z"}
        }}]
        namespace["_parse_codex_json"](json.dumps(data), res)
        c = res["codex"]
        self.assertTrue(c["ok"])
        self.assertEqual(c["p1"], 72)
        self.assertEqual(c["p2"], 96)
        self.assertEqual(c["credits"], "2 available")
        self.assertEqual(c["p1_label"], "5h")
        self.assertEqual(c["p2_label"], "周")

    def test_missing_window_stays_unknown(self):
        res = slots()
        namespace["_parse_codex_json"]('{"provider":"codex","usage":{"primary":{"usedPercent":100}}}', res)
        self.assertEqual(res["codex"]["p1"], 0)
        self.assertIsNone(res["codex"]["p2"])

    def test_antigravity_text(self):
        res = slots()
        text = """== Antigravity (cli) ==
Gemini 5-hour: 99% left [===========-]
Resets in 4h 35m
Gemini weekly: 100% left [===========-]
Resets in 6d 23h
Claude/GPT 5-hour: 100% left [============]
Resets now
Claude/GPT weekly: 100% left [===========-]
Resets in 6d 4h
"""
        namespace["parse_text_output"](text, res)
        self.assertTrue(res["agy_g"]["ok"])
        self.assertEqual(res["agy_g"]["p1"], 99)
        self.assertEqual(res["agy_g"]["p1_rst"], "4h 35m")
        self.assertEqual(res["agy_g"]["p2"], 100)
        self.assertEqual(res["agy_g"]["p2_rst"], "6d 23h")
        self.assertTrue(res["agy_c"]["ok"])
        self.assertEqual(res["agy_c"]["p1"], 100)
        self.assertEqual(res["agy_c"]["p1_rst"], "Resets now")
        self.assertEqual(res["agy_c"]["p2"], 100)
        self.assertEqual(res["agy_c"]["p2_rst"], "6d 4h")

    def test_antigravity_offline_stays_not_ok(self):
        res = slots()
        text = """== Antigravity (offline) ==
Plan: Offline
Note: Live Antigravity usage is unavailable; showing offline data.
"""
        namespace["parse_text_output"](text, res)
        self.assertFalse(res["agy_g"]["ok"])
        self.assertFalse(res["agy_c"]["ok"])

    def test_agy_usage_json(self):
        res = slots()
        payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"id": "gemini-weekly", "name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": 0.995, "reset_time": "2026-12-03T07:42:44Z"},
                                {"id": "gemini-5h", "name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 0.99, "reset_time": "2026-11-26T12:42:44Z"},
                                {"id": "gemini-disabled", "name": "Disabled Bucket", "window": "5h", "remaining_fraction": 0.0, "disabled": True},
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {"id": "3p-weekly", "name": "Weekly Limit Remaining", "window": "weekly", "remaining_fraction": 0.85, "reset_time": "2026-12-02T12:24:43Z"},
                                {"id": "3p-5h", "name": "Five Hour Limit Remaining", "window": "5h", "remaining_fraction": 1, "reset_time": "1970-01-01T00:00:00Z"},
                            ],
                        },
                    ]
                },
            },
        }
        namespace["_parse_agy_usage_json"](json.dumps(payload), res)
        self.assertTrue(res["agy_g"]["ok"])
        self.assertAlmostEqual(res["agy_g"]["p1"], 99.0)
        self.assertAlmostEqual(res["agy_g"]["p2"], 99.5)
        self.assertEqual(res["agy_g"]["p1_rst"], "2026-11-26T12:42:44Z")
        self.assertEqual(res["agy_g"]["extras"], [])
        self.assertTrue(res["agy_c"]["ok"])
        self.assertEqual(res["agy_c"]["p1"], 100.0)
        self.assertEqual(res["agy_c"]["p1_rst"], "--")
        self.assertEqual(res["agy_c"]["p2"], 85.0)

        err_res = slots()
        namespace["_parse_agy_usage_json"](json.dumps({"status": "ERROR", "command": {"name": "usage", "data": {"groups": []}}}), err_res)
        self.assertFalse(err_res["agy_g"]["ok"])

    def test_reset_timestamp_and_duration(self):
        fmt = namespace["format_reset_time"]
        self.assertEqual(fmt("2d 21h", "abs_hm", base_ts=datetime(2026, 11, 11, 12).timestamp()), "09:00")
        self.assertRegex(fmt("2026-11-11T20:00:00Z", "abs_smart"), r"\d{2}:\d{2}|\d{2}-\d{2} \d{2}:\d{2}")
        self.assertEqual(fmt("1970-01-01T00:00:00Z", "abs_smart"), "--")
        self.assertEqual(fmt("--", "relative"), "--")

    def test_find_agy_binary_fallback(self):
        find_agy = namespace["_find_agy_binary"]
        with tempfile.TemporaryDirectory() as tmp:
            gemini_bin = Path(tmp) / ".gemini" / "bin"
            gemini_bin.mkdir(parents=True)
            agy_path = gemini_bin / "agy"
            agy_path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            agy_path.chmod(0o755)

            override_bin = Path(tmp) / "custom-agy"
            override_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            override_bin.chmod(0o755)

            with mock.patch.dict(os.environ, {"HOME": tmp}, clear=False):
                os.environ.pop("QUOTA_PILL_AGY", None)
                with mock.patch("shutil.which", return_value=None):
                    self.assertEqual(find_agy(), str(agy_path))

                os.environ["QUOTA_PILL_AGY"] = str(override_bin)
                try:
                    with mock.patch("shutil.which", return_value=None):
                        self.assertEqual(find_agy(), str(override_bin))
                finally:
                    os.environ.pop("QUOTA_PILL_AGY", None)


if __name__ == "__main__":
    unittest.main()
