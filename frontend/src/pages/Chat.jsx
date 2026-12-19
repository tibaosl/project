import { useEffect, useRef, useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import { useSession } from "../context/SessionContext";
import { streamChat, streamAnswerRefresh, HttpStatusError } from "../api/chatStream";
import { fetchOverview } from "../api/overview";
import { fetchReminders } from "../api/reminders";
import { usePolledData } from "../hooks/usePolledData";
import { useBackendStatus } from "../hooks/useBackendStatus";
import MessageList from "../components/MessageList";
import WelcomePanel from "../components/WelcomePanel";
import ChatInput from "../components/ChatInput";
import ThemeToggle from "../components/ThemeToggle";
import ConnectionBanner from "../components/ConnectionBanner";
import NavRail from "../components/NavRail";
import Overview from "../components/Overview";
import Icon from "../components/Icon";
import Logo from "../components/Logo";

function makeId() {
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

const OFFLINE_NOTICE =
  "離線模式：不連線到 AI 服務。課表、成績、畢業總檢、課程查詢這些個人功能照常，" +
  "法規問題只回答整理好的常見問題，或列出最相關的文件原文。";

/**
 * 登入後的主畫面（樣稿 H）：上面一條深藍列、左邊收成圖示的導覽、中間是單欄的總覽、右邊是助理（聊天）。
 * 寬度不夠（1180px 以下）時總覽跟助理二選一，用上面的按鈕切換。助理可以放大，看課表、成績這類比較寬的卡片。
 */
export default function Chat() {
  const { session, isLoggedIn, logout, newConversation } = useSession();
  const navigate = useNavigate();
  const [messages, setMessages] = useState([]);
  const [isStreaming, setIsStreaming] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const [wide, setWide] = useState(false);
  const [pane, setPane] = useState("overview"); // 窄螢幕時顯示哪一邊
  const [sawOffline, setSawOffline] = useState(false);
  const [seenMode, setSeenMode] = useState({ badge: true, notice: "" });
  const logRef = useRef(null);
  // 每送出一次加一：`done` 之後串流還會等「你可能還想問」，舊請求的串流晚一點
  // 才結束時，不能把新請求進行中的輸入框解鎖。
  const latestRequestRef = useRef(0);
  const { online, offline: serverOffline, modeText, markUnreachable } = useBackendStatus();
  const token = session?.token;
  const reminders = usePolledData(fetchReminders, token);
  const overview = usePolledData(fetchOverview, token);

  useEffect(() => {
    if (logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [messages]);

  // ⚠️ hooks 都在下面「沒登入就導回登入頁」的 guard 之前，要用 `session?.`——
  // 登出當下 session 先變成 null，Chat 還會再 render 一次，直接寫
  // `session.xxx` 會在導頁之前丟例外、整頁卡在空白畫面。
  // 「開新對話」只是換掉 threadId（見 SessionContext.newConversation），
  // 本身不會動到畫面上的訊息列表——沒有這個 effect 的話，使用者點了會
  // 覺得「按了跟沒按一樣」，因為聊天記錄完全沒變。開新的 threadId 就清空
  // 畫面回到歡迎畫面，讓使用者看得到真的換了一個新對話。
  useEffect(() => {
    setMessages([]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session?.threadId]);

  if (!isLoggedIn) {
    return <Navigate to="/login" replace />;
  }

  const offlineNow = serverOffline || sawOffline;
  const showMode = offlineNow && modeText.badge && seenMode.badge; // 有 Gemini 備援時後端說不用顯示
  const modeNotice = modeText.notice || seenMode.notice || OFFLINE_NOTICE;
  const repairsPending = (reminders.data?.items || []).filter((item) => item.kind === "repair").length;

  function updateMessage(id, updater) {
    setMessages((prev) => prev.map((m) => (m.id === id ? updater(m) : m)));
  }

  /** 開始一次請求（鎖住輸入框），回傳結束時要呼叫的函式。 */
  function beginRequest() {
    const requestId = ++latestRequestRef.current;
    setIsStreaming(true);
    return () => {
      if (requestId === latestRequestRef.current) setIsStreaming(false);
    };
  }

  /** 把串流事件套到 assistantId 那則訊息上（送出問題、重新查詢共用）。 */
  function messageEventHandler(assistantId, finishRequest) {
    let tokenBuffer = "";
    return (event) => {
      if (event.type === "status") {
        updateMessage(assistantId, (m) => ({ ...m, status: event.text }));
      } else if (event.type === "token") {
        tokenBuffer += event.text;
        const snapshot = tokenBuffer;
        updateMessage(assistantId, (m) => ({ ...m, status: null, content: snapshot }));
      } else if (event.type === "result") {
        updateMessage(assistantId, (m) => ({ ...m, status: null, content: event.content }));
      } else if (event.type === "offline") {
        setSawOffline(true);
        setSeenMode({ badge: event.badge !== false, notice: event.text || "" });
      } else if (event.type === "cached") {
        updateMessage(assistantId, (m) => ({
          ...m, cached: { key: event.key, created: event.created, standard: Boolean(event.standard) },
        }));
      } else if (event.type === "sources") {
        updateMessage(assistantId, (m) => ({ ...m, sources: event.sources }));
      } else if (event.type === "error") {
        updateMessage(assistantId, (m) => ({
          ...m,
          status: null,
          content: (m.content ? `${m.content}\n\n` : "") + event.message,
        }));
      } else if (event.type === "done") {
        updateMessage(assistantId, (m) => ({ ...m, status: null, isStreaming: false }));
        finishRequest();
      } else if (event.type === "suggestions") {
        updateMessage(assistantId, (m) => ({ ...m, suggestions: event.questions, suggestionKind: event.kind }));
      } else if (event.type === "session_expired") {
        // 後端明確告訴我們 token 已經失效了（跟單純訪客模式不一樣，見
        // main.py _resolve_credentials 的說明）——清掉這個過期的本地
        // session，導回登入頁並說明原因，不要讓使用者繼續對著一個
        // 悄悄變成訪客模式的畫面納悶為什麼查不到自己的資料。
        logout();
        navigate(`/login?login_error=${encodeURIComponent(event.message)}`, { replace: true });
      }
    };
  }

  function showStreamFailure(assistantId, err, fallback) {
    if (!(err instanceof HttpStatusError)) {
      markUnreachable();
    }
    updateMessage(assistantId, (m) => ({ ...m, status: null, isStreaming: false, content: m.content || fallback }));
  }

  async function handleSend(text) {
    if (isStreaming) return;
    setPane("assistant");
    const finishRequest = beginRequest();
    const userMsg = { id: makeId(), role: "user", content: text };
    const assistantId = makeId();
    const assistantMsg = { id: assistantId, role: "assistant", content: null, status: null, isStreaming: true };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);

    try {
      await streamChat(
        { userMessage: text, username: session.username, token: session.token, threadId: session.threadId },
        messageEventHandler(assistantId, finishRequest)
      );
    } catch (err) {
      showStreamFailure(assistantId, err, `連線發生錯誤：${err.message}`);
    } finally {
      finishRequest();
    }
  }

  // 快取的法規回答按了「重新查詢」：同一則訊息原地換成重新整理的回答（對話紀錄不會多一句）
  async function handleRefresh(messageId, key) {
    if (isStreaming) return;
    const finishRequest = beginRequest();
    updateMessage(messageId, (m) => ({
      ...m, content: null, sources: null, cached: null, status: "正在重新查詢...", isStreaming: true,
    }));

    try {
      await streamAnswerRefresh({ key }, messageEventHandler(messageId, finishRequest));
    } catch (err) {
      const message = err instanceof HttpStatusError && err.status === 404
        ? "找不到這則回答原本的問題，請直接再問一次。"
        : `重新查詢失敗：${err.message}`;
      showStreamFailure(messageId, err, message);
    } finally {
      finishRequest();
    }
  }

  function showOverview() {
    setPane("overview");
    setWide(false);
  }

  const displayName = session.chineseName || session.username;

  return (
    <div className={`app${navOpen ? " open" : ""}${wide ? " wide" : ""}`} data-pane={pane}>
      <header className="shell">
        <button
          type="button"
          className="menu"
          aria-label={navOpen ? "收起選單" : "展開選單"}
          aria-expanded={navOpen}
          aria-controls="nav"
          onClick={() => setNavOpen((open) => !open)}
        >
          <Icon name="menu" size={20} />
        </button>
        <div className="logo">
          <Logo size={26} />
          NCUXplore<small>校園助理</small>
        </div>
        <form
          className="shell-search"
          role="search"
          onSubmit={(event) => {
            event.preventDefault();
            const field = event.currentTarget.elements.q;
            const text = field.value.trim();
            if (!text) return;
            field.value = "";
            handleSend(text);
          }}
        >
          <Icon name="search" size={15} />
          <input name="q" type="search" placeholder="搜尋功能、規定或活動，按 Enter 問助理" aria-label="搜尋功能、規定或活動" autoComplete="off" />
        </form>
        <div className="pane-switch" role="group" aria-label="切換畫面">
          <button type="button" aria-pressed={pane === "overview"} onClick={() => setPane("overview")}>總覽</button>
          <button type="button" aria-pressed={pane === "assistant"} onClick={() => setPane("assistant")}>助理</button>
        </div>
        <div className="shell-right">
          {showMode && (
            <span className="offline-badge" title={modeNotice}>
              <Icon name="plug" size={14} />離線模式
            </span>
          )}
          <ThemeToggle />
          {session.username ? (
            <span className="who" title={session.username}>
              <i aria-hidden="true">{(displayName || "?").slice(0, 1)}</i>
              <span className="who-name">已登入：{displayName}</span>
            </span>
          ) : (
            <span className="who">訪客</span>
          )}
          <button type="button" className="shell-button" onClick={newConversation}>開新對話</button>
          <button type="button" className="shell-button" onClick={logout}>登出</button>
        </div>
      </header>

      <NavRail
        isGuest={!session.username}
        current={pane === "overview" ? "overview" : ""}
        onOverview={showOverview}
        onAsk={(question) => { handleSend(question); }}
        repairsPending={repairsPending}
      />

      <main className="main">
        {!online && <ConnectionBanner />}
        <Overview
          session={session}
          reminders={reminders}
          overview={overview}
          onAsk={handleSend}
          onLogin={() => { logout(); navigate("/login"); }}
        />
      </main>

      <aside className="assist" aria-label="助理">
        <div className="ah">
          <div>
            <h2>助理</h2>
            <p>可以查你的帳號資料跟學校的文件。只讀取，不會改動學校系統。</p>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label={wide ? "縮小助理" : "放大助理"}
            title={wide ? "縮小助理" : "放大助理"}
            aria-pressed={wide}
            onClick={() => setWide((w) => !w)}
          >
            <Icon name={wide ? "shrink" : "expand"} size={16} />
          </button>
        </div>
        {showMode && <p className="offline-note" role="status">{modeNotice}</p>}
        <div className="log" ref={logRef}>
          {messages.length === 0 ? (
            <WelcomePanel
              chineseName={session.chineseName}
              isGuest={!session.username}
              token={session.token}
              onAsk={handleSend}
            />
          ) : (
            <MessageList messages={messages} onAsk={handleSend} onRefresh={handleRefresh} busy={isStreaming} />
          )}
        </div>
        <div className="ask">
          <ChatInput onSend={handleSend} disabled={isStreaming} />
        </div>
      </aside>
    </div>
  );
}
