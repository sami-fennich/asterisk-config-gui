# Asterisk Config GUI

**A single-file web interface to view, search, edit and check the configuration of an existing Asterisk PBX — without changing how you manage it.**

[![CI](https://github.com/sami-fennich/asterisk-config-gui/actions/workflows/ci.yml/badge.svg)](https://github.com/sami-fennich/asterisk-config-gui/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
![Python 3.8+](https://img.shields.io/badge/python-3.8%2B-blue)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen)
![Asterisk: chan_pjsip](https://img.shields.io/badge/Asterisk-chan__pjsip-orange)

![Main screen with pjsip.conf open](docs/images/main-screen.png)

Asterisk Config GUI reads the `.conf` files in `/etc/asterisk` and shows them as
sections and settings in your browser, with Asterisk's own documentation on hover.
It edits the files **in place** and keeps everything you don't touch — comments,
blank lines, spacing, order, `#include` lines and templates. It is not a PBX
management system like FreePBX: it never generates configuration, and you can keep
editing the files by hand, with Ansible or with Git at the same time.

It is one Python file that uses only the standard library. Copy it to the server,
start it, open a browser.

## Contents

- [Features](#features)
- [Screenshots](#screenshots)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Usage](#usage)
- [Security](#security)
- [Try it without Asterisk](#try-it-without-asterisk)
- [FAQ](#faq)
- [Contributing](#contributing)
- [License](#license)

## Features

**Viewing and editing**
- Every `*.conf` file in the configuration directory and its sub-folders, shown as sections and `key = value` / `key => value` lines; raw-text view for everything else.
- Edit, add and delete lines and sections; rename sections and change template options (`[name](template,!)`).
- Only the lines you change are rewritten — comments, `;-- --;` block comments, `\;` escapes, spacing and line order stay byte-for-byte the same.
- PJSIP **phones and trunks as one card**: the endpoint, auth, aor, identify and registration sections that belong together are grouped; clone a phone under a new number, delete a phone or trunk in one step.
- Dialplan **extensions as blocks**: `exten =>` and `same =>` lines grouped per extension, real priority numbers shown, a whole extension editable as text.

**Help and checks**
- **Hover help** for every option, dialplan application and function, read from the `core-en_US.xml` documentation of the Asterisk version you run.
- **Typo detection**: option names Asterisk does not know for that section type (Asterisk ignores them silently) get an *unknown* badge.
- **Value checks**: values outside what the documentation allows (`dtmf_mode=rfc2833`, `direct_media=maybe`, `type=endpont`) get a *value?* badge; the editor suggests the allowed values.
- **Clickable references** — `transport=`, `aors=`, `context=`, `Goto()` targets, `${VARIABLES}` — and a **Checks** page that lists every reference pointing nowhere in all loaded files.
- **Compare with the running Asterisk**: one read-only click asks Asterisk which PJSIP objects it actually created and lists the sections it rejected at load time.
- **Search all files** at once, optionally including commented-out lines; passwords are never searched or shown.

**Operating the PBX**
- **Backup before every save**, conflict detection if a file changed on disk, one-click restore.
- **Apply** buttons run the matching reload (`dialplan reload`, PJSIP module reload, `acl reload`) after confirmation.
- **Live status**: read-only `show` commands (registrations, endpoints, contacts, channels, dialplan …) as tables with coloured status badges, optional auto-refresh.
- **Calls**: start test calls from the browser (ring a phone, then dial; or an automatic call with an extension's caller ID), watch and hang up active calls.
- **Network diagram** generated from the files: phones, transports, trunks, NAT addresses and an ACL check for every trunk address; export as SVG or PNG.

**Safe by default**: listens on `127.0.0.1` only, refuses other addresses without a password, `--readonly` mode, no free-form CLI commands, secrets masked. Light and dark theme follow your system.

## Screenshots

| | |
|---|---|
| ![Trunk card](docs/images/trunk-card.png) **Phones and trunks as one card**, with an unknown option flagged | ![Dialplan](docs/images/dialplan-blocks.png) **Dialplan extensions as blocks**; a variable that points nowhere is underlined |
| ![Hover help](docs/images/hover-help.png) **Hover help** from Asterisk's own documentation | ![Search](docs/images/global-search.png) **Search all files**, with or without comments |
| ![Checks](docs/images/checks.png) **Checks** and the comparison with the running Asterisk | ![Live status](docs/images/live-status.png) **Live status** as tables |
| ![Calls](docs/images/calls.png) **Test calls** from the browser | ![Network](docs/images/network.png) **Network diagram** generated from the configuration |

Dark mode:

![Dark mode](docs/images/main-screen-dark.png)

All screenshots show the fictional [demo configuration](examples/demo-config) (documentation IP ranges, 555 numbers).

## Requirements

- An Asterisk server using **chan_pjsip**. Developed and used on Asterisk 22; any version with chan_pjsip (16 or newer) should work — reports for other versions are welcome. chan_sip files can be viewed and edited, but phones/trunks, checks and the diagram cover PJSIP only.
- **Python 3.8 or newer** — standard library only, nothing to `pip install`.
- A modern browser (Firefox, Chrome, Edge, Safari).
- Optional: Asterisk's XML documentation (`/var/lib/asterisk/documentation/core-en_US.xml`, installed with Asterisk) for hover help and value checks.

## Quick start

On the Asterisk server:

```bash
curl -fLO https://raw.githubusercontent.com/sami-fennich/asterisk-config-gui/main/astconf_gui.py
sudo python3 astconf_gui.py
```

From your own computer, open an SSH tunnel and browse to it:

```bash
ssh -L 8099:127.0.0.1:8099 you@your-pbx
# then open http://localhost:8099/
```

Stop it with <kbd>Ctrl</kbd>+<kbd>C</kbd>. Asterisk is not affected by starting or stopping the GUI.

## Installation

The short version is above. [docs/installation.md](docs/installation.md) covers:

- running it as root vs. a dedicated user with group access to `/etc/asterisk`,
- a **systemd service** ([contrib/systemd/astconf-gui.service](contrib/systemd/astconf-gui.service)),
- listening on a LAN address with a password, or behind an HTTPS reverse proxy,
- non-standard paths (`--confdir`, `--docs`, `ASTGUI_ASTERISK`),
- updating and uninstalling.

## Usage

```text
python3 astconf_gui.py [--confdir DIR] [--bind ADDR] [--port N]
                       [--backup-dir DIR] [--readonly] [--docs FILE] [--version]
```

| Option | Default | Meaning |
|---|---|---|
| `--confdir` | `/etc/asterisk` | Asterisk configuration directory |
| `--bind` | `127.0.0.1` | Address to listen on; anything but loopback needs `ASTGUI_PASSWORD` |
| `--port` | `8099` | TCP port |
| `--backup-dir` | `/var/backups/astconf-gui` | Where a copy is written before every save |
| `--readonly` | off | View, search, check and live status only — no saving, reloads or calls |
| `--docs` | `/var/lib/asterisk/documentation/*.xml` | Asterisk documentation XML for hover help and value checks |

| Environment variable | Meaning |
|---|---|
| `ASTGUI_PASSWORD` | Password for HTTP basic authentication (user name ignored). Required for non-loopback addresses. |
| `ASTGUI_ASTERISK` | Path of the `asterisk` binary if it is not on `PATH`, `/usr/sbin` or `/usr/local/sbin`. |

The [user guide](docs/user-guide.md) explains every page: the main screen, editing, phones and trunks, dialplan blocks, checks, backups, applying changes, live status, calls and the network diagram.

## Security

The GUI can change your PBX configuration and start calls, so treat it like SSH access:

- By default it listens on `127.0.0.1` only; reach it through an SSH tunnel.
- It refuses to listen on any other address unless `ASTGUI_PASSWORD` is set. Basic authentication is **not encrypted** — on an untrusted network put it behind an HTTPS reverse proxy or a VPN.
- It runs only fixed Asterisk commands (show commands, reloads, `channel originate` built from validated fields); free-form CLI input is limited to `... show ...` commands.
- Paths are confined to the configuration directory; the `keys/` folder is never listed.
- Use `--readonly` for people who only need to look.

See [SECURITY.md](SECURITY.md) for how to report a vulnerability.

## Try it without Asterisk

The repository contains a fictional demo configuration and a small simulated
`asterisk -rx` so you can explore every page on any machine:

```bash
git clone https://github.com/sami-fennich/asterisk-config-gui.git
cd asterisk-config-gui
ASTGUI_ASTERISK=$PWD/tools/fake_asterisk.py \
  python3 astconf_gui.py --confdir examples/demo-config --backup-dir /tmp/astgui-bk
# open http://127.0.0.1:8099/
```

Hover help and value checks need Asterisk's `core-en_US.xml`; pass it with `--docs` if you have one.

## FAQ

**Does it replace FreePBX, Issabel or similar?**
No. Those generate the configuration from a database. This tool edits the files you already have and leaves the rest of your workflow alone. Do not use it on a system whose files are generated by such a distribution — your changes would be overwritten.

**Will it reformat my files?**
No. Only lines you edit, add or delete change. Everything else stays byte-for-byte identical, and a backup is written before every save.

**Does it need root?**
It needs read/write access to the configuration files and permission to run `asterisk -rx` (access to the Asterisk control socket). Running as root is simplest; [docs/installation.md](docs/installation.md) shows a non-root setup.

**Does it work with chan_sip, IAX2, `extensions.ael` or `extensions.lua`?**
All `.conf` files can be viewed, searched and edited. Grouping, reference checks, value checks and the diagram are built for chan_pjsip and `extensions.conf`.

**Does it support Asterisk Realtime (database configuration)?**
No, only file-based configuration.

**Is a reload safe during calls?**
`dialplan reload` and PJSIP / ACL module reloads keep running calls up. Changes to a transport's address, port or protocol need a full Asterisk restart, which the GUI deliberately does not offer.

## Contributing

Bug reports, ideas and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).
Please never include real passwords, keys, phone numbers or customer data in issues or test files.

## License

[MIT](LICENSE) © 2026 Sami Fennich

Asterisk is a registered trademark of Sangoma Technologies. This project is not affiliated with or endorsed by Sangoma or the Asterisk project.
