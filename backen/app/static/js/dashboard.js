// dashboard.js - 算力网络态势总览大屏（暗色科技风）
// 依赖 window.__DASHBOARD_CONFIG__ 注入的轮询周期与初始带宽快照。
(function () {
  'use strict';

  const CONFIG = window.__DASHBOARD_CONFIG__ || {};

// 「算力枢纽」的算力门槛（FP64 峰值，FLOPS/s）：1 TFLOPS。
// 达到该门槛的集群在地图上画成脉冲大点，其余画成小点。
const HUB_FLOPS_THRESHOLD = 1e12;
  const CARDS_MS = CONFIG.cardsRefreshMs || 5000;
  const CHARTS_MS = CONFIG.chartsRefreshMs || 30000;

  // ===== 工具 =====
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => document.querySelectorAll(sel);
  const fmt = (v) => (v === null || v === undefined ? '—' : v);
  const STATUS_COLOR = {
    normal: '#00ff9d',
    busy:   '#00e5ff',
    warn:   '#ffb347',
    alert:  '#ff5577',
  };
  const STATUS_LABEL = {
    healthy:  '正常',
    warning:  '告警',
    offline:  '离线',
    unknown:  '降级',
  };
  function statusToLegendKey(s) {
    if (s === 'healthy') return 'normal';
    if (s === 'warning') return 'warn';
    if (s === 'offline') return 'alert';
    return 'busy';
  }

  // FLOPS/s 单位自适应，与后端 _auto_flops 同口径（EFLOPS/PFLOPS/TFLOPS/GFLOPS）。
  // 写死 PFLOPS 时，单机规模的集群（FP64 约 1.6 TF）会显示成 0.0016 PFLOPS，
  // 既读不出数，也无法和其它卡横向比较。
  function fmtFlops(v) {
    const n = Number(v);
    if (!isFinite(n)) return '—';
    const abs = Math.abs(n);
    if (abs >= 1e18) return (n / 1e18).toFixed(2) + ' EFLOPS';
    if (abs >= 1e15) return (n / 1e15).toFixed(2) + ' PFLOPS';
    if (abs >= 1e12) return (n / 1e12).toFixed(2) + ' TFLOPS';
    if (abs >= 1e9) return (n / 1e9).toFixed(2) + ' GFLOPS';
    return n.toFixed(2) + ' FLOPS';
  }

  // ECharts 默认 tooltip 是白底黑字，而大屏是暗色主题：只设 textStyle 颜色
  // （白）不改背景，文字就白底白字——内容其实渲染了，但看不见（表现为"悬浮为空"）。
  // 地图图早就显式给了深色底，这里统一成同一套样式。
  const TOOLTIP_THEME = {
    backgroundColor: 'rgba(0, 30, 60, 0.92)',
    borderColor: '#00e5ff',
    borderWidth: 1,
    padding: [8, 12],
    textStyle: { color: '#fff', fontSize: 12 },
    extraCssText: 'box-shadow: 0 4px 16px rgba(0,0,0,0.45); border-radius: 4px;',
  };
  const TOOLTIP_DIM = 'color:#8fb0d8';

  // ===== 网页全屏（不调用 Fullscreen API，只切换样式类让大屏填满浏览器视口） =====
  const FS_ENTER_SVG =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M4 9V5a1 1 0 0 1 1-1h4"/>' +
    '<path d="M20 9V5a1 1 0 0 0-1-1h-4"/>' +
    '<path d="M4 15v4a1 1 0 0 0 1 1h4"/>' +
    '<path d="M20 15v4a1 1 0 0 1-1 1h-4"/>' +
    '</svg>';
  const FS_EXIT_SVG =
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M9 4v4a1 1 0 0 1-1 1H4"/>' +
    '<path d="M15 4v4a1 1 0 0 0 1 1h4"/>' +
    '<path d="M9 20v-4a1 1 0 0 0-1-1H4"/>' +
    '<path d="M15 20v-4a1 1 0 0 1 1-1H20"/>' +
    '</svg>';

  function getAppLayout() {
    return document.querySelector('.app-layout');
  }

  function isWebFullscreen() {
    const layout = getAppLayout();
    return !!layout && layout.classList.contains('web-fullscreen');
  }

  function resizeAllCharts() {
    // 容器尺寸改变后，ECharts 不会自动跟随；需手动 resize。
    if (mapChart) mapChart.resize();
    if (resourceChart) resourceChart.resize();
    if (trafficChart) trafficChart.resize();
    if (qosChart) qosChart.resize();
  }

  function toggleWebFullscreen() {
    const layout = getAppLayout();
    if (!layout) return;
    layout.classList.toggle('web-fullscreen');
    updateFullscreenBtn();
  }

  function updateFullscreenBtn() {
    const btn = $('#dsFullscreen');
    if (!btn) return;
    const on = isWebFullscreen();
    btn.innerHTML = on ? FS_EXIT_SVG : FS_ENTER_SVG;
    const tip = on ? '退出网页全屏（Esc）' : '网页全屏';
    btn.title = tip;
    btn.setAttribute('aria-label', tip);
    // 等两帧再调用，确保浏览器完成 layout 重排
    requestAnimationFrame(() => requestAnimationFrame(resizeAllCharts));
  }

  // ===== 1. 时间时钟 =====
  function startClock() {
    const week = ['星期日','星期一','星期二','星期三','星期四','星期五','星期六'];
    const pad = (n) => String(n).padStart(2, '0');
    function tick() {
      const d = new Date();
      const dateText = `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`;
      $('#dsDateText').textContent = dateText;
      $('#dsWeekText').textContent = week[d.getDay()];
      $('#dsTimeText').textContent = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    }
    tick();
    setInterval(tick, 1000);
  }

  // ===== 2. 粒子背景 =====
  function renderParticles() {
    const wrap = $('#dsParticles');
    if (!wrap) return;
    const N = 30;
    for (let i = 0; i < N; i++) {
      const p = document.createElement('div');
      p.className = 'particle';
      p.style.left = Math.random() * 100 + '%';
      p.style.animationDelay = Math.random() * 8 + 's';
      p.style.animationDuration = (6 + Math.random() * 6) + 's';
      p.style.opacity = (0.3 + Math.random() * 0.6).toFixed(2);
      wrap.appendChild(p);
    }
  }

  // ===== 3. KPI 5 卡 =====
  function renderKpiCards(data) {
    const el = $('#kpiStrip');
    if (!el) return;
    const keys = JSON.parse(el.dataset.keys || '[]');
    const totalsKeys = JSON.parse(el.dataset.totalsKeys || '[]');
    const labels = JSON.parse(el.dataset.labels || '[]');
    const icons = JSON.parse(el.dataset.icons || '[]');
    const formats = JSON.parse(el.dataset.formats || '[]');
    const totals = Object.fromEntries(totalsKeys.map((k) => [k, data[k]]));

    el.innerHTML = keys.map((key, i) => {
      const item = data[key] || {};
      const empty = item.value === null || item.value === undefined;
      let display;
      if (empty) {
        display = '—';
      } else if ((formats[i] || '').startsWith('combined:')) {
        const tk = formats[i].slice('combined:'.length);
        const t = totals[tk];
        display = t && t.value != null ? `${item.value} / ${t.value}` : `${item.value}`;
      } else {
        display = item.value;
      }
      return `<div class="kpi-card">
        <div class="kpi-icon">${icons[i] || ''}</div>
        <div class="kpi-data">
          <div class="kpi-label">${labels[i] || key}</div>
          <div class="kpi-value${empty ? ' kpi-value--empty' : ''}">
            ${display}<span class="kpi-unit">${empty ? '' : (item.unit || '')}</span>
          </div>
        </div>
      </div>`;
    }).join('');

    // 同步头部 SLA（在线节点 / 总节点）
    const total = (data.total_nodes || {}).value;
    const online = (data.online_nodes || {}).value;
    // 只算数值，单位由各处模板决定：头部 SLA 没有 <small>，地图「节点健康度」有。
    // 早先把带 '%' 的字符串同时写进两处，导致地图那个渲染成 "90.00%%"。
    const slaPct = (total && online != null) ? (online / total) * 100 : null;
    // 头部 SLA 保留两位小数；地图「节点健康度」是概览指标，取整不带小数。
    const slaText = slaPct == null ? '—' : slaPct.toFixed(2);
    const slaIntText = slaPct == null ? '—' : String(Math.round(slaPct));
    const slaEl = $('#dsHeaderSla');
    if (slaEl) slaEl.textContent = slaPct == null ? '—' : slaText + '%';

    // 地图统计
    const clusterCount = $('#msTotal');
    if (clusterCount) clusterCount.textContent = fmt((data.online_clusters || {}).value);
    const edgeCount = $('#msEdge');
    if (edgeCount) edgeCount.textContent = fmt(online);
    const taskCount = $('#msTask');
    if (taskCount) taskCount.textContent = fmt((data.packet_in || {}).value);
    const healthEl = $('#msHealth');
    if (healthEl) healthEl.textContent = slaIntText;
  }

  async function refreshKpi() {
    try {
      const r = await fetch('/api/metrics/overview');
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      renderKpiCards(await r.json());
    } catch (e) {
      // 失败时保留上次内容，不闪烁
    }
  }

  // ===== 4. 地图（ECharts scatter + lines + effectScatter） =====
  let mapChart;
  let chinaGeoJson = null;
  let allClusters = [];
  let currentMap = 'china';
  // 当前省份视图的经纬度包围盒。用于把**越出省界**的集群坐标钳回省内，
  // 否则坐标一旦填到邻省（如香橙派曾填成 [114.2, 29.1]，落在湖北境内），
  // 该点在省份下钻地图上会被投影到省外、**静默消失**——看不到任何提示。
  let provinceBBox = null;

  function visibleClusters() {
    if (currentMap === 'china') return allClusters;
    return allClusters.filter((c) => c.province === currentMap);
  }

  function buildMapOption() {
    // 「算力枢纽」的判定：**FP64 峰值算力超过 1 TFLOPS** 的集群（脉冲大点），
    // 其余为「边缘节点」（小点）。口径与下方 TOP6「算力中心」列表一致
    // （都用 node_*_flops_peak 的 fp64 原始 FLOPS/s 值）。
    //
    // 按算力降序是为了让 hubs / edges 各自内部顺序确定：后端遍历的是 set
    // （Python 字符串哈希默认随机化），不排序的话同一集群在 backen 重启
    // 前后可能一会儿是枢纽、一会儿是边缘节点。
    const peakOf = (c) => (c.flops && c.flops.fp64 > 0 ? c.flops.fp64 : 0);
    const visible = visibleClusters().slice().sort((a, b) => {
      const diff = peakOf(b) - peakOf(a);
      if (diff !== 0) return diff;
      return String(a.id || '').localeCompare(String(b.id || ''));
    });
    const hubs = visible.filter((c) => peakOf(c) > HUB_FLOPS_THRESHOLD);
    const edges = visible.filter((c) => peakOf(c) <= HUB_FLOPS_THRESHOLD);

    // 省视图：以集群经纬度几何中心为地图中心，跨度越大 zoom 越小，
    // 让所有节点落在画面中央且不被裁切。
    let geoCenter, geoZoom;
    if (currentMap === 'china') {
      geoCenter = undefined;       // 全国视图交给 ECharts bbox 中心
      geoZoom = 1.15;
    } else if (visible.length > 0) {
      let sumLng = 0, sumLat = 0;
      let minLng = Infinity, maxLng = -Infinity;
      let minLat = Infinity, maxLat = -Infinity;
      visible.forEach((c) => {
        const [lng, lat] = c.location;
        sumLng += lng;
        sumLat += lat;
        if (lng < minLng) minLng = lng;
        if (lng > maxLng) maxLng = lng;
        if (lat < minLat) minLat = lat;
        if (lat > maxLat) maxLat = lat;
      });
      // 中心用**点集包围盒的中心**（不是质心）：质心会被个别偏移的坐标拉偏，
      // 导致点集整体偏离画面中心，部分点被推到可视范围外。
      geoCenter = [(minLng + maxLng) / 2, (minLat + maxLat) / 2];
      // zoom 必须基于**省图自身尺寸**算，不能用与省图无关的经验公式：
      // geo 的 zoom 是相对该 geo 的 bbox 等比缩放的，zoom=1 时整幅省图正好
      // 填满容器。要让点集（跨度 ptSpan）全部可见且留余量，需
      //   zoom ≈ (省图跨度 / 点集跨度) × 余量系数
      // 早先的 `5 + log2(1/maxSpan)` 与省图尺寸无关：点集跨度大一点
      // （如香橙派把跨度从 0.4° 撑到 0.8°）zoom 反而变小，省界大部分出画，
      // 边缘的点（香橙派）就被推出了可视范围、在下钻图上完全看不到。
      const ptSpan = Math.max(maxLng - minLng, maxLat - minLat, 0.05);
      if (provinceBBox) {
        const provSpan = Math.max(
          provinceBBox[2] - provinceBBox[0],
          provinceBBox[3] - provinceBBox[1],
        );
        geoZoom = Math.max(1, Math.min(12, (provSpan / ptSpan) * 0.6));
      } else {
        // 兜底：拿不到省界时退回旧的经验公式
        geoZoom = Math.max(3, Math.min(8, 5 + Math.log2(1 / ptSpan)));
      }
    } else {
      geoCenter = undefined;
      geoZoom = 4.5;
    }

    // 简单的全连通 hub 骨干连线（飞行线效果）
    const links = [];
    for (let i = 0; i < hubs.length; i++) {
      for (let j = i + 1; j < hubs.length; j++) {
        links.push({ coords: [clampToProvince(hubs[i].location), clampToProvince(hubs[j].location)] });
      }
    }
    // hub → 最近的 edge
    edges.forEach((e) => {
      const nearest = hubs
        .map((h) => ({ h, d: (h.location[0] - e.location[0]) ** 2 + (h.location[1] - e.location[1]) ** 2 }))
        .sort((a, b) => a.d - b.d)[0];
      if (nearest) links.push({
        coords: [clampToProvince(nearest.h.location), clampToProvince(e.location)],
      });
    });

    return {
      backgroundColor: 'transparent',
      tooltip: {
        trigger: 'item',
        backgroundColor: 'rgba(0, 30, 60, 0.85)',
        borderColor: '#00e5ff',
        borderWidth: 1,
        textStyle: { color: '#fff', fontSize: 12 },
        formatter: (p) => {
          if (!p.name) return '';
          const tag = p.seriesType === 'effectScatter' ? '★ 算力枢纽'
                    : p.seriesType === 'scatter'     ? '◆ 边缘节点'
                    : p.seriesType === 'lines'       ? '⇢ 骨干链路'
                    : '';
          return tag ? `${tag} · ${p.name}` : p.name;
        },
      },
      geo: {
        map: currentMap,
        roam: false,
        zoom: geoZoom,
        center: geoCenter,
        // 全国视图把地图**下移**（layoutCenter 的 y 58% 而非 50%）并放大到
        // 96%：china.json 的 bounding box 含南海诸岛，整体中心被拉偏下，
        // 按 50%/92% 布局时**北方陆地（黑龙江/漠河）会被容器顶部裁掉**，
        // 而底部的南海诸岛又占掉三成高度。下移 + 放大后，漠河完整露出
        // （实测 y≈16px），台湾/海南亦完整，代价是南海最南端被容器底部
        // 遮住约 70px —— 那部分本就是海洋，符合"陆地完整优先"的取舍。
        // 放大本身会让地图以 layoutCenter 为中心向上下两端扩张、漠河反而
        // 更靠上，所以必须"下移"与"放大"配对调，不能只改一个。
        // 省份下钻视图的 bbox 不含南海，保持居中。
        layoutCenter: currentMap === 'china' ? ['50%', '58%'] : ['50%', '50%'],
        layoutSize: currentMap === 'china' ? '96%' : '90%',
        label: { show: false },
        itemStyle: {
          areaColor: 'rgba(0, 60, 120, 0.35)',
          borderColor: '#00e5ff',
          borderWidth: 1,
          shadowColor: 'rgba(0, 229, 255, 0.55)',
          shadowBlur: 14,
        },
        emphasis: { disabled: true },
      },
      series: [
        {
          name: '骨干网络',
          type: 'lines',
          coordinateSystem: 'geo',
          zlevel: 2,
          silent: true,
          polyline: false,
          lineStyle: { color: '#00e5ff', width: 1, opacity: 0.55, curveness: 0.25 },
          effect: {
            show: true, period: 5, trailLength: 0.5,
            symbol: 'arrow', symbolSize: 5, color: '#ffffff',
          },
          data: links,
        },
        {
          name: '边缘节点',
          type: 'scatter',
          coordinateSystem: 'geo',
          zlevel: 3,
          symbolSize: 8,
          itemStyle: {
            color: (p) => {
              const k = statusToLegendKey(p.data.status);
              return STATUS_COLOR[k];
            },
            shadowBlur: 8,
            shadowColor: '#00ff9d',
          },
          label: {
            show: true, position: 'right', distance: 4,
            color: '#a4c8ff', fontSize: 10,
            formatter: (p) => `${p.name} (${p.data.online_nodes})`,
          },
          data: edges
            .filter((c) => Array.isArray(c.location) && c.location.length === 2)
            .map((c) => ({
              name: c.name,
              value: clampToProvince(c.location),
              online_nodes: c.online_nodes,
              status: c.status,
            })),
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
            color: (p) => {
              const k = statusToLegendKey(p.data.status);
              return STATUS_COLOR[k];
            },
            shadowBlur: 12,
            shadowColor: '#00e5ff',
          },
          label: {
            show: true, position: 'right', distance: 6,
            color: '#ffffff', fontSize: 11, fontWeight: 700,
            formatter: (p) => `${p.name} (${p.data.online_nodes})`,
          },
          data: hubs
            .filter((c) => Array.isArray(c.location) && c.location.length === 2)
            .map((c) => ({
              name: c.name,
              value: clampToProvince(c.location),
              online_nodes: c.online_nodes,
              status: c.status,
            })),
        },
      ],
    };
  }

  // 取 GeoJSON feature 的经纬度包围盒 [minLng, minLat, maxLng, maxLat]
  function featureBBox(feature) {
    const g = (feature || {}).geometry || {};
    const polys = g.type === 'MultiPolygon' ? g.coordinates
      : (g.type === 'Polygon' ? [g.coordinates] : []);
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const poly of polys) {
      for (const ring of poly) {
        for (const p of ring) {
          if (p[0] < minX) minX = p[0];
          if (p[0] > maxX) maxX = p[0];
          if (p[1] < minY) minY = p[1];
          if (p[1] > maxY) maxY = p[1];
        }
      }
    }
    return Number.isFinite(minX) ? [minX, minY, maxX, maxY] : null;
  }

  // 省份视图下把坐标钳到该省的包围盒内；全国视图原样返回。
  function clampToProvince(pt) {
    if (currentMap === 'china' || !provinceBBox || !Array.isArray(pt)) return pt;
    const [minLng, minLat, maxLng, maxLat] = provinceBBox;
    const lng = Math.min(Math.max(pt[0], minLng), maxLng);
    const lat = Math.min(Math.max(pt[1], minLat), maxLat);
    return (lng === pt[0] && lat === pt[1]) ? pt : [lng, lat];
  }

  function drillDownToProvince(provinceName) {
    if (!chinaGeoJson) return;
    const feature = chinaGeoJson.features.find(
      (f) => f.properties.name === provinceName,
    );
    if (!feature) return;
    echarts.registerMap(provinceName, {
      type: 'FeatureCollection',
      features: [feature],
    });
    currentMap = provinceName;
    // 记录省界包围盒，供 clampToProvince 把越界坐标钳回省内
    provinceBBox = featureBBox(feature);
    const backBtn = $('#mapBack');
    if (backBtn) backBtn.hidden = false;
    mapChart.setOption(buildMapOption());
  }

  function drillUpToChina() {
    currentMap = 'china';
    provinceBBox = null;
    const backBtn = $('#mapBack');
    if (backBtn) backBtn.hidden = true;
    mapChart.setOption(buildMapOption());
  }

  // 集群数据（/api/metrics/map）的获取**故意不放在 initMap() 里**：
  // initMap() 开头有 `typeof echarts === 'undefined'` 早退，一旦 ECharts 加载
  // 失败，里面的 fetch 根本不会执行，于是「算力中心负载 TOP6」列表和
  // 「节点状态」药丸（这两者都不需要 ECharts）会跟着一起空白。
  // 本函数与 ECharts 解耦：数据到手就渲染列表，图表存在时顺带刷新。
  async function refreshMapData() {
    try {
      const r = await fetch('/api/metrics/map');
      const data = await r.json();
      allClusters = (data.clusters || []).filter(
        (c) => Array.isArray(c.location) && c.location.length === 2,
      );
      renderComputeList();
      renderNodePills();
      // 资源环图的数据源也是 allClusters，而它在 initResourceChart() 首屏
      // 渲染时还是空数组（initMap 里 await china.json 让出了事件循环，
      // 资源图先于地图数据完成首绘）。这里数据到位后立刻重绘一次，
      // 否则同一屏上饼图空着、右侧列表却已有数据，且要等 30s 轮询才更新。
      if (resourceChart && resourceChart._raw) {
        resourceChart._raw();
      }
      // 地图图表已就绪时才重绘（ECharts 不可用时本函数照常工作）
      if (mapChart) {
        mapChart.setOption(buildMapOption(), true);
      }
    } catch (e) {
      console.error('地图数据加载失败:', e);
    }
  }

  async function initMap() {
    const el = $('#chartMap');
    if (!el || typeof echarts === 'undefined') return;
    mapChart = echarts.init(el);

    try {
      const resp = await fetch('/static/data/china.json');
      chinaGeoJson = await resp.json();
      echarts.registerMap('china', chinaGeoJson);
    } catch (e) {
      console.error('china.json 加载失败:', e);
      return;
    }

    // 等集群数据到位再首绘，避免先画一张空地图再被覆盖
    if (allClusters.length) {
      mapChart.setOption(buildMapOption(), true);
    } else {
      await refreshMapData();
    }

    mapChart.on('click', (params) => {
      if (params.componentType !== 'geo') return;
      if (currentMap !== 'china') return;
      if (!params.name) return;
      const hasClusters = allClusters.some((c) => c.province === params.name);
      if (!hasClusters) return;
      drillDownToProvince(params.name);
    });

    const backBtn = $('#mapBack');
    if (backBtn) backBtn.addEventListener('click', drillUpToChina);
  }

  // ===== 5. 资源分布环形（按集群区域聚合） =====
  let resourceChart;
  function initResourceChart() {
    const el = $('#chartResource');
    if (!el || typeof echarts === 'undefined') return;
    resourceChart = echarts.init(el);
    const render = () => {
      // 按省份聚合（原先按「华中/东北」这类大区聚合，已去掉大区概念）
      const byProvince = {};
      allClusters.forEach((c) => {
        const k = c.province || '其他';
        const r = byProvince[k] || (byProvince[k] = {
          flops: 0, hasFlops: false, online: 0, total: 0, clusters: 0,
        });
        const fp = (c.flops && c.flops.fp64) || 0;
        if (fp > 0) { r.flops += fp; r.hasFlops = true; }
        r.online += Math.max(c.online_nodes || 0, 0);
        r.total += Math.max(c.total_nodes || 0, 0);
        r.clusters += 1;
      });
      // 按 FP64 峰值算力聚合，这张图叫「算力资源」就该是算力而非节点数。
      // 上游无算力指标的集群（老采集器）会得 0，退回节点数至少不空。
      // extra 里带上聚合明细，tooltip 才能说清这个数到底是算力还是节点数。
      const data = Object.entries(byProvince).map(([name, r]) => ({
        name,
        value: r.hasFlops ? r.flops : r.online,
        extra: r,
      }));
      if (!data.length) {
        // 空态不能用 el.innerHTML 覆盖：ECharts 的图表容器是 el 的子节点，
        // innerHTML 赋值会把它连同 canvas 一起从文档里摘掉，此后 setOption
        // 画到的是游离节点，页面上永远看不到图（数据后来到位也救不回来）。
        // 改用 ECharts 自己的 graphic 画占位文字，图表容器始终保持挂载。
        resourceChart.setOption({
          graphic: [{
            type: 'text',
            left: 'center',
            top: 'middle',
            style: { text: '暂无集群数据', fill: '#5a7194', fontSize: 12 },
          }],
          series: [],
        }, true);
        return;
      }
      const palette = ['#00e5ff', '#00ff9d', '#b388ff', '#ffb347', '#ff5577', '#1a8a9c'];
      resourceChart.setOption({
        tooltip: {
          trigger: 'item',
          ...TOOLTIP_THEME,
          formatter: (p) => {
            if (!p || !p.name) return '';
            const extra = (p.data && p.data.extra) || {};
            const rows = [`<b>${p.name}</b>`];
            if (extra.hasFlops) {
              rows.push(`FP64 算力：${fmtFlops(p.value)}`);
            } else {
              // 该区域没有算力指标，环图退回到在线节点数——必须写清楚，
              // 否则会被当成算力读。
              rows.push(`在线节点：${extra.online || 0} 个`);
              rows.push(`<span style="${TOOLTIP_DIM}">（无算力指标，按节点数统计）</span>`);
            }
            rows.push(`集群数：${extra.clusters || 0} 个 · 在线节点：${extra.online || 0}/${extra.total || 0}`);
            rows.push(`<span style="${TOOLTIP_DIM}">占全国：${p.percent}%</span>`);
            return rows.join('<br/>');
          },
        },
        legend: {
          bottom: 0,
          textStyle: { color: '#a4c8ff', fontSize: 11 },
          itemWidth: 10, itemHeight: 10,
        },
        series: [{
          name: '算力资源',
          type: 'pie',
          radius: ['38%', '62%'],
          center: ['50%', '45%'],
          avoidLabelOverlap: true,
          itemStyle: { borderColor: '#061229', borderWidth: 2 },
          label: { color: '#d8ecff', fontSize: 11, formatter: '{b}\n{d}%' },
          labelLine: { lineStyle: { color: '#3a5a8a' } },
          data: data.map((d, i) => ({
            value: d.value,
            name: d.name,
            extra: d.extra,
            itemStyle: { color: palette[i % palette.length] },
          })),
        }],
      }, true);
    };
    render();
    setInterval(render, CHARTS_MS);
    // 暴露给地图刷新时同步：地图数据到达后 allClusters 才从空数组变成真实
    // 集群，此时调用一次即可立刻重绘资源环图，不必等 30s 的轮询。
    resourceChart._raw = render;
  }

  // ===== 6. 网络流量折线（入向 / 出向）=====
  let trafficChart;
  function initTrafficChart() {
    const el = $('#chartTraffic');
    if (!el || typeof echarts === 'undefined') return;
    trafficChart = echarts.init(el);

    const xData = [];
    const rxData = [];
    const txData = [];

    function render(payload) {
      const rx = (payload && payload.rx) || [];
      const tx = (payload && payload.tx) || [];
      const times = rx.length ? rx.map((d) => d.time) : tx.map((d) => d.time);
      if (!times.length) {
        // 同上：不能用 el.innerHTML 覆盖，否则 ECharts 的图表容器连同 canvas
        // 被从文档里摘掉，之后即使 Prometheus 恢复、setOption 也画到游离节点，
        // 页面上的图永远出不来。改用 graphic 画占位文字。
        trafficChart.setOption({
          graphic: [{
            type: 'text',
            left: 'center',
            top: 'middle',
            style: { text: '暂无流量数据', fill: '#5a7194', fontSize: 12 },
          }],
          series: [],
        }, true);
        return;
      }
      xData.length = 0;
      rxData.length = 0;
      txData.length = 0;
      times.forEach((t) => { xData.push(t); });
      // 两条序列时间戳同源（同一 step 的 query_range），按 time 对齐即可。
      // 对不上的点留 null 而不是填 0 —— 填 0 会被 ECharts 连成一条下坠的线，
      // 看起来像"流量掉到零"，实际是没数据。
      const align = (rows) => {
        const m = new Map(rows.map((d) => [d.time, d.value]));
        return times.map((t) => (m.has(t) ? m.get(t) : null));
      };
      rxData.push(...align(rx));
      txData.push(...align(tx));
      trafficChart.setOption({
        tooltip: {
          trigger: 'axis',
          ...TOOLTIP_THEME,
          axisPointer: { type: 'line', lineStyle: { color: 'rgba(0,229,255,0.45)' } },
          formatter: (params) => {
            if (!params || !params.length) return '';
            const head = `<div style="${TOOLTIP_DIM};font-size:12px">${params[0].axisValue}</div>`;
            const rows = params.map((p) => {
              // 对不上的时间点是 null（没数据），不是 0——写成 0 会让人误以为
              // 流量掉到了零。
              const v = (p.value === null || p.value === undefined)
                ? '<span style="' + TOOLTIP_DIM + '">无数据</span>'
                : Number(p.value).toFixed(2) + ' Mbps';
              const dot = `<span style="display:inline-block;width:8px;height:8px;`
                + `border-radius:50%;background:${p.color};margin-right:6px"></span>`;
              return `<div style="display:flex;align-items:center;justify-content:space-between;gap:16px">`
                + `<span>${dot}${p.seriesName}</span><b>${v}</b></div>`;
            });
            return head + rows.join('');
          },
        },
        legend: {
          data: ['入向流量', '出向流量'],
          textStyle: { color: '#a4c8ff', fontSize: 11 },
          top: 4, itemWidth: 12, itemHeight: 8,
        },
        grid: { top: 36, left: 36, right: 14, bottom: 24 },
        xAxis: {
          type: 'category', data: xData,
          axisLine: { lineStyle: { color: '#1a3a5a' } },
          axisLabel: { color: '#6e88ad', fontSize: 10 },
          splitLine: { show: false },
        },
        yAxis: {
          type: 'value', name: 'Mbps',
          nameTextStyle: { color: '#6e88ad', fontSize: 10 },
          axisLine: { show: false },
          axisLabel: { color: '#6e88ad', fontSize: 10 },
          splitLine: { lineStyle: { color: 'rgba(0,229,255,0.08)' } },
        },
        series: [
          {
            name: '入向流量', type: 'line', smooth: true, symbol: 'none',
            lineStyle: { width: 2, color: '#00e5ff' },
            // itemStyle 决定 tooltip 里那个小圆点的颜色；只设 lineStyle 时
            // tooltip 会用 ECharts 默认调色板（蓝/绿），和线本身的颜色对不上。
            itemStyle: { color: '#00e5ff' },
            areaStyle: {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: 'rgba(0,229,255,0.55)' },
                { offset: 1, color: 'rgba(0,229,255,0.02)' },
              ]),
            },
            data: rxData,
          },
          {
            name: '出向流量', type: 'line', smooth: true, symbol: 'none',
            lineStyle: { width: 2, color: '#00ff9d' },
            itemStyle: { color: '#00ff9d' },
            areaStyle: {
              color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
                { offset: 0, color: 'rgba(0,255,157,0.5)' },
                { offset: 1, color: 'rgba(0,255,157,0.02)' },
              ]),
            },
            data: txData,
          },
        ],
      }, true);
    }

    render(CONFIG.initialBandwidth);

    async function refresh() {
      try {
        const r = await fetch('/api/metrics/bandwidth');
        render(await r.json());
      } catch (e) {
        // 保留上次
      }
    }
    setInterval(refresh, CHARTS_MS);
  }

  // ===== 7. QoS 雷达 =====
  let qosChart;
  function initQosChart() {
    const el = $('#chartQos');
    if (!el || typeof echarts === 'undefined') return;
    qosChart = echarts.init(el);
    // 占位维度画成半径 0 的点（落在图心），并用灰色虚线连出「这里没有数据」，
    // 而不是补一个假的分数——补了就会被当成实测结果读。
    const PLACEHOLDER = '#5a7194';

    function render(dims) {
      const list = (dims && dims.length) ? dims : [];
      const values = list.map((d) => (d.measured && d.score != null ? Math.round(d.score) : 0));
      const measured = list.map((d) => !!(d.measured && d.score != null));
      // ECharts radar 不支持一条 series 内分段着色，占位点用单独的 symbol 覆盖
      const symbol = list.map((_, i) =>
        measured[i]
          ? 'circle'
          : 'path://M0 0 L0 0 L0 0 Z'  // 退化路径：渲染成一个点
      );
      qosChart.setOption({
        tooltip: {
          trigger: 'item',
          ...TOOLTIP_THEME,
          formatter: () => list.map((d) =>
            `${d.measured ? '●' : '○'} ${d.label}：${
              d.measured && d.score != null ? Math.round(d.score) + ' 分'
                : '未采集'
            }<br/><span style="color:#8fb0d8">${d.detail || ''}</span>`
          ).join('<br/>'),
        },
        radar: {
          center: ['50%', '52%'],
          radius: '62%',
          indicator: list.map((d) => ({ name: d.label, max: 100 })),
          axisName: {
            color: '#a4c8ff', fontSize: 11,
            formatter: (name) => {
              const d = list.find((x) => x.label === name);
              return d && !(d.measured && d.score != null) ? name + '  未采集' : name;
            },
          },
          splitLine: { lineStyle: { color: 'rgba(0,229,255,0.18)' } },
          splitArea: { areaStyle: { color: ['rgba(0,229,255,0.02)', 'rgba(0,229,255,0.05)'] } },
          axisLine: { lineStyle: { color: 'rgba(0,229,255,0.2)' } },
        },
        series: [{
          type: 'radar',
          symbol: symbol,
          symbolSize: 4,
          lineStyle: { color: '#00e5ff', width: 2 },
          itemStyle: { color: (p) => (measured[p.dataIndex] ? '#00e5ff' : PLACEHOLDER) },
          areaStyle: { color: 'rgba(0,229,255,0.25)' },
          data: [{ value: values, name: '当前评分' }],
        }],
      });
    }

    async function refresh() {
      try {
        const r = await fetch('/api/metrics/qos');
        const data = await r.json();
        const dims = data.dimensions || [];
        render(dims);
        // 原先这里还有个「N/N 项实测」角标，已按要求移除：
        // 各维度的实测状态与得分在雷达图的 tooltip 里都有（render 的 formatter），
        // 角标是重复信息。面板标题右侧现在什么都不显示。
      } catch (e) {
        // 保留上次
      }
    }
    refresh();
    setInterval(refresh, CARDS_MS);
  }

  // ===== 8. TOP6 算力中心列表 =====
  function renderComputeList() {
    const el = $('#computeList');
    if (!el) return;
    if (!allClusters.length) {
      el.innerHTML = '<div class="ds-empty" style="height:100%;">暂无集群数据</div>';
      return;
    }
    // 按 FP64 峰值算力排序——这栏叫「算力中心」，排的应该是算力不是节点数。
    const peakOf = (c) => (c.flops && c.flops.fp64 > 0 ? c.flops.fp64 : 0);
    const sorted = [...allClusters]
      .sort((a, b) => peakOf(b) - peakOf(a))
      .slice(0, 6);
    // 进度条画的是「相对头名的规模占比」，不是负载——负载需要已用算力，
    // 而已用算力依赖利用率，乘出来反推只会得到一个精度可疑的数字。
    const top = peakOf(sorted[0]) || 1;

    el.innerHTML = sorted.map((c, i) => {
      const peak = peakOf(c);
      const name = c.name || '—';
      // 省份是次要信息，单独用小号弱化字体渲染，给集群名腾出横向空间
      // （原先整串「科大（湖南省）」同字号，名字列窄就被截成「科大（…」。
      const province = c.province || '—';
      const scale = peak >= 1e15 ? (peak / 1e15).toFixed(2) + ' PFLOPS' : (peak / 1e12).toFixed(2) + ' TFLOPS';
      return `<div class="compute-row">
        <span class="rank">#${String(i+1).padStart(2,'0')}</span>
        <span class="name">${name}<i class="province">（${province}）</i></span>
        <div class="bar" style="--w:${Math.round((peak / top) * 100)}%"></div>
        <span class="pct" style="color:var(--cyan)">${peak > 0 ? scale : '—'}</span>
      </div>`;
    }).join('');
  }

  // ===== 9. 实时告警 marquee =====
  async function refreshAlerts() {
    const el = $('#alertText');
    if (!el) return;
    try {
      const r = await fetch('/api/metrics/events');
      const data = await r.json();
      const items = data.items || [];
      if (!items.length) {
        el.innerHTML = '<i>暂无告警</i>';
        return;
      }
      // firing 优先占据展示位，resolved 降级排后并标注，避免已恢复告警与触发中混淆
      const sorted = [...items].sort(
        (a, b) => (a.state === 'firing' ? 0 : 1) - (b.state === 'firing' ? 0 : 1)
      );
      const html = sorted.slice(0, 12).map((it) => {
        const ts = it.lastUpdatedAt
          ? new Date(it.lastUpdatedAt * 1000).toLocaleTimeString('zh-CN', { hour12: false })
          : '—';
        const name = it.alertname || '未知告警';
        const sev = it.severity ? `<i>[${it.severity}]</i> ` : '';
        const tag = it.state === 'firing'
          ? '<i style="color:#ff5577">● 触发</i>'
          : '<i style="opacity:.5">○ 已恢复</i>';
        return `${tag} ${sev}${name} <i>[${ts}]</i> <i>·</i>`;
      }).join(' ');
      el.innerHTML = html + ' · ' + html; // 无缝循环
    } catch (e) {
      el.innerHTML = '<i>暂无告警</i>';
    }
  }

  // ===== 10. 节点状态 pill =====
  function renderNodePills() {
    const el = $('#nodePills');
    if (!el) return;
    const clusters = allClusters.slice(0, 8);
    if (!clusters.length) {
      el.innerHTML = '<span style="color:var(--text-dim);">暂无节点数据</span>';
      return;
    }
    el.innerHTML = clusters.map((c) => {
      const key = statusToLegendKey(c.status);
      const cls = key === 'warn' ? 'warn' : key === 'alert' ? 'down' : 'up';
      const lbl = STATUS_LABEL[c.status] || '未知';
      return `<span class="node-pill ${cls}"><span class="dot"></span>${c.name} ${lbl}</span>`;
    }).join('');
  }

  // ===== Resize =====
  function setupResize() {
    let timer;
    window.addEventListener('resize', () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        if (mapChart) mapChart.resize();
        if (resourceChart) resourceChart.resize();
        if (trafficChart) trafficChart.resize();
        if (qosChart) qosChart.resize();
      }, 100);
    });
  }

  // ===== Boot =====
  function boot() {
    startClock();
    renderParticles();
    initMap();
    initResourceChart();
    initTrafficChart();
    initQosChart();
    setupResize();
    refreshKpi();
    setInterval(refreshKpi, CARDS_MS);
    refreshAlerts();
    setInterval(refreshAlerts, CARDS_MS);
    // 集群数据轮询独立于 ECharts：即使图表起不来，TOP6 列表与节点状态
    // 药丸仍要有数据
    refreshMapData();
    setInterval(refreshMapData, CHARTS_MS);

    // 网页全屏切换：按钮 + Esc 退出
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