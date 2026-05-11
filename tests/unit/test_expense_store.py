"""
Unit tests for actions/expenses/expense_store.py

Run with:
    .venv/bin/pytest tests/unit/test_expense_store.py -v
"""

import uuid
from datetime import date, timedelta

import pytest

from actions.expenses.expense_store import (
    Expense,
    JSONLExpenseStore,
    compute_analytics,
    format_analytics_message,
    parse_date,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _expense(
    *,
    amount: float = 100.0,
    currency: str = "RSD",
    category: str = "food",
    expense_date: date | None = None,
    description: str = "test",
) -> Expense:
    today = date.today()
    return Expense(
        id=str(uuid.uuid4()),
        amount=amount,
        currency=currency,
        category=category,
        date=(expense_date or today).isoformat(),
        description=description,
        created_at="2026-01-01T00:00:00",
    )


# ---------------------------------------------------------------------------
# parse_date
# ---------------------------------------------------------------------------


class TestParseDate:
    def test_today_en(self):
        assert parse_date("today") == date.today()

    def test_today_sr(self):
        assert parse_date("danas") == date.today()

    def test_yesterday_en(self):
        assert parse_date("yesterday") == date.today() - timedelta(days=1)

    def test_yesterday_sr_variants(self):
        yesterday = date.today() - timedelta(days=1)
        assert parse_date("juče") == yesterday
        assert parse_date("juce") == yesterday

    def test_iso_format(self):
        assert parse_date("2026-03-15") == date(2026, 3, 15)

    def test_iso_format_past(self):
        assert parse_date("2024-12-31") == date(2024, 12, 31)

    def test_invalid_raises(self):
        with pytest.raises(ValueError):
            parse_date("next tuesday")

    def test_strips_whitespace(self):
        assert parse_date("  today  ") == date.today()


# ---------------------------------------------------------------------------
# JSONLExpenseStore
# ---------------------------------------------------------------------------


class TestJSONLExpenseStore:
    def test_empty_store_returns_empty_list(self, tmp_path):
        store = JSONLExpenseStore(path=str(tmp_path / "expenses.jsonl"))
        assert store.all() == []

    def test_save_and_reload(self, tmp_path):
        path = str(tmp_path / "expenses.jsonl")
        store = JSONLExpenseStore(path=path)
        e = _expense(amount=500.0, currency="EUR", category="transport")
        store.save(e)

        loaded = store.all()
        assert len(loaded) == 1
        assert loaded[0].id == e.id
        assert loaded[0].amount == 500.0
        assert loaded[0].currency == "EUR"
        assert loaded[0].category == "transport"

    def test_multiple_saves_append(self, tmp_path):
        path = str(tmp_path / "expenses.jsonl")
        store = JSONLExpenseStore(path=path)
        store.save(_expense(amount=100.0))
        store.save(_expense(amount=200.0))
        store.save(_expense(amount=300.0))

        all_expenses = store.all()
        amounts = sorted(e.amount for e in all_expenses)
        assert amounts == [100.0, 200.0, 300.0]

    def test_creates_parent_directory(self, tmp_path):
        nested = tmp_path / "nested" / "dir" / "expenses.jsonl"
        store = JSONLExpenseStore(path=str(nested))
        store.save(_expense())
        assert nested.exists()

    def test_persistence_across_instances(self, tmp_path):
        path = str(tmp_path / "expenses.jsonl")
        JSONLExpenseStore(path=path).save(_expense(amount=42.0))
        loaded = JSONLExpenseStore(path=path).all()
        assert loaded[0].amount == 42.0


# ---------------------------------------------------------------------------
# compute_analytics
# ---------------------------------------------------------------------------


class TestComputeAnalytics:
    def test_empty_expenses_returns_zero_count(self):
        stats = compute_analytics([], period="this_month")
        assert stats["count"] == 0
        assert stats["total"] == 0.0
        assert stats["currency_totals"] == {}
        assert stats["by_category"] == {}

    def test_today_filter(self):
        today = date.today()
        yesterday = today - timedelta(days=1)
        expenses = [
            _expense(amount=100.0, expense_date=today),
            _expense(amount=50.0, expense_date=yesterday),
        ]
        stats = compute_analytics(expenses, period="today")
        assert stats["count"] == 1
        assert stats["total"] == 100.0

    def test_this_week_includes_today(self):
        today = date.today()
        expenses = [_expense(amount=200.0, expense_date=today)]
        stats = compute_analytics(expenses, period="this_week")
        assert stats["count"] == 1

    def test_all_time_includes_everything(self):
        expenses = [
            _expense(expense_date=date(2020, 1, 1)),
            _expense(expense_date=date(2023, 6, 15)),
            _expense(expense_date=date.today()),
        ]
        stats = compute_analytics(expenses, period="all_time")
        assert stats["count"] == 3

    def test_currency_totals_grouped(self):
        expenses = [
            _expense(amount=100.0, currency="RSD"),
            _expense(amount=200.0, currency="RSD"),
            _expense(amount=50.0, currency="EUR"),
        ]
        stats = compute_analytics(expenses, period="all_time")
        assert stats["currency_totals"]["RSD"] == pytest.approx(300.0)
        assert stats["currency_totals"]["EUR"] == pytest.approx(50.0)

    def test_category_totals_grouped(self):
        expenses = [
            _expense(amount=100.0, category="food"),
            _expense(amount=50.0, category="food"),
            _expense(amount=200.0, category="transport"),
        ]
        stats = compute_analytics(expenses, period="all_time")
        assert stats["by_category"]["food"] == pytest.approx(150.0)
        assert stats["by_category"]["transport"] == pytest.approx(200.0)

    def test_category_filter(self):
        expenses = [
            _expense(amount=100.0, category="food"),
            _expense(amount=999.0, category="transport"),
        ]
        stats = compute_analytics(expenses, period="all_time", category_filter="food")
        assert stats["count"] == 1
        assert stats["total"] == pytest.approx(100.0)

    def test_category_filter_case_insensitive(self):
        expenses = [_expense(amount=100.0, category="food")]
        stats = compute_analytics(expenses, period="all_time", category_filter="Food")
        assert stats["count"] == 1


# ---------------------------------------------------------------------------
# format_analytics_message
# ---------------------------------------------------------------------------


class TestFormatAnalyticsMessage:
    def test_empty_returns_no_expenses_message(self):
        stats = compute_analytics([], period="this_month")
        msg = format_analytics_message(stats)
        assert "No expenses" in msg

    def test_includes_period_label(self):
        expenses = [_expense(amount=100.0)]
        stats = compute_analytics(expenses, period="this_month")
        msg = format_analytics_message(stats)
        assert "This Month" in msg or "this_month" in msg.lower()

    def test_includes_currency_and_amount(self):
        expenses = [_expense(amount=1234.56, currency="RSD")]
        stats = compute_analytics(expenses, period="all_time")
        msg = format_analytics_message(stats)
        assert "RSD" in msg
        assert "1,234.56" in msg

    def test_includes_category(self):
        expenses = [_expense(amount=500.0, category="food")]
        stats = compute_analytics(expenses, period="all_time")
        msg = format_analytics_message(stats)
        assert "food" in msg

    def test_includes_expense_count(self):
        expenses = [_expense(), _expense(), _expense()]
        stats = compute_analytics(expenses, period="all_time")
        msg = format_analytics_message(stats)
        assert "3" in msg
