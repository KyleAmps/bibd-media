# Project plan

## Current status

Core implementation is in place: BIBD validation and PG(2,q) construction,
ordering/candidate generation, ordered-pair measurement, SQLite catalog,
resource guards, FFmpeg wrappers, lazy proxy rendering, blind comparison and
resume, Bradley-Terry bootstrap intervals, Elo, CLI, and synthetic media tests.
Remaining work is hardware validation and a real pilot on a machine with the
required FFmpeg build.

## Milestones

1. **Design core** — validated BIBD parameter checks, projective-plane support,
   JSON block import, ordering generators, ordered-pair coverage, and candidate
   metadata.
2. **Media catalog and clips** — read-only source registration, SQLite
   metadata, duration probing, and deterministic clip manifests.
3. **Safe proxy rendering** — streaming FFmpeg pipelines, resource guards,
   lazy rendering/cache eviction, and synthetic media fixtures.
4. **Blind comparison** — reproducible pair scheduling, A/B/tie input,
   resumable sessions, and a finite review-budget report.
5. **Ranking and evaluation** — Bradley-Terry MLE with uncertainty intervals,
   Elo as a secondary report, and bias/sensitivity evaluation.
6. **End-to-end pilot** — Fano-plane video/audio examples that fit the stated
   review budgets and documented Windows instructions.

Synthetic media fixtures cover the FFmpeg path when the tools are available. Real-world media and human judging require further validation.
