FROM neo4j:5.26.29-community@sha256:d9dd3dc7d1c78fa959191ff02dbdcbefadceaf83eee23428fb92a58cac8ad3fe
USER root
WORKDIR /app
COPY GuardParser.java /app/GuardParser.java
RUN javac -proc:none -cp '/var/lib/neo4j/lib/*' GuardParser.java
USER neo4j
EXPOSE 8091
ENTRYPOINT ["java", "-Xmx128m", "-cp", "/app:/var/lib/neo4j/lib/*", "GuardParser"]
