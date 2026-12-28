"""workflow 內嵌 Python heredoc 語法檢查。

背景（2026-12-27）：transbrief-scheduled-news-update.yml 的「補跑防重複檢查」
步驟把一段 Python 用 heredoc（python3 - <<'PY' ... PY）寫在 YAML 裡。
這段程式不是獨立 .py 檔，離線測試套件從來沒執行到它，一天之內壞了兩次
（中午 heredoc 內容損壞、晚上 print 行縮排錯誤 IndentationError），
都是等真的出刊才爆。

本測試把 .github/workflows/*.yml 裡所有 python heredoc 抽出來逐段 compile，
壞語法在離線測試階段就擋下，不再等出刊。
"""

import re
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"

# python3 - <<'PY' / python - <<PY / python3 - <<- "EOF" 等寫法
_HEREDOC_START = re.compile(
    r"""python[0-9.]*\s+(?:-\w+\s+)*-\s*<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?"""
)


def extract_python_heredocs(text):
    """回傳 [(起始行號, 去縮排後的 Python 原始碼), ...]（行號為 1 起算）。"""
    lines = text.splitlines()
    found = []
    i = 0
    while i < len(lines):
        match = _HEREDOC_START.search(lines[i])
        if not match:
            i += 1
            continue
        delimiter = match.group(1)
        start_line = i + 1  # heredoc 指令所在行（1 起算）
        body = []
        i += 1
        while i < len(lines) and lines[i].strip() != delimiter:
            body.append(lines[i])
            i += 1
        # i 停在結尾 delimiter 行（或檔案結尾）；下一輪從它之後繼續找
        found.append((start_line, textwrap.dedent("\n".join(body))))
        i += 1
    return found


def iter_workflow_heredocs(workflow_dir=WORKFLOW_DIR):
    """逐一產生 (workflow 檔名, 起始行號, 原始碼)。"""
    for path in sorted(Path(workflow_dir).glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        for start_line, source in extract_python_heredocs(text):
            yield path.name, start_line, source


class WorkflowEmbeddedPythonTests(unittest.TestCase):
    def test_workflows_contain_embedded_python(self):
        # 防假綠：抽取器若因格式變動而什麼都沒抽到，本測試要先紅，
        # 不能讓「沒東西可驗」冒充「全部合格」。
        heredocs = list(iter_workflow_heredocs())
        self.assertTrue(
            heredocs,
            ".github/workflows/*.yml 裡沒有抽到任何 python heredoc，"
            "抽取器可能失效，請先檢查抽取規則",
        )

    def test_embedded_python_compiles(self):
        errors = []
        for name, start_line, source in iter_workflow_heredocs():
            try:
                compile(source, f"{name}:heredoc@{start_line}", "exec")
            except SyntaxError as exc:
                errors.append(
                    f"{name} 第 {start_line} 行起的 heredoc："
                    f"{exc.msg}（段內第 {exc.lineno} 行）"
                )
        self.assertEqual(errors, [], "workflow 內嵌 Python 語法錯誤：\n" + "\n".join(errors))

    def test_extractor_flags_broken_python(self):
        # 檢查器本身的自證：故意寫壞的 heredoc 必須被 compile 擋下。
        broken = (
            "run: |\n"
            "  python3 - <<'PY'\n"
            "  if True:\n"
            "      print('ok')\n"
            "     print('bad indent')\n"
            "  PY\n"
        )
        heredocs = extract_python_heredocs(broken)
        self.assertEqual(len(heredocs), 1)
        with self.assertRaises(SyntaxError):
            compile(heredocs[0][1], "broken.yml:heredoc@2", "exec")

    def test_extractor_ignores_non_python_heredoc(self):
        text = (
            "run: |\n"
            "  cat <<'EOF'\n"
            "  not python at all {{{\n"
            "  EOF\n"
        )
        self.assertEqual(extract_python_heredocs(text), [])


if __name__ == "__main__":
    unittest.main()
