-- =====================================================================
-- B5（2026-12-08 生产评审）：演示数据清理【模板——默认全部注释，按需启用】
-- leomall_data.sql 种子包含：admin123/promotion123 演示管理员、238 条演示商品、
-- 演示用户/地址/评论/广告等。是否清库属业务决策，本模板只给出可执行清单：
--   1. 先跑「预检」段确认各表规模；
--   2. 与运营确认保留范围后，逐段取消注释执行；
--   3. 执行前必须备份（deploy/cloud/backup.sh 或手工 mysqldump）。
-- 注意：
--   - 演示管理员弱口令已有「首登强制改密」服务端拦截兜底，不删账号也可上线，
--     但建议至少删除不再使用的 promotion123 等运营演示号；
--   - 商品清理会级联影响购物车/收藏/评论/订单外键语义（本项目无物理外键，
--     但历史订单展示依赖 goods 快照字段，删商品不影响已生成订单的金额字段）。
-- =====================================================================

-- ---------- 预检 ----------
SELECT 'goods' AS t, COUNT(*) FROM leomall_goods
UNION ALL SELECT 'goods_product', COUNT(*) FROM leomall_goods_product
UNION ALL SELECT 'goods_specification', COUNT(*) FROM leomall_goods_specification
UNION ALL SELECT 'goods_attribute', COUNT(*) FROM leomall_goods_attribute
UNION ALL SELECT 'comment', COUNT(*) FROM leomall_comment
UNION ALL SELECT 'user(演示)', COUNT(*) FROM leomall_user WHERE username LIKE 'test%' OR nickname LIKE '%演示%'
UNION ALL SELECT 'admin', COUNT(*) FROM leomall_admin;

-- ---------- 1. 演示管理员（保留真实运营号，按需改名清单） ----------
-- DELETE FROM leomall_admin WHERE username IN ('promotion123');
-- 对应在 role/permission 关联表清理（若有）：
-- DELETE FROM leomall_role WHERE admin_id NOT IN (SELECT id FROM leomall_admin);

-- ---------- 2. 演示商品（确认全部为演示数据后再启用！） ----------
-- DELETE FROM leomall_comment;
-- DELETE FROM leomall_collect;
-- DELETE FROM leomall_cart;
-- DELETE FROM leomall_goods_attribute;
-- DELETE FROM leomall_goods_specification;
-- DELETE FROM leomall_goods_product;
-- DELETE FROM leomall_goods;

-- ---------- 3. 演示用户与其地址（有真实用户时严禁全表删除，按名单删） ----------
-- DELETE FROM leomall_address WHERE user_id IN (SELECT id FROM leomall_user WHERE username LIKE 'test%');
-- DELETE FROM leomall_user WHERE username LIKE 'test%';

-- ---------- 4. 演示内容（广告/专题/团购按需） ----------
-- DELETE FROM leomall_ad;
-- DELETE FROM leomall_topic;
-- DELETE FROM leomall_groupon_rules;