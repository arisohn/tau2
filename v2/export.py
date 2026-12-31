"""Package verified V2 decisions, keeping training data separate from review evidence."""
from hashlib import sha256, file_digest
import json
from pathlib import Path
import shutil
import tempfile
import zipfile

from evidence import require
from export_selected import public_message
from simulator.apply_sync import COMMIT
import source
from v2 import report, run

NAMES = {"production": "tau2-selected-v2", "sample": "tau2-sample-v2", "fixture": "tau2-fixture-v2"}
REWARDS = "row_id reference_reward noop_reward reward_basis sync_patch_required warnings sim_evidence_sha256"


def _hashes(root):
    files = {}
    for f in sorted(root.rglob("*")):
        require(not f.is_symlink(), "Unexpected link in export")
        if f.is_file():
            files[f.relative_to(root).as_posix()] = source.fingerprint(f)
    return files


def _write_training_files(out, cfg, rows):
    selected = {"sft": [], "rl": []}
    audit = iter(rows)
    for split, accepted in selected.items():
        with (out / f"{split}.jsonl").open("wb") as stream:
            for n, raw in run.records(split, cfg):
                key = f"{split}:{n:05d}"
                row = next(audit, None)
                require(row and row["row_id"] == key and row["split"] == split and row["line"] == n
                        and sha256(raw).hexdigest() == row["row_sha256"], "Source or order mismatch: " + key)
                decision = row["decision"]
                require(decision in ("USE", "HOLD", "EXCLUDE")
                        and all(row[k + "_use"] == int(k == split and decision == "USE")
                                for k in selected), "Inconsistent decision: " + key)
                if decision != "USE":
                    continue
                require(row["semantic_status"] == "PASS" and not row["duplicate_of"],
                        "Ineligible training record: " + key)
                data = json.loads(raw)
                if split == "sft":
                    require(data["metadata"]["source_dialog_id"] == row["source_id"], "Wrong dialog")
                    cleaned = {"row_id": key, "messages": [public_message(m) for m in data["messages"]],
                               "answer": public_message(data["answer"])}
                    stream.write((run.encode(cleaned) + "\n").encode())
                else:
                    require(row["sim_status"] == "PASS" and data["id"] == row["source_id"]
                            and data["db_path"] == row["db_path"], "Invalid RL selection: " + key)
                    stream.write(raw)  # Preserve original bytes, including line endings.
                accepted.append(row)
    require(next(audit, None) is None, "Extra audit rows")
    return selected


def _indexes(directory, out, cfg, selected, results):
    report.table(out / "use.csv", report.INDEX, selected["sft"] + selected["rl"])
    require(source.fingerprint(out / "use.csv") == source.fingerprint(directory / "results/use.csv"),
            "Selection index mismatch")
    passed = [r for r in results if r["sim_status"] == "PASS"]
    for row, result in zip(selected["rl"], passed, strict=True):
        require(result["row_id"] == row["row_id"] and result["fixture"] is (cfg["mode"] == "fixture")
                and (result["reference_reward"], result["noop_reward"]) == (1, 0),
                "Invalid simulation or reward order")
    report.table(out / "rl_rewards.csv", REWARDS, passed)


def _assets(out, cfg, selected):
    fixture = cfg["mode"] == "fixture"
    paths = {row["db_path"] for row in selected["rl"]}
    (out / "tau2_rl_database").mkdir()
    if fixture:
        require(paths <= {"tau2_rl_database/demo.json"}, "Unexpected fixture path")
        run.write_json(out / "tau2_rl_database/demo.json", {"synthetic": True})
        run.write_json(out / "source.json", {"mode": "fixture", "synthetic": True})
    else:
        require(cfg["source"] == source.MANIFEST, "Changed source manifest")
        run.write_json(out / "source.json", cfg["source"])
        for name in sorted(paths):
            require(name in source.MANIFEST["files"] and Path(name).parent == Path("tau2_rl_database"),
                    "Unrecognized database")
            shutil.copyfile(source.DATA / name, out / name)
            require(source.fingerprint(out / name) == source.MANIFEST["files"][name]["sha256"],
                    "Changed database: " + name)
    for name in ("LICENSE", "original_card.md"):
        shutil.copyfile(source.ROOT / "dataset_info" / name, out / name)
    for name in ("apply_sync.py", "telecom_sync.patch"):
        shutil.copyfile(source.ROOT / "simulator" / name, out / name)
    if cfg["mode"] != "production":
        (out / "DO_NOT_TRAIN.txt").write_text(f"{cfg['mode']} only. Not for training.\n", encoding="utf8")
    (out / "NOTICE.md").write_text(f"""# τ² V2 · {cfg['mode']}

실행 {cfg['run_id']}의 선별 결과다. fixture는 합성 테스트 예시이며 sample은 제한된 부분 실행이다.
학습에는 production만 사용한다. 원본 inclusionAI/AReaL-tau2-data의 출처 및 라이선스는
source.json, original_card.md와 LICENSE를 참조한다.

SFT는 판정 라벨과 비공개 추론을 제거하고 시스템 지시를 정제했다. use.csv의 source_id로
대화를 분리하고 messages는 문맥으로만 사용하며 answer에만 학습 손실을 적용한다.

RL은 선택한 과제 원본과 참조된 DB를 보존한다. 실행 및 채점 환경에 db_path를 전달한다.
rl_rewards.csv는 rl.jsonl 순서의 검증 기록이다. 모델 입력과 학습 보상에서 제외한다.
실제 보상은 학습 중 행동으로 평가한다. 통신은 τ²-bench {COMMIT}의 별도 사본에
동기화 수정을 적용한다. sync_patch_required=1인 과제는 수정 전 평가기로 사용하지 않는다.

```bash
python apply_sync.py /path/to/tau2-bench
python apply_sync.py /path/to/tau2-bench --check
```
""", encoding="utf8")


def _zip(archive, out):
    expected = _hashes(out)
    with zipfile.ZipFile(archive, "w") as bundle:
        for name in expected:
            member = zipfile.ZipInfo(f"{archive.stem}/{name}")
            member.compress_type = zipfile.ZIP_DEFLATED
            member.external_attr = 0o100644 << 16
            with (out / name).open("rb") as src, bundle.open(member, "w") as dest:
                shutil.copyfileobj(src, dest, length=1024 * 1024)
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.namelist() == [f"{archive.stem}/{name}" for name in expected], "Zip members")
        for name, digest in expected.items():
            with bundle.open(f"{archive.stem}/{name}") as stream:
                require(file_digest(stream, "sha256").hexdigest() == digest,
                        "Packaged file mismatch: " + name)
    return expected


def _build(directory: Path, cfg, rows, results, *, publish: bool) -> Path:
    """Caller verifies the report and replays frozen evidence before invoking this."""
    require(run.config_at(directory) == cfg, "Wrong export configuration")
    if cfg["mode"] == "production":
        require(cfg["totals"] == source.EXPECTED and cfg["limit"] is None, "Partial production run")
    target = directory / "export"
    archive = directory / (NAMES[cfg["mode"]] + ".zip")
    require(all(p == archive for p in directory.glob("*.zip")), "Unexpected package in this run")
    if not publish:
        require(archive.is_file() and target.is_dir(), "Incomplete export")
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        out = Path(tmp) / "export"
        out.mkdir()
        selected = _write_training_files(out, cfg, rows)
        _indexes(directory, out, cfg, selected, results)
        _assets(out, cfg, selected)
        run.write_json(out / "manifest.json", {
            "version": 2, "mode": cfg["mode"], "run_id": cfg["run_id"], "rounds": cfg["rounds"],
            "counts": {split: len(records) for split, records in selected.items()},
            "files": _hashes(out),
            "results_sha256": source.fingerprint(directory / "results/manifest.json"),
        })
        staged = Path(tmp) / archive.name
        expected = _zip(staged, out)
        require(not target.is_symlink() and not archive.is_symlink(), "Export path is a symlink")
        if target.exists():
            require(_hashes(target) == expected, "Existing V2 export differs")
        if archive.exists():
            require(source.fingerprint(archive) == source.fingerprint(staged), "Existing V2 ZIP differs")
        if publish and not target.exists():
            out.rename(target)
        if publish and not archive.exists():
            # Install without replacing a concurrent publisher's archive.
            archive.hardlink_to(staged)
    return archive


def export(directory: Path, cfg, rows, results) -> Path:
    return _build(directory, cfg, rows, results, publish=True)


def verify(directory: Path, cfg, rows, results) -> Path:
    return _build(directory, cfg, rows, results, publish=False)
