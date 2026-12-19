import Icon from "./Icon";

// 「這週要處理」每一行最右邊的連結文字（有後續問題可以問的項目才有，點了送給助理）
const LINK_LABELS = { scholarship: "怎麼申請", repair: "看報修", activity: "活動資訊", hours: "看時數", eeclass: "看作業", calendar: "問助理" };

function TodoList({ data, failed, onAsk }) {
  if (!data) {
    return failed ? null : <div className="skeleton-lines" aria-hidden="true"><div /><div /><div /></div>;
  }
  const items = data.items || [];
  return (
    <>
      {items.length > 0 ? (
        <ul className="todo">
          {items.map((item, i) => (
            <li key={`${item.kind}-${item.title}-${i}`}>
              <span className={`when${item.tone === "warn" ? " urgent" : ""}`}>{item.when || item.badge}</span>
              <b>{item.title}</b>
              {item.ask ? (
                <button type="button" className="link" onClick={() => onAsk(item.ask)}>
                  {LINK_LABELS[item.kind] || "問助理"}
                </button>
              ) : (
                <span />
              )}
              {(item.detail || item.hint) && <span className="d">{[item.detail, item.hint].filter(Boolean).join("，")}</span>}
            </li>
          ))}
        </ul>
      ) : (
        <p className="empty">接下來 7 天沒有要特別注意的事。</p>
      )}
      {(data.notes || []).map((note) => (
        <p key={note} className="note">{note}</p>
      ))}
    </>
  );
}

function GraduationSection({ graduation, loading, failed, onAsk }) {
  if (!graduation) {
    if (failed) return <p className="note">這次沒有讀到畢業資格審查表，可以直接問助理「我能畢業嗎」。</p>;
    return loading ? <div className="skeleton-lines" aria-hidden="true"><div /><div /></div> : null;
  }
  const match = /(\d+(?:\.\d+)?)\s*\/\s*(\d+(?:\.\d+)?)/.exec(graduation.progress || "");
  const percent = graduation.ratio != null ? Math.round(graduation.ratio * 100) : null;
  // 分段進度條：每個大類佔的學分，沒修的部分留空（斜線）
  const segments = (graduation.segments || []).filter((seg) => seg.credits > 0);
  const earnedTotal = segments.reduce((sum, seg) => sum + seg.credits, 0);
  const barTotal = Math.max(match ? Number(match[2]) : 0, earnedTotal) || 1;
  return (
    <>
      <div className="grad-top">
        {match ? (
          <div className="big">{match[1]}<small>/ {match[2]} 學分</small></div>
        ) : (
          graduation.progress && <div className="big small-text">{graduation.progress}</div>
        )}
        <p>{graduation.can_graduate ? graduation.headline : graduation.summary || graduation.headline}</p>
      </div>
      {segments.length > 0 ? (
        <>
          <div className="bar" role="img" aria-label={`${segments.map((seg) => `${seg.name} ${seg.credits} 學分`).join("、")}，共 ${earnedTotal} 學分`}>
            {segments.map((seg, i) => (
              <i key={seg.name} style={{ width: `${(seg.credits / barTotal) * 100}%`, background: `var(--seg-${i % 4})` }} />
            ))}
          </div>
          <div className="legend" aria-hidden="true">
            {segments.map((seg, i) => (
              <span key={seg.name} style={{ "--c": `var(--seg-${i % 4})` }}>{seg.name} {seg.credits}</span>
            ))}
          </div>
        </>
      ) : (
        percent != null && (
          <div className="bar" role="img" aria-label={`畢業學分完成 ${percent}%`}>
            <i style={{ width: `${percent}%`, background: "var(--seg-0)" }} />
          </div>
        )
      )}
      {graduation.gaps.length > 0 && (
        <ul className="gaps">
          {graduation.gaps.map((gap) => (
            <li key={gap.title}>
              <span className="n">{gap.label}</span>
              <span className="d"><b>{gap.title}</b>{gap.detail}</span>
              <button type="button" className="link" onClick={() => onAsk(gap.ask)}>問助理</button>
            </li>
          ))}
        </ul>
      )}
      {graduation.more > 0 && (
        <p className="note">
          還有 {graduation.more} 項沒列在這裡，
          <button type="button" className="link" onClick={() => onAsk(graduation.ask)}>看完整清單</button>
        </p>
      )}
    </>
  );
}

function StatusSection({ rows, loading, failed, onAsk }) {
  if (rows.length === 0) {
    if (failed.length > 0) return <p className="note">這次沒有讀到你的{failed.join("、")}，可以直接問助理。</p>;
    return loading ? <div className="skeleton-lines" aria-hidden="true"><div /><div /></div> : null;
  }
  return (
    <dl className="status">
      {rows.map((row) => (
        <div className="status-row" key={row.key}>
          <dt>{row.label}</dt>
          <dd className="v">
            <b className={row.tone === "warn" ? "warn" : ""}>{row.value}</b>
            {row.detail && <span>{row.detail}</span>}
          </dd>
          <dd className="go">
            <button type="button" className="link" onClick={() => onAsk(row.ask)}>問助理</button>
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * 登入後的首頁（樣稿 H）：一份單欄的報告，三段用細線分開。
 * 「這週要處理」是校曆、活動、獎學金、時數、報修的提醒（/api/reminders，沒登入只有校曆），
 * 「畢業進度」跟「其他狀態」是 /api/overview（登入後在背景準備，還沒好的先顯示讀取中）。
 * 每個「問助理」連結都是把一個問題送到右邊的助理，這裡不自己查資料。
 * reminders、overview 是 usePolledData 的結果（Chat 頁問，導覽列的報修提示也要用）。
 */
export default function Overview({ session, reminders, overview, onAsk, onLogin }) {
  const isGuest = !session.username;
  const count = reminders.data?.items?.length ?? null;
  const name = session.chineseName;
  const o = overview.data;
  const overviewLoading = !o || o.status === "loading";

  let title = "歡迎使用 NCUXplore";
  if (!isGuest) {
    const who = name ? `${name}，` : "";
    // 背景還在整理的時候件數還會變，先不寫數字
    if (count == null || reminders.data?.status === "loading") title = `${who}這週要注意的事`;
    else title = count > 0 ? `${who}這週有 ${count} 件事` : `${who}這週沒有需要特別處理的事`;
  }

  return (
    <div className="sheet">
      <div className="head"><h1>{title}</h1></div>
      <p className="meta">
        {isGuest
          ? "目前是訪客模式，只看得到校曆跟學校公開的資料。"
          : o?.updated
            ? `資料在今天 ${o.updated} 從 iNCU、ee-class、畢業資格審查表、修繕系統讀取`
            : "正在讀取你的資料…"}
        {isGuest && (
          <>
            {" "}
            <button type="button" className="link" onClick={onLogin}>登入後看畢業進度跟成績</button>
          </>
        )}
      </p>

      <section aria-label="這週要處理" className="first">
        <h2>
          這週要處理
          {reminders.data?.range && <small>{reminders.data.range}</small>}
        </h2>
        <TodoList data={reminders.data} failed={reminders.failed} onAsk={onAsk} />
        {reminders.data?.status === "loading" && (
          <p className="loading" role="status">
            <span className="dot" aria-hidden="true" />
            正在整理你的{(reminders.data.loading || []).join("、")}…
          </p>
        )}
      </section>

      {!isGuest && (
        <>
          <section aria-label="畢業進度">
            <h2>畢業進度</h2>
            <GraduationSection
              graduation={o?.graduation}
              loading={overviewLoading}
              failed={Boolean(o && o.status !== "loading" && o.failed?.includes("畢業進度"))}
              onAsk={onAsk}
            />
          </section>

          <section aria-label="其他狀態">
            <h2>其他狀態</h2>
            <StatusSection
              rows={o?.statuses || []}
              loading={overviewLoading}
              failed={o && o.status !== "loading" ? o.failed || [] : []}
              onAsk={onAsk}
            />
          </section>
        </>
      )}

      {isGuest && (
        <section aria-label="常見問題">
          <h2>可以直接問助理</h2>
          <p className="note">
            <Icon name="chat" /> 右邊的助理查得到學校的法規、校園生活資訊跟課程。登入後還能查你自己的課表、學分、時數跟獎學金。
          </p>
        </section>
      )}
    </div>
  );
}
