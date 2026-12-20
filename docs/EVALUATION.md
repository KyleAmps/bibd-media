# Evaluation

## Current validation status

On the beat-grid feature branch, the latest full Python test run reported
**78 passed, 3 skipped**. The skips are FFmpeg-dependent tests; FFmpeg and
ffprobe are not available on PATH in this environment. New focused tests cover
bounded beat-grid settings and deterministic virtual selection, BPM estimation
and fallback/window selection, the bounded two-worker probe pool, video preset
and seek argument placement, persisted virtual BIBD plans/comparison outcomes,
selected-pair lazy rendering and numeric cache-aware progress (with FFmpeg
mocked), automatic rendering on pending-row selection, embedded A/B playback
control flow, actionable VLC setup errors, progress display, and comparison
pagination. GUI unit tests verify all 63 pilot rows populate the table and
design-preview sections are styled separately. A Tk widget-construction
smoke test confirmed both tabs render and the Review tab remains locked until
a design is ready.

The prior base-branch run of the 55-test Python 3.12 suite reported
**52 passed, 3 skipped** because FFmpeg and ffprobe were unavailable. An
earlier full run with temporary FFmpeg 9.1 reported **49 passed** before the
GUI and its additional tests were added. The suite covers BIBD
parameter/block checks, projective planes PG(2,2) through PG(2,5), all ordering
modes, candidate budget checks, catalog persistence, resumable pair
scheduling, tie handling, Bradley-Terry, Elo, resource guards, and an
end-to-end design/rank CLI flow.

The current branch's successful tests validate the planning and persistence
logic, not a real FFmpeg encode. GUI rendering and embedded playback against
the project's actual media still require FFmpeg/ffprobe and VLC Media Player,
plus a desktop smoke test. The Python `python-vlc` binding is declared in the
project dependencies and installed in the project venv; importing it here
confirmed that the native `libvlc.dll` runtime is not installed. The
earlier real-WAV results below belong to the original eager-cut pilot, not
this new beat-grid workflow.

The supplied screenshot's pager already reported 63 proposed comparisons.
The apparent single-row design was a viewport/layout problem: the plan summary
and controls consumed almost all vertical space, leaving only one Treeview row
visible and no scrollbars. The new GUI separates planning and reviewing into
tabs, makes the design details scrollable and resizable, and gives the review
table and embedded media player separate resizable panes with table scrollbars.

## Performance investigation

The comparison scheduler was a real planning-time bottleneck at larger
position groups. It repeatedly scanned every possible candidate pair for every
review: \(O(RN^2)\) work and \(O(N^2)\) pair-table memory. In a same-machine
single-run benchmark at the normal \(R=3N\) setting:

| Candidates \(N\) | Reviews \(R\) | Previous scheduler | Round-robin scheduler |
|---:|---:|---:|---:|
| 21 | 63 | 0.004 s | 0.0003 s |
| 186 | 558 | 2.520 s | 0.0018 s |
| 372 | 1,116 | 22.333 s | 0.0022 s |

The scheduler now generates seeded round-robin matchups in \(O(R+N)\) time
and \(O(R+N)\) memory, without constructing the complete pair universe. Each
pair is used once per round-robin cycle and candidate review loads stay even
within a round. A/B labels remain randomized. Times are indicative microbench
results, not a guarantee of total GUI response time.

A separate temporary-catalog run generated the complete PG(2,5) dihedral
plan (31 virtual treatments, 372 candidates, 1,116 comparison rows) in
0.092 seconds. It used synthetic metadata only and did not render media or
populate a Tk table.

Two other targeted changes reduce perceived or actual wait:

- FFmpeg clip seeking is now an input option before `-i`. FFmpeg's default
  accurate-seek behavior still decodes/discards to the requested point while
  allowing seekable containers to jump near it; actual speed and frame
  accuracy still need validation with representative media on supported
  systems.
- BPM analysis now uses 8, 12, or 15 seconds at 8 kHz per attempted file
  (12 seconds by default), rather than 30 seconds at 16 kHz. At the default
  this bounds source duration by 2.5x and PCM output by 5x; detection of slow
  or variable tempos may be less confident, so manual BPM, displayed
  alternatives, and confirmation remain available.
- Directory ingest probes with a bounded two-worker pool and performs
  serialized catalog writes in the main thread; response ordering is restored
  to the deterministic file order.
- Video clip encoding uses x264 `ultrafast`; this trades output size for
  shorter encode time.

The GUI now reports individual selected-segment cache/encode steps and
sequence assembly with elapsed time, and displays at most 100 comparisons on
each table page. Selecting a pending comparison now starts its render
automatically, while the explicit render button remains available. During
encoding, FFmpeg's `-progress` output drives a numeric progress bar: the
displayed percentage is based on output-media duration completed versus the
estimated uncached segment and candidate-proxy duration. It is not a
wall-clock ETA because encode speed varies by source and codec complexity.
Cache hits and segment/proxy stages are separately reported. This makes slow
work visible and bounds widget population but does not parallelize rendering.
The new FFmpeg progress parser is exercised with a mocked subprocess; real
progress updates and playback still require a desktop smoke test with FFmpeg
and ffprobe installed.

Fundamental remaining costs and options:

| Stage | Why it can take time | Possible change | Cost / trade-off |
|---|---|---|---|
| Folder ingest | Each discovered file still needs an ffprobe process and metadata read; large folders scale with file count and storage latency. | Let users restrict scanning to a file list or cache validated metadata. | A narrower input may miss relevant media; metadata caching needs robust source-change invalidation. |
| BPM estimate | Compressed audio must be decoded; up to three sources may be tried when confidence is weak. | Use the 8-second window or provide BPM manually. | Faster, but short/quiet intros and slow or changing tempos become harder to detect. Manual BPM avoids estimator ambiguity. |
| First selected comparison | Previously unseen virtual segments must be decoded and encoded; both ordered candidate proxies must then be assembled. One render worker is intentionally used. | Use smaller dimensions or a single-pass source-to-sequence renderer. | Smaller proxies reduce fidelity. A single-pass renderer reduces intermediate files but may decode overlapping source segments repeatedly and complicates accurate cuts. |
| Candidate proxy assembly | The current renderer re-encodes already-normalized segment files. | Try concat stream-copy for normalized segments. | Could remove a full encode pass, but requires identical streams/time bases and validation for timestamps, AAC priming, and concat-boundary playback. |
| GUI table population | Large designs still require the app to create the full comparison metadata and labels before paging. | Generate labels only for the visible page. | Further reduces startup time and transient memory but requires retaining the candidate/source lookup state and building rows lazily. |
| Concurrent rendering | Video encoding is CPU-bound under current defaults; no GPU acceleration is assumed. | Keep one worker/two threads, lower frame size/rate, or use a faster x264 preset. | Smaller/faster proxies reduce fidelity; adding workers risks RAM contention and violates the current concurrency guardrail. |

Do not treat the scheduler benchmark as an end-to-end rendering benchmark.
FFmpeg is unavailable on PATH in this validation environment, so first-pair
render time and seek performance remain unmeasured.

The FFmpeg fixture tests generate synthetic audio and mixed-stream video,
probe metadata, decode bounded frames/PCM, cut normalized clips (including
silence for a video with no audio), concatenate proxies, and discard generated
proxies. Repository validation uses synthetic fixtures; user-provided media
and source-specific measurements are not included in the public project.

### RAM estimate and guard rationale

Audio operations use a 640 MB free-RAM guard and video operations use a
1500 MB guard. These are admission thresholds, not guarantees of peak usage;
actual memory depends on source format, resolution, and active FFmpeg work.
One render worker, at most two FFmpeg threads, bounded streaming, and lazy
rendering keep peak use independent of the total candidate count. Both media
types retain the 10 GB free-disk guard.

Candidate count does not multiply peak RAM: clips and candidates are streamed
and rendered sequentially, with one active FFmpeg process. Candidate count
does increase cumulative CPU/render time and proxy storage, which are bounded
separately by `b * |G| <= R/3` and the 10%-of-free-disk proxy estimate. The
user's normal shell still needs FFmpeg and ffprobe on PATH; the verified
portable build used for this test was temporary and has been removed.

The following are historical `tracemalloc` measurements of the previous
all-pairs scheduler, retained as a baseline for the replacement above:

| Operating point | Candidates \(N\) | Possible pairs | Review budget \(R\) | Peak traced Python allocations | Schedule time |
|---|---:|---:|---:|---:|---:|
| Fano audio pilot | 21 | 210 | 63 | 0.03 MB | 0.01 s |
| PG(2,5) audio scale | 186 | 17,205 | 558 | 1.93 MB | 2.92 s |

These historical timings include `tracemalloc` overhead. The current scheduler
does not materialize the complete pair universe; its separate benchmark is
reported in the performance investigation above.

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
