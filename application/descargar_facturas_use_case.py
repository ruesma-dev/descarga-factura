# application/descargar_facturas_use_case.py
"""
Caso de uso de alto nivel: descarga de PDFs de facturas a partir del
archivo de entrada (YAML por defecto).
"""
from __future__ import annotations

from pathlib import Path

from application.pipeline.base import Pipeline, PipelineContext
from domain.entities import ResultadoEjecucion


class DescargarFacturasUseCase:
    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def ejecutar(self, ruta_entrada: Path) -> ResultadoEjecucion:
        ctx = PipelineContext(ruta_entrada=ruta_entrada)
        self._pipeline.ejecutar(ctx)
        return ctx.resultado
