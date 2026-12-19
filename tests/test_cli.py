import json

from bibd_media.cli import main


def test_cli_checks_parameters(capsys):
    status = main([
        "check-parameters", "--v", "7", "--b", "7", "--k", "3",
        "--lambda", "1",
    ])

    assert status == 0
    output = json.loads(capsys.readouterr().out)
    assert output["parameters"]["r"] == 3
    assert output["design_existence_proven"] is False
