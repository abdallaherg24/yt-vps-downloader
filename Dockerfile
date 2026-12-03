FROM python:3.11-slim-bookworm

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

ARG BGUTIL_VERSION=

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DENO_INSTALL=/usr/local \
    HOME=/tmp \
    DOWNLOAD_DIR=/app/downloads

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl ffmpeg unzip \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://deno.land/install.sh | sh \
    && deno --version

RUN pip install -U --pre "yt-dlp[default]" \
    && pip install -U "bgutil-ytdlp-pot-provider${BGUTIL_VERSION:+==${BGUTIL_VERSION}}"

WORKDIR /app

COPY yt_client.py cli.py ./

RUN mkdir -p /app/downloads && chmod 777 /app/downloads

USER 1000:1000

ENTRYPOINT ["python", "cli.py"]
CMD ["--check"]