FROM python:3.13-slim

# BlueZ provides gatttool and bluetoothctl, which the poller drives.
RUN apt-get update \
    && apt-get install -y --no-install-recommends bluez \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SPOOL_DIR=/data/spool

WORKDIR /srv
COPY blueconnect ./blueconnect
VOLUME /data

CMD ["python", "-m", "blueconnect", "run"]
