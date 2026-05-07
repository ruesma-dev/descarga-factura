# application/pipeline/base.py
"""
Implementación mínima y reutilizable del patrón Pipeline.

Cada paso (`PipelineStep`) recibe un `PipelineContext` mutable, hace su
trabajo y opcionalmente acumula errores. El pipeline ejecuta los pasos
en orden; cada paso decide si los errores acumulados deben abortar la
ejecución (típicamente: errores fatales sí, errores por fila no).
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from domain.entities import (
    DocumentoFactura,
    FacturaLocalizada,
    FacturaSolicitud,
    ResultadoEjecucion,
)

_log = logging.getLogger(__name__)


@dataclass
class PipelineContext:
    """Estado compartido entre los pasos del pipeline."""
    ruta_entrada: Path
    solicitudes: list[FacturaSolicitud] = field(default_factory=list)
    localizadas: list[FacturaLocalizada] = field(default_factory=list)
    documentos_por_factura: dict[int, list[DocumentoFactura]] = field(default_factory=dict)
    resultado: ResultadoEjecucion = field(default_factory=ResultadoEjecucion)
    extras: dict[str, Any] = field(default_factory=dict)


class PipelineStep(ABC):
    """Paso individual del pipeline."""

    @property
    def nombre(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    def ejecutar(self, ctx: PipelineContext) -> None: ...


class Pipeline:
    """Orquesta la ejecución secuencial de pasos."""

    def __init__(self, pasos: list[PipelineStep]) -> None:
        if not pasos:
            raise ValueError("El pipeline necesita al menos un paso")
        self._pasos = pasos

    def ejecutar(self, ctx: PipelineContext) -> PipelineContext:
        _log.info("Inicio pipeline: %d pasos", len(self._pasos))
        for paso in self._pasos:
            _log.info("→ Paso: %s", paso.nombre)
            try:
                paso.ejecutar(ctx)
            except Exception as exc:  # pragma: no cover (defensivo)
                _log.exception("Paso '%s' falló de forma fatal: %s", paso.nombre, exc)
                ctx.resultado.errores.append(
                    (None, f"[{paso.nombre}] error fatal: {exc}")
                )
                raise
        _log.info("Fin pipeline. %s", ctx.resultado.resumen_texto())
        return ctx
