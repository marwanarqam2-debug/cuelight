# Cuelight is a stdlib-only CLI over one SQLite file, so the image
# is just Python plus the package. The database lives on a volume:
#
#   docker build -t cuelight .
#   docker run --rm -v cuelight-data:/data cuelight --actor "Sam Stage" init
#   docker run --rm -v cuelight-data:/data cuelight doctor
#
# CUELIGHT_DB points at the volume, so no --db flag is needed.
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --create-home cuelight \
    && mkdir -p /data \
    && chown cuelight:cuelight /data

USER cuelight
ENV CUELIGHT_DB=/data/cuelight.db
VOLUME ["/data"]
ENTRYPOINT ["cuelight"]
CMD ["--help"]
