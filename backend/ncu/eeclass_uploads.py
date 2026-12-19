"""繳交作業前暫存使用者選的檔案。

流程：畫面上選檔案 -> POST /api/eeclass/upload 存到這裡（只存在本機，還沒送去學校）-> 使用者看過
「要把哪個檔案交到哪份作業」按下確定 -> POST /api/eeclass/submit 才把這個檔案交出去，交完（或失敗）就刪掉。
暫存的檔案綁帳號，別人的 token 拿不到，超過一小時沒用也會刪。
"""

import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from backend.paths import STORAGE_DIR

UPLOAD_DIR = STORAGE_DIR / "eeclass_uploads"
MAX_UPLOAD_BYTES = 100 * 1024 * 1024
KEEP_SECONDS = 3600

_staged: dict[str, dict] = {}


def safe_filename(name: str) -> str:
    """去掉路徑跟 Windows 不能用的字元，保留副檔名。"""
    name = re.sub(r"[\\/:*?\"<>|\x00-\x1f]", "_", (name or "").strip().split("/")[-1].split("\\")[-1])
    name = name.strip(" .") or "file"
    return name[:150]


def _sweep(now: float) -> None:
    for upload_id, item in list(_staged.items()):
        if now - item["time"] > KEEP_SECONDS:
            discard(upload_id)


def stage(username: str, name: str, data: bytes) -> dict:
    """存一個檔案，回傳 {upload_id, name, size}。"""
    if not data:
        raise ValueError("檔案是空的")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("檔案超過 100 MB，請直接到 ee-class 繳交")
    now = time.time()
    _sweep(now)
    upload_id = uuid.uuid4().hex
    folder = UPLOAD_DIR / upload_id
    folder.mkdir(parents=True, exist_ok=True)
    clean = safe_filename(name)
    path = folder / clean
    path.write_bytes(data)
    _staged[upload_id] = {"username": username, "path": path, "name": clean, "size": len(data), "time": now}
    return {"upload_id": upload_id, "name": clean, "size": len(data)}


def get(upload_id: str, username: str) -> Optional[dict]:
    item = _staged.get(upload_id)
    if item is None or item["username"] != username or not item["path"].exists():
        return None
    return item


def discard(upload_id: str) -> None:
    item = _staged.pop(upload_id, None)
    if item:
        shutil.rmtree(item["path"].parent, ignore_errors=True)
