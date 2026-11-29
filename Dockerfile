FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY live_ears ./live_ears

RUN pip install --no-cache-dir -e ".[local]"

ENV LIVE_EARS_HOST=0.0.0.0 \
    LIVE_EARS_PORT=8796 \
    LIVE_EARS_DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8796

CMD ["python", "-m", "live_ears.server"]
