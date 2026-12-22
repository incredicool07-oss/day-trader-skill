"""Phase 0: repository checks for the extension (new skills, install copy,
simulation-only config, no secrets, Python 3.8)."""

import filecmp
import json
import os
import re
import unittest

from _load import ROOT

NEW_SKILLS = ["trader-contracts", "trader-prop"]
NEW_CODE = NEW_SKILLS + ["trader-core"]
UPSTREAM = ["trader-scanner", "trader-news", "trader-entry", "trader-exit", "trader-timemachine",
            "trader-risk", "trader-budget", "trader-broker", "trader-alerts", "trader-analyst",
            "trader-pelosi"]
INSTALLED = os.path.join(ROOT, ".claude", "skills")
SECRET_KEYS = re.compile(r'"[^"]*(api[_-]?key|secret|token|password|passwd)[^"]*"\s*:', re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def py_files(folder):
    for base, dirs, files in os.walk(os.path.join(ROOT, folder)):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in files:
            if f.endswith(".py"):
                yield os.path.join(base, f)


def same_tree(a, b):
    cmp = filecmp.dircmp(a, b, ignore=["__pycache__"])
    if cmp.left_only or cmp.right_only or cmp.diff_files or cmp.funny_files:
        return False
    _, mismatch, errors = filecmp.cmpfiles(a, b, cmp.common_files, shallow=False)
    if mismatch or errors:
        return False
    return all(same_tree(os.path.join(a, d), os.path.join(b, d)) for d in cmp.common_dirs)


class NewSkills(unittest.TestCase):
    def test_frontmatter_and_safety(self):
        for s in NEW_SKILLS:
            with open(os.path.join(ROOT, s, "SKILL.md"), encoding="utf-8") as fh:
                text = fh.read()
            m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
            self.assertTrue(m, s)
            self.assertIn("name: %s\n" % s, m.group(1) + "\n", s)
            self.assertGreater(len(m.group(1)), 200, s)
            self.assertGreater(len(text.splitlines()), 60, s)
            low = " ".join(text.lower().split())
            for phrase in ("not financial advice", "simulation only", "yes"):
                self.assertIn(phrase, low, "%s lacks %r" % (s, phrase))

    def test_python_3_8(self):
        for folder in NEW_CODE:
            for path in py_files(folder):
                with open(path, encoding="utf-8") as fh:
                    src = fh.read()
                rel = os.path.relpath(path, ROOT)
                for bad in ("import zoneinfo", "from zoneinfo", ".removeprefix(", ".removesuffix(", "utcnow("):
                    self.assertNotIn(bad, src, rel)
                for bad in ("list[", "dict[", "tuple[", "set["):
                    self.assertNotRegex(src, r"(?<![\w.])%s" % re.escape(bad), rel)
                self.assertNotRegex(src, r"(?m)^\s+match \w+.*:$", rel)
                self.assertNotRegex(src, r"(?m)^\s*(async\s+)?def .*\) -> .*\|", rel)

    def test_no_network_and_no_broker_in_phase_0(self):
        for folder in NEW_CODE:
            for path in py_files(folder):
                with open(path, encoding="utf-8") as fh:
                    src = fh.read()
                rel = os.path.relpath(path, ROOT)
                if rel == os.path.join("trader-core", "tradercore", "databento.py"):
                    # Phase 2A: the one module the user authorised to reach the network, and
                    # only Databento's historical gateway; no broker, no other host, no download
                    # without the money guard (tests/test_phase2a_data.py).
                    hosts = set(re.findall(r"https?://([\w.-]+)", src))
                    self.assertEqual(hosts, {"hist.databento.com"}, rel)
                    self.assertNotIn("alpaca", src.lower(), rel)
                    for bad in ("http.client", "socket", "subprocess", "/orders", "place_", "submit_order"):
                        self.assertNotIn(bad, src, rel)
                    self.assertEqual(src.count("guard.check("), 1, rel)
                    continue
                for bad in ("urllib", "http.client", "socket", "requests", "subprocess", "alpaca"):
                    if bad == "alpaca" and rel == os.path.join("trader-core", "tradercore", "feeds.py"):
                        # Phase 1.1: the market-DATA adapter names its provider. It may never
                        # name a broker endpoint or an order route (checked right here).
                        for broker in ("paper-api", "api.alpaca.markets", "/orders", "place_", "submit_order"):
                            self.assertNotIn(broker, src, rel)
                        continue
                    self.assertNotIn(bad, src.lower() if bad == "alpaca" else src, rel)


class Config(unittest.TestCase):
    def check_accounts(self, path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        cfg = json.loads(text)
        self.assertEqual(cfg["mode"], "simulation")
        self.assertEqual([a["id"] for a in cfg["accounts"]], ["sim-1", "sim-2", "sim-3"])
        for a in cfg["accounts"]:
            self.assertEqual(a["starting_balance"], "50000")
            self.assertEqual(a["model"], "direct")
            self.assertEqual(a["allowed_assets"], ["future"])
            self.assertGreater(a["max_contracts"]["MNQ"], 0)
            self.assertGreater(a["max_contracts"]["MES"], 0)
        self.assertNotRegex(text, SECRET_KEYS)
        self.assertNotRegex(text, EMAIL)

    def test_template(self):
        self.check_accounts(os.path.join(ROOT, "trader-prop", "accounts.example.json"))

    def test_saved_simulation_config(self):
        self.check_accounts(os.path.join(ROOT, "trader", "accounts.json"))
        with open(os.path.join(ROOT, "trader", "config.json"), encoding="utf-8") as fh:
            cfg = json.load(fh)
        self.assertIs(cfg["paper"], True)
        for k in ("allow_options", "allow_margin", "allow_short"):
            self.assertIs(cfg[k], False, k)
        self.assertNotIn("sec_user_agent", cfg)

    def test_order_tools_need_approval(self):
        with open(os.path.join(ROOT, ".claude", "settings.json"), encoding="utf-8") as fh:
            perms = json.load(fh)["permissions"]
        self.assertIn("mcp__alpaca__place_stock_order", perms["ask"])
        self.assertNotIn("allow", perms)
        self.assertIn("mcp__alpaca__close_all_positions", perms["deny"])

    def test_no_email_or_secret_in_new_text(self):
        for folder in NEW_CODE + ["docs"]:
            for base, dirs, files in os.walk(os.path.join(ROOT, folder)):
                dirs[:] = [d for d in dirs if d != "__pycache__"]
                for f in files:
                    path = os.path.join(base, f)
                    with open(path, encoding="utf-8") as fh:
                        text = fh.read()
                    rel = os.path.relpath(path, ROOT)
                    self.assertNotRegex(text, EMAIL, rel)
                    self.assertNotRegex(text, r"-----BEGIN [A-Z ]*PRIVATE KEY-----", rel)


class Installed(unittest.TestCase):
    def test_installed_copy_matches_the_source(self):
        for s in UPSTREAM + NEW_CODE:
            self.assertTrue(same_tree(os.path.join(ROOT, s), os.path.join(INSTALLED, s)),
                            "%s differs from .claude/skills/%s: copy it again" % (s, s))

    def test_nothing_extra_installed(self):
        self.assertEqual(sorted(os.listdir(INSTALLED)), sorted(UPSTREAM + NEW_CODE))

    def test_phase_0_is_documented(self):
        for name in ("PLAN-FUTUROS.md", "FASE-0.md", "CAMBIOS.md"):
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs", name)), name)


if __name__ == "__main__":
    unittest.main()
