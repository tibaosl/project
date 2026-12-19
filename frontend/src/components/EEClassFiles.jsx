import { useState } from "react";
import { useOptionalSession } from "../context/SessionContext";
import { downloadEEClassFile } from "../api/eeclassFiles";
import Icon from "./Icon";

function FileRow({ file, token }) {
  const [state, setState] = useState({ status: "idle", message: "" });

  async function handleClick() {
    setState({ status: "busy", message: "" });
    try {
      const name = await downloadEEClassFile(token, file);
      setState({ status: "done", message: `已下載 ${name}` });
    } catch (error) {
      setState({ status: "error", message: error.message });
    }
  }

  return (
    <li className="eec-file">
      <button type="button" className="calendar-export-button" onClick={handleClick} disabled={state.status === "busy" || !token}>
        <Icon name="download" />
        <span>{state.status === "busy" ? "下載中..." : file.name}</span>
        {file.size && <small>{file.size}</small>}
      </button>
      {state.message && (
        <p className={`ncux-card-meta${state.status === "error" ? " is-error" : ""}`} role={state.status === "error" ? "alert" : "status"}>
          {state.message}
        </p>
      )}
    </li>
  );
}

/** 對應 kind === "eeclass_files"：作業說明、教材的附件，每個附件一個下載按鈕（POST /api/eeclass/download）。 */
export default function EEClassFiles({ data }) {
  const token = useOptionalSession()?.session?.token;
  return (
    <div className="eec-files">
      <div className="ncux-card-title ncux-with-icon">
        <Icon name="form" size={18} />
        <span>{data.title}</span>
      </div>
      {data.groups.map((group, i) => (
        <div className="ncux-card" key={`${group.heading}-${i}`}>
          {group.heading && <div className="ncux-card-title">{group.heading}</div>}
          {(group.lines || []).map((line) => (
            <p className="ncux-card-meta" key={line}>{line}</p>
          ))}
          {group.files.length > 0 && (
            <ul className="eec-file-list">
              {group.files.map((file) => (
                <FileRow key={file.url} file={file} token={token} />
              ))}
            </ul>
          )}
          {(group.links || []).map((link) => (
            <p className="ncux-card-meta" key={link.url}>
              外部連結：<a href={link.url} target="_blank" rel="noopener noreferrer">{link.label}</a>
            </p>
          ))}
          {group.files.length === 0 && group.empty && <p className="ncux-card-meta">{group.empty}</p>}
        </div>
      ))}
      {data.url && (
        <p className="ncux-card-meta">
          <a href={data.url} target="_blank" rel="noopener noreferrer">在 ee-class 開啟</a>
        </p>
      )}
    </div>
  );
}
