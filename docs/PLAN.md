# Project plan

## Current status

Repository bootstrap: durable instructions, project documentation, packaging,
the parameter/block validation CLI, a small test suite, and workbook
generator. The media pipeline and statistical ranking are not implemented yet.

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

Each milestone must include focused tests and update
`docs/EVALUATION.md`. Do not describe a planned capability as implemented.
