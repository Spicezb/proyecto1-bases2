FROM apache/superset:4.1.1

USER root

RUN pip install --no-cache-dir --default-timeout=300 --retries=10 pyhive==0.7.0 psycopg2-binary thrift==0.16.0 thrift-sasl==0.4.3

COPY superset_config.py /app/pythonpath/superset_config.py
COPY bootstrap_superset.py /app/bootstrap_superset.py

USER superset