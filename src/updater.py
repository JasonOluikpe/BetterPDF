import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QObject, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import QApplication, QMessageBox

from src.paths import is_writable
from build import VERSION


RELEASES_URL = 'https://api.github.com/repos/JasonOluikpe/BetterPDF/releases?per_page=30'
APP_NAME = 'BetterPDF'

MACOS = sys.platform == 'darwin'
WINDOWS = sys.platform == 'win32'

REQUEST_TIMEOUT = 10
IDLE_RETRY_MS = 500
USER_AGENT = f'{APP_NAME}-updater'
SYSTEM_CERTIFICATES = Path('/etc/ssl/cert.pem')


def asset_pattern(macos: bool) -> re.Pattern:
    return re.compile(r'arm64.*\.dmg$' if macos else r'\.zip$', re.IGNORECASE)


ASSET_PATTERN = asset_pattern(MACOS)


def is_compiled() -> bool:
    return '__compiled__' in globals() or bool(getattr(sys, 'frozen', False))


def parse_version(tag: str) -> tuple:
    parts = [int(part) for part in re.findall(r'\d+', tag)]
    # 1.0 and 1.0.0 are the same version
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


@dataclass
class Release:
    tag: str
    url: str


@dataclass
class Prepared:
    tag: str
    temp: Path
    source: Path


def _open(url: str):
    import ssl
    import urllib.request

    context = ssl.create_default_context()
    if MACOS and SYSTEM_CERTIFICATES.is_file():
        context.load_verify_locations(SYSTEM_CERTIFICATES)
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    return urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT, context=context)


def find_update() -> Optional[Release]:
    with _open(RELEASES_URL) as response:
        releases = json.load(response)

    current = parse_version(VERSION)
    best: Optional[Release] = None
    best_version: tuple = ()

    for release in releases:
        if release.get('draft') or release.get('prerelease'):
            continue
        version = parse_version(release.get('tag_name', ''))
        if not version or version <= current or version <= best_version:
            continue
        for asset in release.get('assets', []):
            if ASSET_PATTERN.search(asset.get('name', '')):
                best = Release(release['tag_name'], asset['browser_download_url'])
                best_version = version
                break
    return best


def executable_path() -> Path:
    return Path(QApplication.applicationFilePath()).resolve()


def macos_bundle(executable: Path) -> Optional[Path]:
    if len(executable.parents) > 2 and executable.parents[2].suffix == '.app':
        return executable.parents[2]
    return None


def install_problem(executable: Path) -> Optional[str]:
    if MACOS:
        bundle = macos_bundle(executable)
        if bundle is None:
            return 'not running from an app bundle'
        if '/AppTranslocation/' in str(bundle) or str(bundle).startswith('/Volumes/'):
            return f'move {APP_NAME} to your Applications folder first'
        if not os.access(bundle.parent, os.W_OK):
            return 'no permission to modify the app'
    elif not is_writable(executable.parent):
        return 'no permission to write to the install folder'
    return None


class CheckWorker(QThread):
    upToDate = pyqtSignal()
    blocked = pyqtSignal(str, str)
    found = pyqtSignal(object)
    failed = pyqtSignal()

    def __init__(self, executable: Path, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._executable = executable

    def run(self) -> None:
        try:
            release = find_update()
            if release is None:
                self.upToDate.emit()
                return
            problem = install_problem(self._executable)
            if problem is not None:
                self.blocked.emit(release.tag, problem)
                return
            self.found.emit(release)
        except Exception:
            self.failed.emit()


class DownloadWorker(QThread):
    status = pyqtSignal(str, bool, int)
    ready = pyqtSignal(object)
    failed = pyqtSignal()

    def __init__(self, release: Release, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._release = release

    def run(self) -> None:
        release = self._release
        temp: Optional[Path] = None
        try:
            temp = Path(tempfile.mkdtemp(prefix='betterpdf-update-'))
            archive = temp / Path(release.url).name
            self._download(release, archive)
            if self.isInterruptionRequested():
                shutil.rmtree(temp, ignore_errors=True)
                return

            self.status.emit(f'Installing {release.tag}', True, 0)
            source = self._unpack_macos(archive, temp) if MACOS else self._unpack_windows(archive, temp)
            self.ready.emit(Prepared(release.tag, temp, source))
        except Exception:
            if temp is not None:
                shutil.rmtree(temp, ignore_errors=True)
            self.failed.emit()

    def _download(self, release: Release, target: Path) -> None:
        last = -1
        with _open(release.url) as response, open(target, 'wb') as out:
            total = int(response.headers.get('Content-Length') or 0)
            done = 0
            while chunk := response.read(256 * 1024):
                if self.isInterruptionRequested():
                    return
                out.write(chunk)
                done += len(chunk)
                percent = done * 100 // total if total else 0
                if percent != last:
                    last = percent
                    suffix = f' {percent}%' if total else ''
                    self.status.emit(f'Downloading {release.tag}{suffix}', True, 0)

    @staticmethod
    def _unpack_windows(archive: Path, temp: Path) -> Path:
        extracted = temp / 'extracted'
        import zipfile

        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(extracted)
        exe = next(extracted.rglob(f'{APP_NAME}.exe'), None)
        if exe is None:
            raise RuntimeError(f'update archive has no {APP_NAME}.exe')
        return exe.parent

    @staticmethod
    def _unpack_macos(archive: Path, temp: Path) -> Path:
        mount = temp / 'mount'
        mount.mkdir()
        subprocess.run(
            ['hdiutil', 'attach', '-nobrowse', '-readonly', '-noverify',
             '-mountpoint', str(mount), str(archive)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            app = next(mount.glob('*.app'), None)
            if app is None:
                raise RuntimeError('disk image has no app')
            staged = temp / 'staged' / f'{APP_NAME}.app'
            staged.parent.mkdir()
            subprocess.run(['ditto', str(app), str(staged)], check=True)
            return staged
        finally:
            subprocess.run(['hdiutil', 'detach', '-force', str(mount)],
                           check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class UpdateChecker(QObject):
    statusChanged = pyqtSignal(str, bool, int)

    def __init__(self, window, parent: Optional[QObject] = None) -> None:
        super().__init__(parent or window)
        self._window = window
        self._worker: Optional[QThread] = None
        self._stopped = False

    def start(self) -> None:
        if self._stopped:
            return
        if not is_compiled():
            self._show_current()
            return

        self.statusChanged.emit('Checking for updates', True, 0)
        worker = CheckWorker(executable_path(), self)
        worker.upToDate.connect(self._show_current)
        worker.failed.connect(self._on_check_failed)
        worker.blocked.connect(self._on_blocked)
        worker.found.connect(self._on_found)
        self._worker = worker
        worker.start()

    def stop(self) -> None:
        self._stopped = True
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            if not worker.wait(3000):
                worker.terminate()
                worker.wait()

    def _show_current(self) -> None:
        self.statusChanged.emit(f'Current version: {APP_NAME} {VERSION}', False, 0)

    def _on_check_failed(self) -> None:
        self._report_failure('Could not check for updates')

    def _report_failure(self, text: str) -> None:
        self.statusChanged.emit(text, False, 6000)
        QTimer.singleShot(6000, self._show_current)

    def _on_blocked(self, tag: str, reason: str) -> None:
        self.statusChanged.emit(f'Update {tag} available, but {reason}', False, 10000)

    def _when_idle(self, action) -> None:
        # never interrupt a file dialog, print dialog or open menu
        if self._stopped:
            return
        if QApplication.activeModalWidget() is None and QApplication.activePopupWidget() is None:
            action()
        else:
            QTimer.singleShot(IDLE_RETRY_MS, lambda: self._when_idle(action))

    def _on_found(self, release: Release) -> None:
        self.statusChanged.emit(f'Update {release.tag} available', False, 0)
        self._when_idle(lambda: self._offer(release))

    def _offer(self, release: Release) -> None:
        if not self._ask(release.tag):
            return
        self.statusChanged.emit(f'Downloading {release.tag}', True, 0)
        worker = DownloadWorker(release, self)
        worker.status.connect(self.statusChanged)
        worker.failed.connect(lambda: self._report_failure('Update failed'))
        worker.ready.connect(lambda prepared: self._when_idle(lambda: self._install(prepared)))
        self._worker = worker
        worker.start()

    def _ask(self, tag: str) -> bool:
        box = QMessageBox(self._window)
        box.setWindowTitle(APP_NAME)
        box.setText(f'{APP_NAME} {tag} is available. You have {VERSION}.')
        box.setInformativeText(
            f'The update downloads in the background, then {APP_NAME} restarts '
            'and reopens your saved files.'
        )
        update = box.addButton('Update', QMessageBox.AcceptRole)
        later = box.addButton('Later', QMessageBox.RejectRole)
        # this appears unprompted, so a stray Enter must not start an update
        box.setDefaultButton(later)
        box.setEscapeButton(later)
        box.exec_()
        return box.clickedButton() is update

    def _install(self, prepared: Prepared) -> None:
        if not self._window.prepare_to_quit():
            shutil.rmtree(prepared.temp, ignore_errors=True)
            self.statusChanged.emit(f'Update {prepared.tag} postponed', False, 6000)
            return
        try:
            self._window.remember_open_files()
            if MACOS:
                self._launch_macos_helper(prepared)
            else:
                self._launch_windows_helper(prepared)
        except Exception:
            shutil.rmtree(prepared.temp, ignore_errors=True)
            self._report_failure('Update failed')
            return

        self._window.close_confirmed = True
        self.statusChanged.emit('Restarting', True, 0)
        QTimer.singleShot(400, self._window.close)

    @staticmethod
    def _launch_windows_helper(prepared: Prepared) -> None:
        exe = executable_path()
        script = prepared.temp / 'update.bat'
        script.write_text(
            '@echo off\r\n'
            f'robocopy "{prepared.source}" "{exe.parent}" /E /IS /IT /R:60 /W:1 '
            '/NFL /NDL /NJH /NJS /NP >nul\r\n'
            f'start "" "{exe}"\r\n'
            f'(goto) 2>nul & rmdir /s /q "{prepared.temp}"\r\n',
            encoding='utf-8',
        )
        flags = 0x00000008 | 0x00000200 | 0x08000000
        subprocess.Popen(
            ['cmd', '/c', str(script)],
            creationflags=flags, close_fds=True, cwd=tempfile.gettempdir(),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    @staticmethod
    def _launch_macos_helper(prepared: Prepared) -> None:
        bundle = macos_bundle(executable_path())
        if bundle is None:
            raise RuntimeError('not an app bundle')
        script = prepared.temp / 'update.sh'
        script.write_text(
            '#!/bin/sh\n'
            'PID="$1"; APP="$2"; NEW="$3"; TMP="$4"\n'
            'while kill -0 "$PID" 2>/dev/null; do sleep 0.5; done\n'
            'if ditto "$NEW" "$APP.new"; then\n'
            '  rm -rf "$APP.old"\n'
            '  if mv "$APP" "$APP.old" && mv "$APP.new" "$APP"; then\n'
            '    rm -rf "$APP.old"\n'
            '  else\n'
            '    rm -rf "$APP.new"\n'
            '    [ -d "$APP.old" ] && [ ! -d "$APP" ] && mv "$APP.old" "$APP"\n'
            '  fi\n'
            'fi\n'
            'xattr -dr com.apple.quarantine "$APP" 2>/dev/null\n'
            'open "$APP"\n'
            'rm -rf "$TMP"\n',
            encoding='utf-8',
        )
        subprocess.Popen(
            ['/bin/sh', str(script), str(os.getpid()), str(bundle), str(prepared.source), str(prepared.temp)],
            start_new_session=True, close_fds=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
