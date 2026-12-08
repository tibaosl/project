import pytest

from backend import feedback_log, usage_log
from backend.rag import answer_cache, standard_answers


@pytest.fixture(autouse=True)
def _usage_log_in_temp_dir(tmp_path_factory, monkeypatch):
    """測試裡用假回應呼叫到的用量紀錄寫到暫存資料夾，不要混進 storage/usage/ 的真實紀錄。"""
    monkeypatch.setattr(usage_log, "LOG_DIR", tmp_path_factory.mktemp("usage"))


@pytest.fixture(autouse=True)
def _feedback_log_in_temp_dir(tmp_path_factory, monkeypatch):
    """回答的回饋紀錄（feedback_log）也寫到暫存資料夾。"""
    monkeypatch.setattr(feedback_log, "FEEDBACK_DIR", tmp_path_factory.mktemp("feedback"))


@pytest.fixture(autouse=True)
def _answer_cache_in_temp_dir(tmp_path_factory, monkeypatch):
    """法規問答的回答快取也寫到暫存資料夾，每個測試一個新的（不會用到別的測試存的回答）。
    執行測試的環境變數關掉快取時也照樣打開，測的是程式本身。"""
    monkeypatch.setattr(answer_cache, "CACHE_DIR", tmp_path_factory.mktemp("answers"))
    monkeypatch.setattr(answer_cache, "ENABLED", True)
    monkeypatch.setattr(answer_cache, "_state", {"catalog": None, "state": None})
    monkeypatch.setattr(answer_cache, "_version_cache", {})


@pytest.fixture(autouse=True)
def _no_standard_answers(monkeypatch):
    """標準答案（standard_answers.json）預設關掉：檔案裡的題目跟真的文件綁在一起，配對又要算向量、呼叫模型。
    測標準答案的測試自己打開、換成假的題目。"""
    monkeypatch.setattr(standard_answers, "ENABLED", False)
    monkeypatch.setattr(standard_answers, "_loaded", {"key": None, "answers": [], "vectors": None, "owners": None})
