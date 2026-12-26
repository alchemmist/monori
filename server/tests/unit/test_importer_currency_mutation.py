# Copyright (c) 2026
"""Verify settlement currency selection and normalization for statement imports."""

from monori.server.app.importer import parse_statement


def test_statement_currency_comes_from_the_mapped_payment_currency_header_cell() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Transaction currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses;Rounding;Rounded operation amount\n"
    )
    line = '05.07.2026;05.07.2026;*1;OK;-17,00;eur;-20,00;usd;;Transport;4111;"Metro";0;0;-20,00\n'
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


def test_explicit_payment_currency_takes_priority_over_generic_currency() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses;Rounding;Rounded operation amount\n"
    )
    line_1 = "05.07.2026;05.07.2026;*2;OK;-1,00;RUB.;-1,00;RUB;;Transport;4111;Metro;0;0;-1,00"
    line_2 = "05.07.2026;05.07.2026;*3;OK;-2,00;;-2,00;;;Transport;4111;Metro;0;0;-2,00"
    body = f"{line_1}\n{line_2}"
    rows, errors = parse_statement(header + body + "\n")
    assert [row.currency for row in rows] == ["RUB"]
    assert [(error.line, error.error) for error in errors] == [
        (3, "invalid or missing statement currency")
    ]


def test_blank_currency_cells_do_not_enable_account_currency_fallback() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Transaction currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description\n"
    )
    line = "05.07.2026;;*1;OK;-10;;-900;  ;;Transport;4111;Metro"
    operation_only = header.replace("Payment currency", "Other")
    for source in (line, header + line, operation_only + line):
        rows, errors = parse_statement(source)
        assert not rows
        assert [error.error for error in errors] == ["invalid or missing statement currency"]

    no_currency = operation_only.replace("Transaction currency", "Extra")
    rows, errors = parse_statement(no_currency + line)
    assert not errors
    assert [row.currency for row in rows] == [""]


def test_headerless_statement_positions_the_currency_in_column_eight() -> None:
    parts = [
        "05.07.2026",
        "05.07.2026",
        "*1",
        "OK",
        "-20,00",
        "eur",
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


def test_invalid_payment_values_do_not_fall_back_to_foreign_amount() -> None:
    for settlement in (";RUB", "-900;RUB.", "-900;"):
        line = f"05.07.2026;;*1;OK;-10;USD;{settlement};;Transport;4111;Metro"
        rows, errors = parse_statement(line)
        assert not rows
        assert len(errors) == 1
