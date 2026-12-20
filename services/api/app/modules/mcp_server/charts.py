"""Server-rendered MCP charts in the Sayvors visual language.

Charts are deterministic, validated, and rendered to PNG with Pillow. The
model only supplies a declarative chart request; it can never inject HTML,
CSS, JavaScript, fonts or external URLs. Every output uses the same neutral
white card, deep-violet/magenta/coral palette, clear typography and
source/as-of footer.
"""
from __future__ import annotations

import io
import math
import re
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1200
HEIGHT = 750
_SCALE = 2
_CW = WIDTH * _SCALE
_CH = HEIGHT * _SCALE

MAX_LABELS = 500
MAX_SERIES = 12
MAX_CATEGORIES = 25
MAX_POINTS = 500
MAX_HEAT_ROWS = 30
MAX_HEAT_COLS = 20
MAX_PIE_SLICES = 6
RENDER_CONCURRENCY = 4
_RENDER_SEMAPHORE = threading.BoundedSemaphore(RENDER_CONCURRENCY)

CHART_TYPES = frozenset(
    {"auto", "line", "bar", "stacked_bar", "area", "scatter", "pie", "donut", "heatmap", "kpi"}
)

# Sayvors brand palette. Semantic colors are reserved for meaning; charts use
# a restrained sequence so multiple series stay legible without rainbow noise.
INK = "#14101F"
MUTED = "#6B6578"
FAINT = "#9A94A8"
BORDER = "#E9E5F2"
GRID = "#EEEAF6"
SURFACE = "#FCFBFE"
PAGE = "#FFFFFF"
PRIMARY = "#3D1D6E"
MAGENTA = "#B0338A"
CORAL = "#FF4F6E"
GOOD = "#1F7A53"
WARN = "#B45309"
BAD = "#B42318"
PALETTE = (
    PRIMARY,
    MAGENTA,
    CORAL,
    "#2F7D7B",
    "#C58B2A",
    "#5B6FC9",
    "#8A5A44",
    "#4F6478",
    "#7A4E9C",
    "#B06A57",
    "#3D7A66",
    "#936C2A",
)
_FONT_DIR = Path(__file__).resolve().parents[2] / "assets" / "fonts"
_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
_FONT_LOCK = threading.Lock()


class ChartError(ValueError):
    """A user/model-fixable chart request problem."""


@dataclass
class ChartSeries:
    name: str
    values: list[float | None]


@dataclass
class ChartPoint:
    x: float
    y: float
    label: str | None = None
    series: str | None = None


@dataclass
class ChartData:
    labels: list[str]
    series: list[ChartSeries]
    chart_type: str
    title: str
    subtitle: str | None = None
    unit: str | None = None
    source: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    points: list[ChartPoint] = field(default_factory=list)
    matrix: list[list[float | None]] = field(default_factory=list)
    row_labels: list[str] = field(default_factory=list)
    col_labels: list[str] = field(default_factory=list)


def _clean_text(value: Any, limit: int, *, default: str = "") -> str:
    text = "" if value is None else str(value)
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        text = default
    if len(text) > limit:
        text = text[: max(0, limit - 1)].rstrip() + "…"
    return text


def _font(size: int, bold: bool = False):
    key = (size, bold)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    path = _FONT_DIR / name
    try:
        font = ImageFont.truetype(str(path), size=size)
    except Exception:  # noqa: BLE001 - never fail a chart on a missing font
        font = ImageFont.load_default(size=size)
    with _FONT_LOCK:
        _FONT_CACHE[key] = font
    return font


def _num(value: Any, *, field_name: str, allow_none: bool = True) -> float | None:
    if value is None:
        if allow_none:
            return None
        raise ChartError(f"{field_name} cannot be null.")
    if isinstance(value, bool):
        raise ChartError(f"{field_name} must be a number.")
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            if allow_none:
                return None
            raise ChartError(f"{field_name} cannot be empty.")
        try:
            number = float(text)
        except ValueError as exc:
            raise ChartError(f"{field_name} must be a number.") from exc
    else:
        raise ChartError(f"{field_name} must be a number.")
    if not math.isfinite(number):
        raise ChartError(f"{field_name} must be a finite number.")
    return number


def _parse_series(
    labels: list[Any],
    raw_series: list[Any],
    *,
    max_series: int = MAX_SERIES,
) -> tuple[list[str], list[ChartSeries]]:
    clean_labels = [_clean_text(label, 80) for label in labels]
    if not clean_labels:
        raise ChartError("Chart data needs at least one label/category.")
    if len(clean_labels) > MAX_LABELS:
        raise ChartError(f"Too many data points ({len(clean_labels)}); maximum is {MAX_LABELS}.")
    if not isinstance(raw_series, list) or not raw_series:
        raise ChartError("Provide at least one data series.")
    if len(raw_series) > max_series:
        raise ChartError(f"Too many series ({len(raw_series)}); maximum is {max_series}.")
    series: list[ChartSeries] = []
    for index, entry in enumerate(raw_series):
        if isinstance(entry, dict):
            name = _clean_text(entry.get("name"), 60, default=f"Series {index + 1}")
            values_raw = entry.get("values", entry.get("data"))
        else:
            name = f"Series {index + 1}"
            values_raw = entry
        if not isinstance(values_raw, list):
            raise ChartError(f"Series '{name}' needs a values list.")
        if len(values_raw) != len(clean_labels):
            raise ChartError(
                f"Series '{name}' has {len(values_raw)} values for {len(clean_labels)} labels."
            )
        values = [
            _num(item, field_name=f"Series '{name}' value") for item in values_raw
        ]
        series.append(ChartSeries(name=name, values=values))
    if not any(value is not None for item in series for value in item.values):
        raise ChartError("All chart values are empty.")
    return clean_labels, series


def parse_chart_data(
    *,
    chart_type: str = "auto",
    title: str | None = None,
    subtitle: str | None = None,
    data: dict[str, Any] | None = None,
    unit: str | None = None,
    source: str | None = None,
    options: dict[str, Any] | None = None,
    default_type: str | None = None,
) -> ChartData:
    """Validate model/dataset data into a safe ChartData object."""
    req_type = str(chart_type or "auto").strip().lower()
    if req_type not in CHART_TYPES:
        raise ChartError(
            "chart_type must be one of: " + ", ".join(sorted(CHART_TYPES - {"auto"})) + " or auto."
        )
    if not isinstance(data, dict):
        raise ChartError("Provide a curated dataset name or a data object.")
    clean_title = _clean_text(title, 120, default="Sayvors chart")
    clean_subtitle = _clean_text(subtitle, 180) or None
    clean_unit = _clean_text(unit, 16) or None
    clean_source = _clean_text(source, 120) or None
    opts = options if isinstance(options, dict) else {}
    if not isinstance(options, dict) and options is not None:
        raise ChartError("options must be an object.")
    # Only keep known option keys/types so model input cannot smuggle markup.
    safe_opts: dict[str, Any] = {}
    for key in ("horizontal", "sort", "show_values", "zero_baseline", "good_low"):
        if key in opts:
            safe_opts[key] = opts[key]
    if "max_categories" in opts:
        safe_opts["max_categories"] = opts["max_categories"]
    raw_colors = opts.get("colors")
    if isinstance(raw_colors, list) and raw_colors:
        valid_colors = [
            str(color) for color in raw_colors[:MATCHING_COLOR_CAP]
            if isinstance(color, str) and _HEX_COLOR_RE.fullmatch(color)
        ]
        if valid_colors:
            safe_opts["colors"] = valid_colors

    points: list[ChartPoint] = []
    matrix: list[list[float | None]] = []
    row_labels: list[str] = []
    col_labels: list[str] = []
    labels: list[str] = []
    series: list[ChartSeries] = []

    if isinstance(data.get("points"), list):
        raw_points = data["points"]
        if not raw_points:
            raise ChartError("points cannot be empty.")
        if len(raw_points) > MAX_POINTS:
            raise ChartError(f"Too many scatter points; maximum is {MAX_POINTS}.")
        for item in raw_points:
            if not isinstance(item, dict):
                raise ChartError("Each scatter point must be an object with x and y.")
            points.append(
                ChartPoint(
                    x=float(_num(item.get("x"), field_name="Point x", allow_none=False)),
                    y=float(_num(item.get("y"), field_name="Point y", allow_none=False)),
                    label=_clean_text(item.get("label"), 60) or None,
                    series=_clean_text(item.get("series"), 40) or None,
                )
            )
        req_type = "scatter" if req_type == "auto" else req_type
        if req_type != "scatter":
            raise ChartError("The points data shape is only valid for scatter charts.")
    elif isinstance(data.get("matrix"), list):
        raw_matrix = data["matrix"]
        if not raw_matrix or not all(isinstance(row, list) for row in raw_matrix):
            raise ChartError("matrix must be a non-empty list of rows.")
        if len(raw_matrix) > MAX_HEAT_ROWS:
            raise ChartError(f"Heatmap has too many rows (max {MAX_HEAT_ROWS}).")
        width = max(len(row) for row in raw_matrix)
        if width == 0 or width > MAX_HEAT_COLS:
            raise ChartError(f"Heatmap needs 1-{MAX_HEAT_COLS} columns.")
        for row in raw_matrix:
            if len(row) != width:
                raise ChartError("Heatmap matrix rows must all have the same length.")
            matrix.append(
                [_num(cell, field_name="Heatmap cell") for cell in row]
            )
        raw_rows = data.get("row_labels")
        raw_cols = data.get("col_labels")
        row_labels = [
            _clean_text(item, 40) for item in (raw_rows if isinstance(raw_rows, list) else [])
        ]
        col_labels = [
            _clean_text(item, 40) for item in (raw_cols if isinstance(raw_cols, list) else [])
        ]
        row_labels = row_labels[: len(matrix)] + [
            f"Row {i + 1}" for i in range(len(row_labels[: len(matrix)]), len(matrix))
        ]
        col_labels = col_labels[:width] + [
            f"{i + 1}" for i in range(len(col_labels[:width]), width)
        ]
        req_type = "heatmap" if req_type == "auto" else req_type
        if req_type != "heatmap":
            raise ChartError("The matrix data shape is only valid for heatmap charts.")
    elif isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
        columns = data["columns"]
        rows = data["rows"]
        if len(columns) < 2 or not all(isinstance(col, str) for col in columns):
            raise ChartError("columns must start with a label column and at least one value column.")
        if not rows:
            raise ChartError("rows cannot be empty.")
        if len(rows) > MAX_LABELS:
            raise ChartError(f"Too many rows ({len(rows)}); maximum is {MAX_LABELS}.")
        labels = []
        series_values: list[list[float | None]] = [[] for _ in range(len(columns) - 1)]
        for row in rows:
            if not isinstance(row, list) or len(row) != len(columns):
                raise ChartError("Each row must match the columns list length.")
            labels.append(_clean_text(row[0], 80))
            for offset, raw in enumerate(row[1:]):
                series_values[offset].append(
                    _num(raw, field_name=f"Column '{columns[offset + 1]}' value")
                )
        series = [
            ChartSeries(name=_clean_text(columns[i + 1], 60), values=series_values[i])
            for i in range(len(series_values))
        ]
    else:
        if not isinstance(data.get("labels"), list):
            raise ChartError("data.labels is required (or use columns/rows, points, or matrix).")
        labels, series = _parse_series(data["labels"], data.get("series"))

    if req_type == "auto":
        req_type = _resolve_chart_type(default_type, labels, series, points, matrix)
        if req_type is None:
            req_type = "bar"
    _validate_for_type(
        req_type, labels, series, points, matrix, row_labels, col_labels, safe_opts
    )
    return ChartData(
        labels=labels,
        series=series,
        chart_type=req_type,
        title=clean_title,
        subtitle=clean_subtitle,
        unit=clean_unit,
        source=clean_source,
        options=safe_opts,
        points=points,
        matrix=matrix,
        row_labels=row_labels,
        col_labels=col_labels,
    )


def _resolve_chart_type(
    default_type: str | None,
    labels: list[str],
    series: list[ChartSeries],
    points: list[ChartPoint],
    matrix: list[list[float | None]],
) -> str | None:
    if default_type and default_type in CHART_TYPES - {"auto"}:
        return default_type
    if matrix:
        return "heatmap"
    if points:
        return "scatter"
    if not series:
        return "bar"
    if len(series) == 1 and len(labels) == 1:
        return "kpi"
    time_like = bool(labels) and all(
        _TIME_LABEL_RE.match(label) for label in labels[: min(12, len(labels))]
    )
    if time_like or len(labels) > 8:
        return "line"
    return "bar"


_TIME_LABEL_RE = re.compile(
    r"^(?:\d{4}-\d{2}(?:-\d{2})?|\d{2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}|"
    r"[A-Za-z]{3,9}\s+\d{1,2}|\d{1,2}\s+[A-Za-z]{3,9}|Q[1-4]\s+\d{4})$"
)
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
MATCHING_COLOR_CAP = 12


def _validate_for_type(
    chart_type: str,
    labels: list[str],
    series: list[ChartSeries],
    points: list[ChartPoint],
    matrix: list[list[float | None]],
    row_labels: list[str],
    col_labels: list[str],
    options: dict[str, Any],
) -> None:
    if chart_type == "scatter":
        if not points:
            raise ChartError("Scatter charts require data.points with x and y values.")
        return
    if chart_type == "heatmap":
        if not matrix:
            raise ChartError("Heatmap charts require a data.matrix grid.")
        return
    if not series:
        raise ChartError("This chart type requires at least one data series.")
    if chart_type == "kpi":
        values = [v for item in series for v in item.values if v is not None]
        if len(values) != 1:
            raise ChartError("KPI charts require exactly one numeric value.")
        return
    if chart_type in ("pie", "donut"):
        if len(series) != 1:
            raise ChartError("Pie/donut charts require exactly one data series.")
        if len(labels) > 60:
            raise ChartError("Pie/donut charts support at most 60 categories.")
        values = [v for v in series[0].values if v is not None]
        if any(v < 0 for v in values) or sum(values) <= 0:
            raise ChartError("Pie/donut values must be non-negative and sum above zero.")
        return
    if chart_type in ("bar", "stacked_bar"):
        if len(labels) > MAX_CATEGORIES:
            raise ChartError(
                f"Bar charts support at most {MAX_CATEGORIES} categories; "
                "filter or aggregate first."
            )
        if chart_type == "stacked_bar":
            for item in series:
                if any(v is not None and v < 0 for v in item.values):
                    raise ChartError("stacked_bar does not support negative values; use bar.")
    if chart_type == "area" and len(series) > 1:
        # Area charts render a line for each series; keep the request valid.
        pass
    if options.get("sort") not in (None, "asc", "desc"):
        raise ChartError("options.sort must be asc, desc or omitted.")


def _fmt_number(value: float | None, *, compact: bool = False, unit: str | None = None) -> str:
    if value is None:
        return "–"
    if abs(value) < 1e-9:
        value = 0.0
    if compact:
        magnitude = abs(value)
        if magnitude >= 1_000_000_000:
            text = f"{value / 1_000_000_000:.1f}B"
        elif magnitude >= 1_000_000:
            text = f"{value / 1_000_000:.1f}M"
        elif magnitude >= 10_000:
            text = f"{value / 1_000:.1f}K"
        elif magnitude >= 100:
            text = f"{value:,.0f}"
        elif float(value).is_integer():
            text = f"{int(value):,}"
        else:
            text = f"{value:,.1f}"
        text = text.replace(".0K", "K").replace(".0M", "M").replace(".0B", "B")
    else:
        if float(value).is_integer():
            text = f"{int(value):,}"
        else:
            text = f"{value:,.2f}".rstrip("0").rstrip(".")
    if unit == "%":
        return f"{text}%"
    if unit:
        return f"{text}"
    return text


def _text_width(draw: ImageDraw.ImageDraw, text: str, font) -> float:
    try:
        return float(font.getlength(text))
    except Exception:  # noqa: BLE001
        box = draw.textbbox((0, 0), text, font=font)
        return float(box[2] - box[0])


def _truncate(draw: ImageDraw.ImageDraw, text: str, font, max_width: float) -> str:
    if max_width <= 0:
        return ""
    if _text_width(draw, text, font) <= max_width:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if _text_width(draw, text[:mid].rstrip() + ellipsis, font) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis


def _blend(hex_color: str, other: str, t: float) -> tuple[int, int, int]:
    """Blend hex_color toward other by t (0 keeps hex_color, 1 is other)."""
    def rgb(value: str) -> tuple[int, int, int]:
        value = value.lstrip("#")
        return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    a = rgb(hex_color)
    b = rgb(other)
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _nice_ticks(vmin: float, vmax: float, target: int = 5) -> list[float]:
    if vmin == vmax:
        delta = abs(vmin) * 0.1 or 1.0
        vmin -= delta
        vmax += delta
    span = vmax - vmin
    raw_step = span / max(1, target)
    exponent = math.floor(math.log10(raw_step)) if raw_step > 0 else 0
    fraction = raw_step / (10 ** exponent) if raw_step > 0 else 1
    if fraction <= 1:
        nice_fraction = 1.0
    elif fraction <= 2:
        nice_fraction = 2.0
    elif fraction <= 5:
        nice_fraction = 5.0
    else:
        nice_fraction = 10.0
    step = nice_fraction * (10 ** exponent)
    start = math.floor(vmin / step) * step
    end = math.ceil(vmax / step) * step
    ticks: list[float] = []
    value = start
    guard = 0
    while value <= end + step * 0.5 and guard < 50:
        tick = round(value, 10)
        if abs(tick) < step / 1000:
            tick = 0.0
        ticks.append(tick)
        value += step
        guard += 1
    return ticks


def _clip_text(text: str, limit: int = 80) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _draw_header(draw: ImageDraw.ImageDraw, data: ChartData, as_of: str):
    title_font = _font(46, bold=True)
    subtitle_font = _font(26)
    brand_font = _font(22, bold=True)
    tag_font = _font(18)
    draw.text((120, 92), _truncate(draw, data.title, title_font, 1860), font=title_font, fill=INK)
    if data.subtitle:
        draw.text(
            (120, 158),
            _truncate(draw, data.subtitle, subtitle_font, 1900),
            font=subtitle_font,
            fill=MUTED,
        )
    draw.text((2280, 92), "SAYVORS", font=brand_font, fill=PRIMARY, anchor="ra")
    draw.text((2280, 126), "MCP VISUAL", font=tag_font, fill=FAINT, anchor="ra")
    # Small brand accent mark: no gradients, one solid brand bar.
    draw.rounded_rectangle((120, 52, 204, 62), radius=5, fill=CORAL)
    # Date chip in the header's right side below the brand label.
    chip_text = f"As of {as_of}"
    chip_font = _font(18)
    chip_w = _text_width(draw, chip_text, chip_font) + 30
    x1 = 2280
    x0 = x1 - chip_w
    draw.rounded_rectangle((x0, 164, x1, 200), radius=18, fill="#F5F2FA")
    draw.text(((x0 + x1) / 2, 182), chip_text, font=chip_font, fill=MUTED, anchor="mm")


def _draw_footer(draw: ImageDraw.ImageDraw, data: ChartData, as_of: str):
    footer_font = _font(20)
    brand_font = _font(20, bold=True)
    draw.line((120, 1400, 2280, 1400), fill=BORDER, width=2)
    source = data.source or "Sayvors workspace data"
    left = f"Source: {source}  ·  As of {as_of} UTC"
    if data.unit:
        left += f"  ·  Unit: {data.unit}"
    draw.text(
        (120, 1424),
        _truncate(draw, left, footer_font, 1560),
        font=footer_font,
        fill=MUTED,
    )
    draw.text((2280, 1424), "sayvors.com", font=brand_font, fill=FAINT, anchor="ra")


def _draw_legend(
    draw: ImageDraw.ImageDraw,
    items: list[tuple[str, str]],
    *,
    y: int = 212,
    x0: int = 120,
    x1: int = 2280,
) -> None:
    font = _font(22)
    if not items:
        return
    cursor = x0
    for name, color in items:
        label = _truncate(draw, name, font, 360)
        needed = 30 + _text_width(draw, label, font) + 34
        if cursor + needed > x1 and cursor > x0:
            cursor = x0
            y += 34
        draw.rounded_rectangle((cursor, y + 6, cursor + 18, y + 24), radius=5, fill=color)
        draw.text((cursor + 28, y + 2), label, font=font, fill=MUTED)
        cursor += needed


def _card(draw: ImageDraw.ImageDraw, top: int = 236, bottom: int = 1378):
    draw.rounded_rectangle(
        (104, top, 2296, bottom),
        radius=30,
        fill=SURFACE,
        outline=BORDER,
        width=2,
    )


def _select_labels(labels: list[str], max_ticks: int = 8) -> set[int]:
    n = len(labels)
    if n <= max_ticks:
        return set(range(n))
    step = max(1, math.ceil((n - 1) / max(1, max_ticks - 1)))
    chosen = {0, n - 1}
    for index in range(0, n, step):
        chosen.add(index)
    return chosen


def _render_axes_chart(
    draw: ImageDraw.ImageDraw,
    data: ChartData,
    colors: list[str],
) -> None:
    chart_type = data.chart_type
    labels = data.labels
    series = data.series
    unit = data.unit
    plot_left, plot_right = 280, 2210
    plot_top, plot_bottom = 310, 1244
    if chart_type == "bar" and (
        data.options.get("horizontal")
        or bool(data.options.get("sort"))
        or len(labels) > 8
    ):
        _render_horizontal_bar(draw, data, colors)
        return

    values = [v for item in series for v in item.values if v is not None]
    data_min = min(values)
    data_max = max(values)
    if chart_type == "stacked_bar":
        stacked_totals = [
            sum(item.values[i] or 0 for item in series) for i in range(len(labels))
        ]
        data_max = max(stacked_totals + [0.0])
        data_min = 0.0
    elif chart_type in ("bar", "area") or data.options.get("zero_baseline"):
        data_min = min(0.0, data_min)
        data_max = max(0.0, data_max)
    if data_min == data_max:
        data_max = data_min + (abs(data_min) if data_min else 1.0)
    ticks = _nice_ticks(data_min, data_max, 5)
    tick_min, tick_max = ticks[0], ticks[-1]
    span = tick_max - tick_min or 1.0

    def y_of(value: float) -> float:
        return plot_bottom - ((value - tick_min) / span) * (plot_bottom - plot_top)

    # Gridlines + y-axis labels.
    tick_font = _font(20)
    for tick in ticks:
        y = y_of(tick)
        draw.line((plot_left, y, plot_right, y), fill=GRID, width=2)
        draw.text(
            (plot_left - 22, y),
            _fmt_number(tick, compact=True, unit=unit),
            font=tick_font,
            fill=MUTED,
            anchor="rm",
        )
    if tick_min < 0 < tick_max:
        y_zero = y_of(0)
        draw.line((plot_left, y_zero, plot_right, y_zero), fill="#BDB7CB", width=3)
    else:
        baseline_y = y_of(max(tick_min, min(tick_max, 0.0)))
        draw.line((plot_left, baseline_y, plot_right, baseline_y), fill="#CFCADB", width=3)

    n = len(labels)
    slot = (plot_right - plot_left) / max(1, n)
    x_label_font = _font(20)
    tick_indices = _select_labels(labels, 8)

    if chart_type in ("line", "area"):
        for s_idx, item in enumerate(series):
            color = colors[s_idx % len(colors)]
            points: list[tuple[float, float] | None] = []
            for idx, value in enumerate(item.values):
                if value is None:
                    points.append(None)
                else:
                    x = plot_left + slot * (idx + 0.5)
                    points.append((x, y_of(value)))
            if chart_type == "area" and len(series) == 1:
                valid = [(i, p) for i, p in enumerate(points) if p is not None]
                if len(valid) >= 2:
                    polygon = [(valid[0][1][0], y_of(max(0.0, tick_min)))]
                    polygon.extend(p for _, p in valid)
                    polygon.append((valid[-1][1][0], y_of(max(0.0, tick_min))))
                    draw.polygon(polygon, fill=_blend(color, "#FFFFFF", 0.80))
            run: list[tuple[float, float]] = []
            for point in points + [None]:
                if point is None:
                    if len(run) >= 2:
                        draw.line(run, fill=color, width=6, joint="curve")
                    elif len(run) == 1:
                        x, y = run[0]
                        draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=color)
                    run = []
                else:
                    run.append(point)
            if n <= 40:
                for point in points:
                    if point is None:
                        continue
                    x, y = point
                    draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill="#FFFFFF", outline=color, width=4)
    elif chart_type == "bar":
        group_width = slot * 0.72
        bar_width = max(3.0, group_width / max(1, len(series)) * 0.9)
        gap = max(1.0, group_width - bar_width * len(series)) / max(1, len(series) + 1)
        y_zero = y_of(0.0)
        for idx in range(n):
            group_start = plot_left + slot * idx + (slot - group_width) / 2
            for s_idx, item in enumerate(series):
                value = item.values[idx]
                if value is None:
                    continue
                x0 = group_start + gap * (s_idx + 1) + bar_width * s_idx
                x1 = x0 + bar_width
                y_value = y_of(value)
                top, bottom = min(y_zero, y_value), max(y_zero, y_value)
                color = colors[s_idx % len(colors)]
                if bottom - top < 1:
                    bottom = top + 1
                radius = min(8, max(2, int(bar_width / 3)))
                draw.rounded_rectangle((x0, top, x1, bottom), radius=radius, fill=color)
                if data.options.get("show_values") and n <= 14:
                    label = _fmt_number(value, compact=True, unit=unit)
                    draw.text(
                        ((x0 + x1) / 2, top - 10 if value >= 0 else bottom + 10),
                        label,
                        font=_font(18),
                        fill=MUTED,
                        anchor="mb" if value >= 0 else "mt",
                    )
    elif chart_type == "stacked_bar":
        y_zero = y_of(0.0)
        bar_width = slot * 0.62
        for idx in range(n):
            x0 = plot_left + slot * idx + (slot - bar_width) / 2
            x1 = x0 + bar_width
            positive_base = 0.0
            for s_idx, item in enumerate(series):
                value = item.values[idx]
                if value is None or value <= 0:
                    continue
                color = colors[s_idx % len(colors)]
                y_bottom = y_of(positive_base)
                y_top = y_of(positive_base + value)
                draw.rectangle((x0, y_top, x1, y_bottom), fill=color)
                positive_base += value
        draw.line((plot_left, y_zero, plot_right, y_zero), fill="#CFCADB", width=3)
    elif chart_type == "scatter":
        return  # handled elsewhere

    # X-axis labels.
    for idx in sorted(tick_indices):
        x = plot_left + slot * (idx + 0.5)
        text = _truncate(draw, labels[idx], x_label_font, max(80, slot * 1.6))
        draw.text((x, plot_bottom + 28), text, font=x_label_font, fill=MUTED, anchor="ma")
    draw.line((plot_left, plot_bottom, plot_right, plot_bottom), fill="#CFCADB", width=3)
    if data.unit:
        draw.text((plot_left, plot_top - 46), data.unit, font=_font(20), fill=FAINT)


def _render_horizontal_bar(
    draw: ImageDraw.ImageDraw,
    data: ChartData,
    colors: list[str],
) -> None:
    labels = list(data.labels)
    series = list(data.series)
    # Horizontal bars compare one series per label cleanly. Multiple series
    # become grouped rows with small bars.
    if data.options.get("sort") in ("asc", "desc"):
        order = sorted(
            range(len(labels)),
            key=lambda i: sum((s.values[i] or 0) for s in series),
            reverse=data.options.get("sort") == "desc",
        )
        labels = [labels[i] for i in order]
        series = [
            ChartSeries(name=s.name, values=[s.values[i] for i in order]) for s in series
        ]
    max_rows = 25
    if len(labels) > max_rows:
        labels = labels[:max_rows]
        series = [
            ChartSeries(name=s.name, values=s.values[:max_rows]) for s in series
        ]
    values = [v for item in series for v in item.values if v is not None]
    data_min = min(0.0, min(values))
    data_max = max(0.0, max(values))
    ticks = _nice_ticks(data_min, data_max, 5)
    tick_min, tick_max = ticks[0], ticks[-1]
    span = tick_max - tick_min or 1.0
    plot_left, plot_right = 520, 2190
    plot_top, plot_bottom = 320, 1300
    row_h = (plot_bottom - plot_top) / max(1, len(labels))
    max_label_width = 360
    label_font = _font(22)
    for tick in ticks:
        x = plot_left + ((tick - tick_min) / span) * (plot_right - plot_left)
        draw.line((x, plot_top, x, plot_bottom), fill=GRID, width=2)
        draw.text(
            (x, plot_bottom + 24),
            _fmt_number(tick, compact=True, unit=data.unit),
            font=_font(20),
            fill=MUTED,
            anchor="ma",
        )
    x_zero = plot_left + ((0 - tick_min) / span) * (plot_right - plot_left)
    draw.line((x_zero, plot_top, x_zero, plot_bottom), fill="#CFCADB", width=3)
    n_series = max(1, len(series))
    bar_slot = row_h * 0.62
    each = bar_slot / n_series
    for idx, label in enumerate(labels):
        center_y = plot_top + row_h * (idx + 0.5)
        draw.text(
            (plot_left - 28, center_y),
            _truncate(draw, label, label_font, max_label_width),
            font=label_font,
            fill=INK,
            anchor="rm",
        )
        for s_idx, item in enumerate(series):
            value = item.values[idx]
            if value is None:
                continue
            y0 = center_y - bar_slot / 2 + each * s_idx + 2
            y1 = y0 + max(2.0, each - 4)
            x_value = plot_left + ((value - tick_min) / span) * (plot_right - plot_left)
            left, right = min(x_zero, x_value), max(x_zero, x_value)
            if right - left < 1:
                right = left + 1
            color = colors[s_idx % len(colors)]
            draw.rounded_rectangle((left, y0, right, y1), radius=6, fill=color)
            if data.options.get("show_values") or len(labels) <= 12:
                draw.text(
                    (right + 14 if value >= 0 else left - 14, (y0 + y1) / 2),
                    _fmt_number(value, compact=True, unit=data.unit),
                    font=_font(19),
                    fill=MUTED,
                    anchor="lm" if value >= 0 else "rm",
                )
    draw.line((plot_left, plot_bottom, plot_right, plot_bottom), fill="#CFCADB", width=3)


def _render_scatter(draw: ImageDraw.ImageDraw, data: ChartData, colors: list[str]) -> None:
    points = data.points
    xs = [p.x for p in points]
    ys = [p.y for p in points]
    x_ticks = _nice_ticks(min(xs), max(xs), 6)
    y_ticks = _nice_ticks(min(ys), max(ys), 5)
    x_min, x_max = x_ticks[0], x_ticks[-1]
    y_min, y_max = y_ticks[0], y_ticks[-1]
    x_span = x_max - x_min or 1.0
    y_span = y_max - y_min or 1.0
    plot_left, plot_right = 280, 2210
    plot_top, plot_bottom = 310, 1244
    tick_font = _font(20)
    for tick in y_ticks:
        y = plot_bottom - ((tick - y_min) / y_span) * (plot_bottom - plot_top)
        draw.line((plot_left, y, plot_right, y), fill=GRID, width=2)
        draw.text(
            (plot_left - 22, y),
            _fmt_number(tick, compact=True, unit=data.unit),
            font=tick_font,
            fill=MUTED,
            anchor="rm",
        )
    for tick in x_ticks:
        x = plot_left + ((tick - x_min) / x_span) * (plot_right - plot_left)
        draw.line((x, plot_top, x, plot_bottom), fill=GRID, width=2)
        draw.text(
            (x, plot_bottom + 26),
            _fmt_number(tick, compact=True),
            font=tick_font,
            fill=MUTED,
            anchor="ma",
        )
    group_names: list[str] = []
    for point in points:
        name = point.series or "Points"
        if name not in group_names:
            group_names.append(name)
    for point in points:
        color = colors[group_names.index(point.series or "Points") % len(colors)]
        x = plot_left + ((point.x - x_min) / x_span) * (plot_right - plot_left)
        y = plot_bottom - ((point.y - y_min) / y_span) * (plot_bottom - plot_top)
        radius = 12
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline="#FFFFFF", width=3)
    draw.line((plot_left, plot_bottom, plot_right, plot_bottom), fill="#CFCADB", width=3)


def _render_pie(draw: ImageDraw.ImageDraw, data: ChartData, colors: list[str]) -> None:
    labels = list(data.labels)
    values = [float(v or 0.0) for v in data.series[0].values]
    # Collapse the small tail into "Other" so the legend stays clean.
    max_slices = MAX_PIE_SLICES
    if len(labels) > max_slices:
        indexed = sorted(range(len(labels)), key=lambda i: values[i], reverse=True)
        keep = indexed[: max_slices - 1]
        other_total = sum(values[i] for i in indexed[max_slices - 1 :])
        labels = [labels[i] for i in keep] + ["Other"]
        values = [values[i] for i in keep] + [other_total]
    total = sum(values)
    if total <= 0:
        raise ChartError("Pie/donut values must sum above zero.")
    cx, cy, radius = 760, 800, 300
    bbox = (cx - radius, cy - radius, cx + radius, cy + radius)
    start = -90.0
    for idx, value in enumerate(values):
        sweep = 360.0 * value / total
        color = colors[idx % len(colors)]
        draw.pieslice(bbox, start=start, end=start + sweep, fill=color)
        if sweep >= 0.8:
            # White divider lines keep adjacent slices legible.
            angle = math.radians(start)
            x1 = cx + radius * math.cos(angle)
            y1 = cy + radius * math.sin(angle)
            draw.line((cx, cy, x1, y1), fill="#FFFFFF", width=3)
        start += sweep
    if data.chart_type == "donut":
        inner = int(radius * 0.58)
        draw.ellipse(
            (cx - inner, cy - inner, cx + inner, cy + inner),
            fill=PAGE,
        )
        draw.text((cx, cy - 10), _fmt_number(total, compact=True, unit=data.unit), font=_font(46, bold=True), fill=INK, anchor="mm")
        draw.text((cx, cy + 42), "Total", font=_font(22), fill=MUTED, anchor="mm")
    # Legend on the right.
    legend_x = 1230
    legend_y = 500
    row_h = 72 if len(labels) <= 6 else max(44, 430 // max(1, len(labels)))
    legend_font = _font(24)
    value_font = _font(22)
    for idx, (label, value) in enumerate(zip(labels, values)):
        y = legend_y + idx * row_h
        color = colors[idx % len(colors)]
        draw.rounded_rectangle((legend_x, y + 3, legend_x + 22, y + 25), radius=6, fill=color)
        pct = round(value * 100 / total, 1)
        draw.text(
            (legend_x + 38, y - 1),
            _truncate(draw, label, legend_font, 460),
            font=legend_font,
            fill=INK,
        )
        draw.text(
            (legend_x + 38, y + 28),
            f"{_fmt_number(value, compact=True, unit=data.unit)}  ·  {pct:g}%",
            font=value_font,
            fill=MUTED,
        )


def _heat_color(value: float | None, lo: float, hi: float, good_low: bool) -> tuple[int, int, int]:
    if value is None:
        return _blend("#F1EEF7", "#FFFFFF", 0.2)
    if hi <= lo:
        t = 0.6
    else:
        t = (value - lo) / (hi - lo)
        if good_low:
            t = 1 - t
    t = max(0.0, min(1.0, t))
    return _blend("#F1ECFA", PRIMARY, t)


def _render_heatmap(draw: ImageDraw.ImageDraw, data: ChartData) -> None:
    rows = data.matrix
    n_rows = len(rows)
    n_cols = len(rows[0]) if rows else 0
    if not rows or not n_cols:
        raise ChartError("Heatmap matrix is empty.")
    numeric = [v for row in rows for v in row if v is not None]
    if not numeric:
        raise ChartError("Heatmap has no numeric cells.")
    lo, hi = min(numeric), max(numeric)
    good_low = bool(data.options.get("good_low"))
    cell_gap = 4
    label_font = _font(20)
    left = 260
    top = 330
    right = 2210
    bottom = 1260
    grid_left = left + 20
    grid_top = top + 48
    grid_w = right - grid_left
    grid_h = bottom - grid_top
    cell_w = (grid_w - cell_gap * max(0, n_cols - 1)) / max(1, n_cols)
    cell_h = (grid_h - cell_gap * max(0, n_rows - 1)) / max(1, n_rows)
    # Column labels (bottom and optionally top); use top for compact grids.
    for c_idx, label in enumerate(data.col_labels[:n_cols]):
        x = grid_left + c_idx * (cell_w + cell_gap) + cell_w / 2
        draw.text(
            (x, grid_top - 30),
            _truncate(draw, label, label_font, cell_w + 10),
            font=label_font,
            fill=MUTED,
            anchor="ms",
        )
    for r_idx, row in enumerate(rows):
        y = grid_top + r_idx * (cell_h + cell_gap)
        row_label = data.row_labels[r_idx] if r_idx < len(data.row_labels) else str(r_idx + 1)
        draw.text(
            (grid_left - 24, y + cell_h / 2),
            _truncate(draw, row_label, label_font, 230),
            font=label_font,
            fill=INK,
            anchor="rm",
        )
        for c_idx, value in enumerate(row):
            x = grid_left + c_idx * (cell_w + cell_gap)
            fill = _heat_color(value, lo, hi, good_low)
            draw.rounded_rectangle(
                (x, y, x + cell_w, y + cell_h),
                radius=12,
                fill=fill,
            )
            if value is not None and cell_w >= 42 and cell_h >= 28:
                text_color = "#FFFFFF" if sum(fill) < 480 else INK
                draw.text(
                    (x + cell_w / 2, y + cell_h / 2),
                    _fmt_number(value, compact=True),
                    font=_font(19, bold=True),
                    fill=text_color,
                    anchor="mm",
                )
    # Compact scale legend at the bottom-right.
    legend_y = 1310
    draw.text((right - 330, legend_y - 6), _fmt_number(lo, unit=data.unit), font=_font(18), fill=MUTED)
    draw.text((right - 180, legend_y - 6), _fmt_number(hi, unit=data.unit), font=_font(18), fill=MUTED, anchor="ra")
    for i in range(7):
        fill = _blend("#F1ECFA", PRIMARY, i / 6)
        x = right - 310 + i * 18
        draw.rounded_rectangle((x, legend_y - 8, x + 14, legend_y + 8), radius=3, fill=fill)


def _render_kpi(draw: ImageDraw.ImageDraw, data: ChartData) -> None:
    value = next(v for item in data.series for v in item.values if v is not None)
    color = PRIMARY if value >= 0 else BAD
    # Large calm card with the headline number and label, no decorative noise.
    draw.rounded_rectangle((220, 390, 2180, 1100), radius=40, fill="#F7F4FC", outline=BORDER, width=2)
    draw.text((370, 560), _fmt_number(value, unit=data.unit), font=_font(150, bold=True), fill=color)
    label = data.subtitle or data.series[0].name or data.title
    draw.text((380, 830), _truncate(draw, label, _font(34), 1400), font=_font(34), fill=MUTED)


def render_chart(data: ChartData, *, as_of: datetime | None = None) -> bytes:
    """Render one validated ChartData object to PNG bytes."""
    if data.chart_type == "auto":
        raise ChartError("chart_type must be resolved before rendering.")
    stamp = (as_of or datetime.now(UTC)).strftime("%Y-%m-%d %H:%M")
    with _RENDER_SEMAPHORE:
        image = Image.new("RGB", (_CW, _CH), PAGE)
        draw = ImageDraw.Draw(image)
        _draw_header(draw, data, stamp)
        _card(draw)
        colors = list(
            data.options.get("colors") or PALETTE
        )
        if not colors:
            colors = list(PALETTE)
        if data.chart_type == "pie" or data.chart_type == "donut":
            _render_pie(draw, data, colors)
        elif data.chart_type == "heatmap":
            _render_heatmap(draw, data)
        elif data.chart_type == "kpi":
            _render_kpi(draw, data)
        elif data.chart_type == "scatter":
            _draw_legend(
                draw,
                [
                    (name, colors[idx % len(colors)])
                    for idx, name in enumerate(
                        list(dict.fromkeys(p.series or "Points" for p in data.points))
                    )
                ],
            )
            _render_scatter(draw, data, colors)
        else:
            if len(data.series) > 1 or data.chart_type == "stacked_bar":
                _draw_legend(
                    draw,
                    [
                        (item.name, colors[idx % len(colors)])
                        for idx, item in enumerate(data.series)
                    ],
                )
            _render_axes_chart(draw, data, colors)
        _draw_footer(draw, data, stamp)
        out = image.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        out.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
