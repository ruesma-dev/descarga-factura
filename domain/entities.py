# domain/entities.py
"""
Entidades del dominio.

El dominio NO conoce ni la fuente de entrada (YAML), ni HTTP, ni Sigrid:
sólo conceptos puros (facturas que se piden, facturas localizadas y
documentos descargados).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


@dataclass(frozen=True)
class FacturaSolicitud:
    """Una factura a localizar tal y como llega del archivo de entrada."""
    indice: int                       # posición 1-based en la lista de entrada
    codigo_obra: str                  # código de obra a aplicar para esta factura
    cif_proveedor: str
    num_factura_original: str
    num_factura_buscar: str           # tras recortar los N caracteres iniciales
    fecha_emision: date | None = None
    base_imponible: float | None = None
    extras: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FacturaLocalizada:
    """Una factura encontrada en Sigrid (BBDD operativa)."""
    factura_ide: int                  # con.ide del registro dcf en `ruesma`
    num_factura: str                  # con.cod
    cif_proveedor: str
    proveedor: str | None
    fecha_factura: date | None
    base_imponible: float | None
    total: float | None
    codigo_obra: str
    solicitud_origen: FacturaSolicitud


@dataclass(frozen=True)
class DocumentoFactura:
    """Un binario descargado desde el repositorio Sigrid (típicamente un PDF).

    Recordatorio del cruce:
        ruesma.rcg.con = factura_ide
        ruesma.rcg.gra = ruesma.gra.ide
        ruesma.gra.cod = ruesma_rep.gra.cod   <-- campo de cruce
        descarga: /api/documents/read sobre ruesma_rep.gra (id = gra_rep_ide)
    """
    factura_ide: int
    gra_ruesma_ide: int               # gra.ide en ruesma (extremo del rcg)
    gra_cod: str                      # campo de cruce entre ruesma y ruesma_rep
    gra_rep_ide: int                  # gra.ide en ruesma_rep (el que se descarga)
    nombre: str | None
    nombre_original: str | None
    tamano: int | None
    contenido: bytes
    content_type: str | None = None


@dataclass
class ResultadoEjecucion:
    """Estado consolidado al final del pipeline."""
    encontradas: list[FacturaLocalizada] = field(default_factory=list)
    no_encontradas: list[FacturaSolicitud] = field(default_factory=list)
    errores: list[tuple[FacturaSolicitud | None, str]] = field(default_factory=list)
    pdfs_guardados: list[tuple[FacturaLocalizada, DocumentoFactura, str]] = field(
        default_factory=list
    )

    def resumen_texto(self) -> str:
        return (
            f"Encontradas: {len(self.encontradas)} | "
            f"No encontradas: {len(self.no_encontradas)} | "
            f"Errores: {len(self.errores)} | "
            f"Documentos guardados: {len(self.pdfs_guardados)}"
        )
