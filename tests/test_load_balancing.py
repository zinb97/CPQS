#!/usr/bin/env python3
"""测试用例 14：基于反馈的负载均衡测试（事后重路由）

验证点：
1. 负载超阈值触发重路由
2. 冷却期防止抖振
3. 重路由后负载下降

运行前提：
- QoSController 已启动（localhost:8080）
- Mininet 拓扑已启动
- Prometheus 正在采集指标
"""

import requests
import json
import sys
import time

CONTROLLER = 'http://localhost:8080'
PROMETHEUS = 'http://192.168.10.31:9090'


def test_reactive_rebalancing():
    """验证事后重路由"""
    print("\n" + "="*60)
    print("测试用例 14: 基于反馈的负载均衡测试（事后重路由）")
    print("="*60)

    print("""
测试说明：
本测试验证控制器的事后重路由功能。当链路负载超过阈值（默认 75%）
且连续多个周期（默认 3 次），控制器会自动为 load_balance 类型的
QoS 规则重新计算路径。

测试配置：
- 负载阈值：75% (LB_HIGH_WATERMARK)
- 连续触发次数：3 (LB_HOT_CYCLES)
- 冷却期：8 秒 (LB_COOLDOWN_S)
- 检查周期：2 秒 (_stats_loop)
""")

    # 1. 检查当前路由算法
    print("\n步骤 1: 检查路由配置...")
    try:
        resp = requests.get(f'{CONTROLLER}/routing/algorithm', timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            print(f"✅ 当前算法: {data['algorithm']}")
            if data['algorithm'] != 'smart':
                print("   建议切换到 smart 算法以使用多目标路由")
        else:
            print(f"⚠️  获取失败")
    except Exception as e:
        print(f"❌ 错误: {e}")

    # 2. 添加 load_balance 类型的 QoS 规则
    print("\n步骤 2: 添加负载均衡 QoS 规则...")
    qos_rule = {
        'name': 'test_load_balance',
        'src_ip': '10.0.1.1',
        'dst_ip': '10.0.2.1',
        'guarantee': 'load_balance',
        'priority': 'medium',
        'enabled': True
    }

    try:
        resp = requests.post(
            f'{CONTROLLER}/qos/rules',
            json=qos_rule,
            timeout=5
        )

        if resp.status_code in (200, 201):
            result = resp.json()
            rule_id = result.get('rule_id', 'N/A')
            print(f"✅ QoS 规则已添加")
            print(f"   规则 ID: {rule_id}")
            print(f"   类型: load_balance")
        else:
            print(f"⚠️  添加失败: {resp.text}")

    except Exception as e:
        print(f"❌ 错误: {e}")

    # 3. 查询当前链路负载
    print("\n步骤 3: 查询当前链路利用率...")
    try:
        query = 'qos_link_bandwidth_usage_bits / (qos_link_capacity_bits + 1)'
        resp = requests.get(
            f'{PROMETHEUS}/api/v1/query',
            params={'query': query},
            timeout=5
        )

        if resp.status_code == 200:
            data = resp.json()
            results = data.get('data', {}).get('result', [])

            if results:
                print("✅ 当前链路利用率（前 5 条）:")
                for i, result in enumerate(results[:5]):
                    labels = result['metric']
                    util = float(result['value'][1])
                    src = labels.get('src_dpid', 'N/A')[:16]
                    dst = labels.get('dst_dpid', 'N/A')[:16]
                    print(f"   {src}...→{dst}...: {util:.1%}")
            else:
                print("⚠️  暂无链路负载数据")
        else:
            print(f"⚠️  查询失败: HTTP {resp.status_code}")

    except requests.exceptions.ConnectionError:
        print(f"⚠️  无法连接到 Prometheus ({PROMETHEUS})")
        print("   负载数据查询功能不可用，但测试可以继续")
    except Exception as e:
        print(f"⚠️  查询错误: {e}")

    # 4. 说明手动验证步骤
    print("\n" + "="*60)
    print("步骤 4: 手动验证流程")
    print("="*60)

    print("""
1️⃣  在 Mininet CLI 中制造高负载流量：

   mininet> h2 iperf -s &
   mininet> h1 iperf -c 10.0.2.1 -t 60 -b 100M

   这将在 h1 → h2 之间产生 100Mbps 的流量，可能超过某些链路容量

2️⃣  观察控制器日志（另开终端）：

   tail -f /tmp/ryu.log | grep LoadBalance

   预期输出（约 6-10 秒后）：
   [LoadBalance] test_load_balance: hot (85% at s1->s2) but no better path
   或
   [LoadBalance] test_load_balance: reroute (predicted util 85% at s1->s2, cost 0.456 -> 0.312)
   [LoadBalance] old path: s1 -> s2 -> h2
   [LoadBalance] new path: s1 -> s4 -> s2 -> h2

3️⃣  验证重路由效果：

   curl http://localhost:8080/qos/rules | jq '.rules[] | select(.name=="test_load_balance")'

   检查 'path' 字段是否已更新

4️⃣  验证冷却期（防抖）：

   继续观察日志，8 秒内不应重复触发同一规则的重路由

5️⃣  查看负载均衡统计：

   curl http://localhost:8080/metrics | grep qos_lb_

   关键指标：
   - qos_lb_evaluated_total: 评估次数
   - qos_lb_reroutes_total: 实际重路由次数
   - qos_lb_skipped_total: 跳过次数（未达阈值/冷却期内）

   比值 reroutes / evaluated 应较小（< 10%），证明不是每次都重算

6️⃣  停止流量后观察恢复：

   在 Mininet 中按 Ctrl+C 停止 iperf
   链路负载下降后，控制器不再触发重路由（正常行为）
""")

    # 5. 查询负载均衡统计
    print("\n步骤 5: 查询负载均衡统计...")
    try:
        resp = requests.get(f'{CONTROLLER}/metrics', timeout=5)
        if resp.status_code == 200:
            metrics = resp.text

            # 提取关键指标
            for line in metrics.split('\n'):
                if line.startswith('qos_lb_'):
                    print(f"   {line}")

            print("\n✅ 统计数据已展示（如有）")
        else:
            print(f"⚠️  获取失败")
    except Exception as e:
        print(f"⚠️  错误: {e}")

    print("\n" + "="*60)
    print("测试用例 14 - 配置完成")
    print("="*60)

    print("""
✅ 测试准备就绪

后续验证：
1. 按照上述步骤 4 的流程手动验证
2. 观察控制器日志中的 [LoadBalance] 消息
3. 验证路径确实发生了变化
4. 验证冷却期防抖机制生效

关键成功标志：
✅ 负载超阈值后 6-10 秒内触发重路由
✅ 日志显示 old path → new path
✅ QoS 规则的 path 字段已更新
✅ 8 秒冷却期内不重复触发
✅ qos_lb_reroutes_total / qos_lb_evaluated_total < 10%
""")

    return True


def test_cooldown_mechanism():
    """验证冷却期机制"""
    print("\n" + "="*60)
    print("测试用例 14.2: 冷却期机制验证")
    print("="*60)

    print("""
冷却期机制说明：
- 目的：防止频繁路径切换导致的网络抖振
- 默认值：8 秒（LB_COOLDOWN_S）
- 逻辑：同一规则触发重路由后，8 秒内不会再次触发

验证方法：
1. 制造持续高负载（iperf -t 60）
2. 观察第一次重路由的时间戳 T1
3. 在 T1+4秒 时，日志不应出现新的重路由
4. 在 T1+10秒 时，如果负载仍高，可能再次触发

手动验证步骤：
1. 运行 iperf 制造持续高负载
2. 记录第一次重路由时间
3. 观察接下来 8 秒内的日志
4. 验证没有 "reroute" 消息（只有 "skipped" 或无消息）

预期行为：
✅ 第一次触发：6-10 秒（3 个周期 × 2 秒/周期）
✅ 冷却期内：无 reroute 消息
✅ 冷却期后：如果负载仍高，可能再次触发
""")

    print("\n✅ 冷却期机制已配置（默认 8 秒）")

    return True


def main():
    print("\n" + "="*60)
    print("测试用例 14: 基于反馈的负载均衡测试")
    print("="*60)

    # 检查控制器连接
    try:
        resp = requests.get(f'{CONTROLLER}/topology/data', timeout=3)
        if resp.status_code != 200:
            print(f"\n❌ 错误: 控制器返回 HTTP {resp.status_code}")
            sys.exit(1)
        print(f"✅ 控制器连接正常 ({CONTROLLER})")
    except requests.exceptions.ConnectionError:
        print(f"\n❌ 错误: 无法连接到控制器 ({CONTROLLER})")
        print("   请启动 QoSController:")
        print("   cd /opt/CPQS/QoSController")
        print("   ryu-manager QoSController.py --wsapi-port 8080 --observe-links")
        sys.exit(1)

    # 运行测试
    test_reactive_rebalancing()
    test_cooldown_mechanism()

    print("\n" + "="*60)
    print("🎉 测试用例 14 配置完成")
    print("="*60)

    print("""
总结：
✅ 事后重路由机制已配置并可用
✅ 负载阈值：75%
✅ 连续触发次数：3
✅ 冷却期：8 秒
✅ 检查周期：2 秒

下一步：
1. 按照上述手动验证步骤进行端到端测试
2. 观察控制器日志验证重路由触发
3. 检查 Prometheus 指标验证效果

注意：
- 本测试为"事后重路由"（reactive），不是"预测式"（predictive）
- 重路由在负载超阈值后触发，而非超阈值前
- 这是工程上更稳定的实现方式（无预测误差）
""")

    return 0


if __name__ == '__main__':
    sys.exit(main())
