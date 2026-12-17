import re
import requests

from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from datetime import datetime
from zoneinfo import ZoneInfo

BASE_URL = (
    "https://www.city.numazu.shizuoka.jp/"
    "kurashi/sumai/gomi/dashikata/"
)

INDEX_URL = BASE_URL + "2021keikakuhyo.htm"

HOST = "www.city.numazu.shizuoka.jp"


def official_url(url):
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == HOST
    )


def get_soup(url):
    if not official_url(url):
        raise ValueError("公式サイト以外のURL")

    r = requests.get(url, timeout=30)
    r.raise_for_status()

    if not official_url(r.url):
        raise ValueError("公式サイト以外への転送")

    r.encoding = r.apparent_encoding

    return BeautifulSoup(r.text, "html.parser")


def current_fiscal_year():
    now = datetime.now(ZoneInfo("Asia/Tokyo"))
    return now.year if now.month >= 4 else now.year - 1


def discover_years():
    soup = get_soup(INDEX_URL)
    years = {}

    for a in soup.find_all("a", href=True):
        url = urljoin(INDEX_URL, a["href"])
        text = a.get_text(" ", strip=True)

        if not official_url(url):
            continue

        match = re.fullmatch(
            r"(\d{4})keikakuhyo\.htm",
            urlparse(url).path.rsplit("/", 1)[-1]
        )

        if match and "年度" in text:
            year = int(match.group(1))
            years[year] = url

    if not years:
        raise ValueError("年度別ページが見つかりません")

    return dict(sorted(years.items()))


def discover_pdf(year_url):
    soup = get_soup(year_url)
    matches = set()

    for row in soup.find_all("tr"):
        for a in row.find_all("a", href=True):
            url = urljoin(year_url, a["href"])

            if not official_url(url):
                continue

            if not urlparse(url).path.lower().endswith(".pdf"):
                continue

            row_text = row.get_text(" ", strip=True)
            link_text = a.get_text(" ", strip=True)

            district = row_text.replace(
                link_text, "", 1
            ).strip()

            if district == "志下":
                matches.add(url)

    if len(matches) != 1:
        raise ValueError(
            f"志下のPDFを特定できません: {matches}"
        )

    return matches.pop()


def discover_sources():
    years = discover_years()
    current = current_fiscal_year()

    if current not in years:
        raise ValueError("現年度の計画表が見つかりません")

    sources = {}

    for year in (current, current + 1):
        if year in years:
            sources[year] = discover_pdf(years[year])

    return sources


if __name__ == "__main__":
    print("現在の年度:", current_fiscal_year())

    print("\n公開されている年度:")
    for year, url in discover_years().items():
        print(year, url)

    print("\n取得対象PDF:")
    for year, url in discover_sources().items():
        print(year, url)

    print("\n自動検出成功")
