"""Small, synthetic cases independent of the full download."""
import json
import unittest

from checks.rl_reward import CODES, check


def row(domain, **criteria):
    return {"id": f"{domain}_1", "evaluation_criteria": json.dumps(criteria)}


def action(name, **args):
    return {"action_id": "one", "name": name, "arguments": args}


class RewardTest(unittest.TestCase):
    def test_bad_json_and_empty(self):
        for raw in [None, {}, "", "[1]", '{"actions": [],"actions":[]}', '{"x":NaN}']:
            self.assertEqual(check({"evaluation_criteria": raw}), ["E_REWARD_JSON"])
        self.assertEqual(check(row("retail", actions=[], communicate_info=[])), ["E_REWARD_EMPTY"])
        self.assertEqual(check(row("retail", actions="invalid")), ["E_REWARD_SCHEMA"])

    def test_implicit_reward_for_reads(self):
        reads = [action("get_order_details", order_id="o1")]
        self.assertEqual(check(row("retail", actions=reads)), ["R_REWARD_READ_ONLY"])
        self.assertEqual(check(row("retail", actions=reads, reward_basis=["ACTION"])), [])
        self.assertIn("E_REWARD_BASIS", check(row("retail", actions=reads,
                                                  reward_basis=["ENV_ASSERTION"])))

    def test_transfer_without_action_basis(self):
        criteria = dict(actions=[action("transfer_to_human_agents", summary="No service.")],
                        env_assertions=[dict(env_type="user", func_name="assert_service_status",
                                             arguments={"expected_status": "no_service"},
                                             assert_value=True)])
        self.assertEqual(check(row("telecom", **criteria)), ["R_REWARD_UNCHANGED"])
        criteria["reward_basis"] = ["ENV_ASSERTION", "ACTION"]
        self.assertEqual(check(row("telecom", **criteria)), [])

    def test_refueling_amount(self):
        criteria = dict(actions=[action("refuel_data", customer_id="C", line_id="L", gb_amount=2)],
                        env_assertions=[dict(env_type="assistant", func_name="assert_data_refueling_amount",
                                             arguments=dict(customer_id="C", line_id="L", expected_amount=2.0),
                                             assert_value=True)])
        self.assertEqual(check(row("telecom", **criteria)), [])
        criteria["env_assertions"][0]["arguments"]["expected_amount"] = 3
        self.assertEqual(check(row("telecom", **criteria)), ["E_REWARD_REFUEL"])

    def test_writes_and_action_ids(self):
        write = action("update_reservation_baggages", reservation_id="Q", total_baggages=2,
                       nonfree_baggages=1, payment_id="P")
        self.assertEqual(check(row("airline", actions=[write])), [])
        self.assertEqual(check(row("airline", actions=[write, write])), ["E_REWARD_SCHEMA"])
        second = dict(write, action_id="two")
        self.assertEqual(check(row("airline", actions=[write, second])), ["R_REWARD_REPEAT_WRITE"])
        write["arguments"]["nonfree_baggages"] = 3
        self.assertIn("E_REWARD_ARGUMENT", check(row("airline", actions=[write])))

    def test_items(self):
        write = action("modify_pending_order_items", order_id="O", item_ids=["A", "A"],
                       new_item_ids=["B", "B"], payment_method_id="M")
        self.assertEqual(check(row("retail", actions=[write])), [])
        write["arguments"]["new_item_ids"] = ["B"]
        self.assertIn("E_REWARD_ARGUMENT", check(row("retail", actions=[write])))
        write["arguments"]["new_item_ids"] = ["A", "A"]
        self.assertIn("R_REWARD_SAME_ITEMS", check(row("retail", actions=[write])))

    def test_untrusted_text(self):
        criteria = dict(actions=[action("calculate", expression="print(1)")],
                        arbitrary_code="x = 123")
        flags = check(row("airline", **criteria))
        self.assertIn("R_REWARD_CALCULATOR", flags)
        self.assertIn("R_REWARD_UNSUPPORTED", flags)
        self.assertTrue(set(flags).issubset(CODES))
        self.assertEqual(flags, sorted(set(flags)))
