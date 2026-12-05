# Contributing to Fan Editor

Thanks for helping. The most useful things right now:

1. **Laptop reports.** Run `fanedit probe --json hardware-report.json` and open a
   "My laptop" issue with the file. It only reads; it changes nothing.
2. **Bug reports** with what you did, what you expected and `fanedit status` output.
3. **Pull requests** for bugs and small improvements. For bigger changes, open an issue first.

## Development setup

```bash
git clone https://github.com/Zorks00/fan-editor.git && cd fan-editor
python3 -m venv .venv && .venv/bin/pip install -e ".[dev,gui]"
.venv/bin/fan-editor --demo        # the app on a simulated laptop, no root needed
.venv/bin/faneditord --mock --session &   # a simulated service on your session bus
.venv/bin/fanedit --session status
```

## Before you open a pull request

```bash
.venv/bin/pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
```

- Add a test for every bug you fix and every feature you add. Hardware code is tested against
  the fake sysfs tree in `tests/conftest.py`, so no laptop is needed.
- Never write to hardware without validating the value first (`faneditor.core.validation`).
- Keep the app simple: everyday things in the main window, details in Advanced settings.
- Text in the app is short, plain English, and says what will happen.

By contributing you agree that your work is released under the GPL-3.0-or-later license.
