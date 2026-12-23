# Auditoría de arquitectura, fase 2A.1

Fecha: 23 de diciembre de 2026. Estado auditado: commit `873ef0e` (fase 2A), con unas 15.900 líneas de
Python y 692 pruebas que pasan. Solo simulación; el modo real está bloqueado en código
(`LIVE_TRADING_ENABLED = False`).

La auditoría se hizo leyendo el código, sin modificar nada. La implementación de las prioridades P0 se
documenta en `docs/FASE-2A.1.md`.

## Resumen

La base de seguridad es sólida:
- límites de riesgo deterministas;
- ids de orden deterministas y ledger encadenado por hash;
- recuperación tras caídas;
- bloqueo del modo real.

Lo débil estaba alrededor de la estrategia:

1. **Backtesting:** no había un motor que generara operaciones a partir de barras históricas.
   `prop.py compare` necesitaba un archivo de operaciones que nadie podía producir. Tampoco había
   walk-forward ni control de la sobreoptimización.
2. **Circuit breaker sin alimentar:** se consultaba en todas las rutas, pero `record_error` solo se llamaba
   desde las pruebas. Nunca saltaba solo.
3. **Validación de señales incompleta:** `gate.py` no revisaba noticias, eventos macro, spread ni liquidez.
4. **Monitorización casi inexistente:** sin registro de errores, sin latido de procesos y sin auditoría
   diaria.
5. **Código duplicado que puede divergir:**
   - el cálculo del horario de verano de Nueva York estaba copiado 11 veces (`session.py` y otras 10
     skills);
   - había dos integraciones de Databento (`feeds.py` y `databento.py`);
   - dos modelos de empresa de fondeo (`profiles.py` y `firms.py`);
   - dos validadores de barras (`validate.py` y `dataquality.py`).
6. **Fallo encontrado al preparar P0:** `trader-broker/ticket.py` (`ledger_propose`) rechazaba también las
   **salidas** cuando el kill switch o el circuit breaker estaban activos. Las salidas deben poder pasar
   siempre.

## 1. Market Data

**Implementado**
- Procedencia obligatoria de cada dato (sintético, histórico, retrasado o tiempo real) con SHA-256.
- Los datos sintéticos nunca son evidencia.
- `validate.py` revisa:
  - precios y coherencia OHLC;
  - orden y rejilla temporal;
  - barras futuras;
  - tick, volumen y picos.
- `dataquality.py` revisa:
  - duplicados y secuencias;
  - horarios, festivos y retrasos;
  - vencimientos y roll;
  - clasificación de huecos.
- Timestamps en UTC (ns) y conversión a Nueva York con las reglas del horario de verano.
- Almacenamiento Parquet con manifiesto.
- Nunca se inventan precios: no hay ninguna función de relleno ni de interpolación.

**Incompleto**
- El spread solo existe como coste fijo en ticks.
- La zona horaria está duplicada 11 veces.
- Los datos rechazados se informan, pero no se aíslan.

**Falta**
- Cuarentena.
- Validador de spread, bid/ask y liquidez.
- Unificar los validadores.

**Evidencia**
- Código: `tradercore/data.py`, `validate.py`, `dataquality.py`, `datastore.py`, `session.py`,
  `holidays.py`.
- Pruebas: `test_core_data`, `test_core_session`, `test_phase11_data` (25), `test_phase2a_data` (32),
  `test_phase2a_models`.

**Prioridad:** P0 la cuarentena y el spread; P1 la unificación.
**Coste:** 0 USD. Los datos de Databento están pendientes de cotizar con `get_cost`.
**IA o Python:** Python.

## 2. Research

**Implementado**
- Noticias por ticker (Yahoo y 8-K de la SEC) etiquetadas por palabras clave, con una categoría «macro».
- ATR en `trader-exit`.
- Correlación solo a partir de datos verificables.
- Análisis de resultados empresariales.

**Incompleto**
- Las noticias están pensadas para acciones, no para índices.
- Las correlaciones están vacías hasta tener datos.

**Falta**
- Calendario macroeconómico (FOMC, CPI, NFP, PCE, PIB).
- Clasificación del régimen de mercado con reglas fijas.
- Volatilidad intradía por sesión.

**Evidencia**
- Código: `trader-news/news.py`, `trader-analyst/facts.py`, `tradercore/portfolio.py`,
  `trader-exit/exit.py`.
- Pruebas: `test_news` (17), `test_analyst` (13), `test_phase11_portfolio` (10).

**Prioridad:** P0 el calendario; P1 el régimen; P2 las correlaciones.
**Coste:** 0 USD; las fuentes oficiales son públicas y se cargan a mano.
**IA o Python:** Python, con reglas deterministas. La IA solo sería útil, de forma opcional, para resumir
titulares.

## 3. Strategy

**Implementado**
- ORB y ruptura de nivel, en largo y en corto en futuros. Solo dispara con la barra cerrada.
- Stops objetivos: mitad del rango, extremo opuesto, ticks, puntos, precio exacto o ATR.
- Objetivos en múltiplos de R, siempre en el tick.
- Ventana de entradas y cierre obligatorio (flat-by).
- Hash de las entradas para que el mismo plan salga igual.

**Incompleto**
- No hay una especificación de regla versionada: los parámetros están repartidos en argumentos de línea
  de comandos.
- La invalidación se limita a la expiración por hora.

**Falta**
- Un archivo de regla con hash (ORB v1) compartido por el backtest y la simulación.

**Evidencia**
- Código: `trader-entry/entry.py`, `trader-exit/exit.py`, `tradercore/exits.py`.
- Pruebas: `test_entry` (40), `test_exit` (14), `test_core_phase1`.

**Prioridad:** P0. **Coste:** 0 USD. **IA o Python:** Python.

## 4. Backtesting

**Implementado**
- `profilesim`, con el mismo cálculo de tamaño y los mismos límites que la ejecución simulada.
- Monte Carlo de 10.000 trayectorias con semilla fija.
- Una división fuera de muestra del 30 %.
- Costes incluidos.
- Muestra mínima de 100 operaciones y 40 días.

**Incompleto**
- Una sola división fuera de muestra, sin walk-forward.
- Costes provisionales.

**Falta**
- Motor de barras a operaciones sin look-ahead.
- Walk-forward y muestra final independiente.
- Registro de variantes, control de sobreoptimización y sensibilidad de parámetros.

**Evidencia**
- Código: `tradercore/profilesim.py`, `stats.py`, `execsim.py`, `trader-timemachine/timemachine.py`.
- Pruebas: `test_phase11_risk03`, `test_phase2a_models`, `test_timemachine` (47).

**Prioridad:** P0. **Coste:** 0 USD de código; los datos llegan en la fase 2B. **IA o Python:** Python.

## 5. Signal Validation

**Implementado:** `gate.py` tiene 13 criterios y una señal pasa solo si los cumple todos:
- sesión y ventana;
- datos válidos, con procedencia y frescos;
- plan y reward:risk neto;
- tamaño;
- kill switch, circuit breaker y órdenes congeladas;
- operaciones del día;
- cartera;
- duplicado.

Además, `trader-risk` repite todo con un precio de menos de 15 minutos.

**Falta**
- Bloqueo por eventos macro (`profiles.news_block` existía, pero `gate.py` no lo usaba).
- Spread máximo y liquidez mínima.
- Bloqueo en los días de roll y de vencimiento, y con datos rechazados.

**Evidencia**
- Código: `tradercore/gate.py`, `futcheck.py`, `trader-risk/check.py`.
- Pruebas: `test_core_phase1`, `test_risk` (43), `test_phase1_tools`.

**Prioridad:** P0. **Coste:** 0 USD. **IA o Python:** Python.

## 6. Risk Management

**Implementado**
- Kill switch.
- Límite conjunto como presupuesto (pérdida realizada más riesgo abierto y pendiente).
- Drawdown final de día, intradía o estático, con margen.
- Riesgo correlacionado sin compensaciones inventadas.
- Límites diario, semanal y de revisión; dos entradas por cuenta y día.
- Stop obligatorio que el tamaño nunca mueve; regla del 50 %; el riesgo no sube tras una pérdida.
- Límites de contratos; perfil C bloqueado como configuración activa; modo real bloqueado.

**Incompleto**
- El circuit breaker nunca recibe errores reales.
- Las reglas de las empresas de fondeo están pendientes de verificar.

**Falta**
- Conectar `record_error`.
- Bloquear entradas ante fallos críticos sin bloquear las salidas.
- Seguimiento de la regla de consistencia.

**Evidencia**
- Código: `tradercore/risk.py`, `propctx.py`, `portfolio.py`, `futcheck.py`, `safety.py`.
- Pruebas: `test_core_risk`, `test_phase11_risk`, `_conservative`, `_risk03`, `_portfolio`, `test_prop`,
  `test_phase1_stress`.

**Prioridad:** P0 conectar el breaker; P1 lo demás. **Coste:** 0 USD. **IA o Python:** Python; la IA nunca
toca el riesgo.

## 7. Paper Execution

**Implementado**
- `execsim`, determinista, con escenarios de deslizamiento, rechazo, ejecución parcial, falta de respuesta
  y salto a través del stop.
- `simrun`, la única ruta: solo ejecuta órdenes aprobadas y repite los límites antes de enviar.
- Ledger encadenado:
  - ids deterministas, para que un reintento no se convierta en una segunda orden;
  - una orden sin respuesta congela la cuenta.
- Diario de posiciones con salidas que solo reducen la posición.
- `recover`, `reconcile_ledger` y `cancel-lost`.

**Incompleto**
- La latencia no se modela.

**Falta**
- Latencia configurable.
- Órdenes limitadas con riesgo de no ejecutarse.
- Reconciliación automática al arrancar.

**Evidencia**
- Código: `tradercore/execsim.py`, `simrun.py`, `positions.py`, `safety.py`, `trader-broker/ticket.py`.
- Pruebas: `test_phase11_simflow`, `test_phase11_positions` (22), `test_core_safety`, `test_phase1_stress`
  (25), `test_broker`.

**Prioridad:** P1 (latencia y reconciliación al arrancar); P2 las órdenes limitadas. **Coste:** 0 USD.
**IA o Python:** Python.

## 8. Monitoring

**Implementado**
- Alertas de precio, stop, objetivo y flat-by.
- Ledger y diario con verificación del encadenado.
- `prop.py status`, `positions`, `ledger` y `close-day`.

**Falta**
- Registro de errores estructurado.
- Latido de procesos.
- Auditoría diaria que compruebe hashes, reconciliación, órdenes congeladas, límites, calidad de datos y
  modo real, con un resultado OK o FAIL.
- Avisos.

**Evidencia**
- Código: `trader-alerts/alerts.py`, `tradercore/safety.py`, `trader-prop/prop.py`.
- Pruebas: `test_alerts` (30), `test_phase11_audit` (16).

**Prioridad:** P0 la auditoría diaria y el registro; P1 el latido. **Coste:** 0 USD en el ordenador del
usuario; un servidor siempre encendido costaría lo que cobre el proveedor (no cotizado). **IA o Python:**
Python.

## Arquitectura propuesta: cuántos agentes

No hacen falta 96 agentes ni 8. Las ocho funciones son módulos Python deterministas encadenados en un solo
proceso:

```
datos → calidad/cuarentena → regla → validación de señal → riesgo → ejecución simulada → auditoría
```

Las skills que ya existen cubren la interacción con la persona. La IA queda fuera de la decisión de operar
(añadiría coste, latencia y falta de reproducibilidad). Solo se usaría para cosas opcionales: explicar
informes, resumir noticias y revisar código.

## Prioridades

**P0:** antes de cualquier resultado con datos reales.
1. Circuit breaker conectado y registro de errores.
2. Cuarentena.
3. Calendario macro y bloqueo de eventos, spread, liquidez, roll y datos rechazados.
4. Regla ORB v1 versionada.
5. Motor de barras a operaciones sin look-ahead.
6. Walk-forward, registro de variantes y sensibilidad.
7. Auditoría diaria OK o FAIL.

**P1:** fiabilidad y mantenimiento.

8. Una sola implementación de zona horaria, festivos y Databento; fusionar `profiles.py` con `firms.py`.
9. Régimen de mercado con reglas.
10. Latencia en `execsim` y reconciliación automática.
11. Latido y kill switch automático ante fallos de datos.

**P2:** cuando haya datos y una empresa elegida.

12. Correlaciones medidas, órdenes limitadas, regla de consistencia y resumen con IA (opcional).

Coste de todo P0, P1 y P2 en servicios: 0 USD. Lo único que cuesta dinero son los datos históricos (fase
2B, con presupuesto autorizado).
