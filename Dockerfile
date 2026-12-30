FROM python:3.13-slim
LABEL org.opencontainers.image.licenses=GPL-3.0-only
# The code, and the microphone's firmware if there is one (scripts/sign_firmware.py), in one layer, readable for every user whatever the permissions in the checkout are, and the folder for the history.
ARG REVISION=
RUN --mount=type=bind,target=/src mkdir /app && cp -r /src/backend /src/LICENSE /app \
    && if [ -d /src/firmware/release ]; then mkdir /app/firmware && cp -r /src/firmware/release /app/firmware; fi && chmod -R u=rwX,go=rX /app \
    && if [ -n "$REVISION" ]; then echo "$REVISION" > /app/REVISION; fi && install -d -m 700 -o 65534 -g 65534 /data /run/groovesignal
# One memory pool, trimmed early: saves about 8 MB.
ENV MALLOC_ARENA_MAX=1 MALLOC_TRIM_THRESHOLD_=131072
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 GROOVESIGNAL_BIND=0.0.0.0 GROOVESIGNAL_PORT=8765 GROOVESIGNAL_WEB=0.0.0.0:8080 \
    GROOVESIGNAL_HISTORY=/data/history.db GROOVESIGNAL_CONTROL_SOCKET=/run/groovesignal/control.sock
USER 65534:65534
VOLUME /data
EXPOSE 8765 8080
# bash and not python: it runs all day, and this takes a few milliseconds.
HEALTHCHECK --interval=10s --timeout=3s CMD ["bash", "-c", "</dev/tcp/127.0.0.1/8765"]
CMD ["python", "-m", "backend.receiver"]
