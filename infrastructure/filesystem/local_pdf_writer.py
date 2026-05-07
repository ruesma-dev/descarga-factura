# infrastructure/filesystem/local_pdf_writer.py
"""
Persistencia local de los binarios descargados.

Estructura de salida (jerárquica, por defecto):
    {carpeta_pdfs}/{codigo_obra}/{cif_proveedor}/{num_factura}/{fichero}

Si `jerarquia_carpetas=False`, se guardan todos planos en `carpeta_pdfs/`
con nombres prefijados.

Reglas de nombre:
    - Se respeta `nombre_original` si existe (suele traer la extensión real).
    - Si no hay extensión y la API devolvió `Content-Type`, se elige una
      extensión coherente (.pdf, .jpg, .png, .tiff). Si nada cuadra, .bin.
    - Colisiones se resuelven añadiendo `__{gra_rep_ide}` al stem.
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

from config.settings import SalidaSettings
from domain.entities import DocumentoFactura, FacturaLocalizada
from domain.ports import PdfWriterPort

_log = logging.getLogger(__name__)

# caracteres no admitidos en nombres de archivo Windows + algún extra
_RE_INVALIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

_CONTENT_TYPE_EXT = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/tiff": ".tiff",
    "image/tif": ".tiff",
    "application/octet-stream": ".bin",
}


class LocalPdfWriter(PdfWriterPort):
    def __init__(self, salida: SalidaSettings) -> None:
        self._salida = salida

    def guardar(
        self,
        documento: DocumentoFactura,
        factura: FacturaLocalizada,
    ) -> Path:
        carpeta = self._construir_carpeta(factura)
        carpeta.mkdir(parents=True, exist_ok=True)

        nombre = self._construir_nombre(documento, factura)
        ruta = carpeta / nombre
        ruta = self._evitar_colision(ruta, documento)

        ruta.write_bytes(documento.contenido)
        _log.info(
            "Documento guardado: factura=%s gra_rep_ide=%d ct=%s -> %s (%d bytes)",
            factura.num_factura, documento.gra_rep_ide,
            documento.content_type, ruta, len(documento.contenido),
        )
        return ruta

    # ------------------------------------------------------------ privados
    def _construir_carpeta(self, factura: FacturaLocalizada) -> Path:
        if not self._salida.jerarquia_carpetas:
            return self._salida.carpeta_pdfs
        return (
            self._salida.carpeta_pdfs
            / _saneo(factura.codigo_obra or "obra_desconocida")
            / _saneo(factura.cif_proveedor or "cif_desconocido")
            / _saneo(factura.num_factura or f"factura_{factura.factura_ide}")
        )

    def _construir_nombre(
        self,
        documento: DocumentoFactura,
        factura: FacturaLocalizada,
    ) -> str:
        base = (
            documento.nombre_original
            or documento.nombre
            or f"doc_{documento.gra_rep_ide}"
        )
        base = _saneo(base)

        if "." not in base:
            ext = _ext_desde_content_type(documento.content_type) or ".bin"
            base = f"{base}{ext}"

        if self._salida.jerarquia_carpetas:
            return base

        prefijo = _saneo(
            f"{factura.codigo_obra}_{factura.cif_proveedor}_{factura.num_factura}"
        )
        return f"{prefijo}__{base}"

    @staticmethod
    def _evitar_colision(ruta: Path, documento: DocumentoFactura) -> Path:
        if not ruta.exists():
            return ruta
        nuevo = ruta.with_stem(f"{ruta.stem}__{documento.gra_rep_ide}")
        contador = 1
        while nuevo.exists():
            nuevo = ruta.with_stem(f"{ruta.stem}__{documento.gra_rep_ide}_{contador}")
            contador += 1
        return nuevo


def _saneo(texto: str) -> str:
    if not texto:
        return "_"
    limpio = _RE_INVALIDOS.sub("_", str(texto)).strip().strip(".")
    return limpio or "_"


def _ext_desde_content_type(content_type: str | None) -> str | None:
    if not content_type:
        return None
    ct = content_type.split(";", 1)[0].strip().lower()
    return _CONTENT_TYPE_EXT.get(ct)
