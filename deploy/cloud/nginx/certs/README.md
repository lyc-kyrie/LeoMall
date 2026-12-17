# nginx/certs —— HTTPS 证书目录（不入库、不打包）

公网 IP 证书（ZeroSSL 90 天免费）下载后，将两个文件放到**服务器**的 `/opt/leomall/nginx/certs/`：

| 文件名 | 内容 |
|---|---|
| `fullchain.pem` | 证书叶子 + 中间证书（`certificate.crt` 与 `ca_bundle.crt` 按顺序拼接） |
| `privkey.pem` | 私钥（`private.key`），权限 `chmod 600` |

申请与配置步骤见 `deploy/cloud/README.md` 的「HTTPS（公网 IP 证书）」一节。

`package.ps1` 打包时会清空本目录的证书私钥文件（保留 README.md 与 .gitignore），证书只在服务器上保存。