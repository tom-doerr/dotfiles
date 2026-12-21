# SeedVR2 full-video renders as a container (GPU jobs on the Sparks run through gpu-run, which takes docker run args).
# The checkout and checkpoints are mounted from ~/seedvr2-bench; this image only supplies the Python stack + ffmpeg,
# pinned to the versions the host venv was validated with (diffusers 0.39.0, transformers 5.5.4).
#   docker build -t seedvr2-runner:ngc2601 -f seedvr2.Dockerfile .
FROM nvcr.io/nvidia/pytorch:26.01-py3
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# NGC pins its own packages through PIP_CONSTRAINT; these additions must not move torch or numpy.
RUN pip install --no-cache-dir diffusers==0.39.0 transformers==5.5.4 peft rotary_embedding_torch \
        omegaconf einops gguf \
 && pip install --no-cache-dir --no-deps opencv-python-headless \
 && python -c "import torch, cv2, PIL, diffusers, transformers; print(torch.__version__, cv2.__version__)"
