# infrastructure/filesystem/local_report_writer.py
"""
Genera el informe final de la ejecución como un .xlsx con cuatro hojas:
    - Encontradas      : facturas localizadas en Sigrid
    - No encontradas   : solicitudes del input sin coincidencia
    - Errores          : detalle de cualquier fallo durante el proceso
    - Documentos       : un registro por documento descargado, con la
                         trazabilidad completa (gra_cod / gra_ruesma_ide /
                         gra_rep_ide / content_type / es_pdf / ruta).
"""
from __future__ import annotations

import logging
from pathlib import Path

from openpyxl import Workbook

from config.settings import SalidaSettings
from domain.entities import ResultadoEjecucion
from domain.ports import ReportWriterPort

_log = logging.getLogger(__name__)


class LocalReportWriter(ReportWriterPort):
    def __init__(self, salida: SalidaSettings) -> None:
        self._salida = salida

    def escribir(self, resultado: ResultadoEjecucion) -> Path:
        ruta = self._salida.ruta_informe
        ruta.parent.mkdir(parents=True, exist_ok=True)

        wb = Workbook()

        hoja_enc = wb.active
        hoja_enc.title = "Encontradas"
        self._volcar_encontradas(hoja_enc, resultado)

        hoja_no = wb.create_sheet("No encontradas")
        self._volcar_no_encontradas(hoja_no, resultado)

        hoja_err = wb.create_sheet("Errores")
        self._volcar_errores(hoja_err, resultado)

        hoja_doc = wb.create_sheet("Documentos")
        self._volcar_documentos(hoja_doc, resultado)

        wb.save(ruta)
        _log.info("Informe escrito en %s", ruta)
        return ruta

    # ------------------------------------------------------------ hojas
    @staticmethod
    def _volcar_encontradas(hoja, resultado: ResultadoEjecucion) -> None:
        hoja.append([
            "indice_input",
            "codigo_obra",
            "cif_proveedor",
            "proveedor",
            "num_factura_input",
            "num_factura_buscado",
            "num_factura_sigrid",
            "factura_ide",
            "fecha_factura",
            "base_imponible",
            "total",
        ])
        for fl in resultado.encontradas:
            sol = fl.solicitud_origen
            hoja.append([
                sol.indice,
                fl.codigo_obra,
                fl.cif_proveedor,
                fl.proveedor,
                sol.num_factura_original,
                sol.num_factura_buscar,
                fl.num_factura,
                fl.factura_ide,
                fl.fecha_factura.isoformat() if fl.fecha_factura else None,
                fl.base_imponible,
                fl.total,
            ])

    @staticmethod
    def _volcar_no_encontradas(hoja, resultado: ResultadoEjecucion) -> None:
        hoja.append([
            "indice_input",
            "codigo_obra",
            "cif_proveedor",
            "num_factura_input",
            "num_factura_buscado",
            "fecha_emision_input",
            "base_imponible_input",
        ])
        for sol in resultado.no_encontradas:
            hoja.append([
                sol.indice,
                sol.codigo_obra,
                sol.cif_proveedor,
                sol.num_factura_original,
                sol.num_factura_buscar,
                sol.fecha_emision.isoformat() if sol.fecha_emision else None,
                sol.base_imponible,
            ])

    @staticmethod
    def _volcar_errores(hoja, resultado: ResultadoEjecucion) -> None:
        hoja.append([
            "indice_input",
            "codigo_obra",
            "cif_proveedor",
            "num_factura",
            "mensaje_error",
        ])
        for sol, msg in resultado.errores:
            if sol is None:
                hoja.append([None, None, None, None, msg])
            else:
                hoja.append([
                    sol.indice,
                    sol.codigo_obra,
                    sol.cif_proveedor,
                    sol.num_factura_original,
                    msg,
                ])

    @staticmethod
    def _volcar_documentos(hoja, resultado: ResultadoEjecucion) -> None:
        hoja.append([
            "codigo_obra",
            "cif_proveedor",
            "num_factura",
            "factura_ide",
            "gra_ruesma_ide",
            "gra_cod",
            "gra_rep_ide",
            "nombre_original",
            "content_type",
            "es_pdf",
            "tamano_bytes",
            "ruta_archivo",
        ])
        for fl, doc, ruta in resultado.pdfs_guardados:
            ct = (doc.content_type or "").split(";", 1)[0].strip().lower()
            hoja.append([
                fl.codigo_obra,
                fl.cif_proveedor,
                fl.num_factura,
                fl.factura_ide,
                doc.gra_ruesma_ide,
                doc.gra_cod,
                doc.gra_rep_ide,
                doc.nombre_original,
                doc.content_type,
                ct == "application/pdf",
                doc.tamano,
                ruta,
            ])
