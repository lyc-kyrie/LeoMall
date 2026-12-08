package com.leomall.core.storage.config;

import com.leomall.core.storage.DirectUploadService;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * S3：直传签名与登记校验（不依赖真实 bucket）。
 */
class DirectUploadServiceTest {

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
                () -> new DirectUploadService(ossProperties(false)).issue("u/1/202612/", "a.jpg", "image/jpeg"));
    }

    @Test
    void issueLocksPrefixAndSize() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        Map<String, Object> result = service.issue("u/1/202612/", "a.JPG", "image/jpeg");

        assertEquals("aliyun", result.get("provider"));
        assertEquals("https://leomall-test.oss-cn-shenzhen.aliyuncs.com", result.get("host"));
        assertTrue(((String) result.get("key")).startsWith("u/1/202612/"));
        assertTrue(((String) result.get("key")).endsWith(".jpg"));
        assertEquals(DirectUploadService.MAX_SIZE_BYTES, result.get("maxSize"));

        String policyJson = new String(
                Base64.getDecoder().decode((String) result.get("policy")), StandardCharsets.UTF_8);
        assertTrue(policyJson.contains("starts-with"), policyJson);
        assertTrue(policyJson.contains("u/1/202612/"), policyJson);
        assertTrue(policyJson.contains("\"content-length-range\",0," + DirectUploadService.MAX_SIZE_BYTES), policyJson);
        assertFalse(policyJson.contains("success_action_status\",\"201"), "必须固定 200，前端按 200 判成功");

        // 签名是对 policy 的 HMAC-SHA1，非空且不是明文 secret
        String signature = (String) result.get("signature");
        assertFalse(signature.isBlank());
        assertFalse(signature.contains("test-sk"));
    }

    @Test
    void registerRejectsForgedPrefixAndNonImage() {
        DirectUploadService service = new DirectUploadService(ossProperties(true));
        assertThrows(IllegalArgumentException.class,
                () -> service.validate("a/9/x.jpg", "u/1/202612/", 1024, "image/jpeg"));
        assertThrows(IllegalArgumentException.class,
                () -> service.validate("u/1/202612/x.html", "u/1/202612/", 1024, "text/html"));
        assertThrows(IllegalArgumentException.class,
                () -> service.validate("u/1/202612/x.jpg", "u/1/202612/", 21L * 1024 * 1024, "image/jpeg"));
        assertThrows(IllegalArgumentException.class,
                () -> service.validate("u/1/202612/x.jpg", "u/1/202612/", 1024, "text/html"));

        service.validate("u/1/202612/x.jpg", "u/1/202612/", 1024, "image/jpeg");
    }
}
