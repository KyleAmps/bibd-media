import pytest

from bibd_media.config import ConfigurationError, load_config, validate_config


def test_example_config_loads():
    config = load_config("configs/example.yaml")

    assert config["design"]["ordering"]["mode"] == "cyclic"
    assert config["render"]["workers"] == 1
    assert int(
        config["design"]["review_budget"]
        * config["design"]["max_candidates_fraction_of_budget"]
    ) == 21


@pytest.mark.parametrize(
    "render",
    [
        {"workers": 2, "ffmpeg_threads": 2},
        {"workers": 1, "ffmpeg_threads": 3},
        {"workers": 1, "ffmpeg_threads": 2, "minimum_free_ram_mb": 1000},
    ],
)
def test_config_rejects_unsafe_render_settings(render):
    config = {
        "design": {"review_budget": 63},
        "render": render,
    }

    with pytest.raises(ConfigurationError):
        validate_config(config)


def test_config_accepts_media_specific_ram_safety_margins():
    config = {
        "design": {"review_budget": 63},
        "render": {
            "minimum_free_ram_mb": {"video": 1500, "audio": 640},
        },
    }

    assert validate_config(config) == config


@pytest.mark.parametrize(
    "limits",
    [
        {"video": 1499, "audio": 640},
        {"video": 1500, "audio": 639},
        {"video": 1500},
    ],
)
def test_config_rejects_unsafe_media_specific_ram_margins(limits):
    with pytest.raises(ConfigurationError, match="RAM"):
        validate_config({
            "design": {"review_budget": 63},
            "render": {"minimum_free_ram_mb": limits},
        })
