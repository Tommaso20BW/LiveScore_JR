"""Pose dei gol a rotazione: il giocatore non ripete la stessa posa finché ne ha altre."""
import unittest
from unittest.mock import patch

from livescore import settings
from livescore.graphics import goal, pose_rotation


class PoseRotationTests(unittest.TestCase):
    def setUp(self):
        pose_rotation.reset_for_tests()
        p1, p2 = patch.object(settings, 'GH_PAT', ''), patch.object(settings, 'GIST_ID', '')
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)
        self.addCleanup(pose_rotation.reset_for_tests)

    def test_gira_tutte_prima_di_ripetere(self):
        pool = ('arms_crossed', 'pointing', 'scream', 'point_sky', 'shush')
        got = [goal.choose_pose(f'm{i}|1_0', None, pool, 'kenan_yildiz') for i in range(10)]
        self.assertEqual(set(got[:5]), set(pool))           # 5 gol: 5 pose diverse
        self.assertEqual(got[5:], got[:5])                  # poi stesso giro, la più vecchia prima

    def test_stesso_gol_stessa_posa(self):
        pool = ('arms_crossed', 'pointing', 'scream')
        a = goal.choose_pose('m1|1_0', None, pool, 'kenan_yildiz')
        goal.choose_pose('m1|2_0', None, pool, 'kenan_yildiz')
        self.assertEqual(goal.choose_pose('m1|1_0', None, pool, 'kenan_yildiz'), a)   # grafica rifatta

    def test_giocatori_separati_e_posa_scelta_a_mano(self):
        pool = ('arms_crossed', 'pointing')
        a = goal.choose_pose('m1|1_0', None, pool, 'kenan_yildiz')
        b = goal.choose_pose('m1|1_1', None, pool, 'dusan_vlahovic')
        self.assertIn(b, pool)
        self.assertNotEqual(goal.choose_pose('m2|1_0', None, pool, 'kenan_yildiz'), a)
        self.assertEqual(goal.choose_pose('m3|1_0', 'pointing', pool, 'kenan_yildiz'), 'pointing')

    def test_storico_dal_gist(self):
        pool = ('arms_crossed', 'pointing', 'scream')
        with patch.object(pose_rotation, '_read', return_value={'players': {'kenan_yildiz': ['scream', 'pointing']}}):
            self.assertEqual(goal.choose_pose('m9|1_0', None, pool, 'kenan_yildiz'), 'arms_crossed')

    def test_pose_gia_inviate_sul_canale(self):
        """Senza storico nel Gist si parte dalle pose delle ultime partite: Woltemade ha già fatto
        Urlo e Indica, Boga due volte Urlo."""
        pool = ('arms_crossed', 'pointing', 'scream', 'point_sky', 'shush')
        got = {goal.choose_pose(f'w{i}|1_0', None, pool, 'nick_woltemade') for i in range(3)}
        self.assertEqual(got, {'arms_crossed', 'point_sky', 'shush'})
        self.assertNotEqual(goal.choose_pose('b1|1_0', None, pool, 'jeremie_boga'), 'scream')


if __name__ == '__main__':
    unittest.main()
