# infrastructure/sigrid/sigrid_factura_client.py
"""
Cliente Sigrid para facturas recibidas (`dcf`) y sus documentos.

Implementa dos puertos del dominio:
    - FacturaLookupPort       → buscar facturas por obra+CIF(+referencia)
    - FacturaDocumentoPort    → bajar los binarios asociados

Estrategia de búsqueda:
-----------------------
1) Para cada (codigo_obra, cif_proveedor) UNA SOLA query a `dcf` que
   devuelve TODAS las facturas de ese proveedor en esa obra.
2) Cachea esa lista en memoria.
3) Vuelca un CSV de diagnóstico con la lista (una vez por (obra, cif)).
4) Al pedir `buscar(obra, cif, num_factura)`:
     - Si `filtrar_por_referencia=True`: filtra localmente por
       `referencia_proveedor` (= dcf.entref), comparando contra
       `num_factura` con tolerancia (igualdad o sufijo).
     - Si `filtrar_por_referencia=False`: devuelve TODAS las facturas
       de la obra+cif (se descargarán todas).

Cadena de relaciones:

  CABECERA (db: ruesma)
    prv.cif → prv.ide = dcf.entide
    dcf.obride → obr.ide = con.ide  (filtrar por con.cod = código obra,
                                    con.emp = settings.sigrid.empresa)
    dcf.ide = con.ide → con.cod (nº interno), con.res (descripción)
    dcf.entref      → "referencia del proveedor" = nº de factura real

  DOCUMENTOS (db: ruesma)
    dcf.ide → rcg.con = dcf.ide → rcg.gra = ruesma.gra.ide

  DESCARGA (db: ruesma_rep)
    ruesma.gra.cod  ⇄  ruesma_rep.gra.cod  →  ruesma_rep.gra.ide
"""
from __future__ import annotations

import csv
import logging
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from domain.entities import DocumentoFactura, FacturaLocalizada, FacturaSolicitud
from domain.ports import FacturaDocumentoPort, FacturaLookupPort
from infrastructure.sigrid.sigrid_http_client import SigridHttpClient

_log = logging.getLogger(__name__)

# Carpeta donde se vuelcan los CSV de diagnóstico (una fila por factura).
_DEFAULT_DUMP_DIR = Path("output") / "diagnostico"


# -----------------------------------------------------------------------------
# Queries SQL (estilo pyodbc/ODBC con `?`)
# -----------------------------------------------------------------------------

# ---- ruesma -----------------------------------------------------------------

# Listar TODAS las facturas de un proveedor (CIF) en una obra concreta.
_SQL_LISTAR_FACTURAS_OBRA_CIF = """\
SELECT
    dcf.ide        AS factura_ide,
    con_dcf.cod    AS num_factura,
    con_dcf.res    AS descripcion_factura,
    con_dcf.emp    AS empresa,
    dcf.fecdoc     AS fecha_documento,
    con_dcf.fec    AS fecha_alta_factura,
    dcf.totbas     AS base_imponible,
    dcf.totiva     AS total_iva,
    dcf.tot        AS total_factura,
    dcf.entcif     AS cif_proveedor,
    dcf.entres     AS proveedor,
    dcf.entref     AS referencia_proveedor,
    con_obr.cod    AS codigo_obra,
    con_obr.res    AS nombre_obra
FROM dcf
JOIN con AS con_dcf ON dcf.ide    = con_dcf.ide
JOIN con AS con_obr ON dcf.obride = con_obr.ide
JOIN prv            ON dcf.entide = prv.ide
WHERE prv.cif     = ?
  AND con_obr.cod = ?
  AND con_dcf.emp = ?
ORDER BY dcf.fecdoc DESC, con_dcf.cod DESC
"""

# Listar gráficos asociados a la factura (sin traer el binario)
_SQL_LISTAR_RCG_GRA = """\
SELECT
    rcg.gra      AS gra_ruesma_ide,
    rcg.pos      AS rcg_pos,
    gra.cod      AS gra_cod,
    gra.nom      AS gra_nom,
    gra.nomori   AS gra_nomori
FROM rcg
JOIN gra ON rcg.gra = gra.ide
WHERE rcg.con = ?
ORDER BY rcg.pos
"""

# ---- ruesma_rep -------------------------------------------------------------

_SQL_REP_BY_COD_TEMPLATE = """\
SELECT
    gra.ide              AS gra_rep_ide,
    gra.cod              AS gra_cod,
    gra.nom              AS gra_nom,
    gra.nomori           AS gra_nomori,
    DATALENGTH(gra.ima)  AS ima_bytes
FROM gra
WHERE gra.cod IN ({placeholders})
"""

# Orden estable de columnas en el CSV de diagnóstico.
_CSV_COLUMNS = [
    "factura_ide",
    "num_factura",
    "descripcion_factura",
    "empresa",
    "fecha_documento",
    "fecha_alta_factura",
    "base_imponible",
    "total_iva",
    "total_factura",
    "cif_proveedor",
    "proveedor",
    "referencia_proveedor",
    "codigo_obra",
    "nombre_obra",
]


# =============================================================================
# Cliente
# =============================================================================
class SigridFacturaClient(FacturaLookupPort, FacturaDocumentoPort):
    """Implementa ambos puertos sobre el mismo `SigridHttpClient`.

    Parámetros relevantes:
      * filtrar_por_referencia (bool):
          - True  → `buscar()` filtra por `referencia_proveedor` (dcf.entref)
                    contra el `num_factura` recibido (modo normal).
          - False → `buscar()` devuelve TODAS las facturas de (obra, cif).
                    Se ignora el `num_factura` recibido del YAML.
      * dump_dir (Path | str | None):
          - Carpeta donde escribir el CSV de diagnóstico.
            Pasar None lo desactiva.
    """

    def __init__(
        self,
        http: SigridHttpClient,
        max_rows_facturas: int,
        max_rows_documentos: int,
        empresa: int,
        solo_pdf: bool,
        ignorar_blob_vacio: bool,
        filtrar_por_referencia: bool = True,
        dump_dir: Path | str | None = _DEFAULT_DUMP_DIR,
    ) -> None:
        self._http = http
        self._max_rows_facturas = max_rows_facturas
        self._max_rows_documentos = max_rows_documentos
        self._empresa = empresa
        self._solo_pdf = solo_pdf
        self._ignorar_blob_vacio = ignorar_blob_vacio
        self._filtrar_por_referencia = filtrar_por_referencia
        self._dump_dir: Path | None = Path(dump_dir) if dump_dir else None
        # Cache: clave normalizada (obra, cif) -> filas crudas devueltas por SQL
        self._cache_facturas: dict[tuple[str, str], list[dict[str, Any]]] = {}

        _log.info(
            "SigridFacturaClient: filtrar_por_referencia=%s | solo_pdf=%s "
            "| ignorar_blob_vacio=%s | dump_dir=%s",
            self._filtrar_por_referencia, self._solo_pdf,
            self._ignorar_blob_vacio,
            self._dump_dir if self._dump_dir else "(desactivado)",
        )

    # ------------------------------------------------- FacturaLookupPort
    def buscar(
        self,
        codigo_obra: str,
        cif_proveedor: str,
        num_factura: str,
    ) -> list[FacturaLocalizada]:
        """
        Devuelve las facturas que casan con (obra, cif, num_factura).

        Si `filtrar_por_referencia` está desactivado, devuelve TODAS las
        facturas de (obra, cif) ignorando `num_factura`.
        """
        obra_norm, cif_norm = self._clave(codigo_obra, cif_proveedor)
        num_buscar = (num_factura or "").strip()

        registros = self._obtener_facturas_obra_cif(obra_norm, cif_norm)
        if not registros:
            _log.info(
                "Sin facturas para (obra=%s, cif=%s). Buscado num=%r",
                obra_norm, cif_norm, num_buscar,
            )
            return []

        # Modo "descarga total" — sin filtrar por referencia.
        if not self._filtrar_por_referencia:
            _log.info(
                "filtrar_por_referencia=False → devolviendo %d factura(s) "
                "de (obra=%s, cif=%s) sin filtrar",
                len(registros), obra_norm, cif_norm,
            )
            placeholder = self._placeholder_solicitud(
                codigo_obra, cif_proveedor, num_factura,
            )
            return [self._mapear_factura(r, placeholder) for r in registros]

        # Modo normal: filtrar por referencia_proveedor (= dcf.entref).
        coincidencias = [
            r for r in registros
            if _coincide_num_factura(_o_str(r.get("referencia_proveedor")), num_buscar)
        ]

        if not coincidencias:
            disponibles = [
                f"{_o_str(r.get('referencia_proveedor'))}"
                f" (interno={_o_str(r.get('num_factura'))})"
                for r in registros
            ]
            _log.info(
                "No casa num=%r contra referencia_proveedor en (obra=%s, cif=%s). "
                "%d factura(s) disponibles: %s",
                num_buscar, obra_norm, cif_norm, len(disponibles),
                _resumen_lista(disponibles),
            )
            return []

        placeholder = self._placeholder_solicitud(
            codigo_obra, cif_proveedor, num_factura,
        )
        return [self._mapear_factura(r, placeholder) for r in coincidencias]

    # --------------------------------------------------- API de diagnóstico
    def listar_facturas_por_obra_cif(
        self,
        codigo_obra: str,
        cif_proveedor: str,
    ) -> list[dict[str, str]]:
        """
        Devuelve, por cada factura de ese proveedor en esa obra, un dict
        con `num_factura` (con.cod, interno) y `referencia_proveedor`
        (dcf.entref, que es lo que el proveedor escribe en su factura).
        """
        obra_norm, cif_norm = self._clave(codigo_obra, cif_proveedor)
        registros = self._obtener_facturas_obra_cif(obra_norm, cif_norm)
        return [
            {
                "num_factura": _o_str(r.get("num_factura")),
                "referencia_proveedor": _o_str(r.get("referencia_proveedor")),
            }
            for r in registros
        ]

    # --------------------------------------------- FacturaDocumentoPort
    def obtener_documentos(self, factura_ide: int) -> list[DocumentoFactura]:
        rcg_rows = self._http.consultar(
            sql=_SQL_LISTAR_RCG_GRA,
            parameters=[factura_ide],
            max_rows=self._max_rows_documentos,
            target_database=self._http.db_operativa,
        )
        if not rcg_rows:
            return []

        meta_ruesma_por_cod: dict[str, dict[str, Any]] = {}
        for r in rcg_rows:
            cod = _o_none(r.get("gra_cod"))
            if not cod:
                _log.info(
                    "rcg sin gra.cod (factura_ide=%s gra_ruesma_ide=%s). Se ignora.",
                    factura_ide, r.get("gra_ruesma_ide"),
                )
                continue
            if cod not in meta_ruesma_por_cod:
                meta_ruesma_por_cod[cod] = r

        if not meta_ruesma_por_cod:
            return []

        codigos = list(meta_ruesma_por_cod.keys())
        rep_rows = self._buscar_en_repositorio(codigos)
        if not rep_rows:
            _log.info(
                "Factura ide=%s: %d cod(es) en ruesma sin contraparte en ruesma_rep",
                factura_ide, len(codigos),
            )
            return []

        documentos: list[DocumentoFactura] = []
        for rep in rep_rows:
            gra_cod = _o_none(rep.get("gra_cod"))
            if not gra_cod or gra_cod not in meta_ruesma_por_cod:
                continue

            if self._ignorar_blob_vacio and (rep.get("ima_bytes") or 0) <= 0:
                _log.info(
                    "Factura ide=%s gra_cod=%s: blob vacío en ruesma_rep, se ignora",
                    factura_ide, gra_cod,
                )
                continue

            nombre_original = _o_none(rep.get("gra_nomori")) \
                or _o_none(meta_ruesma_por_cod[gra_cod].get("gra_nomori"))
            nombre = _o_none(rep.get("gra_nom")) \
                or _o_none(meta_ruesma_por_cod[gra_cod].get("gra_nom"))

            if self._solo_pdf and not _es_pdf_por_nombre(nombre_original or nombre):
                _log.info(
                    "Factura ide=%s gra_cod=%s nombre=%r no es PDF, se ignora",
                    factura_ide, gra_cod, nombre_original or nombre,
                )
                continue

            try:
                gra_rep_ide = int(rep["gra_rep_ide"])
            except (TypeError, ValueError):
                _log.warning("gra_rep_ide no convertible a int: %r", rep.get("gra_rep_ide"))
                continue

            try:
                blob, filename_hdr, content_type = self._http.descargar_documento(
                    table="gra",
                    id_column="ide",
                    id_value=gra_rep_ide,
                    blob_column="ima",
                    filename_columns=["nomori", "nom"],
                    target_database=self._http.db_repositorio,
                    disposition="attachment",
                )
            except Exception as exc:
                _log.warning(
                    "No se pudo descargar gra_rep_ide=%s (cod=%s factura_ide=%s): %s",
                    gra_rep_ide, gra_cod, factura_ide, exc,
                )
                raise

            if not blob:
                _log.info(
                    "gra_rep_ide=%s factura_ide=%s sin contenido binario, se ignora",
                    gra_rep_ide, factura_ide,
                )
                continue

            if not nombre_original and filename_hdr:
                nombre_original = filename_hdr

            documentos.append(
                DocumentoFactura(
                    factura_ide=factura_ide,
                    gra_ruesma_ide=int(meta_ruesma_por_cod[gra_cod]["gra_ruesma_ide"]),
                    gra_cod=gra_cod,
                    gra_rep_ide=gra_rep_ide,
                    nombre=nombre,
                    nombre_original=nombre_original,
                    tamano=len(blob),
                    contenido=blob,
                    content_type=content_type,
                )
            )
        return documentos

    # -------------------------------------------------- internals
    def _obtener_facturas_obra_cif(
        self,
        codigo_obra_norm: str,
        cif_norm: str,
    ) -> list[dict[str, Any]]:
        """Consulta cacheada: 1 query por (obra, cif)."""
        clave = (codigo_obra_norm, cif_norm)
        if clave in self._cache_facturas:
            return self._cache_facturas[clave]

        registros = self._http.consultar(
            sql=_SQL_LISTAR_FACTURAS_OBRA_CIF,
            parameters=[cif_norm, codigo_obra_norm, self._empresa],
            max_rows=self._max_rows_facturas,
            target_database=self._http.db_operativa,
        )
        refs = [_o_str(r.get("referencia_proveedor")) for r in registros]
        _log.info(
            "Facturas en Sigrid para (obra=%s, cif=%s): %d "
            "→ referencias_proveedor=%s",
            codigo_obra_norm, cif_norm, len(refs), _resumen_lista(refs),
        )
        self._cache_facturas[clave] = registros

        if self._dump_dir is not None:
            try:
                ruta = self._volcar_csv(codigo_obra_norm, cif_norm, registros)
                _log.info("CSV de diagnóstico: %s", ruta)
            except OSError as exc:
                _log.warning(
                    "No se pudo escribir el CSV de diagnóstico (obra=%s, cif=%s): %s",
                    codigo_obra_norm, cif_norm, exc,
                )

        return registros

    def _volcar_csv(
        self,
        codigo_obra_norm: str,
        cif_norm: str,
        registros: list[dict[str, Any]],
    ) -> Path:
        """Escribe el listado completo de facturas en un CSV legible."""
        assert self._dump_dir is not None
        self._dump_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        nombre = f"facturas_{_slug(codigo_obra_norm)}_{_slug(cif_norm)}_{ts}.csv"
        ruta = self._dump_dir / nombre

        with ruta.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=_CSV_COLUMNS,
                delimiter=";",
                extrasaction="ignore",
            )
            writer.writeheader()
            for r in registros:
                writer.writerow({col: _csv_value(r.get(col)) for col in _CSV_COLUMNS})
        return ruta

    def _buscar_en_repositorio(self, codigos: list[str]) -> list[dict[str, Any]]:
        if not codigos:
            return []
        codigos = list(dict.fromkeys(codigos))
        placeholders = ",".join(["?"] * len(codigos))
        sql = _SQL_REP_BY_COD_TEMPLATE.format(placeholders=placeholders)
        return self._http.consultar(
            sql=sql,
            parameters=codigos,
            max_rows=max(self._max_rows_documentos, len(codigos) * 2),
            target_database=self._http.db_repositorio,
        )

    @staticmethod
    def _clave(codigo_obra: str, cif: str) -> tuple[str, str]:
        return (
            (codigo_obra or "").strip(),
            (cif or "").strip().upper().replace(" ", ""),
        )

    @staticmethod
    def _placeholder_solicitud(
        codigo_obra: str, cif_proveedor: str, num_factura: str,
    ) -> FacturaSolicitud:
        return FacturaSolicitud(
            indice=-1,
            codigo_obra=codigo_obra,
            cif_proveedor=cif_proveedor,
            num_factura_original=num_factura,
            num_factura_buscar=num_factura,
        )

    # ------------------------------------------------------------ mapeos
    @staticmethod
    def _mapear_factura(
        registro: dict[str, Any],
        solicitud_origen: FacturaSolicitud,
    ) -> FacturaLocalizada:
        return FacturaLocalizada(
            factura_ide=int(registro["factura_ide"]),
            num_factura=str(registro.get("num_factura") or "").strip(),
            cif_proveedor=str(registro.get("cif_proveedor") or "").strip(),
            proveedor=_o_none(registro.get("proveedor")),
            fecha_factura=_entero_a_fecha(registro.get("fecha_documento"))
                          or _entero_a_fecha(registro.get("fecha_alta_factura")),
            base_imponible=_o_float(registro.get("base_imponible")),
            total=_o_float(registro.get("total_factura")),
            codigo_obra=str(registro.get("codigo_obra") or "").strip(),
            solicitud_origen=solicitud_origen,
        )


# =============================================================================
# Helpers
# =============================================================================

def _coincide_num_factura(referencia_sigrid: str, num_buscado: str) -> bool:
    """Comparación tolerante: igualdad exacta o por sufijo, sin caso/espacios."""
    a = (referencia_sigrid or "").strip().upper().replace(" ", "")
    b = (num_buscado or "").strip().upper().replace(" ", "")
    if not a or not b:
        return False
    if a == b:
        return True
    if a.endswith(b):
        return True
    if b.endswith(a):
        return True
    return False


def _resumen_lista(items: list[str], max_items: int = 20) -> str:
    if not items:
        return "[]"
    if len(items) <= max_items:
        return repr(items)
    return f"{items[:max_items]!r} (+{len(items) - max_items} más)"


def _slug(s: str) -> str:
    s = (s or "").strip() or "vacio"
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def _csv_value(valor: Any) -> Any:
    if valor is None:
        return ""
    if isinstance(valor, int) and 19000101 <= valor <= 99991231:
        f = _entero_a_fecha(valor)
        if f is not None:
            return f.isoformat()
    return valor


def _o_str(valor: Any) -> str:
    if valor is None:
        return ""
    return str(valor).strip()


def _o_none(valor: Any) -> str | None:
    if valor is None:
        return None
    s = str(valor).strip()
    return s or None


def _o_float(valor: Any) -> float | None:
    if valor is None or valor == "":
        return None
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def _entero_a_fecha(valor: Any) -> date | None:
    if valor is None:
        return None
    try:
        n = int(valor)
    except (TypeError, ValueError):
        return None
    if n <= 0:
        return None
    s = f"{n:08d}"
    if len(s) != 8:
        return None
    try:
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    except ValueError:
        return None


def _es_pdf_por_nombre(nombre: str | None) -> bool:
    if not nombre:
        return False
    return nombre.strip().lower().endswith(".pdf")
