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
    overview.append(["Current status", "Bootstrap: validation CLI and tests. Media processing, comparisons, and ratings remain planned."])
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
            ["Design core", "BIBD validation, imported blocks, support designs, ordering groups, directed coverage.", "pytest fixtures for exact/invalid designs and ordered-pair metrics.", "In progress"],
            ["Media catalog and clips", "Read-only source registration, SQLite metadata, deterministic t-second clip manifests.", "Synthetic audio/video probe and clip tests.", "Planned"],
            ["Safe proxy rendering", "Lazy FFmpeg rendering, RAM/disk guards, streaming, cache cleanup.", "Synthetic FFmpeg fixtures and resource-guard tests.", "Planned"],
            ["Blind comparison", "Blind A/B/ties, resumable sessions, budget-aware pairing.", "Resume and scheduling tests.", "Planned"],
            ["Ranking and evaluation", "Bradley-Terry MLE + bootstrap intervals; secondary Elo.", "Known synthetic preference recovery and uncertainty tests.", "Planned"],
            ["End-to-end pilot", "Fano-plane video/audio runbooks and Windows docs.", "Reproducible pilot under documented constraints.", "Planned"],
        ],
        [24, 66, 66, 18],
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
            ["Review budget", "Too many candidates produce noisy rankings.", "Enforce b * |G| <= R/3 before candidate generation."],
            ["Memory", "Memory can spike during media decoding.", "Stream one frame/sample, lazy proxies, refuse below 1500 MB free RAM."],
            ["Disk", "Proxy accumulation can consume the available storage.", "Enforce free disk guard, estimate proxy storage, clean after judging unless --keep."],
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
