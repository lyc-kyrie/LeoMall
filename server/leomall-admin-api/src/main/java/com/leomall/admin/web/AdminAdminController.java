package com.leomall.admin.web;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.Authentication;
import com.leomall.admin.annotation.RequiresPermissionsDesc;
import com.leomall.admin.security.AdminPasswordPolicy;
import com.leomall.admin.service.LogHelper;
import com.leomall.core.util.RegexUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.core.util.bcrypt.BCryptPasswordEncoder;
import com.leomall.core.validator.Order;
import com.leomall.core.validator.Sort;
import com.leomall.db.domain.LeomallAdmin;
import com.leomall.db.service.LeomallAdminService;
import com.leomall.db.service.LeomallPermissionService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.util.StringUtils;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import jakarta.validation.constraints.NotNull;
import java.util.Arrays;
import java.util.List;

import static com.leomall.admin.util.AdminResponseCode.*;

@RestController
@RequestMapping("/leomall/admin/admin")
@Validated
public class AdminAdminController {
    private final Log logger = LogFactory.getLog(AdminAdminController.class);

    @Autowired
    private LeomallAdminService adminService;
    @Autowired
    private LeomallPermissionService permissionService;
    @Autowired
    private LogHelper logHelper;

    @PreAuthorize("hasAuthority('admin:admin:list')")
    @RequiresPermissionsDesc(menu = {"系统管理", "管理员管理"}, button = "查询")
    @GetMapping("/list")
    public Object list(String username,
                       @RequestParam(defaultValue = "1") Integer page,
                       @RequestParam(defaultValue = "10") Integer limit,
                       @Sort @RequestParam(defaultValue = "add_time") String sort,
                       @Order @RequestParam(defaultValue = "desc") String order) {
        List<LeomallAdmin> adminList = adminService.querySelective(username, page, limit, sort, order);
        // P2-7：响应剔除密码哈希，避免外泄助长离线爆破
        adminList.forEach(a -> a.setPassword(null));
        return ResponseUtil.okList(adminList);
    }

    /** P2-7：非超级管理员不得授予超级管理员角色（防自提权） */
    private Object validateRoleGrant(Integer[] roleIds) {
        if (roleIds == null || roleIds.length == 0) {
            return null;
        }
        Authentication currentUser = SecurityContextHolder.getContext().getAuthentication();
        if (currentUser.getAuthorities().stream().anyMatch(a -> "*".equals(a.getAuthority()))) {
            return null;
        }
        for (Integer roleId : roleIds) {
            if (roleId != null && permissionService.checkSuperPermission(roleId)) {
                return ResponseUtil.fail(ROLE_SUPER_SUPERMISSION, "仅超级管理员可授予超级管理员角色");
            }
        }
        return null;
    }

    /**
     * @param checkPassword 是否校验密码。create 需要校验；update 不允许改密码（见下方 setPassword(null)），
     *                      因此也不能要求请求里带密码，否则前端被一条「填了也被丢掉」的必填规则卡住。
     */
    private Object validate(LeomallAdmin admin, boolean checkPassword) {
        String name = admin.getUsername();
        if (StringUtils.isEmpty(name)) {
            return ResponseUtil.badArgument();
        }
        if (!RegexUtil.isUsername(name)) {
            return ResponseUtil.fail(ADMIN_INVALID_NAME, "管理员名称不符合规定");
        }
        if (checkPassword) {
            // 建号同样不允许用初始口令：否则新账号一登录就被判定为初始密码、强制改密，
            // 与改密接口的拦截口径也保持一致。
            String policyError = AdminPasswordPolicy.checkNewPassword(admin.getPassword());
            if (policyError != null) {
                return ResponseUtil.fail(ADMIN_INVALID_PASSWORD, policyError);
            }
        }
        return null;
    }

    @PreAuthorize("hasAuthority('admin:admin:create')")
    @RequiresPermissionsDesc(menu = {"系统管理", "管理员管理"}, button = "添加")
    @PostMapping("/create")
    public Object create(@RequestBody LeomallAdmin admin) {
        Object error = validate(admin, true);
        if (error != null) {
            return error;
        }
        error = validateRoleGrant(admin.getRoleIds());
        if (error != null) {
            return error;
        }

        String username = admin.getUsername();
        List<LeomallAdmin> adminList = adminService.findAdmin(username);
        if (adminList.size() > 0) {
            return ResponseUtil.fail(ADMIN_NAME_EXIST, "管理员已经存在");
        }

        String rawPassword = admin.getPassword();
        BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
        String encodedPassword = encoder.encode(rawPassword);
        admin.setPassword(encodedPassword);
        adminService.add(admin);
        logHelper.logAuthSucceed("添加管理员", username);
        admin.setPassword(null);
        return ResponseUtil.ok(admin);
    }

    @PreAuthorize("hasAuthority('admin:admin:read')")
    @RequiresPermissionsDesc(menu = {"系统管理", "管理员管理"}, button = "详情")
    @GetMapping("/read")
    public Object read(@NotNull Integer id) {
        LeomallAdmin admin = adminService.findById(id);
        if (admin != null) {
            admin.setPassword(null);
        }
        return ResponseUtil.ok(admin);
    }

    @PreAuthorize("hasAuthority('admin:admin:update')")
    @RequiresPermissionsDesc(menu = {"系统管理", "管理员管理"}, button = "编辑")
    @PostMapping("/update")
    public Object update(@RequestBody LeomallAdmin admin) {
        Object error = validate(admin, false);
        if (error != null) {
            return error;
        }

        Integer anotherAdminId = admin.getId();
        if (anotherAdminId == null) {
            return ResponseUtil.badArgument();
        }
        Object roleError = validateRoleGrant(admin.getRoleIds());
        if (roleError != null) {
            return roleError;
        }
        // P2-7：非超级管理员不得编辑超级管理员账号（防间接提权）
        Authentication currentUser = SecurityContextHolder.getContext().getAuthentication();
        if (!currentUser.getAuthorities().stream().anyMatch(a -> "*".equals(a.getAuthority()))) {
            LeomallAdmin existing = adminService.findById(anotherAdminId);
            if (existing != null && existing.getRoleIds() != null
                    && permissionService.checkSuperPermission(Arrays.asList(existing.getRoleIds()))) {
                return ResponseUtil.fail(ADMIN_ALTER_NOT_ALLOWED, "仅超级管理员可编辑超级管理员账号");
            }
        }

        // 不允许管理员通过编辑接口修改密码
        admin.setPassword(null);

        if (adminService.updateById(admin) == 0) {
            return ResponseUtil.updatedDataFailed();
        }

        logHelper.logAuthSucceed("编辑管理员", admin.getUsername());
        return ResponseUtil.ok(admin);
    }

    @PreAuthorize("hasAuthority('admin:admin:delete')")
    @RequiresPermissionsDesc(menu = {"系统管理", "管理员管理"}, button = "删除")
    @PostMapping("/delete")
    public Object delete(@RequestBody LeomallAdmin admin) {
        Integer anotherAdminId = admin.getId();
        if (anotherAdminId == null) {
            return ResponseUtil.badArgument();
        }

        // 管理员不能删除自身账号
        Authentication currentUser = SecurityContextHolder.getContext().getAuthentication();
        LeomallAdmin currentAdmin = (LeomallAdmin) currentUser.getPrincipal();
        if (currentAdmin.getId().equals(anotherAdminId)) {
            return ResponseUtil.fail(ADMIN_DELETE_NOT_ALLOWED, "管理员不能删除自己账号");
        }

        adminService.deleteById(anotherAdminId);
        logHelper.logAuthSucceed("删除管理员", admin.getUsername());
        return ResponseUtil.ok();
    }
}
