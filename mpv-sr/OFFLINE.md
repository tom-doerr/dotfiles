# Offline super-resolution comparisons

`offline_compare.py` renders through an existing TensorRT engine, or assembles
labelled 2x2 and 3x3 comparisons. It does not change live playback configuration.
The source and engine must have matching dimensions and use SDR BT.709.

Render a complete video (original audio is copied):

```sh
python ~/git/dotfiles/mpv-sr/offline_compare.py render source.mkv \
  --engine ~/.local/share/vsmlrt/engines/2xLiveActionV1_SPAN_490000.fp16.852x480.trt11.3.0.99.engine \
  --title 'LiveAction SPAN 2x' --output full/liveaction.mkv
```

Outputs preserve the model's 10-bit 4:4:4 planes using H.264 CRF 14 in Matroska.
Use mpv for playback. The renderer checks exact 2x dimensions and source/output
video packet counts, decodes the deliverable, and writes an adjacent JSON
completion record. An interrupted render leaves `.video.partial.mkv`; it must not
be mistaken for a completed, verified output. Existing outputs are never replaced.

`--mode pad` mirror-pads 480..960 by 270..540 inputs to RTUS's fixed 960x540
input size, then crops back to exact 2x dimensions. RTUS uses the FP32 engine.
`--mode luma` supports ArtCNN; it scales chroma separately with Spline36.

Assemble equal-sized, frame-corresponding renders:

```sh
python ~/git/dotfiles/mpv-sr/offline_compare.py montage \
  --input 'Lanczos baseline=work/lanczos.mkv' \
  --input 'RTUS=work/rtus.mkv' \
  --input 'SeedVR2 3B FP16=work/seedvr2.mkv' \
  --input 'SeedVR2 7B FP16=work/seedvr7b.mkv' \
  --columns 2 --frames 301 --fps 30000/1001 \
  --audio source.mkv --audio-start 126.033 --output compare-2x2.mp4
```

Each input must contain at least the requested number of frames. The montage
uses frame index to assign one common timeline; different container start times
and inferred frame rates therefore cannot cause a panel to drift by one frame.
This assumes corresponding source frames: the tool cannot detect an upstream
model that dropped or invented frames. The integration test checks real FFmpeg
output with deliberately different timestamps and rejects short inputs.

Use nine inputs and `--columns 3` for a 3x3 grid. `--crop W:H:X:Y` applies the
same crop to every panel. Optional `--tile-width` rescales each panel; without it,
panels retain their native rendered resolution. Comparison MP4s use H.264 CRF 16,
8-bit 4:2:0 and AAC for wider playback compatibility.

## P!nk comparison, 2026-10-01

Artifacts: `~/Videos/sr-compare/pink-hyhOSLsNIvY/`.
Source: [U + Ur Hand (Explicit Version)](https://www.youtube.com/watch?v=hyhOSLsNIvY),
852x480, 6,393 video frames, about 3m33s. The downloaded video is VP9 from format
606, with Opus audio. `comparison.json` records the source hash and panel order.

The comparison excerpt starts at a 126-second input seek and contains 301
frames. Every model panel is 1704x960. The 3x3 rows are:

1. Lanczos, FSRCNNX, ArtCNN C4F32.
2. ArtCNN C4F32 DS, LiveAction SPAN, NomosUni SPAN.
3. RTUS, NomosUni ESRGAN, SeedVR2 3B.

The updated 2x2 uses Lanczos, RTUS, SeedVR2 3B and SeedVR2 7B, in reading order.
The detail version uses a common 720x800 crop at output coordinate (640, 76).
The previous 2x2 comparisons, which included NomosUni ESRGAN, are preserved as
`compare-2x2-before-seedvr7b.mp4` and
`compare-detail-2x2-before-seedvr7b.mp4`. The 3x3 stays unchanged.

The inherited 10-bit libplacebo FSRCNNX FFV1 render reported decoder errors even
with FFV1 v3 checksums. The comparison instead uses an 8-bit libplacebo render
that decoded cleanly; the downloaded source is also 8-bit. The erroneous earlier
files remain in `work/` and are not used by the comparison playlist.

SeedVR2's 301 PNG frames were recovered from spark-3 and verified sequential.
Its original job reported successful completion in 4,569.6 seconds while sharing
the GPU and under severe memory pressure. This is not an idle-GPU benchmark.
The sample has visibly stronger reconstructed detail; sharpness does not prove
that newly generated detail matches the original scene.

The 7B FP16 run uses the same lossless input, 960-pixel target height, seed 42,
batch size 33, overlap 4, SDPA attention and LAB colour correction. It uses
91-frame streaming chunks to limit memory, whereas the inherited 3B run used
one chunk. The local PyTorch version also differs, so this is a practical visual
comparison rather than a controlled model-only benchmark. Commands, checkpoint
hashes and timings are recorded in `work/seedvr7b-run.json` and `comparison.json`.

`seedvr2_run.py` launches an existing installation at
`~/seedvr2-bench/ComfyUI-SeedVR2_VideoUpscaler`. It warms the transformers/diffusers
imports before SeedVR2 installs its FlashAttention stub, sets the CUDA allocator
before importing torch, and forces upstream deep memory cleanup after DiT and
VAE disposal. That returns unused allocator memory between phases on the Spark's
shared CPU/GPU memory system; it does not change model computation.

The tested upstream revision is `4490bd1f482e026674543386bb2a4d176da245b9`, with
local PyTorch 2.10.0+cu130, diffusers 0.39.0 and transformers 5.5.4 in the isolated
`~/seedvr2-bench/venv` environment. Run from the upstream repository, with the
FP16 7B and VAE checkpoints installed in `models/SEEDVR2/`:

```sh
MALLOC_TRIM_THRESHOLD_=0 ~/seedvr2-bench/venv/bin/python \
  ~/git/dotfiles/mpv-sr/seedvr2_run.py \
  ~/Videos/sr-compare/pink-hyhOSLsNIvY/work/clip_lossless.mp4 \
  --output ~/Videos/sr-compare/pink-hyhOSLsNIvY/work/seedvr7b_frames \
  --output_format png --dit_model seedvr2_ema_7b_fp16.safetensors \
  --attention_mode sdpa --resolution 960 --batch_size 33 \
  --temporal_overlap 4 --chunk_size 91 --seed 42 --color_correction lab --debug
```

The standalone 7B clip is `sample-seedvr2-7b-2x.mp4`. The comparison playlist uses
the updated canonical `compare-2x2.mp4` and `compare-detail-2x2.mp4` paths. Outputs
are published only after sequence, dimensions, frame-count, audio and full-decode
checks. `work/seedvr7b-alignment.json` checks temporal alignment against the input
over the whole excerpt and each streaming segment.

Full-song outputs are kept in `full/`. Only files with adjacent completion JSON
and `full_decode_passed: true` should be treated as verified deliverables.

Queue full-song SeedVR2 FP16 renders sequentially on one GPU:

```sh
python ~/git/dotfiles/mpv-sr/seedvr2_full.py \
  ~/Videos/sr-compare/pink-hyhOSLsNIvY --models 3b 7b --drop-caches
```

Run that command in a detached window in tmux session `base`. The optional
`--drop-caches` flag verifies the session name before invoking `sudo -n drop-caches`
before each model. Both checkpoints must already be installed. The queue survives
terminal/client disconnects and writes live progress to
`work/seedvr-full/status.json`, with per-model inference and encoding logs.

The queue passes the actual decoded frame count to SeedVR2: OpenCV estimates
6,394 frames for this source, but it contains 6,393. Both models use 91-frame
chunks, batch size 33, overlap 4, seed 42, SDPA and LAB correction. PNG frames are
retained. The source supplies the final video timestamps and nominal rate, while
all output pixels come from the generated frames. Original Opus packets are copied.

Outputs are `full/pink-seedvr2-3b-2x.mkv` and `full/pink-seedvr2-7b-2x.mkv`, using
H.264 CRF 14, 10-bit 4:4:4 and BT.709 signalling. The queue validates the complete
PNG sequence, dimensions, full video decode, exact source frame timestamps and
audio packet hash before publishing each file and adding it to `full-versions.m3u`.
It records completion separately for each model. A failed model is reported in
the status file; the other model still runs.

Rerunning skips completed outputs only when their settings, input and hashes
match. Completed inference can be encoded again if no output/partial encode
exists. Incomplete inference and partial encodes are preserved for inspection and
cause an explicit failure; they are never silently overwritten or called complete.

Validation:

```sh
PYTHONDONTWRITEBYTECODE=1 python ~/git/dotfiles/tests/offline_compare_test.py
PYTHONDONTWRITEBYTECODE=1 python ~/git/dotfiles/tests/seedvr2_run_test.py
PYTHONDONTWRITEBYTECODE=1 python ~/git/dotfiles/tests/seedvr2_full_test.py
ffmpeg -v error -xerror -threads 2 -i compare-3x3.mp4 -f null -
```

## 1080p sources to 2160p in a container, 2026-12-21

Six music videos that YouTube serves at 1080p (one at 720p) were downloaded as
VP9 format 616 (609 for the 720p one) plus Opus 251, each into
`~/Videos/sr-compare/<name>-<YouTube id>/source.mkv`. `seedvr2_full.py` now takes
`--scale`, `--batch-size`, `--chunk-size`, `--vae-tile` (tiled VAE encode and
decode), `--python` and `--delete-frames`. It derives the output prefix from the
project directory (`full/<name>-seedvr2-<model>-<scale>x.mkv`). The P!nk defaults
and its completion records are unchanged.

GPU jobs run through gpu-run, so the render runs in a container:
`seedvr2.Dockerfile` builds `seedvr2-runner:ngc2601` (NGC PyTorch 26.01 + ffmpeg +
the venv's diffusers/transformers pins; NGC ships no OpenCV). The container
mounts `~/seedvr2-bench` (checkout + checkpoints), a checkout of this repo at
`~/git/dotfiles-sr` (receives pushes with `receive.denyCurrentBranch
updateInstead`) and the project directory. `seedvr2_queue.sh HOST MEM_GB
'ARGS' PROJECT[:SCALE]...` runs one recorded gpu-run job per project and copies
each verified output back.
Since 2026-12-28 the GPU job only renders (`seedvr2_full.py --no-encode`); the
encode needs no GPU and runs in its own container (`sr-encode-<project>-<tag>`,
nice 19) while the next project renders, one encode at a time. Inside the GPU
job it had cost ~2.5 h per video with the GPU idle (x265 master 0.6-1.4 fps).
The PNGs are read once per video, and the full decode checks use every thread
(2 threads: 8 fps on a 4K 12-bit 4:4:4 master; all: 22.6 fps).

**A fragmented Spark fails the first CUDA allocation with "out of memory"**
(no free order>=9 block for the context; spark-3 and spark-1 both did that
morning). `SEEDVR2_COMPACT_GIB=16` makes `seedvr2_run.py` fault in a
MADV_HUGEPAGE area, free it and create the context at once. The 16 GiB is
idea-rank's hand-set value, not derived from anything.

Probe (`probe-oops-CduA0TULnow`, 71 frames, 1920x1036 to 3840x2072, 3B, batch
33, 1024 px VAE tiles, spark-3 GPU shared with the LTX renderer): **4,743 s =
67 s per frame**, of which VAE encode 16 min, DiT 26 min and VAE decode 34 min.
DiT peak 46.8 GB; spark-3's MemAvailable stayed at 0-4 GB for ~17 min of the DiT
phase. 4K PNGs are ~7.5 MB each. The output passed all checks. At that rate the
six videos (~35,000 frames) would take ~27 days; the user is judging the probe
clip before deciding. If it goes ahead, declare `--mem` from the 47 GB peak (the
probe declared 24) or lower the batch size.

### SwiftVR instead of SeedVR2 7B (2026-12-27)

User, after the first 39 s of Rude Boy side by side: "i do actually prefer swiftvr". SwiftVR
(github.com/H-oliday/SwiftVR: a one-step Wan2.2-TI2V-5B DiT and its ReAE autoencoder) renders 1080p to 2160p at
~1.2-1.5 s per frame on a quiet GB10, against 46.5 s for 7B in turns. It is less faithful to the source (which
is YouTube-compressed) and has much more fine detail. `swiftvr_run.py` gives it `seedvr2_run.py`'s contract, so
`seedvr2_full.py --models swiftvr` queues, resumes, encodes (12-bit 4:4:4 master and playback copy) and
validates it like SeedVR2. `seedvr2_queue.sh` mounts `SWIFTVR_ROOT` read-only (the code; the weights, under
their research license, never copied elsewhere; a decord stand-in; imageio), and `RENDER_LABEL` names the model
in the job record.
- **Output:** 16-bit PNGs rounded from the float output, with the decoder in fp32. The bf16 decoder's highlights
  hold only 64 distinct values (8-bit equivalent), while fp32 fills every 16-bit level. That costs ~2x per frame.
  At ~38 MB per 2160p frame, the runner stops before the disk fills (frames left x bytes per frame so far).
  The rounding to 16-bit BGR runs on the GPU, at SwiftVR's crop right before the copy to the host
  (2026-12-28). On the host it took ~0.4 GB of fresh memory per frame, and on a host short of free 2 MiB
  blocks the four PNG threads spent 99 % of their time in direct reclaim: 13 s per frame instead of ~1.5.
- **Padding:** the frame count is padded to 4n+1 with the last frame (otherwise SwiftVR drops up to 3 end
  frames). Height and width are padded with the edge to a multiple of 8, then cropped back (Britney has 1036
  rows).
- **Memory:** the decoder runs one latent frame per call. That is exact, because it is per-frame 2D blocks plus
  MemBlocks that carry the previous frame. Peak 26 GiB instead of 49 GiB: the whole 12-frame first chunk at
  3840x2080 in fp32 had tripped the memory floor next to other tenants' CPU jobs.
  Host memory falls by 37-39 GiB while it runs (the process and the allocator's cache on top of the
  tensors), so the queue declares `--mem 40`.
- **cuDNN autotune is off** (`--cudnn-autotune` restores it). With it, every new chunk shape was timed again:
  ~570 s per process start in fp32, and no steady-state gain was measured.
- **Resume:** the restart is a multiple of `--clip-len` that leaves 12-19 warm-up frames, whose outputs are
  dropped. The chunks after it then hold the same frames as in an uninterrupted run. Restarting just 12 frames
  early gave a different rendering: ~30 dB PSNR against the uninterrupted frames.
  A kill-and-resume test (90 Britney frames, killed after 41) confirmed the aligned restart: every resumed
  frame matched an uninterrupted run at 52.7-56.1 dB, like the frames before the kill (51.8-54.9 dB; the rest
  is the reference run's other cuDNN kernels, chosen with autotune on).
- **The memory floor** (5 % MemAvailable, gpuoom's convention) exits 75. gpu-run retries after `RETRY_S`, and
  the render resumes.

**The queue (2026-12-28):** unit `seedvr2-queue-swiftvr`, the same six projects and turns as the 7B queue
below: `seedvr2_queue.sh <host> 40 '--models swiftvr --archive --delete-frames' <projects>` with
`GPU_RUN_MODE='--exclusive memory --gate <the turn consumer>'`, `SWIFTVR_ROOT` and `RENDER_LABEL=SwiftVR`. Alone on
the GPU it renders 1.07-1.19 s per frame (Dec 28), so the ~35,000 frames need ~11 h of turn time. A turn stops
only idea-rank's renderers: while the twitter pipeline's Qwen model (`qwen-metric-api`, started and stopped by its
own gate) shared the GPU it was ~4.4 s per frame. The 7B queue was stopped with Rude Boy at 3,172 of
5,391 frames; they stay in `work/seedvr-full/7b` (49 GB), where a 7B run would resume.

### The six-video queue, 7B in turns (2026-12-24)

The 3B queue below died on Dec 22 (CUDA context OOM at a restart; that now exits 75 = retry). User, Dec 24: switch to
7B and give it the GPU first until all six are done, but hand the GPU back while an idea-rank priority session is
active. Why turns, not sharing: a co-run benchmark (13 frames at 4K) took 641 s with the renderers stopped and 1,247 s
next to them; the shared run got about a third of the GPU's time and drove free memory to 5 GB. Each video is a
gpu-run turn (`GPU_RUN_MODE='--exclusive memory --gate <the turn consumer>'`, nas-infra resource-control README "A
turn"): it holds the host with the renderers stopped, and gives way to priority sessions and waiting GPU jobs, then
resumes as below. 7B batch 13: DiT peak 33.5 GB, ~38 s per new frame alone, ~15 days of turn time for all six.
`seedvr2_run.py` deletes models in place on the GPU (upstream first copies them to the CPU, which only Apple's unified
memory skips: 182 s per chunk for the 7B DiT on GB10, 14 GB of RAM left held).

### The six-video queue (started 2026-12-21 07:05, 3B; died 2026-12-22)

User: "please do all videos", as low-urgency work that gives way when the GPU is needed, encoded so it can be
regraded or re-encoded later. `systemd --user` unit `seedvr2-queue` on spark-1 runs `seedvr2_queue.sh spark-3 26
'--models 3b --batch-size 13 --chunk-size 26 --vae-tile 1024 --archive --delete-frames'` over the six projects,
shortest first (Avril `:3`, 720p to 2160p). Each video is a `gpu-run --preemptible` job named `seedvr2-<project>-<tag>`.
- **Gives way and resumes.** gpu-run stops the container when other GPU work waits, a GPU claim is taken, or free
  memory drops below its margin, and restarts it later (nas-infra resource-control README). `seedvr2_full.py` then
  continues at the first missing frame: it cuts the rest of the source losslessly by frame index (SeedVR2's own skip
  is an OpenCV seek, not frame-exact on VP9/MKV), checks the cut's first frame against the source's through OpenCV,
  and renumbers the segment's PNGs into the main sequence (`work/seedvr-full/3b/segments/<first frame>/`). At most one
  26-frame chunk is redone per stop. A resumed segment starts a fresh temporal window: one seam per stop.
- **Paused, not stopped, during interactive use:** `resource-control-seedvr2-yield` docker-pauses `seedvr2-*` while
  the finetune's gate holds (idea-rank 3D live fixes, website use with the FLUX renderer running).
- **Archive output:** the runner writes 16-bit PNGs, rounded (upstream truncates the float [0,1] output to 8 bits).
  Outputs per video: `full/<name>-seedvr2-3b-2x.master.mkv` = x265 12-bit 4:4:4 CRF 4, BT.709 limited range
  (near-lossless, for regrading/re-encoding; ~4 GB), and `full/<name>-seedvr2-3b-2x.mkv` = x265 10-bit 4:2:0 CRF 16
  (playback; NVDEC decodes it, unlike H.264 4:4:4). The model computes in bf16 (8 significant bits; finer only in
  darker tones), so 12 bits keep all it produces. Measured per 4K frame: 16-bit PNG 33.8 MB, FFV1 16-bit 25.5 MB,
  FFV1 12-bit 13.5 MB, x265 12-bit 4:4:4 CRF 4 <= 0.6 MB (intra; less with inter prediction).
- **Batch 13 instead of 33** so the job fits spark-3's usual ~35 GB free (admission needs `--mem` + 8): the probe's
  47 GB DiT peak at batch 33 (9 latent frames) scaled to 4 latent frames gives the declared 26 GB. Estimate, check the
  log's `Peak` lines. Overlap 4 of 13 frames recomputes more than 4 of 33.
- Models: the checkpoints in use are all fp16 (every tensor F16: 3B 6.8 GB, 7B 16.5 GB, VAE 0.5 GB); at run time the
  DiT weights stay fp16, the VAE is cast to bf16 and all compute is bf16. **Correction (Dec 24): NVFP4 builds DO
  exist.** The earlier "no NVFP4 build of SeedVR2 exists" came from a web search that missed the Hugging Face listings.
  `Comfy-Org/SeedVR2` (Jun 2026) packages 3B / 7B / 7B-sharp as fp16, fp8_e4m3fn, mxfp8, int8_convrot and nvfp4 (7B
  nvfp4 4.76 GB), for ComfyUI's native SeedVR2 (v0.28+). This node (numz, 4490bd1) cannot load them, and it is
  unmaintained since Nov 26 2026: upstream closed its NVFP4 / INT8 / MXFP8 PRs unmerged in favour of native ComfyUI.
  Community `*/SeedVR2_comfyUI-nvfp4_mixed` (Mar 2026) is marked experimental by its own author. Untested here: NVFP4
  speed on GB10 (sm_121) and its quality. A DiT quant leaves the VAE alone: in a 7B turn the DiT is 74 of 322 s per
  batch, VAE decode 191 s and encode 57 s.
