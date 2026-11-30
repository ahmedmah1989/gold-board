"""Write the public feed the website reads: data/site/*.json.

Owner rule: nothing the public site loads may say where a price came from.
The feed keeps only the numbers, times and statuses the site needs, under
neutral keys, and drops every URL, provider name, note and free-text reason.
A final scan refuses to write a file that still names a source.
"""
import json
import pathlib
import re

DATA = pathlib.Path('data')
OUT = DATA / 'site'

# Neutral key -> raw source key in data/quotes.json.
QUOTE_KEYS = {'local': 'isagha', 'local_silver': 'isagha_silver', 'fx': 'cbe', 'gold': 'gold'}
QUOTE_FIELDS = {'status', 'sourceTime', 'sourceTimeKind', 'fetchedAt', 'quoteType', 'quoteDate', 'quoteDateKind',
                'currency', 'unit', 'buy', 'sell', 'grades', '24', '21', '18'}
OFFER_FIELDS = {'name', 'kind', 'weight', 'karat', 'productId', 'store', 'brand', 'listedPrice', 'goldAmount',
                'makingAndVAT', 'declaredMakingCharge', 'buybackPrice', 'cashback', 'priceKind', 'taxIncluded',
                'manufacturingIncluded', 'stampIncluded', 'shippingIncluded', 'sourceTime', 'inStock', 'eligible',
                'identityVerified', 'status', 'checkedAt', 'previousCheckedAt', 'previousPrice'}

FORBIDDEN = re.compile(
    r'isagha|i-sagha|صاغة|صاغه|dahab ?zaman|dahabzaman|دهب زمان|ذهب زمان|goldtimo|gold ?timo|تيمو|'
    r'gold-?api|banque ?misr|banquemisr|بنك|cbe\b|cbe\.org|nbe\b|nbe\.com|المركزي|currency-api|jsdelivr|https?://',
    re.I)


def load(name):
    p = DATA / name
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else None


def pick(d, fields):
    return {k: v for k, v in d.items() if k in fields} if isinstance(d, dict) else None


def quotes(raw):
    src = raw.get('sources') or {}
    out = {'schemaVersion': raw.get('schemaVersion'), 'generatedAt': raw.get('generatedAt'), 'sources': {}}
    for key, rawkey in QUOTE_KEYS.items():
        q = pick(src.get(rawkey), QUOTE_FIELDS)
        if q is not None:
            out['sources'][key] = q
    b = (raw.get('crosschecks') or {}).get('dahabzaman')
    if isinstance(b, dict):
        out['backup'] = {k: v for k, v in pick(b, QUOTE_FIELDS).items() if k not in ('buy',)}
        for k in ('21', '24'):
            if isinstance(out['backup'].get(k), dict):
                out['backup'][k] = pick(out['backup'][k], {'sell'})
    return out


# Stores in the product comparison. 'alias' shows "محل 1", "محل 2"... instead of the real names,
# because some of these stores are also where market prices are read. 'names' shows real names.
STORE_NAMES = 'alias'
STORE_ALIAS = {'الجلا جولد': 'محل 1', 'BTC': 'محل 2', 'دهب زمان': 'محل 3', 'آل حسن': 'محل 4'}


def store_name(s, known=None):
    # "Shop via <feed>" -> "Shop": the part after "عبر" names where the price was read.
    name = re.sub(r'\s*عبر\s+.+$', '', str(s or '')).strip()
    if STORE_NAMES != 'alias':
        return name
    if name not in STORE_ALIAS:
        extra = sorted(n for n in (known or ()) if n not in STORE_ALIAS)
        return 'محل ' + str(len(STORE_ALIAS) + 1 + (extra.index(name) if name in extra else len(extra)))
    return STORE_ALIAS[name]


def offers(raw):
    out = {k: raw.get(k) for k in ('schemaVersion', 'catalogVersion', 'checkedAt', 'catalog')}
    out['offers'] = []
    known = {re.sub(r'\s*عبر\s+.+$', '', str(o.get('store') or '')).strip() for o in raw.get('offers') or []}
    for o in raw.get('offers') or []:
        o = {k: v for k, v in o.items() if k in OFFER_FIELDS and not (STORE_NAMES == 'alias' and k == 'brand')}
        o['store'] = store_name(o.get('store'), known)
        out['offers'].append(o)
    return out


def local_history(raw):
    return {'schemaVersion': raw.get('schemaVersion'), 'days': raw.get('days') or []}


def history(raw):
    out = {k: raw.get(k) for k in ('schemaVersion', 'collectorVersion', 'checkedDate', 'checkedAt', 'kind')}
    prof = raw.get('profile')
    if isinstance(prof, dict):
        out['profile'] = {k: v for k, v in prof.items() if k != 'calendar'}
    out['points'] = [{k: v for k, v in p.items() if k != 'url'} for p in raw.get('points') or []]
    return out


def alert_state(raw):
    return raw


BUILDERS = {'quotes.json': quotes, 'offers.json': offers, 'local-history.json': local_history,
            'history.json': history, 'alert-state.json': alert_state}


def check(name, text):
    m = FORBIDDEN.search(text)
    if m:
        raise SystemExit(f'public feed {name} still names a source: {m.group(0)!r}')


def build():
    files = {}
    for name, fn in BUILDERS.items():
        raw = load(name)
        if raw is None:
            continue
        text = json.dumps(fn(raw), ensure_ascii=False, separators=(',', ':'))
        check(name, text)
        files[name] = text
    return files


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, text in build().items():
        (OUT / name).write_text(text + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
