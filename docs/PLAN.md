# Project plan

## Current status

Core implementation is in place: BIBD validation and PG(2,q) construction,
ordering/candidate generation, ordered-pair measurement, SQLite catalog,
resource guards, FFmpeg wrappers, lazy proxy rendering, blind comparison and
resume, Bradley-Terry bootstrap intervals, Elo, CLI, and synthetic media tests.
The GUI supports planning-first beat-grid reviews, selected-only rendering,
positive-only good-sequence judgments, and iterative sequence growth.
The separate CLI retains A/B comparison and ranking workflows. Synthetic tests
cover planning and lazy rendering; real-media GUI playback remains unverified.
The GUI detects one project media type, then lets the user select any number
of independently sized windows on audio waveforms or video thumbnail timelines.
Whole-beat snapping and free resizing are available. At least three selected
windows define v; Review shows supported k values up to 5 and builds a
validated BIBD for the chosen value.
Candidate rows use source numbers and minute/second boundaries, and unselected
sources are omitted from the displayed inventory. Every iterative candidate
joins k whole parent sequences, with k selected again for each level.
The GUI has one row per candidate and keeps only candidates explicitly
marked good; the CLI comparison workflow remains independent. With fewer than
10 source files, all permutations are included for k <= 4 and cyclic shifts
for k=5; otherwise the GUI keeps fixed order.

## Milestones

1. **Design core** — validated BIBD parameter checks, projective-plane support,
   JSON block import, ordering generators, ordered-pair coverage, and candidate
   metadata.
2. **Media catalog and clips** — read-only source registration, SQLite
   metadata, duration probing, and deterministic clip manifests.
3. **Safe proxy rendering** — streaming FFmpeg pipelines, resource guards,
   lazy rendering/cache eviction, and synthetic media fixtures.
4. **Planning and editing UI** — detect/confirm BPM, visually select
   multiple variable-length source windows, and show derived BIBD parameters
   before rendering media.
5. **On-demand GUI review** — encode only the selected candidate, play it in
   the embedded player, and persist only explicit good judgments. Unmarked
   candidates are excluded. The separate CLI retains A/B review and ranking.
6. **Iterative sequence growth** — build each next supported BIBD from distinct
   ordered sequences marked good, joining the selected k full parent sequences
   per candidate while retaining the original project BPM. When both orders
   are enabled and two parents remain, review both orders in a terminal
   two-parent stage, which is not a BIBD. Otherwise join them in fixed order.
7. **Finish review** — show good sequences as an in-memory collection or exit
   without a collection. Neither action creates a combined media file or
   destination; good-sequence judgments remain in the catalog.
   The terminal winner and each selected collection sequence can be reviewed
   with embedded playback using lazily rendered low-resolution proxies.
8. **Later analysis** — use persisted outcomes for Bradley-Terry/Elo only
   when a later explicit workflow is requested.

Repository validation uses synthetic media fixtures. User-provided source
files and source-specific benchmark details are kept outside the public
repository. Audio uses a 640 MB free-RAM guard; video retains the 1500 MB
guard. Human judging and real video inputs remain unvalidated.
