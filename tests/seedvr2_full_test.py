"""Exercise actual variable frame timing and Opus packet preservation."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from PIL import Image

SCRIPT = Path(__file__).resolve().parents[1] / 'mpv-sr/seedvr2_full.py'
spec = importlib.util.spec_from_file_location('seedvr2_full', SCRIPT)
full = importlib.util.module_from_spec(spec)
spec.loader.exec_module(full)


class FullRenderTest(unittest.TestCase):
    def test_irregular_timestamps_and_opus_survive_encoding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.mkv'
            subprocess.run([
                'ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                'testsrc2=size=80x60:rate=25:duration=0.16', '-f', 'lavfi', '-i',
                'sine=frequency=440:duration=0.3', '-vf',
                "settb=1/1000,setpts='if(eq(N,0),0,if(eq(N,1),33,if(eq(N,2),101,180)))'",
                '-c:v', 'ffv1', '-fps_mode', 'passthrough', '-enc_time_base', '1:1000',
                '-c:a', 'libopus', '-avoid_negative_ts', 'disabled', str(source)], check=True)
            timeline = full.timestamps(full.probe(source))
            self.assertEqual([str(t) for t in timeline], ['0.000000', '0.033000', '0.101000', '0.180000'])
            frames = []
            for i in range(4):
                path = root / f'frame_{i:06d}.png'
                Image.new('RGB', (160, 120), (20 + i * 60,) * 3).save(path)
                frames.append(path)
            output = root / 'render.mkv'
            with (root / 'encode.log').open('w') as log:
                try:
                    record = full.encode(source, frames, output, timeline, (160, 120), log)
                except Exception:
                    log.flush()
                    print((root / 'encode.log').read_text())
                    raise
            self.assertTrue(record['full_decode_passed'])
            self.assertTrue(record['audio_sha256_matches_source'])
            self.assertEqual(full.timestamps(full.probe(output)), timeline)
            raw = subprocess.check_output([
                'ffmpeg', '-v', 'error', '-i', str(output), '-vf', 'scale=1:1,format=gray',
                '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
            self.assertEqual(len(raw), 4)
            self.assertTrue(all(abs(actual - expected) <= 2
                                for actual, expected in zip(raw, [20, 80, 140, 200])))
            rates = json.loads(subprocess.check_output([
                'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                'stream=avg_frame_rate', '-of', 'json', str(output)]))
            self.assertEqual(rates['streams'][0]['avg_frame_rate'], '25/1')
            audio_pts = [subprocess.check_output([
                'ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries',
                'packet=pts_time', '-of', 'csv=p=0', str(path)]) for path in (source, output)]
            self.assertEqual(*audio_pts)
            self.assertFalse(output.with_name('render.partial.mkv').exists())
            with self.assertRaises(FileExistsError):
                full.encode(source, frames, output, timeline, (160, 120), None)
            with self.assertRaisesRegex(ValueError, 'Expected 4 images'):
                full.encode(source, frames[:-1], root / 'short.mkv', timeline, (160, 120), None)
            self.assertFalse((root / 'short.mkv').exists())
            (root / 'again.partial.mkv').write_bytes(b'cut off by a stop')  # an interrupted encode
            again = full.encode(source, frames, root / 'again.mkv', timeline, (160, 120), None)
            self.assertTrue(again['full_decode_passed'])

    def test_master_keeps_more_than_8_bits_from_16_bit_pngs(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.mkv'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=80x60:rate=24',
                            '-f', 'lavfi', '-i', 'sine=duration=0.2', '-frames:v', '3', '-c:v', 'ffv1',
                            '-c:a', 'libopus', str(source)], check=True)
            ramp = np.linspace(0.2, 0.3, 160)  # ~26 steps at 8 bits, ~410 at 12
            frame = np.round(np.broadcast_to(ramp[None, :, None], (120, 160, 3)) * 65535).astype(np.uint16)
            frames = []
            for i in range(3):
                frames.append(root / f'frame_{i:06d}.png')
                cv2.imwrite(str(frames[-1]), frame)
            timeline = full.timestamps(full.probe(source))
            master = root / 'master.mkv'
            with (root / 'encode.log').open('w') as log:
                full.encode(source, frames, master, timeline, (160, 120), log, full.HEVC_MASTER)
            raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(master), '-frames:v', '1',
                                           '-f', 'rawvideo', '-pix_fmt', 'gray16le', '-'])
            row = np.frombuffer(raw, np.uint16).reshape(120, 160)[60]
            self.assertGreater(len(np.unique(row)), 100)

    def test_resume_cut_merge_and_truncated_last_frame(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'source.mkv'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=24',
                            '-frames:v', '30', '-c:v', 'libvpx-vp9', '-g', '12', str(source)], check=True)
            full.cut_remaining(source, 17, 30, root / 'cut.mkv')  # mid-GOP start, verified frame-exact
            with self.assertRaisesRegex(ValueError, 'expected 12'):
                full.cut_remaining(source, 17, 29, root / 'cut2.mkv')  # wrong total is caught
            main = root / 'job/frames/source'
            main.mkdir(parents=True)
            for i in range(5):
                Image.new('RGB', (8, 8)).save(main / f'source_{i:06d}.png')
            (main / 'source_000004.png').write_bytes((main / 'source_000004.png').read_bytes()[:30])
            self.assertEqual(full.contiguous(main, 'source'), 4)  # the half-written frame is dropped
            segment = root / 'job/segments/4/resume-000004'
            segment.mkdir(parents=True)
            for i in range(3):
                Image.new('RGB', (8, 8)).save(segment / f'resume-000004_{i:06d}.png')
            self.assertEqual(full.merge_segments(root / 'job', main, 'source'), 7)
            self.assertFalse((root / 'job/segments/4').exists())
            (main / 'source_000009.png').write_bytes(b'')
            with self.assertRaisesRegex(ValueError, 'gap'):
                full.contiguous(main, 'source')

    def test_output_prefix_comes_from_project_directory(self):
        self.assertEqual(full.project_prefix(Path('/v/pink-hyhOSLsNIvY')), 'pink')
        # YouTube ids may contain '-', so the id is taken by length, not by the last dash.
        self.assertEqual(full.project_prefix(Path('/v/rihanna-sm-Kd-6HFQ_LUc')), 'rihanna-sm')
        with self.assertRaisesRegex(ValueError, 'YouTube id'):
            full.project_prefix(Path('/v/no_id_here'))


if __name__ == '__main__':
    unittest.main()
