# Plan de desarrollo: day-trader-skill para futuros y acciones de EE. UU.

Estado: propuesta. Todo el trabajo descrito se hace **en simulación**, sin contratar
servicios ni conectar cuentas reales. Las 11 skills instaladas se conservan: se
amplían, no se sustituyen, y sus 315 tests deben seguir pasando en cada fase.

Software educativo. No es asesoramiento financiero ni fiscal.

---

## 0. Condiciones aprobadas (8 de diciembre de 2026)

Estas condiciones prevalecen sobre cualquier otra parte del plan:

1. **Fondeo directo primero.** El objetivo principal son cuentas de fondeo directo,
   sin evaluación, siempre que sus condiciones lo permitan. La evaluación queda
   como alternativa. Las reglas de cada firma se codifican tal como las publique,
   y el sistema compara modelos con los mismos números.
2. **Tres cuentas simuladas independientes de 50.000 $**, cada una con su estado,
   sus límites y su registro. Nada se comparte entre ellas salvo que se pida.
3. **Riesgo sobre el drawdown permitido**, no solo sobre el capital nominal. El
   tamaño de cada operación sale del margen que queda hasta el nivel de
   liquidación (y del límite diario, si existe). El porcentaje sobre 50.000 $ se
   muestra solo como referencia.
4. **Prioridad MNQ y MES** en futuros, sin abandonar las acciones de EE. UU.
5. **Cálculos deterministas y verificables** en todas las decisiones de riesgo:
   aritmética decimal exacta, redondeo explícito, sin azar ni reloj implícito, y
   cada decisión acompañada de su desglose para poder repetirla a mano.
6. **Procedencia de los datos siempre visible**: sintéticos, históricos, con
   retraso o en tiempo real. Cada conjunto de datos lleva su etiqueta.
7. **Los datos sintéticos nunca cuentan como prueba de rentabilidad.** El código
   se niega a usarlos para esa finalidad.
8. **Protección ante errores, desconexiones y órdenes duplicadas**: escrituras
   atómicas, bloqueo de ficheros, identificador único por orden, estado
   "desconocido" tras una desconexión que bloquea nuevas órdenes hasta conciliar,
   datos caducados rechazados, cortacircuitos y parada de emergencia.
9. **Las 315 pruebas existentes se mantienen** y cada componente nuevo trae sus
   propias pruebas.
10. **Cada fase completada se documenta y se guarda en GitHub**, sin credenciales
    ni datos personales.
11. Solo simulación. No se contrata nada ni se conectan cuentas reales.

---

## 1. El objetivo, en números

**Meta:** 1.000 € netos al mes con hasta tres cuentas de fondeo de 50.000 $.

| Concepto | Estimación (a confirmar con la firma elegida) |
| --- | --- |
| 1.000 € en dólares | ≈ 1.100–1.200 $, según el tipo de cambio |
| Reparto de beneficios habitual en firmas de fondeo | 80–90 % para el trader |
| Costes recurrentes | evaluaciones, activación, cuotas mensuales, datos, reinicios |
| Impuestos en España | dependen de cómo se califiquen los pagos: consultar a un asesor |

Ejemplo ilustrativo, con supuestos que hay que sustituir por los reales:
si "neto" significa después de impuestos (supuesto 30 %), del reparto (90 %) y de
unos 150 $/mes de costes, el beneficio bruto necesario ronda los **2.000 $/mes**
entre las tres cuentas, unos **670 $ por cuenta y mes**, o unos **33 $ por día
de mercado**.

Lo que de verdad importa no es el 1,3 % sobre 50.000 $, sino la relación con el
**drawdown máximo permitido** (en cuentas de 50.000 $ suele rondar los 2.000–2.500 $,
a menudo "trailing"). Ganar 670 $ al mes con un margen de pérdida de unos 2.000 $
exige una estrategia con ventaja estadística probada y un control del riesgo
muy estricto. Por eso el plan mide, antes de pagar nada, la **probabilidad de
superar la evaluación y de mantener la cuenta**.

Advertencias que el sistema tendrá en cuenta:

- **Tres cuentas con las mismas operaciones no diversifican**: es una sola
  estrategia multiplicada por tres. Un mal día afecta a las tres a la vez.
- La mayoría de quienes compran evaluaciones no las superan o pierden la cuenta
  fondeada. El sistema debe demostrar ventaja en simulación antes de ese gasto.
- En muchas firmas, la cuenta "fondeada" también es simulada; los cobros
  dependen de sus reglas (consistencia, días mínimos, límites de retirada).
- Las reglas sobre copiar operaciones entre cuentas, automatizar y operar en
  noticias cambian de una firma a otra y hay que leerlas antes de elegir.

---

## 2. Revisión de las 11 herramientas instaladas

Limitaciones comunes encontradas en el código:

- **Solo acciones y solo compras (largo).** `trader-entry` y `trader-exit` rechazan
  la venta en corto ("v2: buy only"); `trader-risk` bloquea cualquier símbolo que no
  parezca una acción o ETF, así que un futuro como `ESZ6` o `MES` sería bloqueado.
- **Precios en céntimos y tamaño en acciones.** No existen tamaño de tick, valor del
  punto, multiplicador ni contratos.
- **Horario NYSE (9:30–16:00).** Los futuros del CME cotizan casi 23 horas, de
  domingo a viernes, con una pausa diaria de 17:00 a 18:00 (hora de Nueva York).
- **Datos gratuitos de Yahoo** en velas de 1 o 5 minutos, con retraso posible. No hay
  ticks, ni lado agresor, ni libro de órdenes: no permiten order flow.
- **Sin costes**: no se modelan comisiones ni deslizamiento (slippage) en ninguna
  herramienta.
- **Sin reglas de fondeo**: no hay drawdown trailing, límite diario de la firma,
  regla de consistencia ni gestión de varias cuentas.

| Skill | Valor actual | Para futuros | Acción |
| --- | --- | --- | --- |
| trader-scanner | Escanea ~5.900 acciones: rupturas del rango de apertura, banderas, sobreventa | No conoce contratos ni continuidad/rollover | **Ampliar**: universo de futuros (ES/MES, NQ/MNQ, YM/MYM, RTY/M2K, CL/MCL, GC/MGC) y setups de futuros (VWAP, rango inicial, máximos/mínimos overnight, área de valor) |
| trader-news | Titulares de Yahoo + 8-K de la SEC | Útil para acciones; los futuros dependen más del calendario macro | **Conservar** y conectar con el nuevo `trader-macro` |
| trader-entry | Ruptura del rango de apertura y de un nivel, barra a barra | Solo largo, solo cierre de vela, horario NYSE | **Ampliar**: cortos, sesión CME, más setups, redondeo a tick |
| trader-exit | Stop y objetivo en R, ATR | Solo largo, céntimos | **Ampliar**: cortos, ticks, stops en ticks/puntos, salida parcial, break-even |
| trader-timemachine | 10.000 sesiones simuladas a partir de las barras del propio valor + histórico | Muy buena base | **Ampliar**: cortos, costes, ticks, y probabilidad de superar las reglas de fondeo |
| trader-risk | PASS/BLOCK contra límites de la cuenta | Bloquea futuros; no conoce reglas de fondeo | **Ampliar**: contratos, reglas por cuenta, límites agregados, bloqueo en noticias |
| trader-budget | Tamaño en acciones según pérdida máxima | Sin contratos | **Ampliar**: contratos y micros según valor del tick |
| trader-broker | Ticket + triple confirmación, Alpaca (acciones) | Alpaca no sirve para futuros de fondeo | **Conservar** y añadir un bróker simulado interno multicuenta |
| trader-alerts | Alertas de precio y horario NYSE | Sin horario CME | **Ampliar**: sesión CME, eventos macro |
| trader-analyst | Resultados trimestrales de la SEC | Solo acciones | **Conservar** (útil para la parte de acciones) |
| trader-pelosi | Operaciones del Congreso | Poco útil para intradía | **Conservar** sin cambios |

---

## 3. Skills nuevas

Cada una con su `SKILL.md`, su herramienta en Python, sus tests offline sobre
datos guardados y la misma filosofía: nada llega al mercado sin tu "sí".

1. **trader-contracts: especificaciones de contratos.** Tamaño y valor del tick
   (ES 0,25 = 12,50 $; MES 1,25 $; NQ 0,25 = 5 $; MNQ 0,50 $; CL 0,01 = 10 $;
   MCL 1 $; GC 0,10 = 10 $; MGC 1 $; YM 1 = 5 $; MYM 0,50 $; RTY 0,10 = 5 $;
   M2K 0,50 $), horario CME, festivos, vencimientos, fechas de rollover,
   contrato continuo. Base de todo lo demás.

2. **trader-data: capa de datos.** Un formato único de barras y ticks para
   todas las herramientas. Fuentes en simulación: Yahoo con retraso (`ES=F`,
   `NQ=F`…), ficheros CSV exportados de una plataforma de demostración gratuita,
   y un generador de ticks sintéticos para pruebas. Comprueba huecos, sesiones y
   ajustes por rollover.

3. **trader-backtest: backtesting serio.** Motor por eventos, sin mirar al
   futuro (sin look-ahead), con comisiones, deslizamiento y llenado conservador
   de órdenes límite; validación walk-forward con periodo fuera de muestra;
   prueba de estabilidad de parámetros; informe con esperanza en R, profit
   factor, drawdown, rachas, MAE/MFE.

4. **trader-quant: estadística avanzada.** Intervalos de confianza por bootstrap
   de la esperanza, tests de permutación frente al azar, corrección por pruebas
   múltiples y Sharpe "deflactado" (cuántas estrategias se probaron), regímenes
   de volatilidad, autocorrelación, riesgo de ruina bajo drawdown trailing,
   Kelly fraccional con tope.

5. **trader-orderflow: order flow.** Con ticks con lado agresor: delta,
   delta acumulado, footprint, perfil de volumen (POC, VAH, VAL),
   desequilibrios y absorción. En simulación funciona con ticks sintéticos o
   muestras. Un perfil de volumen aproximado sí puede salir de velas de 1 minuto.
   El order flow real exige un feed de pago con licencia del CME:
   **decisión aplazada**.

6. **trader-macro: macroeconomía.** Calendario de publicaciones (IPC, empleo,
   PCE, PIB, reuniones y actas de la Fed) desde las webs públicas de las agencias,
   series de FRED (requiere clave gratuita: se pedirá permiso), contexto de
   régimen (tipos, VIX). Marca **ventanas sin operar** alrededor de los datos,
   que `trader-risk` aplica.

7. **trader-prop: cuentas de fondeo.** Reglas de cada firma en un JSON que tú
   rellenas con su documentación (drawdown trailing o fijo, pérdida diaria,
   contratos máximos, regla de consistencia, días mínimos, condiciones de cobro).
   Lleva el estado de cada una de las tres cuentas simuladas: saldo, máximo
   alcanzado, margen restante, si es apta para cobro. Simula con Monte Carlo la
   probabilidad de superar la evaluación y de mantener la cuenta con la
   distribución real de operaciones de la estrategia.

8. **trader-paperbroker: bróker simulado propio.** Órdenes de mercado, límite,
   stop, bracket y OCO; llenado contra barras o ticks con deslizamiento y
   comisiones; varias cuentas; registro de cada orden. Sustituye a cualquier
   conexión externa durante todo el plan y mantiene los tres controles:
   aprobación de riesgo, tu "sí" y la confirmación de Claude.

9. **trader-journal: diario y rendimiento.** Cada operación con su porqué,
   capturas de datos, R, MAE/MFE y errores; informe semanal y mensual en dólares
   y en euros, neto de reparto, costes e impuestos estimados; comparación entre
   lo que dijo el backtest y lo que pasó en simulación.

10. **trader-session: rutina diaria e interruptor de emergencia.** Lista de
    comprobación pre-mercado (datos, calendario macro, límites restantes por
    cuenta), cierre forzado, y un "kill switch" que bloquea todas las entradas
    tras alcanzar la pérdida diaria o ante un fallo de datos.

---

## 4. Arquitectura

- Las 11 skills actuales no se tocan en su comportamiento con acciones: los
  cambios son opcionales (`--asset future`, `--side sell`) y los 315 tests
  actuales deben seguir pasando.
- Código común nuevo (contratos, horarios, ticks, formato de datos) en un módulo
  compartido `trader-core/`, para no duplicarlo en diez herramientas.
- Estado en `trader/`, como hasta ahora, con una subcarpeta por cuenta simulada:
  `trader/accounts/sim-1`, `sim-2`, `sim-3`.
- Dependencias: biblioteca estándar en el núcleo. Para la parte cuantitativa se
  valorará `numpy`/`pandas`/`scipy` en un entorno virtual con versiones fijadas,
  siempre de PyPI y tras revisarlas.
- Velocidad: Claude en el circuito sirve para operativa en velas de 1–5 minutos
  con confirmación manual. El scalping por order flow de segundos no es
  compatible con pedir un "sí" por orden; si se quisiera, sería una decisión
  posterior, con límites duros en la plataforma.

---

## 5. Fases

Cada fase termina con tests offline, documentación y una revisión contigo antes
de seguir.

| Fase | Contenido | Criterio para darla por terminada |
| --- | --- | --- |
| 0. Cimientos | `trader-core` (contratos MNQ/MES, sesión CME, procedencia de datos, protecciones, riesgo sobre drawdown), skill `trader-contracts`, skill `trader-prop` básica con 3 cuentas simuladas | Cálculos de tick, valor, sesión y riesgo verificados con tests; 315 tests originales en verde |
| 1. Adaptar lo existente | Cortos y futuros en entry, exit, budget, risk, timemachine y alerts | Un trade completo de MES en corto, de escáner a ticket, en simulación; 315 tests antiguos en verde |
| 2. Backtesting | `trader-backtest` con costes y walk-forward | Reproduce a mano los resultados de un caso conocido; sin look-ahead (test específico) |
| 3. Estadística | `trader-quant` | Informe con intervalos de confianza y test frente al azar para cada estrategia |
| 4. Fondeo | `trader-prop` + `trader-paperbroker` multicuenta | Simulación de evaluación y cuenta fondeada con las reglas que tú facilites |
| 5. Macro | `trader-macro` + ventanas sin operar en `trader-risk` | Bloqueo automático alrededor de datos de alto impacto |
| 6. Order flow | `trader-orderflow` con datos sintéticos y perfil de volumen desde velas | Métricas correctas sobre casos de prueba conocidos |
| 7. Simulación en directo | `trader-journal` + `trader-session`; operar en papel con datos retrasados | Ver criterios de la sección 6 |
| 8. Decisiones con dinero (fuera de este plan) | Feed de datos, firma de fondeo, plataforma | Solo con tu permiso expreso |

Estado: fase 0 completada el 8 de diciembre de 2026 (`docs/FASE-0.md`); fase 1 completada el
10 de diciembre de 2026 (`docs/FASE-1.md`), con el corto de MES de escáner a ticket como prueba automática.

---

## 6. Criterios antes de gastar dinero en una evaluación

Propuesta de mínimos, a ajustar contigo:

- Al menos **100 operaciones** y **3 meses** en simulación con la misma regla, sin
  cambiarla por el camino.
- **Esperanza positiva después de costes**, con el límite inferior del intervalo de
  confianza del 95 % por encima de cero.
- Resultado coherente con el backtest fuera de muestra.
- **Drawdown máximo inferior a la mitad** del permitido por la firma elegida.
- **Probabilidad simulada de superar la evaluación** y de no perder la cuenta en
  6 meses por encima del umbral que acordemos.
- Ningún incumplimiento de las reglas de la firma en todo el periodo.

Si no se cumplen, se vuelve a la fase de investigación; no se compra nada.

---

## 7. Lo que queda pendiente de decidir por ti (más adelante)

1. Acceso de red del entorno a Yahoo, SEC, Nasdaq, Stooq, CME y webs de datos
   macro públicas (BLS, BEA, Reserva Federal).
2. Clave gratuita de FRED, si quieres series macro.
3. Firma o firmas de fondeo a estudiar: me pasas sus reglas y las codifico tal cual.
4. Más adelante, y con coste: feed de datos en tiempo real con ticks y plataforma
   de ejecución. No se contrata nada durante este plan.
5. Asesoría fiscal en España sobre cómo tributan los pagos de fondeo.
