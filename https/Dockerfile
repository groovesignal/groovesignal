# HTTPS in front of the receiver with a free name from DuckDNS: Traefik with the two files next to this one (docs/https.md).
FROM traefik:v3
LABEL org.opencontainers.image.licenses=GPL-3.0-only
COPY traefik.yml route.yml /etc/traefik/
RUN chmod 644 /etc/traefik/*.yml && install -d -m 700 -o 65534 -g 65534 /data
USER 65534:65534
VOLUME /data
EXPOSE 8443
