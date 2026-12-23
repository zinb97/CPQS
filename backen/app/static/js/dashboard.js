// dashboard.js — 态势总览大屏（科技风，真实指标驱动）
// 数据与 ECharts 解耦：所有列表/指标抓取都不依赖图表是否初始化成功。
(function () {
  'use strict';

  const CONFIG = window.__DASHBOARD_CONFIG__ || {};
  const HUB_FLOPS_THRESHOLD = 1e12; // FP64 峰值 > 1 TFLOPS → 算力枢纽（脉冲大点）
  const CARDS_MS = CONFIG.cardsRefreshMs || 5000;
  const CHARTS_MS = CONFIG.chartsRefreshMs || 30000;

  const $ = (sel) => document.querySelector(sel);

  const STATUS_COLOR = {
    normal: '#10d9a0',
    busy: '#38bdf8',
    warn: '#fbbf24',
    alert: '#ff5c7a',
  };
  const CLUSTER_STATUS_LABEL = {
    healthy: '正常', warning: '部分离线', offline: '离线', unknown: '未知',
  };
  function statusKey(s) {
    if (s === 'healthy') return 'normal';
    if (s === 'warning') return 'warn';
    if (s === 'offline') return 'alert';
    return 'busy';
  }

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }
  const isNil = (v) => v === null || v === undefined || (typeof v === 'number' && !isFinite(v));
  const DASH = '<span style="color:#6884ad">—</span>';

  // FLOPS/s 显式阈值换算（禁止首单位循环除 1000）
  function fmtFlopsParts(v) {
    if (isNil(v)) return { num: null, unit: '' };
    const n = Number(v);
    if (n >= 1e18) return { num: (n / 1e18).toFixed(2), unit: 'EFLOPS' };
    if (n >= 1e15) return { num: (n / 1e15).toFixed(2), unit: 'PFLOPS' };
    if (n >= 1e12) return { num: (n / 1e12).toFixed(2), unit: 'TFLOPS' };
    if (n >= 1e9) return { num: (n / 1e9).toFixed(2), unit: 'GFLOPS' };
    if (n >= 1e6) return { num: (n / 1e6).toFixed(2), unit: 'MFLOPS' };
    return { num: n.toFixed(1), unit: 'FLOPS' };
  }
  function fmtFlops(v) {
    const p = fmtFlopsParts(v);
    return p.num == null ? '—' : `${p.num} ${p.unit}`;
  }
  function fmtFlopsShort(v) {
    const p = fmtFlopsParts(v);
    if (p.num == null) return '—';
    const u = { EFLOPS: 'EF', PFLOPS: 'PF', TFLOPS: 'TF', GFLOPS: 'GF', MFLOPS: 'MF' }[p.unit] || '';
    return p.num + u;
  }
  function fmtTops(v) {
    if (isNil(v)) return '—';
    const n = Number(v);
    if (n >= 1e15) return (n / 1e15).toFixed(2) + ' POPS';
    if (n >= 1e12) return (n / 1e12).toFixed(2) + ' TOPS';
    if (n >= 1e9) return (n / 1e9).toFixed(2) + ' GOPS';
    return n.toFixed(0) + ' OPS';
  }
  function fmtInt(v) {
    if (isNil(v)) return '—';
    return Number(v).toLocaleString('en-US', { maximumFractionDigits: 0 });
  }
  function fmtUptime(sec) {
    if (isNil(sec)) return '—';
    const s = Number(sec);
    if (s >= 86400) return (s / 86400).toFixed(1) + ' 天';
    if (s >= 3600) return (s / 3600).toFixed(1) + ' 小时';
    return Math.round(s / 60) + ' 分';
  }

  const TOOLTIP_DARK = {
    // 挂到 body 避免被 .panel 的 overflow:hidden 裁掉（QoS 悬浮窗不显示的根因之一）
    appendToBody: true,
    confine: true,
    backgroundColor: 'rgba(9, 22, 44, 0.96)',
    borderColor: 'rgba(56, 189, 248, 0.55)',
    borderWidth: 1,
    padding: [8, 12],
    textStyle: { color: '#e6f1ff', fontSize: 12 },
    extraCssText: 'box-shadow: 0 6px 20px rgba(0,0,0,0.5); border-radius: 6px; z-index: 9999; pointer-events: none;',
  };

  const ICONS = {
    flops: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>',
    cluster: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>',
    node: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="4" width="20" height="6" rx="1.5"/><rect x="2" y="14" width="20" height="6" rx="1.5"/><path d="M6 7h.01M6 17h.01"/></svg>',
    cpu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="5" y="5" width="14" height="14" rx="2"/><path d="M9 1v4M15 1v4M9 19v4M15 19v4M1 9h4M1 15h4M19 9h4M19 15h4"/></svg>',
    mem: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="4" y="5" width="16" height="14" rx="2"/><path d="M8 9v6M12 9v6M16 9v6"/></svg>',
    net: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="3"/><circle cx="5" cy="5" r="2"/><circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><circle cx="19" cy="19" r="2"/><path d="M6.5 6.5 10 10M17.5 6.5 14 10M6.5 17.5 10 14M17.5 17.5 14 14"/></svg>',
    gpu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="9" cy="12" r="3"/><path d="M15 10h4M15 14h4M5 18v2M19 18v2"/></svg>',
  };

  // ===== 网页全屏（隐藏 base.html chrome） =====
  function resizeAllCharts() {
    [mapChart, rankChart, loadRankChart, trafficChart, qosChart].forEach((c) => { if (c) c.resize(); });
  }
  function getAppLayout() { return document.querySelector('.app-layout'); }
  function isWebFullscreen() {
    const l = getAppLayout();
    return !!l && l.classList.contains('web-fullscreen');
  }
  function updateFullscreenBtn() {
    const btn = $('#dsFullscreen');
    if (!btn) return;
    const on = isWebFullscreen();
    btn.title = on ? '退出网页全屏（Esc）' : '网页全屏';
    btn.setAttribute('aria-label', btn.title);
    btn.style.borderColor = on ? '#67e8f9' : '';
    requestAnimationFrame(() => requestAnimationFrame(resizeAllCharts));
  }
  function toggleWebFullscreen() {
    const l = getAppLayout();
    if (!l) return;
    l.classList.toggle('web-fullscreen');
    updateFullscreenBtn();
  }

  // ===== 时钟 =====
  function startClock() {
    const week = ['星期日', '星期一', '星期二', '星期三', '星期四', '星期五', '星期六'];
    const pad = (n) => String(n).padStart(2, '0');
    function tick() {
      const d = new Date();
      const dEl = $('#dsDateText'), wEl = $('#dsWeekText'), tEl = $('#dsTimeText');
      if (dEl) dEl.textContent = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
      if (wEl) wEl.textContent = week[d.getDay()];
      if (tEl) tEl.textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    }
    tick();
    setInterval(tick, 1000);
  }

  // ===== 轻量粒子背景 =====
  function renderParticles() {
    const wrap = $('#dsParticles');
    if (!wrap) return;
    for (let i = 0; i < 22; i++) {
      const p = document.createElement('div');
      p.className = 'particle';
      p.style.left = (Math.random() * 100) + '%';
      p.style.top = (20 + Math.random() * 80) + '%';
      p.style.animationDelay = (Math.random() * 8).toFixed(1) + 's';
      p.style.animationDuration = (8 + Math.random() * 6).toFixed(1) + 's';
      wrap.appendChild(p);
    }
  }

  // ===== KPI 指标带 =====
  let lastOverview = null;
  let lastScreen = null;
  let lastClusters = [];

  function renderKpis() {
    const strip = $('#kpiStrip');
    if (!strip || !lastOverview) return;
    const d = lastOverview;
    const v = (k) => ((d[k] || {}).value);
    const sc = lastScreen || {};
    const comp = sc.compute || {};
    const net = sc.network || {};

    const totCl = sc.clusters_total != null ? sc.clusters_total : v('online_clusters');
    const online = v('online_nodes'), totalNodes = v('total_nodes');
    const sla = (online != null && totalNodes) ? (online / totalNodes * 100) : null;

    const fp64Item = d.flops_fp64 || {}; // metric_card 已自适应换算为 TFLOPS 等，直接用 value + unit
    const cpuFlops = comp.cpu_flops || {}, gpuFlops = comp.gpu_flops || {};
    const fp32Sum = (cpuFlops.fp32 || 0) + (gpuFlops.fp32 || 0);
    const cpuFp64 = cpuFlops.fp64;

    const items = [
      { icon: ICONS.flops, label: '全网峰值算力 FP64', val: isNil(fp64Item.value) ? null : String(fp64Item.value), unit: fp64Item.unit || 'TFLOPS', sub: fp32Sum > 0 ? `FP32 峰值 ${fmtFlops(fp32Sum)}` : 'CPU + GPU 装机峰值' },
      { icon: ICONS.cluster, label: '算力集群', val: isNil(v('online_clusters')) ? null : String(v('online_clusters')), unit: '座', sub: totCl != null ? `规划集群共 ${totCl} 座` : '' },
      { icon: ICONS.node, label: '在线节点', val: isNil(online) ? null : `${online} / ${totalNodes}`, unit: '台', sub: sla != null ? `节点健康度 ${sla.toFixed(2)}%` : '' },
      { icon: ICONS.cpu, label: 'CPU 核心规模', val: isNil(v('cpu_cores')) ? null : fmtInt(v('cpu_cores')), unit: '核', sub: cpuFp64 != null ? `CPU FP64 ${fmtFlops(cpuFp64)}` : '' },
      { icon: ICONS.gpu, label: 'GPU 加速卡', val: (comp.gpu_cards != null ? String(comp.gpu_cards) : null), unit: '张', sub: comp.npu_cards != null ? `昇腾 NPU 芯片 ${comp.npu_cards} 颗` : (gpuFlops.fp64 != null ? `GPU FP64 ${fmtFlops(gpuFlops.fp64)}` : '') },
      { icon: ICONS.mem, label: '内存总容量', val: isNil(v('memory_total')) ? null : String(v('memory_total')), unit: (d.memory_total || {}).unit || 'TB', sub: '采集节点内存装机总量' },
      { icon: ICONS.net, label: 'SDN 网络链路', val: isNil(v('links')) ? null : String(v('links')), unit: (d.links || {}).unit || '条', sub: `交换机 ${isNil(v('switches')) ? '—' : v('switches')} 台 · 主机 ${isNil(v('hosts')) ? '—' : v('hosts')} 个` },
    ];
    strip.innerHTML = items.map((it) => `<div class="kpi-card">
      <div class="kpi-icon">${it.icon}</div>
      <div class="kpi-info">
        <div class="kpi-label">${esc(it.label)}</div>
        <div class="kpi-value${it.val == null ? ' empty' : ''}">${it.val == null ? '—' : esc(it.val)}${it.val != null && it.unit ? `<span class="unit">${esc(it.unit)}</span>` : ''}</div>
        <div class="kpi-sub">${esc(it.sub || '—')}</div>
      </div>
    </div>`).join('');

    const slaEl = $('#dsHeaderSla');
    if (slaEl) slaEl.textContent = sla == null ? '—' : sla.toFixed(2) + '%';
    const hStat = $('#dsHeaderStatus');
    if (hStat) hStat.textContent = d.prom_ok ? '数据链路正常' : '数据链路异常';

    // 地图上方四个统计
    const msC = $('#msClusters'), msN = $('#msNodes'), msH = $('#msHealth');
    if (msC) msC.textContent = isNil(v('online_clusters')) ? '—' : v('online_clusters');
    if (msN) msN.textContent = isNil(online) ? '—' : online;
    if (msH) msH.textContent = sla == null ? '—' : Math.round(sla) + '%';
  }

  async function refreshOverview() {
    try {
      const r = await fetch('/api/metrics/overview');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      lastOverview = await r.json();
      renderKpis();
    } catch (e) { /* 保留上次 */ }
  }

  // ===== 地图 =====
  let mapChart = null;
  let chinaGeoJson = null;
  let allClusters = [];
  let currentMap = 'china';
  let provinceBBox = null;

  // 相邻集群标签防重叠微调（只调标签位置，不改经纬度坐标）
  const LABEL_POS = { keda: 'left', zhuzhou: 'bottom', changsha: 'right', orangePI: 'top' };

  function visibleClusters() {
    if (currentMap === 'china') return allClusters;
    return allClusters.filter((c) => c.province === currentMap);
  }

  function featureBBox(feature) {
    const g = (feature || {}).geometry || {};
    const polys = g.type === 'MultiPolygon' ? g.coordinates : (g.type === 'Polygon' ? [g.coordinates] : []);
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const poly of polys) {
      for (const ring of poly) {
        for (const p of ring) {
          if (p[0] < minX) minX = p[0];
          if (p[1] < minY) minY = p[1];
          if (p[0] > maxX) maxX = p[0];
          if (p[1] > maxY) maxY = p[1];
        }
      }
    }
    return Number.isFinite(minX) ? [minX, minY, maxX, maxY] : null;
  }

  function clampToProvince(pt) {
    if (currentMap === 'china' || !provinceBBox || !Array.isArray(pt)) return pt;
    const [minLng, minLat, maxLng, maxLat] = provinceBBox;
    const lng = Math.min(Math.max(pt[0], minLng), maxLng);
    const lat = Math.min(Math.max(pt[1], minLat), maxLat);
    return (lng === pt[0] && lat === pt[1]) ? pt : [lng, lat];
  }

  function buildMapOption() {
    const peakOf = (c) => (c.flops && c.flops.fp64 > 0 ? c.flops.fp64 : 0);
    // 先按 FP64 降序再按 id 排序，保证后端 set 遍历顺序不影响点序
    const visible = visibleClusters().slice().sort((a, b) => {
      const diff = peakOf(b) - peakOf(a);
      if (diff !== 0) return diff;
      return String(a.id || '').localeCompare(String(b.id || ''));
    });
    const hubs = visible.filter((c) => peakOf(c) > HUB_FLOPS_THRESHOLD);
    const edges = visible.filter((c) => peakOf(c) <= HUB_FLOPS_THRESHOLD);

    let geoCenter, geoZoom;
    if (currentMap === 'china') {
      geoCenter = undefined;
      geoZoom = 1.15;
    } else if (visible.length > 0) {
      let minLng = Infinity, maxLng = -Infinity, minLat = Infinity, maxLat = -Infinity;
      visible.forEach((c) => {
        const [lng, lat] = c.location;
        minLng = Math.min(minLng, lng); maxLng = Math.max(maxLng, lng);
        minLat = Math.min(minLat, lat); maxLat = Math.max(maxLat, lat);
      });
      geoCenter = [(minLng + maxLng) / 2, (minLat + maxLat) / 2];
      const ptSpan = Math.max(maxLng - minLng, maxLat - minLat, 0.05);
      if (provinceBBox) {
        const provSpan = Math.max(provinceBBox[2] - provinceBBox[0], provinceBBox[3] - provinceBBox[1]);
        geoZoom = Math.max(1, Math.min(12, (provSpan / ptSpan) * 0.6));
      } else {
        geoZoom = Math.max(3, Math.min(8, 5 + Math.log2(1 / ptSpan)));
      }
    } else {
      geoCenter = undefined;
      geoZoom = 4.5;
    }

    const links = [];
    for (let i = 0; i < hubs.length; i++) {
      for (let j = i + 1; j < hubs.length; j++) {
        links.push({ coords: [clampToProvince(hubs[i].location), clampToProvince(hubs[j].location)] });
      }
    }
    edges.forEach((e) => {
      const nearest = hubs
        .map((h) => ({ h, d: (h.location[0] - e.location[0]) ** 2 + (h.location[1] - e.location[1]) ** 2 }))
        .sort((a, b) => a.d - b.d)[0];
      if (nearest) links.push({ coords: [clampToProvince(nearest.h.location), clampToProvince(e.location)] });
    });

    const toPoint = (c) => ({
      name: c.name,
      id: c.id,
      value: clampToProvince(c.location),
      online_nodes: c.online_nodes,
      total_nodes: c.total_nodes,
      status: c.status,
      flops: c.flops,
      label: { position: LABEL_POS[c.id] || 'right' },
    });

    return {
      backgroundColor: 'transparent',
      tooltip: Object.assign({}, TOOLTIP_DARK, {
        trigger: 'item',
        formatter: (p) => {
          if (p.componentType === 'geo') {
            const cnt = allClusters.filter((c) => c.province === p.name).length;
            return cnt ? `<b>${esc(p.name)}</b><br/><span style="color:#7c9bc4">覆盖 ${cnt} 个集群 · 点击下钻</span>` : esc(p.name);
          }
          const d = p.data || {};
          if (p.seriesType === 'effectScatter' || p.seriesType === 'scatter') {
            return `<b>${esc(p.name)}</b> <span style="color:#67e8f9">${p.seriesType === 'effectScatter' ? '· 算力枢纽' : '· 边缘节点'}</span><br/>`
              + `状态：${esc(CLUSTER_STATUS_LABEL[d.status] || '未知')}<br/>`
              + `节点：${d.online_nodes != null ? d.online_nodes : '—'} / ${d.total_nodes != null ? d.total_nodes : '—'}<br/>`
              + `FP64 峰值：${fmtFlops(d.flops && d.flops.fp64)}<br/>`
              + `<span style="color:#7c9bc4">点击进入集群详情</span>`;
          }
          return '';
        },
      }),
      geo: {
        map: currentMap,
        roam: false,
        zoom: geoZoom,
        center: geoCenter,
        // 全国视图沿用验证过的 ['50%','58%'] + '96%'（保证漠河/北方不被顶部裁切）
        layoutCenter: currentMap === 'china' ? ['50%', '58%'] : ['50%', '50%'],
        layoutSize: currentMap === 'china' ? '96%' : '88%',
        label: { show: false },
        tooltip: { show: true },
        itemStyle: {
          areaColor: {
            type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
            colorStops: [
              { offset: 0, color: 'rgba(16, 62, 120, 0.82)' },
              { offset: 1, color: 'rgba(10, 36, 82, 0.85)' },
            ],
          },
          borderColor: 'rgba(56, 189, 248, 0.65)',
          borderWidth: 1,
          shadowColor: 'rgba(14, 165, 233, 0.45)',
          shadowBlur: 18,
          shadowOffsetY: 6,
        },
        emphasis: {
          itemStyle: { areaColor: 'rgba(36, 116, 196, 0.9)', borderColor: '#67e8f9' },
          label: { show: false },
        },
        select: { disabled: true },
      },
      series: [
        {
          name: '骨干网络',
          type: 'lines',
          coordinateSystem: 'geo',
          zlevel: 2,
          silent: true,
          lineStyle: { color: '#38bdf8', width: 1, opacity: 0.45, curveness: 0.25 },
          effect: { show: true, period: 5, trailLength: 0.4, symbol: 'arrow', symbolSize: 5, color: '#bae6fd' },
          data: links,
        },
        {
          name: '边缘节点',
          type: 'scatter',
          coordinateSystem: 'geo',
          zlevel: 3,
          symbolSize: 9,
          itemStyle: {
            color: (p) => STATUS_COLOR[statusKey(p.data.status)],
            borderColor: '#07152b',
            borderWidth: 1.5,
            shadowBlur: 10,
            shadowColor: 'rgba(56, 189, 248, 0.6)',
          },
          label: {
            show: true, position: 'right', distance: 5,
            color: '#b6d0f5', fontSize: 11,
            formatter: (p) => `${p.name}`,
          },
          labelLayout: { moveOverlap: 'shiftY' },
          data: edges.filter((c) => Array.isArray(c.location) && c.location.length === 2).map(toPoint),
        },
        {
          name: '算力枢纽',
          type: 'effectScatter',
          coordinateSystem: 'geo',
          zlevel: 4,
          symbolSize: 13,
          showEffectOn: 'render',
          rippleEffect: { brushType: 'stroke', scale: 4, period: 3 },
          itemStyle: {
            color: (p) => STATUS_COLOR[statusKey(p.data.status)],
            borderColor: '#ffffff',
            borderWidth: 1,
            shadowBlur: 14,
            shadowColor: 'rgba(103, 232, 249, 0.7)',
          },
          label: {
            show: true, position: 'right', distance: 7,
            color: '#ffffff', fontSize: 12, fontWeight: 600,
            textBorderColor: 'rgba(4, 11, 24, 0.9)', textBorderWidth: 3,
            formatter: (p) => p.name,
          },
          labelLayout: { moveOverlap: 'shiftY' },
          data: hubs.filter((c) => Array.isArray(c.location) && c.location.length === 2).map(toPoint),
        },
      ],
    };
  }

  function renderMapProvChips() {
    const box = $('#mapProvChips');
    if (!box) return;
    if (currentMap !== 'china' || !chinaGeoJson || !allClusters.length) {
      box.innerHTML = '';
      return;
    }
    const validProv = new Set(chinaGeoJson.features.map((f) => f.properties.name));
    const provs = [];
    allClusters.forEach((c) => {
      if (c.province && validProv.has(c.province) && !provs.includes(c.province)) provs.push(c.province);
    });
    box.innerHTML = provs.map((p) => `<button type="button" class="prov-chip" data-prov="${esc(p)}">▸ ${esc(p.replace(/省$/, ''))}集群</button>`).join('');
    box.querySelectorAll('.prov-chip').forEach((btn) => {
      btn.addEventListener('click', () => drillDownToProvince(btn.getAttribute('data-prov')));
    });
  }

  function drillDownToProvince(provinceName) {
    if (!chinaGeoJson || !mapChart) return;
    const feature = chinaGeoJson.features.find((f) => f.properties.name === provinceName);
    if (!feature) return;
    echarts.registerMap(provinceName, { type: 'FeatureCollection', features: [feature] });
    currentMap = provinceName;
    provinceBBox = featureBBox(feature);
    renderMapProvChips();
    const backBtn = $('#mapBack');
    if (backBtn) backBtn.hidden = false;
    const crumb = $('#mapCrumb');
    if (crumb) crumb.textContent = `${provinceName} · ${visibleClusters().length} 个集群`;
    mapChart.setOption(buildMapOption(), true);
  }

  function drillUpToChina() {
    currentMap = 'china';
    provinceBBox = null;
    renderMapProvChips();
    const backBtn = $('#mapBack');
    if (backBtn) backBtn.hidden = true;
    const crumb = $('#mapCrumb');
    if (crumb) crumb.textContent = '全国视图 · 点击省份或左上角胶囊下钻';
    if (mapChart) mapChart.setOption(buildMapOption(), true);
  }

  // 集群数据抓取独立于 ECharts：即使图表不可用，排行/底部药丸/集群表仍有数据
  async function refreshMapData() {
    try {
      const r = await fetch('/api/metrics/map');
      const data = await r.json();
      allClusters = (data.clusters || []).filter((c) => Array.isArray(c.location) && c.location.length === 2);
      renderMapProvChips();
      renderNodePills();
      renderRankChart();
      if (mapChart && mapChart.setOption) {
        // 当前在省视图时若该省已无集群，不强制跳回（保持用户当前视图）
        mapChart.setOption(buildMapOption(), true);
      }
    } catch (e) { /* 保留上次 */ }
  }

  async function initMap() {
    const el = $('#chartMap');
    if (!el || typeof echarts === 'undefined') return;
    mapChart = echarts.init(el);
    try {
      const resp = await fetch('/static/data/china.json');
      chinaGeoJson = await resp.json();
      echarts.registerMap('china', chinaGeoJson);
      renderMapProvChips();
    } catch (e) {
      console.error('china.json 加载失败:', e);
      return;
    }
    mapChart.setOption(buildMapOption(), true);

    mapChart.on('click', (params) => {
      if (params.seriesType === 'effectScatter' || params.seriesType === 'scatter') {
        if (params.data && params.data.id) {
          location.href = '/resource/clusters/' + encodeURIComponent(params.data.id);
        }
        return;
      }
      if (params.componentType === 'geo' && currentMap === 'china' && params.name) {
        const hasClusters = allClusters.some((c) => c.province === params.name);
        if (hasClusters) drillDownToProvince(params.name);
      }
    });

    const backBtn = $('#mapBack');
    if (backBtn) backBtn.addEventListener('click', drillUpToChina);
  }

  // ===== 集群实时运行一览（中部下方面板） =====
  async function refreshClusterBrief() {
    try {
      const r = await fetch('/api/metrics/clusters');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const data = await r.json();
      lastClusters = data.items || [];
      renderClusterBrief();
    } catch (e) { /* 保留上次 */ }
  }

  function miniPct(p) {
    if (isNil(p)) return DASH;
    return `<span style="display:inline-flex;align-items:center;"><span class="ds-mini-bar"><i style="width:${Math.min(100, Math.max(0, p))}%"></i></span>${Number(p).toFixed(1)}%</span>`;
  }

  function renderClusterBrief() {
    const tb = $('#clusterBriefBody');
    if (!tb) return;
    if (!lastClusters.length) {
      tb.innerHTML = '<tr><td colspan="6" class="ds-table-empty">暂无集群数据</td></tr>';
      renderLoadRankChart();
      return;
    }
    const sorted = lastClusters.slice().sort((a, b) => ((b.flops_peak || {}).fp64 || 0) - ((a.flops_peak || {}).fp64 || 0));
    tb.innerHTML = sorted.map((c) => {
      const sk = statusKey(c.status);
      const col = STATUS_COLOR[sk];
      return `<tr data-cid="${esc(c.id)}" title="点击查看 ${esc(c.name)} 集群详情">
        <td><span style="font-weight:600;color:#f8fafc">${esc(c.name || c.id)}</span> <span style="color:#6884ad;font-size:11px;margin-left:3px">${esc(c.province || '')}</span></td>
        <td><span class="ds-status-pill" style="color:${col}"><i style="background:${col}"></i>${esc(CLUSTER_STATUS_LABEL[c.status] || '未知')}</span></td>
        <td>${c.online_nodes != null ? c.online_nodes : 0}/${c.total_nodes != null ? c.total_nodes : 0}</td>
        <td>${miniPct(c.cpu_usage)}</td>
        <td>${miniPct(c.mem_usage)}</td>
        <td style="color:#67e8f9">${fmtFlops((c.flops_peak || {}).fp64)}</td>
      </tr>`;
    }).join('');
    tb.querySelectorAll('tr[data-cid]').forEach((tr) => {
      tr.addEventListener('click', () => {
        location.href = '/resource/clusters/' + encodeURIComponent(tr.getAttribute('data-cid'));
      });
    });
    renderLoadRankChart();
  }

  // ===== 集群 FP64 算力排行（横向条形，单色序列 + 末端数值直标） =====
  let rankChart = null;
  function renderRankChart() {
    const el = $('#chartComputeRank');
    if (!el || typeof echarts === 'undefined') return;
    if (!rankChart) rankChart = echarts.init(el);
    // 注意：/api/metrics/map 的算力字段名是 flops（不是 /clusters 的 flops_peak）
    const sorted = allClusters.slice().sort((a, b) => {
      const fa = (a.flops && a.flops.fp64) || 0;
      const fb = (b.flops && b.flops.fp64) || 0;
      if (fb !== fa) return fb - fa;
      return String(a.id || '').localeCompare(String(b.id || ''));
    }).slice(0, 6);
    const names = sorted.map((c) => c.name || c.id);
    const vals = sorted.map((c) => (c.flops && c.flops.fp64 > 0 ? c.flops.fp64 : 0));
    const hasVal = vals.some((v) => v > 0);

    rankChart.setOption({
      backgroundColor: 'transparent',
      tooltip: Object.assign({}, TOOLTIP_DARK, {
        trigger: 'item',
        formatter: (p) => {
          const c = sorted[p.dataIndex];
          return c ? `<b>${esc(c.name)}</b>（${esc(c.province || '—')}）<br/>FP64：${fmtFlops((c.flops || {}).fp64)}<br/>节点：${c.online_nodes}/${c.total_nodes}` : '';
        },
      }),
      grid: { left: 6, right: 62, top: 4, bottom: 2, containLabel: true },
      xAxis: { type: 'value', show: false, max: vals.length ? Math.max(...vals) * 1.05 : 1 },
      yAxis: {
        type: 'category',
        inverse: true, // 最大值排在最上方
        data: names,
        axisLine: { show: false },
        axisTick: { show: false },
        axisLabel: { color: '#cfe5ff', fontSize: 12 },
      },
      graphic: hasVal ? [] : [{
        type: 'text', left: 'center', top: 'middle',
        style: { text: '暂无算力数据', fill: '#6884ad', fontSize: 12 },
      }],
      series: [{
        type: 'bar',
        data: vals,
        barMaxWidth: 12,
        itemStyle: { color: '#338ced', borderRadius: [0, 4, 4, 0] },
        label: { show: true, position: 'right', distance: 6, color: '#e6f1ff', fontSize: 11, formatter: (p) => (p.value > 0 ? fmtFlopsShort(p.value) : '—') },
      }],
    }, true);
  }

  // ===== 算力装机结构（CPU/GPU FLOPS 与 NPU TOPS 分开） =====
  function renderComputeBreakdown() {
    const el = $('#computeBreakdown');
    if (!el) return;
    if (!lastScreen) {
      el.innerHTML = '<div class="ds-empty">加载算力结构…</div>';
      return;
    }
    const c = lastScreen.compute || {};
    const cf = c.cpu_flops || {}, gf = c.gpu_flops || {}, nf = c.npu_flops || {};
    const cpu64 = cf.fp64 || 0, gpu64 = gf.fp64 || 0;
    const totalFlops = cpu64 + gpu64;
    const cpuShare = totalFlops > 0 ? (cpu64 / totalFlops) * 100 : 0;
    const gpuShare = totalFlops > 0 ? (gpu64 / totalFlops) * 100 : 0;

    el.innerHTML = `<div class="cb-list">
      <div class="cb-row">
        <div class="cb-top"><span class="cb-name"><i class="cb-swatch" style="background:#338ced"></i>CPU 浮点峰值</span><span class="cb-val">${isNil(cf.fp64) ? '—' : fmtFlops(cf.fp64)}</span></div>
        <div class="cb-bar"><div class="cb-fill" style="width:${cpuShare}%;background:#338ced"></div></div>
        <div class="cb-sub"><span>FP32 ${fmtFlops(cf.fp32)}</span><span>占 FLOPS 合计 ${totalFlops > 0 ? cpuShare.toFixed(1) + '%' : '—'}</span></div>
      </div>
      <div class="cb-row">
        <div class="cb-top"><span class="cb-name"><i class="cb-swatch" style="background:#e76624"></i>GPU 浮点峰值</span><span class="cb-val">${isNil(gf.fp64) ? '—' : fmtFlops(gf.fp64)}</span></div>
        <div class="cb-bar"><div class="cb-fill" style="width:${gpuShare}%;background:#e76624"></div></div>
        <div class="cb-sub"><span>${c.gpu_cards != null ? c.gpu_cards + ' 张卡 · ' : ''}FP32 ${fmtFlops(gf.fp32)}</span><span>占 FLOPS 合计 ${totalFlops > 0 ? gpuShare.toFixed(1) + '%' : '—'}</span></div>
      </div>
      <div class="cb-row">
        <div class="cb-top"><span class="cb-name"><i class="cb-swatch" style="background:#00a888"></i>NPU 定点算力 (INT8)</span><span class="cb-val" style="color:#5eead4">${fmtTops(nf.int8)}</span></div>
        <div class="cb-sub"><span>${c.npu_cards != null ? c.npu_cards + ' 颗昇腾芯片' : '芯片数 —'}</span><span>FP16 换算 ${fmtFlops(nf.fp16)}</span></div>
      </div>
      <div class="cb-note">INT8 为定点 TOPS，不与 FLOPS 相加。</div>
    </div>`;
  }

  // ===== 集群实时负载排行（CPU 利用率，与上方静态峰值算力排行互补） =====
  let loadRankChart = null;
  function renderLoadRankChart() {
    const el = $('#chartLoadRank');
    if (!el || typeof echarts === 'undefined') return;
    if (!loadRankChart) loadRankChart = echarts.init(el);

    // 确定性排序：有 CPU 数据的按 CPU 降序在前，离线/未采集集群排末尾单独标注「离线」
    const sorted = (lastClusters || []).slice().sort((a, b) => {
      const va = isNil(a.cpu_usage) ? -1 : a.cpu_usage;
      const vb = isNil(b.cpu_usage) ? -1 : b.cpu_usage;
      if (vb !== va) return vb - va;
      return String(a.name || a.id || '').localeCompare(String(b.name || b.id || ''));
    });
    const names = sorted.map((c) => (c.name || c.id || '—') + (c.province ? ` ${c.province}` : ''));
    const vals = sorted.map((c) => (isNil(c.cpu_usage) ? 0 : Number(c.cpu_usage)));
    const hasAny = sorted.some((c) => !isNil(c.cpu_usage));

    loadRankChart.setOption({
      backgroundColor: 'transparent',
      tooltip: Object.assign({}, TOOLTIP_DARK, {
        trigger: 'item',
        formatter: (p) => {
          const c = sorted[p.dataIndex];
          if (!c) return '';
          if (isNil(c.cpu_usage)) {
            return `<b>${esc(c.name)}</b><br/>当前状态：离线 / 未采集到指标`;
          }
          const memTxt = isNil(c.mem_usage) ? '—' : Number(c.mem_usage).toFixed(1) + '%';
          return `<b>${esc(c.name)}</b>（${esc(c.province || '—')}）<br/>CPU 利用率：${Number(c.cpu_usage).toFixed(1)}%<br/>内存利用率：${memTxt}<br/>在线节点：${c.online_nodes != null ? c.online_nodes : 0}/${c.total_nodes != null ? c.total_nodes : 0}`;
        },
      }),
      grid: { left: 6, right: 54, top: 6, bottom: 2, containLabel: true },
      xAxis: {
        type: 'value', show: false, min: 0,
        max: vals.length ? Math.max(Math.max(...vals) * 1.15, 10) : 100,
      },
      yAxis: {
        type: 'category', inverse: true, data: names,
        axisLine: { show: false }, axisTick: { show: false },
        axisLabel: {
          color: '#cfe5ff', fontSize: 12,
          formatter: (val, idx) => (sorted[idx] && isNil(sorted[idx].cpu_usage)) ? `{off|${val}}` : val,
          rich: { off: { color: '#6884ad', fontSize: 12 } },
        },
      },
      graphic: hasAny ? [] : [{
        type: 'text', left: 'center', top: 'middle',
        style: { text: '暂无负载数据', fill: '#6884ad', fontSize: 12 },
      }],
      series: [{
        type: 'bar',
        data: sorted.map((c) => ({
          value: isNil(c.cpu_usage) ? 0 : Number(c.cpu_usage),
          itemStyle: isNil(c.cpu_usage)
            ? { color: 'rgba(100, 116, 139, 0.18)', borderRadius: [0, 4, 4, 0] }
            : { color: '#338ced', borderRadius: [0, 4, 4, 0] },
        })),
        barMaxWidth: 11,
        label: {
          show: true, position: 'right', distance: 6, fontSize: 11,
          color: '#e6f1ff',
          formatter: (p) => {
            const c = sorted[p.dataIndex];
            return (c && !isNil(c.cpu_usage)) ? Number(c.cpu_usage).toFixed(1) + '%' : '';
          },
        },
      }],
    }, true);
  }

  // ===== 24h 网络流量折线 =====
  let trafficChart = null;
  function initTrafficChart() {
    const el = $('#chartTraffic');
    if (!el || typeof echarts === 'undefined') return;
    trafficChart = echarts.init(el);

    function render(payload) {
      const rx = (payload && payload.rx) || [];
      const tx = (payload && payload.tx) || [];
      const times = rx.length ? rx.map((d) => d.time) : tx.map((d) => d.time);
      if (!times.length) {
        trafficChart.setOption({
          graphic: [{ type: 'text', left: 'center', top: 'middle', style: { text: '暂无流量数据', fill: '#6884ad', fontSize: 12 } }],
          series: [],
        }, true);
        return;
      }
      const align = (rows) => {
        const m = new Map(rows.map((d) => [d.time, d.value]));
        return times.map((t) => (m.has(t) ? m.get(t) : null));
      };
      trafficChart.setOption({
        backgroundColor: 'transparent',
        animation: false,
        tooltip: Object.assign({}, TOOLTIP_DARK, {
          trigger: 'axis',
          axisPointer: { type: 'line', lineStyle: { color: 'rgba(56,189,248,0.5)', type: 'solid' } },
          valueFormatter: (v) => (isNil(v) ? '无数据' : Number(v).toFixed(2) + ' Mbps'),
        }),
        legend: { data: ['入向流量', '出向流量'], textStyle: { color: '#a8c3e8', fontSize: 11 }, top: 0, left: 4, itemWidth: 12, itemHeight: 8, itemGap: 16 },
        grid: { top: 30, left: 10, right: 14, bottom: 6, containLabel: true },
        xAxis: {
          type: 'category', data: times, boundaryGap: false,
          axisLine: { lineStyle: { color: 'rgba(56,189,248,0.25)' } },
          axisLabel: { color: '#7c9bc4', fontSize: 10, hideOverlap: true },
          axisTick: { show: false },
        },
        yAxis: {
          type: 'value',
          axisLine: { show: false },
          axisLabel: { color: '#7c9bc4', fontSize: 10 },
          splitLine: { lineStyle: { color: 'rgba(56,189,248,0.09)', type: 'solid' } },
        },
        series: [
          {
            name: '入向流量', type: 'line', smooth: false, showSymbol: false, symbol: 'circle', symbolSize: 5,
            connectNulls: false,
            lineStyle: { width: 2, color: '#338ced' },
            itemStyle: { color: '#338ced' },
            areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [{ offset: 0, color: 'rgba(51,140,237,0.28)' }, { offset: 1, color: 'rgba(51,140,237,0.01)' }]) },
            data: align(rx),
          },
          {
            name: '出向流量', type: 'line', smooth: false, showSymbol: false, symbol: 'circle', symbolSize: 5,
            connectNulls: false,
            lineStyle: { width: 2, color: '#00a888' },
            itemStyle: { color: '#00a888' },
            data: align(tx),
          },
        ],
      }, true);
    }

    render(CONFIG.initialBandwidth);
    async function refresh() {
      try {
        const r = await fetch('/api/metrics/bandwidth');
        render(await r.json());
      } catch (e) { /* 保留上次 */ }
    }
    refresh();
    setInterval(refresh, CHARTS_MS);
  }

  // ===== QoS 雷达 + 右侧分值条 =====
  let qosChart = null;
  function initQosChart() {
    const el = $('#chartQos');
    if (el && typeof echarts !== 'undefined') qosChart = echarts.init(el);

    function buildTipHtml(list) {
      return list.map((d) => {
        const ok = !!(d.measured && d.score != null);
        const shortDetail = (d.detail || '').split('，')[0];
        return `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;line-height:1.75">
          <span style="white-space:nowrap"><span style="color:${ok ? '#67e8f9' : '#94a3b8'}">${ok ? '●' : '○'}</span> ${esc(d.label)}</span>
          <b style="white-space:nowrap">${ok ? Math.round(d.score) + ' 分' : '未采集'}</b>
          <span style="color:#7c9bc4;font-size:11px;max-width:150px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(d.detail || '')}">${esc(shortDetail)}</span>
        </div>`;
      }).join('');
    }

    function render(dims) {
      const list = dims || [];
      const barsEl = $('#qosBars');
      if (barsEl) {
        barsEl.innerHTML = list.map((d, idx) => {
          const ok = !!(d.measured && d.score != null);
          const col = ok ? (d.score >= 80 ? '#10d9a0' : d.score >= 60 ? '#38bdf8' : '#fbbf24') : '#64748b';
          const detailTip = d.detail || '';
          return `<div class="qb-row" data-idx="${idx}" title="${esc(d.label)}：${esc(detailTip)}">
            <div class="qb-top"><span>${esc(d.label)}</span>${ok ? `<span class="qb-val">${Math.round(d.score)}</span>` : '<span class="qb-unmeasured">— 未采集</span>'}</div>
            <div class="qb-track"><div class="qb-fill" style="width:${ok ? Math.min(100, Math.max(0, d.score)) : 0}%;background:${col}"></div></div>
          </div>`;
        }).join('');
        // 鼠标经过右侧/下方维度格时也弹出完整评分悬浮窗
        if (qosChart) {
          barsEl.querySelectorAll('.qb-row').forEach((row) => {
            row.addEventListener('mouseenter', () => {
              qosChart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: 0 });
            });
          });
          if (!barsEl._leaveBound) {
            barsEl._leaveBound = true;
            barsEl.addEventListener('mouseleave', () => {
              if (qosChart) qosChart.dispatchAction({ type: 'hideTip' });
            });
          }
        }      }
      if (!qosChart) return;
      const values = list.map((d) => (d.measured && d.score != null ? d.score : 0));
      qosChart.setOption({
        tooltip: Object.assign({}, TOOLTIP_DARK, {
          trigger: 'item',
          triggerOn: 'mousemove',
          confine: true,
          formatter: () => buildTipHtml(list),
        }),
        radar: {
          center: ['50%', '52%'],
          radius: '64%',
          axisNameGap: 6,
          indicator: list.map((d) => ({ name: d.label, max: 100 })),
          axisName: { color: '#a8c3e8', fontSize: 11 },
          splitLine: { lineStyle: { color: 'rgba(56,189,248,0.2)' } },
          splitArea: { areaStyle: { color: ['rgba(56,189,248,0.02)', 'rgba(56,189,248,0.05)'] } },
          axisLine: { lineStyle: { color: 'rgba(56,189,248,0.2)' } },
        },
        series: [{
          type: 'radar',
          symbol: 'circle',
          symbolSize: 6,
          lineStyle: { color: '#338ced', width: 2 },
          itemStyle: { color: '#67e8f9', borderColor: '#0b1830', borderWidth: 1 },
          areaStyle: { color: 'rgba(51,140,237,0.32)' },
          emphasis: {
            lineStyle: { width: 3, color: '#67e8f9' },
            areaStyle: { color: 'rgba(51,140,237,0.45)' },
          },
          data: [{ value: values, name: '当前评分' }],
        }],
      }, true);
    }

    async function refresh() {
      try {
        const r = await fetch('/api/metrics/qos');
        const data = await r.json();
        render(data.dimensions || []);
      } catch (e) { /* 保留上次 */ }
    }
    refresh();
    setInterval(refresh, CARDS_MS);
  }

  // ===== 链路丢包与控制面 =====
  async function refreshScreenExtra() {
    try {
      const r = await fetch('/api/metrics/screen');
      if (!r.ok) throw new Error('HTTP ' + r.status);
      lastScreen = await r.json();
      renderComputeBreakdown();
      renderLinkCp();
      renderKpis(); // 更新 KPI 副行里的 FP32 / CPU FP64 / 集群数
      // 骨干带宽利用率（实测占用 / OVS 额定速率）
      const net = lastScreen.network || {};
      const util = (net.usage_bps != null && net.capacity_bps > 0) ? (net.usage_bps / net.capacity_bps) * 100 : null;
      const msBw = $('#msBwUtil');
      if (msBw) msBw.textContent = util == null ? '—' : (util < 0.01 && util > 0 ? '<0.01' : util.toFixed(2)) + '%';
      if (msBw) msBw.title = net.usage_bps != null && net.capacity_bps != null
        ? `实测链路流量 ${(net.usage_bps / 1e6).toFixed(2)} Mbps / 额定 ${(net.capacity_bps / 1e6).toFixed(0)} Mbps`
        : '未采集到链路流量或速率';
    } catch (e) { /* 保留上次 */ }
  }

  function renderLinkCp() {
    const net = (lastScreen && lastScreen.network) || {};
    const listEl = $('#linkLossList');
    if (listEl) {
      const links = net.top_loss_links || [];
      const over = net.loss_over_1pct;
      const head = `<div class="ll-head"><span>链路（源 → 宿）· 丢包率 Top5</span><span>${over != null ? `丢包>1%：${over} 条 · ` : ''}右列为配置时延</span></div>`;
      const rows = links.length ? links.map((l) => {
        const loss = l.loss;
        const col = loss > 1 ? '#ff5c7a' : loss > 0.1 ? '#fbbf24' : '#10d9a0';
        return `<div class="ll-row" title="实测丢包 ${loss != null ? loss : '—'}% · netem 配置丢包 ${l.loss_configured != null ? l.loss_configured : '—'}% · 配置时延 ${l.delay_ms != null ? l.delay_ms : '—'} ms">
          <span class="ll-ep">${esc(l.source)} → ${esc(l.target)}</span>
          <span class="ll-loss" style="color:${col}">${loss != null ? Number(loss).toFixed(2) + '%' : '—'}</span>
          <span class="ll-delay">${l.delay_ms != null ? Number(l.delay_ms).toFixed(0) + ' ms' : '—'}</span>
        </div>`;
      }).join('') : '<div class="ds-empty">未采集到链路丢包数据</div>';
      listEl.innerHTML = head + rows;
    }
    const cpEl = $('#cpGrid');
    if (cpEl) {
      const items = [
        { l: '生效 QoS 规则', v: isNil(net.rules_active) ? '—' : String(Math.round(net.rules_active)) },
        { l: '路由决策/秒', v: isNil(net.routing_rate) ? '—' : String(net.routing_rate) },
        { l: '控制器在线', v: fmtUptime(net.controller_uptime_s) },
      ];
      cpEl.innerHTML = items.map((it) => `<div class="cp-item"><div class="v">${esc(it.v)}</div><div class="l">${esc(it.l)}</div></div>`).join('');
    }
  }

  // ===== 底部告警与集群药丸 =====
  async function refreshAlerts() {
    const el = $('#alertText');
    if (!el) return;
    try {
      const r = await fetch('/api/metrics/events');
      const data = await r.json();
      const items = data.items || [];
      const firing = items.filter((it) => it.state === 'firing');
      const label = $('#alertCountLabel');
      if (label) label.textContent = firing.length ? `实时告警 ${firing.length}` : '实时告警';
      if (!items.length) {
        el.classList.remove('anim');
        el.innerHTML = '<span style="color:#10d9a0">● 当前无告警事件</span>';
        return;
      }
      const sorted = [...items].sort((a, b) => (a.state === 'firing' ? 0 : 1) - (b.state === 'firing' ? 0 : 1));
      const html = sorted.slice(0, 12).map((it) => {
        const ts = it.lastUpdatedAt ? new Date(it.lastUpdatedAt * 1000).toLocaleTimeString('zh-CN', { hour12: false }) : '—';
        const tag = it.state === 'firing' ? '<b>● 触发</b>' : '<span style="color:#6884ad">○ 已恢复</span>';
        return `${tag} ${it.severity ? `[${esc(it.severity)}] ` : ''}${esc(it.alertname || '未知告警')} <i>[${ts}]</i>`;
      }).join(' &nbsp;·&nbsp; ');
      el.innerHTML = html + ' &nbsp;·&nbsp; ' + html;
      // 内容较短时不滚动，避免两端空隙过大
      requestAnimationFrame(() => {
        el.classList.toggle('anim', el.scrollWidth > el.parentElement.clientWidth);
      });
    } catch (e) {
      el.classList.remove('anim');
      el.innerHTML = '<i>告警接口暂不可用</i>';
    }
  }

  function renderNodePills() {
    const el = $('#nodePills');
    if (!el) return;
    if (!allClusters.length) {
      el.innerHTML = '<span style="color:#6884ad">暂无集群状态数据</span>';
      return;
    }
    const clsMap = { normal: 'up', warn: 'warn', alert: 'down', busy: 'unk' };
    el.innerHTML = allClusters.map((c) => {
      const k = statusKey(c.status);
      return `<span class="node-pill ${clsMap[k]}"><span class="dot"></span>${esc(c.name)} · ${esc(CLUSTER_STATUS_LABEL[c.status] || '未知')}</span>`;
    }).join('');
  }

  // ===== Boot =====
  function boot() {
    startClock();
    renderParticles();
    initMap();
    initTrafficChart();
    initQosChart();

    refreshOverview();
    setInterval(refreshOverview, CARDS_MS);

    refreshMapData();
    setInterval(refreshMapData, CHARTS_MS);

    refreshClusterBrief();
    setInterval(refreshClusterBrief, 10000);

    refreshScreenExtra();
    setInterval(refreshScreenExtra, 10000);

    refreshAlerts();
    setInterval(refreshAlerts, CARDS_MS);

    let timer = null;
    window.addEventListener('resize', () => {
      clearTimeout(timer);
      timer = setTimeout(resizeAllCharts, 120);
    });

    // 容器尺寸变化（flex 重排、全屏切换、CSS 调整）时自动 resize ECharts 画布，
    // 防止画布仍保持 init 时的像素尺寸溢出容器并遮挡下方内容。
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver((entries) => {
        entries.forEach((en) => {
          const id = en.target.id;
          const chart = id === 'chartMap' ? mapChart
            : id === 'chartComputeRank' ? rankChart
            : id === 'chartTraffic' ? trafficChart
            : id === 'chartQos' ? qosChart : null;
          if (chart && en.contentRect.width > 0 && en.contentRect.height > 0) {
            chart.resize();
          }
        });
      });
      ['chartMap', 'chartComputeRank', 'chartTraffic', 'chartQos'].forEach((id) => {
        const el = document.getElementById(id);
        if (el) ro.observe(el);
      });
    }

    const fsBtn = $('#dsFullscreen');
    if (fsBtn) fsBtn.addEventListener('click', toggleWebFullscreen);
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && isWebFullscreen()) toggleWebFullscreen();
    });
    updateFullscreenBtn();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
