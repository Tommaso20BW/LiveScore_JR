"""Pose dei gol a rotazione per giocatore, ricordate tra una partita e l'altra.

Ogni gol prende la posa che quel giocatore non usa da più tempo (prima quelle mai usate):
così non escono sempre le stesse. Lo stesso gol (stessa chiave) ha sempre la stessa posa,
anche se la grafica si rifà o il live riparte. La memoria sta nel Gist, in un file a parte
(pose_history.json) che il reset della partita non tocca; senza Gist resta in memoria.
"""
import hashlib
import json
import threading

FILE = "pose_history.json"
KEEP_PER_PLAYER = 12          # ultime pose ricordate per giocatore
KEEP_EVENTS = 80              # ultimi gol ricordati (chiave -> posa)

_lock = threading.Lock()
_data = None


def _gist_ready():
    from livescore import settings
    return bool(settings.GH_PAT and settings.GIST_ID)


def _read():
    if not _gist_ready():
        return {}
    from livescore import settings
    from livescore.core import http as net
    from livescore.state.gist import _gist_headers
    try:
        r = net.SESSION.get(f"https://api.github.com/gists/{settings.GIST_ID}", headers=_gist_headers(), timeout=10)
        if r.status_code == 200:
            content = ((r.json().get("files") or {}).get(FILE) or {}).get("content") or ""
            data = json.loads(content) if content.strip() else {}
            return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 - senza storico si parte da zero, mai bloccare il gol
        pass
    return {}


def _write(snapshot):
    if not _gist_ready():
        return
    from livescore import settings
    from livescore.core import http as net
    from livescore.core.log import log_line
    from livescore.state.gist import _gist_headers
    payload = {"files": {FILE: {"content": json.dumps(snapshot, ensure_ascii=False)}}}
    for _ in range(3):
        try:
            r = net.SESSION.patch(f"https://api.github.com/gists/{settings.GIST_ID}",
                                  headers=_gist_headers(), json=payload, timeout=15)
            if r.status_code == 200:
                return
        except Exception:  # noqa: BLE001
            pass
    log_line("WARN", "GRAPHICS", "Storico pose non salvato nel Gist (resta in memoria)")


def _seed():
    """Pose già inviate prima della rotazione (data/pose_history_seed.json)."""
    from pathlib import Path
    try:
        path = Path(__file__).resolve().parents[2] / "data" / "pose_history_seed.json"
        players = json.loads(path.read_text(encoding="utf-8")).get("players") or {}
        return {k: list(v) for k, v in players.items()}
    except (OSError, ValueError):
        return {}


def _load():
    global _data
    if _data is None:
        _data = _read()
        if not _data.get("players"):           # nessuno storico nel Gist: si parte dalle pose già inviate
            _data["players"] = _seed()
        _data.setdefault("events", {})
    return _data


def _tiebreak(key, pose):
    return hashlib.sha256(f"{key}|{pose}".encode("utf-8")).digest()[0]


def pick(player_key, event_key, pool):
    """Posa per questo gol: quella usata meno di recente dal giocatore tra quelle del pool."""
    pool = tuple(pool)
    with _lock:
        data = _load()
        events, players = data["events"], data["players"]
        if event_key in events and events[event_key] in pool:
            return events[event_key]
        history = players.setdefault(player_key, [])
        recent = history[::-1]

        def age(pose):        # più alto = usata più tempo fa (mai usata = la più vecchia)
            return recent.index(pose) if pose in recent else len(recent) + 1
        pose = max(pool, key=lambda p: (age(p), _tiebreak(event_key, p)))
        history.append(pose)
        del history[:-KEEP_PER_PLAYER]
        events[event_key] = pose
        for old in list(events)[:-KEEP_EVENTS]:
            del events[old]
        snapshot = json.loads(json.dumps(data))
    threading.Thread(target=_write, args=(snapshot,), name="pose-history", daemon=True).start()
    return pose


def reset_for_tests():
    global _data
    _data = None
