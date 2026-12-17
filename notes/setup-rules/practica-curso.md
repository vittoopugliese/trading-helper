# De la clase a una práctica diaria

Abrí `Hoy.bat`. En la vela resaltada, compará el cierre y la mecha con las dos líneas. Respondé antes de ver la explicación. Si algo te sorprendió, anotá qué mirarías mañana. Guardá y terminaste. Al séptimo día, abrí **Últimos 7 días** y buscá un error que se repita. Una práctica guardada equivale a una revisión, aunque no hayas operado.

La pantalla local usa las fechas y el almacenamiento de `../reformattorio/js`. Guarda el ejemplo y la respuesta en `guide[fecha].practice`, completa la decisión de demo y la revisión solo si están libres y conserva notas anteriores. Los datos se quedan en el origen del navegador. Usá el mismo navegador y la misma dirección. La versión de Firebase, el reloj y otros puertos tienen estados separados. No se leen sus claves ni se envía el journal.

## Qué se puede medir

Los nombres y tiempos apuntan a CriptoAcademy. Las ventanas y tolerancias de esta tabla son decisiones de implementación. Los ejemplos del curso usan zonas dibujadas a mano. La práctica usa por defecto 20 velas anteriores, `atas.lookback_bars`, sin incluir la evaluada. Todas las horas de mercado son UTC. La fecha de práctica es local.

| Fragmento | Medición | Límite |
|---|---|---|
| Estructura 1, 09:56 y 2, 08:24 | Comparar dos tramos de cinco velas. Retroceso si cambia el signo del movimiento, disminuye su magnitud y baja el volumen medio. El cierre confirma el cruce de nivel. | Cinco velas son una aproximación a una pierna. |
| Smart Money 2.3, 13:29 | Apertura dentro del rango previo, cierre estrictamente fuera para ruptura. Mecha fuera y cierre estrictamente dentro para barrida. | Un toque sin salir queda dentro. Salida por ambos lados, apertura exterior o regreso justo al límite tras salir quedan ambiguos. |
| 2.2, 01:35 y 2.4, 01:15 | Dos rupturas en la misma dirección con una vela intermedia dentro del rango y cierre en contra del primer movimiento. | Versión de tres velas. No determina el grado de la estructura. |
| 2.6, 13:02 | Rango positivo menor que la mediana previa y diferencia entre el mayor y el menor de los tres segmentos de la vela ≤ 15 % del rango. | Señala simetría entre cuerpo y mechas. Requiere contexto para hablar de order block. |
| 2.7, 01:03 | Después de la ruptura, la siguiente vela toca el nivel roto y cierra del lado de la ruptura. | Solo retesteo inmediato. |
| 2.8, 12:41 y 2.9, 01:09 | Sumar bid y ask por precio en las velas anteriores. POC del rango = precio de mayor volumen. En empate se elige el menor. Comprobar si la vela actual lo toca. | Solo con niveles completos del mismo conector y tick. El POC de la vela es otro dato. |
| 2.11, 05:41 | `untouched_levels` conserva los mínimos anotados sin otro mínimo posterior igual o menor. Inverso en máximos. | Un toque descarta el nivel. Esto no demuestra la existencia de stops. |
| Elliott 3.10, 01:22 y 3.11, 03:41 | `flat_check` comprueba subondas 3-3-5 y excluye triángulo en A. | Filtro de estructura anotada. No infiere la variante ni los precios objetivo. |
| 2.5, 00:45, 2.12, 03:18 y 2.13, 00:23 | `zone_check` comprueba bloque dentro del cluster dentro del POI. Para long, todo el POI debajo de liquidez y desequilibrio sin mitigar. Para short, arriba. | Requiere cinco intervalos y estado de mitigación anotados. Ausencia de evidencia devuelve `None`. |
| Elliott 3.1, 02:04 | `impulse_check` verifica alternancia, origen, separación de 4 y 1 y longitud de 3 respecto de 1 y 5. | Seis precios marcados por el usuario. Solo impulso tradicional. |
| WXY parte 1, 01:18 y WXYXZ, 01:01 | `zigzag_check` comprueba ABC en W, Y y Z si corresponde. Admite estructuras distintas en X. | Requiere etiquetas internas. El volumen por sí solo no determina el recuento. |

Para reproducir las comprobaciones manuales con ejemplos sintéticos, desde Python en la raíz del proyecto

```python
from agent.course_rules import impulse_check, zigzag_check, zone_check

impulse_check([100, 110, 106, 125, 118, 129])
zigzag_check(["ABC", "triángulo", "ABC"])
zone_check("long", dict(poi=(1, 6), cluster=(2, 5), block=(3, 4),
                        liquidity=(7, 8), imbalance=(9, 10)), unmitigated=True)
```

## Volumen y fuentes

- Binance Futures entrega volumen total y compra agresora en unidades del activo. Delta = 2 × compra agresora − volumen. El pico exige al menos 1,5 veces la media previa según `config.yaml`. Ver [campos de las velas de Binance](https://github.com/binance/binance-public-data#klines).
- El indicador instalado en ATAS envía datos a `/api/atas/ingest` cuando el gráfico HYPEUSDT de 5 minutos tiene **Trading Helper Bridge**. La [API de ATAS](https://docs.atas.net/api/ATAS.Indicators.IndicatorCandle.html) expone los niveles. El servidor puede arrancar antes o después de abrir el gráfico. Revisá `/api/atas/status` para verificar la hora de recepción.
- **Último cierre disponible** consulta bajo demanda. Prioriza la última vela cerrada de ATAS, luego pide Binance y recurre a datos locales si falla. La práctica diaria usa históricos aunque haya conexión. El detalle por precio, absorción, interés abierto y cambios intravela se obtienen del puente. Ver [umbrales anteriores](datos-requeridos.md). Las liquidaciones, DOM y grandes operaciones permanecen en el cockpit, fuera de la clasificación del curso.
- La comparación empareja símbolo, temporalidad, conector BinanceFutures y hora de apertura UTC. En HYPE 5m, 505 de 506 pares difieren menos de 0,01 en volumen y delta. Excepción del 12 de octubre de 2026 a las 23:55 UTC. ATAS y Binance pueden tener distinta granularidad de precios. Se conservaron ambas clasificaciones.

## Reproducir y auditar

```powershell
.venv\Scripts\python.exe -m scripts.course_review --inventory-only
.venv\Scripts\python.exe -m scripts.course_review
.venv\Scripts\python.exe -m scripts.course_review --symbol BTCUSDT --tf 5m
```

En `reports/backtests/course/`, `videos.json` lista transcripciones completas, fragmentos vinculados y minutos candidatos a revisar. Las palabras clave ayudan a localizar el audio. Los archivos nuevos quedan pendientes de interpretación hasta revisar el ejemplo y probar su traducción. Se ignoran archivos a medio escribir.

Cada carpeta por símbolo y marco tiene `summary.json`, `binance.csv` y, cuando hay datos, `atas.jsonl`. El script reconstruye 5m o 15m desde la caché de 1m, descarta bloques parciales y exige continuidad. La selección diaria favorece ejemplos de las tres categorías. Su distribución no representa frecuencias del mercado. Los conteos históricos tampoco miden rentabilidad. Ninguna etiqueta modifica el watcher, el motor A+, la cuenta ni las órdenes.
