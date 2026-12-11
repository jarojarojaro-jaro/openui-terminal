"""Language-level tests: literals, operators, refs, built-ins, state, errors."""

from __future__ import annotations

import pytest

from lang import Evaluator, parse_program


def root_of(source: str, state: dict | None = None):
    program = parse_program(source)
    evaluator = Evaluator(program, state)
    return evaluator.root(), evaluator


def value_of(source: str, name: str, state: dict | None = None):
    evaluator = Evaluator(parse_program(source), state)
    return evaluator.resolve(name), evaluator


ROWS = """
rows = [
    {region: "North America", revenue: 620000, growth: "+22%"},
    {region: "EMEA", revenue: 410000, growth: "+14%"},
    {region: "APAC", revenue: 210000, growth: "+9%"},
    {region: "LATAM", revenue: 96000, growth: "+31%"},
]
"""


def test_literals_operators_and_precedence():
    view, evaluator = root_of(
        'root = Card([Text("n=" + 2 * 3 + "/" + (1 + 1)), Text(true ? "yes" : "no"), Text(false || "fallback")])'
    )
    assert evaluator.errors == []
    assert view.text().split()[:3] == ["n=6/2", "yes", "fallback"]
    assert view.children[0].props["content"] == "n=6/2"


def test_string_concatenation_with_numbers_and_null():
    view, evaluator = root_of('root = Card([Text("v" + 2.5), Text("x" + null)])')
    assert view.children[0].props["content"] == "v2.5"
    assert view.children[1].props["content"] == "x"
    assert evaluator.errors == []


def test_member_access_index_and_length():
    source = ROWS + 'root = Card([Text(rows[0].region), Text(rows.length + " rows"), Text(rows[1]["growth"])])'
    view, evaluator = root_of(source)
    assert evaluator.errors == []
    assert view.children[0].props["content"] == "North America"
    assert view.children[1].props["content"] == "4 rows"
    assert view.children[2].props["content"] == "+14%"


def test_list_mapping_rows_field():
    source = ROWS + "names = rows.region\nroot = Card([Text(names[0] + '|' + names[3]), Text(@Count(names) + ' mapped')])"
    view, evaluator = root_of(source)
    assert evaluator.errors == []
    assert view.children[0].props["content"] == "North America|LATAM"
    assert view.children[1].props["content"] == "4 mapped"


@pytest.mark.parametrize(
    "expression, expected",
    [
        ('@Filter(rows, "region", "contains", "a")', 4),  # every region has an 'a'
        ('@Filter(rows, "revenue", ">", 250000)', 2),
        ('@Filter(rows, "revenue", ">=", 410000)', 2),
        ('@Filter(rows, "revenue", "<", 210000)', 1),
        ('@Filter(rows, "revenue", "<=", 210000)', 2),
        ('@Filter(rows, "region", "==", "EMEA")', 1),
        ('@Filter(rows, "region", "!=", "EMEA")', 3),
    ],
)
def test_filter_operators(expression, expected):
    source = ROWS + f"picked = {expression}\n"
    picked, evaluator = value_of(source, "picked")
    assert evaluator.errors == []
    assert len(picked) == expected


def test_aggregates_and_round():
    source = ROWS + """\
total = @Sum(rows, "revenue")
avg = @Avg(rows, "revenue")
lo = @Min(rows, "revenue")
hi = @Max(rows, "revenue")
count = @Count(rows)
first = @First(rows)
last = @Last(rows)
rounded = @Round(total / 1000000, 2)
"""
    assert value_of(source, "total")[0] == 1336000
    assert value_of(source, "avg")[0] == 334000
    assert value_of(source, "lo")[0] == 96000
    assert value_of(source, "hi")[0] == 620000
    assert value_of(source, "count")[0] == 4
    assert value_of(source, "first")[0]["region"] == "North America"
    assert value_of(source, "last")[0]["region"] == "LATAM"
    assert value_of(source, "rounded")[0] == 1.34


def test_sort_ascending_and_descending():
    source = ROWS + 'up = @Sort(rows, "revenue")\ndown = @Sort(rows, "revenue", "desc")\n'
    up, errors = value_of(source, "up")
    down, _ = value_of(source, "down")
    assert errors.errors == []
    assert [row["revenue"] for row in up] == [96000, 210000, 410000, 620000]
    assert [row["revenue"] for row in down] == [620000, 410000, 210000, 96000]


def test_each_binds_item_and_index():
    source = ROWS + 'tags = @Each(rows, "r", Tag(r.region, "info"))\nroot = Card([Stack(tags, "row", 1)])\n'
    view, evaluator = root_of(source)
    assert evaluator.errors == []
    tags = view.children[0].children
    assert [tag.props["label"] for tag in tags] == ["North America", "EMEA", "APAC", "LATAM"]
    assert all(tag.kind == "Tag" for tag in tags)


def test_each_template_can_use_index():
    source = 'root = Card([Stack(@Each(["a", "b"], "x", Text(x + "#" + index)), "col", 0)])'
    view, evaluator = root_of(source)
    assert evaluator.errors == []
    assert [child.props["content"] for child in view.children[0].children] == ["a#0", "b#1"]


def test_unknown_function_is_null_plus_error():
    value, evaluator = value_of("x = @Nope(1, 2)\n", "x")
    assert value is None
    assert [error.code for error in evaluator.errors] == ["unknown-function"]
    assert evaluator.errors[0].hint


def test_duplicates_later_wins_and_orphans_are_not_rendered():
    source = """\
msg = Text("first")
root = Card([msg])
msg = Text("second")
hidden = Text("orphan")
"""
    view, evaluator = root_of(source)
    assert evaluator.errors == []
    assert view.text() == "second"
    assert "orphan" not in view.text()


def test_unresolved_reference_renders_nothing_without_error():
    view, evaluator = root_of('root = Card([Text("a"), later])\nlater = Text("b")\n')
    assert evaluator.errors == []
    assert view.text() == "a b"
    view, evaluator = root_of('root = Card([Text("a"), missing])')
    assert evaluator.errors == []
    assert view.text() == "a"


def test_reference_cycle_reports_runtime_error():
    view, evaluator = root_of("a = b\nb = a\nroot = Card([a])\n")
    assert any(error.code == "runtime-error" for error in evaluator.errors)


def test_state_reads_null_until_host_sets_it():
    view, evaluator = root_of('root = Card([Text("hi " + $user)])')
    assert view.children[0].props["content"] == "hi "
    view, evaluator = root_of('root = Card([Text("hi " + $user)])', state={"user": "Ann"})
    assert view.children[0].props["content"] == "hi Ann"


def test_no_root_reports_error():
    view, evaluator = root_of('t = Text("x")\n')
    assert view is None
    assert [error.code for error in evaluator.errors] == ["no-root"]


def test_first_root_component_is_the_entry_without_root_statement():
    view, evaluator = root_of('a = Text("x")\nb = Card([a])\n')
    assert view is not None and view.kind == "Card"
    assert evaluator.errors == []


def test_query_block_is_reserved_not_rendered():
    source = 'query Revenue { rows }\nroot = Card([Text("ok")])\n'
    view, evaluator = root_of(source)
    assert view.text() == "ok"
    assert [error.code for error in evaluator.errors] == ["inline-reserved"]


def test_comments_and_blank_lines_are_ignored():
    view, evaluator = root_of('// leading\n\nroot = Card([Text("a")])  # trailing\n')
    assert evaluator.errors == []
    assert view.text() == "a"


def test_parse_failure_drops_one_statement_only():
    view, evaluator = root_of('broken = (1 +\nroot = Card([Text("survives")])\n')
    assert view.text() == "survives"
    assert [error.code for error in evaluator.errors] == ["parse-failed"]
