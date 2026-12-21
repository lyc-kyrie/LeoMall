#!/usr/bin/env python3
"""批量登录 8081 测试实例，生成 JMeter 用 token CSV。
输出：tokens.csv(1000用户,独立IP) / s2-users.csv(前20) /
      s3a-user.csv(单用户同IP) / s3b-users.csv(100用户同IP)
用法：python gen_tokens.py [base_url]
"""
import concurrent.futures
import csv
import json
import sys
import time
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8081'
N = 1000
PASSWORD = 'user123'


def login(i):
    username = f'sk{i:04d}'
    body = json.dumps({'username': username, 'password': PASSWORD}).encode()
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                BASE + '/leomall/wx/auth/login', data=body,
                headers={'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read())
            if data.get('errno') == 0:
                return username, data['data']['token']
            raise RuntimeError(f"errno={data.get('errno')} {data.get('errmsg')}")
        except Exception as e:
            if attempt == 2:
                print(f'FAIL {username}: {e}', file=sys.stderr)
                return username, None
            time.sleep(1)


def ip_for(i):
    """1..1000 -> 10.0.0.1 .. 10.0.3.250，每用户独立 IP（绕过 IP 限流，测真实抢购）"""
    return f'10.0.{(i - 1) // 250}.{(i - 1) % 250 + 1}'


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(login, range(1, N + 1)))
    ok = [(u, t) for u, t in results if t]
    print(f'login ok: {len(ok)}/{N}')
    if len(ok) < N:
        print('存在登录失败用户，请先排查', file=sys.stderr)

    with open('tokens.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['username', 'token', 'ip'])
        for i, (u, t) in enumerate(results, 1):
            if t:
                w.writerow([u, t, ip_for(i)])

    # S2：20 用户 × 6 轮 = 120 行（6 个 20 用户块；shareMode.all 下每线程恰读同一用户 6 次。
    # 旧版仅 20 行：recycle=false+stopThread=true 时第 2 轮即 EOF 停线程，每用户只抢到 1 次）
    with open('s2-users.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['username', 'token', 'ip'])
        for _ in range(6):
            for i, (u, t) in enumerate(results[:20], 1):
                if t:
                    w.writerow([u, t, ip_for(i)])

    # s3a：单用户 30 并发同 IP -> 触发用户维度限流(5/s)
    first = next(((u, t) for u, t in results if t), None)
    if first:
        with open('s3a-user.csv', 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['username', 'token', 'ip'])
            w.writerow([first[0], first[1], '10.9.9.9'])

    # s3b：100 不同用户同 IP -> 触发 IP 维度限流(50/s)
    with open('s3b-users.csv', 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(['username', 'token', 'ip'])
        for u, t in results[100:200]:
            if t:
                w.writerow([u, t, '10.9.9.8'])


if __name__ == '__main__':
    main()