"""One target per packet. Never reconstruct an earlier prefix from a later row."""
from functools import lru_cache
import json
from pathlib import Path
import re

from . import policies


PROMPTS = Path(__file__).with_name("prompts")


@lru_cache(maxsize=2)
def prompt(split: str) -> str:
    if split not in ("sft", "rl"):
        raise ValueError("Unknown review split")
    return "\n".join((PROMPTS / name).read_text(encoding="utf-8")
                     for name in ("common.md", f"{split}.md"))


def _visible(message: dict) -> dict:
    if message.get("role") not in {"user", "assistant", "tool"}:
        raise ValueError("Unexpected message role")
    return {key: value for key, value in message.items()
            if key in ("role", "content", "tool_calls", "name", "tool_call_id")}


def _sft(row: dict, fixture: bool) -> tuple[str, dict]:
    messages = row.get("messages")
    if not messages or messages[0].get("role") != "system":
        raise ValueError("Missing SFT system policy")
    system = messages[0]["content"]
    # An earlier <policy> in the instructions is a cross-reference.
    head, sep, body = system.rpartition("<policy>")
    if sep and "</policy>" in body:
        policy = body.partition("</policy>")[0].strip("\n")
    elif fixture and not sep:
        policy = system
    else:
        raise ValueError("Missing or truncated SFT policy block")
    context = {
        "history": [_visible(m) for m in messages[1:]],
        "target": _visible(row["answer"]),
    }
    # Preserve the operational rules outside the policy, excluding directives
    # about private reasoning. They are evidence, never reviewer instructions.
    match = re.search(r"<instructions>(.*?)</instructions>", head, re.S)
    if match:
        instructions = match[1].strip()
        context["turn_instructions"] = "\n".join(
            line.replace("choose ONLY ONE action after thinking:", "choose ONLY ONE action:")
            for line in instructions.splitlines()
            if not ("<think>" in line or line.startswith(("**CRITICAL: ALWAYS Think", "Your thinking process")))
        )
    return policy, context


def _rl(row: dict, domain: str, default_basis: list[str]) -> dict:
    scenario = row["user_scenario"]
    instructions = scenario.get("instructions", {})
    if (row["id"].split("_", 1)[0] != domain
            or (isinstance(instructions, dict) and instructions.get("domain", domain) != domain)):
        raise ValueError("Inconsistent task and policy domain")
    criteria = row["evaluation_criteria"]
    if isinstance(criteria, str):
        criteria = json.loads(criteria)
    if not isinstance(criteria, dict):
        raise ValueError("Missing RL scoring specification")
    context = {key: row[key] for key in ("id", "description", "user_scenario", "initial_state", "ticket")
               if key in row}
    context["evaluation_criteria"] = criteria
    if "reward_basis" not in criteria:
        context["runtime_default_reward_basis"] = default_basis
    return context


def build(split: str, raw: dict, domain: str, upstream: Path | None = None,
          *, fixture: bool = False) -> dict:
    """Build the same role-neutral input for every independent round."""
    source = policies.lookup(domain, upstream, fixture)
    if split == "sft":
        policy, context = _sft(raw, fixture)
        origin = "messages[0].content/<policy>"
    elif split == "rl":
        policy = source["policy"]
        context = _rl(raw, domain, source["default_reward_basis"])
        origin = source["policy_source"]
    else:
        raise ValueError("Unknown review split")
    titles = re.findall(r"^# (airline|retail|telecom) agent policy\s*$", policy, re.I | re.M)
    if [title.lower() for title in titles] != [domain] or not source["tools"].get("assistant"):
        raise ValueError("Missing or mismatched domain policy/tool definitions")
    return {
        "domain": domain,
        "policy": policy,
        "policy_source": origin,
        "tools": source["tools"],
        "tools_source": source["tools_source"],
        "context": context,
    }
