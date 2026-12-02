FROM apache/airflow:2.10.4-python3.11

USER root

# Instalar OpenJDK 17 (requerido por Apache Spark 3.5.x) y utilidades mínimas
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        openjdk-17-jre-headless \
        curl \
        procps && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Configurar JAVA_HOME de forma portable (compatible con Windows/Linux amd64 y Mac Apple Silicon arm64)
RUN ln -s /usr/lib/jvm/java-17-openjdk-* /usr/lib/jvm/java-17
ENV JAVA_HOME=/usr/lib/jvm/java-17
ENV PATH="${JAVA_HOME}/bin:${PATH}"

# Descargar driver JDBC oficial de PostgreSQL para PySpark
RUN mkdir -p /opt/spark-jars && \
    curl -fsSL https://jdbc.postgresql.org/download/postgresql-42.7.4.jar \
        -o /opt/spark-jars/postgresql-42.7.4.jar && \
    chmod 644 /opt/spark-jars/postgresql-42.7.4.jar

# Preparar carpeta del volumen compartido con permisos para el usuario airflow (UID 50000)
RUN mkdir -p /data/medicitas && chown -R 50000:0 /data/medicitas

USER airflow

# Instalar PySpark 3.5.3, driver PostgreSQL para Python y pytest para pruebas automatizadas
RUN pip install --no-cache-dir \
    pyspark==3.5.3 \
    psycopg2-binary==2.9.10 \
    pytest==8.3.4

ENV SPARK_JARS_PATH=/opt/spark-jars/postgresql-42.7.4.jar
ENV PYTHONPATH=/opt/airflow/jobs
