// TransBrief v2 Cloudflare Cron 觸發器範本（階段 4 設計稿）
 // 只敲門、不跑重工作：準時呼叫 GitHub workflow_dispatch，補 GitHub 排程延遲。
 // 未註冊、未設定；接正式排程前需使用者批准。Token 只放 Cloudflare Secret，不進 repo。
 // 免費護欄：Workers Free 每帳號 5 個 Cron Triggers；本設計只用 1 個（每 5 分鐘檢查是否到版次時間），
 // 每日敲門最多 3 次，遠低於免費額度；超額就降級只靠 GitHub 排程，不自動升級付費。

const SLOTS_TAIPEI = ["06:15", "11:15", "17:15"];

function taipeiNow(date = new Date()) {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Taipei", hour: "2-digit", minute: "2-digit", hour12: false,
  }).format(date);
}

function editionId(date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
  }).format(date);
  const hhmm = taipeiNow(date).replace(":", "");
  const slot = hhmm <= "0615" ? "0700" : hhmm <= "1115" ? "1200" : "1800";
  return `${parts}-${slot}`;
}

async function sign(secret, payload) {
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const sig = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload));
  return [...new Uint8Array(sig)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export default {
  async scheduled(event, env, ctx) {
    if (!SLOTS_TAIPEI.includes(taipeiNow())) return; // 非版次時間不敲門
    const id = editionId();
    const payload = JSON.stringify({ edition_id: id, idempotency_key: `${id}:website:publish` });
    const signature = await sign(env.TRIGGER_SECRET, payload);
    // 冪等鍵固定為版次編號：重複敲門也只出刊一次（由出刊管線保證）
    await fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/actions/workflows/${env.WORKFLOW_FILE}/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-TransBrief-Signature": signature,
      },
      body: JSON.stringify({ ref: "main", inputs: { edition_id: id } }),
    });
  },
};
