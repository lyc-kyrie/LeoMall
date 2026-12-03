# Java 17 运行时：Spring Boot 3.4.x + java.version=17（class file 61），
# 旧镜像 openjdk:8-jre / temurin:8-jre 只认到 class 52，会 UnsupportedClassVersionError
FROM eclipse-temurin:17-jre-jammy
WORKDIR /app
ENV TZ=Asia/Shanghai JAVA_OPTS="-Xms512m -Xmx1g"
COPY leomall.jar leomall.jar
# sh -c 展开 JAVA_OPTS；"$@" 透传 compose command 里的 --xxx 启动参数
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -Djava.security.egd=file:/dev/./urandom -jar leomall.jar \"$@\"", "sh"]