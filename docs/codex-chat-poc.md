# Codex Chat POC

Este proyecto es un prototipo local de chat web que usa la sesion autenticada de Codex para responder mensajes sin usar `OPENAI_API_KEY`.

La idea principal fue validar dos cosas:

1. Que el chat pueda correr localmente con un backend Python y un frontend HTML simple.
2. Que la experiencia no arranque `codex` por cada request, sino que mantenga un proceso persistente con `codex app-server`.

## Arquitectura

```text
Browser
  -> HTML/JS en `static/index.html`
  -> `POST /api/chat`
  -> backend Python en `serve.py`
  -> `codex app-server` persistente por stdio
  -> respuesta del modelo
```

Hay una ruta rapida local para preguntas triviales como hora o fecha. Esas no pasan por Codex.

## Como levantar el backend y el frontend

En este proyecto la API y la interfaz web se levantan con el mismo proceso. No hay un servidor aparte para el frontend.

```powershell
python serve.py --port 8000
```

Despues abre:

```text
http://127.0.0.1:8000
```

Desde ahi puedes usar el chat en el navegador y probar tambien la API localmente.

## Como se construyo

Primero se hizo un backend con `codex exec`, pero esa version era lenta porque levantaba Codex por cada pregunta. Luego se inspecciono el protocolo de `codex app-server`, se creo un cliente persistente en Python y se ajusto el frontend para mostrar un estado de "Procesando" mientras llega la respuesta.

Tambien se elimino la integracion de Linear de la config local de Codex para evitar ruido por OAuth invalido al arrancar.

## Flujo de ejecucion

1. El usuario escribe un mensaje en el textarea.
2. La UI agrega una burbuja temporal de "Procesando".
3. El frontend hace `POST /api/chat`.
4. El backend decide si responde localmente o si manda el prompt al app-server.
5. El backend devuelve la respuesta final.
6. La UI reemplaza la burbuja de progreso por la respuesta renderizada en Markdown basico.

## Configuracion del modelo

La configuracion principal vive en `config/app.json`.

Valores actuales importantes:

```json
{
  "codex_mode": "app_server",
  "model": "gpt-5.4-mini",
  "reasoning_effort": "low",
  "fallback_to_exec": false
}
```

`gpt-5.4-mini` se uso porque el propio listado local de Codex lo muestra como una opcion pequena y rapida para tareas simples.

## Endpoints

- `GET /api/health`: verifica estado general, modo activo y si el app-server esta arriba.
- `GET /api/config`: devuelve configuracion publica y archivos JSON de contexto.
- `GET /api/files`: lista archivos `*.json` dentro de `data/`.
- `GET /api/file?name=cliente-demo.json`: devuelve el contenido permitido de un archivo.
- `POST /api/chat`: recibe `{ "message": "...", "context_file": "..." }` y devuelve la respuesta.

## Archivos del proyecto

### Raiz

- [README.md](../README.md): instrucciones de ejecucion, pruebas y limites del POC.
- [.gitignore](../.gitignore): ignores basicos para Python y archivos temporales.
- [serve.py](../serve.py): backend HTTP local, cliente persistente de Codex y logica de chat.

### Configuracion

- [config/app.json](../config/app.json): configuracion activa del backend y del modelo.
- [.claude/settings.local.json](../.claude/settings.local.json): reglas locales de Codex para este entorno.

### Datos

- [data/cliente-demo.json](../data/cliente-demo.json): JSON de ejemplo para probar contexto.

### Frontend

- [static/index.html](../static/index.html): UI del chat, render Markdown basico, estado "Procesando".

### Pruebas

- [tools/smoke_test.py](../tools/smoke_test.py): prueba endpoints, ruta rapida y, opcionalmente, el modelo.
- [tools/probe_app_server.py](../tools/probe_app_server.py): probe tecnico del protocolo `codex app-server`.

### Verificacion visual

Las capturas de verificacion viven en `docs/verification/`:

- [codex-chat-poc.png](verification/codex-chat-poc.png)
- [codex-chat-poc-tested.png](verification/codex-chat-poc-tested.png)
- [hermes-agent-test.png](verification/hermes-agent-test.png)
- [hermes-agent-markdown.png](verification/hermes-agent-markdown.png)
- [thinking-state.png](verification/thinking-state.png)

No son parte del core del sistema; se generaron para comprobar layout y comportamiento de la UI.

## Reglas globales

Si preguntas por un archivo de reglas globales para este entorno, si existe:

- [.claude/settings.local.json](../.claude/settings.local.json)

Ese archivo contiene permisos locales y configuracion de Codex para esta carpeta. En este proyecto ya hay una entrada para `codex exec` y herramientas MCP, pero no es un archivo de reglas "globales" del repo en el sentido de instrucciones de la app; es una configuracion local del entorno de trabajo.

## Limitaciones

- Las respuestas del modelo siguen dependiendo de cuota y disponibilidad de Codex.
- El backend no usa streaming token a token; solo muestra un estado de "Procesando" mientras espera el resultado.
- El soporte Markdown del frontend es basico, no un parser completo.

## Estado actual

El proyecto ya puede:

- servir la UI local,
- leer contexto JSON permitido,
- mantener `codex app-server` en proceso persistente,
- usar `gpt-5.4-mini` con `low`,
- mostrar una experiencia de chat mas interactiva.
