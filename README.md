# playground

Playground repository for miscellaneous scripts.

Managed with [uv](https://docs.astral.sh/uv/).

## Setup

```bash
uv sync
```

## Keep awake

Impide la suspensión de Windows con `SetThreadExecutionState`.

```bash
# Por defecto: cada 30s durante 60 min (sistema + pantalla)
uv run keep-awake

# Cada 45s durante 2 horas
uv run keep-awake --interval 45 --duration 120

# Cada 20s hasta Ctrl+C
uv run keep-awake -i 20 -d 0

# Sistema despierto pero permitiendo apagar la pantalla
uv run keep-awake --allow-display-off
```

## Tapa en marcha

Icono junto al reloj. Cerrar la tapa sigue suspendiendo el equipo hasta que eliges una duración. Durante ese rato la pantalla se apaga al cerrar la tapa y el equipo sigue en marcha. Al abrir la tapa, al cumplirse el tiempo o al cancelar, vuelve el comportamiento anterior. Si el tiempo se cumple con la tapa todavía cerrada, el equipo se suspende. Como mitigación térmica rápida, mientras está activo limita temporalmente el máximo de CPU al 80% y luego restaura el valor original.

Arranca con Windows. También se puede abrir a mano:

```bash
uv run lid-awake
```
