#!/usr/bin/env python3
"""昇腾 NPU 指标采集（Ascend / CANN）。

华为昇腾板卡（例：Orange Pi Ai Pro 20T，SoC `hisilicon,ascend610`，
NPU 芯片 `310B1`，产品型 `Atlas 200I A2`）的算力在 NPU 而不是 CPU 上。
采集走 CANN 自带的 `npu-smi` 工具，输出 `node_npu_*` 指标。

**`npu-smi` 是可选依赖**：命令不存在时本采集器降级为空输出，主机侧的
`node_*` 指标照常上报（与 GPU 侧 `pynvml` 的处理方式一致）。

## 命令调用

`npu-smi info` 的输出分两种形态：

- 不带参数 → 一张 ASCII 表格（列位置固定，解析脆弱）
- `npu-smi info -t <type> -i <npu> -c <chip>` → **键值对**形态，每行形如
  `\tMemory Capacity(MB)            : 23673`，用第一个冒号分割即可稳定解析

因此本采集器**只用键值对形态**，不解析表格。`-t` 可选类型包括 `usages`
（利用率/内存）、`board`（芯片型号）、`product`（产品型）、`health`（健康与
错误码）、`nve-level`（**算力等级**）、`memory`（显存容量与频率）、
`temp`、`power`。

单次 `npu-smi` 调用约 0.5s，串行 8 次要 4s（Prometheus 抓取超时 10s，
但太浪费），故用线程池**并发**执行，总耗时约等于最慢的那一次。

## 算力

`npu-smi info -t nve-level` 直接给出芯片的算力等级，形如
`8T_1.0GHz` —— **8 TOPS INT8 @ 1.0GHz**，这是设备自己上报的权威值，
不需要查规格表。fp16 由 int8 按 2:1 换算（每条 fp16 运算需 2 次 int8
运算），属换算值。

指标含义见 `METRICS.md`。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from promtext import MetricWriter


# npu-smi 的可执行文件名。装 CANN 后在 PATH 里，或用绝对路径调用。
NPU_SMI_BIN = 'npu-smi'

# 候选安装路径。**不能只靠 PATH**：CANN 把 npu-smi 装在 /usr/local/sbin，
# 而 deploy-tool 通过非交互 SSH 启动采集器时 PATH 里通常没有 sbin 目录，
# `shutil.which` 会找不到它 → NPU 指标静默缺失。
NPU_SMI_CANDIDATES = (
    '/usr/local/sbin/npu-smi',
    '/usr/local/bin/npu-smi',
    '/usr/sbin/npu-smi',
    '/sbin/npu-smi',
    '/opt/Ascend/npu-smi',
)

# 单次 npu-smi 调用的超时（秒）。实测单次约 0.5s，超时给到 5s 足够。
NPU_SMI_TIMEOUT_S = 5.0


def _find_npu_smi() -> str:
    """定位 npu-smi 可执行文件，返回绝对路径；找不到返回空串。

    先查 PATH，再查 CANN 的常见安装位置。
    """
    found = shutil.which(NPU_SMI_BIN)
    if found:
        return found
    for path in NPU_SMI_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ''


# 是否具备 NPU 采集能力。False 表示没装 CANN / 找不到 npu-smi，
# 不影响主机指标的采集。
NPU_SMI_AVAILABLE = bool(_find_npu_smi())

# npu-smi 调用失败时只提示一次，避免每次抓取都刷屏。
_WARNED = False


# ---------------------------------------------------------------------------
# 输出解析
# ---------------------------------------------------------------------------

def _parse_kv(text: str) -> dict:
    """把 `\\tKey : Value` 形态的输出解析成 {key: value}。

    只按**第一个**冒号分割，因此值里含冒号（如 Error Information）也安全。
    """
    out: dict = {}
    for line in (text or '').splitlines():
        if ':' not in line:
            continue
        key, _, value = line.partition(':')
        key = key.strip()
        if key:
            out[key] = value.strip()
    return out


def _to_float(value: Any) -> float | None:
    """把 '37' / '8916 / 23673' / '80.0' 之类解析成浮点数；失败返回 None。"""
    if value is None:
        return None
    text = str(value).strip().split('/')[0].strip()
    if not text:
        return None
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


# nve level 形如 "8T_1.0GHz" → 8 TOPS INT8 @ 1.0GHz
_NVE_LEVEL_RE = re.compile(
    r'(?P<tops>\d+(?:\.\d+)?)\s*[Tt]\s*_\s*(?P<ghz>\d+(?:\.\d+)?)\s*[Gg][Hh][Zz]'
)


def _parse_nve_level(text: str) -> tuple:
    """解析 nve level → (INT8 TOPS, 频率 GHz)；解析不出返回 (None, None)。"""
    kv = _parse_kv(text)
    raw = kv.get('nve level', '')
    m = _NVE_LEVEL_RE.search(raw)
    if not m:
        return None, None
    try:
        return float(m.group('tops')), float(m.group('ghz'))
    except (TypeError, ValueError):
        return None, None


# ---------------------------------------------------------------------------
# 采集器
# ---------------------------------------------------------------------------

class NpuCollector:
    """昇腾 NPU 采集器。

    与 HostCollector / GpuCollector 一样，实例被所有 HTTP 线程共享，
    因此采集结果**局部组装、整体赋值**（`self._data = data`）。
    """

    def __init__(self) -> None:
        self._data: dict = {}

    # -- 底层调用 ---------------------------------------------------------

    @staticmethod
    def _run(args: list) -> str:
        """执行一次 npu-smi，返回 stdout；失败返回空串。"""
        binary = _find_npu_smi()
        if not binary:
            return ''
        try:
            proc = subprocess.run(
                [binary, 'info'] + args,
                capture_output=True,
                text=True,
                timeout=NPU_SMI_TIMEOUT_S,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._note_failure(f'{exc}')
            return ''
        if proc.returncode != 0 and not proc.stdout:
            # npu-smi 的错误信息在 stderr；记下来便于排查（如权限不足）
            self._note_failure((proc.stderr or '').strip()[:200])
        return proc.stdout or ''

    def _note_failure(self, reason: str) -> None:
        """记录一次 npu-smi 调用失败（只提示一次，避免刷屏）。"""
        global _WARNED
        if _WARNED or not reason:
            return
        _WARNED = True
        print(f'[WARN] npu-smi 调用失败：{reason}；NPU 指标（node_npu_*）将缺失。')

    def _run_parallel(self, arg_sets: list) -> list:
        """并发执行多次 npu-smi，返回与输入等长的 stdout 列表。"""
        if not arg_sets:
            return []
        with ThreadPoolExecutor(max_workers=len(arg_sets)) as pool:
            return list(pool.map(self._run, arg_sets))

    # -- 读取层 -----------------------------------------------------------

    def _collect_raw(self) -> dict:
        """并发拉取各子命令的原始输出。"""
        # 必取：利用率/内存、算力等级、芯片型号
        # 可选：产品型、健康、温度、功耗、显存频率 —— 缺了只少几个字段，
        #       不影响其它指标
        specs = [
            ['-t', 'usages', '-i', '0', '-c', '0'],
            ['-t', 'nve-level', '-i', '0', '-c', '0'],
            ['-t', 'board', '-i', '0', '-c', '0'],
            ['-t', 'product', '-i', '0', '-c', '0'],
            ['-t', 'health', '-i', '0', '-c', '0'],
            ['-t', 'temp', '-i', '0', '-c', '0'],
            ['-t', 'power', '-i', '0', '-c', '0'],
            ['-t', 'memory', '-i', '0', '-c', '0'],
        ]
        outputs = self._run_parallel(specs)
        return dict(zip([s[1] for s in specs], outputs))

    # -- 对外接口 ---------------------------------------------------------

    def collect(self) -> dict:
        """采集 NPU 指标 → dict。"""
        if not NPU_SMI_AVAILABLE:
            self._data = {}
            return self._data

        raw = self._collect_raw()
        if not any(raw.values()):
            # npu-smi 存在但一个子命令都没输出 → 设备可能不支持这些查询
            self._note_failure('npu-smi 无输出')
        usages = _parse_kv(raw.get('usages', ''))
        board = _parse_kv(raw.get('board', ''))
        product = _parse_kv(raw.get('product', ''))
        health = _parse_kv(raw.get('health', ''))
        temp = _parse_kv(raw.get('temp', ''))
        power = _parse_kv(raw.get('power', ''))
        memory = _parse_kv(raw.get('memory', ''))
        tops, ghz = _parse_nve_level(raw.get('nve-level', ''))

        # ---- 身份信息（标签承载，值恒为 1）----
        info: dict = {}
        chip_name = board.get('Chip Name', '')
        if chip_name:
            info['chip_name'] = chip_name
        chip_version = board.get('Chip Version', '')
        if chip_version:
            info['chip_version'] = chip_version
        chip_type = board.get('Chip Type', '')
        if chip_type:
            info['chip_type'] = chip_type
        product_type = product.get('Product Type', '')
        if product_type:
            info['product_type'] = product_type
        board_id = board.get('Board ID', '')
        if board_id:
            info['board_id'] = board_id
        npu_id = board.get('NPU ID', '')
        if npu_id:
            info['npu_id'] = npu_id

        # ---- 实时量 ----
        utilization = {
            'aicore': _to_float(usages.get('Aicore Usage Rate(%)')),
            'aicpu': _to_float(usages.get('Aicpu Usage Rate(%)')),
            'ctrlcpu': _to_float(usages.get('Ctrlcpu Usage Rate(%)')),
            'memory_bandwidth': _to_float(
                usages.get('Memory Bandwidth Usage Rate(%)')),
        }

        capacity_mb = _to_float(usages.get('Memory Capacity(MB)'))
        if capacity_mb is None:
            capacity_mb = _to_float(memory.get('Capacity(MB)'))
        usage_rate = _to_float(usages.get('Memory Usage Rate(%)'))

        hugepages_total = _to_float(usages.get('Hugepages Total(page)'))
        hugepages_rate = _to_float(usages.get('Hugepages Usage Rate(%)'))

        metrics: dict = {
            'info': info,
            'health': {
                'status': health.get('Health Status', ''),
                'error_code': health.get('Error Code', ''),
            },
            'utilization': utilization,
            'memory_capacity_bytes': (capacity_mb * 1024 * 1024
                                      if capacity_mb is not None else None),
            'memory_utilization_percent': usage_rate,
            'memory_used_bytes': (capacity_mb * 1024 * 1024 * usage_rate / 100.0
                                  if capacity_mb is not None
                                  and usage_rate is not None else None),
            'hugepages_total': hugepages_total,
            'hugepages_used': (hugepages_total * hugepages_rate / 100.0
                               if hugepages_total is not None
                               and hugepages_rate is not None else None),
            'hugepages_utilization_percent': hugepages_rate,
            'memory_clock_mhz': _to_float(memory.get('Clock Speed(MHz)')),
            'compute_clock_mhz': ghz * 1000.0 if ghz is not None else None,
            'power_watts': _to_float(power.get('NPU Real-time Power(W)')),
            'temperature_celsius': _to_float(temp.get('Temperature (C)')),
            'flops_peak': self._build_flops_peak(tops),
        }

        self._data = metrics
        return metrics

    @staticmethod
    def _build_flops_peak(tops: float | None) -> dict:
        """由 nve level 的 INT8 TOPS 推出峰值算力。

        int8 是设备直接上报的值；fp16 按 2:1 换算（fp16 运算需 2 倍 int8
        运算量），属**换算值**。读不到 nve level 时返回空 dict，不发指标。
        """
        if not tops:
            return {}
        return {
            'int8': tops * 1e12,
            'fp16': tops * 1e12 / 2.0,
        }

    def to_json(self) -> str:
        import json
        return json.dumps(self._data, ensure_ascii=False, default=str)

    def to_prometheus(self, **_kwargs: Any) -> str:
        """输出 Prometheus 文本格式。"""
        # 与 HostCollector / GpuCollector 一致：每次输出前先采集一次。
        # 采集器实例被所有 HTTP 线程共享，collect() 内部「局部组装、整体
        # 赋值」self._data，因此并发抓取读到的永远是一份完整快照。
        data = self.collect()
        if not data:
            return ''

        writer = MetricWriter()

        info = data.get('info') or {}
        if info:
            writer.add_labels('node_npu_info', info)

        health = data.get('health') or {}
        if health.get('status'):
            writer.add_labels('node_npu_health', {
                'status': health.get('status', ''),
                'error_code': health.get('error_code', ''),
            })

        for key, metric in (
            ('aicore', 'node_npu_aicore_utilization_percent'),
            ('aicpu', 'node_npu_aicpu_utilization_percent'),
            ('ctrlcpu', 'node_npu_ctrlcpu_utilization_percent'),
            ('memory_bandwidth', 'node_npu_memory_bandwidth_utilization_percent'),
        ):
            value = (data.get('utilization') or {}).get(key)
            if value is not None:
                writer.add(metric, value)

        for key, metric in (
            ('memory_capacity_bytes', 'node_npu_memory_capacity_bytes'),
            ('memory_used_bytes', 'node_npu_memory_used_bytes'),
            ('memory_utilization_percent', 'node_npu_memory_utilization_percent'),
            ('hugepages_total', 'node_npu_hugepages_total'),
            ('hugepages_used', 'node_npu_hugepages_used'),
            ('hugepages_utilization_percent', 'node_npu_hugepages_utilization_percent'),
            ('memory_clock_mhz', 'node_npu_memory_clock_mhz'),
            ('compute_clock_mhz', 'node_npu_compute_clock_mhz'),
            ('power_watts', 'node_npu_power_watts'),
            ('temperature_celsius', 'node_npu_temperature_celsius'),
        ):
            value = data.get(key)
            if value is not None:
                writer.add(metric, value)

        for precision, value in (data.get('flops_peak') or {}).items():
            writer.add('node_npu_flops_peak', value, precision=precision)

        return writer.render()
