import html
import json
import os
import re
import socket
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

socket.setdefaulttimeout(12)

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

AREA_FACILITY_WORDS = (
    "宇和島",
    "津島",
    "三間",
    "吉田",
    "南楽園",
    "道の駅",
    "闘牛",
    "和霊",
    "宇和島城",
    "鬼北",
    "松野",
    "南予",
)

LOCAL_RELEVANCE_WORDS = (
    "宇和島", "南予", "愛媛", "四国", "松山", "今治", "西予", "鬼北", "松野",
    "地震", "津波", "警報", "避難", "停電", "断水", "通行止め", "運休",
)

# イベント欄に入りやすい無関係ノイズ（コーヒーマルシェ等は落とさず特集・連載系を除外）
EVENT_NOISE_KEYWORDS = (
    "今日の入荷",
    "年末年始休業",
    "営業終了",
    "自己紹介",
    "福袋予約",
    "王位",
    "棋戦",
    "棋譜",
    "コーヒーで旅する",
    "特集",
    "連載",
    "インタビュー",
    "ルポ",
    "まとめ",
    "ランキング",
)

# 個人ブログ・SNSのノイズ除外ワード
SNS_NOISE_WORDS = (
    "福袋", "自己紹介",
    "宇城", "熊本", "松山市", "今治市",
    "王位", "棋戦", "棋譜",
)

EVENT_POSITIVE_KEYWORDS = (
    "イベント", "まつり", "祭", "フェス", "マルシェ", "展示", "展",
    "体験", "講座", "セミナー", "説明会", "大会", "コンサート", "ライブ",
    "花火", "イルミネーション", "ライトアップ", "初詣", "闘牛", "市場",
    "開催", "催し", "つどい", "見学会", "ウォーク", "教室",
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
    ("SNS・話題", "(site:note.com OR site:ameblo.jp OR site:youtube.com) 宇和島 -王位 -棋戦 when:4d"),
]

# 個人ブログ・SNS向けの追加検索クエリ（GoogleニュースRSS経由・町名＆除外語で誤爆を抑制）
SNS_EXTRA_QUERIES = [
    ("SNS・話題", "宇和島 ブログ 個人 when:4d"),
    ("SNS・話題", "site:note.com (宇和島 OR 宇和島市 OR 吉田町 OR 三間町 OR 津島町) when:4d"),
    ("SNS・話題", "site:ameblo.jp (宇和島 OR 南予) when:4d"),
    ("Instagram", "(宇和島 OR 宇和島城 OR 南楽園) site:instagram.com when:4d"),
    ("SNS・話題", "(site:threads.com OR site:threads.net) 宇和島 when:4d"),
    ("SNS・話題", "site:youtube.com (宇和島市 OR 宇和島城 OR 闘牛場 OR 三間町) -王位 -棋戦 when:4d"),
]

# 一般RSS（Yahoo!ニュース1本）
SIMPLE_RSS_FEEDS = [
    ("報道", "Yahoo!ニュース", "https://news.yahoo.co.jp/rss/topics/top-picks.xml"),
]

# 市内エリア・主要施設も含めて広くイベントを拾う
BASE_EVENT_QUERIES = [
    f"宇和島 イベント when:{EVENT_DAYS_AHEAD + 10}d",
    f"宇和島 まつり OR 祭 OR フェス when:{EVENT_DAYS_AHEAD + 14}d",
    f"宇和島 展示 OR 体験 OR 講座 OR 大会 when:{EVENT_DAYS_AHEAD + 14}d",
    f"宇和島 イルミネーション OR ライトアップ OR 初詣 when:{EVENT_DAYS_AHEAD + 14}d",
    f"(津島 OR 三間 OR 吉田 OR 南楽園 OR 道の駅) イベント OR 開催 when:{EVENT_DAYS_AHEAD + 14}d",
    f"(闘牛 OR 和霊 OR 宇和島城) イベント OR 開催 OR 参拝 when:{EVENT_DAYS_AHEAD + 14}d",
    f"宇和島 商工会議所 OR NPO OR 公民館 開催 when:{EVENT_DAYS_AHEAD + 14}d",
]

# 開催期間・開催日が判明しているイベント（実際の開催日に合わせて更新）
SEASONAL_EVENTS = [
    {
        "title": "三間イルミネーション",
        "query": "三間 イルミネーション 宇和島",
        "start": "2026-12-01",
        "end": "2027-01-05",
        "url": "https://www.uwajima.org/event/",
        "source": "うわじま観光ガイド",
    },
    {
        "title": "宇和島市 二十歳のつどい",
        "query": "宇和島 二十歳のつどい",
        "start": "2027-01-02",
        "end": "2027-01-02",
        "url": "https://www.city.uwajima.ehime.jp/calendar/",
        "source": "宇和島市役所",
    },
]

# 公式ページの個別取得対象（南予文化会館・南楽園URLは除外し、市役所カレンダー側で判定）
EVENT_SOURCES = [
    ("宇和島市役所", "https://www.city.uwajima.ehime.jp/calendar/"),
    ("うわじま観光ガイド", "https://www.uwajima.org/event/"),
    ("うわじま観光ガイド", "https://www.uwajima.org/news/topics/"),
    ("宇和島商工会議所", "https://www.uwajima-cci.or.jp/eventinfo/"),
]

HIGH_IMPACT_WORDS = (
    "事故", "事件", "逮捕", "火災", "地震", "津波", "警報", "避難",
    "運休", "通行止め", "倒産", "閉鎖", "撤退", "補助", "判決", "感染",
)

SNS_VIRAL_PATTERNS = (
    r"\d+\s*万\s*(?:回|再生|ビュー|いいね|リポスト|シェア)",
    r"\d+(?:\.\d+)?\s*[kKmM]\s*(?:views|likes|reposts)",
    r"(?:バズ|トレンド|拡散|急上昇|万バズ|話題沸騰)",
)

ZEN_TO_HAN = str.maketrans({
    "０": "0", "１": "1", "２": "2", "３": "3", "４": "4",
    "５": "5", "６": "6", "７": "7", "８": "8", "９": "9",
    "／": "/",
    "－": "-",
    "～": "~",
    "〜": "~",
})


def normalize_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.translate(ZEN_TO_HAN)
    return re.sub(r"\s+", " ", text).strip()


def is_notice_only(text: str) -> bool:
    """開館時間・休館日・会期案内などのノイズを除外する"""
    compact = re.sub(r"\s+", "", text)
    notice_words = (
        "会期",
        "休館日",
        "年末年始休館",
        "開館時間",
        "受付は",
        "時~",
        "時〜",
        "令和",
        "やむを得ない事情",
    )
    if any(w in compact for w in notice_words) and not any(
        k in compact for k in ("二十歳のつどい", "闘牛", "イルミネーション", "まつり", "祭")
    ):
        return True
    return False


def clean_event_title(title: str, source_name: str = "") -> str:
    """日付接頭辞や定型文言を取り除き、イベント名として整形する"""
    t = normalize_text(title)
    t = re.sub(
        r"令和\d+年\d{1,2}月\d{1,2}日(?:\s*[（(][^）)]+[）)])?"
        r"(?:\s*[~〜-]\s*令和\d+年\d{1,2}月\d{1,2}日(?:\s*[（(][^）)]+[）)])?)?",
        " ",
        t,
    )
    t = re.sub(
        r"(?:20\d{2}[/-])?\d{1,2}[/-]\d{1,2}(?:\s*[~〜-]\s*(?:\d{1,2}[/-])?\d{1,2})?",
        " ",
        t,
    )
    t = re.sub(
        r"(?:20\d{2}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日"
        r"(?:\s*[~〜-]\s*(?:\d{1,2}\s*月\s*)?\d{1,2}\s*日?)?",
        " ",
        t,
    )
    t = re.sub(r"\d{1,2}時(?:\d{1,2}分)?\s*[~〜-]\s*\d{1,2}時(?:\d{1,2}分)?", " ", t)
    t = re.sub(r"(?:休館日|年末年始休館|受付は[^）)]*)[：:：]?\s*[^。]*", " ", t)
    t = re.sub(r"[（(][月火水木金土日祝][）)]", " ", t)
    t = re.sub(
        r"(?:宇和島市(?:役所)?|イベントカレンダー|カレンダー|詳細を見る|詳しくはこちら|一覧|PDF)",
        " ",
        t,
    )
    if source_name == "宇和島市役所":
        t = re.sub(r"^(?:宇和島市(?:役所)?\s*(?:イベントカレンダー|カレンダー)?\s*[:：・｜|／-]?\s*)", "", t)
    t = re.sub(r"\s+", " ", t).strip(" ・｜|／-:")
    return t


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


def fetch_rss(query: str) -> list[dict]:
    encoded = urllib.parse.quote(query)
    url = f"https://news.google.com/rss/search?q={encoded}&hl=ja&gl=JP&ceid=JP:ja"
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; UwajimaDigestBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=10) as res:
        xml_data = res.read()

    root = ET.fromstring(xml_data)
    items = []
    for item in root.findall("./channel/item"):
        title = normalize_text(item.findtext("title") or "")
        desc = normalize_text(item.findtext("description") or "")
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        source_el = item.find("source")
        source_name = (source_el.text or "").strip() if source_el is not None else ""
        source_url = (source_el.attrib.get("url") or "").strip() if source_el is not None else ""
        items.append(
            {
                "title": title,
                "description": desc,
                "link": link,
                "pub_date": pub_date,
                "source": source_name or "Web",
                "source_url": source_url,
            }
        )
    return items


def fetch_simple_rss(url: str, default_source: str) -> list[dict]:
    """一般的な RSS 2.0 フィードを取得する"""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; UwajimaDigestBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=10) as res:
        root = ET.fromstring(res.read())

    items = []
    for item in root.findall("./channel/item"):
        title = normalize_text(item.findtext("title") or "")
        if not title:
            continue
        items.append(
            {
                "title": title,
                "description": normalize_text(item.findtext("description") or ""),
                "link": (item.findtext("link") or "").strip(),
                "pub_date": (item.findtext("pubDate") or "").strip(),
                "source": default_source,
                "source_url": url,
            }
        )
    return items


def _detect_heading_month(html_text: str) -> int | None:
    """ページ内の月見出し（例: 2027年1月 / 1月カレンダー）から基準月を推定"""
    m = re.search(
        r"(?:20\d{2}\s*年\s*)?(\d{1,2})\s*月(?:\s*カレンダー|\s*予定|\s*イベント)?",
        normalize_text(html_text[:4000]),
    )
    if not m:
        return None
    month = int(m.group(1))
    return month if 1 <= month <= 12 else None


def _extract_data_date_text(tag_attrs: str, default_month: int | None) -> str:
    """data-* 属性から日付表記を組み立てる"""
    m_ymd = re.search(
        r'data-(?:date|ymd|day-date)=["\']?(20\d{2})[-/]?(\d{2})[-/]?(\d{2})["\']?',
        tag_attrs,
        re.I,
    )
    if m_ymd:
        return f"{int(m_ymd.group(2))}月{int(m_ymd.group(3))}日 "

    m_m = re.search(r'data-month=["\']?(\d{1,2})["\']?', tag_attrs, re.I)
    m_d = re.search(r'data-day=["\']?(\d{1,2})["\']?', tag_attrs, re.I)
    if m_d:
        month = int(m_m.group(1)) if m_m else default_month
        if month:
            return f"{month}月{int(m_d.group(1))}日 "
    return ""


def fetch_html_events(source_name: str, page_url: str) -> list[dict]:
    """公式HTMLのリンク・表・td・見出し＋直後テキスト・data-*からイベント候補を抽出する"""
    req = urllib.request.Request(
        page_url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; UwajimaDigestBot/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=10) as res:
        raw = res.read()

    content_type = res.headers.get("Content-Type", "")
    charset_match = re.search(r"charset=([^\s;]+)", content_type, re.IGNORECASE)
    encoding = charset_match.group(1) if charset_match else "utf-8"
    try:
        html_text = raw.decode(encoding, errors="replace")
    except LookupError:
        html_text = raw.decode("utf-8", errors="replace")

    default_month = _detect_heading_month(html_text)
    results: list[dict] = []
    seen_local: set[str] = set()

    def add_candidate(raw_title: str, link: str, date_prefix: str = "") -> None:
        if is_notice_only(raw_title):
            return
        cleaned = clean_event_title(raw_title, source_name)
        if len(cleaned) < 2 or len(cleaned) > 120:
            return
        if is_notice_only(cleaned):
            return
        search_text = normalize_text(f"{date_prefix} {raw_title}")
        key = f"{cleaned}|{link}"
        if key in seen_local:
            return
        seen_local.add(key)
        results.append(
            {
                "title": cleaned,
                "description": search_text,
                "link": link,
                "source": source_name,
                "from_official": True,
            }
        )

    for m in re.finditer(
        r'<a\b([^>]*)href=["\']([^"\']+)["\']([^>]*)>(.*?)</a>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    ):
        attrs = f"{m.group(1)} {m.group(3)}"
        href, inner = m.group(2).strip(), m.group(4)
        title = normalize_text(inner)
        prefix = _extract_data_date_text(attrs, default_month)
        full_url = urllib.parse.urljoin(page_url, href)
        has_date = bool(re.search(r"(?:\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}/\d{1,2})", prefix + title))
        is_official_event = source_name == "宇和島市役所" and any(
            k in (prefix + title) for k in EVENT_POSITIVE_KEYWORDS + AREA_FACILITY_WORDS
        )
        if has_date or is_official_event:
            add_candidate(title, full_url, prefix)

    for m in re.finditer(
        r"<(tr|td|li|dt|dd|article)\b([^>]*)>(.*?)</\1>",
        html_text,
        re.DOTALL | re.IGNORECASE,
    ):
        tag_name, attrs, inner = m.group(1).lower(), m.group(2), m.group(3)
        text = normalize_text(inner)
        prefix = _extract_data_date_text(attrs, default_month)

        if tag_name == "td" and default_month and not prefix:
            day_m = re.match(r"^(\d{1,2})\s*日?\s+(.+)$", text)
            if day_m:
                day_num = int(day_m.group(1))
                if 1 <= day_num <= 31:
                    prefix = f"{default_month}月{day_num}日"
                    text = day_m.group(2)

        merged = normalize_text(f"{prefix} {text}")
        if len(merged) < 4 or len(merged) > 260:
            continue
        if not re.search(r"(?:\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}/\d{1,2})", merged):
            continue

        link_m = re.search(r'href=["\']([^"\']+)["\']', inner, re.IGNORECASE)
        full_url = urllib.parse.urljoin(page_url, link_m.group(1).strip()) if link_m else page_url
        if link_m:
            anchor_m = re.search(r"<a\b[^>]*>(.*?)</a>", inner, re.DOTALL | re.IGNORECASE)
            anchor_txt = normalize_text(anchor_m.group(1)) if anchor_m else ""
            cand_title = anchor_txt if len(clean_event_title(anchor_txt, source_name)) >= 2 else text
        else:
            cand_title = text
        add_candidate(cand_title, full_url, prefix)

    for m in re.finditer(
        r"<h[2-4]\b([^>]*)>(.*?)</h[2-4]>\s*(?:<(?:p|div|ul|ol|dl|table)\b[^>]*>(.*?)</(?:p|div|ul|ol|dl|table)>)?",
        html_text,
        re.DOTALL | re.IGNORECASE,
    ):
        attrs = m.group(1)
        heading_txt = normalize_text(m.group(2))
        after_txt = normalize_text(m.group(3) or "")
        prefix = _extract_data_date_text(attrs, default_month)
        combined_h = normalize_text(f"{prefix} {heading_txt} {after_txt[:140]}")
        if len(combined_h) < 4:
            continue
        if re.search(r"(?:\d{1,2}\s*月\s*\d{1,2}\s*日|\d{1,2}/\d{1,2})", combined_h) or (
            source_name == "宇和島市役所" and any(w in combined_h for w in AREA_FACILITY_WORDS + EVENT_POSITIVE_KEYWORDS)
        ):
            link_m = re.search(r'href=["\']([^"\']+)["\']', m.group(0), re.IGNORECASE)
            full_url = urllib.parse.urljoin(page_url, link_m.group(1).strip()) if link_m else page_url
            cand_title = (
                heading_txt
                if len(clean_event_title(heading_txt, source_name)) >= 2
                else f"{heading_txt} {after_txt[:60]}"
            )
            add_candidate(cand_title, full_url, prefix)

    for m in re.finditer(
        r"<([a-z0-9]+)\b([^>]*\bdata-(?:date|ymd|day|day-date)=[^>]*)>(.*?)</\1>",
        html_text,
        re.DOTALL | re.IGNORECASE,
    ):
        attrs, inner = m.group(2), m.group(3)
        prefix = _extract_data_date_text(attrs, default_month)
        body = normalize_text(inner)
        if prefix and body:
            link_m = re.search(r'href=["\']([^"\']+)["\']', inner, re.IGNORECASE)
            full_url = urllib.parse.urljoin(page_url, link_m.group(1).strip()) if link_m else page_url
            add_candidate(body[:120], full_url, prefix)

    return results[:160]


def is_excluded(item: dict) -> bool:
    check_text = f"{item['title']} {item['link']} {item['source_url']}".lower()
    if any(domain in check_text for domain in EXCLUDED_DOMAINS):
        return True
    if any(kw in item["title"] for kw in EXCLUDED_KEYWORDS):
        return True
    return False


def is_misdated_hatachi(title: str, date_key: str) -> bool:
    """二十歳のつどいは2027-01-02のみ許可し、1月3日など別日への誤登録を防ぐ"""
    if "二十歳のつどい" in title or "はたちのつどい" in title or "成人式" in title:
        return date_key != "2027-01-02"
    return False


def is_event_noise(row: dict) -> bool:
    """イベント欄向けのノイズ判定（公式ソース・シーズンイベントは原則除外しない）"""
    if row.get("from_official"):
        return False
    title = row.get("title", "")
    if any(w in title for w in EVENT_NOISE_KEYWORDS):
        return True
    has_area = any(w in title for w in AREA_FACILITY_WORDS)
    has_event_word = any(w in title for w in EVENT_POSITIVE_KEYWORDS)
    if "ウォーカープラス" in row.get("source", "") and not has_event_word:
        return True
    return not (has_area or has_event_word)


def calc_sns_popularity_bonus(item: dict, category: str) -> int:
    """SNS枠向けの拡散・閲覧数推定ボーナス（note等の過大評価を抑制）"""
    if category not in ("Instagram", "SNS・話題"):
        return 0
    text = f"{item.get('title', '')} {item.get('description', '')}"
    source = item.get("source", "")
    bonus = 0
    if any(re.search(pat, text, re.IGNORECASE) for pat in SNS_VIRAL_PATTERNS):
        bonus += 12
    elif any(w in text for w in ("話題", "人気", "注目", "ランキング")):
        bonus += 3
    if re.search(r"(愛媛新聞|NHK|朝日|読売|毎日|J-CAST|ねとらぼ|オリコン)", source):
        bonus += 10
    if "note" in source.lower():
        bonus -= 5
    return max(-10, min(bonus, 25))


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
    score += calc_sns_popularity_bonus(item, category)
    return score


def cap_per_source(items: list[dict], limit: int = 20, per_source_max: int = 3) -> list[dict]:
    """同一ソースの連投を抑えて上位枠を分散させる"""
    picked: list[dict] = []
    counts: dict[str, int] = {}
    for it in items:
        src = it.get("source", "Web")
        if counts.get(src, 0) >= per_source_max:
            continue
        counts[src] = counts.get(src, 0) + 1
        picked.append(it)
        if len(picked) >= limit:
            break
    return picked


def resolve_year(month: int, base_dt: datetime) -> int:
    """年末年始またぎを考慮して対象年を推定"""
    year = base_dt.year
    if base_dt.month == 12 and month == 1:
        year += 1
    elif base_dt.month == 1 and month == 12:
        year -= 1
    return year


def extract_date_spans(text: str, base_dt: datetime) -> list[tuple[datetime, datetime]]:
    """M月D日〜M月D日 / M月D日〜D日 の期間を抽出"""
    spans: list[tuple[datetime, datetime]] = []

    for m in re.finditer(
        r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*[~〜-]\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日(?!\d)",
        text,
    ):
        m1, d1, m2, d2 = map(int, m.groups())
        try:
            start = datetime(resolve_year(m1, base_dt), m1, d1, tzinfo=JST)
            end = datetime(resolve_year(m2, base_dt), m2, d2, tzinfo=JST)
            if end < start:
                end = end.replace(year=end.year + 1)
            spans.append((start, end))
        except ValueError:
            continue

    for m in re.finditer(
        r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*[~〜-]\s*(\d{1,2})\s*日(?!\d)",
        text,
    ):
        m1, d1, d2 = map(int, m.groups())
        try:
            start = datetime(resolve_year(m1, base_dt), m1, d1, tzinfo=JST)
            end = datetime(start.year, m1, d2, tzinfo=JST)
            if end < start:
                end = end.replace(month=end.month + 1)
            spans.append((start, end))
        except ValueError:
            continue

    return spans


def extract_events_from_entry(
    row: dict,
    target_dates: dict[str, dict],
    base_dt: datetime,
    seen: set,
) -> bool:
    """検索期間（target_dates）に一致する日付があるイベントのみ格納する"""
    combined_raw = f"{row['title']} {row.get('description', '')}".strip()
    if is_notice_only(combined_raw):
        return False
    if is_event_noise(row):
        return False

    title = clean_event_title(row["title"], row.get("source", "")) or row["title"]
    if is_notice_only(title):
        return False

    matched_keys: set[str] = set()

    for start, end in extract_date_spans(combined_raw, base_dt):
        cur = start
        while cur <= end:
            key = cur.strftime("%Y-%m-%d")
            if key in target_dates:
                matched_keys.add(key)
            cur += timedelta(days=1)

    for date_key, info in target_dates.items():
        y = int(date_key[:4])
        m, d = info["month"], info["day"]

        explicit_year_pattern = rf"(20\d{{2}})\s*年\s*0?{m}\s*月\s*0?{d}\s*日"
        year_matches = re.findall(explicit_year_pattern, combined_raw)
        if year_matches and all(int(ym) != y for ym in year_matches):
            continue

        pattern = rf"(?<!\d)(?:0?{m}\s*月\s*0?{d}\s*日|0?{m}/0?{d})(?!\d)"
        if re.search(pattern, combined_raw):
            matched_keys.add(date_key)

    added = False
    for date_key in sorted(matched_keys):
        if is_misdated_hatachi(title, date_key):
            continue

        norm = re.sub(r"\s+", "", title)
        dedup_key = f"{date_key}:{norm}"
        if dedup_key in seen:
            continue
        seen.add(dedup_key)
        target_dates[date_key]["events"].append(
            {
                "title": title,
                "url": row["link"],
                "source": row["source"],
            }
        )
        added = True

    return added


def get_active_seasonal_events(target_dates: dict[str, dict]) -> list[dict]:
    """開催期間が検索対象期間（当日〜4日後）に1日でも重なるイベントを返す"""
    active: list[dict] = []
    target_keys = set(target_dates.keys())

    for ev in SEASONAL_EVENTS:
        try:
            start_dt = datetime.strptime(ev["start"], "%Y-%m-%d").replace(tzinfo=JST)
            end_dt = datetime.strptime(ev["end"], "%Y-%m-%d").replace(tzinfo=JST)
        except Exception as exc:
            print(f"[WARN] invalid seasonal event date ({ev.get('title')}): {exc}")
            continue

        if end_dt < start_dt:
            continue

        overlapping_keys: list[str] = []
        cur = start_dt
        while cur <= end_dt:
            key = cur.strftime("%Y-%m-%d")
            if key in target_keys:
                overlapping_keys.append(key)
            cur += timedelta(days=1)

        if overlapping_keys:
            active.append({**ev, "overlapping_keys": overlapping_keys})

    return active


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
    active_seasonal = get_active_seasonal_events(target_dates)

    event_queries = list(BASE_EVENT_QUERIES)
    for ev in active_seasonal:
        q = ev.get("query") or ev["title"]
        event_queries.append(f"{q} when:{EVENT_DAYS_AHEAD + 14}d")

    for q in event_queries:
        try:
            rows = fetch_rss(q)
            print(f"[INFO] event rss ({q}): {len(rows)} rows")
        except Exception as exc:
            print(f"[WARN] event rss failed ({q}): {exc}")
            continue

        for row in rows:
            if not row["title"]:
                continue
            extract_events_from_entry(row, target_dates, today_jst, seen)

    for source_name, page_url in EVENT_SOURCES:
        try:
            rows = fetch_html_events(source_name, page_url)
            print(f"[INFO] event html ({source_name} - {page_url}): {len(rows)} rows")
        except Exception as exc:
            print(f"[WARN] event html failed ({page_url}): {exc}")
            continue

        for row in rows:
            extract_events_from_entry(row, target_dates, today_jst, seen)

    for ev in active_seasonal:
        norm = re.sub(r"\s+", "", ev["title"])
        for key in ev["overlapping_keys"]:
            dedup_key = f"{key}:{norm}"
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            target_dates[key]["events"].append(
                {
                    "title": ev["title"],
                    "url": ev["url"],
                    "source": ev["source"],
                }
            )

    return [
        {
            "date": target_dates[key]["date"],
            "label": target_dates[key]["label"],
            "events": target_dates[key]["events"][:20],
        }
        for key in sorted(target_dates.keys())
    ]


def ingest_rss_rows(
    rows: list[dict],
    category: str,
    cutoff: datetime,
    now_utc: datetime,
    seen_titles: set,
    news_items: list,
    insta_items: list,
    sns_items: list,
    require_local_relevance: bool = False,
    filter_sns_noise: bool = False,
) -> None:
    for row in rows:
        if is_excluded(row):
            continue

        title = row.get("title", "")
        desc = row.get("description", "")
        check_text = f"{title} {desc}"

        if require_local_relevance and not any(w in check_text for w in LOCAL_RELEVANCE_WORDS):
            continue

        if filter_sns_noise:
            if any(w in check_text for w in SNS_NOISE_WORDS):
                continue
            if re.search(r"\b19\d{2}年", check_text):
                continue
            if category in ("Instagram", "SNS・話題") and not any(
                w in check_text for w in AREA_FACILITY_WORDS + ("愛媛", "南予")
            ):
                continue

        pub_dt = parse_pub_date(row.get("pub_date", ""))
        if pub_dt is None or pub_dt < cutoff:
            continue

        norm_title = re.sub(r"\s+", "", title).lower()
        if not norm_title or norm_title in seen_titles:
            continue
        seen_titles.add(norm_title)

        entry = {
            "title": title,
            "url": row.get("link", ""),
            "source": row.get("source", "Web"),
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


def main() -> None:
    now_utc = datetime.now(timezone.utc)
    now_jst = now_utc.astimezone(JST)
    cutoff = now_utc - timedelta(days=DAYS_LIMIT)

    seen_titles = set()
    news_items = []
    insta_items = []
    sns_items = []

    for category, query in NEWS_QUERIES + SNS_EXTRA_QUERIES:
        try:
            rows = fetch_rss(query)
        except Exception as exc:
            print(f"[WARN] query failed ({query}): {exc}")
            continue

        ingest_rss_rows(
            rows=rows,
            category=category,
            cutoff=cutoff,
            now_utc=now_utc,
            seen_titles=seen_titles,
            news_items=news_items,
            insta_items=insta_items,
            sns_items=sns_items,
            require_local_relevance=False,
            filter_sns_noise=(category in ("Instagram", "SNS・話題")),
        )

    for category, source_name, feed_url in SIMPLE_RSS_FEEDS:
        try:
            rows = fetch_simple_rss(feed_url, source_name)
        except Exception as exc:
            print(f"[WARN] simple rss failed ({feed_url}): {exc}")
            continue

        ingest_rss_rows(
            rows=rows,
            category=category,
            cutoff=cutoff,
            now_utc=now_utc,
            seen_titles=seen_titles,
            news_items=news_items,
            insta_items=insta_items,
            sns_items=sns_items,
            require_local_relevance=True,
            filter_sns_noise=(category in ("Instagram", "SNS・話題")),
        )

    news_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)
    insta_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)
    sns_items.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)

    selected_insta = insta_items[:4]
    selected_sns = sns_items[:4]
    selected_news = news_items[: (20 - len(selected_insta) - len(selected_sns))]
    top_20 = selected_news + selected_insta + selected_sns
    top_20.sort(key=lambda x: (x["score"], x["pub_date"]), reverse=True)
    top_20 = cap_per_source(top_20, limit=20, per_source_max=3)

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

    total_events = sum(len(d["events"]) for d in events_by_day)
    print(
        f"Saved {len(top_20)} items "
        f"(news={len(selected_news)}, insta={len(selected_insta)}, sns={len(selected_sns)}) "
        f"and {len(events_by_day)} event days ({total_events} events) to docs/feed.json"
    )


if __name__ == "__main__":
    main()
