# infrastructure/input/yaml_factura_reader.py
"""
Lector de la entrada del microservicio en formato YAML.

Esquema esperado (ver `input/facturas_obra_0707.yaml`):

    codigo_obra: "0707"             # opcional, default a nivel global

    facturas:
      - cif: "B12345678"
        num_factura: "240520F00100"
        fecha_emision: 2024-05-20   # opcional
        base_imponible: 1234.56     # opcional
      - cif: "B99999999"
        num_factura: "240603A0007"
        codigo_obra: "0708"         # override puntual

Reglas:
    * `cif` se normaliza (uppercase + sin espacios).
    * `codigo_obra` se normaliza: si llega con 3 dígitos numéricos
      ('707') y `zero_pad_obra_a_4=True`, se zero-pad a 4 ('0707').
    * `num_factura` se recorta `caracteres_a_eliminar` por la izquierda
      antes de mandarlo a Sigrid.
    * Se aceptan alias por comodidad: `cif`/`cif_proveedor`/`nif`,
      `num_factura`/`num`/`numero_factura`/`nº`,
      `codigo_obra`/`obra`/`cod_obra`.
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml

from config.settings import FiltroSettings
from domain.entities import FacturaSolicitud
from domain.ports import FacturaInputReaderPort

_log = logging.getLogger(__name__)

_ALIAS_CIF = ("cif", "cif_proveedor", "nif", "nif_proveedor")
_ALIAS_NUM = ("num_factura", "num", "numero_factura", "n_factura", "nº")
_ALIAS_FECHA = ("fecha_emision", "fecha", "fecha_factura")
_ALIAS_BASE = ("base_imponible", "base", "importe_base")
_ALIAS_OBRA = ("codigo_obra", "obra", "cod_obra")


class YamlFacturaReader(FacturaInputReaderPort):
    def __init__(self, filtro_settings: FiltroSettings) -> None:
        self._filtro = filtro_settings

    # ----------------------------------------------------------------- API
    def leer(self, ruta: Path) -> list[FacturaSolicitud]:
        if not ruta.exists():
            raise FileNotFoundError(f"No se encuentra el archivo de entrada: {ruta}")

        with ruta.open("r", encoding="utf-8") as fh:
            try:
                raw = yaml.safe_load(fh) or {}
            except yaml.YAMLError as exc:
                raise ValueError(f"YAML inválido en {ruta}: {exc}") from exc

        if not isinstance(raw, dict):
            raise ValueError(
                f"El YAML de entrada {ruta} debe ser un objeto en su raíz "
                f"con claves 'codigo_obra' y 'facturas'."
            )

        codigo_obra_global_raw = self._extraer_alias(raw, _ALIAS_OBRA)
        codigo_obra_global = self._normalizar_obra(codigo_obra_global_raw)

        facturas_raw = raw.get("facturas")
        if not isinstance(facturas_raw, list) or not facturas_raw:
            raise ValueError(
                f"El YAML de entrada {ruta} debe contener una lista 'facturas' "
                f"con al menos un elemento."
            )

        recortar = self._filtro.caracteres_a_eliminar
        solicitudes: list[FacturaSolicitud] = []

        for indice, item in enumerate(facturas_raw, start=1):
            if not isinstance(item, dict):
                _log.warning(
                    "Elemento %d de 'facturas' no es un objeto. Se ignora.", indice,
                )
                continue

            cif = self._extraer_alias(item, _ALIAS_CIF)
            num = self._extraer_alias(item, _ALIAS_NUM)
            obra_item_raw = self._extraer_alias(item, _ALIAS_OBRA)
            obra_item = self._normalizar_obra(obra_item_raw) or codigo_obra_global

            if not cif or not num:
                _log.warning(
                    "Elemento %d incompleto (cif=%r, num_factura=%r). Se ignora.",
                    indice, cif, num,
                )
                continue
            if not obra_item:
                _log.warning(
                    "Elemento %d sin código de obra válido (ni global ni por factura). Se ignora.",
                    indice,
                )
                continue

            cif_norm = self._normalizar_cif(cif)
            num_norm = str(num).strip()

            num_buscar = num_norm[recortar:] if len(num_norm) > recortar else num_norm
            if not num_buscar:
                _log.warning(
                    "Elemento %d: nº factura '%s' demasiado corto para recortar %d caracteres.",
                    indice, num_norm, recortar,
                )
                continue

            solicitudes.append(
                FacturaSolicitud(
                    indice=indice,
                    codigo_obra=obra_item,
                    cif_proveedor=cif_norm,
                    num_factura_original=num_norm,
                    num_factura_buscar=num_buscar,
                    fecha_emision=_a_fecha(self._extraer_alias(item, _ALIAS_FECHA)),
                    base_imponible=_a_float(self._extraer_alias(item, _ALIAS_BASE)),
                )
            )

        if not solicitudes:
            raise ValueError(
                f"No se han podido construir solicitudes válidas a partir de {ruta}. "
                f"Revisa los avisos del log."
            )
        return solicitudes

    # --------------------------------------------------------- normalizadores
    def _normalizar_obra(self, raw: Any) -> str | None:
        if raw is None:
            return None
        c = str(raw).strip()
        if not c:
            return None
        if not self._filtro.zero_pad_obra_a_4:
            return c
        # zero-pad SOLO si parece numérico de 3 dígitos
        if c.isdigit() and len(c) == 3:
            return "0" + c
        return c

    @staticmethod
    def _normalizar_cif(raw: Any) -> str:
        return str(raw).strip().upper().replace(" ", "")

    @staticmethod
    def _extraer_alias(d: dict[str, Any], alias: tuple[str, ...]) -> Any:
        for k in alias:
            if k in d and d[k] is not None and d[k] != "":
                return d[k]
        return None


def _a_fecha(valor: Any) -> date | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    try:
        return datetime.fromisoformat(str(valor)).date()
    except (TypeError, ValueError):
        return None


def _a_float(valor: Any) -> float | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    try:
        return float(str(valor).replace(",", ".").replace(" ", ""))
    except (TypeError, ValueError):
        return None
