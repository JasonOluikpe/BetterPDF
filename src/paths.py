import sys
import tempfile
from pathlib import Path


def application_root():
    base_path = getattr(sys, '_MEIPASS', None)
    if base_path is not None:
        return Path(base_path)
    return Path(__file__).resolve().parent.parent


def resource_path(relative_path):
    return application_root() / relative_path


def is_writable(folder) -> bool:
    try:
        with tempfile.NamedTemporaryFile(
            dir=Path(folder), prefix='.better-ide-', delete=True
        ):
            pass
    except OSError:
        return False
    return True


def is_desktop_folder(folder) -> bool:
    try:
        resolved = Path(folder).resolve()
    except OSError:
        return False

    for candidate in (Path.home() / 'Desktop', Path.home() / 'OneDrive' / 'Desktop'):
        try:
            if resolved == candidate.resolve():
                return True
        except OSError:
            continue
    return False


def default_workspace_folder() -> Path:
    if getattr(sys, '_MEIPASS', None) is not None:
        candidates = (Path.cwd(), Path.home())
    else:
        candidates = (application_root(), Path.cwd(), Path.home())

    for candidate in candidates:
        candidate = Path(candidate)
        if is_desktop_folder(candidate):
            continue
        if candidate.is_dir() and is_writable(candidate):
            return candidate
    return Path.home()
