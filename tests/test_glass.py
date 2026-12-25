"""幕墙输入、评分隔离、实际双目几何及离线回放包。"""
import json
import math
import os
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import cv2
import numpy as np

from sim3d.glass import DEFAULT, VIEWS, GlassLab, score, validate
from sim3d.glass_edges import segment
from sim3d.source import DEFAULT_REPO


class GlassTests(unittest.TestCase):
    def test_inputs(self):
        self.assertEqual(validate(DEFAULT), DEFAULT)
        old={k:v for k,v in DEFAULT.items() if k not in ('sun','transmit','building')}
        self.assertEqual(validate(old), DEFAULT)
        with self.assertRaises(ValueError):
            validate(dict(DEFAULT,building='home',d=1.9))
        for key,value in [('d', float('nan')), ('angle', 85), ('z', True), ('opaque', .5),
                          ('sun','night'),('building','unknown'),('transmit',-1),
                          ('transmit',101),('model','not permitted')]:
            with self.assertRaises(ValueError):
                validate(dict(DEFAULT,**{key:value}))

    def test_blank_and_duplicate(self):
        self.assertEqual(segment(np.zeros((540,960,3),np.uint8)),[])
        q=[[20,30],[100,30],[100,150],[20,150]]
        items=[dict(polygon=q),dict(polygon=q)]
        self.assertEqual(score(items,[dict(polygon=q,id='pane')]),1)
        self.assertEqual(sum('id' in item for item in items),1)

    def test_calibrated_images(self):
        lab=GlassLab(Path(os.environ.get('UAV_VISION',DEFAULT_REPO)))
        try:
            glass=lab.observe(DEFAULT)
            panel=lab.observe(dict(DEFAULT,opaque=1))
            self.assertFalse(glass['approach_allowed'])
            self.assertEqual(len(glass['truth']),3)
            center=next(x for x in glass['items'] if x.get('id')=='2F-09')
            self.assertAlmostEqual(center['distance'],glass['reference_m'],delta=.2)
            self.assertLess(center['corner_px'],4)
            self.assertNotEqual(glass['images'][0],glass['images'][1])
            self.assertNotEqual(glass['images'][0],panel['images'][0])
            self.assertEqual(glass['truth'],panel['truth'])
            self.assertFalse(lab.observe(dict(DEFAULT,d=2))['truth'])
            with ZipFile(BytesIO(lab.clip(DEFAULT))) as z:
                manifest=json.loads(z.read('clip.json'))
                self.assertEqual(len(manifest['frames']),20)
                self.assertEqual(manifest['camera']['size'],[960,540])
                self.assertNotIn('truth',manifest)
                for i,row in enumerate(manifest['frames']):
                    self.assertAlmostEqual(row['t_cap'],100+i*.1)
                    self.assertEqual(np.shape(row['T_WC']),(4,4))
                    self.assertNotEqual(z.getinfo(row['left']).CRC,z.getinfo(row['right']).CRC)
            self.check_residence(lab)
        finally:
            lab.renderer.close()

    def check_residence(self, lab):
        def home(view, **settings):
            p=dict(DEFAULT,building='home',**VIEWS[view])
            return validate(dict(p,**settings))

        for view, name in [('balcony','2F-balcony-2'), ('small','2F-small'), ('open','3F-open'),
                           ('grid','2F-vent-1'), ('corner','2F-right-1'), ('lobby','1F-door1-2')]:
            result=lab.observe(home(view))
            pane=next(x for x in result['truth'] if x['id']==name)
            self.assertFalse(result['approach_allowed'])
            self.assertIsNone(result['reference_m'])
            self.assertAlmostEqual(pane['glass_m']-pane['reference_m'], .0325)
            if view=='corner':
                self.assertAlmostEqual(pane['glass_m'],5.8+5.5*math.tan(math.radians(30))-6.955)
            if view=='open':
                self.assertAlmostEqual(pane['normal'][0],-math.cos(math.radians(37)))
            if view=='balcony':
                self.assertAlmostEqual(pane['glass_m'],5.79)
                self.assertFalse(any('-low-' in x['id'] for x in result['truth']))
        images=set()
        for sun in ('soft','cloud','east','noon','west'):
            dark=lab.observe(home('grid',sun=sun,transmit=0))
            clear=lab.observe(home('grid',sun=sun,transmit=100))
            self.assertEqual(dark['truth'],clear['truth'])
            self.assertNotEqual(dark['images'][0],clear['images'][0])
            images.add(clear['images'][0])
        self.assertEqual(len(images),5)
        panel=lambda t:lab.observe(home('grid',opaque=1,transmit=t))['images'][0]
        self.assertEqual(panel(0),panel(100))
        with ZipFile(BytesIO(lab.clip(home('open',sun='west',transmit=10)))) as z:
            truth=json.loads(z.read('truth.json'))
            self.assertEqual(truth['scene']['transmit'],10)
            self.assertEqual(len(truth['frames']),20)
            for frame in truth['frames']:
                self.assertTrue(any(x['id']=='3F-open' for x in frame['panes']))
        self.assertEqual(lab.observe(DEFAULT)['matched'],3)
