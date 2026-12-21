import pytest

from bibd_media.reaper import ReaperProjectError, read_reaper_project


def test_reads_tempos_and_earliest_selected_source_occurrence(tmp_path):
    source = tmp_path / "source one.wav"
    other = tmp_path / "other.wav"
    sources = [
        {"media_id": "one", "path": str(source)},
        {"media_id": "other", "path": str(other)},
        {"media_id": "missing", "path": str(tmp_path / "missing.wav")},
    ]
    (tmp_path / "session.RPP").write_text(
        '''<REAPER_PROJECT 0.1
  TEMPO 120 4 4
  <TEMPOENVEX
    PT 0 120 1
    PT 12.5 98.25 1
  >
  <TRACK
    <ITEM
      POSITION 8
      SOFFS 0
      PLAYRATE 1
      <SOURCE WAVE
        FILE "source one.wav"
      >
    >
    <ITEM
      POSITION 3.1
      SOFFS 0.2
      PLAYRATE 2
      <SOURCE WAVE
        FILE "source one.wav"
      >
    >
    <ITEM
      POSITION 5
      <SOURCE WAVE
        FILE "source one.wav"
      >
      TAKE SEL
      SOFFS 1
      PLAYRATE 0.5
      <SOURCE WAVE
        FILE "other.wav"
      >
    >
  >
>
''', encoding="utf-8"
    )

    project = read_reaper_project(tmp_path, sources)

    assert project["markers"] == [
        {"position": 0.0, "bpm": 120.0},
        {"position": 12.5, "bpm": 98.25},
    ]
    assert project["alignments"] == {
        "one": {"position": 3.1, "offset": 0.2, "rate": 2.0},
        "other": {"position": 5.0, "offset": 1.0, "rate": 0.5},
    }


def test_no_project_and_multiple_projects(tmp_path):
    assert read_reaper_project(tmp_path, []) is None
    (tmp_path / "one.rpp").write_text("", encoding="utf-8")
    (tmp_path / "two.RPP").write_text("", encoding="utf-8")
    with pytest.raises(ReaperProjectError, match="More than one REAPER project"):
        read_reaper_project(tmp_path, [])


def test_project_tempo_without_markers_is_available(tmp_path):
    (tmp_path / "project.rpp").write_text(
        "<REAPER_PROJECT\n TEMPO 87.5 4 4\n>\n", encoding="utf-8"
    )
    project = read_reaper_project(tmp_path, [])
    assert project["markers"] == [{"position": 0.0, "bpm": 87.5}]


@pytest.mark.parametrize("unsupported", ["SM 1 1", "<SOURCE SECTION\n>"])
def test_first_item_with_unsupported_timing_is_reported(tmp_path, unsupported):
    (tmp_path / "project.rpp").write_text(
        '<REAPER_PROJECT\n TEMPO 120 4 4\n <TRACK\n <ITEM\n'
        ' POSITION 0\n ' + unsupported + '\n <SOURCE WAVE\n FILE "a.wav"\n'
        ' >\n >\n >\n>\n', encoding="utf-8",
    )
    with pytest.raises(ReaperProjectError, match="source section, stretch"):
        read_reaper_project(
            tmp_path, [{"media_id": "one", "path": str(tmp_path / "a.wav")}]
        )


def test_malformed_project_is_reported(tmp_path):
    (tmp_path / "project.rpp").write_text(
        "<REAPER_PROJECT\n TEMPO 120\n <TRACK\n", encoding="utf-8"
    )
    with pytest.raises(ReaperProjectError, match="Unbalanced"):
        read_reaper_project(tmp_path, [])
