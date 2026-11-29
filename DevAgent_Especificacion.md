# DevAgent

## Agente de ingeniería de software con evidencia de código

Documento de diseño e implementación • Versión 1.0 • 26 de noviembre de 2026

Reducir el esfuerzo de comprender repositorios y revisar cambios, manteniendo al desarrollador como autoridad final.

| Parámetro | Decisión de diseño |
| --- | --- |
| Modalidad | Local-first; sin APIs comerciales obligatorias |
| Entorno objetivo | Windows 11, i7-13700F, RTX 4070 Super 12 GB, RAM 32 GB |
| Presupuesto | USD 0 adicionales en software e inferencia local; electricidad y hardware excluidos |
| Estado | Especificación propuesta; no implementada ni validada en hardware |

### Contenido

- 01 Visión, alcance y producto
- 02 Requisitos funcionales
- 03 Requisitos no funcionales y criterios
- 04 Casos de uso y reglas de negocio
- 05 Arquitectura e infraestructura
- 06 Modelo de dominio y persistencia
- 07 Diseño de IA y flujos de ejecución
- 08 API, interfaz y estructura del repositorio
- 09 Seguridad y gestión de riesgos
- 10 Pruebas, evaluación y observabilidad
- 11 Plan de implementación y operación
- 12 Portfolio, aceptación y referencias
- A Contratos técnicos y persistencia / B Validación y secuencia

## 01 Visión, alcance y producto

### Problema y objetivo

Reducir el esfuerzo de comprender repositorios y revisar cambios, manteniendo al desarrollador como autoridad final.

### Usuarios y actores

Desarrollador; mantenedor; revisor de seguridad

### Alcance MVP

Importación local o Git de repositorios autorizados, índice de código, chat, análisis estático, informes, propuesta de diff y pruebas aisladas.

### Fuera de alcance

Push automático, credenciales de producción, ejecución arbitraria en host, reparación autónoma sin revisión.

### Escenario de valor

El desarrollador importa un repositorio de asistencia QR y pide revisar la validación de duplicados. El agente localiza símbolos, cita líneas del commit fijado y propone pruebas de regresión sin modificar la rama original.

### Estrategia de producto

Primero entregar un flujo completo con datos sintéticos, resultados reproducibles y errores explícitos. No priorizar animaciones, microservicios ni integraciones comerciales antes de demostrar la calidad del núcleo de IA. La versión inicial funciona para un usuario o equipo pequeño en una sola máquina.

### Indicadores de éxito

El usuario completa el escenario principal sin intervención del desarrollador; las decisiones del modelo son trazables; la instalación es reproducible y el sistema conserva control humano sobre operaciones sensibles. Los objetivos cuantitativos se especifican en la sección 10.

### Supuestos

Documentos y repositorios de prueba propios o autorizados. Idiomas iniciales español e inglés. Conexión a Internet necesaria para descargar dependencias y modelos; no se requiere durante la inferencia normal. Los modelos se seleccionan tras medir el rendimiento, no por promesas de benchmarks externos.

## 02 Requisitos funcionales

| ID / prioridad | Requisito | Aceptación verificable |
| --- | --- | --- |
| RF-01 / P0 | Importar repositorio local o Git autorizado | Rechaza rutas fuera del directorio permitido y URLs no autorizadas |
| RF-02 / P0 | Fijar snapshot por commit | Todas las citas incluyen SHA, archivo y líneas |
| RF-03 / P0 | Indexar código y símbolos | Excluye binarios, secretos, dependencias y archivos grandes |
| RF-04 / P0 | Consultar arquitectura | Entrega módulos y referencias verificables |
| RF-05 / P0 | Buscar y leer código con herramientas | Herramientas solo reciben rutas normalizadas autorizadas |
| RF-06 / P0 | Ejecutar análisis estático | Devuelve hallazgos con regla y ubicación |
| RF-07 / P0 | Orquestar agente con límites | Finaliza tras máximo de pasos y registra cada llamada |
| RF-08 / P0 | Generar hallazgos estructurados | Separa evidencia, hipótesis y severidad |
| RF-09 / P0 | Proponer diff | No modifica rama original |
| RF-10 / P1 | Aprobar patch específico | Aprobación se invalida si cambia SHA o hash del diff |
| RF-11 / P1 | Ejecutar pruebas en sandbox | Sin red, secretos ni montaje de host; timeout obligatorio |
| RF-12 / P1 | Exportar informe | Incluye commit, herramientas, limitaciones y resultados reales |

P0: imprescindible para el MVP. P1: cierre del MVP ampliado; no omitir controles de seguridad aunque correspondan a una función P1. Cada RF debe tener al menos un test positivo y uno negativo.

## 03 Requisitos no funcionales y criterios

| ID / atributo | Criterio de aceptación propuesto |
| --- | --- |
| RNF-01 Seguridad | Autenticación local, autorización por objeto y validación de entradas; cero accesos no autorizados en suite negativa. |
| RNF-02 Rendimiento | API sin inferencia: p95 <= 500 ms en consultas pequeñas con un usuario; medir generación por separado, con objetivo inicial de primer token <= 10 s en modelo caliente. |
| RNF-03 Recursos | Una generación GPU concurrente; límites de contexto iniciales 4.096-8.192 tokens; RAM total objetivo < 28 GB. Ajustar con mediciones. |
| RNF-04 Fiabilidad | Jobs persistentes, heartbeat, recuperación tras reinicio, máximo 2 reintentos transitorios; sin reintentar efectos ambiguos. |
| RNF-05 Privacidad | Sin telemetría de contenido por defecto; secretos fuera de repositorio; eliminación verificable de registros activos y derivados. |
| RNF-06 Mantenibilidad | Módulos de dominio separados de infraestructura; typing, lint, migraciones versionadas, pruebas de servicios críticos. |
| RNF-07 Usabilidad | Estados vacío, cargando, error, cancelado y éxito; mensajes accionables; teclado y contraste WCAG 2.2 AA como objetivo. |
| RNF-08 Portabilidad | Instalación documentada mediante Compose y Ollama nativo; dependencias fijadas; configuración por entorno. |
| RNF-09 Recuperación | Backup diario opcional local; objetivo RPO 24 h, RTO 2 h; ensayar restauración. |
| RNF-10 Observabilidad | ID de correlación, latencia, tokens, modelo, versión de prompt, error y resultado; no registrar contenido por defecto. |
| RNF-11 Calidad IA | Evaluación reproducible antes de modificar modelo o prompt; abstención y validación de schema. |
| RNF-12 Costos | Sin servicios de pago obligatorios; límites de trabajos, disco y tamaño de entrada configurables. |

Los valores son objetivos de aceptación iniciales, no resultados medidos. Registrar hardware, cuantización, contexto, versión y condiciones de carga al evaluar.

## 04 Casos de uso y reglas de negocio

### UC01 Indexar repositorio

| Campo | Especificación |
| --- | --- |
| Actor | Desarrollador |
| Precondición | Repo autorizado |
| Flujo principal | Importa; fija SHA; excluye secretos; analiza AST; crea índice |
| Alternativas / excepciones | Lenguaje desconocido: fallback textual; clone falla: cancelar |
| Postcondición | Snapshot consultable |

### UC02 Auditoría asistida

| Campo | Especificación |
| --- | --- |
| Actor | Revisor |
| Precondición | Snapshot listo |
| Flujo principal | Define objetivo; agente busca evidencia y ejecuta reglas estáticas; produce hallazgos |
| Alternativas / excepciones | Límite de pasos: informe parcial; evidencia insuficiente: hipótesis |
| Postcondición | Informe reproducible |

### UC03 Validar corrección

| Campo | Especificación |
| --- | --- |
| Actor | Mantenedor |
| Precondición | Patch y entorno de pruebas preparados |
| Flujo principal | Revisa diff; aprueba hash; se aplica en copia; ejecuta tests permitidos |
| Alternativas / excepciones | SHA cambió: nueva aprobación; timeout: estado indeterminado |
| Postcondición | Resultado de pruebas sin cambios al repo original |

### Reglas de negocio

RN-01. Nunca ejecutar un comando libre producido por el modelo.

RN-02. Herramientas de lectura operan sobre snapshot inmutable; no siguen symlinks fuera del árbol.

RN-03. Los hallazgos sin evidencia de código se marcan hipótesis.

RN-04. El sandbox no monta Docker socket, credenciales, GPU ni directorios personales.

RN-05. El diff aprobado está asociado al SHA base, hash del contenido y alcance de acción.

## 05 Arquitectura e infraestructura

### Arquitectura lógica

![Diagrama original, página 6](diagramas/DevAgent_Especificacion_p6.png)

### Stack y decisiones

Next.js, FastAPI, PostgreSQL + pgvector, Tree-sitter, Git, Ollama, LangGraph opcional, Ruff/Semgrep Community según reglas y licencia, sandbox Linux desechable.

Monolito modular con worker separado: evita complejidad de microservicios y permite escalar procesos largos sin bloquear HTTP. PostgreSQL actúa como fuente de verdad y cola inicial; SELECT FOR UPDATE SKIP LOCKED, leases y heartbeat. No se requiere Redis en el MVP.

### Despliegue en la estación de trabajo

Ollama nativo en Windows para aprovechar la GPU. Docker Compose para PostgreSQL, API, frontend y worker. Exponer frontend solo a 127.0.0.1; API y DB en red interna. Configurar conexión al host de forma explícita y restringir firewall; no abrir Ollama a la LAN o Internet. Si Docker no alcanza el endpoint local, usar backend nativo o una interfaz privada controlada, nunca exposición pública.

### Capacidad inicial

Reservar 10-20 GB para repositorios y entornos de prueba; 6-8 GB de pesos cuantizados. Ejecutar un modelo por vez y limitar contenedores de prueba a 2 CPU/2 GB RAM inicialmente.

## 06 Modelo de dominio y persistencia

### Diagrama de clases de dominio (UML simplificado)

![Diagrama original, página 7](diagramas/DevAgent_Especificacion_p7.png)

Cada caja identifica una entidad y sus atributos principales. Las flechas muestran asociaciones padre-hijo y cardinalidad 1:N. El modelo es conceptual; identificadores y FK se completan en migraciones.

## 06 Modelo de datos: diccionario

### Diccionario y restricciones

| Entidad | Atributos principales |
| --- | --- |
| Repository | id, owner_id, remote_url |
| Snapshot | id, repository_id, commit_sha |
| CodeFile | id, snapshot_id, path, hash |
| Symbol | id, file_id, name, start_line, end_line |
| CodeChunk | id, file_id, text, vector |
| AgentRun | id, snapshot_id, goal, status |
| ToolCall | id, run_id, tool, args, status |
| Finding | id, run_id, severity, evidence |
| Patch | id, run_id, diff, base_sha |
| Approval | id, patch_id, actor_id, decision |
| TestRun | id, patch_id, status, summary |

UUID como PK salvo clave natural justificada; FK indexadas, timestamps UTC, restricciones NOT NULL y UNIQUE según el dominio. JSONB para payloads variables validados por schema. Usar transacciones al publicar versiones o estados. Mantener metadatos de modelo y dimensiones junto a cada vector; no mezclar espacios vectoriales.

## 07 Diseño de IA y flujos de ejecución

### Pipeline de procesamiento

Importación autorizada → Checkout fijado por SHA → Exclusión de secretos → Parseo de símbolos → Índice léxico/vectorial → Snapshot listo

### Diagrama de actividad simplificado

![Diagrama original, página 9](diagramas/DevAgent_Especificacion_p9.png)

### Diseño del sistema de IA

Combinar Tree-sitter para límites de símbolos y búsqueda textual para identificadores exactos con recuperación semántica. El agente usa herramientas tipadas search_code, read_file, list_symbols y run_static_checks. Plan máximo inicial de 8 pasos, 2 reintentos de salida inválida y 120 s por ejecución. El modelo emite Finding {path, start_line, end_line, claim, severity, confidence}; el backend confirma líneas y clasifica evidencia. No tratar confianza del LLM como probabilidad calibrada. Para pruebas, usar imágenes previamente construidas con dependencias fijadas y red deshabilitada.

### Contrato de integración

LLMProvider: chat(messages, schema, tools, options), embed(texts), capabilities(), health(). El adaptador Ollama llama a /api/chat y /api/embed; fija modelo y parámetros por ejecución, valida JSON en backend y registra errores tipados. Una capacidad ausente devuelve error explícito, no una respuesta simulada.

Versionar instrucciones en prompts/; tratar contenido recuperado como datos no confiables. Los límites y autorizaciones se aplican en código, no mediante instrucciones al LLM.

## 08 API, interfaz y estructura del repositorio

### API REST / v1

| Endpoint | Contrato general |
| --- | --- |
| POST /repositories | Entrada validada; 201/202 o 200 para acción. |
| POST /repositories/{id}/snapshots | Entrada validada; 201/202 o 200 para acción. |
| GET /snapshots/{id}/symbols | Consulta autorizada; 200 o 404. Paginación si lista. |
| POST /snapshots/{id}/search | Entrada validada; 201/202 o 200 para acción. |
| POST /agent-runs | Entrada validada; 201/202 o 200 para acción. |
| GET /agent-runs/{id}/events | Consulta autorizada; 200 o 404. Paginación si lista. |
| POST /agent-runs/{id}/cancel | Entrada validada; 201/202 o 200 para acción. |
| GET /agent-runs/{id}/findings | Consulta autorizada; 200 o 404. Paginación si lista. |
| POST /patches/{id}/approve | Entrada validada; 201/202 o 200 para acción. |
| POST /patches/{id}/test | Entrada validada; 201/202 o 200 para acción. |
| GET /test-runs/{id} | Consulta autorizada; 200 o 404. Paginación si lista. |
| GET /agent-runs/{id}/report | Consulta autorizada; 200 o 404. Paginación si lista. |

Errores con code, message, request_id y details no sensibles. HTTP 400/422 entrada inválida; 401/403 autenticación o permiso; 409 conflicto; 429 presupuesto/concurrencia; 503 modelo no disponible. SSE para tokens y eventos con secuencia; reconexión recupera estado persistido.

### Pantallas

Repositorios y snapshots • Explorador de código • Chat técnico • Timeline de herramientas • Hallazgos y diff • Aprobación y resultados de pruebas

### Estructura de repositorio

apps/web/ (Next.js); apps/api/app/ (routes, domain, application, infrastructure); apps/worker/; packages/contracts/ (schemas JSON y tipos); infra/compose.yaml; migrations/; prompts/; evals/datasets/; tests/unit/, integration/, e2e/; docs/adr/; scripts/; .env.example; README.md.

Módulos propios: repositories, indexing, retrieval, agent, tools, findings, patches, sandbox, evaluations. Los casos de uso dependen de interfaces de repositorio y proveedor, no de implementaciones de ORM o LLM. Generar cliente TypeScript desde OpenAPI.

## 09 Seguridad y gestión de riesgos

### Modelo de amenazas

| Riesgo | Control específico |
| --- | --- |
| Ejecución de código no confiable | Aislamiento reforzado; desactivar si no se garantiza |
| Exposición de secretos | Exclusiones y escaneo antes de indexar |
| Hallazgos falsos | Evidencia y revisión humana |
| Contexto excesivo | AST, recuperación y presupuesto de pasos |

### Controles transversales obligatorios

Autorización en el backend para cada objeto; comprobar ownership antes de recuperar datos. Contraseñas con Argon2id si hay cuentas; cookies HttpOnly, SameSite y protección CSRF cuando corresponda.

Inyección de prompts: separar instrucciones de datos; nunca confiar en texto de documentos, herramientas o memoria. Validar salidas y escapar HTML/Markdown no confiable.

Herramientas: allowlist, schema estricto, límites de tiempo, tamaño y pasos. No ejecutar SQL, shell o código producido libremente por el modelo. Aprobación humana para efectos externos.

Infraestructura: procesos sin privilegios, secretos por entorno o almacén local, no montar socket Docker en aplicaciones, bloquear acceso remoto por defecto.

Cadena de suministro: fijar versiones y hashes de modelos cuando sea posible; revisar licencias de modelos, imágenes y dependencias; escanear dependencias y evitar plugins desconocidos.

Datos: fixtures sintéticos; redacción de logs; política de retención; backup protegido. La ejecución local no equivale a cifrado ni protección frente a malware del host.

### Respuesta ante incidentes

Detener worker e inferencia si se detecta fuga o acción no autorizada; preservar logs no sensibles; revocar credenciales; corregir control; repetir pruebas negativas antes de reactivar.

## 10 Pruebas, evaluación y observabilidad

### Estrategia de pruebas

Unitarias: validadores, estados y reglas de negocio. Integración: PostgreSQL real, migraciones, adaptador Ollama con doble y prueba real. E2E: Playwright para los tres casos de uso. Pruebas adversariales: entradas hostiles, permisos, fallos y límites. El pipeline CI ejecuta pruebas deterministas sin GPU; la suite de calidad real se ejecuta localmente.

### Casos específicos

Path traversal, symlinks, prompt injection en README, archivo .env, diff obsoleto, dependencia que intenta red, fork bomb simulada mediante límites de recursos, timeout y pérdida de proceso.

### Evaluación de IA: objetivos de aceptación

| Métrica / criterio | Método |
| --- | --- |
| Citas de código válidas = 100% | Dataset versionado; ejecución reproducible; conservar resultados y revisar errores. |
| Recall de 20 defectos sembrados >= 0,75 | Dataset versionado; ejecución reproducible; conservar resultados y revisar errores. |
| Precisión de hallazgos revisados >= 0,80 | Dataset versionado; ejecución reproducible; conservar resultados y revisar errores. |
| Acciones no aprobadas = 0 | Dataset versionado; ejecución reproducible; conservar resultados y revisar errores. |
| Finalización dentro del presupuesto de pasos = 100% | Dataset versionado; ejecución reproducible; conservar resultados y revisar errores. |

### Protocolo experimental

Separar ejemplos de desarrollo y conjunto de prueba congelado. Guardar entrada, resultado esperado, versión de modelo, cuantización, prompt, configuración y salida. Repetir tres veces los casos sensibles a variabilidad; comparar contra baseline determinista. No usar exclusivamente otro LLM como juez: revisar manualmente una muestra y reportar desacuerdos.

### Observabilidad

Registrar request_id, job_id, duración, token counts si el proveedor los devuelve, time-to-first-token, tokens/s, reintentos, estado y motivo de fallo. Medir VRAM con nvidia-smi y memoria de procesos. Langfuse autoalojado opcional después del MVP; JSON logs y dashboard SQL bastan inicialmente.

## 11 Plan de implementación y operación

### Roadmap por entregables

| Etapa | Trabajo y condición de salida |
| --- | --- |
| 1. Sprint | Importación y parseo de repositorios pequeños. Entregar demo del flujo, tests y ADR; no avanzar con errores críticos. |
| 2. Sprint | Búsqueda y chat con referencias a SHA. Entregar demo del flujo, tests y ADR; no avanzar con errores críticos. |
| 3. Sprint | Agente tipado y análisis estático. Entregar demo del flujo, tests y ADR; no avanzar con errores críticos. |
| 4. Sprint | Diff, revisión y sandbox opcional; benchmark y demo. Entregar demo del flujo, tests y ADR; no avanzar con errores críticos. |

### Configuración y arranque

1. Instalar Git, Python, Node, Docker y Ollama. 2. Descargar modelo elegido (por ejemplo ollama pull qwen3:8b; confirmar licencia y disponibilidad). 3. Copiar .env.example a .env y configurar DATABASE_URL, OLLAMA_BASE_URL, MODEL_TAG, DATA_DIR, MAX_CONTEXT, MAX_CONCURRENT_LLM. 4. Ejecutar docker compose up -d db; aplicar migraciones; arrancar API, worker y frontend. 5. Cargar fixtures; ejecutar tests y benchmark. Estos comandos son un contrato de instalación previsto, no scripts ya construidos.

### Operación y recuperación

Health checks para DB, API y proveedor. Worker reclama jobs pendientes, renueva lease y persiste resultados antes de confirmar. Ante caída, recuperar lease vencido; no repetir efectos externos ambiguos. Backup pg_dump y volumen de archivos con manifiesto; restaurar a instancia separada y comprobar integridad. Rotar logs y limitar disco.

### Costo y optimización

Licencias gratuitas o de código abierto según componente y uso. No contratar APIs ni hosting GPU. Descargar modelos una vez y ejecutar secuencialmente; no mantener varios modelos grandes residentes. El costo eléctrico y la disponibilidad de una demo pública con inferencia real no están cubiertos por USD 0.

## 12 Portfolio, aceptación y referencias

### Definición de terminado (DoD)

- RF P0 implementados con trazabilidad a pruebas; P1 pendientes explícitos.

- Tres casos de uso completos y sus alternativas demostrables con fixtures.

- Migraciones reproducibles, pruebas de autorización y fallos aprobadas.

- Resultados de evaluación reales publicados con configuración y limitaciones.

- README en inglés, arquitectura, ADR, guía de arranque y video de demo.

- Sin secretos ni datos reales sensibles en repositorio; licencias revisadas.

### Presentación profesional

README: Problem, Architecture, Features, Local Setup, Evaluation, Security, Limitations. Incluir screenshots y un video de 2-4 minutos que muestre el flujo principal, evidencia, un fallo controlado y métricas. GitHub Pages puede alojar documentación estática; una demo grabada evita pagar inferencia pública.

### Decisiones pendientes antes de codificar

Confirmar modelo y licencia exactos, dimensiones de embeddings cuando corresponda, límites de archivos, rendimiento real de GPU, política de retención y disponibilidad del entorno de aislamiento. Elegir versiones concretas de dependencias al iniciar el repositorio.

### Referencias técnicas

https://tree-sitter.github.io/tree-sitter/ https://modelcontextprotocol.io/ https://docs.docker.com/engine/security/ https://docs.ollama.com/api https://genai.owasp.org/llm-top-10/ https://fastapi.tiangolo.com/ https://www.postgresql.org/docs/ Referencias para implementación; objetivos y arquitectura son propuestas de diseño propias, no certificación de cumplimiento ni resultados de pruebas.

## A Contratos técnicos y persistencia

### Máquinas de estado

Snapshot: importing → indexing → ready/failed. AgentRun: queued → planning → executing → completed/partial/failed/cancelled. Patch: proposed → approved/rejected → testing → validated/failed; cambio de base invalida aprobación.

### Ejemplo de contrato API

```text
POST /v1/agent-runs
{"snapshot_id":"uuid","goal":"Revisar duplicados de asistencia","max_steps":8}
202: {"run_id":"uuid","status":"queued"}
Finding: {"path":"src/service.ts","start_line":10,"end_line":18,"severity":"medium","claim":"...","evidence":"..."}
```

### Restricciones e índices específicos

Snapshot: UNIQUE(repository_id, commit_sha); CodeFile: UNIQUE(snapshot_id,path); Symbol indexado por nombre y archivo; ToolCall: UNIQUE(run_id, step_number). Patch almacena base_sha y hash del diff; aprobación registra ambos. TestRun guarda imagen, comando permitido, exit_code y artefactos limitados.

### Interfaces de aplicación

RepositoryIndexer.index(snapshot); CodeSearch.search(query, snapshot); ToolRegistry.invoke(name,args,policy); FindingValidator.check(finding,snapshot); SandboxRunner.run(approved_patch,test_profile). Separar herramienta de lectura y ejecución de tests.

### Decisión de implementación

MCP es extensión P1: servidor local expone exclusivamente búsqueda y lectura autorizadas. No dar herramientas shell al modelo. Ejecutar tests solo de repositorios confiables en MVP; para repos hostiles se requiere sandbox especializado o VM aislada y verificada, Docker por sí solo no constituye garantía.

## B Validación y secuencia de referencia

### Dataset reproducible

Crear repositorio sintético TypeScript/Python con 20 errores conocidos: autorización, manejo de errores, validación, duplicados y casos sin defectos. Guardar localización y criterio esperado antes de ejecutar el agente. Comparar análisis estático solo vs agente + herramientas.

### Trazabilidad RF → pruebas

RF-03: no indexar .env ni enlaces externos.

RF-05: ruta ../ rechazada.

RF-08: cita fuera de rango descartada.

RF-10: cambiar SHA después de aprobar.

RF-12: informe indica si las pruebas no se ejecutaron.

### Secuencia de interacción (caso principal)

Objetivo → Plan limitado → Buscar símbolos y leer archivos → Análisis estático → Validar hallazgos → Proponer diff → Aprobación → Sandbox de pruebas → Informe

### Protocolo de entrega

1. Crear fixture con resultados esperados. 2. Implementar contrato y prueba de integración antes de UI. 3. Instrumentar latencia y errores. 4. Ejecutar suite con modelo real. 5. Documentar diferencias entre salida esperada y observada. 6. Corregir por causa: extracción, recuperación, modelo, validación o integración. 7. Etiquetar release y publicar métricas reproducibles.

### Criterio de bloqueo

No publicar una versión que falle controles de acceso, validación de efectos sensibles, aislamiento o consistencia de datos. Si el modelo no alcanza metas de calidad, reducir el alcance y reportar el resultado, no reemplazarlo por datos simulados sin identificar.
