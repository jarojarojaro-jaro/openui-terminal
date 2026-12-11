"""OpenUI Lang (MVP subset) — lexer, parser and evaluator.

Language rules implemented
--------------------------
* one statement per line: ``name = expression`` (blank lines and ``//`` / ``#``
  comments ignored, newlines inside brackets belong to the expression),
* literals: strings (single/double quotes, escapes), numbers, booleans, null,
  lists, objects (``{label: "Region", key: "region"}``),
* references may appear before their statement; unresolved names render
  nothing; duplicate definitions: the later one wins,
* operators: ``+ - * / %``, comparisons, ``&& || !``, ternary ``? :``;
  ``+`` joins strings when either side is a string,
* member access ``a.field``, ``a[i]``, ``list.length``; ``rows.field`` maps the
  field over a list,
* built-ins ``@Count @Sum @Avg @Min @Max @First @Last @Filter @Sort @Round
  @Abs @Floor @Ceil @Each``; unknown ``@Name`` yields null + ``unknown-function``,
* state reads ``$name`` (null until the host sets it),
* streaming: incomplete trailing tokens are tolerated (unterminated strings are
  closed by the lexer, bracketed sequences stop cleanly at EOF, a trailing
  operator yields the left-hand side), so every prefix of a program renders,
* error model: each error carries code, statementId, component, message, hint;
  the smallest broken piece is dropped and the rest still renders.

Queries, mutations and actions are out of scope for this MVP: they are skipped
and reported as ``inline-reserved``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from components import COMPONENTS, ROOT_COMPONENTS, View

# --------------------------------------------------------------------------
# AST
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Lit:
    value: Any


@dataclass(frozen=True)
class Ref:
    name: str


@dataclass(frozen=True)
class StateRef:
    name: str


@dataclass(frozen=True)
class ListExpr:
    items: tuple[Any, ...]


@dataclass(frozen=True)
class ObjectExpr:
    pairs: tuple[tuple[str, Any], ...]


@dataclass(frozen=True)
class Call:
    name: str
    args: tuple[Any, ...]
    function: bool = False


@dataclass(frozen=True)
class Member:
    obj: Any
    name: str


@dataclass(frozen=True)
class Index:
    obj: Any
    index: Any


@dataclass(frozen=True)
class Unary:
    op: str
    operand: Any


@dataclass(frozen=True)
class Binary:
    op: str
    left: Any
    right: Any


@dataclass(frozen=True)
class Ternary:
    cond: Any
    then: Any
    otherwise: Any


@dataclass(frozen=True)
class Statement:
    name: str
    expr: Any
    line: int = 0
    sealed: bool = True

    @property
    def id(self) -> str:
        return self.name


@dataclass
class Program:
    statements: list[Statement]
    errors: list["LangError"]

    def source_names(self) -> list[str]:
        return [stmt.name for stmt in self.statements]


# --------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------

ERROR_CODES = (
    "unknown-component",
    "missing-required",
    "type-mismatch",
    "excess-args",
    "unknown-function",
    "no-root",
    "parse-failed",
    "runtime-error",
    "inline-reserved",
)


@dataclass
class LangError:
    code: str
    statement_id: str = ""
    component: str = ""
    message: str = ""
    hint: str = ""

    def __str__(self) -> str:
        where = self.component or self.statement_id or "-"
        hint = f" — hint: {self.hint}" if self.hint else ""
        return f"[{self.code}] {where}: {self.message}{hint}"


class ParseError(Exception):
    def __init__(self, message: str, position: int = 0) -> None:
        super().__init__(message)
        self.message = message
        self.position = position


class _Missing:
    def __repr__(self) -> str:  # pragma: no cover
        return "<unresolved>"

    def __bool__(self) -> bool:
        return False


class _Invalid:
    def __repr__(self) -> str:  # pragma: no cover
        return "<invalid>"

    def __bool__(self) -> bool:
        return False


MISSING = _Missing()
INVALID = _Invalid()

# --------------------------------------------------------------------------
# Lexer
# --------------------------------------------------------------------------

PUNCT = set("()[]{},:.")
TWO_CHAR_OPS = {"==", "!=", ">=", "<=", "&&", "||"}
ONE_CHAR_OPS = set("><+-*/%!=?")
ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'"}
RESERVED_BLOCKS = {"query", "mutation", "action"}
PRECEDENCE = (("||",), ("&&",), ("==", "!="), ("<", ">", "<=", ">="), ("+", "-"), ("*", "/", "%"))


@dataclass
class Token:
    kind: str  # ident|string|number|bool|null|func|state|op|punct|newline|eof
    value: Any
    text: str
    pos: int
    closed: bool = True


def tokenize(src: str) -> list[Token]:
    """Lex a (possibly partial) program into tokens.

    An unterminated string at EOF is returned as a closed string holding the
    text read so far — that is what makes mid-string streaming render.
    """
    tokens: list[Token] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch == "\n":
            tokens.append(Token("newline", "\n", "\n", i))
            i += 1
            continue
        if ch in " \t\r":
            i += 1
            continue
        if ch == "#" or src.startswith("//", i):
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch in "\"'":
            quote, start, i = ch, i, i + 1
            buf: list[str] = []
            closed = False
            while i < n:
                cur = src[i]
                if cur == "\\" and i + 1 < n:
                    buf.append(ESCAPES.get(src[i + 1], src[i + 1]))
                    i += 2
                    continue
                if cur == quote:
                    closed = True
                    i += 1
                    break
                buf.append(cur)
                i += 1
            tokens.append(Token("string", "".join(buf), src[start:i], start, closed))
            continue
        if ch.isdigit():
            start = i
            while i < n and src[i].isdigit():
                i += 1
            is_float = False
            if i + 1 < n and src[i] == "." and src[i + 1].isdigit():
                is_float = True
                i += 1
                while i < n and src[i].isdigit():
                    i += 1
            text = src[start:i]
            tokens.append(Token("number", float(text) if is_float else int(text), text, start))
            continue
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and (src[i].isalnum() or src[i] == "_"):
                i += 1
            word = src[start:i]
            if word in ("true", "false"):
                tokens.append(Token("bool", word == "true", word, start))
            elif word == "null":
                tokens.append(Token("null", None, word, start))
            else:
                tokens.append(Token("ident", word, word, start))
            continue
        if ch in "$@":
            start = i
            i += 1
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            word = src[i:j]
            if not word:
                tokens.append(Token("punct", ch, ch, start))
                continue
            tokens.append(Token("state" if ch == "$" else "func", word, src[start:j], start))
            i = j
            continue
        two = src[i : i + 2]
        if two in TWO_CHAR_OPS:
            tokens.append(Token("op", two, two, i))
            i += 2
            continue
        if ch in ONE_CHAR_OPS:
            tokens.append(Token("op", ch, ch, i))
            i += 1
            continue
        if ch in PUNCT:
            tokens.append(Token("punct", ch, ch, i))
            i += 1
            continue
        i += 1  # unknown character: ignore, streaming friendly
    tokens.append(Token("eof", None, "", n))
    return _fold_newlines(tokens)


def _fold_newlines(tokens: list[Token]) -> list[Token]:
    """Drop newline tokens inside brackets, except where a new statement starts.

    Expressions may wrap lines inside ``( [ {``; but a line that begins with
    ``name =`` is a new statement even if a previous bracket was left open
    (that also stops one broken statement from swallowing the rest of the file).
    """
    out: list[Token] = []
    depth = 0
    for index, tok in enumerate(tokens):
        if tok.kind == "punct" and tok.value in "([{":
            depth += 1
        elif tok.kind == "punct" and tok.value in ")]}":
            depth = max(0, depth - 1)
        if tok.kind == "newline" and depth > 0:
            following = next(
                (tokens[j] for j in range(index + 1, len(tokens)) if tokens[j].kind != "newline"),
                tokens[-1],
            )
            after = next(
                (tokens[j] for j in range(index + 2, len(tokens)) if tokens[j].kind != "newline"),
                tokens[-1],
            )
            if following.kind == "ident" and after.kind == "op" and after.value == "=":
                depth = 0  # statement boundary: keep the newline
            else:
                continue
        out.append(tok)
    return out


# --------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------


class Parser:
    def __init__(self, tokens: list[Token], source: str = "", partial: bool = False) -> None:
        self.tokens = tokens
        self.source = source
        self.partial = partial
        self.i = 0
        self.errors: list[LangError] = []

    def line_of(self, pos: int) -> int:
        return self.source.count("\n", 0, max(0, pos)) + 1

    # -- token helpers ----------------------------------------------------
    def tok(self, offset: int = 0) -> Token:
        idx = min(self.i + offset, len(self.tokens) - 1)
        return self.tokens[idx]

    def at_end(self) -> bool:
        return self.tok().kind == "eof"

    def advance(self) -> Token:
        tok = self.tok()
        if tok.kind != "eof":
            self.i += 1
        return tok

    def match_punct(self, *values: str) -> bool:
        tok = self.tok()
        if tok.kind == "punct" and tok.value in values:
            self.advance()
            return True
        return False

    def match_op(self, *values: str) -> bool:
        tok = self.tok()
        if tok.kind == "op" and tok.value in values:
            self.advance()
            return True
        return False

    def skip_line(self) -> None:
        while not self.at_end() and self.tok().kind != "newline":
            self.advance()
        if self.tok().kind == "newline":
            self.advance()

    # -- program ----------------------------------------------------------
    def parse_program(self) -> Program:
        statements: list[Statement] = []
        while not self.at_end():
            tok = self.tok()
            if tok.kind == "newline":
                self.advance()
                continue
            if tok.kind == "ident" and self.tok(1).kind == "op" and self.tok(1).value == "=":
                self._statement(statements)
                continue
            if tok.kind == "ident" and tok.value in RESERVED_BLOCKS:
                self.errors.append(
                    LangError(
                        "inline-reserved",
                        tok.value,
                        "",
                        f"'{tok.value}' block skipped: out of scope in this MVP",
                        "queries, mutations and actions are reserved by the spec, not rendered here",
                    )
                )
                self.skip_line()
                continue
            if self.partial and self.tok(1).kind == "eof":
                break  # a trailing half-typed identifier is just the next chunk's statement
            self.errors.append(
                LangError(
                    "parse-failed",
                    f"L{self.line_of(tok.pos)}",
                    "",
                    f"expected 'name = expression', got '{tok.text}'",
                    "one statement per line; use // or # for comments",
                )
            )
            self.skip_line()
        return Program(statements, self.errors)

    def _statement(self, statements: list[Statement]) -> None:
        name = self.advance().value
        self.advance()  # '='
        line = self.line_of(self.tok().pos)
        try:
            expr = self.parse_expr()
        except ParseError as exc:
            if self.partial and self.at_end():
                self.skip_line()
                return  # truncated tail: wait for the next chunk
            self.errors.append(
                LangError("parse-failed", name, "", f"cannot parse expression: {exc.message}", "check brackets and literals")
            )
            self.skip_line()
            return
        if self.tok().kind not in ("newline", "eof"):
            self.errors.append(
                LangError(
                    "parse-failed",
                    name,
                    "",
                    f"unexpected '{self.tok().text}' after expression",
                    "one statement per line",
                )
            )
            self.skip_line()
            return
        sealed = self.tok().kind == "newline"
        if sealed:
            self.advance()
        statements.append(Statement(name, expr, line, sealed))

    # -- expressions ------------------------------------------------------
    def parse_expr(self) -> Any:
        cond = self._binary(0)
        if self.match_op("?"):
            if self.at_end():
                return cond
            then = self.parse_expr()
            if not self.match_punct(":"):
                return then  # partial ternary during streaming
            otherwise = self.parse_expr()
            return Ternary(cond, then, otherwise)
        return cond

    def _binary(self, level: int = 0) -> Any:
        """Precedence-climbing binary expression parser (lowest level = loosest)."""
        if level >= len(PRECEDENCE):
            return self._unary()
        left = self._binary(level + 1)
        while True:
            tok = self.tok()
            if tok.kind == "op" and tok.value in PRECEDENCE[level]:
                self.advance()
                if self.at_end() or self.tok().kind == "newline":
                    return left  # dangling operator mid-stream
                left = Binary(tok.value, left, self._binary(level + 1))
            else:
                return left

    def _unary(self) -> Any:
        tok = self.tok()
        if tok.kind == "op" and tok.value in ("!", "-"):
            self.advance()
            if self.at_end() or self.tok().kind == "newline":
                return Lit(None)
            return Unary(tok.value, self._unary())
        return self._postfix()

    def _postfix(self) -> Any:
        node = self._primary()
        while True:
            if self.match_punct("."):
                tok = self.tok()
                if tok.kind != "ident":
                    raise ParseError("expected a field name after '.'")
                self.advance()
                node = Member(node, tok.value)
                continue
            if self.match_punct("["):
                if self.at_end():
                    return node
                index = self.parse_expr()
                if not self.match_punct("]"):
                    if self.at_end():
                        return node  # mid-stream: drop the index
                    raise ParseError("expected ']'")
                node = Index(node, index)
                continue
            return node

    def _primary(self) -> Any:
        tok = self.tok()
        if tok.kind in ("number", "string", "bool", "null"):
            self.advance()
            return Lit(tok.value)
        if tok.kind == "ident":
            self.advance()
            if self.tok().kind == "punct" and self.tok().value == "(":
                self.advance()
                return Call(tok.value, self._sequence(")"), function=False)
            return Ref(tok.value)
        if tok.kind == "func":
            self.advance()
            if not (self.tok().kind == "punct" and self.tok().value == "("):
                if self.partial and self.at_end():
                    return Lit(None)
                raise ParseError(f"'@{tok.value}' must be called with (...)") 
            self.advance()
            return Call(tok.value, self._sequence(")"), function=True)
        if tok.kind == "state":
            self.advance()
            return StateRef(tok.value)
        if self.match_punct("["):
            return ListExpr(tuple(self._sequence("]")))
        if self.match_punct("{"):
            return ObjectExpr(tuple(self._object_pairs()))
        if self.match_punct("("):
            expr = self.parse_expr()
            if not self.match_punct(")"):
                if not self.at_end():
                    raise ParseError("expected ')'")
            return expr
        if self.partial and self.at_end():
            return Lit(None)  # half-typed value at the stream head
        raise ParseError("expected a value" if tok.kind != "newline" else "unexpected end of line")

    def _sequence(self, close: str) -> list[Any]:
        """Comma separated list of expressions, tolerant of a truncated tail."""
        items: list[Any] = []
        if self.match_punct(close):
            return items
        while True:
            if self.at_end():
                return items
            tok = self.tok()
            if tok.kind == "newline":
                return items
            if tok.kind == "punct" and tok.value == close:
                self.advance()
                return items
            items.append(self.parse_expr())
            if self.match_punct(","):
                if self.at_end():
                    return items
                if self.tok().kind == "punct" and self.tok().value == close:
                    self.advance()
                    return items
                continue
            if self.tok().kind == "punct" and self.tok().value == close:
                self.advance()
                return items
            if self.at_end():
                return items
            raise ParseError(f"expected ',' or '{close}', got '{self.tok().text}'")

    def _object_pairs(self) -> list[tuple[str, Any]]:
        pairs: list[tuple[str, Any]] = []
        if self.match_punct("}"):
            return pairs
        while True:
            if self.at_end() or self.tok().kind == "newline":
                return pairs
            if self.tok().kind == "punct" and self.tok().value == "}":
                self.advance()
                return pairs
            key_tok = self.tok()
            if key_tok.kind not in ("ident", "string"):
                raise ParseError("object keys must be identifiers or strings")
            self.advance()
            if not self.match_punct(":"):
                if self.at_end():
                    return pairs
                raise ParseError("expected ':' after object key")
            pairs.append((key_tok.value, self.parse_expr()))
            if self.match_punct(","):
                continue
            if self.tok().kind == "punct" and self.tok().value == "}":
                self.advance()
                return pairs
            if self.at_end():
                return pairs
            raise ParseError("expected ',' or '}' in object")


def parse_program(source: str, partial: bool = False) -> Program:
    """Parse a program; ``partial=True`` tolerates a truncated stream tail."""
    return Parser(tokenize(source), source, partial).parse_program()


# --------------------------------------------------------------------------
# Evaluator
# --------------------------------------------------------------------------

BUILTINS = (
    "Count", "Sum", "Avg", "Min", "Max", "First", "Last",
    "Filter", "Sort", "Round", "Abs", "Floor", "Ceil", "Each",
)

FILTER_OPS = ("==", "!=", ">", "<", ">=", "<=", "contains")


def truthy(value: Any) -> bool:
    if value is None or value is MISSING or value is INVALID or value is False:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_number(value: Any) -> float | None:
    if _is_number(value):
        return value
    return None


def _type_name(value: Any) -> str:
    if value is MISSING:
        return "unresolved reference"
    if value is INVALID:
        return "invalid component"
    if value is None:
        return "null"
    if isinstance(value, View):
        return f"component {value.kind}"
    return {bool: "boolean", int: "number", float: "number", str: "string",
            list: "list", dict: "object"}.get(type(value), type(value).__name__)


class Evaluator:
    """Resolve statements lazily from the root, building the View tree."""

    def __init__(self, program: Program, state: dict[str, Any] | None = None) -> None:
        self.program = program
        self.state: dict[str, Any] = dict(state or {})
        self.errors: list[LangError] = list(program.errors)
        self._stmts: dict[str, Statement] = {}
        self._order: list[str] = []
        for stmt in program.statements:
            if stmt.name not in self._stmts:
                self._order.append(stmt.name)
            self._stmts[stmt.name] = stmt  # later duplicate wins
        self._values: dict[str, Any] = {}
        self._visiting: set[str] = set()
        self._current_stmt = ""

    # -- errors -----------------------------------------------------------
    def _err(self, code: str, component: str, message: str, hint: str = "", stmt: str = "") -> None:
        self.errors.append(LangError(code, stmt or self._current_stmt, component, message, hint))

    # -- root -------------------------------------------------------------
    def root(self) -> View | None:
        if "root" in self._stmts:
            value = self.resolve("root")
            return value if isinstance(value, View) else None
        for name in self._order:
            value = self.resolve(name)
            if isinstance(value, View) and value.kind in ROOT_COMPONENTS:
                return value
        if self.program.statements:
            self._err(
                "no-root",
                "",
                "no root component to render",
                "define `root = Card([...])`; Card is the root component",
            )
        return None

    # -- statement resolution ---------------------------------------------
    def resolve(self, name: str) -> Any:
        if name in self._values:
            return self._values[name]
        stmt = self._stmts.get(name)
        if stmt is None:
            return MISSING
        if name in self._visiting:
            self._err("runtime-error", "", f"reference cycle through '{name}'", "break the loop between statements", name)
            return None
        self._visiting.add(name)
        previous = self._current_stmt
        self._current_stmt = name
        try:
            value = self.eval(stmt.expr)
        finally:
            self._visiting.discard(name)
            self._current_stmt = previous
        self._values[name] = value
        return value

    # -- expressions ------------------------------------------------------
    def eval(self, node: Any, scope: dict[str, Any] | None = None) -> Any:
        if isinstance(node, Lit):
            return node.value
        if isinstance(node, Ref):
            if scope and node.name in scope:
                return scope[node.name]
            return self.resolve(node.name)
        if isinstance(node, StateRef):
            return self.state.get(node.name)
        if isinstance(node, ListExpr):
            return [self._list_value(self.eval(item, scope)) for item in node.items]
        if isinstance(node, ObjectExpr):
            return {key: self.eval(value, scope) for key, value in node.pairs}
        if isinstance(node, Unary):
            operand = self.eval(node.operand, scope)
            if operand is MISSING or operand is INVALID:
                return MISSING
            if node.op == "!":
                return not truthy(operand)
            number = _as_number(operand)
            return -number if number is not None else None
        if isinstance(node, Binary):
            return self._binary_eval(node, scope)
        if isinstance(node, Ternary):
            cond = self.eval(node.cond, scope)
            if cond is MISSING or cond is INVALID:
                return MISSING
            return self.eval(node.then if truthy(cond) else node.otherwise, scope)
        if isinstance(node, Member):
            return self._member(self.eval(node.obj, scope), node.name)
        if isinstance(node, Index):
            return self._index(self.eval(node.obj, scope), self.eval(node.index, scope))
        if isinstance(node, Call):
            return self._call(node, scope)
        return None

    def _list_value(self, value: Any) -> Any:
        return None if value is MISSING else value

    def _binary_eval(self, node: Binary, scope: dict[str, Any] | None) -> Any:
        left = self.eval(node.left, scope)
        right = self.eval(node.right, scope)
        op = node.op
        if op == "&&":
            return right if truthy(left) else left
        if op == "||":
            return left if truthy(left) else right
        if left is MISSING or right is MISSING or left is INVALID or right is INVALID:
            return MISSING
        if op == "+":
            if isinstance(left, str) or isinstance(right, str):
                return f"{_render_scalar(left)}{_render_scalar(right)}"
            if isinstance(left, list) and isinstance(right, list):
                return [*left, *right]
        if op in ("==", "!="):
            same = left == right
            return same if op == "==" else not same
        if op in ("<", ">", "<=", ">="):
            if _is_number(left) and _is_number(right):
                pass
            elif isinstance(left, str) and isinstance(right, str):
                pass
            else:
                return None
            return {"<": left < right, ">": left > right, "<=": left <= right, ">=": left >= right}[op]
        if not (_is_number(left) and _is_number(right)):
            return None
        try:
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if op == "/":
                return left / right if right != 0 else None
            if op == "%":
                return left % right if right != 0 else None
        except (ArithmeticError, TypeError) as exc:
            self._err("runtime-error", "", f"arithmetic failed: {exc}", "check operand types")
            return None
        return None

    def _member(self, obj: Any, name: str) -> Any:
        if obj is MISSING or obj is INVALID or obj is None:
            return MISSING if obj is MISSING else None
        if name == "length":
            if isinstance(obj, (list, str, dict)):
                return len(obj)
            return None
        if isinstance(obj, dict):
            return obj.get(name)
        if isinstance(obj, list):
            mapped = []
            for item in obj:
                value = self._member(item, name)
                if value is not MISSING:
                    mapped.append(value)
            return mapped
        return None

    def _index(self, obj: Any, index: Any) -> Any:
        if obj is MISSING or obj is INVALID or obj is None:
            return MISSING if obj is MISSING else None
        if isinstance(obj, list) and _is_number(index):
            idx = int(index)
            return obj[idx] if -len(obj) <= idx < len(obj) else None
        if isinstance(obj, dict) and isinstance(index, str):
            return obj.get(index)
        if isinstance(obj, str) and _is_number(index):
            idx = int(index)
            return obj[idx] if -len(obj) <= idx < len(obj) else None
        return None

    # -- calls ------------------------------------------------------------
    def _call(self, node: Call, scope: dict[str, Any] | None) -> Any:
        if node.function:
            handler = getattr(self, f"_fn_{node.name}", None)
            if handler is None:
                self._err(
                    "unknown-function",
                    node.name,
                    f"unknown function '@{node.name}'",
                    "known functions: " + ", ".join("@" + name for name in BUILTINS),
                )
                return None
            try:
                return handler(node.args, scope or {})
            except Exception as exc:  # noqa: BLE001 - surfaced as a spec error
                self._err("runtime-error", node.name, f"@{node.name} failed: {exc}", "check argument types")
                return None
        return self._call_component(node, scope)

    def _arg(self, args: tuple[Any, ...], index: int, scope: dict[str, Any]) -> Any:
        if index >= len(args):
            return None
        return self.eval(args[index], scope)

    def _call_component(self, node: Call, scope: dict[str, Any] | None = None) -> Any:
        spec = COMPONENTS.get(node.name)
        if spec is None:
            self._err(
                "unknown-component",
                node.name,
                f"unknown component '{node.name}'",
                "available components: " + ", ".join(COMPONENTS),
            )
            return INVALID
        if len(node.args) > len(spec.props):
            self._err(
                "excess-args",
                node.name,
                f"{node.name} accepts at most {len(spec.props)} props, got {len(node.args)}",
                "props are positional: " + ", ".join(prop.name for prop in spec.props),
            )
            return INVALID
        view = View(kind=node.name)
        for idx, prop in enumerate(spec.props):
            if idx >= len(node.args):
                if prop.required:
                    self._err(
                        "missing-required",
                        node.name,
                        f"{node.name} is missing required prop '{prop.name}' (argument {idx + 1})",
                        prop.doc or f"pass {prop.name} positionally",
                    )
                    return INVALID
                if prop.default is not None:
                    view.props[prop.name] = prop.default
                continue
            value = self.eval(node.args[idx], scope)
            if value is MISSING:
                return INVALID  # unresolved reference: render nothing, no error
            if prop.kind == "children":
                ok, children = self._check_children(value, node.name)
                if not ok:
                    return INVALID
                view.children = children
                continue
            ok, clean = self._check_prop(prop, value, node.name)
            if not ok:
                return INVALID
            view.props[prop.name] = clean
        return view

    def _check_children(self, value: Any, comp: str) -> tuple[bool, list[View]]:
        if isinstance(value, View):
            value = [value]
        if not isinstance(value, list):
            self._err(
                "type-mismatch",
                comp,
                f"{comp} children must be a list of components, got {_type_name(value)}",
                'wrap children in a list: Card([Text("hi")])',
            )
            return False, []
        children: list[View] = []
        for item in _flatten(value):
            if isinstance(item, View):
                children.append(item)
            elif item is None or item is MISSING or item is INVALID:
                continue  # unresolved / dropped children render nothing
            else:
                self._err(
                    "type-mismatch",
                    comp,
                    f"child of {comp} is {_type_name(item)}, not a component",
                    'children are component calls like Text("hi") or @Each(...)',
                )
        return True, children

    def _check_prop(self, prop, value: Any, comp: str) -> tuple[bool, Any]:
        kind = prop.kind
        bad = False
        if kind == "string":
            bad = not isinstance(value, str)
        elif kind == "scalar":
            bad = isinstance(value, bool) or not isinstance(value, (str, int, float))
        elif kind == "number":
            bad = not _is_number(value)
        elif kind == "strlist":
            bad = not isinstance(value, list) or not all(isinstance(item, str) for item in value)
        elif kind == "enum":
            bad = value not in prop.choices
        if bad:
            expected = {
                "string": "a string", "scalar": "a string or number", "number": "a number",
                "strlist": "a list of strings", "enum": " or ".join(repr(choice) for choice in prop.choices),
            }.get(kind, kind)
            self._err(
                "type-mismatch",
                comp,
                f"{comp}.{prop.name} expects {expected}, got {_type_name(value)}"
                + (f" ({value!r})" if isinstance(value, (str, int, float)) else ""),
                prop.doc or f"pass {prop.name} positionally",
            )
            return False, None
        if kind == "columns":
            return self._check_columns(value, comp)
        if kind == "rows":
            return self._check_rows(value, comp)
        if kind == "series":
            return self._check_series(value, comp)
        return True, value

    def _check_columns(self, value: Any, comp: str) -> tuple[bool, list[dict]]:
        if not isinstance(value, list):
            self._err("type-mismatch", comp, "Table.columns must be a list of {label, key} objects", "e.g. [{label: \"Region\", key: \"region\"}]")
            return False, []
        columns = []
        for column in value:
            if (
                not isinstance(column, dict)
                or not isinstance(column.get("label"), str)
                or not isinstance(column.get("key"), str)
            ):
                self._err(
                    "type-mismatch",
                    comp,
                    "Table column must be {label: string, key: string}",
                    'e.g. {label: "Region", key: "region"}',
                )
                return False, []
            columns.append({"label": column["label"], "key": column["key"]})
        return True, columns

    def _check_rows(self, value: Any, comp: str) -> tuple[bool, list[dict]]:
        if not isinstance(value, list):
            self._err("type-mismatch", comp, f"Table.rows must be a list, got {_type_name(value)}", "rows come from a statement like `rows = [{...}]`")
            return False, []
        rows = []
        for row in value:
            if isinstance(row, dict):
                rows.append(row)
            else:
                self._err("type-mismatch", comp, f"row is {_type_name(row)}, not an object", "every row is a record like {region: \"EMEA\"}")
        return True, rows

    def _check_series(self, value: Any, comp: str) -> tuple[bool, list[dict]]:
        if not isinstance(value, list):
            self._err("type-mismatch", comp, "BarChart.series must be a list of {name, values}", "e.g. [{name: \"2025\", values: [1, 2, 3]}]")
            return False, []
        series = []
        for item in value:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                self._err("type-mismatch", comp, "series entry must be {name: string, values: [numbers]}", "check the series object")
                continue
            values = item.get("values")
            if not isinstance(values, list) or not all(_is_number(v) for v in values):
                self._err("type-mismatch", comp, f"series '{item['name']}' values must be numbers", "values: [312, 388, 540]")
                continue
            series.append({"name": item["name"], "values": list(values)})
        return True, series

    # -- built-in functions ----------------------------------------------
    def _fn_Count(self, args, scope):
        value = self._arg(args, 0, scope)
        if isinstance(value, (list, str, dict)):
            return len(value)
        return 0

    def _numeric_items(self, args, scope) -> list[float]:
        value = self._arg(args, 0, scope)
        field = self._arg(args, 1, scope)
        if not isinstance(value, list):
            return []
        if isinstance(field, str) and field:
            value = [item.get(field) if isinstance(item, dict) else None for item in value]
        return [item for item in value if _is_number(item)]

    def _fn_Sum(self, args, scope):
        return sum(self._numeric_items(args, scope))

    def _fn_Avg(self, args, scope):
        values = self._numeric_items(args, scope)
        return round(sum(values) / len(values), 4) if values else None

    def _fn_Min(self, args, scope):
        values = self._numeric_items(args, scope)
        return min(values) if values else None

    def _fn_Max(self, args, scope):
        values = self._numeric_items(args, scope)
        return max(values) if values else None

    def _fn_First(self, args, scope):
        value = self._arg(args, 0, scope)
        return value[0] if isinstance(value, list) and value else None

    def _fn_Last(self, args, scope):
        value = self._arg(args, 0, scope)
        return value[-1] if isinstance(value, list) and value else None

    def _fn_Round(self, args, scope):
        number = _as_number(self._arg(args, 0, scope))
        digits = _as_number(self._arg(args, 1, scope))
        if number is None:
            return None
        places = int(digits or 0)
        result = round(number, places)
        return int(result) if places == 0 and float(result).is_integer() else result

    def _fn_Abs(self, args, scope):
        number = _as_number(self._arg(args, 0, scope))
        return abs(number) if number is not None else None

    def _fn_Floor(self, args, scope):
        number = _as_number(self._arg(args, 0, scope))
        return math.floor(number) if number is not None else None

    def _fn_Ceil(self, args, scope):
        number = _as_number(self._arg(args, 0, scope))
        return math.ceil(number) if number is not None else None

    def _fn_Filter(self, args, scope):
        data = self._arg(args, 0, scope)
        field = self._arg(args, 1, scope)
        op = self._arg(args, 2, scope)
        target = self._arg(args, 3, scope)
        if not isinstance(data, list):
            return []
        if op not in FILTER_OPS:
            self._err("runtime-error", "Filter", f"unsupported filter operator '{op}'", "use one of: " + ", ".join(FILTER_OPS))
            return []
        out = []
        for item in data:
            value = _field(item, field)
            if _compare(value, op, target):
                out.append(item)
        return out

    def _fn_Sort(self, args, scope):
        data = self._arg(args, 0, scope)
        field = self._arg(args, 1, scope)
        direction = self._arg(args, 2, scope)
        if not isinstance(data, list):
            return []
        return sorted(data, key=lambda item: _sort_key(_field(item, field)), reverse=(direction == "desc"))

    def _fn_Each(self, args, scope):
        data = self._arg(args, 0, scope)
        variable = self._arg(args, 1, scope)
        template = args[2] if len(args) > 2 else None
        if template is None or not isinstance(data, list):
            return []
        var = variable if isinstance(variable, str) and variable.isidentifier() else "item"
        out = []
        for index, item in enumerate(data):
            local = {**scope, var: item, "index": index, "item_index": index}
            value = self.eval(template, local)
            if value is None or value is MISSING or value is INVALID:
                continue
            if isinstance(value, View):
                out.append(value)
        return out


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------


def _flatten(items: list[Any]) -> list[Any]:
    out: list[Any] = []
    for item in items:
        if isinstance(item, list):
            out.extend(_flatten(item))
        else:
            out.append(item)
    return out


def _field(item: Any, field: Any) -> Any:
    if isinstance(field, str) and field:
        if isinstance(item, dict):
            return item.get(field)
        return getattr(item, field, None)
    return item


def _compare(value: Any, op: str, target: Any) -> bool:
    if op == "contains":
        if isinstance(value, str) and isinstance(target, str):
            return target.lower() in value.lower()
        if isinstance(value, (list, dict, str)):
            return target in value
        return False
    if op in ("==", "!="):
        same = value == target
        return same if op == "==" else not same
    if _is_number(value) and _is_number(target):
        pass
    elif isinstance(value, str) and isinstance(target, str):
        pass
    else:
        return False
    try:
        return {
            ">": value > target,
            "<": value < target,
            ">=": value >= target,
            "<=": value <= target,
        }[op]
    except TypeError:
        return False


def _sort_key(value: Any) -> tuple[int, Any]:
    if _is_number(value):
        return (0, float(value))
    if isinstance(value, str):
        return (1, value.lower())
    return (2, str(value))


def _render_scalar(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (list, dict)):
        return ""
    return "" if value is None else str(value)
