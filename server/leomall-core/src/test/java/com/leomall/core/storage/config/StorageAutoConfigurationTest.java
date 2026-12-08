package com.leomall.core.storage.config;

import com.leomall.core.storage.StorageService;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * S1：选中云存储但缺凭据时必须启动失败，且报错要指出具体环境变量。
 */
class StorageAutoConfigurationTest {

    @Test
    void aliyunWithoutAccessKeyFailsFast() {
        StorageProperties properties = new StorageProperties();
        properties.setActive("aliyun");
        StorageProperties.Aliyun aliyun = new StorageProperties.Aliyun();
        aliyun.setEndpoint("oss-cn-shenzhen.aliyuncs.com");
        aliyun.setBucketName("leomall");
        properties.setAliyun(aliyun);

        IllegalStateException error = assertThrows(IllegalStateException.class,
                () -> new StorageAutoConfiguration(properties).storageService());
        assertTrue(error.getMessage().contains("LEOMALL_OSS_ACCESS_KEY_ID"), error.getMessage());
    }

    @Test
    void localModeNeedsNoCloudCredentials() {
        StorageProperties properties = new StorageProperties();
        properties.setActive("local");
        StorageProperties.Local local = new StorageProperties.Local();
        local.setStoragePath("storage");
        local.setAddress("http://localhost:8080/leomall/wx/storage/fetch/");
        properties.setLocal(local);

        StorageService storageService = new StorageAutoConfiguration(properties).storageService();
        assertEquals("local", storageService.getActive());
    }
}
