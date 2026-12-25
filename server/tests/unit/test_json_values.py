# Copyright (c) 2026
import json

import pytest

from monori.common import (
    array_value,
    decode_json,
    integer_value,
    number_value,
    object_value,
    optional_string,
    string_value,
)


def test_object_value_rejects_non_objects() -> None:
    with pytest.raises(TypeError, match="Expected JSON object for snapshot"):
        object_value([1, 2], "snapshot")
    assert object_value({"a": 1}, "snapshot") == {"a": 1}


def test_array_value_rejects_non_arrays() -> None:
    with pytest.raises(TypeError, match="Expected JSON array for rows"):
        array_value({"a": 1}, "rows")
    assert array_value([1], "rows") == [1]


def test_string_value_rejects_non_strings() -> None:
    with pytest.raises(TypeError, match="Expected JSON string for token"):
        string_value(5, "token")
    assert string_value("tok", "token") == "tok"


def test_integer_value_rejects_booleans_and_non_numbers() -> None:
    boolean = True
    with pytest.raises(TypeError, match="Expected JSON integer for count"):
        integer_value(boolean, "count")
    with pytest.raises(TypeError, match="Expected JSON integer for count"):
        integer_value(1.5, "count")
    assert integer_value(7, "count") == 7


def test_number_value_rejects_booleans_and_non_numbers() -> None:
    boolean = False
    with pytest.raises(TypeError, match="Expected JSON number for amount"):
        number_value(boolean, "amount")
    with pytest.raises(TypeError, match="Expected JSON number for amount"):
        number_value("5", "amount")
    assert number_value(2, "amount") == 2
    assert number_value(0.5, "amount") == 0.5


def test_optional_string_returns_only_strings() -> None:
    assert optional_string("x") == "x"
    assert optional_string(3) is None


def test_decode_json_decodes_nested_documents() -> None:
    assert decode_json('{"a": [1, null, true]}') == {"a": [1, None, True]}
    assert decode_json(b'"hi"') == "hi"
    assert decode_json("[1,2]") == json.loads("[1,2]")
