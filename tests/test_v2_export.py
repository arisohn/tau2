"""Offline export tests. No model or simulator checkout required."""
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from v2 import export, fixture, queue, report, run


class TestV2Export(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "demo"
        cfg = run.prepare(self.path, synthetic=True)
        with closing(queue.connect(self.path / "review.sqlite")) as db:
            fixture.run_workers(db, cfg)
        run.freeze(self.path)
        run.simulate(self.path, None)
        self.cfg, self.rows, self.sim = report.materialize(self.path)
        self.out = self.path / "export"

    def package(self):
        return export.export(self.path, self.cfg, self.rows, self.sim)

    def test_offline_export_order_and_manifest(self):
        archive = self.package()
        self.assertEqual(archive.name, "tau2-fixture-v2.zip")
        self.assertEqual(archive, export.verify(self.path, self.cfg, self.rows, self.sim))
        self.assertTrue((self.out / "DO_NOT_TRAIN.txt").is_file())
        manifest = run.read_json(self.out / "manifest.json")
        self.assertEqual(manifest["mode"], "fixture")
        self.assertEqual(manifest["counts"], {"rl": 1, "sft": 1})
        with ZipFile(archive) as z:
            self.assertEqual(len(z.namelist()), len(manifest["files"]) + 1)
            for name, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256(z.read(f"{archive.stem}/{name}")).hexdigest(), digest)
        self.assertEqual((self.out / "use.csv").read_bytes(), (self.path / "results/use.csv").read_bytes())
        sft, = run.lines(self.out / "sft.jsonl")
        self.assertEqual(set(sft), {"row_id", "messages", "answer"})
        self.assertEqual(sft["row_id"], "sft:00001")
        self.assertNotIn("thinking", sft["answer"])
        with (self.out / "rl_rewards.csv").open(newline="") as stream:
            reward, = csv.DictReader(stream)
        self.assertEqual(reward["row_id"], "rl:00001")
        _, first = next(run.records("rl", self.cfg))
        self.assertEqual((self.out / "rl.jsonl").read_bytes(), first)
        self.assertTrue((self.out / json.loads(first)["db_path"]).is_file())
        self.assertEqual(self.package(), archive)

    def test_mismatched_reward_blocks_publication(self):
        self.sim[0]["noop_reward"] = 1
        with self.assertRaises(ValueError):
            self.package()
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.path.glob("*.zip")))

    def test_reordered_use_index_blocks_publication(self):
        path = self.path / "results/use.csv"
        header, first, second = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(header + second + first)
        with self.assertRaises(ValueError):
            self.package()
        self.assertFalse(self.out.exists())
        self.assertFalse(list(self.path.glob("*.zip")))

    def test_detects_changed_files_and_does_not_overwrite(self):
        archive = self.package()
        (self.out / "sft.jsonl").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            self.package()
        self.assertEqual((self.out / "sft.jsonl").read_bytes(), b"changed")
        with ZipFile(archive) as z:
            (self.out / "sft.jsonl").write_bytes(z.read(f"{archive.stem}/sft.jsonl"))
        archive.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            export.verify(self.path, self.cfg, self.rows, self.sim)
        self.assertEqual(archive.read_bytes(), b"changed")
        archive.unlink()
        with self.assertRaises(ValueError):
            export.verify(self.path, self.cfg, self.rows, self.sim)
        self.assertFalse(archive.exists())
