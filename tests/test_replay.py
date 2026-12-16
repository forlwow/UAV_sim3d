import base64
import json
from pathlib import Path
import tempfile
import unittest

import cv2
import numpy as np

from sim3d.replay import build, thumbnail


class ReplayTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.out = Path(root.name)
        (self.out/'meta.json').write_text('{"scenario":"preview"}')
        (self.out/'media').mkdir()

    def test_single_file_preserves_every_channel_and_reuses_identical_frames(self):
        frame = {'t': 0}
        for i, key in enumerate(('view','left','right')):
            frame[key] = 'media/'+key+'.jpg'
            self.assertTrue(cv2.imwrite(str(self.out/frame[key]), np.full((20, 32, 3), 40*i, np.uint8)))
        (self.out/'frames.jsonl').write_text('\n'.join(json.dumps(dict(frame, t=t)) for t in (1,0)))
        dest = build(self.out)
        for path in (self.out/'media').glob('*.jpg'):
            path.unlink()
        page = dest.read_text()
        data = json.loads(page.split('<script id="recording" type="application/json">')[1].split('</script>')[0])
        self.assertEqual(len(data['images']), 3)
        self.assertEqual([row['t'] for row in data['frames']], [0,1])
        for row in data['frames']:
            for i,key in enumerate(('view','left','right')):
                encoded = base64.b64decode(data['images'][row['backup'][key]], validate=True)
                decoded = cv2.imdecode(np.frombuffer(encoded, dtype=np.uint8), cv2.IMREAD_COLOR)
                self.assertEqual(decoded.shape, (10,16,3))
                self.assertAlmostEqual(decoded.mean(), 40*i, delta=1)

    def test_live_starts_before_first_frame(self):
        self.assertIn('"live":true', build(self.out, live=True).read_text())

    def test_no_external_files(self):
        (self.out/'media'/'link.jpg').symlink_to(self.out/'meta.json')
        for name in ('../pic.jpg','media/../../pic.jpg','media/link.jpg','/tmp/image.jpg'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, '非法回放图片路径'):
                thumbnail(self.out, name)


if __name__ == '__main__':
    unittest.main()
