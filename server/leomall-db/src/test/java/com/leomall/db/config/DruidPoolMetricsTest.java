package com.leomall.db.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import javax.sql.DataSource;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import com.alibaba.druid.pool.DruidDataSource;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

/**
 * DruidPoolMetrics 纯单测：绑定 5 个连接池 Gauge；非 Druid / 无数据源时安全跳过。
 */
class DruidPoolMetricsTest {

    @SuppressWarnings("unchecked")
    private static ObjectProvider<DataSource> provider(DataSource ds) {
        ObjectProvider<DataSource> p = mock(ObjectProvider.class);
        when(p.getIfAvailable()).thenReturn(ds);
        return p;
    }

    @Test
    void bindsPoolGaugesForDruidDataSource() {
        DruidDataSource ds = new DruidDataSource();
        ds.setMaxActive(50);
        ds.setMinIdle(10);
        SimpleMeterRegistry registry = new SimpleMeterRegistry();

        new DruidPoolMetrics(provider(ds)).bindTo(registry);

        assertEquals(50.0, registry.get("druid.pool.max").gauge().value());
        assertEquals(10.0, registry.get("druid.pool.min_idle").gauge().value());
        assertNotNull(registry.find("druid.pool.active").gauge());
        assertNotNull(registry.find("druid.pool.idle").gauge());
        assertNotNull(registry.find("druid.pool.waiting").gauge());
        ds.close();
    }

    @Test
    void skipsNonDruidDataSource() {
        SimpleMeterRegistry registry = new SimpleMeterRegistry();
        new DruidPoolMetrics(provider(mock(DataSource.class))).bindTo(registry);
        assertNull(registry.find("druid.pool.active").gauge());
    }

    @Test
    void skipsWhenNoDataSource() {
        SimpleMeterRegistry registry = new SimpleMeterRegistry();
        new DruidPoolMetrics(provider(null)).bindTo(registry);
        assertNull(registry.find("druid.pool.active").gauge());
    }
}