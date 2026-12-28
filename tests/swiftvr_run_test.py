"""swiftvr_run.py helpers that need no model: frame padding and 16-bit rounding."""
import importlib.util
from pathlib import Path
import sys
import unittest

MPV_SR = Path(__file__).resolve().parents[1] / 'mpv-sr'
sys.path.insert(0, str(MPV_SR))  # swiftvr_run imports seedvr2_run from its own directory
spec = importlib.util.spec_from_file_location('swiftvr_run', MPV_SR / 'swiftvr_run.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class SwiftVRRunTest(unittest.TestCase):
    def test_frames_pad_up_to_4n_plus_1(self):
        # SwiftVR would drop the frames past the last 4n+1; the runner pads instead (Rude Boy, Britney counts).
        self.assertEqual([runner.padded_count(n) for n in (1, 2, 5, 6, 5391, 6050)], [1, 5, 5, 9, 5393, 6053])

    def test_rounds_to_16_bits_and_writes_bgr(self):
        import torch
        frame = torch.zeros(3, 1, 2)
        frame[:, 0, 0] = torch.tensor([0.5, 0.25, 1.2])  # RGB; 1.2 is clipped
        out = runner.to_16bit_bgr(frame)
        self.assertEqual(out.dtype, torch.uint16)
        self.assertTrue(out.is_contiguous())  # cv2.imencode needs it after the channel flip
        self.assertEqual(out[0, 0].tolist(), [65535, 16384, 32768])  # BGR of round(x * 65535)

    def test_every_16_bit_level_survives_on_each_device(self):
        # The runner converts on the GPU (uint16 is a barebones dtype in torch): run this on the render host too.
        import torch
        levels = torch.arange(65536, dtype=torch.float32)
        for device in ['cpu'] + ['cuda'] * torch.cuda.is_available():
            frame = (levels / 65535).reshape(1, 1, 65536).expand(3, 1, 65536).to(device)
            out = runner.to_16bit_bgr(frame).cpu().numpy()
            self.assertEqual(out[0, :, 0].tolist(), list(range(65536)), device)


if __name__ == '__main__':
    unittest.main()
