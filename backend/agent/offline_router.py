"""離線時用規則選工具（2026-12-19 加的，見 backend/offline.py）。

線上是 gpt-5.4-mini 看工具說明挑工具，離線沒有模型，改成關鍵字規則：個人資料的問法（「我」加上課表、成績、
畢業、獎學金、時數…）很固定，對應到不用 OpenAI 的工具。route() 回傳 (工具名稱, 參數)，認不出來就回傳 None，
呼叫端接著走離線的法規問答（標準答案配對，或列文件原文）。

只做「很有把握」的對應：問題裡有「我」才走個人工具（「資工系畢業要修幾學分」是法規，不是我的畢業總檢）。
"""

import re
from typing import Optional

Route = tuple[str, dict]

_PERSONAL = re.compile(r"我|自己|本人")
_FILLER = re.compile(
    r"請問|幫我|可以|有哪些|有什麼|有沒有|想要|想|查詢|查一下|查|找一下|找|搜尋|推薦|的課|課程|開課|開在|"
    r"嗎|呢|吧|啊|呀|的|是|在|有|要|我|你|一下|什麼|哪些|哪個|哪裡|怎麼|如何|多少|幾|這學期|下學期|本學期"
)


def _has(text: str, *words: str) -> bool:
    return any(word in text for word in words)


def _period(text: str, default: str) -> str:
    if _has(text, "今天", "今日"):
        return "today"
    if _has(text, "明天", "明日"):
        return "tomorrow"
    if _has(text, "下週", "下星期", "下禮拜", "下周"):
        return "next_week"
    if _has(text, "這週", "本週", "這星期", "這禮拜", "這周", "本周"):
        return "this_week"
    if _has(text, "七天", "7天", "7 天", "接下來", "最近"):
        return "next_7_days"
    return default


def _topic(text: str) -> str:
    """把問句裡的虛字、問法拿掉，剩下的就是要找的東西（課名、活動名、老師）。"""
    rest = _FILLER.sub(" ", text)
    rest = re.sub(r"[？?！!。，,、：:；;「」『』（）()]", " ", rest)
    words = [re.sub(r"課$", "", w) if len(w) > 2 else w for w in rest.split()]  # 「日文課」找的是「日文」
    words = [w for w in words if len(w) >= 2 or w.isascii()]
    return max(words, key=len) if words else ""


_EEC_WORDS = re.compile(
    r"ee-?class|eeclass|ee class|作業|還沒交|沒交|未交|要交|繳交|交什麼|截止|分數|成績|幾分|公告|教材|講義|投影片|"
    r"老師|新的|最近|這週|本週|有沒有|有哪些|有什麼|哪些|什麼|多少|在哪|怎麼樣|的|嗎|呢|我|你|請問|幫我|一下|查|看|有",
    re.IGNORECASE,
)


def _assignment_name(t: str) -> str:
    """問句裡的作業名稱：「作業 1」「hw2」「第三次作業」，沒有就是空的。"""
    m = re.search(r"(作業|hw|HW|Hw)\s*[0-9一二三四五六七八九十]+", t) or re.search(r"第\s*[0-9一二三四五六七八九十]+\s*次作業", t)
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def _eeclass_route(t: str, personal: bool) -> Optional[Route]:
    """ee-class：作業、課程公告、教材。講到 ee-class 一定是；沒講時要有「作業」「老師的公告」這類明確字眼。"""
    mentions = bool(re.search(r"ee-?class|eeclass|ee class", t, re.IGNORECASE))
    name = _assignment_name(t)
    homework = _has(t, "作業") or bool(name)
    if re.search(r"(以前|過去|去年|歷年|之前|\d{3}[12]).{0,6}(修過|修的|上過|的課|學期)", t) and (mentions or _has(t, "修過", "歷年")) \
            and not _has(t, "開課", "開了", "哪些老師"):
        semester = re.search(r"(\d{3}[12])", t)
        return "check_eeclass", {"scope": "history", "course": semester.group(1) if semester else ""}
    announcement = _has(t, "公告") and _has(t, "老師", "課程", "助教", "ee") or (mentions and _has(t, "公告"))
    material = _has(t, "教材", "講義", "投影片") and not _has(t, "規定", "辦法", "補助", "費用", "申請")
    if not (mentions or homework or announcement or material):
        return None
    if homework and not (mentions or personal or _has(t, "還沒交", "沒交", "未交", "要交", "截止", "繳交", "分數", "幾分", "下載", "附件", "檔案", "題目")):
        return None  # 「作業系統」「暑期作業的規定」這類不是在問自己的作業
    if re.search(r"作業系統|作業程序|作業要點|作業規定|作業辦法", t):
        return None
    submit = bool(re.search(r"(我要|我想|想要|想|幫我|可以|如何|怎麼|要|來).{0,3}(交|繳交|上傳|提交)", t)) and homework \
        and not _has(t, "還沒交", "沒交", "未交", "有哪些", "哪些", "有沒有", "截止", "分數", "幾分", "什麼", "幾份", "多少")
    if submit:
        return "prepare_homework_submission", {"assignment": name or _topic(_EEC_WORDS.sub(" ", t)), "course": ""}
    if homework and name and _has(t, "下載", "附件", "檔案", "說明", "題目", "規定", "格式", "詳細", "內容"):
        return "check_eeclass", {"scope": "assignment", "course": "", "assignment": name}
    if announcement:
        scope = "announcements"
    elif material:
        scope = "materials"
    elif homework and _has(t, "分數", "幾分", "成績", "批改"):
        scope = "grades"
    elif _has(t, "這學期", "有哪些課", "什麼課") and mentions and not homework:
        scope = "courses"
    else:
        scope = "todo"
    course = _topic(_EEC_WORDS.sub(" ", t))
    return "check_eeclass", {"scope": scope, "course": course if len(course) >= 2 else ""}


def route(text: str, logged_in: bool = True) -> Optional[Route]:
    """問句 -> (工具, 參數)，認不出來是 None（改走法規問答）。"""
    t = text.strip()
    personal = bool(_PERSONAL.search(t))

    # 宿舍報修
    if _has(t, "報修", "修繕") or (_has(t, "宿舍") and _has(t, "壞", "不亮", "漏水", "停水", "停電")):
        if _has(t, "怎麼報", "如何報", "怎麼申請", "電話", "聯絡", "傳達室", "管理員"):
            return "check_dorm_repairs", {"scope": "how_to_report"}
        return "check_dorm_repairs", {"scope": "mine" if personal else "dorm"}

    # 匯出行事曆
    if _has(t, "匯出", "下載") and _has(t, "行事曆", "課表", ".ics", "ics"):
        return "export_calendar_file", {}

    # ee-class（作業、公告、教材）
    eec = _eeclass_route(t, personal)
    if eec:
        return eec

    # 畢業
    if personal and _has(t, "畢業") and _has(t, "能", "可以", "還差", "差多少", "夠", "條件", "總檢", "進度", "缺"):
        return "check_my_graduation", {}
    if _has(t, "畢業總檢", "畢業檢查"):
        return "check_my_graduation", {}

    # GPA 試算
    if _has(t, "GPA", "gpa", "平均") and _has(t, "試算", "如果", "要考", "至少", "目標", "想拿", "要拿", "才能", "才會"):
        return "estimate_my_gpa", {}
    if personal and _has(t, "GPA", "gpa", "績點"):
        return "get_my_academic_analysis", {"focus": "grades"}

    # 學業分析
    if _has(t, "學業分析"):
        return "get_my_academic_analysis", {"focus": "overview"}
    if personal and _has(t, "成績", "排名", "名次", "平均"):
        return "get_my_academic_analysis", {"focus": "grades"}
    if personal and _has(t, "學分") and _has(t, "修了", "修過", "還差", "差多少", "幾學分", "多少學分", "缺"):
        return "get_my_academic_analysis", {"focus": "credits"}

    # 獎學金
    if _has(t, "獎學金", "助學金") and (personal or _has(t, "推薦", "適合", "符合", "可以申請", "能申請")):
        return "recommend_scholarships_for_me", {}

    # 學習護照、時數
    if _has(t, "學習護照", "時數"):
        if _has(t, "核發", "待核發", "登錄", "簽到", "簽退") or re.search(r"哪(些|個)活動", t):
            return "find_my_hour_records", {"keyword": _topic(re.sub(r"時數|學習護照|核發了?|待核發|還沒|有沒有|嗎", " ", t))}
        return "get_my_hours_dashboard", {}

    # 活動
    if _has(t, "取消報名"):
        return "preview_activity_cancellation", {"keyword": _topic(t.replace("取消報名", " "))}
    if _has(t, "已報名", "報名紀錄", "報名過", "我報名"):
        return "get_my_registered_activities", {}
    if _has(t, "活動") and _has(t, "補時數", "缺時數", "時數不足", "補足", "推薦"):
        return "recommend_activities_for_my_deficiencies", {}
    if _has(t, "報名") and personal and not _has(t, "怎麼", "如何", "辦法", "規定"):
        return "preview_activity_registration", {"keyword": _topic(t.replace("報名", " "))}
    if _has(t, "活動"):
        return "search_campus_activities", {"keyword": _topic(t.replace("活動", " "))}

    # 行程、課表
    if _has(t, "課表", "今天有什麼課", "明天有什麼課", "我的課", "哪些課要上"):
        return "get_my_schedule", {}
    if personal and _has(t, "行程", "要做什麼", "有什麼事", "有什麼要", "待辦"):
        return "get_my_agenda", {"period": _period(t, "next_7_days")}

    # 校曆
    if _has(t, "校曆", "行事曆") or (
        _has(t, "什麼時候", "幾號", "哪一天", "哪天", "日期", "幾月") and _has(t, "開學", "放假", "期中考", "期末考", "加退選", "寒假", "暑假", "註冊", "選課")
    ):
        keyword = next((w for w in ("開學", "放假", "期中考", "期末考", "加退選", "寒假", "暑假", "註冊", "選課", "停修") if w in t), "")
        period = _period(t, "")
        args = {"keyword": keyword}
        if period:
            args["period"] = period
        return "get_campus_calendar", args

    # 課程、課程綱要
    if _has(t, "評分方式", "怎麼評分", "教科書", "上課內容", "課程內容", "考試方式"):
        return "get_course_syllabus", {"course": _topic(re.sub(r"評分方式|怎麼評分|教科書|上課內容|課程內容|考試方式", " ", t))}
    if _has(t, "課程綱要", "教學大綱", "大綱", "syllabus"):
        return "get_course_syllabus", {"course": _topic(re.sub(r"課程綱要|教學大綱|大綱|syllabus", " ", t))}
    if (_has(t, "開課", "有開", "找課", "查課", "哪些課", "什麼課", "老師的課") or re.search(r"(找|查|有沒有|想修|想上).{1,12}課", t)) \
            and not _has(t, "規定", "辦法", "學分", "停修", "選課", "退選"):
        keyword = _topic(t)
        if keyword:
            return "search_course_catalog", {"keyword": keyword, "avoid_my_schedule": logged_in and _has(t, "不衝堂", "不要衝堂", "沒衝堂", "避開")}

    return None
