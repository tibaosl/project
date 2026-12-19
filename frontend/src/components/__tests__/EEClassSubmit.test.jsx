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
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ token: "session-token", homework_id: "100", upload_id: "u1" });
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
