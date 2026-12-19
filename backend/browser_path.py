"""Playwright 要的 Chromium 版本沒裝時，改用 ms-playwright 資料夾裡已經有的其他版本（2026-12-19 加的）。

這台電腦的 venv 是 Playwright 1.61，要找 chromium_headless_shell-1228，但資料夾裡只有 1259，
登入（背景瀏覽器）、爬蟲渲染都會直接失敗。`playwright install chromium` 要下載檔案，所以先退而求其次：
版本差一點，Playwright 的功能（導頁、讀頁面、storage_state）照樣能用。要的版本有裝就照常用，不會動它。
"""

import glob
import os
from pathlib import Path
from typing import Any, Optional

from backend.logging_config import make_print_logger

print = make_print_logger(__name__)


def _browsers_root() -> Path:
    custom = os.getenv("PLAYWRIGHT_BROWSERS_PATH")
    if custom and custom != "0":
        return Path(custom)
    return Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))) / "ms-playwright"


def _newest(pattern: str) -> Optional[str]:
    matches = sorted(glob.glob(str(_browsers_root() / pattern)), key=lambda path: int(path.split("-")[-1].split(os.sep)[0]) if path.split("-")[-1].split(os.sep)[0].isdigit() else 0)
    return matches[-1] if matches else None


def launch_options(playwright: Any, headless: bool = True) -> dict:
    """傳給 chromium.launch(**) 的額外參數：要的版本有裝就是空的，沒裝就指到有裝的版本。"""
    try:
        expected = Path(playwright.chromium.executable_path)
        if expected.exists():
            return {}
    except Exception:
        return {}
    pattern = ("chromium_headless_shell-*/chrome-headless-shell-win64/chrome-headless-shell.exe" if headless
               else "chromium-*/chrome-win*/chrome.exe")
    found = _newest(pattern) or _newest("chromium-*/chrome-win*/chrome.exe")
    if not found:
        return {}
    print(f"[瀏覽器] Playwright 要的版本沒裝（{expected.name}），改用 {found}")
    return {"executable_path": found}
