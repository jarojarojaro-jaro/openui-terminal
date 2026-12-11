"""OpenUI Lang terminal renderer — component library and render tree.

Defines the demo component set (name, description, props in documented order,
required props first) and the generic ``View`` node that the evaluator emits
and the renderer draws.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator


@dataclass(frozen=True)
class Prop:
    """One component prop: order matters, positional arguments bind in order."""

    name: str
    kind: str
    required: bool = False
    choices: tuple[str, ...] = ()
    default: Any = None
    doc: str = ""


@dataclass(frozen=True)
class Component:
    name: str
    description: str
    props: tuple[Prop, ...]


TRENDS = ("up", "down")
TONES = ("info", "success", "warning", "danger")
DIRECTIONS = ("col", "row")

COMPONENTS: dict[str, Component] = {
    "Card": Component(
        "Card",
        "Root container: a titled frame that stacks its children.",
        (
            Prop("children", "children", True, doc="components stacked inside the card"),
            Prop("title", "string", doc="card title"),
            Prop("subtitle", "string", doc="secondary line under the title"),
        ),
    ),
    "Header": Component(
        "Header",
        "Section heading with an optional subtitle.",
        (
            Prop("title", "string", True, doc="heading text"),
            Prop("subtitle", "string", doc="dim line under the heading"),
        ),
    ),
    "Text": Component(
        "Text",
        "A paragraph of plain text.",
        (Prop("content", "string", True, doc="the paragraph"),),
    ),
    "Divider": Component("Divider", "A horizontal rule.", ()),
    "Metric": Component(
        "Metric",
        "A single headline number with a label and optional trend.",
        (
            Prop("label", "string", True, doc="what the number measures"),
            Prop("value", "scalar", True, doc="the number or short value string"),
            Prop("trend", "enum", choices=TRENDS, doc="'up' or 'down'"),
        ),
    ),
    "Table": Component(
        "Table",
        "Tabular data with labelled columns.",
        (
            Prop("columns", "columns", True, doc="objects with string label and key"),
            Prop("rows", "rows", True, doc="list of records keyed by column key"),
        ),
    ),
    "BarChart": Component(
        "BarChart",
        "Horizontal bar chart, one row per label, one bar per series.",
        (
            Prop("labels", "strlist", True, doc="x-axis labels"),
            Prop("series", "series", True, doc="objects with name and numeric values"),
        ),
    ),
    "Stack": Component(
        "Stack",
        "Layout container: children in a column or a row.",
        (
            Prop("children", "children", True, doc="components to lay out"),
            Prop("direction", "enum", choices=DIRECTIONS, default="col", doc="'col' or 'row'"),
            Prop("gap", "number", default=1, doc="blank lines / cells between children"),
        ),
    ),
    "Tag": Component(
        "Tag",
        "Small inline status pill.",
        (
            Prop("label", "string", True, doc="pill text"),
            Prop("tone", "enum", choices=TONES, default="info", doc="info, success, warning, danger"),
        ),
    ),
    "Progress": Component(
        "Progress",
        "Labelled 0-100 progress bar.",
        (
            Prop("label", "string", True, doc="what is being measured"),
            Prop("percent", "number", True, doc="completion, 0-100"),
        ),
    ),
}

ROOT_COMPONENT = "Card"
ROOT_COMPONENTS = (ROOT_COMPONENT,)


@dataclass
class View:
    """Rendered component instance: kind + props + child views."""

    kind: str
    props: dict[str, Any] = field(default_factory=dict)
    children: list["View"] = field(default_factory=list)

    def walk(self) -> Iterator["View"]:
        yield self
        for child in self.children:
            yield from child.walk()

    def find(self, kind: str) -> list["View"]:
        return [view for view in self.walk() if view.kind == kind]

    def text(self) -> str:
        """All human-readable strings in the tree — handy for assertions."""
        parts: list[str] = []
        for view in self.walk():
            for key, value in view.props.items():
                if key in ("direction", "gap", "tone", "trend"):
                    continue
                parts.extend(_flatten_strings(value))
        return " ".join(part for part in parts if part)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"View({self.kind}, props={sorted(self.props)}, children={len(self.children)})"


def _flatten_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, (int, float)):
        return [_format_number(value)]
    if isinstance(value, dict):
        out: list[str] = []
        for item in value.values():
            out.extend(_flatten_strings(item))
        return out
    if isinstance(value, (list, tuple)):
        out = []
        for item in value:
            out.extend(_flatten_strings(item))
        return out
    return []


def _format_number(value: float) -> str:
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{value:,.0f}"
