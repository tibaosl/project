/**
 * 呼叫 /api/overview 取得總覽頁的「畢業進度」跟「其他狀態」（後端 backend/analysis/overview.py）。
 * 用 POST 帶 token，不放在網址上。沒登入就是空的。
 * 回傳 { logged_in, status, loading, failed, updated, graduation, statuses }，status 是 "loading" 時
 * 代表登入後的背景準備還沒做完，過幾秒再問一次。
 */
export async function fetchOverview(token) {
  const res = await fetch("/api/overview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: token || "" }),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
  const data = await res.json();
  if (!Array.isArray(data.statuses)) {
    throw new Error("總覽的格式不正確");
  }
  return data;
}
