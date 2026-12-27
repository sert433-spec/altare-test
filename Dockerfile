FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -U -r requirements.txt
COPY app.py .
# Keep 1 worker: download jobs are stored in memory
CMD gunicorn --workers 1 --threads 8 --timeout 300 --bind 0.0.0.0:${PORT:-5000} app:app
