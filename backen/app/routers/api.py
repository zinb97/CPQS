"""Dashboard 实时数据 API：所有 `/api/metrics/*` 端点。

每个端点：
- 调用 Prometheus HTTP API
- 失败时返回空状态（前端显示 "—" 或空列表），不抛 500
- 设置 `Cache-Control: max-age=N` 与前端轮询周期对齐
"""
from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from app.prometheus.client import PrometheusClient
from app.prometheus.queries import (
    FLOPS_PRECISIONS,
    NPU_PRECISIONS,
    Q_NODE_SYSTEM_TYPE,
    Q_BANDWIDTH_RX_RANGE,
    Q_BANDWIDTH_TX_RANGE,
    Q_CPU_CORES,
    Q_EVENTS,
    Q_HOSTS,
    Q_LINKS,
    Q_LINKS_BANDWIDTH,
    Q_LINKS_CAPACITY,
    Q_LINKS_CAPACITY_PER_LINK,
    Q_LINKS_LOSS,
    Q_LINKS_LOSS_CONFIGURED,
    Q_LINKS_QUALITY,
    Q_MEMORY_TOTAL,
    Q_NPU_AICORE_UTIL,
    Q_NPU_AICPU_UTIL,
    Q_NPU_COMPUTE_CLOCK,
    Q_NPU_CTRLCPU_UTIL,
    Q_NPU_FLOPS_PEAK,
    Q_NPU_HEALTH,
    Q_NPU_HUGEPAGES_TOTAL,
    Q_NPU_HUGEPAGES_USED,
    Q_NPU_INFO,
    Q_NPU_MEM_BW_UTIL,
    Q_NPU_MEM_CAPACITY,
    Q_NPU_MEM_CLOCK,
    Q_NPU_MEM_USED,
    Q_NPU_MEM_UTIL,
    Q_NPU_POWER,
    Q_NPU_TEMP,
    Q_PACKET_IN,
    Q_RULES_ACTIVE,
    Q_SEC_CONN_FAILS,
    Q_SEC_CONN_OPENS,
    Q_SEC_LISTEN_DROPS,
    Q_SEC_NO_ROUTES,
    Q_SEC_SYN_RETRANS,
    Q_SWITCHES,
    q_cluster_cpu_cores,
    q_cluster_cpu_flops_peak,
    q_cluster_cpu_usage,
    q_cluster_gpu_count,
    q_cluster_gpu_flops_peak,
    q_cluster_gpu_temp,
    q_cluster_gpu_util,
    q_cluster_load,
    q_cluster_max_temp,
    q_cluster_mem_total,
    q_cluster_mem_usage,
    q_cluster_nodes_cpu_usage,
    q_cluster_npu_count,
    q_cluster_npu_flops_peak,
    q_cluster_npu_util,
    q_node_boot_time,
    q_node_cpu_cores,
    q_node_cpu_flops_peak,
    q_node_cpu_usage,
    q_node_disk_size,
    q_node_disk_total,
    q_node_gpu_count,
    q_node_gpu_flops_peak,
    q_node_gpu_mem_used,
    q_node_gpu_models,
    q_node_gpu_temp,
    q_node_gpu_util,
    q_node_load1,
    q_node_max_temp,
    q_node_mem_avail,
    q_node_mem_total,
    q_node_network_rx,
    q_node_network_tx,
    q_node_npu_count,
    q_node_npu_flops_peak,
    q_node_npu_info,
    q_node_system_type,
    q_node_procs_running,
)
from app.prometheus.targets import list_node_targets, node_hostnames


router = APIRouter(prefix="/api/metrics")


# ===== Helpers =====

BYTES_PER_TB = 1024 ** 4


def _flops_map(*pairs: tuple[list[dict[str, Any]], str] | None) -> dict[str, float]:
    """把若干 (查询结果, precision) 对合并成 {precision: FLOPS/s}。

    传入 None 表示该口径在本次查询中没有数据（例如主机无 GPU）。
    结果**按行求和**：`sum by(cluster)` 会按集群返回多条 series，只取第一条
    等于只算了一个集群，会让「总算力」在多集群下凭空缩水。

    `result` 也可能是 `asyncio.gather(..., return_exceptions=True)` 带回的
    Exception 实例（查询失败时）。Exception 本身是 truthy，`result or []`
    拦不住它，直接迭代会抛 TypeError 并让整个端点返回 500 —— 所以这里
    先做 isinstance 检查，把失败视作「该口径无数据」。
    """
    out: dict[str, float] = {}
    for item in pairs:
        if item is None:
            continue
        result, precision = item
        if not isinstance(result, list):
            continue
        total = sum(v for v in (_scalar([r]) for r in result) if v is not None)
        if total:
            out[precision] = total
    return out


def _sum_flops(maps: list[dict[str, float]]) -> dict[str, float]:
    """按精度把多组 {precision: FLOPS/s} 相加（主机/集群的 CPU + GPU）。"""
    out: dict[str, float] = {}
    for m in maps:
        for precision, value in m.items():
            out[precision] = out.get(precision, 0.0) + value
    return out


def _type_label(result: list[dict[str, Any]]) -> str:
    """从 `node_system_type` 的查询结果取 type 标签。

    取值：virtual（虚拟机）/ board（开发板）/ physical（物理机）。
    采集器未升级（无该指标）时返回空串，调用端按「未知」展示。
    """
    if not isinstance(result, list) or not result:
        return ""
    return str((result[0].get("metric") or {}).get("type") or "")


def _scalar(result: list[dict[str, Any]]) -> float | None:
    """取第一条结果的数值。空列表或解析失败返回 None。"""
    if not result:
        return None
    try:
        value = result[0].get("value", [None, None])[1]
        if value is None:
            return None
        fval = float(value)
        # PromQL 除零可能返回 NaN/Inf：非有限值一律视为无数据，避免 JSON 序列化 NaN 报 500
        return fval if math.isfinite(fval) else None
    except (KeyError, TypeError, ValueError):
        return None


def metric_card(value: float | None, unit: str) -> dict[str, Any]:
    """统一指标卡数据形状：{value, unit}，无数据时 value=null。"""
    if value is None:
        return {"value": None, "unit": unit}
    if unit == "TB":
        return {"value": round(value / BYTES_PER_TB, 1), "unit": unit}
    if unit == "FLOPS":
        return _auto_flops(value)
    return {"value": int(value), "unit": unit}


def _auto_flops(value: float) -> dict[str, Any]:
    """按量级自适应单位，保证数值落在 [1, 1000) 区间。

    单位写死成 PFLOPS 时，单机规模的集群（FP64 约 1.6 TF）会显示成 0.0016
    PFLOPS —— 既读不出数，也无法和别的卡横向比较。算力跨度能从单机到万卡集群，
    固定任何一种单位都会在一端崩掉，所以单位跟着数值走。
    """
    for unit, scale in (("EFLOPS", 1e18), ("PFLOPS", 1e15), ("TFLOPS", 1e12)):
        if value >= scale:
            return {"value": round(value / scale, 2), "unit": unit}
    return {"value": round(value / 1e9, 2), "unit": "GFLOPS"}


def _round(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def _scalar_map(result: Any, label: str) -> dict[str, float]:
    """把 `by(<label>)` 聚合后的结果转成 {标签值: 数值}，失败/空返回 {}。"""
    out: dict[str, float] = {}
    if not isinstance(result, list):
        return out
    for r in result:
        if not isinstance(r, dict):
            continue
        key = (r.get("metric") or {}).get(label)
        val = _scalar([r])
        if key and val is not None:
            out[key] = val
    return out


def _flops_by_instance(result: Any) -> dict[str, dict[str, float]]:
    """`sum by (instance, precision)` 结果 → {instance: {precision: FLOPS}}。"""
    out: dict[str, dict[str, float]] = {}
    if not isinstance(result, list):
        return out
    for r in result:
        if not isinstance(r, dict):
            continue
        m = r.get("metric") or {}
        inst, prec = m.get("instance"), m.get("precision")
        val = _scalar([r])
        if inst and prec and val is not None:
            out.setdefault(inst, {})[prec] = out.setdefault(inst, {}).get(prec, 0.0) + val
    return out


def _system_type_map(result: Any) -> dict[str, str]:
    """`node_system_type` 查询结果 → {instance: type}。"""
    out: dict[str, str] = {}
    if not isinstance(result, list):
        return out
    for r in result:
        m = (r or {}).get("metric") or {}
        if m.get("instance") and m.get("type"):
            out[m["instance"]] = str(m["type"])
    return out


def _round_pct(value: float | None) -> float | None:
    """百分比（0~1 → 0~100，保留 1 位小数）。None 透传。"""
    return round(value * 100, 1) if value is not None else None


def _first_scalar(results_list: Any, idx: int) -> float | None:
    """从并发结果集（list 或 Exception）中按索引取第一条数值。失败返回 None。"""
    if isinstance(results_list, Exception) or not isinstance(results_list, list):
        return None
    try:
        return _scalar(results_list[idx])
    except (IndexError, TypeError):
        return None


def cache_response(content: Any, max_age: int) -> JSONResponse:
    """带 Cache-Control 头的 JSON 响应。"""
    return JSONResponse(
        content=content,
        headers={"Cache-Control": f"public, max-age={max_age}"},
    )


def _client(request: Request) -> PrometheusClient:
    return request.app.state.prom


async def _safe_query(request: Request, promql: str) -> list[dict[str, Any]]:
    """统一的 Prometheus 查询包装：捕获所有异常，返回空列表。"""
    try:
        return await _client(request).query(promql)
    except Exception:
        return []


def _match_instance_by_ip(targets: list[dict[str, Any]], ip: str) -> str:
    """在 targets 里按 IP 找回带端口的 instance 标签。

    端口映射场景下同一个 IP 下挂着多台服务器（instance 形如 ip:9111），
    裸 IP 本身是有歧义的：优先返回在线（health == "up"）的那台，
    都不在线时退回第一个匹配项。
    """
    fallback = ""
    for t in targets:
        inst = (t.get("labels") or {}).get("instance") or ""
        if inst.rsplit(":", 1)[0] != ip:
            continue
        if t.get("health") == "up":
            return inst
        if not fallback:
            fallback = inst
    return fallback


async def _resolve_instance(request: Request, instance: str) -> str:
    """把 URL 里的裸主机名/IP 补全成 Prometheus 的 instance 标签。

    scrape config 产生的 instance 标签带端口（192.168.10.31:9100），
    PromQL 必须匹配完整标签。

    带端口的入参直接透传（页面上已按 ip:port 链接，端口映射下这是唯一
    无歧义的主机标识）；裸 IP 走 `/api/v1/targets` 反查，同 IP 多端口时
    优先取在线的那台。查不到就原样返回，让查询自然返回空、
    前端走「主机不存在」空状态。
    """
    if not instance or ":" in instance:
        return instance
    try:
        targets = await _client(request).targets()
    except Exception:
        return instance
    return _match_instance_by_ip(targets, instance) or instance


def _summarize_targets(targets: list[dict[str, Any]]) -> tuple[int, int, int]:
    """从 `/api/v1/targets` 结果推导 (集群数, 总节点数, 在线节点数)。

    只统计 `labels.job` 以 `node-` 开头的目标（节点 exporter 抓取任务）；
    基础设施 job（prometheus、ryu-controller 等）自动排除。
    集群数取 `labels.cluster` 的 distinct 数。
    """
    clusters: set[str] = set()
    total = 0
    online = 0
    for t in targets:
        labels = t.get("labels") or {}
        if not (labels.get("job") or "").startswith("node-"):
            continue
        cluster_id = labels.get("cluster", "")
        if cluster_id:
            clusters.add(cluster_id)
        total += 1
        if t.get("health") == "up":
            online += 1
    return len(clusters), total, online


# ===== Endpoints =====


@router.get("/overview")
async def overview(request: Request) -> JSONResponse:
    """8 个 Dashboard 指标卡聚合查询。

    集群数 / 总节点数 / 在线节点数由 `/api/v1/targets` 推导；
    其余 6 个指标走 PromQL。
    """
    cli = _client(request)

    # 并发：1 个 /targets + 6 条 PromQL + 2 条算力
    results = await asyncio.gather(
        cli.targets(),
        cli.query(Q_CPU_CORES),
        cli.query(Q_MEMORY_TOTAL),
        cli.query(Q_SWITCHES),
        cli.query(Q_LINKS),
        cli.query(Q_HOSTS),
        cli.query(Q_PACKET_IN),
        cli.query(q_cluster_cpu_flops_peak("fp64")),
        cli.query(q_cluster_gpu_flops_peak("fp64")),
        return_exceptions=True,
    )
    prom_ok = not any(isinstance(r, Exception) for r in results)

    targets_data = results[0]
    if isinstance(targets_data, list):
        online_clusters, total_nodes, online_nodes = _summarize_targets(targets_data)
    else:
        online_clusters = total_nodes = online_nodes = None

    def _scalar_safe(idx: int) -> float | None:
        r = results[idx]
        return _scalar(r) if isinstance(r, list) else None

    payload = {
        "prom_ok": prom_ok,
        "online_clusters": metric_card(online_clusters, "个"),
        "total_nodes": metric_card(total_nodes, "个"),
        "online_nodes": metric_card(online_nodes, "个"),
        "cpu_cores": metric_card(_scalar_safe(1), "核"),
        "memory_total": metric_card(_scalar_safe(2), "TB"),
        "switches": metric_card(_scalar_safe(3), "个"),
        "links": metric_card(_scalar_safe(4), "条"),
        "hosts": metric_card(_scalar_safe(5), "个"),
        "packet_in": metric_card(_scalar_safe(6), "次"),
        # 总算力取 FP64 口径（HPC/TOP500 的通用口径）。CPU 与 GPU 分两条
        # 查询后在 Python 里相加——两族指标标签集不同，PromQL 里相加要写
        # on(instance) group_left()，错得很安静。
        "flops_fp64": metric_card(
            _sum_flops([_flops_map((results[7], "fp64")), _flops_map((results[8], "fp64"))])
            .get("fp64"),
            "FLOPS",
        ),
    }
    return cache_response(payload, max_age=request.app.state.settings.cards_cache_s)


async def _safe_range(
    request: Request, promql: str, start: datetime, end: datetime, step: str,
) -> list[dict[str, Any]]:
    """query_range 的异常兜底版本，与 `_safe_query` 同思路：失败返回空列表。"""
    try:
        return await _client(request).query_range(promql, start, end, step=step)
    except Exception:
        return []


def _range_to_series(rows: list[dict[str, Any]], digits: int) -> list[dict[str, Any]]:
    """query_range 结果 → [{time: 'HH:MM', value}, ...]。

    多条 series（多网卡/多链路）时取首条——聚合已在 PromQL 侧用 sum/avg 完成，
    这里正常只会拿到一条。
    """
    if not rows:
        return []
    out: list[dict[str, Any]] = []
    for ts, v in rows[0].get("values", []):
        try:
            out.append({
                "time": datetime.fromtimestamp(float(ts)).strftime("%H:%M"),
                "value": round(float(v), digits),
            })
        except (ValueError, TypeError):
            continue
    return out


@router.get("/bandwidth")
async def bandwidth(request: Request) -> JSONResponse:
    """24h 带宽趋势（5m 步进）：入向 / 出向两个方向的真实 rate。

    链路时延不在这张图里——它量级与带宽差几个数量级，压在一根轴上只会变成贴底的
    直线；时延改由 /api/metrics/qos 的 QoS 雷达呈现。
    """
    end = datetime.now()
    start = end - timedelta(hours=24)
    rx_r, tx_r = await asyncio.gather(
        _safe_range(request, Q_BANDWIDTH_RX_RANGE, start, end, "5m"),
        _safe_range(request, Q_BANDWIDTH_TX_RANGE, start, end, "5m"),
    )

    return cache_response(
        {"rx": _range_to_series(rx_r, 2), "tx": _range_to_series(tx_r, 2)},
        max_age=request.app.state.settings.charts_cache_s,
    )


@router.get("/map")
async def map_data(request: Request) -> JSONResponse:
    """地图数据：集群散点 + 集群间链路。

    集群列表与在线节点数均从 `/api/v1/targets` 推导：
    - 集群枚举：distinct `labels.cluster`（仅统计 `job` 以 `node-` 开头的目标）
    - 在线节点数：每个集群下 `health == "up"` 的目标数
    - 名称/区域/经纬度：从 `cluster_locations.yaml` 按 `cluster.id` 匹配查表
    """
    cli = _client(request)
    cluster_meta: dict[str, dict[str, Any]] = request.app.state.cluster_meta

    # 1. 从 /api/v1/targets 聚合：cluster → 在线节点数 + 集群集合
    try:
        targets = await cli.targets()
    except Exception:
        targets = []

    online_by_cluster: dict[str, int] = {}
    total_by_cluster: dict[str, int] = {}
    cluster_ids: set[str] = set()
    for t in targets:
        labels = t.get("labels") or {}
        if not (labels.get("job") or "").startswith("node-"):
            continue
        cid = labels.get("cluster", "")
        if not cid:
            continue
        cluster_ids.add(cid)
        total_by_cluster[cid] = total_by_cluster.get(cid, 0) + 1
        if t.get("health") == "up":
            online_by_cluster[cid] = online_by_cluster.get(cid, 0) + 1

    # 2. 集群峰值算力
    cluster_flops = await _cluster_flops(request)

    # 3. 合并 yaml 元数据 → 前端可直接渲染
    clusters: list[dict[str, Any]] = []
    for cid in cluster_ids:
        meta = cluster_meta.get(cid, {})
        online = online_by_cluster.get(cid, 0)
        total = total_by_cluster.get(cid, 0)
        if total == 0 or online == 0:
            status = "offline"
        elif online == total:
            status = "healthy"
        else:
            status = "warning"
        cf = cluster_flops.get(cid, {})
        clusters.append({
            "id": cid,
            "name": meta.get("name", cid),
            "province": meta.get("province", ""),
            "location": meta.get("location", [0, 0]),
            "online_nodes": online,
            "total_nodes": total,
            "status": status,
            # 原始 FLOPS/s，由前端按 G/T/P/EFLOPS 格式化
            "flops": _sum_flops([cf.get("cpu", {}), cf.get("gpu", {})]),
        })

    # 兜底：targets 不可达时仍展示 yaml 中的元数据（地图基本形状）
    if not cluster_ids and cluster_meta:
        for cid, meta in cluster_meta.items():
            clusters.append({
                "id": cid,
                "name": meta.get("name", cid),
                    "province": meta.get("province", ""),
                "location": meta.get("location", [0, 0]),
                "online_nodes": 0,
                "total_nodes": 0,
                "status": "unknown",
                "flops": {},
            })

    return cache_response(
        {"clusters": clusters, "links": []},
        max_age=request.app.state.settings.charts_cache_s,
    )


@router.get("/links")
async def links_quality(request: Request) -> JSONResponse:
    """链路质量列表（时延 / 丢包率 / 额定速率）。

    数据源为 QoSController 暴露的 `qos_link_delay_ms`、`qos_link_loss_percent`
    与 `qos_link_capacity_bits`，是独立 series，按 (src_dpid, dst_dpid)
    合并为一条链路记录。双向链路会各自上报一条，此处保持原样不去重。

    注意：latency 是 netem 的**配置**时延，loss 是**实测**丢包率。
    """
    delay_results, loss_results, cap_results = await asyncio.gather(
        _safe_query(request, Q_LINKS_QUALITY),
        _safe_query(request, Q_LINKS_LOSS),
        _safe_query(request, Q_LINKS_CAPACITY_PER_LINK),
    )

    links: dict[tuple[str, str], dict[str, Any]] = {}

    def _collect(results: list[dict[str, Any]], field: str) -> None:
        for r in results:
            labels = r.get("metric", {})
            src, dst = labels.get("src_dpid", ""), labels.get("dst_dpid", "")
            if not src or not dst:
                continue
            try:
                value = round(float(r["value"][1]), 2)
            except (KeyError, ValueError, TypeError, IndexError):
                continue
            links.setdefault(
                (src, dst),
                {
                    "source": src,
                    "target": dst,
                    "latency": None,
                    "loss": None,
                    "capacity_bps": None,
                },
            )[field] = value

    _collect(delay_results, "latency")
    _collect(loss_results, "loss")
    _collect(cap_results, "capacity_bps")

    return cache_response(
        {"items": list(links.values())},
        max_age=request.app.state.settings.charts_cache_s,
    )


def _robustness_detail(
    fail_ratio: float | None,
    conn_fails: float | None,
    conn_opens: float | None,
    listen_drops: float | None,
    no_routes: float | None,
    syn_retrans: float | None,
    rules_active: float | None,
) -> str:
    """「抗扰动」维度的说明文案。

    这是代理指标（主机侧 TCP 异常事件），不是真正的攻击检测结果，
    文案里明说口径，避免被当成安全态势读。
    """
    parts: list[str] = []
    if fail_ratio is not None and conn_fails is not None and conn_opens is not None:
        parts.append(
            f"TCP 连接失败率 {fail_ratio * 100:.1f}%"
            f"（{conn_fails:.2f}/{conn_opens:.2f} 次每秒）"
        )
    if listen_drops is not None:
        parts.append(f"监听队列丢弃 {listen_drops:.2f}/秒")
    if no_routes is not None:
        parts.append(f"无路由报文 {no_routes:.2f}/秒")
    if syn_retrans is not None:
        parts.append(f"SYN 重传 {syn_retrans:.2f}/秒（旁证，不计分）")
    if rules_active is not None:
        parts.append(f"已下发 QoS 规则 {int(rules_active)} 条")
    if not parts:
        return "暂无指标采集"
    return "代理指标：" + "，".join(parts)


@router.get("/qos")
async def qos_score(request: Request) -> JSONResponse:
    """网络 QoS 六维评分：全部由真实指标推导。

    评分口径统一为「0~100，越高越好」，阈值来自经验值而非标准，注释里写明依据。

    每个维度带 `measured` 标志：True 表示有真实指标支撑，False 表示该指标
    目前不存在、值是占位。前端据此在图例上标注，避免占位分被当成实测结果。

    「抗扰动」维度没有直接对应的攻击检测指标，用主机侧 TCP 异常计数器作代理
    ——指标真实存在且持续上报，口径写在 detail 里交代清楚。

    指标的实测/配置之分（务必看清，否则会把配置值当实测）：
    - 时延 `qos_link_delay_ms`：**配置值**（netem 参数）。被动采集拿不到 RTT，
      实测时延需要主动探测，尚未实现。
    - 丢包率 `qos_link_loss_percent`：**实测**（控制器用 tc -s 计数差分算出）。
      同一指标的 `qos_link_loss_configured_percent` 是 netem 配置值，仅作对照。
    - 带宽占用 `qos_link_bandwidth_usage_bits`：**实测**（OpenFlow 端口统计差分，
      单向 src→dst 口径）。额定值取 OVS 的 `qos_link_capacity_bits`。
    """
    (
        delay_rows, loss_rows, bw_rows, cap_rows, sw_rows, rule_rows,
        fail_rows, open_rows, listen_rows, route_rows, syn_rows, loss_cfg_rows,
    ) = await asyncio.gather(
        _safe_query(request, Q_LINKS_QUALITY),
        _safe_query(request, Q_LINKS_LOSS),
        _safe_query(request, Q_LINKS_BANDWIDTH),
        _safe_query(request, Q_LINKS_CAPACITY),
        _safe_query(request, Q_SWITCHES),
        _safe_query(request, Q_RULES_ACTIVE),
        _safe_query(request, Q_SEC_CONN_FAILS),
        _safe_query(request, Q_SEC_CONN_OPENS),
        _safe_query(request, Q_SEC_LISTEN_DROPS),
        _safe_query(request, Q_SEC_NO_ROUTES),
        _safe_query(request, Q_SEC_SYN_RETRANS),
        _safe_query(request, Q_LINKS_LOSS_CONFIGURED),
    )

    delays = [v for v in (_scalar([r]) for r in delay_rows) if v is not None]
    losses = [v for v in (_scalar([r]) for r in loss_rows) if v is not None]

    # 时延：线性扣分，0ms 满分、50ms 归零。实测均值 4.8ms / 峰值 22ms。
    avg_delay = sum(delays) / len(delays) if delays else None
    # 抖动用同批链路时延的离散度（标准差）代理——控制器没导出真抖动指标，
    # 但各链路时延本就该在同一量级，离散度越大说明时延越不稳。
    delay_std = (
        (sum((d - avg_delay) ** 2 for d in delays) / len(delays)) ** 0.5
        if avg_delay is not None and len(delays) > 1
        else None
    )
    avg_loss = sum(losses) / len(losses) if losses else None
    # qos_link_loss_configured_percent 是 netem 的配置丢包率，与实测值对照
    # 可以看出「配置的损伤有没有真的生效」
    loss_cfgs = [v for v in (_scalar([r]) for r in loss_cfg_rows) if v is not None]
    avg_loss_configured = sum(loss_cfgs) / len(loss_cfgs) if loss_cfgs else None
    # qos_link_bandwidth_usage_bits 是 bit/s，评分按 Mbps 口径（换算 ÷1e6）
    bandwidth_mbps = None if (bw := _scalar(bw_rows)) is None else bw / 1e6
    # 额定速率：优先用 OVS link_speed 实测的链路额定值（sum 与占用同口径）；
    # 拿不到时退回 Settings.network_rated_mbps 的全局假设
    capacity_mbps = None if (cap := _scalar(cap_rows)) is None else cap / 1e6
    rated_mbps = capacity_mbps or request.app.state.settings.network_rated_mbps
    rated_from_capacity = bool(capacity_mbps)
    switch_total = _scalar(sw_rows)
    rules_active = _scalar(rule_rows)

    # 抗扰动信号（每秒发生率，跨全部采集节点求和）
    conn_fails = _scalar(fail_rows)
    conn_opens = _scalar(open_rows)
    listen_drops = _scalar(listen_rows)
    no_routes = _scalar(route_rows)
    syn_retrans = _scalar(syn_rows)
    # 连接失败率 = 失败 / 新建连接，与业务流量规模无关，可跨时段比较
    fail_ratio = (
        conn_fails / conn_opens
        if conn_fails is not None and conn_opens and conn_opens > 0
        else None
    )

    def _lin(v: float | None, zero_at: float) -> float | None:
        """越高越好：v=0 满分，v≥zero_at 归零。"""
        return None if v is None else round(max(0.0, min(100.0, 100.0 * (1 - v / zero_at))), 1)

    # 抗扰动子分：连接失败率 20% 归零、监听丢弃 1 次/s 归零、无路由 10 包/s 归零。
    # 三项按 0.6/0.25/0.15 加权——失败率是主信号，监听丢弃是最硬的洪泛证据。
    sub_fail = _lin(fail_ratio, 0.20)
    sub_listen = _lin(listen_drops, 1.0)
    sub_route = _lin(no_routes, 10.0)
    robustness_parts = [(sub_fail, 0.6), (sub_listen, 0.25), (sub_route, 0.15)]
    # 失败率缺失说明核心信号不可得，此时不算分（避免用旁证拼出假分数）
    robustness = None
    if sub_fail is not None:
        present = [(s, w) for s, w in robustness_parts if s is not None]
        robustness = round(
            sum(s * w for s, w in present) / sum(w for _, w in present), 1
        )

    dims = [
        {"key": "latency", "label": "时延",
         "score": _lin(avg_delay, 50.0), "measured": avg_delay is not None,
         "detail": f"均值 {avg_delay:.1f} ms" if avg_delay is not None else "无数据"},
        {"key": "jitter", "label": "抖动",
         "score": _lin(delay_std, 20.0), "measured": delay_std is not None,
         "detail": f"时延标准差 {delay_std:.1f} ms" if delay_std is not None else "无数据"},
        {"key": "loss", "label": "丢包率",
         "score": _lin(avg_loss, 5.0), "measured": avg_loss is not None,
         "detail": (
             f"实测均值 {avg_loss:.2f} %"
             + (f"（netem 配置 {avg_loss_configured:.2f} %）"
                if avg_loss_configured is not None else "")
         ) if avg_loss is not None else "无数据"},
        # 控制器活着 = 链路可用。target 数拿不到（ofctl_rest 未加载），
        # 故只按交换机数量是否上报来判断，不编造具体百分比。
        {"key": "availability", "label": "可用性",
         "score": 100.0 if switch_total else 0.0, "measured": switch_total is not None,
         "detail": f"交换机 {int(switch_total)} 台在线" if switch_total else "无数据"},
        # 带宽余量 = 1 - 占用/额定。
        # 额定值优先用 OVS Interface link_speed 上报的链路额定速率
        # （qos_link_capacity_bits，与占用同为「全部有向边之和」，口径一致）；
        # 拿不到时才退回 Settings.network_rated_mbps 的全局假设
        # （环境变量 NETWORK_RATED_MBPS 可覆盖）。
        # 占用超过额定时线性扣到 0，不出现负分。
        {"key": "bandwidth", "label": "带宽余量",
         "score": None if bandwidth_mbps is None else
             round(max(0.0, min(100.0, 100.0 * (1 - bandwidth_mbps / rated_mbps))), 1),
         "measured": bandwidth_mbps is not None,
         "detail": (f"占用 {bandwidth_mbps:.2f} / 额定 {rated_mbps:.0f} Mbps"
                    f"（{'OVS link_speed' if rated_from_capacity else '全局假设'}）")
                   if bandwidth_mbps is not None else "无数据"},
        # 抗扰动：用主机侧 TCP 异常事件代理，没有真正的攻击检测指标。
        # 旁证信号缺失时按剩余权重归一；核心信号（失败率）缺失则整个维度不给分。
        {"key": "robustness", "label": "抗扰动",
         "score": robustness, "measured": robustness is not None,
         "detail": _robustness_detail(
             fail_ratio, conn_fails, conn_opens,
             listen_drops, no_routes, syn_retrans, rules_active,
         )},
    ]

    return cache_response({"dimensions": dims}, max_age=request.app.state.settings.cards_cache_s)


@router.get("/events")
async def events(request: Request) -> JSONResponse:
    """实时事件流（Prometheus ALERTS 兜底，Prometheus 非事件型系统）。

    `lastUpdatedAt` 取自 sample 时间戳（Unix 秒），供前端渲染发生时刻。
    """
    results = await _safe_query(request, Q_EVENTS)
    items: list[dict[str, Any]] = []
    for r in results:
        labels = r.get("metric", {})
        try:
            updated_at = float(r["value"][0])
        except (KeyError, ValueError, TypeError, IndexError):
            updated_at = None
        items.append({
            "alertname": labels.get("alertname", ""),
            "state": labels.get("alertstate", ""),
            "severity": labels.get("severity", ""),
            "lastUpdatedAt": updated_at,
        })
    return cache_response({"items": items}, max_age=request.app.state.settings.cards_cache_s)


# ===== 资源管控中心页面数据 =====


async def _list_node_targets(request: Request) -> list[dict[str, Any]]:
    """取 /api/v1/targets 中 `job` 以 `node-` 开头的目标列表。

    实现放在 app/prometheus/targets.py，与 /health 端点共用同一套口径。
    """
    return await list_node_targets(_client(request))


async def _node_hostnames(
    request: Request, instances: list[str] | None = None
) -> dict[str, str]:
    """instance(ip:port) → 主机名。

    本项目所有服务器都挂在同一批 IP 上，靠端口映射区分（instance 形如
    `101.34.209.104:9111`），界面若只显示 IP，同一 IP 下的多台机器长得
    一模一样。主机名来自采集器上报的 `node_uname_info{nodename=...}`，
    是同 IP 不同端口之间唯一稳定的区分标识。

    一次查询取回全部 `node_uname_info` series（每个 exporter 目标一条），
    再按 instance 过滤，避免逐台查询（N 次 HTTP 请求）。
    `instances` 为 None 时返回全部映射。

    实现放在 app/prometheus/targets.py，与 /health 端点共用同一套口径。
    """
    return await node_hostnames(_client(request), instances)


async def _cluster_flops(request: Request) -> dict[str, dict[str, dict[str, float]]]:
    """全部集群的峰值算力 → {cluster_id: {"cpu": {...}, "gpu": {...}}}。

    一次 `sum by(cluster)` 拿全部分组，比逐集群查省 3 倍请求。
    CPU 与 GPU 分开返回而非直接相加：「已用算力」需要分别乘各自设备的利用率
    （CPU 用 0~1 的比例，GPU 用 0~100 的百分数），提前合就没法算了。
    PromQL 里直接相加则要写 on(instance) group_left()，错得静默。
    """
    results = await asyncio.gather(
        *(
            _safe_query(request, fn(precision))
            for precision in FLOPS_PRECISIONS
            for fn in (q_cluster_cpu_flops_peak, q_cluster_gpu_flops_peak)
        )
    )
    out: dict[str, dict[str, dict[str, float]]] = {}
    for i, precision in enumerate(FLOPS_PRECISIONS):
        for key, row in (("cpu", results[2 * i]), ("gpu", results[2 * i + 1])):
            for entry in row:
                cid = (entry.get("metric") or {}).get("cluster")
                value = _scalar([entry])
                if cid and value is not None:
                    out.setdefault(cid, {"cpu": {}, "gpu": {}})[key][precision] = value
    return out


async def _node_flops(request: Request, instance: str) -> dict[str, dict[str, float]]:
    """单主机的 CPU / GPU 峰值算力 → {"cpu": {...}, "gpu": {...}}。"""
    results = await asyncio.gather(
        *(
            _safe_query(request, fn(instance, precision))
            for precision in FLOPS_PRECISIONS
            for fn in (q_node_cpu_flops_peak, q_node_gpu_flops_peak)
        )
    )
    out: dict[str, dict[str, float]] = {"cpu": {}, "gpu": {}}
    for i, precision in enumerate(FLOPS_PRECISIONS):
        for key, row in (("cpu", results[2 * i]), ("gpu", results[2 * i + 1])):
            value = _scalar(row)
            if value is not None:
                out[key][precision] = value
    return out


async def _node_npu_flops(request: Request, instance: str) -> dict[str, float]:
    """单主机的昇腾 NPU 峰值算力 → {"int8": TOPS/s, "fp16": FLOPS/s}。

    **不与 CPU/GPU 的 FLOPS 相加**：int8 是定点运算次数/s，与浮点 FLOPS
    不是同一量纲（详见 queries.py 的 NPU 段说明）。
    """
    results = await asyncio.gather(
        *(
            _safe_query(request, q_node_npu_flops_peak(instance, precision))
            for precision in NPU_PRECISIONS
        )
    )
    out: dict[str, float] = {}
    for i, precision in enumerate(NPU_PRECISIONS):
        value = _scalar(results[i])
        if value is not None:
            out[precision] = value
    return out


@router.get("/clusters")
async def clusters(request: Request) -> JSONResponse:
    """集群列表：按 cluster_id 聚合节点目标，叠加 yaml 元数据 + 实时聚合指标。

    每项含：id, name, province, location, online_nodes, total_nodes, status,
            cpu_usage, mem_usage, load1, cpu_cores, mem_total, max_temp。
    Prometheus 不可达时降级为仅展示 yaml 元数据（status='unknown'，指标字段为 null）。
    """
    cluster_meta: dict[str, dict[str, Any]] = request.app.state.cluster_meta
    node_targets = await _list_node_targets(request)

    online_by_cluster: dict[str, int] = {}
    total_by_cluster: dict[str, int] = {}
    for t in node_targets:
        labels = t.get("labels") or {}
        cid = labels.get("cluster", "")
        if not cid:
            continue
        total_by_cluster[cid] = total_by_cluster.get(cid, 0) + 1
        if t.get("health") == "up":
            online_by_cluster[cid] = online_by_cluster.get(cid, 0) + 1

    # 各集群节点的主机名：端口映射下多台服务器共用同一 IP，主机名是唯一能区分
    # 同集群内不同节点的标识（集群列表里光看 IP 只会看到一堆重复地址）。
    all_hostnames = await _node_hostnames(
        request, [(t.get("labels") or {}).get("instance", "") for t in node_targets]
    )
    hostnames_by_cluster: dict[str, list[str]] = {}
    for t in node_targets:
        labels = t.get("labels") or {}
        cid = labels.get("cluster", "")
        name = all_hostnames.get(labels.get("instance", ""))
        if cid and name:
            hostnames_by_cluster.setdefault(cid, []).append(name)

    # 并发拉取每个集群的聚合指标（无集群则跳过）
    cids = list(cluster_meta.keys())
    if not cids and total_by_cluster:
        # 元数据文件异常为空时的优雅降级：按 Prometheus 实际 cluster 标签展示，避免列表全空
        cids = sorted(total_by_cluster.keys())
    extra_prom, prom_results = await asyncio.gather(
        asyncio.gather(
            _safe_query(request, "count by (cluster, type) (node_system_type)"),
            _safe_query(request, "count by (cluster) (node_npu_info)"),
            _safe_query(request, 'sum by (cluster) (node_npu_flops_peak{precision="int8"})'),
            return_exceptions=True,
        ),
        asyncio.gather(
            *(
                asyncio.gather(
                    _safe_query(request, q_cluster_cpu_usage(cid)),
                    _safe_query(request, q_cluster_mem_usage(cid)),
                    _safe_query(request, q_cluster_load(cid)),
                    _safe_query(request, q_cluster_cpu_cores(cid)),
                    _safe_query(request, q_cluster_mem_total(cid)),
                    _safe_query(request, q_cluster_max_temp(cid)),
                    _safe_query(request, q_cluster_gpu_count(cid)),
                    _safe_query(request, q_cluster_gpu_util(cid)),
                    _safe_query(request, q_cluster_gpu_temp(cid)),
                    _safe_query(request, q_cluster_npu_util(cid)),
                    return_exceptions=True,
                )
                for cid in cids
            ),
            return_exceptions=True,
        ),
    )

    type_rows, npu_cnt_rows, npu_tops_rows = (
        extra_prom if isinstance(extra_prom, list) and len(extra_prom) == 3 else ([], [], [])
    )
    host_types_by_cluster: dict[str, dict[str, int]] = {}
    if isinstance(type_rows, list):
        for r in type_rows:
            if not isinstance(r, dict):
                continue
            m = r.get("metric") or {}
            cid, tp, val = m.get("cluster"), m.get("type"), _scalar([r])
            if cid and tp and val is not None:
                d = host_types_by_cluster.setdefault(cid, {"physical": 0, "virtual": 0, "board": 0})
                if tp in d:
                    d[tp] = int(val)
    npu_cnt_by_cluster = {
        cid: val for cid, val in (
            ((r.get("metric") or {}).get("cluster"), _scalar([r]))
            for r in (npu_cnt_rows if isinstance(npu_cnt_rows, list) else [])
            if isinstance(r, dict)
        ) if cid and val is not None
    }
    npu_tops_by_cluster = {
        cid: val for cid, val in (
            ((r.get("metric") or {}).get("cluster"), _scalar([r]))
            for r in (npu_tops_rows if isinstance(npu_tops_rows, list) else [])
            if isinstance(r, dict)
        ) if cid and val is not None
    }

    items: list[dict[str, Any]] = []
    cluster_flops = await _cluster_flops(request)
    for idx, cid in enumerate(cids):
        meta = cluster_meta.get(cid, {})
        row = prom_results[idx] if idx < len(prom_results) else None
        total = total_by_cluster.get(cid, 0)
        online = online_by_cluster.get(cid, 0)
        if total == 0 and not node_targets:
            status = "unknown"
        elif total == 0:
            status = "offline"
        elif online == total:
            status = "healthy"
        elif online == 0:
            status = "offline"
        else:
            status = "warning"

        cpu_usage = _first_scalar(row, 0)
        mem_usage = _first_scalar(row, 1)
        load1 = _first_scalar(row, 2)
        cpu_cores = _first_scalar(row, 3)
        mem_total = _first_scalar(row, 4)
        max_temp = _first_scalar(row, 5)
        gpu_count = _first_scalar(row, 6)
        gpu_util = _first_scalar(row, 7)
        gpu_temp = _first_scalar(row, 8)
        npu_util = _first_scalar(row, 9)

        items.append({
            "id": cid,
            "name": meta.get("name", cid),
            "province": meta.get("province", ""),
            "location": meta.get("location", [0, 0]),
            "online_nodes": online,
            "total_nodes": total,
            # 节点主机名列表（界面按主机名区分同 IP 的不同服务器）
            "node_hostnames": sorted(hostnames_by_cluster.get(cid, [])),
            "status": status,
            "cpu_usage": _round_pct(cpu_usage),
            "mem_usage": _round_pct(mem_usage),
            "load1": _round(load1, 2),
            "cpu_cores": int(cpu_cores) if cpu_cores is not None else None,
            "mem_total_bytes": int(mem_total) if mem_total is not None else None,
            "max_temp_c": _round(max_temp, 1),
            "gpu_count": int(gpu_count) if gpu_count is not None else 0,
            "gpu_util": _round(gpu_util, 1),
            "gpu_max_temp_c": _round(gpu_temp, 1),
            "host_types": host_types_by_cluster.get(cid, {"physical": 0, "virtual": 0, "board": 0}),
            "npu": {
                "count": int(npu_cnt_by_cluster[cid]) if cid in npu_cnt_by_cluster else 0,
                "aicore_util": _round(npu_util, 1),
                "flops_int8": npu_tops_by_cluster.get(cid),
            },
            "flops_peak": _sum_flops([cluster_flops.get(cid, {}).get("cpu", {}),
                                      cluster_flops.get(cid, {}).get("gpu", {})]),
        })

    return cache_response({"items": items}, max_age=request.app.state.settings.cards_cache_s)


@router.get("/clusters/{cluster_id}")
async def cluster_detail(cluster_id: str, request: Request) -> JSONResponse:
    """集群详情：集群元数据 + 节点列表（每节点附实时指标）+ 集群聚合指标。"""
    cluster_meta: dict[str, dict[str, Any]] = request.app.state.cluster_meta
    meta = cluster_meta.get(cluster_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"cluster '{cluster_id}' not found")

    node_targets = await _list_node_targets(request)
    # 提取本集群下节点的 instance 列表
    cluster_nodes: list[dict[str, Any]] = []
    for t in node_targets:
        labels = t.get("labels") or {}
        if labels.get("cluster") != cluster_id:
            continue
        cluster_nodes.append({
            "instance": labels.get("instance", ""),
            "job": labels.get("job", ""),
            "health": t.get("health") or "unknown",
            "last_scrape": t.get("lastScrape"),
            "last_error": t.get("lastError"),
        })

    # 主机名：端口映射下同 IP 多台服务器，界面靠它区分（instance 只显示 IP 会重复）
    hostnames = await _node_hostnames(request, [n["instance"] for n in cluster_nodes])

    # 并发查询：本集群聚合 + 按 instance 分组的逐节点指标（固定 ~30 条 PromQL，
    # 不随集群节点数线性膨胀，避免 N 节点 × 20 条查询把 Prometheus 打满）。
    grouped_specs: list[tuple[str, str]] = [
        ("cpu", q_cluster_nodes_cpu_usage(cluster_id)),
        ("load1", f'node_load1{{cluster="{cluster_id}"}}'),
        ("load5", f'node_load5{{cluster="{cluster_id}"}}'),
        ("mem_total", f'node_memory_MemTotal_bytes{{cluster="{cluster_id}"}}'),
        ("mem_avail", f'node_memory_MemAvailable_bytes{{cluster="{cluster_id}"}}'),
        ("max_temp", f'max by (instance) (node_thermal_zone_temp{{cluster="{cluster_id}"}})'),
        ("procs", f'node_procs_running{{cluster="{cluster_id}"}}'),
        ("gpu_count", f'count by (instance) (DCGM_FI_DEV_GPU_UTIL{{cluster="{cluster_id}"}})'),
        ("gpu_util", f'avg by (instance) (DCGM_FI_DEV_GPU_UTIL{{cluster="{cluster_id}"}})'),
        ("gpu_temp", f'max by (instance) (DCGM_FI_DEV_GPU_TEMP{{cluster="{cluster_id}"}})'),
        ("gpu_mem", f'sum by (instance) (DCGM_FI_DEV_FB_USED{{cluster="{cluster_id}"}})'),
        ("npu_count", f'count by (instance) (node_npu_info{{cluster="{cluster_id}"}})'),
        ("npu_util", f'avg by (instance) (node_npu_aicore_utilization_percent{{cluster="{cluster_id}"}})'),
        ("npu_temp", f'avg by (instance) (node_npu_temperature_celsius{{cluster="{cluster_id}"}})'),
        ("system_type", f'node_system_type{{cluster="{cluster_id}"}}'),
        ("cpu_flops", f'sum by (instance, precision) (node_cpu_flops_peak{{cluster="{cluster_id}"}})'),
        ("gpu_flops", f'sum by (instance, precision) (node_gpu_flops_peak{{cluster="{cluster_id}"}})'),
        ("npu_flops", f'sum by (instance, precision) (node_npu_flops_peak{{cluster="{cluster_id}"}})'),
    ]
    agg_queries = [
        q_cluster_cpu_usage(cluster_id),
        q_cluster_mem_usage(cluster_id),
        q_cluster_load(cluster_id),
        q_cluster_cpu_cores(cluster_id),
        q_cluster_mem_total(cluster_id),
        q_cluster_max_temp(cluster_id),
        q_cluster_gpu_count(cluster_id),
        q_cluster_gpu_util(cluster_id),
        q_cluster_gpu_temp(cluster_id),
        q_cluster_npu_count(cluster_id),
        q_cluster_npu_util(cluster_id),
        q_cluster_npu_flops_peak(cluster_id, "int8"),
        q_cluster_npu_flops_peak(cluster_id, "fp16"),
    ]
    all_results = await asyncio.gather(
        *(_safe_query(request, p) for p in agg_queries),
        *(_safe_query(request, p) for _, p in grouped_specs),
        return_exceptions=True,
    )
    agg_results = all_results[:len(agg_queries)]
    g_res = all_results[len(agg_queries):]
    g: dict[str, Any] = {
        key: (g_res[i] if isinstance(g_res[i], list) else [])
        for i, (key, _) in enumerate(grouped_specs)
    }
    by_inst = {
        key: _scalar_map(g[key], "instance")
        for key in ("cpu", "load1", "load5", "mem_total", "mem_avail", "max_temp",
                    "procs", "gpu_count", "gpu_util", "gpu_temp", "gpu_mem",
                    "npu_count", "npu_util", "npu_temp")
    }
    inst_types = _system_type_map(g["system_type"])
    cpu_flops_map = _flops_by_instance(g["cpu_flops"])
    gpu_flops_map = _flops_by_instance(g["gpu_flops"])
    npu_flops_map = _flops_by_instance(g["npu_flops"])

    nodes_out: list[dict[str, Any]] = []
    online = total = 0
    host_types: dict[str, int] = {"physical": 0, "virtual": 0, "board": 0}
    # 集群峰值算力由逐节点累加而来，与下方节点表口径天然一致。
    cluster_cpu_peak: list[dict[str, float]] = []
    cluster_gpu_peak: list[dict[str, float]] = []
    for n in cluster_nodes:
        inst = n["instance"]
        if n["health"] == "up":
            online += 1
        total += 1
        cpu = by_inst["cpu"].get(inst)
        load1 = by_inst["load1"].get(inst)
        load5 = by_inst["load5"].get(inst)
        mem_total = by_inst["mem_total"].get(inst)
        mem_avail = by_inst["mem_avail"].get(inst)
        max_temp = by_inst["max_temp"].get(inst)
        procs = by_inst["procs"].get(inst)
        gpu_count_v = by_inst["gpu_count"].get(inst)
        gpu_util = by_inst["gpu_util"].get(inst)
        gpu_temp = by_inst["gpu_temp"].get(inst)
        gpu_mem_used = by_inst["gpu_mem"].get(inst)
        npu_count_v = by_inst["npu_count"].get(inst)
        npu_util = by_inst["npu_util"].get(inst)
        npu_temp = by_inst["npu_temp"].get(inst)
        node_type = inst_types.get(inst, "")
        if node_type in host_types:
            host_types[node_type] += 1
        mem_usage = (
            (mem_total - mem_avail) / mem_total
            if (mem_total and mem_avail is not None and mem_total > 0) else None
        )
        nf_cpu = cpu_flops_map.get(inst, {})
        nf_gpu = gpu_flops_map.get(inst, {})
        cluster_cpu_peak.append(nf_cpu)
        cluster_gpu_peak.append(nf_gpu)

        n_out = dict(n)
        n_out.update({
            "hostname": hostnames.get(inst, ""),
            "cpu_usage": _round_pct(cpu),
            "load1": _round(load1, 2),
            "load5": _round(load5, 2),
            "mem_total_bytes": int(mem_total) if mem_total is not None else None,
            "mem_used_bytes": int(mem_total - mem_avail) if (mem_total is not None and mem_avail is not None) else None,
            "mem_usage": _round_pct(mem_usage),
            "max_temp_c": _round(max_temp, 1),
            "procs_running": int(procs) if procs is not None else None,
            "gpu_count": int(gpu_count_v) if gpu_count_v is not None else 0,
            "gpu_util": _round(gpu_util, 1),
            "gpu_max_temp_c": _round(gpu_temp, 1),
            "gpu_mem_used_mib": _round(gpu_mem_used, 0),
            "flops_peak": _sum_flops([nf_cpu, nf_gpu]),
            "npu": {
                "count": int(npu_count_v) if npu_count_v is not None else 0,
                "aicore_util": _round(npu_util, 1),
                "temp_c": _round(npu_temp, 1),
                "flops_peak": npu_flops_map.get(inst, {}),
            },
            "system_type": node_type,
        })
        nodes_out.append(n_out)

    if total == 0 and not node_targets:
        status = "unknown"
    elif online == total and total > 0:
        status = "healthy"
    elif online == 0:
        status = "offline"
    else:
        status = "warning"

    def _agg(idx: int):
        r = agg_results[idx]
        return _scalar(r) if isinstance(r, list) else None

    payload = {
        **meta,
        "id": cluster_id,
        "status": status,
        "online_nodes": online,
        "total_nodes": total,
        "cpu_usage": _round_pct(_agg(0)),
        "mem_usage": _round_pct(_agg(1)),
        "load1": _round(_agg(2), 2),
        "cpu_cores": int(_agg(3)) if _agg(3) is not None else None,
        "mem_total_bytes": int(_agg(4)) if _agg(4) is not None else None,
        "max_temp_c": _round(_agg(5), 1),
        "gpu_count": int(_agg(6)) if _agg(6) is not None else 0,
        "gpu_util": _round(_agg(7), 1),
        "gpu_max_temp_c": _round(_agg(8), 1),
        "flops_peak": _sum_flops(cluster_cpu_peak + cluster_gpu_peak),
        "host_types": host_types,
        # 昇腾 NPU 聚合（int8 单位 TOPS/s，与 fp16 的 FLOPS/s 分开给出）
        "npu": {
            "count": int(_agg(9)) if _agg(9) is not None else 0,
            "aicore_util": _round(_agg(10), 1),
            "flops_peak": {
                "int8": _agg(11),
                "fp16": _agg(12),
            },
        },
        "nodes": nodes_out,
    }
    return cache_response(payload, max_age=request.app.state.settings.cards_cache_s)


# 时序窗口预设：(时长, 步进)。前端通过 ?window= 选择。
_WINDOW_PRESETS: dict[str, tuple[timedelta, str]] = {
    "30m": (timedelta(minutes=30), "30s"),
    "1h":  (timedelta(hours=1),    "1m"),
    "6h":  (timedelta(hours=6),    "5m"),
    "24h": (timedelta(hours=24),   "15m"),
}


@router.get("/hosts/{instance:path}/timeseries")
async def host_timeseries(instance: str, request: Request, window: str = "30m") -> JSONResponse:
    """主机实时指标时序（窗口可调，默认 30m）。

    返回 11 个序列：cpu_usage / mem_usage / load1 / max_temp_c / procs_running /
    disk_io / net_rx / net_tx / gpu_util / gpu_max_temp_c / gpu_mem_used。
    每个序列均为 {time, value}[]，time 为 HH:MM:SS 字符串。

    `window` 取值：30m / 1h / 6h / 24h；不识别时回退到 30m。

    同一指标可能按 cpu/gpu/disk/iface 分裂为多条 series（Prometheus 默认行为）；
    这里按时间戳对齐并按 metric 指定的聚合方式（avg/max/sum）合并为一个序列。

    注意：本端点必须在 `/hosts/{instance:path}` 之前注册——FastAPI 按声明顺序匹配，
    否则 `:path` 贪婪匹配会把 `/timeseries` 一并吞进 instance。
    """
    span, step = _WINDOW_PRESETS.get(window, _WINDOW_PRESETS["30m"])
    cli = _client(request)
    instance = await _resolve_instance(request, instance)
    end = datetime.now()
    start = end - span

    # (name, promql, 聚合方式)
    # avg : 多核/多卡/多温度区取平均
    # max : 最高温度类
    # sum : 磁盘 IO、显存已用（多卡/多盘累加）
    # last: 单 series 指标（load1/mem_total/procs_running）
    metric_specs: list[tuple[str, str, str]] = [
        ("cpu_usage",      q_node_cpu_usage(instance),       "avg"),
        ("mem_usage", (
            f'1 - node_memory_MemAvailable_bytes{{instance="{instance}"}}'
            f' / node_memory_MemTotal_bytes{{instance="{instance}"}}'
        ),                                                                          "last"),
        ("load1",          q_node_load1(instance),            "last"),
        ("load5",          f'node_load5{{instance="{instance}"}}', "last"),
        ("load15",         f'node_load15{{instance="{instance}"}}', "last"),
        ("max_temp_c",     q_node_max_temp(instance),         "max"),
        ("procs_running",  q_node_procs_running(instance),    "last"),
        ("disk_io",        q_node_disk_total(instance),       "sum"),
        ("disk_read",      f'sum(rate(node_disk_read_bytes_total{{instance="{instance}"}}[5m]))', "last"),
        ("disk_write",     f'sum(rate(node_disk_written_bytes_total{{instance="{instance}"}}[5m]))', "last"),
        ("net_rx",         q_node_network_rx(instance),       "sum"),
        ("net_tx",         q_node_network_tx(instance),       "sum"),
        ("gpu_util",       q_node_gpu_util(instance),         "avg"),
        ("gpu_max_temp_c", q_node_gpu_temp(instance),         "max"),
        ("gpu_mem_used",   q_node_gpu_mem_used(instance),     "sum"),
        ("gpu_power_w",    f'sum(DCGM_FI_DEV_POWER_USAGE{{instance="{instance}"}}) / 1000', "last"),
        # 昇腾 NPU 时序（无 NPU 主机返回空序列，前端按 NPU 能力决定是否渲染）
        ("npu_aicore_util", f'avg(node_npu_aicore_utilization_percent{{instance="{instance}"}})', "last"),
        ("npu_aicpu_util",  f'avg(node_npu_aicpu_utilization_percent{{instance="{instance}"}})', "last"),
        ("npu_mem_util",    f'avg(node_npu_memory_utilization_percent{{instance="{instance}"}})', "last"),
        ("npu_temp_c",      f'avg(node_npu_temperature_celsius{{instance="{instance}"}})', "last"),
        ("npu_power_w",     f'avg(node_npu_power_watts{{instance="{instance}"}})', "last"),
    ]

    raw = await asyncio.gather(
        *(cli.query_range(pql, start, end, step=step) for _, pql, _ in metric_specs),
        return_exceptions=True,
    )

    def _agg_series(result: Any, mode: str) -> list[dict[str, float | str]]:
        """把多条 series 合并为单条：按 ts 对齐，按 mode 聚合。"""
        if not isinstance(result, list) or not result:
            return []
        bucket: dict[float, list[float]] = {}
        ts_set: set[float] = set()
        for series in result:
            for ts, v in series.get("values", []):
                try:
                    fts = float(ts)
                    fv = float(v)
                except (ValueError, TypeError):
                    continue
                bucket.setdefault(fts, []).append(fv)
                ts_set.add(fts)
        if not ts_set:
            return []
        out: list[dict[str, float | str]] = []
        for fts in sorted(ts_set):
            vals = bucket[fts]
            if not vals:
                continue
            if mode == "avg":
                v = sum(vals) / len(vals)
            elif mode == "max":
                v = max(vals)
            elif mode == "sum":
                v = sum(vals)
            else:  # last
                v = vals[-1]
            out.append({
                "time": datetime.fromtimestamp(fts).strftime("%H:%M:%S"),
                "value": v,
            })
        return out

    series = {
        name: _agg_series(r, mode)
        for (name, _, mode), r in zip(metric_specs, raw)
    }
    # 百分比类指标从 0~1 转换为 0~100（与 host_detail 中 _round_pct 一致）。
    # 注：gpu_util 来源是 DCGM_FI_DEV_GPU_UTIL，本身已是 0~100，不需要再 *100。
    for name in ("cpu_usage", "mem_usage"):
        for p in series.get(name) or []:
            v = p.get("value")
            if isinstance(v, (int, float)):
                p["value"] = round(v * 100, 1)
    return cache_response(
        {"instance": instance, "series": series},
        max_age=request.app.state.settings.charts_cache_s,
    )


@router.get("/hosts/{instance:path}")
async def host_detail(instance: str, request: Request) -> JSONResponse:
    """主机详情：从 /api/v1/targets 中按 instance 字段定位单条 node-* 目标。

    返回：
    - 抓取信息（health/lastScrape/lastError）
    - 集群归属
    - 8 类实时指标（CPU/内存/负载/温度/进程/网络/磁盘/启动时间）
    - 系统信息（uname/os/dmi，从 node_*_info 元指标标签解析）
    """
    cluster_meta: dict[str, dict[str, Any]] = request.app.state.cluster_meta
    node_targets = await _list_node_targets(request)

    # URL 可能是裸 IP（旧链接），instance 标签带端口，这里复用已取到的
    # targets 列表补全，不额外发请求。端口映射下同 IP 多台机器，优先取在线的。
    if instance and ":" not in instance:
        instance = _match_instance_by_ip(node_targets, instance) or instance

    target = next(
        (
            t for t in node_targets
            if (t.get("labels") or {}).get("instance") == instance
        ),
        None,
    )
    if not target:
        raise HTTPException(status_code=404, detail=f"host '{instance}' not found")

    labels = target.get("labels") or {}
    cid = labels.get("cluster", "")
    cluster = cluster_meta.get(cid, {})

    # 并发查询：8 类指标 + 4 个元指标 + 4 个 GPU 指标 + 算力（内部再展开 6 条）
    (
        cpu, cpu_cores, cpu_info, load1, mem_total, mem_avail, max_temp, procs,
        boot_time, disk_io, disk_size, net_rx, net_tx,
        uname_info, os_info, dmi_info, board_info, system_type,
        gpu_count, gpu_util, gpu_temp, gpu_mem_used, gpu_models, host_flops,
        npu_info, npu_count, npu_health, npu_aicore, npu_aicpu, npu_ctrlcpu,
        npu_mem_bw, npu_mem_cap, npu_mem_used, npu_mem_util,
        npu_hugepages_total, npu_hugepages_used,
        npu_mem_clock, npu_compute_clock, npu_power, npu_temp, npu_flops,
    ) = await asyncio.gather(
        _safe_query(request, q_node_cpu_usage(instance)),
        _safe_query(request, q_node_cpu_cores(instance)),
        _safe_query(request, f'node_cpu_info{{instance="{instance}"}}'),
        _safe_query(request, q_node_load1(instance)),
        _safe_query(request, q_node_mem_total(instance)),
        _safe_query(request, q_node_mem_avail(instance)),
        _safe_query(request, q_node_max_temp(instance)),
        _safe_query(request, q_node_procs_running(instance)),
        _safe_query(request, q_node_boot_time(instance)),
        _safe_query(request, q_node_disk_total(instance)),
        _safe_query(request, q_node_disk_size(instance)),
        _safe_query(request, q_node_network_rx(instance)),
        _safe_query(request, q_node_network_tx(instance)),
        _safe_query(request, f'node_uname_info{{instance="{instance}"}}'),
        _safe_query(request, f'node_os_info{{instance="{instance}"}}'),
        _safe_query(request, f'node_dmi_info{{instance="{instance}"}}'),
        # ARM 平台的板卡/SoC 标识（x86 没有设备树 → 返回空，不发射该指标）
        _safe_query(request, f'node_board_info{{instance="{instance}"}}'),
        # 主机类型（虚拟机 / 开发板 / 物理机），由 collector 判定
        _safe_query(request, q_node_system_type(instance)),
        _safe_query(request, q_node_gpu_count(instance)),
        _safe_query(request, q_node_gpu_util(instance)),
        _safe_query(request, q_node_gpu_temp(instance)),
        _safe_query(request, q_node_gpu_mem_used(instance)),
        _safe_query(request, q_node_gpu_models(instance)),
        _node_flops(request, instance),
        # 昇腾 NPU：没有 NPU 的机器这些查询返回空列表，不影响其它指标
        _safe_query(request, q_node_npu_info(instance)),
        _safe_query(request, q_node_npu_count(instance)),
        _safe_query(request, f'node_npu_health{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_aicore_utilization_percent{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_aicpu_utilization_percent{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_ctrlcpu_utilization_percent{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_memory_bandwidth_utilization_percent{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_memory_capacity_bytes{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_memory_used_bytes{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_memory_utilization_percent{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_hugepages_total{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_hugepages_used{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_memory_clock_mhz{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_compute_clock_mhz{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_power_watts{{instance="{instance}"}}'),
        _safe_query(request, f'node_npu_temperature_celsius{{instance="{instance}"}}'),
        _node_npu_flops(request, instance),
        return_exceptions=True,
    )

    def _q(r) -> float | None:
        return _scalar(r) if isinstance(r, list) else None

    def _info(r) -> dict[str, str]:
        """从 *_info 元指标取标签，只保留采集器自己上报的字段。

        `__name__/instance/job/cluster/location` 由 Prometheus scrape config
        注入或属于指标本身，不属于设备信息，统一剔除。
        """
        if not isinstance(r, list) or not r:
            return {}
        out: dict[str, str] = {}
        for k, v in (r[0].get("metric") or {}).items():
            if k in ("__name__", "instance", "job", "cluster", "location"):
                continue
            out[k] = str(v)
        return out

    mem_total_v = _q(mem_total)
    mem_avail_v = _q(mem_avail)
    mem_used_v = (mem_total_v - mem_avail_v) if (mem_total_v is not None and mem_avail_v is not None) else None

    # gather 带 return_exceptions，异常会以 BaseException 对象回来，这里退回空结构
    hf = host_flops if isinstance(host_flops, dict) else {"cpu": {}, "gpu": {}}

    uname_map = _info(uname_info)

    # 同集群其他主机（用于下拉框切换）。按 instance 排序。
    cluster_host_rows = [
        {
            "instance": (t.get("labels") or {}).get("instance", ""),
            "health": t.get("health") or "unknown",
        }
        for t in node_targets
        if (t.get("labels") or {}).get("cluster") == cid
        and (t.get("labels") or {}).get("instance")
    ]
    # 主机名：端口映射下同 IP 多台服务器，下拉框只显示 IP 会分不清
    cluster_hostnames = await _node_hostnames(
        request, [h["instance"] for h in cluster_host_rows]
    )

    # 扩展明细查询（load5/15、内存构成、Swap、文件系统、网卡速率、温度区、逐卡 GPU）
    fs_filter = 'fstype!~"tmpfs|devtmpfs|overlay|squashfs|ramfs|proc|sysfs|cgroup.*|autofs|fuse.*|hugetlbfs|mqueue|debugfs|tracefs|securityfs|bpf|pstore|configfs|fusectl|binfmt_misc|efivarfs"'
    extra = await asyncio.gather(
        _safe_query(request, f'node_load5{{instance="{instance}"}}'),
        _safe_query(request, f'node_load15{{instance="{instance}"}}'),
        _safe_query(request, f'node_procs_blocked{{instance="{instance}"}}'),
        _safe_query(request, f'node_memory_MemFree_bytes{{instance="{instance}"}}'),
        _safe_query(request, f'node_memory_SwapTotal_bytes{{instance="{instance}"}}'),
        _safe_query(request, f'node_memory_SwapFree_bytes{{instance="{instance}"}}'),
        _safe_query(request, f'node_filesystem_size_bytes{{instance="{instance}",{fs_filter}}}'),
        _safe_query(request, f'node_filesystem_avail_bytes{{instance="{instance}",{fs_filter}}}'),
        _safe_query(request, f'sum by (interface) (rate(node_network_receive_bytes_total{{instance="{instance}"}}[5m]))'),
        _safe_query(request, f'sum by (interface) (rate(node_network_transmit_bytes_total{{instance="{instance}"}}[5m]))'),
        _safe_query(request, f'node_thermal_zone_temp{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_GPU_UTIL{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_GPU_TEMP{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_FB_USED{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_FB_FREE{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_POWER_USAGE{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_SM_CLOCK{{instance="{instance}"}}'),
        _safe_query(request, f'DCGM_FI_DEV_MEM_CLOCK{{instance="{instance}"}}'),
        return_exceptions=True,
    )

    def _ex_scalar(i: int) -> float | None:
        r = extra[i]
        return _scalar(r) if isinstance(r, list) else None

    def _ex_list(i: int) -> list[dict[str, Any]]:
        r = extra[i]
        return [x for x in r if isinstance(x, dict)] if isinstance(r, list) else []

    # 文件系统：按 mountpoint 合并 size / avail；磁盘总量按唯一块设备去重累加，
    # 避免同一块设备上的绑定挂载被重复计入。
    fs_size_by_mp: dict[str, tuple[float, dict[str, str]]] = {}
    for r in _ex_list(6):
        m = r.get("metric") or {}
        mp = m.get("mountpoint") or ""
        sz = _scalar([r])
        if mp and sz is not None and sz > 0:
            fs_size_by_mp[mp] = (sz, m)
    fs_avail_by_mp: dict[str, float] = {}
    for r in _ex_list(7):
        m = r.get("metric") or {}
        mp = m.get("mountpoint") or ""
        av = _scalar([r])
        if mp and av is not None:
            fs_avail_by_mp[mp] = av
    filesystems: list[dict[str, Any]] = []
    for mp in sorted(fs_size_by_mp.keys()):
        sz, m = fs_size_by_mp[mp]
        av = fs_avail_by_mp.get(mp)
        used = (sz - av) if av is not None else None
        filesystems.append({
            "mountpoint": mp,
            "device": m.get("device") or "",
            "fstype": m.get("fstype") or "",
            "size_bytes": int(sz),
            "avail_bytes": int(av) if av is not None else None,
            "used_bytes": int(used) if used is not None else None,
            "used_pct": _round_pct(used / sz) if (used is not None and sz > 0) else None,
        })
    # 唯一块设备容量（真实磁盘总空间，不重复计同一设备的多个挂载点）
    dev_seen: dict[str, tuple[float, float]] = {}
    for mp, (sz, m) in fs_size_by_mp.items():
        dev = m.get("device") or mp
        av = fs_avail_by_mp.get(mp)
        prev = dev_seen.get(dev)
        if prev is None or sz > prev[0]:
            dev_seen[dev] = (sz, av if av is not None else (prev[1] if prev else 0.0))
    disk_total_v = sum(s for s, _ in dev_seen.values()) if dev_seen else None
    disk_avail_v = sum(a for _, a in dev_seen.values()) if dev_seen else None
    disk_used_v = (disk_total_v - disk_avail_v) if (disk_total_v is not None and disk_avail_v is not None) else None

    # 网卡速率：按 interface 合并 rx / tx
    rx_map = _scalar_map(extra[8] if isinstance(extra[8], list) else [], "interface")
    tx_map = _scalar_map(extra[9] if isinstance(extra[9], list) else [], "interface")
    interfaces = [
        {"interface": k, "rx_bps": _round(rx_map.get(k), 1), "tx_bps": _round(tx_map.get(k), 1)}
        for k in sorted(set(rx_map) | set(tx_map),
                        key=lambda k: -(rx_map.get(k, 0) + tx_map.get(k, 0)))
    ][:12]

    # 温度分区明细
    thermal_zones = []
    for r in _ex_list(10):
        m = r.get("metric") or {}
        t = _scalar([r])
        thermal_zones.append({
            "zone": m.get("zone", ""),
            "type": m.get("type", ""),
            "temp_c": _round(t, 1),
        })
    thermal_zones.sort(key=lambda z: z["temp_c"] if z["temp_c"] is not None else -1, reverse=True)

    # 逐卡 GPU 明细：按标签 gpu（卡序号）合并 DCGM 指标
    dcgm_keys = ("util", "temp", "used", "free", "power", "sm", "memclk")
    dcgm_maps: dict[str, dict[str, tuple[str, float]]] = {k: {} for k in dcgm_keys}
    model_by_gpu: dict[str, str] = {}
    for key, idx in zip(dcgm_keys, (11, 12, 13, 14, 15, 16, 17)):
        for r in _ex_list(idx):
            m = r.get("metric") or {}
            gkey = m.get("gpu")
            v = _scalar([r])
            if gkey is None or v is None:
                continue
            gk = str(gkey)
            if m.get("modelName"):
                model_by_gpu[gk] = str(m["modelName"])
            dcgm_maps[key][gk] = (m.get("modelName") or "", v)
    fb_free_total = sum(v for _, v in dcgm_maps["free"].values()) if dcgm_maps["free"] else None
    gpus_list: list[dict[str, Any]] = []
    for gk in sorted(model_by_gpu.keys() | set().union(*(dcgm_maps[k].keys() for k in dcgm_keys)), key=lambda x: (len(x), x)):
        def _gv(k: str) -> float | None:
            return dcgm_maps[k].get(gk, ("", None))[1]
        mu, mf = _gv("used"), _gv("free")
        tot_mib = (mu + mf) if (mu is not None and mf is not None) else None
        pw = _gv("power")
        gpus_list.append({
            "index": gk,
            "model": model_by_gpu.get(gk, ""),
            "util": _round(_gv("util"), 1),
            "temp_c": _round(_gv("temp"), 1),
            "mem_used_mib": _round(mu, 1),
            "mem_total_mib": _round(tot_mib, 1),
            "mem_util": _round_pct(mu / tot_mib) if (mu is not None and tot_mib) else None,
            # DCGM_FI_DEV_POWER_USAGE 单位为 mW（见 collector/METRICS.md），÷1000 转 W
            "power_w": _round(pw / 1000, 1) if pw is not None else None,
            "sm_clock_mhz": _round(_gv("sm"), 0),
            "mem_clock_mhz": _round(_gv("memclk"), 0),
        })

    swap_tot_v = _ex_scalar(4)
    swap_free_v = _ex_scalar(5)

    payload = {
        "instance": instance,
        # 主机名来自 node_uname_info{nodename=...}，同 IP 不同端口下用它区分
        "hostname": uname_map.get("nodename", ""),
        "job": labels.get("job", ""),
        "cluster_id": cid,
        "cluster_name": cluster.get("name", cid),
        "province": cluster.get("province", ""),
        "health": target.get("health") or "unknown",
        "last_scrape": target.get("lastScrape"),
        "last_error": target.get("lastError"),

        # 实时指标
        "cpu_usage": _round_pct(_q(cpu)),
        "cpu_cores": int(_q(cpu_cores)) if _q(cpu_cores) is not None else None,
        "load1": _round(_q(load1), 2),
        "load5": _round(_ex_scalar(0), 2),
        "load15": _round(_ex_scalar(1), 2),
        "procs_blocked": (int(_ex_scalar(2)) if _ex_scalar(2) is not None else None),
        "mem_total_bytes": int(mem_total_v) if mem_total_v is not None else None,
        "mem_avail_bytes": int(mem_avail_v) if mem_avail_v is not None else None,
        "mem_free_bytes": (int(_ex_scalar(3)) if _ex_scalar(3) is not None else None),
        "mem_used_bytes": int(mem_used_v) if mem_used_v is not None else None,
        "mem_usage": _round_pct(mem_used_v / mem_total_v) if (mem_used_v is not None and mem_total_v) else None,
        "swap_total_bytes": int(swap_tot_v) if swap_tot_v is not None else None,
        "swap_free_bytes": int(swap_free_v) if swap_free_v is not None else None,
        "max_temp_c": _round(_q(max_temp), 1),
        "thermal_zones": thermal_zones,
        "procs_running": int(_q(procs)) if _q(procs) is not None else None,
        "boot_time": int(_q(boot_time)) if _q(boot_time) is not None else None,
        "disk_io_bytes_per_sec": _round(_q(disk_io), 0),
        "disk_total_bytes": int(disk_total_v) if disk_total_v is not None else (int(_q(disk_size)) if _q(disk_size) is not None else None),
        "disk_avail_bytes": int(disk_avail_v) if disk_avail_v is not None else None,
        "disk_usage_pct": _round_pct(disk_used_v / disk_total_v) if (disk_used_v is not None and disk_total_v) else None,
        "filesystems": filesystems,
        "interfaces": interfaces,
        "net_rx_bytes_per_sec": _round(_q(net_rx), 0),
        "net_tx_bytes_per_sec": _round(_q(net_tx), 0),

        # GPU
        "gpu_count": int(_q(gpu_count)) if _q(gpu_count) is not None else 0,
        "gpu_util": _round(_q(gpu_util), 1),
        "gpu_max_temp_c": _round(_q(gpu_temp), 1),
        "gpu_mem_used_mib": _round(_q(gpu_mem_used), 0),
        "gpu_mem_total_mib": (_round(_q(gpu_mem_used) + fb_free_total, 1)
                              if (_q(gpu_mem_used) is not None and fb_free_total is not None) else None),
        "gpus": gpus_list,
        # 型号 → 卡数；同机异构卡会有多项，按卡数降序
        "gpu_models": (
            sorted(
                (
                    {
                        "model": str((r.get("metric") or {}).get("modelName") or "未知"),
                        "count": int(_scalar([r]) or 0),
                    }
                    for r in gpu_models
                    if isinstance(r, dict)
                ),
                key=lambda m: -m["count"],
            )
            if isinstance(gpu_models, list)
            else []
        ),

        # 昇腾 NPU（没有 NPU 的机器 count=0，其余字段为 null，前端据此隐藏区块）
        "npu": {
            "count": int(_q(npu_count)) if _q(npu_count) is not None else 0,
            "info": _info(npu_info),
            "health": _info(npu_health),
            "aicore_util": _round(_q(npu_aicore), 1),
            "aicpu_util": _round(_q(npu_aicpu), 1),
            "ctrlcpu_util": _round(_q(npu_ctrlcpu), 1),
            "mem_bw_util": _round(_q(npu_mem_bw), 1),
            "mem_capacity_bytes": (int(_q(npu_mem_cap))
                                   if _q(npu_mem_cap) is not None else None),
            "mem_used_bytes": (int(_q(npu_mem_used))
                               if _q(npu_mem_used) is not None else None),
            "mem_util": _round(_q(npu_mem_util), 1),
            "hugepages_total": (int(_q(npu_hugepages_total))
                                if _q(npu_hugepages_total) is not None else None),
            "hugepages_used": (int(_q(npu_hugepages_used))
                               if _q(npu_hugepages_used) is not None else None),
            "mem_clock_mhz": _round(_q(npu_mem_clock), 0),
            "compute_clock_mhz": _round(_q(npu_compute_clock), 0),
            "power_watts": _round(_q(npu_power), 1),
            "temp_c": _round(_q(npu_temp), 1),
            # int8 单位是 TOPS/s（定点运算次数），fp16 是 FLOPS/s（换算值）
            "flops_peak": (npu_flops if isinstance(npu_flops, dict) else {}),
        },

        # 系统信息
        "cpu_info": _info(cpu_info),
        "uname": uname_map,
        "os": _info(os_info),
        "dmi": _info(dmi_info),
        # ARM 平台的板卡信息（model/soc/compatible）；x86 上为空 dict
        "board": _info(board_info),
        # 主机类型：virtual（虚拟机）/ board（开发板）/ physical（物理机）
        "system_type": _type_label(system_type),

        # 算力：原始 FLOPS/s，按精度分键（fp32/fp64/fp16）。
        # flops_peak 为 CPU+GPU 合计（保留兼容）；cpu/gpu 分开给出供分区展示，
        # fp16 仅 GPU Tensor 口径有。
        "cpu_flops_peak": hf["cpu"],
        "gpu_flops_peak": hf["gpu"],
        "flops_peak": _sum_flops([hf["cpu"], hf["gpu"]]),

        # 同集群其他主机（用于下拉框切换）。按 instance 排序。
        "cluster_hosts": sorted(
            [
                {
                    "instance": h["instance"],
                    "hostname": cluster_hostnames.get(h["instance"], ""),
                    "health": h["health"],
                }
                for h in cluster_host_rows
            ],
            key=lambda x: x["instance"],
        ),
    }
    return cache_response(payload, max_age=request.app.state.settings.cards_cache_s)


@router.get("/screen")
async def screen_extra(request: Request) -> JSONResponse:
    """态势总览大屏扩展信息聚合（主机形态、算力结构、SDN 控制面与链路质量排行）。

    口径说明（与 collector / QoSController 注册表严格对齐）：
    - `node_types`：按 instance 关联 `/api/v1/targets` 在线状态统计物理机/虚拟机/开发板；
      未上报 `node_system_type`（离线或旧采集器）的目标归入 `unknown`，保证 total 之和等于目标总数。
    - `compute`：CPU/GPU 浮点峰值（FLOPS/s）与 NPU 定点峰值（int8 为 TOPS/s）**分开给出**，不混加。
    - `links`：loss 为控制器 `tc` 差分**实测**丢包率（%）；delay_ms 为 netem **配置**时延；
      usage_bps / capacity_bps 分别为实测占用与 OVS link_speed（均为有向边逐条口径）。
    """
    (
        targets, sys_type_rows, cpu_flops_rows, gpu_flops_rows, npu_flops_rows,
        gpu_cnt_rows, npu_cnt_rows,
        bw_usage_rows, bw_cap_rows, rules_active_rows, rules_total_rows, rules_sla_rows,
        mcast_rows, routing_rows, uptime_rows,
        loss_rows, loss_cfg_rows, delay_rows, link_usage_rows, link_cap_rows,
    ) = await asyncio.gather(
        _list_node_targets(request),
        _safe_query(request, Q_NODE_SYSTEM_TYPE),
        _safe_query(request, "sum by (precision) (node_cpu_flops_peak)"),
        _safe_query(request, "sum by (precision) (node_gpu_flops_peak)"),
        _safe_query(request, "sum by (precision) (node_npu_flops_peak)"),
        _safe_query(request, "count(DCGM_FI_DEV_GPU_UTIL)"),
        _safe_query(request, "count(node_npu_info)"),
        _safe_query(request, Q_LINKS_BANDWIDTH),
        _safe_query(request, Q_LINKS_CAPACITY),
        _safe_query(request, Q_RULES_ACTIVE),
        _safe_query(request, "qos_rules_total"),
        _safe_query(request, "qos_rules_with_sla"),
        _safe_query(request, "qos_multicast_groups"),
        _safe_query(request, "sum(rate(qos_routing_decisions_total[5m]))"),
        _safe_query(request, "qos_controller_uptime_seconds"),
        _safe_query(request, Q_LINKS_LOSS),
        _safe_query(request, Q_LINKS_LOSS_CONFIGURED),
        _safe_query(request, Q_LINKS_QUALITY),
        _safe_query(request, "qos_link_bandwidth_usage_bits"),
        _safe_query(request, Q_LINKS_CAPACITY_PER_LINK),
        return_exceptions=True,
    )

    inst_types = _system_type_map(sys_type_rows)
    node_types: dict[str, dict[str, int]] = {
        "physical": {"total": 0, "online": 0},
        "virtual": {"total": 0, "online": 0},
        "board": {"total": 0, "online": 0},
        "unknown": {"total": 0, "online": 0},
    }
    for t in targets if isinstance(targets, list) else []:
        labels = (t or {}).get("labels") or {}
        inst = labels.get("instance", "")
        tp = inst_types.get(inst, "unknown")
        if tp not in node_types:
            tp = "unknown"
        node_types[tp]["total"] += 1
        if (t or {}).get("health") == "up":
            node_types[tp]["online"] += 1

    def _prec_map(rows: Any) -> dict[str, float]:
        out: dict[str, float] = {}
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            p = (r.get("metric") or {}).get("precision")
            v = _scalar([r])
            if p and v is not None:
                out[p] = out.get(p, 0.0) + v
        return out

    npu_prec = _prec_map(npu_flops_rows)

    # 逐链路合并：src_dpid / dst_dpid 在拓扑脚本里是交换机名（如 A4、N1）
    links_map: dict[tuple[str, str], dict[str, Any]] = {}

    def _fill_links(rows: Any, field: str) -> None:
        for r in rows if isinstance(rows, list) else []:
            if not isinstance(r, dict):
                continue
            m = r.get("metric") or {}
            src, dst = m.get("src_dpid", ""), m.get("dst_dpid", "")
            v = _scalar([r])
            if not src or not dst or v is None:
                continue
            row = links_map.setdefault((src, dst), {
                "source": src, "target": dst, "loss": None, "loss_configured": None,
                "delay_ms": None, "usage_bps": None, "capacity_bps": None,
            })
            row[field] = _round(v, 3 if field.startswith("loss") else 2)

    _fill_links(loss_rows, "loss")
    _fill_links(loss_cfg_rows, "loss_configured")
    _fill_links(delay_rows, "delay_ms")
    _fill_links(link_usage_rows, "usage_bps")
    _fill_links(link_cap_rows, "capacity_bps")

    all_links = list(links_map.values())
    loss_known = [l for l in all_links if l["loss"] is not None]
    loss_known.sort(key=lambda l: -l["loss"])
    loss_over_1pct = sum(1 for l in loss_known if l["loss"] > 1.0)

    payload = {
        "clusters_total": len(request.app.state.cluster_meta or {}),
        "node_types": node_types,
        "compute": {
            "cpu_flops": _prec_map(cpu_flops_rows),
            "gpu_flops": _prec_map(gpu_flops_rows),
            "npu_flops": npu_prec,  # int8: ops/s (TOPS)，fp16: FLOPS/s
            "gpu_cards": (int(_scalar(gpu_cnt_rows)) if _scalar(gpu_cnt_rows) is not None else None),
            "npu_cards": (int(_scalar(npu_cnt_rows)) if _scalar(npu_cnt_rows) is not None else None),
        },
        "network": {
            "usage_bps": _scalar(bw_usage_rows),
            "capacity_bps": _scalar(bw_cap_rows),
            "rules_active": _scalar(rules_active_rows),
            "rules_total": _scalar(rules_total_rows),
            "rules_sla": _scalar(rules_sla_rows),
            "multicast_groups": _scalar(mcast_rows),
            "routing_rate": _round(_scalar(routing_rows), 2),
            "controller_uptime_s": _round(_scalar(uptime_rows), 0),
            "links_count": len(all_links) if all_links else None,
            "loss_over_1pct": loss_over_1pct if loss_known else None,
            "top_loss_links": loss_known[:5],
        },
    }
    return cache_response(payload, max_age=request.app.state.settings.cards_cache_s)
