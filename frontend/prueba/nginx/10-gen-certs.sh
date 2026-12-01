#!/bin/sh
set -e

CRT="/etc/nginx/certs/localhost.crt"
KEY="/etc/nginx/certs/localhost.key"

if [ -f "$CRT" ] && [ -f "$KEY" ]; then
  exit 0
fi

echo "[nginx] Generando certificado TLS self-signed (solo dev)"

openssl req -x509 -nodes -newkey rsa:2048 -days 3650 \
  -keyout "$KEY" -out "$CRT" \
  -subj "/C=ES/ST=Dev/L=Dev/O=KingStar/OU=Dev/CN=localhost" \
  -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
