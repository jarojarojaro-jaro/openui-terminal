"""Rich terminal renderer for OpenUI Lang views + the streaming front-end.

Public API::

    renderer = StreamingRenderer()
    view = renderer.feed(chunk)      # reparses the prefix, returns the view
    root = renderer.finish()         # final view (None when no root yet)

``render_to_text(view)`` turns a View into plain text (tests, snapshots);
``render_view(view)`` returns a rich renderable.  If ``rich`` is not installed
the module degrades to ANSI/plain-text output with no third-party dependency.
"""

from __future__ import annotations

from typing import Any

from components import View
from lang import Evaluator, LangError, parse_program

try:  # pragma: no cover - exercised implicitly by every render test
    from rich.console import Console, Group, RenderableType
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.table import Table as RichTable
    from rich.text import Text as RichText
    from rich import box as rich_box

    HAS_RICH = True
except ImportError:  # pragma: no cover - fallback path
    HAS_RICH = False

SERIES_COLORS = ("cyan", "magenta", "green", "yellow", "blue", "red")
TONE_STYLES = {"info": "bright_blue", "success": "green", "warning": "yellow", "danger": "red"}
BAR_WIDTH = 26
PROGRESS_WIDTH = 28


# --------------------------------------------------------------------------
# value formatting
# --------------------------------------------------------------------------


def fmt_number(value: float) -> str:
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{value:,.0f}"


def fmt_cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return fmt_number(value)
    if isinstance(value, (list, dict)):
        return str(value)
    return str(value)


def _text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


# --------------------------------------------------------------------------
# rich renderables
# --------------------------------------------------------------------------


def _card(view: View):
    title = view.props.get("title")
    subtitle = view.props.get("subtitle")
    label = None
    if title:
        label = RichText.assemble((str(title), "bold bright_white"))
        if subtitle:
            label.append(f"  ·  {subtitle}", style="dim italic")
    elif subtitle:
        label = RichText(str(subtitle), style="dim italic")
    body = _group(view.children) if view.children else RichText("(empty)", style="dim italic")
    return Panel(body, title=label, border_style="cyan", box=rich_box.ROUNDED, padding=(0, 1))


def _header(view: View):
    parts = [RichText(str(view.props.get("title", "")), style="bold bright_white")]
    subtitle = view.props.get("subtitle")
    if subtitle:
        parts.append(RichText(str(subtitle), style="dim"))
    return Group(*parts)


def _text_block(view: View):
    return RichText(str(view.props.get("content", "")))


def _divider(_view: View):
    return Rule(style="grey37")


def _metric(view: View):
    label = RichText(str(view.props.get("label", "")), style="dim")
    value = RichText()
    value.append(fmt_cell(view.props.get("value")), style="bold bright_cyan")
    trend = view.props.get("trend")
    if trend == "up":
        value.append("  ▲", style="bold green")
    elif trend == "down":
        value.append("  ▼", style="bold red")
    return Group(label, value)


def _table(view: View):
    columns = view.props.get("columns", [])
    rows = view.props.get("rows", [])
    table = RichTable(
        box=rich_box.SIMPLE_HEAD,
        show_edge=False,
        pad_edge=False,
        header_style="bold cyan",
        border_style="grey37",
    )
    for column in columns:
        table.add_column(str(column.get("label", "")), overflow="fold")
    for row in rows:
        table.add_row(*[fmt_cell(row.get(column.get("key", ""))) for column in columns])
    if not rows:
        return Group(table, RichText("no rows", style="dim italic"))
    return table


def _bar_chart(view: View):
    labels = view.props.get("labels", [])
    series = view.props.get("series", [])
    peak = max([abs(value) for item in series for value in item["values"]] + [0]) or 1
    grid = RichTable.grid(padding=(0, 1))
    grid.add_column(justify="right", style="dim", no_wrap=True)
    for _ in series:
        grid.add_column(no_wrap=True)
    for index, label in enumerate(labels):
        cells = []
        for series_index, item in enumerate(series):
            value = item["values"][index] if index < len(item["values"]) else 0
            width = max(1, round(BAR_WIDTH * abs(value) / peak)) if value else 0
            cell = RichText()
            cell.append("█" * width if width else "·", style=SERIES_COLORS[series_index % len(SERIES_COLORS)])
            cell.append(f" {fmt_number(value)}", style="dim")
            cells.append(cell)
        grid.add_row(str(label), *cells)
    legend = RichText()
    for index, item in enumerate(series):
        if index:
            legend.append("   ")
        legend.append("■ ", style=SERIES_COLORS[index % len(SERIES_COLORS)])
        legend.append(str(item["name"]), style="dim")
    return Group(grid, legend)


def _stack(view: View):
    gap = int(view.props.get("gap", 1) or 0)
    gap = max(0, min(gap, 5))
    kids = [_rich(child) for child in view.children]
    if view.props.get("direction") == "row":
        from rich.columns import Columns

        return Columns(kids, expand=True, equal=True, padding=(0, 1)) if kids else RichText("(empty)", style="dim")
    lines: list[Any] = []
    for index, kid in enumerate(kids):
        if index:
            lines.extend(RichText("") for _ in range(gap))
        lines.append(kid)
    return Group(*lines) if lines else RichText("(empty)", style="dim")


def _tag(view: View):
    tone = view.props.get("tone", "info")
    return RichText(f" {view.props.get('label', '')} ", style=f"bold black on {TONE_STYLES.get(tone, 'bright_blue')}")


def _progress(view: View):
    percent = float(view.props.get("percent", 0) or 0)
    percent = max(0.0, min(100.0, percent))
    filled = round(PROGRESS_WIDTH * percent / 100)
    bar = RichText()
    bar.append("█" * filled, style="green")
    bar.append("░" * (PROGRESS_WIDTH - filled), style="grey37")
    bar.append(f"  {percent:g}%", style="bold")
    return Group(RichText(str(view.props.get("label", "")), style="dim"), bar)


_RENDERERS = {
    "Card": _card,
    "Header": _header,
    "Text": _text_block,
    "Divider": _divider,
    "Metric": _metric,
    "Table": _table,
    "BarChart": _bar_chart,
    "Stack": _stack,
    "Tag": _tag,
    "Progress": _progress,
}


def _group(children: list[View]):
    return Group(*[_rich(child) for child in children])


def _rich(view: View):
    renderer = _RENDERERS.get(view.kind)
    return renderer(view) if renderer else RichText(f"[{view.kind}]", style="red")


def render_view(view: View | None):
    """Build a rich renderable for a View tree."""
    if view is None:
        return RichText("waiting for root = Card([...]) …", style="dim italic")
    return _rich(view)


# --------------------------------------------------------------------------
# plain-text / ANSI fallback (no rich dependency)
# --------------------------------------------------------------------------


def _plain(view: View, indent: int = 0) -> list[str]:
    pad = "  " * indent
    kind = view.kind
    if kind == "Card":
        title = view.props.get("title")
        header = f"{pad}╭─ {title}" if title else f"{pad}╭─"
        out = [header]
        if view.props.get("subtitle"):
            out.append(f"{pad}│  {view.props['subtitle']}")
        for child in view.children:
            out.extend(_plain(child, indent + 1))
        out.append(f"{pad}╰─")
        return out
    if kind == "Header":
        return [f"{pad}{view.props.get('title', '')}"]
    if kind == "Text":
        return [f"{pad}{view.props.get('content', '')}"]
    if kind == "Divider":
        return [f"{pad}" + "─" * 40]
    if kind == "Metric":
        trend = {"up": " ▲", "down": " ▼"}.get(view.props.get("trend", ""), "")
        return [f"{pad}{view.props.get('label', '')}", f"{pad}{fmt_cell(view.props.get('value'))}{trend}"]
    if kind == "Tag":
        return [f"{pad}[ {view.props.get('label', '')} ]"]
    if kind == "Progress":
        percent = max(0.0, min(100.0, float(view.props.get("percent", 0) or 0)))
        filled = round(PROGRESS_WIDTH * percent / 100)
        return [f"{pad}{view.props.get('label', '')}", f"{pad}{'█' * filled}{'░' * (PROGRESS_WIDTH - filled)} {percent:g}%"]
    if kind == "Table":
        columns = view.props.get("columns", [])
        rows = view.props.get("rows", [])
        out = [f"{pad}" + " | ".join(str(c.get("label", "")) for c in columns)]
        out.extend(f"{pad}" + " | ".join(fmt_cell(row.get(c.get("key", ""))) for c in columns) for row in rows)
        return out
    if kind == "BarChart":
        labels = view.props.get("labels", [])
        series = view.props.get("series", [])
        peak = max([abs(v) for s in series for v in s["values"]] + [0]) or 1
        out = []
        for index, label in enumerate(labels):
            cells = []
            for item in series:
                value = item["values"][index] if index < len(item["values"]) else 0
                bar = "#" * max(0, round(BAR_WIDTH * abs(value) / peak))
                cells.append(f"{bar} {fmt_number(value)}")
            out.append(f"{pad}{label:<6} " + "  ".join(cells))
        return out
    if kind == "Stack":
        out = []
        for child in view.children:
            out.extend(_plain(child, indent))
        return out
    return [f"{pad}[{kind}]"]


def render_to_text(view: View | None, width: int = 100, color: bool = False) -> str:
    """Render a View to plain text (or ANSI when color=True and rich exists)."""
    if view is None:
        return ""
    if not HAS_RICH:
        return "\n".join(_plain(view))
    from io import StringIO

    buffer = StringIO()
    console = Console(
        file=buffer,
        width=width,
        force_terminal=color,
        color_system="truecolor" if color else None,
        highlight=False,
    )
    console.print(render_view(view))
    return buffer.getvalue().rstrip()


def format_error(error: LangError) -> str:
    where = error.component or error.statement_id or "-"
    hint = f"  ↳ {error.hint}" if error.hint else ""
    return f"[{error.code}] {where}: {error.message}{hint}"


# --------------------------------------------------------------------------
# streaming front-end
# --------------------------------------------------------------------------


class StreamingRenderer:
    """Incremental OpenUI Lang renderer: feed() text chunks, read the view."""

    def __init__(self, *, width: int = 100, color: bool = False) -> None:
        self.width = width
        self.color = color
        self.state: dict[str, Any] = {}
        self._source = ""
        self._view: View | None = None
        self._errors: list[LangError] = []
        self._program = None
        self.chunks_fed = 0
        self.finished = False

    # -- stream -----------------------------------------------------------
    def feed(self, chunk: str) -> View | None:
        if not chunk:
            return self._view
        self._source += chunk
        self.chunks_fed += 1
        self._parse()
        return self._view

    def finish(self) -> View | None:
        self.finished = True
        self._parse()
        return self._view

    def _parse(self) -> None:
        program = parse_program(self._source, partial=not self.finished)
        evaluator = Evaluator(program, self.state)
        self._program = program
        self._view = evaluator.root()
        errors = evaluator.errors
        if not self.finished:
            # Truncation artifacts (an unfinished statement, a half-typed enum
            # value, no root yet) are not real mistakes: they heal next chunk.
            unsealed = {stmt.name for stmt in program.statements if not stmt.sealed}
            errors = [
                error
                for error in errors
                if error.statement_id not in unsealed and error.code != "no-root"
            ]
        self._errors = errors

    # -- introspection ----------------------------------------------------
    @property
    def view(self) -> View | None:
        return self._view

    @property
    def source(self) -> str:
        return self._source

    @property
    def program(self):
        return self._program

    @property
    def errors(self) -> list[LangError]:
        return list(self._errors)

    def error_codes(self) -> list[str]:
        return [error.code for error in self._errors]

    # -- host interaction -------------------------------------------------
    def set_state(self, name: str, value: Any) -> None:
        """Set a ``$name`` state slot; reparsing never overwrites it."""
        self.state[name] = value
        self._parse()

    def renderable(self):
        return render_view(self._view)

    def render_text(self) -> str:
        return render_to_text(self._view, width=self.width, color=self.color)
