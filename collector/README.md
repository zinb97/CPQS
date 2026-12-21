# collector — Linux 主机 / GPU 指标采集器

把 procfs / sysfs / NVML 的数据转成 Prometheus 文本格式，通过 HTTP 暴露给
Prometheus 抓取。**只依赖 Python 标准库 + 可选的 `nvidia-ml-py`**。

## 启动

```bash
cd collector                      # 必须在 collector/ 目录内（裸导入）
pip install -r requirements.txt   # nvidia-ml-py，仅 GPU 采集需要；未装则只有 DCGM 指标缺失
python3 metrics_exporter.py --port 9100
```

端点：`/metrics`（Prometheus 格式）、`/health`、`/`。

后台常驻（deploy-tool 管理，PID 在 `/opt/CPQS/.run/collector.pid`，
日志在 `/opt/CPQS/logs/collector.log`）：

```bash
python3 deploy-tool/deploy.py restart --target D1 --task collector
```

## 文件

| 文件 | 职责 |
|------|------|
| `metrics_exporter.py` | HTTP 服务（`ThreadingHTTPServer`），聚合各采集器的输出 |
| `host_collector.py` | 主机侧采集：CPU / 内存 / 负载 / 磁盘 / 网络 / 文件系统 / 温度 / 静态信息 |
| `gpu_collector.py` | GPU 采集：走 `pynvml`（NVML），输出 DCGM 风格指标 |
| `npu_collector.py` | 昇腾 NPU 采集：走 CANN 的 `npu-smi`，输出 `node_npu_*` 指标（可选依赖） |
| `device_specs.py` | 型号 → 规格查表（ARM CPU 标称频率、ARM 每核每周期 FLOP、ARM CPU 型号还原） |
| `promtext.py` | Prometheus 文本曝光格式的写出工具（标签转义、数值格式化，标签转义只此一处） |
| **`METRICS.md`** | **指标说明：采集了哪些内容、每个指标什么含义、口径与陷阱** |

## 代码结构

每个采集器都分三层：

1. **读取层** `_read_*`：每个方法只负责一个数据源，返回普通 dict/list；
2. **发射层** `_emit_*`：把读取层结果翻译成指标文本，统一经 `promtext.MetricWriter` 写出；
3. **对外接口** `collect()` / `to_json()` / `to_prometheus()`。

两条约定：

- 采集器实例被所有 HTTP 线程共享，故 `_data` 一律「**局部组装、整体赋值**」，
  绝不边采边改——否则并发抓取会读到半成品快照；
- 指标名与内部字段的映射写成**常量表**（`_MEMORY_METRICS` / `_DISK_*_METRICS` 等），
  新增指标改表即可，不必改发射逻辑；
- 每个采集器的 `to_prometheus()` 都**先 `collect()` 再输出**——exporter 只调
  `to_prometheus()`，漏掉这行会永远返回空快照且不报错。

## 平台差异

x86 与 ARM 的 `/proc/cpuinfo` 字段差别很大（ARM 没有 `model name` / `cpu cores` /
`cpu MHz` / `physical id`，SIMD 能力在 `Features` 而非 `flags`），采集器已做适配，
详见 [METRICS.md](METRICS.md) 的「CPU」与「昇腾 NPU」两节。

ARM 平台读不到任何硬件频率，CPU 峰值算力的频率按型号查表
（`device_specs.py`），可用环境变量 `CPQS_CPU_FREQ_MHZ` 覆盖；查不到就不发该指标。


## 指标说明

**见 [METRICS.md](METRICS.md)** —— 完整指标清单、来源、口径、以及 backen
侧的 PromQL 对照。改采集逻辑或新增指标后请同步更新该文件。
