"""Offline checks for the QTC update center. Run with python _core/tests/qtc_install.py."""
import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import qtc_sync as sync


def demo_release(sync):
    release = 'r-123456789abc'
    pointer = dict(release=release, manifest=f'releases/{release}/manifest.json',
                   contentHash='abc', publishedAt='2026-01-01')
    result = {
        'demo.json': sync.encode(dict(id='demo', entries=[dict(id='a', tags='blue sky', image='test.png')])),
        'codexes.json': sync.encode([dict(id='demo', title='Demo', entryCount=1, imagedCount=1)]),
        'updates.json': sync.encode([]),
    }
    files = {k: dict(sha256=sync.sha(v), size=len(v)) for k, v in result.items()}
    result['current.json'] = sync.encode(pointer)
    result['manifest.json'] = sync.encode(dict(**pointer, files=files))
    return result


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        data = self.root / 'quicktagcloud'
        self.manager = sync.Sync(data, data / 'images', threading.RLock())
        self.book = data / 'demo.json'
        self.image = data / 'images/demo/test.png'
        self.online = True
        self.book_visible = []
        self.files = demo_release(sync)
        mock = patch.object(sync, 'get', self.fetch)
        mock.start()
        self.addCleanup(mock.stop)

    def fetch(self, path, limit, progress=None):
        if path.startswith('/images/'):
            self.book_visible.append(self.manager.view()['hasBooks'] and self.book.is_file())
            if not self.online:
                raise OSError('offline')
            with io.BytesIO() as stream:
                Image.new('RGB', (3, 3)).save(stream, 'PNG')
                return stream.getvalue()
        return self.files[path.split('/')[-1]]

    def action(self, name, *, images=False, expect_error=False):
        state = self.manager.view()
        token = (state.get('plan') or {}).get('token')
        if name == 'repair':
            token = state['scanToken']
        if name == 'rollback':
            token = state['version']
        result = self.manager.start(dict(action=name, token=token, images=images))
        self.assertTrue(result['ok'], result)
        self.manager.worker.join(10)
        state = self.manager.view()
        self.assertFalse(state['busy'])
        self.assertEqual(bool(state.get('error')), expect_error, state.get('error'))
        return state

    def install(self, images=False):
        self.assertTrue(self.action('check')['plan']['freshInstall'])
        self.assertEqual(self.action('preview')['plan']['added'], 1)
        state = self.action('apply', images=images)
        self.assertTrue(state['hasBooks'])
        self.assertEqual(self.manager.recent(), {'demo': {'a'}})
        return state

    def test_deferred_images(self):
        self.assertEqual(self.install()['pending'], 1)
        self.assertFalse(self.book_visible)
        self.assertEqual(self.action('scan')['missing'], 1)
        self.assertEqual(self.action('repair')['pending'], 0)
        sync.verify_image(self.image.read_bytes())

    def test_books_ready_before_images_and_retry(self):
        self.online = False
        self.assertEqual(self.install(images=True)['missing'], 1)
        self.assertEqual(self.book_visible, [True])
        self.online = True
        self.assertEqual(self.action('repair')['pending'], 0)
        self.assertFalse(self.action('rollback')['hasBooks'])

    def test_immediate_images(self):
        self.assertEqual(self.install(images=True)['pending'], 0)
        self.assertEqual(self.book_visible, [True])
        sync.verify_image(self.image.read_bytes())

    def test_missing_entries_and_local_edits(self):
        self.install()
        self.book.write_bytes(sync.encode(dict(id='demo', entries=[dict(id='local')])))
        self.assertTrue(self.action('check')['plan'])
        self.assertEqual(self.action('preview')['plan']['added'], 1)
        self.action('apply')
        self.assertEqual(set(sync.entries(sync.read(self.book), 'demo')), {'local', 'a'})
        self.assertIsNone(self.action('check')['plan'])

    def test_missing_book(self):
        self.install()
        self.book.unlink()
        self.assertEqual(self.action('check')['plan']['files'][0]['name'], 'demo.json')
        self.action('preview')
        self.action('apply')
        self.assertEqual(self.book.read_bytes(), self.files['demo.json'])

    def test_invalid_book_preserved(self):
        self.install()
        self.book.write_bytes(b'{')
        self.assertIn('demo.json', self.action('check', expect_error=True)['error'])
        self.assertEqual(self.book.read_bytes(), b'{')

    def test_legacy_image_path_and_reset(self):
        with patch.dict(os.environ, LORA_MENU_DATA=str(self.root),
                        LORA_MENU_QTC_IMG_DIR='', LORA_MENU_QTC_DATA_DIR=''):
            import prompt_craft_hub as hub
            data = self.manager.data
            config = self.root / 'qtc_paths.json'
            sync.atomic(data / 'codexes.json', self.files['codexes.json'])
            folder = self.root / 'photos'
            sync.atomic(self.manager.state_file, sync.encode(dict(imagesDir=str(folder))))
            with patch.multiple(hub, _PLUGIN_DATA_DIR=self.root, _QTC_DEFAULT_DATA_DIR=data,
                                _QTC_PATHS_FILE=config):
                self.assertEqual(hub._qtc_previous_images(), data / 'images')
                self.assertFalse(folder.exists())
                folder.mkdir()
                with patch.object(hub, '_QTC_LEGACY_IMG_ROOT', hub._qtc_previous_images()):
                    self.assertEqual(hub._qtc_resolve_paths()[1], folder)
                    with patch.dict(os.environ, LORA_MENU_QTC_IMG_DIR=str(data / 'other')):
                        self.assertEqual(hub._qtc_resolve_paths()[1], data / 'other')
                    config.write_bytes(b'{}')
                    self.assertEqual(hub._qtc_resolve_paths()[1], data / 'images')


if __name__ == '__main__':
    unittest.main()
