FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libgl1 \
        libglib2.0-0 \
        libgomp1 \
        libsm6 \
        libxext6 \
        libxrender1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY web ./web
COPY samples ./samples

ENV PHOTO_TO_PRINT_ROOT=/app \
    PHOTO_TO_PRINT_DATA=/data \
    PYTHONDONTWRITEBYTECODE=1

RUN pip install --no-cache-dir .

EXPOSE 8080
CMD ["photo-to-print", "--serve", "--host", "0.0.0.0", "--port", "8080"]
