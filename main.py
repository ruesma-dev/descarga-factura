# main.py
"""
Punto de entrada del microservicio `facturas-pdf-descarga`.
...
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from config.settings import load_settings
from interface_adapters.composition_root import (
    configurar_logging,
    crear_use_case,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Localiza facturas en Sigrid (vía Azure Function 'sigrid-api') "
            "a partir de un archivo YAML de entrada y descarga sus PDFs."
        )
    )
    parser.add_argument("input", nargs="?",
                        help="Ruta al YAML de entrada con las facturas a buscar.")
    parser.add_argument("--input", dest="input_flag",
                        help="Alternativa con flag a la ruta del YAML de entrada.")
    parser.add_argument("--debug", action="store_true",
                        help="Activa logging DEBUG y traza de peticiones HTTP.")
    return parser.parse_args()


def _activar_traza_http() -> None:
    """Hace visibles las peticiones que se envían a Sigrid."""
    # httpx (lo más habitual en proyectos modernos)
    logging.getLogger("httpx").setLevel(logging.DEBUG)
    logging.getLogger("httpcore").setLevel(logging.INFO)  # demasiado ruidoso en DEBUG

    # requests / urllib3 (por si se usa cualquiera de los dos)
    logging.getLogger("urllib3").setLevel(logging.DEBUG)
    try:
        from http.client import HTTPConnection
        HTTPConnection.debuglevel = 1
    except Exception:
        pass


def main() -> int:
    args = _parse_args()
    ruta_input_raw = args.input or args.input_flag
    if not ruta_input_raw:
        print(
            "Error: debes indicar la ruta al YAML de entrada.\n"
            "Ejemplo: python main.py ./input/facturas_obra_0707.yaml",
            file=sys.stderr,
        )
        return 2

    ruta_input = Path(ruta_input_raw).expanduser().resolve()
    if not ruta_input.exists():
        print(f"Error: no se encuentra el archivo {ruta_input}", file=sys.stderr)
        return 2

    settings = load_settings()

    # --- Logging ---------------------------------------------------------
    nivel = "DEBUG" if args.debug else settings.log_level
    configurar_logging(nivel)

    # Asegura un formato útil aunque configurar_logging() use otro
    logging.basicConfig(
        level=nivel,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        force=True,  # sobreescribe handlers previos
    )

    if args.debug:
        _activar_traza_http()
    # ---------------------------------------------------------------------

    log = logging.getLogger("main")
    log.info("Entrada:        %s", ruta_input)
    log.info("BBDD operativa: %s", settings.sigrid.database)
    log.info("BBDD repos.:    %s", settings.sigrid.database_rep)
    log.info("Empresa:        %d (con.emp)", settings.sigrid.empresa)
    log.info("Carpeta PDFs:   %s", settings.salida.carpeta_pdfs)
    log.info("Informe:        %s", settings.salida.ruta_informe)
    log.info("Recortar chars: %d (filtro.caracteres_a_eliminar)",
             settings.filtro.caracteres_a_eliminar)
    log.info("Solo PDF:       %s | Ignorar blob vacío: %s",
             settings.descarga.solo_pdf, settings.descarga.ignorar_blob_vacio)

    use_case, http_client = crear_use_case(settings=settings)
    try:
        resultado = use_case.ejecutar(ruta_input)
    finally:
        http_client.cerrar()

    log.info("Resumen final → %s", resultado.resumen_texto())
    print(resultado.resumen_texto())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())