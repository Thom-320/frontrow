FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY frontrow ./frontrow

RUN pip install --no-cache-dir -e ".[local]"

ENV FRONTROW_HOST=0.0.0.0 \
    FRONTROW_PORT=8796 \
    FRONTROW_DATA_DIR=/data

VOLUME ["/data"]
EXPOSE 8796

CMD ["python", "-m", "frontrow.server"]
