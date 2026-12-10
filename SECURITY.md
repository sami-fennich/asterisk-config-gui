# Security policy

Asterisk Config GUI can change the configuration of a telephone system and place
calls, so security reports are taken seriously.

## Supported versions

Only the latest release receives security fixes.

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's private
[security advisory form](https://github.com/sami-fennich/asterisk-config-gui/security/advisories/new)
instead. Include:

- the version (`python3 astconf_gui.py --version`),
- how the GUI was started (options, bind address, reverse proxy),
- steps to reproduce and the impact you see.

You will get an answer within about a week. Once a fix is released, the advisory is
published and you are credited unless you prefer otherwise.

## Deployment recommendations

- Keep the default `--bind 127.0.0.1` and use an SSH tunnel, or put the GUI behind an
  HTTPS reverse proxy with authentication. Never expose it directly to the Internet.
- `ASTGUI_PASSWORD` uses HTTP basic authentication, which is not encrypted on its own.
- Use `--readonly` for people who only need to look.
- Back up `/etc/asterisk` independently (the GUI's own backups live on the same machine).
