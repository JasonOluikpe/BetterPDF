import sys
from pathlib import Path

from src import animation as anim
from src.application import create_application
from src.theme import apply_window_theme
from src.window import MainWindow


def main():
    app = create_application(sys.argv)
    window = MainWindow()
    apply_window_theme(window)
    window.setWindowOpacity(0.0 if anim.ms(anim.STARTUP_FADE_MS) > 0 else 1.0)
    window.show()
    anim.animate(window, 0.0, 1.0, anim.STARTUP_FADE_MS, window.setWindowOpacity)
    window.reopen_after_update()
    for argument in sys.argv[1:]:
        if Path(argument).is_file():
            window.open_path(Path(argument))
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
