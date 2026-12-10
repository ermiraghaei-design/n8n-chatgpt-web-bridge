FROM mcr.microsoft.com/playwright/python:v1.64.1-noble@sha256:330d401ae23c905896a0c26c66c36fc971b621519e7b11b435a8328d7bf6e031
RUN pip install --no-cache-dir playwright==1.64.1 && apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends x11vnc novnc websockify openbox && rm -rf /var/lib/apt/lists/*
COPY --chown=pwuser:pwuser app /app
RUN chmod 755 /app/start.sh
USER pwuser
ENV DISPLAY=:99 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
ENTRYPOINT ["/app/start.sh"]

