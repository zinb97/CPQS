#!/usr/bin/env python3
"""业务服务质量持续优化 - 综合验证脚本

一键运行测试用例 12-14，生成测试报告
"""

import subprocess
import sys
import time
from datetime import datetime


def run_test(test_script, test_name):
    """运行单个测试脚本"""
    print(f"\n{'='*70}")
    print(f"运行 {test_name}")
    print(f"{'='*70}")

    try:
        result = subprocess.run(
            [sys.executable, test_script],
            cwd='/opt/CPQS',
            capture_output=False,
            text=True
        )

        return result.returncode == 0
    except Exception as e:
        print(f"❌ 测试执行失败: {e}")
        return False


def main():
    print("""
╔════════════════════════════════════════════════════════════════════╗
║                                                                    ║
║        业务服务质量持续优化 - 综合验证                              ║
║        研究内容 2.4 测试用例 12-14                                  ║
║                                                                    ║
╚════════════════════════════════════════════════════════════════════╝
""")

    start_time = datetime.now()

    tests = [
        ('tests/test_qos_guarantee.py', '测试用例 12: 服务保障（QoS）算法'),
        ('tests/test_compute_routing.py', '测试用例 13: 算力路由优化'),
        ('tests/test_load_balancing.py', '测试用例 14: 基于反馈的负载均衡'),
    ]

    results = []

    for test_script, test_name in tests:
        success = run_test(test_script, test_name)
        results.append((test_name, success))
        time.sleep(2)  # 短暂延迟，避免测试间相互干扰

    end_time = datetime.now()
    duration = (end_time - start_time).total_seconds()

    # 生成报告
    print(f"\n{'='*70}")
    print("测试报告")
    print(f"{'='*70}")
    print(f"开始时间: {start_time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"结束时间: {end_time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"总耗时: {duration:.1f} 秒")
    print(f"\n{'='*70}")
    print("测试结果汇总")
    print(f"{'='*70}")

    passed = 0
    failed = 0

    for test_name, success in results:
        status = "✅ 通过" if success else "❌ 失败"
        print(f"{test_name}: {status}")
        if success:
            passed += 1
        else:
            failed += 1

    print(f"\n总计: {passed} 通过, {failed} 失败")

    if failed == 0:
        print("""
╔════════════════════════════════════════════════════════════════════╗
║                                                                    ║
║  🎉 恭喜！所有测试通过！                                            ║
║                                                                    ║
║  研究内容 2.4 业务服务质量持续优化 - 功能验证完成                    ║
║                                                                    ║
║  ✅ 2.4.1 确定性服务保障                                           ║
║  ✅ 2.4.2 可扩展算力路由优化                                       ║
║  ✅ 2.4.3 基于反馈的负载均衡                                       ║
║                                                                    ║
╚════════════════════════════════════════════════════════════════════╝
""")
        return 0
    else:
        print("""
╔════════════════════════════════════════════════════════════════════╗
║                                                                    ║
║  ⚠️  部分测试失败                                                   ║
║                                                                    ║
║  请检查：                                                           ║
║  1. QoSController 是否正常运行                                      ║
║  2. Mininet 拓扑是否已启动                                          ║
║  3. Prometheus 是否正在采集指标                                     ║
║  4. 上述详细输出中的错误信息                                         ║
║                                                                    ║
╚════════════════════════════════════════════════════════════════════╝
""")
        return 1


if __name__ == '__main__':
    sys.exit(main())
