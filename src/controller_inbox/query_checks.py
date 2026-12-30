"""What a query over a file's tables means, before its figures are called worked out.

SQLite runs any query that is written right, and a small model writes many that are not asked right: a running balance
added up, percents added up, dollars added to euros, two lists joined so that each bill counts once for every payment,
a blank cell that makes a whole row's sum disappear, a vendor who isn't in the sheet and so is "owed 0". ``before``
looks at the query's own parts (``sql_reading``) and refuses it with words the model can act on, or mends what has one
right reading; ``after`` looks at the rows it matched. What is left over is said beside the result.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from controller_inbox import table_lookup
from controller_inbox.sql_reading import KEYWORDS, Item, Query, Select, Source, Span, Statement, Use

_ADDING = frozenset({"sum", "total", "avg"})
_AGGREGATES = _ADDING | {"count", "min", "max", "group_concat"}
# Functions whose result is not an amount of the column inside them.
_NOT_AMOUNTS = frozenset({"count", "length", "typeof", "row_number", "rank", "dense_rank", "sign"})
# Functions that give one of the column's own values, or their average.
_ONE_OF = frozenset({"avg", "min", "max", "first_value", "last_value"})
_SAME_VALUE = _ONE_OF | {"round", "coalesce", "ifnull", "abs"}
_FOLDED = frozenset({"lower", "upper", "trim", "ltrim", "rtrim"})
_EQUALS = frozenset({"=", "==", "like", "glob", "is", "in"})
_COMPARES = frozenset({"=", "==", "!=", "<>", "<", ">", "<=", ">=", ",", ";"})
# Whole percents add up to this when they are shares of one thing.
_WHOLE = 100.0


@dataclass
class Checked:
    """A query looked over: as it is to be run, and what to say beside its result."""

    sql: str
    statement: Statement | None = None
    notes: list[str] = field(default_factory=list)
    # Each result column by its name: the sheet's column it is (or is one value of), None when it was worked out.
    columns: dict[str, object] = field(default_factory=dict)
    # Those worked out as a percent ("* 100").
    percents: set[str] = field(default_factory=set)


@dataclass
class Filter:
    """A name the query looks for: "vendor LIKE '%acme%'"."""

    sheet: object
    column: object
    test: str  # the comparison, on the sheet's own column
    text: str  # what is looked for, as written, without its wildcards
    at: int
    select: Select


def is_percent(column) -> bool:
    return column.kind == "figure" and bool(column.samples) and all("%" in sample for sample in column.samples)


class Checks:
    """The checks on one query. ``sheets``: the loaded tables (``table_query.Sheet``). ``fetch``: runs a query on them."""

    def __init__(self, sheets, sql: str, fetch):
        self.sheets = {sheet.name.lower(): sheet for sheet in sheets}
        self.fetch = fetch
        self.read = Statement(sql)
        self.edits: list[tuple[int, int, str]] = []  # (where in the text, order, what is put in)

    # Which column is which ----------------------------------------------------------------------------

    def _in_source(self, source: Source, name: str):
        """What ``name`` is in ``source``: ("column", sheet, column), ("item", position, query), ("star", query), or None."""
        if source.query is None:
            sheet = self.sheets.get(source.table)
            column = next((column for column in sheet.columns if column.name == name), None) if sheet else None
            return ("column", sheet, column) if column else None
        if not source.query.selects:
            return None
        items = source.query.selects[0].items
        for position, item in enumerate(items):
            if self.read.name_of(item) == name:
                return ("item", position, source.query)
        return ("star", source.query) if any(self._star(item) for item in items) else None

    def _star(self, item: Item) -> bool:
        return self.read.tokens[item.span[1] - 1].text == "*"

    def _owner(self, select: Select | None, use: Use):
        """The source a column comes from and what it is there, looked for outwards from its SELECT."""
        while select is not None:
            for source in select.sources:
                if use.prefix and use.prefix not in {source.name, source.table}:
                    continue
                if found := self._in_source(source, use.name):
                    return source, found
            select = select.parent
        return None, None

    def bases(self, use: Use, skip=_NOT_AMOUNTS, depth: int = 0) -> list[tuple[object, object]]:
        """The sheets' columns behind a column, through the subqueries that pass it on: (sheet, column)."""
        if depth > 12:
            return []
        _source, found = self._owner(use.select, use)
        if found is None:
            # ORDER BY and HAVING can use a result's own name.
            item = None if use.prefix else next((item for item in use.select.items if item.alias == use.name), None)
            inside = item is not None and item.span[0] <= use.at < item.span[1]
            return self._behind(use.select, item.span, skip, depth + 1) if item and not inside else []
        if found[0] == "column":
            return [(found[1], found[2])]
        out = []
        for select in found[-1].selects:
            if found[0] == "item":
                if found[1] < len(select.items):
                    out += self._behind(select, select.items[found[1]].span, skip, depth + 1)
            else:
                out += self.bases(Use(select, -1, -1, "", use.name), skip, depth + 1)
        return out

    def _behind(self, select: Select, span: Span, skip=_NOT_AMOUNTS, depth: int = 0) -> list[tuple[object, object]]:
        return [base for use in self.read.uses(select, span, skip=skip) for base in self.bases(use, skip, depth)]

    # Before it runs -----------------------------------------------------------------------------------

    def before(self) -> Checked:
        for select in self.read.selects:
            self._added_up(select)
            self._bare_beside_a_total(select)
            self._in_order(select)
        self._percents_multiplied()
        self._blanks()
        checked = Checked(self._edited(), self.read, self._not_said())
        for select in self.read.query.selects[:1]:
            for item in select.items:
                if self._star(item):
                    continue
                name = self.read.name_of(item)
                checked.columns[name] = self._is_column(select, item.span)
                if self._by_a_hundred(item.span):
                    checked.percents.add(name)
        return checked

    def _not_said(self) -> list[str]:
        """What the sheet leaves unsaid about the rows a total is made of: names left blank, a last row that may be a total."""
        notes = []
        for select in self.read.selects:
            for span in (select.where, select.group):
                notes += [column.names for use in self.read.uses(select, span, conditions=True) for _sheet, column in self.bases(use) if column.names]
            if not select.where[1]:
                notes += [
                    f'the last row of {sheet.name}, "{sheet.maybe_total}", is exactly what the rows above it add up to: if it is a total, they are counted twice'
                    for call in self.read.calls(select, _ADDING) for sheet, _column in self._behind(select, call.inside) if sheet.maybe_total
                ]
        return list(dict.fromkeys(notes))

    def _added_up(self, select: Select) -> None:
        for call in self.read.calls(select, _ADDING):
            for sheet, column in self._behind(select, call.inside, _NOT_AMOUNTS | (_ONE_OF - {"avg"})):
                if column.running:
                    raise ValueError(
                        f"{column.name} in {sheet.name} is a running balance: each row's already includes every row above it, "
                        f"so adding it up means nothing. Take the {'first' if column.newest_first else 'last'} row's {column.name} "
                        f"(ORDER BY rowid {'ASC' if column.newest_first else 'DESC'} LIMIT 1), or add up the columns it moves by ({column.running})"
                    )
            for sheet, column in self._behind(select, call.inside):
                if column.currencies and not self._one_currency(select, call, sheet, column):
                    raise ValueError(
                        f"{column.name} in {sheet.name} is in more than one currency ({', '.join(column.currencies)}), which don't add up: "
                        f"GROUP BY {column.by} and show it beside each total, or pick one with WHERE"
                    )
            if call.name == "avg":
                continue
            if call.distinct:
                raise ValueError(f"{call.name.upper()}(DISTINCT ...) counts two equal amounts once: add up each table in its own subquery instead")
            inside = self._value(call.inside)
            column = self._is_column(select, inside)
            if column is not None and is_percent(column) and not self._shares(column):
                raise ValueError(
                    f"{column.name} is a percent of something else on each row, so its rows don't add up: divide the SUMs of the columns it comes "
                    "from and multiply by 100, or list each row's"
                )

    def _shares(self, column) -> bool:
        """The column's percents are shares of one whole: all of them make 100%."""
        figures = [table_lookup._number(sample) for sample in column.samples]
        return abs(float(sum(figure for figure in figures if figure is not None)) - _WHOLE) <= 0.5

    def _one_currency(self, select: Select, call, sheet, column) -> bool:
        """The rows a call adds up are in one currency: grouped by it, told apart inside the call, or limited to one."""

        def says(use: Use) -> bool:
            return any(base[0].name == sheet.name and base[1].name == column.by for base in self.bases(use, frozenset()))

        # GROUP BY 1 is the first result.
        numbers = [int(self.read.tokens[at].text) for at, last in self.read.split(select.group) if last - at == 1 and self.read.tokens[at].text.isdecimal()]
        group = [select.items[number - 1].span for number in numbers if 0 < number <= len(select.items)]
        spans = [select.group, *group] if call.over is None else [call.over]
        if any(says(use) for span in spans for use in self.read.uses(select, span, conditions=True)):
            return True
        plain = {use.at for use in self.read.uses(select, call.inside)}
        if any(use.at not in plain and says(use) for use in self.read.uses(select, call.inside, conditions=True)):
            return True
        return self._limited_to_one(select, says, 0)

    def _limited_to_one(self, select: Select, says, depth: int) -> bool:
        """The SELECT's WHERE, or every subquery it reads the rows from, keeps one value of a column (``says``)."""
        if depth > 12:
            return False
        first, last = select.where
        if first < last and not any(token.keyword == "or" for _at, token in self.read.top(select.where)):
            for use in self.read.uses(select, select.where, conditions=True):
                after = self.read.tokens[use.at + 1] if use.at + 1 < last else None
                many = after is not None and after.keyword == "in" and use.at + 2 < last and len(self.read.split((use.at + 3, self.read.closing.get(use.at + 2, use.at + 3)))) > 1
                if after is not None and after.keyword in _EQUALS and not many and says(use):
                    return True
        inner = [part for source in select.sources if source.query for part in source.query.selects]
        return bool(inner) and all(self._limited_to_one(part, says, depth + 1) for part in inner)

    def _bare_beside_a_total(self, select: Select) -> None:
        """"SELECT MAX(date), balance": the balance is that of any one row of that day, not the last."""
        if not select.group[1] and not any(call.over is None for call in self.read.calls(select, _AGGREGATES)):
            return
        for item in select.items:
            for sheet, column in self._behind(select, item.span, _AGGREGATES):
                if column.running and not any(source.query for source in select.sources):
                    raise ValueError(
                        f"{column.name} in {sheet.name} is a running balance, and beside a MAX, a SUM or a GROUP BY it is any one row's: take one row with "
                        f"ORDER BY rowid {'ASC' if column.newest_first else 'DESC'} LIMIT 1"
                    )

    def _in_order(self, select: Select) -> None:
        """A running balance taken by date: of several rows on one day, the one the sheet has last (or, listed newest
        first, first) is the day's. ORDER BY the date alone leaves which of them comes first to chance."""
        first, last = select.order
        if first == last or len(select.sources) != 1 or select.group[1] or select.distinct or self.read.calls(select, _AGGREGATES):
            return
        if any(select in query.selects and len(query.selects) > 1 for query in self._queries()):
            return
        sheet = self.sheets.get(select.sources[0].table)
        running = next((column for column in sheet.columns if column.running), None) if sheet else None
        shown = running and any(self._star(item) or any(base[1] is running for base in self._behind(select, item.span)) for item in select.items)
        if not shown or any(token.word == "rowid" for token in self.read.tokens[first:last]):
            return
        final = self.read.split(select.order)[-1]
        down = any(token.keyword == "desc" for token in self.read.tokens[final[0] : final[1]])
        self.edits.append((self.read.tokens[last - 1].end, 0, f", rowid {'DESC' if down != running.newest_first else 'ASC'}"))

    def _queries(self) -> list[Query]:
        found = [self.read.query]
        for select in self.read.selects:
            found += [source.query for source in select.sources if source.query and all(source.query is not other for other in found)]
        return found

    def _percents_multiplied(self) -> None:
        """"amount * discount" where 6.3 stands for 6.3%: a hundred times too much, unless it is divided by 100."""
        tokens = self.read.tokens
        if any(token.kind == "number" and float(token.text) in {100.0, 0.01} for token in tokens):
            return
        for at, token in enumerate(tokens):
            if token.text != "*" or not self._between(at):
                continue
            sides = [self._factor(at, -1), self._factor(at, 1)]
            if any(tokens[first].kind == "number" for first, _last in sides):
                continue
            select = self._select_at(at)
            for span in sides:
                column = self._is_column(select, span) if select else None
                if column is not None and is_percent(column):
                    raise ValueError(f"{column.name} is a percent, stored as 6.3 for 6.3%: divide by 100 when multiplying by it")

    def _factor(self, at: int, way: int) -> Span:
        """What stands on one side of a sign: a column, a number, or brackets with the function before them."""
        read = self.read
        if way > 0:
            end = at + 1
            while end + 2 < len(read.tokens) and read.tokens[end + 1].text == ".":
                end += 2
            if end + 1 < len(read.tokens) and read.tokens[end].word and read.tokens[end + 1].text == "(":
                end += 1
            return at + 1, read.closing.get(end, end) + 1
        start = at - 1
        if read.tokens[start].text == ")":
            start = next(open_ for open_, close in read.closing.items() if close == start)
            if read.called(start):
                start -= 1
        elif start >= 2 and read.tokens[start - 1].text == ".":
            start -= 2
        return start, at

    def _between(self, at: int) -> bool:
        """The sign at ``at`` stands between two values ("a - b"), not before one ("-b") or for every column ("*")."""
        if not 0 < at < len(self.read.tokens) - 1:
            return False
        before, after = self.read.tokens[at - 1], self.read.tokens[at + 1]
        value = before.text == ")" or before.kind in {"number", "string"} or before.keyword == "end" or (before.word and before.keyword not in KEYWORDS)
        return bool(value) and (after.text in {"(", "-", "+"} or after.kind in {"number", "string"} or after.keyword in {"case", "cast"} or bool(after.word and after.keyword not in KEYWORDS))

    def _blanks(self) -> None:
        """A blank cell adds nothing, as in the sheet: in "debit - credit" a row with only one of them would come out blank,
        and a SUM of such rows would leave them out without a word."""
        done: set[int] = set()
        for at, token in enumerate(self.read.tokens):
            if token.text not in {"+", "-"} or not self._between(at):
                continue
            select = self._select_at(at)
            if select is not None:
                self._blanks_in(select, self._sum_around(at), done)

    def _sum_around(self, at: int) -> Span:
        """The whole of the sum a "+" or "-" is in: to the next comma, comparison, SQL word or bracket's end."""
        read = self.read
        opening = {close: open_ for open_, close in read.closing.items()}

        def ends(index: int) -> bool:
            token = read.tokens[index]
            return token.keyword in _COMPARES or (token.keyword in KEYWORDS and token.keyword != "end")

        first = at
        while first > 0 and read.tokens[first - 1].text != "(" and not ends(first - 1):
            first = opening.get(first - 1, first - 1)
            if read.tokens[first].text == "(" and read.called(first):
                first -= 1
        last = at + 1
        while last < len(read.tokens) and read.tokens[last].text != ")" and not ends(last):
            last = read.closing.get(last, last) + 1
        return first, last

    def _blanks_in(self, select: Select, span: Span, done: set[int]) -> None:
        read = self.read
        at, last = span
        while at < last:
            token = read.tokens[at]
            if token.text == "(":
                called = read.called(at)
                if read.is_query(at) or called in {"sum", "total"}:
                    if not read.is_query(at) or self._gives_a_sum(at):
                        self._or_zero(at if read.is_query(at) else at - 1, read.closing[at], done)
                    at = read.closing[at]
                elif called and called not in {"abs", "round"}:
                    at = read.closing[at]
            elif token.word and token.keyword not in KEYWORDS and read.tokens[at + 1 if at + 1 < len(read.tokens) else at].text not in {"(", "."}:
                prefixed = at >= 2 and read.tokens[at - 1].text == "."
                use = Use(select, at, at - 2 if prefixed else at, read.tokens[at - 2].word if prefixed else "", token.word)
                source, found = self._owner(select, use)
                bases = self.bases(use)
                if source is not None and bases and all(base.kind == "figure" for _sheet, base in bases) and (
                    found[0] != "column" or source.join == "left" or found[2].blanks
                ):
                    self._or_zero(use.first, at, done)
            at += 1

    def _gives_a_sum(self, at: int) -> bool:
        inner = next((select for select in self.read.selects if select.span[0] == at + 1), None)
        return inner is not None and len(inner.items) == 1 and self.read.tokens[inner.items[0].span[0]].word in {"sum", "total"}

    def _or_zero(self, first: int, last: int, done: set[int]) -> None:
        if first not in done:
            done.add(first)
            self.edits += [(self.read.tokens[first].start, 1, "COALESCE("), (self.read.tokens[last].end, -1, ", 0)")]

    def _edited(self) -> str:
        """The query with what was put in; a result whose expression changed keeps the name it had."""
        if not self.edits:
            return self.read.sql
        for select in self.read.selects:
            for item in select.items:
                start, end = self.read.tokens[item.span[0]].start, self.read.tokens[item.span[1] - 1].end
                if not item.alias and any(start <= at <= end for at, _order, _text in self.edits) and not self._star(item):
                    name = self.read.name_of(item) if item.span[1] - item.span[0] <= 3 else self.read.text(item.span)
                    self.edits.append((end, 2, ' AS "' + name.replace('"', "") + '"'))
        out, at = [], 0
        for where, _order, text in sorted(self.edits, key=lambda edit: edit[:2]):
            out += [self.read.sql[at:where], text]
            at = where
        return "".join([*out, self.read.sql[at:]])

    def _select_at(self, at: int) -> Select | None:
        """The innermost SELECT a token is in."""
        around = [select for select in self.read.selects if select.span[0] <= at < select.span[1]]
        return min(around, key=lambda select: select.span[1] - select.span[0], default=None)

    def _value(self, span: Span) -> Span:
        """What is left of an expression without its brackets, ROUND and COALESCE."""
        first, last = self.read.bare(span)
        while last - first >= 4 and self.read.tokens[first].word in {"round", "coalesce", "ifnull"} and self.read.closing.get(first + 1) == last - 1:
            first, last = self.read.bare(self.read.split((first + 2, last - 1))[0])
        return first, last

    def _is_column(self, select: Select, span: Span, depth: int = 0):
        """The sheet's column an expression is, or is one value or the average of; None when it is worked out from it.
        A SUM of percents that are shares of one whole is a percent too."""
        read = self.read
        first, last = read.bare(span)
        while last - first >= 4 and read.tokens[first + 1].text == "(" and read.closing.get(first + 1) == last - 1:
            called = read.tokens[first].word
            first, last = read.bare(read.split((first + 2, last - 1))[0])
            if called in {"sum", "total"}:
                column = self._is_column(select, (first, last), depth + 1)
                return column if column is not None and is_percent(column) else None
            if called not in _SAME_VALUE:
                return None
        if not (last - first == 1 or (last - first == 3 and read.tokens[first + 1].text == ".")) or depth > 12:
            return None
        uses = read.uses(select, (first, last))
        if len(uses) != 1:
            return None
        _source, found = self._owner(select, uses[0])
        if found is None:
            return None
        if found[0] == "column":
            return found[2]
        if found[0] == "star":
            behind = self.bases(uses[0])
            return behind[0][1] if len({id(column) for _sheet, column in behind}) == 1 else None
        inner = found[2].selects[0]
        return self._is_column(inner, inner.items[found[1]].span, depth + 1)

    def _by_a_hundred(self, span: Span) -> bool:
        tokens = self.read.tokens
        return any(
            tokens[at].text == "*" and any(tokens[side].kind == "number" and float(tokens[side].text) == _WHOLE for side in (at - 1, at + 1) if 0 <= side < len(tokens))
            for at in range(*span)
        )

    # After it ran -------------------------------------------------------------------------------------

    def after(self) -> list[str]:
        """What the rows it matched say about a query that ran: raises ``ValueError`` when a JOIN counted rows more than
        once, and gives what to say beside the result."""
        notes: list[str] = []
        for select in self.read.selects:
            if len(select.sources) > 1:
                self._counted_twice(select)
                notes += self._without_a_match(select)
        for select in self.read.selects:
            notes += self._several_of_a_day(select) + self._after_a_word(select)
        return list(dict.fromkeys(notes))

    def _from(self, select: Select, *, where: bool = True) -> str:
        """The rows a SELECT reads, to count them: its FROM (and WHERE), after the query's WITH."""
        text = f"FROM {self.read.text(select.from_)}"
        return text + (f" WHERE {self.read.text(select.where)}" if where and select.where[1] else "")

    def _count(self, what: str, rows: str) -> tuple:
        return self.fetch(f"{self.read.text(self.read.with_)} SELECT {what} {rows}")[0]

    def _key(self, select: Select, source: Source) -> str:
        """What tells the rows of a source apart: a table's row number, or the columns a subquery is joined on."""
        if source.query is None:
            return f'"{source.name}".rowid'
        names = []
        for span in [other.on for other in select.sources] + [select.where]:
            for use in self.read.uses(select, span, conditions=True):
                if self._owner(select, use)[0] is source and use.name not in names:
                    names.append(use.name)
        return " || '|' || ".join(f'"{source.name}"."{name}"' for name in names)

    def _counted_twice(self, select: Select) -> None:
        """A JOIN on a name that several rows of both lists have gives each bill once for every payment."""
        rows = self._from(select)
        again: dict[int, bool] = {}

        def repeated(source: Source) -> bool:
            if id(source) not in again:
                key = self._key(select, source)
                try:
                    count, different = self._count(f"COUNT({key}), COUNT(DISTINCT {key})", rows) if key else (1, 0)
                    if key and source.query is not None:
                        held, own = self._count(f"COUNT({key}), COUNT(DISTINCT {key})", f"FROM {self.read.text(source.span)}")
                        different = different if held == own else -1
                except sqlite3.Error:
                    count, different = 1, 0
                again[id(source)] = count > different
            return again[id(source)]

        for call in self.read.calls(select, _ADDING | {"count"}):
            if call.distinct:
                continue
            uses = self.read.uses(select, call.inside, conditions=True)
            read = [source for use in uses for source in [self._owner(select, use)[0]] if source is not None and any(source is own for own in select.sources)]
            # COUNT(*) counts the rows of whichever list the JOIN doesn't repeat.
            twice = any(repeated(source) for source in read) if read else all(repeated(source) for source in select.sources)
            if twice:
                raise ValueError(
                    "the JOIN gives some rows more than once, so they are added up or counted more than once: add up each table by name in its own "
                    "subquery (SELECT name, SUM(...) ... GROUP BY name), then LEFT JOIN those"
                )

    def _without_a_match(self, select: Select) -> list[str]:
        """The rows a JOIN leaves out: a vendor with bills and no payment is not in "billed and paid by vendor"."""
        if select.where[1]:
            return []
        notes = []
        for source in select.sources:
            key = self._key(select, source)
            if not key:
                continue
            try:
                kept = self._count(f"COUNT(DISTINCT {key})", self._from(select))[0]
                held = self._count(f"COUNT(DISTINCT {key})", f"FROM {self.read.text(source.span)}")[0]
            except sqlite3.Error:
                continue
            if kept < held:
                sheets = [source.table] if source.query is None else [inner.table for part in source.query.selects for inner in part.sources]
                sheet = next((self.sheets[name] for name in sheets if name in self.sheets), None)
                named = f"{sheet.name} ({sheet.title})" if sheet else source.name
                notes.append(f"{held - kept} of the {held} {'rows' if source.query is None else 'names'} of {named} have no match in the other table and are left out")
        return notes

    def _several_of_a_day(self, select: Select) -> list[str]:
        """"WHERE date = (SELECT MAX(date) ...)" on a statement gives every row of its last day."""
        if not select.where[1] or select.limit[1] or len(select.sources) != 1 or "max" not in {token.word for token in self.read.tokens[select.where[0] : select.where[1]]}:
            return []
        for item in select.items:
            for _sheet, column in self._behind(select, item.span):
                if column.running:
                    return [f'"{column.label}" is a running balance: of several rows on one day, the {"first" if column.newest_first else "last"} listed is that day\'s']
        return []

    def _after_a_word(self, select: Select) -> list[str]:
        """"due > '2026-09-22'" keeps a row whose date cell says "Paid" or "On hold" too: a word sorts after any date."""
        notes = []
        for use in self.read.uses(select, select.where, conditions=True):
            if self.read.tokens[use.at + 1].text not in {">", ">="}:
                continue
            for sheet, column in self.bases(use):
                if column.kind == "date":
                    words = self.fetch(f"SELECT DISTINCT {column.name} FROM {sheet.name} WHERE {column.name} GLOB '[^0-9]*' LIMIT 3")
                    if words:
                        said = ", ".join(f'"{word}"' for (word,) in words)
                        notes.append(f'rows with {said} instead of a date under "{column.label}" are counted as later')
        return notes

    # What it looked for -------------------------------------------------------------------------------

    def matched_nothing(self) -> bool:
        """A WHERE of the query kept no row at all."""
        for select in self.read.selects:
            if select.where[1] and select.sources:
                try:
                    if not self._count("COUNT(*)", self._from(select))[0]:
                        return True
                except sqlite3.Error:
                    continue
        return False

    def missing(self) -> list[tuple[str, object, object]]:
        """The names the query looks for that no row has: (the name, its sheet, the column it was looked for in)."""
        found = []
        for wanted in self._filters():
            try:
                if not self.fetch(f"SELECT 1 FROM {wanted.sheet.name} WHERE {wanted.test} LIMIT 1"):
                    found.append((wanted.text, wanted.sheet, wanted.column))
            except sqlite3.Error:
                continue
        return found

    def _filters(self) -> list[Filter]:
        read = self.read
        found: list[Filter] = []
        for at, token in enumerate(read.tokens):
            select = self._select_at(at) if token.word and token.keyword not in KEYWORDS else None
            if select is None:
                continue
            after = at + 1
            left = "{}"
            if after < len(read.tokens) and read.tokens[after].text == ")" and at >= 2 and read.tokens[at - 1].text == "(" and read.called(at - 1) in _FOLDED:
                left, after = f"{read.called(at - 1)}({{}})", after + 1
            if after + 1 >= len(read.tokens) or read.tokens[after].keyword not in _EQUALS:
                continue
            sign = read.tokens[after].keyword
            literals = self._literals(after + 1)
            if not literals:
                continue
            prefixed = at >= 2 and read.tokens[at - 1].text == "."
            for sheet, column in self.bases(Use(select, at, at, read.tokens[at - 2].word if prefixed else "", token.word), frozenset()):
                if column.kind == "figure":
                    continue
                for literal in literals:
                    text = literal.rstrip(")")[literal.index("'") + 1 : -1].replace("''", "'").strip("%_* ")
                    if text:
                        test = f"{left.format(column.name)} {'=' if sign in {'in', 'is', '=='} else sign} {literal}"
                        found.append(Filter(sheet, column, test, text, at, select))
        return found

    def _literals(self, at: int) -> list[str]:
        """The texts a column is compared with: one, one inside LOWER(), or a list in brackets."""
        read = self.read
        token = read.tokens[at]
        if token.kind == "string":
            return [token.text]
        if token.word in _FOLDED and at + 3 < len(read.tokens) and read.tokens[at + 2].kind == "string" and read.closing.get(at + 1) == at + 3:
            return [read.text((at, at + 4))]
        if token.text == "(" and not read.is_query(at):
            return [read.tokens[index].text for index in range(at + 1, read.closing[at]) if read.tokens[index].kind == "string"]
        return []


def in_question(text: str, question: str) -> bool:
    """A name the query looks for is one the question gives, not one the model made up."""
    asked = [word for word in table_lookup._words(question) if len(word) >= 2]
    words = [word for word in re.findall(r"[^\W_]+", text.lower()) if len(word) >= 2]
    return bool(words) and all(table_lookup._matches(word, asked) or word in asked for word in table_lookup._words(" ".join(words)))
