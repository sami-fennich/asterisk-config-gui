#!/usr/bin/env python3
"""fake_asterisk.py -- a simulated `asterisk -rx` for trying asterisk-config-gui
without a running Asterisk, and for the screenshots in docs/.

It only answers for the demo configuration in examples/demo-config. Objects that
a real Asterisk would reject in that configuration (auth103 with the misspelt
`passwrd`, provider-a's aor with `qualify_frequncy`) are left out on purpose, so
"Compare with the running Asterisk" has something to find.

Use:
    ASTGUI_ASTERISK=$PWD/tools/fake_asterisk.py python3 astconf_gui.py \\
        --confdir examples/demo-config --backup-dir /tmp/astgui-bk

This is NOT Asterisk. It never touches a real system; "calls" it starts are
only remembered in a small JSON file in the temp directory for 90 seconds.
"""
import json
import os
import re
import sys
import tempfile
import time
import zlib

STATE = os.path.join(tempfile.gettempdir(), "fake_asterisk_channels.json")
SEP = "=" * 90 + "\n"

PHONES = {  # name: (caller id number, transport, registered contact or None, rtt)
    "100": ("+15550100", "transport-udp", "sip:100@192.168.1.21:5060", "3.214"),
    "101": ("+15550101", "transport-udp", "sip:101@192.168.1.22:5060", "2.871"),
    "102": ("+15550102", "transport-udp", None, None),
    "103": ("+15550103", "transport-tls", None, None),
}
AUTHS = ["auth100/100", "auth101/101", "auth102/102", "provider-a/5550199"]  # auth103 rejected
TRUNKS = {  # name: (transport, aor contact or None, status, rtt, max contacts)
    "provider-a": ("transport-tcp", None, None, None, None),  # aor rejected
    "provider-b": ("transport-udp", "sip:198.51.100.40:5060", "Avail", "18.420", "0"),
}
TRANSPORTS = [("transport-udp", "udp", "0.0.0.0:5060"), ("transport-tcp", "tcp", "0.0.0.0:5060"),
              ("transport-tls", "tls", "0.0.0.0:5061")]
IDENTIFIES = [("provider-a", "198.51.100.20/32"), ("provider-b", "198.51.100.40/32")]


def _hash(s):
    return "%08x" % zlib.crc32(s.encode())


def _contact(aor, uri, status, rtt, indent="      "):
    return "%sContact:  %-42s %s %-7s %8s\n" % (indent, (aor + "/" + uri)[:42], _hash(uri), status, rtt)


def _transport_line(name):
    t = [x for x in TRANSPORTS if x[0] == name][0]
    return "  Transport:  %-25s %-8s 0      0  %s\n" % (t[0], t[1], t[2])


def endpoints():
    o = ("\n Endpoint:  <Endpoint/CID.....................................>  <State.....>  <Channels.>\n"
         "    I/OAuth:  <AuthId/UserName...........................................................>\n"
         "        Aor:  <Aor............................................>  <MaxContact>\n"
         "      Contact:  <Aor/ContactUri..........................> <Hash....> <Status> <RTT(ms)..>\n"
         "  Transport:  <TransportId........>  <Type>  <cos>  <tos>  <BindAddress..................>\n"
         "   Identify:  <Identify/Endpoint.........................................................>\n"
         "        Match:  <criteria.........................>\n" + SEP)
    for p, (num, tr, uri, rtt) in PHONES.items():
        o += "\n Endpoint:  %-52s %-12s 0 of inf\n" % (p + "/" + num, "Not in use" if uri else "Unavailable")
        if p != "103":
            o += "     InAuth:  auth%s/%s\n" % (p, p)
        o += "        Aor:  %-48s 1\n" % p
        if uri:
            o += _contact(p, uri, "Avail", rtt)
        o += _transport_line(tr)
    for t, (tr, uri, st, rtt, mx) in TRUNKS.items():
        o += "\n Endpoint:  %-52s %-12s 0 of inf\n" % (t, "Not in use" if st == "Avail" else "Unavailable")
        if t == "provider-a":
            o += "    OutAuth:  provider-a/5550199\n"
        if uri:
            o += "        Aor:  %-48s %s\n" % (t, mx)
            o += _contact(t, uri, st, rtt)
        o += _transport_line(tr)
        for name, m in IDENTIFIES:
            if name == t:
                o += "   Identify:  %s/%s\n        Match: %s\n" % (name, name, m)
    return o + "\n\nObjects found: %d\n" % (len(PHONES) + len(TRUNKS))


def aors():
    o = ("\n      Aor:  <Aor..............................................>  <MaxContact>\n"
         "    Contact:  <Aor/ContactUri............................> <Hash....> <Status> <RTT(ms)..>\n" + SEP)
    n = 0
    for p, (num, tr, uri, rtt) in PHONES.items():
        n += 1
        o += "\n      Aor:  %-52s 1\n" % p
        if uri:
            o += _contact(p, uri, "Avail", rtt, "    ")
    for t, (tr, uri, st, rtt, mx) in TRUNKS.items():
        if uri:
            n += 1
            o += "\n      Aor:  %-52s %s\n" % (t, mx)
            o += _contact(t, uri, st, rtt, "    ")
    return o + "\nObjects found: %d\n" % n


def contacts():
    o = "\n  Contact:  <Aor/ContactUri............................> <Hash....> <Status> <RTT(ms)..>\n" + SEP + "\n"
    n = 0
    for p, (num, tr, uri, rtt) in PHONES.items():
        if uri:
            n += 1
            o += _contact(p, uri, "Avail", rtt, "  ")
    for t, (tr, uri, st, rtt, mx) in TRUNKS.items():
        if uri:
            n += 1
            o += _contact(t, uri, st, rtt, "  ")
    return o + "\nObjects found: %d\n" % n


def auths():
    o = "\n Auth:  <AuthId/UserName.............................................................>\n" + SEP + "\n"
    for a in AUTHS:
        o += " Auth:  %s\n\n" % a
    return o + "Objects found: %d\n" % len(AUTHS)


def transports():
    o = "\nTransport:  <TransportId........>  <Type>  <cos>  <tos>  <BindAddress....................>\n" + SEP + "\n"
    for t, p, b in TRANSPORTS:
        o += "Transport:  %-25s %-8s 0      0  %s\n" % (t, p, b)
    return o + "\nObjects found: %d\n" % len(TRANSPORTS)


def identifies():
    o = ("\n   Identify:  <Identify/Endpoint.........................................................>\n"
         "        Match:  <criteria.........................>\n" + SEP + "\n")
    for name, m in IDENTIFIES:
        o += "   Identify:  %s/%s\n        Match: %s\n\n" % (name, name, m)
    return o + "Objects found: %d\n" % len(IDENTIFIES)


def registrations():
    return ("\n <Registration/ServerURI..............................>  <Auth....................>  <Status.......>\n"
            + SEP + "\n"
            " provider-a/sip:sip.example.net                          provider-a                  Registered        (exp. 547s)\n"
            "\nObjects found: 1\n")


def _channels():
    try:
        with open(STATE) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = []
    d = [c for c in d if time.time() - c["t0"] < 90]
    _save(d)
    return d


def _save(d):
    with open(STATE, "w") as f:
        json.dump(d, f)


def channels_concise():
    o = ""
    for c in _channels():
        o += "%s!%s!%s!1!Up!%s!%s!%s!!!3!%d!%s!%s\n" % (c["ch"], c["ctx"], c["exten"], c["app"], c["data"], c["cid"],
                                                       int(time.time() - c["t0"]), c["bridge"], c["ch"])
    return o


def originate(cmd):
    m = re.match(r"channel originate (\S+) (extension|application) (.*)", cmd)
    if not m:
        return "Usage: channel originate <tech/data> application|extension ...\n", 1
    target, _, rest = m.groups()
    d = _channels()
    t0 = time.time()
    sid = "%08x" % (int(t0 * 1000) & 0xffffffff)
    if target.startswith("Local/"):
        dest = target[6:]
        exten, ctx = (dest.split("@") + ["default"])[:2]
        d.append({"ch": "Local/%s-%s;1" % (dest, sid), "ctx": ctx, "exten": exten, "app": "AppDial",
                  "data": "(Outgoing Line)", "cid": "", "t0": t0, "bridge": "b-" + sid})
        number = exten.split("*")[-1]
        trunk = {"8": "provider-a", "9": "provider-b"}.get(number[:1])
        if trunk:
            d.append({"ch": "PJSIP/%s-%s" % (trunk, sid), "ctx": "dial-out", "exten": "s", "app": "Dial",
                      "data": "PJSIP/%s@%s,25,tT" % (number[1:], trunk), "cid": "", "t0": t0, "bridge": "b-" + sid})
    else:
        ep = target.split("/", 1)[1]
        d.append({"ch": "PJSIP/%s-%s" % (ep, sid), "ctx": "internal", "exten": rest.split("@")[0],
                  "app": "AppDial", "data": "(Outgoing Line)", "cid": ep, "t0": t0, "bridge": "b-" + sid})
    _save(d)
    return "", 0


TEXT = {
    "core show version": "Asterisk 22.1.0 (simulated by fake_asterisk.py)\n",
    "core show uptime": "System uptime: 3 days, 4 hours, 12 minutes, 9 seconds\nLast reload: 2 hours, 1 minute, 40 seconds\n",
    "module show like originate": ("Module                         Description                              Use Count  Status      Support Level\n"
                                   "res_clioriginate.so            Call origination and redirection from th 0          Running              core\n"
                                   "1 modules loaded\n"),
    "acl show": "\nacl\n---\ntrusted\n",
}

COMMANDS = {"pjsip show endpoints": endpoints, "pjsip show aors": aors, "pjsip show contacts": contacts,
            "pjsip show auths": auths, "pjsip show transports": transports, "pjsip show identifies": identifies,
            "pjsip show registrations": registrations, "core show channels concise": channels_concise}


def main(argv):
    if len(argv) < 2 or argv[0] != "-rx":
        print("fake_asterisk.py: only -rx \"<command>\" is supported", file=sys.stderr)
        return 1
    cmd = " ".join(argv[1].split())
    if cmd in COMMANDS:
        sys.stdout.write(COMMANDS[cmd]())
    elif cmd in TEXT:
        sys.stdout.write(TEXT[cmd])
    elif cmd.startswith("channel originate"):
        out, rc = originate(cmd)
        sys.stdout.write(out)
        return rc
    elif cmd.startswith("channel request hangup"):
        ch = cmd.split()[-1]
        _save([c for c in _channels() if c["ch"] != ch])
        print("Requested Hangup on channel '%s'" % ch)
    elif cmd == "core show channels":
        n = len(_channels())
        print("%d active channels\n%d active calls" % (n, n // 2))
    elif cmd == "dialplan reload":
        print("Dialplan reloaded.")
    elif cmd.startswith("module reload"):
        for m in cmd.split()[2:]:
            print("Module '%s' reloaded successfully." % m)
    else:
        print("No such command '%s' (simulated Asterisk)" % cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
