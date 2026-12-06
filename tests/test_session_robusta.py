import unittest
from unittest.mock import patch

from livescore.match import session


class StepTests(unittest.TestCase):
    def test_step_swallows_errors(self):
        def broken(_ctx):
            raise RuntimeError("rotto")
        self.assertIsNone(session._step(None, "Prova", broken))
        self.assertEqual(session._step(None, "Prova", lambda _c: 5), 5)


class RestartTests(unittest.TestCase):
    def test_resume_match_from_gist_when_search_is_empty(self):
        state = {"event_id": "9", "league_slug": "ita.1", "league_name": "Serie A", "sent_periods": ["1H"]}
        data = {"header": {"competitions": [{"competitors": [{"id": "111"}]}]}}
        with patch.object(session.espn_client, "trova_partita_oggi", return_value=None), \
                patch.object(session.gist, "leggi_stato_da_gist", return_value=(True, state)), \
                patch.object(session.espn_client, "fetch_evento", return_value=data):
            partita = session._trova_partita("111")
        self.assertEqual(partita["event_id"], "9")
        self.assertEqual(partita["competitors"], [{"id": "111"}])

    def test_finished_match_in_gist_is_not_resumed(self):
        state = {"event_id": "9", "league_slug": "ita.1", "sent_periods": ["FT"]}
        with patch.object(session.espn_client, "trova_partita_oggi", return_value=None), \
                patch.object(session.gist, "leggi_stato_da_gist", return_value=(True, state)), \
                patch.object(session, "SEARCH_ATTEMPTS", 1):
            self.assertIsNone(session._trova_partita("111"))

    def test_gist_read_retries_before_giving_up(self):
        answers = [(False, None), (True, {"event_id": "9"})]
        with patch.object(session.gist, "leggi_stato_da_gist", side_effect=answers), \
                patch.object(session, "GIST_PAUSE", 0):
            self.assertEqual(session._leggi_stato(), (True, {"event_id": "9"}))


if __name__ == "__main__":
    unittest.main()


class FineWorkerTests(unittest.TestCase):
    def test_killed_worker_falls_back_to_fast_cutout(self):
        import threading
        from types import SimpleNamespace
        from PIL import Image
        from livescore.graphics import phase_layers
        job = {'event': threading.Event(), 'png': None}
        killed = SimpleNamespace(returncode=-9, stderr='Killed')
        with patch.object(phase_layers, '_worker', return_value=killed):
            phase_layers._run_fine(job, Image.new('RGB', (8, 8)))
        self.assertTrue(job['event'].is_set())
        self.assertIsNone(job['png'])
