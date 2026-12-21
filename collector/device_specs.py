#!/usr/bin/env python3
"""按型号查表的算力规格（跨平台）。

x86 的 CPU 峰值算力可以直接算：`基础频率 × 物理核数 × 每核每周期 FLOP`，
频率从 `/proc/cpuinfo` 的 `cpu MHz` 或 cpufreq 取。

ARM 板子（昇腾 Orange Pi Ai Pro 20T 这类）**读不到任何频率**：

- 没有 cpufreq（`/sys/devices/system/cpu/cpu0/cpufreq/` 不存在）
- `/proc/cpuinfo` 没有 `cpu MHz` 字段
- 设备树 `/proc/device-tree/cpus/cpu@*/clock-frequency` 不存在
- `dmesg` 里也没有频率线索
- `BogoMIPS` 是 `lpj` 标定值，与频率非线性（同一颗 CPU 不同内核能给差很远的值），
  不能拿来反推频率

这类平台的频率只能**按型号查表**。规格集中放在这里，便于核对与覆盖。

覆盖优先级（`host_collector` 取频率时依次尝试）：

1. 环境变量 `CPQS_CPU_FREQ_MHZ` —— 运维显式指定，最高优先级
2. 本模块的 `CPU_FREQ_MHZ_SPECS` 型号表
3. 无 → **不发** CPU 峰值算力指标（宁可没有，也不要发一个编造出来的数字）

`CPU_FREQ_MHZ_SPECS` 的键是**板卡型号**（设备树 `model`）或 **SoC 标识**
（设备树 `compatible` 的首项），匹配方式为子串包含，**顺序即优先级**。

> 表里的频率是**标称频率**，不是实测运行频率（这类板子没有频率读数接口），
> 用于表示"装了多少算力"这一静态容量。同型号不同批次可能存在偏差，
> 拿不准时用 `CPQS_CPU_FREQ_MHZ` 覆盖。
"""
from __future__ import annotations

import os


# ---------------------------------------------------------------------------
# CPU 标称频率表（MHz）
# ---------------------------------------------------------------------------
# 昇腾 Orange Pi Ai Pro 20T（SoC: hisilicon,ascend610，CPU 4×Cortex-A510）：
# 板载 NPU 的 `npu-smi info -t nve-level` 报 "8T_1.0GHz"，即 NVE（向量引擎）
# 标称 1.0GHz；该 SoC 的 CPU 与 NVE 取同一频率档，CPU 峰值算力按 1.0GHz 计。
# 这是**按芯片规格推定**的值，非实测；可用 CPQS_CPU_FREQ_MHZ 覆盖。
CPU_FREQ_MHZ_SPECS: list = [
    ('Orange Pi Ai Pro 20T', 1000),
    ('ascend610', 1000),
    ('Hi1910', 1000),
]


def lookup_cpu_freq_mhz(hints: list) -> float | None:
    """按型号线索查 CPU 标称频率（MHz）；查不到返回 None。

    `hints` 是候选型号字符串（通常是设备树 model 与 compatible），
    按顺序匹配，**先命中先用**。
    """
    for hint in hints:
        if not hint:
            continue
        for matcher, freq in CPU_FREQ_MHZ_SPECS:
            if matcher.lower() in hint.lower():
                return float(freq)
    return None


def cpu_freq_mhz_from_env() -> float | None:
    """环境变量 `CPQS_CPU_FREQ_MHZ` 指定的 CPU 标称频率；未设置返回 None。"""
    raw = os.getenv('CPQS_CPU_FREQ_MHZ', '').strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


# ---------------------------------------------------------------------------
# ARM 每核每周期 FLOP 数
# ---------------------------------------------------------------------------
# x86 的口径见 `host_collector._FLOPS_PER_CYCLE`（AVX/AVX2/AVX-512）。
# ARM 侧用 NEON/ASIMD（Advanced SIMD，128-bit）作口径：
#
#   ASIMD 一次 FMLA（乘加融合）= 2 FLOP，128-bit 寄存器有 4 个 fp32 lane
#   → fp32 = 4 × 2 = 8 FLOP/cycle；2 个 fp64 lane → fp64 = 2 × 2 = 4 FLOP/cycle
#
# 取**单发射**口径（一条向量指令/cycle），是保守估计——多数核实际可双发射。
# ARM 没有原生 fp16 SIMD（fp16 走 fp32 单元），故不报 fp16。
# 无 ASIMD 时退到标量：fp32 = 2（1 乘 1 加）、fp64 = 1。
ARM_FLOPS_PER_CYCLE_ASIMD = {'fp32': 8.0, 'fp64': 4.0}
ARM_FLOPS_PER_CYCLE_SCALAR = {'fp32': 2.0, 'fp64': 1.0}


# ---------------------------------------------------------------------------
# ARM CPU 型号识别（架构 ID → 核心名）
# ---------------------------------------------------------------------------
# ARM 的 `/proc/cpuinfo` **没有 `model name` 字段**，CPU 型号只能靠
# `CPU implementer` + `CPU part` + `CPU revision` 三元组还原：
# implementer 0x41 = ARM Holdings，part 是核心架构 ID，revision 是修订号。
#
# 下面只列**常见**核心；未命中时保留原始 hex（`0x...`），不编造型号。
# 取值来自 ARM 官方架构 ID 分配表（Armv8-A / Armv9-A 系列）。
ARM_CPU_PART_NAMES: dict = {
    0xd01: 'Cortex-A710',
    0xd02: 'Cortex-A510',
    0xd03: 'Cortex-A710',
    0xd04: 'Cortex-X2',
    0xd05: 'Cortex-A710',
    0xd06: 'Cortex-X2',
    0xd07: 'Cortex-A715',
    0xd08: 'Cortex-X3',
    0xd09: 'Cortex-A720',
    0xd0a: 'Cortex-A76',
    0xd0b: 'Cortex-A78',
    0xd0c: 'Cortex-X1',
    0xd40: 'Neoverse-N1',
    0xd41: 'Neoverse-V1',
    0xd42: 'Neoverse-N2',
    0xd43: 'Cortex-A78AE',
    0xd44: 'Cortex-X4',
    0xd46: 'Cortex-A725',
    0xd47: 'Cortex-A725',
    0xd48: 'Cortex-A726',
    0xd49: 'Cortex-X925',
}

# CPU implementer ID → 厂商名（ARM 官方分配表里常见的几个）
ARM_IMPLEMENTER_NAMES: dict = {
    0x41: 'ARM',
    0x42: 'Broadcom',
    0x43: 'Cavium',
    0x44: 'DEC',
    0x46: 'Fujitsu',
    0x48: 'HiSilicon',
    0x49: 'Infineon',
    0x4d: 'Motorola',
    0x4e: 'NVIDIA',
    0x50: 'APM',
    0x51: 'Qualcomm',
    0x53: 'Samsung',
    0x56: 'Marvell',
    0x61: 'Apple',
    0x69: 'Intel',
}


def arm_core_name(part_hex: str | None) -> str:
    """ARM CPU part（十六进制）→ 核心名；未识别返回原始 hex。"""
    if not part_hex:
        return ''
    try:
        part = int(part_hex, 16)
    except (TypeError, ValueError):
        return part_hex
    return ARM_CPU_PART_NAMES.get(part, part_hex)


def arm_vendor_name(impl_hex: str | None) -> str:
    """ARM CPU implementer（十六进制）→ 厂商名；未识别返回原始 hex。"""
    if not impl_hex:
        return ''
    try:
        impl = int(impl_hex, 16)
    except (TypeError, ValueError):
        return impl_hex
    return ARM_IMPLEMENTER_NAMES.get(impl, impl_hex)


# ARM 架构版本 = (architecture, variant) → 版本名。
# ARMv8.0~8.8 与 Armv9.0~9.4 的 variant 取值来自 ARM 官方定义；
# ARMv8 的 variant 0x1 对应 ARMv8.2（与「AArch64 architecture 8, variant 0x1」一致）。
_ARM_VARIANTS_V8 = {
    0x0: 'ARMv8.0', 0x1: 'ARMv8.2', 0x2: 'ARMv8.3', 0x3: 'ARMv8.4',
    0x4: 'ARMv8.5', 0x5: 'ARMv8.6', 0x6: 'ARMv8.7', 0x7: 'ARMv8.8',
    0xa: 'ARMv9.0',
}
_ARM_VARIANTS_V9 = {
    0x0: 'ARMv9.1', 0x1: 'ARMv9.2', 0x2: 'ARMv9.3', 0x3: 'ARMv9.4',
}


def arm_arch_name(arch: str | None, variant: str | None) -> str:
    """(CPU architecture, CPU variant) → 架构版本名；无法判定返回空串。"""
    try:
        arch_num = int(arch) if arch else 0
        variant_num = int(variant, 16) if variant else 0
    except (TypeError, ValueError):
        return ''
    if arch_num == 8:
        return _ARM_VARIANTS_V8.get(variant_num, '')
    if arch_num == 9:
        return _ARM_VARIANTS_V9.get(variant_num, '')
    return ''

