FROM python:3.12-bookworm
WORKDIR /case
RUN apt-get update && apt-get install -y --no-install-recommends xvfb x11vnc novnc websockify socat && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir playwright==1.65.2 pypdf==6.21.4 && python -m playwright install --with-deps chromium
COPY . .
ENTRYPOINT ["sh", "/case/start.sh"]
