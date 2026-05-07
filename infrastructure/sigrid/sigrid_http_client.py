# infrastructure/sigrid/sigrid_http_client.py
"""
Cliente HTTP de bajo nivel para la Azure Function "sigrid-api".

Dos endpoints:

    POST /api/sql/read         -> JSON con columns/rows
    POST /api/documents/read   -> body binario + cabeceras
                                  X-Document-Filename / X-Document-Size
                                  Content-Type / Content-Disposition

Auth: cabecera `x-functions-key`.

Importante: tanto `consultar()` como `descargar_documento()` aceptan
`target_database` para poder atacar la BBDD operativa (ruesma) o la de
repositorio de documentos (ruesma_rep) sin tener que rehacer el cliente.

Errores HTTP (status >= 400) o `ok=false` en sql/read lanzan RuntimeError.
"""
from __future__ import annotations

import logging
import textwrap
from typing import Any

import httpx

from config.settings import SigridSettings

_log = logging.getLogger(__name__)


class SigridHttpClient:
    _ENDPOINT_SQL = "/api/sql/read"
    _ENDPOINT_DOC = "/api/documents/read"

    def __init__(self, settings: SigridSettings) -> None:
        self._settings = settings
        transport = httpx.HTTPTransport(retries=settings.http_retries)
        self._client = httpx.Client(
            timeout=httpx.Timeout(settings.timeout_seconds),
            transport=transport,
        )

    # --------------------------------------------------- alias para legibilidad
    @property
    def db_operativa(self) -> str:
        return self._settings.database

    @property
    def db_repositorio(self) -> str:
        return self._settings.database_rep

    # ============================================================ sql/read
    def consultar(
        self,
        sql: str,
        parameters: list[Any],
        max_rows: int,
        target_database: str | None = None,
    ) -> list[dict[str, Any]]:
        """Ejecuta una SELECT controlada y devuelve filas como list[dict]."""
        db = target_database or self._settings.database
        payload = {
            "database": db,
            "sql": sql,
            "parameters": parameters,
            "timeout_seconds": self._settings.timeout_seconds,
            "max_rows": max_rows,
        }
        url = f"{self._settings.base_url}{self._ENDPOINT_SQL}"

        # Log detallado: SQL completo + parámetros + max_rows.
        # Útil para copiar/pegar la consulta y reproducirla en SSMS.
        if _log.isEnabledFor(logging.DEBUG):
            sql_preview = textwrap.indent(sql.strip(), "    ")
            _log.debug(
                "POST %s\n"
                "    db=%s | max_rows=%s\n"
                "    --- SQL ---\n"
                "%s\n"
                "    --- PARAMS ---\n"
                "    %s",
                url, db, max_rows, sql_preview, parameters,
            )

        try:
            response = self._client.post(url, json=payload, headers=self._auth_headers())
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Error de red contra Sigrid API (sql/read): {exc}") from exc

        if response.status_code >= 400:
            raise RuntimeError(
                f"sql/read HTTP {response.status_code} db={db}: {response.text[:500]}"
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"sql/read: respuesta no es JSON válido: {response.text[:500]}"
            ) from exc

        if not body.get("ok", False):
            raise RuntimeError(
                f"sql/read ok=false (db={db}): {body.get('error', 'sin detalle')}"
            )

        columns: list[str] = body.get("columns", [])
        rows: list[list[Any]] = body.get("rows", [])
        result = [dict(zip(columns, row)) for row in rows]

        _log.debug("sql/read OK db=%s -> %d fila(s) | columnas=%s",
                   db, len(result), columns)
        return result

    # ====================================================== documents/read
    def descargar_documento(
        self,
        table: str,
        id_column: str,
        id_value: int | str,
        blob_column: str,
        filename_columns: list[str],
        target_database: str | None = None,
        schema: str | None = None,
        disposition: str = "attachment",
    ) -> tuple[bytes, str | None, str | None]:
        """
        Descarga un binario de una tabla/campo concretos.

        Devuelve (bytes, filename_sugerido, content_type).
        """
        db = target_database or self._settings.database_rep
        payload = {
            "database": db,
            "schema": schema or self._settings.schema,
            "table": table,
            "id_column": id_column,
            "id_value": id_value,
            "blob_column": blob_column,
            "filename_columns": filename_columns,
            "disposition": disposition,
        }
        url = f"{self._settings.base_url}{self._ENDPOINT_DOC}"

        _log.debug("POST %s | db=%s | %s.%s.%s=%s -> %s",
                   url, db, payload["schema"], table, id_column, id_value, blob_column)
        try:
            response = self._client.post(url, json=payload, headers=self._auth_headers())
        except httpx.HTTPError as exc:
            raise RuntimeError(
                f"Error de red contra Sigrid API (documents/read): {exc}"
            ) from exc

        if response.status_code >= 400:
            raise RuntimeError(
                f"documents/read HTTP {response.status_code} db={db}: {response.text[:300]}"
            )

        blob = response.content or b""
        filename = response.headers.get("X-Document-Filename")
        content_type = response.headers.get("Content-Type")
        _log.debug("documents/read OK db=%s id=%s -> %d bytes | filename=%r | ct=%s",
                   db, id_value, len(blob), filename, content_type)
        return blob, filename, content_type

    # ============================================================== utils
    def _auth_headers(self) -> dict[str, str]:
        return {
            "x-functions-key": self._settings.function_key,
            "Content-Type": "application/json",
        }

    def cerrar(self) -> None:
        self._client.close()

    def __enter__(self) -> "SigridHttpClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.cerrar()
