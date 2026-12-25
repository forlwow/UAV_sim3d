import logging
import unittest

from sim3d.console import fit
from sim3d.terminal import Pilot, MOTION, FlightOutput, status


class PilotTests(unittest.TestCase):
    def setUp(self):
        self.pilot = Pilot()

    def keys(self, seg, *keys, now=1.):
        return list(self.pilot.dispatch('gate', seg, keys, now))

    def test_review_takeover(self):
        for key in MOTION:
            self.assertEqual(self.keys('patrol_review',key), ['m'])
            self.assertEqual(self.keys('manual',now=1.2), [key])
            self.assertEqual(self.keys('manual',now=1.3), [])

    def test_automatic_and_manual(self):
        for seg in ('wait','patrol_scan','patrol_transit','align','commit','hold'):
            for key in MOTION:
                self.assertEqual(self.keys(seg,key), [key])
                self.assertEqual(self.keys('manual',now=1.2), [key])
        self.assertEqual(self.keys('manual','t','n','j'), ['t','n','j'])

    def test_no_stale_motion(self):
        self.keys('patrol_review','w')
        self.assertEqual(self.keys('manual',now=2.), [])
        self.keys('align','d')
        self.assertEqual(self.keys('manual','j'),['j'])
        self.assertEqual(self.keys('manual'),[])
        self.keys('commit','q')
        self.assertEqual(self.keys('dash','q','e','w','l'),['l'])
        self.assertEqual(self.keys('manual'), [])

    def test_review_line(self):
        for part in ['y',' ','7','\x7f','8','\n','y 12\n','n\n']:
            self.assertEqual(self.keys('patrol_review',part),[part])
        self.assertEqual(self.pilot.reply,'')
        self.assertEqual(self.keys('manual','n\n'),[])
        self.assertEqual(self.keys('commit','y\n'),[])
        self.assertEqual(self.keys('patrol_review','y','m'),['y','m'])
        self.assertEqual(self.keys('manual',' '),[' '])

    def test_single_line(self):
        out=FlightOutput()
        for i in range(30):
            out.handle(logging.LogRecord('rosout.flight_progress',logging.INFO,'',1,str(i),(),None))
        self.assertEqual(out.snapshot(),('29',[]))
        out.handle(logging.LogRecord('rosout',logging.WARNING,'',1,'任务开始',(),None))
        self.assertEqual(out.snapshot(),('',[(1,'任务开始')]))
        self.assertEqual(fit('手动\nWXYZ',7),'手动 W')

    def test_mode_prompt(self):
        tel=dict(phase='gate',gate=dict(seg='manual',mode='dash'),patrol=dict(state='paused'))
        title,hint=status(dict(tel=tel),True,None)
        self.assertIn('暂停',title)
        self.assertIn('N 转冲刺',hint)
        tel['gate']['seg']='commit'
        tel['gate']['plan']=dict(need_confirm=True)
        self.assertIn('Y',status(dict(tel=tel),True,None)[1])
