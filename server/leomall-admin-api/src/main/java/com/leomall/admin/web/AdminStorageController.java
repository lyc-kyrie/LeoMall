package com.leomall.admin.web;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.security.access.prepost.PreAuthorize;
import com.leomall.admin.annotation.RequiresPermissionsDesc;
import com.leomall.core.storage.DirectUploadService;
import com.leomall.core.storage.StorageService;
import com.leomall.core.util.ResponseUtil;
import com.leomall.core.validator.Order;
import com.leomall.core.validator.Sort;
import com.leomall.db.domain.LeomallStorage;
import com.leomall.db.service.LeomallStorageService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.util.StringUtils;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import jakarta.validation.constraints.NotNull;
import java.io.IOException;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/leomall/admin/storage")
@Validated
public class AdminStorageController {
    private final Log logger = LogFactory.getLog(AdminStorageController.class);

    @Autowired
    private StorageService storageService;
    @Autowired
    private LeomallStorageService leomallStorageService;
    @Autowired
    private DirectUploadService directUploadService;

    /** S3：管理员直传签名（key 前缀固定 admin/{yyyyMM}/，10 分钟有效）。 */
    @PreAuthorize("hasAuthority('admin:storage:create')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "直传签名")
    @PostMapping("/sts")
    public Object sts(@RequestParam String filename) {
        if (!directUploadService.isEnabled()) {
            return ResponseUtil.fail(505, "直传未启用");
        }
        try {
            return ResponseUtil.ok(directUploadService.issue(
                    directUploadService.prefixForAdmin(), filename));
        } catch (IllegalArgumentException | IllegalStateException ex) {
            return ResponseUtil.fail(402, ex.getMessage());
        }
    }

    /** S3：管理员直传登记。校验前缀、图片后缀、20MB 与 image/*，并以 bucket 实际元数据为准。 */
    @PreAuthorize("hasAuthority('admin:storage:create')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "登记直传")
    @PostMapping("/register")
    public Object register(@RequestBody Map<String, Object> body) {
        if (!directUploadService.isEnabled()) {
            return ResponseUtil.fail(505, "直传未启用");
        }
        String key = textOf(body, "key");
        String name = textOf(body, "name");
        // 容忍上月前缀：UTC 月首签发、次月登记不应被判前缀不匹配
        List<String> prefixes = List.of(directUploadService.prefixForAdmin(),
                directUploadService.prefixForAdmin(1));
        try {
            directUploadService.validateKey(key, prefixes);
            DirectUploadService.ObjectStat stat = directUploadService.stat(key);
            if (stat == null) {
                return ResponseUtil.fail(402, "对象不存在，请先完成直传");
            }
            // 大小与类型一律以 bucket 实际元数据为准，不信任前端自报
            directUploadService.validateMeta(stat.getSize(), stat.getContentType());
            LeomallStorage existing = leomallStorageService.findByKey(key);
            if (existing != null) {
                return ResponseUtil.ok(existing);
            }
            LeomallStorage storage = new LeomallStorage();
            storage.setKey(key);
            storage.setName(name.length() > 100 ? name.substring(0, 100) : name);
            storage.setType(stat.getContentType());
            storage.setSize((int) stat.getSize());
            storage.setUrl(directUploadService.urlFor(key));
            storage.setDeleted(false);
            try {
                leomallStorageService.add(storage);
            } catch (DuplicateKeyException ex) {
                // 并发登记同一 key：由 key 唯一索引兜底，回查后幂等返回
                LeomallStorage raced = leomallStorageService.findByKey(key);
                return raced != null ? ResponseUtil.ok(raced) : ResponseUtil.fail(402, "该 key 已被登记");
            }
            return ResponseUtil.ok(storage);
        } catch (IllegalArgumentException | IllegalStateException ex) {
            return ResponseUtil.fail(402, ex.getMessage());
        }
    }

    /** 请求体取值：显式传 null 时不要落成字符串 "null"。 */
    private static String textOf(Map<String, Object> body, String field) {
        Object value = body.get(field);
        return value == null ? "" : String.valueOf(value);
    }

    @PreAuthorize("hasAuthority('admin:storage:list')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "查询")
    @GetMapping("/list")
    public Object list(String key, String name,
                       @RequestParam(defaultValue = "1") Integer page,
                       @RequestParam(defaultValue = "10") Integer limit,
                       @Sort @RequestParam(defaultValue = "add_time") String sort,
                       @Order @RequestParam(defaultValue = "desc") String order) {
        List<LeomallStorage> storageList = leomallStorageService.querySelective(key, name, page, limit, sort, order);
        return ResponseUtil.okList(storageList);
    }

    @PreAuthorize("hasAuthority('admin:storage:create')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "上传")
    @PostMapping("/create")
    public Object create(@RequestParam("file") MultipartFile file) throws IOException {
        String originalFilename = file.getOriginalFilename();
        LeomallStorage leomallStorage = storageService.store(file.getInputStream(), file.getSize(),
                file.getContentType(), originalFilename);
        return ResponseUtil.ok(leomallStorage);
    }

    @PreAuthorize("hasAuthority('admin:storage:read')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "详情")
    @PostMapping("/read")
    public Object read(@NotNull Integer id) {
        LeomallStorage storageInfo = leomallStorageService.findById(id);
        if (storageInfo == null) {
            return ResponseUtil.badArgumentValue();
        }
        return ResponseUtil.ok(storageInfo);
    }

    @PreAuthorize("hasAuthority('admin:storage:update')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "编辑")
    @PostMapping("/update")
    public Object update(@RequestBody LeomallStorage leomallStorage) {
        // P2-8：仅允许修改展示名称。key/url/type/size 由服务端上传时写入，
        // 防止篡改存储记录指向任意路径/类型（配合 fetch 内联回显扩大攻击面）。
        if (leomallStorage.getId() == null) {
            return ResponseUtil.badArgument();
        }
        LeomallStorage existing = leomallStorageService.findById(leomallStorage.getId());
        if (existing == null) {
            return ResponseUtil.badArgumentValue();
        }
        LeomallStorage patch = new LeomallStorage();
        patch.setId(existing.getId());
        patch.setName(leomallStorage.getName());
        if (leomallStorageService.update(patch) == 0) {
            return ResponseUtil.updatedDataFailed();
        }
        existing.setName(patch.getName());
        return ResponseUtil.ok(existing);
    }

    @PreAuthorize("hasAuthority('admin:storage:delete')")
    @RequiresPermissionsDesc(menu = {"系统管理", "对象存储"}, button = "删除")
    @PostMapping("/delete")
    public Object delete(@RequestBody LeomallStorage leomallStorage) {
        String key = leomallStorage.getKey();
        if (StringUtils.isEmpty(key)) {
            return ResponseUtil.badArgument();
        }
        leomallStorageService.deleteByKey(key);
        storageService.delete(key);
        return ResponseUtil.ok();
    }
}
