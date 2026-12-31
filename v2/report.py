"""Deterministic materialization and independent replay of the decision tables."""
from collections import Counter, defaultdict
import csv
from pathlib import Path
from tempfile import TemporaryDirectory

from checks import duplicates
from evidence import require
from source import fingerprint
from v2 import queue, run


INDEX = "row_id split line source_id turn domain sft_use rl_use decision db_path row_sha256"
VOTES = "semantic_status count_P count_X count_M count_U agreement_ratio unanimous issues"
SIM = ("row_id sim_status reference_reward noop_reward sync_patch_required pre_sync_reference_reward "
       "reward_basis reference_calls reference_db_match omission_rewards reasons warnings sim_evidence_sha256 fixture")


def table(path, columns, rows):
    fields = columns.split()
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(fields)
        for row in rows:
            writer.writerow(run.encode(v) if isinstance(v, (list, dict)) else v
                            for v in (row.get(k, "") for k in fields))


def stats(rows):
    reviewed = [r for r in rows if r["semantic_status"] != "NOT_ELIGIBLE"]
    votes = len(reviewed)
    decisions = Counter(r["decision"] for r in rows)
    all_same = sum(r["unanimous"] for r in reviewed)
    passed = sum(r["semantic_status"] == "PASS" for r in reviewed)
    return {
        "source": len(rows), "review_targets": votes, "review_complete": votes,
        "unanimous_pass": passed, "unanimous_pass_rate": passed / votes if votes else None,
        "unanimous_rate": all_same / votes if votes else None, "disagreement": votes - all_same,
        "disagreement_rate": (votes - all_same) / votes if votes else None,
        "decisions": decisions, "use_rate": decisions["USE"] / len(rows) if rows else None,
        "reason_counts": Counter(c for r in rows for c in r["reasons"]),
        "warning_counts": Counter(c for r in rows for c in r["warnings"]),
    }


def generate(target, directory, cfg, rows, results):
    target.mkdir()
    table(target / "audit.csv", f"{INDEX} sft_decision rl_decision {VOTES} sim_status "
          "duplicate_of reasons warnings checks hashes policy_source tools_source", rows)
    for grade in ("USE", "HOLD", "EXCLUDE"):
        table(target / (grade.lower() + ".csv"), INDEX + ("" if grade == "USE" else " reasons"),
              (r for r in rows if r["decision"] == grade))
    reviewed = [r for r in rows if "hashes" in r]
    table(target / "consensus.csv", "row_id " + VOTES, reviewed)
    table(target / "disagreement.csv", "row_id " + VOTES, (r for r in reviewed if not r["unanimous"]))
    evidence = directory / "evidence"
    table(target / "policy_violations.csv", "row_id round worker_id label issue_categories evidence policy_references",
          (r for r in run.lines(evidence / "reviews.jsonl")
           if queue.POLICY_ISSUES.intersection(r["issue_categories"])))
    table(target / "rl_validation.csv", SIM, results)
    if any("v1_decision" in r for r in rows):
        table(target / "v1_v2_comparison.csv", "row_id split domain v1_decision decision reasons", rows)
    groups = defaultdict(list)
    for row in rows:
        groups[row["split"]].append(row)
        groups[row["split"] + "/" + row["domain"]].append(row)
    summary = dict(run_id=cfg["run_id"], mode=cfg["mode"], rounds=cfg["rounds"],
                   total=stats(rows), groups={name: stats(group) for name, group in groups.items()},
                   individual_reviews=cfg["expected_reviews"], simulation_candidates=len(results),
                   sync_patch_required=sum(r["sync_patch_required"] for r in results))
    run.write_json(target / "summary.json", summary)
    manifest = {
        "version": 2, "mode": cfg["mode"], "run_id": cfg["run_id"],
        "source_revision": cfg["source"].get("revision") if cfg["mode"] != "fixture" else None,
        "files": run.hashes(target.iterdir()), "reviews": fingerprint(evidence / "manifest.json"),
        "simulation": fingerprint(directory / "simulation/sim_manifest.json"),
        "decision_logic": duplicates.digest(run.hashes(
            Path(__file__).with_name(name) for name in ("consensus.py", "report.py"))),
    }
    run.write_json(target / "manifest.json", manifest)


def materialize(directory, *, verify_only=False, replay=False):
    """Recompute from immutable records. Never update an already published table in place."""
    cfg, rows, results = run.replay(directory)
    final = directory / ("replayed" if replay else "results")
    with TemporaryDirectory(dir=directory) as tmp:
        staging = Path(tmp) / "results"
        generate(staging, directory, cfg, rows, results)
        if verify_only or final.exists():
            require(final.is_dir() and run.hashes(final.iterdir()) == run.hashes(staging.iterdir()),
                    "Results differ from verified replay")
        else:
            staging.rename(final)
    return cfg, rows, results
