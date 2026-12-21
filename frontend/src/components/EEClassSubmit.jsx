import { useState } from "react";
import { useOptionalSession } from "../context/SessionContext";
import { stageHomeworkFile, submitHomework } from "../api/eeclassFiles";
import Icon from "./Icon";

function formatSize(bytes) {
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/**
 * 對應 kind === "eeclass_submit"：繳交作業。
 * 三步：選檔案（只暫存在本機後端）-> 畫面寫清楚「哪個檔案、交到哪份作業」-> 使用者按「確定繳交」才真的交出去。
 * 不經過對話模型，選了檔案也不會自動送出。
 */
export default function EEClassSubmit({ data }) {
  const token = useOptionalSession()?.session?.token;
  const [picked, setPicked] = useState([]); // [{name, size, file}]，可以一次交好幾個檔案
  const [state, setState] = useState({ status: "idle", message: "" });

  if (data.blocked) {
    return (
      <div className="ncux-card">
        <div className="ncux-card-title">{data.title}</div>
        <p className="ncux-card-meta">{data.course}</p>
        <p>{data.blocked}</p>
        {data.url && (
          <p className="ncux-card-meta">
            <a href={data.url} target="_blank" rel="noopener noreferrer">在 ee-class 開啟</a>
          </p>
        )}
      </div>
    );
  }

  function handlePick(e) {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (!files.length) return;
    setPicked((current) => {
      const next = [...current];
      for (const file of files) {
        if (!next.some((item) => item.name === file.name && item.size === file.size)) {
          next.push({ name: file.name, size: file.size, file });
        }
      }
      return next;
    });
    setState({ status: "idle", message: "" });
  }

  function handleRemove(index) {
    setPicked((current) => current.filter((_, i) => i !== index));
  }

  async function handleSubmit() {
    setState({ status: "busy", message: "" });
    try {
      const uploadIds = [];
      for (const item of picked) {
        const staged = await stageHomeworkFile(token, item.file);
        uploadIds.push(staged.upload_id);
      }
      const result = await submitHomework(token, data.homework_id, uploadIds);
      setState({ status: "done", message: result.message });
      setPicked([]);
    } catch (error) {
      setState({ status: "error", message: error.message });
    }
  }

  const busy = state.status === "busy";
  const done = state.status === "done";
  return (
    <div className="eec-submit">
      <div className="ncux-card-title ncux-with-icon">
        <Icon name="form" size={18} />
        <span>繳交作業</span>
      </div>
      <div className="ncux-card">
        <div className="ncux-card-title">{data.title}</div>
        <p className="ncux-card-meta">{data.course}，截止 {data.due}，{data.late_allowed ? "可以遲交" : "不能遲交"}</p>
        {data.draft && !done && (
          <p className="ncux-card-meta">
            你在 ee-class 上已經有一份編輯中、還沒繳交的作業（例如收回之後的草稿），
            {Array.isArray(data.existing_files)
              ? data.existing_files.length
                ? `裡面目前的附件：${data.existing_files.join("、")}。`
                : "裡面目前沒有附件。"
              : "這次讀不到裡面目前的附件。"}
            選的檔案會加進這份作業一起繳交，已經在裡面的檔案要刪掉請到 ee-class 改。
          </p>
        )}
        {!done && (
          <label className="calendar-export-button eec-pick">
            <Icon name="upload" />
            <span>{picked.length ? "再加其他檔案" : "選擇要繳交的檔案"}</span>
            <input type="file" multiple onChange={handlePick} disabled={busy} hidden />
          </label>
        )}
        {picked.length > 0 && !done && (
          <div className="eec-confirm">
            <p>
              要把下面{picked.length > 1 ? ` ${picked.length} 個` : "這個"}檔案繳交到「{data.title}」（{data.course}）：
            </p>
            <ul className="eec-files">
              {picked.map((item, index) => (
                <li key={`${item.name}-${item.size}`}>
                  <strong>{item.name}</strong>（{formatSize(item.size)}）
                  {!busy && (
                    <button type="button" className="eec-remove" onClick={() => handleRemove(index)} aria-label={`移除 ${item.name}`}>
                      移除
                    </button>
                  )}
                </li>
              ))}
            </ul>
            <p className="ncux-card-meta">還有其他要一起交的檔案嗎？可以再加，全部選好再按「確定繳交」。</p>
            <p className="ncux-card-meta">按下「確定繳交」才會真的交出去，交出去之後要修改得到 ee-class 上改。</p>
            <button type="button" className="calendar-export-button" onClick={handleSubmit} disabled={busy}>
              <Icon name="check" />
              <span>{busy ? "繳交中，請稍等..." : "確定繳交"}</span>
            </button>
          </div>
        )}
        {state.message && (
          <p className={`ncux-card-meta${state.status === "error" ? " is-error" : ""}`} role={state.status === "error" ? "alert" : "status"}>
            {state.message}
          </p>
        )}
      </div>
    </div>
  );
}
