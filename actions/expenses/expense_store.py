"""
Expense storage adapter.

ExpenseStore defines the interface; JSONLExpenseStore is the local JSONL backend.
To swap in Google Sheets or another MCP-backed store, implement ExpenseStore and
update finance_actions.py to instantiate the new class.
"""

import uuid
from abc import ABC, abstractmethod
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel

EXPENSE_FILE = "data/expenses.jsonl"

VALID_CATEGORIES = [
    "food",
    "transport",
    "utilities",
    "entertainment",
    "health",
    "shopping",
    "other",
]

VALID_CURRENCIES = ["RSD", "EUR", "USD", "GBP"]


class Expense(BaseModel):
    id: str
    amount: float
    currency: str
    category: str
    date: str          # ISO YYYY-MM-DD
    description: str
    created_at: str    # ISO datetime, UTC


# ---------------------------------------------------------------------------
# Interface
# ---------------------------------------------------------------------------


class ExpenseStore(ABC):
    """Interface for expense persistence.  Implement this to swap backends."""

    @abstractmethod
    def save(self, expense: Expense) -> None: ...

    @abstractmethod
    def all(self) -> List[Expense]: ...


# ---------------------------------------------------------------------------
# JSONL backend
# ---------------------------------------------------------------------------


class JSONLExpenseStore(ExpenseStore):
    """Append-only JSONL file backed store.  One JSON object per line."""

    def __init__(self, path: str = EXPENSE_FILE) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(self, expense: Expense) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(expense.model_dump_json() + "\n")

    def all(self) -> List[Expense]:
        if not self.path.exists():
            return []
        expenses: List[Expense] = []
        with self.path.open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    expenses.append(Expense.model_validate_json(line))
        return expenses


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

_TODAY_ALIASES = {"today", "danas"}
_YESTERDAY_ALIASES = {"yesterday", "juče", "juce", "juche"}


def parse_date(value: str) -> date:
    """
    Parse a user-supplied date string.

    Accepts:
      - "today" / "danas"
      - "yesterday" / "juče" / "juce"
      - Any ISO 8601 date: "YYYY-MM-DD"

    Raises ValueError for unrecognised input.
    """
    cleaned = value.strip().lower()
    today = date.today()
    if cleaned in _TODAY_ALIASES:
        return today
    if cleaned in _YESTERDAY_ALIASES:
        return today - timedelta(days=1)
    return date.fromisoformat(cleaned)


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


def _in_period(
    expense_date: date,
    period: str,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> bool:
    today = date.today()
    if period == "today":
        return expense_date == today
    if period == "this_week":
        start = today - timedelta(days=today.weekday())
        return expense_date >= start
    if period == "last_week":
        end = today - timedelta(days=today.weekday() + 1)   # last Sunday
        start = end - timedelta(days=6)                      # last Monday
        return start <= expense_date <= end
    if period == "this_month":
        return expense_date.year == today.year and expense_date.month == today.month
    if period == "last_month":
        if today.month == 1:
            return expense_date.year == today.year - 1 and expense_date.month == 12
        return expense_date.year == today.year and expense_date.month == today.month - 1
    if period == "all_time":
        return True
    if period == "custom":
        from_ok = expense_date >= date_from if date_from else True
        to_ok = expense_date <= date_to if date_to else True
        return from_ok and to_ok
    return False


def compute_analytics(
    expenses: List[Expense],
    period: str,
    category_filter: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> Dict:
    """
    Returns a dict with keys:
      - total          float  (sum across all currencies, raw)
      - currency_totals  dict  {currency: float}
      - by_category    dict  {category: float}  (amounts in mixed currencies)
      - count          int
      - period         str
      - category_filter  str | None
    """
    filtered = [
        e for e in expenses
        if _in_period(date.fromisoformat(e.date), period, date_from, date_to)
    ]
    if category_filter:
        filtered = [e for e in filtered if e.category == category_filter.lower()]

    currency_totals: Dict[str, float] = {}
    by_category: Dict[str, float] = {}
    for e in filtered:
        currency_totals[e.currency] = currency_totals.get(e.currency, 0.0) + e.amount
        by_category[e.category] = by_category.get(e.category, 0.0) + e.amount

    return {
        "total": sum(currency_totals.values()),
        "currency_totals": currency_totals,
        "by_category": by_category,
        "count": len(filtered),
        "period": period,
        "category_filter": category_filter,
        "date_from": date_from,
        "date_to": date_to,
    }


def _period_label(stats: Dict) -> str:
    if stats["period"] == "custom":
        d_from = stats.get("date_from")
        d_to = stats.get("date_to")
        if d_from and d_to:
            return f"{d_from} – {d_to}"
        if d_from:
            return f"from {d_from}"
        if d_to:
            return f"up to {d_to}"
        return "custom range"
    return stats["period"].replace("_", " ").title()


def format_analytics_message(stats: Dict) -> str:
    """Formats analytics stats into a human-readable string."""
    if stats["count"] == 0:
        label = _period_label(stats)
        cat = f" in {stats['category_filter']}" if stats["category_filter"] else ""
        return f"No expenses recorded for {label}{cat}."

    cat_note = f" (category: {stats['category_filter']})" if stats["category_filter"] else ""

    currency_lines = "\n".join(
        f"  • {cur}: {amt:,.2f}"
        for cur, amt in sorted(stats["currency_totals"].items())
    )

    by_cat = stats["by_category"]
    category_lines = "\n".join(
        f"  • {cat}: {amt:,.2f}"
        for cat, amt in sorted(by_cat.items(), key=lambda x: x[1], reverse=True)
    )

    return (
        f"Period: {period_label}{cat_note}\n"
        f"Expenses: {stats['count']}\n"
        f"\nBy currency:\n{currency_lines}\n"
        f"\nBy category:\n{category_lines}"
    )
