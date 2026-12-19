import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi } from "vitest";
import NavRail from "../NavRail";

describe("NavRail", () => {
  it("每一項（除了總覽）都是把問題送給助理", async () => {
    const onAsk = vi.fn();
    const onOverview = vi.fn();
    render(<NavRail isGuest={false} current="overview" onOverview={onOverview} onAsk={onAsk} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /成績與畢業/ }));
    expect(onAsk).toHaveBeenCalledWith("我能畢業嗎？");
    await user.click(screen.getByRole("button", { name: /總覽/ }));
    expect(onOverview).toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /總覽/ })).toHaveAttribute("aria-current", "page");
  });

  it("訪客看不到需要登入的項目", () => {
    render(<NavRail isGuest current="overview" onOverview={() => {}} onAsk={() => {}} />);
    expect(screen.queryByRole("button", { name: /成績與畢業/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /法規與校園生活/ })).toBeInTheDocument();
  });

  it("有還沒完成的報修時在報修旁邊放提示", () => {
    render(<NavRail isGuest={false} current="" onOverview={() => {}} onAsk={() => {}} repairsPending={2} />);
    expect(screen.getByRole("img", { name: "有 2 件報修還沒完成" })).toBeInTheDocument();
  });
});
