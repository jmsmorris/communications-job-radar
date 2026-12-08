#!/usr/bin/env python3
"""Mandatory daily check of Comms Jobs Canada (https://jobs.commsjobscanada.com).

Reads the board's public JSON list (/api/opportunities) with curl (the site sits behind Cloudflare, which
sometimes answers curl with HTTP 403 "Just a moment..."; the script then retries with the pre-installed
Chromium, which passes that challenge), prints the open full-time
candidates (every type except contract, term, part-time, volunteer, board and similar) for Toronto/GTA, Hamilton, Ontario, Canada-wide and remote work, and writes the full list to
/tmp/commsjobs.json. Only after the list was fetched and parsed does it log the board as read:
  python3 scripts/check_coverage.py add jobboard commsjobs ok
so the publish gate in check_coverage.py cannot be met without a real read.

  python3 scripts/commsjobs.py          # open full-time candidates for your regions
  python3 scripts/commsjobs.py --all    # every open listing, any type or region
  python3 scripts/commsjobs.py --browser  # skip curl and use the browser route (for testing)

Each listing carries `source` (the original posting link, often an ATS or an aggregator) and
`verified` (the date the editors last checked it). Treat the list as leads: open the source, find the
employer's own application page, then apply the Selection gate, dedupe and verification rules as usual.
Never copy its text into the feed; use only the public posting facts.
"""
import json, os, re, signal, subprocess, sys, tempfile
from datetime import datetime
from zoneinfo import ZoneInfo

signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # piping the output into head/grep must not kill the script
NOT_FULL_TIME = re.compile(r'contract|term|part|volunteer|board|intern|temporar|seasonal|casual|freelance|co-?op', re.I)
URL = os.environ.get('COMMSJOBS_URL', 'https://jobs.commsjobscanada.com/api/opportunities')
LOG = os.environ.get('COV_LOG', '/tmp/cov.log')
GTA = ('toronto', 'hamilton', 'mississauga', 'brampton', 'oakville', 'burlington', 'markham', 'vaughan',
       'richmond hill', 'pickering', 'ajax', 'oshawa', 'whitby', 'etobicoke', 'scarborough', 'north york',
       'ancaster', 'dundas', 'stoney creek', 'waterdown', 'grimsby', 'milton', 'durham', 'peel', 'halton', 'gta')


BROWSER_JS = r"""
const { chromium } = require('playwright');
(async () => {
  const api = new URL(process.argv[2]);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 1280, height: 900 } });
  let out = { status: 0, body: '' };
  try {
    await p.goto(api.origin + '/', { waitUntil: 'domcontentloaded', timeout: 60000 });
    for (let i = 0; i < 20 && /just a moment/i.test(await p.title()); i++) await p.waitForTimeout(1500);
    await p.waitForTimeout(1500);
    out = await p.evaluate(async path => { const r = await fetch(path, { cache: 'no-store' }); return { status: r.status, body: await r.text() }; }, api.pathname + api.search);
  } catch (e) { out = { status: 0, body: String(e).slice(0, 200) }; }
  await b.close();
  process.stdout.write(JSON.stringify(out));
})();
"""


def parse(body):
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if isinstance(data, list) and data and all(isinstance(x, dict) and x.get('title') for x in data):
        return data
    return None


def via_curl():
    r = subprocess.run(['curl', '-sL', '-m', '60', '-A', 'Mozilla/5.0', '-w', '\n%{http_code}', URL],
                       capture_output=True, text=True)
    body, _, code = r.stdout.rpartition('\n')
    return parse(body) if code == '200' else None, 'curl HTTP %s' % code


def via_browser():
    # Real Chromium (pre-installed; nothing is installed here) passes Cloudflare's JavaScript challenge
    # that plain curl gets as HTTP 403 "Just a moment...".
    with tempfile.NamedTemporaryFile('w', suffix='.js', delete=False) as f:
        f.write(BROWSER_JS)
    try:
        r = subprocess.run(['node', f.name, URL], capture_output=True, text=True, timeout=150)
        res = json.loads(r.stdout) if r.stdout.strip() else {'status': 0, 'body': r.stderr[:200]}
    except Exception as e:  # node missing, timeout, bad output
        res = {'status': 0, 'body': str(e)[:200]}
    finally:
        os.unlink(f.name)
    return (parse(res.get('body', '')) if res.get('status') == 200 else None), 'browser HTTP %s' % res.get('status')


def fetch():
    notes = []
    if '--browser' not in sys.argv:
        data, note = via_curl()
        if data:
            return data, 'curl'
        notes.append(note)
    data, note = via_browser()
    if data:
        return data, 'browser fallback' + (' (curl: %s)' % notes[0] if notes else '')
    notes.append(note)
    # Both routes failed: record it so check_coverage.py may accept a waiver for this one board.
    with open(LOG, 'a') as f:
        f.write(json.dumps({'type': 'jobboard', 'name': 'commsjobs', 'result': 'blocked', 'ats': False,
                            'note': 'curl and browser both failed'}) + '\n')
    sys.exit('COMMSJOBS FAILED on both routes (%s); NOT logged as read. Comms Jobs Canada is mandatory: report this at '
             'the TOP of the run summary. Only now may `check_coverage.py check --waive "<reason>"` cover this one board.'
             % '; '.join(notes))


def main():
    show_all = '--all' in sys.argv
    data, how = fetch()
    here = os.path.dirname(os.path.abspath(__file__))
    subprocess.run([sys.executable, os.path.join(here, 'check_coverage.py'), 'add', 'jobboard', 'commsjobs', 'ok'], check=True)
    today = datetime.now(ZoneInfo('America/Toronto')).strftime('%Y-%m-%d')
    json.dump(data, open('/tmp/commsjobs.json', 'w'), ensure_ascii=False)
    live = [x for x in data if x.get('status', 'Published') == 'Published' and (not x.get('closing') or x['closing'] >= today)]
    cands, skipped = [], {}
    for x in live:
        loc = (x.get('location') or '').lower()
        near = any(k in loc for k in GTA) or x.get('region') in ('Ontario', 'Canada-wide') or x.get('arrangement') == 'Remote'
        if not show_all:
            if NOT_FULL_TIME.search(x.get('type') or ''):
                skipped[x.get('type') or 'Other'] = skipped.get(x.get('type') or 'Other', 0) + 1
                continue
            if not near:
                skipped['outside region'] = skipped.get('outside region', 0) + 1
                continue
        cands.append(x)
    cands.sort(key=lambda x: (x.get('verified') or '', x.get('publishedOn') or ''), reverse=True)
    print('COMMSJOBS %s (read via %s): %d listings, %d open today, %d shown%s' % (today, how, len(data), len(live), len(cands),
          '' if show_all else ' (skipped: ' + ', '.join('%s %d' % kv for kv in sorted(skipped.items())) + ')'))
    for x in cands:
        print(' | '.join([x.get('organization') or '?', x.get('title') or '?', x.get('location') or '?',
                           x.get('arrangement') or '?', x.get('type') or '?', x.get('salary') or 'no pay stated',
                           'closes ' + (x.get('closing') or 'n/a'), 'checked ' + (x.get('verified') or 'n/a'),
                           x.get('source') or ''])[:420])
    print('logged: jobboard commsjobs ok')


if __name__ == '__main__':
    main()
