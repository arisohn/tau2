import json
import unittest

from checks.sft_policy import check


def tool(name, payload):
    return {"role": "tool", "name": name,
            "content": payload if isinstance(payload, str) else json.dumps(payload)}


def example(domain, calls, *history, text=""):
    return {"messages": [{"role": "system", "content": f"# {domain} Agent Policy"}, *history],
            "answer": {"role": "assistant", "content": text,
                       "tool_calls": [{"name": name, "arguments": args} for name, args in calls]}}


class PolicyTests(unittest.TestCase):
    def test_parallel_mixed(self):
        calls = [("calculate", {}), ("calculate", {})]
        self.assertEqual(check(example("Airline", calls, text="OK")), ["E_POLICY_MIXED", "E_POLICY_MULTI"])
        self.assertEqual(check(example("Retail", calls)), ["R_POLICY_PARALLEL"])
        self.assertEqual(check(example("Telecom", calls)), ["E_POLICY_MULTI"])

    def test_missing_schema(self):
        self.assertEqual(check({"messages": 42}), ["R_POLICY_UNKNOWN"])
        self.assertEqual(check({}), ["R_POLICY_UNKNOWN"])

    def test_authentication(self):
        calls = [("get_user_details", {"user_id": "alice_1"})]
        self.assertEqual(check(example("Retail", calls)), ["R_POLICY_AUTH"])
        self.assertEqual(check(example("Retail", calls, tool("find_user_id_by_email", "Error"))),
                         ["R_POLICY_AUTH"])
        auth = tool("find_user_id_by_email", "alice_1")
        self.assertEqual(check(example("Retail", calls, auth)), [])
        self.assertEqual(check(example("Retail", calls, tool("find_user_id_by_name_zip", "bob_2"))),
                         ["E_POLICY_OWNER"])

    def test_retail_return(self):
        auth = tool("find_user_id_by_email", "alice_1")
        order = tool("get_order_details", {
            "order_id": "A", "user_id": "alice_1", "status": "delivered",
            "items": [{"item_id": "1"}],
            "payment_history": [{"transaction_type": "payment", "payment_method_id": "card_1"}],
        })
        args = {"item_ids": ["1"], "payment_method_id": "gift_card_2", "order_id": "A"}
        calls = [("return_delivered_order_items", args)]
        row = example("Retail", calls, auth, order, {"role": "user", "content": "Yes."})
        self.assertEqual(check(row), [])
        args.update(item_ids=["1", "1"], payment_method_id="card_2")
        self.assertEqual(check(row), ["E_POLICY_ITEM", "E_POLICY_REFUND"])
        cancel = [("cancel_pending_order", {"order_id": "A"})]
        self.assertEqual(check(example("Retail", cancel, auth, order)),
                         ["E_POLICY_ORDER_STATUS", "W_POLICY_CONFIRM"])

    def test_airline_cabin_change(self):
        flight = {"flight_number": "AB", "date": "2024-05-20"}
        before = tool("get_reservation_details", {
            "user_id": "alice_1", "reservation_id": "R", "flights": [flight], "cabin": "basic_economy"
        })
        args = {"reservation_id": "R", "flights": [flight.copy()], "cabin": "business"}
        row = example("Airline", [("update_reservation_flights", args)], before,
                      {"role": "user", "content": "alice_1, yes"})
        self.assertEqual(check(row), [])
        args["flights"][0]["date"] = "2024-05-21"
        args["payment_id"] = "certificate_1"
        self.assertEqual(check(row), ["E_POLICY_BASIC", "E_POLICY_CERTIFICATE"])

    def test_telecom_openai_format_and_bill(self):
        lookup = tool(None, {"customer_id": "C1", "full_name": "Customer"})
        bills = tool(None, [{"bill_id": "B1", "status": "Overdue"}, {"bill_id": "B2", "status": "Paid"}])
        row = example("Telecom", [], lookup, bills, {"role": "user", "content": "Please proceed."})
        func = {"name": "send_payment_request", "arguments": '{"bill_id":"B1"}'}
        row["answer"]["tool_calls"] = [{"function": func}]
        self.assertEqual(check(row), [])
        func.update(arguments='{"bill_id":"B2"}')
        self.assertEqual(check(row), ["E_POLICY_BILL"])
        func.update(name="refuel_data", arguments='{"gb_amount": 3}')
        self.assertEqual(check(row), ["E_POLICY_REFUEL"])

    def test_transfer_requires_tool_and_notice(self):
        notice = "YOU ARE BEING TRANSFERRED TO A HUMAN AGENT. PLEASE HOLD ON."
        self.assertEqual(check(example("Airline", [], text=notice)), ["R_POLICY_TRANSFER"])
        transfer = tool("transfer_to_human_agents", "success")
        self.assertEqual(check(example("Airline", [], transfer, text=notice)), [])
        self.assertEqual(check(example("Airline", [], transfer, text="I'm done.")), ["R_POLICY_TRANSFER"])


if __name__ == "__main__":
    unittest.main()
