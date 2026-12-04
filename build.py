import importlib.util
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

from src import remote_build


APP_NAME = 'BetterPDF'
VERSION = 'v1.1'
BUNDLE_ID = 'com.jasonoluikpe.betterpdf'

MACOS = sys.platform == 'darwin'
WINDOWS = sys.platform == 'win32'

ROOT = Path(__file__).resolve().parent
DIST = ROOT / 'dist'
TEMP = ROOT / '.build-tmp'
LOGO = ROOT / 'assets' / 'logo.png'
WINDOWS_ICON = ROOT / 'assets' / 'logo.ico'
THEME = ROOT / 'src' / 'theme.py'
STYLE = ROOT / 'src' / 'style.qss'
GENERATED = ROOT / 'src' / '_stylesheet.py'
FLAGS = ('--mac', '--win', '--both', '--no-package', '--no-dmg')

# Installed alongside PyMuPDF, but only used by features this app does not have
UNUSED_MODULES = (
    'numpy', 'onnxruntime', 'networkx', 'yaml', 'psutil', 'tabulate', 'PIL', 'lxml', 'pymupdf4llm', 'pymupdf.layout',
)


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


def finish_mac_app(app: Path) -> None:
    plist = app / 'Contents' / 'Info.plist'
    with plist.open('rb') as handle:
        info = plistlib.load(handle)
    number = VERSION.lstrip('vV')
    info.update(CFBundleShortVersionString=number, CFBundleVersion=number)
    with plist.open('wb') as handle:
        plistlib.dump(info, handle)
    # Editing Info.plist breaks PyInstaller's signature, and Apple Silicon refuses to run unsigned code
    subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(app)], check=True)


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


def make_zip(folder: Path) -> Path:
    archive = shutil.make_archive(
        str(DIST / f'{APP_NAME}-x64-{VERSION}'), 'zip',
        root_dir=folder.parent, base_dir=folder.name,
    )
    return Path(archive)


def write_version_file(target: Path) -> None:
    number = VERSION.lstrip('vV')
    parts = [int(part) for part in re.findall(r'\d+', number)][:4]
    parts = tuple(parts + [0] * (4 - len(parts)))
    strings = {'FileDescription': APP_NAME, 'FileVersion': number, 'ProductName': APP_NAME, 'ProductVersion': number}
    table = ', '.join(f'StringStruct({key!r}, {value!r})' for key, value in strings.items())
    target.write_text(
        f'VSVersionInfo(ffi=FixedFileInfo(filevers={parts}, prodvers={parts}), kids=['
        f"StringFileInfo([StringTable('040904B0', [{table}])]), "
        "VarFileInfo([VarStruct('Translation', [1033, 1200])])])\n",
        encoding='utf-8',
    )


def build_command(icon: Path) -> list[str]:
    # PyInstaller's own PyMuPDF hook copies every data file, including 50 MB of models for the unused extras
    hooks = TEMP / 'hooks'
    hooks.mkdir(exist_ok=True)
    (hooks / 'hook-pymupdf.py').write_text('datas = []\n', encoding='utf-8')

    command = [
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm',
        '--windowed',
        f'--name={APP_NAME}',
        f'--icon={icon}',
        f'--distpath={DIST}',
        f'--workpath={TEMP / "work"}',
        f'--specpath={TEMP}',
        f'--add-data={ROOT / "assets"}:assets',
        f'--additional-hooks-dir={hooks}',
    ]
    command += [f'--exclude-module={name}' for name in UNUSED_MODULES]

    if MACOS:
        command.append(f'--osx-bundle-identifier={BUNDLE_ID}')
    else:
        version_file = TEMP / 'version.txt'
        write_version_file(version_file)
        command.append(f'--version-file={version_file}')

    if stylesheet_is_embedded():
        css = STYLE.read_text(encoding='utf-8')
        GENERATED.write_text(f'STYLESHEET = {css!r}\n', encoding='utf-8')
    else:
        print('Note: src/theme.py does not load the embedded stylesheet yet, '
              'so style.qss is copied into the app as a plain file.')
        command.append(f'--add-data={STYLE}:src')

    command.append(str(ROOT / 'main.py'))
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
                'Silicon Mac,\nso the app would be built for Intel. Build with a native '
                'arm64 Python instead:\n'
                '  1. Install one (python.org "universal2" installer, or: brew install python)\n'
                '  2. Make a fresh virtual environment with it and install requirements.txt\n'
                '  3. Check:  python -c "import platform; print(platform.machine())"  ->  arm64\n'
                '  4. Run build.py again'
            )
        if not LOGO.is_file():
            sys.exit(f'Logo not found: {LOGO}')
    elif not WINDOWS_ICON.is_file():
        sys.exit(f'Windows icon not found: {WINDOWS_ICON}')
    if importlib.util.find_spec('PyInstaller') is None:
        sys.exit('PyInstaller is not installed in this environment. Run:  pip install -r requirements.txt  and then run build.py again.')


def build_local(package: bool) -> None:
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.rmtree(TEMP, ignore_errors=True)
    TEMP.mkdir()

    try:
        icon = WINDOWS_ICON
        if MACOS:
            icon = TEMP / 'logo.icns'
            make_icns(LOGO, icon)

        try:
            subprocess.run(build_command(icon), cwd=ROOT, check=True)
        except subprocess.CalledProcessError:
            sys.exit('Build failed. PyInstaller\'s messages are above.')

        output = DIST / (f'{APP_NAME}.app' if MACOS else APP_NAME)
        if not output.is_dir():
            sys.exit(f'The build finished, but {output.name} was not found in dist/.')
        if MACOS:
            shutil.rmtree(DIST / APP_NAME, ignore_errors=True)  # the same files, not wrapped in an app
            finish_mac_app(output)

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
