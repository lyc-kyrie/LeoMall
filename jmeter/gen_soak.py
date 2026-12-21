#!/usr/bin/env python3
"""C3-3 长稳 soak 脚本：100 线程 × 500ms pace ≈ 200 req/s，持续 30 分钟。
券 903 库存已扩至 1e7；tokens.csv 1000 用户独立 IP，每用户 ≈0.2 req/s（远低于 5/s 限流）。
生成后运行：java -Xms1g -Xmx2g -jar D:\\apache-jmeter-5.6.3\\bin\\ApacheJMeter.jar -n -t soak-30m.jmx -l soak-30m.jtl
"""
from gen_jmx import gen

if __name__ == '__main__':
    gen('soak-30m.jmx', 'SOAK-30m', 100, 10, -1, 'tokens.csv', 903,
        timer_ms=500, recycle='true', stop_thread='false')
    with open('soak-30m.jmx', encoding='utf-8') as f:
        xml = f.read()
    xml = xml.replace('<boolProp name="ThreadGroup.scheduler">false</boolProp>',
                      '<boolProp name="ThreadGroup.scheduler">true</boolProp>')
    xml = xml.replace('<stringProp name="ThreadGroup.duration"></stringProp>',
                      '<stringProp name="ThreadGroup.duration">1800</stringProp>')
    with open('soak-30m.jmx', 'w', encoding='utf-8') as f:
        f.write(xml)
    print('generated soak-30m.jmx (100 threads, 500ms pace, 1800s)')