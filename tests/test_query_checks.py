"""A query that runs is not yet an answer: what it does with the sheet's columns is looked at first, and what its
result doesn't cover is said beside it."""

from __future__ import annotations

import pytest

from controller_inbox import table_lookup, table_query
from controller_inbox.sql_reading import Statement, Unreadable
from controller_inbox.table_query import Tables


def _sheet(name: str, headings: str, *rows: str) -> str:
    """A workbook's sheet as CloseDesk reads one: "Vendor | Amount", then a line for each row ("" for a blank cell)."""
    labels = [label.strip() for label in headings.split("|")]
    lines = [f'[sheet "{name}" A1:{chr(64 + len(labels))}{len(rows) + 1}]', " | ".join(f"{chr(65 + n)}1: {label}" for n, label in enumerate(labels))]
    for at, row in enumerate(rows, start=2):
        cells = [cell.strip() or "not listed" for cell in row.split("|")]
        lines.append(" | ".join(f"{chr(65 + n)}{at} ({label}): {cell}" for n, (label, cell) in enumerate(zip(labels, cells))))
    return "\n".join(lines) + "\n"


def _tables(*sheets: str, question: str = "") -> Tables:
    return Tables([("book.xlsx", "\n".join(sheets))], question)


def _ask(tables: Tables, *queries: str, question: str = "?") -> tuple[str, list[str]]:
    """What the model is given for the queries it writes, and what it was told after each that wouldn't do."""
    told: list[str] = []

    def complete(_settings, messages, **_kind):
        told.append(messages[-1]["content"])
        return "Table: t1.\nRows: those asked.\nValue: the one asked.\nSQL: " + queries[min(len(told), len(queries)) - 1]

    found = table_query.ask(None, tables, question, complete=complete)
    return (tables.render(found) if found else ""), told[1:]


# An aging with each invoice in one bucket and the others blank.
AGING = _sheet(
    "Aging", "Vendor | Invoice | Current | 1-30 | 31-60 | Over 60 | Total",
    "Alpha | A1 | 100 | | | | 100", "Alpha | A2 | | 200 | | | 200", "Beta | B1 | | | 300 | | 300", "Beta | B2 | | | | 400 | 400",
)
TRIAL_BALANCE = _sheet(
    "TB", "Acct | Account Name | Debit | Credit",
    "1000 | Cash | 520 | 20", "1200 | Receivables | 300 | ", "2000 | Payables | | 200", "4000 | Revenue | | 1000", "5000 | Expense | 400 | ",
)
STATEMENT = _sheet(
    "Bank", "Date | Description | Amount | Balance",
    "2026-09-01 | Opening | | 1,000", "2026-09-05 | Fee | -50 | 950", "2026-09-05 | Deposit | 200 | 1,150", "2026-09-09 | Rent | -100 | 1,050",
    "2026-09-30 | Fuel | -30 | 1,020", "2026-09-30 | Deposit | 500 | 1,520",
)
MARGINS = _sheet(
    "Sales", "Customer | Revenue | Cost | Profit | Margin",
    "Ames | 1,000 | 750 | 250 | 25.0%", "Boyd | 2,000 | 1,000 | 1,000 | 50.0%", "Cole | 500 | 450 | 50 | 10.0%", "Dunn | 400 | 300 | 100 | 25.0%",
)
BILLS = _sheet("Bills", "Vendor | Invoice | Amount", "Acme | X1 | 100", "Acme | X2 | 200", "Beta | X3 | 300", "Core | X4 | 50")
PAYMENTS = _sheet("Payments", "Payee | Check | Paid", "Acme | c1 | 50", "Acme | c2 | 60", "Beta | c3 | 300")


# What a total is made of ------------------------------------------------------------------------------


def test_an_aging_with_blank_buckets_adds_up_every_bucket():
    tables = _tables(AGING)
    assert "= current_col + c_1_30 + c_31_60 + over_60 on every row" in tables.schema()
    assert tables.run("SELECT SUM(amount) FROM t1_cells")[1] == [(1000.0,)]


def test_no_formula_is_given_that_leaves_out_most_rows():
    # Nearly everything is current: the last two buckets alone fit every row that has one of them.
    rows = [f"V{n} | I{n} | {100 + n} | | | | {100 + n}" for n in range(17)] + [
        "W1 | J1 | | 5 | | | 5", "W2 | J2 | | | 7 | | 7", "W3 | J3 | | | 9 | | 9", "W4 | J4 | | | | 8 | 8"]
    schema = _tables(_sheet("Aging", "Vendor | Invoice | Current | 1-30 | 31-60 | Over 60 | Total", *rows)).schema()
    assert "= c_31_60 + over_60" not in schema and "= c_1_30 + c_31_60" not in schema


# Blank cells ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("sql", "value"), [
    ("SELECT SUM(total - current_col) AS past_due FROM t1", 900.0),
    ("SELECT SUM(c_1_30 + c_31_60 + over_60) AS past_due FROM t1", 900.0),
    ("SELECT SUM(x.total - x.current_col) FROM t1 AS x", 900.0),
    ("SELECT SUM(c_31_60) + SUM(over_60) FROM t1 WHERE vendor = 'Alpha'", 0.0),
    ("SELECT (SELECT SUM(total) FROM t1) - (SELECT SUM(over_60) FROM t1 WHERE vendor = 'Alpha') AS d", 1000.0),
    ("SELECT ROUND(SUM(total) - SUM(current_col), 2) FROM t1", 900.0),
    ("SELECT MIN(-total) FROM t1", -400.0),
])
def test_a_blank_cell_adds_nothing_and_takes_no_row_away(sql, value):
    assert _tables(AGING).run(sql)[1] == [(value,)]


def test_each_accounts_net_is_worked_out_though_it_has_only_a_debit_or_a_credit():
    names, rows, _more = _tables(TRIAL_BALANCE).run("SELECT account_name, debit - credit FROM t1")
    assert names == ["account_name", "debit - credit"], "a result keeps the name it was given"
    assert rows == [("Cash", 500.0), ("Receivables", 300.0), ("Payables", -200.0), ("Revenue", -1000.0), ("Expense", 400.0)]
    assert _tables(TRIAL_BALANCE).run("SELECT SUM(debit-credit) FROM t1")[1] == [(0.0,)]


# A running balance ------------------------------------------------------------------------------------


@pytest.mark.parametrize("sql", [
    "SELECT SUM(balance) FROM t1",
    "SELECT SUM(COALESCE(balance, 0)) FROM t1",
    "SELECT SUM(1*balance) FROM t1",
    "SELECT SUM(b) FROM (SELECT balance AS b FROM t1)",
    "SELECT SUM(balance) FROM (SELECT * FROM t1)",
    "WITH x AS (SELECT balance AS b FROM t1) SELECT TOTAL(x.b) FROM x",
    "WITH x(b) AS (SELECT balance FROM t1) SELECT AVG(b) FROM x",
    "SELECT date, SUM(balance) OVER (ORDER BY date) FROM t1",
    "SELECT description FROM t1 GROUP BY description ORDER BY SUM(balance) DESC LIMIT 1",
])
def test_a_running_balance_is_never_added_up_in_any_form(sql):
    with pytest.raises(ValueError, match="running balance"):
        _tables(STATEMENT).run(sql)


def test_the_days_last_balance_is_the_closing_one():
    tables = _tables(STATEMENT)
    assert tables.run("SELECT date, balance FROM t1 ORDER BY date DESC LIMIT 1")[1] == [("2026-09-30", 1520.0)]
    assert tables.run("SELECT balance FROM t1 WHERE date <= '2026-09-05' ORDER BY date DESC LIMIT 1")[1] == [(1150.0,)]
    assert tables.run("SELECT balance FROM t1 ORDER BY date LIMIT 1")[1] == [(1000.0,)]
    assert tables.run("SELECT (SELECT balance FROM t1 ORDER BY date DESC LIMIT 1) AS closing")[1] == [(1520.0,)]
    with pytest.raises(ValueError, match="any one row's"):
        tables.run("SELECT MAX(date), balance FROM t1")
    shown, _told = _ask(tables, "SELECT date, balance FROM t1 WHERE date = (SELECT MAX(date) FROM t1)")
    assert "of several rows on one day, the last listed is that day's" in shown


def test_a_statement_listed_newest_first_closes_with_its_first_row():
    newest = _sheet(
        "Bank", "Date | Description | Amount | Balance", "2026-09-30 | Deposit | 500 | 1,520", "2026-09-30 | Fuel | -30 | 1,020",
        "2026-09-09 | Rent | -100 | 1,050", "2026-09-05 | Deposit | 200 | 1,150", "2026-09-05 | Fee | -50 | 950", "2026-09-01 | Opening | | 1,000",
    )
    assert _tables(newest).run("SELECT balance FROM t1 ORDER BY date DESC LIMIT 1")[1] == [(1520.0,)]
    assert _tables(newest).run("SELECT balance FROM t1 WHERE date < '2026-09-09' ORDER BY date DESC LIMIT 1")[1] == [(1150.0,)]


# Percents ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("sql", "shown"), [
    ("SELECT SUM(profit)/SUM(revenue) AS margin FROM t1", "Margin: 0.3590"),
    ("SELECT SUM(profit)*100.0/SUM(revenue) AS margin FROM t1", "Margin: 35.90%"),
    ("SELECT customer, profit/revenue AS margin FROM t1 LIMIT 1", "Customer: Ames | Margin: 0.2500"),
    ("SELECT AVG(margin) AS margin FROM t1", "Margin: 27.5%"),
    ("SELECT margin AS m FROM t1 WHERE customer = 'Boyd'", "m: 50.0%"),
    ("SELECT SUM(revenue*margin/100) AS margin FROM t1", "Margin: 1,400"),
])
def test_a_percent_sign_is_only_on_a_percent(sql, shown):
    given, _told = _ask(_tables(MARGINS), sql)
    assert given.splitlines()[-1] == shown


def test_percents_are_not_added_up_unless_they_are_shares_of_one_whole():
    with pytest.raises(ValueError, match="don't add up"):
        _tables(MARGINS).run("SELECT SUM(margin) FROM t1")
    shares = _sheet("Mix", "Region | Sales | Share", "East | 250 | 25.0%", "West | 500 | 50.0%", "North | 250 | 25.0%")
    assert _ask(_tables(shares), "SELECT SUM(share) AS together FROM t1 WHERE region != 'North'")[0].endswith("together: 75.0%")


def test_an_amount_times_a_percent_is_asked_again_when_it_is_a_hundred_times_too_much():
    given, told = _ask(_tables(MARGINS), "SELECT SUM(revenue * margin) AS profit FROM t1", "SELECT SUM(revenue * margin / 100) AS profit FROM t1")
    assert "divide by 100" in told[0] and given.endswith("Profit: 1,400")


# Currencies -------------------------------------------------------------------------------------------


def test_currencies_are_not_added_together_through_a_subquery():
    tables = _tables(_sheet("Open", "Vendor | Currency | Amount", "Alpha | USD | 100", "Beta | EUR | 250", "Gamma | USD | 300", "Delta | CAD | 50"))
    for sql in (
        "SELECT SUM(COALESCE(amount, 0)) FROM t1",
        "SELECT SUM(x) FROM (SELECT currency, SUM(amount) AS x FROM t1 GROUP BY currency)",
        "SELECT SUM(amount) FROM t1 WHERE currency = 'USD' OR vendor = 'Beta'",
        "SELECT SUM(amount) FROM t1 WHERE currency IN ('USD', 'EUR')",
    ):
        with pytest.raises(ValueError, match="more than one currency"):
            tables.run(sql)
    assert tables.run("SELECT currency, SUM(amount) FROM t1 GROUP BY 1 ORDER BY 1")[1] == [("CAD", 50.0), ("EUR", 250.0), ("USD", 400.0)]
    assert tables.run("SELECT SUM(x) FROM (SELECT amount AS x FROM t1 WHERE currency = 'USD')")[1] == [(400.0,)]
    assert tables.run("SELECT SUM(CASE WHEN currency = 'EUR' THEN amount END) FROM t1")[1] == [(250.0,)]


# Joins ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("sql", [
    "SELECT t1.vendor, SUM(t1.amount), SUM(t2.paid) FROM t1 JOIN t2 ON t1.vendor = t2.payee GROUP BY t1.vendor",
    "SELECT SUM(amount) FROM t1 JOIN t2 ON vendor = payee",
    "SELECT COUNT(*) FROM t1 a JOIN t2 b ON a.vendor = b.payee",
    "SELECT SUM(b.amount) FROM t1 b JOIN (SELECT payee, paid FROM t2) p ON p.payee = b.vendor",
    "SELECT SUM(p.paid) FROM t1 b JOIN (SELECT payee, SUM(paid) AS paid FROM t2 GROUP BY payee) p ON p.payee = b.vendor",
    "SELECT SUM(DISTINCT amount) FROM t1 JOIN t2 ON vendor = payee",
])
def test_a_join_that_counts_a_bill_once_for_each_payment_is_refused(sql):
    with pytest.raises(ValueError, match="more than once|two equal amounts"):
        _tables(BILLS, PAYMENTS).run(sql)


def test_lists_added_up_by_name_first_can_be_joined():
    tables = _tables(BILLS, PAYMENTS)
    sql = (
        "SELECT b.vendor, b.billed, p.paid, b.billed - p.paid AS open FROM (SELECT vendor, SUM(amount) AS billed FROM t1 GROUP BY vendor) b "
        "LEFT JOIN (SELECT payee, SUM(paid) AS paid FROM t2 GROUP BY payee) p ON p.payee = b.vendor ORDER BY b.vendor"
    )
    assert tables.run(sql)[1] == [("Acme", 300.0, 110.0, 190.0), ("Beta", 300.0, 300.0, 0.0), ("Core", 50.0, None, 50.0)]
    # A bill's vendor is in one row of the grouped list: the bills are each counted once.
    sql = "WITH p AS (SELECT payee, SUM(paid) AS paid FROM t2 GROUP BY payee) SELECT SUM(b.amount) AS billed FROM t1 b JOIN p ON p.payee = b.vendor"
    given, told = _ask(tables, sql)
    assert not told and given.endswith("billed: 600")
    assert "1 of the 4 rows of t1" in given and "have no match in the other table and are left out; say so" in given


# Names that aren't in the sheet --------------------------------------------------------------------------


@pytest.mark.parametrize("sql", [
    "SELECT COUNT(*) FROM t1 WHERE vendor LIKE '%zeta%'",
    "SELECT COALESCE(SUM(amount),0) FROM t1 WHERE vendor LIKE '%zeta%'",
    "SELECT TOTAL(amount) FROM t1 WHERE LOWER(vendor) = 'zeta'",
    "SELECT SUM(amount) FROM t1 WHERE vendor IN ('Zeta')",
    "SELECT invoice, amount FROM t1 WHERE vendor LIKE '%zeta%'",
])
def test_a_vendor_who_isnt_in_the_sheet_is_said_by_name_not_owed_0(sql):
    given, told = _ask(_tables(BILLS), sql, question="How much do we owe Zeta?")
    assert "No row of t1 has 'zeta' under vendor." in told[0].replace("Zeta", "zeta"), "asked again first, with why"
    assert 'Caution: no row of t1 (book.xlsx / sheet "Bills" A1:C5) has "zeta" under "Vendor"; say so.' in given.replace('"Zeta"', '"zeta"')
    # A name the model made up says nothing about the one asked for.
    assert _ask(_tables(BILLS), sql, question="How much do we owe Acme?")[0] == ""


def test_a_name_left_out_beside_one_that_is_there_is_said_too():
    given, told = _ask(_tables(BILLS), "SELECT SUM(amount) AS owed FROM t1 WHERE vendor LIKE '%acme%' OR vendor LIKE '%zeta%'", question="What do we owe Acme and Zeta?")
    assert not told and 'has "zeta" under "Vendor"; say so.' in given and given.endswith("owed: 300")


def test_a_count_of_0_that_is_the_answer_is_given_at_once():
    given, told = _ask(_tables(BILLS), "SELECT COUNT(*) AS n FROM t1 WHERE amount > 5000", question="How many bills are over 5,000?")
    assert not told and given.endswith("n: 0") and "no row matched" in given


def test_a_word_in_a_date_column_is_not_quietly_later_than_a_date():
    tables = _tables(_sheet("Due", "Vendor | Due | Amount", "Ames | 9/1/2026 | 5", "Boyd | 10/1/2026 | 7", "Cole | On hold | 900", "Dunn | 11/2/2026 | 3", "East | 12/1/2026 | 4"))
    given, _told = _ask(tables, "SELECT SUM(amount) AS due FROM t1 WHERE due > '2026-09-22'")
    assert 'Caution: rows with "On hold" instead of a date under "Due" are counted as later' in given


# Reading the query --------------------------------------------------------------------------------------


def test_a_query_is_taken_apart():
    read = Statement(
        "WITH a AS (SELECT x, SUM(y) total FROM t1 GROUP BY x) SELECT a.x AS \"The name\", COUNT(*), (SELECT 1) FROM a LEFT JOIN t2 AS b ON b.x = a.x "
        "WHERE a.total > 5 AND a.x IS DISTINCT FROM 'where' GROUP BY 1 HAVING COUNT(*) > 1 ORDER BY 2 DESC LIMIT 5"
    )
    top = read.query.selects[0]
    assert [read.name_of(item) for item in top.items] == ["the name", "count(*)", "(select 1)"]
    assert [(source.name, source.table, source.join) for source in top.sources] == [("a", "", ""), ("b", "t2", "left")]
    assert read.text(top.where) == "a.total > 5 AND a.x IS DISTINCT FROM 'where'"
    assert (read.text(top.group), read.text(top.having), read.text(top.order), read.text(top.limit)) == ("1", "COUNT(*) > 1", "2 DESC", "5")
    assert [read.name_of(item) for item in top.sources[0].query.selects[0].items] == ["x", "total"]


@pytest.mark.parametrize("sql", ["SELECT (1", "SELECT 1)", "SELECT x FROM (t1 JOIN t2 ON 1=1)", "SELECT 1 UNION", "WITH a SELECT 1", "SELECT " + "(SELECT " * 40 + "1" + ")" * 40, ""])
def test_a_query_that_cant_be_followed_says_so(sql):
    with pytest.raises(Unreadable):
        Statement(sql)


# What the sheet leaves unsaid ----------------------------------------------------------------------------


GROUPED = _sheet(
    "Open", "Vendor | Invoice | Due Date | Amount",
    "Alpha | I1 | 9/1/2026 | 500", "| I2 | 9/3/2026 | 300", "| I3 | 9/4/2026 | 250", "Beta | I4 | 9/5/2026 | 100", "| I5 | 9/6/2026 | 50",
)


def test_a_vendor_printed_once_for_its_group_has_all_its_rows():
    given, _told = _ask(_tables(GROUPED), "SELECT SUM(amount) AS owed FROM t1 WHERE vendor LIKE '%alpha%'")
    assert given.endswith("owed: 1,050") and '"Vendor" is printed once for each group in the sheet' in given
    assert _tables(GROUPED).run("SELECT vendor, SUM(amount) FROM t1 GROUP BY vendor")[1] == [("Alpha", 1050.0), ("Beta", 150.0)]
    found = table_lookup.lookup(GROUPED, "How much do we owe Alpha?")
    assert "1,050" in found and "over 3 rows" in found


def test_a_name_left_out_of_a_list_stays_blank_and_is_said():
    listed = _sheet("Open", "Vendor | Invoice | Amount", "Alpha | I1 | 500", "Alpha | I2 | 300", "| I3 | 250", "Beta | I4 | 100", "Core | I5 | 40")
    given, _told = _ask(_tables(listed), "SELECT SUM(amount) AS owed FROM t1 WHERE vendor LIKE '%alpha%'")
    assert given.endswith("owed: 800") and 'Caution: "Vendor" is blank on 1 of the 5 rows, which may belong to the name above them' in given
    assert "blank on 1 of its rows" in _tables(listed).schema()


@pytest.mark.parametrize("label", ["Sum", "Sum:", "TTL", "G/T", "All vendors", "Gesamt"])
def test_a_last_row_that_adds_up_the_others_is_a_total(label):
    sheet = _sheet("Open", "Vendor | Invoice | Amount", "Alpha | I1 | 500", "Beta | I2 | 300", "Gamma | I3 | 100", f"{label} | | 900")
    assert _tables(sheet).run("SELECT SUM(amount) FROM t1")[1] == [(900.0,)]
    assert "over 3 rows: 900" in table_lookup.lookup(sheet, "What is the total amount?")


def test_a_last_row_that_may_be_a_total_is_said_to_be_one():
    sheet = _sheet("Open", "Vendor | Amount", "Alpha | 500", "Beta | 300", "Gamma | 100", "Everyone | 900")
    given, _told = _ask(_tables(sheet), "SELECT SUM(amount) AS owed FROM t1")
    assert 'Caution: the last row of t1, "Everyone", is exactly what the rows above it add up to' in given
    found = table_lookup.answer(sheet, "What is the total amount?")
    assert 'the last row, "Everyone"' in table_lookup.render(found) and not found.points


@pytest.mark.parametrize("name", ["TTL Logistics", "Sum Corp", "All Vendors Supply"])
def test_a_vendor_whose_name_starts_like_a_total_is_a_vendor(name):
    sheet = _sheet("Open", "Vendor | Invoice | Amount", "Alpha | I1 | 500", f"{name} | I2 | 300", "Gamma | I3 | 100", "Delta | I4 | 900")
    assert _tables(sheet).run("SELECT SUM(amount) FROM t1")[1] == [(1800.0,)]


@pytest.mark.parametrize("question", ["What is the total margin?", "What is the margin in total?"])
def test_percents_are_listed_not_totalled(question):
    found = table_lookup.answer(MARGINS, question)
    shown = table_lookup.render(found)
    assert "110" not in shown and "not added up" in shown and "Boyd: 50.0%" in shown
    assert "exactly" not in shown and not found.points
    shares = _sheet("Mix", "Region | Sales | Share", "East | 250 | 25.0%", "West | 500 | 50.0%", "North | 250 | 25.0%")
    assert "100.0%" in table_lookup.lookup(shares, "What is the total share?")


# A sheet for each month --------------------------------------------------------------------------------


def _months(*names: str) -> list[str]:
    return [_sheet(name, "Vendor | Invoice | Amount", *[f"V{n} | {name}-{n} | 100" for n in range(5)]) for name in names]


YEAR = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def test_a_workbook_with_a_sheet_for_each_month_is_queried_as_one_list():
    tables = _tables(*_months(*YEAR), question="What is the total amount for the year?")
    assert tables.run("SELECT SUM(amount) FROM t1")[1] == [(6000.0,)]
    assert tables.run("SELECT SUM(amount) FROM t1 WHERE sheet = 'Mar'")[1] == [(500.0,)]
    given, _told = _ask(tables, "SELECT SUM(amount) AS year_total FROM t1")
    assert given.endswith("year_total: 6,000") and "this is over all 12 sheets together" in given


def test_a_sheet_that_adds_up_the_others_is_not_one_of_them():
    every = _sheet("Year", "Vendor | Invoice | Amount", *[f"V{n} | {name}-{n} | 100" for name in YEAR for n in range(5)])
    tables = _tables(every, *_months(*YEAR))
    assert sorted(tables.run(f"SELECT SUM(amount) FROM {name}")[1][0][0] for name in ("t1", "t2")) == [6000.0, 6000.0]


def test_a_total_of_some_sheets_says_which_and_names_the_others():
    tables = _tables(*_months("Jan", "Feb", "Mar"))
    given, _told = _ask(tables, "SELECT SUM(amount) AS total FROM t2")
    assert 'Caution: this covers only the sheet "Feb", not "Jan", "Mar", which have the same columns; say so.' in given
    every = "SELECT SUM(a) AS total FROM (SELECT amount AS a FROM t1 UNION ALL SELECT amount FROM t2 UNION ALL SELECT amount FROM t3)"
    assert "covers only" not in _ask(tables, every)[0]


def test_tables_past_the_ones_loaded_are_named_beside_the_result():
    sheets = [_sheet(f"Part {n}", f"Vendor | Item {n} | Amount", f"A | x{n} | 1", f"B | y{n} | 2") for n in range(8)]
    given, _told = _ask(_tables(*sheets), "SELECT SUM(amount) AS total FROM t1")
    assert 'Caution: the file has more tables than were read for this: book.xlsx / sheet "Part 6"; book.xlsx / sheet "Part 7" are not in it; say so.' in given


def test_the_total_over_the_months_is_given_with_each_sheets_own():
    text = "\n".join(_months(*YEAR))
    found = table_lookup.answer(text, "What is the total amount for the year?")
    shown = table_lookup.render(found)
    assert 'Total of "Amount" (all 12 sheets, "Jan" to "Dec") over 60 rows: 6,000' in shown and '(sheet "Dec" A1:C6) over 5 rows: 500' in shown
    assert "exactly" not in shown and not found.points and not found.exact
    # A question that names the sheet, or a name only one has, is answered from that one.
    assert "exactly" in table_lookup.lookup(text, "What is the total amount on the Mar sheet?")
    assert "Mar-3" in table_lookup.lookup(text, "What is the amount of invoice Mar-3?") and "Feb-3" not in table_lookup.lookup(text, "What is the amount of invoice Mar-3?")
