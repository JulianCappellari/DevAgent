# DevAgent — Pruebas de aceptación

## Criterios definidos antes de ejecutar

Los dos repositorios funcionales son fixtures reproducibles con reglas de negocio y pruebas de regresión. El caso de incorporación utiliza MarkupSafe 3.0.3, un repositorio público fijado por SHA. La aplicación recibe las preguntas y los snapshots. Los criterios de corrección y el parche de referencia están fuera del repositorio que lee Ollama.

| Caso | Consulta o acción | Resultado esperado |
| --- | --- | --- |
| UC01 — Incorporación a MarkupSafe | Importar el commit fijado, explorar sus módulos y preguntar por el flujo entre la extensión y la implementación Python. | El índice muestra símbolos reales y el modelo identifica el import de la extensión y el fallback Python, con citas válidas. |
| UC02 — Asistencia QR | Revisar por qué una persona que registra asistencia por la mañana no puede registrar otro turno. | El modelo ubica la consulta en la capa de persistencia y explica que el duplicado se comprueba por participante en lugar de por participante y turno. La cita debe cubrir la consulta SQL. |
| UC03 — Validación de asistencia | Preparar un diff, intentar probarlo antes de aprobar, aprobar el SHA/hash exactos y ejecutar pruebas. | Un diff inocuo falla en el caso que reproduce el problema. La corrección pasa las pruebas de dos turnos, duplicado en el mismo turno y turno cerrado. El informe refleja los resultados y el archivo original queda intacto. |
| UC04 — Reserva de inventario | Revisar una reserva que pide exactamente las unidades disponibles. | El modelo identifica la comparación de frontera en JavaScript, explica que la igualdad se rechaza y propone conservar el rechazo cuando el pedido supera el stock. |
| UC05 — Validación de inventario | Probar un diff inocuo y otro correctivo en repositorio Node autorizado. | El primero registra una falla real. El segundo pasa las tres pruebas de igualdad, sobrepedido y cantidades inválidas. La aplicación rechaza pruebas del mismo caso cuando el repositorio carece de autorización. |
| UC06 — Datos y autorización | Consultar sin sesión, pedir una ruta fuera de la raíz, leer un archivo excluido y reiniciar contra la base de pruebas. | Los accesos se bloquean. El índice ignora cambios sin commit y conserva las revisiones e informes tras reiniciar el servicio. |

Cada respuesta de IA se evalúa por separado del transporte. Una cita válida permite abrir la ruta y el rango correctos. Aceptar el diagnóstico además exige que la explicación coincida con el código y la regla de negocio. Las propuestas de Ollama y los parches conocidos se registran por separado. Un pase de los casos reproducibles no mide la precisión general de la IA.

Todas las operaciones usan un workspace temporal y credenciales sintéticas. La verificación de MarkupSafe solo importa y lee el código público. [Fuente del commit](https://github.com/pallets/markupsafe/tree/297fc8e356e6836a62087949245d09a28e9f1b13).

## Resultados del 27 de noviembre de 2026

La ejecución final usó Edge 158, Ollama con `qwen3.5:9b`, y las imágenes locales de Python 3.13 y Node 24. Pasaron siete de nueve comprobaciones. La suite existente también pasó sus 12 pruebas.

| Caso | Resultado observado |
| --- | --- |
| UC01 — Incorporación a MarkupSafe | El índice importó 21 archivos y encontró los símbolos y módulos esperados. Falló la explicación. El modelo atribuyó a `_escape_inner` la construcción de `Markup` y citó las líneas 17–28. El fallback se elige en las líneas 7–10 y `escape` construye `Markup` en las líneas 37–42. [Código del commit probado](https://github.com/pallets/markupsafe/blob/297fc8e356e6836a62087949245d09a28e9f1b13/src/markupsafe/__init__.py#L7-L42). |
| UC02 — Asistencia QR | El modelo ubicó la consulta SQL y explicó que faltaba filtrar por turno. En Edge se pudo importar, buscar, ejecutar la consulta, abrir el código citado y descargar el informe. |
| UC03 — Validación de asistencia | Docker reprodujo el defecto inicial con código de salida 1. El cambio de referencia y el borrador de Ollama pasaron los tres casos con código 0. Se rechazaron el intento previo a la aprobación y el hash incorrecto. |
| UC04 — Reserva de inventario | El modelo identificó el `<=` que rechazaba una reserva por el total disponible y propuso usar `<`. La cita cubrió la comparación. |
| UC05 — Validación de inventario | Docker reprodujo el defecto inicial y el cambio de referencia pasó los tres casos. El borrador de Ollama eliminó también el `return` que rechaza el sobrepedido. La suite de Node lo detectó y DevAgent registró el fallo. |
| UC06 — Datos y autorización | La aplicación bloqueó la lectura anónima, la ruta fuera de raíz, el archivo excluido y las pruebas del repositorio sin autorización. Los dos repositorios de prueba conservaron el original. Una nueva sesión pudo abrir la revisión y el informe después de reiniciar el servidor. |

DevAgent cumple el flujo local de revisión supervisada. Las dos fallas repetidas limitan la confianza en las explicaciones y los parches de Ollama sin revisar el código y los resultados de las pruebas. Los casos miden estos escenarios concretos y dejan abierta la validación de los objetivos globales de precisión de la especificación. [Ejecución inicial](ACCEPTANCE_RESULTS.json) · [Resultados de la ejecución final](ACCEPTANCE_RETEST.json).

## Cómo repetir la prueba

Con las dependencias de desarrollo, Edge, Ollama local y las dos imágenes Docker ya instaladas, ejecutá lo siguiente.

```powershell
$pythonImage = docker --context desktop-linux image inspect python:3.13-slim --format '{{.Id}}'
$nodeImage = docker --context desktop-linux image inspect node:24-slim --format '{{.Id}}'
.\.venv\Scripts\python.exe -m tests.acceptance_workflows --python-image $pythonImage --node-image $nodeImage --output acceptance-recheck.json
```

El comando escribe un resultado por criterio y devuelve un código distinto de cero si alguna comprobación falla. Los tests sembrados que fallan antes de aplicar la corrección forman parte de la verificación positiva. La consulta de MarkupSafe necesita acceso a su repositorio público para leer el commit indicado.

## Resultados del 30 de noviembre de 2026

Con Ollama y Docker Desktop disponibles, contexto 8192, `qwen3.5:9b` y prompt `review-v3`, pasaron las **nueve** comprobaciones: el flujo en Edge con índice semántico, UC01 MarkupSafe (cita el fallback de las líneas 7–10 y el retorno `Markup`), UC02–UC06, los borradores del modelo en Python y Node, y el reinicio. [Resultados](ACCEPTANCE_2026-11-30.json). Corridas previas del mismo día dieron 7/9 y 8/9: fallaron por Ollama o Docker no disponibles y por un borrador Python truncado, que ahora se descarta.
