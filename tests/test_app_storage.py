import json
from pathlib import Path
import sqlite3
from contextlib import closing
import tempfile
import unittest
from unittest.mock import patch

from app_storage import migrate_data, resolve_data_directory
from kakao_notifications import Notifications
from telegram_notifications import TelegramNotifications


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        # Windows runners may expose TEMP through an 8.3 alias (RUNNER~1).
        self.root = Path(self.temp.name).resolve()
        self.source = self.root / 'old' / 'data'
        self.source.mkdir(parents=True)
        self.settings = {'telegram': {'token': 'test-only', 'chat_id': '123'},
                         'keywords': [{'query': '한국전력 AND 보안'}]}
        (self.source / 'settings.json').write_text(json.dumps(self.settings), encoding='utf-8')
        self.target = self.root / 'user' / 'data'

    def test_backup_preserves_settings_auxiliary_files_and_committed_wal(self):
        (self.source / 'bot.json').write_text('{"test": true}')
        with closing(sqlite3.connect(self.source / 'news.sqlite3')) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE news (title TEXT)')
            db.execute("INSERT INTO news VALUES ('보존 테스트')")
            db.commit()
            migrate_data(self.source, self.target)
        for folder in [self.source, self.target, next((self.target.parent / 'backups').iterdir())]:
            self.assertEqual(json.loads((folder / 'settings.json').read_text()), self.settings)
            self.assertTrue((folder / 'bot.json').exists())
            with closing(sqlite3.connect(folder / 'news.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT title FROM news').fetchone()[0], '보존 테스트')

    def test_existing_data_is_never_overwritten(self):
        self.target.mkdir(parents=True)
        (self.target / 'settings.json').write_text('new data')
        migrate_data(self.source, self.target)
        self.assertEqual((self.target / 'settings.json').read_text(), 'new data')
        self.assertFalse((self.target.parent / 'backups').exists())

    def test_failed_copy_does_not_publish_partial_data(self):
        with patch('app_storage.shutil.copytree', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                migrate_data(self.source, self.target)
        self.assertFalse(self.target.exists())
        self.assertTrue((self.source / 'settings.json').exists())
        self.assertEqual(len(list((self.target.parent / 'backups').iterdir())), 1)
        migrate_data(self.source, self.target)
        self.assertTrue(self.target.exists())

    def test_bad_settings_abort_without_creating_defaults(self):
        (self.source / 'settings.json').write_text('broken')
        with self.assertRaises(ValueError):
            migrate_data(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_installer_marker_and_source_demo_explicit_isolation(self):
        app = self.root / 'installed'
        app.mkdir()
        (app / 'migration-source.txt').write_text(str(self.source), encoding='utf-8')
        with patch('app_storage.user_directory', return_value=self.target.parent):
            self.assertEqual(resolve_data_directory(app, frozen=True), self.target)
            self.assertEqual(resolve_data_directory(app, frozen=True), self.target)
            self.assertEqual(resolve_data_directory(app, demo=True, frozen=True), self.target.parent / 'demo_data')
            self.assertEqual(resolve_data_directory(app), app / 'data')
            self.assertEqual(resolve_data_directory(app, explicit=self.root), self.root)

    def test_missing_explicit_legacy_path_blocks_startup(self):
        app = self.root / 'installed'
        app.mkdir()
        (app / 'migration-source.txt').write_text(str(self.root / 'missing'), encoding='utf-8')
        with patch('app_storage.user_directory', return_value=self.target.parent):
            with self.assertRaises(ValueError):
                resolve_data_directory(app, frozen=True)

    def test_installer_request_replaces_active_data_once_and_backs_up_both_profiles(self):
        app = self.root / 'installed'
        app.mkdir()
        marker = app / 'migration-request.txt'
        marker.write_text(str(self.source), encoding='utf-8-sig')
        self.target.mkdir(parents=True)
        (self.target / 'settings.json').write_text('{"installed": true}', encoding='utf-8')
        for folder, label, room in [(self.source, 'portable', -100), (self.target, 'installed', -200)]:
            with TelegramNotifications(folder).connect() as db:
                db.execute('UPDATE settings SET token=?, username=?, chat_id=?, enabled=1', (label, label, room))
                db.execute("INSERT INTO chats VALUES (?, ?, 'supergroup')", (room, label))
            with Notifications(folder).connect() as db:
                db.execute('INSERT INTO recipients(name,token,enabled,registered) VALUES (?,?,1,1)', (label, label))

        with patch('app_storage.user_directory', return_value=self.target.parent):
            with patch.object(Path, 'unlink', side_effect=PermissionError('marker is read-only')):
                self.assertEqual(resolve_data_directory(app, frozen=True), self.target)
            record = json.loads((self.target / 'migration.json').read_text(encoding='utf-8'))
            self.assertEqual(json.loads((self.target / 'settings.json').read_text(encoding='utf-8')), self.settings)
            for folder, label, room in [(self.source, 'portable', -100), (Path(record['backup']), 'portable', -100),
                                        (self.target, 'portable', -100), (Path(record['previous']), 'installed', -200)]:
                telegram = TelegramNotifications(folder)
                config = telegram.settings()
                self.assertTrue(config['has_token'])
                self.assertTrue(config['enabled'])
                self.assertEqual((config['username'], config['chat_id']), (label, room))
                self.assertEqual(telegram.chats()[0]['id'], room)
                self.assertEqual(Notifications(folder).users(), [(1, label, 1)])

            TelegramNotifications(self.target).pause()
            self.assertEqual(resolve_data_directory(app, frozen=True), self.target)
            self.assertFalse(TelegramNotifications(self.target).settings()['enabled'])
            self.assertFalse(marker.exists())
            self.assertEqual(len(list((self.target.parent / 'backups').iterdir())), 2)

    def test_failed_install_import_restores_the_existing_data_and_can_retry(self):
        self.target.mkdir(parents=True)
        settings = self.target / 'settings.json'
        settings.write_text('{"installed": true}', encoding='utf-8')
        rename = Path.rename

        def fail_publication(path, target):
            if path.name.startswith('.migration-'):
                raise OSError('publication failed')
            return rename(path, target)

        with patch.object(Path, 'rename', fail_publication):
            with self.assertRaisesRegex(OSError, 'publication failed'):
                migrate_data(self.source, self.target, request='test-request')
        self.assertEqual(json.loads(settings.read_text(encoding='utf-8')), {'installed': True})
        migrate_data(self.source, self.target, request='test-request')
        self.assertEqual(json.loads(settings.read_text(encoding='utf-8')), self.settings)

    def test_interrupted_import_restores_existing_data_before_retrying(self):
        self.target.mkdir(parents=True)
        (self.target / 'settings.json').write_text('{"installed": true}', encoding='utf-8')
        previous = self.target.parent / 'backups' / 'installed-before-test-request'
        previous.parent.mkdir()
        self.target.rename(previous)
        with self.assertRaises(ValueError):
            migrate_data(self.root / 'drive-disconnected', self.target, request='test-request')
        self.assertEqual(json.loads((self.target / 'settings.json').read_text(encoding='utf-8')), {'installed': True})

    def test_legacy_marker_never_reimports_over_existing_data(self):
        app = self.root / 'installed'
        app.mkdir()
        (app / 'migration-source.txt').write_text(str(self.source), encoding='utf-8')
        self.target.mkdir(parents=True)
        with patch('app_storage.user_directory', return_value=self.target.parent):
            self.assertEqual(resolve_data_directory(app, frozen=True), self.target)
        self.assertFalse((self.target / 'settings.json').exists())


if __name__ == '__main__':
    unittest.main()
