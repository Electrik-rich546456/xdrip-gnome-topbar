# Rules for changing this project

## Users' settings and data must survive every update
- **Never rename or remove** a GSettings key in `schemas/…gschema.xml`. Don't change its type either, and don't narrow its `<range>` or `<choices>` so that an existing value becomes invalid. Only **add** new keys, with defaults that keep the old behaviour.
- If a setting truly has to change shape, add a new key, copy the old value across once in `enable()`, and leave the old key in the schema.
- **Never change** these:
  - the extension UUID (`xdrip-topbar@local`)
  - the schema id (`org.gnome.shell.extensions.xdrip-topbar`)
  - its path (`/org/gnome/shell/extensions/xdrip-topbar/`)
  - the libsecret schema and attributes in `secret.js`
  - the default data folder
- `history.json` and `latest.json` must stay readable by both older and newer versions. Only add fields, and keep `version: 1` unless a migration is written.
- `install.sh` must never delete the data folder, the settings or the keyring entry.

## Windows app (`windows/`, branch `windows`)
- `settings.json` keys follow the same rule as the GSettings keys: only add keys, never rename, retype or remove them.
- Never change the Credential Manager entry: service `xdrip-topbar`, user `sync-key`.
- Never change the default folders: `%APPDATA%\xdrip-topbar` and `%LOCALAPPDATA%\xdrip-topbar`.
- Increase `VERSION` in `windows/xdrip_tray.py` for each Windows release. The workflow publishes it as the GitHub Release `windows-v<VERSION>`. Don't upload Actions artifacts. The only exception is the temporary unsigned .exe for SignPath signing (1-day retention, deleted straight after signing).
- Keep `CODE_SIGNING_POLICY.md` accurate, because SignPath requires it. Only `.github/workflows/windows.yml` on GitHub-hosted runners may produce signed files.

## READMEs differ per branch
- `README.md` on `main` is the Ubuntu/GNOME page: GNOME install and setup only, plus one link to the Windows README.
- `README.md` on `windows` is the Windows page ("xDrip+ Tray for Windows"): the full Windows guide and screenshots, plus one link back to `main`.
- Never copy `README.md` from one branch to the other. When the shared collector or GNOME files are brought from `windows` to `main`, leave `README.md` out.
- `windows/README.md` only points to the branch README. Link to `blob/windows/README.md`, not to `windows/README.md`.

## Each release
- Increase `"version"` in `metadata.json`. On `main`, `.github/workflows/gnome-release.yml` then publishes the GitHub Release `gnome-v<version>` with `xdrip-topbar-gnome.zip` (never `--latest`, so the newest Windows release stays "Latest"). An existing release is never replaced, because that would reset its download count.
- Download badges count one file each: `xdrip-topbar-gnome.zip` on `main` and `xDripTray.exe` on `windows`. Keep those file names.
- Run `python3 collector/xdrip_gnome_collector.py --selftest`.
- Run `python3 collector/xdrip_db_import.py --selftest`.
- Run `glib-compile-schemas --strict --dry-run schemas`.
- Add the release to `CHANGELOG.md`. Update `docs/SPECIFICATION.md` (settings, files, behaviour), `docs/TECHNICAL_SPECIFICATION.md` (how it works) and the requirement status in `docs/PRD.md` when they change.

## Talking to xDrip+
- `docs/PROTOCOL.md` records what xDrip+'s source code expects. Read it before changing anything the collector sends.
- Never send a plain-text payload: every non-empty payload must be `encrypt(aes_key, ...)`. The self-test's `phone_receives()` checks this.
- Passive mode sends nothing. Never log or store `bfb` contents.

## Docs shared by both branches
`docs/` (except `docs/screenshots`) and `CHANGELOG.md` are the same on `main` and `windows`. Bring them across together with the collector and GNOME files.

## Never commit
Sync keys, `latest.json`, `history.json`, `collector.log`, `.collector_token`, or any user data.
