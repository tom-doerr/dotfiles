# Shared by claude-voice-toggle and claude-voice-ptt (sourced, not run): find the Claude Code window a voice key
# addresses. Sets TARGET (window address), TARGET_TITLE, TARGET_VISIBLE (1 when sendshortcut/sendkeystate reach it:
# its workspace is shown on some monitor). Needs log() and die() from the caller.

ppid_of() {
  local s
  read -r s < "/proc/$1/stat" || return 1
  s=${s##*") "}
  s=${s#* }
  printf '%s' "${s%% *}"
}

# The socket read until EOF: `hyprctl -j clients` comes back cut off under load (~/CLAUDE.md, Hyprland desktop).
hypr_json() {
  printf 'j/%s' "$1" | socat -t 5 - "UNIX-CONNECT:${XDG_RUNTIME_DIR}/hypr/${HYPRLAND_INSTANCE_SIGNATURE}/.socket.sock"
}

load_windows() {
  local vis
  vis=$(hypr_json monitors | jq -r '[.[].activeWorkspace.id]|join(",")')
  # focusHistoryID 0 is focused, ascending is further back. `visible` marks
  # windows sendshortcut can actually reach.
  mapfile -t ROWS < <(hypr_json clients | jq -r --argjson v "[${vis}]" '
    sort_by(.focusHistoryID)[] |
    "\(.pid)\t\(.address)\t\((.workspace.id as $w | $v | index($w)) != null)\t\(.title)"')
  [ "${#ROWS[@]}" -gt 0 ] || die "hyprctl returned no windows"
  declare -gA IS_WINDOW=()
  local row
  for row in "${ROWS[@]}"; do IS_WINDOW["${row%%$'\t'*}"]=1; done
}

# Which windows host a Claude session. From the session registry plus /proc
# ancestry, never from titles: other TUI agents wear the same spinner glyphs
# (`⠏ agent_private` is not Claude). The walk stops at the first ancestor that
# is itself a window, so shared ancestors are not mistaken for a session's own.
declare -A IS_CLAUDE=()
collect_claude_windows() {
  local f line pid hops
  for f in "$HOME"/.claude/sessions/*.json; do
    [ -e "$f" ] || continue
    pid=""
    # `|| [ -n "$line" ]`: these files have no trailing newline, so read
    # returns non-zero on the only line and the body would never run.
    while read -r line || [ -n "$line" ]; do
      if [[ $line =~ \"pid\"[[:space:]]*:[[:space:]]*([0-9]+) ]]; then
        pid="${BASH_REMATCH[1]}"; break
      fi
    done < "$f"
    [ -n "$pid" ] && [ -d "/proc/$pid" ] || continue
    hops=0
    while [ -n "$pid" ] && [ "$pid" -gt 1 ] && [ "$hops" -lt 12 ]; do
      if [ -n "${IS_WINDOW[$pid]:-}" ]; then IS_CLAUDE["$pid"]=1; break; fi
      pid=$(ppid_of "$pid") || break
      hops=$((hops + 1))
    done
  done
}

pick_target() {
  local row pid addr visible title
  TARGET=""; TARGET_TITLE=""; TARGET_VISIBLE=""
  for row in "${ROWS[@]}"; do
    IFS=$'\t' read -r pid addr visible title <<<"$row"
    [ -n "${IS_CLAUDE[$pid]:-}" ] || continue
    if [ "$visible" = "true" ]; then
      TARGET="$addr"; TARGET_TITLE="$title"; TARGET_VISIBLE=1; return 0
    fi
    # Remember the first hidden one as a fallback, keep looking for a visible.
    [ -n "$TARGET" ] || { TARGET="$addr"; TARGET_TITLE="$title"; }
  done
  [ -n "$TARGET" ] || die "no Claude Code window found"
}

# The /proc walk above costs ~0.4 s on a loaded spark-1, and a voice key must answer at once (user, Dec 12 2026:
# "it takes a relatively long time to start recording"). The window PIDs that host a Claude session change only
# when a session starts or ends, so they are cached; the cache is used while it is newer than the sessions folder
# (a started or ended session touches it) and every PID in it is still a window. Refresh in the background after a
# press: find_claude_target_cached ... ; refresh_claude_cache &
CLAUDE_CACHE="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/claude-windows.cache"

refresh_claude_cache() {
  load_windows
  collect_claude_windows
  local tmp="$CLAUDE_CACHE.$$"
  printf '%s\n' "${!IS_CLAUDE[@]}" > "$tmp" && mv "$tmp" "$CLAUDE_CACHE"
}

find_claude_target() {
  load_windows
  collect_claude_windows
  pick_target
}

find_claude_target_cached() {
  load_windows
  local pid
  if [ -s "$CLAUDE_CACHE" ] && [ "$CLAUDE_CACHE" -nt "$HOME/.claude/sessions" ]; then
    IS_CLAUDE=()
    while read -r pid; do
      [ -n "$pid" ] || continue
      if [ -z "${IS_WINDOW[$pid]:-}" ]; then IS_CLAUDE=(); break; fi  # a cached window is gone: walk again
      IS_CLAUDE["$pid"]=1
    done < "$CLAUDE_CACHE"
  fi
  if [ "${#IS_CLAUDE[@]}" -eq 0 ]; then
    collect_claude_windows
    local tmp="$CLAUDE_CACHE.$$"
    printf '%s\n' "${!IS_CLAUDE[@]}" > "$tmp" && mv "$tmp" "$CLAUDE_CACHE"
  fi
  pick_target
}
