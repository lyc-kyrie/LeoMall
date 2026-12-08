package com.leomall.admin.security;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * AdminPasswordPolicy 的纯函数单测。
 *
 * 这三个方法是所有「写入密码」入口（改密、建号、编辑）的公共闸门，
 * 不依赖 Spring 上下文，属于最容易纳入 CI 的一档。
 */
class AdminPasswordPolicyTest {

    @Test
    void checkNewPasswordRejectsNullOrEmpty() {
        assertEquals(AdminPasswordPolicy.EMPTY_MESSAGE, AdminPasswordPolicy.checkNewPassword(null));
        assertEquals(AdminPasswordPolicy.EMPTY_MESSAGE, AdminPasswordPolicy.checkNewPassword(""));
    }

    @Test
    void checkNewPasswordRejectsBlankButNotEmpty() {
        // 6 个空格长度足够，但视觉上等于空密码，必须单独拦掉
        assertEquals(AdminPasswordPolicy.BLANK_MESSAGE, AdminPasswordPolicy.checkNewPassword("      "));
        assertEquals(AdminPasswordPolicy.BLANK_MESSAGE, AdminPasswordPolicy.checkNewPassword("\t\n "));
    }

    @Test
    void checkNewPasswordRejectsShort() {
        assertEquals(AdminPasswordPolicy.LENGTH_MESSAGE, AdminPasswordPolicy.checkNewPassword("12345"));
        assertEquals(AdminPasswordPolicy.LENGTH_MESSAGE, AdminPasswordPolicy.checkNewPassword("a b c"));
    }

    @Test
    void checkNewPasswordRejectsInitialPassword() {
        assertEquals(AdminPasswordPolicy.INITIAL_PASSWORD_MESSAGE,
                AdminPasswordPolicy.checkNewPassword(AdminPasswordPolicy.INITIAL_PASSWORD));
    }

    @Test
    void checkNewPasswordAcceptsMinLength() {
        assertNull(AdminPasswordPolicy.checkNewPassword("123456"));
        assertNull(AdminPasswordPolicy.checkNewPassword("a23456"));
        assertNull(AdminPasswordPolicy.checkNewPassword("管理员密码123"));
    }

    @Test
    void checkNewPasswordAcceptsPaddedRealPassword() {
        // 前后带空格但整体不是空白，属于用户真实输入，不应被误杀
        assertNull(AdminPasswordPolicy.checkNewPassword("  1234  "));
    }

    @Test
    void isLengthValidBoundary() {
        assertFalse(AdminPasswordPolicy.isLengthValid(null));
        assertFalse(AdminPasswordPolicy.isLengthValid(""));
        assertFalse(AdminPasswordPolicy.isLengthValid("     "));
        assertFalse(AdminPasswordPolicy.isLengthValid("12345"));
        assertTrue(AdminPasswordPolicy.isLengthValid("123456"));
    }

    @Test
    void isSameAsInitialPasswordOnlyExactMatch() {
        assertTrue(AdminPasswordPolicy.isSameAsInitialPassword("admin123"));
        assertFalse(AdminPasswordPolicy.isSameAsInitialPassword("admin1234"));
        assertFalse(AdminPasswordPolicy.isSameAsInitialPassword("Admin123"));
        assertFalse(AdminPasswordPolicy.isSameAsInitialPassword(null));
    }

    @Test
    void isInitialPasswordToleratesBrokenHash() {
        // 哈希格式非法时按「非初始密码」处理，避免把正常账号锁死
        assertFalse(AdminPasswordPolicy.isInitialPassword("not-a-bcrypt-hash"));
        assertFalse(AdminPasswordPolicy.isInitialPassword(null));
        assertFalse(AdminPasswordPolicy.isInitialPassword(""));
    }
}
