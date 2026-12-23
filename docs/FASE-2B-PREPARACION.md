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
`tradercore/officialcal.py`) a partir de 102 páginas oficiales:

- 96 de la Fed y el BEA, leídas el 23 de diciembre de 2026;
- 6 de BLS, guardadas por el usuario desde el navegador y subidas el mismo día.

Cada evento registra:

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
| CPI | bls.gov: "Schedule of Selected Releases" de cada año y la página de fechas revisadas | 59 (12 al año; el de octubre de 2025 se canceló), todos a las 08:30 ET | 2022-01-01 → 2026-12-23 |
| NFP (Employment Situation) | bls.gov: las mismas páginas | 59 (el de octubre de 2025 se canceló), todos a las 08:30 ET | 2022-01-01 → 2026-12-23 |

Con las seis páginas de BLS, el calendario **cubre ya los seis tipos obligatorios del 1 de enero de 2022 al 9 de
diciembre de 2026**. A partir del 10 de diciembre de 2026 sigue bloqueando todo, porque la página de la Fed no
está actualizada más allá de esa fecha.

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

### BLS (CPI y NFP)

bls.gov responde 403 a la lectura automatizada, así que **no se eludió**: el usuario guardó las páginas desde su
navegador.

- **Las seis páginas:** el calendario anual "Schedule of Selected Releases" de 2022 a 2026, y "Revised news
  release dates following the 2025 and 2026 lapses in appropriations" (última modificación: 12 de febrero
  de 2026).
- **Sus direcciones:** las confirman los enlaces de imprimir y de comentarios que lleva cada página
  (`/schedule/<año>/home.htm`).
- **El contenido está en inglés.** Solo los nombres de archivo estaban traducidos.
- **Qué se exige de cada página:**
  - el título "Schedule of Selected Releases <año>";
  - la nota "All times on calendar are Eastern Time";
  - que el día de la semana de cada fila coincida con su fecha;
  - que cada fila sea del año de su página.

  Solo cuentan "Consumer Price Index for …" y "Employment Situation for …". "Employment Situation of Veterans"
  no cuenta.
- **Comprobación cruzada.** Las páginas anuales ya incluyen las fechas corregidas, y el constructor las contrasta
  con la página de fechas revisadas. Si una fecha aparece movida en esa página pero sigue en el calendario, o al
  revés, el constructor da error. En este caso las dos coinciden:

| Publicación | Fecha prevista | Resultado |
|---|---|---|
| NFP septiembre 2025 | 03-10-2025 | Movido al 20-11-2025 |
| NFP octubre 2025 | 07-11-2025 | **Cancelado** |
| CPI octubre 2025 | 13-11-2025 | **Cancelado** |
| NFP noviembre 2025 | 05-12-2025 | Movido al 16-12-2025 |
| CPI noviembre 2025 | 10-12-2025 | Movido al 18-12-2025 |
| NFP enero 2026 | 06-02-2026 | Movido al 11-02-2026 (cierre de 2026) |
| CPI enero 2026 | 11-02-2026 | Movido al 13-02-2026 |

Las fechas previstas que no se celebraron están en `schedule_changes` y no bloquean. El CPI de septiembre de
2025 figura el 24 de octubre de 2025. La página de fechas revisadas no lo menciona, así que su fecha original no
se registra (no se inventa).

Límite de esta evidencia: para BLS la fecha procede del **calendario oficial actualizado por BLS**, no de cada
comunicado publicado, como sí ocurre con la Fed y el BEA. Cada evento lo indica en `evidence.basis`.

### Cómo se reconstruye

```bash
python3 trader-prop/prop.py calendar build --manifest <carpeta>/manifest.json --out trader/calendar.json
python3 trader-prop/prop.py calendar status
```

`manifest.json` enumera cada página guardada con su `file`, `url`, `role` (`fomc_calendar`, `fed_release`,
`bea_archive`, `bea_schedule`, `bea_pdf_text`, `bls_schedule` o `bls_revised`) y `retrieved_at`. Para los PDF del BEA se usa su texto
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
| Calendario económico de los seis tipos | **Imprescindible** (ya construido) | Sin cobertura completa no hay entradas; cubre del 1-1-2022 al 9-12-2026 |

## 3. Parámetros propuestos y su justificación

No se ha cambiado ningún límite de riesgo. Estos valores ya están en el código como propuesta; el usuario debe
confirmarlos **antes** de mirar los resultados.

### Ventanas macroeconómicas (minutos sin entradas nuevas)

| Evento | Antes | Después | Hora oficial | Efecto sobre ORB v1 (entradas 09:46–11:00) |
|---|---|---|---|---|
| Decisión del FOMC | 60 | 90 | 14:00 ET (verificada en las 40 de 2022–2026) | No bloquea entradas, pero **una operación abierta a las 10:00 sigue abierta a las 14:00** |
| Actas del FOMC | 15 | 30 | 14:00 ET (verificada en las 40) | Igual que la decisión: afecta a posiciones abiertas, no a entradas |
| CPI | 30 | 30 | 08:30 ET (las 59 de 2022–2026) | A las 08:30, la ventana termina a las 09:00, antes de la apertura. Su efecto llega a través del rango de apertura (filtro de 8 a 400 ticks) |
| NFP | 30 | 30 | 08:30 ET (las 59 de 2022–2026) | Igual que el CPI |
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
- **No se ha medido el spread real** porque no hay cotizaciones. Decisión del usuario (23-12-2026): la política
  `cost_model` se permite **solo en backtests exploratorios** cuando falten datos bid/ask (véase el punto 4).

### Liquidez: 50 contratos por minuto en cada uno de los 5 minutos anteriores a la señal

- La orden máxima del perfil B es de 3 MNQ o 2 MES. Con 50 contratos por minuto, la orden es como mucho el 6 %
  del volumen de cualquiera de esos minutos.
- Es sobre todo un **control de calidad de datos**: detecta sesiones finas, festivos o datos congelados. Un
  minuto sin barra cuenta como volumen 0.
- No está calibrado. Se propone fijarlo con los días de desarrollo (por ejemplo, el percentil 1 del volumen de
  09:40–11:00) y congelarlo antes de usar la muestra final.

## 4. Preparación del primer backtest (decisiones del 23 de diciembre de 2026)

Decisiones del usuario:

- conservar ORB v1 sin cambios y crear ORB v2 para compararlas;
- mantener provisionalmente las ventanas, los 2 ticks y los 50 contratos por minuto;
- permitir `cost_model` solo en backtests exploratorios;
- conservar el perfil B y sus límites.

### Calendario instalado y comprobado

- `trader/calendar.json` está instalado. Es local y está fuera de Git.
- `prop.py calendar verify` sale **OK**:
  - los seis tipos están cubiertos del 2022-01-01 al 2026-12-09;
  - fuera de ese rango, toda entrada nueva queda bloqueada;
  - cada una de las 315 publicaciones dentro de la cobertura bloquea a su hora, tanto en la vista del calendario
    final como en la del backtest;
  - 200 días sin publicaciones se permiten a las 10:00.

### Sin información futura por las revisiones del calendario

El calendario final sabe cosas que un operador no sabía en su momento: que el NFP del 3 de octubre de 2025 se
movería al 20 de noviembre, o que el CPI del 13 de noviembre se cancelaría. Si el backtest usara solo las fechas
finales, podría operar un día que, en su momento, estaba marcado como día de publicación.

Solución (`econcal.as_known`, la usa siempre `prop.py backtest`):

- **Toda fecha y hora para la que una publicación estuvo programada sigue bloqueando**, aunque después se moviera
  o se cancelara.
- **Si la hora original no consta** en las fuentes, se bloquea el día entero. Es el caso de las 7 fechas
  originales de BLS: la página de fechas revisadas solo da la hora de la fecha nueva.
- Esta vista solo puede **quitar** operaciones, nunca añadirlas (hay una prueba para ello). La cobertura no
  cambia.

Las 13 fechas originales que bloquean de más en el backtest:

| Fecha | Tipo | Hora bloqueada |
|---|---|---|
| 2025-10-03 | NFP | día entero |
| 2025-10-30 | GDP | 08:30 |
| 2025-10-31 | PCE | 08:30 |
| 2025-11-07 | NFP | día entero |
| 2025-11-13 | CPI | día entero |
| 2025-11-26 | GDP | 08:30 |
| 2025-11-26 | PCE | 10:00 |
| 2025-12-05 | NFP | día entero |
| 2025-12-10 | CPI | día entero |
| 2025-12-19 | GDP | 08:30 |
| 2025-12-19 | PCE | 10:00 |
| 2026-02-06 | NFP | día entero |
| 2026-02-11 | CPI | día entero |

Límites conocidos de esta comprobación:

- Del BEA solo hay calendario original (PDF) de 2024 y 2025. En 2022, 2023 y 2026 todas las publicaciones de PIB
  y PCE fueron a las 08:30, salvo el PCE del 22-01-2026 a las 10:00, que no tiene PDF original.
- El CPI de septiembre de 2025 (publicado el 24-10-2025) no figura en la página de fechas revisadas, así que su
  fecha original no consta.
- Ninguno de estos casos puede afectar a una entrada de ORB, que empieza a las 09:46: una publicación de las 08:30
  con ventana de 30 minutos termina a las 09:00.

### ORB v1 y ORB v2

- **ORB v1** no cambia: `strategies/orb-v1.json`, SHA-256 `c9e348314d47a90c…`, igual que en el commit `22e66cf`.
  Una prueba lo comprueba.
- **ORB v2** (`strategies/orb-v2.json`) tiene las mismas reglas y los mismos números, más un filtro de día: **no
  opera en un día con decisión de tipos del FOMC**. En el backtest también cuenta una fecha de FOMC originalmente
  programada.
- Motivo: ORB mantiene la posición hasta las 15:55, y el comunicado de las 14:00 cae dentro de ella. Sin
  calendario, ORB v2 no opera, porque no puede saber si es día de FOMC.
- Uso: `prop.py backtest --spec orb-v2 ...`.
- Las dos versiones se registran como **dos variantes sobre los mismos datos**, y el Sharpe deflactado lo tiene en
  cuenta.

### `cost_model`, solo exploratorio, y costes superiores

- Con `--policy cost_model`, el resultado lleva la marca **EXPLORATORY**: el spread no se comprobó y se cobró el
  del modelo de costes.
- **La muestra final rechaza `cost_model` con datos reales.**
- En el simulador de órdenes (la ruta), **`cost_model` está bloqueado**: si `trader/config.json` lo pidiera, toda
  entrada nueva se bloquea con ese motivo, y una señal sin bid/ask se bloquea siempre. Las órdenes de cierre que
  reducen riesgo no pasan por esta comprobación y siguen siendo solo de reducción.
- Los resultados con `cost_model` se marcan como **EXPLORATORY ESTIMATE** en la salida, en el archivo de trades
  (`"estimate": true`) y en `prop.py compare` si se usa ese archivo.
- Cada backtest muestra los costes estimados por contrato (ida y vuelta) y los recalcula con costes superiores
  sobre **las mismas operaciones**. Los costes no cambian ninguna decisión, solo el R neto.

| Escenario | MNQ | MES |
|---|---|---|
| Estimado, perfil B (sin verificar): comisiones 0,50 + 0,50; tasas 0,52 por lado; spread 1 tick y deslizamiento 2 ticks por lado | 5,04 USD | 9,54 USD |
| Spread +1 tick por lado | 6,04 | 12,04 |
| Deslizamiento +1 tick por lado | 6,04 | 12,04 |
| Deslizamiento +2 ticks por lado | 7,04 | 14,54 |
| Comisiones y tasas ×1,5 | 6,06 | 10,56 |
| Todo junto: spread +1, deslizamiento +2, comisiones ×2 | 10,08 | 19,08 |

Además se indica cuántos ticks extra por lado borran la ventaja. Si un solo tick extra deja el R neto medio en
cero o por debajo, el resultado se marca **COST-FRAGILE**.

Guía para principiantes de NinjaTrader 8 en Windows: `docs/GUIA-NINJATRADER-PRINCIPIANTES.md`.

## 5. Requisitos pendientes para el primer backtest real

1. ~~Instalar el calendario~~: hecho y comprobado (punto 4).
2. **Barras de 1 minuto Last de MNQ y MES** exportadas de NinjaTrader 8, contrato a contrato, desde 2022,
   importadas sin rechazos y contrastadas con el gráfico (`format_verified`).
3. **Bid/ask para el backtest definitivo.** `cost_model` solo vale para explorar, así que el definitivo necesita
   cotizaciones. Si tu conexión no las da (es lo más probable con la de NinjaTrader), hay que decidir: conseguirlas
   de otra fuente (con coste, solo con tu autorización) o aceptar otra regla para el definitivo.
4. **Parámetros:** confirmados provisionalmente (ventanas, 2 ticks, 50 contratos por minuto); ORB v1 y ORB v2
   preparadas. Fijarlos de forma definitiva antes de la muestra final.
5. **Verificar los costes reales** (comisión, tasas de CME y NFA) de tu proveedor. Hoy son marcadores de
   posición sin verificar.
6. Solo entonces, ejecutar en este orden:
   - desarrollo con walk-forward;
   - registro de variantes;
   - **una sola vez**, la muestra final;
   - Monte Carlo de 10.000 trayectorias con el perfil B.
