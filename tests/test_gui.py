from bibd_media.gui import _sequence_label, _time_label


def test_time_label_formats_segment_offsets():
    assert _time_label(0) == "00:00.0"
    assert _time_label(65.25) == "01:05.2"


def test_sequence_label_uses_aliases_and_virtual_windows():
    label = _sequence_label(
        [
            {
                "media_id": "media-a",
                "start_seconds": 15.0,
                "duration_seconds": 2.5,
            },
            {
                "media_id": "media-b",
                "start_seconds": 7.5,
                "duration_seconds": 2.5,
            },
        ],
        {"media-a": "Source 01", "media-b": "Source 02"},
    )

    assert label == "Source 01 00:15.0+2.5s → Source 02 00:07.5+2.5s"
