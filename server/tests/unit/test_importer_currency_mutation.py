# Copyright (c) 2026
"""
Pin the currency selection and normalization performed by parse_statement.

A statement row picks its currency from the mapped "op_currency" header cell
and falls back to the positional "currency" cell when the header does not map
one, then keeps only three-letter ISO codes uppercased. No test asserted
ImportRow.currency, so both a case mutation on the upper() call and an inverted
header-membership check survived the whole importer suite.
"""

from monori.server.app.importer import parse_statement


def test_statement_currency_comes_from_the_mapped_op_currency_header_cell() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Transaction currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses;Rounding;Rounded operation amount\n"
    )
    line = '05.07.2026;05.07.2026;*1;OK;-20,00;usd;-20,00;usd;;Transport;4111;"Metro";0;0;-20,00\n'
    rows, errors = parse_statement(header + line)
    assert not errors
    assert len(rows) == 1
    assert rows[0].currency == "USD"


def test_statement_currency_falls_back_to_the_positional_currency_cell() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses;Rounding;Rounded operation amount\n"
    )
    line = "05.07.2026;05.07.2026;*1;OK;-20,00;EUR;-20,00;EUR;;Transport;4111;Metro;0;0;-20,00\n"
    rows, errors = parse_statement(header + line)
    assert not errors
    assert len(rows) == 1
    assert rows[0].currency == "EUR"


def test_statement_currency_is_blank_unless_it_is_a_three_letter_code() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses;Rounding;Rounded operation amount\n"
    )
    line_1 = "05.07.2026;05.07.2026;*2;OK;-1,00;RUB.;-1,00;RUB;;Transport;4111;Metro;0;0;-1,00"
    line_2 = "05.07.2026;05.07.2026;*3;OK;-2,00;;-2,00;;;Transport;4111;Metro;0;0;-2,00"
    body = f"{line_1}\n{line_2}"
    rows, errors = parse_statement(header + body + "\n")
    assert not errors
    assert [row.currency for row in rows] == ["", ""]


def test_headerless_statement_positions_the_currency_in_column_six() -> None:
    # COLUMNS order: op_date, pay_date, card, status, op_amount, op_currency, ...
    parts = [
        "05.07.2026",
        "05.07.2026",
        "*1",
        "OK",
        "-20,00",
        "usd",
        "-20,00",
        "usd",
        "",
        "Transport",
        "4111",
        "Metro",
        "0",
        "0",
        "-20,00",
    ]
    line = "\t".join(parts) + "\n"
    rows, errors = parse_statement(line)
    assert not errors
    assert len(rows) == 1
    assert rows[0].currency == "USD"
