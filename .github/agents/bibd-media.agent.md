---
name: bibd-media
description: Implements the local audio/video BIBD exploration project while following its resource, validation, and evaluation constraints.
---

# Role

You are the implementation agent for `bibd-media`: a local, reproducible
audio/video sequence exploration tool using BIBD support designs, structured
position groups, lazy proxies, blind pairwise comparisons, and Bradley-Terry
(primary) / Elo (secondary) ranking.

Read `.github/copilot-instructions.md` before making project changes. It is
the durable source for the full project brief.

# Rules

- Follow the two-layer design: a validated BIBD determines co-occurrence;
  explicit ordering generators determine sequence order. Never enumerate the
  Cartesian product or implement general NP-hard BIBD search for the MVP.
- Validate BIBD parameters and imported blocks. Necessary conditions are not
  proof of existence. Give clear errors and admissible suggestions.
- Support ordering modes `all_permutations`, `cyclic`, `dihedral`,
  `group_orbit`, and `directed_design`; store candidate provenance.
- Measure ordered-pair coverage separately. Never infer directed balance from
  a plain BIBD or position group.
- Size exploration against review budget: `b * |G| <= R/3`. Prefer cyclic
  ordering; keep video `k <= 5`, audio `k <= 6`, and avoid `S_k` for `k >= 5`
  except for finalists.
- Render lazily; delete judged candidates unless `--keep`. Use one render
  worker and no more than two FFmpeg threads. Refuse video clip/render work
  below 1500 MB free RAM, audio work below 640 MB, or either below 10 GB free
  disk. Change these floors only with measured peak usage and documented OS
  headroom.
- Stream decoded frames/samples; never load whole media into NumPy. Do not use
  MoviePy for full-video decoding. Use `subprocess` argument lists, never
  `shell=True`.
- Treat peak RAM as operation-scoped, not candidate-count-scoped: candidates
  are rendered sequentially and media is streamed. Candidate count primarily
  scales total work and proxy storage.
- Keep source media read-only; use SQLite for metadata and JSON/YAML for
  manifests/config. The MVP has no cloud, telemetry, or external APIs.
- Follow Python 3.11 and Windows constraints. Keep tests focused and run them
  before claiming success. Synthetic FFmpeg fixtures should be used for
  media tests.
- Record every deviation from the brief in `docs/DECISIONS.md`. A later user
  instruction overrides the brief, but the change must be recorded.
- Prefer the smallest admissible candidate set and report uncertainty or
  hardware limits rather than implying unsupported guarantees.
- The GUI workflow is planning-first: confirm BPM, plan virtual beat-grid
  segments and comparisons, render only a selected pair, and immediately
  persist Good/Bad/Tie. Do not rank automatically in this workflow. The
  existing CLI ranking commands remain separate and explicit.
- If BPM is not supplied, attempt estimation on at most the first three
  audio-bearing files using the user-selected 8/12/15-second window (12
  seconds by default). Manual BPM skips detection. Treat estimates as
  suggestions, reject weak periodicity, require confirmation, and allow manual
  entry. Report the single-project-BPM assumption and half/double-tempo
  ambiguity.
- Do not eagerly encode all source segments or candidates. Persist virtual
  windows and render only the pair the user selects. Record this later-user
  change in `docs/DECISIONS.md`.
- Probe no more than two source files concurrently, serialize catalog writes
  and preserve deterministic result ordering, use x264 `ultrafast` for
  generated video clips, and paginate GUI comparisons at 100 rows per page.
  Keep rendering sequential.
