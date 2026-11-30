import json
import unittest

import public_feed


class PublicFeedTest(unittest.TestCase):
    def test_current_data_builds_without_any_source_name(self):
        files = public_feed.build()
        self.assertIn('quotes.json', files)
        for name, text in files.items():
            self.assertIsNone(public_feed.FORBIDDEN.search(text), name)

    def test_quotes_use_neutral_keys_and_drop_urls(self):
        raw = {'schemaVersion': 1, 'generatedAt': 'x', 'sources': {
            'isagha': {'status': 'available', 'sourceTime': 't', '21': {'sell': 1, 'buy': 1}, 'url': 'https://a', 'name': 'n'},
            'cbe': {'status': 'available', 'sell': 50, 'quoteDate': '2026-11-30', 'url': 'https://b'},
            'misr': {'sell': 1}},
            'crosschecks': {'dahabzaman': {'status': 'available', 'sourceTime': 't', '21': {'sell': 2, 'buy': 1}, 'url': 'https://c'}}}
        out = public_feed.quotes(raw)
        self.assertEqual(set(out['sources']), {'local', 'fx'})
        self.assertNotIn('url', out['sources']['local'])
        self.assertEqual(out['backup']['21'], {'sell': 2})
        public_feed.check('q', json.dumps(out, ensure_ascii=False))

    def test_store_via_feed_is_cut_and_names_aliased(self):
        raw = {'offers': [{'store': 'آل حسن عبر آي صاغة', 'brand': 'X', 'url': 'https://x', 'marketplace': 'iSagha', 'listedPrice': 1},
                          {'store': 'متجر جديد', 'listedPrice': 2}]}
        out = public_feed.offers(raw)['offers']
        self.assertEqual(out[0], {'store': 'محل 4', 'listedPrice': 1})
        self.assertEqual(out[1]['store'], 'محل 5')

    def test_check_refuses_a_source_name(self):
        with self.assertRaises(SystemExit):
            public_feed.check('x', '{"a":"آي صاغة"}')


if __name__ == '__main__':
    unittest.main()
