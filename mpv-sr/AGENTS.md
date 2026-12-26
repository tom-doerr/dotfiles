# Offline video

- Read OFFLINE.md. Keep a partial SeedVR2 render on its original settings.
  `seedvr2_full.py` compares `inference-spec.json` on resume, including
  chunk size, VAE tile size and the hash of `seedvr2_run.py`. Test other
  settings in a separate project. Resume PNGs start at zero inside
  `segments/<offset>/resume-<offset padded to 6 digits>/` until merged.
- The archive encoder verifies exact source frame timestamps. For a new
  frame rate, derive a separate file from the verified `.master.mkv`,
  validate its own timeline and preserve the original audio packets.
  Check source PTS before assuming a rate from Matroska metadata.
- CPU tests from the repo root, with FFmpeg, Pillow, NumPy and OpenCV
  available in the chosen Python environment, run via
  `python -B tests/seedvr2_run_test.py` and `python -B tests/seedvr2_full_test.py`.
