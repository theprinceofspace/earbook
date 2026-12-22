FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends curl fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY templates ./templates
COPY static ./static
RUN mkdir -p /app/data

ENV PYTHONUNBUFFERED=1
EXPOSE 5555
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
    CMD curl -fs http://localhost:5555/health || exit 1

CMD ["python", "main.py"]
