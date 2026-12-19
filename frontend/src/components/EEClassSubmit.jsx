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
  const [picked, setPicked] = useState(null); // {name, size, file}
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
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setPicked({ name: file.name, size: file.size, file });
    setState({ status: "idle", message: "" });
  }

  async function handleSubmit() {
    setState({ status: "busy", message: "" });
    try {
      const staged = await stageHomeworkFile(token, picked.file);
      const result = await submitHomework(token, data.homework_id, staged.upload_id);
      setState({ status: "done", message: result.message });
      setPicked(null);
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
        {!done && (
          <label className="calendar-export-button eec-pick">
            <Icon name="upload" />
            <span>{picked ? "換一個檔案" : "選擇要繳交的檔案"}</span>
            <input type="file" onChange={handlePick} disabled={busy} hidden />
          </label>
        )}
        {picked && !done && (
          <div className="eec-confirm">
            <p>
              要把 <strong>{picked.name}</strong>（{formatSize(picked.size)}）繳交到「{data.title}」（{data.course}）。
            </p>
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
