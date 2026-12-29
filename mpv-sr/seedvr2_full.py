#!/usr/bin/env python3
"""Queue full-length SeedVR2 renders, preserving source timestamps and audio."""
import argparse
from datetime import datetime
from decimal import Decimal
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time


class NotStarted(Exception):
    """The runner exited EX_TEMPFAIL (no CUDA context yet, or SwiftVR's memory floor; frames so far are kept):
    try again later."""


def save(path, value):
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def probe(path):
    # -show_frames decodes every frame, and ffprobe (unlike ffmpeg) decodes on one thread unless told: a 4K master
    # took ~16 min that way, 4.7x less with every thread (Dec 29 2026, same timestamps).
    return json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-threads', '0', '-select_streams', 'v:0', '-show_streams',
        '-show_frames', '-show_entries',
        'stream=width,height:frame=best_effort_timestamp_time', '-of', 'json', str(path)]))


def timestamps(info):
    return [Decimal(f['best_effort_timestamp_time']) for f in info['frames']]


def audio_hash(path):
    return subprocess.check_output([
        'ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0',
        '-c', 'copy', '-f', 'hash', '-hash', 'sha256', '-'], text=True).strip()


# (pixel format, encoder options). CRF values are hand-set quality targets, not derived:
# PLAYBACK_X264 = the original full-song output; HEVC_MASTER = near-lossless 12-bit 4:4:4 to regrade or
# re-encode later (user 2026-12-21); HEVC_PLAYBACK = 4:2:0 10-bit, which the Spark's NVDEC can decode.
PLAYBACK_X264 = ('yuv444p10le', ['-c:v', 'libx264', '-preset', 'fast', '-crf', '14', '-threads', '4'])
HEVC_MASTER = ('yuv444p12le', ['-c:v', 'libx265', '-preset', 'medium', '-crf', '4', '-x265-params', 'log-level=warning'])
HEVC_PLAYBACK = ('yuv420p10le', ['-c:v', 'libx265', '-preset', 'medium', '-crf', '16', '-x265-params', 'log-level=warning'])


def encode(source, frames, output, timeline, size, log, codec=PLAYBACK_X264, check_frames=True):
    """Publish only a fully decoded render with matching frame PTS and audio. check_frames=False skips reading
    every PNG first (the caller just did that for another encode of the same frames)."""
    from PIL import Image
    if output.exists():
        raise FileExistsError(output)
    if len(frames) != len(timeline):
        raise ValueError(f'Expected {len(timeline)} images, found {len(frames)}')
    if len(timeline) < 2 or any(b <= a for a, b in zip(timeline, timeline[1:])):
        raise ValueError('Source timestamps must increase strictly')
    if any(t * 1000 != int(t * 1000) for t in timeline):
        raise ValueError('This Matroska renderer requires millisecond source timestamps')
    for path in frames if check_frames else ():
        with Image.open(path) as im:
            if im.size != size:
                raise ValueError(f'Wrong dimensions in {path}: {im.size}')
            im.verify()
    manifest = frames[0].parent / 'encode.ffconcat'
    lines = ['ffconcat version 1.0']
    for i, path in enumerate(frames):
        if '\n' in str(path):
            raise ValueError('Newlines in image paths are unsupported')
        quoted = str(path.resolve()).replace("'", "'\\''")
        duration = (timeline[i + 1] - timeline[i] if i + 1 < len(timeline)
                    else timeline[-1] - timeline[-2])
        lines += [f"file '{quoted}'", 'option framerate 1000', f'duration {duration}']
    manifest.write_text('\n'.join(lines) + '\n')
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(output.stem + '.partial.mkv')
    # A stop while ffmpeg ran (a preemptible turn giving way, Dec 28) leaves .partial.mkv. Only a file that passed
    # the checks below is renamed to the output, so it is no output: encode again from the start.
    if partial.exists():
        print(f'removing interrupted encode {partial} ({partial.stat().st_size / 1e9:.1f} GB)', flush=True)
        partial.unlink()
    # The source supplies the video clock and nominal frame rate. The blend
    # selects only generated pixels; matching per-frame PTS prevents repeats.
    pix_fmt, codec_args = codec
    filters = (f'[1:v]scale={size[0]}:{size[1]}:flags=neighbor,format={pix_fmt}[clock];'
               f'[0:v]scale=iw:ih:out_color_matrix=bt709:out_range=tv,format={pix_fmt}[generated];'
               '[clock][generated]blend=all_expr=B:shortest=1:repeatlast=0[v]')
    command = ['ffmpeg', '-v', 'warning', '-n', '-copyts', '-filter_complex_threads', '2',
               '-itsoffset', str(timeline[0]), '-f', 'concat', '-safe', '0', '-i', str(manifest),
               '-i', str(source), '-filter_complex', filters, '-map', '[v]', '-map', '1:a:0',
               *codec_args, '-fps_mode', 'passthrough', '-enc_time_base', '1:1000',
               '-color_range', 'tv', '-colorspace', 'bt709', '-color_trc', 'bt709',
               '-color_primaries', 'bt709', '-c:a', 'copy', '-avoid_negative_ts', 'disabled',
               str(partial)]
    subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(partial),
                    '-f', 'null', '-'], stdout=log, stderr=subprocess.STDOUT, check=True)
    result = probe(partial)
    if timestamps(result) != timeline:
        raise ValueError('Output frame count or timestamps differ from source')
    stream = result['streams'][0]
    if (stream['width'], stream['height']) != size:
        raise ValueError('Output dimensions differ from target')
    digest = audio_hash(source)
    if audio_hash(partial) != digest:
        raise ValueError('Audio packets changed during remux')
    partial.rename(output)
    return dict(output=str(output), frames=len(timeline), width=size[0], height=size[1],
                full_decode_passed=True, max_video_pts_deviation_seconds=0,
                audio_sha256_matches_source=True, audio_hash=digest,
                output_sha256=sha256(output))


def contiguous(directory, stem):
    """Frames <stem>_000000.png... present without a gap. A stopped render can leave its last PNG
    half-written: that one is removed. Frames after a gap are an error, never skipped."""
    from PIL import Image
    names = {path.name for path in directory.glob('*.png')}
    done = 0
    while f'{stem}_{done:06d}.png' in names:
        done += 1
    if len(names) != done:
        raise ValueError(f'{directory}: frames after a gap at {done}')
    if done:
        last = directory / f'{stem}_{done - 1:06d}.png'
        try:
            with Image.open(last) as image:
                image.load()
        except OSError:
            last.unlink()
            done -= 1
    return done


def merge_segments(job, frame_dir, stem):
    """Move each resumed segment's frames (segments/<first frame>/) into the main sequence."""
    frame_dir.mkdir(parents=True, exist_ok=True)
    done = contiguous(frame_dir, stem)
    for segment in sorted((job / 'segments').glob('[0-9]*'), key=lambda path: int(path.name)):
        first = int(segment.name)
        if first != done:
            raise ValueError(f'{segment} does not continue the {done} frames already done')
        name = f'resume-{first:06d}'
        made = contiguous(segment / name, name) if (segment / name).exists() else 0
        for i in range(made):
            (segment / name / f'{name}_{i:06d}.png').rename(frame_dir / f'{stem}_{first + i:06d}.png')
        shutil.rmtree(segment)
        done = first + made
    return done


def cut_remaining(source, first, total, path):
    """Frames first.. of source as a lossless file: SeedVR2 skips frames with an OpenCV seek, which is
    not frame-exact on VP9 in Matroska. Proven by comparing the cut's first frame with the source's,
    both read through OpenCV as SeedVR2 reads them."""
    import cv2
    import numpy as np
    subprocess.run(['ffmpeg', '-v', 'error', '-n', '-i', str(source), '-map', '0:v:0',
                    '-vf', f'select=gte(n\\,{first})', '-fps_mode', 'passthrough', '-c:v', 'ffv1',
                    str(path)], check=True)
    count = int(subprocess.check_output([
        'ffprobe', '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries',
        'stream=nb_read_packets', '-of', 'csv=p=0', str(path)], text=True))
    if count != total - first:
        raise ValueError(f'{path} has {count} frames, expected {total - first}')
    reader = cv2.VideoCapture(str(source))
    for _ in range(first):
        if not reader.grab():
            raise ValueError(f'OpenCV read only {_} frames of {source}')
    ok_source, expected = reader.read()
    ok_cut, actual = cv2.VideoCapture(str(path)).read()
    if not (ok_source and ok_cut and np.array_equal(expected, actual)):
        raise ValueError(f'First frame of {path} differs from source frame {first}')


def project_prefix(root):
    """Output name prefix: the project directory is '<name>-<11-character YouTube id>'."""
    name = root.name
    if len(name) < 13 or name[-12] != '-':
        raise ValueError(f'Project directory must be named <name>-<YouTube id>: {root}')
    return name[:-12]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', type=Path)
    parser.add_argument('--models', nargs='+', choices=['3b', '7b', 'swiftvr'], default=['3b', '7b'])
    parser.add_argument('--swiftvr-root', type=Path, default=Path.home() / 'swiftvr',
                        help='SwiftVR code + weights (swiftvr_run.py docstring)')
    parser.add_argument('--clip-len', type=int, default=8, help='SwiftVR frames per chunk (4n)')
    parser.add_argument('--drop-caches', action='store_true')
    parser.add_argument('--scale', type=int, default=2, help='integer upscale factor')
    parser.add_argument('--batch-size', type=int, default=33, help='SeedVR2 frames per batch (4n+1)')
    parser.add_argument('--chunk-size', type=int, default=91, help='frames loaded per streaming chunk')
    parser.add_argument('--vae-tile', type=int, default=0,
                        help='tile size for VAE encode and decode; 0 = untiled')
    parser.add_argument('--python', default=str(Path.home() / 'seedvr2-bench/venv/bin/python'),
                        help='interpreter with SeedVR2 dependencies (python3 inside the container)')
    parser.add_argument('--archive', action='store_true',
                        help='16-bit PNG frames; outputs an HEVC 12-bit 4:4:4 .master.mkv and an HEVC 10-bit playback copy')
    parser.add_argument('--delete-frames', action='store_true',
                        help='delete the PNG frames once the output is validated and published')
    parser.add_argument('--no-encode', action='store_true',
                        help='stop once inference is complete (status rendered): the GPU job ends, a later run encodes')
    args = parser.parse_args()
    if (args.batch_size - 1) % 4:
        parser.error('--batch-size must be 4n+1')
    root = args.project.resolve()
    prefix = project_prefix(root)
    source = root / 'source.mkv'
    work = root / 'work/seedvr-full'
    work.mkdir(parents=True, exist_ok=True)
    lock = (work / 'queue.lock').open('w')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    repo = Path.home() / 'seedvr2-bench/ComfyUI-SeedVR2_VideoUpscaler'
    python = args.python
    runner = Path(__file__).with_name('seedvr2_run.py')
    swift_runner = Path(__file__).with_name('swiftvr_run.py')
    source_info = probe(source)
    timeline = timestamps(source_info)
    stream = source_info['streams'][0]
    size = (stream['width'] * args.scale, stream['height'] * args.scale)
    source_hash = sha256(source)
    queue_path = work / 'status.json'
    queue = dict(status='running', source=str(source), source_sha256=source_hash,
                 source_frames=len(timeline), target_size=size,
                 tooling_commit=subprocess.check_output([
                     'git', '-C', str(runner.parent), 'rev-parse', 'HEAD'], text=True).strip(),
                 started_at=datetime.now().astimezone().isoformat(),
                 models={model: dict(status='queued', saved_frames=0) for model in args.models})
    save(queue_path, queue)
    metadata_path = root / 'comparison.json'
    # comparison.json is written by the comparison workflow; a render-only project starts it here.
    metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
    metadata['seedvr2_full_song_started'] = True
    metadata['seedvr2_full_song_status'] = str(queue_path.relative_to(root))
    save(metadata_path, metadata)
    for model in args.models:
        job = work / model
        job.mkdir(exist_ok=True)
        swift = model == 'swiftvr'
        name = 'swiftvr' if swift else f'seedvr2-{model}'
        output = root / f'full/{prefix}-{name}-{args.scale}x.mkv'
        status = queue['models'][model]
        start = time.monotonic()
        try:
            # A resume restarts SwiftVR's causal state: re-run at least one first chunk (clip + 4 frames) before
            # the first missing frame, from a multiple of clip_len, so the chunks after it hold the same frames as
            # in an uninterrupted run (its boundaries: clip + 4 + k * clip). Resumed from 29 (unaligned), the frames
            # after the resume matched an uninterrupted run at ~30 dB PSNR; the frames before it at ~52 dB.
            warmup = args.clip_len + 4
            if swift:
                weights = args.swiftvr_root / 'checkpoints'
                spec = dict(source_sha256=source_hash, model='swiftvr',
                            model_sha256=sha256(weights / 'transformer/diffusion_pytorch_model.safetensors'),
                            reae_sha256=sha256(weights / 'reae.safetensors'), frames=len(timeline),
                            clip_len=args.clip_len, scale=args.scale, decoder_dtype='float32', png_bits=16,
                            resume_warmup=warmup, runner_sha256=sha256(swift_runner))
            else:
                checkpoint = repo / f'models/SEEDVR2/seedvr2_ema_{model}_fp16.safetensors'
                spec = dict(source_sha256=source_hash, model=checkpoint.name,
                            model_sha256=sha256(checkpoint), frames=len(timeline),
                            batch_size=args.batch_size, chunk_size=args.chunk_size,
                            temporal_overlap=4, seed=42,
                            resolution=size[1], attention='sdpa', color_correction='lab',
                            runner_sha256=sha256(runner))
                if args.vae_tile:
                    spec['vae_tile'] = args.vae_tile
                if args.archive:
                    spec['png_bits'] = 16
            complete = output.with_suffix('.json')
            if complete.exists():
                previous = json.loads(complete.read_text())
                if (previous['spec'] == spec and previous['full_decode_passed']
                        and output.exists() and sha256(output) == previous['output_sha256']):
                    status.update(status='completed', saved_frames=len(timeline), output=str(output))
                    save(queue_path, queue)
                    continue
                raise ValueError(f'Existing completion record does not match this job: {complete}')
            if output.exists():
                raise FileExistsError(output)
            frame_root = job / 'frames'
            frame_dir = frame_root / source.stem
            inference_complete = job / 'inference-complete.json'
            if inference_complete.exists():
                if json.loads(inference_complete.read_text()) != spec:
                    raise ValueError('Saved inference uses different settings or input')
            else:
                # A stopped render resumes where it stopped, only with the settings it started with.
                partial_spec = job / 'inference-spec.json'
                if partial_spec.exists():
                    if json.loads(partial_spec.read_text()) != spec:
                        raise ValueError('Partial inference uses different settings or input')
                elif frame_dir.exists() and any(frame_dir.iterdir()):
                    raise FileExistsError(f'Preserved incomplete inference: {frame_dir}')
                else:
                    save(partial_spec, spec)
                done = merge_segments(job, frame_dir, source.stem)
                render_input, render_root, watch = source, frame_root, frame_dir
                # the cut starts this many frames early, their outputs dropped
                skip = done - max(0, done - warmup) // args.clip_len * args.clip_len if swift else 0
                if done:
                    segment = job / 'segments' / str(done)
                    segment.mkdir(parents=True)
                    render_input = segment / f'resume-{done:06d}.mkv'
                    print(f'{model}: resuming at frame {done}', flush=True)
                    cut_remaining(source, done - skip, len(timeline), render_input)
                    render_root, watch = segment, segment / render_input.stem
                if args.drop_caches:
                    session = subprocess.check_output([
                        'tmux', 'display-message', '-p', '-t', os.environ['TMUX_PANE'], '#S'], text=True).strip()
                    if session != 'base':
                        raise RuntimeError('sudo drop-caches must run in tmux base')
                    subprocess.run(['sudo', '-n', 'drop-caches'], check=True)
                if swift:
                    command = [str(python), '-u', str(swift_runner), str(render_input), '--output', str(render_root),
                               '--root', str(args.swiftvr_root), '--frames', str(len(timeline) - done + skip),
                               '--skip', str(skip), '--scale', str(args.scale), '--clip-len', str(args.clip_len)]
                else:
                    command = [str(python), '-u', str(runner), str(render_input), '--output', str(render_root),
                               '--output_format', 'png', '--dit_model', checkpoint.name,
                               '--attention_mode', 'sdpa', '--resolution', str(size[1]),
                               '--batch_size', str(args.batch_size), '--temporal_overlap', '4',
                               '--chunk_size', str(args.chunk_size), '--seed', '42',
                               '--color_correction', 'lab', '--load_cap', str(len(timeline) - done), '--debug']
                if args.vae_tile and not swift:
                    command += ['--vae_encode_tiled', '--vae_encode_tile_size', str(args.vae_tile),
                                '--vae_decode_tiled', '--vae_decode_tile_size', str(args.vae_tile)]
                env = dict(os.environ, MALLOC_TRIM_THRESHOLD_='0', PYTHONDONTWRITEBYTECODE='1',
                           SEEDVR2_PNG_BITS='16' if args.archive else '8')
                status.update(status='rendering', command=command,
                              started_at=datetime.now().astimezone().isoformat(), spec=spec,
                              log=str(job / 'inference.log'))
                save(queue_path, queue)
                print(f'{model}: rendering frames {done}-{len(timeline) - 1}', flush=True)
                with (job / 'inference.log').open('a') as log:
                    proc = subprocess.Popen(['nice', '-n', '10', *command], cwd=args.swiftvr_root if swift else repo,
                                            stdout=log, stderr=subprocess.STDOUT, env=env)
                    status['pid'] = proc.pid
                    save(queue_path, queue)
                    while proc.poll() is None:
                        saved = done + len(list(watch.glob('*.png')))
                        if saved != status['saved_frames']:
                            print(f'{model}: {saved}/{len(timeline)} frames saved', flush=True)
                        status.update(saved_frames=saved,
                                      elapsed_seconds=round(time.monotonic() - start, 1))
                        save(queue_path, queue)
                        time.sleep(30)
                    if proc.returncode == os.EX_TEMPFAIL:
                        raise NotStarted(f'Runner stopped for now (EX_TEMPFAIL); see {job / "inference.log"}')
                    if proc.returncode:
                        raise RuntimeError(f'Inference exited {proc.returncode}; see {job / "inference.log"}')
                if merge_segments(job, frame_dir, source.stem) != len(timeline):
                    raise ValueError('Inference ended without every frame')
                save(inference_complete, spec)
            frames = sorted(frame_dir.glob('*.png'))
            expected = [f'{source.stem}_{i:06d}.png' for i in range(len(timeline))]
            if [path.name for path in frames] != expected:
                raise ValueError('PNG frame sequence is incomplete or out of order')
            if args.no_encode:
                status.update(status='rendered', saved_frames=len(frames))
                save(queue_path, queue)
                print(f'{model}: inference complete; the encode is left to a later run', flush=True)
                continue
            status.update(status='encoding and validating', saved_frames=len(frames))
            save(queue_path, queue)
            print(f'{model}: inference complete; encoding and validating', flush=True)
            with (job / 'encoding.log').open('a') as log:
                master, checked = None, False
                if args.archive:
                    master_path = output.with_name(output.stem + '.master.mkv')
                    if master_path.exists():  # an earlier attempt published it; trust it only if it decodes
                        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(master_path), '-f', 'null', '-'],
                                       stdout=log, stderr=subprocess.STDOUT, check=True)
                        master = dict(output=str(master_path), output_sha256=sha256(master_path))
                    else:
                        master = encode(source, frames, master_path, timeline, size, log, HEVC_MASTER)
                        checked = True  # every PNG was just read; the playback encode need not read them again
                result = encode(source, frames, output, timeline, size, log,
                                HEVC_PLAYBACK if args.archive else PLAYBACK_X264, check_frames=not checked)
                if master:
                    result['master'] = master
            result.update(spec=spec, tooling_commit=queue['tooling_commit'],
                          elapsed_seconds=round(time.monotonic() - start, 2),
                          completed_at=datetime.now().astimezone().isoformat())
            if args.delete_frames:
                for path in frames:
                    path.unlink()
                result['frames_deleted'] = True
            save(complete, result)
            playlist = root / 'full-versions.m3u'
            entries = playlist.read_text().splitlines() if playlist.exists() else ['#EXTM3U']
            entry = str(output.relative_to(root))
            if entry not in entries:
                entries.append(entry)
                playlist.write_text('\n'.join(entries) + '\n')
            metadata = root / 'comparison.json'
            data = json.loads(metadata.read_text())
            data.setdefault('full_song_seedvr2', {})[model] = result
            data['seedvr2_full_song_started'] = True
            save(metadata, data)
            status.update(status='completed', output=str(output), elapsed_seconds=result['elapsed_seconds'])
            print(f'{model}: validated and published {output}', flush=True)
        except NotStarted as error:
            status.update(status='not_started', error=str(error))
            print(f'{model}: {error}', flush=True)
        except Exception as error:
            status.update(status='failed', error=str(error))
            print(f'{model}: {error}', flush=True)
        save(queue_path, queue)
    done = {'completed', 'rendered'} if args.no_encode else {'completed'}
    finished = 'rendered' if args.no_encode else 'completed'
    queue['status'] = finished if all(s['status'] in done for s in queue['models'].values()) else 'failed'
    queue['finished_at'] = datetime.now().astimezone().isoformat()
    save(queue_path, queue)
    print(f'Queue {queue["status"]}', flush=True)
    if any(s['status'] == 'not_started' for s in queue['models'].values()):
        raise SystemExit(os.EX_TEMPFAIL)
    raise SystemExit(0 if queue['status'] == finished else 1)


if __name__ == '__main__':
    main()
