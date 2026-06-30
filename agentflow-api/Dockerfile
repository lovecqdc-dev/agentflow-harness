# AI-GENERATED-BEGIN
# Default to a China-accessible Docker Hub mirror; override this build arg for a private registry.
ARG DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library

FROM ${DOCKERHUB_LIBRARY_PREFIX}/maven:3.9.9-eclipse-temurin-17 AS build
WORKDIR /app
RUN mkdir -p /root/.m2
COPY docker/maven-settings.xml /root/.m2/settings.xml
COPY pom.xml .
COPY src ./src
RUN mvn -DskipTests package

FROM ${DOCKERHUB_LIBRARY_PREFIX}/eclipse-temurin:17-jre
WORKDIR /app
COPY --from=build /app/target/agentflow-api-0.1.0.jar app.jar
EXPOSE 8080
ENTRYPOINT ["java", "-jar", "app.jar"]
# AI-GENERATED-END
