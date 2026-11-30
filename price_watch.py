"""Price watchdog: tells the owner on Telegram when a published price stops or looks wrong.

Runs inside the collector after collect.py and the other data steps. It only reads the
fresh data files and its own state file data/watch-state.json; it never changes prices.

Each check returns a problem key and a short Egyptian-Arabic line. A problem is sent once
when it starts, reminded every REMIND_HOURS while it lasts, and a short "back to normal"
line is sent when it clears. Problems that need time to be real (a source failing for one
run is normal) only count after they have lasted their grace period.

A total collector stop cannot be caught here, because this script does not run then. That
case is covered by the external Healthchecks heartbeat in published_health.py.

Thresholds were set from 3,408 published snapshots between 2026-11-12 and 2026-11-30:
21k/24k ratio was always exactly 0.875; the sell/buy spread stayed under 1.31%; the largest
one-run move of the 21k sell price was 1.78%; the local premium over the global price stood
between -0.61% and +6.29%; iSagha's own update time reached 21.6 hours on a Sunday (it holds
its price on Saturday and Sunday) but stayed under 3.5 hours on weekdays.
"""
import json, math, os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STATE = ROOT/'data/watch-state.json'
CAIRO = ZoneInfo('Africa/Cairo')
BOARD = 'https://ahmedmah1989.github.io/dahabology/'

REMIND_HOURS = 6
COLLECT_STALE_MIN = 20          # this run published data older than this
ISAGHA_DOWN_MIN = 15            # main source failing (3 runs)
REFERENCE_DOWN_MIN = 120        # global price, bank dollar or backup store failing
WEEKDAY_STALE_H = 3             # iSagha time not moving on a working day
WEEKEND_STALE_H = 30            # Saturday, Sunday and before 08:00
RATIO = 0.875                   # 21k / 24k
RATIO_TOL = 1.0                 # percent
SPREAD_MAX = 3.0                # percent of sell
JUMP_MAX = 3.0                  # percent, one run to the next
PREMIUM_RANGE = (-3.0, 10.0)    # percent over global price at the bank dollar
CROSSCHECK_MAX = 3.0            # percent, Gold Timo 21k vs iSagha 21k
OFFERS_DROP = 0.5               # published store offers fell below half of the last count
OUNCE = 31.1034768
RECOVERED = {
    'collect_stale': 'التجميع رجع ينشر أسعار جديدة',
    'isagha_down': 'آي صاغة رجع يرد',
    'isagha_time': 'وقت تحديث آي صاغة رجع سليم',
    'isagha_stale': 'سعر آي صاغة رجع يتحدث',
    'bad_value': 'أسعار آي صاغة رجعت سليمة',
    'buy_over_sell': 'البيع والشراء رجعوا في ترتيبهم الطبيعي',
    'ratio': 'عيار 21 رجع متناسب مع عيار 24',
    'spread': 'الفرق بين البيع والشراء رجع طبيعي',
    'premium': 'السعر المحلي رجع قريب من السعر العالمي',
    'crosscheck': 'آي صاغة رجع قريب من Gold Timo',
    'gold_down': 'السعر العالمي رجع متاح',
    'misr_down': 'دولار بنك مصر رجع متاح',
    'dahabzaman_down': 'دهب زمان رجع يرد',
    'silver': 'سعر الفضة رجع سليم',
    'offers': 'عروض المحلات رجعت تتنشر',
}
EVENTS = {'jump'}                # one-off moves: no "back to normal" line


def when(value):
    try:
        t = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return t if t.tzinfo else None
    except ValueError:
        return None


def good(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def stale_limit_hours(now):
    local = now.astimezone(CAIRO)
    # Saturday=5, Sunday=6. Before 08:00 the price usually carries over from the night.
    if local.weekday() in (5, 6) or local.hour < 8:
        return WEEKEND_STALE_H
    return WEEKDAY_STALE_H


def fmt(x):
    return f'{x:,.2f}'.rstrip('0').rstrip('.')


def checks(quotes, offers, state, now):
    """Return ({key: text} for problems seen now, {key: text} for slow problems that need a grace period,
    and updates for the state memory). Pure: no file or network access."""
    now_problems, slow, memory = {}, {}, {}
    gen = when(quotes.get('generatedAt'))
    if not gen or (now-gen).total_seconds() > COLLECT_STALE_MIN*60:
        now_problems['collect_stale'] = 'الأسعار اللي اتنشرت في الجولة دي قديمة: آخر تجميع ناجح كان ' + (gen.astimezone(CAIRO).strftime('%d/%m %H:%M') if gen else 'مش معروف') + '.'
    src = quotes.get('sources', {})
    a = src.get('isagha') or {}
    if a.get('status') != 'available':
        slow['isagha_down'] = ('آي صاغة (المصدر الأساسي) مش بيرد بقاله أكتر من %d دقيقة. الموقع بيعرض آخر سعر اتسجل.' % ISAGHA_DOWN_MIN, ISAGHA_DOWN_MIN)
    else:
        st = when(a.get('sourceTime'))
        limit = stale_limit_hours(now)
        if not st:
            now_problems['isagha_time'] = 'آي صاغة رجّع سعر من غير وقت تحديث مفهوم.'
        elif (st-now).total_seconds() > 600:
            now_problems['isagha_time'] = 'وقت تحديث آي صاغة في المستقبل (' + st.astimezone(CAIRO).strftime('%d/%m %H:%M') + '). غالبًا غلط في المصدر.'
        elif (now-st).total_seconds() > limit*3600:
            hours = (now-st).total_seconds()/3600
            now_problems['isagha_stale'] = f'سعر آي صاغة واقف بقاله {hours:.0f} ساعة (آخر تحديث ' + st.astimezone(CAIRO).strftime('%d/%m %H:%M') + f' بتوقيت مصر). المسموح في الوقت ده {limit} ساعات.' + (' الموقع بيعرض سعر بيع دهب زمان مكانه.' if ((quotes.get('crosschecks') or {}).get('dahabzaman') or {}).get('status') == 'available' and hours > 24 else '')
        prices = {k: a.get(k) or {} for k in ('24', '21')}
        bad = [k for k, p in prices.items() if not (good(p.get('sell')) and good(p.get('buy')))]
        if bad:
            now_problems['bad_value'] = 'سعر غير صالح (صفر أو فاضي) لعيار ' + ' و'.join(bad) + ' من آي صاغة.'
        else:
            flipped = [k for k, p in prices.items() if p['buy'] > p['sell']]
            if flipped:
                now_problems['buy_over_sell'] = 'سعر الشراء أعلى من سعر البيع لعيار ' + ' و'.join(flipped) + ' في آي صاغة. ده مقلوب.'
            s24, s21 = prices['24']['sell'], prices['21']['sell']
            ratio = (s21/s24/RATIO-1)*100
            if abs(ratio) > RATIO_TOL:
                now_problems['ratio'] = f'عيار 21 ({fmt(s21)}) مش متناسب مع عيار 24 ({fmt(s24)}): الفرق {ratio:+.1f}% عن النسبة الطبيعية. واحد منهم غلط.'
            wide = [k for k, p in prices.items() if (p['sell']-p['buy'])/p['sell']*100 > SPREAD_MAX]
            if wide:
                now_problems['spread'] = 'الفرق بين البيع والشراء أكبر من %g%% لعيار ' % SPREAD_MAX + ' و'.join(wide) + '. غير معتاد.'
            last = state.get('last21')
            if good(last):
                move = (s21/last-1)*100
                if abs(move) > JUMP_MAX:
                    now_problems['jump'] = f'عيار 21 اتحرك {move:+.1f}% مرة واحدة: من {fmt(last)} لـ {fmt(s21)}. اتأكد إنها حركة حقيقية مش غلط في المصدر.'
            memory['last21'] = s21
            g, m = src.get('gold') or {}, src.get('misr') or {}
            gt = when(g.get('sourceTime'))
            if g.get('status') == 'available' and m.get('status') == 'available' and good(g.get('sell')) and good(m.get('sell')) and gt and abs((now-gt).total_seconds()) < 3600:
                fair = g['sell']/OUNCE*m['sell']
                premium = (s24/fair-1)*100
                if not PREMIUM_RANGE[0] <= premium <= PREMIUM_RANGE[1]:
                    now_problems['premium'] = f'سعر عيار 24 المحلي ({fmt(s24)}) بعيد عن السعر العالمي بالدولار البنكي ({fmt(fair)}) بنسبة {premium:+.1f}%. الطبيعي بين {PREMIUM_RANGE[0]:+g}% و{PREMIUM_RANGE[1]:+g}%.'
            t21 = (((quotes.get('crosschecks') or {}).get('goldtimo') or {}).get('karats') or {}).get('21') or {}
            if t21.get('status') == 'available' and good(t21.get('gram')):
                diff = (s21/t21['gram']-1)*100
                if abs(diff) > CROSSCHECK_MAX:
                    now_problems['crosscheck'] = f'عيار 21 في آي صاغة ({fmt(s21)}) بعيد عن Gold Timo ({fmt(t21["gram"])}) بنسبة {diff:+.1f}%.'
    for key, name in (('gold', 'السعر العالمي (Gold API)'), ('misr', 'دولار بنك مصر')):
        if (src.get(key) or {}).get('status') != 'available':
            slow[key+'_down'] = (name + ' مش متاح بقاله أكتر من ساعتين. المقارنة بالسعر العالمي متوقفة.', REFERENCE_DOWN_MIN)
    dz = (quotes.get('crosschecks') or {}).get('dahabzaman')
    if isinstance(dz, dict) and dz.get('status') != 'available':
        slow['dahabzaman_down'] = ('دهب زمان (المصدر الاحتياطي لسعر البيع) مش متاح بقاله أكتر من ساعتين.', REFERENCE_DOWN_MIN)
    silver = src.get('isagha_silver') or {}
    if silver.get('status') == 'available':
        p = (silver.get('grades') or {}).get('999') or {}
        if not (good(p.get('sell')) and good(p.get('buy'))) or p['buy'] > p['sell']:
            now_problems['silver'] = 'سعر الفضة 999 من آي صاغة غير صالح (صفر أو الشراء أعلى من البيع).'
    count = len(offers.get('offers') or []) if isinstance(offers.get('offers'), list) else 0
    prev = state.get('offersCount')
    if count == 0:
        now_problems['offers'] = 'مفيش ولا عرض محلات اتنشر في الجولة دي. صفحة المنتجات هتبقى فاضية.'
    elif isinstance(prev, int) and prev > 0 and count < prev*OFFERS_DROP:
        now_problems['offers'] = f'عدد عروض المحلات وقع من {prev} لـ {count}. غالبًا محل غيّر شكل موقعه.'
    if count and not now_problems.get('offers'):
        memory['offersCount'] = count
    return now_problems, slow, memory


def plan(state, now_problems, slow, now):
    """Merge this run into the open-problem memory. Return (new state, lines to send)."""
    iso = now.isoformat()
    open_ = dict(state.get('open') or {})
    pending = dict(state.get('pending') or {})
    active = dict(now_problems)
    for key, (text, minutes) in slow.items():
        since = when(pending.get(key)) or now
        pending[key] = since.isoformat()
        if (now-since).total_seconds() >= minutes*60:
            active[key] = text
    pending = {k: v for k, v in pending.items() if k in slow}
    starts, reminders, cleared = [], [], []
    for key, text in active.items():
        item = open_.get(key)
        if not item:
            open_[key] = {'since': iso, 'text': text, 'sentAt': None}
            starts.append(text)
        else:
            item['text'] = text
            sent = when(item.get('sentAt'))
            if not sent:
                starts.append(text)
            elif (now-sent).total_seconds() >= REMIND_HOURS*3600:
                reminders.append(text)
    for key in [k for k in open_ if k not in active]:
        item = open_.pop(key)
        if item.get('sentAt') and key not in EVENTS:
            cleared.append(RECOVERED.get(key, item['text']))
    lines = []
    if starts:
        lines.append('⚠️ مشكلة في أسعار دهبولوجي')
        lines += ['• ' + t for t in starts]
    if reminders:
        lines.append('⏰ لسه مستمرة:')
        lines += ['• ' + t for t in reminders]
    if cleared:
        lines.append('✅ رجعت طبيعي:')
        lines += ['• ' + t for t in cleared]
    return {**state, 'open': open_, 'pending': pending}, lines


def mark_sent(state, now):
    for item in (state.get('open') or {}).values():
        sent = when(item.get('sentAt'))
        if not sent or (now-sent).total_seconds() >= REMIND_HOURS*3600:
            item['sentAt'] = now.isoformat()
    return state


def save(value):
    STATE.parent.mkdir(exist_ok=True)
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(STATE)


def main():
    now = datetime.now(timezone.utc)
    quotes = json.loads((ROOT/'data/quotes.json').read_text(encoding='utf-8'))
    try:
        offers = json.loads((ROOT/'data/offers.json').read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        offers = {}
    try:
        state = json.loads(STATE.read_text(encoding='utf-8'))
    except (FileNotFoundError, ValueError):
        state = {}
    found, slow, memory = checks(quotes, offers, state, now)
    state, lines = plan({**state, **memory}, found, slow, now)
    state['checkedAt'] = now.isoformat()
    state['openCount'] = len(state['open'])
    token, chat = os.environ.get('TELEGRAM_BOT_TOKEN'), os.environ.get('TELEGRAM_CHAT_ID')
    if lines and token and chat:
        text = '\n'.join(lines) + '\n' + BOARD
        try:
            from notify_telegram import telegram
            telegram(token, 'sendMessage', {'chat_id': chat, 'text': text, 'link_preview_options': {'is_disabled': True}})
            state = mark_sent(state, now)
            state['lastSentAt'] = now.isoformat()
            print('Price watch: owner alerted (%d open).' % state['openCount'])
        except Exception:
            # Leave sentAt empty so the next run tries again. No credential details are printed.
            print('Price watch: Telegram send failed; will retry next run.')
    elif lines:
        print('Price watch: problems found but Telegram secrets are missing.')
    else:
        print('Price watch: all checks passed.' if not state['open'] else 'Price watch: known problems still open, reminder not due.')
    for item in state['open'].values():
        print('::warning::' + item['text'])
    save(state)


if __name__ == '__main__':
    main()
