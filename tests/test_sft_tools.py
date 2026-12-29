import unittest

from checks.sft_tools import check


def result(*calls, dialog="airline_dialog_1"):
    return check({"metadata": {"source_dialog_id": dialog}, "answer": {"tool_calls": list(calls)}})


def call(name, args):
    return {"name": name, "arguments": args}


class TargetToolsTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(result(call("get_user_details", {"user_id": "u1"})), [])
        self.assertEqual(result({
            "type": "function", "id": "1", "function": call("get_details_by_id", '{"id":"L01"}')
        }, dialog="3"), [])
        self.assertEqual(check({"answer": {"content": "Hi!"}}), [])

    def test_unknown_and_wrong_domain(self):
        self.assertEqual(result(call("get_order_details", {"order_id": "#W123"})), ["R_TOOL_UNLISTED"])
        self.assertEqual(result(call("check_wifi_status", {}), dialog="7"), ["R_TOOL_DEVICE_SIDE"])
        self.assertEqual(result(call("list_all_airports", {"foo": 1})), ["R_TOOL_EXTRA_ARGUMENT"])

    def test_duplicate(self):
        first = {"type": "function", "id": "1", "function": call("get_user_details", '{"user_id":"u"}')}
        self.assertEqual(result(first, first), ["E_TOOL_DUPLICATE_ID", "R_TOOL_DUPLICATE"])

    def test_invalid_json(self):
        for bad in ["{", '{"id":NaN}', '{"user_id":"u","user_id":"v"}']:
            self.assertEqual(result(call("get_user_details", bad)), ["E_TOOL_ARGUMENT_JSON"])
        self.assertEqual(result(call("get_user_details", "[]")), ["E_TOOL_FORMAT"])

    def test_nested_validation(self):
        args = {"reservation_id": "1", "payment_id": "2", "cabin": "economy",
                "flights": [{"date": "2024-02-29", "flight_number": "AB"}]}
        self.assertEqual(result(call("update_reservation_flights", args)), [])
        args["flights"][0]["date"] = "2025-02-29"
        self.assertEqual(result(call("update_reservation_flights", args)), ["E_TOOL_ARGUMENT_SCHEMA"])

    def test_bounds(self):
        for count in [True, -1, 2]:
            args = {"total_baggages": 1, "nonfree_baggages": count, "reservation_id": "1", "payment_id": "2"}
            self.assertEqual(result(call("update_reservation_baggages", args)), ["E_TOOL_ARGUMENT_SCHEMA"])

    def test_calculator(self):
        self.assertEqual(result(call("calculate", {"expression": "(4+5) / 2"})), [])
        self.assertEqual(result(call("calculate", {"expression": "f()"})), ["E_TOOL_ARGUMENT_SCHEMA"])
