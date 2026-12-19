import { useEffect, useRef, useState } from "react";

const POLL_INTERVAL_MS = 15000;
const FETCH_TIMEOUT_MS = 5000;

async function pingHealth() {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch("/api/health", { signal: controller.signal });
    const body = res.ok ? await res.json().catch(() => ({})) : {};
    return { ok: res.ok, offline: Boolean(body.offline), badge: body.badge !== false, notice: body.notice || "" };
  } catch {
    return { ok: false, offline: false, badge: true, notice: "" };
  } finally {
    clearTimeout(timer);
  }
}

// 定期 ping /api/health，讓畫面上可以顯示「後端連不上」的提示，而不是
// 每次傳訊息失敗才各自顯示一次錯誤泡泡。`markUnreachable()` 讓呼叫端
// 在自己那次請求就失敗時，能立刻反映在畫面上，不用等下一次輪詢。
export function useBackendStatus() {
  const [online, setOnline] = useState(true);
  const [offline, setOffline] = useState(false); // 後端在離線模式（沒有 OpenAI 可以用），見 backend/offline.py
  const [modeText, setModeText] = useState({ badge: true, notice: "" }); // 後端說要不要顯示離線標籤（有 Gemini 備援時不顯示）
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;

    async function poll() {
      const { ok, offline: isOffline, badge, notice } = await pingHealth();
      if (mountedRef.current) {
        setOnline(ok);
        setOffline(isOffline);
        if (isOffline) setModeText({ badge, notice });
      }
    }

    poll();
    const id = setInterval(poll, POLL_INTERVAL_MS);

    return () => {
      mountedRef.current = false;
      clearInterval(id);
    };
  }, []);

  function markUnreachable() {
    setOnline(false);
  }

  return { online, offline, modeText, markUnreachable };
}
