package com.leomall.admin.web;

import org.springframework.security.access.prepost.PreAuthorize;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.core.Authentication;
import org.springframework.security.web.context.HttpSessionSecurityContextRepository;
import com.leomall.admin.security.AdminPasswordPolicy;
import com.leomall.core.util.JacksonUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.core.util.bcrypt.BCryptPasswordEncoder;
import com.leomall.core.validator.Order;
import com.leomall.core.validator.Sort;
import com.leomall.db.domain.LeomallAdmin;
import com.leomall.db.domain.LeomallIssue;
import com.leomall.db.domain.LeomallNotice;
import com.leomall.db.domain.LeomallNoticeAdmin;
import com.leomall.db.service.LeomallAdminService;
import com.leomall.db.service.LeomallNoticeAdminService;
import com.leomall.db.service.LeomallNoticeService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.util.StringUtils;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import static com.leomall.admin.util.AdminResponseCode.ADMIN_INVALID_ACCOUNT;
import static com.leomall.admin.util.AdminResponseCode.ADMIN_INVALID_PASSWORD;

@RestController
@RequestMapping("/leomall/admin/profile")
@Validated
public class AdminProfileController {
    private final Log logger = LogFactory.getLog(AdminProfileController.class);

    @Autowired
    private LeomallAdminService adminService;
    @Autowired
    private LeomallNoticeService noticeService;
    @Autowired
    private LeomallNoticeAdminService noticeAdminService;

    @PreAuthorize("isAuthenticated()")
    @PostMapping("/password")
    public Object create(@RequestBody String body, HttpServletRequest request) {
        String oldPassword = JacksonUtil.parseString(body, "oldPassword");
        String newPassword = JacksonUtil.parseString(body, "newPassword");
        if (StringUtils.isEmpty(oldPassword)) {
            return ResponseUtil.badArgument();
        }
        if (StringUtils.isEmpty(newPassword)) {
            return ResponseUtil.badArgument();
        }
        // 先验旧密码：凭据不对时不应该先返回策略结论——否则「旧密码输错 + 新密码太短」
        // 会报「长度不足」，把用户引向错误的修复方向。
        Authentication currentUser = SecurityContextHolder.getContext().getAuthentication();
        LeomallAdmin admin = (LeomallAdmin) currentUser.getPrincipal();

        BCryptPasswordEncoder encoder = new BCryptPasswordEncoder();
        if (!encoder.matches(oldPassword, admin.getPassword())) {
            return ResponseUtil.fail(ADMIN_INVALID_ACCOUNT, "账号密码不对");
        }

        // 改密接口必须和建号接口、前端表单走同一套口径（空白/长度/初始口令），
        // 否则可以改成一个登录端根本不接受的密码，把自己锁在门外。
        // 也不允许把密码「改成」初始口令：本接口会返回成功并清掉会话标记，
        // 但下次登录是按哈希重新判定的，立刻又变回初始口令，用户会认为修复失效。
        String policyError = AdminPasswordPolicy.checkNewPassword(newPassword);
        if (policyError != null) {
            return ResponseUtil.fail(ADMIN_INVALID_PASSWORD, policyError);
        }

        String encodedNewPassword = encoder.encode(newPassword);
        admin.setPassword(encodedNewPassword);

        adminService.updateById(admin);

        // P0-3：改密成功后同步解除会话标记，admin 之后可正常访问业务接口。
        // 同时把更新过密码哈希的 SecurityContext 显式写回会话：
        // 认证态存放在 HttpSession（当前未启用 Spring Session），
        // SecurityContextHolderFilter 每个请求都从会话恢复上下文，只改内存里的 principal
        // 不会落回会话，下一个请求恢复出来的仍是旧哈希，拦截器会继续判定为初始密码。
        HttpSession session = request.getSession(false);
        if (session != null) {
            session.setAttribute(AdminPasswordPolicy.SESSION_KEY, Boolean.FALSE);
            session.setAttribute(
                    HttpSessionSecurityContextRepository.SPRING_SECURITY_CONTEXT_KEY,
                    SecurityContextHolder.getContext());
        }

        return ResponseUtil.ok();
    }

    private Integer getAdminId(){
        Authentication currentUser = SecurityContextHolder.getContext().getAuthentication();
        LeomallAdmin admin = (LeomallAdmin) currentUser.getPrincipal();
        return admin.getId();
    }

    @PreAuthorize("isAuthenticated()")
    @GetMapping("/nnotice")
    public Object nNotice() {
        int count = noticeAdminService.countUnread(getAdminId());
        return ResponseUtil.ok(count);
    }

    @PreAuthorize("isAuthenticated()")
    @GetMapping("/lsnotice")
    public Object lsNotice(String title, String type,
                            @RequestParam(defaultValue = "1") Integer page,
                            @RequestParam(defaultValue = "10") Integer limit,
                            @Sort @RequestParam(defaultValue = "add_time") String sort,
                            @Order @RequestParam(defaultValue = "desc") String order) {
        List<LeomallNoticeAdmin> noticeList = noticeAdminService.querySelective(title, type, getAdminId(), page, limit, sort, order);
        return ResponseUtil.okList(noticeList);
    }

    @PreAuthorize("isAuthenticated()")
    @PostMapping("/catnotice")
    public Object catNotice(@RequestBody String body) {
        Integer noticeId = JacksonUtil.parseInteger(body, "noticeId");
        if(noticeId == null){
            return ResponseUtil.badArgument();
        }

        LeomallNoticeAdmin noticeAdmin = noticeAdminService.find(noticeId, getAdminId());
        if(noticeAdmin == null){
           return ResponseUtil.badArgumentValue();
        }
        // 更新通知记录中的时间
        noticeAdmin.setReadTime(LocalDateTime.now());
        noticeAdminService.update(noticeAdmin);

        // 返回通知的相关信息
        Map<String, Object> data = new HashMap<>();
        LeomallNotice notice = noticeService.findById(noticeId);
        data.put("title", notice.getTitle());
        data.put("content", notice.getContent());
        data.put("time", notice.getUpdateTime());
        Integer adminId = notice.getAdminId();
        if(adminId.equals(0)){
            data.put("admin", "系统");
        }
        else{
            LeomallAdmin admin = adminService.findById(notice.getAdminId());
            data.put("admin", admin.getUsername());
            data.put("avatar", admin.getAvatar());
        }
        return ResponseUtil.ok(data);
    }

    @PreAuthorize("isAuthenticated()")
    @PostMapping("/bcatnotice")
    public Object bcatNotice(@RequestBody String body) {
        List<Integer> ids = JacksonUtil.parseIntegerList(body, "ids");
        noticeAdminService.markReadByIds(ids, getAdminId());
        return ResponseUtil.ok();
    }

    @PreAuthorize("isAuthenticated()")
    @PostMapping("/rmnotice")
    public Object rmNotice(@RequestBody String body) {
        Integer id = JacksonUtil.parseInteger(body, "id");
        if(id == null){
            return ResponseUtil.badArgument();
        }
        noticeAdminService.deleteById(id, getAdminId());
        return ResponseUtil.ok();
    }

    @PreAuthorize("isAuthenticated()")
    @PostMapping("/brmnotice")
    public Object brmNotice(@RequestBody String body) {
        List<Integer> ids = JacksonUtil.parseIntegerList(body, "ids");
        noticeAdminService.deleteByIds(ids, getAdminId());
        return ResponseUtil.ok();
    }

}
