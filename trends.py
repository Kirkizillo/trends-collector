"""Consultas a Google Trends: búsquedas relacionadas y titulares de "Trending Now"."""
import random
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus

import requests
from pytrends_modern import TrendReq

ATTEMPTS = 2
PAYLOAD_RETRY_SECONDS = 30
MAX_BACKOFF_SECONDS = 180
RATE_LIMIT_MARKERS = ("429", "too many requests", "quota limit", "rate limiting", "rate limited")
RSS_URL = "https://trends.google.com/trending/rss"

_WIN, _MAC = "Windows NT 10.0; Win64; x64", "Macintosh; Intel Mac OS X 10_15_7"
_CHROME = "Mozilla/5.0 ({}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{}.0.0.0 Safari/537.36"
_FIREFOX = "Mozilla/5.0 ({}; rv:{}.0) Gecko/20100101 Firefox/{}.0"
_SAFARI = "Mozilla/5.0 ({}) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15"
USER_AGENTS = [
    _CHROME.format(_WIN, 120), _CHROME.format(_WIN, 119),
    _CHROME.format(_MAC, 120), _CHROME.format(_MAC, 119),
    _CHROME.format("X11; Linux x86_64", 120), _CHROME.format("X11; Linux x86_64", 119),
    _FIREFOX.format(_WIN, 121, 121), _FIREFOX.format("X11; Linux x86_64", 121, 121),
    _SAFARI.format(_MAC),
    _CHROME.format(_WIN, 120) + " Edg/120.0.0.0",
]


def is_rate_limit(error: Exception) -> bool:
    return any(marker in str(error).lower() for marker in RATE_LIMIT_MARKERS)


def classify(error: Exception) -> str:
    text = str(error).lower()
    if is_rate_limit(error):
        return "rate_limit"
    if any(word in text for word in ("empty", "no data", "none")):
        return "no_data"
    if any(word in text for word in ("401", "403", "unauthorized", "forbidden")):
        return "auth_error"
    if any(word in text for word in ("connection", "timeout", "network")):
        return "network"
    return "unknown"


class Trends:
    def __init__(self, wait_seconds: int):
        self.wait_seconds = wait_seconds
        self._last_call = None
        self._open()

    def _open(self):
        # Los headers se ponen después: dentro de requests_args, pytrends-modern 0.2 pierde
        # la cookie inicial. Sin reintentos internos: los únicos son los de esta clase.
        self._client = TrendReq(hl="en-US", tz=360, timeout=(10, 25), retries=0, backoff_factor=0,
                                rotate_user_agent=False, requests_args={})
        self._client.headers.update({
            "User-Agent": random.choice(USER_AGENTS), "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip, deflate, br", "DNT": "1",
            "Connection": "keep-alive", "Upgrade-Insecure-Requests": "1"})

    def _wait(self):
        """Espera entre consultas, con ±5% de margen."""
        if self._last_call is not None:
            pending = self.wait_seconds - (time.monotonic() - self._last_call)
            if pending > 0:
                time.sleep(max(0, pending + random.uniform(-0.05, 0.05) * self.wait_seconds))
        self._last_call = time.monotonic()

    def _select(self, term: str, country: str, timeframe: str):
        self._client.build_payload(kw_list=[term], timeframe=timeframe,
                                   geo="" if country == "WW" else country)

    def related(self, term: str, country: str, timeframe: str) -> list:
        """[(tipo, título, valor, enlace)]. Lanza la excepción si no se pudo consultar."""
        for attempt in range(1, ATTEMPTS + 1):
            self._wait()
            try:
                self._select(term, country, timeframe)
                break
            except Exception:
                if attempt == ATTEMPTS:
                    raise
                time.sleep(PAYLOAD_RETRY_SECONDS)
        try:
            found = self._client.related_queries()
        except Exception as error:
            if not is_rate_limit(error):
                raise
            time.sleep(min(60 + random.randint(20, 60), MAX_BACKOFF_SECONDS))
            self._open()
            self._select(term, country, timeframe)
            found = self._client.related_queries()

        rows = []
        for kind in ("top", "rising"):
            table = ((found or {}).get(term) or {}).get(kind)
            if table is None or table.empty:
                continue
            for _, row in table.iterrows():
                title = str(row.get("query", ""))
                rows.append((f"queries_{kind}", title, str(row.get("value", "")),
                             f"https://trends.google.com/trends/explore?q={quote_plus(title)}"
                             f"&geo={country}&date={quote_plus(timeframe)}"))
        return rows


def headlines(country: str) -> list:
    """Titulares de "Trending Now" (feed RSS oficial). No existe para todo el mundo (WW)."""
    if country == "WW":
        return []
    for attempt in (1, 2):
        try:
            reply = requests.get(RSS_URL, params={"geo": country}, timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (compatible; trends-monitor)"})
            reply.raise_for_status()
            titles = [(item.findtext("title") or "").strip() for item in ET.fromstring(reply.text).iter("item")]
            return [title for title in titles if title]
        except (requests.RequestException, ET.ParseError):
            if attempt == 1:
                time.sleep(5)
    return []
