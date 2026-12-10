# Demo configuration

A small, fictional Asterisk configuration used for the screenshots, the tests and
"try it without Asterisk". It is **not** a recommended production setup.

- 4 phones (100–103; 103 uses TLS + SRTP), 2 providers (`provider-a` registration over
  TCP, `provider-b` static over UDP), one provider file that is not included.
- Addresses are documentation ranges (RFC 5737: `192.0.2.0/24`, `198.51.100.0/24`,
  `203.0.113.0/24`), the domain is `sip.example.net`, numbers are fictional `555-01xx`.
- A few mistakes are included on purpose so the checks have something to show:
  `passwrd` and `qualify_frequncy` (unknown options), `dtmf_mode=rfc2833` (undocumented
  value) and `${TRUNK_OLD}` (variable that is never defined).

Start the GUI on it with the simulated CLI:

```bash
ASTGUI_ASTERISK=$PWD/tools/fake_asterisk.py \
  python3 astconf_gui.py --confdir examples/demo-config --backup-dir /tmp/astgui-bk
```
