"""Build the project planning workbook at docs/bibd_media_project_plan.xlsx."""

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "bibd_media_project_plan.xlsx"


def _add_table_sheet(workbook, title, headers, rows, widths):
    sheet = workbook.create_sheet(title)
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="244062")
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    return sheet


def main():
    workbook = Workbook()
    overview = workbook.active
    overview.title = "Overview"
    overview.append(["Project", "bibd-media"])
    overview.append(["Purpose", "Local audio/video sequence exploration using BIBDs, structured ordering, blind comparisons, and ranking."])
    overview.append(["Core sizing rule", "b * |G| <= R / 3; review budget is the binding constraint."])
    overview.append(["Candidate count", "b * |G|, not binomial(v, k) * k!"])
    overview.append(["Ordering caveat", "A BIBD and a position group do not guarantee directed pair balance; measure and report it."])
    overview.append(["Resource strategy", "Lazy low-resolution proxies, streaming decode, one render worker, at most two FFmpeg threads."])
    overview.append(["Current status", "Automated tests cover synthetic media; human judging and real-world audio/video validation remain."])
    overview.column_dimensions["A"].width = 24
    overview.column_dimensions["B"].width = 100
    for cell in overview["A"]:
        cell.font = Font(bold=True)
    for row in overview.iter_rows():
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    overview.freeze_panes = "A2"

    _add_table_sheet(
        workbook,
        "Milestones",
        ["Milestone", "Scope", "Acceptance evidence", "Status"],
        [
            ["Design core", "BIBD validation, PG(2,q) support, imported blocks, five order modes, candidate metadata, directed coverage.", "Design tests for q=2..5, ordering orbits, resolution, and directed-pair reporting.", "Implemented"],
            ["Media catalog and clips", "Read-only source registration, SQLite metadata, repeatable normalized t-second clip extraction.", "Catalog tests; synthetic FFmpeg probe/clip fixture.", "Implemented and tested"],
            ["Safe proxy rendering", "Lazy proxy render, RAM/disk guards, 10% storage estimate, streaming decode, cleanup.", "Synthetic audio/video render fixtures plus guard tests.", "Implemented and tested; target hardware pending"],
            ["Blind comparison", "Randomized A/B, ties, budget-aware scheduling, persistent sessions and resume.", "Session persistence and scheduler tests.", "Implemented"],
            ["Ranking and evaluation", "Connected-graph Bradley-Terry MLE + bootstrap intervals; secondary Elo.", "Synthetic preference and tie tests.", "Implemented"],
            ["End-to-end pilot", "Fano-plane audio/video runbooks and runtime resource checks.", "Audio clip/design/proxy workflow is covered by synthetic tests; blind judging and video validation remain.", "Audio media pipeline validated; judging/video pending"],
        ],
        [24, 66, 66, 18],
    )
    _add_table_sheet(
        workbook,
        "Implementation map",
        ["Module", "Responsibilities", "Important constraints"],
        [
            ["bibd.py / ordering.py / design.py", "Finite-plane support, validated JSON import, position groups, candidate provenance, directed coverage.", "No general NP-hard search; candidate count bounded by R/3."],
            ["catalog.py", "SQLite source, clip, design, candidate, comparison, and rating persistence.", "Raw sources stay read-only; generated DB ignored by Git."],
            ["ffmpeg.py / render.py", "Metadata probe, clip encode, chunked frame/sample decode, lazy concat proxy.", "Argument lists only; one render worker; at most 2 threads."],
            ["memory.py", "Free RAM/disk guards, proxy storage estimate, peak RSS.", "Refuse video below 1500 MB and audio below 640 MB free RAM; both require 10 GB free disk."],
            ["compare.py", "Balanced schedule, blind labels, tie recording, resumable reviews.", "Local-only; no external judge API."],
            ["rating.py", "Bradley-Terry MLE with bootstrap CI and Elo.", "Report no finite MLE when comparison outcomes are disconnected."],
            ["cli.py / config.py", "End-to-end terminal commands and validated YAML configuration.", "No cloud, telemetry, or external API calls."],
        ],
        [32, 75, 58],
    )
    _add_table_sheet(
        workbook,
        "Sizing examples",
        ["Regime", "Design", "v", "k", "b", "|G|", "Candidates", "R at 3/candidate"],
        [
            ["Video pilot", "Fano plane", 7, 3, 7, 3, 21, 63],
            ["Video scale", "PG(2,4)", 21, 5, 21, 5, 105, 315],
            ["Audio pilot", "Fano plane", 7, 3, 7, 3, 21, 63],
            ["Audio scale", "PG(2,5)", 31, 6, 31, 6, 186, 558],
        ],
        [20, 20, 10, 10, 10, 10, 16, 22],
    )
    _add_table_sheet(
        workbook,
        "Constraints and risks",
        ["Item", "Requirement / risk", "Mitigation"],
        [
            ["Review budget", "Too many candidates produce noisy rankings; scheduler has O(N^2) pair-table memory and approximately O(R*N^2) work.", "Enforce b * |G| <= R/3; at N=186, 17,205 potential pairs used 1.93 MB traced Python allocations."],
            ["Memory", "Memory depends on source format, resolution, and the active media operation.", "Use 640 MB audio and 1500 MB video free-RAM guards, one render worker, at most two FFmpeg threads, and bounded streaming."],
            ["Disk", "Proxy accumulation can exhaust available storage.", "Enforce free disk guard, estimate proxy storage, clean after judging unless --keep."],
            ["Directed balance", "Unordered BIBD pair balance does not imply order balance.", "Report ordered-pair coverage as a distinct metric."],
            ["Media variation", "FFmpeg seeking and concat behavior depend on streams/codecs.", "Normalize proxy streams and test with synthetic fixtures."],
            ["Human fatigue", "Audio review budget is limited by judge availability.", "Treat obtainable comparisons R as the ceiling; allow resumable sessions."],
        ],
        [22, 65, 75],
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(OUTPUT)
    print("Wrote {}".format(OUTPUT))


if __name__ == "__main__":
    main()
