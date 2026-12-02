"""本地网页面板：http.server 提供单页 HTML + JSON 接口，从 SQLite 只读查询。

可独立运行（python run.py dashboard），也可由 app 模式调用（带停止回调）。
"""

import datetime
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from .config import load_config, resolve_db_path
from .storage import Storage

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ProxyTrace · 代理流量去向</title>
<style>
  :root { --bg:#0f1419; --card:#1a2230; --line:#2a3343; --fg:#e6edf3; --mut:#8b97a7;
          --bar:#3b82f6; --accent:#60a5fa; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--fg);
         font-family:"Microsoft YaHei","Segoe UI",system-ui,sans-serif; font-size:14px; }
  header { padding:16px 24px; border-bottom:1px solid var(--line);
           display:flex; align-items:center; justify-content:space-between; }
  h1 { margin:0; font-size:18px; font-weight:600; }
  h1 small { color:var(--mut); font-weight:400; font-size:13px; margin-left:8px; }
  .stopbtn { background:#3a1f24; color:#fda4af; border:1px solid #5b2a32;
             border-radius:6px; padding:7px 14px; cursor:pointer; font-size:13px; }
  .stopbtn:hover { background:#4a262c; }
  .refreshbtn { background:#0d1117; color:var(--fg); border:1px solid var(--line);
                border-radius:6px; padding:6px 14px; cursor:pointer; font-size:14px; }
  .refreshbtn:hover { border-color:var(--accent); color:var(--accent); }
  .wrap { padding:18px 24px; max-width:1100px; margin:0 auto; }
  .controls { display:flex; flex-wrap:wrap; gap:14px; align-items:center;
              background:var(--card); border:1px solid var(--line); border-radius:10px;
              padding:14px 16px; margin-bottom:16px; }
  .controls label { color:var(--mut); margin-right:6px; }
  select, input[type=number] {
    background:#0d1117; color:var(--fg); border:1px solid var(--line);
    border-radius:6px; padding:6px 8px; font-size:14px; }
  .step { display:inline-flex; gap:2px; vertical-align:middle; margin-right:8px; }
  .step button { background:#0d1117; color:var(--mut); border:1px solid var(--line);
                 border-radius:5px; padding:5px 11px; cursor:pointer; font-size:12px; line-height:1; }
  .step button:hover:not(:disabled) { color:var(--accent); border-color:var(--accent); }
  .step button:disabled { opacity:.35; cursor:default; }
  .todaybtn { background:#0d1117; color:var(--mut); border:1px solid var(--line);
              border-radius:5px; padding:5px 11px; cursor:pointer; font-size:12px;
              margin-left:6px; }
  .todaybtn:hover { color:var(--accent); border-color:var(--accent); }
  .trendwrap { position:relative; background:var(--card); border:1px solid var(--line);
               border-radius:10px; padding:10px 10px 6px; margin-bottom:16px; }
  #trend { width:100%; height:190px; display:block; cursor:crosshair; }
  .legend { position:absolute; top:16px; right:18px; display:flex; gap:12px;
            font-size:11px; color:var(--mut); }
  .legend i { display:inline-block; width:8px; height:8px; border-radius:2px; margin-right:4px; }
  #tip { position:absolute; display:none; pointer-events:none; background:rgba(10,16,26,.95);
         border:1px solid var(--line); border-radius:6px; padding:6px 9px; font-size:12px;
         color:var(--fg); white-space:nowrap; z-index:5; }
  #range { font-size:14px; font-variant-numeric:tabular-nums; }
  .seg { display:inline-flex; border:1px solid var(--line); border-radius:6px; overflow:hidden; }
  .seg button { background:#0d1117; color:var(--mut); border:0; padding:6px 12px;
                cursor:pointer; font-size:14px; }
  .seg button.active { background:var(--accent); color:#001; font-weight:600; }
  .summary { display:flex; flex-wrap:wrap; gap:18px; margin-bottom:14px; color:var(--mut); }
  .summary b { color:var(--fg); }
  table { width:100%; border-collapse:collapse; background:var(--card);
          border:1px solid var(--line); border-radius:10px; overflow:hidden; }
  th, td { padding:9px 12px; text-align:left; border-bottom:1px solid var(--line); }
  th { color:var(--mut); font-weight:500; font-size:12px; }
  tr:last-child td { border-bottom:0; }
  td.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
  .key { font-weight:600; max-width:320px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
  .barcell { width:30%; }
  .bar { height:16px; background:var(--bar); border-radius:3px; min-width:2px; }
  .tag { font-size:11px; padding:1px 7px; border-radius:10px; white-space:nowrap; }
  .tag.proxy { background:rgba(59,130,246,.18); color:#93c5fd; }
  .tag.direct { background:rgba(34,197,94,.16); color:#86efac; }
  .node { color:var(--mut); font-size:12px; }
  .empty { color:var(--mut); padding:30px; text-align:center; }
  .rank { color:var(--mut); width:30px; }
  .overlay { position:fixed; inset:0; background:rgba(10,14,20,.92); display:none;
             align-items:center; justify-content:center; text-align:center; font-size:18px; }
</style>
</head>
<body>
<header>
  <h1>ProxyTrace <small>代理流量都去了哪些网站</small></h1>
  <button class="stopbtn" id="stop">⏻ 停止采集并退出</button>
</header>
<div class="wrap">
  <div class="controls">
    <span><label>周期</label>
      <span class="seg" id="period">
        <button data-v="day" class="active">日</button>
        <button data-v="week">周</button>
        <button data-v="month">月</button>
        <button data-v="year">年</button>
      </span>
    </span>
    <span><label>日期</label>
      <span class="step">
        <button id="prev" title="上一周期">▲</button>
        <button id="next" title="下一周期">▼</button>
      </span>
      <span id="range"></span>
      <button id="today" class="todaybtn" title="跳回包含今天的周期">回到今天</button>
    </span>
    <span><label>维度</label>
      <span class="seg" id="dim">
        <button data-v="host" class="active">域名</button>
        <button data-v="process">软件</button>
        <button data-v="node">节点</button>
        <button data-v="policy">策略组</button>
      </span>
    </span>
    <span><label>范围</label>
      <span class="seg" id="proxied">
        <button data-v="all">全部</button>
        <button data-v="1" class="active">仅代理</button>
        <button data-v="0">仅直连</button>
      </span>
    </span>
    <span><label>显示前</label><input type="number" id="top" value="30" min="5" max="500" style="width:70px"> 项</span>
    <button class="refreshbtn" id="refresh">↻ 刷新</button>
  </div>

  <div class="summary" id="summary"></div>
  <div class="trendwrap">
    <div class="legend">
      <span><i style="background:#5f46ff"></i>总流量</span>
      <span><i style="background:#31d184"></i>下行</span>
      <span><i style="background:#3db8ff"></i>上行</span>
    </div>
    <canvas id="trend"></canvas>
    <div id="tip"></div>
  </div>
  <div id="result"></div>
</div>
<div class="overlay" id="overlay">已停止采集，程序已退出。<br>可以关闭此页面了。</div>

<script>
const $ = (s) => document.querySelector(s);
let dim = "host", proxied = "1", period = "day";  // 默认仅代理
let anchor = null;   // 当前周期的锚点日期

function parseISO(s) {  // "YYYY-MM-DD" 按本地时区解析，避免 UTC 偏移
  const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d);
}
function iso(d) { return d.toLocaleDateString("sv"); }  // YYYY-MM-DD 本地
function fmtSlash(d) { return iso(d).replace(/-/g, "/"); }  // YYYY/MM/DD
function weekStart(d) {  // 周一为一周起点
  const x = new Date(d); x.setDate(x.getDate() - (x.getDay() + 6) % 7); return x;
}
function rangeFor(p, a) {  // 锚点日期所在的完整周期 [起, 末]
  if (p === "week") {
    const s = weekStart(a), e = new Date(s); e.setDate(s.getDate() + 6); return [s, e];
  }
  if (p === "month") return [new Date(a.getFullYear(), a.getMonth(), 1),
                             new Date(a.getFullYear(), a.getMonth() + 1, 0)];
  if (p === "year")  return [new Date(a.getFullYear(), 0, 1),
                             new Date(a.getFullYear(), 11, 31)];
  return [a, a];  // day：两个日期相同
}
function shift(n) {  // ▲▼ 按钮：按当前周期步进（日/周/月/年）
  const a = new Date(anchor);
  if (period === "day")        a.setDate(a.getDate() + n);
  else if (period === "week")  a.setDate(a.getDate() + 7 * n);
  else if (period === "month") { a.setDate(1); a.setMonth(a.getMonth() + n); }  // 置 1 日防月末溢出
  else                       { a.setMonth(0); a.setDate(1); a.setFullYear(a.getFullYear() + n); }
  anchor = a;
  load();
}

function fmt(n) {
  n = Number(n || 0);
  const u = ["B","KB","MB","GB","TB","PB"]; let i = 0;
  while (n >= 1024 && i < u.length-1) { n /= 1024; i++; }
  return (i === 0 ? n.toFixed(0) : n.toFixed(2)) + " " + u[i];
}
function pct(a, b) { return b > 0 ? (a/b*100).toFixed(1) + "%" : "0%"; }

async function loadDates() {
  if (anchor) return;
  let latest = iso(new Date());
  try {
    const r = await fetch("/api/dates"); const j = await r.json();
    if (j.dates && j.dates.length) latest = j.dates[0];  // 降序，取最新有数据的日期
  } catch (e) {}
  anchor = parseISO(latest);
}

async function load() {
  const top = $("#top").value || 30;
  const [f, t] = rangeFor(period, anchor);
  $("#range").textContent = `${fmtSlash(f)} -> ${fmtSlash(t)}`;
  $("#next").disabled = iso(t) >= iso(new Date());  // 下一段完全在未来时禁止再前进
  loadTrend(f, t);  // 走势图异步加载，不阻塞表格
  try {
    const r = await fetch(`/api/top?from=${iso(f)}&to=${iso(t)}&dim=${dim}&top=${top}&proxied=${proxied}`);
    render(await r.json());
  } catch (e) {
    $("#result").innerHTML = `<div class="empty">读取数据失败，程序可能已停止。</div>`;
  }
}

function render(j) {
  const s = j.summary || {};
  const grand = (s.proxied_total||0) + (s.direct_total||0);
  const today = iso(new Date());
  const [f, t] = rangeFor(period, anchor);
  const names = {day:"当日", week:"本周", month:"本月", year:"今年"};
  const plabel = (iso(f) <= today && today <= iso(t)) ? names[period] : "该时段";
  $("#summary").innerHTML =
    `${plabel}总流量 <b>${fmt(grand)}</b>` +
    ` ·  代理 <b>${fmt(s.proxied_total)}</b> (${pct(s.proxied_total, grand)})` +
    ` ·  直连 <b>${fmt(s.direct_total)}</b>` +
    ` ·  下行 <b>${fmt(s.download)}</b> 上行 <b>${fmt(s.upload)}</b>` +
    ` ·  涉及域名 <b>${s.hosts||0}</b> 个`;

  const rows = j.rows || [];
  if (!rows.length) {
    $("#result").innerHTML = `<div class="empty">该时段暂无数据。<br>请确认采集程序正在运行，并稍候产生流量后刷新。</div>`;
    return;
  }
  const max = rows[0].total || 1;
  const dimName = {host:"域名", process:"软件", node:"节点", policy:"策略组"}[dim];
  let html = `<table><thead><tr>
      <th class="rank">#</th><th>${dimName}</th><th class="barcell">流量占比</th>
      <th class="num">下行</th><th class="num">上行</th><th class="num">合计</th>
      <th>出口/类型</th></tr></thead><tbody>`;
  rows.forEach((r, i) => {
    const w = Math.max(2, Math.round((r.total / max) * 100));
    const isProxy = (r.proxied_bytes||0) >= (r.direct_bytes||0) && (r.proxied_bytes||0) > 0;
    const tag = (dim === "node")
      ? ""
      : (isProxy ? `<span class="tag proxy">代理</span>` : `<span class="tag direct">直连</span>`);
    const node = (dim === "node") ? "" : `<span class="node">${escapeHtml(r.node||"")}</span> `;
    html += `<tr>
      <td class="rank">${i+1}</td>
      <td class="key" title="${escapeHtml(r.key||"")}">${escapeHtml(r.key||"")}</td>
      <td class="barcell"><div class="bar" style="width:${w}%"></div></td>
      <td class="num">${fmt(r.download)}</td>
      <td class="num">${fmt(r.upload)}</td>
      <td class="num"><b>${fmt(r.total)}</b></td>
      <td>${node}${tag}</td>
    </tr>`;
  });
  html += `</tbody></table>`;
  $("#result").innerHTML = html;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[c]));
}

/* ---- 流量走势图（画法移植自 traffic-monitor：canvas 手绘渐变面积线） ---- */
const TC = { total: "#5f46ff", upload: "#3db8ff", download: "#31d184" };
let trendData = null, trendHover = -1;

async function loadTrend(f, t) {
  const bucket = period === "day" ? "slot" : (period === "year" ? "month" : "day");
  try {
    const r = await fetch(`/api/trend?from=${iso(f)}&to=${iso(t)}&bucket=${bucket}&proxied=${proxied}`);
    trendData = await r.json();
  } catch (e) { trendData = null; }
  drawTrend();
}

function drawTrend() {
  const canvas = $("#trend");
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(320, Math.floor(rect.width));
  const height = Math.max(160, Math.floor(rect.height));
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const pts = (trendData && trendData.points) || [];
  const left = 52, right = width - 14, top = 20, bottom = height - 26;

  const max = Math.max(...pts.map(p => p.upload + p.download), 1);
  ctx.strokeStyle = "rgba(139,151,167,.35)"; ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = top + ((bottom - top) / 4) * i;
    ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke();
  }
  ctx.fillStyle = "#8b97a7"; ctx.font = '11px "Segoe UI", sans-serif'; ctx.textAlign = "left";
  ctx.fillText(fmt(max), 6, top + 4);
  ctx.fillText("0", left - 10, bottom + 4);

  // 旧日期没有 5 分钟级记录：明确提示而非画一条误导性的零线
  if (trendData && trendData.bucket === "slot" && trendData.covered === false) {
    ctx.fillStyle = "#8b97a7"; ctx.textAlign = "center";
    ctx.font = '13px "Segoe UI", sans-serif';
    ctx.fillText("该日期早于 5 分钟级记录，无当日曲线（精细统计自功能上线起积累）", width / 2, height / 2);
    return;
  }
  if (!pts.length) {
    ctx.fillStyle = "#8b97a7"; ctx.textAlign = "center";
    ctx.fillText("该时段暂无流量数据", width / 2, height / 2);
    return;
  }

  const n = pts.length;
  const X = i => left + ((right - left) * i) / Math.max(n - 1, 1);
  const Y = v => bottom - ((bottom - top) * v) / max;

  // X 刻度：slot 桶取整 4 小时点（00:00/04:00/...），其余按点数均分约 6 个
  let ticks;
  if (trendData && trendData.bucket === "slot") {
    ticks = [0, 48, 96, 144, 192, 240];
  } else {
    const tickCount = Math.min(6, n);
    ticks = [...new Set(Array.from({length: tickCount}, (_, i) =>
      Math.round((n - 1) * i / Math.max(tickCount - 1, 1))))];
  }
  ctx.save();
  ctx.setLineDash([4, 6]); ctx.strokeStyle = "rgba(139,151,167,.25)";
  ticks.forEach(i => {
    ctx.beginPath(); ctx.moveTo(X(i), top); ctx.lineTo(X(i), bottom); ctx.stroke();
  });
  ctx.restore();
  ctx.fillStyle = "#8b97a7"; ctx.textAlign = "center";
  ticks.forEach(i => ctx.fillText(pts[i].t, X(i), height - 8));

  const totalPts = pts.map((p, i) => [X(i), Y(p.upload + p.download)]);
  const upPts    = pts.map((p, i) => [X(i), Y(p.upload)]);
  const downPts  = pts.map((p, i) => [X(i), Y(p.download)]);

  const grad = ctx.createLinearGradient(0, top, 0, bottom);
  grad.addColorStop(0, "rgba(95,70,255,.18)");
  grad.addColorStop(1, "rgba(95,70,255,.02)");
  ctx.beginPath();
  totalPts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
  ctx.lineTo(right, bottom); ctx.lineTo(left, bottom); ctx.closePath();
  ctx.fillStyle = grad; ctx.fill();

  const line = (arr, color, w) => {
    ctx.beginPath();
    arr.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
    ctx.strokeStyle = color; ctx.lineWidth = w; ctx.stroke();
  };
  line(totalPts, TC.total, 2.5);
  line(upPts, TC.upload, 1.6);
  line(downPts, TC.download, 1.6);

  if (trendHover >= 0 && trendHover < n) {
    const px = X(trendHover);
    ctx.save();
    ctx.setLineDash([4, 4]); ctx.strokeStyle = "rgba(95,70,255,.45)";
    ctx.beginPath(); ctx.moveTo(px, top); ctx.lineTo(px, bottom); ctx.stroke();
    ctx.restore();
    [[Y(pts[trendHover].upload + pts[trendHover].download), TC.total],
     [Y(pts[trendHover].download), TC.download],
     [Y(pts[trendHover].upload), TC.upload]].forEach(([y, c]) => {
      ctx.beginPath(); ctx.arc(px, y, 4, 0, Math.PI * 2); ctx.fillStyle = "#fff"; ctx.fill();
      ctx.beginPath(); ctx.arc(px, y, 2.5, 0, Math.PI * 2); ctx.fillStyle = c; ctx.fill();
    });
  }
}

function bindTrendHover() {
  const canvas = $("#trend"), tip = $("#tip");
  canvas.addEventListener("mousemove", e => {
    const pts = (trendData && trendData.points) || [];
    if (!pts.length) return;
    const rect = canvas.getBoundingClientRect();
    const left = 52, right = rect.width - 14;
    const rel = (e.clientX - rect.left - left) / Math.max(right - left, 1);
    const idx = Math.max(0, Math.min(pts.length - 1, Math.round(rel * (pts.length - 1))));
    if (idx !== trendHover) { trendHover = idx; drawTrend(); }
    const p = pts[idx];
    tip.innerHTML = `<b>${p.t}</b><br>下行 ${fmt(p.download)} · 上行 ${fmt(p.upload)}<br>合计 <b>${fmt(p.upload + p.download)}</b>`;
    tip.style.display = "block";
    const wrap = canvas.parentElement.getBoundingClientRect();
    const x = e.clientX - wrap.left + 14;
    tip.style.left = (x + tip.offsetWidth > wrap.width - 8 ? x - tip.offsetWidth - 28 : x) + "px";
    tip.style.top = (e.clientY - wrap.top - 10) + "px";
  });
  canvas.addEventListener("mouseleave", () => {
    trendHover = -1; tip.style.display = "none"; drawTrend();
  });
}

function bindSeg(id, setter) {
  document.querySelectorAll(`#${id} button`).forEach(b => {
    b.onclick = () => {
      document.querySelectorAll(`#${id} button`).forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      setter(b.dataset.v);
      load();
    };
  });
}

bindSeg("dim", v => dim = v);
bindSeg("proxied", v => proxied = v);
function setPeriod(v) {
  period = v;
  document.querySelectorAll("#period button").forEach(x =>
    x.classList.toggle("active", x.dataset.v === v));
  load();
}
document.querySelectorAll("#period button").forEach(
  b => { b.onclick = () => setPeriod(b.dataset.v); });
$("#prev").addEventListener("click", () => shift(-1));
$("#next").addEventListener("click", () => shift(1));
$("#today").addEventListener("click", () => {
  const n = new Date(); n.setHours(0, 0, 0, 0);
  anchor = n;
  load();
});
bindTrendHover();
window.addEventListener("resize", drawTrend);
$("#refresh").addEventListener("click", load);
$("#top").addEventListener("change", load);
$("#stop").addEventListener("click", async () => {
  if (!confirm("确定要停止采集并退出程序吗？\n停止后将不再记录流量，网页也会失效。")) return;
  try { await fetch("/api/shutdown"); } catch (e) {}
  $("#overlay").style.display = "flex";
});

(async () => { await loadDates(); await load(); })();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 静默，避免刷屏

    def _send(self, body: bytes, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        db_path = self.server.db_path

        if u.path in ("/", "/index.html"):
            self._send(PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return

        if u.path == "/api/shutdown":
            self._json({"ok": True})
            cb = getattr(self.server, "on_shutdown", None)
            if cb:
                try:
                    cb()
                except Exception:
                    pass
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if u.path == "/api/dates":
            st = Storage(db_path)
            try:
                self._json({"dates": st.available_dates()})
            finally:
                st.close()
            return

        if u.path == "/api/top":
            q = parse_qs(u.query)
            today = datetime.date.today()
            date = (q.get("date") or [today.strftime("%Y-%m-%d")])[0]
            d_from = (q.get("from") or [date])[0]
            d_to = (q.get("to") or [d_from])[0]
            try:
                df = datetime.date.fromisoformat(d_from)
                dt = datetime.date.fromisoformat(d_to)
            except ValueError:
                self._json({"error": "invalid date"}, 400)
                return
            if df > dt:
                df, dt = dt, df
            if (dt - df).days > 366:
                self._json({"error": "date range too large"}, 400)
                return
            d_from, d_to = df.isoformat(), dt.isoformat()
            dim = (q.get("dim") or ["host"])[0]
            try:
                top = int((q.get("top") or ["30"])[0])
            except ValueError:
                top = 30
            pr = (q.get("proxied") or ["all"])[0]
            proxied = True if pr == "1" else (False if pr == "0" else None)
            st = Storage(db_path)
            try:
                rows = st.query_top(d_from, d_to, dim=dim, top_n=top, proxied=proxied)
                summary = st.query_summary(d_from, d_to)
            finally:
                st.close()
            self._json({"rows": rows, "summary": summary})
            return

        if u.path == "/api/trend":
            q = parse_qs(u.query)
            d_from = (q.get("from") or [datetime.date.today().strftime("%Y-%m-%d")])[0]
            d_to = (q.get("to") or [d_from])[0]
            bucket = (q.get("bucket") or ["day"])[0]
            if bucket == "hour":   # 旧叫法兼容
                bucket = "slot"
            if bucket not in ("slot", "day", "month"):
                bucket = "day"
            pr = (q.get("proxied") or ["all"])[0]
            proxied = True if pr == "1" else (False if pr == "0" else None)
            st = Storage(db_path)
            try:
                points = st.query_trend(d_from, d_to, bucket=bucket, proxied=proxied)
                covered = True if bucket != "slot" else st.slots_covered(d_from)
            finally:
                st.close()
            self._json({"points": points, "covered": covered, "bucket": bucket})
            return

        self._json({"error": "not found"}, 404)


class TraceServer(ThreadingHTTPServer):
    daemon_threads = True
    # 关闭地址复用：Windows 上 SO_REUSEADDR 会让重复实例也能绑定同一端口而不报错，
    # 关掉后第二个实例 bind 会抛 OSError，从而被识别为「已在运行」。
    allow_reuse_address = False

    def __init__(self, addr, db_path, on_shutdown=None):
        super().__init__(addr, Handler)
        self.db_path = db_path
        self.on_shutdown = on_shutdown


def create_server(cfg, on_shutdown=None):
    """创建面板服务器；若端口被占用会抛 OSError（表示已有实例在运行）。"""
    db_path = resolve_db_path(cfg)
    port = int(cfg.get("dashboard_port", 8788))
    return TraceServer(("127.0.0.1", port), db_path, on_shutdown)


def run_server(server, open_browser=False):
    url = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"[dashboard] 面板地址：{url}")
    if open_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[dashboard] 正在停止……")
    finally:
        server.server_close()


def run(argv=None):
    cfg = load_config()
    server = create_server(cfg)
    run_server(server, open_browser=False)
