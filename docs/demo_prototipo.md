# Demostración del prototipo

Pasos para ejecutar el prototipo desde un clon limpio del repositorio y qué debe salir en cada uno.

## Preparación

```bash
git clone https://github.com/salvaaGZ/marea-viva && cd marea-viva
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## 1. Del lago vacío a gold, con reintento

```bash
python prototipo.py --paso gold --reintento
```

Si no existe `datos/`, primero se ejecuta el generador (semilla 2027): 637 894 filas de una jornada, sucias a propósito. Después:

- **Bronze:** copia los doce ficheros sin tocarlos.
- **Silver:** filas aceptadas y rechazadas por motivo. Por ejemplo, 427 ventas duplicadas, 3 782 eventos duplicados y 2 772 fechas europeas convertidas.
- **Puerta de calidad:** las seis comprobaciones en OK y un aviso (76 ventas cuyo total no cuadra con sus líneas).
- **Gold:** 11 019, 560 y 2 016 filas.
- **Reintento:** la carga de ventas se repite con el mismo lote. El `MERGE` inserta 0 filas y actualiza 75 151, así que hay 75 151 ventas antes y después.

## 2. Dos preguntas sobre el lago ya construido

```bash
python prototipo.py --pregunta P4
python prototipo.py --pregunta P1
```

- **P4:** marca 3 barras, PV03 (escenario principal), PV19 y PV28. Son las tres que el generador deja con poco personal.
- **P1:** la pulsera MV-0004242 tiene 31 movimientos (recargas, compras, accesos y devolución) y termina con saldo 0,00 €.

## Comprobación desde un clon limpio

- Probado el 08/12/2026 en macOS 26.6 con Python 3.12.8: generador y lago completos en 4,3 s.
- Probado el 08/12/2026 en Windows 11 con Python 3.13.14: generador y lago completos en 8,4 s, con los mismos resultados (descargado como ZIP desde GitHub, sin Git ni entorno virtual).
