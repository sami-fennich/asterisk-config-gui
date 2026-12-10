# Installation

Asterisk Config GUI is a single Python file with no dependencies. "Installing" means
copying it to the Asterisk server and deciding how it should run and who may reach it.

- [1. Check the requirements](#1-check-the-requirements)
- [2. Download](#2-download)
- [3. First start](#3-first-start)
- [4. Open it in your browser](#4-open-it-in-your-browser)
- [5. Run it as a service (optional)](#5-run-it-as-a-service-optional)
- [6. Reach it without an SSH tunnel (optional)](#6-reach-it-without-an-ssh-tunnel-optional)
- [7. Run without root (optional)](#7-run-without-root-optional)
- [8. Non-standard paths](#8-non-standard-paths)
- [9. Update and uninstall](#9-update-and-uninstall)

## 1. Check the requirements

On the Asterisk server:

```bash
python3 --version          # 3.8 or newer
asterisk -rx "core show version"
asterisk -rx "module show like res_pjsip.so"
ls /var/lib/asterisk/documentation/core-en_US.xml   # optional, enables hover help and value checks
```

The documentation file is installed with Asterisk (`make install`, or the
`asterisk-doc`/`asterisk` package of your distribution). Without it everything works
except hover help, unknown-option and value checks.

## 2. Download

Latest version:

```bash
curl -fLO https://raw.githubusercontent.com/sami-fennich/asterisk-config-gui/main/astconf_gui.py
```

or a fixed release from the [Releases](https://github.com/sami-fennich/asterisk-config-gui/releases) page, or clone the repository:

```bash
git clone https://github.com/sami-fennich/asterisk-config-gui.git
```

Put the file wherever you like, for example `/usr/local/bin/astconf_gui.py`.

## 3. First start

```bash
sudo python3 astconf_gui.py
```

You should see:

```text
astconf-gui: /etc/asterisk  ->  http://127.0.0.1:8099/
```

The GUI only listens on `127.0.0.1`. Stop it with <kbd>Ctrl</kbd>+<kbd>C</kbd>; Asterisk keeps running.

To look without being able to change anything:

```bash
sudo python3 astconf_gui.py --readonly
```

To try it on a copy of your configuration first:

```bash
cp -a /etc/asterisk ~/asterisk-copy
python3 astconf_gui.py --confdir ~/asterisk-copy --backup-dir ~/astgui-backups
```

## 4. Open it in your browser

From your own computer, forward the port over SSH and browse to it:

```bash
ssh -L 8099:127.0.0.1:8099 you@your-pbx
```

Open <http://localhost:8099/>. If SSH runs on another port, add `-p <port>`. If local
port 8099 is busy, use another one on your side: `-L 8199:127.0.0.1:8099` and open
<http://localhost:8199/>.

Windows users can do the same with the built-in OpenSSH client (`ssh` in PowerShell)
or with PuTTY (*Connection → SSH → Tunnels*: source port 8099, destination `127.0.0.1:8099`).

## 5. Run it as a service (optional)

```bash
sudo install -m 0755 astconf_gui.py /usr/local/bin/astconf_gui.py
sudo cp contrib/systemd/astconf-gui.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now astconf-gui
systemctl status astconf-gui
```

The unit ([contrib/systemd/astconf-gui.service](../contrib/systemd/astconf-gui.service))
listens on `127.0.0.1:8099`, writes backups to `/var/lib/astconf-gui/backups` and
uses systemd hardening that still allows editing `/etc/asterisk`.

## 6. Reach it without an SSH tunnel (optional)

### On a trusted LAN or VPN address, with a password

```bash
sudo ASTGUI_PASSWORD='a-long-random-password' python3 astconf_gui.py --bind 192.168.1.10
```

The browser asks for a user name (ignored) and the password. HTTP basic
authentication is **not encrypted**: use this only on a network you trust, such as a
VPN. For the service, put the password in a file readable only by root:

```bash
echo "ASTGUI_PASSWORD=a-long-random-password" | sudo tee /etc/astconf-gui.env
sudo chmod 600 /etc/astconf-gui.env
sudo systemctl edit astconf-gui
```

```ini
[Service]
EnvironmentFile=/etc/astconf-gui.env
ExecStart=
ExecStart=/usr/bin/python3 /usr/local/bin/astconf_gui.py --bind 192.168.1.10 --port 8099 --backup-dir /var/lib/astconf-gui/backups
```

### Behind an HTTPS reverse proxy

Keep the GUI on `127.0.0.1` and let a web server terminate TLS and authenticate users.
Example for nginx:

```nginx
server {
    listen 443 ssl;
    server_name pbx-admin.example.org;
    ssl_certificate     /etc/ssl/certs/pbx-admin.pem;
    ssl_certificate_key /etc/ssl/private/pbx-admin.key;

    auth_basic           "Asterisk Config GUI";
    auth_basic_user_file /etc/nginx/astconf-gui.htpasswd;

    location / {
        proxy_pass http://127.0.0.1:8099;
        proxy_set_header Host $host;
        client_max_body_size 5m;
    }
}
```

Never expose the GUI directly to the Internet.

## 7. Run without root (optional)

The GUI needs:

1. read/write access to the files in the configuration directory, and
2. permission to run `asterisk -rx`, i.e. access to the Asterisk control socket
   (usually `/var/run/asterisk/asterisk.ctl`).

On systems where Asterisk runs as user `asterisk`, one way is a dedicated account in
the `asterisk` group:

```bash
sudo useradd --system --gid asterisk --home-dir /var/lib/astconf-gui astconfgui
sudo chmod -R g+rw /etc/asterisk
sudo find /etc/asterisk -type d -exec chmod g+s {} +
```

Make sure the control socket is group-accessible (`astctlgroup = asterisk` and
`astctlpermissions = 0660` in the `[files]` section of `asterisk.conf`), then add
`User=astconfgui` to the service. Files saved by the GUI keep their original owner,
group and permissions.

## 8. Non-standard paths

| Situation | What to do |
|---|---|
| Configuration not in `/etc/asterisk` | `--confdir /path/to/conf` |
| Documentation XML elsewhere | `--docs /path/to/core-en_US.xml` |
| `asterisk` binary not on `PATH`, `/usr/sbin` or `/usr/local/sbin` | `ASTGUI_ASTERISK=/opt/asterisk/sbin/asterisk` |
| Backups on another disk | `--backup-dir /srv/backups/astconf-gui` |
| Port 8099 already used | `--port 8100` |

## 9. Update and uninstall

Update: replace `astconf_gui.py` with the new version and restart it (or
`sudo systemctl restart astconf-gui`). Reload the browser page with
<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd>. Configuration and backups are not touched.

Uninstall:

```bash
sudo systemctl disable --now astconf-gui
sudo rm /etc/systemd/system/astconf-gui.service /usr/local/bin/astconf_gui.py
sudo systemctl daemon-reload
# backups, if you no longer need them:
sudo rm -r /var/lib/astconf-gui /var/backups/astconf-gui
```
