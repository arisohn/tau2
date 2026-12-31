"""Pure voting and deterministic fusion with version-one static findings."""
from collections import Counter

from checks import duplicates
from decision import findings, grade


def consensus(reviews, rounds, hashes):
    if type(rounds) is not int or rounds < 1:
        raise ValueError("rounds must be positive")
    counts = Counter(r["label"] for r in reviews)
    complete = (len(reviews) == rounds
                and {r["round"] for r in reviews} == set(range(1, rounds + 1))
                and all(len({r[k] for r in reviews}) == rounds and all(r[k] for r in reviews)
                        for k in ("worker_id", "session_id", "job_id"))
                and set(counts) <= set("PXMU")
                and all(r["hashes"] == hashes for r in reviews))
    if not complete:
        return {"semantic_status": "INCOMPLETE"}
    status = "HOLD"
    if counts["P"] == rounds:
        status = "PASS"
    elif counts["X"] * 2 > rounds:
        status = "EXCLUDE"
    return dict(semantic_status=status, agreement_ratio=max(counts.values()) / rounds,
                unanimous=len(counts) == 1, **{f"count_{k}": counts[k] for k in "PXMU"})


def fuse(rows):
    """Select representatives by provisional fitness before excluding duplicates."""
    for row in rows:
        status = row["semantic_status"]
        if status == "INCOMPLETE":
            raise ValueError(f"Incomplete review for {row['row_id']}")
        row["checks"]["semantic"] = {
            "EXCLUDE": ["E_SEMANTIC_X"], "HOLD": ["R_SEMANTIC_CONSENSUS"],
            "NOT_ELIGIBLE": ["E_NOT_ELIGIBLE"], "PASS": [],
        }[status]
        row["priority"] = ("USE", "HOLD", "EXCLUDE").index(grade(findings(row)))
    duplicates.evaluate(rows)
    for row in rows:
        codes = findings(row)
        row["reasons"] = [c for c in codes if not c.startswith("W_")]
        row["warnings"] = [c for c in codes if c.startswith("W_")]
        decision = grade(codes)
        if decision == "USE" and row["split"] == "rl":
            decision = "PENDING_SIMULATION"
        row["decision"] = decision
    return rows


def apply_simulation(rows, results):
    pending = {r["row_id"] for r in rows if r["decision"] == "PENDING_SIMULATION"}
    index = {r["row_id"]: r for r in results}
    if len(index) != len(results) or pending != index.keys():
        raise ValueError("Simulation evidence does not match V2 candidates")
    for row in rows:
        if row["row_id"] in pending:
            sim = index[row["row_id"]]
            state = sim["sim_status"]
            if state not in ("PASS", "HOLD", "EXCLUDE"):
                raise ValueError("Unresolved simulation")
            if state == "PASS" and (sim["reference_reward"], sim["noop_reward"]) != (1, 0):
                raise ValueError("Invalid PASS reward pair")
            row["sim_status"] = state
            row["decision"] = "USE" if state == "PASS" else state
            row["warnings"].extend(sim.get("warnings", []))
            row["reasons"].extend(sim["reasons"])
        for split in ("sft", "rl"):
            value = row["decision"] if row["split"] == split else "INCOMPATIBLE"
            row[split + "_decision"] = value
            row[split + "_use"] = int(value == "USE")
