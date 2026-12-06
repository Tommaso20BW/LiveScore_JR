"""Ciclo principale di una partita: legge ESPN a ogni giro e chiama i gestori, in ordine."""

from __future__ import annotations

import os
import sys
import threading
import time

from livescore import settings
from livescore.core.log import MatchProgressLog, log_line
from livescore.espn import client as espn_client
from livescore.graphics import logos as fclogo_sync
from livescore.match import cycle, deferred, finish, goals, incidents, lineup, phase_photo, phases, substitutions
from livescore.match.context import Flow, MatchContext
from livescore.state import gist


# Avvio: quante volte riprovare la ricerca della partita e la lettura del Gist prima di arrendersi.
SEARCH_ATTEMPTS = 4
SEARCH_PAUSE = 30
GIST_ATTEMPTS = 10
GIST_PAUSE = 30


_step_errors: dict[str, tuple[str, int]] = {}


def _step(ctx, name, fn):
    """Un gestore che va in errore non blocca gli altri (soprattutto FINE PARTITA).
    Lo stesso errore che si ripete a ogni giro va nel log solo ogni 20 volte."""
    try:
        return fn(ctx)
    except Exception as e:
        text = f"{type(e).__name__}: {e}"
        last, count = _step_errors.get(name, ("", 0))
        count = count + 1 if text == last else 1
        _step_errors[name] = (text, count)
        if count == 1 or count % 20 == 0:
            again = f" (x{count})" if count > 1 else ""
            log_line("ERROR", "SYSTEM", f"{name} fallito{again}: {text}")
        return None


def _partita_da_stato():
    """Riavvio a partita in corso: se ESPN non la trova nella ricerca, si riprende quella del Gist
    (non ancora finita) leggendola direttamente."""
    ok, state = gist.leggi_stato_da_gist()
    if not ok or not isinstance(state, dict):
        return None
    event_id, slug = state.get("event_id"), state.get("league_slug")
    if not event_id or not slug or "FT" in (state.get("sent_periods") or []):
        return None
    data = espn_client.fetch_evento(event_id, slug)
    try:
        competitors = data["header"]["competitions"][0]["competitors"]
    except Exception:
        return None
    log_line("INFO", "MATCH", f"Ricerca ESPN vuota: riprendo la partita del Gist | event_id={event_id}")
    return {"event_id": event_id, "league_slug": slug,
            "league_name": state.get("league_name") or slug, "competitors": competitors}


def _trova_partita(team_id):
    for attempt in range(SEARCH_ATTEMPTS):
        partita = espn_client.trova_partita_oggi(team_id)
        if partita:
            return partita
        try:
            partita = _partita_da_stato()
        except Exception as e:
            log_line("WARN", "MATCH", f"Ripresa dal Gist non riuscita: {type(e).__name__}: {e}")
            partita = None
        if partita:
            return partita
        if attempt + 1 < SEARCH_ATTEMPTS:
            log_line("RETRY", "MATCH", f"Partita non trovata | nuovo tentativo tra {SEARCH_PAUSE}s "
                     f"({attempt + 1}/{SEARCH_ATTEMPTS})")
            time.sleep(SEARCH_PAUSE)
    return None


def _leggi_stato():
    """Stato dal Gist; GitHub giu' per qualche minuto non deve far perdere la partita."""
    for attempt in range(GIST_ATTEMPTS):
        ok, state = gist.leggi_stato_da_gist()
        if ok:
            return True, state
        if attempt + 1 < GIST_ATTEMPTS:
            log_line("RETRY", "STATE", f"Gist illeggibile | riprovo tra {GIST_PAUSE}s "
                     f"({attempt + 1}/{GIST_ATTEMPTS})")
            time.sleep(GIST_PAUSE)
    return False, None


def avvia_ciclo_partita():
    ctx = MatchContext()
    team_id = str(settings.TEAM_ID).strip()
    ctx.progress_log = MatchProgressLog(
        heartbeat_minutes=settings.LIVE_LOG_HEARTBEAT_MINUTES,
        heartbeat_seconds=settings.LIVE_LOG_HEARTBEAT_MINUTES * 60,
    )

    ctx.partita = _trova_partita(team_id)
    if not ctx.partita:
        log_line("INFO", "MATCH", f"Nessuna partita trovata | team_id={team_id}")
        return

    ctx.event_id    = ctx.partita["event_id"]
    ctx.league_slug = ctx.partita["league_slug"]
    ctx.league_name = ctx.partita["league_name"]

    gist_ok, ctx.state = _leggi_stato()
    if not gist_ok:
        # Stato illeggibile per errore di rete/API: partire con uno stato
        # vergine rimanderebbe tutti i messaggi già pubblicati. Meglio uscire.
        log_line("ERROR", "STATE", "Gist illeggibile dopo i retry; arresto anti-duplicati")
        sys.exit(1)
    if ctx.state is None or ctx.state.get("event_id") != ctx.event_id:
        ctx.state = {
            "event_id":               ctx.event_id,
            "league_slug":            ctx.league_slug,
            "league_name":            ctx.league_name,
            "sent_periods":           [],
            "goals_detected":         0,
            "prev_home_goals":        0,
            "prev_away_goals":        0,
            "sent_subs":              {},
            "sent_cards":             [],
            "penalties_count":        0,
            "sent_stats":             [],
            "sent_failed_penalties":  [],
            "shootout_message_id":    None,
            "goal_messages":          {},
            "cancel_msg_id":          None,
            "pending_stats":          [],
            "pending_goal_cancellation": None,
        }
    if isinstance(ctx.state.get("sent_subs"), list):
        ctx.state["sent_subs"] = {}
    # La lega va sempre tenuta aggiornata nel Gist (anche su stati ripresi da
    # versioni precedenti): serve ai bot esterni che leggono la partita dal Gist.
    ctx.state["league_slug"] = ctx.league_slug
    ctx.state["league_name"] = ctx.league_name
    # Retrocompatibilità con stati salvati da versioni precedenti
    ctx.state.setdefault("cancel_msg_id", None)
    ctx.state.setdefault("pending_stats", [])
    ctx.state.setdefault("sent_stats", [])
    ctx.state.setdefault("sent_failed_penalties", [])
    ctx.state.setdefault("pending_goal_cancellation", None)

    while True:
        cycle_started = time.monotonic()
        ctx.sleep_time = settings.POLL_SECONDS
        if gist.take_async_failure() and isinstance(ctx.state, dict):
            ctx.state["_gist_dirty"] = True      # il salvataggio in background e' fallito: si riprova subito
        ctx.state_changed = False
        try:
            flow = cycle.prepare_cycle(ctx)
            if flow is Flow.CONTINUE:
                continue
            if flow is Flow.STOP:
                return
            # Ogni gestore e' isolato: se uno va in errore a ogni giro, gli altri (e la
            # FINE PARTITA) vanno avanti lo stesso.
            _step(ctx, "Foto di fase", phase_photo.tick)   # avvisi foto per HALF/END/FULL TIME
            _step(ctx, "STARTING XI", lineup.announce_lineup)  # Italia (anche prima del via)
            _step(ctx, "Stats in attesa", deferred.send_due_stats)
            flow = _step(ctx, "Attesa calcio d'inizio", phases.wait_for_kickoff)
            if flow is Flow.CONTINUE:
                continue
            if flow is Flow.STOP:
                return
            _step(ctx, "Annullamento gol", deferred.retry_cancel_message)
            _step(ctx, "INIZIO PARTITA", phases.announce_kickoff)
            _step(ctx, "Recupero gol", goals.catch_up_goals)
            _step(ctx, "HALF TIME", phases.announce_halftime)
            _step(ctx, "SECONDO TEMPO", phases.announce_second_half)
            _step(ctx, "SUPPLEMENTARI", phases.announce_extra_time)
            _step(ctx, "RIGORI", phases.announce_shootout)
            flow = _step(ctx, "Gol", goals.handle_goals)
            if flow is Flow.CONTINUE:
                continue
            if flow is Flow.STOP:
                return
            flow = _step(ctx, "FINE PARTITA", finish.handle_finish)
            if flow is Flow.CONTINUE:
                continue
            if flow is Flow.STOP:
                return
            _step(ctx, "Marcatori", goals.fix_scorers)
            _step(ctx, "Cambi", substitutions.handle_substitutions)
            _step(ctx, "Espulsioni", incidents.announce_red_cards)
            _step(ctx, "Rigori sbagliati", incidents.announce_failed_penalties)

        except Exception as e:
            log_line("ERROR", "SYSTEM", f"Ciclo live fallito: {e}")
            ctx.sleep_time = settings.POLL_SECONDS

        finally:
            if (
                isinstance(ctx.state, dict)
                and not ctx.state.get("_reset_done")
                and (ctx.state_changed or ctx.state.get("_gist_dirty"))
            ):
                with gist.background():          # il polling non aspetta GitHub
                    gist.salva_stato_su_gist(ctx.state)

        # il tempo gia' speso nel ciclo (ESPN, Telegram, Gist) conta come attesa: cadenza fissa
        spent = time.monotonic() - cycle_started
        time.sleep(max(1.0, ctx.sleep_time - spent))


# ==============================================================================
# MAIN
# ==============================================================================
def main():
    channel = os.getenv("LIVE_SCORE_CHANNEL_NAME", "Juventus Reborn")
    graphics = "on" if settings.GOAL_GRAPHICS_ENABLED else "off"
    log_line(
        "START",
        "SYSTEM",
        f"Live Score avviato | team_id={settings.TEAM_ID} | canale={channel} | grafiche={graphics}",
    )

    # Il workflow può aver già sincronizzato i loghi prima di pubblicarli.
    # Il sync gira in background e non ritarda mai la ricerca della partita: a
    # stagione completa controlla solo i loghi senza mono, il catalogo intero solo
    # quando manca ancora qualche pack della stagione (vedi logos.sync_logos).
    if settings.GOAL_GRAPHICS_ENABLED and os.getenv('FCLOGO_SYNC_DONE', '').strip().lower() != 'true':
        threading.Thread(target=_sync_logos_background, name="fclogo-sync", daemon=True).start()

    avvia_ciclo_partita()


def _sync_logos_background():
    try:
        report = fclogo_sync.sync_logos()
        log_line("DEBUG", "GRAPHICS", report.summary())
        for warning in report.errors:
            log_line("WARN", "GRAPHICS", f"FCLogo: {warning}")
    except Exception as exc:
        # Un problema del catalogo grafico non deve mai bloccare il live.
        log_line("WARN", "GRAPHICS", f"FCLogo non sincronizzato: {exc}")
