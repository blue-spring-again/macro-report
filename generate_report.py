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
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

KST = dt.timezone(dt.timedelta(hours=9))

# 표시 순서 = 스와이프 순서
# sym: Yahoo Finance 심볼 / unit: "yield"면 금리(%), 등락은 bp로 표시 / crypto: 24시간 거래 자산
ASSETS = [
    dict(name="나스닥", group="주가지수", sym="^IXIC", dec=2),
    dict(name="코스피", group="주가지수", sym="^KS11", dec=2),
    dict(name="코스피 투자자별 누적 순매수", group="주가지수", src="naver_flow", dec=1),
    dict(name="코스닥150 (KODEX ETF)", group="주가지수", sym="229200.KS", dec=0),
    dict(name="니케이225", group="주가지수", sym="^N225", dec=2),
    dict(name="삼성전자", group="AI·테크", sym="005930.KS", dec=0),
    dict(name="SK하이닉스", group="AI·테크", sym="000660.KS", dec=0),
    dict(name="엔비디아", group="AI·테크", sym="NVDA", dec=2),
    dict(name="앤트로픽 (ANT)", group="AI·테크", sym="ANT", dec=2),
    dict(name="소프트뱅크", group="AI·테크", sym="9984.T", dec=0),
    dict(name="오라클", group="AI·테크", sym="ORCL", dec=2),
    dict(name="미국채 10년", group="금리", sym="^TNX", dec=3, unit="yield"),
    dict(name="한국채 3년", group="금리", src="ecos", dec=3, unit="yield"),
    dict(name="WTI 원유", group="원자재", sym="CL=F", dec=2),
    dict(name="금", group="원자재", sym="GC=F", dec=1),
    dict(name="달러인덱스", group="환율", sym="DX-Y.NYB", dec=2),
    dict(name="USD/KRW", group="환율", sym="KRW=X", dec=2),
    dict(name="USD/JPY", group="환율", sym="JPY=X", dec=2),
    dict(name="VIX", group="변동성", sym="^VIX", dec=2),
    dict(name="비트코인", group="코인", sym="BTC-USD", dec=0, crypto=True),
]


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
    return pd.DataFrame({"Open": s, "High": s, "Low": s, "Close": s})


def parse_flow_page(html):
    """네이버 금융 '투자자별 매매동향(일별)' 표에서 (날짜, [개인, 외국인, 기관계]) 추출. 단위: 억원."""
    ths = [re.sub(r"<[^>]+>|&nbsp;", "", t).strip() for t in re.findall(r"<th[^>]*>(.*?)</th>", html, re.S)]
    order = [t for t in ths if t in ("개인", "외국인", "기관계")]
    pos = {k: i + 1 for i, k in enumerate(order)} if len(order) == 3 and len(set(order)) == 3 else {"개인": 1, "외국인": 2, "기관계": 3}
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        tds = [re.sub(r"<[^>]+>|&nbsp;", "", t).strip() for t in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if len(tds) < 4 or not re.fullmatch(r"\d{2,4}\.\d{2}\.\d{2}", tds[0]):
            continue
        try:
            fmt = "%Y.%m.%d" if len(tds[0]) == 10 else "%y.%m.%d"
            d = dt.datetime.strptime(tds[0], fmt).date()
            vals = [float(tds[pos[k]].replace(",", "").replace("+", "")) for k in ("개인", "외국인", "기관계")]
        except (ValueError, IndexError):
            continue
        out.append((d, vals))
    return out


def fetch_naver_flow(start, end):
    """코스피(sosok=01) 일별 투자자별 순매수를 최신→과거 순으로 페이지를 넘기며 수집."""
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
    rows = {}
    for page in range(1, 101):
        url = f"https://finance.naver.com/sise/investorDealTrendDay.naver?bizdate={end.strftime('%Y%m%d')}&sosok=01&page={page}"
        r = requests.get(url, headers=headers, timeout=20)
        r.raise_for_status()
        r.encoding = "euc-kr"
        found = parse_flow_page(r.text)
        if not found:
            break
        before = len(rows)
        for d, v in found:
            rows.setdefault(d, v)
        if len(rows) == before or min(d for d, _ in found) <= start:
            break
        time.sleep(0.3)
    return rows


def build_flow(a):
    """2년 전(=0) 대비 전일까지 누적 순매수(조원)."""
    today = dt.datetime.now(KST).date()
    start = (pd.Timestamp(today) - pd.DateOffset(years=2)).date()
    rows = {d: v for d, v in fetch_naver_flow(start, today).items() if start < d < today}
    if len(rows) < 100:
        raise RuntimeError(f"수급 데이터가 부족해요 ({len(rows)}일)")
    first = min(rows)
    if (first - start).days > 14:
        raise RuntimeError(f"2년치 수급을 다 못 가져왔어요 (가장 오래된 날짜 {first})")
    df = pd.DataFrame.from_dict(rows, orient="index", columns=["p", "f", "i"]).sort_index()
    cum = df.cumsum() / 10000  # 억원 -> 조원
    t = [start.strftime("%Y-%m-%d")] + [d.strftime("%Y-%m-%d") for d in cum.index]
    ser = {k: [0.0] + [round(float(x), 3) for x in cum[k]] for k in ("p", "f", "i")}
    return {
        "kind": "flow",
        "start": t[0],
        "asof": t[-1],
        "last": {k: ser[k][-1] for k in ser},
        "series": {"t": t, **ser},
    }


# ---------- 가공 ----------
def clean(df, crypto):
    """정렬/결측 처리 후 당일(미완성) 봉을 제거."""
    df = df.copy()
    if getattr(df.index, "tz", None) is not None:
        df.index = df.index.tz_localize(None)  # 거래소 현지 날짜 유지
    df.index = df.index.normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df.dropna(subset=["Close"])
    for c in ("Open", "High", "Low"):
        df[c] = df[c].fillna(df["Close"])
    now = dt.datetime.now(dt.timezone.utc)
    # 비트코인은 UTC 기준 전일, 나머지는 한국 날짜 기준 오늘 이전 봉만 사용
    today = now.date() if crypto else now.astimezone(KST).date()
    df = df[df.index < pd.Timestamp(today)]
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
    """지표는 전체 구간으로 계산한 뒤, 최근 6개월만 잘라서 내보냄."""
    d = d[d.index >= d.index.max() - pd.DateOffset(months=6)]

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
    is_line = a.get("src") == "ecos"
    df = fetch_ecos() if is_line else fetch_yf(a["sym"])
    df = clean(df, a.get("crypto", False))
    unit = a.get("unit", "price")
    if unit == "yield" and df["Close"].max() > 20:  # 10배로 표기되는 경우 보정
        df[["Open", "High", "Low", "Close"]] = df[["Open", "High", "Low", "Close"]] / 10

    last, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
    if unit == "yield":
        chg, cu = (last - prev) * 100, "bp"
    else:
        chg, cu = (last / prev - 1) * 100, "%"

    return {
        "kind": "line" if is_line else "candle",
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
            item["error"] = str(e)[:120]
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
.vc{display:flex;gap:6px}
.ctl .pos{font-size:12px;color:var(--sub);min-width:38px;text-align:center}
#track{flex:1;display:flex;overflow-x:auto;scroll-snap-type:x mandatory;-webkit-overflow-scrolling:touch;overscroll-behavior-x:contain;scrollbar-width:none}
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
</style>
</head>
<body>
<header>
  <div class="top"><button class="home" id="home">데일리 매크로 리포트</button><span id="gen"></span></div>
  <div class="ctl">
    <span class="vc" id="vc"><button data-tf="d">일봉</button><button data-tf="w">주봉</button><button data-ind="ma">MA</button><button data-ind="bb">BB</button></span>
    <span class="sp"></span>
    <button id="prev" aria-label="이전">‹</button><span class="pos" id="pos">1/1</span><button id="next" aria-label="다음">›</button>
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
let tf = 'd', showMA = true, showBB = true;
const charts = {};
// 이동평균 5/20/60/120: 파랑/빨강/검정/노랑, 볼린저 상한 파랑·하한 빨강
const MA_COLORS = ['#1c6fd1', '#e03131', '#000000', '#f2b600'];
const BB_UP = '#1c6fd1', BB_LO = '#e03131';
const FLOW = [['개인', 'p', '#e8590c'], ['외국인', 'f', '#1c6fd1'], ['기관계', 'i', '#2f9e44']];
const sgn = v => v > 0 ? '+' : v < 0 ? '-' : '';
const flowTxt = (a, big) => `<div class="fl${big ? ' big' : ''}">` + FLOW.map(([l, k, c]) =>
  `<span><i style="color:${c};font-style:normal">●</i> ${l} <b class="${dirCls(a.last[k])}">${sgn(a.last[k])}${fmt(Math.abs(a.last[k]), 1)}조</b></span>`).join('') + '</div>';

const fmt = (v, dec) => v == null ? '-' : v.toLocaleString('ko-KR', {minimumFractionDigits: dec, maximumFractionDigits: dec});
const dirCls = v => v > 0 ? 'up' : v < 0 ? 'down' : '';
const arrow = v => v > 0 ? '▲' : v < 0 ? '▼' : '–';
const chgTxt = a => `${arrow(a.chg)} ${fmt(Math.abs(a.chg), a.cu === 'bp' ? 1 : 2)}${a.cu}`;
const priceTxt = a => fmt(a.last, a.dec) + (a.unit === 'yield' ? '%' : '');

$('#gen').textContent = D.generated + ' 생성 · 전일 종가 기준';

function summarySlide() {
  let h = '<h2>전일 종가 요약</h2>';
  [...new Set(items.map(i => i.group))].forEach(g => {
    h += `<div class="grp">${g}</div>`;
    items.forEach((a, i) => {
      if (a.group !== g) return;
      h += a.error
        ? `<div class="row" data-go="${i + 1}"><span>${a.name}</span><span class="sub">데이터 없음</span></div>`
        : a.kind === 'flow'
        ? `<div class="row flow" data-go="${i + 1}"><span>${a.name}<small>${a.start.slice(2)} = 0</small></span>${flowTxt(a, false)}</div>`
        : `<div class="row" data-go="${i + 1}"><span>${a.name}<small>${a.asof.slice(5)}</small></span><span class="v">${priceTxt(a)}</span><span class="c ${dirCls(a.chg)}">${chgTxt(a)}</span></div>`;
    });
  });
  return h;
}

function assetSlide(a, i) {
  if (a.error) return `<div class="grp">${a.group}</div><h2>${a.name}</h2><p class="sub">데이터를 가져오지 못했어요.<br>${a.error}</p>`;
  if (a.kind === 'flow') return `<div class="grp">${a.group}</div><h2>${a.name}</h2>${flowTxt(a, true)}
    <div class="sub">${a.start} = 0 기준 · ${a.asof}까지 · 단위 조원</div>
    <div class="chart" id="ch${i}"></div><div class="legend" id="lg${i}"></div>`;
  return `<div class="grp">${a.group}</div><h2>${a.name}</h2>
    <div class="px">${priceTxt(a)}<span class="c ${dirCls(a.chg)}">${chgTxt(a)}</span></div>
    <div class="sub">${a.asof} 종가 기준</div>
    <div class="chart" id="ch${i}"></div><div class="legend" id="lg${i}"></div>`;
}

track.innerHTML = `<section class="slide">${summarySlide()}</section>` +
  items.map((a, i) => `<section class="slide">${assetSlide(a, i)}</section>`).join('');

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

function setData(s, a) {
  const d = a[tf], t = d.t;
  const line = k => t.map((x, i) => d[k][i] == null ? null : {time: x, value: d[k][i]}).filter(Boolean);
  s.main.setData(a.kind === 'line'
    ? line('c')
    : t.map((x, i) => ({time: x, open: d.o[i], high: d.h[i], low: d.l[i], close: d.c[i]})));
  ['ma5', 'ma20', 'ma60', 'ma120'].forEach(k => s[k].setData(showMA ? line(k) : []));
  s.bbu.setData(showBB ? line('bb_u') : []);
  s.bbl.setData(showBB ? line('bb_l') : []);
  s.chart.timeScale().fitContent();
}

function legendHtml() {
  const u = tf === 'd' ? '일' : '주';
  return (showMA ? [5, 20, 60, 120].map((n, k) => `<span style="color:${MA_COLORS[k]}">● ${n}${u}</span>`).join('') : '') +
         (showBB ? `<span style="color:${BB_UP}">● BB 상한</span><span style="color:${BB_LO}">● BB 하한</span>` : '') +
         (tf === 'w' ? '<span class="sub">마지막 주봉은 진행 중</span>' : '');
}

function applyAll() {
  items.forEach((a, i) => {
    if (a.error || !charts[i] || a.kind === 'flow') return;
    setData(charts[i], a);
    $('#lg' + i).innerHTML = legendHtml();
  });
  document.querySelectorAll('[data-tf]').forEach(b => b.classList.toggle('on', b.dataset.tf === tf));
  $('[data-ind=ma]').classList.toggle('on', showMA);
  $('[data-ind=bb]').classList.toggle('on', showBB);
}

if (typeof LightweightCharts === 'undefined') {
  document.querySelectorAll('.chart').forEach(e => { e.innerHTML = '<p class="sub">차트 라이브러리를 불러오지 못했어요. 연결을 확인하고 새로고침해 주세요.</p>'; });
} else {
  items.forEach((a, i) => {
    if (a.error) return;
    const el = document.getElementById('ch' + i);
    charts[i] = a.kind === 'flow' ? makeFlowChart(a, el) : makeChart(a, el);
    if (a.kind === 'flow') $('#lg' + i).innerHTML = FLOW.map(([l, k, c]) => `<span style="color:${c}">● ${l}</span>`).join('') + '<span class="sub">2년 전 = 0 기준 누적</span>';
  });
}
applyAll();

// 컨트롤
document.querySelectorAll('[data-tf]').forEach(b => b.onclick = () => { tf = b.dataset.tf; applyAll(); });
$('[data-ind=ma]').onclick = () => { showMA = !showMA; applyAll(); };
$('[data-ind=bb]').onclick = () => { showBB = !showBB; applyAll(); };

// 슬라이드 이동
let cur = 0;
const total = items.length + 1;
const go = n => track.scrollTo({left: Math.max(0, Math.min(total - 1, n)) * track.clientWidth, behavior: 'smooth'});
track.addEventListener('scroll', () => {
  const n = Math.round(track.scrollLeft / track.clientWidth);
  if (n !== cur) { cur = n; $('#pos').textContent = `${cur + 1}/${total}`; syncCtl(); }
}, {passive: true});
$('#pos').textContent = `1/${total}`;
const syncCtl = () => $('#vc').classList.toggle('off', cur === 0 || (items[cur - 1] || {}).kind === 'flow');
syncCtl();
// 제목 클릭: 중간 슬라이드를 거치지 않고 즉시 1페이지로 이동 (좌우 스와이프·화살표는 기존 애니메이션 유지)
$('#home').onclick = () => { track.scrollLeft = 0; };
$('#prev').onclick = () => go(cur - 1);
$('#next').onclick = () => go(cur + 1);
document.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') go(cur - 1); if (e.key === 'ArrowRight') go(cur + 1); });
document.querySelectorAll('[data-go]').forEach(r => r.onclick = () => go(+r.dataset.go));

window.addEventListener('resize', () => {
  Object.values(charts).forEach(s => { s.chart.applyOptions({width: s.el.clientWidth, height: s.el.clientHeight}); s.chart.timeScale().fitContent(); });
  track.scrollTo({left: cur * track.clientWidth});
});
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
