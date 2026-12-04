# Better PDF
PDF editor

## Getting Started
Install the dependencies

```bash
pip install -r requirements.txt
```

Run
```bash
python main.py
```

Build
```bash
python build.py
python build.py --no-package
python build.py --win
python build.py --mac
python build.py --both
```

Flags combine, e.g. `python build.py --both --no-package`. Building for the other OS runs on GitHub Actions: it needs the [GitHub CLI](https://cli.github.com) signed in (`gh auth login`) and all changes committed and pushed. The result is downloaded to `dist/`.
