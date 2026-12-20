# Evaluation

## Current validation status

On the beat-grid feature branch, the latest full Python test run reported
**62 passed, 3 skipped**. The skips are FFmpeg-dependent tests; FFmpeg and
ffprobe are not available on PATH in this environment. New focused tests cover
bounded beat-grid settings and deterministic virtual selection, BPM estimation
and fallback, persisted virtual BIBD plans/comparison outcomes, selected-pair
lazy rendering (with FFmpeg mocked), and comparison labels.

The prior base-branch run of the 55-test Python 3.12 suite reported
**52 passed, 3 skipped** because FFmpeg and ffprobe were unavailable. An
earlier full run with temporary FFmpeg 9.1 reported **49 passed** before the
GUI and its additional tests were added. The suite covers BIBD
parameter/block checks, projective planes PG(2,2) through PG(2,5), all ordering
modes, candidate budget checks, catalog persistence, resumable pair
scheduling, tie handling, Bradley-Terry, Elo, resource guards, and an
end-to-end design/rank CLI flow.

The current branch's successful tests validate the planning and persistence
logic, not a real FFmpeg encode. GUI rendering and playback against the
project's actual media still require FFmpeg/ffprobe on PATH and a desktop
smoke test. The earlier real-WAV results below belong to the original
eager-cut pilot, not this new beat-grid workflow.

The FFmpeg fixture tests generate synthetic audio and mixed-stream video,
probe metadata, decode bounded frames/PCM, cut normalized clips (including
silence for a video with no audio), concatenate proxies, and discard generated
proxies. Earlier validation used local user-provided media; source-specific measurements have been removed.

### RAM estimate and guard rationale

Peak memory depends on source format, resolution, and active media operation; source-specific measurements are omitted.

Use media-specific free-RAM admission guards, bounded streaming, and one render worker with at most two FFmpeg threads.

Candidate count does not multiply peak RAM: clips and candidates are streamed
and rendered sequentially, with one active FFmpeg process. Candidate count
does increase cumulative CPU/render time and proxy storage, which are bounded
separately by `b * |G| <= R/3` and the 10%-of-free-disk proxy estimate. The
user's normal shell still needs FFmpeg and ffprobe on PATH; the verified
portable build used for this test was temporary and has been removed.

The comparison scheduler is a separate scaling cost. It materializes all
\(N(N-1)/2\) possible candidate pairs and scans them repeatedly while
scheduling, giving \(O(N^2)\) pair-table memory and approximately \(O(RN^2)\)
work. `tracemalloc` measurements were:

| Operating point | Candidates \(N\) | Possible pairs | Review budget \(R\) | Peak traced Python allocations | Schedule time |
|---|---:|---:|---:|---:|---:|
| Fano audio pilot | 21 | 210 | 63 | 0.03 MB | 0.01 s |
| PG(2,5) audio scale | 186 | 17,205 | 558 | 1.93 MB | 2.92 s |

The timing includes `tracemalloc` overhead. The validated scale point is
small; imported designs substantially beyond it need a scheduler benchmark or
an algorithm that avoids materializing every pair.

## Metrics required for end-to-end evaluation

- Design validity: block size, treatment replication, and unordered-pair
  concurrence counts.
- Candidate resolution: `b * |G|`, compared with `R / 3`.
- Directed order: ordered-pair exposure counts and coverage, reported
  independently of BIBD validity.
- Resources: peak RSS, free RAM/disk before rendering, render time, and proxy
  bytes per candidate.
- Judging: comparisons per candidate, completion rate, tie rate, and
  uncertainty in Bradley-Terry scores.
- Ranking: Bradley-Terry primary estimates with bootstrap confidence
  intervals; Elo reported only as a secondary comparison.
- Proxy storage estimate: estimated bytes per candidate and total estimate
  must remain within 10% of free disk.

## References

Reference categories are recorded in the durable brief. URLs are intentionally
omitted until verified.
