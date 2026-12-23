# Registro de cambios

Cambios de este fork respecto al repositorio original. Solo simulación.

## `cost_model` bloqueado en el simulador de órdenes (23 de diciembre de 2026)

- **Entradas.** `futcheck` rechaza toda entrada nueva si la configuración pide `market_checks_without_quotes:
  cost_model`. La comprobación de spread y liquidez se hace siempre con `block`.
- **Cierres.** Las órdenes que reducen riesgo no pasan por esta comprobación y siguen limitadas a reducir (sin
  superar la posición, sin aumentarla).
- **Resultados.** Los de `cost_model` se marcan como estimaciones (EXPLORATORY ESTIMATE) en la salida del
  backtest, en el archivo de trades y en `compare`.
- **Pruebas existentes.** Las 27 de la ruta que dependían de `cost_model` siguen ahí, con las mismas
  comprobaciones. El ayudante `_phase1.attach_quotes` añade a su plan los datos de cotización de la señal (spread
  de 1 tick y liquidez, inventados, los mismos que ya usaba `data_block`). La configuración de prueba ya no activa
  `cost_model`.
- **Pruebas nuevas.** `test_phase2b_route_policy` (6) comprueba:
  - entrada sin bid/ask bloqueada;
  - `cost_model` en la configuración bloquea aunque haya cotizaciones;
  - un cierre funciona con `cost_model` configurado;
  - un cierre no puede superar ni aumentar la posición;
  - un cierre no necesita cotizaciones;
  - la etiqueta de estimación llega hasta `compare`.

## Preparación del primer backtest (23 de diciembre de 2026)

- Calendario instalado en `trader/calendar.json` (local, fuera de Git). `prop.py calendar verify` lo comprueba
  completo.
- **Sin información futura**: el backtest usa `econcal.as_known`. Toda fecha u hora para la que una publicación
  estuvo programada sigue bloqueando aunque luego se moviera o se cancelara. Si la hora original no consta, se
  bloquea el día entero. Las cancelaciones de BLS ya no llevan una hora supuesta de 08:30: la página de fechas
  revisadas no la da.
- **ORB v2** (`trader-prop/strategies/orb-v2.json`): igual que ORB v1, pero sin operar los días de decisión de
  tipos del FOMC. ORB v1 no cambia (SHA-256 `c9e348314d47a90c…`).
- **`cost_model` solo exploratorio**: el resultado lleva la marca EXPLORATORY y la muestra final lo rechaza con
  datos reales. Cada backtest muestra los costes estimados (sin verificar) y los mismos trades con costes
  superiores. El registro de variantes anota la política de spread de cada ejecución.
- `docs/GUIA-NINJATRADER-PRINCIPIANTES.md`: guía paso a paso para Windows, con los 20 contratos por instrumento y
  sus fechas.
- Pruebas: `test_phase2b_prep_backtest` (16).

## Calendario: CPI y NFP desde BLS (23 de diciembre de 2026)

- `officialcal.bls_schedule` y `bls_revised` leen las páginas de BLS que el usuario guardó desde el navegador:
  el calendario anual de 2022 a 2026 y la página de fechas revisadas por los cierres de 2025 y 2026.
- Se exige que el día de la semana coincida con la fecha y que la página indique hora del Este.
- Las dos fuentes se contrastan: si se contradicen, la construcción da error.
- El calendario ya tiene CPI (59) y NFP (59), los 7 cambios de BLS y cobertura de los seis tipos del 1 de enero
  de 2022 al 9 de diciembre de 2026.
- Pruebas: 7 nuevas en `test_phase2b_prep_calendar`. Las del archivo construido se han actualizado a los nuevos
  datos.

## Preparación de la fase 2B (23 de diciembre de 2026)

- `docs/FASE-2B-PREPARACION.md`: calendario, guía de NinjaTrader para Windows, parámetros justificados y
  requisitos para el primer backtest real.
- Calendario:
  - `tradercore/officialcal.py` y `prop.py calendar build|status` construyen el calendario a partir de páginas
    oficiales guardadas, sin conectarse a la red;
  - `trader-prop/calendar/official-calendar-2022-2026.json` contiene FOMC (40 decisiones, 40 actas), PIB (58) y
    PCE (59) con su evidencia (SHA-256) y los aplazamientos de 2025;
  - CPI y NFP quedan pendientes porque bls.gov rechaza la lectura automatizada;
  - `econcal` admite la zona horaria, la evidencia y los cambios (aplazado, reprogramado o cancelado). Una
    cancelación solo deja de bloquear si está verificada.
- NinjaTrader:
  - formatos de la guía oficial de NinjaTrader 8: ticks con precio y volumen (al segundo o con fracción) y
    Tick Replay al segundo;
  - el tipo de dato Last, Bid o Ask se lee del nombre del archivo;
  - `import-nt --bid --ask` combina los archivos de bid y ask;
  - aviso si no se usa la convención de exportación (UTC, fin de barra).
- Backtest: `front_only` conserva solo el contrato principal de cada día; la información de spread de los
  archivos importados llega al motor.
- Pruebas: `test_phase2b_prep_calendar` (13) y `test_phase2b_prep_ninjatrader` (9).
- No se ha ejecutado el backtest definitivo ni se ha usado la muestra final.

## Fase 2A.1: prioridades P0 (23 de diciembre de 2026)

- `docs/AUDITORIA-2A.1.md`: la auditoría completa. `docs/FASE-2A.1.md`: lo implementado y sus limitaciones.
- Seguridad:
  - `tradercore/incidents.py`: registro de incidencias encadenado por hash, conectado al circuit breaker.
  - Los errores de `simrun`, `ticket.py` y `ledger --expire` quedan registrados.
  - Corregido: `ticket.py` bloqueaba las salidas con el breaker o el kill switch activos.
  - `prop.py incidents` y `prop.py breaker reset` (rearme seguro).
- Datos:
  - cuarentena en `datastore.py`;
  - `check_quotes`, `spread_check` y `liquidity_check`;
  - `tradercore/ninjatrader.py`;
  - nuevos subcomandos `data.py quotes` e `import-nt`.
- Calendario: `tradercore/econcal.py` y una plantilla vacía con fuentes Fed, BLS y BEA. `tradercore/signals.py`
  añade calendario, spread, liquidez y calidad a la validación de señales, que vuelve a mirar el calendario al
  ejecutar.
- Estrategia: `trader-prop/strategies/orb-v1.json` y `tradercore/strategy.py`, un único motor para el backtest
  y la ruta simulada.
- Backtest: `tradercore/backtest.py` y `prop.py backtest`, con walk-forward, muestra final, registro de
  variantes, Sharpe deflactado, sensibilidad y Monte Carlo.
- Monitorización: `tradercore/audit.py`. `prop.py audit` también se ejecuta en `close-day`.
- Pruebas nuevas: `test_phase2a1_safety` (19), `_data` (10), `_signals` (23), `_strategy` (15), `_backtest`
  (14) y `_audit` (15). Ninguna prueba existente se ha eliminado ni debilitado. Los auxiliares comunes añaden
  un calendario de prueba inventado y la política explícita para los gráficos sin bid/ask.

## Fase 2A: datos, calidad, experimentos, empresas y estadística (22 de diciembre de 2026)

- `tradercore/databento.py`: API oficial de Databento (GLBX.MDP3; ohlcv-1m, trades, mbp-1, mbp-10, mbo,
  definition, status, statistics), `metadata.get_cost`, presupuestos de 6/12/24/60 meses y bloqueo de
  gasto con presupuesto 0 USD. No se ha hecho ninguna llamada.
- `tradercore/datastore.py`: Parquet por día con manifiesto y SHA-256 (`pyarrow` opcional).
- `tradercore/dataquality.py` y `tradercore/holidays.py`: controles de calidad y clasificación de huecos
  (sin negociación frente a fallo de suministro); festivos NYSE por reglas.
- `trader-contracts/data.py`: `plan`, `estimate`, `condition`, `download` (rechazada), `check`, `store`.
- Perfil C (`risk-0.3pct-weekly300-compare.accounts.json`, solo comparación) y `experiments.json`. B sigue
  activo, con el semanal en 150 USD.
- `tradercore/firms.py` y siete perfiles de empresa en `trader-prop/profiles/firms/`, todos pendientes;
  `prop.py firms`.
- `tradercore/stats.py` y `profilesim`: esperanza, profit factor, Sharpe, Sortino, rachas, fuera de
  muestra, retiradas, coste de reposición, 10.000 trayectorias. `compare --firm`.
- Pruebas: `test_phase2a_data` (32) y `test_phase2a_models` (22). La prueba de red de la fase 0 admite
  solo `databento.py`.

## Fase 1.1, perfil del 0,3 % y comparación de perfiles (18 de diciembre de 2026)

- `trader-prop/profiles/risk-0.3pct-sim.accounts.json` (75 $ / 150 $ / 450 $ / 2 entradas), ahora en
  `trader/accounts.json`; el perfil de 25 $ se conserva.
- `trader-risk`: una orden cuyo stop no es el del plan se rechaza (el tamaño nunca mueve el stop).
- `tradercore/profilesim.py` y `prop.py compare`: backtest + Monte Carlo de perfiles, solo con datos
  históricos verificables y muestra suficiente.
- Pruebas: `test_phase11_risk03` (22); las de rutas del perfil de 25 $ comparten auxiliares (`RouteBase`).

## Fase 1.1, revisión: perfil conservador y cotejo de especificaciones (18 de diciembre de 2026)

- `risk.py`: límite semanal, parada de revisión, `daily_margin_pct`, máximo de entradas por cuenta.
- Ledger: guarda si la orden es entrada o salida (sin cambiar su id); las salidas no cuentan como operación
  ni como exposición.
- Límite conjunto como presupuesto (pérdida realizada + riesgo abierto y pendiente).
- `simulate` repite todos los límites antes de ejecutar y cancela si han cambiado.
- `prop.py review-done`; `contracts.py verify` coteja con los valores de referencia del usuario.
- `trader-prop/profiles/conservative-sim.accounts.json`, ahora también `trader/accounts.json`.
- Pruebas: `test_phase11_conservative` (22) y 2 más en `test_phase11_audit`.

## Fase 1.1: corrección, seguridad y fiabilidad (18 de diciembre de 2026)

Añadido:

- `trader-core/tradercore/`: `costs.py`, `positions.py`, `execsim.py`, `simrun.py`, `feeds.py`,
  `profiles.py`, `verification.py`.
- `trader-prop`: comandos `positions`, `mark`, `recover`, `cancel-lost`; `profiles/direct-funding.template.json`.
- `trader-broker`: comando `simulate` (solo futuros aprobados, sin bróker).
- `trader-contracts`: comando `verify`.
- Pruebas: `test_phase11_risk` (15), `test_phase11_positions` (22), `test_phase11_portfolio` (10),
  `test_phase11_simflow` (9), `test_phase11_data` (25), `test_phase11_audit` (14), y una en `test_entry`;
  auxiliar `tests/_policy.py`.
- `docs/FASE-1.1.md`.

Modificado:

- Validación de datos obligatoria en `trader-entry` (estados `incomplete-data` y `stale-data`),
  `trader-scanner` y `trader-timemachine`.
- `risk.py`: margen de seguridad, máximo del 50 % del colchón interno, contratos por operación,
  distancia mínima del stop, costes desglosados, P&L abierto marcado.
- `futcheck.py` / `propctx.py`: cierres reduce-only, posiciones abiertas en la exposición,
  pérdida diaria conjunta.
- `portfolio.py`: sin correlaciones inventadas; estimación solo con historia verificable.
- `trader-risk` / `trader-broker`: el modo real queda bloqueado en código; la aprobación repite el
  control de riesgo.
- Plantillas de cuentas: margen, límites, costes marcados como no verificados.
- `SKILL.md` de las herramientas afectadas y la línea de modo paper de la sección "Safety"
  (idéntica en todas las que la comparten).
- Pruebas antiguas con datos o supuestos inválidos corregidas, ninguna borrada (detalle y motivo en `docs/FASE-1.1.md`).

## Fase 1: integración (10 de diciembre de 2026)

Añadido:

- `trader-core/tradercore/`: `instrument.py`, `validate.py`, `exits.py`, `portfolio.py`,
  `gate.py`, `propctx.py`, `futcheck.py`.
- `trader-prop`: comandos `stress` y `ledger`.
- `trader-scanner`: comando `futures`.
- `portfolio_limits` en `trader-prop/accounts.example.json` y `trader/accounts.json`.
- Pruebas: `test_core_phase1` (34), `test_phase1_tools` (21), `test_phase1_stress` (25),
  con el auxiliar `tests/_phase1.py`.
- `docs/FASE-1.md`.

Modificado (todas sus pruebas originales siguen pasando):

- `trader-entry`: `--asset future`, cortos (`--side sell`), validación de datos,
  datos y hora en `entry.json`, textos del informe según el lado.
- `trader-exit`, `trader-timemachine`, `trader-budget`, `trader-risk`, `trader-broker`,
  `trader-alerts`, `trader-news`: ruta de futuros y cortos (detalle en `docs/FASE-1.md`).
- `trader-risk` y `trader-broker`: la huella de una orden de futuros incluye activo y cuenta
  (las de acciones no cambian). Un lote solo de futuros ya no exige presupuesto de acciones.
- `SKILL.md` de las nueve herramientas tocadas: sección "Futures and shorts (simulation)";
  las secciones "Safety" no cambian.
- Copias instaladas en `.claude/skills/`.

Sin cambios: `trader-analyst` y `trader-pelosi`.

## Fase 0: cimientos (8 de diciembre de 2026)

Añadido:

- `trader-core/tradercore/`: `contracts.py`, `session.py`, `data.py`, `safety.py`, `risk.py`.
- Skill `trader-contracts` (`SKILL.md`, `contracts.py`).
- Skill `trader-prop` (`SKILL.md`, `prop.py`, `accounts.example.json`).
- `trader/accounts.json`: tres cuentas simuladas de 50.000 $ (plantilla de fondeo directo).
- Copias instaladas en `.claude/skills/` de las tres carpetas nuevas.
- Pruebas: `test_core_contracts`, `test_core_session`, `test_core_data`,
  `test_core_safety`, `test_core_risk`, `test_prop`, `test_phase0_repo` (101 pruebas).
- `docs/FASE-0.md` (informe) y este registro.

Modificado:

- `tests/test_repo.py`: dos pruebas exigían que la raíz del repositorio fuera
  idéntica a la original y fallaban desde la instalación en `.claude/`. Ahora
  aceptan solo las extensiones enumeradas (`EXTENSION_SKILLS`, `EXTENSION_ROOT`);
  cualquier otra carpeta nueva sigue haciendo fallar la prueba. El resto de
  comprobaciones no cambia.
- `.gitignore`: se versiona también `trader/accounts.json`.
- `docs/PLAN-FUTUROS.md`: condiciones aprobadas y contenido de la fase 0.

Sin cambios: las 11 skills originales y sus 315 pruebas.

## Instalación (7 de diciembre de 2026)

- Las 11 skills copiadas en `.claude/skills/`.
- `trader/config.json` en modo paper; `.claude/settings.json` con órdenes bajo aprobación.
- `.gitignore` para resultados, estado y secretos.
- `docs/PLAN-FUTUROS.md`: plan de desarrollo.
