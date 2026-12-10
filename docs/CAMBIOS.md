# Registro de cambios

Cambios de este fork respecto al repositorio original. Solo simulación.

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
