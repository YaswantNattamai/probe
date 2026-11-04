"""Turn loadtest/results/*.json into the graphs used in docs/PERFORMANCE.md."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent / "docs" / "perf"
LEVELS = [10, 50, 100]
# Fixed colour per series identity (frame size), the same in every chart.
SERIES = {"40ms": ("#2a78d6", "40 ms frames"), "20ms": ("#eb6834", "20 ms frames")}
INK, MUTED, GRID = "#0b0b0b", "#52514e", "#e7e6e2"


def load(tag: str) -> list[dict]:
    return [json.loads((ROOT / "results" / f"{n}_{tag}.json").read_text()) for n in LEVELS]


def style(ax: plt.Axes, title: str, ylabel: str) -> None:
    ax.set_title(title, loc="left", fontsize=11, color=INK)
    ax.set_xlabel("concurrent voice sessions", color=MUTED, fontsize=9)
    ax.set_ylabel(ylabel, color=MUTED, fontsize=9)
    ax.set_xticks(LEVELS)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.tick_params(colors=MUTED, labelsize=9)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)


def latency_chart() -> None:
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
    for ax, mode, title in [
        (axes[0], "staggered", "Realistic: sessions start at random times"),
        (axes[1], "", "Worst case: everyone answers at the same instant"),
    ]:
        for key, (color, label) in SERIES.items():
            tag = f"{key}_{mode}" if mode else key
            rows = load(tag)
            p95 = [r["server_processing_ms"]["p95"] for r in rows]
            p50 = [r["server_processing_ms"]["p50"] for r in rows]
            ax.plot(LEVELS, p95, color=color, linewidth=2, marker="o", markersize=7, label=f"{label} p95")
            ax.plot(LEVELS, p50, color=color, linewidth=2, linestyle=":", marker="o", markersize=5,
                    label=f"{label} p50")
            ax.annotate(f"{p95[-1]:,.0f} ms", (LEVELS[-1], p95[-1]), textcoords="offset points",
                        xytext=(6, 0), va="center", fontsize=9, color=INK)
        ax.set_yscale("log")
        style(ax, title, "server processing per turn (ms, log)")
    axes[0].legend(frameon=False, fontsize=8, loc="upper left")
    fig.suptitle("Server processing latency (end of speech detected -> first reply audio)",
                 x=0.01, ha="left", fontsize=12, color=INK)
    fig.tight_layout()
    fig.savefig(OUT / "latency.png", dpi=150)


def cpu_chart() -> None:
    fig, ax = plt.subplots(figsize=(5.5, 3.6))
    for key, (color, label) in SERIES.items():
        rows = load(f"{key}_staggered")
        cpu = [r["cpu_percent_mean"] for r in rows]
        ax.plot(LEVELS, cpu, color=color, linewidth=2, marker="o", markersize=7, label=label)
        ax.annotate(f"{cpu[-1]:.0f}%", (LEVELS[-1], cpu[-1]), textcoords="offset points",
                    xytext=(6, 0), va="center", fontsize=9, color=INK)
    ax.axhline(100, color=MUTED, linewidth=1, linestyle="--")
    ax.text(LEVELS[0], 102, "one CPU core (the event loop is single-threaded)", fontsize=8, color=MUTED)
    ax.set_ylim(0, 115)
    style(ax, "Server CPU (staggered arrivals)", "% of one core")
    ax.legend(frameon=False, fontsize=8, loc="center right")
    fig.tight_layout()
    fig.savefig(OUT / "cpu.png", dpi=150)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    latency_chart()
    cpu_chart()
    print("wrote", sorted(p.name for p in OUT.iterdir()))
