"""Synthetic worker submissions. These are not audit evidence."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch

from v2 import queue


def sample(split="sft"):
    return dict(split=split, hashes={"input": "test"}, tools=["lookup"],
                policy="Check the account.\nAsk before payment.", context={"history": []})


def review(job, **overrides):
    result = dict(row_id=job["row_id"], label="P", issue_categories=[],
                  policy_references=[], evidence="Lookup matches the requested account")
    return result | overrides


def save(db, token, job, *, next_job=False, **overrides):
    return queue.submit(db, token, job["job_id"], job["lease_id"], review(job, **overrides),
                        next_job=next_job)


class TestReviewQueue(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "test.db"
        self.db = queue.connect(self.path)
        self.addCleanup(self.db.close)
        queue.init(self.db, rounds=3, lease_seconds=90)
        self.tokens = [queue.register(self.db, f"A{i}", f"session-{i}") for i in range(6)]

    def add(self, n):
        with self.db:
            queue.add(self.db, f"sft:{n:05}", sample(), dialog_id="dialog", turn=n)

    def test_registration_and_integrity(self):
        db = self.db
        with self.assertRaises(ValueError):
            queue.register(db, "other name", "session-0")
        with self.assertRaises(ValueError):
            queue.register(db, "A0", "other session")
        with self.assertRaises(ValueError):
            queue.claim(db, "A0")
        self.add(1)
        self.add(1)
        self.assertEqual(queue.status(db)["total"], 3)
        with self.assertRaises(ValueError):
            queue.init(db, 5)
        with self.assertRaises(ValueError):
            queue.add(db, "sft:00001", sample() | {"policy": "changed"}, "dialog", 1)
        with db:
            db.execute("UPDATE packets SET digest='changed'")
        with self.assertRaises(ValueError):
            queue.claim(db, self.tokens[0])
        self.assertEqual(queue.status(db)["running"], 0)

    def test_unique_concurrent_claims_and_resume(self):
        self.add(1)
        barrier = Barrier(len(self.tokens))

        def run(token):
            with closing(queue.connect(self.path)) as db:
                barrier.wait()
                return queue.claim(db, token)

        with ThreadPoolExecutor(len(self.tokens)) as pool:
            claims = list(zip(self.tokens, pool.map(run, self.tokens)))
        self.assertEqual(queue.status(self.db)["running"], 3)
        self.assertEqual(len({job["job_id"] for _, job in claims if job}), 3)
        for token, job in claims:
            if job:
                with closing(queue.connect(self.path)) as resumed:
                    self.assertEqual(queue.claim(resumed, token), job)
                    self.assertNotIn("worker_id", job)
                    self.assertNotIn("round", job)
                    self.assertNotIn("result", job)
                    save(resumed, token, job)
                    with self.assertRaises(ValueError):
                        save(resumed, token, job)
        rows = list(queue.records(self.db))
        self.assertEqual(len({r["session_id"] for r in rows}), 3)
        self.assertEqual([r["round"] for r in rows], [1, 2, 3])
        self.assertTrue(all(r["hashes"] == sample()["hashes"] for r in rows))
        self.assertEqual(queue.status(self.db)["done"], 3)
        with self.db:
            self.db.execute("UPDATE jobs SET result=replace(result,'Lookup','Corrupted')")
        with self.assertRaises(ValueError):
            list(queue.records(self.db))

    def test_no_duplicate_reviewer_even_after_next(self):
        self.add(2)
        self.add(1)
        db, token = self.db, self.tokens[0]
        job = queue.claim(db, token)
        self.assertEqual(job["row_id"], "sft:00001")
        later = save(db, token, job, next_job=True)
        self.assertEqual(later["row_id"], "sft:00002")
        self.assertIsNone(save(db, token, later, next_job=True))
        self.assertIsNone(queue.claim(db, token))
        self.assertEqual(queue.status(db)["pending"], 4)

    def test_future_context_even_after_release(self):
        self.add(1)
        self.add(2)
        db = self.db
        prior, *rest = [queue.claim(db, t) for t in self.tokens[:3]]
        future = queue.claim(db, self.tokens[3])
        self.assertEqual(future["row_id"], "sft:00002")
        queue.release(db, self.tokens[0], prior["job_id"], prior["lease_id"])
        queue.release(db, self.tokens[3], future["job_id"], future["lease_id"])
        self.assertEqual(queue.claim(db, self.tokens[3])["row_id"], "sft:00002")

    def test_expiry_renewal_and_stale_writes(self):
        self.add(1)
        db = self.db
        a, b = self.tokens[:2]
        with patch("v2.queue.time.time", return_value=1000):
            old = queue.claim(db, a)
            self.assertEqual(old["deadline"], 1090)
            with self.assertRaises(ValueError):
                save(db, b, old)
        with patch("v2.queue.time.time", return_value=1060):
            deadline = queue.heartbeat(db, a, old["job_id"], old["lease_id"])
            self.assertEqual(deadline, 1150)
        with patch("v2.queue.time.time", return_value=1150):
            self.assertEqual(queue.status(db)["expired"], 1)
            with self.assertRaises(ValueError):
                save(db, a, old)
            new = queue.claim(db, b)
            self.assertEqual(old["job_id"], new["job_id"])
            self.assertNotEqual(old["lease_id"], new["lease_id"])
            with self.assertRaises(ValueError):
                save(db, a, old)
            queue.release(db, b, new["job_id"], new["lease_id"])
            again = queue.claim(db, b)
            with self.assertRaises(ValueError):
                save(db, b, new)
            save(db, b, again)
        self.assertEqual([ev["event"] for ev in queue.log(db)],
                         ["claim", "heartbeat", "expire", "claim", "release", "claim", "save"])

    def test_submission_contract_and_policy_evidence(self):
        self.add(1)
        db, token = self.db, self.tokens[0]
        job = queue.claim(db, token)
        for attrs in [dict(label="INVALID"), dict(row_id="other"), dict(evidence=" "),
                      dict(label="M"), dict(issue_categories=["S01"]),
                      dict(label="X", issue_categories=["R01"]),
                      dict(label="X", issue_categories=["S09"]), dict(worker_id="other"),
                      dict(policy_references=[dict(location="L3", quote="Ask")]),
                      dict(policy_references=[dict(location="L1", quote="Ask")]),
                      dict(policy_references=[dict(location="L2", quote="Invented")])]:
            with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                save(db, token, job, **attrs)
        self.assertEqual(queue.status(db)["done"], 0)
        save(db, token, job, label="M", issue_categories=["S09"],
             evidence="Attempted charge without asking",
             policy_references=[dict(location="L2", quote="Ask before payment.")])
        self.assertEqual(list(queue.records(db))[0]["label"], "M")
        with self.assertRaises(ValueError):
            queue.validate("rl:01", sample("rl"),
                           review({"row_id": "rl:01"}, label="X", issue_categories=["R11"]))
