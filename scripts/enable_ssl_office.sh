#!/usr/bin/env bash
# Issue Let's Encrypt SSL certificate for office.njtechstudio.in and switch Nginx to HTTPS.
# Requires DNS A record: office.njtechstudio.in -> this server's public IP.
set -euo pipefail

DOMAIN="${DOMAIN:-office.njtechstudio.in}"
CONF_PATH="/etc/nginx/conf.d/${DOMAIN}.conf"
WEBROOT="/var/www/certbot"

sudo mkdir -p "$WEBROOT"

if [ ! -f "/etc/letsencrypt/live/${DOMAIN}/fullchain.pem" ]; then
  echo "▶ Requesting Let's Encrypt SSL certificate for ${DOMAIN}…"
  sudo certbot certonly --webroot -w "$WEBROOT" -d "$DOMAIN" --non-interactive --agree-tos \
    --register-unsafely-without-email || sudo certbot certonly --webroot -w "$WEBROOT" -d "$DOMAIN"
fi

echo "▶ Writing HTTPS Nginx config to ${CONF_PATH}…"
sudo tee "$CONF_PATH" >/dev/null <<EOF
server {
    listen 80;
    server_name ${DOMAIN};

    location /.well-known/acme-challenge/ {
        root ${WEBROOT};
    }

    location / {
        return 301 https://\$host\$request_uri;
    }
}

server {
    listen 443 ssl;
    http2 on;
    server_name ${DOMAIN};

    ssl_certificate     /etc/letsencrypt/live/${DOMAIN}/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/${DOMAIN}/privkey.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;
    ssl_session_cache   shared:SSL:10m;
    add_header Strict-Transport-Security "max-age=31536000" always;

    client_max_body_size 30m;

    location / {
        proxy_pass http://127.0.0.1:8081;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
EOF

sudo nginx -t
sudo systemctl reload nginx
echo "✓ HTTPS enabled for https://${DOMAIN}"
