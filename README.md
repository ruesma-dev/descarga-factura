# facturas-pdf-descarga

Microservicio que, a partir de un **YAML** con facturas (CIF de proveedor +
nº de factura + código de obra), las localiza en la BBDD operativa de
Sigrid (`ruesma`) y descarga sus PDFs desde la BBDD de repositorio
(`ruesma_rep`), todo a través de la Azure Function **`sigrid-api`**.

## Arquitectura

Hexagonal / Clean. Capas:

```
config/                 # settings.py + settings.yaml + .env
domain/                 # entidades + puertos (sin dependencias externas)
application/            # casos de uso + pipeline (orquestación)
infrastructure/         # adaptadores (YAML, Sigrid HTTP, sistema de archivos)
interface_adapters/     # composition root (factory)
input/                  # YAMLs de entrada (ejemplo incluido)
```

Patrones aplicados:

- **Hexagonal / puertos y adaptadores**: el dominio sólo conoce interfaces
  (`domain/ports.py`); las implementaciones viven en `infrastructure/`.
- **Pipeline**: 4 pasos secuenciales
  (`ReadInput → LookupFacturas → DownloadPdfs → WriteReport`).
- **Factory**: `interface_adapters/composition_root.py::crear_use_case`
  construye todo el grafo de dependencias en un único punto.
- **Best-effort**: errores por fila no bloquean el resto de la ejecución;
  quedan registrados en la hoja "Errores" del informe.

## Cadena de relaciones en Sigrid

Mismo patrón que el script `diagnose_sigrid_contrato_gra.py` pero aplicado
a facturas recibidas (`dcf` en lugar de `ctr`):

```
[ruesma]
  CABECERA
    prv.cif → prv.ide = dcf.entide
    dcf.obride → obr.ide = con.ide   (filtrar por con.cod = código obra,
                                     con.emp = empresa principal)
    dcf.ide = con.ide → con.cod (nº de factura)

  DOCUMENTOS (metadatos)
    dcf.ide → rcg.con = dcf.ide → rcg.gra = ruesma.gra.ide
    => recogemos `ruesma.gra.cod`  (id LÓGICO compartido entre BBDD)

[ruesma_rep]
  DESCARGA
    ruesma.gra.cod  ⇄  ruesma_rep.gra.cod  →  ruesma_rep.gra.ide
    POST /api/documents/read sobre ruesma_rep.gra (id_value = gra_rep_ide)
```

Optimización aplicada: el cruce N→M de `gra.cod` con `ruesma_rep` se hace
en **una sola query** con `WHERE cod IN (?, ?, …)`, no N queries.

## Endpoints de `sigrid-api` que consume

| Endpoint | DB destino | Para qué |
|---|---|---|
| `POST /api/sql/read` | `ruesma` | Localizar facturas y listar `gra` asociados |
| `POST /api/sql/read` | `ruesma_rep` | Cruzar `gra.cod` con `ruesma_rep.gra` |
| `POST /api/documents/read` | `ruesma_rep` | Descargar el binario `gra.ima` |

## Instalación

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows / PyCharm terminal
pip install -r requirements.txt
copy .env.example .env            # rellenar SIGRID_API_FUNCTION_KEY, etc.
```

## Configuración

Tres archivos:

1. **`.env`** – credenciales y URL (no se sube a git):

   ```
   SIGRID_API_BASE_URL=https://func-sigridapi-dev-huyke.azurewebsites.net
   SIGRID_API_FUNCTION_KEY=<clave>
   SIGRID_API_DATABASE=ruesma
   SIGRID_API_DATABASE_REP=ruesma_rep
   SIGRID_API_TIMEOUT_S=30
   LOG_LEVEL=INFO
   ```

2. **`config/settings.yaml`** – parámetros estables del microservicio:
   recorte de caracteres del nº factura, empresa (`con.emp`), filtro
   `solo_pdf`, jerarquía de salida, etc.

3. **`input/<nombre>.yaml`** – datos de la ejecución concreta. Editable a
   mano. Ejemplo:

   ```yaml
   codigo_obra: "0707"        # admite "707" → se zero-pad a "0707"

   facturas:
     - cif: "B12345678"
       num_factura: "240520F00100"
       fecha_emision: 2024-05-20    # opcional
       base_imponible: 1234.56      # opcional
     - cif: "B12345678"
       num_factura: "240520F00101"
     - cif: "B99999999"
       num_factura: "240603A0007"
       codigo_obra: "0708"          # override puntual por factura
   ```

## Uso

```bash
python main.py ./input/facturas_obra_0707.yaml
```

Salida:

- PDFs en `output/pdfs/{obra}/{cif}/{num_factura}/...`
- Informe en `output/informe.xlsx` con 4 hojas: **Encontradas**, **No
  encontradas**, **Errores** y **Documentos** (esta última incluye
  `gra_cod`, `gra_ruesma_ide`, `gra_rep_ide`, `content_type`, `es_pdf` y
  ruta del archivo guardado, para trazabilidad completa).

## Notas operativas

- El `con.emp = 1` se aplica a la query de localización de facturas para
  evitar resultados de empresas no principales. Si Ruesma usa otro
  identificador de empresa, cámbialo en `config/settings.yaml` →
  `sigrid.empresa`.
- El recorte de los `caracteres_a_eliminar` (por defecto 6) se hace por
  posición de carácter. Si la regla real exige otro patrón, se cambia en
  el lector YAML.
- Por defecto sólo se descargan los `gra` cuyo nombre termina en `.pdf` y
  con `DATALENGTH(ima) > 0`. Estos dos filtros son configurables en
  `config/settings.yaml` → `descarga.solo_pdf` y `descarga.ignorar_blob_vacio`.
- Si necesitas un PDF concreto del que ya conoces el `gra_rep_ide` para
  inspección puntual, mejor usa el script `diagnose_sigrid_contrato_gra.py`
  con `--download-ide`. Este microservicio está pensado para procesar
  lotes de facturas.
