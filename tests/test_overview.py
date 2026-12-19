from datetime import datetime

from backend.analysis import overview

NOW = datetime(2026, 12, 19, 14, 2)

CHECK = {
    "can_graduate": False, "headline": "離畢業還有 3 項條件沒完成", "summary": "還要補 3 項。",
    "department": "資訊工程學系", "cohort": "113",
    "items": [
        {"title": "畢業總學分", "status": "todo", "progress": "118 / 128 學分", "ratio": 0.92, "lines": ["還差 10 學分"], "how": "選修補", "asks": []},
        {"title": "服務學習", "status": "todo", "progress": "1 / 2 門", "ratio": 0.5, "lines": ["還差 1 門"], "how": "", "asks": [{"label": "有哪些課", "question": "有哪些服務學習課？"}]},
        {"title": "學習護照", "status": "pending", "progress": "", "ratio": None, "lines": [], "how": "等時數核發", "asks": []},
        {"title": "體育", "status": "done", "progress": "", "ratio": None, "lines": [], "how": "", "asks": []},
    ],
}


def test_graduation_summary_picks_total_and_gaps():
    summary = overview.graduation_summary(CHECK)
    assert summary["progress"] == "118 / 128 學分" and summary["ratio"] == 0.92
    assert [g["title"] for g in summary["gaps"]] == ["服務學習", "學習護照"]
    assert summary["gaps"][0]["label"] == "差 1 門" and summary["gaps"][0]["ask"] == "有哪些服務學習課？"
    assert summary["gaps"][1]["ask"] == overview.ASK_GRADUATION


def test_graduation_summary_none_without_data():
    assert overview.graduation_summary(None) is None


def test_logged_out_overview_is_empty():
    data = overview.build_overview(NOW, {"items": []}, logged_in=False)
    assert data["graduation"] is None and data["statuses"] == [] and data["status"] == "ready"


def test_rows_only_for_loaded_parts():
    reminders = {"items": [
        {"kind": "repair", "title": "日光燈不亮", "when": ""},
        {"kind": "activity", "title": "職涯講座", "when": "12/10 14:00"},
    ]}
    data = overview.build_overview(
        NOW, reminders, logged_in=True, graduation=CHECK,
        grades={"gpa": 3.79, "average": 85.55, "credits": 75, "trend": [3.5, 3.8]},
        scholarships=[{"name": "羅家倫獎學金"}], near_scholarships=[{"name": "李國鼎"}],
        registrations=[], repairs=[], loading=[], failed=[],
    )
    rows = {r["key"]: r for r in data["statuses"]}
    assert rows["grades"]["value"] == "GPA 3.79" and "進步" in rows["grades"]["detail"]
    assert rows["scholarships"]["value"] == "1 項符合" and "只差成績" in rows["scholarships"]["detail"]
    assert rows["repairs"]["tone"] == "warn" and rows["repairs"]["value"] == "1 件還沒完成"
    assert rows["activities"]["detail"].endswith("職涯講座")
    assert data["graduation"]["progress"] == "118 / 128 學分"


def test_loading_parts_have_no_row_and_status_is_loading():
    data = overview.build_overview(NOW, {"items": []}, logged_in=True, loading=["grades", "repairs"])
    assert data["status"] == "loading" and data["loading"] == ["成績", "宿舍報修"] and data["statuses"] == []


def test_overview_has_no_semicolon():
    text = str(overview.build_overview(NOW, {"items": []}, logged_in=True, graduation=CHECK))
    assert "；" not in text
