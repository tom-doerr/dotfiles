#!/usr/bin/env bash
# Render several projects one after another through gpu-run (each its own recorded job) and copy every
# verified output back.  Usage (on the machine with gpu-run, detached):
#   systemd-run --user --unit seedvr2-queue -p TimeoutStopSec=400 -E AGENT_ID="$(agent-id)" \
#     seedvr2_queue.sh HOST MEM_GB 'SEEDVR2_FULL_ARGS' PROJECT[:SCALE]...
# PROJECT = <name>-<YouTube id> under ~/Videos/sr-compare, with source.mkv already on HOST.
# The tooling runs from HOST:~/git/dotfiles-sr (push this repo there first); image seedvr2-runner:ngc2601.
# Containers are named seedvr2-*: resource-control-seedvr2-yield docker-pauses them during interactive GPU use.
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
failed=0
for item in "$@"; do
  project=${item%%:*} scale=2
  [[ $item == *:* ]] && scale=${item##*:}
  dir=$HOME/Videos/sr-compare/$project
  echo "== $project: ${scale}x on $host"
  # shellcheck disable=SC2086  # $args is a list of seedvr2_full.py options
  # --preemptible: low urgency, gives way to other GPU work and memory needs and resumes (seedvr2_full.py
  # continues at its first missing frame); --init so a stop reaches python (PID 1 ignores SIGTERM).
  if "$gpu_run" "${mode[@]}" --mem "$mem" --preemptible "$host" "seedvr2-$project-$tag" \
      "$label full render $project ${scale}x (music video for the 4K desktop)" -- \
      --init --gpus all --ipc=host --user "$(id -u):$(id -g)" -e HOME="$HOME" -e PYTHONDONTWRITEBYTECODE=1 \
      -e SEEDVR2_COMPACT_GIB="${SEEDVR2_COMPACT_GIB:-16}" \
      -v "$HOME/seedvr2-bench:$HOME/seedvr2-bench" -v "$HOME/git/dotfiles-sr:$HOME/git/dotfiles-sr:ro" "${swiftvr[@]}" \
      -v "$dir:$dir" seedvr2-runner:ngc2601 nice -n 10 python3 "$HOME/git/dotfiles-sr/mpv-sr/seedvr2_full.py" \
      "$dir" --python python3 --scale "$scale" $args; then
    mkdir -p "$dir/full"
    rsync -a "$host:$dir/full/" "$dir/full/" && echo "== $project: copied to $dir/full" || failed=1
  else
    echo "== $project: FAILED (see $host:$dir/work/seedvr-full/status.json)"; failed=1
  fi
done
exit $failed
