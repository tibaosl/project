import { useEffect, useState } from "react";

// 登入後的背景準備還沒做完（status === "loading"）時，隔一段時間再問一次，最多問這麼多次（約 2 分鐘）
const POLL_MS = 2500;
const MAX_POLLS = 48;

/**
 * 呼叫 fetcher(token)，回傳的資料 status 是 "loading" 就隔幾秒再問一次（登入後的資料在背景準備）。
 * 回傳 { data, failed }：data 在第一次回應前是 null，failed 是連續問不到。換了 token 會重新問。
 */
export function usePolledData(fetcher, token) {
  const [state, setState] = useState({ data: null, failed: false });

  useEffect(() => {
    let cancelled = false;
    let timer;
    let polls = 0;

    async function load() {
      try {
        const result = await fetcher(token);
        if (cancelled) return;
        setState({ data: result, failed: false });
        if (result.status === "loading" && polls < MAX_POLLS) {
          polls += 1;
          timer = setTimeout(load, POLL_MS);
        }
      } catch {
        if (!cancelled) setState((prev) => ({ ...prev, failed: true }));
      }
    }

    setState({ data: null, failed: false });
    load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // fetcher 是模組層級的函式，不放進相依
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  return state;
}
