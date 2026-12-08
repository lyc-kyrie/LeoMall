-- =====================================================================
-- B5（2026-12-08 生产评审）：存量微信壳账号 openId 明文密码清洗
-- 背景：P1-5 修复前，微信登录自动创建的用户 password 列直接存 openId 明文，
--       知道 openId 即可走 /wx/auth/login 账号密码登录接管账号。
--       代码侧已改为随机 BCrypt（WxAuthController:155），但存量行需要本脚本清洗。
-- 原理：登录校验用 BCryptPasswordEncoder.matches（WxAuthController:94）。
--       把密码置为 "!disabled!<id>" 这类非 BCrypt 格式串后 matches 永远返回 false，
--       账号密码登录即被封死；微信授权登录不受影响（走 openId 查询，不校验密码）。
--       用户如需账号密码登录，走注册/手机重置流程重新设置（会写入正常 BCrypt）。
-- 执行：root 账号在 leomall 库执行一次；可重复执行（第二次影响 0 行）。
-- 先备份：docker exec leomall-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" leomall leomall_user' > user_backup.sql
-- =====================================================================

-- 1. 预检：看看有多少存量明文密码行（非 $2 开头的 BCrypt 串）
SELECT id, username, LEFT(password, 12) AS password_head
FROM leomall_user
WHERE weixin_openid IS NOT NULL AND weixin_openid <> ''
  AND password NOT LIKE '$2%';

-- 2. 清洗：置为不可登录标记（保留 id 便于审计追溯）
UPDATE leomall_user
SET password = CONCAT('!disabled!', id),
    update_time = NOW()
WHERE weixin_openid IS NOT NULL AND weixin_openid <> ''
  AND password NOT LIKE '$2%';

-- 3. 复核：应返回 0
SELECT COUNT(*) AS remaining_plaintext
FROM leomall_user
WHERE weixin_openid IS NOT NULL AND weixin_openid <> ''
  AND password NOT LIKE '$2%'
  AND password NOT LIKE '!disabled!%';