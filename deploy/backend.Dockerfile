# Probe API and background worker (same image, different command).
#   docker build -f deploy/backend.Dockerfile -t probe-api .                    # text mode, small
#   docker build -f deploy/backend.Dockerfile --build-arg VOICE=true -t probe-api:voice .
# VOICE=true adds CPU speech: faster-whisper (base.en) + Piper, models baked in at build time.

FROM python:3.13-slim AS build
ARG VOICE=false
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /src
COPY backend/pyproject.toml backend/requirements.lock ./
COPY backend/app ./app
# Exact pins, no transitive surprises (see the header of requirements.lock).
RUN pip install --no-deps -r requirements.lock && pip install --no-deps .
RUN if [ "$VOICE" = "true" ]; then       pip install "faster-whisper==1.2.1" "onnxruntime==1.32.0" "piper-tts==1.8.0";     fi
RUN mkdir -p /opt/models && if [ "$VOICE" = "true" ]; then \
      python -m piper.download_voices en_US-lessac-medium --download-dir /opt/models/piper && \
      python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8', download_root='/opt/models/whisper')"; \
    fi

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH \
    APP_ENV=production MODELS_DIR=/opt/models STORAGE_DIR=/data/storage \
    TTS_VOICE=/opt/models/piper/en_US-lessac-medium.onnx \
    STT_DEVICE=cpu STT_CPU_MODEL=base.en
RUN useradd --create-home --uid 10001 probe && mkdir -p /data/storage && chown probe /data/storage
COPY --from=build /opt/venv /opt/venv
COPY --from=build --chown=probe /opt/models /opt/models
WORKDIR /app
COPY --chown=probe backend/app ./app
COPY --chown=probe backend/alembic ./alembic
COPY --chown=probe backend/alembic.ini ./
USER probe
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"
# One process per container: scale by adding containers (~50 voice sessions each,
# measured in load tests). Behind a load balancer, trust its X-Forwarded-* headers.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--ws-max-size", "65536", \
     "--timeout-graceful-shutdown", "30"]
