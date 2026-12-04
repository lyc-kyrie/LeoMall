package com.leomall.admin.security;

import com.leomall.core.util.bcrypt.BCryptPasswordEncoder;

/**
 * P0-3：初始弱口令判定与会话标记的唯一出口。
 *
 * 判定标准仍然是「库里存的哈希是否匹配 admin123」——这是唯一事实来源；
 * 但判定结果在登录时算一次并写入会话属性，之后 /auth/info 与拦截器都只读这个标记，
 * 避免每个请求都跑一次 BCrypt，也避免前端把标记存在 sessionStorage 里与后端脱节。
 */
public final class AdminPasswordPolicy {

    /** 会话属性名，与前端 store 字段同名，便于排查 */
    public static final String SESSION_KEY = "mustChangePassword";

    /** 初始弱口令，与 AdminAuthController 原逻辑保持一致 */
    public static final String INITIAL_PASSWORD = "admin123";

    private static final BCryptPasswordEncoder ENCODER = new BCryptPasswordEncoder();

    private AdminPasswordPolicy() {
    }

    /**
     * 判断库中的密码哈希是否仍是初始口令。
     *
     * @param encodedPassword 数据库里的 BCrypt 哈希
     * @return true 表示仍在使用 admin123
     */
    public static boolean isInitialPassword(String encodedPassword) {
        if (encodedPassword == null || encodedPassword.isEmpty()) {
            return false;
        }
        try {
            return ENCODER.matches(INITIAL_PASSWORD, encodedPassword);
        } catch (IllegalArgumentException e) {
            // 哈希格式非法时按「非初始密码」处理，避免把正常账号锁死
            return false;
        }
    }
}
