# -*- coding: utf-8 -*-
"""
════════════════════════════════════════════════════════════════════
 IP·AI 뉴스 브리핑 — 임원 보고용 대시보드 (모듈 3)
════════════════════════════════════════════════════════════════════
 조간신문 스타일 지면: 섹션 탭 + 날짜별 기사 목록 + 기사 보기 팝업
 + 팀 스크랩 + 엑셀·PDF 내보내기
 - 탭·기간·검색은 새로고침 없이 바뀌고, 현재 보기는 주소(?view=&cat=)에 남음
 - 기사 팝업은 휴대폰에서 전체 화면으로 열리고, 화면을 왼쪽→오른쪽으로
   쓸거나 브라우저 '뒤로'를 누르면 닫힘
 - 로그인 없음: 보기·스크랩(팀 공용)·내보내기·AI는 누구나
 - 관리(키워드 설정·지금 수집)만 Secrets의 ADMIN_PIN으로 보호
 - 계정·스크랩 데이터: GitHub 저장소 store 브랜치(users.json/scraps.json)
   → main 브랜치가 아니므로 저장해도 앱이 재배포되지 않음
 실행: streamlit run app.py
════════════════════════════════════════════════════════════════════
"""

import base64
import hashlib
import html
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import altair as alt
import pandas as pd
import requests
import streamlit as st

# 회사 PC 등 SSL 검사(사내 보안 프로그램) 환경 대응 — 클라우드에서는 무해
try:
    import truststore

    truststore.inject_into_ssl()
except Exception:
    pass

KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = BASE_DIR / "config" / "keywords.json"
FONT_PATH = BASE_DIR / "fonts" / "NanumGothic-Regular.ttf"

MOIP_CATEGORY = "지재처 보도자료"
DEFAULT_CONFIG = {
    "subscriptions": [
        {"name": "지재처 관련뉴스", "groups": [["지식재산처", "지재처", "특허청"]]},
        {"name": "AI·지식재산", "groups": [["AI", "인공지능"], ["지식재산", "특허", "디자인"]]},
        {"name": "AI 신모델", "groups": [
            ["오픈AI", "앤트로픽", "앤스로픽", "구글", "메타", "xAI", "딥시크", "GPT", "클로드", "제미나이", "그록"],
            ["새 모델", "신모델", "차세대 모델", "모델 출시", "모델 공개", "모델을 공개"],
        ]},
        {"name": "AI 업계", "groups": [["오픈AI", "챗GPT", "앤스로픽", "앤트로픽", "클로드", "제미나이", "엔비디아", "생성형 AI"]]},
    ]
}

MOIP_COLORS = ("#0072B2", "#075985", "#58b0e0")
SUB_COLOR_SETS = [
    ("#E69F00", "#b45309", "#eab308"),
    ("#009E73", "#047857", "#34d399"),
    ("#CC79A7", "#a21caf", "#e879f9"),
    ("#D55E00", "#c2410c", "#fb923c"),
    ("#56B4E9", "#0369a1", "#7dd3fc"),
]

st.set_page_config(
    page_title="IP·AI 뉴스 브리핑",
    page_icon="📰",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ════════════════════════════════════════════════════════════════════
# 공통 헬퍼
# ════════════════════════════════════════════════════════════════════

def get_secret(name: str, default: str = "") -> str:
    try:
        return str(st.secrets.get(name, default))
    except Exception:
        return default


GH_REPO = get_secret("GITHUB_REPO", "UNJUNGSAM/ip-ai-news-brief")


def gh_token() -> str:
    return get_secret("GITHUB_TOKEN")


def gh_headers() -> dict:
    return {"Authorization": f"Bearer {gh_token()}", "Accept": "application/vnd.github+json"}


# ── store 브랜치 읽기/쓰기 (계정·스크랩 영구 저장) ──────────────────

@st.cache_data(ttl=20, show_spinner=False)
def store_read(path: str) -> dict:
    if gh_token():
        try:
            r = requests.get(
                f"https://api.github.com/repos/{GH_REPO}/contents/{path}",
                params={"ref": "store"}, headers=gh_headers(), timeout=10,
            )
            if r.status_code == 200:
                return json.loads(base64.b64decode(r.json()["content"]).decode("utf-8"))
        except Exception:
            pass
        return {}
    # 토큰이 없으면 로컬 파일 폴백 (개발용)
    p = BASE_DIR / f"local_{path}"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def store_write(path: str, obj: dict) -> bool:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    ok = False
    if gh_token():
        try:
            api = f"https://api.github.com/repos/{GH_REPO}/contents/{path}"
            sha = None
            r = requests.get(api, params={"ref": "store"}, headers=gh_headers(), timeout=10)
            if r.status_code == 200:
                sha = r.json().get("sha")
            payload = {
                "message": f"chore: {path} 갱신 (대시보드)",
                "content": base64.b64encode(text.encode()).decode(),
                "branch": "store",
            }
            if sha:
                payload["sha"] = sha
            r2 = requests.put(api, headers=gh_headers(), json=payload, timeout=15)
            ok = r2.status_code in (200, 201)
        except Exception:
            ok = False
    else:
        try:
            (BASE_DIR / f"local_{path}").write_text(text, encoding="utf-8")
            ok = True
        except Exception:
            ok = False
    if ok:
        store_read.clear()
    return ok


# ── 관리자 잠금 (로그인 없음) ───────────────────────────────────────
# 보기·스크랩·내보내기·AI는 로그인 없이 누구나. 키워드 설정·지금 수집만
# Secrets의 ADMIN_PIN 으로 보호(한 세션에 한 번만 입력). PIN 미설정 시 개방.
SCRAP_KEY = "_team"  # 팀 공용 스크랩 저장 키


def admin_pin() -> str:
    return get_secret("ADMIN_PIN", "")


def is_admin() -> bool:
    """PIN이 설정돼 있지 않으면 개방, 설정돼 있으면 세션에서 인증된 경우만"""
    if not admin_pin():
        return True
    return bool(st.session_state.get("admin_ok"))


# ── 구독 키워드 설정 ───────────────────────────────────────────────

@st.cache_data(ttl=60)
def load_config() -> dict:
    try:
        if CONFIG_PATH.exists():
            cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if cfg.get("subscriptions"):
                return cfg
    except Exception:
        pass
    return DEFAULT_CONFIG


def save_config(cfg: dict) -> tuple[bool, str]:
    text = json.dumps(cfg, ensure_ascii=False, indent=2)
    try:
        CONFIG_PATH.parent.mkdir(exist_ok=True)
        CONFIG_PATH.write_text(text, encoding="utf-8")
    except Exception as e:
        return False, f"저장 실패: {e}"
    if not gh_token():
        return True, "임시 저장만 되었습니다. 영구 저장은 관리자가 Secrets에 GITHUB_TOKEN을 등록해야 합니다."
    try:
        api = f"https://api.github.com/repos/{GH_REPO}/contents/config/keywords.json"
        sha = None
        r = requests.get(api, headers=gh_headers(), timeout=15)
        if r.status_code == 200:
            sha = r.json().get("sha")
        payload = {
            "message": "chore: 구독 키워드 설정 변경 (대시보드에서 저장)",
            "content": base64.b64encode(text.encode()).decode(),
        }
        if sha:
            payload["sha"] = sha
        r2 = requests.put(api, headers=gh_headers(), json=payload, timeout=15)
        if r2.status_code in (200, 201):
            return True, "영구 저장 완료 — 다음 수집부터 새 키워드가 적용됩니다."
        return False, f"GitHub 저장 실패 (HTTP {r2.status_code})"
    except Exception as e:
        return False, f"GitHub 저장 실패: {e}"


def trigger_collect() -> tuple[bool, str]:
    """GitHub Actions 수집 워크플로우를 즉시 실행"""
    if not gh_token():
        return False, "관리자가 Secrets에 GITHUB_TOKEN을 등록해야 사용할 수 있습니다."
    try:
        r = requests.post(
            f"https://api.github.com/repos/{GH_REPO}/actions/workflows/daily_update.yml/dispatches",
            headers=gh_headers(), json={"ref": "main"}, timeout=15,
        )
        if r.status_code == 204:
            return True, "수집을 시작했습니다. 2~4분 뒤 자동으로 반영됩니다 (잠시 후 새로고침)."
        return False, f"실행 실패 (HTTP {r.status_code})"
    except Exception as e:
        return False, f"실행 실패: {e}"


config = load_config()
SUBS = config.get("subscriptions", [])
SUB_NAMES = [s.get("name", f"구독{i+1}") for i, s in enumerate(SUBS)]
ALL_CATEGORIES = [MOIP_CATEGORY] + SUB_NAMES

CAT_CHART = {MOIP_CATEGORY: MOIP_COLORS[0]}
CAT_CSS_CLASS = {MOIP_CATEGORY: "c-moip"}
for i, n in enumerate(SUB_NAMES):
    CAT_CHART[n] = SUB_COLOR_SETS[i % len(SUB_COLOR_SETS)][0]
    CAT_CSS_CLASS[n] = f"c-sub{i % len(SUB_COLOR_SETS)}"

# ════════════════════════════════════════════════════════════════════
# CSS — 조간신문 지면(종이·먹색) 위에 섹션 탭과 구분선 목록
#  · 색·글꼴은 아래 :root 변수(토큰)만 고치면 전체에 반영됩니다
#  · Streamlit 기본 색(버튼·입력창)은 .streamlit/config.toml 의 [theme] 과 짝을 이룹니다
# ════════════════════════════════════════════════════════════════════

sub_css_light = "\n".join(f".c-sub{i} {{ color: {c[1]}; }}" for i, c in enumerate(SUB_COLOR_SETS))
sub_css_dark = "\n".join(f"  .c-sub{i} {{ color: {c[2]}; }}" for i, c in enumerate(SUB_COLOR_SETS))

APP_CSS = """
@import url('https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css');
@import url('https://fonts.googleapis.com/css2?family=Noto+Serif+KR:wght@600;700;900&display=swap');

:root {
    --font-body: 'Pretendard Variable', Pretendard, -apple-system, 'Apple SD Gothic Neo', 'Malgun Gothic', sans-serif;
    --font-display: 'Noto Serif KR', 'AppleMyungjo', 'Batang', serif;
    --reader-size: 17px;
    --paper: #f6f3ec; --surface: #fffdf8; --sunken: #ece8de;
    --ink: #16181d; --ink-2: #454b55; --ink-3: #676d78;
    --rule: #16181d; --hair: #dad5c8;
    --accent: #a3182f; --accent-soft: #f6e9e6;
    --dim: rgba(22, 24, 29, .48);
    --sheet-shadow: 0 2px 6px rgba(22,24,29,.10), 0 18px 48px rgba(22,24,29,.22);
    --ease-out: cubic-bezier(.16, 1, .3, 1);
}
.c-moip { color: #075985; }
__SUB_LIGHT__
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #131519; --surface: #1b1e24; --sunken: #23272e;
    --ink: #eceef2; --ink-2: #bcc2cc; --ink-3: #9299a5;
    --rule: #eceef2; --hair: #2e333c;
    --accent: #f08a96; --accent-soft: #33212a;
    --dim: rgba(0, 0, 0, .6);
    --sheet-shadow: 0 2px 6px rgba(0,0,0,.4), 0 18px 48px rgba(0,0,0,.55);
  }
  .c-moip { color: #58b0e0; }
__SUB_DARK__
}

/* ── 바탕 ───────────────────────────────────────────── */
.stApp { background: var(--paper); }
html, body, .stApp, .stApp button, .stApp input, .stApp textarea { font-family: var(--font-body); }
header[data-testid="stHeader"], #MainMenu, footer { display: none !important; }
[data-testid="stMainBlockContainer"] { max-width: 880px; padding: 1rem 1.25rem 3.5rem; }
[data-testid="stMain"] { scroll-padding-top: 4rem; }
::selection { background: color-mix(in srgb, var(--accent) 24%, transparent); }
.stApp :focus-visible:not(input):not(textarea) { outline: 2px solid var(--ink); outline-offset: 2px; border-radius: 4px; }
[data-testid="stHeaderActionElements"] { display: none !important; }
.stApp a { text-underline-offset: 3px; }
/* 스크립트 주입용 요소는 자리를 차지하지 않게 */
.st-key-ipai_js { display: none !important; }
[data-testid="stLayoutWrapper"]:has(> .st-key-ipai_js) { display: none !important; }

/* ── 제호(마스트헤드) ────────────────────────────────── */
.masthead { text-align: center; padding: .15rem 0 0; }
.masthead h1 { font-family: var(--font-display); font-weight: 900; font-size: 2.05rem; letter-spacing: -.01em;
    color: var(--ink); margin: 0; padding: 0 0 .55rem; line-height: 1.2; }
.masthead .dateline { display: flex; justify-content: space-between; gap: 1rem; align-items: baseline;
    border-top: 1px solid var(--rule); padding: .42rem .1rem .1rem; font-size: .8rem; color: var(--ink-2);
    font-variant-numeric: tabular-nums; }
.masthead .dateline b { color: var(--ink); font-weight: 700; }

/* ── 섹션 탭 (스크롤해도 위에 붙어 있음) ─────────────── */
[data-testid="stLayoutWrapper"]:has(> .st-key-secbar) {
    position: sticky; top: 0; z-index: 60; background: var(--paper);
    border-top: 3px solid var(--rule); border-bottom: 1px solid var(--rule);
}
.st-key-secbar [data-testid="stWidgetLabel"] { display: none; }
.st-key-secbar [data-testid="stElementContainer"], .st-key-secbar [data-testid="stButtonGroup"] { width: 100% !important; }
.st-key-secbar [role="radiogroup"] { display: flex; flex-wrap: nowrap !important; gap: 0 !important;
    overflow-x: auto; scrollbar-width: none; -webkit-overflow-scrolling: touch; overscroll-behavior-x: contain; }
.st-key-secbar [role="radiogroup"]::-webkit-scrollbar { display: none; }
.st-key-secbar button[role="radio"] {
    flex: 0 0 auto; border: 0 !important; border-radius: 0 !important; background: transparent !important;
    box-shadow: none !important; min-height: 46px; padding: 0 .68rem !important; margin: 0 !important;
    color: var(--ink-2) !important; border-bottom: 3px solid transparent !important; transition: color .15s;
}
.st-key-secbar button[role="radio"] p { font-size: .93rem; font-weight: 600; white-space: nowrap; }
.st-key-secbar button[role="radio"] p span { font-size: .74rem; font-weight: 500; color: var(--ink-3) !important;
    margin-left: .1rem; font-variant-numeric: tabular-nums; }
.st-key-secbar button[role="radio"]:first-child { padding-left: .15rem !important; }
.st-key-secbar button[role="radio"]:hover { color: var(--ink) !important; }
.st-key-secbar button[role="radio"][aria-checked="true"] { color: var(--ink) !important; border-bottom-color: var(--ink) !important; }
.st-key-secbar button[role="radio"][aria-checked="true"] p { font-weight: 800; }

/* ── 도구줄: 기간 · 검색 · 출처 · 내보내기 · 설정 ───── */
.st-key-toolbar { gap: .5rem !important; align-items: center; padding-top: .35rem; }
.st-key-toolbar [data-testid="stWidgetLabel"] { display: none; }
.st-key-toolbar > [data-testid="stElementContainer"] { width: auto !important; }
.st-key-toolbar .st-key-w_q { flex: 1 1 180px; min-width: 150px; }
.st-key-toolbar .st-key-w_src { flex: 0 1 190px; min-width: 130px; }
.st-key-toolbar .st-key-w_period { flex: 0 0 auto; }
.st-key-toolbar button[role="radio"] { min-height: 40px; }
.st-key-toolbar button[role="radio"] p { font-size: .86rem; font-weight: 600; white-space: nowrap; }
.st-key-btn_export button, .st-key-btn_settings button {
    width: 40px; min-width: 40px; height: 40px; padding: 0 !important; border-radius: 10px !important;
    border: 1px solid var(--hair) !important; background: transparent !important; color: var(--ink-2) !important;
}
.st-key-btn_export button:hover, .st-key-btn_settings button:hover { color: var(--ink) !important; border-color: var(--ink-3) !important; }
.st-key-btn_export button [data-testid="stMarkdownContainer"],
.st-key-btn_settings button [data-testid="stMarkdownContainer"] { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
.stApp [data-baseweb="input"], .stApp [data-baseweb="select"] > div { border-radius: 10px !important; }

/* ── 목록 머리말 · 날짜 구분 ─────────────────────────── */
.list-head { display: flex; justify-content: space-between; align-items: baseline; gap: .8rem; flex-wrap: wrap;
    padding: .35rem 0 0; font-size: .84rem; color: var(--ink-2); }
.list-head b { color: var(--ink); font-weight: 700; }
.day-head { display: flex; align-items: baseline; gap: .55rem; padding: 1.5rem 0 .5rem;
    border-bottom: 1px solid var(--rule); font-size: .86rem; color: var(--ink-2); font-variant-numeric: tabular-nums; }
.day-head b { font-weight: 800; color: var(--ink); font-size: .95rem; }
.day-head.is-today b { color: var(--accent); }
.day-head .n { margin-left: auto; color: var(--ink-3); font-size: .78rem; }
.st-key-feed > [data-testid="stElementContainer"]:first-child .day-head { padding-top: .4rem; }

/* ── 기사 목록: 구분선으로 나눈 한 줄 흐름 ───────────── */
.st-key-feed { gap: 0 !important; }
.st-key-feed [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
div[class*="st-key-card_"] { position: relative; gap: 0 !important; border-bottom: 1px solid var(--hair); padding: .95rem 0 1.05rem; }
.item-meta { display: flex; align-items: center; gap: .4rem; flex-wrap: wrap; font-size: .79rem; color: var(--ink-3);
    padding-right: 2.9rem; line-height: 1.4; }
.item-cat { font-weight: 700; }
.item-title { font-family: var(--font-display); font-weight: 700; font-size: 1.13rem; line-height: 1.44; color: var(--ink);
    margin-top: .28rem; padding-right: 2.6rem; word-break: keep-all; overflow-wrap: anywhere; text-wrap: pretty; }
.item.is-read .item-title { color: var(--ink-3); font-weight: 600; }
.item-sum { margin-top: .34rem; font-size: .9rem; line-height: 1.58; color: var(--ink-2); word-break: keep-all; overflow-wrap: anywhere;
    display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
@media (hover: hover) {   /* 마우스가 있는 기기에서만 (터치 화면은 누른 흔적이 남지 않게) */
    div[class*="st-key-card_"]:hover .item-title { text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 4px; }
    div[class*="st-key-scrap_"] button:hover { color: var(--ink) !important; background: var(--sunken) !important; }
    .st-key-dlg_ai button:hover { background: var(--ink) !important; color: var(--surface) !important; }
}
div[class*="st-key-card_"]:has(div[class*="st-key-open_"] button:focus-visible) { outline: 2px solid var(--ink); outline-offset: 2px; border-radius: 4px; }
/* 줄 전체를 덮는 투명 '기사 열기' 버튼 */
div[class*="st-key-open_"] { position: absolute !important; inset: 0 !important; z-index: 1;
    width: 100% !important; height: 100% !important; min-width: 0 !important; max-width: none !important; }
div[class*="st-key-open_"] > div, div[class*="st-key-open_"] [data-testid="stButton"] { width: 100% !important; height: 100% !important; }
div[class*="st-key-open_"] button { display: block; width: 100% !important; height: 100% !important; min-width: 0 !important;
    opacity: 0 !important; cursor: pointer; border: none !important; padding: 0 !important; min-height: 0 !important; }
/* 오른쪽 위 책갈피(스크랩) 버튼 */
div[class*="st-key-scrap_"], div[class*="st-key-scrapon_"] { position: absolute !important; top: .4rem; right: -.45rem; z-index: 2; width: auto !important; }
div[class*="st-key-scrap_"] button, div[class*="st-key-scrapon_"] button {
    width: 44px; min-width: 44px; height: 44px; padding: 0 !important; border: 0 !important; border-radius: 50% !important;
    background: transparent !important; color: var(--ink-3) !important; }
div[class*="st-key-scrap_"] button [data-testid="stIconMaterial"],
div[class*="st-key-scrapon_"] button [data-testid="stIconMaterial"] { font-size: 1.3rem; }
div[class*="st-key-scrapon_"] button { color: var(--accent) !important; }
div[class*="st-key-scrapon_"] button [data-testid="stIconMaterial"] { font-variation-settings: 'FILL' 1; }
div[class*="st-key-scrap_"] button [data-testid="stMarkdownContainer"],
div[class*="st-key-scrapon_"] button [data-testid="stMarkdownContainer"] { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }

.empty { text-align: center; padding: 3rem 1rem 1rem; color: var(--ink-2); }
.empty b { display: block; font-family: var(--font-display); font-size: 1.15rem; color: var(--ink); margin-bottom: .45rem; }
.empty p { font-size: .92rem; line-height: 1.6; margin: 0 auto; max-width: 30rem; word-break: keep-all; }
.st-key-more button, .st-key-empty_act button { border-radius: 10px !important; min-height: 46px; font-weight: 700; }
.st-key-more { padding-top: 1.1rem; }
.colophon { text-align: center; color: var(--ink-3); font-size: .78rem; line-height: 1.7; padding: 2rem 0 .4rem; }

/* ── 팝업 공통 (기사 · 내보내기 · 설정) ──────────────── */
[data-testid="stDialog"] { background: var(--dim) !important; animation: ipaiDim .22s ease-out; overscroll-behavior: contain; }
[data-testid="stDialog"] > div { background: var(--surface) !important; box-shadow: var(--sheet-shadow);
    animation: ipaiRise .28s var(--ease-out); touch-action: pan-y; }
[data-testid="stDialog"] button[aria-label="Close"] { width: 40px; height: 40px; top: 12px; right: 12px; border-radius: 50%; color: var(--ink-2); }
[data-testid="stDialog"] button[aria-label="Close"]:hover { background: var(--sunken); color: var(--ink); }
[data-testid="stDialog"] button[aria-label="Close"] svg { width: 14px; height: 14px; }
@keyframes ipaiDim { from { opacity: 0; } to { opacity: 1; } }
@keyframes ipaiRise { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
@keyframes ipaiPage { from { transform: translateX(100%); } to { transform: none; } }

/* ── 기사 보기 ───────────────────────────────────────── */
[data-testid="stDialog"]:has(.reader-bar) > div { max-width: 760px; margin-left: auto; margin-right: auto; overflow: visible; }
[data-testid="stDialog"]:has(.reader-bar) h2 { display: none; }
[data-testid="stDialog"]:has(.reader-bar) section > div { padding-top: 0; }
/* 위쪽 줄(목록으로 · 글자 크기)은 본문을 내려도 붙어 있음 */
[data-testid="stElementContainer"]:has(.reader-bar) { position: sticky; top: 0; z-index: 6; background: var(--surface);
    border-bottom: 1px solid var(--hair); margin: 0 -1.5rem; padding: .7rem 1.5rem .6rem;
    width: calc(100% + 3rem) !important; max-width: none !important; }
[data-testid="stElementContainer"]:has(.reader-bar) [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
[data-testid="stDialog"]:has(.reader-bar) button[aria-label="Close"] { z-index: 7; top: 11px; }
.reader-bar { display: flex; align-items: center; justify-content: flex-end; gap: .3rem; min-height: 40px; padding-right: 2.6rem; }
/* 넓은 화면: 창 높이에 맞춘 상자 안에서 본문만 스크롤 (아래 실행 줄은 상자 바닥에 고정) */
@media (min-width: 641px) {
    [data-testid="stDialog"]:has(.reader-bar) > div { max-height: calc(100vh - 64px); max-height: calc(100dvh - 64px); display: flex; flex-direction: column; overflow: clip; }
    [data-testid="stDialog"]:has(.reader-bar) section { flex: 1 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; }
}
.reader-bar button { font: inherit; color: var(--ink-2); background: transparent; border: 1px solid var(--hair);
    border-radius: 10px; height: 38px; min-width: 42px; padding: 0 .6rem; cursor: pointer; }
.reader-bar button:hover { color: var(--ink); border-color: var(--ink-3); }
.reader-bar .rb-back { display: none; margin-right: auto; border-color: transparent; font-weight: 700; font-size: .95rem;
    color: var(--ink); padding: 0 .7rem 0 .3rem; align-items: center; gap: .15rem; }
.reader-bar .rb-back svg { width: 20px; height: 20px; }
.reader-bar .rb-fs-s { font-size: .8rem; } .reader-bar .rb-fs-l { font-size: 1.08rem; font-weight: 700; }
.reader-meta { display: flex; align-items: center; gap: .45rem; flex-wrap: wrap; font-size: .84rem; color: var(--ink-3); margin: .5rem 0 .45rem; }
.reader-meta .item-cat { font-size: .84rem; }
.stApp h3.reader-title, [data-testid="stDialog"] h3.reader-title { font-family: var(--font-display) !important; font-size: 1.55rem !important;
    font-weight: 800 !important; color: var(--ink); line-height: 1.4 !important; letter-spacing: -.005em;
    margin: 0 0 1rem; padding: 0 !important; word-break: keep-all; overflow-wrap: anywhere; text-wrap: balance; }
.reader-summary { border-top: 2px solid var(--ink); border-bottom: 1px solid var(--hair); padding: .8rem 0 .9rem; margin: .2rem 0 1.1rem;
    font-size: calc(var(--reader-size) * .94); color: var(--ink); line-height: 1.7; word-break: keep-all; }
.reader-summary b { display: block; font-size: .78rem; font-weight: 800; color: var(--accent); margin-bottom: .3rem; }
.reader-body { max-width: 38em; }
.reader-body p { font-size: var(--reader-size); color: var(--ink); line-height: 1.82; margin: 0 0 1em; word-break: keep-all; overflow-wrap: anywhere; }
.reader-body p.muted { color: var(--ink-3); }
.reader-tags { display: flex; gap: .35rem; flex-wrap: wrap; margin: .4rem 0 .2rem; }
.reader-tags span { font-size: .78rem; color: var(--ink-2); border: 1px solid var(--hair); border-radius: 999px; padding: .16rem .62rem; }
.st-key-dlg_ai button { border: 1px solid var(--ink) !important; color: var(--ink) !important; background: transparent !important;
    font-weight: 700 !important; border-radius: 10px !important; min-height: 42px; }
/* 아래에 붙어 있는 실행 줄: 스크랩 · 원문 열기 */
[data-testid="stLayoutWrapper"]:has(> .st-key-dlg_actions) { position: sticky; bottom: 0; z-index: 5; background: var(--surface);
    border-top: 1px solid var(--hair); margin: .6rem -1.5rem -1.5rem; padding: .7rem 1.5rem calc(.7rem + env(safe-area-inset-bottom));
    width: calc(100% + 3rem) !important; max-width: none !important; border-radius: 0 0 16px 16px; }
.st-key-dlg_actions { gap: .6rem !important; }
.st-key-dlg_actions > [data-testid="stElementContainer"] { flex: 1 1 0; width: auto !important; }
.st-key-dlg_actions button, .st-key-dlg_actions a { width: 100%; min-height: 46px; border-radius: 10px !important; font-weight: 700 !important; }
.st-key-dlg_actions a[data-testid="stBaseLinkButton-primary"], .st-key-dlg_actions a[kind="primary"] {
    background: var(--ink) !important; border-color: var(--ink) !important; color: var(--paper) !important; }
.st-key-dlg_actions a[kind="primary"] p { color: var(--paper) !important; }

.section-label { font-size: .95rem; font-weight: 800; color: var(--ink); margin: 1.4rem 0 .5rem; padding-bottom: .4rem; border-bottom: 1px solid var(--rule); }
[data-testid="stDialog"] h5 { font-size: 1rem; font-weight: 800; color: var(--ink); }

/* ── 휴대폰: 기사 보기는 전체 화면 한 장, 오른쪽에서 밀려 들어옴 ── */
@media (max-width: 640px) {
    [data-testid="stMainBlockContainer"] { padding: .75rem 1rem 3rem; }
    .masthead h1 { font-size: 1.62rem; padding-bottom: .45rem; }
    .masthead .dateline { font-size: .76rem; }
    [data-testid="stLayoutWrapper"]:has(> .st-key-secbar) { margin: 0 -1rem; padding: 0 1rem;
        width: calc(100% + 2rem) !important; max-width: none !important; }
    /* 도구줄 2줄: [기간 · · · 내보내기 설정] / [검색 | 출처] */
    .st-key-toolbar .st-key-w_period { order: 1; margin-right: auto; }
    .st-key-toolbar .st-key-btn_export { order: 2; }
    .st-key-toolbar .st-key-btn_settings { order: 3; }
    .st-key-toolbar .st-key-w_q { order: 4; flex: 1 1 52%; min-width: 0; }
    .st-key-toolbar .st-key-w_src { order: 5; flex: 1 1 36%; min-width: 0; }
    .st-key-toolbar button[role="radio"] { min-height: 44px; }
    .st-key-btn_export button, .st-key-btn_settings button { width: 44px; min-width: 44px; height: 44px; }
    /* 아이폰은 16px 미만 입력창에 초점이 가면 화면을 확대하므로 16px로 고정 */
    .stApp input, .stApp textarea, .stApp [data-baseweb="select"] { font-size: 16px !important; }
    .item-title { font-size: 1.08rem; }
    .item-sum { font-size: .89rem; }

    [data-testid="stDialog"] { padding: 0 !important; }
    [data-testid="stDialog"] > div { margin: 0 !important; border-radius: 0 !important; width: 100% !important; max-width: none !important;
        min-height: 100vh; min-height: 100dvh; box-shadow: none; animation: ipaiPage .3s var(--ease-out); overflow: visible; }
    [data-testid="stDialog"] section > div { padding-left: 1.15rem; padding-right: 1.15rem; }
    [data-testid="stDialog"]:has(.reader-bar) button[aria-label="Close"] { display: none; }
    [data-testid="stDialog"]:has(.reader-bar) section > div { padding-top: 0; }
    [data-testid="stElementContainer"]:has(.reader-bar) {
        margin: 0 -1.15rem; padding: calc(.3rem + env(safe-area-inset-top)) .6rem .3rem;
        width: calc(100% + 2.3rem) !important; }
    .reader-bar { padding-right: 0; min-height: 44px; }
    .reader-bar .rb-back { display: inline-flex; height: 44px; }
    .reader-bar button { height: 44px; min-width: 44px; }
    .stApp h3.reader-title, [data-testid="stDialog"] h3.reader-title { font-size: 1.38rem !important; }
    [data-testid="stLayoutWrapper"]:has(> .st-key-dlg_actions) { margin: .6rem -1.15rem -1.5rem; padding-left: 1.15rem; padding-right: 1.15rem;
        width: calc(100% + 2.3rem) !important; border-radius: 0; }
}
@media (prefers-reduced-motion: reduce) {
    [data-testid="stDialog"], [data-testid="stDialog"] > div { animation: none !important; }
}
""".replace("__SUB_LIGHT__", sub_css_light).replace("__SUB_DARK__", sub_css_dark)

st.html(f"<style>{APP_CSS}</style>")

# ════════════════════════════════════════════════════════════════════
# 화면 동작 스크립트 — 팝업 닫기 제스처 · 뒤로가기 · 글자 크기
#  1) 팝업이 떠 있을 때 화면을 왼쪽→오른쪽으로 쓸면 팝업이 손가락을 따라 밀려 닫힘
#     (화면 맨 왼쪽 끝에서 시작한 쓸기는 사파리 자체 '뒤로' 동작 대신 이 동작이 받음)
#  2) 팝업이 열릴 때 방문 기록을 한 칸 쌓아 둠 → 브라우저/안드로이드 '뒤로'가 팝업만 닫음
#  3) 기사 글자 크기(가- / 가+)는 기기에 저장되어 다음에도 유지
# ════════════════════════════════════════════════════════════════════
APP_JS = r"""
(function () {
  var W = window, D = document;
  if (W.__ipaiNav) return;
  W.__ipaiNav = true;

  /* ── 글자 크기 ── */
  var LS = 'ipai.readerSize', size = 17;
  try { var s0 = parseInt(W.localStorage.getItem(LS), 10); if (s0 >= 14 && s0 <= 26) size = s0; } catch (e) {}
  function applySize() { D.documentElement.style.setProperty('--reader-size', size + 'px'); }
  applySize();

  function dlg() { return D.querySelector('[data-testid="stDialog"]'); }
  function reduced() { return W.matchMedia && W.matchMedia('(prefers-reduced-motion: reduce)').matches; }
  function isPhone() { return W.innerWidth <= 640; }

  var closing = false;
  function clickClose() {
    var d = dlg(); if (!d) return;
    var b = d.querySelector('button[aria-label="Close"]') || d.querySelector('button[aria-label="Dismiss"]');
    if (b) b.click();
    else D.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  }
  function resetPanel(d) {
    if (!d || !d.firstElementChild) return;
    var p = d.firstElementChild;
    p.style.transition = ''; p.style.transform = ''; p.style.willChange = '';
    d.style.transition = ''; d.style.backgroundColor = '';
  }
  /* 팝업 닫기: 휴대폰에서는 오른쪽으로 밀려 나간 뒤 닫힘 */
  function dismiss(animate) {
    var d = dlg(); if (!d || closing) return;
    var p = d.firstElementChild;
    if (!animate || !p || reduced()) { clickClose(); return; }
    closing = true;
    p.style.transition = 'transform .22s cubic-bezier(.3,0,.25,1)';
    p.style.transform = 'translate3d(100%,0,0)';
    d.style.transition = 'background-color .22s linear';
    d.style.backgroundColor = 'transparent';
    W.setTimeout(clickClose, 200);
    /* 닫히지 않았으면(예외 상황) 원래 자리로 */
    W.setTimeout(function () { closing = false; var d2 = dlg(); if (d2 === d) resetPanel(d2); }, 1500);
  }

  /* ── 팝업 안 HTML 버튼(목록으로 · 글자 크기) ── */
  D.addEventListener('click', function (e) {
    var t = e.target && e.target.closest ? e.target.closest('[data-ipai]') : null;
    if (!t) return;
    var a = t.getAttribute('data-ipai');
    if (a === 'back') { e.preventDefault(); dismiss(isPhone()); }
    else if (a === 'font-dec' || a === 'font-inc') {
      e.preventDefault();
      size = Math.max(14, Math.min(26, size + (a === 'font-inc' ? 1 : -1)));
      applySize();
      try { W.localStorage.setItem(LS, String(size)); } catch (err) {}
    }
  });

  /* ── 뒤로가기로 팝업 닫기 ── */
  var pushed = false, expectPop = false, closeTimer = null;
  function sync() {
    var d = dlg();
    if (d) {
      if (closeTimer) { W.clearTimeout(closeTimer); closeTimer = null; }
      if (!pushed && !expectPop) {
        try { W.history.pushState({ ipaiDialog: 1 }, '', W.location.href); pushed = true; } catch (e) {}
      }
    } else {
      closing = false;
      if (pushed && !expectPop && !closeTimer) {
        /* 팝업이 잠깐 다시 그려지는 경우(스크랩 등)를 위해 조금 기다렸다가 기록을 되돌림 */
        closeTimer = W.setTimeout(function () {
          closeTimer = null;
          if (!dlg() && pushed) {
            expectPop = true;
            W.history.back();
            W.setTimeout(function () { if (expectPop) { expectPop = false; pushed = false; } }, 1200);
          }
        }, 250);
      }
    }
  }
  W.addEventListener('popstate', function (e) {
    if (expectPop) {            /* 우리가 되돌린 기록 — Streamlit이 다시 그리지 않게 여기서 멈춤 */
      expectPop = false; pushed = false;
      e.stopImmediatePropagation();
      W.setTimeout(sync, 0);
      return;
    }
    if (pushed) {               /* 사용자가 '뒤로'를 누름 → 팝업만 닫음 */
      pushed = false;
      e.stopImmediatePropagation();
      if (dlg()) clickClose();
    }
  }, true);
  new MutationObserver(sync).observe(D.body, { childList: true });
  sync();

  /* ── 왼쪽→오른쪽 쓸어서 닫기 ── */
  var EDGE = 24, g = null;
  function blocked(el) {
    return !!(el && el.closest && el.closest(
      'input, textarea, select, canvas, [role="slider"], [data-testid="stSlider"], ' +
      '[data-testid="stDataFrame"], [data-testid="stDataFrameResizable"], [data-baseweb="select"], [role="radiogroup"]'));
  }
  function scrollsSideways(el, stop) {
    for (; el && el !== stop && el.nodeType === 1; el = el.parentElement) {
      if (el.scrollWidth > el.clientWidth + 4 && el.scrollLeft > 0) {
        var ox = W.getComputedStyle(el).overflowX;
        if (ox === 'auto' || ox === 'scroll') return true;
      }
    }
    return false;
  }
  D.addEventListener('touchstart', function (e) {
    g = null;
    var d = dlg();
    if (!d || closing || !e.touches || e.touches.length !== 1) return;
    var t = e.touches[0], edge = t.clientX <= EDGE;
    if (!edge && (blocked(e.target) || scrollsSideways(e.target, d))) return;
    if (!d.firstElementChild) return;
    g = { x: t.clientX, y: t.clientY, edge: edge, mode: null, dx: 0, d: d, p: d.firstElementChild, px: t.clientX, pt: e.timeStamp, v: 0 };
    /* 화면 맨 끝에서 시작하면 사파리의 '이전 페이지로' 쓸기가 먼저 반응하므로 막아 둠 */
    if (edge && e.cancelable) e.preventDefault();
  }, { passive: false, capture: true });

  D.addEventListener('touchmove', function (e) {
    if (!g || !e.touches || !e.touches.length) return;
    var t = e.touches[0], dx = t.clientX - g.x, dy = t.clientY - g.y;
    if (!g.mode) {
      if (g.edge) { if (dx > 6) g.mode = 'swipe'; }
      else if (dx > 12 && Math.abs(dx) > Math.abs(dy) * 1.7) g.mode = 'swipe';
      else if (Math.abs(dy) > 12 || dx < -12) { g = null; return; }
      if (g.mode === 'swipe') { g.p.style.transition = 'none'; g.p.style.willChange = 'transform'; g.d.style.transition = 'none'; }
    }
    if (g.mode === 'swipe') {
      if (e.cancelable) e.preventDefault();
      g.dx = Math.max(0, dx);
      var dt = e.timeStamp - g.pt;
      if (dt > 0) { g.v = 0.6 * g.v + 0.4 * ((t.clientX - g.px) / dt); g.px = t.clientX; g.pt = e.timeStamp; }
      g.p.style.transform = 'translate3d(' + g.dx + 'px,0,0)';
      /* 밀수록 뒤 배경이 서서히 드러남 */
      var k = 1 - Math.min(1, g.dx / (W.innerWidth || 390));
      g.d.style.backgroundColor = 'rgba(18,20,24,' + (0.5 * k).toFixed(3) + ')';
    }
  }, { passive: false, capture: true });

  function finish(cancelled) {
    if (!g) return;
    var s = g; g = null;
    if (s.mode !== 'swipe') return;
    var w = W.innerWidth || 390;
    var go = !cancelled && (s.dx > Math.min(150, w * 0.32) || (s.v > 0.45 && s.dx > 40));
    if (go) {
      closing = true;
      var ms = reduced() ? 0 : 200;
      s.p.style.transition = 'transform ' + ms + 'ms cubic-bezier(.2,.6,.3,1)';
      s.p.style.transform = 'translate3d(100%,0,0)';
      s.d.style.transition = 'background-color ' + ms + 'ms linear';
      s.d.style.backgroundColor = 'transparent';
      W.setTimeout(clickClose, Math.max(0, ms - 20));
      W.setTimeout(function () { closing = false; if (dlg() === s.d) resetPanel(s.d); }, 1500);
    } else {
      s.p.style.transition = 'transform .24s cubic-bezier(.16,1,.3,1)';
      s.p.style.transform = 'translate3d(0,0,0)';
      W.setTimeout(function () { if (!g && !closing) resetPanel(s.d); }, 260);
    }
  }
  D.addEventListener('touchend', function () { finish(false); }, { passive: true, capture: true });
  D.addEventListener('touchcancel', function () { finish(true); }, { passive: true, capture: true });
})();
"""

with st.container(key="ipai_js"):
    st.html(f"<script>{APP_JS}</script>", unsafe_allow_javascript=True)

# ════════════════════════════════════════════════════════════════════
# 데이터 로드
# ════════════════════════════════════════════════════════════════════

@st.cache_data(ttl=600, show_spinner="뉴스 데이터를 불러오는 중...")
def load_news() -> pd.DataFrame:
    rows = []
    if DATA_DIR.exists():
        for f in sorted(DATA_DIR.glob("news_*.json")):
            try:
                for item in json.loads(f.read_text(encoding="utf-8")):
                    rows.append({
                        "title": item.get("title", ""),
                        "link": item.get("link", ""),
                        "category": item.get("category", "기타"),
                        "date": item.get("date", ""),
                        "summary": item.get("summary", ""),
                        "content": item.get("content", ""),
                        "source": item.get("source", "-"),
                        "keywords": item.get("keywords", []),
                    })
            except Exception:
                continue
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.drop_duplicates(subset=["link"]).drop_duplicates(subset=["title"])
    df["id"] = df["link"].map(lambda x: hashlib.md5(str(x).encode()).hexdigest()[:10])
    df["date_dt"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date_dt"])
    cat_order = {c: i for i, c in enumerate(ALL_CATEGORIES)}
    df["_rank"] = df["category"].map(cat_order).fillna(99)
    df = df.sort_values(["date_dt", "_rank"], ascending=[False, True]).drop(columns="_rank")
    return df.reset_index(drop=True)


df = load_news()
today = datetime.now(KST).date()


def human_date(d) -> str:
    dd = d.date() if hasattr(d, "date") else d
    if dd == today:
        return "오늘"
    if dd == today - timedelta(days=1):
        return "어제"
    return f"{dd.month}.{dd.day}" if dd.year == today.year else f"{dd.year}.{dd.month}.{dd.day}"


# ════════════════════════════════════════════════════════════════════
# 스크랩
# ════════════════════════════════════════════════════════════════════

def load_scraps() -> dict:
    return store_read("scraps.json")


def team_scrap_list() -> list[dict]:
    return load_scraps().get(SCRAP_KEY, [])


def toggle_scrap(row) -> bool:
    """팀 공용 스크랩 토글 (로그인 불필요)"""
    scraps = dict(load_scraps())
    lst = list(scraps.get(SCRAP_KEY, []))
    ids = {x.get("id") for x in lst}
    if row["id"] in ids:
        lst = [x for x in lst if x.get("id") != row["id"]]
    else:
        lst.insert(0, {
            "id": row["id"], "title": row["title"], "link": row["link"],
            "category": row["category"], "date": str(row["date"]),
            "source": str(row["source"]), "summary": row["summary"],
            "keywords": list(row["keywords"]),
            "scrapped_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        })
    scraps[SCRAP_KEY] = lst
    return store_write("scraps.json", scraps)


def is_broken_link(link: str) -> bool:
    """열리지 않는(깨진) 링크인지 판정"""
    link = str(link or "")
    if not link:
        return True
    if "news.google.com/rss/articles" in link:      # 미복원 구글 중계링크
        return True
    if "image_popup" in link or "/tools/" in link:  # 이미지 팝업 등 오추출 링크
        return True
    if re.search(r"\?[A-Za-z_]+=?$", link):          # ?param / ?param= 로 끝(값 잘림)
        return True
    return False


def fallback_search(title: str, source: str = "") -> str:
    """원문을 못 찾은 기사용 검색 링크 — 제목+언론사로 일반 구글 검색
    (제목만으로는 안 뜨는 경우가 많아 언론사명을 함께 넣어 정확도를 높임)"""
    q = f'"{title}" {source}'.strip()
    return f"https://www.google.com/search?q={quote(q)}"


def display_link(link: str, title: str, source: str = "") -> str:
    """깨진 링크는 제목+언론사 구글 검색으로 대체 (항상 열리고 원문을 잘 찾음)"""
    if is_broken_link(link):
        return fallback_search(title, source)
    return str(link)


# ════════════════════════════════════════════════════════════════════
# 화면 상태 (섹션 · 기간 · 출처 · 검색) + 주소(URL) 동기화
#  · 탭·기간을 바꿔도 페이지를 새로 불러오지 않고 목록만 바뀝니다
#  · 주소에는 ?view=today&cat=AI 업계 처럼 현재 보기가 남아, 브라우저 '뒤로'가
#    직전 보기로 돌아가고 링크를 공유하면 같은 화면이 열립니다
# ════════════════════════════════════════════════════════════════════

SEC_ALL, SEC_SCRAP, SEC_TREND = "__all__", "__scrap__", "__trend__"
SECTIONS = [SEC_ALL] + ALL_CATEGORIES + [SEC_SCRAP, SEC_TREND]
PERIODS = {"today": "오늘", "week": "최근 7일", "all": "전체"}
SRC_ALL = "__all__"
PAGE_SIZE = 30   # 한 번에 보여 줄 기사 수 ([더 보기]로 이어서 불러옴)

ss = st.session_state
ss.setdefault("sec", SEC_ALL)
ss.setdefault("period", "week")
ss.setdefault("src", SRC_ALL)
ss.setdefault("q", "")
ss.setdefault("read_ids", set())   # 이번 접속에서 이미 열어 본 기사


def _url_state() -> dict:
    qp = st.query_params
    return {k: qp.get(k) for k in ("view", "cat", "src") if qp.get(k)}


def _state_as_url() -> dict:
    out = {}
    if ss.sec == SEC_TREND:
        out["view"] = "trend"
    elif ss.period != "week":
        out["view"] = ss.period
    if ss.sec in ALL_CATEGORIES or ss.sec == SEC_SCRAP:
        out["cat"] = ss.sec
    if ss.src != SRC_ALL:
        out["src"] = ss.src
    return out


# 주소가 바뀌어 들어온 경우(첫 접속 · 뒤로/앞으로 가기 · 공유 링크)에는 주소를 따른다
_url_now = _url_state()
if ss.get("_url_seen") != _url_now:
    _v, _c = _url_now.get("view"), _url_now.get("cat")
    if _v == "trend":
        ss.sec = SEC_TREND
    else:
        ss.period = _v if _v in PERIODS else "week"
        ss.sec = _c if (_c in ALL_CATEGORIES or _c == SEC_SCRAP) else SEC_ALL
    ss.src = _url_now.get("src") or SRC_ALL
    ss._url_seen = _url_now
if ss.sec not in SECTIONS:      # 키워드 설정에서 구독이 지워진 경우
    ss.sec = SEC_ALL
if ss.period not in PERIODS:
    ss.period = "week"

# 기사 바로가기 링크(?sel=기사ID) — 열고 나면 주소에서 지움
if st.query_params.get("sel"):
    ss.art = st.query_params.get("sel")

scrap_items = team_scrap_list()
scrap_ids = {x.get("id") for x in scrap_items}


def find_article(aid: str):
    """기사 ID로 한 건 찾기 (수집 데이터 → 없으면 스크랩 목록)"""
    hit = df[df["id"] == aid] if not df.empty else df
    if not hit.empty:
        return hit.iloc[0]
    for x in team_scrap_list():
        if x.get("id") == aid:
            base = {"title": "", "link": "", "category": "", "date": "", "summary": "",
                    "content": "", "source": "-", "keywords": []}
            base.update(x)
            base["date_dt"] = pd.to_datetime(base.get("date"), errors="coerce")
            return pd.Series(base)
    return None


# ── 위젯 콜백 (버튼을 누른 직후, 화면을 다시 그리기 전에 실행) ──────
def _set(key: str):
    """위젯 값을 화면 상태로 옮김 (위젯 키는 'w_' + 상태 이름)"""
    ss[key] = ss["w_" + key]


def _open_article(aid: str):
    ss.art = aid
    ss.read_ids.add(aid)


def _close_article():
    ss.pop("art", None)


def _toggle_scrap(aid: str):
    row = find_article(aid)
    if row is None:
        return
    was_on = aid in {x.get("id") for x in team_scrap_list()}
    if toggle_scrap(row):
        ss._toast = "스크랩에서 뺐습니다." if was_on else "팀 스크랩에 담았습니다."
    else:
        ss._toast = "스크랩을 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요."


def _more():
    ss.feed_n = ss.get("feed_n", PAGE_SIZE) + PAGE_SIZE


def _go(**changes):
    """빈 화면 등의 안내 버튼에서 보기 전환"""
    for k, v in changes.items():
        ss[k] = v


# 기간 필터
if df.empty:
    df_v = df
elif ss.period == "today":
    df_v = df[df["date_dt"].dt.date >= today]
elif ss.period == "week":
    df_v = df[df["date_dt"].dt.date >= today - timedelta(days=6)]
else:
    df_v = df

# ════════════════════════════════════════════════════════════════════
# 내보내기 헬퍼 (엑셀 / PDF)
# ════════════════════════════════════════════════════════════════════

EXPORT_COLS = {"date": "날짜", "category": "카테고리", "source": "소스",
               "title": "제목", "summary": "요약", "keywords": "키워드", "link": "링크"}


def items_to_frame(items: list[dict]) -> pd.DataFrame:
    x = pd.DataFrame(items)
    for c in EXPORT_COLS:
        if c not in x.columns:
            x[c] = ""
    return x


def to_excel_bytes(frame: pd.DataFrame) -> bytes:
    x = frame.copy()
    x["keywords"] = x["keywords"].map(lambda ks: ", ".join(ks) if isinstance(ks, list) else str(ks))
    x["link"] = [display_link(l, t, s) for l, t, s in zip(x["link"], x["title"], x.get("source", [""] * len(x)))]
    x = x[list(EXPORT_COLS)].rename(columns=EXPORT_COLS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        x.to_excel(w, index=False, sheet_name="기사")
        ws = w.sheets["기사"]
        widths = [11, 14, 14, 55, 70, 25, 45]
        for i, wd in enumerate(widths, start=1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = wd
    return buf.getvalue()


def to_pdf_bytes(items: list[dict], subtitle: str) -> bytes | None:
    try:
        from fpdf import FPDF
        pdf = FPDF(format="A4")
        pdf.set_auto_page_break(auto=True, margin=16)
        pdf.add_font("Nanum", "", str(FONT_PATH))
        pdf.add_page()
        pdf.set_font("Nanum", size=20)
        pdf.set_text_color(25, 28, 34)
        pdf.cell(0, 12, "IP·AI 뉴스 브리핑", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Nanum", size=10)
        pdf.set_text_color(120, 126, 138)
        pdf.cell(0, 7, f"{subtitle} · {datetime.now(KST):%Y-%m-%d %H:%M} 생성 · {len(items)}건",
                 new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
        for a in items:
            pdf.set_draw_color(210, 207, 198)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.w - pdf.r_margin, pdf.get_y())
            pdf.ln(3)
            pdf.set_font("Nanum", size=8)
            pdf.set_text_color(130, 136, 148)
            pdf.multi_cell(0, 5, f"{a.get('category','')} · {a.get('source','')} · {a.get('date','')}",
                           new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Nanum", size=12)
            pdf.set_text_color(25, 28, 34)
            pdf.multi_cell(0, 6.5, str(a.get("title", "")), new_x="LMARGIN", new_y="NEXT")
            summ = str(a.get("summary", "") or "")
            if summ and summ != a.get("title"):
                pdf.set_font("Nanum", size=9.5)
                pdf.set_text_color(85, 93, 104)
                pdf.multi_cell(0, 5.5, summ[:400], new_x="LMARGIN", new_y="NEXT")
            link = display_link(a.get("link", ""), a.get("title", ""), a.get("source", ""))
            if link:
                pdf.set_font("Nanum", size=7.5)
                pdf.set_text_color(11, 87, 208)
                pdf.multi_cell(0, 4.5, link, link=link, new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2.5)
        return bytes(pdf.output())
    except Exception:
        return None


# ════════════════════════════════════════════════════════════════════
# AI 요약 (Google Gemini) — 기사 열 때 그때그때 생성, store에 캐시
# ════════════════════════════════════════════════════════════════════

def ai_enabled() -> bool:
    return bool(get_secret("GEMINI_API_KEY"))


def get_ai_summary(aid: str) -> str | None:
    return store_read("ai_summaries.json").get(aid)


def save_ai_summary(aid: str, text: str):
    data = dict(store_read("ai_summaries.json"))
    data[aid] = text
    store_write("ai_summaries.json", data)


# 용도별 모델(사고수준 low) — Secrets로 덮어쓸 수 있음
#  · 기사 요약: 빠르고 가벼운 모델
#  · 트렌드 분석: 조금 더 똑똑한 모델
SUMMARY_MODEL = get_secret("GEMINI_SUMMARY_MODEL", "gemini-3.1-flash-lite")
BRIEF_MODEL = get_secret("GEMINI_BRIEF_MODEL", "gemini-3.5-flash")


def _gemini_generate(prompt: str, max_tokens: int = 1024,
                     model: str = "", thinking: str = "low") -> str | None:
    """Gemini 텍스트 생성 공통 함수 (실패 시 None).
    - model: 사용할 모델 ID
    - thinking: 사고수준('low' 등). 미지원 모델이면 자동으로 빼고 재시도.
    한국어는 토큰 소모가 커서 max_tokens를 넉넉히 주고, 잘리면 한도를 늘려 재시도한다."""
    api_key = get_secret("GEMINI_API_KEY")
    if not api_key:
        return None
    model = model or get_secret("GEMINI_MODEL", "gemini-2.0-flash")

    def _call(limit, use_thinking):
        gen_cfg = {"temperature": 0.2, "maxOutputTokens": limit}
        if use_thinking and thinking:
            gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking}
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            params={"key": api_key},
            json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": gen_cfg},
            timeout=60,
        )
        r.raise_for_status()
        cand = r.json()["candidates"][0]
        parts = cand.get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts).strip()
        return text, cand.get("finishReason", "")

    try:
        try:
            out, reason = _call(max_tokens, True)
        except Exception:
            # thinkingConfig(사고수준)를 지원하지 않는 모델이면 빼고 재시도
            out, reason = _call(max_tokens, False)
        if reason == "MAX_TOKENS":  # 출력이 잘렸으면 한도 2배로 한 번 더
            try:
                out2, _ = _call(max_tokens * 2, True)
            except Exception:
                out2, _ = _call(max_tokens * 2, False)
            if out2 and len(out2) >= len(out):
                out = out2
        return out or None
    except Exception:
        return None


def gemini_summarize(title: str, body: str) -> str | None:
    """Gemini로 임원 보고용 3줄 요약 생성 (실패 시 None)"""
    text = (body or "").strip()
    if len(text) < 40:
        return None
    prompt = (
        "너는 지식재산·AI 분야 전문 뉴스 요약가다. 다음 기사를 임원 보고용으로 "
        "핵심만 3줄로 요약해라. 각 줄은 '- '로 시작하고, 사실 위주로 간결하게 쓰되 "
        "추측이나 사족은 넣지 마라.\n\n"
        f"[제목] {title}\n[본문] {text[:6000]}"
    )
    return _gemini_generate(prompt, max_tokens=1024, model=SUMMARY_MODEL, thinking="low")


# ── AI 동향 브리핑 (기사 제목 기반) ──────────────────────────────────

def get_ai_brief(key: str) -> str | None:
    return store_read("ai_briefings.json").get(key)


def save_ai_brief(key: str, text: str):
    data = dict(store_read("ai_briefings.json"))
    data[key] = text
    # 최근 30개만 보관 (파일 비대화 방지)
    if len(data) > 30:
        for k in list(data.keys())[:-30]:
            data.pop(k, None)
    store_write("ai_briefings.json", data)


def gemini_brief(period_label: str, titles_by_cat: dict) -> str | None:
    """수집된 기사 제목들을 분석해 임원 보고용 동향 브리핑 생성"""
    lines = []
    total = 0
    for cat, titles in titles_by_cat.items():
        if not titles:
            continue
        lines.append(f"\n[{cat}] ({len(titles)}건)")
        for t in titles[:60]:  # 카테고리당 최대 60건
            lines.append(f"- {t}")
            total += 1
    if total < 3:
        return None
    corpus = "\n".join(lines)
    prompt = (
        "너는 지식재산(특허·상표·디자인)과 AI 분야를 담당하는 동향 분석가다. "
        f"아래는 '{period_label}' 동안 수집된 뉴스 기사 '제목' 목록이다(카테고리별). "
        "이 제목들만 근거로, 특허청 산하기관 임원에게 보고할 동향 브리핑을 한국어로 작성해라.\n\n"
        "다음 형식(마크다운)을 지켜라:\n"
        "### 핵심 이슈\n여러 기사에서 반복되는 주제를 3~5개로 묶어, 각 항목을 '- **주제** — 설명' 형태로. "
        "몇 건이 관련되는지 대략 언급.\n"
        "### 카테고리별 흐름\n카테고리마다 '- 카테고리명: 한두 문장' 으로 특징적 흐름 정리.\n"
        "### 한 줄 총평\n오늘 동향을 관통하는 핵심을 한 문장으로.\n\n"
        "규칙: 제목에 없는 사실은 지어내지 말 것. 과장·추측 금지. 간결하게.\n\n"
        f"[기사 제목 목록]\n{corpus[:12000]}"
    )
    return _gemini_generate(prompt, max_tokens=3000, model=BRIEF_MODEL, thinking="low")


# ════════════════════════════════════════════════════════════════════
# 표시용 다듬기
# ════════════════════════════════════════════════════════════════════

WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"]
_SUMMARY_JUNK = re.compile(
    r"^\s*(입력|수정|등록|승인|기사입력|최종수정)\s*[:：]?\s*\d{4}[.\-/]\s?\d{1,2}[.\-/]\s?\d{1,2}\.?\s*(\d{1,2}:\d{2}(:\d{2})?)?\s*")


def clean_summary(text: str, title: str = "", limit: int = 170) -> str:
    """목록에 보여 줄 요약 — 제목 반복·'입력 2026.12.19 13:09' 같은 머리말을 걷어냄"""
    s = str(text or "").strip()
    if not s or s == title:
        return ""
    for _ in range(3):
        s2 = _SUMMARY_JUNK.sub("", s)
        if s2 == s:
            break
        s = s2
    if len(s) > limit:
        s = s[:limit].rstrip() + "…"
    return s


def clean_source(name) -> str:
    s = str(name or "-").strip()
    return re.sub(r"^www\.", "", s) or "-"


def day_label(d) -> tuple[str, str]:
    """날짜 구분 머리말 — ('오늘', '12월 20일 일요일')"""
    full = f"{d.month}월 {d.day}일 {WEEKDAYS[d.weekday()]}요일"
    if d.year != today.year:
        full = f"{d.year}년 {full}"
    if d == today:
        return "오늘", full
    if d == today - timedelta(days=1):
        return "어제", full
    return full, ""


def md_escape(text: str) -> str:
    """위젯 라벨에서 마크다운 기호가 서식으로 해석되지 않게"""
    return re.sub(r"([\\`*_\[\]#:~$])", r"\\\1", str(text))


BACK_SVG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M15 5l-7 7 7 7"/></svg>')

# ════════════════════════════════════════════════════════════════════
# 팝업(다이얼로그)
# ════════════════════════════════════════════════════════════════════

@st.dialog(" ", width="large", on_dismiss=_close_article)
def article_dialog(row):
    cat = str(row["category"])
    cat_cls = CAT_CSS_CLASS.get(cat, "")
    title = str(row["title"])
    source = clean_source(row.get("source", ""))
    broken = is_broken_link(row["link"])
    link = display_link(row["link"], title, str(row.get("source", "")))
    date_str = row["date_dt"].strftime("%Y.%m.%d") if pd.notna(row.get("date_dt")) else str(row.get("date", ""))

    body_text = str(row.get("content") or "")
    summary_text = row["summary"] if row["summary"] != title else ""
    if body_text:
        sents = re.split(r"(?<=다\.)\s+", body_text)
        chunks = [" ".join(sents[j:j + 3]).strip() for j in range(0, len(sents), 3)]
        paras_html = "".join(f"<p>{html.escape(c)}</p>" for c in chunks if c)
    elif summary_text:
        paras_html = f"<p>{html.escape(summary_text)}</p>"
    else:
        paras_html = '<p class="muted">본문 미리보기가 없는 기사입니다. 아래 버튼으로 원문을 확인하세요.</p>'

    # 1) 위쪽 줄(목록으로 · 글자 크기) + 제목
    st.markdown(f"""
<div class="reader-bar">
  <button type="button" class="rb-back" data-ipai="back" aria-label="목록으로 돌아가기">{BACK_SVG}목록</button>
  <button type="button" class="rb-fs-s" data-ipai="font-dec" aria-label="글자 작게">가</button>
  <button type="button" class="rb-fs-l" data-ipai="font-inc" aria-label="글자 크게">가</button>
</div>
""", unsafe_allow_html=True)
    st.markdown(f"""
<div class="reader-meta">
  <span class="item-cat {cat_cls}">{html.escape(cat)}</span><span>·</span>
  <span>{html.escape(source)}</span><span>·</span><span>{date_str}</span>
</div>
<h3 class="reader-title">{html.escape(title)}</h3>
""", unsafe_allow_html=True)

    # 2) AI 3줄 요약 (누른 사람만 그때 생성, 한 번 만든 요약은 저장해 재사용)
    if ai_enabled():
        cached = get_ai_summary(row["id"])
        can_gen = bool(body_text or summary_text)
        if can_gen and st.button("AI 요약 다시 만들기" if cached else "AI 3줄 요약 보기",
                                 icon=":material/auto_awesome:", key="dlg_ai"):
            with st.spinner("AI가 기사를 요약하는 중..."):
                out = gemini_summarize(title, body_text or summary_text)
            if out:
                save_ai_summary(row["id"], out)
                cached = out
            else:
                st.warning("요약을 만들지 못했습니다. 본문이 너무 짧거나 AI 연결에 문제가 있습니다. 잠시 뒤 다시 눌러 주세요.")
        if cached:
            st.markdown(
                f'<div class="reader-summary"><b>AI 3줄 요약</b>'
                f'{html.escape(cached).replace(chr(10), "<br>")}</div>',
                unsafe_allow_html=True,
            )
        elif not can_gen:
            st.caption("본문이 없어 AI 요약을 만들 수 없습니다. 원문을 확인하세요.")

    # 3) 본문 + 키워드
    kws = [k for k in (row.get("keywords") or []) if k]
    tags_html = ('<div class="reader-tags">' + "".join(f"<span>{html.escape(str(k))}</span>" for k in kws[:8]) + "</div>") if kws else ""
    st.markdown(f'<div class="reader-body">{paras_html}</div>{tags_html}', unsafe_allow_html=True)

    # 4) 아래 고정 줄: 스크랩 · 원문
    on = row["id"] in {x.get("id") for x in team_scrap_list()}
    with st.container(key="dlg_actions", horizontal=True):
        if st.button("스크랩 해제" if on else "스크랩",
                     icon=":material/bookmark_added:" if on else ":material/bookmark:", key="dlg_scrap"):
            if not toggle_scrap(row):
                ss._toast = "스크랩을 저장하지 못했습니다. 잠시 뒤 다시 시도해 주세요."
            st.rerun()
        st.link_button("구글에서 원문 찾기" if broken else "원문 기사 열기", link, type="primary",
                       icon=":material/open_in_new:", icon_position="right")


@st.dialog("관리 설정", width="large")
def settings_dialog():
    # 관리자 암호(ADMIN_PIN) 잠금 — 설정돼 있고 아직 확인 전이면 암호부터
    if not is_admin():
        st.caption("구독 키워드 변경과 즉시 수집은 관리자 암호가 필요합니다. 뉴스 보기·스크랩·내보내기는 암호 없이 쓸 수 있습니다.")
        pin = st.text_input("관리자 암호", type="password", key="pin_settings")
        if st.button("확인", type="primary", key="pin_settings_btn"):
            if pin == admin_pin():
                ss.admin_ok = True
                st.rerun(scope="fragment")
            else:
                st.error("암호가 맞지 않습니다. 다시 입력해 주세요.")
        return

    st.markdown("##### 구독 키워드")
    if gh_token():
        st.caption("저장하면 모든 사용자에게 적용되고, 다음 수집부터 반영됩니다.")
    else:
        st.caption("지금은 임시 저장만 됩니다. Streamlit Secrets에 GITHUB_TOKEN을 등록하면 영구 저장됩니다.")
    st.caption(
        "쉼표(,) = 같은 뜻(OR) · 세미콜론(;) = 반드시 함께(AND)  \n"
        "예: `AI, 인공지능 ; 지식재산, 특허, 디자인` → (AI 또는 인공지능) 이면서 (지식재산·특허·디자인 중 하나)"
    )
    rows = [
        {"구독명": s.get("name", ""), "키워드": " ; ".join(", ".join(g) for g in s.get("groups", []))}
        for s in SUBS
    ]
    edited = st.data_editor(
        pd.DataFrame(rows, columns=["구독명", "키워드"]),
        num_rows="dynamic", hide_index=True, width="stretch", key="kw_editor",
    )
    st.caption("맨 아래 빈 줄에 입력하면 구독이 추가됩니다. 위에 있는 구독일수록 먼저 수집되며, "
               "지재처 보도자료는 키워드와 무관하게 항상 전량 수집됩니다.")
    if st.button("키워드 저장", type="primary", width="stretch"):
        subs = []
        for _, r in edited.iterrows():
            name = str(r.get("구독명") or "").strip()
            kw = str(r.get("키워드") or "").strip()
            if not name or not kw or kw == "None":
                continue
            groups = [[w.strip() for w in g.split(",") if w.strip()] for g in kw.split(";")]
            groups = [g for g in groups if g]
            if groups:
                subs.append({"name": name, "groups": groups})
        if not subs:
            st.error("구독이 최소 1개는 있어야 합니다. 구독명과 키워드를 모두 채워 주세요.")
        else:
            ok, msg = save_config({"subscriptions": subs})
            if ok:
                st.success(msg)
                load_config.clear()
            else:
                st.error(msg)

    st.divider()
    st.markdown("##### 지금 수집")
    st.caption("자동 수집은 매일 09:30 · 17:00에 진행됩니다. 급할 때만 눌러 주세요 (2~4분 소요).")
    if st.button("지금 수집 실행", icon=":material/sync:", key="collect_now"):
        ok, msg = trigger_collect()
        (st.success if ok else st.error)(msg)


@st.dialog("내보내기", width="large")
def export_dialog(filtered_df: pd.DataFrame, list_label: str):
    stamp = datetime.now(KST).strftime("%Y%m%d")
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    st.caption("기사 목록을 엑셀 또는 PDF 파일로 내려받습니다. 파일은 버튼을 누를 때 만들어지므로 건수가 많으면 몇 초 걸립니다.")

    st.markdown("##### 엑셀 (xlsx)")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.download_button(
            f"지금 보는 목록 ({len(filtered_df):,}건)", data=lambda: to_excel_bytes(filtered_df),
            file_name=f"IPAI뉴스_{list_label}_{stamp}.xlsx", mime=xlsx,
            width="stretch", on_click="ignore", disabled=filtered_df.empty,
        )
    with c2:
        st.download_button(
            f"전체 기사 ({len(df):,}건)", data=lambda: to_excel_bytes(df),
            file_name=f"IPAI뉴스_전체_{stamp}.xlsx", mime=xlsx,
            width="stretch", on_click="ignore",
        )
    with c3:
        st.download_button(
            f"팀 스크랩 ({len(scrap_items)}건)", data=lambda: to_excel_bytes(items_to_frame(scrap_items)),
            file_name=f"IPAI뉴스_스크랩_{stamp}.xlsx", mime=xlsx,
            width="stretch", on_click="ignore", disabled=not scrap_items,
        )

    st.markdown("##### PDF")
    p1, p2 = st.columns(2)
    with p1:
        st.download_button(
            f"지금 보는 목록 (최대 100건)",
            data=lambda: to_pdf_bytes(filtered_df.head(100).to_dict("records"), f"{list_label} 기사") or b"",
            file_name=f"IPAI뉴스_{list_label}_{stamp}.pdf", mime="application/pdf",
            width="stretch", on_click="ignore", disabled=filtered_df.empty,
        )
    with p2:
        st.download_button(
            f"팀 스크랩 ({len(scrap_items)}건)",
            data=lambda: to_pdf_bytes(scrap_items, "팀 스크랩") or b"",
            file_name=f"IPAI뉴스_스크랩_{stamp}.pdf", mime="application/pdf",
            width="stretch", on_click="ignore", disabled=not scrap_items,
        )


# ════════════════════════════════════════════════════════════════════
# 제호(마스트헤드)
# ════════════════════════════════════════════════════════════════════

if ss.get("_toast"):
    st.toast(ss.pop("_toast"))

if df.empty:
    n_today = n_week = 0
else:
    _dates = df["date_dt"].dt.date
    n_today = int((_dates >= today).sum())
    n_week = int((_dates >= today - timedelta(days=6)).sum())

st.markdown(f"""
<div class="masthead">
  <h1>IP·AI 뉴스 브리핑</h1>
  <div class="dateline">
    <span>{today.year}년 {today.month}월 {today.day}일 {WEEKDAYS[today.weekday()]}요일</span>
    <span>오늘 <b>{n_today:,}</b>건 · 최근 7일 <b>{n_week:,}</b>건</span>
  </div>
</div>
""", unsafe_allow_html=True)

if df.empty:
    st.markdown('<div class="empty"><b>아직 수집된 뉴스가 없습니다</b>'
                '<p>수집기(<code>python data_pipeline.py</code>)를 한 번 실행하면 기사가 채워집니다.</p></div>',
                unsafe_allow_html=True)
    st.stop()

# ════════════════════════════════════════════════════════════════════
# 섹션 탭 — 전체 · 카테고리들 · 스크랩 · 트렌드
# ════════════════════════════════════════════════════════════════════

counts = df_v["category"].value_counts()


def _sec_label(o: str) -> str:
    if o == SEC_ALL:
        return f"전체 :gray[{len(df_v):,}]"
    if o == SEC_SCRAP:
        return f"스크랩 :gray[{len(scrap_items):,}]"
    if o == SEC_TREND:
        return "트렌드"
    return f"{md_escape(o)} :gray[{int(counts.get(o, 0)):,}]"


with st.container(key="secbar"):
    ss.w_sec = ss.sec
    st.pills("섹션", SECTIONS, key="w_sec", format_func=_sec_label, required=True, wrap=False,
             on_change=_set, args=("sec",), label_visibility="collapsed")

is_trend = ss.sec == SEC_TREND
is_scrap = ss.sec == SEC_SCRAP

# ── 섹션에 따른 기사 범위 ──────────────────────────────
if is_scrap:
    sc = items_to_frame(scrap_items)
    if not sc.empty:
        sc["date_dt"] = pd.to_datetime(sc["date"], errors="coerce")
        sc = sc.dropna(subset=["date_dt"])
        if "content" not in sc.columns:
            sc["content"] = ""
        scope = sc
    else:
        scope = df.head(0)
    list_label = "팀스크랩"
elif ss.sec in ALL_CATEGORIES:
    scope = df_v[df_v["category"] == ss.sec]
    list_label = ss.sec
else:
    scope = df_v
    list_label = PERIODS[ss.period]

# 출처 선택지: 지금 범위에서 기사가 많은 순
src_counts = scope["source"].value_counts().head(20) if not scope.empty else pd.Series(dtype=int)
src_opts = [SRC_ALL] + [str(s) for s in src_counts.index]
if ss.src not in src_opts:
    ss.src = SRC_ALL


def _src_label(o: str) -> str:
    return "출처 전체" if o == SRC_ALL else f"{clean_source(o)} ({int(src_counts.get(o, 0))})"


# ════════════════════════════════════════════════════════════════════
# 도구줄 — 기간 · 검색 · 출처 · 내보내기 · 설정
# ════════════════════════════════════════════════════════════════════

with st.container(key="toolbar", horizontal=True, vertical_alignment="center",
                  horizontal_alignment="right" if is_trend else "left"):
    if not is_trend:
        ss.w_period = ss.period
        st.segmented_control("기간", list(PERIODS), key="w_period", format_func=PERIODS.get, required=True,
                             on_change=_set, args=("period",), label_visibility="collapsed", disabled=is_scrap,
                             help="스크랩은 기간과 상관없이 모두 보여 줍니다." if is_scrap else None)
        ss.w_q = ss.q
        st.text_input("검색", key="w_q", placeholder="제목·요약·본문 검색", icon=":material/search:",
                      on_change=_set, args=("q",), label_visibility="collapsed")
        ss.w_src = ss.src
        st.selectbox("출처", src_opts, key="w_src", format_func=_src_label,
                     on_change=_set, args=("src",), label_visibility="collapsed")
    if st.button("내보내기", icon=":material/download:", key="btn_export", help="엑셀·PDF로 내보내기"):
        ss._open_export = True
    if st.button("관리 설정", icon=":material/settings:", key="btn_settings", help="구독 키워드 · 지금 수집 (관리자)"):
        ss._open_settings = True

filtered = scope
if ss.src != SRC_ALL and not filtered.empty:
    filtered = filtered[filtered["source"] == ss.src]
query = ss.q.strip()
if query and not filtered.empty:
    qq = query.lower()
    filtered = filtered[
        filtered["title"].str.lower().str.contains(qq, regex=False)
        | filtered["summary"].astype(str).str.lower().str.contains(qq, regex=False)
        | filtered["content"].astype(str).str.lower().str.contains(qq, regex=False)
    ]

# ════════════════════════════════════════════════════════════════════
# 본문 — 트렌드 또는 기사 목록
# ════════════════════════════════════════════════════════════════════

if is_trend:
    # ── AI 동향 브리핑 (기사 제목 기반) ──────────────────
    st.markdown('<div class="section-label">AI 동향 브리핑</div>', unsafe_allow_html=True)
    BRIEF_PERIODS = {"오늘": 0, "최근 3일": 2, "최근 7일": 6, "최근 14일": 13, "전체": None}
    bcol1, bcol2 = st.columns([2, 1])
    with bcol1:
        brief_period = st.selectbox("분석 기간", list(BRIEF_PERIODS.keys()), index=2, label_visibility="collapsed")
    days = BRIEF_PERIODS[brief_period]
    bdf = df if days is None else df[df["date_dt"].dt.date >= today - timedelta(days=days)]
    titles_by_cat = {c: bdf[bdf["category"] == c]["title"].tolist() for c in ALL_CATEGORIES}
    brief_key = f"{brief_period}|{today}|{len(bdf)}"

    if not ai_enabled():
        st.caption("AI 동향 브리핑은 관리자가 Streamlit Secrets에 GEMINI_API_KEY를 등록하면 사용할 수 있습니다.")
    else:
        cached_brief = get_ai_brief(brief_key)
        with bcol2:
            gen = st.button("다시 만들기" if cached_brief else "브리핑 만들기", width="stretch", key="brief_btn")
        if gen:
            with st.spinner(f"AI가 '{brief_period}' 기사 {len(bdf)}건을 분석하는 중..."):
                out = gemini_brief(brief_period, titles_by_cat)
            if out:
                save_ai_brief(brief_key, out)
                cached_brief = out
            else:
                st.warning("브리핑을 만들지 못했습니다. 기사가 3건 미만이거나 AI 연결에 문제가 있습니다. 기간을 넓혀 다시 시도해 주세요.")
        if cached_brief:
            with st.container(border=True):
                st.markdown(cached_brief)
            st.caption(f"'{brief_period}' 기준 · 기사 {len(bdf)}건 분석 · 제목만 근거로 작성")
        else:
            st.caption("기간을 고르고 [브리핑 만들기]를 누르면, 그 기간 기사 제목을 묶어 핵심 이슈를 정리해 줍니다.")

    st.markdown('<div class="section-label">일자별 수집 기사 (최근 14일)</div>', unsafe_allow_html=True)
    t = df[df["date_dt"].dt.date >= today - timedelta(days=13)]
    daily = t.groupby([t["date_dt"].dt.strftime("%m/%d"), "category"]).size().reset_index(name="count")
    daily.columns = ["날짜", "카테고리", "기사 수"]
    chart1 = (
        alt.Chart(daily).mark_bar(size=20)
        .encode(
            x=alt.X("날짜:O", title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
            y=alt.Y("기사 수:Q", title=None),
            color=alt.Color("카테고리:N",
                            scale=alt.Scale(domain=ALL_CATEGORIES,
                                            range=[CAT_CHART[c] for c in ALL_CATEGORIES]),
                            legend=alt.Legend(orient="top", title=None, columns=2, labelLimit=150)),
            tooltip=["날짜", "카테고리", "기사 수"],
        ).properties(height=280)
    )
    st.altair_chart(chart1, width="stretch")

    st.markdown('<div class="section-label">핵심 키워드 Top 12 (최근 7일)</div>', unsafe_allow_html=True)
    kws = df[df["date_dt"].dt.date >= today - timedelta(days=6)].explode("keywords")["keywords"].dropna()
    if not kws.empty:
        kt = kws.value_counts().head(12).reset_index()
        kt.columns = ["키워드", "빈도"]
        chart2 = (
            alt.Chart(kt).mark_bar(size=16, cornerRadiusEnd=4, color=MOIP_COLORS[0])
            .encode(x=alt.X("빈도:Q", title=None), y=alt.Y("키워드:N", sort="-x", title=None),
                    tooltip=["키워드", "빈도"]).properties(height=300)
        )
        st.altair_chart(chart2, width="stretch")
    else:
        st.caption("최근 7일 기사에서 뽑힌 키워드가 없습니다.")
    with st.expander("전체 기사를 표로 보기"):
        st.dataframe(
            df[["date", "category", "source", "title", "link"]]
            .rename(columns={"date": "날짜", "category": "카테고리", "source": "소스", "title": "제목", "link": "링크"}),
            width="stretch", hide_index=True,
            column_config={"링크": st.column_config.LinkColumn("링크", display_text="원문 열기")},
        )
else:
    n = len(filtered)

    # 목록이 바뀌면 처음 30건부터 다시
    sig = (ss.sec, ss.period, ss.src, query)
    if ss.get("_feed_sig") != sig:
        ss._feed_sig = sig
        ss.feed_n = PAGE_SIZE
    show_n = min(n, ss.get("feed_n", PAGE_SIZE))

    scope_txt = "팀 스크랩" if is_scrap else (PERIODS[ss.period] + ("" if ss.sec == SEC_ALL else f" · {html.escape(ss.sec)}"))
    if ss.src != SRC_ALL:
        scope_txt += f" · {html.escape(clean_source(ss.src))}"
    # 검색·출처로 좁혔을 때만 결과 건수를 알려 줌 (평소 건수는 탭에 표시)
    if query:
        st.markdown(f'<div class="list-head"><span>‘{html.escape(query)}’ 검색 결과 <b>{n:,}</b>건</span>'
                    f'<span>{scope_txt}</span></div>', unsafe_allow_html=True)
    elif ss.src != SRC_ALL:
        st.markdown(f'<div class="list-head"><span>{scope_txt} <b>{n:,}</b>건</span></div>', unsafe_allow_html=True)

    if n == 0:
        # 빈 화면: 왜 비었는지 + 다음에 할 일
        if query:
            e_title = f"‘{query}’에 맞는 기사가 없습니다"
            e_body = "검색어를 줄이거나, 기간·섹션·출처를 넓혀 다시 찾아보세요."
            e_btn, e_kw = "조건을 풀고 전체 기간에서 찾기", {"sec": SEC_ALL, "period": "all", "src": SRC_ALL}
        elif is_scrap:
            e_title = "아직 스크랩한 기사가 없습니다"
            e_body = "기사 오른쪽 위의 책갈피를 누르면 여기에 모입니다. 스크랩은 팀 전체가 함께 보는 목록입니다."
            e_btn, e_kw = "최근 기사 보러 가기", {"sec": SEC_ALL}
        elif ss.period == "today":
            e_title = "오늘 수집된 기사가 아직 없습니다"
            e_body = "자동 수집은 매일 09:30 · 17:00에 진행됩니다. 그 전에는 최근 7일 기사를 확인하세요."
            e_btn, e_kw = "최근 7일 보기", {"period": "week"}
        else:
            e_title = "조건에 맞는 기사가 없습니다"
            e_body = "기간이나 출처를 넓혀 보세요."
            e_btn, e_kw = "전체 기간 보기", {"period": "all", "src": SRC_ALL}
        st.markdown(f'<div class="empty"><b>{html.escape(e_title)}</b><p>{html.escape(e_body)}</p></div>',
                    unsafe_allow_html=True)
        with st.container(key="empty_act", horizontal=True, horizontal_alignment="center"):
            st.button(e_btn, on_click=_go, kwargs=e_kw, key="empty_btn")

    # 줄 전체가 '기사 열기' 버튼(새로고침 없음), 오른쪽 위는 책갈피(스크랩)
    with st.container(key="feed", gap=None):
        day_sizes = filtered["date_dt"].dt.date.value_counts() if (n and not is_scrap) else {}
        prev_day = None
        for _, r in filtered.head(show_n).iterrows():
            aid = r["id"]
            d = r["date_dt"].date()
            if not is_scrap and d != prev_day:
                prev_day = d
                big, small = day_label(d)
                st.markdown(
                    f'<div class="day-head{" is-today" if d == today else ""}"><b>{big}</b>'
                    f'<span>{small}</span><span class="n">{int(day_sizes.get(d, 0))}건</span></div>',
                    unsafe_allow_html=True,
                )
            title = str(r["title"])
            cat_cls = CAT_CSS_CLASS.get(r["category"], "")
            summ = clean_summary(r["summary"], title)
            meta_date = f'<span>·</span><span>{human_date(r["date_dt"])}</span>' if is_scrap else ""
            item_html = (
                f'<div class="item{" is-read" if aid in ss.read_ids else ""}">'
                f'<div class="item-meta"><span class="item-cat {cat_cls}">{html.escape(str(r["category"]))}</span>'
                f'<span>·</span><span>{html.escape(clean_source(r["source"]))}</span>{meta_date}</div>'
                f'<div class="item-title">{html.escape(title)}</div>'
                + (f'<div class="item-sum">{html.escape(summ)}</div>' if summ else "")
                + "</div>"
            )
            scrapped = aid in scrap_ids
            with st.container(key=f"card_{aid}"):
                st.markdown(item_html, unsafe_allow_html=True)
                st.button(md_escape(title), key=f"open_{aid}", on_click=_open_article, args=(aid,))
                st.button("스크랩 해제" if scrapped else "스크랩",
                          icon=":material/bookmark_added:" if scrapped else ":material/bookmark:", type="tertiary",
                          key=f"{'scrapon' if scrapped else 'scrap'}_{aid}",
                          help="팀 스크랩에서 빼기" if scrapped else "팀 스크랩에 담기",
                          on_click=_toggle_scrap, args=(aid,))

    if n > show_n:
        st.button(f"더 보기 (남은 {n - show_n:,}건)", key="more", on_click=_more, width="stretch")

st.markdown(
    f'<div class="colophon">매일 09:30 · 17:00 자동 수집 · 누적 {len(df):,}건 · '
    f'마지막 수집 {df["date_dt"].max().strftime("%Y.%m.%d")}</div>',
    unsafe_allow_html=True,
)

# ── 팝업 열기 (한 번에 하나만) ─────────────────────────
if ss.get("art"):
    _row = find_article(ss.art)
    if _row is not None:
        article_dialog(_row)
    else:
        ss.pop("art", None)
        st.toast("기사를 찾을 수 없습니다. 삭제되었거나 오래된 링크입니다.")
elif ss.pop("_open_export", False):
    export_dialog(filtered, str(list_label))
elif ss.pop("_open_settings", False):
    settings_dialog()

# ── 지금 보기를 주소에 반영 (뒤로가기 · 링크 공유용) ───
_url_want = _state_as_url()
if dict(st.query_params) != _url_want:
    st.query_params.from_dict(_url_want)
ss._url_seen = _url_want
