#!/usr/bin/env python3
"""每日日本五大滑雪場雪況擷取腳本（純 Python 標準函式庫，免安裝第三方套件）。

優先抓取 5 座滑雪場官網並交叉比對 SURF&SNOW，輸出結構化 JSON 至 data/snow_report.json。
"""

from __future__ import annotations

import datetime
import html
import json
import os
import re
import ssl
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

TZ_TAIPEI = datetime.timezone(datetime.timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

RESORTS: list[dict[str, Any]] = [
    {
        "id": "kamui",
        "name": "神居滑雪場",
        "jpName": "カムイスキーリンクス",
        "enName": "Kamui Ski Links",
        "region": "北海道・旭川",
        "totalCourses": 26,
        "officialUrls": [
            "https://www.kamui-skilinks.com/today/",
            "https://www.kamui-skilinks.com/",
        ],
        "surfSnowUrl": "https://surfsnow.jp/guide/htm/r0604s.htm",
    },
    {
        "id": "furano",
        "name": "富良野滑雪場",
        "jpName": "富良野スキー場",
        "enName": "Furano Ski Resort",
        "region": "北海道・富良野",
        "totalCourses": 28,
        "officialUrls": [
            "https://www.princehotels.co.jp/ski/furano/winter/",
            "https://furapuri.com/ski/",
        ],
        "surfSnowUrl": "https://surfsnow.jp/guide/htm/r0118s.htm",
    },
    {
        "id": "kokusai",
        "name": "札幌國際滑雪場",
        "jpName": "札幌国際スキー場",
        "enName": "Sapporo Kokusai Ski Resort",
        "region": "北海道・札幌",
        "totalCourses": 7,
        "officialUrls": [
            "https://www.sapporo-kokusai.jp/",
            "https://www.sapporo-kokusai.jp/slopes/",
        ],
        "surfSnowUrl": "https://surfsnow.jp/guide/htm/r0602we.htm",
    },
    {
        "id": "madarao",
        "name": "斑尾高原滑雪場",
        "jpName": "斑尾高原スキー場",
        "enName": "Madarao Kogen Ski Resort",
        "region": "長野縣・飯山",
        "totalCourses": 32,
        "officialUrls": [
            "https://www.madarao.jp/ski/conditions",
            "https://www.madarao.jp/ski",
        ],
        "surfSnowUrl": "https://surfsnow.jp/guide/htm/r0202s.htm",
    },
    {
        "id": "nozawa",
        "name": "野澤溫泉滑雪場",
        "jpName": "野沢温泉スキー場",
        "enName": "Nozawa Onsen Snow Resort",
        "region": "長野縣・野澤溫泉",
        "totalCourses": 44,
        "officialUrls": [
            "https://nozawaski.com/",
            "https://nozawaski.com/winter/course/",
            "https://nozawaski.com/winter/lift_price/lift_time/",
        ],
        "surfSnowUrl": "https://surfsnow.jp/guide/htm/r0028s.htm",
    },
]

SNOW_QUALITY_MAP: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"極上パウダースノー|極上パウダー", re.I), "極致粉雪"),
    (re.compile(r"パウダースノー|パウダー|Powder", re.I), "粉雪"),
    (re.compile(r"新雪", re.I), "新雪"),
    (re.compile(r"非圧雪", re.I), "非壓雪"),
    (re.compile(r"圧雪", re.I), "壓雪"),
    (re.compile(r"締まった雪|締雪", re.I), "紮實雪"),
    (re.compile(r"湿雪|湿り雪|重い雪", re.I), "濕雪"),
    (re.compile(r"ザラメ|シャバ雪|春雪", re.I), "粗粒雪／春雪"),
    (re.compile(r"アイスバーン|硬雪|ガリガリ", re.I), "硬雪・結冰"),
    (re.compile(r"人工雪", re.I), "人工雪"),
]


def fetch_html(url: str) -> tuple[bool, str]:
    """讀取網頁並自動偵測 UTF-8 / CP932(Shift_JIS) / EUC-JP 編碼。"""
    ctx = ssl.create_default_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "ja,zh-TW;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            raw = resp.read()
            ct = (resp.headers.get("Content-Type") or "").lower()
            encoding = "utf-8"
            if "shift_jis" in ct or "sjis" in ct or "cp932" in ct:
                encoding = "cp932"
            elif "euc-jp" in ct:
                encoding = "euc-jp"
            else:
                head = raw[:2500].decode("ascii", errors="ignore").lower()
                if "shift_jis" in head or "x-sjis" in head:
                    encoding = "cp932"
                elif "euc-jp" in head:
                    encoding = "euc-jp"
            return True, raw.decode(encoding, errors="replace")
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        print(f"[WARN] Fetch failed for {url}: {exc}")
        return False, ""


def html_to_text(raw_html: str) -> str:
    """移除腳本與樣式並轉換為保留結構換行的純文字。"""
    if not raw_html:
        return ""
    s = re.sub(r"<!--[\s\S]*?-->", " ", raw_html)
    s = re.sub(r"<(script|style|noscript)[\s\S]*?</\1>", " ", s, flags=re.I)
    s = re.sub(r"<(br|/(?:p|div|tr|li|dd|dt|h[1-6]))[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<(td|th)[^>]*>", " | ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def normalize_minus(val: str) -> str:
    return val.replace("−", "-").replace("ー", "-").replace("－", "-").strip()


def format_snow_quality(raw: str) -> str:
    cleaned = re.sub(r"[\s\|]+", " ", raw).strip()
    if not cleaned or re.fullmatch(r"[-―ー\s]+", cleaned):
        return ""
    # 避免誤把氣溫或純數字當成雪質
    if re.search(r"[°℃]|^-?\d+(\.\d+)?$", cleaned):
        return ""
    for pattern, zh in SNOW_QUALITY_MAP:
        if pattern.search(cleaned):
            if zh in cleaned:
                return cleaned
            return f"{cleaned}（{zh}）"
    return cleaned


def parse_surfsnow(text: str, resort: dict[str, Any]) -> dict[str, Any]:
    """解析 SURF&SNOW 頁面欄位。"""
    data: dict[str, Any] = {
        "isPaused": bool(re.search(r"営業休止|一時休止|クローズ中", text)),
        "isPreSeason": bool(re.search(r"オープン前|営業期間外|今季営業終了", text)),
        "statusText": "",
        "snowDepthCm": None,
        "snowDiffCm": None,
        "snowQuality": "",
        "temperature": "",
        "openCourses": None,
        "totalCourses": resort["totalCourses"],
        "updatedAt": "",
    }

    st_m = re.search(r"(全面滑走可|一部滑走可|一部滑走不可|オープン前|滑走不可|準備中)", text)
    if st_m:
        data["statusText"] = st_m.group(1)
        if st_m.group(1) in ("オープン前", "準備中"):
            data["isPreSeason"] = True

    depth_m = re.search(r"積雪(?:深|量)?[\s\|：:]*([0-9]{1,3})\s*cm", text, re.I)
    if depth_m:
        data["snowDepthCm"] = int(depth_m.group(1))

    diff_m = re.search(
        r"(?:前日の積雪差|前日比|24時間降雪|新雪)[\s\|：:]*([+\-＋－]?\d{1,3})\s*cm",
        text,
        re.I,
    )
    if diff_m:
        data["snowDiffCm"] = int(normalize_minus(diff_m.group(1)).replace("+", ""))

    q_m = re.search(r"雪質[\s\|：:]*([^\n\|]{1,20})", text)
    if q_m:
        data["snowQuality"] = format_snow_quality(q_m.group(1))

    hi_lo_m = re.search(
        r"最高[\s：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?[\s\/｜|]*最低[\s：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?",
        text,
        re.I,
    )
    if hi_lo_m:
        hi = normalize_minus(hi_lo_m.group(1))
        lo = normalize_minus(hi_lo_m.group(2))
        data["temperature"] = f"最高 {hi}°C / 最低 {lo}°C（SURF&SNOW）"
    else:
        t_m = re.search(r"気温[\s\|：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?", text, re.I)
        if t_m:
            data["temperature"] = f"{normalize_minus(t_m.group(1))}°C（SURF&SNOW 未分區）"

    ratio_m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*(?:コース|本)", text)
    if ratio_m:
        data["openCourses"] = int(ratio_m.group(1))
        data["totalCourses"] = int(ratio_m.group(2))

    upd_m = re.search(r"(20\d{2}[\/年.-]\d{1,2}[\/月.-]\d{1,2}日?(?:\s*\d{1,2}:\d{2})?)", text)
    if upd_m:
        data["updatedAt"] = upd_m.group(1).strip()

    return data


def parse_official(text: str, resort: dict[str, Any]) -> dict[str, Any]:
    """解析滑雪場官方網站雪況欄位。"""
    data: dict[str, Any] = {
        "isPaused": bool(re.search(r"営業(?:を)?(?:一時)?休止|臨時休業", text)),
        "isPreSeason": bool(re.search(r"オープン前|営業開始前|COMING SOON|準備中", text, re.I)),
        "summitSnowCm": None,
        "baseSnowCm": None,
        "singleSnowCm": None,
        "newSnowCm": None,
        "newSnowLabel": "",
        "snowQuality": "",
        "summitTemp": "",
        "baseTemp": "",
        "singleTemp": "",
        "openCourses": None,
        "totalCourses": resort["totalCourses"],
        "remarks": [],
        "updatedAt": "",
    }

    for pat in (
        r"(?:山頂|上部|やまびこ(?:エリア|ゲレンデ)?)[^\n]{0,25}?積雪(?:量|深)?[\s\|：:]*([0-9]{1,3})\s*cm",
        r"積雪(?:量|深)?[^\n]{0,15}?(?:山頂|上部|やまびこ)[\s\|：:]*([0-9]{1,3})\s*cm",
        r"(?:山頂積雪|TOP|SUMMIT)[\s\|：:]*([0-9]{1,3})\s*cm",
    ):
        m = re.search(pat, text, re.I)
        if m:
            data["summitSnowCm"] = int(m.group(1))
            break

    for pat in (
        r"(?:山麓|下部|ベース|長坂)[^\n]{0,25}?積雪(?:量|深)?[\s\|：:]*([0-9]{1,3})\s*cm",
        r"積雪(?:量|深)?[^\n]{0,15}?(?:山麓|下部|ベース)[\s\|：:]*([0-9]{1,3})\s*cm",
        r"(?:山麓積雪|BASE)[\s\|：:]*([0-9]{1,3})\s*cm",
    ):
        m = re.search(pat, text, re.I)
        if m:
            data["baseSnowCm"] = int(m.group(1))
            break

    if data["summitSnowCm"] is None and data["baseSnowCm"] is None:
        m = re.search(r"(?:積雪(?:量|深)?|SNOW\s*ACCUMULATION)[\s\|：:]*([0-9]{1,3})\s*cm", text, re.I)
        if m:
            data["singleSnowCm"] = int(m.group(1))

    for label, pat in (
        ("昨晩からの降雪", r"昨晩からの降雪[\s\|：:]*([0-9]{1,3})\s*cm"),
        ("24h 降雪", r"(?:24[hH時間]|降雪\s*[\(（]?24[hH][\)）]?)[\s\|：:]*([0-9]{1,3})\s*cm"),
        ("新雪／昨日降雪", r"(?:新雪(?:量)?|昨日降雪|降雪量)[\s\|：:]*([0-9]{1,3})\s*cm"),
    ):
        m = re.search(pat, text, re.I)
        if m:
            data["newSnowCm"] = int(m.group(1))
            data["newSnowLabel"] = label
            break

    q_m = re.search(r"(?:雪質|SNOW\s*CONDITIONS?)[\s\|：:]*([^\n\|]{1,22})", text, re.I)
    if q_m:
        data["snowQuality"] = format_snow_quality(q_m.group(1))
    if not data["snowQuality"] and not data["isPreSeason"] and not data["isPaused"]:
        kq_m = re.search(
            r"(極上パウダースノー|パウダースノー|パウダー|非圧雪|圧雪|湿雪|ザラメ|アイスバーン)",
            text,
        )
        if kq_m:
            data["snowQuality"] = format_snow_quality(kq_m.group(1))

    st_m = re.search(
        r"(?:山頂|上部|やまびこ)[^\n]{0,20}?(?:気温|TEMP)[\s\|：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?",
        text,
        re.I,
    )
    bt_m = re.search(
        r"(?:山麓|下部|ベース)[^\n]{0,20}?(?:気温|TEMP)[\s\|：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?",
        text,
        re.I,
    )
    if st_m:
        data["summitTemp"] = f"{normalize_minus(st_m.group(1))}°C"
    if bt_m:
        data["baseTemp"] = f"{normalize_minus(bt_m.group(1))}°C"
    if not data["summitTemp"] and not data["baseTemp"]:
        t_m = re.search(r"(?:気温|TEMPERATURE)[\s\|：:]*([+\-−ー]?\d+(?:\.\d+)?)\s*[°℃]C?", text, re.I)
        if t_m:
            data["singleTemp"] = f"{normalize_minus(t_m.group(1))}°C（官網未分區）"

    ratio_m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*(?:コース|本)", text)
    if ratio_m:
        data["openCourses"] = int(ratio_m.group(1))
        data["totalCourses"] = int(ratio_m.group(2))
    else:
        open_m = re.search(r"滑走可能コース[\s\|：:]*(\d{1,2})\s*(?:コース|本)", text)
        if open_m:
            data["openCourses"] = int(open_m.group(1))

    open_date_m = re.search(r"(12月\d{1,2}日[^。\n]{0,12}?オープン予定|12月(?:上旬|中旬|下旬)[^。\n]{0,10}?オープン予定)", text)
    if open_date_m:
        data["remarks"].append(open_date_m.group(1))
    if "一部滑走可" in text:
        data["remarks"].append("一部滑走可")
    if "全面滑走可" in text:
        data["remarks"].append("全面滑走可")
    if re.search(r"下山[^\n]{0,15}(?:ゴンドラ|ロープウェー)", text):
        data["remarks"].append("下山須搭空中纜車")

    upd_m = re.search(
        r"(20\d{2}[\/年.-]\d{1,2}[\/月.-]\d{1,2}日?(?:\s*\d{1,2}:\d{2})?|\d{1,2}月\d{1,2}日\s*\d{1,2}:\d{2})",
        text,
    )
    if upd_m:
        data["updatedAt"] = upd_m.group(1).strip()

    return data


def collect_resort(resort: dict[str, Any], prev_resort: dict[str, Any] | None) -> dict[str, Any]:
    """整合官網與 SURF&SNOW 欄位，無更新時不猜測數值。"""
    official_chunks: list[str] = []
    for url in resort["officialUrls"]:
        ok, raw_html = fetch_html(url)
        if ok:
            official_chunks.append(html_to_text(raw_html))

    ok_surf, raw_surf = fetch_html(resort["surfSnowUrl"])
    surf = parse_surfsnow(html_to_text(raw_surf), resort) if ok_surf else None
    off = parse_official("\n".join(official_chunks), resort) if official_chunks else None

    if not off and not surf:
        if prev_resort:
            kept = dict(prev_resort)
            kept["detailNotes"] = (
                f"本次連線官網與 SURF&SNOW 皆暫時失敗，保留最近一次記錄（{prev_resort.get('updatedAt', '未知')}）。"
            )
            return kept
        return {
            "id": resort["id"],
            "name": resort["name"],
            "jpName": resort["jpName"],
            "enName": resort["enName"],
            "region": resort["region"],
            "status": "unknown",
            "statusLabel": "查無資料（連線失敗）",
            "summitSnowCm": None,
            "baseSnowCm": None,
            "newSnowCm": None,
            "summitNote": "查無資料",
            "baseNote": "查無資料",
            "newSnowNote": "查無資料",
            "snowQuality": "查無資料",
            "temperature": "查無資料",
            "openCourses": None,
            "totalCourses": resort["totalCourses"],
            "courseText": f"查無資料 / {resort['totalCourses']} 條雪道",
            "detailNotes": "本次執行無法讀取官網與 SURF&SNOW 頁面。",
            "updatedAt": "未取得",
            "officialUrl": resort["officialUrls"][0],
            "officialHomeUrl": resort["officialUrls"][-1],
            "surfSnowUrl": resort["surfSnowUrl"],
        }

    is_paused = bool((off and off["isPaused"]) or (surf and surf["isPaused"]))
    is_preseason = bool(
        not is_paused
        and (
            (off and off["isPreSeason"] and (off["openCourses"] is None or off["openCourses"] == 0))
            or (surf and surf["isPreSeason"] and (not off or off["openCourses"] is None))
        )
    )

    # 1. 山頂積雪
    summit_cm = None
    summit_note = "未公開" if is_paused else "查無資料"
    if off and off["summitSnowCm"] is not None:
        summit_cm = off["summitSnowCm"]
        summit_note = "官網分區數據"
    elif off and off["singleSnowCm"] is not None:
        summit_cm = off["singleSnowCm"]
        summit_note = "官網（未分區）"
    elif surf and surf["snowDepthCm"] is not None:
        summit_cm = surf["snowDepthCm"]
        summit_note = "SURF&SNOW（未分區）"

    # 2. 山麓積雪
    base_cm = None
    base_note = "未公開" if is_paused else "未提供"
    if off and off["baseSnowCm"] is not None:
        base_cm = off["baseSnowCm"]
        base_note = "官網分區數據"
    elif off and off["singleSnowCm"] is not None:
        base_cm = off["singleSnowCm"]
        base_note = "官網（未分區）"
    elif surf and surf["snowDepthCm"] is not None and not (off and off["summitSnowCm"] is not None):
        base_cm = surf["snowDepthCm"]
        base_note = "SURF&SNOW（未分區）"

    # 3. 24 小時新雪量
    new_cm = None
    new_note = "未公開" if is_paused else "未提供"
    if off and off["newSnowCm"] is not None:
        new_cm = off["newSnowCm"]
        new_note = f"官網標示「{off['newSnowLabel']}」"
    elif surf and surf["snowDiffCm"] is not None:
        new_cm = surf["snowDiffCm"]
        new_note = "SURF&SNOW 前日積雪差"

    # 4. 雪質描述
    snow_quality = "未提供"
    if is_paused:
        snow_quality = "營業一時休止中（未公開）"
    elif is_preseason and not (off and off["snowQuality"]) and not (surf and surf["snowQuality"]):
        snow_quality = "未計測（尚未開季）"
    elif off and off["snowQuality"]:
        snow_quality = off["snowQuality"]
    elif surf and surf["snowQuality"]:
        snow_quality = f"{surf['snowQuality']}（SURF&SNOW）"

    # 5. 氣溫
    temperature = "未公開" if is_paused else "未提供"
    if off and off["summitTemp"] and off["baseTemp"]:
        temperature = f"山頂 {off['summitTemp']} / 山麓 {off['baseTemp']}"
    elif off and off["summitTemp"]:
        temperature = f"山頂 {off['summitTemp']}"
    elif off and off["baseTemp"]:
        temperature = f"山麓 {off['baseTemp']}"
    elif off and off["singleTemp"]:
        temperature = off["singleTemp"]
    elif surf and surf["temperature"]:
        temperature = surf["temperature"]

    # 6. 開放雪道 / 全部雪道與狀態
    total_courses = (
        (off and off["totalCourses"])
        or (surf and surf["totalCourses"])
        or resort["totalCourses"]
    )
    open_courses = None
    if is_paused or is_preseason:
        open_courses = 0
    elif off and off["openCourses"] is not None:
        open_courses = off["openCourses"]
    elif surf and surf["openCourses"] is not None:
        open_courses = surf["openCourses"]

    if is_paused:
        status = "paused"
        status_label = "營業一時休止中"
        course_text = f"0 / {total_courses} 條雪道（暫停開放）"
    elif is_preseason:
        status = "preseason"
        extra = "；".join(off["remarks"]) if (off and off["remarks"]) else "預計本季開板準備中"
        status_label = f"尚未開季（{extra}）"
        course_text = f"0 / {total_courses} 條雪道（全雪道 CLOSED）"
    else:
        status = "open"
        status_label = "營業中" if open_courses == total_courses else "部分開放營業中"
        course_text = (
            f"{open_courses} / {total_courses} 條雪道"
            if open_courses is not None
            else f"部分開放 / {total_courses} 條雪道"
        )

    notes_parts = []
    if off and off["remarks"]:
        notes_parts.append("；".join(off["remarks"]))
    if surf and surf["statusText"] and surf["statusText"] not in "；".join(notes_parts):
        notes_parts.append(f"SURF&SNOW：{surf['statusText']}")
    detail_notes = "。".join(notes_parts) if notes_parts else "詳細即時公告請點擊下方官網連結確認。"

    upd_parts = []
    if off and off["updatedAt"]:
        upd_parts.append(f"官網 {off['updatedAt']}")
    if surf and surf["updatedAt"]:
        upd_parts.append(f"SURF&SNOW {surf['updatedAt']}")

    return {
        "id": resort["id"],
        "name": resort["name"],
        "jpName": resort["jpName"],
        "enName": resort["enName"],
        "region": resort["region"],
        "status": status,
        "statusLabel": status_label,
        "summitSnowCm": summit_cm,
        "baseSnowCm": base_cm,
        "newSnowCm": new_cm,
        "summitNote": summit_note,
        "baseNote": base_note,
        "newSnowNote": new_note,
        "snowQuality": snow_quality,
        "temperature": temperature,
        "openCourses": open_courses,
        "totalCourses": total_courses,
        "courseText": course_text,
        "detailNotes": detail_notes,
        "updatedAt": " ／ ".join(upd_parts) if upd_parts else datetime.datetime.now(TZ_TAIPEI).strftime("%Y-%m-%d"),
        "officialUrl": resort["officialUrls"][0],
        "officialHomeUrl": resort["officialUrls"][-1],
        "surfSnowUrl": resort["surfSnowUrl"],
    }


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    out_path = root / "data" / "snow_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    prev_map: dict[str, dict[str, Any]] = {}
    if out_path.exists():
        try:
            prev_json = json.loads(out_path.read_text(encoding="utf-8"))
            for item in prev_json.get("resorts", []):
                prev_map[item["id"]] = item
        except (OSError, json.JSONDecodeError):
            pass

    now = datetime.datetime.now(TZ_TAIPEI)
    hhmm = now.strftime("%H:%M")
    is_catchup = now.hour > 8 or (now.hour == 8 and now.minute > 35)
    catchup_note = f"原定 08:30，實際於 {hhmm} 補抓" if is_catchup else ""

    resorts_data = [collect_resort(r, prev_map.get(r["id"])) for r in RESORTS]

    payload = {
        "updatedAtTaipei": now.strftime("%Y-%m-%d %H:%M (UTC+8)"),
        "updatedDate": now.strftime("%Y-%m-%d"),
        "scheduledTime": "08:30",
        "isCatchup": is_catchup,
        "catchupNote": catchup_note,
        "resorts": resorts_data,
    }

    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {out_path} at {payload['updatedAtTaipei']}")


if __name__ == "__main__":
    main()
