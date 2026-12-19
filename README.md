# bibd-media

Local, reproducible exploration of audio and video sequences using balanced
incomplete block designs (BIBDs), structured position groups, blind pairwise
comparison, and ranking.

> **Project status:** initial project scaffold. The design-validation CLI and
> test suite are in place; media ingestion, rendering, comparison, and ranking
> are planned work and are not yet implemented.

## Why factor the factorial?

Enumerating every content combination and every order costs
\(\binom{v}{k}\,k!\). This project separates that work into two layers:

1. A \((v,k,\lambda)\)-BIBD selects \(b\) blocks. Each block contains \(k\)
   treatments, each treatment occurs \(r\) times, and every unordered pair
   occurs together exactly \(\lambda\) times.
2. A position group \(G \le S_k\) generates a limited set of orders for each
   block.

The candidate count is the resolution \(b|G|\), not
\(\binom{v}{k}k!\). The BIBD balances co-occurrence; the position group
structures order. A BIBD plus an ordering group does **not** by itself ensure
balanced directed order (whether \(a\) precedes \(b\) as often as the reverse).
Ordered-pair coverage must be measured and reported.

The necessary BIBD equations are \(vr=bk\) and
\(\lambda(v-1)=r(k-1)\), with Fisher's inequality \(b\ge v\) and \(k<v\).
These conditions are necessary, not sufficient. The initial validator checks
parameters and imported blocks; it does not search for arbitrary BIBDs.

## Resource strategy

The review budget \(R\), not memory, limits useful exploration:

\[
b|G| \le R/3
\]

This leaves roughly three comparisons per candidate as a minimum planning
target. Use cyclic ordering \(C_k\) by default; use dihedral ordering when
reversal matters. Avoid all \(k!\) orders for \(k\ge5\), except for finalists.
Choose \(k\le5\) for video and \(k\le6\) for audio.

Proxies are rendered lazily and removed after judging unless explicitly kept.
The eventual renderer must use one worker, at most two FFmpeg threads, refuse
to render below 1500 MB free RAM or 10 GB free disk, and stream decoded
frames/samples rather than loading full media into memory. Raw media is
read-only and should be stored externally where possible.

Audio uses the same design and rating pipeline. Audio proxies are smaller, but
listening fatigue and the review budget still constrain the number of
candidates. Report audio continuity dimensions (loudness, timbre, phase,
rhythm) separately from video dimensions (visuals, motion, colour, rhythm).

## Current commands

Requires Python 3.11 or newer.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
pytest
bibd-media check-parameters --v 7 --b 7 --k 3 --lambda 1
bibd-media validate-blocks path\to\blocks.json
```

`check-parameters` checks necessary arithmetic conditions only. It does not
prove that a BIBD exists. `validate-blocks` checks block size, treatment
replications, and unordered-pair concurrence for the supplied design.

## Planned components

The roadmap is in [docs/PLAN.md](docs/PLAN.md); the durable project
requirements are in [.github/copilot-instructions.md](.github/copilot-instructions.md).
Important design decisions and deviations belong in
[docs/DECISIONS.md](docs/DECISIONS.md).
