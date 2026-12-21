/**
 * 呼叫 /api/eeclass/download 下載 ee-class 的附件（作業附件、教材）。
 * 跟匯出行事曆一樣用 POST 帶 token，不放在網址上。檔名用後端回的 X-File-Name（附件原本的檔名）。
 */
export async function downloadEEClassFile(token, file) {
  const res = await fetch("/api/eeclass/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: token || "", url: file.url }),
  });
  if (!res.ok) {
    let message = `下載失敗（HTTP ${res.status}），請稍後再試。`;
    try {
      const data = await res.json();
      if (data.detail) message = data.detail;
    } catch {
      // 不是 JSON，用上面的訊息
    }
    throw new Error(message);
  }

  const name = decodeURIComponent(res.headers.get("X-File-Name") || "") || file.name || "ee-class-file";
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return name;
}

/** 把使用者選的檔案先暫存到本機後端（還沒交給 ee-class）。回傳 {upload_id, name, size}。 */
export async function stageHomeworkFile(token, file) {
  const res = await fetch("/api/eeclass/upload", {
    method: "POST",
    headers: {
      "Content-Type": "application/octet-stream",
      "X-Session-Token": token || "",
      "X-File-Name": encodeURIComponent(file.name),
    },
    body: file,
  });
  return readJsonOrThrow(res, "上傳失敗");
}

/** 把暫存的檔案（一個或多個）交到作業。只在使用者按下「確定繳交」之後呼叫。回傳 {message}。 */
export async function submitHomework(token, homeworkId, uploadIds) {
  const res = await fetch("/api/eeclass/submit", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token: token || "", homework_id: homeworkId, upload_ids: [].concat(uploadIds) }),
  });
  return readJsonOrThrow(res, "繳交失敗");
}

async function readJsonOrThrow(res, fallback) {
  if (res.ok) return res.json();
  let message = `${fallback}（HTTP ${res.status}），請稍後再試。`;
  try {
    const data = await res.json();
    if (data.detail) message = data.detail;
  } catch {
    // 不是 JSON，用上面的訊息
  }
  throw new Error(message);
}
