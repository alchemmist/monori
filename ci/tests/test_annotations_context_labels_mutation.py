# Copyright (c) 2026
"""Guard the contextual labels and range messages of SourceAnnotation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from monori.ci.lib.annotations import AnnotationLevel, SourceAnnotation

if TYPE_CHECKING:
    from monori.common import JsonValue

MINIMAL_PAYLOAD: dict[str, JsonValue] = {
    "path": "a.py",
    "startLine": 1,
    "endLine": 1,
    "message": "boom",
    "level": "failure",
    "title": None,
    "startColumn": None,
    "endColumn": None,
}


def payload(**overrides: JsonValue) -> dict[str, JsonValue]:
    """Build a valid source-annotation payload with optional field overrides."""
    data: dict[str, JsonValue] = dict(MINIMAL_PAYLOAD)
    data.update(overrides)
    return data


def test_from_json_preserves_every_field_in_positional_order() -> None:
    """Bind each deserialized field to its own position so swaps and drops fail."""
    annotation = SourceAnnotation.from_json(
        payload(startLine=2, endLine=5, message="hi", level="warning", title="t")
    )
    assert annotation == SourceAnnotation(
        "a.py", 2, 5, "hi", AnnotationLevel.WARNING, "t", None, None
    )


def test_from_json_reads_both_column_keys() -> None:
    """Read startColumn and endColumn into their own attributes."""
    annotation = SourceAnnotation.from_json(payload(startColumn=3, endColumn=9))
    assert annotation == SourceAnnotation("a.py", 1, 1, "boom", AnnotationLevel.FAILURE, None, 3, 9)


def test_from_json_requires_an_object() -> None:
    """Name the source annotation context when the payload is not an object."""
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(["not", "an", "object"])
    assert str(caught.value) == "Expected JSON object for source annotation"


def test_from_json_names_the_string_contexts() -> None:
    """Report the path and message contexts when those fields are not strings."""
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(path=7))
    assert str(caught.value) == "Expected JSON string for annotation path"
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(message=None))
    assert str(caught.value) == "Expected JSON string for annotation message"


def test_from_json_names_the_integer_contexts() -> None:
    """Report the start and end line contexts when those fields are not integers."""
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(startLine="1"))
    assert str(caught.value) == "Expected JSON integer for annotation start line"
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(endLine=1.5))
    assert str(caught.value) == "Expected JSON integer for annotation end line"


def test_from_json_names_the_level_context() -> None:
    """Report the annotation level context when the level is not a string."""
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(level=1))
    assert str(caught.value) == "Expected JSON string for annotation level"


def test_from_json_names_the_column_contexts() -> None:
    """Report the column contexts when a provided column is not an integer."""
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(startColumn="3"))
    assert str(caught.value) == "Expected JSON integer for annotation start column"
    with pytest.raises(TypeError) as caught:
        SourceAnnotation.from_json(payload(endColumn="9"))
    assert str(caught.value) == "Expected JSON integer for annotation end column"


def test_post_init_reports_the_line_range_message() -> None:
    """State the exact line-range contract when a line range is invalid."""
    with pytest.raises(ValueError, match="line range") as caught:
        SourceAnnotation("a.py", 0, 1, "m")
    assert str(caught.value) == "Annotation line range must be positive and ordered"


def test_post_init_reports_the_together_message() -> None:
    """State the exact column-pairing contract when only one column is given."""
    with pytest.raises(ValueError, match="provided together") as caught:
        SourceAnnotation("a.py", 1, 1, "m", start_column=1, end_column=None)
    assert str(caught.value) == "Annotation columns must be provided together"


def test_post_init_reports_the_source_line_message() -> None:
    """State the exact single-line contract when columns span or invert."""
    with pytest.raises(ValueError, match="positive ordered") as caught:
        SourceAnnotation("a.py", 1, 2, "m", start_column=1, end_column=1)
    assert str(caught.value) == "Annotation columns require one positive ordered source line"
