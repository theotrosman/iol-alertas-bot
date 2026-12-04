#!/bin/bash
# Lo ejecuta la tarea programada. Corre el programa y, si ni siquiera pudo arrancar, avisa.
DIR="$(cd "$(dirname "$0")" && pwd)"
SALIDA="$("$DIR/.venv/bin/python" "$DIR/iol_alertas.py" 2>&1)"
CODIGO=$?
echo "$SALIDA"
# 0 = ok · 3 = error ya avisado por el propio programa · cualquier otro = no arrancó / se rompió feo
if [ $CODIGO -ne 0 ] && [ $CODIGO -ne 3 ]; then
  /usr/bin/python3 "$DIR/aviso_basico.py" "$(echo "$SALIDA" | tail -20)"
fi
