#!/usr/bin/env python3
"""Generate news.json for blog 实时热点新闻看板. Run by GitHub Actions every 30 min.
Sources: Google News zh, Hacker News, Polymarket, Google Trends,
Chinese hot lists via newsnow public API (third-party, links domain-checked).
English titles machine-translated to zh-CN via gtx endpoint.
Personal learning project, as-is, no maintenance commitment.
"""
import json, os, time, urllib.request, urllib.error
from datetime import datetime, timezone
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"}
def http_get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def _is_mostly_cjk(text):
    cjk = sum(1 for c in text if "一" <= c <= "鿿")
    return cjk >= max(2, len(text) // 4)


def translate_zh(text):
    """Return (zh_title, translated_ok). Cache in sqlite; fail -> original."""
    if not text or _is_mostly_cjk(text):
        return text, False
    import urllib.parse
    url = ("https://clients5.google.com/translate_a/t"
           "?client=dict-chrome-ex&sl=auto&tl=zh-CN&q="
           + urllib.parse.quote(text))
    zh = ""
    for attempt in range(2):
        try:
            _, body = http_get(url, timeout=12)
            parsed = json.loads(body)
            while isinstance(parsed, list) and parsed:
                parsed = parsed[0]
            zh = parsed.strip() if isinstance(parsed, str) else ""
            if zh:
                break
        except Exception as e:
            print("translate fail:", repr(e)[:120])
            zh = ""
        time.sleep(1.5 * (attempt + 1))
    if not zh:
        return text, False
    return zh, True


def _translate_items(items):
    """Translate title_orig -> title in place, parallel."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [it for it in items if it.get("title_orig")]
    if not todo:
        return items
    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(lambda it: translate_zh(it["title_orig"]), todo))
    for it, (zh, ok) in zip(todo, results):
        it["title"] = zh
        it["translated"] = ok
    return items


def _parse_rss(body, source_name, limit=20):
    """Generic RSS 2.0 parse (Google News / Google Trends)."""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    root = ET.fromstring(body)
    out = []
    for item in root.iter("item"):
        def txt(tag):
            for el in item:
                if el.tag.rsplit("}", 1)[-1] == tag:
                    return (el.text or "").strip()
            return ""
        title, link = txt("title"), txt("link")
        if not title or not link:
            continue
        when = ""
        if txt("pubDate"):
            try:
                when = parsedate_to_datetime(txt("pubDate")).astimezone(
                    timezone.utc).isoformat()
            except Exception:
                when = ""
        src = txt("source") or source_name
        traffic = txt("approx_traffic")
        out.append({"title": title, "title_orig": title, "url": link,
                    "source": src, "time": when,
                    "metric_label": "搜索量" if traffic else "",
                    "metric_value": traffic, "translated": False})
        if len(out) >= limit:
            break
    return out


def _fetch_gnews(topic=None):
    base = "https://news.google.com/rss"
    if topic:
        base += f"/headlines/section/topic/{topic}"
    url = base + "?hl=zh-CN&gl=CN&ceid=CN:zh-Hans"
    try:
        _, body = http_get(url, timeout=15)
    except Exception:
        time.sleep(3)  # Google News 429s on parallel hits; retry once
        _, body = http_get(url, timeout=15)
    return _parse_rss(body, "Google News", 20)


def _fetch_hn(week=False):
    if week:
        import urllib.parse
        since = int(time.time()) - 7 * 86400
        url = ("https://hn.algolia.com/api/v1/search?tags=story"
               "&numericFilters=" + urllib.parse.quote(
                   f"created_at_i>{since},points>50")
               + "&hitsPerPage=50")
    else:
        url = ("https://hn.algolia.com/api/v1/search?tags=front_page"
               "&hitsPerPage=30")
    _, body = http_get(url, timeout=15)
    hits = json.loads(body).get("hits", [])
    hits.sort(key=lambda h: h.get("points") or 0, reverse=True)
    out = []
    for h in hits[:15]:
        title = h.get("title") or ""
        if not title:
            continue
        out.append({
            "title": title, "title_orig": title,
            "url": h.get("url") or
                   f"https://news.ycombinator.com/item?id={h.get('objectID')}",
            "source": "Hacker News",
            "time": h.get("created_at") or "",
            "metric_label": "分数", "metric_value": h.get("points") or 0,
            "comments": h.get("num_comments") or 0, "translated": False})
    return _translate_items(out)


def _fetch_polymarket():
    url = ("https://gamma-api.polymarket.com/markets?closed=false"
           "&order=volume24hr&ascending=false&limit=10")
    _, body = http_get(url, timeout=15)
    out = []
    for m in json.loads(body):
        title = m.get("question") or ""
        if not title:
            continue
        prices = m.get("outcomePrices") or ""
        try:
            yes = float(json.loads(prices)[0]) if isinstance(prices, str) \
                else float(prices[0])
            metric = f"Yes {yes * 100:.0f}%"
        except Exception:
            metric = ""
        out.append({
            "title": title, "title_orig": title,
            "url": f"https://polymarket.com/event/{m.get('slug', '')}",
            "source": "Polymarket", "time": m.get("endDate") or "",
            "metric_label": "24h成交量",
            "metric_value": round(float(m.get("volume24hr") or 0)),
            "odds": metric, "translated": False})
    return _translate_items(out)


def _fetch_trends(geo):
    _, body = http_get(f"https://trends.google.com/trending/rss?geo={geo}",
                       timeout=15)
    items = _parse_rss(body, f"Google Trends {geo}", 10)
    for it in items:
        it["source"] = f"Google Trends {geo}"
    return _translate_items(items)


NEWSNOW_SOURCES = [
    ("baidu", "百度热搜", "baidu.com"),
    ("weibo", "微博热搜", "weibo.com"),
    ("zhihu", "知乎热榜", "zhihu.com"),
    ("cls-hot", "财联社热门", "cls.cn"),
    ("toutiao", "今日头条", "toutiao.com"),
]


def _fetch_newsnow(sid, name, domain):
    """Chinese hot list via newsnow public API. Drop items whose link
    is not https on the platform's own domain (anti-hijack check)."""
    from urllib.parse import urlparse
    _, body = http_get(f"https://newsnow.busiyi.world/api/s?id={sid}",
                       timeout=15)
    out = []
    for it in (json.loads(body).get("items") or [])[:15]:
        title = (it.get("title") or "").strip()
        url = it.get("url") or it.get("mobileUrl") or ""
        host = urlparse(url).hostname or ""
        if not title or not url.startswith("https://"):
            continue
        if host != domain and not host.endswith("." + domain):
            continue
        extra = it.get("extra") or {}
        out.append({"title": title, "title_orig": title, "url": url,
                    "source": name, "time": "",
                    "metric_label": "热度" if extra.get("info") else "",
                    "metric_value": extra.get("info") or "",
                    "translated": False})
    return out


def _news_board_fetch():
    """Fetch all sources in parallel; one failure doesn't sink the rest."""
    from concurrent.futures import ThreadPoolExecutor
    jobs = {
        "gnews_top": lambda: _fetch_gnews(),
        "gnews_tech": lambda: _fetch_gnews("TECHNOLOGY"),
        "hn_now": lambda: _fetch_hn(False),
        "hn_week": lambda: _fetch_hn(True),
        "polymarket": _fetch_polymarket,
        "trends_us": lambda: _fetch_trends("US"),
        "trends_tw": lambda: _fetch_trends("TW"),
    }
    for sid, name, domain in NEWSNOW_SOURCES:
        jobs[f"zh_{sid}"] = (lambda sid=sid, name=name, domain=domain:
                              _fetch_newsnow(sid, name, domain))
    data, status = {}, {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {k: ex.submit(fn) for k, fn in jobs.items()}
        for k, fut in futs.items():
            try:
                data[k] = fut.result(timeout=60)
                status[k] = f"ok {len(data[k])}"
            except Exception as e:
                data[k] = []
                status[k] = f"error: {repr(e)[:100]}"
    # merge news: dedupe by title, count feed overlap for ferment ranking
    seen, news = {}, []
    for feed in ("gnews_top", "gnews_tech"):
        for it in data[feed]:
            key = it["title"][:60]
            if key in seen:
                seen[key]["sources_count"] += 1
                continue
            it = dict(it, category="头条" if feed == "gnews_top" else "科技",
                      sources_count=1)
            seen[key] = it
            news.append(it)
    ferment = sorted(news, key=lambda it: -it["sources_count"])[:5]
    return {"fetched_at": datetime.now(timezone.utc).isoformat(),
            "ferment": ferment, "news": news[:30],
            "hn_now": data["hn_now"], "hn_week": data["hn_week"],
            "polymarket": data["polymarket"],
            "trends_us": data["trends_us"], "trends_tw": data["trends_tw"],
            "zh_hot": {sid: data[f"zh_{sid}"]
                       for sid, _, _ in NEWSNOW_SOURCES},
            "sources_status": status}


if __name__ == "__main__":
    data = _news_board_fetch()
    with open("news.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    print(data["sources_status"])
