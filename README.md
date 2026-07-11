# cronlint

cronlint parses crontab files, validates each field, and reports schedules that overlap inside a configurable inspection window. It is intended for pre-deployment checks and for documenting operational assumptions about cron timing.

## Quick start

Run the linter against a file:

```sh
python -m cronlint crontab.txt --window 60
```

To persist findings in SQLite:

```sh
python -m cronlint crontab.txt --window 60 --db cronlint.sqlite
```

## Command reference

| Flag | Argument | Default | Effect |
| --- | --- | --- | --- |
| `--window` | minutes | `60` | Minutes from now to inspect for overlaps. Accepted range: `1..1440`. |
| `--db` | path | none | Store the run and findings in a SQLite database. |
| `--json` | none | off | Print the report as JSON instead of the human summary. |

Exit codes:

| Code | Meaning |
| --- | --- |
| `0` | No invalid fields and no overlaps found. |
| `1` | At least one invalid field or overlap was reported. |
| `2` | The input file could not be read or an argument was invalid. |

## Sample input

```cron
# every minute
* * * * * /usr/local/bin/healthcheck

# every two minutes
*/2 * * * * /usr/local/bin/cache-warm
```

## Sample output

```text
cronlint: 2 schedules parsed
invalid fields: 0
overlaps: 1
  line 1 overlaps line 2 at 2025-01-01T00:00
```

With `--json`, the same report is emitted as an object with `lines`, `findings`, and `overlaps` keys. Each overlap records the two source line numbers and the first matching minute in the window.

## Field validation

Minute and hour accept `0..59` and `0..23`. Day of month accepts `1..31`; month accepts `1..12`; weekday accepts `0..7`, where both `0` and `7` mean Sunday. Lists, ranges, and `/step` forms are supported.

## Development

```sh
python -m unittest discover -s tests -v
python -m py_compile cronlint.py
```

The SQLite schema is created on demand. A run row stores the source path, inspection window, timestamp, and parsed line count; finding rows reference the run and record either an invalid field or an overlap.
