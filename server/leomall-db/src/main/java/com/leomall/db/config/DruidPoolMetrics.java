package com.leomall.db.config;

import com.alibaba.druid.pool.DruidDataSource;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.binder.MeterBinder;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;

/**
 * C3 观察项：Druid 连接池指标绑定（Micrometer MeterBinder → /actuator/prometheus）。
 *
 * 背景：Druid 的 statViewServlet 保持关闭（不暴露管理页），stat filter 只做内部 SQL 统计；
 * 连接池健康此前无指标可看（soak 只能靠「零 DB 异常 + 落库吞吐」间接判定）。
 * 这里把连接池核心指标注册为 Gauge，由 Prometheus 在容器内网 8081 端口抓取：
 *   druid_pool_active   活跃连接数（getActiveCount）
 *   druid_pool_idle     池中空闲连接数（getPoolingCount）
 *   druid_pool_waiting  等待获取连接的线程数（getWaitThreadCount，>0 说明池被打满）
 *   druid_pool_max      最大连接数（getMaxActive）
 *   druid_pool_min_idle 最小空闲连接数（getMinIdle）
 *
 * Spring Boot 的 MetricsAutoConfiguration 会自动把容器里的 MeterBinder Bean 绑定到 MeterRegistry；
 * 没有 MeterRegistry 的环境（纯单测）不会调用 bindTo。DataSource 非 Druid 实现时直接跳过。
 */
@Component
public class DruidPoolMetrics implements MeterBinder {
    private static final Log logger = LogFactory.getLog(DruidPoolMetrics.class);

    private final DataSource dataSource;

    /** ObjectProvider：切片测试/无数据源上下文里没有 DataSource Bean 时也不阻断启动 */
    public DruidPoolMetrics(ObjectProvider<DataSource> dataSourceProvider) {
        this.dataSource = dataSourceProvider.getIfAvailable();
    }

    @Override
    public void bindTo(MeterRegistry registry) {
        if (dataSource == null) {
            logger.info("DruidPoolMetrics 跳过：当前上下文没有 DataSource Bean");
            return;
        }
        if (!(dataSource instanceof DruidDataSource)) {
            logger.info("DruidPoolMetrics 跳过：数据源不是 DruidDataSource (" + dataSource.getClass().getName() + ")");
            return;
        }
        DruidDataSource ds = (DruidDataSource) dataSource;
        gauge(registry, "druid.pool.active", "Druid pool active connections", ds, DruidDataSource::getActiveCount);
        gauge(registry, "druid.pool.idle", "Druid pool idle (pooling) connections", ds, DruidDataSource::getPoolingCount);
        gauge(registry, "druid.pool.waiting", "Threads waiting for a Druid connection", ds, DruidDataSource::getWaitThreadCount);
        gauge(registry, "druid.pool.max", "Druid pool max active connections", ds, DruidDataSource::getMaxActive);
        gauge(registry, "druid.pool.min_idle", "Druid pool min idle connections", ds, DruidDataSource::getMinIdle);
        logger.info("DruidPoolMetrics 已绑定 5 个连接池指标 druid_pool_{active,idle,waiting,max,min_idle}");
    }

    private static void gauge(MeterRegistry registry, String name, String desc,
                              DruidDataSource ds, java.util.function.ToDoubleFunction<DruidDataSource> fn) {
        Gauge.builder(name, ds, fn).description(desc).strongReference(true).register(registry);
    }
}