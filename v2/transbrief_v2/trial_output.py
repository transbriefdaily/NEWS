"""試跑紀錄檔產出：寫入 trial-output/ 供 artifact 上傳。

simulate：用 preview bundle 跑模擬檢查，產出紀錄與草稿佔位說明，
明確標 simulated，不計入正式九版。
trial：只寫版次紀錄骨架，檢查結果預設未確認（False），
真實來源/Gemini 接線後由後續步驟填入，不假裝通過。
"""
from __future__ import annotations
import argparse, json
from pathlib import Path
from .parallel_trial import REQUIRED_CHECKS, simulate_one_edition

def write_trial_output(out_dir, edition_id, mode, bundle=None):
    if mode not in ("simulate", "trial"):
        raise ValueError(f"unknown mode: {mode}")
    out = Path(out_dir); (out / "drafts").mkdir(parents=True, exist_ok=True)
    if mode == "simulate":
        result = simulate_one_edition(bundle or {})
        record = {"editionId": edition_id, "mode": mode, "simulated": True,
                  "countsTowardTrial": False, "checks": result["checks"],
                  "passed": result["passed"], "note": result["note"]}
    else:
        record = {"editionId": edition_id, "mode": mode, "simulated": False,
                  "countsTowardTrial": True,
                  "checks": {c: False for c in REQUIRED_CHECKS},
                  "passed": False,
                  "note": "正式試跑紀錄骨架：真實來源/Gemini 接線後填入檢查結果，未確認不假裝通過"}
    (out / "trial-record.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "checks.json").write_text(
        json.dumps(record["checks"], ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "drafts" / "README.md").write_text(
        f"# 試跑草稿 {edition_id}（{mode}）\n\n社群/電子報/短片草稿接線後寫入此目錄；"
        "目前僅紀錄骨架，不發布。\n", encoding="utf-8")
    (out / "summary.md").write_text(
        f"# 試跑紀錄 {edition_id}\n\n- mode: {mode}\n- simulated: {record['simulated']}\n"
        f"- passed: {record['passed']}\n- note: {record['note']}\n", encoding="utf-8")
    return record

def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--edition-id", required=True)
    p.add_argument("--mode", choices=("simulate", "trial"), default="simulate")
    p.add_argument("--out", default="trial-output")
    p.add_argument("--bundle", default="v2/examples/preview-bundle.json")
    a = p.parse_args(argv)
    bundle = None
    if a.mode == "simulate" and Path(a.bundle).exists():
        bundle = json.loads(Path(a.bundle).read_text(encoding="utf-8"))
    rec = write_trial_output(a.out, a.edition_id, a.mode, bundle)
    print(json.dumps(rec, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
