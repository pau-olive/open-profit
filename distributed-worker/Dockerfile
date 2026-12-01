FROM python:3.10-bookworm

# Dependencias para Playwright/Chrome + xvfb-run
RUN apt-get update && apt-get install -y \
    xvfb \
    libnss3 \
    libatk-bridge2.0-0 \
    libgtk-3-0 \
    libxss1 \
    libasound2 \
    libxcomposite1 \
    libxdamage1 \
    libxrandr2 \
    libgbm1 \
    libx11-xcb1 \
    libxext6 \
    libxfixes3 \
    libdrm2 \
    libxshmfence1 \
    libglu1-mesa \
    git \
    wget \
    gnupg \
    unzip \
    build-essential \
    mecab \
    libmecab-dev \
    libboost-all-dev \
    libeigen3-dev \
    curl \
    ca-certificates \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Instala deps Python del backend
RUN mkdir -p /app/backend
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --upgrade pip \
    && pip install --no-cache-dir -r /app/backend/requirements.txt

# Copia código del backend (incluye app/ y 'prueba modelo/')
COPY backend /app/backend

# Copia validator para discover_provider (Chrome CDP)
COPY validator /app/validator

# Playwright browsers
RUN playwright install --with-deps

# Chrome estable (lo usan algunos flujos con undetected_chromedriver)
RUN wget -q -O - https://dl.google.com/linux/linux_signing_key.pub | apt-key add - && \
    sh -c 'echo "deb [arch=amd64] http://dl.google.com/linux/chrome/deb/ stable main" > /etc/apt/sources.list.d/google-chrome.list' && \
    apt-get update && \
    apt-get install -y google-chrome-stable && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Entrypoint worker
COPY distributed-worker/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENV PYTHONPATH=/app/backend
WORKDIR /app/backend

ENTRYPOINT ["/entrypoint.sh"]
