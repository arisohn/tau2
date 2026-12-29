"""Post-replay checks using minimal snapshots and retail tool response strings."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from simulator.retail_checks import check


def item(pid, iid, price, color):
    return {"product_id": pid, "item_id": iid, "price": price, "options": {"color": color}}


def payment(method, amount, kind="payment"):
    return {"payment_method_id": method, "amount": amount, "transaction_type": kind}


def action(name, oid="#A", **args):
    return {"name": name, "arguments": {"order_id": oid, **args}}


def task(*actions):
    return {"db_path": "fixture", "evaluation_criteria": {"actions": list(actions)}}


def response(oid="#A", **fields):
    return json.dumps({"order_id": oid, **fields})


class RetailChecks(TestCase):
    def setUp(self):
        self.old = [item("P", "p1", 20, "red"), item("Q", "q1", 10, "black")]
        self.red = item("P", "p2", 17, "red")
        self.blue = item("Q", "q2", 12, "blue")
        self.paid = [payment("card", 30)]
        self.db = {
            "products": {
                "P": {"variants": {"p2": self.red}},
                "Q": {"variants": {"q2": self.blue}},
            },
            "orders": {"#A": {"items": self.old, "payment_history": self.paid}},
        }
        self.snapshot = deepcopy(self.db)
        patcher = patch("simulator.retail_checks.load_db", return_value=self.db)
        self.loader = patcher.start()
        self.addCleanup(patcher.stop)

    def test_variant_price_options_and_id(self):
        change = action("modify_pending_order_items", item_ids=["p1", "q1"],
                        new_item_ids=["p2", "q2"])
        self.assertEqual(check(task(change), [response(items=[self.blue, self.red])]), [])
        for fields in [{"price": 12}, {"options": self.blue["options"]},
                       {"item_id": "p1"}, {"product_id": "Q"}]:
            with self.subTest(fields=fields):
                out = response(items=[{**self.red, **fields}, self.blue])
                self.assertEqual(check(task(change), [out]), ["R_SIM_RETAIL_VARIANT"])
        self.assertEqual(self.db, self.snapshot)

    def test_unchanged_items_use_purchase_price_and_duplicates_count(self):
        self.old.append(deepcopy(self.old[0]))
        change = action("modify_pending_order_items", item_ids=["p1", "p1"],
                        new_item_ids=["p2", "p2"])
        out = response(items=[self.red, self.old[1], self.red])
        self.assertEqual(check(task(change), [out]), [])
        missing = response(items=[self.red, self.old[1]])
        self.assertEqual(check(task(change), [missing]), ["R_SIM_RETAIL_VARIANT"])

    def test_refund_after_payment_switch(self):
        plan = task(action("modify_pending_order_payment"), action("get_order_details", "#B"),
                    action("cancel_pending_order"))
        changed = self.paid + [payment("gift", 30), payment("card", 30, "refund")]
        trace = [response(payment_history=changed), response("#B", payment_history=[])]
        cancelled = changed + [payment("gift", 30, "refund")]
        self.assertEqual(check(plan, trace + [response(payment_history=cancelled)]), [])
        over = cancelled + [payment("card", 30, "refund")] * 2
        self.assertEqual(check(plan, trace + [response(payment_history=over)]),
                         ["R_SIM_RETAIL_OVERREFUND"])
        self.assertEqual(self.db, self.snapshot)

    def test_refund_precision_and_preexisting_imbalance(self):
        plan = task(action("cancel_pending_order"))
        self.paid[:] = [payment("card", 0.3)]
        rounded = payment("card", 0.1 + 0.2, "refund")
        self.assertEqual(check(plan, [response(payment_history=self.paid + [rounded])]), [])
        self.paid.append(payment("card", 0.31, "refund"))
        self.assertEqual(check(plan, [response(payment_history=self.paid + [rounded])]), [])

    def test_unrelated_rows_and_errors(self):
        plan = task(action("get_order_details"), action("exchange_delivered_order_items"),
                    action("cancel_pending_order"))
        self.assertEqual(check(plan, [response(), response(), "Error: failed"]), [])
        self.assertEqual(check(task(action("book_reservation")), ["{}"]), [])
        self.loader.assert_not_called()
