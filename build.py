import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

from src import remote_build


APP_NAME = 'BetterPDF'
EXECUTABLE_NAME = 'BetterPDF'
VERSION = 'v1.1'

MACOS = sys.platform == 'darwin'
WINDOWS = sys.platform == 'win32'

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'dist'
CACHE = ROOT / '.nuitka-cache'
TEMP = ROOT / '.nuitka-tmp'
LOGO = ROOT / 'assets' / 'logo.png'
WINDOWS_ICON = ROOT / 'assets' / 'logo.ico'
THEME = ROOT / 'src' / 'theme.py'
STYLE = ROOT / 'src' / 'style.qss'
GENERATED = ROOT / 'src' / '_stylesheet.py'
FLAGS = ('--mac', '--win', '--both', '--no-package', '--no-dmg')

DATA_PACKAGES = ('pptx', 'reportlab', 'pymupdf')


def make_icns(png: Path, target: Path) -> None:
    iconset = target.with_suffix('.iconset')
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)

    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            pixels = size * scale
            suffix = '@2x' if scale == 2 else ''
            subprocess.run(
                [
                    'sips', '-z', str(pixels), str(pixels), str(png),
                    '--out', str(iconset / f'icon_{size}x{size}{suffix}.png'),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )

    subprocess.run(
        ['iconutil', '-c', 'icns', str(iconset), '-o', str(target)],
        check=True,
    )


def stylesheet_is_embedded() -> bool:
    return 'src._stylesheet' in THEME.read_text(encoding='utf-8')


def remove_build_files() -> None:
    for pattern in ('*.build', '*.dist', '*.onefile-build'):
        for path in DIST.glob(pattern):
            shutil.rmtree(path, ignore_errors=True)
    for name in ('main.build', 'main.dist'):
        shutil.rmtree(ROOT / name, ignore_errors=True)


def locate_app() -> Path:
    apps = sorted(DIST.glob('*.app'))
    if not apps:
        sys.exit('The build finished, but no .app was found in dist/.')

    wanted = DIST / f'{APP_NAME}.app'
    if apps[0] != wanted:
        shutil.rmtree(wanted, ignore_errors=True)
        apps[0].rename(wanted)
    return wanted


def make_dmg(app: Path) -> Path:
    dmg = DIST / f'{APP_NAME}-arm64-{VERSION}.dmg'
    staging = TEMP / 'dmg'
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    dmg.unlink(missing_ok=True)

    subprocess.run(['ditto', str(app), str(staging / app.name)], check=True)
    (staging / 'Applications').symlink_to('/Applications')

    subprocess.run([
        'hdiutil', 'create',
        '-volname', APP_NAME,
        '-srcfolder', str(staging),
        '-format', 'UDZO',
        '-ov', str(dmg),
    ], check=True)
    return dmg


def locate_windows_build() -> Path:
    built = DIST / 'main.dist'
    if not (built / f'{APP_NAME}.exe').is_file():
        sys.exit(f'The build finished, but {APP_NAME}.exe was not found in dist/main.dist.')
    wanted = DIST / APP_NAME
    shutil.rmtree(wanted, ignore_errors=True)
    built.rename(wanted)
    return wanted


def make_zip(folder: Path) -> Path:
    archive = shutil.make_archive(
        str(DIST / f'{APP_NAME}-x64-{VERSION}'), 'zip',
        root_dir=folder.parent, base_dir=folder.name,
    )
    return Path(archive)


def build_command(icon: Path | None = None) -> list[str]:
    command = [
        sys.executable, '-m', 'nuitka',
        '--enable-plugin=pyqt5',
        '--nowarn-mnemonic=pyqt5',
        f'--output-dir={DIST}',
        '--include-data-dir=assets=assets',
        '--assume-yes-for-downloads',
    ]
    command += [f'--include-package-data={name}' for name in DATA_PACKAGES]

    if '_bisect' not in sys.builtin_module_names:
        command.append('--include-module=_bisect')

    if MACOS:
        command += [
            '--macos-create-app-bundle',
            '--disable-ccache',
            '--noinclude-dlls=*libqpdf*',
            f'--output-filename={EXECUTABLE_NAME}',
            f'--macos-app-name={APP_NAME}',
            f'--macos-app-version={VERSION}',
            f'--macos-app-icon={icon}',
        ]
    else:
        file_version = VERSION.lstrip('vV')
        command += [
            '--standalone',
            '--windows-console-mode=disable',
            f'--windows-icon-from-ico={WINDOWS_ICON}',
            f'--output-filename={APP_NAME}.exe',
            f'--product-name={APP_NAME}',
            f'--file-description={APP_NAME}',
            f'--file-version={file_version}',
            f'--product-version={file_version}',
        ]

    if stylesheet_is_embedded():
        css = STYLE.read_text(encoding='utf-8')
        GENERATED.write_text(f'STYLESHEET = {css!r}\n', encoding='utf-8')
    else:
        print('Note: src/theme.py does not load the embedded stylesheet yet, '
              'so style.qss is copied into the app as a plain file.')
        command.append('--include-data-files=src/style.qss=src/style.qss')

    command.append('main.py')
    return command


def running_under_rosetta() -> bool:
    try:
        result = subprocess.run(
            ['sysctl', '-n', 'sysctl.proc_translated'],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return False
    return result.stdout.strip() == '1'


def parse_args(args: list[str], host: str) -> tuple[list[str], bool]:
    unknown = [arg for arg in args if arg not in FLAGS]
    if unknown:
        sys.exit(f'Flag does not exist: {", ".join(unknown)}\nFlags: {" ".join(FLAGS)}')
    targets = [name for name in ('mac', 'win') if {f'--{name}', '--both'} & set(args)]
    return targets or [host], not ({'--no-package', '--no-dmg'} & set(args))


def check_local() -> None:
    if MACOS:
        if running_under_rosetta():
            sys.exit(
                'This Python is an Intel (x86_64) build running under Rosetta on an Apple '
                'Silicon Mac,\nso the compiler tools cannot start. Build with a native '
                'arm64 Python instead:\n'
                '  1. Install one (python.org "universal2" installer, or: brew install python)\n'
                '  2. Make a fresh virtual environment with it, install requirements.txt and nuitka\n'
                '  3. Check:  python -c "import platform; print(platform.machine())"  ->  arm64\n'
                '  4. Run build.py again'
            )
        if shutil.which('clang') is None:
            sys.exit('No C compiler found. Install the Xcode Command Line Tools: xcode-select --install')
        if not LOGO.is_file():
            sys.exit(f'Logo not found: {LOGO}')
    elif not WINDOWS_ICON.is_file():
        sys.exit(f'Windows icon not found: {WINDOWS_ICON}')
    if importlib.util.find_spec('nuitka') is None:
        sys.exit('Nuitka is not installed in this environment. Run:  pip install -r requirements.txt  and then run build.py again.')


def build_local(package: bool) -> None:
    shutil.rmtree(DIST, ignore_errors=True)
    CACHE.mkdir(exist_ok=True)
    TEMP.mkdir(exist_ok=True)

    env = dict(os.environ)
    env['NUITKA_CACHE_DIR'] = str(CACHE)
    env['TMPDIR'] = env['TEMP'] = env['TMP'] = str(TEMP)

    try:
        icon = None
        if MACOS:
            icon = TEMP / 'logo.icns'
            make_icns(LOGO, icon)

        command = build_command(icon)

        try:
            subprocess.run(command, cwd=ROOT, env=env, check=True)
        except subprocess.CalledProcessError:
            sys.exit('Build failed. Nuitka\'s build files were kept in dist/ for debugging.')

        if MACOS:
            remove_build_files()
            output = locate_app()
        else:
            output = locate_windows_build()
            remove_build_files()
        if not package:
            print(f'\nDone: {output}')
        else:
            try:
                packaged = make_dmg(output) if MACOS else make_zip(output)
            except (subprocess.CalledProcessError, OSError) as error:
                sys.exit(f'The app was built, but packaging it failed: {error}')
            if MACOS:
                shutil.rmtree(output, ignore_errors=True)
            print(f'\nDone: {packaged}')
    finally:
        GENERATED.unlink(missing_ok=True)
        shutil.rmtree(TEMP, ignore_errors=True)


def main() -> None:
    host = 'mac' if MACOS else 'win'
    targets, package = parse_args(sys.argv[1:], host)
    if not (MACOS or WINDOWS):
        sys.exit('This build script supports macOS and Windows only.')

    local = host in targets
    others = [target for target in targets if target != host]
    if local:
        check_local()
    jobs = []
    if others:
        branch, sha = remote_build.preflight()
        jobs = [remote_build.start(target, package, branch, sha) for target in others]

    if local:
        build_local(package)

    for job in jobs:
        print(f'\nDone: {remote_build.finish(job, DIST)}')


if __name__ == '__main__':
    main()
