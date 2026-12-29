# API de comparación demográfica multi-agente

API FastAPI que expone el orquestador del Módulo 6. El Investigador consulta población, el Analista calcula la variación y el Supervisor exige evidencia para ambos años y validación antes de sintetizar la respuesta. La explicación opcional usa OpenAI sobre la comparación validada.

## Inicio local

Requiere Python 3.12 o superior y Docker con Compose. Desde la raíz, en PowerShell:

```powershell
docker compose -p ai-engineering-preentrega-7 up -d --wait
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- API interactiva en [Swagger](http://127.0.0.1:8000/docs).
- Dashboard de trazas en [Phoenix](http://127.0.0.1:6006).
- El Compose publica Redis y Phoenix solo en localhost. Phoenix corre sin autenticación en ese entorno de desarrollo.
- Para la explicación, configurá `OPENAI_API_KEY` y un `APPROVAL_TOKEN` aleatorio en `.env`. El modelo predeterminado es `gpt-4.1-mini`. El token se envía solo al endpoint de aprobación.
- Si usás Redis externo, necesitás Redis 8 o Redis Stack, con RedisJSON y RediSearch para el checkpointer. Si usás Phoenix externo, configurá `PHOENIX_COLLECTOR_ENDPOINT` con su destino OTLP HTTP y `PHOENIX_API_KEY` si corresponde.

## API y estados

| Método y ruta | Uso |
| --- | --- |
| `GET /health` | Comprueba la conexión con Redis. |
| `POST /tasks` | Devuelve `202`, `job_id` y la URL de consulta. |
| `GET /tasks/{job_id}` | Devuelve el estado, la aprobación pendiente o el resultado. |
| `POST /tasks/{job_id}/approve` | Recibe `{"approved":true}` o `{"approved":false}` y un encabezado `Authorization: Bearer <APPROVAL_TOKEN>`. Devuelve `409` si la tarea ya recibió una decisión. |

Ejemplo para reproducir una comparación con datos de demostración:

```powershell
$body = @{country='ARG'; years=@(2010,2020); offline=$true; commentary=$false} | ConvertTo-Json
$job = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/tasks -ContentType application/json -Body $body
Invoke-RestMethod "http://127.0.0.1:8000$($job.status_url)"
```

También se admite `{"query":"¿Cómo cambió la población de Chile entre 2010 y 2020?"}`. El modo predeterminado consulta el Banco Mundial. Con `offline: true` se usan los datos simulados de Argentina, Chile y Uruguay. Una comparación sin evidencia suficiente termina con `task_completed: false` y su diagnóstico. Una excepción que detiene el procesamiento cambia el estado a `FAILED`.

Cuando `commentary` es verdadero y la comparación fue validada, el grafo interrumpe antes de la llamada facturable y el trabajo queda en `AWAITING_APPROVAL`. Una decisión externa deja el trabajo en `PENDING` para que el worker reanude el mismo checkpoint. Una aprobación habilita la llamada. Un rechazo deja el resultado determinista disponible en estado `REJECTED`.

Redis persiste la cola, los estados y los checkpoints con AOF. El proceso API aloja cinco consumidores asíncronos por defecto. El catálogo y las herramientas síncronas se ejecutan fuera del event loop. Usá un solo proceso Uvicorn por base Redis para que la recuperación al arrancar tenga un único dueño. Ante la caída del proceso, las tareas en ejecución pasan a `FAILED` para evitar repetir una llamada facturable de resultado incierto. Las tareas pendientes y las pausadas se conservan.

## Prueba de cinco peticiones concurrentes

```powershell
.\.venv\Scripts\python.exe scripts/load_test.py --commentary
```

El cliente envía cinco `POST /tasks` a la vez, espera las cinco pausas, solicita una confirmación y registra las cinco aprobaciones por HTTP. Después consulta hasta que las cinco tareas se completan. `--approve` permite dar esa autorización al invocar el cliente. Para probar la API y el grafo sin llamadas facturables, ejecutá el script sin `--commentary`.

En Phoenix, abrí el proyecto indicado por `PHOENIX_PROJECT_NAME`. El atributo de metadatos `load_run` correlaciona los trabajos de una corrida y la sesión de Phoenix corresponde al `job_id`. Cada trabajo facturable deja una traza inicial y otra al reanudar. Abrí las trazas de reanudación para verificar los tokens de entrada y salida del span OpenAI, el costo calculado por Phoenix y el tiempo de ejecución. El tiempo de espera por la aprobación queda entre ambas trazas.

### Corrida registrada

La corrida `carga-20261229T225657871750Z` envió cinco peticiones simultáneas con datos de demostración. Las cinco respondieron con `202`, quedaron en pausa y terminaron en `DONE` después de aprobarlas. Phoenix calculó **2.505,13 ms de latencia p95** para las cinco trazas de reanudación. La ventana de esas trazas fue de 22:57:10 a 22:57:30 UTC del 29 de diciembre de 2026.

| Traza en Phoenix | Tokens de entrada | Tokens de salida | Costo estimado (USD) |
| --- | ---: | ---: | ---: |
| `c3d2c22b` | 99 | 45 | 0,0001116 |
| `efa619cc` | 98 | 40 | 0,0001032 |
| `84a2626a` | 99 | 45 | 0,0001116 |
| `283ba88e` | 97 | 52 | 0,0001220 |
| `ab70fa16` | 99 | 60 | 0,0001356 |
| **Total** | **492** | **242** | **0,0005840** |

Las trazas iniciales duraron entre 383 y 416 ms. Tras la aprobación, la llamada `ChatCompletion` de `LLMCommentary` demoró entre 1,77 y 2,45 s y concentró todos los tokens registrados. Phoenix estimó el costo usando el consumo real de `gpt-4.1-mini-2025-04-14`.

Las [capturas del dashboard](screenshots/) muestran el grafo con la pausa, el costo por ejecución y el gráfico p95. La vista tabular abrevia los costos menores a un centavo. La tabla anterior conserva la precisión de los valores informados por Phoenix.

En la verificación de recuperación, una tarea pausada y una tarea fallida conservaron sus estados tras reiniciar la API. Dos decisiones concurrentes sobre la tarea pausada devolvieron `202` y `409`. La tarea terminó en `REJECTED` sin usar el modelo.
