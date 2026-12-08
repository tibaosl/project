import { useState } from "react";
import Icon from "./Icon";
import { sendFeedback } from "../api/feedback";

// 沒幫助的原因，一鍵選，跟後端 feedback_log.REASONS 的代碼一樣
export const DOWN_REASONS = [
  { value: "wrong", label: "答案不對" },
  { value: "outdated", label: "資料過期了" },
  { value: "off_topic", label: "沒回答到我問的" },
  { value: "incomplete", label: "不夠完整" },
  { value: "other", label: "其他" },
];

/**
 * 文字回答下面的「有幫助」「沒幫助」。按沒幫助會多問一句原因（一鍵選），選完才送出。
 * 送出後只留一行「謝謝你的回饋」，同一則回答不用再按。送不出去（後端沒開）就退回可以再按，不顯示錯誤。
 * question、answer、kind、sources 是要記下來的內容，讓事後看得出哪一類的回答不好。
 */
export default function FeedbackButtons({ question, answer, kind = "regulation", sources = [] }) {
  const [step, setStep] = useState("idle"); // idle → reasons（按了沒幫助、等選原因）→ sent
  const [failed, setFailed] = useState(false);

  async function submit(rating, reason = "") {
    setFailed(false);
    try {
      await sendFeedback({ rating, reason, question, answer, kind, sources });
      setStep("sent");
    } catch {
      setFailed(true);
      setStep("idle");
    }
  }

  if (step === "sent") {
    return (
      <span className="feedback-thanks" role="status">
        <Icon name="check" />
        <span>謝謝你的回饋</span>
      </span>
    );
  }

  if (step === "reasons") {
    return (
      <span className="feedback-reasons" role="group" aria-label="哪裡沒幫助">
        <span className="feedback-reasons-title">哪裡沒幫助？</span>
        {DOWN_REASONS.map((r) => (
          <button type="button" key={r.value} className="answer-action-button" onClick={() => submit("down", r.value)}>
            {r.label}
          </button>
        ))}
      </span>
    );
  }

  return (
    <span className="feedback-buttons" role="group" aria-label="這則回答有沒有幫助">
      <button type="button" className="answer-action-button" onClick={() => submit("up")} aria-label="這則回答有幫助">
        <Icon name="thumb-up" />
        <span>有幫助</span>
      </button>
      <button type="button" className="answer-action-button" onClick={() => setStep("reasons")} aria-label="這則回答沒幫助">
        <Icon name="thumb-down" />
        <span>沒幫助</span>
      </button>
      {failed && <span className="feedback-failed" role="status">沒送出去，再按一次試試</span>}
    </span>
  );
}
