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
        self.parent = Path(tmp.name).resolve()
        if sys.platform != 'darwin':
            policy = patch.object(w, 'offline_only')
            policy.start()
            self.addCleanup(policy.stop)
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
        for bad in (b'', original[:-1], original + b'{\n', original + b'{}\n',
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
        self.ws.refresh(key)
        self.assertEqual(self.info(other), unchanged)
        self.assertEqual(self.info(key)['checkpoint'], w.fingerprint(appended.encode()))
        put(self.parent / 'One', w.HISTORY, a + '## 2026-02-03 — Other\n')
        self.ws.refresh()
        self.assertNotIn('read', self.info(key))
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


REAL_POLICY = w.offline_only
