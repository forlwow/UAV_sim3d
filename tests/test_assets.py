import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sim3d import assets


class Assets(unittest.TestCase):
    def test_manifest(self):
        counts = {group: 0 for group in assets.GROUPS if group != 'all'}
        for name, spec in assets.FILES.items():
            self.assertFalse(Path(name).is_absolute())
            self.assertNotIn("..", Path(name).parts)
            self.assertRegex(spec['sha256'], r'^[a-f0-9]{64}$')
            self.assertTrue(spec['url'].startswith('https://dl.polyhaven.org/file/ph-assets/'))
            for group in spec['groups']:
                counts[group] += 1
        self.assertEqual(counts, {'glass': 2, 'unity': 2, 'dxr': 22, 'optics': 2})

    def test_cached_repair_and_failure(self):
        name = 'test/demo.hdr'
        spec = dict(url='https://example.invalid', sha256=hashlib.sha256(b'good').hexdigest())
        with TemporaryDirectory() as directory, patch.dict(assets.FILES, {name: spec}), \
                patch.object(assets.subprocess, 'run') as run:
            root = Path(directory)
            dest = root / name
            dest.parent.mkdir()
            dest.write_bytes(b'bad')
            with self.assertRaises(RuntimeError):
                assets.ensure(name, root=root, check=True)
            run.assert_not_called()
            with self.assertRaises(RuntimeError):
                assets.ensure(name, root=root)
            self.assertEqual(dest.read_bytes(), b'bad')
            self.assertEqual(list(dest.parent.iterdir()), [dest])

            def download(cmd, check):
                Path(cmd[cmd.index('-o')+1]).write_bytes(b'good')

            run.side_effect = download
            self.assertEqual(assets.ensure(name, root=root).read_bytes(), b'good')
            run.reset_mock()
            self.assertEqual(assets.ensure(name, root=root), dest)
            run.assert_not_called()
