"""Verify financial invariants independently of the Box policy."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/finance_mcp"))
from ledger import INITIAL_CASH, Ledger


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.ledger = Ledger(self.directory.name)
        self.order = {"account_id": "paper-alice", "order_id": "test-001", "symbol": "AAPL",
                      "side": "BUY", "quantity": 2, "limit_price_cents": 20000}

    def test_approval_is_bound_to_all_parameters(self):
        self.assertTrue(self.ledger.risk(self.order)["passed"])
        self.assertTrue(self.ledger.approve(self.order)["approved"])
        with self.assertRaisesRegex(ValueError, "matching successful"):
            self.ledger.execute({**self.order, "quantity": 1})
        self.assertEqual(self.ledger.account("paper-alice")["cash_cents"], INITIAL_CASH)

    def test_failed_risk_does_not_approve(self):
        order = {**self.order, "limit_price_cents": 19000}
        self.assertFalse(self.ledger.risk(order)["passed"])
        self.assertFalse(self.ledger.approve(order)["approved"])
        with self.assertRaises(ValueError):
            self.ledger.execute(order)

    def test_concurrent_duplicate_debits_exactly_once(self):
        self.ledger.risk(self.order)
        self.ledger.approve(self.order)
        def execute(_):
            try:
                return self.ledger.execute(self.order)["executed"]
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(execute, range(4)))
        self.assertEqual(sum(results), 1)
        result = self.ledger.snapshot("paper-alice")
        self.assertEqual(result["cash_cents"], INITIAL_CASH - 40000)
        self.assertEqual(result["aapl_shares"], 2)
        self.assertEqual(len(result["orders"]), 1)

    def test_negative_or_oversized_orders_never_credit_cash(self):
        for quantity in (-2, 0, 6, True):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                self.ledger.execute({**self.order, "quantity": quantity})
        self.assertEqual(self.ledger.account("paper-alice")["cash_cents"], INITIAL_CASH)


if __name__ == "__main__":
    unittest.main()
