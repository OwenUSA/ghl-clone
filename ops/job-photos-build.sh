#!/bin/sh
# Build (or refresh) the Job Photos gallery: index + thumbnails. Run on owen-main after a deploy,
# after the CompanyCam copy is topped up, or after a new Workiz export is put in kpi/input.
# READS the copy and the exports; writes only the gallery folder. Makes only missing thumbnails.
#   ops/job-photos-build.sh            index and thumbnails
#   ops/job-photos-build.sh --index    index only (seconds)
set -eu
BASE=/opt/santiagoproperties
OUT=$BASE/companycam-backup/gallery
THUMBS=--thumbs
[ "${1:-}" = "--index" ] && THUMBS=
mkdir -p "$OUT"
docker run --rm --name job_photos_build --network none --cpus 2 --memory 1g --user 0 \
  -w /app/backend \
  -v "$BASE/companycam-backup/backup:/copy:ro" \
  -v "$BASE/ghl-clone-kpi/input:/workiz:ro" \
  -v "$OUT:/gallery" \
  ghl_clone/api:latest \
  python -m app.job_photos.build --copy /copy --workiz /workiz --out /gallery $THUMBS
