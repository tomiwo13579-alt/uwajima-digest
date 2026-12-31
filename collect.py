def extract_date_spans(text: str, base_dt: datetime) -> list[tuple[datetime, datetime]]:
    """M月D日〜M月D日 / M月D日〜D日 / M/D-M/D の期間を抽出"""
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
