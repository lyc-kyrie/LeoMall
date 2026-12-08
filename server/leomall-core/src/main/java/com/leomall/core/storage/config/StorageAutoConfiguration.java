package com.leomall.core.storage.config;

import com.leomall.core.storage.*;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
    @EnableConfigurationProperties(StorageProperties.class)
public class StorageAutoConfiguration {

    private final StorageProperties properties;

    public StorageAutoConfiguration(StorageProperties properties) {
        this.properties = properties;
    }

    @Bean
    public StorageService storageService() {
        StorageService storageService = new StorageService();
        String active = this.properties.getActive();
        storageService.setActive(active);
        if (active.equals("local")) {
            require(this.properties.getLocal().getStoragePath(), "leomall.storage.local.storagePath");
            storageService.setStorage(localStorage());
        } else if (active.equals("aliyun")) {
            StorageProperties.Aliyun aliyun = this.properties.getAliyun();
            require(aliyun.getEndpoint(), "LEOMALL_OSS_ENDPOINT");
            require(aliyun.getAccessKeyId(), "LEOMALL_OSS_ACCESS_KEY_ID");
            require(aliyun.getAccessKeySecret(), "LEOMALL_OSS_ACCESS_KEY_SECRET");
            require(aliyun.getBucketName(), "LEOMALL_OSS_BUCKET");
            storageService.setStorage(aliyunStorage());
        } else if (active.equals("tencent")) {
            StorageProperties.Tencent tencent = this.properties.getTencent();
            require(tencent.getSecretId(), "LEOMALL_COS_SECRET_ID");
            require(tencent.getSecretKey(), "LEOMALL_COS_SECRET_KEY");
            require(tencent.getBucketName(), "LEOMALL_COS_BUCKET");
            storageService.setStorage(tencentStorage());
        } else if (active.equals("qiniu")) {
            StorageProperties.Qiniu qiniu = this.properties.getQiniu();
            require(qiniu.getAccessKey(), "LEOMALL_QINIU_ACCESS_KEY");
            require(qiniu.getSecretKey(), "LEOMALL_QINIU_SECRET_KEY");
            require(qiniu.getBucketName(), "LEOMALL_QINIU_BUCKET");
            storageService.setStorage(qiniuStorage());
        } else {
            throw new IllegalStateException("leomall.storage.active=" + active + " 不支持，可选 local/aliyun/tencent/qiniu");
        }

        return storageService;
    }

    /**
     * S1：选中的存储模式必须有完整凭据。占位值/空值一律拒绝启动，
     * 避免带着假 AK 跑到线上、直到第一次上传才以 500 暴露。
     */
    private void require(String value, String key) {
        if (value == null || value.trim().isEmpty()) {
            throw new IllegalStateException(
                    "对象存储模式 " + this.properties.getActive() + " 缺少配置 " + key + "，请通过环境变量注入");
        }
    }

    /** S3：OSS 直传签名器；开关默认关，关闭时端点返回 505，前端回退旧上传。 */
    @Bean
    public DirectUploadService directUploadService(AliyunStorage aliyunStorage) {
        return new DirectUploadService(this.properties, aliyunStorage);
    }

    @Bean
    public LocalStorage localStorage() {
        LocalStorage localStorage = new LocalStorage();
        StorageProperties.Local local = this.properties.getLocal();
        localStorage.setAddress(local.getAddress());
        localStorage.setStoragePath(local.getStoragePath());
        return localStorage;
    }

    @Bean
    public AliyunStorage aliyunStorage() {
        AliyunStorage aliyunStorage = new AliyunStorage();
        StorageProperties.Aliyun aliyun = this.properties.getAliyun();
        aliyunStorage.setAccessKeyId(aliyun.getAccessKeyId());
        aliyunStorage.setAccessKeySecret(aliyun.getAccessKeySecret());
        aliyunStorage.setBucketName(aliyun.getBucketName());
        aliyunStorage.setEndpoint(aliyun.getEndpoint());
        return aliyunStorage;
    }

    @Bean
    public TencentStorage tencentStorage() {
        TencentStorage tencentStorage = new TencentStorage();
        StorageProperties.Tencent tencent = this.properties.getTencent();
        tencentStorage.setSecretId(tencent.getSecretId());
        tencentStorage.setSecretKey(tencent.getSecretKey());
        tencentStorage.setBucketName(tencent.getBucketName());
        tencentStorage.setRegion(tencent.getRegion());
        return tencentStorage;
    }

    @Bean
    public QiniuStorage qiniuStorage() {
        QiniuStorage qiniuStorage = new QiniuStorage();
        StorageProperties.Qiniu qiniu = this.properties.getQiniu();
        qiniuStorage.setAccessKey(qiniu.getAccessKey());
        qiniuStorage.setSecretKey(qiniu.getSecretKey());
        qiniuStorage.setBucketName(qiniu.getBucketName());
        qiniuStorage.setEndpoint(qiniu.getEndpoint());
        return qiniuStorage;
    }
}
