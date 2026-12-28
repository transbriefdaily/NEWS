"""Workflow 參照完整性檢查（2026-12-27 新增）。

教訓：預排發布的兩個 workflow 先上了 main，但它們呼叫的 prepare_edition.py、
switch_edition.py 只在開發分支、從未進 main——workflow 先到、主程式沒到，
排程一跑就會死在找不到檔案。全環境檢查原本只驗 YAML 能解析、內嵌 Python
能編譯，沒有驗「workflow 呼叫的檔案是否真的存在於它 checkout 的分支」。

本測試只抽 run 步驟裡「被執行／被讀入」位置的檔案：python／node／bash 呼叫
的腳本、py_compile 與 json.tool 的對象、腳本的檔案參數、npm 隱含的
package.json。git add 的產出檔、步驟名稱與註解裡的文字不算參照。
checkout 釘在其他分支的 workflow（如 v2 試跑，釘在
feature/rebuild-v2-data-core-20261225）其參照要在該分支的樹上驗，
本測試只確認釘版宣告與模組參照還在，不在本樹誤判。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

# checkout 釘在其他分支的 workflow：{檔名: (釘住的分支, 應存在的參照文字)}
PINNED_CHECKOUT = {
    "transbrief-v2-parallel-trial.yml": (
        "feature/rebuild-v2-data-core-20261225",
        ("v2/tests", "transbrief_v2.real_trial", "transbrief_v2.trial_output"),
    ),
}

_FILE_TOKEN = r"((?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.(?:py|sh|js|json))"
_ENV_PREFIX = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)+")


def _run_block_lines(text: str) -> list[str]:
    """取出所有 run: 步驟的命令列（含 block scalar 的每一行）。"""
    lines = text.splitlines()
    commands: list[str] = []
    i = 0
    while i < len(lines):
        match = re.match(r"^\s*(?:-\s+)?run:\s*(.*)$", lines[i])
        if not match:
            i += 1
            continue
        rest = match.group(1).strip()
        if rest and rest not in ("|", ">", "|-", ">-", "|+", ">+"):
            commands.append(rest)
            i += 1
            continue
        i += 1
        block_indent: int | None = None
        while i < len(lines):
            line = lines[i]
            if line.strip():
                cur = len(line) - len(line.lstrip())
                if block_indent is None:
                    block_indent = cur
                if cur < block_indent:
                    break
                commands.append(line.strip())
            i += 1
    return commands


def extract_references(workflow_text: str) -> list[str]:
    """抽出 workflow 真正呼叫／讀入的 repo 檔案（去重、排序）。"""
    refs: set[str] = set()
    for command in _run_block_lines(workflow_text):
        command = _ENV_PREFIX.sub("", command)
        tokens = command.split()
        if not tokens:
            continue
        head = tokens[0]
        if head in ("python", "python3"):
            body = tokens[1:]
            if body[:1] == ["-m"] and len(body) >= 2:
                module = body[1]
                if module == "py_compile":
                    refs.update(t for t in body[2:] if t.endswith(".py"))
                elif module == "json.tool":
                    refs.update(t for t in body[2:] if t.endswith(".json"))
                # 其他 -m 模組（pip、unittest 等）不是 repo 檔案參照
                continue
            for token in body:
                if token.startswith("-"):
                    continue
                match = re.fullmatch(_FILE_TOKEN, token)
                if match:
                    refs.add(match.group(1))
        elif head in ("bash", "sh"):
            for token in tokens[1:]:
                if token.endswith(".sh"):
                    refs.add(token)
                    break
        elif head == "node":
            for token in tokens[1:]:
                if token.endswith(".js"):
                    refs.add(token)
                    break
        elif head == "npm":
            refs.add("package.json")
    return sorted(refs)


def workflow_references() -> dict[str, list[str]]:
    result = {}
    for path in sorted(WORKFLOWS_DIR.glob("*.yml")):
        result[path.name] = extract_references(path.read_text(encoding="utf-8"))
    return result


def missing_references(root: Path | None = None) -> list[tuple[str, str]]:
    """回傳 [(workflow 檔名, 缺失的參照路徑)]；釘版 workflow 不在本樹驗。"""
    root = root or REPO_ROOT
    missing = []
    for name, refs in workflow_references().items():
        if name in PINNED_CHECKOUT:
            continue
        for ref in refs:
            if not (root / ref).exists():
                missing.append((name, ref))
    return missing


class WorkflowReferenceTests(unittest.TestCase):
    def test_workflows_yield_references(self):
        """防假綠：本樹 workflow 都要抽到參照，總數不得低於下限。"""
        refs = workflow_references()
        self.assertTrue(refs, "沒有找到任何 workflow 檔案")
        total = 0
        for name, items in refs.items():
            if name in PINNED_CHECKOUT:
                continue
            self.assertTrue(items, f"{name} 抽不到任何檔案參照，抽取器可能壞了")
            total += len(items)
        self.assertGreaterEqual(total, 10, f"參照總數異常偏低：{total}")

    def test_referenced_files_exist(self):
        """workflow 呼叫的每個檔案，都必須存在於它 checkout 的這棵樹。"""
        missing = missing_references()
        self.assertEqual(
            missing,
            [],
            "workflow 參照了不存在的檔案（workflow 先到、主程式沒到）："
            + "; ".join(f"{name} -> {ref}" for name, ref in missing),
        )

    def test_pinned_checkout_is_explicit(self):
        """釘版 workflow 的釘版宣告與模組參照必須還在（完整性在該分支驗）。"""
        for name, (branch, needles) in PINNED_CHECKOUT.items():
            path = WORKFLOWS_DIR / name
            self.assertTrue(path.exists(), f"釘版 workflow 不見了：{name}")
            text = path.read_text(encoding="utf-8")
            self.assertIn(f"ref: {branch}", text, f"{name} 的 checkout 釘版宣告遺失")
            for needle in needles:
                self.assertIn(needle, text, f"{name} 的參照遺失：{needle}")

    def test_extractor_flags_missing_file(self):
        """自證：呼叫不存在腳本的 workflow 必須被抓到。"""
        fake = "      - run: python3 definitely_missing_file_12345.py\n"
        refs = extract_references(fake)
        self.assertIn("definitely_missing_file_12345.py", refs)
        self.assertFalse((REPO_ROOT / "definitely_missing_file_12345.py").exists())

    def test_extractor_ignores_prose_and_outputs(self):
        """自證：步驟名稱、git add 產出、${{ }} 表達式不算參照。"""
        fake = (
            "      - name: 設定 Node.js\n"
            "        run: |\n"
            "          git add news.json stockpile.json || true\n"
            "          echo \"${{ github.sha }}\"\n"
        )
        self.assertEqual(extract_references(fake), [])


if __name__ == "__main__":
    unittest.main()
