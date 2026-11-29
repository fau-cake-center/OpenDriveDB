FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[postgres]"
ENV ODDB_DATA_DIR=/data
EXPOSE 8100
CMD ["uvicorn", "opendrivedb.api.main:app", "--host", "0.0.0.0", "--port", "8100"]
