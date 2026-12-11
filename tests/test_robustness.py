"""Robustness suite: fuzzed chunking, every error code, garbage input, widths."""

from __future__ import annotations

import random

import pytest

from demo import DEMO_PROGRAM
from lang import ERROR_CODES, Evaluator, parse_program
from render import StreamingRenderer, render_to_text


def signature(view):
    if view is None:
        return None
    return (view.kind, tuple(sorted(view.props.items())), tuple(signature(c) for c in view.children))


def reference(source: str):
    return Evaluator(parse_program(source)).root()


def random_cuts(text: str, rng: random.Random) -> list[tuple[int, int]]:
    """Random chunk boundaries biased towards small chunks."""
    cuts = []
    cursor = 0
    while cursor < len(text):
        size = rng.choice([1, 2, 3, 5, 8, 13, 21])
        cuts.append((cursor, cursor + size))
        cursor += size
    return cuts


@pytest.mark.parametrize("seed", [1, 7, 42, 99, 2024])
def test_fuzzed_chunking_converges_to_full_parse(seed):
    rng = random.Random(seed)
    renderer = StreamingRenderer(width=92)
    for start, end in random_cuts(DEMO_PROGRAM, rng):
        renderer.feed(DEMO_PROGRAM[start:end])
    renderer.finish()
    assert renderer.errors == []
    assert signature(renderer.view) == signature(reference(DEMO_PROGRAM))
    assert renderer.render_text() == render_to_text(reference(DEMO_PROGRAM), width=92)


def test_every_prefix_renders_cleanly():
    for end in range(1, len(DEMO_PROGRAM) + 1, 11):
        renderer = StreamingRenderer()
        renderer.feed(DEMO_PROGRAM[:end])
        assert renderer.errors == [], (end, renderer.errors)
        if renderer.view is not None:
            assert renderer.view.kind == "Card"


@pytest.mark.parametrize("code", [code for code in ERROR_CODES if code != "runtime-error"])
def test_each_error_code_is_reachable(code):
    sources = {
        "unknown-component": 'root = Card([Nope()])',
        "missing-required": 'root = Card([Text()])',
        "type-mismatch": 'root = Card([Text(1)])',
        "excess-args": 'root = Card([Divider(1)])',
        "unknown-function": 'root = Card([Text("a" + @Nope())])',
        "no-root": 'x = Text("a")',
        "parse-failed": 'root = ???',
        "inline-reserved": 'query Q { rows }\nroot = Card([Text("a")])',
    }
    evaluator = Evaluator(parse_program(sources[code]))
    evaluator.root()
    assert code in [error.code for error in evaluator.errors]


def test_runtime_error_on_reference_cycle():
    evaluator = Evaluator(parse_program("a = b\nb = a\nroot = Card([a])\n"))
    evaluator.root()
    assert [error.code for error in evaluator.errors] == ["runtime-error"]


def test_error_codes_are_all_defined():
    assert set(ERROR_CODES) == {
        "unknown-component", "missing-required", "type-mismatch", "excess-args",
        "unknown-function", "no-root", "parse-failed", "runtime-error", "inline-reserved",
    }


@pytest.mark.parametrize(
    "source",
    [
        "",
        "   \n\n// only comments\n# and hashes\n",
        "root =",
        "root = Card(",
        'root = Card(["unclosed',
        "root = @",
        "root = Card([Text(])",
        "= 5",
        "root = Card([Text(\"a\")])\n]]]\n)))",
        "root = Card([{a: [1, {b: 2}]]})",
        "root = Card([Text(\"a\")]) trailing garbage",
        "\x00\x01 root = 5",
    ],
)
def test_garbage_input_never_crashes(source):
    renderer = StreamingRenderer()
    renderer.feed(source)
    renderer.finish()
    assert isinstance(renderer.errors, list)


def test_garbage_streamed_byte_by_byte_never_crashes():
    rng = random.Random(5)
    for _ in range(10):
        source = "".join(rng.choice("root=Card([Text(\"a\"),])\n{}0123@$\"'") for _ in range(120))
        renderer = StreamingRenderer()
        for char in source:
            renderer.feed(char)
        renderer.finish()
        assert isinstance(renderer.errors, list)


def test_narrow_width_render_does_not_crash():
    view = reference(DEMO_PROGRAM)
    for width in (40, 60, 120):
        text = render_to_text(view, width=width)
        assert "Q4 Revenue Review" in text


def test_demo_program_size_and_chunk_count():
    # A deterministic demo: the numbers quoted in the README.
    from demo import make_chunks

    chunks = make_chunks(DEMO_PROGRAM)
    assert len(DEMO_PROGRAM) == 1449
    assert len(chunks) == 172
    assert "".join(chunks) == DEMO_PROGRAM


def test_empty_renderer_state():
    renderer = StreamingRenderer()
    assert renderer.view is None
    assert renderer.errors == []
    assert renderer.render_text() == ""
    assert renderer.finish() is None


def test_single_unresolved_name_renders_empty_card():
    renderer = StreamingRenderer()
    renderer.feed("root = Card([later])\n")
    assert renderer.view is not None and renderer.view.children == []
    assert renderer.errors == []
