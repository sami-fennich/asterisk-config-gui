#!/usr/bin/env python3
"""
astconf-gui -- a small web GUI to view and edit Asterisk .conf files in place.

* Reads every *.conf file in the Asterisk config directory (default /etc/asterisk)
  and its subfolders (e.g. customs/), skipping keys/.
* Shows each file as sections ([name](options)) with their key = value / key => value lines.
* Add, edit and delete lines; add, rename and delete sections; or edit the raw text.
* Comments, blank lines, spacing and line order are preserved -- only the touched
  line(s) change.
* Every save first writes a backup copy (default /var/backups/astconf-gui) and
  refuses to save if the file changed on disk since you loaded it.
* Optional "Apply" buttons run `asterisk -rx "<command>"` (dialplan / PJSIP / ACL reload).

Python 3.8+ standard library only -- nothing to install.

Usage (on the Asterisk server):
    sudo python3 astconf_gui.py                       # http://127.0.0.1:8099, local only
    sudo ASTGUI_PASSWORD='choose-one' python3 astconf_gui.py --bind 192.0.2.5   # LAN/VPN address
    python3 astconf_gui.py --confdir ./test-conf --backup-dir ./bk   # try on a copy

Options: --confdir DIR  --bind ADDR  --port N  --backup-dir DIR  --readonly  --docs FILE
Hover help comes from Asterisk's own documentation, /var/lib/asterisk/documentation/core-en_US.xml.
Listening on anything other than localhost requires ASTGUI_PASSWORD
(HTTP basic auth, user name is ignored). ASTGUI_ASTERISK can point to a
non-standard asterisk binary.

Project home: https://github.com/sami-fennich/asterisk-config-gui (MIT licence)
"""

__version__ = "1.0.0"

import argparse
import base64
import datetime
import glob
import hashlib
import hmac
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

# Commands offered under "Apply". Adjust to your build. (On this Asterisk 22
# build there is no "pjsip reload"; module reloads are used instead.)
RELOAD_COMMANDS = {
    "dialplan": "dialplan reload",
    "pjsip": "module reload res_pjsip.so res_pjsip_endpoint_identifier_ip.so "
             "res_pjsip_outbound_registration.so",
    "acl": "module reload acl",
}

# Read-only "show" commands offered on the Live status page.
# param: which config names to suggest ("endpoint", "registration", "aor", "context").
SHOW_COMMANDS = [
    {"group": "Overview", "id": "version", "label": "Version", "cmd": "core show version",
     "help": "Asterisk version and build"},
    {"group": "Overview", "id": "uptime", "label": "Uptime", "cmd": "core show uptime",
     "help": "Time since start and since the last reload"},
    {"group": "Overview", "id": "calls", "label": "Call counters", "cmd": "core show calls",
     "help": "Active calls and calls processed since start"},
    {"group": "Overview", "id": "channels", "label": "Active channels", "cmd": "core show channels",
     "help": "Every call leg in progress right now"},
    {"group": "Overview", "id": "settings", "label": "Core settings", "cmd": "core show settings",
     "help": "Global settings: paths, limits, verbosity"},
    {"group": "PJSIP (SIP)", "id": "registrations", "label": "Registrations", "cmd": "pjsip show registrations",
     "help": "Outbound registrations to the SBCs and their state"},
    {"group": "PJSIP (SIP)", "id": "endpoints", "label": "Endpoints", "cmd": "pjsip show endpoints",
     "help": "Phones and trunks with state, auth, AOR, contacts, transport"},
    {"group": "PJSIP (SIP)", "id": "contacts", "label": "Contacts", "cmd": "pjsip show contacts",
     "help": "Where each AOR is reachable, with qualify status and RTT"},
    {"group": "PJSIP (SIP)", "id": "aors", "label": "AORs", "cmd": "pjsip show aors",
     "help": "Addresses of record and their contacts"},
    {"group": "PJSIP (SIP)", "id": "transports", "label": "Transports", "cmd": "pjsip show transports",
     "help": "Listening sockets: protocol, address and port"},
    {"group": "PJSIP (SIP)", "id": "identifies", "label": "Identify rules", "cmd": "pjsip show identifies",
     "help": "IP match rules that map incoming traffic to a trunk"},
    {"group": "PJSIP (SIP)", "id": "auths", "label": "Auth objects", "cmd": "pjsip show auths",
     "help": "Authentication objects (user names only)"},
    {"group": "PJSIP (SIP)", "id": "pjchannels", "label": "SIP channels", "cmd": "pjsip show channels",
     "help": "SIP call legs in progress"},
    {"group": "PJSIP (SIP)", "id": "chstats", "label": "RTP statistics", "cmd": "pjsip show channelstats",
     "help": "Packets, loss and jitter of active calls"},
    {"group": "Details for one name", "id": "endpoint1", "label": "Endpoint", "cmd": "pjsip show endpoint {arg}",
     "param": "endpoint", "help": "All endpoint settings as loaded (templates applied)"},
    {"group": "Details for one name", "id": "registration1", "label": "Registration",
     "cmd": "pjsip show registration {arg}", "param": "registration",
     "help": "One outbound registration in detail"},
    {"group": "Details for one name", "id": "aor1", "label": "AOR", "cmd": "pjsip show aor {arg}",
     "param": "aor", "help": "One AOR with its contacts"},
    {"group": "Details for one name", "id": "context1", "label": "Dialplan context", "cmd": "dialplan show {arg}",
     "param": "context", "help": "One context, or exten@context"},
    {"group": "Dialplan", "id": "dialplan", "label": "Whole dialplan", "cmd": "dialplan show",
     "help": "All contexts as Asterisk loaded them"},
    {"group": "Dialplan", "id": "globals", "label": "Global variables", "cmd": "dialplan show globals",
     "help": "Variables from [globals] as loaded"},
    {"group": "Dialplan", "id": "hints", "label": "Hints", "cmd": "core show hints",
     "help": "Presence hints (BLF)"},
    {"group": "System", "id": "modpjsip", "label": "PJSIP modules", "cmd": "module show like pjsip",
     "help": "Loaded PJSIP modules and their status"},
    {"group": "System", "id": "acl", "label": "ACLs", "cmd": "acl show",
     "help": "Named access lists as loaded (e.g. trusted_subnet)"},
    {"group": "System", "id": "rtp", "label": "RTP settings", "cmd": "rtp show settings",
     "help": "RTP port range and media settings"},
    {"group": "System", "id": "cdr", "label": "CDR status", "cmd": "cdr show status",
     "help": "Call detail record logging"},
    {"group": "System", "id": "logger", "label": "Log channels", "cmd": "logger show channels",
     "help": "Where Asterisk logs and at which levels"},
]
SHOW_ARG_RE = re.compile(r"^[A-Za-z0-9_.@+#*/:-]{1,80}$")
CUSTOM_SHOW_RE = re.compile(
    r"^(core|pjsip|dialplan|module|acl|cdr|cel|rtp|udptl|logger|bridge|channel|features|stun|ari|"
    r"http|database|voicemail|queue|confbridge|srtp)\s+show(\s+[A-Za-z0-9_.@+#*/:,=-]+)*$")
MAX_OUTPUT = 2 * 1024 * 1024

SECRET_KEY_RE = re.compile(r"(pass|secret|md5_cred|token)", re.I)
FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*\.conf$")
DIRPART_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
SKIP_DIRS = {"keys"}
MAX_DEPTH = 2  # e.g. customs/T5_REG_TCP.conf
BACKUP_ID_RE = re.compile(r"^\d{8}-\d{6}-\d{6}$")
MAX_BACKUPS_PER_FILE = 100

DOCS_DIR = "/var/lib/asterisk/documentation"   # core-en_US.xml lives here
DOCS_FILE = None                                 # --docs overrides
DOCS_ALIASES = {"acl.conf": "named_acl.conf"}    # file name -> name used in the docs
_DOCS = None
_DOCS_LOCK = threading.Lock()

CONF_DIR = "/etc/asterisk"
BACKUP_DIR = "/var/backups/astconf-gui"
READONLY = False
PASSWORD = os.environ.get("ASTGUI_PASSWORD", "")
LOCK = threading.Lock()


class ApiError(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


# ---------------------------------------------------------------------------
# Parsing (line based, lossless)
# ---------------------------------------------------------------------------

HEADER_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:\(([^)]*)\))?\s*$")
ENTRY_RE = re.compile(r"^(\s*)([^=]*?\S)(\s*)(=>|=)(\s*)(.*?)\s*$")


def split_comment(line):
    """Split at the first unescaped ';'. Returns (content, comment_incl_semicolon)."""
    for i, ch in enumerate(line):
        if ch == ";" and (i == 0 or line[i - 1] != "\\"):
            return line[:i], line[i:]
    return line, ""


def scan_line(s, depth):
    """Strip comments from one line exactly like Asterisk's config parser (main/config.c).

    ';--' starts a block comment only if the next char is NOT '-' (so ';-----' rulers are
    plain line comments); '--;' ends one; block comments nest; '\\;' is an escaped ';'.
    Returns (visible_content, line_comment, depth_after, touched_block_comment).
    """
    out, i, n = [], 0, len(s)
    touched = depth > 0
    seg = 0
    while i < n:
        if s[i] == ";" and not (i > 0 and s[i - 1] == "\\"):
            if s[i + 1:i + 3] == "--" and (i + 3 >= n or s[i + 3] != "-"):
                if depth == 0:
                    out.append(s[seg:i])
                depth += 1
                touched = True
                i += 3
                continue
            if depth > 0 and i >= 2 and s[i - 2:i] == "--":
                depth -= 1
                i += 1
                if depth == 0:
                    seg = i
                continue
            if depth == 0:
                out.append(s[seg:i])
                return "".join(out), s[i:], depth, touched
        i += 1
    if depth == 0:
        out.append(s[seg:])
    return "".join(out), "", depth, touched


def unescape(v):
    return v.replace("\\;", ";")


def escape(v):
    return re.sub(r"(?<!\\);", r"\\;", v)


def parse(lines):
    """Return a list of sections. Element 0 is the preamble (lines before the first header)."""
    pre = {"name": None, "opts": "", "header_ln": None, "comment": "",
           "entries": [], "directives": [], "other": []}
    sections = [pre]
    cur = pre
    depth = 0
    for i, raw in enumerate(lines):
        content, comment, depth, touched = scan_line(raw.rstrip("\r\n"), depth)
        c = content.strip()
        if not c:
            continue
        ctext = comment[1:].strip() if comment else ""
        if c.startswith("#"):
            cur["directives"].append({"ln": i, "text": c, "comment": ctext})
            continue
        m = HEADER_RE.match(content)
        if m:
            cur = {"name": m.group(1).strip(), "opts": (m.group(2) or "").strip(),
                   "header_ln": i, "comment": ctext,
                   "entries": [], "directives": [], "other": []}
            sections.append(cur)
            continue
        m = ENTRY_RE.match(content)
        if m:
            key, op, val = m.group(2).strip(), m.group(4), m.group(6)
            cur["entries"].append({
                "ln": i, "key": key, "op": op, "value": unescape(val),
                "comment": ctext, "secret": bool(SECRET_KEY_RE.search(key)),
                "locked": touched,  # line shares text with a ;-- --; block comment
            })
        else:
            cur["other"].append({"ln": i, "text": c})

    # Section boundaries and derived info
    for idx, sec in enumerate(sections):
        nxt = next((x["header_ln"] for x in sections[idx + 1:]), None)
        sec["end"] = nxt if nxt is not None else len(lines)
        lns = [sec["header_ln"]] if sec["header_ln"] is not None else []
        lns += [e["ln"] for e in sec["entries"]] + [d["ln"] for d in sec["directives"]]
        lns += [o["ln"] for o in sec["other"]]
        sec["last_ln"] = max(lns) if lns else None
        # last line that really belongs to the section (directives like #include
        # belong to the file, not to the section above them)
        own = [sec["header_ln"]] if sec["header_ln"] is not None else []
        own += [e["ln"] for e in sec["entries"]] + [o["ln"] for o in sec["other"]]
        sec["last_own_ln"] = max(own) if own else None
        opts = [o.strip() for o in sec["opts"].split(",") if o.strip()]
        sec["template"] = "!" in opts
        sec["append"] = "+" in opts
        sec["inherits"] = [o for o in opts if o not in ("!", "+")]
        sec["type"] = next((e["value"].strip() for e in sec["entries"] if e["key"] == "type"), "")
    return sections


# ---------------------------------------------------------------------------
# Dialplan: group exten/same lines into extension blocks
# ---------------------------------------------------------------------------

def is_dialplan(name):
    return (name or "").split("/")[-1].startswith("extensions")


def split_fields(v, n):
    """Split a dialplan value on commas into at most n fields, ignoring commas inside [] or ()."""
    out, cur, depth = [], [], 0
    for ch in v:
        if ch in "[(":
            depth += 1
        elif ch in "])" and depth:
            depth -= 1
        if ch == "," and depth == 0 and len(out) < n - 1:
            out.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur))
    return out + [""] * (n - len(out))


PRI_RE = re.compile(r"^\s*([^()]*?)\s*(?:\(([^)]*)\))?\s*$")


def add_blocks(secs, lines):
    """Attach sec['blocks'] and e['dp'] (computed priority etc.) like Asterisk's pbx_config does:
    'same' belongs to the last extension, 'n' = previous priority + 1, both within one context."""
    for sec in secs:
        blocks, cur, lastpri = [], None, None
        if sec["header_ln"] is None:
            sec["blocks"] = []
            continue
        for e in sec["entries"]:
            k = e["key"].lower()
            if k not in ("exten", "same"):
                continue
            if k == "exten":
                name, pri, app = split_fields(e["value"], 3)
                name = name.strip()
                if cur is None or cur["name"] != name or cur["closed"]:
                    cur = {"name": name, "lns": [], "steps": [], "closed": False}
                    blocks.append(cur)
            else:
                pri, app = split_fields(e["value"], 2)
                if cur is None:
                    cur = {"name": None, "lns": [], "steps": [], "closed": False}
                    blocks.append(cur)
            m = PRI_RE.match(pri)
            base, label = (m.group(1), m.group(2)) if m else (pri.strip(), None)
            plus = 0
            if "+" in base:
                base, _, p2 = base.partition("+")
                plus = int(p2) if p2.strip().isdigit() else 0
            base = base.strip()
            if base.lower() == "hint":
                num = "hint"
            elif base.lower() in ("n", "next"):
                num = lastpri + 1 if isinstance(lastpri, int) else None
            elif base.lower() in ("s", "same"):
                num = lastpri if isinstance(lastpri, int) else None
            elif base.isdigit():
                num = int(base)
            else:  # reference to a label of this extension
                num = next((st["num"] for st in cur["steps"] if st["label"] == base), None)
            if isinstance(num, int):
                num += plus
                lastpri = num
            step = {"ln": e["ln"], "num": num, "label": label, "app": app.strip()}
            cur["steps"].append(step)
            cur["lns"].append(e["ln"])
            e["dp"] = {"num": num, "label": label, "app": app.strip(), "block": len(blocks) - 1}
        # a block ends where another extension starts (include => lines etc. do not end it)
        first_seen = {}
        out = []
        for i, b in enumerate(blocks):
            first, last = b["lns"][0], b["lns"][-1]
            ents = [x for x in sec["entries"] if first <= x["ln"] <= last]
            out.append({"name": b["name"], "first": first, "last": last, "count": len(b["lns"]),
                        "raw": "".join(lines[first:last + 1]),
                        "locked": any(x["locked"] for x in ents),
                        "dup": first_seen.get(b["name"])})
            first_seen.setdefault(b["name"], first)
        sec["blocks"] = out
    return secs


def parse_block_text(text, orphan_ok=False):
    """Validate the text of an extension block. Returns the list of raw lines (without newline)."""
    rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while rows and not rows[-1].strip():
        rows.pop()
    while rows and not rows[0].strip():
        rows.pop(0)
    first_key = None
    for r in rows:
        st = r.strip()
        if not st or (st.startswith(";") and not st.startswith(";--")):
            continue
        if ";--" in st or "--;" in st:
            raise ApiError(400, "Block comments (;-- --;) are not supported here; use Raw text")
        if st.startswith("[") or st.startswith("#"):
            raise ApiError(400, "Section headers and #include lines are not allowed inside an extension: %s" % st)
        content, _ = split_comment(r)
        m = ENTRY_RE.match(content)
        if not m:
            raise ApiError(400, "Cannot read this line (expected 'key => value'): %s" % st)
        v_key(m.group(2))
        if first_key is None:
            first_key = m.group(2).strip().lower()
    if first_key is None:
        raise ApiError(400, "The block is empty; use the delete button to remove an extension")
    if first_key != "exten" and not orphan_ok:
        raise ApiError(400, "The first line of an extension must be an 'exten => …' line")
    return [r.rstrip() for r in rows]


def format_entry(key, op, value, style_line=None):
    """Build an entry line, keeping indentation/spacing/comment of style_line if given."""
    v = escape(value)
    if style_line is not None:
        content, comment = split_comment(style_line.rstrip("\r\n"))
        m = ENTRY_RE.match(content)
        if m:
            ind, _, sp1, _, sp2, _ = m.groups()
            gap = content[len(content.rstrip()):] if comment else ""
            return "%s%s%s%s%s%s%s%s\n" % (ind, key, sp1, op, sp2, v, gap, comment)
    return "%s %s %s\n" % (key, op, v)


def newline_of(lines):
    return "\r\n" if lines and lines[0].endswith("\r\n") else "\n"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def v_key(k):
    k = (k or "").strip()
    if not k or any(c in k for c in "=;[]\r\n"):
        raise ApiError(400, "Invalid key (must not be empty or contain = ; [ ] or line breaks)")
    return k


def v_value(v):
    v = (v or "").strip()
    if "\n" in v or "\r" in v:
        raise ApiError(400, "Value must not contain line breaks")
    return v


def v_op(o):
    if o not in ("=", "=>"):
        raise ApiError(400, "Operator must be = or =>")
    return o


def v_secname(n):
    n = (n or "").strip()
    if not n or any(c in n for c in "[];\r\n"):
        raise ApiError(400, "Invalid section name")
    return n


def v_opts(o):
    o = (o or "").strip()
    if any(c in o for c in "()[];\r\n"):
        raise ApiError(400, "Invalid section options")
    return o


# ---------------------------------------------------------------------------
# File access
# ---------------------------------------------------------------------------

def conf_path(name):
    """Map 'pjsip.conf' or 'customs/T5_REG_TCP.conf' to a safe path inside CONF_DIR."""
    parts = (name or "").split("/")
    if (not name or len(parts) > MAX_DEPTH + 1 or not FILENAME_RE.match(parts[-1])
            or not all(DIRPART_RE.match(x) for x in parts[:-1])):
        raise ApiError(400, "Invalid file name")
    root = os.path.realpath(CONF_DIR)
    p = os.path.realpath(os.path.join(root, name))
    if not p.startswith(root + os.sep):
        raise ApiError(400, "Path outside the config directory")
    if not os.path.isfile(p):
        raise ApiError(404, "No such file: %s" % name)
    return p


def backup_prefix(name):
    return name.replace("/", "__") + "."


def read_text(p):
    with open(p, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def digest(text):
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def backup(name, p):
    os.makedirs(BACKUP_DIR, mode=0o700, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    pre = backup_prefix(name)
    shutil.copy2(p, os.path.join(BACKUP_DIR, pre + stamp))
    olds = sorted(f for f in os.listdir(BACKUP_DIR)
                  if f.startswith(pre) and BACKUP_ID_RE.match(f[len(pre):]))
    for f in olds[:-MAX_BACKUPS_PER_FILE]:
        try:
            os.remove(os.path.join(BACKUP_DIR, f))
        except OSError:
            pass


def write_text(name, p, text):
    if READONLY:
        raise ApiError(403, "Started with --readonly")
    backup(name, p)
    st = os.stat(p)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".astgui-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
            f.write(text)
        os.chmod(tmp, st.st_mode & 0o7777)
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except PermissionError:
            pass
        os.replace(tmp, p)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def file_view(name):
    p = conf_path(name)
    text = read_text(p)
    lines = text.splitlines(keepends=True)
    idx = build_index()
    fi = idx["F"].get(name)
    if fi is not None and "".join(fi["lines"]) == text:
        secs = fi["secs"]
    else:  # index is stale (should not happen); fall back to a plain parse
        secs = parse(lines)
        if is_dialplan(name):
            add_blocks(secs, lines)
    try:
        vchk = value_checks(name)
    except Exception:  # never let the checker break viewing a file
        vchk = {}
    for sec in secs:
        if sec["header_ln"] is not None:
            sec["usedby"] = idx["back"].get((name, sec["header_ln"]), [])
        for e in sec["entries"]:
            e["refs"] = idx["refs"].get((name, e["ln"]), [])
            if e["ln"] in vchk:
                e["vbad"] = vchk[e["ln"]]
            if sec["name"] and sec["name"].lower() == "globals" and is_dialplan(name):
                e["uses"] = idx["back"].get((name, e["ln"]), [])
    return {"name": name, "sha": digest(text), "line_count": len(lines),
            "dialplan": is_dialplan(name), "sections": secs,
            "status": file_status(idx, name), "groups": pj_groups(idx, name, secs),
            "includes": include_groups(lines, secs)}


# ---------------------------------------------------------------------------
# Value checks driven by the Asterisk documentation XML of the installed build
# ---------------------------------------------------------------------------
# Nothing here lists Asterisk options. Per option, the XML of the running
# version supplies (a) the allowed values (<enumlist>) and (b) the default.
# The only built-in rule is how Asterisk itself reads yes/no words
# (ast_true()/ast_false() in main/utils.c, unchanged for many versions).

ASTERISK_TRUE = {"yes", "true", "y", "t", "1", "on"}
ASTERISK_FALSE = {"no", "false", "n", "f", "0", "off"}


def _opt_doc(objs, obj, key):
    o = objs.get(obj) or {}
    if key in o:
        return o[key]
    lk = key.lower()
    for k, v in o.items():
        if k.lower() == lk:
            return v
        if v.get("re"):
            try:
                if re.fullmatch(k, key):
                    return v
            except re.error:
                pass
    return None


def value_issue(objs, obj, key, value):
    """None if the value is fine (or cannot be judged), else a dict describing the problem."""
    v = (value or "").strip()
    if not v or "${" in v or "$[" in v:
        return None
    if key.lower() == "type" and objs:
        if v not in objs:
            return {"kind": "type", "allowed": sorted(objs),
                    "msg": "'%s' is not a section type of this file in this Asterisk version." % v}
        return None
    d = _opt_doc(objs, obj, key)
    if not d:
        return None  # unknown option: reported separately
    en = d.get("en") or []
    if en:
        low = {x.lower() for x in en}
        if {"yes", "no"} <= low:  # yes/no in the list: Asterisk's other yes/no words are accepted too
            low |= ASTERISK_TRUE | ASTERISK_FALSE
        parts = [v] if v.lower() in low else [p.strip() for p in v.split(",") if p.strip()]
        bad = [p for p in parts if p.lower() not in low]
        if bad:
            return {"kind": "enum", "allowed": en,
                    "msg": "%s not in the documented values: %s." % (", ".join("'%s'" % b for b in bad), ", ".join(en))}
        return None
    df = (d.get("def") or "").strip().lower()
    if df in ("yes", "no") and v.lower() not in ASTERISK_TRUE | ASTERISK_FALSE:
        return {"kind": "bool", "allowed": ["yes", "no"],
                "msg": "Expects yes or no (documented default '%s'); '%s' is neither, so Asterisk may treat it as no or reject the section." % (d.get("def"), v)}
    return None


def section_doc_object(idx, f, sec, objs):
    if sec["header_ln"] is None:
        return None
    t = idx["ptype"](f, sec) if f in idx["pj_files"] else sec.get("type")
    if not t:
        for p in sec["inherits"]:
            for c in idx["tpls"].get(p, []):
                ts = next((x for x in idx["F"][c["file"]]["secs"] if x["header_ln"] == c["ln"]), None)
                if ts and ts.get("type"):
                    t = ts["type"]
                    break
            if t:
                break
    if t and t in objs:
        return t
    if sec["name"] in objs:
        return sec["name"]
    return None


def value_checks(name):
    """{line: issue} for one file."""
    d = load_docs()
    conf = doc_conf_for(name)
    objs = d["cfg"].get(conf, {}) if conf else {}
    if not objs:
        return {}
    idx = build_index()
    fi = idx["F"].get(name)
    if not fi:
        return {}
    out = {}
    for sec in fi["secs"]:
        obj = section_doc_object(idx, name, sec, objs)
        if not obj and not any(e["key"].lower() == "type" for e in sec["entries"]):
            continue
        for e in sec["entries"]:
            if e["key"].lower() == "type" and len(objs) < 2:
                continue
            iss = value_issue(objs, obj, e["key"], e["value"])
            if iss:
                out[e["ln"]] = iss
    return out


def list_files():
    out = []
    root = CONF_DIR
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirnames[:] = sorted(d for d in dirnames
                             if DIRPART_RE.match(d) and d not in SKIP_DIRS and depth < MAX_DEPTH)
        for f in filenames:
            if not FILENAME_RE.match(f):
                continue
            name = f if rel == "." else "%s/%s" % (rel.replace(os.sep, "/"), f)
            st = os.stat(os.path.join(dirpath, f))
            out.append({"name": name, "size": st.st_size,
                        "mtime": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(" ", "seconds")})
    out.sort(key=lambda x: (x["name"].count("/"), x["name"].lower()))
    return out



# ---------------------------------------------------------------------------
# Cross-file index: references between sections, contexts and variables
# ---------------------------------------------------------------------------

PJSIP_CORE_TYPES = {"endpoint", "aor", "auth", "transport", "registration", "identify", "acl",
                    "global", "system", "domain_alias", "contact", "phoneprov", "resource_list",
                    "outbound-publish", "inbound-publication", "asterisk-publication"}
# key -> (target kind, section types where the key is a reference, value is a list?)
PJSIP_REFS = {
    "transport": ("transport", {"endpoint", "registration"}, False),
    "aors": ("aor", {"endpoint"}, True),
    "auth": ("auth", {"endpoint"}, True),
    "outbound_auth": ("auth", {"endpoint", "registration", "aor"}, True),
    "endpoint": ("endpoint", {"identify", "registration"}, False),
    "context": ("context", {"endpoint"}, False),
    "subscribe_context": ("context", {"endpoint"}, False),
    "message_context": ("context", {"endpoint"}, False),
    "acl": ("named_acl", {"endpoint", "acl"}, True),
    "contact_acl": ("named_acl", {"endpoint", "acl"}, True),
}
KIND_LABEL = {"transport": "transport", "aor": "AOR", "auth": "auth", "endpoint": "endpoint",
              "context": "dialplan context", "named_acl": "ACL in acl.conf", "template": "template",
              "var": "global variable", "label": "label"}
BUILTIN_VARS = set("""EXTEN CONTEXT PRIORITY CHANNEL UNIQUEID LINKEDID EPOCH DATETIME TIMESTAMP SYSTEMNAME
ENTITYID HANGUPCAUSE DIALSTATUS DIALEDTIME ANSWEREDTIME DIALEDPEERNAME DIALEDPEERNUMBER RINGTIME
PROGRESSTIME TRANSFERSTATUS TRANSFERSTATUSPROTOCOL BLINDTRANSFER ATTENDEDTRANSFER INVALID_EXTEN LANGUAGE
ACCOUNTCODE GOSUB_RETVAL GOSUB_RESULT HINT HINTNAME DNID RDNIS MACRO_EXTEN MACRO_CONTEXT MACRO_PRIORITY
ASTETCDIR ASTMODDIR ASTVARLIBDIR ASTDBDIR ASTKEYDIR ASTDATADIR ASTAGIDIR ASTSPOOLDIR ASTRUNDIR ASTLOGDIR
ASTSBINDIR BRIDGEPEER BRIDGEPVTCALLID FORWARD_CONTEXT FORWARDERNAME PICKUPMARK QUEUESTATUS VMSTATUS
PLAYBACKSTATUS SYSTEMSTATUS AGISTATUS ARGC""".split())
VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)")
PJSIP_DIAL_RE = re.compile(r"PJSIP/([^,&)\s]+)")
INCLUDE_RE = re.compile(r'^#\s*(?:try)?include\s+"?([^"\s]+)"?')

_IDX = {"sig": None, "data": None}
_IDX_LOCK = threading.Lock()


def _resolve_include(path):
    p = path.strip()
    rel = None
    if p.startswith("/"):
        for root in (CONF_DIR, "/etc/asterisk"):
            r = root.rstrip("/") + "/"
            if p.startswith(r):
                rel = p[len(r):]
                break
        if rel is None:
            return []
    else:
        rel = p
    rel = os.path.normpath(rel).replace(os.sep, "/")
    if rel.startswith(".."):
        return []
    if any(c in rel for c in "*?["):
        root = os.path.realpath(CONF_DIR)
        return sorted(os.path.relpath(f, root).replace(os.sep, "/")
                      for f in glob.glob(os.path.join(root, rel)) if os.path.isfile(f))
    return [rel] if os.path.isfile(os.path.join(CONF_DIR, rel)) else []


def _args_with_offsets(s, start, n=None):
    """Split s[start:] (argument text) on top-level commas -> list of (text, offset)."""
    out, depth, cur0, i = [], 0, start, start
    while i < len(s):
        ch = s[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0 and (n is None or len(out) < n - 1):
            out.append((s[cur0:i], cur0))
            cur0 = i + 1
        i += 1
    out.append((s[cur0:i], cur0))
    return out


def _token(text, off):
    """Strip a field and return (token, start, end) in absolute offsets."""
    lead = len(text) - len(text.lstrip())
    tok = text.strip()
    return tok, off + lead, off + lead + len(tok)


def build_index():
    files = list_files()
    sig = []
    for f in files:
        try:
            st = os.stat(os.path.join(CONF_DIR, f["name"]))
            sig.append((f["name"], st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    sig = tuple(sig)
    with _IDX_LOCK:
        if _IDX["sig"] == sig:
            return _IDX["data"]
        data = _build_index([f["name"] for f in files])
        _IDX["sig"], _IDX["data"] = sig, data
        return data


def _build_index(names):
    F = {}
    for n in names:
        try:
            lines = read_text(conf_path(n)).splitlines(keepends=True)
        except (OSError, ApiError):
            continue
        secs = parse(lines)
        if is_dialplan(n):
            add_blocks(secs, lines)
        F[n] = {"lines": lines, "secs": secs}

    def includes(n):
        out = []
        for sec in F.get(n, {}).get("secs", []):
            for d in sec["directives"]:
                m = INCLUDE_RE.match(d["text"])
                if m:
                    out += _resolve_include(m.group(1))
        return out

    def closure(root):
        seen, todo = set(), [root] if root in F else []
        while todo:
            n = todo.pop()
            if n in seen:
                continue
            seen.add(n)
            todo += [x for x in includes(n) if x in F]
        return seen

    pj_active = closure("pjsip.conf")
    dp_active = closure("extensions.conf")
    acl_active = closure("acl.conf")

    def raw_types(n):
        return {sec["type"] for sec in F[n]["secs"] if sec["type"]}

    pj_files = {n for n in F if n in pj_active or (raw_types(n) & {"endpoint", "aor", "auth", "transport",
                                                                    "registration", "identify"})}
    dp_files = {n for n in F if is_dialplan(n)}

    # templates and type resolution
    tpls = {}
    for n in sorted(pj_files, key=lambda x: (x not in pj_active, x)):
        for sec in F[n]["secs"]:
            if sec["template"] and sec["name"]:
                tpls.setdefault(sec["name"], []).append({"file": n, "ln": sec["header_ln"], "type": sec["type"]})

    def ptype(n, sec, depth=0):
        if sec["type"] or depth > 5:
            return sec["type"]
        for p in sec["inherits"]:
            cands = sorted(tpls.get(p, []), key=lambda c: c["file"] != n)
            for c in cands:
                if c["type"]:
                    return c["type"]
                tsec = next((x for x in F[c["file"]]["secs"] if x["header_ln"] == c["ln"]), None)
                if tsec:
                    t = ptype(c["file"], tsec, depth + 1)
                    if t:
                        return t
        return ""

    objs = {}
    for n in pj_files:
        for sec in F[n]["secs"]:
            if sec["header_ln"] is None or sec["template"]:
                continue
            t = ptype(n, sec)
            sec["ptype"] = t
            if t:
                objs.setdefault((t, sec["name"]), []).append({"file": n, "ln": sec["header_ln"],
                                                               "active": n in pj_active})
    ctxs, gvars, setvars = {}, {}, set()
    for n in sorted(dp_files, key=lambda x: (x not in dp_active, x)):
        for sec in F[n]["secs"]:
            if sec["header_ln"] is None:
                continue
            if sec["name"].lower() == "globals":
                for e in sec["entries"]:
                    gvars.setdefault(e["key"], {"file": n, "ln": e["ln"], "value": e["value"].strip(),
                                                "active": n in dp_active})
                continue
            if sec["name"].lower() == "general":
                continue
            ctxs.setdefault(sec["name"], []).append({"file": n, "ln": sec["header_ln"], "active": n in dp_active})
            for e in sec["entries"]:
                app = (e.get("dp") or {}).get("app", "")
                m = re.match(r"\s*(Set|MSet|setvar|Read|ReadExten)\s*\((.*)\)?\s*$", app, re.I | re.S)
                if not m:
                    continue
                parts = [a for a, _ in _args_with_offsets(app, app.index("(") + 1)]
                if m.group(1).lower() in ("read", "readexten"):
                    nm = parts[0].strip()
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", nm):
                        setvars.add(nm)
                else:
                    for a in parts:
                        mm = re.match(r"\s*_{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*=", a)
                        if mm:
                            setvars.add(mm.group(1))
    for n in pj_files:
        for sec in F[n]["secs"]:
            for e in sec["entries"]:
                if e["key"].lower() == "set_var":
                    mm = re.match(r"\s*_{0,2}([A-Za-z_][A-Za-z0-9_]*)\s*=", e["value"])
                    if mm:
                        setvars.add(mm.group(1))
    acls = {}
    for n in acl_active:
        for sec in F[n]["secs"]:
            if sec["header_ln"] is not None:
                acls.setdefault(sec["name"], []).append({"file": n, "ln": sec["header_ln"], "active": True})
    docvars = load_docs().get("vars", set())

    def pick(cands, src):
        if not cands:
            return None
        return sorted(cands, key=lambda c: (c["file"] != src, not c.get("active", True)))[0]

    refs, back = {}, {}

    def add(src, ln, s, e, kind, name, cands, where, src_active, note=None):
        c = pick(cands, src)
        r = {"s": s, "e": e, "kind": kind}
        if c is None:
            r["bad"] = "No %s named “%s” exists." % (KIND_LABEL.get(kind, kind), name)
        else:
            r["t"] = {"file": c["file"], "ln": c["ln"]}
            if src_active and not c.get("active", True) and c["file"] != src:
                r["bad"] = "“%s” is only defined in %s, which Asterisk does not load." % (name, c["file"])
            elif note:
                r["note"] = note
            back.setdefault((c["file"], c["ln"]), []).append({"file": src, "ln": ln, "where": where,
                                                              "off": not src_active})
        refs.setdefault((src, ln), []).append(r)

    # PJSIP references
    for n in pj_files:
        act = n in pj_active
        for sec in F[n]["secs"]:
            if sec["header_ln"] is None:
                continue
            t = sec.get("ptype") or ptype(n, sec)
            for p in sec["inherits"]:
                c = pick(tpls.get(p, []), n)
                inh = {"name": p}
                if c:
                    inh["t"] = {"file": c["file"], "ln": c["ln"]}
                    back.setdefault((c["file"], c["ln"]), []).append(
                        {"file": n, "ln": sec["header_ln"], "off": not act,
                         "where": "%s %s · inherits" % (sec.get("ptype") or ptype(n, sec) or "section", sec["name"])})
                else:
                    inh["bad"] = "No template named “%s” exists." % p
                sec.setdefault("inh", []).append(inh)
            if not t:
                continue
            for e in sec["entries"]:
                k = e["key"].lower()
                spec = PJSIP_REFS.get(k)
                if not spec or t not in spec[1] or e["secret"]:
                    continue
                kind, _, is_list = spec
                v = e["value"]
                fields = _args_with_offsets(v, 0) if is_list else [(v, 0)]
                for txt, off in fields:
                    tok, a, b = _token(txt, off)
                    if not tok or "$" in tok:
                        continue
                    if kind == "context":
                        cands = ctxs.get(tok, [])
                    elif kind == "named_acl":
                        cands = acls.get(tok, [])
                    else:
                        cands = objs.get((kind, tok), [])
                    add(n, e["ln"], a, b, kind, tok, cands, "%s %s · %s" % (t, sec["name"], e["key"]), act)

    # Dialplan references
    def var_ref(n, ln, s, a, name, where, act):
        if name in BUILTIN_VARS or name in docvars or re.match(r"^ARGV?\d+$", name):
            return
        if name in gvars:
            add(n, ln, a, a + len(name) + 3 if s[a + 2 + len(name):a + 3 + len(name)] == "}" else a + 2 + len(name),
                "var", name, [gvars[name]], where, act, note="%s = %s" % (name, gvars[name]["value"]))
        elif name not in setvars:
            end = a + 2 + len(name)
            if s[end:end + 1] == "}":
                end += 1
            refs.setdefault((n, ln), []).append({"s": a, "e": end, "kind": "var",
                "bad": "Variable %s is not defined in [globals] and is never set with Set()/Read() — it is empty." % name})

    for n in dp_files:
        act = n in dp_active
        for sec in F[n]["secs"]:
            if sec["header_ln"] is None or sec["name"].lower() in ("globals", "general"):
                continue
            for b in sec.get("blocks", []):
                for mm in VAR_RE.finditer(b["name"] or ""):
                    gv = gvars.get(mm.group(1))
                    if gv:
                        back.setdefault((gv["file"], gv["ln"]), []).append(
                            {"file": n, "ln": b["first"], "off": not act,
                             "where": "[%s] pattern %s" % (sec["name"], b["name"])})
            labels = {}
            for e in sec["entries"]:
                d = e.get("dp")
                if d and d.get("label"):
                    nm = sec["blocks"][d["block"]]["name"]
                    labels.setdefault((nm, d["label"]), e["ln"])
            for e in sec["entries"]:
                k = e["key"].lower()
                where = "[%s] %s" % (sec["name"], e["key"])
                if k == "include":
                    tok, a, b = _token(e["value"], 0)
                    tok2 = tok.split("|")[0].split(",")[0].strip()
                    if tok2 and "$" not in tok2:
                        add(n, e["ln"], a, a + len(tok2), "context", tok2, ctxs.get(tok2, []), where, act)
                    continue
                d = e.get("dp")
                if not d:
                    continue
                s = d["app"]
                bname = sec["blocks"][d["block"]]["name"]
                where = "[%s] %s" % (sec["name"], bname)
                m = re.match(r"\s*([A-Za-z][A-Za-z0-9_]*)\s*\(", s)
                app = m.group(1).lower() if m else ""
                if m:
                    args = _args_with_offsets(s, m.end())
                    dests = []
                    if app in ("goto", "gosub"):
                        end = args[-1][1] + len(args[-1][0])
                        dests.append((s[m.end():end], m.end()))
                    elif app in ("gotoif", "gosubif"):
                        whole = s[m.end():]
                        qi = whole.rfind("?")
                        if qi >= 0:
                            rest = whole[qi + 1:]
                            close = rest.rfind(")")
                            rest = rest[:close] if close >= 0 else rest
                            ci = rest.find(":")
                            parts = [(rest, 0)] if ci < 0 else [(rest[:ci], 0), (rest[ci + 1:], ci + 1)]
                            for txt, o in parts:
                                dests.append((txt, m.end() + qi + 1 + o))
                    for txt, off in dests:
                        fl = _args_with_offsets(txt, 0, 3)
                        fl = [(x, off + o) for x, o in fl if x.strip() != "" or len(fl) > 1]
                        if len(fl) == 3:
                            tok, a, b = _token(*fl[0])
                            if tok and "$" not in tok:
                                add(n, e["ln"], a, b, "context", tok, ctxs.get(tok, []), where, act)
                        elif len(fl) == 1:
                            tok, a, b = _token(*fl[0])
                            if tok and "$" not in tok and not tok.isdigit() and not re.match(r"^[ns]([+-]\d+)?$", tok):
                                ln_ = labels.get((bname, tok))
                                if ln_ is None:
                                    refs.setdefault((n, e["ln"]), []).append({"s": a, "e": b, "kind": "label",
                                        "bad": "No label “%s” in extension “%s”." % (tok, bname)})
                                else:
                                    refs.setdefault((n, e["ln"]), []).append({"s": a, "e": b, "kind": "label",
                                        "t": {"file": n, "ln": ln_}})
                    if app == "dial" and len(args) >= 3:
                        opt, oo = args[2]
                        for mm in re.finditer(r"(?<![A-Za-z])[bBU]\(\s*([^,\^)]+)\s*[,\^]", opt):
                            tok = mm.group(1).strip()
                            if "$" not in tok:
                                a = oo + mm.start(1)
                                add(n, e["ln"], a, a + len(tok), "context", tok, ctxs.get(tok, []), where, act)
                for mm in PJSIP_DIAL_RE.finditer(s):
                    part, base = mm.group(1), mm.start(1)
                    if "sip:" in part.lower():
                        continue
                    ep, epo = (part.rsplit("@", 1)[1], base + part.rindex("@") + 1) if "@" in part else (part, base)
                    note = None
                    mv = re.match(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$", ep)
                    if mv and mv.group(1) in gvars:
                        gv = gvars[mv.group(1)]
                        note = "%s = %s" % (mv.group(1), gv["value"])
                        target = gv["value"]
                        back.setdefault((gv["file"], gv["ln"]), []).append({"file": n, "ln": e["ln"], "where": where,
                                                                            "off": not act})
                    elif "$" in ep or not ep:
                        continue
                    else:
                        target = ep
                    if "$" in target:
                        continue
                    add(n, e["ln"], epo, epo + len(ep), "endpoint", target, objs.get(("endpoint", target), []),
                        where, act, note=note)
                covered = [(r["s"], r["e"]) for r in refs.get((n, e["ln"]), [])]
                for mm in VAR_RE.finditer(s):
                    if s[mm.end():mm.end() + 1] == "(":
                        continue
                    if any(a <= mm.start() < b for a, b in covered):
                        continue
                    var_ref(n, e["ln"], s, mm.start(), mm.group(1), where, act)

    return {"F": F, "refs": refs, "back": back, "pj_active": pj_active, "dp_active": dp_active,
            "pj_files": pj_files, "dp_files": dp_files, "objs": objs, "tpls": tpls, "ptype": ptype,
            "gvars": gvars}


INC_ANY_RE = re.compile(r'^\s*(;+\s*)?#\s*(try)?include\s+"?([^"\s]+)"?')


def _heading_text(st):
    t = st.lstrip(";").strip().strip("=-*# ").strip()
    return t if t and len(t) <= 80 else None


def include_groups(lines, secs):
    """#include lines (active and commented out) with the comment headings around them,
    grouped by the section they physically follow."""
    heads = [x["header_ln"] for x in secs if x["header_ln"] is not None]

    def sec_of(ln):
        last = None
        for h in heads:
            if h <= ln:
                last = h
        return last

    out, cur, buf = [], None, []
    for i, l in enumerate(lines):
        m = INC_ANY_RE.match(l)
        if m:
            sh = sec_of(i)
            if cur is None or cur["sec"] != sh:
                cur = {"sec": sh, "items": []}
                out.append(cur)
                # headings directly above the first include (only comments/blank lines in between)
                pre, j = [], i - 1
                while j >= 0 and len(pre) < 3:
                    st = lines[j].strip()
                    if not st:
                        j -= 1
                        continue
                    if st.startswith(";") and not INC_ANY_RE.match(lines[j]) and not st.startswith(";--"):
                        t = _heading_text(st)
                        if t:
                            pre.insert(0, {"ln": j, "kind": "head", "text": t})
                        j -= 1
                        continue
                    break
                cur["items"] += pre
                buf = []
            cur["items"] += buf
            buf = []
            tg = _resolve_include(m.group(3))
            cur["items"].append({"ln": i, "kind": "inc", "active": not m.group(1), "try": bool(m.group(2)),
                                 "path": m.group(3), "target": tg[0] if len(tg) == 1 else None, "n": len(tg)})
        elif cur is not None:
            st = l.strip()
            if not st:
                continue
            if st.startswith(";") and not st.startswith(";--"):
                t = _heading_text(st)
                if t:
                    buf.append({"ln": i, "kind": "head", "text": t})
                continue
            cur, buf = None, []
    return out


def file_status(idx, name):
    if name in idx["pj_files"] and name != "pjsip.conf":
        return {"family": "pjsip", "loaded": name in idx["pj_active"]}
    if name in idx["dp_files"] and name != "extensions.conf":
        return {"family": "dialplan", "loaded": name in idx["dp_active"]}
    return None


def pj_groups(idx, name, secs):
    """Phones and trunks: an endpoint plus the auth/aor/registration/identify sections that belong to it."""
    if name not in idx["pj_files"]:
        return []
    ptype = lambda sec: sec.get("ptype") or idx["ptype"](name, sec)
    real = [x for x in secs if x["header_ln"] is not None and not x["template"]]
    by_nt = {}
    for x in real:
        by_nt.setdefault((ptype(x), x["name"]), []).append(x)
    groups, owner = [], {}
    for sec in real:
        if ptype(sec) != "endpoint":
            continue

        def vals(key):
            return [v.strip() for e in sec["entries"] if e["key"].lower() == key
                    for v in e["value"].split(",") if v.strip()]
        mem = [sec]
        for a in vals("auth") + vals("outbound_auth"):
            mem += by_nt.get(("auth", a), [])
        for a in vals("aors"):
            mem += by_nt.get(("aor", a), [])
        for x in real:
            if ptype(x) in ("registration", "identify") and any(
                    e["key"].lower() == "endpoint" and e["value"].strip() == sec["name"] for e in x["entries"]):
                mem.append(x)
        for x in real:
            if x["name"] == sec["name"] and ptype(x) != "endpoint":
                mem.append(x)
        seen, members = set(), []
        for x in mem:
            if x["header_ln"] not in seen:
                seen.add(x["header_ln"])
                members.append(x)
        members.sort(key=lambda x: x["header_ln"])
        kinds = {ptype(x) for x in members}
        trunk = bool(kinds & {"registration", "identify"}) or bool(vals("outbound_auth"))
        cid = next((e["value"] for e in sec["entries"] if e["key"].lower() == "callerid"), "")
        for x in members:
            owner.setdefault(x["header_ln"], []).append(sec["header_ln"])
        groups.append({"name": sec["name"], "kind": "trunk" if trunk else "phone", "endpoint": sec["header_ln"],
                       "members": [{"hln": x["header_ln"], "type": ptype(x), "name": x["name"],
                                    "last": x["last_own_ln"]} for x in members],
                       "callerid": cid})
    for g in groups:
        for m in g["members"]:
            m["shared"] = len(owner.get(m["hln"], [])) > 1
    return groups


def problems():
    idx = build_index()
    out = []
    for (f, ln), rs in sorted(idx["refs"].items()):
        st = file_status(idx, f)
        if st and not st["loaded"]:
            continue
        for r in rs:
            if r.get("bad"):
                lines = idx["F"][f]["lines"]
                out.append({"file": f, "ln": ln, "text": lines[ln].strip()[:160], "msg": r["bad"]})
        # templates
    for f in sorted(idx["pj_files"]):
        st = file_status(idx, f)
        if st and not st["loaded"]:
            continue
        for sec in idx["F"][f]["secs"]:
            for inh in sec.get("inh", []):
                if inh.get("bad"):
                    out.append({"file": f, "ln": sec["header_ln"], "text": "[%s](%s)" % (sec["name"], sec["opts"]),
                                "msg": inh["bad"]})
    inactive = [{"file": f, "family": file_status(idx, f)["family"]} for f in sorted(idx["F"])
                if file_status(idx, f) and not file_status(idx, f)["loaded"]]
    values = []
    for f in sorted(idx["F"]):
        st = file_status(idx, f)
        if st and not st["loaded"]:
            continue
        try:
            vc = value_checks(f)
        except Exception:
            vc = {}
        for ln, iss in sorted(vc.items()):
            values.append({"file": f, "ln": ln, "text": idx["F"][f]["lines"][ln].strip()[:160], "msg": iss["msg"], "kind": iss["kind"]})
    return {"broken": out, "inactive": inactive, "values": values}



# ---------------------------------------------------------------------------
# Loaded check: which PJSIP sections did the running Asterisk really create?
# ---------------------------------------------------------------------------
# Version independent: Asterisk itself is the validator. A section that is in
# the files but not in "pjsip show ..." was rejected at load (invalid option or
# value, missing mandatory option) or the files changed after the last reload.

LOADED_CMDS = [  # (type, read-only command, regex for one object name)
    ("endpoint", "pjsip show endpoints", r"^\s*Endpoint:\s+([^\s/<][^\s/]*)"),
    ("aor", "pjsip show aors", r"^\s*Aor:\s+([^\s<][^\s]*)"),
    ("auth", "pjsip show auths", r"^\s*Auth:\s+([^\s/<][^\s/]*)/"),
    ("transport", "pjsip show transports", r"^\s*Transport:\s+([^\s<][^\s]*)"),
    ("identify", "pjsip show identifies", r"^\s*Identify:\s+([^\s/<][^\s/]*)/"),
    ("registration", "pjsip show registrations", r"^\s*([^\s/<][^\s/]*)/sips?:\S*"),
]


def loaded_check():
    if not find_asterisk():
        raise ApiError(400, "The asterisk program was not found on this machine.")
    idx = build_index()
    defined = {}
    for f in sorted(idx["pj_active"]):
        for sec in idx["F"][f]["secs"]:
            if sec["header_ln"] is None or sec["template"]:
                continue
            t = idx["ptype"](f, sec)
            defined.setdefault(t, []).append({"name": sec["name"], "file": f, "ln": sec["header_ln"]})
    res = []
    for t, cmd, rx in LOADED_CMDS:
        want = defined.get(t, [])
        r = run_cli(cmd)
        out = (r.stdout or "") + (r.stderr or "")
        names = set()
        for line in out.splitlines():
            m = re.match(rx, line)
            if m:
                names.add(m.group(1))
        found = re.search(r"Objects found:\s*(\d+)", out)
        none = re.search(r"No objects found", out, re.I)
        recognised = r.returncode == 0 and (bool(none) and not names or (found and int(found.group(1)) == len(names)) or (names and not found))
        res.append({
            "type": t, "command": cmd, "defined": len(want), "loaded": len(names), "recognised": bool(recognised),
            "missing": [w for w in want if w["name"] not in names],
            "extra": sorted(names - {w["name"] for w in want}),
            "error": "" if r.returncode == 0 else out.strip()[:300],
        })
    return {"types": res, "at": datetime.datetime.now().strftime("%H:%M:%S")}


# ---------------------------------------------------------------------------
# Global search over all configuration files
# ---------------------------------------------------------------------------

SEARCH_MAX_HITS = 3000
SECRET_LINE_RE = re.compile(r"^([\s;-]*)([^=;\s][^=;]*?)(\s*=>?\s*)(\S(?:.*\S)?)(\s*)$")


def _mask_secret(code):
    """Hide the value of password-like options (also in commented-out lines) so search
    never shows or matches it."""
    m = SECRET_LINE_RE.match(code)
    if m and SECRET_KEY_RE.search(m.group(2)):
        return m.group(1) + m.group(2) + m.group(3) + "••••••" + m.group(5), True
    return code, False


def global_search(q, comments=False, case=False, regex=False):
    q = q or ""
    if not q.strip():
        raise ApiError(400, "Type something to search for")
    if len(q) > 200:
        raise ApiError(400, "Search text too long")
    flags = 0 if case else re.IGNORECASE
    try:
        rx = re.compile(q if regex else re.escape(q), flags)
    except re.error as e:
        raise ApiError(400, "Invalid regular expression: %s" % e)
    idx = build_index()
    files, total, truncated = [], 0, False
    for fobj in list_files():
        name = fobj["name"]
        try:
            lines = read_text(conf_path(name)).splitlines()
        except (OSError, ApiError):
            continue
        hits, depth = [], 0
        for ln, raw in enumerate(lines):
            code, line_comment, depth_after, touched = scan_line(raw, depth)
            in_block = depth > 0 and depth_after > 0 and not code.strip()
            depth = depth_after
            code, secret = _mask_secret(code)
            comment_part = line_comment or ""
            whole_comment = in_block or (not code.strip() and (line_comment or touched))
            # where may the text be found?
            if whole_comment:
                raw, _ = _mask_secret(raw)
            m_code = None if whole_comment else rx.search(code)
            m_com = None
            if comments:
                if whole_comment:
                    m_com = rx.search(raw)
                elif not m_code and comment_part:
                    m_com = rx.search(comment_part)
            if not (m_code or m_com):
                continue
            shown = raw if whole_comment else (code + comment_part)
            spans = [(m.start(), m.end()) for m in rx.finditer(shown)][:20] if shown else []
            hits.append({"ln": ln, "text": shown[:400], "spans": [x for x in spans if x[1] <= 400],
                         "comment": bool(m_com and not m_code), "whole_comment": bool(whole_comment)})
            total += 1
            if total >= SEARCH_MAX_HITS:
                truncated = True
                break
        if hits:
            st = file_status(idx, name)
            files.append({"name": name, "hits": hits, "loaded": (st["loaded"] if st else None)})
        if truncated:
            break
    return {"q": q, "comments": comments, "case": case, "regex": regex, "files": files,
            "total": total, "truncated": truncated, "searched": len(list_files())}


# ---------------------------------------------------------------------------
# Calls page: originate test calls through the running Asterisk
# ---------------------------------------------------------------------------

SOUNDS_DIR = "/var/lib/asterisk/sounds"
CALL_LOG = []
CALL_LOG_MAX = 40
NUM_RE = re.compile(r"^[0-9+#*]{1,40}$")
EXT_RE = re.compile(r"^[A-Za-z0-9_.+-]{1,40}$")
SOUND_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,99}$")
CHAN_RE = re.compile(r"^[A-Za-z0-9_./@*#+:;=-]{1,160}$")


def _eff(idx, f, sec, key, depth=0):
    """Effective value of an option: the section's own line, else inherited from its templates."""
    for e in sec["entries"]:
        if e["key"].lower() == key:
            return e["value"].strip()
    if depth > 5:
        return ""
    for p in sec["inherits"]:
        for c in idx["tpls"].get(p, []):
            tsec = next((x for x in idx["F"][c["file"]]["secs"] if x["header_ln"] == c["ln"]), None)
            if tsec:
                v = _eff(idx, c["file"], tsec, key, depth + 1)
                if v:
                    return v
    return ""


def _pattern_re(pat):
    """Asterisk extension pattern (without the leading _) -> Python regex."""
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c in "Xx":
            out.append("[0-9]")
        elif c in "Zz":
            out.append("[1-9]")
        elif c in "Nn":
            out.append("[2-9]")
        elif c == "[":
            j = pat.find("]", i)
            if j < 0:
                return None
            out.append("[" + re.sub(r"[\\\]^]", lambda m: "\\" + m.group(0), pat[i + 1:j]) + "]")
            i = j
        elif c == ".":
            out.append(".+")
        elif c == "!":
            out.append(".*")
        elif c == "-":
            pass
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("^" + "".join(out) + "$")


def _sounds():
    names = set()
    root = SOUNDS_DIR
    if not os.path.isdir(root):
        return []
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if depth >= 3:
            dirnames[:] = []
        for f in filenames:
            base, ext = os.path.splitext(f)
            if ext.lower() not in (".gsm", ".wav", ".ulaw", ".alaw", ".sln", ".sln16", ".g722", ".g729", ".mp3", ".wav16"):
                continue
            parts = ([] if rel == "." else rel.split(os.sep)) + [base]
            if len(parts) > 1 and re.match(r"^[a-z]{2}(_[A-Z]{2})?$", parts[0]):
                parts = parts[1:]
            names.add("/".join(parts))
            if len(names) > 3000:
                break
    return sorted(names)


def _trunk_names(idx):
    """Endpoint names of the trunks (not phones) in the loaded PJSIP files."""
    names = set()
    for f in idx["pj_active"]:
        secs = idx["F"][f]["secs"]
        for g in pj_groups(idx, f, secs):
            if g["kind"] == "trunk":
                ep = next((x for x in secs if x["header_ln"] == g["endpoint"]), None)
                if ep and ep["name"]:
                    names.add(ep["name"])
    return names


_PATTERN_CHARS = set("XZN.![")


def _literal_prefix(pattern):
    """'_9X.' -> '9', '_00X.' -> '00', '_#95#0X.' -> '#95#'; '' when the pattern starts with a wildcard."""
    out = ""
    for ch in pattern[1:]:
        if ch.upper() in _PATTERN_CHARS or ch == "-":
            break
        out += ch
    if "#" in out[1:]:  # '_#95#0X.' -> '#95#' (the 0 belongs to the number)
        out = out[:out.rindex("#") + 1]
    return out


def _dial_prefixes(idx):
    """Outbound trunk prefixes in the loaded dialplan.

    Any pattern extension (_9X., _00X., _#95#0X. ...) whose steps name a trunk endpoint
    -- literally (Dial(PJSIP/${EXTEN}@my-trunk)), through a [globals] variable
    (${TRUNK}) or as a Gosub argument -- counts as a prefix for that trunk. The prefix is
    the literal part of the pattern in front of the first wildcard."""
    trunks = _trunk_names(idx)
    prefixes, seen = [], set()
    has_cli_as = False
    for n in sorted(idx["dp_active"]):
        for sec in idx["F"][n]["secs"]:
            if sec["name"] and sec["name"].lower() == "cli-as":
                has_cli_as = True
            for bi, b in enumerate(sec.get("blocks", [])):
                pat = b["name"] or ""
                if not pat.startswith("_"):
                    continue
                prefix = _literal_prefix(pat)
                if not prefix or prefix in seen:
                    continue
                trunk = None
                for e in sec["entries"]:
                    d = e.get("dp")
                    if not d or d["block"] != bi:
                        continue
                    if re.match(r"^\s*(noop|verbose|log)\s*\(", d["app"], re.I):
                        continue  # a trunk name in a log message routes nothing
                    for mm in VAR_RE.finditer(d["app"]):
                        gv = idx["gvars"].get(mm.group(1))
                        if gv and gv["value"] in trunks:
                            trunk = gv["value"]
                            break
                    if not trunk:
                        for tok in re.split(r"[^A-Za-z0-9_.+-]+", d["app"]):
                            if tok in trunks:
                                trunk = tok
                                break
                    if trunk:
                        break
                if not trunk:
                    continue
                seen.add(prefix)
                rest = pat[1 + len(prefix):]
                hint = ("national number starting with 0" if rest.startswith("0")
                        else "a number matching %s after the prefix" % rest)
                prefixes.append({"prefix": prefix, "rest": rest, "pattern": pat, "trunk": trunk,
                                 "context": sec["name"], "hint": hint})
    prefixes.sort(key=lambda x: x["prefix"])
    return prefixes, has_cli_as


def calls_info():
    idx = build_index()
    phones, trunks = [], []
    for (t, name), cands in idx["objs"].items():
        if t != "endpoint":
            continue
        act = [c for c in cands if c["active"]]
        if not act:
            continue
        c = act[0]
        sec = next(x for x in idx["F"][c["file"]]["secs"] if x["header_ln"] == c["ln"])
        kind = next((g["kind"] for g in pj_groups(idx, c["file"], idx["F"][c["file"]]["secs"])
                     if g["endpoint"] == c["ln"]), "phone")
        item = {"name": name, "callerid": _eff(idx, c["file"], sec, "callerid"),
                "context": _eff(idx, c["file"], sec, "context"), "file": c["file"]}
        (trunks if kind == "trunk" else phones).append(item)
    key = lambda x: [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", x["name"])]
    phones.sort(key=key)
    trunks.sort(key=key)
    prefixes, has_cli_as = _dial_prefixes(idx)
    mod = None
    if find_asterisk():
        try:
            r = run_cli("module show like originate")
            mod = "res_clioriginate.so" in r.stdout
        except Exception:
            mod = None
    return {"phones": phones, "trunks": trunks, "prefixes": prefixes, "cli_as": has_cli_as,
            "sounds": _sounds(), "asterisk": bool(find_asterisk()), "originate_module": mod,
            "readonly": READONLY, "log": CALL_LOG[-CALL_LOG_MAX:]}


def _channels():
    r = run_cli("core show channels concise")
    out = []
    for line in r.stdout.splitlines():
        f = line.split("!")
        if len(f) < 12:
            continue
        out.append({"channel": f[0], "context": f[1], "exten": f[2], "prio": f[3], "state": f[4],
                    "app": f[5], "data": f[6], "callerid": f[7], "duration": f[11],
                    "bridge": f[12] if len(f) > 12 else ""})
    return out


def calls_channels():
    if not find_asterisk():
        raise ApiError(500, "'asterisk' program not found")
    return {"channels": _channels(), "at": datetime.datetime.now().strftime("%H:%M:%S")}


def build_originate(req):
    info = calls_info()
    phones = {p["name"]: p for p in info["phones"]}
    mode = req.get("mode")
    number = (req.get("number") or "").replace(" ", "").replace("-", "").replace("/", "")
    prefix = req.get("prefix") or ""
    if not NUM_RE.match(number):
        raise ApiError(400, "Enter the number to call (digits, + # * only)")
    if prefix:
        pf = next((x for x in info["prefixes"] if x["prefix"] == prefix), None)
        if not pf:
            raise ApiError(400, "Unknown trunk prefix")
        dial = prefix + number
        rx = _pattern_re(pf["pattern"][1:])
        if rx and not rx.match(dial):
            raise ApiError(400, "%s does not match the dialplan pattern %s (%s)" % (dial, pf["pattern"], pf["hint"]))
    else:
        dial = number
    if mode == "ring":
        ext = req.get("phone") or ""
        if ext not in phones:
            raise ApiError(400, "Choose the phone that should ring first")
        ctx = phones[ext]["context"] or "default"
        if not EXT_RE.match(ctx):
            raise ApiError(400, "The phone's context cannot be used")
        cmd = "channel originate PJSIP/%s extension %s@%s" % (ext, dial, ctx)
        what = "Ring %s, then dial %s in [%s]" % (ext, dial, ctx)
    elif mode == "auto":
        sendas = req.get("sendas") or ""
        if sendas not in phones:
            raise ApiError(400, "Choose which extension's caller ID the call should use")
        if not prefix:
            raise ApiError(400, "Choose a trunk for an automatic test call")
        app = req.get("app")
        if app == "playback":
            snd = (req.get("sound") or "").strip()
            if not SOUND_RE.match(snd) or ".." in snd:
                raise ApiError(400, "Enter a sound file name, e.g. demo-congrats (no extension)")
            tail = "application Playback %s" % snd
        elif app == "echo":
            tail = "application Echo"
        else:
            raise ApiError(400, "Choose what the called party hears")
        if info["cli_as"]:
            cmd = "channel originate Local/%s*%s@cli-as %s" % (sendas, dial, tail)
        else:
            ctx = phones[sendas]["context"] or "default"
            cmd = "channel originate Local/%s@%s %s" % (dial, ctx, tail)
        what = "Automatic call to %s as %s (%s)" % (dial, sendas, tail.replace("application ", ""))
    else:
        raise ApiError(400, "Unknown call type")
    return cmd, what, info


def calls_preview(req):
    cmd, what, info = build_originate(req)
    return {"command": cmd, "what": what}


def calls_originate(req):
    if READONLY:
        raise ApiError(403, "Started with --readonly")
    cmd, what, info = build_originate(req)
    if info["originate_module"] is False:
        raise ApiError(400, "res_clioriginate.so is not loaded in Asterisk, so calls cannot be started from the CLI")
    r = run_cli(cmd)
    out = (r.stdout + r.stderr).strip()
    entry = {"at": datetime.datetime.now().strftime("%H:%M:%S"), "what": what, "command": cmd,
             "rc": r.returncode, "output": out[:500]}
    CALL_LOG.append(entry)
    del CALL_LOG[:-CALL_LOG_MAX]
    return entry


def calls_hangup(req):
    if READONLY:
        raise ApiError(403, "Started with --readonly")
    ch = req.get("channel") or ""
    if not CHAN_RE.match(ch) or ch not in {c["channel"] for c in _channels()}:
        raise ApiError(400, "That call is no longer active")
    r = run_cli("channel request hangup %s" % ch)
    return {"channel": ch, "output": (r.stdout + r.stderr).strip()}


# ---------------------------------------------------------------------------
# Network page: topology derived only from the loaded configuration files
# ---------------------------------------------------------------------------

def _eff_all(idx, f, sec, key, depth=0):
    """All values of a repeatable option (allow, match, local_net ...), own lines first, else from templates."""
    own = [e["value"].strip() for e in sec["entries"] if e["key"].lower() == key]
    if own or depth > 5:
        return own
    for p in sec["inherits"]:
        for c in idx["tpls"].get(p, []):
            tsec = next((x for x in idx["F"][c["file"]]["secs"] if x["header_ln"] == c["ln"]), None)
            if tsec:
                v = _eff_all(idx, c["file"], tsec, key, depth + 1)
                if v:
                    return v
    return []


def _sip_uri(v):
    """'sip:192.0.2.10:5060;transport=tcp;lr' -> dict(host, port, transport, raw)."""
    v = (v or "").strip()
    if not v:
        return None
    m = re.match(r"^(?:sips?:)?(?:[^@;]*@)?(\[[^\]]+\]|[^:;>\s]+)(?::(\d+))?(.*)$", v)
    if not m:
        return {"raw": v, "host": v, "port": None, "transport": None}
    tp = re.search(r";transport=(\w+)", m.group(3) or "", re.I)
    return {"raw": v, "host": m.group(1), "port": int(m.group(2)) if m.group(2) else None,
            "transport": tp.group(1).lower() if tp else None}


def _codecs(vals):
    out = []
    for v in vals:
        for c in v.replace("|", ",").split(","):
            c = c.strip()
            if c and c not in out:
                out.append(c)
    return out


def _acl_verdict(rules, host):
    """Asterisk ACL: rules apply in order, the last matching rule wins; no match = allowed."""
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None
    res = True
    for r in rules:
        try:
            net = ipaddress.ip_network(r["net"].replace("/0.0.0.0", "/0"), strict=False)
        except ValueError:
            continue
        if ip.version == net.version and ip in net:
            res = r["action"] == "permit"
    return res


def topology():
    idx = build_index()
    F = idx["F"]

    def sec_at(f, ln):
        return next(x for x in F[f]["secs"] if x["header_ln"] == ln)

    # named ACLs (acl.conf)
    acls = {}
    for n in F:
        if n.split("/")[-1] != "acl.conf":
            continue
        for sec in F[n]["secs"]:
            if sec["header_ln"] is None:
                continue
            rules = []
            for e in sec["entries"]:
                k = e["key"].lower()
                if k in ("permit", "deny"):
                    rules.append({"action": k, "net": e["value"].strip(), "comment": e["comment"]})
            acls[sec["name"]] = {"name": sec["name"], "rules": rules, "file": n, "ln": sec["header_ln"]}

    transports, phones, trunks, global_acls = [], [], [], []
    user_agent = ""
    for f in sorted(idx["pj_active"]):
        for sec in F[f]["secs"]:
            if sec["header_ln"] is None or sec["template"]:
                continue
            t = sec.get("ptype") or idx["ptype"](f, sec)
            if t == "transport":
                g = lambda k: _eff_all(idx, f, sec, k)
                bind = (g("bind") or ["0.0.0.0:5060"])[0]
                mb = re.match(r"^(\[[^\]]+\]|[^:]+)(?::(\d+))?$", bind)
                proto = (g("protocol") or ["udp"])[0].lower()
                transports.append({"name": sec["name"], "protocol": proto, "bind": bind,
                                   "ip": mb.group(1) if mb else bind,
                                   "port": int(mb.group(2)) if mb and mb.group(2) else (5061 if proto == "tls" else 5060),
                                   "ext_sig": (g("external_signaling_address") or [""])[0],
                                   "ext_media": (g("external_media_address") or [""])[0],
                                   "local_net": g("local_net"), "file": f, "ln": sec["header_ln"], "used_by": []})
            elif t == "global":
                user_agent = (_eff_all(idx, f, sec, "user_agent") or [user_agent])[0]
            elif t == "acl":
                global_acls += [x.strip() for v in _eff_all(idx, f, sec, "acl") for x in v.split(",") if x.strip()]
    tmap = {x["name"]: x for x in transports}

    def ep_common(f, sec):
        e1 = lambda k: (_eff_all(idx, f, sec, k) or [""])[0]
        return {"name": sec["name"], "transport": e1("transport"), "context": e1("context"),
                "codecs": [c for c in _codecs(_eff_all(idx, f, sec, "allow")) if c != "all"],
                "encryption": e1("media_encryption"), "acl": [x.strip() for v in _eff_all(idx, f, sec, "acl") for x in v.split(",") if x.strip()],
                "media_address": e1("media_address"), "direct_media": e1("direct_media"),
                "file": f, "ln": sec["header_ln"]}

    prefixes, _ = _dial_prefixes(idx)
    for f in sorted(idx["pj_active"]):
        for g in pj_groups(idx, f, F[f]["secs"]):
            ep = sec_at(f, g["endpoint"])
            d = ep_common(f, ep)
            mem = {}
            for m in g["members"]:
                mem.setdefault(m["type"], []).append(sec_at(f, m["hln"]))
            if g["kind"] == "phone":
                aor = (mem.get("aor") or [None])[0]
                d.update({"callerid": g["callerid"] or (_eff_all(idx, f, ep, "callerid") or [""])[0],
                          "max_contacts": (_eff_all(idx, f, aor, "max_contacts") or [""])[0] if aor else "",
                          "has_auth": bool(mem.get("auth"))})
                phones.append(d)
            else:
                aor = (mem.get("aor") or [None])[0]
                reg = (mem.get("registration") or [None])[0]
                idn = mem.get("identify") or []
                auth = (mem.get("auth") or [None])[0]
                one = lambda s_, k: (_eff_all(idx, f, s_, k) or [""])[0] if s_ else ""
                contacts = [_sip_uri(v) for v in (_eff_all(idx, f, aor, "contact") if aor else [])]
                d.update({
                    "mode": "registration" if reg is not None and one(reg, "server_uri") else "static",
                    "reg_incomplete": bool(reg is not None and not one(reg, "server_uri")),
                    "contacts": [c for c in contacts if c],
                    "outbound_proxy": _sip_uri(one(ep, "outbound_proxy") or one(reg, "outbound_proxy")),
                    "server_uri": _sip_uri(one(reg, "server_uri")),
                    "client_uri": one(reg, "client_uri"), "contact_user": one(reg, "contact_user"),
                    "reg_transport": one(reg, "transport"), "expiration": one(reg, "expiration"),
                    "username": one(auth, "username"), "realm": one(auth, "realm"),
                    "from_domain": one(ep, "from_domain"), "from_user": one(ep, "from_user"),
                    "match": [x.strip() for s_ in idn for v in _eff_all(idx, f, s_, "match") for x in v.split(",") if x.strip()],
                    "match_header": [v for s_ in idn for v in _eff_all(idx, f, s_, "match_header")],
                    "identify_by": one(ep, "identify_by"),
                    "qualify": one(aor, "qualify_frequency"),
                    "prefixes": [{"prefix": x["prefix"], "pattern": x["pattern"]} for x in prefixes if x["trunk"] == g["name"]],
                    "parts": sorted({m["type"] for m in g["members"]}),
                })
                trunks.append(d)
    for x in phones + trunks:
        tr = tmap.get(x["transport"])
        if tr:
            tr["used_by"].append(x["name"])
        if x in trunks and x.get("reg_transport") and x["reg_transport"] != x["transport"] and tmap.get(x["reg_transport"]):
            tmap[x["reg_transport"]]["used_by"].append(x["name"] + " (registration)")
    # ACL verdict for each trunk address that is an IP literal
    for t in trunks:
        names = t["acl"] + global_acls
        rules = [r for n in names for r in acls.get(n, {}).get("rules", [])]
        hosts = []
        for c in t["contacts"]:
            hosts.append(c["host"])
        for m in t["match"]:
            hosts.append(m.split("/")[0])
        checks = []
        for h in dict.fromkeys(hosts):
            v = _acl_verdict(rules, h) if rules else None
            checks.append({"host": h, "allowed": v})
        t["acl_checks"] = checks
    hosts = []
    for tr in transports:
        for v in (tr["ext_sig"], tr["ext_media"]):
            if v and v not in hosts:
                hosts.append(v)
        if tr["ip"] not in ("0.0.0.0", "::", "[::]") and tr["ip"] not in hosts:
            hosts.append(tr["ip"])
    for t in trunks:
        if t["media_address"] and t["media_address"] not in hosts:
            hosts.append(t["media_address"])
    lnets = []
    for tr in transports:
        for v in tr["local_net"]:
            if v not in lnets:
                lnets.append(v)
    key = lambda x: [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", x["name"])]
    return {"host": {"addresses": hosts, "local_nets": lnets, "user_agent": user_agent},
            "transports": transports, "phones": sorted(phones, key=key), "trunks": sorted(trunks, key=key),
            "acls": list(acls.values()), "global_acls": global_acls,
            "sources": sorted(idx["pj_active"]) + sorted(idx["dp_active"]) + sorted(a["file"] for a in acls.values() if a["file"] not in idx["pj_active"])[:1],
            "inactive": [x for x in sorted(idx["F"]) if file_status(idx, x) and not file_status(idx, x)["loaded"]],
            "at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}

# ---------------------------------------------------------------------------
# Edit operations
# ---------------------------------------------------------------------------

def _name_rx(old):
    o = re.escape(old)
    return re.compile(r"(?<![0-9])%s(?![0-9])" % o if old.isdigit() else r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % o)


def _heading_above(lines, hln, old):
    """Comment line just above a section header (at most one blank line between) that mentions the
    old name, e.g. ';Extensions 30 ====='. Returns its index or None."""
    i = hln - 1
    if i >= 0 and not lines[i].strip():
        i -= 1
    if i >= 0 and lines[i].strip().startswith(";") and _name_rx(old).search(lines[i]):
        return i
    return None


def clone_preview(req):
    """Text for a copy of a phone (endpoint + auth + aor) under a new name. Nothing is written."""
    name = req.get("name")
    p = conf_path(name)
    new = (req.get("new_name") or "").strip()
    if not re.match(r"^[A-Za-z0-9_.+-]{1,40}$", new):
        raise ApiError(400, "Enter a valid new extension name (letters, digits, _ . + -)")
    text = read_text(p)
    lines = text.splitlines(keepends=True)
    idx = build_index()
    secs = idx["F"][name]["secs"] if name in idx["F"] else parse(lines)
    g = next((g for g in pj_groups(idx, name, secs) if g["endpoint"] == int(req["endpoint"])), None)
    if g is None or g["kind"] != "phone":
        raise ApiError(400, "Only phones (endpoint + auth + AOR) can be cloned")
    old, rx = g["name"], _name_rx(g["name"])
    for m in g["members"]:
        nm = rx.sub(new, m["name"])
        if idx["objs"].get((m["type"], nm)):
            c = idx["objs"][(m["type"], nm)][0]
            raise ApiError(400, "A %s named %s already exists (%s line %d)" % (m["type"], nm, c["file"], c["ln"] + 1))
    cid = (req.get("callerid") or "").strip()
    if not cid:
        cid = rx.sub(new, g["callerid"])
        mm = re.search(r"<\+?(\d+)>", cid)
        if mm and old.isdigit() and new.isdigit() and mm.group(1).endswith(old):
            num = mm.group(1)[:-len(old)] + new
            cid = cid[:mm.start(1)] + num + cid[mm.end(1):]
    pw = req.get("password") or "CHANGE_ME"
    out = []
    h = _heading_above(lines, g["members"][0]["hln"], old)
    if h is not None:
        out.append(rx.sub(new, lines[h].rstrip("\r\n")))
        out += [""] * (g["members"][0]["hln"] - h - 1)
    secmap = {x["header_ln"]: x for x in secs}
    for i, m in enumerate(g["members"]):
        if m["shared"]:
            continue
        sec = secmap[m["hln"]]
        if i and out and out[-1].strip():
            out.append("")
        ents = {e["ln"]: e for e in sec["entries"]}
        for ln in range(sec["header_ln"], sec["last_own_ln"] + 1):
            raw = lines[ln].rstrip("\r\n")
            e = ents.get(ln)
            if e and e["secret"]:
                out.append(format_entry(e["key"], e["op"], pw, lines[ln]).rstrip("\r\n"))
            elif e and e["key"].lower() == "callerid":
                out.append(format_entry(e["key"], e["op"], cid, lines[ln]).rstrip("\r\n"))
            else:
                out.append(rx.sub(new, raw))
    return {"text": "\n".join(out), "callerid": cid,
            "after": max(m["last"] for m in g["members"])}


def apply_edit(req):
    name = req.get("name")
    p = conf_path(name)
    with LOCK:
        text = read_text(p)
        if req.get("sha") != digest(text):
            raise ApiError(409, "The file changed on disk since it was loaded")
        lines = text.splitlines(keepends=True)
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += newline_of(lines)
        nl = newline_of(lines)
        secs = parse(lines)
        entries = {e["ln"]: e for s in secs for e in s["entries"]}
        a = req.get("action")

        def section_at(hln):
            s = next((s for s in secs if s["header_ln"] is not None and s["header_ln"] == hln), None)
            if s is None:
                raise ApiError(400, "Section not found (file may have changed)")
            return s

        def block_at(sec, first):
            if not is_dialplan(name):
                raise ApiError(400, "Extension blocks exist only in dialplan files")
            add_blocks([sec], lines)
            b = next((b for b in sec["blocks"] if b["first"] == first), None)
            if b is None:
                raise ApiError(400, "Extension not found (file may have changed)")
            if b["locked"]:
                raise ApiError(400, "This extension touches a ;-- --; block comment; edit it in Raw text")
            return b

        def fix_nl(line):
            return line[:-1] + nl if nl == "\r\n" and not line.endswith("\r\n") else line

        if a == "update_entry":
            ln = int(req["ln"])
            if ln not in entries:
                raise ApiError(400, "Line %d is not an entry" % (ln + 1))
            if entries[ln]["locked"]:
                raise ApiError(400, "Line %d is part of a block comment; edit it in Raw text" % (ln + 1))
            lines[ln] = fix_nl(format_entry(v_key(req["key"]), v_op(req["op"]),
                                            v_value(req["value"]), lines[ln]))
        elif a == "delete_entry":
            ln = int(req["ln"])
            if ln not in entries:
                raise ApiError(400, "Line %d is not an entry" % (ln + 1))
            if entries[ln]["locked"]:
                raise ApiError(400, "Line %d is part of a block comment; edit it in Raw text" % (ln + 1))
            del lines[ln]
        elif a == "add_entry":
            s = section_at(int(req["header_ln"]))
            after = req.get("after_ln")
            if after is not None:
                after = int(after)
                if not (s["header_ln"] <= after < s["end"]):
                    raise ApiError(400, "Insert position outside section")
                pos = after + 1
            else:
                pos = s["last_own_ln"] + 1
            style = None
            plain = [e for e in s["entries"] if not e["locked"]]
            if after is not None and after in entries and not entries[after]["locked"]:
                style = lines[after]
            elif plain:
                style = lines[plain[-1]["ln"]]
            new = format_entry(v_key(req["key"]), v_op(req["op"]), v_value(req["value"]), style)
            # don't copy the style line's comment onto a new line
            content, comment = split_comment(new.rstrip("\r\n"))
            new = content.rstrip() + "\n"
            lines.insert(pos, fix_nl(new))
        elif a == "add_section":
            sname, opts = v_secname(req["section"]), v_opts(req.get("opts", ""))
            style = next((lines[e["ln"]] for sc in reversed(secs) for e in reversed(sc["entries"])
                          if not e["locked"]), None)
            block = [""] if lines and lines[-1].strip() else []
            block.append("[%s]%s" % (sname, "(%s)" % opts if opts else ""))
            for raw in (req.get("body") or "").splitlines():
                if not raw.strip():
                    continue
                if raw.strip().startswith(";"):
                    block.append(raw.strip())
                    continue
                content, _ = split_comment(raw)
                m = ENTRY_RE.match(content)
                if not m:
                    raise ApiError(400, "Cannot parse line: %s" % raw.strip())
                ln_ = format_entry(v_key(m.group(2)), m.group(4), v_value(unescape(m.group(6))), style)
                block.append(split_comment(ln_.rstrip("\r\n"))[0].rstrip())
            lines.extend(b + nl for b in block)
        elif a == "delete_section":
            s = section_at(int(req["header_ln"]))
            start, stop = s["header_ln"], s["last_own_ln"] + 1
            if stop < len(lines) and not lines[stop].strip():
                stop += 1
            keep = {d["ln"] for d in s["directives"]}  # never drop #include/#exec lines
            lines[start:stop] = [lines[i] for i in range(start, stop) if i in keep]
        elif a == "replace_block":
            sec = section_at(int(req["header_ln"]))
            b = block_at(sec, int(req["first"]))
            new = parse_block_text(req.get("text") or "", orphan_ok=b["name"] is None)
            lines[b["first"]:b["last"] + 1] = [r + nl for r in new]
        elif a == "delete_block":
            sec = section_at(int(req["header_ln"]))
            b = block_at(sec, int(req["first"]))
            del lines[b["first"]:b["last"] + 1]
            f = b["first"]
            if 0 < f < len(lines) and not lines[f].strip() and not lines[f - 1].strip():
                del lines[f]
        elif a == "add_block":
            if not is_dialplan(name):
                raise ApiError(400, "Extension blocks exist only in dialplan files")
            sec = section_at(int(req["header_ln"]))
            new = parse_block_text(req.get("text") or "")
            pos = sec["last_own_ln"] + 1
            pad = [nl] if sec["last_own_ln"] != sec["header_ln"] else []
            lines[pos:pos] = pad + [r + nl for r in new]
        elif a == "delete_group":
            idx = build_index()
            g = next((g for g in pj_groups(idx, name, secs) if g["endpoint"] == int(req["endpoint"])), None)
            if g is None:
                raise ApiError(400, "Phone/trunk not found (file may have changed)")
            secmap = {x["header_ln"]: x for x in secs}
            drop = set()
            for m in g["members"]:
                if m["shared"]:
                    continue
                sc = secmap[m["hln"]]
                if any(e["locked"] for e in sc["entries"]):
                    raise ApiError(400, "Section [%s] touches a block comment; use Raw text" % sc["name"])
                start, stop = sc["header_ln"], sc["last_own_ln"] + 1
                if stop < len(lines) and not lines[stop].strip():
                    stop += 1
                keep = {d["ln"] for d in sc["directives"]}
                drop |= {i for i in range(start, stop) if i not in keep}
            h = _heading_above(lines, g["members"][0]["hln"], g["name"])
            if h is not None:
                drop |= set(range(h, g["members"][0]["hln"]))
            lines = [l for i, l in enumerate(lines) if i not in drop]
        elif a == "add_text":
            after = int(req["after"])
            if not any(x["last_own_ln"] == after for x in secs if x["header_ln"] is not None):
                raise ApiError(400, "Invalid insert position")
            rows = (req.get("text") or "").replace("\r\n", "\n").split("\n")
            while rows and not rows[-1].strip():
                rows.pop()
            if any("CHANGE_ME" in r for r in rows):
                raise ApiError(400, "Enter a password for the new extension (it still says CHANGE_ME)")
            new_secs = parse([r + "\n" for r in rows])
            if new_secs[0]["entries"] or new_secs[0]["directives"] or new_secs[0]["other"]:
                raise ApiError(400, "The text must start with a [section] header")
            if any(x["directives"] for x in new_secs):
                raise ApiError(400, "#include / #exec lines are not allowed here")
            if any(x["other"] for x in new_secs):
                o = next(x["other"][0] for x in new_secs if x["other"])
                raise ApiError(400, "Cannot read this line: %s" % o["text"])
            if len(new_secs) < 2:
                raise ApiError(400, "Nothing to add")
            idx = build_index()
            tmap = {x["name"]: x["type"] for x in secs if x["template"]}
            for x in new_secs[1:]:
                t = x["type"] or next((tmap.get(q) for q in x["inherits"] if tmap.get(q)), "") or next(
                    (c["type"] for q in x["inherits"] for c in idx["tpls"].get(q, []) if c["type"]), "")
                if t and not x["template"] and idx["objs"].get((t, x["name"])):
                    c = idx["objs"][(t, x["name"])][0]
                    raise ApiError(400, "A %s named %s already exists (%s line %d)" % (t, x["name"], c["file"], c["ln"] + 1))
            lines[after + 1:after + 1] = [nl] + [r.rstrip() + nl for r in rows]
        elif a == "rename_section":
            s = section_at(int(req["header_ln"]))
            sname, opts = v_secname(req["section"]), v_opts(req.get("opts", ""))
            _, comment = split_comment(lines[s["header_ln"]].rstrip("\r\n"))
            hdr = "[%s]%s" % (sname, "(%s)" % opts if opts else "")
            lines[s["header_ln"]] = hdr + (" " + comment if comment else "") + nl
        else:
            raise ApiError(400, "Unknown action")

        write_text(name, p, "".join(lines))
    return file_view(name)


def save_raw(req):
    name = req.get("name")
    p = conf_path(name)
    text = req.get("text")
    if not isinstance(text, str):
        raise ApiError(400, "Missing text")
    with LOCK:
        if req.get("sha") != digest(read_text(p)):
            raise ApiError(409, "The file changed on disk since it was loaded")
        write_text(name, p, text)
    return file_view(name)


def list_backups(name):
    conf_path(name)
    if not os.path.isdir(BACKUP_DIR):
        return []
    out = []
    pre = backup_prefix(name)
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if f.startswith(pre) and BACKUP_ID_RE.match(f[len(pre):]):
            bid = f[len(pre):]
            out.append({"id": bid, "size": os.path.getsize(os.path.join(BACKUP_DIR, f)),
                        "time": datetime.datetime.strptime(bid, "%Y%m%d-%H%M%S-%f")
                        .isoformat(" ", "seconds")})
    return out


def restore_backup(req):
    name, bid = req.get("name"), req.get("id", "")
    p = conf_path(name)
    if not BACKUP_ID_RE.match(bid):
        raise ApiError(400, "Invalid backup id")
    b = os.path.join(BACKUP_DIR, backup_prefix(name) + bid)
    if not os.path.isfile(b):
        raise ApiError(404, "Backup not found")
    with LOCK:
        write_text(name, p, read_text(b))
    return file_view(name)


def find_asterisk():
    env = os.environ.get("ASTGUI_ASTERISK", "")
    if env:
        return env if os.access(env, os.X_OK) else None
    exe = shutil.which("asterisk")
    if exe:
        return exe
    for c in ("/usr/sbin/asterisk", "/usr/local/sbin/asterisk"):
        if os.access(c, os.X_OK):
            return c
    return None


def run_cli(cmd):
    exe = find_asterisk()
    if not exe:
        raise ApiError(500, "'asterisk' program not found")
    return subprocess.run([exe, "-rx", cmd], capture_output=True, text=True, timeout=20)


def run_show(req):
    """Run one read-only 'show' command. Allowed even with --readonly."""
    custom = (req.get("custom") or "").strip()
    if custom:
        cmd = " ".join(custom.split())
        if not CUSTOM_SHOW_RE.match(cmd):
            raise ApiError(400, "Only read-only '<area> show …' commands are allowed, "
                                "e.g. 'pjsip show endpoint 23'")
    else:
        c = next((c for c in SHOW_COMMANDS if c["id"] == req.get("id")), None)
        if not c:
            raise ApiError(400, "Unknown command")
        cmd = c["cmd"]
        if "{arg}" in cmd:
            arg = (req.get("arg") or "").strip()
            if not SHOW_ARG_RE.match(arg):
                raise ApiError(400, "Enter a valid name (letters, digits, _ . @ + # * / : -)")
            cmd = cmd.replace("{arg}", arg)
    t0 = time.time()
    r = run_cli(cmd)
    out = (r.stdout + r.stderr).rstrip()
    if len(out) > MAX_OUTPUT:
        out = out[:MAX_OUTPUT] + "\n… (output truncated)"
    return {"command": cmd, "rc": r.returncode, "output": out,
            "ms": int((time.time() - t0) * 1000), "at": datetime.datetime.now().strftime("%H:%M:%S")}


def config_names():
    """Names to suggest in the detail inputs, taken from the config files."""
    res = {"endpoint": set(), "registration": set(), "aor": set(), "context": set()}
    for f in list_files():
        name = f["name"]
        base = name.split("/")[-1]
        is_ext = base == "extensions.conf"
        is_sip = (base.startswith("pjsip") and base not in ("pjsip_notify.conf", "pjsip_wizard.conf")) \
            or name.startswith("customs/") or "custom" in base
        if not (is_ext or is_sip):
            continue
        try:
            secs = parse(read_text(conf_path(name)).splitlines(keepends=True))
        except (OSError, ApiError):
            continue
        if is_ext:
            for sc in secs:
                if sc["name"] and sc["name"].lower() not in ("general", "globals"):
                    res["context"].add(sc["name"])
            continue
        tpl = {sc["name"]: sc["type"] for sc in secs if sc["template"] and sc["name"]}
        for sc in secs:
            if not sc["name"] or sc["template"]:
                continue
            t = sc["type"] or next((tpl[p] for p in sc["inherits"] if tpl.get(p)), "")
            if t in res:
                res[t].add(sc["name"])
    key = lambda n: [int(x) if x.isdigit() else x.lower() for x in re.split(r"(\d+)", n)]
    return {k: sorted(v, key=key) for k, v in res.items()}


# ---------------------------------------------------------------------------
# Built-in Asterisk documentation (core-en_US.xml)
# ---------------------------------------------------------------------------

def _xt(el):
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _desc(el, limit=5000):
    if el is None:
        return ""
    out = []
    for ch in el:
        t = ch.tag
        if t in ("note", "warning"):
            body = " ".join(_xt(p) for p in ch) or _xt(ch)
            out.append(("Note: " if t == "note" else "Warning: ") + body)
        elif t in ("enumlist", "variablelist"):
            for en in ch:
                if en.tag not in ("enum", "variable"):
                    continue
                body = " ".join(_xt(p) for p in en if p.tag in ("para", "note"))
                out.append("• " + en.get("name", "") + (" — " + body if body else ""))
        elif t == "example":
            txt = textwrap.dedent((ch.text or "").strip("\n")).strip()
            if txt:
                out.append(txt)
        else:
            txt = _xt(ch)
            if txt:
                out.append(txt)
    text = "\n\n".join(out)
    return text[:limit] + (" …" if len(text) > limit else "")


def _params(el):
    syn = el.find("syntax") if el is not None else None
    if syn is None:
        return ""
    out = []
    for p in syn.findall("parameter")[:14]:
        body = " ".join(_xt(x) for x in p.findall("para"))
        req = " (required)" if p.get("required") in ("true", "yes") else ""
        out.append("• " + p.get("name", "") + req + (" — " + body if body else ""))
    return "\n".join(out)[:2500]


def load_docs():
    global _DOCS
    with _DOCS_LOCK:
        if _DOCS is not None:
            return _DOCS
        files = [DOCS_FILE] if DOCS_FILE else sorted(
            glob.glob(os.path.join(DOCS_DIR, "*.xml")), key=lambda f: (not f.endswith("core-en_US.xml"), f))
        cfg, apps, funcs, used, dvars = {}, {}, {}, [], set()
        for f in files:
            try:
                root = ET.parse(f).getroot()
            except (ET.ParseError, OSError):
                continue
            used.append(f)
            for ci in root.iter("configInfo"):
                for cf in ci.findall("configFile"):
                    fo = cfg.setdefault(cf.get("name", ""), {})
                    for ob in cf.findall("configObject"):
                        od = fo.setdefault(ob.get("name", ""), {})
                        for op in ob.findall("configOption"):
                            en = []
                            for el in op.iter("enumlist"):
                                for e in el.findall("enum"):
                                    if e.get("name") and e.get("name") not in en:
                                        en.append(e.get("name"))
                            od[op.get("name", "")] = {"s": _xt(op.find("synopsis")),
                                                      "d": _desc(op.find("description")),
                                                      "def": op.get("default"),
                                                      "re": op.get("regex") in ("true", "yes"),
                                                      "en": en}
            for a in root.iter("application"):
                apps.setdefault(a.get("name", "").lower(), {
                    "n": a.get("name", ""), "s": _xt(a.find("synopsis")),
                    "d": _desc(a.find("description"), 2500), "p": _params(a)})
            for v in root.iter("variable"):
                if v.get("name"):
                    dvars.add(v.get("name"))
            for fn in root.iter("function"):
                funcs.setdefault(fn.get("name", "").upper(), {
                    "n": fn.get("name", ""), "s": _xt(fn.find("synopsis")),
                    "d": _desc(fn.find("description"), 2500), "p": _params(fn)})
        _DOCS = {"cfg": cfg, "apps": apps, "funcs": funcs, "source": used, "vars": dvars}
        return _DOCS


def doc_conf_for(name):
    """Which documented config file applies to this file (e.g. customs/T5.conf -> pjsip.conf)."""
    cfg = load_docs()["cfg"]
    base = name.split("/")[-1]
    base = DOCS_ALIASES.get(base, base)
    if base in cfg:
        return base
    try:
        types = {sc["type"] for sc in parse(read_text(conf_path(name)).splitlines(keepends=True)) if sc["type"]}
    except (OSError, ApiError):
        types = set()
    best, score = None, 0
    for conf, objs in cfg.items():
        n = len(types & set(objs))
        if n > score:
            best, score = conf, n
    # Only trust the guess when most section types of the file belong to that
    # documented file (e.g. customs/*.conf -> pjsip.conf). An undocumented file
    # such as ooh323.conf (type=user/peer/friend) must not borrow ari.conf.
    return best if score * 2 > len(types) else None


def docs_for(name):
    d = load_docs()
    conf = doc_conf_for(name)
    res = {"available": bool(d["source"]), "source": d["source"], "conf": conf,
           "objects": d["cfg"].get(conf, {}) if conf else {}}
    if name.split("/")[-1].startswith("extensions"):
        res["apps"], res["funcs"] = d["apps"], d["funcs"]
    return res


def run_reload(req):
    if READONLY:
        raise ApiError(403, "Started with --readonly")
    cmd = RELOAD_COMMANDS.get(req.get("target"))
    if not cmd:
        raise ApiError(400, "Unknown reload target")
    r = run_cli(cmd)
    return {"command": cmd, "rc": r.returncode, "output": (r.stdout + r.stderr).strip()}


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "astconf-gui"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def send(self, code, obj=None, body=None, ctype="application/json"):
        if body is None:
            body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(h[6:]).decode("utf-8").partition(":")
                if hmac.compare_digest(pw.encode(), PASSWORD.encode()):
                    return True
            except Exception:
                pass
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="astconf-gui"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        return False

    def dispatch(self, fn):
        try:
            fn()
        except ApiError as e:
            self.send(e.code, {"error": str(e)})
        except (KeyError, ValueError, TypeError) as e:
            self.send(400, {"error": "Bad request: %s" % e})
        except subprocess.TimeoutExpired:
            self.send(504, {"error": "asterisk command timed out"})
        except Exception as e:  # pragma: no cover
            self.send(500, {"error": "%s: %s" % (type(e).__name__, e)})

    def do_GET(self):
        if not self.authorized():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}

        def go():
            if u.path == "/":
                return self.send(200, body=INDEX_HTML.encode("utf-8"), ctype="text/html")
            if u.path == "/api/info":
                return self.send(200, {"confdir": CONF_DIR, "backupdir": BACKUP_DIR,
                                       "readonly": READONLY, "reload": RELOAD_COMMANDS,
                                       "asterisk": bool(find_asterisk())})
            if u.path == "/api/docs":
                conf_path(q.get("name"))
                return self.send(200, docs_for(q.get("name")))
            if u.path == "/api/search":
                qs = parse_qs(u.query)
                g1 = lambda k: (qs.get(k) or [""])[0]
                return self.send(200, global_search(g1("q"), g1("comments") == "1", g1("case") == "1", g1("regex") == "1"))
            if u.path == "/api/loaded_check":
                return self.send(200, loaded_check())
            if u.path == "/api/topology":
                return self.send(200, topology())
            if u.path == "/api/calls":
                return self.send(200, calls_info())
            if u.path == "/api/calls/channels":
                return self.send(200, calls_channels())
            if u.path == "/api/problems":
                return self.send(200, problems())
            if u.path == "/api/commands":
                return self.send(200, {"commands": SHOW_COMMANDS, "names": config_names(),
                                       "asterisk": bool(find_asterisk())})
            if u.path == "/api/files":
                return self.send(200, list_files())
            if u.path == "/api/file":
                return self.send(200, file_view(q.get("name")))
            if u.path == "/api/raw":
                p = conf_path(q.get("name"))
                t = read_text(p)
                return self.send(200, {"name": q["name"], "sha": digest(t), "text": t})
            if u.path == "/api/backups":
                return self.send(200, list_backups(q.get("name")))
            self.send(404, {"error": "not found"})
        self.dispatch(go)

    def do_POST(self):
        if not self.authorized():
            return
        u = urlparse(self.path)

        def go():
            if not self.headers.get("Content-Type", "").startswith("application/json"):
                raise ApiError(415, "JSON required")
            n = int(self.headers.get("Content-Length", "0"))
            if n > 5 * 1024 * 1024:
                raise ApiError(413, "Request too large")
            req = json.loads(self.rfile.read(n) or b"{}")
            if READONLY and u.path not in ("/api/show", "/api/calls/preview"):
                raise ApiError(403, "Started with --readonly")
            if READONLY and u.path == "/api/clone_preview":
                raise ApiError(403, "Started with --readonly")
            routes = {"/api/calls/preview": calls_preview, "/api/calls/originate": calls_originate,
                      "/api/calls/hangup": calls_hangup, "/api/show": run_show, "/api/clone_preview": clone_preview, "/api/edit": apply_edit, "/api/raw": save_raw,
                      "/api/restore": restore_backup, "/api/reload": run_reload}
            fn = routes.get(u.path)
            if not fn:
                raise ApiError(404, "not found")
            self.send(200, fn(req))
        self.dispatch(go)


# ---------------------------------------------------------------------------
# Front end (single page, no external resources)
# ---------------------------------------------------------------------------

INDEX_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Asterisk Config</title>
<style>
:root{--bg:#f5f6f8;--panel:#fff;--text:#1c2230;--muted:#687083;--line:#e2e5ea;--accent:#0b66d6;
--accent-bg:#e8f1fd;--danger:#c62828;--ok:#2e7d32;--code:#f1f3f6;--warn:#8a5a00;--warn-bg:#fff4dc;
--ok-bg:#e2f3e5;--ok-fg:#1b6a2b;--bad-bg:#fde4e2;--bad-fg:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#121418;--panel:#1b1e24;--text:#e5e7eb;--muted:#9aa2b1;
--line:#2b2f37;--accent:#5aa2ff;--accent-bg:#1c2a40;--danger:#ef5350;--ok:#66bb6a;--code:#22262e;
--warn:#f0c060;--warn-bg:#33290f;
--ok-bg:#16301c;--ok-fg:#7fd492;--bad-bg:#3a1a1a;--bad-fg:#ff8a80}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
.mono,td.k,td.v,td.op,.secname,textarea,input.mono{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-size:13px}
#app{display:grid;grid-template-columns:230px 1fr;height:100vh}
aside{border-right:1px solid var(--line);background:var(--panel);overflow:auto;padding:12px 8px}
aside h1{font-size:15px;margin:2px 8px 10px}
aside .dir{color:var(--muted);font-size:12px;margin:0 8px 10px}
#filefilter{width:calc(100% - 16px);margin:0 8px 8px}
#gsearch{width:calc(100% - 16px);margin:0 8px 8px;border-color:var(--accent)}
.gsbar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.gsbar input[type=search]{flex:1;min-width:260px;font-size:14px;padding:7px 10px}
.gsbar label{display:flex;align-items:center;gap:5px;font-size:13px;color:var(--text);white-space:nowrap}
.gsfile{margin-bottom:12px}
.gsfile summary{cursor:pointer;font-weight:600;padding:6px 2px;display:flex;gap:8px;align-items:center}
.gsfile summary .cnt{font-weight:400;color:var(--muted);font-size:12.5px}
table.gs td{padding:3px 8px;vertical-align:top}
table.gs td.ln{color:var(--muted);text-align:right;white-space:nowrap;width:1%;font-size:12px}
table.gs tr{cursor:pointer}table.gs tr:hover td{background:var(--accent-bg)}
table.gs td.tx{white-space:pre-wrap;word-break:break-all}
table.gs tr.cm td.tx{color:var(--muted);font-style:italic}
mark.gs{background:var(--warn-bg);color:inherit;border-radius:3px;padding:0 1px;outline:1px solid var(--warn)}
.file{display:flex;justify-content:space-between;padding:5px 8px;border-radius:6px;cursor:pointer;gap:6px}
.file:hover{background:var(--code)} .file.active{background:var(--accent-bg);color:var(--accent);font-weight:600}
.file small{color:var(--muted);font-weight:400;flex:none}
.file span{overflow-wrap:anywhere;min-width:0}
main{overflow:auto;display:flex;flex-direction:column}
.bar{position:sticky;top:0;z-index:5;background:var(--bg);border-bottom:1px solid var(--line);padding:10px 16px;
display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.bar h2{margin:0 8px 0 0;font-size:16px}
.content{padding:16px;display:flex;flex-direction:column;gap:12px}
input,select,textarea,button{font:inherit;color:inherit}
input,select,textarea{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:5px 8px}
input:focus,select:focus,textarea:focus{outline:2px solid var(--accent);outline-offset:-1px}
button{background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:5px 10px;cursor:pointer}
button:hover{border-color:var(--accent)}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
button.danger{color:var(--danger)}
button.icon{padding:2px 7px;border-color:transparent;background:transparent;color:var(--muted)}
button.icon:hover{color:var(--accent);border-color:var(--line)}
button.icon.del:hover{color:var(--danger)}
button.link{border:0;background:none;color:var(--accent);padding:0 4px;font-size:12px}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.seg button{border:0;border-radius:0} .seg button.on{background:var(--accent-bg);color:var(--accent);font-weight:600}
.sec{background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
.sechead{display:flex;align-items:center;gap:8px;padding:8px 12px;border-bottom:1px solid var(--line);flex-wrap:wrap}
.sec.collapsed .sechead{border-bottom:0} .sec.collapsed table,.sec.collapsed .extra{display:none}
.secname{font-weight:700;cursor:pointer;user-select:none}
.secname::before{content:"▾ ";color:var(--muted)} .sec.collapsed .secname::before{content:"▸ "}
.badge{font-size:11px;padding:1px 7px;border-radius:999px;background:var(--code);color:var(--muted);white-space:nowrap}
.badge.type{background:var(--accent-bg);color:var(--accent)}
.badge.tpl{background:var(--warn-bg);color:var(--warn)}
.sechead .muted{color:var(--muted);font-size:12px}
.spacer{flex:1}
table{width:100%;border-collapse:collapse}
td{padding:4px 10px;border-top:1px solid var(--line);vertical-align:top}
tr:first-child td{border-top:0}
tr:hover td{background:var(--code)}
td.k{width:22%;color:var(--accent);white-space:nowrap}
td.op{width:2.5em;color:var(--muted)}
td.v{word-break:break-all}
td.c{color:var(--muted);font-size:12px;width:22%}
td.a{width:1%;white-space:nowrap;text-align:right}
td input{width:100%}
.extra{padding:6px 12px;border-top:1px solid var(--line);display:flex;gap:6px;flex-wrap:wrap}
.chip{font-size:12px;background:var(--code);border-radius:6px;padding:2px 8px}
.chip.link{cursor:pointer;color:var(--accent)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px}
.panel h3{margin:0 0 8px;font-size:14px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.raw{width:100%;min-height:65vh;tab-size:8;white-space:pre}
.note{color:var(--muted);font-size:12px}
.warnbox{background:var(--warn-bg);color:var(--warn);border-radius:8px;padding:8px 12px;font-size:13px}
pre.out{background:var(--code);padding:10px;border-radius:8px;white-space:pre-wrap;margin:6px 0 0;max-height:240px;overflow:auto}
#toast{position:fixed;right:16px;bottom:16px;padding:10px 14px;border-radius:8px;color:#fff;display:none;max-width:420px;z-index:20}
#toast.ok{background:var(--ok)} #toast.err{background:var(--danger)}
.empty{color:var(--muted);text-align:center;padding:40px}
.hidden{display:none!important}
.navbtn{display:flex;align-items:center;gap:8px;width:calc(100% - 16px);margin:0 8px 12px;padding:8px 10px;
border-radius:8px;font-weight:600;background:var(--code);border:1px solid var(--line);text-align:left}
.navbtn.active{background:var(--accent-bg);color:var(--accent);border-color:var(--accent)}
.navbtn .dot{width:8px;height:8px;border-radius:50%;background:var(--ok-fg)}
.cmdgroups{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:14px 16px}
.cmdgroup h4{margin:0 0 6px;font-size:11.5px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.cmd{display:block;width:100%;text-align:left;margin:0 0 5px;padding:6px 10px}
.cmd b{font-weight:600}.cmd small{display:block;color:var(--muted);font-size:11.5px;line-height:1.3}
.cmd.on{border-color:var(--accent);background:var(--accent-bg)}
.paramrow{display:flex;gap:5px;margin-bottom:2px}.paramrow input{flex:1;min-width:0}
.paramhelp{display:block;color:var(--muted);font-size:11.5px;margin:0 0 7px 2px}
.outhead{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.cmdline{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-weight:700;font-size:14px}
.tiles{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}
.tile{background:var(--code);border-radius:8px;padding:6px 14px;min-width:96px}
.tile b{display:block;font-size:20px;line-height:1.2}.tile small{color:var(--muted);font-size:11.5px}
.tile.ok b{color:var(--ok-fg)}.tile.bad b{color:var(--bad-fg)}.tile.warn b{color:var(--warn)}
.st{display:inline-block;font-size:11.5px;padding:0 8px;border-radius:999px;white-space:nowrap;font-weight:600;line-height:1.6}
.st-ok{background:var(--ok-bg);color:var(--ok-fg)}.st-bad{background:var(--bad-bg);color:var(--bad-fg)}
.st-warn{background:var(--warn-bg);color:var(--warn)}.st-idle{background:var(--code);color:var(--muted)}
.obj{border:1px solid var(--line);border-radius:8px;margin-bottom:8px;overflow:hidden;background:var(--panel)}
.objhead{display:flex;gap:10px;align-items:center;padding:7px 12px;background:var(--code);flex-wrap:wrap;cursor:default}
details.obj>summary{list-style:none;cursor:pointer}details.obj>summary::-webkit-details-marker{display:none}
details.obj>summary .name::before{content:"▸ ";color:var(--muted)}details.obj[open]>summary .name::before{content:"▾ "}
.objhead .name{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-weight:700}
.objhead .meta{color:var(--muted);font-size:12px}
table.out{width:100%;border-collapse:collapse}
table.out th{text-align:left;font-size:11.5px;color:var(--muted);font-weight:600;padding:5px 10px;border-bottom:1px solid var(--line);white-space:nowrap}
table.out td{padding:4px 10px;border-top:1px solid var(--line);font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-size:12.5px;word-break:break-all}
table.out tr:first-child td{border-top:0} table.out td.lbl{color:var(--muted);width:1%;white-space:nowrap;font-family:inherit;font-size:12px}
table.out td.key{color:var(--accent);width:30%;white-space:nowrap}
.subh{margin:14px 0 6px;font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
pre.cli{background:var(--code);padding:10px 12px;border-radius:8px;overflow:auto;margin:0;
font:12.5px/1.5 ui-monospace,"SF Mono",Menlo,Consolas,monospace;white-space:pre}
.obj pre.cli{border-radius:0;background:transparent}
.ext{color:var(--accent);font-weight:600}.src{color:var(--muted)}
.hint{color:var(--muted)}
.dk{text-decoration:underline dotted;text-decoration-color:var(--muted);text-underline-offset:3px;cursor:help}
.dk.app{color:var(--accent);font-weight:600}.dk.fn{color:var(--warn)}
#pop{position:fixed;z-index:40;display:none;max-width:480px;max-height:62vh;overflow:auto;background:var(--panel);
border:1px solid var(--line);border-radius:10px;padding:10px 14px;box-shadow:0 8px 28px rgba(0,0,0,.18);font-size:13px}
#pop .ph{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-weight:700;font-size:14px;margin-bottom:4px}
#pop .ps{font-weight:600;margin-bottom:6px}#pop .pdef{color:var(--muted);margin-bottom:6px}
#pop .pd{white-space:pre-wrap;line-height:1.45}#pop .pp{white-space:pre-wrap;margin-top:8px;color:var(--muted)}
.kh{font-size:12px;color:var(--muted);margin-top:3px;font-family:system-ui,sans-serif}
.kh.bad{color:var(--warn)}
tr.bhead td{background:var(--accent-bg);border-top:1px solid var(--line);padding:5px 10px;box-shadow:inset 3px 0 0 var(--accent)}
tr.bhead:first-child td{border-top:0}
tr.bhead .bwrap{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
tr.bhead .bname{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;font-weight:700;font-size:13.5px;cursor:pointer;user-select:none;color:var(--text)}
tr.bhead .bname::before{content:"▾ ";color:var(--muted)} tr.bhead.bcol .bname::before{content:"▸ "}
tr.bhead .bmeta{color:var(--muted);font-size:12px}
tr.step td:first-child{box-shadow:inset 3px 0 0 var(--accent);padding-left:18px}
tr.step:hover td{background:var(--code)}
tr.step.last td{border-bottom:1px solid var(--line)}
.pri{display:inline-block;min-width:24px;text-align:center;font-weight:700;font-size:12px;border-radius:999px;background:var(--code);color:var(--text);padding:0 6px;margin-right:6px}
.pri.unk{color:var(--muted)}
.plab{font-size:11.5px;color:var(--ok-fg);background:var(--ok-bg);border-radius:6px;padding:0 6px;margin-right:6px}
.dpk{font-size:11.5px;color:var(--muted)}
tr.beditor td{background:var(--panel);box-shadow:inset 3px 0 0 var(--warn);padding:10px}
tr.beditor textarea{width:100%;font:12.5px/1.5 ui-monospace,"SF Mono",Menlo,Consolas,monospace;white-space:pre;tab-size:8}
a.ref{color:inherit;text-decoration:underline;text-decoration-color:var(--accent);text-underline-offset:3px;cursor:pointer}
a.ref:hover{color:var(--accent)}
.ref.bad{text-decoration:underline wavy var(--bad-fg);text-underline-offset:3px;cursor:help}
a.badge.ref{text-decoration:none;color:var(--accent);background:var(--accent-bg);cursor:pointer}a.badge.ref:hover{border:1px solid var(--accent)}
.uses{font-size:11px;color:var(--muted);background:var(--code);border-radius:6px;padding:0 6px;margin-left:8px;cursor:pointer;white-space:nowrap}
.uses.none{cursor:help;font-style:italic}
.flash{animation:flash 1.8s ease-out}
@keyframes flash{0%,40%{box-shadow:0 0 0 3px var(--accent);background:var(--accent-bg)}100%{box-shadow:0 0 0 0 transparent}}
.extra .hint{font-size:12px;margin-right:2px}
.chip.ub{cursor:pointer;color:var(--accent)}
.chip.ub.off{cursor:help;color:var(--muted);font-style:italic}
.callgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px 12px;margin:10px 0}
.callgrid label{font-size:12px;color:var(--muted);display:flex;flex-direction:column;gap:3px}
.callgrid select,.callgrid input{font-size:13.5px;color:var(--text)}
.cmdprev{background:var(--code);border-radius:8px;padding:8px 10px;margin:4px 0 10px;font-size:12.5px;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}
.cmdprev code{font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace;word-break:break-all}
.cmdprev .err{color:var(--bad-fg)}
button.go{background:var(--bad-fg);border-color:var(--bad-fg);color:#fff;font-weight:600;padding:7px 16px}
button.go:disabled{opacity:.45;cursor:not-allowed}
.dangerbox{background:var(--bad-bg);color:var(--bad-fg);border-radius:8px;padding:9px 12px;font-size:13px}
table.calls td{font-size:12.5px}table.calls td.nw{white-space:nowrap;word-break:normal}table.calls td.a{text-align:right}
@media (max-width:900px){.callgrid{grid-template-columns:1fr}}
.incl{background:var(--panel);border:1px dashed var(--line);border-radius:10px;padding:8px 12px}
.incl .ihd{font-weight:600;font-size:13px;margin-bottom:4px;display:flex;gap:8px;align-items:center}
.incl .ihead{font-size:11.5px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em;margin:8px 0 2px}
.incl .irow{display:flex;gap:10px;align-items:center;padding:3px 0;border-top:1px solid var(--line);font-size:12.5px}
.incl .irow .ipath{flex:1;word-break:break-all;font-family:ui-monospace,"SF Mono",Menlo,Consolas,monospace}
.incl .irow.off .ipath{color:var(--muted)}
.incl .irow .chip{flex:none}
.incl details summary{cursor:pointer;color:var(--accent);font-size:12.5px;margin-top:6px}
.grp{border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:12px;padding:8px;display:flex;flex-direction:column;gap:8px;background:var(--code)}
.grp.trunk{border-left-color:var(--warn)}
.grphead{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:2px 4px}
.grphead .gname{font-weight:700;font-size:14.5px;cursor:pointer;user-select:none}
.grphead .gname::before{content:"▾ ";color:var(--muted)}.grp.gcol .gname::before{content:"▸ "}
.grp.gcol>.sec{display:none}
.grp .sec{border-radius:8px}
.gicon{font-size:15px}
.ingrp{font-size:11px;padding:1px 7px;border-radius:999px;background:var(--accent-bg);color:var(--accent);cursor:pointer}
.navbtn .cnt{margin-left:auto;font-size:11px;background:var(--bad-bg);color:var(--bad-fg);border-radius:999px;padding:0 7px}
.navbtn .cnt.zero{background:var(--ok-bg);color:var(--ok-fg)}
.navbtn{margin-bottom:6px}
.navbtn+.navbtn{margin-bottom:12px}
table.chk td{vertical-align:top}table.chk td.loc{white-space:nowrap;width:1%}
.clonegrid{display:grid;grid-template-columns:1fr 1.6fr 1fr;gap:8px;margin-bottom:6px}
.clonegrid label{font-size:12px;color:var(--muted);display:flex;flex-direction:column;gap:3px}
tr.beditor .bbar{display:flex;gap:8px;align-items:center;margin-top:6px;flex-wrap:wrap}
.loadedbox{margin-top:14px;padding-top:12px;border-top:1px solid var(--line)}
.netbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.netbar .chip{background:var(--accent-bg);color:var(--accent);border-radius:999px;padding:3px 10px;font-size:12px}
.netwrap{overflow:auto;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:6px}
.netwrap svg{display:block;width:100%;min-width:1100px;height:auto}
.netnotes{margin:10px 0 0;padding-left:20px;font-size:13px}.netnotes li{margin:3px 0}
.netnotes li.bad{color:var(--danger)}
.netnotes a{color:var(--accent);text-decoration:none}.netnotes li.bad a{color:var(--danger)}.netnotes a:hover{text-decoration:underline}
table.acl td,table.acl th{padding:3px 10px;font-size:13px;text-align:left}
@media (max-width:760px){#app{grid-template-columns:1fr;height:auto}aside{max-height:35vh}td.c{display:none}}
</style></head>
<body><div id="app">
<aside>
  <h1>Asterisk config</h1>
  <div class="dir mono" id="confdir"></div>
  <button class="navbtn" id="navstatus"><span class="dot"></span>Live status</button>
  <button class="navbtn" id="navcalls"><span>☏</span>Calls</button>
  <button class="navbtn" id="navnet"><span>⧉</span>Network</button>
  <button class="navbtn" id="navchecks"><span>⚑</span>Checks<span class="cnt hidden" id="chkcnt"></span></button>
  <form id="gsform" autocomplete="off"><input id="gsearch" type="search" placeholder="Search all files…" title="Search the text of every .conf file (Enter)"></form>
  <input id="filefilter" placeholder="Filter files…">
  <div id="files"></div>
</aside>
<main>
  <div class="bar" id="bar">
    <h2 id="title">Select a file</h2>
    <div class="seg hidden" id="viewseg">
      <button data-view="struct" class="on">Structured</button><button data-view="raw">Raw text</button><button data-view="backups">Backups</button>
    </div>
    <input id="search" class="hidden" placeholder="Search sections, keys, values…" size="26">
    <select id="typefilter" class="hidden"></select>
    <button id="addsec" class="hidden">+ Section</button>
    <button id="collapseall" class="hidden" title="Collapse / expand all">⇕</button>
    <span class="spacer"></span>
    <select id="reloadsel"></select><button id="reloadbtn">Apply</button>
  </div>
  <div class="content" id="content"><div class="empty">Choose a .conf file on the left.</div></div>
</main></div>
<div id="toast"></div>
<script>
"use strict";
const $=s=>document.querySelector(s);
const esc=s=>String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const S={info:null,files:[],file:null,data:null,view:"struct",search:"",type:"",collapsed:new Set(),
  mode:"file",cmds:null,last:null,raw:false,ofilter:"",auto:null,docs:{},bcol:new Set(),gcol:new Set(),probs:null};
let RO=false;

async function api(path,opts){
  const r=await fetch(path,opts);let j;
  try{j=await r.json()}catch(e){j={error:r.statusText}}
  if(!r.ok){const e=new Error(j.error||r.statusText);e.status=r.status;throw e}
  return j;
}
const post=(p,b)=>api(p,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b)});
function toast(msg,kind="ok"){const t=$("#toast");t.textContent=msg;t.className=kind;t.style.display="block";
  clearTimeout(t._h);t._h=setTimeout(()=>t.style.display="none",kind==="err"?6000:2500)}

async function init(){
  S.info=await api("/api/info");RO=S.info.readonly;
  $("#confdir").textContent=S.info.confdir+(RO?"  (read-only)":"");
  const rs=$("#reloadsel");
  rs.innerHTML='<option value="">Apply changes…</option>'+Object.entries(S.info.reload)
    .map(([k,c])=>`<option value="${esc(k)}" title="${esc(c)}">${esc(k)} reload</option>`).join("");
  if(RO||!S.info.asterisk){rs.classList.add("hidden");$("#reloadbtn").classList.add("hidden")}
  await loadFiles();
  const h=decodeURIComponent(location.hash.slice(1));
  if(h==="status")openStatus();
  else if(h==="checks")openChecks();
  else if(h==="calls")openCalls();
  else if(h==="network")openNet();
  else if(h==="search")openGSearch();
  else if(h&&S.files.some(f=>f.name===h))openFile(h);
}
async function loadFiles(){S.files=await api("/api/files");renderFiles();refreshProbs()}
function renderFiles(){
  const f=$("#filefilter").value.toLowerCase();
  $("#files").innerHTML=S.files.filter(x=>x.name.toLowerCase().includes(f)).map(x=>
    `<div class="file ${x.name===S.file?"active":""}" data-name="${esc(x.name)}"><span>${esc(x.name)}</span><small>${(x.size/1024).toFixed(1)}k</small></div>`).join("");
}
async function openFile(name){
  try{S.data=await api("/api/file?name="+encodeURIComponent(name))}catch(e){return toast(e.message,"err")}
  if(S.file!==name){S.collapsed.clear();S.type="";$("#search").value="";S.search=""}
  S.mode="file";stopAuto();
  if(!S.docs[name])api("/api/docs?name="+encodeURIComponent(name)).then(d=>{S.docs[name]=d;if(S.file===name&&S.view==="struct")render()}).catch(()=>{});
  S.file=name;location.hash=encodeURIComponent(name);
  if(S.view!=="struct")setView("struct");else render();
  renderFiles();
}
function setView(v){
  S.view=v;document.querySelectorAll("#viewseg button").forEach(b=>b.classList.toggle("on",b.dataset.view===v));
  render();
}

// ---------- structured view ----------
function secMatches(s){
  if(S.type){
    if(S.type==="__tpl"){if(!s.template)return false}
    else if(s.type!==S.type)return false;
  }
  if(!S.search)return true;
  const q=S.search.toLowerCase();
  if((s.name||"").toLowerCase().includes(q))return true;
  return s.entries.some(e=>e.key.toLowerCase().includes(q)||(!e.secret&&e.value.toLowerCase().includes(q))||e.comment.toLowerCase().includes(q));
}
// ---------- documentation helpers ----------
function docsFor(){return S.docs[S.file]||null}
function secObj(s){
  const D=docsFor();if(!D||!s||s.header_ln===null)return null;const O=D.objects||{};
  let t=s.type;
  if(!t)for(const p of s.inherits){const tp=S.data.sections.find(x=>x.template&&x.name===p);if(tp&&tp.type){t=tp.type;break}}
  if(t&&O[t])return {obj:t,strict:Object.keys(O[t]).length>3};
  if(s.name&&O[s.name])return {obj:s.name,strict:false};
  return null;
}
function optDoc(obj,key){
  const D=docsFor();const o=D&&D.objects&&D.objects[obj];if(!o)return null;
  if(o[key])return o[key];
  const lk=key.toLowerCase();for(const[k,v]of Object.entries(o)){if(k.toLowerCase()===lk)return v;if(v.re){try{if(new RegExp(k).test(key))return v}catch(e){}}}
  return null;
}
// ---------- dialplan extension blocks ----------
const SPECIAL={s:"start — calls that arrive without a dialled number",h:"hangup — runs when the call ends",i:"invalid — number not found in this context",
  t:"timeout — caller did not dial in time",T:"absolute timeout",e:"exception handler",o:"operator (0)",a:"assistant (*)",fax:"fax detected"};
function globalVal(v){const g=S.data.sections.find(x=>x.name&&x.name.toLowerCase()==="globals");const e=g&&g.entries.find(x=>x.key===v);return e?e.value:null}
function patDesc(n){
  if(!n||!n.startsWith("_"))return "";
  const out=[];let lit="";const flush=()=>{if(lit){out.push(`“${lit}”`);lit=""}};
  for(let i=1;i<n.length;i++){const c=n[i];
    if(c==="$"&&n[i+1]==="{"){const j=n.indexOf("}",i);const v=n.slice(i+2,j);const gv=globalVal(v);flush();out.push(`the value of ${v}${gv!=null?" ("+gv+")":""}`);i=j;continue}
    if(c==="X"){flush();out.push("#0-9")}else if(c==="Z"){flush();out.push("#1-9")}else if(c==="N"){flush();out.push("#2-9")}
    else if(c==="["){const j=n.indexOf("]",i);flush();out.push("one of ["+n.slice(i+1,j)+"]");i=j}
    else if(c==="."){flush();out.push("then one or more further characters")}
    else if(c==="!"){flush();out.push("then zero or more further characters")}
    else if(c!=="-")lit+=c;}
  flush();
  const m=[];for(const x of out){const l=m[m.length-1];if(l&&l.t===x&&x.startsWith("#"))l.n++;else m.push({t:x,n:1})}
  return "Pattern: "+m.map(x=>x.t.startsWith("#")?`${x.n} digit${x.n>1?"s":""} ${x.t.slice(1)}`:x.t).join(", ");
}
function appHTML(v){
  const D=docsFor(),m=v.match(/^(\s*)([A-Za-z][A-Za-z0-9_]*)/);
  let head="",app="",rest=v;
  if(m&&D&&D.apps&&D.apps[m[2].toLowerCase()]){head=m[1];app=m[2];rest=v.slice(m[0].length)}
  const fns=x=>esc(x).replace(/\b([A-Z][A-Z0-9_]{2,})(?=\()/g,w=>D&&D.funcs&&D.funcs[w]?`<span class="dk fn" data-fn="${w}">${w}</span>`:w);
  return esc(head)+(app?`<span class="dk app" data-app="${esc(app.toLowerCase())}">${esc(app)}</span>`:"")+fns(rest);
}
function blkKey(s,b){return `${S.file}|${s.header_ln}|${b.first}`}
function blockHead(s,b){
  const nm=b.name,pd=patDesc(nm||""),sp=nm&&SPECIAL[nm];
  const lines=b.last>b.first?`lines ${b.first+1}–${b.last+1}`:`line ${b.first+1}`;
  const acts=RO?"":b.locked?'<span class="badge" title="Touches a ;-- --; block comment. Use Raw text.">block comment</span>':
    `<button class="icon" data-act="bstep" title="Add a step at the end of this extension">＋ step</button><button class="icon" data-act="bedit" title="Edit or overwrite the whole extension as text">✎ block</button><button class="icon del" data-act="bdel" title="Delete the whole extension">✕ block</button>`;
  return `<tr class="bhead${S.bcol.has(blkKey(s,b))?" bcol":""}" data-first="${b.first}"><td colspan="5"><div class="bwrap">
    <span class="bname" title="Click to fold or unfold">${nm===null?"(no extension)":esc(nm)}</span>
    ${pd?`<span class="badge" title="${esc(pd)}">pattern</span><span class="bmeta">${esc(pd.replace(/^Pattern: /,""))}</span>`:""}
    ${sp?`<span class="badge type" title="${esc(sp)}">special: ${esc(sp.split(" — ")[0])}</span>`:""}
    ${nm===null?'<span class="st st-warn" title="A same => line with no exten => line before it in this context. Asterisk reports an error for it.">same without exten</span>':""}
    ${b.dup!=null?`<span class="st st-warn" title="Asterisk merges these lines into extension ${esc(nm)} defined at line ${b.dup+1}. Priorities 'n' continue from the line just above, not from that extension.">continues line ${b.dup+1}</span>`:""}
    <span class="spacer"></span><span class="bmeta">${b.count} step${b.count===1?"":"s"} · ${lines}</span>${acts}</div></td></tr>`;
}
function stepHTML(e,s,b,isLast){
  const d=e.dp,num=d.num===null||d.num===undefined?"?":d.num;
  const acts=RO?"":e.locked?'':`<button class="icon" data-act="edit" title="Edit this line">✎</button><button class="icon" data-act="insert" title="Insert a step below">＋</button><button class="icon del" data-act="del" title="Delete this line">✕</button>`;
  const hide=S.bcol.has(blkKey(s,b))?" hidden":"";
  return `<tr class="step${isLast?" last":""}${hide}" data-ln="${e.ln}" data-first="${b.first}"><td class="k"><span class="pri${num==="?"?" unk":""}" title="${num==="?"?"Priority could not be worked out":"Priority "+num}">${esc(num)}</span>${d.label?`<span class="plab" title="Label — Goto() can jump here">${esc(d.label)}</span>`:""}<span class="dpk">${esc(e.key)}</span></td>
    <td class="op">${esc(e.op)}</td><td class="v">${richValue(d.app,e.refs,true)}</td><td class="c">${esc(e.comment)}</td><td class="a">${acts}</td></tr>`;
}
function blockEditor(s,b,text,isNew){
  return `<tr class="beditor" data-first="${b?b.first:""}"><td colspan="5">
   <div class="note" style="margin-bottom:6px">${isNew?"New extension — appended at the end of this context.":`Overwrite extension <b class="mono">${esc(b.name||"")}</b> (${b.last>b.first?`lines ${b.first+1}–${b.last+1}`:`line ${b.first+1}`}). Everything in this box replaces those lines, comments included.`}
   One line per step: start with <span class="mono">exten =&gt; name,1,App(…)</span>, then <span class="mono">same =&gt; n,App(…)</span>. Lines starting with ; are comments.</div>
   <textarea rows="${Math.min(22,Math.max(4,text.split("\n").length+1))}" spellcheck="false">${esc(text)}</textarea>
   <div class="bbar"><button class="primary" data-act="bsave">${isNew?"Create extension":"Save block"}</button><button data-act="bcancel">Cancel</button><span class="note">A backup is taken before saving. Ctrl+Enter saves.</span></div></td></tr>`;
}

function valueHTML(e){
  const D=docsFor();
  if(!D||!D.apps||!/^(exten|same)$/i.test(e.key))return esc(e.value);
  const v=e.value,m=v.match(/^exten$/i.test(e.key)?/^([^,]*,[^,]*,\s*)([A-Za-z][A-Za-z0-9_]*)/:/^([^,]*,\s*)([A-Za-z][A-Za-z0-9_]*)/);
  let head="",app="",rest=v;
  if(m&&D.apps[m[2].toLowerCase()]){head=m[1];app=m[2];rest=v.slice(m[0].length)}
  const fns=x=>esc(x).replace(/\b([A-Z][A-Z0-9_]{2,})(?=\()/g,w=>D.funcs[w]?`<span class="dk fn" data-fn="${w}">${w}</span>`:w);
  return esc(head)+(app?`<span class="dk app" data-app="${esc(app.toLowerCase())}">${esc(app)}</span>`:"")+fns(rest);
}
function keyHTML(e,s){
  const so=secObj(s);if(!so)return esc(e.key);
  const d=optDoc(so.obj,e.key);
  if(d)return `<span class="dk" data-doc="${esc(so.obj)}|${esc(e.key)}">${esc(e.key)}</span>`;
  return so.strict?`${esc(e.key)} <span class="st st-warn" title="Not a known option for a '${esc(so.obj)}' section in this Asterisk version. Typo, or an option from another module?">unknown</span>`:esc(e.key);
}
function unknownCount(){
  let n=0;for(const s of S.data.sections){const so=secObj(s);if(so&&so.strict)for(const e of s.entries)if(!optDoc(so.obj,e.key))n++}return n;
}
// hover popup
const pop=document.createElement("div");pop.id="pop";document.body.appendChild(pop);let popT=null;
function hidePop(){pop.style.display="none"}
document.addEventListener("mouseover",ev=>{
  if(ev.target.closest("#pop")){clearTimeout(popT);return}
  const t=ev.target.closest("[data-doc],[data-app],[data-fn]");clearTimeout(popT);
  if(!t){popT=setTimeout(hidePop,300);return}
  const D=docsFor();if(!D)return;let d,title;
  if(t.dataset.doc){const i=t.dataset.doc.indexOf("|"),o=t.dataset.doc.slice(0,i),k=t.dataset.doc.slice(i+1);d=optDoc(o,k);title=`${esc(k)} <span class="hint">· ${esc(o)} option</span>`}
  else if(t.dataset.app){d=D.apps[t.dataset.app];title=d&&`${esc(d.n)}() <span class="hint">· application</span>`}
  else{d=D.funcs[t.dataset.fn];title=d&&`${esc(d.n)}() <span class="hint">· function</span>`}
  if(!d)return;
  pop.innerHTML=`<div class="ph">${title}</div>${d.s?`<div class="ps">${esc(d.s)}</div>`:""}${d.def!=null&&d.def!==""?`<div class="pdef">Default: <span class="mono">${esc(d.def)}</span></div>`:""}${d.d?`<div class="pd">${esc(d.d)}</div>`:""}${d.p?`<div class="pp">${esc(d.p)}</div>`:""}`;
  pop.style.display="block";pop.scrollTop=0;
  const r=t.getBoundingClientRect(),w=pop.offsetWidth,h=pop.offsetHeight;
  pop.style.left=Math.max(8,Math.min(r.left,innerWidth-w-12))+"px";
  pop.style.top=(r.bottom+6+h<innerHeight?r.bottom+6:Math.max(8,r.top-h-6))+"px";
});
document.addEventListener("scroll",hidePop,true);

// ---------- references ----------
function fnsHTML(x){const D=docsFor();return esc(x).replace(/\b([A-Z][A-Z0-9_]{2,})(?=\()/g,w=>D&&D.funcs&&D.funcs[w]?`<span class="dk fn" data-fn="${w}">${w}</span>`:w)}
function refSpan(r,inner){
  const cls="ref"+(r.bad?" bad":"");
  const title=r.bad||((r.note?r.note+" · ":"")+`Go to ${r.t.file} line ${r.t.ln+1}`);
  return r.t?`<a class="${cls}" data-jf="${esc(r.t.file)}" data-jl="${r.t.ln}" title="${esc(title)}">${inner}</a>`:`<span class="${cls}" title="${esc(title)}">${inner}</span>`;
}
function richValue(str,refs,isStep){
  const rs=(refs||[]).slice().sort((a,b)=>a.s-b.s);
  let out="",pos=0;
  const plain=(x,atStart)=>atStart&&isStep?appHTML(x):fnsHTML(x);
  for(const r of rs){if(r.s<pos||r.e>str.length)continue;out+=plain(str.slice(pos,r.s),pos===0);out+=refSpan(r,fnsHTML(str.slice(r.s,r.e)));pos=r.e}
  return out+plain(str.slice(pos),pos===0);
}
function usesHTML(e){
  if(!e.uses)return "";
  if(!e.uses.length)return `<span class="uses none" title="No line in the dialplan files uses \${${esc(e.key)}}">not used</span>`;
  const t=e.uses.map(u=>`${u.file} line ${u.ln+1}: ${u.where}`).join("\n");
  return `<span class="uses" data-jf="${esc(e.uses[0].file)}" data-jl="${e.uses[0].ln}" title="${esc(t)}\n(click: go to the first one)">used ${e.uses.length}×</span>`;
}
function inclRow(x,lastHead){
  const open=x.target?`<span class="chip mono link" data-open="${esc(x.target)}" title="Open ${esc(x.target)}">open</span>`:
    x.n>1?`<span class="hint">${x.n} files</span>`:
    x.active&&!x.try?`<span class="st st-bad" title="Asterisk cannot load this configuration while an active #include points to a missing file">file not found</span>`:`<span class="hint">file not present</span>`;
  return `<div class="irow ${x.active?"on":"off"}"><span class="st ${x.active?"st-ok":"st-idle"}" title="${x.active?"Active: Asterisk loads this file here":"Commented out: Asterisk ignores this line"}">${x.active?"active":"off"}</span>${lastHead?`<span class="hint" style="min-width:9em">${esc(lastHead)}</span>`:""}<span class="ipath">${x.active?"":";"}#${x.try?"try":""}include ${esc(x.path)}</span>${open}<span class="hint">line ${x.ln+1}</span></div>`;
}
function inclHTML(g){
  const inc=g.items.filter(x=>x.kind==="inc"),on=inc.filter(x=>x.active),off=inc.length-on.length;
  let head=null;const activeRows=[];
  for(const x of g.items){if(x.kind==="head")head=x.text;else if(x.active)activeRows.push(inclRow(x,head))}
  const all=g.items.map(x=>x.kind==="head"?`<div class="ihead">${esc(x.text)}</div>`:inclRow(x,null)).join("");
  return `<div class="incl"><div class="ihd">⤵ Included files<span class="hint" style="font-weight:400">${on.length} active${off?` · ${off} commented out`:""} — Asterisk reads each active file at this point</span></div>
    ${activeRows.join("")||'<div class="hint">No active include here.</div>'}
    ${off?`<details><summary>Show all ${inc.length} include lines in file order, with their headings</summary>${all}</details>`:""}</div>`;
}
function secWithIncl(s){
  return secHTML(s)+(S.data.includes||[]).filter(g=>g.sec===s.header_ln).map(inclHTML).join("");
}
function usedByHTML(s){
  const all=s.usedby||[];if(!all.length)return "";
  const u=all.filter(x=>!x.off),offs=all.filter(x=>x.off);
  const offChip=offs.length?`<span class="chip mono ub off" title="${esc(offs.map(x=>x.file+" line "+(x.ln+1)+": "+x.where).join("\n"))}">+${offs.length} in file${offs.length===1?"":"s"} Asterisk does not load</span>`:"";
  const chips=u.slice(0,14).map(x=>`<span class="chip mono ub" data-jf="${esc(x.file)}" data-jl="${x.ln}" title="${esc(x.file)} line ${x.ln+1}">${esc(x.where)}${x.file!==S.file?" · "+esc(x.file):""}</span>`).join("");
  return `<div class="extra"><span class="hint">Used by</span>${chips}${u.length>14?`<span class="hint">+${u.length-14} more</span>`:""}${offChip}</div>`;
}
function badRefs(){
  const out=[];for(const s of S.data.sections){
    for(const x of s.inh||[])if(x.bad)out.push({ln:s.header_ln,text:`[${s.name}](${s.opts})`,msg:x.bad});
    for(const e of s.entries)for(const r of e.refs||[])if(r.bad)out.push({ln:e.ln,text:`${e.key} ${e.op} ${e.value}`,msg:r.bad});}
  return out;
}
async function jumpTo(file,ln){
  if(S.mode!=="file"||S.file!==file)await openFile(file);
  if(S.view!=="struct"){S.view="struct";document.querySelectorAll("#viewseg button").forEach(b=>b.classList.toggle("on",b.dataset.view==="struct"))}
  S.search="";$("#search").value="";S.type="";
  const s=S.data.sections.find(x=>x.header_ln===ln)||S.data.sections.find(x=>x.entries.some(e=>e.ln===ln));
  if(s){S.collapsed.delete(s.header_ln===null?"__pre":String(s.header_ln));
    for(const b of s.blocks||[])if(ln>=b.first&&ln<=b.last)S.bcol.delete(blkKey(s,b));
    for(const g of S.data.groups||[])if(g.members.some(m=>m.hln===s.header_ln))S.gcol.delete(S.file+"|"+g.endpoint);}
  render();
  const find=()=>document.querySelector(`#content tr[data-ln="${ln}"]`)||document.querySelector(`#content .sec[data-hln="${ln}"]`);
  const show=()=>{const el=find();if(!el)return false;el.scrollIntoView({block:"center"});el.classList.remove("flash");void el.offsetWidth;el.classList.add("flash");return true};
  if(!show())return openRawAt(file,ln);  // comment or directive line: show it in the raw text
  setTimeout(()=>{const el=find();if(el&&!el.classList.contains("flash"))show()},350);  // the page may re-render once after opening  // comment or directive line: show it in the raw text
}
async function refreshProbs(){
  try{S.probs=await api("/api/problems")}catch(e){return}
  const n=S.probs.broken.length,c=$("#chkcnt");c.textContent=n?n:"✓";c.classList.toggle("zero",!n);c.classList.remove("hidden");
  c.title=n?`${n} reference${n===1?"":"s"} point nowhere`:"No broken references";
  if(S.mode==="checks")render();
}
function renderChecks(c){
  const P=S.probs;if(!P){c.innerHTML='<div class="empty">Checking…</div>';refreshProbs();return}
  const byFile={};for(const b of P.broken)(byFile[b.file]=byFile[b.file]||[]).push(b);
  c.innerHTML=`<div class="panel"><h3>References that point nowhere (${P.broken.length})</h3>
    <p class="note">Settings, dialplan steps and variables that refer to something that does not exist in the files Asterisk loads. Click a line to go there. Option names Asterisk does not know are shown per file with the <b>unknown</b> badge.</p>
    ${P.broken.length?Object.entries(byFile).map(([f,l])=>`<div class="subh">${esc(f)}</div><table class="out chk"><tbody>${l.map(b=>`<tr class="fl" data-jf="${esc(b.file)}" data-jl="${b.ln}" style="cursor:pointer"><td class="loc lbl">line ${b.ln+1}</td><td><div class="mono">${esc(b.text)}</div><div style="color:var(--bad-fg);font-family:system-ui,sans-serif;font-size:12.5px">${esc(b.msg)}</div></td></tr>`).join("")}</tbody></table>`).join(""):'<div class="empty">No broken references found. ✓</div>'}</div>
   <div class="panel"><h3>Values outside the documented range (${(P.values||[]).length})</h3>
    <p class="note">Checked against the documentation of the installed Asterisk version (core-en_US.xml): documented value lists, yes/no options, and section types. Nothing here is hard-coded per option, so another Asterisk version is checked against its own documentation. A value listed here may be rejected (the whole section is then missing) or silently read as "no".</p>
    ${(P.values||[]).length?P.values.map(b=>`<table class="out chk"><tbody><tr class="fl" data-jf="${esc(b.file)}" data-jl="${b.ln}" style="cursor:pointer"><td class="loc lbl">${esc(b.file)} · line ${b.ln+1}</td><td><div class="mono">${esc(b.text)}</div><div style="color:var(--bad-fg);font-family:system-ui,sans-serif;font-size:12.5px">${esc(b.msg)}</div></td></tr></tbody></table>`).join(""):'<div class="empty">All values are within the documented range. ✓</div>'}
    <div class="loadedbox"><button id="loadedbtn">Compare with the running Asterisk</button> <span class="note">Read-only: asks Asterisk which PJSIP objects it actually loaded. Catches every rejected section, whatever the cause and whatever the version.</span><div id="loadedres"></div></div></div>
   <div class="panel"><h3>Files Asterisk does not load (${P.inactive.length})</h3>
    <p class="note">These files contain PJSIP or dialplan configuration but are not included from pjsip.conf / extensions.conf, so Asterisk ignores them (typically alternative trunk variants). Their problems are not listed above.</p>
    ${P.inactive.map(x=>`<span class="chip mono link" data-open="${esc(x.file)}">${esc(x.file)}</span> `).join("")||'<div class="note">None.</div>'}</div>`;
}

async function runLoaded(){
  const box=$("#loadedres");box.innerHTML='<div class="note">Asking Asterisk…</div>';
  let R;try{R=await api("/api/loaded_check")}catch(e){box.innerHTML=`<div class="warnbox">${esc(e.message)}</div>`;return}
  const miss=R.types.flatMap(t=>t.missing.map(m=>({...m,type:t.type})));
  const rows=R.types.map(t=>`<tr><td class="mono">${esc(t.type)}</td><td>${t.defined}</td><td>${t.loaded}</td><td>${t.error?`<span style="color:var(--bad-fg)">${esc(t.error)}</span>`:!t.recognised?'<span style="color:var(--warn)">output not recognised – compare by hand</span>':t.missing.length?`<span style="color:var(--bad-fg)">${t.missing.length} not loaded</span>`:"✓"}${t.extra.length?` <span class="note">· loaded but not in the files: ${esc(t.extra.join(", "))}</span>`:""}</td><td class="mono note">${esc(t.command)}</td></tr>`).join("");
  box.innerHTML=`<table class="out chk"><thead><tr><th>Object type</th><th>In the files</th><th>Loaded</th><th>Result</th><th>Command used</th></tr></thead><tbody>${rows}</tbody></table>
   ${miss.length?`<p class="note">Sections in the files that Asterisk did not create (checked ${esc(R.at)}). Either Asterisk rejected them at load — look in its log for the reason — or the file was changed after the last reload. Click to open.</p><table class="out chk"><tbody>${miss.map(m=>`<tr class="fl" data-jf="${esc(m.file)}" data-jl="${m.ln}" style="cursor:pointer"><td class="loc lbl">${esc(m.file)} · line ${m.ln+1}</td><td class="mono">[${esc(m.name)}] · type=${esc(m.type)}</td></tr>`).join("")}</tbody></table>`:'<div class="empty">Every PJSIP section in the files is loaded. ✓</div>'}`;
}
function groupHead(g){
  const ph=g.kind==="phone";
  const acts=RO?"":(ph?`<button class="icon" data-gact="clone" title="Create a copy of this phone with a new number">⧉ Clone…</button>`:"")+`<button class="icon del" data-gact="delete" title="Delete all sections of this ${g.kind}">✕ Delete ${g.kind}</button>`;
  return `<div class="grphead"><span class="gicon">${ph?"☎":"⇄"}</span><span class="gname" title="Click to fold or unfold">${ph?"Phone":"Trunk"} ${esc(g.name)}</span>
    ${g.callerid?`<span class="bmeta mono">${esc(g.callerid)}</span>`:""}
    <span class="bmeta">${g.members.map(m=>m.type+(m.shared?" (shared)":"")).join(" · ")}</span><span class="spacer"></span>${acts}</div><div class="gclone"></div>`;
}

function rowHTML(e,s){
  const v=e.secret?`<span class="sv" data-v="${esc(e.value)}">••••••</span><button class="link" data-act="reveal">show</button>`:(e.refs&&e.refs.length?richValue(e.value,e.refs,false):valueHTML(e))+usesHTML(e);
  const acts=RO?"":e.locked?`<span class="badge" title="This line touches a ;-- --; block comment. Use Raw text to change it.">block comment</span><button class="icon" data-act="insert" title="Insert a line below">＋</button>`:`<button class="icon" data-act="edit" title="Edit">✎</button><button class="icon" data-act="insert" title="Insert a line below">＋</button><button class="icon del" data-act="del" title="Delete line">✕</button>`;
  const vb=e.vbad?` <span class="st st-warn" title="${esc(e.vbad.msg)}">${e.vbad.kind==="type"?"type?":"value?"}</span>`:"";
  return `<tr data-ln="${e.ln}"><td class="k">${keyHTML(e,s)}</td><td class="op">${esc(e.op)}</td><td class="v">${v}${vb}</td><td class="c">${esc(e.comment)}</td><td class="a">${acts}</td></tr>`;
}
function bodyHTML(s){
  if(!s.blocks||!s.blocks.length)return s.entries.map(e=>rowHTML(e,s)).join("");
  const byFirst={},lastOf={};for(const b of s.blocks){byFirst[b.first]=b;lastOf[b.last]=b}
  let h="";
  for(const e of s.entries){
    if(byFirst[e.ln])h+=blockHead(s,byFirst[e.ln]);
    if(e.dp){const b=s.blocks[e.dp.block];h+=stepHTML(e,s,b,e.ln===b.last)}
    else h+=rowHTML(e,s);
  }
  return h;
}
function secHTML(s,i){
  const isPre=s.header_ln===null;
  if(isPre&&!s.entries.length&&!s.directives.length)return "";
  const names=new Set(S.files.map(f=>f.name));
  const inclLns=new Set((S.data.includes||[]).flatMap(g=>g.items.map(x=>x.ln)));
  const dirs=s.directives.filter(d=>!inclLns.has(d.ln)).map(d=>{const m=d.text.match(/^#\s*(?:try)?include\s+"?([^"\s]+)"?/);
    let f=m&&m[1];const cd=S.info.confdir.replace(/\/$/,"")+"/";
    if(f&&f.startsWith(cd))f=f.slice(cd.length);
    return f&&names.has(f)?`<span class="chip mono link" data-open="${esc(f)}" title="Open ${esc(f)}">${esc(d.text)}</span>`:`<span class="chip mono">${esc(d.text)}</span>`}).join("");
  const other=s.other.map(o=>`<span class="chip mono" title="Unrecognised line ${o.ln+1}">${esc(o.text)}</span>`).join("");
  const badges=[s.type?`<span class="badge type">${esc(s.type)}</span>`:"",
    s.template?'<span class="badge tpl">template</span>':"",
    s.append?'<span class="badge">append (+)</span>':"",
    s.inh&&s.inh.length?s.inh.map(x=>x.t?`<a class="badge ref" data-jf="${esc(x.t.file)}" data-jl="${x.t.ln}" title="Go to template ${esc(x.name)} (${esc(x.t.file)} line ${x.t.ln+1})">inherits ${esc(x.name)}</a>`:`<span class="badge ref bad" title="${esc(x.bad)}">inherits ${esc(x.name)}</span>`).join(""):
    s.inherits.length?`<span class="badge">inherits ${esc(s.inherits.join(", "))}</span>`:"",
    s._grp?`<span class="ingrp" data-jgrp="${s._grp.endpoint}" title="This section belongs to ${s._grp.kind} ${esc(s._grp.name)}">${s._grp.kind} ${esc(s._grp.name)}</span>`:"",
    s.comment?`<span class="muted">; ${esc(s.comment)}</span>`:""].join("");
  const dp=S.data.dialplan&&!isPre&&!/^(globals|general)$/i.test(s.name||"");
  const acts=(RO||isPre)?"":(dp?`<button class="icon" data-act="badd" title="Add a new extension at the end of this context">＋ extension</button>`:"")+`<button class="icon" data-act="addentry" title="Add a line at the end">＋ line</button><button class="icon" data-act="rename" title="Rename / change options">✎</button><button class="icon del" data-act="delsec" title="Delete section">✕</button>`;
  const key=isPre?"__pre":s.header_ln;
  return `<div class="sec ${S.collapsed.has(String(key))?"collapsed":""}" data-hln="${isPre?"":s.header_ln}" data-key="${key}">
    <div class="sechead"><span class="secname">${isPre?"(top of file)":"["+esc(s.name)+"]"+(s.opts?"("+esc(s.opts)+")":"")}</span>${badges}
    <span class="spacer"></span><span class="muted">line ${isPre?1:s.header_ln+1}</span>${acts}</div>
    <table><tbody>${bodyHTML(s)}</tbody></table>
    ${dirs||other?`<div class="extra">${dirs}${other}</div>`:""}${usedByHTML(s)}</div>`;
}
function statusBanner(d){
  const st=d.status;if(!st||st.loaded)return "";
  const root=st.family==="pjsip"?"pjsip.conf":"extensions.conf";
  return `<div class="warnbox"><b>Asterisk does not load this file.</b> It is not included from <a class="ref" data-jf="${root}" data-jl="0">${root}</a> (no active <span class="mono">#include</span>), so changes here have no effect until it is included.</div>`;
}
function brokenBanner(){
  const b=badRefs();if(!b.length)return "";
  const items=b.slice(0,8).map(x=>`<li><a class="ref" data-jf="${esc(S.file)}" data-jl="${x.ln}">line ${x.ln+1}</a> — ${esc(x.msg)}</li>`).join("");
  return `<div class="warnbox"><b>${b.length} reference${b.length===1?"":"s"} in this file point${b.length===1?"s":""} nowhere</b> (shown with a wavy underline):<ul style="margin:4px 0 0;padding-left:18px">${items}</ul>${b.length>8?`<div>… and ${b.length-8} more — see <a class="ref" data-checks="1">Checks</a>.</div>`:""}</div>`;
}
function sectionsHTML(list){
  const groups=S.data.groups||[],gOf={};
  for(const g of groups)for(const m of g.members)if(!gOf[m.hln])gOf[m.hln]=g;
  for(const s of S.data.sections)s._grp=null;
  let h="",i=0;
  while(i<list.length){
    const s=list[i],g=gOf[s.header_ln];
    if(g&&!list.slice(0,i).some(x=>gOf[x.header_ln]===g)){
      const want=new Set(g.members.map(m=>m.hln));let j=i;
      while(j<list.length&&want.has(list[j].header_ln))j++;
      const run=list.slice(i,j),visible=list.filter(x=>want.has(x.header_ln)).length;
      if(run.length===visible){
        const k=S.file+"|"+g.endpoint;
        h+=`<div class="grp${g.kind==="trunk"?" trunk":""}${S.gcol.has(k)?" gcol":""}" data-ep="${g.endpoint}">${groupHead(g)}${run.map(secWithIncl).join("")}</div>`;
        i=j;continue;
      }
    }
    if(g)s._grp=g;
    h+=secWithIncl(s);i++;
  }
  return h;
}
function renderStruct(c){
  const d=S.data, types=[...new Set(d.sections.map(s=>s.type).filter(Boolean))].sort();
  const tf=$("#typefilter");
  tf.innerHTML=`<option value="">All sections (${d.sections.filter(s=>s.header_ln!==null).length})</option>`+
    types.map(t=>`<option value="${esc(t)}">type = ${esc(t)} (${d.sections.filter(s=>s.type===t).length})</option>`).join("")+
    (d.sections.some(s=>s.template)?'<option value="__tpl">templates only</option>':"");
  tf.value=S.type;tf.classList.toggle("hidden",tf.options.length<=1);
  const list=d.sections.filter(secMatches);
  const D=docsFor(),unk=D?unknownCount():0,vbn=S.data.sections.reduce((n,s)=>n+s.entries.filter(e=>e.vbad).length,0);
  c.innerHTML=(RO?'<div class="warnbox">Read-only mode — editing is disabled.</div>':"")+
    (unk?`<div class="warnbox">${unk} option name${unk===1?" is":"s are"} not known to this Asterisk version for ${unk===1?"its":"their"} section type — look for the <b>unknown</b> badge. Often a typo, and the line is then ignored.</div>`:"")+
    (vbn?`<div class="warnbox">${vbn} value${vbn===1?" is":"s are"} outside what this Asterisk version documents for the option — look for the <b>value?</b> badge (hover it for the allowed values).</div>`:"")+
    (D&&!D.available?'<div class="note">Hover help is off: no Asterisk documentation found (normally /var/lib/asterisk/documentation/core-en_US.xml). Start with --docs FILE to point to it.</div>':"")+
    statusBanner(d)+brokenBanner()+
    `<div id="newsec" class="panel hidden"></div>`+
    (sectionsHTML(list)||'<div class="empty">No matching sections.</div>');
}

// ---------- edits ----------
async function edit(action,payload){
  try{S.data=await post("/api/edit",{name:S.file,sha:S.data.sha,action,...payload});render();loadFiles();
    toast("Saved — previous version backed up")}
  catch(e){
    if(e.status===409){toast("File changed on disk — reloaded. Please repeat your change.","err");openFile(S.file)}
    else toast(e.message,"err");
  }
}
function findEntry(ln){for(const s of S.data.sections)for(const e of s.entries)if(e.ln===ln)return e;return null}
function editRow(tr,init,onSave,onCancel,sec){
  const so=secObj(sec),D=docsFor(),opts=so&&D?Object.keys(D.objects[so.obj]||{}).filter(k=>!D.objects[so.obj][k].re).sort():[];
  const dl="dl-o"+Math.random().toString(36).slice(2,8);
  tr.innerHTML=`<td><input class="mono ik" value="${esc(init.key)}" placeholder="key" ${opts.length?`list="${dl}"`:""}><datalist id="${dl}">${opts.map(o=>`<option value="${esc(o)}">`).join("")}</datalist></td>
    <td><select class="io"><option${init.op==="="?" selected":""}>=</option><option${init.op==="=>"?" selected":""}>=&gt;</option></select></td>
    <td colspan="2"><input class="mono iv" ${init.secret?'type="password"':""} value="${esc(init.value)}" placeholder="value" list="${dl}v"><datalist id="${dl}v"></datalist><div class="kh"></div></td>
    <td class="a"><button class="primary" data-x="save">Save</button> <button data-x="cancel">Cancel</button></td>`;
  const k=tr.querySelector(".ik"),o=tr.querySelector(".io"),v=tr.querySelector(".iv"),kh=tr.querySelector(".kh");
  const khUpd=()=>{const key=k.value.trim();if(!so||!key){kh.textContent="";return}const d=optDoc(so.obj,key);
    kh.className="kh"+(d||!so.strict?"":" bad");
    kh.textContent=d?(d.s||"")+(d.def!=null&&d.def!==""?`  (default: ${d.def})`:""):so.strict?`Not a known '${so.obj}' option.`:"";
    const vals=key.toLowerCase()==="type"&&D?Object.keys(D.objects||{}):(d&&d.en&&d.en.length?d.en:(d&&/^(yes|no)$/i.test(d.def||"")?["yes","no"]:[]));
    tr.querySelector("datalist[id$='v']").innerHTML=vals.map(x=>`<option value="${esc(x)}">`).join("");
    if(vals.length&&(d||key.toLowerCase()==="type"))kh.textContent+=`  Allowed: ${vals.join(", ")}`;};
  k.addEventListener("input",khUpd);khUpd();
  (init.key?v:k).focus();if(init.key){try{v.setSelectionRange(v.value.length,v.value.length)}catch(e){}}
  const save=()=>onSave({key:k.value,op:o.value,value:v.value});
  tr.querySelector('[data-x="save"]').onclick=save;
  tr.querySelector('[data-x="cancel"]').onclick=onCancel;
  tr.onkeydown=ev=>{if(ev.key==="Enter")save();if(ev.key==="Escape")onCancel()};
}
function defaultOp(sec){return sec&&sec.entries.length?sec.entries[sec.entries.length-1].op:(S.file==="extensions.conf"?"=>":"=")}
function secByHln(h){return S.data.sections.find(s=>s.header_ln===h)}

document.addEventListener("click",ev=>{
  if(ev.target.closest("#navstatus"))return openStatus();
  if(ev.target.closest("#navchecks"))return openChecks();
  if(ev.target.closest("#navcalls"))return openCalls();
  if(ev.target.closest("#navnet"))return openNet();
  if(ev.target.closest("#loadedbtn"))return runLoaded();
  const gh=ev.target.closest("[data-gsf]");if(gh)return jumpTo(gh.dataset.gsf,+gh.dataset.gsl);
  if(ev.target.closest("[data-checks]"))return openChecks();
  const jr=ev.target.closest("[data-jf]");if(jr){ev.preventDefault();return jumpTo(jr.dataset.jf,+jr.dataset.jl)}
  const jg=ev.target.closest("[data-jgrp]");if(jg){const g=(S.data.groups||[]).find(x=>x.endpoint===+jg.dataset.jgrp);if(g)return jumpTo(S.file,g.endpoint)}
  const gn=ev.target.closest(".grphead .gname");
  if(gn){const gr=gn.closest(".grp"),k=S.file+"|"+gr.dataset.ep;S.gcol.has(k)?S.gcol.delete(k):S.gcol.add(k);gr.classList.toggle("gcol");return}
  const ga=ev.target.closest("[data-gact]");if(ga)return groupAction(ga);
  const rb=ev.target.closest("[data-run]");
  if(rb){const id=rb.dataset.run,x=S.cmds.commands.find(c=>c.id===id);let arg;
    if(x.param){arg=document.querySelector(`[data-param-for="${id}"]`).value.trim();if(!arg)return toast("Type or pick a name first","err")}
    return runShow({id,arg},true)}
  if(ev.target.closest("[data-run-custom]")){const v=$("#customcmd").value.trim();if(v)runShow({custom:v},true);return}
  const fileEl=ev.target.closest(".file");if(fileEl)return openFile(fileEl.dataset.name);
  const op=ev.target.closest("[data-open]");if(op)return openFile(op.dataset.open);
  const vb=ev.target.closest("#viewseg button");if(vb)return setView(vb.dataset.view);
  const sn=ev.target.closest(".secname");
  if(sn){const sec=sn.closest(".sec"),k=sec.dataset.key;
    S.collapsed.has(k)?S.collapsed.delete(k):S.collapsed.add(k);sec.classList.toggle("collapsed");return}
  const bn=ev.target.closest(".bname");
  if(bn){const bh=bn.closest("tr.bhead"),secEl2=bh.closest(".sec"),sec=secByHln(+secEl2.dataset.hln),bl=sec.blocks.find(x=>x.first===+bh.dataset.first),k=blkKey(sec,bl);
    const now=!S.bcol.has(k);now?S.bcol.add(k):S.bcol.delete(k);bh.classList.toggle("bcol",now);
    secEl2.querySelectorAll(`tr.step[data-first="${bl.first}"]`).forEach(r=>r.classList.toggle("hidden",now));return}
  const b=ev.target.closest("[data-act]");if(!b)return;
  const secEl=b.closest(".sec"),hln=secEl&&secEl.dataset.hln!==""?+secEl.dataset.hln:null;
  const tr=b.closest("tr"),ln=tr?+tr.dataset.ln:null;
  const act=b.dataset.act;
  const blkOf=f=>secByHln(hln).blocks.find(x=>x.first===f);
  if(act==="bstep"){const bh=b.closest("tr.bhead"),bl=blkOf(+bh.dataset.first),sec=secByHln(hln);
    S.bcol.delete(blkKey(sec,bl));
    const lastTr=secEl.querySelector(`tr[data-ln="${bl.last}"]`),nt=document.createElement("tr");nt.className="step";
    secEl.querySelectorAll(`tr.step[data-first="${bl.first}"]`).forEach(r=>r.classList.remove("hidden"));bh.classList.remove("bcol");
    lastTr.after(nt);
    editRow(nt,{key:"same",op:"=>",value:"n,"},v=>edit("add_entry",{header_ln:hln,after_ln:bl.last,...v}),()=>nt.remove(),sec);return}
  if(act==="bedit"){const bh=b.closest("tr.bhead"),bl=blkOf(+bh.dataset.first),sec=secByHln(hln);
    secEl.querySelectorAll(`tr.step[data-first="${bl.first}"]`).forEach(r=>r.classList.add("hidden"));
    secEl.querySelectorAll("tr.beditor").forEach(r=>r.remove());
    bh.insertAdjacentHTML("afterend",blockEditor(sec,bl,bl.raw.replace(/\r?\n$/,""),false));
    const ta=bh.nextElementSibling.querySelector("textarea");ta.focus();return}
  if(act==="badd"){const sec=secByHln(hln);
    S.collapsed.delete(String(hln));secEl.classList.remove("collapsed");
    secEl.querySelectorAll("tr.beditor").forEach(r=>r.remove());
    secEl.querySelector("tbody").insertAdjacentHTML("beforeend",blockEditor(sec,null,"exten => NEW,1,NoOp(Call from ${CALLERID(num)} to ${EXTEN})\n same => n,Answer()\n same => n,Hangup()",true));
    const ta=secEl.querySelector("tr.beditor textarea");ta.focus();ta.setSelectionRange(9,12);return}
  if(act==="bsave"){const ed=b.closest("tr.beditor"),text=ed.querySelector("textarea").value;
    if(ed.dataset.first==="")edit("add_block",{header_ln:hln,text});else edit("replace_block",{header_ln:hln,first:+ed.dataset.first,text});return}
  if(act==="bcancel"){render();return}
  if(act==="bdel"){const bh=b.closest("tr.bhead"),bl=blkOf(+bh.dataset.first);
    const lines=bl.last>bl.first?`lines ${bl.first+1}–${bl.last+1}`:`line ${bl.first+1}`;
    if(confirm(`Delete the whole extension ${bl.name||""} (${bl.count} step${bl.count===1?"":"s"}, ${lines})?\n\nComments inside the block are deleted too; comments above it are kept.`))edit("delete_block",{header_ln:hln,first:bl.first});return}
  if(act==="reveal"){const sv=tr.querySelector(".sv");const shown=sv.textContent!=="••••••";
    sv.textContent=shown?"••••••":sv.dataset.v;b.textContent=shown?"show":"hide";return}
  if(act==="edit"){const e=findEntry(ln);
    editRow(tr,e,v=>edit("update_entry",{ln,...v}),()=>render(),secByHln(hln));return}
  if(act==="del"){const e=findEntry(ln);
    if(confirm(`Delete line ${ln+1}?\n\n${e.key} ${e.op} ${e.secret?"••••":e.value}`))edit("delete_entry",{ln});return}
  if(act==="insert"||act==="addentry"){
    const sec=secByHln(hln),nt=document.createElement("tr");
    if(act==="insert")tr.after(nt);else{S.collapsed.delete(String(hln));secEl.classList.remove("collapsed");secEl.querySelector("tbody").appendChild(nt)}
    const e=act==="insert"?findEntry(ln):null;
    if(e&&e.dp)nt.className="step";
    editRow(nt,e&&e.dp?{key:"same",op:"=>",value:"n,"}:{key:"",op:e?e.op:defaultOp(sec),value:""},
      v=>edit("add_entry",{header_ln:hln,after_ln:act==="insert"?ln:null,...v}),()=>nt.remove(),sec);return}
  if(act==="rename"){const s=secByHln(hln);
    const n=prompt("Section name:",s.name);if(n===null)return;
    const o=prompt('Options in parentheses — e.g. "!" for a template, "my-template" to inherit, "!,base" … (empty = none):',s.opts);if(o===null)return;
    edit("rename_section",{header_ln:hln,section:n,opts:o});return}
  if(act==="delsec"){const s=secByHln(hln);
    const ubl=(s.usedby||[]).filter(u=>!u.off);
    const ub=ubl.length?`\n\n⚠ Still used by ${ubl.length} place(s):\n`+ubl.slice(0,8).map(u=>`  • ${u.file} line ${u.ln+1}: ${u.where}`).join("\n")+"\nThose references will point nowhere afterwards.":"";
    if(confirm(`Delete section [${s.name}] and its ${s.entries.length} line(s)?\n\nComments above the header and any #include lines are kept.${ub}`))edit("delete_section",{header_ln:hln});return}
});

function groupAction(btn){
  const gr=btn.closest(".grp"),ep=+gr.dataset.ep,g=S.data.groups.find(x=>x.endpoint===ep);if(!g)return;
  if(btn.dataset.gact==="delete"){
    const secs=g.members.map(m=>S.data.sections.find(x=>x.header_ln===m.hln));
    const parts=g.members.map(m=>`  • ${m.type} [${m.name}] (line ${m.hln+1})${m.shared?" — shared, kept":""}`).join("\n");
    const own=new Set(g.members.map(m=>m.hln));
    const ext=[];for(const sc of secs)for(const u of (sc.usedby||[]).filter(u=>!u.off)){
      const inside=u.file===S.file&&S.data.sections.some(x=>own.has(x.header_ln)&&u.ln>=x.header_ln&&u.ln<=x.last_own_ln);if(!inside)ext.push(u)}
    const warn=ext.length?`\n\n⚠ Still referenced from outside this ${g.kind}:\n`+ext.slice(0,8).map(u=>`  • ${u.file} line ${u.ln+1}: ${u.where}`).join("\n"):"";
    if(confirm(`Delete ${g.kind} ${g.name} completely?\n\n${parts}\n\nA comment heading directly above it (e.g. ";Extensions ${g.name} ===") is removed too.${warn}`))
      edit("delete_group",{endpoint:ep});
    return;
  }
  // clone
  const box=gr.querySelector(".gclone");
  if(box.innerHTML){box.innerHTML="";return}
  box.innerHTML=`<div class="panel"><h3>Clone phone ${esc(g.name)}</h3>
   <p class="note">Creates the same endpoint, auth and AOR sections under a new number, right after phone ${esc(g.name)}. Templates and all other settings are copied.</p>
   <div class="clonegrid"><label>New extension<input class="mono" id="cl_name" placeholder="e.g. 31"></label>
    <label>Caller ID<input class="mono" id="cl_cid" placeholder="filled in automatically"></label>
    <label>Password for the new phone<input class="mono" id="cl_pw" placeholder="required" autocomplete="new-password"></label></div>
   <textarea id="cl_text" rows="11" spellcheck="false" style="width:100%;font:12.5px/1.5 ui-monospace,Menlo,Consolas,monospace" placeholder="Type the new extension number above to see the sections that will be added."></textarea>
   <div class="bbar" style="display:flex;gap:8px;margin-top:6px;align-items:center"><button class="primary" id="cl_go">Create phone</button><button id="cl_cancel">Cancel</button>
   <span class="note">You can still edit the text before creating it. Afterwards: Apply → pjsip reload.</span></div></div>`;
  const nm=$("#cl_name"),cid=$("#cl_cid"),pw=$("#cl_pw"),ta=$("#cl_text");let cidT=false,taT=false,after=null,tmr=null;
  const prev=async()=>{if(!nm.value.trim()){return}
    try{const r=await post("/api/clone_preview",{name:S.file,endpoint:ep,new_name:nm.value.trim(),callerid:cidT?cid.value:"",password:pw.value});
      if(!taT)ta.value=r.text;if(!cidT)cid.value=r.callerid;after=r.after}catch(e){toast(e.message,"err")}};
  const deb=()=>{clearTimeout(tmr);tmr=setTimeout(prev,350)};
  nm.oninput=deb;pw.oninput=deb;cid.oninput=()=>{cidT=true;deb()};ta.oninput=()=>{taT=true};
  $("#cl_cancel").onclick=()=>{box.innerHTML=""};
  $("#cl_go").onclick=async()=>{if(!nm.value.trim())return toast("Enter the new extension number","err");
    if(!pw.value.trim()&&!taT)return toast("Enter a password for the new phone","err");
    if(after===null)await prev();if(after===null)return;
    edit("add_text",{after,text:ta.value});};
  nm.focus();
}

$("#addsec").onclick=()=>{
  const p=$("#newsec");if(!p)return;
  p.classList.toggle("hidden");if(p.classList.contains("hidden"))return;
  p.innerHTML=`<h3>New section (appended at the end of ${esc(S.file)})</h3>
   <div class="grid2"><input class="mono" id="ns_name" placeholder="name, e.g. 24"><input class="mono" id="ns_opts" placeholder='options, e.g. ! or endpoint-template (optional)'></div>
   <p class="note">One <span class="mono">key = value</span> (or <span class="mono">key =&gt; value</span>) per line. Lines starting with ; are kept as comments.</p>
   <textarea class="mono" id="ns_body" rows="7" style="width:100%" placeholder="type = endpoint&#10;context = from-internal&#10;aors = 24"></textarea>
   <div style="margin-top:8px;display:flex;gap:8px"><button class="primary" id="ns_save">Create section</button><button id="ns_cancel">Cancel</button></div>`;
  $("#ns_name").focus();
  $("#ns_cancel").onclick=()=>p.classList.add("hidden");
  $("#ns_save").onclick=()=>edit("add_section",{section:$("#ns_name").value,opts:$("#ns_opts").value,body:$("#ns_body").value});
};
$("#collapseall").onclick=()=>{
  const keys=[...document.querySelectorAll(".sec")].map(e=>e.dataset.key);
  const all=keys.every(k=>S.collapsed.has(k));
  keys.forEach(k=>all?S.collapsed.delete(k):S.collapsed.add(k));render();
};
$("#search").oninput=e=>{S.search=e.target.value;render()};
$("#typefilter").onchange=e=>{S.type=e.target.value;render()};
$("#filefilter").oninput=renderFiles;
$("#gsform").onsubmit=ev=>{ev.preventDefault();const v=$("#gsearch").value;if(v.trim())openGSearch(v)};

// ---------- raw view ----------
async function renderRaw(c){
  let r;try{r=await api("/api/raw?name="+encodeURIComponent(S.file))}catch(e){return toast(e.message,"err")}
  c.innerHTML=`${RO?"":'<div class="warnbox">Raw edit replaces the whole file. A backup is taken first; the save is refused if the file changed on disk meanwhile.</div>'}
    <textarea class="raw" id="rawtext" spellcheck="false" ${RO?"readonly":""}></textarea>
    ${RO?"":'<div><button class="primary" id="rawsave">Save file</button> <button id="rawreset">Discard changes</button></div>'}`;
  $("#rawtext").value=r.text;
  if(RO)return;
  $("#rawreset").onclick=()=>renderRaw(c);
  $("#rawsave").onclick=async()=>{
    try{S.data=await post("/api/raw",{name:S.file,sha:r.sha,text:$("#rawtext").value});loadFiles();toast("Saved — previous version backed up");setView("struct")}
    catch(e){toast(e.status===409?"File changed on disk — reload before saving.":e.message,"err")}
  };
}

// ---------- backups view ----------
async function renderBackups(c){
  let list;try{list=await api("/api/backups?name="+encodeURIComponent(S.file))}catch(e){return toast(e.message,"err")}
  c.innerHTML=`<div class="panel"><h3>Backups of ${esc(S.file)}</h3>
   <p class="note mono">${esc(S.info.backupdir)}</p>
   ${list.length?`<table><tbody>${list.map(b=>`<tr><td class="mono">${esc(b.time)}</td><td class="mono">${(b.size/1024).toFixed(1)}k</td>
     <td class="a">${RO?"":`<button data-restore="${esc(b.id)}">Restore</button>`}</td></tr>`).join("")}</tbody></table>`
     :'<div class="empty">No backups yet — one is created automatically before every save.</div>'}</div>`;
  c.querySelectorAll("[data-restore]").forEach(b=>b.onclick=async()=>{
    if(!confirm("Restore this version? The current file is backed up first."))return;
    try{S.data=await post("/api/restore",{name:S.file,id:b.dataset.restore});loadFiles();toast("Restored");setView("struct")}
    catch(e){toast(e.message,"err")}
  });
}

function render(){
  const c=$("#content"),has=!!S.file;
  $("#navstatus").classList.toggle("active",S.mode==="status");
  $("#navchecks").classList.toggle("active",S.mode==="checks");
  $("#navcalls").classList.toggle("active",S.mode==="calls");
  $("#navnet").classList.toggle("active",S.mode==="network");
  if(S.mode==="gsearch"){
    $("#title").textContent="Search all files";
    ["#viewseg","#search","#collapseall","#addsec","#typefilter"].forEach(s=>$(s).classList.add("hidden"));
    return renderGSearch(c);
  }
  if(S.mode==="network"){
    $("#title").textContent="Network";
    ["#viewseg","#search","#collapseall","#addsec","#typefilter"].forEach(s=>$(s).classList.add("hidden"));
    return renderNet(c);
  }
  if(S.mode==="calls"){
    $("#title").textContent="Calls";
    ["#viewseg","#search","#collapseall","#addsec","#typefilter"].forEach(s=>$(s).classList.add("hidden"));
    return renderCalls(c);
  }
  if(S.mode==="checks"){
    $("#title").textContent="Checks";
    ["#viewseg","#search","#collapseall","#addsec","#typefilter"].forEach(s=>$(s).classList.add("hidden"));
    return renderChecks(c);
  }
  if(S.mode==="status"){
    $("#title").textContent="Live status";
    ["#viewseg","#search","#collapseall","#addsec","#typefilter"].forEach(s=>$(s).classList.add("hidden"));
    return renderStatus(c);
  }
  $("#title").textContent=has?S.file:"Select a file";
  $("#viewseg").classList.toggle("hidden",!has);
  const st=has&&S.view==="struct";
  ["#search","#collapseall"].forEach(s=>$(s).classList.toggle("hidden",!st));
  $("#addsec").classList.toggle("hidden",!st||RO);
  if(!st)$("#typefilter").classList.add("hidden");
  if(!has)return;
  if(S.view==="raw")return renderRaw(c);
  if(S.view==="backups")return renderBackups(c);
  renderStruct(c);
}

$("#reloadbtn").onclick=async()=>{
  const t=$("#reloadsel").value;if(!t)return toast("Choose what to apply first","err");
  const cmd=S.info.reload[t];
  if(!confirm(`Run on the live Asterisk:\n\n  asterisk -rx "${cmd}"\n\nThis activates saved changes. Continue?`))return;
  try{const r=await post("/api/reload",{target:t});
    const c=$("#content"),p=document.createElement("div");p.className="panel";
    p.innerHTML=`<h3>${esc(r.command)} — exit code ${r.rc}</h3><pre class="out">${esc(r.output||"(no output)")}</pre>`;
    c.prepend(p);c.parentElement.scrollTop=0;toast(r.rc===0?"Command ran":"Command returned an error",r.rc===0?"ok":"err")}
  catch(e){toast(e.message,"err")}
};

// ---------- network diagram (built only from the configuration files) ----------
async function openNet(){
  S.mode="network";S.file=null;stopAuto();location.hash="network";renderFiles();S.topo=null;render();
  try{S.topo=await api("/api/topology")}catch(e){return toast(e.message,"err")}
  render();
}
const NET_CSS=`
text{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;fill:var(--text,#1d2430)}
.zone{fill:var(--bg,#f6f7f9);stroke:var(--line,#d9dde3);stroke-width:1.2}
.zone.lan{fill:var(--ok-bg,#e8f6ee)}.zone.wan{fill:var(--warn-bg,#fff6e0)}
.ztitle{font-size:15px;font-weight:700}.zsub{font-size:12px;fill:var(--muted,#667085)}
.card{fill:var(--panel,#ffffff);stroke:var(--line,#c9cfd8);stroke-width:1.2}
.pbx{fill:var(--panel,#ffffff);stroke:var(--accent,#2f6fdf);stroke-width:2.2}
.pbxhead{fill:var(--accent,#2f6fdf)}.pbxt{fill:#fff;font-size:16px;font-weight:700}.pbxs{fill:#fff;font-size:12px;opacity:.9}
.h{font-size:14px;font-weight:700}.t{font-size:12px}.m{font-size:12px;fill:var(--muted,#667085)}
.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px}
.port{fill:var(--accent-bg,#eaf1fd);stroke-width:1.6}.port.unused{fill:var(--bg,#f2f3f5);stroke-dasharray:4 3}
.port.missing{fill:var(--bad-bg,#fde8e8);stroke:var(--danger,#d23b3b)!important}
.badge{font-size:10.5px;font-weight:700;fill:#fff}
.link{fill:none;stroke-width:2.4;opacity:.85}.link.reg{stroke-dasharray:6 4;stroke-width:1.8}
.nat{stroke:var(--muted,#98a2b3);stroke-width:1.5;stroke-dasharray:8 5}
.ok{fill:var(--ok-fg,#167a46)}.bad{fill:var(--danger,#d23b3b)}.unk{fill:var(--muted,#667085)}
[data-jf]{cursor:pointer}[data-jf]:hover .card,[data-jf]:hover .port{stroke:var(--accent,#2f6fdf)}
svg.focus .nd,svg.focus .link{opacity:.18}svg.focus .on{opacity:1!important}
.legend{font-size:12px}.bgr{fill:var(--panel,#ffffff)}`;
const PCOL={udp:"#2f7de1",tcp:"#1a9a63",tls:"#9b51e0",ws:"#e07b18",wss:"#d0461f"};
function pcol(p){return PCOL[(p||"").toLowerCase()]||"#7a8494"}
function trunc(s,n){s=String(s??"");return s.length>n?s.slice(0,n-1)+"…":s}
function svgT(x,y,txt,cls,n,full){const t=String(txt??"");return `<text x="${x}" y="${y}" class="${cls}">${full||t.length>n?`<title>${esc(full||t)}</title>`:""}${esc(n?trunc(t,n):t)}</text>`}
function uri(u){return u?`${u.host}${u.port?":"+u.port:""}${u.transport?"/"+u.transport:""}`:""}

function netModel(T){
  const tmap=Object.fromEntries(T.transports.map(t=>[t.name,t]));
  const L=[],R=[],ports={};
  function port(side,name){
    const key=side+":"+(name||"(default)");
    if(!ports[key]){const t=tmap[name];
      ports[key]={key,side,name:name||"(default)",t,missing:!t,users:[],
        proto:t?t.protocol:"",label:t?`${t.protocol.toUpperCase()} :${t.port}`:(name?"not defined":"no transport set")};
      (side==="L"?L:R).push(ports[key])}
    return ports[key];
  }
  const links=[];
  T.phones.forEach((p,i)=>{const pt=port("L",p.transport);pt.users.push(i);links.push({a:"ph:"+p.name,b:pt.key,proto:pt.proto,side:"L",i})});
  T.trunks.forEach((t,i)=>{const pt=port("R",t.transport);pt.users.push(i);links.push({a:"tr:"+t.name,b:pt.key,proto:pt.proto,side:"R",i});
    if(t.reg_transport&&t.reg_transport!==t.transport&&!t.reg_incomplete){const p2=port("R",t.reg_transport);p2.users.push(i);links.push({a:"tr:"+t.name,b:p2.key,proto:p2.proto,side:"R",i,reg:true})}});
  for(const t of T.transports){if(t.used_by.length)continue;port(t.ext_sig?"R":"L",t.name)}
  return {L,R,ports,links};
}
function trunkLines(t,T){
  const out=[],ip=[];
  const rem=t.contacts.map(uri).join(", ");
  if(rem)out.push(["t","Remote SBC",rem]);
  const px=uri(t.outbound_proxy);if(px&&px!==rem)out.push(["t","Outbound proxy",px]);
  if(t.server_uri)out.push(["t","Registrar",uri(t.server_uri)]);
  if(t.contact_user||t.client_uri)out.push(["m","Line / user",t.contact_user||t.client_uri]);
  if(t.from_domain)out.push(["m","Domain",t.from_domain]);
  if(t.match.length)out.push(["t","Identified by",t.match.join(", ")]);
  for(const h of t.match_header){const m=h.match(/^\s*([\w-]+)\s*:\s*\/(.*)\/\s*$/);
    out.push(["t","Header match",m?`${m[1]} contains ${m[2].replace(/\\/g,"")}`:h])}
  for(const c of t.acl_checks){
    ip.push(c.allowed===true?["ok","ACL ✓",`${c.host} allowed`]:c.allowed===false?["bad","ACL ✗",`${c.host} DENIED`]:["unk","ACL ?",`${c.host} (name)`])}
  out.push(...ip);
  out.push(["m","Codecs",t.codecs.join(", ")||"(Asterisk default)"]);
  out.push(["t","Calls in to",t.context?`context ${t.context}`:"no context set"]);
  out.push(["t","Dial prefix",t.prefixes.length?t.prefixes.map(x=>x.prefix).join(" ")+"  ("+t.prefixes.map(x=>x.pattern).join(", ")+")":"no prefix found in dialplan"]);
  return out;
}
function netSVG(T){
  const M=netModel(T),W=1400;
  const cw=340,LX=36,RX=1024,PX=470,PW=460,PH_=88,ph=18,gap=14,top=74;
  // card heights
  const compact=T.phones.length>8;
  const ph_h=T.phones.map(p=>compact?48:PH_);
  const tlines=T.trunks.map(t=>trunkLines(t,T));
  const tr_h=tlines.map(l=>40+l.length*ph+10);
  const gL=compact?8:gap,leftH=ph_h.reduce((a,b)=>a+b+gL,0)-gL, rightH=tr_h.reduce((a,b)=>a+b+gap,0)-gap;
  const np=Math.max(M.L.length,M.R.length,1),head=116,foot=96,pspace=56;
  const pbxH=head+np*pspace+foot;
  const H=Math.max(leftH,rightH,pbxH,260)+top+80;
  const midY=top+(H-top-80)/2;
  let y=midY-leftH/2;const phY=ph_h.map(h=>{const v=y;y+=h+gL;return v});
  y=midY-rightH/2;const trY=tr_h.map(h=>{const v=y;y+=h+gap;return v});
  const PY=midY-pbxH/2;
  // order ports by the mean y of their users to avoid crossing lines
  const avg=(pt,ys,hs)=>pt.users.length?pt.users.reduce((a,i)=>a+ys[i]+hs[i]/2,0)/pt.users.length:1e9;
  M.L.sort((a,b)=>avg(a,phY,ph_h)-avg(b,phY,ph_h));M.R.sort((a,b)=>avg(a,trY,tr_h)-avg(b,trY,tr_h));
  const portW=176,portH=42;
  const py0=PY+head+(np*pspace-0)/2;
  const place=(arr,x)=>arr.forEach((p,i)=>{p.x=x;p.y=PY+head+(np-arr.length)*pspace/2+i*pspace+(pspace-portH)/2;p.cy=p.y+portH/2});
  place(M.L,PX+14);place(M.R,PX+PW-14-portW);
  let o=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" id="netsvg"><style>${NET_CSS}</style>`;
  o+=`<rect class="bgr" x="0" y="0" width="${W}" height="${H}"/>`;
  // zones
  const ln=T.host.local_nets.filter(n=>!n.startsWith("127."));
  o+=`<rect class="zone lan" x="16" y="16" width="380" height="${H-58}" rx="14"/>`+svgT(32,42,"Internal network","ztitle")+svgT(32,60,ln.length?"local_net "+ln.join(", "):"no local_net set","zsub",48);
  o+=`<rect class="zone" x="436" y="16" width="508" height="${H-58}" rx="14"/>`+svgT(452,42,"PBX host","ztitle")+svgT(452,60,T.host.addresses.length?"Public address "+T.host.addresses.join(", "):"no public address configured","zsub",70);
  o+=`<rect class="zone wan" x="1004" y="16" width="380" height="${H-58}" rx="14"/>`+svgT(1020,42,"Provider / Internet","ztitle")+svgT(1020,60,`${T.trunks.length} SIP trunk${T.trunks.length===1?"":"s"} (active files only)`,"zsub");
  // links (drawn first, below the boxes)
  for(const l of M.links){const pt=M.ports[l.b];
    let x1,y1,x2,y2;
    if(l.side==="L"){x1=LX+cw;y1=phY[l.i]+ph_h[l.i]/2;x2=pt.x;y2=pt.cy}
    else{x1=RX;y1=trY[l.i]+tr_h[l.i]/2+(l.reg?14:0);x2=pt.x+portW;y2=pt.cy}
    const dx=(x2-x1)/2,col=pt.missing?"#d23b3b":pcol(l.proto);
    o+=`<path class="link${l.reg?" reg":""}" data-a="${esc(l.a)}" data-b="${esc(l.b)}" stroke="${col}" d="M${x1} ${y1} C${x1+dx} ${y1}, ${x2-dx} ${y2}, ${x2} ${y2}"><title>${esc(l.a.slice(3))} → ${esc(pt.name)}${l.reg?" (REGISTER only)":""}</title></path>`;
    if(l.reg)o+=`<text class="m nd" data-n="${esc(l.a)}" x="${(x1+x2)/2}" y="${(y1+y2)/2-6}" text-anchor="middle">REGISTER</text>`;
  }
  // NAT boundary
  const nat=T.transports.some(t=>t.ext_sig||t.ext_media);
  if(nat){o+=`<line class="nat" x1="974" y1="30" x2="974" y2="${H-48}"/>`+(()=>{const lab=`NAT boundary · announced as ${[...new Set(T.transports.map(t=>t.ext_sig).filter(Boolean))].join(" / ")}`,len=lab.length*6.4;
    return `<rect class="bgr" x="958" y="${H/2-len/2-6}" width="22" height="${len+12}" rx="4"/><text class="m" transform="translate(973 ${H/2}) rotate(-90)" text-anchor="middle">${esc(lab)}</text>`})()}
  // phones
  T.phones.forEach((p,i)=>{const x=LX,y=phY[i],h=ph_h[i];
    o+=`<g class="nd" data-n="ph:${esc(p.name)}" data-jf="${esc(p.file)}" data-jl="${p.ln}"><rect class="card" x="${x}" y="${y}" width="${cw}" height="${h}" rx="${compact?8:10}"/>`;
    o+=`<rect x="${x}" y="${y}" width="6" height="${h}" rx="3" fill="${pcol(T.transports.find(t=>t.name===p.transport)?.protocol)}"/>`;
    o+=`<text x="${x+18}" y="${y+22}" class="h">☎ ${esc(p.name)}</text>`+svgT(x+18+String(p.name).length*9+26,y+22,p.callerid,"m",p.encryption?22:34,p.callerid);
    if(p.encryption)o+=`<rect x="${x+cw-96}" y="${y+9}" width="84" height="18" rx="9" fill="#9b51e0"/><text class="badge" x="${x+cw-54}" y="${y+22}" text-anchor="middle">SRTP ${esc(p.encryption)}</text>`;
    if(compact)o+=svgT(x+18,y+39,`${p.context||"(no context)"} · ${p.transport||"(default)"} · ${p.codecs.join(", ")||"default codecs"}`,"m",54,`${p.has_auth?"Registers with password":"No auth"} · context ${p.context} · transport ${p.transport} · codecs ${p.codecs.join(", ")}`)+`</g>`;
    else{o+=svgT(x+18,y+42,`${p.has_auth?"Registers with password":"No auth"}${p.max_contacts?` · max ${p.max_contacts} device${p.max_contacts==="1"?"":"s"}`:""}`,"t",50);
    o+=svgT(x+18,y+60,`context ${p.context||"(none)"} · transport ${p.transport||"(default)"}`,"t",50);
    o+=svgT(x+18,y+77,"Codecs "+(p.codecs.join(", ")||"(default)"),"m",52)+`</g>`;}
  });
  // trunks
  T.trunks.forEach((t,i)=>{const x=RX,y=trY[i],h=tr_h[i],reg=t.mode.startsWith("registration");
    o+=`<g class="nd" data-n="tr:${esc(t.name)}" data-jf="${esc(t.file)}" data-jl="${t.ln}"><rect class="card" x="${x}" y="${y}" width="${cw}" height="${h}" rx="10"/>`;
    o+=`<rect x="${x+cw-6}" y="${y}" width="6" height="${h}" rx="3" fill="${pcol(T.transports.find(z=>z.name===t.transport)?.protocol)}"/>`;
    o+=`<text x="${x+14}" y="${y+24}" class="h">⇄ ${esc(t.name)}</text>`;
    const bw=reg?96:66;o+=`<rect x="${x+cw-bw-16}" y="${y+10}" width="${bw}" height="19" rx="9.5" fill="${reg?"#2f6fdf":"#e07b18"}"/><text class="badge" x="${x+cw-bw/2-16}" y="${y+23}" text-anchor="middle">${reg?"REGISTRATION":"STATIC"}</text>`;
    tlines[i].forEach((l,k)=>{const yy=y+46+k*ph;
      o+=`<text x="${x+14}" y="${yy}" class="m">${esc(l[1])}</text>`;
      const cls=l[0]==="ok"?"t ok":l[0]==="bad"?"t bad":l[0]==="unk"?"t unk":l[0]==="m"?"t":"t";
      o+=svgT(x+112,yy,l[2],cls+(/\d+\.\d+\.\d+\.\d+|\//.test(l[2])?" mono":""),36)});
    o+=`</g>`;
  });
  // PBX box
  const tp=T.transports.length;
  o+=`<g class="nd" data-n="pbx"><rect class="pbx" x="${PX}" y="${PY}" width="${PW}" height="${pbxH}" rx="14"/>`;
  o+=`<path class="pbxhead" d="M${PX} ${PY+14} a14 14 0 0 1 14 -14 h${PW-28} a14 14 0 0 1 14 14 v42 h-${PW} z"/>`;
  o+=`<text class="pbxt" x="${PX+18}" y="${PY+26}">✱ Asterisk PBX</text><text class="pbxs" x="${PX+18}" y="${PY+45}">${esc(T.host.user_agent?"User-Agent “"+T.host.user_agent+"” · ":"")}chan_pjsip · ${tp} transport${tp===1?"":"s"}</text>`;
  o+=svgT(PX+18,PY+76,"Public "+(T.host.addresses.join(", ")||"—"),"t",62);
  o+=svgT(PX+18,PY+94,"Internal "+(T.host.local_nets.join(", ")||"—"),"t",62);
  o+=`<text class="m" x="${PX+18}" y="${PY+head-4}">Phones side</text><text class="m" x="${PX+PW-18}" y="${PY+head-4}" text-anchor="end">Trunk side</text></g>`;
  for(const p of [...M.L,...M.R]){const t=p.t,col=p.missing?"#d23b3b":pcol(p.proto),un=t&&!t.used_by.length;
    o+=`<g class="nd" data-n="${esc(p.key)}"${t?` data-jf="${esc(t.file)}" data-jl="${t.ln}"`:""}><rect class="port${un?" unused":""}${p.missing?" missing":""}" x="${p.x}" y="${p.y}" width="${portW}" height="${portH}" rx="7" stroke="${col}"/>`;
    o+=`<title>${esc(t?`${t.name}: ${t.protocol} bind ${t.bind}${t.ext_sig?" · external "+t.ext_sig:""}\nUsed by: ${t.used_by.join(", ")||"nothing"}`:p.name+" is referenced but no such transport exists in the loaded files")}</title>`;
    o+=`<text class="t" x="${p.x+10}" y="${p.y+17}" font-weight="700">${esc(trunc(p.name,22))}</text>`;
    o+=`<text class="t" x="${p.x+10}" y="${p.y+33}" fill="${col}">${esc(p.label)}${un?" · unused":""}</text></g>`;
  }
  const ga=T.global_acls.length?"Global ACL "+T.global_acls.join(", "):"No global ACL";
  const ctx=[...new Set(T.phones.map(p=>p.context).filter(Boolean))],ictx=[...new Set(T.trunks.map(t=>t.context).filter(Boolean))];
  const fy=PY+pbxH-foot+22;
  o+=svgT(PX+18,fy,ga,"t",64)+svgT(PX+18,fy+20,"Phones enter the dialplan in "+(ctx.join(", ")||"—"),"t",64)+svgT(PX+18,fy+40,"Trunks deliver calls to "+(ictx.join(", ")||"—"),"t",64);
  o+=svgT(PX+18,fy+60,"Outbound prefixes "+(T.trunks.flatMap(t=>t.prefixes.map(x=>x.prefix)).join(" ")||"—"),"t",64);
  // legend
  const ly=H-16;let lx=36;
  o+=`<g class="legend">`;
  for(const [k,c] of Object.entries(PCOL)){if(!T.transports.some(t=>t.protocol===k))continue;
    o+=`<line x1="${lx}" y1="${ly-4}" x2="${lx+26}" y2="${ly-4}" stroke="${c}" stroke-width="3"/><text x="${lx+32}" y="${ly}" class="m">${k.toUpperCase()}</text>`;lx+=80}
  if(M.links.some(l=>l.reg)){o+=`<line x1="${lx}" y1="${ly-4}" x2="${lx+26}" y2="${ly-4}" stroke="#7a8494" stroke-width="2" stroke-dasharray="6 4"/><text x="${lx+32}" y="${ly}" class="m">registration only</text>`;lx+=150}
  o+=`<text x="${W-24}" y="${ly}" class="m" text-anchor="end">Generated from the configuration files only (no live data) · ${esc(T.at)}</text></g></svg>`;
  return o;
}
function netNotes(T){
  const n=[];
  const tmap=Object.fromEntries(T.transports.map(t=>[t.name,t]));
  for(const x of [...T.phones,...T.trunks]){
    if(!x.transport)n.push(["bad",`${x.name} has no transport= set; Asterisk then picks the first suitable transport by itself.`,x]);
    else if(!tmap[x.transport])n.push(["bad",`${x.name} uses transport ${x.transport}, which does not exist in the loaded files.`,x]);}
  for(const t of T.trunks){
    for(const c of t.acl_checks)if(c.allowed===false)n.push(["bad",`${t.name}: ${c.host} is denied by the ACL (${[...t.acl,...T.global_acls].join(", ")}) — calls from it would be rejected.`,t]);
    for(const c of t.acl_checks)if(c.allowed===null&&T.global_acls.length)n.push(["",`${t.name}: ${c.host} is a host name, so the ACL check cannot be done from the files (the IP addresses it resolves to must be permitted).`,t]);
    if(!t.prefixes.length)n.push(["",`${t.name}: no dialplan pattern that routes outgoing calls to this trunk was found.`,t]);
    if(t.reg_incomplete)n.push(["bad",`${t.name} has a type=registration section without server_uri; Asterisk rejects it at load time, so the trunk works as a static trunk.`,t]);
    if(t.reg_transport&&t.reg_transport!==t.transport&&!t.reg_incomplete)n.push(["",`${t.name} registers over ${t.reg_transport} but sends calls over ${t.transport}.`,t]);}
  for(const t of T.transports)if(!t.used_by.length)n.push(["",`Transport ${t.name} (${t.protocol} ${t.bind}) is defined but nothing uses it in the active files.`,t]);
  return n;
}
function renderNet(c){
  const T=S.topo;if(!T){c.innerHTML='<div class="empty">Reading the configuration…</div>';return}
  const notes=netNotes(T);
  const un=T.transports.filter(t=>!t.used_by.length).length;
  c.innerHTML=`<div class="netbar"><span class="chip">${T.phones.length} phones</span><span class="chip">${T.trunks.length} trunks</span>
    <span class="chip">${T.transports.length} transports${un?` (${un} unused)`:""}</span>
    <span class="spacer"></span><button id="netsvgdl">Export SVG</button><button id="netpngdl">Export PNG</button><button id="netrefresh">Refresh</button></div>
    <div class="netwrap">${netSVG(T)}</div>
    <p class="note">Built only from the files Asterisk loads: ${T.sources.map(f=>`<span class="mono">${esc(f)}</span>`).join(", ")}.
    ${T.inactive.length?`Not shown, because they are not loaded: ${T.inactive.map(f=>`<span class="mono">${esc(f)}</span>`).join(", ")}.`:""}
    Phones register dynamically, so their IP addresses are not in the files. Hover a box to highlight its connections; click it to open the section it comes from.</p>
    ${notes.length?`<div class="panel"><h3>Observations from the diagram (${notes.length})</h3><ul class="netnotes">${notes.map(x=>`<li class="${x[0]}"><a href="#" data-jf="${esc(x[2].file)}" data-jl="${x[2].ln}">${esc(x[1])}</a></li>`).join("")}</ul></div>`:""}
    ${T.acls.map(a=>`<div class="panel"><h3>ACL ${esc(a.name)} <a href="#" class="m" data-jf="${esc(a.file)}" data-jl="${a.ln}">${esc(a.file)}</a></h3>
      <p class="note">Rules are checked in order; the <b>last</b> rule that matches an address decides. ${T.global_acls.includes(a.name)?"Applied to every incoming SIP request (global [acl] section in pjsip.conf).":"Not applied globally."}</p>
      <table class="acl"><tr><th>#</th><th>Rule</th><th>Network</th><th>Comment</th></tr>${a.rules.map((r,i)=>`<tr><td>${i+1}</td><td class="${r.action==="permit"?"ok":"bad"}">${r.action}</td><td class="mono">${esc(r.net)}</td><td>${esc(r.comment)}</td></tr>`).join("")}</table></div>`).join("")}`;
  const svg=$("#netsvg");
  svg.addEventListener("mouseover",ev=>{const g=ev.target.closest("[data-n]");if(!g||g.dataset.n==="pbx")return clearHl();
    const k=g.dataset.n;clearHl();svg.classList.add("focus");g.classList.add("on");
    svg.querySelectorAll(".link").forEach(l=>{if(l.dataset.a===k||l.dataset.b===k){l.classList.add("on");
      const o=l.dataset.a===k?l.dataset.b:l.dataset.a;svg.querySelectorAll(`[data-n="${CSS.escape(o)}"]`).forEach(e=>e.classList.add("on"))}});
    svg.querySelectorAll(`text[data-n="${CSS.escape(k)}"]`).forEach(e=>e.classList.add("on"));
    svg.querySelector('[data-n="pbx"]').classList.add("on")});
  svg.addEventListener("mouseleave",clearHl);
  function clearHl(){svg.classList.remove("focus");svg.querySelectorAll(".on").forEach(e=>e.classList.remove("on"))}
  const stamp=()=>T.at.replace(/[: ]/g,"-");
  $("#netsvgdl").onclick=()=>netDownload(new Blob([netStandalone()],{type:"image/svg+xml"}),`asterisk-network-${stamp()}.svg`);
  $("#netpngdl").onclick=()=>{const img=new Image(),vb=svg.viewBox.baseVal,sc=2;
    img.onload=()=>{const cv=document.createElement("canvas");cv.width=vb.width*sc;cv.height=vb.height*sc;const x=cv.getContext("2d");x.scale(sc,sc);x.drawImage(img,0,0);
      cv.toBlob(b=>netDownload(b,`asterisk-network-${stamp()}.png`),"image/png")};
    img.src="data:image/svg+xml;charset=utf-8,"+encodeURIComponent(netStandalone())};
  $("#netrefresh").onclick=openNet;
}
function netStandalone(){
  // exported file: light colours (CSS variables of the page are not available outside it)
  const s=$("#netsvg").cloneNode(true);s.classList.remove("focus");s.querySelectorAll(".on").forEach(e=>e.classList.remove("on"));
  s.querySelectorAll("[data-jf]").forEach(e=>{e.removeAttribute("data-jf");e.removeAttribute("data-jl")});
  s.setAttribute("width",s.viewBox.baseVal.width);s.setAttribute("height",s.viewBox.baseVal.height);
  return '<?xml version="1.0" encoding="UTF-8"?>\n'+new XMLSerializer().serializeToString(s).replace(/var\(--[\w-]+,\s*([^)]+)\)/g,"$1");
}
function netDownload(blob,name){const a=document.createElement("a");a.href=URL.createObjectURL(blob);a.download=name;document.body.appendChild(a);a.click();
  setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove()},500)}

// ---------- global search ----------
function loadGsOpts(){try{return JSON.parse(localStorage.getItem("astgui.gs")||"{}")}catch(e){return {}}}
function saveGsOpts(o){try{localStorage.setItem("astgui.gs",JSON.stringify(o))}catch(e){}}
async function openGSearch(q){
  S.mode="gsearch";S.file=null;stopAuto();location.hash="search";renderFiles();
  const o=loadGsOpts();S.gs=S.gs||{q:"",comments:!!o.comments,case:!!o.case,regex:!!o.regex,res:null};
  if(q!==undefined)S.gs.q=q;
  render();
  if(S.gs.q.trim())runGSearch();
}
async function runGSearch(){
  const G=S.gs;saveGsOpts({comments:G.comments,case:G.case,regex:G.regex});
  if(!G.q.trim()){G.res=null;G.err="";render();return}
  G.busy=true;G.err="";renderGSearchResults();
  try{G.res=await api(`/api/search?q=${encodeURIComponent(G.q)}&comments=${G.comments?1:0}&case=${G.case?1:0}&regex=${G.regex?1:0}`)}
  catch(e){G.res=null;G.err=e.message}
  G.busy=false;renderGSearchResults();
}
function hlText(t,spans){
  let out="",p=0;for(const[a,b]of spans||[]){if(a<p)continue;out+=esc(t.slice(p,a))+`<mark class="gs">${esc(t.slice(a,b))}</mark>`;p=b}
  return out+esc(t.slice(p));
}
function renderGSearch(c){
  const G=S.gs;
  c.innerHTML=`<div class="gsbar"><input type="search" id="gsq" value="${esc(G.q)}" placeholder="Text to find in every .conf file…">
    <label title="Also find the text in ; comments and ;-- --; block comments"><input type="checkbox" id="gsc" ${G.comments?"checked":""}> Include commented lines</label>
    <label><input type="checkbox" id="gscase" ${G.case?"checked":""}> Match case</label>
    <label title="Python regular expression, e.g. WAN-(tcp|udp)-reg"><input type="checkbox" id="gsre" ${G.regex?"checked":""}> Regular expression</label>
    <button class="primary" id="gsgo">Search</button></div><div id="gsres"></div>`;
  const q=$("#gsq");q.focus();q.setSelectionRange(q.value.length,q.value.length);
  q.onkeydown=e=>{if(e.key==="Enter"){G.q=q.value;runGSearch()}};
  $("#gsgo").onclick=()=>{G.q=q.value;runGSearch()};
  for(const[id,k]of[["#gsc","comments"],["#gscase","case"],["#gsre","regex"]])$(id).onchange=e=>{G[k]=e.target.checked;G.q=q.value;runGSearch()};
  renderGSearchResults();
}
function renderGSearchResults(){
  const G=S.gs,box=$("#gsres");if(!box)return;
  if(G.busy){box.innerHTML='<div class="empty">Searching…</div>';return}
  if(G.err){box.innerHTML=`<div class="warnbox">${esc(G.err)}</div>`;return}
  const R=G.res;if(!R){box.innerHTML='<div class="empty">Type a text and press Enter. All .conf files are searched, including customs/.</div>';return}
  const nC=R.files.reduce((n,f)=>n+f.hits.filter(h=>h.comment).length,0);
  let h=`<p class="note"><b>${R.total}</b> matching line${R.total===1?"":"s"} in <b>${R.files.length}</b> of ${R.searched} files${R.comments?` (${nC} of them only in comments)`:" · commented lines excluded"}${R.truncated?" · <b>stopped after "+R.total+" lines</b> – make the search more precise":""}. Passwords are never searched or shown. Click a line to open it.</p>`;
  if(!R.files.length)h+='<div class="empty">Nothing found.</div>';
  for(const f of R.files){
    const nl=f.loaded===false?`<span class="st st-warn" title="This file is not included from pjsip.conf / extensions.conf, so Asterisk does not load it">not loaded</span>`:"";
    h+=`<details class="gsfile panel" open><summary><span class="mono">${esc(f.name)}</span><span class="cnt">${f.hits.length} line${f.hits.length===1?"":"s"}</span>${nl}<span class="spacer"></span><button class="link" data-open="${esc(f.name)}">open file</button></summary>
      <table class="gs"><tbody>${f.hits.map(x=>`<tr class="${x.comment?"cm":""}" data-gsf="${esc(f.name)}" data-gsl="${x.ln}" title="${x.comment?"Found in a comment – Asterisk ignores this text":""}"><td class="ln">${x.ln+1}</td><td class="tx mono">${hlText(x.text,x.spans)}</td></tr>`).join("")}</tbody></table></details>`;
  }
  box.innerHTML=h;
}
async function openRawAt(file,ln){
  if(S.mode!=="file"||S.file!==file)await openFile(file);
  setView("raw");
  for(let i=0;i<40&&!$("#rawtext")?.value;i++)await new Promise(r=>setTimeout(r,50));
  const ta=$("#rawtext");if(!ta)return;
  const lines=ta.value.split("\n");let a=0;for(let i=0;i<ln&&i<lines.length;i++)a+=lines[i].length+1;
  ta.focus();ta.setSelectionRange(a,a+(lines[ln]||"").length);
  const lh=parseFloat(getComputedStyle(ta).lineHeight)||18;ta.scrollTop=Math.max(0,ln*lh-ta.clientHeight/3);
}
// ---------- live status ----------
// ---------- calls ----------
async function openCalls(){
  S.mode="calls";S.file=null;stopAuto();location.hash="calls";renderFiles();
  try{S.cinfo=await api("/api/calls")}catch(e){return toast(e.message,"err")}
  const I=S.cinfo,ph=I.phones.map(p=>p.name);
  S.cf=S.cf||{mode:"ring",phone:ph.includes("23")?"23":ph[0]||"",sendas:ph.includes("23")?"23":ph[0]||"",
    prefix:(I.prefixes[0]||{}).prefix||"",number:"",app:"playback",sound:I.sounds.includes("demo-congrats")?"demo-congrats":(I.sounds.includes("tt-monkeys")?"tt-monkeys":"")};
  render();
  if(S.ctimer)clearInterval(S.ctimer);
  pollCalls();S.ctimer=setInterval(()=>{if(S.mode!=="calls"){clearInterval(S.ctimer);S.ctimer=null;return}pollCalls()},2000);
}
function phoneOpt(p,sel){return `<option value="${esc(p.name)}"${p.name===sel?" selected":""}>${esc(p.name)}${p.callerid?" — "+esc(p.callerid):""}</option>`}
function renderCalls(c){
  const I=S.cinfo,F=S.cf;if(!I){c.innerHTML='<div class="empty">Loading…</div>';return}
  const ro=I.readonly,auto=F.mode==="auto";
  const pfx=`<option value=""${F.prefix===""?" selected":""}${auto?" disabled":""}>no prefix — internal number or as typed</option>`+I.prefixes.map(x=>`<option value="${esc(x.prefix)}"${x.prefix===F.prefix?" selected":""}>${esc(x.prefix)} · ${esc(x.trunk||"trunk ?")} (${esc(x.pattern)})</option>`).join("");
  const warn=[];
  if(!I.asterisk)warn.push("The asterisk program was not found on this machine, so no call can be started.");
  if(I.originate_module===false)warn.push("res_clioriginate.so is not loaded in Asterisk: calls cannot be started from the CLI.");
  if(auto&&!I.cli_as)warn.push("There is no [cli-as] context in the dialplan, so an automatic call would have no caller ID — most networks reject such calls.");
  c.innerHTML=`<div class="dangerbox"><b>⚠ These are real calls.</b> A call started here goes through the running Asterisk and, with a trunk prefix, out to the live network — exactly as if it had been dialled on a phone. Every call is shown and confirmed before it starts, and can be hung up below.</div>
  ${ro?'<div class="warnbox">Read-only mode: you can see active calls, but not start or hang up calls.</div>':""}
  ${warn.map(w=>`<div class="warnbox">${esc(w)}</div>`).join("")}
  <div class="panel"><h3>Place a call</h3>
   <div class="seg" id="cmode"><button data-cm="ring" class="${!auto?"on":""}">☎ Ring a phone, then dial</button><button data-cm="auto" class="${auto?"on":""}">⚙ Automatic test call (no phone)</button></div>
   <p class="note" style="margin:8px 0 0">${auto?
     "Asterisk places the call itself through the chosen trunk, with the caller ID of the extension you pick (through your <span class=\"mono\">[cli-as]</span> helper). When the called party answers, they hear the sound file — the call ends when the file ends — or their own voice (Echo), until someone hangs up.":
     "Asterisk first rings the phone you choose (e.g. your softphone). When you answer, it dials the number in that phone's dialplan context — as if you had dialled it on the phone. The phone must be registered."}</p>
   <div class="callgrid">
    ${auto?`<label>Call as (caller ID of)<select id="c_sendas">${I.phones.map(p=>phoneOpt(p,F.sendas)).join("")}</select></label>`:
           `<label>Phone that rings first<select id="c_phone">${I.phones.map(p=>phoneOpt(p,F.phone)).join("")}</select></label>`}
    <label>Trunk / prefix<select id="c_prefix">${pfx}</select></label>
    <label>Number to call<input class="mono" id="c_number" value="${esc(F.number)}" placeholder="${auto||F.prefix?"e.g. 0123456789":"e.g. 30 or 901"}" autocomplete="off"></label>
    ${auto?`<label>Called party hears<select id="c_app"><option value="playback"${F.app==="playback"?" selected":""}>a sound file (Playback)</option><option value="echo"${F.app==="echo"?" selected":""}>their own voice (Echo)</option></select></label>
      ${F.app==="playback"?`<label>Sound file<input class="mono" id="c_sound" list="dl-sounds" value="${esc(F.sound)}" placeholder="e.g. demo-congrats"></label><datalist id="dl-sounds">${I.sounds.slice(0,800).map(x=>`<option value="${esc(x)}">`).join("")}</datalist>`:""}`:""}
   </div>
   <div class="cmdprev"><span class="hint">Command that will run:</span><code id="c_cmd">—</code></div>
   <button class="go" id="c_go" ${ro||!I.asterisk?"disabled":""}>📞 Start call</button>
  </div>
  <div class="panel"><h3>Active calls <span class="hint" id="chanat" style="font-weight:400"></span></h3><div id="chanbody"><div class="note">Loading…</div></div></div>
  <div class="panel"><h3>Calls started from this page</h3><div id="clog">${logHTML()}</div></div>`;
  const upd=()=>{F.number=($("#c_number")||{}).value||"";const g=id=>{const e=$(id);return e?e.value:null};
    if(g("#c_phone")!==null)F.phone=g("#c_phone");if(g("#c_sendas")!==null)F.sendas=g("#c_sendas");
    F.prefix=g("#c_prefix");if(g("#c_app")!==null)F.app=g("#c_app");if(g("#c_sound")!==null)F.sound=g("#c_sound");prevCall()};
  c.querySelectorAll("#c_phone,#c_sendas,#c_prefix,#c_number,#c_sound").forEach(e=>{e.oninput=upd;e.onchange=upd});
  const ap=$("#c_app");if(ap)ap.onchange=()=>{F.app=ap.value;renderCalls(c)};
  c.querySelectorAll("[data-cm]").forEach(b=>b.onclick=()=>{F.mode=b.dataset.cm;if(F.mode==="auto"&&!F.prefix&&I.prefixes[0])F.prefix=I.prefixes[0].prefix;renderCalls(c)});
  $("#c_go").onclick=startCall;
  prevCall();if(S.lastChans)renderChannels(S.lastChans);
}
let prevT=null;
function callReq(){const F=S.cf;return {mode:F.mode,phone:F.phone,sendas:F.sendas,prefix:F.prefix,number:F.number,app:F.app,sound:F.sound}}
function prevCall(){clearTimeout(prevT);prevT=setTimeout(async()=>{const el=$("#c_cmd");if(!el)return;
  if(!S.cf.number){el.innerHTML='<span class="hint">enter a number</span>';S.cprev=null;return}
  try{const r=await post("/api/calls/preview",callReq());el.textContent=r.command;S.cprev=r}
  catch(e){el.innerHTML=`<span class="err">${esc(e.message)}</span>`;S.cprev=null}},200)}
async function startCall(){
  let r;try{r=await post("/api/calls/preview",callReq())}catch(e){return toast(e.message,"err")}
  if(!confirm(`Start this call now?\n\n${r.what}\n\n  asterisk -rx "${r.command}"\n\nThis is a real call through the running Asterisk${S.cf.prefix?" and the live network":""}.`))return;
  try{const e=await post("/api/calls/originate",callReq());S.cinfo.log.push(e);
    toast(e.rc===0&&!/error|unable|no such/i.test(e.output)?"Call started":"Asterisk reported a problem",e.rc===0&&!/error|unable|no such/i.test(e.output)?"ok":"err");
    const l=$("#clog");if(l)l.innerHTML=logHTML();setTimeout(pollCalls,600)}
  catch(e){toast(e.message,"err")}
}
function logHTML(){const L=(S.cinfo&&S.cinfo.log)||[];
  if(!L.length)return '<div class="note">No calls started yet. The list is kept while the tool runs.</div>';
  return `<table class="out"><tbody>${L.slice().reverse().map(e=>`<tr><td class="lbl">${esc(e.at)}</td><td>${esc(e.what)}<div class="hint mono" style="font-size:11.5px">${esc(e.command)}</div>${e.output?`<div class="mono" style="font-size:11.5px;color:${e.rc===0?"var(--muted)":"var(--bad-fg)"}">${esc(e.output)}</div>`:""}</td></tr>`).join("")}</tbody></table>`}
function fmtDur(s){s=+s||0;return Math.floor(s/60)+":"+String(s%60).padStart(2,"0")}
async function pollCalls(){
  try{const r=await api("/api/calls/channels");S.lastChans=r;renderChannels(r)}
  catch(e){const b=$("#chanbody");if(b)b.innerHTML=`<div class="note">${esc(e.message)}</div>`}
}
function renderChannels(r){
  const b=$("#chanbody");if(!b)return;const at=$("#chanat");if(at)at.textContent=`· updated ${r.at}, every 2 s`;
  const L=r.channels.slice().sort((a,b)=>(a.bridge||"~").localeCompare(b.bridge||"~")||a.channel.localeCompare(b.channel));
  if(!L.length){b.innerHTML='<div class="note">No active calls.</div>';return}
  const ro=S.cinfo&&S.cinfo.readonly;
  b.innerHTML=`<table class="out calls"><thead><tr><th>Channel</th><th>State</th><th>Where</th><th>Doing</th><th>Caller ID</th><th>Time</th><th></th></tr></thead><tbody>${L.map(c=>`<tr>
    <td>${esc(c.channel)}${c.bridge?`<div class="hint" title="Legs with the same call number are connected to each other">call ${esc(c.bridge.slice(-4))}</div>`:""}</td>
    <td class="nw">${badge(c.state)}</td><td>${c.exten?esc(c.exten)+"@":""}${esc(c.context)}</td><td>${esc(c.app)}${c.data?"("+esc(c.data)+")":""}</td>
    <td class="nw">${esc(c.callerid)}</td><td class="nw">${fmtDur(c.duration)}</td>
    <td class="a">${ro?"":`<button class="danger" data-hang="${esc(c.channel)}">Hang up</button>`}</td></tr>`).join("")}</tbody></table>`;
  b.querySelectorAll("[data-hang]").forEach(x=>x.onclick=async()=>{
    if(!confirm(`Hang up ${x.dataset.hang}?`))return;
    try{await post("/api/calls/hangup",{channel:x.dataset.hang});toast("Hangup requested");setTimeout(pollCalls,400)}catch(e){toast(e.message,"err")}});
}
function openChecks(){S.mode="checks";S.file=null;stopAuto();location.hash="checks";renderFiles();S.probs=null;render()}
async function openStatus(){
  if(!S.cmds){try{S.cmds=await api("/api/commands")}catch(e){return toast(e.message,"err")}}
  S.mode="status";S.file=null;location.hash="status";renderFiles();render();
}
function stopAuto(){if(S.auto){clearInterval(S.auto);S.auto=null}}
document.addEventListener("keydown",ev=>{
  if(ev.key==="Enter"&&(ev.ctrlKey||ev.metaKey)&&ev.target.closest&&ev.target.closest("tr.beditor")){ev.preventDefault();ev.target.closest("tr.beditor").querySelector('[data-act="bsave"]').click();return}
  if(ev.key==="Escape"&&ev.target.closest&&ev.target.closest("tr.beditor")){render();return}
  if(ev.key!=="Enter")return;const t=ev.target;
  if(t.dataset&&t.dataset.paramFor)document.querySelector(`[data-run="${t.dataset.paramFor}"]`).click();
  else if(t.id==="customcmd")document.querySelector("[data-run-custom]").click();
});
function cmdHTML(x){
  if(x.param)return `<div class="paramrow"><input class="mono" data-param-for="${esc(x.id)}" list="dl-${esc(x.param)}" placeholder="name…"><button data-run="${esc(x.id)}">${esc(x.label)}</button></div><span class="paramhelp">${esc(x.help)}</span>`;
  const on=S.last&&S.last.id===x.id?" on":"";
  return `<button class="cmd${on}" data-run="${esc(x.id)}" title="${esc(x.cmd)}"><b>${esc(x.label)}</b><small>${esc(x.help)}</small></button>`;
}
function renderStatus(c){
  const C=S.cmds,groups=[...new Set(C.commands.map(x=>x.group))];
  const dls=Object.entries(C.names).map(([k,v])=>`<datalist id="dl-${esc(k)}">${v.map(n=>`<option value="${esc(n)}">`).join("")}</datalist>`).join("");
  c.innerHTML=(C.asterisk?"":'<div class="warnbox">The <span class="mono">asterisk</span> program was not found on this machine, so commands cannot run here.</div>')+
   `<div class="panel"><div class="cmdgroups">${groups.map(g=>`<div class="cmdgroup"><h4>${esc(g)}</h4>${C.commands.filter(x=>x.group===g).map(cmdHTML).join("")}</div>`).join("")}
    <div class="cmdgroup"><h4>Any other show command</h4><div class="paramrow"><input class="mono" id="customcmd" placeholder="e.g. core show channel PJSIP/23-…"><button data-run-custom>Run</button></div>
    <span class="paramhelp">Only “… show …” commands are accepted, so nothing can be changed from here.</span></div></div>${dls}</div>
   <div class="panel" id="outpanel"><div class="empty">Pick a command. Every command here only reads information — none of them changes calls or configuration.</div></div>`;
  if(S.last)renderOut();
}
async function runShow(req,scroll){
  const op=$("#outpanel");
  if(op&&!S.last)op.innerHTML='<div class="empty">Running…</div>';
  let r;try{r=await post("/api/show",req)}catch(e){toast(e.message,"err");return}
  S.last={...r,req,id:req.id||null};
  if(S.mode!=="status")return;
  document.querySelectorAll(".cmd").forEach(b=>b.classList.toggle("on",b.dataset.run===S.last.id));
  renderOut();
  if(scroll){const op2=$("#outpanel");if(op2)op2.scrollIntoView({behavior:"smooth",block:"start"})}
}
function renderOut(){
  const L=S.last,op=$("#outpanel");if(!op||!L)return;
  const ae=document.activeElement,keep=ae&&ae.id==="ofilter"?[ae.selectionStart,ae.selectionEnd]:null;
  const noconn=/Unable to connect to remote asterisk/i.test(L.output);
  op.innerHTML=`<div class="outhead"><span class="cmdline">${esc(L.command)}</span>
    <span class="st ${L.rc===0&&!noconn?"st-ok":"st-bad"}">${L.rc===0&&!noconn?"OK":"error"}</span>
    <span class="note">${esc(L.at)} · ${L.ms} ms</span><span class="spacer"></span>
    <input id="ofilter" placeholder="Filter output…" size="18" value="${esc(S.ofilter)}">
    <label class="note"><input type="checkbox" id="oauto" ${S.auto?"checked":""}> every 5 s</label>
    <button id="orefresh" title="Run again">↻</button><button id="oraw">${S.raw?"Formatted":"Raw"}</button><button id="ocopy">Copy</button></div>
    ${noconn?'<div class="warnbox" style="margin-bottom:10px">The GUI could not reach the Asterisk console. Start it with <span class="mono">sudo</span> (or as a user in the asterisk group).</div>':""}
    <div id="obody"></div>`;
  let html;try{html=S.raw?fmtPre(L.output,false):formatOutput(L.command,L.output)}catch(e){console.error(e);html=fmtPre(L.output,false)}
  $("#obody").innerHTML=html;applyOFilter();
  const f=$("#ofilter");f.oninput=e=>{S.ofilter=e.target.value;applyOFilter()};
  if(keep){f.focus();f.setSelectionRange(keep[0],keep[1])}
  $("#orefresh").onclick=()=>runShow(L.req,false);
  $("#oraw").onclick=()=>{S.raw=!S.raw;renderOut()};
  $("#ocopy").onclick=async()=>{try{await navigator.clipboard.writeText(L.output);toast("Copied")}catch(e){toast("Copy not allowed by the browser","err")}};
  $("#oauto").onchange=e=>{stopAuto();if(e.target.checked)S.auto=setInterval(()=>{if(S.mode==="status"&&S.last)runShow(S.last.req);else stopAuto()},5000)};
}
function applyOFilter(){
  const q=S.ofilter.trim().toLowerCase();
  document.querySelectorAll("#obody .fl").forEach(el=>{
    const hit=!q||el.textContent.toLowerCase().includes(q);
    el.classList.toggle("hidden",!hit);
    if(q&&hit&&el.tagName==="DETAILS")el.open=true;
  });
}

// ----- formatting helpers -----
const OK_RE=/^(Avail|Available|Reachable|Registered|Not in use|Running|Up|Enabled|Yes)\b/i;
const BAD_RE=/^(Unavailable|Unreachable|Unregistered|Rejected|Failed|Stopped|Not running|Disabled)\b/i;
const WARN_RE=/^(In use|Busy|Ringing|Ring|Retrying|Lagged|On hold)\b/i;
function stClass(t){t=String(t||"").trim();return OK_RE.test(t)?"st-ok":BAD_RE.test(t)?"st-bad":WARN_RE.test(t)?"st-warn":"st-idle"}
function badge(t){return `<span class="st ${stClass(t)}">${esc(t)}</span>`}
const WORDS=/\b(Not in use|Unavailable|Unreachable|Unregistered|Registered|Reachable|Rejected|Avail|In use|Ringing|Busy|Failed|Stopped|NonQual|Unknown|Running)\b/g;
function hl(line){return esc(line).replace(WORDS,w=>`<span class="st ${stClass(w)}">${w}</span>`)}
function tiles(list){return list.length?`<div class="tiles">${list.map(t=>`<div class="tile ${t.cls||""}"><b>${esc(t.n)}</b><small>${esc(t.label)}</small></div>`).join("")}</div>`:""}
function fmtPre(out,withTiles=true){
  const lines=out.split("\n"),tl=[];
  if(withTiles)for(const l of lines){const m=l.match(/^\s*(\d+)\s+([A-Za-z][A-Za-z ]{2,40}?)\.?\s*$/);if(m&&tl.length<6)tl.push({n:m[1],label:m[2]})}
  return tiles(tl)+`<pre class="cli">${lines.map(l=>`<span class="fl">${withTiles?hl(l):esc(l)}\n</span>`).join("")}</pre>`;
}
function formatOutput(cmd,out){
  if(/^dialplan show(\s+(?!globals\b)\S+)?$/.test(cmd)&&/^\[ Context '/m.test(out))return fmtDialplan(out);
  if(/^pjsip show /.test(cmd)&&/^\s*={10,}\s*$/m.test(out))return fmtPjsip(out);
  return fmtPre(out);
}
function splitCols(s,n){
  let t=s.trim().split(/\s{2,}/).filter(x=>x!=="");
  while(n&&t.length<n){let i=-1;for(let j=t.length-1;j>=0;j--)if(/\s/.test(t[j])){i=j;break}
    if(i<0)break;const k=t[i].lastIndexOf(" ");t.splice(i,1,t[i].slice(0,k).trim(),t[i].slice(k+1).trim())}
  if(n&&t.length>n)t=[...t.slice(0,n-1),t.slice(n-1).join(" ")];
  return t;
}
const LAB=/^\s*([A-Za-z][A-Za-z\/ ]*[A-Za-z]):\s+(.*)$/;
function fmtPjsip(out){
  const lines=out.split("\n"),sep=lines.findIndex(l=>/^\s*={10,}\s*$/.test(l));
  const cols={},order=[];
  for(const l of lines.slice(0,sep)){
    if(!l.includes("<"))continue;const m=l.match(LAB),label=m?m[1]:"",rest=m?m[2]:l;
    cols[label]=[...rest.matchAll(/<([^>]*)>/g)].map(x=>x[1].replace(/\.+$/,"").trim());order.push(label);
  }
  const colsOf=lab=>cols[lab]||(/^(In|Out)Auth$/.test(lab)?cols["I/OAuth"]:null);
  const top=order.length?order[0]:null,objs=[],kv=[],extra=[];let cur=null,found=null;
  for(const l of lines.slice(sep+1)){
    if(!l.trim()||/^\s*={10,}\s*$/.test(l))continue;
    let m=l.match(/^\s*Objects found:\s*(\d+)/);if(m){found=+m[1];continue}
    m=l.match(/^\s*(\S+)\s+:(?: (.*))?$/);
    if(m){if(m[1]!=="ParameterName")kv.push([m[1],m[2]||""]);continue}
    m=l.match(LAB);
    if(m){const c=colsOf(m[1]),row={label:m[1],cols:c||[],vals:c?splitCols(m[2],c.length):[m[2].trim()]};
      if(m[1]===top||(!cur&&!c)){cur={head:row,kids:[]};objs.push(cur)}else if(cur)cur.kids.push(row);else extra.push(l);continue}
    if(cols[""]!==undefined){objs.push({head:{label:"",cols:cols[""],vals:splitCols(l,cols[""].length)},kids:[]});continue}
    extra.push(l);
  }
  const hc=objs.length?objs[0].head.cols:[],si=hc.findIndex(c=>/State|Status/i.test(c));
  const noun=(top||(hc[0]||"object").split("/")[0]);
  const tl=[{n:found??objs.length,label:noun+((found??objs.length)===1?"":"s")}];
  if(si>=0){const cnt={};for(const o of objs){const v=(o.head.vals[si]||"").replace(/\s*\(.*$/,"");cnt[v]=(cnt[v]||0)+1}
    for(const[k,v]of Object.entries(cnt))tl.push({n:v,label:k||"—",cls:{"st-ok":"ok","st-bad":"bad","st-warn":"warn"}[stClass(k)]||""})}
  let h=objs.length?tiles(tl):"";
  const cell=(c,v)=>/State|Status/i.test(c)?badge(v):/RTT/i.test(c)&&v&&!isNaN(+v)?`${esc((+v).toFixed(1))} ms`:esc(v);
  if(objs.length&&objs.every(o=>!o.kids.length)){
    h+=`<table class="out"><thead><tr>${hc.map(c=>`<th>${esc(c)}</th>`).join("")}</tr></thead><tbody>${objs.map(o=>`<tr class="fl">${hc.map((c,i)=>`<td>${cell(c,o.head.vals[i]||"")}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  }else for(const o of objs){
    const hv=o.head.vals;
    h+=`<div class="obj fl"><div class="objhead"><span class="name">${esc(hv[0]||"")}</span>${hv.slice(1).map((v,i)=>{const c=o.head.cols[i+1]||"";return /State|Status/i.test(c)?badge(v):`<span class="meta">${esc(c?c+": ":"")}${esc(v)}</span>`}).join("")}</div>
     ${o.kids.length?`<table class="out"><tbody>${o.kids.map(k=>`<tr><td class="lbl">${esc(k.label)}</td><td>${k.vals.map((v,i)=>{const c=k.cols[i]||"";if(/^Hash$/i.test(c)||v==="")return "";const lab=i>0&&!/State|Status|RTT/i.test(c)&&c?`<span class="hint">${esc(c)} </span>`:"";return `<span style="margin-right:16px">${lab}${cell(c,v)}</span>`}).join("")}</td></tr>`).join("")}</tbody></table>`:""}</div>`;
  }
  if(kv.length)h+=`<div class="subh">Settings (${kv.length})</div><table class="out"><tbody>${kv.map(([k,v])=>`<tr class="fl"><td class="key">${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</tbody></table>`;
  if(extra.length)h+=`<div class="subh">Other output</div><pre class="cli">${extra.map(l=>`<span class="fl">${hl(l)}\n</span>`).join("")}</pre>`;
  if(!objs.length&&!kv.length&&!extra.length)h+='<div class="empty">Nothing found.</div>';
  return h;
}
function fmtDialplan(out){
  const ctx=[];let cur=null,foot="";const pre=[];
  for(const l of out.split("\n")){
    const m=l.match(/^\[ Context '(.+?)' created by '(.+?)' \]/);
    if(m){cur={name:m[1],by:m[2],lines:[]};ctx.push(cur);continue}
    if(/^\s*-=.*=-\s*$/.test(l)){foot=l.trim().replace(/^-=\s*|\s*=-$/g,"");continue}
    if(!l.trim())continue;(cur?cur.lines:pre).push(l);
  }
  const tl=[];const fm=foot.match(/(\d+) extensions? \((\d+) priorit\w+\) in (\d+) contexts?/);
  if(fm)tl.push({n:fm[3],label:"contexts"},{n:fm[1],label:"extensions"},{n:fm[2],label:"priorities"});
  else tl.push({n:ctx.length,label:"contexts"});
  const open=ctx.length<=6;
  const line=l=>esc(l).replace(/^(\s*)(&#39;.*?&#39;)(\s*=&gt;)/,'$1<span class="ext">$2</span>$3').replace(/(Include =&gt;\s*)(&#39;.*?&#39;)/,'$1<span class="ext">$2</span>').replace(/(\[[^\]\s]+:\d+\]|\[pbx_config\])\s*$/,'<span class="src">$1</span>');
  return tiles(tl)+(pre.length?`<pre class="cli">${pre.map(esc).join("\n")}</pre>`:"")+ctx.map(c=>{
    const n=c.lines.filter(l=>/^\s*'[^']*'\s*=>/.test(l)).length,inc=c.lines.filter(l=>/Include =>/.test(l)).length;
    return `<details class="obj fl"${open?" open":""}><summary class="objhead"><span class="name">[${esc(c.name)}]</span><span class="meta">${n} extension${n===1?"":"s"}${inc?`, ${inc} include${inc===1?"":"s"}`:""}</span><span class="meta">created by ${esc(c.by)}</span></summary><pre class="cli">${c.lines.map(line).join("\n")}</pre></details>`}).join("");
}
init().catch(e=>toast(e.message,"err"));
</script></body></html>
"""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global CONF_DIR, BACKUP_DIR, READONLY, DOCS_FILE
    ap = argparse.ArgumentParser(prog="astconf_gui.py", description="Web GUI to view, search, edit and check Asterisk .conf files.",
                                 epilog="Listening on a non-loopback address requires the ASTGUI_PASSWORD environment variable.")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    ap.add_argument("--confdir", default=CONF_DIR, help="Asterisk configuration directory (default: %(default)s)")
    ap.add_argument("--bind", default="127.0.0.1", help="address to listen on (default: %(default)s)")
    ap.add_argument("--port", type=int, default=8099, help="TCP port (default: %(default)s)")
    ap.add_argument("--backup-dir", default=BACKUP_DIR, help="where backups are written before every save (default: %(default)s)")
    ap.add_argument("--readonly", action="store_true", help="view only, no saving or reloads")
    ap.add_argument("--docs", help="Asterisk documentation XML (default: %s/*.xml)" % DOCS_DIR)
    a = ap.parse_args()
    CONF_DIR, BACKUP_DIR, READONLY = os.path.abspath(a.confdir), os.path.abspath(a.backup_dir), a.readonly
    DOCS_FILE = os.path.abspath(a.docs) if a.docs else None
    if not os.path.isdir(CONF_DIR):
        sys.exit("Config directory not found: %s" % CONF_DIR)
    try:
        loopback = ipaddress.ip_address(a.bind).is_loopback
    except ValueError:
        loopback = a.bind == "localhost"
    if not loopback and not PASSWORD:
        sys.exit("Refusing to listen on %s without a password. Set ASTGUI_PASSWORD." % a.bind)
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    print("astconf-gui: %s  ->  http://%s:%d/%s" % (CONF_DIR, a.bind, a.port,
          "  (read-only)" if READONLY else ""), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
