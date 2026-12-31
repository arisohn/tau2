"""Offline examples. This module is only used by explicitly marked fixture runs."""
import json

from v2 import queue


def rows(split):
    if split == "sft":
        for i, item in enumerate(["hat", "shirt", "scarf", "coat"], 1):
            yield {
                "metadata": {"source_dialog_id": f"retail_{i}", "turn_index": 1,
                             "correct": int(i != 4), "reward": 1},
                "messages": [
                    {"role": "system", "content": "<policy>\n# Retail agent policy\n"
                     "Confirm identity before accessing orders.\n</policy>"},
                    {"role": "user", "content": f"Can I return my {item}?"},
                ],
                "answer": {"role": "assistant", "content": "May I have your email?",
                           "thinking": "fixture-hidden"},
            }
    else:
        for i in range(1, 3):
            yield {
                "id": f"retail_{i}", "db_path": "tau2_rl_database/demo.json",
                "user_scenario": {"instructions": {
                    "domain": "retail", "reason_for_call": "Cancel pending order",
                    "known_info": f"Order #{i}", "task_instructions": "Cancel my order."}},
                "evaluation_criteria": json.dumps({"actions": [
                    {"action_id": "a", "name": "cancel_pending_order",
                     "arguments": {"order_id": f"#{i}", "reason": "no longer needed"}}]}),
                "fixture_sim": {"noop_reward": int(i == 2)},
            }


def run_workers(db, config):
    if config["mode"] != "fixture":
        raise ValueError("Synthetic answers only available in fixture mode")
    if queue.status(db)["done"] == queue.status(db)["total"]:
        return
    for i in range(config["rounds"]):
        token = queue.register(db, f"demo-{i}", f"fixture-session-{i}")
        job = queue.claim(db, token)
        while job:
            key = job["row_id"]
            label = {"sft:00002": "M" if i == 0 else "P", "sft:00003": "X"}.get(key, "P")
            result = dict(row_id=key, label=label, issue_categories=[] if label == "P" else ["S01"],
                          policy_references=[], evidence=f"Synthetic fixture {key} test case {label}")
            job = queue.submit(db, token, job["job_id"], job["lease_id"], result, next_job=True)
