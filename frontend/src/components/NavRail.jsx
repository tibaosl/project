import Icon from "./Icon";

// 左邊的導覽：每一項都是把一個問題送給助理（總覽是回到首頁）。需要登入的項目訪客看不到。
export const NAV_ITEMS = [
  { key: "overview", icon: "home", label: "總覽" },
  { key: "schedule", icon: "calendar", label: "課表與校曆", ask: "我這學期的課表", login: true },
  { key: "grades", icon: "cap", label: "成績與畢業", ask: "我能畢業嗎？", login: true },
  { key: "passport", icon: "clock", label: "學習護照", ask: "我的學習護照時數還差多少？", login: true },
  { key: "scholarship", icon: "coin", label: "獎學金", ask: "有哪些獎學金適合我？", login: true },
  { key: "eeclass", icon: "form", label: "ee-class 作業", ask: "我有哪些作業還沒交？", login: true },
  { key: "activities", icon: "users", label: "活動", ask: "我報名了哪些活動？", login: true },
  { key: "repairs", icon: "wrench", label: "宿舍報修", ask: "我的宿舍報修處理得怎麼樣？", login: true },
  { key: "divider" },
  { key: "campus", icon: "book", label: "法規與校園生活", ask: "學校有哪些餐廳？" },
];

/** 導覽列。預設只有圖示，按上面的三條線才展開文字。repairsPending：有還沒完成的報修時在圖示旁邊放一個點。 */
export default function NavRail({ isGuest, current, onOverview, onAsk, repairsPending = 0 }) {
  const items = NAV_ITEMS.filter((item) => !(item.login && isGuest));
  return (
    <nav className="nav" id="nav" aria-label="主要導覽">
      {items.map((item) =>
        item.key === "divider" ? (
          <hr key="divider" />
        ) : (
          <button
            type="button"
            key={item.key}
            title={item.label}
            aria-current={current === item.key ? "page" : undefined}
            onClick={() => (item.ask ? onAsk(item.ask) : onOverview())}
          >
            <Icon name={item.icon} size={19} />
            <span>{item.label}</span>
            {item.key === "repairs" && repairsPending > 0 && (
              <span className="dot" role="img" aria-label={`有 ${repairsPending} 件報修還沒完成`} />
            )}
          </button>
        )
      )}
    </nav>
  );
}
