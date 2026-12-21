package com.leomall.wx.service;

import com.auth0.jwt.JWT;
import com.auth0.jwt.algorithms.Algorithm;
import com.leomall.core.state.InMemoryStateStore;
import com.leomall.core.state.StateStore;
import com.leomall.wx.util.JwtHelper;
import org.junit.jupiter.api.Assertions;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * B4-3（M1）回归：JWT 吊销键（改密后旧 token 失效、新 token 不受影响、故障降级口径）。
 */
public class TokenRevocationServiceTest {

    private static final String SECRET = "leomall-test-secret-0123456789-abcdefghijklmnopqrstuvwxyz"; //gitleaks:allow 测试夹具

    @BeforeAll
    static void initSecret() {
        JwtHelper.configure(SECRET);
    }

    private static String tokenWithIat(int userId, long iatEpochSecond, long expEpochSecond) {
        return JWT.create()
                .withClaim("userId", userId)
                .withIssuer("LEOMALL")
                .withSubject("this is leomall token")
                .withAudience("MINIAPP")
                .withIssuedAt(Date.from(Instant.ofEpochSecond(iatEpochSecond)))
                .withExpiresAt(Date.from(Instant.ofEpochSecond(expEpochSecond)))
                .sign(Algorithm.HMAC256(SECRET));
    }

    @Test
    public void noRevocationKey_acceptsValidToken() {
        TokenRevocationService service = new TokenRevocationService(new InMemoryStateStore());
        String token = UserTokenManager.generateToken(42);
        Assertions.assertEquals(42, service.resolveUserId(token));
    }

    @Test
    public void revoked_oldTokenRejected_newTokenAccepted() {
        InMemoryStateStore store = new InMemoryStateStore();
        TokenRevocationService service = new TokenRevocationService(store);
        long now = Instant.now().getEpochSecond();
        String oldToken = tokenWithIat(7, now - 60, now + 7200);

        // 改密前：旧 token 有效
        Assertions.assertEquals(7, service.resolveUserId(oldToken));

        // 模拟 5 秒前完成改密（吊销时刻 now-5）：旧 token（iat <= revokedAt）拒绝
        store.set("leomall:jwt:revoked:7", String.valueOf(now - 5), Duration.ofHours(2));
        Assertions.assertNull(service.resolveUserId(oldToken));
        // 其他用户不受影响
        Assertions.assertEquals(8, service.resolveUserId(tokenWithIat(8, now - 60, now + 7200)));
        // 改密后重新登录拿到的新 token（iat=now > revokedAt）应放行（即使 2h 吊销键仍在）
        Assertions.assertEquals(7, service.resolveUserId(tokenWithIat(7, now, now + 7200)));
    }

    @Test
    public void revokeWithRealClock_rejectsPreviouslyIssuedToken() {
        TokenRevocationService service = new TokenRevocationService(new InMemoryStateStore());
        long now = Instant.now().getEpochSecond();
        String oldToken = tokenWithIat(21, now - 60, now + 7200);
        Assertions.assertEquals(21, service.resolveUserId(oldToken));

        service.revoke(21);

        Assertions.assertNull(service.resolveUserId(oldToken));
    }

    @Test
    public void tokenIssuedInSameSecondAsRevoke_isRejected() {
        TokenRevocationService service = new TokenRevocationService(new InMemoryStateStore());
        long now = Instant.now().getEpochSecond();
        service.revoke(9);
        // 同秒签发无法区分先后，保守按已吊销（用户 1 秒后重登即可拿到 iat > revokedAt 的新 token）
        String sameSecond = tokenWithIat(9, now, now + 7200);
        Assertions.assertNull(service.resolveUserId(sameSecond));
    }

    @Test
    public void invalidTokens_returnNull() {
        TokenRevocationService service = new TokenRevocationService(new InMemoryStateStore());
        Assertions.assertNull(service.resolveUserId(null));
        Assertions.assertNull(service.resolveUserId(""));
        Assertions.assertNull(service.resolveUserId("not-a-jwt"));
        Assertions.assertNull(service.resolveUserId("a.b.c"));
    }

    @Test
    public void stateStoreFailure_failsOpen() {
        StateStore broken = new StubStateStore() {
            @Override
            public String get(String key) {
                throw new IllegalStateException("redis down");
            }
        };
        TokenRevocationService service = new TokenRevocationService(broken);
        String token = tokenWithIat(11, Instant.now().getEpochSecond() - 10, Instant.now().getEpochSecond() + 7200);
        // Redis 不可用时放行（可用性优先），不把全体用户踢下线
        Assertions.assertEquals(11, service.resolveUserId(token));
    }

    @Test
    public void corruptRevocationValue_treatedAsRevoked() {
        StateStore corrupt = new StubStateStore() {
            @Override
            public String get(String key) {
                return "garbage";
            }
        };
        TokenRevocationService service = new TokenRevocationService(corrupt);
        String token = tokenWithIat(12, Instant.now().getEpochSecond() - 10, Instant.now().getEpochSecond() + 7200);
        Assertions.assertNull(service.resolveUserId(token));
    }

    @Test
    public void revokeWritesKeyWithTwoHourTtl_andIgnoresInvalidUser() {
        AtomicInteger sets = new AtomicInteger();
        StubStateStore store = new StubStateStore() {
            @Override
            public void set(String key, String value, Duration ttl) {
                Assertions.assertEquals("leomall:jwt:revoked:5", key);
                Assertions.assertEquals(TokenRevocationService.REVOKE_TTL, ttl);
                Assertions.assertEquals(2, ttl.toHours());
                sets.incrementAndGet();
            }
        };
        TokenRevocationService service = new TokenRevocationService(store);
        service.revoke(5);
        service.revoke(null);
        service.revoke(0);
        Assertions.assertEquals(1, sets.get());
    }

    /** 只覆盖用到的 get/set，其余方法不应在吊销路径被调用 */
    private static class StubStateStore implements StateStore {
        @Override public String get(String key) { return null; }
        @Override public void set(String key, String value, Duration ttl) { }
        @Override public boolean delete(String key) { return false; }
        @Override public boolean setIfAbsent(String key, String value, Duration ttl) { return false; }
        @Override public long increment(String key, Duration ttl) { return 0; }
        @Override public long decrement(String key) { return 0; }
        @Override public String tryLock(String key, Duration ttl) { return null; }
        @Override public void unlock(String key, String token) { }
    }
}