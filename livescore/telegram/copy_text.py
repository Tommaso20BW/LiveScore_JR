"""Testo pronto da copiare su Bot JR dopo HALF / END / FULL TIME, senza scritte sopra: solo il testo
per X come testo normale, nella didascalia della grafica (un solo messaggio).
Il testo per X segue i post di @Juventus_Reborn: squadre, marcatori e competizione con l'hashtag,
emoji normali, niente grassetto:

    FINE PARTITA 🏁

    #Juventus 4-1 #Omonia
    ⚽️ 37' #Cambiaso, 43' #Ekhator // 15' #Satka

    🇪🇺 #JuveOmonia
"""
import html
import re

from livescore.core.log import log_line

COPY_KINDS = ('half', 'end_of_90', 'full')


def plain(text: str) -> str:
    """HTML di Telegram -> testo semplice: emoji del canale con la loro emoji normale, niente tag."""
    text = re.sub(r'<tg-emoji[^>]*>(.*?)</tg-emoji>', r'\1', str(text or ''), flags=re.S)
    text = re.sub(r'<[^>]+>', '', text)
    lines = [line.rstrip() for line in html.unescape(text).split('\n')]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def tag(name: str) -> str:
    """Nome -> hashtag come su X: "Kolo Muani" -> #KoloMuani, "I. Saibari" -> #Saibari."""
    words = [w for w in str(name or '').split() if not re.fullmatch(r"\w\.", w)]
    word = re.sub(r"[\s'’.\-]", '', ''.join(words))
    return f'#{word}' if word else ''


def _scorers(line: str) -> str:
    """⚽️ 37' Cambiaso, 43', 60' (rig.) Vlahovic // 15' Satka  ->  ⚽️ 37' #Cambiaso, 43', 60' (rig.) #Vlahovic // 15' #Satka"""
    def one(match):
        return f"{match.group(1)} {tag(match.group(2))}"
    return re.sub(r"(\d+(?:\+\d+)?['’](?: \((?:rig|aut)\.\))?) ([^\d,/(][^,/(]*?)(?=,|\s//|$)", one, line)


def x_text(text: str, home: str, away: str) -> str:
    """Testo della fase del canale -> testo per X (squadre e marcatori con l'hashtag)."""
    out = []
    for line in plain(text).split('\n'):
        if line.startswith('⚽'):
            line = _scorers(line)
        elif re.search(r'\d+(?: \(\d+\))?-(?:\(\d+\) )?\d+', line):
            for name in sorted(filter(None, {home, away}), key=len, reverse=True):
                line = re.sub(rf'(?<![#\w]){re.escape(name)}(?!\w)', tag(name), line)
        out.append(line)
    return '\n'.join(out)


def messages(text: str, home: str, away: str) -> tuple[str, str]:
    """(testo IG/Telegram come sul canale, testo per X come testo normale)."""
    return text.strip(), html.escape(x_text(text, home, away), quote=False)


# Post Instagram del FULL TIME (pagina Condividi): come i post di @juventus_reborn. Il riassunto lo scrivi tu.
#   🚨 Full Time | Como–Juventus 3-0
#   <riassunto>
#   👉 @juventus_reborn | Tutto sulla Juventus: ...
#   #juve #juventus #seriea #comojuve
IG_SIGN = ('👉 @juventus_reborn | Tutto sulla Juventus: news, calciomercato, formazioni '
           'e passione bianconera 🤍🖤')
IG_COMPETITION = {'ita.1': '#seriea', 'ita.coppa_italia': '#coppaitalia', 'ita.super_cup': '#supercoppa',
                  'uefa.champions': '#championsleague', 'uefa.europa': '#europaleague',
                  'uefa.europa.conf': '#conferenceleague', 'uefa.super_cup': '#supercoppaeuropea',
                  'fifa.cwc': '#clubworldcup'}


def ig_full_time(home: str, away: str, home_goals: int, away_goals: int, league_slug: str = '',
                 hashtag: str = '') -> dict:
    """Pezzi fissi del post IG del FULL TIME: titolo, firma e hashtag (in mezzo va il riassunto)."""
    tags = ['#juve', '#juventus', IG_COMPETITION.get(str(league_slug or ''), ''),
            re.sub(r'[^#\w]', '', str(hashtag or '')).lower()]
    seen = []
    for t in tags:
        if t and len(t) > 1 and t not in seen:
            seen.append(t)
    return {'head': f'🚨 Full Time | {home}–{away} {int(home_goals)}-{int(away_goals)}',
            'sign': IG_SIGN, 'tags': ' '.join(seen)}


def ig_caption(parts: dict, summary: str) -> str:
    """Descrizione completa del post IG (la stessa che compone la pagina Condividi)."""
    body = [parts['head'], str(summary or '').strip(), parts['sign'], parts['tags']]
    return '\n\n'.join(b for b in body if b)


def reply_to(message_id) -> dict:
    """Campi per mandare un messaggio in risposta (se quello e' sparito, parte lo stesso)."""
    return {'reply_parameters': {'message_id': int(message_id), 'allow_sending_without_reply': True}}


def send(post, chat_id, text: str, home: str, away: str) -> None:
    """Manda su Bot JR solo il testo per X. Non ferma mai il live."""
    if not chat_id or not text:
        return
    try:
        _, x_body = messages(text, home, away)
        r = post('sendMessage', payload={'chat_id': chat_id, 'text': x_body, 'parse_mode': 'HTML',
                                         'disable_web_page_preview': True})
        if r is None or r.status_code != 200:
            log_line('WARN', 'TELEGRAM', 'Testo per X non inviato su Bot JR')
    except Exception as exc:  # noqa: BLE001 - i testi da copiare non devono fermare la diretta
        log_line('WARN', 'TELEGRAM', f'Testi da copiare non inviati: {type(exc).__name__}: {exc}')
