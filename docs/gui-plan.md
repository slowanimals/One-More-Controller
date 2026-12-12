# Phone Pad GUI: implementation plan

Status: **built** from v3 (draft v1 → self-review → v2 → self-review → v3). The revision log is at the bottom.

> UX Pilot was not signed in when the build started, so the screens were designed directly in code
> from the brief below and checked with headless-Chrome screenshots. The brief is kept so a UX Pilot
> pass can still be run later. Dashboard layout as built: left column phone + controller settings,
> right column live input + log (balances the two columns better than the v3 layout).

## Goal

Make Phone Pad feel like an app instead of a terminal command:

1. **Bridge dashboard**: a new web page, served by the bridge, that shows everything at a glance:
   the phone QR code, Switch status, pairing help, live input, and the controller type. Open it on
   the Pi's own screen, a laptop, or the phone.
2. **One-command start**: `./start.sh` installs what's missing, asks for sudo once, starts the
   bridge and opens the dashboard. On a Mac it starts in test mode, so you can try the GUI anywhere.
3. **Controller polish**: the phone controller gets the same visual language as the dashboard.
   The tuned input code (touch handling, minimum hold time, 8-way D-pad, release safety) is not touched.

Non-goals: authentication, several phones at once, rumble/motion, a native app, a build step.

## Constraints that shape the design

- The bridge usually runs on a **headless Pi**. A native desktop GUI (Tk/Qt) would be unreachable there,
  so the GUI is a **web page served by the bridge** and works from any browser on the Wi-Fi.
- **No build step, no CDN.** The Pi may have no internet. Vanilla HTML/CSS/JS, system fonts, inline SVG icons.
- **`/` stays the controller.** Phones that already added `/` to the Home Screen keep working.
  The dashboard lives at **`/bridge`**.
- The bridge needs **root** for Bluetooth. The dashboard can't start a stopped bridge, so starting it
  is the launcher's job (or systemd's, with `--service`).

## Design process (UX Pilot, via the `ui-design` skill)

1. Brief (below) → UX Pilot agent designs: **dashboard, desktop**; **dashboard, phone width**;
   **controller, phone landscape**.
2. Share the canvas link, review the screens, fix contrast and touch-target checks.
3. Rebuild the chosen screens by hand in `web/` with shared tokens. Compare against the design screenshots.
   If the free plan blocks reading the HTML, stop and ask: upgrade, or rebuild from the pictures.

**Brief:** Phone Pad turns an iPhone into a Nintendo Switch controller. A small Linux "bridge"
(usually a Raspberry Pi) talks Bluetooth to the Switch, and the phone sends touches to it over Wi-Fi.
Users are gamers at home, not developers. Screens:
(a) *Bridge dashboard, desktop*: a hero status card (states: Starting, Waiting for Switch with steps
"On the Switch open Controllers → Change Grip/Order", Reconnecting, Connected, Test mode, Crashed with a
Restart button); a "Connect your phone" card with a large QR code for `http://192.168.1.42:8080`,
the link as text, and "Add to Home Screen" help; a phone card (Connected from 192.168.1.57 · 18 ms, or
waiting); a live controller preview that lights up pressed buttons and moves the sticks; a controller
type segmented control (Pro Controller / Left Joy-Con / Right Joy-Con) and a "Pair with a new Switch" button;
a collapsed "Details" log.
(b) The same dashboard stacked for phone width.
(c) The controller in phone landscape: two sticks, D-pad, ABXY, L/ZL/R/ZR, − + Home Capture,
a small status pill in the middle and a settings sheet (Haptic tap, Stick dead zone, Swap A/B and X/Y,
Open bridge dashboard).
Style: dark, calm, tactile, premium game-console feel; violet accent for the left half (#8b7cf6) and amber
for the right (#f2a93b), green/amber/red status colors; big readable status text; smooth, quiet motion.

## Architecture

```
web/index.html     controller (restyled, logic unchanged)
web/bridge.html    NEW dashboard (one file)
web/theme.css      NEW shared tokens + components, used by both pages
bridge/server.py   + /bridge route, /qr.svg, /ws/dash, settings file, restart-in-place
start.sh           NEW one-command launcher
```

### Server changes (`bridge/server.py`)

- **`GET /bridge`** serves `bridge.html`. **`GET /qr.svg`** returns the phone link as an SVG QR code
  (`qrcode.image.svg`, pure Python, no Pillow). Falls back to a "type this link" card if `qrcode` is missing.
- **`GET /ws/dash`**: a separate WebSocket for dashboards (any number; it never takes the phone slot).
  The server pushes:
  - `hello`: `{url, host, version, type, dryRun}` once.
  - `status` at 1 Hz: `{status, type, phone: {connected, addr, since, latency}}`.
  - `input` at up to 30 Hz, only when it changes: the relay's current `{b, ls, rs}`.
  - `log`: new log lines (a ring buffer of the last 200 lines, sent in full on connect).
  Commands from the dashboard: `{cmd: "type", value}`, `{cmd: "pair"}`, `{cmd: "restart"}`.
- **Latency**: the phone already measures it; it now sends it in its ping (`{ping, lat}`) so the dashboard
  can show it.
- **Changing type, re-pairing, restarting**: save the choice to `bridge/settings.json`, close the backend
  cleanly, then `os.execv` the same Python with the new flags. This is simpler and safer than rebuilding
  NUXBT controllers in-process (its manager processes are not designed to be torn down and recreated).
  The PID stays the same, so it works under sudo and systemd. Phone and dashboard reconnect on their own.
  CLI flags override `settings.json`; `--pair` is never saved (one-shot).
- Terminal output gets a cleaner banner: dashboard link, phone link, QR code.

### Dashboard (`web/bridge.html`)

Layout (desktop): status hero across the top; below it a two-column grid: left "Connect your phone"
(QR) + phone card, right live controller preview + controller settings; "Details" log at the bottom.
At phone width it stacks: status → phone card → QR → preview → settings → log.

- Status hero: big state title, one line of plain-English help, and per-state actions
  (Waiting: numbered pairing steps; Crashed: Restart + the error from the log).
- Live preview: an SVG controller outline; pressed buttons light in the half's accent color; stick dots
  move with `transform` on `requestAnimationFrame` (no layout work, so it stays smooth).
- Settings: segmented control for type, "Pair with a new Switch" (confirm inline, not `confirm()`),
  "Restart bridge".
- Offline state: when the socket drops, a calm "Bridge stopped. Start it with `./start.sh`" banner and
  auto-retry with backoff.
- Motion: 150–250 ms ease-out transitions, status color crossfade, honors `prefers-reduced-motion`.
- Accessibility: real `<button>`s, focus rings, `aria-live` on the status title, AA contrast.

### Controller polish (`web/index.html`)

Only CSS/markup classes plus the settings sheet:
- Tactile buttons: subtle top highlight and inner shadow, press = scale + accent glow (transform/opacity only).
- Status pill (dot + short text + latency) replaces the plain text block.
- Settings becomes a bottom sheet with iOS-style switches, a labeled dead-zone slider with its value,
  and an "Open bridge dashboard" link.
- First load in Safari: the "Add to Home Screen" tip becomes a dismissible toast.
- Keep every `data-b`, `data-stick`, `#dpad` hook and all JS input logic as is.

### Launcher (`start.sh`)

```
./start.sh                # start (Linux: real Switch; macOS: test mode)
./start.sh --dry-run      # test mode anywhere
./start.sh --service      # install as a boot service (delegates to setup-pi.sh --service)
```
1. Linux: if `.venv` or `nuxbt` is missing, run `./setup-pi.sh` first. macOS: create `.venv` with
   `aiohttp` + `qrcode` and force `--dry-run`.
2. Linux: re-exec through `sudo` (keeping the args) when not root.
3. Start `server.py`; once the port answers, open `http://localhost:8080/bridge` with `open`/`xdg-open`
   if there's a desktop session (as the original user, not root).
4. If the `phone-pad` systemd service is already running, don't start a second copy: just open the dashboard.

`setup-pi.sh` also installs a desktop shortcut on Pi OS desktop (`~/.local/share/applications/phone-pad.desktop`,
runs `start.sh` in a terminal) so it can be started with a double-click.

## Build order

1. UX Pilot designs → review with you.
2. Server: routes, dash socket, settings + restart-in-place, latency in pings.
3. `theme.css` tokens from the design.
4. Dashboard page.
5. Controller restyle.
6. `start.sh` + desktop shortcut + README update.
7. Verify (below), then a commit on a branch.

## Verification

- `./start.sh` on this Mac (test mode): dashboard opens; headless-Chrome screenshots at 1440×900 and
  390×844, controller at 844×390; compare against the UX Pilot screens.
- A small script plays a fake phone over `/ws` (presses, stick sweeps): the preview must follow it,
  and latency must show.
- Kill the bridge: dashboard shows the offline banner and recovers on restart. Change type: page reconnects
  with the new type; the controller dims the unused half.
- `python -m py_compile`, `bash -n` for the scripts.
- **Not testable here:** real NUXBT pairing and `execv` under systemd on a Pi. You'll need to try
  "Pair with a new Switch" and a type change on the Pi once.

## Risks

- `execv` restart under NUXBT: its manager runs child processes; we call `remove_controller` and let
  them exit before exec. If they linger, fall back to exiting with a code that systemd restarts and
  telling the manual-run user to rerun.
- Anyone on the Wi-Fi can open the dashboard and re-pair or switch type. Same trust level as the
  controller page itself today; noted in the README.

## Revision log

- **v1 → v2**: v1 rebuilt NUXBT controllers in-process to change type; replaced with save + `execv`
  (NUXBT's manager isn't built to be torn down and rebuilt). v1 moved the dashboard to `/` and the pad to
  `/pad`, which would break existing Home Screen installs; the dashboard moved to `/bridge` instead.
  v1 shared the phone's `/ws`; a dashboard would have kicked the phone off, so it gets its own `/ws/dash`.
- **v2 → v3**: added the "service already running" case to the launcher (otherwise a second copy fights
  over Bluetooth); latency now comes from the phone (the server can't measure the phone's round trip);
  QR as SVG so no Pillow is needed on the Pi; replaced `confirm()` dialogs with inline confirms;
  added the offline banner, `prefers-reduced-motion`, and the list of what can't be tested here.
