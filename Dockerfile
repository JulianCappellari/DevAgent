FROM python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DEVAGENT_DATA_DIR=/var/lib/devagent
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home devagent \
    && install -d -o devagent -g devagent -m 0700 /var/lib/devagent

WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt
COPY devagent ./devagent
COPY prompts ./prompts
USER devagent
CMD ["python", "-m", "devagent"]
