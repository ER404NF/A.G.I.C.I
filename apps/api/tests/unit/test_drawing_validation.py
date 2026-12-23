"""Strict per-type drawing schemas (M7.82)."""

from __future__ import annotations

import pytest

from trading_platform.drawings.enums import DrawingType
from trading_platform.drawings.validation import (
    InvalidDrawingError,
    validate_anchors,
    validate_geometry_options,
    validate_price_basis,
    validate_scope,
    validate_style,
    validate_text,
    validate_visibility,
)

NS = "1768000000123456789"


def full(price: str = "10.5", time: str = NS) -> dict:  # type: ignore[type-arg]
    return {"time_ns": time, "price": price}


def test_anchor_counts_are_exact_for_every_tool() -> None:
    assert len(validate_anchors(DrawingType.TREND_LINE, [full("1"), full("2", "5")])) == 2
    for drawing_type, count in (
        (DrawingType.TREND_LINE, 2),
        (DrawingType.FIB_EXTENSION, 3),
        (DrawingType.HORIZONTAL_RAY, 1),
    ):
        with pytest.raises(InvalidDrawingError, match="exactly"):
            validate_anchors(drawing_type, [full("1", str(i)) for i in range(count + 1)])
        with pytest.raises(InvalidDrawingError, match="exactly"):
            validate_anchors(drawing_type, [full("1", str(i)) for i in range(count - 1)])
    with pytest.raises(InvalidDrawingError, match="exactly"):
        validate_anchors(DrawingType.TREND_LINE, "nope")


def test_axis_requirements() -> None:
    assert validate_anchors(DrawingType.HORIZONTAL_LINE, [{"price": "10"}])[0]["time_ns"] is None
    assert validate_anchors(DrawingType.VERTICAL_LINE, [{"time_ns": NS}])[0]["price"] is None
    with pytest.raises(InvalidDrawingError, match="price"):
        validate_anchors(DrawingType.HORIZONTAL_LINE, [{}])
    with pytest.raises(InvalidDrawingError, match="carry no time"):
        validate_anchors(DrawingType.HORIZONTAL_LINE, [full()])
    with pytest.raises(InvalidDrawingError, match="time_ns"):
        validate_anchors(DrawingType.VERTICAL_LINE, [{"price": "1"}])
    with pytest.raises(InvalidDrawingError, match="carry no price"):
        validate_anchors(DrawingType.VERTICAL_LINE, [full()])


@pytest.mark.parametrize(
    "bad",
    [
        {"time_ns": 1_768_000_000_123_456_789, "price": "1"},  # a JSON number loses digits
        {"time_ns": "-5", "price": "1"},
        {"time_ns": "9223372036854775808", "price": "1"},  # beyond int64
        {"time_ns": NS, "price": 10.5},  # a float, not an exact decimal string
        {"time_ns": NS, "price": "1e5"},
        {"time_ns": NS, "price": "NaN"},
        {"time_ns": NS, "price": "1" * 31},
        {"time_ns": NS, "price": "1", "pane_role": "VOLUME"},
        {"time_ns": NS, "price": "1", "snap_source": "MAGIC"},
        {"time_ns": NS, "price": "1", "snap_source_instance_id": "x"},  # FREE snap has no instance
        {"time_ns": NS, "price": "1", "pixels": 5},
    ],
)
def test_anchor_values_are_never_coerced(bad: dict) -> None:  # type: ignore[type-arg]
    with pytest.raises(InvalidDrawingError):
        validate_anchors(DrawingType.RECTANGLE, [bad, full("2", "9")])


def test_snap_provenance_is_kept_and_a_line_with_identical_anchors_is_rejected() -> None:
    anchor = {**full(), "snap_source": "INDICATOR", "snap_source_instance_id": "ema-1"}
    kept = validate_anchors(DrawingType.RECTANGLE, [anchor, full("3", "9")])[0]
    assert kept["snap_source"] == "INDICATOR" and kept["snap_source_instance_id"] == "ema-1"
    for drawing_type in (DrawingType.TREND_LINE, DrawingType.RAY, DrawingType.ARROW):
        with pytest.raises(InvalidDrawingError, match="identical"):
            validate_anchors(drawing_type, [full("10.50"), full("10.5")])
    # a rectangle may legitimately be degenerate, a fib may too: only lines need a direction
    validate_anchors(DrawingType.RECTANGLE, [full(), full()])


def test_style_is_presentation_only() -> None:
    assert validate_style({"color": "#ff0000", "line_width": 2, "line_style": "dashed"}) == {
        "color": "#ff0000",
        "line_width": 2,
        "line_style": "dashed",
    }
    for bad in (
        {"length": 5},
        {"color": 5},
        {"line_width": True},
        {"line_width": 11},
        {"line_style": "wavy"},
        {"font_size": 7},
        {"fill_opacity": 1.5},
        {"color": "not a colour!"},
        "x",
    ):
        with pytest.raises(InvalidDrawingError):
            validate_style(bad)


def test_visibility_policy() -> None:
    assert validate_visibility({}) == {
        "min_timeframe_seconds": None,
        "max_timeframe_seconds": None,
        "explicit_timeframes": None,
    }
    assert validate_visibility({"explicit_timeframes": [300, 60, 60]})["explicit_timeframes"] == [
        60,
        300,
    ]
    for bad in (
        {"min_timeframe_seconds": 600, "max_timeframe_seconds": 60},
        {"min_timeframe_seconds": 0},
        {"explicit_timeframes": []},
        {"explicit_timeframes": [1.5]},
        {"explicit_timeframes": [True]},
        {"other": 1},
    ):
        with pytest.raises(InvalidDrawingError):
            validate_visibility(bad)


def test_text_rules() -> None:
    assert validate_text(DrawingType.TEXT, "earnings\nAMC") == "earnings\nAMC"
    assert validate_text(DrawingType.HORIZONTAL_LINE, None) is None
    with pytest.raises(InvalidDrawingError, match="needs text"):
        validate_text(DrawingType.TEXT, None)
    with pytest.raises(InvalidDrawingError, match="needs text"):
        validate_text(DrawingType.TEXT, "   ")
    with pytest.raises(InvalidDrawingError, match="does not carry"):
        validate_text(DrawingType.RAY, "hi")
    with pytest.raises(InvalidDrawingError, match="control"):
        validate_text(DrawingType.TEXT, "a\x00b")
    # M7.102: 4000 characters, the same limit the editor and the import check use
    assert validate_text(DrawingType.TEXT, "x" * 4000) == "x" * 4000
    with pytest.raises(InvalidDrawingError, match="limited to 4000"):
        validate_text(DrawingType.TEXT, "x" * 4001)


LEVELS = [{"ratio": "0"}, {"ratio": "0.618", "visible": False}, {"ratio": "-0.5"}, {"ratio": "3"}]


def test_fibonacci_options() -> None:
    options = validate_geometry_options(DrawingType.FIB_RETRACEMENT, {"levels": LEVELS})
    assert options["calculation_mode"] == "AUTO" and options["reverse"] is False
    assert [level["ratio"] for level in options["levels"]] == ["0", "0.618", "-0.5", "3"]
    assert options["levels"][1]["visible"] is False and options["levels"][0]["line_width"] == 1
    extension = validate_geometry_options(DrawingType.FIB_EXTENSION, {"levels": LEVELS})
    assert extension["calculation_mode"] == "LINEAR"
    for bad in (
        {},  # levels are required
        {"levels": []},
        {"levels": [{"ratio": "0.5"}] * 25},
        {"levels": [{"ratio": 0.5}]},
        {"levels": [{"ratio": "5000"}]},
        {"levels": [{"ratio": "1", "line_width": 0}]},
        {"levels": [{"ratio": "1", "surprise": 1}]},
        {"levels": LEVELS, "calculation_mode": "SQRT"},
        {"levels": LEVELS, "reverse": "yes"},
        {"levels": LEVELS, "colour": "red"},
    ):
        with pytest.raises(InvalidDrawingError):
            validate_geometry_options(DrawingType.FIB_RETRACEMENT, bad)
    with pytest.raises(InvalidDrawingError, match="calculation_mode"):
        validate_geometry_options(
            DrawingType.FIB_EXTENSION, {"levels": LEVELS, "calculation_mode": "LOG"}
        )
    # duplicate ratios are legal
    validate_geometry_options(DrawingType.FIB_RETRACEMENT, {"levels": [{"ratio": "0.5"}] * 2})


def test_the_three_point_extension_has_no_reverse_option() -> None:  # M7 row 63, ADR-0098
    with pytest.raises(InvalidDrawingError, match="reverse"):
        validate_geometry_options(DrawingType.FIB_EXTENSION, {"levels": LEVELS, "reverse": True})
    # what earlier builds stored by default is accepted and dropped, so old drawings stay editable
    stored = validate_geometry_options(
        DrawingType.FIB_EXTENSION, {"levels": LEVELS, "reverse": False}
    )
    assert "reverse" not in stored
    assert "reverse" not in validate_geometry_options(DrawingType.FIB_EXTENSION, {"levels": LEVELS})


def test_line_and_plain_options() -> None:
    assert validate_geometry_options(DrawingType.TREND_LINE, {"extend_right": True}) == {
        "extend_right": True
    }
    for drawing_type in (DrawingType.RECTANGLE, DrawingType.ARROW, DrawingType.RAY):
        assert validate_geometry_options(drawing_type, {}) == {}
        with pytest.raises(InvalidDrawingError, match="does not take"):
            validate_geometry_options(drawing_type, {"extend_left": True})
    with pytest.raises(InvalidDrawingError, match="boolean"):
        validate_geometry_options(DrawingType.TREND_LINE, {"extend_left": 1})


def test_scope_and_basis() -> None:
    assert validate_scope("GLOBAL_SYMBOL", None, None)[1] is None
    assert validate_scope("LAYOUT_SYMBOL", "L1", None)[1] is None
    assert validate_scope("CHART", "L1", "slot-1")[1] == "slot-1"
    for args in (
        ("LAYOUT_SYMBOL", None, None),
        ("CHART", "L1", None),
        ("CHART", None, "s"),
        ("GLOBAL_SYMBOL", None, "s"),
        ("LAYOUT_SYMBOL", "L1", "s"),
        ("EVERYWHERE", None, None),
    ):
        with pytest.raises(InvalidDrawingError):
            validate_scope(*args)
    assert validate_price_basis("RAW") == "RAW"
    assert validate_price_basis("ADJUSTED:SPLIT_DIVIDEND") == "ADJUSTED:SPLIT_DIVIDEND"
    for bad in ("raw", "ADJUSTED", "ADJUSTED:x y", 5):
        with pytest.raises(InvalidDrawingError):
            validate_price_basis(bad)
