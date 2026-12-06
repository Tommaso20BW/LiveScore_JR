import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from livescore.graphics import phase_layers, portrait
from livescore.hooks import bot
from livescore.match import phase_photo as pp


def png(image):
    out = io.BytesIO()
    image.save(out, 'PNG')
    return out.getvalue()


def ctx(status='1H', elapsed=10, sent=(), home='111', away='110'):
    return SimpleNamespace(
        status=status, elapsed=elapsed, state={'sent_periods': list(sent)}, data={},
        home_id=home, away_id=away, home_name_raw='Juventus', away_name_raw='Inter',
        g_home=1, g_away=0, league_slug='ita.1', league_name='Serie A',
    )


class FakeTelegram:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, data=None, files=None, timeout=None):
        method = url.rsplit('/', 1)[-1]
        self.calls.append((method, json if json is not None else data))
        return Mock(status_code=200, json=lambda: {'ok': True, 'result': {'message_id': len(self.calls)}})


def make_desk(**kwargs):
    kwargs.setdefault('bot_chat_id', '')
    desk = pp.Desk(token='t', chat_id='42', webapp_url='https://example.org/app/',
                   direct_url='http://127.0.0.1:1', http=FakeTelegram(), **kwargs)
    with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True):
        desk.update(ctx())
    return desk


class SlotTests(unittest.TestCase):
    def test_slot_for_each_phase(self):
        self.assertEqual(pp.slot_for('half'), 'half')
        self.assertEqual(pp.slot_for('end_of_90'), 'end')
        self.assertEqual(pp.slot_for('full'), 'end')
        self.assertEqual(pp.slot_for('full', extra_time=True), 'extra')
        self.assertEqual(pp.slot_for('full', shootout=(4, 3)), 'extra')
        self.assertIsNone(pp.slot_for('second'))

    def test_prompts_ten_minutes_before(self):
        desk = make_desk()
        self.assertEqual(desk.wanted_slots(ctx('1H', 34)), [])
        self.assertEqual(desk.wanted_slots(ctx('1H', 35)), ['half'])
        self.assertEqual(desk.wanted_slots(ctx('HT', 45)), ['half'])
        self.assertEqual(desk.wanted_slots(ctx('HT', 45, sent=['HT'])), [])
        self.assertEqual(desk.wanted_slots(ctx('2H', 80)), ['end'])
        self.assertEqual(desk.wanted_slots(ctx('ET', 110)), ['extra'])
        self.assertEqual(desk.wanted_slots(ctx('PEN', 120)), ['extra'])

    def test_not_active_for_other_teams_or_friendlies(self):
        desk = make_desk()
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True):
            desk.update(ctx(home='1', away='2'))
        self.assertTrue(desk.ready('half'))
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True):
            desk.update(SimpleNamespace(**{**vars(ctx()), 'league_slug': 'club.friendly',
                                           'league_name': 'Club Friendly'}))
        self.assertTrue(desk.ready('half'))


class WaitTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        patcher = patch.object(pp, '_clock', side_effect=lambda: self.now[0])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_waits_for_photo_then_gives_up(self):
        desk = make_desk()
        desk.slots['half']['prompt_id'] = 7
        with patch.object(pp, 'WAIT_SECONDS', 300):
            self.assertFalse(desk.ready('half'))
            self.assertTrue(desk.holding())
            self.now[0] += 299
            self.assertFalse(desk.ready('half'))
            self.now[0] += 2
            self.assertTrue(desk.ready('half'))
        self.assertFalse(desk.holding())
        self.assertIsNone(desk.layers_for('half'))

    def test_keeps_waiting_while_editor_is_in_use(self):
        desk = make_desk()
        desk.slots['half']['prompt_id'] = 7
        with patch.object(pp, 'WAIT_SECONDS', 120):
            self.assertFalse(desk.ready('half'))
            self.now[0] += 115
            desk.last_activity = self.now[0]              # stai sistemando la foto
            self.now[0] += 10
            self.assertFalse(desk.ready('half'))          # scaduti i 2 minuti, ma aspetta
            desk.stage = 'compose'                        # conferma in preparazione
            self.now[0] += 100
            self.assertFalse(desk.ready('half'))
            desk.stage = 'idle'
            desk.slots['half']['confirmed'] = {'layers': 'x', 'request': {}, 'ids': []}
            self.assertTrue(desk.ready('half'))

    def test_extra_wait_has_a_limit(self):
        desk = make_desk()
        desk.slots['half']['prompt_id'] = 7
        with patch.object(pp, 'WAIT_SECONDS', 120):
            self.assertFalse(desk.ready('half'))
            self.now[0] += 121
            desk.last_activity = self.now[0] - 60         # niente da un minuto: si chiude
            self.assertTrue(desk.ready('half'))
        desk = make_desk()
        desk.slots['half']['prompt_id'] = 7
        with patch.object(pp, 'WAIT_SECONDS', 120):
            self.assertFalse(desk.ready('half'))
            self.now[0] += 120 + pp.EXTRA_WAIT_SECONDS
            desk.last_activity = self.now[0]
            self.assertTrue(desk.ready('half'))           # oltre il tempo extra: solo testo

    def test_wait_limit_is_two_minutes_also_in_simulation(self):
        self.assertEqual(pp.WAIT_SECONDS, 120)

    def test_no_limit_when_wait_seconds_is_none(self):
        desk = make_desk()
        desk.slots['half']['prompt_id'] = 7
        with patch.object(pp, 'WAIT_SECONDS', None):
            self.assertFalse(desk.ready('half'))
            self.now[0] += 10 ** 6
            self.assertFalse(desk.ready('half'))
            desk.slots['half']['confirmed'] = {'layers': 'x', 'request': {}, 'ids': []}
            self.assertTrue(desk.ready('half'))

    def test_cutout_state_runs_in_background(self):
        import time
        desk = make_desk()
        self.assertEqual(desk.cutout_state('abc')['state'], 'error')        # mai avviato
        self.assertEqual(desk.cutout_state('abc', start=True)['state'], 'error')   # foto sconosciuta
        desk.photos['abc'] = b'x'
        with patch.object(desk, 'cutout', side_effect=lambda pid: desk.cutouts.setdefault(pid, b'png')):
            self.assertIn(desk.cutout_state('abc', start=True)['state'], ('running', 'ready'))
            for _ in range(50):
                if desk.cutout_state('abc')['state'] == 'ready':
                    break
                time.sleep(0.02)
        self.assertEqual(desk.cutout_state('abc')['state'], 'ready')

    def test_extra_time_falls_back_to_last_confirmed_photo(self):
        desk = make_desk()
        desk.slots['end']['confirmed'] = {'layers': 'end-layers', 'request': {}, 'ids': []}
        self.assertEqual(desk.layers_for('end_of_90'), Path('end-layers'))
        self.assertEqual(desk.layers_for('full', extra_time=True), Path('end-layers'))


class RequestTests(unittest.TestCase):
    def test_parse_photo_request(self):
        envelope = {'session': 's', 'data': {'photo_id': 'a' * 16, 'frame': {'x': 9, 'zoom': 0.1},
                                             'person_frame': {'zoom': 0.1}}}
        out = pp.parse_photo_request(envelope, 's')
        # Lo sfondo e' sempre fermo: la posizione che arriva dal client viene ignorata.
        self.assertEqual(out['frame'], {'x': 0.0, 'y': 0.0, 'zoom': 1.0})
        self.assertEqual(out['person_frame']['zoom'], 0.2)
        self.assertIsNone(out['person_id'])
        with self.assertRaises(ValueError):
            pp.parse_photo_request(envelope, 'other')
        with self.assertRaises(ValueError):
            pp.parse_photo_request({'session': 's', 'data': {'photo_id': 'x'}}, 's')


class ServerTests(unittest.TestCase):
    """Mini App -> server locale: carica, conferma, la fase usa quella foto."""

    def test_upload_confirm_and_layers(self):
        desk = make_desk()
        desk.direct_url = ''
        bg = Image.new('RGB', (600, 800), (0, 128, 0))
        person = Image.new('RGBA', (600, 800))
        person.paste((255, 0, 0, 255), (200, 200, 400, 600))
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(pp, 'CACHE_DIR', Path(tmp)), \
                patch.object(pp, '_warm_up_cutout'), \
                patch.object(desk, '_open_tunnel', return_value='http://tunnel'), \
                patch.object(phase_layers, 'cutout', side_effect=lambda image: image) as cut, \
                patch.object(portrait, 'phase', return_value=png(Image.new('RGB', (10, 10)))) as render:
            desk.start()
            try:
                base = f'http://127.0.0.1:{desk.server.server_address[1]}'

                def post(path, body, content_type='application/json'):
                    request = urllib.request.Request(base + path, data=body, headers={
                        'Content-Type': content_type, 'X-ImageGEN-Session': desk.session})
                    with urllib.request.urlopen(request, timeout=10) as response:
                        return response.read()

                photo_id = json.loads(post('/upload', png(bg), 'image/png'))['photo_id']
                person_id = json.loads(post('/upload', png(person), 'image/png'))['photo_id']
                envelope = {'v': 1, 'action': 'render', 'session': desk.session, 'data': {
                    'slot': 'half', 'kind': 'half', 'photo_id': photo_id, 'frame': {'x': 0, 'y': 0, 'zoom': 1},
                    'person_id': person_id, 'person_frame': {'x': 0.1, 'y': 0, 'zoom': 0.8}}}
                self.assertTrue(post('/preview', json.dumps(envelope).encode()).startswith(b'\x89PNG'))
                desk.slots['half']['messages'] = [7, 8]   # avviso e promemoria
                desk.messages = [7, 8]
                self.assertEqual(json.loads(post('/submit', json.dumps(envelope).encode())), {'ok': True})
                deleted = [body['message_id'] for method, body in desk.http.calls if method == 'deleteMessage']
                self.assertEqual(deleted, [])              # confermata: avvisi e pulsante restano
                edited = [body['message_id'] for method, body in desk.http.calls if method == 'editMessageText']
                self.assertEqual(edited, [7, 8])
                self.assertEqual(desk.messages, [7, 8])
                cut.assert_not_called()   # persona gia' scontornata (PNG trasparente): resta com'e'

                with urllib.request.urlopen(f'{base}/phase?session={desk.session}&slot=half') as response:
                    info = json.loads(response.read())
                self.assertEqual(info['state']['person']['id'], person_id)
                self.assertFalse(info['state']['person']['follow'])

                self.assertTrue(desk.ready('half'))
                layers = desk.layers_for('half')
                self.assertTrue((layers / 'player.png').is_file())
                self.assertTrue((layers / 'background.png').is_file())
                self.assertEqual(render.call_args.kwargs['kind'], 'half')
                self.assertIn('mode=live', desk.launch_url('half'))
                self.assertIn('direct=http%3A%2F%2Ftunnel%2Fsubmit', desk.launch_url('half'))
            finally:
                desk.server.shutdown()
                desk.server = None


class BotJrCopyTests(unittest.TestCase):
    """Copia su Bot JR: subito alla conferma, aggiornata fino al fischio, cancellata a fine partita."""

    def make(self):
        desk = make_desk(bot_chat_id='99')
        desk.slots['half']['confirmed'] = {'layers': 'L', 'request': {}, 'ids': []}
        desk.slots['half']['messages'] = [7]
        desk.messages = [7]
        return desk

    def calls(self, desk, method):
        return [body for m, body in desk.http.calls if m == method]

    def test_copy_sent_then_edited_on_score_change_then_deleted(self):
        desk = self.make()
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
            sent = self.calls(desk, 'sendPhoto')
            self.assertEqual(len(sent), 1)
            self.assertEqual(sent[0]['chat_id'], '99')
            copy_id = desk.slots['half']['copy_id']
            self.assertIsNotNone(copy_id)

            desk._sync_copy('half', False)                 # stesso risultato: niente
            self.assertEqual(len(self.calls(desk, 'editMessageMedia')), 0)

            desk.match['home_goals'] = 2                   # cambia il risultato
            desk._refresh_copies()
            for thread in __import__('threading').enumerate():
                if thread.name == 'photo-copy-half':
                    thread.join(5)
            edits = self.calls(desk, 'editMessageMedia')
            self.assertEqual(len(edits), 1)
            self.assertEqual(edits[0]['message_id'], copy_id)
            self.assertEqual(len(self.calls(desk, 'sendPhoto')), 1)   # nessun nuovo messaggio

        self.assertIsNone(desk.slots['half']['x_id'])        # testo per X nella didascalia, niente a parte
        desk.finish()
        deleted = [b for b in self.calls(desk, 'deleteMessage') if b['chat_id'] == '99']
        self.assertEqual([b['message_id'] for b in deleted], [copy_id])

    def test_one_message_photo_with_x_caption(self):
        desk = self.make()
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
            photo = self.calls(desk, 'sendPhoto')[0]
            self.assertTrue(photo['caption'].startswith('FINE PRIMO TEMPO 🏁\n\n#Juventus 1-0 #Inter'))  # testo X
            self.assertEqual([b for b in self.calls(desk, 'sendMessage') if b['chat_id'] == '99'], [])  # un messaggio
            copy_id = desk.slots['half']['copy_id']

            with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True):     # gol: 2-0
                desk.update(SimpleNamespace(**{**vars(ctx()), 'g_home': 2}))
            desk._sync_copy('half', False)
            media = json.loads(self.calls(desk, 'editMessageMedia')[-1]['media'])
            self.assertIn('#Juventus 2-0 #Inter', media['caption'])        # didascalia aggiornata

            channel = ('<b>FINE PRIMO TEMPO 🏁</b>\n\n<b>Juventus 2</b>-0 Inter\n'
                       '⚽️ <i>3\', 9\' (rig.) Yildiz</i>\n\n🇮🇹 #JuveInter')
            self.assertTrue(desk.final_text('half', channel))
            cap = self.calls(desk, 'editMessageCaption')[-1]
            self.assertEqual(cap['message_id'], copy_id)
            self.assertIn("⚽️ 3', 9' (rig.) #Yildiz", cap['caption'])
            self.assertNotIn('<b>', cap['caption'])
            desk._sync_copy('half', True)                  # dopo il testo vero la didascalia resta quella
            media = json.loads(self.calls(desk, 'editMessageMedia')[-1]['media'])
            self.assertEqual(media['caption'], cap['caption'])
            self.assertEqual([b for b in self.calls(desk, 'sendMessage') if b['chat_id'] == '99'], [])

        desk.finish()                                      # a fine partita via la grafica
        deleted = [b['message_id'] for b in self.calls(desk, 'deleteMessage') if b['chat_id'] == '99']
        self.assertEqual(deleted, [copy_id])

    def test_x_text_alone_until_photo_then_in_its_caption(self):
        desk = self.make()
        channel = '<b>FINE PRIMO TEMPO 🏁</b>\n\nJuventus 1-0 Inter\n\n🇮🇹 #JuveInter'
        self.assertTrue(desk.final_text('half', channel))   # grafica non ancora pronta: X da solo
        [alone] = [b for b in self.calls(desk, 'sendMessage') if b['chat_id'] == '99']
        x_id = desk.slots['half']['x_id']
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
        photo = self.calls(desk, 'sendPhoto')[0]
        self.assertEqual(photo['caption'], alone['text'])   # poi un messaggio solo: foto + X
        self.assertIn(x_id, [b['message_id'] for b in self.calls(desk, 'deleteMessage') if b['chat_id'] == '99'])
        self.assertIsNone(desk.slots['half']['x_id'])

    def test_final_text_without_early_copy_sent_now_and_deleted_at_end(self):
        desk = make_desk(bot_chat_id='99')
        self.assertTrue(desk.final_text('half', '<b>FINE PRIMO TEMPO 🏁</b>'))
        [sent] = self.calls(desk, 'sendMessage')               # senza grafica: solo il testo per X
        self.assertNotIn('reply_parameters', sent)
        ids = [desk.slots['half']['x_id']]
        desk.finish()
        self.assertEqual([b['message_id'] for b in self.calls(desk, 'deleteMessage') if b['chat_id'] == '99'], ids)
        self.assertFalse(make_desk(bot_chat_id='').final_text('half', 'x'))

    def test_share_button_under_copy(self):
        desk = self.make()
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
        markup = json.loads(self.calls(desk, 'sendPhoto')[0]['reply_markup'])
        [[button]] = markup['inline_keyboard']
        self.assertEqual(button['text'], pp.SHARE_LABEL)
        url = button['web_app']['url']                     # chat privata: si apre come Mini App
        self.assertTrue(url.startswith('https://example.org/app/condividi.html?api=http%3A%2F%2F127.0.0.1%3A1'))
        self.assertIn(f'session={desk.session}', url)
        self.assertIn('slot=half', url)
        self.assertEqual(desk.share_image('half'), b'png')
        info = desk.share_info('half')
        self.assertTrue(info['text'].startswith('FINE PRIMO TEMPO 🏁\n\n#Juventus 1-0 #Inter'))

        channel = '<b>FINE PRIMO TEMPO 🏁</b>\n\nJuventus 1-0 Inter\n⚽️ <i>3\' Yildiz</i>\n\n🇮🇹 #JuveInter & co'
        desk.final_text('half', channel)
        cap = self.calls(desk, 'editMessageCaption')[-1]
        self.assertEqual(cap['reply_markup'], markup)      # il tasto resta anche dopo il testo vero
        self.assertIn('&amp; co', cap['caption'])
        text = desk.share_info('half')['text']
        self.assertIn("⚽️ 3' #Yildiz", text)
        self.assertIn('& co', text)                        # testo normale, non HTML
        self.assertNotIn('&amp;', text)

        desk.match['home_goals'] = 2                       # nuova grafica: il tasto resta
        with patch.object(desk, '_draw', return_value=b'png2'):
            desk._sync_copy('half', False)
        self.assertEqual(desk.share_image('half'), b'png2')
        edit = self.calls(desk, 'editMessageMedia')[-1]
        self.assertEqual(json.loads(edit['reply_markup']), markup)
        desk.finish()
        with self.assertRaises(ValueError):
            desk.share_info('half')

    def test_instagram_post_only_for_full_time(self):
        desk = self.make()
        desk.match.update(home_name='Como', away_name='Juventus', home_goals=3, away_goals=0,
                          league_slug='ita.1', hashtag='#ComoJuve')
        for slot in ('end', 'extra'):
            desk.slots[slot]['confirmed'] = desk.slots['half']['confirmed']
        with patch.object(desk, '_draw', return_value=b'png'):
            for slot in ('half', 'end'):
                desk._sync_copy(slot, True)
        self.assertNotIn('ig', desk.share_info('half'))             # HALF TIME: niente post IG
        ig = desk.share_info('end')['ig']                           # FULL TIME: il riassunto lo scrivi tu
        self.assertEqual(ig['head'], '🚨 Full Time | Como–Juventus 3-0')
        self.assertEqual(ig['tags'], '#juve #juventus #seriea #comojuve')
        half_kb, end_kb = (json.loads(b['reply_markup']) for b in self.calls(desk, 'sendPhoto'))
        self.assertEqual(len(half_kb['inline_keyboard']), 1)       # HALF TIME: solo Condividi
        [[share], [post]] = end_kb['inline_keyboard']               # FULL TIME: anche "Post IG", a parte
        self.assertEqual(post['text'], pp.IG_LABEL)
        self.assertEqual(post['web_app']['url'], share['web_app']['url'] + '&ig=1')
        desk.final_text('end_of_90', "<b>FINE DEI 90'</b>")         # si va ai supplementari: era END OF 90'
        self.assertNotIn('ig', desk.share_info('end'))
        cap = self.calls(desk, 'editMessageCaption')[-1]
        self.assertEqual(len(cap['reply_markup']['inline_keyboard']), 1)   # il tasto IG sparisce
        desk.final_text('full', '<b>FINE PARTITA 🏁</b>', extra_time=True)
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('extra', True)
        self.assertIn('ig', desk.share_info('extra'))

    def test_share_link_in_groups_and_none_without_server(self):
        desk = make_desk(bot_chat_id='-100123')
        desk.slots['half']['confirmed'] = {'layers': 'L', 'request': {}, 'ids': []}
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
        [[button]] = json.loads(self.calls(desk, 'sendPhoto')[0]['reply_markup'])['inline_keyboard']
        self.assertIn('condividi.html?', button['url'])     # nei gruppi le Mini App non vanno: link
        self.assertNotIn('web_app', button)
        desk.direct_url = ''
        self.assertIsNone(desk._share_keyboard('99', 'half'))

    def test_copy_sent_without_button_if_telegram_refuses_it(self):
        desk = self.make()
        calls = desk.http.calls

        def post(url, json=None, data=None, files=None, timeout=None):
            method = url.rsplit('/', 1)[-1]
            body = json if json is not None else data
            calls.append((method, body))
            if 'reply_markup' in body:
                return Mock(status_code=400, json=lambda: {'ok': False, 'description': 'Bad Request: BUTTON_TYPE_INVALID'})
            return Mock(status_code=200, json=lambda: {'ok': True, 'result': {'message_id': 50}})

        desk.http.post = post
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
        sent = self.calls(desk, 'sendPhoto')
        self.assertEqual(len(sent), 2)
        self.assertNotIn('reply_markup', sent[1])
        self.assertEqual(desk.slots['half']['copy_id'], 50)

    def test_share_endpoints(self):
        desk = make_desk(bot_chat_id='99')
        with patch.object(pp, '_warm_up_cutout'):
            desk.start()
        try:
            base = f'http://127.0.0.1:{desk.server.server_address[1]}'
            q = f'session={desk.session}&slot=half'
            with self.assertRaises(urllib.error.HTTPError) as err:      # grafica non ancora pronta
                urllib.request.urlopen(f'{base}/share?{q}', timeout=10)
            self.assertEqual(err.exception.code, 404)
            desk.slots['half']['copy_png'], desk.slots['half']['share_text'] = b'\x89PNG..', 'Ciao & co'
            with urllib.request.urlopen(f'{base}/share?{q}', timeout=10) as response:
                self.assertEqual(response.headers['Access-Control-Allow-Origin'], '*')
                self.assertEqual(json.loads(response.read())['text'], 'Ciao & co')
            with urllib.request.urlopen(f'{base}/share.png?{q}', timeout=10) as response:
                self.assertEqual(response.read(), b'\x89PNG..')
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(f'{base}/share.png?session=no&slot=half', timeout=10)
            self.assertEqual(err.exception.code, 403)
        finally:
            desk.server.shutdown()
            desk.server = None

    def test_no_copy_without_bot_chat(self):
        desk = make_desk(bot_chat_id='')
        desk.slots['half']['confirmed'] = {'layers': 'L', 'request': {}, 'ids': []}
        with patch.object(desk, '_draw', return_value=b'png') as draw:
            desk._sync_copy('half', True)
        draw.assert_not_called()
        self.assertEqual(desk.http.calls, [])

    def test_simulation_sends_no_copy(self):
        desk = self.make()
        with patch.object(pp, 'BOT_COPY', False), patch.object(desk, '_draw', return_value=b'png') as draw:
            desk._sync_copy('half', True)
            desk._refresh_copies()
        draw.assert_not_called()
        self.assertEqual(self.calls(desk, 'sendPhoto'), [])

    def test_published_phase_freezes_editor(self):
        desk = self.make()
        with patch.object(desk, '_draw', return_value=b'png'):
            desk._sync_copy('half', True)
            desk.slots['half']['used'] = True
            desk._phase_published('half')
        self.assertEqual([b['message_id'] for b in self.calls(desk, 'deleteMessage')], [7])
        desk.match['home_goals'] = 5
        desk._refresh_copies()                             # pubblicata: non si tocca piu'
        self.assertEqual(len(self.calls(desk, 'editMessageMedia')), 0)


@contextlib.contextmanager
def kit_runtime_off():
    """Il gestore dei kit (se un altro test l'ha installato) qui non registra nulla."""
    runner = sys.modules.get('livescore.runner')
    if runner is None:
        yield
        return
    with patch.object(runner.KIT_RUNTIME, 'enabled', False):
        yield


class BuildPhaseGraphicTests(unittest.TestCase):
    def setUp(self):
        context = kit_runtime_off()
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    common = dict(data_espn={}, home_id='111', away_id='110', home_name='Juventus',
                  away_name='Inter', league_slug='ita.1', league_name='Serie A')

    def test_uses_confirmed_layers(self):
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True), \
                patch.object(bot, 'rileva_kit_juve', return_value='home'), \
                patch.object(pp, 'layers_for', return_value=Path('confirmed')) as layers, \
                patch.object(portrait, 'phase', return_value=b'png') as render:
            self.assertEqual(bot.build_phase_graphic(kind='full', extra_time=True, **self.common), b'png')
            self.assertEqual(render.call_args.kwargs['layers'], Path('confirmed'))
            self.assertTrue(render.call_args.kwargs['extra_time'])
            self.assertTrue(layers.call_args.kwargs['extra_time'])

    def test_without_photo_sends_text(self):
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True), \
                patch.object(pp, 'layers_for', return_value=None), \
                patch.object(portrait, 'phase') as render:
            self.assertIsNone(bot.build_phase_graphic(kind='half', **self.common))
            render.assert_not_called()

    def test_unsupported_phases_and_friendlies_have_no_graphic(self):
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True),                 patch.object(pp, 'layers_for') as layers:
            for kind in ('second_half', 'extra_time', 'penalties'):
                self.assertIsNone(bot.build_phase_graphic(kind=kind, **self.common))
            self.assertIsNone(bot.build_phase_graphic(kind='full', **{**self.common, 'league_slug': 'club.friendly'}))
            layers.assert_not_called()

    def test_second_half_needs_no_photo(self):
        with patch.object(bot, 'GOAL_GRAPHICS_ENABLED', True), \
                patch.object(bot, 'rileva_kit_juve', return_value='home'), \
                patch.object(pp, 'layers_for') as layers, \
                patch.object(portrait, 'phase', return_value=b'png') as render:
            self.assertEqual(bot.build_phase_graphic(kind='second', **self.common), b'png')
            layers.assert_not_called()
            self.assertIsNone(render.call_args.kwargs['layers'])


class SimulationClockTests(unittest.TestCase):
    def test_replay_clock_stops_while_waiting_for_photo(self):
        from livescore import simulate
        clock = simulate.FakeClock()
        clock.sleep(60)
        self.assertEqual(clock.offset, 60)
        clock.hold = lambda: True
        with patch.object(simulate, 'REAL_SLEEP') as real_sleep:
            before = clock.monotonic()
            clock.sleep(60)
            real_sleep.assert_called_once()
            self.assertAlmostEqual(clock.monotonic(), before, delta=0.05)
        clock.hold = lambda: False
        clock.sleep(30)
        self.assertGreaterEqual(clock.offset, 89.9)


if __name__ == '__main__':
    unittest.main()


class CrashCleanupTests(unittest.TestCase):
    def test_restart_deletes_messages_left_by_crashed_process(self):
        desk = make_desk(bot_chat_id='99')
        c = ctx('2H', 85)
        c.state['photo_msgs'] = [['42', 7], ['99', 8]]
        with patch.object(pp.threading, 'Thread') as thread:
            desk._track_messages(c)
        target, args = thread.call_args.kwargs['target'], thread.call_args.kwargs['args']
        target(*args)
        deleted = [(p['chat_id'], p['message_id']) for m, p in desk.http.calls if m == 'deleteMessage']
        self.assertEqual(deleted, [('42', 7), ('99', 8)])
        self.assertEqual(c.state['photo_msgs'], [])

    def test_sent_messages_are_saved_in_state(self):
        desk = make_desk(bot_chat_id='99')
        c = ctx('2H', 85)
        desk._track_messages(c)
        desk.messages.append(5)
        desk.slots['end']['copy_id'] = 6
        desk._track_messages(c)
        self.assertEqual(c.state['photo_msgs'], [['42', 5], ['99', 6]])
        desk._track_messages(c)        # secondo giro: nessun vecchio messaggio da cancellare
        self.assertFalse(any(m == 'deleteMessage' for m, _ in desk.http.calls))
