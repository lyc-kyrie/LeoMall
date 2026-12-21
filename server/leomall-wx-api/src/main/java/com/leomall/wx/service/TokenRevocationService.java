package com.leomall.wx.service;

import com.auth0.jwt.interfaces.Claim;
import com.auth0.jwt.interfaces.DecodedJWT;
import com.leomall.core.state.StateStore;
import com.leomall.wx.util.JwtHelper;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.concurrent.atomic.AtomicLong;

/**
 * B4-3（M1）：用户端 JWT 吊销键（短期方案，配合 2h 无 refresh token 现状）。
 *
 * <p>为什么需要：{@link JwtHelper} 签发的 token 是无状态且 2h 有效，
 * 用户「忘记密码 / 重置密码」成功后，旧 token（可能已被他人窃取）在过期前仍可访问。
 * 短期兜底：改密成功时向 {@link StateStore} 写入 {@code leomall:jwt:revoked:<userId>}
 * （值 = 吊销发生的 epoch 秒，TTL = 2h，覆盖旧 token 的最长剩余寿命）；每次验 token
 * 时比较 token 的 iat：{@code iat <= revokedAt} 即视为已吊销。
 *
 * <p>为什么存「吊销时间」而不是布尔标记：改密后用户会用新密码重新登录拿到新 token
 * （iat > revokedAt），不能因为 2h 内存在吊销键而把新 token 也拒掉。
 *
 * <p>可用性取舍：StateStore（Redis）不可用时按「未吊销」放行（仅限流打日志），
 * 避免 Redis 故障把全体登录用户踢下线；吊销窗口最长 2h，属可接受的降级。
 * 多实例部署需 {@code leomall.redis.enabled=true}，否则吊销仅对写入的实例生效。
 */
@Service
public class TokenRevocationService {

    private static final Log logger = LogFactory.getLog(TokenRevocationService.class);

    /** 与其它状态键保持一致：统一 leomall: 前缀 */
    public static final String KEY_PREFIX = "leomall:jwt:revoked:";
    /** 等于 JwtHelper 签发的最长有效期（2h），过期后旧 token 已自然失效，无需保留吊销键 */
    public static final Duration REVOKE_TTL = Duration.ofHours(2);

    private static final long WARN_INTERVAL_MS = 60_000L;

    private final StateStore stateStore;
    private final AtomicLong lastWarnAt = new AtomicLong(0);

    public TokenRevocationService(StateStore stateStore) {
        this.stateStore = stateStore;
    }

    /** 改密/重置成功后调用：记录吊销时刻（epoch 秒），原 token 立即失效。 */
    public void revoke(Integer userId) {
        if (userId == null || userId <= 0) {
            return;
        }
        long now = Instant.now().getEpochSecond();
        stateStore.set(KEY_PREFIX + userId, String.valueOf(now), REVOKE_TTL);
        logger.info("JWT 吊销已写入 userId=" + userId + ", revokedAt=" + now + ", ttl=" + REVOKE_TTL);
    }

    /**
     * @param issuedAtEpochSecond token 的 iat（epoch 秒）
     * @return true 表示该 token 签发时间不晚于最近一次吊销，应拒绝
     */
    public boolean isRevoked(Integer userId, long issuedAtEpochSecond) {
        String value;
        try {
            value = stateStore.get(KEY_PREFIX + userId);
        } catch (RuntimeException e) {
            warnThrottled(userId, e);
            return false;
        }
        if (value == null) {
            return false;
        }
        try {
            long revokedAt = Long.parseLong(value.trim());
            return issuedAtEpochSecond <= revokedAt;
        } catch (NumberFormatException e) {
            // 键存在但值损坏：保守按已吊销处理（用户重新登录即可获得新 token）
            logger.warn("JWT 吊销键值非法，按已吊销处理 userId=" + userId + ", value=" + value);
            return true;
        }
    }

    /**
     * 验签 + 吊销校验的统一入口：无效/过期/已吊销均返回 null。
     * {@code @LoginUser} 解析器与秒杀拦截器都走这里，避免两处口径漂移。
     */
    public Integer resolveUserId(String token) {
        if (token == null || token.isEmpty()) {
            return null;
        }
        JwtHelper jwtHelper = new JwtHelper();
        DecodedJWT jwt = jwtHelper.verifyToken(token);
        if (jwt == null) {
            return null;
        }
        Claim claim = jwt.getClaim("userId");
        if (claim == null || claim.isNull()) {
            return null;
        }
        Integer userId = claim.asInt();
        if (userId == null || userId == 0) {
            return null;
        }
        Date iat = jwt.getIssuedAt();
        long issuedAt = iat == null ? 0L : iat.getTime() / 1000L;
        if (isRevoked(userId, issuedAt)) {
            logger.info("JWT 已吊销，拒绝 userId=" + userId + ", issuedAt=" + issuedAt);
            return null;
        }
        return userId;
    }

    private void warnThrottled(Integer userId, RuntimeException e) {
        long now = System.currentTimeMillis();
        long last = lastWarnAt.get();
        if (now - last > WARN_INTERVAL_MS && lastWarnAt.compareAndSet(last, now)) {
            logger.warn("JWT 吊销状态读取失败，按未吊销放行（可用性优先）userId=" + userId
                    + ", err=" + e.getClass().getSimpleName(), e);
        }
    }
}