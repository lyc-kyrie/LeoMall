package com.leomall.core.storage;

import com.leomall.core.storage.config.StorageProperties;
import com.leomall.core.util.CharUtil;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * S3：OSS 直传签名（PostObject 临时策略）。
 *
 * <p>不引入 STS 服务与 RAM 角色：后端用 bucket AK/SK 现签一份 10 分钟有效的
 * PostObject policy，浏览器按 OSS 表单直传，key 前缀与大小/类型由 policy 条件锁定。
 * 这样前端不需要 ali-oss SDK，也不接触长期密钥。
 */
public class DirectUploadService {

    /** 与后端 multipart 上限一致 */
    public static final long MAX_SIZE_BYTES = 20L * 1024 * 1024;
    private static final String[] ALLOWED_SUFFIXES =
            {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"};

    private static final DateTimeFormatter EXPIRE_FORMAT =
            DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss'Z'").withZone(ZoneOffset.UTC);

    private final StorageProperties properties;

    public DirectUploadService(StorageProperties properties) {
        this.properties = properties;
    }

    /** 开关打开 + active=aliyun + AK/SK 齐全才可用；否则端点返回 501，前端回退旧上传。 */
    public boolean isEnabled() {
        return properties.isDirectUpload()
                && "aliyun".equals(properties.getActive())
                && notBlank(properties.getAliyun().getAccessKeyId())
                && notBlank(properties.getAliyun().getAccessKeySecret())
                && notBlank(properties.getAliyun().getBucketName());
    }

    public String host() {
        StorageProperties.Aliyun aliyun = properties.getAliyun();
        return "https://" + aliyun.getBucketName() + "." + aliyun.getEndpoint();
    }

    public String prefixForUser(int userId) {
        return "u/" + userId + "/" + DateTimeFormatter.ofPattern("yyyyMM").withZone(ZoneOffset.UTC).format(Instant.now()) + "/";
    }

    public String prefixForAdmin() {
        return "admin/" + DateTimeFormatter.ofPattern("yyyyMM").withZone(ZoneOffset.UTC).format(Instant.now()) + "/";
    }

    /**
     * 签发一次直传凭证。filename 只用于取后缀与展示名，key 由服务端生成，客户端不能指定。
     */
    public Map<String, Object> issue(String prefix, String filename, String contentType) {
        if (!isEnabled()) {
            throw new IllegalStateException("直传未启用：需要 LEOMALL_STORAGE_DIRECT_UPLOAD=true 且 active=aliyun");
        }
        String suffix = suffixOf(filename);
        String key = prefix + CharUtil.getRandomString(20) + suffix;
        String type = notBlank(contentType) ? contentType : "application/octet-stream";
        Instant expire = Instant.now().plus(10, ChronoUnit.MINUTES);

        String policyJson = "{\"expiration\":\"" + EXPIRE_FORMAT.format(expire) + "\","
                + "\"conditions\":[[\"content-length-range\",0," + MAX_SIZE_BYTES + "],"
                + "[\"starts-with\",\"$key\",\"" + prefix + "\"],"
                + "[\"eq\",\"$success_action_status\",\"200\"]]}";
        String policy = Base64.getEncoder().encodeToString(policyJson.getBytes(StandardCharsets.UTF_8));
        String signature = sign(policy);

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("provider", "aliyun");
        result.put("host", host());
        result.put("key", key);
        result.put("accessId", properties.getAliyun().getAccessKeyId());
        result.put("policy", policy);
        result.put("signature", signature);
        result.put("expireAt", expire.getEpochSecond());
        result.put("maxSize", MAX_SIZE_BYTES);
        result.put("contentType", type);
        return result;
    }

    /** 登记前校验：前缀归属、后缀白名单、大小、类型，任一不符直接拒绝。 */
    public void validate(String key, String expectedPrefix, long size, String contentType) {
        if (!notBlank(key) || !key.startsWith(expectedPrefix)) {
            throw new IllegalArgumentException("key 前缀不匹配");
        }
        if (key.contains("..") || key.contains("\\") || key.contains("\n") || key.contains("\r")) {
            throw new IllegalArgumentException("key 含非法字符");
        }
        if (suffixOf(key) == null) {
            throw new IllegalArgumentException("仅支持图片后缀 " + String.join("/", ALLOWED_SUFFIXES));
        }
        if (size <= 0 || size > MAX_SIZE_BYTES) {
            throw new IllegalArgumentException("文件大小必须在 1 字节到 20MB 之间");
        }
        if (!notBlank(contentType) || !contentType.toLowerCase().startsWith("image/")) {
            throw new IllegalArgumentException("Content-Type 必须是 image/*");
        }
    }

    public String urlFor(String key) {
        return host() + "/" + key;
    }

    private String sign(String policy) {
        try {
            Mac mac = Mac.getInstance("HmacSHA1");
            mac.init(new SecretKeySpec(
                    properties.getAliyun().getAccessKeySecret().getBytes(StandardCharsets.UTF_8), "HmacSHA1"));
            return Base64.getEncoder().encodeToString(mac.doFinal(policy.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception ex) {
            throw new IllegalStateException("OSS 直传签名失败", ex);
        }
    }

    private static String suffixOf(String filename) {
        if (filename == null) {
            return null;
        }
        int index = filename.lastIndexOf('.');
        if (index < 0) {
            return null;
        }
        String suffix = filename.substring(index).toLowerCase();
        for (String allowed : ALLOWED_SUFFIXES) {
            if (allowed.equals(suffix)) {
                return suffix;
            }
        }
        return null;
    }

    private static boolean notBlank(String value) {
        return value != null && !value.trim().isEmpty();
    }
}
