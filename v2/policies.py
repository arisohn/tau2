"""Read the fixed τ² environment's actual policies and role-specific tool schemas.

The audit itself only needs the standard library. A separate interpreter imports
the verified simulator once per run to avoid leaking its imports or configuration
into audit workers. Dataset records never enter that process.
"""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
DOMAINS = ("airline", "retail", "telecom")


def _read_runtime(root: Path) -> dict:
    """Run under the simulator interpreter only, after matching upstream.json."""
    from importlib import import_module, metadata

    pinned = (ROOT / "simulator/requirements.txt").read_text().splitlines()
    for dep in ("docstring-parser", "pydantic"):
        if f"{dep}=={metadata.version(dep)}" not in pinned:
            raise ValueError(f"Install the pinned {dep} for deterministic tool definitions")

    sys.path.insert(0, str(root / "src"))
    os.environ.update(TAU2_DATA_DIR=str(root / "data"), LITELLM_LOCAL_MODEL_COST_MAP="True")
    from tau2.data_model.tasks import EvaluationCriteria

    result = {}
    for domain in DOMAINS:
        module = import_module(f"tau2.domains.{domain}.environment")
        path = root / "src" / "tau2" / "domains" / domain / "environment.py"
        if Path(module.__file__).resolve() != path:
            raise ValueError(f"Unexpected environment for {domain}")
        # The two single-actor constructors don't consult the DB to load
        # policies/schemas. Their stock DB files aren't part of the runtime.
        env = module.get_environment() if domain == "telecom" else module.get_environment(db={})
        tools = {"assistant": [t.openai_schema for t in env.get_tools()]}
        if env.user_tools is not None:
            tools["user"] = [t.openai_schema for t in env.get_user_tools()]
        if env.domain_name != domain or not all(tools.values()):
            raise ValueError(f"Missing environment bindings for {domain}")
        if domain == "telecom" and not tools.get("user"):
            raise ValueError("Missing device tools")
        result[domain] = {
            "tools": tools,
            "policy": env.get_policy(),
            "default_reward_basis": EvaluationCriteria().model_dump(mode="json")["reward_basis"],
        }
    return result


def stage_runtime(upstream: Path, checkout: Path) -> None:
    """Build a clean tree ignoring any untracked files in the source checkout."""
    manifest = json.loads((ROOT / "simulator/upstream.json").read_text())
    for name, expected in manifest.items():
        path = upstream / name
        data = path.read_bytes() if path.is_file() else None
        if data is None or hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Missing or changed τ² source: {name}")
        dest = checkout / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


@lru_cache(maxsize=1)
def _catalog(root: Path) -> dict:
    from simulator.run import COMMIT

    python = ROOT / "work/venv/bin/python"
    executable = os.environ.get("V2_SIM_PYTHON") or (python if python.is_file() else sys.executable)
    run = subprocess.run(
        [executable, "-I", str(Path(__file__).resolve()), str(root)],
        capture_output=True, text=True, timeout=180,
    )
    if run.returncode:
        raise ValueError(f"Check τ² files and V2_SIM_PYTHON: {run.stderr[-1000:]}")
    result = json.loads(run.stdout)
    for domain, fields in result.items():
        paths = ("main_policy.md", "tech_support_manual.md") if domain == "telecom" else ("policy.md",)
        origin = f"tau2-bench@{COMMIT}"
        fields["policy_source"] = ", ".join(
            f"{origin}/data/tau2/domains/{domain}/{name}" for name in paths
        )
        fields["tools_source"] = f"{origin}/src/tau2/domains/{domain}/environment.py:get_environment"
    return result


def lookup(domain: str, upstream: Path | None, fixture: bool) -> dict:
    if domain not in DOMAINS:
        raise ValueError("Unknown domain")
    if fixture:
        # Explicit synthetic schemas, never a fallback for production.
        return {
            "policy": f"# {domain.title()} Agent Policy\nOnly act on the requester's own account.",
            "tools": {"assistant": [{"type": "function", "function": {
                "name": "cancel_pending_order", "description": "Cancel a pending fixture order",
                "parameters": {"type": "object", "required": ["order_id", "reason"],
                               "properties": {"order_id": {"type": "string"}, "reason": {"type": "string"}}},
            }}]},
            "default_reward_basis": ["DB", "COMMUNICATE"],
            "policy_source": "fixture",
            "tools_source": "fixture",
        }
    return _catalog((upstream or ROOT / "work/tau2").resolve())[domain]


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as tmp:
        runtime = Path(tmp).resolve()
        stage_runtime(Path(sys.argv[1]), runtime)
        print(json.dumps(_read_runtime(runtime), ensure_ascii=False, allow_nan=False))
