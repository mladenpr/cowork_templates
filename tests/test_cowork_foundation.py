"""Tests for the foundation of templates/cowork: creation, layout, start-up
text, scan, first hashes, extraction.

    python3 -m unittest discover tests          # from the repository root

Standard library only. Every project is made in a temporary folder.
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "cowork"
NEW_PROJECT = ROOT / "bin" / "new_project.py"
UPGRADE = ROOT / "bin" / "upgrade_project.py"
WORKSPACE = ROOT / "bin" / "workspace.py"
OWN_MODULES = ("_layout", "_names", "_paths", "hashes", "update_index")


def run(script, *args, env=None):
    proc = subprocess.run(
        [sys.executable, str(script), *map(str, args)], capture_output=True,
        text=True, encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", **(env or {})})
    return proc.returncode, proc.stdout + proc.stderr


def load_tools():
    """The template's modules. sys.modules is put back as it was, because other
    test files load modules with the same names."""
    saved = {n: sys.modules.pop(n, None) for n in OWN_MODULES}
    writes, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    sys.path.insert(0, str(TEMPLATE / "80_tools"))
    try:
        return [importlib.import_module(n) for n in OWN_MODULES]
    finally:
        sys.path.pop(0)
        sys.dont_write_bytecode = writes
        for name, module in saved.items():
            sys.modules.pop(name, None)
            if module is not None:
                sys.modules[name] = module


layout, _, paths, hashes, index = load_tools()


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Case(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)

    def create(self, company="Acme", short="Quay", *extra, client="Harbour Board",
               parent=None):
        return run(NEW_PROJECT, parent or self.tmp, "--template", "cowork",
                   "--company", company, "--short-name", short,
                   "--client", client, *extra)


class Guide(Case):
    """GUIDE.md is read in the repository, and names nothing that is not there."""

    def setUp(self):
        super().setUp()
        self.code, self.out = self.create()
        self.proj = self.tmp / "Cowork-Acme-Quay"
        self.guide = (TEMPLATE / "GUIDE.md").read_text(encoding="utf-8")

    def test_it_is_not_copied_but_pointed_to(self):
        self.assertEqual(self.code, 0, self.out)
        self.assertEqual(list(self.proj.rglob("GUIDE*")), [])
        stamp = json.loads((self.proj / "00_AI_context/TEMPLATE.json").read_text(
            encoding="utf-8"))["scaffolding"]
        self.assertNotIn("GUIDE.md", stamp)
        spec = importlib.util.spec_from_file_location("guide_upgrade", UPGRADE)
        upgrade = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upgrade)
        self.assertEqual(upgrade.scaffolding_files(str(TEMPLATE)), set(stamp))
        self.assertNotRegex(self.guide, r"\{\{|\[\[")
        self.assertIn(str(TEMPLATE / "GUIDE.md"), self.out)
        where = "templates/cowork/GUIDE.md"
        readme = (self.proj / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"`{where}` in your clone", readme)
        self.assertIn(f"<https://github.com/mladenpr/cowork_templates/blob/main/{where}>",
                      readme)
        self.assertIn(f"]({where})", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_the_documents_say_where_it_is_used(self):
        for path in (TEMPLATE / "GUIDE.md", TEMPLATE / "README.md", ROOT / "README.md"):
            text = " ".join(path.read_text(encoding="utf-8").split())
            self.assertRegex(text, r"[Uu]sed on macOS[.;] (Windows.{0,40} is )?not tested"
                                   r"|[Uu]sed on macOS\. Windows.{0,40} is not tested")

    def where(self, tool):
        """A tool of the clone, or else of the project."""
        clone = ROOT / "bin" / tool
        return clone if clone.is_file() else self.proj / "80_tools" / tool

    def test_every_command_it_names_exists(self):
        named = set(re.findall(r"(\w+\.py)(?: ([a-z][a-z-]+))?", self.guide))
        self.assertLessEqual({("cowork.py", "ingest"), ("cowork.py", "not-sent"),
                              ("update_index.py", "")}, named)
        for tool, command in sorted(named):
            with self.subTest(tool=tool, command=command):
                path = self.where(tool)
                self.assertTrue(path.is_file())
                code, out = run(path, *[command] * bool(command), "--help")
                self.assertEqual(code, 0, out)
        for line in re.findall(r"^ *python3 ((?:.*\\\n)*.*)", self.guide, re.M):
            tool = re.search(r"(\w+)\.py", line).group(0)
            path = self.where(tool)
            command = re.search(r"\.py ([a-z]\w+)|$", line).group(1)
            help_text = run(path, *[command] * bool(command), "--help")[1]
            for option in re.findall(r"--[a-z-]+", line):
                self.assertIn(option, help_text, line)

    def test_every_word_of_the_scan_is_explained_and_no_other(self):
        source = (TEMPLATE / "80_tools/update_index.py").read_text(encoding="utf-8")
        printed = set(re.findall(r'"\s*([A-Z][A-Z-]+\??(?: [A-Z][A-Z-]+)*)'
                                 r"(?=  | — | since |(?<=\?) )", source)) | {
                                     "Clean", layout.StartupError.word,
                                     layout.LinkFound.word}
        self.assertLessEqual({"STOP", "CONFLICT?", "DRAFT EDITED", "INBOX"}, printed)
        rows = self.guide.split("| Word |")[1].split("\n\n")[0].splitlines()[2:]
        explained = [w for row in rows
                     for w in re.findall(r"\*\*(.+?)\*\*", row.split("|")[1])]
        self.assertEqual(sorted(explained), sorted(printed))

    def test_the_workspace_section_names_what_exists(self):
        source = WORKSPACE.read_text(encoding="utf-8")
        section = self.guide.split("\n## Two kinds of session\n")[1].split("\n## ")[0]
        commands = set(re.search(r"\{([a-z,]+)\}", run(WORKSPACE, "--help")[1])
                       .group(1).split(","))
        shown = set(re.findall(r"workspace\.py ([a-z]+)", self.guide))
        self.assertEqual(shown, {"init", "refresh", "register", "confirm", "ignore", "unregister",
                                 "new"})
        inline = set(re.findall(r"`([a-z]+)(?: --[a-z-]+)?`", section))
        self.assertLessEqual({"relink", "unignore", "repair"}, inline)
        self.assertLessEqual(shown | inline, commands)
        for command, option in [*re.findall(r"`([a-z]+) (--[a-z-]+)`", section),
                                ("unregister", "--forget"), ("relink", "--company")]:
            self.assertIn(option, section)
            self.assertIn(option, run(WORKSPACE, command, "--help")[1])
        rows = section.split("| Words |")[1].split("\n\n")[0].splitlines()[2:]
        explained = {w for row in rows
                     for w in re.findall(r"\*\*(.+?)\*\*", row.split("|")[1])}
        for words in explained:
            with self.subTest(words=words):
                self.assertIn(words.replace("&lt;date&gt;", "{read_at}"), source)
        # and the other way: what the counting line and a status can say
        counts = source.split("counts = (f'")[1].split("counts +=")[0]
        printed = set(re.findall(r"([a-z][a-z ]*) \{", counts)) - {"read", "unbound folders"}
        printed |= set(re.findall(r"counts \+= f'; ([a-z, ]+) \{", source)) - {"read range"}
        status = re.search(r"status = 'stale' if .*? else (.*)", source).group(1)
        printed |= set(re.findall(r"'([a-z ]+)'", status)) - {"not verified"}
        printed.add(re.search(r"local_warning = '(.+?)'", source).group(1))
        self.assertLessEqual({"stale", "not searched", "verified"}, printed)
        self.assertEqual(printed, explained - {"as read on &lt;date&gt;, not verified",
                                               "Incomplete coverage"})
        for quoted in ("If confirmed: confirm ", "Possible match: ", "specify --layout ",
                       "wait for sync", "repair --restart-checkpoints", "matching rows; ",
                       "Incomplete coverage; ", "waiting for your confirmation: ",
                       "Cannot forget a permanent cowork ID.", "confirmed; run refresh",
                       "registration changed; run refresh", "forgotten, run refresh",
                       "has a project stamp", "looks like an older project; still ignored",
                       "missing folder", "lines omitted", "unplaced rows ", "skipped tables ",
                       "Registered "):
            self.assertIn(quoted.strip(), self.guide)
            self.assertIn(quoted, source)

    def test_its_links_lead_somewhere(self):
        self.assertEqual(set(re.findall(r"\]\(([^)#]*)[)#]", self.guide)),
                         {"", "README.md"})  # beside it in the repository

        def anchors(text):
            return {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                    for h in re.findall(r"^#+ (.+)$", text, re.M)}
        readme = (TEMPLATE / "README.md").read_text(encoding="utf-8")
        links = re.findall(r"\]\((README\.md)?#([\w-]+)\)", self.guide)
        self.assertGreater(len(links), 12)
        for other, anchor in links:
            self.assertIn(anchor, anchors(readme if other else self.guide))
        for number in re.findall(r"\[rule (\d+)\]", self.guide):
            self.assertIn(f"\n**{number}. ", readme)


class Project(Case):

    def setUp(self):
        super().setUp()
        code, out = self.create()
        self.assertEqual(code, 0, out)
        self.proj = self.tmp / "Cowork-Acme-Quay"

    def put(self, rel, content=b"x"):
        path = self.proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return rel

    def file(self, rel, content=b"x"):
        """What a filing command does: put the file there, record its hash."""
        self.put(rel, content)
        hashes.record_first(self.proj, {rel: digest(content)}, "ingest")
        return rel

    def tool(self, name, *args):
        return run(self.proj / "80_tools" / (name + ".py"), *args)

    def scan(self, *args):
        return self.tool("update_index", "--diff", *args)

    def reindex(self, *args):
        return self.tool("update_index", *args)

    def stamp(self):
        return json.loads((self.proj / "00_AI_context/TEMPLATE.json")
                          .read_text(encoding="utf-8"))

    def tree(self):
        return {p.relative_to(self.proj).as_posix(): p.read_bytes()
                for p in self.proj.rglob("*") if p.is_file()}


# --------------------------------------------------------------------------
# creation
# --------------------------------------------------------------------------

class Creation(Case):

    def test_fresh_project_is_complete_and_clean(self):
        code, out = self.create()
        self.assertEqual(code, 0, out)
        proj = self.tmp / "Cowork-Acme-Quay"
        for d in index.REQUIRED_DIRS:
            self.assertTrue((proj / d).is_dir(), d)
        for absent in ("10_contract", "40_revisions", "VERSION"):
            self.assertFalse((proj / absent).exists(), absent)
        self.assertEqual(list(proj.rglob(".gitkeep")), [])
        for p in proj.rglob("*.md"):
            text = p.read_text(encoding="utf-8")
            self.assertNotIn("{{", text, p)
            if p.name != "STARTUP.md":
                self.assertNotIn("[[", text, p)
        code, out = run(proj / "80_tools/update_index.py", "--diff")
        self.assertEqual(code, 0, out)
        self.assertIn("Clean", out)
        self.assertEqual(list(proj.rglob("__pycache__")), [])

    def test_no_file_records_a_category(self):
        self.create()
        stamp = (self.tmp / "Cowork-Acme-Quay/00_AI_context/TEMPLATE.json"
                 ).read_text(encoding="utf-8").lower()
        for word in ("category", "consultant", "contractor", "author"):
            self.assertNotIn(word, stamp)

    def test_values_are_stored_as_given_and_replaced_only_in_the_name(self):
        code, out = self.create("North-Sea Works", "Pier: phase 2", client="A/B & Co")
        self.assertEqual(code, 0, out)
        proj = self.tmp / "Cowork-North_Sea_Works-Pier_phase_2"
        self.assertEqual(proj.name.count("-"), 2)
        stamp = json.loads((proj / "00_AI_context/TEMPLATE.json").read_text())
        m = stamp["mapping"]
        self.assertEqual((m["COMPANY"], m["SHORT_NAME"], m["CLIENT"], m["PROJECT_FOLDER"]),
                         ("North-Sea Works", "Pier: phase 2", "A/B & Co", proj.name))
        self.assertEqual((stamp["template"], stamp["version"]),
                         ("cowork", (TEMPLATE / "VERSION").read_text().strip()))

    def test_an_unknown_client_stays_blank_in_the_stamp(self):
        self.assertEqual(self.create(client="")[0], 0)
        proj = self.tmp / "Cowork-Acme-Quay"
        stamp = json.loads((proj / "00_AI_context/TEMPLATE.json").read_text())
        self.assertEqual(stamp["mapping"]["CLIENT"], "")
        self.assertIn("Client: not recorded.", (proj / "CLAUDE.md").read_text())

    def test_collisions_are_refused_and_change_nothing(self):
        self.create("Acme", "Quay-Wall")
        before = {p: p.stat().st_mtime_ns for p in self.tmp.rglob("*")}
        for company, short, client in (
                ("Acme", "Quay-Wall", "Harbour Board"),
                ("Acme", "Quay-Wall", "Another Client"),
                ("ACME", "quay-wall", "Harbour Board"),
                ("Acme", "Quay Wall", "Harbour Board")):  # same after replacing
            with self.subTest(company=company, short=short):
                code, out = self.create(company, short, client=client)
                self.assertNotEqual(code, 0)
                self.assertIn("already exists", out)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.tmp.rglob("*")})

    def test_a_reused_name_gets_a_new_id(self):
        ids = []
        for _ in range(2):
            self.create()
            proj = self.tmp / "Cowork-Acme-Quay"
            ids.append(json.loads((proj / "00_AI_context/TEMPLATE.json")
                                  .read_text())["mapping"]["PROJECT_ID"])
            proj.rename(self.tmp / f"archived{len(ids)}")
        self.assertEqual(len(set(ids)), 2)

    def test_a_long_root_on_the_other_machine_is_refused(self):
        root = "C:\\Users\\someone\\" + "d" * 90
        code, out = self.create("Acme", "Quay", "--sync-root", root)
        self.assertNotEqual(code, 0)
        self.assertIn("too long", out)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_only_a_project_for_windows_has_the_short_limit(self):
        mac = "/Users/someone/" + "d" * 90
        name = "Cowork-Acme-Quay"
        self.assertGreater(paths.creation_excess([mac], name), 0)
        self.assertEqual(paths.creation_excess([mac], name, windows=False), 0)
        code, out = self.create("Acme", "Quay", "--sync-root", mac, "--windows")
        self.assertNotEqual(code, 0)
        self.assertIn("too long", out)
        self.assertEqual(list(self.tmp.iterdir()), [])
        for short, extra, says in (("Quay", ("--sync-root", mac), "no"),
                                   ("Dock", ("--windows",), "yes"),
                                   ("Pier", ("--sync-root", "D:\\Jobs"), "yes"),
                                   ("Lock", ("--sync-root", "\\\\server\\jobs"), "yes")):
            with self.subTest(short=short):
                code, out = self.create("Acme", short, *extra)
                self.assertEqual(code, 0, out)
                stamp = json.loads((self.tmp / f"Cowork-Acme-{short}" /
                                    "00_AI_context/TEMPLATE.json").read_text())
                self.assertEqual(stamp["mapping"]["WINDOWS"], says)
        code, out = self.create("Acme", "Far", "--sync-root", "/" + "d" * 300)
        self.assertNotEqual(code, 0)
        self.assertIn("too long", out)

    def test_the_proposed_shorter_name_fits(self):
        room = 0
        while not paths.creation_excess(["C:\\" + "d" * (room + 1)], "Cowork-Acme-Quay_wall"):
            room += 1
        root = "C:\\" + "d" * room
        code, out = self.create("Acme", "Quay wall north", "--sync-root", root)
        self.assertNotEqual(code, 0)
        proposed = out.split('--short-name "')[1].split('"')[0]
        code, out = self.create("Acme", proposed, "--sync-root", root)
        self.assertEqual(code, 0, out)

    def test_bad_input_is_refused_before_anything_is_made(self):
        for args in (("", "Quay"), ("Acme", ""), ("---", "Quay"),
                     ("Acme", "two\nlines"), ("Acme", "{{CLIENT}}"),
                     ("Acme", "Quay", "--force"), ("Acme", "Quay", "--owner", "x" * 201)):
            with self.subTest(args=args):
                self.assertNotEqual(self.create(*args)[0], 0)
        self.assertNotEqual(self.create(parent=self.tmp / "absent")[0], 0)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_the_new_options_are_refused_for_the_other_templates(self):
        code, out = run(NEW_PROJECT, self.tmp / "p", "--company", "Acme")
        self.assertNotEqual(code, 0)
        self.assertFalse((self.tmp / "p").exists())


# --------------------------------------------------------------------------
# layout and start-up text
# --------------------------------------------------------------------------

class Startup(Project):

    def test_interface(self):
        self.assertEqual(layout.FROZEN_ZONES,
                         ("10_contract", "20_basis", "30_exchange", "40_revisions"))
        self.assertEqual(set(layout.LOG_FILES), {
            f"{z}/LOG.{e}" for z in ("30_exchange", "40_revisions")
            for e in ("jsonl", "md")})
        deep = self.proj / "50_working/drafts"
        self.assertEqual(layout.find_root(deep), self.proj)
        self.assertEqual(layout.find_root(self.proj / "README.md"), self.proj)
        with self.assertRaises(FileNotFoundError):
            layout.find_root(self.tmp)
        self.assertIsNone(layout.check_startup(self.proj))

    def test_both_files_are_identical_and_within_budget(self):
        claude = (self.proj / "CLAUDE.md").read_bytes()
        self.assertEqual(claude, (self.proj / "AGENTS.md").read_bytes())
        self.assertLessEqual(len(claude), 8 * 1024)
        # The longest names creation accepts must fit too.
        source = (TEMPLATE / "80_tools/STARTUP.md").read_bytes()
        self.assertLessEqual(len(source) + 3 * 200 * 4, 8 * 1024)

    def test_the_invariants_are_in_the_text_itself(self):
        text = " ".join((self.proj / "CLAUDE.md").read_text(encoding="utf-8").split())
        for phrase in ("Frozen folders are never changed", "filed once, under that party",
                       "authorises every freeze and every release",
                       "Check for other clients' content", "One writer at a time",
                       "read it again from disk", "Delete nothing",
                       "Never read a growing file whole",
                       "write nothing by hand"):
            self.assertIn(phrase, text)
        self.assertNotIn("@", text)  # an import line is not followed

    def refused(self):
        """Every writing tool refuses, and writes nothing."""
        rel = self.put("20_basis/std.txt", b"s")
        before = self.tree()
        with self.assertRaises(layout.StartupError) as caught:
            layout.check_startup(self.proj)
        self.assertTrue(caught.exception.reason)
        for name in ("update_index", "extract_text"):
            code, out = self.tool(name)
            self.assertEqual(code, 2, out)
        with self.assertRaises(layout.StartupError):
            hashes.record_first(self.proj, {rel: digest(b"s")}, "ingest")
        self.assertEqual(before, self.tree())
        code, out = self.scan()
        self.assertEqual(code, 1, out)
        self.assertIn("START-UP FILES", out)

    def test_missing_file(self):
        (self.proj / "AGENTS.md").unlink()
        self.refused()

    def test_changed_file(self):
        with open(self.proj / "CLAUDE.md", "a") as f:
            f.write("One more rule.\n")
        self.refused()

    def test_two_matching_old_files(self):
        old = (self.proj / "CLAUDE.md").read_bytes().replace(b"Delete nothing", b"Tidy up")
        for name in ("CLAUDE.md", "AGENTS.md"):
            (self.proj / name).write_bytes(old)
        self.refused()

    def test_edited_source_with_files_generated_from_it(self):
        for name in ("80_tools/STARTUP.md", "CLAUDE.md", "AGENTS.md"):
            data = (self.proj / name).read_bytes()
            (self.proj / name).write_bytes(data.replace(b"Delete nothing", b"Tidy up"))
        self.refused()

    def test_line_endings_alone_are_not_a_change(self):
        data = (self.proj / "CLAUDE.md").read_bytes()
        (self.proj / "CLAUDE.md").write_bytes(data.replace(b"\n", b"\r\n"))
        layout.check_startup(self.proj)

    def test_write_restores_and_keeps_what_was_there(self):
        (self.proj / "CLAUDE.md").write_bytes(b"typed by hand")
        (self.proj / "AGENTS.md").unlink()
        code, out = self.tool("startup", "--write")
        self.assertEqual(code, 0, out)
        layout.check_startup(self.proj)
        self.assertEqual((self.proj / "_to_delete/CLAUDE-replaced-1.md").read_bytes(),
                         b"typed by hand")

    def test_write_changes_nothing_while_there_is_a_link(self):
        (self.proj / "AGENTS.md").write_bytes(b"old")
        target = self.proj / "50_working/real"
        target.mkdir(parents=True)
        for link in ("_to_delete/x", "_to_delete", "90_temp/x"):
            with self.subTest(link=link):
                path, aside = self.proj / link, self.tmp / "aside"
                if path.exists():
                    path.rename(aside)
                path.parent.mkdir(exist_ok=True)
                try:
                    path.symlink_to(target, target_is_directory=True)
                except OSError:
                    self.skipTest("this machine makes no links")
                code, out = self.tool("startup", "--write")
                self.assertEqual(code, 2, out)
                self.assertIn("is a link", out)
                self.assertEqual((self.proj / "AGENTS.md").read_bytes(), b"old")
                self.assertEqual(list(target.iterdir()), [])
                path.unlink()
                if aside.exists():
                    aside.rename(path)

    def test_an_upgrade_keeps_the_identity_and_needs_new_startup_files(self):
        box = self.tmp / "box" / "templates"
        shutil.copytree(TEMPLATE, box / "cowork",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (box / "cowork/VERSION").write_text("0.1.2\n")
        before = self.stamp()
        code, out = run(UPGRADE, self.proj, env={"COWORK_TEMPLATES_DIR": str(box)})
        self.assertEqual(code, 0, out)
        after = self.stamp()
        self.assertEqual(after["version"], "0.1.2")
        self.assertEqual(after["mapping"], before["mapping"])
        self.assertTrue((self.proj / "AGENTS.md").exists())
        with self.assertRaises(layout.StartupError):
            layout.check_startup(self.proj)
        self.assertEqual(self.tool("startup", "--write")[0], 0)
        self.assertIn("0.1.2", (self.proj / "AGENTS.md").read_text())


# --------------------------------------------------------------------------
# first hashes
# --------------------------------------------------------------------------

class FirstHashes(Project):

    REL = "30_exchange/received/skylark/offer.pdf"

    def test_altered_then_reindexed_twice_is_still_reported(self):
        self.file(self.REL, b"original")
        self.reindex()
        self.assertEqual(self.scan()[0], 0)
        self.put(self.REL, b"altered!")
        for _ in range(2):
            code, out = self.reindex()
            self.assertEqual(code, 0, out)
            self.assertIn(f"ALTERED  {self.REL}", out)
            code, out = self.scan()
            self.assertEqual(code, 1, out)
            self.assertIn(f"ALTERED  {self.REL}", out)
            self.assertNotIn("Clean", out)
        self.assertEqual(hashes.load(self.proj)[0]["sha256"], digest(b"original"))

    def test_missing_file_is_reported_after_reindex(self):
        self.file(self.REL)
        self.reindex()
        (self.proj / self.REL).unlink()
        self.reindex()
        code, out = self.scan()
        self.assertEqual(code, 1)
        self.assertIn(f"GONE     {self.REL}", out)

    def test_a_ruling_covers_only_the_content_ruled_on(self):
        self.file(self.REL, b"original")
        self.put(self.REL, b"altered")
        before = (self.proj / hashes.HASHES).read_bytes()
        code, out = self.tool("hashes", "rule", self.REL, "--note", "Owner: re-saved")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.proj / hashes.HASHES).read_bytes().startswith(before))
        self.reindex()
        self.assertEqual(self.scan()[0], 0)
        self.put(self.REL, b"altered again")
        self.reindex()
        self.assertIn("ALTERED", self.scan()[1])

    def test_a_ruling_needs_something_to_rule_on(self):
        self.file(self.REL)
        self.put("20_basis/loose.txt")
        for args in ((self.REL, "--note", "fine"),
                     ("20_basis/loose.txt", "--note", "fine")):
            self.assertEqual(self.tool("hashes", "rule", *args)[0], 2)
        (self.proj / self.REL).unlink()
        self.assertEqual(self.tool("hashes", "rule", self.REL, "--note", " ")[0], 2)
        self.assertEqual(
            self.tool("hashes", "rule", self.REL, "--note", "Owner removed it")[0], 0)
        self.assertEqual(self.tool("hashes", "check")[1].count("GONE"), 0)

    def test_unrecorded_is_reported_every_time_and_never_recorded_by_the_scan(self):
        self.put(self.REL)
        for _ in range(2):
            self.reindex()
            code, out = self.scan()
            self.assertEqual(code, 1)
            self.assertIn(f"UNRECORDED  {self.REL}", out)
        self.assertEqual((self.proj / hashes.HASHES).read_bytes(), b"")

    def test_logs_are_not_payload_but_a_received_log_file_is(self):
        self.put("40_revisions/LOG.jsonl", b"{}\n")
        self.put("40_revisions/LOG.md", b"x\n")
        self.put("30_exchange/LOG.jsonl", b"{}\n")
        self.reindex()
        self.assertEqual(self.scan()[0], 0)
        self.put("30_exchange/received/skylark/LOG.jsonl")
        self.reindex()
        self.assertIn("UNRECORDED  30_exchange/received/skylark/LOG.jsonl", self.scan()[1])
        with self.assertRaises(hashes.HashError):
            hashes.record_first(self.proj, {"30_exchange/LOG.jsonl": digest(b"{}\n")}, "x")

    def test_the_recorder_is_all_or_nothing_and_can_be_repeated(self):
        a, b = self.put("20_basis/a.txt", b"a"), self.put("20_basis/b.txt", b"b")
        with self.assertRaises(hashes.HashError):
            hashes.record_first(self.proj, {a: digest(b"a"), b: digest(b"other")}, "ingest")
        self.assertEqual(hashes.load(self.proj), [])
        files = {a: digest(b"a"), b: digest(b"b")}
        self.assertEqual(hashes.record_first(self.proj, files, "ingest"), [a, b])
        self.assertEqual(hashes.record_first(self.proj, files, "ingest"), [])
        self.put(a, b"replaced")
        with self.assertRaises(hashes.HashError):
            hashes.record_first(self.proj, {a: digest(b"replaced")}, "ingest")
        for bad in ("50_working/x.txt", "20_basis/../50_working/x.txt", "20_basis/absent.txt"):
            with self.assertRaises(hashes.HashError):
                hashes.record_first(self.proj, {bad: digest(b"")}, "ingest")

    def test_a_name_the_scan_passes_over_is_refused_with_its_whole_batch(self):
        good = self.put("20_basis/a.txt", b"a")
        for name in ("export.tmp", ".hidden", ".folder/a.txt", "~$a.docx",
                     "__pycache__/a.txt"):
            rel = self.put(f"30_exchange/received/skylark/{name}", b"x")
            with self.subTest(name=name):
                with self.assertRaises(hashes.HashError):
                    hashes.check_name(rel)
                with self.assertRaises(hashes.HashError):
                    hashes.record_first(self.proj, {good: digest(b"a"),
                                                    rel: digest(b"x")}, "ingest")
        self.assertEqual(hashes.load(self.proj), [])
        hashes.check_name("30_exchange/received/skylark/~offer.pdf")

    def test_two_first_hashes_are_reported_in_every_frozen_zone_until_ruled_on(self):
        rels = ("20_basis/a.txt", self.REL, "40_revisions/pump/R01/returns/a.docx")
        for rel in rels:
            self.file(rel, b"mine")
            with open(self.proj / hashes.HASHES, "a") as f:
                f.write(json.dumps({"id": "x", "kind": "first", "path": rel,
                                    "sha256": digest(b"theirs"), "by": "x"}) + "\n")
        self.assertEqual(self.reindex()[0], 0)
        code, out = self.scan()
        self.assertEqual(code, 1, out)
        for rel in rels:
            self.assertIn(f"RIVAL    {rel}", out)
            self.assertEqual(
                self.tool("hashes", "rule", rel, "--note", "Owner: mine")[0], 0)
        self.reindex()
        self.assertEqual(self.scan()[0], 0)

    def test_no_ruling_while_a_record_has_a_conflict_copy(self):
        self.file(self.REL, b"original")
        self.put(self.REL, b"altered")
        for copy in ("00_AI_context/HASHES-LAPTOP7.jsonl", "30_exchange/LOG-LAPTOP7.jsonl"):
            self.put(copy)
            before = self.tree()
            code, out = self.tool("hashes", "rule", self.REL, "--note", "Owner: fine")
            self.assertEqual(code, 2, out)
            self.assertIn(copy, out)
            self.assertEqual(before, self.tree())
            (self.proj / copy).unlink()
        self.assertEqual(
            self.tool("hashes", "rule", self.REL, "--note", "Owner: fine")[0], 0)

    def test_a_record_without_a_final_newline_is_not_joined(self):
        self.file("20_basis/a.txt", b"a")
        path = self.proj / hashes.HASHES
        path.write_bytes(path.read_bytes().rstrip(b"\n"))
        self.file("20_basis/b.txt", b"b")
        self.assertEqual(len(hashes.load(self.proj)), 2)

    def test_a_damaged_record_stops_the_reindex(self):
        self.file("20_basis/a.txt", b"a")
        with open(self.proj / hashes.HASHES, "a") as f:
            f.write('{"kind": "first", "pa')
        before = self.tree()
        code, out = self.reindex()
        self.assertEqual(code, 2)
        self.assertIn("line 2 is damaged", out)
        self.assertEqual(before, self.tree())

    def test_an_edit_that_kept_size_and_time_is_found_by_a_full_read(self):
        self.file(self.REL, b"original")
        self.reindex()
        st = (self.proj / self.REL).stat()
        self.put(self.REL, b"0riginal")
        os.utime(self.proj / self.REL, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn("ALTERED", self.scan("--rehash")[1])
        self.assertIn("ALTERED", self.tool("hashes", "check")[1])


# --------------------------------------------------------------------------
# conflicts
# --------------------------------------------------------------------------

class Conflicts(Project):

    def stops(self, *words):
        before = self.tree()
        for tool in (self.scan, self.reindex):
            code, out = tool()
            self.assertEqual(code, 2, out)
            for word in ("STOP", *words):
                self.assertIn(word, out)
        self.assertEqual(before, self.tree())

    def passes(self):
        self.assertEqual(index.find_stops(self.proj), [])
        self.assertEqual(self.reindex()[0], 0)

    def test_a_copy_of_either_log_or_the_hash_record(self):
        for rel in ("30_exchange/LOG-LAPTOP7.jsonl", "30_exchange/LOG (1).jsonl",
                    "40_revisions/LOG-LAPTOP7.jsonl",
                    "30_exchange/Copy of LOG.jsonl",
                    "00_AI_context/HASHES-LAPTOP7.jsonl"):
            with self.subTest(rel=rel):
                self.put(rel)
                self.stops("SYNC CONFLICT", rel)
                (self.proj / rel).unlink()
        self.passes()

    def test_a_received_file_named_like_a_log_is_no_conflict(self):
        self.file("30_exchange/received/skylark/LOG-pump.jsonl")
        self.passes()

    def test_a_revision_of_several_files_and_two_documents_at_r03(self):
        for rel in ("pump/R03/pump_R03.docx", "pump/R03/pump_R03.pdf",
                    "pump/R03/pump_R03-annex.pdf",
                    "pump/R03/returns/pump_R03.docx", "pump/R03/returns/pump_R03 (1).docx",
                    "pump/R02/pump_R02.docx", "pump/R30/pump_R30.docx",
                    "crane/R03/crane_R03.docx"):
            self.file("40_revisions/" + rel)
        self.passes()

    def test_an_interrupted_freeze_of_several_files_can_be_run_again(self):
        files = {}
        for name in ("pump_R01.pdf", "pump_R01-annex.pdf"):
            rel = self.put(f"40_revisions/pump/R01/{name}", name.encode())
            files[rel] = digest(name.encode())
        self.passes()
        code, out = self.scan()
        self.assertEqual(code, 1)
        for rel in files:
            self.assertIn(f"UNRECORDED  {rel}", out)
        self.assertEqual(set(hashes.record_first(self.proj, files, "freeze")), set(files))
        self.reindex()
        self.assertEqual(self.scan()[0], 0)

    def test_revision_labels(self):
        for label, number in (("R01", 1), ("R30", 30), ("R100", 100)):
            self.assertEqual(index.revision_number(label), number)
        for label in ("R01A", "R1", "R001", "R00", "r01", "R01-LAPTOP7", "R01\n",
                      "01", "", "R٠١"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                index.revision_number(label)

    def test_a_bad_label_is_reported_alone_and_stops_beside_its_number(self):
        self.file("40_revisions/pump/R01A/pump.docx")
        self.file("40_revisions/pump/for review/pump.docx")
        self.reindex()
        code, out = self.scan()
        self.assertEqual(code, 1, out)
        self.assertIn("BAD REVISION  40_revisions/pump/R01A/", out)
        self.assertNotIn("for review", out)
        self.file("40_revisions/pump/R01/pump.docx")
        self.stops("COMPETING FREEZE", "R01A")

    def test_two_folders_for_one_revision(self):
        self.file("40_revisions/pump/R03/pump_R03.docx")
        self.file("40_revisions/pump/R03-LAPTOP7/pump_R03.docx", b"y")
        self.stops("COMPETING FREEZE", "R03-LAPTOP7")

    def test_another_machines_copy_inside_the_revision(self):
        self.file("40_revisions/pump/R03/pump_R03.docx")
        self.put("40_revisions/pump/R03/pump_R03-LAPTOP7.docx", b"y")
        self.stops("COMPETING FREEZE", "pump_R03-LAPTOP7.docx")

    def test_two_first_hashes_for_one_frozen_file(self):
        rel = self.file("40_revisions/pump/R03/pump_R03.docx", b"mine")
        with open(self.proj / hashes.HASHES, "a") as f:
            f.write(json.dumps({"id": "x", "kind": "first", "path": rel,
                                "sha256": digest(b"theirs"), "by": "freeze"}) + "\n")
        self.stops("COMPETING FREEZE", "two different first hashes")
        self.assertEqual(self.tool("hashes", "rule", rel, "--note", "Owner: mine")[0], 0)
        self.passes()


# --------------------------------------------------------------------------
# the scan
# --------------------------------------------------------------------------

class Scan(Project):

    def test_contract_and_revisions_appear_later_and_nothing_moves(self):
        self.file("30_exchange/received/skylark/request.pdf")
        self.reindex()
        before = set(self.tree())
        self.file("10_contract/main/agreement.pdf")
        self.file("40_revisions/pump/R01/pump_R01.docx")
        self.reindex()
        self.assertEqual(self.scan()[0], 0)
        self.assertLessEqual(before, set(self.tree()))

    def test_unknown_top_level_folder_is_reported_every_time(self):
        self.put("My notes/a.txt")
        for tool in (self.reindex, self.reindex, self.scan):
            code, out = tool()
            self.assertEqual(code, 0, out)
            self.assertIn("UNKNOWN FOLDER  My notes/", out)

    def test_missing_schema_is_reported_after_reindex(self):
        shutil.rmtree(self.proj / "00_AI_context/cases")
        (self.proj / "30_exchange/LOG.jsonl").unlink()
        self.reindex()
        code, out = self.scan()
        self.assertEqual(code, 1)
        self.assertIn("MISSING DIR   00_AI_context/cases/", out)
        self.assertIn("MISSING FILE  30_exchange/LOG.jsonl", out)

    def test_draft_inbox_and_ordinary_changes_have_their_own_lines(self):
        self.put("50_working/drafts/pump/pump.docx", b"1")
        self.put("50_working/analysis/a.csv", b"1")
        self.reindex()
        self.put("50_working/drafts/pump/pump.docx", b"2")
        self.put("50_working/analysis/a.csv", b"2")
        self.put("_inbox/new.pdf")
        self.put("90_temp/scratch.txt")
        self.put("_to_delete/old.txt")
        code, out = self.scan()
        self.assertEqual(code, 1)
        self.assertIn("DRAFT EDITED", out)
        self.assertIn("CHANGED  50_working/analysis/a.csv", out)
        self.assertIn("INBOX     _inbox/new.pdf", out)
        self.assertNotIn("scratch", out)
        self.assertNotIn("old.txt", out)

    def test_a_frozen_folder_named_like_a_skipped_one_is_scanned(self):
        self.put("30_exchange/received/skylark/90_temp/a.pdf")
        self.assertIn("skylark/90_temp/a.pdf", self.scan()[1])

    def test_descriptions_and_rolled_up_folders_survive(self):
        for n in range(12):
            self.put(f"50_working/analysis/walk/{n}.jpg")
        self.put("50_working/analysis/note.md")
        self.reindex()
        path = self.proj / index.INDEX
        text = path.read_text(encoding="utf-8")
        text = text.replace("- `50_working/analysis/note.md` — ",
                            "- `50_working/analysis/note.md` — my note")
        text = text.replace("12 media files (.jpg ×12) — ",
                            "12 media files (.jpg ×12) — north side")
        path.write_text(text, encoding="utf-8")
        self.reindex()
        text = path.read_text(encoding="utf-8")
        self.assertIn("note.md` — my note\n", text)
        self.assertEqual(text.count("(.jpg ×12) — north side"), 1)

    def test_a_damaged_manifest_is_named_and_can_be_rebuilt(self):
        (self.proj / index.MANIFEST).write_text("{")
        code, out = self.scan()
        self.assertEqual(code, 2)
        self.assertIn("--rehash", out)
        self.assertEqual(self.reindex("--rehash")[0], 0)
        self.assertEqual(self.scan()[0], 0)


# --------------------------------------------------------------------------
# path length at filing, and extraction
# --------------------------------------------------------------------------

class Filing(Project):

    def test_the_other_machines_folder_counts(self):
        rel = "30_exchange/received/skylark/" + "a" * 30 + ".pdf"
        paths.check_filing(self.proj, rel)
        stamp = self.stamp()
        stamp["mapping"]["SYNC_ROOTS"] = "C:\\" + "d" * 140
        stamp["mapping"]["WINDOWS"] = "yes"
        (self.proj / "00_AI_context/TEMPLATE.json").write_text(json.dumps(stamp))
        with self.assertRaises(paths.PathTooLong) as caught:
            paths.check_filing(self.proj, rel)
        self.assertIn("Nothing was moved", str(caught.exception))

    def test_filing_follows_the_stamp(self):
        rel = "30_exchange/received/skylark/" + "a" * 30 + ".pdf"
        for says, room, fits in (("no", 140, True), ("no", 340, False),
                                 ("yes", 140, False), (None, 140, False)):
            with self.subTest(says=says, room=room):
                stamp = self.stamp()
                stamp["mapping"].pop("WINDOWS", None)
                if says:
                    stamp["mapping"]["WINDOWS"] = says
                stamp["mapping"]["SYNC_ROOTS"] = "/" + "d" * room
                (self.proj / "00_AI_context/TEMPLATE.json").write_text(json.dumps(stamp))
                if fits:
                    paths.check_filing(self.proj, rel)
                else:
                    with self.assertRaises(paths.PathTooLong):
                        paths.check_filing(self.proj, rel)

    def test_the_limits_count_the_lock_file_and_the_text_copy(self):
        self.assertEqual(paths.excess("r", "f", "_inbox/" + "a" * 205), 0)
        self.assertEqual(paths.excess("r", "f", "_inbox/" + "a" * 206), 1)
        rel = "20_basis/" + "a" * 200
        self.assertEqual(paths.excess("r", "f", rel), 0)
        self.assertEqual(paths.excess("r", "f", "_inbox/" + "a" * 252, False), 0)
        self.assertEqual(paths.excess("r", "f", "_inbox/" + "a" * 253, False), 1)
        long_root = "r" * 20
        self.assertGreater(paths.excess(long_root, "f", rel), 0)


class Extraction(Project):

    def docx(self, rel, text):
        path = self.proj / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("word/document.xml",
                       f'<w:document xmlns:w="{ns}"><w:body><w:p><w:r><w:t>{text}'
                       f"</w:t></w:r></w:p></w:body></w:document>")

    def test_every_frozen_zone_that_exists_and_no_draft(self):
        for rel in ("30_exchange/received/skylark/a.docx", "40_revisions/pump/R01/b.docx",
                    "20_basis/c.docx", "50_working/drafts/pump/d.docx"):
            self.docx(rel, "Forty bored piles")
        source = self.tree()
        code, out = self.tool("extract_text")
        self.assertEqual(code, 0, out)
        found = {p.relative_to(self.proj / "50_working/_extracted").as_posix()
                 for p in (self.proj / "50_working/_extracted").rglob("*.md")}
        self.assertEqual(found, {"30_exchange/received/skylark/a.docx.md",
                                 "40_revisions/pump/R01/b.docx.md", "20_basis/c.docx.md"})
        text = (self.proj / "50_working/_extracted/20_basis/c.docx.md").read_text(
            encoding="utf-8")
        self.assertIn("Forty bored piles", text)
        self.assertEqual(source, {k: v for k, v in self.tree().items() if k in source})
        self.assertIn("3 already current", self.tool("extract_text")[1])


if __name__ == "__main__":
    unittest.main()
