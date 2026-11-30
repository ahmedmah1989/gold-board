import copy, unittest
from datetime import datetime, timezone, timedelta
from price_watch import checks, plan, mark_sent, stale_limit_hours

# Tuesday 2026-11-24 12:00 Cairo (10:00 UTC), a normal working day.
NOW = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)


def snapshot(now=NOW):
    t = now.isoformat()
    return {
        'generatedAt': t,
        'sources': {
            'isagha': {'status': 'available', 'sourceTime': t,
                       '24': {'sell': 6628.5, 'buy': 6571.5}, '21': {'sell': 5800.0, 'buy': 5750.0}},
            'isagha_silver': {'status': 'available', 'grades': {'999': {'sell': 80.75, 'buy': 77.0}}},
            'gold': {'status': 'available', 'sell': 3658.32, 'sourceTime': t},
            'misr': {'status': 'available', 'sell': 54.47},
        },
        'crosschecks': {
            'goldtimo': {'karats': {'21': {'status': 'available', 'gram': 5825}}},
            'dahabzaman': {'status': 'available'},
        },
    }


OFFERS = {'offers': [{}]*37}


def run(q=None, offers=OFFERS, state=None, now=NOW):
    found, slow, memory = checks(q or snapshot(now), offers, state or {}, now)
    return found, slow, memory


class Checks(unittest.TestCase):
    def test_real_snapshot_is_clean(self):
        found, slow, memory = run()
        self.assertEqual(found, {})
        self.assertEqual(slow, {})
        self.assertEqual(memory, {'last21': 5800.0, 'offersCount': 37})

    def test_zero_or_missing_price(self):
        for bad in (0, -1, None, float('nan'), '5800'):
            q = snapshot(); q['sources']['isagha']['21']['sell'] = bad
            self.assertIn('bad_value', run(q)[0])

    def test_buy_above_sell(self):
        q = snapshot(); q['sources']['isagha']['24']['buy'] = 6700
        self.assertIn('buy_over_sell', run(q)[0])

    def test_21_not_matching_24(self):
        q = snapshot(); q['sources']['isagha']['21'].update(sell=6000.0, buy=5950.0)
        self.assertIn('ratio', run(q)[0])

    def test_wide_spread(self):
        q = snapshot(); q['sources']['isagha']['21'].update(buy=5500.0)
        self.assertIn('spread', run(q)[0])

    def test_sudden_jump_against_last_seen(self):
        self.assertNotIn('jump', run(state={'last21': 5750.0})[0])   # 0.9%: normal
        self.assertIn('jump', run(state={'last21': 5500.0})[0])      # 5.5%: suspicious

    def test_far_from_global_price(self):
        q = snapshot(); q['sources']['misr']['sell'] = 45.0         # wrong dollar makes premium 25%
        self.assertIn('premium', run(q)[0])
        q['sources']['gold']['sourceTime'] = (NOW-timedelta(hours=3)).isoformat()
        self.assertNotIn('premium', run(q)[0])                       # old global price: no judgement

    def test_far_from_gold_timo(self):
        q = snapshot(); q['crosschecks']['goldtimo']['karats']['21']['gram'] = 6100
        self.assertIn('crosscheck', run(q)[0])

    def test_weekday_stale_source(self):
        q = snapshot(); q['sources']['isagha']['sourceTime'] = (NOW-timedelta(hours=2)).isoformat()
        self.assertNotIn('isagha_stale', run(q)[0])
        q['sources']['isagha']['sourceTime'] = (NOW-timedelta(hours=4)).isoformat()
        self.assertIn('isagha_stale', run(q)[0])

    def test_weekend_hold_is_not_an_outage(self):
        sunday = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)   # 18:00 Cairo
        self.assertEqual(stale_limit_hours(sunday), 30)
        q = snapshot(sunday); q['sources']['isagha']['sourceTime'] = (sunday-timedelta(hours=22)).isoformat()
        self.assertNotIn('isagha_stale', run(q, now=sunday)[0])
        q['sources']['isagha']['sourceTime'] = (sunday-timedelta(hours=31)).isoformat()
        self.assertIn('isagha_stale', run(q, now=sunday)[0])

    def test_early_morning_uses_night_limit(self):
        early = datetime(2026, 11, 24, 3, 0, tzinfo=timezone.utc)    # 05:00 Cairo Tuesday
        self.assertEqual(stale_limit_hours(early), 30)

    def test_future_source_time(self):
        q = snapshot(); q['sources']['isagha']['sourceTime'] = (NOW+timedelta(hours=1)).isoformat()
        self.assertIn('isagha_time', run(q)[0])

    def test_old_publication(self):
        q = snapshot(); q['generatedAt'] = (NOW-timedelta(minutes=40)).isoformat()
        self.assertIn('collect_stale', run(q)[0])

    def test_source_failures_wait_for_grace(self):
        q = snapshot(); q['sources']['isagha'] = {'status': 'unavailable'}
        q['sources']['gold']['status'] = 'unavailable'
        q['crosschecks']['dahabzaman']['status'] = 'unavailable'
        found, slow, _ = run(q)
        self.assertEqual(set(slow), {'isagha_down', 'gold_down', 'dahabzaman_down'})
        self.assertNotIn('isagha_down', found)

    def test_offers_vanish_or_collapse(self):
        self.assertIn('offers', run(offers={'offers': []})[0])
        self.assertIn('offers', run(offers={'offers': [{}]*10}, state={'offersCount': 37})[0])
        self.assertNotIn('offers', run(offers={'offers': [{}]*30}, state={'offersCount': 37})[0])

    def test_bad_silver(self):
        q = snapshot(); q['sources']['isagha_silver']['grades']['999']['buy'] = 90
        self.assertIn('silver', run(q)[0])


class Plan(unittest.TestCase):
    def test_send_once_remind_then_recover(self):
        state, lines = plan({}, {'ratio': 'x'}, {}, NOW)
        self.assertIn('• x', lines)
        state = mark_sent(state, NOW)
        state, lines = plan(state, {'ratio': 'x'}, {}, NOW+timedelta(minutes=5))
        self.assertEqual(lines, [])                                   # no repeat every run
        state, lines = plan(state, {'ratio': 'x'}, {}, NOW+timedelta(hours=6))
        self.assertIn('⏰ لسه مستمرة:', lines)
        state = mark_sent(state, NOW+timedelta(hours=6))
        state, lines = plan(state, {}, {}, NOW+timedelta(hours=7))
        self.assertIn('✅ رجعت طبيعي:', lines)
        self.assertEqual(state['open'], {})

    def test_unsent_problem_is_retried(self):
        state, _ = plan({}, {'ratio': 'x'}, {}, NOW)                  # Telegram failed: not marked
        state, lines = plan(state, {'ratio': 'x'}, {}, NOW+timedelta(minutes=5))
        self.assertIn('• x', lines)

    def test_unsent_problem_clears_silently(self):
        state, _ = plan({}, {'ratio': 'x'}, {}, NOW)
        state, lines = plan(state, {}, {}, NOW+timedelta(minutes=5))
        self.assertEqual(lines, [])

    def test_grace_period(self):
        slow = {'isagha_down': ('down', 15)}
        state, lines = plan({}, {}, slow, NOW)
        self.assertEqual(lines, [])
        state, lines = plan(state, {}, slow, NOW+timedelta(minutes=10))
        self.assertEqual(lines, [])
        state, lines = plan(state, {}, slow, NOW+timedelta(minutes=15))
        self.assertIn('• down', lines)
        state, _ = plan(state, {}, {}, NOW+timedelta(minutes=20))     # recovered: timer reset
        self.assertEqual(state['pending'], {})

    def test_one_off_jump_has_no_recovery_line(self):
        state, _ = plan({}, {'jump': 'j'}, {}, NOW)
        state = mark_sent(state, NOW)
        _, lines = plan(state, {}, {}, NOW+timedelta(minutes=5))
        self.assertEqual(lines, [])


if __name__ == '__main__':
    unittest.main()
