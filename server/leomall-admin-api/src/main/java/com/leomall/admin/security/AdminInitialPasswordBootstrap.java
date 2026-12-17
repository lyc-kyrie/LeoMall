package com.leomall.admin.security;

import com.leomall.core.util.bcrypt.BCryptPasswordEncoder;
import com.leomall.db.domain.LeomallAdmin;
import com.leomall.db.service.LeomallAdminService;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.stream.Collectors;

/**
 * 2026-12-17 Ship 评审 F-01：上线前清除初始化 SQL 里的默认管理员口令 admin123。
 *
 * <p>只靠「登录后强制改密」挡不住攻击者抢先登录并改密接管后台，所以把初始口令
 * 收口成启动期门禁：</p>
 * <ul>
 *   <li>库中已不存在 admin123 哈希（已改过密）：直接放行；</li>
 *   <li>仍存在 admin123 哈希：读取环境变量 {@code LEOMALL_ADMIN_INIT_PASSWORD}，
 *       合法（≥8 位、非 admin123、符合 {@link AdminPasswordPolicy}）则用它覆盖，
 *       否则抛异常拒绝启动（fail-fast，不给公网暴露默认口令的窗口）。</li>
 * </ul>
 * 日志只输出账号数量，不输出口令明文。
 */
@Component
public class AdminInitialPasswordBootstrap implements ApplicationRunner {

    private static final Log logger = LogFactory.getLog(AdminInitialPasswordBootstrap.class);

    /** 生产初始口令最短长度，高于 AdminPasswordPolicy.MIN_LENGTH（6）*/
    private static final int INIT_PASSWORD_MIN_LENGTH = 8;

    @Autowired
    private LeomallAdminService adminService;

    @Value("${LEOMALL_ADMIN_INIT_PASSWORD:}")
    private String initPassword;

    @Override
    public void run(ApplicationArguments args) {
        List<LeomallAdmin> admins = adminService.all();
        List<LeomallAdmin> weakAdmins = admins.stream()
                .filter(a -> AdminPasswordPolicy.isInitialPassword(a.getPassword()))
                .collect(Collectors.toList());
        if (weakAdmins.isEmpty()) {
            return;
        }

        String policyError = AdminPasswordPolicy.checkNewPassword(initPassword);
        boolean tooShort = initPassword != null && initPassword.length() < INIT_PASSWORD_MIN_LENGTH;
        if (policyError != null || tooShort) {
            throw new IllegalStateException(
                    "检测到管理员账号仍在使用初始口令 admin123：请在 .env 设置 LEOMALL_ADMIN_INIT_PASSWORD"
                            + "（至少 " + INIT_PASSWORD_MIN_LENGTH + " 位强随机串，且不得为 admin123）后重启；"
                            + "首次启动会自动用它覆盖默认口令。");
        }

        BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
        for (LeomallAdmin admin : weakAdmins) {
            admin.setPassword(encoder.encode(initPassword));
            adminService.updateById(admin);
        }
        logger.warn("检测到 " + weakAdmins.size()
                + " 个仍使用初始口令的管理员账号，已用 LEOMALL_ADMIN_INIT_PASSWORD 覆盖（不输出明文）");
    }
}