package com.leomall.wx.web;

import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import com.leomall.core.storage.DirectUploadService;
import com.leomall.core.storage.StorageService;
import com.leomall.core.util.CharUtil;
import com.leomall.core.util.ResponseUtil;
import com.leomall.db.domain.LeomallStorage;
import com.leomall.db.service.LeomallStorageService;
import com.leomall.wx.annotation.LoginUser;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.core.io.Resource;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.validation.annotation.Validated;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.multipart.MultipartFile;

import java.io.IOException;
import java.util.List;
import java.util.Map;

/**
 * 对象存储服务
 */
@RestController
@RequestMapping("/leomall/wx/storage")
@Validated
public class WxStorageController {
    private final Log logger = LogFactory.getLog(WxStorageController.class);

    @Autowired
    private StorageService storageService;
    @Autowired
    private LeomallStorageService leomallStorageService;
    @Autowired
    private DirectUploadService directUploadService;

    /**
     * S3：签发 OSS PostObject 直传凭证。policy 锁定具体 key（u/{userId}/{yyyyMM}/ 前缀）、
     * Content-Type（按后缀推导）、20MB 上限与 success_action_status=200，10 分钟有效。
     */
    @PostMapping("/sts")
    public Object sts(@LoginUser Integer userId,
                      @RequestParam String filename) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        if (!directUploadService.isEnabled()) {
            return ResponseUtil.fail(505, "直传未启用");
        }
        try {
            return ResponseUtil.ok(directUploadService.issue(
                    directUploadService.prefixForUser(userId), filename));
        } catch (IllegalArgumentException | IllegalStateException ex) {
            return ResponseUtil.fail(402, ex.getMessage());
        }
    }

    /**
     * S3：直传完成后登记 leomall_storage。服务端只信任自己签发前缀，
     * 伪造前缀/非图片/超 20MB 一律拒绝，且大小与类型以 bucket 实际元数据为准。
     */
    @PostMapping("/register")
    public Object register(@LoginUser Integer userId, @RequestBody Map<String, Object> body) {
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        if (!directUploadService.isEnabled()) {
            return ResponseUtil.fail(505, "直传未启用");
        }
        String key = textOf(body, "key");
        String name = textOf(body, "name");
        // 容忍上月前缀：UTC 月首签发、次月登记不应被判前缀不匹配
        List<String> prefixes = List.of(directUploadService.prefixForUser(userId),
                directUploadService.prefixForUser(userId, 1));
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

    private String generateKey(String originalFilename) {
        int index = originalFilename.lastIndexOf('.');
        String suffix = originalFilename.substring(index);

        String key = null;
        LeomallStorage storageInfo = null;

        do {
            key = CharUtil.getRandomString(20) + suffix;
            storageInfo = leomallStorageService.findByKey(key);
        }
        while (storageInfo != null);

        return key;
    }

    @PostMapping("/upload")
    public Object upload(@LoginUser Integer userId, @RequestParam("file") MultipartFile file) throws IOException {
        // P0-4：上传必须登录，杜绝匿名任意文件上传（存储滥用 / 恶意文件托管）
        if (userId == null) {
            return ResponseUtil.unlogin();
        }
        String originalFilename = file.getOriginalFilename();
        LeomallStorage leomallStorage = storageService.store(file.getInputStream(), file.getSize(), file.getContentType(), originalFilename);
        return ResponseUtil.ok(leomallStorage);
    }

    /**
     * 访问存储对象
     *
     * @param key 存储对象key
     * @return
     */
    @GetMapping("/fetch/{key:.+}")
    public ResponseEntity<Resource> fetch(@PathVariable String key) {
        if (!isSafeKey(key)) {
            return ResponseEntity.badRequest().build();
        }
        LeomallStorage leomallStorage = leomallStorageService.findByKey(key);
        if (leomallStorage == null) {
            return ResponseEntity.notFound().build();
        }
        Resource file = storageService.loadAsResource(key);
        if (file == null) {
            return ResponseEntity.notFound().build();
        }
        // P0-4：Content-Type 由服务端按后缀判定，不信任上传时客户端声明的 type；
        // 非图片一律附件下载，禁止 HTML/SVG 等在商城同源内联执行（存储型 XSS）。
        MediaType mediaType = imageMediaType(key);
        ResponseEntity.BodyBuilder builder = ResponseEntity.ok()
                .header("X-Content-Type-Options", "nosniff");
        if (mediaType == null) {
            return builder.contentType(MediaType.APPLICATION_OCTET_STREAM)
                    .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + file.getFilename() + "\"")
                    .body(file);
        }
        return builder.contentType(mediaType).body(file);
    }

    /**
     * 访问存储对象
     *
     * @param key 存储对象key
     * @return
     */
    @GetMapping("/download/{key:.+}")
    public ResponseEntity<Resource> download(@PathVariable String key) {
        if (!isSafeKey(key)) {
            return ResponseEntity.badRequest().build();
        }
        LeomallStorage leomallStorage = leomallStorageService.findByKey(key);
        if (leomallStorage == null) {
            return ResponseEntity.notFound().build();
        }
        Resource file = storageService.loadAsResource(key);
        if (file == null) {
            return ResponseEntity.notFound().build();
        }
        return ResponseEntity.ok()
                .contentType(MediaType.APPLICATION_OCTET_STREAM)
                .header("X-Content-Type-Options", "nosniff")
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + file.getFilename() + "\"")
                .body(file);
    }

    /** key 只允许「随机串+图片后缀」形态，拒绝任何路径分隔符与父目录引用 */
    private boolean isSafeKey(String key) {
        return key != null && !key.isEmpty()
                && !key.contains("..") && !key.contains("/") && !key.contains("\\");
    }

    /** 服务端判定的可内联图片类型；其余返回 null（走附件下载） */
    private MediaType imageMediaType(String key) {
        String lower = key.toLowerCase();
        if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) {
            return MediaType.IMAGE_JPEG;
        }
        if (lower.endsWith(".png")) {
            return MediaType.IMAGE_PNG;
        }
        if (lower.endsWith(".gif")) {
            return MediaType.IMAGE_GIF;
        }
        if (lower.endsWith(".webp")) {
            return MediaType.parseMediaType("image/webp");
        }
        return null;
    }

}
