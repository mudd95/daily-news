import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup
import urllib3

# SSL 경고 메시지 숨김
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# 한국 시간(KST) 기준 날짜
KST = timezone(timedelta(hours=9))
now = datetime.now(KST)
date_str_space = f"{now.month}월 {now.day}일"
date_str_tight = f"{now.month}월{now.day}일"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

MIN_COUNT = 3
MAX_COUNT = 4
HISTORY_FILE = "history.json"


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return set(data.get("urls", []))
        except Exception:
            return set()
    return set()


def save_history(urls_set):
    urls_list = list(urls_set)[-500:]
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump({"urls": urls_list}, f, ensure_ascii=False, indent=2)


def normalize_url(base_url, href):
    if not href:
        return ""
    href = href.strip()
    if href.startswith("http"):
        return href
    if href.startswith("//"):
        return "https:" + href
    base = "/".join(base_url.split("/")[:3])
    return base + (href if href.startswith("/") else "/" + href)


def clean_title(text):
    return re.sub(r"\s+", " ", text).strip()


def fetch_safety_news(history_urls):
    sites = [
        ("안전신문", "https://www.safetynews.co.kr/news/articleList.html?view_type=sm", "h4.titles a, div.list-titles a"),
        ("안전저널", "https://www.anjunj.com/news/articleList.html?view_type=sm", "h4.titles a, div.list-titles a"),
        ("한국건설안전뉴스", "http://www.allcsn.co.kr/main/index.html", "a[href*='news/view.html']"),
        ("세이프티퍼스트뉴스", "https://www.safety1stnews.com/news/articleList.html?view_type=sm", "h4.titles a, div.list-titles a"),
    ]

    results = []
    seen_titles = set()

    # 1차: 매체당 1개씩 골고루
    for name, url, selector in sites:
        if len(results) >= MAX_COUNT:
            break
        try:
            res = requests.get(url, headers=HEADERS, timeout=12)
            res.encoding = res.apparent_encoding or "utf-8"
            soup = BeautifulSoup(res.text, "html.parser")
            candidates = soup.select(selector)

            for a in candidates:
                title = clean_title(a.get_text())
                link = normalize_url(url, a.get("href"))
                if len(title) < 12 or not link:
                    continue
                if "articleView" not in link and "view.html" not in link:
                    continue
                if link in history_urls or title in seen_titles:
                    continue
                seen_titles.add(title)
                results.append({"source": name, "title": title, "url": link})
                break
        except Exception as e:
            print(f"[{name}] 수집 실패: {e}")

    # 2차: 최소 3개 미만이면 미공유 기사 추가 보충
    if len(results) < MIN_COUNT:
        for name, url, selector in sites:
            if len(results) >= MIN_COUNT:
                break
            try:
                res = requests.get(url, headers=HEADERS, timeout=12)
                res.encoding = res.apparent_encoding or "utf-8"
                soup = BeautifulSoup(res.text, "html.parser")
                for a in soup.select(selector):
                    if len(results) >= MIN_COUNT:
                        break
                    title = clean_title(a.get_text())
                    link = normalize_url(url, a.get("href"))
                    if len(title) < 12 or not link:
                        continue
                    if "articleView" not in link and "view.html" not in link:
                        continue
                    if link in history_urls or title in seen_titles:
                        continue
                    seen_titles.add(title)
                    results.append({"source": name, "title": title, "url": link})
            except Exception:
                pass

    return results[:MAX_COUNT]


def fetch_econ_news(history_urls):
    include_keywords = [
        "국제", "미국", "美", "중국", "中", "유럽", "글로벌", "관세", "반도체", "규제", "CES", "연준", "금리", "환율",
        "나스닥", "코스피", "코스닥", "주식", "증시", "S&P", "다우", "상장", "실적", "삼성전자", "하이닉스", "엔비디아",
        "부동산", "아파트", "분양", "주택", "전세", "매매", "재건축", "재개발", "청약", "집값", "GTX", "LH",
        "방산", "무기", "수출", "한화", "LIG", "KAI", "현대로템", "미사일", "전투기", "함정", "국방", "경제", "시장", "투자"
    ]
    exclude_keywords = [
        "대통령", "국회", "민주당", "국민의힘", "탄핵", "선거", "의원", "여당", "야당", "특검", "공수처", "국무총리", "정쟁"
    ]

    primary = []
    fallback = []
    seen = set()

    # 1순위: finnews.kro.kr 시도
    try:
        res = requests.get("https://finnews.kro.kr/", headers=HEADERS, timeout=12, verify=False)
        res.encoding = res.apparent_encoding or "utf-8"
        soup = BeautifulSoup(res.text, "html.parser")
        for a in soup.select("a"):
            title = clean_title(a.get_text())
            link = normalize_url("https://finnews.kro.kr/", a.get("href"))
            if len(title) < 12 or not link.startswith("http"):
                continue
            if link in history_urls or title in seen:
                continue
            if any(ex in title for ex in exclude_keywords):
                continue
            seen.add(title)
            item = {"source": "finnews", "title": title, "url": link}
            if any(k in title for k in include_keywords):
                primary.append(item)
            else:
                fallback.append(item)
    except Exception as e:
        print(f"[finnews] 수집 실패: {e}")

    # 2순위: finnews 결과가 부족할 경우 한국경제/매일경제 RSS 피드에서 보충
    if len(primary) + len(fallback) < MIN_COUNT:
        rss_feeds = [
            ("한국경제 경제", "https://www.hankyung.com/feed/economy"),
            ("한국경제 부동산", "https://www.hankyung.com/feed/realestate"),
            ("매일경제 경제", "https://www.mk.co.kr/rss/30100041/"),
            ("매일경제 부동산", "https://www.mk.co.kr/rss/50300009/"),
        ]
        for source_name, rss_url in rss_feeds:
            try:
                res = requests.get(rss_url, headers=HEADERS, timeout=12)
                root = ET.fromstring(res.content)
                for elem in root.findall(".//item"):
                    title = clean_title(elem.findtext("title") or "")
                    link = (elem.findtext("link") or "").strip()
                    if len(title) < 10 or not link.startswith("http"):
                        continue
                    if link in history_urls or title in seen:
                        continue
                    if any(ex in title for ex in exclude_keywords):
                        continue
                    seen.add(title)
                    item = {"source": source_name, "title": title, "url": link}
                    if any(k in title for k in include_keywords):
                        primary.append(item)
                    else:
                        fallback.append(item)
            except Exception as e:
                print(f"[{source_name}] RSS 수집 실패: {e}")

    selected = primary[:MAX_COUNT]
    if len(selected) < MIN_COUNT:
        for item in fallback:
            if len(selected) >= MIN_COUNT:
                break
            selected.append(item)

    return selected[:MAX_COUNT]


def build_text(safety, econ):
    lines = [f"🔒 {date_str_space} 안전 관련 주요 뉴스", ""]
    for item in safety:
        lines.append(f"✅{item['title']}")
        lines.append(f"{item['url']}")
        lines.append("")

    lines.append(f"💰 {date_str_tight} 경제 및 부동산, 시사 관련 주요 뉴스")
    lines.append("")
    for item in econ:
        lines.append(f"✅{item['title']}")
        lines.append(f"{item['url']}")
        lines.append("")

    return "\n".join(lines).strip()


def main():
    history_urls = load_history()

    safety = fetch_safety_news(history_urls)
    econ = fetch_econ_news(history_urls)

    for item in safety + econ:
        history_urls.add(item["url"])
    save_history(history_urls)

    formatted_text = build_text(safety, econ)
    payload = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M KST"),
        "date_label": date_str_space,
        "safety": safety,
        "econ": econ,
        "formatted_text": formatted_text,
    }

    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    print(f"안전 {len(safety)}건 / 경제 {len(econ)}건 업데이트 완료:\n")
    print(formatted_text)


if __name__ == "__main__":
    main()
