"""Independent read-only before/after and packaged-data checks for the telecom fix."""
import csv
import hashlib
import json
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BEFORE = ROOT / "work/before_sync"
AFTER = ROOT / "results"
TRAIN = ROOT / "work/selected"
SOURCE = ROOT / "data"
MANIFEST = json.loads((ROOT / "source.json").read_text())


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def sha(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(path):
    with path.open("rb") as stream:
        return sha(stream)


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        require(len(set(reader.fieldnames)) == len(reader.fieldnames), path)
        for row in reader:
            require(None not in row and None not in row.values(), (path, reader.line_num))
            yield row


def projected(row, subset):
    return all(row[k] == value for k, value in subset.items())


def verify_manifest(folder):
    m = json.loads((folder / "COMPLETE.json").read_text())
    require(m["status"] == "COMPLETE" and m["revision"] == MANIFEST["revision"] and
            m["rows"] == 35513 and m["uninspected"] == 0 and m["simulated"] == 1344 and
            m["simulation_pending"] == 0, folder)
    for name, expected in m["files"].items():
        require(fingerprint(folder / name) == expected, (folder, name))


def main():
    prev = BEFORE / "results"
    verify_manifest(prev)
    verify_manifest(AFTER)
    hashes = {Path(name).name: h for h, name in
              (line.split() for line in (BEFORE / "selection.sha256").read_text().splitlines())}
    require(fingerprint(BEFORE / "rl.jsonl") == hashes["rl.jsonl"], "previous RL")
    require(fingerprint(TRAIN / "sft.jsonl") == hashes["sft.jsonl"], "SFT changed")
    rl_path = SOURCE / "tau2_rl_train.jsonl"
    require(fingerprint(rl_path) == MANIFEST["files"][rl_path.name]["sha256"], "source RL")
    source_rows = rl_path.read_bytes().splitlines(keepends=True)
    require(len(source_rows) == 1982, "source count")
    old_tasks = list(records(prev / "rl_validation.csv"))
    tasks = list(records(AFTER / "rl_validation.csv"))
    old_ids = [r["row_id"] for r in old_tasks]
    require(len(old_ids) == len(set(old_ids)) == 1344 and
            old_ids == [r["row_id"] for r in tasks], "simulation cohort")
    held = {r["row_id"] for r in old_tasks if "R_SIM_SYNC" in r["sim_reason"].split("|")}
    require(len(held) == 136, "wrong baseline")
    fixed = [k for k in old_ids if k in held]
    require(hashlib.sha256(("\n".join(fixed) + "\n").encode()).hexdigest() ==
            "3bc061d1fd62d505ba479de13190b88bac94ef9b255fffa3a1a7c2d0b7f5ff70", "held IDs")
    telecom = {r["row_id"] for r in old_tasks if r["domain"] == "telecom"}
    require(len(telecom) == 254 and held <= telecom, "telecom scope")
    for a, b in zip(old_tasks, tasks, strict=True):
        key = a["row_id"]
        for field in ("line", "source_file", "source_id", "domain", "db_path", "row_sha256",
                      "reward_basis", "basis_source", "reference_calls", "previous_rl_use"):
            require(a[field] == b[field], (key, field))
        if key in telecom:
            require((b["sim_status"], b["reference_reward"], b["noop_reward"], b["reward_pair_pass"],
                     b["tool_errors"], b["gold_errors"], b["rl_use"], b["rl_decision"]) ==
                    ("PASS", "1", "0", "1", "", "", "1", "USE"), (key, "telecom regression"))
            require("R_SIM_SYNC" not in b["sim_reason"].split("|"), (key, "stale reason"))
            if key in held:
                require((a["sim_status"], a["reference_reward"], a["noop_reward"], a["rl_use"],
                         a["reference_db_match"], a["user_db_match"]) ==
                        ("HOLD", "0", "0", "0", "0", "0"), (key, "old failure"))
                require(b["basis_source"] == "default" and b["reward_basis"] == "DB|COMMUNICATE" and
                        b["agent_db_match"] == b["user_db_match"] == b["reference_db_match"] == "1" and
                        b["noop_db_match"] == "0", (key, "DB alignment"))
            else:
                require((a["sim_status"], a["reference_reward"], a["noop_reward"]) ==
                        ("PASS", "1", "0"), (key, "old control"))
        else:
            for field in ("reference_reward", "noop_reward", "sim_status", "warnings", "rl_decision"):
                require(a[field] == b[field], (key, field))
    previous = {r["row_id"]: r for r in old_tasks}
    current = {r["row_id"]: r for r in tasks}
    changed, approved, old_approved, seen = set(), [], [], set()
    for old, new in zip(records(prev / "audit.csv"), records(AFTER / "audit.csv"), strict=True):
        k = old["row_id"]
        require(k == new["row_id"] and k not in seen, k)
        seen.add(k)
        for field in ("line", "split", "source_id", "source_file", "row_sha256", "domain",
                      "sft_use", "sft_decision", "sft_reason", "db_path", "prompt_files"):
            require(old[field] == new[field], (k, field))
        if k in previous:
            require(projected(old, previous[k]) and projected(new, current[k]), (k, "validation mismatch"))
        if old["rl_use"] != new["rl_use"]:
            changed.add(k)
            require((old["rl_use"], new["rl_use"], old["rl_decision"], new["rl_decision"]) ==
                    ("0", "1", "HOLD", "USE"), (k, "wrong change"))
        else:
            require(old["rl_decision"] == new["rl_decision"], (k, "changed decision"))
        if k not in telecom:
            require(old["warnings"] == new["warnings"], (k, "warning"))
        if old["rl_use"] == "1":
            old_approved.append(old)
        if new["rl_use"] == "1" or new["sft_use"] == "1":
            approved.append(new)
    require(len(seen) == 35513 and set(current) <= seen and changed == held, "change set")
    kept = [r for r in approved if r["rl_use"] == "1"]
    require(len(approved) == 19080 + 1318 and len(old_approved) == 1182 and
            len(kept) == len({r["source_id"] for r in kept}) == 1318 and
            Counter(r["domain"] for r in kept) == {"airline": 734, "retail": 330, "telecom": 254},
            "training counts")
    for row, index in zip(approved, records(AFTER / "use.csv"), strict=True):
        require(projected(row, index), (row["row_id"], "use.csv"))
    for row, log in zip(kept, records(TRAIN / "rl_rewards.csv"), strict=True):
        require(projected(row, log) and (log["sim_status"], log["reference_reward"], log["noop_reward"]) ==
                ("PASS", "1", "0"), (row["row_id"], "rl_rewards.csv"))
    for rows, path in [(old_approved, BEFORE / "rl.jsonl"), (kept, TRAIN / "rl.jsonl")]:
        with path.open("rb") as stream:
            for row, raw in zip(rows, stream, strict=True):
                k = row["row_id"]
                require(raw == source_rows[int(row["line"]) - 1] and
                        hashlib.sha256(raw).hexdigest() == row["row_sha256"], (k, "RL bytes"))
                doc = json.loads(raw)
                require(doc["id"] == row["source_id"] and doc["db_path"] == row["db_path"], k)
                crit = json.loads(doc["evaluation_criteria"])
                basis = crit.get("reward_basis", ["DB", "COMMUNICATE"])
                require(row["reward_basis"] == "|".join(basis) and
                        row["basis_source"] == ("explicit" if "reward_basis" in crit else "default"),
                        (k, "reward criteria"))
    dbs = {name: meta["sha256"] for name, meta in MANIFEST["files"].items()
           if name.startswith("tau2_rl_database/")}
    require(len(dbs) == 9 and set(dbs) == {r["db_path"] for r in kept}, "database coverage")
    prefix = "tau2-selected/"
    with zipfile.ZipFile(ROOT / "tau2-selected.zip") as z:
        require(z.testzip() is None and len(z.namelist()) == len(set(z.namelist())), "ZIP CRC or duplicates")
        installers = [n for n in z.namelist() if n.startswith(prefix) and n.endswith("/apply_sync.py")]
        require(len(installers) == 1 and z.read(installers[0]).strip(), "missing patch installer")
        for file in [TRAIN / "rl.jsonl", TRAIN / "sft.jsonl", TRAIN / "rl_rewards.csv",
                     AFTER / "use.csv", ROOT / "source.json"]:
            with z.open(prefix + file.name) as stream:
                require(sha(stream) == fingerprint(file), (file, "ZIP mismatch"))
        for name, expected in dbs.items():
            with z.open(prefix + name) as stream:
                require(sha(stream) == expected == fingerprint(SOURCE / name), name)
    print("VERIFIED 35,513 rows. Exactly 136 HOLD to USE. All 254 telecom score 1/0 with original criteria.")
    print("RL 1,318 original rows. SFT 19,080 unchanged. Nine DBs, indexes, patch installer and ZIP CRC checked.")


if __name__ == "__main__":
    main()
