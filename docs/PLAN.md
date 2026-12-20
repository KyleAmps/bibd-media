# Project plan

## Current status

Core implementation is in place: BIBD validation and PG(2,q) construction,
ordering/candidate generation, ordered-pair measurement, SQLite catalog,
resource guards, FFmpeg wrappers, lazy proxy rendering, blind comparison and
resume, Bradley-Terry bootstrap intervals, Elo, CLI, and synthetic media tests.
The GUI is being changed to a planning-first workflow: confirm a project BPM,
calculate virtual beat-grid segments, preview the BIBD/comparison schedule,
and render only a user-selected comparison. Comparison outcomes are persisted
but are not ranked by this workflow. The full suite reports 69 passed and 3
FFmpeg-dependent skips. A metadata-only PG(2,5) dihedral plan completes in
0.092 seconds; real FFmpeg rendering and GUI playback remain unverified here.

## Milestones

1. **Design core** — validated BIBD parameter checks, projective-plane support,
   JSON block import, ordering generators, ordered-pair coverage, and candidate
   metadata.
2. **Media catalog and clips** — read-only source registration, SQLite
   metadata, duration probing, and deterministic clip manifests.
3. **Safe proxy rendering** — streaming FFmpeg pipelines, resource guards,
   lazy rendering/cache eviction, and synthetic media fixtures.
4. **Planning-first UI** — detect/confirm BPM, bound beat subdivisions,
   calculate virtual segments, and show BIBD/candidate/comparison previews
   before rendering media.
5. **On-demand review** — encode only selected comparisons, play anonymous A/B
   media, and persist Good/Bad/Tie outcomes. No automatic ranking.
6. **Later analysis** — use persisted outcomes for Bradley-Terry/Elo only
   when a later explicit workflow is requested.

Repository validation uses synthetic media fixtures. User-provided source
files and source-specific benchmark details are kept outside the public
repository. Audio uses a 640 MB free-RAM guard; video retains the 1500 MB
guard. Human judging and real video inputs remain unvalidated.
