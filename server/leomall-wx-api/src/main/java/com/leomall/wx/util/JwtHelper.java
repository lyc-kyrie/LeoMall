package com.leomall.wx.util;

import java.util.Calendar;
import java.util.Date;
import java.util.GregorianCalendar;
import java.util.HashMap;
import java.util.Map;

import com.auth0.jwt.JWT;
import com.auth0.jwt.JWTVerifier;
import com.auth0.jwt.algorithms.Algorithm;
import com.auth0.jwt.exceptions.JWTCreationException;
import com.auth0.jwt.exceptions.JWTVerificationException;
import com.auth0.jwt.interfaces.Claim;
import com.auth0.jwt.interfaces.DecodedJWT;
import org.apache.commons.logging.Log;
import org.apache.commons.logging.LogFactory;

public class JwtHelper {
	private static final Log logger = LogFactory.getLog(JwtHelper.class);
	// 秘钥：禁止硬编码。由 JwtSecretInitializer 在启动时从配置/环境变量
	// LEOMALL_JWT_SECRET 注入（>=32 字符），未配置则拒绝启动。
	// 更换密钥后，此前签发的所有 token 自动失效。
	private static volatile String secret;

	// 签名是有谁生成
	static final String ISSUSER = "LEOMALL";
	// 签名的主题
	static final String SUBJECT = "this is leomall token";
	// 签名的观众
	static final String AUDIENCE = "MINIAPP";

	/**
	 * 启动时注入密钥。长度不足 32 字符视为不安全配置，直接拒绝。
	 */
	public static void configure(String secretValue) {
		if (secretValue == null || secretValue.trim().length() < 32) {
			throw new IllegalStateException(
					"JWT 密钥未配置或长度不足 32 字符：请设置环境变量 LEOMALL_JWT_SECRET（强随机串），不允许使用默认值");
		}
		secret = secretValue.trim();
	}

	private static String secret() {
		String s = secret;
		if (s == null) {
			throw new IllegalStateException("JWT 密钥未初始化：请设置环境变量 LEOMALL_JWT_SECRET");
		}
		return s;
	}

	public String createToken(Integer userId){
		try {
		    Algorithm algorithm = Algorithm.HMAC256(secret());
		    Map<String, Object> map = new HashMap<String, Object>();
		    Date nowDate = new Date();
		    // 过期时间：2小时
		    Date expireDate = getAfterDate(nowDate,0,0,0,2,0,0);
	        map.put("alg", "HS256");
	        map.put("typ", "JWT");
		    String token = JWT.create()
		    	// 设置头部信息 Header
		    	.withHeader(map)
		    	// 设置 载荷 Payload
		    	.withClaim("userId", userId)
		        .withIssuer(ISSUSER)
		        .withSubject(SUBJECT)
		        .withAudience(AUDIENCE)
		        // 生成签名的时间
		        .withIssuedAt(nowDate)
		        // 签名过期的时间
		        .withExpiresAt(expireDate)
		        // 签名 Signature
		        .sign(algorithm);
		    return token;
		} catch (JWTCreationException exception){
			logger.error("JWT 签发失败", exception);
		}
		return null;
	}

	/**
	 * 验签并返回已解析的 JWT（B4-3：调用方需要 iat 做吊销判断）。
	 * 签名不合法/过期/畸形 token 一律返回 null，不抛异常。
	 */
	public DecodedJWT verifyToken(String token) {
		if (token == null || token.isEmpty()) {
			return null;
		}
		try {
		    Algorithm algorithm = Algorithm.HMAC256(secret());
		    JWTVerifier verifier = JWT.require(algorithm)
		        .withIssuer(ISSUSER)
		        .withAudience(AUDIENCE)
		        .build();
		    return verifier.verify(token);
		} catch (JWTVerificationException exception){
//			exception.printStackTrace();
		} catch (IllegalArgumentException exception) {
			// 空串/畸形 Authorization 头：auth0 可能抛 IllegalArgumentException，统一按无效处理
		}
		return null;
	}

	public Integer verifyTokenAndGetUserId(String token) {
		DecodedJWT jwt = verifyToken(token);
		if (jwt == null) {
			return 0;
		}
		Map<String, Claim> claims = jwt.getClaims();
		Claim claim = claims.get("userId");
		if (claim == null || claim.isNull()) {
			return 0;
		}
		return claim.asInt();
	}

	public  Date getAfterDate(Date date, int year, int month, int day, int hour, int minute, int second){
		if(date == null){
			date = new Date();
		}

		Calendar cal = new GregorianCalendar();

		cal.setTime(date);
		if(year != 0){
			cal.add(Calendar.YEAR, year);
		}
		if(month != 0){
			cal.add(Calendar.MONTH, month);
		}
		if(day != 0){
			cal.add(Calendar.DATE, day);
		}
		if(hour != 0){
			cal.add(Calendar.HOUR_OF_DAY, hour);
		}
		if(minute != 0){
			cal.add(Calendar.MINUTE, minute);
		}
		if(second != 0){
			cal.add(Calendar.SECOND, second);
		}
		return cal.getTime();
	}

}