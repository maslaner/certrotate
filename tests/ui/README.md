# UI tests

Browser tests for the CertRotate web UI (pytest + Playwright sync API). `conftest.py` starts
`backend/demo/server.py` on a free port with a temporary data directory, waits for `/api/health` and for the
seeded inventory, and stops it afterwards. Nothing needs to be running beforehand.

Run from `certrotate/`:

```bash
pip install playwright pytest && python3 -m playwright install --with-deps chromium
export PYTHONPATH=$PWD/.deps
python3 -m pytest tests/ui -q
```

`PYTHONPATH` points at the repository `.deps` (backend libraries).
The first line of output of a run takes about 30 s while the demo data is seeded.

`test_i18n.py` needs no browser: it fails when `frontend/js/i18n/tr.js` and `en.js` differ, when a `t('key')`
used in the code is missing, or when forbidden DOM APIs (`innerHTML`, `eval`, ...) appear.

Files: `test_ui.py` (general flows), `test_flows.py` (broken audit chain via a tampered SQLite row that is restored afterwards,
bulk queue actions, renewal wizard), `test_a11y.py` (DOM accessible-name audit, keyboard/focus flows, contrast in both themes,
reduced motion; axe-core is not vendored, the checks are hand written), `test_i18n.py`.

Notes

* The suite never uses native `<select>` popups: the UI ships its own listbox select (`choose()` in `conftest.py`).
* If Chromium has no system fonts, `inner_text()` returns empty strings and most tests fail: always set `FONTCONFIG_FILE` to a fontconfig file that points at a TrueType font directory (e.g. the DejaVu fonts in `backend/app/assets/fonts`).
* (Screenshots need the same.)
  For screenshots set `FONTCONFIG_FILE` to a fontconfig file that points at any TrueType font directory.
