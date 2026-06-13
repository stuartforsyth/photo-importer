from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from photo_importer.core.renamer import expand, validate_pattern
from photo_importer.models import PhotoFile, PhotoMetadata


def _photo(name: str = "IMG_0042.CR2", *, dt=None, camera=None) -> PhotoFile:
    return PhotoFile(
        path=Path("/src") / name,
        metadata=PhotoMetadata(capture_dt=dt, camera_model=camera),
    )


def test_expand_all_tokens_with_full_metadata():
    p = _photo(dt=datetime(2024, 5, 31, 14, 30, 22), camera="Canon EOS R5")
    pattern = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{camera}_{original}_{sequence}"
    assert expand(pattern, p, 42) == Path(
        "2024/05-31/20240531_143022_Canon_EOS_R5_IMG_0042_0042"
    )


def test_missing_datetime_yields_unknown_for_date_tokens():
    p = _photo(dt=None, camera="Canon")
    result = expand("{year}-{month}-{day}_{hour}{minute}{second}", p, 0)
    assert result == Path("unknown-unknown-unknown_unknownunknownunknown")


def test_missing_camera_yields_unknown():
    p = _photo(dt=datetime(2024, 1, 1), camera=None)
    assert expand("{camera}/{original}", p, 0) == Path("unknown/IMG_0042")


def test_empty_camera_yields_unknown():
    p = _photo(camera="")
    assert expand("{camera}", p, 0) == Path("unknown")


def test_camera_spaces_become_underscores():
    p = _photo(camera="Canon EOS R5 Mark II")
    assert expand("{camera}", p, 0) == Path("Canon_EOS_R5_Mark_II")


def test_sequence_zero_padded_to_four_digits():
    p = _photo()
    assert expand("{sequence}", p, 0) == Path("0000")
    assert expand("{sequence}", p, 7) == Path("0007")
    assert expand("{sequence}", p, 1234) == Path("1234")
    assert expand("{sequence}", p, 9999) == Path("9999")


def test_sequence_above_9999_keeps_full_number():
    p = _photo()
    assert expand("{sequence}", p, 12345) == Path("12345")


def test_pattern_with_slashes_produces_relative_path_with_subdirs():
    p = _photo(dt=datetime(2024, 5, 31), camera="Canon")
    result = expand("{year}/{month}/{day}/{original}", p, 0)
    assert result == Path("2024/05/31/IMG_0042")
    assert not result.is_absolute()
    assert result.parts == ("2024", "05", "31", "IMG_0042")


def test_extension_not_included_in_output():
    p = _photo("IMG_0042.CR2")
    result = expand("{original}", p, 0)
    assert str(result) == "IMG_0042"
    assert result.suffix == ""


def test_original_uses_stem_not_full_filename():
    p = _photo("IMG_0042.jpeg")
    assert expand("{original}", p, 0) == Path("IMG_0042")


def test_empty_pattern_raises_value_error():
    with pytest.raises(ValueError):
        expand("", _photo(), 0)


def test_literal_text_without_tokens_passes_through():
    assert expand("just-a-name", _photo(), 0) == Path("just-a-name")


def test_zero_padded_single_digit_datetime_fields():
    p = _photo(dt=datetime(2024, 1, 5, 3, 7, 9))
    assert expand("{year}{month}{day}_{hour}{minute}{second}", p, 0) == Path("20240105_030709")


def test_unrecognised_token_left_literal_in_expand():
    p = _photo(dt=datetime(2024, 1, 1))
    result = expand("{year}/{bogus}", p, 0)
    assert result == Path("2024/{bogus}")


def test_validate_pattern_valid_returns_empty_list():
    assert validate_pattern("{year}/{original}") == []
    assert validate_pattern(
        "{year}{month}{day}_{hour}{minute}{second}_{camera}_{original}_{sequence}"
    ) == []
    assert validate_pattern("literal-text-no-tokens") == []


def test_validate_pattern_catches_unknown_token():
    errors = validate_pattern("{year}/{bad_token}")
    assert len(errors) == 1
    assert "bad_token" in errors[0]


def test_validate_pattern_catches_multiple_unknown_tokens():
    errors = validate_pattern("{foo}/{year}/{bar}/{baz}")
    assert len(errors) == 3
    joined = " ".join(errors)
    assert "foo" in joined and "bar" in joined and "baz" in joined


def test_validate_pattern_empty_string_is_invalid():
    errors = validate_pattern("")
    assert len(errors) == 1


def test_default_pattern_from_fr26_is_valid():
    default = "{year}/{month}-{day}/{year}{month}{day}_{hour}{minute}{second}_{original}"
    assert validate_pattern(default) == []
