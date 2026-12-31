"""V2 full-policy audits. Use --help on any subcommand for its arguments."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from evidence import require
from scan import unique_keys
from v2 import fixture, queue, report, run


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    subs = cli.add_subparsers(dest="command", required=True)

    def command(name, help_text):
        p = subs.add_parser(name, help=help_text, description=help_text)
        p.add_argument("--run-id", required=True)
        return p

    p = command("prepare", "Verify data, scan and create a new isolated queue.")
    p.add_argument("--rounds", type=int, default=3)
    p.add_argument("--lease-seconds", type=int, default=900)
    p.add_argument("--max-packet-bytes", type=int, default=1024 * 1024)
    p.add_argument("--upstream", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--limit", type=int, help="Non-production sample. First N rows per split.")
    mode.add_argument("--fixture", action="store_true", help="Isolated offline synthetic test.")
    command("demo", "Complete an explicit fixture run and test its archive.")
    command("status", "Report outstanding work and expired leases.")
    p = command("register", "Coordinator only. Bind a real, separate worker session.")
    p.add_argument("--worker-id", required=True)
    p.add_argument("--session-id", required=True)
    command("claim", "Claim or recover an assignment using V2_WORKER_TOKEN.")
    for name, help_text in [
        ("save", "Submit one JSON result on stdin."),
        ("next", "Submit on stdin and atomically claim another job."),
        ("release", "Return an unfinished job."),
        ("heartbeat", "Renew an unexpired lease."),
    ]:
        p = command(name, help_text)
        p.add_argument("--job-id", type=int, required=True)
        p.add_argument("--lease-id", required=True)

    command("freeze", "Freeze complete reviews and their assignment log.")
    command("consensus", "Compute consensus from frozen submissions and show task counts.")
    p = command("simulate", "Run current RL candidates, resuming valid cached tasks.")
    p.add_argument("--upstream", type=Path)
    command("finalize", "Write verified decision tables and manifests.")
    command("replay", "Regenerate decisions in replayed/ from frozen evidence.")
    command("verify", "Recompute and compare all tables and any existing package.")
    command("export", "Verify results, export and build a versioned package.")
    command("package", "Alias for export.")
    return cli


def worker(db, args):
    cmd = args.command
    if cmd == "register":
        return {"token": queue.register(db, args.worker_id, args.session_id)}
    if cmd == "status":
        return queue.status(db)
    token = os.environ.get("V2_WORKER_TOKEN")
    require(token, "Set V2_WORKER_TOKEN for this worker")
    if cmd == "claim":
        return queue.claim(db, token)
    if cmd in ("save", "next"):
        value = json.load(sys.stdin, object_pairs_hook=unique_keys)
        claim = queue.submit(db, token, args.job_id, args.lease_id, value, next_job=cmd == "next")
        return claim if cmd == "next" else {"saved": args.job_id}
    if cmd == "heartbeat":
        return {"deadline": queue.heartbeat(db, token, args.job_id, args.lease_id)}
    queue.release(db, token, args.job_id, args.lease_id)
    return {"released": args.job_id}


def execute(args):
    path = run.path_for(args.run_id)
    cmd = args.command
    if cmd == "prepare":
        cfg = run.prepare(path, rounds=args.rounds, synthetic=args.fixture, upstream=args.upstream,
                          limit=args.limit, max_packet_bytes=args.max_packet_bytes, lease_seconds=args.lease_seconds)
        return {k: cfg[k] for k in ("run_id", "mode", "rounds", "totals", "eligible", "expected_reviews")}
    cfg = run.config_at(path)
    if cmd in ("claim", "save", "next", "release", "heartbeat", "status", "register", "demo"):
        require((path / "review.sqlite").is_file(), "Queue missing")
        with closing(queue.connect(path / "review.sqlite")) as db:
            if cmd == "demo":
                fixture.run_workers(db, cfg)
            elif cmd == "status":
                return dict(worker(db, args), mode=cfg["mode"], frozen=(path / "evidence").is_dir())
            else:
                require(not (path / "evidence").exists(), "Queue already frozen")
                return worker(db, args)

    if cmd in ("freeze", "demo"):
        n = run.freeze(path)
        if cmd == "freeze":
            return {"frozen": n}
    if cmd == "consensus":
        _, rows = run.verified_inputs(path)
        return report.stats(rows)
    if cmd in ("simulate", "demo"):
        results = run.simulate(path, getattr(args, "upstream", None))
        if cmd == "simulate":
            return {"sim_candidates": len(results), "pass": sum(r["sim_status"] == "PASS" for r in results)}
    cfg, rows, results = report.materialize(path, verify_only=cmd in ("verify", "export", "package"),
                                            replay=cmd == "replay")
    response = {"mode": cfg["mode"], "rows": len(rows), "command": cmd, "run": str(path)}
    if cmd in ("demo", "export", "package"):
        from v2 import export
        response["archive"] = str(export.export(path, cfg, rows, results))
    if cmd == "verify" and ((path / "export").exists() or any(path.glob("*.zip"))):
        from v2 import export
        export.verify(path, cfg, rows, results)
        response["archive_verified"] = True
    return response


def main():
    args = parser().parse_args()
    try:
        print(run.encode(execute(args)))
    except (ValueError, KeyError, OSError, sqlite3.Error, subprocess.SubprocessError) as error:
        sys.exit(f"{args.command}: {error}")


if __name__ == "__main__":
    main()
