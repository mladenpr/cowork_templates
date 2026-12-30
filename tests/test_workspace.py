"""Only throwaway siblings. No project is consulted outside the temporary tree."""
import errno
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'templates'
SCRIPT = ROOT / 'bin' / 'workspace.py'
with patch.dict(sys.modules), patch.object(sys, 'dont_write_bytecode', True), \
        patch.object(sys, 'path', [str(SCRIPT.parent), str(TEMPLATES / 'cowork/80_tools'), *sys.path]):
    for module in ('workspace', 'log', '_layout', 'hashes', '_names', 'update_index'):
        sys.modules.pop(module, None)
    w = importlib.import_module('workspace')
    log = importlib.import_module('log')


def put(root, name, raw):
    path = root / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode())
    return path


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name).resolve() / 'projects'
        self.parent.mkdir()
        self.home = self.parent.parent / 'home'
        self.home.mkdir()
        home = patch.dict(os.environ, HOME=str(self.home))
        home.start()
        self.addCleanup(home.stop)
        if sys.platform != 'darwin':
            policy = patch.object(w, 'offline_only')
            policy.start()
            self.addCleanup(policy.stop)
        with redirect_stdout(io.StringIO()):
            self.work = w.init(self.parent)
        self.data = self.parent / w.DATA
        self.ws = w.Workspace(self.work)

    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            w.main(['--workspace', str(self.work), *args])
        return output.getvalue()

    def project(self, layout='cowork', name='Harbour', company='Finch'):
        template = 'cowork' if layout == 'cowork' else 'cowork-' + layout
        dest = self.parent if layout == 'cowork' else self.parent / name
        args = [sys.executable, ROOT / 'bin/new_project.py', dest, '--template', template,
                '--client', 'Sandpiper']
        if layout == 'cowork':
            args += ['--company', company, '--short-name', name]
            dest /= f'Cowork-{company}-{name}'
        run = subprocess.run(args, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return dest

    def current(self):
        return w.generation(self.data, self.ws.history()[0])

    def info(self, pid):
        return self.current()[0]['projects'][pid]

    def rows(self, pid):
        return [json.loads(line) for line in self.current()[1][pid + '.jsonl'].split(b'\n') if line]

    def issue(self, root, rev='A', party='Wren', **fields):
        defaults = dict(doc='pier', subject='Pier details', party=party, case_id='P1', rev=rev,
                        date='2026-01-01', action='open', files=[f'30_exchange/issued/{party}/{rev}.pdf'])
        defaults.update(fields)
        row = log.prepare(root, 'issue', **defaults)
        with (root / w.EXCHANGE).open('ab') as stream:
            stream.write(w.encode(row))
        return row

    def test_policy_fail_closed(self):
        # Exercise the real guard even on hosts where other tests mock it.
        for library in (object(), Mock()):
            if isinstance(library, Mock):
                library.setiopolicy_np.return_value = -1
            with patch.object(sys, 'platform', 'darwin'), patch.object(w.ctypes, 'CDLL', return_value=library), \
                    patch.object(w, 'reserved') as touched:
                with self.assertRaisesRegex(ValueError, 'no project read'):
                    REAL_POLICY()
                touched.assert_not_called()
        with patch.object(w, 'offline_only', side_effect=ValueError('policy')), patch.object(w, 'reserved') as check:
            with self.assertRaisesRegex(ValueError, 'policy'):
                self.cli('refresh')
            check.assert_not_called()

    def test_dataless_project_folder_stops_before_file_open(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        library = Mock()
        library.setiopolicy_np.return_value = 0
        check = w.check_stat
        def simulated(info, path):
            if path == root:
                info = Mock(st_flags=w.DATALESS)
            return check(info, path)
        with patch.object(w, 'offline_only', REAL_POLICY), patch.object(sys, 'platform', 'darwin'), \
                patch.object(w.ctypes, 'CDLL', return_value=library), patch.object(w, 'check_stat', side_effect=simulated), \
                patch.object(w, 'read_file', wraps=w.read_file) as opened:
            self.assertIn('not available offline', self.cli('refresh', pid))
            library.setiopolicy_np.assert_called_once_with(3, 0, 1)
            self.assertFalse(any(call.args[0] == root for call in opened.call_args_list))
        self.assertIn('not available offline', self.cli('show', pid))

    def test_reserved_names_and_links(self):
        for name in (w.WORK, w.DATA):
            parent = self.parent / ('test' + name)
            folder = parent / name
            folder.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, name):
                w.init(parent)
            self.assertEqual(list(folder.iterdir()), [])
            folder.rmdir()
            folder.symlink_to(self.work)
            with self.assertRaisesRegex(ValueError, name):
                w.init(parent)
        for folder in ('../away', '..', w.WORK, '/away'):
            with self.assertRaises(ValueError):
                self.ws.register(folder, 'Finch')
        root = self.project()
        stamp = json.loads((root / w.STAMP).read_bytes())
        for field in ['PROJECT_ID', 'PROJECT_FOLDER']:
            bad = json.loads(w.encode(stamp))
            bad['mapping'][field] = '../away'
            put(root, w.STAMP, w.encode(bad))
            with self.assertRaisesRegex(ValueError, 'away'):
                self.ws.register(root.name, 'Finch')
        put(root, w.STAMP, w.encode(stamp))
        path = root / w.EXCHANGE
        path.unlink()
        path.symlink_to(self.work / w.REGISTRY)
        self.assertIn('link refused', self.cli('refresh'))
        (self.parent / 'Outside').symlink_to(ROOT)
        self.assertIn('Outside', self.cli('refresh'))

    def test_layouts_against_creators(self):
        for layout in ('consultant', 'author', 'contractor', 'cowork'):
            root = self.project(layout, layout)
            required, optional = w.LAYOUTS[layout]
            self.assertTrue(all((root / path).is_file() for path in required))
            if layout in ('consultant', 'author'):
                text = (root / w.TABLE).read_text()
                text = text.replace('|  |  |  |  |  |  |  |  |  |',
                                    '| 2026-06-01 | out | Wren | Pier | Plans | A | Letter | x.pdf | current |')
                put(root, w.TABLE, text)
            elif layout == 'contractor':
                run = subprocess.run([sys.executable, root / '05_tools/log.py', 'add', '--date', '2026-01-01',
                                      '--dir', 'in', '--party', 'Wren', '--doc', 'Plans', '--pending',
                                      '--action', 'open'], capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                subprocess.run([sys.executable, root / '05_tools/log.py', 'set', '1', '--action', 'closed'],
                               check=True, capture_output=True)
            pid = self.ws.register(root.name, 'Finch')
            self.ws.refresh(pid)
            self.assertNotIn('error', self.info(pid))
            if layout in ('consultant', 'author'):
                row, = self.rows(pid)
                self.assertEqual((row['kind'], row['action']), ('issue', 'unknown'))
                self.assertRegex(row['citation'], r'02_exchange/LOG.md:\d+')
                (root / w.TABLE).unlink()
                self.ws.refresh(pid)
                self.assertEqual('error' in self.info(pid), layout == 'author')
                if layout == 'consultant':
                    self.assertIn('status unknown', self.info(pid)['coverage'])
            elif layout == 'contractor':
                self.assertEqual(self.rows(pid)[0]['action'], 'closed')

    def test_parity_and_complete_ordered_log(self):
        root = self.project()
        request = log.prepare(root, 'receipt', party='Wren', doc='ask', case_id='P1', subject='Question',
                              files=['30_exchange/received/Wren/request.pdf'], action='open')
        put(root, w.EXCHANGE, w.encode(request))
        a = self.issue(root, answers=request['id'])
        b = self.issue(root, 'B', party='WREN')
        self.issue(root, 'C', party='Kite')
        self.issue(root, 'D', case_id='P2')
        log.change(root, a['id'], due='2026-07-20')
        log.not_sent(root, b['id'], 'User')
        log.change(root, b['id'], note='Kept')
        review = log.prepare(root, 'review', doc='pier', subject='Draft', party='Wren', date='2026-05-01',
                             files=['40_revisions/pier/reviews/2026-05-01/plan.pdf'])
        put(root, w.REVISIONS, w.encode(review))
        for rid in (None, a['id']):
            if rid:
                log.not_sent(root, rid, 'User')
            rows = log.load(root)
            self.assertEqual(w.state(rows), log.state(rows))
            self.ws.refresh()
            pid, = self.ws.projects
            actual = self.rows(pid)
            for row in actual:
                self.assertIn(row['id'], row.pop('citation'))
            self.assertEqual(actual, list(log.state(rows).values()))
        (root / w.REVISIONS).unlink()
        self.ws.refresh()
        self.assertIn('missing required', self.info(pid)['error'])

    def test_only_allowlisted_opens_and_two_metadata_checks(self):
        root = self.project()
        bulk = root / '50_working/library'
        bulk.mkdir(exist_ok=True)
        with (bulk / 'bulk').open('wb') as out:
            out.truncate(20_000_000_000)  # sparse; never allocate 20 GB
        for i in range(49999):
            (bulk / str(i)).touch()
        files, folders, sizes = [], [], []
        original_read, original_list = w.read_file, os.listdir
        def read(base, name, *args):
            if base == root:
                files.append(name)
            raw = original_read(base, name, *args)
            if base == root:
                sizes.append(len(raw))
            return raw
        def listing(arg):
            if isinstance(arg, int):
                folders.append(os.fstat(arg).st_ino)
            else:
                self.assertEqual(arg, self.parent)
            return original_list(arg)
        before = time.monotonic()
        with patch.object(w, 'read_file', side_effect=read), patch.object(os, 'listdir', side_effect=listing), \
                patch.object(os, 'open', wraps=os.open) as opened:
            self.ws.refresh()
        self.assertEqual(set(files), {w.STAMP, w.STATE, w.EXCHANGE, w.REVISIONS})
        self.assertEqual(set(folders), {(root / '30_exchange').stat().st_ino})
        self.assertLess(len(opened.call_args_list), 100)
        self.assertLess(sum(sizes), 100_000)
        print(f'\nWorkspace: 50k files / 20 GB sparse; {time.monotonic()-before:.3f}s; '
              f'{sum(sizes)} project bytes, {len(files)} read attempts, {len(folders)} log lists')
        pid, = self.ws.projects
        with (root / w.EXCHANGE).open('wb') as stream:
            stream.write(b'x' * 30_000_000 + b'\n')
        before = time.monotonic()
        self.ws.refresh()
        self.assertIn('oversize', self.info(pid)['error'])
        self.assertIn('status unknown', self.info(pid)['error'])
        print(f'30 MB single line refused by size in {time.monotonic()-before:.3f}s (0 log bytes)')

    def test_offline_truncated_changing_and_unverified_inputs(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        good = self.info(pid)['read']
        original = (root / w.EXCHANGE).read_bytes()
        for bad in (b'', original[:-2], original + b'{\n', original + b'{}\n',
                    original + b'x' * (w.MAX_LINE + 1) + b'\n'):
            put(root, w.EXCHANGE, bad)
            self.ws.refresh()
            self.assertIn('status unknown', self.info(pid)['error'])
            self.assertEqual(self.info(pid)['read'], good)
        put(root, w.EXCHANGE, original)
        for name in (w.PENDING, '30_exchange/LOG-LAPTOP.jsonl', '30_exchange/Copy of LOG.jsonl'):
            path = put(root, name, '')
            self.ws.refresh()
            self.assertIn('state not verified', self.info(pid)['error'])
            path.unlink()
        for problem in ('offline', 'changed'):
            read = w.read_file
            def flaky(base, name, *args):
                raw = read(base, name, *args)
                if name == w.EXCHANGE:
                    if problem == 'offline':
                        raise OSError(errno.EDEADLK, 'Resource deadlock avoided')
                    put(root, w.EXCHANGE, raw + b'\n')
                return raw
            with patch.object(w, 'read_file', side_effect=flaky):
                self.ws.refresh()
            self.assertIn('not available offline' if problem == 'offline' else 'changing', self.info(pid)['error'])
            self.assertEqual(self.info(pid)['read'], good)
        with patch.object(w, 'metadata', side_effect=PermissionError('denied')):
            self.ws.refresh()
        self.assertIn('state not verified', self.info(pid)['error'])
        with self.assertRaises(OSError) as err:
            w.check_stat(Mock(st_flags=w.DATALESS), root)
        self.assertEqual(err.exception.errno, errno.EDEADLK)

    def test_copy_and_old_name_reuse(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        shutil.copytree(root, self.parent / 'Copy')
        result = '\n'.join(self.ws.refresh())
        self.assertIn('Copy', result)
        self.assertIn(root.name, result)
        self.assertNotIn('read', self.info(pid))
        old = self.project('consultant', 'Old')
        key = self.ws.register('Old', 'Finch')
        self.ws.refresh()
        old.rename(self.parent / 'Renamed')
        self.project('author', 'Old')
        self.ws.refresh()
        self.assertNotIn('read', self.info(key))
        self.ws.register('Renamed', 'Finch', relink=key)
        self.ws.refresh()
        self.assertIn('read', self.info(key))

    def test_checkpoint_shared_prefix_and_interruption(self):
        opening = '# Worklog\n## 2026-01-01 — Repository created\n'
        a = opening + '## 2026-02-02 — Pier\n'
        b = opening + '## 2026-02-02 — Canal\n'
        put(self.parent / 'One', w.HISTORY, a)
        put(self.parent / 'Two', w.HISTORY, b)
        key = self.ws.register('One', 'Finch', 'pre-2.0')
        other = self.ws.register('Two', 'Kite', 'pre-2.0')
        self.ws.refresh()
        original = self.info(key)
        unchanged = self.info(other)
        appended = a + '## 2026-02-03 — Plans\n'
        put(self.parent / 'One', w.HISTORY, appended)
        old = self.ws.history()
        write = w.atomic
        def interrupt(path, raw):
            if path.suffix == '.jsonl':
                raise InterruptedError('stop')
            write(path, raw)
        with patch.object(w, 'atomic', side_effect=interrupt), self.assertRaises(InterruptedError):
            self.ws.refresh(key)
        self.assertEqual(self.ws.history(), old)
        self.assertEqual(self.info(key), original)
        self.assertIn('Pier', self.cli('show', key))
        self.assertNotIn('Plans', self.cli('show', key))
        self.ws.refresh(key)
        self.assertEqual(self.info(other), unchanged)
        self.assertEqual(self.info(key)['checkpoint'], w.fingerprint(appended.encode()))
        put(self.parent / 'One', w.HISTORY, a + '## 2026-02-03 — Other\n')
        self.ws.refresh()
        self.assertIn('Other', self.cli('show', key))
        self.assertIn('not verified', self.cli('show', key))
        self.assertIn('read', self.info(other))

    def test_weak_registration_needs_confirmation(self):
        opening = '# Worklog\n## 2026-01-01 — Repository created\n'
        root = self.parent / 'One'
        put(root, w.HISTORY, opening)
        key = self.ws.register('One', 'Finch', 'pre-2.0')
        self.ws.refresh()
        self.assertNotIn('read', self.info(key))
        replacement = opening + '## 2026-02-02 — Plans\n'
        put(root, w.HISTORY, replacement)
        report = '\n'.join(self.ws.refresh())
        self.assertIn('Plans', report)
        self.assertNotIn('read', self.info(key))
        with self.assertRaises(ValueError):
            self.ws.register('One', 'Kite', relink=key, confirm='old')
        self.ws.register('One', 'Kite', relink=key, confirm=w.sha(replacement.encode()))
        self.ws.refresh()
        self.assertIn('read', self.info(key))
        put(self.parent / 'Two', w.HISTORY, replacement)
        other = self.ws.register('Two', 'Finch', 'pre-2.0')
        self.ws.refresh()
        self.assertNotIn('read', self.info(key))
        self.assertNotIn('read', self.info(other))


    def test_guidance_and_new_fixed_destination(self):
        self.assertEqual({p.name for p in self.work.iterdir()},
                         {'CLAUDE.md', 'AGENTS.md', 'README.md', 'WORKSPACE.json'})
        text = (self.work / 'CLAUDE.md').read_bytes()
        self.assertEqual(text, (self.work / 'AGENTS.md').read_bytes())
        self.assertNotIn(str(SCRIPT).encode(), text)
        self.assertNotIn(str(self.work).encode(), text)
        self.assertIn(b'COWORK_CLONE', text)
        self.assertIn('COWORK_CLONE', (self.work / 'README.md').read_text())
        self.assertLess(len(text), 4096)
        args = ('new', '--company', 'Finch', '--short-name', 'Sand bank', '--client', 'Wren')
        self.cli(*args)
        root = self.parent / 'Cowork-Finch-Sand_bank'
        stamp = json.loads((root / w.STAMP).read_bytes())
        self.assertEqual(stamp['template'], 'cowork')
        pid = stamp['mapping']['PROJECT_ID']
        self.assertIn(pid, self.cli('list'))
        self.cli('refresh', pid)
        self.assertIn('Wren', self.cli('show', pid))
        original = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
        with self.assertRaisesRegex(ValueError, 'registered'):
            self.cli(*args)
        existing = self.parent / 'Cowork-Finch-Old'
        put(existing, 'keep', 'untouched')
        with self.assertRaisesRegex(SystemExit, 'already exists'):
            self.cli('new', '--company', 'Finch', '--short-name', 'Old')
        self.assertEqual(original, {p: p.read_bytes() for p in root.rglob('*') if p.is_file()})
        self.assertEqual([p.name for p in existing.iterdir()], ['keep'])

    def test_query_scope_issued_since_and_no_project_reads(self):
        root = self.project()
        other = self.project(name='Breakwater', company='Gull')
        self.issue(other, subject='Pier private elsewhere')
        first = self.issue(root, party='Wren')
        corrected = self.issue(root, 'B', date='2026-03-02')
        current = self.issue(root, 'C', party='Kite', date='2026-03-03')
        log.not_sent(root, corrected['id'], 'User')
        review = log.prepare(root, 'review', doc='pier', subject='Pier review', party='Kite', date='2026-05-01',
                             files=['40_revisions/pier/reviews/2026-05-01/plan.pdf'])
        put(root, w.REVISIONS, w.encode(review))
        self.ws.refresh()
        pid = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        original = w.open_at
        def restricted(base, name, *args, **kw):
            self.assertIn(base, (self.data, self.work))
            return original(base, name, *args, **kw)
        with patch.object(w, 'open_at', side_effect=restricted), patch.object(os, 'listdir', side_effect=AssertionError):
            self.assertIn(pid, self.cli('list', '--company', 'Finch'))
            self.assertIn('STATE.md', self.cli('show', pid))
            opts = ['search', 'Pier', '--issued', '--company', 'finch', '--case', 'p1']
            result = self.cli(*opts, '--since', '2026-03-01')
            self.assertIn(current['id'], result)
            self.assertIn('current', result)
            self.assertIn(current['files'][0], result)
            for hidden in (first['id'], corrected['id'], review['id'], 'private elsewhere', 'Breakwater'):
                self.assertNotIn(hidden, result)
            earlier = self.cli(*opts, '--party', 'WREN')
            self.assertIn(first['id'], earlier)
            self.assertIn('current', earlier)
            self.assertNotIn(current['id'], earlier)
            self.assertNotIn(corrected['id'], earlier)
            self.assertNotIn(first['id'], self.cli('search', 'Pier', '--received'))

    def test_relink_hides_every_generation_even_if_interrupted(self):
        root = self.project('consultant', 'Basin')
        put(root, w.STATE, 'As of: 2026-01-01\n- Distinctive private text')
        pid = self.ws.register(root.name, 'Finch')
        self.ws.refresh()
        self.assertIn('Distinctive', self.cli('show', pid))
        self.ws.register(root.name, 'Gull', relink=pid)
        with patch.object(w, 'publish', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.ws.refresh()
        def hidden():
            for cmd in [('list',), ('show', pid), ('search', 'Distinctive')]:
                for company in ('Gull', 'Finch'):
                    answer = self.cli(*cmd, '--company', company)
                    self.assertIn('not searched', answer)
                    self.assertNotIn('Distinctive', answer)
                    self.assertNotIn('Basin', answer)
        hidden()
        self.ws.refresh()
        self.assertIn('Distinctive', self.cli('show', pid))
        (self.data / self.ws.history()[0][0] / (pid + '.jsonl')).unlink()
        hidden()
        self.assertIn('fallback', self.cli('list'))

    def test_incomplete_generation_falls_back_or_refuses(self):
        root = self.project()
        first = self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        second = self.issue(root, 'B')
        self.ws.refresh()
        newest, prior = self.ws.history()
        (self.data / newest[0] / (pid + '.jsonl')).unlink()
        for args in [('list',), ('show', pid), ('search', 'Pier')]:
            answer = self.cli(*args)
            self.assertIn('fallback', answer)
            self.assertIn('stale', answer)
            self.assertNotIn(second['id'], answer)
        self.assertIn(first['id'], self.cli('search', 'Pier'))
        put(self.data / prior[0], pid + '.md', 'tampered')
        for args in [('list',), ('show', pid), ('search', 'Pier')]:
            answer = self.cli(*args)
            self.assertIn('Catalog not available', answer)
            self.assertNotIn('matching rows', answer)
            self.assertNotIn('tampered', answer)

    def test_stale_and_never_read_even_on_empty_search(self):
        good = self.project()
        self.issue(good)
        self.ws.refresh()
        pid, = self.ws.projects
        read = self.info(pid)['read']
        never = self.project(name='Jetty')
        for root in (good, never):
            put(root, w.EXCHANGE, '{')
        self.ws.refresh()
        for args in [('list',), ('search', 'absent', '--folders')]:
            answer = self.cli(*args)
            self.assertIn('not searched', answer)
            self.assertIn('stale', answer)
            self.assertIn(read, answer)
            self.assertIn(self.info(pid)['attempt'], answer)
        self.assertIn('Pier details', self.cli('search', 'Pier'))
        self.assertIn('state not verified', self.cli('show', pid))

    def test_output_and_state_caps_with_multibyte_text(self):
        root = self.parent / 'Old'
        put(root, w.HISTORY, ''.join(f'## 2026-02-01 — Píer {n}\n' for n in range(100)))
        self.ws.register('Old', 'Kite', 'pre-2.0')
        self.ws.refresh()
        answer = self.cli('search', 'píer', '--limit', '5', '--bytes', '1024')
        self.assertLessEqual(len(answer.encode()), 1024)
        self.assertLessEqual(len(answer.splitlines()), 5)
        self.assertIn('lines omitted', answer)
        self.assertIn('WORKLOG.md:1', answer)
        self.assertIn('status unknown', answer)
        self.assertIn('100 matching rows', answer)
        quote = w.quote_state(('As of: 2026-01-01\n' + '- ü\n' * 2000).encode())
        self.assertLessEqual(len(quote.encode()), 1500)
        self.assertLessEqual(len(quote.splitlines()), 12)


    def legacy(self, name='Old', subject='Pier'):
        put(self.parent / name, w.HISTORY, f'## 2026-01-01 — {subject}\n')
        return self.ws.register(name, 'Finch', 'pre-2.0')

    def test_pre_metadata_stale_then_restored_without_relink(self):
        pid = self.legacy()
        root = self.parent / 'Old'
        self.ws.refresh()
        for name in (w.PENDING, '00_AI_context/WORKLOG-Mac.md'):
            bad = put(root, name, 'unread')
            self.ws.refresh()
            self.assertIn('state not verified', self.info(pid)['error'])
            bad.unlink()
        away = root.rename(self.parent / 'Away')
        self.ws.refresh()
        self.assertIn('not available', self.info(pid)['error'])
        self.assertIn('stale', self.cli('show', pid))
        away.rename(root)
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))

    def test_layout_rechecked_before_any_worklog_and_duplicates_stop_both(self):
        root = self.project()
        pid = self.legacy()
        self.ws.refresh()
        original = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        old = self.parent / 'Old'
        old.rename(self.parent / 'Away')
        shutil.copytree(root, old)
        read = w.read_file
        def guard(base, name, *args):
            if name == w.HISTORY:
                self.assertNotIn(base, (root, old))
            return read(base, name, *args)
        with patch.object(w, 'read_file', side_effect=guard):
            self.legacy('Third', 'New project')
            with self.assertRaises(ValueError):
                self.ws.register('Old', 'Finch', relink=pid)
            self.ws.refresh(original)
            for key in (original, pid):
                self.assertNotIn('read', self.info(key))
            self.assertIn('duplicate', self.ws.projects[original]['pending'])
        with self.assertRaises(ValueError):
            self.ws.register(root.name, 'Finch', relink=original)

    def test_single_refresh_checks_all_observed_pre_identities(self):
        a = self.legacy('One')
        b = self.legacy('Two', 'Other')
        c = self.legacy('Three', 'Third')
        self.ws.refresh()
        put(self.parent / 'One', w.HISTORY, '## 2026-01-01 — Pier\n## 2026-01-02 — Appended\n')
        self.ws.refresh(a)
        put(self.parent / 'One', w.HISTORY, '## 2026-01-01 — Pier\n## 2026-01-02 — Replacement\n')
        (self.parent / 'Three').rename(self.parent / 'THREE')
        self.ws.refresh(b)
        self.assertIn('Appended', self.cli('show', a))  # unselected; no forward check on hand edits
        self.assertNotIn('read', self.info(c))
        self.assertIn('relink', self.ws.projects[c]['pending'])

    def test_unconfirmed_preview_is_not_catalog_data(self):
        pid = self.legacy(subject='Repository created')
        raw = b'## 2026-03-01 -- Private quotes\n'
        put(self.parent / 'Old', w.HISTORY, raw)
        report = '\n'.join(self.ws.refresh())
        self.assertIn('Private quotes', report)
        self.assertIn(w.sha(raw), report)
        for answer in (self.cli('list'), self.cli('show', pid), self.cli('search', 'Private', '--company', 'Finch', '--folders'),
                       json.dumps(self.current()[0])):
            self.assertNotIn('Private quotes', answer)
            self.assertNotIn(w.sha(raw), answer)

    def test_handwritten_tables_are_dated_pointers_even_after_edits(self):
        root = self.project('author', 'Drawings')
        pid = self.ws.register(root.name, 'Finch')
        seed = (root / w.TABLE).read_text()
        def table(*rows):
            lines = [f'| 2026-01-01 | out | Wren | Pier | Plans | {rev} | Ref | {rev}.pdf | {status} |'
                     for rev, status in rows]
            put(root, w.TABLE, seed.replace('|  |  |  |  |  |  |  |  |  |', '\n'.join(lines)))
            self.ws.refresh()
        a = ('A', 'current')
        table(a)
        table(('A', 'superseded by Rev B'), ('B', 'current'))
        self.assertNotIn('error', self.info(pid))
        for changes in [(a,), (a, ('C', 'current')), (('A', 'superseded by Rev D'), ('Rev B', 'current'))]:
            table(*changes)
            self.assertNotIn('error', self.info(pid))
            for answer in (self.cli('list'), self.cli('show', pid), self.cli('search', 'Plans')):
                self.assertIn('not verified', answer)
                self.assertIn('as read on', answer)
        text = (root / w.TABLE).read_text().replace(' | Ref | ', ' | Changed | ')
        put(root, w.TABLE, text)
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))
        self.assertIn('Changed', self.cli('search', 'Plans'))

    def test_contractor_history_ids_and_links(self):
        root = self.project('contractor', 'Yard')
        pid = self.ws.register(root.name, 'Finch')
        def call(*args):
            subprocess.run([sys.executable, root / '05_tools/log.py', *args], check=True, capture_output=True)
        call('add', '--date', '2026-01-01', '--dir', 'in', '--party', 'Wren', '--doc', 'Plans', '--pending')
        old = (root / w.CONTRACTOR).read_bytes()
        call('set', '1', '--status', 'withdrawn')
        good = (root / w.CONTRACTOR).read_bytes()
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))
        for raw in (old, b'', w.encode(dict(json.loads(good), id=2)),
                    w.encode(dict(json.loads(good), action='open'))):
            put(root, w.CONTRACTOR, raw)
            self.ws.refresh()
            self.assertIn('error', self.info(pid))
            self.assertEqual(self.rows(pid)[0]['status'], 'withdrawn')
        put(root, w.CONTRACTOR, good)
        call('set', '1', '--action', 'open')
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))
        changed = json.loads((root / w.CONTRACTOR).read_bytes())
        changed['history'][-1]['from'] = 'closed'
        put(root, w.CONTRACTOR, w.encode(changed))
        self.ws.refresh()
        self.assertIn('error', self.info(pid))
        changed['history'][-1]['from'] = ''
        changed['history'].append(dict(field='note', **{'from': 'not the last note', 'to': 'change'}))
        changed['note'] = 'change'
        put(root, w.CONTRACTOR, w.encode(changed))
        self.ws.refresh()
        self.assertIn('error', self.info(pid))
        for field, text in [('action', 'answered by #2'), ('status', 'superseded by #2')]:
            with self.assertRaises(ValueError):
                list(w.contractor(w.encode(dict(json.loads(old), **{field: text}))))

    def test_current_damage_requires_repair_and_history_confirmation(self):
        root = self.project()
        self.issue(root)
        old = (root / w.EXCHANGE).read_bytes()
        self.issue(root, 'B')
        self.ws.refresh()
        pid, = self.ws.projects
        put(root, w.EXCHANGE, old)
        current = self.data / 'CURRENT'
        current.unlink()
        for broken in (None, b'', b'[]'):
            if broken is not None:
                current.write_bytes(broken)
            with self.assertRaisesRegex(ValueError, 'repair'):
                self.ws.refresh()
            self.assertIn('not available', self.cli('show', pid))
        message = self.cli('repair', '--restart-checkpoints')
        self.assertIn('checkpoints', message)
        self.assertIn('not searched', self.cli('show', pid))
        self.assertNotIn('Pier details', self.cli('search', 'Pier'))
        with self.assertRaises(ValueError):
            self.cli('relink', pid, root.name)
        token = message.split('--confirm ')[-1].split()[0]
        self.cli('relink', pid, root.name, '--confirm', token)
        self.cli('refresh')
        self.assertIn('Pier details', self.cli('show', pid))

    def test_refresh_rebuilds_missing_rows_without_losing_newer_checkpoint(self):
        root = self.project()
        self.issue(root)
        old = (root / w.EXCHANGE).read_bytes()
        self.ws.refresh()
        pid, = self.ws.projects
        self.issue(root, 'B')
        good = (root / w.EXCHANGE).read_bytes()
        self.ws.refresh()
        name = self.ws.history()[0][0]
        (self.data / name / (pid + '.jsonl')).unlink()
        put(root, w.EXCHANGE, old)
        self.assertIn(name, '\n'.join(self.ws.refresh()))
        self.assertIn('error', self.info(pid))
        self.assertIn('stale', self.cli('show', pid))
        self.assertIn('Pier details', self.cli('show', pid))
        put(root, w.EXCHANGE, good)
        self.ws.refresh()
        self.assertEqual(self.rows(pid)[1]['status'], 'current')

    def test_registry_behind_manifest_and_missing_latest_files(self):
        root = self.project()
        self.issue(root, subject='Unique')
        registry = self.work / w.REGISTRY
        blank = registry.read_bytes()
        self.ws.refresh()
        pid, = self.ws.projects
        original = registry.read_bytes()
        registry.write_bytes(blank)
        for extra in [(), ('--company', 'Finch')]:
            result = self.cli('search', 'Unique', *extra)
            self.assertNotIn('0 matching', result)
            self.assertIn('not searched', result)
        registry.write_bytes(original)
        self.ws.register(root.name, 'Gull', relink=pid)
        self.ws.refresh()
        registry.write_bytes(original)
        folder = self.data / self.ws.history()[0][0]
        for file in (pid + '.jsonl', 'MANIFEST.json'):
            (folder / file).unlink()
            for args in [('list',), ('show', pid), ('search', 'Unique', '--company', 'Finch')]:
                answer = self.cli(*args)
                self.assertIn('not searched', answer)
                self.assertNotIn('Unique', answer)
                self.assertNotIn(root.name, answer)

    def test_lost_pre_checkpoint_and_missing_manifest_require_explicit_repair(self):
        pid = self.legacy()
        raw = '## 2026-01-01 — Pier\n'
        put(self.parent / 'Old', w.HISTORY, raw + '## 2026-02-01 — Original\n')
        self.ws.refresh()
        folder = self.data / self.ws.history()[0][0]
        (folder / 'MANIFEST.json').unlink()
        with self.assertRaisesRegex(ValueError, folder.name):
            self.ws.refresh()
        put(self.parent / 'Old', w.HISTORY, raw + '## 2026-02-01 — Replacement\n')
        (self.data / 'CURRENT').unlink()
        with self.assertRaisesRegex(ValueError, 'repair'):
            self.ws.refresh()
        self.cli('repair', '--restart-checkpoints')
        self.cli('refresh')
        self.assertNotIn('Replacement', self.cli('show', pid))
        self.assertIn('not searched', self.cli('search', 'Replacement', '--company', 'Finch'))

    def test_manifest_hash_registry_race_and_three_issues(self):
        root = self.project()
        for rev in 'ABC':
            self.issue(root, rev)
        self.ws.refresh()
        pid, = self.ws.projects
        self.assertEqual(self.rows(pid), [dict(r, citation=f"{w.EXCHANGE} #{r['id']}")
                                         for r in log.state(log.load(root)).values()])
        directory = self.data / self.ws.history()[0][0]
        manifest = directory / 'MANIFEST.json'
        raw = manifest.read_bytes()
        manifest.write_bytes(raw + b' ')
        self.assertIn('not available', self.cli('list'))
        manifest.write_bytes(raw)
        original = w.generation
        def race(*args):
            result = original(*args)
            self.ws.register(root.name, 'Gull', relink=pid)
            return result
        with patch.object(w, 'generation', side_effect=race), self.assertRaisesRegex(ValueError, 'registry changed'):
            self.cli('show', pid)

    def test_company_coverage_filters_and_hits_first(self):
        root = self.project()
        row = log.prepare(root, 'receipt', doc='pier', subject='Pier sketch', party='Wren',
                          files=['30_exchange/received/Wren/q.pdf'])
        put(root, w.EXCHANGE, w.encode(row))
        self.issue(root, subject='Striking hit')
        self.legacy()
        (self.parent / 'UnknownCompanyFolder').mkdir()
        self.ws.refresh()
        for filt in (['--case', 'P1'], ['--party', 'Wren'], ['--issued'], ['--received']):
            result = self.cli('search', 'Pier', *filt, '--company', 'Finch')
            self.assertIn('unsupported 1', result)
            self.assertIn('not searched 1', result)
            self.assertNotIn('UnknownCompanyFolder', result)
        result = self.cli('search', 'Pier', '--received', '--since', '2026-01-01')
        self.assertIn('undated 1', result)
        self.assertNotIn('0 matching', result)
        for n in range(49):
            # Same supported filters across the whole company; only one hit.
            folder = self.parent / f'Cowork-Finch-Other{n}'
            stamp = json.loads((root / w.STAMP).read_bytes())
            stamp['mapping'].update(PROJECT_ID=f'prj-other{n}', PROJECT_FOLDER=folder.name)
            put(folder, w.STAMP, w.encode(stamp))
            put(folder, w.EXCHANGE, b'')
        self.ws.refresh()
        answer = self.cli('search', 'Striking', '--company', 'Finch', '--issued', '--party', 'Wren', '--case', 'P1')
        self.assertIn('Striking hit', answer.splitlines()[0])
        self.assertIn('1 matching', answer)
        self.assertIn('unsupported 1', answer)
        self.assertIn('read 51', answer)
        self.assertIn('read 51', self.cli('search', 'Striking', '--folders', '--limit', '3'))

    def test_platform_guidance_interrupted_init_and_retention(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        with patch.object(w, 'offline_only', side_effect=ValueError('no policy')):
            for args in [('list',), ('show', pid), ('search', 'word')]:
                self.assertIn('read', self.cli(*args))
            with self.assertRaisesRegex(ValueError, 'policy'):
                self.cli('refresh')
        readme = (self.work / 'README.md').read_text()
        self.assertIn('POSIX', readme)
        self.assertIn('older generations', readme)
        self.assertIn('CURRENT', readme)
        for _ in range(4):
            self.ws.refresh()
        self.assertLessEqual(len(self.ws.history()), 3)
        parent = self.parent / 'Interrupted'
        (parent / w.WORK).mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'empty'):
            w.init(parent)

    def test_large_delivery_replay_format_duplicates_and_card_lines(self):
        root = self.project()
        files = [f'30_exchange/issued/Wren/long-folder/very-long-document-name-{i:05}.pdf' for i in range(5000)]
        row = self.issue(root, files=files, subject='Pier\n# Forged heading')
        self.ws.refresh()
        pid, = self.ws.projects
        self.assertNotIn('error', self.info(pid))
        self.assertNotIn(b'\n# Forged', self.current()[1][pid + '.md'])
        put(root, w.EXCHANGE, json.dumps(dict(reversed(list(row.items())))))
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))
        with self.assertRaises(ValueError):
            w.state([dict(row, files=[files[0], files[0].replace('Wren', 'WREN')])])
        put(root, w.STAMP, b'{"template":"unknown-template"}')
        message = '\n'.join(self.ws.refresh())
        self.assertIn(w.STAMP, message)
        self.assertIn('unknown-template', message)


    def test_rollback_of_current_registry_and_both_sync_records(self):
        root = self.project()
        files = [self.data / 'CURRENT', self.data / 'HEAD.json', self.work / w.REGISTRY]
        initial = [p.read_bytes() for p in files]
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        first = [p.read_bytes() for p in files]
        self.issue(root, 'B')
        self.ws.refresh()
        newest = [p.read_bytes() for p in files]
        for restored in [initial[:1], first[:1], first, initial]:
            for path, raw in zip(files, restored):
                path.write_bytes(raw)
            self.assertIn('not available', self.cli('list'))
            self.assertNotIn('Pier details', self.cli('show', pid))
            self.assertNotIn('Pier details', self.cli('search', 'Pier'))
            for cmd in [('refresh',), ('register', root.name, '--company', 'Gull'), ('relink', pid, root.name)]:
                with self.assertRaisesRegex(ValueError, 'repair'):
                    self.cli(*cmd)
            for path, raw in zip(files, newest):
                path.write_bytes(raw)
        self.assertIn('Pier details', self.cli('search', 'Pier'))
        # An observing machine must remember a publication it did not make.
        with patch.dict(os.environ, HOME=str(self.parent.parent / 'second-home')):
            self.assertIn('Pier details', self.cli('show', pid))
            for path, raw in zip(files, first):
                path.write_bytes(raw)
            self.assertIn('not available', self.cli('show', pid))

    def test_furthest_history_survives_relink_and_partial_refresh(self):
        root = self.project()
        other = self.legacy()
        self.issue(root)
        previous = (root / w.EXCHANGE).read_bytes()
        self.issue(root, 'B')
        self.ws.refresh()
        pid = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        newer = (root / w.EXCHANGE).read_bytes()
        put(root, w.EXCHANGE, previous)
        self.ws.register(root.name, 'Gull', relink=pid)
        self.ws.refresh(other)
        self.ws.refresh(pid)
        self.assertIn('error', self.info(pid))
        self.assertNotIn('Pier details', self.cli('search', 'Pier', '--company', 'Gull'))
        put(root, w.EXCHANGE, newer)
        put(root, w.REVISIONS, b'')
        self.ws.refresh()
        (root / w.REVISIONS).unlink()
        self.ws.register(root.name, 'Wren', relink=pid)
        self.ws.refresh()
        self.assertIn('missing required', self.info(pid)['error'])
        old = self.project('contractor', 'Yard')
        subprocess.run([sys.executable, old / '05_tools/log.py', 'add', '--date', '2026-01-01',
                        '--dir', 'in', '--party', 'Wren', '--doc', 'Plans', '--pending'], check=True, capture_output=True)
        key = self.ws.register('Yard', 'Kite')
        self.ws.refresh()
        self.ws.register('Yard', 'Lark', relink=key)
        put(old, w.CONTRACTOR, b'')
        self.ws.refresh()
        self.assertIn('error', self.info(key))

    def test_unavailable_pre_history_cannot_be_registered_under_another_company(self):
        pid = self.legacy()
        self.ws.refresh()
        old = self.parent / 'Old'
        old.rename(self.parent / 'New')
        with self.assertRaisesRegex(ValueError, 'relink'):
            self.ws.register('New', 'Gull', 'pre-2.0')
        self.assertNotIn('Pier', self.cli('search', 'Pier', '--company', 'Gull'))
        self.ws.register('New', 'Finch', relink=pid)
        self.ws.refresh()
        shutil.copytree(self.parent / 'New', old)
        put(self.parent / 'New', w.PENDING, 'wait')
        with self.assertRaisesRegex(ValueError, 'relink'):
            self.ws.register('Old', 'Gull', 'pre-2.0')

    def test_pending_confirmation_survives_relink_until_matching_read(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        message = self.cli('repair', '--restart-checkpoints')
        token = message.split('--confirm ')[-1].split()[0]
        self.cli('relink', pid, root.name, '--confirm', token)
        put(root, w.EXCHANGE, b'')
        self.cli('relink', pid, root.name, '--company', 'Kite')
        report = self.cli('refresh')
        self.assertIn('confirm', report)
        self.assertNotIn('read', self.info(pid))
        self.assertIn('not searched', self.cli('show', pid))

    def test_repair_preview_batch_and_state_not_in_proof(self):
        root = self.project()
        for i, rev in enumerate('ABC', 1):
            self.issue(root, rev, date=f'2026-01-0{i}', subject=f'Volume {i}')
        other = self.legacy('Yard', 'Steel')
        self.ws.refresh()
        pid = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        message = self.cli('repair', '--restart-checkpoints')
        for expected in ('Finch', '3 events', 'Volume 2', 'Volume 3', 'Steel'):
            self.assertIn(expected, message)
        self.assertNotIn('Volume 1', message)
        tokens = {line.split()[3]: line.split()[-1] for line in message.splitlines() if '--confirm ' in line}
        put(root, w.STATE, 'As of: 2026-06-01\n- Updated')
        self.cli('confirm', pid, tokens[pid], other, tokens[other])
        self.cli('refresh')
        self.assertIn('Volume 3', self.cli('show', pid))
        self.assertIn('Steel', self.cli('show', other))

    def test_pending_and_conflict_seen_on_single_refresh_of_another_project(self):
        one, two = self.legacy(), self.legacy('New', 'Canal')
        self.ws.refresh()
        original = self.info(one)
        for name in [w.PENDING, '00_AI_context/WORKLOG (1).md']:
            bad = put(self.parent / 'Old', name, '')
            self.ws.refresh(two)
            self.assertIn('state not verified', self.info(one)['error'])
            self.assertEqual(original['read'], self.info(one)['read'])
            self.assertEqual(original['attempt'], self.info(one)['attempt'])
            bad.unlink()
            self.ws.refresh(one)
            original = self.info(one)

    def test_partial_refresh_refuses_to_republish_another_projects_fallback(self):
        root = self.project()
        other = self.legacy()
        pid = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        self.issue(root)
        self.ws.refresh()
        self.issue(root, 'B')
        self.ws.refresh()
        put(root, w.PENDING, '')
        self.ws.refresh()
        attempt = self.info(pid)['attempt']
        before = self.ws.history()
        (self.data / before[0][0] / (pid + '.jsonl')).unlink()
        answer = self.cli('show', pid)
        self.assertIn(attempt, answer)
        self.assertIn('PENDING', answer)
        with self.assertRaisesRegex(ValueError, 'full refresh'):
            self.ws.refresh(other)
        self.assertEqual(before, self.ws.history())

    def test_no_context_listing_no_foreign_name_and_dated_empty_result(self):
        root = self.project()
        secret = 'STATEMENT-Private.md'
        put(root, '00_AI_context/' + secret, 'not data')
        put(root, '30_exchange/LOGBOOK-Private.jsonl', 'not data')
        self.ws.refresh()
        pid, = self.ws.projects
        info = self.info(pid)
        self.assertNotIn('error', info)
        self.assertNotIn(secret, json.dumps(self.current()[0]))
        answer = self.cli('search', 'absent')
        self.assertIn(info['read'], answer)
        self.assertIn('--folders', (self.work / 'CLAUDE.md').read_text())
        empty = self.project('consultant', 'Shop')
        (empty / w.TABLE).unlink()
        self.ws.register('Shop', 'Gull')
        self.ws.refresh()
        for options in ([], ['--since', '2026-01-01']):
            text = self.cli('search', 'Pier', '--company', 'Gull', *options)
            self.assertIn('unsupported 1', text)
            self.assertNotIn('0 matching', text)

    def test_unselected_weak_registration_and_disagreeing_authority(self):
        pid = self.legacy()
        weak = self.legacy('New', 'Repository created')
        self.ws.refresh(pid)
        self.assertIn('user confirmation required', self.info(weak)['error'])
        # Distinguish the binding/manifest check from a torn CURRENT or registry.
        latest = self.current()[0]
        latest['projects'][pid]['binding']['epoch'] = 'unknown epoch'
        with patch.object(self.ws, 'latest', return_value=latest), self.assertRaisesRegex(ValueError, 'disagree'):
            self.ws.base()

    def test_registry_guard_source_recheck_and_unselected_binding(self):
        root = self.project()
        pid = self.legacy()
        self.ws.refresh()
        other = json.loads((root / w.STAMP).read_bytes())['mapping']['PROJECT_ID']
        before = w.Workspace(self.work)
        self.ws.register(root.name, 'Kite', relink=other)
        with self.assertRaisesRegex(ValueError, 'registry changed'):
            before.save()
        self.ws.refresh(pid)
        self.assertNotIn('read', self.info(other))
        self.assertIn('not searched', self.cli('show', other))
        with patch.object(w, 'probe', return_value=('contractor', 'wrong', {})), \
                patch.object(w, 'read_file') as opened, self.assertRaisesRegex(ValueError, 'identity changed'):
            w.source(root, w.EXCHANGE, 'cowork', other)
        opened.assert_not_called()
        registry = self.work / w.REGISTRY
        registry.write_bytes(w.encode(dict(self.ws.registry, projects={})))
        with self.assertRaisesRegex(ValueError, 'registry and catalog disagree'):
            self.cli('refresh')

    def test_retire_reused_name_and_changed_layout(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        root.rename(self.parent.parent / 'archived')
        replacement = self.project()
        with self.assertRaisesRegex(ValueError, 'unregister'):
            self.ws.register(replacement.name, 'Kite')
        self.cli('unregister', pid)
        new = self.cli('register', replacement.name, '--company', 'Kite').strip()
        self.assertNotEqual(pid, new)
        self.cli('refresh')
        self.assertIn('Kite', self.cli('show', new))
        key = self.cli('register', self._unstamped(), '--company', 'Finch', '--layout', 'pre-2.0').strip()
        (self.parent / 'Prior').rename(self.parent.parent / 'retired')
        self.project('consultant', 'Prior')
        with self.assertRaisesRegex(ValueError, 'unregister'):
            self.cli('relink', key, 'Prior')
        self.cli('unregister', key)
        self.cli('register', 'Prior', '--company', 'Lark')

    def _unstamped(self):
        put(self.parent / 'Prior', w.HISTORY, '## 2026-03-01 — Dock')
        return 'Prior'

    def test_repair_after_move_and_pending_marker_explains_recovery(self):
        root = self.project()
        pre = self.legacy()
        self.ws.refresh()
        root.rename(self.parent / 'Moved')
        (self.parent / 'Old').rename(self.parent / 'Earlier')
        report = self.cli('repair', '--restart-checkpoints')
        self.assertIn('Moved --confirm', report)
        with self.assertRaisesRegex(ValueError, '--confirm'):
            self.cli('relink', pre, 'Earlier')
        put(self.parent / 'Moved', w.PENDING, '')
        self.assertIn('PENDING.json', self.cli('refresh'))

    def test_contractors_former_reference_and_empty_case(self):
        row = dict(id=1, date='2026-01-01', party='Wren', doc='Plans', dir='out', path='x',
                   status='withdrawn', action='', history=[{'field': 'status', 'from': 'superseded by #95', 'to': 'withdrawn'}])
        self.assertIn('95', list(w.contractor(w.encode(row)))[0]['remark'])
        root = self.project()
        self.issue(root, subject='Pier with case')
        self.issue(root, 'B', case_id='', subject='Pier without case')
        self.ws.refresh()
        result = self.cli('search', 'Pier', '--case', '')
        self.assertNotIn('Pier with case', result)
        self.assertIn('Pier without case', result)

    def test_clone_fallback_and_interrupted_init_advice(self):
        parent = self.parent / 'Stopped'
        (parent / w.WORK).mkdir(parents=True)
        put(parent / w.DATA, 'CURRENT', '{}')
        with self.assertRaisesRegex(ValueError, 'CURRENT'):
            w.init(parent)
        with patch.object(Path, 'home', return_value=ROOT.parent), redirect_stdout(io.StringIO()) as out:
            w.init(self.parent)
        self.assertIn('export COWORK_CLONE=', out.getvalue())
        self.assertIn('~/.zshenv', (self.work / 'README.md').read_text())
        line = next(s.strip() for s in (self.work / 'CLAUDE.md').read_text().splitlines() if s.endswith(' list'))
        self.assertIn('${COWORK_CLONE:-$HOME/' + ROOT.name + '}', line)


REAL_POLICY = w.offline_only
