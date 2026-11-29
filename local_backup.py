"""Second local gram price from Dahab Zaman (owner decision 2026-11-29).

Runs after store_offers.py. Dahab Zaman lists BTC gold pounds and 1-gram bars at the plain gram price, with its
making charge declared separately, so listed price / weight is its gram sell price. This adds
crosschecks.dahabzaman to data/quotes.json. iSagha stays the source; the website uses this only when iSagha is
unusable or left behind by the market, and notify_telegram.py alerts when the two disagree.
Sell side only: the page does not publish a price for buying gold back.
"""
import json, math
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE = 'دهب زمان'
COINS21 = {'quarter': 2, 'half': 4, 'pound': 8}
BAR24 = ('bar1', 1)
MAX_AGE = 900           # offers must come from this run (seconds)
AGREE = 0.002           # every coin must give the same gram price within 0.2%
PURITY = 0.005          # 24k bar vs 21k coins x 24/21 within 0.5%


def _when(value):
    t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('timezone')
    return t


def _gram(offer, weight, now):
    if offer.get('status') != 'observed' or offer.get('identityVerified') is not True:
        return None
    price = offer.get('listedPrice')
    if type(price) not in (int, float) or not math.isfinite(price) or price <= 0:
        return None
    age = (now - _when(offer['checkedAt'])).total_seconds()
    if not -120 <= age <= MAX_AGE:
        return None
    return price / weight


def backup(offers, quotes, now=None):
    now = now or datetime.now(timezone.utc)
    base = {'role': 'second_local_gram_sell_price', 'store': STORE, 'side': 'sell_only',
            'note': 'Listed price of plain BTC pounds and 1 g bar divided by weight; making charge is declared separately.',
            'checkedAt': now.isoformat()}
    try:
        mine = {o.get('productId'): o for o in offers.get('offers', []) if o.get('store') == STORE}
        coins = [g for pid, w in COINS21.items() if pid in mine and (g := _gram(mine[pid], w, now))]
        bar = _gram(mine[BAR24[0]], BAR24[1], now) if BAR24[0] in mine else None
        if not coins or not bar:
            return dict(base, status='unavailable', reason='missing_or_old_products')
        if max(coins) / min(coins) - 1 > AGREE:
            return dict(base, status='unavailable', reason='coins_disagree')
        g21 = round(sum(coins) / len(coins), 2)
        if abs(bar / (g21 * 24 / 21) - 1) > PURITY:
            return dict(base, status='unavailable', reason='bar_coin_purity_mismatch')
        times = [_when(mine[p]['checkedAt']) for p in list(COINS21) + [BAR24[0]] if p in mine]
        out = dict(base, status='available', sourceTime=max(times).isoformat(),
                   sourceTimeKind='store_page_check_time_not_publication_time',
                   **{'21': {'sell': g21}, '24': {'sell': round(bar, 2)}})
        isa = quotes.get('sources', {}).get('isagha', {})
        s = isa.get('21', {}).get('sell') if isa.get('status') == 'available' else None
        if type(s) in (int, float) and s > 0:
            out['vsIsagha21Pct'] = round((g21 / s - 1) * 100, 2)
        return out
    except (KeyError, TypeError, ValueError):
        return dict(base, status='unavailable', reason='invalid_offer_data')


if __name__ == '__main__':
    quotes_path = ROOT / 'data/quotes.json'
    quotes = json.loads(quotes_path.read_text(encoding='utf-8'))
    try:
        offers = json.loads((ROOT / 'data/offers.json').read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        offers = {}
    result = backup(offers, quotes)
    quotes.setdefault('crosschecks', {})['dahabzaman'] = result
    quotes_path.write_text(json.dumps(quotes, ensure_ascii=False, indent=2), encoding='utf-8')
    print({'dahabzaman': result['status'], 'vsIsagha21Pct': result.get('vsIsagha21Pct')})
