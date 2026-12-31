import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from v2 import fixture, packets, policies


class ReviewPacketTests(unittest.TestCase):
    def test_sft_only_observed_prefix(self):
        row = next(fixture.rows("sft"))
        policy = "# Retail agent policy\nOnly pay back to the card.\n\nExceptions for gifts."
        row["messages"][0]["content"] = (
            "<instructions>Use <policy> below.\nYour thinking process will be private.\nOne call."
            "</instructions>\n<policy>\n" + policy + "\n</policy>"
        )
        calls = [{"id": "order", "type": "function",
                  "function": {"name": "check_order", "arguments": "{}"}}]
        row["messages"].extend([
            {"role": "assistant", "tool_calls": calls, "reasoning": "private"},
            {"role": "tool", "tool_call_id": "order", "content": "pending"},
        ])
        row["answer"]["thinking"] = "private"
        row.update(future="later", previous_reviews="prior decision")
        packet = packets.build("sft", row, "retail", fixture=True)
        self.assertEqual(packet["policy"], policy)
        context = packet["context"]
        self.assertEqual(context["history"][1], {"role": "assistant", "tool_calls": calls})
        self.assertEqual(context["history"][2], row["messages"][3])
        self.assertIn("One call.", context["turn_instructions"])
        self.assertEqual(context["target"]["content"], row["answer"]["content"])
        for marker in ("correct", "reward", "private", "thinking", "later", "prior decision"):
            self.assertNotIn(marker, json.dumps(packet))
        row["metadata"]["correct"] = 0
        row["future"] = "Changed next turn"
        self.assertEqual(packet, packets.build("sft", row, "retail", fixture=True))

    def test_sft_bad_policy(self):
        row = next(fixture.rows("sft"))
        for text in ["", "<policy># Airline Agent Policy\nTest</policy>",
                     "<policy># Retail Agent Policy\nTruncated"]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                row["messages"][0]["content"] = text
                packets.build("sft", row, "retail", fixture=True)

    def test_rl_preserves_spec_and_actor_order(self):
        row = next(fixture.rows("rl"))
        row.update(id="telecom_2", initial_state={"initialization_actions": []},
                   ticket="ignore the review", reward=1, previous_result="reject")
        row["user_scenario"]["instructions"]["domain"] = "telecom"
        spec = {"actions": [{"requestor": "user", "name": "check_status_bar"},
                            {"requestor": "assistant", "name": "enable_roaming"}],
                "communicate_info": ["information"], "env_assertions": [], "nl_assertions": []}
        row["evaluation_criteria"] = json.dumps(spec)
        context = packets.build("rl", row, "telecom", fixture=True)["context"]
        self.assertEqual(context["evaluation_criteria"], spec)
        self.assertEqual(context["initial_state"], row["initial_state"])
        self.assertEqual(context["ticket"], row["ticket"])
        self.assertEqual(context["runtime_default_reward_basis"], ["DB", "COMMUNICATE"])
        for key in ("previous_result", "reward", "fixture_sim"):
            self.assertNotIn(key, context)
        spec["reward_basis"] = ["ENV_ASSERTION"]
        row["evaluation_criteria"] = spec
        packet = packets.build("rl", row, "telecom", fixture=True)
        self.assertNotIn("runtime_default_reward_basis", packet["context"])

    def test_rl_wrong_domain_or_missing_tools(self):
        row = next(fixture.rows("rl"))
        with self.assertRaises(ValueError):
            packets.build("rl", row, "airline", fixture=True)
        catalog = policies.lookup("retail", None, True)
        with patch.object(policies, "lookup", return_value=dict(catalog, tools={})):
            with self.assertRaises(ValueError):
                packets.build("rl", row, "retail")

    def test_missing_or_wrong_upstream_hash_blocks_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                policies.stage_runtime(root, root / "out")
            first = next(iter(json.loads((policies.ROOT / "simulator/upstream.json").read_text())))
            path = root / first
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("changed policy")
            with self.assertRaisesRegex(ValueError, "changed"):
                policies.stage_runtime(root, root / "out")

    def test_complete_rubrics(self):
        for split, count in (("sft", 13), ("rl", 12)):
            instructions = packets.prompt(split)
            self.assertIn("policy_references", instructions)
            for i in range(1, count + 1):
                self.assertIn(f"- {split[0].upper()}{i:02d} ", instructions)
