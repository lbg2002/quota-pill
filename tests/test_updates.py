"""Offline tests for the single-file app. No desktop or user files required."""
import ast
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

code = (Path(__file__).resolve().parents[1] / "quota_pill.py").read_text()
ns = {}
nodes = []
for node in ast.parse(code).body:
    if isinstance(node, ast.Import) and node.names[0].name not in ("gi", "cairo"):
        nodes.append(node)
    elif isinstance(node, ast.ImportFrom) and node.module == "pathlib":
        nodes.append(node)
    elif isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in {
        "APP_VERSION", "REPO", "UPDATE_LIMIT"
    }:
        nodes.append(node)
    elif isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in {
        "UpdateRedirect", "fetch_update_bytes", "check_release", "installed_target", "install_release"
    }:
        nodes.append(node)
exec(compile(ast.Module(body=nodes, type_ignores=[]), "quota_pill.py", "exec"), ns)


class UpdateTests(unittest.TestCase):
    def setUp(self):
        version = patch.dict(ns, APP_VERSION="0.0.0")
        version.start()
        self.addCleanup(version.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.target = Path(self.tmp.name) / ".local/bin/quota-pill"
        self.target.parent.mkdir(parents=True)
        self.target.write_bytes(b"original")
        ns["__file__"] = str(self.target)
        home = patch.object(Path, "home", return_value=Path(self.tmp.name))
        home.start()
        self.addCleanup(home.stop)
        self.source = b'#!/usr/bin/python3\nAPP_VERSION = "1.2.3"\nraise RuntimeError("must not run")'
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, "w") as archive:
            archive.writestr("quota_pill.py", self.source)
        self.blob = stream.getvalue()
        self.asset = dict(name="quota-pill-1.2.3.zip", state="uploaded", size=len(self.blob),
                          digest="sha256:" + hashlib.sha256(self.blob).hexdigest(),
                          browser_download_url="https://github.com/lbg2002/quota-pill/releases/download/v1.2.3/quota-pill-1.2.3.zip")
        self.data = dict(tag_name="v1.2.3", body="Fixes", assets=[self.asset])
        ns["fetch_update_bytes"] = lambda url: json.dumps(self.data).encode() if "api.github" in url else self.blob

    def test_verified_replacement(self):
        release = ns["check_release"]()
        self.assertEqual(release[:2], ("1.2.3", "Fixes"))
        ns["install_release"](release)
        self.assertEqual(self.target.read_bytes(), self.source)

    def test_corruption_and_source_checkout(self):
        release = ns["check_release"]()
        self.blob += b"tamper"
        with self.assertRaises(ValueError):
            ns["install_release"](release)
        self.assertEqual(self.target.read_bytes(), b"original")
        ns["__file__"] = __file__
        self.assertIsNone(ns["installed_target"]())

    def test_invalid_asset_and_unstable_release(self):
        self.asset["browser_download_url"] = "https://example.org/other.zip"
        self.assertIsNone(ns["check_release"]()[2])
        self.data["prerelease"] = True
        with self.assertRaises(ValueError):
            ns["check_release"]()

    def test_no_downgrade(self):
        with patch.dict(ns, APP_VERSION="1.2.10"):
            self.assertIsNone(ns["check_release"]())
