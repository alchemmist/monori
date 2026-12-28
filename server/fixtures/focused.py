# Copyright (c) 2026
"""Minimal isolated baselines for journeys whose exact starting totals are the assertion."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Literal

from monori.server.app.db import DatabaseConnection
from monori.server.app.db_records import db_int
from monori.server.app.importer import tx_hash
from monori.server.app.routers.auth_router import create_user


@dataclass(frozen=True)
class Ledger:
    """One newly registered private user; all amounts are signed kopecks."""

    db: DatabaseConnection
    uid: int
    account: int

    def card(self, name: str, *, currency: str = "RUB", tail: str = "") -> int:
        """Create a distinct destination for mapping and account filters."""
        return db_int(
            self.db.execute(
                "INSERT INTO accounts(user_id,name,type,currency,card_tails,sort) "
                "VALUES (?,?,'card',?,?,2)",
                (self.uid, name, currency, tail),
            ).lastrowid
        )

    def group(self, name: str, kind: Literal["income", "expense", "goal"] = "expense") -> int:
        """Retain creation order across export and re-import."""
        return db_int(
            self.db.execute(
                "INSERT INTO category_groups(user_id,name,type_id,sort) SELECT ?,?,id,"
                "(SELECT count(*)+1 FROM category_groups WHERE user_id=?) "
                "FROM category_group_types WHERE type=?",
                (self.uid, name, self.uid, kind),
            ).lastrowid
        )

    def category(self, group: int, name: str, keywords: str = "") -> int:
        """Create a category in the case's own group."""
        return db_int(
            self.db.execute(
                "INSERT INTO categories(group_id,name,keywords,sort) "
                "VALUES (?,?,?,(SELECT count(*)+1 FROM categories WHERE group_id=?))",
                (group, name, keywords, group),
            ).lastrowid
        )

    def plan(self, category: int, amount: int, month: int = 6) -> None:
        """Assign a single budget cell for the reference year."""
        self.db.execute(
            "INSERT INTO budgets(category_id,year,month,amount) VALUES (?,2026,?,?)",
            (category, month, amount),
        )

    def purchase(
        self,
        name: str,
        amount: int,
        category: int | None = None,
        *,
        day: str = "2026-06-10",
        comment: str = "",
    ) -> int:
        """Insert a manual movement at the same civil noon as the browser clock."""
        date = day + "T12:00:00"
        owner = self.account
        return db_int(
            self.db.execute(
                "INSERT INTO transactions(account_id,date,amount,description,comment,"
                "category_id,hash,source) "
                "VALUES (?,?,?,?,?,?,?,'manual')",
                (owner, date, amount, name, comment, category, tx_hash(owner, date, amount, name)),
            ).lastrowid
        )


def _goal(book: Ledger) -> None:
    goal = book.category(book.group("Dreams", "goal"), "BMW X5")
    book.db.execute(
        "UPDATE categories SET goal_target=60000,goal_target_date='2026-08-31',"
        "goal_status='active' WHERE id=?",
        (goal,),
    )
    book.plan(goal, 10000)


def _dashboard(book: Ledger) -> None:
    salary = book.category(book.group("Earnings", "income"), "Wages")
    food = book.category(book.group("Spending"), "Food")
    book.purchase("SALARY", 90000, salary)
    book.purchase("GROCERY STORE", -25000, food)
    book.purchase("АВИАБИЛЕТЫ ДЛЯ КРУГОСВЕТНЫХ ПУТЕШЕСТВИЙ", -50000, food)
    book.purchase("LARGE HISTORICAL EXPENSE", -9000000000000000, food, day="2026-01-10")


def _statement(book: Ledger) -> None:
    card = book.card("Dollar card", currency="USD", tail="7221")
    replace(book, account=card).purchase("Repeated coffee", -1000)


def _rules(book: Ledger, category: str, merchant: str) -> None:
    book.category(book.group("Expenses"), category)
    for description in (merchant, "Bus", "Train"):
        book.purchase(description, -12000)


def _keywords(book: Ledger) -> None:
    group = book.group("Expenses")
    book.category(group, "Food", "Deli|Cafe")
    book.category(group, "Travel", "Bus|Cafe")
    book.purchase("Cafe", -12000)


def _mixed(book: Ledger) -> None:
    expense = book.group("Receipt categories")
    book.plan(book.category(expense, "Split groceries"), 60000)
    book.plan(book.category(expense, "Split household"), 45000)
    book.category(expense, "Split transport")
    income = book.group("Split income", "income")
    book.category(income, "Split salary")
    book.category(income, "Split bonus")
    book.purchase("E2E MIXED RECEIPT", -90000)
    book.purchase("E2E MIXED INCOME", 50000)


def _refund(book: Ledger) -> None:
    group = book.group("Receipt expenses")
    purchase = book.purchase("Pine Market", -10000)
    for pos, (name, amount, comment) in enumerate(
        (("Receipt books", -6000, "Paperback"), ("Receipt food", -4000, "Apples"))
    ):
        book.db.execute(
            "INSERT INTO splits(transaction_id,category_id,amount,comment,sort) VALUES (?,?,?,?,?)",
            (purchase, book.category(group, name), amount, comment, pos),
        )
    book.purchase("Pine Market refund", 1500, day="2026-06-11")


def _workbook(book: Ledger) -> None:
    card = book.card("Card")
    daily = book.group("Daily")
    groceries = book.category(daily, "Groceries", "lenta|okey")
    cafe = book.category(daily, "Cafe", "coffee")
    salary = book.category(book.group("Inflow", "income"), "Salary")
    book.purchase("PAYROLL", 90000, salary, day="2026-05-05")
    replace(book, account=card).purchase("LENTA-101", -12300, groceries, day="2026-05-15")
    replace(book, account=card).purchase("COFFEE POINT", -4500, cafe, day="2026-06-02")
    book.purchase("MISC SHOP", -700, day="2026-06-05")
    book.plan(groceries, 30000, 5)
    book.plan(groceries, 30000)
    book.plan(cafe, 5000)


def _activity(book: Ledger) -> None:
    category = book.category(book.group("Life"), "Cafe")
    book.plan(category, 30000)
    book.purchase("COFFEE SPOT", -20000, category)


def _filters(book: Ledger) -> None:
    card = book.card("Travel Card")
    daily = book.group("Daily")
    book.purchase("COFFEE POINT", -35000, book.category(daily, "Coffee"))
    book.purchase(
        "RENT JUNE", -9000000, book.category(daily, "Rent"), day="2026-06-01", comment="flat"
    )
    replace(book, account=card).purchase(
        "AIRLINE TICKET", -4500000, day="2026-06-05", comment="trip to Kazan"
    )
    book.purchase("SALARY", 15000000, day="2026-06-03")
    book.purchase("OLD PURCHASE", -120000, day="2025-11-20")


def _bounds(book: Ledger) -> None:
    for amount in (0, 100000):
        book.purchase(f"Bound {amount}", amount, day="2026-06-01")


def _unused(book: Ledger) -> None:
    book.category(book.group("Essentials"), "Groceries")


def _opening(book: Ledger) -> None:
    book.plan(book.category(book.group("Essentials"), "Rent"), 10000)


def _blank(book: Ledger) -> None:
    book.card("Card")


def _template(book: Ledger) -> None:
    book.card("Salary card")


CASES: dict[str, Callable[[Ledger], None]] = {
    "goal": _goal,
    "chart": _dashboard,
    "statement": _statement,
    "rule-history": lambda b: _rules(b, "Coffee", "Coffee cart"),
    "rule-selection": lambda b: _rules(b, "Food", "Deli"),
    "keywords": _keywords,
    "split": _mixed,
    "refund": _refund,
    "workbook": _workbook,
    "destination": _blank,
    "template": _template,
    "activity": _activity,
    "opening": _opening,
    "unused": _unused,
    "filters": _filters,
    "bounds": _bounds,
}


def create_case(db: DatabaseConnection, case: str, email: str, password: str) -> None:
    """Create only a new login and the facts required for the selected outcome."""
    populate = CASES[case]
    user = create_user(db, email, password, commit=False)
    row = db.execute("SELECT id FROM accounts WHERE user_id=?", (user.id,)).fetchone()
    if row is None:
        msg = "Missing registered cash account"
        raise ValueError(msg)
    populate(Ledger(db, user.id, db_int(row[0])))
