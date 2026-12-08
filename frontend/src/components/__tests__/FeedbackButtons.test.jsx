import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, afterEach } from "vitest";
import MessageList from "../MessageList";

const MESSAGES = [
  { id: "1", role: "user", content: "停車費多少？" },
  { id: "2", role: "assistant", content: "一小時 20 元。", sources: ["總務處/停車收費標準.pdf (p.1)"] },
];

function lastBody(fetchMock) {
  return JSON.parse(fetchMock.mock.calls.at(-1)[1].body);
}

describe("回答的回饋按鈕", () => {
  afterEach(() => vi.restoreAllMocks());

  it("文字回答講完才有，卡片、串流中、使用者訊息都沒有", () => {
    const messages = [
      ...MESSAGES,
      { id: "3", role: "assistant", content: { kind: "campus_calendar", title: "校曆", events: [] } },
      { id: "4", role: "assistant", content: "正在打字", isStreaming: true },
    ];
    render(<MessageList messages={messages} />);
    expect(screen.getAllByRole("button", { name: "這則回答有幫助" })).toHaveLength(1);
  });

  it("按有幫助就送出，連同它前面的那個問題、回答跟參考資料", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue({ ok: true });
    render(<MessageList messages={MESSAGES} />);
    await user.click(screen.getByRole("button", { name: "這則回答有幫助" }));
    expect(await screen.findByText("謝謝你的回饋")).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/feedback");
    expect(lastBody(fetchMock)).toMatchObject({
      rating: "up", question: "停車費多少？", answer: "一小時 20 元。", kind: "regulation",
      sources: ["總務處/停車收費標準.pdf (p.1)"],
    });
    expect(screen.queryByRole("button", { name: "這則回答有幫助" })).not.toBeInTheDocument();
  });

  it("按沒幫助要先選原因，選了才送出", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue({ ok: true });
    render(<MessageList messages={MESSAGES} />);
    await user.click(screen.getByRole("button", { name: "這則回答沒幫助" }));
    expect(fetchMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "資料過期了" }));
    await screen.findByText("謝謝你的回饋");
    expect(lastBody(fetchMock)).toMatchObject({ rating: "down", reason: "outdated" });
  });

  it("標準答案跟快取的回答會標記種類", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue({ ok: true });
    const messages = [
      MESSAGES[0],
      { ...MESSAGES[1], cached: { key: "k", created: "2026-12-08T10:00:00", standard: true } },
    ];
    render(<MessageList messages={messages} />);
    await user.click(screen.getByRole("button", { name: "這則回答有幫助" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    expect(lastBody(fetchMock).kind).toBe("standard");
  });

  it("送不出去就提示再按一次，按鈕還在", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline"));
    render(<MessageList messages={MESSAGES} />);
    await user.click(screen.getByRole("button", { name: "這則回答有幫助" }));
    expect(await screen.findByText("沒送出去，再按一次試試")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "這則回答有幫助" })).toBeInTheDocument();
  });
});
