"""Reads the one SELECT a model wrote over a file's tables, far enough to say what each part of it uses.

``table_query`` runs the query; SQLite says whether it is valid, never whether it means anything. Before a figure is
called worked out, CloseDesk looks at what the query does with each column: which it adds up (also through a
subquery's name for it, or inside COALESCE), which it joins on, which names it looks for, and which column each
result comes from. That takes the query's parts, not a search of its text: "SUM(COALESCE(balance, 0))" adds up the
balance as much as "SUM(balance)" does.

This is no full SQL reader. It splits a query into its SELECTs, each into its parts, and finds the columns in them.
What it can't read raises ``Unreadable``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from controller_inbox.patterns import when_used

_TOKENS = when_used(
    r"\s+|--[^\n]*|/\*.*?(?:\*/|\Z)"
    r"|(?P<string>'(?:[^']|'')*')"
    r'|(?P<name>"(?:[^"]|"")*"|\[[^\]]*\]|`[^`]*`|[^\W\d]\w*)'
    r"|(?P<number>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)"
    r"|(?P<sign>\|\||<>|<=|>=|!=|==|.)",
    re.S,
)
# Words of SQL that are never a column written bare.
KEYWORDS = frozenset(
    """all and as asc between by case cast collate cross current desc distinct else end escape except exists filter first
    following from full glob group having in inner intersect is isnull join last left like limit materialized natural
    not notnull null nulls offset on or order outer over partition preceding range recursive right rows select then
    unbounded union using when where window with""".split()
)
# How deep a query may be nested and a column followed through subqueries: a model's query has two or three.
MAX_DEPTH = 12


class Unreadable(ValueError):
    """The query is written in a way CloseDesk can't follow."""


@dataclass
class Token:
    kind: str  # "string", "name", "number" or "sign"
    text: str
    start: int
    end: int
    quoted: bool = False

    @property
    def word(self) -> str:
        """The name in lower case, without its quotes; "" for anything else."""
        if self.kind != "name":
            return ""
        return (self.text[1:-1] if self.quoted else self.text).lower()

    @property
    def keyword(self) -> str:
        return self.text.lower() if self.kind == "name" and not self.quoted else self.text if self.kind == "sign" else ""


# A run of tokens: from the first to just before the second.
Span = tuple[int, int]


@dataclass
class Source:
    """One table or subquery a SELECT reads."""

    name: str  # as the query calls it: its alias, else its table
    table: str = ""  # the table read, "" for a subquery
    query: "Query | None" = None  # the subquery, or the WITH query of that name
    span: Span = (0, 0)
    join: str = ""  # "" for the first, "inner" or "left" (its rows without a match are kept) for the others
    on: Span = (0, 0)


@dataclass
class Item:
    """One result column: its expression and the name it is given."""

    span: Span
    alias: str = ""


@dataclass
class Select:
    span: Span
    items: list[Item] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)
    distinct: bool = False
    from_: Span = (0, 0)
    where: Span = (0, 0)
    group: Span = (0, 0)
    having: Span = (0, 0)
    order: Span = (0, 0)  # its ORDER BY; for the last part of a UNION, the whole's
    limit: Span = (0, 0)
    parent: "Select | None" = None


@dataclass
class Query:
    """A SELECT, or several put together with UNION."""

    selects: list[Select] = field(default_factory=list)


@dataclass
class Use:
    """A column named in an expression: where it stands and which SELECT names it."""

    select: Select
    at: int  # the token of its name
    first: int  # the token it starts at (its table's name, when it has one)
    prefix: str
    name: str


@dataclass
class Call:
    """A function called: its name, what is in its brackets, and the window after it (OVER), if any."""

    name: str
    inside: Span
    distinct: bool = False
    over: Span | None = None


class Statement:
    """A query taken apart. ``selects`` holds every SELECT in it, the outermost first."""

    def __init__(self, sql: str):
        self.sql = sql
        self.tokens: list[Token] = []
        at = 0
        while at < len(sql):
            match = _TOKENS.match(sql, at)
            if match is None:
                raise Unreadable("a sign CloseDesk doesn't know")
            at = match.end()
            if match.lastgroup:
                text = match.group()
                quoted = match.lastgroup == "name" and text[0] in '"[`'
                self.tokens.append(Token(match.lastgroup, text, match.start(), match.end(), quoted))
        # Each opening bracket's closing one.
        self.closing: dict[int, int] = {}
        open_: list[int] = []
        for index, token in enumerate(self.tokens):
            if token.text == "(":
                open_.append(index)
            elif token.text == ")":
                if not open_:
                    raise Unreadable("the brackets don't pair up")
                self.closing[open_.pop()] = index
        if open_:
            raise Unreadable("the brackets don't pair up")
        self.selects: list[Select] = []
        self.with_: Span = (0, 0)  # the outermost WITH, up to its SELECT
        self.query = self._query((0, len(self.tokens)), {}, None, 0)

    def text(self, span: Span) -> str:
        first, last = span
        return self.sql[self.tokens[first].start : self.tokens[last - 1].end] if last > first else ""

    def top(self, span: Span):
        """Each token of ``span`` outside any brackets in it (an opening bracket itself is given)."""
        at, last = span
        while at < last:
            yield at, self.tokens[at]
            at = self.closing.get(at, at) + 1

    def split(self, span: Span, mark: str = ",") -> list[Span]:
        parts, first = [], span[0]
        for at, token in self.top(span):
            if token.keyword == mark:
                parts.append((first, at))
                first = at + 1
        return [*parts, (first, span[1])]

    def bare(self, span: Span) -> Span:
        """``span`` without brackets around the whole of it."""
        first, last = span
        while last - first >= 2 and self.closing.get(first) == last - 1:
            first, last = first + 1, last - 1
        return first, last

    def called(self, at: int) -> str:
        """The function whose brackets open at token ``at``, or ""."""
        before = self.tokens[at - 1] if at else None
        return before.word if before and before.kind == "name" and before.keyword not in KEYWORDS else ""

    def is_query(self, at: int) -> bool:
        """The bracket at ``at`` holds a SELECT."""
        return self.tokens[at].text == "(" and at + 1 < len(self.tokens) and self.tokens[at + 1].keyword in {"select", "with"}

    # Taking it apart --------------------------------------------------------------------------------

    def _query(self, span: Span, known: dict[str, Query], parent: Select | None, depth: int, into: Query | None = None) -> Query:
        if depth > MAX_DEPTH:
            raise Unreadable("it is nested too deep")
        query = into or Query()
        first, last = span
        if first < last and self.tokens[first].keyword == "with":
            known, start = dict(known), first
            first = self._with(first + 1, last, known, parent, depth)
            if depth == 0:
                self.with_ = (start, first)
        begin, joined = first, False
        for at, token in list(self.top((first, last))):
            if token.keyword in {"union", "intersect", "except"}:
                query.selects.append(self._select((begin, at), known, parent, depth, query))
                begin = at + 2 if at + 1 < last and self.tokens[at + 1].keyword == "all" else at + 1
                joined = True
        query.selects.append(self._select((begin, last), known, parent, depth, query))
        if joined and not all(select.items for select in query.selects):
            raise Unreadable("a part of the UNION is empty")
        return query

    def _with(self, at: int, last: int, known: dict[str, Query], parent: Select | None, depth: int) -> int:
        if at < last and self.tokens[at].keyword == "recursive":
            at += 1
        while at < last:
            name = self.tokens[at].word
            at += 1
            columns: list[str] = []
            if at < last and self.tokens[at].text == "(" and not self.is_query(at):
                columns = [self.tokens[first].word for first, _last in self.split((at + 1, self.closing[at]))]
                at = self.closing[at] + 1
            while at < last and self.tokens[at].keyword in {"as", "not", "materialized"}:
                at += 1
            if not name or at >= last or not self.is_query(at):
                raise Unreadable("its WITH can't be followed")
            # Known by its name before it is read: a recursive one reads itself.
            query = known[name] = Query()
            self._query((at + 1, self.closing[at]), known, parent, depth + 1, query)
            if columns:
                for select in query.selects:
                    for item, column in zip(select.items, columns):
                        item.alias = column
            at = self.closing[at] + 1
            if at < last and self.tokens[at].text == ",":
                at += 1
                continue
            return at
        raise Unreadable("its WITH has no SELECT")

    def _select(self, span: Span, known: dict[str, Query], parent: Select | None, depth: int, query: Query) -> Select:
        first, last = span
        if first >= last or self.tokens[first].keyword != "select":
            raise Unreadable("a part that is no SELECT")
        select = Select(span, parent=parent)
        self.selects.append(select)
        marks: list[tuple[str, int]] = [("items", first + 1)]
        clauses = {"from", "where", "group", "having", "window", "order", "limit"}
        for at, token in self.top((first + 1, last)):
            # "IS DISTINCT FROM" is a comparison, not the FROM.
            if token.keyword in clauses and not (token.keyword == "from" and self.tokens[at - 1].keyword == "distinct"):
                marks.append((token.keyword, at + (2 if token.keyword in {"group", "order"} else 1)))
        spans: dict[str, Span] = {}
        for (name, start), (follows, after) in zip(marks, [*marks[1:], ("", last + 1)]):
            spans[name] = (start, after - (2 if follows in {"group", "order"} else 1))
        start, end = spans["items"]
        if start < end and self.tokens[start].keyword in {"distinct", "all"}:
            select.distinct = self.tokens[start].keyword == "distinct"
            start += 1
        select.items = [self._select_item(part) for part in self.split((start, end)) if part[1] > part[0]]
        select.where, select.having = spans.get("where", (0, 0)), spans.get("having", (0, 0))
        select.group, select.from_ = spans.get("group", (0, 0)), spans.get("from", (0, 0))
        select.order, select.limit = spans.get("order", (0, 0)), spans.get("limit", (0, 0))
        if select.from_[1]:
            self._sources(select, known, depth)
        # The subqueries in its expressions.
        for name in ("items", "where", "group", "having", "order", "limit"):
            at, end = spans.get(name, (0, 0))
            while at < end:
                if self.is_query(at):
                    self._query((at + 1, self.closing[at]), known, select, depth + 1)
                    at = self.closing[at]
                at += 1
        for source in select.sources:
            at, end = source.on
            while at < end:
                if self.is_query(at):
                    self._query((at + 1, self.closing[at]), known, select, depth + 1)
                    at = self.closing[at]
                at += 1
        return select

    def _select_item(self, span: Span) -> Item:
        first, last = span
        if last - first >= 3 and self.tokens[last - 2].keyword == "as":
            return Item((first, last - 2), self.tokens[last - 1].word or self.tokens[last - 1].text.strip("'").lower())
        end, before = self.tokens[last - 1], self.tokens[last - 2] if last - first >= 2 else None
        # "SUM(amount) total": a name straight after an expression is its alias.
        if before is not None and end.word and end.keyword not in KEYWORDS and (
            before.text == ")" or before.kind in {"string", "number"} or (before.word and before.keyword not in KEYWORDS) or before.keyword == "end"
        ):
            return Item((first, last - 1), end.word)
        return Item(span)

    def _sources(self, select: Select, known: dict[str, Query], depth: int) -> None:
        at, last = select.from_
        join = ""
        while at < last:
            token = self.tokens[at]
            start = at
            if token.text == "(":
                if not self.is_query(at):
                    raise Unreadable("a JOIN in brackets")
                source = Source("", query=self._query((at + 1, self.closing[at]), known, select.parent, depth + 1), join=join)
                at = self.closing[at] + 1
            elif token.word:
                if at + 1 < last and self.tokens[at + 1].text == ".":
                    at += 2  # "main.t1"
                    token = self.tokens[at] if at < last else token
                source = Source(token.word, query=known.get(token.word), join=join)
                source.table = "" if source.query else token.word
                at += 1
            else:
                raise Unreadable("its FROM can't be followed")
            if at < last and self.tokens[at].keyword == "as":
                at += 1
            if at < last and self.tokens[at].word and self.tokens[at].keyword not in KEYWORDS:
                source.name = self.tokens[at].word
                at += 1
            source.span = (start, at)
            select.sources.append(source)
            if at < last and self.tokens[at].keyword in {"on", "using"}:
                begin = at + 1
                at += 1
                while at < last and self.tokens[at].text != "," and self.tokens[at].keyword not in {"join", "left", "inner", "cross", "natural", "right", "full"}:
                    at = self.closing.get(at, at) + 1
                source.on = (begin, at)
            if at >= last:
                return
            join = "inner"
            while at < last and self.tokens[at].keyword in {"natural", "left", "right", "full", "outer", "inner", "cross", "join", ","}:
                if self.tokens[at].keyword in {"left", "right", "full"}:
                    join = "left"
                at += 1
                if self.tokens[at - 1].keyword in {"join", ","}:
                    break
            else:
                raise Unreadable("its JOIN can't be followed")

    # What it uses -----------------------------------------------------------------------------------

    def uses(self, select: Select, span: Span, *, skip=frozenset(), conditions: bool = False) -> list[Use]:
        """The columns named in ``span`` for their value: not those a CASE only tests (unless ``conditions``), nor those
        in a subquery or in the brackets of a function in ``skip``."""
        found: list[Use] = []
        at, last = span
        testing = 0
        while at < last:
            token = self.tokens[at]
            if token.text == "(" and (self.is_query(at) or self.called(at) in skip):
                at = self.closing[at] + 1
                continue
            if token.keyword == "when":
                testing += 1
            elif token.keyword == "then":
                testing = max(0, testing - 1)
            elif token.keyword in {"as", "collate"}:
                at += 2  # a type or a collation's name
                continue
            elif token.word and token.keyword not in KEYWORDS and (conditions or not testing):
                after = self.tokens[at + 1].text if at + 1 < len(self.tokens) else ""
                if after not in {"(", "."}:
                    prefixed = at >= 2 and self.tokens[at - 1].text == "."
                    found.append(Use(select, at, at - 2 if prefixed else at, self.tokens[at - 2].word if prefixed else "", token.word))
            at += 1
        return found

    def calls(self, select: Select, names) -> list[Call]:
        """The calls of the functions in ``names`` in a SELECT's own results, HAVING and ORDER BY (not its subqueries')."""
        found = []
        for first, last in [item.span for item in select.items] + [select.having, select.order]:
            at = first
            while at < last:
                if self.is_query(at):
                    at = self.closing[at]
                elif self.tokens[at].text == "(" and self.called(at) in names:
                    close = self.closing[at]
                    inner, distinct = (at + 1, close), False
                    if inner[0] < close and self.tokens[inner[0]].keyword in {"distinct", "all"}:
                        inner, distinct = (inner[0] + 1, close), self.tokens[inner[0]].keyword == "distinct"
                    over = None
                    if close + 2 < len(self.tokens) and self.tokens[close + 1].keyword == "over":
                        over = (close + 2, self.closing.get(close + 2, close + 2) + 1)
                    found.append(Call(self.called(at), inner, distinct, over))
                at += 1
        return found

    def name_of(self, item: Item) -> str:
        """What a result column is called, in lower case: its alias, else the column it is, else its expression."""
        if item.alias:
            return item.alias
        first, last = item.span
        if self.tokens[last - 1].word and (last - first == 1 or (last - first == 3 and self.tokens[first + 1].text == ".")):
            return self.tokens[last - 1].word
        return self.text(item.span).lower()
