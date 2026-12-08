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

    /**
     * 密码最小长度。所有「写入密码」的入口（改密、建号、编辑）都必须走这里，
     * 否则会出现「改成一个登录端不接受的密码，把自己锁在门外」的不一致。
     */
    public static final int MIN_LENGTH = 6;

    /** 长度不足时的统一文案，前后端保持一字不差，便于排查 */
    public static final String LENGTH_MESSAGE = "密码长度不能小于6位";

    /** 空密码文案：写入端没有 required 规则兜底，必须自己给出准确原因 */
    public static final String EMPTY_MESSAGE = "密码不能为空";

    /** 全空白密码的文案：长度够但视觉上等于空密码，必须单独拦掉 */
    public static final String BLANK_MESSAGE = "密码不能全为空格";

    /** 密码等于初始口令时的文案（建号、改密共用，故不写「新」密码） */
    public static final String INITIAL_PASSWORD_MESSAGE = "密码不能与初始密码相同";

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

    /**
     * 明文密码长度是否满足策略。登录端不调用它（登录只做认证，不做格式校验，
     * 否则历史短口令账号会被前端永久拦在登录页外），写入端一律调用。
     *
     * 全空白（如 6 个空格）虽然长度够，但视觉上等于空密码，这里一并判为不合法。
     *
     * @param rawPassword 明文密码
     * @return true 表示长度合法
     */
    public static boolean isLengthValid(String rawPassword) {
        if (rawPassword == null || rawPassword.trim().isEmpty()) {
            return false;
        }
        return rawPassword.length() >= MIN_LENGTH;
    }

    /**
     * 明文密码是否等于初始口令。改密时必须拦掉：
     * 否则会「修改成功、标记也被清掉」，但下次登录按哈希重新判定又变回初始口令，
     * 用户会再被强制跳一次改密，看起来像修复没生效。
     *
     * @param rawPassword 明文密码
     * @return true 表示仍是初始口令
     */
    public static boolean isSameAsInitialPassword(String rawPassword) {
        return INITIAL_PASSWORD.equals(rawPassword);
    }

    /**
     * 写入端统一校验：把所有「能拿到明文密码的入口」的策略判定收口到一处，
     * 避免各控制器各写一套顺序和文案。
     *
     * 校验顺序：空白 → 长度 → 初始口令。返回第一条命中的文案，全部通过返回 null。
     * 注意不要 trim 后再存库：这里只用于判定，密码原样保存，否则用户下次登录会失败。
     *
     * @param rawPassword 明文密码
     * @return 错误文案；null 表示通过
     */
    public static String checkNewPassword(String rawPassword) {
        if (rawPassword == null || rawPassword.isEmpty()) {
            return EMPTY_MESSAGE;
        }
        if (rawPassword.trim().isEmpty()) {
            return BLANK_MESSAGE;
        }
        if (rawPassword.length() < MIN_LENGTH) {
            return LENGTH_MESSAGE;
        }
        if (INITIAL_PASSWORD.equals(rawPassword)) {
            return INITIAL_PASSWORD_MESSAGE;
        }
        return null;
    }
}
