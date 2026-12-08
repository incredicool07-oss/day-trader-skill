# Fase 0: cimientos (completada el 8 de diciembre de 2026)

Todo en simulación. Ningún componente de esta fase usa la red, habla con un
bróker ni ejecuta órdenes. Software educativo, no asesoramiento financiero.

## Qué se ha construido

### `trader-core/` (biblioteca común, sin `SKILL.md`)

| Módulo | Qué hace |
| --- | --- |
| `contracts.py` | Especificaciones de MNQ y MES (prioritarios), NQ y ES; aritmética exacta de ticks con `Decimal`; rechazo de precios fuera de la rejilla de 0,25; redondeo explícito y conservador; meses H/M/U/Z, vencimiento (tercer viernes), fecha de rollover (segundo jueves) y contrato activo en cada fecha; ruta de acciones (0,01 $ por acción) |
| `session.py` | Semana de CME Globex en hora de Nueva York: abierto de domingo 18:00 a viernes 17:00, pausa diaria de 17:00 a 18:00, fecha de sesión (desde las 18:00 cuenta para el día siguiente), horario regular 9:30 a 16:00. Los festivos y cierres anticipados de EE. UU. se marcan como "no verificados" y no se opera en ellos. Años sin calendario (2028 en adelante): no operables |
| `data.py` | Etiqueta de procedencia obligatoria: sintético, histórico, con retraso o tiempo real. Huella SHA-256 de cada conjunto. Validación de velas. Control de datos caducados. **Los datos sintéticos se rechazan como prueba de rentabilidad**, también si se mezclan con otros (la etiqueta se hereda) |
| `safety.py` | Escritura atómica, bloqueo de ficheros, identificador determinista de orden, registro de órdenes encadenado por hashes que rechaza duplicados y congela la cuenta ante una orden sin respuesta, cortacircuitos y parada de emergencia |
| `risk.py` | Tamaño de posición sobre el drawdown restante: nivel de liquidación (estático, trailing al cierre o trailing intradía, con bloqueo), límite diario, riesgo ya abierto, presupuesto por operación, comisiones y deslizamiento, máximo de contratos. Cada decisión lleva su desglose y un `inputs_sha256` |

### Skill `trader-contracts`

`contracts.py spec | front | session | risk`. Consultas de contratos, sesión
y riesgo por contrato antes de costes.

### Skill `trader-prop`

`prop.py init | status | size | record | close-day | kill`. Tres cuentas
simuladas independientes de 50.000 $ (fondeo directo, plantilla genérica), con
estado separado por cuenta en `trader/state/prop/`.

### Configuración guardada

- `trader/accounts.json`: las tres cuentas, `"mode": "simulation"`.
- `trader/config.json`: sin cambios (paper, sin opciones, margen ni cortos).

## Cómo se decide el tamaño (ejemplo verificable)

Cuenta nueva de la plantilla: saldo 50.000 $, drawdown trailing al cierre de
2.000 $, límite diario de 1.000 $.

```
liquidación        = 50.000 - 2.000                 = 48.000
drawdown restante  = 50.000 - 48.000                = 2.000
límite diario      = 1.000 (más estricto)
colchón            = min(2.000, 1.000) - 0          = 1.000
presupuesto        = min(1.000 x 10 %, 200)          = 100,00

MNQ compra 21000,25, stop 20990,25
  40 ticks x 0,50 = 20,00 + deslizamiento 2 ticks 1,00 + comisión 1,00 = 22,00 por contrato
  floor(100,00 / 22,00) = 4 contratos -> 88,00 $ en el stop
  = 4,40 % del drawdown restante (0,17 % del nominal)
```

Repetible con:
`python3 trader-prop/prop.py --now "2026-12-08 10:00" size MNQ --side buy --entry 21000.25 --stop 20990.25`

## Protecciones

| Riesgo | Protección |
| --- | --- |
| Corte a mitad de escritura | Escritura atómica (fichero temporal, `fsync`, renombrado) |
| Dos procesos a la vez | Bloqueo exclusivo; un bloqueo antiguo se notifica, no se rompe |
| Fichero de estado dañado | Error inmediato; nunca se reinicia en silencio |
| Orden duplicada por reintento | Identificador determinista: la misma orden el mismo día en la misma cuenta se rechaza |
| Desconexión sin respuesta | La orden pasa a "desconocida" tras el tiempo límite y congela su cuenta hasta conciliarla |
| Registro manipulado | Cadena de hashes: una línea editada o eliminada se detecta |
| Errores repetidos | Cortacircuitos tras 3 errores seguidos; solo una persona lo restablece, con motivo |
| Cualquier anomalía | Parada de emergencia (`kill on`), se desactiva solo con un motivo |
| Datos viejos | `check_fresh` rechaza velas que cerraron hace más del límite |
| Datos inventados | Los sintéticos no sirven como prueba de rentabilidad ni para decisiones en vivo |

## Pruebas

| Conjunto | Pruebas | Resultado |
| --- | --- | --- |
| Originales (12 ficheros) | 315 | Todas en verde |
| `test_core_contracts` | 16 | En verde |
| `test_core_session` | 13 | En verde |
| `test_core_data` | 13 | En verde |
| `test_core_safety` | 16 | En verde |
| `test_core_risk` | 20 | En verde |
| `test_prop` | 13 | En verde |
| `test_phase0_repo` | 10 | En verde |
| **Total** | **416** | **En verde con Python 3.11, 3.12 y 3.13** |

Todas offline. Los valores esperados de riesgo están calculados a mano en los
comentarios de las pruebas.

## Limitaciones pendientes

1. **Reglas de fondeo genéricas.** La plantilla no corresponde a ninguna firma.
   Hay que sustituirla por las reglas publicadas de las firmas que elijas.
2. **Comisiones y deslizamiento supuestos** (1,00 $ y 2 ticks por micro).
3. **Festivos del CME no verificados**: se bloquean en lugar de adivinar sus horarios.
   Calendario cargado solo para 2026 y 2027.
4. **Rollover por convención** (segundo jueves). No se mira el volumen real.
5. **Python 3.8** comprobado solo de forma estática (no hay intérprete 3.8 en el entorno).
6. **El registro de órdenes no detecta que se borre la última línea** (la cadena de
   hashes detecta ediciones y borrados intermedios). Se resolverá con un ancla
   externa en la fase 4.
7. **Drawdown trailing intradía**: necesita que se le pase el pico de equity;
   el cálculo automático llega con el bróker simulado (fase 4).
8. **Sin conexión de datos en este entorno**: la red bloquea Yahoo y demás fuentes.
9. Las 11 skills originales todavía no usan `trader-core`: se adaptan en la fase 1.
