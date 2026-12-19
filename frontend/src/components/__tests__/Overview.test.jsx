import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi } from "vitest";
import Overview from "../Overview";

const REMINDERS = {
  status: "ready",
  range: "12/19（六）～12/25（五）",
  items: [
    { kind: "scholarship", when: "還剩 5 天", title: "羅家倫獎學金", badge: "截止", tone: "warn", detail: "12/24 截止", ask: "羅家倫獎學金怎麼申請？" },
    { kind: "calendar", when: "12/25（五）", title: "寒假開始", badge: "放假", tone: "ok" },
  ],
  notes: [],
};

const OVERVIEW = {
  status: "ready",
  updated: "14:02",
  failed: [],
  graduation: {
    can_graduate: false, headline: "離畢業還有 2 項條件沒完成", summary: "還要補 2 項。", progress: "118 / 128 學分", ratio: 0.92,
    ask: "我能畢業嗎？", more: 1,
    gaps: [{ label: "差 1 門", title: "服務學習", detail: "需要 2 門", ask: "有哪些服務學習課？" }],
  },
  statuses: [
    { key: "grades", label: "成績", value: "GPA 3.79", detail: "累計平均 85.55", tone: "", ask: "我的成績怎麼樣？" },
    { key: "repairs", label: "宿舍報修", value: "1 件還沒完成", detail: "日光燈不亮", tone: "warn", ask: "我報修的東西處理到哪了？" },
  ],
};

const MEMBER = { username: "110000000", token: "t", chineseName: "王小明" };
const GUEST = { username: "", token: "" };

function renderOverview(props) {
  return render(<Overview onAsk={vi.fn()} onLogin={vi.fn()} {...props} />);
}

describe("Overview", () => {
  it("登入後標題寫件數，三段都有內容", () => {
    renderOverview({ session: MEMBER, reminders: { data: REMINDERS }, overview: { data: OVERVIEW } });
    expect(screen.getByRole("heading", { level: 1, name: "王小明，這週有 2 件事" })).toBeInTheDocument();
    expect(screen.getByText("羅家倫獎學金")).toBeInTheDocument();
    expect(screen.getByText("118")).toBeInTheDocument();
    expect(screen.getByText("服務學習")).toBeInTheDocument();
    expect(screen.getByText("GPA 3.79")).toBeInTheDocument();
    expect(screen.getByText("1 件還沒完成")).toBeInTheDocument();
    expect(screen.getByText(/資料在今天 14:02/)).toBeInTheDocument();
  });

  it("背景還在整理時標題不寫件數（件數還會變）", () => {
    renderOverview({
      session: MEMBER,
      reminders: { data: { ...REMINDERS, status: "loading", loading: ["獎學金"] } },
      overview: { data: { ...OVERVIEW, status: "loading", graduation: null, statuses: [] } },
    });
    expect(screen.getByRole("heading", { level: 1, name: "王小明，這週要注意的事" })).toBeInTheDocument();
    expect(screen.getByText(/正在整理你的獎學金/)).toBeInTheDocument();
  });

  it("點連結會把問題送給助理", async () => {
    const onAsk = vi.fn();
    renderOverview({ session: MEMBER, reminders: { data: REMINDERS }, overview: { data: OVERVIEW }, onAsk });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "怎麼申請" }));
    expect(onAsk).toHaveBeenLastCalledWith("羅家倫獎學金怎麼申請？");
    await user.click(screen.getAllByRole("button", { name: "問助理" })[0]);
    expect(onAsk).toHaveBeenLastCalledWith("有哪些服務學習課？");
    await user.click(screen.getByRole("button", { name: "看完整清單" }));
    expect(onAsk).toHaveBeenLastCalledWith("我能畢業嗎？");
  });

  it("訪客只有校曆，沒有畢業進度，並提示登入", async () => {
    const onLogin = vi.fn();
    renderOverview({
      session: GUEST, reminders: { data: { ...REMINDERS, items: [REMINDERS.items[1]] } }, overview: { data: { status: "ready", statuses: [] } }, onLogin,
    });
    expect(screen.getByRole("heading", { level: 1, name: "歡迎使用 NCUXplore" })).toBeInTheDocument();
    expect(screen.queryByText("畢業進度")).not.toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: /登入後看畢業進度/ }));
    expect(onLogin).toHaveBeenCalled();
  });

  it("一個部分沒讀到時說明，不是空白", () => {
    renderOverview({
      session: MEMBER, reminders: { data: REMINDERS },
      overview: { data: { ...OVERVIEW, graduation: null, statuses: [], failed: ["畢業進度", "成績"] } },
    });
    expect(screen.getByText(/沒有讀到畢業資格審查表/)).toBeInTheDocument();
    expect(screen.getByText(/沒有讀到你的畢業進度、成績/)).toBeInTheDocument();
  });

  it("沒有提醒時寫沒有要注意的事", () => {
    renderOverview({ session: MEMBER, reminders: { data: { ...REMINDERS, items: [] } }, overview: { data: OVERVIEW } });
    expect(screen.getByText("接下來 7 天沒有要特別注意的事。")).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 1, name: "王小明，這週沒有需要特別處理的事" })).toBeInTheDocument();
  });
});
