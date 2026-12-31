import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

JST = timezone(timedelta(hours=9))
DAYS_LIMIT = 4
EVENT_DAYS_AHEAD = 4  # 当日を含めて4日後まで（計5日分）

EXCLUDED_DOMAINS = (
    "city.uwajima.ehime.jp",
    "uwajima-city.jp",
)

EXCLUDED_KEYWORDS = (
    "市役所",
    "定例記者会見",
    "職員採用",
    "入札公告",
    "参加者募集",
)

NEWS_QUERIES = [
    ("報道", "宇和島 ニュース when:4d"),
    ("報道", "宇和島 事件 事故 裁判 when:4d"),
    ("産業", "宇和島 水産業 漁協 企業 when:4d"),
    ("交通", "宇和島 JR四国 予土線 通行止め when:4d"),
    # Instagram専用
    ("Instagram", "宇和島 (Instagram OR インスタ OR リール) when:4d"),
    ("Instagram", "site:instagram.com 宇和島 when:4d"),
    # その他SNS・地域発信
    ("SNS・話題", "(site:threads.com OR site:threads.net) 宇和島 when:4d"),
    ("SNS・話題", "宇和島 (Facebook OR X OR Twitter OR 話題) when:4d"),
    ("SNS・話題", "(site:note.com OR site:ameblo.jp OR site:youtube.com) 宇和島 when:4d"),
]

EVENT_SOURCES = [
    ("宇和島市公式カレンダー", "https://www.city.uwajima.ehime.jp/calendar/"),
    ("宇和島市公式イベント一覧", "https://www.city.uwajima.ehime.jp/soshiki/list7-1.html"),
    ("宇和島商工会議所", "https://www.uwajima-cci.or.jp/"),
    ("宇和島NPOセンター", "https://uwajima-npo-center.jp/"),
    ("HubPLACE(市民活動)", "https://hubplace.jp/"),
]

HIGH_IMPACT_WORDS = (
    "事故", "事件", "逮捕", "火災", "地震", "津波", "警報", "避難",
    "運休", "通行止め", "倒産", "閉鎖", "撤退", "補助", "判決", "感染",
)


def parse_pub_date(pub_date_str: str) -> datetime | None:
    if not pub_date_str:
        return None
    try:
        dt = parsedate_to_datetime(pub_date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def fetch_url(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; UwajimaDigestBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        return res.read()


def fetch_rss(query: str) -> list[dict]:
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}&hl=ja&gl=JP&ceid=JP:ja"
    xml_data = fetch_url(url)

    root = ET.fromstring(xml_data)
    items = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else ""
        source_url = (source_el.attrib.get("url") or "").strip() if source_el is not None else ""
        items.append(
            {
                "title": title,
                "link": link,
                "pub_date": pub_date,
                "source": source_name or "Web",
                "source_url": source_url,
            }
        )
    return items


def is_excluded(item: dict) -> bool:
    check_text = f"{item['title']} {item['link']} {item['source_url']}".lower()
    if any(domain in check_text for domain in EXCLUDED_DOMAINS):
        return True
    if any(kw in item["title"] for kw in EXCLUDED_KEYWORDS):
        return True
    return False


def calc_score(item: dict, category: str, pub_dt: datetime, now: datetime) -> int:
    score = 50
    age_days = max(0.0, (now - pub_dt).total_seconds() / 86400)
    score += int(max(0, (DAYS_LIMIT - age_days) / DAYS_LIMIT * 20))

    if category in ("交通", "報道"):
        score += 15
    elif category in ("SNS・話題", "Instagram"):
        score += 10
    if any(w in item["title"] for w in HIGH_IMPACT_WORDS):
        score += 25
    if re.search(r"(愛媛新聞|NHK|朝日|読売|毎日|日経|テレビ愛媛|南海放送|あいテレビ)", item["source"]):
        score += 15
    return score


def extract_events_from_text(text: str, target_dates: dict[str, dict], source_name: str, source_url: str, seen: set) -> None:
    """テキスト中から対象日（M月D日 / M/D）を含む行を抽出して日別に振り分ける"""
    clean = re.sub(r"<[^>]+>", "\n", text)
    clean = re.sub(r"&nbsp;", " ", clean)
    lines = [re.sub(r"\s+", " ", line).strip() for line in clean.splitlines()]

    for line in lines:
        if len(line) < 6 or len(line) > 140:
            continue
        for date_key, info in target_dates.items():
            m, d = info["month"], info["day"]
            pattern = rf"(?<!\d)(?:0?{m}\s*月\s*0?{d}\s*日|0?{m}/0?{d})(?!\d)"
            if re.search(pattern, line):
                norm = re.sub(r"\s+", "", line)
                dedup_key = f"{date_key}:{norm}"
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                info["events"].append(
                    {
                        "title": line,
                        "url": source_url,
                        "source": source_name,
                    }
                )


def collect_events(today_jst: datetime) -> list[dict]:
    weekdays = ["月", "火", "水", "木", "金", "土", "日"]
    target_dates: dict[str, dict] = {}
    for offset in range(EVENT_DAYS_AHEAD + 1):
        dt = today_jst + timedelta(days=offset)
        key = dt.strftime("%Y-%m-%d")
        target_dates[key] = {
            "date": key,
            "label": f"{dt.month}月{dt.day}日({weekdays[dt.weekday()]})" + ("・今日" if offset == 0 else ""),
            "month": dt.month,
            "day": dt.day,
            "events": [],
        }

    seen = set()

    # 1. 市役所・商工会議所・NPO・市民活動サイト
    for src_name, src_url in EVENT_SOURCES:
        try:
            html = fetch_url(src_url).decode("utf-8", errors="ignore")
            extract_events_from_text(html, target_dates, src_name, src_url, seen)
        except Exception as exc:
            print(f"[WARN] event source failed ({src_url}): {exc}")

    # 2. ニュースRSSからもイベント言及を補完（市役所ドメイン除外なし）
    event_queries = [
        "宇和島 イベント 開催",
        "宇和島 まつり OR 展示 OR 体験",
        "宇和島 (商工会議所 OR NPO OR 市民活動) (イベント OR セミナー OR 講座 OR 開催)",
    ]
    for q in event_queries:
        try:
            rows = fetch_rss(q)
            for row in rows:
                extract_events_from_text(row["title"], target_dates, row["source"], row["link"], seen)
        except Exception as exc:
            print(f"[WARN] event rss failed ({q}): {exc}")

    result = []
    for key in sorted(target_dates.keys()):
        info = target_dates[key]
        result.append(
            {
                "date": info["date"],
                "label": info["label"],
                "events": info["events"][:8],
            }
        )
    return result


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    now_jst = now_utc.astimezone(JST)
    cutoff = now_utc - timedelta(days=DAYS_LIMIT)

    seen_titles = set()
    news_items = []
    insta_items = []
    sns_items = []

    for category, query in NEWS_QUERIES:
        try:
            rows = fetch_rss(query)
        except Exception as exc:
            print(f"[WARN] query failed ({query}): {exc}")
            continue

        for row in rows:
            if is_excluded(row):
                continue

            pub_dt = parse_pub_date(row["pub_date"])
            if pub_dt is None or pub_dt < cutoff:
                continue

            norm_title = re.sub(r"\s+", "", row["title"]).lower()
            if not norm_title or norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)

            entry = {
                "title": row["title"],
                "url": row["link"],
                "source": row["source"],
                "category": category,
                "pub_date": pub_dt.isoformat(),
                "score": calc_score(row, category, pub_dt, now_utc),
            }
            if category == "Instagram":
                insta_items.append(entry)
            elif category == "SNS・話題":
                sns_items.append(entry)
            else:
                news_items.append(entry)

    news_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)
    insta_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)
    sns_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)

    selected_insta = insta_items[:4]
    selected_sns = sns_items[:4]
    selected_news = news_items[: (20 - len(selected_insta) - len(selected_sns))]
    top_20 = selected_news + selected_insta + selected_sns
    top_20.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)

    events_by_day = collect_events(now_jst)

    payload = {
        "updated_at": now_utc.isoformat(),
        "range_days": DAYS_LIMIT,
        "count": len(top_20),
        "items": top_20,
        "events_by_day": events_by_day,
    }

    os.makedirs("docs", exist_ok=True)
    with open("docs/feed.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(
        f"Saved {len(top_20)} items "
        f"(news={len(selected_news)}, insta={len(selected_insta)}, sns={len(selected_sns)}) "
        f"and {len(events_by_day)} event days to docs/feed.json"
    )


if __name__ == "__main__":
    main()
