/**
 * 送「有幫助／沒幫助」到 /api/feedback（後端 backend/feedback_log.py）。不帶 token，紀錄不跟帳號連在一起。
 * 送不出去就丟錯，由呼叫的人決定要不要讓使用者知道（回饋不是主要功能，通常只是讓按鈕回到可以再按）。
 */
export async function sendFeedback({ rating, question, answer, reason = "", kind = "regulation", sources = [] }) {
  const res = await fetch("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rating, question, answer, reason, kind, sources }),
  });
  if (!res.ok) {
    throw new Error(`HTTP ${res.status}`);
  }
}
