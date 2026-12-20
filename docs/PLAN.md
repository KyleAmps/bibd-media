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
GUI treatments have one fixed beat-grid duration; partial source tails are
excluded. Planning falls back to the largest supported smaller projective-
plane treatment count when needed, uses a complete-pair BIBD for all selected
treatments, and rejects fewer than three full windows. The design preview
reports the requested and actual support designs, while candidate rows use
numbered source occurrences and minute/second offsets.
The GUI uses the selected projective-plane size only to choose the starting
treatment count; its actual support design pairs treatments with k=2. Every
iterative candidate joins two whole parent sequences, doubling sequence
length. The GUI has one row per candidate and keeps only candidates explicitly
marked good; the CLI comparison workflow remains independent. With fewer than
10 source files, both orders of each treatment pair are included at every
level; otherwise the GUI keeps fixed order.

## Milestones

1. **Design core** — validated BIBD parameter checks, projective-plane support,
   JSON block import, ordering generators, ordered-pair coverage, and candidate
   metadata.
2. **Media catalog and clips** — read-only source registration, SQLite
   metadata, duration probing, and deterministic clip manifests.
3. **Safe proxy rendering** — streaming FFmpeg pipelines, resource guards,
   lazy rendering/cache eviction, and synthetic media fixtures.
4. **Planning-first UI** — detect/confirm BPM, bound beat subdivisions,
   calculate virtual segments, and show BIBD/candidate previews
   before rendering media.
5. **On-demand GUI review** — encode only the selected candidate, play it in
   the embedded player, and persist only explicit good judgments. Unmarked
   candidates are excluded. The separate CLI retains A/B review and ranking.
6. **Iterative sequence growth** — build each next pairwise BIBD from distinct
   ordered sequences marked good, joining two full parent sequences per
   candidate while retaining the original BPM/subdivision. When both orders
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
