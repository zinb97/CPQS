# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 快速参考

### 常用命令

```bash
# 验证语法（无需启动服务）
cd collector && python -m py_compile *.py
cd backen && python -m py_compile app/*.py app/*/*.py
python3 -m py_compile deploy-tool/deploy.py

# 启动服务（开发环境）
cd collector && python metrics_exporter.py --port 9100
cd backen && uvicorn app.main:app --host 0.0.0.0 --port 8000
cd QoSController && ryu-manager QoSController.py --wsapi-port 8080 --observe-links

# 部署到远端服务器
python3 deploy-tool/deploy.py check --all              # 只读预检
python3 deploy-tool/deploy.py deploy --target X1       # 部署到单台
python3 deploy-tool/deploy.py deploy --all --restart-tasks  # 部署到全部并重启
python3 deploy-tool/deploy.py status --all             # 查看远端任务状态
```

### 关键文件速查

| 文件 | 作用 |
|------|------|
| `collector/METRICS.md` | 指标清单（改采集逻辑后必须同步更新） |
| `backen/app/prometheus/queries.py` | 所有 PromQL 定义 |
| `backen/app/prometheus/targets.py` | 目标枚举 + 主机名映射（`api.py` 与 `/health` 共用） |
| `prometheus/prometheus.yml` | cluster/location 标签来源 |
| `deploy-tool/servers.json` | 服务器列表、分组与后台任务定义 |
| `backen/config/cluster_locations.yaml` | 集群元数据（经纬度、省份） |
| `QoSController/CLAUDE.md` | 控制器子模块文档（REST API、DPID 规范） |

## 仓库总览

仓库由五个相对独立的子系统组成，**代码上互不 import**；但 `backen` 通过 Prometheus 间接消费另外两者的指标，`netSim` 产生的拓扑由 `QoSController` 控制，`deploy-tool` 负责把整个仓库分发到多台服务器。

| 目录 | 作用 | 关键技术 |
|------|------|----------|
| `collector/` | Linux 主机 + GPU 指标采集，HTTP 暴露为 Prometheus 抓取端点 | `pynvml`（**可选**依赖，缺失时仅 GPU 指标为空）+ 标准库（`http.server`/`socketserver`） |
| `QoSController/` | **git 子模块**（上游 `https://github.com/zinb97/QoSController.git`）。RYU SDN 控制器 + Mininet 拓扑 + Web 可视化 + QoS/切片/组播 | RYU / OpenFlow 1.3 / gRPC / Mininet |
| `backen/` | FastAPI Dashboard，从 Prometheus 拉取指标并渲染 SSR + JSON | FastAPI / uvicorn / httpx / jinja2 / pyyaml |
| `netSim/` | Mininet 中国移动 CMNET 骨干网拓扑仿真（独立于子模块内的 `netSim.py`） | Mininet / Open vSwitch / RYU 控制器（外部） |
| `deploy-tool/` | 标准库实现的 SSH 多机部署工具（tar.gz 流水线），把仓库推到 `/opt/CPQS` | 仅 Python 标准库 + 系统 `ssh` 客户端 |

`QoSController/` 自带完整的 `CLAUDE.md`（含 REST 端点表、DSCP 策略、DPID 规范），**改动该子模块前先读它**。`backen/` 见 `backen/README.md`，`netSim/` 见 `netSim/README.md`，`deploy-tool/` 见 `deploy-tool/README.md`。本文件其余部分描述跨子系统的数据流与本仓库特有的坑。

## 端到端数据流

```
主机的 node_* / DCGM_FI_DEV_* 指标          RYU 控制器的 qos_* 指标
collector/metrics_exporter.py :9100         QoSController/QoSController.py :8080
        │                                            │
        └──────────────┬─────────────────────────────┘
                       ▼
              Prometheus :9090  (prometheus/prometheus.yml)
                       │
        ┌──────────────┴───────────────┐
        ▼                              ▼
backen/app/prometheus/client.py    backen/routers/shells.py
(PromQL 查 node_* / qos_*)          /network → iframe 到 192.168.10.31:8080（地址见 Settings）
        ▼                          （即 QoSController 的 vis-network Web UI）
backen FastAPI :8000 (SSR + /api/metrics/*)
```

**backen 不直连 collector / QoSController，必须经由 Prometheus 中转。** 修改任一端时不要绕过这一约束。

关键耦合点（改动时务必同步检查）：

- `backen/app/prometheus/queries.py` 中的 `Q_SWITCHES`/`Q_LINKS`/`Q_HOSTS`/`Q_PACKET_IN`/`Q_LINKS_QUALITY` 是 **`qos_*` 指标，由 QoSController 的 `/metrics` 提供**。改名会静默返回空值（不报错，前端只显示空状态）。
- **控制器实际暴露的 `qos_*` 指标有 30 个左右，只列这 5 个会漏**：注册表在 `QoSController.py` 的模块级代码块里，`/metrics` 由 `controllers/MetricsController.py` 走 `prometheus_client.generate_latest()` 吐出全部。除上表的链路类外，还有 `qos_rules_active`/`qos_rules_total`/`qos_rules_with_sla`/`qos_rules_metered`/`qos_rule_sla_compliance`/`qos_rule_sla_ratio`、`qos_lb_evaluated_total`/`qos_lb_reroutes_total`/`qos_lb_skipped_total`/`qos_lb_cycle_duration_seconds`/`qos_lb_cycle_rules`、`qos_routing_decisions_total`/`qos_routing_decision_seconds`/`qos_routing_weight`、`qos_compute_load_ratio`/`qos_link_predicted_util_ratio`、`qos_multicast_groups`/`qos_multicast_flows`、`qos_network_total_bandwidth_bits`/`qos_network_total_capacity_bits`、`qos_controller_uptime_seconds`、`qos_topology_updates_total`/`qos_topology_update_duration_seconds`、`qos_switch_flows_installed`。**要用哪个先去控制器注册表里查真实指标名**，别照着 backen 侧的常量名反推
- **`qos_link_*` 的「实测」与「配置」之分**（改链路采集方式时务必同步 backen 侧）：

  | 指标 | 性质 | 来源 |
  |------|------|------|
  | `qos_link_bandwidth_usage_bits` | **实测** | OpenFlow 端口统计字节差分，**单向 src→dst** 口径；对全部有向边求和 = 每条物理链路的双向总流量（早期版本取 rx+tx 且双向边各报一条，求和时重复计了两倍） |
  | `qos_link_capacity_bits` | **实测** | OVS Interface 表的 `link_speed`（网卡驱动上报的协商速率）；Mininet 的 veth 报 10 Gbps。读不到时为 0，backen 退回 `Settings.network_rated_mbps` 兜底 |
  | `qos_link_loss_percent` | **实测** | `tc -s qdisc show` 的累计计数差分：`Δdropped / (Δsent + Δdropped)`——内核 qdisc 丢包只累加 drops、**不计入 Sent**，所以分母要加上 dropped |
  | `qos_link_loss_configured_percent` | **配置** | netem 的 loss 参数，仅作对照（可验证损伤是否真的生效） |
  | `qos_link_delay_ms` | **配置** | netem 的 delay 参数。被动采集拿不到 RTT。**实测时延由 `backen` 的 `GET /health` 页面在浏览器侧主动探测给出**（浏览器 → 各采集器）；QoS 雷达里的「时延」维度仍评的是这个配置值 |

  推论：`qos_link_delay_ms` 恒定不变时，QoS 雷达的「时延」「抖动」两个维度**永远是满分**——它们现在评的是配置值，不是实测值。别当实测结果读。
- **端口映射下的主机标识与界面展示规则**：服务器大量共用同一批 IP（`134.175.151.196` / `101.34.209.104` / `62.234.30.254` / `36.137.29.152`），Prometheus `instance` 标签形如 `101.34.209.104:9111`，**只有端口能区分机器**。约定：界面主标识用**主机名**（`node_uname_info{nodename=...}`，由 `app/prometheus/targets.py` 的 `node_hostnames()` 解析；`api.py` 里的 `_node_hostnames()` 是薄封装，转发到同一个函数，**与 `/health` 端点同源，别再写一份**）。**界面上不显示节点的 IP 和端口**（集群/主机详情表格副行、主机详情副标与下拉框、`/health` 地址列、页面 `<title>` 均不展示 IP；未采集到主机名时显示 `—` 或「未命名主机」）——**但 URL、路由、`href`/`data-*` 属性、`<option value>` 与 PromQL 仍必须用完整的 `ip:port`**（后端靠它唯一定位机器，只传裸 IP 有歧义，见 `api.py` 的 `_match_instance_by_ip`）。前端改 URL 时**不要剥掉端口**，否则会跳到同 IP 的另一台机器。
- `backen/app/routers/shells.py` 的 `/network` 默认指向 `http://192.168.10.31:8080/`，与 QoSController 的 `--wsapi-port 8080` 是**同一 host:port**（该端口同时是 RYU WS 端口和 Web 可视化端口）。backen 不做代理，控制器没起来这个页面就是空白 iframe。四个壳的地址**都不写死在代码里**，而是放在 `Settings`（`SHELL_NETWORK_URL` / `SHELL_TASK_URL` / `SHELL_TELEMETRY_URL` / `SHELL_COMPUTE_URL`），请求时从 `app.state.settings` 取，改环境变量即生效。默认的 `192.168.10.31` 是**内网直连**地址，其余三个默认走 `134.175.151.196` 的端口映射（`32000`/`39280`/`8765`，不是 `101.34.209.104`——`app/config.py` 里已改为后者）。**本机网卡 `enp0s31f6` 的 IP 就是 `192.168.10.31`**，所以在本机起 backen 时默认 `PROMETHEUS_URL=http://192.168.10.31:9090` 与 `SHELL_NETWORK_URL=http://192.168.10.31:8080/` 指向的就是本机的 Docker Prometheus 和本机的 ryu-manager，无需额外配环境变量。**实测 `101.34.209.104:8080` 没有 frp 映射（连接不通）**，控制器的 8080 目前只有内网可达；外网访问 backen 时 `/network` 的 iframe 会空白，需先加 frpc 映射再把 `SHELL_NETWORK_URL` 指过去
- `prometheus/prometheus.yml` 里的 `scrape_configs` 决定了 `cluster` / `location` / `job` 标签的来源，**这些标签由 Prometheus 注入，collector 与控制器自己都不上报**。缺 `cluster` 标签会导致 `by(cluster)` 聚合（资源管控中心整套 `q_cluster_*` PromQL）返回空。
- **仓库里的 `prometheus/prometheus.yml` 不是运行中的那份**——本机 Prometheus 跑在 Docker 容器里（`prom/prometheus`，`--config.file=/etc/prometheus/prometheus.yml`），容器把宿主机的 **`/opt/prometheus/prometheus.yml`** 挂载进去。两者内容基本一致（仅 job 顺序不同），但**改仓库那份对运行实例零影响**，改完必须同步到 `/opt/prometheus/prometheus.yml` 并 reload Prometheus（`POST http://127.0.0.1:9090/-/reload`）。另注意本机 `collector/metrics_exporter.py` 监听 9100，但两份配置都**没有**把 `127.0.0.1:9100` 列为抓取目标，所以本机这 80 核 / 125 GiB 不计入大屏
- 指标名分裂是有意为之：主机/GPU 用 `node_exporter` / DCGM 标准命名，网络侧用 `qos_` 前缀自研命名。

## 启动方式

```bash
# collector（必须 cd 到 collector/ 内，因使用裸导入）
cd collector && pip install -r requirements.txt   # nvidia-ml-py，仅 GPU 采集需要；未装则只有 DCGM 指标缺失
python metrics_exporter.py --port 9100

# QoSController（在子模块目录内；需 Linux + RYU）
cd QoSController
ryu-manager QoSController.py --wsapi-port 8080 --observe-links     # 控制器 + Web UI + /metrics
ryu-manager QoSController.py ofctl_rest.py --wsapi-port 8080 --observe-links   # 额外加载流表 REST API

# backen
cd backen && pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000

# netSim（sudo 必需：创建 netns + ovs-vsctl）
cd netSim && sudo python3 cmnet.py --scale medium

# deploy-tool（在项目根目录执行）
python3 deploy-tool/deploy.py list
python3 deploy-tool/deploy.py check --all
python3 deploy-tool/deploy.py deploy --target X1 --dry-run
```

- `collector/metrics_exporter.py` 通过 `from host_collector import ...`（裸导入）加载同目录模块，**不能用 `python -m collector.metrics_exporter` 启动**，工作目录必须为 `collector/`。
- `netSim/cmnet.py` 同理，是脚本而非包（无 `__init__.py`）。
- **端口不要撞车**：QoSController 的 `--wsapi-port` 默认 **8080**（Web UI + REST + `/metrics` 全在这个端口），backen 用 **8000**。同机部署时 backen 若也起 8080 会直接 `address already in use`。backen 也**没有** systemd 单元 / crontab / nginx 反代，`deploy-tool/servers.json` 的 `tasks` 里也只有 `collector`——大屏目前靠手工启动
- 多终端联调：终端 A 跑控制器，终端 B 跑 `sudo python3 cmnet.py --controller-ip 127.0.0.1`。
- `backen` 也能 `python -m app.main`（自带 `uvicorn.run(reload=True)`），**但 `app/main.py` 的 `__main__` 把端口写死成了 `8080`**——同机跑 ryu-manager 时会直接撞 8080，请改用上面的 `uvicorn app.main:app --port 8000`（或先改 `main.py`）。
- **本机当前常驻运行的 4 个服务**（改代码联调前先知道它们在跑）：collector（`:9100`）、backen（`uvicorn app.main:app --host 0.0.0.0 --port 8000`，cwd 为 `backen/`，**未开 `--reload`**，改后端 Python 代码后必须重启该进程才生效）、ryu-manager（`:8080`，Python 3.8，参数 `QoSController.py ofctl_rest.py --wsapi-port 8080 --observe-links`）、Docker Prometheus（`:9090`，另同机还跑着 Grafana `:3000` 容器）。手动启动写出的日志/PID 在根目录 `logs/`、`.run/` 与各子目录的 `nohup.out`（均已 `.gitignore`）。

## 根目录的杂项（不要修改或引用）

- `main.py` — PyCharm 自动生成的 `print_hi` 样板，**不是**任何入口
- `config.js` — 空文件（0 字节），无内容
- `references/*.html` — 旧版独立 Dashboard（`大屏.html` / `集群管理平台.html`），已被 `backen/` 取代，仅作历史参考
- `doc/` — 科研文档（研究目标、测试大纲 + `images/`），非代码，改动前先确认是否属于交付物
- `QoSController/` — git 子模块（见上表）。**允许直接修改**（2026-11 起取消「改动应在上游仓库做」的限制）：控制器侧的指标口径、采集方式需要与 backen 同步改，分两处维护成本高于收益。改动后 `git status` 会显示 `QoSController` 为 modified 属正常；需要同步到上游时在子模块目录内单独提交。**本 checkout 中子模块已初始化**（`git submodule status` 有输出，目录内含 `QoSController.py` / `ofctl_rest.py` / `controllers/` 等文件），需要上游文件时可直接读；若显示 `-`（未初始化）才需 `git submodule update --init`
  - **控制器跑在 Python 3.8**（`/usr/bin/python3.8 /usr/local/bin/ryu-manager`，不是系统默认的 3.10）。3.8 不支持 `float | None` 语法，写类型标注要用 `Optional[float]`；`ryu`/`eventlet` 在 3.10 下也装不起来（`collections.MutableMapping` 已移除），**改控制器代码必须用 3.8 验证**。注意 3.8 这条约束**在子模块内没有任何记录**（无 shebang、无文档声明），依据全在子模块外：`ryu-manager` 的 shebang 与 `ryu` 装在 `/usr/local/lib/python3.8/dist-packages/`
  - **`--wsapi-port` 不是控制器自己的参数**——`QoSController.py` 里没有 argparse，它是 `ryu-manager`（`ryu/app/wsgi.py`）的选项，默认 8080。所以 `/metrics`、Web UI、REST 全在这个 ryu-manager 端口上
  - **`QoSController/algo/` 是纯函数包**（`routing.py` 多目标加权 Dijkstra / `predict.py` EWMA+最小二乘趋势预测 / `deterministic.py` / **`optimize.py` 业务服务质量持续优化决策**：健康评分、有界水填充权重自适应、LB 参数微调、回滚判定与配置校验），与 ryu 解耦，控制器按 `ALGO_AVAILABLE` 可选导入、缺失时优雅降级（`optimize.py` 另有独立的 `OPT_ALGO_AVAILABLE` 守护）。`QoSController/CLAUDE.md` **没有收录这个目录**
  - **「业务服务质量持续优化」闭环引擎**（2026-12 新增）：闭环状态机与后台慢环在 `QoSController.py`（`run_optimization_cycle`，支持手动 `step` 或 `start` 后台自动循环），REST 在 `controllers/OptimizationController.py`（`/optimization/status|config|start|stop|step|history|rules|lb`），另有只读多模式选路对照接口 `GET /routing/path?src=&dst=&mode=smart|hop|latency|...`。控制器默认 `opt_enabled=False` 不自动干预既有业务；指标新增 `qos_opt_*` 与 `qos_lb_high_watermark`。**改这里必须保持 Python 3.8 语法兼容并用 `/usr/bin/python3.8 -m py_compile` 验证**；本机 `minexec`/`tc`/`ovs-vsctl` 已配 NOPASSWD sudo，测试可用 `sudo -n` 进命名空间打流/注 netem（但**绝不要调 `/stats/flowentry/clear`**——会误删 table-miss 导致全网转发断流）
  - **三项能力运行时（BQS：`bqs_runtime.py` + `algo/snc.py`、`algo/compute_route.py`、`algo/lb_rl.py`，REST 在 `controllers/BQSController.py`）**：
    - `POST/PUT /qos/rules` 支持显式 **`mode`** 字段（`hop` / `compute` / `snc` / `rl_lb`，优先于 `guarantee`）：`mode='hop'` 返回纯跳数最短路径（`guarantee` 置 `best_effort`），原地 `PUT /qos/rules/{id}` 传 `{'mode':'compute'}` 即按算力选路重算路径并保持规则 ID 不变。
    - **算力路由不考虑存力**（`compute_route.py` 中 `storage` 权重恒为 0，`storage_load`/`storage_demand_mb` 参数仅为兼容签名保留）；计算节点默认映射 **全部超级核心（S1~S3，L1）与大区中心（R4~R8，L2）** 共 8 台交换机（各绑 4 个物理核），`PUT /compute/nodes` 传 `{'reset_core': true}` 可重置为该映射。
    - 拥塞快环（默认 30ms 周期）检测到链路利用率 ≥0.75 或中间节点 CPU ≥0.8（连续 `hot_cycles=2` 个样本去抖）即自动重调度并等 OFPBarrierReply；`detect_to_install_ms` 从首次超阈值采样计时到收齐 Barrier，实测约 35~50ms（要求 ≤200ms）。事件在 `GET /routing/autopilot` 与 `/bqs/overview` 可只读查询。
    - **Web 展示**：「网络管控中心」（`QoSController/static/index.html`）右上角按钮「业务服务质量持续优化」（`onclick="switchToBqsPage()"`，无 `target`、不开新窗口）在**当前窗口内直接把网络管控中心切换为业务服务质量持续优化页面**（给 `body` 加 `bqs-viewing` 隐藏主 `header`/`main`，显示 `#bqsPanelOverlay` 整页视图，改 `document.title` 并用 `history.pushState` 写入 `/?view=bqs&tab=...`；右上角「← 返回网络管控中心」`switchToNetworkPage()` 切回原拓扑页并 `network.redraw()`；支持浏览器前进/后退 `popstate`）。渲染逻辑在 `static/js/bqs_panel.js` + `static/bqs_panel.css`，为**只读可视化**，仅 `GET /bqs/overview` 与 `/topology/data`，无测试/试算/下发按钮。**当前页面只保留「算力路由优化」（默认进入）与「反馈负载均衡」两个 Tab**，「综合态势」和「服务保障」已移除；服务保障（SNC vs Dijkstra）直接运行 `python3 tests/test_tc1_snc_qos.py` 测试并由脚本内 `matplotlib.pyplot`（Agg 后端，中文字体）输出对比图 `tests/results/tc1_snc_vs_dijkstra_sla.png` 与 `tc1_snc_vs_dijkstra_delay.png`（`--plot-only` 可用上次结果仅重绘图）。算力/LB 测试结果由外部测试脚本 `POST /bqs/ui/summary` 写入（注意该接口整体覆盖 JSON，单脚本推送需读-改-写合并各自 `tc1/tc2/tc3` 分区，控制器重启后会从 `logs/bqs_ui_summary.json` 重新加载）。旧地址 `static/opt.html` 在当前窗口 `location.replace('/?view=bqs')`。
  - **`QoSController/CLAUDE.md` 有两处过时**：它声称存在 `app/` 目录（`ofctl_rest.py` 依赖之），实际 `ofctl_rest.py` 直接 import `ryu.lib.ofctl_v1_*`，仓库里没有 `app/`；它的 DPID 格式串 `00000000{L1}{L2:02x}0001` 只有 15 个 hex，而代码实际产出 16 个（`00000000{level:02x}{idx:02x}0001`，level 占 2 位）
- `.claude/` — Claude Code 本地配置目录，`/.claude/` 在 `.gitignore` 中；**本 checkout 当前并不存在该目录**（不要假设里面有强制中文的 `settings.json`），但本项目文档与注释均使用简体中文
- `.idea/`、`logs/`、`.run/`（已 `.gitignore`） — 非业务代码；`tests/` 是三项能力的测试工具与证据目录：共享实测库 `bqs_env.py`、一键总控 `run_all_tests.py`、三个独立测试工具 `test_tc1_snc_qos.py`（**纯离线默认模式**，不访问控制器，直接调 `algo.snc`；6 步流水线每步打印并保存输入/输出且支持交互输入参数：1 生成 15 个随机拓扑 JSON→2 生成 600 流输入 `flows_input.json`→3 加载校验 SLA=`hops×12+4`→4 独立跑 SNC→5 重新读同一输入独立跑 Dijkstra→6 汇总并用 `matplotlib.pyplot` 输出对比 PNG；非交互加 `-y`，`run_all_tests.py` 自动传 `-y` 并置空 stdin）、`test_tc2_compute_route.py`（导出 `CR_COMPARE_PAIRS` 4 对必经 S2→S1 业务对，HTB 400M/netem 25ms 上注 330Mbps 专属端口 UDP，`mode='hop'` 建规则→原地 `PUT mode='compute'`，先核验流表转发、窗口内 20Mbps iperf3 UDP + 30个/对 ping、两次链路利用率采样求路径利用率之和，判据为优化组 UDP 实收吞吐高于 hop 组）、`test_tc3_feedback_lb.py`（`guarantee='rl_lb'` 规则链路/节点拥塞重调度含 Barrier 确认 ≤200ms）。原始结果写入 `tests/results/`。**测试直接面向 8080 控制器与既有 `cmnet` 拓扑**（注意 `/topology/data` 若混入非 L1~L4 的外部接入交换机需按 `level∈{1..4}` 过滤，CMNET 本体 58 台交换机、126 条有向链路）；`run_all_tests.py` 默认按精确 PID 干净重启 8080 ryu-manager（不重启 Mininet 进程），`--no-restart-controller` 复用运行中实例

## collector/ 架构要点

- `host_collector.py` — `HostCollector` 类。分三层：`_read_*` 各读一个 procfs/sysfs 数据源 → `_emit_*` 翻译成指标文本 → `collect()`/`to_json()`/`to_prometheus()`。**指标名与内部字段的映射写成常量表**（`_MEMORY_METRICS`/`_DISK_*_METRICS`/`_NET_FIELDS` 等），新增指标改表即可。
- `gpu_collector.py` — `GpuCollector` 类，通过 `pynvml` 调用 NVML，覆盖 `DCGM_FI_DEV_*` 指标。指标定义是一张 `(指标名, 取值器)` 的声明式表。`to_prometheus(**_kwargs)` 忽略多余 kwargs，便于上层统一调用。**pynvml 是可选依赖**：`import pynvml` 包在 try/except 里，失败时 `PYNVML_AVAILABLE=False`、`GpuCollector.available=False`，`to_prometheus()` 返回空串（实际是 `"\n"`，exporter 侧会 rstrip+过滤空段，等效于空）——主机侧 `node_*` 指标照常上报。exporter 启动时打一条 `[WARN]` 提示缺 GPU 指标（避免「这台机没 GPU」与「采集器装坏了」混淆）。
- `promtext.py` — Prometheus 文本曝光格式的写出工具。**标签值的转义只此一处**（`escape_label_value()`，注意没有下划线前缀）：漏转义会让 Prometheus 拒收整次抓取、该 target 全部指标丢失。
- `npu_collector.py` — `NpuCollector` 类，通过 CANN 的 `npu-smi` 采集**昇腾 NPU**（`node_npu_*`）。`npu-smi` 是**可选依赖**（找不到命令就降级为空输出，不影响 `node_*`）。三条要点：
  - **不能只靠 PATH 找 `npu-smi`**：CANN 装在 `/usr/local/sbin`，而 deploy-tool 用**非交互 SSH** 启动采集器，PATH 里通常没有 sbin 目录 → `shutil.which` 找不到 → NPU 指标**静默缺失**。采集器因此按候选路径查找并用**绝对路径**调用
  - 只解析 `npu-smi info -t <type>` 的**键值对**输出（`\tKey : Value`，按第一个冒号分割），**不解析默认那张 ASCII 表格**（列位置随版本漂移）
  - 单次调用约 0.5s，8 个子命令用线程池**并发**执行，总耗时约 0.7s
- `device_specs.py` — 跨平台的**型号 → 规格**查表（ARM CPU 标称频率、ARM 每核每周期 FLOP、ARM CPU part/implementer → 核心名与厂商名）。ARM 板子**读不到任何硬件频率**（无 cpufreq、无 `cpu MHz`、设备树无 `clock-frequency`、`dmesg` 无、`BogoMIPS` 与频率非线性不能反推），CPU 峰值算力的频率只能按型号查表；查不到就**不发** `node_cpu_flops_peak`，不猜。环境变量 `CPQS_CPU_FREQ_MHZ` 可强制覆盖
- `metrics_exporter.py` — `MetricsHandler` (`BaseHTTPRequestHandler`) + `MetricsServer` (`ThreadingHTTPServer`)。采集器列表挂在**服务器实例**上（不是 handler 的类属性），避免可变类属性做全局状态。用多线程版（非 `HTTPServer`）：单线程版会被一个慢连接阻塞所有抓取。**采集器实例被所有 HTTP 线程共享**，故 `HostCollector`/`GpuCollector`/`NpuCollector` 都必须「局部组装、整体赋值」`self._data`——边采边改会让并发抓取读到半成品快照。
- **每个采集器的 `to_prometheus()` 都必须先 `data = self.collect()`**：`metrics_exporter` 只调 `to_prometheus()`，**不会**单独调 `collect()`。漏掉这行 → 采集器永远返回初始的空快照，且**不报任何错**（NPU 采集器就踩过这个坑）
- **指标清单见 `collector/METRICS.md`**（采集了哪些内容、每个指标什么含义、口径与陷阱、backen 侧的 PromQL 对照）。改采集逻辑或新增指标后**必须同步更新该文件**；文档里提到的指标名要与 `/metrics` 实际输出严格一致（可用脚本比对）。
- 采集器的 `GET /health` 返回 `OK`，是 backen「浏览器侧时延测量」页的探测目标；该响应带 `Timing-Allow-Origin: *` + `Access-Control-Allow-Origin: *`（前者让浏览器跨源场景也能拿到 DNS/TCP握手/首字节分段耗时——没有它浏览器会把分段字段清零，页面只能给「总耗时」；后者让响应体可读——只回 `OK`，无敏感信息）。**`/metrics` 不带这两个头**。改了采集器要 `deploy.py deploy --all --restart-tasks` 才会生效

**Prometheus 输出约定**（影响 PromQL 编写）：
- `node_cpu_seconds_total{mode=...}` 在 `_read_cpu_stat` 中已 `/100`，直接是秒
- 磁盘 `sectors_read`/`sectors_written` 在 `to_prometheus()` 中 `×512` 转字节
- 磁盘 `io_time_ms` `/1000` 转秒
- 磁盘**只上报最上层块设备**（`_disk_skip_devices()`）：分区、RAID 成员盘、LVM/device-mapper 中间层全部过滤，否则同一份 IO 会被按层重复累加，`node_disk_*_bytes_total` 成倍虚高。判定靠 sysfs 的 `holders`/`slaves`/`partition` 层次关系，不猜设备名；`/sys` 不可见时**不过滤**（宁可少过滤也不丢指标）——**绝不能因为读不到 `/sys/block` 就让整次抓取失败**，否则该主机的全部指标都会消失
- **磁盘 discard/flush 计数**（`node_disk_discards_*` / `node_disk_flushes_*`，注意是复数）**只在内核提供对应列时才发射**（代码按 `ext` 标志位判断）——「不支持」与「计数为 0」是两回事
- **网卡错误/丢包计数**（`node_network_{receive,transmit}_{errs,drop}_total`）则是**无条件发射**的——`/proc/net/dev` 的列数固定，不需要条件判断
- 计数器无 `# HELP`/`# TYPE` 头（Prometheus 自动推断）
- `node_uname_info` / `node_os_info` / `node_dmi_info` 的标签值**已做引号/反斜杠转义**（`promtext.escape_label_value()`）
- **GPU 侧：`DCGM_FI_DRIVER_VERSION` 是标签，不是指标**——它是附加在每个 `DCGM_FI_DEV_*` 指标上的标签（值为驱动版本串），PromQL 里查 `DCGM_FI_DRIVER_VERSION` 会返回空向量。GPU 指标另有 `gpu`/`UUID`/`pci_bus_id`/`device`/`modelName`/`hostname` 标签；卡数用 `count by(cluster) (DCGM_FI_DEV_GPU_UTIL)`
- **`collector/METRICS.md` 与代码的一致性范围**：文档逐条列出**显式发射**的指标（81 个：18 个 `DCGM_FI_DEV_*` + `node_gpu_flops_peak` + 53 个主机侧 + 9 个协议栈家族的代表名），而 `/proc/net/{snmp,netstat,sockstat}` 的约 290 个内核计数器是**整表透传**、在文档第「协议栈计数」节用命名规则 `node_<表名>_<协议>_<字段名>` 描述，不逐条列举。校验时按「文档提到的都真实存在」比，别按「文档列全了所有指标」比

**ARM 平台适配**（昇腾 Orange Pi Ai Pro 20T / SoC `hisilicon,ascend610` / NPU 芯片 `310B1` / 产品型 `Atlas 200I A2`）

ARM 的 `/proc/cpuinfo` 与 x86 差别很大，采集器按下表适配：

| 项 | x86 | ARM |
|----|------|-----|
| 型号 | `model name` | **没有** → 由 `CPU implementer`+`CPU part`+`CPU revision` 还原成 `cpu_core`/`cpu_vendor`/`cpu_revision` 标签 |
| 物理核数 | `cpu cores` | **没有** → 数 `processor` 行 |
| 插槽数 | `physical id` | **没有** → 单 SoC 记 1 |
| SIMD 能力 | `flags` | `Features`（含 `asimd`/`neon`） |
| 架构版本 | 无 | `cpu_arch_version`（由 `CPU architecture`+`CPU variant` 还原，如 `ARMv8.2`） |
| 硬件标识 | `node_dmi_info`（DMI） | ARM **无 DMI 接口** → 新增 `node_board_info`（设备树 `model`/`soc`/`compatible`） |

- ARM 每核每周期 FLOP：有 ASIMD/NEON → fp32 8 / fp64 4（128-bit 向量、单发射的**保守**口径）；无 NEON → 兜底 2 / 1。ARM 无原生 fp16 SIMD，故不发 fp16
- ARM 频率只能按型号查表（见 `device_specs.py`），`cpu_mhz_source` 标签标明来源（`cpuinfo` / `spec_table`）
- **昇腾 NPU 算力与 CPU/GPU 算力不可相加**：`node_npu_flops_peak{precision="int8"}` 是 **TOPS**（定点运算次数/s），不是 FLOPS。int8 值来自 `npu-smi info -t nve-level`（设备自己上报，如 `8T_1.0GHz`），fp16 由其 2:1 换算而来

**主机类型（虚拟机 / 开发板 / 物理机）**

- `node_system_type{type="virtual"|"board"|"physical"}` 由 **collector 判定**（值恒为 1，类型在 `type` 标签里）。判定信号按优先级：① 设备树 model 存在 → **开发板**；② DMI `product_name`/`bios_vendor` 含虚拟化厂商关键词**或** CPU flags 含 `hypervisor` → **虚拟机**；③ 其余 → **物理机**
- **`hypervisor` flag 是最通用的虚拟化信号**，且不受 DMI 权限影响（`system_vendor` 多为 0400 root-only，非 root 读不到）
- 实测样本：QEMU → `Standard PC (i440FX + PIIX, 1996)` + `SeaBIOS`；VMware → `VMware Virtual Platform`；物理机 → `2288H V6`/`NF5280M6`/`2288H V5`；开发板 → 无 DMI、有设备树
- 本环境当前 **19 个在线节点**分布（Prometheus 实测）：**物理机 12、虚拟机 5（QEMU 4 + VMware 1）、开发板 2**（随机群扩容会变，以 `count by(type) (node_system_type)` 实时查询为准）
- 展示：主机详情页标题下有类型徽章 + 「系统硬件」面板的「节点类型」行；集群详情页节点表有「类型」列。样式是 `.node-type` / `.node-type--virtual|board|physical`（`static/css/components.css`，亮色主题配色）

数据源列表（/etc/os-release, /sys/class/dmi/id/*, /proc/stat, /proc/loadavg, /proc/meminfo, /proc/net/{snmp,dev,sockstat,netstat}, /proc/diskstats, /proc/mounts, /sys/class/thermal/thermal_zone*）和过滤规则（跳过 `loop*`, `lo`, `br*`, `docker*`, `veth*`, `b.*`，磁盘按 top-level 规则过滤）详见 `host_collector.py` 的 `_collect_all()` 与各 `_read_*` 方法。

## backen/ 架构要点

- `app/menu.py` — 侧边栏菜单 `MENU_ITEMS`（6 个一级入口）与 `base_context(request)`（注入 `menu_items`/`current_path` 等所有页面共享的模板上下文）。所有页面路由都调 `base_context()`，改侧边栏名称/路径/增删一级菜单只改这一个文件。
- 路由分层：
  - `routers/dashboard.py` — `GET /`
  - `routers/resource.py` — 资源管控中心**原生页面**（`/resource` 重定向到 `/resource/clusters`，另有 cluster/host 详情页）
  - `routers/shells.py` — **4 个** iframe 壳：`/network`、`/task`、`/telemetry`、`/compute`（`/resource` 已不在此列）
  - `routers/api.py` — **11 个** JSON 端点（prefix `/api/metrics`）：`overview`、`bandwidth`、`map`、`links`、**`qos`**、`events`、`screen`（大屏扩展聚合：节点形态 `node_types`、CPU/GPU/NPU 分开的算力结构、SDN 控制面与实测丢包 Top5 链路），以及资源管控用的 `clusters`、`clusters/{cluster_id}`、`hosts/{instance:path}/timeseries`、`hosts/{instance:path}`。**集群详情的逐节点指标用 `by(instance)` 分组 PromQL 一次查出（固定 ~30 条），不要改回按节点循环 N×20 条**；主机详情另返回 `filesystems`（按块设备去重算 `disk_total_bytes`）、`interfaces`、`thermal_zones`、`gpus`（逐卡，功耗 `DCGM_FI_DEV_POWER_USAGE` 由 mW ÷1000 转 W）和 `cpu_flops_peak`/`gpu_flops_peak`（分开，避免把 GPU 算力混进 CPU 行）
  - `routers/health.py` — `GET /health`（= `/health/browser`）：**浏览器侧时延测量页**（`app/templates/health.html` + `app/static/js/health.js` + `app/static/css/health.css`）。时延由**运行浏览器的设备**实测——服务器端测不到「客户端 → 其它服务器」这条路径（那是客户端的网络出口），只能由浏览器自己 `fetch(mode:'no-cors')` 探测采集器的 `GET /health`，每台采样 `HEALTH_PROBE_SAMPLES`(默认3) 次
    - **主指标 = TCP 握手 RTT**（`connectEnd - connectStart`），浏览器能拿到的最接近 ping 的量（不含 DNS/HTTP 往返/服务端处理）；另列 DNS、首字节(TTFB)、总耗时（用户感知）、采样波动。JS 不能建裸 TCP、不能发 ICMP，**没有任何一列等于纯 ICMP ping**
    - 分段数据依赖采集器的 `Timing-Allow-Origin` 头（跨源时浏览器会清零分段字段），未部署时页面只给「总耗时」+ 橙色提示条
    - 两层防假值：只在「起点>0 且终点>起点」时做差；且校验「各段之和 ≤ 该样本总耗时」（实现为 **5% 容差**：`sum > total * 1.05` 才丢弃），不满足则整组分段丢弃（否则会出现「DNS 613ms > 总耗时 505ms」这种浏览器清零字段造成的假值）
    - 另有 `GET /health/targets`（探测目标清单 JSON，页面自身用它取地址）。**没有服务器侧时延**——backen 不主动探测
- `GET /api/metrics/qos` 返回**网络 QoS 六维评分**，维度 `key` 依次为 `latency`(时延)/`jitter`(抖动)/`loss`(丢包率)/`availability`(可用性)/`bandwidth`(带宽余量)/`robustness`(抗扰动)，每个维度带 `measured` 布尔标志区分实测值与占位值。抖动无对应指标，用链路时延标准差代理（**注意时延本身是 netem 的配置值**，见上表）；带宽余量的额定值优先取 `qos_link_capacity_bits`（OVS link_speed 实测），拿不到才退回 `Settings.network_rated_mbps`；丢包率是控制器差分算出的**实测值**，`detail` 里同时给出 netem 的配置值作对照
- **抗扰动维度（`key=robustness`）是「代理指标」**，不是真正的攻击检测：用 collector 上报的 TCP 异常计数器速率算分——`node_snmp_Tcp_AttemptFails`（连接失败）/ `node_snmp_Tcp_{Active,Passive}Opens`（新建连接）得失败率，`node_netstat_TcpExt_ListenDrops`（监听队列溢出=洪泛直证），`node_netstat_IpExt_InNoRoutes`（无路由报文）。三项按 0.6/0.25/0.15 加权，失败率缺失则整个维度不给分。`node_netstat_TcpExt_TCPSynRetrans` 只在 detail 里作旁证、不计分（它是链路丢包表征，已由「丢包率」维度覆盖）。原「安全性」维度无直接指标，已于 2026-10 改名为「抗扰动」以免被误读为安全态势
- PromQL 集中在 `app/prometheus/queries.py`：Dashboard 卡片常量（`Q_*`）+ 资源管控的模板函数（`q_cluster_*` / `q_node_*`，按 `cluster` 或 `instance` 参数化）+ GPU 段（`DCGM_FI_DEV_*`，含 FLOPs 推算 `q_*_flops_peak`）+ **NPU 段（`node_npu_*`）**+ `load_cluster_locations()` 加载 `config/cluster_locations.yaml`
- **昇腾 NPU 接入范围：主机详情页与集群详情页**（`/api/metrics/hosts/{instance}` 与 `/api/metrics/clusters/{cluster_id}` 的 `npu` 字段）。**没有进大屏口径**——大屏「算力资源分布」环形图按 `flops.fp64` 聚合，而 NPU 的 int8 是 TOPS、量纲不同，混进同一张图会算错。NPU 算力单独成列（`node_npu.flops_peak`），`node_cpu_flops_peak` 仍只含 CPU
- **算力单位在前端极易写错**：`node_*_flops_peak` 的原始值单位是 **FLOPS/s**，而 NPU 的 int8 是 **TOPS/s**。前端格式化必须**显式阈值换算**（`1e18/1e15/1e12/1e9`），**不能**用「units 数组首项当 GFLOPS 再每次除 1000」的写法——那样差整整 3 个数量级（16 GFLOPS 会显示成 `16 EFLOPS`）。`dashboard.js` 的 `fmtFlops` 是正确写法，`host_detail.html`/`cluster_detail.html`/`clusters.html` 里的同名函数历史上写错过，已统一改正；NPU 的 TOPS 另有 `fmtTops`（单位是 GOPS/TOPS/POPS）
- `PrometheusClient` (`app/prometheus/client.py`) 异步封装 `/api/v1/{query,query_range,targets,labels}`；**所有异常路径返回安全空值**（让调用端走空状态展示而非抛错）
- 生命周期：`main.py` 的 `lifespan` 启动时构造 `PrometheusClient` 与 `cluster_meta`，关闭时 `await app.state.prom.close()`（注意是 `PrometheusClient.close()`，不是 `aclose()`——`aclose()` 是它内层 `httpx.AsyncClient` 的方法）
- **集群元数据只有「省份」没有「大区」**：`config/cluster_locations.yaml` 里已移除 `region` 字段（华中/东北那套），界面统一用 `province`（与 `china.json` 的 `properties.name` 对齐，供地图下钻）。大屏「算力资源分布」环形图按**省份**聚合，「算力中心负载 TOP6」显示 `名称（省份）`，集群列表/主机详情只有「省份」一列。改聚合口径时注意别把 `region` 写回去
- **`cluster_locations.yaml` 里 `orangePI`（显示名已改为「边缘节点」）用的是示意坐标** `[113.6, 28.4]`，**不是真实部署位置**。早期值 `[113.3, 28.1]` 与科大（keda）完全重合，两点在地图上叠在一起。现放在科大附近偏东的位置。**这张地图横向比例极小**（0.1° 经度不足 1px），要拉开距离主要得靠纬度。拿到真实位置后直接改 yaml 即可
- **集群坐标必须落在所属省份的界内**，否则省份下钻时该点被投影到省外、在省地图上**静默消失**（没有任何提示）。曾用 `[114.2, 29.1]`（已落在湖北境内）导致下钻湖南看不到边缘节点
- **省份下钻的缩放/居中算法**（`dashboard.js` 的 `buildMapOption()`）：`geoCenter` 用**点集包围盒中心**（不是质心——质心会被个别偏移坐标拉偏，导致点集偏离画面中心）；`geoZoom` 按 **`省图跨度 / 点集跨度 × 0.6`** 计算（`geo` 的 zoom 是相对该 geo 的 bbox 等比缩放，zoom=1 时整幅省图填满容器）。**不能用与省图尺寸无关的经验公式**（早先的 `5 + log2(1/maxSpan)` 会让点集跨度变大时 zoom 变小、省界出画，边缘点被推出可视范围）
- **下钻时的坐标兜底**：`clampToProvince()` 把越出省界的坐标钳回该省 bbox（`provinceBBox` 在下钻时由 `featureBBox()` 从 china.json 算出）。这样即使坐标填错到邻省，点仍会显示在省界边缘而不是凭空消失
- **长沙（`[112.9,28.2]`）与科大（`[113.3,28.1]`）坐标很近**：`dashboard.js` 通过 `LABEL_POS = { keda: 'left', changsha: 'right', orangePI: 'top' }` 错开**标签文字方位**避免文字互相遮挡（只调标签位置，不改经纬度）
- **集群清单有两处来源，加集群必须同时改**：`prometheus/prometheus.yml` 注入 `cluster` 标签，`config/cluster_locations.yaml` 提供名称/省份/经纬度。当前两边已对齐为 **7 个**：`changsha`(长沙)、`keda`(科大)、`shenyang`(沈阳)、`guidian`(桂电)、`nanjing`(南京)、`guangzhou`(广州)、`orangePI`(边缘节点)；`zhuzhou`（株洲）已移除（仓库与运行中的 `/opt/prometheus/prometheus.yml` 均已核实）。**backen 的集群列表以元数据为准**（`api.py` 里 `cids = list(cluster_meta.keys())`），不是以 Prometheus 实际的 `cluster` 标签为准——所以只改 `prometheus.yml` 而不加 yaml，该集群**在界面上完全看不到**（地图散点、资源管控集群列表都会漏）；反过来只加 yaml 则没有节点数据
- **`guidian` 的 `province` 目前写的是 `桂林省`，而 `china.json` 里的名称是 `广西壮族自治区`**：按 `province` 精确匹配省名（大屏环形图按省份聚合、省份下钻）会对不上，改这里时注意与 `china.json` 的 `properties.name` 保持一致
- 配置：`app/config.py` 的 frozen dataclass `Settings`，`from_env()` 读取环境变量
- **前端资源的真实位置在 `backen/app/` 下，不是 `backen/` 下**：`app/templates/`（base/dashboard/health/shell/clusters/cluster_detail/host_detail/resource_base）与 `app/static/`（css/js/data/china.json/logo/vendor）。`main.py` 用 `BASE_DIR = Path(__file__).resolve().parent`（即 `app/`）挂载 Jinja2 与 `/static`，`PROJECT_DIR = BASE_DIR.parent`（即 `backen/`）只用于定位 `config/cluster_locations.yaml`。**`backen/templates/` 是空目录残留**、`backen/static/` 根本不存在
- **资源管控三页（集群列表/集群详情/主机详情）为简约风，独立于 `.res-ui` 作用域**：专用样式 `app/static/css/resource.css`、共享工具 `app/static/js/resource.js`（格式化、图标+文字徽章、`kvRows()`、`ChartCard` 组件）由 `resource_base.html` 引入；改动不要写进全局 `layout.css`/`components.css` 以免影响 `/health` 与 iframe 壳。大屏（`dashboard.*`）为暗色科技风，样式全部收在 `.dashboard-screen` 下
- **「未采集显示 —」与「不具备不显示」是两条不同规则，改详情页必须遵守**：
  - 适用但未采集到值（含离线主机、权限读不到的 `dmi.system_vendor`）→ 渲染条目并显示 `—`（数值 `0` 是真实读数，正常显示 `0`，不当 `—`）
  - 该类主机**不具备的信息类型 → 对应 DOM（条目/面板/表格列/图表卡）完全不生成**：无 GPU（`gpu_count`/`gpus`/`gpu_models` 全空）不建 GPU 区块与图表；无 NPU 不建 NPU 区块与图表；虚拟机/开发板无 `thermal_zone` 上报时不显示温度 KPI、温度图表与温度分区面板；开发板（ARM 设备树）只显示「开发板与设备树」与 ARM CPU 字段（`cpu_core`/`cpu_arch_version` 等），**不渲染 DMI/BIOS/每核线程/cpufreq 频率范围行**，x86 反之。前端用 `sessionStorage` 缓存已见能力，节点短暂掉线时保留原有区块并显示 `—`；能力相关图表只在能力签名变化时重建，平时原地更新数据避免闪烁
- **`backen/README.md` 有三处过时，别照着它写**：目录树仍写 `backen/templates/`+`backen/static/`（实际在 `app/` 下）；API 表只列 9 个 `/api/metrics` 端点、**漏了 `/qos` 与 `/screen`**（实际 11 个）；环境变量表只列 4 个、**漏了 `NETWORK_RATED_MBPS` 与 4 个 `SHELL_*_URL`**（实际 9 个）。以本文档为准
- `cache_response()` **只设 `Cache-Control` 响应头**（`cards_cache_s=4` / `charts_cache_s=28`），**不是服务端缓存**——没有内存存储、没有 TTL、没有 single-flight。每次轮询都真实打到 Prometheus，别把它当性能优化手段
- 前端是原生 JS + ECharts，**无构建步骤**；SSR 首屏填充初始快照后靠轮询 5s / 30s
- **ECharts 必须用本地 vendor 副本，不要改回 CDN**：`app/static/vendor/echarts.min.js`（5.5.0，Apache-2.0，来自 npm `echarts@5.5.0` 的 `dist/echarts.min.js`）。模板引用 `/static/vendor/echarts.min.js`。**本环境无外网出口**——`cdn.jsdelivr.net` / `unpkg.com` DNS 与连接均超时（`registry.npmmirror.com` 反而可达），而 `<script src="https://...">` 是**解析阻塞**的：CDN 不通时浏览器要等连接超时才执行 `dashboard.js`，整页看起来就是"加载不出数据"。Google Fonts 同理已从 `base.html` 移除（`variables.css` 的字体栈已有 `PingFang SC`/`Microsoft YaHei`/monospace 回退）。需要其它 ECharts 版本时用 `npm pack echarts@<ver>`（npmmirror 源）解出 `dist/echarts.min.js` 覆盖，并确认 `echarts.graphic.LinearGradient` 等 API 仍在
- **集群数据与 ECharts 解耦**：`dashboard.js` 的 `refreshMapData()` 独立轮询 `/api/metrics/map`，**不能**塞回 `initMap()`——后者开头有 `typeof echarts === 'undefined'` 早退，一旦 ECharts 加载失败，里面的 fetch 不执行，「算力中心负载 TOP6」列表和「节点状态」药丸（两者本来不需要 ECharts）会跟着一起空白
- **系统 Logo（方案 A「算核」）已接入，文件在 `app/static/logo/`**：`logo-light.svg`（亮底，顶栏用）/ `favicon.svg`（页签图标，深色几何 + 深色圆角底）。**大屏（态势总览）不显示 Logo**——`base.html` 的顶栏标识包在 `{% block header_logo %}` 里，`dashboard.html` 用 `{% block header_logo %}{% endblock %}` 覆盖成空；大屏自己的 `.ds-header` 里也没有标识（`.ds-brand-logo` 那套已删除，`logo-dark.svg` 已一并移除）。顶栏是**浅色**（资源管控中心与四个壳页面都走 `base.html`），所以用 `logo-light.svg`——**选配色看底色、不看页面类型**。用的是**紧凑版**几何（去虚线监控环、线条加粗、枢纽节点改实心）——**方案 A 原稿在 34px 下会糊成脏灰**（虚线环 `stroke-width` 2.5–6 + 12 根 `stroke-width` 4 的引脚退化成亚像素噪点），改尺寸前先按实际像素渲染验证，别凭矢量源文件判断。**设计稿与备选方案已删除**（原 `doc/logo/`），仓库里只保留实际在用的两个 SVG；需要其它配色/尺寸时照 `logo-light.svg` 的几何重画，别指望还有源文件可找
- **系统全称是「算力网络服务质量控制系统」（无「原型」二字）**。改动时注意 `base.html` 的 `<title>` 默认值与 `<span class="header__title">`、以及 `routers/dashboard.py` 传的 `title` 上下文——三处**各写了一份**同名文案，改一处漏一处会让浏览器标题栏与页内顶栏不一致。`references/` 下是旧版独立 Dashboard（已被 `backen/` 取代），**不要跟着改**
- **大屏地图的布局参数不能想当然**：`china.json` 的 bounding box **含南海诸岛**，整体中心被拉偏下——按 `layoutCenter:['50%','50%']` + `layoutSize:'92%'` 布局时，**北方陆地（黑龙江/漠河）会被容器顶部裁掉**，而底部南海又占掉三成高度。当前全国视图用 `['50%','58%']` + `'96%'`：地图下移并放大，漠河完整露出（实测 y≈16px），台湾/海南完整，代价是南海最南端被容器底部遮住约 70px（那部分本就是海洋）。**放大与下移必须配对调**——放大是**以 layoutCenter 为中心**向两端扩张的，只放大反而让漠河更靠上。改这两个值前，用 `chart.convertToPixel({geoIndex:0}, [lng,lat])` 量关键点（漠河/三亚/台湾南端/曾母暗沙）的屏幕 y 坐标，别靠目测；量的时候要在**真实页面**里量，单独建页测量会因缺少 geo 系列而得出不同的布局结果。省份下钻用 `center`+`zoom` 定位，与 `layoutCenter`/`layoutSize` 互斥，不受影响
- **大屏「算力枢纽」与「算力集群」是两个不同的概念，别混用**：
  - **算力集群**（顶部 KPI 与地图统计条的「算力集群 N 座/个」）= **在线集群数**，来自 `online_clusters`
  - **算力枢纽**（地图上的脉冲大点，`effectScatter`）= **FP64 峰值算力 > 1 TFLOPS** 的集群（阈值常量 `HUB_FLOPS_THRESHOLD`）；其余集群是「边缘节点」（小点，`scatter`）。两者仅靠大小 + 涟漪区分，图例只区分 4 种**状态**颜色
  - 判定必须**显式按算力阈值筛选**，不能取数组前 N 个：后端遍历的是 `set`（Python 字符串哈希默认随机化），不排序的话 hub/edge 划分**每次 backen 重启都会漂移**——同一个集群上次是枢纽、下次变边缘节点。故 `buildMapOption()` 先按 `flops.fp64` 降序排序再按阈值切分（与 TOP6「算力中心」列表同一算力口径）
  - **算力枢纽的 int8 与 CPU/GPU 的 FLOPS 不可混算**：`node_npu_flops_peak{precision="int8"}` 是 TOPS 不是 FLOPS，地图算力聚合只用 `flops.fp64`

**大屏排障要点**：PromQL 写错是**静默失败**。聚合函数必须小写（`sum()` 而非 `SUM()`，大写会被 Prometheus 判解析错误返回 422）；指标名写错则返回空向量。两种情况都会被 `raise_for_status()` + `asyncio.gather(return_exceptions=True)` 吞掉，表现为指标卡显示 "—" 且**无任何报错**。改 PromQL 后若卡片仍空，先确认指标在 QoSController/collector 的 `/metrics` 中真实存在。

## netSim/ 架构要点

- `cmnet.py` 是 CMNetTopo（继承 `mininet.topo.Topo`）+ `run_cmnet()` 启动脚本，**不是 Python 包**
- 同目录的 `netSim.py` 与 `QoSController/netSim.py` **内容逐字节相同**（另一套双交换机/环形/电信骨干拓扑脚本），别把它和 `cmnet.py` 混淆；`netSim/README.md` 只描述了 `cmnet.py`
- 拓扑 4 级：L1 超级核心 (3 节点全互联) → L2 大区中心 (5 节点 pentagon 环) → L3 省网核心 (5/10/23/31 省按 `--scale`) → L4 城域接入 (树形，depth × width 由 `--prov-depth`/`--prov-width` 控制)
- DPID 统一 16 hex（`00000000{L:02x}{idx:06x}`），由 `_dpid(level, idx)` 工具函数生成；idx 编码见该函数 docstring（L1/L2/L3 为 `(super_idx|region_idx|prov_idx << 16) | 1`，L4 为 `(prov_idx << 16) | (depth << 8) | pos`）。**注意 `cmnet.py` 模块顶部 docstring 里写的 `00000000{L:02x}{idx:02x}0001` 是过时的**（那是控制器侧 `netSim.py` 的格式，且少一位），以 `_dpid()` 实现为准
- 历史上为适配 Mininet 2.3+/3.x 修过 4 类致命问题（`pairs` 用错 region code、`addSwitch()` 返回值类型、Metro 层 DPID 只 14 hex、`province_to_parent` 缺 'bj'/'sh'）。详见 `netSim/README.md` 的「2026-10 重构修复记录」——改拓扑构造逻辑前先读，避免重新踩坑
- **`setup_host_routes()` 在 `net.start()` 之后自动执行，给每台主机补跨网段路由**——主机分属不同 /24（`ts1~3`=`10.0.1.0/24`、`hp1~N`=`10.0.2.0/24`、`hm{省}{序号}`=`10.1.{省号}.0/24`）但**共用同一二层广播域**。Mininet 不会自动配跨网段路由，默认只有一条 `scope link` 直连路由，于是 `pingall` 表现为「同网段通、跨网段全 X」——**这是路由表问题，不是链路/二层问题**，别去查链路。该函数用 `ip route replace <网段> dev <本机接口>`（link scope，无 next-hop，邻居解析在该接口完成）补齐，不需要引入网关/路由器节点（会污染拓扑、DPID 与 QoS 的主机采集）。`--no-host-routes` 可跳过

## deploy-tool/ 架构要点

- `deploy.py`（约 2900 行）**只依赖 Python 标准库 + 系统 `ssh` 客户端**，不用 `rsync`/`scp`/pip 包
- **八个子命令**：`list`（看服务器）、`group`（查看/修改分组）、`check`（只读预检：SSH 登录、目标目录可写、远端 `tar`/`/usr/bin/python3`）、`deploy`（打包并上传）、`start`/`stop`/`restart`/`status`（远端后台任务管理）。`group` 另有 5 个子命令 `list`/`add`/`remove`/`set`/`delete`。服务器清单、任务定义与全局默认在 `servers.json`
- **远端后台任务**：`start` 用 `nohup setsid` 在远端拉起常驻进程（如 `collector/metrics_exporter.py`），PID 写 `/opt/CPQS/.run/<任务>.pid`，日志写 `/opt/CPQS/logs/<任务>.log`（两个目录已在 `.deployignore` 里排除，不会外发）。任务命令里的 Python 解释器**约定**用绝对路径 `/usr/bin/python3`（非交互 SSH 的 PATH 可能命中 conda/pyenv）——但这是**约定不是强制**，代码不会校验或改写命令；`check` 只会探测远端有没有这个解释器并告警。`stop` 停止前比对 `/proc/<pid>/cmdline` 防 PID 复用误杀；进程秒退会被检出并回报日志尾部。任务定义在 `servers.json` 的 `tasks` 段（内置默认 `collector`），支持每台服务器私有化覆盖（`enabled:false` 可关停）。`deploy --restart-tasks` 可在部署后自动重启任务
- **`--target` 填的是 `servers.json` 里的 `name`**。当前清单为 **19 台**（以 `deploy.py list` 的输出为准，不要凭记忆写名字）：

  | 服务器 | 登录用户 | 主机 | SSH 端口 | 分组 |
  |--------|----------|------|----------|------|
  | `X1` / `X5` | xfusion | 134.175.151.196 | 1011 / 1015 | `kd` |
  | `X2` / `X3` | xfusion | 134.175.151.196 | 1012 / 1013 | `zz` |
  | `gd` | guet | 182.91.14.5 | 5282 | — |
  | `L2` / `L3` | hello | 101.34.209.104 | 1022 / 1023 | `sy` |
  | `sy1`–`sy4` | u | 101.34.209.104 | 20021–20024 | `sy`,`sy1` |
  | `bpi1` / `bpi2` | HwHiAiUser | 62.234.30.254 | 1051 / 1052 | `bpi` |
  | `cs1`–`cs4` | chenyuansheng | 36.137.29.152 | 6000–6003 | `cs` |
  | `nj1` / `nj2` | user1 | 1.13.160.106 | 6000 / 6001 | `nj` |

  分组共 7 个：`kd`、`zz`、`sy`、`sy1`、`bpi`、`cs`、`nj`。**注意服务器名、分组名、Prometheus `cluster` 标签是三套命名体系，端口也不通用**：SSH 端口 ≠ 指标抓取端口，分组名 ≠ `cluster` 标签（例如 `cs` 组 SSH 6000–6003 对应 `cluster=changsha` 的抓取目标 `36.137.29.152:9100–9103`；`bpi` 组 `62.234.30.254` 的 SSH 1051/1052 对应 `cluster=orangePI` 的抓取目标 `62.234.30.254:9151/9152`）。服务器可以属于多个分组（`sy1`–`sy4` 同属 `sy` 和 `sy1`）
- **分组在 `servers.json` 顶层 `group` 段**（`{"kd": ["X1","X5"], ...}`），**不在 `servers[]` 里写 `group` 字段**；一台服务器可属于多个分组，`--group` 多选取并集。用 `deploy.py group list/add/remove/set/delete` 维护，写回是「临时文件 + 正式解析器校验 + `os.replace`」的原子操作。旧版 `servers[].group` 仍兼容读取（告警提示迁移），任一次 group 写操作会把它折叠进顶层 `group` 并删掉旧字段
- 流水线：本地遍历源目录（应用排除规则）→ 生成 `tar.gz`（文件权限优先从 git 索引读取）→ 经 `ssh` 把归档从 stdin 传给远端 → 远端 `tar -xzf - -C /opt/CPQS` → 以 stdout 中的 `CPQS_DEPLOY_OK` 标记判定成功
- **默认覆盖式部署**：同名文件被替换，但远端已有、本次归档中没有的文件**不会删除**（保护日志、`.env`、虚拟环境）。需要完全一致时由人工备份后清理
- 排除规则来源顺序：内置（`.git`/`.svn`/`.hg` + 部署工具自身）→ `deploy-tool/.deployignore` → 根目录 `.deployignore` → `--exclude`。**注意 `servers.json` 里的 `exclude` 段是死配置**——它会被解析进 `Config.exclude` 但**没有任何消费方**，写了不生效（本仓库当前是空数组，故无影响；别指望改它能排除文件）。语法不支持 `!` 取反（遇到直接报错而非静默失效）
- 私钥默认 `~/.ssh/id_rsa`，`BatchMode=yes` 不弹密码；带 passphrase 的私钥需先 `ssh-add`。主机密钥默认 `accept-new`
- 多台部署需交互输入 `yes`，非交互环境加 `--yes`；并发数代码默认 4，但 `servers.json` 的 `jobs` 设为 **5**，本仓库实际按 5 并发
- **`deploy-tool/README.md` 的服务器表与 `--target D1` 等示例同样过时**（与本文档修订前的状态一致），示例命令请以 `deploy.py list` 的实时输出为准
- README 里提到的 `deploy-tool/tests/test_deploy.py` **在本仓库中不存在**，离线单测命令暂时跑不通

## 验证

仓库**无 linter 配置、无 CI**；三项能力的端到端测试工具位于 `tests/`（运行 `python3 tests/run_all_tests.py` 一键复现，默认在 8080 主控制器与既有 `cmnet` 拓扑上实测并按精确 PID 干净重启 8080 ryu-manager，使用说明见 `tests/README.md`）。其余子系统只能做语法检查和构造级 dryrun：

```bash
# collector（必须在 collector/ 目录下）
cd collector && python -m py_compile host_collector.py metrics_exporter.py gpu_collector.py

# backen
cd backen && python -m py_compile app/*.py app/*/*.py

# netSim（dryrun，无需 sudo）
python3 -c "
import importlib.util as u
s = u.spec_from_file_location('m','netSim/cmnet.py')
m = u.module_from_spec(s); s.loader.exec_module(m)
t = m.CMNetTopo(scale='medium', prov_depth=2, prov_width=2)
print('sw=', len(t.switches()), 'ln=', len(t.links()), 'ho=', len(t.hosts()))
"   # 期望 sw=58 ln=96 ho=33

# deploy-tool（语法检查 + 只读预检，不写远端）
python3 -m py_compile deploy-tool/deploy.py
python3 deploy-tool/deploy.py list
python3 deploy-tool/deploy.py status --all   # 只读：查远端后台任务状态
```

端到端验证只能靠实际起服务：起 collector → Prometheus 里查 `up` → 起 backen 看 `/api/metrics/overview` 是否非空。

## Python 版本约束

| 子系统 | Python 版本 | 原因 |
|--------|-------------|------|
| `collector/` | 3.6+ | 标准库（可选 `pynvml`） |
| `backen/` | 3.9+ | FastAPI / asyncio |
| `netSim/` | 3.7+ | Mininet 兼容 |
| `deploy-tool/` | 3.9+ | 仅标准库 |
| `QoSController/` | **3.8 only** | RYU / eventlet 在 3.10 装不起来（`collections.MutableMapping` 已移除）；不支持 `float | None` 语法（用 `Optional[float]`） |

**改控制器代码必须用 Python 3.8 验证**：`/usr/bin/python3.8 /usr/local/bin/ryu-manager`（本机 `ryu-manager` 的 shebang 就是 `#!/usr/bin/python3.8`；系统默认 `python3` 是 3.10）。「不能用 `X | None`」这条对**没有** `from __future__ import annotations` 的文件成立——`QoSController/algo/predict.py` 与 `algo/routing.py` 带了该 import，注解不求值，因此可以在那里写 PEP604 语法；其余控制器文件目前一律用 `Optional[float]`，新代码照此办理

## 环境变量（backen）

| 变量 | 默认 | 说明 |
|------|------|------|
| `PROMETHEUS_URL` | `http://192.168.10.31:9090` | Prometheus HTTP API |
| `CLUSTER_META_PATH` | `config/cluster_locations.yaml` | 集群经纬度元数据（相对 `backen/`） |
| `REQUEST_TIMEOUT_S` | `3.0` | 单次 Prometheus 查询超时 |
| `NETWORK_RATED_MBPS` | `1000.0` | 网络额定带宽，QoS 雷达「带宽余量」维度的基准 |
| `SHELL_NETWORK_URL` | `http://192.168.10.31:8080/` | `/network` 壳的 iframe 地址（QoSController Web UI，**内网直连地址**） |
| `SHELL_TASK_URL` | `http://134.175.151.196:32000/cluster-manage` | `/task` 壳的 iframe 地址 |
| `SHELL_TELEMETRY_URL` | `http://134.175.151.196:39280/pages/vis.html` | `/telemetry` 壳的 iframe 地址 |
| `SHELL_COMPUTE_URL` | `http://134.175.151.196:8765` | `/compute` 壳的 iframe 地址 |
| `HEALTH_PROBE_SAMPLES` | `3` | `/health` 页面每台服务器采样次数（取中位数） |
| `AUTH_USERNAME` / `AUTH_PASSWORD` | `zinb` / `zinb1234` | 登录用户名与密码（仅环境变量或 `app/config.py` 默认配置，不打印到页面/日志） |
| `AUTH_SECRET` | 每次启动随机生成 | 会话 Cookie HMAC 签名密钥；不固定时重启服务即让旧登录态全部失效 |
| `AUTH_SESSION_TTL_S` | `86400` | 登录 Cookie 有效期（秒，默认 24 小时） |

### 用户登录保护（backen）

- 路由在 `app/routers/auth.py`：`GET/POST /login`（表单用 `urllib.parse.parse_qs` 解析，**不依赖 python-multipart**）、`GET/POST /logout`；模板 `app/templates/login.html`（自带内联样式与 `/static/logo/logo-light.svg`）。登录成功 303 回跳 `next`（经 `safe_next_url()` 限制为站内路径防 open-redirect）。
- 会话实现 `app/auth.py`：HMAC-SHA256 签名的 Cookie `cpqs_session`（`HttpOnly`、`SameSite=Lax`），密码校验用 sha256 摘要 + `compare_digest`。
- 全局守卫在 `main.py` 的 `@app.middleware("http")`：**只豁免 `/login` 和 `/static/`**。未登录访问页面 302 跳 `/login?next=...`，访问 `/api/*` 返回 `401 JSON`；合法请求把用户名写进 `request.state.username`，由 `menu.py` 的 `base_context()` 注入模板（`base.html` 右上角显示当前用户名与「退出登录」，不要再写死「研发人员」）。新增公开路由（如健康检查探针）时需显式加进中间件豁免名单

backen 不做反向代理，**浏览器必须能直连上述地址**，否则 iframe 空白（页面本身仍正常渲染）。`134.175.151.196` 是任务/遥测/算力三个子系统的默认入口，`192.168.10.31` 是 lab 内网地址（同时也是本机网卡 IP）。

## 常见任务

### 新增指标
1. 修改 `collector/host_collector.py` 或 `gpu_collector.py` 的采集逻辑
2. 更新 `collector/METRICS.md`（指标名必须与实际输出严格一致）
3. 如需在 Dashboard 展示，修改 `backen/app/prometheus/queries.py` 的 PromQL
4. 语法检查：`cd collector && python -m py_compile *.py`
5. 部署并重启：`python3 deploy-tool/deploy.py deploy --all --restart-tasks`

### 修改 Dashboard
1. 前端无构建步骤，直接改 `backen/app/templates/*.html` 和 `backen/app/static/js/*.js`
2. PromQL 集中在 `backen/app/prometheus/queries.py`
3. 本地验证：`cd backen && uvicorn app.main:app --reload`
4. **PromQL 聚合函数必须小写**（`sum()` 不是 `SUM()`），否则静默失败显示 "—"

### 修改拓扑
1. 编辑 `netSim/cmnet.py` 的 `CMNetTopo` 类
2. Dryrun 验证（无需 sudo）：见「验证」一节的 dryrun 命令
3. 启动：`sudo python3 cmnet.py --scale medium --controller-ip 127.0.0.1`

### 新增服务器
1. 编辑 `deploy-tool/servers.json` 的 `servers` 数组
2. 添加分组：`python3 deploy-tool/deploy.py group add <组名> <服务器名>`
3. 预检：`python3 deploy-tool/deploy.py check --target <服务器名>`
4. 在 `prometheus/prometheus.yml` 添加抓取目标（需重启 Prometheus）
5. 在 `backen/config/cluster_locations.yaml` 添加集群元数据（如需在地图显示）

### 排查指标缺失
1. 检查采集器：`curl http://<ip>:<port>/metrics | grep <指标名>`
2. 检查 Prometheus：在 Prometheus UI 执行 PromQL 查询
3. 检查 `prometheus/prometheus.yml` 的 `cluster`/`location` 标签注入
4. 检查 backen 日志：Dashboard 不报错但显示 "—" 时，PromQL 可能写错或指标不存在
5. 验证 `qos_*` 指标：确认 QoSController 在 8080 端口运行且 `/metrics` 可访问
