import pytest

from bibd_media.bibd import (
    DesignValidationError,
    validate_blocks,
    validate_parameters,
)


FANO_BLOCKS = [
    [0, 1, 2],
    [0, 3, 4],
    [0, 5, 6],
    [1, 3, 5],
    [1, 4, 6],
    [2, 3, 6],
    [2, 4, 5],
]


def test_fano_plane_blocks_are_a_valid_bibd():
    result = validate_blocks(v=7, k=3, lam=1, blocks=FANO_BLOCKS)

    assert result["valid"] is True
    assert result["parameters"] == {
        "v": 7, "b": 7, "r": 3, "k": 3, "lambda": 1
    }
    assert result["ordered_pair_coverage"] is None


def test_parameter_check_reports_failed_necessary_conditions():
    with pytest.raises(DesignValidationError) as error:
        validate_parameters(v=7, b=6, k=3, lam=1)

    assert "Fisher's inequality" in str(error.value)
    assert "vr=bk fails" in str(error.value)
    assert "validated PG(2,q)" in str(error.value)


def test_block_validation_rejects_pair_imbalance():
    blocks = [block[:] for block in FANO_BLOCKS]
    blocks[3] = [1, 4, 5]
    blocks[-1] = [2, 3, 5]

    with pytest.raises(DesignValidationError, match="pair concurrences"):
        validate_blocks(v=7, k=3, lam=1, blocks=blocks)


def test_block_validation_rejects_duplicate_treatments():
    blocks = FANO_BLOCKS[:-1] + [[2, 2, 5]]

    with pytest.raises(DesignValidationError, match="duplicate treatments"):
        validate_blocks(v=7, k=3, lam=1, blocks=blocks)


def test_parameter_validation_rejects_boolean_values():
    with pytest.raises(DesignValidationError, match="v must be an integer"):
        validate_parameters(v=True, b=7, k=3, lam=1)
