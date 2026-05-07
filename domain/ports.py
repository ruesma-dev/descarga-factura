# domain/ports.py
"""
Puertos (interfaces) del dominio.

Cualquier dependencia externa (lector de input, Sigrid, sistema de archivos)
se expresa como una clase abstracta aquí. La capa `infrastructure`
proporciona las implementaciones concretas.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from domain.entities import (
    DocumentoFactura,
    FacturaLocalizada,
    FacturaSolicitud,
    ResultadoEjecucion,
)


class FacturaInputReaderPort(ABC):
    """Lee la fuente de entrada y devuelve solicitudes de búsqueda."""

    @abstractmethod
    def leer(self, ruta: Path) -> list[FacturaSolicitud]: ...


class FacturaLookupPort(ABC):
    """Busca facturas en Sigrid filtrando por obra + CIF + nº factura."""

    @abstractmethod
    def buscar(
        self,
        codigo_obra: str,
        cif_proveedor: str,
        num_factura: str,
    ) -> list[FacturaLocalizada]: ...


class FacturaDocumentoPort(ABC):
    """Recupera los documentos (PDFs y otros) asociados a una factura."""

    @abstractmethod
    def obtener_documentos(self, factura_ide: int) -> list[DocumentoFactura]: ...


class PdfWriterPort(ABC):
    """Persiste un documento descargado en disco y devuelve la ruta final."""

    @abstractmethod
    def guardar(
        self,
        documento: DocumentoFactura,
        factura: FacturaLocalizada,
    ) -> Path: ...


class ReportWriterPort(ABC):
    """Escribe el informe final con el resultado de la ejecución."""

    @abstractmethod
    def escribir(self, resultado: ResultadoEjecucion) -> Path: ...
