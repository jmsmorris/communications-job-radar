#!/usr/bin/env python3
"""Mandatory daily check of Comms Jobs Canada (https://jobs.commsjobscanada.com).

Reads the board's public JSON list (/api/opportunities) with curl, prints the open full-time
candidates for Toronto/GTA, Hamilton, Ontario, Canada-wide and remote work, and writes the full list to
/tmp/commsjobs.json. Only after the list was fetched and parsed does it log the board as read:
  python3 scripts/check_coverage.py add jobboard commsjobs ok
so the publish gate in check_coverage.py cannot be met without a real read.

  python3 scripts/commsjobs.py          # candidates only (type Job; open today or later)
  python3 scripts/commsjobs.py --all    # every open listing, any type or region

Each listing carries `source` (the original posting link, often an ATS or an aggregator) and
`verified` (the date the editors last checked it). Treat the list as leads: open the source, find the
employer's own application page, then apply the Selection gate, dedupe and verification rules as usual.
Never copy its text into the feed; use only the public posting facts.
"""
import json, os, subprocess, sys
from datetime import datetime
from zoneinfo import ZoneInfo

URL = 'https://jobs.commsjobscanada.com/api/opportunities'
GTA = ('toronto', 'hamilton', 'mississauga', 'brampton', 'oakville', 'burlington', 'markham', 'vaughan',
       'richmond hill', 'pickering', 'ajax', 'oshawa', 'whitby', 'etobicoke', 'scarborough', 'north york',
       'ancaster', 'dundas', 'stoney creek', 'waterdown', 'grimsby', 'milton', 'durham', 'peel', 'halton', 'gta')


def fetch():
    r = subprocess.run(['curl', '-sL', '-m', '60', '-A', 'Mozilla/5.0', '-w', '\n%{http_code}', URL],
                       capture_output=True, text=True)
    body, _, code = r.stdout.rpartition('\n')
    if r.returncode != 0 or code != '200':
        sys.exit('COMMSJOBS FAILED: HTTP %s (curl exit %d); not logged. Retry once, then WebSearch '
                 '`site:jobs.commsjobscanada.com communications` and log it as "search" only if that finds listings.'
                 % (code, r.returncode))
    try:
        data = json.loads(body)
    except ValueError:
        sys.exit('COMMSJOBS FAILED: the response was not JSON; not logged.')
    if not isinstance(data, list) or not data or not all(isinstance(x, dict) and x.get('title') for x in data):
        sys.exit('COMMSJOBS FAILED: unexpected or empty list; not logged.')
    return data


def main():
    show_all = '--all' in sys.argv
    data = fetch()
    today = datetime.now(ZoneInfo('America/Toronto')).strftime('%Y-%m-%d')
    json.dump(data, open('/tmp/commsjobs.json', 'w'), ensure_ascii=False)
    live = [x for x in data if x.get('status', 'Published') == 'Published' and (not x.get('closing') or x['closing'] >= today)]
    cands, skipped = [], {}
    for x in live:
        loc = (x.get('location') or '').lower()
        near = any(k in loc for k in GTA) or x.get('region') in ('Ontario', 'Canada-wide') or x.get('arrangement') == 'Remote'
        if not show_all:
            if x.get('type') != 'Job':
                skipped[x.get('type') or 'Other'] = skipped.get(x.get('type') or 'Other', 0) + 1
                continue
            if not near:
                skipped['outside region'] = skipped.get('outside region', 0) + 1
                continue
        cands.append(x)
    cands.sort(key=lambda x: (x.get('verified') or '', x.get('publishedOn') or ''), reverse=True)
    print('COMMSJOBS %s: %d listings, %d open today, %d shown%s' % (today, len(data), len(live), len(cands),
          '' if show_all else ' (skipped: ' + ', '.join('%s %d' % kv for kv in sorted(skipped.items())) + ')'))
    for x in cands:
        print(' | '.join([x.get('organization') or '?', x.get('title') or '?', x.get('location') or '?',
                           x.get('arrangement') or '?', x.get('type') or '?', x.get('salary') or 'no pay stated',
                           'closes ' + (x.get('closing') or 'n/a'), 'checked ' + (x.get('verified') or 'n/a'),
                           x.get('source') or ''])[:420])
    here = os.path.dirname(os.path.abspath(__file__))
    subprocess.run([sys.executable, os.path.join(here, 'check_coverage.py'), 'add', 'jobboard', 'commsjobs', 'ok'], check=True)
    print('logged: jobboard commsjobs ok')


if __name__ == '__main__':
    main()
