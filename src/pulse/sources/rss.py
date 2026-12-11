"""RSS feed source adapter using httpx and feedparser."""

import contextlib
from datetime import datetime, timedelta, timezone
import html
import re
import time
from typing import Any

import feedparser
import httpx

from pulse.logging import get_logger
from pulse.sources.base import BaseSourceAdapter, NewsArticle

logger = get_logger("pulse.sources.rss")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_RU_MONTHS_GENITIVE = {
    1: "января",
    2: "февраля",
    3: "марта",
    4: "апреля",
    5: "мая",
    6: "июня",
    7: "июля",
    8: "августа",
    9: "сентября",
    10: "октября",
    11: "ноября",
    12: "декабря",
}


def strip_html(text: Any) -> str:
    """Remove HTML tags and normalize whitespace."""
    if not text or not isinstance(text, str):
        return ""
    clean = re.sub(r"<[^>]+>", " ", text)
    return " ".join(clean.split()).strip()


class RSSSourceAdapter(BaseSourceAdapter):
    """Adapter for RSS/XML news feeds using httpx and feedparser."""

    def __init__(
        self,
        source_id: str,
        feed_url: str,
        name: str = "",
        category: str = "general",
    ) -> None:
        self.source_id = source_id
        self.feed_url = feed_url
        self.url = feed_url
        self.name = name or source_id
        self.category = category

    async def fetch_latest(self) -> list[NewsArticle]:
        """Fetch latest entries from RSS feed using httpx and feedparser.

        Returns:
            list[NewsArticle]: Parsed news articles.
        """
        articles: list[NewsArticle] = []
        try:
            async with httpx.AsyncClient(
                timeout=10.0, follow_redirects=True, verify=False
            ) as client:
                headers = {"User-Agent": DEFAULT_USER_AGENT}
                resp = await client.get(self.feed_url, headers=headers)
                if resp.status_code != 200:
                    logger.warning(
                        "rss_fetch_non_200",
                        source_id=self.source_id,
                        url=self.feed_url,
                        status_code=resp.status_code,
                    )
                    return []
                raw_xml = resp.text

            parsed = feedparser.parse(raw_xml)
            for entry in parsed.entries:
                headline = getattr(entry, "title", "").strip()
                link = getattr(entry, "link", "").strip()
                if not headline or not link:
                    continue

                summary_raw = getattr(entry, "summary", "") or getattr(entry, "description", "")
                summary_clean = strip_html(summary_raw)[:300]

                pub_date = datetime.now(timezone.utc)
                if hasattr(entry, "published_parsed") and entry.published_parsed:
                    with contextlib.suppress(Exception):
                        ts = time.mktime(entry.published_parsed)
                        pub_date = datetime.fromtimestamp(ts, tz=timezone.utc)

                articles.append(
                    NewsArticle(
                        source_id=self.source_id,
                        headline=headline,
                        summary=summary_clean,
                        url=link,
                        published_at=pub_date,
                    )
                )
        except Exception as e:
            logger.warning(
                "rss_fetch_failed",
                source_id=self.source_id,
                url=self.feed_url,
                error=f"{type(e).__name__}: {e}",
            )

        return articles


class CalendRuAdapter(RSSSourceAdapter):
    """Adapter that merges all daily holidays into a single news article.

    Filters RSS entries by today's date (Moscow time, UTC+3) and merges
    matching holidays into one combined headline. Falls back to my-calend.ru
    when calend.ru is unreachable from the server.
    """

    FALLBACK_URL = "https://my-calend.ru/holidays"

    @staticmethod
    def _extract_titles_from_rss(articles: list[NewsArticle], today_day: int) -> list[str]:
        """Extract up to 5 holiday titles matching today's day-of-month from RSS entries."""
        titles: list[str] = []
        for a in articles:
            match = re.match(r"^(\d+)\s*-\s*(.+)", a.headline)
            if match and int(match.group(1)) == today_day:
                clean = match.group(2).strip()
                if clean and len(titles) < 5:
                    titles.append(clean)
        return titles

    @classmethod
    def parse_my_calend_html(cls, raw_html: str, today_day: int, today_month: int) -> list[str]:
        """Parse up to 5 holiday titles for today's Moscow date from my-calend.ru HTML."""
        month_name = _RU_MONTHS_GENITIVE.get(today_month, "")
        if not raw_html or not month_name:
            return []

        section_pattern = re.compile(
            rf"Праздники\s+сегодня,\s*{today_day}\s+{month_name}\b.*?"
            rf'<ul\s+class=["\']holidays-items["\'][^>]*>(.*?)</ul>',
            re.IGNORECASE | re.DOTALL,
        )
        section_match = section_pattern.search(raw_html)
        if not section_match:
            return []

        list_html = section_match.group(1)
        titles: list[str] = []
        for li_raw in re.findall(r"<li[^>]*>(.*?)</li>", list_html, re.DOTALL | re.IGNORECASE):
            li_no_form = re.sub(r"<form\b[^>]*>.*?</form>", " ", li_raw, flags=re.DOTALL | re.IGNORECASE)
            clean = html.unescape(strip_html(li_no_form)).strip()
            if clean and clean not in titles:
                titles.append(clean)
                if len(titles) >= 5:
                    break
        return titles

    async def _fetch_my_calend_titles(self, today_day: int, today_month: int) -> list[str]:
        """Fetch today's holidays from fallback my-calend.ru page."""
        try:
            async with httpx.AsyncClient(
                timeout=10.0, follow_redirects=True, verify=False
            ) as client:
                resp = await client.get(self.FALLBACK_URL, headers={"User-Agent": DEFAULT_USER_AGENT})
                if resp.status_code != 200:
                    logger.warning(
                        "calend_fallback_non_200",
                        url=self.FALLBACK_URL,
                        status_code=resp.status_code,
                    )
                    return []
                return self.parse_my_calend_html(resp.text, today_day, today_month)
        except Exception as e:
            logger.warning(
                "calend_fallback_failed",
                url=self.FALLBACK_URL,
                error=f"{type(e).__name__}: {e}",
            )
            return []

    async def fetch_latest(self) -> list[NewsArticle]:
        moscow_now = datetime.now(timezone.utc) + timedelta(hours=3)
        today_day = moscow_now.day
        today_month = moscow_now.month
        today_str = moscow_now.strftime("%Y-%m-%d")

        articles = await super().fetch_latest()
        titles = self._extract_titles_from_rss(articles, today_day)

        if not titles:
            logger.info("calend_ru_using_fallback", date=today_str, fallback_url=self.FALLBACK_URL)
            titles = await self._fetch_my_calend_titles(today_day, today_month)

        if not titles:
            return []

        combined_headline = "Праздники сегодня: " + ", ".join(titles)

        merged = NewsArticle(
            source_id=self.source_id,
            headline=combined_headline,
            summary="Сегодня отмечаются: " + ", ".join(titles),
            url=f"https://www.calend.ru/?date={today_str}",
            published_at=datetime.now(timezone.utc),
        )
        return [merged]


