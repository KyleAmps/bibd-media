# bibd-media

A local, reproducible tool for exploring combinations and orderings of audio
and video clips with balanced incomplete block designs (BIBDs), lazy FFmpeg
proxies, individual good-sequence reviews, and Bradley-Terry/Elo ratings
through the separate CLI comparison workflow.

## Status

The project has a CLI for the full media pipeline and a user-directed
beat-grid planning GUI. The GUI plans virtual beat-aligned segments and the
BIBD before encoding media, then renders only the selected sequence candidate.
It stores positive "good" decisions in SQLite; unmarked candidates are
excluded, and the GUI does not calculate rankings automatically. The CLI
continues to support blind A/B comparisons and Bradley-Terry/Elo rankings.
Focused tests cover planning, persistence, BPM fallback, and lazy rendering;
real FFmpeg rendering and GUI playback still require validation on a machine
with FFmpeg/ffprobe and VLC Media Player installed. Install FFmpeg for media
operations and VLC for embedded A/V playback.

## Factor the factorial

Enumerating every content combination and every order costs
\(\binom{v}{k}\,k!\). Instead:

1. A \((v,k,\lambda)\)-BIBD selects \(b\) blocks. Each block contains \(k\)
   treatments, each treatment occurs \(r\) times, and every unordered pair
   occurs together exactly \(\lambda\) times.
2. A position group \(G \le S_k\) generates the allowed orders for each block.

Resolution is \(b|G|\), not \(\binom{v}{k}k!\). Necessary BIBD conditions are
\(vr=bk\), \(\lambda(v-1)=r(k-1)\), Fisher's inequality \(b\ge v\), and
\(k<v\). They are not sufficient: arbitrary instances are not searched.
Generate PG(2,q) for q ∈ {2,3,4,5}, or import and validate a JSON block list.
Incidence matrices are represented as blocks-by-treatments (rows \(b\),
columns \(v\)).

Ordering modes are `fixed`, `all_permutations`, `cyclic`, `dihedral`,
`group_orbit`, and `directed_design`. `fixed` emits only the identity order;
`all_permutations` is limited to k≤4 unless explicitly enabled for finalists.
`group_orbit` takes explicit subgroup permutations and orbit representatives;
`directed_design` takes explicit slot orders. Candidate metadata retains
block, ordered clip IDs, mode, group element, orbit ID, and representative
status.

A plain BIBD plus a position group does **not** guarantee that each treatment
precedes another equally often in both directions. The CLI reports directed
pair coverage and reverse balance as a separate measured metric; it never
assumes them.

## Resource and review-budget constraints

The review budget \(R\) is the exploration limit:

\[
b|G| \le R/3
\]

The CLI refuses candidate resolutions that exceed this ratio. It also
estimates worst-case proxy storage from the candidate duration (about 0.5 MB
per 15 seconds of video or 0.1 MB per 15 seconds of audio) and requires
that estimate to fit within 10% of free disk. Proxy rendering is lazy; a proxy
is discarded after interactive judging unless `--keep` is used.

Peak RAM is determined mainly by the active clip/proxy operation, not by the
number of candidates: one FFmpeg worker processes streams sequentially. More
candidates increase total render time and proxy storage; the review-budget and
disk guards bound those costs. Clipping and proxy rendering use one worker and
at most two FFmpeg threads.
They refuse video work below 1500 MB free RAM and audio work below 640 MB;
both require at least 10 GB free disk. These are free-memory floors, not the
amount the operation is expected to consume. Frame/sample decoding uses
bounded stdout chunks; whole media is never loaded into NumPy. Raw source
files are registered read-only and are never modified. The application uses
no cloud services, telemetry, or external APIs.

The review scheduler uses seeded round-robin rounds and stores only the
requested schedule, not all \(N(N-1)/2\) possible candidate pairs. It runs in
\(O(R+N)\) time and memory for \(N=b|G|\) candidates and review budget \(R\).
The planning report records measured directed-order coverage separately from
the randomized comparison schedule.

Video clips are normalized to the configured frame size and frame rate with
H.264 and AAC stereo; silent audio is added to silent video sources so the
concat demuxer receives consistent streams. Audio clips are mono 16 kHz AAC.
This keeps concatenation reproducible across mixed source formats.

Designed for local Windows/Python 3.11 use, including resource-constrained
machines. Available memory and disk are checked before rendering. Proxies are
low-resolution; media files and generated SQLite databases are excluded from
version control.

## Install

Install a full FFmpeg build with `ffmpeg` and `ffprobe` on PATH (including
libx264 and AAC), plus VLC Media Player for embedded A/V playback. On Windows,
install them from PowerShell with:

```powershell
winget install --id Gyan.FFmpeg.Shared --exact
winget install --id VideoLAN.VLC --exact
```

After installation, restart VS Code and check `ffmpeg -version` and
`ffprobe -version` in a new PowerShell window. Then:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
```

The FFmpeg fixture tests create their own short synthetic media and skip only
when FFmpeg/ffprobe is missing. The Linux CI job installs FFmpeg to run them.

## Desktop GUI

After installation, launch the offline Tkinter interface from PowerShell:

```powershell
.\.venv\Scripts\bibd-media-gui.exe
```

The Desktop shortcut **B.I.M.B.O.** runs
[`scripts/start_bibd_media.ps1`](./scripts/start_bibd_media.ps1), which changes
to the project folder, checks that the project venv/GUI launcher exists, warns
if FFmpeg tools are missing from PATH, and launches the GUI without a console.
The PowerShell window closes after the GUI window appears. Edit that script to
update the startup commands; the shortcut itself does not need to change. It
does not install or probe VLC at startup. The Python VLC binding and native
VLC runtime are loaded only when a sequence is played, keeping startup fast
and avoiding repeated installation checks. On Windows, FFmpeg and ffprobe
run without opening console windows.

The GUI has three tabs. On **1. Plan**, enter or browse to a directory of
project media and select **Scan folder / detect BPM**.
If the folder contains one REAPER `.rpp` project, the scan reads its tempo
markers instead. When it contains multiple tempos, choose a marker from
**REAPER tempo marker** or enter a BPM and confirm. A single tempo is selected
automatically. Multiple `.rpp` files in the folder must be resolved by keeping
only the desired project there.

Without a REAPER project, the program examines every registered media file
when there are at most 20, or the first 20 (in path order) when there are more.
Files without audio are reported but cannot be analyzed. Audio and video are
detected automatically; a project must contain only one of those types. For
an audio-based detection, the GUI opens the editor with the most common group
of reliable BPM estimates. It shows the estimate and an agreement confidence;
estimates can be edited.
Alternatively, enter BPM manually and select **Confirm BPM and edit
segments**; the application registers sources without detection. Either action
restarts editing and review. Existing decisions remain in the
local catalog but are not carried into the new design. If no reliable estimate
is found after a scan, enter BPM manually and confirm.

On **2. Edit**, each audio source has a low-resolution waveform, and each
video source has a thumbnail timeline. Click a timeline to add a segment and
drag its start or end marker to adjust it. Choose the initial length in whole
beats (four by default). Without REAPER timing, markers snap to whole beats
from source time zero; this does not identify the recording's actual beat
phase. With a matching REAPER item, the grid uses its timeline position,
source offset and play rate, choosing the earliest timeline occurrence of a
repeated source. The chosen tempo marker is treated as a beat-grid anchor;
the chosen BPM is applied uniformly and later tempo changes are **not**
followed. A manually entered BPM without a matching selected marker uses
project time zero as the anchor. The item alignment is extrapolated across the
source, including parts outside the item. Unmatched files use source time zero
and are identified in the editor. REAPER source sections, stretch markers and
unsupported play rates in the first item are reported rather than silently
misaligned. The preview uses the original source without REAPER effects or
item speed processing. Enable **Free resizing**
to place markers without snapping. Use **Add segment at next click** to add
overlapping segments, and select a segment before removing it. Segment lengths
may differ; the selected duration is shown in seconds, beats and bars (using
four beats per bar). Selecting a segment plays its audio from start to end;
after resizing, it plays again with the updated boundaries. Use **Play selected
segment** to replay it or **Stop preview** to stop. Playback also stops when
leaving Edit. Video segments play their audio when an audio track is present.
Very short rendered segments remain subject to audio sample and video frame
timing. Confirm at least three segments to proceed.

On **3. Review**, the selected segment count supplies \(v\). Enter a supported
block size \(k\) from 2 to 5 and press Enter or confirm the parameters to build
the candidate table. Invalid entries do not start a build. The interface shows
the supported values for the current number of treatments, and derives
\(b\), \(r\), and \(\lambda\). Before marking any sequences good, changing
\(k\) rebuilds the current level; after marking good sequences, it selects
\(k\) for the next level. Available sizes are:

| Treatments \(v\) | Supported \(k\) |
|---|---|
| 4 | 2, 3 |
| 5 | 2, 3, 4 |
| 6 or 7 | 2, 3, 4, 5 |
| 13 | 2, 4 |
| 21 | 2, 5 |
| Any other \(v \ge 3\) | 2 |

These are supported small constructions, not a claim that other BIBDs do not
exist. Change the number of segments to access a different supported \(k\).
With fewer than 10 registered source files, all permutations are included for
\(k \le 4\), and cyclic shifts for \(k=5\); otherwise fixed order is used.
The table has its own scrollbars; drag the divider between it and the player
to resize them. Playback and review buttons remain below both panels. A page
contains up to 100 candidate rows.

Each row is one sequence candidate. Selecting a row lazily renders and
automatically plays that sequence in the embedded VLC panel. Use **Play
current media**, **Pause / resume**, and **Stop** to control playback. Select
**Good** to retain the sequence for the next level. There is no negative
action: leaving a candidate unmarked excludes it from refinement. Positive
decisions are saved to the local SQLite catalog immediately, and previously
marked candidates remain marked when revisited. Selecting another row replaces
the current preview. Playback and Good controls are enabled when the selected
sequence is ready; Good is disabled again once that sequence is marked.
During rendering, the status line and progress bar show the current segment or
assembly stage, percentage, output-media seconds processed versus estimated
total work, and elapsed wall time. The percentage is based on encoded media
duration, not a wall-clock ETA; codec and source complexity mean equal
media-seconds can take different amounts of time. Cache hits are identified
separately, and the diagnostic distinguishes segment encoding from candidate
assembly.
The GUI never runs Bradley-Terry, Elo, or any other ranking.

After marking winners, the interface shows supported \(k\) values for the
number of distinct good sequences. Choose \(k\) again and press Enter or
**Build next level from good sequences**. Each new candidate joins \(k\)
complete parent sequences. Repeated wins for the same ordered sequence count
once, and durations can differ. When two parents remain, fixed-order mode
joins them directly; both-orders mode offers two more rows, one per order.
That final two-parent stage is not a BIBD. Directed-pair coverage is measured
and shown in the design preview; fixed order does not imply balanced coverage.

**Finish / exit options** can be used at any level. **Finish as collection**
shows the distinct good sequences in an in-memory preview. **Exit without
collection** closes the GUI without creating a collection or output files.
Good-sequence decisions already recorded remain in the local SQLite catalog.
The terminal winner has a **Play final sequence** button on the finished
review screen, and selecting a collection row starts embedded playback.
Scrollable sequence lists are provided in the final and collection previews.
These actions lazily render or reuse low-resolution preview proxies; they do
not create a combined final media file or output destination.

For each of the first 20 registered files, BPM detection analyzes a bounded
onset envelope and rejects estimates with weak periodicity. The largest group
of remaining estimates whose range is within 4% supplies its median as the
project BPM; ties are resolved by choosing the lower group. Agreement confidence
is the percentage of all attempted files, including unsuccessful ones, in that
group. It measures agreement, **not** the probability that the tempo is correct;
a single usable file cannot establish cross-file agreement. Analysis decodes at
most 12 seconds of 8 kHz mono PCM per attempted source.
Tempo estimates can be half/double; check the estimate and confirm an edited
value if needed. If none are usable, enter BPM manually. One project BPM is
assumed for all selected sources.
The CLI still supports projective-plane order \(q\) independently.
Each iterative level joins the chosen number of whole parent sequences. Review rows show one visible
sequence label; each row can be marked good or left unmarked and excluded.
Labels use source numbers and `MM:SS` start and end times, with fractional
seconds when needed, without filenames. Only sources with selected segments appear in the source
inventory and rows; an unselected source is not necessarily silent.
Source probing uses a bounded two-worker pool; media encoding remains
single-worker. Video clips use x264's `ultrafast` preset for shorter render
waits, which can increase output size. The source media remain read-only.
FFmpeg and ffprobe must be installed and available on PATH. The Python
`python-vlc` binding is installed with the project; VLC Media Player itself
must also be installed for embedded audio/video playback. The GUI is local and
does not upload media.

## Typical workflow

For a small GUI pilot, select the starting size of 7 treatments. The GUI makes
a complete-pair BIBD with block size 2 and 21 blocks. It produces 42 candidates
with fewer than 10 source files, or 21 candidates otherwise. It creates the
design and one review row per candidate from
virtual segments before rendering media. The separate CLI workflow continues
to schedule and record blind A/B comparisons for ranking.

```powershell
# Initialize the local SQLite catalog.
bibd-media init

# Register every source in a directory (recursively); probing does not alter it.
bibd-media ingest --media-type video .\data\raw\video
# Audio works the same way; FFprobe detects the container/codec.
bibd-media ingest --media-type audio .\data\raw\audio

# Cut full 15-second clips from every registered source (short tails are ignored).
bibd-media cut --media-type audio --clip-duration 15

# Build the seven-treatment audio pilot. If there are extra clips, the CLI
# deterministically selects one per source first; pass --clip-ids-json to choose.
bibd-media --config configs\example.yaml design --media-type audio --plane-order 2

# Report directed coverage, then create and work through a blind review session.
bibd-media coverage <design-id>
bibd-media compare <design-id>

# If interrupted, pass the printed session ID to resume pending comparisons.
bibd-media compare --session-id <session-id> <design-id>

# Rank reviewed candidates; Bradley-Terry is primary, Elo is secondary.
bibd-media rank <design-id> --bootstrap-samples 200
```

The YAML config is optional. `--config` must precede the subcommand. `ingest`
accepts individual files or directories (searched recursively); audio formats
are identified by FFprobe rather than a fixed filename-extension allowlist.
Unrecognized files found inside a directory are listed as skipped in the
command output. There is no fixed seven-file ingest limit. A design still uses
exactly \(v\) treatments: when more than \(v\) clips are available, it selects
one clip from each distinct source first, in source-path order. Use
`--clip-ids-json` with an ordered array of exactly \(v\) clip IDs to override
that selection. Use `--blocks-json`
instead of `--plane-order` to import
[examples/fano_blocks.json](examples/fano_blocks.json) or a JSON document with
`v`, `k`, `lambda`, and `blocks` keys. For `group_orbit`, pass JSON arrays of permutations with
`--subgroup-json` and `--orbit-representatives-json`. For `directed_design`,
pass an explicit permutation list via `--directed-orders-json`. Measure
coverage for every imported/explicit design; no mode is assumed to be directed
balanced.

`compare` prints anonymous A/B proxy paths for opening in a local media player.
The response may be `a`, `b`, `tie`, or `skip`. Session state is persisted in
SQLite. Bradley-Terry estimates use ties as half a win for each side and
bootstrap intervals; a non-strongly-connected result graph is rejected because
it does not have a finite identifiable MLE. Elo is secondary.

## CLI reference

```text
bibd-media init [--database PATH]
bibd-media check-parameters --v V --b B --k K --lambda L
bibd-media validate-blocks FILE.json
bibd-media plane --q {2,3,4,5}
bibd-media ingest [--database PATH] [--media-type auto|video|audio] FILE_OR_DIRECTORY...
bibd-media cut [--database PATH] [--media-type TYPE] [--clip-duration SEC] [--source-path PATH ...]
bibd-media design --media-type TYPE (--plane-order Q | --blocks-json FILE) [--clip-ids-json FILE]
bibd-media coverage DESIGN_ID
bibd-media render [--keep] DESIGN_ID CANDIDATE_ID
bibd-media compare [--session-id ID] [--budget R] DESIGN_ID
bibd-media rank [--bootstrap-samples N] DESIGN_ID
bibd-media-gui
bibd-media status [--media-type TYPE]
```

## Project files

- Durable constraints and agent role: [.github/copilot-instructions.md](.github/copilot-instructions.md) and [.github/agents/bibd-media.agent.md](.github/agents/bibd-media.agent.md)
- Implementation plan: [docs/PLAN.md](docs/PLAN.md)
- Evaluation protocol/status: [docs/EVALUATION.md](docs/EVALUATION.md)
- Decisions/deviations: [docs/DECISIONS.md](docs/DECISIONS.md)
- Workbook: [docs/bibd_media_project_plan.xlsx](docs/bibd_media_project_plan.xlsx)
