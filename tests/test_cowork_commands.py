"""Tests for the commands of templates/cowork: cowork.py, worklog.py, the leak
check and the control files.

    python3 -m unittest discover tests          # from the repository root

Standard library only. Every project is a temporary copy.
"""

import contextlib
import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "templates" / "cowork" / "80_tools"
NAMES = ("_layout", "_names", "_paths", "_control", "_leaks", "extract_text",
         "hashes", "update_index", "log", "cowork", "worklog")
with patch.dict(sys.modules), patch.object(sys, "path", [str(TOOLS), *sys.path]), \
        patch.object(sys, "dont_write_bytecode", True):
    for _name in NAMES:
        sys.modules.pop(_name, None)
    m = {n: importlib.import_module(n) for n in NAMES}
cowork, log, hashes, worklog = m["cowork"], m["log"], m["hashes"], m["worklog"]
names, leaks, layout, index = m["_names"], m["_leaks"], m["_layout"], m["update_index"]

DONE, FOUND, REFUSED, SHOWN = 0, 1, 2, 3
W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


class Killed(BaseException):
    """Stands for a process that stops: nothing in the tools catches it."""


def package(parts):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        for name, part in parts.items():
            z.writestr(name, part)
    return data.getvalue()


def docx(path, body, footer=None, picture=False):
    """body: [(text, heading level or 0)]; each text is split over two runs."""
    def p(text, level=0):
        style = f'<w:pPr><w:pStyle w:val="Heading{level}"/></w:pPr>' if level else ""
        cut = len(text) // 2
        return f"<w:p>{style}" + "".join(
            f'<w:r><w:t xml:space="preserve">{t}</w:t></w:r>'
            for t in (text[:cut], text[cut:])) + "</w:p>"
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", f'<w:document xmlns:w="{W}"><w:body>'
                   + "".join(p(*b) for b in body) + "</w:body></w:document>")
        if footer:
            z.writestr("word/footer1.xml",
                       f'<w:ftr xmlns:w="{W}">{p(footer)}</w:ftr>')
        if picture:
            z.writestr("word/media/image1.png", b"\x89PNG")
    return path


class Case(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        subprocess.run([sys.executable, ROOT / "bin/new_project.py", temp.name,
                        "--template", "cowork", "--company", "Finch",
                        "--short-name", "Pier", "--client", "Harbour Board"],
                       check=True, capture_output=True)
        cls.fresh = Path(temp.name).resolve() / "Cowork-Finch-Pier"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "Cowork-Finch-Pier"
        shutil.copytree(self.fresh, self.root)

    # -- helpers ------------------------------------------------------------

    def put(self, rel, data=b"x"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return rel

    def run_tool(self, tool, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tool.main(["--root", str(self.root), *map(str, args)])
        return code, out.getvalue()

    def cw(self, *args, expect=DONE):
        code, out = self.run_tool(cowork, *args)
        self.assertEqual(code, expect, out)
        return out

    def cli(self, *args):
        """As a session runs it: a new process, the project's own copy."""
        done = subprocess.run([sys.executable, self.root / "80_tools/cowork.py",
                               *map(str, args)], capture_output=True, text=True,
                              encoding="utf-8")
        return done.returncode, done.stdout + done.stderr

    def scan(self):
        done = subprocess.run([sys.executable, self.root / "80_tools/update_index.py",
                               "--diff"], capture_output=True, text=True,
                              encoding="utf-8")
        return done.returncode, done.stdout + done.stderr

    def views(self, kind=None):
        return [v for v in log.state(log.load(self.root)).values()
                if kind in (None, v["kind"])]

    def frozen(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes()
                for z in layout.FROZEN_ZONES for p in (self.root / z).rglob("*")
                if p.is_file()}

    def draft(self, slug="pump", text="# Pump\n\n## Scope\nOurs\n", name=None):
        """A document with a control file, no shell, and one draft file."""
        if not (self.root / f"00_AI_context/documents/{slug}.md").exists():
            self.cw("start", slug, "--title", slug.title() + " report")
        return self.put(f"50_working/drafts/{slug}/{name or slug + '.md'}", text)

    def freeze(self, slug="pump", text=None, **kw):
        self.draft(slug, text or f"revision {len(self.views('freeze'))}")
        self.cw("freeze", slug, *[a for k, v in kw.items() for a in (f"--{k}", v)])

    def release(self, *files, slug="pump", to="Skylark", purpose="formal", rev=None,
                extra=()):
        """Show, then approve. Returns the log row."""
        args = ["issue", slug, "--to", to, "--purpose", purpose, *extra]
        for f in files:
            args += ["--file", f]
        if rev:
            args += ["--rev", rev]
        self.cw(*args, "--approve", self.code(*args))
        return self.views()[-1] if purpose == "review" else self.views("issue")[-1]

    def code(self, *args):
        return self.cw(*args, expect=SHOWN).split("--approve ")[1].split()[0]

    def protect(self, slug, *rows):
        path = self.root / f"00_AI_context/documents/{slug}.md"
        text = path.read_text(encoding="utf-8")
        head = "| Heading | Status | Notes |\n|---|---|---|\n"
        self.assertIn(head, text)
        path.write_text(text.replace(head, head + "".join(
            f"| {h} | {s} | |\n" for h, s in rows)), encoding="utf-8")

    def shell(self, rel="20_basis/shells/report.docx", terms=("Wren Ltd", "W-77"),
              **kw):
        source = docx(self.root / "_inbox" / Path(rel).name,
                      kw.pop("body", [("Report", 1), ("Text", 0)]), **kw)
        self.cw("ingest", source, "--basis", "--folder", Path(rel).parent.name)
        self.context(rel, terms)
        return rel

    def context(self, rel, terms):
        self.put(f"00_AI_context/datasets/{Path(rel).stem}.md",
                 f"# Shell\n\n- **Path(s):** `{rel}`\n\n### Terms to check for\n\n"
                 "> - guidance\n\n" + "".join(f"- `{t}`\n" for t in terms))

    def kill(self, target, name, *args):
        with patch.object(target, name, side_effect=Killed), self.assertRaises(Killed):
            self.run_tool(cowork, *args)

    def whole(self):
        """Every file of the project but the caches, to show that nothing changed."""
        return {p: p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and "__pycache__" not in p.parts}

    def internal(self, *lines):
        path = self.root / "00_AI_context/PROJECT.md"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("## Open questions", "".join(
            f"- {line}\n" for line in lines) + "\n## Open questions"), encoding="utf-8")


# --------------------------------------------------------------------------
# ingest
# --------------------------------------------------------------------------

class Ingest(Case):

    def test_a_batch_is_one_receipt_with_unchanged_names(self):
        self.put("_inbox/Offer No 7.txt", "offer")
        self.put("_inbox/walk/1.jpg", "photo")
        self.put("_inbox/walk/.DS_Store")
        out = self.cw("ingest", "_inbox/Offer No 7.txt", "_inbox/walk", "--party",
                      "Skylark", "--subject", "Pump offer", "--type", "quotation",
                      "--document-date", "2026-11-02", "--backfilled")
        row, = self.views()
        base = "30_exchange/received/Skylark/"
        self.assertEqual(row["files"], [base + "Offer No 7.txt", base + "walk/1.jpg"])
        self.assertEqual((row["document_date"], row["received_date"], row["date"]),
                         ("2026-11-02", "", ""))
        self.assertTrue(row["backfilled"])
        self.assertIn("left blank", out)
        self.assertEqual(set(hashes.history(hashes.load(self.root))), set(row["files"]))
        self.assertFalse((self.root / "_inbox/Offer No 7.txt").exists())
        self.assertEqual((self.root / "_to_delete/filed/Offer No 7.txt").read_text(),
                         "offer")
        self.assertEqual(self.scan()[0], 0)
        self.assertEqual(log.check(self.root), [])

    def test_a_contract_appears_later_and_no_path_changes(self):
        self.cw("ingest", self.put("_inbox/ask.txt", "ask"), "--party", "Skylark",
                "--subject", "Request")
        before = self.frozen()
        self.assertFalse((self.root / "10_contract").exists())
        self.cw("ingest", self.put("_inbox/deed.txt", "deed"), "--contract",
                "--party", "skylark", "--subject", "Agreement", "--received", "2026-12-01")
        self.freeze()
        after = self.frozen()
        for rel, data in before.items():
            if rel not in layout.LOG_FILES:
                self.assertEqual(after[rel], data)
        self.assertIn("10_contract/Skylark/deed.txt", after)
        self.assertIn("40_revisions/pump/R01/pump.md", after)
        self.assertEqual(self.views("receipt")[-1]["received_date"], "2026-12-01")
        self.assertEqual(self.scan()[0], 0)

    def test_basis_gets_no_row(self):
        self.cw("ingest", self.put("_inbox/std.txt"), "--basis")
        self.assertEqual(self.views(), [])
        self.assertIn("20_basis/std.txt", hashes.history(hashes.load(self.root)))
        self.put("_inbox/other.txt", "other")
        self.cw("ingest", "_inbox/other.txt", "--basis", "--party", "Skylark",
                expect=REFUSED)

    def test_a_return_goes_with_its_revision(self):
        self.freeze()
        self.cw("ingest", self.put("_inbox/pump marked.md", "marked"), "--return-on",
                "pump", "R01", "--party", "Skylark", "--subject", "Comments")
        row, = self.views("return")
        self.assertEqual(row["files"], ["40_revisions/pump/R01/returns/pump marked.md"])
        self.cw("ingest", self.put("_inbox/b.md", "b"), "--return-on", "pump", "R02",
                "--party", "Skylark", "--subject", "Comments", expect=REFUSED)

    def test_filed_once(self):
        self.cw("ingest", self.put("_inbox/a.txt", "same"), "--party", "Skylark",
                "--subject", "A")
        before = self.frozen()
        self.put("_inbox/copy.txt", "same")
        for args in (["30_exchange/received/Skylark/a.txt", "--party", "Skylark",
                      "--contract", "--subject", "A"],
                     ["30_exchange/received/Skylark/a.txt", "--basis"]):
            with self.subTest(args=args):
                self.cw("ingest", *args, expect=REFUSED)
        self.assertEqual(before, self.frozen())
        # Another party sending the same file is another fact.
        self.cw("ingest", "_inbox/copy.txt", "--party", "Heron", "--subject", "A")

    def test_a_second_arrival_is_a_receipt_of_its_own_with_one_copy(self):
        """Design rule 4, for a filed path named directly and for a mixed batch."""
        args = ["--party", "Skylark", "--subject", "Plan"]
        self.cw("ingest", self.put("_inbox/plan.txt", "plan"), *args)
        filed = "30_exchange/received/Skylark/plan.txt"
        self.cw("ingest", filed, *args)
        self.cw("ingest", self.put("_inbox/letter.txt", "letter"),
                self.put("_inbox/Plan again.txt", "plan"), "--party", "SKYLARK",
                "--subject", "Letter")
        rows = self.views("receipt")
        self.assertEqual([r["files"] for r in rows], [
            [filed], [], ["30_exchange/received/Skylark/letter.txt"]])
        again = {"path": filed, "sha256": cowork.sha(b"plan")}
        self.assertEqual([r.get("also") for r in rows], [
            None, [{**again, "as": "plan.txt"}], [{**again, "as": "Plan again.txt"}]])
        self.assertEqual([k for k, v in self.frozen().items() if v == b"plan"], [filed])
        self.assertFalse((self.root / "_inbox/Plan again.txt").exists())
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))

    def test_a_markup_is_kept_once_as_return_or_as_receipt(self):
        self.freeze()
        args = ["--party", "Skylark", "--subject", "Comments"]
        back = ["--return-on", "pump", "R01"]
        kept = "40_revisions/pump/R01/returns/m.txt"
        self.cw("ingest", self.put("_inbox/m.txt", "markup"), *args, *back)
        # The same file again: on this and the next revision, in another folder,
        # and as a receipt, alone and with a letter. Always one copy.
        self.freeze()
        for more in (back, ["--return-on", "pump", "R02"], [*back, "--folder", "new"], []):
            self.cw("ingest", self.put("_inbox/m.txt", "markup"), *args, *more)
        self.cw("ingest", self.put("_inbox/m.txt", "markup"),
                self.put("_inbox/l.txt", "letter"), *args)
        also = [{"path": kept, "sha256": cowork.sha(b"markup"), "as": "m.txt"}]
        self.assertEqual([(r["rev"], r["files"], r.get("also")) for r in self.views("return")],
                         [("R01", [kept], None), ("R01", [], also), ("R02", [], also),
                          ("R01", [], also)])
        self.assertEqual([(r["files"], r["also"]) for r in self.views("receipt")], [
            ([], also), (["30_exchange/received/Skylark/l.txt"], also)])
        self.assertIn(kept, (self.root / "30_exchange/LOG.md").read_text(encoding="utf-8"))
        self.assertEqual([k for k, v in self.frozen().items() if v == b"markup"], [kept])
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))

    def test_what_cannot_be_logged_is_refused_before_the_marker(self):
        filed = self.put("30_exchange/received/Skylark/a.txt", "old")
        self.cw("ingest", filed, "--party", "Skylark", "--subject", "A")
        (self.root / filed).unlink()
        self.cw("ingest", self.put("_inbox/a.txt", "new"), "--party", "Skylark",
                "--subject", "A", expect=REFUSED)
        old = ["--party", "Skylark", "--subject", "P", "--doc", "p", "--backfilled"]
        for n in (1, 2):
            self.cw("ingest", self.put(f"_inbox/{n}.txt", str(n)), *old,
                    "--already-sent", f"2026-0{n}-01")
        first = self.views("issue")[0]["id"]
        self.assertIn("predecessor", self.cw(
            "ingest", self.put("_inbox/3.txt", "3"), *old, "--already-sent",
            "2026-03-01", "--supersedes", first, expect=REFUSED))
        self.assertFalse((self.root / names.PENDING).exists())
        self.assertFalse((self.root / "30_exchange/issued/Skylark/2026-03-01").exists())

    def test_a_past_issue_is_neither_future_nor_silently_internal(self):
        self.put("_inbox/p.txt", "p")
        args = ["ingest", "_inbox/p.txt", "--party", "Skylark", "--subject", "P",
                "--doc", "p", "--backfilled", "--already-sent"]
        self.assertIn("future", self.cw(*args, "2999-01-01", expect=REFUSED))
        self.cw("ingest", "_inbox/p.txt", "--party", "Skylark", "--subject", "P",
                "--received", "2999-01-01", expect=REFUSED)
        self.internal("`p.txt`")
        self.assertIn("really went out", self.cw(*args, "2026-01-01", expect=REFUSED))
        self.assertEqual(self.views(), [])
        self.cw(*args, "2026-01-01", "--internal-went-out")
        self.assertIn("confirms", self.views("issue")[0]["note"])

    def test_a_resend_is_matched_by_name_among_equal_files(self):
        args = ["--party", "Skylark", "--subject", "S"]
        files = [self.put(f"_inbox/{n}.txt", "equal") for n in ("dup", "other")]
        self.cw("ingest", *files, *args)
        self.assertEqual(len(self.views()[0]["files"]), 2)
        self.cw("ingest", self.put("_inbox/other.txt", "equal"), *args)
        also, = self.views()[1]["also"]
        self.assertEqual((also["path"], also["as"]),
                         ("30_exchange/received/Skylark/other.txt", "other.txt"))

    def test_a_resend_is_matched_by_folder_among_equal_files(self):
        args = ["--party", "Skylark", "--subject", "S"]
        for _ in range(2):
            for side in ("East", "West"):
                self.put(f"_inbox/{side}/d.txt", "equal")
            self.cw("ingest", "_inbox/East", "_inbox/West", *args)
            self.assertFalse((self.root / "_inbox/West/d.txt").exists())
        base = "30_exchange/received/Skylark/"
        self.assertEqual([(a["path"], a["as"]) for a in self.views()[1]["also"]], [
            (base + "East/d.txt", "East/d.txt"), (base + "West/d.txt", "West/d.txt")])

    def test_a_contract_package_may_hold_a_file_received_before(self):
        args = ["--party", "Skylark", "--subject", "Agreement"]
        self.cw("ingest", self.put("_inbox/drawing.md", "drawing"), *args)
        self.cw("ingest", self.put("_inbox/drawing.md", "drawing"), "--contract", *args,
                expect=REFUSED)  # nothing new would go to 10_contract/
        self.cw("ingest", self.put("_inbox/signed.txt", "signed"),
                "_inbox/drawing.md", "--contract", *args)
        row = self.views()[-1]
        self.assertEqual((row["files"], [a["path"] for a in row["also"]]), (
            ["10_contract/Skylark/signed.txt"], ["30_exchange/received/Skylark/drawing.md"]))
        self.cw("ingest", self.put("_inbox/signed.txt", "signed"), "--contract", *args)
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))

    def test_a_file_whose_change_was_accepted_can_arrive_again(self):
        args = ["--party", "Skylark", "--subject", "Order"]
        self.cw("ingest", self.put("_inbox/order.txt", "one"), *args)
        filed = "30_exchange/received/Skylark/order.txt"
        self.put(filed, "two")
        self.put("_inbox/order.txt", "two")
        hashes.record_ruling(self.root, filed, "user: the later one is right")
        self.cw("ingest", "_inbox/order.txt", *args)
        self.assertEqual(self.views()[-1]["also"][0]["sha256"], cowork.sha(b"two"))
        self.assertFalse((self.root / names.PENDING).exists())
        self.assertFalse((self.root / "_inbox/order.txt").exists())
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))
        # A new file must be exactly what was filed, or be ruled on by itself.
        self.kill(log, "render", "ingest", self.put("_inbox/new.txt", "new"), *args)
        self.put("30_exchange/received/Skylark/new.txt", "other")
        self.cw("resume", expect=REFUSED)

    def test_a_link_in_a_path_is_refused(self):
        outside = self.root.parent / "outside"
        outside.mkdir()
        self.freeze()
        rel = self.put("_inbox/a.txt", "a")
        party = ["--party", "Hart", "--subject", "A"]
        self.put("90_temp/n.md", "n")
        cases = (
            ("20_basis/Hart", "30_exchange/received/Hart", ["ingest", rel, *party]),
            ("50_working/x", "20_basis/linked", ["ingest", rel, "--basis", "--folder",
                                                 "linked"]),
            (outside, "20_basis/linked", ["ingest", rel, "--basis", "--folder", "linked"]),
            ("40_revisions/pump/R01", "50_working/drafts/crane",
             ["save", "crane", "90_temp/n.md", "--as", "n.md"]),
            (outside, "50_working/drafts/crane", ["save", "crane", "90_temp/n.md", "--as",
                                                  "n.md"]),
            ("50_working/x", "_inbox/linked", ["ingest", "_inbox/linked", *party]),
            (outside, "10_contract", ["ingest", rel, "--contract", *party]))
        self.cw("start", "crane")
        shutil.rmtree(self.root / "50_working/drafts/crane")
        self.put("50_working/x/x.md", "x")
        (self.root / "20_basis/Hart").mkdir()
        for target, link, args in cases:
            with self.subTest(link=link, target=str(target)):
                path = self.root / link
                try:
                    path.symlink_to(self.root / target, target_is_directory=True)
                except OSError:
                    self.skipTest("this machine makes no links")
                before = self.whole()
                self.assertIn("link", self.cw(*args, expect=REFUSED))
                self.assertEqual(before, self.whole())
                self.assertEqual(list(outside.iterdir()), [])
                path.unlink()
        for zone in ("90_temp", "_to_delete"):
            with self.subTest(link=zone):
                (self.root / zone).rename(self.root.parent / zone)
                (self.root / zone).symlink_to(outside, target_is_directory=True)
                self.assertIn("link", self.cw("ingest", rel, *party, expect=REFUSED))
                self.assertEqual(list(outside.iterdir()), [])
                (self.root / zone).unlink()
                (self.root.parent / zone).rename(self.root / zone)
        # A link outside that leads in does not hide where the file is.
        (outside / "in").symlink_to(self.root, target_is_directory=True)
        self.cw("ingest", outside / "in/40_revisions/pump/R01/pump.md", *party,
                expect=REFUSED)
        self.cw("ingest", outside / "in/_inbox/a.txt", *party)
        self.assertFalse((self.root / rel).exists())

    def test_no_tool_writes_while_the_project_holds_a_link(self):
        """A link where the tools themselves move or write, not only in a path given."""
        self.freeze()
        self.cw("ingest", docx(self.root / "_inbox/b.docx", [("text", 0)]), "--party",
                "Skylark", "--subject", "B")
        self.put("_inbox/a.txt", "a")
        extracted = self.root / "50_working/_extracted"
        for link, target in (("_to_delete/filed", "40_revisions/pump/R01"),
                             ("50_working/_extracted", "40_revisions/pump/R01"),
                             ("50_working/deep/x.txt", "_inbox/a.txt")):
            with self.subTest(link=link):
                path = self.root / link
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    path.rename(self.root.parent / "aside")
                try:
                    path.symlink_to(self.root / target)
                except OSError:
                    self.skipTest("this machine makes no links")
                before = self.whole()
                self.assertIn(f"{link} is a link", self.cw(
                    "ingest", "_inbox/a.txt", "--party", "Skylark", "--subject", "A",
                    expect=REFUSED))
                for tool, *args in (["extract_text.py"], ["update_index.py"],
                                    ["update_index.py", "--diff"], ["log.py", "render"]):
                    done = subprocess.run(
                        [sys.executable, self.root / "80_tools" / tool, *args],
                        capture_output=True, text=True, encoding="utf-8")
                    self.assertNotEqual(done.returncode, 0, tool)
                    self.assertIn("is a link", done.stdout + done.stderr, tool)
                    if tool == "update_index.py":
                        self.assertIn(f"LINK — {link} is a link", done.stdout + done.stderr)
                        self.assertNotIn("START-UP", done.stdout + done.stderr)
                self.assertEqual(before, self.whole())
                path.unlink()
                if (self.root.parent / "aside").exists():
                    (self.root.parent / "aside").rename(path)
        self.assertTrue(extracted.is_dir())

    def test_paths_and_folders_take_the_spelling_on_disk(self):
        if not (self.root / "80_TOOLS").exists():
            self.skipTest("this disk tells capitals apart")
        args = ["--party", "Skylark", "--subject", "S"]
        self.cw("ingest", self.put("_inbox/Plan A.txt", "a"), *args, "--folder", "Set")
        self.put("_inbox/b.txt", "b")
        self.cw("ingest", "_INBOX/B.TXT", *args, "--folder", "SET")
        base = "30_exchange/received/Skylark/Set/"
        self.assertEqual([r["files"] for r in self.views()],
                         [[base + "Plan A.txt"], [base + "b.txt"]])
        self.assertFalse((self.root / "_inbox/b.txt").exists())
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))
        self.cw("ingest", "00_ai_context/PROJECT.md", *args, expect=REFUSED)
        self.cw("ingest", "30_EXCHANGE/received/Skylark/Set/b.txt", "--basis",
                expect=REFUSED)

    def test_filing_asks_for_nothing_it_has_done_and_warns_of_nothing(self):
        docx(self.root.parent / "a.docx", [("Offer", 1)])
        for name in ("a", "b"):  # the second time the same file again
            shutil.copy(self.root.parent / "a.docx", self.root / f"_inbox/{name}.docx")
            done = subprocess.run(
                [sys.executable, "-W", "error::DeprecationWarning",
                 self.root / "80_tools/cowork.py", "ingest", f"_inbox/{name}.docx",
                 "--party", "Skylark", "--subject", "A"],
                capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(done.stderr, "")
            self.assertIn("INDEX.md and MANIFEST.json regenerated", done.stdout)
            self.assertNotIn("Run update_index.py", done.stdout)
        self.assertIn("filed before: 30_exchange/received/Skylark/a.docx", done.stdout)
        # On its own, the tool still says it.
        out = subprocess.run([sys.executable, self.root / "80_tools/extract_text.py",
                              "--force"], capture_output=True, text=True,
                             encoding="utf-8").stdout
        self.assertIn("Run update_index.py", out)

    def test_a_folder_and_a_file_in_it_are_not_filed_twice(self):
        self.put("_inbox/set/a.txt")
        self.cw("ingest", "_inbox/set", "_inbox/set/a.txt", "--party", "Skylark",
                "--subject", "S", expect=REFUSED)

    def test_a_taken_name_is_never_replaced(self):
        for n, text in enumerate(("old", "new")):
            self.put("_inbox/plan.txt", text)
            self.cw("ingest", "_inbox/plan.txt", "--party", "Skylark", "--subject",
                    "Plan", expect=REFUSED if n else DONE)
        self.assertEqual(self.frozen()["30_exchange/received/Skylark/plan.txt"], b"old")
        self.cw("ingest", "_inbox/plan.txt", "--party", "Skylark", "--subject", "Plan",
                "--folder", "second")

    def test_one_party_in_any_spelling(self):
        self.cw("ingest", self.put("_inbox/a.txt", "a"), "--party", "Café Nord",
                "--subject", "A")
        self.cw("ingest", self.put("_inbox/b.txt", "b"), "--party",
                unicodedata.normalize("NFD", "CAFÉ nord"), "--subject", "B")
        self.assertEqual([v["party"] for v in self.views()], ["Café Nord"] * 2)

    def test_a_file_put_in_by_hand_can_be_recorded_where_it_is(self):
        rel = self.put("30_exchange/received/Skylark/loose.txt")
        self.assertIn("UNRECORDED", self.scan()[1])
        self.cw("ingest", rel, "--party", "Skylark", "--subject", "Loose")
        self.assertEqual(self.scan()[0], 0)

    def test_bad_names_labels_and_dates_are_refused_with_nothing_copied(self):
        self.put("_inbox/ok.txt")
        self.put("_inbox/half.tmp")
        self.put("_inbox/" + "n" * 249 + ".txt")
        before = self.frozen()
        for args in (["_inbox/half.tmp", "--party", "Skylark"],
                     ["_inbox/" + "n" * 249 + ".txt", "--party", "Skylark"],
                     ["_inbox/ok.txt", "--party", "Sky/lark"],
                     ["_inbox/ok.txt", "--party", "Skylark", "--received", "1.12.2026"],
                     ["_inbox/ok.txt", "--party", "Skylark", "--case", "B99"],
                     ["_inbox/ok.txt", "--party", "Skylark", "--answers", "nothing"],
                     ["_inbox/none.txt", "--party", "Skylark"]):
            with self.subTest(args=args):
                self.cw("ingest", *args, "--subject", "S", expect=REFUSED)
        self.assertEqual(before, self.frozen())
        self.assertFalse((self.root / names.PENDING).exists())

    def test_a_document_sent_earlier_can_be_added_but_never_becomes_current(self):
        self.put("_inbox/new.txt", "new")
        self.put("_inbox/old.txt", "old")
        args = ["--party", "Skylark", "--subject", "Pump", "--doc", "pump", "--backfilled"]
        self.cw("ingest", "_inbox/new.txt", *args, "--already-sent", "2026-06-01")
        self.cw("ingest", "_inbox/old.txt", *args, "--already-sent", "2026-05-01",
                expect=REFUSED)
        self.cw("ingest", "_inbox/old.txt", "--party", "Skylark", "--subject", "Pump",
                "--doc", "pump", "--already-sent", "2026-07-01", expect=REFUSED)

    def test_two_threads_in_one_case_and_two_cases_with_one_party(self):
        for case in ("B07", "B08"):
            shutil.copy(self.root / "00_AI_context/cases/_TEMPLATE.md",
                        self.root / f"00_AI_context/cases/{case}.md")
        for n, (case, thread) in enumerate((("B07", "price"), ("b07", "scope"),
                                            ("B08", "price"))):
            self.cw("ingest", self.put(f"_inbox/{n}.txt", str(n)), "--party", "Skylark",
                    "--subject", f"S{n}", "--case", case, "--thread", thread)
        self.assertEqual([v["subject"] for v in log.query(self.root, case_id="B07")],
                         ["S0", "S1"])
        self.assertEqual({v["case_id"] for v in self.views()}, {"B07", "B08"})
        self.assertEqual(len(log.query(self.root, party="Skylark", thread="price")), 2)


# --------------------------------------------------------------------------
# start, show, save: shells, leaks, protected passages, resumed sessions
# --------------------------------------------------------------------------

class Drafts(Case):

    def test_a_foreign_footer_is_caught_when_the_shell_is_first_used(self):
        rel = self.shell(footer="Property of WREN  Ltd", picture=True)
        out = self.cw("start", "pump", "--shell", rel, expect=FOUND)
        self.assertIn("'Wren Ltd' in pump.docx: word/footer1.xml", out)
        self.assertIn("NOT INSPECTED  pump.docx: 1 picture(s)", out)
        self.assertIn("Checked for: 'Wren Ltd', 'W-77'", out)
        self.assertNotIn("FOUND  'W-77'", out)
        self.assertEqual((self.root / "50_working/drafts/pump/pump.docx").read_bytes(),
                         (self.root / rel).read_bytes())
        # And it cannot go out for review, before any revision exists.
        out = self.cw("issue", "pump", "--to", "Skylark", "--purpose", "review",
                      "--file", "50_working/drafts/pump/pump.docx", expect=FOUND)
        self.assertNotIn("--approve", out)
        self.assertEqual(self.views(), [])

    def test_an_example_used_later_is_checked_then(self):
        self.draft(text="# Pump\nAs Wren Ltd did\n")
        rel = self.shell("20_basis/examples/old.docx")
        self.cw("start", "pump", "--example", rel, expect=FOUND)
        control = (self.root / "00_AI_context/documents/pump.md").read_text(encoding="utf-8")
        self.assertNotIn("\n- none\n", control)
        self.assertEqual(control.count(f"`{rel}` — example"), 1)
        self.cw("start", "pump", "--example", rel, expect=FOUND)
        self.assertEqual(control, (self.root / "00_AI_context/documents/pump.md"
                                   ).read_text(encoding="utf-8"))

    def test_a_shell_needs_a_context_file_with_terms(self):
        rel = self.shell()
        context = self.root / "00_AI_context/datasets/report.md"
        good = context.read_text(encoding="utf-8")
        for text in (None, good.replace("- `Wren Ltd`\n- `W-77`\n", "")):
            context.unlink(missing_ok=True) if text is None else \
                context.write_text(text, encoding="utf-8")
            self.cw("start", "pump", "--shell", rel, expect=REFUSED)
            self.assertFalse((self.root / "50_working/drafts/pump").exists())
        context.write_text(good, encoding="utf-8")
        self.cw("start", "pump", "--shell", rel)

    def test_start_never_writes_over_a_draft(self):
        self.draft(text="mine")
        self.cw("start", "pump", "--shell", self.shell(), expect=REFUSED)
        self.assertEqual((self.root / "50_working/drafts/pump/pump.md").read_text(), "mine")

    def test_a_session_left_open_cannot_save_over_a_newer_draft(self):
        rel = self.draft(text="as machine 1 read it")
        seen = cowork.version(self.root / rel)
        self.put(rel, "edited on machine 2")
        cowork.refresh(self.root)  # machine 2 reindexes, so the scan is clean
        self.assertEqual(self.scan()[0], 0)
        new = self.put("90_temp/new.md", "machine 1 goes on")
        out = self.cw("save", "pump", new, "--over", seen, expect=REFUSED)
        self.assertIn("Someone changed it", out)
        self.cw("save", "pump", new, expect=REFUSED)
        self.assertEqual((self.root / rel).read_text(), "edited on machine 2")
        self.cw("save", "pump", new, "--over", cowork.version(self.root / rel))
        self.assertEqual((self.root / rel).read_text(), "machine 1 goes on")

    def test_the_control_file_is_guarded_the_same_way(self):
        self.draft()
        control = self.root / "00_AI_context/documents/pump.md"
        new = self.put("90_temp/c.md", control.read_text(encoding="utf-8") + "more\n")
        self.cw("save", "pump", new, "--control", "--over", "0" * 16, expect=REFUSED)
        self.cw("save", "pump", new, "--control", "--over", cowork.version(control))
        self.assertTrue(control.read_text(encoding="utf-8").endswith("more\n"))

    def test_protected_passages_survive_a_save(self):
        path = self.root / "50_working/drafts/pump/pump.docx"
        self.cw("start", "pump")
        body = [("Pump", 1), ("Scope", 2), ("By the user's hand", 0), ("Detail", 3),
                ("theirs too", 0), ("Price", 2), ("100", 0)]
        docx(path, body)
        self.protect("pump", ("Scope", "user-edited"), ("Price", "drafted"))
        seen = cowork.version(path)
        old = path.read_bytes()

        def attempt(change, *extra, expect):
            new = docx(self.root / "90_temp/new.docx",
                       [(change.get(t, t), lvl) for t, lvl in body
                        if change.get(t, t) is not None])
            return self.cw("save", "pump", new, "--over", seen, *extra, expect=expect)
        self.assertIn("Scope: changed", attempt({"theirs too": "mine"}, expect=FOUND))
        self.assertIn("Scope: user-edited in the outline, and 0 time(s)",
                      attempt({"Scope": None}, expect=REFUSED))
        self.assertEqual(path.read_bytes(), old)
        attempt({"100": "120"}, expect=DONE)
        seen = cowork.version(path)
        attempt({"theirs too": "as told"}, "--allow-change", "Scope", expect=DONE)

    def test_a_protected_passage_among_several_files(self):
        main = self.draft(text="# Pump\n\n## Price\n100\n")
        self.draft(name="annex.md", text="# Annex\n\n## Scope\ntheirs\n")
        new = self.put("90_temp/n.md", "# Pump\n\n## Price\n120\n")
        args = ["save", "pump", new, "--as", "pump.md", "--over"]
        self.protect("pump", ("Scope", "locked"))
        self.cw(*args, cowork.version(self.root / main))
        self.protect("pump", ("Nowhere", "locked"))
        self.assertIn("Nowhere: locked in the outline, and 0 time(s)", self.cw(
            *args, cowork.version(self.root / main), expect=REFUSED))
        # Numbered parts in files of their own: each number is its own heading.
        self.put("50_working/drafts/pump/annex.md", "## 1. Scope\ntheirs\n")
        self.put(main, "## 2. Scope\n100\n")
        self.protect("pump", ("1. Scope", "locked"))
        control = self.root / "00_AI_context/documents/pump.md"
        control.write_text(control.read_text(encoding="utf-8").replace(
            "| Nowhere | locked | |\n", ""), encoding="utf-8")
        control.write_text(control.read_text(encoding="utf-8").replace(
            "| Scope | locked | |\n", ""), encoding="utf-8")
        self.cw("save", "pump", self.put("90_temp/n.md", "## 2. Scope\n120\n"), "--as",
                "pump.md", "--over", cowork.version(self.root / main))

    def test_allowing_one_passage_does_not_allow_another(self):
        body = "# Pump\n\n## 1. Scope\n%s\n\n## 2. Scope\n%s\n\n## 3. Price\n%s\n"
        path = self.root / self.draft(text=body % ("a", "b", "c"))
        self.protect("pump", ("1. Scope", "locked"), ("2. Scope", "user-edited"),
                     ("3. Price", "locked"))
        new = self.put("90_temp/n.md", body % ("A", "B", "c"))
        args = ["save", "pump", new, "--over", cowork.version(path), "--allow-change"]
        out = self.cw(*args, "1. Scope", expect=FOUND)
        self.assertIn("2. Scope: changed", out)
        self.assertNotIn("1. Scope: changed", out)
        for unclear in ("Scope", "4. Scope", "2. Price", "Price", "3 Price", "Nothing"):
            self.cw(*args, unclear, expect=REFUSED)
        self.assertEqual(path.read_text(), body % ("a", "b", "c"))
        self.cw(*args, "1. Scope", "--allow-change", "2. Scope")
        self.put(new, body % ("A", "B", "C"))
        self.cw("save", "pump", new, "--over", cowork.version(path),
                "--allow-change", "3. Price")

    def test_the_draft_must_have_the_heading_as_the_outline_has_it(self):
        body = "# Pump\n\n## 2. Scope\n%s\n"
        path = self.root / self.draft(text=body % "a")
        self.protect("pump", ("1. Scope", "locked"))
        self.cw("save", "pump", self.put("90_temp/n.md", body % "b"), "--over",
                cowork.version(path), expect=REFUSED)
        self.assertEqual(path.read_text(), body % "a")

    def test_a_line_that_looks_like_a_heading_ends_no_protection(self):
        self.draft()
        folder = self.root / "50_working/drafts/pump"
        (folder / "pump.md").unlink()
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
        for name, look in (("pump.docx", "# 4 bolts per flange"), ("pump.md", "# a remark"),
                           ("pump.docx", "## Not in the outline")):
            def write(path, last):
                body = [("Pump", 1), ("Scope", 2), ("sh", 0), (look, 0), (last, 0),
                        ("Price", 2), ("1", 0)]
                if name.endswith(".docx"):
                    return docx(path, body)
                path.write_text("# Pump\n\n## Scope\n```sh\n%s\n%s\n```\n\n## Price\n1\n"
                                % (look, last), encoding="utf-8")
                return path
            with self.subTest(name=name, look=look):
                path = write(folder / name, "theirs")
                new = write(self.root / "90_temp" / name, "mine")
                args = ["save", "pump", new, "--over", cowork.version(path)]
                self.assertIn("Scope: changed", self.cw(*args, expect=FOUND))
                self.cw(*args, "--allow-change", "Scope")
                path.unlink()

    def test_a_draft_that_differs_from_its_outline_is_not_saved(self):
        text = "# Pump\n\n## Scope\na\n\n## Price\n1\n"
        path = self.root / self.draft(text=text)
        control = self.root / "00_AI_context/documents/pump.md"
        good = control.read_text(encoding="utf-8")
        new = self.put("90_temp/n.md", text.replace("1", "2"))
        args = ["save", "pump", new, "--over", cowork.version(path)]
        self.protect("pump", ("Scope", "locked"), ("Price list", "drafted"))
        self.assertIn("Price list: drafted", self.cw(*args, expect=REFUSED))
        control.write_text(good, encoding="utf-8")
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"), ("Terms", "planned"))
        # No save may leave a draft that the next save would refuse.
        before = self.whole()
        for more in ("\n## Price\n3\n", "\n## Scope\nother\n", "\n## Terms\n\n## Terms\n"):
            twice = self.put("90_temp/twice.md", text + more)
            self.assertIn("2 time(s)", self.cw("save", "pump", twice, *args[3:],
                                               expect=REFUSED))
            extra = self.put("90_temp/extra.md", more)
            self.assertIn("2 time(s)", self.cw("save", "pump", extra, "--as", "extra.md",
                                               expect=REFUSED))
            for made in (twice, extra):
                (self.root / made).unlink()
        self.assertEqual(before, self.whole())
        # A planned section may appear, here in a file of its own.
        extra = self.put("90_temp/extra.md", "## Terms\nx\n")
        self.cw("save", "pump", extra, "--as", "extra.md")
        # Made twice by hand: the user can let it be repaired.
        path.write_text(text + "\n## Price\nagain\n", encoding="utf-8")
        args = ["save", "pump", new, "--as", "pump.md", "--over", cowork.version(path)]
        self.assertIn("Scope: where it ends is not certain: Price", self.cw(
            *args, expect=FOUND))
        self.cw(*args, "--allow-change", "Scope")
        # A picture beside the draft has no headings, and is no obstacle.
        path.write_text(text, encoding="utf-8")
        self.put("50_working/drafts/pump/plan.png", b"\x89PNG")
        self.cw("save", "pump", new, "--as", "pump.md", "--over", cowork.version(path))

    def test_indentation_in_a_locked_markdown_passage_counts(self):
        text = "# Pump\n\n## Scope\n- Excluded\n%s- Panels\n\n## Price\n1\n"
        path = self.root / self.draft(text=text % "  ")
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
        args = ["save", "pump", self.put("90_temp/n.md", text % ""), "--over",
                cowork.version(path)]
        self.assertIn("Scope: changed", self.cw(*args, expect=FOUND))
        # Line endings, and blank lines before the next section, do not count.
        self.put("90_temp/n.md", (text % "  ").replace("\n\n## Price", "\n\n\n## Price"
                                                       ).replace("\n", "\r\n"))
        self.cw(*args)

    def test_a_listed_heading_in_a_code_block_is_no_heading(self):
        text = "# Pump\n\n## Scope\n%s\n## Price\n%s\ntheirs %%s\n\n%s\n1\n"
        control = self.root / "00_AI_context/documents/pump.md"
        for opening, closing in (("```sh", "```"), ("~~~~", "~~~~"), ("- ```", "  ```")):
            for real in ("## Price", "  ## Price", "Price\n-----"):
                with self.subTest(opening=opening, real=real):
                    path = self.root / self.draft(text=text % (opening, closing, real) % "a")
                    good = control.read_text(encoding="utf-8")
                    self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
                    new = self.put("90_temp/n.md", text % (opening, closing, real) % "b")
                    args = ["save", "pump", new, "--over", cowork.version(path)]
                    if real == "## Price":
                        self.assertIn("Scope: changed", self.cw(*args, expect=FOUND))
                        self.cw(*args, "--allow-change", "Scope")
                    else:
                        self.assertIn("Price: drafted in the outline, and 0 time(s)",
                                      self.cw(*args, expect=REFUSED))
                    control.write_text(good, encoding="utf-8")

    def test_none_with_spaces_after_it_is_still_none(self):
        self.draft(text="x")
        rel = self.shell()
        control = self.root / "00_AI_context/documents/pump.md"
        control.write_text(control.read_text(encoding="utf-8").replace(
            "\n- none\n", "\n- none  \n"), encoding="utf-8")
        self.cw("start", "pump", "--example", rel)
        self.assertNotIn("- none ", control.read_text(encoding="utf-8"))
        self.cw("show", "pump")

    def test_the_new_text_is_read_as_the_draft_it_becomes(self):
        text = "# Pump\n\n## Scope\ntheirs\n\n## Price\n%s\n"
        path = self.root / self.draft(text=text % "1")
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
        for name in ("scratch", "scratch.docx"):
            with self.subTest(name=name):
                annex = self.put(f"90_temp/{name}", "# Annex\n\n## Scope\nopposite\n")
                self.assertIn("2 time(s)", self.cw("save", "pump", annex, "--as",
                                                   "annex.md", expect=REFUSED))
                self.put(annex, text.replace("theirs", "mine") % name)
                args = ["save", "pump", annex, "--over", cowork.version(path)]
                self.assertIn("Scope: changed", self.cw(*args, expect=FOUND))
                self.put(annex, text % name)
                self.cw(*args)
                self.assertEqual(path.read_text(encoding="utf-8"), text % name)
        before = self.whole()
        self.assertIn("cannot be read as a file like annex.docx", self.cw(
            "save", "pump", annex, "--as", "annex.docx", expect=REFUSED))
        self.assertEqual(before, self.whole())

    def test_a_byte_order_mark_does_not_hide_the_first_heading(self):
        mark = "\ufeff"
        self.draft(name="scope.md", text=mark + "## Scope\ntheirs\n")
        price = self.root / self.draft(name="price.md", text=mark + "## Price\n1\n")
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
        new = self.put("90_temp/n.md", mark + "## Price\n2\n")
        self.cw("save", "pump", new, "--as", "price.md", "--over", cowork.version(price))
        self.assertEqual(price.read_text(encoding="utf-8"), mark + "## Price\n2\n")
        annex = self.put("90_temp/annex.md", mark + "## Scope\nopposite\n")
        before = self.whole()
        self.assertIn("Scope: locked in the outline, and 2 time(s)", self.cw(
            "save", "pump", annex, "--as", "annex.md", expect=REFUSED))
        self.assertEqual(before, self.whole())

    def test_a_draft_in_an_old_encoding_is_not_compared_blurred(self):
        text = "# Rates\n%s\n\n# Price\n%s\n"
        self.draft(name="terms.txt", text=(text % ("£500", "1")).encode("cp1252"))
        path = self.root / "50_working/drafts/pump/terms.txt"
        self.protect("pump", ("Rates", "locked"), ("Price", "drafted"))

        def attempt(data, *extra, expect):
            self.put("90_temp/new", data)
            return self.cw("save", "pump", "90_temp/new", "--as", "terms.txt", "--over",
                           cowork.version(path), *extra, expect=expect)
        old = path.read_bytes()
        # The draft itself, against the same encoding and against a lossy reading.
        for data in ((text % ("€500", "1")).encode("cp1252"),
                     text % ("£500", "2"), text % ("\ufffd500", "1")):
            for extra in ((), ("--allow-change", "Rates")):
                out = attempt(data, *extra, expect=REFUSED)
                self.assertRegex(out, r"(terms\.txt|new) is not UTF-8")
        self.assertEqual(path.read_bytes(), old)
        # Only the new text, and only another file of the draft.
        path.write_text(text % ("£500", "1"), encoding="utf-8")
        self.assertIn("new is not UTF-8", attempt((text % ("£500", "2")).encode("cp1252"),
                                                  expect=REFUSED))
        annex = self.root / self.draft(name="annex.md", text="# Rates\n£".encode("cp1252"))
        self.assertIn("annex.md is not UTF-8", attempt(text % ("£500", "2"), expect=REFUSED))
        annex.unlink()
        self.assertIn("Rates: changed", attempt(text % ("€500", "1"), expect=FOUND))
        attempt(text % ("£500", "2"), expect=DONE)

    def test_a_freeze_says_that_an_old_encoding_was_not_compared(self):
        rel = self.draft(text="# Pump\n\n## Scope\n£5\n".encode("cp1252"))
        self.protect("pump", ("Scope", "locked"))
        self.cw("freeze", "pump")
        self.put(rel, "# Pump\n\n## Scope\n€5\n".encode("cp1252"))
        self.assertIn("'Scope': the text cannot be read", self.cw("freeze", "pump"))

    def test_an_office_file_of_another_kind_does_not_become_the_draft(self):
        self.draft()
        self.protect("pump", ("Scope", "locked"))
        kinds = {"docx": package({"word/document.xml": f'<w:document xmlns:w="{W}"/>'}),
                 "xlsx": package({"xl/workbook.xml": "<workbook/>"}),
                 "pptx": package({"ppt/presentation.xml": "<p/>"})}
        for name in kinds:
            for given, data in kinds.items():
                if given != name:
                    with self.subTest(target=name, given=given):
                        before = self.whole()
                        path = self.root.parent / "scratch"
                        path.write_bytes(data)
                        self.assertIn(f"cannot be read as a file like Annex.{name}", self.cw(
                            "save", "pump", path, "--as", f"Annex.{name}", expect=REFUSED))
                        self.assertEqual(before, self.whole())

    def test_a_draft_without_extension_is_not_read_by_the_scratch_name(self):
        self.draft()
        self.protect("pump", ("Scope", "locked"))
        annex = self.put("90_temp/n.md", "# Annex\n")
        self.assertIn("n.md cannot be read as a file like annex", self.cw(
            "save", "pump", annex, "--as", "annex", expect=REFUSED))

    def test_an_indented_line_does_not_end_a_code_block(self):
        control = self.root / "00_AI_context/documents/pump.md"
        path = self.root / self.draft()
        good = control.read_text(encoding="utf-8")
        for opening, inner, closing in (("```", "    ```", "```"), ("```", "\t```", "   ```"),
                                        ("- ```", "      ```", "  ```"),
                                        ("- ```", "      ```", "    ```"),
                                        ("10. ```", "        ```", "       ```"),
                                        ("1. x\n\n    ```", "        ```", "    ```")):
            with self.subTest(opening=opening, inner=inner):
                text = (f"# Pump\n\n## Scope\n{opening}\n{inner}\n## Price\n{closing}\n"
                        "%s\n\n## Price\n1\n")
                path.write_text(text % "theirs", encoding="utf-8")
                self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
                args = ["save", "pump", self.put("90_temp/n.md", text % "mine"), "--over",
                        cowork.version(path)]
                self.assertIn("Scope: changed", self.cw(*args, expect=FOUND))
                self.cw(*args, "--allow-change", "Scope")
                control.write_text(good, encoding="utf-8")

    def test_a_rule_of_tildes_in_a_text_file_is_no_code_block(self):
        self.draft(name="pump.txt", text=(text := "# Scope\na\n~~~~~~\n\n# Price\n%s\n") % 1)
        path = self.root / "50_working/drafts/pump/pump.txt"
        self.protect("pump", ("Scope", "locked"), ("Price", "drafted"))
        self.cw("save", "pump", self.put("90_temp/n.txt", text % 2), "--over",
                cowork.version(path))
        self.assertIn("Scope: changed", self.cw(
            "save", "pump", self.put("90_temp/n.txt", text.replace("\na", "\n a") % 2),
            "--over", cowork.version(path), expect=FOUND))

    def test_a_heading_may_end_in_a_number_sign(self):
        text = "# Pump\n\n## C#\n%s\n\n## Price ##\n1\n"
        path = self.root / self.draft(text=text % "a")
        self.protect("pump", ("C#", "locked"), ("Price", "drafted"))
        new = self.put("90_temp/n.md", text % "b")
        args = ["save", "pump", new, "--over", cowork.version(path)]
        self.assertIn("C#: changed", self.cw(*args, expect=FOUND))
        self.cw(*args, "--allow-change", "C#")

    def test_an_emptied_list_of_examples_is_not_filled_in(self):
        self.draft()
        control = self.root / "00_AI_context/documents/pump.md"
        self.assertIn("\n- none\n", control.read_text(encoding="utf-8"))
        rel = self.shell()
        control.write_text(control.read_text(encoding="utf-8").replace("\n- none\n", "\n"),
                           encoding="utf-8")
        before = self.whole()
        for args in ([], ["--example", rel]):
            self.assertIn("Shell and examples used", self.cw(
                "start", "pump", *args, expect=REFUSED))
        self.assertEqual(before, self.whole())

    def test_another_spelling_of_the_draft_is_still_that_draft(self):
        if not (self.root / "80_TOOLS").exists():
            self.skipTest("this disk tells capitals apart")
        path = self.root / self.draft(text="# Pump\n\n## Scope\ntheirs\n")
        self.protect("pump", ("Scope", "locked"))
        self.cw("save", "pump", self.put("90_temp/n.md", "# Pump\n"), "--as", "PUMP.md",
                "--over", cowork.version(path), expect=REFUSED)
        self.put("90_temp/n.md", "# Pump\n\n## Scope\ntheirs\n\n## Price\n1\n")
        self.cw("save", "pump", "90_temp/n.md", "--over", cowork.version(path),
                expect=FOUND)  # not in the outline, so it would be in Scope
        self.protect("pump", ("Price", "planned"))
        self.assertIn("Saved 50_working/drafts/pump/pump.md", self.cw(
            "save", "pump", "90_temp/n.md", "--as", "PUMP.md", "--over",
            cowork.version(path)))

    def test_a_stop_while_a_draft_is_written_does_not_block_the_freeze(self):
        rel = self.draft()
        self.put("50_working/drafts/pump/." + "a" * 32 + ".tmp", "half")
        self.cw("freeze", "pump")
        self.assertEqual(self.views("freeze")[0]["files"], ["40_revisions/pump/R01/pump.md"])
        self.assertTrue((self.root / rel).exists())

    def test_a_save_is_no_edit_by_hand_but_an_edit_still_is(self):
        pump, valve = self.draft(), self.draft("valve")
        self.cli("start", "other")  # no index yet of what `draft` put there
        subprocess.run([sys.executable, self.root / "80_tools/update_index.py"],
                       check=True, capture_output=True)
        self.assertEqual(self.scan()[0], 0)

        def save(rel, slug, text):
            self.cw("save", slug, self.put("90_temp/n.md", text), "--over",
                    cowork.version(self.root / rel))
        save(pump, "pump", "# Pump\n\nnew\n")
        self.assertEqual(self.scan()[0], 0, self.scan()[1])
        self.put(valve, "by hand")
        for text in ("one", "two"):
            save(pump, "pump", text)
            code, out = self.scan()
            self.assertEqual(code, 1)
            self.assertIn("DRAFT EDITED since the last index", out)
            self.assertIn(f"CHANGED  {valve}", out)
            self.assertNotIn(pump, out)
        save(valve, "valve", "by hand, and more")
        self.assertEqual(self.scan()[0], 0, self.scan()[1])

    def test_a_save_takes_nothing_else_into_the_index(self):
        pump, gone = self.draft(), self.draft("valve")
        index = [sys.executable, self.root / "80_tools/update_index.py"]
        subprocess.run(index, check=True, capture_output=True)
        project = "00_AI_context/PROJECT.md"
        self.put(project, (self.root / project).read_bytes() + b"\nmore\n")
        self.put("50_working/drafts/pump/added.md", "by hand")
        (self.root / gone).unlink()
        before = self.scan()
        for line in (f"CHANGED  {project}", "NEW      50_working/drafts/pump/added.md",
                     f"MISSING  {gone}", "1 new, 1 changed, 1 missing"):
            self.assertIn(line, before[1])
        new = self.put("90_temp/n.md", "# Pump\n\nnew\n")
        self.cw("save", "pump", new, "--as", "pump.md", "--over",
                cowork.version(self.root / pump))
        self.assertEqual(self.scan(), before)
        self.cw("save", "pump", new, "--as", "annex.md")  # a new file of the tool's own
        self.assertEqual(self.scan(), before)
        self.assertIn("pump/annex.md`", (self.root / "00_AI_context/INDEX.md")
                      .read_text(encoding="utf-8"))
        # Without a baseline a save makes none: the scan goes on saying so.
        (self.root / "00_AI_context/MANIFEST.json").unlink()
        self.cw("save", "pump", new, "--as", "more.md")
        self.assertIn("No MANIFEST.json baseline", self.scan()[1])

    def test_what_was_checked_for_is_said_as_it_is(self):
        self.assertIn("nothing; there is no draft yet", self.cw("start", "memo"))
        self.draft("memo")
        self.assertIn("nothing; no shell or example is listed as used",
                      self.cw("show", "memo"))
        self.cw("ingest", self.put("_inbox/old.txt"), "--basis")
        self.put("00_AI_context/datasets/old.md", "# Old\n\n- **Path(s):** "
                 "`20_basis/old.txt`\n\n### Terms to check for\n\n- none\n")
        out = self.cw("start", "pump", "--example", "20_basis/old.txt")
        self.assertIn("nothing; there is no draft yet", out)
        self.draft()
        out = self.cw("show", "pump")
        self.assertIn("nothing; the shell or example used has no terms listed", out)
        self.assertNotIn("is listed as used", out)

    def test_an_edit_during_the_save_is_kept(self):
        rel = self.draft(text="read")
        new = self.put("90_temp/n.md", "mine")
        real = hashes.write_checked

        def late(path, data, seen):
            path.write_bytes(b"theirs")
            real(path, data, seen)
        with patch.object(hashes, "write_checked", late):
            self.cw("save", "pump", new, "--over", cowork.version(self.root / rel),
                    expect=REFUSED)
            self.cw("save", "pump", new, "--as", "annex.md", expect=REFUSED)
        for name in ("pump.md", "annex.md"):
            path = self.root / "50_working/drafts/pump" / name
            self.assertEqual(path.read_bytes(), b"theirs")
        self.assertEqual(len(list(path.parent.iterdir())), 2)
        with patch.object(hashes.os, "link", side_effect=OSError("not here")):
            self.cw("save", "pump", new, "--as", "b.md")
            self.assertEqual((path.parent / "b.md").read_bytes(), b"mine")

    def test_an_outline_that_cannot_be_read_stops_the_save(self):
        rel = self.draft()
        self.protect("pump", ("Scope", "locked"))
        control = self.root / "00_AI_context/documents/pump.md"
        good = control.read_text(encoding="utf-8")
        new = self.put("90_temp/n.md", "# Pump\n\n## Scope\nmine\n")
        row = "| Scope | locked | |\n"
        for old, bad in (("## Outline", "## Sections"), ("## Outline", "## Outline:"),
                         ("## Outline", "### Outline"), ("## Outline", "## OUTLINE"),
                         ("| Heading | Status |", "| Heading | State |"),
                         ("| Heading | Status |", "| Section | Status |"),
                         (row, "| Scope | lokced | |\n"), (row, "| Scope | locked\n"),
                         (row, "| Scope | locked, by the user | |\n"), (row, row + row),
                         (row, row + "\nPrice is locked too\n"),
                         ("## Outline", "## Outline\n\n## Outline")):
            with self.subTest(bad=bad):
                self.assertEqual(good.count(old), 1)
                control.write_text(good.replace(old, bad), encoding="utf-8")
                self.assertRegex(self.cw(
                    "save", "pump", new, "--over", cowork.version(self.root / rel),
                    expect=REFUSED), 'pump.md.*(?i:outline)')

    def test_a_hand_edited_draft_is_reported_and_frozen_as_it_is(self):
        rel = self.draft(text="# Pump\n\n## Scope\nOurs\n")
        self.cw("freeze", "pump")
        self.protect("pump", ("Scope", "user-edited"))
        self.put(rel, "# Pump\n\n## Scope\nBy hand\n")
        self.assertIn("DRAFT EDITED", self.scan()[1])
        out = self.cw("freeze", "pump")
        self.assertIn("protected passage 'Scope': changed since R01", out)
        self.assertEqual(self.frozen()["40_revisions/pump/R02/pump.md"],
                         (self.root / rel).read_bytes())


# --------------------------------------------------------------------------
# freeze
# --------------------------------------------------------------------------

class Freeze(Case):

    def test_first_freeze_has_nothing_to_compare_with(self):
        rel = self.draft()
        self.assertFalse((self.root / "40_revisions").exists())
        out = self.cw("freeze", "pump", "--note", "For the client's comments")
        self.assertIn("nothing to compare", out)
        self.assertTrue((self.root / rel).exists())
        row, = self.views()
        self.assertEqual((row["kind"], row["rev"], row["files"]),
                         ("freeze", "R01", ["40_revisions/pump/R01/pump.md"]))

    def test_numbers_follow_on_and_two_documents_may_share_one(self):
        for slug in ("pump", "crane"):
            for n in range(3):
                self.draft(slug, f"{slug} {n}")
                self.cw("freeze", slug)
        self.assertEqual(index.find_stops(self.root), [])
        self.assertEqual(self.scan()[0], 0)
        self.draft(text="next")
        for rev in ("R03", "R05", "R04A", "r04", "R4"):
            self.cw("freeze", "pump", "--rev", rev, expect=REFUSED)
        self.cw("freeze", "PUMP", "--rev", "R04")
        self.assertEqual(self.views("freeze")[-1]["doc"], "pump")

    def test_an_unchanged_draft_makes_no_new_revision(self):
        self.freeze()
        self.cw("freeze", "pump", expect=REFUSED)
        self.assertEqual(len(self.views("freeze")), 1)

    def test_an_open_draft_is_refused(self):
        self.draft(name="pump.docx")
        self.put("50_working/drafts/pump/~$mp.docx")
        self.assertIn("open in another program",
                      self.cw("freeze", "pump", expect=REFUSED))


# --------------------------------------------------------------------------
# issue
# --------------------------------------------------------------------------

class Issue(Case):

    def test_a_b_c_then_not_sent(self):
        rows = []
        for n in range(1, 4):
            self.freeze()
            rows.append(self.release("pump.md", rev=f"R0{n}"))
        a, b, c = (r["id"] for r in rows)
        files = self.frozen()

        def current():
            return [v["id"] for v in self.views("issue") if v["status"] == "current"]
        self.assertEqual(current(), [c])
        self.cw("not-sent", b, "--source", "the user, today")
        self.assertEqual(current(), [c])
        self.cw("not-sent", c, "--source", "the user, today")
        self.assertEqual(current(), [a])
        lines = len(log.load(self.root))
        self.assertIn("Already corrected",
                      self.cw("not-sent", c, "--source", "the user, again"))
        self.assertEqual(len(log.load(self.root)), lines)
        self.assertEqual({k: v for k, v in files.items() if "LOG" not in k},
                         {k: v for k, v in self.frozen().items() if "LOG" not in k})
        self.cw("not-sent", a, "--source", " ", expect=REFUSED)
        self.cw("not-sent", self.views("freeze")[0]["id"], "--source", "x", expect=REFUSED)

    def test_a_first_issue_corrected_leaves_none_current(self):
        rel = self.draft()
        row = self.release(rel)
        self.assertEqual((row["supersedes"], row["rev"]), ("", ""))
        self.assertIn("Current now: none",
                      self.cw("not-sent", row["id"], "--source", "the user"))

    def test_the_list_says_what_the_log_will_record_as_replaced(self):
        rel = self.draft(text="A")
        first = self.release(rel)
        log.change(self.root, first["id"], status="withdrawn")
        self.put(rel, "B")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        shown = self.cw(*args, expect=SHOWN)
        self.assertIn(f"(status: withdrawn; row {first['id']})", shown)
        code = shown.split("--approve ")[1].split()[0]
        log.change(self.root, first["id"], note="the user: withdrawn by telephone")
        self.cw(*args, "--approve", code, expect=SHOWN)
        self.assertEqual(self.release(rel)["supersedes"], first["id"])

    def test_a_review_copy_never_counts_as_an_issue(self):
        rel = self.draft()
        row = self.release(rel, purpose="review")
        day = row["date"]
        self.assertEqual(row["files"], [f"40_revisions/pump/reviews/{day}/1/pump.md"])
        self.assertEqual((row["kind"], row["event"]), ("review", "released for review"))
        self.assertEqual(self.views("freeze") + self.views("issue"), [])
        self.freeze()
        issued = self.release("pump.md", rev="R01")
        self.release("pump.md", rev="R01", purpose="review", to="Heron")
        self.assertEqual([v["id"] for v in self.views() if v["status"] == "current"],
                         [issued["id"]])
        self.assertIn(f"40_revisions/pump/reviews/{day}/2/pump.md", self.frozen())
        self.assertEqual(self.scan()[0], 0)

    def test_a_pdf_swapped_under_its_name_is_not_what_was_approved(self):
        rel = self.draft(name="pump.txt", text="checked")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        code = self.code(*args)
        self.put(rel, "swapped")
        before = self.frozen()
        out = self.cw(*args, "--approve", code, expect=SHOWN)
        self.assertIn("NOTHING WENT OUT", out)
        self.assertEqual((before, self.views()), (self.frozen(), []))
        self.assertFalse((self.root / names.PENDING).exists())

    def test_an_approval_fits_one_request_only(self):
        rel, extra = self.draft(), self.draft(name="annex.md", text="annex")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        code = self.code(*args)
        other = [a if a != "Skylark" else "Heron" for a in args]
        review = [a if a != "formal" else "review" for a in args]
        for changed in (args + ["--file", extra], other, review, args + ["--ref", "T-1"]):
            with self.subTest(changed=changed):
                self.cw(*changed, "--approve", code, expect=SHOWN)
        self.assertEqual(self.views(), [])
        self.cw(*args, "--approve", code)
        self.cw(*args, "--approve", code, expect=SHOWN)  # it is used up
        self.assertEqual(len(self.views("issue")), 1)

    def test_a_margin_sheet_beside_the_pdf_stays_in(self):
        rel = self.draft()
        self.draft(name="sheet.csv", text="margin 12")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        self.assertIn("not included: 50_working/drafts/pump/sheet.csv",
                      self.cw(*args, expect=SHOWN))
        row = self.release(rel)
        self.assertEqual(len(row["files"]), 1)
        self.assertFalse(any("sheet" in k for k in self.frozen()))
        self.cw("issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                "50_working/drafts/pump", expect=REFUSED)

    def test_the_internal_only_list_is_a_veto(self):
        self.internal("`50_working/analysis/margin*.csv`", "`50_working/x/plan.dwg`")
        self.put("50_working/analysis/margin-A.csv", "margin 12")
        ok = self.draft()
        self.draft(name="margin-b.csv", text="other figures")
        self.draft(name="annex.csv", text="margin 12")
        with zipfile.ZipFile(self.root / "50_working/drafts/pump/all.zip", "w") as z:
            z.writestr("in/MARGIN-c.csv", "1")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "review", "--file"]
        for name in ("margin-b.csv", "annex.csv", "all.zip"):
            with self.subTest(name=name):
                self.assertIn("internal only", self.cw(
                    *args, f"50_working/drafts/pump/{name}", expect=REFUSED))
        self.assertIn("fits no file at present: 50_working/x/plan.dwg",
                      self.cw(*args, ok, expect=SHOWN))
        path = self.root / "00_AI_context/PROJECT.md"
        path.write_text(path.read_text(encoding="utf-8").replace(
            "## Internal only", "## Private"), encoding="utf-8")
        self.cw(*args, ok, expect=REFUSED)

    def test_an_internal_name_is_taken_literally(self):
        self.internal("`50_working/analysis/margin [v2].xlsx`",
                      "`50_working\\\\secret\\\\floor.txt`", "`50_working/private/*`")
        self.draft()
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "review", "--file"]
        for rel in ("50_working/analysis/margin [v2].xlsx", "50_working/secret/floor.txt",
                    "50_working/drafts/pump/margin [v2].xlsx", "50_working/private/a/b.txt"):
            with self.subTest(rel=rel):
                self.assertIn("internal only", self.cw(
                    *args, self.put(rel, "secret " + rel), expect=REFUSED))
        self.cw(*args, "50_working/drafts/pump/pump.md", expect=SHOWN)

    def test_a_list_that_cannot_be_read_stops_the_issue(self):
        rel = self.shell()
        self.cw("start", "pump", "--shell", rel)
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "review", "--file",
                "50_working/drafts/pump/pump.docx"]
        self.cw(*args, expect=SHOWN)
        for name, old in (("PROJECT.md", "## Open questions"),
                          ("datasets/report.md", "- `W-77`\n"),
                          ("documents/pump.md", "## What we take from them")):
            path = self.root / "00_AI_context" / name
            good = path.read_text(encoding="utf-8")
            for bad in ("`margin.xlsx`", "1. `margin.xlsx`", "- margin.xlsx",
                        "#### More", "- `Wren` (the client)", "- `a.xlsx`, b.xlsx",
                        "- `a.xlsx`, `b.xlsx`", "- margins: `a.xlsx`", "* `a.xlsx`",
                        "- ` `", "- `...`", "- none"):
                if name == "PROJECT.md" and bad == "- none":
                    continue  # there it is the whole list, and a valid one
                with self.subTest(name=name, bad=bad):
                    self.assertEqual(good.count(old), 1)
                    path.write_text(good.replace(old, f"{bad}\n\n{old}"), encoding="utf-8")
                    out = self.cw(*args, expect=REFUSED)
                    self.assertIn(name, out)
                    self.assertIn(bad.strip("- "), out)
            path.write_text(good, encoding="utf-8")

    def test_a_title_is_not_taken_for_a_section(self):
        for n, title in enumerate(("Requirements specification", "Outline design report",
                                   "Requirements", "Outline")):
            with self.subTest(title=title):
                self.cw("start", f"d{n}", "--title", title)
                rel = self.put(f"50_working/drafts/d{n}/a.md", title)
                control = self.root / f"00_AI_context/documents/d{n}.md"
                text = control.read_text(encoding="utf-8")
                control.write_text(f"# {title}\n" + text.split("\n", 1)[1],
                                   encoding="utf-8")
                self.cw("show", f"d{n}")
                self.cw("issue", f"d{n}", "--to", "Skylark", "--purpose", "review",
                        "--file", rel, expect=SHOWN)

    def test_a_listed_file_inside_another_stays_in(self):
        self.internal("`50_working/analysis/margin.png`")
        secret = b"\x89PNG margin 12"
        self.put("50_working/analysis/margin.png", secret)
        self.draft()
        files = {"a.xlsx": package({"xl/media/image1.png": secret}),
                 "a.odt": package({"mimetype": "x", "Pictures/margin.png": b"other"}),
                 "b.odt": package({"mimetype": "x", "Pictures/1.png": secret}),
                 "a.docx": package({"word/embeddings/x.zip": package({"q.png": secret})})}
        locked = bytearray(package({"margin.png": b"other"}))
        for mark, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            locked[locked.index(mark) + at] |= 1  # as if it had a password
        files["locked.zip"] = bytes(locked)
        if leaks.extract_text.load_pypdf():
            import pypdf
            for name, inner, data in (("a.pdf", "margin.png", b"other"),
                                      ("b.pdf", "x.png", secret),
                                      ("c.pdf", "x.zip", files["a.xlsx"])):
                writer, out = pypdf.PdfWriter(), io.BytesIO()
                writer.add_blank_page(100, 100)
                writer.add_attachment(inner, data)
                writer.write(out)
                files[name] = out.getvalue()
            files["a.txt"] = files["a.pdf"]
        for name, data in files.items():
            with self.subTest(name=name):
                self.assertIn("internal only", self.cw(
                    "issue", "pump", "--to", "Skylark", "--purpose", "review", "--file",
                    self.put(f"50_working/drafts/pump/{name}", data), expect=REFUSED))

    def test_two_headings_of_one_name_stop_the_command(self):
        rel = self.draft()
        project = self.root / "00_AI_context/PROJECT.md"
        good = project.read_text(encoding="utf-8")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "review", "--file", rel]
        for heading in ("# Internal only", "## Internal only", "### Internal only"):
            with self.subTest(heading=heading):
                project.write_text(good + f"\n{heading}\n\n- `pump.md`\n", encoding="utf-8")
                self.assertIn("two headings", self.cw(*args, expect=REFUSED))
        for text in ("## Internal only\n\n- `pump.md`\n\n" + good,
                     good + "\n##  Internal  only\n\n- `pump.md`\n"):
            project.write_text(text, encoding="utf-8")
            self.assertIn("two headings", self.cw(*args, expect=REFUSED))
        project.write_text(good, encoding="utf-8")
        rel = self.shell()
        path = self.root / "00_AI_context/datasets/report.md"
        path.write_text(path.read_text(encoding="utf-8")
                        + "\n# Terms to check for\n\n- `Ours`\n", encoding="utf-8")
        self.assertIn("two headings", self.cw("start", "pump", "--example", rel,
                                              expect=REFUSED))

    def test_what_was_not_compared_with_the_internal_only_list_is_named(self):
        secret = b"\xff\xd8\xff JPEG margin 12"
        self.put("50_working/analysis/margin.jpg", secret)
        long = "This page has enough words on it to count as a page with a text layer. "
        files = {
            "a.odt": (package({"mimetype": "x", "Object 1": pdf("margin")}), "Object 1"),
            "a.docx": (package({"word/embeddings/oleObject1.bin": b"\xd0\xcf\x11\xe0"}),
                       "oleObject1.bin"),
            "a.tar": (b"tar", "the whole file (.tar)"),
            "a.7z": (b"7z", "the whole file (.7z)"), "a.eml": (b"mail", "the whole file (.eml)"),
            "a.doc": (b"\xd0\xcf\x11\xe0", "the whole file (.doc)"),
            "a.xml": (b"<a><binaryData>/9j/</binaryData></a>", "encoded text"),
            "b.xml": ("<a><binaryData>/9j/</binaryData></a>".encode("utf-16"),
                      "encoded text")}
        if leaks.extract_text.load_pypdf():
            import base64
            import pypdf
            from pypdf.generic import (ArrayObject, DecodedStreamObject, NameObject,
                                       NumberObject, StreamObject)

            def made(change):
                writer, out = pypdf.PdfWriter(io.BytesIO(pdf(long))), io.BytesIO()
                change(writer)
                writer.write(out)
                return out.getvalue()

            def picture(*filters):
                def change(writer):
                    image = StreamObject()
                    image._data = base64.a85encode(secret) + b"~>"
                    image.update({NameObject("/Subtype"): NameObject("/Image"), NameObject(
                        "/Filter"): ArrayObject(map(NameObject, filters))})
                    writer.pages[0][NameObject("/Pic")] = writer._add_object(image)
                return change

            def damaged(writer):
                writer.add_attachment("other.7z", b"7z")
                meta = DecodedStreamObject()
                meta.set_data(b"<broken")
                meta[NameObject("/Type")] = NameObject("/Metadata")
                writer._root_object[NameObject("/Metadata")] = writer._add_object(meta)
            files["pic.pdf"] = made(picture("/ASCII85Decode", "/DCTDecode")), "a picture"

            def inline(stream):
                def change(writer):
                    page, part = writer.pages[0], DecodedStreamObject()
                    part.set_data(stream)
                    page[NameObject("/Contents")] = ArrayObject(
                        [page.raw_get("/Contents"), writer._add_object(part)])
                return change

            def pattern(writer):
                part = DecodedStreamObject()
                part.set_data(b"q BI /W 1 /H 1 /BPC 8 /CS /G ID x EI Q")
                part[NameObject("/PatternType")] = NumberObject(1)
                writer.pages[0][NameObject("/P")] = writer._add_object(part)
            for n, stream in enumerate((b"q BI /W 1 /H 1 /BPC 8 /CS /G ID x EI Q",
                                        b"q BI/W 1/H 1/BPC 8/CS/G ID x EI Q",
                                        b"q BI /W 1 /H 1 /BPC 8 /CS /G /D [0 1]ID x EI Q")):
                files[f"inline{n}.pdf"] = made(inline(stream)), "a picture"
            files["pattern.pdf"] = made(pattern), "a picture"
            files["jpx.pdf"] = made(picture("/JPXDecode")), "a picture"
            files["meta.pdf"] = made(damaged), "a damaged object"
            files["inner.pdf"] = files["meta.pdf"][0], "other.7z: the whole file"
        for listed in (False, True):
            if listed:
                self.draft()
                self.internal("`margin.jpg`")
            for name, (data, said) in files.items():
                with self.subTest(name=name, listed=listed):
                    self.draft(slug="d", name=name, text=data)
                    args = ["issue", "d", "--to", "Skylark", "--purpose", "review", "--file",
                            f"50_working/drafts/d/{name}"]
                    shown = self.cw(*args, expect=SHOWN)
                    line, = [x for x in shown.splitlines() if "NOT INSPECTED  " in x
                             and said in x]
                    self.assertIn(name, line)
                    self.assertEqual("NOT COMPARED with the internal-only" in shown, listed)
        self.assertIn("not inspected: ", self.release(
            f"50_working/drafts/d/{name}", slug="d", purpose="review")["note"])

    def test_one_damaged_object_does_not_hide_a_listed_attachment(self):
        if not leaks.extract_text.load_pypdf():
            self.skipTest("pypdf is not installed")
        import pypdf
        from pypdf.generic import DecodedStreamObject, NameObject
        self.internal("`margin.txt`")
        self.put("50_working/analysis/margin.txt", "12")
        writer, out = pypdf.PdfWriter(io.BytesIO(pdf("x"))), io.BytesIO()
        writer.add_attachment("figures.txt", b"12")
        meta = DecodedStreamObject()
        meta.set_data(b"<broken")
        meta[NameObject("/Type")] = NameObject("/Metadata")
        writer._root_object[NameObject("/Metadata")] = writer._add_object(meta)
        writer.write(out)
        self.assertIn("internal only", self.cw(
            "issue", "pump", "--to", "Skylark", "--purpose", "review", "--file",
            self.draft(name="a.pdf", text=out.getvalue()), expect=REFUSED))

    def test_another_spelling_of_a_path_does_not_avoid_the_owners_controls(self):
        if not (self.root / "80_TOOLS").exists():
            self.skipTest("this disk tells capitals apart")
        self.cw("start", "pump", "--shell", self.shell(footer="Wren Ltd"), expect=FOUND)
        self.draft("clean")
        for rel in ("50_working/Drafts/pump/pump.docx", "50_WORKING/drafts/PUMP/Pump.docx",
                    str(self.root).upper() + "/50_working/drafts/pump/pump.docx"):
            with self.subTest(rel=rel):
                out = self.cw("issue", "clean", "--to", "Skylark", "--purpose", "formal",
                              "--file", rel, expect=FOUND)
                self.assertIn("FOUND  'Wren Ltd'", out)

    def test_a_replaced_request_voids_the_approval(self):
        args = ["--party", "Skylark", "--subject", "Request", "--action", "open"]
        self.cw("ingest", self.put("_inbox/1.txt", "1"), *args)
        ask = self.views()[0]["id"]
        issue = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                 self.draft(), "--answers", ask]
        code = self.code(*issue)
        self.cw("ingest", self.put("_inbox/2.txt", "2"), *args, "--supersedes", ask)
        out = self.cw(*issue, "--approve", code, expect=SHOWN)
        self.assertIn("no longer current", out)
        self.assertIn("status: superseded by", out)
        # Any other change of that row counts too, shown or not.
        code = self.code(*issue)
        log.change(self.root, ask, note="Asked again by phone")
        self.cw(*issue, "--approve", code, expect=SHOWN)

    def test_a_code_is_for_one_project(self):
        rel = self.draft()
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        code = self.code(*args)
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run([sys.executable, ROOT / "bin/new_project.py", temp,
                            "--template", "cowork", "--company", "Finch",
                            "--short-name", "Pier", "--client", "Harbour Board"],
                           check=True, capture_output=True)
            self.root = Path(temp).resolve() / "Cowork-Finch-Pier"
            self.draft()
            self.assertNotEqual(code, self.code(*args))

    def test_the_log_itself_does_not_go_out(self):
        self.freeze()
        self.draft("clean")
        for rel in ("40_revisions/LOG.md", "40_revisions/LOG.jsonl"):
            for purpose in ("formal", "review"):
                self.assertIn("never recorded", self.cw(
                    "issue", "clean", "--to", "Skylark", "--purpose", purpose, "--file",
                    rel, expect=REFUSED))

    def test_another_documents_file_keeps_its_own_controls(self):
        self.cw("start", "pump", "--shell", self.shell(footer="Wren Ltd"), expect=FOUND)
        self.draft("clean")
        rel = "50_working/drafts/pump/pump.docx"
        args = ["issue", "clean", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        self.assertIn("FOUND  'Wren Ltd'", self.cw(*args, expect=FOUND))
        self.cw("freeze", "pump")
        self.assertIn("kept revisions", self.cw(*args, expect=REFUSED))
        args[-1] = "40_revisions/pump/R01/pump.docx"
        self.cw(*args, expect=FOUND)

    def test_only_what_was_frozen_goes_out_as_the_revision(self):
        self.freeze()
        self.cw("ingest", self.put("_inbox/r.md", "Owl's view"), "--return-on", "pump",
                "R01", "--party", "Owl", "--subject", "Comments")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--rev",
                "R01", "--file"]
        self.assertIn("not one of the files frozen",
                      self.cw(*args, "returns/r.md", expect=REFUSED))
        self.draft("letter")
        self.cw("issue", "letter", "--to", "Skylark", "--purpose", "formal", "--file",
                "40_revisions/pump/R01/returns/r.md", expect=SHOWN)

    def test_the_code_covers_all_that_was_shown(self):
        self.cw("ingest", self.put("_inbox/ask.txt", "ask"), "--party", "Skylark",
                "--subject", "Request", "--action", "open")
        ask = self.views()[0]["id"]
        rel = self.draft()
        control = self.root / "00_AI_context/documents/pump.md"
        head = "|---|---|---|---|---|\n"

        def requirement():
            text = control.read_text(encoding="utf-8")
            control.write_text(text.replace(head, head + "| 1 | x | Weight | | open |\n",
                                            1), encoding="utf-8")
        changes = {
            "the request is closed": lambda: log.change(self.root, ask, action="closed"),
            "an unlisted example fits": lambda: self.context("20_basis/o.md", ["Ours"]),
            "a requirement": requirement,
            "an idle pattern": lambda: self.internal("`nothing.txt`"),
            "a file beside it": lambda: self.draft(name="new.md", text="n"),
            "the title": lambda: control.write_text(control.read_text(
                encoding="utf-8").replace("Pump report", "Pump study"), encoding="utf-8")}
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel,
                "--answers", ask]
        for name, change in changes.items():
            with self.subTest(name=name):
                code = self.code(*args)
                change()
                self.assertIn("NOTHING WENT OUT",
                              self.cw(*args, "--approve", code, expect=SHOWN))
        code = self.code(*args)
        with patch.object(cowork, "today", return_value="2999-01-01"):
            self.cw(*args, "--approve", code, expect=SHOWN)
        self.assertEqual(self.views("issue"), [])
        self.cw(*args, "--approve", code)

    def test_a_term_found_after_the_preview_blocks_even_with_a_fitting_code(self):
        self.cw("start", "pump", "--shell", self.shell(body=[("Text", 0)]))
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                "50_working/drafts/pump/pump.docx"]
        code = self.code(*args)
        self.context("20_basis/shells/report.docx", ["Text"])
        before = self.frozen()
        self.cw(*args, "--approve", code, expect=FOUND)
        with patch.object(cowork, "approval", return_value="fits"):
            self.cw(*args, "--approve", "fits", expect=FOUND)
        self.assertEqual((before, self.views()), (self.frozen(), []))
        self.assertFalse((self.root / names.PENDING).exists())

    def test_a_blank_row_id_corrects_nothing(self):
        self.release(self.draft())
        for blank in ("", " "):
            self.cw("not-sent", blank, "--source", "the user", expect=REFUSED)
        self.assertEqual(self.views("issue")[0]["status"], "current")

    def test_a_leak_stops_until_the_user_rules(self):
        self.cw("start", "pump", "--shell", self.shell(footer="Wren Ltd"), expect=FOUND)
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                "50_working/drafts/pump/pump.docx"]
        self.cw(*args, "--approve", "0" * 12, expect=FOUND)
        self.cw(*args, "--allow", "Wren Ltd", expect=REFUSED)
        ruled = args + ["--allow", "Wren Ltd", "--note", "user: they are our partner"]
        self.cw(*ruled, "--approve", self.code(*ruled))
        self.assertIn("allowed by the user: Wren Ltd", self.views("issue")[0]["note"])

    def test_issue_needs_to_know_which_shells_were_used(self):
        rel = self.draft()
        control = self.root / "00_AI_context/documents/pump.md"
        text = control.read_text(encoding="utf-8")
        for bad in (text.replace("- none", ""),
                    text.replace("Shell and examples used", "Shells"),
                    text.replace("- none", "- the old report")):
            control.write_text(bad, encoding="utf-8")
            self.cw("issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                    rel, expect=REFUSED)

    def test_a_controlled_document_goes_out_from_its_revision(self):
        rel = self.draft()
        self.cw("freeze", "pump")
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file"]
        self.cw(*args, rel, expect=REFUSED)
        self.cw(*args, rel, "--rev", "R01", expect=REFUSED)
        self.cw(*args, "pump.md", "--rev", "R02", expect=REFUSED)
        self.put("40_revisions/pump/R01/pump.md", "altered")
        self.assertIn("not as first recorded",
                      self.cw(*args, "pump.md", "--rev", "R01", expect=REFUSED))

    def test_what_may_not_go_out(self):
        self.draft()
        for rel in ("00_AI_context/PROJECT.md", "80_tools/log.py", "_inbox/x.txt",
                    "90_temp/x.txt", "50_working/_extracted/x.md"):
            if not (self.root / rel).exists():
                self.put(rel)
            self.cw("issue", "pump", "--to", "Skylark", "--purpose", "review", "--file",
                    rel, expect=REFUSED)

    def test_the_content_is_hashed_afresh(self):
        self.freeze(text="original")
        rel = "40_revisions/pump/R01/pump.md"
        path = self.root / rel
        st = path.stat()
        path.write_bytes(b"0riginal")
        import os
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.cw("issue", "pump", "--to", "Skylark", "--purpose", "formal", "--rev",
                "R01", "--file", "pump.md", expect=REFUSED)

    def test_a_package_that_fails_to_build_leaves_no_trace(self):
        rel = self.draft()
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        code = self.code(*args)
        before = self.frozen()
        with patch.object(cowork.shutil, "copy2", side_effect=OSError("disk full")):
            self.cw(*args, "--approve", code, expect=REFUSED)
        self.assertEqual((before, self.views()), (self.frozen(), []))
        self.assertFalse((self.root / names.PENDING).exists())

    def test_a_stale_answer_link_is_found_before_filing(self):
        rel = self.draft()
        before = self.frozen()
        self.cw("issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel,
                "--answers", "nothing", expect=REFUSED)
        self.assertEqual(before, self.frozen())


# --------------------------------------------------------------------------
# refusals that every command shares
# --------------------------------------------------------------------------

class Guards(Case):

    def commands(self):
        self.put("_inbox/a.txt", "a")
        rel = self.draft()
        issue = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel]
        return (["ingest", "_inbox/a.txt", "--party", "Skylark", "--subject", "A"],
                ["freeze", "pump"], [*issue, "--approve", self.code(*issue)])

    def refused(self, commands, word):
        before = self.frozen()
        for args in commands:
            with self.subTest(command=args[0]):
                code, out = self.cli(*args)
                self.assertEqual(code, REFUSED, out)
                self.assertIn(word, out)
                self.assertEqual(before, self.frozen())
                self.assertFalse((self.root / names.PENDING).exists())

    def test_missing_changed_and_matching_old_startup_files(self):
        commands = self.commands()
        good = (self.root / "CLAUDE.md").read_bytes()
        old = good.replace(b"0.1.1", b"0.0.9")
        self.assertNotEqual(good, old)
        for claude, agents in ((good, None), (good + b"x", good), (old, old)):
            for name, data in (("CLAUDE.md", claude), ("AGENTS.md", agents)):
                path = self.root / name
                path.unlink(missing_ok=True)
                if data is not None:
                    path.write_bytes(data)
            self.refused(commands, "is missing" if agents is None else "start-up text")

    def test_conflict_copies(self):
        commands = self.commands()
        for rel in ("00_AI_context/HASHES-DESK.jsonl", "30_exchange/LOG-DESK.jsonl"):
            self.put(rel)
            self.refused(commands, rel)
            (self.root / rel).unlink()

    def test_competing_freezes(self):
        commands = self.commands()
        self.cw("freeze", "pump")
        # A copy in another folder: files alone.
        shutil.copytree(self.root / "40_revisions/pump/R01",
                        self.root / "40_revisions/pump/R01-DESK")
        self.refused(commands, "COMPETING FREEZE")
        shutil.rmtree(self.root / "40_revisions/pump/R01-DESK")
        # Two rows in one log: rows alone.
        path = self.root / "40_revisions/LOG.jsonl"
        row = json.loads(path.read_text())
        with open(path, "a") as f:
            f.write(json.dumps({**row, "id": "other"}) + "\n")
        self.refused(commands, "COMPETING FREEZE")

    def test_the_two_identity_rules_agree(self):
        for name in ("Skylark", "SKYLARK", "Straße", "Café", "Cafe\u0301", "İzmir"):
            self.assertEqual(names.identity(name), log.identity(name))
        with self.assertRaises(ValueError):
            names.existing("pump", ["Pump", "PUMP"])

    def test_two_spellings_are_reported_over_the_folders_the_commands_use(self):
        self.freeze()
        self.put("30_exchange/received/Heron/a.txt")
        self.put("30_exchange/issued/heron/b.txt")
        self.put("50_working/drafts/Crane/c.md")
        self.put("00_AI_context/documents/crane.md")
        self.assertEqual(index.split_names(self.root), [
            "Heron in 30_exchange/received/; heron in 30_exchange/issued/",
            "Crane in 50_working/drafts/; crane in 00_AI_context/documents/"])
        self.assertIn("TWO SPELLINGS", self.scan()[1])
        self.cw("start", "crane", expect=REFUSED)


# --------------------------------------------------------------------------
# interruption
# --------------------------------------------------------------------------

class Interrupted(Case):

    def points(self):
        """(name, patch) for a stop at each step after the marker is written."""
        real_place, real_append = cowork.place, log.append
        count = []

        def second_file(root, record):
            count.append(1)
            if len(count) == 2:
                raise Killed
            real_place(root, record)

        def after_row(*a, **k):
            real_append(*a, **k)
            raise Killed
        yield "between two files", patch.object(cowork, "place", second_file)
        yield "before the hashes", patch.object(hashes, "record_first", side_effect=Killed)
        yield "before the row", patch.object(log, "append", side_effect=Killed)
        yield "after the row", patch.object(log, "append", after_row)
        yield "within LOG.md", patch.object(log, "render", side_effect=Killed)
        yield "before the index", patch.object(cowork, "refresh", side_effect=Killed)
        yield "before the marker goes", patch.object(cowork, "retire_marker",
                                                     side_effect=Killed)

    def test_each_command_at_each_step(self):
        fresh = self.root.parent / "start"
        self.put("_inbox/a.txt", "a")
        self.put("_inbox/b.txt", "b")
        rel, annex = self.draft(), self.draft(name="pump-annex.md", text="annex")
        issue = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file", rel,
                 "--file", annex]
        commands = (["ingest", "_inbox/a.txt", "_inbox/b.txt", "--party", "Skylark",
                     "--subject", "A"], ["freeze", "pump"],
                    [*issue, "--approve", self.code(*issue)])
        cowork.refresh(self.root)
        shutil.move(self.root, fresh)
        for again in (False, True):
            for args in commands:
                for name, stop in self.points():
                    with self.subTest(command=args[0], stop=name, again=again):
                        shutil.copytree(fresh, self.root)
                        with stop, self.assertRaises(Killed):
                            self.run_tool(cowork, *args)
                        self.assertIn("PENDING", self.scan()[1])
                        self.cw("start", "crane", expect=REFUSED)
                        self.cw(*(args if again else ["resume"]))
                        self.assertFalse((self.root / names.PENDING).exists())
                        rows = log.load(self.root)
                        self.assertEqual([len(r["files"]) for r in rows], [2])
                        self.assertEqual(len(hashes.load(self.root)), 2)
                        self.assertEqual(log.check(self.root), [])
                        code, out = self.scan()
                        self.assertEqual(code, 0, out)
                        shutil.rmtree(self.root)
        shutil.copytree(fresh, self.root)

    def test_another_command_waits(self):
        self.draft()
        with patch.object(hashes, "record_first", side_effect=Killed), \
                self.assertRaises(Killed):
            self.run_tool(cowork, "freeze", "pump")
        self.put("_inbox/a.txt")
        self.assertIn("comes first", self.cw(
            "ingest", "_inbox/a.txt", "--party", "Skylark", "--subject", "A",
            expect=REFUSED))

    def test_abandon_before_the_hashes(self):
        self.draft()
        self.kill(hashes, "record_first", "freeze", "pump")
        self.put("40_revisions/pump/R01/.DS_Store")
        self.cw("abandon")
        self.assertFalse((self.root / "40_revisions/pump/R01").exists())
        self.assertEqual(len(list((self.root / "_to_delete").rglob("pump.md"))), 1)
        self.assertEqual(self.scan()[0], 0)
        self.cw("freeze", "pump")
        self.assertEqual([v["rev"] for v in self.views("freeze")], ["R01"])

    def tool(self, name, *args):
        done = subprocess.run([sys.executable, self.root / "80_tools" / name, *args],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def step(self, number, *, code=0):
        """The commands of one step of README.md, "If a command was interrupted",
        run as they stand there. Returns what the last one says."""
        readme = (self.root / "README.md").read_text(encoding="utf-8")
        part = readme.split("### If a command was interrupted\n")[1].split("\nWord, Excel")[0]
        text = part.split(f"\n{number}. ")[1].split(f"\n{number + 1}. ")[0]
        found = re.findall(r"`((?:extract_text|update_index|log)\.py[^`]*)`", text)
        for command in found:
            tool, *args = command.split()
            done = subprocess.run([sys.executable, self.root / "80_tools" / tool, *args],
                                  capture_output=True, text=True, encoding="utf-8")
            if command != "log.py check" or number == 5:
                self.assertEqual(done.returncode, code if command == found[-1] else 0,
                                 command + done.stdout + done.stderr)
        return done.stdout

    def set_marker_aside(self):
        n = len(list((self.root / "90_temp").glob("PENDING*")))
        aside = self.root / f"90_temp/PENDING-{n}.json"
        self.assertFalse(aside.exists())
        (self.root / names.PENDING).rename(aside)

    def step_4(self, folder):
        """What the user does by hand, from the marker alone. Returns what stays."""
        self.assertFalse((self.root / "_to_delete" / folder).exists())
        hashed = {x["path"] for x in hashes.load(self.root)}
        listed = {p for row in log.load(self.root) for p in log.paths(row)}
        stay, moved = [], []
        readme = " ".join((self.root / "README.md").read_text(encoding="utf-8").split())
        for text in ('Move the files into it that are listed under "files"',
                     'For each file listed under "files" that is in `HASHES.jsonl` and is '
                     "no longer in its place, whether you moved it or it was already "
                     "missing"):
            self.assertIn(text, readme)
        for record in cowork.read_pending(self.root)["files"]:
            path = self.root / record["path"]
            if path.exists() and record["path"] not in listed and record["staged"]:
                target = self.root / "_to_delete" / folder / record["path"]
                self.assertFalse(target.exists())
                target.parent.mkdir(parents=True, exist_ok=True)
                path.rename(target)
                moved.append(record["path"])
                if not any(path.parent.iterdir()):
                    path.parent.rename(self.root / "_to_delete" / folder
                                       / f"empty-{len(moved)}")
            elif not record["staged"]:
                stay.append(record["path"])
        for path in [r["path"] for r in cowork.read_pending(self.root)["files"]]:
            if path in hashed and not (self.root / path).exists():
                self.tool("hashes.py", "rule", path, "--note",
                          "given up before it was logged")
        self.set_marker_aside()
        return stay

    def refused_by_both(self, *said):
        before = self.whole()
        self.cw("resume", expect=REFUSED)
        out = self.cw("abandon", expect=REFUSED)
        for text in (*said, "If a command was interrupted"):
            self.assertIn(text, out)
        self.assertEqual(before, self.whole())

    def test_the_users_steps_for_a_revision_given_up(self):
        self.assertIn("If a command was interrupted", " ".join(
            (self.root / "CLAUDE.md").read_text(encoding="utf-8").split()))
        self.put("00_AI_context/cases/B7.md", "# B7")
        rel = self.draft(text="1")
        self.cw("freeze", "pump")
        for text in "23":  # twice, so that names meet in 90_temp/ and _to_delete/
            self.put(rel, text)
            self.kill(log, "append", "freeze", "pump", "--case", "B7")
            case = self.root / "00_AI_context/cases/B7.md"
            case.rename(self.root / "90_temp/B7.md")
            self.refused_by_both(f"R0{text}/pump.md has its first hash")
            self.step_4(f"given-up-{text}")
            (self.root / "90_temp/B7.md").rename(case)
            self.step(5)
        # The numbers stay used.
        self.cw("freeze", "pump", "--rev", "R02", expect=REFUSED)
        self.cw("freeze", "pump")
        self.assertEqual([v["rev"] for v in self.views()], ["R01", "R04"])
        self.assertEqual({p.read_text() for p in (self.root / "_to_delete").rglob("pump.md")},
                         {"2", "3"})

    def test_the_users_steps_for_files_of_one_name_and_one_placed_by_hand(self):
        self.put("00_AI_context/cases/B7.md", "# B7")
        loose = self.put("30_exchange/received/Skylark/loose.txt", "loose")
        for side in ("East", "West"):
            self.put(f"_inbox/{side}/d.txt", side)
        args = ["ingest", loose, "_inbox/East", "_inbox/West", "--party", "Skylark",
                "--subject", "D"]
        self.kill(log, "append", *args, "--case", "B7")
        (self.root / "00_AI_context/cases/B7.md").rename(self.root / "90_temp/B7.md")
        self.refused_by_both("East/d.txt has its first hash")
        self.assertEqual(self.step_4("given-up"), [loose])
        self.assertEqual({p.read_text() for p in (self.root / "_to_delete").rglob("d.txt")},
                         {"East", "West"})
        self.cw("ingest", loose, "--party", "Skylark", "--subject", "Loose")
        self.assertTrue((self.root / loose).exists())
        self.step(5)
        self.cw("ingest", "_inbox/East", "_inbox/West", "--party", "Skylark", "--subject",
                "D", "--folder", "second")
        self.step(5)

    def test_the_users_steps_when_a_file_is_missing_already(self):
        files = [self.put(f"_inbox/{n}.txt", n) for n in "ab"]
        self.kill(log, "append", "ingest", *files, "--party", "Skylark", "--subject", "A")
        (self.root / "30_exchange/received/Skylark/a.txt").unlink()
        self.refused_by_both("a.txt has its first hash")
        self.step_4("given-up")
        self.step(5)

    def test_a_command_looks_for_links_once(self):
        real, seen = subprocess.run, []

        def run(*args, **kw):
            seen.append(os.environ.get(layout._LOOKED))
            return real(*args, **kw)
        with patch.object(layout, "check_links", wraps=layout.check_links) as look, \
                patch.object(cowork.subprocess, "run", run):
            self.cw("ingest", self.put("_inbox/a.txt"), "--party", "Skylark",
                    "--subject", "A")
        self.assertEqual((look.call_count, seen), (1, [str(self.root)] * 2))
        self.assertNotIn(layout._LOOKED, os.environ)
        with layout.one_look(self.root.parent), layout.one_look(self.root):
            self.assertEqual(os.environ[layout._LOOKED], str(self.root))
        self.assertNotIn(layout._LOOKED, os.environ)
        with patch.dict(os.environ, {layout._LOOKED: "earlier"}):
            with layout.one_look(self.root):
                pass
            self.assertEqual(os.environ[layout._LOOKED], "earlier")
        # What a tool is told holds for this project only.
        with patch.dict(os.environ, {layout._LOOKED: "elsewhere"}), \
                patch.object(layout, "check_links") as look:
            layout.check_startup(self.root)
        look.assert_called_once()

    def test_the_users_steps_when_only_the_text_layer_fails(self):
        self.kill(cowork, "refresh", "ingest", docx(self.root / "_inbox/b.docx",
                                                    [("Wren", 0)]),
                  "--party", "Skylark", "--subject", "B")
        with patch.object(cowork, "refresh", side_effect=cowork.Refused("x")):
            self.cw("resume", expect=REFUSED)
        self.assertIn("log row", self.cw("abandon", expect=REFUSED))
        self.set_marker_aside()
        self.step(3)
        self.step(5)
        text, = (self.root / "50_working/_extracted").rglob("b.docx*")
        self.assertIn("Wren", text.read_text(encoding="utf-8"))
        self.assertNotIn("NOT EXTRACTED", self.scan()[1])

    def test_the_users_steps_when_a_filed_file_is_lost(self):
        self.kill(log, "render", "ingest", self.put("_inbox/a.txt", "a"), "--party",
                  "Skylark", "--subject", "A")
        lost = "30_exchange/received/Skylark/a.txt"
        (self.root / lost).unlink()
        self.refused_by_both()
        self.tool("hashes.py", "rule", lost, "--note", "lost")
        self.cw("resume")
        self.assertIn("goes on saying that it is missing", " ".join(
            (self.root / "README.md").read_text(encoding="utf-8").split()))
        out, = self.step(5, code=1).splitlines()
        self.assertIn("missing", out)
        self.assertIn(lost, out)

    def test_a_link_made_during_an_interruption_moves_nothing(self):
        rel = self.draft()
        self.kill(hashes, "record_first", "freeze", "pump")
        folder = self.root / "40_revisions/pump/R01"
        folder.rename(self.root.parent / "R01")
        try:
            folder.symlink_to((self.root / rel).parent, target_is_directory=True)
        except OSError:
            self.skipTest("this machine makes no links")
        for command in ("resume", "abandon"):
            self.assertIn("is a link", self.cw(command, expect=REFUSED))
        self.assertTrue((self.root / rel).exists())
        folder.unlink()
        (self.root.parent / "R01").rename(folder)
        self.cw("resume")
        self.kill(cowork, "clear_inbox", "ingest", self.put("_inbox/a.txt", "a"),
                  "--party", "Skylark", "--subject", "A")
        filed = self.root / "30_exchange/received/Skylark/a.txt"
        filed.unlink()
        filed.symlink_to(self.root / "_inbox/a.txt")
        self.assertIn("is a link", self.cw("resume", expect=REFUSED))
        self.assertTrue((self.root / "_inbox/a.txt").exists())

    def test_the_views_and_the_index_are_finished_too(self):
        self.draft()
        self.kill(log, "render", "freeze", "pump")
        half = self.put("40_revisions/." + "a" * 32 + ".tmp")
        self.assertFalse((self.root / "40_revisions/LOG.md").exists())
        self.assertIn("PENDING", subprocess.run(
            [sys.executable, self.root / "80_tools/update_index.py"],
            capture_output=True, text=True, encoding="utf-8").stdout)
        self.assertNotIn("PENDING", self.cli("resume")[1])
        self.assertIn("R01", (self.root / "40_revisions/LOG.md").read_text())
        self.assertFalse((self.root / half).exists())

    def pending_issue(self, target, name, *extra):
        """An approved issue, stopped. Returns its arguments."""
        rel = self.draft()
        args = ["issue", "pump", "--to", "Skylark", "--purpose", "formal", "--file",
                rel, *extra]
        args += ["--approve", self.code(*args)]
        self.kill(target, name, *args)
        return args

    def test_an_interrupted_issue_is_checked_again(self):
        """Veto, terms and log, before placing and after the first hashes."""
        def veto():
            self.internal("`pump.md`")

        def term():
            self.context("20_basis/x.md", ["Ours"])
            path = self.root / "00_AI_context/documents/pump.md"
            path.write_text(path.read_text(encoding="utf-8").replace(
                "\n- none\n",
                "\n- `20_basis/x.md` — shell — `00_AI_context/datasets/x.md`\n"),
                encoding="utf-8")

        def other_issue():
            row = log.prepare(
                self.root, "issue", doc="pump", subject="S", party="Skylark",
                date="2026-01-01",
                files=[self.put("30_exchange/issued/Skylark/2026-01-01/p.md")])
            log.append(self.root, log.load(self.root), row)
        start = self.root.parent / "start"
        shutil.copytree(self.root, start)
        for change in (veto, term, other_issue):
            for target, name in ((cowork, "place"), (log, "append")):
                for again in (False, True):
                    with self.subTest(change=change.__name__, at=name, again=again):
                        shutil.rmtree(self.root)
                        shutil.copytree(start, self.root)
                        args = self.pending_issue(target, name)
                        lines = len(hashes.load(self.root))
                        change()
                        rows = log.load(self.root)
                        out = self.cw(*(args if again else ["resume"]), expect=REFUSED)
                        self.assertIn("abandon", out)
                        self.assertEqual(log.load(self.root), rows)
                        if name == "append":  # hashed: only the user can end it
                            before = self.whole()
                            self.cw("abandon", expect=REFUSED)
                            self.assertEqual(before, self.whole())
                            continue
                        self.cw("abandon")
                        self.assertEqual(log.load(self.root), rows)
                        self.assertEqual([k for k in self.frozen() if "2026-12" in k
                                          or cowork.today() in k], [])
                        self.assertEqual(sum(x["kind"] == "first" for x in
                                             hashes.load(self.root)), lines)
                        self.assertNotIn("GONE", self.scan()[1])

    def test_an_interrupted_issue_keeps_its_date(self):
        self.pending_issue(cowork, "place")
        day = cowork.today()
        with patch.object(cowork, "today", return_value="2999-01-01"):
            self.cw("resume")
        self.assertEqual(self.views("issue")[0]["date"], day)

    def test_a_file_that_appears_in_the_issue_folder_stops_it(self):
        self.pending_issue(hashes, "record_first")
        extra = self.put(f"30_exchange/issued/Skylark/{cowork.today()}/extra.txt")
        self.assertIn("extra.txt", self.cw("resume", expect=REFUSED))
        self.assertEqual(self.views("issue"), [])
        self.cw("abandon")
        self.assertTrue((self.root / extra).exists())  # not ours to move

    def test_another_machines_revision_arrives_meanwhile(self):
        rel = self.draft(text="same")
        self.kill(cowork, "place", "freeze", "pump")
        theirs = {"40_revisions/pump/R01/pump.md": b"same",
                  "40_revisions/pump/R01/annex.md": b"theirs"}
        for path, data in theirs.items():
            self.put(path, data)
        hashes.record_first(self.root, {p: cowork.sha(d) for p, d in theirs.items()},
                            "freeze 0123")
        self.cw("resume", expect=REFUSED)
        self.cw("abandon")
        self.assertEqual({k: v for k, v in self.frozen().items() if "R01" in k}, theirs)
        self.assertEqual({e["accepted"] is None for e in hashes.history(
            hashes.load(self.root)).values()}, {False})
        self.assertTrue((self.root / rel).exists())

    def test_an_operation_knows_its_own_row(self):
        """A row with the same kind and the same files is not its own."""
        args = ["ingest", self.put("_inbox/a.txt"), "--party", "Skylark", "--subject"]
        self.kill(log, "append", *args, "mine")
        plan = cowork.read_pending(self.root)
        log.append(self.root, log.load(self.root),
                   {**plan["row"], "id": "another", "subject": "other"})
        self.cw("resume")
        self.assertEqual([v["subject"] for v in self.views()], ["other", "mine"])

    def test_an_abandon_that_was_stopped_can_only_be_completed(self):
        files = [self.put(f"_inbox/{n}.txt", n) for n in "abc"]
        args = ["ingest", *files, "--party", "Skylark", "--subject", "A"]
        self.kill(hashes, "record_first", *args)
        filed = [f"30_exchange/received/Skylark/{n}.txt" for n in "abc"]
        start = self.root.parent / "start"
        shutil.copytree(self.root, start)
        real = cowork.mark
        # Stopped after `moves` files were moved, the last one not yet written down.
        for moves in (1, 2, 3):
            with self.subTest(moves=moves):
                shutil.rmtree(self.root)
                shutil.copytree(start, self.root)
                left = [moves]

                def mark(root, plan):
                    if not left[0]:
                        raise Killed
                    left[0] -= 1
                    real(root, plan)
                with patch.object(cowork, "mark", mark), self.assertRaises(Killed):
                    self.run_tool(cowork, "abandon")
                self.assertEqual(cowork.read_pending(self.root)["moved"], filed[:moves - 1])
                before = self.whole()
                for again in (["resume"], args):
                    self.cw(*again, expect=REFUSED)
                self.assertEqual(before, self.whole())
                if moves < 3:  # any other missing file stops it
                    (self.root / filed[2]).rename(self.root / "90_temp/c.txt")
                    before = self.whole()
                    out = self.cw("abandon", expect=REFUSED)
                    self.assertIn(f"{filed[2]} is missing", out)
                    self.assertEqual(f"and before: {filed[0]}" in out, moves == 2)
                    self.assertEqual(before, self.whole())
                    (self.root / "90_temp/c.txt").rename(self.root / filed[2])
                self.cw("abandon")
                self.assertEqual((self.views(), [k for k in self.frozen() if k in filed]),
                                 ([], []))
                self.assertEqual(len(list((self.root / "_to_delete").rglob("?.txt"))), 3)
                self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))
                self.cw(*args)

    def test_abandon_moves_nothing_unless_all_is_there_unchanged(self):
        self.kill(hashes, "record_first", "ingest", self.put("_inbox/a.txt", "a"),
                  self.put("_inbox/b.txt", "b"), "--party", "Skylark", "--subject", "A")
        path = self.root / "30_exchange/received/Skylark/b.txt"
        for damage, said in ((lambda: path.write_text("other"), "not as this command"),
                             (path.unlink, "is missing")):
            damage()
            before = self.whole()
            self.assertIn(f"b.txt is {said}".replace("is is", "is"),
                          self.cw("abandon", expect=REFUSED))
            self.assertEqual(before, self.whole())

    def test_no_original_is_moved_while_its_filed_copy_is_not_there(self):
        args = ["ingest", "_inbox/a.txt", "--party", "Skylark", "--subject", "A"]
        filed = self.root / "30_exchange/received/Skylark/a.txt"
        self.put("_inbox/a.txt", "only copy")
        self.kill(log, "render", *args)
        for damage in (filed.unlink, lambda: filed.write_text("other")):
            damage()
            before = self.whole()
            for again in (["resume"], args):
                self.assertIn(filed.name + " is ", self.cw(*again, expect=REFUSED))
            self.cw("abandon", expect=REFUSED)
            self.assertEqual(before, self.whole())
        # Lost for good: the user rules on it, and the original stays.
        filed.unlink()
        hashes.record_ruling(self.root, "30_exchange/received/Skylark/a.txt", "user: lost")
        self.assertIn("Left in place", self.cw("resume"))
        self.assertTrue((self.root / "_inbox/a.txt").exists())
        self.assertFalse((self.root / names.PENDING).exists())

    def test_a_repeat_whose_first_filing_is_gone_keeps_its_original(self):
        args = ["--party", "Skylark", "--subject", "A"]
        self.cw("ingest", self.put("_inbox/a.txt", "a"), *args)
        self.kill(log, "render", "ingest", self.put("_inbox/a.txt", "a"), *args)
        (self.root / "30_exchange/received/Skylark/a.txt").unlink()
        self.cw("resume", expect=REFUSED)
        self.assertTrue((self.root / "_inbox/a.txt").exists())

    def test_material_without_a_row_can_be_given_up_until_it_has_its_hashes(self):
        files = [self.put(f"_inbox/{n}.txt", n) for n in "ab"]
        filed = [self.root / f"20_basis/{n}.txt" for n in "ab"]
        start = self.root.parent / "start"
        shutil.copytree(self.root, start)
        self.kill(hashes, "record_first", "ingest", *files, "--basis")
        self.cw("abandon")
        self.assertEqual([p.exists() for p in filed], [False, False])
        self.assertTrue(all((self.root / f).exists() for f in files))
        # With its hashes it is filed: before and after the inbox is cleared, one
        # copy that goes missing does not take the good one away.
        for name, waiting in (("clear_inbox", True), ("refresh", False)):
            with self.subTest(at=name):
                shutil.rmtree(self.root)
                shutil.copytree(start, self.root)
                self.kill(cowork, name, "ingest", *files, "--basis")
                self.assertEqual([(self.root / f).exists() for f in files], [waiting] * 2)
                self.cw("abandon", expect=REFUSED)
                filed[0].unlink()
                before = self.whole()
                self.assertIn("20_basis/a.txt is missing", self.cw("resume", expect=REFUSED))
                self.assertIn("20_basis/a.txt has its first hash",
                              self.cw("abandon", expect=REFUSED))
                self.assertEqual(before, self.whole())
                filed[0].write_text("a")
                self.cw("resume")
                self.assertFalse(any((self.root / f).exists() for f in files))
                self.assertEqual(self.scan()[0], 0)

    def test_a_filing_with_a_repeat_needs_the_history_of_the_first(self):
        args = ["--party", "Skylark", "--subject", "A"]
        self.cw("ingest", self.put("_inbox/a.txt", "a"), *args)
        self.kill(log, "render", "ingest", self.put("_inbox/a.txt", "a"),
                  self.put("_inbox/b.txt", "b"), *args)
        path = self.root / names.HASHES
        whole = path.read_bytes()
        path.write_bytes(b"".join(line for line in whole.splitlines(True)
                                  if b"Skylark/a.txt" not in line))
        self.assertIn("30_exchange/received/Skylark/a.txt", self.cw("resume", expect=REFUSED))
        self.assertTrue((self.root / "_inbox/a.txt").exists())
        self.assertTrue((self.root / names.PENDING).exists())
        path.write_bytes(whole)
        self.cw("resume")
        self.assertFalse((self.root / "_inbox/a.txt").exists())
        self.assertEqual(self.scan()[0], 0)

    def test_a_project_that_was_moved_is_finished_where_it_is(self):
        self.kill(log, "render", "ingest", self.put("_inbox/a.txt", "a"), "--party",
                  "Skylark", "--subject", "A")
        moved = self.root.parent / "elsewhere"
        self.root.rename(moved)
        self.root = moved
        self.cw("resume")
        self.assertFalse((self.root / "_inbox/a.txt").exists())
        self.assertEqual(self.scan()[0], 0)

    def test_an_earlier_issue_that_arrives_stops_a_pending_past_issue(self):
        self.kill(log, "append", "ingest", self.put("_inbox/p.txt", "p"), "--party",
                  "Skylark", "--subject", "P", "--doc", "p", "--backfilled",
                  "--already-sent", "2026-03-01")
        log.append(self.root, log.load(self.root), log.prepare(
            self.root, "issue", doc="p", subject="P", party="Skylark", date="2026-01-01",
            files=[self.put("30_exchange/issued/Skylark/2026-01-01/p.txt")]))
        self.assertIn("logged meanwhile", self.cw("resume", expect=REFUSED))

    def test_missing_first_hashes_are_written_before_the_inbox_is_cleared(self):
        real = hashes._append

        def one_line(root, new):
            real(root, new[:1])
            raise Killed
        for extra in (["--basis"], ["--party", "Skylark", "--subject", "A"]):
            files = [self.put(f"_inbox/{n}.txt", n + extra[0]) for n in "ab"]
            with patch.object(hashes, "_append", one_line), self.assertRaises(Killed):
                self.run_tool(cowork, "ingest", *files, *extra)
            self.cw("resume")
            self.assertEqual(self.scan()[0], 0)
        # After the row too: a sync brought the log but not all of the hashes.
        self.kill(log, "render", "ingest", self.put("_inbox/c.txt", "c"), "--party",
                  "Skylark", "--subject", "C")
        path = self.root / names.HASHES
        path.write_bytes(b"".join(path.read_bytes().splitlines(True)[:-1]))
        self.cw("resume")
        self.assertEqual(self.scan()[0], 0)

    def test_abandon_leaves_what_another_row_lists(self):
        for field in ("files", "also"):
            with self.subTest(field=field):
                if field == "files":
                    self.pending_issue(hashes, "record_first")
                else:
                    self.kill(hashes, "record_first", "ingest",
                              self.put("_inbox/m.txt", "m"), "--party", "Skylark",
                              "--subject", "M")
                plan = cowork.read_pending(self.root)
                record = plan["files"][0]
                row = {**plan["row"], "id": "theirs-" + field, "doc": "other"}
                if field == "also":
                    row.update(files=[], also=[{"path": record["path"], "as": "m.txt",
                                                "sha256": record["sha256"]}])
                log.append(self.root, log.load(self.root), row)
                before = self.whole()
                self.assertIn("theirs-" + field, self.cw("abandon", expect=REFUSED))
                self.assertEqual(before, self.whole())
                self.assertEqual(log.check(self.root), [] if field == "files" else [
                    f"theirs-also: not as recorded, filed before: {record['path']}",
                    f"UNLOGGED {record['path']}"])
                (self.root / names.PENDING).unlink()

    def test_a_file_placed_by_hand_is_a_first_arrival_after_an_abandon(self):
        rel = self.put("30_exchange/received/Skylark/loose.txt")
        args = ["ingest", rel, "--party", "Skylark", "--subject", "Loose"]
        self.kill(hashes, "record_first", *args)
        self.cw("abandon")
        self.assertTrue((self.root / rel).exists())
        # Also if it has a first hash by now, and the user ended the work by hand.
        self.kill(log, "append", *args)
        (self.root / names.PENDING).rename(self.root / "90_temp/PENDING.json")
        self.assertIn("UNLOGGED", "".join(log.check(self.root)))
        self.cw(*args)
        row, = self.views()
        self.assertEqual((row["files"], row.get("also")), ([rel], None))
        self.assertEqual((self.scan()[0], log.check(self.root)), (0, []))

    def test_the_same_file_filed_meanwhile_is_not_filed_twice(self):
        args = ["--party", "Skylark", "--subject", "A"]
        self.kill(cowork, "place", "ingest", self.put("_inbox/a.txt", "same"), *args)
        theirs = self.put("30_exchange/received/Skylark/b.txt", "same")
        hashes.record_first(self.root, {theirs: cowork.sha(b"same")}, "ingest 0123")
        log.append(self.root, log.load(self.root), log.prepare(
            self.root, "receipt", doc="B", subject="B", party="Skylark", files=[theirs]))
        self.assertIn("filed meanwhile", self.cw("resume", expect=REFUSED))
        self.cw("abandon")
        self.cw("ingest", "_inbox/a.txt", *args)
        self.assertEqual(self.views()[-1]["also"][0]["path"], theirs)

    def test_a_later_revision_that_arrives_stops_a_pending_freeze(self):
        rel = self.draft(text="1")
        self.kill(cowork, "place", "freeze", "pump")
        self.put("40_revisions/pump/R02/pump.md", "theirs")
        self.assertIn("has gained R02", self.cw("resume", expect=REFUSED))
        self.assertTrue((self.root / rel).exists())

    def test_a_draft_edited_after_the_stop_does_not_change_the_revision(self):
        rel = self.draft(text="as frozen")
        with patch.object(cowork, "place", side_effect=Killed), self.assertRaises(Killed):
            self.run_tool(cowork, "freeze", "pump")
        self.put(rel, "edited since")
        self.cw("resume")
        self.assertEqual(self.frozen()["40_revisions/pump/R01/pump.md"], b"as frozen")


# --------------------------------------------------------------------------
# what the leak check can read
# --------------------------------------------------------------------------

def pdf(text):
    """A one-page PDF with a text layer."""
    stream = b"BT /F1 12 Tf 72 720 Td (" + text.encode() + b") Tj ET"
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
               b"/Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    at = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(
        b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % at


class Leaks(unittest.TestCase):

    def package(self, parts):
        return package(parts)

    def found(self, name, data, *terms):
        return [t for t, _ in leaks.find(terms or ("Wren Ltd",), leaks.inspect(name, data))]

    def test_every_part_of_an_office_file(self):
        p = f'<x xmlns:w="{W}"><w:p><w:r><w:t>Wr</w:t></w:r><w:r><w:t>en Ltd</w:t></w:r></w:p></x>'
        for part in ("word/document.xml", "word/header2.xml", "word/footer3.xml",
                     "word/comments.xml", "word/footnotes.xml", "word/glossary/document.xml"):
            self.assertEqual(self.found("a.docx", self.package({part: p})), ["Wren Ltd"], part)
        for part, xml in {
                "word/document.xml": f'<x xmlns:w="{W}"><w:p><w:del><w:r><w:delText>Wren Ltd'
                                     "</w:delText></w:r></w:del></w:p></x>",
                "docProps/app.xml": "<Properties><Company>Wren Ltd</Company></Properties>",
                "docProps/core.xml": "<c><creator>Wren Ltd</creator></c>",
                "word/_rels/document.xml.rels": '<R><Relationship Target="http://wren ltd/"/></R>',
                "word/drawing.xml": '<d><docPr descr="Logo of Wren Ltd"/></d>'}.items():
            self.assertEqual(self.found("a.docx", self.package({part: xml})), ["Wren Ltd"], part)
        sheet = {"xl/sharedStrings.xml": "<sst><si><r><t>Wren</t></r><r><t> Ltd</t></r></si></sst>",
                 "xl/workbook.xml": '<w><sheets><sheet name="W-77" state="hidden"/></sheets></w>',
                 "xl/worksheets/sheet1.xml": '<s><c t="s"><v>4711</v></c><c><v>815</v></c></s>'}
        self.assertEqual(self.found("a.xlsx", self.package(sheet), "Wren Ltd", "W-77", "4711",
                                    "815"), ["Wren Ltd", "W-77", "815"])

    def test_places_that_only_office_shows(self):
        w = f'xmlns:w="{W}"'
        for part, xml in {
                "word/numbering.xml": f'<x {w}><w:lvl><w:lvlText w:val="Wren Ltd %1"/></w:lvl></x>',
                "word/document.xml": f'<x {w}><w:sdtPr><w:alias w:val="Wren Ltd"/></w:sdtPr></x>',
                "word/styles.xml": f'<x {w}><w:style><w:name w:val="Wren Ltd body"/></w:style></x>',
                "word/settings.xml": f'<x {w}><w:docVar w:name="a" w:val="Wren Ltd"/></x>',
                "word/header1.xml": f'<x {w}><w:fldSimple w:instr="DOCPROPERTY Wren Ltd"/></x>',
                "word/webSettings.xml": f'<x {w}><w:div w:anything="Wren Ltd"/></x>',
                "word/theme/theme1.xml": '<a><clrScheme name="Wren Ltd"/></a>',
                "word/footer1.xml": "<a><!-- Wren Ltd --></a>",
                "customXml/item1.xml": '<a xmlns="http://wren ltd/x"/>',
                "word/media/Wren Ltd.png": "x"}.items():
            self.assertEqual(self.found("a.docx", self.package({part: xml})), ["Wren Ltd"], part)
        numeric = f'<x {w}><w:docVar w:name="a" w:val="4711"/><w:sz w:val="815"/></x>'
        self.assertEqual(self.found("a.docx", self.package({"word/settings.xml": numeric}),
                                    "4711"), ["4711"])
        self.assertIn("1 picture(s) or other", leaks.inspect("a.xlsx", self.package(
            {"xl/printerSettings/printerSettings1.bin": "x"})).unread[0])

    def test_what_the_format_itself_says_is_not_a_find(self):
        rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        data = self.package({
            "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/'
            '2006/content-types"><Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.wordprocessingml.main+xml"/></Types>',
            "_rels/.rels": f'<R><Relationship Type="{rel}/officeDocument" '
                           'Target="word/document.xml"/></R>',
            "word/theme/theme1.xml": '<a><theme name="Office Theme"/></a>',
            "word/document.xml": f'<x xmlns:w="{W}"><w:p><w:t>Text</w:t></w:p></x>'})
        terms = "2006", "Office", "Word"
        self.assertEqual(self.found("a.docx", data, *terms), [])
        real = self.package({"word/document.xml": f'<x xmlns:w="{W}"><w:p><w:t>Word from the '
                                                  "Office, 2006</w:t></w:p></x>"})
        self.assertEqual(self.found("a.docx", real, *terms), list(terms))
        for target in ("https://wren.org/?from=schemas.microsoft.com", "file:///W/wren.docx"):
            link = self.package({"word/_rels/d.rels": f'<R><Relationship Target="{target}"/></R>'})
            self.assertEqual(self.found("a.docx", link, "wren"), ["wren"], target)

    def test_a_remark_or_indentation_does_not_split_a_word(self):
        for between in ("<!-- Heron -->", "\n    ", "\n  <!-- Heron -->\n  "):
            xml = (f'<x xmlns:w="{W}"><w:p><w:r><w:t>Wr</w:t></w:r>{between}<w:r><w:t>en Ltd'
                   "</w:t></w:r></w:p></x>")
            data = self.package({"word/document.xml": xml})
            self.assertEqual(self.found("a.docx", data), ["Wren Ltd"], between)
            self.assertEqual(self.found("a.docx", data, "Heron"),
                             ["Heron"] * ("Heron" in between))
        self.assertTrue(self.found("a.docx", self.package(
            {"docProps/app.xml": "<P><Company>Wr<!-- x -->en Ltd</Company></P>"})))

    def test_open_document_and_file_names_in_archives(self):
        t = 'xmlns:t="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
        for tag in ("p", "h"):
            odt = self.package({"mimetype": "application/vnd.oasis.opendocument.text",
                                "content.xml": f"<a {t}><t:{tag}><t:span>Wr</t:span>"
                                               f"<t:span>en Ltd</t:span></t:{tag}></a>"})
            self.assertEqual(self.found("a.odt", odt), ["Wren Ltd"], tag)
            self.assertEqual(self.found("renamed.zip", odt), ["Wren Ltd"], tag)
        self.assertIn("1 picture(s)", leaks.inspect("a.odp", self.package(
            {"Pictures/1.png": "x"})).unread[0])
        self.assertEqual(self.found("a.zip", self.package({"Wren Ltd/plan.txt": "x"})),
                         ["Wren Ltd"])

    def test_spelling_spacing_names_and_packed_files(self):
        self.assertTrue(self.found("a.md", "WREN\u00a0\n Ltd".encode()))
        self.assertTrue(self.found("a.txt", "Wren Ltd".encode("utf-16")))
        self.assertTrue(self.found("Wren_Ltd.md", b"", "wren"))
        self.assertTrue(self.found("a.md", "Cafe\u0301".encode(), "CAFÉ"))
        self.assertTrue(self.found("a.zip", self.package({"b.txt": "Wren Ltd"})))
        self.assertFalse(self.found("a.md", b"Wrens are limited"))

    def test_what_cannot_be_read_is_named(self):
        for name, data in (("plan.dwg", b"AC1032"), ("a.docx", b"broken"),
                           ("a.docx", self.package({"word/media/i.png": "x"}))):
            self.assertTrue(leaks.inspect(name, data).unread, name)
        self.assertEqual(leaks.inspect("a.md", b"text").unread, [])
        with patch.object(leaks.extract_text, "load_pypdf", return_value=None):
            self.assertIn("whole PDF", leaks.inspect("a.pdf", pdf("x")).unread[0])

    @unittest.skipUnless(m["extract_text"].load_pypdf(), "pypdf is not installed")
    def test_pdf_text(self):
        long = "This page has enough words on it to count as a page with a text layer. "
        self.assertTrue(self.found("a.pdf", pdf(long + "Wren Ltd")))
        self.assertEqual(leaks.inspect("a.pdf", pdf(long)).unread, [])
        self.assertIn("may be scans", leaks.inspect("a.pdf", pdf("")).unread[0])
        marked = pdf(long).replace(b"/Type /Catalog", b"/Type /Catalog /Outlines "
                                   b"<< /First << /Title (Wren Ltd) >> >>")
        self.assertTrue(self.found("a.pdf", marked))


# --------------------------------------------------------------------------
# worklog and templates
# --------------------------------------------------------------------------

class Worklog(Case):

    def wl(self, *args, expect=0):
        code, out = self.run_tool(worklog, *args)
        self.assertEqual(code, expect, out)
        return out

    def test_entries_are_added_and_found_with_their_corrections(self):
        path = self.root / worklog.WORKLOG
        before = path.read_bytes()
        self.wl("add", "Skylark's price accepted", "--body", "By the user.\n\n- 1200")
        self.wl("add", "Heron asked for a crane")
        self.wl("add", "Offer withdrawn", "--corrects", "price accepted")
        self.wl("add", "Withdrawal cancelled", "--corrects", "offer withdrawn")
        self.assertTrue(path.read_bytes().startswith(before))
        out = self.wl("show", "1200")
        self.assertIn("corrected by a later entry", out)
        self.assertLess(out.index("price accepted"), out.index("Offer withdrawn"))
        self.assertIn("Withdrawal cancelled", out)
        self.assertNotIn("Heron", out)
        self.assertEqual(self.wl("headings", "heron").count("\n"), 1)
        self.assertEqual(self.wl("headings").count("\n"), 5)
        self.assertIn("No entry", self.wl("show", "nowhere"))

    def test_a_heading_must_say_something(self):
        for heading in ("", "Update", "Session notes", "Progress 3"):
            self.wl("add", heading, expect=2)
        self.wl("add", "Pier length fixed at 40 m")
        self.wl("add", "Pier length fixed at 40 m", expect=2)
        self.wl("add", "Another decision", "--body", "## 2026-01-01 — Forged", expect=2)
        self.wl("add", "Another decision", "--corrects", "no such entry", expect=2)

    def test_state_is_rewritten_only_over_what_was_read(self):
        seen = self.wl("state").split()[1]
        new = self.put("90_temp/s.md", "# STATE\n\nNow this.\n")
        self.wl("state", "--write", new, expect=2)
        self.wl("state", "--write", new, "--over", "0" * 16, expect=2)
        self.wl("state", "--write", new, "--over", seen)
        self.assertIn("Now this.", (self.root / worklog.STATE).read_text())
        def late(rel_or_text):  # the other machine writes while input is awaited
            (self.root / worklog.STATE).write_text("theirs")
            return "mine"
        version = self.wl("state").split()[1]
        with patch.object(sys, "stdin") as stdin:
            stdin.read = lambda: late("")
            self.wl("state", "--write", "-", "--over", version, expect=2)
        self.assertEqual((self.root / worklog.STATE).read_text(), "theirs")
        big = self.put("90_temp/big.md", "x" * 5000)
        self.wl("state", "--write", big, "--over", self.wl("state").split()[1], expect=2)

    def test_nothing_is_written_without_the_startup_files(self):
        (self.root / "AGENTS.md").unlink()
        before = (self.root / worklog.WORKLOG).read_bytes()
        self.wl("add", "A decision", expect=2)
        self.assertEqual(before, (self.root / worklog.WORKLOG).read_bytes())


class Templates(Case):

    def test_a_new_control_file_holds_what_the_commands_read(self):
        self.cw("start", "pump", "--title", "Pump report")
        text = (self.root / "00_AI_context/documents/pump.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Pump report — `pump`\n"))
        self.assertNotIn("<slug>", text)
        control = m["_control"]
        self.assertEqual(control.context_files(self.root, "pump"), [])
        self.assertEqual(control.protected(self.root, "pump"), [])
        self.assertEqual(control.internal_only(self.root), [])
        self.assertEqual(control.open_requirements(self.root, "pump"), [])
        for heading in ("Brief", "Requirements", "Outline", "Feedback", "Revision state"):
            self.assertIn(f"\n## {heading}\n", text)

    def test_the_shapes_the_templates_describe_are_the_accepted_ones(self):
        control = m["_control"]
        for rel, heading, read in (
                ("PROJECT.md", control.INTERNAL, control.internal_only),
                ("datasets/_TEMPLATE.md", control.TERMS,
                 lambda root: control.terms(root, "00_AI_context/datasets/_TEMPLATE.md")),
                ("documents/_TEMPLATE.md", control.USED,
                 lambda root: control.used(root, "00_AI_context/documents/_TEMPLATE.md"))):
            path = self.root / "00_AI_context" / rel
            text = path.read_text(encoding="utf-8")
            part = text[text.index("\n" + heading + "\n"):]
            shown = next(x for x in part.splitlines() if x.startswith("> - "))
            path.write_text(text.replace("\n- none\n", "\n").replace(
                shown, shown + "\n" + shown[2:]), encoding="utf-8")
            self.assertEqual(len(read(self.root)), 1, rel)

    def test_the_dataset_template_without_terms_is_not_taken_as_none(self):
        shutil.copy(self.root / "00_AI_context/datasets/_TEMPLATE.md",
                    self.root / "00_AI_context/datasets/a.md")
        with self.assertRaises(m["_control"].ControlError):
            m["_control"].terms(self.root, "00_AI_context/datasets/a.md")

    def test_the_case_template_names_every_outcome(self):
        text = (self.root / "00_AI_context/cases/_TEMPLATE.md").read_text(encoding="utf-8")
        for word in ("won", "lost", "no answer", "withdrawn", "Client", "Subject"):
            self.assertIn(word, text)

    def test_the_startup_text_names_real_commands(self):
        text = (self.root / "CLAUDE.md").read_text(encoding="utf-8")
        for command in ("ingest", "start", "show", "save", "freeze", "issue", "not-sent",
                        "resume"):
            self.assertIn(command, text)
            with self.assertRaises(SystemExit) as stopped, \
                    contextlib.redirect_stdout(io.StringIO()):
                cowork.main([command, "--help"])
            self.assertEqual(stopped.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
