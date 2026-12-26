"""Exercise the placement state machine with out-of-order session bus events."""
import ast
import json
from pathlib import Path
import re
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

module = ast.parse((Path(__file__).resolve().parents[1] / "quota_pill.py").read_text())
nodes = [n for n in module.body if
         getattr(n, "name", "") in {"IslandPlacement", "island_payload", "make_empty_slot"} or
         isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") in {"DEFAULT_CONFIG", "PROVIDER_META"}]
ns = {"re": re, "json": json, "GLib": SimpleNamespace(Variant=lambda t,v:v,
      VariantType=SimpleNamespace(new=str), Error=RuntimeError), "Gio": Mock()}
exec(compile(ast.Module(body=nodes, type_ignores=[]), "quota_pill.py", "exec"), ns)


class PlacementTests(unittest.TestCase):
    def setUp(self):
        self.window = w = Mock()
        w.cfg = dict(ns["DEFAULT_CONFIG"])
        w.data = {k: ns["make_empty_slot"]() for k in w.cfg["enabled"]}
        w.get_active_providers.return_value = ["agy_g", "codex"]
        w.data["agy_g"].update(p1=0, p2=25.5, err="private token", p1_label="private data")
        w.data["codex"].update(p1=64, stale=True)
        self.bridge = ns["IslandPlacement"](w)
        self.bus = Mock()
        self.bus.is_closed.return_value = False
        self.bridge.enable()
        self.bridge._appeared(self.bus, "name", ":1.42")

    def payload(self):
        return json.loads(self.bus.call.call_args.args[4][1])

    def reply(self, ok=True):
        cb = self.bus.call.call_args.args[-1]
        self.bus.call_finish.return_value.unpack.return_value = (ok,)
        cb(self.bus, None)

    def signal(self, action, sender=":1.42", name="ActionInvoked"):
        v = Mock()
        v.unpack.return_value = self.bridge.APP, action
        self.bridge._signal(self.bus, sender, "", "", name, v)

    def test_data_minimization(self):
        p = self.payload()
        self.assertTrue(p["silent"])
        self.assertNotIn("ttlMs", p)
        self.assertNotIn("private", str(p))
        self.assertNotIn("AGY·C", str(p))
        self.assertEqual(p["lyric"], "G 0%  ·  Cx ≈64%")
        self.assertIn("25.5%", p["subtitle"])
        self.assertEqual(p["accentHex"], "#FF625B")

    def test_coalesce_until_ack_and_do_not_repeat(self):
        self.window.set_island_visible.assert_not_called()
        self.window.data["codex"]["p1"] = 60
        self.bridge.publish()
        self.assertEqual(self.bus.call.call_count, 1)
        self.reply()
        self.window.set_island_visible.assert_called_once_with(True)
        self.assertIn("60%", self.payload()["lyric"])
        self.reply()
        self.bridge.publish()
        self.assertEqual(self.bus.call.call_count, 2)

    def test_rejected_or_late_reply_keeps_window(self):
        self.reply(False)
        self.window.set_island_visible.assert_not_called()
        self.bridge.publish()
        callback = self.bus.call.call_args.args[-1]
        self.bridge.disable()
        self.bus.call_finish.return_value.unpack.return_value = (True,)
        callback(self.bus, None)
        self.window.set_island_visible.assert_not_called()

    def test_restart_and_restore(self):
        self.reply()
        self.bridge._vanished(self.bus, "name")
        self.window.set_island_visible.assert_called_with(False)
        self.bridge._appeared(self.bus, "name", ":1.43")
        self.reply()
        self.window.set_island_visible.assert_called_with(True)
        self.signal("restore")
        self.window.choose_island.assert_not_called()
        self.signal("restore", sender=":1.43")
        self.window.choose_island.assert_called_once_with(False)

    def test_switch_refresh_and_dismiss(self):
        self.reply()
        self.signal("next")
        self.assertIn("Codex", self.payload()["title"])
        self.assertIn("缓存", self.payload()["title"])
        self.assertIn("--", self.payload()["subtitle"])
        self.signal("refresh")
        self.window.refresh_async.assert_called_once()
        self.signal("user", name="ActivityDismissed")
        self.window.choose_island.assert_called_once_with(False)
