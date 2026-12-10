# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.0.0] - 2026-12-10

First public release.

### Added
- Structured view and in-place editing of every `.conf` file (lines, sections, templates), raw-text editor.
- PJSIP phones and trunks shown as one card; clone a phone, delete a phone or trunk.
- Dialplan extensions grouped as blocks with real priorities; edit or overwrite a whole extension.
- Hover help from Asterisk's `core-en_US.xml`; unknown-option detection; value checks driven by the documentation.
- Clickable references and a Checks page for references that point nowhere and files Asterisk does not load.
- "Compare with the running Asterisk": PJSIP sections rejected at load time.
- Search across all files, optionally including commented lines; secrets are never searched.
- Automatic backups, conflict detection, restore.
- Apply buttons for dialplan, PJSIP and ACL reloads.
- Live status page with read-only show commands as tables.
- Calls page: ring a phone then dial, automatic test calls, active calls with hang-up.
- Network diagram generated from the configuration with ACL check, SVG/PNG export.
- `--readonly`, `--version`, `ASTGUI_PASSWORD`, `ASTGUI_ASTERISK`.
- Demo configuration, simulated Asterisk CLI, systemd unit, tests and CI.

[Unreleased]: https://github.com/sami-fennich/asterisk-config-gui/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/sami-fennich/asterisk-config-gui/releases/tag/v1.0.0
