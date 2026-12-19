import asyncio
import json
import os
import re
import unicodedata
import shutil
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)
from playwright_stealth import Stealth

from backend.ncu.activity_tools import get_activity_detail
from backend.ncu.hour_activities import HOUR_ACTIVITY_ROWS_JS, parse_activity_rows
from backend import browser_path
from backend.logging_config import make_print_logger

print = make_print_logger(__name__)

# Portal
PORTAL_LOGIN_URL = "https://portal.ncu.edu.tw/login"
PORTAL_HOME_URL = "https://portal.ncu.edu.tw/"

# 選課系統
REGISTRATION_LOGIN_URL = "https://cis.ncu.edu.tw/Course/main/login"
REGISTRATION_HOME_URL = "https://cis.ncu.edu.tw/Course/main/sign/selectCourse?step=3"

# iNCU 服務櫃台（活動報名、時數 dashboard 等都在這裡）
# 登入方式跟 Portal 共用 SSO：未登入時點 /iNCU/login 會被導去 portal.ncu.edu.tw 登入頁，
# 登入完成後才會被導回 iNCU。
INCU_HOME_URL = "https://cis.ncu.edu.tw/iNCU/home"
INCU_LOGIN_URL = "https://cis.ncu.edu.tw/iNCU/login"
INCU_HOURS_DASHBOARD_URL = "https://cis.ncu.edu.tw/iNCU/messageNotice/dashboard/signupDashboard"
INCU_MY_ACTIVITIES_URL = "https://cis.ncu.edu.tw/iNCU/messageNotice/activityManagement/signup"

# 存登入狀態（等同登入憑證）跟登入用 Chrome 設定檔的地方。刻意放在專案外：
# 專案在 OneDrive 裡，放進來會把憑證同步上雲端，Chrome 設定檔也會一直造成同步衝突。
SESSION_STATE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "NCUXplore"

CHROME_CANDIDATES = [
    Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
]


def _find_chrome() -> Optional[str]:
    for candidate in CHROME_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("google-chrome") or shutil.which("chrome")


def _free_local_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


LOGIN_CHROME_PROFILE = SESSION_STATE_DIR / "chrome_profile"

# 有些網路連不到 Google 字型（fonts.googleapis.com / fonts.gstatic.com），例如開發用的這台
# 電腦，連線要等 21 秒才逾時。Portal 每一頁都會透過 CSS 載入它，瀏覽器要等它失敗頁面才算
# 載入完成，等於每開一頁 Portal 就卡 21 秒（登入流程會開好幾頁，中間卡了快一分鐘）。
# 字型只影響外觀，讓瀏覽器把這兩個網域當成不存在，請求會立刻失敗，不用白等。
# 用啟動參數而不是 context.route()：開了 route 攔截會停用 HTTP 快取，登入用的 Chrome 也不用被攔截。
SKIP_GOOGLE_FONTS_ARG = "--host-resolver-rules=MAP fonts.googleapis.com ~NOTFOUND, MAP fonts.gstatic.com ~NOTFOUND"


# 不需要使用者動手的登入（「記住我」自動登入、本來就是登入狀態）用看不到的 Chrome 視窗跑：
# 一樣是真正的 Chrome（headless 的 Chrome 指紋不同，比較容易被人機驗證擋），只是開在螢幕外面。
# 螢幕外的視窗會被當成被遮住、降低執行速度，所以一起關掉背景節流。
HIDDEN_CHROME_ARGS = [
    "--window-position=-32000,-32000",
    "--disable-backgrounding-occluded-windows",
    "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling",
]
# 要使用者自己登入時開在螢幕上（明確指定位置：Chrome 會記住上次關閉時的位置，也就是螢幕外）
VISIBLE_CHROME_ARGS = ["--window-position=80,60", "--window-size=1100,860"]
# Portal OAuth 同意畫面的按鈕：我們的導回網址不是學校官方網站，按鈕寫「堅決前往」。用「包含」比對，其他是 _handle_oauth_consent_if_present 也認的寫法
OAUTH_CONSENT_BUTTON = re.compile("前往|同意|授權|允許|確認|Authorize|Allow|Accept|Continue")


# 上一個登入用 Chrome 的程序。同一個設定檔同時只能有一個 Chrome：舊的還沒關完就開新的，新開的
# Chrome 會把視窗交給舊的程序就結束，連不上除錯埠（看不到的視窗登入不了、緊接著開看得到的視窗時會遇到）。
# 關的時候不等，下次要開才等它結束，登入成功時就不用多等這零點幾秒。
_previous_login_chrome: Optional[subprocess.Popen] = None


async def _launch_login_chrome(pw: Playwright, chrome: str, hidden: bool = False) -> tuple[Browser, subprocess.Popen]:
    global _previous_login_chrome
    if _previous_login_chrome is not None and _previous_login_chrome.poll() is None:
        try:
            await asyncio.to_thread(_previous_login_chrome.wait, 15)
        except subprocess.TimeoutExpired:
            pass
    port = _free_local_port()
    LOGIN_CHROME_PROFILE.mkdir(parents=True, exist_ok=True)
    process = _previous_login_chrome = subprocess.Popen([
        chrome,
        f"--remote-debugging-port={port}",
        f"--user-data-dir={LOGIN_CHROME_PROFILE}",
        "--no-first-run",
        "--no-default-browser-check",
        SKIP_GOOGLE_FONTS_ARG,
        *(HIDDEN_CHROME_ARGS if hidden else VISIBLE_CHROME_ARGS),
    ])
    for _ in range(30):
        try:
            return await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}"), process
        except Exception:
            await asyncio.sleep(0.5)
    raise RuntimeError(
        "連不上登入用的 Chrome。如果有之前開的登入用 Chrome 視窗，請先關掉再試一次。"
    )


@asynccontextmanager
async def _login_chrome_page(chrome: str, hidden: bool = False):
    """開登入用的真正 Chrome（專案專屬設定檔，不碰使用者平常的 Chrome），接管它的分頁。
    hidden 時視窗開在螢幕外，使用者看不到。

    設定檔會留著，Portal「記住我」的 cookie（29 天）就存在裡面，下次打開就是
    已記住帳號的登入畫面。用完一定要讓 Chrome 正常關閉：強制結束程序的話，
    剛寫入的 cookie 可能還沒存進硬碟，下次就不記得了。
    """
    async with async_playwright() as pw:
        browser, _process = await _launch_login_chrome(pw, chrome, hidden)
        try:
            context = browser.contexts[0]
            page = context.pages[0] if context.pages else await context.new_page()
            # 首頁：已登入就停在首頁，沒登入 Portal 會自己導去登入頁
            await page.goto(PORTAL_HOME_URL)
            yield context, page
        finally:
            try:
                cdp = await browser.new_browser_cdp_session()
                await cdp.send("Browser.close")
            except Exception:
                pass

# 學習護照系統畫面上的四大類別，各自底下的細項子類別「畢業門檻」需要的時數
# （子類別名稱是時數紀錄表格裡實際出現的名稱）。
# 只處理學習護照，不處理軟實力時數（校方目前用不到）。
#
# ⚠️ 重要：細項門檻不能互相流用——例如「其他生活知能」門檻只要 8 小時，
# 就算實際修了 14 小時，多的 6 小時也不能拿去補「自我探索與生涯規劃」的
# 缺口。每個細項都必須「各自」達到自己的門檻，該大類別才算完成
# （這點是使用者用畫面截圖實測驗證過的行為，不是用猜的）。
#
# 這幾組數字是從「儀表板」畫面點進「服務學習」「生活知能」卡片後看到的
# 細項清單（方案1）讀出來的，屬於全校共通的制度規則，不是每個學生會
# 不同的資料，所以直接寫死。「人文藝術」「國際視野」目前沒看到有再往下
# 分細項，視為只有一個跟大類別同名的細項。
# ⚠️ 畫面上另外還有「方案2」，門檻數字可能不同；如果之後發現帳號適用的
# 是方案2，這裡要改成方案2 的數字。
STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS: dict[str, dict[str, float]] = {
    "服務學習": {
        "服務學習課程": 30,
        "校外服務": 10,
    },
    "生活知能": {
        "大一週會": 8,
        "院週會": 4,
        "大一CPR": 5,
        "自我探索與生涯規劃": 10,
        "其他生活知能": 8,
    },
    "人文藝術": {
        "人文藝術": 20,
    },
    "國際視野": {
        "國際視野": 5,
    },
}

# 畢業門檻 / 銀質獎 / 金質獎，每個「大類別」總計各自需要的時數
# （= 該類別底下所有細項門檻的總和，用來對照「儀表板」畫面上的總覽數字）。
# 銀質獎、金質獎目前沒有看到細項層級的拆分畫面，先只留大類別總數參考用。
STUDY_PASSPORT_MILESTONES = {
    "服務學習": {"畢業門檻": 40, "銀質獎": 65, "金質獎": 90},
    "生活知能": {"畢業門檻": 35, "銀質獎": 60, "金質獎": 85},
    "人文藝術": {"畢業門檻": 20, "銀質獎": 45, "金質獎": 70},
    "國際視野": {"畢業門檻": 5, "銀質獎": 30, "金質獎": 55},
}

async def parse_ncu_schedule_table(
    page: Page,
) -> Optional[list[dict[str, Any]]]:
    """解析中大課務系統的課表表格。

    這個 function 只負責「解析」，不負責登入或開啟 Portal。
    """

    print("[Action Agent] 正在解析課表...")

    if await page.locator("#AutoNumber1").count() == 0:
        # 課務系統的「本學期」是課務組設定的，開始選下學期的課之後會跳過去，這頁就只剩一行「查無任何修課紀錄」
        body = await page.evaluate("document.body ? document.body.innerText : ''")
        empty = re.search(r"本學期\((\d{4})\)查無任何修課紀錄", body)
        if empty:
            raise NoCoursesRecordedError(empty.group(1))
    await page.wait_for_selector("#AutoNumber1", timeout=10000)

    schedule_matrix = await page.evaluate(
        """() => {
            const table = document.querySelector("#AutoNumber1");
            if (!table) return null;

            const matrix = [];
            const rows = table.querySelectorAll("tr");

            rows.forEach((tr, rowIndex) => {
                if (!matrix[rowIndex]) matrix[rowIndex] = [];
                let colIndex = 0;

                tr.querySelectorAll("td, th").forEach(cell => {
                    while (matrix[rowIndex][colIndex] !== undefined) {
                        colIndex++;
                    }

                    const rowspan = parseInt(
                        cell.getAttribute("rowspan") || "1",
                        10
                    );

                    const colspan = parseInt(
                        cell.getAttribute("colspan") || "1",
                        10
                    );

                    const text = cell.innerText.trim();

                    for (let r = 0; r < rowspan; r++) {
                        for (let c = 0; c < colspan; c++) {
                            const targetRow = rowIndex + r;

                            if (!matrix[targetRow]) {
                                matrix[targetRow] = [];
                            }

                            matrix[targetRow][colIndex + c] = text;
                        }
                    }

                    colIndex += colspan;
                });
            });

            return matrix;
        }"""
    )

    if not schedule_matrix:
        print("[Action Agent] 找不到表格")
        return None

    if len(schedule_matrix) < 2:
        print("[Action Agent] 表格資料不足，無法解析。")
        return []

    headers = schedule_matrix[0]
    parsed_courses = []

    for row in schedule_matrix[1:]:
        if not row or len(row) < 3:
            continue

        period_name = str(row[1]).strip() if row[1] else ""

        time_slot = (
            str(row[2]).replace("\n", " ").strip()
            if row[2]
            else ""
        )

        if not period_name:
            continue

        for day_idx in range(3, len(headers)):
            if day_idx >= len(row):
                continue

            day_name = (
                str(headers[day_idx]).strip()
                if headers[day_idx]
                else f"未知星期({day_idx})"
            )

            cell_content = row[day_idx]

            if cell_content and str(cell_content).strip():
                course_lines = [
                    line.strip()
                    for line in cell_content.split("\n")
                    if line.strip()
                ]

                parsed_courses.append(
                    {
                        "day": day_name,
                        "period": period_name,
                        "time": time_slot,
                        "raw_content": str(cell_content),
                        "details": course_lines,
                    }
                )

    print(
        f"\n[Action Agent] 成功解析課表！"
        f"共擷取到 {len(parsed_courses)} 個有課的時段區塊：\n"
    )

    print("=================== 個人課表清單 ===================")

    for item in parsed_courses:
        print(
            f"{item['day']} {item['period']} "
            f"({item['time']})"
        )

        for line in item["details"]:
            print(f"   └─ {line}")

        print("-" * 50)

    return parsed_courses


class NoCoursesRecordedError(RuntimeError):
    """課務系統的「本學期」查不到任何修課紀錄（通常是它已經換到還沒開始的下學期）。"""

    def __init__(self, semester: str):
        super().__init__(f"課務系統的本學期（{semester}）查無任何修課紀錄")
        self.semester = semester


class RegistrationUnavailableError(RuntimeError):
    """選課系統登不進去或目前不能用。

    選課系統跟 Portal 是分開登入的，這種錯誤不代表 Portal 登入失效，
    呼叫端不用因此把整個 session 關掉重登。
    """


# 選課系統沒登入時打開選課頁，網址不會被導回登入頁，而是停在原網址顯示這段提示
REGISTRATION_RELOGIN_HINT = "需要重新登入"


class NCUSession:
    """管理一次 NCU session。

    Portal 與選課系統是兩個獨立網站，因此分別登入：

    1. Portal
       https://portal.ncu.edu.tw/login

    2. 選課系統
       https://cis.ncu.edu.tw/Course/main/login

    Portal page、課務系統 page、選課系統 page
    都使用同一個 BrowserContext，但登入狀態彼此獨立。
    """

    def __init__(self, username: str, password: str, reuse_saved_state: bool = False):
        """`reuse_saved_state=True` 會沿用硬碟上存的登入狀態、跳過密碼驗證，
        只能給本機開發腳本用；/api/login 這種要驗證身分的入口絕對不能開。"""
        self.username = username
        self.password = password
        self.reuse_saved_state = reuse_saved_state
        self._user_agent: Optional[str] = None
        self._logged_in = False

        self.playwright: Optional[Playwright] = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None

        # Portal
        self.page: Optional[Page] = None

        # 課務系統
        self.course_mgr_page: Optional[Page] = None

        # 選課系統
        self.registration_page: Optional[Page] = None

        # iNCU 服務櫃台（活動報名、時數 dashboard）
        self.incu_page: Optional[Page] = None

    async def __aenter__(self):
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

    async def start(self):
        """登入 Portal 並建立背景 BrowserContext。"""

        self.playwright = await async_playwright().start()
        # 降低被 reCAPTCHA 判定成自動化程式的機率（不會自動解驗證）；
        # 語言要跟 new_context 的 locale 一致，不然前後不一致反而可疑。
        Stealth(navigator_languages_override=("zh-TW", "zh")).hook_playwright_context(
            self.playwright
        )

        try:
            # 背景爬蟲用的 browser，拿登入好的 storage_state 繼續跑，維持 headless。
            self.browser = await self.playwright.chromium.launch(
                headless=True, args=[SKIP_GOOGLE_FONTS_ARG], **browser_path.launch_options(self.playwright)
            )

            saved = self._read_saved_state() if self.reuse_saved_state else None
            if saved is not None and await self._open_background_portal(*saved):
                print("[Action Agent] 沿用上次存下的登入狀態，不需要重新登入。")
            else:
                if saved is not None:
                    print("[Action Agent] 上次存下的登入狀態已失效，重新登入...")
                login_state, user_agent = await self._login_interactively()

                print("[Action Agent] 啟動背景隱形爬蟲...")
                if not await self._open_background_portal(login_state, user_agent):
                    raise RuntimeError(
                        "Cookie 傳遞失敗，背景瀏覽器被踢回 Portal 登入頁面！"
                    )

            self._logged_in = True
            if self.reuse_saved_state:
                await self._save_state()
        except Exception:
            # 登入或背景 session 建立過程中途失敗（帳密錯誤、逾時、cookie
            # 傳遞失敗...），playwright driver／browser／context 可能已經
            # 起了一部分，這裡統一收尾，不要留下沒人清的背景 process
            # （呼叫端只會拿到例外，不會知道要另外呼叫 close()）。
            await self.close()
            raise

        print("[Action Agent] Portal session 建立完成。")

    async def _open_background_portal(self, login_state, user_agent: str) -> bool:
        """用 storage_state 開背景 context 並進 Portal 首頁；被踢回登入頁回傳 False。"""
        if self.context is not None:
            await self.context.close()

        self.context = await self.browser.new_context(
            storage_state=login_state,
            viewport={"width": 1920, "height": 1080},
            user_agent=user_agent,
            locale="zh-TW",
        )
        self.page = await self.context.new_page()
        await self.page.goto(PORTAL_HOME_URL)
        await self.page.wait_for_load_state("networkidle")

        if "login" in self.page.url:
            return False
        self._user_agent = user_agent
        return True

    def _state_file(self) -> Path:
        safe_name = re.sub(r"[^\w-]", "_", self.username)
        return SESSION_STATE_DIR / f"{safe_name}.json"

    def _read_saved_state(self):
        try:
            data = json.loads(self._state_file().read_text(encoding="utf-8"))
            return data["storage_state"], data["user_agent"]
        except (OSError, ValueError, KeyError):
            return None

    async def _save_state(self):
        SESSION_STATE_DIR.mkdir(exist_ok=True)
        data = {
            "storage_state": await self.context.storage_state(),
            "user_agent": self._user_agent,
        }
        self._state_file().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    async def _login_with_real_chrome(self):
        """帳密登入遇到驗證時的備援：在真正的 Chrome 讓使用者自己登入，再接過登入狀態。

        Playwright 自己開的瀏覽器常被 reCAPTCHA 判成高風險，連真人都解不過；
        一般 Chrome 沒有這個問題。找不到 Chrome 回傳 None。
        """
        chrome = _find_chrome()
        if chrome is None:
            return None

        # 有密碼表示是背景帳密登入被驗證擋下才來這裡，一定要使用者動手，直接開看得到的視窗
        login_state, user_agent, _ = await self._portal_login_in_chrome(chrome, try_hidden=not self.password)
        print("[Action Agent] 已從 Chrome 取得登入狀態，準備轉入背景執行...")
        return login_state, user_agent

    async def _portal_login_in_chrome(
        self, chrome: str, try_hidden: bool = True, report=None, after_login=None,
    ):
        """在登入用的 Chrome 登入 Portal，回傳 (login_state, user_agent, after_login 的結果)。

        先開看不到的視窗：已經是登入狀態、或「記住我」按一下就登入的話，使用者完全不會
        看到 Chrome。要使用者自己輸入帳密或過驗證時，才關掉它、改開看得到的視窗。
        report(文字) 回報進度給使用者看。after_login(context, page, login_state, user_agent)
        在 Chrome 關掉之前執行，可以接著用這個已經登入的 Chrome 做事（例如 OAuth 授權）。
        """
        report = report or (lambda _text: None)
        for hidden in ((True, False) if try_hidden else (False,)):
            if not hidden:
                report("需要你自己登入：請在跳出的 Chrome 視窗登入 Portal（有驗證就勾選「我不是機器人」），"
                       "完成後會自動回到這裡。「記住我」已經幫你勾好，29 天內不用再輸入密碼")
            async with _login_chrome_page(chrome, hidden=hidden) as (context, page):
                if not await self._wait_for_chrome_portal_login(page, allow_manual=not hidden):
                    print("[Action Agent] 需要你自己登入 Portal，改開看得到的 Chrome 視窗...")
                    continue
                login_state = await context.storage_state()
                user_agent = await page.evaluate("navigator.userAgent")
                extra = await after_login(context, page, login_state, user_agent) if after_login else None
                return login_state, user_agent, extra
        raise RuntimeError("Portal 登入失敗：Chrome 視窗沒有完成登入。")

    async def start_via_chrome(self, authorization_url: str, redirect_uri: str, report=None) -> str:
        """不經過我們的網站輸入密碼：在真正的 Chrome 裡登入 Portal（記得帳號就在看不到的視窗
        自動完成，要使用者動手才開看得到的），接著在同一個已經登入的 Chrome 跑我們的 OAuth 授權，
        同時把登入狀態接到背景爬蟲。report(文字) 回報進度給使用者看。

        2026-10 量過：原本是 Chrome 登入、關掉、開背景瀏覽器、再到背景跑授權，一步一步來，
        從按登入到拿到授權碼約 8 秒。背景瀏覽器跟 Chrome 一起開、授權跟接登入狀態同時做之後快了一半。

        回傳 Portal 導回 `redirect_uri` 的完整網址（含 code/state），由呼叫端
        拿去跟官方 API 換身分——帳號是官方 API 說了算，不是使用者自己填的，
        所以這裡的 self.username 在呼叫端換到身分之前是空的。
        """
        report = report or (lambda _text: None)
        chrome = _find_chrome()
        if chrome is None:
            raise RuntimeError("找不到 Google Chrome，請先安裝 Chrome，或改用帳號密碼手動登入。")

        report("正在背景登入 Portal")

        async def launch_background_browser():
            self.playwright = await async_playwright().start()
            Stealth(navigator_languages_override=("zh-TW", "zh")).hook_playwright_context(
                self.playwright
            )
            return await self.playwright.chromium.launch(
                headless=True, args=[SKIP_GOOGLE_FONTS_ARG], **browser_path.launch_options(self.playwright)
            )

        # 背景瀏覽器跟登入用的 Chrome 互不相干，一起開
        launching = asyncio.create_task(launch_background_browser())

        async def authorize_and_hand_over(context, page, login_state, user_agent):
            report("已登入 Portal，正在確認身分")
            self.browser = await launching
            redirect_url, handed_over = await asyncio.gather(
                self._authorize_in_browser(context, page, authorization_url, redirect_uri),
                self._open_background_portal(login_state, user_agent),
            )
            if not handed_over:
                raise RuntimeError("Cookie 傳遞失敗，背景瀏覽器被踢回 Portal 登入頁面！")
            return redirect_url

        try:
            _, _, redirect_url = await self._portal_login_in_chrome(
                chrome, report=report, after_login=authorize_and_hand_over
            )
            self._logged_in = True
        except Exception:
            if self.browser is None:
                try:
                    self.browser = await launching  # 讓 close() 一起收掉，不要留下沒人關的背景瀏覽器
                except Exception:
                    pass
            await self.close()
            raise

        print("[Action Agent] Portal session 建立完成（Chrome 登入）。")
        return redirect_url

    async def _wait_for_chrome_portal_login(self, page: Page, allow_manual: bool = True) -> bool:
        """等 Chrome 裡的 Portal 登入完成，回傳 True。allow_manual=False（看不到的視窗）時，
        遇到要使用者自己輸入帳密或過驗證的情況回傳 False，由呼叫端改開看得到的視窗。"""
        username_box = page.get_by_role("textbox", name="帳號")
        password_box = page.get_by_role("textbox", name="密碼")
        home_marker = page.get_by_text("學生服務", exact=False).first
        login_button = page.get_by_role("button", name="登入 Portal")

        # 首頁或登入頁的東西一出現就往下走，不等整頁網路靜止（Portal 首頁要多等快一秒）
        try:
            await home_marker.or_(login_button).or_(username_box).first.wait_for(timeout=30000)
        except PlaywrightTimeoutError:
            pass
        if await home_marker.is_visible():
            print("[Action Agent] 登入用的 Chrome 還是登入狀態，不需要重新登入。")
            return True

        if not allow_manual:
            if not await self._click_remembered_login(page, password_box):
                return False
            print("[Action Agent] Portal 記得這個帳號（「記住我」），已在背景自動按下登入。")
            if await self._wait_for_login_outcome(page, home_marker, login_button) != "home":
                return False
            await page.wait_for_load_state("networkidle")
            return True

        if self.password:
            try:
                if await username_box.is_visible():
                    await self._fill_credentials(username_box, password_box)
            except Exception:
                pass

        if await self._click_remembered_login(page, password_box):
            print("[Action Agent] Portal 記得這個帳號（「記住我」），已自動按下登入。")
        else:
            await self._check_remember_me(page)
            print(
                "\n=======================================================\n"
                "[Action Agent 暫停]\n"
                "請在 Chrome 視窗裡完成 Portal 登入（有驗證就勾選「我不是機器人」再按登入），\n"
                "登入成功後程式會自動接手，Chrome 視窗會自己關掉。「記住我」已經幫你勾好，\n"
                "之後 29 天內不用再輸入密碼。系統將等待 3 分鐘...\n"
                "=======================================================\n"
            )
        if not await self._wait_for_manual_login(
            page, home_marker, username_box, password_box, timeout_ms=180000
        ):
            raise RuntimeError("Portal 登入失敗：3 分鐘內沒有在 Chrome 視窗完成登入。")
        await page.wait_for_load_state("networkidle")
        return True

    async def _click_remembered_login(self, page: Page, password_box) -> bool:
        """Portal「記住我」生效時，登入頁只剩帳號跟登入按鈕、沒有密碼欄；沒有驗證就直接按。"""
        try:
            login_button = page.get_by_role("button", name="登入 Portal")
            if (
                await password_box.is_visible()
                or not await login_button.is_visible()
                or await self._captcha_challenge_present(page)
            ):
                return False
            await login_button.click()
            return True
        except Exception:
            return False

    async def _check_remember_me(self, page: Page):
        try:
            remember_me = page.get_by_role("checkbox", name=re.compile("記住我"))
            if await remember_me.is_visible() and not await remember_me.is_checked():
                await remember_me.check()
        except Exception:
            pass

    async def _authorize_in_browser(
        self, context: BrowserContext, page: Page, authorization_url: str, redirect_uri: str
    ) -> str:
        """在已登入 Portal 的瀏覽器裡走 OAuth 授權，記下導回 redirect_uri 的網址（含 code）。

        用 request 事件而不是 context.route()：Portal 是用 302 導回來的，
        route 對「跳轉後」的請求不會觸發，request 事件則每一跳都會觸發。
        """
        captured: asyncio.Future = asyncio.get_running_loop().create_future()

        def _on_request(request):
            if request.url.startswith(redirect_uri) and not captured.done():
                captured.set_result(request.url)

        context.on("request", _on_request)
        try:
            try:
                await page.goto(authorization_url, wait_until="domcontentloaded")
            except Exception:
                if not captured.done():
                    raise

            # 同意畫面的按鈕一出現就按。iNCU 用的 _handle_oauth_consent_if_present 會先等整頁網路靜止、
            # 按完再等一次，登入時多花兩秒多。按了 2 秒還停在同意畫面（例如按鈕的程式還沒載入）就再按一次。
            clicked_at = None
            for tick in range(150):
                if captured.done():
                    return captured.result()
                if "oauth2/authorization" in page.url and (clicked_at is None or tick - clicked_at >= 10):
                    if await self._click_oauth_consent(page):
                        clicked_at = tick
                await page.wait_for_timeout(200)
            raise RuntimeError("Portal OAuth 授權逾時：30 秒內沒有導回 NCUXplore。")
        finally:
            context.remove_listener("request", _on_request)

    async def _click_oauth_consent(self, page: Page) -> bool:
        """按下 Portal OAuth 同意畫面的按鈕（目前是「堅決前往」），沒看到按鈕回傳 False。"""
        for role in ("button", "link"):
            target = page.get_by_role(role, name=OAUTH_CONSENT_BUTTON).first
            try:
                if await target.is_visible():
                    await target.click()
                    return True
            except Exception:
                pass
        return False

    async def _captcha_challenge_present(self, page: Page) -> bool:
        """檢查頁面上是否出現需要使用者手動處理的人機驗證挑戰。

        ⚠️ 這裡的偵測方式是根據 reCAPTCHA/hCaptcha 常見的 DOM 結構寫的
        （驗證用的 iframe，或是核取方塊上有「我不是機器人」字樣），
        還沒有用真實帳號實測過中大 Portal 實際跳出來的驗證畫面長什麼樣、
        什麼條件下才會出現。如果偵測不準（該停卻沒停、或不該停卻一直
        停在那裡），需要對照實際畫面調整這裡的判斷條件。
        """

        try:
            challenge_iframe = page.locator(
                'iframe[title*="recaptcha" i], iframe[title*="captcha" i], '
                'iframe[src*="recaptcha" i], iframe[src*="hcaptcha" i]'
            )
            if await challenge_iframe.count() > 0:
                return True

            challenge_checkbox = page.get_by_role(
                "checkbox", name="我不是機器人"
            )
            if await challenge_checkbox.count() > 0:
                return True

        except Exception:
            # 偵測本身失敗時，寧可保守當作「有挑戰」，停下來讓使用者確認，
            # 也不要在不確定的情況下悶著頭自動送出登入。
            return True

        return False

    async def _fill_credentials(self, username_box, password_box):
        if await username_box.input_value() != self.username:
            await username_box.fill(self.username)
        await password_box.fill(self.password)

    async def _challenge_appears(self, page: Page, timeout_ms: int = 2000) -> bool:
        """驗證框是非同步載入的，按登入前輪詢一小段時間再下結論。"""
        for _ in range(timeout_ms // 500):
            if await self._captcha_challenge_present(page):
                return True
            await page.wait_for_timeout(500)
        return False

    async def _wait_for_manual_login(
        self, page: Page, home_marker, username_box, password_box,
        timeout_ms: int = 90000,
    ) -> bool:
        """等使用者手動過驗證並按登入；有密碼的話，期間密碼欄被清空就補回帳密（不自動按登入）。"""
        for _ in range(timeout_ms // 500):
            try:
                if await home_marker.is_visible():
                    return True
                if (
                    self.password
                    and await password_box.is_visible()
                    and not await password_box.input_value()
                ):
                    await self._fill_credentials(username_box, password_box)
                    print("[Action Agent] 密碼欄被清空，已自動補回帳密，請重新勾選驗證後按登入。")
            except Exception:
                # 按下登入後頁面跳轉中，元素暫時抓不到是正常的
                pass
            await page.wait_for_timeout(500)
        return False

    async def _wait_for_login_outcome(
        self, page: Page, home_marker, login_button, timeout_ms: int = 20000
    ) -> str:
        """按下登入後輪詢結果，回傳 "home" / "blocked" / "wrong_credentials"。

        驗證挑戰可能在按下登入後過一陣子才出現，也可能是整頁跳轉到驗證頁
        （這時登入按鈕同樣會消失），所以只有真的看到 Portal 首頁才算成功。
        """
        for _ in range(timeout_ms // 500):
            try:
                if await home_marker.is_visible():
                    return "home"
            except Exception:
                pass
            if await self._captcha_challenge_present(page):
                return "blocked"
            await page.wait_for_timeout(500)

        try:
            if await login_button.is_visible():
                return "wrong_credentials"
        except Exception:
            pass
        return "blocked"

    async def _login_interactively(self):
        """完成 Portal 登入。

        預設全程 headless（不會跳出任何瀏覽器視窗）：先在背景嘗試一次，
        按下登入後檢查有沒有跳出人機驗證挑戰——沒有的話就直接在背景把
        登入跑完，使用者完全不會看到瀏覽器視窗。只有真的偵測到需要人工
        處理的驗證挑戰時，才改開一個看得到的瀏覽器視窗、重新跑一次登入
        流程讓使用者手動處理（headless 視窗本來就看不到，沒辦法在裡面
        手動點東西，所以這種情況一定要重開一個看得到的視窗）。
        """
        assert self.playwright is not None

        try:
            result = await self._attempt_portal_login(headless=True)
            if result is not None:
                return result

            print(
                "[Action Agent] 偵測到需要人工處理的人機驗證，背景視窗沒辦法手動操作，"
                "改開 Chrome 視窗讓你自己登入..."
            )
            result = await self._login_with_real_chrome()
            if result is not None:
                return result

            print("[Action Agent] 找不到 Chrome，改用 Playwright 內建瀏覽器開可見視窗...")
            result = await self._attempt_portal_login(headless=False, wait_for_manual_challenge=True)
            if result is None:
                raise RuntimeError("Portal 登入失敗：可見瀏覽器視窗裡的驗證挑戰逾時或未完成。")
            return result

        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f"Portal 登入階段發生錯誤: {exc}"
            ) from exc

    async def _attempt_portal_login(
        self, headless: bool, wait_for_manual_challenge: bool = False
    ):
        """嘗試一次 Portal 登入流程，回傳 (login_state, user_agent)；失敗回傳 None。

        按登入前後偵測到人機驗證時：背景嘗試（`wait_for_manual_challenge=False`）
        直接回傳 None，由呼叫端改開可見視窗；`wait_for_manual_challenge=True`
        則停下來等使用者自己勾選並按登入。
        """
        browser_ui = await self.playwright.chromium.launch(
            headless=headless, args=[SKIP_GOOGLE_FONTS_ARG], **browser_path.launch_options(self.playwright, headless)
        )

        try:
            context_ui = await browser_ui.new_context(locale="zh-TW")
            page_ui = await context_ui.new_page()

            print(f"[Action Agent] 正在開啟中大 Portal...（{'背景，不開視窗' if headless else '可見視窗'}）")

            await page_ui.goto(PORTAL_LOGIN_URL)

            username_box = page_ui.get_by_role("textbox", name="帳號")
            password_box = page_ui.get_by_role("textbox", name="密碼")
            await self._fill_credentials(username_box, password_box)

            login_button = page_ui.get_by_role(
                "button",
                name="登入 Portal",
            )
            home_marker = page_ui.get_by_text("學生服務", exact=False).first

            # 沒勾驗證就按登入，Portal 會把密碼欄清空，所以有驗證框就不要自己按。
            if await self._challenge_appears(page_ui):
                outcome = "blocked"
            else:
                print("[Action Agent] 自動點擊登入...")
                await login_button.click()
                outcome = await self._wait_for_login_outcome(page_ui, home_marker, login_button)

            if outcome == "wrong_credentials":
                raise RuntimeError(
                    "Portal 登入失敗：20 秒內沒有進到首頁、登入表單還在，可能是帳號或密碼錯誤。"
                )

            if outcome == "blocked":
                if not wait_for_manual_challenge:
                    print("[Action Agent] 偵測到人機驗證（或無法辨識的中間頁面），背景模式無法處理，放棄這次嘗試。")
                    return None

                print(
                    "\n=======================================================\n"
                    "[Action Agent 暫停]\n"
                    "偵測到人機驗證，請在剛剛跳出的瀏覽器視窗裡勾選「我不是機器人」\n"
                    "（視需要解題），再手動點擊「登入 Portal」。\n"
                    "帳密已經幫你填好；如果密碼欄被清空，程式會自動補回，不用重打。\n"
                    "系統將等待 90 秒...\n"
                    "=======================================================\n"
                )
                if not await self._wait_for_manual_login(
                    page_ui, home_marker, username_box, password_box
                ):
                    return None

            print("[Action Agent] Portal 登入成功！")
            print("[Action Agent] 正在檢查是否有「修改密碼」提示...")

            try:
                cancel_btn = page_ui.get_by_role(
                    "button",
                    name="關閉",
                )

                await cancel_btn.wait_for(
                    state="visible",
                    timeout=2000,
                )

                await cancel_btn.click()

                await page_ui.wait_for_timeout(1000)

            except Exception:
                pass

            print(
                "[Action Agent] 等待 Portal 首頁載入完成，"
                "寫入憑證..."
            )

            await page_ui.wait_for_load_state("networkidle")

            real_user_agent = await page_ui.evaluate(
                "navigator.userAgent"
            )

            login_state = await context_ui.storage_state()

            print(
                "[Action Agent] 已擷取登入憑證，準備轉入背景執行..."
            )

            return login_state, real_user_agent

        finally:
            await browser_ui.close()

    async def open_portal(self) -> Page:
        """取得已登入的 Portal page。"""

        if self.page is None:
            raise RuntimeError(
                "PortalSession 尚未啟動，請先呼叫 start()。"
            )

        return self.page

    async def open_course_system(self) -> Page:
        """從 Portal 導航至課務系統，並回傳課務系統 page。

        課務系統仍然維持原本從 Portal 進入的方式。
        """

        if self.page is None:
            raise RuntimeError(
                "PortalSession 尚未啟動，請先呼叫 start()。"
            )

        if self.context is None:
            raise RuntimeError(
                "BrowserContext 尚未建立。"
            )

        if self.course_mgr_page is not None:
            return self.course_mgr_page

        print("[Action Agent] 正在背景導航至課務系統...")

        await self.page.get_by_text(
            "學生服務",
            exact=False,
        ).first.click()

        await self.page.wait_for_timeout(200)

        await self.page.get_by_text(
            "教務相關服務",
            exact=False,
        ).first.click()

        await self.page.wait_for_timeout(200)

        async with self.context.expect_page() as new_page_info:
            await self.page.get_by_text(
                "課務系統",
                exact=False,
            ).first.click()

        self.course_mgr_page = await new_page_info.value

        await self.course_mgr_page.wait_for_load_state(
            "networkidle"
        )

        return self.course_mgr_page

    async def open_registration_system(self) -> Page:
        """直接登入獨立的 NCU 選課系統。

        選課系統與 Portal 完全獨立：

        /Course/main/login
            ↓
        account + passwd
            ↓
        登入
            ↓
        /Course/main/sign/selectCourse?step=3
        """

        if self.context is None:
            raise RuntimeError(
                "BrowserContext 尚未建立，請先呼叫 start()。"
            )

        # 已經建立過選課 page，就直接重用
        if self.registration_page is not None:
            if not self.registration_page.is_closed():
                return self.registration_page

        # 選課系統只收帳號密碼、沒有 Portal SSO；用 Chrome 登入的 session 沒有密碼，
        # 硬登只會失敗，直接講清楚比較好
        if not self.password:
            raise RegistrationUnavailableError(
                "選課系統跟 Portal 是分開登入的，只接受帳號密碼；"
                "目前是用 Chrome 視窗登入 Portal，程式沒有密碼可以登入選課系統，"
                "所以暫時無法查詢選課系統的課程。"
            )

        print(
            "[Action Agent] 正在開啟 NCU 選課系統登入頁..."
        )

        self.registration_page = await self.context.new_page()

        page = self.registration_page

        # ========================================================
        # 1. 開啟登入頁
        # ========================================================

        await page.goto(
            REGISTRATION_LOGIN_URL,
            wait_until="networkidle",
        )

        print(
            "[Registration] 登入頁 URL:",
            page.url,
        )

        # ========================================================
        # 2. 確認帳號密碼欄位存在
        # ========================================================

        account_input = page.locator(
            'input[name="account"]'
        )

        password_input = page.locator(
            'input[name="passwd"]'
        )

        await account_input.wait_for(
            state="visible",
            timeout=10000,
        )

        await password_input.wait_for(
            state="visible",
            timeout=10000,
        )

        print(
            "[Registration] 找到帳號 / 密碼欄位"
        )

        # ========================================================
        # 3. 填寫帳號
        # ========================================================

        await account_input.fill(
            self.username
        )

        # ========================================================
        # 4. 填寫密碼
        # ========================================================

        await password_input.fill(
            self.password
        )

        print(
            "[Registration] 帳號密碼已填入"
        )

        # ========================================================
        # 5. 點擊登入
        #
        # HTML:
        #
        # <input
        #     type="submit"
        #     name="submit"
        #     value="登入"
        #     tabindex="3"
        # >
        # ========================================================

        login_button = page.locator(
            'input[type="submit"][name="submit"][value="登入"]'
        )

        await login_button.wait_for(
            state="visible",
            timeout=5000,
        )

        print(
            "[Registration] 正在按下「登入」..."
        )

        await login_button.click()

        # ========================================================
        # 6. 等待登入請求完成
        # ========================================================

        try:
            await page.wait_for_load_state(
                "networkidle",
                timeout=15000,
            )
        except Exception:
            print(
                "[Registration] networkidle timeout，"
                "繼續檢查頁面..."
            )

        await page.wait_for_timeout(1000)

        print(
            "[Registration] 登入後 URL:",
            page.url,
        )

        # ========================================================
        # 7. 印出登入後頁面基本資訊
        #
        # 這部分是為了 debug。
        # ========================================================

        print(
            "[Registration] 登入後 Title:",
            await page.title(),
        )

        print(
            "[Registration] 登入後是否仍有 account 欄位:",
            await page.locator(
                'input[name="account"]'
            ).count(),
        )

        print(
            "[Registration] 登入後是否仍有 passwd 欄位:",
            await page.locator(
                'input[name="passwd"]'
            ).count(),
        )

        # ========================================================
        # 8. 不再直接用 URL 判斷登入成功
        #
        # 即使登入後仍然是：
        #
        # /Course/main/login
        #
        # 也先不要判定失敗。
        # ========================================================

        print(
            "[Registration] 嘗試直接進入選課頁..."
        )

        await page.goto(
            REGISTRATION_HOME_URL,
            wait_until="networkidle",
        )

        await page.wait_for_timeout(1000)

        print(
            "[Registration] 選課頁導向後 URL:",
            page.url,
        )

        print(
            "[Registration] 選課頁 Title:",
            await page.title(),
        )

        # ========================================================
        # 9. 判斷是否真的被踢回登入頁
        #
        # 沒登入成功時不一定會被導回 /Course/main/login：
        # 選課頁常常停在原網址，只顯示「您可能因為閒置時間過長,
        # 需要重新登入」，所以也要看頁面文字。
        # ========================================================

        body_text = await page.locator("body").inner_text()

        if (
            "/Course/main/login" in page.url
            or REGISTRATION_RELOGIN_HINT in body_text
        ):

            print(
                "[Registration] 進入選課頁後仍被導回登入頁"
            )

            # Debug 資訊
            print(
                "[Registration] 最終 URL:",
                page.url,
            )

            print(
                "[Registration] 最終 Title:",
                await page.title(),
            )

            print(
                "[Registration] account 欄位數量:",
                await page.locator(
                    'input[name="account"]'
                ).count(),
            )

            print(
                "[Registration] passwd 欄位數量:",
                await page.locator(
                    'input[name="passwd"]'
                ).count(),
            )

            # 把登入頁 HTML 前面一部分印出來
            print(
                "\n========== 選課系統目前頁面內容 ==========\n"
            )

            print(body_text[:3000])

            print(
                "\n===========================================\n"
            )

            # 失敗的分頁不要留著，不然下次會被當成已登入直接重用
            await page.close()
            self.registration_page = None

            raise RegistrationUnavailableError(
                "選課系統登入失敗：帳號密碼可能不正確，"
                "或選課系統目前不開放登入。"
            )

        # ========================================================
        # 10. 確認確實進入 selectCourse
        # ========================================================

        if "selectCourse" not in page.url:

            print(
                "[Registration] 沒有進入預期的 selectCourse 頁面"
            )

            print(
                "[Registration] 目前 URL:",
                page.url,
            )

            raise RuntimeError(
                "選課系統登入後沒有進入預期的選課頁面。"
                f"目前 URL: {page.url}"
            )

        print(
            "[Registration] "
            "========================================"
        )

        print(
            "[Registration] 選課系統登入成功！"
        )

        print(
            "[Registration] "
            "已進入 selectCourse?step=3"
        )

        print(
            "[Registration] URL:",
            page.url,
        )

        print(
            "[Registration] "
            "========================================"
        )

        return page

    async def open_incu_home(self) -> Page:
        """開啟 iNCU 服務櫃台首頁（活動報名、時數等都在這個系統底下）。

        iNCU 跟 Portal 共用 SSO，理論上 Portal 登入完成後直接開 iNCU
        網址就會是已登入狀態；如果偵測到被導回 Portal 登入頁，
        會嘗試用同一組帳密重新跑一次登入流程。
        """

        if self.context is None:
            raise RuntimeError(
                "BrowserContext 尚未建立，請先呼叫 start()。"
            )

        if self.incu_page is not None and not self.incu_page.is_closed():
            return self.incu_page

        print("[Action Agent] 正在開啟 iNCU 服務櫃台...")

        self.incu_page = await self.context.new_page()
        page = self.incu_page

        # 報名/取消報名這類操作，網頁可能會跳出瀏覽器原生的 confirm() 對話框
        # （例如「確定要取消報名嗎？」）。Playwright 預設會自動按「取消」，
        # 導致點擊看起來成功但實際上什麼事都沒發生（畫面完全沒變）。
        # 這裡註冊一個 handler，讓所有跳出來的對話框都自動按「確定」。
        async def _auto_accept_dialog(dialog):
            print(f"[iNCU] 偵測到瀏覽器對話框「{dialog.message}」，自動按下確定。")
            await dialog.accept()

        page.on("dialog", _auto_accept_dialog)

        await page.goto(INCU_HOME_URL, wait_until="networkidle")

        await self._handle_oauth_consent_if_present(page)

        if "login" in page.url:
            print(
                "[iNCU] SSO session 未生效，偵測到被導回登入頁，"
                "嘗試重新登入..."
            )
            await self._login_on_page(page)
            await page.goto(INCU_HOME_URL, wait_until="networkidle")
            await self._handle_oauth_consent_if_present(page)

            if "login" in page.url:
                raise RuntimeError(
                    "iNCU 登入失敗：登入後仍被導回登入頁。"
                )

        print(f"[iNCU] 已進入服務櫃台，URL: {page.url}")

        return page

    async def _login_on_page(self, page: Page):
        """處理背景 context 執行中途 SSO session 過期、被導回 Portal 登入頁的情況
        （例如 iNCU token 過期）。

        背景 context 本身全程 headless（看不到，沒辦法在裡面手動處理人機驗證），
        所以不直接在傳入的 `page` 上操作，而是複用啟動時的登入流程：有密碼就走
        `_login_interactively()`（先背景嘗試，遇到驗證改開 Chrome），Chrome 登入
        的 session 沒有密碼就直接開 Chrome 讓使用者登入。拿到新的登入憑證後，
        把 cookies 灌回目前這個背景 context，讓 `page` 之後的請求自然帶上新
        session（呼叫端會自行重新導航，這裡不需要處理導航）。
        """
        assert self.playwright is not None
        if self.context is None:
            raise RuntimeError("BrowserContext 尚未建立，無法重新登入。")

        print("[Action Agent] iNCU/Portal SSO 需要重新驗證，準備重新登入...")

        if self.password:
            result = await self._login_interactively()
        else:
            # Chrome 登入的 session 沒有密碼，只能再請使用者到 Chrome 視窗登入一次
            result = await self._login_with_real_chrome()
            if result is None:
                raise RuntimeError("SSO 重新登入失敗：找不到 Google Chrome，請重新登入 NCUXplore。")

        login_state, _real_user_agent = result

        await self.context.add_cookies(login_state["cookies"])

        # cookies 之外，storage_state() 拿到的 origins（localStorage）沒辦法
        # 用一個 API 直接灌回既有 context——只能開一個該 origin 的分頁實際
        # 執行 script 寫進去。_login_interactively() 啟動時是靠 new_context(
        # storage_state=...) 一次到位帶進 cookies + origins，這裡是中途
        # 補登，只能用這個比較笨的方式補上同樣的東西。
        origins = login_state.get("origins")
        if origins:
            await self._restore_origin_storage(origins)

        print("[Action Agent] 已取得新的登入憑證並套用到背景 session。")

    async def _restore_origin_storage(self, origins: list[dict]):
        """把 storage_state() 裡的 origins（每個 origin 各自的 localStorage）
        套用到目前的背景 context。"""
        for origin_entry in origins:
            origin_url = origin_entry.get("origin")
            local_storage_items = origin_entry.get("localStorage") or []
            if not origin_url or not local_storage_items:
                continue

            restore_page = await self.context.new_page()
            try:
                await restore_page.goto(origin_url, wait_until="domcontentloaded")
                await restore_page.evaluate(
                    """(items) => {
                        for (const { name, value } of items) {
                            localStorage.setItem(name, value);
                        }
                    }""",
                    local_storage_items,
                )
            except Exception as exc:
                print(f"[Action Agent] 補寫 {origin_url} 的 localStorage 時發生錯誤（不影響 cookies 已經套用成功）：{exc}")
            finally:
                await restore_page.close()

    async def _handle_oauth_consent_if_present(self, page: Page):
        """處理 iNCU 部分子系統（例如時數 dashboard）額外要求的 OAuth2 授權同意畫面。

        這個畫面跟一般 Portal SSO 不同，是走
        portal.ncu.edu.tw/oauth2/authorization?... 的授權碼流程，
        會要求同意分享 identifier / 姓名 / 學號 / 系所等資料，
        需要手動按下同意按鈕才會導回原本要去的頁面。
        """

        if "oauth2/authorization" not in page.url:
            return

        print(f"[iNCU] 偵測到 OAuth2 授權同意畫面：{page.url}")

        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(500)

        candidate_texts = [
            "前往", "同意", "授權", "允許", "確認", "同意並繼續",
            "Authorize", "Allow", "Accept", "Continue",
        ]

        clicked = False
        for text in candidate_texts:
            btn = page.get_by_role("button", name=text)
            if await btn.count() > 0:
                print(f"[iNCU] 點擊授權按鈕：「{text}」")
                await btn.first.click()
                clicked = True
                break

            link_btn = page.get_by_role("link", name=text)
            if await link_btn.count() > 0:
                print(f"[iNCU] 點擊授權連結：「{text}」")
                await link_btn.first.click()
                clicked = True
                break

        if not clicked:
            body_text = await page.locator("body").inner_text()
            buttons = await page.locator(
                "button, input[type=submit], a.btn, a[role=button]"
            ).all_inner_texts()

            print(
                "[iNCU] 找不到預期文字的授權按鈕，需要對照畫面調整按鈕文字清單。\n"
                f"目前頁面上找到的按鈕/連結文字：{buttons}\n"
                f"頁面內容前 1500 字：\n{body_text[:1500]}"
            )

            raise RuntimeError(
                "iNCU 出現 OAuth2 授權同意畫面，但自動化找不到授權按鈕。"
                "請把上面印出的按鈕文字回報，才能加進 candidate_texts。"
            )

        await page.wait_for_load_state("networkidle")
        await page.wait_for_timeout(500)

        if "oauth2/authorization" in page.url:
            raise RuntimeError(
                "點擊授權按鈕後仍停留在 OAuth2 授權畫面，可能該畫面有多個步驟。"
            )

        print(f"[iNCU] 授權完成，導回 URL：{page.url}")

    async def get_hours_dashboard(self) -> dict[str, Any]:
        """取得個人「學習護照」時數，並對照畢業門檻計算還差多少。

        對應網頁：
        https://cis.ncu.edu.tw/iNCU/messageNotice/dashboard/signupDashboard

        只處理學習護照時數，不處理軟實力時數（校方用不到，直接忽略）。

        ⚠️ 細項門檻不能互相流用：例如「生活知能」底下的「其他生活知能」
        門檻只要 8 小時，就算實際修了 14 小時，多出來的 6 小時也不會拿去
        補「自我探索與生涯規劃」的缺口——每個細項都要「各自」達標，
        該大類別才算完成。所以這裡是先算每個細項的達標狀況，
        大類別的數字是細項達標狀況彙總出來的，而不是把細項時數直接加總
        再跟大類別門檻比較。

        回傳內容：
        - categories：依畫面上的四大類別（服務學習/生活知能/人文藝術/國際視野）
          分組，每組含：
            - subcategories：底下每個細項的 confirmed_hours（已核發）、
              pending_hours（待核發）、required（該細項門檻）、
              remaining（還差多少）、passed（是否達標）
            - passed_graduation：底下所有細項是否「全部」達標
            - graduation_required：該大類別的門檻總和（＝所有細項門檻加總）
            - milestones：該大類別的三個等級門檻（畢業門檻/銀質獎/金質獎）
        - graduated：四大類別是否都已達畢業門檻
        - hour_records：解析出來的學習護照時數紀錄清單
        - activities：活動總表的每一個活動跟它的時數、核發狀態（hour_activities.parse_activity_rows）
        - raw_tables：原始表格 cell 資料，供例外狀況時對照除錯
        """

        page = await self.open_incu_home()

        print(f"[iNCU] 正在前往時數 dashboard：{INCU_HOURS_DASHBOARD_URL}")

        await page.goto(INCU_HOURS_DASHBOARD_URL, wait_until="networkidle")

        await self._handle_oauth_consent_if_present(page)

        if "login" in page.url:
            raise RuntimeError(
                "時數 dashboard 需要登入，但目前 session 無效（被導回登入頁）。"
            )

        await page.wait_for_timeout(1000)

        # 逐一取出每個 table 的 cell 資料（而不是整塊 innerText），
        # 這樣不管欄位有沒有留空、縮排多亂，都能照 DOM 結構準確切出每個欄位。
        raw_tables: list[list[list[str]]] = await page.evaluate(
            """() => {
                const tables = Array.from(document.querySelectorAll('table'));
                return tables.map(t =>
                    Array.from(t.querySelectorAll('tr')).map(tr =>
                        Array.from(tr.querySelectorAll('th, td'))
                            .map(cell => cell.innerText.trim())
                    ).filter(row => row.length > 0)
                );
            }"""
        )

        # ------------------------------------------------------------------
        # 畫面上有一個「活動總表」大表格，每列最後一欄內嵌小表格顯示時數，
        # document.querySelectorAll('table') 會把內嵌小表格重複抓一次。
        # 這裡只採用獨立小表格（每列固定 4 欄）的乾淨資料，略過活動總表，
        # 並且只保留「學習護照」（忽略「軟實力」）。
        # ------------------------------------------------------------------
        hour_records: list[dict[str, str]] = []

        for table in raw_tables:
            if not table:
                continue

            first_row_text = "".join(table[0]) if table[0] else ""
            is_overview_table = (
                "活動名稱" in first_row_text or "申請單位" in first_row_text
            )
            if is_overview_table:
                continue

            for row in table:
                if len(row) != 4:
                    print(f"[iNCU] 略過一列非預期格式的時數資料：{row}")
                    continue

                hour_type, category, hours, status = row
                if hour_type != "學習護照":
                    continue

                hour_records.append(
                    {"category": category, "hours": hours, "status": status}
                )

        # ------------------------------------------------------------------
        # 先把每個「細項」自己的已核發／待核發時數加總起來，
        # 再對照 STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS 判斷該細項是否達標。
        # ------------------------------------------------------------------
        subcategory_to_group: dict[str, str] = {
            sub: group
            for group, subs in STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS.items()
            for sub in subs
        }

        subcategory_hours: dict[str, dict[str, float]] = {
            sub: {"confirmed_hours": 0.0, "pending_hours": 0.0}
            for subs in STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS.values()
            for sub in subs
        }

        unmapped_categories: set[str] = set()

        for record in hour_records:
            try:
                hours_value = float(record["hours"])
            except (TypeError, ValueError):
                continue

            category = record["category"]
            if category not in subcategory_hours:
                unmapped_categories.add(category)
                continue

            if "待核發" in record["status"]:
                subcategory_hours[category]["pending_hours"] += hours_value
            elif "已核發" in record["status"]:
                subcategory_hours[category]["confirmed_hours"] += hours_value

        if unmapped_categories:
            print(
                "[iNCU] 有時數類別沒對應到已知的細項清單，"
                f"STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS 可能要更新："
                f"{unmapped_categories}"
            )

        # ------------------------------------------------------------------
        # 組回「大類別 -> 細項」的結構，大類別是否達標＝底下細項是否全部達標。
        # ------------------------------------------------------------------
        categories: dict[str, dict[str, Any]] = {}

        for group, requirements in STUDY_PASSPORT_SUBCATEGORY_REQUIREMENTS.items():
            subcategories: dict[str, dict[str, Any]] = {}

            for sub_name, required in requirements.items():
                raw = subcategory_hours[sub_name]
                confirmed = raw["confirmed_hours"]
                subcategories[sub_name] = {
                    "confirmed_hours": confirmed,
                    "pending_hours": raw["pending_hours"],
                    "required": required,
                    "remaining": max(0.0, required - confirmed),
                    "passed": confirmed >= required,
                }

            categories[group] = {
                "subcategories": subcategories,
                "graduation_required": sum(requirements.values()),
                "passed_graduation": all(
                    s["passed"] for s in subcategories.values()
                ),
                "milestones": STUDY_PASSPORT_MILESTONES[group],
            }

        graduated = all(c["passed_graduation"] for c in categories.values())

        result = {
            "url": page.url,
            "categories": categories,
            "graduated": graduated,
            "hour_records": hour_records,
            "activities": parse_activity_rows(await page.evaluate(HOUR_ACTIVITY_ROWS_JS)),
            "raw_tables": raw_tables,
        }

        not_yet_passed = [
            f"{group}（{', '.join(s for s, d in cat['subcategories'].items() if not d['passed'])}）"
            for group, cat in categories.items()
            if not cat["passed_graduation"]
        ]

        print(
            f"[iNCU] 學習護照時數解析完成：是否已達畢業門檻：{graduated}"
            + (f"，尚未達標：{'; '.join(not_yet_passed)}" if not_yet_passed else "")
        )

        return result

    async def get_my_activity_registrations(self) -> dict[str, Any]:
        """查詢使用者自己已經報名過的活動清單，會自動翻完所有分頁。

        對應網頁：
        https://cis.ncu.edu.tw/iNCU/messageNotice/activityManagement/signup

        表格欄位（活動名稱/場次名稱/活動地點/活動場次時間/時數標籤/報名序號/
        報名狀態/所屬角色/簽到簽退/前測問卷後測問卷/心得與反思/功能）已經
        2026-09-21 用真實帳號測過、跟真實截圖比對確認過。解析本身仍然是
        「表頭當 key」的通用做法（不寫死欄位數/順序），欄位對不上時那一列
        就跳過，不會整支壞掉。

        分頁：畫面下方是頁碼列（‹ 1 2 ›，2026-09-21 用真實截圖確認過長相），
        但不確定實際 DOM 結構/class 名稱，所以不去找「分頁容器」再從裡面
        挑連結，而是直接用 role+精確文字比對找「2」「3」...這種純數字頁碼
        按鈕逐一點擊——不管分頁背後是整頁換網址還是 AJAX 局部更新，點了之後
        重新掃一次畫面上的表格都吃得下，不需要事先知道是哪一種。
        """

        page = await self.open_incu_home()

        print(f"[iNCU] 正在前往我的活動報名紀錄：{INCU_MY_ACTIVITIES_URL}")

        await page.goto(INCU_MY_ACTIVITIES_URL, wait_until="networkidle")

        await self._handle_oauth_consent_if_present(page)

        if "login" in page.url:
            raise RuntimeError(
                "查詢活動報名紀錄需要登入，但目前 session 無效（被導回登入頁）。"
            )

        await page.wait_for_timeout(1000)

        registrations: list[dict[str, str]] = []
        raw_tables_all: list[list[list[str]]] = []

        async def _scrape_current_page() -> None:
            raw_tables: list[list[list[str]]] = await page.evaluate(
                """() => {
                    const tables = Array.from(document.querySelectorAll('table'));
                    return tables.map(t =>
                        Array.from(t.querySelectorAll('tr')).map(tr =>
                            Array.from(tr.querySelectorAll('th, td'))
                                .map(cell => cell.innerText.trim())
                        ).filter(row => row.length > 0)
                    );
                }"""
            )
            raw_tables_all.extend(raw_tables)
            skipped = 0

            for table in raw_tables:
                if len(table) < 2:
                    continue

                # 表格儲存格的文字（尤其是活動名稱）有時候在原始網頁裡就內嵌
                # 了換行（例如標題本身分兩行顯示），cell.innerText 會原封不動
                # 保留這些換行。這些值後來會被組進 Markdown 的標題/清單項目
                # （agent_tools.py 的 _format_my_registration），而 Markdown
                # 的標題/清單項目都是「單行」語法，內嵌換行會把一個值硬生生
                # 從中間截斷成兩個區塊——這裡先把每個儲存格內部的換行/多餘
                # 空白統一壓成一個空白，確保欄位值一定是單行文字，不管後面
                # 拿去組什麼 Markdown 語法都不會被截斷。
                header = [" ".join(cell.split()) for cell in table[0]]
                for row in table[1:]:
                    if len(row) != len(header):
                        skipped += 1
                        continue
                    cleaned_row = [" ".join(cell.split()) for cell in row]
                    registrations.append(dict(zip(header, cleaned_row)))

            if skipped:
                # 頁面上每筆紀錄另外有一份「欄位名稱｜值」兩欄的小表格（表頭是「#1」「#2」，窄螢幕版），
                # 內容跟主表格重複，每列都印出來的話一頁就有一百多行紀錄
                print(f"[iNCU] 略過 {skipped} 列跟表頭欄位數不符的資料（窄螢幕版的重複表格）")

        await _scrape_current_page()

        page_number = 1
        max_pages = 50  # 安全上限，避免分頁行為異常時無限點下去
        while page_number < max_pages:
            next_page_number = page_number + 1
            next_control = page.get_by_role("link", name=str(next_page_number), exact=True)
            if await next_control.count() == 0:
                next_control = page.get_by_role(
                    "button", name=str(next_page_number), exact=True
                )
            if await next_control.count() == 0:
                break

            print(f"[iNCU] 報名紀錄還有第 {next_page_number} 頁，點擊翻頁...")
            await next_control.first.click()
            await page.wait_for_timeout(800)
            page_number = next_page_number
            await _scrape_current_page()
        else:
            print(f"[iNCU] 報名紀錄分頁超過安全上限（{max_pages} 頁），停止繼續翻頁。")

        print(
            f"[iNCU] 活動報名紀錄解析完成，共 {len(registrations)} 筆"
            f"（{page_number} 頁，掃到 {len(raw_tables_all)} 個表格）。"
        )

        return {
            "url": page.url,
            "registrations": registrations,
            "raw_tables": raw_tables_all,
        }

    async def register_for_activity_session(
        self,
        activity_id: str,
        session_id: Optional[str] = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """幫活動場次報名。

        Args:
            activity_id: 活動編號，對應 activity_tools.get_activity_detail 的 activity_id。
            session_id: 場次編號（tab-pane 的 id，例如 "event115A01517"）。
                若活動只有一個場次可以留空，函式會自動選第一個。
            confirm: ⚠️ 預設 False（僅模擬/dry-run）。False 時只會導航到活動頁、
                找到報名按鈕、回報「找得到/找不到」，**不會真的點下去**——
                避免測試時不小心真的報名到不想參加的活動。
                確定要真的送出報名時，才明確傳入 confirm=True。

                confirm=True 時，除了點擊報名按鈕，還會處理點擊後可能跳出的
                「基本資料確認」表單（姓名/Email/電話 + 個資蒐集同意書）：
                自動勾選同意書勾選框，再點表單裡的報名按鈕送出。
                姓名/Email/電話欄位目前不會自動填寫或修改，沿用系統
                預設帶出的值（通常是帳號資料或上次報名時留下的資料）。

        回傳的 dict 一定會有 "would_click"（找到的按鈕文字，None 表示沒找到）；
        只有 confirm=True 且成功點擊後，才會有 "success"/"result_text"。
        """

        page = await self.open_incu_home()

        activity_url = (
            f"https://cis.ncu.edu.tw/iNCU/publicService/activityQuery/{activity_id}"
        )

        print(f"[iNCU] 前往活動頁：{activity_url}")

        await page.goto(activity_url, wait_until="networkidle")

        await self._handle_oauth_consent_if_present(page)

        if session_id:
            tab_link = page.locator(f'a[href="#{session_id}"]')
            if await tab_link.count() > 0:
                await tab_link.first.click()
                await page.wait_for_timeout(300)
            pane = page.locator(f"#{session_id}")
        else:
            pane = page.locator("div.tab-pane").first

        # --------------------------------------------------------------
        # 送出報名前先確認這個場次是不是「現場報名」（報名時間起訖相同，
        # 代表系統上根本沒開放事先線上報名，點按鈕多半沒有實質作用）。
        # 這裡另外打一次公開的 get_activity_detail()（不需要登入），
        # 拿 registration_mode 來判斷，比在這裡重新寫一次判斷邏輯乾淨。
        # --------------------------------------------------------------
        try:
            # 同步的 requests，丟到背景 thread，不然這段時間整個後端都卡住
            public_detail = await asyncio.to_thread(get_activity_detail, activity_id)
            target_session = None
            if session_id:
                target_session = next(
                    (s for s in public_detail.get("sessions", []) if s.get("session_id") == session_id),
                    None,
                )
            elif public_detail.get("sessions"):
                target_session = public_detail["sessions"][0]

            if target_session and target_session.get("registration_mode") == "onsite":
                print(
                    f"[iNCU] 場次「{target_session.get('session_name')}」的報名時間"
                    f"起訖相同（{target_session.get('signup_period')}），"
                    "研判是現場報名，不會嘗試線上點擊報名按鈕。"
                )
                return {
                    "would_click": None,
                    "reason": (
                        "這個場次看起來是現場報名（系統上沒有開放線上事先報名的"
                        "時間窗口），請查看活動內容說明現場如何報到，"
                        "不需要（也無法）用這個函式線上報名。"
                    ),
                }
        except Exception as e:
            print(f"[iNCU] 檢查是否為現場報名時發生錯誤（不影響後續流程）：{e}")

        # 報名按鈕可能是 <button> 也可能是 <a class="btn">（未登入時看到的
        # 「登入」就是 <a class="btn">），所以 button/link 兩種角色都要找，
        # 文字也可能不只「報名」一種說法。
        candidate_texts = ["報名", "我要報名", "立即報名", "確定報名"]

        signup_control = None
        matched_text = None

        for text in candidate_texts:
            btn = pane.get_by_role("button", name=text)
            if await btn.count() > 0:
                signup_control = btn.first
                matched_text = text
                break

            link = pane.get_by_role("link", name=text)
            if await link.count() > 0:
                signup_control = link.first
                matched_text = text
                break

        if signup_control is None:
            page_text = await pane.inner_text()
            buttons = await pane.locator(
                "button, input[type=submit], a.btn, a[role=button]"
            ).all_inner_texts()
            print(
                "[iNCU] 找不到報名按鈕，可能未達開放報名時間、已額滿、"
                "已經報名過，或按鈕文字跟預期不同。\n"
                f"該場次區塊找到的按鈕/連結文字：{buttons}\n"
                f"該場次區塊文字內容：\n{page_text[:1000]}"
            )
            return {
                "would_click": None,
                "reason": (
                    "在這個場次的頁面上找不到報名按鈕，可能是還沒到開放報名時間、"
                    "已經額滿、已經報名過，或是不符合這個活動的報名資格（例如參與"
                    "對象限制）。請直接到活動頁面確認詳細的報名資格與限制條件。"
                ),
            }

        if not confirm:
            print(
                f"[iNCU] [dry-run] 找到報名按鈕「{matched_text}」，"
                "但 confirm=False 所以不會真的點擊。"
                "確定要報名時請帶 confirm=True 再呼叫一次。"
            )
            return {
                "would_click": matched_text,
                "message": "dry-run 模式，尚未實際送出報名。confirm=True 才會真的點擊。",
            }

        print(f"[iNCU] confirm=True，點擊報名按鈕「{matched_text}」...")

        await signup_control.click()
        await page.wait_for_timeout(1000)

        # --------------------------------------------------------------
        # 點擊報名後，畫面會先跳出「基本資料確認」表單（姓名/Email/電話 +
        # 個資蒐集告知同意書），裡面也有一個文字同樣是「報名」的按鈕，
        # 但同意書勾選框沒打勾之前這個按鈕是不能按的。
        #
        # 這裡的做法：
        # 1. 找同意書的勾選框，打勾
        # 2. 找表單裡「另一個」報名按鈕（用 .last，因為原本觸發用的按鈕
        #    通常還留在背景 DOM 裡，表單的按鈕會晚出現、排在後面）
        #    點擊送出
        # 3. 如果畫面上根本沒有這個表單（例如活動不需要額外資料確認），
        #    就跳過這段，直接視為已完成
        # --------------------------------------------------------------
        consent_checkbox = page.get_by_role("checkbox")
        if await consent_checkbox.count() > 0:
            print("[iNCU] 偵測到基本資料確認表單，勾選個資蒐集同意書...")
            await consent_checkbox.first.check()
            await page.wait_for_timeout(300)

            final_signup_button = page.get_by_role("button", name="報名")
            button_count = await final_signup_button.count()

            if button_count > 0:
                await final_signup_button.nth(button_count - 1).click()
                await page.wait_for_timeout(1000)
            else:
                print(
                    "[iNCU] 勾選同意書後找不到表單裡的「報名」按鈕，"
                    "可能按鈕文字不同，需要對照畫面調整。"
                )

        confirm_button = page.get_by_role("button", name="確認")
        if await confirm_button.count() > 0:
            await confirm_button.first.click()
            await page.wait_for_timeout(1000)

        # --------------------------------------------------------------
        # 送出後的成功畫面（「報名成功 (正取)」+ 報名序號）不一定還在原本
        # 抓的 pane 範圍內，所以改抓整個 body 文字來判斷結果，比較保險。
        # --------------------------------------------------------------
        await page.wait_for_timeout(500)

        body_text = await page.locator("body").inner_text()

        registration_status: Optional[str] = None
        registration_number: Optional[str] = None

        status_match = re.search(r"報名成功\s*[（(]([^)）]+)[)）]", body_text)
        if status_match:
            registration_status = status_match.group(1)  # 正取 / 備取

        number_match = re.search(r"報名序號為[：:]\s*(\S+)", body_text)
        if number_match:
            registration_number = number_match.group(1)

        registered = registration_status is not None

        # 收尾：點「返回活動報名系統」把畫面帶回列表頁，非必要動作，
        # 找不到就略過。
        return_button = page.get_by_role("button", name="返回活動報名系統")
        if await return_button.count() == 0:
            return_button = page.get_by_role("link", name="返回活動報名系統")
        if await return_button.count() > 0:
            await return_button.first.click()
            await page.wait_for_timeout(500)

        if registered:
            print(
                f"[iNCU] 報名成功！狀態：{registration_status}，"
                f"報名序號：{registration_number}"
            )
        else:
            print(
                "[iNCU] 報名流程已跑完，但沒有在畫面上偵測到「報名成功」文字，"
                f"請查看 result_text 確認實際結果：\n{body_text[:800]}"
            )

        return {
            "would_click": matched_text,
            "success": True,
            "registered": registered,
            "registration_status": registration_status,
            "registration_number": registration_number,
            "message": (
                f"報名成功（{registration_status}），序號：{registration_number}"
                if registered
                else "報名流程已跑完，但沒有偵測到成功訊息，請查看 result_text。"
            ),
            "result_text": body_text,
        }

    async def cancel_activity_registration(
        self,
        activity_id: str,
        session_id: Optional[str] = None,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """取消活動報名。用法跟 register_for_activity_session 對稱。

        Args:
            activity_id: 活動編號。
            session_id: 場次編號，留空則取第一個場次。
            confirm: ⚠️ 預設 False（dry-run），只找「取消報名」按鈕、
                回報找不找得到，不會真的點擊。確定要取消才傳 confirm=True。

        ⚠️ 目前還沒有用真實帳號驗證過取消報名之後的畫面文字、
        是否有二次確認彈窗，如果跟預期不同會印出頁面文字方便除錯調整
        （這點做法跟 register_for_activity_session 剛推出時一樣，
        需要先用 dry-run + 實際案例校正一輪）。
        """

        page = await self.open_incu_home()

        activity_url = (
            f"https://cis.ncu.edu.tw/iNCU/publicService/activityQuery/{activity_id}"
        )

        print(f"[iNCU] 前往活動頁準備取消報名：{activity_url}")

        await page.goto(activity_url, wait_until="networkidle")

        await self._handle_oauth_consent_if_present(page)

        if session_id:
            tab_link = page.locator(f'a[href="#{session_id}"]')
            if await tab_link.count() > 0:
                await tab_link.first.click()
                await page.wait_for_timeout(300)
            pane = page.locator(f"#{session_id}")
        else:
            pane = page.locator("div.tab-pane").first

        candidate_texts = ["取消報名", "取消", "退出報名"]

        cancel_control = None
        matched_text = None

        for text in candidate_texts:
            btn = pane.get_by_role("button", name=text)
            if await btn.count() > 0:
                cancel_control = btn.first
                matched_text = text
                break

            link = pane.get_by_role("link", name=text)
            if await link.count() > 0:
                cancel_control = link.first
                matched_text = text
                break

        if cancel_control is None:
            page_text = await pane.inner_text()
            buttons = await pane.locator(
                "button, input[type=submit], a.btn, a[role=button]"
            ).all_inner_texts()
            print(
                "[iNCU] 找不到取消報名按鈕，可能根本沒有報名過這個場次，"
                "或按鈕文字跟預期不同。\n"
                f"該場次區塊找到的按鈕/連結文字：{buttons}\n"
                f"該場次區塊文字內容：\n{page_text[:1000]}"
            )
            return {
                "would_click": None,
                "reason": (
                    "在這個場次的頁面上找不到取消報名按鈕，可能是根本沒有報名過"
                    "這個場次，或是已經超過可以自行取消的時間。請直接到活動頁面"
                    "確認目前的報名狀態。"
                ),
            }

        if not confirm:
            print(
                f"[iNCU] [dry-run] 找到取消報名按鈕「{matched_text}」，"
                "但 confirm=False 所以不會真的點擊。"
                "確定要取消時請帶 confirm=True 再呼叫一次。"
            )
            return {
                "would_click": matched_text,
                "message": "dry-run 模式，尚未實際取消。confirm=True 才會真的點擊。",
            }

        print(f"[iNCU] confirm=True，點擊取消報名按鈕「{matched_text}」...")

        await cancel_control.click()
        await page.wait_for_timeout(1000)

        # 可能會跳出二次確認彈窗（是/確認之類的按鈕），有的話點掉。
        for confirm_text in ["確認", "是", "確定取消"]:
            confirm_button = page.get_by_role("button", name=confirm_text)
            if await confirm_button.count() > 0:
                await confirm_button.first.click()
                await page.wait_for_timeout(1000)
                break

        body_text = await page.locator("body").inner_text()

        # 這個網站取消報名後不一定會顯示「取消成功」之類的文字，畫面可能
        # 只是重新整理回同一個活動頁。比對文字之外，再用「取消報名按鈕
        # 是否還在」當作結構性的判斷依據：如果按鈕不見了（代表已經不是
        # 報名狀態），也算取消成功。
        cancel_button_still_present = await pane.get_by_role(
            "button", name=matched_text
        ).count() > 0

        cancelled = (
            any(
                phrase in body_text
                for phrase in ["取消成功", "已取消", "取消報名成功"]
            )
            or not cancel_button_still_present
        )

        if cancelled:
            print("[iNCU] 取消報名成功。")
        else:
            print(
                "[iNCU] 取消報名流程已跑完，但沒有在畫面上偵測到明確的成功文字，"
                f"請查看 result_text 確認實際結果：\n{body_text[:800]}"
            )

        return {
            "would_click": matched_text,
            "success": True,
            "cancelled": cancelled,
            "message": (
                "已取消報名。" if cancelled else "取消流程已跑完，但沒有偵測到明確成功訊息，請查看 result_text。"
            ),
            "result_text": body_text,
        }

    async def close(self):
        """關閉 browser / playwright 資源。"""

        # 用過之後 cookie 可能被伺服器更新過，關閉前再存一次，延長可沿用的時間
        if self.reuse_saved_state and self._logged_in and self.context is not None:
            try:
                await self._save_state()
            except Exception as exc:
                print(f"[Action Agent] 儲存登入狀態失敗（不影響這次執行）：{exc}")
        self._logged_in = False

        if self.browser is not None:
            await self.browser.close()
            self.browser = None

        if self.playwright is not None:
            await self.playwright.stop()
            self.playwright = None

        self.context = None
        self.page = None
        self.course_mgr_page = None
        self.registration_page = None
        self.incu_page = None


async def search_courses(
    session: NCUSession,
    keyword: str,
) -> list[dict[str, Any]]:
    """依關鍵字搜尋課程。

    只解析標題包含 keyword 的搜尋欄位。
    如果該欄位已經存在，就直接使用原本的欄位。
    """

    page = await session.open_registration_system()

    print(f"[Action Agent] 搜尋課程：{keyword}")

    # ==================================================
    # 1. 點擊「依關鍵字」
    #
    # 非選課階段選課頁不會有這顆按鈕，等不到就直接回報，
    # 不要卡滿 Playwright 預設的 30 秒。
    # ==================================================
    keyword_button = page.get_by_role(
        "button",
        name="依關鍵字",
    )

    try:
        await keyword_button.wait_for(
            state="visible",
            timeout=10000,
        )
    except PlaywrightTimeoutError:
        raise RegistrationUnavailableError(
            "選課頁找不到「依關鍵字」搜尋，目前可能是非選課階段。"
        ) from None

    await keyword_button.click()

    # ==================================================
    # 2. 找到搜尋輸入框
    # ==================================================
    search_input = page.locator("#searchWord")

    await search_input.wait_for(
        state="visible",
        timeout=10000,
    )

    # ==================================================
    # 3. 填入關鍵字
    # ==================================================
    await search_input.fill(keyword)

    # ==================================================
    # 4. 找到 searchWord 所在的 form 並送出
    # ==================================================
    search_form = search_input.locator("xpath=ancestor::form")

    search_button = search_form.locator(
        'input[type="submit"][value="Search"]'
    )

    await search_button.click()

    print(f"[Action Agent] 已送出搜尋：{keyword}")

    # ==================================================
    # 5. 尋找標題包含 keyword 的 portlet (處理 Column 排版問題)
    # ==================================================
    print(f"[Action Agent] 正在等待 AJAX 載入並尋找「{keyword}」欄位...")

    portlet = None
    actual_keyword = ""

    for _ in range(20):
        portlets = page.locator('div.portlet[id^="portlet_search_"]')
        count = await portlets.count()

        for i in range(count):
            p = portlets.nth(i)
            try:
                title_text = await p.locator(".panel_title").inner_text()

                if keyword in title_text:
                    portlet = p
                    actual_keyword = title_text.strip()
                    break
            except Exception:
                continue

        if portlet is not None:
            break

        await page.wait_for_timeout(500)

    if portlet is None:
        raise RuntimeError(
            f"等待逾時：畫面上找不到標題包含「{keyword}」的結果。"
        )

    print(f"[Action Agent] 成功鎖定搜尋欄位：{actual_keyword}")

    # ==================================================
    # 6. 只抓取該 portlet 內部的課程
    # ==================================================
    courses = portlet.locator("li[sno]")

    course_count = await courses.count()

    print(
        f"[Action Agent] 「{keyword}」目前共有 {course_count} 門課程。"
    )

    if course_count == 0:
        print(f"[Action Agent] 「{keyword}」沒有課程。")
        return []
    # 找到 courses 後，印出第一筆課程的 HTML 原始碼
  
    # ==================================================
    # 7. 解析課程資料（精準 Hover .class_no 並擷取 .ui-tooltip-content）
    # ==================================================
    import re

    results = []

    for index in range(course_count):
        course = courses.nth(index)

        # 1. 取得清單列上的基本文字
        serial = (
            (await course.locator(".class_serial").inner_text()).strip()
            if await course.locator(".class_serial").count() > 0
            else ""
        )
        course_no = (
            (await course.locator(".class_no").inner_text()).strip()
            if await course.locator(".class_no").count() > 0
            else ""
        )
        title = (
            (await course.locator(".class_title").inner_text()).strip()
            if await course.locator(".class_title").count() > 0
            else ""
        )
        teacher = (
            (await course.locator(".class_teacher").inner_text()).strip()
            if await course.locator(".class_teacher").count() > 0
            else ""
        )

        # 2. Hover 到該課程的 .class_no 觸發 Tooltip
        class_no_locator = course.locator(".class_no")
        if await class_no_locator.count() > 0:
            await class_no_locator.first.hover()
        else:
            await course.hover()

        # 等待浮動層出現在 DOM 中
        tooltip = page.locator(".ui-tooltip-content").last
        
        time_text = ""
        credits_text = ""
        capacity_text = ""

        try:
            # 等待 tooltip 可見（設定較短 timeout 避免沒 tooltip 時卡太久）
            await tooltip.wait_for(state="visible", timeout=1000)
            tooltip_content = await tooltip.inner_text()

            # 解析「課程時間」（例如：五567）
            time_match = re.search(r"課程時間\s*[:：]\s*([^\n\r]+)", tooltip_content)
            if time_match:
                time_text = time_match.group(1).strip()

            # 解析「學分」
            credit_match = re.search(r"學分\s*[:：]\s*([^\n\r]+)", tooltip_content)
            if credit_match:
                credits_text = credit_match.group(1).strip()

            # 解析「人數限制」
            limit_match = re.search(r"人數限制\s*[:：]\s*([^\n\r]+)", tooltip_content)
            if limit_match:
                capacity_text = limit_match.group(1).strip()

        except Exception:
            # 部分課程若無 tooltip 則略過
            pass

        results.append(
            {
                "serial": serial,
                "course_no": course_no,
                "title": title,
                "teacher": teacher,
                "time": time_text,
                "credits": credits_text,
                "capacity": capacity_text,
            }
        )
    # 8. 輸出搜尋結果
    # ==================================================
    print("\n" + "=" * 70)
    print(f"「{keyword}」搜尋結果（共 {len(results)} 門）")
    print("=" * 70)

    for result in results:
        print(
            f"{result['serial']:<6} | "
            f"{result['course_no']:<8} | "
            f"{result['title']:<15} | "
            f"{result['teacher']:<8} | "
            f"時段: {result['time']:<8} | "
            f"學分: {result['credits']:<4} | "
            f"限額: {result['capacity']}"
        )

    print("=" * 70 + "\n")

    # ==================================================
    # 9. 測試本次搜尋欄位的第一門課 hover 與加選按鈕
    # ==================================================
    first_course = courses.first

    print("[TEST] 正在 hover 本次搜尋欄位的第一門課...")
    await first_course.hover()

    register_button = first_course.locator("#fm_register")

    is_btn_visible = await register_button.is_visible()
    print(f"[TEST] fm_register 存在數量: {await register_button.count()}")
    print(f"[TEST] fm_register 加選按鈕可見: {is_btn_visible}")

    return results
async def get_schedule(
    session: NCUSession,
):
    """Action：取得目前個人課表。"""

    # 課表仍然走 Portal → 課務系統
    course_mgr_page = await session.open_course_system()

    try:
        return await parse_ncu_schedule_table(course_mgr_page)
    except NoCoursesRecordedError as e:
        # 課務系統已經跳到下學期，現在在上的課改用 ee-class 的課程代碼加選課系統公開查詢頁拼出來
        print(f"[Action Agent] {e}，改用 ee-class 加公開查詢頁拼出這學期的課表。")
        from backend.ncu import term_schedule

        return await term_schedule.fetch_term_schedule(session)



# 中文節次轉標準代碼
PERIOD_MAP = {
    "第1節": "1", "第一節": "1",
    "第2節": "2", "第二節": "2",
    "第3節": "3", "第三節": "3",
    "第4節": "4", "第四節": "4",
    "第Z節": "Z", "第z節": "Z",
    "第5節": "5", "第五節": "5",
    "第6節": "6", "第六節": "6",
    "第7節": "7", "第七節": "7",
    "第8節": "8", "第八節": "8",
    "第9節": "9", "第九節": "9",
    "第A節": "A", "第a節": "A",
    "第B節": "B", "第b節": "B",
    "第C節": "C", "第c節": "C",
    "第D節": "D", "第d節": "D",
}

DAY_MAP = {
    "星期一": "一", "週一": "一", "一": "一",
    "星期二": "二", "週二": "二", "二": "二",
    "星期三": "三", "週三": "三", "三": "三",
    "星期四": "四", "週四": "四", "四": "四",
    "星期五": "五", "週五": "五", "五": "五",
    "星期六": "六", "週六": "六", "六": "六",
    "星期日": "日", "週日": "日", "日": "日",
}


def build_schedule_occupied_slots(schedule_data: list[dict[str, Any]]) -> set[str]:
    """將 get_schedule() 回傳的課表轉為佔用時段集合。
    
    例如: {'一2', '一3', '一4', '三2', '三3', ...}
    """
    occupied_slots = set()
    for item in schedule_data:
        day_str = DAY_MAP.get(item.get("day", "").strip(), "")
        period_raw = unicodedata.normalize("NFKC", item.get("period", "")).strip()  # 「第Ａ節」的全形字母轉半形
        period_code = PERIOD_MAP.get(period_raw, period_raw.replace("第", "").replace("節", ""))
        
        if day_str and period_code:
            occupied_slots.add(f"{day_str}{period_code}")
            
    return occupied_slots


def parse_course_time_slots(time_str: str) -> set[str]:
    """將選課系統的時間字串（例如 '一234', '四ABC'）轉為時段集合。
    
    例如: '一234' -> {'一2', '一3', '一4'}
    """
    slots = set()
    if not time_str or "學分" in time_str:
        return slots

    # 比對格式：星期 + 多個節次代碼 (例: 一234, 四ABC)
    matches = re.findall(r"([一二三四五六日])([0-9A-Za-z]+)", time_str)
    for day, periods in matches:
        for p in periods:
            slots.add(f"{day}{p.upper()}")
            
    return slots


def filter_available_courses(
    courses: list[dict[str, Any]], 
    occupied_slots: set[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """過濾出無衝堂的課程。
    
    回傳: (可選課程清單, 衝堂課程清單)
    """
    available_courses = []
    conflicted_courses = []

    for course in courses:
        course_slots = parse_course_time_slots(course.get("time", ""))
        
        # 判斷是否有交集（衝堂）
        conflict_slots = course_slots & occupied_slots
        
        if conflict_slots:
            course_copy = dict(course)
            course_copy["conflict_reason"] = f"與已選課表衝堂: {sorted(list(conflict_slots))}"
            conflicted_courses.append(course_copy)
        else:
            available_courses.append(course)

    return available_courses, conflicted_courses



def get_deficiency_details(dashboard_data: dict[str, Any]) -> list[dict[str, Any]]:
    """從 get_hours_dashboard() 的結果裡，整理出所有「還沒達標」細項的詳細資訊。

    給 activity_tools.recommend_activities_for_categories() 用，
    好讓推薦結果可以附上「為什麼推薦這個」的理由（還差幾小時、屬於哪個大類別）。
    """
    return [
        {
            "group": group,
            "subcategory": sub_name,
            "confirmed_hours": sub["confirmed_hours"],
            "required": sub["required"],
            "remaining": sub["remaining"],
        }
        for group, cat in dashboard_data.get("categories", {}).items()
        for sub_name, sub in cat["subcategories"].items()
        if not sub["passed"]
    ]