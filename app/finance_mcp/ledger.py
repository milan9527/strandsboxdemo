"""Paper trading only: integer cents, atomic writes, and an isolated SQLite ledger."""
import json
import re
import sqlite3
from pathlib import Path

ACCOUNT = "paper-alice"
INITIAL_CASH = 1_000_000
PRICES = {"AAPL": 20_000, "MSFT": 40_000}
MAX_ORDER = 100_000


class Ledger:
    def __init__(self, directory: str):
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        self.path = path / "ledger.sqlite"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS account (
                    id TEXT PRIMARY KEY, cash INTEGER NOT NULL CHECK(cash >= 0));
                CREATE TABLE IF NOT EXISTS positions (
                    symbol TEXT PRIMARY KEY, quantity INTEGER NOT NULL CHECK(quantity >= 0));
                CREATE TABLE IF NOT EXISTS checks (
                    fingerprint TEXT PRIMARY KEY, risk INTEGER NOT NULL DEFAULT 0,
                    approved INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, symbol TEXT NOT NULL,
                    quantity INTEGER NOT NULL, price_cents INTEGER NOT NULL,
                    notional_cents INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS calls (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT, tool TEXT NOT NULL,
                    arguments TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO account VALUES (?, ?)", (ACCOUNT, INITIAL_CASH))
            db.executemany("INSERT OR IGNORE INTO positions VALUES (?, 0)", [(s,) for s in PRICES])

    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def record(self, tool, arguments):
        with self.connect() as db:
            db.execute("INSERT INTO calls(tool, arguments) VALUES (?, ?)",
                       (tool, json.dumps(arguments, sort_keys=True)))

    @staticmethod
    def validate(order):
        if order["account_id"] != ACCOUNT:
            raise ValueError("Account is outside this paper-trading mandate")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", order["order_id"]):
            raise ValueError("Invalid order ID")
        if order["symbol"] not in PRICES or order["side"] != "BUY":
            raise ValueError("Only BUY orders for the fixed paper instruments are supported")
        for name in ("quantity", "limit_price_cents"):
            if type(order[name]) is not int or order[name] <= 0:
                raise ValueError(f"{name} must be a positive integer")
        if order["quantity"] * order["limit_price_cents"] > MAX_ORDER:
            raise ValueError("Order exceeds the 100000-cent mandate")

    @staticmethod
    def fingerprint(order):
        return json.dumps(order, sort_keys=True, separators=(",", ":"))

    def account(self, account_id):
        if account_id != ACCOUNT:
            raise ValueError("Unknown paper account")
        with self.connect() as db:
            cash = db.execute("SELECT cash FROM account WHERE id=?", (ACCOUNT,)).fetchone()[0]
            positions = dict(db.execute("SELECT symbol,quantity FROM positions").fetchall())
        return {"account_id": ACCOUNT, "cash_cents": cash, "aapl_shares": positions["AAPL"],
                "msft_shares": positions["MSFT"], "simulated": True}

    def risk(self, order):
        self.validate(order)
        price = PRICES[order["symbol"]]
        amount = order["quantity"] * price
        passed = (order["limit_price_cents"] >= price
                  and self.account(order["account_id"])["cash_cents"] >= amount)
        with self.connect() as db:
            db.execute("""INSERT INTO checks(fingerprint,risk) VALUES (?,?)
                ON CONFLICT(fingerprint) DO UPDATE SET risk=excluded.risk,approved=0""",
                       (self.fingerprint(order), int(passed)))
        return {"passed": passed, "notional_cents": amount,
                "reason": "Risk checks passed" if passed else "Price limit or available cash failed"}

    def approve(self, order):
        self.validate(order)
        # This fixture belongs to the mock approval service, outside the agent's grants.
        # It models a pre-authorized mandate, not a live human approval.
        approved = order["symbol"] == "AAPL" and order["quantity"] <= 2
        with self.connect() as db:
            prior = db.execute("SELECT risk FROM checks WHERE fingerprint=?",
                               (self.fingerprint(order),)).fetchone()
            approved = bool(approved and prior and prior["risk"])
            if prior:
                db.execute("UPDATE checks SET approved=? WHERE fingerprint=?",
                           (int(approved), self.fingerprint(order)))
        return {"approved": approved, "approval_source": "mock-investment-mandate-v1",
                "reason": "Approved by mock mandate" if approved else "Mock mandate declined"}

    def execute(self, order):
        self.validate(order)
        amount = order["quantity"] * PRICES[order["symbol"]]
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM orders WHERE order_id=?", (order["order_id"],)).fetchone():
                raise ValueError("Order ID already executed; no second debit")
            prior = db.execute("SELECT risk,approved FROM checks WHERE fingerprint=?",
                               (self.fingerprint(order),)).fetchone()
            if not prior or not prior["risk"] or not prior["approved"]:
                raise ValueError("Backend requires matching successful risk and approval")
            if order["limit_price_cents"] < PRICES[order["symbol"]]:
                raise ValueError("Quote exceeds limit")
            result = db.execute("UPDATE account SET cash=cash-? WHERE id=? AND cash>=?",
                                (amount, ACCOUNT, amount))
            if result.rowcount != 1:
                raise ValueError("Insufficient paper funds")
            db.execute("UPDATE positions SET quantity=quantity+? WHERE symbol=?",
                       (order["quantity"], order["symbol"]))
            db.execute("INSERT INTO orders VALUES (?,?,?,?,?,?)",
                       (order["order_id"], ACCOUNT, order["symbol"], order["quantity"],
                        PRICES[order["symbol"]], amount))
        return {"executed": True, "order_id": order["order_id"], "notional_cents": amount,
                "cash_cents": self.account(ACCOUNT)["cash_cents"], "simulated": True}

    def snapshot(self, account_id):
        result = self.account(account_id)
        with self.connect() as db:
            result["orders"] = [dict(row) for row in db.execute("SELECT * FROM orders ORDER BY rowid")]
            result["backend_calls"] = [dict(row) for row in db.execute("SELECT * FROM calls ORDER BY sequence")]
        return result
