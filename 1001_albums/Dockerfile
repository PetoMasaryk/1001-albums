FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY albums.json ./albums.json

# Catalogue seed and writable data directory.
# /data is where Home Assistant keeps app (add-on) data and includes it in backups.
ENV ALBUMS_JSON=/app/albums.json \
    DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8099

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099"]
