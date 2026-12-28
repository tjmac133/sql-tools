"""Database connector factory."""

from typing import Any, Dict

from app.connectors.base import BaseConnector
from app.connectors.db2_connector import DB2Connector
from app.connectors.doris_connector import DorisConnector
from app.connectors.mongo_connector import MongoConnector
from app.connectors.mssql_connector import MSSQLConnector
from app.connectors.mysql_connector import MySQLConnector
from app.connectors.oracle_connector import OracleConnector
from app.connectors.postgres_connector import PostgresConnector
from app.connectors.redis_connector import RedisConnector
from app.connectors.sqlite_connector import SQLiteConnector


def get_connector(conn_record: Dict[str, Any]) -> BaseConnector:
    db_type = conn_record["db_type"].lower()
    if db_type == "sqlite":
        return SQLiteConnector(conn_record)
    if db_type in ("mysql", "mariadb"):
        return MySQLConnector(conn_record)
    if db_type == "postgres":
        return PostgresConnector(conn_record)
    if db_type == "oracle":
        return OracleConnector(conn_record)
    if db_type == "mssql":
        return MSSQLConnector(conn_record)
    if db_type == "doris":
        return DorisConnector(conn_record)
    if db_type == "db2":
        return DB2Connector(conn_record)
    if db_type == "mongodb":
        return MongoConnector(conn_record)
    if db_type == "redis":
        return RedisConnector(conn_record)
    raise ValueError(f"暂不支持的数据库类型: {db_type}")
