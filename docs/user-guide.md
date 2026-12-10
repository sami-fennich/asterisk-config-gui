# User guide

This guide walks through every page of Asterisk Config GUI. The screenshots use the
fictional [demo configuration](../examples/demo-config). For installation see
[installation.md](installation.md).

- [How it works](#how-it-works)
- [The main screen](#the-main-screen)
- [Viewing a file](#viewing-a-file)
- [Editing](#editing)
- [Phones and trunks](#phones-and-trunks)
- [Dialplan extensions](#dialplan-extensions)
- [Hover help, unknown options and value checks](#hover-help-unknown-options-and-value-checks)
- [References and the Checks page](#references-and-the-checks-page)
- [Compare with the running Asterisk](#compare-with-the-running-asterisk)
- [Search all files](#search-all-files)
- [Backups and restore](#backups-and-restore)
- [Applying changes](#applying-changes)
- [Live status](#live-status)
- [Calls](#calls)
- [Network diagram](#network-diagram)
- [Typical workflows](#typical-workflows)
- [Troubleshooting](#troubleshooting)

## How it works

```text
 your browser ──HTTP──▶ astconf_gui.py (on the PBX) ──reads/writes──▶ /etc/asterisk/*.conf
                              │
                              ├─ writes a backup before every save ─▶ backup directory
                              ├─ asterisk -rx "<fixed command>" ────▶ running Asterisk
                              └─ reads core-en_US.xml (hover help, checks)
```

- The files on disk are the only source of truth. The GUI keeps no database and no
  copy of the configuration; you can edit the files by hand at the same time.
- Saving a file does **not** change the running Asterisk. Changes take effect when you
  press **Apply** (a reload) — or at the next reload or restart.
- The GUI talks to Asterisk only through `asterisk -rx` with commands it builds itself.

## The main screen

![Main screen](images/main-screen.png)

| Area | Purpose |
|---|---|
| **Live status · Calls · Network · Checks** | The four pages besides the files. The number next to Checks counts references that point nowhere. |
| **Search all files…** | Find a text in every `.conf` file ([details](#search-all-files)). |
| **Filter files…** | Shorten the file list by name. |
| **File list** | Every `.conf` file in the configuration directory and its sub-folders, with size. `keys/` is never shown. |
| **Structured · Raw text · Backups** | The three views of the open file. |
| **Search sections…** | Show only sections of this file whose name, keys, values or comments contain the text. |
| **All sections ▾** | Show only one section type (e.g. `type = endpoint`) or only templates. |
| **+ Section · ⇕** | Add a section at the end; collapse or expand all sections. |
| **Apply changes…** | Run a reload so saved changes take effect. |

Yellow boxes above the first section summarise problems in the file: unknown option
names, undocumented values and references that point nowhere. The page follows your
system's light or dark setting.

## Viewing a file

Each section shows its header exactly as in the file — for example `[100](phone-template)` —
with badges for its type (`endpoint`, `aor`, `auth` …), the templates it inherits from,
and whether it is itself a template (`!`). Below the header come its lines:

- `key = value` and `key => value` lines in a table,
- comments next to the line they belong to,
- inherited values in grey where it helps (for example the transport a phone gets from its template),
- `password`/`secret` values hidden as `••••••` with a **show** link.

**Raw text** shows the whole file as text and lets you edit it freely. Use it for
anything the structured view does not cover (`#exec`, unusual layouts, files that are
not INI-style).

A file that Asterisk does not load — for example a trunk file whose `#include` is
commented out — is marked as such at the top, so you know that changes there have no
effect.

## Editing

| Button | Where | Action |
|---|---|---|
| ✎ | line | Edit the line. <kbd>Enter</kbd> saves, <kbd>Esc</kbd> cancels. |
| ＋ | line | Insert a new line below. |
| ✕ | line | Delete the line. |
| ＋ line | section header | Add a line at the end of the section. |
| ✎ | section header | Rename the section or change its options (`(template,!)`). |
| ✕ | section header | Delete the section and its lines. Comments above it and `#include` lines are kept. |
| + Section | toolbar | New section at the end of the file. |

The key field suggests the options Asterisk documents for that section type; the value
field suggests the allowed values and shows the default. Every save:

1. checks that the file has not changed on disk since you opened it (otherwise it
   reloads the file and asks you to repeat the change),
2. writes a timestamped backup,
3. rewrites only the lines you changed, keeping owner, group and permissions.

Lines that are part of a `;-- … --;` block comment are locked in the structured view;
edit them in Raw text.

## Phones and trunks

In PJSIP files, sections that belong together are shown as one card:

- a **phone**: endpoint + auth + aor (usually with the same name),
- a **trunk**: endpoint + aor + identify, and for registration trunks auth + registration.

![Trunk card](images/trunk-card.png)

The card heading names the phone or trunk and its parts. Buttons on the card:

- **⧉ Clone…** (phones) — copy a phone under a new number. The dialog adjusts the
  section names, references, caller ID and the comment heading, asks for a new
  password (the original one is never copied) and shows the result before saving.
- **✕ Delete phone / Delete trunk** — remove all sections of the card in one step,
  with a backup.

Each section lists where it is **used by** — for example which endpoints use a transport.

## Dialplan extensions

In `extensions.conf` the `exten =>` and `same =>` lines of each extension form a block:

![Dialplan blocks](images/dialplan-blocks.png)

- The block header shows the pattern explained in words (`_9X.` → "9, 1 digit 0-9,
  then one or more further characters"), the number of steps and the line range.
- Every step shows its real priority (`n` resolved to 1, 2, 3 …) and its label.
- **＋ step** adds `same => n,…` at the end; **✎ block** edits or overwrites the whole
  extension as text (the new text is checked before saving); **✕ block** deletes it.
- Context headers offer **＋ extension**.

Applications such as `Dial`, `Goto` and `Gosub`, functions such as `CALLERID()` and
`${VARIABLES}` are clickable and have hover help.

## Hover help, unknown options and value checks

![Hover help](images/hover-help.png)

Hover over an option, application or function to read its description from Asterisk's
own documentation (`core-en_US.xml`) — for exactly the Asterisk version installed.

- **unknown** badge: the option name is not documented for this section type.
  Asterisk ignores such lines silently; for PJSIP objects it may even reject the whole
  section. Typical cause: a typo such as `qualify_frequncy` or `passwrd`.
- **value?** badge: the value is not one the documentation allows, for example
  `dtmf_mode=rfc2833` (renamed `rfc4733`), `direct_media=maybe`, or `type=endpont`
  (shown as **type?**). Yes/no options accept all of Asterisk's spellings (`yes, true,
  y, t, 1, on` / `no, false, n, f, 0, off`); comma lists are checked item by item;
  values containing `${…}` are skipped.

Nothing is hard-coded: another Asterisk version is checked against its own
documentation. Files the documentation does not describe get no checks.

## References and the Checks page

Values that refer to something else are links: `transport=`, `aors=`, `auth=`,
`outbound_auth=`, `endpoint=`, `acl=`, `context=`, `include =>`, `Goto()`/`Gosub()`
targets, `Dial(PJSIP/…)` endpoints and `${VARIABLES}` from `[globals]`. Click one to
jump to its definition. A reference that points nowhere is underlined with a wavy red
line and explained on hover.

**Checks** (left column) lists for all files Asterisk loads:

![Checks](images/checks.png)

1. **References that point nowhere**, grouped by file — click a line to go there.
2. **Values outside the documented range**.
3. **Compare with the running Asterisk** (next section).
4. **Files Asterisk does not load** — `.conf` files that are not included anywhere.

Only names written literally, or variables from `[globals]`, can be checked; a target
built at run time such as `Goto(d-${TYPE},1)` cannot.

## Compare with the running Asterisk

The checks above look at the files. Only Asterisk knows whether it accepted a section:
a PJSIP section with an unknown option, an invalid value or a missing mandatory field
is rejected at load time and simply does not exist — the only trace is an error in the
Asterisk log.

**Compare with the running Asterisk** runs six read-only commands (`pjsip show
endpoints`, `aors`, `auths`, `transports`, `identifies`, `registrations`) and compares
the object names with the sections in the loaded PJSIP files. The table shows, per
type, how many sections are in the files, how many Asterisk loaded, and lists each
missing section with file and line.

A section is also reported as missing if you changed the file but have not applied it
yet — run the comparison again after **Apply**. The commands only read; they work in
`--readonly` mode and do not affect calls.

## Search all files

![Search](images/global-search.png)

Type a text in **Search all files…** and press <kbd>Enter</kbd>. The result lists every
file that contains it, with line numbers and the match highlighted.

| Option | Effect |
|---|---|
| Include commented lines | Off: only what Asterisk reads. On: also `;` comments and `;-- --;` blocks — useful to find old values and switched-off `#include`s. Comment-only hits are shown in italics. |
| Match case | Upper and lower case must match. |
| Regular expression | The text is a Python regular expression, e.g. `^allow=.*g72`. |

Click a line to open the file there (a comment opens in Raw text with the line
selected). Password-like values are masked before searching, so they are never found or
shown. At most 3000 lines are listed.

## Backups and restore

Before every save the GUI copies the file to the backup directory (default
`/var/backups/astconf-gui`, root-only). The **Backups** tab of a file lists them with
date and size; **Restore** puts a version back, after first backing up the current
file. Backups are plain copies of the file, so you can also compare them on the command
line (`diff /var/backups/astconf-gui/pjsip.conf.* /etc/asterisk/pjsip.conf`). Old backups
are never deleted automatically.

## Applying changes

Saving changes the file, not the running Asterisk. **Apply changes…** offers:

| Changed | Reload | Calls |
|---|---|---|
| `extensions.conf` | `dialplan reload` | keep running |
| `pjsip.conf` and included files | PJSIP module reload | keep running |
| `acl.conf` | `module reload acl` | keep running |

Each reload is shown and confirmed before it runs, and its output is displayed.
Changes to a transport's bind address, port or protocol need a **full Asterisk
restart**, which interrupts all calls — the GUI does not offer it; do it on the command
line at a quiet moment.

## Live status

![Live status](images/live-status.png)

Ready-made read-only commands, shown as tables with coloured badges:
version and uptime, active channels, PJSIP registrations, endpoints, contacts, AORs,
transports, identify rules, auth objects, ACLs, RTP settings, the dialplan of one
context or all of it, global variables and hints. Tick **every 5 s** for auto-refresh,
filter or copy the output, or show it raw. Any other command containing `show` can be
typed in; everything else is refused.

## Calls

![Calls](images/calls.png)

The Calls page starts **real calls** through the running Asterisk:

- **Ring a phone, then dial** — Asterisk rings the phone you choose; when you answer, it
  dials the number in that phone's dialplan context, exactly as if you had dialled it.
- **Automatic test call** — Asterisk places the call itself through a trunk with the
  caller ID of an extension you pick, and plays a sound file (or echoes) when the far
  end answers. No phone needed.

Trunk prefixes are read from the dialplan: any pattern such as `_9X.` or `_00X.` whose
steps send the call to a trunk endpoint. The command that will run is shown before you
confirm. **Active calls** lists the channels (auto-refreshed) with a **Hang up** button.

Requirements: the module `res_clioriginate.so` must be loaded. For automatic calls with
another extension's caller ID, add this small helper context to `extensions.conf`
(adjust the `Goto` target to your outbound context):

```ini
[cli-as]
; Local/<extension>*<number>@cli-as -> call <number> with <extension>'s caller ID
exten => _X.,1,Set(SRC=${CUT(EXTEN,*,1)})
 same => n,Set(DST=${CUT(EXTEN,*,2)})
 same => n,Set(CALLERID(all)=${PJSIP_ENDPOINT(${SRC},callerid)})
 same => n,Goto(outbound,${DST},1)
```

Without it, automatic calls use the extension's own dialplan context and the caller ID
your dialplan sets there.

## Network diagram

![Network](images/network.png)

**Network** draws the PBX from the configuration files only — nothing is asked from
the running Asterisk, so it also works when Asterisk is stopped:

- **Internal network** (left): one card per phone with caller ID, context, transport
  and codecs; compact cards when there are more than eight phones.
- **PBX host** (middle): every transport as a port with protocol and port number;
  dashed when unused, red when a phone or trunk names a transport that does not exist.
  Public addresses come from `external_signaling_address` / `external_media_address`.
- **Provider** (right): one card per trunk — registration or static, remote SBC,
  outbound proxy, registrar, identify match, header rules, codecs, inbound context and
  dial prefix.
- **ACL check**: every trunk IP address is checked against the ACL rules (last matching
  rule wins); host names are marked as not checkable.
- **Observations**: missing transports, denied addresses, incomplete registrations,
  trunks without a dial prefix — click one to open the section.

Hover a card to highlight its connections, click it to open its section. **Export SVG**
or **Export PNG** saves the diagram for documentation or tickets.

## Typical workflows

**Add a phone**
1. Open `pjsip.conf`, find a similar phone, click **⧉ Clone…**, enter the new number and a password.
2. Check that no *unknown* or *value?* badge appeared, then **Apply → pjsip reload**.
3. **Checks → Compare with the running Asterisk**: endpoint, auth and aor show ✓.
4. Register the phone and watch **Live status → Contacts** turn *Avail*.

**Change the dialplan**
1. Open `extensions.conf`, find the extension (search box), edit a step or the whole block.
2. **Apply → dialplan reload**, then **Live status → Dialplan context** to see the result.

**Check a trunk**
1. **Live status → Registrations** (registration trunks) and **Contacts** (qualify status and round-trip time).
2. **Endpoint details** with the trunk name show the effective settings.
3. **Calls → Automatic test call** through its prefix.

**Find everything about a provider**
Type its host name or IP address in **Search all files…**; tick *Include commented lines*
to see switched-off variants too.

**Undo a mistake**
Open the file → **Backups** → **Restore**, then apply the matching reload.

## Troubleshooting

| Symptom | Cause and solution |
|---|---|
| Browser: *unable to connect* | The SSH tunnel is not open or the GUI is not running. |
| `Address already in use` at start | Another instance runs on that port; use it or start with `--port 8100`. |
| Saving fails with *Permission denied* | The GUI cannot write the file: start it as root or see the non-root setup in [installation.md](installation.md#7-run-without-root-optional). |
| Live status: *could not reach the Asterisk console* | Asterisk is not running, or the GUI may not use the control socket (same permission topic). |
| *File changed on disk — reloaded* | Someone else changed the file meanwhile; repeat your change on the new version. |
| No hover help, no unknown/value checks | `core-en_US.xml` not found; start with `--docs /path/to/core-en_US.xml`. |
| An option is marked *unknown* but works | It belongs to a module the documentation file does not describe. The badge is a hint; the line is saved unchanged. |
| A trunk is missing from the diagram | Its file is not included, or its sections do not form a complete trunk (endpoint plus aor/identify/registration). |
| Calls: *Start call* is greyed out | `--readonly` mode, or the `asterisk` program was not found (`ASTGUI_ASTERISK`). |
| Calls: *res_clioriginate.so is not loaded* | Load the module (`load => res_clioriginate.so` in `modules.conf`). |
| A changed transport address has no effect | Transport changes need a full Asterisk restart. |
| The page looks outdated after an update | Reload with <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>R</kbd>. |
