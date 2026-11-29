import unittest
from datetime import datetime, timezone
from local_backup import backup
from notify_telegram import divergence

NOW = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)
T = '2026-11-29T09:58:00+00:00'


def offer(pid, price, **kw):
    return dict({'store': 'دهب زمان', 'productId': pid, 'listedPrice': price, 'status': 'observed',
                 'identityVerified': True, 'checkedAt': T}, **kw)


def offers(**over):
    base = {'quarter': 11630, 'half': 23260, 'pound': 46520, 'bar1': 6645.71}
    base.update(over)
    return {'offers': [offer(k, v) for k, v in base.items() if v is not None]}


QUOTES = {'sources': {'isagha': {'status': 'available', '21': {'sell': 5815}}}}


class LocalBackupTests(unittest.TestCase):
    def test_gram_price_from_coins_and_bar(self):
        r = backup(offers(), QUOTES, NOW)
        self.assertEqual(r['status'], 'available')
        self.assertEqual(r['21']['sell'], 5815.0)
        self.assertEqual(r['24']['sell'], 6645.71)
        self.assertEqual(r['side'], 'sell_only')
        self.assertNotIn('buy', r['21'])
        self.assertEqual(r['vsIsagha21Pct'], 0.0)

    def test_disagreeing_coins_are_rejected(self):
        self.assertEqual(backup(offers(pound=47520), QUOTES, NOW)['reason'], 'coins_disagree')

    def test_bar_must_match_coin_purity(self):
        self.assertEqual(backup(offers(bar1=7000), QUOTES, NOW)['reason'], 'bar_coin_purity_mismatch')

    def test_old_or_unverified_offers_are_ignored(self):
        old = {'offers': [offer(k, v, checkedAt='2026-11-29T08:00:00+00:00') for k, v in
                          {'pound': 46520, 'bar1': 6645.71}.items()]}
        self.assertEqual(backup(old, QUOTES, NOW)['status'], 'unavailable')
        bad = {'offers': [offer('pound', 46520, identityVerified=False), offer('bar1', 6645.71)]}
        self.assertEqual(backup(bad, QUOTES, NOW)['status'], 'unavailable')
        self.assertEqual(backup(offers(bar1=None), QUOTES, NOW)['status'], 'unavailable')


class DivergenceAlertTests(unittest.TestCase):
    def snap(self, pct, status='available'):
        return {'sources': {'isagha': {'21': {'sell': 5815}}},
                'crosschecks': {'dahabzaman': {'status': status, 'vsIsagha21Pct': pct, '21': {'sell': 5900}}}}

    def test_small_gap_is_silent(self):
        self.assertIsNone(divergence(self.snap(1.0), {}, NOW))
        self.assertIsNone(divergence(self.snap(5.0, 'unavailable'), {}, NOW))

    def test_large_gap_alerts_once_per_cairo_day(self):
        d = divergence(self.snap(-2.1), {}, NOW)
        self.assertIn('دهب زمان', d['text'])
        self.assertEqual(d['day'], '2026-11-29')
        self.assertIsNone(divergence(self.snap(-2.1), {'divergence': {'day': '2026-11-29'}}, NOW))


if __name__ == '__main__':
    unittest.main()
