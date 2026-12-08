package com.leomall.db;

import com.leomall.test.AbstractIntegrationTest;
import org.junit.jupiter.api.Test;

/**
 * T2：原空壳上下文冒烟用例，迁移为 MySQL 容器启动验证。
 */
public class DbTest extends AbstractIntegrationTest {

    @Test
    public void contextLoadsAgainstContainer() {
        // 上下文能起来即代表容器数据源、MyBatis、Druid 装配可用
    }
}
