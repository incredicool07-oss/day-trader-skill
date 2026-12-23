# Guía para principiantes: históricos de MNQ y MES con NinjaTrader 8 en Windows

Objetivo: conseguir **barras de 1 minuto** (y ticks, si tu conexión los da) de los futuros micro **MNQ** (Nasdaq-100) y
**MES** (S&P 500), desde enero de 2022, y pasarlas a este proyecto para el backtest.

Reglas de esta guía:

- **Coste 0 USD.** No compres datos, suscripciones ni cuentas. Si NinjaTrader te pide pagar algo para descargar,
  detente y avísame.
- **No conectes ningún bróker con dinero real.** Usa solo la conexión de datos que ya tengas.
- **No subas los archivos de datos a GitHub.** Son grandes y son tuyos.

Lo que dice aquí sobre los menús de NinjaTrader sale de su guía de ayuda oficial (NinjaTrader 8 Help Guide:
"Historical Data", "Downloading", "Exporting", "Importing", "Data by Provider", "Merge Policy", "Instruments" y
"Connecting"), consultada el 23 de diciembre de 2026. Lo que no he podido comprobar está marcado como tal.

---

## Antes de empezar: tres conceptos

1. **Un futuro tiene vencimiento.** No existe "el MNQ" sin más, sino un contrato por trimestre: marzo, junio,
   septiembre y diciembre. NinjaTrader los nombra así: `MNQ 03-22` es el de marzo de 2022 y `MES 12-26` el de
   diciembre de 2026.
2. **Cada día se opera el contrato "principal"** (el más cercano a vencer). Unos días antes del vencimiento se
   pasa al siguiente, lo que se llama *rollover*. Por eso hay que descargar **varios contratos**, uno por trimestre.
3. **NinjaTrader no vende datos: los recibe de tu conexión** (la propia de NinjaTrader, un bróker o un proveedor de
   datos). Lo que puedas descargar, y desde qué fecha, depende de esa conexión. Según la tabla oficial "Data by
   Provider", la conexión de NinjaTrader ofrece histórico de minutos y de ticks, pero **no** histórico de bid/ask.

---

## Paso 1. Abrir NinjaTrader 8 y conectarse

1. Abre **NinjaTrader 8** e inicia sesión con tu usuario. Se abre la ventana principal, llamada **Control Center**.
2. En el menú **Connections** del Control Center, elige tu conexión de datos y espera a que aparezca como conectada.
   - Si solo tienes una cuenta de simulación, úsala. No hace falta dinero real.

## Paso 2. Que cada archivo contenga un solo contrato

NinjaTrader puede unir varios contratos en una serie continua, ajustando o no los precios. Aquí lo necesitamos
**sin unir**, para no mezclar precios de meses distintos.

1. En el Control Center, abre **Tools → Settings** y la categoría **Market data**.
2. Busca **Merge policy** y elige **Do not merge** ("no unir").
3. Guarda los cambios.

La guía oficial dice que, con la descarga, las otras dos opciones cambian de contrato en cada rollover. Con *Do not
merge* solo se descarga el contrato elegido.

## Paso 3. Comprobar que el instrumento existe

1. Abre **Tools → Instruments**.
2. Busca **MNQ** y **MES**. NinjaTrader trae una base de datos de instrumentos que actualiza al arrancar.

Si no aparecen, avísame antes de crear nada a mano.

## Paso 4. Descargar el histórico

1. Abre **Tools → Historical Data…** Se abre la ventana *Historical Data*.
2. Ve a la sección **Download**.
3. Para **cada contrato** de la tabla de abajo:
   - **Instrument:** escribe el contrato, por ejemplo `MNQ 03-22`.
   - **Start Date** y **End Date:** las de la tabla. Ya llevan unos días de margen.
   - **Interval:** **Minute**. Si tu conexión lo permite, repite luego con **Tick**.
   - **Data Type:** **Last** (las operaciones realizadas).
   - Pulsa **Download** y espera al mensaje de estado.

Aviso de la guía oficial: si ya tienes datos de un instrumento y pides un rango más antiguo del que ofrece tu
proveedor, puedes perder los datos que tenías guardados de esas fechas. Si ya tienes datos, **no pidas fechas
anteriores a las que da tu proveedor**.

**No he podido comprobar** hasta qué fecha llega el histórico de tu conexión. Si no llega a 2022, lo veremos en el
paso 6.

### Contratos a descargar (los mismos meses para MNQ y MES)

La columna "Contrato principal" sale de la regla de rollover de este proyecto, la misma que usa el backtest para
quedarse con un solo contrato cada día.

| Contrato NinjaTrader | Contrato principal | Start Date | End Date |
|---|---|---|---|
| `MNQ 03-22` / `MES 03-22` | 01-01-2022 → 09-03-2022 | 15-12-2021 | 18-03-2022 |
| `MNQ 06-22` / `MES 06-22` | 10-03-2022 → 08-06-2022 | 24-02-2022 | 17-06-2022 |
| `MNQ 09-22` / `MES 09-22` | 09-06-2022 → 07-09-2022 | 26-05-2022 | 16-09-2022 |
| `MNQ 12-22` / `MES 12-22` | 08-09-2022 → 07-12-2022 | 25-08-2022 | 16-12-2022 |
| `MNQ 03-23` / `MES 03-23` | 08-12-2022 → 08-03-2023 | 24-11-2022 | 17-03-2023 |
| `MNQ 06-23` / `MES 06-23` | 09-03-2023 → 07-06-2023 | 23-02-2023 | 16-06-2023 |
| `MNQ 09-23` / `MES 09-23` | 08-06-2023 → 06-09-2023 | 25-05-2023 | 15-09-2023 |
| `MNQ 12-23` / `MES 12-23` | 07-09-2023 → 06-12-2023 | 24-08-2023 | 15-12-2023 |
| `MNQ 03-24` / `MES 03-24` | 07-12-2023 → 06-03-2024 | 23-11-2023 | 15-03-2024 |
| `MNQ 06-24` / `MES 06-24` | 07-03-2024 → 12-06-2024 | 22-02-2024 | 21-06-2024 |
| `MNQ 09-24` / `MES 09-24` | 13-06-2024 → 11-09-2024 | 30-05-2024 | 20-09-2024 |
| `MNQ 12-24` / `MES 12-24` | 12-09-2024 → 11-12-2024 | 29-08-2024 | 20-12-2024 |
| `MNQ 03-25` / `MES 03-25` | 12-12-2024 → 12-03-2025 | 28-11-2024 | 21-03-2025 |
| `MNQ 06-25` / `MES 06-25` | 13-03-2025 → 11-06-2025 | 27-02-2025 | 20-06-2025 |
| `MNQ 09-25` / `MES 09-25` | 12-06-2025 → 10-09-2025 | 29-05-2025 | 19-09-2025 |
| `MNQ 12-25` / `MES 12-25` | 11-09-2025 → 10-12-2025 | 28-08-2025 | 19-12-2025 |
| `MNQ 03-26` / `MES 03-26` | 11-12-2025 → 11-03-2026 | 27-11-2025 | 20-03-2026 |
| `MNQ 06-26` / `MES 06-26` | 12-03-2026 → 10-06-2026 | 26-02-2026 | 19-06-2026 |
| `MNQ 09-26` / `MES 09-26` | 11-06-2026 → 09-09-2026 | 28-05-2026 | 18-09-2026 |
| `MNQ 12-26` / `MES 12-26` | 10-09-2026 → 09-12-2026 | 27-08-2026 | 18-12-2026 |

Son 20 contratos por instrumento: **40 descargas** de minutos (y otras 40 si también bajas ticks). El calendario
económico cubre hasta el 09-12-2026, así que no hace falta nada posterior.

## Paso 5. Exportar a archivos de texto

1. En la misma ventana *Historical Data*, ve a la sección **Export**.
2. Para cada contrato:
   - **Instrument:** el contrato, por ejemplo `MNQ 03-22`.
   - **Interval:** **Minute** (y luego **Tick**, si lo descargaste).
   - **Data Type:** **Last**. Si aparecen **Bid** y **Ask**, expórtalos también: sirven para medir el spread.
   - **Start Date / End Date:** las mismas de la tabla.
   - Pulsa **Export** y elige carpeta y nombre.
3. **Nombre del archivo.** Ponle el nombre del instrumento seguido del tipo de dato, como indica la guía oficial:
   - `MNQ 03-22.Last.txt` (minutos);
   - `MNQ 03-22 tick.Last.txt` (ticks);
   - `MNQ 03-22.Bid.txt` y `MNQ 03-22.Ask.txt`.

   Guarda minutos y ticks en carpetas distintas para no confundirlos.

Según la guía oficial, **la exportación usa la hora UTC y marca cada barra con su hora de cierre**. Por eso al
importar se indica `--tz UTC --stamp end`.

**No abras ni guardes los archivos con Excel**: puede cambiar los separadores y el formato de las fechas. Para
mirarlos, usa el Bloc de notas.

## Paso 6. Comprobar lo descargado

1. Abre un archivo con el Bloc de notas. Una línea de minutos se ve así (precios inventados, solo de ejemplo):
   `20220103 143100;16320.25;16325.50;16318.00;16322.75;412`
   - fecha (aaaammdd);
   - hora UTC (hhmmss);
   - apertura, máximo, mínimo, cierre y volumen, separados por `;`.
2. Mira la **primera fecha** del archivo. Si un contrato de 2022 empieza mucho más tarde de lo pedido, tu conexión
   no tiene ese histórico. Anótalo y avísame: **no compres nada para completarlo**.
3. Abre un gráfico de 1 minuto del mismo contrato en NinjaTrader, elige un día y compara tres o cuatro barras con
   el archivo. Recuerda que el archivo está en UTC: las 09:31 de Nueva York son las 14:31 UTC en invierno y las
   13:31 UTC en verano.

Este paso permite marcar el formato como verificado.

## Paso 7. Pasar los archivos a este proyecto

Copia los `.txt` a una carpeta nueva `trader\datos` del proyecto. Todo lo que hay en `trader\` (salvo la
configuración) está excluido de Git, así que no se subirá a GitHub. Abre la consola de Windows (*cmd*) en la
carpeta del proyecto. Según cómo esté instalado Python, el comando será `python`, `py` o `python3`. Para cada archivo
de minutos:

```bat
python trader-contracts\data.py import-nt --file "trader\datos\MNQ 03-22.Last.txt" --tz UTC --stamp end ^
    --provider "<nombre de tu conexión de datos>" --out trader\datos\MNQ-03-22.json
```

En Windows (cmd) el salto de línea se escribe con `^`; también puedes ponerlo todo en una sola línea. Si
exportaste ticks con Bid y Ask:

```bat
python trader-contracts\data.py import-nt --file "trader\datos\MNQ 03-22 tick.Last.txt" --tz UTC ^
    --bid "trader\datos\MNQ 03-22.Bid.txt" --ask "trader\datos\MNQ 03-22.Ask.txt" --provider "<conexión>" --out trader\datos\MNQ-03-22-ticks.json
```

En el backtest usa **o** el archivo de minutos **o** el de ticks de cada contrato, nunca los dos a la vez: serían
las mismas barras repetidas, y el backtest rechaza las repeticiones.

- Si un archivo tiene errores, se rechaza entero y va a cuarentena con el motivo. Nada se repara ni se rellena.
- El nombre del archivo ya indica el contrato (`MNQ 03-22` → `MNQH22`). El backtest se queda cada día solo con el
  contrato principal.

Cuando estén los 20 archivos de un instrumento, el backtest se lanza con todos ellos (`--bars` repetido). **Ese
paso lo haremos juntos, con tu autorización**: primero la parte de desarrollo, y la muestra final una sola vez.

## Qué datos son imprescindibles y cuáles opcionales

| Dato | ¿Hace falta? |
|---|---|
| Minutos **Last** de MNQ y MES, 2022 → 09-12-2026, con volumen | **Imprescindible** |
| Ticks **Last** | Opcional (sirven para contrastar las barras) |
| **Bid/Ask** (ticks) | **Necesarios para el backtest definitivo**: sin ellos el spread no se comprueba y solo se puede hacer un backtest **exploratorio** (`--policy cost_model`) |
| Sesión nocturna, barras diarias | No hacen falta |

## Si algo no sale

- **No aparece Tick o Bid/Ask en Export:** tu conexión no los ha dado. Es normal con la conexión de NinjaTrader;
  sigue solo con minutos.
- **La descarga se queda vacía:** comprueba que estás conectado (paso 1), que el contrato está bien escrito y que
  la *merge policy* es *Do not merge*.
- **NinjaTrader pide una suscripción de pago:** detente. El presupuesto es 0 USD.
