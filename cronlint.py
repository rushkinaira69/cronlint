#!/usr/bin/env python3
'''Crontab linter for invalid fields and overlapping schedules.'''

from __future__ import annotations

import argparse
import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

FIELD_RANGES = {
    'minute': (0, 59),
    'hour': (0, 23),
    'day': (1, 31),
    'month': (1, 12),
    'weekday': (0, 7),
}
STEP_RE = re.compile(r'^(.+)/([0-9]+)$')


@dataclass(frozen=True)
class CronLine:
    line_no: int
    minute: str
    hour: str
    day: str
    month: str
    weekday: str
    command: str


@dataclass(frozen=True)
class Finding:
    kind: str
    line_no: int
    message: str


def _parse_int(text: str, low: int, high: int, label: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise ValueError(f'{label} is not an integer: {text!r}') from exc
    if not low <= value <= high:
        raise ValueError(f'{label} value {value} outside {low}..{high}')
    return value


def expand_field(token: str, low: int, high: int, label: str) -> set[int]:
    token = token.strip()
    if not token:
        raise ValueError(f'{label} is empty')
    values: set[int] = set()
    for part in token.split(','):
        if not part:
            raise ValueError(f'{label} contains an empty list item')
        step = 1
        match = STEP_RE.match(part)
        if match:
            part = match.group(1)
            step = int(match.group(2))
            if step <= 0:
                raise ValueError(f'{label} step must be positive')
        if part == '*':
            start, end = low, high
        elif '-' in part:
            left, right = part.split('-', 1)
            start = _parse_int(left, low, high, label)
            end = _parse_int(right, low, high, label)
            if start > end:
                raise ValueError(f'{label} range is descending: {part!r}')
        else:
            start = _parse_int(part, low, high, label)
            end = start
        values.update(range(start, end + 1, step))
    return values


def parse_line(raw: str, line_no: int) -> tuple[CronLine | None, list[Finding]]:
    stripped = raw.strip()
    if not stripped or stripped.startswith('#'):
        return None, []
    parts = stripped.split()
    if len(parts) < 6:
        return None, [Finding('invalid', line_no, 'expected five fields and a command')]
    line = CronLine(line_no, parts[0], parts[1], parts[2], parts[3], parts[4], ' '.join(parts[5:]))
    findings: list[Finding] = []
    for name, token in zip(FIELD_RANGES, parts[:5]):
        low, high = FIELD_RANGES[name]
        try:
            expand_field(token, low, high, name)
        except ValueError as exc:
            findings.append(Finding('invalid', line_no, str(exc)))
    return line, findings


def expanded_schedule(line: CronLine) -> dict[str, set[int]]:
    schedule: dict[str, set[int]] = {}
    for name, token in zip(FIELD_RANGES, (line.minute, line.hour, line.day, line.month, line.weekday)):
        low, high = FIELD_RANGES[name]
        values = expand_field(token, low, high, name)
        if name == 'weekday':
            values = {0 if value == 7 else value for value in values}
        schedule[name] = values
    return schedule


def _matches(line: CronLine, values: dict[str, set[int]], moment: datetime) -> bool:
    cron_dow = moment.isoweekday() % 7
    if moment.minute not in values['minute']:
        return False
    if moment.hour not in values['hour']:
        return False
    if moment.month not in values['month']:
        return False
    day_ok = moment.day in values['day']
    dow_ok = cron_dow in values['weekday']
    dom_restricted = line.day not in ('*', '*/1')
    dow_restricted = line.weekday not in ('*', '*/1')
    if dom_restricted and dow_restricted:
        return day_ok or dow_ok
    return day_ok and dow_ok


def find_overlaps(lines: list[CronLine], window: int, start: datetime | None = None) -> list[dict[str, object]]:
    if window < 1:
        raise ValueError('window must be positive')
    begin = (start or datetime.now()).replace(second=0, microsecond=0)
    parsed: list[tuple[CronLine, dict[str, set[int]]]] = []
    for line in lines:
        try:
            parsed.append((line, expanded_schedule(line)))
        except ValueError:
            continue
    overlaps: list[dict[str, object]] = []
    for index, (left, left_values) in enumerate(parsed):
        for right, right_values in parsed[index + 1:]:
            first_hit = None
            for offset in range(window):
                moment = begin + timedelta(minutes=offset)
                if _matches(left, left_values, moment) and _matches(right, right_values, moment):
                    first_hit = moment
                    break
            if first_hit is not None:
                overlaps.append(
                    {
                        'line_a': left.line_no,
                        'line_b': right.line_no,
                        'first_hit': first_hit.isoformat(timespec='minutes'),
                    }
                )
    return overlaps


def lint_text(text: str, window: int = 60, start: datetime | None = None) -> dict[str, object]:
    lines: list[CronLine] = []
    findings: list[Finding] = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line, issues = parse_line(raw, line_no)
        findings.extend(issues)
        if line is not None:
            lines.append(line)
    return {
        'lines': len(lines),
        'findings': [finding.__dict__ for finding in findings],
        'overlaps': find_overlaps(lines, window, start),
    }


def store_report(db_path: Path, source: str, report: dict[str, object], window: int = 60) -> None:
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            'CREATE TABLE IF NOT EXISTS runs ('
            'id INTEGER PRIMARY KEY, source TEXT NOT NULL, created_at TEXT NOT NULL, '
            'window_minutes INTEGER NOT NULL, line_count INTEGER NOT NULL)'
        )
        connection.execute(
            'CREATE TABLE IF NOT EXISTS findings ('
            'id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL, kind TEXT NOT NULL, '
            'line_no INTEGER NOT NULL, message TEXT NOT NULL, '
            'FOREIGN KEY(run_id) REFERENCES runs(id))'
        )
        cursor = connection.execute(
            'INSERT INTO runs(source, created_at, window_minutes, line_count) VALUES (?, ?, ?, ?)',
            (source, datetime.now().isoformat(timespec='seconds'), window, report['lines']),
        )
        run_id = cursor.lastrowid
        for finding in report['findings']:
            connection.execute(
                'INSERT INTO findings(run_id, kind, line_no, message) VALUES (?, ?, ?, ?)',
                (run_id, finding['kind'], finding['line_no'], finding['message']),
            )
        for overlap in report['overlaps']:
            connection.execute(
                'INSERT INTO findings(run_id, kind, line_no, message) VALUES (?, ?, ?, ?)',
                (
                    run_id,
                    'overlap',
                    overlap['line_a'],
                    'overlaps line {0} at {1}'.format(overlap['line_b'], overlap['first_hit']),
                ),
            )
        connection.commit()
    finally:
        connection.close()


def print_human(report: dict[str, object]) -> None:
    print('cronlint: {0} schedules parsed'.format(report['lines']))
    print('invalid fields: {0}'.format(len(report['findings'])))
    for finding in report['findings']:
        print('  line {0}: {1}'.format(finding['line_no'], finding['message']))
    print('overlaps: {0}'.format(len(report['overlaps'])))
    for overlap in report['overlaps']:
        print('  line {0} overlaps line {1} at {2}'.format(overlap['line_a'], overlap['line_b'], overlap['first_hit']))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog='cronlint', description='Validate crontab fields and overlapping schedules.')
    parser.add_argument('crontab', type=Path, help='crontab file to inspect')
    parser.add_argument('--window', type=int, default=60, help='minutes to inspect for overlaps (default: 60)')
    parser.add_argument('--db', type=Path, help='SQLite database for persisting the report')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not 1 <= args.window <= 1440:
        parser.error('--window must be between 1 and 1440')
    try:
        text = args.crontab.read_text(encoding='utf-8')
    except OSError as exc:
        print('cronlint: {0}'.format(exc))
        return 2
    report = lint_text(text, args.window)
    if args.db:
        store_report(args.db, str(args.crontab), report, args.window)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_human(report)
    return 1 if report['findings'] or report['overlaps'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
