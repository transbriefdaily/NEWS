"""預排發布「準備模式」接線測試（2026-12-29 移植自
feature/staged-publish-0700-20261227）：

update_news.py 在 import 時讀環境變數 TRANSBRIEF_DATA_DIR：
- 有設定時，NEWS_JSON_PATH／ARCHIVE_JSON_PATH／STOCKPILE_JSON_PATH
  三個資料檔路徑改指該目錄（prepare_edition.py 以此把產出導進暫存區）。
- 沒設定時，維持原本行為：public/ 有檔優先、否則 repo 根目錄。
- 一鍵停發 safeguards.kill_switch_on(ROOT_DIR) 仍看 repo 根目錄，
  不受 TRANSBRIEF_DATA_DIR 影響。

import 時機決定路徑，所以每案用子程序在暫存複本目錄裡 import，
不污染測試主程序，也不碰工作樹本身。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

PROBE = r"""
import json, os, sys
from pathlib import Path
import update_news
import safeguards

root = update_news.ROOT_DIR
result = {
    "root": str(root),
    "news": str(update_news.NEWS_JSON_PATH),
    "archive": str(update_news.ARCHIVE_JSON_PATH),
    "stockpile": str(update_news.STOCKPILE_JSON_PATH),
    "override": update_news._DATA_DIR_OVERRIDE,
    "kill_initial": safeguards.kill_switch_on(root),
}
mode = os.environ.get("PROBE_KILL_MODE", "")
if mode == "data_only":
    Path(update_news.NEWS_JSON_PATH).parent.mkdir(parents=True, exist_ok=True)
    (Path(update_news.NEWS_JSON_PATH).parent / "STOP_PUBLISH").write_text("x")
    result["kill_data_only"] = safeguards.kill_switch_on(root)
    (root / "STOP_PUBLISH").write_text("x")
    result["kill_root"] = safeguards.kill_switch_on(root)
print("PROBE_JSON:" + json.dumps(result))
"""


def run_probe(extra_env: dict[str, str] | None = None,
              public_files: bool = False) -> dict:
    """把 repo 根目錄 *.py 複製到暫存目錄，在子程序 import 後回報路徑。"""
    tmp = Path(tempfile.mkdtemp(prefix="tb_datadir_probe_"))
    try:
        moddir = tmp / "mod"
        moddir.mkdir()
        for py in REPO_ROOT.glob("*.py"):
            shutil.copy2(py, moddir / py.name)
        if public_files:
            pub = moddir / "public"
            pub.mkdir()
            for name in ("news.json", "news_archive.json", "stockpile.json"):
                (pub / name).write_text("{}", encoding="utf-8")
        env = {k: v for k, v in os.environ.items()
               if k not in ("TRANSBRIEF_DATA_DIR", "TRANSBRIEF_STOP")}
        env["PYTHONPATH"] = str(moddir)
        if extra_env:
            env.update(extra_env)
        proc = subprocess.run(
            [sys.executable, "-c", PROBE], cwd=str(moddir), env=env,
            capture_output=True, text=True, timeout=120)
        for line in proc.stdout.splitlines():
            if line.startswith("PROBE_JSON:"):
                result = json.loads(line[len("PROBE_JSON:"):])
                result["_moddir"] = str(moddir)
                return result
        raise AssertionError(
            f"探針未回報結果：rc={proc.returncode}\n"
            f"stdout={proc.stdout[-2000:]}\nstderr={proc.stderr[-2000:]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class DataDirOverrideTests(unittest.TestCase):
    def test_no_env_defaults_to_root_without_public(self):
        r = run_probe()
        root = r["_moddir"]
        self.assertEqual(r["override"], "")
        self.assertEqual(r["root"], root)
        self.assertEqual(r["news"], str(Path(root) / "news.json"))
        self.assertEqual(r["archive"], str(Path(root) / "news_archive.json"))
        self.assertEqual(r["stockpile"], str(Path(root) / "stockpile.json"))

    def test_no_env_public_dir_wins_when_files_exist(self):
        r = run_probe(public_files=True)
        pub = Path(r["_moddir"]) / "public"
        self.assertEqual(r["override"], "")
        self.assertEqual(r["news"], str(pub / "news.json"))
        self.assertEqual(r["archive"], str(pub / "news_archive.json"))
        self.assertEqual(r["stockpile"], str(pub / "stockpile.json"))

    def test_env_redirects_all_three_paths(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_probe({"TRANSBRIEF_DATA_DIR": td})
            data = Path(td)
            self.assertEqual(r["override"], td)
            self.assertEqual(r["news"], str(data / "news.json"))
            self.assertEqual(r["archive"], str(data / "news_archive.json"))
            self.assertEqual(r["stockpile"], str(data / "stockpile.json"))
            # ROOT_DIR 不跟著搬：仍是程式所在目錄。
            self.assertEqual(r["root"], r["_moddir"])

    def test_blank_env_treated_as_unset(self):
        r = run_probe({"TRANSBRIEF_DATA_DIR": "   "})
        self.assertEqual(r["override"], "")
        self.assertEqual(r["news"], str(Path(r["_moddir"]) / "news.json"))

    def test_kill_switch_still_reads_root_not_data_dir(self):
        with tempfile.TemporaryDirectory() as td:
            r = run_probe({"TRANSBRIEF_DATA_DIR": td,
                           "PROBE_KILL_MODE": "data_only"})
            self.assertFalse(r["kill_initial"])
            # STOP_PUBLISH 只放在資料目錄（暫存區）→ 不觸發停發。
            self.assertFalse(r["kill_data_only"])
            # 放到 repo 根目錄 → 觸發。
            self.assertTrue(r["kill_root"])


if __name__ == "__main__":
    unittest.main()
