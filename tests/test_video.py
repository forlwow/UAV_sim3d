import struct
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from sim3d.interactive import atomic
from sim3d.video import latest, packet, stream


class PreviewTests(unittest.TestCase):
    def test_same_frame(self):
        with tempfile.TemporaryDirectory() as root:
            f = Path(root)/'snapshot.bin'
            self.assertIsNone(latest(f))
            meta, image = b'{"seq":1}', b'\xff\xd8\n\xfe\xff\xd9'
            atomic(f, meta+b'\n'+image)
            frame = latest(f)
            self.assertIsNone(latest(f, frame[0]))
            before = time.monotonic_ns()/1e6
            data = packet(frame)
            size, length, stamp, age = struct.unpack('!IIdd', data[:24])
            self.assertEqual((size,length), (len(image),len(meta)))
            self.assertEqual(data[24:], meta+image)
            self.assertLessEqual(before,stamp)
            self.assertLessEqual(stamp,time.monotonic_ns()/1e6)
            self.assertGreaterEqual(age,0)

    def test_latest_and_end(self):
        with tempfile.TemporaryDirectory() as root:
            out = Path(root)
            f = out/'hud.jpg'
            for i in range(3):
                atomic(f,bytes([i]))
            state = MagicMock(side_effect=[True,False])
            handler = MagicMock()
            stream(handler,SimpleNamespace(output=out,running=state),out,'hud')
            handler.wfile.write.assert_called_once()
            self.assertEqual(handler.wfile.write.call_args[0][0][24:],bytes([2]))
            handler.wfile.reset_mock()
            stream(handler,SimpleNamespace(output=None,running=state),out,'hud')
            handler.wfile.write.assert_not_called()

    def test_compact(self):
        import cv2
        import numpy as np
        from sim3d.video import compact_frame
        frame = np.full((540,960,3),120,np.uint8)
        ok, jpeg = cv2.imencode('.jpg',frame)
        self.assertTrue(ok)
        stamp, meta, data = compact_frame((123,b'{"pick":{}}',jpeg.tobytes()))
        self.assertEqual((123,b'{"pick":{}}'),(stamp,meta))
        self.assertEqual(cv2.imdecode(np.frombuffer(data, np.uint8),1).shape,(396,704,3))
