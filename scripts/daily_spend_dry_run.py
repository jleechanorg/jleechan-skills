#!/usr/bin/env python3
"""Render synthetic budget fixtures without delivering or logging report content."""
import argparse
import json
from pathlib import Path

from month_forecast import flag_line, forecast, render_email


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=('over', 'on-track'), required=True)
    args = parser.parse_args()
    fixture = Path(__file__).resolve().parents[1] / 'tests' / 'daily_spend_synthetic.json'
    try:
        data = json.loads(fixture.read_text(encoding='utf-8'))[args.scenario]
        result = forecast(data)
        subject, plain, html = render_email(result, data)
        would_text = flag_line(result).startswith('FLAG: OVER')
        if not subject or not plain or not html or (would_text != (args.scenario == 'over')):
            raise ValueError('invalid synthetic result')
    except (OSError, KeyError, TypeError, ValueError):
        print('daily-spend dry-run: failed')
        return 1
    print('daily-spend dry-run: render ok; email=simulated; over-target-text=' +
          ('simulated' if would_text else 'skipped'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
