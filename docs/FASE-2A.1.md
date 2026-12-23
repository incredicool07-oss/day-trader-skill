# Fase 2A.1: prioridades P0 (solo simulación)

Implementa las prioridades P0 de la auditoría (`docs/AUDITORIA-2A.1.md`). Todo sigue en simulación:
modo real bloqueado (`LIVE_TRADING_ENABLED = False`), perfil B activo (75 USD por operación, 150 USD diarios,
150 USD semanales, 2 entradas diarias por cuenta, conjunto 450 USD, revisión 400 USD), presupuesto adicional
0 USD, sin descargas, sin conexiones externas y sin servicios contratados. Los datos sintéticos de las pruebas
solo prueban el código: ningún resultado de esta fase es evidencia de rentabilidad.

## 1. Seguridad

| Qué | Dónde |
|---|---|
| Registro persistente de incidencias, encadenado por hash (`info`, `warning`, `error`, `critical`) | `tradercore/incidents.py`, `trader/state/incidents.jsonl` |
| `record_error` conectado: cada `error` alimenta el circuit breaker; un `critical` lo dispara al instante | `incidents.py`, `safety.CircuitBreaker.trip` |
| Errores operativos registrados: sin respuesta, rechazo, estado o ledger dañado, orden perdida tras el tiempo de espera, recuperación que reaplica fills, comprobación previa que cancela | `simrun.py`, `prop.py ledger --expire`, `trader-broker/ticket.py` |
| Con el breaker o el kill switch activos se bloquean las entradas; las salidas que reducen riesgo siguen disponibles (antes `ticket.py` también bloqueaba las salidas: corregido) | `ticket.py`, `futcheck.py` |
| Si el registro de incidencias falla, el breaker se dispara y el error original no se oculta | `incidents.safe_record` |
| Consulta y resolución: `prop.py incidents [--resolve N --reason R]` | `trader-prop/prop.py` |
| Rearme seguro: `prop.py breaker reset --reason R` solo con las cadenas íntegras, sin órdenes congeladas y con todas las incidencias de error resueltas | `tradercore/audit.breaker_reset` |

## 2. Datos

- Cuarentena: un archivo rechazado se copia byte a byte a `trader/data/_quarantine/<día>/`, con el motivo, el
  informe y una incidencia `warning`, que no dispara el breaker. Nunca se lee como dato. Lo hacen
  `data.py store`, `check --quarantine`, `quotes --quarantine` e `import-nt`.
- Validación de bid/ask y spread (`dataquality.check_quotes`, `data.py quotes`):
  - errores: libro cruzado, precio fuera del tick, tiempo hacia atrás;
  - avisos: libro bloqueado, cotización de un solo lado (nunca se rellena), tamaño cero, spread ancho;
  - resultado: el spread máximo por minuto.
- Liquidez (`dataquality.liquidity_check`): un minuto sin barra cuenta como volumen 0. Nunca se supone que hubo
  liquidez.
- Los umbrales (`MAX_SPREAD_TICKS = 2`, `MIN_VOLUME_PER_MINUTE = 50`) son decisiones internas configurables, no
  datos del mercado.
- NinjaTrader Desktop (`tradercore/ninjatrader.py`, `data.py import-nt`): lee archivos exportados, sin
  conectarse.
  - Formatos: barras `yyyyMMdd HHmmss;o;h;l;c;v` y ticks `yyyyMMdd HHmmss fffffff;last;bid;ask;vol`.
  - Hay que declarar la zona horaria (UTC, Nueva York o Chicago) y si la marca de la barra es el inicio o el
    final.
  - Una línea errónea rechaza el archivo entero.
  - Las barras construidas desde ticks solo existen en los minutos con operaciones.

## 3. Calendario económico

- `tradercore/econcal.py` y la plantilla `trader-prop/calendar/economic-calendar.template.json`. **La plantilla
  no contiene ninguna fecha**: no se inventa ninguna.
- Tipos y fuentes oficiales admitidas:

  | Tipo | Organismo | Dominio |
  |---|---|---|
  | `FOMC_RATE_DECISION`, `FOMC_MINUTES` | Reserva Federal | federalreserve.gov |
  | `CPI`, `NFP` | BLS | bls.gov |
  | `PCE`, `GDP` | BEA | bea.gov |

- Un evento `verified` exige `source_url` en el dominio del organismo y `verified_on`.
- Un evento `unverified` también bloquea, que es el lado seguro.
- La cobertura (`coverage`) declara que el usuario comprobó **todos** los eventos de esos tipos entre dos
  fechas. Sin cobertura verificada de la fecha, no hay entradas nuevas: un calendario vacío nunca significa
  "sin eventos".
- Las ventanas de bloqueo se configuran por tipo, en minutos antes y después del evento. Las de la plantilla
  son una propuesta que el usuario debe confirmar.
- El calendario se evalúa en la validación de señales de cada entrada (`tradercore/signals.py`) y de nuevo en
  el momento de la ejecución simulada (`simrun.entry_recheck`). Las salidas nunca se bloquean.

## 4. Estrategia ORB v1

- La especificación está en `trader-prop/strategies/orb-v1.json`. Su versión es el SHA-256 del contenido:
  cualquier cambio crea una variante nueva (`strategy.variant`).
- Rango de apertura: 09:30–09:44 ET, en barras de 1 minuto. Si falta un minuto, ese día no hay operación.
- Entrada:
  - la primera barra completa que cierra fuera del rango, con cierre entre 09:46 y 11:00;
  - un solo intento al día;
  - se ejecuta en la apertura de la barra siguiente.
- Invalidación:
  - anchura del rango fuera de 8–400 ticks;
  - falta la barra siguiente;
  - la barra siguiente abre dentro del rango;
  - ventana del calendario;
  - spread, liquidez o datos rechazados.
- Stop en el punto medio del rango; objetivo 2R, con redondeo conservador.
- Salida:
  - si una vela toca el stop y el objetivo, se cuenta como stop;
  - un gap a través del stop se ejecuta en la apertura;
  - si no, cierre de la posición a las 15:55.
- Un único motor (`tradercore/strategy.Engine`) sirve al backtest y a la ruta simulada. Las pruebas comprueban:
  - que la ruta, barra a barra, da exactamente lo mismo que el backtest;
  - que cambiar las barras futuras no altera ninguna decisión pasada (sin look-ahead).

## 5. Backtesting

- `tradercore/backtest.py` y `prop.py backtest`. Recorre las barras históricas, construye las operaciones y
  escribe el resultado en formato `tradercore.trades/1`, con la procedencia de los datos de entrada.
- Días saltados y nunca reparados:
  - datos rechazados por el control de calidad;
  - festivos y cierres anticipados (horario de CME sin verificar).
- Costes:
  - los precios de ejecución son los de referencia;
  - comisiones, tasas, spread y deslizamiento se cobran **una sola vez**, con el modelo de costes;
  - los gaps se ejecutan en la apertura.
- Muestras:
  - desarrollo: el primer 80 % de los días, con walk-forward anclado de 4 tramos;
  - muestra final independiente: el último 20 %, solo con `--holdout` y una sola vez por conjunto de datos.
    Repetirla exige `--reuse-holdout`, y el resultado queda marcado como NO INDEPENDIENTE.
- Control de sobreoptimización:
  - registro de variantes en `trader/state/variants.jsonl`;
  - número de variantes probadas sobre los mismos datos;
  - Sharpe deflactado (Bailey y López de Prado).
- Sensibilidad (`--vary param=v1,v2`): un parámetro cada vez. Se marca como frágil el resultado que cambia de
  signo o pierde más de la mitad.
- Monte Carlo (`--profile`): las operaciones pasan a `profilesim.compare`, con 10.000 trayectorias por defecto
  y los perfiles de riesgo.
- Sin `trader/calendar.json` con la cobertura de las fechas del backtest, el backtest se rechaza.

## 6. Monitorización

`tradercore/audit.py` y `prop.py audit`. La auditoría se ejecuta sola en cada `close-day`.

Comprueba:
- modo real desactivado;
- límites del perfil B;
- cadenas de hash del ledger, del diario de posiciones y de las incidencias;
- órdenes congeladas;
- reconciliación (en seco);
- posiciones abiertas al cierre;
- límites por cuenta (diario, semanal, entradas);
- kill switch y breaker;
- incidencias abiertas;
- cobertura del calendario para el siguiente día;
- archivos en cuarentena (informativo).

El resultado es OK o FAIL y se guarda en `trader/state/audits/<fecha>.json` con su SHA-256. Un FAIL queda
registrado como incidencia: `critical` si una cadena está rota y `warning` en los demás casos. La auditoría
nunca corrige nada por sí sola.

## 7. Condiciones obligatorias (verificadas por pruebas)

- Perfil B activo en `trader/accounts.json`, con 75/150/150/2 (`test_phase2a1_audit.Mandatory`).
- `LIVE_TRADING_ENABLED` es `False`.
- La plantilla del calendario no contiene fechas.
- Sin red: `test_phase0_repo` sigue prohibiendo urllib, socket y similares fuera de `databento.py`, y
  `databento.py` sigue bloqueado con presupuesto 0.
- No se ha eliminado ni debilitado ninguna prueba existente. Los datos de prueba compartidos (`_phase1.Root`)
  añaden:
  - un calendario de prueba, inventado, con cobertura y sin eventos;
  - los hechos de mercado de la señal;
  - la política explícita `cost_model` para los gráficos sin bid/ask.

  La política estricta por defecto se prueba aparte.

## Limitaciones documentadas

1. **Una cuenta congelada también bloquea las salidas.** Si hay una orden `submitted` o `unknown`, la posición
   real es desconocida y una salida podría duplicarse. Primero hay que reconciliar (`recover`, `cancel-lost`).
   Es intencionado.
2. **El formato de NinjaTrader no está verificado** contra la plataforma: es el que declara el usuario
   (`format_verified: false`).
3. **Los umbrales de spread y liquidez** (2 ticks, 50 contratos por minuto) son decisiones internas, no datos
   del mercado.
4. **El calendario está vacío.** Hasta que el usuario lo rellene desde las fuentes oficiales, no habrá entradas
   nuevas de futuros, ni en la ruta simulada ni en el backtest.
5. **Las señales de Yahoo no tienen bid/ask.** Con la política por defecto (`block`), la ruta simulada las
   rechaza. Para usarlas hay que elegir `cost_model` en `trader/config.json`, y cada orden avisará entonces de
   que el spread no se comprobó.
6. **La auditoría no consulta ningún bróker**: compara los registros locales entre sí.
7. **El Sharpe deflactado supone** trayectorias comparables y una distribución aproximadamente normal. Es
   orientativo.
8. **ORB v1 no tiene ningún resultado medido**: hacen falta datos históricos verificables (fase 2B).
