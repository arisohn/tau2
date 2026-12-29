"""Synthetic regression tests for the RL state checker."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from checks.rl_feasibility import check


def action(name, **args):
    return {"name": name, "arguments": args}


def evaluate(db, actions, assertions=None, steps=None):
    task = {
        "db_path": "fixture",
        "evaluation_criteria": json.dumps({"actions": actions, "env_assertions": assertions}),
        "initial_state": {"initialization_actions": steps},
    }
    before = deepcopy(db)
    with patch("checks.rl_feasibility.load_db", return_value=db):
        flags = check(task)
    if db != before:
        raise AssertionError("checker modified its read-only snapshot")
    return flags


class RetailStateTest(unittest.TestCase):
    def setUp(self):
        order = {
            "user_id": "a", "status": "pending",
            "items": [{"item_id": "m", "product_id": "p", "options": {"size": "M"}, "price": 5}],
            "payment_history": [{"transaction_type": "payment", "amount": 5, "payment_method_id": "g"}],
        }
        self.db = {
            "users": {"a": {"payment_methods": {"g": {"source": "gift_card", "balance": 1}}}},
            "orders": {"ord": order, "other": deepcopy(order)},
            "products": {"p": {"variants": {"s": {"options": {"size": "S"}, "available": True, "price": 7}}}},
        }
        self.modify = action("modify_pending_order_items", order_id="ord", item_ids=["m"],
                             new_item_ids=["s"], payment_method_id="g")

    def test_gift_refund_and_final_state(self):
        self.assertEqual(evaluate(self.db, [self.modify]), ["R_GIFT_BALANCE"])
        cancel = action("cancel_pending_order", order_id="other")
        address = action("modify_pending_order_address", order_id="ord")
        self.assertEqual(evaluate(self.db, [cancel, address, self.modify]), [])
        self.assertEqual(evaluate(self.db, [cancel, self.modify, address]), ["E_ORDER_STATUS"])

    def test_variant_and_count(self):
        self.db["products"]["p"]["variants"]["s"]["available"] = False
        self.assertEqual(evaluate(self.db, [self.modify]), ["E_VARIANT_UNAVAILABLE"])
        self.modify["arguments"]["item_ids"] = ["m", "m"]
        self.assertEqual(evaluate(self.db, [self.modify]), ["E_ORDER_ITEM_COUNT"])


class AirlineStateTest(unittest.TestCase):
    def setUp(self):
        self.db = {
            "reservations": {},
            "users": {"u": {"membership": "regular", "payment_methods": {"c": {"source": "credit_card"}}}},
            "flights": {"a": {
                "origin": "AAA", "destination": "BBB",
                "scheduled_departure_time_est": "20:00:00", "scheduled_arrival_time_est": "01:00:00+1",
                "dates": {"2024-05-20": {"status": "available", "available_seats": {"economy": 1},
                                         "prices": {"economy": 50}}},
            }},
        }
        self.book = action(
            "book_reservation", user_id="u", origin="AAA", destination="BBB", flight_type="one_way",
            flights=[{"flight_number": "a", "date": "2024-05-20"}], cabin="economy", passengers=[{}],
            total_baggages=1, nonfree_baggages=0, insurance="yes",
            payment_methods=[{"payment_id": "c", "amount": 80}],
        )

    def test_new_reservation_and_cancellation(self):
        cancel = action("cancel_reservation", reservation_id="HATHAT")
        bags = action("update_reservation_baggages", reservation_id="HATHAT",
                      total_baggages=0, nonfree_baggages=0)
        self.assertEqual(evaluate(self.db, [self.book, cancel]), [])
        self.assertEqual(evaluate(self.db, [self.book, bags]), ["R_BAG_RULE"])
        self.assertEqual(evaluate(self.db, [self.book, cancel, bags]), ["E_AFTER_CANCEL"])

    def test_fare_and_capacity(self):
        self.book["arguments"]["payment_methods"][0]["amount"] = 75
        self.assertEqual(evaluate(self.db, [self.book]), ["E_BOOKING_PRICE"])
        self.db["flights"]["a"]["dates"]["2024-05-20"]["available_seats"]["economy"] = 0
        self.assertEqual(evaluate(self.db, [self.book]), ["E_FLIGHT_UNAVAILABLE"])

    def test_overnight_connection(self):
        args = self.book["arguments"]
        args["destination"] = "CCC"
        args["payment_methods"][0]["amount"] = 130
        args["flights"].append({"flight_number": "b", "date": "2024-05-21"})
        leg = self.db["flights"]["b"] = deepcopy(self.db["flights"]["a"])
        leg.update(origin="BBB", destination="CCC", scheduled_departure_time_est="00:45:00")
        leg["dates"]["2024-05-21"] = leg["dates"].pop("2024-05-20")
        self.assertEqual(evaluate(self.db, [self.book]), ["R_FLIGHT_TIME"])
        leg["scheduled_departure_time_est"] = "03:00:00"
        self.assertEqual(evaluate(self.db, [self.book]), [])
        leg["origin"] = "DDD"
        self.assertEqual(evaluate(self.db, [self.book]), ["R_FLIGHT_ROUTE"])


class TelecomStateTest(unittest.TestCase):
    def test_fault_repairs_on_positive_assertion_only(self):
        init = [{"func_name": "turn_airplane_mode_on", "arguments": {}}]
        expected = [{"func_name": "assert_mobile_data_status", "arguments": {"expected_status": True}}]
        self.assertEqual(evaluate({"bills": []}, [], expected, init), ["R_REPAIR_MISSING"])
        self.assertEqual(evaluate({"bills": []}, [action("toggle_airplane_mode")], expected, init), [])
        expected[0]["arguments"]["expected_status"] = False
        self.assertEqual(evaluate({"bills": []}, [], expected, init), [])

    def test_unreadable(self):
        self.assertEqual(check({}), ["R_STATE_UNCHECKABLE"])
