package com.leomall.core.storage;

import com.aliyun.oss.model.ObjectMetadata;
import com.leomall.core.storage.config.StorageProperties;
import com.leomall.core.util.CharUtil;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * S3：OSS 直传签名（PostObject 临时策略）。
 *
 * <p>不引入 STS 服务与 RAM 角色：后端用 bucket AK/SK 现签一份 10 分钟有效的
 * PostObject policy，浏览器按 OSS 表单直传，key 与类型/大小由 policy 条件锁定。
 * 这样前端不需要 ali-oss SDK，也不接触长期密钥。
 */
public class DirectUploadService {

    /** 与后端 multipart 上限一致 */
    public static final long MAX_SIZE_BYTES = 20L * 1024 * 1024;
    /** leomall_storage.key 字段长度上限（varchar(63)） */
    public static final int MAX_KEY_LENGTH = 63;
    /** leomall_storage.type 字段长度上限（varchar(20)） */
    public static final int MAX_TYPE_LENGTH = 20;

    /** 图片后缀白名单 → Content-Type。类型由后缀推导，不接受客户端声明。 */
    private static final Map<String, String> SUFFIX_TYPES = new LinkedHashMap<>();

    static {
        SUFFIX_TYPES.put(".jpg", "image/jpeg");
        SUFFIX_TYPES.put(".jpeg", "image/jpeg");
        SUFFIX_TYPES.put(".png", "image/png");
        SUFFIX_TYPES.put(".gif", "image/gif");
        SUFFIX_TYPES.put(".webp", "image/webp");
        SUFFIX_TYPES.put(".bmp", "image/bmp");
    }

    private static final DateTimeFormatter EXPIRE_FORMAT =
            DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss'Z'").withZone(ZoneOffset.UTC);
    private static final DateTimeFormatter MONTH_FORMAT = DateTimeFormatter.ofPattern("yyyyMM");

    private final StorageProperties properties;
    /** 登记前查对象真实元数据用；单测或未装配时为 null。 */
    private final AliyunStorage aliyunStorage;

    public DirectUploadService(StorageProperties properties) {
        this(properties, null);
    }

    public DirectUploadService(StorageProperties properties, AliyunStorage aliyunStorage) {
        this.properties = properties;
        this.aliyunStorage = aliyunStorage;
    }

    /** 开关打开 + active=aliyun + AK/SK 齐全才可用；否则端点返回 505，前端回退旧上传。 */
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
        return prefixForUser(userId, 0);
    }

    /**
     * @param monthsBack 0=当月；1=上月。登记时同时容忍上月前缀，避免每月 UTC 月首
     *                   （中国时间 1 日 08:00 前后）签发与登记跨月被判前缀不匹配。
     */
    public String prefixForUser(int userId, int monthsBack) {
        return "u/" + userId + "/" + monthPrefix(monthsBack) + "/";
    }

    public String prefixForAdmin() {
        return prefixForAdmin(0);
    }

    public String prefixForAdmin(int monthsBack) {
        return "admin/" + monthPrefix(monthsBack) + "/";
    }

    /**
     * 签发一次直传凭证。filename 只用于取后缀推导 Content-Type，key 由服务端生成，客户端不能指定。
     */
    public Map<String, Object> issue(String prefix, String filename) {
        if (!isEnabled()) {
            throw new IllegalStateException("直传未启用：需要 LEOMALL_STORAGE_DIRECT_UPLOAD=true 且 active=aliyun");
        }
        String suffix = suffixOf(filename);
        if (suffix == null) {
            // 后缀决定 Content-Type 与 policy 条件：不在这里拦掉，key 会拼出 "...null" 且永远登记不上
            throw new IllegalArgumentException("仅支持图片后缀 " + String.join("/", SUFFIX_TYPES.keySet()));
        }
        String key = prefix + CharUtil.getRandomString(20) + suffix;
        String type = SUFFIX_TYPES.get(suffix);
        Instant expire = Instant.now().plus(10, ChronoUnit.MINUTES);

        String policyJson = "{\"expiration\":\"" + EXPIRE_FORMAT.format(expire) + "\","
                + "\"conditions\":[[\"content-length-range\",1," + MAX_SIZE_BYTES + "],"
                + "[\"eq\",\"$key\",\"" + key + "\"],"
                + "[\"eq\",\"$Content-Type\",\"" + type + "\"],"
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
        // policy 锁了 success_action_status=200，前端表单必须带该字段，这里一并下发避免口口相传
        result.put("success_action_status", "200");
        return result;
    }

    /** 登记前校验：前缀归属、key 长度、非法字符、后缀白名单。 */
    public void validateKey(String key, List<String> allowedPrefixes) {
        if (!notBlank(key) || allowedPrefixes == null
                || allowedPrefixes.stream().noneMatch(p -> notBlank(p) && key.startsWith(p))) {
            throw new IllegalArgumentException("key 前缀不匹配");
        }
        if (key.length() > MAX_KEY_LENGTH) {
            throw new IllegalArgumentException("key 长度不能超过 " + MAX_KEY_LENGTH);
        }
        if (key.contains("..") || key.contains("\\") || key.contains("\n") || key.contains("\r")) {
            throw new IllegalArgumentException("key 含非法字符");
        }
        if (suffixOf(key) == null) {
            throw new IllegalArgumentException("仅支持图片后缀 " + String.join("/", SUFFIX_TYPES.keySet()));
        }
    }

    /** 登记前校验：大小区间与 image/*，并卡住 DB 字段长度。 */
    public void validateMeta(long size, String contentType) {
        if (size <= 0 || size > MAX_SIZE_BYTES) {
            throw new IllegalArgumentException("文件大小必须在 1 字节到 20MB 之间");
        }
        if (!notBlank(contentType) || !contentType.toLowerCase().startsWith("image/")) {
            throw new IllegalArgumentException("Content-Type 必须是 image/*");
        }
        if (contentType.length() > MAX_TYPE_LENGTH) {
            throw new IllegalArgumentException("Content-Type 长度不能超过 " + MAX_TYPE_LENGTH);
        }
    }

    public void validate(String key, String expectedPrefix, long size, String contentType) {
        validate(key, List.of(expectedPrefix), size, contentType);
    }

    public void validate(String key, List<String> allowedPrefixes, long size, String contentType) {
        validateKey(key, allowedPrefixes);
        validateMeta(size, contentType);
    }

    /**
     * 查 bucket 中对象的真实元数据；对象不存在返回 null。
     * 登记必须以此为准，不信任前端自报的 size/type。
     */
    public ObjectStat stat(String key) {
        if (aliyunStorage == null) {
            throw new IllegalStateException("直传对象校验未装配 AliyunStorage，无法登记");
        }
        ObjectMetadata metadata = aliyunStorage.statObject(key);
        if (metadata == null) {
            return null;
        }
        return new ObjectStat(metadata.getContentLength(), metadata.getContentType());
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

    private static String monthPrefix(int monthsBack) {
        return LocalDate.now(ZoneOffset.UTC).minusMonths(monthsBack).format(MONTH_FORMAT);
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
        return SUFFIX_TYPES.containsKey(suffix) ? suffix : null;
    }

    private static boolean notBlank(String value) {
        return value != null && !value.trim().isEmpty();
    }

    /** 对象真实元数据（size 单位字节）。 */
    public static final class ObjectStat {
        private final long size;
        private final String contentType;

        ObjectStat(long size, String contentType) {
            this.size = size;
            this.contentType = contentType;
        }

        public long getSize() {
            return size;
        }

        public String getContentType() {
            return contentType;
        }
    }
}
