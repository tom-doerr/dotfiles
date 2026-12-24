#!/usr/bin/env python3
"""Run the installed SeedVR2 CLI on Spark with explicit phase memory cleanup."""
from functools import wraps
from pathlib import Path
import os
import runpy
import sys


def with_memory_release(cleanup, clear_memory):
    """Release unused allocator blocks only after upstream model cleanup returns."""
    @wraps(cleanup)
    def release(*args, **kwargs):
        result = cleanup(*args, **kwargs)
        clear_memory(deep=True, force=True)
        return result
    return release


def without_move_before_delete(move):
    """Upstream copies a model to the CPU just before deleting it (reason 'releasing GPU memory'), and skips
    that only on Apple's unified memory. GB10 is unified too: for the 7B DiT the copy took 182 s per chunk
    and left 14 GB of CPU RAM held. release_model_memory frees CUDA weights in place without it."""
    @wraps(move)
    def maybe_move(*args, reason=None, **kwargs):
        if reason == 'releasing GPU memory':
            return None
        return move(*args, reason=reason, **kwargs)
    return maybe_move


def save_frames_16bit(frames_tensor, output_dir, base_name, start_index=0):
    """Replaces upstream save_frames_to_image: 16-bit PNG, rounded. Upstream writes
    (x * 255).astype(uint8), which drops the float output to 8 bits and truncates (half a step dark)."""
    import cv2
    import numpy as np
    frames = frames_tensor.cpu().numpy()
    if frames.ndim != 4 or frames.shape[3] != 3:
        raise ValueError(f'Expected RGB frames [T, H, W, 3], got {frames.shape}')
    frames = np.round(np.clip(frames, 0, 1) * 65535).astype(np.uint16)
    os.makedirs(output_dir, exist_ok=True)
    for idx, frame in enumerate(frames):
        path = os.path.join(output_dir, f'{base_name}_{start_index + idx:06d}.png')
        if not cv2.imwrite(path, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)):
            raise OSError(f'Could not write {path}')
    return len(frames)


def init_cuda_compacted(gib):
    """A new GB10 CUDA context needs one contiguous order>=9 block; on a fragmented Spark it fails with
    'out of memory' at the first allocation. Faulting in a MADV_HUGEPAGE area makes the kernel compact,
    so free it and create the context at once (same method as idea-rank scripts/splat_test/gpu_init.py)."""
    import mmap
    import torch
    huge = 2 << 20
    area = mmap.mmap(-1, int(gib * 2**30) // huge * huge, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
    area.madvise(mmap.MADV_HUGEPAGE)
    for offset in range(0, len(area), huge):
        area[offset] = 1
    area.close()
    try:
        torch.zeros(1, device='cuda')
        torch.cuda.synchronize()
    except torch.AcceleratorError as error:
        if 'out of memory' not in str(error):
            raise
        # Nothing started yet: EX_TEMPFAIL tells the caller to try again later, not that the render failed.
        print(f'[runner] no CUDA context after compacting {gib} GiB (fragmented memory): {error}', flush=True)
        raise SystemExit(os.EX_TEMPFAIL)
    print(f'[runner] CUDA context created after compacting {gib} GiB', flush=True)


def main():
    repo = Path.home() / 'seedvr2-bench/ComfyUI-SeedVR2_VideoUpscaler'
    # Set this before the dependency warmup imports torch, as the upstream CLI does.
    os.environ.setdefault('PYTORCH_CUDA_ALLOC_CONF', 'backend:cudaMallocAsync')
    compact_gib = float(os.environ.get('SEEDVR2_COMPACT_GIB', '0'))
    if compact_gib:
        init_cuda_compacted(compact_gib)

    # SeedVR2 installs a flash_attn stub. Warm these imports before that stub can
    # confuse transformers' package-metadata checks on systems without FlashAttention.
    import transformers.modeling_flash_attention_utils  # noqa: F401
    import transformers.integrations.flash_attention  # noqa: F401
    from transformers import AutoImageProcessor  # noqa: F401
    from diffusers.loaders import single_file_model  # noqa: F401
    import diffusers.models.autoencoders.vae  # noqa: F401
    import diffusers.models.transformers  # noqa: F401

    sys.path.insert(0, str(repo))
    from src.core import generation_phases
    from src.optimization.memory_manager import clear_memory

    # On UMA the CPU and CUDA allocators compete for the same physical memory.
    # Upstream only performs deep cleanup between streaming chunks. Also release
    # unused blocks after DiT and VAE disposal, before the next phase allocates.
    for name in ('cleanup_dit', 'cleanup_vae'):
        original = getattr(generation_phases, name)
        setattr(generation_phases, name, with_memory_release(original, clear_memory))
    print('[runner] enabled allocator cleanup after DiT and VAE disposal', flush=True)
    from src.optimization import memory_manager
    memory_manager.manage_model_device = without_move_before_delete(memory_manager.manage_model_device)
    print('[runner] models are deleted on the GPU without a copy to the CPU first', flush=True)
    sys.argv[0] = str(repo / 'inference_cli.py')
    # Load the CLI without running it, so its PNG writer can be replaced first.
    cli = runpy.run_path(sys.argv[0], run_name='seedvr2_cli')
    bits = os.environ.get('SEEDVR2_PNG_BITS', '8')
    if bits == '16':
        cli['main'].__globals__['save_frames_to_image'] = save_frames_16bit
        print('[runner] writing 16-bit PNG frames (rounded)', flush=True)
    elif bits != '8':
        raise ValueError(f'SEEDVR2_PNG_BITS must be 8 or 16, not {bits}')
    cli['main']()


if __name__ == '__main__':
    main()
