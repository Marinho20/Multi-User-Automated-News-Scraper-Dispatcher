from collections.abc import Iterable
from urllib.parse import urldefrag, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from database import LIKE, get_keywords, get_seen_articles, insert_seen_news

BBC_NEWS_URL = "https://www.bbc.com/news"
HTTP_TIMEOUT = (5, 15)


def normalize_article_url(link: str) -> str:
    """Resolve a BBC News link and discard any fragment."""
    return urldefrag(urljoin(BBC_NEWS_URL, link.strip())).url


def unseen_articles(
    articles: Iterable[tuple[str, str]],
    history: Iterable[tuple[str | None, str | None]],
) -> list[tuple[str, str]]:
    """Keep distinct unseen URLs and use titles for legacy rows without a URL."""
    seen_urls = {normalize_article_url(link) for _, link in history if link and link.strip()}
    legacy_titles = {title for title, link in history if not link or not link.strip()}
    unseen = []
    for title, link in articles:
        normalized_url = normalize_article_url(link)
        if normalized_url in seen_urls or title in legacy_titles:
            continue
        seen_urls.add(normalized_url)
        unseen.append((title, normalized_url))
    return unseen


def fetch_headlines() -> list[tuple[str, str]]:
    """Fetch BBC News headlines and return their titles and URLs."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        response = requests.get(BBC_NEWS_URL, headers=headers, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')
        news_data = []

        for item in soup.find_all("a", {"data-testid": "internal-link"}):
            title = " ".join(item.get_text().split())
            link = item.get("href")

            if len(title) > 10 and isinstance(link, str) and link.strip():
                url = normalize_article_url(link)
                if urlsplit(url).scheme in {"http", "https"}:
                    news_data.append((title, url))

        return news_data

    except Exception as e:
        print(f"Error finding news: {e}")
        return []


def runscaner(user_id: int) -> list[tuple[str, str]]:
    """Find unseen headlines that match the given user's preferences."""
    headlines = fetch_headlines()
    keywords = [
        (keyword.strip().lower(), preference)
        for keyword, preference in get_keywords(user_id)
        if keyword.strip()
    ]
    history = get_seen_articles(user_id)
    matches = []

    print("-" * 40)
    for title, url in headlines:
        for keyword, preference in keywords:
            if keyword in title.lower():
                if preference == LIKE:
                    matches.append((title, url))
                break

    news = unseen_articles(matches, history)
    for title, url in news:
        insert_seen_news(user_id, title, url)
    return news




