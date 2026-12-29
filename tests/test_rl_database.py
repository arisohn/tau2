"""Regression fixtures independent of downloaded snapshots."""
import json
from unittest import TestCase
from unittest.mock import patch

from checks.rl_database import check


def row(domain, known, actions, assertions=None, init=None):
    name = {"airline": "airline_db.json", "retail": "retail_new_db_1.json", "telecom": "telecom_db.toml"}
    return {
        "db_path": f"tau2_rl_database/tau2_{name[domain]}",
        "user_scenario": {"instructions": {"domain": domain, "known_info": known}},
        "initial_state": {"initialization_actions": init or []},
        "evaluation_criteria": json.dumps({"actions": actions, "env_assertions": assertions}),
    }


def act(name, **args):
    return {"name": name, "arguments": args}


def func(fn, **args):
    return {"func_name": fn, "arguments": args}


def user():
    return {"name": {"first_name": "Ada", "last_name": "Lee"}, "email": "a@example.com",
            "address": {"zip": "00100"}, "payment_methods": {"visa": {}}}


class DatabaseTests(TestCase):
    def test_path(self):
        task = row("retail", "", [])
        task["db_path"] = "../tau2_airline_db.json"
        self.assertEqual(check(task), ["E_DB_PATH"])
        task["db_path"] = "tau2_rl_database/tau2_airline_db.json"
        self.assertEqual(check(task), ["E_DB_PATH"])
        with patch("checks.rl_database.load_db", side_effect=OSError):
            self.assertEqual(check(row("retail", "", [])), ["E_DB_SNAPSHOT"])

    @patch("checks.rl_database.load_db")
    def test_airline(self, load):
        load.return_value = {"users": {"ada_01": user()}, "reservations": {}, "flights": {}}
        known = "Your user id is ada_01."
        read = act("get_reservation_details", reservation_id="HATHAT")
        book = act("book_reservation", user_id="ada_01")
        self.assertEqual(check(row("airline", known, [read])), ["E_DB_RESERVATION"])
        self.assertEqual(check(row("airline", known, [book, read])), ["W_DB_DYNAMIC_RESERVATION"])
        second = act("get_reservation_details", reservation_id="HATHAU")
        self.assertIn("E_DB_RESERVATION", check(row("airline", known, [book, second])))
        self.assertEqual(check(row("airline", known, [book, book, second])), ["W_DB_DYNAMIC_RESERVATION"])
        unknown = act("get_flight_status", flight_number="X", date="2024-01-01")
        self.assertEqual(check(row("airline", known, [unknown])), ["E_DB_FLIGHT"])

    @patch("checks.rl_database.load_db")
    def test_retail(self, load):
        item = {"item_id": "A", "product_id": "P"}
        load.return_value = {
            "users": {"u": user(), "v": user()},
            "orders": {"o": {"user_id": "u", "items": [item], "payment_history": []}},
            "products": {"P": {"variants": {"A": {}, "B": {}}}},
        }
        known = json.dumps({"order_ids": ["o"], "zip": "00100"})
        auth = act("find_user_id_by_email", email="A@example.com")
        self.assertEqual(check(row("retail", known, [auth])), ["R_DB_AMBIGUOUS_AUTH"])
        change = act("modify_user_address", user_id="v")
        self.assertEqual(check(row("retail", known, [change])), ["E_DB_CROSS_USER_WRITE"])
        swap = act("exchange_delivered_order_items", order_id="o", item_ids=["A"],
                   new_item_ids=["B"], payment_method_id="visa")
        self.assertEqual(check(row("retail", known, [swap])), [])
        swap["arguments"].update(item_ids=["A", "A"], new_item_ids=["B", "B"], payment_method_id="x")
        self.assertEqual(check(row("retail", known, [swap])), ["E_DB_ITEM", "E_DB_PAYMENT"])

    @patch("checks.rl_database.load_db")
    def test_telecom_does_not_mutate_snapshot(self, load):
        load.return_value = {
            "customers": [{"customer_id": "c", "line_ids": ["l"], "full_name": "Ada"}],
            "lines": [{"line_id": "l", "phone_number": "123"}], "bills": [],
        }
        info = func("set_user_info", name="Ada", phone_number="123")
        assertion = func("assert_no_overdue_bill", overdue_bill_id="b")
        create = func("suspend_line_for_overdue_bill", customer_id="c", line_id="l", new_bill_id="b")
        self.assertEqual(check(row("telecom", "", [], [assertion], [info, create])), [])
        self.assertEqual(check(row("telecom", "", [], [assertion], [info])), ["R_DB_BILL_ASSERTION"])
        pay = act("send_payment_request", customer_id="c", bill_id="b")
        self.assertEqual(check(row("telecom", "", [pay], [], [info])), ["E_DB_BILL"])
        invalid = act("enable_roaming", customer_id="c", line_id="unknown")
        self.assertEqual(check(row("telecom", "", [invalid], [], [info])), ["E_DB_LINE"])
