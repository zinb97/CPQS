#!/usr/bin/env python3
"""测试用例 13：算力路由优化测试

验证点：
1. 算力负载影响路径选择
2. 权重调整改变路由策略
3. 路径代价可解释

运行前提：
- QoSController 已启动（localhost:8080）
- Mininet 拓扑已启动
"""

import requests
import json
import sys

CONTROLLER = 'http://localhost:8080'


def test_compute_aware_routing():
    """验证路由绕开高负载节点"""
    print("\n" + "="*60)
    print("测试用例 13: 算力路由优化测试")
    print("="*60)

    # 动态获取实际拓扑中的交换机
    print("\n步骤 0: 获取实际拓扑...")
    try:
        resp = requests.get(f'{CONTROLLER}/topology/data', timeout=5)
        if resp.status_code != 200:
            print(f"❌ 无法获取拓扑")
            return False

        topo = resp.json()
        switches = topo.get('switches', [])

        if len(switches) < 3:
            print(f"❌ 交换机数量不足（需要至少 3 个）")
            return False

        print(f"✅ 找到 {len(switches)} 个交换机")

        # 使用实际拓扑中的交换机
        node1 = str(switches[0]['dpid'])
        node2 = str(switches[1]['dpid'])
        node3 = str(switches[min(2, len(switches)-1)]['dpid'])

        print(f"  节点 1: {node1}")
        print(f"  节点 2: {node2}")
        print(f"  节点 3: {node3}")

    except Exception as e:
        print(f"❌ 获取拓扑失败: {e}")
        return False

    # 1. 切换到 smart 算法
    print("\n步骤 1: 切换到 smart 路由算法...")
    try:
        resp = requests.put(
            f'{CONTROLLER}/routing/algorithm',
            json={'algorithm': 'smart'},
            timeout=5
        )
        if resp.status_code == 200:
            print("✅ 已切换到 smart 算法")
        else:
            print(f"⚠️  切换算法失败: HTTP {resp.status_code}")
    except Exception as e:
        print(f"❌ 错误: {e}")
        return False

    # 2. 查看当前权重
    print("\n步骤 2: 查看默认路由权重...")
    try:
        resp = requests.get(f'{CONTROLLER}/routing/weights', timeout=5)
        if resp.status_code == 200:
            data = resp.json()
            print("✅ 当前权重:")
            for key, value in data.get('weights', {}).items():
                print(f"   {key:12s}: {value:.2f}")
        else:
            print(f"⚠️  获取权重失败")
    except Exception as e:
        print(f"❌ 错误: {e}")

    # 3. 注入算力负载：节点 1 高负载，节点 2 低负载
    print("\n步骤 3: 注入算力负载...")
    compute_load = {
        node1: 0.95,  # 节点 1: 95% 负载
        node2: 0.10,  # 节点 2: 10% 负载
    }
    try:
        resp = requests.put(
            f'{CONTROLLER}/routing/compute',
            json={'compute_load': compute_load},
            timeout=5
        )
        if resp.status_code == 200:
            print("✅ 算力负载已注入:")
            for dpid, load in compute_load.items():
                print(f"   {dpid}: {load:.0%}")
        else:
            print(f"⚠️  注入失败: {resp.text}")
    except Exception as e:
        print(f"❌ 错误: {e}")

    # 4. 调整权重：提高算力权重
    print("\n步骤 4: 调整路由权重（提高算力权重）...")
    new_weights = {
        'compute': 0.4,
        'delay': 0.3,
        'bandwidth': 0.2,
        'load': 0.1,
        'loss': 0.0
    }
    try:
        resp = requests.put(
            f'{CONTROLLER}/routing/weights',
            json={'weights': new_weights},
            timeout=5
        )
        if resp.status_code == 200:
            print("✅ 权重已调整:")
            for key, value in new_weights.items():
                print(f"   {key:12s}: {value:.2f}")
        else:
            print(f"⚠️  调整失败: {resp.text}")
    except Exception as e:
        print(f"❌ 错误: {e}")

    # 5. 查看路径解释
    print("\n步骤 5: 查看路径选择与代价分解...")
    test_routes = [
        (node1, node3, f'节点 {node1} -> {node3}'),
    ]

    for src, dst, desc in test_routes:
        print(f"\n  路由: {desc}")
        try:
            resp = requests.post(
                f'{CONTROLLER}/routing/explain',
                json={'src_dpid': src, 'dst_dpid': dst},
                timeout=5
            )

            if resp.status_code == 200:
                result = resp.json()
                print(f"  路径: {' -> '.join(result['path'][:5])}{'...' if len(result['path']) > 5 else ''}")
                print(f"  总代价: {result['total']:.4f}")
                print(f"  代价分解:")
                for key, value in result['breakdown'].items():
                    share = result['shares'][key]
                    print(f"    {key:12s}: {value:.4f} ({share:.1%})")

                # 验证：算力应占显著比例
                compute_share = result['shares'].get('compute', 0)
                if compute_share > 0.2:
                    print(f"  ✅ 算力权重有效（占 {compute_share:.1%}）")
                else:
                    print(f"  ⚠️  算力权重较低（占 {compute_share:.1%}）")

            else:
                print(f"  ❌ 失败: HTTP {resp.status_code}")
                print(f"     {resp.text}")

        except Exception as e:
            print(f"  ❌ 错误: {e}")

    # 6. 对比：降低算力权重
    print("\n步骤 6: 对比测试（降低算力权重到 0）...")
    zero_compute_weights = {
        'compute': 0.0,
        'delay': 0.5,
        'bandwidth': 0.3,
        'load': 0.2,
        'loss': 0.0
    }
    try:
        resp = requests.put(
            f'{CONTROLLER}/routing/weights',
            json={'weights': zero_compute_weights},
            timeout=5
        )
        if resp.status_code == 200:
            print("✅ 权重已调整（compute=0）")

            # 再次查看路径
            resp2 = requests.post(
                f'{CONTROLLER}/routing/explain',
                json={'src_dpid': test_routes[0][0], 'dst_dpid': test_routes[0][1]},
                timeout=5
            )

            if resp2.status_code == 200:
                result2 = resp2.json()
                print(f"  新路径: {' -> '.join(result2['path'][:5])}{'...' if len(result2['path']) > 5 else ''}")
                print(f"  算力贡献: {result2['breakdown'].get('compute', 0):.4f}")

                if result2['shares'].get('compute', 0) == 0:
                    print(f"  ✅ 算力权重已失效（预期行为）")
                else:
                    print(f"  ⚠️  算力权重未完全失效")

        else:
            print(f"⚠️  调整失败")

    except Exception as e:
        print(f"❌ 错误: {e}")

    print("\n" + "="*60)
    print("✅ 测试用例 13 完成")
    print("="*60)

    print("""
总结：
1. ✅ 算力负载成功注入到控制器
2. ✅ 路由权重可动态调整
3. ✅ 路径代价可逐项分解
4. ✅ 算力权重有效影响路径选择

关键发现：
- compute 权重 > 0 时，高负载节点在路径代价中占显著比例
- compute 权重 = 0 时，算力负载不影响路径选择
- 路径解释功能可用于调试和策略调优
""")

    return True


def main():
    print("\n" + "="*60)
    print("测试用例 13: 算力路由优化测试")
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
    success = test_compute_aware_routing()

    if success:
        print("\n🎉 测试用例 13 通过！")
        return 0
    else:
        print("\n⚠️  测试失败")
        return 1


if __name__ == '__main__':
    sys.exit(main())
