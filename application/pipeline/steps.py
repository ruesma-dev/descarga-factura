# application/pipeline/steps.py
"""
Pasos concretos del pipeline:

    1. ReadInputStep        - lee la entrada (YAML) y rellena ctx.solicitudes
    2. LookupFacturasStep   - busca cada solicitud en Sigrid usando su propio
                              `codigo_obra` (cada solicitud sabe su obra)
    3. DownloadPdfsStep     - lista los documentos de cada factura y los descarga
    4. WriteReportStep      - genera el informe Excel resumen

Los pasos son tolerantes a fallos a nivel de fila: anotan el error en
`ctx.resultado.errores` y continúan. Sólo abortan ante errores fatales
(p.ej. credenciales inválidas).
"""
from __future__ import annotations

import logging

from application.pipeline.base import PipelineContext, PipelineStep
from domain.ports import (
    FacturaDocumentoPort,
    FacturaInputReaderPort,
    FacturaLookupPort,
    PdfWriterPort,
    ReportWriterPort,
)

_log = logging.getLogger(__name__)


class ReadInputStep(PipelineStep):
    def __init__(self, reader: FacturaInputReaderPort) -> None:
        self._reader = reader

    def ejecutar(self, ctx: PipelineContext) -> None:
        solicitudes = self._reader.leer(ctx.ruta_entrada)
        ctx.solicitudes.extend(solicitudes)
        _log.info("Entrada leída: %d solicitudes de factura", len(solicitudes))


class LookupFacturasStep(PipelineStep):
    def __init__(self, lookup: FacturaLookupPort) -> None:
        self._lookup = lookup

    def ejecutar(self, ctx: PipelineContext) -> None:
        for solicitud in ctx.solicitudes:
            try:
                encontradas = self._lookup.buscar(
                    codigo_obra=solicitud.codigo_obra,
                    cif_proveedor=solicitud.cif_proveedor,
                    num_factura=solicitud.num_factura_buscar,
                )
            except Exception as exc:
                _log.warning(
                    "Error buscando factura idx=%d obra=%s cif=%s nº=%s: %s",
                    solicitud.indice,
                    solicitud.codigo_obra,
                    solicitud.cif_proveedor,
                    solicitud.num_factura_buscar,
                    exc,
                )
                ctx.resultado.errores.append(
                    (solicitud, f"lookup error: {exc}")
                )
                continue

            if not encontradas:
                ctx.resultado.no_encontradas.append(solicitud)
                continue

            # El cliente Sigrid no conoce la solicitud original (placeholder).
            # Aquí la reinyectamos para tener trazabilidad en el informe.
            for fl in encontradas:
                ctx.localizadas.append(
                    fl.__class__(
                        factura_ide=fl.factura_ide,
                        num_factura=fl.num_factura,
                        cif_proveedor=fl.cif_proveedor,
                        proveedor=fl.proveedor,
                        fecha_factura=fl.fecha_factura,
                        base_imponible=fl.base_imponible,
                        total=fl.total,
                        codigo_obra=fl.codigo_obra,
                        solicitud_origen=solicitud,
                    )
                )
                ctx.resultado.encontradas.append(ctx.localizadas[-1])

        _log.info(
            "Lookup terminado: %d encontradas, %d no encontradas, %d errores",
            len(ctx.resultado.encontradas),
            len(ctx.resultado.no_encontradas),
            len(ctx.resultado.errores),
        )


class DownloadPdfsStep(PipelineStep):
    def __init__(
        self,
        documento_client: FacturaDocumentoPort,
        pdf_writer: PdfWriterPort,
    ) -> None:
        self._docs = documento_client
        self._writer = pdf_writer

    def ejecutar(self, ctx: PipelineContext) -> None:
        for factura in ctx.localizadas:
            try:
                docs = self._docs.obtener_documentos(factura.factura_ide)
            except Exception as exc:
                _log.warning(
                    "Error obteniendo documentos de factura %s (ide=%d): %s",
                    factura.num_factura, factura.factura_ide, exc,
                )
                ctx.resultado.errores.append(
                    (factura.solicitud_origen,
                     f"documentos error: {exc}")
                )
                continue

            if not docs:
                _log.info(
                    "Factura %s (ide=%d) no tiene documentos asociados",
                    factura.num_factura, factura.factura_ide,
                )
                continue

            ctx.documentos_por_factura[factura.factura_ide] = docs

            for doc in docs:
                try:
                    ruta = self._writer.guardar(doc, factura)
                    ctx.resultado.pdfs_guardados.append((factura, doc, str(ruta)))
                except Exception as exc:
                    _log.warning(
                        "Error guardando documento gra_rep_ide=%d de factura %s: %s",
                        doc.gra_rep_ide, factura.num_factura, exc,
                    )
                    ctx.resultado.errores.append(
                        (factura.solicitud_origen,
                         f"guardar gra_rep_ide={doc.gra_rep_ide} error: {exc}")
                    )

        _log.info(
            "Descargas terminadas. Documentos guardados: %d",
            len(ctx.resultado.pdfs_guardados),
        )


class WriteReportStep(PipelineStep):
    def __init__(self, report_writer: ReportWriterPort) -> None:
        self._report_writer = report_writer

    def ejecutar(self, ctx: PipelineContext) -> None:
        ruta = self._report_writer.escribir(ctx.resultado)
        ctx.extras["informe_path"] = str(ruta)
        _log.info("Informe generado: %s", ruta)
