package com.leomall.test;

import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.containers.MySQLContainer;
import org.testcontainers.utility.DockerImageName;
import org.testcontainers.utility.MountableFile;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

/**
 * T1：所有容器化集成测试的基类。
 *
 * <p>约定：
 * <ul>
 *   <li>类上标 {@code @Tag("integration")}（JUnit 的 Tag 可继承），默认 surefire 用
 *       {@code excludedGroups=integration} 跳过，{@code mvn -Pintegration verify} 才由 failsafe 执行；</li>
 *   <li>MySQL 容器启动时把 {@code sql/leomall_table.sql} 挂进 initdb，保证表结构存在；</li>
 *   <li>数据源通过 {@link DynamicPropertySource} 注入，测试类不要写死 localhost:3306。</li>
 * </ul>
 *
 * <p><b>单例容器模式</b>：容器在静态初始化块中启动、整个 JVM 生命周期内只启动一次，
 * 不使用 {@code @Testcontainers}/{@code @Container} 扩展管理——该扩展会在每个测试类的
 * afterAll 停止容器，而 Spring 上下文跨类缓存仍持有旧端口，导致第二个类起
 * Communications link failure。容器清理由 Ryuk（JVM 退出时）负责。
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.NONE)
@org.junit.jupiter.api.Tag("integration")
public abstract class AbstractIntegrationTest {

    protected static final MySQLContainer<?> MYSQL = new MySQLContainer<>(DockerImageName.parse("mysql:8.0"))
            .withDatabaseName("leomall")
            .withUsername("leomall")
            .withPassword("123456")
            .withCommand("--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci")
            .withCopyFileToContainer(
                    MountableFile.forHostPath(schemaPath()),
                    "/docker-entrypoint-initdb.d/01-schema.sql");

    static {
        MYSQL.start();
    }

    private static String schemaPath() {
        // surefire/failsafe 的工作目录可能是仓库根（server/）也可能是模块目录，
        // 向上最多找 4 层，命中 sql/leomall_table.sql 即仓库根。
        Path dir = Paths.get("").toAbsolutePath();
        for (int depth = 0; depth < 5 && dir != null; depth++) {
            Path candidate = dir.resolve("sql").resolve("leomall_table.sql");
            if (Files.exists(candidate)) {
                return candidate.toString();
            }
            dir = dir.getParent();
        }
        throw new IllegalStateException("找不到 sql/leomall_table.sql（从 " + Paths.get("").toAbsolutePath() + " 向上查找）");
    }

    private static String jdbcUrl() {
        return MYSQL.getJdbcUrl() + "?useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=Asia/Shanghai";
    }

    @DynamicPropertySource
    static void datasourceProperties(DynamicPropertyRegistry registry) {
        // 同时覆盖 Boot 原生 datasource 与 druid starter 的键，避免模块间配置差异。
        registry.add("spring.datasource.url", AbstractIntegrationTest::jdbcUrl);
        registry.add("spring.datasource.username", MYSQL::getUsername);
        registry.add("spring.datasource.password", MYSQL::getPassword);
        registry.add("spring.datasource.driver-class-name", () -> "com.mysql.cj.jdbc.Driver");
        registry.add("spring.datasource.druid.url", AbstractIntegrationTest::jdbcUrl);
        registry.add("spring.datasource.druid.username", MYSQL::getUsername);
        registry.add("spring.datasource.druid.password", MYSQL::getPassword);
        registry.add("spring.datasource.druid.driver-class-name", () -> "com.mysql.cj.jdbc.Driver");
    }
}
