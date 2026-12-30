# Claude Configuration Notes - Dotfiles

**Claude Code settings moved out 2026-12-11:** `~/.claude/settings.json` now links to the private repo
(`~/git/private/claude/settings.json`); do not add it back here.

## MOVED OUT 2026-09-22: host-specific NAS / tailnet / firewall config

This repo is **public**. Host-specific infrastructure config no longer lives
here — it moved to the private repo, `~/git/private/nas-infra/` (see its
README). That covers the NAS pool tooling and exporters, the NAS-side systemd
units and firewall ruleset, the Tailscale Services config, the firewall
drift-watch and forward-chain patch, `service-endpoints`, and their tests.

**Do not add it back.** `.gitignore` already excludes `scripts/`, `systemd/`
and `docker/`; everything tracked under them got there via `git add -f`, which
is how host config leaked into a public repo in the first place. Before you
`git add -f` anything under those trees, ask whether it names a host, an
address, a firewall rule or a service topology. If yes, it belongs in
`nas-infra`.

What stays here is portable or genuinely reusable: the Hyprland/waybar/ghostty
configs, the wallpaper and span-toggle tooling, the agent cost/usage reporting,
and the hardware exporters (`gpu-exporter`, `pdu-exporter`,
`ups-modbus-exporter`, `thermal-*`, `weather-exporter`,
`spark-pdu-watchdog`). Some of those still hardcode LAN addresses — RFC1918
only, but worth parameterising to env vars if they are ever touched again.


## Neovim Autosave Issues

### Problem
Neovim was not autosaving on all edits. The configuration used `TextChangedPost` event which doesn't exist in Neovim.

### Solution
Fixed by updating the autocmd to use the correct events:
- `TextChanged` - triggers after text changes in normal mode
- `TextChangedI` - triggers after text changes in insert mode
- `CmdlineLeave` - triggers after leaving command line (catches substitutions and ex commands)

Location: `/home/tom/git/dotfiles/nvim/init.lua` lines 183-189

### Current Autosave Triggers
1. `InsertLeave` - when leaving insert mode
2. `FocusLost` - when neovim loses focus
3. `TextChanged`, `TextChangedI`, `CmdlineLeave` - on text changes
4. `BufLeave` - when leaving a buffer
5. Periodic `checktime` every 2 seconds to reload external changes

## i3 Function Key Bindings

### Problem
Function keys F1, F2, F3, F5, F9 were not working in applications because they were bound in i3 config.

### Solution
Commented out the function key bindings in `i3/config`:
- F1-F3: concentration label tracking
- F5: inference signal file
- F9: log timestamp refocused script

Reload i3 with `$mod+Shift+r` to apply changes.

## Semantic Code Search Plan

### Goal
Add local semantic search alongside existing ripgrep/fzf flows using a persistent vector index.

### Components
1. **Neovim plugin**: `vectorcode.nvim` for Telescope pickers and CLI utilities.
2. **Embedding runtime**: Ollama running `nomic-embed-text` locally (HTTP API compatible with OpenAI format).
3. **Vector database**: Qdrant in Docker with storage volume at `~/qdrant_storage`.
4. **Updater**: Watchman + Python helper that batches modified file paths and calls `vectorcode index --update`.

### Implementation Steps
1. Start services  
   - `docker run -d --name qdrant -p 6333:6333 -p 6334:6334 -v ~/qdrant_storage:/qdrant/storage qdrant/qdrant`  
   - `ollama run nomic-embed-text` (ensure Ollama daemon is up).
2. Configure VectorCode  
   - `~/.config/vectorcode/config.json` → set `embedding` base URL to Ollama and `database` to the Qdrant collection.  
   - Run `vectorcode index --rebuild $HOME/git/dotfiles` once to seed the index.
3. Automate updates  
   - Watchman trigger on repository `BufWritePost` / created files writes paths to `/tmp/vectorcode_queue`.  
   - Cron or systemd timer executes `vectorcode index --update @/tmp/vectorcode_queue` every ~30 s, then clears the queue.
4. Neovim integration  
   - Map `<leader>sv` → `:VectorCode search` (semantic) and keep `<leader>s` for `live_grep`.  
   - Optional: add `:VectorCode refresh` command to Neovim which touches the queue file for manual reindexing.
5. Maintenance  
   - Weekly `vectorcode index --sync` to catch branch switches or large refactors.  
   - Monitor `~/.vectorcode/logs` for failed ingests and re-run update if needed.

### Notes
- Keep chunk size consistent (default 512 tokens) so Qdrant payloads remain uniform.  
- If Ollama is too slow, swap in a sentence-transformers model inside a Python FastAPI server that mimics `/v1/embeddings`.  
- For multi-repo support, use separate Qdrant collections and include `{project = "dotfiles"}` in payload metadata for filtering.

## Hyprland Configuration

### Setup
- Config: `~/git/dotfiles/hypr/hyprland.conf` (symlinked)
- Displays: 3x Dell U2725QE 27" 4K portrait row (see below)
- Samsung S95D TV GONE since Jul 29 2026 (physically unplugged for
  good; its monitorv2 block removed from the config). HDMI-A-1 now =
  RIGHTMOST Dell (9FZKPF4), moved from USB-C DP to an HDMI cable.
- Terminal: Ghostty with frosted glass blur

### 3x Dell U2725QE Portrait Monitors (Jul 2026)
- Connect as `Unknown-2/3/4` — NVIDIA driver on GB10 doesn't report proper
  connector type names for DP/USB-C outputs, so Hyprland shows "Unknown-N".
  Exception since Jul 29 2026: rightmost Dell (9FZKPF4) is on an HDMI
  cable → proper name `HDMI-A-1` (HDMI connectors ARE typed correctly).
- Config matches on `desc:Dell Inc. DELL U2725QE <serial>` instead of the
  connector name (robust against Unknown-N renumbering across reboots).
- Layout: portrait row, left→right: FCZKPF4 (0x2160), 58ZKPF4
  (1728x2160), 9FZKPF4 (3456x2160). Positions kept at y=2160 even
  though the TV above (672x0) is gone since Jul 29 2026 — nothing
  occupies y<2160 now; renormalizing to y=0 would churn saved window
  geometries for no gain.
- All three: 3840x2160@120, scale 1.25 (logical 1728x3072, divides cleanly),
  `transform = 1` = top edge physically on the RIGHT. `transform = 3` = top
  on the LEFT (first Dell's original orientation before its 180° flip).
- Identify which panel is which: `swww clear FF0000 --outputs Unknown-4`
  (the wallpaper daemon notices within a minute and sets the image again).
- All three Dells: `bitdepth = 10` (XBGR2101010 at full 120Hz, DSC
  handles the bandwidth; tested on FCZKPF4 first, then extended Jul 13).
- HDR test on FCZKPF4 (Jul 13): `cm = hdr` + `sdr_max_luminance = 200`
  set but FALLS BACK to srgb — Hyprland log: "connector Unknown-4 crtc
  doesn't support HDR (0)" (EDID advertises no HDR EOTFs; TV shows "(7)").
  Likely cause: Smart HDR disabled in the Dell OSD → monitor omits HDR
  from EDID. Enable via OSD joystick, then re-check log/`hyprctl monitors`.
- **Jul 13 window-destruction incident:** enabling DisplayHDR 600 in the
  left Dell's OSD re-enumerated its TB hub (keyboard+mouse on monitor USB
  dropped) and retrained the daisy chain → RIGHT Dell (Unknown-2) flapped
  → ~25 windows died: GTK4 apps crash on output removal (Ghostty,
  Nautilus); Chromium/Firefox/Bambu survive. Same app-crash pattern as
  the Jul 1 HDMI incident. hdmi-force-on only pins the TV's connector.
  OSD capability changes = hot-replug of monitor + downstream chain —
  close/park GTK4 windows first.
  **Mitigated Jul 13:** hdmi-force-on.service now pins ALL connected
  connectors via `/usr/local/bin/drm-force-on` (see ~/CLAUDE.md).
  **Jul 22:** udev topup added — a monitor appearing post-boot (e.g. Dell
  in deep standby during reboot = "no signal", 0-byte EDID) is auto-forced
  via `99-drm-force-topup.rules` → `drm-force-topup.service`; no manual
  `systemctl restart hdmi-force-on` needed. `drm-force-on detect` disarms
  topup (state file `/run/drm-force-on.forced` removed) until re-armed.
  (hdmi-force-on itself DISABLED Jul 29 2026 — TV gone; topup now a no-op.)
- **Driver 580.173.02 (Jul 29 2026): power-button wake of a deep-standby
  Dell no longer emits ANY hotplug** (the "appears post-boot" behavior
  above was 580.159). USB-C DP alt-mode never negotiates when the Dell
  slept through boot; fix = unplug/replug the USB-C cable with the
  monitor powered ON. Details in ~/CLAUDE.md.
- Forced-connector side effect: power-cycled Dell = no signal (DP link
  not retrained). Fix: `hyprctl dispatch dpms off Unknown-N` then
  `dpms on Unknown-N` — modeset retrains the link, no window loss.
- **HDR on the Dells = DEAD END (Jul 13, driver limitation).** After a
  fake replug (sysfs `echo off`/`detect`) Hyprland accepted `cm = hdr`
  (EDID re-parse saw the PQ block) BUT the NVIDIA driver exposes
  HDR_OUTPUT_METADATA only on HDMI, not DP/USB-C ("crtc doesn't support
  HDR (0)" persists) → monitor decodes PQ as SDR = washed out/dim.
  Reverted to srgb + bitdepth 10. Don't retry until the NVIDIA driver
  supports DP HDR metadata. Fake-replug recipe (no cable pull needed):
  `echo off > .../status; sleep 4; echo detect > .../status`, then
  `systemctl restart hdmi-force-on` to re-arm forcing.
- Workspaces pinned left→right: 4 (FCZKPF4), 5 (58ZKPF4), 6 (9FZKPF4),
  with `default:true, persistent:true` — they return home when a Dell
  reconnects and survive as empty workspaces.
- **Monitor settings = `display-set` (Dec 21 2026, user: one CLI, permanent, every change recorded).**
  `scripts/display-set` (Python, symlinked into `~/.local/bin`): no args = current state; `--brightness
  --contrast --preset {srgb,5000,6500,7500,9300,10000} --rgb R,G,B` (User 1 preset, the only one where
  gains act) `--gamma G` (1.0 = off, > 1 = brighter midtones) `--only left|middle|right --note TEXT`;
  unset options keep their current value; `--log [N]`; `--restore` = re-apply the last state (Hyprland
  `exec-once`, journal tag `display-set`, critical notification on failure). **Record = Postgres
  `life_analytics` (spark-1, peer auth) table `display.changes`:** one row per change with the FULL
  resulting state (jsonb), the per-monitor readback, `ok`, the command line, a note; a no-op change logs
  nothing. The current state IS the latest row, so **never change settings in the OSD** (the next login
  restores the logged state; an OSD change is unrecorded). Rows 1-4 are backfilled from the session notes
  (factory 04:40, contrast 100 04:48:36, 9300 K 04:56:14, gamma 1.2 05:03:51); rows 5-6 = a reverted test.
  Mechanics: serial → bus from ONE `ddcutil detect` (parallel `--sn` calls collide while probing:
  "Display not found"), then one thread per bus (~3.6 s); `ddcutil` works as tom without the `i2c` group
  (device ACL); the preset reads back as `x08`. Gamma = wlsunset (Ubuntu deb unpacked to
  `~/.local/opt/wlsunset/root`, no root) as transient user unit `display-gamma` (`-t 6499 -T 6500`:
  wlsunset refuses equal temps), restarted only when gamma changes (a restart briefly resets the ramp);
  grim cannot show it (the LUT acts after the framebuffer). Factory state: brightness 100, contrast 75,
  6500 K, gains 100/100/100, display mode 0xDC Standard. Dell contrast > 75 clips the top highlight steps;
  9300 K costs ~10-25 % luminance vs 6500 K (red + green attenuated, model in claude-notes). **No DDC gamma
  (0x72 not offered).** Other codes: 0x87 sharpness, 0x66 ambient light sensor (reads invalid), 0xE0-0xF1
  Dell-specific. None of this is a modeset (unlike any monitorv2 change). `display-ddc-apply` (Dec 21,
  brightness + contrast only) was REPLACED by `display-set --restore` the same day.

- **Spanned windows get fake fullscreen (Dec 21 2026, user: YouTube in the browser over all three
  Dells).** `span-toggle` (Super+Ctrl+F) sets `setprop address:X sync_fullscreen 0` on the spanned
  window and `unset`s it on restore. With sync off, a client's fullscreen request (YouTube `f`, F11)
  changes only the CLIENT state (Hyprland 0.52 `CWindow::onUpdateState` →
  `setWindowFullscreenClient`), so the page goes fullscreen INSIDE the 5184x3072 span instead of
  jumping to one portrait Dell. A 1.65:1 video then nearly fills the 1.69:1 span; on YouTube's theater
  page it used ~81 % of the span's area (screenshot: 2235x1355 of 2504x1484; header, title strip,
  grey gutters and the 16:9 player's side bars took the rest). Unspanning while the page is
  still fullscreen leaves Chromium fullscreen inside its tile until Esc.
  The remaining aspect bars: private Chromium extension `~/git/private/yt-fill` (`z` = fill/crop).
- **Bezel compensation for mpv across the three Dells (Dec 26 2026, user: hide what is behind the
  bezels instead of continuing the picture on the next panel).** `mpv-sr/bezel.lua`, symlinked into
  `~/.config/mpv/scripts/` (so plain mpv and mpv-sr both load it, once). Active while the window's
  aspect = three panels side by side (`yt-span`, or Super+Ctrl+F on any mpv). It lays the video out on
  a virtual canvas = panels + both gaps, drops the source columns behind each gap with a GENERATED
  MAIN-hook shader (whole-texel copy, `~~cache/bezel/bezel-<w>-<a>+<n>….glsl`, guarded by `WHEN
  HOOKED.w`), and sizes/places the narrower image with `video-scale-x/y` + `video-pan-x`. Not
  `video-aspect-override`: mpv applies that in the DECODER wrapper (`f_decoder_wrapper.c`
  `fix_image_params`), so every change would reach the vf chain and restart mpv-sr's upscaler. While
  active it drives panscan itself (w / W / e = fill), restores the user's zoom/pan/scale/panscan when
  it lets go. Keys: Ctrl+b on/off, Ctrl+[ / Ctrl+] both gaps -/+2 panel px, Ctrl+{ / Ctrl+} right gap
  only; saved to `~/.config/mpv/script-opts/bezel.conf`. Default gap 115 panel px = Dell's frame
  (353.51 - 335.664 mm) / 0.1554 mm per px, air gap NOT included: calibrate with `bezel-calibrate`
  (= yt-span on `bezel_pattern.py`'s 45° grid; lines must run straight across the bezels).
  **Why not Hyprland:** no bezel option, and gaps between monitors in the layout make the cursor stick at
  each bezel (`CPointerManager::closestValid` clamps to the NEAREST monitor) + a monitor-position change
  re-applies all three outputs (modeset risk) and shifts every saved geometry. Chromium/YouTube spans
  (span-toggle) get no compensation; play those through `yt-span` instead.
  Geometry check (Python port of the Lua + mpv's `aspect.c` rect math): every window column shows the
  model's source column within ~1 source px, except 1-2 columns right at a seam (rounding).
  **Untested on screen as of writing; unverified: whether libplacebo runs MAIN hooks before or after
  mpv's crop (fill > 0 crops the sides; if the lines break only with fill, that is why).**

### Auto-lock: hypridle + `hypr/idle-lock` (Dec 30 2026, user)
- **Why:** from Dec 25 to Dec 30 nothing auto-locked. hypridle logged `Ignoring from onIdled(), inhibit locks: 1` at
  every 20-min timeout: the main Chromium had taken a D-Bus "Video Wake Lock" (org.freedesktop.ScreenSaver Inhibit)
  and never released it, though nothing audible played (no running PipeWire stream, MPRIS "Stopped"; likely a muted
  video in a front tab: Chromium on Wayland cannot see that its window is on a hidden workspace). hypridle counts such
  locks blindly; it does drop a lock when its D-Bus owner exits, but this Chromium was alive.
- **Now (user's pick of three):** `ignore_dbus_inhibit = true` (hypridle then does not even own the ScreenSaver name)
  and the 20-min listener runs `systemd-run --user --unit idle-lock … hypr/idle-lock 1200`: lock at once unless an
  MPRIS player reports Playing or a PipeWire `Stream/Output/Audio` node is `running` (a paused mpv's goes `idle`); while
  something plays it polls every 30 s (`POLL_S`, hand-set, replace with pw-dump --monitor/playerctl --follow) and locks
  once 1200 s passed without playback (as hypridle did after an UnInhibit). `on-resume` stops the unit, so input wins.
  The timeout is ONE hyprlang variable `$LOCK_AFTER_S` (verified expanded in hypridle's "Registered timeout rule").
- **mpv is unaffected:** default `stop-screensaver=yes` = a Wayland idle inhibitor only while PLAYING (released on
  pause; no override in `~/.config/mpv`), honoured by Hyprland only for a visible window. A per-listener
  `ignore_inhibit = true` would have ignored that too (hypridle then uses the input-only idle notification).
- Debug: `journalctl --user -u hypridle` (Idled/Resumed), `journalctl --user -u idle-lock` (why it waited).
  Tests: `tests/idle_lock_test.py`. Not yet seen live end to end (needs 20 min away; first check that log).

### Keyboard
- ZSA Voyager (compact split, no arrow keys)
- Colemak DH layout
- Navigation: Super + neio (focus), Super + Shift + neio (move window)
- **Super+P (`pseudo`) REMOVED Oct 28 2026 (user: kept triggering it by accident).** Pseudotiling shrinks a
  tiled window to its desired size inside its tile. To undo it on a window: `hyprctl dispatch pseudo
  address:<addr>` (toggle; find them with `hyprctl clients -j | jq '.[] | select(.pseudo)'`).
  `dwindle { pseudotile = true }` stays, so the dispatcher still works by hand.

### HDR + Transparency (Fixed Jan 2026)
Use `cm,hdr` in monitor line instead of `cm_enabled = true` in render block.
This gives HDR AND working transparency.

```
monitor=HDMI-A-1,3840x2160@119.88,auto,auto,bitdepth,10,cm,hdr
render { cm_enabled = false }
```

### Style
- Gaps: airy (12 inner, 40 outer)
- Blur: frosted glass (size 6, passes 3)
- Animations: snappy (~2x default speed)

### Screenshots: hypr-screenshot
Script `hypr/hypr-screenshot` (lossless PNG + clipboard + JSON/iTXt metadata).
Modes: `region` (slurp), `full`, `window` (focused window via `hyprctl activewindow -j` + jq), `geometry`.
Binds: `Super+M` region, `Super+Shift+M` full, `Super+Ctrl+M` window.
`window` guards on `*null*` (no focused window).
**Cursor: `window` mode hides it, `region`/`full` still contain it (Nov 9 2026, user).** The old note here said
"no cursor in any mode (grim omits pointer unless `-c`)". That was WRONG on this machine: with
`cursor:no_hardware_cursors = true` (needed, see "Cursor invisible wall" below) the cursor is drawn INTO the
monitor's frame, and Hyprland 0.52's screencopy (`Screencopy.cpp` `renderMon()`) copies that finished frame
(`m_output->state->state().buffer`); grim's `overlay_cursor=0` only skips drawing a second cursor on top.
Fix in `window` mode: `hyprctl keyword cursor:invisible true`, then WAIT for Hyprland's log line
`Hiding the cursor (hl-mandated)` (it reads the option only on its 500 ms `cursorTicker`; the line is printed in
the same call that damages every monitor, so every frame after it is clean), grim, `cursor:invisible false`.
Measured hide latency 43-333 ms (ticker phase). A 1 s deadline without the line → yellow notification and the
sidecar's `cursor` field says "NOT confirmed". flock `$XDG_RUNTIME_DIR/hypr-screenshot-cursor.lock` serialises
two quick shots (else the 2nd reads our temporary `invisible=1` as the user's setting). The EXIT trap (+ INT/TERM/
HUP routed to it) restores the cursor on every path; verified with a fake failing `grim` (rc 1, invisible back to 0).
The cursor reappears on the next ticker (≤ 500 ms; moving the mouse does not speed it up). JSON sidecar field
`cursor` records the state per shot. `hyprctl keyword cursor:*` has no side effects (hits none of
`dispatchKeyword`'s input/border/monitor branches), unlike a plain `hyprctl reload`.
Poll gotcha: `tail | grep -q` under `pipefail` FAILS exactly when grep matches early (tail gets SIGPIPE), so the
script reads `grep -q … < <(tail -c +OFFSET log)`.
**PNG level 1 since Oct 28 2026 (was 9; user: screenshots had a lot of latency).** Measured on the three
4K Dells: `full` (= ALL monitors, 6480x3840) took 8.8 s at level 9 vs 0.8 s at level 1, one monitor 974 vs
202 ms, a 900x600 region 485 vs 94 ms (grim end to end). Everything else in the script costs ~70 ms
(metadata Python + 6 hyprctl calls 59 ms).
**Per-level table (Oct 28 2026), the SAME pixels encoded with grim 1.4.0's exact libpng calls** (8-bit RGB,
`png_set_compression_level`, `PNG_ALL_FILTERS`; one `grim -t ppm` capture, a 40-line C copy of grim's
`write_png.c`, median of 3, nice 0, load ~14). Encode time only (grim adds the capture on top):

| level | all 3 monitors 6480x3840 | one monitor 2160x3840 |
|---|---|---|
| 1 | 424 ms, 8.28 MB | 128 ms, 2.29 MB |
| 2 | 446 ms, 8.07 MB (-2.5 %) | 135 ms, 2.25 MB (-1.6 %) |
| 3 | 524 ms, 7.88 MB (-4.9 %) | 158 ms, 2.21 MB (-3.6 %) |
| 4 | 641 ms, 7.31 MB (-11.6 %) | 221 ms, 2.02 MB (-11.5 %) |
| 5 | 759 ms, 7.18 MB (-13.3 %) | 244 ms, 2.00 MB (-12.4 %) |
| 6 | 1060 ms, 7.08 MB (-14.5 %) | 312 ms, 1.98 MB (-13.4 %) |
| 7 | 1334 ms, 6.99 MB (-15.5 %) | 350 ms, 1.97 MB (-13.8 %) |
| 8 | 2994 ms, 6.90 MB (-16.6 %) | 589 ms, 1.95 MB (-14.5 %) |
| 9 | 6781 ms, 6.88 MB (-16.8 %) | 1194 ms, 1.95 MB (-14.8 %) |

The step at 3→4 is zlib switching from `deflate_fast` (levels 1-3, greedy) to `deflate_slow` (lazy matching);
8 and 9 only lengthen the match search (chain 1024 / 4096). **Correction:** the first measurement said "the
level-9 file was bigger (9.76 vs 8.97 MB)". Wrong: those were two separate captures 8.8 s apart and the
screen content had changed. Compare compression levels on ONE capture, never on two grim runs.
`GRIM_PNG_COMPRESSION` still overrides it. Not measured: key press → slurp overlay (it grabs the pointer).
**Capture flash (Oct 28 2026, user):** after grim succeeds, `hypr/hypr-screenshot-flash ['X,Y WxH']` (no
argument = every monitor) runs in the background: four click-through white strips (5 logical px, alpha 0.9,
quadratic fade over 0.45 s) per monitor the area touches, on the overlay layer, namespace
`hypr-screenshot-flash` (shares the `no_anim` layerrule with `hypr-screenrec`). Monitor geometry comes from
GDK, not hyprctl. Visible ~100 ms after launch. Since it starts after grim, it is never in the picture. To
look at it with grim, use a copy with a longer `DURATION_S` (a 0.45 s fade is gone before grim's ~0.2 s).

### Screen recording: hypr-screenrec (Sep 29 2026)
Script `hypr/hypr-screenrec` (one Python file; tests `tests/hypr_screenrec_test.py`). Same three
modes as the screenshots, plus Alt: `Super+Alt+M` region, `Super+Alt+Shift+M` full (= the FOCUSED
monitor; wf-recorder records one output), `Super+Alt+Ctrl+M` window. Any of the three stops a running
recording (flock `$XDG_RUNTIME_DIR/hypr-screenrec.lock` held by the supervisor; the second press
SIGINTs the supervisor via `hypr-screenrec.json`). Also `geometry 'X,Y WxH'`, `stop`, `loop FILE`.
No audio (wf-recorder records audio only with `-a`). Needs `sudo apt install wf-recorder` (0.4.1).
- **Red frame = recording.** Four click-through GTK3 layer-shell strips (namespace
  `hypr-screenrec`, overlay layer, `no_anim` layerrule) drawn INSIDE the chosen rectangle; the
  capture starts 1 physical px inside the band, so the frame never lands in the video (verified:
  0 frame-red pixels in the edge band of 203 frames). Window mode draws the frame over the
  border/gap so the window itself is recorded. The frame appears BEFORE wf-recorder starts, and
  no frame = no recording (a failed frame aborts with a notification).
- **Why full-output capture + our own crop:** wf-recorder `-g` on a `transform = 1` output
  returned rotated frames of the WRONG AREA. So it records `-o <monitor>` and the ffmpeg chain
  does `crop` in the unrotated 3840x2160 buffer, then `transpose=1` (matches grim to 0.41 grey
  levels). Only transforms 0/1 are implemented; others raise. Regions spanning two monitors raise.
- **Encoder = libx264 superfast crf 16 on the CPU, 60 fps CFR, yuv420p tv-range bt709.** NVENC
  works on GB10 but its `cuCtxCreate` intermittently fails with CUDA_ERROR_OUT_OF_MEMORY on
  spark-1 (the CUDA-context/fragmentation problem), so it is not used. 4K costs: transpose ~1 ms
  and 10-bit RGB→yuv420p ~8 ms per frame (scale-before-transpose is 40 % slower; swscale
  `threads=8` is 3x SLOWER). wf-recorder's first frame arrives ~1.2-2.5 s after start.
- On stop: `.rec.mkv` (crash-safe) is remuxed to `.mp4` (faststart, `h264_metadata` bsf sets
  tv-range/bt709 VUI; packet counts must match before the mkv is deleted) + `.json` sidecar;
  output `~/Videos/screenrecords/`. Path copied with `wl-copy` — **never with pipes attached:
  wl-copy forks a clipboard server that holds them open and hangs the caller** (hit live).
  Records refuse to start below 20 GB free and stop when free space drops below it.
- **Loop cut:** frames shrunk to ~16k grey px, MSE matrix, a cycle (s, P) is scored by mean
  d[s+k, s+P+k] over a whole period divided by the motion inside the cycle (summed-area table).
  Smallest period under score 0.1, best within its run of consecutive periods. Needs ≥2 full
  cycles; recordings >60 s are skipped. Output `-loop.mp4` = exactly one cycle (libx264 slow crf
  17). Synthetic checks: pendulum → full swing not the half; 74.07-frame period → 74; 1.3 cycles →
  refused; seam step within the normal frame-step range. Knobs: `SCREENREC_{DIR,FPS,CRF,
  MIN_FREE_GB,LOOP_MAX_SECONDS,LOOP_MIN_SECONDS}` (MIN_SECONDS repeats the cycle), and
  `SCREENREC_WF_RECORDER`.

### Wallpaper: randomized experiment, one Postgres row a minute (Dec 10 2026)
**`scripts/wallpaper`** (symlinked into `~/.local/bin` as `wallpaper` and `wallpaper-brightness`), run as
**`wallpaper.service`** (user unit, `WantedBy=default.target`; it waits itself until `swww query` answers,
because with lingering the user manager starts long before Hyprland). It replaced `wallpaper-switcher.timer` +
`wallpaper-gradient.py` (removed). User (Dec 10): vary brightness, blue and saturation at the same time on
several timescales, on top of a day/night shift whose timing is randomized; log to Postgres, not JSON; draw at
run time (not a pre-generated schedule) so the settings can be adjusted; feed nootropics' bayes graph.
- **Image** = the day image (`~/Pictures/anime-girl.png`, blue) blended into the night image
  (`wallpaper-night.png` = the SAME picture with channels rotated B,R,G, red) by `night` 0..1. Evening fade
  2 h from 22:00 + a random offset U(-90, +90) min (one draw per evening); morning fade 1 h from 06:00 + U(-60, +60) min (one draw per morning, keyed at midnight; fixed 06:00-07:00 until Dec 21, user).
  Then in linear light (x^2.2) the blue/red gains and the chroma factor, then the Oct-2026 gamma curve.
  Sources are centre-cropped to the Dells' 9:16 first (1260x2240: swww's crop is then a no-op, 3x less work).
  Output `$XDG_RUNTIME_DIR/wallpaper-current.png` (tmpfs). **~1 s per render, re-rendered about every minute
  (the knobs glide).** The script sets `NUMPY_MADVISE_HUGEPAGE=0` before numpy loads: with numpy's huge-page
  madvise a render took 8-17 s on fragmented spark-1 (Dec 12 measurement).
- **Knobs** (log2 units) = base + three parts (`20m`, `3h`, `2d`), each amp x a path that GLIDES linearly from one
  target z ~ U(-1, 1) to the next (user, Dec 12: gradual instead of steps, more combinations and time points).
  Each leg's length is drawn log-uniform from `fade_min` (10-60 min, 1-6 h, 1-3 days), separately per dimension
  and part; the largest change in a minute is ~0.04. **Until Dec 12 ~20:00 the parts were stepped blocks**
  (20 min / 3 h / 2 days aligned at 05:00 local; those draws have `z_from` NULL). A glide's variance is 2/3 of a
  step's (sd x 0.82). `brightness` (gamma level, 1.0 = 0), `blue` (blue/red gain ratio, + = bluer), `saturation`
  (chroma factor). Amps 0.2 / 0.25 / 0.2 per part (Dec 10).
- **Postgres `life_analytics` (spark-1 local, peer auth), schema `wallpaper`:** `settings` (jsonb, every change
  is a new row with a note), `draws` (one row per leg: dim, scale, block_start, block_end, z_from -> z;
  a new leg starts at the old one's end, or at now after a longer gap; the first caller inserts, everyone reads it back), `minutes` (one row a minute: knobs, `parts` jsonb, `night`, the shown image's means in linear
  light `lum`/`red`/`green`/`blue_light`/`chroma`, `screen_on` = not locked and a monitor's DPMS on, `locked`
  = `pidof swaylock`). A minute without a row = the daemon was down. `wallpaper init-db` creates it.
- **CLI:** `wallpaper` = status (knobs, each part now > its target and when the leg ends, tonight's fade, rows in 24 h);
  `wallpaper brightness [LEVEL|+0.2|-0.2|reset]` (= `wallpaper-brightness`, base level, 0.25-4.0);
  `wallpaper set amp.blue.3h 0.3` / `base.saturation 0.2` / `fade.jitter_min 60`, `wallpaper set-range 3h 60 360`
  (a part's leg lengths, minutes; unknown keys refused). Both write a settings row and SIGUSR1 the daemon (applied at once).
- **A monitor black after a hotplug fixes itself within a minute:** each tick checks `swww query` and
  re-applies if any output does not show the image. Logs: `journalctl --user -u wallpaper`.
- **nootropics reads the minutes** (`bayes_graph/ha_export.py` → the environment snapshot) as covariates
  of the ratings, heart rate, HRV and sleep onset: nootropics `scripts/analysis/bayes_graph` README "Screen wallpaper".
**Oct 25 - Dec 10 2026:** `wallpaper-brightness` rendered cached full-size copies per level and the timer
script blended them; level 2.22 reproduced the Oct 3 bright copies pixel-for-pixel.
Oct 3 - Oct 25 the switcher hardcoded those copies (`~/Pictures/*-bright.png`, user: "much brighter"; mean luma
51 → ~115; now redundant). Brightness curve = gamma 1/level (<1 darkens), averaged 50/50 between a hue-preserving
luma-ratio curve (Rec.709 luma) and a per-channel curve: per-channel alone washed the neon out, luma-ratio alone
pushed everything to saturated blue. Swapping the image with `swww img` alone does not stick: the next render
overwrites it. `~/Pictures/wallpaper-current.png` is the old switcher's last output (stale).

### Notifications: swaync (not mako)
Use swaync (SwayNotificationCenter), not mako. Both were enabled causing DBus conflicts.

Fix: `pkill mako && systemctl --user restart swaync`
Permanent: `sudo systemctl --global disable mako.service`

## Ghostty Configuration

- Config: `~/git/dotfiles/ghostty/config` (symlinked)
- Font size 7 is normal for 55" 4K (same PPI as 27" 1080p)
- Transparency works with HDR (using cm,hdr in monitor line)

## Zsh Ctrl+J Fuzzy Directory Jump

Ctrl+J searches directories starting from `~` (home), not current directory.

### Problem
Ctrl+J (fzf_cd) was hanging for several seconds after selecting a directory.

### Root Cause
The for loop `(for d in {1..20}; do find...; done) | fzf` continues after fzf exits.
Each remaining find spawns, gets SIGPIPE, exits - but loop runs all 20 iterations.

### Solution
Added `|| break` to exit loop on SIGPIPE: `find ... 2>/dev/null || break`

Location: `/home/tom/.zshrc` lines 48-56

Note: Same issue exists in fzf-file-widget (Ctrl+A, lines 90-97).

## Bambu Studio on ARM64 (DGX Spark)

### Problem
Bambu Studio only provides x86_64 builds. No native ARM64.

### Failed: box64
WebKit2GTK dependency blocks emulation. Box64 can't handle webkit symbols.

### Working: Docker x86 Emulation
Requires: `qemu-user-static` package.

**Container:** `bambu-studio` (Docker, x86_64 Ubuntu 24.04)
**Launch:** `bambu-studio` or app launcher
**Files:** `~/3d-prints` mounted to `/root/3d-prints` in container

### Cleanup (optional)
- `~/VMs/bambu-studio/` - 5.8GB Ubuntu ISO, not needed
- `~/Applications/x86_64-libs/` - box64 libs, not needed

## Steam Gaming on DGX Spark (ARM64)

### Overview
Canonical built an ARM64 Steam snap using FEX emulator for x86 translation. The DGX Spark is the **primary test device** for this effort.

### Installation
```bash
sudo snap install steam --candidate
```
Requires NVIDIA driver 580.95.05 series.

### Performance (Cyberpunk 2077 @ 1080p)
| Configuration | FPS |
|---------------|-----|
| Medium, no DLSS (Box64) | ~50 |
| Low settings (Proton) | ~100 |
| High + RT Ultra + DLSS 4 + MFG | 175+ |

### Optimal Setup
- Use **Proton 10.0-2 beta** (not Box64)
- Enable **DLSS 4 with Multi-Frame Generation**
- Per-game: Right-click → Properties → Compatibility → Force Proton

### GB10 vs RTX 5090
- Raw performance: GB10 ~1/3 of RTX 5090
- Memory bandwidth: 273 GB/s vs 1,792 GB/s (6.5x slower)
- Advantage: 128GB unified memory (no VRAM limits)

### Confirmed Working Games
- Counter-Strike 2: "Multi-hour sessions, smooth"
- Dota 2, Portal 2: Native Linux, no issues
- Cyberpunk 2077: Works with DLSS/Proton setup

### Free Games for Testing
- **Quake II RTX**: Best ray tracing demo, tiny download
- **Warframe**: Best looking F2P, good Proton support
- **Counter-Strike 2**: Confirmed working on Spark

### References
- https://discourse.ubuntu.com/t/call-for-testing-steam-snap-for-arm64/74719
- https://www.phoronix.com/news/Steam-Snap-ARM64-FEX

## Waybar Spark Cluster Monitoring

### Layout: 7 bars on the MIDDLE Dell only (Jul 13, +vast Jul 22, +nas2 Aug 13 2026)
Config (in `~/git/private/waybar/config`) defines 6 bars, all
`"output": "Unknown-3"` (middle Dell, 1728px logical portrait), all
stacked TOP in config order; last row = "vast" (OR credit, vast credit
+ per-instance
$/h, GPU util %, VRAM used/total G from the instances API
gpu_util/vmem_usage(GB)/gpu_ram(MB), 30s poll; was position bottom
briefly — screen-bottom is a meter away from the top stack, reverted).
Rows: main (UI row, window title max-length 30), spark1, spark2, spark3,
**nas, nas2**, vast — one spark host per row since any pair (~275 chars)
exceeds the ~221-char width at 13px. The nas row USED to need
`window#waybar.nas * { font-size: 12px; }`; that override is GONE since the
Aug 13 2026 split (below).
Bars no longer appear on the TV/outer Dells (they reserve no top space).
**★ NAS SPLIT ACROSS TWO ROWS (Aug 13 2026) — shrinking the font was the wrong fix.**
Adding the RCL group pushed the nas row to 323 chars; 12px silently CLIPPED the
trailing staleness age (the one field that tells you the probe is dead, so a bad
thing to lose quietly). First attempt dropped the font to 10px; user's call was to
put the font BACK UP and add a row instead — correct, since the row would just
re-outgrow any font. Now: **`nas` = system (CPU/MEM/IO/swap/DSK/net/age),
`nas2` = bcachefs storage (CMP + per-algo, DST, RCL, ERR, SSD/HDD throughput)**,
~130 chars each, both at the global 13px with no per-bar override.
**★ Sep 6 2026: SEVEN rows — `fg:<target>` added, congestion split out.** Row 6
now ends with the pool-wide `foreground_target` (`fg:ssd` plain, `fg:hdd`
yellow = the governor or a human parked writes on HDD, red `fg:?` unreadable),
carried as the 4th `|` slot of the `optv` field so the 42-field cache format
did not change. The per-device congestion segment moved to a NEW row 8
(`nas-row.sh 8`, bar `nas8` placed directly ABOVE `nas6` in the private
config) so the last row is pure bcachefs stats (user request). Display order:
2=BW 3=IOPS 4=LAT 7=UTIL 5=FILL/TEMP 8=congestion 6=cmp+backlog+fg.
**★ RE-SPLIT INTO SIX ROWS, GROUPED BY METRIC (Aug 31-Sep 1 2026).** The
device-grouped row read "opt 40MB SSD 10MB" — the Optane figure LOOKED like
the SSD's. Rows then: 2=BW 3=IOPS 4=LAT 7=UTIL 5=FILL/TEMP 6=cmp+backlog
(Sep 3: relabeled explicit — "cmp saved X@Yx (lz4/zstd/raw)  moved N M/s
promoted N/s  backlog: repl/ec/recmpr/destage +misc  <dev> cong N% rd Nms";
the promote rate needs a data_read_promote counter the probe now ships,
cache 41→42 fields); each =
by-type aggregate (opt/ssd/hdd) then `│` then per device (e1-e8 l1 l2 op);
display order comes from the CONFIG (private repo), not the numbers.
**Latency units are adaptive since Sep 20 2026:** LAT row and the congestion row's `rd`
print `<1000 µs` as `NNNNµs` and above as `N.Nms` (awk `fl()`, if/else not `?:` for mawk);
the probe always shipped integer µs, only the `%.1fms` display hid the Optane's ~16-19 µs
median as `0.0`. The LAT row lost its trailing `ms` unit (units are per value now); width
168 → 189 chars, still under the ~221 capacity.
**Reconcile phase on row 6 (Sep 20 2026):** the 6th `|` slot of `optv` carries the first
line of the pool's top-level `reconcile_status` file, packed `scan:<type>:<pct>:<done>/<total>`
(bcachefs's own `bch2_progress` node count — printed only for fs/metadata scans; device/inum
scans pack `-`), `proc:<prio>_<kind>`, `wait` or `between`. Rendered after `promoted N/s`:
yellow `scan fs 2% 20.7k/1.01M nodes` while scanning (the mover moves nothing until the scan
ends), plain `proc normal_logical` while working, nothing otherwise. Row 6 = 194 visible chars.
Cache format still 42 fields (slot packing, same trick as `fg:`).
**Row 6 is FIXED-WIDTH since Sep 20 2026 (user: the items kept moving):** `hb()` always
prints 5 chars right-aligned, `moved %4d`, cmp/lz4/zstd/raw `%5.1fT`, scan `%3d%%` with
`%5.1fk`/`%5.2fM` counts, and `+misc` is ALWAYS printed (yellow only when nonzero) so the
items after it never shift. Verified: three consecutive renders, identical width and identical
column for every label. Width 209 visible + up to 5 for the stale suffix < ~221. Rule for any
future row-6 field: pad it; never let a value's width depend on its magnitude.
**Right-edge cut-off on BW/IOPS FIXED Sep 20 2026 (user screenshot):** two causes. (1) the
short-name rule `sub(/^ssd\.lexar/,"l")` silently stopped matching after the Sep 6 relabel to
`ssd.nand.lexarN`, so both Lexars printed 15-char names on every per-device row (BW 224, IOPS
253 visible chars vs the ~221 capacity) — now `/^ssd\.(nand\.)?lexar/`. (2) on the four rows
that open with type aggregates (BW/IOPS/LAT/UTIL) the per-device `op` entry repeated the `opt`
aggregate verbatim (single-member group) — dropped there, kept on FILL/TEMP. Widths after:
BW 185, IOPS 211, LAT 152, FILL 167, row6 209, UTIL 127, cong 74. IOPS is the tightest row
(aggregates %5d because the Optane already does 11k reads/s). Check widths with
`sed 's/<[^>]*>//g' /tmp/spark_nas.rowN | wc -m` after any change.
Arrows follow the into-device convention (w↓ r↑, write first — matches net
rx↓/tx↑; row2/3 had it inverted for a day). UTIL ≥90% renders red.
Optane matched by `/optane/` SUBSTRING, never a `^ssd`/label prefix — its
label moved optane.meta1 → ssd.optane1 (so `metadata_target=ssd` spans it)
and prefix matching silently folded it into the ssd aggregate.
NVMe temp = `device/hwmonN/temp1_input`; SATA drivetemp NESTS it at
`device/hwmon/hwmonN/` — the probe globs both.
**Only ONE SSH probe still runs:** `spark.sh nas` renders all rows and writes
`/tmp/spark_nas.rowN`; the generic `waybar/nas-row.sh <n>` (nas-row2.sh is
GONE) displays one file and shows red if missing or >30s stale. Do NOT give
any nas row its own probe — the NAS answers slowly under pool load and this
would multiply the SSH pressure on it. Adjacent GTK labels have NO gap of their own, so any module
sharing a bar needs an explicit `margin-right` (the vast row rendered as
`m$202.89VAST $26.44 30hvast:` until `#custom-openrouter, #custom-vast` got one).
Width-measuring recipe kept because it is reusable. Measure width
empirically instead of guessing at em-ratios — screenshot the row with
`grim -g "1728,2256 1728x26"` (bar rows are 24 LOGICAL px from the monitor's y:
main 2160, spark1 2184, spark2 2208, spark3 2232, nas 2256, nas2 2280, vast 2304)
and find the
rightmost lit column with PIL. Measured px/char on the 1728px portrait Dell (2149px
usable): 8px=4.81, 10px=5.77, 11px=6.57, 12px=6.67 → capacity 447/372/327/322 chars.
**11px and 12px nearly tie** (hinting snaps the advance) — so shaving a font size is
often worth ~nothing; add a row instead. `#custom-nas`/`#custom-nas2` also burn 28
logical px each on `padding: 0 8px` + `margin-right: 12px` (~5 chars) if more room is
ever needed. Gotcha: screenshot in a SEPARATE tool call from the waybar
relaunch — grim fired immediately after `hyprctl dispatch exec waybar` caught a frame
rendered before the new CSS applied, which read as "the selector doesn't work".
**SIGUSR2 reloads CSS but NOT bar structure** — config changes (outputs,
bar count) need a full waybar restart (`pkill -x waybar && waybar &`).
SIGUSR2 with the multi-bar config also logs "Cannot merge config" and
later SEGFAULTed on hyprctl reload — avoid it, always full-restart.
**nas8 row also carries `custom/pgwal` (Sep 29 2026):** `~/git/private/waybar/pg-wal.sh` (symlinked,
PRIVATE: it reads the nas-postgres URL from `~/.config/idea_rank/nas-postgres.env`, never printed) shows
`WAL flush <avg fsync> <flushes/s> <bytes>/write <MB/s>` from `pg_stat_wal` deltas between runs (interval
30 s; state in `$XDG_RUNTIME_DIR/waybar-pgwal.state`; runs <10 s apart repeat the last rendering). One psql
connection per run, no SSH. Flush >=100 ms yellow, >=1 s red; query failure = red `WAL ?` with the error
in the tooltip. `#custom-pgwal { margin-left: 16px; }`; nas8's `min-length` 122 keeps it at a fixed x.
**Durability on the FILL/TEMP row (Oct 2 2026, user):** each SSD member's entry ends with its
bcachefs durability, `l1 93%/41° dur2  l2 93%/37° dur2  op 87%/37° dur1` (lexar2 = the Optane btree
lever: 1 = on, 2 = off or tripped by the NAS guard). Shipped as a 9th `:` subfield of each `devs`
entry (`…:temp_mC:durability`, from `dev-*/durability`), so the 42-field cache format did not change;
`-1` or a missing subfield renders red `dur?`. Row 5 = 157 visible chars. **Trap hit while adding it:
an apostrophe in a comment inside the embedded awk program ends the shell's single-quoted string**
(`bash -n` then reports a syntax error lines further down, and every NAS row stops updating).
**Row 9 = Optane + reconcile backlog with 1-minute deltas (Sep 29 2026, user):** bar `nas9` (after
`nas6`, two lines tall), `nas-row.sh 9 2` (two-line waybar JSON; a plain second line would be the
tooltip). Line 1: `Optane 566G  data 216G  uses 475G  read cache 13G  free 78G   backlog  repl 133M
ec 1.6T  recmpr 2.9T  destage 39G  misc 89G`; line 2: `Δ 1 min` and the actual change over 60 s, each
right-aligned under its value (line 2 is built from the same label list as line 1, labels ASCII because
awk counts bytes; `Δ` sits in a fixed 18-char lead). History: `/tmp/spark_nas.hist9` (successful probes
only, 10 min). Optane: data = fs-usage "used" (durable, ~all btree); uses = size - free - cached (CoW
btree ≈ 2x data); read cache = promote copies made on read, not durable (Postgres data: the Optane is
promote_target only for pgdata); free = 7th `optv` slot (free buckets x bucket_size). Backlog = the
"Pending reconcile" data column (repl/ec/recmpr/destage, misc = other+metadata, yellow if >0); it LEFT
row 6, which now ends with the reconcile phase and `fg:`. The FILL/TEMP row (5) is single-line again.
**DSK shows FREE space since Oct 11 2026 (user: "for each machine, please let it show how much disk space is
free"):** the probe's disk field is `pct|avail` (`df -h --output=avail`; it was `--output=used`), rendered
`DSK<bar> 422G free`: the bar is still % used (red above 90 %), the label is what is left. All DSK variants pad to
23 chars (was 18); spark rows 148 → 153 visible chars. The NAS row's value is /pool.
**Waybar IPC fix (Jul 13):** this waybar build looks for the Hyprland
socket in `/tmp/hypr/` (Hyprland puts it in `$XDG_RUNTIME_DIR/hypr/`) —
without the symlink the workspaces/window modules silently get NO data.
`exec-once = ln -sfn $XDG_RUNTIME_DIR/hypr /tmp/hypr` in hyprland.conf.

### Memory rows + vLLM row (Dec 1 2026, user)
Scripts PRIVATE in `~/git/private/waybar/` (symlinked into `~/.config/waybar/`); only their CSS is here
(`#custom-spark1mem` … `#custom-nasmem`, `#custom-vllm`: same `padding: 0 8px` as the device rows).
- **One memory row right below each device row** (`memrow.py HOST`, 5 s): what holds how much RESIDENT RAM
  (cgroup `anon + shmem`; swapped-out pages do not count, user) plus GPU memory (NVML per process; was
  `nvidia-smi -q -x` until Dec 15, same pids and MiB), per container / service / program, biggest first.
  **Long-lived since Dec 15:** no `interval`; `memcollect.py --loop 5` runs ONCE per host (over one ssh, under
  `flock -w 8`) and memrow.py renders each line; no line within 5 + timeout s = the red no-data row.
  `memrow.py` is symlinked into `~/.config/waybar/`, so an edit reaches the RUNNING bar at its next restart of the
  module: a long-lived script under a config that still has `interval` piles up (hit Dec 15). Test:
  `python3 ~/git/private/waybar/memrow_test.py` (byte-identical to the one-shot d467060 rendering). GB10 GPU memory is in no cgroup or RSS counter,
  so it is added. Dim pseudo-entries `kernel`, `zswap`, `reserve` (what MemAvailable holds back), `other`
  make the row add up to MemTotal − MemAvailable, the MEM bar's figure. Full method + numbers:
  `~/claude-notes/hyprland-desktop.md` 2026-12-01.
- **vLLM row** below spark-2's memory row (`vllm.py`, 2 s): running/waiting, KV bar, preemptions in 60 min,
  enc/dec tok/s, all from ONE Prometheus query; enc = computed prompt tokens, which matches vLLM's own
  "Avg prompt throughput" log line.
- Both print red "no data · last ok N s ago" on any failure, never old numbers.
- **Row capacity at 13px = ~228 chars** (9.4 physical px/char measured with grim, Dec 1); keep rows ≤ ~210.
- **Fixed-column fields: `label value unit` one space apart, padding AFTER the unit** (user, Dec 9; `vllm.py`
  `cell()`). Right-aligned values sat closer to the next label than their own (`preempt/60m   0  enc`).

### Cursor invisible wall on rotated Dells (fixed Jul 13)
NVIDIA hw cursor plane rejects positions on transformed+fractional-scale
outputs → mouse hits invisible walls (stuck at x=3888 mid-Dell; absolute
warps worked, relative motion clamped). Fix: `cursor {
no_hardware_cursors = true }` in hyprland.conf (SW cursor, negligible cost).

**Since Dec 15 2026 the spark rows run `waybar/spark-row.py <host>`** (one long-lived process per row, no
`interval`: it prints a line per second; `restart-interval` 2). spark.sh forked ~70 processes per row per second
(~0.3 of spark-1's cores for three rows); spark-row.py costs ~0.005 core per row. `spark-probe.py` = spark.sh's
`cmd` for a host without bcachefs, read from /proc, /sys and NVML (remote: run over ONE long-lived ssh, `--loop`,
a block per second; a silent ssh is restarted after 5 s). The rendering is a port of spark.sh's non-NAS path and
writes the same `/tmp/spark_<host>` cache, so `spark.sh` can take a row back by editing the private config.
**Any change to spark.sh's spark-row rendering must be made in spark-row.py too:** `tests/spark_row_test.py`
runs both on the same probe/cache/clock/PDU/watchdog inputs and compares byte for byte.
`custom/nas` still runs **`spark.sh nas`** (5 s). The `spark1.sh`/`spark2.sh`/`spark3.sh` symlinks are legacy/unused.
Waybar total ~18 % of a core after the memory rows went long-lived too (Dec 15; was 64 % that morning): spark-1's
memory collector 2.2 % (its /proc walk), vllm.py 3.5 %, spark.sh nas 2.6 %, temp.sh 2 %, waybar itself 3 %.
`spark.sh` parses a fixed positional cache at `/tmp/spark_<host>` (**41
fields on the NAS since Aug 31** — appended `devs` = per-bcachefs-device
`label:reads:writes:sec_rd:sec_wr:io_ticks:fill%:lat_us:temp_mC` packed
`|`-list, and `optv` = optane used|size|temp; older hosts still hit the
38/39-field cases); changing emitted fields means updating `cmd`, the
success `read`, the cache `echo`, and the `case $(... wc -w)` blocks —
fragile, so prefer repurposing slots. One transition cycle after a field
change computes garbage deltas from the old cache layout — clamp, don't
trust, the first sample.

### CPU Calculation
Must count `iowait` ($6) as idle, not just `idle` ($5):
```
100-(($5+$6)*100/($2+$3+$4+$5+$6+$7+$8))
```

### NAS disk = bcachefs `/pool` (fixed Jul 2026)
After the NAS Debian reinstall, the data pool moved from UGOS `/volume1` to
**bcachefs `/pool`** (2× Lexar SSD + 2× Exos HDD; tiered foreground/promote→ssd,
background→hdd; 2× replicas; lz4+zstd).
- **DSK** was silently showing `df /` (110 GB OS disk, ~14%) because the old
  `[ -d /volume1 ] && disk=/volume1` fell through to `/`. Now checks `/proc/mounts`
  for `/pool` then `/volume1` → reports the real pool (~3%). **Non-silent**: if a
  pool dir exists but is NOT mounted (mount failure), cmd emits `-1` and DSK renders
  red `DSK NO-POOL` instead of silently reporting `/`. Sparks legitimately use `/`.
  The DSK label shows human-readable **used storage** (e.g. `7.7T`), not %, next to
  the fill bar; the probe emits `pct|used` packed into the one disk field (`d` var
  split client-side on `|`), so DSK didn't grow the field count (it later grew
  26→38 for bcachefs IO rates + per-algo compression — below).
- `md1`/`md2` RAID devices are gone (only `md127`, the read-only old RAID6). The
  NAS module packs **16 bcachefs metrics** into the cache: slots 20-23 = `bc_saved`
  (compression saved GiB), `du` (cumulative `data_update`+`reconcile_data` bytes → DST rate),
  `bc_ratio` (blended ratio ×100), `bc_backlog` (**re-used Aug 13 2026 for the RCL group** —
  was vestigial after RB was dropped; now holds `bcachefs fs usage` "Pending reconcile"
  bytes packed `replicas|compression|target|other|metadata`, the `d`-field `pct|used|ssd`
  packing trick reused so the field count stayed 38 and no `case wc -w` arm changed);
  slots 26-32
  (grew format 26→33) = SSD/HDD tier cumulative sectors r/w (throughput), HDD
  writes-completed & ms-writing (write await, diskstats fields 8/11), and summed
  per-drive `dev-*/io_errors` (read+write+checksum, creation-section → `errs`); slots 33-37
  = per-algo compression from `compression_stats` (`lz4log lz4r zstdlog zstdr inclog`:
  lz4/zstd logical-GiB + ratio×100, incompressible logical-GiB).
  Displayed (NAS only): `CMP:<saved>/<ratio>x lz4 <log>T/<r>x zstd <log>T/<r>x inc <log>T DST:<rate>M`
  (overall saved/ratio kept, PLUS per-algo logical size + ratio; lz4=pending-zstd-recompress,
  inc=incompressible) then `RCL r<repl> c<cmpr> t<tgt>` (Aug 13 2026 — bcachefs
  **Pending reconcile** backlog: r=extra copies owed by the 3x build, c=awaiting
  lz4→zstd recompress, t=on the wrong target device i.e. SSD→HDD destage; a yellow
  `+<n>` appends if any other category — checksum/erasure_code/high_priority/pending/
  stripes — or the metadata column goes nonzero, so unusual states surface without
  spending width when they are zero) then
  `SSD <w>↓<r>↑MB HDD <w>↓<r>↑MB <await>ms` — writes↓ on the LEFT, reads↑ on the RIGHT
  (user pref; note this is OPPOSITE the network rx/tx ↓↑ at the bar's end), fixed-width
  %4d MB/s columns so digits change in place without shifting layout, + HDD write await.
  Plus a red `ERR:<n>` shown only when summed drive io_errors > 0 (silent when healthy).
- **CG group added Aug 17 2026 (cache format 38→39 fields).** Field 39 = `cgv`,
  packed `lexar1:<congested%>:<median_read_us>|lexar2:...` from bcachefs
  `dev-*/congested` (lines `current: NN%` + `median read latency: <v> <us|ms|s>`,
  units normalized to µs remote-side). Rendered on nas2 as verbose PER-DRIVE
  segments (user request Aug 17: no mental decoding): `lexar1 congested  89%
  read  2.0ms lexar2 congested  77% read  3.0ms`, each segment individually
  **yellow (was red until Sep 9 2026 — user: high congestion is not critical,
  it only throttles promotes onto that device)** when ITS congested ≥50% or
  median read ≥3 ms (the sick drive lights up, not the group); red
  `congestion:?` stays red when the sysfs read fails (non-silent).
  Segments sort by label so lexar1 always leads (glob order is dev-1=lexar2
  first). Row measured 196 visible chars, 193 physical px margin via the grim
  recipe — fits with room for the stale suffix. Motivation: `IO:%`
  (io-PSI avg60) reads the same for busy-and-fine vs congested, and the NAS
  kernel 7.1.3 diskstats bug poisons w_await/aqu-sz (see ~/CLAUDE.md) — the
  bcachefs congested score is a latency-over-threshold vote by the fs itself and
  the median read latency is the actual congestion mechanism (btree read
  pressure). NB the % is relative to each device's OWN adaptive threshold —
  lexar1 vs lexar2 percentages are not directly comparable; the rd ms are.
  Sparks emit `-1` for the field (constant count); old 38-word caches still
  parse via the kept 38 arm.
  Dropped the old `bc_ssd` SSD-share (redundant with DSK-field `SSD:<fill>%`) and the RB field.
- **Sysfs sources changed with the DKMS bcachefs upgrade (Jul 2026):** the old
  monolithic `internal/accounting` file is GONE — `rebalance` → `reconcile` refactor.
  New non-root sources under `/sys/fs/bcachefs/<uuid>/`: `compression_stats` (human
  `T/G/M/k` — `tb()` awk parses suffix→bytes; per-algo logical(uncompressed)+ratio for
  lz4/zstd/incompressible extracted directly for display; `bc_saved` gate still =
  Σ(uncompressed−compressed) over lz4+zstd), `counters/data_update`+`counters/reconcile_data`
  "since mount" summed (DST = background-movement rate: copygc + reconcile). **RB was
  DROPPED (Jul 8):** `reconcile_scan_pending` (its old source) tracks only the SCAN queue
  — it stays 0 once the scan has found the work, NOT pending bytes — so it read 0 while
  reconcile churned 8T of `reconcile_data`. Misleading; `reconcile_data` in DST captures
  the activity instead. **"exposes no clean rebalance-backlog counter" was WRONG (fixed
  Aug 13 2026)** — it is not in sysfs, but the **CLI** has it: `bcachefs fs usage /pool`
  prints a `Pending reconcile:` section (`data`/`metadata` columns × up to 8 category
  rows: replicas, checksum, erasure_code, compression, target, high_priority, pending,
  stripes). That IS the real backlog, and it is now the RCL group. Parse gotchas: only
  **nonzero rows are printed**, so the parser must be name-keyed and treat absent rows
  as 0 (never positional); plain `fs usage` gives raw bytes (format client-side), `-h`
  gives `864M`/`2.36T`; the section ends at the first blank line. Both NAS builds
  (`/usr/local/sbin/bcachefs`, `~/.local/bin/bcachefs`) agree. Costs 70-95 ms and the
  probe **already ran it** for the SSD fill %, so the call is hoisted into `$FU` and
  both consumers read that — no extra remote work.
  Symptom of the break: `find -name accounting` empty → whole bcachefs block (gated on
  `bc_saved≥0`) vanished = "RB no longer showing".
- Per-tier throughput sums `/proc/diskstats` sectors ($6 read, $10 written, ×512)
  by bcachefs **label** (`ssd.*`/`hdd.*`) resolved from `dev-*/label`+`dev-*/block` —
  robust to `sdh`/`sdi` renumbering across reboots. Rates = cache deltas over
  `rate_dt` (same machinery as network rx/tx), clamped ≥0. HDD **write await** =
  Δms-writing/Δwrites-completed (fields 11/8) = tier saturation signal (~1ms cache-ack
  when idle → 10s-100s ms under load; measures device-ack, NOT platter durability
  unless the write is FUA/flush). Sparks emit defaults
  (constant field count) and gate the whole block off (`host==nas`).
- **bcachefs CLI: INSTALLED since Jul 2026 — the "NOT installed" note below is STALE**
  (kept for the why-no-apt-package reasoning). Two builds exist on the NAS:
  `/usr/local/sbin/bcachefs` (root, Jul 3) and `~/.local/bin/bcachefs` →
  `~/bcachefs-tools/bcachefs` (Jul 5, the one `spark.sh` calls; the probe tests
  `-x ~/.local/bin/bcachefs`). Output identical between them. Historical reason it
  had to be built by hand: Debian 13 (trixie) **dropped `bcachefs-tools`**
  (2025 upstream/Rust-version split), so no apt package. Build deps ARE present
  (cargo 1.85, rustc, libclang-dev). Install = build from source:
  `git clone --depth 1 https://github.com/koverstreet/bcachefs-tools && cd
  bcachefs-tools && nice -n19 make -j2 && sudo make install`. (Agent auto-mode
  blocks the git-clone+make as untrusted-code integration — run it manually.)
  CLI mostly pretty-prints the same accounting we already read from sysfs; the
  only extras are per-device free space + fragmentation via `bcachefs fs usage -h`.

### SSH probe stalls when NAS is loaded (fixed Jul 2026)
When codex's recovery copy loaded the NAS, the bar sat stale for 20+ min
(`963s!`, `1486s!`). Two causes in `ssh_opts`, both in play (verified 0/8 → 8/8):
1. `ServerAliveInterval=1 ServerAliveCountMax=1` dropped the connection after ONE
   second of unresponsiveness — a busy-but-reachable host gets declared dead.
2. `ControlPath=none` forced a fresh TCP+handshake per probe; under load a fresh
   connect fails, but a new channel on the warm multiplexed master (from
   `~/.ssh/config`, `ControlMaster auto` + `ControlPersist`) is instant.
Fix: removed both — reuse the master, no aggressive keepalive. Dead-host detection
still bounded by `timeout --kill-after=1s $ssh_timeout` + `ConnectTimeout`. NOT a
network/DNS/auth issue (ping 1.7ms, bare ssh 0.01s, cmd runs 0.03s on the NAS).

### NAS rows BW/IOPS/LAT/UTIL/FILL flickering to "n/a" (fixed Oct 8 2026)
Cause: the probe ran into its 5 s ssh timeout (`ssh_timeout=5`), every run 5.1-5.2 s. The per-device
loop (`DV`) read every member's `hwmon*/temp1_input`; on SATA disks drivetemp sends a live SMART
command, and the failing `hdd.exos3` (sdb, growing bad sectors) answered after ~2.8 s (others 30-175
ms). `timeout` then killed ssh mid-output, and the PARTIAL output parsed as a success: fields up to
`cgv` were filled, `devs` defaulted to -1, so exactly the five rows built from `devs` printed "n/a"
while congestion/cmp/Optane looked fine. Three fixes:
1. HDD temperatures come from the NAS SMART textfile `/var/lib/prometheus/node-exporter/nas_smart.prom`
   (`nas_smart_temperature_celsius{disk="sdX"}`, world-readable, refreshed by the NAS collector), never
   from drivetemp; NVMe hwmon reads stay (2-26 ms). The probe never touches the HDDs any more.
2. The remote cmd ends with `echo PROBE_END`; output without it is a FAILED probe (`data=""`), so a
   cut-off probe can never half-parse again (applies to every host).
3. **No cached values on screen (user, Oct 8: old numbers look current while diagnosing).** A failed
   probe (`fetch_ok=0`) makes `spark.sh` print only red `<host>: no data, last probe ok Ns ago` (plus
   the PDU/cycle parts, which have their own sources) and write red `rowN: no data, probe failed` into
   every NAS row file; and `nas-row.sh` replaces a row file older than `NAS_ROW_STALE` (now 15 s, was
   30 s with the old content + red age) with red `rowN: no data for Ns (spark.sh nas not writing)`.
   The cache still supplies the PREVIOUS sample for rates (CPU %, network, per-device deltas), but
   no cached value is ever displayed. Verified: normal probe, a fake failing `ssh` on PATH, and an
   over-age row file. Before this, a failed probe showed every cached value with only a red
   `Ns!` at the far right edge of the row.
Result: probe 0.6-0.8 s (was 5.1-5.2 s). The probe also no longer queues a SMART command every 5 s
behind a failing disk's error recovery.
**Oct 9 2026: NAS `ssh_timeout` 5 → 10 s, `outer_timeout` 13 s (c444436).** After the ENOSPC outage
the NAS ran at load ~63 with IO pressure `full` 27-38 %, and the rows kept showing "no data, probe
failed". Each part of the probe stayed fast (117 timed rounds, none ≥ 500 ms), but whole runs
sometimes stalled past 5 s (1 in 12 at 5,047 ms), outside the measured commands. With 10 s: 15/15
OK. A failed probe still shows no values; the longer timeout only delays the red row by up to 5 s.
**Oct 10 2026: the remaining "no data, probe failed" = bcachefs `sb_lock` stalls.** Every sysfs OPTION read
in the probe (`dev-*/label` 4× per member, `dev-*/durability`, `options/foreground_target`) and `bcachefs fs
usage` (superblock-read ioctl) waits on the pool's `sb_lock`, which superblock-write bursts hold for up to ~40 s
at a time (Oct 8-9; Oct 10 15:46-16:30Z after the Optane re-add), so the 10 s budget runs out. The Oct 9 timed
rounds missed it because the stalls are bursty. Lock-free sources: `internal/disk_groups` (label → block devices,
e.g. `19: ssd.optane.optane1 devs nvme1n1p2`), `dev-*/alloc_debug`, `congested`, `reconcile_status`.
**Fixed Oct 10 (user):** labels come from `internal/disk_groups` (deepest group listing the block device);
`fs usage`, durability, bucket_size, io_errors and fg run in ONE background job (`/dev/shm/spark-sb.*`, removed
after; a late job writes into the unlinked file) with a 3 s deadline. A stall turns only those fields red: `SSD:?`,
fill `?%`, `dur?`, `fg:?`, `ERR:?`, row-9 Optane/backlog `?`. Row 9 now logs every successful probe (unknown = -1);
before, a probe without backlog and Optane values added no line and the previous sample stayed on screen.
Verified: real run 0.5 s; stall simulated with a fake `ssh` on PATH that prepends `sleep 5` to the job: 3.5 s,
same 39 fields, no temp files left. Notes: bcachefs_admin "2026-10-10 16:09-16:40Z", BOARD 20.

### X modules on the main bar: IMP graph + FOL (Oct 15 2026)
**REV/RUN/NXT removed (user: X stopped the payment program); `waybar/revenue.sh` deleted.**
`impressions.sh` is JSON now (`return-type: json` in the private config): `IMP 12k→22k` plus a
24-glyph graph of impressions gained per hour (tooltip: the hourly figures). New
`followers.sh` (interval 300): `FOL +134 ▂▄▁▃▃▂█` = net new followers over 7 days + one glyph
per 24 h span ending now (follows − unfollows; X only reports the count). Logic for both lives in
`~/git/x_twitter_production` (`revenue_model --waybar-impressions`, `follower_growth --waybar`).
Failures print red `IMP ?` / `FOL ?` JSON, never old numbers. CSS: `#custom-impressions`
min-width 290px, `#custom-followers` 140px (the `#custom-revenue` rule is gone). The main bar
had ~10 chars more room after the swap; no extra row was needed.

### OpenRouter module (`waybar/openrouter.sh`)
Shows `OR $<balance> d$<day> w$<week> m$<month>` (Aug 13 2026; was balance only).
**API map — what is actually available with a NORMAL key:**
- `GET /api/v1/credits` → `total_credits`, `total_usage` (ACCOUNT-wide). Balance = diff.
- `GET /api/v1/key` (also reachable as `/api/v1/auth/key`) → `usage_daily`,
  `usage_weekly`, `usage_monthly`, the `byok_usage_*` quartet, `limit` /
  `limit_reset` / `limit_remaining`, `is_free_tier`, `label`. **PER-KEY**, and BYOK
  spend is excluded from the credit figures (it costs no credits).
- `GET /api/v1/activity` → 403 with a normal key. **UNLOCKED Aug 15 2026**: the key
  `OPENROUTER_MANAGEMENT_API_KEY` in `~/.env_api_keys` works. Returns one row per
  **UTC day × model × endpoint × provider**: `usage`, `requests`, `prompt_tokens`,
  `completion_tokens`, `reasoning_tokens`, `byok_*`, `model`, `model_permaslug`,
  `provider_name`, `endpoint_id`. This is the ONLY per-model spend source.
  **Still not a rolling window, and not even today**: COMPLETED UTC days only (a
  `?date=<today>` filter is rejected: "Date must be within the last 30 (completed)
  UTC days"). Exported by `scripts/cloud-spend-exporter.py`; see `~/CLAUDE.md` for
  the metric names and the timestamp series that says which day they describe.
**★ `usage_daily` is CALENDAR, not rolling.** Docs: "OpenRouter credit usage (in USD)
for the current UTC day" (week = current UTC Mon-Sun, month = current UTC month) —
it resets at UTC midnight, matching `limit_reset`'s documented daily/weekly/monthly
cycles. So `d$` is *today so far*, NOT the last 24 h; near UTC midnight it drops to
~0 without spending having stopped. A genuine rolling 24 h would have to be
reconstructed locally by sampling the cumulative `usage` field (the module already
polls every 300 s, so differencing against a ~24 h-old sample would work) — not built.
Balance is colored red under 1 day of the current day's burn, yellow under 3.
**Rolling 24h IS shown (`24h$`), computed locally (Aug 13 2026):** each 300 s run
appends `epoch usage` (the cumulative per-key counter) to
`~/.local/state/waybar-openrouter/usage.tsv`, prunes past 30 h, and differences
against the NEWEST sample that is still ≥24 h old. Prune horizon is 30 h not 24 h
so the reference sample survives short gaps. Shows `24h—` until the history is
long enough — never a partial window passed off as a full day — and red `24h!` if
the state file can't be written (distinct failure from "no history yet"). Once
`cloud-spend-exporter` has run a day, `increase(openrouter_usage_total_usd[24h])`
in Prometheus gives the same number without the local file; the module keeps its
own copy so the bar does not depend on Prometheus being up.

### Vast module (`waybar/vast.sh`)
`VAST $<credit> <runway>h`, e.g. `VAST $26.34 30h`. **Colour is driven by RUNWAY,
not a flat dollar threshold** (Aug 13 2026) — Vast DESTROYS instances when credit
hits zero, so $20 is comfortable at $0.10/h and nearly spent at $2/h. Runway =
credit / Σ`dph_total` over instances with `actual_status == "running"`, which
means the module now hits BOTH `users/current/` and `instances/`. Red under 12 h,
yellow under 48 h, and red under $5 only while something is burning. **An idle
account is never coloured (Sep 9 2026, user request): with nothing running the
balance cannot drain, so the old "always red under $5" was a permanent false
alarm.** The runway suffix is omitted while nothing is running — an idle
account has no meaningful runway.

### ROSpider battery module (`waybar/rospider.sh`, Sep 8 2026)
`custom/rospider` on the MAIN bar (modules-right, before weather; private
config), 60 s, `signal: 7`, JSON. Reads the hexapod's
`/ros_robot_controller/battery` (millivolts) over `ssh rospider` + the
vendor docker/zsh recipe (see `~/git/rospider/CLAUDE.md`), maps a 3S LiPo
table (12.6 V=100 % … 10.0 V=0 %, the board's alarm level) to `🕷 NN%`,
class `warning` <40 % (yellow) / `critical` <20 % (red, bold). **Empty
output = hidden**: a 2 s `/dev/tcp` probe of port 22 first, so a powered-off
robot costs nothing (without it the ssh path burned the full 15 s timeout).
`ROSPIDER_MV=11500 ~/.config/waybar/rospider.sh` tests the formatting offline.

### Weather module (`waybar/weather.sh`)
Open-Meteo (no API key), coords for Mering. **Boot-resilience fix (Jul 30
2026):** after a reboot the module stayed BLANK >5 min — waybar's
`interval:300` did NOT self-heal from the boot-time network gap (network
not up when waybar ran the module at boot+1s). Fix = the script now retries
the fetch up to 8×/5s (~35s) WITHIN one run, so the single boot invocation
rides out the gap instead of relying on the interval. Still prints `wx ?`
on genuine failure (no silent cache fallback — keeps failures visible).
Broad `except Exception` narrowed to `(KeyError,ValueError,TypeError,
JSONDecodeError)`. Manual recover if ever blank: `kill -USR2 $(pgrep -x waybar)`.

## `nft-drift-watch` — the live nftables ruleset vs `/etc/nftables.conf`, every minute (Sep 20 2026)

`scripts/nft-drift-watch` (+ `systemd/user/nft-drift-watch.service`, `tests/nft_drift_watch_test.py`).
Third time a runtime-inserted `iifname "enP7s7" accept` (handle 19, above the drop) opened spark-1's
whole wired LAN — origin still unknown — so this turns the next one into a timestamped event with a
suspect list. Reads via a NOPASSWD `sudo -n nft -a list table inet tailscale_only`
(`systemd/nft-drift-watch.sudoers` → `/etc/sudoers.d/`, 0440); publishes
`~/.local/share/node_exporter/textfile/nft_drift.prom`.
- **Every cycle writes `nft_drift_in_sync` (1/0), `_extra_rules`, `_missing_rules`, `_up` and
  `_last_check_timestamp_seconds`** — so a run of 1s is evidence it LOOKED, and a gap means it was
  NOT RUNNING. Alerts for all three states: `systemd/nft-drift-watch.alerts.yml` (install on the NAS).
- On drift: journal lines naming each extra/missing rule + a snapshot in
  `~/.local/state/nft-drift-watch/drift-<stamp>.txt` (live listing with handles, `ps` oldest-first,
  `who -a`, 600 journal lines, nft/firewall/tailscale units); each unreadable section says so.
  Snapshot on the TRANSITION and then hourly, not per minute. Heartbeat log line hourly while in sync.
- **Parser lessons (all pinned by tests):** the live listing writes `chain input { # handle 1`, so
  strip comments quote-aware BEFORE looking for `{`; the file's `# [who date] why` tags are not
  policy; fold `\` continuations (the log rule spans four lines); `set`/`map` blocks are skipped
  (elements legitimately differ); and nft RE-SERIALISES — it prints the default `burst 5 packets` and
  drops the redundant `meta nfproto ipv4 meta l4proto tcp`, so `CANONICAL` strips those from both
  sides. Anything else still shows as drift, which is the right failure direction.
- Verified live Sep 20: with handle 19 present → `DRIFT: 1 extra`; after the user deleted it →
  `in sync`. Without the sudoers entry it publishes `nft_drift_up 0` and logs `CANNOT READ`.

## `agent-cost-report` — what Claude Code + Codex would have cost over the API (Sep 20 2026)

`scripts/agent-cost-report` + `scripts/agent-cost-pricing.json` + `tests/agent_cost_report_test.py`.
Prices the token counters the agents already write to disk; no API calls, no account access.
`--tool claude|codex|both`, `--by model|day|month|tool`, `--since/--until`, `--json`, `--no-cache`.
Parsed files are cached in `~/.cache/agent-cost-report/parsed.json` keyed by (path, size, mtime)
plus `CACHE_VERSION` — **bump that constant whenever parsing changes** or stale rows survive.
Prices are data, not code: verified Sep 20 2026 against platform.claude.com and
developers.openai.com. Unknown models are printed in an UNPRICED block with their token
counts, never priced by a guessed default.

**`--spans` (Sep 21 2026): sums since a given UTC start per group** (`--spans '{"name":"<UTC ISO>"}'`),
built for the waybar spend module (below). **That required 10-MINUTE BUCKET KEYS in the cost cache**
(`bucket()`, key `2026-09-21T01:30|model`, CACHE_VERSION 4, one full re-parse): day keys cannot answer
"since 03:00 UTC". A span start is floored to its bucket, so it can over-count by at most the first
partial bucket. Groups: `codex` = every Codex model, `claude` = Claude Code minus Fable,
`claude_fable` = `claude-fable-*`. `unpriced_requests` = requests whose model has no published price
(Codex's `codex-auto-review`), so a figure is a FLOOR, never silently completed. `--windows` gives
today/7d/30d/all per group in one blob (0.2-0.5 s on a warm cache). The cache write is atomic (tmp +
`os.replace`): a half-written 23 MB cache would be discarded silently and cost a 12-min re-parse.
**Price table gap (Oct 22 2026): `agent-cost-pricing.json` has no entry for `claude-opus-5-5`**, the
model of every Claude Code request since Oct 16 (11,743 of them, all UNPRICED, so Claude totals read
$0). Add its price (verified against platform.claude.com) before trusting any Claude figure.

**The waybar spend module is GONE (removed Oct 22 2026, user: "what is this spend ?, can we get rid
of that"):** `waybar/agent-cost.sh` (`custom/agentcost`, right of the quota bars) showed the API-list-
price value of the usage since each quota window opened (`CDX $319+?  CC $1.0k  FBL $452  5h $44`)
and a red `spend ?` whenever `agent-usage` exited nonzero, i.e. on any problem in either source. Its
window starts came from `agent-usage --max-age 3600`. It is in git history if it is ever wanted back.
**waybar has a USER UNIT here: `systemctl --user restart waybar`** — bar-structure changes need
a full restart (SIGUSR2 only reloads CSS), and the unit avoids `pkill` entirely.

**Quota bars, row `agents` (`scripts/agent-usage`, Sep 21 2026; bars `agents` / `agentpace` sit
just above the hyprmeta `metarow` on Unknown-3, physical y ~440-480 at 1.25 scale in Oct 2026):**
`CC 5h █░░░░░░░░░  2%  7d █████░░░░░ 53%  Fable ░░░░░░░░░░  0%  CDX 7d ░░░░░░░░░░  0%`
(module `custom/agentusage`, interval 300, min-length 84). These are SUBSCRIPTION QUOTA percentages.
**★ PACE ROW under it (`--row time`, bar `agentpace`, Sep 21 2026):** same bars filled by
how far the WINDOW has elapsed, on the next row down, so each pair reads vertically —
usage bar longer than time bar = burning quota faster than the clock. Window lengths:
session 5 h, weekly 7 d, Codex from the server's `limit_window_seconds`; elapsed = 1 - (resets_at -
now)/window. **The two rows only work if their visible widths match exactly**, so the
pace row REPEATS the label (dimmed) instead of shortening it, pads an unknown window as
`??????????   ?`, and `#custom-agentpace` must keep the same `padding: 0 8px` as
`#custom-agentusage` — tests assert markup-stripped `segment()` == `time_segment()`
length, for the no-data segment too. Pace-row COLOUR is the projection at reset (green ≤100 %,
yellow >100 %, red >150 %), and it stays neutral below 5 % elapsed because 3 % used at 2 % elapsed
is not "150 %".
**Dec 15 2026 (user): rows SWAPPED and colour MOVED.** Top bar `agents` now draws `--row time` (elapsed,
plain white), bottom bar `agentpace` draws usage (private config execs swapped). The USAGE bar carries the colour:
white on track, yellow = >100 % projected at reset, red = >150 % projected or >=90 % used / server critical.
The old >=70 % proximity yellow is gone (it read as unexplained). Bar/unit names kept to avoid CSS churn.
**Caching: one fetch per SOURCE shared by both rows, `~/.local/state/agent-usage/{claude,codex}.json`**
(bottom usage row refetches when older than 240 s, top time row rides it up to `--max-age 900`).
**★ A failed fetch shows a red `CC no data 12m` / `CDX no data 12m` segment (minutes since the last good
fetch) in place of that source's bars, exactly as wide as a bar segment (Oct 22 2026).** Never old
values (user rule Oct 8: no cached metrics on displays; the old ≤1 h stale-cache grace with a dim `!`
is gone) and never a silently vanished segment (the user's complaint that day). Error text, HTML-escaped,
is in the tooltip. Tokens go to curl on stdin (`-H @-`), never argv, so `ps` cannot show them.
**★ Claude's bars come from the SERVER, not from the transcripts:
`GET https://api.anthropic.com/api/oauth/usage` with the OAuth access token in
`~/.claude/.credentials.json` (`claudeAiOauth.accessToken`) + header
`anthropic-beta: oauth-2025-04-20`.** That is exactly what the `/usage` dialog draws
(verified: dialog 3/42/63 % = endpoint 3/42/63 %). Endpoint found by grepping the CLI
bundle `~/.local/share/claude/versions/<ver>` for `api/oauth/usage` (variants
`?at_wall=1&skip_spend=1`, `?cedar_ember=1&skip_spend=1`). Response: `limits[]` with
`kind` = `session` / `weekly_all` / `weekly_scoped` (+ `scope.model.display_name`,
here Fable), each `percent` / `severity` / `resets_at`, plus `five_hour`/`seven_day`
objects, `extra_usage`, and `seven_day_breakdown` (Claude Code 97 % vs chat 3 %).
Only the dialog's "what's contributing" list is computed locally — nothing in
`~/.claude/` stores the percentages, so they cannot be read offline.
**★ Codex's bars come from the SERVER too since Oct 22 2026: `GET https://chatgpt.com/backend-api/wham/usage`**
with `tokens.access_token` (Bearer) + `ChatGPT-Account-Id: tokens.account_id` from `~/.codex/auth.json`;
curl's default User-Agent works. Endpoint found in the Codex binary (`strings … | grep wham/usage`; the
non-ChatGPT variant is `/api/codex/usage`); the app-server serves the TUIs' `account/rateLimits/read` from
it. Response `rate_limit` = `{allowed, limit_reached, primary_window, secondary_window}`, each window
`{used_percent, limit_window_seconds, reset_after_seconds, reset_at}` (Pro: weekly primary, secondary
null). Only the fields used for display and planning are cached. An expired token gives
`no data` with a sanitized error in the tooltip.

**Codex banked resets (Dec 15 2026).** The bottom row appends ↺ and the count, with
matching space above. Both tooltips show local expiry and the server's applicable count.
The [Codex client](https://github.com/openai/codex/blob/main/codex-rs/backend-client/src/client/rate_limit_resets.rs)
reads `GET /wham/rate-limit-reset-credits` for `credits[].expires_at`. We reuse the earliest
available expiry until count changes or expiry passes. The shared usage poll still runs
every five minutes. No redemption calls. Tom redeems manually in `/usage`.
[OpenAI's manual eligibility rule](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex)
is less than 80% remaining in a covered allowance. The public client only parses
`available_count` in the summary, so treat `applicable_available_count` as a server
signal with an undocumented threshold. Missing fields mean unknown.

Read `~/.local/state/agent-usage/codex.json` for top-level `available_count`,
`applicable_available_count`, `expires_at`, `weekly_used_percent`, `reset_at`, `fetched_at`
(Unix seconds for times) and `signal`. Check freshness before planning. With a reset
available, `redeem now` takes priority when applicable or at least 95% used with over
24 hours left. Below elapsed weekly pace gives `route more work to Codex`. Otherwise
`nothing to do`. Textfile gauges live in
`~/.local/share/node_exporter/textfile/agent_usage_codex.prom`.

On fresh samples Waybar syncs Fulcrum calendar changes, recording the last successful
sync in `calendar.json` beside the quota cache. The existing deadline moves to expiry
with 24h and 2h alerts. Separate phone events cover Monday 09:00 local in expiry week
and the transition to redeem now. Zero available closes them. Scheduled alerts work
without Waybar, but adapting or cancelling requires a fresh sample and phone sync.
Run `python -B -m pytest -q tests/agent_cost_report_test.py` for offline tests.

**Why not the rollouts any more:** Codex logs `rate_limits` into `~/.codex/sessions/**.jsonl` only when
it makes a request. On Oct 22 the newest block was 127 h old from a window that had reset that morning,
so the row drew a dead window (14 % used, 100 % elapsed), and a rollout created without a request (the
app-server daemon re-opening threads, a fresh session) has no block at all, so the CDX segment vanished.
**★ THE CLAUDE ENDPOINT RATE-LIMITS AND SAYS SO WITH HTTP 200:** polled every 120 s by two rows
it returned `{"error":{"type":"rate_limit_error"}}` with status 200, which cached as a valid payload
and made every Claude bar SILENTLY VANISH. So each fetch function rejects a payload without its key
(`limits` / `rate_limit`), an empty bar list counts as a failure, and polling is ~1 request per
source per 5 min. **Since Dec 25 2026 a 429 with `Retry-After` is honoured** (`<source>.refused-until` in the
state dir): neither row asks before that time, and the tooltip names the next try. Colour = proximity, not activity: ≥70 % yellow, ≥90 % red, plus the server's own
`severity` (Codex: `limit_reached` → critical). A nonzero percent always lights ≥1 cell (a 3 % bar
that renders empty reads as "no data"). Unknown `limits[].kind` values are SKIPPED, never guessed
into a bar.

**★ Claude Code writes ONE JSONL LINE PER CONTENT BLOCK** (thinking / text / tool_use), each
repeating the SAME `usage` object → a naive sum double-counts (57,475 records vs 29,143 real
API calls here, i.e. ~2x, $30k vs $15k). Dedupe on `(message.id, requestId)`. A resumed or
forked session also re-writes earlier messages into the new transcript, so dedupe must span
files too.
**★ Codex has TWO transcript formats.** New builds write one `token_usage_record` per response
(`payload.usage` is per response; `turn_token_usage`/`thread_token_usage` are running totals —
summing those inflates hugely). Older builds have no such record: usage is only in
`event_msg`/`token_count`, whose `last_token_usage` is **re-emitted on rate-limit refreshes**
(measured: sum of `last` = 2x the file's own running total). Difference `total_token_usage`
instead. Files carrying both must use the record path only.
**Billing-semantics differences that matter:** Anthropic's `input_tokens` EXCLUDES cache
tokens and the 5m/1h cache-write split lives in `usage.cache_creation`; OpenAI's `input_tokens`
INCLUDES the cached part, so uncached = input - cached. Codex `output_tokens` already contains
`reasoning_output_tokens` — do not add them.
Model attribution: Claude from `message.model`; Codex by joining `token_usage_record.turn_id`
to the preceding `turn_context.model` (old format: the most recent `turn_context`).
No long-context premium exists on Claude 4.6+, so `claude-opus-5[1m]` is an alias of
`claude-opus-5` in the pricing file. Web search is billed separately ($10/1k) and is read from
`server_tool_use.web_search_requests`.

## NAS lockdown tooling (Sep 20 2026) — `systemd/nas/nftables.conf`, `scripts/nas-lockdown-deploy`, `scripts/nas-compose-rebind`

Deployed live Sep 20 11:04–11:07; the story and verification are in `~/CLAUDE.md` (NAS section).
- `nas-lockdown-deploy` (runs ON the NAS as tom, `sudo -n` from the base tmux): `nft -c`, backup,
  **`systemd-run --on-active=240` dead-man switch** deleting the table, `nft -f`; `--confirm` cancels
  the timer and enables `nftables.service`. Verify from spark-1 INSIDE the window — with
  `-o HostKeyAlias=nas` on raw IPs, or a host-key failure masquerades as a lockout.
- `nas-compose-rebind` rewrites `ports:` lines to `127.0.0.1:` + `100.85.146.21:` pairs; handles
  `"9000:9000"`, bare `5434:5432`, `0.0.0.0:` and `${VAR:-0.0.0.0}:` prefixes, `${VAR:-2283}:2283`
  (quoted on output), `/tcp` suffixes and trailing comments; **refuses the whole run on any
  unparseable entry or a file with nothing to rebind**; postgres stacks `docker stop -t 600` first;
  immich via `/usr/local/sbin/immich-compose`. Tests: `tests/nas_compose_rebind_test.py`.
- `spark1-forward-chain-patch` — spark-1 has the same Docker-forward hole; staged, needs sudo.

## ★ `scripts/` and `systemd/` are BLANKET-GITIGNORED — new files need `git add -f`

`.gitignore:24-25` ignores `systemd/` and `scripts/` wholesale ("Local/generated
config trees"), yet every real exporter/unit in them IS tracked — each was force-added.
So a new script lands in the working tree, runs fine, gets referenced from CLAUDE.md,
and is **silently absent from every commit**; `git status` won't even list it as
untracked. Always `git add -f scripts/<new> systemd/user/<new>` and verify with
`git ls-files scripts systemd`. Same class of trap as the gitignored
`tests/keymapp_install_test.sh` that rotted unnoticed — if git can't see it, nothing
will tell you it is missing.

## Swappiness

High iowait (70-80%) despite free RAM was caused by `vm.swappiness=190`.

Fix: `sudo sysctl vm.swappiness=60`

To clear existing swap: `sudo swapoff -a && sudo swapon -a`

## Neovim 0.11 Plugin Updates (Jan 2026)

### Problem
After upgrading to Neovim 0.11.5, startup errors appeared:
1. `nvim-lspconfig` deprecation warning for `require('lspconfig')`
2. `nvim-treesitter` failed - `module 'nvim-treesitter.configs' not found`

### Root Cause
Plugins were pinned to old versions for Neovim 0.9 compatibility.
New nvim-treesitter completely rewrote its API - no more `nvim-treesitter.configs`.

### Solution
1. Removed version pins from all three plugins
2. Updated treesitter config to new API:
   - `require("nvim-treesitter").install({...})` instead of `ensure_installed`
   - `vim.treesitter.start()` in FileType autocmd for highlighting
3. Updated lspconfig to use `vim.lsp.config` and `vim.lsp.enable()`

### New Treesitter API (Neovim 0.11+)
Old API (pre-rewrite):
```lua
require("nvim-treesitter.configs").setup({ ensure_installed = {...}, highlight = { enable = true } })
```

New API:
```lua
require("nvim-treesitter").install({ "lua", "python" })
vim.api.nvim_create_autocmd("FileType", {
  pattern = { "lua", "python" },
  callback = function() vim.treesitter.start() end,
})
```

### New LSP API (Neovim 0.11+)
Old: `require("lspconfig").pyright.setup({})`
New: `vim.lsp.config.pyright = {}` then `vim.lsp.enable({ "pyright" })`

## `mpv-sr/` — live 2x neural upscaling in mpv (Oct 1 2026)

`mpv-sr/mpv-sr` (symlinked to `~/.local/bin/mpv-sr`; `scripts/yt-span` calls it) runs a second,
VapourSynth-enabled mpv build with `sr.lua`, which inserts `sr.vpy` (2xLiveActionV1_SPAN through
vs-mlrt's TensorRT plugin) only when the source fits the real-time budget (`budget_mps`, 13 MP/s)
and removes it again if shown frames fall behind; every decision is an OSD line, `n` forces on/off.
`build_engine.py` builds one static fp16 engine per input size on first use.
**Measured on the GB10: ~16 MP/s idle, ~7.5 MP/s with other CUDA jobs, so 1080p (7 fps) and 720p
(18 fps) are not real-time; ≤ 540p is.** The venv, the mpv build recipe, the hand-written
`vapoursynth-script.pc`, TensorRT 11 gotchas (no FP16 flag, absolute engine paths) and the numbers
are in `~/claude-notes/mpv-live-superres.md`. `mpv-sr/` is a normal tracked dir (not under the
gitignored `scripts/`).
**Full-video renders = `seedvr2_full.py` (+ `seedvr2_queue.sh`: the gpu-run job renders only, `--no-encode`; the encode runs CPU-only in `sr-encode-*` during the next render, Dec 28 2026); SwiftVR since Dec 27 2026 (user
prefers it to SeedVR2 7B): `--models swiftvr` runs `swiftvr_run.py`** (`OFFLINE.md` "SwiftVR instead of SeedVR2
7B": fp32 decoder per latent frame, 16-bit PNGs, cuDNN autotune off, chunk-aligned resume, memory floor = exit 75 =
gpu-run retries). **Its weights' research license forbids redistributing them: never copy them anywhere.** The
resume spec holds the runner's sha256, so a runner edit (a push to the render host's `dotfiles-sr` checkout counts; it is on branch `sr`, so push `HEAD:sr`)
blocks resuming a half-rendered video (by design: delete
its `work/seedvr-full/swiftvr` or keep the old runner). Tests: `tests/swiftvr_run_test.py`.

## hyprmeta wiring in this repo (Sep 23-24 2026)

hyprmeta itself lives in `~/git/hyprmeta` (public, own README/CLAUDE.md). What lives HERE:
- **Binds** (`hypr/hyprland.conf`): `Super+Space` → `global, hyprmeta:pick`,
  `Super+Shift+Space` → `global, hyprmeta:pick-move`, and since Sep 24 `code:191` (F13 = the
  Voyager's left inner thumb, formerly the Claude voice toggle) → `global, hyprmeta:pick`.
  `global` = zero spawn: the daemon owns the shortcuts via hyprland-global-shortcuts-v1.
  Fallback without the daemon: `exec, /home/tom/.local/bin/hyprmeta pick` (FULL path — exec
  binds run with the system PATH, `~/.local/bin` is not on it).
- **Daemon unit** `systemd/user/hyprmeta-daemon.service` (symlinked, force-added —
  `systemd/` is gitignored). It waits for `WAYLAND_DISPLAY` like `swww-daemon`.
  **★ Started by an `exec-once` in `hyprland.conf` since Oct 1 2026, NOT by its `[Install]`:**
  `graphical-session.target` is never reached in this session (`start-hyprland` does not
  activate it; `systemctl --user status graphical-session.target` = inactive), so
  `WantedBy=graphical-session.target` starts NOTHING at boot. The unit was installed Sep 23 and
  only ever started by hand; the first reboots (Sep 30, Oct 1) left F13 / Super+Space dead:
  the binds existed but `hyprctl globalshortcuts` printed `none`. waybar and hypridle work
  because they have the same exec-once; swww-daemon only because `wallpaper.service`
  Wants it (Dec 10 2026; before: `wallpaper-switcher.service` Required it). **swaync has the same problem (inactive after a reboot, D-Bus-activatable only).**
  Any new session daemon needs an exec-once line, or the target itself must be started.
- **Glass**: `layerrule { name = wofi-glass; match:namespace = ^(wofi|hyprmeta)$; blur =
  true; ignore_alpha = 0.1; no_anim = true }` — the client pane alpha (0.22) must stay ABOVE
  ignore_alpha or the blur is silently skipped; `no_anim` because the 200 ms `layersIn` fade
  was the dominant open latency.
- **Agent borders**: window rules paint the tags the daemon sets — `agent-done` (blue
  `#89b4fa` = unread; amber read as a warning) and `agent-running` (mint). Hyprland 0.52 has
  THREE `border_color` parser bugs (first token dropped; gradient form never fills the
  inactive colours; two-colour form never reverts), so each tag has TWO rules in a fixed
  order — read the comment block above them before touching either. Verify a rule without
  looking: `hyprctl getprop address:<win> inactive_border_color`.
- **Sidebar CSS** `waybar/style.css` (`window#waybar.meta`, `#custom-hyprmeta.*`); the bar
  itself is defined in the PRIVATE `~/git/private/waybar/config` (bar "meta", HDMI-A-1).
- `hyprctl reload config-only` is SAFE for all of the above (skips the monitor modeset that
  plain `reload` does); `hyprctl keyword` cannot set block-syntax rules (answers `ok`, does
  nothing).
