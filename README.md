# OpenUI Lang — streaming terminal renderer

A pure-Python implementation of the [OpenUI Lang](https://github.com/thesysdev/openui)
programming model that renders components in the terminal — and, more importantly,
**renders while the text is still arriving**.

Feed it a model response chunk by chunk and the interface assembles itself in front
of the viewer: a `Card` appears the moment `root = Card([` is typed, text fills in
mid-word, tables gain rows as the data statement resolves, `@Each` tags pop in one by
one. No browser, no JavaScript, no network calls — one process, `rich`, and a parser
that is happy with every prefix of a program.

```
╭──────────────────────────────────────────────────────────────────────────────╮
│ Q4 Revenue Review                                                            │
│ OpenUI Lang · streaming terminal renderer                                    │
│ Revenue grew 18% QoQ — a record quarter, driven by enterprise renewals.      │
│ ──────────────────────────────────────────────────────────────────────────── │
│ Revenue                    Churn                    NPS                      │
│ $1.24M  ▲                  2.1%  ▼                  61  ▲                    │
│  North America        EMEA                                                   │
│ Region          Revenue   Growth                                             │
│ ─────────────────────────────────                                            │
│ North America   620,000   +22%                                               │
│ EMEA            410,000   +14%                                               │
│ APAC            210,000   +9%                                                │
│ LATAM           96,000    +31%                                               │
│ Oct ███████████████ 312          █████████████ 280                            │
│ Nov ███████████████████ 388      ███████████████ 310                          │
│ Dec ██████████████████████████ 540 ███████████████████ 402                    │
│ ■ 2025   ■ 2024                                                              │
│ Quota attainment                                                             │
│ ██████████████████████████░░  92%                                            │
│  Best quarter on record                                                      │
│ 4 regions · $1.34M total                                                     │
╰──────────────────────────────────────────────────────────────────────────────╯
```

## What it is

- **A language front-end.** Lexer → recursive-descent parser → evaluator for the
  OpenUI Lang statement/expression/component core (`lang.py`).
- **A rendering library.** `StreamingRenderer.feed(chunk)` reparses the accumulated
  prefix and returns the current view tree; `.finish()` returns the final
  `root_view` (`render.py`).
- **A demo.** `demo.py` replays a canned 1,449-character model response in 172
  irregular chunks and redraws the UI after every chunk.
- **A test suite.** 91 pytest cases: partial programs, duplicates, orphans,
  unresolved references, every built-in function, every error code, fuzzed
  chunkings, and a property that the streamed result is byte-identical to a full
  parse.

## Run it

```bash
pip install rich pytest

python demo.py             # live TUI (redraws while the "model" streams)
python demo.py --plain     # snapshot frames — good for recordings / CI
python demo.py --no-delay  # skip the per-chunk sleep
python -m pytest tests/ -q
```

`demo.py` needs no arguments and no network. If `rich` is missing, the renderer
falls back to plain ANSI/`#`-bar output — the only hard dependencies are the
standard library (rich is optional, pytest is test-only).

Library use:

```python
from render import StreamingRenderer

renderer = StreamingRenderer(width=100)
for chunk in model_stream():
    view = renderer.feed(chunk)       # reparse + render, right now
    redraw(view)                      # your terminal loop
root_view = renderer.finish()         # final tree, same result as a full parse
print(renderer.errors)                # list[LangError] — empty for a clean program
```

`renderer.set_state("name", value)` supplies a value for a `$name` slot; reparsing
never overwrites it.

## The language, implemented

Statements are `name = expression`, one per line; blank lines and `//` or `#`
comments are ignored. Expressions may wrap across lines inside `(`, `[`, `{`.
References may point forward, a later duplicate wins, and anything unreachable
from `root` is never rendered.

```python
root = Card([
    Header("Q4 Revenue Review", "streamed from a model"),
    Stack(@Each(@Filter(rows, "revenue", ">", 250000), "r", Tag(r.region, "success")), "row", 1),
    Table([{label: "Region", key: "region"}], @Sort(rows, "revenue", "desc")),
    BarChart(["Oct", "Nov"], [{name: "2025", values: [312, 388]}]),
    Progress("Quota attainment", 92),
])

rows = [{region: "North America", revenue: 620000}, {region: "EMEA", revenue: 410000}]
```

Values: strings, numbers, booleans, `null`, lists, and objects
(`{label: "Region", key: "region"}` — a small extension needed by the `Table`
column and `BarChart` series schemas). Operators: `+ - * / %`, `== != > < >= <=`,
`&& || !`, ternary `cond ? a : b`; `+` concatenates when either side is a string.
Access: `a.field`, `a[i]`, `list.length`, and `rows.field` maps a field over a list.

Built-ins: `@Count @Sum @Avg @Min @Max @First @Last @Filter @Sort @Round @Abs
@Floor @Ceil @Each`. `@Filter` supports `== != > < >= <= contains`; `@Sort` takes an
optional `"desc"`; `@Each(list, "item", template)` binds `item` and `index`.

### Component library

| Component | Props (positional, required first) | Renders as |
|---|---|---|
| `Card` | `children[]`, `title?`, `subtitle?` | rounded titled frame — the root |
| `Header` | `title`, `subtitle?` | bold heading + dim subtitle |
| `Text` | `content` | paragraph |
| `Divider` | — | horizontal rule |
| `Metric` | `label`, `value`, `trend?` (`'up'\|'down'`) | label, big number, ▲/▼ |
| `Table` | `columns[]`, `rows[]` | table with `label`/`key` columns |
| `BarChart` | `labels[]`, `series[]` (`{name, values}`) | scaled `█` bars + legend |
| `Stack` | `children[]`, `direction?` (`'col'\|'row'`), `gap?` | column/row layout |
| `Tag` | `label`, `tone?` (`info\|success\|warning\|danger`) | coloured pill |
| `Progress` | `label`, `percent` | 30-cell bar + percentage |

## Streaming model

After **every** chunk the accumulated text is lexed and parsed from scratch.
Three properties make every prefix renderable:

1. **Truncation-safe lexing** — a string that is still open at EOF is closed with
   its partial content: `Text("Hello wor` renders `Hello wor`.
2. **Truncation-safe parsing** — bracketed sequences stop cleanly at EOF, a
   dangling operator yields its left side, and a half-typed `@Fun`/value at the
   stream head becomes `null` instead of an exception.
3. **Provisional errors** — a statement that has not yet ended with a newline is
   *unsealed*; its errors are held back until the chunk that seals it (or until
   `finish()`). So the viewer never sees "missing prop" flash while a call is
   still being typed, while a genuinely broken sealed statement reports normally.

When the stream ends, the parsed prefix is the whole program, so the final tree is
identical to parsing the full text in one go — asserted by tests, including
character-by-character streaming.

## Spec coverage

| OpenUI Lang feature | Status | Notes |
|---|---|---|
| `name = expression` statements | ✅ | one per line, `//` and `#` comments |
| literals (string, number, bool, null, list) | ✅ | escapes supported |
| object literals | ✅ | extension required by `Table`/`BarChart` schemas |
| forward references | ✅ | unresolved names render nothing |
| duplicate statements | ✅ | later definition wins |
| orphan elision | ✅ | unreachable values never evaluated or rendered |
| arithmetic / comparison / logical / ternary operators | ✅ | precedence climbing parser |
| string concatenation with `+` | ✅ | number/scalar coercion included |
| `a.field`, `a[i]`, `list.length`, `rows.field` mapping | ✅ | also on strings/dicts |
| `@Count @Sum @Avg @Min @Max @First @Last` | ✅ | numeric aggregates |
| `@Filter` (`== != > < >= <= contains`) | ✅ | string ops case-insensitive for `contains` |
| `@Sort` (`"desc"` optional) | ✅ | stable |
| `@Round @Abs @Floor @Ceil` | ✅ | |
| `@Each(list, "item", template)` | ✅ | binds `item` and `index` |
| `$state` reads | ⚠️ partial | read-only; host sets values via `set_state`, there are no input widgets |
| streaming / prefix rendering | ✅ | reparse per chunk, truncation-safe |
| error model (8 codes + reserved) | ✅ | code, statementId, component, message, hint |
| `root` resolution / entry component | ✅ | explicit `root`, else first `Card` |
| **queries** (`query ...`) | ❌ out of scope | skipped, reported as `inline-reserved` |
| **mutations** (`mutation ...`) | ❌ out of scope | skipped, reported as `inline-reserved` |
| **actions** (`action ...`) | ❌ out of scope | skipped, reported as `inline-reserved` |
| state writes / events / interactivity | ❌ out of scope | terminal MVP is a renderer, not an app runtime |
| tool calls, HTTP data binding, auth | ❌ out of scope | data comes from the program itself |

### Error model

Each error is `LangError(code, statement_id, component, message, hint)`. The
smallest broken piece is dropped and the rest still renders:

| Code | Trigger | Recovery |
|---|---|---|
| `unknown-component` | `Nope(...)` | component dropped |
| `missing-required` | `Text()` | component dropped |
| `type-mismatch` | `Text(123)`, bad enum, bad row | component/row dropped |
| `excess-args` | `Divider(1)` | component dropped |
| `unknown-function` | `@Nope(...)` | expression is `null` |
| `parse-failed` | malformed statement | that statement dropped |
| `runtime-error` | reference cycle, bad arithmetic | expression is `null` |
| `no-root` | no `Card` entry point | nothing rendered |
| `inline-reserved` | `query`/`mutation`/`action` | block skipped |

## Demo response

`DEMO_PROGRAM` in `demo.py` is a quarterly-review card. It deliberately contains:

- a **forward reference** (`headline` is used in `root` before its statement),
- a **duplicate** (`headline` defined twice — the second, more specific sentence
  wins, which you can watch happen mid-stream),
- an **orphan** (`orphan_note`) that never renders,
- `@Filter` + `@Each` producing the region tags,
- `@Sort` ordering table rows by revenue,
- `@Sum`/`@Round`/`@Count` feeding the caption.

`demo-output.txt` is a captured `python demo.py --plain --no-delay` run: snapshot
frames at 12/25/40/55/70/85 % plus the final frame and a clean "0 errors" line.

## Layout

```
lang.py                 lexer, parser, evaluator, error model   (~1.2k lines)
components.py           component schemas + View tree
render.py               rich renderer, plain fallback, StreamingRenderer
demo.py                 canned response, chunker, live TUI + snapshots
tests/                  91 pytest cases
demo-output.txt         captured demo run
```

## Provenance & AI disclosure

Built for the **Burn The Chat — Renderer track** hackathon as an MVP
implementation of the OpenUI Lang spec (`spec/language.md` in
`thesysdev/openui`). The code was written from scratch for this project by an AI
agent (Hermes Agent, Nous Research) working under human direction; no upstream
source code was copied. The specification text was used as the behavioural
reference. Everything here is original Python, `rich`-only for presentation.

Authored December 2026. Ideas and review: the operator; implementation: Hermes.

## License

MIT — see [LICENSE](LICENSE).
