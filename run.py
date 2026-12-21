"""一鍵啟動開發環境：後端（FastAPI）+ 前端（Vite dev server），並自動開瀏覽器。

用法：
    python run.py

第一次執行、`frontend/node_modules` 還不存在時，會先自動跑 `npm install`
（Node.js 要先裝好：https://nodejs.org，選 LTS 版本即可）。
"""

import os
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
FRONTEND_DIR = os.path.join(PROJECT_DIR, "frontend")
FRONTEND_DEV_URL = "http://localhost:5173"
BACKEND_HEALTH_URL = "http://127.0.0.1:8000/api/health"

# Windows 上剛裝好 Node.js 時，新開的終端機通常就抓得到 PATH，但這支腳本
# 可能是從還沒重開過的終端機/IDE 執行，PATH 還沒刷新——所以額外檢查一下
# 官方安裝程式預設的安裝路徑，找不到 npm 時再退回單純靠 PATH（讓系統的
# 錯誤訊息說明白到底是真的沒裝，還是只是 PATH 沒刷新）。
_NPM_CANDIDATE_DIRS = [r"C:\Program Files\nodejs", r"C:\Program Files (x86)\nodejs"]


def _find_npm() -> str:
    found = shutil.which("npm")
    if found:
        return found
    for candidate_dir in _NPM_CANDIDATE_DIRS:
        candidate = os.path.join(candidate_dir, "npm.cmd" if sys.platform == "win32" else "npm")
        if os.path.exists(candidate):
            return candidate
    raise RuntimeError(
        "找不到 npm，請先安裝 Node.js（https://nodejs.org，選 LTS 版本），"
        "裝完後重新開一個終端機再跑一次 `python run.py`。"
    )


def _wait_for_backend(backend_proc, timeout: float = 90.0) -> bool:
    """等後端開始回應（載入模組跟文件目錄要好幾秒）。太早開瀏覽器，畫面會先顯示「無法連線到後端」而且不會自己重試。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if backend_proc.poll() is not None:
            return False  # 後端自己結束了（例如 8000 被別的程式佔住），錯誤訊息已經印在上面
        try:
            urllib.request.urlopen(BACKEND_HEALTH_URL, timeout=1)
            return True
        except Exception:
            time.sleep(0.3)
    return False


def start():
    npm = _find_npm()

    if not os.path.isdir(os.path.join(FRONTEND_DIR, "node_modules")):
        print("[run.py] 第一次執行，正在安裝前端套件（npm install）...")
        subprocess.run([npm, "install"], cwd=FRONTEND_DIR, check=True)

    print("[run.py] 啟動後端（FastAPI, http://127.0.0.1:8000）...")
    backend_proc = subprocess.Popen([sys.executable, "-m", "backend.main"], cwd=PROJECT_DIR)

    print("[run.py] 等後端準備好...")
    if _wait_for_backend(backend_proc):
        print("[run.py] 後端已準備好。")
    else:
        print("[run.py] 後端沒有在時間內準備好，請看上面的錯誤訊息（常見原因：8000 被舊的程式佔住）。")

    print(f"[run.py] 啟動前端（Vite dev server, {FRONTEND_DEV_URL}）...")
    frontend_proc = subprocess.Popen([npm, "run", "dev"], cwd=FRONTEND_DIR)

    time.sleep(1.5)
    webbrowser.open(FRONTEND_DEV_URL)

    try:
        frontend_proc.wait()
        backend_proc.wait()
    except KeyboardInterrupt:
        print("\n[run.py] 正在關閉所有服務...")
        frontend_proc.terminate()
        backend_proc.terminate()
        frontend_proc.wait()
        backend_proc.wait()


if __name__ == "__main__":
    start()
