import json
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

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

QUERIES = [
    ("報道", "宇和島 ニュース"),
    ("報道", "宇和島 事件 事故 裁判"),
    ("産業", "宇和島 水産業 漁協 企業"),
    ("交通", "宇和島 JR四国 予土線 通行止め"),
    ("SNS・話題", "宇和島 site:x.com OR site:twitter.com OR 宇和島 話題"),
]

HIGH_IMPACT_WORDS = (
    "事故", "事件", "逮捕", "火災", "地震", "津波", "警報", "避難",
    "運休", "通行止め", "倒産", "閉鎖", "撤退", "補助", "判決", "感染",
)


def fetch_rss(query: str) -> list[dict]:
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}&hl=ja&gl=JP&ceid=JP:ja"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; UwajimaDigestBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=20) as res:
        xml_data = res.read()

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


def calc_score(item: dict, category: str) -> int:
    score = 50
    if category in ("交通", "報道"):
        score += 15
    elif category == "SNS・話題":
        score += 10
    if any(w in item["title"] for w in HIGH_IMPACT_WORDS):
        score += 25
    if re.search(r"(愛媛新聞|NHK|朝日|読売|毎日|日経|テレビ愛媛|南海放送|あいテレビ)", item["source"]):
        score += 15
    return score


def main() -> None:
    seen_titles = set()
    candidates = []

    for category, query in QUERIES:
        try:
            rows = fetch_rss(query)
        except Exception as exc:
            print(f"[WARN] query failed ({query}): {exc}")
            continue

        for row in rows:
            if is_excluded(row):
                continue
            norm_title = re.sub(r"\s+", "", row["title"]).lower()
            if not norm_title or norm_title in seen_titles:
                continue
            seen_titles.add(norm_title)
            candidates.append(
                {
                    "title": row["title"],
                    "url": row["link"],
                    "source": row["source"],
                    "category": category,
                    "pub_date": row["pub_date"],
                    "score": calc_score(row, category),
                }
            )

    candidates.sort(key=lambda x: x["score"], reverse=True)
    top_20 = candidates[:20]

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(top_20),
        "items": top_20,
    }

    os.makedirs("docs", exist_ok=True)
    with open("docs/feed.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"Saved {len(top_20)} items to docs/feed.json")


if __name__ == "__main__":
    main()
