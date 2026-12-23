# Preparación de la fase 2B (sin backtest definitivo)

Trabajo de preparación autorizado con presupuesto de 0 USD. El modo real sigue bloqueado y el perfil B sigue
activo. No se ha descargado ningún histórico de pago ni se ha contratado nada. **No se ha ejecutado el backtest
definitivo y la muestra final reservada sigue sin usar.**

Para leer las fuentes oficiales se añadieron a la red del entorno los dominios www.federalreserve.gov,
www.bls.gov, www.bea.gov, ninjatrader.com y static.ninjatrader.com, con la aprobación del usuario. El código
del repositorio sigue sin conectarse a la red: lee páginas ya guardadas.

## 1. Calendario económico histórico (enero de 2022 en adelante)

### Qué se ha construido

Archivo: `trader-prop/calendar/official-calendar-2022-2026.json`. Lo genera `prop.py calendar build` (módulo
`tradercore/officialcal.py`) a partir de 96 páginas oficiales leídas el 23 de diciembre de 2026. Cada evento
registra:

- fecha y hora;
- zona horaria (`America/New_York`);
- URL oficial;
- estado de verificación;
- la página de la que se leyó la fecha y su SHA-256.

| Tipo | Fuente | Eventos verificados 2022–2026 | Cobertura declarada |
|---|---|---|---|
| Decisión de tipos (comunicado del FOMC) | federalreserve.gov: calendario del FOMC y cada comunicado ("For release at 2:00 p.m. EST/EDT") | 40 (8 al año), todos a las 14:00 ET | 2022-01-01 → 2026-12-09 (última actualización de la página) |
| Actas del FOMC | federalreserve.gov: fecha "Released" y el comunicado de cada acta | 40, a las 14:00 ET | 2022-01-01 → 2026-12-09 |
| PIB | bea.gov: archivo de noticias por año (fecha y hora publicadas) | 58 publicadas, más las programadas | 2022-01-01 → 2026-12-23 |
| PCE (Personal Income and Outlays) | bea.gov: archivo de noticias por año | 59 publicadas, más las programadas | 2022-01-01 → 2026-12-23 |
| CPI | bls.gov | **0** | **ninguna** |
| NFP (Employment Situation) | bls.gov | **0** | **ninguna** |

Reglas aplicadas:

- **La zona horaria se comprueba.** Si la página dice EST en una fecha en que Nueva York está en EDT (o al
  revés), el constructor lo rechaza. Las 79 páginas de comunicados y actas coincidieron.
- **Aplazamientos y cambios.** El constructor compara el calendario original del BEA (los PDF de 2024 y 2025)
  con lo realmente publicado. En 2025 quedaron registradas seis citas programadas que no se publicaron ese día
  (30 y 31 de octubre, 26 de noviembre y 19 de diciembre de 2025). Lo publicado fue:
  - PCE de septiembre: 5 de diciembre de 2025 a las 10:00;
  - PIB del 3T: 23 de diciembre de 2025;
  - PCE de octubre y noviembre: 22 de enero de 2026 a las 10:00.

  Las citas no celebradas están en `schedule_changes` y no bloquean. Lo publicado sí bloquea.
- **Lo que no se cuenta como decisión.** El voto por notación del 22 de agosto de 2025 (declaración de
  estrategia) aparece en `excluded`.
- **Fechas aún no confirmadas.** Las reuniones de 2027 son provisionales según la propia Fed ("tentative until
  confirmed"), así que se guardan como `unverified`, lo que también bloquea. Su hora no está publicada.
- **Diferencias de hora.** Un único caso: el archivo del BEA marca 08:31 el PIB del 30 de julio de 2026 y el
  calendario marca 08:30. Se conserva la hora más temprana (08:30), que es la más conservadora.

### BLS: pendiente

bls.gov responde 403 a la lectura automatizada. La propia web exige que los programas se identifiquen con datos
de contacto. **No se ha eludido ese bloqueo**: hacerse pasar por un navegador fue rechazado y no se insistió.
Tampoco se ha enviado ningún dato personal. Hay dos opciones; las dos las decide el usuario:

1. **Guardar las páginas desde el navegador** (recomendado). Las páginas de calendario de CPI y de Employment
   Situation de bls.gov, para 2022–2026, más los avisos oficiales de aplazamiento o cancelación de 2025. Se
   guardan con "Guardar como, página web, solo HTML" y se suben al repositorio de trabajo, no a GitHub.
   - Con ellas se escribirá el analizador `officialcal.bls_schedule`. Hoy se niega a funcionar a propósito:
     nunca se escribe un analizador sin haber visto la página real.
   - Direcciones probadas, que respondieron 403 y por tanto **no se ha confirmado su contenido**:
     `https://www.bls.gov/schedule/news_release/cpi.htm`, `https://www.bls.gov/schedule/news_release/empsit.htm`
     y `https://www.bls.gov/schedule/<año>/home.htm`.
2. **Que el usuario autorice que el programa se identifique ante BLS** con un contacto suyo. Solo si lo pide
   expresamente; por defecto nunca se envía.

Mientras tanto, el calendario **no cubre ninguna fecha para todos los tipos obligatorios**. El backtest y la
ruta simulada siguen bloqueados, que es el comportamiento correcto. No se ha copiado el archivo a
`trader/calendar.json`.

### Cómo se reconstruye

```bash
python3 trader-prop/prop.py calendar build --manifest <carpeta>/manifest.json --out trader/calendar.json
python3 trader-prop/prop.py calendar status
```

`manifest.json` enumera cada página guardada con su `file`, `url`, `role` (`fomc_calendar`, `fed_release`,
`bea_archive`, `bea_schedule` o `bea_pdf_text`) y `retrieved_at`. Para los PDF del BEA se usa su texto
(`pdftotext -layout`), junto con el SHA-256 del PDF original.

## 2. NinjaTrader Desktop

### Importador frente a la documentación oficial

Fuente: la guía de ayuda oficial de NinjaTrader 8, páginas "Importing Historical Data", "Exporting Historical
Data", "Downloading Historical Data" y "Data by Provider", leídas el 23 de diciembre de 2026.

| Punto de la guía oficial | Antes | Ahora |
|---|---|---|
| Barras de 1 minuto `yyyyMMdd HHmmss;o;h;l;c;v` | Sí | Sí |
| Ticks `yyyyMMdd HHmmss;precio;volumen` | No | Sí |
| Ticks con fracción de 7 dígitos `... fffffff;precio;volumen` | No | Sí |
| Tick Replay `...;last;bid;ask;volumen`, con y sin fracción | Solo con fracción | Ambos |
| Nombre del archivo `<instrumento>.<Last/Bid/Ask>.txt` | Solo el contrato | También el tipo de dato. Las barras Bid/Ask se rechazan, porque son precios de oferta, no operaciones |
| Archivos Bid y Ask separados | No | `--bid` y `--ask` los combinan en cotizaciones; no hay cotización hasta conocer los dos lados |
| La exportación usa marcas de **fin de barra** y **UTC** | Había que declararlo | Se sigue declarando; aviso si no es UTC o fin de barra |
| Al importar a NinjaTrader, los precios se redondean al tick | Sin redondeo | Sin cambios: un precio fuera del tick rechaza el archivo (más estricto) |
| Varios meses de contrato | El backtest podía mezclarlos | `backtest.front_only` conserva solo el contrato principal de cada día, según la regla de cambio de contrato |

Sigue sin verificar si una exportación real de tu instalación coincide con la guía: `format_verified` sigue en
`false` hasta probar un archivo real.

**Dato clave de la tabla "Data by Provider":** la conexión propia de NinjaTrader ofrece histórico de ticks y de
minutos, y Tick Replay. **No** ofrece histórico de bid/ask por minuto ni por tick. Otros proveedores de esa
tabla (por ejemplo Kinetick o IQFeed) dan bid/ask por tick con suscripción, y eso supondría coste. Conclusión:
con la conexión de NinjaTrader probablemente no habrá datos de bid/ask para comprobar el spread (véase el
punto 3).

### Guía paso a paso para Windows (MNQ y MES)

Solo exportación de datos: no se conecta ningún bróker a este proyecto y no se opera.

1. **Preparar NinjaTrader 8.** Abre NinjaTrader 8 en Windows y conéctate a tu conexión de datos (Connections).
   No hace falta, ni se pide, ninguna cuenta con dinero real.
2. **Cada contrato por separado.** En la ventana de descarga, deja *Merge policy* en **Do not merge** para que
   cada archivo contenga un solo contrato (según la guía, las otras opciones cambian de contrato en los
   vencimientos).
3. **Abrir la ventana de datos.** Control Center → **Tools** → **Historical Data…**.
4. **Descargar**, sección *Download*, para cada contrato trimestral de MNQ y MES desde marzo de 2022 (por ejemplo
   `MNQ 03-22`, `MNQ 06-22`, …, `MNQ 03-27`, y lo mismo con MES):
   - fechas: desde unas semanas antes de que sea contrato principal hasta su vencimiento;
   - intervalo **Minute**, tipo **Last**; también **Tick**, tipo **Last**, si tu proveedor lo ofrece;
   - pulsa *Download*.

   Aviso de la guía: si pides un rango más antiguo del que ofrece tu proveedor, puedes perder datos que ya
   tenías guardados de esas fechas.
5. **Exportar**, sección *Export*: instrumento, intervalo **Minute**, tipo **Last**, fechas, *Export*. El
   archivo debe llamarse como el instrumento, por ejemplo `MNQ 03-27.Last.txt`.
   - Repite con **Tick** si lo tienes.
   - Si tu proveedor ofrece **Bid** y **Ask** por tick, expórtalos también (`MNQ 03-27.Bid.txt` y
     `MNQ 03-27.Ask.txt`).
6. **No editar los archivos.** No los abras en Excel: puede cambiar los separadores o el formato de las fechas.
   Cópialos a la carpeta de trabajo; no los subas a GitHub.
7. **Importar en este proyecto.** El formato de exportación es UTC con fin de barra:

   ```bash
   python3 trader-contracts/data.py import-nt --file "MNQ 03-27.Last.txt" --tz UTC --stamp end \
       --provider "<tu conexión de datos>" --out MNQ-03-27.json
   # ticks con bid/ask en archivos separados:
   python3 trader-contracts/data.py import-nt --file "MNQ 03-27.Last.txt" --tz UTC \
       --bid "MNQ 03-27.Bid.txt" --ask "MNQ 03-27.Ask.txt" --provider "<conexión>" --out MNQ-03-27.json
   ```

   Un archivo rechazado va a cuarentena con su motivo; nada se repara ni se rellena.
8. **Comprobar un archivo real.** Antes del primer backtest, comprueba uno contra lo que muestra el gráfico de
   NinjaTrader (unas cuantas barras de un día concreto). Después se marcará `format_verified`.

### Qué datos necesita ORB v1

| Dato | ¿Necesario? | Por qué |
|---|---|---|
| Barras de 1 minuto **Last** de MNQ y MES, por contrato, de 2022 a hoy, con volumen | **Imprescindible** | Rango de apertura, ruptura, entrada en la apertura siguiente, stop, objetivo, cierre a las 15:55 y control de liquidez |
| Horario regular, 09:30–16:00 ET | Imprescindible | ORB solo usa ese tramo |
| Horario extendido (noche) | Opcional | No lo usa ORB v1 |
| Ticks **Last** | Opcional | Permiten construir y contrastar las barras; no cambian las reglas |
| Ticks **Bid/Ask** o Tick Replay con bid/ask | **Opcional, pero sin ellos el spread es desconocido** | Por defecto, una señal sin cotizaciones se bloquea; véase el punto 3 |
| Barras diarias | No | ORB v1 no las usa |
| Calendario CPI y NFP (BLS) | **Imprescindible** | Sin cobertura completa no hay entradas |

## 3. Parámetros propuestos y su justificación

No se ha cambiado ningún límite de riesgo. Estos valores ya están en el código como propuesta; el usuario debe
confirmarlos **antes** de mirar los resultados.

### Ventanas macroeconómicas (minutos sin entradas nuevas)

| Evento | Antes | Después | Hora oficial | Efecto sobre ORB v1 (entradas 09:46–11:00) |
|---|---|---|---|---|
| Decisión del FOMC | 60 | 90 | 14:00 ET (verificada en las 40 de 2022–2026) | No bloquea entradas, pero **una operación abierta a las 10:00 sigue abierta a las 14:00** |
| Actas del FOMC | 15 | 30 | 14:00 ET (verificada en las 40) | Igual que la decisión: afecta a posiciones abiertas, no a entradas |
| CPI | 30 | 30 | Pendiente de BLS | Si es a las 08:30, la ventana termina a las 09:00, antes de la apertura. Su efecto llega a través del rango de apertura (filtro de 8 a 400 ticks) |
| NFP | 30 | 30 | Pendiente de BLS | Igual que el CPI |
| PIB | 30 | 30 | 08:30 ET en todas las publicadas | Igual |
| PCE | 30 | 30 | 08:30 ET, salvo **4 a las 10:00** (27-11-2024, 30-04-2025, 05-12-2025, 22-01-2026) | Esos 4 días se bloquean las señales de 09:30 a 10:30 |

Por qué estos valores:

- **30 minutos** cubren la reacción inicial a un dato publicado en un momento fijo.
- **60 y 90 minutos** para el FOMC, porque tras el comunicado hay una rueda de prensa (el calendario oficial
  la enlaza en cada reunión; su hora no se ha verificado aquí).
- Son valores elegidos antes de ver datos, no optimizados.

Decisión pendiente del usuario: ORB v1 mantiene la posición hasta las 15:55, así que los días de FOMC una
operación de la mañana atraviesa el comunicado. Las opciones son:

- (a) mantener ORB v1 tal como está;
- (b) crear ORB v2 que no opere los días de FOMC o cierre antes de las 13:55.

Cualquier cambio sería una versión nueva, y debe decidirse **antes** de ver resultados.

### Spread: 2 ticks como máximo en el minuto de la señal

- El modelo de costes del perfil B (sin verificar, marcado como tal) supone **1 tick de spread y 2 de
  deslizamiento por lado**.
- Con más de 2 ticks de spread, el coste real supera lo que se usó para dimensionar la operación. Por eso
  2 ticks es el límite en el que el modelo sigue siendo honrado.
- En MNQ, 1 tick son 0,25 puntos (0,50 USD); en MES, 0,25 puntos (1,25 USD).
- **No se ha medido el spread real** porque no hay cotizaciones. Con la conexión de NinjaTrader no habrá
  bid/ask histórico, así que se necesita una de estas decisiones:
  - (a) política `cost_model`: aceptar el spread del modelo de costes, y cada operación queda marcada como
    "spread no comprobado";
  - (b) conseguir bid/ask de otra fuente, con coste y solo con tu autorización.

### Liquidez: 50 contratos por minuto en cada uno de los 5 minutos anteriores a la señal

- La orden máxima del perfil B es de 3 MNQ o 2 MES. Con 50 contratos por minuto, la orden es como mucho el 6 %
  del volumen de cualquiera de esos minutos.
- Es sobre todo un **control de calidad de datos**: detecta sesiones finas, festivos o datos congelados. Un
  minuto sin barra cuenta como volumen 0.
- No está calibrado. Se propone fijarlo con los días de desarrollo (por ejemplo, el percentil 1 del volumen de
  09:40–11:00) y congelarlo antes de usar la muestra final.

## 4. Requisitos pendientes para el primer backtest real

1. **CPI y NFP desde BLS**: páginas guardadas por el usuario (u otra vía que el usuario autorice), su analizador
   y la cobertura 2022–hoy. Después, instalar el calendario en `trader/calendar.json`.
2. **Barras de 1 minuto Last de MNQ y MES** exportadas de NinjaTrader 8, contrato a contrato, desde 2022,
   importadas sin rechazos y contrastadas con el gráfico (`format_verified`).
3. **Decidir la política de spread** (`block` o `cost_model`), porque probablemente no habrá bid/ask histórico.
4. **Confirmar los parámetros:** ventanas, 2 ticks, 50 contratos/minuto, y si los días de FOMC se tratan con
   ORB v1 tal cual o con una ORB v2.
5. **Verificar los costes reales** (comisión, tasas de CME y NFA) de tu proveedor. Hoy son marcadores de
   posición sin verificar.
6. Solo entonces, ejecutar en este orden:
   - desarrollo con walk-forward;
   - registro de variantes;
   - **una sola vez**, la muestra final;
   - Monte Carlo de 10.000 trayectorias con el perfil B.
