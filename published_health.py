"""Post-publication freshness proof, then a private external dead-man heartbeat.
Never treats an HTTP200 or a workflow-dispatch204 as proof of fresh quotes.
The proof covers the pipeline: this run collected and its files were published.
Local-source quietness is reported through source_state() and a workflow warning;
an old but displayable price is never treated as fresh, and an unusable one still
fails closed.
"""
import json, math, os, time
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from pathlib import Path

BASE = 'https://ahmedmah1989.github.io/gold-board/data/'

SOURCE_DISPLAY_LIMIT = 86400  # Board display rule: readings older than 24h are shown as unavailable.

def recent(value, now, seconds=600):
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if t.tzinfo is None: return False
        return -120 <= (now-t).total_seconds() <= seconds
    except (TypeError, ValueError, AttributeError): return False

def source_state(local, now):
    """'fresh': the source published inside the 600 second freshness window.
    'quiet': the source's last published price is older than that but still inside the
    board's 24 hour display rule, so it is shown as the last published price.
    None: the observation cannot be represented at all (unavailable, unparsable time,
    future time, older than 24 hours, or invalid prices)."""
    if local.get('status') != 'available': return None
    value = local.get('sourceTime')
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if t.tzinfo is None: return None
        age = (now - t).total_seconds()
    except (TypeError, ValueError, AttributeError): return None
    if age < -120 or age > SOURCE_DISPLAY_LIMIT: return None
    for karat in ('21', '24'):
        p = local.get(karat, {})
        if not all(isinstance(p.get(k), (float,int)) and not isinstance(p[k],bool) and math.isfinite(p[k]) and p[k]>0 for k in ('buy','sell')): return None
        if p['buy'] > p['sell']: return None
    return 'fresh' if age <= 600 else 'quiet'

BACKUP_AGE = 3600  # Same rule as the site (dahabology quote-state.js localQuote): backup shown only when checked within 1 hour.

def backup_state(quotes, now):
    """'backup' when iSagha is available but older than the 24-hour display rule (a long weekend or
    holiday hold) and the site would show Dahab Zaman's fresh sell price instead. None otherwise.
    Mirrors dahabology's localQuote(): fresh within 1 hour, positive 21k and 24k sell, 24k = 21k*24/21 within 0.5%."""
    local = quotes.get('sources', {}).get('isagha', {})
    if local.get('status') != 'available': return None
    try:
        t = datetime.fromisoformat(local.get('sourceTime').replace('Z', '+00:00'))
        if t.tzinfo is None or (now - t).total_seconds() <= SOURCE_DISPLAY_LIMIT: return None
    except (TypeError, ValueError, AttributeError): return None
    d = quotes.get('crosschecks', {}).get('dahabzaman') or {}
    if d.get('status') != 'available': return None
    try:
        bt = datetime.fromisoformat(d.get('sourceTime').replace('Z', '+00:00'))
        if bt.tzinfo is None: return None
        age = (now - bt).total_seconds()
    except (TypeError, ValueError, AttributeError): return None
    if not -120 <= age <= BACKUP_AGE: return None
    s21, s24 = (d.get(k, {}).get('sell') for k in ('21', '24'))
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 for v in (s21, s24)): return None
    if abs(s24/(s21*24/21) - 1) > 0.005: return None
    return 'backup'

def generated_at_least(published, expected):
    """True when the published generation time is the expected run's own or a later one.
    A newer published generation means a subsequent run superseded this one's commit
    (its Pages build is cancelled when a newer push lands first); that still proves the
    publication pipeline is alive, while an older one is this run not yet published."""
    try:
        pub = datetime.fromisoformat(published.replace('Z', '+00:00'))
        want = datetime.fromisoformat(expected.replace('Z', '+00:00'))
        if pub.tzinfo is None or want.tzinfo is None: return False
        return pub >= want
    except (TypeError, ValueError, AttributeError): return False

def validate(quotes, offers, now, expected=None):
    # Proves a collection at or after this run's was published. Source quietness never
    # fails the pipeline proof here; it is reported by source_state() and surfaced as a
    # warning. Every other leg (recency of all timestamps, prices, offers) is unchanged.
    if not recent(quotes.get('generatedAt'), now): return False
    if expected and not generated_at_least(quotes.get('generatedAt'), expected): return False
    if not recent(offers.get('checkedAt'), now): return False
    local = quotes.get('sources', {}).get('isagha', {})
    if source_state(local, now) is None and backup_state(quotes, now) is None: return False
    if not recent(local.get('fetchedAt'), now): return False
    return isinstance(offers.get('offers'), list) and bool(offers['offers'])

def get_json(name):
    # Public Pages read, no account cookies or private response data.
    url = BASE + name + '?freshness=' + str(int(time.time()))
    with urlopen(Request(url, headers={'Cache-Control':'no-cache', 'User-Agent':'Dahabology-Freshness/1.0'}), timeout=20) as r:
        return json.load(r)

def ping(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname != 'hc-ping.com' or parsed.query or parsed.fragment:
        raise ValueError('Invalid heartbeat destination')
    with urlopen(Request(url, data=b'', method='POST'), timeout=15) as r:
        if not 200 <= r.status < 300: raise ValueError('Heartbeat rejected')

POLL_SECONDS = 20

def wait_for_publication(fetch, check, expected, now=lambda: datetime.now(timezone.utc), sleep=time.sleep, window=600, poll=POLL_SECONDS):
    """Poll until the published files prove a fresh run or the wall-clock window closes.
    The window is the same 600 seconds validate() allows for every timestamp, measured from the
    expected generation time, so waiting longer never accepts data older than that limit."""
    try: start = datetime.fromisoformat(expected.replace('Z', '+00:00'))
    except (AttributeError, ValueError): return False
    if start.tzinfo is None: return False
    while True:
        current = now()
        try:
            if check(fetch('quotes.json'), fetch('offers.json'), current, expected): return True
        except Exception:
            pass  # Never include private heartbeat URLs in workflow errors.
        if (current - start).total_seconds() + poll > window: return False
        sleep(poll)

def main():
    destination = os.environ.get('FRESHNESS_HEARTBEAT_URL', '')
    if not destination:
        print('Freshness heartbeat not configured; no external monitor was signaled.')
        return
    expected = os.environ.get('EXPECTED_GENERATED_AT') or json.loads(Path('data/quotes.json').read_text())['generatedAt']
    quiet_reported = []
    def check(quotes, offers, at, exp):
        if not validate(quotes, offers, at, exp): return False
        local = quotes.get('sources', {}).get('isagha', {})
        if source_state(local, at) is None and not quiet_reported:
            quiet_reported.append(True)
            print('::warning::iSagha price is older than 24 hours (last ' + str(local.get('sourceTime'))
                  + '). The site shows the fresh Dahab Zaman backup sell price, so the pipeline is accepted.')
        if source_state(local, at) == 'quiet' and not quiet_reported:
            quiet_reported.append(True)
            print('::warning::Local source is quiet: last published price time '
                  + str(local.get('sourceTime'))
                  + '. Accepted under the 24-hour display rule as the last published price, not as a fresh quote.')
        return True
    if wait_for_publication(get_json, check, expected):
        ping(destination)
        print('Published primary quote freshness verified; external heartbeat accepted.')
        return
    print('Published freshness could not be proved within the 10 minute wall-clock limit; no success heartbeat sent.')
    raise SystemExit(1)

if __name__ == '__main__': main()
