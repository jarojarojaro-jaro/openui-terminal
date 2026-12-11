"""Streaming tests: partial programs render, no truncation noise, final == full parse."""

from __future__ import annotations

from demo import DEMO_PROGRAM, make_chunks
from components import View
from render import StreamingRenderer, render_to_text
from lang import Evaluator, parse_program


def replay(chunks: list[str], finish: bool = True) -> StreamingRenderer:
    renderer = StreamingRenderer(width=92)
    for chunk in chunks:
        renderer.feed(chunk)
    if finish:
        renderer.finish()
    return renderer


def signature(view: View | None):
    if view is None:
        return None
    return (view.kind, tuple(sorted(view.props.items())), tuple(signature(child) for child in view.children))


def full_view(source: str) -> View | None:
    return Evaluator(parse_program(source)).root()


# ---------------------------------------------------------------------------
# partial programs
# ---------------------------------------------------------------------------


def test_mid_string_renders_partial_text():
    renderer = StreamingRenderer()
    view = renderer.feed('root = Card([Text("Hello wor')
    assert view is not None and view.kind == "Card"
    assert view.children[0].props["content"] == "Hello wor"
    assert renderer.errors == []


def test_mid_bracket_renders_finished_children():
    renderer = StreamingRenderer()
    view = renderer.feed('root = Card([Text("A"), Text("B"')
    assert view.kind == "Card"
    assert [child.props["content"] for child in view.children] == ["A", "B"]
    assert renderer.errors == []


def test_trailing_comma_keeps_previous_children():
    renderer = StreamingRenderer()
    view = renderer.feed('root = Card([Text("A"), ')
    assert [child.props["content"] for child in view.children] == ["A"]
    assert renderer.errors == []


def test_half_typed_statement_is_silent():
    renderer = StreamingRenderer()
    renderer.feed('root = Card([Text("A")])\nheadl')
    assert renderer.view.text() == "A"
    assert renderer.errors == []


def test_half_typed_function_and_value_are_silent():
    renderer = StreamingRenderer()
    renderer.feed('root = Card([Text("n=" + @Cou')
    assert renderer.errors == []
    assert renderer.view.kind == "Card"
    renderer.feed('nt(rows))])\nrows = [{region: "A"}]\n')
    assert renderer.view.children[0].props["content"] == "n=1"


def test_every_prefix_renders_without_error():
    renderer = StreamingRenderer()
    for index in range(0, len(DEMO_PROGRAM), 7):
        renderer.feed(DEMO_PROGRAM[index : index + 7])
    renderer.finish()
    assert renderer.errors == []


# ---------------------------------------------------------------------------
# final stream == full parse
# ---------------------------------------------------------------------------


def test_streamed_result_equals_full_parse():
    chunks = make_chunks(DEMO_PROGRAM, seed=11)
    renderer = replay(chunks)
    reference = full_view(DEMO_PROGRAM)
    assert renderer.errors == []
    assert signature(renderer.view) == signature(reference)
    assert renderer.render_text() == render_to_text(reference, width=92)


def test_char_by_char_stream_ends_identical():
    renderer = StreamingRenderer(width=92)
    for index in range(len(DEMO_PROGRAM)):
        renderer.feed(DEMO_PROGRAM[index])
    renderer.finish()
    assert renderer.errors == []
    assert signature(renderer.view) == signature(full_view(DEMO_PROGRAM))


def test_feed_returns_current_view_and_finish_is_idempotent():
    renderer = StreamingRenderer()
    returned = renderer.feed('root = Card([Text("x")])\n')
    assert returned is renderer.view
    first = renderer.finish()
    second = renderer.finish()
    assert signature(first) == signature(second)
    assert renderer.chunks_fed == 1


# ---------------------------------------------------------------------------
# language semantics while streaming
# ---------------------------------------------------------------------------


def test_duplicate_statement_later_wins_while_streaming():
    renderer = StreamingRenderer()
    renderer.feed('m = Text("first")\nroot = Card([m])\n')
    assert renderer.view.text() == "first"
    renderer.feed('m = Text("second")\n')
    assert renderer.view.text() == "second"


def test_orphan_never_appears_in_streamed_view():
    renderer = replay(['h = Text("secret")\nroot = Card([Text("shown")])\n'])
    assert "secret" not in renderer.render_text()
    assert "shown" in renderer.render_text()


def test_unresolved_reference_appears_once_defined():
    renderer = StreamingRenderer()
    view = renderer.feed('root = Card([Text("a"), later])')
    assert [child.kind for child in view.children] == ["Text"]
    assert renderer.errors == []
    renderer.feed('\nlater = Text("b")\n')
    assert renderer.view.text() == "a b"
    assert renderer.errors == []


def test_state_survives_reparse():
    renderer = StreamingRenderer()
    renderer.feed('root = Card([Text("Hi " + $name)])')
    assert renderer.view.children[0].props["content"] == "Hi "
    renderer.set_state("name", "Ann")
    assert renderer.view.children[0].props["content"] == "Hi Ann"
    renderer.feed("\n")
    renderer.finish()
    assert renderer.view.children[0].props["content"] == "Hi Ann"


def test_unknown_component_recovers_while_streaming():
    renderer = replay(['root = Card([Text("ok"), Boom("x")])\n'])
    assert renderer.view.text() == "ok"
    assert [error.code for error in renderer.errors] == ["unknown-component"]


def test_unknown_function_is_reported_and_recovers():
    renderer = StreamingRenderer()
    renderer.feed('root = Card([Text("a" + @Bogus(1))])\n')
    assert renderer.view.text() == "a"
    assert [error.code for error in renderer.errors] == ["unknown-function"]
    renderer.finish()
    assert [error.code for error in renderer.errors] == ["unknown-function"]


def test_no_root_is_quiet_until_there_is_a_program():
    renderer = StreamingRenderer()
    renderer.feed("roo")
    assert renderer.view is None
    assert renderer.errors == []
    renderer.feed('t = Card([Text("hi")])\n')
    assert renderer.view.kind == "Card"
    assert renderer.errors == []


def test_streaming_keeps_errors_of_sealed_statements():
    renderer = StreamingRenderer()
    renderer.feed('root = Card([Text("ok"), Text()])\n')
    assert [error.code for error in renderer.errors] == ["missing-required"]
    assert renderer.view.text() == "ok"
