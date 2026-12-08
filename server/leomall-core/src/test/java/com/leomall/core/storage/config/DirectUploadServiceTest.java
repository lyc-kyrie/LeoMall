package com.leomall.core.storage.config;

import com.leomall.core.storage.DirectUploadService;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Arrays;
import java.util.Base64;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * S3：直传签名与登记校验（不依赖真实 bucket）。
 */
class DirectUploadServiceTest {

    private static final String PREFIX = "u/1/202612/";

    private StorageProperties ossProperties(boolean directUpload) {
        StorageProperties properties = new StorageProperties();
        properties.setActive("aliyun");
        properties.setDirectUpload(directUpload);
        StorageProperties.Aliyun aliyun = new StorageProperties.Aliyun();
        aliyun.setEndpoint("oss-cn-shenzhen.aliyuncs.com");
        aliyun.setBucketName("leomall-test");
        aliyun.setAccessKeyId("test-ak");
        aliyun.setAccessKeySecret("test-sk");
        properties.setAliyun(aliyun);
        return properties;
    }

    @Test
    void disabledByDefault() {
        assertFalse(new DirectUploadService(ossProperties(false)).isEnabled());
        assertThrows(IllegalStateException.class,
                () -> new DirectUploadService(ossProperties(false)).issue(PREFIX, "a.jpg"));
    }

    @Test
    void issueLocksKeyTypeAndSize() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        Map<String, Object> result = service.issue(PREFIX, "a.JPG");

        assertEquals("aliyun", result.get("provider"));
        assertEquals("https://leomall-test.oss-cn-shenzhen.aliyuncs.com", result.get("host"));
        assertTrue(((String) result.get("key")).startsWith(PREFIX));
        assertTrue(((String) result.get("key")).endsWith(".jpg"));
        assertEquals(DirectUploadService.MAX_SIZE_BYTES, result.get("maxSize"));
        // 类型由后缀推导，不再信任调用方传入
        assertEquals("image/jpeg", result.get("contentType"));
        // policy 锁了 success_action_status=200，必须随响应下发
        assertEquals("200", result.get("success_action_status"));

        String policyJson = new String(
                Base64.getDecoder().decode((String) result.get("policy")), StandardCharsets.UTF_8);
        assertTrue(policyJson.contains("\"eq\",\"$key\",\"" + result.get("key") + "\""), policyJson);
        assertTrue(policyJson.contains("\"eq\",\"$Content-Type\",\"image/jpeg\""), policyJson);
        assertTrue(policyJson.contains("\"content-length-range\",1," + DirectUploadService.MAX_SIZE_BYTES), policyJson);
        assertFalse(policyJson.contains("starts-with"), "key 必须逐个锁定，避免一份 policy 反复上传");
        assertFalse(policyJson.contains("success_action_status\",\"201"), "必须固定 200，前端按 200 判成功");

        // 签名是对 policy 的 HMAC-SHA1，非空且不是明文 secret
        String signature = (String) result.get("signature");
        assertFalse(signature.isBlank());
        assertFalse(signature.contains("test-sk"));
    }

    @Test
    void issueRejectsUnsupportedSuffix() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        assertThrows(IllegalArgumentException.class, () -> service.issue(PREFIX, "a.heic"));
        assertThrows(IllegalArgumentException.class, () -> service.issue(PREFIX, "noExt"));
        assertThrows(IllegalArgumentException.class, () -> service.issue(PREFIX, null));
    }

    @Test
    void validateKeyRejectsForgedPrefixBadSuffixAndOverlongKey() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        List<String> prefixes = List.of(PREFIX);

        assertThrows(IllegalArgumentException.class,
                () -> service.validateKey("a/9/x.jpg", prefixes));
        assertThrows(IllegalArgumentException.class,
                () -> service.validateKey(PREFIX + "x.html", prefixes));
        assertThrows(IllegalArgumentException.class,
                () -> service.validateKey(PREFIX + "x.jpg/../y.jpg", prefixes));
        // leomall_storage.key 是 varchar(63)，超长必须在入库前拦掉
        String overlong = PREFIX + "a".repeat(60) + ".jpg";
        assertThrows(IllegalArgumentException.class,
                () -> service.validateKey(overlong, prefixes));

        service.validateKey(PREFIX + "x.jpg", prefixes);
    }

    @Test
    void validateMetaRejectsBadSizeAndType() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));

        assertThrows(IllegalArgumentException.class, () -> service.validateMeta(0, "image/jpeg"));
        assertThrows(IllegalArgumentException.class,
                () -> service.validateMeta(21L * 1024 * 1024, "image/jpeg"));
        assertThrows(IllegalArgumentException.class, () -> service.validateMeta(1024, "text/html"));
        assertThrows(IllegalArgumentException.class, () -> service.validateMeta(1024, ""));
        // leomall_storage.type 是 varchar(20)
        assertThrows(IllegalArgumentException.class,
                () -> service.validateMeta(1024, "image/" + "a".repeat(30)));

        service.validateMeta(1024, "image/jpeg");
    }

    @Test
    void validateAcceptsPreviousMonthPrefix() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        String lastMonth = LocalDate.now(ZoneOffset.UTC).minusMonths(1)
                .format(DateTimeFormatter.ofPattern("yyyyMM"));
        String key = "u/1/" + lastMonth + "/abc.jpg";

        // 只给当月前缀必须拒绝；带上上月前缀则应通过（跨月签发/登记）
        assertThrows(IllegalArgumentException.class, () -> service.validateKey(key, List.of(PREFIX)));
        service.validateKey(key, Arrays.asList(PREFIX, "u/1/" + lastMonth + "/"));
    }
}
