"""PromQL 常量与集群元数据加载。"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


# ===== Dashboard 9 个指标卡 =====
# 集群数 / 总节点数 / 在线节点数 由 `/api/v1/targets` 推导（PrometheusClient.targets），
# 不再用 PromQL（up{job=~"node-.*"} 系列）。
Q_CPU_CORES = "sum(node_cpu_cores)"
Q_MEMORY_TOTAL = "sum(node_memory_MemTotal_bytes)"
Q_SWITCHES = "qos_switches_count"
Q_LINKS = "qos_links_count"
Q_HOSTS = "qos_hosts_count"
Q_PACKET_IN = "sum(qos_switch_packet_in_total)"


# ===== 地图数据 =====
# 各集群在线节点数与集群列表均由 /api/v1/targets 推导（PrometheusClient.targets），
# 不再用 PromQL（up{job=~"node-.*"} 系列）。


# ===== 网络趋势（24h，5m 步进）=====
# 源指标为 bytes/s：×8 转 bits/s、÷1e6 转 Mbps，与 dashboard 的 Mbps 口径一致。
# 入向与出向分两条：早先把出向写成「入向 × 随机系数」，那是编的。
Q_BANDWIDTH_RX_RANGE = "sum(rate(node_network_receive_bytes_total[5m])) * 8 / 1000000"
Q_BANDWIDTH_TX_RANGE = "sum(rate(node_network_transmit_bytes_total[5m])) * 8 / 1000000"


# ===== 网络链路质量 =====
# 由 QoSController 的 /metrics 暴露，链路双向各上报一条 series。
# 注意标签名是 src_dpid/dst_dpid，不是 source/target。
#
# qos_link_delay_ms 是 netem 的**配置时延**（被动采集拿不到 RTT，
# 实测时延需要主动探测，尚未实现）——消费时别当成实测值。
Q_LINKS_QUALITY = "qos_link_delay_ms"
# qos_link_loss_percent 是**实测**丢包率（控制器用 tc -s 累计计数差分算出）。
Q_LINKS_LOSS = "qos_link_loss_percent"
# netem 的**配置**丢包率，与实测值对照可验证损伤是否真的生效。
Q_LINKS_LOSS_CONFIGURED = "qos_link_loss_configured_percent"
# 带宽占用（bit/s）：单向 src→dst 的实测吞吐，对全部有向边求和即
# 「每条物理链路的双向总流量」。
Q_LINKS_BANDWIDTH = "sum(qos_link_bandwidth_usage_bits)"
# 链路额定速率（bit/s）：来自 OVS Interface 的 link_speed，同样对有向边求和。
# 与上一条口径一致（都是「全部有向边之和」），两者相除即网络平均利用率。
Q_LINKS_CAPACITY = "sum(qos_link_capacity_bits)"

# 逐条链路的额定速率（**不聚合**）。`sum(...)` 会把 src_dpid/dst_dpid 标签
# 聚合掉，只剩一个无标签的总量；而 /api/metrics/links 需要按 (src,dst) 拆开
# 填 capacity_bps，聚合后的结果匹配不上 → 每条链路的 capacity_bps 都是 null。
# Q_LINKS_CAPACITY（求和）留给 QoS 端点的「带宽余量」维度用。
Q_LINKS_CAPACITY_PER_LINK = "qos_link_capacity_bits"


# ===== 告警事件 =====
Q_EVENTS = "ALERTS"

# ===== QoS 评分雷达 =====
# qos_rules_active：控制器当前生效的 QoS/DSCP 策略条数。目前恒为 0
# （策略尚未下发），只作「抗扰动」维度的旁证，不参与计分。
Q_RULES_ACTIVE = "qos_rules_active"

# 「抗扰动」维度用主机侧 TCP 异常计数器作代理（无真正的攻击检测指标）。
# 来源：collector 从 /proc/net/snmp 与 /proc/net/netstat 读取，平铺成
# node_snmp_<Proto>_<Field> / node_netstat_<Proto>_<Field> 上报，均为累计值，
# 取 rate() 得每秒发生率。9 个节点 target 全部覆盖。
#
# 口径：
# - 连接失败   AttemptFails：TCP 连接尝试被拒（端口不可达、探测/扫描）
# - 新建连接   ActiveOpens（客户端主动）+ PassiveOpens（服务端被动）
# - 监听丢弃   TcpExt.ListenDrops：内核 accept 队列溢出丢连接，连接洪泛直证
# - 无路由报文 IpExt.InNoRoutes：无可用路由的报文，扫描/路由误配迹象
Q_SEC_CONN_FAILS = "sum(rate(node_snmp_Tcp_AttemptFails[5m]))"
Q_SEC_CONN_OPENS = (
    "sum(rate(node_snmp_Tcp_ActiveOpens[5m]))"
    " + sum(rate(node_snmp_Tcp_PassiveOpens[5m]))"
)
Q_SEC_LISTEN_DROPS = "sum(rate(node_netstat_TcpExt_ListenDrops[5m]))"
Q_SEC_NO_ROUTES = "sum(rate(node_netstat_IpExt_InNoRoutes[5m]))"
# SYN 重传不参与计分（它是链路丢包的表征，已由「丢包率」维度覆盖），
# 只在维度说明里作旁证展示。
Q_SEC_SYN_RETRANS = "sum(rate(node_netstat_TcpExt_TCPSynRetrans[5m]))"


# ===== 资源管控中心页面 PromQL 模板 =====
# collector 暴露的指标命名遵循 Prometheus node_exporter 风格：
#   node_cpu_seconds_total{mode="..."}      CPU 各模式累计秒（全核心聚合，无 cpu 标签）
#   node_cpu_cores                          CPU 核心数（collector 新增，替代按 cpu 标签 count）
#   node_cpu_info{model_name,max_mhz,min_mhz,sockets,cores_per_socket,
#                 physical_cores,threads_per_core}   CPU 型号/频率/拓扑（全 1 条 series）
#   node_memory_MemTotal_bytes / MemAvailable_bytes / MemFree_bytes
#   node_load1 / node_load5 / node_load15
#   node_filesystem_size_bytes / node_filesystem_avail_bytes
#   node_thermal_zone_temp{zone, type}
#   node_network_receive_bytes_total / node_network_transmit_bytes_total
#   node_uname_info{...} / node_os_info{...} / node_dmi_info{...}
#   node_procs_running / node_procs_blocked / node_boot_time_seconds
#
# scrape 配置会注入 labels.cluster（每个节点归到自己的集群）和 labels.instance。
# 集群聚合用 `by(cluster)`，节点级过滤用 `{instance="..."}` 或 `{cluster="..."}`。


def _cpu_usage_expr(selector: str, group_by: str) -> str:
    """按给定分组计算 CPU 使用率的 PromQL（值域 [0, 1]）。

    公式：clamp(1 - rate(idle) / sum(rate(all modes)), 0, 1)，窗口 [1m]。

    **为什么分母是「全模式 rate 之和」而不是固定核数 `node_cpu_cores`**：
    虚拟机/动态节拍内核的 `/proc/stat` 存在单周期记账漏记/补记（jiffies fold）——
    实测 15s 内 48 核机器的 idle 增量一度达 770.76 核·秒（折合 51.38 核，超出物理核数），
    另一时刻 32 核机器全模式合计仅累加 232 核·秒（应为 ~480 核·秒），相邻周期又对冲恢复。
    用固定核数做分母时，共模的记账突跳会把「1 - idle/cores」推成负值（实测 -2%~-3.7%），
    漏记区间还会虚报 70%~81% 的假性 CPU 尖刺。改用同一窗口的全模式速率之和作分母后，
    共模缩放抵消（分子分母同步增减，比值仍落在 [0,1]）；外层再 clamp 兜底极端情况。
    `iowait` 计入分母（忙碌），与 top / node_exporter 口径一致。
    """
    idle = f'sum by ({group_by}) (rate(node_cpu_seconds_total{{{selector},mode="idle"}}[1m]))'
    total = f'sum by ({group_by}) (rate(node_cpu_seconds_total{{{selector}}}[1m]))'
    return f'clamp(1 - ({idle} / on({group_by}) {total}), 0, 1)'


def q_cluster_cpu_usage(cluster_id: str) -> str:
    """集群 CPU 平均使用率（各节点使用率的均值，0~1，1m 窗口）。"""
    expr = _cpu_usage_expr(f'cluster="{cluster_id}"', "cluster, instance")
    return f"avg by (cluster) ({expr})"

def q_cluster_nodes_cpu_usage(cluster_id: str) -> str:
    """集群内每个节点各自的 CPU 使用率（标签含 cluster、instance，值域 0~1）。"""
    return _cpu_usage_expr(f'cluster="{cluster_id}"', "cluster, instance")


def q_cluster_mem_usage(cluster_id: str) -> str:
    """集群内存使用率：1 - MemAvailable / MemTotal。"""
    return (
        f'avg by(cluster) (1 - '
        f'node_memory_MemAvailable_bytes{{cluster="{cluster_id}"}}'
        f'/ node_memory_MemTotal_bytes{{cluster="{cluster_id}"}})'
    )


def q_cluster_load(cluster_id: str) -> str:
    """集群 1 分钟负载均值。"""
    return f'avg by(cluster) (node_load1{{cluster="{cluster_id}"}})'


def q_cluster_cpu_cores(cluster_id: str) -> str:
    """集群 CPU 核心总数（各节点 cores 之和）。"""
    return f'sum by(cluster) (node_cpu_cores{{cluster="{cluster_id}"}})'


def q_cluster_mem_total(cluster_id: str) -> str:
    """集群内存总字节数。"""
    return f'sum by(cluster) (node_memory_MemTotal_bytes{{cluster="{cluster_id}"}})'


def q_cluster_max_temp(cluster_id: str) -> str:
    """集群最高温度（°C）。"""
    return f'max by(cluster) (node_thermal_zone_temp{{cluster="{cluster_id}"}})'


def q_node_cpu_cores(instance: str) -> str:
    """单节点 CPU 核心数。"""
    return f'node_cpu_cores{{instance="{instance}"}}'


def q_node_disk_size(instance: str) -> str:
    """单节点所有挂载点文件系统总容量（bytes）。"""
    return (
        f'sum(node_filesystem_size_bytes{{instance="{instance}",mountpoint!=""}})'
    )


def q_node_cpu_usage(instance: str) -> str:
    """单节点 CPU 平均使用率（0~1，1m 窗口；口径见 _cpu_usage_expr）。"""
    return _cpu_usage_expr(f'instance="{instance}"', 'instance')

def q_node_load1(instance: str) -> str:
    return f'node_load1{{instance="{instance}"}}'


def q_node_mem_total(instance: str) -> str:
    return f'node_memory_MemTotal_bytes{{instance="{instance}"}}'


def q_node_mem_avail(instance: str) -> str:
    return f'node_memory_MemAvailable_bytes{{instance="{instance}"}}'


def q_node_procs_running(instance: str) -> str:
    return f'node_procs_running{{instance="{instance}"}}'


def q_node_boot_time(instance: str) -> str:
    return f'node_boot_time_seconds{{instance="{instance}"}}'


def q_node_max_temp(instance: str) -> str:
    return f'max(node_thermal_zone_temp{{instance="{instance}"}})'


def q_node_disk_total(instance: str) -> str:
    """单节点所有块设备读取+写入速率（bytes/s, 5m 窗口）— 反映磁盘 IO 繁忙程度。"""
    return (
        f'sum(rate(node_disk_read_bytes_total{{instance="{instance}"}}[5m]))'
        f' + sum(rate(node_disk_written_bytes_total{{instance="{instance}"}}[5m]))'
    )


def q_node_network_rx(instance: str) -> str:
    return f'sum(rate(node_network_receive_bytes_total{{instance="{instance}"}}[5m]))'


def q_node_network_tx(instance: str) -> str:
    return f'sum(rate(node_network_transmit_bytes_total{{instance="{instance}"}}[5m]))'


# ===== GPU（DCGM_FI_DEV_*，由 collector/gpu_collector.py 上报）=====
# collector 暴露的 GPU 指标命名遵循 DCGM 标准，标签含 gpu/UUID/pci_bus_id/device/
# modelName/hostname/DCGM_FI_DRIVER_VERSION。集群聚合需要 scrape config 注入 cluster
# 标签；未注入则返回空，调用端按 null 展示。
# 单机 GPU 卡数用 `count by(cluster) (DCGM_FI_DEV_GPU_UTIL)`：每张卡至少上报一个 GPU_UTIL
# 时间序列，因此计数即 GPU 卡数。利用率/温度用 `avg` / `max`。
# 节点级过滤用 instance；要求 scrape 把 instance 注入到 DCGM 指标，否则走 hostname 兜底。

Q_GPU_UTIL = "DCGM_FI_DEV_GPU_UTIL"
Q_GPU_TEMP = "DCGM_FI_DEV_GPU_TEMP"
Q_GPU_MEM_USED = "DCGM_FI_DEV_FB_USED"
Q_GPU_MEM_TOTAL = "DCGM_FI_DEV_FB_FREE"  # 仅 free 不够；总显存需另行计算；用 used + free 兜底

GPU_DEVICE_INFO = "DCGM_FI_DEV_GPU_UTIL"  # 占位：实际型号需 modelName 标签


def q_cluster_gpu_count(cluster_id: str) -> str:
    """集群 GPU 卡数（按 cluster 标签分组计数）。"""
    return f'count by(cluster) (DCGM_FI_DEV_GPU_UTIL{{cluster="{cluster_id}"}})'


def q_cluster_gpu_util(cluster_id: str) -> str:
    """集群 GPU 平均利用率（%）。"""
    return f'avg by(cluster) (DCGM_FI_DEV_GPU_UTIL{{cluster="{cluster_id}"}})'


def q_cluster_gpu_temp(cluster_id: str) -> str:
    """集群 GPU 最高温度（°C）。"""
    return f'max by(cluster) (DCGM_FI_DEV_GPU_TEMP{{cluster="{cluster_id}"}})'


def q_node_gpu_count(instance: str) -> str:
    """单节点 GPU 卡数。"""
    return f'count(DCGM_FI_DEV_GPU_UTIL{{instance="{instance}"}})'


def q_node_gpu_models(instance: str) -> str:
    """单节点 GPU 型号 → 卡数。

    collector 的 DCGM 指标带 `modelName` 标签（来自 nvmlDeviceGetName），
    按型号分组计数即可得到「型号: 卡数」，同机异构卡会返回多条。
    """
    return f'count by(modelName) (DCGM_FI_DEV_GPU_UTIL{{instance="{instance}"}})'


def q_node_gpu_util(instance: str) -> str:
    """单节点 GPU 平均利用率（%）。"""
    return f'avg(DCGM_FI_DEV_GPU_UTIL{{instance="{instance}"}})'


def q_node_gpu_temp(instance: str) -> str:
    """单节点 GPU 最高温度（°C）。"""
    return f'max(DCGM_FI_DEV_GPU_TEMP{{instance="{instance}"}})'


def q_node_gpu_mem_used(instance: str) -> str:
    """单节点 GPU 显存已用总量（MiB）。"""
    return f'sum(DCGM_FI_DEV_FB_USED{{instance="{instance}"}})'


# ===== 算力（FLOPS）=====
# collector 按硬件规格发布峰值算力（静态装机容量，非时序量）：
#   node_cpu_flops_peak{precision="fp32"|"fp64"}          CPU 基础频率 × 物理核数 × SIMD 吞吐
#   node_gpu_flops_peak{precision=...,gpu=...,modelName=...}  型号规格表查得的单卡峰值
# 用 precision 标签而非 _fp32/_fp64 独立指标名，这样 sum by(cluster, precision)
# 一条查询就能同时聚合三种口径。「已用算力」不采集，由 peak × 利用率在后端算出。
#
# CPU 与 GPU 的相加放在 Python 里做，不写进 PromQL：两族指标标签集不同
# （GPU 多了 gpu/UUID/modelName/pci_bus_id），跨族相加要写 on(instance) group_left()，
# 极易写错且错得静默。

FLOPS_PRECISIONS = ("fp32", "fp64", "fp16")


def q_node_cpu_flops_peak(instance: str, precision: str) -> str:
    """单节点 CPU 峰值算力（FLOPS/s）。"""
    return f'node_cpu_flops_peak{{instance="{instance}",precision="{precision}"}}'


def q_node_gpu_flops_peak(instance: str, precision: str) -> str:
    """单节点全部 GPU 卡的峰值算力合计（FLOPS/s）。"""
    return f'sum(node_gpu_flops_peak{{instance="{instance}",precision="{precision}"}})'


def q_cluster_cpu_flops_peak(precision: str) -> str:
    """集群 CPU 峰值算力合计（FLOPS/s）。"""
    return f'sum by(cluster) (node_cpu_flops_peak{{precision="{precision}"}})'


def q_cluster_gpu_flops_peak(precision: str) -> str:
    """集群全部节点 GPU 峰值算力合计（FLOPS/s）。"""
    return f'sum by(cluster) (node_gpu_flops_peak{{precision="{precision}"}})'


# ---------------------------------------------------------------------------
# 昇腾 NPU（node_npu_*）
# ---------------------------------------------------------------------------
# 昇腾板卡（例：Orange Pi Ai Pro 20T / Ascend 310B1 / Atlas 200I A2）的算力
# 主体在 NPU 上，collector 侧由 CANN 的 npu-smi 提供，详见 collector/METRICS.md。
#
# **NPU 的 int8 峰值与 CPU/GPU 的 FLOPS 不是同一量纲**：int8 是定点运算
# 次数/s（TOPS，8 TOPS = 8e12），fp16 虽同为 FLOPS/s 但由 int8 换算而来。
# 因此 NPU 算力**单独统计**，不并入 `flops_peak`（CPU+GPU 的和）。

Q_NPU_INFO = "node_npu_info"
Q_NPU_HEALTH = "node_npu_health"
Q_NPU_AICORE_UTIL = "node_npu_aicore_utilization_percent"
Q_NPU_AICPU_UTIL = "node_npu_aicpu_utilization_percent"
Q_NPU_CTRLCPU_UTIL = "node_npu_ctrlcpu_utilization_percent"
Q_NPU_MEM_BW_UTIL = "node_npu_memory_bandwidth_utilization_percent"
Q_NPU_MEM_CAPACITY = "node_npu_memory_capacity_bytes"
Q_NPU_MEM_USED = "node_npu_memory_used_bytes"
Q_NPU_MEM_UTIL = "node_npu_memory_utilization_percent"
Q_NPU_HUGEPAGES_TOTAL = "node_npu_hugepages_total"
Q_NPU_HUGEPAGES_USED = "node_npu_hugepages_used"
Q_NPU_MEM_CLOCK = "node_npu_memory_clock_mhz"
Q_NPU_COMPUTE_CLOCK = "node_npu_compute_clock_mhz"
Q_NPU_POWER = "node_npu_power_watts"
Q_NPU_TEMP = "node_npu_temperature_celsius"
Q_NPU_FLOPS_PEAK = "node_npu_flops_peak"

# NPU 算力的精度口径。int8 是设备直接上报的，fp16 由其换算而来。
NPU_PRECISIONS = ("int8", "fp16")


# 主机类型（虚拟机 / 开发板 / 物理机），由 collector 判定并以 type 标签上报。
# 取值：virtual（虚拟机）/ board（开发板）/ physical（物理机）。
Q_NODE_SYSTEM_TYPE = "node_system_type"


def q_node_system_type(instance: str) -> str:
    """单节点的主机类型（值恒为 1，类型在 type 标签里）。"""
    return f'node_system_type{{instance="{instance}"}}'


def q_node_npu_info(instance: str) -> str:
    """单节点 NPU 身份信息（标签承载型号/产品型/板卡 ID）。"""
    return f'node_npu_info{{instance="{instance}"}}'


def q_node_npu_count(instance: str) -> str:
    """单节点 NPU 芯片数。"""
    return f'count(node_npu_info{{instance="{instance}"}})'


def q_node_npu_flops_peak(instance: str, precision: str) -> str:
    """单节点 NPU 峰值算力（int8: TOPS/s；fp16: FLOPS/s）。"""
    return f'node_npu_flops_peak{{instance="{instance}",precision="{precision}"}}'


def q_cluster_npu_count(cluster_id: str) -> str:
    """集群 NPU 芯片数。"""
    return f'count by(cluster) (node_npu_info{{cluster="{cluster_id}"}})'


def q_cluster_npu_util(cluster_id: str) -> str:
    """集群 NPU 平均 AI Core 利用率（%）。"""
    return (f'avg by(cluster) '
            f'(node_npu_aicore_utilization_percent{{cluster="{cluster_id}"}})')


def q_cluster_npu_flops_peak(cluster_id: str, precision: str) -> str:
    """集群 NPU 峰值算力合计（int8: TOPS/s；fp16: FLOPS/s）。"""
    return (f'sum by(cluster) '
            f'(node_npu_flops_peak{{cluster="{cluster_id}",precision="{precision}"}})')


def load_cluster_locations(path: str | Path) -> dict[str, dict[str, Any]]:
    """加载集群元数据 → {cluster_id: {name, province, location, ...}}。

    若文件不存在或解析失败，返回空字典（地图降级为无坐标散点）。
    """
    p = Path(path)
    if not p.exists():
        logger.warning("集群元数据文件不存在: %s（集群列表/地图元数据将为空）", p)
        return {}
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        logger.warning("集群元数据 YAML 解析失败（文件 %s，错误: %s）——请检查冒号后是否有空格、缩进是否正确", p, e)
        return {}
    clusters = {c["id"]: c for c in data.get("clusters", []) if isinstance(c, dict) and "id" in c}
    logger.info("已加载集群元数据 %d 个（%s）: %s", len(clusters), p, ",".join(clusters.keys()))
    return clusters
