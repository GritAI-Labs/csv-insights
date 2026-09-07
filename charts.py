#!/usr/bin/env python
"""Auto-charts for CSV -> Insights (#12), styled to the GritAI design system (dark + grit-orange).

Given a DataFrame + its profile (from profiler.py), emit a small, relevant set of charts as base64
PNG data-URIs ready to drop straight into HTML. Chart selection is driven by the profile's detected
column roles — numeric distributions, top categories, a correlation heatmap, and a time trend when a
date column exists.
"""
import base64
import io
import warnings

import matplotlib
matplotlib.use("Agg")   # headless — no display, safe on a server
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

# GritAI design-system palette (docs/gritai_design_system.css)
BG, PANEL, INK, DIM, LINE = "#0a0b0e", "#111318", "#eef0f4", "#9aa1b0", "#2b303c"
GRIT, GRIT2, OK = "#ff5a2a", "#ff7d54", "#5fd08a"

MAX_DIST = 4     # most numeric distributions to draw
MAX_BARS = 8     # categories per bar chart


def _style(ax, fig):
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(PANEL)
    for spine in ax.spines.values():
        spine.set_color(LINE)
    ax.tick_params(colors=DIM, labelsize=9)
    ax.xaxis.label.set_color(DIM)
    ax.yaxis.label.set_color(DIM)
    ax.title.set_color(INK)
    ax.grid(True, color=LINE, linewidth=0.6, alpha=0.5)
    ax.set_axisbelow(True)


def _emit(fig) -> str:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", dpi=110, facecolor=BG)
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _hist(df, col):
    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    _style(ax, fig)
    data = pd.to_numeric(df[col], errors="coerce").dropna()
    ax.hist(data, bins=min(40, max(10, int(np.sqrt(len(data))))), color=GRIT, edgecolor=BG, linewidth=0.5)
    ax.set_title(f"Distribution — {col}", fontsize=11, loc="left")
    return {"title": f"Distribution — {col}", "img": _emit(fig)}


def _bars(df, col):
    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    _style(ax, fig)
    vc = df[col].dropna().astype(str).value_counts().head(MAX_BARS)[::-1]
    ax.barh(range(len(vc)), vc.values, color=GRIT)
    ax.set_yticks(range(len(vc)))
    ax.set_yticklabels([v[:22] for v in vc.index], fontsize=9)
    ax.set_title(f"Top values — {col}", fontsize=11, loc="left")
    return {"title": f"Top values — {col}", "img": _emit(fig)}


def _heatmap(df, numeric_cols):
    cols = numeric_cols[:8]
    corr = df[cols].corr(numeric_only=True)
    fig, ax = plt.subplots(figsize=(5.4, 4.4))
    fig.patch.set_facecolor(BG)
    ax.set_facecolor(PANEL)
    im = ax.imshow(corr.values, cmap="RdBu_r", vmin=-1, vmax=1, aspect="auto")
    ax.set_xticks(range(len(cols)))
    ax.set_yticks(range(len(cols)))
    ax.set_xticklabels(cols, rotation=45, ha="right", color=DIM, fontsize=8)
    ax.set_yticklabels(cols, color=DIM, fontsize=8)
    ax.set_title("Correlation", fontsize=11, loc="left", color=INK)
    for i in range(len(cols)):
        for j in range(len(cols)):
            v = corr.values[i, j]
            ax.text(j, i, f"{v:.2f}", ha="center", va="center",
                    color=INK if abs(v) < 0.6 else "#140a06", fontsize=7.5)
    cbar = fig.colorbar(im, ax=ax, fraction=0.046, pad=0.04)
    cbar.ax.tick_params(colors=DIM, labelsize=8)
    cbar.outline.set_edgecolor(LINE)
    return {"title": "Correlation heatmap", "img": _emit(fig)}


def _trend(df, date_col, numeric_cols):
    d = df[[date_col] + numeric_cols].copy()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        d[date_col] = pd.to_datetime(d[date_col], errors="coerce")
    d = d.dropna(subset=[date_col]).sort_values(date_col)
    if d.empty:
        return None
    # resample to a sensible cadence so multi-year daily data reads cleanly
    span = (d[date_col].max() - d[date_col].min()).days
    rule = "ME" if span > 400 else ("W" if span > 60 else "D")
    g = d.set_index(date_col).resample(rule).mean(numeric_only=True)
    fig, ax = plt.subplots(figsize=(7.6, 3.4))
    _style(ax, fig)
    palette = [GRIT, GRIT2, OK, "#6ea8ff"]
    for i, c in enumerate(numeric_cols[:4]):
        ax.plot(g.index, g[c], color=palette[i % len(palette)], linewidth=1.6, label=c)
    ax.set_title(f"Trend over time ({rule})", fontsize=11, loc="left")
    leg = ax.legend(facecolor=PANEL, edgecolor=LINE, labelcolor=INK, fontsize=8)
    return {"title": "Trend over time", "img": _emit(fig)}


def build_charts(df: pd.DataFrame, prof: dict) -> list:
    """Return a list of {title, img(data-uri)} chosen from the profile's column roles."""
    charts = []
    numeric = prof.get("numeric_cols", [])
    cats = prof.get("categorical_cols", [])
    dts = [c["name"] for c in prof.get("datetime_cols", [])]

    # 1) time trend (most narrative-rich when present)
    if dts and numeric:
        try:
            t = _trend(df, dts[0], numeric)
            if t:
                charts.append(t)
        except Exception:
            pass
    # 2) correlation heatmap
    if len(numeric) >= 2:
        try:
            charts.append(_heatmap(df, numeric))
        except Exception:
            pass
    # 3) numeric distributions (widest-spread first)
    for col in numeric[:MAX_DIST]:
        try:
            charts.append(_hist(df, col))
        except Exception:
            pass
    # 4) top categories (skip very high-cardinality columns — not chart-worthy)
    for col in cats:
        if df[col].nunique(dropna=True) <= 30:
            try:
                charts.append(_bars(df, col))
            except Exception:
                pass
        if len([c for c in charts if c["title"].startswith("Top")]) >= 3:
            break
    return charts


if __name__ == "__main__":
    from profiler import profile_csv
    path = "samples/seattle-weather.csv"
    df = pd.read_csv(path)
    prof = profile_csv(path)
    cs = build_charts(df, prof)
    print(f"generated {len(cs)} charts:")
    for c in cs:
        print(f"  - {c['title']} ({len(c['img'])} b64 chars)")
