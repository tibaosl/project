# NCUXplore

中央大學校園智慧助手聊天機器人。使用者用自然語言問問題（法規、課表、時數、活動...），
後端的 LangGraph agent 自己判斷該查什麼資料、該用哪個工具，答案用串流的方式即時顯示在
前端網頁上。

## 目前有的功能

* **校園法規與生活資訊問答**：先看文件目錄挑出相關文件、再讀整份文件回答，回答附上來源出處。
  除了法規、辦法、表單，也能問校內餐廳與商店（地點、營業時間）、ATM、圖書館與運動中心的開放時間跟收費，
  還有怎麼搭公車、客運到學校、汽機車停放與停車收費、YouBike
  （`rag_documents.py` 處理文件、`academic_agent.py` 查詢，細節見下面「校園法規問答（RAG）」）。
  常被問的問題會直接用之前整理好的回答，馬上出來、不用再花錢，回答下面會註明是哪天整理的，可以按「重新查詢」
  （`answer_cache.py`，見下面「回答快取」）。一百多則常見問題另外有對照文件人工整理好的標準答案，換句話說也配得到
  （`standard_answers.py`，見下面「標準答案」）。
* **學校網站文件爬蟲**：`python -m backend.rag.crawler` 把全校各行政單位（教務處、學務處各組、總務處、國際處、圖書館、
  計中、通識、體育室…）跟各學院、系所網站上的法規、修業規定、表單、說明網頁抓到 `data/`，給法規問答用
  （`crawler.py`，要抓哪些網站設定在 `crawler_sources.py`）。
* **登入**：兩種方式擇一，登入後給一個一次性通行證（token），不會每次對話都重傳密碼。
  * 用 Portal 帳號登入（推薦）：程式在這台電腦開一個 Chrome 視窗，你在 Portal 官方頁面
    自己登入（有人機驗證就自己勾），我們的網站完全不經手密碼；身分由 Portal 官方 OAuth
    確認，登入一次就能用所有功能。登入表單的「記住我」會自動勾好，Portal 會記住帳號
    29 天，這段期間登入時程式會直接幫你按登入（沒跳人機驗證的話），不用再輸入密碼，
    而且是在看不到的 Chrome 視窗（開在螢幕外）背景完成，要你自己輸入密碼或過驗證時才會跳出視窗。
    ⚠️ Chrome 視窗開在跑後端的電腦上，只適用於在自己電腦跑 `run.py`。
  * 或手動輸入 Portal 帳號密碼登入（沒裝 Chrome 時的備援）。
  * 只查法規/活動這類公開資訊不需要登入；要查「自己的」課表、時數、活動報名紀錄，
    或要送出報名/取消報名，才需要登入。
  * 登入成功後會在背景先進 iNCU、走完 OAuth 同意頁（約 13 秒），第一個查自己資料的問題就不用等這段
    （`agent_tools.start_prewarm`）。
* **個人課表查詢**（`action_tools.py`）。
* **課程查詢**：讀選課系統的公開查詢頁（不用登入），查課名、課號、老師的開課資訊（時間、教室、學分、必選修、名額），
  預設是選課系統目前開放的學期，也可以指定其他學期（`course_catalog.py`）。登入後可以要求排除跟自己課表衝堂的課，
  只比對本學期。也能查某一班的**課程綱要**（課程目標、評分方式、教科書）。
  這個功能的想法來自選課組員的 `選課` branch（公開查詢頁、課綱、衝堂過濾），2026-12-19 整合進來。
* **學業分析**：抓 iNCU 的學生成績查詢跟畢業資格審查表，整理出已修學分與畢業學分缺口、
  各畢業類別還差什麼、歷年學期平均與排名趨勢、不及格／停修需要重修的課（`academic_tools.py`）。
  iNCU 只有百分制的平均，GPA（4.3 制）照教務處註冊組〈成績表說明〉的等第對照表自己算，
  同一批課算出的累計平均跟 iNCU 對不上時會標「僅供參考」。
* **GPA 試算**：「這學期全拿 A 累計 GPA 會變多少」「剩下的課平均要考幾分累計才到 3.5」。剩下的課預設是
  成績單上這學期還沒有成績的課，也可以算到畢業（畢業資格審查表還差的學分）或使用者自己說的學分數，
  純計算不呼叫模型（`academic_tools.estimate_gpa`、agent 工具 `estimate_my_gpa`）。
* **畢業總檢**：回答「我能畢業嗎」「離畢業還差什麼」。把畢業資格審查表上的所有條件（總學分、各類別學分、
  要重修的必修、體育、操行、服務學習、英文能力、院選修等特殊檢核）跟學習護照各類別的時數整理成一張清單，
  每一項標出完成了沒、還差多少、怎麼補，這學期修課中的課都通過的話會不會完成也會標出來。不呼叫模型，
  審查表沒寫細節的條件（例如英文門檻、還沒修的必修是哪幾門）附上可以點的問題，點了才查法規
  （`graduation_check.py`）。
* **獎學金推薦**：拿 iNCU 成績單上的系所、年級、學期平均跟排名，比對法規問答收錄的獎學金辦法跟每學期的
  〈各項獎學金一覽表〉，列出看起來符合資格的獎學金（每個條件怎麼判斷的都會列出來），以及成績符合、
  但還要確認清寒、原住民這類身分條件的，還有其他條件都符合、只差平均或排名門檻的（寫差多少、這學期要考幾分）。
  使用者在對話裡說明身分（例如「我是低收入戶」）就會重新比對（`scholarship_tools.py`，見下面「獎學金推薦」）。
* **學習護照時數進度查詢**：對照畢業門檻，算出各類別還差多少小時。
* **活動時數紀錄**：問某個活動的時數核發了沒、哪些活動待核發、某類時數是哪些活動來的。
  時數欄還是空的活動會一併查報名紀錄的簽到簽退，分得出是主辦單位還沒登錄，還是沒簽退。
* **ee-class**：用 Portal 的單一登入讀 ee-class（不用密碼），回答「我有哪些作業還沒交」「ee-class 有新公告嗎」「某門課的作業分數、教材」「以前學期修過哪些課」，作業跟教材的附件可以直接下載。要繳交個人作業時，畫面上選檔案、看過摘要、自己按「確定繳交」才會交出去（不經過對話模型，小組作業只有組長能交、已交過的要到 ee-class 修改）
  （agent 工具 `check_eeclass` 只讀不寫，要交作業是另一個工具 `prepare_homework_submission`，它只準備、不會自己交）。「最近要注意」會列這週截止、還沒看到繳交紀錄的作業，總覽也有一行。
  離線模式也能用，因為不呼叫 OpenAI。
* **宿舍報修查詢**：查宿舍修繕系統（住宿服務組）的報修，只讀不寫，不能幫你送出報修。問「B13 最近有人報修停水嗎」
  讀系統不用登入的「目前報修」清單（約 1,700 筆，快取 5 分鐘），可以指定宿舍、房號、項目、最近幾天，
  處理情形照承辦人填的備註原文轉述，不自己下「修好了」的結論，報修超過 3 天沒人處理會附上這棟宿舍的傳達室電話。
  登入後問「我報修的東西處理到哪了」會用背景瀏覽器讀「我的報修」三頁（尚未審核、處理中、已完成），
  還沒完成的排前面。問「宿舍的東西壞了要怎麼報修」會把報修系統首頁的公告（宿網找計中、洗衣機找廠商、
  人為損壞要自付）原文列出來。不呼叫模型（`ncu/repair_system.py`、`analysis/repair_records.py`、
  agent 工具 `check_dorm_repairs`）。
* **最近要注意**：開場畫面左上角的小卡，不用開口就列出接下來要注意的事：校曆上 7 天內的截止日跟考試
  （沒登入也有），登入後加上已報名的活動（提醒簽到簽退）、兩週內截止的獎學金、等很久還沒核發的時數、
  還沒完成的宿舍報修（超過 3 天沒處理會提醒找宿舍管理員）。可以點的項目會直接問對應的問題，不呼叫模型。
  iNCU 跟修繕系統的資料在登入後背景先抓好（`reminder_prep.py`，整理邏輯在 `analysis/reminders.py`）。
* **我的行程**：把課表、已報名的活動跟校曆整理成每天的行程（「我這週有什麼行程」「明天要上什麼課」），
  放假、補假、停課的日子不列課並標出原因，寒暑假不列課，好幾天的受理期間在最後一天提醒
  （`backend/analysis/agenda.py`）。
* **校曆查詢**：教務處的〈學年度校曆〉用規則解析成有日期的事件（不呼叫模型），回答「期中考是什麼時候」
  「下週有放假嗎」這類問題，不用登入（`backend/analysis/academic_calendar.py`）。
* **匯出到行事曆**：下載 .ics 檔，匯入 Google 日曆、iPhone、Outlook。沒登入是整年的校曆，登入後再加上
  這學期每週的課（放假、停課的日子跳過）跟已報名的活動。校曆、我的行程卡片下面都有下載按鈕，
  也可以直接問「課表可以匯入 Google 日曆嗎」（`backend/analysis/calendar_export.py`、`/api/calendar/export`）。
* **活動查詢與推薦**：關鍵字搜尋、依「時數缺口」自動推薦活動、依時數標籤查詢，都會過濾掉
  報名時間已經截止、或正取跟備取都額滿的場次（`activity_tools.py`）。
* **查詢自己的活動報名紀錄**（接下來的活動排在前面）、**活動報名/取消報名**：活動有好幾個場次時會先問
  要哪一場，取消報名是從自己的報名紀錄找（活動名稱或場次名稱都可以）。報名/取消一定要使用者在對話裡
  明確回覆「確定」才會真的送出（「我還不確定」「確定要報名嗎」不算），不會被機器人自己誤觸發。
* **建議問題**：一進對話頁會隨機推薦幾個可以直接點的問題（沒登入只推薦不需登入的功能）。
  每輪回答完會在下面放可以直接點的選項（`suggestions.py`）：系統在反問使用者時，選項是那個反問的
  回答（例如學院名稱，是非題就只有「要／不用了」，數量看問題決定），其他時候是最多 3 個「你可能還想問」。
  模型會逐題抄出回答裡回答到它的那句話，抄得出來的（已經回答過的）就不推薦。

## 專案結構

```text
backend/                      後端（Python）
├── main.py                   FastAPI 伺服器：API、把 data/ 掛在 /files
├── paths.py                  data/、storage/ 這些資料夾的位置
├── security.py               只接受本機的請求、擋跨站請求、安全標頭
├── language.py               判斷問題是不是英文（英文問就用英文回答）
├── usage_log.py              OpenAI 用量紀錄跟統計
├── feedback_log.py           回答的「有幫助／沒幫助」紀錄跟統計
├── logging_config.py
├── agent/                    對話代理
│   ├── supervisor_agent.py   判斷要用哪個功能、串流回答
│   ├── agent_tools.py        給模型用的工具（每個功能一個）
│   └── suggestions.py        開場推薦跟「你可能還想問」
├── ncu/                      連學校的系統
│   ├── action_tools.py       Portal 登入、iNCU 頁面（課表、時數、報名紀錄）、活動報名、選課
│   ├── course_catalog.py     選課系統的公開課程查詢（開課資訊、課程綱要）
│   ├── activity_tools.py     公開的活動查詢
│   ├── hour_activities.py    讀時數頁的活動總表（每個活動的時數跟核發狀態）
│   ├── repair_system.py      讀宿舍修繕系統的報修清單（公開的「目前報修」、登入後的「我的報修」）
│   ├── oauth_portal.py       Portal 官方 OAuth
│   └── secure_requests.py    連學校網站時的憑證驗證
├── analysis/                 用自己的資料跟學校公開資料整理的資訊
│   ├── academic_tools.py     學業分析
│   ├── graduation_check.py   畢業總檢
│   ├── scholarship_tools.py  獎學金推薦
│   ├── academic_calendar.py  解析校曆
│   ├── agenda.py             我的行程（課表、活動、校曆）
│   ├── course_records.py     課程搜尋、課程綱要的回答整理（含衝堂比對）
│   ├── hour_records.py       活動時數紀錄的查詢跟回答
│   ├── repair_records.py     宿舍報修的篩選跟回答
│   ├── eeclass_records.py    ee-class 作業、公告、教材、附件下載跟繳交卡片的篩選跟回答
│   └── calendar_export.py    匯出行事曆檔（.ics）
└── rag/                      校園法規問答
    ├── academic_agent.py     挑文件、讀全文回答
    ├── answer_cache.py       回答快取（同一個問題再被問到時直接用之前的回答）
    ├── standard_answers.py   常見問題的標準答案（standard_answers.json 是答案本身）
    ├── rag_documents.py      解析文件、產生文件卡片
    ├── crawler.py            學校網站文件爬蟲
    ├── crawler_sources.py    要抓哪些網站
    ├── update_documents.py   每週自動更新文件
    └── academic_hierarchy.json  系所跟學院的對照
frontend/                     前端（React + Vite）
tests/                        後端測試（pytest），tests/manual/ 是要真的帳密才能跑的手動測試
agent_eval/、rag_eval/        選工具、法規問答的評估（會呼叫 OpenAI）
run.py                        一鍵啟動前後端
data/、storage/               爬蟲抓的文件、快取跟執行紀錄（不在 git 裡）
```

`backend/` 裡的程式要在專案根目錄用 `python -m` 執行，例如 `python -m backend.rag.crawler`
（直接跑 `python backend/rag/crawler.py` 會找不到 `backend`）。

## 開發注意事項

* **新增 agent 工具時**，要在 `suggestions.py` 的 `TOOL_SUGGESTIONS` 補一筆（功能名稱、
  需不需要登入、幾個範例問題，不適合拿來推薦就讓範例留空），開場推薦跟追問才會涵蓋
  新功能。`tests/test_agent_tools_schema.py` 會檢查有沒有漏登記。

目前 GitHub 上的 branch：

* `main`：整合後的主線，**不要直接在這裡改**。新功能或修改從最新的 `main` 開一個新 branch，
  開發完、測試過再開 PR 併回 `main`。
* `選課`：選課功能開發，之後要改選課相關程式請在這個 branch 修改

## 執行專案

前置需求：

* Python 3.14 的虛擬環境（`venv/`），需要的套件列在 `requirements.txt`：
  `pip install -r requirements.txt`（共用的 `venv` 裡已經都裝好了）。
* 專案根目錄要有一個 `.env` 檔（不會被 git 追蹤，跟別人要或自己另外設定），至少要有：
  * `OPENAI_API_KEY`：法規問答（RAG）用。
  * `NCU_OAUTH_CLIENT_ID` / `NCU_OAUTH_CLIENT_SECRET` / `NCU_OAUTH_REDIRECT_URI`：
    Portal OAuth 登入用，去 portal.ncu.edu.tw 登入後在「應用系統管理」頁面申請取得。
  * 沒有這些值也能啟動，只是登入相關功能會不能用。
* [Node.js](https://nodejs.org)（選 LTS 版本）：前端是用 React + Vite，第一次執行會自動
  幫你 `npm install`，但要先裝好 Node.js 本身。
* Google Chrome：Portal 登入跳出人機驗證時，程式會開一個真正的 Chrome 視窗讓你自己登入
  （Playwright 內建的瀏覽器常常連真人都過不了驗證），沒裝 Chrome 才退回內建瀏覽器。

先進入虛擬環境：

```powershell
.\venv\Scripts\Activate.ps1
```

看到：

```text
(venv)
```

之後執行：

```powershell
python run.py
```

會同時啟動後端（FastAPI，`http://127.0.0.1:8000`）跟前端（Vite dev server，
`http://localhost:5173`），並自動開瀏覽器。關掉的話在終端機按 `Ctrl+C` 即可。

## 校園法規問答（RAG）

法規文件放在 `data/`（PDF、Word、OpenDocument，`.doc`、`.odt` 需要裝
[LibreOffice](https://www.libreoffice.org/download/download/) 自動轉檔）。這些檔案不在 git 裡，
用爬蟲從學校網站抓：

```powershell
python -m backend.rag.crawler --dry-run   # 先看會抓哪些檔案、檔名對不對
python -m backend.rag.crawler             # 抓到 data/<來源>/，例如 data/教務處註冊組/
```

* 要抓哪些網站設定在 `backend/rag/crawler_sources.py`（約 80 個單位，每個網站的狀況都寫在裡面）。重抓時沒變的檔案不會再下載，
  網站上更新的檔案會覆蓋，網站上已經拿掉的檔案會移到 `storage/crawler/removed/`。
  一個來源一次要移走 10 份以上、而且超過原本一半的文件時，當成網站改版、清單沒讀到，先不移，紀錄裡會寫錯誤
  （2026-10-18 學務處網站改版，舊的下載頁只剩空殼，57 份文件就這樣被當成全部下架）。看過網站、確定真的拿掉了，
  再用 `python -m backend.rag.crawler --source 名稱 --allow-mass-removal` 跑那個來源。
* 有些資訊不是附檔而是網頁本身（獎學金一覽、宿舍 Q&A），會存成 `.md`，海報圖片（英文畢業門檻）
  另存成 PDF，讓 RAG 用圖片轉錄讀（挑到網頁時會一起帶上）。網頁裡的瀏覽人次、今天日期這類每次都不一樣的
  內容會拿掉，不然每次重抓都會被當成改版、重做卡片。
* 總務處、生醫理工學院的網頁是 JavaScript 載入的，原始 HTML 裡沒有內容，這兩個來源用 Playwright 的
  無頭 Chromium 渲染完再讀（`crawler_sources.py` 的 `render=True`），所以爬蟲也要先跑過
  `python -m playwright install chromium`。
  總務處的「校園餐廳介紹」是分類在下拉選單、一頁 10 筆要按下一頁的清單（`Page(categories=True)`），
  爬蟲的瀏覽器會逐一選分類、翻頁，再打開每家店的詳細頁，整理成依地點分組、有營業時間、電話跟發布日期的一份 Markdown。
  這份清單沒有隨時更新（2026-10 還列著整修中的松苑餐廳店家），最新的是資產組每次開學、寒暑假前公告的
  「校內餐廳商店營業時間」表（爬蟲只跟最新一則，存成「115年9月校內餐廳商店營業時間表.pdf」這樣的檔名），
  哪些餐廳整修中、便利商店、ATM 則看學校官網的〈餐廳與商店〉（`中央大學官網` 來源，頁籤內容也是 JavaScript 載入的）。
  法規問答的回答規則也寫了：寫了適用期間的營業時間表就算期間過了，只要沒有更新的一份，還是比更早的資料可靠。
  交通資訊也是這樣來的：學校官網〈聯絡與交通資訊 > 交通方式〉的四頁（大眾運輸、自行開車、汽機車停放、YouBike 與共享滑板車，
  同樣在 `中央大學官網` 來源）加上總務處事務組「本校對外交通資訊」的 PDF（公車、國道客運 9025、校際專車、中研院區間車的班次跟路線圖，
  每次更新多一則，爬蟲只跟年月日最新的中文版）。公車的即時班次在桃園公車動態資訊網，文件只有路線、站牌、車資跟連結，
  所以不做即時班次查詢。
  學務處 2026-10 改版後的下載專區也是 JavaScript 載入的，但它讀的 `/api/downloads/` 不用登入，
  跟電機系一樣直接讀網站的 API（`Source.api`，`crawler.osa_documents`），不用開瀏覽器一頁一頁按。
* 每個檔案的來源網址記在 `data/.crawler_manifest.json`。不在裡面的檔案（自己手動放進 `data/` 的）
  爬蟲不會動。`python -m backend.rag.crawler --legacy` 可以檢查這些手動檔跟爬到的檔案有沒有重複，
  加 `--move-duplicate-legacy` 會把內容一模一樣的移到 `storage/crawler/legacy_backup/`。
  之前跟組員拿的舊 `data/`（根目錄那 77 個檔案）都已經有爬蟲抓的新版，可以直接移走再爬一次。

### 法規文件每週自動更新

`python -m backend.rag.update_documents` 會依序重抓學校網站、幫新增或改版的文件補卡片跟向量、整理新增或改版的
獎學金文件的申請資格，紀錄存在 `storage/update_logs/`（只留最近 12 份）。卡片先建好，網站開著的話
下一次查詢載入新目錄只要幾秒。平常一週只有幾份到幾十份文件要產生卡片，費用很低，紀錄的最後一行是這次的
OpenAI 用量。某個網站剛好掛掉的話，連續兩次連不上之後這一輪就先跳過它
（原本抓到的檔案照舊保留），不會讓整個更新卡住。

跑網站的這台電腦用 Windows 工作排程器每週日 03:00 執行一次（工作名稱 `NCUXplore-update-documents`），
電腦那時關機或睡眠的話，下次開機登入後會補跑。要改時間或停用，開「工作排程器」找這個名稱，
或用 PowerShell：

```powershell
Get-ScheduledTask NCUXplore-update-documents | Get-ScheduledTaskInfo   # 上次、下次執行時間
Start-ScheduledTask NCUXplore-update-documents                         # 立刻跑一次
Unregister-ScheduledTask NCUXplore-update-documents                    # 移除
```

換一台電腦跑網站時，在專案資料夾用 PowerShell 重新註冊：

```powershell
$action = New-ScheduledTaskAction -Execute "$PWD\venv\Scripts\pythonw.exe" -Argument "-m backend.rag.update_documents" -WorkingDirectory $PWD
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Sunday -At 03:00
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName NCUXplore-update-documents -Action $action -Trigger $trigger -Settings $settings
```

### 查詢流程

每個問題的流程：

0. **初篩**：文件有一千九百份左右，目錄沒辦法整份交給模型。先用卡片的向量（`text-embedding-3-large`）、
   卡片上每一題「能回答的問題」的向量跟關鍵字各排一次名，合併之後取前 60 份。問題或對話裡提到系所時，
   那個系所的文件會另外排一次名。最相關的 5 份全校性文件（學則、各處室的辦法跟常見問答）一定會放進候選，
   不會被各系所大量同類的文件擠掉。
1. **挑文件**：把問題、對話歷史跟初篩出來的「目錄卡片」（標題、類型、適用範圍、版本、摘要、
   能回答的問題）交給模型，挑出最多 4 份文件，或判斷要反問使用者、資料庫裡沒有。每張卡片只列
   跟問題最像的 4 題「能回答的問題」（依向量相似度挑，常見問答一份有幾十題，相關的那題常在後面）。
   判斷成「沒有」時會用關鍵字比對找候選文件，再確認一次。
2. **回答**：把挑中文件的全文交給模型回答，標注引用 [1]、[2]。引用編號只用來決定下方要列出哪幾份參考資料，
   送給使用者之前會拿掉，分號也會換成逗號或句號（`academic_agent.AnswerCleaner`）。

文件解析結果、目錄卡片、卡片跟每一題「能回答的問題」的向量都快取在 `storage/rag/`（以內容的 hash 當 key，檔案沒變就不會
重做）。`data/` 新增或修改檔案後，下一次查詢會自動補做，也可以先手動建好：

```powershell
python -m backend.rag.rag_documents   # 解析全部文件、補齊卡片，並印出目錄（用 6 個行程平行解析）
```

第一次建好全部一千八百份左右的文件要一兩個小時：掃描版的 PDF 每頁要用圖片轉錄（每份最多 30 頁，
`RAG_VISION_MAX_PAGES`），`.doc`、`.odt` 要用 LibreOffice 轉檔，每份文件還要呼叫模型產生卡片，
都會花 OpenAI 的費用。之後只會補新增或改過的檔案。

**改 RAG 之前跟之後都要跑評估**，分數沒變差才算改好（之前改了很多版一直修不好，就是因為
沒有固定的測試題，修好一題又弄壞另一題也不會發現）：

```powershell
python rag_eval/run_eval.py                        # 開發用題目（rag_eval/questions.json）
python rag_eval/run_eval.py --file holdout.json    # 保留測試題，不要照著它調 prompt
python rag_eval/run_eval.py --file questions_campus.json  # 第二份開發題（宿舍、圖書館、獎助學金、校園生活等常見問答）
python rag_eval/run_eval.py --file questions_units.json   # 第三份開發題（體育室、計中、國際處、課外組、語言中心等各單位）
python rag_eval/run_eval.py --file questions_dept.json    # 第四份開發題（各系所的應修科目表、資格考、系上獎學金）
python rag_eval/run_eval.py --router-only          # 只測挑文件那一步，快又便宜
python rag_eval/check_retrieval.py                 # 只看初篩有沒有把標準文件排進前 60 份，不呼叫 LLM
```

使用的模型可以用環境變數換：`RAG_ROUTER_MODEL`（挑文件，預設 gpt-5.4、不推理，`RAG_ROUTER_REASONING=none`）、
`RAG_ANSWER_MODEL`（回答，預設 gpt-5.4）、`RAG_CARD_MODEL`（產生卡片，預設 gpt-5.4）、
`RAG_EMBEDDING_MODEL`（初篩的向量，預設 text-embedding-3-large），初篩留幾份是 `RAG_ROUTER_CANDIDATES`（預設 60），
每張卡片列幾題「能回答的問題」是 `RAG_ROUTER_ANSWERS`（預設 4，0 是全部列出，挑文件的 token 會多七成）。
初篩一定保留幾份全校性文件是 `RAG_CAMPUS_RESERVE`（預設 5，0 是不保留），「能回答的問題」那份排名可以用 `RAG_ANSWER_RANKING=0` 關掉，比較效果用。

### 回答快取

法規問答一題約 US$0.09（挑文件 0.055、回答 0.031），是只經過選工具的功能的二十倍，學生問的問題又很集中
（補辦學生證、休學、畢業學分），所以同一個問題再被問到時直接用之前整理好的回答（`backend/rag/answer_cache.py`），
這一題只剩選工具約 US$0.004，回答也是馬上出來。同一段對話被選工具的模型導到法規問答兩次以上之後，連選工具都不用問，
不花錢、不到一秒。

* **怎樣算同一個問題**：對話紀錄（含這一次的問題）一樣，空白、標點、「請問」、全形半形的差別不算。
  對話紀錄不同（例如先說了「我是研究生」）就是不同的問題。另外看學年度學期、回答語言、挑文件跟回答的 prompt
  跟模型，改了 prompt 或模型舊的快取自然用不到。問題提到「今天」「什麼時候」「截止」這類跟日期有關的字時，
  只在同一天用（回答可能會依今天的日期寫「已經截止」）。
* **兩次挑到一樣的文件才用**：第一次問的回答先存起來但不用，第二次照樣問模型，兩次的決定（回答、反問、查無資料）
  一樣、最相關的文件也一樣才算確認，第三次起直接用。模型偶爾會挑錯文件或誤判查無資料，只問一次就存下來的話，
  錯的回答會一直給每個人看。
* **文件更新就重問**：記下挑到的文件的內容、卡片、新舊版標記。每週更新文件之後，挑到的文件改了、不見了、
  被標成舊版，或重新初篩時候選裡出現新增、改版的文件，就重新回答。跟這題無關的文件更新不影響。超過 30 天也重新回答一次。
* **重新查詢**：用到快取的回答下面會註明「10/18 整理好的回答」，使用者覺得不對可以按「重新查詢」，
  同一則訊息換成重新整理的回答，新的回答要再被確認一次才會給別人用。
* **回答下面的選項也一起存**：「你可能還想問」（反問時是回答選項）跟著回答存，用到快取時直接沿用，
  登入跟沒登入推薦的功能不一樣，分開存。回答重新整理之後跟著重新產生。
* **不問選工具的模型**：同一段對話（含對話紀錄）之前被選工具的模型導到法規問答兩次以上、回答也確認過，
  就直接用快取回答。登入跟沒登入分開算（登入後「畢業要修幾學分」可能會被導到學業分析），
  選工具的 prompt 或工具說明改了，之前記的次數就不算（`supervisor_agent.regulation_route`）。
* 個人資料不會進快取：法規問答只讀 `data/` 的文件，不會用到登入後的成績、課表。快取存在 `storage/rag/answers/`
  （一題一個 JSON，裡面有原本的問題跟對話紀錄，「重新查詢」要用），最多 5,000 題，太多時刪掉最久沒用到的。
* 評估（`rag_eval/run_eval.py`）會關掉快取，量的是每次重新回答的分數。網站也可以用環境變數 `RAG_ANSWER_CACHE=0` 關掉。
  改了法規問答的流程（不只是 prompt 或模型）而且會影響回答時，把 `answer_cache.py` 的 `CACHE_VERSION` 加一。

```powershell
python -m backend.rag.answer_cache                 # 快取幾題、用了幾次、最常被問的問題
python -m backend.rag.answer_cache --delete 學生證  # 發現某個回答有錯：刪掉對話裡有這個字的快取
python -m backend.rag.answer_cache --clear         # 全部刪掉
```

### 標準答案

回答快取只認同一個問題（「補辦學生證要多少錢」跟「學生證掉了補辦費用」算兩題），而且每題都要先讓模型回答兩次。
常被問的問題另外有標準答案（`backend/rag/standard_answers.json`）：對照 `data/` 的文件寫好的回答，每則有幾種問法、
根據哪幾份文件。使用者的問題跟某一則講的是同一件事，就直接用標準答案，不用挑文件、讀全文，
回答下面會註明「標準答案（10/19 整理）」，一樣可以按「重新查詢」。目前 139 則、近六百種問法，
大多是評估題庫裡的常見問題（學則、學雜費、宿舍、圖書館、獎助學金、運動中心、出國交換等），
另外有系所自己的規定（各系的應修科目表、博士班資格考、系上的獎學金）、八個學院的英文畢業門檻
（工、理、文、管理、資電、地科、生醫、客家，管理學院另有碩士班進修英文）跟其中六個學院的英檢獎勵（文、管理學院在目錄裡沒有學院層級的獎勵辦法）。

* **怎麼配**（`standard_answers.match`），三關都過才用。配錯比查不到糟（拿到別系的規定），所以寧可不配：
  1. 向量：問題跟每一則的每種問法比相似度，取最像的 3 則當候選。第 2 關的規則不過的不佔名額，
     各學院的英文門檻這種同類的很多則時，問題講的那個學院的才不會被別學院比較像的擠掉。
  2. 規則（不呼叫模型）：問題裡的數字（年度、分數）標準答案要寫到，只適用某學制的要問題講到那個學制，
     全校的規定問題講到系所或學院時不用（系所可能另訂），系所不能另訂的（例如補辦學生證）標成 `any_unit` 才照樣用。
     只適用某些系所或學院的（`units`），問題要講到那個系所，學院的規定講到學院或學院底下的系所都算。
  3. 模型確認：gpt-5.4-mini 看問題跟候選的答案，判斷能不能完整回答，不確定就不用（一題約 US$0.001）。
* 只用在一句話就問完的中文問題。有前文的（「那物理系呢」）、英文問題、問「今天」「這學期」「還來得及嗎」這類
  跟今天日期有關的，照一般流程。配到之後存成一筆確認過的回答快取，同一個問題下次連確認都不用。
* **文件改了就停用**：每則記下根據的文件的內容 hash，文件內容改了、不見了、被標成舊版，那一則就先不用，
  每週更新文件的紀錄最後會列出要重看的標準答案。標準答案改了，之前存的快取也跟著不用。
* 評估（`run_eval.py`）會關掉標準答案，量的是一般流程。網站可以用 `RAG_STANDARD_ANSWERS=0` 關掉。

```powershell
python -m backend.rag.standard_answers                 # 幾則、哪些因為文件改了先停用
python -m backend.rag.standard_answers --try "問題"    # 看這個問題會配到哪一則、每一關的結果
python -m backend.rag.standard_answers --hash 檔名     # 新增標準答案時算文件的 text_sha256
python rag_eval/run_standard.py                        # 配對測試，「配錯」要是 0
python rag_eval/run_standard.py --judge                # 另外用評估的評分模型檢查標準答案本身
```

新增或修改標準答案（或改了配對的規則、prompt）都要跑 `run_standard.py`。配對測試的題目在
`rag_eval/standard_match.json`：每題標應該配到哪一則，或不該配到任何一則（`null`，故意找的相近但標準答案沒涵蓋的問題）。

### 獎學金推薦

獎學金推薦（agent 工具 `recommend_scholarships_for_me`）用的也是 `data/` 裡的文件，分成兩步：

1. **整理資格**：標題有「獎學金」「助學金」「獎勵」「補助」這類字的文件（申請表、舊版除外，約 150 份），
   每份請模型把資格拆成欄位：學制跟年級、限定的學院或系所、成績跟排名門檻、要不要各科及格、身分條件
   （清寒、原住民、身心障礙、語言檢定等）、金額、申請期間。結果快取在 `storage/rag/scholarships/`，
   文件沒變就不會重做。同一個獎學金出現在好幾份文件時合併成一筆：資格以辦法為準，金額、名額跟截止日以
   最新的〈各項獎學金一覽表〉為準。
2. **比對**：查詢時拿成績單上的資料逐條比對，不呼叫模型。成績單看得出來的條件都符合的列成「符合資格」，
   成績符合但有身分條件、或資料不夠判斷的列成「還要確認條件」。其他條件都確定符合、只有平均或排名沒到門檻，
   而且差得不多的（平均差 5 分以內、這學期考得到，排名差 10 個百分點以內、也不到門檻的兩倍）列成「只差成績」：
   平均寫差幾分、這學期要考幾分下次申請才符合（看累計平均的用 GPA 試算的算法），排名要看同學的成績沒辦法試算，
   只寫目前排名跟門檻。其他的不列出。

第一次要整理一百多份文件（約 5 分鐘、會花 OpenAI 的費用），先手動跑一次，不然第一個查詢要等：

```powershell
python -m backend.analysis.scholarship_tools          # 只整理新增、改版的文件
python -m backend.analysis.scholarship_tools --list   # 列出整理好的每一項獎學金，檢查整理得對不對
```

改了整理資格的 prompt 或欄位要把 `scholarship_tools.py` 的 `SCHOLARSHIP_VERSION` 加一，舊快取才會失效。
整理用的模型是 `SCHOLARSHIP_MODEL`（預設 gpt-5.4）。限制：成績單上沒有操行成績，操行門檻只會提醒使用者
自己確認；成績單只有學期排名，「前一學年排名」用上下學期的排名判斷，兩學期一個在門檻內、一個不在時會列成要確認。

## 離線模式

OpenAI 用不了（額度用完、沒網路、金鑰失效）時，系統自動切到離線模式，完全不呼叫 OpenAI：

* **個人功能照常**：課表、學業分析、畢業總檢、GPA 試算、獎學金、時數、活動、宿舍報修、校曆、課程查詢本來就不用模型。
  選工具改用關鍵字規則（`backend/agent/offline_router.py`），問句要有「我」才走個人功能
  （「我能畢業嗎」是畢業總檢，「資工系畢業要修幾學分」是法規）。
* **法規問答**（`backend/rag/offline_search.py`）：先配標準答案，把問題跟每一則標準答案的各種問法比字元二元組的相似度，
  再過 `standard_answers.passes_rules`。沒有模型確認那一關，所以門檻訂得比較嚴，寧可配不到也不配錯。
  配不到就列出最相關文件的原文段落，不生成答案。
* **Gemini 備援（選用）**（`backend/rag/gemini_answer.py`）：`.env` 有 `GEMINI_API_KEY`（到 Google AI Studio 免費申請）時，
  配不到標準答案的法規問題改由 Gemini 根據離線檢索挑出的文件寫回答，後面附原文參考資料跟「請以原文為準」的提醒。
  送給 Google 的只有問題文字跟公開的法規文件內容，沒有帳號、成績或對話紀錄。沒金鑰、被限額、連不上就退回列原文。
  `GEMINI_MODEL` 可以指定模型，`NCUXPLORE_GEMINI=0` 關掉。
* **建議問題**：不呼叫模型，只推薦離線答得出來的範例問題。
* 回答上方會多一個「離線模式」的提示（SSE `offline` 事件），`/api/health` 也回報 `offline`。

進入的方式：

* 在 `.env` 寫 `NCUXPLORE_OFFLINE=1`：一直離線，不會先試一次 OpenAI 再失敗（展示、沒網路時用）。
* 自動：呼叫 OpenAI 遇到 429、401、連不上、逾時就記下來，之後的訊息直接離線。過 10 分鐘
  （`NCUXPLORE_OFFLINE_RETRY` 秒數）下一則訊息會再試一次線上，成功就回到線上。

改了標準答案、配對規則之後跑 `python rag_eval/run_standard_offline.py`（不呼叫 OpenAI，「配錯」要是 0，
`--sweep` 掃門檻、`--show` 列出沒配到的題目）。展示前跑 `python -m backend.demo_check` 確認離線的展示問題都答得出來。

## OpenAI 用量

每次呼叫 OpenAI（選工具、挑文件、回答、建議問題、向量、文件卡片、整理獎學金、評估的評分）都會記一筆
token 數跟估計金額，存在 `storage/usage/`（一個月一個 `.jsonl`）。紀錄裡沒有問題或回答的內容。

```powershell
python -m backend.usage_log                 # 最近 7 天：合計、依來源、依用途、每天、每次提問平均花多少
python -m backend.usage_log --days 30
python -m backend.usage_log --month 2026-10
```

* 金額是用 `usage_log.py` 的 `PRICES`（OpenAI 官網的公開單價）估的，OpenAI 調價要改那裡，實際帳單以
  OpenAI 後台為準。沒有單價的模型會另外列出，不算進金額。
* 來源分成網站、法規評估、選工具評估、每週更新文件等。網站跟法規評估的每一題會標同一個提問編號，
  統計會分開算「法規問答」跟其他功能每題平均花多少（2026-10 實測法規問答一題約 US$0.09，
  其中挑文件約六成，查校曆這類只經過選工具的約 US$0.005）。
* 法規問答用了回答快取時記一筆 0 token 的「快取命中」，用了標準答案記「標準答案」（省下的用一題平均 US$0.09 估），
  統計最後會列「法規問答快取：幾次直接用了之前整理的回答（其中標準答案幾次），約省下多少」，
  每次提問的平均也會另外列「法規問答（快取）」。
* `rag_eval/run_eval.py`、`agent_eval/run_routing.py` 跑完最後一行會印這次評估的用量。
* 新增呼叫 OpenAI 的地方要記錄用量：SDK 的回應用 `usage_log.record_response`，LangChain 的訊息用
  `usage_log.record_message`，串流要加 `stream_options={"include_usage": True}`。

## 回答的回饋

文字回答（法規問答、查校園生活資訊這類）下面有「有幫助」「沒幫助」兩個小按鈕，按沒幫助會再問一句原因
（答案不對、資料過期了、沒回答到我問的、不夠完整、其他），一鍵選就好。存在 `storage/feedback/`
（一個月一個 `.jsonl`），只放在這台電腦，**不跟帳號連在一起**（沒有學號跟 token）。

```powershell
python -m backend.feedback_log                 # 最近 30 天：有幫助比例、依回答種類、沒幫助的原因跟最常引用的文件
python -m backend.feedback_log --days 7
python -m backend.feedback_log --list          # 另外列出每一則沒幫助的問題
```

* 紀錄有問題、回答的前半段、回答種類（標準答案、快取的回答、一般回答）跟參考資料的檔名，
  事後才看得出哪一類的回答不好、要補哪份文件或標準答案。同一則回答按了又改只算最後一次。
* 「沒幫助的回答最常引用的文件」是優先檢查的名單：文件過期、解析不好或需要寫標準答案的，通常會排在前面。

## 測試

```powershell
# 後端（pytest，在專案根目錄跑，會跑 tests/ 底下全部的測試）
python -m pytest

# 前端（Vitest）
cd frontend
npm test
```

這兩組測試在 GitHub 上也會自動跑：每個 PR、還有併進 `main` 之後（`.github/workflows/tests.yml`），
結果顯示在 PR 下方的檢查。CI 裡只有 `requirements.txt` 列的套件，加了新套件要記得寫進去，
不然 CI 會失敗。新的測試檔放在 `tests/`、檔名用 `test_` 開頭就會自動被跑到（設定在 `pytest.ini`）。

改了 agent 的系統提示、工具說明（`agent_tools.py` 的 docstring）或 supervisor 用的模型之後，
跑 `python agent_eval/run_routing.py` 檢查 agent 會不會選對工具（只看選了哪個工具，不會真的
執行，不用登入，但需要 `OPENAI_API_KEY`）。

`tests/manual/` 底下的 `test_hours_activity.py`（活動查詢、時數、報名）跟 `course_search.py`（要登入選課系統的搜尋，舊做法）
是直接執行的腳本（例如 `python tests/manual/course_search.py`），登入的部分需要 `.env` 裡有
`NCU_USERNAME`/`NCU_PASSWORD`，`python -m pytest` 不會跑它們，用法看檔案開頭的說明。
