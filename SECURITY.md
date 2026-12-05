# Security

Fan Editor runs a service as root, so security reports are taken seriously.

## Reporting a problem

Please **do not** open a public issue. Use GitHub's private reporting instead:
**Security** tab → **Report a vulnerability** on
[github.com/Zorks00/fan-editor](https://github.com/Zorks00/fan-editor/security/advisories/new).

Include what an attacker can do, the steps to reproduce it and the Fan Editor version
(`fanedit status`). You should get a reply within a week.

## What is in scope

- `faneditord` (the root service) and its D-Bus API and polkit rules.
- The installer, the update check and the extras installer (`faneditor.root_install`).
- Anything that lets a user or program change hardware settings or run code without permission.

## Design notes

- Only `faneditord` runs as root. It is sandboxed by systemd and validates every value.
- Methods that change something require polkit: the person at the laptop is allowed;
  remote and background sessions need an administrator.
- Downloads are checked against a SHA-256 fingerprint, and checked again as root on a private
  copy before the installer runs.
