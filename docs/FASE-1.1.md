# Fase 1.1: corrección, seguridad y fiabilidad

Fecha: 18 de diciembre de 2026. Solo simulación: no hay ningún bróker
conectado, ninguna cuenta real y ningún servicio contratado. La fase 2 no ha
empezado.

## Resumen

| Prueba | Antes | Después |
| --- | --- | --- |
| Pruebas totales | 496 | 592 (todas pasan en Python 3.11, 3.12 y 3.13) |
| Pruebas nuevas e independientes | | 95 en 6 archivos `tests/test_phase11_*.py`, más 1 en `test_entry.py` |
| Pruebas antiguas | | Se conservan todas; las que tenían datos o supuestos inválidos se corrigieron (tabla de abajo); ninguna borrada ni desactivada |

## 1. Validación de datos

- `trader-entry` `evaluate()`: la validación es obligatoria. `check_data=False`
  lanza un error. Hay tres estados nuevos que bloquean cualquier señal:
  - `invalid-data`: barras imposibles, saltos o fechas en el futuro.
  - `incomplete-data`: falta una barra entre la apertura y la última que ya
    debería haber cerrado (se dan 60 s de margen). Una serie que se corta antes
    de tiempo también cuenta.
  - `stale-data`: solo en modo `live`. La última operación del feed es más
    antigua que el límite (por defecto 2 barras + 60 s).
- `--offline` funciona en modo `replay`: una grabación no tiene un «ahora» con
  el que comparar su frescura.
- `trader-scanner` (ORB) descarta, con su motivo, los gráficos con barras
  inválidas.
- `trader-timemachine`:
  - deja fuera las sesiones inválidas;
  - rechaza un día de entrada con datos inválidos;
  - rechaza los planes con datos `synthetic`.

## 2. Gestión del riesgo

- **Margen de seguridad.** `risk_policy.safety_margin_pct` (20 % en la
  plantilla) se aplica al drawdown y al límite diario, y esa parte nunca se
  usa. El colchón interno es lo que queda después.
- **Máximo por operación.** Una operación arriesga como máximo
  `max_trade_share_pct` del colchón interno. La plantilla usa 50; cualquier
  valor por encima de 50 se rechaza en simulación. El 10 % del colchón y los
  200 $ por operación siguen aplicándose si son más estrictos.
- **Contratos.** `max_contracts_per_trade` limita los contratos sea cual sea la
  distancia del stop: 10 micros (MNQ, MES) y 1 mini (NQ, ES). Un stop más
  cercano que `min_stop_ticks` se rechaza (8 ticks en MNQ y NQ, 4 en MES y ES),
  porque un stop estrecho no puede comprar tamaño.
- **Exposición conjunta de las tres cuentas.**
  - Las posiciones abiertas del registro cuentan para los límites conjuntos.
  - Las órdenes del ledger todavía sin ejecutar también cuentan.
  - Las ya ejecutadas cuentan una sola vez, desde el registro de posiciones.
  - Nuevo límite `max_joint_day_loss_usd` (1.500 $ en la plantilla): si la
    pérdida de hoy sumada en las tres cuentas llega a esa cifra, ninguna puede
    abrir nada nuevo. Salir sigue permitido.
  - El P&L abierto marcado reduce el colchón de cada cuenta.
- **Escenarios extremos** (`tradercore/execsim.py`): normal, mercado rápido,
  hueco por noticia, movimiento límite, rechazo, ejecución parcial y conexión
  perdida.
  - El deslizamiento siempre va en contra.
  - Un stop que el precio salta con un hueco se ejecuta en la apertura.
  - Si una barra toca el stop y el objetivo, cuenta primero el stop.
- **Cierres reduce-only.** En `trader-risk` (antes de aprobar), en el
  simulador (antes de enviar) y en el registro de posiciones (antes de escribir)
  se rechaza un cierre:
  - sin posición;
  - en el mismo lado que la posición;
  - mayor que la posición, contando también varios cierres del mismo lote.

  Una orden de apertura contraria a la posición también se rechaza. Un cierre
  nunca puede abrir ni girar una posición.

## 3. Seguimiento de posiciones

- `tradercore/positions.py` guarda las posiciones en
  `trader/state/positions.journal.jsonl`.
  - Cada línea lleva un número de secuencia y el hash de la anterior, así que
    una línea editada o borrada se detecta y la herramienta se detiene.
  - Cada ejecución (apertura, ampliación, cierre parcial, cierre) registra
    precio, comisión, tasas y orden. Las marcas de precio también se registran.
- Calcula el P&L realizado por posición y por cuenta, el P&L no realizado a
  partir de la última marca, el riesgo abierto hasta el stop y los costes.
- `prop.py mark SYMBOL --price P` actualiza para cada cuenta el P&L abierto, el
  equity y el pico de equity. Con drawdown trailing intradía, el nivel de
  liquidación sube con el pico; si el equity lo toca, la cuenta queda marcada
  como `breached`. Con trailing de fin de día, el pico intradía no mueve el nivel.
- `tradercore/simrun.py` es la única ruta de una orden aprobada a una posición:
  ledger `proposed` → `submitted` → ejecutor simulado → registro → estado de la
  cuenta → `filled` / `partially_filled` / `rejected`.
- **Recuperación** (`prop.py recover`):
  - vuelve a aplicar a cada cuenta las ejecuciones del registro posteriores a
    su `journal_seq`;
  - cierra en el ledger las órdenes que el registro muestra ejecutadas;
  - es idempotente: ejecutarlo dos veces no cambia nada.

  Una orden sin respuesta y sin ejecución mantiene la cuenta congelada hasta
  que el usuario decide con `prop.py cancel-lost`.
- Comandos nuevos:
  - `prop.py positions`, `mark`, `recover` y `cancel-lost`.
  - `ticket.py simulate --index N --price P --scenario NOMBRE`.

## 4. Datos y estadística

- `tradercore/feeds.py` prepara los adaptadores, pero no los conecta: construye
  la petición, interpreta la respuesta y no tiene ninguna función de red.
  - **Databento:** GLBX.MDP3, `ohlcv-1m`. Lee precios en punto fijo (1e-9) y
    en formato decimal. La clave se tomaría de `DATABENTO_API_KEY`.
  - **Alpaca Market Data:** `/v2/stocks/{symbol}/bars`. Con `feed=iex` el
    volumen es parcial (un solo mercado); con `feed=sip` es el consolidado.
    Las claves se tomarían de `APCA_API_KEY_ID` y `APCA_API_SECRET_KEY`.
  - **Yahoo:** fuente complementaria de tipo `delayed`. El retraso es
    desconocido (`delay_seconds: null`, nunca 0) y el volumen está marcado como
    estimación no verificada.
- **Volumen y order flow.** Cada conjunto de datos dice qué volumen trae:
  `exchange_total`, `consolidated_tape`, `partial_venue` o
  `unverified_estimate`.
  - `order_flow()` solo acepta operaciones con el lado agresor y rechaza las
    barras.
  - Lo que se calcula con barras se llama `estimate_from_bars` y lleva
    `not_order_flow: true`.
- **Correlaciones.** Se han eliminado las inventadas (0,90 NDX/SPX y 0,50 por
  defecto).
  - Sin estimación, un par cuenta como una sola apuesta, sin compensación: el
    riesgo correlacionado es igual al combinado.
  - `correlation_from_history()` estima a partir de dos series históricas.
    Exige el tipo `historical` o `recorded`, una fuente indicada y al menos 60
    rendimientos alineados. Rechaza los datos sintéticos.
- Los datos sintéticos siguen sin servir nunca como prueba de rentabilidad.

## 5. Calendario y costes

- `tradercore/verification.py` y `contracts.py verify` listan cada dato con su
  estado y la página oficial donde comprobarlo:
  - las cuatro especificaciones;
  - los meses de contrato y el vencimiento;
  - el horario de Globex y los festivos;
  - las tasas del CME y la NFA;
  - la comisión y los límites de precio.

  Todos están **pendientes**: el sitio del CME no es accesible desde este
  entorno y no se ha marcado nada como verificado de memoria. El roll es una
  convención, no una regla del mercado. Los festivos se siguen rechazando.
- **Costes desglosados** (`tradercore/costs.py`): comisión de apertura,
  comisión de cierre, tasas del mercado y regulatorias por lado, ticks de
  spread y ticks de deslizamiento.
  - Los valores de la plantilla son **marcadores de posición**
    (`verified: false`, `source: null`).
  - Cada tamaño, plan y ejecución lo indica (`costs_unverified`).
  - La forma antigua (`commission_round_turn`) se sigue aceptando y se marca
    como no verificada.

## 6. Cuentas de fondeo

- `trader-prop/profiles/direct-funding.template.json` es una plantilla con
  todas las condiciones en `null`: no describe ninguna empresa real. Incluye:
  - drawdown fijo o trailing (de fin de día o intradía) y su tope;
  - límite diario (duro o suave);
  - contratos por raíz;
  - regla de consistencia;
  - noticias y automatización;
  - posiciones de un día para otro;
  - retiradas y cuotas.
- `tradercore/profiles.py`:
  - **Validación:** un perfil `verified` exige fuentes y fecha.
  - **Tamaño:** no calcula tamaños mientras falten el drawdown, el tamaño de la
    cuenta o los contratos. Un contrato desconocido queda en 0.
  - **Consistencia:** desconocida significa no cumplida.
  - **Noticias:** desconocidas significa restringidas, con una ventana
    conservadora de 30 minutos. Esa cifra es una elección propia, no una regla
    de ninguna empresa.
  - **Automatización:** desconocida significa no permitida.
  - **Retiradas:** dice qué falta para poder pedirlas.

## 7. Seguridad y auditoría

- **Modo real deshabilitado en código.** `safety.LIVE_TRADING_ENABLED = False`
  y ningún ajuste lo activa.
  - Con `"paper": false`, `trader-risk` bloquea todas las órdenes y avisa de
    LIVE.
  - Con `"paper": false`, `trader-broker` no registra el «sí» ni simula.
  - `accounts.json` tiene que decir `"mode": "simulation"`.
- **Nada puede saltarse el gestor de riesgo** (`test_phase11_audit.py`):
  - `propose()` (escribir una orden nueva en el ledger) solo aparece en
    `trader-broker approve`.
  - Al aprobar, el riesgo se comprueba **otra vez en ese momento**: un
    `risk.json` editado a mano diciendo PASS no basta (hay una prueba con una
    orden de 500 contratos).
  - Solo `simrun.py` mueve órdenes del ledger y escribe ejecuciones.
  - No se puede simular una orden sin el «sí» registrado, ni simularla dos veces.
  - No hay claves en el código ni lecturas de claves del entorno.
  - El núcleo no importa ninguna librería de red. `feeds.py` es la única
    excepción al nombre «alpaca» y tiene prohibido cualquier endpoint de bróker
    o de órdenes.

## Pruebas antiguas modificadas, y por qué

| Prueba | Cambio | Motivo |
| --- | --- | --- |
| `test_entry.no_breakout()` | También recorta el mínimo | Generaba barras con el mínimo por encima del máximo, imposibles. Solo pasaban porque no se validaban. |
| `test_entry` (7 llamadas) | `data_mode="replay"` | Son grabaciones leídas con un reloj elegido; la frescura en vivo tiene sus propias pruebas. |
| `test_entry.OneMinute` | La barra nula de las 9:49 se rellena plana cuando la prueba trata de otra cosa | Con la barra nula la serie está incompleta y ahora no da señal (hay una prueba nueva que lo comprueba). |
| `test_entry`: corte, medio día, después del cierre, `watch` hasta el vencimiento | `full_day()` añade barras tranquilas inventadas tras las 10:50 | La grabación acaba a las 10:49:45. Leída a las 15:29 o a las 16:05, decir «waiting» o «expired» sobre horas no vistas era precisamente el riesgo a eliminar. |
| `test_entry.test_still_busy_is_one_plain_error` | Reloj fijado en 2026-10-19 14:15 | Fallaba ya antes de esta fase al pasar 60 días desde la fecha de la grabación (comprobado sobre el código sin cambios). |
| `test_core_risk`, `test_prop`, `_phase1.Root` | Fijan la fórmula base con `tests/_policy.py` | Comprueban la aritmética de las fases 0 y 1 (10 % del colchón, costes de 1 $ / 5 $). Las protecciones nuevas se prueban aparte sobre la plantilla tal cual. |
| `test_phase1_stress.test_an_exit_is_never_blocked_by_the_halt` | Antes registra la posición corta que se cierra | Un cierre sin posición ahora se rechaza (reduce-only). |
| `test_core_phase1.test_opposite_sides_offset...` | Espera «unknown: no offset» y usa una estimación explícita | Se ha eliminado la correlación inventada de 0,90. |
| `test_prop.test_spec_lists_the_priority_first` | Admite una línea final | `spec` indica ahora que las especificaciones están pendientes de verificar. |
| `test_phase0_repo` (red) | Permite el nombre del proveedor solo en `feeds.py` y además prohíbe allí cualquier endpoint de bróker | Es el adaptador de datos; sigue sin permitirse ninguna librería de red. |

## Revisión del 18 de diciembre: verificaciones y perfil conservador

### Especificaciones frente a la referencia del usuario

`contracts.py verify` compara el sistema con los valores que dio el usuario
(multiplicador, tick y valor del tick de MNQ, MES, NQ y ES). Coinciden las 16
comprobaciones, incluida tick × multiplicador = valor del tick.

Esto es un cotejo, no una verificación: los datos siguen **pendientes** hasta
que alguien lea las páginas oficiales del CME. El CME bloquea el acceso
automático a su web y sus condiciones de uso lo prohíben.

### Límite diario conjunto de 1.500 $

Era un valor provisional elegido en esta fase. No se calculó a partir de
ninguna empresa ni de los límites diarios de la plantilla (3 × 1.000 $, o
3 × 800 $ con el margen). La plantilla lo dice ahora explícitamente.

Además, el límite conjunto ya no solo bloquea a partir de la pérdida
realizada: la pérdida de hoy más el riesgo hasta los stops de todas las
posiciones abiertas y pendientes (con costes) tiene que caber en él.

### Perfil conservador (`trader-prop/profiles/conservative-sim.accounts.json`)

Es también la configuración activa (`trader/accounts.json`).

| Límite | Valor | Cómo se aplica |
| --- | --- | --- |
| Riesgo por operación y cuenta | 25 $ | Tope duro. El riesgo de cada contrato es stop + comisiones + tasas + spread + deslizamiento (2 ticks por lado). |
| Pérdida diaria por cuenta | 50 $ | Bloquea la cuenta el resto del día. Sin margen adicional: ya es un límite interno. |
| Pérdida diaria conjunta | 150 $ | Pérdida realizada de las tres cuentas + riesgo abierto y pendiente. |
| Pérdida semanal por cuenta | 150 $ | Semana ISO del día de negociación del CME. Bloquea hasta el lunes siguiente. |
| Parada para revisión | 400 $ | Medida desde el mejor saldo de cierre, con el P&L abierto incluido. Solo se levanta con `prop.py review-done --reason`. |
| Operaciones diarias | 2 entradas por cuenta | Las salidas no cuentan como operación. |
| Contrato mínimo por encima del riesgo | Bloqueo | NQ y ES quedan a 0 porque su stop mínimo ya supera los 25 $. |
| Recuperar pérdidas | Imposible por diseño | El presupuesto es la mitad de lo que queda hoy, esta semana y antes de la revisión, con un tope de 25 $. Una pérdida solo puede reducirlo. |

### Rutas en las que se comprueba

1. **Tamaño:** `tradercore.risk`, `prop.py size` y `trader-budget`.
2. **Control de riesgo:** `trader-risk`.
3. **Aprobación:** `trader-broker approve` repite el control en ese momento.
4. **Ejecución simulada:** `trader-broker simulate` vuelve a comprobarlo todo
   con el estado de ese momento. Si algo ha cambiado desde la aprobación, cancela
   la orden en el ledger antes de enviarla.

Hay 22 pruebas en `tests/test_phase11_conservative.py`.

## Perfil del 0,3 % diario (`trader-prop/profiles/risk-0.3pct-sim.accounts.json`)

Es la configuración activa (`trader/accounts.json`). El perfil de 25 $ se
conserva como referencia de comparación.

| Límite | 25 $ (conservador) | 0,3 % |
| --- | --- | --- |
| Riesgo por operación (con costes) | 25 $ (0,05 %) | 75 $ (0,15 %) |
| Pérdida diaria por cuenta | 50 $ | 150 $ (0,30 %) |
| Pérdida diaria conjunta | 150 $ | 450 $ |
| Semanal por cuenta | 150 $ | 150 $ (provisional, sin cambios) |
| Parada de revisión | 400 $ | 400 $ (sin cambios) |
| Entradas por día y cuenta | 2 | 2 |
| Contratos por operación | MNQ 3, MES 2, NQ/ES 0 | Los mismos, para aislar el efecto del presupuesto |

### La regla del 50 % y la segunda operación

| Situación | 25 $ | 0,3 % |
| --- | --- | --- |
| Primera operación | 25 $ | 75 $ |
| Segunda, tras perder la primera entera | (50 − 25) × 50 % = 12,50 $ | (150 − 75) × 50 % = 37,50 $ |
| Segunda, con la primera abierta (riesgo pleno) | 12,50 $ | 37,50 $ |
| Peor día posible con dos entradas | 37,50 $ (el límite de 50 $ no se alcanza) | 112,50 $ (el de 150 $ no se alcanza) |
| Día siguiente a una pérdida de 112,50 $ (semanal 150 $) | | 18,75 $ |

Con stops reales, la segunda operación a menudo **no se hace**. En el perfil
de 25 $, un MNQ con stop de 32 ticks cuesta 21,04 $ por contrato: tras una
pérdida, el presupuesto de 14,48 $ ya no cubre ni un contrato.

Con el semanal en 150 $, un mal día del perfil del 0,3 % consume tres cuartos
de la semana. El peor caso semanal es el mismo en ambos perfiles (150 $): el
perfil del 0,3 % solo lo alcanza antes.

### Reglas que no se pueden saltar

- Una pérdida solo reduce el presupuesto, y una ganancia no lo sube por encima
  del tope.
- El tamaño nunca mueve el stop. Una orden cuyo stop no coincide con el del
  plan se rechaza (`stop: ... Sizing never moves the stop`). Si el riesgo no
  cabe, se toman menos contratos o ninguno.

### Comparación (`prop.py compare`, `tradercore/profilesim.py`)

Hace un backtest y un Monte Carlo por remuestreo de días completos, con
semilla fija, sobre las mismas operaciones para cada perfil. Calcula:

- P&L neto, con los costes;
- drawdown máximo;
- peor racha perdedora;
- días y semanas bloqueados;
- porcentaje de trayectorias que pierden la cuenta (riesgo de ruina), que tocan
  la parada de revisión o que acaban en negativo.

Rechaza los datos sintéticos, los que no tienen fuente y las muestras de menos
de 100 operaciones o 40 días.

**Todavía no hay datos verificables, así que no se ha hecho ninguna
comparación.** Primero hacen falta operaciones de una regla fija sobre barras
históricas reales (ver «Pendiente»).

## Pendiente (requiere acción o autorización)

- **Verificación con el CME.** Hay que permitir `www.cmegroup.com` en la red del
  entorno y comprobar cada dato de `verification.py`.
- **Costes reales.** Dependen de la empresa de fondeo o del bróker que se elija.
- **Condiciones de una empresa concreta.** Hay que rellenar el perfil desde sus
  páginas oficiales.
- **Descarga de datos de Databento o Alpaca.** Requiere cuenta, claves,
  dominios permitidos y autorización. Hasta entonces solo se leen archivos
  guardados a mano.
- **Hueco final en otras herramientas.** Detectar que la serie se corta antes de
  tiempo está en `trader-entry`. El escáner solo prepara la lista y la entrada
  vuelve a validarlo todo antes de cualquier señal.
