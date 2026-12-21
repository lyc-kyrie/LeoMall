#!/usr/bin/env python3
"""生成 10 分钟复验 soak（N8+索引修复后）。"""
from gen_jmx import gen

gen('soak-10m.jmx', 'SOAK-10m-fix', 100, 10, -1, 'tokens.csv', 903,
    timer_ms=500, recycle='true', stop_thread='false')
xml = open('soak-10m.jmx', encoding='utf-8').read()
xml = xml.replace('<boolProp name="ThreadGroup.scheduler">false</boolProp>',
                  '<boolProp name="ThreadGroup.scheduler">true</boolProp>')
xml = xml.replace('<stringProp name="ThreadGroup.duration"></stringProp>',
                  '<stringProp name="ThreadGroup.duration">600</stringProp>')
open('soak-10m.jmx', 'w', encoding='utf-8').write(xml)
print('generated soak-10m.jmx')