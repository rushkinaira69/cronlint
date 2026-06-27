import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path

import cronlint


class ExpandFieldTests(unittest.TestCase):
    def test_step(self):
        self.assertEqual(cronlint.expand_field('*/15', 0, 59, 'minute'), {0, 15, 30, 45})

    def test_list_and_range(self):
        self.assertEqual(cronlint.expand_field('1,3-5', 0, 59, 'minute'), {1, 3, 4, 5})

    def test_invalid_value(self):
        with self.assertRaises(ValueError):
            cronlint.expand_field('61', 0, 59, 'minute')

    def test_weekday_normalizes_sunday(self):
        line = cronlint.CronLine(1, '0', '0', '*', '*', '7', 'run')
        self.assertEqual(cronlint.expanded_schedule(line)['weekday'], {0})


class LintTests(unittest.TestCase):
    def test_invalid_field_reported(self):
        report = cronlint.lint_text('61 * * * * echo hi', window=10)
        self.assertEqual(len(report['findings']), 1)
        self.assertEqual(report['findings'][0]['line_no'], 1)

    def test_overlap_within_window(self):
        text = '''* * * * * echo a
*/2 * * * * echo b'''
        report = cronlint.lint_text(text, window=5, start=datetime(2024, 1, 1, 0, 0))
        self.assertEqual(len(report['overlaps']), 1)
        self.assertEqual(report['overlaps'][0]['line_a'], 1)

    def test_no_overlap_outside_window(self):
        text = '''0 0 * * * echo a
30 0 * * * echo b'''
        report = cronlint.lint_text(text, window=10, start=datetime(2024, 1, 1, 0, 0))
        self.assertEqual(report['overlaps'], [])

    def test_comment_and_short_line(self):
        report = cronlint.lint_text('''# comment
* * * *''', window=5)
        self.assertEqual(report['lines'], 0)
        self.assertEqual(len(report['findings']), 1)


class StoreTests(unittest.TestCase):
    def test_store_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'cronlint.sqlite'
            report = cronlint.lint_text('61 * * * * echo hi', window=10)
            cronlint.store_report(db_path, 'sample.txt', report, 10)
            connection = sqlite3.connect(db_path)
            try:
                count = connection.execute('SELECT COUNT(*) FROM findings').fetchone()[0]
            finally:
                connection.close()
            self.assertEqual(count, 1)


class MainTests(unittest.TestCase):
    def test_json_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'crontab.txt'
            path.write_text('61 * * * * echo hi', encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                code = cronlint.main([str(path), '--window', '10', '--json'])
            self.assertEqual(code, 1)
            payload = json.loads(output.getvalue())
            self.assertEqual(payload['findings'][0]['line_no'], 1)

    def test_clean_file_exits_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'crontab.txt'
            path.write_text('0 0 * * * echo hi', encoding='utf-8')
            output = StringIO()
            with redirect_stdout(output):
                code = cronlint.main([str(path), '--window', '10'])
            self.assertEqual(code, 0)
