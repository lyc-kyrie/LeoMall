# observability/secrets（机密文件目录，不入库、不打包）

告警邮件（163 邮箱）需要 SMTP **授权码**，不是邮箱登录密码。

1. 登录 163 邮箱网页版 → 设置 → POP3/SMTP/IMAP → 开启「POP3/SMTP 服务」→ 获取授权密码。
2. 在服务器上创建授权码文件（单行文本，末尾不要多写内容）：

```bash
mkdir -p /opt/leomall/observability/secrets
printf '%s' '你的163授权码' > /opt/leomall/observability/secrets/smtp_auth_password
chmod 600 /opt/leomall/observability/secrets/smtp_auth_password
```

3. 启动/重建 Alertmanager 并验证：

```bash
cd /opt/leomall
docker compose --profile observability up -d alertmanager
docker exec leomall-alertmanager amtool --alertmanager.url=http://127.0.0.1:9093 config show | head -40
docker logs leomall-alertmanager --tail 30
```

> 本地开发机一般不需要真实发信；如需本地联调，再把授权码文件放到本目录。
> `package.ps1` 打包时会清空本目录（保留 README.md 与 .gitignore）。