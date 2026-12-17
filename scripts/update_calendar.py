import json
import re
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from collections import Counter

import requests
import pymupdf
from discover_calendar import discover_sources, official_url
from datetime import datetime
from zoneinfo import ZoneInfo

BASE_URL = (
    "https://www.city.numazu.shizuoka.jp/"
    "kurashi/sumai/gomi/dashikata/"
)

AREA = "志下(山側中通り)"
WEEKDAYS = "月火水木金土日"


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data" / "calendar.json"


def normalize(text):
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", "", text)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def get_spans(page):
    spans = []

    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                x, y, _, _ = span["bbox"]
                text = normalize(span["text"])

                if text:
                    spans.append((x, y, text))

    return list(set(spans))


def parse_pdf(content, year, source_url):
    with pymupdf.open(
        stream=content, filetype="pdf"
    ) as doc:
        spans = get_spans(doc[0])

    require(
        any(
            f"令和{year - 2018}年度ごみの年間収集計画表"
            in text
            for _, _, text in spans
        ),
        "年度の確認に失敗"
    )

    areas = [
        (x, y, text)
        for x, y, text in spans
        if text == AREA
    ]

    require(len(areas) == 1, "対象地区の確認に失敗")

    area_y = areas[0][1]

    def row_text(left, right):
        parts = sorted(
            (x, text)
            for x, y, text in spans
            if left <= x < right
            and abs(y - area_y) < 4
        )
        return "".join(text for _, text in parts)

    burnable = row_text(200, 330)
    plastic = row_text(330, 480)

    require(
        re.fullmatch(r"[月火水木金土](・[月火水木金土])?", burnable),
        "燃やすごみの曜日解析に失敗"
    )

    require(
        re.fullmatch(r"[月火水木金土]", plastic),
        "プラごみの曜日解析に失敗"
    )

    # 年始の休止ルールがPDFに存在するか確認
    for left, right in [(200, 330), (330, 480)]:
        notice = "".join(
            text for x, y, text in sorted(
                spans, key=lambda s: (s[1], s[0])
            )
            if left <= x < right and 125 <= y < 175
        )

        require(
            "祝日も収集します" in notice
            and "1月1日から3日まで収集はありません" in notice,
            "収集休止ルールの確認に失敗"
        )

    events = []

    def add_event(day, kind):
        events.append({
            "date": day.isoformat(),
            "type": kind
        })

    # 毎週の収集日
    start = date(year, 4, 1)
    end = date(year + 1, 3, 31)
    day = start

    while day <= end:
        weekday = WEEKDAYS[day.weekday()]

        if not (day.month == 1 and day.day <= 3):
            if weekday in burnable:
                add_event(day, "burnable")

            if weekday in plastic:
                add_event(day, "plastic")

        day += timedelta(days=1)

    # 月1回の指定収集日
    def parse_monthly(left, right, kind):
        parts = sorted(
            (y, x, text)
            for x, y, text in spans
            if left <= x < right and 220 <= y <= 575
        )

        rows = []

        for y, x, text in parts:
            if not rows or abs(y - rows[-1][0]) > 4:
                rows.append((y, []))

            rows[-1][1].append((x, text))

        found = []

        for _, row in rows:
            text = "".join(
                t for _, t in sorted(row)
            )

            match = re.fullmatch(
                r"(?:(\d+)年)?(\d{1,2})月(\d{1,2})日\(([月火水木金土日])\)",
                text
            )

            require(match is not None,
                    f"日付解析失敗: {kind}: {text}")

            era, month, day_num, weekday = match.groups()

            month = int(month)
            day_num = int(day_num)

            actual_year = year if month >= 4 else year + 1

            if era:
                require(
                    int(era) + 2018 == actual_year,
                    "和暦の不一致"
                )

            day = date(actual_year, month, day_num)

            require(
                WEEKDAYS[day.weekday()] == weekday,
                f"曜日不一致: {day}"
            )

            require(start <= day <= end, "年度範囲外")

            found.append(day)

        require(
            [d.month for d in found]
            == list(range(4, 13)) + [1, 2, 3],
            f"{kind}: 12か月分の日程確認に失敗"
        )

        for day in found:
            add_event(day, kind)

    parse_monthly(490, 655, "resource")
    parse_monthly(655, 830, "landfill")

    events.sort(key=lambda e: (e["date"], e["type"]))

    counts = Counter(e["type"] for e in events)

    require(100 <= counts["burnable"] <= 106,
            "燃やすごみの件数異常")
    require(49 <= counts["plastic"] <= 53,
            "プラごみの件数異常")
    require(counts["resource"] == 12,
            "資源回収の件数異常")
    require(counts["landfill"] == 12,
            "埋め立てごみの件数異常")

    require(
        len(events) == len({
            (e["date"], e["type"]) for e in events
        }),
        "重複した収集日"
    )

    print("対象地区:", AREA)
    print("燃やすごみ:", burnable)
    print("プラごみ:", plastic)
    print("収集件数:", dict(counts))

    return {
        "schema_version": 1,
        "area": "沼津市 志下・山側中通り",
        "fiscal_year": year,
        "source": source_url,
        "valid_from": start.isoformat(),
        "valid_until": end.isoformat(),
        "collections": events
    }


def main():
    sources = discover_sources()
    calendars = []

    for year, url in sorted(sources.items()):
        print("PDF取得:", year, url)

        response = requests.get(url, timeout=30)
        response.raise_for_status()

        require(
            official_url(response.url),
            "公式サイト以外への転送"
        )

        data = parse_pdf(response.content, year, url)
        calendars.append(data)

    require(bool(calendars), "収集日程なし")

    events = [
        event
        for calendar in calendars
        for event in calendar["collections"]
    ]

    events.sort(key=lambda e: (e["date"], e["type"]))

    require(
        len(events) == len({
            (e["date"], e["type"]) for e in events
        }),
        "収集日程の重複"
    )

    data = {
        "schema_version": 1,
        "area": "沼津市 志下・山側中通り",
        "fiscal_year": calendars[0]["fiscal_year"],
        "fiscal_years": [
            c["fiscal_year"] for c in calendars
        ],
        "source": calendars[0]["source"],
        "sources": [
            c["source"] for c in calendars
        ],
        "valid_from": calendars[0]["valid_from"],
        "valid_until": calendars[-1]["valid_until"],
        "last_checked": datetime.now(
            ZoneInfo("Asia/Tokyo")
        ).date().isoformat(),
        "collections": events
    }

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)

    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8"
    )
    temp.replace(OUTPUT)

    print("JSON生成成功:", OUTPUT)
    print("対象年度:", data["fiscal_years"])
    print("有効期限:", data["valid_until"])
    print("合計:", len(events), "件")


if __name__ == "__main__":
    main()
