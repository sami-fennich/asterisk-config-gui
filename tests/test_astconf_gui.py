"""Tests for astconf_gui.py -- standard library unittest only.

Run:  python3 -m unittest discover -s tests -v
"""
import importlib.util
import os
import shutil
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "examples", "demo-config")
FIXTURE_DOCS = os.path.join(ROOT, "tests", "fixtures", "core-en_US.xml")
FAKE = os.path.join(ROOT, "tools", "fake_asterisk.py")


def load_module():
    spec = importlib.util.spec_from_file_location("astconf_gui", os.path.join(ROOT, "astconf_gui.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="astgui-test-")
        self.conf = os.path.join(self.tmp, "conf")
        shutil.copytree(DEMO, self.conf)
        os.environ["ASTGUI_ASTERISK"] = FAKE
        self.m = load_module()
        self.m.CONF_DIR = self.conf
        self.m.BACKUP_DIR = os.path.join(self.tmp, "backups")
        self.m.DOCS_FILE = FIXTURE_DOCS
        self.m.READONLY = False

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class ScanLine(Base):
    def test_line_comment(self):
        code, comment, depth, touched = self.m.scan_line("allow=alaw ; codecs", 0)
        self.assertEqual(code.strip(), "allow=alaw")
        self.assertIn("codecs", comment)
        self.assertEqual(depth, 0)

    def test_escaped_semicolon_is_not_a_comment(self):
        code, _, _, _ = self.m.scan_line(r"outbound_proxy=sip:198.51.100.40\;lr", 0)
        self.assertIn(r"\;lr", code)

    def test_block_comment_opens_and_closes(self):
        _, _, depth, touched = self.m.scan_line(";-- start of a block", 0)
        self.assertEqual(depth, 1)
        self.assertTrue(touched)
        _, _, depth, _ = self.m.scan_line("still inside --;", depth)
        self.assertEqual(depth, 0)

    def test_ruler_is_a_line_comment(self):
        _, _, depth, _ = self.m.scan_line(";---------------", 0)
        self.assertEqual(depth, 0)


class DialPrefixes(Base):
    def test_literal_prefix(self):
        lp = self.m._literal_prefix
        self.assertEqual(lp("_9X."), "9")
        self.assertEqual(lp("_00X."), "00")
        self.assertEqual(lp("_#95#0X."), "#95#")
        self.assertEqual(lp("_X."), "")

    def test_prefixes_found_in_demo(self):
        prefixes, has_cli_as = self.m._dial_prefixes(self.m.build_index())
        self.assertEqual([(p["prefix"], p["trunk"]) for p in prefixes], [("8", "provider-a"), ("9", "provider-b")])
        self.assertTrue(has_cli_as)


class Checks(Base):
    def test_problems_in_demo(self):
        p = self.m.problems()
        broken = [b["text"] for b in p["broken"]]
        self.assertTrue(any("TRUNK_OLD" in t for t in broken), broken)
        values = [v["text"] for v in p["values"]]
        self.assertTrue(any("rfc2833" in t for t in values), values)
        self.assertIn("providers/itsp-backup.conf", [i["file"] for i in p["inactive"]])

    def test_loaded_check_with_simulated_cli(self):
        r = self.m.loaded_check()
        missing = {t["type"]: [m["name"] for m in t["missing"]] for t in r["types"]}
        self.assertEqual(missing.get("auth"), ["auth103"])
        self.assertEqual(missing.get("aor"), ["provider-a"])
        self.assertEqual(missing.get("endpoint"), [])


class Search(Base):
    def test_finds_active_lines(self):
        r = self.m.global_search("198.51.100.40")
        names = [f["name"] for f in r["files"]]
        self.assertIn("acl.conf", names)
        self.assertIn("providers/itsp-static.conf", names)

    def test_commented_lines_only_on_request(self):
        without = [f["name"] for f in self.m.global_search("itsp-backup")["files"]]
        with_c = [f["name"] for f in self.m.global_search("itsp-backup", comments=True)["files"]]
        self.assertNotIn("pjsip.conf", without)
        self.assertIn("pjsip.conf", with_c)

    def test_passwords_are_never_searched(self):
        r = self.m.global_search("change-me-101", comments=True)
        self.assertEqual(r["files"], [])

    def test_invalid_regex_is_reported(self):
        with self.assertRaises(self.m.ApiError):
            self.m.global_search("(unclosed", regex=True)


class Editing(Base):
    def test_raw_save_writes_backup_and_rejects_stale_sha(self):
        v = self.m.file_view("rtp.conf")
        text = open(os.path.join(self.conf, "rtp.conf")).read().replace("20000", "20100")
        self.m.save_raw({"name": "rtp.conf", "sha": v["sha"], "text": text})
        self.assertIn("rtpend=20100", open(os.path.join(self.conf, "rtp.conf")).read())
        self.assertTrue(os.listdir(self.m.BACKUP_DIR))
        with self.assertRaises(self.m.ApiError) as cm:
            self.m.save_raw({"name": "rtp.conf", "sha": v["sha"], "text": text})
        self.assertEqual(cm.exception.code, 409)

    def test_paths_outside_confdir_are_refused(self):
        with self.assertRaises(self.m.ApiError):
            self.m.conf_path("../etc/passwd")


if __name__ == "__main__":
    unittest.main()
