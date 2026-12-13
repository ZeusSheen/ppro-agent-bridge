# Installing the panel as a .ccx

Part of the ppro-bridge manual. Start at `SKILL.md` in the repository root (preconditions, the command
table, failures and guards); this file holds the detail for the commands it names.

## Installing the panel as a .ccx (not yet tested on this machine)

The usual route is UXP Developer Tool (`start_bridge.bat`). A .ccx installs the panel
through Creative Cloud instead, so Premiere loads it without UDT or developer mode:
- `python scripts/build_ccx.py` (repository root) writes `dist/video-agent-bridge-<version>.ccx`:
  the manifest's `host` as one object, `lib/build.js` saying `dev: false, packaged: true`
  (no `api_smoke`; `--dev` keeps dev), and `launcher.json` naming this checkout's
  `start_bridge.bat` for the panel's Start bridge button. It refuses a manifest whose
  network rule is not exactly `["ws://localhost/"]` or whose launchProcess cannot run a
  `.bat`, checks the zip (no data descriptors, every module present), prints the UPIA
  install command and runs nothing.
- Installing is the user's call: ask first. With Premiere closed:
  `UnifiedPluginInstallerAgent.exe /install "<the .ccx>"` (Creative Cloud's installer, under
  `Common Files\Adobe\Adobe Desktop Common\RemoteComponents\UPI\`). Upgrade = `/remove
  "Video Agent Bridge"`, then `/install`, also with Premiere closed: installing over a version
  does not reload it (a .ccx from 0.8.1 or older is listed as "Agent Bridge": remove it under that name). UPIA blocks ~3 minutes while Premiere starts (-642), and rapid calls
  can wedge it until Creative Cloud restarts: one call at a time.
- Same plugin id as the UDT panel: unload that one in UDT before installing. To try a
  .ccx next to it, `--id <other id> --name "<other name>"` builds a test package UXP keeps
  apart (the broker still takes one live panel at a time).
- A Premiere update can unregister a .ccx plugin (its folder stays, Premiere no longer
  shows it). `python -m ppro_bridge.doctor` asks UPIA (`/list all`, read-only, once) and
  prints the repair `/install` command. UPIA listed no Premiere Beta on this machine
  (12 Dec 2026: Premiere Pro 27.0.1 only, with the Beta 27.2 installed): the Beta keeps UDT.
- ping: a panel installed from this checkout's .ccx is not `stale` (if UPIA installs the
  files unchanged, which is not measured yet); a packaged panel (`build.packaged`) with
  other code is told to rebuild and reinstall, not to Reload.
