"""Unit tests verifying calend_ru holiday news persistence and TOP ranking consistency."""

from datetime import datetime, timezone
import pytest

from pulse.db.repo import NewsRepo
from pulse.digest.ranker import TopicRanker


class FakeSupabaseClient:
    """Mock Supabase client for repo tests."""

    def __init__(self) -> None:
        self.rows: list[dict] = []

    def table(self, name: str):
        return FakeTable(self.rows)


class FakeTable:

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self._filter_source_id = None
        self._filter_status = None
        self._filter_url = None
        self._filter_id = None
        self._mode = "select"
        self._data_to_upsert = None

    def select(self, cols: str):
        self._mode = "select"
        return self

    def insert(self, data: dict):
        self._mode = "insert"
        self._data_to_upsert = dict(data)
        if "id" not in self._data_to_upsert:
            self._data_to_upsert["id"] = f"id_{len(self.rows) + 1}"
        if "collected_at" not in self._data_to_upsert:
            self._data_to_upsert["collected_at"] = datetime.now(timezone.utc).isoformat()
        self.rows.append(self._data_to_upsert)
        return self

    def update(self, data: dict):
        self._mode = "update"
        self._data_to_upsert = data
        return self

    def upsert(self, data: dict, on_conflict: str = ""):
        return self.insert(data)

    def eq(self, field: str, val: str):
        if field == "source_id":
            self._filter_source_id = val
        elif field == "status":
            self._filter_status = val
        elif field == "url":
            self._filter_url = val
        elif field == "id":
            self._filter_id = val
        return self

    def gte(self, field: str, val: str):
        return self

    def lt(self, field: str, val: str):
        return self

    def range(self, start: int, end: int):
        return self

    def limit(self, limit_val: int):
        return self

    def execute(self):
        if self._mode == "update" and self._filter_id and self._data_to_upsert:
            for r in self.rows:
                if r.get("id") == self._filter_id:
                    r.update(self._data_to_upsert)
                    return FakeResult([r])
            return FakeResult([])

        matched = list(self.rows)
        if self._filter_source_id:
            matched = [r for r in matched if r.get("source_id") == self._filter_source_id]
        if self._filter_status:
            matched = [r for r in matched if r.get("status") == self._filter_status]
        if self._filter_url:
            matched = [r for r in matched if r.get("url") == self._filter_url]
        return FakeResult(matched)


class FakeResult:

    def __init__(self, data: list[dict]) -> None:
        self.data = data


def test_save_calend_ru_article_sets_scored_status() -> None:
    fake_client = FakeSupabaseClient()
    repo = NewsRepo(client=fake_client)

    headline = "22 - Всемирный день без автомобиля"
    url = "https://www.calend.ru/?date=2026-09-22"
    saved = repo.save_calend_ru_article(headline=headline, url=url, summary="Праздник дня")

    assert saved["status"] == "scored"
    assert saved["virality"] == 10
    assert saved["relevance"] == 4
    assert saved["significance"] == 3
    assert saved["ru_headline"] == "Всемирный день без автомобиля"


def test_save_calend_ru_updates_existing_without_delete() -> None:
    fake_client = FakeSupabaseClient()
    repo = NewsRepo(client=fake_client)

    url = "https://www.calend.ru/?date=2026-09-22"
    item1 = repo.save_calend_ru_article(headline="22 - День 1", url=url)
    assert item1["ru_headline"] == "День 1"

    item2 = repo.save_calend_ru_article(headline="22 - День 1, День 2", url=url)
    assert item2["ru_headline"] == "День 1, День 2"
    assert len(fake_client.rows) == 1


def test_get_scored_24h_news_includes_target_date_calend_ru() -> None:
    fake_client = FakeSupabaseClient()
    repo = NewsRepo(client=fake_client)

    # Add calend_ru article updated past cutoff
    target_date = "2026-09-22"
    url = f"https://www.calend.ru/?date={target_date}"
    repo.save_calend_ru_article(headline="22 - День праздника", url=url)

    items = repo.get_scored_24h_news(target_date_str=target_date)
    assert any(i.get("source_id") == "calend_ru" for i in items)
