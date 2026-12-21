package com.leomall.admin.maintenance;

import com.leomall.core.util.RichTextUtil;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import javax.sql.DataSource;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

/**
 * B4-2 配套：存量富文本一次性安全回洗（复用 {@link RichTextUtil} 白名单，与入库消毒同一套规则）。
 *
 * <p>背景：商品详情 / 专题 / 公告在「入库前消毒」上线前可能已写入未经白名单清洗的 HTML
 * （script/iframe/事件属性等）。CSP 从 Report-Only 切 enforce 前后，需把含危险特征的存量行
 * 按同一白名单回洗。
 *
 * <p><b>为什么不无差别全量归一化</b>：实测本地 170 条商品详情全是 litemall 演示数据，
 * 白名单清洗会去掉编辑器私有属性（_src/style=""）与 &lt;video&gt; 演示视频标签，
 * 内容长度近乎腰斩但并没有任何 XSS 风险；若全量跑会把演示图片/视频改坏。
 * 因此本工具只对「命中危险特征」（脚本/内嵌框架/事件属性/javascript: 协议等）的行落库，
 * 其余仅统计为 normalizable-skipped，不改数据。
 *
 * <p>用法（只在显式开启时执行，正常启动零影响）：
 * <pre>
 *   # 只统计不落库（预检）
 *   java -jar leomall.jar --leomall.maintenance.richtext-backwash=dry-run --leomall.maintenance.exit-after-backwash=true
 *   # 正式回洗（先做数据库备份）
 *   java -jar leomall.jar --leomall.maintenance.richtext-backwash=apply --leomall.maintenance.exit-after-backwash=true
 * </pre>
 * 也可用环境变量（Spring 松绑定约定：点换下划线、去掉连字符、转大写）：
 * {@code LEOMALL_MAINTENANCE_RICHTEXTBACKWASH=dry-run|apply}、
 * {@code LEOMALL_MAINTENANCE_EXITAFTERBACKWASH=true}。
 * 服务器宿主机无 JDK 时用一次性容器（注意 stdin 接 /dev/null，-T 下会吞掉管道脚本）：
 * {@code docker compose run --rm --no-deps -T backend <同上 --leomall.maintenance.* 参数> < /dev/null}。
 * 幂等：清洗后的值再清洗一次结果相同；重复执行不会反复改行。
 */
@Component
public class RichTextBackwashRunner implements ApplicationRunner {

    private static final Log logger = LogFactory.getLog(RichTextBackwashRunner.class);

    public static final String PROP_MODE = "leomall.maintenance.richtext-backwash";
    public static final String PROP_EXIT = "leomall.maintenance.exit-after-backwash";

    /** 与 AdminGoodsService / AdminTopicController / AdminNoticeController 的入库消毒字段严格对应 */
    private static final Target[] TARGETS = {
            new Target("leomall_goods", "detail"),
            new Target("leomall_topic", "content"),
            new Target("leomall_notice", "content"),
    };

    /** 每张表最多打印多少条变更明细，避免日志刷屏 */
    private static final int LOG_SAMPLE_LIMIT = 10;

    /**
     * 危险特征（大小写不敏感）：
     * - 可执行/嵌入类标签：script / iframe / object / embed / svg / math / form / base / link / meta；
     * - 危险协议：javascript: / vbscript: / data:text/html（含编码空白变体由浏览器容忍，统一按前缀匹配）；
     * - 内联事件属性：空白后紧跟已知 onxxx=（白名单列举，避免 controls= / only= / online= 误报）。
     */
    private static final Pattern DANGEROUS = Pattern.compile(
            "(?i)<\\s*(script|iframe|object|embed|svg|math|form|base|link|meta)\\b"
                    + "|javascript\\s*:|vbscript\\s*:|data\\s*:\\s*text/html"
                    + "|\\son(?:click|dblclick|error|load|unload|mouseover|mouseout|mousedown|mouseup|mousemove"
                    + "|mouseenter|mouseleave|focus|blur|focusin|focusout|change|input|submit|reset|select"
                    + "|keydown|keyup|keypress|abort|canplay|copy|cut|paste|drag|dragend|dragenter|dragleave"
                    + "|dragover|dragstart|drop|ended|invalid|loadeddata|loadedmetadata|loadstart|pause|play"
                    + "|playing|progress|ratechange|resize|scroll|seeked|seeking|stalled|suspend|timeupdate"
                    + "|toggle|volumechange|waiting|wheel|touchstart|touchend|touchmove|pointerdown|pointerup"
                    + "|pointerover|pointerenter|pointerleave|animationstart|animationend|transitionend"
                    + "|contextmenu|auxclick|beforeunload|hashchange|storage|message|pageshow|pagehide"
                    + "|popstate|readystatechange)\\s*=");

    private final DataSource dataSource;
    private final Environment environment;
    private final ConfigurableApplicationContext context;

    public RichTextBackwashRunner(DataSource dataSource, Environment environment,
                                  ConfigurableApplicationContext context) {
        this.dataSource = dataSource;
        this.environment = environment;
        this.context = context;
    }

    /** 存量行是否含 XSS/脚本注入等危险特征（纯函数，单测覆盖） */
    static boolean isDangerous(String html) {
        return html != null && !html.isEmpty() && DANGEROUS.matcher(html).find();
    }

    @Override
    public void run(ApplicationArguments args) throws Exception {
        String mode = environment.getProperty(PROP_MODE, "off").trim().toLowerCase();
        if (!"dry-run".equals(mode) && !"apply".equals(mode)) {
            return;
        }
        boolean apply = "apply".equals(mode);
        logger.info("[richtext-backwash] start mode=" + mode + " (whitelist=RichTextUtil, dangerous-only)");

        Summary summary = new Summary();
        try (Connection conn = dataSource.getConnection()) {
            for (Target target : TARGETS) {
                backwashTable(conn, target, apply, summary);
            }
        }
        logger.info("[richtext-backwash] done mode=" + mode
                + " scanned=" + summary.scanned
                + " dangerous=" + summary.dangerous
                + " normalized=" + summary.normalized
                + " updated=" + summary.updated
                + " normalizableSkipped=" + summary.normalizableSkipped
                + (apply ? "" : " (dry-run, not written)"));

        if (environment.getProperty(PROP_EXIT, Boolean.class, Boolean.FALSE)) {
            System.exit(SpringApplication.exit(context, () -> 0));
        }
    }

    private void backwashTable(Connection conn, Target target, boolean apply, Summary summary) throws SQLException {
        String select = "SELECT id, " + target.column + " FROM " + target.table
                + " WHERE " + target.column + " IS NOT NULL AND " + target.column + " <> '' ORDER BY id";
        long tableScanned = 0;
        long tableDangerous = 0;
        long tableUpdated = 0;
        long tableSkipped = 0;
        int logged = 0;
        List<Object[]> pending = new ArrayList<>();

        try (Statement st = conn.createStatement(); ResultSet rs = st.executeQuery(select)) {
            while (rs.next()) {
                tableScanned++;
                long id = rs.getLong(1);
                String original = rs.getString(2);
                String cleaned = RichTextUtil.clean(original);
                boolean changed = cleaned != null && !cleaned.equals(original);
                if (!changed) {
                    continue;
                }
                if (!isDangerous(original)) {
                    // 不含危险特征，仅格式/编辑器私有属性差异：不落库，避免误伤演示图片/视频
                    tableSkipped++;
                    continue;
                }
                tableDangerous++;
                if (logged < LOG_SAMPLE_LIMIT) {
                    logged++;
                    logger.info("[richtext-backwash] dirty " + target + " id=" + id
                            + " len " + original.length() + " -> " + cleaned.length());
                }
                if (apply) {
                    pending.add(new Object[]{id, cleaned});
                }
            }
        }

        if (apply && !pending.isEmpty()) {
            String update = "UPDATE " + target.table + " SET " + target.column + " = ? WHERE id = ?";
            try (PreparedStatement ps = conn.prepareStatement(update)) {
                for (Object[] row : pending) {
                    ps.setString(1, (String) row[1]);
                    ps.setLong(2, (Long) row[0]);
                    ps.addBatch();
                }
                int[] counts = ps.executeBatch();
                for (int c : counts) {
                    if (c > 0) {
                        tableUpdated += c;
                    }
                }
            }
        }

        summary.scanned += tableScanned;
        summary.dangerous += tableDangerous;
        summary.normalized += (apply ? tableUpdated : 0);
        summary.updated += tableUpdated;
        summary.normalizableSkipped += tableSkipped;
        logger.info("[richtext-backwash] " + target + " scanned=" + tableScanned
                + " dangerousChanged=" + tableDangerous + " updated=" + tableUpdated
                + " normalizableSkipped=" + tableSkipped
                + (tableDangerous > logged ? " (detail capped at " + LOG_SAMPLE_LIMIT + ")" : ""));
    }

    private static final class Target {
        final String table;
        final String column;

        Target(String table, String column) {
            this.table = table;
            this.column = column;
        }

        @Override
        public String toString() {
            return table + "." + column;
        }
    }

    private static final class Summary {
        long scanned;
        long dangerous;
        long normalized;
        long updated;
        long normalizableSkipped;
    }
}