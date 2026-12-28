#!/usr/bin/env python3
"""Run SwiftVR (one-step video super-resolution, github.com/H-oliday/SwiftVR) on a video with the contract of
seedvr2_run.py, so seedvr2_full.py can queue, resume and encode it the same way:
- frames are decoded with OpenCV, as SeedVR2 reads them;
- output = OUTPUT/<input stem>/<input stem>_%06d.png, 16-bit RGB, rounded from the model's float output;
- the first --skip outputs are dropped: after a resume cut that starts early, they only warm the causal state.

ROOT holds repo/ (the code), checkpoints/ (weights: their research license, never copy them elsewhere),
shim/ (a stand-in for decord, which has no aarch64 wheel: io.py imports it at the top, nothing here reads
video through it) and pydeps/ (imageio, which io.py also imports).
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import dataclasses
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time

from seedvr2_run import init_cuda_compacted

# Measured on GB10 (2026-12-27): clip 16 and 24 crossed MEM_FLOOR in the first chunk, 8 fits. That was with
# cuDNN autotune on and whole-chunk decoding (both since changed), so a longer clip may fit now: not re-measured.
DEFAULT_CLIP = 8
# GPU memory is host memory on GB10: past this the host swaps instead of failing an allocation. The floor
# gpuoom uses (MemAvailable <= 5 % of MemTotal); hand-set there too.
MEM_FLOOR = 0.05
# PNG writers in parallel (cv2 releases the GIL): one 4K 16-bit encode takes about as long as SwiftVR needs
# per frame, so a single writer would hold the GPU back. Hand-set, not tuned.
PNG_THREADS = 4
PNG_LEVEL = 1  # zlib level: fast; frames are deleted after the encode


def meminfo(key):
    with open('/proc/meminfo') as f:
        for line in f:
            if line.startswith(key + ':'):
                return int(line.split()[1]) * 1024
    raise RuntimeError(f'no {key} in /proc/meminfo')


def guard_memory():
    floor = MEM_FLOOR * meminfo('MemTotal')
    while True:
        if meminfo('MemAvailable') < floor:
            print(f'[runner] MemAvailable below {MEM_FLOOR:.0%} of MemTotal: stopping before the host swaps; '
                  'the frames so far are kept, EX_TEMPFAIL = try again later', flush=True)
            os._exit(os.EX_TEMPFAIL)
        time.sleep(0.5)


def padded_count(frames):
    """SwiftVR works on 4n+1 frames and drops the rest: pad with the last frame instead."""
    return frames + (-(frames - 1)) % 4


def to_16bit_bgr(video):
    """[..., 3, H, W] float in [0, 1] → [..., H, W, 3] uint16 BGR for cv2, rounded (not truncated), on the
    tensor's device: the runner calls it on the GPU."""
    import torch
    rgb = video.float().clamp(0, 1).mul_(65535).round_()
    return rgb.flip(-3).movedim(-3, -1).to(torch.uint16, memory_format=torch.contiguous_format)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--frames', type=int, required=True, help='frames in the input file')
    parser.add_argument('--skip', type=int, default=0, help='outputs to drop at the start (resume warm-up)')
    parser.add_argument('--scale', type=int, default=2)
    parser.add_argument('--clip-len', type=int, default=DEFAULT_CLIP)
    parser.add_argument('--decoder-dtype', choices=['bfloat16', 'float32'], default='float32',
                        help='float32: smooth output above 8 bits (bfloat16 steps are 1/256 between 0.5 and 1)')
    parser.add_argument('--cudnn-autotune', action=argparse.BooleanOptionalAction, default=False,
                        help='time every cuDNN algorithm per new shape (SwiftVR default); with the float32 '
                             'decoder that took ~570 s per start and MemAvailable down to 3 GiB')
    args = parser.parse_args()
    if args.clip_len % 4:
        parser.error('--clip-len must be a multiple of 4')
    if not 0 <= args.skip < args.frames:
        parser.error('--skip must leave at least one frame')
    sys.path[:0] = [str(args.root / name) for name in ('repo', 'shim', 'pydeps')]
    compact_gib = float(os.environ.get('SEEDVR2_COMPACT_GIB', '0'))
    if compact_gib:
        init_cuda_compacted(compact_gib)
    import cv2
    import numpy as np
    import torch
    from swiftvr import SwiftVRPipeline, runner
    from swiftvr.io import CROP_LQ_MULTIPLE
    from swiftvr.streaming.chunk import build_chunk_specs
    threading.Thread(target=guard_memory, daemon=True).start()

    reader = cv2.VideoCapture(str(args.input))
    ok, first = reader.read()
    if not ok:
        raise ValueError(f'OpenCV cannot read {args.input}')
    height, width = first.shape[:2]
    # SwiftVR crops the input to a multiple of 8; repeat the edge instead and crop the output back.
    pad_y, pad_x = -height % CROP_LQ_MULTIPLE, -width % CROP_LQ_MULTIPLE
    total = padded_count(args.frames)

    def frames_in():
        frame, read = first, 1
        while True:
            yield np.pad(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), ((0, pad_y), (0, pad_x), (0, 0)), mode='edge')
            if read < args.frames:
                ok, frame = reader.read()
                if not ok:
                    raise ValueError(f'{args.input} ended after {read} frames, expected {args.frames}')
                read += 1

    def clips(video_path, clip_len, total_frames, crop_h, crop_w):
        """Replaces SwiftVR's reader (decord for video files) with OpenCV; the last frame repeats as padding."""
        source, position = frames_in(), 0
        for spec in build_chunk_specs(total_frames, clip_len):
            if spec.frame_start != position:
                raise ValueError(f'chunk starts at {spec.frame_start}, expected {position}')
            position += spec.frame_count
            yield spec, torch.from_numpy(np.stack([next(source) for _ in range(spec.frame_count)]))

    out_dir = args.output / args.input.stem
    out_dir.mkdir(parents=True, exist_ok=True)
    stem, keep_h, keep_w = args.input.stem, height * args.scale, width * args.scale
    pool = ThreadPoolExecutor(PNG_THREADS)
    written = [0, 0]  # frames, bytes

    def encode_png(frame_hwc):
        ok, data = cv2.imencode('.png', frame_hwc.numpy(), [cv2.IMWRITE_PNG_COMPRESSION, PNG_LEVEL])
        if not ok:
            raise OSError('PNG encode failed')
        return data

    def write_chunk(video_ntchw, output_dir, start_idx=0, pad_h=0, pad_w=0, frame_names=None, written_once=None):
        """Replaces SwiftVR's 8-bit writer. Frames land in order (temp name, then rename), so a stopped
        render leaves a gapless sequence that seedvr2_full.py resumes after."""
        indices = [start_idx + i for i in range(video_ntchw.shape[1])]
        wanted = [(i, video_ntchw[0, k]) for k, i in enumerate(indices) if args.skip <= i < args.frames]
        for (i, _), data in zip(wanted, pool.map(lambda item: encode_png(item[1]), wanted)):
            path = out_dir / f'{stem}_{i - args.skip:06d}.png'
            temp = path.with_name(path.name + '.tmp')
            temp.write_bytes(data.tobytes())
            temp.rename(path)
            written[1] += data.nbytes
        written[0] += len(wanted)
        if wanted:  # stop before the disk fills: the frames left, at the size measured so far
            left = args.frames - 1 - wanted[-1][0]
            need, free = left * written[1] / written[0], shutil.disk_usage(out_dir).free
            if free < need:
                raise OSError(f'{free / 1e9:.0f} GB free, the {left} frames left need ~{need / 1e9:.0f} GB')
        return len(wanted), len(indices)

    runner.iter_video_clips_fixed_scheme = clips
    runner.append_chunk_to_png_dir = write_chunk
    crop = runner.crop_spatial_padding_ntchw

    def crop_to_16bit(video, pad_h=0, pad_w=0):
        """SwiftVR crops its padding right before the copy to the host: crop ours and convert there too, so
        the host gets 2 bytes a value and does no float math. On the host the conversion took ~0.4 GB of
        fresh memory per frame, and with no free 2 MiB blocks every page went through direct reclaim
        (2026-12-28: 13 s per frame instead of ~1.5, the GPU waiting for the PNG writers)."""
        return to_16bit_bgr(crop(video, pad_h, pad_w)[..., :keep_h, :keep_w])
    runner.crop_spatial_padding_ntchw = crop_to_16bit
    start = time.time()
    pipe = SwiftVRPipeline.from_pretrained(str(args.root / 'checkpoints')).to(
        'cuda', dtype='bfloat16', attention_backend='sdpa')
    torch.backends.cudnn.benchmark = args.cudnn_autotune  # .to() switched it on
    if args.decoder_dtype == 'float32':
        pipe.reae.decoder.float()
    decode = pipe.tae_stream.decode_chunk_fixed

    def decode_per_latent(z, spec):
        """One latent frame per decoder call. The decoder is per-frame 2D blocks plus MemBlocks that carry the
        previous frame in its state, so the frames are the same while its full-resolution activations shrink by
        the chunk's latent count (fp32, whole first chunk: ~52 GB peak)."""
        z = z.float() if args.decoder_dtype == 'float32' else z
        return torch.cat([decode(piece, dataclasses.replace(spec, is_first_decode=spec.is_first_decode and not k))
                          for k, piece in enumerate(z.split(1, dim=1))], dim=1)
    pipe.tae_stream.decode_chunk_fixed = decode_per_latent
    print(f'[runner] SwiftVR loaded in {time.time() - start:.1f} s; decoder {args.decoder_dtype}, '
          f'clip {args.clip_len}, cudnn autotune {args.cudnn_autotune}, '
          f'{args.frames} frames (+{total - args.frames} padding), skip {args.skip}', flush=True)
    lq_h, lq_w = height + pad_y, width + pad_x
    out_h, out_w, out_pad_h, out_pad_w = pipe._target_size(lq_h, lq_w, None, args.scale)
    _, seconds = runner.run_pipeline(
        video_path=args.input, final_output_path=str(out_dir / 'unused.mp4'), png_output_dir=str(out_dir),
        tae_stream=pipe.tae_stream, dit_stream=pipe.dit_stream, prompt_emb=pipe.prompt_emb,
        device=pipe.device, dtype=pipe.dtype, total_frames=total, clip_len=args.clip_len,
        lq_h=lq_h, lq_w=lq_w, out_h=out_h, out_w=out_w, pad_h=out_pad_h, pad_w=out_pad_w,
        upscale_mode=pipe.upscale_mode, source_fps=0.0, png_save=True, quality=0)
    if reader.grab():
        raise ValueError(f'{args.input} has more than {args.frames} frames')
    if written[0] != args.frames - args.skip:
        raise RuntimeError(f'wrote {written[0]} frames, expected {args.frames - args.skip}')
    print(json.dumps({'frames': written[0], 'seconds': round(seconds, 1),
                      'seconds_per_frame': round(seconds / written[0], 3),
                      'peak_allocated_gib': round(torch.cuda.max_memory_allocated() / 2**30, 1)}), flush=True)


if __name__ == '__main__':
    main()
