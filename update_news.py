import os
import json
import urllib.request
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

# 1. 抓取 BBC 全球即時新聞 RSS
rss_host = "feeds." + "bbci.co.uk"
rss_url = "https://" + rss_host + "/news/world/rss.xml"
req_rss = urllib.request.Request(rss_url, headers={'User-Agent': 'Mozilla/5.0'})
with urllib.request.urlopen(req_rss, timeout=15) as rss_res:
    root = ET.fromstring(rss_res.read())

items = root.findall('.//item')[:12]
raw_news_list = []
for item in items:
    title_el = item.find('title')
    desc_el = item.find('description')
    if title_el is not None and desc_el is not None:
        raw_news_list.append(f"- {title_el.text}: {desc_el.text}")
raw_news = "\n".join(raw_news_list)

# 2. 設定台灣時間與 Gemini 提示詞
tw_tz = timezone(timedelta(hours=8))
today_str = datetime.now(tw_tz).strftime("%Y年%m月%d日")

prompt = f"""擔任專業國際新聞總編輯，從以下新聞挑出最重要的5則（請自動合併重複主題，避免同一事件出現兩次），全數使用繁體中文編譯（並附英文對照），分析對台灣的四大影響，並寫一句25字內、每天絕不重複的吸睛開頭鉤子（hook）。

格式必須完全符合以下 JSON 結構：
{{"date": "{today_str}", "youtubeId": "", "hook": "今日吸睛開場白", "newsList": [{{"category": "分類", "title": "繁中標題", "summary": "一句話摘要", "zhContent": "約80字繁體中文播報稿", "enContent": "英文對照"}}], "taiwanImpact": {{"security": "安全外交", "energy": "能源物價", "finance": "金融市場", "tech": "科技供應鏈", "conclusion": "持續觀察總結"}}}}

素材：
{raw_news}"""

# 3. 讀取 GitHub Secret 金鑰並呼叫最新 Gemini 3.5 模型
api_key = os.environ.get("GEMINI_API_KEY", "").strip()
if not api_key:
    raise ValueError("錯誤：找不到環境變數 GEMINI_API_KEY，請確認 GitHub Secrets 設定。")

api_domain = "generativelanguage" + ".googleapis.com"
api_path = "/v1beta/models/gemini-3.5-flash-lite:generateContent?key="
url = "https://" + api_domain + api_path + api_key

payload = {
    "contents": [{"parts": [{"text": prompt}]}],
    "generationConfig": {
        "responseMimeType": "application/json"
    }
}

data_payload = json.dumps(payload).encode("utf-8")
req_ai = urllib.request.Request(url, data=data_payload, headers={"Content-Type": "application/json"})

try:
    with urllib.request.urlopen(req_ai, timeout=30) as response:
        res_json = json.loads(response.read().decode("utf-8"))
        candidates_list = res_json["candidates"]
        first_candidate = candidates_list[0]
        parts_list = first_candidate["content"]["parts"]
        first_part = parts_list[0]
        res_text = first_part["text"].strip()
except urllib.error.HTTPError as e:
    error_detail = e.read().decode("utf-8")
    raise RuntimeError(f"Gemini API 連線失敗 (狀態碼 {e.code})：{error_detail}")

# 4. 解析 JSON 並寫入 news.json 與 script.txt
if res_text.startswith("```"):
    res_text = res_text.strip("`").replace("json\n", "", 1).strip()

parsed_data = json.loads(res_text)

with open("news.json", "w", encoding="utf-8") as f:
    json.dump(parsed_data, f, ensure_ascii=False, indent=2)

lines = [
    f"{parsed_data.get('hook', '')} 今天是{today_str}，歡迎收看譯界簡報，帶你掌握全球核心大事！\n"
]
for idx, n in enumerate(parsed_data.get("newsList") or [], 1):
    lines.append(f"第{idx}則：{n['title']}\n{n['zhContent']}\n{n['enContent']}\n")

imp = parsed_data.get("taiwanImpact", {})
lines.append(
    f"【對在地市場與產業的影響】\n"
    f"安全與外交：{imp.get('security', '')}\n"
    f"能源與物價：{imp.get('energy', '')}\n"
    f"金融市場：{imp.get('finance', '')}\n"
    f"科技與供應鏈：{imp.get('tech', '')}\n"
    f"總結：{imp.get('conclusion', '')}\n\n"
    f"（資訊來源：綜合國際外電與 BBC News 編譯）"
)

with open("script.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(lines))

print(f"成功生成 {today_str} 的 news.json 與 script.txt！")



