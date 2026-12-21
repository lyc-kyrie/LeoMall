#!/usr/bin/env bash
# mysql CLI 桥：宿主机脚本经此借用 leomall-mysql 容器内的客户端
exec docker exec -i leomall-mysql mysql "$@"