#!/usr/bin/env python3
"""每日日本五大滑雪場雪況擷取腳本（Playwright 雲端無頭瀏覽器 + urllib 自動回退）。

優先透過 Playwright 無頭 Chromium 實際渲染 5 座滑雪場官網與 SURF&SNOW（we.htm + s.htm），
取得完整 JS 動態渲染後之 DOM 與可見文字；若單頁載入失敗或無 Playwright 環境則自動回退 urllib，
並結合 DOM 鍵值擷取、逐條／跨行雪道統計與時間窗口日期防呆，輸出 JSON 至 data/snow_report.json。
"""

from __future__ import annotations

import datetime
import html
import json
import re
import ssl
import urllib.error
import urllib.request
from html.parser import HTMLParser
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
        "surfSnowUrls": [
            "https://surfsnow.jp/guide/htm/r0604we.htm",
            "https://surfsnow.jp/guide/htm/r0604s.htm",
        ],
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
        "surfSnowUrls": [
            "https://surfsnow.jp/guide/htm/r0118we.htm",
            "https://surfsnow.jp/guide/htm/r0118s.htm",
        ],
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
        "surfSnowUrls": [
            "https://surfsnow.jp/guide/htm/r0602we.htm",
            "https://surfsnow.jp/guide/htm/r0602s.htm",
        ],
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
        "surfSnowUrls": [
            "https://surfsnow.jp/guide/htm/r0202we.htm",
            "https://surfsnow.jp/guide/htm/r0202s.htm",
        ],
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
        "surfSnowUrls": [
            "https://surfsnow.jp/guide/htm/r0028we.htm",
            "https://surfsnow.jp/guide/htm/r0028s.htm",
        ],
    },
]

SNOW_QUALITY_RULES: list[tuple[str, str]] = [
    ("極上パウダースノー", "極致粉雪"),
    ("極上パウダー", "極致粉雪"),
    ("パウダースノー", "粉雪"),
    ("パウダー", "粉雪"),
    ("非圧雪", "非壓雪"),
    ("圧雪", "壓雪"),
    ("新雪", "新雪"),
    ("締まった雪", "紮實雪"),
    ("湿り雪", "濕雪"),
    ("湿雪", "濕雪"),
    ("ザラメ", "粗粒雪／春雪"),
    ("シャバ雪", "濕重春雪"),
    ("アイスバーン", "硬雪・結冰"),
    ("硬雪", "硬雪"),
    ("人工雪", "人工雪"),
    ("粉雪", "粉雪"),
    ("Powder", "粉雪"),
    ("Groomed", "壓雪"),
    ("Packed", "紮實壓雪"),
]
SNOW_QUALITY_PATTERN = re.compile(
    "(" + "|".join(re.escape(k) for k, _ in SNOW_QUALITY_RULES) + ")",
    re.I,
)
SNOW_QUALITY_ZH_MAP = {k.lower(): zh for k, zh in SNOW_QUALITY_RULES}

FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９＋－−ー．：", "0123456789+---.:")
BLOCK_TAGS = {"p", "div", "tr", "li", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"}

LIFT_EXCLUDE_RE = re.compile(
    r"リフト|ゴンドラ|ロープウェー|エスカレーター|クワッド|ペア|トリプル|Lift|Gondola|Ropeway",
    re.I,
)
COURSE_KEYWORD_RE = re.compile(r"コース|Course|ゲレンデ", re.I)
TABLE_HEADER_RE = re.compile(r"(?:コース名|ゲレンデ名).*(?:状況|ステータス|状態|難易度)", re.I)
PURE_STATUS_LINE_RE = re.compile(
    r"^(?:OPEN|CLOSED|CLOSE|クローズ|オープン|全面滑走可|一部滑走可(?:能)?|滑走可能|滑走不可|滑走可|閉鎖|運休|準備中|[○◯◎△×✕✖])$",
    re.I,
)


def normalize_text(text: str) -> str:
    """正規化全形數字、單位與空白符號（保留換行）。"""
    if not text:
        return ""
    s = html.unescape(text).translate(FULLWIDTH_TRANS)
    s = s.replace("㎝", "cm").replace("ｃｍ", "cm").replace("℃", "°C")
    s = re.sub(r"[ \t\r\f\v\u3000]+", " ", s)
    return s.strip()


def normalize_multiline(text: str) -> str:
    """保留換行結構並正規化每一行。"""
    if not text:
        return ""
    lines = [normalize_text(line) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def normalize_minus(val: str) -> str:
    return val.translate(FULLWIDTH_TRANS).replace("+", "").strip()


def fetch_html_urllib(url: str) -> tuple[bool, str]:
    """urllib 備援抓取，自動偵測 UTF-8 / CP932 / EUC-JP 編碼。"""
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
        print(f"[WARN] urllib fetch failed for {url}: {exc}")
        return False, ""


class BrowserFetcher:
    """使用 Playwright 無頭 Chromium 渲染動態網頁；無法啟動或逾時則自動回退 urllib。"""

    def __init__(self) -> None:
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self.engine = "urllib"

    def __enter__(self) -> "BrowserFetcher":
        try:
            from playwright.sync_api import sync_playwright  # type: ignore

            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            self._context = self._browser.new_context(
                locale="ja-JP",
                timezone_id="Asia/Tokyo",
                user_agent=USER_AGENT,
                viewport={"width": 1280, "height": 900},
            )
            self._context.route(
                "**/*",
                lambda route: route.abort()
                if route.request.resource_type in {"font", "media"}
                else route.continue_(),
            )
            self.engine = "playwright"
            print("[INFO] Engine: playwright (headless Chromium)")
        except Exception as exc:
            print(f"[INFO] Playwright unavailable ({exc}); fallback to urllib")
            self.engine = "urllib"
            self._cleanup()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self._cleanup()

    def _cleanup(self) -> None:
        for obj in (self._context, self._browser, self._pw):
            if obj is not None:
                try:
                    obj.close() if hasattr(obj, "close") else obj.stop()
                except Exception:
                    pass
        self._context = None
        self._browser = None
        self._pw = None

    def fetch(self, url: str) -> tuple[bool, str, str]:
        """抓取網頁，回傳 (成功否, rendered_html, visible_inner_text)。"""
        if self._context is not None:
            page = None
            try:
                page = self._context.new_page()
                page.set_default_timeout(25000)
                page.goto(url, wait_until="domcontentloaded", timeout=25000)
                try:
                    page.wait_for_load_state("networkidle", timeout=8000)
                except Exception:
                    pass
                page.wait_for_timeout(1500)
                raw_html = page.content()
                inner_text = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                return True, raw_html, normalize_multiline(inner_text)
            except Exception as exc:
                print(f"[WARN] Playwright failed for {url}: {exc}; fallback to urllib")
            finally:
                if page is not None:
                    try:
                        page.close()
                    except Exception:
                        pass

        ok, raw_html = fetch_html_urllib(url)
        return ok, raw_html, ""

    def render_svg_to_png(self, svg_path: Path, png_path: Path, size: int = 512) -> bool:
        """使用 Playwright Chromium 將本地 SVG 精準轉存為指定尺寸的 PNG（供 iPhone 主畫面圖示使用）。"""
        if self._browser is None or not svg_path.exists():
            return False
        context = None
        try:
            svg_markup = svg_path.read_text(encoding="utf-8")
            html_doc = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<style>html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;}"
                "svg{display:block;width:100%;height:100%;}</style>"
                f"</head><body>{svg_markup}</body></html>"
            )
            context = self._browser.new_context(
                viewport={"width": size, "height": size},
                device_scale_factor=1,
            )
            page = context.new_page()
            page.set_content(html_doc, wait_until="load")
            page.screenshot(path=str(png_path), type="png")
            print(f"[INFO] Rendered {png_path} ({size}x{size}) from {svg_path.name}")
            return True
        except Exception as exc:
            print(f"[WARN] Failed to render {png_path}: {exc}")
            return False
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass


def detect_status_marker_from_img(alt: str, src: str) -> str:
    """從 <img> 的 alt 或 src 推斷開放狀態標記。"""
    alt_n = normalize_text(alt)
    src_l = (src or "").lower()
    if any(t in alt_n for t in ("滑走不可", "×", "✕", "✖", "運休", "閉鎖")) or re.search(
        r"\b(?:close|closed)\b", alt_n, re.I
    ):
        return "[IMG:CLOSED]"
    if any(t in alt_n for t in ("一部滑走", "△")) or "partial" in alt_n.lower():
        return "[IMG:PARTIAL]"
    if any(t in alt_n for t in ("滑走可能", "滑走可", "○", "◯", "◎")) or re.search(
        r"\bopen\b", alt_n, re.I
    ):
        return "[IMG:OPEN]"

    if any(t in src_l for t in ("batsu", "cross", "close", "closed", "_ng", "-ng", "/ng")):
        return "[IMG:CLOSED]"
    if any(t in src_l for t in ("sankaku", "triangle", "partial", "part")):
        return "[IMG:PARTIAL]"
    if any(t in src_l for t in ("maru", "circle", "open", "_ok", "-ok", "/ok")):
        return "[IMG:OPEN]"
    return ""


def detect_status_marker_from_class(cls_attr: str) -> str:
    """從元素的 class 屬性推斷明確狀態標記。"""
    if not cls_attr:
        return ""
    tokens = set(re.split(r"\s+", cls_attr.lower().strip()))
    if tokens & {"is-close", "is-closed", "status-close", "status-closed", "course-close", "closed", "close"}:
        return "[IMG:CLOSED]"
    if tokens & {"is-partial", "status-partial", "partial"}:
        return "[IMG:PARTIAL]"
    if tokens & {"is-open", "status-open", "course-open", "open"}:
        return "[IMG:OPEN]"
    return ""


class StructuredExtractor(HTMLParser):
    """使用標準庫解析 HTML 中的 <dl>、<table>（含完整列）、<li> 清單與狀態圖示。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_depth = 0
        self.text_chunks: list[str] = []
        self.pairs: list[tuple[str, str]] = []
        self.tables: list[list[list[str]]] = []
        self.list_items: list[str] = []

        self.in_dl = False
        self.in_dt = False
        self.in_dd = False
        self.cur_dt: list[str] = []
        self.cur_dd: list[str] = []
        self.last_dt = ""

        self.table_stack: list[list[list[tuple[str, str]]]] = []
        self.in_cell = False
        self.cell_tag = ""
        self.cell_buf: list[str] = []

        self.li_stack: list[list[str]] = []

    def _append_token(self, token: str) -> None:
        if not token:
            return
        padded = f" {token} "
        self.text_chunks.append(padded)
        if self.in_cell:
            self.cell_buf.append(padded)
        if self.in_dt:
            self.cur_dt.append(padded)
        if self.in_dd:
            self.cur_dd.append(padded)
        for buf in self.li_stack:
            buf.append(padded)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls_marker = detect_status_marker_from_class(attr_map.get("class", ""))

        if t == "img":
            img_marker = detect_status_marker_from_img(attr_map.get("alt", ""), attr_map.get("src", ""))
            self._append_token(img_marker)
            return

        if t == "br":
            self.text_chunks.append("\n")
        elif t in {"td", "th"}:
            self.text_chunks.append(" | ")
            self.in_cell = True
            self.cell_tag = t
            self.cell_buf = []
        elif t == "table":
            self.table_stack.append([])
        elif t == "tr" and self.table_stack:
            self.table_stack[-1].append([])
        elif t == "dl":
            self.in_dl = True
            self.last_dt = ""
        elif t == "dt" and self.in_dl:
            self.in_dt = True
            self.cur_dt = []
        elif t == "dd" and self.in_dl:
            self.in_dd = True
            self.cur_dd = []
        elif t == "li":
            self.li_stack.append([])

        if cls_marker:
            self._append_token(cls_marker)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript"}:
            if self.skip_depth > 0:
                self.skip_depth -= 1
            return
        if self.skip_depth > 0:
            return

        if t in BLOCK_TAGS:
            self.text_chunks.append("\n")

        if t in {"td", "th"} and self.in_cell:
            val = normalize_text("".join(self.cell_buf))
            if self.table_stack and self.table_stack[-1]:
                self.table_stack[-1][-1].append((self.cell_tag, val))
            self.in_cell = False
            self.cell_tag = ""
            self.cell_buf = []
        elif t == "table" and self.table_stack:
            rows = self.table_stack.pop()
            self._extract_table_pairs(rows)
            clean_table = [[cell_val for _, cell_val in r if cell_val] for r in rows if r]
            if clean_table:
                self.tables.append(clean_table)
        elif t == "dt" and self.in_dt:
            self.last_dt = normalize_text("".join(self.cur_dt))
            self.in_dt = False
        elif t == "dd" and self.in_dd:
            dd_val = normalize_text("".join(self.cur_dd))
            if self.last_dt and dd_val:
                self.pairs.append((self.last_dt, dd_val))
            self.in_dd = False
        elif t == "dl":
            self.in_dl = False
            self.last_dt = ""
        elif t == "li" and self.li_stack:
            li_val = normalize_text("".join(self.li_stack.pop()))
            if li_val:
                self.list_items.append(li_val)

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        self.text_chunks.append(data)
        if self.in_cell:
            self.cell_buf.append(data)
        if self.in_dt:
            self.cur_dt.append(data)
        if self.in_dd:
            self.cur_dd.append(data)
        for buf in self.li_stack:
            buf.append(data)

    def _extract_table_pairs(self, rows: list[list[tuple[str, str]]]) -> None:
        clean_rows = [r for r in rows if r]
        for idx, row in enumerate(clean_rows):
            tags = [tag for tag, _ in row]
            if len(row) >= 2:
                for i in range(0, len(row) - 1):
                    k_tag, k_val = row[i]
                    v_tag, v_val = row[i + 1]
                    if k_tag == "th" and v_tag == "td" and k_val and v_val:
                        self.pairs.append((k_val, v_val))
                if len(row) == 2 and all(tg == "td" for tg in tags) and row[0][1] and row[1][1]:
                    self.pairs.append((row[0][1], row[1][1]))

            if idx + 1 < len(clean_rows) and all(tg == "th" for tg in tags):
                next_row = clean_rows[idx + 1]
                if len(next_row) == len(row) and all(tg == "td" for tg, _ in next_row):
                    for (_, k_val), (_, v_val) in zip(row, next_row):
                        if k_val and v_val:
                            self.pairs.append((k_val, v_val))

    def get_plain_text(self) -> str:
        return normalize_multiline("".join(self.text_chunks))


def parse_html_document(raw_html: str) -> tuple[str, list[tuple[str, str]], list[list[list[str]]], list[str]]:
    """解析 HTML，回傳 (正規化純文字, DOM 鍵值對, 表格列表, 清單項目列表)。"""
    if not raw_html:
        return "", [], [], []
    parser = StructuredExtractor()
    parser.feed(raw_html)
    parser.close()
    return parser.get_plain_text(), parser.pairs, parser.tables, parser.list_items


def find_pair_values(pairs: list[tuple[str, str]], key_pattern: re.Pattern[str]) -> list[tuple[str, str]]:
    """從 DOM 鍵值對中依鍵名正規式搜尋匹配的 (鍵, 值)。"""
    matched: list[tuple[str, str]] = []
    for k, v in pairs:
        if len(k) <= 55 and key_pattern.search(k):
            matched.append((k, v))
    return matched


def extract_cm_value(text: str, allow_bare_number: bool = False, allow_signed: bool = False) -> int | None:
    """從欄位文字安全擷取 cm 數值，排除標高 m 數值並限制合理範圍。"""
    if not text:
        return None
    cleaned = re.sub(r"\d[\d,]*\s*m\b", " ", text, flags=re.I)
    sign_pat = r"([+-]?\d{1,3})" if allow_signed else r"(\d{1,3})"
    m = re.search(rf"{sign_pat}\s*cm\b", cleaned, re.I)
    if m:
        val = int(m.group(1))
        if (-200 if allow_signed else 0) <= val <= 800:
            return val
    if allow_bare_number and not re.search(r"[°℃%]", cleaned):
        m_bare = re.search(rf"^\s*{sign_pat}\s*$", cleaned)
        if m_bare:
            val = int(m_bare.group(1))
            if (-200 if allow_signed else 0) <= val <= 800:
                return val
    return None


def extract_snow_quality(raw: str) -> str:
    """使用嚴格白名單擷取雪質詞彙，保留原文並附繁體中文翻譯。"""
    if not raw:
        return ""
    m = SNOW_QUALITY_PATTERN.search(raw)
    if not m:
        return ""
    token = m.group(1)
    zh = SNOW_QUALITY_ZH_MAP.get(token.lower(), "")
    if not zh:
        return token
    return f"{token}（{zh}）"


def extract_temp_from_value(raw: str) -> str:
    """從欄位值解析溫度（支援最高/最低或單一數值）。"""
    if not raw:
        return ""
    hi_lo = re.search(
        r"最高[\s：:]*([+-]?\d+(?:\.\d+)?)\s*°?C?[\s/｜|,]*最低[\s：:]*([+-]?\d+(?:\.\d+)?)\s*°?C?",
        raw,
        re.I,
    )
    if hi_lo:
        return f"最高 {normalize_minus(hi_lo.group(1))}°C / 最低 {normalize_minus(hi_lo.group(2))}°C"
    m = re.search(r"([+-]?\d+(?:\.\d+)?)\s*°C\b", raw, re.I)
    if m:
        val = float(normalize_minus(m.group(1)))
        if -50.0 <= val <= 45.0:
            return f"{normalize_minus(m.group(1))}°C"
    return ""


def _parse_date_candidate(candidate: str, today: datetime.date) -> datetime.date | None:
    """解析帶年份或無年份（12/8、12月8日）日期字串。"""
    ym_full = re.match(r"^(20\d{2})[/年.-](\d{1,2})[/月.-](\d{1,2})", candidate)
    if ym_full:
        try:
            return datetime.date(int(ym_full.group(1)), int(ym_full.group(2)), int(ym_full.group(3)))
        except ValueError:
            return None

    ym_short = re.match(r"^(\d{1,2})[/月.-](\d{1,2})", candidate)
    if ym_short:
        month, day = int(ym_short.group(1)), int(ym_short.group(2))
        best: datetime.date | None = None
        best_diff = 99999
        for yr in (today.year - 1, today.year, today.year + 1):
            try:
                d = datetime.date(yr, month, day)
            except ValueError:
                continue
            diff = abs((d - today).days)
            if diff < best_diff:
                best_diff = diff
                best = d
        return best
    return None


def extract_updated_at(text: str, today: datetime.date) -> str:
    """擷取雪況更新時間：支援無年份格式，並強制過濾距離今天超過 14 天或未來預報日期。"""
    min_allowed = today - datetime.timedelta(days=14)
    max_allowed = today

    date_core = r"(?:20\d{2}[/年.-]\d{1,2}[/月.-]\d{1,2}日?|(?<!\d)\d{1,2}[/月]\d{1,2}日?)"
    time_tail = r"(?:\s*\d{1,2}[:時]\d{0,2}分?)?"

    # 1. 優先：緊鄰 更新 / 現在 / 時点 / 発表 / 観測 / 更新日時
    priority_patterns = [
        rf"({date_core}{time_tail})\s*(?:更新|現在|時点|発表|観測)",
        rf"(?:更新日時?|発表日時?|最終更新|観測日時?)[\s：:|]*({date_core}{time_tail})",
    ]
    priority_hits: list[tuple[datetime.date, str]] = []
    for pat in priority_patterns:
        for m in re.finditer(pat, text):
            raw_str = m.group(1).strip()
            parsed = _parse_date_candidate(raw_str, today)
            if parsed and min_allowed <= parsed <= max_allowed:
                priority_hits.append((parsed, raw_str))

    if priority_hits:
        priority_hits.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
        return priority_hits[0][1]

    # 2. 次優先：距離今天 -7 天 ～ +1 天內，且前後不含開季預告／雪道比率干擾
    recent_min = today - datetime.timedelta(days=7)
    secondary_hits: list[tuple[datetime.date, str]] = []
    for m in re.finditer(rf"({date_core}{time_tail})", text):
        raw_str = m.group(1).strip()
        ctx_start = max(0, m.start() - 18)
        ctx_end = min(len(text), m.end() + 22)
        context = text[ctx_start:ctx_end]
        if re.search(r"オープン|営業期間|予定|開始|開板|SEASON|終了|コース|本", context, re.I):
            continue
        # 避免誤把 1/12/8 這類斜線片段當日期
        if m.start() > 0 and text[m.start() - 1] == "/":
            continue
        if m.end() < len(text) and text[m.end()] == "/":
            continue
        parsed = _parse_date_candidate(raw_str, today)
        if parsed and recent_min <= parsed <= max_allowed:
            secondary_hits.append((parsed, raw_str))

    if secondary_hits:
        secondary_hits.sort(key=lambda item: (item[0], len(item[1])), reverse=True)
        return secondary_hits[0][1]

    return ""


def _classify_course_row(row_text: str) -> tuple[str | None, str]:
    """判斷單筆表格列、清單項目或可見行是否為雪道及其開放狀態（open/partial/closed）。"""
    if not row_text or len(row_text) > 160 or TABLE_HEADER_RE.search(row_text):
        return None, ""
    if LIFT_EXCLUDE_RE.search(row_text) and not COURSE_KEYWORD_RE.search(row_text):
        return None, ""
    # 排除非雪道之公告、設施與季前預告行（避免「オープン前」「12月上旬オープン予定」被誤算成 1 條開放雪道）
    if re.search(
        r"オープン前|オープン予定|オープン日|営業期間|シーズン|お知らせ|ニュース|レストラン|ショップ|チケット|駐車場|バス|凡例|アイコン",
        row_text,
        re.I,
    ):
        return None, ""

    status: str | None = None
    if "[IMG:CLOSED]" in row_text or re.search(
        r"\b(?:CLOSED|CLOSE)\b|クローズ|滑走不可|閉鎖|運休|準備中|[×✕✖]",
        row_text,
        re.I,
    ):
        status = "closed"
    elif "[IMG:PARTIAL]" in row_text or re.search(
        r"一部\s*(?:OPEN|滑走可(?:能)?)|△",
        row_text,
        re.I,
    ):
        status = "partial"
    elif "[IMG:OPEN]" in row_text or re.search(
        r"全面滑走可|滑走可能|滑走可|オープン中|\bOPEN\b|[○◯◎]",
        row_text,
        re.I,
    ):
        status = "open"

    if not status:
        return None, ""

    name = re.sub(r"\[IMG:(?:OPEN|PARTIAL|CLOSED)\]", "", row_text)
    name = re.sub(
        r"\b(?:OPEN|CLOSED|CLOSE)\b|全面滑走可|一部滑走可(?:能)?|滑走可能|滑走不可|滑走可|クローズ|オープン|閉鎖|運休|準備中|[○◯◎△×✕✖]",
        "",
        name,
        flags=re.I,
    )
    name = re.sub(r"[\s\|]+", " ", name).strip(" |:：・-")
    if not name or len(name) < 2:
        return None, ""
    return status, name


def _tally_course_items(items: list[str]) -> dict[str, Any]:
    open_cnt = 0
    partial_cnt = 0
    closed_cnt = 0
    open_names: list[str] = []
    for item in items:
        st, name = _classify_course_row(item)
        if not st:
            continue
        if st == "open":
            open_cnt += 1
            if name not in open_names:
                open_names.append(name)
        elif st == "partial":
            partial_cnt += 1
            if name not in open_names:
                open_names.append(f"{name}（部分）")
        elif st == "closed":
            closed_cnt += 1
    return {
        "open": open_cnt,
        "partial": partial_cnt,
        "closed": closed_cnt,
        "totalFound": open_cnt + partial_cnt + closed_cnt,
        "openNames": open_names[:8],
    }


def _build_multiline_course_candidates(lines: list[str]) -> list[str]:
    """支援 <div> 排版：將單行項目與『雪道名稱 + 下一行純狀態詞』組合成候選列。"""
    combined: list[str] = []
    idx = 0
    n = len(lines)
    while idx < n:
        cur = lines[idx].strip()
        if not cur:
            idx += 1
            continue
        if idx + 1 < n:
            nxt = lines[idx + 1].strip()
            if (
                2 <= len(cur) <= 45
                and not PURE_STATUS_LINE_RE.match(cur)
                and PURE_STATUS_LINE_RE.match(nxt)
                and not (LIFT_EXCLUDE_RE.search(cur) and not COURSE_KEYWORD_RE.search(cur))
            ):
                combined.append(f"{cur} | {nxt}")
                idx += 2
                continue
        combined.append(cur)
        idx += 1
    return combined


def extract_course_counts(
    text: str,
    tables: list[list[list[str]]],
    list_items: list[str],
    inner_lines: list[str],
    resort: dict[str, Any],
) -> dict[str, Any]:
    """雙層級雪道開放數統計：明確數字文字匹配 + 表格／清單／逐行（含跨 2 行）統計。"""
    target_total = resort["totalCourses"]

    # 層級 A：明確條數文字匹配
    ratio_m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*(?:コース|本)", text)
    if ratio_m:
        o_num, t_num = int(ratio_m.group(1)), int(ratio_m.group(2))
        if 0 <= o_num <= t_num <= 80:
            return {
                "openCourses": o_num,
                "partialCourses": 0,
                "closedCourses": t_num - o_num,
                "totalCourses": t_num,
                "openNames": [],
                "method": "text-ratio",
            }

    of_m = re.search(r"全\s*(\d{1,2})\s*コース中\s*(\d{1,2})\s*コース", text)
    if of_m:
        t_num, o_num = int(of_m.group(1)), int(of_m.group(2))
        if 0 <= o_num <= t_num <= 80:
            return {
                "openCourses": o_num,
                "partialCourses": 0,
                "closedCourses": t_num - o_num,
                "totalCourses": t_num,
                "openNames": [],
                "method": "text-of",
            }

    for pat in (
        r"(?:滑走可能コース数?|オープンコース数?)\s*[：:｜|]?\s*(\d{1,2})\s*(?:コース|本)?",
        r"(\d{1,2})\s*(?:コース|本)\s*(?:滑走可能|オープン)",
    ):
        m = re.search(pat, text)
        if m:
            o_num = int(m.group(1))
            if 0 <= o_num <= target_total:
                return {
                    "openCourses": o_num,
                    "partialCourses": 0,
                    "closedCourses": max(0, target_total - o_num),
                    "totalCourses": target_total,
                    "openNames": [],
                    "method": "text-open-count",
                }

    # 層級 B：表格、清單與瀏覽器可見逐行統計
    candidates: list[dict[str, Any]] = []
    for table in tables:
        row_texts = [" | ".join(cells) for cells in table]
        tally = _tally_course_items(row_texts)
        if 3 <= tally["totalFound"] <= target_total + 15:
            tally["method"] = "table-rows"
            candidates.append(tally)

    if list_items:
        li_tally = _tally_course_items(list_items)
        if 3 <= li_tally["totalFound"] <= target_total + 15:
            li_tally["method"] = "list-items"
            candidates.append(li_tally)

    if inner_lines:
        merged_lines = _build_multiline_course_candidates(inner_lines)
        line_tally = _tally_course_items(merged_lines)
        if 3 <= line_tally["totalFound"] <= target_total + 15:
            line_tally["method"] = "inner-lines"
            candidates.append(line_tally)

    if candidates:
        best = min(candidates, key=lambda c: (abs(c["totalFound"] - target_total), -c["totalFound"]))
        open_courses = min(best["open"] + best["partial"], target_total)
        return {
            "openCourses": open_courses,
            "partialCourses": best["partial"],
            "closedCourses": best["closed"],
            "totalCourses": target_total,
            "openNames": best["openNames"],
            "method": best["method"],
        }

    return {
        "openCourses": None,
        "partialCourses": 0,
        "closedCourses": 0,
        "totalCourses": target_total,
        "openNames": [],
        "method": "none",
    }


def parse_surfsnow(
    text: str,
    pairs: list[tuple[str, str]],
    tables: list[list[list[str]]],
    list_items: list[str],
    inner_lines: list[str],
    resort: dict[str, Any],
    today: datetime.date,
) -> dict[str, Any]:
    """解析 SURF&SNOW 頁面（結合 DOM 鍵值與跨行文字備援）。"""
    course_stats = extract_course_counts(text, tables, list_items, inner_lines, resort)
    data: dict[str, Any] = {
        "isPaused": bool(re.search(r"営業休止|一時休止|クローズ中", text)),
        "isPreSeason": bool(re.search(r"オープン前|営業期間外|今季営業終了", text)),
        "statusText": "",
        "snowDepthCm": None,
        "snowDiffCm": None,
        "snowQuality": "",
        "temperature": "",
        "openCourses": course_stats["openCourses"],
        "totalCourses": course_stats["totalCourses"],
        "courseStats": course_stats,
        "updatedAt": extract_updated_at(text, today),
    }

    st_m = re.search(r"(全面滑走可|一部滑走可|一部滑走不可|オープン前|滑走不可|準備中)", text)
    if st_m:
        data["statusText"] = st_m.group(1)
        if st_m.group(1) in ("オープン前", "準備中"):
            data["isPreSeason"] = True

    for k, v in find_pair_values(pairs, re.compile(r"^積雪|積雪(?:深|量)")):
        if re.search(r"前日|差|比", k):
            continue
        cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()))
        if cm is not None:
            data["snowDepthCm"] = cm
            break

    for k, v in find_pair_values(pairs, re.compile(r"前日の積雪差|前日比|24時間|降雪|新雪")):
        cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()), allow_signed=True)
        if cm is not None:
            data["snowDiffCm"] = cm
            break

    for _, v in find_pair_values(pairs, re.compile(r"雪質")):
        q = extract_snow_quality(v)
        if q:
            data["snowQuality"] = q
            break

    for k, v in find_pair_values(pairs, re.compile(r"気温|最高\s*/\s*最低")):
        t = extract_temp_from_value(v)
        if t:
            data["temperature"] = f"{t}（SURF&SNOW）"
            break

    gap = r"(?:\n?[^\n]{0,30}?){0,2}?"
    if data["snowDepthCm"] is None:
        m = re.search(rf"積雪(?:深|量)?{gap}(?<!\d)(\d{{1,3}})\s*cm", text, re.I)
        if m and 0 <= int(m.group(1)) <= 800:
            data["snowDepthCm"] = int(m.group(1))

    if data["snowDiffCm"] is None:
        m = re.search(
            rf"(?:前日の積雪差|前日比|24時間降雪|新雪){gap}(?<![\d+-])([+-]?\d{{1,3}})\s*cm",
            text,
            re.I,
        )
        if m:
            data["snowDiffCm"] = int(m.group(1))

    if not data["snowQuality"]:
        m = re.search(r"雪質(?:\n?[^\n]{0,25}){0,2}", text)
        if m:
            data["snowQuality"] = extract_snow_quality(m.group(0))

    if not data["temperature"]:
        hi_lo = re.search(
            r"最高[\s：:|]*([+-]?\d+(?:\.\d+)?)\s*°?C?[^\n]{0,16}?最低[\s：:|]*([+-]?\d+(?:\.\d+)?)\s*°?C?",
            text,
            re.I,
        )
        if hi_lo:
            data["temperature"] = (
                f"最高 {normalize_minus(hi_lo.group(1))}°C / 最低 {normalize_minus(hi_lo.group(2))}°C（SURF&SNOW）"
            )
        else:
            t_m = re.search(rf"気温{gap}(?<![\d+-])([+-]?\d+(?:\.\d+)?)\s*°C", text, re.I)
            if t_m:
                data["temperature"] = f"{normalize_minus(t_m.group(1))}°C（SURF&SNOW 未分區）"

    return data


def parse_official(
    text: str,
    pairs: list[tuple[str, str]],
    tables: list[list[list[str]]],
    list_items: list[str],
    inner_lines: list[str],
    resort: dict[str, Any],
    today: datetime.date,
) -> dict[str, Any]:
    """解析滑雪場官方網站雪況（DOM 鍵值對 + 逐條雪道統計 + 容忍跨行雙語副標的備援）。"""
    course_stats = extract_course_counts(text, tables, list_items, inner_lines, resort)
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
        "openCourses": course_stats["openCourses"],
        "totalCourses": course_stats["totalCourses"],
        "courseStats": course_stats,
        "remarks": [],
        "updatedAt": extract_updated_at(text, today),
    }

    for k, v in find_pair_values(pairs, re.compile(r"山頂|上部|やまびこ|TOP|SUMMIT", re.I)):
        if re.search(r"積雪|SNOW", k, re.I) and not re.search(r"降雪|新雪|SNOWFALL", k, re.I):
            cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()))
            if cm is not None:
                data["summitSnowCm"] = cm
                break

    for k, v in find_pair_values(pairs, re.compile(r"山麓|下部|ベース|長坂|BASE", re.I)):
        if re.search(r"積雪|SNOW", k, re.I) and not re.search(r"降雪|新雪|SNOWFALL", k, re.I):
            cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()))
            if cm is not None:
                data["baseSnowCm"] = cm
                break

    if data["summitSnowCm"] is None and data["baseSnowCm"] is None:
        for k, v in find_pair_values(pairs, re.compile(r"^積雪|SNOW\s*ACCUMULATION", re.I)):
            cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()))
            if cm is not None:
                data["singleSnowCm"] = cm
                break

    for k, v in find_pair_values(pairs, re.compile(r"昨晩からの降雪|SNOWFALL|24[hH時間]|昨日降雪|新雪", re.I)):
        cm = extract_cm_value(v, allow_bare_number=("cm" in k.lower()))
        if cm is not None:
            data["newSnowCm"] = cm
            data["newSnowLabel"] = k[:20]
            break

    for _, v in find_pair_values(pairs, re.compile(r"雪質|SNOW\s*CONDITIONS?", re.I)):
        q = extract_snow_quality(v)
        if q:
            data["snowQuality"] = q
            break

    for k, v in find_pair_values(pairs, re.compile(r"気温|TEMPERATURE", re.I)):
        t = extract_temp_from_value(v)
        if not t:
            continue
        if re.search(r"山頂|上部|やまびこ|TOP", k, re.I):
            data["summitTemp"] = t
        elif re.search(r"山麓|下部|ベース|BASE", k, re.I):
            data["baseTemp"] = t
        elif not data["singleTemp"]:
            data["singleTemp"] = f"{t}（官網未分區）"

    gap = r"(?:\n?[^\n]{0,35}?){0,2}?"
    if data["summitSnowCm"] is None:
        for pat in (
            rf"(?:山頂積雪|山頂[^\n]{{0,20}}?積雪|TOP\s*SNOW|SUMMIT\s*SNOW){gap}(?<!\d)(\d{{1,3}})\s*cm",
            rf"(?:やまびこ(?:エリア|ゲレンデ)?[^\n]{{0,30}}?積雪){gap}(?<!\d)(\d{{1,3}})\s*cm",
        ):
            m = re.search(pat, text, re.I)
            if m and 0 <= int(m.group(1)) <= 800:
                data["summitSnowCm"] = int(m.group(1))
                break

    if data["baseSnowCm"] is None:
        m = re.search(
            rf"(?:山麓積雪|山麓[^\n]{{0,20}}?積雪|下部[^\n]{{0,20}}?積雪|BASE\s*SNOW){gap}(?<!\d)(\d{{1,3}})\s*cm",
            text,
            re.I,
        )
        if m and 0 <= int(m.group(1)) <= 800:
            data["baseSnowCm"] = int(m.group(1))

    if data["summitSnowCm"] is None and data["baseSnowCm"] is None and data["singleSnowCm"] is None:
        m = re.search(rf"(?:積雪(?:量|深)?|SNOW\s*ACCUMULATION){gap}(?<!\d)(\d{{1,3}})\s*cm", text, re.I)
        if m and 0 <= int(m.group(1)) <= 800:
            data["singleSnowCm"] = int(m.group(1))

    if data["newSnowCm"] is None:
        for label, pat in (
            ("昨晩からの降雪", rf"(?:昨晩からの降雪|SNOWFALL){gap}(?<!\d)(\d{{1,3}})\s*cm"),
            ("24h 降雪", rf"(?:24[hH時間]|降雪\s*\(?24[hH]\)?){gap}(?<!\d)(\d{{1,3}})\s*cm"),
            ("新雪／昨日降雪", rf"(?:新雪(?:量)?|昨日降雪|降雪量){gap}(?<!\d)(\d{{1,3}})\s*cm"),
        ):
            m = re.search(pat, text, re.I)
            if m and 0 <= int(m.group(1)) <= 300:
                data["newSnowCm"] = int(m.group(1))
                data["newSnowLabel"] = label
                break

    if not data["snowQuality"]:
        m = re.search(r"(?:雪質|SNOW\s*CONDITIONS?)(?:\n?[^\n]{0,30}){0,2}", text, re.I)
        if m:
            data["snowQuality"] = extract_snow_quality(m.group(0))

    if not data["summitTemp"]:
        m = re.search(
            rf"(?:山頂|上部|やまびこ){gap}(?:気温|TEMP(?:ERATURE)?){gap}(?<![\d+-])([+-]?\d+(?:\.\d+)?)\s*°C",
            text,
            re.I,
        )
        if m:
            data["summitTemp"] = f"{normalize_minus(m.group(1))}°C"

    if not data["baseTemp"]:
        m = re.search(
            rf"(?:山麓|下部|ベース){gap}(?:気温|TEMP(?:ERATURE)?){gap}(?<![\d+-])([+-]?\d+(?:\.\d+)?)\s*°C",
            text,
            re.I,
        )
        if m:
            data["baseTemp"] = f"{normalize_minus(m.group(1))}°C"

    if not data["summitTemp"] and not data["baseTemp"] and not data["singleTemp"]:
        m = re.search(rf"(?:気温|TEMPERATURE){gap}(?<![\d+-])([+-]?\d+(?:\.\d+)?)\s*°C", text, re.I)
        if m:
            val = float(normalize_minus(m.group(1)))
            if -50.0 <= val <= 45.0:
                data["singleTemp"] = f"{normalize_minus(m.group(1))}°C（官網未分區）"

    open_date_m = re.search(
        r"(12月\d{1,2}日[^。\n]{0,12}?オープン予定|12月(?:上旬|中旬|下旬)[^。\n]{0,10}?オープン予定)",
        text,
    )
    if open_date_m:
        data["remarks"].append(open_date_m.group(1))
    if "一部滑走可" in text:
        data["remarks"].append("一部滑走可")
    if "全面滑走可" in text:
        data["remarks"].append("全面滑走可")
    if re.search(r"下山[^\n]{0,15}(?:ゴンドラ|ロープウェー)", text):
        data["remarks"].append("下山須搭空中纜車")

    return data


def merge_surfsnow_pages(pages: list[dict[str, Any]], resort: dict[str, Any]) -> dict[str, Any] | None:
    """合併同雪場的 SURF&SNOW we.htm（天氣頁）與 s.htm（概覽頁）解析結果。"""
    if not pages:
        return None
    merged: dict[str, Any] = {
        "isPaused": any(p["isPaused"] for p in pages),
        "isPreSeason": any(p["isPreSeason"] for p in pages),
        "statusText": "",
        "snowDepthCm": None,
        "snowDiffCm": None,
        "snowQuality": "",
        "temperature": "",
        "openCourses": None,
        "totalCourses": resort["totalCourses"],
        "courseStats": {"openCourses": None, "partialCourses": 0, "closedCourses": 0, "openNames": [], "method": "none"},
        "updatedAt": "",
    }
    for p in pages:
        for key in ("statusText", "snowQuality", "temperature", "updatedAt"):
            if not merged[key] and p[key]:
                merged[key] = p[key]
        for key in ("snowDepthCm", "snowDiffCm"):
            if merged[key] is None and p[key] is not None:
                merged[key] = p[key]
        if merged["openCourses"] is None and p["openCourses"] is not None:
            merged["openCourses"] = p["openCourses"]
            merged["courseStats"] = p["courseStats"]
        if p["totalCourses"]:
            merged["totalCourses"] = p["totalCourses"]
    return merged


def collect_resort(
    resort: dict[str, Any],
    prev_resort: dict[str, Any] | None,
    fetcher: BrowserFetcher,
    today: datetime.date,
) -> dict[str, Any]:
    """整合官網與 SURF&SNOW 欄位，無更新時不猜測數值。"""
    official_texts: list[str] = []
    official_inner_lines: list[str] = []
    official_pairs: list[tuple[str, str]] = []
    official_tables: list[list[list[str]]] = []
    official_list_items: list[str] = []

    for url in resort["officialUrls"]:
        ok, raw_html, inner_text = fetcher.fetch(url)
        if ok:
            txt, prs, tbls, lis = parse_html_document(raw_html)
            merged_txt = inner_text if len(inner_text) > len(txt) * 0.5 else txt
            official_texts.append(merged_txt)
            if inner_text:
                official_inner_lines.extend(inner_text.splitlines())
            else:
                official_inner_lines.extend(txt.splitlines())
            official_pairs.extend(prs)
            official_tables.extend(tbls)
            official_list_items.extend(lis)

    surf_pages: list[dict[str, Any]] = []
    for url in resort["surfSnowUrls"]:
        ok_surf, raw_surf, s_inner = fetcher.fetch(url)
        if ok_surf:
            s_txt, s_prs, s_tbls, s_lis = parse_html_document(raw_surf)
            s_merged = s_inner if len(s_inner) > len(s_txt) * 0.5 else s_txt
            s_lines = s_inner.splitlines() if s_inner else s_txt.splitlines()
            surf_pages.append(parse_surfsnow(s_merged, s_prs, s_tbls, s_lis, s_lines, resort, today))

    surf = merge_surfsnow_pages(surf_pages, resort)
    off = (
        parse_official(
            "\n".join(official_texts),
            official_pairs,
            official_tables,
            official_list_items,
            official_inner_lines,
            resort,
            today,
        )
        if official_texts
        else None
    )

    print(f"[DEBUG] {resort['id']} off={off}")
    print(f"[DEBUG] {resort['id']} surf={surf}")

    primary_surf_url = resort["surfSnowUrls"][0]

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
            "surfSnowUrl": primary_surf_url,
        }

    chosen_stats = (
        off["courseStats"]
        if (off and off["openCourses"] is not None)
        else (surf["courseStats"] if (surf and surf["openCourses"] is not None) else {"openCourses": None, "partialCourses": 0, "closedCourses": 0, "openNames": [], "method": "none"})
    )
    open_courses: int | None = chosen_stats["openCourses"]
    partial_courses: int = chosen_stats.get("partialCourses", 0)
    closed_courses: int = chosen_stats.get("closedCourses", 0)
    open_names: list[str] = chosen_stats.get("openNames", [])

    # 1. 山頂積雪與 2. 山麓積雪（未分區積雪 > 0 時不重複填入山麓）
    summit_cm = None
    summit_note = "查無資料"
    base_cm = None
    base_note = "未提供"

    if off and off["summitSnowCm"] is not None:
        summit_cm = off["summitSnowCm"]
        summit_note = "官網分區數據"
    if off and off["baseSnowCm"] is not None:
        base_cm = off["baseSnowCm"]
        base_note = "官網分區數據"

    if summit_cm is None and base_cm is None:
        if off and off["singleSnowCm"] is not None:
            summit_cm = off["singleSnowCm"]
            summit_note = "官網（未分區）"
            if off["singleSnowCm"] == 0:
                base_cm = 0
                base_note = "官網（未分區）"
            else:
                base_note = "未分區"
        elif surf and surf["snowDepthCm"] is not None:
            summit_cm = surf["snowDepthCm"]
            summit_note = "SURF&SNOW（未分區）"
            if surf["snowDepthCm"] == 0:
                base_cm = 0
                base_note = "SURF&SNOW（未分區）"
            else:
                base_note = "未分區"

    # 判定營業狀態：0 條開放、全雪道 CLOSED 或積雪 0 cm 且標示尚未開季時不可誤判為營業中
    is_paused = bool((off and off["isPaused"]) or (surf and surf["isPaused"]))
    preseason_flagged = bool((off and off["isPreSeason"]) or (surf and surf["isPreSeason"]))
    is_preseason = bool(
        not is_paused
        and preseason_flagged
        and (open_courses is None or open_courses == 0 or summit_cm == 0)
    )
    if not is_paused and not is_preseason and summit_cm == 0 and closed_courses >= 5 and (open_courses is None or open_courses <= 2):
        is_preseason = True
    if not is_paused and not is_preseason and open_courses == 0 and (closed_courses > 0 or summit_cm == 0):
        if summit_cm == 0 or (off and off["remarks"]):
            is_preseason = True
        else:
            is_paused = True

    if is_paused or is_preseason:
        open_courses = 0
        open_names = []

    if is_paused:
        if summit_cm is None:
            summit_note = "未公開"
        if base_cm is None and base_note == "未提供":
            base_note = "未公開"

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

    # 6. 開放雪道 / 全部雪道與狀態文字
    total_courses = (
        (off and off["totalCourses"])
        or (surf and surf["totalCourses"])
        or resort["totalCourses"]
    )
    if is_paused or is_preseason:
        open_courses = 0

    if is_paused:
        status = "paused"
        status_label = "營業一時休止中" if ((off and off["isPaused"]) or (surf and surf["isPaused"])) else "全雪道未開放／閉鎖中"
        course_text = f"0 / {total_courses} 條雪道（暫停開放）"
    elif is_preseason:
        status = "preseason"
        extra = "；".join(off["remarks"]) if (off and off["remarks"]) else "全雪道未開放／開板準備中"
        status_label = f"尚未開季（{extra}）"
        course_text = f"0 / {total_courses} 條雪道（全雪道 CLOSED）"
    else:
        status = "open"
        status_label = "營業中" if open_courses == total_courses else "部分開放營業中"
        if open_courses is not None:
            partial_suffix = f"（含 {partial_courses} 條部分開放）" if partial_courses > 0 else ""
            course_text = f"{open_courses} / {total_courses} 條雪道開放{partial_suffix}"
        else:
            course_text = f"部分開放（官網未提供確切條數 / {total_courses} 條）"

    notes_parts = []
    if open_names:
        notes_parts.append(f"開放雪道：{'、'.join(open_names)}")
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
        "updatedAt": " ／ ".join(upd_parts) if upd_parts else today.strftime("%Y-%m-%d"),
        "officialUrl": resort["officialUrls"][0],
        "officialHomeUrl": resort["officialUrls"][-1],
        "surfSnowUrl": primary_surf_url,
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
    today = now.date()
    hhmm = now.strftime("%H:%M")
    is_catchup = now.hour > 8 or (now.hour == 8 and now.minute > 35)
    catchup_note = f"原定 08:30，實際於 {hhmm} 補抓" if is_catchup else ""

    with BrowserFetcher() as fetcher:
        resorts_data = [collect_resort(r, prev_map.get(r["id"]), fetcher, today) for r in RESORTS]
        fetcher.render_svg_to_png(root / "icon.svg", root / "apple-touch-icon.png", 512)

    payload = {
        "updatedAtTaipei": now.strftime("%Y-%m-%d %H:%M (UTC+8)"),
        "updatedDate": today.strftime("%Y-%m-%d"),
        "scheduledTime": "08:30",
        "isCatchup": is_catchup,
        "catchupNote": catchup_note,
        "resorts": resorts_data,
    }

    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated {out_path} at {payload['updatedAtTaipei']}")


if __name__ == "__main__":
    main()
