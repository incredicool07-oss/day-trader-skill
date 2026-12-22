# Fase 2A: infraestructura de datos, calidad, experimentos de riesgo, empresas y estadística

Fecha: 22 de diciembre de 2026. Solo simulación. Presupuesto autorizado: 0 USD.
No se ha descargado ningún dato ni se ha hecho ninguna llamada a Databento.
El modo real sigue desactivado (`LIVE_TRADING_ENABLED = False`).

## 1. Infraestructura de datos (Databento GLBX.MDP3)

Archivos: `trader-core/tradercore/databento.py`, `trader-core/tradercore/datastore.py`,
`trader-contracts/data.py`.

### Qué está verificado y cómo

Lo he comprobado leyendo el código fuente del cliente oficial de Databento (paquete
`databento` 0.93.0 de PyPI, `historical/api/metadata.py` y `timeseries.py`), no de memoria:

| Elemento | Valor |
|---|---|
| Pasarela | `https://hist.databento.com`, versión de API 0 |
| Consulta de coste | `POST /v0/metadata.get_cost`, campos `dataset, start, end, symbols, schema, stype_in, stype_out=instrument_id` |
| Autenticación | HTTP Basic: la clave como usuario y la contraseña vacía |
| Respuesta | un número JSON, el coste en USD |
| Calidad declarada por el proveedor | `GET /v0/metadata.get_dataset_condition` |
| Descarga | `POST /v0/timeseries.get_range`, que según el propio cliente «incurrirá en un coste» |

Falta confirmar en la primera llamada autorizada:
- la simbología: `MNQ.FUT` (todos los vencimientos) y `MNQ.v.0` (continuo por volumen);
- la codificación CSV de la descarga.

Ninguna llamada ha llegado a Databento: no hay clave y `hist.databento.com` no está permitido en este
entorno.

### Esquemas preparados

| Petición | Esquema |
|---|---|
| Barras de un minuto | `ohlcv-1m` |
| Datos tick a tick (cada operación) | `trades` |
| Bid y ask | `mbp-1` |
| Profundidad (Market by Price, 10 niveles) | `mbp-10` |
| Market by Order (cada orden, libro completo) | `mbo` |
| Definiciones: tick, multiplicador, vencimiento | `definition` |
| Estado de negociación: paradas | `status` |
| Estadísticas: liquidación, interés abierto | `statistics` |

### Presupuestos de 6, 12, 24 y 60 meses

`python3 trader-contracts/data.py plan` genera las consultas de `get_cost` sin enviar nada:

- cuatro periodos × siete esquemas;
- los periodos terminan el 22-12-2026 (exclusivo) y empiezan el 22-06-2026, el 22-12-2025, el 22-12-2024
  y el 22-12-2021;
- símbolos `MNQ.FUT, MES.FUT, NQ.FUT, ES.FUT`.

Todos los costes aparecen como **pendientes**. No he estimado ningún precio: el único dato válido es el que
devuelva `get_cost`. `data.py estimate` rellena la tabla cuando exista una clave y guarda el resultado en
`trader/data/budget.json`. Según Databento, las llamadas de metadatos no se facturan.

### Bloqueo de gasto

`DownloadGuard` rechaza cualquier descarga salvo que se cumplan las cuatro condiciones:
1. `trader/data/databento.json` tiene `downloads_enabled: true`;
2. el presupuesto `authorized_budget_usd` es mayor que 0;
3. hay un coste ya cotizado por `get_cost`;
4. ese coste cabe en lo que queda del presupuesto.

El presupuesto enviado es 0, así que **todas las descargas se rechazan antes de enviar nada**. Una prueba
comprueba que el transporte de red ni siquiera se llama. Además, la CLI no tiene ruta de descarga
conectada en la fase 2A.

### La clave

- Se lee solo de `DATABENTO_API_KEY` o la añade el proxy de red del entorno.
- No se imprime: el `repr` dice «set» y los errores sustituyen la clave por `***`.
- No se guarda: un archivo de configuración con una clave se rechaza.
- `databento.py` es el único módulo que puede usar la red. La prueba de la fase 0 exige que su único
  host sea `hist.databento.com` y que no contenga rutas de bróker.

### Almacenamiento en Parquet

Cada día va en un archivo: `trader/data/parquet/<dataset>/<esquema>/<símbolo>/<año>/<fecha>.parquet`.

- Junto a cada archivo hay un manifiesto con la procedencia y su SHA-256. Un archivo modificado se rechaza
  al leerlo, y un día ya guardado no se sobrescribe.
- Los precios se guardan como `decimal128(19, 9)`, la misma escala que usa Databento, sin redondeo.
- Solo se guardan datos históricos con fuente. Los sintéticos van a `_synthetic/`.
- Necesita el paquete opcional `pyarrow`. Sin él, el módulo da un error claro y las tres pruebas de
  Parquet se omiten.
- `trader/` no se sube a GitHub: los datos nunca entran en el repositorio.

## 2. Control de calidad

Archivos: `trader-core/tradercore/dataquality.py` y `trader-core/tradercore/holidays.py`.

| Control | Resultado |
|---|---|
| Duplicado idéntico | aviso; se ignora la copia |
| Duplicado con valores distintos | error |
| Hora que retrocede; barra que no empieza en minuto exacto | error |
| Barra imposible (máximo o mínimo incoherentes); precio fuera del tick | error |
| Barra en la parada diaria (17:00–18:00 ET) o en fin de semana | error |
| Festivo o cierre anticipado de la NYSE | aviso informativo: el horario CME no está verificado |
| Registro retrasado (`ts_recv` − `ts_event`) o fuente sin datos nuevos | aviso |
| Datos de un contrato después de su vencimiento | error |
| Roll de una serie continua | aviso con el salto de precio; nunca empalmar precios brutos en un backtest |
| Números de secuencia que retroceden | error |
| Huecos de secuencia | fallo del proveedor, solo si se tiene el canal completo |

Para cubrir 60 meses de festivos, `holidays.py` calcula los de la NYSE con sus reglas publicadas (Pascua,
traslados, Juneteenth desde 2022, el cierre del 9-1-2025). Una prueba exige que coincida con la tabla
manual de 2026 y 2027.

### Sin negociación frente a fallo de suministro

Databento solo publica una barra de un minuto cuando ha habido alguna operación. Por eso un minuto sin
barra no es un fallo por sí solo. Cada hueco se clasifica según la evidencia disponible, de la más fuerte a
la más débil:

1. `holiday_unverified`: festivo o cierre anticipado.
2. `feed_failure`: el proveedor marca el día como degradado o ausente, o hay un hueco de secuencia.
3. `trading_halt`: el esquema `status` muestra una parada de negociación.
4. `no_trades`: había cotizaciones (`mbp-1`) pero nadie negoció. Es un mercado tranquilo, no un fallo.
5. `feed_failure_suspected`: en horario regular, todos los instrumentos callan 3 minutos o más.
6. `unexplained`: no hay evidencia. **Nunca se da por «sin negociación».**

Veredicto:
- `rejected` si hay errores o fallos, probados o sospechados. Esos datos nunca son evidencia.
- `usable_with_warnings` si solo hay avisos o huecos sin explicar.
- `usable` en el resto de casos.

## 3. Comparación de riesgo (A, B, C)

| Perfil | Por operación | Semanal | Papel | Archivo |
|---|---|---|---|---|
| A | 25 USD | 150 USD | comparación | `conservative-sim.accounts.json` |
| B | 75 USD | 150 USD | **activo** (`trader/accounts.json`) | `risk-0.3pct-sim.accounts.json` |
| C | 75 USD | 300 USD | solo comparación | `risk-0.3pct-weekly300-compare.accounts.json` |

- C es idéntico a B salvo en el límite semanal; una prueba lo comprueba campo a campo.
- C lleva `"use": "comparison_only"`. `prop.py` y `propctx` (es decir, trader-budget y trader-risk) lo
  rechazan como configuración activa.
- El límite semanal activo sigue en 150 USD, y una prueba lo comprueba.
- Las tres variantes están descritas en `trader-prop/profiles/experiments.json`.

## 4. Empresas de fondeo

En `trader-prop/profiles/firms/` hay siete perfiles: LucidFlex, LucidDirect, Tradeify Growth, Tradeify
Lightning, Upcomers Futures, Apex Trader Funding y Topstep.

**Ninguna condición comercial está rellenada.** No he podido leer las páginas de las empresas desde este
entorno (sus dominios no están permitidos) y no he puesto nada de memoria. Cada perfil tiene 29 campos,
todos pendientes:
- tamaño y modelo de financiación;
- cuotas: evaluación, activación, mensual y reinicio;
- comisiones de micro y mini;
- objetivo de beneficio;
- drawdown: tipo, importe y nivel en que deja de moverse;
- límite diario;
- contratos máximos;
- regla de consistencia;
- días mínimos;
- noticias;
- reglas de retirada: días, días ganadores, colchón, reparto, máximo y frecuencia;
- si se permite la automatización;
- si se permite copiar operaciones entre cuentas propias;
- número máximo de cuentas por persona;
- plataformas.

Reglas del módulo `tradercore/firms.py`:
- Un valor sin la página de origen y la fecha de comprobación se rechaza.
- Filtros obligatorios:
  - que se permita la automatización;
  - que se permita replicar la misma señal en varias cuentas propias, porque este sistema usa tres;
  - que se permitan al menos tres cuentas por persona.
- Orden de prioridad, como se pidió:
  1. coste de abrir tres cuentas más las cuotas mensuales;
  2. número de restricciones;
  3. comisión de un micro.
- Solo se ordenan los planes con todos esos datos verificados. Hoy ninguno lo está, así que
  `prop.py firms` dice «No ranking».
- `to_rules` convierte un perfil verificado en reglas de cuenta. Las reglas de la empresa solo pueden
  endurecer los límites del usuario: por ejemplo, se queda con el menor de los dos límites diarios y
  nunca sube los 3 MNQ.

## 5. Validación estadística

Archivos: `trader-core/tradercore/stats.py` y la ampliación de `trader-core/tradercore/profilesim.py`.

`prop.py compare --trades F --profile A --profile B [--firm X.firm.json]` informa para cada perfil de lo
siguiente:

- **Esperanza neta por operación**, con costes. También tasa de acierto, ganancia media y pérdida media.
- **Profit factor**: ganancias brutas / |pérdidas brutas|.
- **Drawdown máximo**, en el backtest y en los percentiles del Monte Carlo.
- **Sharpe y Sortino** diarios, anualizados con √252 y tipo libre de riesgo 0. Son orientativos.
- **Rachas perdedoras**: la peor y la distribución completa.
- **Riesgo de ruina**: el porcentaje de trayectorias que llegan al nivel de liquidación.
- **Probabilidad de retirada**: el porcentaje de trayectorias en que, al cierre de algún día, se cumplen las
  condiciones de retirada de la empresa. **Necesita un perfil de empresa verificado**; si no, sale
  «pending».
- **Coste de reponer cuentas**: (evaluación + activación) × 3 × probabilidad de perder la cuenta. También
  necesita una empresa verificada.
- **Fuera de muestra**: se reserva cronológicamente el último 30 % de los días. Se avisa si la esperanza
  fuera de muestra es negativa.
- **Monte Carlo de 10.000 trayectorias** por defecto, con semilla fija para que sea repetible. Tarda unos
  60 s por perfil con un horizonte de 60 días.

**Las tres cuentas replicadas son una sola estrategia.** Pedir que se traten como independientes da error,
y perder una significa perder las tres.

**No hay resultados de rentabilidad.** Siguen rechazados los datos sintéticos, los que no tienen fuente y
las muestras de menos de 100 operaciones o 40 días. Las pruebas usan operaciones inventadas marcadas como
`SYNTHETIC`, y solo comprueban el software.

## Pruebas

- Las 638 pruebas anteriores siguen pasando.
- Hay 54 nuevas:
  - `tests/test_phase2a_data.py` (32): peticiones, coste, bloqueo de gasto, clave, decodificación,
    festivos y calidad;
  - `tests/test_phase2a_models.py` (22): Parquet, perfiles A/B/C, empresas y estadística.
- En total son 692. Pasan en Python 3.13 con `pyarrow` 27.0.0, y en 3.11 y 3.12 sin `pyarrow` (con las 3
  pruebas de Parquet omitidas).
- Única prueba anterior modificada: la de «sin red» de la fase 0. Ahora admite una excepción acotada para
  `databento.py`: un solo host, sin bróker y con una única llamada al bloqueo de gasto.

## Qué debe configurar el usuario a mano

1. **Cuenta de Databento** (gratuita para registrarse) y una clave de API.
   - Lo decides y lo haces tú; yo no he contratado nada.
2. **Permitir el host** `hist.databento.com` en la red del entorno: en claude.ai/code, Configuración del
   entorno, Red, hosts permitidos.
   - Alternativa: guardar la clave con el formulario seguro de credenciales del entorno, para host
     `hist.databento.com` y tipo *basic* (usuario = clave, contraseña vacía). Guardarla así permite también
     ese host.
   - Nunca pegues la clave en el chat ni en un archivo.
3. **Pedir la cotización**: `python3 trader-contracts/data.py estimate`. No consume créditos, pero
   necesita los dos puntos anteriores.
4. **Autorizar un presupuesto**, cuando quieras descargar.
   - Tú editas `trader/data/databento.json`: `authorized_budget_usd` y `downloads_enabled: true`.
   - La descarga en sí es trabajo de la fase 2B.
5. **Opcional:** `pip install pyarrow` para el almacenamiento Parquet.
6. **Empresas de fondeo**: rellenar los campos de `trader-prop/profiles/firms/*.firm.json` desde la web de
   cada empresa, o permitir sus dominios para que pueda leerlas. Cada valor necesita la página de origen y
   la fecha.
7. **CME**: siguen pendientes la verificación manual de las especificaciones, los horarios de festivos y
   las comisiones reales.
