#!/usr/bin/env python3
"""Burn The Chat — OpenUI Lang streaming demo for the terminal.

Replays a canned model response one chunk at a time through
``StreamingRenderer`` and redraws the interface after every chunk, so you can
watch the UI assemble itself while the "model" is still writing.

    python demo.py              # live TUI when stdout is a TTY, else snapshots
    python demo.py --plain      # print snapshots (great for recordings)
    python demo.py --delay 0    # as fast as possible
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from typing import Iterable

from render import HAS_RICH, StreamingRenderer, format_error, render_to_text

DEMO_PROGRAM = '''\
// OpenUI Lang response — streamed chunk by chunk below
root = Card([
    Header("Q4 Revenue Review", "OpenUI Lang · streaming terminal renderer"),
    headline,
    Divider(),
    Stack([
        Metric("Revenue", "$1.24M", "up"),
        Metric("Churn", "2.1%", "down"),
        Metric("NPS", 61, "up"),
    ], "row", 1),
    Stack(@Each(@Filter(rows, "revenue", ">", 250000), "r", Tag(r.region, "success")), "row", 1),
    Table(
        [{label: "Region", key: "region"}, {label: "Revenue", key: "revenue"}, {label: "Growth", key: "growth"}],
        @Sort(rows, "revenue", "desc"),
    ),
    BarChart(["Oct", "Nov", "Dec"], [
        {name: "2025", values: [312, 388, 540]},
        {name: "2024", values: [280, 310, 402]},
    ]),
    Progress("Quota attainment", 92),
    Tag("Best quarter on record", "success"),
    caption,
])

headline = Text("Revenue grew 18% quarter over quarter, driven by enterprise renewals.")
headline = Text("Revenue grew 18% QoQ — a record quarter, driven by enterprise renewals.")

rows = [
    {region: "North America", revenue: 620000, growth: "+22%"},
    {region: "EMEA", revenue: 410000, growth: "+14%"},
    {region: "APAC", revenue: 210000, growth: "+9%"},
    {region: "LATAM", revenue: 96000, growth: "+31%"},
]

totals = @Sum(rows, "revenue")
caption = Text(@Count(rows) + " regions · $" + @Round(totals / 1000000, 2) + "M total")

orphan_note = Tag("never rendered: unreachable from root", "danger")
'''

SNAPSHOTS = (0.12, 0.25, 0.40, 0.55, 0.70, 0.85)

STREAM_LINES = 9
PREVIEW_TITLE = "OpenUI Lang · terminal preview"


def make_chunks(text: str, seed: int = 7, low: int = 2, high: int = 16) -> list[str]:
    """Deterministic, irregular chunking — like tokens from a model."""
    rng = random.Random(seed)
    chunks: list[str] = []
    cursor = 0
    while cursor < len(text):
        size = rng.randint(low, high)
        chunks.append(text[cursor : cursor + size])
        cursor += size
    return chunks


# --------------------------------------------------------------------------
# live TUI
# --------------------------------------------------------------------------


def build_frame(renderer: StreamingRenderer, done: bool):
    from rich.console import Group
    from rich.panel import Panel
    from rich.text import Text

    issues = len(renderer.errors)
    stats = [f"{len(renderer.source)} chars", f"{renderer.chunks_fed} chunks"]
    stats.append("complete" if done else "streaming…")
    if issues:
        stats.append(f"{issues} issue(s)")
    subtitle = Text(" · ".join(stats), style="dim green" if done and not issues else "dim yellow")
    preview = Panel(
        renderer.renderable(),
        title=PREVIEW_TITLE,
        subtitle=subtitle,
        border_style="cyan" if not issues else "yellow",
        padding=(0, 1),
    )
    tail = renderer.source.splitlines()[-STREAM_LINES:]
    stream = Text("\n".join(tail) + "▌", style="grey62")
    source_panel = Panel(stream, title="stream", border_style="grey37", height=STREAM_LINES + 2, padding=(0, 1))
    return Group(preview, source_panel)


def run_live(renderer: StreamingRenderer, chunks: Iterable[str], delay: float) -> None:
    from rich.console import Console
    from rich.live import Live

    console = Console()
    with Live(build_frame(renderer, False), console=console, refresh_per_second=30) as live:
        for chunk in chunks:
            renderer.feed(chunk)
            live.update(build_frame(renderer, False))
            if delay:
                time.sleep(delay)
        renderer.finish()
        live.update(build_frame(renderer, True))
    console.print()
    print_summary(renderer)


# --------------------------------------------------------------------------
# plain snapshots (captured to demo-output.txt)
# --------------------------------------------------------------------------


def run_plain(renderer: StreamingRenderer, chunks: Iterable[str], delay: float) -> None:
    chunks = list(chunks)
    total = sum(len(chunk) for chunk in chunks)
    print("OpenUI Lang · streaming renderer — snapshot replay")
    print(f"{len(chunks)} chunks planned; every frame below is the interface at that point\n")
    console = None
    if HAS_RICH:
        from rich.console import Console

        console = Console(width=100, force_terminal=False, highlight=False)
    snapshots = list(SNAPSHOTS)
    consumed = 0
    started = time.perf_counter()
    for chunk in chunks:
        renderer.feed(chunk)
        consumed += len(chunk)
        if delay:
            time.sleep(delay)
        while snapshots and consumed / total >= snapshots[0]:
            fraction = snapshots.pop(0)
            issues = len(renderer.errors)
            print()
            print(f"── streamed {fraction:>4.0%}  ·  {consumed}/{total} chars  ·  {issues} issue(s) " + "─" * 30)
            print(render_body(renderer, console))
    renderer.finish()
    elapsed = time.perf_counter() - started
    print()
    print("── final " + "─" * 74)
    print(render_body(renderer, console))
    print()
    print(f"{renderer.chunks_fed} chunks · {total} chars · {elapsed:.2f}s wall clock · final issues: {len(renderer.errors)}")
    print_errors(renderer)


def render_body(renderer: StreamingRenderer, console) -> str:
    if console is not None:
        with console.capture() as capture:
            console.print(renderer.renderable())
        return capture.get().rstrip()
    return render_to_text(renderer.view)


def print_errors(renderer: StreamingRenderer) -> None:
    errors = renderer.errors
    if not errors:
        print("no errors — every statement rendered")
        return
    for error in errors[:8]:
        print("  " + format_error(error))


def print_summary(renderer: StreamingRenderer) -> None:
    print(f"{renderer.chunks_fed} chunks · {len(renderer.source)} chars · {len(renderer.errors)} issue(s)")
    print_errors(renderer)


# --------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenUI Lang streaming terminal demo")
    parser.add_argument("--plain", action="store_true", help="print snapshots instead of the live TUI")
    parser.add_argument("--delay", type=float, default=0.03, help="seconds between chunks (default 0.03)")
    parser.add_argument("--seed", type=int, default=7, help="chunking seed")
    parser.add_argument("--no-delay", action="store_true", help="alias for --delay 0")
    args = parser.parse_args(argv)
    delay = 0.0 if args.no_delay else args.delay
    chunks = make_chunks(DEMO_PROGRAM, seed=args.seed)
    renderer = StreamingRenderer(width=100)

    interactive = sys.stdout.isatty() and HAS_RICH and not args.plain
    if interactive:
        print("OpenUI Lang · streaming renderer — replaying a canned model response")
        print(f"{len(chunks)} chunks, {len(DEMO_PROGRAM)} chars — the interface builds as text arrives\n")
        run_live(renderer, chunks, delay)
    else:
        run_plain(renderer, chunks, delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
