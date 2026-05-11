"""
Personal Finance MCP Server

Exposes tools over HTTP (streamable-http transport) for Rasa CALM flows:
  - append_expense      : save a new expense to SQLite
  - get_expenses        : query spending analytics for a time period
  - list_expenses       : list the N most recent expense entries
  - list_categories     : list distinct categories with counts and totals
  - delete_last_expense : remove the most recently logged expense

Run with:
    mcp_server/.venv/bin/python mcp_server/finance_mcp.py

Rasa endpoint: http://localhost:9004/mcp
"""

import os
import uuid
import sqlite3
import urllib.request
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from fastmcp import FastMCP
from pydantic import BaseModel

DB_PATH = os.getenv("FINANCE_DB_PATH", "data/expenses.db")

# Fallback exchange rate (RSD per 1 EUR) used when the live fetch fails.
# Override via FINANCE_EUR_TO_RSD env var if you want a fixed rate.
_EUR_TO_RSD_FALLBACK = float(os.getenv("FINANCE_EUR_TO_RSD", "117"))

# In-memory rate cache: (rate, fetched_at)
_rate_cache: tuple[float, datetime] | None = None
_RATE_CACHE_TTL = timedelta(hours=1)


def _live_eur_to_rsd() -> float:
    """Fetch EUR→RSD rate from open.er-api.com, cached for 1 hour."""
    global _rate_cache
    now = datetime.utcnow()
    if _rate_cache and (now - _rate_cache[1]) < _RATE_CACHE_TTL:
        return _rate_cache[0]
    try:
        url = "https://open.er-api.com/v6/latest/EUR"
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read())
        rate = float(data["rates"]["RSD"])
        _rate_cache = (rate, now)
        return rate
    except Exception:
        return _rate_cache[0] if _rate_cache else _EUR_TO_RSD_FALLBACK

_TODAY_ALIASES = {"today", "danas"}
_YESTERDAY_ALIASES = {"yesterday", "juče", "juce", "juche", "jučer"}
_DAY_BEFORE_ALIASES = {"day before yesterday", "prekjuče", "prekjuce", "prekjucher"}


def _parse_date(value: str) -> date:
    """Convert human-friendly date strings to a date object."""
    cleaned = value.strip().lower()
    today = date.today()
    if cleaned in _TODAY_ALIASES:
        return today
    if cleaned in _YESTERDAY_ALIASES:
        return today - timedelta(days=1)
    if cleaned in _DAY_BEFORE_ALIASES:
        return today - timedelta(days=2)
    return date.fromisoformat(cleaned)

mcp = FastMCP("Personal Finance DB")


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _init_db() -> None:
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = _get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS expenses (
            id          TEXT PRIMARY KEY,
            amount      REAL NOT NULL,
            currency    TEXT NOT NULL,
            category    TEXT NOT NULL,
            date        TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at  TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Tool return types
# ---------------------------------------------------------------------------


class ConvertResult(BaseModel):
    result: str
    has_error: bool
    error_message: str = ""


class SaveResult(BaseModel):
    summary: str
    has_error: bool
    error_message: str = ""


class AnalyticsResult(BaseModel):
    result: str
    has_error: bool
    error_message: str = ""


# ---------------------------------------------------------------------------
# Analytics helpers
# ---------------------------------------------------------------------------


def _date_range(period: str, date_from: Optional[str], date_to: Optional[str]):
    today = date.today()
    if period == "today":
        return today, today
    if period == "this_week":
        start = today - timedelta(days=today.weekday())
        return start, today
    if period == "last_week":
        end = today - timedelta(days=today.weekday() + 1)
        start = end - timedelta(days=6)
        return start, end
    if period == "this_month":
        return today.replace(day=1), today
    if period == "last_month":
        first_of_this = today.replace(day=1)
        last_of_prev = first_of_this - timedelta(days=1)
        return last_of_prev.replace(day=1), last_of_prev
    if period == "all_time":
        return date(2000, 1, 1), today
    if period == "custom":
        d_from = date.fromisoformat(date_from) if date_from else date(2000, 1, 1)
        d_to = date.fromisoformat(date_to) if date_to else today
        return d_from, d_to
    return date(2000, 1, 1), today


def _fetch_rates(base: str) -> dict:
    """Fetch all exchange rates for a base currency from open.er-api.com."""
    url = f"https://open.er-api.com/v6/latest/{base.upper()}"
    with urllib.request.urlopen(url, timeout=5) as resp:
        data = json.loads(resp.read())
    if data.get("result") != "success":
        raise ValueError(f"Rate fetch failed: {data}")
    return data["rates"]


def _format_result(rows, period: str, date_from: Optional[str], date_to: Optional[str], category: Optional[str]) -> str:
    if not rows:
        if period == "custom":
            label = f"{date_from or '...'} – {date_to or 'today'}"
        else:
            label = period.replace("_", " ")
        cat = f" in {category}" if category else ""
        return f"No expenses recorded for {label}{cat}."

    # Build period label
    if period == "custom":
        label = f"{date_from or '...'} – {date_to or 'today'}"
    else:
        label = period.replace("_", " ").title()

    cat_note = f" (category: {category})" if category else ""

    currency_totals: dict = {}
    by_category: dict = {}
    for row in rows:
        cur = row["currency"]
        cat = row["category"]
        amt = row["amount"]
        currency_totals[cur] = currency_totals.get(cur, 0.0) + amt
        by_category[cat] = by_category.get(cat, 0.0) + amt

    currency_lines = "\n".join(
        f"  • {cur}: {amt:,.2f}"
        for cur, amt in sorted(currency_totals.items())
    )
    category_lines = "\n".join(
        f"  • {cat}: {amt:,.2f}"
        for cat, amt in sorted(by_category.items(), key=lambda x: x[1], reverse=True)
    )

    result = (
        f"Period: {label}{cat_note}\n"
        f"Expenses: {len(rows)}\n"
        f"\nBy currency:\n{currency_lines}\n"
        f"\nBy category:\n{category_lines}"
    )

    # Show combined RSD equivalent when both RSD and EUR are present.
    if "RSD" in currency_totals and "EUR" in currency_totals:
        rate = _live_eur_to_rsd()
        rsd_equiv = currency_totals.get("RSD", 0) + currency_totals.get("EUR", 0) * rate
        result += f"\n\nCombined (≈ RSD): {rsd_equiv:,.0f}  (1 EUR ≈ {rate:.2f} RSD, live)"

    return result


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


@mcp.tool()
def convert_amount(
    amount: float,
    from_currency: str,
    to_currency: str,
) -> ConvertResult:
    """Convert an amount between any two currencies using live exchange rates."""
    try:
        from_cur = from_currency.upper()
        to_cur = to_currency.upper()
        rates = _fetch_rates(from_cur)
        if to_cur not in rates:
            return ConvertResult(
                result="", has_error=True,
                error_message=f"Currency '{to_cur}' not supported."
            )
        rate = rates[to_cur]
        converted = amount * rate
        result = f"{amount:,.2f} {from_cur} = {converted:,.2f} {to_cur}  (1 {from_cur} = {rate:.4f} {to_cur})"
        return ConvertResult(result=result, has_error=False)
    except Exception as exc:
        return ConvertResult(result="", has_error=True, error_message=str(exc))


@mcp.tool()
def append_expense(
    amount: float,
    currency: str,
    category: str,
    date: str,
    description: Optional[str] = None,
) -> SaveResult:
    """Save a new expense entry to the personal finance database."""
    try:
        iso_date = _parse_date(date).isoformat()
        conn = _get_conn()
        conn.execute(
            "INSERT INTO expenses VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                str(uuid.uuid4()),
                float(amount),
                currency.upper(),
                category.lower(),
                iso_date,
                description or "",
                datetime.utcnow().isoformat(),
            ),
        )
        conn.commit()
        conn.close()
        summary = f"{float(amount):,.2f} {currency.upper()} on {category} ({iso_date})"
        return SaveResult(summary=summary, has_error=False)
    except Exception as exc:
        return SaveResult(summary="", has_error=True, error_message=str(exc))


@mcp.tool()
def list_expenses(limit: int = 10) -> AnalyticsResult:
    """Return the N most recent expense entries as a readable list."""
    try:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT id, amount, currency, category, date, description "
            "FROM expenses ORDER BY date DESC, created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        conn.close()
        if not rows:
            return AnalyticsResult(result="You haven't logged any expenses yet.", has_error=False)
        lines = []
        for i, row in enumerate(rows, 1):
            desc = f" — {row['description']}" if row["description"] else ""
            lines.append(
                f"{i}. {row['date']}  {row['amount']:,.2f} {row['currency']}  [{row['category']}]{desc}"
            )
        header = f"Last {len(rows)} expense{'s' if len(rows) != 1 else ''}:\n"
        return AnalyticsResult(result=header + "\n".join(lines), has_error=False)
    except Exception as exc:
        return AnalyticsResult(result="", has_error=True, error_message=str(exc))


@mcp.tool()
def delete_last_expense() -> AnalyticsResult:
    """Delete the most recently logged expense. Returns what was deleted."""
    try:
        conn = _get_conn()
        row = conn.execute(
            "SELECT id, amount, currency, category, date "
            "FROM expenses ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if not row:
            return AnalyticsResult(result="No expenses found to delete.", has_error=False)
        conn.execute("DELETE FROM expenses WHERE id = ?", (row["id"],))
        conn.commit()
        conn.close()
        summary = f"{row['amount']:,.2f} {row['currency']} on {row['category']} ({row['date']})"
        return AnalyticsResult(result=f"Deleted: {summary}", has_error=False)
    except Exception as exc:
        return AnalyticsResult(result="", has_error=True, error_message=str(exc))


@mcp.tool()
def list_categories() -> AnalyticsResult:
    """Return the distinct expense categories stored in the database."""
    try:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT category, COUNT(*) as cnt, SUM(amount) as total "
            "FROM expenses GROUP BY category ORDER BY cnt DESC"
        ).fetchall()
        conn.close()
        if not rows:
            return AnalyticsResult(result="You haven't logged any expenses yet.", has_error=False)
        lines = "\n".join(
            f"  • {row['category']} ({row['cnt']} expense{'s' if row['cnt'] != 1 else ''}, {row['total']:,.2f} total)"
            for row in rows
        )
        return AnalyticsResult(result=f"Your expense categories:\n{lines}", has_error=False)
    except Exception as exc:
        return AnalyticsResult(result="", has_error=True, error_message=str(exc))


@mcp.tool()
def get_expenses(
    period: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    category: Optional[str] = None,
) -> AnalyticsResult:
    """Return a spending summary for the requested time period."""
    try:
        start, end = _date_range(period, date_from, date_to)
        conn = _get_conn()
        query = "SELECT * FROM expenses WHERE date >= ? AND date <= ?"
        params = [start.isoformat(), end.isoformat()]
        if category:
            query += " AND category = ?"
            params.append(category.lower())
        rows = conn.execute(query, params).fetchall()
        conn.close()
        result = _format_result(rows, period, date_from, date_to, category)
        return AnalyticsResult(result=result, has_error=False)
    except Exception as exc:
        return AnalyticsResult(result="", has_error=True, error_message=str(exc))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

_init_db()

if __name__ == "__main__":
    port = int(os.getenv("FINANCE_MCP_PORT", "9004"))
    print(f"Starting Personal Finance MCP server on http://localhost:{port}/mcp")
    mcp.run(transport="streamable-http", host="0.0.0.0", port=port)
