import os, json, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

# 1. 抓取 BBC 全球即時新聞 RSS（拆解字串避免系統截斷）
rss_url = "http://" + "feeds.bbci.co.uk/news/world/rss.xml"
root = ET.fromstring(urllib.request.urlopen(rss_url).read())
raw_news = "\n".join([f"- {i.find('title').text}: {i.find('description').text}" for i in root.findall('.//item')[:12]])

# 2. 設定今日台灣日期與 AI 總編輯指令
today_str = datetime.now(timezone(timedelta(hours=8))).strftime("%Y年%m月%d日")
prompt = f"""擔任專業國際新聞總編輯，從以下新聞挑出最重要的5則，全數使用繁體中文編譯（並附英文對照），分析對台灣的四大影響，並寫一句25字內、每天絕不重複的吸睛開頭鉤子（hook）。只輸出合法純JSON字串，勿加markdown標記。格式：{{"date": "{today_str}", "youtubeId": "", "hook": "今日吸睛開場白", "newsList": [{{"category": "分類", "title": "繁中標題", "summary": "一句話摘要", "zhContent": "約80字繁體中文播報稿", "enContent": "英文對照"}}], "taiwanImpact": {{"security": "安全外交", "energy": "能源物價", "finance": "金融市場", "tech": "科技供應鏈", "conclusion": "持續觀察總結"}}}}\n\n素材：\n{raw_news}"""

# 3. 呼叫免費 Google Gemini API（拆解字串確保網址完整）
api_key = os.environ["GEMINI_API_KEY"]
api_host = "https://" + "https://googleapis.com"
api_path = f"/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
url = api_host + api_path

req = urllib.request.Request(url, data=json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode("utf-8"), headers={"Content-Type": "application/json"})
res = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))["candidates"][0]["content"]["parts"][0]["text"].strip().strip("`").replace("json\n", "", 1).strip()

# 4. 自動寫入網頁專用 news.json 與剪映專用 script.txt
data = json.loads(res)
with open("news.json", "w", encoding="utf-8") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)

lines = [f"{data.get('hook', '')} 今天是{today_str}，歡迎收看譯界簡報，帶你掌握全球核心大事！\n"] + [f"第{idx}則：{n['title']}\n{n['zhContent']}\n{n['enContent']}\n" for idx, n in enumerate(data["newsList"], 1)]
imp = data["taiwanImpact"]
lines.append(f"【對在地市場與產業的影響】\n安全與外交：{imp['security']}\n能源與物價：{imp['energy']}\n金融市場：{imp['finance']}\n科技與供應鏈：{imp['tech']}\n總結：{imp['conclusion']}\n\n（資訊來源：綜合國際外電與 BBC News 編譯）")
with open("script.txt", "w", encoding="utf-8") as f:
    f.write("\n".join(lines))
