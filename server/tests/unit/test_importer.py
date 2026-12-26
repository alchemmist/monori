# Copyright (c) 2026
import hashlib
import pathlib
import sys

from monori.server.app.importer import (
    CategoryDefinition,
    build_rules,
    categorize,
    parse_amount_kop,
    parse_date,
    parse_statement,
    tx_hash,
)

SAMPLE_TSV = (
    "03.07.2026 19:48:24\t03.07.2026\t*2947\tOK\t-450,00\tRUB\t-450,00\tRUB\t\t"
    "Transfers\t\tSberbank\t0\t0\t-450,00\n"
    "01.07.2026 12:00:00\t01.07.2026\t*2947\tOK\t-1 500,50\tRUB\t-1 500,50\tRUB\t\t"
    "Supermarkets\t5411\tPyaterochka\t0\t0\t-1500,50\n"
    "01.07.2026\t01.07.2026\t*2947\tFAILED\t-100,00\tRUB\t-100,00\tRUB\t\t"
    "Supermarkets\t5411\tLenta\t0\t0\t-100,00\n"
)


def test_parse_date() -> None:
    with_time = parse_date("03.07.2026 19:48:24")
    without_time = parse_date("03.07.2026")
    assert with_time is not None
    assert without_time is not None
    assert with_time.isoformat() == "2026-07-03T19:48:24+00:00"
    assert without_time.isoformat() == "2026-07-03T00:00:00+00:00"
    assert parse_date("2026-07-03") is None


def test_parse_amount() -> None:
    assert parse_amount_kop("-1 500,50") == -150050
    assert parse_amount_kop("500") == 50000
    assert parse_amount_kop("0,10") == 10
    assert parse_amount_kop("abc") is None


def test_parse_amount_strips_both_space_kinds() -> None:

    assert parse_amount_kop("1 500,00") == 150000
    assert parse_amount_kop("1\u00a0500,00") == 150000


def test_parse_amount_requires_exact_browser_safe_kopecks() -> None:
    for raw in ("2,675", "-2.675", "1,000", "NaN", "inf", "90 071 992 547 409,92"):
        assert parse_amount_kop(raw) is None
    assert parse_amount_kop("90 071 992 547 409,91") == 9007199254740991
    assert parse_amount_kop("-90 071 992 547 409,91") == -9007199254740991
    assert parse_amount_kop("-,5") == -50
    assert parse_amount_kop("+.01") == 1
    assert parse_amount_kop("12,") == 1200


def test_parse_amount_blank_and_dash() -> None:
    assert parse_amount_kop("") is None
    assert parse_amount_kop("   ") is None
    assert parse_amount_kop("-") is None


def test_parse_statement() -> None:
    rows, errors = parse_statement(SAMPLE_TSV)
    assert len(rows) == 2
    assert not errors
    assert rows[0]["date"] == "2026-07-03T19:48:24"
    assert rows[0]["amount"] == -45000
    assert rows[1]["description"] == "Pyaterochka"
    assert rows[1]["amount"] == -150050


def test_parse_statement_skips_csv_header_row() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Transaction currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description;"
        "Bonuses (including cashback);"
        "Rounding to spare coins;Rounded operation amount\n"
    )
    line = '05.07.2026;05.07.2026;*1;OK;-10,00;EUR;-20,00;USD;;Transport;4111;"Metro";0;0;-20,00\n'
    rows, errors = parse_statement(header + line)
    assert not errors
    assert len(rows) == 1
    assert rows[0]["description"] == "Metro"
    assert rows[0].amount == -2000
    assert rows[0].currency == "USD"
    assert rows[0].to_sync_dict().currency == "USD"


def test_parse_statement_pairs_settlement_amount_and_currency_when_headers_reorder() -> None:
    header = (
        "Operation date;Payment amount;Payment currency;Operation amount;"
        "Transaction currency;Payment date;Card number;Status;Cashback;Category;"
        "MCC;Description\n"
    )
    line = "05.07.2026;-20,00;USD;-10,00;EUR;05.07.2026;*1;OK;;Transport;4111;Metro\n"

    rows, errors = parse_statement(header + line)

    assert not errors
    assert len(rows) == 1
    assert (rows[0].amount, rows[0].currency) == (-2000, "USD")


def test_parse_statement_rejects_blank_payment_amount_instead_of_using_operation() -> None:
    header = (
        "Operation date;Payment amount;Payment currency;Operation amount;"
        "Transaction currency;Payment date;Card number;Status;Category;MCC;Description;Cashback\n"
    )
    line = "05.07.2026;;USD;-10,00;EUR;05.07.2026;*1;OK;Transport;4111;Metro;\n"

    rows, errors = parse_statement(header + line)

    assert not rows
    assert [error.error for error in errors] == ["unparseable date or amount"]


def test_parse_statement_rejects_blank_payment_currency_with_operation_currency() -> None:
    header = (
        "Operation date;Payment amount;Payment currency;Operation amount;"
        "Transaction currency;Payment date;Card number;Status;Category;MCC;Description;Cashback\n"
    )
    line = "05.07.2026;-20,00;;-10,00;EUR;05.07.2026;*1;OK;Transport;4111;Metro;\n"

    rows, errors = parse_statement(header + line)

    assert not rows
    assert [error.error for error in errors] == ["invalid or missing statement currency"]


def test_parse_statement_uses_generic_currency_when_operation_currency_is_absent() -> None:
    header = (
        "Operation date;Operation amount;Currency;Payment date;Card number;Status;"
        "Category;MCC;Description;Cashback;Bonuses;Rounding\n"
    )
    line = "05.07.2026;-10,00;EUR;05.07.2026;*1;OK;Transport;4111;Metro;;;\n"

    rows, errors = parse_statement(header + line)

    assert not errors
    assert [(row.amount, row.currency) for row in rows] == [(-1000, "EUR")]


def test_parse_statement_maps_current_tbank_header() -> None:
    header = (
        "Имя счёта;Номер карты;Дата операции;Сумма операции;Валюта операции;"
        "Сумма в валюте счёта;Валюта счёта;Статус;Категория по-умолчанию;"
        "Ваша категория;MCC;Описание;Сообщение;Округление;"
        "Сумма операции \u0441 округлением;Бонусы (включая кэшбэк);Учёт в аналитике\n"
    )
    line = (
        "Black;*2947;03.07.2026 19:48:24;-450,00;RUB;-450,00;RUB;OK;"
        "Переводы;;;Sberbank;;;-450,00;0;Да\n"
    )

    rows, errors = parse_statement(header + line)

    assert not errors
    assert len(rows) == 1
    assert rows[0]["date"] == "2026-07-03T19:48:24"
    assert rows[0]["amount"] == -45000
    assert rows[0].currency == "RUB"
    assert rows[0]["description"] == "Sberbank"


def test_parse_statement_bad_line() -> None:
    rows, errors = parse_statement("garbage line\n")
    assert not rows
    assert len(errors) == 1


def test_parse_statement_row_fields() -> None:
    rows, _ = parse_statement(SAMPLE_TSV)
    assert rows[0]["bank_category"] == "Transfers"
    assert rows[0]["mcc"] == ""
    assert rows[0]["description"] == "Sberbank"
    assert rows[1]["bank_category"] == "Supermarkets"
    assert rows[1]["mcc"] == "5411"

    assert rows[0]["card"] == "*2947"

    assert rows[0].hash == ""


def test_tx_hash_is_scoped_to_the_account() -> None:
    a = tx_hash(1, "2026-07-03T19:48:24", -45000, "Sberbank")
    b = tx_hash(2, "2026-07-03T19:48:24", -45000, "Sberbank")
    assert a != b
    assert len(a) == len(b) == 64
    assert a == tx_hash(1, "2026-07-03T19:48:24", -45000, "Sberbank")


def test_tx_hash_binds_normalized_currency_to_the_legacy_fingerprint() -> None:
    legacy = hashlib.sha256(b"1|2026-07-03T19:48:24|-45000|Sberbank").hexdigest()
    expected = hashlib.sha256(f"{legacy}|USD".encode()).hexdigest()
    assert tx_hash(1, "2026-07-03T19:48:24", -45000, "Sberbank", " usd ") == expected
    assert tx_hash(1, "2026-07-03T19:48:24", -45000, "Sberbank") != expected


def test_parse_statement_semicolon_delimiter_and_quotes() -> None:
    line = '05.07.2026;05.07.2026;*1;OK;-20,00;RUB;-20,00;RUB;;Transport;4111;"Metro";0;0;-20,00\n'
    rows, errors = parse_statement(line)
    assert not errors
    assert len(rows) == 1

    assert rows[0]["description"] == "Metro"
    assert rows[0]["amount"] == -2000


def test_parse_statement_comma_delimiter_and_quotes() -> None:
    line = (
        '"05.07.2026","05.07.2026","*1","OK","-20,00","RUB","-20,00","RUB",'
        '"","Transport","4111","Metro",0,0,"-20,00"\n'
    )
    rows, errors = parse_statement(line)
    assert not errors
    assert len(rows) == 1
    assert rows[0]["description"] == "Metro"
    assert rows[0]["amount"] == -2000


def test_parse_statement_accepts_exactly_twelve_columns() -> None:
    line = (
        "05.07.2026 10:00:00\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\t"
        "Cafe\t5812\tStarbucks\n"
    )
    rows, errors = parse_statement(line)
    assert not errors
    assert len(rows) == 1
    assert rows[0]["description"] == "Starbucks"
    assert rows[0]["mcc"] == "5812"


def test_parse_statement_too_few_columns_reports_count_and_line() -> None:
    rows, errors = parse_statement("a;b;c\n")
    assert not rows
    assert len(errors) == 1
    assert errors[0].line == 1
    assert errors[0].error == "expected >=12 columns, got 3"
    assert errors[0].raw == "a;b;c"


def test_parse_statement_error_line_numbers_are_one_based() -> None:

    nodate = "NODATE\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\tCafe\t5812\tX"
    rows, errors = parse_statement("\n" + nodate + "\n")
    assert not rows
    assert errors[0]["line"] == 2
    assert errors[0]["error"] == "unparseable date or amount"


def test_parse_statement_needs_both_date_and_amount() -> None:
    valid = "05.07.2026\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\tCafe\t5812\tX"
    bad_date = valid.replace("05.07.2026\t05.07.2026", "NODATE\t05.07.2026", 1)
    bad_amount = valid.replace("-10,00\tRUB\t-10,00", "-10,00\tRUB\tNOPE", 1)
    for line in (bad_date, bad_amount):
        rows, errors = parse_statement(line + "\n")
        assert not rows
        assert errors[0]["error"] == "unparseable date or amount"


def test_parse_statement_strips_only_the_surrounding_quotes() -> None:

    line = (
        "05.07.2026 10:00:00\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\t"
        "Electronics\t5732\tXerox\n"
    )
    rows, errors = parse_statement(line)
    assert not errors
    assert rows[0]["description"] == "Xerox"


def test_parse_statement_unparseable_error_carries_the_raw_line() -> None:
    nodate = "NODATE\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\tCafe\t5812\tX"
    _, errors = parse_statement(nodate + "\n")
    assert errors[0]["raw"] == nodate


def test_parse_statement_continues_after_every_kind_of_skip() -> None:
    valid = "05.07.2026 10:00:00\t05.07.2026\t*1\tOK\t-10,00\tRUB\t-10,00\tRUB\t\tCafe\t5812\tGOOD"
    failed = valid.replace("\tOK\t", "\tFAILED\t").replace("GOOD", "SKIP")
    bad_date = valid.replace("05.07.2026 10:00:00", "NODATE", 1).replace("GOOD", "BADDATE")
    text = f"\na;b\n{failed}\n{bad_date}\n{valid}" + "\n"
    rows, errors = parse_statement(text)

    assert [r["description"] for r in rows] == ["GOOD"]

    assert len(errors) == 2


def test_categorize_first_rule_wins_and_sign_split() -> None:
    groups = {1: "expense", 2: "income"}
    cats: list[CategoryDefinition] = [
        CategoryDefinition(10, "Groceries", "Pyaterochka|Lenta", 1),
        CategoryDefinition(11, "Entertainment", "Lenta", 1),
        CategoryDefinition(20, "Cashback", "Cashback", 2),
    ]
    rules = build_rules(cats, groups)
    assert categorize("Pyaterochka", -100, rules) == 10
    assert categorize("LENTA", -100, rules) == 10
    assert categorize("Cashback credit", 100, rules) == 20
    assert categorize("Cashback", -100, rules) is None
    assert categorize("", -100, rules) is None


def test_build_rules_skips_empty_bad_kind_and_null_keywords() -> None:
    groups = {1: "expense", 2: "income", 3: "other"}
    cats: list[CategoryDefinition] = [
        CategoryDefinition(1, "NoKw", "", 1),
        CategoryDefinition(2, "BadKind", "x", 3),
        CategoryDefinition(3, "Groceries", "Pyaterochka | Lenta| Lenta", 1),
        CategoryDefinition(4, "Salary", "salary", 2),
        CategoryDefinition(5, "NullKw", None, 1),
    ]
    rules = build_rules(cats, groups)

    assert [r.category_id for r in rules["OUT"]] == [3]
    assert [r.category_id for r in rules["IN"]] == [4]
    assert rules["OUT"][0].name == "Groceries"

    assert rules["OUT"][0].keywords == ["pyaterochka", "lenta"]


def test_categorize_guards_on_empty_desc_and_zero_amount() -> None:
    groups = {1: "expense", 2: "income"}
    cats: list[CategoryDefinition] = [
        CategoryDefinition(10, "Cafe", "cafe", 1),
        CategoryDefinition(20, "Salary", "salary", 2),
        CategoryDefinition(30, "Decoy", "xx", 1),
    ]
    rules = build_rules(cats, groups)
    assert categorize("Cafe Pushkin", -500, rules) == 10
    assert categorize("Salary", 500, rules) == 20

    assert categorize("Cafe", 0, rules) is None

    assert categorize("Salary", 1, rules) == 20

    assert categorize("", -500, rules) is None


def test_categorize_does_not_infer_refunds() -> None:
    """Only linked refunds inherit expense categories."""
    groups = {1: "expense", 2: "income"}
    cats: list[CategoryDefinition] = [
        CategoryDefinition(10, "Groceries", "Pyaterochka", 1),
        CategoryDefinition(20, "Cashback", "Cashback|pyaterochka cashback", 2),
    ]
    rules = build_rules(cats, groups)
    assert categorize("Pyaterochka refund", 8470, rules) is None
    assert categorize("Pyaterochka cashback", 100, rules) == 20
    assert categorize("Transfer from mom", 5000, rules) is None
    assert categorize("Pyaterochka", -100, rules) == 10


def test_statement_data_containing_header_alias_is_not_a_header() -> None:
    line = "05.07.2026\t05.07.2026\t*1\tOK\t10\tRUB\t10\tRUB\t\tCafe\t5812\tstatus"
    rows, errors = parse_statement(line)
    assert not errors
    assert [row.description for row in rows] == ["status"]


def test_statement_header_missing_optional_columns_and_short_row() -> None:
    header = "operation date;operation amount;card number;a;b;c;d;e;f;g;h;i;description"
    line = "05.07.2026;10;*1;a;b;c;d;e;f;g;h;i"
    rows, errors = parse_statement(header + "\n" + line)
    assert not errors
    assert len(rows) == 1
    assert (rows[0].date, rows[0].amount, rows[0].card) == ("2026-07-05T00:00:00", 1000, "*1")
    assert (rows[0].description, rows[0].bank_category, rows[0].mcc) == ("", "", "")


def test_statement_ignores_extra_positional_columns() -> None:
    line = SAMPLE_TSV.splitlines()[0] + "\textra"
    rows, errors = parse_statement(line)
    assert not errors
    assert len(rows) == 1
    assert rows[0].description == "Sberbank"


def test_statement_error_raw_is_limited_to_200_characters() -> None:
    too_short = "x" * 220
    invalid_date = "NODATE\t05.07.2026\t*1\tOK\t10\tRUB\t10\tRUB\t\tCafe\t5812\t" + "x" * 220
    rows, errors = parse_statement(too_short + "\n" + invalid_date)
    assert not rows
    assert [error.raw for error in errors] == [too_short[:200], invalid_date[:200]]


def test_payment_amount_does_not_use_operation_currency() -> None:
    header = (
        "Operation date;Payment amount;Transaction currency;Operation amount;"
        "Payment date;Card number;Status;Category;MCC;Description;Cashback;Bonuses\n"
    )
    row = "05.07.2026;-20,00;USD;-10,00;05.07.2026;*1;OK;Transport;4111;Metro;;\n"
    rows, errors = parse_statement(header + row)
    assert not rows
    assert [error.error for error in errors] == ["invalid or missing statement currency"]


def test_reordered_payment_only_header_prefers_explicit_currency_over_generic() -> None:
    header = (
        "Payment amount;Operation date;Payment currency;Currency;Payment date;Card number;"
        "Status;Category;MCC;Description;Cashback;Bonuses\n"
    )
    row = "-20,00;05.07.2026;usd;EUR;05.07.2026;*1;OK;Transport;4111;Metro;;\n"
    rows, errors = parse_statement(header + row)
    assert not errors
    assert [(r.amount, r.currency) for r in rows] == [(-2000, "USD")]


def test_header_like_data_never_replaces_the_statement_schema() -> None:
    line = "05.07.2026;05.07.2026;*1;OK;10;RUB;10;RUB;;Сумма операции;5812;дата операции"
    for delimiter in (None, ";"):
        rows, errors = parse_statement(line + "\n" + line, delimiter=delimiter)
        assert not errors
        assert [row.description for row in rows] == ["дата операции"] * 2


def test_explicit_separator_accepts_blank_lines_before_bom_header() -> None:
    header = "operation date;operation amount;card number;a;b;c;d;e;f;g;h;i;description"
    line = "05.07.2026;10;*1;a;b;c;d;e;f;g;h;i;Cafe"
    rows, errors = parse_statement("\n\ufeff" + header + "\n" + line, delimiter=";")
    assert not errors
    assert [row.description for row in rows] == ["Cafe"]


def test_payment_currency_does_not_depend_on_header() -> None:
    header = (
        "Operation date;Payment date;Card number;Status;Operation amount;Transaction currency;"
        "Payment amount;Payment currency;Cashback;Category;MCC;Description\n"
    )
    line = "05.07.2026;;*1;OK;-10;USD;-900;RUB;;Transport;4111;Metro"
    for source in (line, header + line):
        rows, errors = parse_statement(source)
        assert not errors
        assert [(r.amount, r.currency) for r in rows] == [(-90000, "RUB")]
