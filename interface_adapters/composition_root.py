# interface_adapters/composition_root.py
"""
Composition Root.

Único lugar de la aplicación donde se construyen e inyectan las
implementaciones concretas. Las capas superiores (main, casos de uso,
pipeline) sólo conocen interfaces.

Aplica también un patrón factory: la función `crear_use_case` actúa como
fábrica del caso de uso completo (con todas sus dependencias resueltas).
"""
from __future__ import annotations

import logging

from application.descargar_facturas_use_case import DescargarFacturasUseCase
from application.pipeline.base import Pipeline
from application.pipeline.steps import (
    DownloadPdfsStep,
    LookupFacturasStep,
    ReadInputStep,
    WriteReportStep,
)
from config.settings import Settings, load_settings
from infrastructure.filesystem.local_pdf_writer import LocalPdfWriter
from infrastructure.filesystem.local_report_writer import LocalReportWriter
from infrastructure.input.yaml_factura_reader import YamlFacturaReader
from infrastructure.sigrid.sigrid_factura_client import SigridFacturaClient
from infrastructure.sigrid.sigrid_http_client import SigridHttpClient


# -----------------------------------------------------------------------------
# Logging
# -----------------------------------------------------------------------------
def configurar_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level, logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


# -----------------------------------------------------------------------------
# Factory del caso de uso
# -----------------------------------------------------------------------------
def crear_use_case(
    settings: Settings | None = None,
) -> tuple[DescargarFacturasUseCase, SigridHttpClient]:
    """
    Construye el caso de uso completo.

    Devuelve también el `SigridHttpClient` para que el llamador pueda
    cerrarlo al terminar (libera la conexión HTTP keep-alive).
    """
    settings = settings or load_settings()

    # Carpeta de diagnóstico (CSV con todas las facturas por obra+cif),
    # creada al lado del informe principal para mantener la salida agrupada.
    dump_dir = settings.salida.ruta_informe.parent / "diagnostico"

    # Adaptadores
    input_reader = YamlFacturaReader(filtro_settings=settings.filtro)
    sigrid_http = SigridHttpClient(settings.sigrid)
    sigrid_client = SigridFacturaClient(
        http=sigrid_http,
        max_rows_facturas=settings.sigrid.max_rows_facturas,
        max_rows_documentos=settings.sigrid.max_rows_documentos,
        empresa=settings.sigrid.empresa,
        solo_pdf=settings.descarga.solo_pdf,
        ignorar_blob_vacio=settings.descarga.ignorar_blob_vacio,
        filtrar_por_referencia=settings.descarga.filtrar_por_referencia,
        dump_dir=dump_dir,
    )
    pdf_writer = LocalPdfWriter(settings.salida)
    report_writer = LocalReportWriter(settings.salida)

    # Pipeline
    pasos = [
        ReadInputStep(input_reader),
        LookupFacturasStep(sigrid_client),
        DownloadPdfsStep(sigrid_client, pdf_writer),
        WriteReportStep(report_writer),
    ]
    pipeline = Pipeline(pasos)

    return DescargarFacturasUseCase(pipeline), sigrid_http
