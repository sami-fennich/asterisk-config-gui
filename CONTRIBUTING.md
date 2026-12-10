# Contributing

Thanks for helping to improve Asterisk Config GUI! Bug reports, ideas, documentation
fixes and pull requests are all welcome.

## Before you open an issue

- Search the [existing issues](https://github.com/sami-fennich/asterisk-config-gui/issues) first.
- Include the GUI version (`python3 astconf_gui.py --version`), your Asterisk version
  (`asterisk -rx "core show version"`), Python version and browser.
- **Never post real passwords, private keys, phone numbers, IP addresses or customer
  data.** Replace them with placeholders such as `[REDACTED]`, documentation addresses
  (`192.0.2.x`, `198.51.100.x`, `203.0.113.x`) and `555-01xx` numbers.
- Security problems: please follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Design principles

Please keep these in mind for any change:

1. **One file, standard library only.** `astconf_gui.py` must keep running with a plain
   `python3` (3.8+) and no `pip install`. The HTML, CSS and JavaScript are embedded.
2. **Never rewrite what the user did not touch.** Comments, spacing, order, block
   comments and escapes must survive byte-for-byte.
3. **Nothing hard-coded about a particular PBX.** Checks and help come from the
   configuration itself and from Asterisk's documentation XML, so they work for any
   Asterisk version and any dialplan style.
4. **Safe by default.** Loopback only, no free-form commands, confirmation before
   anything that touches the running Asterisk, backups before every save.

## Development setup

```bash
git clone https://github.com/sami-fennich/asterisk-config-gui.git
cd asterisk-config-gui
# run against the demo configuration with the simulated Asterisk CLI
ASTGUI_ASTERISK=$PWD/tools/fake_asterisk.py \
  python3 astconf_gui.py --confdir examples/demo-config --backup-dir /tmp/astgui-bk
```

Run the tests and the linter:

```bash
python3 -m unittest discover -s tests -v
pip install ruff && ruff check .
```

If you change the user interface, regenerate the screenshots (needs Playwright):

```bash
pip install playwright && playwright install chromium
python3 tools/take_screenshots.py
```

## Pull requests

1. Fork the repository and create a branch from `main` (`fix/…`, `feat/…`, `docs/…`).
2. Keep pull requests focused on one topic; add or update tests where it makes sense.
3. Make sure `python3 -m unittest discover -s tests` and `ruff check .` pass.
4. Update `README.md`, `docs/` and `CHANGELOG.md` (section *Unreleased*) when behaviour changes.
5. Describe *what* and *why* in the pull request; screenshots help for UI changes.

Commit messages: a short imperative summary line (`Fix value check for comma lists`),
a blank line, then details if needed.

By contributing you agree that your contribution is licensed under the [MIT License](LICENSE).
