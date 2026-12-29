FROM denoland/deno:bin AS deno

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    XDG_CACHE_HOME=/tmp/.cache \
    TEMP_DIR=/tmp/tg_media_dl \
    PORT=8080

# Install ffmpeg/ffprobe for video+audio merging and MP3/M4A extraction
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Include Deno JS runtime for YouTube JavaScript challenges in yt-dlp
COPY --from=deno /deno /usr/local/bin/deno

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Run as unprivileged user
RUN useradd --create-home --shell /bin/bash botuser \
    && mkdir -p /tmp/tg_media_dl /tmp/.cache \
    && chown -R botuser:botuser /app /tmp/tg_media_dl /tmp/.cache

COPY --chown=botuser:botuser VERSION main.py pyproject.toml ./
COPY --chown=botuser:botuser bot ./bot

USER botuser

EXPOSE 8080

CMD ["python", "main.py"]
