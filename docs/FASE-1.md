# Fase 1: integración de las 11 herramientas (completada el 10 de diciembre de 2026)

Solo simulación. Ningún bróker conectado, ninguna cuenta real, ningún servicio contratado.
Todos los gráficos usados en las pruebas son **sintéticos**: comprueban el software,
no demuestran ninguna rentabilidad.

## Qué se ha construido

### Módulos nuevos en `trader-core/tradercore/`

| Módulo | Para qué sirve |
| --- | --- |
| `instrument.py` | Un único modo de nombrar un activo: acción o futuro (siempre explícito, porque `ES` es también una acción), contrato del mes vigente, símbolo de datos (`MNQ=F`), grupo de correlación (`NDX`, `SPX`) y equivalencia en micros (1 ES = 10 MES). |
| `validate.py` | Validación de barras antes de cualquier señal: precios, máximo y mínimo, orden temporal, rejilla de 5 minutos, marcas de tiempo futuras, rejilla de ticks, volumen y barras anómalas (aviso a 10 veces el rango mediano, error a 25). |
| `exits.py` | Stop y objetivo en ticks exactos, para largos y cortos, con redondeo que nunca infravalora el riesgo; coste por contrato con comisión y deslizamiento; reward:risk bruto y neto. |
| `portfolio.py` | Exposición conjunta de las tres cuentas: riesgo combinado, riesgo correlacionado, micros por índice, límites y escenarios extremos (gaps a través del stop, flash crash, squeeze). |
| `gate.py` | Criterios objetivos de operar o no operar. GO solo si los 12 criterios pasan; cualquier dato ausente cuenta como fallo; hash de las entradas para repetir la decisión. |
| `propctx.py` | Las tres cuentas como un solo contexto: reglas, estado, interruptor de emergencia, cortacircuitos, libro de órdenes y reparto de contratos ajustado a los límites conjuntos. |
| `futcheck.py` | El control de riesgo de las órdenes de futuros, compartido por `trader-risk` y `trader-broker`. |

### Las 11 herramientas originales

| Herramienta | Cambio |
| --- | --- |
| `trader-scanner` | Nuevo `scan.py futures`: ruptura del rango de apertura en MNQ y MES (o NQ y ES), largo o corto, con validación previa de datos. |
| `trader-news` | `--asset future`: titulares y movimiento de `MNQ=F` / `MES=F`; no consulta la SEC para futuros. |
| `trader-entry` | `--asset future` y `--side sell` (cortos); validación de datos obligatoria en `check`, `watch` y `watchlist`; el fichero de entrada registra contrato, tipo de datos y hora. |
| `trader-exit` | Plan de futuros en ticks y dólares por contrato, para largos y cortos. |
| `trader-timemachine` | Lee planes de futuros (serie continua) y muestra el resultado por contrato antes y después de costes. |
| `trader-budget` | Tamaño por cuenta según el drawdown restante y recorte conjunto hasta cumplir los límites de cartera. |
| `trader-risk` | Rama de futuros con los 12 criterios, más contrato vigente, horquilla correcta y huella con activo y cuenta. |
| `trader-broker` | Ticket de SIMULACIÓN sin JSON de bróker; el "sí" registra la orden en el libro encadenado, que rechaza duplicados y cuentas congeladas. `result` se rechaza para futuros. |
| `trader-alerts` | `clock --asset future` (sesión CME); stop por encima del precio para cortos; cotización por la serie continua. |
| `trader-analyst`, `trader-pelosi` | Sin cambios: trabajan con informes de empresas y con declaraciones del Congreso, que no existen para un futuro de índice. |

`trader-prop` añade `stress` (escenarios extremos sobre las órdenes del día) y `ledger`
(libro de órdenes; `--expire N` marca como desconocida una orden enviada sin respuesta,
lo que congela su cuenta).

## Los 12 criterios de operar o no operar

1. Sesión CME abierta y negociable (no la pausa de 17:00 a 18:00, ni el fin de semana, ni un festivo sin horario verificado).
2. Dentro de la ventana de entradas de la configuración.
3. Datos validados sin errores.
4. Procedencia de los datos: en repetición (`replay`) histórico, diferido o tiempo real; en papel en vivo (`paper-live`) solo diferido o tiempo real. Los datos sintéticos se rechazan siempre.
5. Frescura: en papel en vivo, la señal debe tener menos de 300 segundos (configurable).
6. Plan con stop y objetivo.
7. Reward:risk **después de costes** igual o mayor que el mínimo.
8. Tamaño: la cuenta permite al menos 1 contrato y la orden no pide más de lo permitido.
9. Sin interruptor de emergencia, cortacircuitos ni órdenes sin respuesta en la cuenta.
10. Operaciones del día por debajo del máximo (cuenta el libro de órdenes).
11. Límites conjuntos de las tres cuentas.
12. Sin duplicados (identificador determinista en el libro y dentro del lote).

Además: contrato vigente (no el que vence tras el *roll*), precios en la rejilla de ticks,
horquilla en el lado correcto, contratos enteros y la marca `"simulation": true`.
Las salidas nunca se bloquean por límites del día, ventana ni sesión.

## Ejemplo verificable (datos sintéticos)

Corto MNQ el 8 de diciembre de 2026: rango de apertura 20.999,50 a 21.001,50; la barra de
las 9:45 cierra en 20.997,50, por debajo del mínimo.

- Stop en el lado opuesto del rango: 21.001,50 (16 ticks). Objetivo 2R: 20.989,50 (32 ticks).
- Por contrato: 16 ticks × 0,50 $ = 8,00 $ + deslizamiento 2 ticks (1,00 $) + comisión 1,00 $ = **10,00 $**.
- Reward:risk: 2,0 bruto; (16 − 2) / 10 = **1,40 después de costes**.
- Presupuesto por cuenta: 10 % del colchón (1.000 $) = 100 $ → 10 contratos, 100 $ en el stop.
- Conjunto: 3 × 100 $ = 300 $, justo en el límite combinado; 30 micros en NDX, justo en el límite.

## Límites conjuntos (`portfolio_limits` en `trader/accounts.json`)

Valores de ejemplo, ajustables: riesgo combinado 300 $, riesgo correlacionado 300 $,
30 micros por índice, 6 posiciones, 3 cuentas en el mismo índice. La correlación
NDX/SPX de 0,90 y la de 0,50 para pares desconocidos son **supuestos** declarados en
cada informe; `estimate_correlation()` permite sustituirlos por datos registrados.

## Pruebas

| Fichero | Pruebas | Qué cubre |
| --- | --- | --- |
| `test_core_phase1.py` | 34 | instrument, validate, exits, portfolio, gate, propctx, futcheck |
| `test_phase1_tools.py` | 21 | flujo completo entrada → salida → tamaño → riesgo → ticket; el criterio del plan (un corto de MES completo, de escáner a ticket); alertas, escáner, noticias, máquina del tiempo |
| `test_phase1_stress.py` | 25 | pausa, fin de semana, festivo, ventana, *roll*, datos sintéticos, rancios, picos, barras futuras, ticks fuera de rejilla, horquillas erróneas, tamaño excesivo, duplicados, límite diario, límites conjuntos, cuenta quebrada, límite diario de pérdida, interruptor, cortacircuitos, desconexión (orden desconocida que congela la cuenta), estado dañado, libro manipulado, bloqueo de fichero, falta de cuentas, lote mixto acciones/futuros, gaps a través del stop |

Total: **496 pruebas** (las 416 anteriores, intactas, más 80 nuevas), superadas con
Python 3.11, 3.12 y 3.13.

## Limitaciones pendientes

- No hay ejecución simulada ni seguimiento de posiciones abiertas: llegan en la fase 4.
  Hasta entonces el riesgo conjunto cuenta las órdenes del libro del día a su stop.
- `entry.evaluate()` valida los datos solo con `check_data=True`; los comandos lo
  activan siempre, pero una llamada directa a la función no.
- Correlaciones, costes y reglas de las cuentas son marcadores de posición, no los de una empresa real.
- Festivos: el horario de CME en festivos de EE. UU. no está verificado y esos días no se opera; el calendario cubre 2026 y 2027.
- Los datos de Yahoo (`ROOT=F`) son diferidos y de contrato continuo, no el mercado real; en este entorno no hay red, así que todas las pruebas usan datos sintéticos.
- El tamaño de acciones sigue con las reglas originales; los cortos de acciones exigen `"allow_short": true`.
- Ningún resultado de esta fase es evidencia de rentabilidad.
