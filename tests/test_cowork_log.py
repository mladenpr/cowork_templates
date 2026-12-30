"""The two append-only logs, exercised on throwaway projects only."""
import importlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'templates' / 'cowork' / '80_tools'
with patch.dict(sys.modules), patch.object(sys, 'path', [str(TOOLS), *sys.path]), \
        patch.object(sys, 'dont_write_bytecode', True):
    for name in ('_layout', '_names', 'hashes', 'update_index', 'log'):
        sys.modules.pop(name, None)
    log = importlib.import_module('log')
    layout = log.layout


class LogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        subprocess.run([sys.executable, ROOT / 'bin' / 'new_project.py', temp.name,
                        '--template', 'cowork', '--company', 'Finch', '--short-name', 'Pier',
                        '--client', 'Skylark'], check=True, capture_output=True)
        self.root = Path(temp.name).resolve() / 'Cowork-Finch-Pier'
        self.exchange = self.root / layout.EXCHANGE / 'LOG.jsonl'
        self.revisions = self.root / layout.REVISIONS / 'LOG.jsonl'

    def cli(self, *args):
        return subprocess.run([sys.executable, self.root / layout.TOOLS / 'log.py', *args],
                              capture_output=True, text=True, encoding='utf-8')

    def file(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('payload', encoding='utf-8')
        log.hashes.record_first(self.root, {name: log.hashes.sha256(path)}, 'test filing')
        return name

    def add(self, kind='receipt', **kw):
        defaults = dict(doc='pier', subject='Pier | details', party='Finch', case_id='P1')
        defaults.update(kw)
        if kind not in ('receipt', 'return'):
            defaults.setdefault('date', '2026-06-01')
        if 'files' not in defaults:
            folder = 'received' if kind == 'receipt' else 'issued'
            name = f"{layout.EXCHANGE}/{folder}/{defaults['party']}/{len(log.load(self.root))}.pdf"
            defaults['files'] = [self.file(name)]
        return log.record(self.root, kind, **defaults)

    def issue(self, rev, **kw):
        return self.add('issue', rev=rev, action='open', **kw)

    def test_a_file_that_arrives_again_is_named_checked_and_shown(self):
        first = self.add()
        path, = first['files']
        digest = log.hashes.sha256(self.root / path)
        also = [{'path': path, 'sha256': digest, 'as': 'Again.pdf'}]
        row = self.add(files=[], also=also)
        self.assertEqual(self.query('--id', row['id'])[0]['also'], also)
        self.assertEqual(log.check(self.root), [])
        out = self.cli('query', '--id', row['id'], '--paths').stdout
        view = (self.exchange.parent / 'LOG.md').read_text(encoding='utf-8')
        log.change(self.root, row['id'], note='Delivery confirmed')
        for text in (out, view.splitlines()[-1],
                     (self.exchange.parent / 'LOG.md').read_text(encoding='utf-8').splitlines()[-1]):
            self.assertIn(path, text)
            self.assertIn('Again.pdf', text)
        for _ in range(3):
            self.add(files=[], also=also)
        with patch.object(log.hashes, 'sha256', wraps=log.hashes.sha256) as read:
            self.assertEqual(log.check(self.root), [])
        self.assertLessEqual(read.call_count, 1)  # once per file, not per row
        # Ruled on twice: the receipt of the version in between stays as recorded.
        again = []
        for text in ('second', 'third'):
            (self.root / path).write_text(text, encoding='utf-8')
            log.hashes.record_ruling(self.root, path, 'user: as it is now')
            again.append({**also[0], 'sha256': log.hashes.sha256(self.root / path)})
            self.add(files=[], also=again[-1:])
        self.assertEqual(log.check(self.root), [])
        never = self.add(files=[], also=[{**also[0], 'sha256': '0' * 64}])
        self.assertEqual(log.check(self.root), [
            f"{never['id']}: not as recorded, filed before: {path}"])
        good = also[0]
        for bad in ('x', [good, 'x'], [{**good, 'more': 'x'}], [{**good, 'as': ''}],
                    [{**good, 'sha256': 'x'}], [{**good, 'path': '30_exchange/received/Heron/a'}],
                    [{**good, 'path': '30_exchange/issued/Finch/a'}],
                    [{**good, 'path': '10_contract/Heron/a'}],
                    [{**good, 'path': '30_exchange/received/Finch/../a'}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                log.validate_receipt({**row, 'also': bad})
        log.validate_receipt({**row, 'also': [{**good, 'path': '10_contract/Finch/a'}]})
        with self.assertRaises(ValueError):
            log.validate_receipt({k: v for k, v in row.items() if k != 'also'})
        with self.assertRaises(ValueError):
            self.issue('A', also=also)
        (self.root / path).write_text('changed', encoding='utf-8')
        self.assertIn('not as recorded, filed before', '\n'.join(log.check(self.root)))
        (self.root / path).unlink()
        self.assertIn('missing, filed before', '\n'.join(log.check(self.root)))

    def query(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(log.main(['--root', str(self.root), 'query', '--json', *args]), 0)
        return json.loads(out.getvalue())

    def test_append_only_edits_dates_and_generated_view(self):
        r = self.add(document_date='2026-05-23', backfilled=True, type='quotation', action='open')
        original = self.exchange.read_bytes()
        log.change(self.root, r['id'], status='withdrawn')
        self.assertEqual(self.query('--action', 'open')[0]['status'], 'withdrawn')
        log.change(self.root, r['id'], action='closed')
        self.assertTrue(self.exchange.read_bytes().startswith(original))
        rows = log.load(self.root)
        self.assertEqual([e.get('target') for e in rows[1:]], [r['id']] * 2)
        self.assertEqual(rows[0], r)
        v, = self.query('--type', 'quotation')
        self.assertEqual((v['received_date'], v['date'], v['document_date']), ('', '', '2026-05-23'))
        self.assertTrue(v['backfilled'])
        self.assertEqual((v['status'], v['action']), ('withdrawn', 'closed'))
        self.assertIn('Pier \\| details', self.exchange.with_suffix('.md').read_text(encoding='utf-8'))
        self.assertFalse(self.revisions.parent.exists())

    def test_queries_two_threads_and_shared_party(self):
        a = self.add(thread='budget', received_date='2026-03-01', due='2001-02-01', action='open')
        b = self.add(thread='scope', received_date='2026-04-01', action='open')
        self.add(thread='budget', case_id='P2')
        self.add(party='Wren')
        self.assertEqual(len(self.query('--party', 'finch')), 3)
        self.assertEqual(self.query('--party', 'Finch', '--case', 'P1'), [a, b])
        self.assertEqual(self.query('--overdue'), [a])
        self.assertEqual(self.query('--thread', 'scope'), [b])
        self.assertEqual(self.query('--since', '2026-04-01'), [b])
        self.assertEqual(self.query('--action', 'open'), [a, b])

    def test_correct_middle_then_latest_per_series(self):
        a, b, c = [self.issue(rev) for rev in 'ABC']
        self.assertEqual([b['supersedes'], c['supersedes']], [a['id'], b['id']])
        others = [self.issue('X', **kw) for kw in (dict(case_id='P2'), dict(party='Wren'), dict(doc='beam'))]
        original = self.exchange.read_bytes()
        for target, current in [(b, c), (c, a)]:
            log.not_sent(self.root, target['id'], 'User at meeting')
            expected = {r['id'] for r in [current] + others}
            for args in [('--action', 'open'), ('--status', 'current')]:
                self.assertEqual({r['id'] for r in self.query(*args)}, expected)
            self.assertEqual(self.query('--id', target['id'])[0]['status'], 'not sent')
        self.assertTrue(self.exchange.read_bytes().startswith(original))
        self.assertEqual(log.check(self.root), [])
        self.assertEqual(self.issue('D')['supersedes'], a['id'])

    def test_answer_and_first_issue_corrected_twice(self):
        incoming = self.add(action='open')
        first = self.issue('A', answers=incoming['id'])
        self.assertEqual(self.query('--dir', 'in')[0]['action'], 'answered by #' + first['id'])
        correction = log.not_sent(self.root, first['id'], 'Current user instruction')
        self.assertEqual(correction['target'], first['id'])
        self.assertEqual(log.not_sent(self.root, first['id'], 'Again'), correction)
        self.assertEqual(len(log.load(self.root)), 3)
        self.assertEqual(self.query('--action', 'open'), [incoming])
        self.assertEqual(self.query('--dir', 'out', '--status', 'current'), [])
        with self.assertRaises(ValueError):
            log.not_sent(self.root, incoming['id'], 'Wrong row')

    def test_review_before_freeze_and_after_issue(self):
        folder = layout.REVISIONS + '/pier/'
        review = self.add('review', files=[self.file(folder + 'reviews/2026-06-01/v1.pdf')])
        self.assertEqual(review['rev'], '')
        self.assertFalse(self.exchange.read_bytes().strip())
        self.assertFalse((self.root / folder / 'R01').exists())
        self.assertNotIn('issued', self.revisions.with_suffix('.md').read_text(encoding='utf-8'))
        files = [self.file(folder + 'R01/' + n) for n in ('plan.pdf', 'plan.docx')]
        self.add('freeze', files=files, rev='R01', party='')
        self.add('return', files=[self.file(folder + 'R01/returns/comments.pdf')], rev='R01')
        issue = self.issue('R01')
        self.add('review', files=[self.file(folder + 'reviews/2026-06-01/v2.pdf')])
        self.assertEqual(self.query('--status', 'current'), [issue])
        self.assertEqual(self.query('--kind', 'freeze')[0]['files'], files)
        self.assertEqual(len(self.query('--purpose', 'released for review')), 2)
        self.assertEqual(log.check(self.root), [])
        with self.assertRaises(ValueError):
            log.change(self.root, review['id'], status='current')
        with self.assertRaises(ValueError):
            self.add('review', files=files, supersedes=issue['id'])

    def test_exact_tree_coverage_and_invalid_input(self):
        base = layout.EXCHANGE + '/received/Finch/'
        files = [self.file(base + name) for name in ('a.pdf', 'b.pdf')]
        self.add(files=files)
        self.assertEqual(log.check(self.root), [])
        sibling = self.file(base + 'a.docx')
        (self.root / files[1]).rename(self.root / base / 'moved.pdf')
        findings = '\n'.join(log.check(self.root))
        self.assertIn('UNLOGGED ' + sibling, findings)
        self.assertIn(files[1], findings)
        original = self.exchange.read_bytes()
        for kwargs in [dict(files=[]), dict(files=[base]), dict(files=[files[0]] * 2),
                       dict(files=['../outside']), dict(files=files), dict(party='Wren', files=files),
                       dict(document_date='2026-02-29'), dict(answers='absent')]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.add(**kwargs)
        self.assertEqual(self.exchange.read_bytes(), original)

    def test_installed_cli_and_real_startup_refusals(self):
        a = self.issue('A')
        done = self.cli('set', a['id'], '--note', 'Confirmed')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.query('--id', a['id'])[0]['note'], 'Confirmed')
        md = self.exchange.with_suffix('.md')
        before = self.exchange.read_bytes(), md.read_bytes()
        claude, agents = self.root / 'CLAUDE.md', self.root / 'AGENTS.md'
        expected = claude.read_bytes()
        files = [self.file(layout.REVISIONS + '/pier/R01/a.pdf')]
        for fault in ('missing', 'changed', 'matching old'):
            with self.subTest(fault=fault):
                if fault == 'missing':
                    agents.unlink()
                elif fault == 'changed':
                    claude.write_bytes(expected + b'edit')
                else:
                    for path in (claude, agents):
                        path.write_bytes(b'Older project rules')
                for call in (lambda: self.add('freeze', rev='R01', files=files),
                             lambda: log.render(self.root),
                             lambda: log.change(self.root, a['id'], action='closed'),
                             lambda: log.not_sent(self.root, a['id'], 'User')):
                    with self.assertRaises(layout.StartupError):
                        call()
                refused = self.cli('set', a['id'], '--action', 'closed')
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn('AGENTS.md' if fault == 'missing' else 'CLAUDE.md', refused.stderr)
                self.assertEqual(before, (self.exchange.read_bytes(), md.read_bytes()))
                self.assertFalse(self.revisions.exists())
                self.assertFalse(self.revisions.with_suffix('.md').exists())
                for path in (claude, agents):
                    path.write_bytes(expected)

    def test_invalid_tail_leaves_log_alone(self):
        self.issue('A')
        before = self.exchange.read_bytes()
        with self.exchange.open('ab') as f:
            f.write(b'{')
        with self.assertRaisesRegex(ValueError, 'LOG.jsonl:2'):
            self.issue('B')
        self.assertEqual(self.exchange.read_bytes(), before + b'{')

    def test_contract_is_logged_basis_is_not(self):
        contract = self.file(layout.CONTRACT + '/signed.pdf')
        basis = self.file(layout.BASIS + '/reference.pdf')
        self.assertEqual(log.check(self.root), ['UNLOGGED ' + contract])
        row = self.add(files=[contract], type='contract')
        self.assertEqual(log.read_rows(self.exchange), [row])
        self.assertEqual(log.check(self.root), [])
        with self.assertRaises(ValueError):
            self.issue('A', files=[contract])
        with self.assertRaises(ValueError):
            self.add(files=[basis])

    def test_two_freezes_not_two_files_or_two_documents(self):
        def freeze(doc, *names):
            files = [self.file(f'{layout.REVISIONS}/{doc}/R03/{name}') for name in names]
            return self.add('freeze', doc=doc, rev='R03', files=files)
        first = freeze('pier', 'a.pdf', 'a.docx')
        freeze('beam', 'b.pdf')
        self.assertEqual(log.check(self.root), [])
        overdue = self.add(action='open', due='2001-02-01')
        log.change(self.root, overdue['id'], note='Follow up')
        # Simulate another machine freezing R03 independently. Its row has
        # already arrived through reconciliation, without a folder conflict.
        second = dict(first, id='other-machine', files=[self.file(f'{layout.REVISIONS}/pier/R03/c.pdf')])
        with self.revisions.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(second) + '\n')
        self.assertEqual(log.update_index.find_stops(self.root), [])
        finding, = [f for f in log.check(self.root) if not f.startswith('OVERDUE')]
        for token in ('COMPETING FREEZE', 'pier/R03', first['id'], second['id']):
            self.assertIn(token, finding)
        self.assertNotEqual(self.cli('check').returncode, 0)
        before = [(self.root / p).read_bytes() for p in layout.LOG_FILES]
        for args in [('set', overdue['id'], '--action', 'closed'), ('render',)]:
            result = self.cli(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('COMPETING FREEZE', result.stderr)
            self.assertEqual(before, [(self.root / p).read_bytes() for p in layout.LOG_FILES])

    def test_freeze_and_return_revision_labels(self):
        for kind in ('freeze', 'return'):
            for rev in ('R00', 'R003', 'R1', 'R01A'):
                subdir = 'returns/' if kind == 'return' else ''
                path = f'{layout.REVISIONS}/pier/{rev}/{subdir}a.pdf'
                with self.subTest(kind=kind, rev=rev), self.assertRaisesRegex(ValueError, 'revision label'):
                    self.add(kind, rev=rev, files=[self.file(path)])
        self.assertFalse(self.revisions.exists())

    def test_conflict_copy_stops_writes(self):
        row = self.add()
        original = self.exchange.read_bytes()
        self.exchange.with_name('LOG-LAPTOP.jsonl').write_bytes(original)
        with self.assertRaisesRegex(ValueError, 'LOG-LAPTOP'):
            log.change(self.root, row['id'], action='open')
        self.assertEqual(self.exchange.read_bytes(), original)

    def test_replay_in_both_orders(self):
        a, b, c = self.add(), self.add(), self.add()
        for x, y in ((b, c), (c, b)):
            replayed = log.replay([a, x], [dict(a), y])
            self.assertEqual(replayed, [a] + sorted([b, c], key=lambda r: r['id']))
            with self.assertRaisesRegex(ValueError, a['id']):
                log.replay([a, x], [dict(a, subject='Changed'), y])

    def test_replay_cli_copies_neither_rewrites_nor_repeats_common_rows(self):
        a, b, c = self.add(), self.add(), self.add()
        paths = [self.root / name for name in ('left.jsonl', 'right.jsonl')]
        originals = []
        for path, tail in zip(paths, (b, c)):
            text = json.dumps(a) + '\n' + json.dumps(tail) + '\n'
            path.write_text(text, encoding='utf-8')
            originals.append(text)
        for x, y in (paths, paths[::-1]):
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(log.main(['replay', str(x), str(y)]), 0)
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(rows, [a] + sorted([b, c], key=lambda r: r['id']))
            self.assertEqual([p.read_text(encoding='utf-8') for p in paths], originals)

    def test_replay_incompatible_edits_need_explicit_decision(self):
        a = self.add()
        x, y = [log.event('set', target=a['id'], changes={'status': value})
                for value in ('current', 'withdrawn')]
        for left, right in ((x, y), (y, x)):
            with self.assertRaisesRegex(ValueError, 'unresolved'):
                log.replay([a, left], [a, right])
            for choice in (x, y):
                resolved = log.replay([a, left], [a, right], later=choice['id'])
                self.assertEqual(log.state(resolved)[a['id']]['status'], choice['changes']['status'])
                self.assertEqual(len(resolved), 3)

    def test_replay_correction_vs_withdrawal_restores_effects_in_both_orders(self):
        request = self.add(action='open')
        prior = self.issue('A')
        issue = self.issue('B', answers=request['id'])
        base = [request, prior, issue]
        correction = log.event('not-sent', target=issue['id'], source='User')
        withdrawal = log.event('set', target=issue['id'], changes={'status': 'withdrawn'})
        for left, right in [(correction, withdrawal), (withdrawal, correction)]:
            x, y = base + [left], base + [right]
            with self.assertRaisesRegex(ValueError, 'unresolved') as err:
                log.replay(x, y)
            for decision in (left, right):
                self.assertIn(decision['id'], str(err.exception))
                resolved = log.replay(x, y, later=decision['id'])
                self.assertEqual(len(resolved), 5)
                self.exchange.write_text(''.join(json.dumps(r) + '\n' for r in resolved), encoding='utf-8')
                current = log.state(log.load(self.root))
                result = current[issue['id']]
                if decision == correction:
                    self.assertEqual(result['status'], 'not sent')
                    self.assertEqual(current[prior['id']]['status'], 'current')
                    self.assertEqual({r['id'] for r in self.query('--action', 'open')},
                                     {request['id'], prior['id']})
                else:
                    self.assertEqual(result['status'], 'withdrawn')
                    self.assertNotIn('correction', result)
                    self.assertEqual(current[prior['id']]['superseded_by'], issue['id'])
                    self.assertEqual(current[request['id']]['action'], 'answered by #' + issue['id'])
                    self.assertEqual([r['id'] for r in self.query('--action', 'open')], [issue['id']])
                    log.not_sent(self.root, issue['id'], 'Fresh instruction')
                    self.assertEqual(self.query('--id', issue['id'])[0]['status'], 'not sent')

    def test_replay_correction_and_derived_issue_succession_need_no_decision(self):
        a = self.issue('A')
        b = self.issue('B')
        correction = log.not_sent(self.root, a['id'], 'User')
        expected = log.state(log.load(self.root))
        for left, right in [(correction, b), (b, correction)]:
            with self.subTest(first=left['kind']):
                views = log.state(log.replay([a, left], [a, right]))
                self.assertEqual(views, expected)
                self.assertEqual(views[a['id']]['status'], 'not sent')
                self.assertEqual(views[b['id']]['status'], 'current')
                self.assertEqual(views[b['id']]['supersedes'], '')

    def test_receipt_supersession_vs_later_status(self):
        a = self.add()
        b = self.add(supersedes=a['id'])
        w = log.change(self.root, a['id'], status='withdrawn')
        self.assertEqual(self.query('--id', a['id'])[0]['status'], 'withdrawn')
        for left, right in [(b, w), (w, b)]:
            with self.assertRaisesRegex(ValueError, 'unresolved'):
                log.replay([a, left], [a, right])
            for choice in (b, w):
                current = log.state(log.replay([a, left], [a, right], later=choice['id']))
                old, new = current[a['id']], current[b['id']]
                if choice == w:
                    self.assertEqual(old['status'], 'withdrawn')
                    self.assertNotIn('superseded_by', old)
                    self.assertEqual(new['supersedes'], '')
                else:
                    self.assertEqual(old['status'], 'superseded by #' + b['id'])
                    self.assertEqual(old['superseded_by'], b['id'])
                    self.assertEqual(new['supersedes'], a['id'])

    def test_folder_identity_for_links_actions_queries_and_replay(self):
        first = dict(party='Café', doc='Jetée', case_id='É1')
        second = dict(party='CAFE\u0301', doc='jete\u0301e', case_id='e\u03011')
        request = self.add(**first, action='open')
        a = self.issue('A', **first)
        b = self.issue('B', **second, answers=request['id'])
        self.assertEqual(b['supersedes'], a['id'])
        self.assertEqual(self.query('--action', 'open'), [b])
        self.assertEqual(self.query('--party', 'café', '--case', 'é1', '--doc', 'JETÉE', '--dir', 'out'),
                         [dict(a, status='superseded by #' + b['id'], superseded_by=b['id'], action=''), b])
        self.assertEqual(log.check(self.root), [])
        log.not_sent(self.root, b['id'], 'User')
        self.assertEqual(self.query('--dir', 'out', '--status', 'current'), [a])
        self.assertEqual(self.query('--dir', 'in', '--action', 'open'), [request])
        with self.assertRaisesRegex(ValueError, 'unresolved'):
            log.replay([a], [dict(b, supersedes='', answers='')])

    def test_notes_independent_of_correction_and_ineffective_edits_refused(self):
        issue = self.issue('A')
        log.change(self.root, issue['id'], note='Original note')
        log.not_sent(self.root, issue['id'], 'User')
        self.assertEqual(self.query()[0]['note'], 'Original note')
        log.change(self.root, issue['id'], note='Updated note')
        self.assertEqual(self.query()[0]['note'], 'Updated note')
        before = self.exchange.read_bytes()
        for edit in [dict(action='open'), dict(status='current'), dict(note='Lost', due='2026-01-02')]:
            with self.assertRaises(ValueError):
                log.change(self.root, issue['id'], **edit)
            self.assertEqual(self.exchange.read_bytes(), before)

    def test_replay_repeats_inside_copies(self):
        a, b = self.add(), self.add()
        for x, y in [([a, a], [a, b]), ([a, b], [a, a])]:
            self.assertEqual(log.replay(x, y), [a, b])
        self.assertEqual(log.replay([a, a], [a, a]), [a])
        with self.assertRaisesRegex(ValueError, a['id']):
            log.replay([a, dict(a, subject='Different')], [b])
        with self.assertRaisesRegex(ValueError, 'different orders'):
            log.replay([a, b], [b, a])

    def test_unterminated_last_row_and_concurrent_change(self):
        a = self.add()
        self.exchange.write_bytes(self.exchange.read_bytes().rstrip())
        snapshot = log.load(self.root)
        b = self.add()
        self.assertEqual(log.load(self.root), [a, b])
        change = log.event('set', target=a['id'], changes={'action': 'open'})
        with self.assertRaisesRegex(ValueError, 'log changed'):
            log.append(self.root, snapshot, change)
        self.assertEqual(log.load(self.root), [a, b])

    def test_same_timestamp_still_unique(self):
        with patch.object(log, 'datetime', wraps=log.datetime) as clock:
            clock.now.return_value = log.datetime.fromisoformat('2026-01-01T00:00:00+00:00')
            a, b = self.add(), self.add()
        self.assertEqual(a['recorded'], b['recorded'])
        self.assertNotEqual(a['id'], b['id'])
