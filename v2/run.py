"""Audit preparation and evidence boundaries. All writable paths are run-scoped."""
from collections import Counter, defaultdict
from contextlib import closing
from hashlib import sha256
from itertools import islice
from pathlib import Path
import csv
import json
import re
import shutil
import tempfile

import scan
import source
from checks import duplicates, sft_labels
from evidence import require
from v2 import consensus, fixture, packets, queue, simulation


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def write_json(path, value):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, encoding="utf8") as out:
        out.write(encode(value) + "\n")
    Path(out.name).replace(path)


def read_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=scan.unique_keys)


def lines(path):
    with path.open("rb") as stream:
        for line in stream:
            yield json.loads(line, object_pairs_hook=scan.unique_keys)


def hashes(paths):
    return {path.name: source.fingerprint(path) for path in paths}


def path_for(run_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", run_id) or run_id == "sim-cache":
        raise ValueError("Use a simple, unique run ID")
    return source.ROOT / "work" / "v2" / run_id


def config_at(directory):
    cfg = read_json(directory / "config.json")
    require(cfg["run_id"] == directory.name and cfg["mode"] in ("production", "sample", "fixture"),
            "Run ID or mode mismatch")
    require(cfg["expected_reviews"] == cfg["rounds"] * sum(cfg["eligible"].values()),
            "Review count mismatch")
    if cfg["mode"] == "fixture":
        require(cfg["source"] == "synthetic" and cfg["limit"] is None, "Invalid fixture")
    else:
        require(cfg["source"] == source.MANIFEST, "Source revision changed")
        if cfg["mode"] == "production":
            require(cfg["totals"] == source.EXPECTED and cfg["eligible"] == {"sft": 24816, "rl": 1982}
                    and cfg["limit"] is None, "Production cannot use partial data")
        else:
            require(isinstance(cfg["limit"], int) and cfg["limit"] > 0, "Missing sample limit")
    return cfg


def records(split, cfg):
    if cfg["mode"] == "fixture":
        for i, raw in enumerate(fixture.rows(split), 1):
            yield i, (encode(raw) + "\n").encode()
    else:
        yield from islice(source.records(split), cfg["limit"])


def inspect_row(split, n, data, raw, synthetic):
    """Run the same static checks as V1. Synthetic RL tasks have no real database."""
    digest = sha256(data).hexdigest()
    if synthetic and split == "rl":
        x, y = duplicates.keys(split, raw)
        return dict(row_id=f"rl:{n:05d}", split=split, line=n, source_id=raw["id"],
                    domain=raw["user_scenario"]["instructions"]["domain"], db_path=raw["db_path"],
                    row_sha256=digest, input_sha256=x, target_sha256=y,
                    checks={m.__name__.split(".")[-1]: m.check(raw)
                            for m in scan.MODULES[split] if m not in (scan.rl_database, scan.rl_feasibility)})
    if split == "sft":
        meta = raw.get("metadata") or {}
        if "correct" not in meta or "reward" not in meta:
            # Preserve the original byte hash. The V1 scanner indexes both fields.
            data = encode(dict(raw, metadata={"correct": None, "reward": None, **meta})).encode()
    return json.loads(scan.scan_row((split, n, data, digest))[3])


def build_packet(row, raw, cfg, upstream):
    split = row["split"]
    packet = packets.build(split, raw, row["domain"], upstream, fixture=cfg["mode"] == "fixture")
    packet.update(split=split, prompt=packets.prompt(split))
    require(all(packet[k] for k in ("policy", "tools", "prompt", "context", "policy_source")),
            "Incomplete policy/input for " + row["row_id"])
    packet["hashes"] = {key: duplicates.digest(packet[key]) for key in ("policy", "tools", "prompt")}
    packet["hashes"]["input"] = duplicates.digest(packet)
    require(len(encode(packet).encode()) <= cfg["max_packet_bytes"],
            "Packet exceeds configured limit. Increase --max-packet-bytes for " + row["row_id"])
    return packet


def v1_baseline():
    path = source.ROOT / "results/audit.csv"
    if not path.is_file():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        if f.readline().startswith("version https://git-lfs"):
            return {}
        f.seek(0)
        return {row["row_id"]: (row["row_sha256"], row[row["split"] + "_decision"])
                for row in csv.DictReader(f)}


def prepare(directory, *, rounds=3, synthetic=False, limit=None, upstream=None,
            lease_seconds=900, max_packet_bytes=1024 * 1024):
    if directory.exists():
        raise ValueError("Run already exists. Resume it or choose another --run-id")
    if limit is not None and (synthetic or limit < 1):
        raise ValueError("Use --limit only for positive sample sizes")
    if not synthetic:
        source.verify()
    baseline = {} if synthetic else v1_baseline()
    mode = "fixture" if synthetic else "sample" if limit else "production"
    cfg = dict(version=2, run_id=directory.name, mode=mode, rounds=rounds, limit=limit,
               max_packet_bytes=max_packet_bytes, lease_seconds=lease_seconds,
               static_hash=scan.code_fingerprint(), source=source.MANIFEST if not synthetic else "synthetic")
    directory.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".building-", dir=directory.parent))
    try:
        with closing(queue.connect(tmp / "review.sqlite")) as db:
            queue.init(db, rounds, lease_seconds)
            totals, eligible = Counter(), Counter()
            policies = {}
            with db, (tmp / "static.jsonl").open("w", encoding="utf8") as static:
                for split in ("sft", "rl"):
                    for n, data in records(split, cfg):
                        raw = json.loads(data, object_pairs_hook=scan.unique_keys)
                        row = inspect_row(split, n, data, raw, synthetic)
                        if baseline:
                            old_digest, old_grade = baseline[row["row_id"]]
                            require(old_digest == row["row_sha256"], "Wrong V1 comparison row")
                            row["v1_decision"] = old_grade
                        totals[split] += 1
                        if split == "rl" or not sft_labels.check(raw):
                            packet = build_packet(row, raw, cfg, upstream)
                            row["hashes"] = packet["hashes"]
                            policy = packet["policy"]
                            policies[packet["hashes"]["policy"]] = policy
                            row["policy_source"] = packet["policy_source"]
                            row["tools_source"] = packet["tools_source"]
                            queue.add(db, row["row_id"], packet, dialog_id=str(row["source_id"]))
                            eligible[split] += 1
                        static.write(encode(row) + "\n")
        if mode == "production":
            require(totals == source.EXPECTED, "Source row counts changed")
            require(eligible == {"sft": 24816, "rl": 1982}, "Unexpected V2 review target counts")
        cfg.update(totals=dict(totals), eligible=dict(eligible), expected_reviews=sum(eligible.values()) * rounds)
        write_json(tmp / "policies.json", policies)
        cfg["files"] = hashes([tmp / "static.jsonl", tmp / "policies.json"])
        write_json(tmp / "config.json", cfg)
        tmp.rename(directory)
        return cfg
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


def static_inputs(directory, cfg):
    require(cfg["static_hash"] == scan.code_fingerprint(), "Static rules changed")
    require(cfg["files"] == hashes([directory / "static.jsonl", directory / "policies.json"]),
            "Static findings or policies changed")
    rows = list(lines(directory / "static.jsonl"))
    require(Counter(r["split"] for r in rows) == cfg["totals"], "Static coverage mismatch")
    ids = {r["row_id"] for r in rows}
    expected = {f"{s}:{n:05d}" for s, total in cfg["totals"].items() for n in range(1, total + 1)}
    require(ids == expected and len(rows) == len(ids), "Row identity mismatch")
    require(Counter(r["split"] for r in rows if "hashes" in r) == cfg["eligible"],
            "Semantic coverage mismatch")
    return rows


def freeze(directory):
    """Save the accepted records and assignment log, never the workers' credentials."""
    cfg = config_at(directory)
    target = directory / "evidence"
    if target.exists():
        return verified_inputs(directory)[0]["expected_reviews"]
    rows = static_inputs(directory, cfg)
    tmp = Path(tempfile.mkdtemp(prefix=".freeze-", dir=directory))
    try:
        with closing(queue.connect(directory / "review.sqlite")) as db:
            db.execute("BEGIN")
            status = queue.status(db)
            require(status["done"] == status["total"] == cfg["expected_reviews"],
                    "Incomplete review. Check status and resume the queue")
            for row in rows:
                if "hashes" in row:
                    packet = queue.packet(db, row["row_id"])
                    require(packet["hashes"] == row["hashes"], "Packet hashes changed")
                    bound = dict(packet, hashes={k: duplicates.digest(packet[k]) for k in ("policy","tools","prompt")})
                    require(duplicates.digest(bound) == row["hashes"]["input"], "Input mismatch")
            for name, entries in (("reviews", queue.records(db)), ("assignments", queue.log(db))):
                with (tmp / (name + ".jsonl")).open("w", encoding="utf8") as f:
                    for entry in entries:
                        f.write(encode(dict(entry, run_id=cfg["run_id"])) + "\n")
        write_json(tmp / "manifest.json", hashes([directory / "config.json", *tmp.glob("*.jsonl")]))
        verified_inputs(directory, evidence_dir=tmp)
        tmp.rename(target)
        return status["done"]
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)


def verified_inputs(directory, *, evidence_dir=None):
    """Reconstruct consensus from frozen evidence without SQLite or model calls."""
    cfg = config_at(directory)
    ev = evidence_dir or directory / "evidence"
    reviews, assignments = ev / "reviews.jsonl", ev / "assignments.jsonl"
    require(read_json(ev / "manifest.json") == hashes([directory / "config.json", reviews, assignments]),
            "Frozen evidence changed")
    rows = static_inputs(directory, cfg)
    policies = read_json(directory / "policies.json")
    require(all(duplicates.digest(v) == k for k, v in policies.items()), "Policy digest mismatch")
    accepted = {}
    for event in lines(assignments):
        if event["event"] == "save":
            require(event["job_id"] not in accepted, "Duplicate submission")
            accepted[event["job_id"]] = event
    grouped = defaultdict(list)
    for record in lines(reviews):
        event = accepted.pop(record["job_id"], None)
        require(record["run_id"] == cfg["run_id"] and event and
                all(record[k] == event[k] for k in ("row_id","round","worker_id","session_id","run_id")),
                "Review assignment mismatch")
        grouped[record["row_id"]].append(record)
    require(not accepted and sum(map(len, grouped.values())) == cfg["expected_reviews"],
            "Wrong number of accepted reviews")
    for row in rows:
        key = row["row_id"]
        if "hashes" not in row:
            row["semantic_status"] = "NOT_ELIGIBLE"
            continue
        judgments = grouped.pop(key, [])
        packet = {"split": row["split"], "policy": policies[row["hashes"]["policy"]]}
        for record in judgments:
            queue.validate(key, packet, {k: record[k] for k in queue.RESULT_FIELDS})
        row.update(consensus.consensus(judgments, cfg["rounds"], row["hashes"]))
        row["issues"] = sorted({c for r in judgments for c in r["issue_categories"]})
    require(not grouped, "Unexpected semantic target")
    return cfg, consensus.fuse(rows)


def candidates(cfg, rows):
    pending = {r["row_id"]: r for r in rows if r["decision"] == "PENDING_SIMULATION"}
    result = []
    for n, data in records("rl", cfg):
        row = pending.pop(f"rl:{n:05d}", None)
        if row:
            require(sha256(data).hexdigest() == row["row_sha256"], "RL source mismatch")
            db_hash = ("fixture" if cfg["mode"] == "fixture" else
                       source.MANIFEST["files"][row["db_path"]]["sha256"])
            result.append(dict(row_id=row["row_id"], row_sha256=row["row_sha256"], domain=row["domain"],
                               raw=json.loads(data), db_sha256=db_hash))
    require(not pending, "Candidates missing from source")
    return result


def simulate(directory, upstream):
    cfg, rows = verified_inputs(directory)
    return simulation.simulate(directory / "simulation", candidates(cfg, rows),
                               upstream=upstream, fixture=cfg["mode"] == "fixture")


def replay(directory):
    cfg, rows = verified_inputs(directory)
    if cfg["mode"] != "fixture":
        source.verify()
    results = simulation.verify(directory / "simulation", candidates(cfg, rows),
                                fixture=cfg["mode"] == "fixture")
    consensus.apply_simulation(rows, results)
    return cfg, rows, results
