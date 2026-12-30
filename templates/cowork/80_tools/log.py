#!/usr/bin/env python3
"""Append-only exchange and revision logs. LOG.md is a disposable view.

    log.py query --action open --party Skylark --paths
    log.py query --case BID7 --since 2026-01-01 --json
    log.py set ID --action closed --note 'Confirmed at meeting'
    log.py check
    log.py replay LEFT RIGHT [--later ID]

Use cowork.py for filing, release and not-sent (never bypass its safeguards
with a low-level add command). record() takes project-relative file names,
a stable doc slug and a human subject. date is the event date, NOT the date
on the document. For receipt/return pass received_date instead; leave unknown
facts blank. Formal issues supersede by (case_id, doc, party) in log order.
An answers or supersedes link on a new receipt is itself the appended change.

Replay is read-only. It prints reconciled JSONL to stdout, not into either
input. For incompatible concurrent edits choose which branch came later by
naming one of the conflicting change IDs on it. Both histories are retained.
"""
import argparse
import json
import os
import re
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath

sys.dont_write_bytecode = True  # keep __pycache__ out of synced projects
import _layout as layout
import hashes
import update_index


# log, direction, purpose
KINDS = {
    'receipt': (layout.EXCHANGE, 'in', ''),
    'issue': (layout.EXCHANGE, 'out', 'formal issue'),
    'freeze': (layout.REVISIONS, 'internal', ''),
    'return': (layout.REVISIONS, 'in', ''),
    'review': (layout.REVISIONS, 'out', 'released for review'),
}
LOGS = (layout.EXCHANGE, layout.REVISIONS)
EDITABLE = ('status', 'action', 'due', 'note')


def event(kind, **fields):
    now = datetime.now(timezone.utc)
    rid = now.strftime('%Y%m%dT%H%M%S%fZ-') + uuid.uuid4().hex
    return dict(id=rid, recorded=now.isoformat(), kind=kind, **fields)


def read_rows(path):
    rows = []
    with path.open(encoding='utf-8') as stream:
        for n, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
                    raise ValueError('missing row ID')
            except ValueError as exc:
                raise ValueError(f'{path}:{n}: {exc}') from exc
            rows.append(row)
    return rows


def load(root):
    rows = []
    for zone in LOGS:
        path = root / zone / 'LOG.jsonl'
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError(f'refusing linked log or folder: {path}')
        if path.exists():
            local = read_rows(path)
            receipts = set()
            for r in local:
                if r['kind'] in KINDS:
                    if KINDS[r['kind']][0] != zone:
                        raise ValueError(f"{r['id']}: wrong log {path}")
                    receipts.add(r['id'])
                elif r.get('target') not in receipts:
                    raise ValueError(f"{r['id']}: unknown target in {path}")
            rows.extend(local)
    return rows


def series(row):
    return row['case_id'], row['doc'], row['party']


def validate_fields(fields):
    if 'status' in fields and fields['status'] not in ('current', 'withdrawn'):
        raise ValueError('status must be current or withdrawn')
    if fields.get('action', '') not in ('', 'open', 'closed'):
        raise ValueError('action must be open, closed or blank')
    for key in ('date', 'document_date', 'received_date', 'due'):
        value = fields.get(key)
        if value and date.fromisoformat(value).isoformat() != value:
            raise ValueError(f'{key}: expected YYYY-MM-DD')


def validate_receipt(row):
    kind = row['kind']
    zone, direction, purpose = KINDS[kind]
    if row['event'] != ('issued' if kind == 'issue' else purpose or kind):
        raise ValueError('wrong event label')
    if row['dir'] != direction or row['purpose'] != purpose:
        raise ValueError('wrong direction or purpose')
    required = ['doc', 'subject']
    if kind != 'freeze':
        required.append('party')
    if kind in ('freeze', 'return') and not re.fullmatch(r'R[0-9]{2,}', row['rev']):
        raise ValueError('freeze and return require a revision such as R01')
    if direction != 'in':
        required.append('date')
    for key in required:
        if not row[key].strip():
            raise ValueError(f'{key} required')
    if row['received_date'] != (row['date'] if direction == 'in' else ''):
        raise ValueError('received date inconsistent with event')
    if row['status'] != ('current' if zone == layout.EXCHANGE else 'recorded'):
        raise ValueError('unexpected initial status')
    validate_fields({k: row[k] for k in ('action', 'due', 'date', 'document_date', 'received_date')})
    files = row['files']
    if not isinstance(files, list) or not files or len({hashes.key(f) for f in files}) != len(files):
        raise ValueError('list each file exactly once')
    for name in files:
        parts = name.split('/')
        if (len(parts) < 2 or any(p in ('', '.', '..') for p in parts)
                or '\\' in name or PureWindowsPath(name).drive or ':' in name):
            raise ValueError(f'unsafe project path: {name}')
        if kind == 'receipt' and parts[0] == layout.CONTRACT:
            # An executed instrument is filed once, in contract, not copied
            # into received. Its counterparty remains on the exchange row.
            valid = True
        elif zone == layout.EXCHANGE:
            folder = 'received' if direction == 'in' else 'issued'
            valid = len(parts) >= 4 and parts[:3] == [zone, folder, row['party']]
        elif kind == 'review':
            valid = (len(parts) >= 5 and parts[:3] == [zone, row['doc'], 'reviews']
                     and parts[3] == row['date'])
        else:
            valid = (len(parts) >= 4 and parts[:3] == [zone, row['doc'], row['rev']]
                     and (parts[3] == 'returns') == (kind == 'return'))
        if not valid:
            raise ValueError(f'path disagrees with {kind} row: {name}')


def state(rows):
    """Fold immutable rows into receipt views. Never undo by restoring a pointer:
    the predecessor may itself have been corrected. Ignore all effects of an
    unsent issue, including answers it would have given to incoming requests.
    """
    corrected = {r['target'] for r in rows if r['kind'] == 'not-sent'}
    result, latest, seen = {}, {}, set()
    for row in rows:
        rid, kind = row['id'], row['kind']
        if rid in seen:
            raise ValueError(f'duplicate ID {rid}')
        seen.add(rid)
        if kind in ('set', 'not-sent'):
            target = result.get(row['target'])
            if not target:
                raise ValueError(f"{rid}: unknown target {row['target']}")
            if kind == 'not-sent':
                if target['kind'] != 'issue' or not row['source'].strip():
                    raise ValueError('not-sent needs an issue ID and source')
                target['correction'] = rid
                target['source'] = row['source']
            else:
                changes = row['changes']
                if not changes or changes.keys() - set(EDITABLE):
                    raise ValueError('expected a status, action, due or note change')
                validate_fields(changes)
                if target['kind'] == 'review' and 'status' in changes:
                    raise ValueError('a release for review cannot become current')
                if target['id'] not in corrected:
                    target.update(changes)
            continue
        validate_receipt(row)
        view = dict(row)
        for link in ('supersedes', 'answers'):
            ref = row[link]
            if not ref:
                continue
            previous = result.get(ref)
            if (not previous or previous['party'] != row['party']
                    or previous['case_id'] != row['case_id']
                    or KINDS[previous['kind']][0] != KINDS[kind][0]):
                raise ValueError(f'{rid}: unknown or unrelated {link} ID {ref}')
            if link == 'supersedes' and (kind not in ('issue', 'receipt') or
                    previous['kind'] != kind or series(previous) != series(row)):
                raise ValueError(f'{rid}: cannot supersede {ref}')
            if link == 'answers' and (previous['dir'], row['dir']) not in (('in', 'out'), ('out', 'in')):
                raise ValueError(f'{rid}: wrong answer direction')
        result[rid] = view
        if rid in corrected:
            view.update(event='not sent', status='not sent', action='', supersedes='', answers='')
            continue
        if kind == 'issue':
            view['supersedes'] = latest.get(series(row), '')
            latest[series(row)] = rid
        if view['supersedes'] and view['supersedes'] not in corrected:
            result[view['supersedes']]['superseded_by'] = rid
        if view['answers'] and view['answers'] not in corrected:
            result[view['answers']]['action'] = f"answered by #{rid}"
    for view in result.values():
        if 'superseded_by' in view:
            view['status'] = 'superseded by #' + view['superseded_by']
            if view['kind'] == 'issue' and view['action'] == 'open':
                view['action'] = ''
    return result


def check_file(root, name):
    path = root / name
    if not path.is_file() or root.resolve() not in path.resolve().parents:
        raise ValueError(f'missing or outside project: {name}')


def before_write(root):
    layout.check_startup(root)
    stops = update_index.find_stops(root)
    if stops:
        raise ValueError('\n'.join(stops))


def append(root, rows, row):
    views = state(rows + [row])
    receipt = views[row.get('target', row['id'])]
    zone = KINDS[receipt['kind']][0]
    for name in row.get('files', []):
        check_file(root, name)
    before_write(root)
    if load(root) != rows:
        raise ValueError('log changed; read it again')
    folder = root / zone
    folder.mkdir(exist_ok=True)
    with (folder / 'LOG.jsonl').open('ab+') as stream:
        # A valid last row may lack a final newline. Never join two objects.
        prefix = b''
        if stream.tell():
            stream.seek(-1, os.SEEK_END)
            if stream.read() != b'\n':
                prefix = b'\n'
        stream.write(prefix + (json.dumps(row, ensure_ascii=False) + '\n').encode())
        stream.flush()
        os.fsync(stream.fileno())
    render(root, zone)
    return row


def record(root, kind, *, doc, subject, files, party='', case_id='', thread='',
           rev='', type='', ref='', document_date='', received_date='', date='',
           backfilled=False, action='', due='', note='', answers='', supersedes=''):
    """Called after filing by cowork.py. Return the immutable row, including ID."""
    rows = load(root)
    _, direction, purpose = KINDS[kind]
    if direction == 'in' and date:
        raise ValueError('use received_date for incoming files')
    if kind == 'issue' and not date and not backfilled:
        date = datetime.now().date().isoformat()
    if kind == 'issue':
        key = (case_id, doc, party)
        current = [v['id'] for v in state(rows).values() if v['kind'] == 'issue'
                   and series(v) == key and v['status'] != 'not sent']
        prior = current[-1] if current else ''
        if supersedes and supersedes != prior:
            raise ValueError('wrong predecessor')
        supersedes = prior
    row = event(kind, doc=doc, subject=subject, files=files, party=party,
                case_id=case_id, thread=thread, rev=rev, type=type, ref=ref,
                document_date=document_date, received_date=received_date,
                date=received_date if direction == 'in' else date,
                backfilled=backfilled, dir=direction, purpose=purpose,
                status='current' if kind in ('issue', 'receipt') else 'recorded',
                event='issued' if kind == 'issue' else purpose or kind,
                action=action, due=due, note=note, answers=answers, supersedes=supersedes)
    return append(root, rows, row)


def change(root, target, **changes):
    return append(root, load(root), event('set', target=target, changes=changes))


def not_sent(root, target, source):
    rows = load(root)
    for row in rows:
        if row['kind'] == 'not-sent' and row['target'] == target:
            return row
    return append(root, rows, event('not-sent', target=target, source=source))


def effects(rows):
    """Last write per field on a divergent branch, for conflict detection."""
    writes = {}
    for row in rows:
        rid = row['id']
        if row['kind'] == 'set':
            for field, value in row['changes'].items():
                writes[row['target'], field] = (rid, value)
        if row['kind'] == 'issue':
            writes[series(row), 'issue'] = (rid, rid)
        if row.get('answers'):
            writes[row['answers'], 'action'] = (rid, rid)
        if row.get('supersedes'):
            writes[row['supersedes'], 'status'] = (rid, rid)
    return writes


def replay(left, right, later=''):
    """Keep each input's order. Shared rows are anchors, not new events."""
    known = {}
    for row in left + right:
        rid = row['id']
        if json.dumps(known.setdefault(rid, row), sort_keys=True) != json.dumps(row, sort_keys=True):
            raise ValueError(f'{rid}: same ID with different content')
    shared = {r['id'] for r in left} & {r['id'] for r in right}
    def split(rows):
        groups = [[]]
        anchors = []
        for row in rows:
            if row['id'] in shared:
                anchors.append(row['id'])
                groups.append([])
            else:
                groups[-1].append(row)
        return anchors, groups
    anchors, a = split(left)
    other, b = split(right)
    if anchors != other:
        raise ValueError('unresolved: shared IDs appear in different orders')
    result = []
    used = False
    for i, (x, y) in enumerate(zip(a, b)):
        if x and y:
            ex, ey = effects(x), effects(y)
            conflicts = [(ex[k][0], ey[k][0]) for k in ex.keys() & ey.keys()
                         if ex[k][1] != ey[k][1]]
            if conflicts:
                if not later or not any(later in pair for pair in conflicts):
                    raise ValueError(f'unresolved changes {sorted(conflicts)}; choose branch with --later ID')
                used = True
                if any(later == p for p, q in conflicts):
                    x, y = y, x
            elif x[0]['id'] > y[0]['id']:
                x, y = y, x
        result.extend(x + y)
        if i < len(anchors):
            result.append(known[anchors[i]])
    if later and not used:
        raise ValueError('no conflict for that ID')
    state(result)
    return result


def overdue(row):
    return row['action'] == 'open' and row['due'] and row['due'] < date.today().isoformat()


def query(root, *, since='', until='', past_due=False, grep='', **filters):
    for value in (since, until):
        if value:
            validate_fields({'date': value})
    matches = []
    for r in state(load(root)).values():
        if any(v is not None and r.get(k, '').casefold() != v.casefold() for k, v in filters.items()):
            continue
        if since and r['date'] < since or until and (not r['date'] or r['date'] > until):
            continue
        if past_due and not overdue(r):
            continue
        if grep.casefold() not in ' '.join(map(str, r.values())).casefold():
            continue
        matches.append(r)
    return sorted(matches, key=lambda r: (r['date'], r['id']))


def check(root):
    """Return findings; OVERDUE is an action reminder, not a filing error."""
    findings, logged, freezes = [], set(), {}
    for row in state(load(root)).values():
        if row['kind'] == 'freeze':
            where = f"{row['doc']}/{row['rev']}"
            key = (hashes.key(row['doc']).casefold(), int(row['rev'][1:]))
            first = freezes.setdefault(key, row['id'])
            if first != row['id']:
                findings.append(f"COMPETING FREEZE {where}: rows {first} and {row['id']}")
        for name in row['files']:
            logged.add(hashes.key(name))
            try:
                check_file(root, name)
            except ValueError as exc:
                findings.append(f"{row['id']}: {exc}")
        if overdue(row):
            findings.append(f"OVERDUE {row['id']} due {row['due']}")
    for zone in (*LOGS, layout.CONTRACT):
        for path in sorted((root / zone).rglob('*')):
            name = path.relative_to(root).as_posix()
            if (path.is_file() and hashes.is_payload(name) and hashes.key(name) not in logged
                    and not update_index.skipped(path.name)):
                findings.append(f'UNLOGGED {name}')
    return findings


def esc(value):
    return ' '.join(str(value).splitlines()).replace('|', '\\|')


def render(root, zone=None):
    before_write(root)
    views = state(load(root)).values()
    columns = ('id', 'date', 'dir', 'party', 'case_id', 'subject', 'rev', 'event',
               'status', 'action', 'due', 'files')
    for folder in LOGS:
        path = root / folder / 'LOG.md'
        if (zone and zone != folder) or not path.with_suffix('.jsonl').exists():
            continue
        lines = ['# Log (generated from LOG.jsonl)', '', '| ' + ' | '.join(columns) + ' |',
                 '|' + '---|' * len(columns)]
        for row in views:
            if KINDS[row['kind']][0] != folder:
                continue
            view = dict(row, files='; '.join(row['files']))
            lines.append('| ' + ' | '.join(esc(view[k]) for k in columns) + ' |')
        tmp = path.with_name(f'.{uuid.uuid4().hex}.tmp')
        with tmp.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write('\n'.join(lines) + '\n')
        tmp.replace(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent)
    sub = parser.add_subparsers(dest='cmd', required=True)
    q = sub.add_parser('query')
    for key in ('id', 'kind', 'dir', 'party', 'type', 'thread', 'doc', 'status', 'action', 'purpose'):
        q.add_argument('--' + key)
    q.add_argument('--case', '--case-id', dest='case_id')
    for key in ('since', 'until', 'grep'):
        q.add_argument('--' + key, default='')
    q.add_argument('--overdue', dest='past_due', action='store_true')
    q.add_argument('--paths', action='store_true')
    q.add_argument('--json', action='store_true')
    s = sub.add_parser('set')
    s.add_argument('target')
    for field in EDITABLE:
        s.add_argument('--' + field)
    sub.add_parser('check')
    sub.add_parser('render')
    p = sub.add_parser('replay')
    p.add_argument('left', type=Path)
    p.add_argument('right', type=Path)
    p.add_argument('--later', default='')
    args = vars(parser.parse_args(argv))
    cmd = args.pop('cmd')
    start = args.pop('root')
    if cmd == 'replay':
        for row in replay(read_rows(args['left']), read_rows(args['right']), args['later']):
            print(json.dumps(row, sort_keys=True))
        return 0
    root = layout.find_root(start)
    if cmd == 'set':
        print(change(root, **{k: v for k, v in args.items() if v is not None})['id'])
    elif cmd == 'check':
        findings = check(root)
        print('\n'.join(findings) or 'Log is consistent.')
        return int(bool(findings))
    elif cmd == 'render':
        render(root)
    else:
        as_json, paths = args.pop('json'), args.pop('paths')
        rows = query(root, **args)
        if as_json:
            print(json.dumps(rows, ensure_ascii=False))
        else:
            for r in rows:
                print(r['id'], r['date'], r['dir'], r['party'], r['subject'], r['rev'],
                      r['event'], r['status'], r['action'], r['due'])
                if paths:
                    for name in r['files']:
                        print('  ', name)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, layout.StartupError) as error:
        sys.exit(str(error))
