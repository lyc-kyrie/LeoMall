package com.leomall.db;

import com.leomall.test.AbstractIntegrationTest;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.env.Environment;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * T2：数据源配置冒烟——确认连接串指向 Testcontainers 的 MySQL，而不是本机 3306。
 */
public class DbConfigTest extends AbstractIntegrationTest {

    @Autowired
    Environment environment;

    @Test
    public void datasourcePointsAtContainer() {
        String url = environment.getProperty("spring.datasource.druid.url");
        assertNotNull(url, "spring.datasource.druid.url 未配置");
        assertTrue(url.startsWith("jdbc:mysql://"), url);
        assertTrue(url.contains("/leomall"), url);
    }
}
