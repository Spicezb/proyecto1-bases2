
import os

from flask_appbuilder.security.manager import AUTH_DB

SECRET_KEY = os.environ["SUPERSET_SECRET_KEY"]
SQLALCHEMY_DATABASE_URI = os.environ["SUPERSET_METADATA_URI"]

# Autenticación local mediante usuarios y contraseñas de Superset.
AUTH_TYPE = AUTH_DB
AUTH_USER_REGISTRATION = False

WTF_CSRF_ENABLED = True

# No permitir plantillas Jinja en consultas SQL.
FEATURE_FLAGS = {
    "ENABLE_TEMPLATE_PROCESSING": False,
    "DASHBOARD_RBAC": True,
    "ENABLE_VIEWERS": True,
    "ASSIGN_CREATOR_GROUPS_AS_VIEWERS": True,
}

# Evita que el servidor web intente consultar una base de datos OLTP.
PREVENT_UNSAFE_DB_CONNECTIONS = True
