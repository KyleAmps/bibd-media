# Balanced Incomplete Media Block Observer (B.I.M.B.O.)

B.I.M.B.O. is an experimental desktop tool for sonic and visual artists.
Select segments from recordings or video, audition sequences assembled from
them, and mark the ones worth exploring further. The app uses a balanced
incomplete block design (BIBD) to choose which segments appear together.
It works locally and does not upload your media.
The interface uses original geometric artwork and a high-contrast dark theme;
no third-party artwork is included.

**Early development:** the GUI supports segment editing, sequence preview and
experimental sequence export. Playback and exports with your own media still
need testing. There is no packaged installer or published release yet.

The current development version is on
[`feature/collection-export`](https://github.com/KyleAmps/bibd-media/tree/feature/collection-export);
the default `main` branch is an older scaffold. The instructions below are for
the development branch. They require some familiarity with Windows
PowerShell and installing software.

## Install on Windows

You need:

- Windows, [Git](https://git-scm.com/downloads/win), and
  [Python 3.12](https://www.python.org/downloads/) with Tkinter.
- A full [FFmpeg Windows build](https://www.gyan.dev/ffmpeg/builds/) with
  `ffmpeg`, `ffprobe`, libx264 and AAC available on your PATH.
- [VLC Media Player](https://www.videolan.org/vlc/) installed for playback.

1. Install the prerequisites. Open a **new PowerShell window** and check
   that Python, Git and FFmpeg are available:

   ```powershell
   py -3.12 --version
   git --version
   ffmpeg -version
   ffprobe -version
   ```

2. Choose a folder where you want the app, then download the current branch:

   ```powershell
   git clone --branch feature/collection-export https://github.com/KyleAmps/bibd-media.git bibd-media
   cd .\bibd-media
   ```

3. Create an isolated Python environment and install the app:

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e .
   ```

4. Start the app from the project folder:

   ```powershell
   .\.venv\Scripts\bibd-media-gui.exe
   ```

For later sessions, open PowerShell in the project folder and repeat step 4.
The installation above was checked with Python 3.12 on an existing Windows
environment; installing the prerequisites themselves and a clean-machine
end-to-end playback test have not been verified here.

## Try your first project

Start with three audio files of at least five seconds each, or three video
files of at least five seconds each. Use files you have permission to work
with. Put them in a folder **outside the repository**. Use only audio or only
video in one project; video may contain audio.
The application starts maximized, with standard window controls available.

1. In **1. Plan**, browse to that folder. Enter `120` as the BPM and choose
   **Confirm BPM and edit segments**. This example uses a manual tempo; it
   does not need the audio to be at 120 BPM. Wait for timelines to prepare.
2. In **2. Edit**, leave the default length at four beats. Click near the
   beginning of each of the three timelines to select a segment. At 120 BPM,
   four beats are two seconds. Selecting a segment starts an audio preview;
   use **Play selected segment** or **Stop preview** as needed. Video without
   an audio track will not produce sound here.
3. Choose **Confirm selected segments**. In **3. Review**, leave block size
   `k` at `2` and choose **Confirm parameters** beside it. Each row is
   one ordered sequence, not a side-by-side comparison.
4. Select a row and wait for its low-resolution preview to render and play.
   Click its **Decision** cell to toggle **✓** (keep) and **-** (unmarked);
   unmarked sequences are excluded from the next level. See **4. Details**
   for the initial segment number key. Video projects have a draggable divider
   between the table and player. Audio projects use the space for the table
   and retain the playback controls. The **Est. wait** column is an approximate
   render time; `*` marks an uncalibrated first estimate.
5. After marking sequences, choose **Iterate**
   to explore combinations of retained sequences. **Finish / exit options**
   offers a collection preview or exit. In the collection, tick the Save cells,
   choose a destination folder and select **Save selected…**.

Open **4. Details** for the plan overview, BIBD and ordering information.

### Reviewing video with reference audio

On **Review**, choose an optional audio file under **Reference audio**.
Click or drag on its waveform, use the slider, or enter seconds and press
**Set** to place the marker. Each selected video starts at its beginning,
while the audio starts at the marker. Moving the marker restarts the selected
video; switching rows and iterating retain the marker. The audio is paired
afresh with each longer video sequence, not concatenated with its segments.
After the reference audio ends, it is silent.

**Snap to BPM** uses the confirmed project BPM. Turn it off for free
positioning; place the marker on a beat and choose **Set beat at marker**
to anchor the snap grid there. This does not detect beat phase or retime
video edits. Original video audio is muted by default; uncheck **Mute video
audio** to mix it with the reference (mixing may clip).

Collection previews use the reference audio. In the collection window,
**Include reference audio in saved videos** is selected by default; uncheck
it to save the video's original audio instead. Both export qualities support
the reference audio. Synchronization adds time beyond the displayed estimates.
Without a reference track, review and exports work as before.

For more control, the app can estimate BPM from up to 20 files, or read
tempo markers and source-item placement from a REAPER project. BPM detection
is under construction and is not typically accurate; verify or enter the BPM.
See the
[detailed workflow](#detailed-workflow) for how snapping and refinement work.

## Current limitations

- The GUI is a development preview, not a finished production workflow.
  Exports re-encode media and do not preserve project effects or metadata.
- The GUI records **Good** decisions; it does not perform blind pairwise
  comparisons or rank sequences. A separate command-line workflow supports
  those comparisons and Bradley-Terry/Elo ranking.
- Use one media type per project. Segment durations can differ, and only the
  supported BIBD block sizes shown in the app can be selected.
- Beat snapping without REAPER metadata starts at source time zero; it does
  not detect the recording's beat phase. With REAPER metadata, one selected
  BPM is used throughout; tempo changes are not followed. REAPER effects and
  item-speed processing are not applied to previews.
- Encoding is lazy, so the first preview can take time. GUI previews require
  at least 10 GB free disk. Below the configured advisory RAM level (default
  640 MB audio, 1500 MB video), audio review asks before rendering. Video
  review and collection previews do not interrupt with a prompt; low memory
  can cause severe slowdowns, failure or a system freeze.
- Source media is read-only. Decisions and proxy files are stored locally in
  the project directory; keep backups of anything important.

## Troubleshooting

- **A command is not recognised:** install the prerequisite and reopen
  PowerShell. For FFmpeg, check that both `ffmpeg` and `ffprobe` are on PATH.
- **The GUI launcher is missing:** make sure PowerShell is in the cloned
  project folder and repeat the environment and app installation in step 3.
- **Playback fails or there is no sound:** check that VLC Media Player is
  installed, the selected source has audio, and the system audio output is
  working. The Python VLC binding alone is not the VLC application.
- **BPM is missing or sounds wrong:** enter a BPM manually; automatic estimates
  can be half or double the intended tempo. A REAPER project with multiple
  tempos requires choosing a marker or entering a BPM.
- **A segment does not fit:** click earlier in the file, choose fewer beats,
  or use free resizing. At least three selected segments are needed to proceed.
- **Rendering is refused or fails:** check the error, free disk and RAM.
  Close other applications if memory is low. A preview is rendered only when
  selected.
- **REAPER metadata is rejected:** use only one `.rpp` in the source folder.
  Unsupported source sections or stretch markers in the first item are
  reported; see the [detailed workflow](#detailed-workflow).

## More detail

The GUI saves positive decisions locally and uses selected segments as
treatments. The following sections describe the design and the separate CLI
workflow.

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
The CLI refuses video work below 1500 MB free RAM and audio work below 640 MB.
GUI audio review warns instead; GUI video review and collection previews do
not interrupt playback for a warning. Both workflows require at least 10 GB free
disk. The RAM levels are not the amount the operation is expected to consume.
Frame/sample decoding uses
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

Designed for local use, including resource-constrained machines. Available
memory and disk are checked before rendering. Proxies are low-resolution.
The ignore rules cover generated databases and specific data folders, but do
not exclude every media file everywhere in the repository.

## Detailed workflow

The Python VLC binding is installed with the app; the native VLC runtime is
loaded only when a sequence is played. On Windows, FFmpeg and ffprobe run
without opening console windows.

The GUI has four tabs. On **1. Plan**, enter or browse to a directory of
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
\(b\), \(r\), and \(\lambda\). Once a level exists, mark sequences to retain;
**Confirm parameters** and **Iterate** both build the next level using the
selected \(k\). Available sizes are:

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
The table has its own scrollbars; for video, drag the divider between it and
the player to resize them. Playback and review buttons are above the table.
Each page contains up to 100 candidate rows.

Each row is one sequence candidate. Selecting a row lazily renders and
automatically plays that sequence through VLC, with video embedded when
present. Use **▶** to play or resume, **❚❚** to pause, and **■** to stop.
The Sequence column lists the original segment numbers in playback order,
including on later levels; **4. Details** lists their source paths and times.
Click a Decision cell to toggle **✓** (retain) and **-** (unmarked), or select
a row and press Space. Clicking a Decision cell does not start playback.
Unmarked candidates are excluded from refinement. Changes are saved to the
local SQLite catalog immediately. Selecting another row replaces the current
preview; playback controls are enabled when it is ready.
During rendering, the status line and progress bar show the current segment or
assembly stage, percentage, output-media seconds processed versus estimated
total work, and elapsed wall time. The percentage is based on encoded media
duration. When enough progress is available, a rough remaining-time estimate
uses the observed rate; codec and source complexity mean it can be inaccurate.
The wait column and low-memory warning estimate time using the last same-media
render in this session, or an uncalibrated real-time assumption for the first.
Wait estimates account for cached segments and sequence proxies, and refresh
after a render. They can be very inaccurate, especially when memory is low.
Cache hits are identified separately, and the diagnostic distinguishes
segment encoding from candidate assembly.
The GUI never runs Bradley-Terry, Elo, or any other ranking.

After marking winners, the interface shows supported \(k\) values for the
number of distinct good sequences. Choose \(k\) again and press Enter or
**Iterate** (or **Confirm parameters**). Each new candidate joins \(k\)
complete parent sequences. Repeated wins for the same ordered sequence count
once, and durations can differ. When two parents remain, fixed-order mode
joins them directly; both-orders mode offers two more rows, one per order.
That final two-parent stage is not a BIBD. Directed-pair coverage is measured
and shown in **4. Details**; fixed order does not imply balanced coverage.

**Finish / exit options** can be used at any level. **Finish as collection**
shows the distinct good sequences in an in-memory preview. **Exit without
collection** closes the GUI without creating a collection or output files.
Good-sequence decisions already recorded remain in the local SQLite catalog.
Use **Finish as collection** to preview a terminal winner; selecting a
collection row starts embedded playback.
The collection opens maximized with a five-row scrollable sequence list.
Click a Save cell to toggle a sequence, select an existing destination folder,
and choose **Save selected…**. Preview quality saves low-resolution proxies;
higher quality renders from the original sources as 1080p, 30 fps H.264 MP4
for video or 48 kHz stereo AAC M4A at 256 kbps for audio. Video audio is also
stereo AAC. Smaller sources are enlarged and mixed aspect ratios padded. The
higher-quality time estimate assumes 1x speed per encoding pass and excludes
copy time; actual time can be much longer. Files use names such as
`sequence-001.mp4`; existing files are never overwritten. On failure, already
saved files remain in the destination and are listed in the error message.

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

## Command-line workflow

For a GUI pilot with seven selected segments and `k=2`, the design has 21
blocks. It produces 42 candidates with fewer than 10 source files, or 21
candidates otherwise. The GUI creates one review row per candidate before
rendering media. The separate CLI workflow schedules and records blind A/B
comparisons for ranking; it is intended for technically experienced users.
The commands below assume PowerShell is open in the project folder. Replace
`DESIGN_ID` and `SESSION_ID` with the IDs printed by the app; prepare the
referenced media folders before running the ingest examples.

```powershell
# Initialize the local SQLite catalog.
.\.venv\Scripts\bibd-media.exe init

# Register every source in a directory (recursively); probing does not alter it.
.\.venv\Scripts\bibd-media.exe ingest --media-type video .\data\raw\video
# Audio works the same way; FFprobe detects the container/codec.
.\.venv\Scripts\bibd-media.exe ingest --media-type audio .\data\raw\audio

# Cut full 15-second clips from every registered source (short tails are ignored).
.\.venv\Scripts\bibd-media.exe cut --media-type audio --clip-duration 15

# Build the seven-treatment audio pilot. If there are extra clips, the CLI
# deterministically selects one per source first; pass --clip-ids-json to choose.
.\.venv\Scripts\bibd-media.exe --config configs\example.yaml design --media-type audio --plane-order 2

# Report directed coverage, then create and work through a blind review session.
.\.venv\Scripts\bibd-media.exe coverage DESIGN_ID
.\.venv\Scripts\bibd-media.exe compare DESIGN_ID

# If interrupted, pass the printed session ID to resume pending comparisons.
.\.venv\Scripts\bibd-media.exe compare --session-id SESSION_ID DESIGN_ID

# Rank reviewed candidates; Bradley-Terry is primary, Elo is secondary.
.\.venv\Scripts\bibd-media.exe rank DESIGN_ID --bootstrap-samples 200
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

For development tests, install the optional dependencies with
`.\.venv\Scripts\python.exe -m pip install -e ".[dev]"`, then run
`.\.venv\Scripts\python.exe -m pytest`. The FFmpeg fixture tests generate
synthetic media and skip when FFmpeg/ffprobe is missing. GitHub Actions runs
tests on Linux; this does not establish that Windows GUI playback works.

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
