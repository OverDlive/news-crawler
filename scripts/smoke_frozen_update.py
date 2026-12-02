"""Update a real one-file process, including its parent bootloader.

All binaries, profiles and data are isolated. The bot record uses a synthetic
value and no news keywords; close the window before its update-check timer.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app_updates import ps_literal
from security_profiles import CATALOG_VERSION, FINANCIAL_CATALOG_VERSION
from telegram_notifications import TelegramNotifications
from version import VERSION


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source-exe', type=Path, help='Exercise an older updater using an absolute data path')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='news-frozen-update-') as directory:
        # GitHub runners expose TEMP through RUNNER~1, but Get-Process.Path
        # reports the long path. Normalize before matching owned processes.
        folder = Path(directory).resolve()
        target = folder / "한글 App's" / 'NewsMonitor.exe'
        target.parent.mkdir()
        shutil.copy2(args.source_exe or ROOT / 'dist/NewsMonitor.exe', target)
        old_digest = hashlib.sha256(target.read_bytes()).hexdigest()
        launch_dir = folder / "시작 폴더's"
        launch_dir.mkdir()
        data = launch_dir / '운영 data'
        data.mkdir()
        (data / 'settings.json').write_text(json.dumps({
            'keywords': [], 'institution_catalog_version': CATALOG_VERSION,
            'financial_catalog_version': FINANCIAL_CATALOG_VERSION}), encoding='utf-8')
        telegram = TelegramNotifications(data)
        with telegram.connect() as db:
            db.execute("UPDATE settings SET token='synthetic', bot_id=1, username='fixture_bot', chat_id=-100, enabled=1")
            db.execute("INSERT INTO chats VALUES (-100, 'Fixture room', 'supergroup')")
        staged = target.parent / '.news-update-fixture.exe'
        shutil.copy2(ROOT / 'tmp/installer-smoke/NewsMonitor-Setup-Smoke.exe', staged)
        major, minor, patch = map(int, VERSION.split('.'))
        pending = target.with_name(target.name + '.pending.json')
        pending.write_text(json.dumps({
            'version': f'v{major}.{minor}.{patch + 1}', 'kind': 'installer',
            'file': staged.name, 'sha256': hashlib.sha256(staged.read_bytes()).hexdigest()}),
            encoding='utf-8')
        environment = dict(os.environ, LOCALAPPDATA=str(folder / 'profile'))
        log = data / 'monitor.log'
        data_arg = str(data) if args.source_exe else data.name
        process = subprocess.Popen([str(target), '--data-dir', data_arg], env=environment, cwd=launch_dir)
        close = ('Get-Process | '
                 f'Where-Object {{ $_.ProcessName -eq \'NewsMonitor\' -and $_.Path -ieq {ps_literal(target)} }} | '
                 'ForEach-Object { [void]$_.CloseMainWindow() }')
        stop = ('Get-Process | '
                f'Where-Object {{ $_.ProcessName -eq \'NewsMonitor\' -and $_.Path -ieq {ps_literal(target)} }} | '
                'Stop-Process -Force -ErrorAction SilentlyContinue')
        def powershell(command):
            return subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive',
                                   '-Command', command], check=True, timeout=10)
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline:
                text = log.read_text(encoding='utf-8') if log.exists() else ''
                if 'News monitor started' in text:
                    powershell(close)
                    break
                time.sleep(.05)
            else:
                error = target.parent / 'update.log'
                raise AssertionError(error.read_text(encoding='utf-8-sig') if error.exists()
                                     else 'Frozen update did not restart')
            process.wait(timeout=10)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if (not pending.exists() and not Path(str(pending) + '.applying').exists()
                        and 'News monitor closing' in log.read_text(encoding='utf-8')):
                    break
                time.sleep(.1)
            else:
                raise AssertionError('Update metadata was not finalized or restarted window did not close')
            assert target.read_bytes() == (ROOT / 'dist/NewsMonitor.exe').read_bytes()
            assert hashlib.sha256(target.with_name(target.name + '.previous').read_bytes()).hexdigest() == old_digest
            assert 'ERROR' not in log.read_text(encoding='utf-8')
            assert not (target.parent / 'update.log').exists()
            assert not (target.parent / data.name).exists()
            config = telegram.settings()
            assert config['has_token'] and config['enabled']
            assert config['username'] == 'fixture_bot' and config['chat_id'] == -100
            assert telegram.chats()[0]['id'] == -100
        finally:
            powershell(stop)
            if process.poll() is None:
                process.kill()
                process.wait()
            # Stop-Process returns before all inherited file handles are closed.
            deadline = time.monotonic() + 5
            while target.exists() and time.monotonic() < deadline:
                try:
                    with target.open('ab'):
                        pass
                    # The EXE may release its image before the log flush.
                    if log.exists():
                        with log.open('ab'):
                            pass
                    break
                except PermissionError:
                    time.sleep(.1)
    print('Real frozen parent exit, installer readiness and GUI restart passed.')


if __name__ == '__main__':
    main()
