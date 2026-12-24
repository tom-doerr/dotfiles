"""Check cleanup ordering and cached-object preservation without loading models."""
import importlib.util
import os
from pathlib import Path
import unittest
import unittest.mock
import weakref

SCRIPT = Path(__file__).resolve().parents[1] / 'mpv-sr/seedvr2_run.py'
spec = importlib.util.spec_from_file_location('seedvr2_run', SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class Model:
    pass


class CleanupTest(unittest.TestCase):
    def test_releases_after_disposal_and_preserves_cached_models(self):
        for cache in (False, True):
            owner = Model()
            owner.model = Model()
            ref = weakref.ref(owner.model)
            calls = []

            def upstream(owner, cache_model):
                if not cache_model:
                    owner.model = None
                return 'done'

            def clear(**kwargs):
                self.assertEqual(kwargs, {'deep': True, 'force': True})
                self.assertEqual(ref() is not None, cache)
                calls.append('released')

            wrapped = runner.with_memory_release(upstream, clear)
            self.assertEqual(wrapped(owner, cache_model=cache), 'done')
            self.assertEqual(calls, ['released'])
            if cache:
                self.assertIs(owner.model, ref())

    def test_upstream_errors_are_preserved(self):
        def upstream():
            raise RuntimeError('cleanup failed')

        def clear(**kwargs):
            self.fail('must not mask an upstream cleanup failure')

        with self.assertRaisesRegex(RuntimeError, 'cleanup failed'):
            runner.with_memory_release(upstream, clear)()

    def test_skips_only_the_copy_before_deletion(self):
        moves = []
        move = runner.without_move_before_delete(lambda **kwargs: moves.append(kwargs['reason']) or 'moved')
        self.assertIsNone(move(model=Model(), reason='releasing GPU memory'))
        self.assertEqual(move(model=Model(), reason='model caching'), 'moved')
        self.assertEqual(move(model=Model(), reason='DiT upscaling'), 'moved')
        self.assertEqual(moves, ['model caching', 'DiT upscaling'])



class Frames:  # stands in for a torch tensor: .cpu().numpy()
    def __init__(self, array):
        self.array = array

    def cpu(self):
        return self

    def numpy(self):
        return self.array


class SixteenBitTest(unittest.TestCase):
    def test_rounds_to_16_bits_and_keeps_rgb_order(self):
        import tempfile
        import cv2
        import numpy as np
        frame = np.zeros((1, 2, 2, 3), np.float32)
        frame[0, 0, 0] = (0.5, 0.25, 1.2)  # 1.2: out of range is clipped
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(runner.save_frames_16bit(Frames(frame), directory, 'f', start_index=7), 1)
            back = cv2.imread(str(Path(directory) / 'f_000007.png'), cv2.IMREAD_UNCHANGED)
        self.assertEqual(back.dtype, np.uint16)
        self.assertEqual(back[0, 0].tolist(), [65535, 16384, 32768])  # BGR of round(x * 65535)


class FakeTorch:  # context creation fails as on a fragmented GB10
    class AcceleratorError(RuntimeError):
        pass

    def __init__(self, message):
        self.message = message

    def zeros(self, *args, **kwargs):
        raise self.AcceleratorError(self.message)


class CudaInitTest(unittest.TestCase):
    def run_init(self, message):
        with unittest.mock.patch.dict('sys.modules', torch=FakeTorch(message)):
            runner.init_cuda_compacted(0.01)

    def test_out_of_memory_at_context_creation_means_try_again(self):
        with self.assertRaises(SystemExit) as stop:
            self.run_init('CUDA error: out of memory')
        self.assertEqual(stop.exception.code, os.EX_TEMPFAIL)

    def test_other_cuda_errors_still_fail(self):
        with self.assertRaises(FakeTorch.AcceleratorError):
            self.run_init('CUDA error: no kernel image is available')


if __name__ == '__main__':
    unittest.main()
