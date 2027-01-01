"""Only throwaway siblings. No project is consulted outside the temporary tree."""
import errno
import importlib
import io
import json
import os
import random
import re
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
    names = importlib.import_module('_names')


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

    def register(self, *args, **kwargs):
        with redirect_stdout(io.StringIO()) as out:
            pid = self.ws.register(*args, **kwargs)
        if self.ws.projects[pid]['layout'] != 'cowork':
            self.assertIn(f'If confirmed: confirm {pid} yes', out.getvalue())
            self.ws.confirm([pid, 'yes'])
        return pid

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
            pid = self.register(root.name, 'Finch')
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

    def test_folded_ids_across_layouts_and_repair_of_existing_collision(self):
        key = self.legacy()
        root = self.project()
        stamp = json.loads((root / w.STAMP).read_bytes())
        stamp['mapping']['PROJECT_ID'] = key.upper()
        put(root, w.STAMP, w.encode(stamp))
        report = self.cli('refresh')
        self.assertIn('duplicate ID', report)
        self.assertEqual(list(self.current()[0]['projects']), [key])
        self.assertIn('Pier', self.cli('show', key.upper()))
        self.cli('refresh', key.upper())
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            self.cli('register', root.name, '--company', 'Gull')
        registry = json.loads((self.work / w.REGISTRY).read_bytes())
        registry['projects'][key.upper()] = w.binding(key.upper(), root.name, 'cowork', 'Gull')
        put(self.work, w.REGISTRY, w.encode(registry))
        with self.assertRaisesRegex(ValueError, 'repair --restart-checkpoints'):
            self.cli('list')
        self.assertIn('duplicate ID', self.cli('repair', '--restart-checkpoints'))
        self.cli('confirm', key.upper(), 'yes')
        self.cli('refresh')
        self.assertEqual(list(self.current()[0]['projects']), [key])
        self.assertIn('Pier', self.cli('show', key))

    def test_short_middle_cells_and_later_tables(self):
        root = self.project('consultant', 'Plans')
        key = self.register('Plans', 'Finch')
        header = '| ' + ' | '.join(w.EX_HEADER) + ' |\n' + '|---' * 9 + '|\n'
        put(root, w.TABLE, header +
            '| 2026-01-01 | out | Wren | Pier | A | X | a.pdf | current |\n'
            '| 2026-01-02 | Wren | T | Pier | B | Y | b.pdf | current |\n'
            '| 2026-01-03 | out | Wren | T | Pier | C | Z | c.pdf |\n'
            'Columns:\n| 2026-01-04 | orphan |\n' + header +
            '| 2026-01-05 | out | Wren | T | Pier | D | Q | d.pdf | current |\n'
            '## Older\n' + header + '| 2026-01-06 | out | Wren | T | Pier | E | V | e.pdf | current |\n')
        self.ws.refresh()
        self.assertEqual([r['rev'] for r in self.rows(key)], ['C', 'D', 'E'])
        self.assertIn('unplaced rows 3', self.cli('search', 'Pier'))

    def test_absent_active_registration_before_first_read_and_after_repair(self):
        self.project()
        pid = self.legacy()
        old = self.parent / 'Old'
        away = old.rename(self.parent.parent / 'Away')
        self.cli('refresh')
        for args in [('list',), ('search', 'absent', '--folders', '--company', 'Finch')]:
            reply = self.cli(*args)
            self.assertIn(f'{pid} Old: not searched;', reply)
            self.assertIn('missing folder', reply)
            self.assertNotIn('0 matching rows', reply)
        away.rename(old)
        self.cli('refresh')
        self.assertIn('Pier', self.cli('show', pid))
        old.rename(away)
        self.cli('repair', '--restart-checkpoints')
        self.assertIn(f'{pid} Old: not searched;', self.cli('list'))
        away.rename(old)
        self.cli('relink', pid, 'Old', '--company', 'Kite')
        old.rename(away)
        self.cli('refresh')
        self.assertIn(f'{pid} Old: not searched;', self.cli('search', 'absent', '--company', 'Kite', '--folders'))

    def test_ignore_warns_only_for_exact_worklog_without_opening_it(self):
        root = self.parent / 'Photos'
        put(root, w.HISTORY + '.bak', 'not a worklog')
        self.assertNotIn('looks like an older project', self.cli('ignore', root.name))
        put(root, w.HISTORY, '## 2026-01-01 — Never read this')
        original = w.open_at
        def guard(base, name, directory=False):
            self.assertNotEqual(name, w.HISTORY)
            return original(base, name, directory)
        with patch.object(w, 'open_at', side_effect=guard), patch.object(w.os, 'listdir', wraps=os.listdir) as listed:
            for reply in (self.cli('refresh'), self.cli('ignore', root.name)):
                self.assertIn('Photos looks like an older project', reply)
                self.assertNotIn('Never read this', reply)
            self.assertTrue(all(c.args == (self.parent,) for c in listed.call_args_list))
        self.assertIn('ignored Photos', self.cli('list', '--folders'))

    def test_catalog_without_folder_inventory_keeps_old_bindings_and_reports(self):
        pid = self.legacy()
        (self.parent / 'Archive').mkdir()
        encode = w.encode
        def legacy_manifest(obj):
            if isinstance(obj, dict) and 'folders' in obj and 'files' in obj:
                obj = dict(obj)
                obj['reports'] = [s for s in obj.pop('folders').values() if s]
            return encode(obj)
        with patch.object(w, 'encode', side_effect=legacy_manifest):
            self.ws.refresh()
        self.assertNotIn('folders', self.current()[0])
        self.cli('unregister', pid)
        reply = self.cli('search', 'absent', '--folders')
        self.assertIn('not searched 2', reply)
        self.assertIn('Old: retired; not searched', reply)
        self.assertIn('unregistered Archive; not searched', reply)

    def test_no_catalog_still_counts_every_active_registration(self):
        keys = [self.legacy('A'), self.legacy('B')]
        self.ws.refresh()
        (self.data / 'CURRENT').unlink()
        result = self.cli('search', 'Pier', '--folders')
        self.assertIn('Catalog not available', result)
        self.assertIn('not searched 2', result)
        for key in keys:
            self.assertIn(key + ': not searched;', result)

    def test_random_folder_partition(self):
        # A disk-only rename/delete isn't observable by a catalog query. Treat
        # each such operation and its discovering refresh as one external step.
        base = self.parent
        companies = ('Finch', 'Kite')
        exercised = set()
        for seed in range(20):
            rng = random.Random(seed)
            self.parent = base / str(seed)
            self.parent.mkdir()
            with redirect_stdout(io.StringIO()):
                self.work = w.init(self.parent)
            self.data = self.parent / w.DATA
            for i in range(4):
                put(self.parent / f'Job{i:03}', w.HISTORY, f'## 2026-01-01 — Job{i:03}')
            self.cli('refresh')
            away = self.parent.parent / f'away-{seed}'
            away.mkdir()
            for step in range(25):
                registry = json.loads((self.work / w.REGISTRY).read_bytes())
                projects = registry['projects']
                live = {k: b for k, b in sorted(projects.items(), key=lambda item: item[1]['folder']) if not b.get('retired')}
                disk = sorted(p.name for p in self.parent.iterdir() if p.name not in (w.WORK, w.DATA))
                ignored = registry.get('ignored', [])
                free = sorted(set(disk) - {b['folder'] for b in live.values()})
                old = [n for n in free if not (self.parent / n / w.STAMP).exists()]
                choices = [('refresh',)]
                company = rng.choice(companies)
                if len(disk) < 9:
                    choices.append(('new', '--company', company, '--short-name', f'Task{step:03}', '--client', 'Gull'))
                if old:
                    choices.append(('register', rng.choice(old), '--layout', 'pre-2.0', '--company', company))
                if set(old) - set(ignored):
                    choices.append(('ignore', rng.choice(sorted(set(old) - set(ignored)))))
                if ignored:
                    choices.append(('unignore', rng.choice(ignored)))
                if live:
                    choices.append(('unregister', rng.choice(list(live))))
                for pid, b in live.items():
                    if b['layout'] != 'pre-2.0':
                        continue
                    choices.append(('unregister', pid, '--forget'))
                    if b['folder'] in disk:
                        choices.append(('relink', pid, b['folder'], '--company', company))
                    if old:
                        choices.append(('relink', pid, rng.choice(old), '--company', company))
                    if b['pending'] == 'repair' and (not b.get('previewed') or b['previewed'][0] in old + [b['folder']]):
                        choices.extend([('confirm', pid, 'yes')] * 3)
                if disk:
                    choices.extend([('rename', rng.choice(disk)), ('delete', rng.choice(disk))])
                present = sorted({b['folder'] for b in live.values()} & set(disk))
                if present:
                    choices.append(('away', rng.choice(present)))
                absent = sorted(p.name for p in away.iterdir())
                if absent:
                    choices.append(('return', rng.choice(absent)))
                cmd = rng.choice(choices)
                exercised.add('forget' if '--forget' in cmd else cmd[0])
                if cmd[0] == 'relink':
                    if cmd[2] != live[cmd[1]]['folder']:
                        exercised.add('move')
                    if cmd[-1] != live[cmd[1]]['company']:
                        exercised.add('company')
                if cmd[0] in ('away', 'return'):
                    src, dst = (self.parent, away) if cmd[0] == 'away' else (away, self.parent)
                    (src / cmd[1]).rename(dst / cmd[1])
                    self.cli('refresh')
                elif cmd[0] == 'rename':
                    (self.parent / cmd[1]).rename(self.parent / f'Moved{step:03}')
                    self.cli('refresh')
                elif cmd[0] == 'delete':
                    shutil.rmtree(self.parent / cmd[1])
                    self.cli('refresh')
                else:
                    self.cli(*cmd)
                disk = {p.name for p in self.parent.iterdir() if p.name not in (w.WORK, w.DATA)}
                refs = json.loads((self.data / 'CURRENT').read_bytes())
                latest = w.read_manifest(self.data, refs[0])
                if cmd[0] in ('refresh', 'rename', 'delete', 'away', 'return'):
                    self.assertEqual(set(latest['folders']), disk)
                state = json.loads((self.work / w.REGISTRY).read_bytes())
                ignored = set(state.get('ignored', []))
                # Independently account for every physical name, not just IDs
                # known to the registry. A served job can be out of scope.
                served = {}
                for scope in (None, *companies):
                    args = ['--company', scope] if scope else []
                    result = self.cli('search', 'absent', '--folders', *args)
                    details = result.splitlines()[1:]
                    reason_lines = [s for s in details if 'not searched' in s and ' · read ' not in s]
                    count = int(re.search(r'not searched (\d+)', result)[1])
                    with self.subTest(seed=seed, step=step, cmd=cmd, scope=scope):
                        self.assertEqual(count, len(reason_lines), result)
                        for pid, b in state['projects'].items():
                            if b.get('retired'):
                                continue
                            current = latest['projects'].get(pid, {}).get('binding') == b and not b['pending']
                            excluded = scope and current and b['company'] != scope
                            named = [s for s in details if s.startswith(pid + ' ') and
                                     (' · read ' in s or ': not searched;' in s)]
                            self.assertEqual(len(named), 0 if excluded else 1, (pid, result))
                        for folder in disk:
                            cards = [s for s in details if f' {folder} · ' in s and ' · read ' in s]
                            if cards and not scope:
                                served[folder] = cards[0].split(' · ')[1]
                            reasons = [s for s in reason_lines if re.search(rf'(?<![\w-]){re.escape(folder)}(?=[:; ])', s)]
                            excluded = folder in ignored or (scope and folder in served and served[folder] != scope)
                            self.assertEqual(len(cards) + len(reasons), 0 if excluded else 1, (folder, result))
        self.assertEqual(exercised, {'new', 'register', 'confirm', 'relink', 'unregister', 'forget',
                                     'ignore', 'unignore', 'rename', 'delete', 'refresh', 'move', 'company',
                                     'away', 'return'})

    def test_retired_id_at_new_name_is_counted_even_when_original_name_reused(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        root.rename(self.parent / 'Previous')
        self.cli('unregister', pid)
        self.project()
        self.cli('refresh')
        for scope in ([], ['--company', 'Kite']):
            reply = self.cli('search', 'absent', '--folders', *scope)
            self.assertIn('not searched 1', reply)
            self.assertIn('Previous', reply)
            self.assertNotIn('0 matching', reply)
        self.cli('ignore', 'Previous')
        self.cli('refresh')
        self.assertIn('ignored Previous', self.cli('list', '--folders'))
        self.assertIn('0 matching rows', self.cli('search', 'absent'))

    def test_unserved_inventory_between_publications(self):
        self.project()
        pid = self.legacy()
        self.ws.refresh()
        self.cli('unregister', pid, '--forget')
        reply = self.cli('search', 'absent', '--folders')
        self.assertIn('Old: not searched; forgotten, run refresh', reply)
        self.assertIn('not searched 1', reply)
        self.assertNotIn('0 matching rows', reply)
        self.cli('refresh')
        key = self.cli('register', 'Old', '--layout', 'pre-2.0', '--company', 'Kite').splitlines()[-1]
        self.cli('relink', key, 'Old', '--company', 'Finch')
        for company in ('Finch', 'Kite', 'Unrelated'):
            reply = self.cli('search', 'absent', '--company', company, '--folders')
            self.assertIn('not searched 1', reply)
            self.assertIn('Old: not searched; waiting for your confirmation', reply)

    def test_known_header_without_separator_counts_as_skipped(self):
        for path, header in ((w.TABLE, w.EX_HEADER), (w.REV_TABLE, w.REV_HEADER)):
            title = '|'.join(header) + '\n'
            sep = '|---' * len(header) + '|\n'
            row = '2026-01-01|out|Wren|T|Pier|B|X|b.pdf|current\n'
            for bad in (title + row, title + '\n', title):
                text = title + sep + row + bad
                self.assertEqual(list(w.markdown(path, text.encode())).count(w.SKIPPED_TABLE), 1)

    def test_ignore_stamped_older_project_requires_retirement(self):
        root = self.project('consultant', 'Arc')
        with self.assertRaisesRegex(ValueError, 'register.*unregister.*ignore'):
            self.cli('ignore', root.name)
        pid = self.register('Arc', 'Kite')
        self.cli('unregister', pid)
        self.cli('ignore', 'Arc')
        self.cli('refresh')
        self.assertIn('ignored Arc', self.cli('list', '--folders'))

    def test_stale_alone_is_incomplete(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        put(root, w.PENDING, '')
        self.ws.refresh()
        self.assertTrue(self.cli('search', 'Pier').startswith('Incomplete coverage; 1 matching rows'))

    def test_retired_counts_before_and_after_refresh(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        self.cli('unregister', pid.upper())
        for step in range(2):
            reply = self.cli('search', 'Pier')
            self.assertIn('not searched 1', reply)
            self.assertIn('retired 1', reply.splitlines()[0])
            self.assertNotIn('0 matching rows', reply)
            self.assertNotIn('renamed', self.cli('refresh'))

    def test_unreadable_state_only_narrows_card(self):
        root = self.project()
        self.issue(root)
        put(root, w.STATE, b'\xff')
        report = self.cli('refresh')
        self.assertIn(w.STATE, report)
        result = self.cli('search', 'Pier')
        self.assertIn('Pier details', result)
        self.assertIn(' · verified · ', result)
        self.assertIn(w.STATE, result)
        self.assertIn('stale 0', result)

    def test_contractor_normalises_absent_optional_fields(self):
        root = self.project('contractor', 'Yard')
        put(root, w.CONTRACTOR, w.encode(dict(id=1, dir='in', date='2026-01-01', doc='Pier', party=None)))
        key = self.register('Yard', 'Finch')
        self.ws.refresh()
        row, = self.rows(key)
        self.assertEqual((row['path'], row['history'], row['party'], row['files']), ('', [], '', []))
        self.assertIn('Pier', self.cli('search', 'Pier'))

    def test_company_is_part_of_preview_and_preview_is_consumed(self):
        self._unstamped()
        key = self.cli('register', 'Prior', '--layout', 'pre-2.0', '--company', 'Finch').splitlines()[-1]
        with self.assertRaisesRegex(ValueError, 'Gull'):
            self.cli('relink', key, 'Prior', '--company', 'Gull', '--confirm', 'yes')
        self.cli('refresh')
        self.assertNotIn('Dock', self.cli('show', key))
        self.assertIn('Gull', self.cli('relink', key, 'Prior', '--company', 'Gull'))
        self.cli('confirm', key, 'yes')
        self.cli('refresh')
        self.assertIn('Dock', self.cli('search', 'Dock', '--company', 'Gull'))
        def entry():
            return json.loads((self.work / w.REGISTRY).read_bytes())['projects'][key]
        self.assertNotIn('previewed', entry())
        self.cli('repair', '--restart-checkpoints')
        with self.assertRaisesRegex(ValueError, 'Kite'):
            self.cli('relink', key, 'Prior', '--company', 'Kite', '--confirm', 'yes')
        self.assertIn('previewed', entry())
        self.cli('repair', '--restart-checkpoints')
        self.assertNotIn('previewed', entry())

    def test_moved_legacy_preview_uses_confirm_and_drops_previewed(self):
        pid = self.legacy()
        (self.parent / 'Old').rename(self.parent / 'Moved')
        self.cli('repair', '--restart-checkpoints')
        self.assertIn(f'If confirmed: confirm {pid} yes', self.cli('relink', pid, 'Moved'))
        self.cli('confirm', pid, 'yes')
        entry = json.loads((self.work / w.REGISTRY).read_bytes())['projects'][pid]
        self.assertEqual(entry['folder'], 'Moved')
        self.assertNotIn('previewed', entry)
        self.cli('refresh')
        self.assertIn('Pier', self.cli('show', pid))

    def test_ignore_and_undo_unregistered_folder_and_link(self):
        root = self.project()
        (self.parent / 'Archive').mkdir()
        (self.parent / 'Alias').symlink_to(root, target_is_directory=True)
        self.ws.refresh()
        self.assertIn('Incomplete coverage', self.cli('search', 'absent'))
        for folder in ('Archive', 'Alias'):
            self.cli('ignore', folder)
        for _ in range(2):
            self.assertIn('0 matching rows', self.cli('search', 'absent'))
            listed = self.cli('list', '--folders')
            for folder in ('Archive', 'Alias'):
                self.assertIn('ignored ' + folder, listed)
            self.cli('refresh')
        with self.assertRaises(ValueError):
            self.cli('ignore', root.name)
        self.cli('unignore', 'Archive')
        self.cli('refresh')
        self.assertIn('Incomplete coverage', self.cli('search', 'absent'))
        self.assertIn('unregistered Archive', self.cli('list', '--folders'))

    def test_partial_hits_warn_first_and_show_unsearched_folder(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pending = self.cli('register', self._unstamped(), '--layout', 'pre-2.0', '--company', 'Kite').splitlines()[-1]
        for _ in range(2):
            reply = self.cli('search', 'Pier')
            self.assertTrue(reply.startswith('Incomplete coverage; 1 matching rows'), reply)
            self.assertIn('Pier details', reply.splitlines()[1])
            self.assertIn(pending + ' Prior: not searched', reply)
            self.cli('refresh')

    def test_search_startup_and_confirm_only_minute_preview(self):
        for filename in ('AGENTS.md', 'CLAUDE.md'):
            text = (self.work / filename).read_text()
            for flag in ('--issued', '--received', '--party', '--case', '--since', 'search ""'):
                self.assertIn(flag, text)
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        key, = self.ws.projects
        self.assertRegex(self.cli('list'), r'read \d{4}-\d\d-\d\dT\d\d:\d\d\+00:00')
        root.rename(self.parent / 'Moved')
        report = self.cli('repair', '--restart-checkpoints')
        self.assertNotIn('--confirm', report)
        token = report.split('If confirmed: confirm ' + key + ' ')[1].split()[0]
        self.cli('confirm', key, token)
        self.cli('refresh')
        self.assertIn('Pier details', self.cli('show', key))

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
        key = self.register('Old', 'Finch')
        self.ws.refresh()
        old.rename(self.parent / 'Renamed')
        self.project('author', 'Old')
        self.ws.refresh()
        self.assertNotIn('read', self.info(key))
        self.register('Renamed', 'Finch', relink=key)
        self.ws.refresh()
        self.assertIn('read', self.info(key))

    def test_pointer_edits_and_interruption(self):
        opening = '# Worklog\n## 2026-01-01 — Repository created\n'
        a = opening + '## 2026-02-02 — Pier\n'
        b = opening + '## 2026-02-02 — Canal\n'
        put(self.parent / 'One', w.HISTORY, a)
        put(self.parent / 'Two', w.HISTORY, b)
        key = self.register('One', 'Finch', 'pre-2.0')
        other = self.register('Two', 'Kite', 'pre-2.0')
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
        self.assertNotIn('checkpoint', self.info(key))
        put(self.parent / 'One', w.HISTORY, '## 2026-02-03 — Other\n' + a.replace('Pier', 'Quay'))
        self.ws.refresh()
        self.assertIn('Other', self.cli('show', key))
        self.assertIn('not verified', self.cli('show', key))
        self.assertIn('read', self.info(other))

    def test_fully_read_pointers_do_not_signal_incomplete_coverage(self):
        self.legacy()
        self.ws.refresh()
        for word in ('Pier', 'absent'):
            result = self.cli('search', word)
            self.assertNotIn('Incomplete coverage', result)
            self.assertIn('dated pointers, not verified 1', result)
        self.assertIn('as read on', self.cli('search', 'Pier').splitlines()[0])
        self.assertIn('Incomplete coverage', self.cli('search', 'Pier', '--issued'))

    def test_retired_ignored_gone_or_replaced_no_longer_limits_scope(self):
        self.project()
        key = self.legacy()
        self.ws.refresh()
        self.cli('unregister', key)
        self.assertIn('Incomplete coverage', self.cli('search', 'absent'))
        self.cli('ignore', 'Old')
        self.cli('refresh')
        self.assertNotIn('Incomplete coverage', self.cli('search', 'absent'))
        self.cli('unignore', 'Old')
        old = self.parent / 'Old'
        old.rename(self.parent.parent / 'Away')
        self.cli('refresh')
        self.assertNotIn('Incomplete coverage', self.cli('search', 'absent'))
        (self.parent.parent / 'Away').rename(old)
        self.cli('refresh')
        other = self.cli('register', 'Old', '--layout', 'pre-2.0', '--company', 'Kite').splitlines()[-1]
        self.cli('confirm', other, 'yes')
        self.cli('refresh')
        self.assertNotIn('Incomplete coverage', self.cli('search', 'Pier'))
        self.assertIn(key + ' Old: retired', self.cli('list', '--folders'))

    def test_forget_refuses_permanent_cowork_id(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        before = (self.work / w.REGISTRY).read_bytes()
        with self.assertRaisesRegex(ValueError, f'unregister {pid}.*ignore'):
            self.cli('unregister', pid.upper(), '--forget')
        self.assertEqual((self.work / w.REGISTRY).read_bytes(), before)
        self.assertIn('Pier details', self.cli('search', 'Pier'))
        self.cli('unregister', pid)
        self.cli('ignore', root.name)
        self.assertIn('retired', self.cli('list', '--folders'))

    def test_forgotten_permanent_id_from_previous_helper_is_reported(self):
        root = self.project()
        self.project(name='Other')
        self.ws.refresh()
        pid = w.probe(root)[1]
        del self.ws.projects[pid]
        self.ws.registry['forgotten'] = [w.identity(pid)]
        self.ws.save()  # reproduce the former --forget publication
        with self.assertRaisesRegex(ValueError, 'forgotten ID cannot be reused'):
            self.cli('register', root.name, '--company', 'Finch')
        for cmd in [('refresh',), ('repair', '--restart-checkpoints')]:
            for text in (self.cli(*cmd), self.cli('list', '--folders'), self.cli('search', 'Absent')):
                self.assertIn(f'forgotten ID {pid}: {root.name}; not searched', text)
                self.assertNotIn('0 matching rows', text)
            self.assertNotIn(pid, self.current()[0]['projects'])

    def test_forget_older_binding_leaves_unregistered_folder_visible(self):
        pid = self.legacy()
        self.ws.refresh()
        self.assertTrue(self.cli('unregister', pid, '--forget').strip().endswith('Run refresh.'))
        self.assertNotIn(pid, self.cli('list', '--folders'))
        self.assertIn('unregistered Old; not searched', self.cli('refresh'))
        self.assertIn('unregistered Old; not searched', self.cli('list', '--folders'))
        self.assertNotIn(pid, self.current()[0]['projects'])
        other = self.cli('register', 'Old', '--company', 'Gull', '--layout', 'pre-2.0').splitlines()[-1]
        self.assertNotEqual(other, pid)

    def test_list_after_confirm_before_refresh(self):
        root = self.project()
        pid = w.probe(root)[1]
        key = self.cli('register', self._unstamped(), '--layout', 'pre-2.0', '--company', 'Kite').splitlines()[-1]
        self.cli('confirm', key, 'yes')
        self.assertIn(f'{key} Prior: not searched; confirmed; run refresh', self.cli('list'))
        self.cli('refresh')
        self.assertNotIn('confirmed; run refresh', self.cli('list'))
        report = self.cli('repair', '--restart-checkpoints')
        token = report.split('If confirmed: confirm ' + pid + ' ')[1].split()[0]
        self.cli('confirm', pid, token, key, 'yes')
        self.assertEqual(self.cli('list').count('confirmed; run refresh'), 2)
        self.cli('refresh')
        self.assertNotIn('confirmed; run refresh', self.cli('list'))

    def test_statuses_are_not_paths_and_adjacent_paths_prevent_padding(self):
        root = self.project('author', 'Plans')
        key = self.register('Plans', 'Finch')
        sep = '\n' + '|---' * 9 + '|\n'
        statuses = ['open, due 12.01.2027', 'withdrawn 12/06/2026', 'approved w/ comments', 'n/a', 'file.pdf']
        put(root, w.TABLE, '|'.join(w.EX_HEADER) + sep + ''.join(
            f'| 2026-06-02 | out | Wren | Pier | B | L | y.pdf | {status} |\n' for status in statuses) +
            ''.join(f'| 2026-06-02 | out | Wren | Pier | B | L | text | {status} |\n' for status in statuses[:-1]))
        put(root, w.REV_TABLE, '|'.join(w.REV_HEADER) + sep +
            '| 2026-06-02 | Pier | B | issued | Wren | info | b.pdf | issued as Rev. A |\n')
        self.ws.refresh()
        self.assertEqual(self.rows(key), [])
        self.assertIn('unplaced rows 10', self.cli('search', 'Pier'))

    def test_skipped_initial_table_is_counted(self):
        root = self.project('consultant', 'Site')
        key = self.register('Site', 'Finch')
        sep = '|---' * 9 + '|\n'
        header = '|'.join(w.EX_HEADER)
        row = '| 2026-01-02 | out | Wren | T | Pier | B | R | b.pdf | current |\n'
        put(root, w.TABLE, header + '|Notes\n|---' + sep + row.rstrip() + 'Extra |\n' + header + '\n' + sep + row)
        self.ws.refresh()
        reply = self.cli('search', 'Pier')
        self.assertTrue(reply.startswith('Incomplete coverage'), reply)
        self.assertIn('skipped tables 1', reply)
        self.assertEqual(len(self.rows(key)), 1)

    def test_second_separator_ends_table(self):
        sep = '|---' * 9 + '|\n'
        row = '| 2026-01-02 | out | Wren | T | Pier | B | R | b.pdf | current |\n'
        text = '|'.join(w.EX_HEADER) + '\n' + sep + row + sep + row
        placed = [r for r in w.markdown(w.TABLE, text.encode()) if isinstance(r, dict)]
        self.assertEqual(len(placed), 1)

    def test_dir_and_event_required_for_padding(self):
        for path, header, row in [(w.TABLE, w.EX_HEADER, 'bad | Wren | T | Pier | B | R'),
                                  (w.REV_TABLE, w.REV_HEADER, 'Pier | B | bad | Wren | note | F1')]:
            raw = '|'.join(header) + '\n' + '|---' * 9 + '|\n' + f'| 2026-01-01 | {row} | b.pdf |\n'
            self.assertEqual(list(w.markdown(path, raw.encode())), [None])

    def test_double_rename_repair_and_no_duplicate_missing_warning(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        first = root.rename(self.parent / 'First')
        result = self.cli('refresh')
        self.assertIn('renamed ' + pid, result)
        self.assertNotIn('missing folder', result)
        preview = self.cli('repair', '--restart-checkpoints')
        old_token = preview.split('If confirmed: confirm ' + pid + ' ')[1].split()[0]
        first.rename(self.parent / 'Second')
        with self.assertRaisesRegex(ValueError, 'run refresh ' + pid):
            self.cli('confirm', pid, old_token)
        result = self.cli('refresh')
        self.assertIn(' · Second · cowork', result)
        token = result.split('If confirmed: confirm ' + pid + ' ')[1].split()[0]
        self.cli('confirm', pid, token)
        self.cli('refresh')
        self.assertIn('Pier details', self.cli('show', pid))

    def test_registration_discovery_and_stamp_clear_ignore(self):
        self._unstamped()
        self.cli('ignore', 'Prior')
        message = self.cli('register', 'Prior', '--layout', 'pre-2.0', '--company', 'Kite')
        self.assertIn('no longer ignored: Prior', message)
        for layout, name in [('cowork', 'Jetty'), ('consultant', 'Old')]:
            root = self.project(layout, name)
            away = root.rename(self.parent.parent / root.name)
            root.mkdir()
            self.cli('ignore', root.name)
            root.rmdir()
            away.rename(root)
            message = self.cli('refresh')
            self.assertIn('no longer ignored: ' + root.name, message)
            self.assertNotIn('ignored ' + root.name, self.cli('list', '--folders'))
        self.assertIn('unregistered Old', self.cli('list', '--folders'))

    def test_company_folders_opt_in_and_pending_hint(self):
        (self.parent / 'Archive').mkdir()
        self.ws.refresh()
        key = self.cli('register', self._unstamped(), '--layout', 'pre-2.0', '--company', 'Kite').splitlines()[-1]
        self.assertIn(f'waiting for your confirmation: confirm {key} yes', self.cli('list'))
        self.assertIn('Finch', self.cli('relink', key, 'Prior', '--company', 'Finch'))
        for args in [('list',), ('search', 'Pier')]:
            self.assertNotIn('Archive', self.cli(*args, '--company', 'Kite'))
            self.assertIn('unregistered Archive', self.cli(*args, '--company', 'Kite', '--folders'))

    def test_preview_cannot_take_folder_registered_before_confirm(self):
        self._unstamped()
        key = self.cli('register', 'Prior', '--layout', 'pre-2.0', '--company', 'Finch').splitlines()[-1]
        put(self.parent / 'Other', w.HISTORY, '## 2026-02-01 — Other\n')
        with self.assertRaisesRegex(ValueError, 'Other'):
            self.cli('relink', key, 'Other', '--confirm', 'yes')
        self.cli('register', 'Other', '--layout', 'pre-2.0', '--company', 'Kite')
        with self.assertRaisesRegex(ValueError, 'folder already registered'):
            self.cli('confirm', key, 'yes')

    def test_opening_only_identical_jobs_can_be_confirmed_after_repair(self):
        keys = [self.legacy(n, 'Repository created') for n in ('One', 'Two')]
        self.ws.refresh(repair=True)
        self.ws.confirm([keys[0], 'yes', keys[1], 'yes'])
        self.ws.refresh()
        for key in keys:
            self.assertIn('read', self.info(key))
            self.assertNotIn('fingerprint', self.ws.projects[key])
            self.assertIn('not verified · read', self.cli('list'))
        self.assertNotIn('0 matching rows', self.cli('search', 'Absent'))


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
        self.assertEqual(stamp['mapping']['WINDOWS'], 'no')
        self.cli('new', '--company', 'Finch', '--short-name', 'Dock', '--windows')
        stamp = json.loads((self.parent / 'Cowork-Finch-Dock' / w.STAMP).read_bytes())
        self.assertEqual(stamp['mapping']['WINDOWS'], 'yes')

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
        pid = self.register(root.name, 'Finch')
        self.ws.refresh()
        self.assertIn('Distinctive', self.cli('show', pid))
        self.register(root.name, 'Gull', relink=pid)
        with patch.object(w, 'publish', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.ws.refresh()
        def hidden():
            for cmd in [('list',), ('show', pid), ('search', 'Distinctive')]:
                for company in ('Gull', 'Finch'):
                    answer = self.cli(*cmd, '--company', company)
                    self.assertIn('not searched', answer)
                    self.assertNotIn('Distinctive', answer)
                    if company == 'Finch':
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
        self.register('Old', 'Kite', 'pre-2.0')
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
        return self.register(name, 'Finch', 'pre-2.0')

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
        self._unstamped()
        with redirect_stdout(io.StringIO()):
            pid = self.ws.register('Prior', 'Finch', 'pre-2.0')
        raw = b'## 2026-03-01 -- Private quotes\n'
        put(self.parent / 'Prior', w.HISTORY, raw)
        report = '\n'.join(self.ws.refresh())
        self.assertIn('Private quotes', report)
        self.assertIn(f'If confirmed: confirm {pid} yes', report)
        for answer in (self.cli('list'), self.cli('show', pid), self.cli('search', 'Private', '--company', 'Finch', '--folders'),
                       json.dumps(self.current()[0])):
            self.assertNotIn('Private quotes', answer)
            self.assertNotIn(w.sha(raw), answer)

    def test_handwritten_tables_are_dated_pointers_even_after_edits(self):
        root = self.project('author', 'Drawings')
        pid = self.register(root.name, 'Finch')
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
        text = (root / w.TABLE).read_text().replace(' | Ref | A.pdf', ' | Changed | A.pdf')
        put(root, w.TABLE, text)
        self.ws.refresh()
        self.assertNotIn('error', self.info(pid))
        self.assertIn('Changed', self.cli('search', 'Plans'))

    def test_contractor_is_only_a_pointer(self):
        root = self.project('contractor', 'Yard')
        pid = self.register(root.name, 'Finch')
        def call(*args):
            subprocess.run([sys.executable, root / '05_tools/log.py', *args], check=True, capture_output=True)
        call('add', '--date', '2026-01-01', '--dir', 'in', '--party', 'Wren', '--doc', 'Plans', '--pending')
        old = (root / w.CONTRACTOR).read_bytes()
        call('set', '1', '--status', 'withdrawn')
        self.ws.refresh()
        self.assertIn('withdrawn', self.cli('search', 'Plans'))
        put(root, w.CONTRACTOR, old)
        self.ws.refresh()
        self.assertNotIn('ledgers', self.info(pid))
        self.assertIn('current', self.cli('search', 'Plans'))
        for answer in (self.cli('list'), self.cli('show', pid), self.cli('search', 'Plans')):
            self.assertIn(' · not verified · read ', answer)
            self.assertNotIn(' · verified · read ', answer)
        self.ws.unregister(pid)
        with redirect_stdout(io.StringIO()) as out:
            new = self.ws.register('Yard', 'Gull')
        self.assertIn('Possible match', out.getvalue())
        self.ws.refresh()
        self.assertNotIn('read', self.info(new))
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
        self.assertIn(f'If confirmed: confirm {pid}', self.cli('relink', pid, root.name))
        token = message.split(f'If confirmed: confirm {pid} ')[-1].split()[0]
        self.cli('confirm', pid, token)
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
        self.assertIn('Incomplete coverage', answer.splitlines()[0])
        self.assertIn('Striking hit', answer.splitlines()[1])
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

    def test_shorter_older_copy_warns_even_after_move(self):
        pid = self.legacy(subject='Finch rates\n## 2026-01-02 — Award')
        self.ws.refresh()
        (self.parent / 'Old').rename(self.parent / 'New')
        put(self.parent / 'Archive', w.HISTORY, '## 2026-01-01 — Finch rates\n')
        report = self.cli('register', 'Archive', '--company', 'Gull', '--layout', 'pre-2.0')
        for value in ('Finch rates', 'Gull', 'pre-2.0', 'Archive', pid, 'Possible match'):
            self.assertIn(value, report)
        self.cli('refresh')
        self.assertNotIn('Finch rates', self.cli('search', 'rates', '--company', 'Gull'))

    def test_pending_confirmation_survives_relink_until_matching_read(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        message = self.cli('repair', '--restart-checkpoints')
        token = message.split(f'If confirmed: confirm {pid} ')[-1].split()[0]
        self.cli('confirm', pid, token)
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
        tokens = {line.split()[3]: line.split()[-1] for line in message.splitlines() if 'If confirmed: confirm ' in line}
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
        put(root, '30_exchange/Private.jsonl', 'not data')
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
        self.register('Shop', 'Gull')
        self.ws.refresh()
        for options in ([], ['--since', '2026-01-01']):
            text = self.cli('search', 'Pier', '--company', 'Gull', *options)
            self.assertIn('unsupported 1', text)
            self.assertNotIn('0 matching', text)

    def test_unselected_weak_registration_and_disagreeing_authority(self):
        pid = self.legacy()
        with redirect_stdout(io.StringIO()):
            weak = self.ws.register(self._unstamped(), 'Finch', 'pre-2.0')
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
        key = self.cli('register', self._unstamped(), '--company', 'Finch', '--layout', 'pre-2.0').splitlines()[-1]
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
        self.assertIn(' · Moved · cowork', report)
        self.assertIn('If confirmed: confirm ', self.cli('relink', pre, 'Earlier'))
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

    def test_no_machine_record_degrades_reads_only(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        record, = (self.home / '.local/state/cowork').iterdir()
        for problem in ('write', 'read'):
            record.unlink()
            if problem == 'read':
                record.write_text('corrupt')
            with patch.object(w, 'atomic', side_effect=PermissionError()):
                for cmd in [('show', pid), ('search', 'Pier'), ('list',), ('search', 'absent')]:
                    result = self.cli(*cmd)
                    self.assertIn('not verified on this machine', result)
                    self.assertNotIn(' · verified · ', result)
                    self.assertNotIn('0 matching', result)
                    if cmd[0] == 'show':
                        self.assertIn('Pier details', result)
            record.touch()

    def test_restore_only_one_job(self):
        root = self.project()
        other = self.project(name='Other')
        self.issue(root)
        old = (root / w.EXCHANGE).read_bytes()
        self.issue(root, 'B')
        self.issue(other)
        self.ws.refresh()
        pid = w.probe(root)[1]
        second = w.probe(other)[1]
        before = self.info(second)
        put(root, w.EXCHANGE, old)
        report = '\n'.join(self.ws.refresh(pid))
        self.assertIn('Pier details', report)
        token = report.split(f'confirm {pid} ')[1].split()[0]
        self.assertIn('stale', self.cli('show', pid))
        self.cli('confirm', pid, token)
        self.cli('refresh', pid)
        self.assertEqual(self.info(second), before)
        self.assertEqual(len(self.rows(pid)), 1)
        self.assertIn(' · verified · ', self.cli('show', pid))

    def test_torn_publication_recovers_both_pointers(self):
        root = self.project()
        self.issue(root)
        write = w.atomic
        for target in (w.REGISTRY, 'CURRENT'):
            self.issue(root, rev=target)
            def stop(path, raw):
                write(path, raw)
                if path.name == target:
                    raise InterruptedError()
            with patch.object(w, 'atomic', side_effect=stop), self.assertRaises(InterruptedError):
                self.cli('refresh')
            self.assertIn(target, self.cli('search', 'Pier'))
            self.cli('refresh')
            self.assertNotIn('intent', json.loads((self.data / 'HEAD.json').read_bytes()))

    def test_repair_interrupted_after_registry_stays_quarantined(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        pid, = self.ws.projects
        (self.data / 'CURRENT').unlink()
        write = w.atomic
        def stop(path, raw):
            write(path, raw)
            if path.name == w.REGISTRY:
                raise InterruptedError()
        with patch.object(w, 'atomic', side_effect=stop), self.assertRaises(InterruptedError):
            self.cli('repair', '--restart-checkpoints')
        self.assertNotIn('Pier details', self.cli('show', pid))
        self.assertIn('If confirmed: confirm ', self.cli('refresh'))
        self.assertNotIn('read', self.info(pid))

    def test_registration_previews_first_last_and_same_stamp_before_refresh(self):
        root = self.project('consultant', 'First')
        seed = ' | '.join(w.EX_HEADER) + '\n' + '|'.join(['---'] * 9) + '\n'
        body = [' | '.join([day, 'out', 'Wren', 'T', doc, 'A', 'R', 'p', 'current'])
                for day, doc in [('2026-01-01', 'First issue'), ('2026-01-02', 'Last issue')]]
        put(root, w.TABLE, seed + '\n'.join(body))
        pid = self.register(root.name, 'Gull')
        copy = self.parent / 'Second'
        shutil.copytree(root, copy)
        put(copy, w.TABLE, seed)
        self.assertIn(pid, self.cli('register', copy.name, '--company', 'Kite'))
        other = self.project('consultant', 'Third')
        put(other, w.TABLE, seed + '\n'.join(body))
        preview = self.cli('register', other.name, '--company', 'Finch')
        for word in (pid, 'First issue', 'Last issue', 'Third', 'Finch', 'consultant'):
            self.assertIn(word, preview)

    def test_repair_reset_count_preview_and_atomic_batch(self):
        root = self.project()
        self.issue(root)
        old = (root / w.EXCHANGE).read_bytes()
        self.issue(root, 'B')
        other = self.project(name='Other')
        self.ws.refresh()
        pid, key = w.probe(root)[1], w.probe(other)[1]
        before = self.info(pid)
        head = json.loads((self.data / 'HEAD.json').read_bytes())
        put(root, w.EXCHANGE, old)
        report = self.cli('repair', '--restart-checkpoints')
        self.assertIn('last read: 2 events on ' + before['read'], report)
        self.assertEqual(json.loads((self.data / 'HEAD.json').read_bytes())['reset'], len(head['trail']))
        tokens = {line.split()[3]: line.split()[-1] for line in report.splitlines() if 'If confirmed: confirm ' in line}
        registry = self.work / w.REGISTRY
        initial = registry.read_bytes()
        with self.assertRaises(ValueError):
            self.cli('confirm', pid, tokens[pid], key, 'wrong')
        self.assertEqual(initial, registry.read_bytes())
        self.cli('confirm', pid, tokens[pid], key, tokens[key])
        self.cli('refresh')
        self.assertEqual(len(self.rows(pid)), 1)

    def test_conflict_copy_parity(self):
        root = self.project()
        self.ws.refresh()
        pid, = self.ws.projects
        for filename in ('LOG_MacBook.jsonl', 'Copy of LOG (2).jsonl', 'Copy of LOG-Mac.jsonl',
                         'LOG.jsonl (conflicted copy)', 'LOGBOOK-Private.jsonl', 'LOG.jsonl.crdownload',
                         'LOG.jsonl.partial', 'LOG.jsonl.laccdb', 'LOG.jsonl.tmp', 'Plans.jsonl'):
            path = put(root, '30_exchange/' + filename, 'other')
            conflict = bool(names.record_copies(root))
            self.ws.refresh()
            self.assertEqual('error' in self.info(pid), conflict, filename)
            self.assertNotIn(filename, json.dumps(self.current()[0]))
            path.unlink()

    def test_repair_requires_confirmation_for_later_discovery_and_registration(self):
        self.ws.refresh(repair=True)
        for method in ('register', 'discover'):
            root = self.project(name=method)
            self.issue(root, subject=method)
            pid = w.probe(root)[1]
            if method == 'register':
                self.assertIn('If confirmed: confirm ', self.cli('register', root.name, '--company', 'Finch'))
            report = self.cli('refresh')
            self.assertIn('If confirmed: confirm ', report)
            self.assertNotIn('read', self.info(pid))
            self.assertIn('not searched', self.cli('show', pid))
            token = next(s.split()[-1] for s in report.splitlines() if 'If confirmed: confirm ' in s and pid in s)
            self.cli('confirm', pid, token)
            self.cli('refresh')
            self.assertIn('read', self.info(pid))

    def test_table_short_final_cell_and_unplaced_count_in_every_answer(self):
        root = self.project('consultant', 'Plans')
        key = self.register('Plans', 'Finch')
        table = '| ' + ' | '.join(w.EX_HEADER) + ' |\n' + '|---' * 9 + '|\n'
        put(root, w.TABLE, table +
            '| 2026-01-01 | out | Wren | T | Pier | A | X | a.pdf | current |\n'
            '| 2026-01-02 | out | Wren | T | Pier | B | Y | b.pdf |\n'
            '| 2026-01-03 | out | Wren | T | Pier | Deck | C | Z | c.pdf | current |\n'
            '| 2026-01-04 | out | Wren | T | Pier | D | Q |\n')
        self.assertIn('unplaced rows 2', '\n'.join(self.ws.refresh()))
        a, b = self.rows(key)
        self.assertEqual((a['rev'], b['rev'], b['status'], b['details']['Status']), ('A', 'B', 'unknown', ''))
        found = self.cli('search', 'Pier', '--issued', '--since', '2026-01-02')
        self.assertIn('b.pdf', found)
        for answer in (found, self.cli('show', key), self.cli('list'), self.cli('search', 'Absent'),
                       self.cli('search', 'Pier', '--limit', '1'), self.cli('search', 'Pier', '--case', 'P')):
            self.assertIn('Incomplete coverage', answer)
            self.assertIn('unplaced rows 2', answer)
        self.assertIn('unplaced rows 2', self.cli('repair', '--restart-checkpoints'))

    def test_only_header_immediately_above_separator_identifies_table(self):
        root = self.project('consultant', 'Plans')
        key = self.register('Plans', 'Finch')
        header = '| ' + ' | '.join(w.EX_HEADER) + ' |\n'
        text = ('Notes | description\n| Names | Role |\n|---|---|\n| Jane | Editor |\n' + header +
                '| 2026-01-01 | out | Wren | T | Not a table | A | X | a.pdf | current |\n' +
                header + '|:---:' * 9 + '|\n| 2026-01-02 | out | Wren | T | Pier | B | X | b.pdf | current |\n')
        put(root, w.TABLE, text)
        self.ws.refresh()
        self.assertEqual([r['doc'] for r in self.rows(key)], ['Pier'])

    def test_yes_only_for_previewed_folder_and_exact_word(self):
        self._unstamped()
        key = self.cli('register', 'Prior', '--layout', 'pre-2.0', '--company', 'Finch').splitlines()[-1]
        put(self.parent / 'Other', w.HISTORY, '## 2026-02-01 — Other evidence\n')
        with self.assertRaisesRegex(ValueError, 'confirm with yes'):
            self.cli('confirm', key, 'no')
        with self.assertRaisesRegex(ValueError, 'Other evidence'):
            self.cli('relink', key, 'Other', '--confirm', 'yes')
        self.cli('refresh')
        self.assertNotIn('Other evidence', self.cli('show', key))
        with self.assertRaisesRegex(ValueError, 'Other evidence'):
            self.cli('relink', key, 'Other', '--confirm', 'no')
        self.cli('relink', key, 'Other', '--confirm', 'yes')
        self.cli('refresh')
        self.assertIn('Other evidence', self.cli('show', key))

    def test_repair_preview_names_every_unavailable_registration(self):
        keys = [self.legacy(name) for name in ('Old', 'Away')]
        self.ws.refresh()
        (self.parent / 'Old').rename(self.parent / 'New')
        (self.parent / 'Away').rename(self.parent.parent / 'Moved')
        self.cli('repair', '--restart-checkpoints')
        report = self.cli('register', 'New', '--layout', 'pre-2.0', '--company', 'Gull')
        for key, folder in zip(keys, ('Old', 'Away')):
            self.assertIn(f'Could not compare {key} {folder} (Finch)', report)

    def test_late_repair_and_unrelated_current_during_intent_refused(self):
        root = self.project()
        self.issue(root)
        self.ws.refresh()
        first = (self.data / 'CURRENT').read_bytes()
        self.ws.never_back(repair=True)
        self.cli('refresh')
        with self.assertRaisesRegex(ValueError, 'CURRENT changed'):
            self.ws.never_back(save=True, repair=True, publish_refs=[])
        write = w.atomic
        def stop(path, raw):
            write(path, raw)
            if path.name == w.REGISTRY:
                raise InterruptedError()
        pid, = self.ws.projects
        with patch.object(w, 'atomic', side_effect=stop), self.assertRaises(InterruptedError):
            self.cli('relink', pid, root.name, '--company', 'Kite')
        (self.data / 'CURRENT').write_bytes(first)
        with self.assertRaisesRegex(ValueError, 'repair'):
            self.cli('refresh')

    def test_rollback_permission_ends_when_full_history_returns(self):
        root = self.project()
        self.issue(root)
        old = (root / w.EXCHANGE).read_bytes()
        self.issue(root, 'B')
        good = (root / w.EXCHANGE).read_bytes()
        self.ws.refresh()
        pid, = self.ws.projects
        put(root, w.EXCHANGE, old)
        self.ws.refresh()
        self.assertTrue(self.info(pid)['rollback'])
        put(root, w.EXCHANGE, good)
        self.ws.refresh()
        self.assertNotIn('rollback', self.info(pid))
        with self.assertRaisesRegex(ValueError, 'no pending confirmation'):
            self.cli('confirm', pid, w.proof(w.snapshot(root, 'cowork', pid)))

    def test_header_mapping_unknown_headers_and_revision_party(self):
        root = self.project('author', 'Plan')
        key = self.register('Plan', 'Finch')
        separator = '|---' * 9 + '|\n'
        header = '| Party | Date | Dir | Document | Thread | Rev | Ref | Status | Path |\n' + separator
        row = '| Wren | 2026-01-01 | out | Pier | T | A | X | withdrawn | a.pdf |\n'
        put(root, w.TABLE, header + row)
        self.ws.refresh()
        entry, = self.rows(key)
        self.assertEqual((entry['doc'], entry['status']), ('Pier', 'withdrawn'))
        put(root, w.TABLE, header.replace('Thread', 'Extra') + row)
        self.ws.refresh()
        reply = self.cli('search', 'Pier')
        self.assertIn('not searched for issues', reply)
        self.assertNotIn('a.pdf', reply)
        put(root, w.TABLE, header)
        put(root, w.REV_TABLE, '| ' + ' | '.join(w.REV_HEADER) + ' |\n' + separator +
            '| 2026-01-02 | Pier | A | return | Wren | Notes | F1 | b.pdf | returned |\n')
        self.ws.refresh()
        reply = self.cli('search', 'Pier', '--party', 'Wren')
        self.assertIn('b.pdf', reply)
        self.assertIn('not searched for issues', reply)

    def test_lock_held_for_query_and_writer_and_both_current_guards(self):
        root = self.project()
        self.issue(root)
        write = w.atomic
        checked = []
        def observe(path, raw):
            if path.name in ('HEAD.json', 'CURRENT', w.REGISTRY) or path.parent.name == 'cowork':
                with (self.data / 'MARKER.json').open('rb') as marker, self.assertRaises(BlockingIOError):
                    w.fcntl.flock(marker, w.fcntl.LOCK_EX | w.fcntl.LOCK_NB)
                checked.append(path.name)
            write(path, raw)
        with patch.object(w, 'atomic', side_effect=observe):
            self.ws.refresh()
            checked.clear()
            with patch.dict(os.environ, HOME=str(self.parent.parent / 'another')):
                self.cli('list')
            self.assertEqual(len(checked), 1)
            self.cli('repair', '--restart-checkpoints')
            self.assertIn('CURRENT', checked)
        self.ws = w.Workspace(self.work)
        self.ws.base()
        self.cli('refresh')
        with self.assertRaisesRegex(ValueError, 'CURRENT changed'):
            self.ws.save()
        reader = w.Workspace(self.work, query=True)
        with patch.object(reader, 'never_back', side_effect=[self.ws.history(), []]), self.assertRaisesRegex(ValueError, 'CURRENT changed'):
            reader.verified()

    def test_clone_fallback_and_interrupted_init_advice(self):
        startup = (self.work / 'CLAUDE.md').read_text()
        self.assertNotIn('$HOME/src/cowork_templates', startup)
        self.assertIn('COWORK_CLONE:?', startup)
        self.assertIn('read date is the only sign', (self.work / 'README.md').read_text())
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
