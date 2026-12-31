from contextlib import closing
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from v2 import consensus, fixture, queue, report, run


def judgments(labels):
    return [dict(worker_id=f"A{i}", round=i, job_id=i, session_id=f"session-{i}",
                 label=key, hashes={"input": "example"}) for i, key in enumerate(labels, 1)]


class TestConsensus(unittest.TestCase):
    def test_all_distributions(self):
        for n in (1, 2, 3, 5):
            for votes in product("PXMU", repeat=n):
                result = consensus.consensus(judgments(votes), n, {"input": "example"})
                expected = ("PASS" if votes.count("P") == n else
                            "EXCLUDE" if votes.count("X") >= n // 2 + 1 else "HOLD")
                self.assertEqual(expected, result["semantic_status"], votes)
                self.assertEqual(max(votes.count(k) for k in "PXMU") / n, result["agreement_ratio"])

    def test_wrong_inputs_or_duplicate_judges(self):
        for field in ("worker_id", "session_id", "job_id", "round", "hashes"):
            records = judgments("PPP")
            records[1][field] = {} if field == "hashes" else records[0][field]
            self.assertEqual("INCOMPLETE", consensus.consensus(records, 3, {"input": "example"})["semantic_status"])

    def test_static_precedence_and_duplicates(self):
        rows = [dict(split="sft", row_id=f"sft:{i:05}", line=i,
                     input_sha256="same", target_sha256="match",
                     semantic_status="PASS", checks={"v1": [code], "format_fit": ["E_NO_RL_TASK"]})
                for i, code in enumerate(["E_POLICY", "R_ORDER", "W_APPROVAL", "W_OTHER"], 1)]
        consensus.fuse(rows)
        self.assertEqual([r["decision"] for r in rows], ["EXCLUDE", "EXCLUDE", "USE", "EXCLUDE"])
        self.assertEqual(rows[0]["duplicate_of"], "sft:00003")
        self.assertEqual(rows[2]["warnings"], ["W_APPROVAL"])

    def test_label_eligibility(self):
        raw = next(fixture.rows("sft"))
        del raw["metadata"]["reward"]
        result = run.inspect_row("sft", 1, json.dumps(raw).encode(), raw, True)
        self.assertEqual(["E_LABEL_SCHEMA"], result["checks"]["sft_labels"])


class TestPipeline(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "demo"
        self.cfg = run.prepare(self.path, synthetic=True)
        self.db = queue.connect(self.path / "review.sqlite")
        self.addCleanup(self.db.close)

    def complete(self):
        fixture.run_workers(self.db, self.cfg)
        self.assertEqual(run.freeze(self.path), 15)
        run.simulate(self.path, None)
        return report.materialize(self.path)

    def test_real_and_fixture_cannot_mix(self):
        with self.assertRaises(ValueError):
            fixture.run_workers(self.db, dict(self.cfg, mode="production"))
        run.write_json(self.path / "config.json", dict(self.cfg, mode="production"))
        with self.assertRaises(ValueError):
            run.freeze(self.path)

    def test_incomplete_and_stale_data(self):
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            run.freeze(self.path)
        with self.assertRaises(ValueError):
            run.prepare(self.path, synthetic=True)
        self.assertFalse((self.path / "evidence").exists())
        self.assertFalse((self.path / "results").exists())
        (self.path / "static.jsonl").write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Static findings"):
            run.freeze(self.path)

    def test_corrupted_assignment_log_not_published(self):
        fixture.run_workers(self.db, self.cfg)
        with self.db:
            self.db.execute("DELETE FROM events WHERE event='save' AND job_id=1")
        with self.assertRaisesRegex(ValueError, "assignment"):
            run.freeze(self.path)
        self.assertFalse((self.path / "evidence").exists())

    def test_coverage_and_offline_replay(self):
        cfg, rows, results = self.complete()
        self.assertEqual(cfg["eligible"], {"sft": 3, "rl": 2})
        self.assertEqual(rows[3]["semantic_status"], "NOT_ELIGIBLE")
        self.assertEqual([r["decision"] for r in rows], ["USE","HOLD","EXCLUDE","EXCLUDE","USE","EXCLUDE"])
        self.assertEqual(len(results), 2)
        self.db.close()
        (self.path / "review.sqlite").unlink()
        with patch.object(queue, "connect", side_effect=AssertionError):
            report.materialize(self.path, replay=True)
            report.materialize(self.path, verify_only=True)
        self.assertEqual(run.hashes((self.path / "replayed").iterdir()),
                         run.hashes((self.path / "results").iterdir()))
        (self.path / "results/use.csv").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Results differ"):
            report.materialize(self.path, verify_only=True)

    def test_review_tamper(self):
        self.complete()
        with (self.path / "evidence/reviews.jsonl").open("ab") as out:
            out.write(b"{}\n")
        with self.assertRaisesRegex(ValueError, "Frozen evidence"):
            run.replay(self.path)

    def test_input_limit_fails_closed(self):
        target = self.path.parent / "too-small"
        with self.assertRaisesRegex(ValueError, "limit"):
            run.prepare(target, synthetic=True, max_packet_bytes=32)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
