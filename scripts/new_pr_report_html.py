#!/usr/bin/env python3
"""
new_pr_report_html.py  (v3 — PDF-first design)
Generate a polished HTML report from nightly-report-data.json.
Designed for landscape A4 PDF output.

Usage:
    python3 new_pr_report_html.py [--data FILE] [--out FILE]
"""

import argparse
import datetime
import html as htmllib
import json
import os
import sys
from pathlib import Path

from coverage_history import COVERAGE_METRICS, HISTORY_NAME, read_history


# ── Helpers ──────────────────────────────────────────────────────────────────

def esc(s):
    return htmllib.escape(str(s)) if s else ""


def fmt_ms(ms):
    if ms is None:
        return "—"
    s = int(float(ms) / 1000)
    if s < 60:
        return f"{s}s"
    return f"{s // 60}m {s % 60}s"


def should_render_coverage_delta(report_date):
    """Coverage delta is a Full snapshot result, shown on Saturday reports."""
    try:
        return datetime.date.fromisoformat(str(report_date)).weekday() == 5
    except (TypeError, ValueError):
        return False


def fmt_cov(cov):
    if cov is None:
        return "<span style='color:#bdbdbd'>—</span>"
    if cov.get("num_lines", 0) == 0:
        return "<span style='color:#9e9e9e;font-style:italic'>—</span>"
    pct   = round(cov.get("percent", 0), 1)
    color = "#2e7d32" if pct >= 80 else ("#e65100" if pct >= 50 else "#c62828")
    bg    = "#e8f5e9" if pct >= 80 else ("#fff3e0" if pct >= 50 else "#ffebee")
    return (
        f"<span style='background:{bg};color:{color};border-radius:4px;"
        f"padding:2px 8px;font-size:11px;font-weight:700'>"
        f"{pct}%</span>"
    )


def outcome_badge(outcome):
    # Use HTML entities (&#10003; = ✓, &#10007; = ✗, &#8213; = ―) instead of
    # colour emoji so weasyprint renders them without a colour emoji font.
    if outcome == "pass":
        return "&#10003; pass",  "#e8f5e9", "#2e7d32"
    if outcome == "fail":
        return "&#10007; fail",  "#ffebee", "#c62828"
    if outcome == "skipped":
        return "&#8213; skip",   "#f5f5f5", "#757575"
    return esc(outcome) or "?", "#ffffff", "#9e9e9e"


def outcome_accent(outcome):
    if outcome == "pass":    return "#2e7d32"
    if outcome == "fail":    return "#c62828"
    if outcome == "skipped": return "#9e9e9e"
    return "#bdbdbd"


def build_full_test_section(tests, title, show_duration=False):
    if tests is None:
        return ""
    color = "#1565c0" if show_duration else "#c62828"
    label = f"{esc(title)} &mdash; {len(tests)} test(s)"
    if not tests:
        return f"<div class='section'><div class='section-label' style='color:{color}'>{label}</div></div>"

    th = (
        f"padding:9px 11px;background:{color};color:#fff;text-align:left;"
        "font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;white-space:nowrap;"
    )
    td = "padding:8px 11px;border-bottom:1px solid #f1f3f4;vertical-align:top;font-size:12px;"
    headers = ["Test File", "Last Author", "Commit"]
    if show_duration:
        headers.append("Runtime")
    heading = "".join(f"<th style='{th}'>{name}</th>" for name in headers)

    rows = []
    for index, test in enumerate(tests):
        author = test.get("author") or {}
        name = (author.get("name") or "").replace("\\", "/").split("/")[-1]
        sha = (author.get("sha") or "")[:7]
        bg = ("#f5f9ff" if show_duration else "#fff8f8") if index % 2 == 0 else "#fafafa"
        duration = f"<td style='{td}'>{test['duration_seconds']:g}s</td>" if show_duration else ""
        rows.append(
            f"<tr style='background:{bg}'>"
            f"<td style='{td}font-family:monospace;font-size:11px;overflow-wrap:anywhere'>{esc(test['path'])}</td>"
            f"<td style='{td}'>{esc(name) or '—'}</td>"
            f"<td style='{td}font-family:monospace;font-size:11px;color:#757575'>{esc(sha) or '—'}</td>"
            f"{duration}</tr>"
        )
    return (
        f"<div class='section rebuild-section'>"
        f"<div class='section-label' style='color:{color}'>{label}</div>"
        f"<table style='border-collapse:collapse;width:100%'>"
        f"<thead><tr>{heading}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def build_coverage_section(summary):
    """Render the Full rebuild coverage cards even when publication is pending."""
    summary = summary or {}

    card_style = (
        "min-width:0;padding:12px 14px;border:1px solid #e0e0e0;"
        "border-radius:6px;background:#fafbfc"
    )
    cards = []
    for label, key in (("Unit", "unit"), ("Integration", "integration"), ("Both", "both"), ("C++", "cpp")):
        metric = summary.get(key) or {}
        percent = metric.get("percent")
        status = metric.get("status", "unavailable")
        has_percent = isinstance(percent, (int, float)) and not isinstance(percent, bool)
        value = f"{percent:g}%" if has_percent else "—"
        state = "incomplete" if metric.get("measurement_complete") is False else status
        if summary.get("synthetic") and key != "cpp":
            state = "Synthetic preview"
        lines = metric.get("covered_lines")
        eligible = metric.get("eligible_source_lines")
        detail = ""
        if lines is not None and eligible is not None:
            detail = (
                f"<div style='font-size:11px;color:#757575;margin-top:3px'>"
                f"{lines:,} / {eligible:,} lines</div>"
            )
        cards.append(
            f"<div style='{card_style}'>"
            f"<div style='font-size:11px;color:#5f6368;font-weight:700'>{label}</div>"
            f"<div style='font-size:22px;font-weight:700;color:#202124'>{value}</div>"
            f"<div style='font-size:11px;color:#757575'>{esc(state)}</div>"
            f"{detail}</div>"
        )

    snapshot_details = []
    if summary.get("run_date"):
        snapshot_details.append(f"Full rebuild {esc(summary['run_date'])}")
    coverage_label = "Total Line Coverage"
    if snapshot_details:
        coverage_label += (
            " <span style='font-size:10px;font-weight:400;text-transform:none;"
            f"letter-spacing:0;color:#9e9e9e'>({' · '.join(snapshot_details)})</span>"
        )

    return (
        f"\n  <!-- Native coverage -->\n"
        f"  <div class=\"section coverage-section\">\n"
        f"    <div class=\"section-label\">{coverage_label}</div>\n"
        f"    <div class='coverage-grid'>{''.join(cards)}</div>\n"
        f"  </div>"
    )


COVERAGE_DELTA_ROW_CAP = 30


def _coverage_delta_status_chip(status):
    if status == "new":
        return (
            "<span style='background:#e3f2fd;color:#1565c0;border-radius:3px;"
            "padding:1px 6px;font-size:10px;font-weight:700;margin-left:6px'>NEW</span>"
        )
    if status == "removed":
        return (
            "<span style='background:#f5f5f5;color:#757575;border-radius:3px;"
            "padding:1px 6px;font-size:10px;font-weight:700;margin-left:6px'>REMOVED</span>"
        )
    return ""


def _fmt_pct_or_dash(pct):
    if pct is None:
        return "<span style='color:#bdbdbd'>&mdash;</span>"
    return f"{pct:g}%"


def _fmt_pct_delta(delta):
    if delta is None:
        return "<span style='color:#bdbdbd'>&mdash;</span>"
    sign  = "+" if delta >= 0 else ""
    color = "#2e7d32" if delta >= 0 else "#c62828"
    return f"<span style='color:{color};font-weight:700'>{sign}{delta:g}pp</span>"


def _coverage_delta_groups(files):
    """Classify file deltas and sort percentage changes by impact."""
    groups = {"new": [], "increased": [], "decreased": []}
    for entry in files:
        delta = entry.get("delta_pct")
        if entry.get("previous_pct") is None:
            groups["new"].append(entry)
        elif delta is not None and delta > 0:
            groups["increased"].append(entry)
        elif delta is not None and delta < 0:
            groups["decreased"].append(entry)
    groups["increased"].sort(key=lambda entry: entry["delta_pct"], reverse=True)
    groups["decreased"].sort(key=lambda entry: entry["delta_pct"])
    return groups


def _coverage_delta_table(rows, header_bg):
    th = (
        f"padding:9px 11px;background:{header_bg};color:#fff;text-align:left;"
        "font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;"
        "white-space:nowrap;"
    )
    td = "padding:8px 11px;border-bottom:1px solid #f1f3f4;vertical-align:top;font-size:12px;"
    shown = rows[:COVERAGE_DELTA_ROW_CAP]
    trs = []
    for index, entry in enumerate(shown):
        row_bg = "#fafafa" if index % 2 == 0 else "#ffffff"
        path_cell = esc(entry.get("path", "")) + _coverage_delta_status_chip(entry.get("status"))
        trs.append(
            f"<tr style='background:{row_bg}'>"
            f"<td style='{td}font-family:monospace;font-size:11px'>{path_cell}</td>"
            f"<td style='{td}text-align:right'>{_fmt_pct_or_dash(entry.get('previous_pct'))}</td>"
            f"<td style='{td}text-align:right'>{_fmt_pct_or_dash(entry.get('current_pct'))}</td>"
            f"<td style='{td}text-align:right'>{_fmt_pct_delta(entry.get('delta_pct'))}</td>"
            f"</tr>"
        )
    table = (
        "<table style='border-collapse:collapse;width:100%;font-family:inherit'>"
        f"<thead><tr><th style='{th}'>Source File</th>"
        f"<th style='{th}width:90px;text-align:right'>Previous</th>"
        f"<th style='{th}width:90px;text-align:right'>Current</th>"
        f"<th style='{th}width:80px;text-align:right'>Delta</th>"
        f"</tr></thead><tbody>{''.join(trs)}</tbody></table>"
    )
    if len(rows) > COVERAGE_DELTA_ROW_CAP:
        table += (
            "<div style='font-size:10px;color:#9e9e9e;font-style:italic;"
            f"padding:6px 11px'>+{len(rows) - COVERAGE_DELTA_ROW_CAP} more</div>"
        )
    return table


def build_coverage_delta_section(delta):
    """Return the Dart Coverage Delta HTML block (total pp change + a
    changed-files-only table), or '' if the artifact is missing (first night
    after rollout, or the previous run had no lcov.info to diff against)."""
    if not delta:
        return ""

    files       = delta.get("files") or []
    total       = delta.get("total") or {}
    total_delta = total.get("delta_line_pct")

    if not files and total_delta is None:
        return ""

    total_html = ""
    if total_delta is not None:
        total_color = "#2e7d32" if total_delta >= 0 else "#c62828"
        sign = "+" if total_delta >= 0 else ""
        total_html = (
            f"{total.get('current_line_pct', '?')}%"
            f" <span style='color:{total_color};font-weight:700'>"
            f"(vs last: {sign}{total_delta:g}pp)</span>"
        )

    groups = _coverage_delta_groups(files)
    group_specs = (
        ("new", "New", "#1565c0"),
        ("increased", "Coverage Increased", "#2e7d32"),
        ("decreased", "Coverage Decreased", "#c62828"),
    )
    group_html = []
    for key, label, color in group_specs:
        rows = groups[key]
        if not rows:
            continue
        group_html.append(
            f"<div style='margin-bottom:14px'>"
            f"<div class='section-label' style='color:{color};padding-left:0;border-bottom:none'>"
            f"{label} &mdash; {len(rows)} file(s)</div>"
            f"{_coverage_delta_table(rows, color)}</div>"
        )

    if group_html:
        rows_html = "".join(group_html)
    else:
        rows_html = (
            "<div style='font-size:11px;color:#9e9e9e;font-style:italic;padding:6px 11px'>"
            "No file-level coverage changes.</div>"
        )

    header = "Dart Coverage Delta"
    if total_html:
        header += f" &mdash; {total_html}"

    return (
        f"\n  <!-- Coverage delta -->\n"
        f"  <div class=\"section\" style=\"margin-top:14px;border-radius:8px\">\n"
        f"    <div class=\"section-label\">{header}</div>\n"
        f"    <div style=\"padding:12px 16px\">\n"
        f"      {rows_html}\n"
        f"    </div>\n"
        f"  </div>"
    )


def _format_quality_metric(value, suffix=""):
    """Format quality history values for compact SVG axis and point labels."""
    if suffix == "%":
        return f"{value:.2f}%"
    return f"{int(round(value)):,}"


def _quality_metric_points(entries, value_getter):
    """Return sorted (date, numeric value) pairs from one history metric."""
    points = []
    for entry in entries or []:
        try:
            value = value_getter(entry)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            date = str(entry.get("date") or "")
            if not date:
                continue
            points.append((date, float(value)))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue

    points.sort(key=lambda point: point[0])
    return points


def _build_quality_metric_chart(entries, title, value_getter, suffix="", incomplete_dates=None):
    """Render one compact PDF-safe sparkline card, or '' when it has no values."""
    points = _quality_metric_points(entries, value_getter)
    if not points:
        return ""
    show_status = incomplete_dates is not None
    incomplete_dates = incomplete_dates or set()

    width, height = 220, 180
    left, right, top, bottom = 34, 8, 10, 30
    plot_width = width - left - right
    plot_height = height - top - bottom
    values = [value for _, value in points]
    minimum, maximum = min(values), max(values)
    padding = max((maximum - minimum) * 0.05, abs(maximum) * 0.02, 0.5)
    y_min, y_max = minimum - padding, maximum + padding

    def x_pos(index):
        if len(points) == 1:
            return left + plot_width / 2
        return left + plot_width * index / (len(points) - 1)

    def y_pos(value):
        return top + (y_max - value) * plot_height / (y_max - y_min)

    polyline = " ".join(
        f"{x_pos(index):.1f},{y_pos(value):.1f}"
        for index, (_, value) in enumerate(points)
    )
    y_ticks = [y_max - (y_max - y_min) * index / 4 for index in range(5)]
    y_minor_ticks = [
        y_max - (y_max - y_min) * index / 20
        for index in range(1, 20)
        if index % 4
    ]
    y_minor_axis = "".join(
        f"<line data-quality-y-minor='true' x1='{left}' y1='{y_pos(value):.1f}' "
        f"x2='{width - right}' y2='{y_pos(value):.1f}' stroke='#f3f4f6'/>"
        for value in y_minor_ticks
    )
    y_axis = "".join(
        f"<line data-quality-y-tick='true' x1='{left}' y1='{y_pos(value):.1f}' "
        f"x2='{width - right}' y2='{y_pos(value):.1f}' stroke='#e1e5ea'/>"
        f"<line x1='{left - 3}' y1='{y_pos(value):.1f}' x2='{left}' "
        f"y2='{y_pos(value):.1f}' stroke='#9e9e9e'/>"
        f"<text x='{left - 4}' y='{y_pos(value) + 3:.1f}' text-anchor='end' font-size='8' "
        f"fill='#5f6368'>{esc(_format_quality_metric(value, suffix))}</text>"
        for value in y_ticks
    )
    x_tick_indexes = [0] if len(points) == 1 else [0, len(points) - 1]
    x_minor_indexes = [] if len(points) == 1 else list(range(1, 5))
    x_minor_axis = "".join(
        f"<line data-quality-x-minor='true' x1='{left + plot_width * index / 5:.1f}' "
        f"y1='{top}' x2='{left + plot_width * index / 5:.1f}' "
        f"y2='{top + plot_height}' stroke='#f3f4f6'/>"
        for index in x_minor_indexes
    )
    x_axis = "".join(
        f"<line data-quality-x-tick='true' x1='{x_pos(index):.1f}' y1='{top}' "
        f"x2='{x_pos(index):.1f}' y2='{top + plot_height}' stroke='#e1e5ea'/>"
        f"<line x1='{x_pos(index):.1f}' y1='{top + plot_height}' "
        f"x2='{x_pos(index):.1f}' y2='{top + plot_height + 3}' stroke='#9e9e9e'/>"
        for index in x_tick_indexes
    )
    x_labels = "".join(
        f"<text data-quality-x-label='true' x='{x_pos(index):.1f}' "
        f"y='{height - 8}' text-anchor='{('start' if index == 0 else 'end')}' "
        f"font-size='8' fill='#5f6368'>{esc(points[index][0])}</text>"
        for index in x_tick_indexes
    )
    point_markers = "".join(
        f"<circle data-quality-point='true' cx='{x_pos(index):.1f}' cy='{y_pos(value):.1f}' "
        f"r='{'3.5' if index == len(points) - 1 else '2'}' "
        f"fill='{'white' if day in incomplete_dates else '#1565c0'}' stroke='#1565c0'/>"
        for index, (day, value) in enumerate(points)
    )
    current = values[-1]
    previous = values[-2] if len(values) > 1 else None
    delta = current - previous if previous is not None else None
    if delta is None:
        delta_html = ""
    elif suffix == "%":
        delta_html = f" <span style='font-size:11px;color:#2e7d32'>(vs previous: {delta:+.2f}pp)</span>"
    else:
        delta_html = f" <span style='font-size:11px;color:#2e7d32'>(vs previous: {delta:+,.0f})</span>"

    status = "Latest measurement incomplete" if points[-1][0] in incomplete_dates else ""
    measurement_status = (
        f"<div style='min-height:15px;font-size:10px;color:#5f6368'>{status}</div>"
        if show_status else ""
    )
    return (
        f"<div style='flex:1;min-width:0;padding:12px 14px;border:1px solid #e0e0e0;"
        f"border-radius:6px;background:#fafbfc'>"
        f"<div style='font-size:11px;color:#5f6368;font-weight:700'>{esc(title)}</div>"
        f"<div style='font-size:19px;font-weight:700;color:#202124;margin:2px 0 6px'>"
        f"{esc(_format_quality_metric(current, suffix))}{delta_html}</div>"
        f"{measurement_status}"
        f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}' role='img' "
        f"aria-label='{esc(title)} history chart'>"
        f"{y_minor_axis}{y_axis}{x_minor_axis}{x_axis}{x_labels}"
        f"<line x1='{left}' y1='{top + plot_height}' x2='{width - right}' "
        f"y2='{top + plot_height}' stroke='#9e9e9e'/>"
        f"<line x1='{left}' y1='{top}' x2='{left}' y2='{top + plot_height}' stroke='#9e9e9e'/>"
        f"<polyline points='{polyline}' fill='none' stroke='#1565c0' stroke-width='2' "
        f"stroke-linejoin='round' stroke-linecap='round'/>"
        f"{point_markers}"
        f"</svg></div>"
    )


def build_quality_metrics_history_section(history):
    """Return three quality-history charts, or '' when the artifact is empty."""
    entries = (history or {}).get("entries") or []
    charts = [
        _build_quality_metric_chart(
            entries, "Dart coverage (%)",
            lambda entry: (entry.get("dart_coverage") or {}).get("percent"), "%",
        ),
        _build_quality_metric_chart(
            entries, "*_test.dart files",
            lambda entry: entry.get("test_file_count"),
        ),
        _build_quality_metric_chart(
            entries, "Test cases",
            lambda entry: entry.get("test_case_count"),
        ),
    ]
    charts = [chart for chart in charts if chart]
    if not charts:
        return ""
    return (
        "\n  <!-- Quality metrics history -->\n"
        "  <div class=\"section\" style=\"margin-top:14px;border-radius:8px\">\n"
        "    <div class=\"section-label\">Quality Metrics History</div>\n"
        f"    <div style=\"padding:12px 16px\"><div style=\"display:flex;gap:10px\">{''.join(charts)}</div></div>\n"
        "  </div>"
    )


def build_coverage_history_section(history, report_date):
    entries = [entry for entry in history["entries"] if entry["date"] <= report_date]
    charts = []
    incomplete_points = False
    for key, label in zip(COVERAGE_METRICS, ("Unit", "Integration", "Both", "C++")):
        incomplete = {entry["date"] for entry in entries
                      if (entry["coverage"].get(key) or {}).get("measurement_complete") is False}
        chart = _build_quality_metric_chart(
            entries, label, lambda entry: (entry["coverage"].get(key) or {}).get("percent"),
            "%", incomplete,
        )
        if chart:
            charts.append(chart)
            incomplete_points |= bool(incomplete)
    if not charts:
        return ""
    legend = " · Hollow markers indicate incomplete measurements" if incomplete_points else ""
    return (
        "<div class='section coverage-section'>"
        f"<div class='section-label'>Coverage History{legend}</div>"
        f"<div class='coverage-grid'>{''.join(charts)}</div></div>"
    )


def build_cpp_failures_section(failures):
    """Return C++ package failures as package/reason rows, or '' if none."""
    if not failures:
        return ""
    rows_data = failures.get("failures") or []
    if not rows_data:
        return ""

    count = failures.get("failed_package_count", len(rows_data))
    th_style = (
        "padding:9px 11px;background:#c62828;color:#fff;text-align:left;"
        "font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;"
        "white-space:nowrap;"
    )
    td_style = "padding:8px 11px;border-bottom:1px solid #f1f3f4;vertical-align:top;font-size:12px;"
    rows = []
    for index, failure in enumerate(rows_data):
        row_bg = "#fff8f8" if index % 2 == 0 else "#fafafa"
        rows.append(
            f"<tr style='background:{row_bg}'>"
            f"<td style='{td_style}font-family:monospace'>{esc(failure.get('package_name'))}</td>"
            f"<td style='{td_style}'>{esc(failure.get('reason'))}</td>"
            f"</tr>"
        )
    table = (
        f"<table style='border-collapse:collapse;width:100%;font-family:inherit'>"
        f"<thead><tr><th style='{th_style}'>Package</th>"
        f"<th style='{th_style}'>Reason</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )
    return (
        f"\n  <!-- C++ failures -->\n"
        f"  <div class=\"section rebuild-section\">\n"
        f"    <div class=\"section-label\" style=\"color:#c62828\">"
        f"&#9888; C++ Test Failures &mdash; {esc(count)} package(s)</div>\n"
        f"    {table}\n"
        f"  </div>"
    )


def fmt_failed_tests(failed_tests):
    if not failed_tests:
        return ""
    chips = []
    for t in failed_tests[:5]:
        label = t.get("label", "")
        parts = label.replace("\\", "/").rstrip("/").split("/")
        # Show last 3 path segments so the filename is identifiable
        short = "/".join(parts[-3:]) if len(parts) >= 3 else label
        chips.append(
            f"<div style='background:#fff0f0;"
            f"border:1px solid #ffcdd2;border-radius:3px;padding:2px 6px;"
            f"font-size:10px;font-family:monospace;margin:2px 0;"
            f"word-break:break-all;overflow-wrap:anywhere;"
            f"color:#b71c1c' title='{esc(label)}'>{esc(short)}</div>"
        )
    if len(failed_tests) > 5:
        chips.append(
            f"<div style='font-size:10px;color:#9e9e9e;font-style:italic;margin-top:2px'>"
            f"+{len(failed_tests) - 5} more</div>"
        )
    return "".join(chips)


# ── Main ─────────────────────────────────────────────────────────────────────

def main():
    project = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="", help="Path to nightly-report-data.json")
    parser.add_argument("--out",  default="", help="Output HTML path")
    parser.add_argument("--coverage-history", type=Path, default=project / HISTORY_NAME)
    args = parser.parse_args()

    data_file = args.data or project / "nightly-report-data.json"
    out_file = args.out or project / "nightly-report.html"

    if not os.path.exists(data_file):
        print(f"Data file not found: {data_file}", file=sys.stderr)
        sys.exit(1)

    with open(data_file, "rb") as f:
        raw = f.read().rstrip(b'\x00')
    data = json.loads(raw.decode("utf-8"))

    date      = data.get("date", "")
    try:
        coverage_history_section = build_coverage_history_section(read_history(args.coverage_history), date)
    except (OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
    prs       = data.get("prs", [])
    pr_count  = data.get("pr_count", len(prs))

    pass_count  = sum(1 for p in prs if (p.get("summary") or {}).get("outcome") == "pass")
    fail_count  = sum(1 for p in prs if (p.get("summary") or {}).get("outcome") == "fail")
    skip_count  = sum(1 for p in prs if (p.get("summary") or {}).get("outcome") == "skipped")
    total_tests = sum((p.get("summary") or {}).get("selected_test_count") or 0 for p in prs)

    # ── Stats pills ──────────────────────────────────────────────────────────

    pills_html = ""
    if pass_count:
        pills_html += (
            f"<span style='background:rgba(255,255,255,.18);color:#fff;"
            f"border-radius:20px;padding:3px 12px;font-size:12px;font-weight:700;"
            f"margin-right:6px'>&#10003; {pass_count} passed</span>"
        )
    if fail_count:
        pills_html += (
            f"<span style='background:#c62828;color:#fff;"
            f"border-radius:20px;padding:3px 12px;font-size:12px;font-weight:700;"
            f"margin-right:6px'>&#10007; {fail_count} failed</span>"
        )
    if skip_count:
        pills_html += (
            f"<span style='background:rgba(255,255,255,.12);color:rgba(255,255,255,.75);"
            f"border-radius:20px;padding:3px 12px;font-size:12px;font-weight:700;"
            f"margin-right:6px'>&#8213; {skip_count} skipped</span>"
        )
    if total_tests:
        pills_html += (
            f"<span style='background:rgba(255,255,255,.12);color:rgba(255,255,255,.75);"
            f"border-radius:20px;padding:3px 12px;font-size:12px;font-weight:700;"
            f"margin-right:6px'>&#9654; {total_tests} tests selected</span>"
        )

    # ── PR rows ──────────────────────────────────────────────────────────────

    TH = (
        "padding:9px 11px;background:#1e88e5;color:#fff;text-align:left;"
        "font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.5px;"
        "white-space:nowrap;"
    )
    TD      = "padding:8px 11px;border-bottom:1px solid #f1f3f4;vertical-align:top;font-size:12px;"
    TD_NB   = TD + "white-space:nowrap;"
    TD_TITL = TD + "max-width:280px;word-break:break-word;line-height:1.4;"
    TD_FAIL = TD + "min-width:160px;max-width:220px;word-break:break-all;overflow-wrap:anywhere;white-space:normal;"

    rows = []
    for i, pr in enumerate(prs):
        s           = pr.get("summary") or {}
        pr_num      = s.get("pr_number")
        run_url     = s.get("run_url", "")
        outcome     = s.get("outcome", "")
        accent      = outcome_accent(outcome)
        row_bg      = "#fafbfc" if i % 2 == 1 else "#ffffff"

        pr_link = (
            f"<a href='{esc(run_url)}' style='color:#1565c0;font-weight:700;"
            f"text-decoration:none'>#{pr_num}</a>"
            if pr_num and run_url else "—"
        )

        badge_html, badge_bg, badge_fg = outcome_badge(outcome)
        result_cell = (
            f"<span style='background:{badge_bg};color:{badge_fg};border-radius:4px;"
            f"padding:3px 9px;font-size:11px;font-weight:700;white-space:nowrap'>"
            f"{badge_html}</span>"
        )

        test_count = s.get("selected_test_count")
        test_cell = (
            f"<span style='font-weight:600;color:#1565c0'>{test_count}</span>"
            if test_count is not None else
            "<span style='color:#bdbdbd'>—</span>"
        )

        fail_cell = ""
        failure_groups = s.get("failed_tests_by_suite") or {}
        for suite in ("unit", "integration"):
            chips = fmt_failed_tests(failure_groups.get(suite))
            if chips:
                fail_cell += (
                    f"<div style='color:#202124;font-size:10px;font-weight:700;margin-top:4px'>"
                    f"Failed {suite.title()} Tests</div>"
                    f"{chips}"
                )
        if outcome == "fail" and not fail_cell:
            fail_cell = "<div style='color:#202124;font-size:10px'>Test details unavailable</div>"

        rows.append(
            f"<tr style='background:{row_bg};page-break-inside:avoid'>"
            f"<td style='{TD_NB}border-left:3px solid {accent}'>{pr_link}</td>"
            f"<td style='{TD_NB}'><span style='color:#202124;font-weight:500'>"
            f"{esc(s.get('author',''))}</span></td>"
            f"<td style='{TD_TITL}'>{esc(s.get('title',''))}</td>"
            f"<td style='{TD_NB}text-align:center'>{result_cell}</td>"
            f"<td style='{TD_NB}text-align:center'>{test_cell}</td>"
            f"<td style='{TD_NB}text-align:center'>"
            f"{fmt_cov(s.get('dart_diff_coverage'))}</td>"
            f"<td style='{TD_NB}text-align:center'>"
            f"{fmt_cov(s.get('cpp_diff_coverage'))}</td>"
            f"<td style='{TD_NB}text-align:center;color:#5f6368'>"
            f"{fmt_ms(s.get('total_ms'))}</td>"
            f"<td style='{TD_FAIL}'>{fail_cell}</td>"
            f"</tr>"
        )

    pr_table = (
        f"<table style='border-collapse:collapse;width:100%;font-family:inherit'>"
        f"<thead><tr>"
        f"<th style='{TH}width:44px'>PR</th>"
        f"<th style='{TH}width:90px'>Author</th>"
        f"<th style='{TH}'>Title</th>"
        f"<th style='{TH}width:70px;text-align:center'>Result</th>"
        f"<th style='{TH}width:52px;text-align:center'>Tests</th>"
        f"<th style='{TH}width:48px;text-align:center'>Dart Diff</th>"
        f"<th style='{TH}width:44px;text-align:center'>C++ Diff</th>"
        f"<th style='{TH}width:52px;text-align:center'>Time</th>"
        f"<th style='{TH}width:200px'>Failure</th>"
        f"</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody>"
        f"</table>"
    )

    # ── Rebuild failures section ─────────────────────────────────────────────

    failures = data.get("full_failures") or {}
    rebuild = data.get("rebuild_status")
    rebuild_section = ""
    timing_section = ""
    if rebuild:
        rebuild_section = "".join(
            build_full_test_section(failures.get(suite), f"Nightly Rebuild Failures · {suite.title()}")
            for suite in ("unit", "integration")
        )
        timing_section = build_full_test_section(
            data.get("slow_integration_tests"), "Nightly Rebuild Timing · Integration > 60s",
            show_duration=True,
        )
    coverage = data.get("full_coverage_summary") or {}
    coverage_section = build_coverage_section(coverage)
    preview = bool(data.get("preview_only") or coverage.get("synthetic"))
    preview_label = " · Preview" if preview else ""

    coverage_delta_section = ""
    if should_render_coverage_delta(date):
        try:
            coverage_delta_section = build_coverage_delta_section(data.get("dart_coverage_delta"))
        except Exception as e:
            print(f"WARNING: build_coverage_delta_section failed, omitting section: {e}", file=sys.stderr)
            coverage_delta_section = ""

    try:
        quality_metrics_history_section = build_quality_metrics_history_section(
            data.get("quality_metrics_history")
        )
    except Exception as e:
        print(f"WARNING: build_quality_metrics_history_section failed, omitting section: {e}", file=sys.stderr)
        quality_metrics_history_section = ""

    try:
        cpp_failures_section = build_cpp_failures_section(data.get("cpp_failed_tests"))
    except Exception as e:
        print(f"WARNING: build_cpp_failures_section failed, omitting section: {e}", file=sys.stderr)
        cpp_failures_section = ""

    # ── Full HTML ─────────────────────────────────────────────────────────────

    html_out = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="report-date" content="{esc(date)}">
  <meta name="data-commit" content="{esc(data.get('data_commit'))}">
  <meta name="report-preview" content="{str(preview).lower()}">
  <style>
    /* ── Reset & base ── */
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: 'Segoe UI', Arial, sans-serif;
      background: #f0f2f5;
      color: #202124;
      font-size: 13px;
      line-height: 1.5;
    }}
    a {{ color: #1565c0; text-decoration: none; }}

    /* ── Page layout (PDF) ── */
    @page {{
      size: A4 landscape;
      margin: 12mm 14mm;
    }}

    .page {{
      max-width: 100%;
      padding: 0;
    }}

    /* ── Header card ── */
    .report-header {{
      background: linear-gradient(135deg, #1565c0 0%, #1e88e5 100%);
      border-radius: 8px 8px 0 0;
      padding: 22px 28px 18px;
      color: white;
    }}
    .report-header h1 {{
      font-size: 20px;
      font-weight: 700;
      letter-spacing: -0.3px;
      margin-bottom: 12px;
    }}
    .report-header .meta {{
      font-size: 12px;
      color: rgba(255,255,255,.65);
      margin-top: 10px;
    }}

    /* ── Section cards ── */
    .section {{
      background: white;
      border: 1px solid #e8eaed;
      page-break-inside: auto;
    }}
    .section + .section {{
      border-top: none;
    }}
    .section-label {{
      padding: 9px 16px;
      font-size: 10px;
      font-weight: 700;
      color: #9e9e9e;
      text-transform: uppercase;
      letter-spacing: .7px;
      border-bottom: 1px solid #f1f3f4;
    }}
    .pr-section .section-label {{
      page-break-after: avoid;
      break-after: avoid;
    }}
    .pr-section thead {{
      display: table-header-group;
    }}

    .coverage-section {{ break-inside: avoid; }}
    .coverage-grid {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 10px;
      padding: 12px 16px;
    }}
    .rebuild-section .section-label {{ break-after: avoid; }}
    .rebuild-section thead {{ display: table-header-group; }}
    .rebuild-section tr {{ break-inside: avoid; }}
  </style>
</head>
<body>
<div class="page">

  <!-- Header -->
  <div class="report-header">
    <h1>PR Daily Report &mdash; {esc(date)}{preview_label}</h1>
    <div>
      {pills_html}
    </div>
    <div class="meta">{esc(data.get('generated_at',''))}</div>
  </div>

  {coverage_section}

  {coverage_history_section}

  {quality_metrics_history_section}

  <!-- PR table -->
  <div class="section pr-section">
    <div class="section-label">Pull Requests &mdash; {pr_count} total</div>
    {pr_table}
  </div>

  {rebuild_section}

  {cpp_failures_section}

  {coverage_delta_section}

  {timing_section}

</div>
</body>
</html>"""

    out_dir = os.path.dirname(out_file)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        f.write(html_out)

    print(f"HTML written -> {out_file}")


if __name__ == "__main__":
    main()
