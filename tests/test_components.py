"""Component + rendering tests: validation, error recovery, rich output, demo."""

from __future__ import annotations

from demo import DEMO_PROGRAM
from lang import Evaluator, parse_program
from render import StreamingRenderer, render_to_text, render_view


def evaluate(source: str):
    evaluator = Evaluator(parse_program(source))
    return evaluator.root(), evaluator


def codes(source: str) -> list[str]:
    return [error.code for error in evaluate(source)[1].errors]


# ---------------------------------------------------------------------------
# validation / error recovery
# ---------------------------------------------------------------------------


def test_unknown_component_is_dropped_rest_renders():
    view, evaluator = evaluate('root = Card([Text("ok"), Nope("x"), Text("still here")])\n')
    assert view.text() == "ok still here"
    assert [error.code for error in evaluator.errors] == ["unknown-component"]
    assert evaluator.errors[0].component == "Nope"
    assert evaluator.errors[0].hint


def test_missing_required_prop_drops_one_component():
    view, evaluator = evaluate('root = Card([Text("a"), Text(), Text("b")])\n')
    assert view.text() == "a b"
    assert [error.code for error in evaluator.errors] == ["missing-required"]
    assert evaluator.errors[0].component == "Text"


def test_type_mismatch_drops_the_bad_component():
    view, evaluator = evaluate('root = Card([Text(123), Text("survives")])\n')
    assert view.text() == "survives"
    assert [error.code for error in evaluator.errors] == ["type-mismatch"]
    assert "Text.content" in evaluator.errors[0].message


def test_invalid_enum_value_is_a_type_mismatch():
    assert codes('root = Card([Tag("x", "shiny")])\n') == ["type-mismatch"]
    assert codes('root = Card([Metric("m", 1, "sideways")])\n') == ["type-mismatch"]


def test_excess_args_drops_the_component():
    view, evaluator = evaluate('root = Card([Text("a", "b"), Divider()])\n')
    assert [child.kind for child in view.children] == ["Divider"]
    assert [error.code for error in evaluator.errors] == ["excess-args"]


def test_bad_table_column_drops_table_only():
    source = 'root = Card([Text("a"), Table([{label: "L"}], []), Text("b")])\n'
    view, evaluator = evaluate(source)
    assert view.text() == "a b"
    assert codes(source) == ["type-mismatch"]


def test_non_object_row_is_skipped_and_table_still_renders():
    source = (
        'root = Card([Table([{label: "N", key: "n"}], [{n: 1}, 7])])\n'
    )
    view, evaluator = evaluate(source)
    table = view.find("Table")[0]
    assert table.props["rows"] == [{"n": 1}]
    assert [error.code for error in evaluator.errors] == ["type-mismatch"]


def test_bad_series_is_skipped():
    source = (
        'root = Card([BarChart(["A"], [{name: "ok", values: [1, 2]}, {name: "bad", values: "nope"}])])\n'
    )
    view, evaluator = evaluate(source)
    series = view.find("BarChart")[0].props["series"]
    assert [item["name"] for item in series] == ["ok"]
    assert [error.code for error in evaluator.errors] == ["type-mismatch"]


def test_unresolved_child_is_silently_skipped():
    view, evaluator = evaluate('root = Card([Text("a"), missing_thing])\n')
    assert view.text() == "a"
    assert evaluator.errors == []


# ---------------------------------------------------------------------------
# view structure
# ---------------------------------------------------------------------------


def test_card_title_subtitle_and_nested_children():
    view, evaluator = evaluate('root = Card([Stack([Text("a"), Text("b")], "col", 2)], "T", "S")\n')
    assert evaluator.errors == []
    assert view.props == {"title": "T", "subtitle": "S"}
    stack = view.children[0]
    assert stack.kind == "Stack" and stack.props == {"direction": "col", "gap": 2}
    assert [child.props["content"] for child in stack.children] == ["a", "b"]


def test_stack_defaults():
    view, _ = evaluate('root = Card([Stack([Text("a")])])\n')
    assert view.children[0].props == {"direction": "col", "gap": 1}


def test_demo_program_is_clean_and_complete():
    renderer = StreamingRenderer()
    renderer.feed(DEMO_PROGRAM)
    view = renderer.finish()
    assert renderer.errors == []
    assert view.kind == "Card"
    kinds = [child.kind for child in view.children]
    assert kinds == ["Header", "Text", "Divider", "Stack", "Stack", "Table", "BarChart", "Progress", "Tag", "Text"]
    assert Evaluator(parse_program(DEMO_PROGRAM)).resolve("totals") == 1336000

    headline = view.children[1]
    assert "record quarter" in headline.props["content"]  # later duplicate won
    assert "quarter over quarter" not in headline.props["content"]

    table = view.find("Table")[0]
    assert [row["region"] for row in table.props["rows"]] == ["North America", "EMEA", "APAC", "LATAM"]

    tags = view.find("Stack")[1].children
    assert [tag.props["label"] for tag in tags] == ["North America", "EMEA"]  # @Filter > 250k

    assert view.find("Progress")[0].props["percent"] == 92
    assert "orphan" not in renderer.render_text()


def test_demo_render_mentions_derived_values():
    text = render_to_text(evaluate(DEMO_PROGRAM)[0], width=96)
    assert "4 regions · $1.34M total" in text
    assert "620,000" in text
    assert "92%" in text


# ---------------------------------------------------------------------------
# rich output
# ---------------------------------------------------------------------------


def test_rich_render_smoke():
    from rich.console import Console

    view, _ = evaluate(DEMO_PROGRAM)
    console = Console(record=True, width=100)
    console.print(render_view(view))
    output = console.export_text()
    assert "Q4 Revenue Review" in output
    assert "620,000" in output
    assert "■ 2025" in output
    assert "Quota attainment" in output
    assert "╭" in output and "╰" in output


def test_empty_views_render_cleanly():
    assert render_to_text(None) == ""
    view, _ = evaluate('root = Card([])\n')
    assert "(empty)" in render_to_text(view)


def test_render_to_text_has_no_ansi_codes():
    text = render_to_text(evaluate(DEMO_PROGRAM)[0], width=80)
    assert "\x1b[" not in text
