# PROJECT BRIEF — `bibd-media` (video and audio)

## 0. Persistence note

This brief is the durable reference for this project. Save it to
`.github/copilot-instructions.md` and copy the role and rules into
`.github/agents/bibd-media.agent.md`. When a later prompt conflicts with this
brief, follow the later prompt but record the change in `docs/DECISIONS.md`.
When unsure, apply the decision rules in §10.

## 1. Purpose

Build a local, reproducible tool that ingests many **video and audio** files,
cuts them into `t`-second clips, selects clip combinations via a balanced
incomplete block design (BIBD), orders each block via a small position group,
lazily renders low-resolution proxies, supports blind pairwise comparison,
and ranks sequences with Bradley-Terry (primary) and Elo (secondary). Target
machine is memory-constrained, so the design must be small enough to render
lazily and judge in a finite budget.

## 2. The core idea — "factor the factorial"

Enumerating (content combinations × orderings) costs
\(\binom{v}{k}\cdot k!\). Replace it with two cheap structured layers:

- **Content layer:** a \((v,k,\lambda)\)-BIBD — \(b\) blocks, every unordered
  pair appears exactly \(\lambda\) times. Cost \(b\), not \(\binom{v}{k}\).
- **Order layer:** a position group \(G \le S_k\) acting on each block's slots.
  Cost \(|G|\), not \(k!\).

Total candidate count is the **resolution**:

\[
\text{candidates} = b \cdot |G|
\]

The BIBD balances *which clips co-occur*; the group balances or structures
*in what order*. Never pay for the Cartesian product.

## 3. Definitions and notation

- **BIBD** \((v,b,r,k,\lambda)\): \(b\) blocks of size \(k\) from \(v\)
  treatments; each treatment in \(r\) blocks; every unordered pair in exactly
  \(\lambda\) blocks. Necessary: \(vr=bk\),
  \(\lambda(v-1)=r(k-1)\), \(b \ge v\) (Fisher), \(k<v\). Not sufficient.
- **Incidence matrix orientation:** rows = blocks = \(b\), columns =
  treatments = \(v\). Since \(b \ge v > k\), rows ≥ columns. Do not describe
  this as \(n<m\).
- **Position group \(G \le S_k\):** acts on slots of a block, e.g. \(C_k\)
  (cyclic shifts), \(C_k \rtimes C_2\) (shifts + reversal), \(S_k\) (all
  permutations).
- **Ordered-pair balance:** a plain BIBD + any \(G\) does **not** guarantee
  that \(a\) precedes \(b\) equally often as \(b\) precedes \(a\). That is a
  *directed* design property. Measure it; do not assume it. If required, use a
  directed BIBD or sequence covering array.
- **Review budget \(R\):** the number of pairwise comparisons you can
  actually obtain. This is the binding constraint, not memory.

## 4. Two-layer design (normative)

1. **Support design** — the BIBD decides which clips co-occur. Choose from a
   validated family (projective planes of order \(q\):
   \(v=b=q^2+q+1,\ k=q+1,\ \lambda=1\)) or import a validated block list from
   JSON. Do **not** implement a general NP-hard BIBD search for the MVP; raise
   a clear error listing which necessary condition failed and suggest an
   admissible set.
2. **Ordering layer** — an explicit, configurable generator with modes:
   `all_permutations`, `cyclic`, `dihedral`, `group_orbit` (specify subgroup +
   orbit representatives), `directed_design`. Store per candidate:
   `block_id`, ordered `clip_ids`, `order_mode`, `group_element`, `orbit_id`,
   `is_orbit_representative`.
3. **Validation** — block-level checks (block size, treatment counts, pair
   counts) run in `pytest`; ordered-pair coverage is reported as a separate
   metric, never assumed.

## 5. Audio extension

The pipeline is identical for audio: clips, BIBD, position group, pairwise
comparison, BT/Elo. Differences to honour:

| Aspect | Video | Audio |
|---|---|---|
| Proxy size | ~0.5 MB per 15 s | ~0.1 MB (mono 16 kHz Opus/AAC) |
| Binding constraint | render time + RAM | **judge availability** |
| Judge | human or VLM | human listener or audio-preference model |
| Continuity dims | visual, motion, colour, rhythm | loudness, timbre, phase, rhythm |

Audio proxies are ~100× smaller, so you can afford larger \(v\), but human
listening fatigues faster and model judges are weaker — the review budget
\(R\), not memory, sets the ceiling. The same design rules apply to audio.

## 6. Design constraints (hard rules)

Let \(R\) = obtainable pairwise comparisons, \(P\) = proxy bytes per
candidate, \(D\) = free disk, \(M\) = free RAM.

1. **Candidate count vs review budget:** \(b \cdot |G| \le R/3\).
   Bradley-Terry needs ~3–5 comparisons per candidate for stable scores;
   below that, rankings are noise.
2. **Position group default:** \(C_k\), or \(C_k \rtimes C_2\) if reversal
   matters. Use \(S_k\) only when \(k \le 4\) (≤24) or on the finalists. Never
   default to \(S_k\) for \(k \ge 5\).
3. **Block size:** \(k \le 5\) video, \(k \le 6\) audio. \(k!\) is the hidden
   cost — keep it small.
4. **Ordered-pair coverage:** measure and report. Do not claim balanced
   sequential exploration unless measured or a directed design was used.
5. **Proxy storage:** \(b\cdot|G|\cdot P \le 0.1\,D\). Lazy render; delete
   candidates after judging unless `--keep`.
6. **Concurrency:** 1 render worker, max 2 FFmpeg threads.
7. **Guardrails:** use media-specific free-RAM floors for clip extraction and
   proxy rendering: 1500 MB for video and 640 MB for audio; refuse either if
   free disk < 10 GB. Keep one-worker/two-thread limits. Revisit these floors
   only with measured peak usage plus an explicit OS reserve, and record
   changes in `docs/DECISIONS.md`.
8. **Streaming:** decode one frame/sample at a time through a pipe; never load
   a whole file into NumPy. No MoviePy for full-video decode.

## 7. Admissible operating points

| Regime | Design | v | k | b | G | Candidates | R at 3/cand |
|---|---|---:|---:|---:|---|---:|---:|
| Video pilot | Fano plane | 7 | 3 | 7 | \(C_3\) | 21 | ~63 |
| Video scale | PG(2,4) | 21 | 5 | 21 | \(C_5\) | 105 | ~315 |
| Audio pilot | Fano plane | 7 | 3 | 7 | \(C_3\) | 21 | ~63 |
| Audio scale | PG(2,5) | 31 | 6 | 31 | \(C_6\) | 186 | ~558 |

For \(v \le 6\) the full \(k!\) enumeration is cheap enough that
`all_permutations` is acceptable; the group-action reduction earns its keep at
PG(2,4) and above.

## 8. The single sizing rule

Choose the triple \((v, k, |G|)\) so that

\[
b(v,k)\cdot |G| \;\le\; R/3
\]

i.e. the largest exploration you can *actually evaluate*. Peak RAM is bounded
by the largest active media operation because candidates are streamed and
rendered sequentially; candidate count primarily increases total processing
time and proxy storage. The review budget still caps the admissible candidate
count, while media-specific free-RAM floors and lazy rendering protect the
machine.

The current review scheduler materializes all potential candidate pairs:
for \(N=b|G|\), its pair table is \(N(N-1)/2\) and its scheduling scan is
approximately \(O(RN^2)\). Benchmark custom designs beyond the validated
operating points before increasing their review budget.

## 9. Machine constraints (treat as hard)

- Target platform: Windows; detect available memory and disk at runtime. No GPU acceleration is required.
- Python 3.11 in a project venv.
- FFmpeg + ffprobe on PATH (full build with libx264, AAC).
- SQLite for metadata; JSON/YAML for manifests and config.
- No cloud, no telemetry, no external APIs in the MVP.
- Raw source media is read-only; prefer an external SSD for raw media.
- Do not use `shell=True`. Pass argument lists to `subprocess`.

## 10. Decision rules when unsure

1. Smaller candidate set beats larger; the review budget is the wall.
2. Structured order (\(C_k\)) beats exhaustive (\(S_k\)) unless \(k \le 4\)
   or finalists.
3. Measure ordered-pair coverage; never assume it.
4. Lazy render; delete after judging unless `--keep`.
5. Streaming always; no full-file decode into memory.
6. If a requirement cannot be met under current resource guardrails, propose the smallest change that makes it admissible.
7. Peak RAM is set by the active media operation, not total candidate count:
   process one candidate at a time and stream frames/samples. Candidate count
   primarily scales total render time and proxy disk use. Measure process
   high-water and retain explicit OS headroom before changing RAM floors.
8. Record every deviation in `docs/DECISIONS.md`.
9. Do not claim a test passed unless you ran it and saw it pass.

## 11. Module outline the agent should build

```text
bibd-media/
├── .github/
│   ├── copilot-instructions.md
│   └── agents/bibd-media.agent.md
├── configs/example.yaml
├── data/{raw,clips,proxies,candidates,rankings}/catalog.sqlite
├── docs/{PLAN,DECISIONS,EVALUATION}.md
├── scripts/build_project_workbook.py
├── src/bibd_media/
│   ├── cli.py
│   ├── ffmpeg.py
│   ├── catalog.py
│   ├── bibd.py
│   ├── ordering.py
│   ├── design.py
│   ├── render.py
│   ├── compare.py
│   ├── rating.py
│   └── memory.py
├── tests/
└── pyproject.toml
```

`cli.py` is the Typer/Click CLI; `ffmpeg.py` handles subprocesses and
streaming pipes; `catalog.py` manages SQLite; `bibd.py` validates parameters,
constructs projective planes, and imports JSON blocks; `ordering.py` generates
position groups and coverage reports; `design.py` builds candidates lazily;
`render.py` renders proxies; `compare.py` handles blind A/B, ties, and resume;
`rating.py` provides Bradley-Terry MLE + bootstrap CI and Elo; `memory.py`
implements RAM/disk guards and peak RSS reporting.

Deliverables: runnable CLI, pytest suite with synthetic FFmpeg fixtures,
project workbook `docs/bibd_media_project_plan.xlsx`, README documenting the
math, memory strategy, and ordering caveat.

## 12. Sources (verified categories)

- BIBD definition, necessary conditions, Fisher's inequality.
- Projective plane construction and PG(2,4) parameters.
- FFmpeg seeking / frame-accuracy and stream-copy keyframe limits.
- FFmpeg concat demuxer same-stream requirement; scaling/proxy docs.
- VS Code custom agents and prompt-file deprecation notes.
- Target Windows resource constraints.
- Bradley-Terry/Elo with tie handling.
- Shot-sequence ordering and factorial permutation growth.

Do not invent URLs; record `Reference only` if a link is not verified.
