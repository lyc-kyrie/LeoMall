#!/usr/bin/env python3
"""C3-2 阶梯容量压测脚本生成（复用 gen_jmx 模板）。
券 903（库存 10000、不限领）；tokens.csv 每用户独立 IP，避开 IP 限流；
loops=1 时每用户至多 2 并发（2000 线程 recycle 1000 用户），低于用户限流 5/s。
ramp=2s 复现历史连接拒绝拐点（SECKILL-INTEGRATION-PLAN.md 调优前 471 拒绝）。
运行：java -Xms1g -Xmx3g -jar D:\\apache-jmeter-5.6.3\\bin\\ApacheJMeter.jar -n -t cap-2000.jmx -l cap-2000.jtl
"""
from gen_jmx import gen

if __name__ == '__main__':
    for n in (500, 1000, 2000):
        gen(f'cap-{n}.jmx', f'CAP-{n}', n, 2, 1, 'tokens.csv', 903,
            recycle='true', stop_thread='false')