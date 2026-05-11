"""
Custom Rasa actions for the Personal Finance Agent.

ActionSaveExpense   – saves a confirmed expense to the store.
ActionGetSpendingAnalytics – queries the store and returns a formatted summary.
"""

import uuid
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Text

from rasa_sdk import Action, Tracker
from rasa_sdk.events import SlotSet
from rasa_sdk.executor import CollectingDispatcher

from .expense_store import (
    Expense,
    JSONLExpenseStore,
    compute_analytics,
    format_analytics_message,
    parse_date,
)


class ActionSaveExpense(Action):
    def name(self) -> Text:
        return "action_save_expense"

    async def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        amount = tracker.get_slot("expense_amount")
        currency = (tracker.get_slot("expense_currency") or "rsd").upper()
        category = (tracker.get_slot("expense_category") or "other").lower()
        raw_date = tracker.get_slot("expense_date") or "today"
        description = tracker.get_slot("expense_description") or ""

        try:
            parsed = parse_date(str(raw_date))
        except ValueError:
            return [
                SlotSet("has_save_error", True),
                SlotSet("save_error_reason", f"Unrecognised date: '{raw_date}'"),
            ]

        store = JSONLExpenseStore()
        expense = Expense(
            id=str(uuid.uuid4()),
            amount=float(amount),
            currency=currency,
            category=category,
            date=parsed.isoformat(),
            description=description,
            created_at=datetime.utcnow().isoformat(),
        )

        try:
            store.save(expense)
        except Exception as exc:
            return [
                SlotSet("has_save_error", True),
                SlotSet("save_error_reason", str(exc)),
            ]

        summary = (
            f"{expense.amount:,.2f} {expense.currency} on {expense.category}"
            f" ({expense.date})"
        )
        return [
            SlotSet("has_save_error", False),
            SlotSet("saved_expense_summary", summary),
        ]


class ActionGetSpendingAnalytics(Action):
    def name(self) -> Text:
        return "action_get_spending_analytics"

    async def run(
        self,
        dispatcher: CollectingDispatcher,
        tracker: Tracker,
        domain: Dict[Text, Any],
    ) -> List[Dict[Text, Any]]:
        period = tracker.get_slot("analytics_period") or "this_month"
        category_filter = tracker.get_slot("analytics_category_filter")

        date_from: Optional[date] = None
        date_to: Optional[date] = None
        if period == "custom":
            raw_from = tracker.get_slot("analytics_date_from")
            raw_to = tracker.get_slot("analytics_date_to")
            try:
                if raw_from:
                    date_from = parse_date(str(raw_from))
                if raw_to:
                    date_to = parse_date(str(raw_to))
                else:
                    date_to = date.today()
            except ValueError as exc:
                return [
                    SlotSet("analytics_error", True),
                    SlotSet("analytics_result", f"Invalid date: {exc}"),
                ]

        store = JSONLExpenseStore()
        try:
            expenses = store.all()
        except Exception as exc:
            return [
                SlotSet("analytics_error", True),
                SlotSet("analytics_result", f"Could not load expenses: {exc}"),
            ]

        stats = compute_analytics(expenses, period, category_filter, date_from, date_to)
        result = format_analytics_message(stats)

        return [
            SlotSet("analytics_error", False),
            SlotSet("analytics_result", result),
        ]
