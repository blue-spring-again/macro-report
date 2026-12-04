#!/usr/bin/env python3
"""매크로 데일리 리포트 생성기.

- 전일 종가까지만 사용합니다 (당일 미완성 봉은 제거).
- 일봉/주봉, 이동평균, 볼린저밴드를 계산해 HTML 1개(site/index.html)로 만듭니다.
- 종목을 바꾸려면 아래 ASSETS 목록만 수정하세요.
"""
import datetime as dt
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import yfinance as yf

KST = dt.timezone(dt.timedelta(hours=9))

# 표시 순서 = 스와이프 순서
# sym: Yahoo Finance 심볼 / unit: "yield"면 금리(%), 등락은 bp로 표시
# mkt: 정규장 마감 시각 규칙(MARKETS 참고). 마감이 끝난 봉만 사용합니다.
ASSETS = [
    # 수급
    dict(name="코스피 투자자별 누적 순매수", group="수급", src="naver_flow", dec=1),
    dict(name="외국인 코스피 누적 순매수 (주간)", group="수급", src="naver_flow_foreign", dec=1),
    # 주가지수
    dict(name="코스피", group="주가지수", sym="^KS11", dec=2, mkt="KR"),
    dict(name="코스닥", group="주가지수", sym="^KQ11", dec=2, mkt="KR"),
    dict(name="나스닥", group="주가지수", sym="^IXIC", dec=2, mkt="US"),
    dict(name="니케이225", group="주가지수", sym="^N225", dec=2, mkt="JP"),
    # 금리
    dict(name="미국채 10년", group="금리", sym="^TNX", dec=3, unit="yield", mkt="US"),
    dict(name="한국채 3년", group="금리", src="ecos", dec=3, unit="yield"),
    # 환율
    dict(name="달러인덱스", group="환율", sym="DX-Y.NYB", dec=2, mkt="FX"),
    dict(name="USD/KRW", group="환율", sym="KRW=X", dec=2, mkt="FX"),
    dict(name="USD/JPY", group="환율", sym="JPY=X", dec=2, mkt="FX"),
    # 원자재
    dict(name="WTI 원유", group="원자재", sym="CL=F", dec=2, mkt="CL"),
    dict(name="금", group="원자재", sym="GC=F", dec=1, mkt="GC"),
    # 개별주식
    dict(name="삼성전자", group="개별주식", sym="005930.KS", dec=0, mkt="KR"),
    dict(name="SK하이닉스", group="개별주식", sym="000660.KS", dec=0, mkt="KR"),
    dict(name="엔비디아", group="개별주식", sym="NVDA", dec=2, mkt="US"),
    dict(name="앤트로픽 (ANT)", group="개별주식", sym="ANT", dec=2, mkt="US"),
    dict(name="소프트뱅크", group="개별주식", sym="9984.T", dec=0, mkt="JP"),
    dict(name="오라클", group="개별주식", sym="ORCL", dec=2, mkt="US"),
    # 변동성
    dict(name="VIX", group="변동성", sym="^VIX", dec=2, mkt="VIX"),
    # 코인
    dict(name="비트코인", group="코인", sym="BTC-USD", dec=0, mkt="CRYPTO"),
]

# 시장별 (시간대, 정규장 마감 시각). 그 시각 + 10분이 지난 날짜의 봉만 "마감된 봉"으로 인정.
# None은 하루가 끝나는 자정(24시간 거래 자산).
MARKETS = {
    "KR": ("Asia/Seoul", dt.time(15, 30)),
    "JP": ("Asia/Tokyo", dt.time(15, 30)),
    "US": ("America/New_York", dt.time(16, 0)),
    "VIX": ("America/New_York", dt.time(16, 15)),
    "CL": ("America/New_York", dt.time(14, 30)),  # WTI 정산 시각
    "GC": ("America/New_York", dt.time(13, 30)),  # 금 정산 시각
    "FX": ("America/New_York", dt.time(16, 0)),   # 외환은 뉴욕 오후 4시 기준
    "CRYPTO": ("UTC", None),
}
SESSION_BUFFER = dt.timedelta(minutes=10)


def session_done(d, mkt, now):
    tzname, t = MARKETS[mkt]
    tz = ZoneInfo(tzname)
    if t is None:
        end = dt.datetime.combine(d + dt.timedelta(days=1), dt.time(0), tz)
    else:
        end = dt.datetime.combine(d, t, tz)
    return end + SESSION_BUFFER <= now


# ---------- 데이터 수신 ----------
def fetch_yf(sym):
    last_err = None
    for i in range(3):
        try:
            df = yf.Ticker(sym).history(period="5y", interval="1d", auto_adjust=False)
            if df is not None and not df.empty:
                return df[["Open", "High", "Low", "Close"]]
        except Exception as e:  # noqa: BLE001
            last_err = e
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"데이터 수신 실패: {last_err or '빈 데이터'}")


def fetch_ecos():
    """한국은행 ECOS: 시장금리(일별) 국고채 3년. 환경변수 ECOS_API_KEY 필요."""
    key = os.environ.get("ECOS_API_KEY", "").strip()
    if not key:
        raise RuntimeError("ECOS_API_KEY가 설정되지 않았어요")
    today = dt.datetime.now(KST).date()
    start = (today - dt.timedelta(days=1900)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")
    url = (
        f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/3000/"
        f"817Y002/D/{start}/{end}/010200000"
    )
    j = requests.get(url, timeout=30).json()
    rows = j.get("StatisticSearch", {}).get("row")
    if not rows:
        raise RuntimeError(f"ECOS 응답 오류: {str(j)[:150]}")
    s = pd.Series(
        {
            pd.to_datetime(r["TIME"], format="%Y%m%d"): float(r["DATA_VALUE"])
            for r in rows
            if r.get("DATA_VALUE") not in (None, "")
        }
    ).sort_index()
    # ECOS는 일별 종가만 제공 -> 시가=전일 종가, 고가/저가=시가·종가 중 큰/작은 값 (꼬리 없는 근사 캔들)
    o = s.shift(1).fillna(s)
    both = pd.concat([o, s], axis=1)
    return pd.DataFrame({"Open": o, "High": both.max(axis=1), "Low": both.min(axis=1), "Close": s})


FLOW_URL = "https://m.stock.naver.com/api/index/KOSPI/trend?bizdate={d}"
FLOW_HEADERS = {
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
    "Referer": "https://m.stock.naver.com/",
    "Accept": "application/json",
}
_SUBJECTS = {"p": ("personal", "individual", "retail"), "f": ("foreign",), "i": ("institution", "organ", "orgn")}


def _to_num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.replace(",", "").replace("+", "").strip())
        except ValueError:
            return None
    return None


def _records(obj):
    """JSON 어디에 있든 개인·외국인·기관 값을 모두 가진 dict를 찾아 (날짜 또는 None, [개인, 외국인, 기관]) 목록으로 반환."""
    out = []
    if isinstance(obj, dict):
        cands = {"p": [], "f": [], "i": []}
        for k, v in obj.items():
            lk, num = str(k).lower(), _to_num(v)
            if num is None:
                continue
            for sub, keys in _SUBJECTS.items():
                if any(t in lk for t in keys):
                    cands[sub].append((lk, num))
        if all(cands.values()):
            def pick(c):  # value/net/amount 같은 이름을 우선
                pref = [x for x in c if any(t in x[0] for t in ("value", "net", "amount", "trade"))]
                return (pref or c)[0][1]
            date = None
            for k in ("bizdate", "date", "tradedate", "localtradedat"):
                for kk in obj:
                    if str(kk).lower() == k:
                        m = re.search(r"(\d{4})-?(\d{2})-?(\d{2})", str(obj[kk]))
                        if m:
                            date = dt.date(int(m[1]), int(m[2]), int(m[3]))
                            break
                if date:
                    break
            return [(date, [pick(cands["p"]), pick(cands["f"]), pick(cands["i"])])]
        for v in obj.values():
            out += _records(v)
    elif isinstance(obj, list):
        for v in obj:
            out += _records(v)
    return out


def _flow_day(d):
    """하루치 응답(JSON, 원문). 네이버 모바일 API는 과거 날짜(bizdate) 조회가 됩니다."""
    url = FLOW_URL.format(d=d.strftime("%Y%m%d"))
    last = "알 수 없음"
    for i in range(3):
        try:
            r = requests.get(url, headers=FLOW_HEADERS, timeout=20)
            if r.status_code == 200:
                return r.json(), r.text
            last = f"HTTP {r.status_code}"
        except Exception as e:  # noqa: BLE001
            last = str(e)[:80]
        time.sleep(1 + i)
    raise RuntimeError(last)


def fetch_naver_flow(start, end):
    """start~end 사이 평일을 하루씩 조회해 {날짜: [개인, 외국인, 기관계]} 반환 (단위는 응답 그대로)."""
    days = [x.date() for x in pd.bdate_range(start + dt.timedelta(days=1), end - dt.timedelta(days=1))]
    if not days:
        raise RuntimeError("조회할 날짜가 없어요")

    # 1) 응답 형식 점검: 해석이 안 되면 바로 중단하고 원문 일부를 오류로 표시
    try:
        probe, raw = _flow_day(days[-1])
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"수급 API 접속 실패: {e}")
    print("[DIAG] 수급 응답 샘플:", raw[:300].replace("\n", " "))
    if not _records(probe):
        raise RuntimeError(f"수급 API 응답을 해석하지 못했어요: {raw[:110]}")

    # 2) 전체 기간 수집
    def work(d):
        try:
            j, _ = _flow_day(d)
            return d, _records(j)
        except Exception:  # noqa: BLE001
            return d, None

    found, bad = {}, 0
    with ThreadPoolExecutor(max_workers=4) as ex:
        for d, recs in ex.map(work, days):
            if recs is None:
                bad += 1
                continue
            for rd, vals in recs:  # 응답에 날짜가 있으면 그 날짜 기준, 없으면 조회한 날짜
                found.setdefault(rd or d, (vals, rd is not None))
    if bad > len(days) * 0.3:
        raise RuntimeError(f"수급 조회 실패가 너무 많아요 ({bad}/{len(days)}일)")

    # 3) 휴장일에 직전 거래일 값이 그대로 돌아오는 경우 제거 (날짜 표기가 없는 응답만 해당)
    rows, prev = {}, None
    for d in sorted(found):
        vals, dated = found[d]
        if not dated and prev is not None and vals == prev:
            continue
        rows[d], prev = vals, vals
    return rows


_FLOW_CACHE = {}


def flow_daily():
    """2년 전(=0) 이후 전일까지 일별 누적 순매수(조원) DataFrame(p/f/i). 두 수급 차트가 공유하며 수집은 1회만."""
    if "v" not in _FLOW_CACHE:
        try:
            now_k = dt.datetime.now(KST)
            today = now_k.date()
            start = (pd.Timestamp(today) - pd.DateOffset(years=2)).date()
            # 정규장(15:30) 마감 후 16:00 이후면 당일 수급까지, 그 전이면 전 거래일까지
            last_day = today if now_k.time() >= dt.time(16, 0) else today - dt.timedelta(days=1)
            rows = {d: v for d, v in fetch_naver_flow(start, last_day + dt.timedelta(days=1)).items() if start < d <= last_day}
            if len(rows) < 100:
                raise RuntimeError(f"수급 데이터가 부족해요 ({len(rows)}일)")
            first = min(rows)
            if (first - start).days > 14:
                raise RuntimeError(f"2년치 수급을 다 못 가져왔어요 (가장 오래된 날짜 {first})")
            df = pd.DataFrame.from_dict(rows, orient="index", columns=["p", "f", "i"]).sort_index()
            df.index = pd.DatetimeIndex(df.index)
            med = float(df.abs().median().max())  # 억원이면 수천, 백만원이면 수십만, 원이면 수천억 이상
            div = 1.0 if med < 50_000 else (100.0 if med < 5e7 else 1e8)
            print(f"[DIAG] 수급 일별 규모 중앙값 {med:,.0f} -> 억원 환산 나누기 {div:g}")
            _FLOW_CACHE["v"] = ("ok", start, (df / div).cumsum() / 10000)  # 억원 -> 조원
        except Exception as e:  # noqa: BLE001
            _FLOW_CACHE["v"] = ("err", e, None)
    state, a, b = _FLOW_CACHE["v"]
    if state == "err":
        raise a
    return a, b


def build_flow(a):
    """개인·외국인·기관계 일별 누적 순매수(조원)."""
    start, cum = flow_daily()
    t = [start.strftime("%Y-%m-%d")] + [d.strftime("%Y-%m-%d") for d in cum.index]
    ser = {k: [0.0] + [round(float(x), 3) for x in cum[k]] for k in ("p", "f", "i")}
    return {
        "kind": "flow",
        "start": t[0],
        "asof": t[-1],
        "last": {k: ser[k][-1] for k in ser},
        "chg": {k: round(float(cum[k].iloc[-1] - cum[k].iloc[-2]), 3) for k in ("p", "f", "i")},  # 최신일 순매수 = 전일 대비 증감
        "series": {"t": t, **ser},
    }


def build_flow_foreign(a):
    """외국인 코스피 누적 순매수를 주간(금요일 기준 주) 값으로 표본화 + 4주 이동평균."""
    start, cum = flow_daily()
    f = cum["f"]
    wk = f.index.to_period("W-FRI")
    last_day = f.index.to_series().groupby(wk).max()  # 주의 마지막 실제 거래일
    wval = f.groupby(wk).last()
    t = [start.strftime("%Y-%m-%d")] + [pd.Timestamp(d).strftime("%Y-%m-%d") for d in last_day.values]
    v = pd.Series([0.0] + [float(x) for x in wval.values])
    ma4 = v.rolling(4).mean()
    return {
        "kind": "fweekly",
        "start": t[0],
        "asof": t[-1],
        "last": {"v": round(float(v.iloc[-1]), 3), "d": round(float(f.iloc[-1] - f.iloc[-2]), 3), "ma4": None if pd.isna(ma4.iloc[-1]) else round(float(ma4.iloc[-1]), 3)},
        "series": {
            "t": t,
            "v": [round(float(x), 3) for x in v],
            "ma4": [None if pd.isna(x) else round(float(x), 3) for x in ma4],
        },
    }


# ---------- 가공 ----------
def clean(df, mkt):
    """정렬/결측 처리 후, 정규장 마감이 끝나지 않은 봉(진행 중인 봉)만 제거."""
    df = df.copy()
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)  # 거래소 현지 날짜 유지
    df.index = df.index.normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["Close"])
    for c in ("Open", "High", "Low"):
        df[c] = df[c].fillna(df["Close"])
    if mkt:
        now = dt.datetime.now(dt.timezone.utc)
        while len(df) and not session_done(df.index[-1].date(), mkt, now):
            df = df.iloc[:-1]
    if len(df) < 2:
        raise RuntimeError("종가 데이터가 부족해요")
    return df


def to_weekly(df):
    wk = df.index.to_period("W-FRI")
    g = df.groupby(wk)
    w = g.agg(
        Open=("Open", "first"),
        High=("High", "max"),
        Low=("Low", "min"),
        Close=("Close", "last"),
    )
    # 주봉 날짜는 그 주의 마지막 실제 거래일로 표기 (미래 날짜 방지)
    w.index = pd.DatetimeIndex(df.index.to_series().groupby(wk).max().values)
    return w


def indicators(d):
    d = d.copy()
    c = d["Close"]
    for n in (5, 20, 60, 120):
        d[f"ma{n}"] = c.rolling(n).mean()
    m = c.rolling(20).mean()
    s = c.rolling(20).std(ddof=0)
    d["bb_u"], d["bb_l"] = m + 2 * s, m - 2 * s
    return d


def pack(d):
    """지표는 전체 구간으로 계산한 뒤, 최근 2년치를 내보냄 (화면 기본은 6개월)."""
    d = d[d.index >= d.index.max() - pd.DateOffset(years=2)]

    def r(s):
        return [None if pd.isna(x) else round(float(x), 4) for x in s]

    return {
        "t": [x.strftime("%Y-%m-%d") for x in d.index],
        "o": r(d["Open"]), "h": r(d["High"]), "l": r(d["Low"]), "c": r(d["Close"]),
        "ma5": r(d["ma5"]), "ma20": r(d["ma20"]), "ma60": r(d["ma60"]), "ma120": r(d["ma120"]),
        "bb_u": r(d["bb_u"]), "bb_l": r(d["bb_l"]),
    }


def build(a):
    if a.get("src") == "naver_flow":
        return build_flow(a)
    if a.get("src") == "naver_flow_foreign":
        return build_flow_foreign(a)
    is_ecos = a.get("src") == "ecos"
    df = fetch_ecos() if is_ecos else fetch_yf(a["sym"])
    df = clean(df, a.get("mkt"))
    unit = a.get("unit", "price")
    if unit == "yield" and df["Close"].max() > 20:  # 10배로 표기되는 경우 보정
        df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]] / 10

    last, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
    if unit == "yield":
        chg, cu = (last - prev) * 100, "bp"
    else:
        chg, cu = (last / prev - 1) * 100, "%"

    return {
        "kind": "candle",
        "note": "한국은행은 일별 종가만 제공해서 시가는 전일 종가로, 고가·저가는 시가와 종가로 만든 캔들이에요 (꼬리 없음)" if is_ecos else None,
        "last": round(last, 4),
        "chg": round(chg, 2),
        "cu": cu,
        "asof": df.index[-1].strftime("%Y-%m-%d"),
        "d": pack(indicators(df)),
        "w": pack(indicators(to_weekly(df))),
    }


# ---------- 실행 ----------
def main():
    items, fails = [], 0
    for a in ASSETS:
        item = {"name": a["name"], "group": a["group"], "dec": a["dec"], "unit": a.get("unit", "price")}
        try:
            item.update(build(a))
            print(f"OK   {a['name']} ({item['asof']})")
        except Exception as e:  # noqa: BLE001
            fails += 1
            item["error"] = str(e)[:200]
            print(f"FAIL {a['name']}: {e}", file=sys.stderr)
        items.append(item)
        time.sleep(0.5)

    if fails == len(ASSETS):
        sys.exit("모든 종목 수신에 실패했어요")

    generated = dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    payload = json.dumps({"generated": generated, "items": items}, ensure_ascii=False, allow_nan=False)
    payload = payload.replace("</", "<\\/")

    out = Path("site")
    out.mkdir(exist_ok=True)
    (out / "index.html").write_text(HTML.replace("__DATA__", payload), encoding="utf-8")
    print(f"완료: {len(ASSETS) - fails}/{len(ASSETS)}개 종목, 생성 {generated} KST")


HTML = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light">
<title>데일리 매크로 리포트</title>
<style>
:root{--bg:#ffffff;--fg:#16181d;--sub:#6b7280;--line:#dcdde0;--chip:#e9eaed;--on:#16181d;--on-fg:#fff;--up:#d6322b;--down:#1c6fd1}
*{box-sizing:border-box}
html{color-scheme:light}
html,body{height:100%;margin:0}
body{background:var(--bg);color:var(--fg);font-family:-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR","Segoe UI",sans-serif;display:flex;flex-direction:column;height:100dvh;padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom);font-variant-numeric:tabular-nums}
header{padding:10px 14px 8px;border-bottom:1px solid var(--line)}
.top{display:flex;justify-content:space-between;align-items:baseline;gap:8px}
.top .home{font:inherit;font-size:15px;font-weight:700;background:none;border:0;padding:0;color:var(--fg);cursor:pointer;text-align:left}
.top span{font-size:12px;color:var(--sub)}
.ctl{display:flex;gap:6px;margin-top:8px;align-items:center}
.ctl button{font:inherit;font-size:13px;border:0;border-radius:8px;padding:6px 11px;background:var(--chip);color:var(--fg)}
.ctl button.on{background:var(--on);color:var(--on-fg)}
.ctl .sp{flex:1}
.ctl .off{display:none}
.hide{display:none!important}
.vc{display:flex;gap:6px}
.ctl .pos{font-size:12px;color:var(--sub);min-width:38px;text-align:center}
#track{transition:opacity .16s ease;flex:1;display:flex;overflow-x:auto;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;scrollbar-width:none}
#track::-webkit-scrollbar{display:none}
.slide{flex:0 0 100%;scroll-snap-align:start;scroll-snap-stop:always;overflow-y:auto;padding:14px 14px 20px}
.grp{font-size:12px;color:var(--sub);margin:14px 0 4px}
.slide>.grp:first-child{margin-top:0}
h2{margin:2px 0 6px;font-size:22px;font-weight:700;letter-spacing:-.01em}
.px{font-size:30px;font-weight:700;letter-spacing:-.02em}
.px .c{font-size:16px;margin-left:8px;font-weight:600}
.sub{font-size:12px;color:var(--sub)}
.up{color:var(--up)}.down{color:var(--down)}
.chart{height:min(58dvh,520px);min-height:260px;margin-top:12px}
.legend{font-size:12px;margin-top:8px;display:flex;gap:12px;flex-wrap:wrap}
.row{display:grid;grid-template-columns:1fr auto 84px;gap:8px;align-items:baseline;padding:9px 0;border-bottom:1px solid var(--line);font-size:15px}
.row small{color:var(--sub);font-size:11px;margin-left:6px}
.row .v{font-weight:600}
.row .c{text-align:right;font-size:13px}
.row .sub{grid-column:2/4;text-align:right}
.row.flow{grid-template-columns:1fr}
.fl{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;margin-top:2px}
.fl.big{font-size:16px;margin:8px 0 4px;gap:16px}
.fl b{font-weight:600}
.dl{display:block;font-size:12px;font-weight:500;margin-top:1px}
.nchips{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0 4px}
.nchips button,.nrefresh{font:inherit;font-size:13px;border:0;border-radius:8px;padding:6px 11px;background:var(--chip);color:var(--fg)}
.nchips button.on{background:var(--on);color:var(--on-fg)}
.nrefresh{margin-left:6px;padding:3px 9px;font-size:12px}
.ncard{border:1px solid var(--line);border-radius:12px;padding:12px 13px;margin:10px 0;cursor:pointer}
.ncard .tp{font-size:11px;color:var(--sub)}
.ncard h3{font-size:15px;line-height:1.4;margin:3px 0 4px;font-weight:650}
.ncard .sm{font-size:13px;line-height:1.5}
.ncard .meta{font-size:11px;color:var(--sub);margin-top:7px;display:flex;gap:6px;flex-wrap:wrap}
.ncard .more{margin-left:auto;color:var(--down)}
.ncard .dt{display:none;margin-top:10px;padding-top:10px;border-top:1px solid var(--line);font-size:13px;line-height:1.55}
.ncard.open .dt{display:block}
.ncard .dt p{margin:0 0 8px}
.rel a,.orig{display:block;color:var(--fg);text-decoration:none;padding:6px 0;border-bottom:1px solid var(--line)}
.rel small{color:var(--sub)}
.orig{color:var(--down);border:0;font-weight:600}
</style>
</head>
<body>
<header>
  <div class="top"><button class="home" id="home">데일리 매크로 리포트</button><span id="gen"></span></div>
  <div class="ctl">
    <span class="vc" id="vc"><button data-tf="d">일봉</button><button data-tf="w">주봉</button></span>
    <span class="sp"></span>
    <button id="prev" aria-label="이전">‹</button><span class="pos" id="pos">1/1</span><button id="next" aria-label="다음">›</button>
  </div>
  <div class="ctl" id="rc">
    <button data-rng="3">3개월</button><button data-rng="6">6개월</button><button data-rng="12">1년</button><button data-rng="24">2년</button>
    <span class="sp"></span><button id="pan">차트 이동</button>
  </div>
</header>
<main id="track"></main>
<script src="https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"></script>
<script>
const D = __DATA__;
const items = D.items;
const cs = getComputedStyle(document.documentElement);
const C = n => cs.getPropertyValue(n).trim();
const $ = s => document.querySelector(s);
const track = $('#track');
let tf = 'd', showMA = true, showBB = true, rng = 6, panMode = false;
const charts = {};
// 이동평균 5/20/60/120: 파랑/빨강/검정/노랑, 볼린저 상한 파랑·하한 빨강
const MA_COLORS = ['#1c6fd1', '#e03131', '#000000', '#f2b600'];
const BB_UP = '#1c6fd1', BB_LO = '#e03131';
const FLOW = [['개인', 'p', '#e8590c'], ['외국인', 'f', '#1c6fd1'], ['기관계', 'i', '#2f9e44']];
const sgn = v => v > 0 ? '+' : v < 0 ? '-' : '';
const dayChg = v => v == null ? '' : `<small class="dl ${dirCls(v)}">전일 대비 ${sgn(v)}${fmt(Math.abs(v), 2)}조</small>`;
const isFlow = a => a.kind === 'flow' || a.kind === 'fweekly';
const FW_COLOR = '#1c6fd1', FW_MA = '#f08c00';
const fwTxt = (a, big) => `<div class="fl${big ? ' big' : ''}"><span><i style="color:${FW_COLOR};font-style:normal">●</i> 누적 <b class="${dirCls(a.last.v)}">${sgn(a.last.v)}${fmt(Math.abs(a.last.v), 1)}조</b>${big ? dayChg(a.last.d) : ''}</span>` +
  (a.last.ma4 == null ? '' : `<span><i style="color:${FW_MA};font-style:normal">●</i> 4주 이평 <b class="${dirCls(a.last.ma4)}">${sgn(a.last.ma4)}${fmt(Math.abs(a.last.ma4), 1)}조</b></span>`) + '</div>';
const flowTxt = (a, big) => `<div class="fl${big ? ' big' : ''}">` + FLOW.map(([l, k, c]) =>
  `<span><i style="color:${c};font-style:normal">●</i> ${l} <b class="${dirCls(a.last[k])}">${sgn(a.last[k])}${fmt(Math.abs(a.last[k]), 1)}조</b>${big ? dayChg(a.chg && a.chg[k]) : ''}</span>`).join('') + '</div>';

const fmt = (v, dec) => v == null ? '-' : v.toLocaleString('ko-KR', {minimumFractionDigits: dec, maximumFractionDigits: dec});
const dirCls = v => v > 0 ? 'up' : v < 0 ? 'down' : '';
const arrow = v => v > 0 ? '▲' : v < 0 ? '▼' : '–';
const chgTxt = a => `${arrow(a.chg)} ${fmt(Math.abs(a.chg), a.cu === 'bp' ? 1 : 2)}${a.cu}`;
const priceTxt = a => fmt(a.last, a.dec) + (a.unit === 'yield' ? '%' : '');

$('#gen').textContent = D.generated + ' 생성 · 마감 종가 기준';

function summarySlide() {
  let h = '<h2>마감 종가 요약</h2>';
  [...new Set(items.map(i => i.group))].forEach(g => {
    h += `<div class="grp">${g}</div>`;
    items.forEach((a, i) => {
      if (a.group !== g) return;
      h += a.error
        ? `<div class="row" data-go="${i + 1}"><span>${a.name}</span><span class="sub">데이터 없음</span></div>`
        : a.kind === 'fweekly'
        ? `<div class="row flow" data-go="${i + 1}"><span>${a.name}<small>${a.start.slice(2)} = 0</small></span>${fwTxt(a, false)}</div>`
        : a.kind === 'flow'
        ? `<div class="row flow" data-go="${i + 1}"><span>${a.name}<small>${a.start.slice(2)} = 0</small></span>${flowTxt(a, false)}</div>`
        : `<div class="row" data-go="${i + 1}"><span>${a.name}<small>${a.asof.slice(5)}</small></span><span class="v">${priceTxt(a)}</span><span class="c ${dirCls(a.chg)}">${chgTxt(a)}</span></div>`;
    });
  });
  h += `<div class="grp">뉴스</div><div class="row" data-go="${items.length + 1}"><span>최신 뉴스</span><span class="sub" id="newsHint">불러오는 중…</span></div>`;
  return h;
}

function assetSlide(a, i) {
  if (a.error) return `<div class="grp">${a.group}</div><h2>${a.name}</h2><p class="sub">데이터를 가져오지 못했어요.<br>${a.error}</p>`;
  if (a.kind === 'fweekly') return `<div class="grp">${a.group}</div><h2>${a.name}</h2>${fwTxt(a, true)}
    <div class="sub">${a.start} = 0 기준 · 주간 값(주 마지막 거래일) · ${a.asof}까지 · 단위 조원</div>
    <div class="chart" id="ch${i}"></div><div class="legend" id="lg${i}"></div>`;
  if (a.kind === 'flow') return `<div class="grp">${a.group}</div>${a.group}</div><h2>${a.name}</h2>${flowTxt(a, true)}
    <div class="sub">${a.start} = 0 기준 · ${a.asof}까지 · 단위 조원</div>
    <div class="chart" id="ch${i}"></div><div class="legend" id="lg${i}"></div>`;
  return `<div class="grp">${a.group}</div><h2>${a.name}</h2>
    <div class="px">${priceTxt(a)}<span class="c ${dirCls(a.chg)}">${chgTxt(a)}</span></div>
    <div class="sub">${a.asof} 종가 기준</div>${a.note ? `<div class="sub">${a.note}</div>` : ''}
    <div class="chart" id="ch${i}"></div><div class="legend" id="lg${i}"></div>`;
}

track.innerHTML = `<section class="slide">${summarySlide()}</section>` +
  items.map((a, i) => `<section class="slide">${assetSlide(a, i)}</section>`).join('') +
  `<section class="slide"><div id="newsbox"><h2>최신 뉴스</h2><p class="sub">불러오는 중…</p></div></section>`;

function makeChart(a, el) {
  const up = C('--up'), down = C('--down');
  const chart = LightweightCharts.createChart(el, {
    width: el.clientWidth, height: el.clientHeight,
    layout: {background: {color: 'transparent'}, textColor: C('--sub')},
    grid: {vertLines: {color: C('--line')}, horzLines: {color: C('--line')}},
    rightPriceScale: {borderColor: C('--line')},
    timeScale: {borderColor: C('--line')},
    handleScroll: false, handleScale: false,
  });
  const main = a.kind === 'line'
    ? chart.addLineSeries({color: '#0ca678', lineWidth: 2})
    : chart.addCandlestickSeries({upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down});
  const lo = {lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false};
  return {
    chart, main, el,
    ma5: chart.addLineSeries({...lo, color: MA_COLORS[0]}),
    ma20: chart.addLineSeries({...lo, color: MA_COLORS[1]}),
    ma60: chart.addLineSeries({...lo, color: MA_COLORS[2]}),
    ma120: chart.addLineSeries({...lo, color: MA_COLORS[3]}),
    bbu: chart.addLineSeries({...lo, color: BB_UP, lineStyle: 2}),
    bbl: chart.addLineSeries({...lo, color: BB_LO, lineStyle: 2}),
  };
}

function makeFlowChart(a, el) {
  const chart = LightweightCharts.createChart(el, {
    width: el.clientWidth, height: el.clientHeight,
    layout: {background: {color: 'transparent'}, textColor: C('--sub')},
    grid: {vertLines: {color: C('--line')}, horzLines: {color: C('--line')}},
    rightPriceScale: {borderColor: C('--line')},
    timeScale: {borderColor: C('--line')},
    handleScroll: false, handleScale: false,
  });
  FLOW.forEach(([l, k, c], n) => {
    const sr = chart.addLineSeries({color: c, lineWidth: 2, priceLineVisible: false, lastValueVisible: true, crosshairMarkerVisible: false,
      priceFormat: {type: 'price', precision: 1, minMove: 0.1}});
    sr.setData(a.series.t.map((t, j) => ({time: t, value: a.series[k][j]})));
    if (n === 0) sr.createPriceLine({price: 0, color: C('--sub'), lineWidth: 1, lineStyle: 2, axisLabelVisible: false});
  });
  chart.timeScale().fitContent();
  return {chart, el};
}

function makeFwChart(a, el) {
  const chart = LightweightCharts.createChart(el, {
    width: el.clientWidth, height: el.clientHeight,
    layout: {background: {color: 'transparent'}, textColor: C('--sub')},
    grid: {vertLines: {color: C('--line')}, horzLines: {color: C('--line')}},
    rightPriceScale: {borderColor: C('--line')},
    timeScale: {borderColor: C('--line')},
    handleScroll: false, handleScale: false,
  });
  const fmtOpt = {type: 'price', precision: 1, minMove: 0.1};
  const main = chart.addLineSeries({color: FW_COLOR, lineWidth: 2, priceLineVisible: false, crosshairMarkerVisible: false,
    pointMarkersVisible: true, pointMarkersRadius: 3, priceFormat: fmtOpt});
  const ma = chart.addLineSeries({color: FW_MA, lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, priceFormat: fmtOpt});
  const t = a.series.t;
  main.setData(t.map((x, j) => ({time: x, value: a.series.v[j]})));
  ma.setData(t.map((x, j) => a.series.ma4[j] == null ? null : {time: x, value: a.series.ma4[j]}).filter(Boolean));
  main.createPriceLine({price: 0, color: C('--sub'), lineWidth: 1, lineStyle: 2, axisLabelVisible: false});
  chart.timeScale().fitContent();
  return {chart, el};
}

function applyRange(s, a) {
  const t = a[tf].t;
  if (!t.length) return;
  const last = t[t.length - 1];
  const d = new Date(last + 'T00:00:00Z');
  d.setUTCMonth(d.getUTCMonth() - rng);
  try { s.chart.timeScale().setVisibleRange({from: d.toISOString().slice(0, 10), to: last}); }
  catch (e) { s.chart.timeScale().fitContent(); }
}

function setData(s, a) {
  const d = a[tf], t = d.t;
  const line = k => t.map((x, i) => d[k][i] == null ? null : {time: x, value: d[k][i]}).filter(Boolean);
  s.main.setData(a.kind === 'line'
    ? line('c')
    : t.map((x, i) => ({time: x, open: d.o[i], high: d.h[i], low: d.l[i], close: d.c[i]})));
  ['ma5', 'ma20', 'ma60', 'ma120'].forEach(k => s[k].setData(showMA ? line(k) : []));
  s.bbu.setData(showBB ? line('bb_u') : []);
  s.bbl.setData(showBB ? line('bb_l') : []);
  applyRange(s, a);
}

function legendHtml() {
  const u = tf === 'd' ? '일' : '주';
  return (showMA ? [5, 20, 60, 120].map((n, k) => `<span style="color:${MA_COLORS[k]}">● ${n}${u}</span>`).join('') : '') +
         (showBB ? `<span style="color:${BB_UP}">● BB 상한</span><span style="color:${BB_LO}">● BB 하한</span>` : '') +
         (tf === 'w' ? '<span class="sub">마지막 주봉은 진행 중</span>' : '');
}

function applyAll() {
  items.forEach((a, i) => {
    if (a.error || !charts[i] || isFlow(a)) return;
    setData(charts[i], a);
    $('#lg' + i).innerHTML = legendHtml();
  });
  document.querySelectorAll('[data-tf]').forEach(b => b.classList.toggle('on', b.dataset.tf === tf));
  document.querySelectorAll('[data-rng]').forEach(b => b.classList.toggle('on', +b.dataset.rng === rng));
}

if (typeof LightweightCharts === 'undefined') {
  document.querySelectorAll('.chart').forEach(e => { e.innerHTML = '<p class="sub">차트 라이브러리를 불러오지 못했어요. 연결을 확인하고 새로고침해 주세요.</p>'; });
} else {
  items.forEach((a, i) => {
    if (a.error) return;
    const el = document.getElementById('ch' + i);
    charts[i] = a.kind === 'flow' ? makeFlowChart(a, el) : a.kind === 'fweekly' ? makeFwChart(a, el) : makeChart(a, el);
    if (a.kind === 'fweekly') $('#lg' + i).innerHTML = `<span style="color:${FW_COLOR}">● 외국인 누적(주간)</span><span style="color:${FW_MA}">● 4주 이동평균</span><span class="sub">마지막 점은 진행 중인 주</span>`;
    if (a.kind === 'flow') $('#lg' + i).innerHTML = FLOW.map(([l, k, c]) => `<span style="color:${c}">● ${l}</span>`).join('') + '<span class="sub">2년 전 = 0 기준 누적</span>';
  });
}
applyAll();

// 컨트롤
document.querySelectorAll('[data-tf]').forEach(b => b.onclick = () => { tf = b.dataset.tf; applyAll(); });
document.querySelectorAll('[data-rng]').forEach(b => b.onclick = () => { rng = +b.dataset.rng; applyAll(); });
$('#pan').onclick = () => { panMode = !panMode; applyPan(); };

// 차트 이동 모드: 켜면 차트를 끌어서 날짜 구간을 옮기고 핀치로 확대/축소 (이때 좌우 스와이프는 잠김)
function applyPan() {
  const it = items[cur - 1] || {};
  const chartPage = cur > 0 && cur < total - 1 && !isFlow(it) && !it.error;
  track.style.overflowX = (panMode && chartPage) ? 'hidden' : '';
  $('#pan').classList.toggle('on', panMode);
  $('#pan').textContent = panMode ? '이동 중 · 스와이프 잠금' : '차트 이동';
  Object.entries(charts).forEach(([i, s]) => {
    if (isFlow(items[i])) return;
    s.chart.applyOptions({
      handleScroll: panMode ? {mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false} : false,
      handleScale: panMode ? {mouseWheel: true, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true} : false,
    });
  });
}

// 슬라이드 이동
let cur = 0;
const total = items.length + 2;  // 요약 + 종목들 + 뉴스
const go = n => track.scrollTo({left: Math.max(0, Math.min(total - 1, n)) * track.clientWidth, behavior: 'smooth'});
track.addEventListener('scroll', () => {
  const n = Math.round(track.scrollLeft / track.clientWidth);
  if (n !== cur) { cur = n; $('#pos').textContent = `${cur + 1}/${total}`; syncCtl(); }
}, {passive: true});
$('#pos').textContent = `1/${total}`;
const syncCtl = () => {
  const it = items[cur - 1] || {};
  const chartPage = cur > 0 && cur < total - 1 && !isFlow(it) && !it.error;
  $('#vc').classList.toggle('off', !chartPage);
  $('#rc').classList.toggle('hide', !chartPage);
  applyPan();
};
syncCtl();
// 한 번에 이동(제목 → 1페이지, 요약표 → 해당 종목): 중간 슬라이드를 지나지 않고 페이드로 전환.
// 좌우 스와이프와 ‹ › 버튼은 기존 슬라이드 애니메이션을 유지.
let jumping = false;
function jump(n) {
  n = Math.max(0, Math.min(total - 1, n));
  if (jumping || n === cur) return;
  jumping = true;
  track.style.opacity = '0';
  setTimeout(() => {
    track.scrollLeft = n * track.clientWidth;
    cur = n;
    $('#pos').textContent = `${cur + 1}/${total}`;
    syncCtl();
    requestAnimationFrame(() => { track.style.opacity = '1'; jumping = false; });
  }, 170);
}
$('#home').onclick = () => jump(0);
$('#prev').onclick = () => go(cur - 1);
$('#next').onclick = () => go(cur + 1);
document.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') go(cur - 1); if (e.key === 'ArrowRight') go(cur + 1); });
document.querySelectorAll('[data-go]').forEach(r => r.onclick = () => jump(+r.dataset.go));

// ===== 뉴스 페이지 (news.json을 열 때마다 새로 읽고, 열려 있는 동안 5분마다 자동 갱신) =====
const esc = x => String(x == null ? '' : x).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const safeUrl = u => /^https?:\/\//.test(u || '') ? esc(u) : '#';
let news = null, newsTopic = '전체';
const openCards = new Set();
const ago = iso => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 1 ? '방금' : m < 60 ? `${m}분 전` : m < 1440 ? `${Math.floor(m / 60)}시간 전` : `${Math.floor(m / 1440)}일 전`;
};
const hhmm = iso => { const d = new Date(iso); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; };

function cardHtml(x) {
  const open = openCards.has(x.id);
  const rel = (x.related || []).map(r => `<a href="${safeUrl(r.link)}" target="_blank" rel="noopener">${esc(r.title)} <small>${esc(r.source)}</small></a>`).join('');
  return `<div class="ncard${open ? ' open' : ''}" data-id="${esc(x.id)}">
    <div class="tp">${esc(x.topic)}</div><h3>${esc(x.title)}</h3>
    ${x.summary ? `<div class="sm">${esc(x.summary)}</div>` : ''}
    <div class="meta"><span>${esc(x.source)}</span><span>${ago(x.time)}</span>${!x.summary && (x.related || []).length ? `<span>관련 기사 ${x.related.length}건</span>` : ''}<span class="more">${open ? '접기' : '자세히'}</span></div>
    <div class="dt">${x.detail ? `<p>${esc(x.detail)}</p>` : ''}${rel ? `<div class="sub">관련 기사</div><div class="rel">${rel}</div>` : ''}<a class="orig" href="${safeUrl(x.link)}" target="_blank" rel="noopener">원문 보기 ›</a></div>
  </div>`;
}

function renderNews() {
  const box = $('#newsbox');
  if (!news) {
    box.innerHTML = '<h2>최신 뉴스</h2><p class="sub">뉴스를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.</p><button class="nrefresh" id="nref">다시 불러오기</button>';
    $('#nref').onclick = loadNews;
    return;
  }
  const topics = ['전체', ...new Set(news.items.map(x => x.topic))];
  if (!topics.includes(newsTopic)) newsTopic = '전체';
  const list = news.items.filter(x => newsTopic === '전체' || x.topic === newsTopic);
  box.innerHTML = `<h2>최신 뉴스</h2>
    <div class="sub">${hhmm(news.generated)} 갱신 · 약 10분마다 자동 갱신${news.stale ? ' · 수집 지연 중(이전 결과)' : ''}<button class="nrefresh" id="nref">새로고침</button></div>
    <div class="nchips">${topics.map(t => `<button data-nt="${esc(t)}" class="${t === newsTopic ? 'on' : ''}">${esc(t)}</button>`).join('')}</div>
    ${list.map(cardHtml).join('') || '<p class="sub">표시할 뉴스가 없어요.</p>'}
    <p class="sub">${news.ai ? '요약은 헤드라인을 바탕으로 한 AI 요약이라 틀릴 수 있어요. 정확한 내용은 원문을 확인하세요.' : '요약 없이 헤드라인과 관련 기사만 보여줘요.'}</p>`;
  $('#nref').onclick = loadNews;
  box.querySelectorAll('[data-nt]').forEach(b => b.onclick = () => { newsTopic = b.dataset.nt; renderNews(); });
  box.querySelectorAll('.ncard').forEach(c => c.onclick = e => {
    if (e.target.closest('a')) return;
    const id = c.dataset.id;
    openCards.has(id) ? openCards.delete(id) : openCards.add(id);
    c.classList.toggle('open');
    c.querySelector('.more').textContent = c.classList.contains('open') ? '접기' : '자세히';
  });
}

async function loadNews() {
  try {
    const r = await fetch('news.json?t=' + Date.now(), {cache: 'no-store'});
    if (!r.ok) throw new Error(r.status);
    news = await r.json();
  } catch (e) { /* 이전 결과가 있으면 그대로 둠 */ }
  renderNews();
  const h = $('#newsHint');
  if (h) h.textContent = news ? `${news.items.length}건 · ${hhmm(news.generated)} 갱신` : '불러오지 못했어요';
}
loadNews();
setInterval(() => { if (!document.hidden) loadNews(); }, 5 * 60 * 1000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) loadNews(); });

window.addEventListener('resize', () => {
  Object.entries(charts).forEach(([i, s]) => {
    s.chart.applyOptions({width: s.el.clientWidth, height: s.el.clientHeight});
    if (isFlow(items[i])) s.chart.timeScale().fitContent(); else applyRange(s, items[i]);
  });
  track.scrollTo({left: cur * track.clientWidth});
});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
