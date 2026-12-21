import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { describe, it, expect, vi, afterEach } from "vitest";
import EEClassSubmit from "../EEClassSubmit";
import EEClassFiles from "../EEClassFiles";

vi.mock("../../context/SessionContext", () => ({
  useOptionalSession: () => ({ session: { username: "110000000", token: "session-token" } }),
}));

const CARD = { kind: "eeclass_submit", title: "作業 1", course: "計算機網路", homework_id: "100", due: "10/26 23:59", late_allowed: false, blocked: "", url: "" };

describe("繳交作業卡片", () => {
  afterEach(() => vi.restoreAllMocks());

  it("選了檔案只暫存，按「確定繳交」之前不會交出去", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockImplementation(async (url) => {
      if (url === "/api/eeclass/upload") return { ok: true, json: async () => ({ upload_id: "u1", name: "hw1.pdf", size: 10 }) };
      return { ok: true, json: async () => ({ message: "已繳交：hw1.pdf" }) };
    });
    const { container } = render(<EEClassSubmit data={CARD} />);
    expect(screen.queryByRole("button", { name: /確定繳交/ })).not.toBeInTheDocument();

    const input = container.querySelector("input[type=file]");
    fireEvent.change(input, { target: { files: [new File(["x"], "hw1.pdf", { type: "application/pdf" })] } });
    expect(screen.getByText("hw1.pdf")).toBeInTheDocument();
    expect(screen.getByText(/按下「確定繳交」才會真的交出去/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /確定繳交/ }));
    expect(await screen.findByText("已繳交：hw1.pdf")).toBeInTheDocument();
    expect(fetchMock.mock.calls.map((c) => c[0])).toEqual(["/api/eeclass/upload", "/api/eeclass/submit"]);
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ token: "session-token", homework_id: "100", upload_ids: ["u1"] });
  });

  it("可以再加其他檔案，也可以移除，確定繳交時一次交出去", async () => {
    let n = 0;
    const fetchMock = vi.spyOn(global, "fetch").mockImplementation(async (url) => {
      if (url === "/api/eeclass/upload") { n += 1; return { ok: true, json: async () => ({ upload_id: `u${n}` }) }; }
      return { ok: true, json: async () => ({ message: "已繳交：a.pdf、c.pdf" }) };
    });
    const { container } = render(<EEClassSubmit data={CARD} />);
    const input = container.querySelector("input[type=file]");
    fireEvent.change(input, { target: { files: [new File(["x"], "a.pdf"), new File(["yy"], "b.pdf")] } });
    fireEvent.change(input, { target: { files: [new File(["zzz"], "c.pdf")] } });
    expect(screen.getByText(/還有其他要一起交的檔案嗎/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "移除 b.pdf" }));
    expect(screen.queryByText("b.pdf")).not.toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: /確定繳交/ }));
    expect(await screen.findByText("已繳交：a.pdf、c.pdf")).toBeInTheDocument();
    expect(JSON.parse(fetchMock.mock.calls.at(-1)[1].body).upload_ids).toEqual(["u1", "u2"]);
  });

  it("草稿狀態顯示目前附件，不是擋下來", () => {
    const draft = { ...CARD, draft: true, existing_files: ["報告.pdf"] };
    const { container } = render(<EEClassSubmit data={draft} />);
    expect(screen.getByText(/編輯中、還沒繳交的作業/)).toHaveTextContent("裡面目前的附件：報告.pdf");
    expect(container.querySelector("input[type=file]")).not.toBeNull();
  });

  it("草稿裡沒有附件或讀不到時各自說明", () => {
    const { rerender } = render(<EEClassSubmit data={{ ...CARD, draft: true, existing_files: [] }} />);
    expect(screen.getByText(/編輯中、還沒繳交的作業/)).toHaveTextContent("裡面目前沒有附件");
    rerender(<EEClassSubmit data={{ ...CARD, draft: true, existing_files: null }} />);
    expect(screen.getByText(/編輯中、還沒繳交的作業/)).toHaveTextContent("讀不到裡面目前的附件");
  });

  it("不能繳交的作業只說原因，沒有選檔案的按鈕", () => {
    const { container } = render(<EEClassSubmit data={{ ...CARD, blocked: "這是小組作業，只有組長能繳交，請組長到 ee-class 交。" }} />);
    expect(screen.getByText(/只有組長能繳交/)).toBeInTheDocument();
    expect(container.querySelector("input[type=file]")).toBeNull();
  });

  it("繳交失敗時顯示原因", async () => {
    vi.spyOn(global, "fetch").mockImplementation(async (url) => {
      if (url === "/api/eeclass/upload") return { ok: true, json: async () => ({ upload_id: "u1" }) };
      return { ok: false, status: 409, json: async () => ({ detail: "你已經繳交過了" }) };
    });
    const { container } = render(<EEClassSubmit data={CARD} />);
    fireEvent.change(container.querySelector("input[type=file]"), { target: { files: [new File(["x"], "a.pdf")] } });
    fireEvent.click(screen.getByRole("button", { name: /確定繳交/ }));
    expect(await screen.findByRole("alert")).toHaveTextContent("你已經繳交過了");
  });
});

describe("ee-class 附件下載", () => {
  afterEach(() => vi.restoreAllMocks());

  it("按附件下載，用 POST 帶 token", async () => {
    vi.spyOn(global, "fetch").mockResolvedValue({
      ok: true, status: 200, headers: new Headers({ "X-File-Name": encodeURIComponent("講義.pdf") }), blob: async () => new Blob(["x"]),
    });
    URL.createObjectURL = vi.fn(() => "blob:f");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const data = { kind: "eeclass_files", title: "作業 1", groups: [{ heading: "", lines: ["個人作業"], files: [{ name: "講義.pdf", size: "1 MB", url: "https://ncueeclass.ncu.edu.tw/filedownload/1" }], links: [], empty: "" }] };
    render(<EEClassFiles data={data} />);
    fireEvent.click(screen.getByRole("button", { name: /講義\.pdf/ }));
    await waitFor(() => expect(screen.getByText("已下載 講義.pdf")).toBeInTheDocument());
    expect(JSON.parse(global.fetch.mock.calls[0][1].body)).toEqual({ token: "session-token", url: "https://ncueeclass.ncu.edu.tw/filedownload/1" });
  });
});
