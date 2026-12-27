#!/usr/bin/env python3
"""一次性探針：用 GEMINI_API_KEY 列出可用模型，並對候選清單逐一做最小真呼叫。

只印模型名與 HTTP 狀態，絕不印 key。每個候選最多呼叫一次，prompt 極短。
"""
import json
import os
import sys
import urllib.request
import urllib.error

BASE = "https://generativelanguage.googleapis.com/v1beta"
CANDIDATES = [
    "gemini-2.5-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-4-hydrogen",
    "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite-preview",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
    "gemini-3-flash-preview",
]


def call(method, url, key, body=None):
    req = urllib.request.Request(url, method=method)
    req.add_header("x-goog-api-key", key)
    data = None
    if body is not None:
        req.add_header("Content-Type", "application/json")
        data = json.dumps(body).encode("utf-8")
    try:
        with urllib.request.urlopen(req, data=data, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8"))
        except Exception:
            payload = {}
        return e.code, payload


def main():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("PROBE-ERROR: GEMINI_API_KEY 未設定")
        return 1
    status, payload = call("GET", f"{BASE}/models", key)
    print(f"ListModels HTTP {status}")
    names = []
    if status == 200:
        names = [m.get("name", "").removeprefix("models/")
                 for m in payload.get("models", [])]
        print(f"可用模型共 {len(names)} 個：")
        for n in sorted(names):
            print(f"  - {n}")
    print("--- 候選逐一真呼叫（generateContent，極短 prompt） ---")
    body = {
        "contents": [{"parts": [{"text": "Reply with exactly: OK"}]}],
        "generationConfig": {"maxOutputTokens": 16},
    }
    first_ok = ""
    for model in CANDIDATES:
        listed = "在清單內" if model in names else "不在清單內"
        code, resp = call("POST", f"{BASE}/models/{model}:generateContent", key, body)
        detail = ""
        if code == 200:
            try:
                detail = resp["candidates"][0]["content"]["parts"][0]["text"].strip()[:40]
            except Exception:
                detail = "(200 但回應結構不同)"
            if not first_ok:
                first_ok = model
        else:
            try:
                detail = str(resp["error"]["status"])[:60]
            except Exception:
                detail = "(無錯誤細節)"
        print(f"{model}: HTTP {code}（{listed}）{detail}")
    print(f"PROBE-RESULT: 第一個驗通的候選 = {first_ok or '（無）'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
