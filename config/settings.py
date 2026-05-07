# config/settings.py
"""
Carga de configuración del microservicio.

- Las credenciales y URLs sensibles vienen del archivo `.env`.
- Los parámetros estables del microservicio vienen de `settings.yaml`.
- Los parámetros DE EJECUCIÓN (código de obra y lista de facturas) vienen
  del YAML de entrada que se pasa por línea de comandos a `main.py`.

La clase `Settings` agrupa lo de `.env` + `settings.yaml` en una estructura
tipada para que el resto de la aplicación nunca lea directamente del entorno
ni del YAML.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


# -----------------------------------------------------------------------------
# Dataclasses tipadas
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class SigridSettings:
    base_url: str
    function_key: str
    database: str           # operativa (ruesma)
    database_rep: str       # repositorio de documentos (ruesma_rep)
    timeout_seconds: int
    max_rows_facturas: int
    max_rows_documentos: int
    http_retries: int
    schema: str
    empresa: int            # con.emp


@dataclass(frozen=True)
class FiltroSettings:
    caracteres_a_eliminar: int
    zero_pad_obra_a_4: bool


@dataclass(frozen=True)
class DescargaSettings:
    solo_pdf: bool
    ignorar_blob_vacio: bool
    filtrar_por_referencia: bool   # FILTRAR_POR_REFERENCIA en .env


@dataclass(frozen=True)
class SalidaSettings:
    carpeta_pdfs: Path
    ruta_informe: Path
    jerarquia_carpetas: bool


@dataclass(frozen=True)
class Settings:
    sigrid: SigridSettings
    filtro: FiltroSettings
    descarga: DescargaSettings
    salida: SalidaSettings
    log_level: str = "INFO"
    extras: dict[str, Any] = field(default_factory=dict)


# -----------------------------------------------------------------------------
# Carga
# -----------------------------------------------------------------------------

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_YAML = _PROJECT_ROOT / "config" / "settings.yaml"
_DEFAULT_DOTENV = _PROJECT_ROOT / ".env"


def _require_env(var_name: str) -> str:
    value = os.getenv(var_name, "").strip()
    if not value:
        raise RuntimeError(
            f"Variable de entorno '{var_name}' no definida. "
            f"Revisa tu archivo .env (puedes copiarlo de .env.example)."
        )
    return value


def _env_or_default(var_name: str, default: str) -> str:
    return os.getenv(var_name, default).strip() or default


def _env_bool(var_name: str, default: bool) -> bool:
    """
    Lee un booleano de entorno con tolerancia a múltiples representaciones.

    Acepta como `True`:  1, true, yes, y, si, sí, on
    Acepta como `False`: 0, false, no, n, off
    Si la variable no existe o está vacía, devuelve `default`.
    Cualquier otro valor levanta ValueError para evitar silencios sutiles.
    """
    raw = os.getenv(var_name)
    if raw is None or raw.strip() == "":
        return default
    valor = raw.strip().lower()
    if valor in {"1", "true", "yes", "y", "si", "sí", "on"}:
        return True
    if valor in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(
        f"Variable de entorno '{var_name}' tiene valor no booleano: {raw!r}. "
        f"Usa true/false, 1/0, yes/no, on/off."
    )


def load_settings(
    yaml_path: Path | None = None,
    dotenv_path: Path | None = None,
) -> Settings:
    """Lee `.env` + `settings.yaml` y devuelve un `Settings` validado."""
    dotenv_file = dotenv_path or _DEFAULT_DOTENV
    if dotenv_file.exists():
        load_dotenv(dotenv_file, override=False)

    yaml_file = yaml_path or _DEFAULT_YAML
    if not yaml_file.exists():
        raise FileNotFoundError(
            f"No se encuentra el archivo de configuración: {yaml_file}"
        )
    with yaml_file.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}

    sigrid_raw = raw.get("sigrid", {})
    filtro_raw = raw.get("filtro", {})
    descarga_raw = raw.get("descarga", {})
    salida_raw = raw.get("salida", {})

    # Timeout: prioridad .env, fallback settings.yaml
    timeout_env = os.getenv("SIGRID_API_TIMEOUT_S")
    timeout_seconds = (
        int(float(timeout_env)) if timeout_env
        else int(sigrid_raw.get("timeout_seconds", 30))
    )

    sigrid = SigridSettings(
        base_url=_require_env("SIGRID_API_BASE_URL").rstrip("/"),
        function_key=_require_env("SIGRID_API_FUNCTION_KEY"),
        database=_env_or_default("SIGRID_API_DATABASE", "ruesma"),
        database_rep=_env_or_default("SIGRID_API_DATABASE_REP", "ruesma_rep"),
        timeout_seconds=timeout_seconds,
        max_rows_facturas=int(sigrid_raw.get("max_rows_facturas", 50)),
        max_rows_documentos=int(sigrid_raw.get("max_rows_documentos", 200)),
        http_retries=int(sigrid_raw.get("http_retries", 1)),
        schema=str(sigrid_raw.get("schema", "dbo")),
        empresa=int(sigrid_raw.get("empresa", 1)),
    )

    filtro = FiltroSettings(
        caracteres_a_eliminar=int(filtro_raw.get("caracteres_a_eliminar", 6)),
        zero_pad_obra_a_4=bool(filtro_raw.get("zero_pad_obra_a_4", True)),
    )

    descarga = DescargaSettings(
        solo_pdf=bool(descarga_raw.get("solo_pdf", True)),
        ignorar_blob_vacio=bool(descarga_raw.get("ignorar_blob_vacio", True)),
        # Flag exclusivo de .env. Por defecto True (modo "filtrar por nº").
        filtrar_por_referencia=_env_bool("FILTRAR_POR_REFERENCIA", default=True),
    )

    salida = SalidaSettings(
        carpeta_pdfs=Path(salida_raw.get("carpeta_pdfs", "./output/pdfs")).resolve(),
        ruta_informe=Path(salida_raw.get("ruta_informe", "./output/informe.xlsx")).resolve(),
        jerarquia_carpetas=bool(salida_raw.get("jerarquia_carpetas", True)),
    )

    return Settings(
        sigrid=sigrid,
        filtro=filtro,
        descarga=descarga,
        salida=salida,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )
