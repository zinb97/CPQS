/* resource.js — 资源管控中心共享工具（简约风）
 * 暴露 window.RU：
 * - 格式化（空值一律 '—'，数值 0 正常显示 0）
 * - 主机类型徽章（图标 + 文字 + 色彩三重区分）
 * - 键值列表渲染（applicable === false 的行**完全不渲染**，不适用 ≠ 未采集）
 * - 图表卡组件（单 Y 轴、实线细网格、图例+当前值直标、可切换数据表视图）
 */
(function () {
  'use strict';

  const SERIES_COLORS = ['#257de0', '#f47230', '#00b894']; // 已验证的浅色分类色板

  const ICONS = {
    server: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="6" rx="1.5"/><rect x="3" y="14" width="18" height="6" rx="1.5"/><path d="M7 7h.01M7 17h.01"/></svg>',
    layers: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 12 12 17 22 12"/><polyline points="2 17 12 22 22 17"/></svg>',
    chip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></svg>',
    cpu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="4" width="16" height="16" rx="2"/><path d="M8 1v3M16 1v3M8 20v3M16 20v3M1 8h3M1 16h3M20 8h3M20 16h3"/></svg>',
    mem: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M6 19a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2Z"/><path d="M8 9h8M8 13h5"/></svg>',
    disk: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><ellipse cx="12" cy="5" rx="8" ry="3"/><path d="M4 5v14c0 1.66 3.58 3 8 3s8-1.34 8-3V5"/><path d="M4 12c0 1.66 3.58 3 8 3s8-1.34 8-3"/></svg>',
    net: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/></svg>',
    clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>',
    temp: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 14.76V3.5a2.5 2.5 0 0 0-5 0v11.26a4.5 4.5 0 1 0 5 0z"/></svg>',
    bolt: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="9"/><polyline points="8.5 12 11 14.5 15.5 9.5"/></svg>',
    warn: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
    cross: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="9"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"/><line x1="12" y1="11" x2="12" y2="16"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>',
  };

  const TYPE_META = {
    physical: { label: '物理机', icon: ICONS.server, cls: 'ru-type--physical' },
    virtual: { label: '虚拟机', icon: ICONS.layers, cls: 'ru-type--virtual' },
    board: { label: '开发板', icon: ICONS.chip, cls: 'ru-type--board' },
  };

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function isNil(v) {
    return v === null || v === undefined || v === '' || (typeof v === 'number' && !isFinite(v));
  }

  function dash() { return '<span class="ru-dash">—</span>'; }

  function fmtBytes(n, digits) {
    if (isNil(n)) return '—';
    let v = Number(n);
    if (!isFinite(v)) return '—';
    const neg = v < 0;
    v = Math.abs(v);
    const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let i = 0;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    const d = digits != null ? digits : (v >= 100 ? 0 : 1);
    return (neg ? '-' : '') + v.toFixed(d) + ' ' + units[i];
  }

  function fmtBps(n) {
    if (isNil(n)) return '—';
    return fmtBytes(n, n >= 1048576 ? 1 : 2) + '/s';
  }

  // 坐标轴紧凑字节刻度：保留足够小数位，避免相邻刻度四舍五入成同一个 "10 KB"
  function shortBytes(v) {
    if (v === 0) return '0';
    const a = Math.abs(Number(v));
    if (a >= 1073741824) return (v / 1073741824).toFixed(1) + 'G';
    if (a >= 1048576) return (v / 1048576).toFixed(a >= 10485760 ? 0 : 1) + 'M';
    if (a >= 1024) return (v / 1024).toFixed(a >= 10240 ? 0 : 1) + 'K';
    return Number(v).toFixed(0) + 'B';
  }

  // 算力（FLOPS/s）：显式阈值换算，绝不从首单位循环除 1000
  function fmtFlops(v) {
    if (isNil(v) || Number(v) < 0) return '—';
    const n = Number(v);
    if (n >= 1e18) return (n / 1e18).toFixed(2) + ' EFLOPS';
    if (n >= 1e15) return (n / 1e15).toFixed(2) + ' PFLOPS';
    if (n >= 1e12) return (n / 1e12).toFixed(2) + ' TFLOPS';
    if (n >= 1e9) return (n / 1e9).toFixed(2) + ' GFLOPS';
    if (n >= 1e6) return (n / 1e6).toFixed(2) + ' MFLOPS';
    return n.toFixed(n >= 100 ? 0 : 1) + ' FLOPS';
  }

  function flopsParts(v) {
    if (isNil(v) || Number(v) < 0) return { text: '—', unit: '' };
    const n = Number(v);
    if (n >= 1e18) return { text: (n / 1e18).toFixed(2), unit: 'EFLOPS' };
    if (n >= 1e15) return { text: (n / 1e15).toFixed(2), unit: 'PFLOPS' };
    if (n >= 1e12) return { text: (n / 1e12).toFixed(2), unit: 'TFLOPS' };
    if (n >= 1e9) return { text: (n / 1e9).toFixed(2), unit: 'GFLOPS' };
    if (n >= 1e6) return { text: (n / 1e6).toFixed(2), unit: 'MFLOPS' };
    return { text: n.toFixed(1), unit: 'FLOPS' };
  }

  function bytesParts(v) {
    if (isNil(v)) return { text: '—', unit: '' };
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let val = Number(v), i = 0;
    while (val >= 1024 && i < units.length - 1) { val /= 1024; i++; }
    return { text: val.toFixed(val >= 100 ? 0 : 1), unit: units[i] };
  }

  // NPU INT8 定点算力：单位是 TOPS/s（OPS），不是 FLOPS，必须单独格式化
  function fmtTops(n) {
    if (isNil(n) || Number(n) < 0) return '—';
    const v = Number(n);
    if (v >= 1e15) return (v / 1e15).toFixed(2) + ' POPS';
    if (v >= 1e12) return (v / 1e12).toFixed(2) + ' TOPS';
    if (v >= 1e9) return (v / 1e9).toFixed(2) + ' GOPS';
    return v.toFixed(0) + ' OPS';
  }

  function fmtPct(v, digits) {
    if (isNil(v)) return '—';
    return Number(v).toFixed(digits != null ? digits : 1) + '%';
  }

  function fmtNum(v, digits) {
    if (isNil(v)) return '—';
    return Number(v).toFixed(digits != null ? digits : 2);
  }

  function fmtTime(s) {
    if (!s) return '—';
    const d = new Date(s);
    if (isNaN(d.getTime())) return String(s);
    const pad = (x) => String(x).padStart(2, '0');
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  function fmtBoot(ts) {
    if (isNil(ts)) return '—';
    const d = new Date(Number(ts) * 1000);
    if (isNaN(d.getTime())) return '—';
    const sec = Math.max(0, Math.floor((Date.now() / 1000) - Number(ts)));
    const days = Math.floor(sec / 86400);
    const hours = Math.floor((sec % 86400) / 3600);
    const full = d.toLocaleString('zh-CN', { hour12: false });
    return `${full}（已运行 ${days} 天 ${hours} 小时）`;
  }

  function typeBadge(type) {
    const m = TYPE_META[type];
    if (!m) return dash();
    return `<span class="ru-type ${m.cls}">${m.icon}${m.label}</span>`;
  }

  const CLUSTER_STATUS = {
    healthy: { label: '运行正常', tone: 'ok', icon: ICONS.check },
    warning: { label: '部分离线', tone: 'warn', icon: ICONS.warn },
    offline: { label: '离线', tone: 'crit', icon: ICONS.cross },
    unknown: { label: '状态未知', tone: 'neutral', icon: ICONS.info },
  };
  const HEALTH_STATUS = {
    up: { label: '在线', tone: 'ok', icon: ICONS.check },
    down: { label: '离线', tone: 'crit', icon: ICONS.cross },
    unknown: { label: '未知', tone: 'neutral', icon: ICONS.info },
  };

  function statusBadge(status, kind) {
    const map = kind === 'health' ? HEALTH_STATUS : CLUSTER_STATUS;
    const m = map[status] || CLUSTER_STATUS.unknown;
    return `<span class="ru-badge ru-badge--${m.tone}">${m.icon}${m.label}</span>`;
  }

  function usageBar(pct, capText) {
    if (isNil(pct)) return dash();
    const w = Math.max(0, Math.min(100, Number(pct)));
    return `<div class="ru-usage">
      <div class="ru-usage-bar"><div class="ru-usage-fill" style="width:${w}%"></div></div>
      <span class="ru-usage-text">${Number(pct).toFixed(1)}%</span>
    </div>${capText ? `<div class="ru-usage-cap">${esc(capText)}</div>` : ''}`;
  }

  /**
   * 键值列表：rows = [{label, value, html, mono, applicable}]
   * - applicable === false → **整行不输出**（该类主机不具备的信息类型）
   * - 输出但 value 为空 → 显示 "—"（该类主机具备，但未采集到）
   */
  function kvRows(rows) {
    return (rows || []).filter((r) => r && r.applicable !== false).map((r) => {
      let valHtml;
      if (r.html != null && r.html !== '') {
        valHtml = r.html;
      } else if (r.value === null || r.value === undefined || r.value === '') {
        valHtml = dash();
      } else {
        valHtml = esc(r.value);
      }
      return `<div class="ru-kv__row"><dt>${esc(r.label)}</dt><dd class="${r.mono === false ? '' : 'ru-mono'}">${valHtml}</dd></div>`;
    }).join('');
  }

  function setHtml(id, html) {
    const el = typeof id === 'string' ? document.getElementById(id) : id;
    if (!el) return;
    if (el._lastHtml !== html) {
      el.innerHTML = html;
      el._lastHtml = html;
    }
  }

  function setText(id, txt) {
    const el = typeof id === 'string' ? document.getElementById(id) : id;
    if (!el) return;
    const s = (txt === null || txt === undefined || txt === '') ? '—' : String(txt);
    if (el.textContent !== s) el.textContent = s;
  }

  function kpiValueHtml(valText, unitText) {
    if (!valText || valText === '—') return '<span class="ru-dash">—</span>';
    return `<span>${esc(valText)}</span>${unitText ? `<span class="unit">${esc(unitText)}</span>` : ''}`;
  }

  // ===== 通用图表卡（ECharts） =====
  const TOOLTIP_BASE = {
    backgroundColor: '#ffffff',
    borderColor: '#d0d5dd',
    borderWidth: 1,
    padding: [8, 12],
    textStyle: { color: '#1d2939', fontSize: 12 },
    extraCssText: 'box-shadow: 0 4px 12px rgba(16,24,40,0.12); border-radius: 8px;',
  };

  class ChartCard {
    /**
     * cfg: { title, unit, kind: 'line'|'bar', yMin, yMax, barMaxWidth,
     *        format(v)->str, axisFormat(v)->str, categories?: [label,...] }
     */
    constructor(container, cfg) {
      this.cfg = Object.assign({ kind: 'line' }, cfg || {});
      this.series = [];
      this.showTable = false;
      this._disposed = false;

      const card = document.createElement('div');
      card.className = 'ru-chart-card';
      card.innerHTML = `
        <div class="ru-chart-head">
          <div><span class="ru-chart-title">${esc(this.cfg.title || '')}</span>${this.cfg.unit ? `<span class="ru-chart-unit">${esc(this.cfg.unit)}</span>` : ''}</div>
          <button type="button" class="ru-chart-toggle" aria-label="切换数据表视图">数据表</button>
        </div>
        <div class="ru-chart-latest"></div>
        <div class="ru-chart-canvas"></div>
        <div class="ru-chart-table" hidden></div>`;
      container.appendChild(card);
      this.el = card;
      this.canvasEl = card.querySelector('.ru-chart-canvas');
      this.tableEl = card.querySelector('.ru-chart-table');
      this.latestEl = card.querySelector('.ru-chart-latest');
      this.toggleBtn = card.querySelector('.ru-chart-toggle');
      this.chart = (typeof echarts !== 'undefined') ? echarts.init(this.canvasEl) : null;

      this.toggleBtn.addEventListener('click', () => {
        this.showTable = !this.showTable;
        this.canvasEl.hidden = this.showTable;
        this.tableEl.hidden = !this.showTable;
        this.toggleBtn.textContent = this.showTable ? '图表' : '数据表';
        this.toggleBtn.setAttribute('aria-pressed', String(this.showTable));
        if (this.showTable) this._renderTable();
        else if (this.chart) requestAnimationFrame(() => this.chart.resize());
      });

      if (typeof ResizeObserver !== 'undefined') {
        this._ro = new ResizeObserver(() => {
          if (!this._disposed && this.chart && !this.canvasEl.hidden) this.chart.resize();
        });
        this._ro.observe(this.canvasEl);
      }
      this._renderChart();
    }

    update(seriesList) {
      this.series = seriesList || [];
      this._renderLatest();
      if (this.showTable) this._renderTable();
      else this._renderChart();
    }

    _seriesValueAt(s, xLabel, xIndex) {
      const pts = s.points || [];
      if (pts.length && pts[0] && 'label' in pts[0]) {
        return pts[xIndex] ? pts[xIndex].value : null;
      }
      if (xIndex < pts.length && pts[xIndex] && pts[xIndex].time === xLabel) return pts[xIndex].value;
      // 按 time 匹配（浮点/字符串不一致兜底）
      const found = pts.find((p) => p && p.time === xLabel);
      return found ? found.value : null;
    }

    _xLabels() {
      if (this.cfg.kind === 'bar' || (this.cfg.categories && this.cfg.categories.length)) {
        return this.cfg.categories || (this.series[0] ? this.series[0].points.map((p) => p.label) : []);
      }
      let longest = [];
      this.series.forEach((s) => {
        if ((s.points || []).length > longest.length) longest = s.points;
      });
      return longest.map((p) => p.time);
    }

    _renderLatest() {
      const fmt = this.cfg.format || ((v) => v);
      if (!this.series.length) {
        this.latestEl.innerHTML = `<span class="ru-dash">${this.cfg.emptyText || '未采集到该指标数据'}</span>`;
        return;
      }
      this.latestEl.innerHTML = this.series.map((s) => {
        const pts = s.points || [];
        let last = null;
        for (let i = pts.length - 1; i >= 0; i--) {
          if (pts[i] && pts[i].value !== null && pts[i].value !== undefined && isFinite(pts[i].value)) {
            last = pts[i].value;
            break;
          }
        }
        const col = s.color || SERIES_COLORS[this.series.indexOf(s) % SERIES_COLORS.length];
        const valTxt = last == null ? '—' : fmt(last);
        return `<span class="ru-lg-item"><i class="ru-lg-dot" style="background:${col}"></i><span>${esc(s.name)}</span><span class="ru-lg-val">${esc(valTxt)}</span></span>`;
      }).join('');
    }

    _renderChart() {
      if (!this.chart) return;
      const c = this.cfg;
      const fmt = c.format || ((v) => v);
      const axisFmt = c.axisFormat || fmt;
      const xLabels = this._xLabels();
      const hasData = this.series.some((s) => (s.points || []).some((p) => p.value !== null && p.value !== undefined));

      const seriesOpt = this.series.map((s, i) => {
        const col = s.color || SERIES_COLORS[i % SERIES_COLORS.length];
        const data = xLabels.map((x, idx) => this._seriesValueAt(s, x, idx));
        const base = {
          name: s.name,
          type: c.kind,
          data,
          itemStyle: { color: col },
          emphasis: { focus: 'none' },
        };
        if (c.kind === 'bar') {
          base.barMaxWidth = c.barMaxWidth || 22;
          base.itemStyle.borderRadius = [4, 4, 0, 0];
        } else {
          base.lineStyle = { width: 2, color: col };
          base.showSymbol = false;
          base.symbol = 'circle';
          base.symbolSize = 6;
          base.smooth = false;
          base.connectNulls = false;
          if (c.area && this.series.length === 1) {
            base.areaStyle = {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: col + '26' },
                { offset: 1, color: col + '00' },
              ]),
            };
          }
        }
        return base;
      });

      const opt = {
        animation: false,
        backgroundColor: 'transparent',
        tooltip: Object.assign({}, TOOLTIP_BASE, {
          trigger: c.kind === 'bar' ? 'axis' : 'axis',
          axisPointer: { type: 'line', lineStyle: { color: '#98a2b3', type: 'solid', width: 1 } },
          formatter: (params) => {
            const arr = Array.isArray(params) ? params : [params];
            if (!arr.length) return '';
            const head = `<div style="color:#667085;margin-bottom:4px">${esc(arr[0].axisValueLabel ?? arr[0].name)}</div>`;
            return head + arr.map((p) => {
              const v = (p.value === null || p.value === undefined || !isFinite(p.value)) ? '无数据' : fmt(p.value);
              return `<div style="display:flex;justify-content:space-between;gap:18px;line-height:1.7">
                <span><span style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${p.color};margin-right:6px"></span>${esc(p.seriesName)}</span>
                <b>${esc(v)}</b></div>`;
            }).join('');
          },
        }),
        legend: { show: false }, // 图例统一由卡片顶部 .ru-chart-latest（色块+名称+当前值）承担，不重复渲染
        grid: { left: 12, right: 16, top: 10, bottom: 8, containLabel: true },
        xAxis: {
          type: 'category',
          data: xLabels,
          boundaryGap: c.kind === 'bar',
          axisLine: { lineStyle: { color: '#d0d5dd' } },
          axisTick: { show: false },
          axisLabel: { color: '#667085', fontSize: 11, hideOverlap: true, interval: c.kind === 'bar' ? 0 : 'auto' },
        },
        yAxis: {
          type: 'value',
          min: c.yMin,
          max: c.yMax,
          scale: c.yMin == null,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: '#667085', fontSize: 11, formatter: axisFmt },
          splitLine: { show: true, lineStyle: { color: '#eef2f6', type: 'solid', width: 1 } },
        },
        series: seriesOpt,
      };
      if (!hasData) {
        opt.graphic = [{
          type: 'text', left: 'center', top: 'middle',
          style: { text: c.emptyText || '未采集到该时段数据', fill: '#98a2b3', fontSize: 12 },
        }];
      } else {
        opt.graphic = [];
      }
      this.chart.setOption(opt, true);
    }

    _renderTable() {
      const c = this.cfg;
      const fmt = c.format || ((v) => v);
      const xLabels = this._xLabels();
      const isLine = c.kind !== 'bar';
      const rows = [];
      // 时序表最新在前，方便直接看最近值
      const indices = xLabels.map((_, i) => i);
      if (isLine) indices.reverse();
      indices.forEach((idx) => {
        const cells = this.series.map((s) => {
          const v = this._seriesValueAt(s, xLabels[idx], idx);
          return `<td>${v === null || v === undefined || !isFinite(v) ? '<span class="ru-dash">—</span>' : esc(fmt(v))}</td>`;
        }).join('');
        rows.push(`<tr><td>${esc(xLabels[idx])}</td>${cells}</tr>`);
      });
      const head = `<tr><th>${isLine ? '时间' : '节点'}</th>${this.series.map((s) => `<th>${esc(s.name)}</th>`).join('')}</tr>`;
      const body = rows.length ? rows.join('') : `<tr><td colspan="${this.series.length + 1}" style="text-align:center;color:#98a2b3;padding:20px">暂无数据</td></tr>`;
      this.tableEl.innerHTML = `<table><thead>${head}</thead><tbody>${body}</tbody></table>`;
    }

    resize() {
      if (this.chart && !this._disposed && !this.canvasEl.hidden) this.chart.resize();
    }

    dispose() {
      this._disposed = true;
      if (this._ro) this._ro.disconnect();
      if (this.chart) {
        try { this.chart.dispose(); } catch (e) { /* 忽略 */ }
        this.chart = null;
      }
      if (this.el && this.el.parentNode) this.el.parentNode.removeChild(this.el);
    }
  }

  window.RU = {
    ICONS, SERIES_COLORS,
    esc, isNil, dash,
    fmtBytes, fmtBps, shortBytes, fmtFlops, flopsParts, bytesParts, fmtTops,
    fmtPct, fmtNum, fmtTime, fmtBoot,
    typeBadge, statusBadge, usageBar, kvRows,
    setHtml, setText, kpiValueHtml,
    ChartCard,
  };
})();
