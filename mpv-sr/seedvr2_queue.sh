#!/usr/bin/env bash
# Render several projects one after another through gpu-run (each its own recorded job) and copy every
# verified output back.  Usage (on the machine with gpu-run, detached):
#   systemd-run --user --unit seedvr2-queue -p TimeoutStopSec=400 -E AGENT_ID="$(agent-id)" \
#     seedvr2_queue.sh HOST MEM_GB 'SEEDVR2_FULL_ARGS' PROJECT[:SCALE]...
# PROJECT = <name>-<YouTube id> under ~/Videos/sr-compare, with source.mkv already on HOST.
# The tooling runs from HOST:~/git/dotfiles-sr (push this repo there first); image seedvr2-runner:ngc2601.
# Containers are named seedvr2-*: resource-control-seedvr2-yield docker-pauses them during interactive GPU use.
# The GPU job only renders (seedvr2_full.py --no-encode). The encode needs no GPU: it runs in its own container
# (sr-encode-PROJECT-TAG, nice 19, left behind for its log) while the next project renders, one encode at a time.
# Until 2026-12-28 the encode ran inside the GPU job: ~2.5 h per video with the GPU idle, stopped whenever the
# turn gave way. A render that fails while an encode runs (the disk guard: both videos' frames on disk) is tried
# again once that encode is done and has deleted its frames.
# A failed project is reported and the queue goes on; the exit status says whether all succeeded.
set -uo pipefail
host=$1 mem=$2 args=$3; shift 3
gpu_run=${GPU_RUN:-$HOME/git/private/nas-infra/services/resource-control/gpu-run}
# GPU_RUN_MODE: how gpu-run holds the host; default shared. A turn (the host for this job, the renderers stopped,
# given back while the gate is shut or other jobs wait): GPU_RUN_MODE='--exclusive memory --gate CONSUMER'.
read -ra mode <<<"${GPU_RUN_MODE:---shared}"
# SWIFTVR_ROOT: mount SwiftVR's code + weights read-only, for '--models swiftvr' (swiftvr_run.py docstring).
swiftvr=()
[[ -n ${SWIFTVR_ROOT:-} ]] && swiftvr=(-v "$SWIFTVR_ROOT:$SWIFTVR_ROOT:ro")
label=${RENDER_LABEL:-SeedVR2}  # names the model in the recorded job reason
tag=$(date +%m%d-%H%M)
mounts=(--user "$(id -u):$(id -g)" -e HOME="$HOME" -e PYTHONDONTWRITEBYTECODE=1
        -v "$HOME/seedvr2-bench:$HOME/seedvr2-bench" -v "$HOME/git/dotfiles-sr:$HOME/git/dotfiles-sr:ro" "${swiftvr[@]}")
full=$HOME/git/dotfiles-sr/mpv-sr/seedvr2_full.py
failed=0 encoding="" encoder=""  # the project being encoded on $host, and its container

render() {  # PROJECT SCALE: the GPU part
  local dir=$HOME/Videos/sr-compare/$1
  # shellcheck disable=SC2086  # $args is a list of seedvr2_full.py options
  # --preemptible: low urgency, gives way to other GPU work and memory needs and resumes (seedvr2_full.py
  # continues at its first missing frame); --init so a stop reaches python (PID 1 ignores SIGTERM).
  "$gpu_run" "${mode[@]}" --mem "$mem" --preemptible "$host" "seedvr2-$1-$tag" \
    "$label full render $1 ${2}x (music video for the 4K desktop)" -- \
    --init --gpus all --ipc=host "${mounts[@]}" -e SEEDVR2_COMPACT_GIB="${SEEDVR2_COMPACT_GIB:-16}" \
    -v "$dir:$dir" seedvr2-runner:ngc2601 nice -n 10 python3 "$full" "$dir" --python python3 --scale "$2" \
    $args --no-encode
}

start_encode() {  # PROJECT SCALE: the CPU part, detached on $host
  local dir=$HOME/Videos/sr-compare/$1
  # shellcheck disable=SC2086
  ssh "$host" docker run -d --name "sr-encode-$1-$tag" --init --cpu-shares 128 --memory 16g "${mounts[@]}" \
    -v "$dir:$dir" seedvr2-runner:ngc2601 nice -n 19 python3 "$full" "$dir" --python python3 --scale "$2" $args \
    >/dev/null || return 1
  encoding=$1 encoder=sr-encode-$1-$tag
  echo "== $1: encoding in $host:$encoder"
}

finish_encode() {  # wait for the running encode, then copy its outputs back
  [[ -z $encoding ]] && return 0
  local dir=$HOME/Videos/sr-compare/$encoding code rc
  while :; do  # ssh exits 255 when the connection drops: ask again
    code=$(ssh "$host" docker wait "$encoder"); rc=$?
    (( rc != 255 )) && break
    sleep 60
  done
  if (( rc == 0 )) && [[ $code == 0 ]]; then
    mkdir -p "$dir/full"
    rsync -a "$host:$dir/full/" "$dir/full/" && echo "== $encoding: encoded, copied to $dir/full" || failed=1
  else
    echo "== $encoding: encode FAILED (exit ${code:-?}; $host:$dir/work/seedvr-full/status.json, docker logs $encoder)"
    failed=1
  fi
  encoding="" encoder=""
}

for item in "$@"; do
  project=${item%%:*} scale=2
  [[ $item == *:* ]] && scale=${item##*:}
  echo "== $project: ${scale}x on $host"
  render "$project" "$scale"; rc=$?
  if (( rc != 0 )) && [[ -n $encoding ]]; then
    echo "== $project: render stopped (exit $rc) while $encoding encodes; again once that encode is done"
    finish_encode
    render "$project" "$scale"; rc=$?
  fi
  if (( rc != 0 )); then
    echo "== $project: FAILED (see $host:$HOME/Videos/sr-compare/$project/work/seedvr-full/status.json)"; failed=1
    continue
  fi
  finish_encode  # one encode at a time: x265 already uses every core
  start_encode "$project" "$scale" || { echo "== $project: FAILED to start its encode"; failed=1; }
done
finish_encode
exit $failed
