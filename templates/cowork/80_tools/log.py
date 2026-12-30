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
A file that arrives again is not filed again: the receipt or return names the
first filing under `also`, a list of {path, sha256, as}, where `as` is the name
it arrived under. Such a row may have no files of its own.

Replay is read-only. It prints reconciled JSONL to stdout, not into either
input. For incompatible concurrent edits choose which branch came later by
naming one of the conflicting change IDs on it. Both histories are retained.
"""
import argparse
import json
import os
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


def identity(name):
    """Compare folder-backed names in NFC, case-folded; display as supplied."""
    return hashes.key(name).casefold()


def series(row):
    return tuple(identity(row[field]) for field in ('case_id', 'doc', 'party'))


def file_key(name):
    # Only the party or slug is a label. Keep exact attachment names.
    parts = hashes.key(name).split('/')
    if parts[0] == layout.EXCHANGE and len(parts) >= 4:
        parts[2] = identity(parts[2])
    elif parts[0] == layout.REVISIONS and len(parts) >= 3:
        parts[1] = identity(parts[1])
    return '/'.join(parts)


def paths(row):
    """Every project path a row stands for: filed with it, or filed before."""
    return row.get('files', []) + [a['path'] for a in row.get('also', [])]


def validate_also(row):
    also = row.get('also', [])
    if 'also' in row and (row['kind'] not in ('receipt', 'return')
                          or not isinstance(also, list) or not also):
        raise ValueError('only a receipt or return can name files filed before')
    for item in also:
        if (not isinstance(item, dict) or item.keys() != {'path', 'sha256', 'as'}
                or not all(isinstance(v, str) and v for v in item.values())
                or not hashes.SHA256.fullmatch(item['sha256'])):
            raise ValueError('also: expected path, sha256 and as')
        parts = item['path'].split('/')
        if {'', '.', '..'} & set(parts) or not (
                parts[0] == layout.CONTRACT and len(parts) >= 2
                and (len(parts) == 2 or identity(parts[1]) == identity(row['party']))
                or parts[:2] == [layout.EXCHANGE, 'received'] and len(parts) >= 4
                and identity(parts[2]) == identity(row['party'])
                or parts[0] == layout.REVISIONS and len(parts) >= 5
                and parts[3] == 'returns'):
            raise ValueError(f"also: not a file received from {row['party']}: {item['path']}")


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
    if kind in ('freeze', 'return'):
        update_index.revision_number(row['rev'])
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
    validate_also(row)
    if not isinstance(files, list) or not (files or row.get('also')) or len({file_key(f) for f in files}) != len(files):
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
            valid = (len(parts) >= 4 and parts[:2] == [zone, folder]
                     and identity(parts[2]) == identity(row['party']))
        else:
            valid = parts[0] == zone and identity(parts[1]) == identity(row['doc'])
            if kind == 'review':
                valid = valid and len(parts) >= 5 and parts[2:4] == ['reviews', row['date']]
            else:
                valid = (valid and len(parts) >= 4 and parts[2] == row['rev']
                         and (parts[3] == 'returns') == (kind == 'return'))
        if not valid:
            raise ValueError(f'path disagrees with {kind} row: {name}')


def state(rows):
    """Fold immutable rows into receipt views. Never undo by restoring a pointer:
    the predecessor may itself have been corrected. Ignore all effects of an
    unsent issue, including answers it would have given to incoming requests.
    """
    # Replay preserves both conflicting rows. Their resolved order, not the
    # mere presence of a correction, decides which issues to exclude.
    corrected = {}
    for row in rows:
        if row['kind'] == 'not-sent':
            corrected[row['target']] = row['id']
        elif row['kind'] == 'set' and 'status' in row['changes']:
            corrected.pop(row['target'], None)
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
                if corrected.get(row['target']) == rid:
                    target['correction'] = rid
                    target['source'] = row['source']
            else:
                changes = row['changes']
                if not changes or changes.keys() - set(EDITABLE):
                    raise ValueError('expected a status, action, due or note change')
                validate_fields(changes)
                if target['kind'] == 'review' and 'status' in changes:
                    raise ValueError('a release for review cannot become current')
                if target['id'] in corrected:
                    if 'note' in changes:
                        target['note'] = changes['note']
                else:
                    if 'status' in changes and target['kind'] == 'receipt':
                        clear_successor(result, target)
                    target.update(changes)
            continue
        validate_receipt(row)
        view = dict(row)
        for link in ('supersedes', 'answers'):
            ref = row[link]
            if not ref:
                continue
            previous = result.get(ref)
            if (not previous or identity(previous['party']) != identity(row['party'])
                    or identity(previous['case_id']) != identity(row['case_id'])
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
            previous = result[view['supersedes']]
            clear_successor(result, previous)
            previous.update(superseded_by=rid, status=f'superseded by #{rid}')
        if view['answers'] and view['answers'] not in corrected:
            result[view['answers']]['action'] = f"answered by #{rid}"
    for view in result.values():
        if view['kind'] == 'issue' and 'superseded_by' in view:
            # Unlike an incoming receipt, issue currency is derived from the
            # entire surviving series, not an editable predecessor pointer.
            view['status'] = 'superseded by #' + view['superseded_by']
            if view['action'] == 'open':
                view['action'] = ''
    return result


def clear_successor(views, target):
    successor = target.pop('superseded_by', None)
    if successor:
        views[successor]['supersedes'] = ''


def check_file(root, name):
    path = root / name
    if not path.is_file() or root.resolve() not in path.resolve().parents:
        raise ValueError(f'missing or outside project: {name}')


def competing_freezes(views):
    freezes, findings = {}, []
    for row in views:
        if row['kind'] == 'freeze':
            key = (identity(row['doc']), row['rev'])
            first = freezes.setdefault(key, row['id'])
            if first != row['id']:
                where = f"{row['doc']}/{row['rev']}"
                findings.append(f"COMPETING FREEZE {where}: rows {first} and {row['id']}")
    return findings


def before_write(root, views):
    layout.check_startup(root)
    stops = update_index.find_stops(root) + competing_freezes(views)
    if stops:
        raise ValueError('\n'.join(stops))


def append(root, rows, row):
    # A replay decision may override a correction; an ordinary edit may not.
    if row['kind'] == 'set':
        view = state(rows).get(row['target'])
        changes = row['changes']
        if view and view['status'] == 'not sent' and changes.keys() - {'note'}:
            raise ValueError('only notes can be edited on a not-sent issue')
        if view and view['kind'] == 'issue' and 'superseded_by' in view:
            if 'status' in changes or changes.get('action') == 'open':
                raise ValueError('cannot override a superseded issue or reopen its action')
    views = state(rows + [row])
    receipt = views[row.get('target', row['id'])]
    zone = KINDS[receipt['kind']][0]
    for name in paths(row):
        check_file(root, name)
    before_write(root, views.values())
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


def predecessor(rows, row):
    """ID of the issue that `row` follows: the last of its series that was not
    corrected as not sent, or ''. An explicit `supersedes` must agree."""
    current = [v['id'] for v in state(rows).values() if v['kind'] == 'issue'
               and series(v) == series(row) and v['status'] != 'not sent']
    prior = current[-1] if current else ''
    if row['supersedes'] and row['supersedes'] != prior:
        raise ValueError(f"wrong predecessor: the issue before this one is {prior or 'none'}")
    return prior


def prepare(root, kind, *, doc, subject, files, party='', case_id='', thread='',
            rev='', type='', ref='', document_date='', received_date='', date='',
            backfilled=False, action='', due='', note='', answers='', supersedes='',
            also=()):
    """The complete immutable row, including its ID. Writes nothing."""
    _, direction, purpose = KINDS[kind]
    if direction == 'in' and date:
        raise ValueError('use received_date for incoming files')
    if kind == 'issue' and not date and not backfilled:
        date = datetime.now().date().isoformat()
    row = event(kind, doc=doc, subject=subject, files=files, party=party,
                case_id=case_id, thread=thread, rev=rev, type=type, ref=ref,
                document_date=document_date, received_date=received_date,
                date=received_date if direction == 'in' else date,
                backfilled=backfilled, dir=direction, purpose=purpose,
                status='current' if kind in ('issue', 'receipt') else 'recorded',
                event='issued' if kind == 'issue' else purpose or kind,
                action=action, due=due, note=note, answers=answers, supersedes=supersedes)
    if also:
        row['also'] = list(also)
    if kind == 'issue':
        row['supersedes'] = predecessor(load(root), row)
    return row


def record(root, kind, **fields):
    """Append one row for files that are already filed. Return it, with its ID."""
    rows = load(root)
    return append(root, rows, prepare(root, kind, **fields))


def change(root, target, **changes):
    return append(root, load(root), event('set', target=target, changes=changes))


def not_sent(root, target, source):
    rows = load(root)
    existing = state(rows).get(target, {}).get('correction')
    if existing:
        return next(row for row in rows if row['id'] == existing)
    return append(root, rows, event('not-sent', target=target, source=source))


def effects(rows):
    """Last write per field on a divergent branch, for conflict detection."""
    writes = {}
    for row in rows:
        rid = row['id']
        if row['kind'] == 'set':
            for field, value in row['changes'].items():
                writes[row['target'], field] = (rid, value)
        if row['kind'] == 'not-sent':
            writes[row['target'], 'status'] = (rid, 'not sent')
        if row['kind'] == 'issue':
            writes[series(row), 'issue'] = (rid, rid)
        if row.get('answers'):
            writes[row['answers'], 'action'] = (rid, rid)
        # Only receipts explicitly change a predecessor's status. For issues,
        # state() derives succession from the series after excluding corrections.
        if row['kind'] == 'receipt' and row.get('supersedes'):
            writes[row['supersedes'], 'status'] = (rid, rid)
    return writes


def replay(left, right, later=''):
    """Keep each input's order. Shared rows are anchors, not new events."""
    known = {}
    for row in left + right:
        rid = row['id']
        if json.dumps(known.setdefault(rid, row), sort_keys=True) != json.dumps(row, sort_keys=True):
            raise ValueError(f'{rid}: same ID with different content')
    # Only after comparing every occurrence, align distinct IDs in first-seen order.
    left_ids = dict.fromkeys(r['id'] for r in left)
    right_ids = dict.fromkeys(r['id'] for r in right)
    shared = left_ids.keys() & right_ids.keys()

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
    anchors, a = split(known[rid] for rid in left_ids)
    other, b = split(known[rid] for rid in right_ids)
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
        if any(v is not None and identity(r.get(k, '')) != identity(v) for k, v in filters.items()):
            continue
        if since and r['date'] < since or until and (not r['date'] or r['date'] > until):
            continue
        if past_due and not overdue(r):
            continue
        if identity(grep) not in identity(' '.join(map(str, r.values()))):
            continue
        matches.append(r)
    return sorted(matches, key=lambda r: (r['date'], r['id']))


def check(root):
    """Return findings; OVERDUE is an action reminder, not a filing error."""
    views = state(load(root)).values()
    findings, logged = competing_freezes(views), {}
    lines, present = hashes.load(root), {}
    known = hashes.history(lines)
    ruled = {(hashes.key(x['path']), x['sha256']) for x in lines if x['kind'] == 'ruling'}
    for row in views:
        for item in row.get('also', []):
            name = item['path']
            entry = known.get(hashes.key(name))
            if name not in present:
                present[name] = hashes.sha256(root / name) if (root / name).is_file() else None
            if not present[name]:
                findings.append(f"{row['id']}: missing, filed before: {name}")
            elif not entry or present[name] not in (entry['first'], entry['accepted']) or (
                    item['sha256'] != entry['first']
                    and (hashes.key(name), item['sha256']) not in ruled):
                findings.append(f"{row['id']}: not as recorded, filed before: {item['path']}")
        for name in row['files']:
            try:
                check_file(root, name)
                logged.setdefault(file_key(name), set()).add(name)
            except ValueError as exc:
                findings.append(f"{row['id']}: {exc}")
        if overdue(row):
            findings.append(f"OVERDUE {row['id']} due {row['due']}")
    for zone in (*LOGS, layout.CONTRACT):
        for path in sorted((root / zone).rglob('*')):
            name = path.relative_to(root).as_posix()
            if not path.is_file() or not hashes.is_payload(name) or update_index.skipped(path.name):
                continue
            # On case-sensitive volumes a label variant may actually contain
            # a different file. Never let a matching label hide that payload.
            candidates = logged.get(file_key(name), ())
            if name not in candidates and not any(path.samefile(root / p) for p in candidates):
                findings.append(f'UNLOGGED {name}')
    return findings


def again(row):
    return [f"{a['path']} (filed before; now as {a['as']})" for a in row.get('also', [])]


def esc(value):
    return ' '.join(str(value).splitlines()).replace('|', '\\|')


def render(root, zone=None):
    views = state(load(root)).values()
    before_write(root, views)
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
            view = dict(row, files='; '.join(row['files'] + again(row)))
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
        with layout.one_look(root):
            row = change(root, **{k: v for k, v in args.items() if v is not None})
        print(row['id'])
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
                    for name in r['files'] + again(r):
                        print('  ', name)
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, KeyError, layout.StartupError) as error:
        sys.exit(str(error))
