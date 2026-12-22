"""Job photos (2026-12-21): the CompanyCam copy on our own server, browsed by Workiz job.

Every CompanyCam picture was copied to owen-main on 2026-10-29
(/opt/santiagoproperties/companycam-backup). This module puts those pictures under the Workiz job
they belong to, and shows them on the "Job Photos" page. It works with CompanyCam disconnected:
nothing here calls CompanyCam, Zuper or Workiz.

* `match.py` - which project belongs to which job. Pure, tested.
* `build.py` - run by hand on the server (`ops/job-photos-build.sh`): reads the copy's CSVs and the
  Workiz exports, writes `index.sqlite` and one small thumbnail per picture into the GALLERY folder.
  It never changes the copy.
* `api.py`   - reads the index and serves the pictures. Read-only, Dispatch's audience.

A project no Workiz job claims is never guessed onto one: it is on the page's second tab.
The index and the pictures are real customers' homes: they stay on the server, outside the
repository and outside Postgres.
"""
