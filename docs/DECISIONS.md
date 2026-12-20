# Decisions

Record intentional deviations from `.github/copilot-instructions.md` here.
Later user instructions take precedence; document their effect before or with
the implementation change.

| Date | Decision | Rationale / impact |
|---|---|---|
| 2026-12-19 | Bootstrap in a dedicated `bibd-media` directory, preserving the existing workspace files outside the project. | Avoids accidentally including unrelated existing scripts in the new public repository. |
| 2026-12-19 | Use `argparse` plus PyYAML rather than a CLI framework. | The local command surface is small; standard-library argument parsing avoids an extra runtime framework while retaining YAML configuration. |
| 2026-12-19 | Construct projective planes only for q=2, 3, 4, and 5, with GF(4) represented by the polynomial x²+x+1. | Covers the required pilot and scale points with validated finite-field constructions; no general BIBD search is attempted. |
| 2026-12-19 | Use one SQLite catalog at `data/catalog.sqlite`; ignore media, database, and proxy files in Git. | Keeps structured metadata local and avoids publishing source media or generated data. |
| 2026-12-19 | Normalize generated video clips to a fixed frame rate, frame size, H.264 video, and AAC 48 kHz stereo; insert silent audio where a source video has none. | Ensures every video clip has matching streams for FFmpeg concat, including mixed sources with/without audio, while leaving originals untouched. |
| 2026-12-19 | Use exact Bradley-Terry MLE with ties represented as half a win per side; reject non-strongly-connected results and omit non-identifiable bootstrap resamples. | Avoids silently reporting finite rankings when the comparison graph is separated; users must collect a more connected review set. |
| 2026-12-19 | CI installs FFmpeg for synthetic fixture tests; local tests skip those fixtures if FFmpeg/ffprobe are unavailable. | Preserves deterministic local-only runtime while still exercising media operations in the test job. |
| 2026-12-20 | Replace the uniform 1500 MB free-RAM floor with 1500 MB for video and 640 MB for audio. | Use media-specific admission guards with OS reserve and workload headroom; exact source- and host-specific benchmark measurements are intentionally not published. |
