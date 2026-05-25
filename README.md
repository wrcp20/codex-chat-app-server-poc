# Codex Chat POC

POC local para probar un chat HTML con backend Python que usa la sesion OAuth existente de Codex. No usa `OPENAI_API_KEY`.

La ruta principal usa `codex app-server` como proceso persistente. `codex exec` queda solo como fallback configurable.

## Ejecutar

### Levantar el backend y el frontend

El frontend no se inicia por separado: `serve.py` levanta la API y sirve la UI HTML desde el mismo proceso.

```powershell
python serve.py --port 8000
```

Luego abre:

```text
http://127.0.0.1:8000
```

### Probar la API

Con el servidor corriendo, puedes pegarle directo a los endpoints o usar el smoke test.

Ejemplo rapido en PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

## Probar

Con el servidor corriendo, prueba endpoints y la ruta local rapida:

```powershell
python -B tools/smoke_test.py
```

Si quieres invocar tambien el modelo por Codex app-server:

```powershell
python -B tools/smoke_test.py --include-model-chat
```

Si solo quieres probar endpoints sin `/api/chat`:

```powershell
python -B tools/smoke_test.py --skip-chat
```

## Flujo

```text
Frontend HTML
  -> POST /api/chat
  -> Python backend
  -> codex app-server persistente por stdio
  -> sesion OAuth local de Codex CLI
```

## Requisitos

- Python 3.10+
- Codex CLI instalado y autenticado con ChatGPT si quieres respuestas reales.
- Un JSON de contexto en `data/`.

Si `codex` no esta en `PATH`, edita `config/app.json` y ajusta `codex_command`.

## Endpoints

- `GET /api/health`: estado del backend y disponibilidad de Codex CLI.
- `GET /api/config`: configuracion publica y archivos JSON disponibles.
- `GET /api/files`: lista archivos `.json` bajo `data/`.
- `GET /api/file?name=cliente-demo.json`: lee un JSON permitido.
- `POST /api/chat`: envia `{ "message": "...", "context_file": "cliente-demo.json" }`.

## Modelo rapido

El modelo se configura en `config/app.json`:

```json
{
  "codex_mode": "app_server",
  "model": "gpt-5.4-mini",
  "reasoning_effort": "low"
}
```

`gpt-5.4-mini` aparece en la lista local de modelos de Codex como modelo pequeno y rapido para tareas simples. Puedes cambiarlo sin tocar el codigo.

## Limites del POC

Este proyecto no intenta extraer ni reutilizar tokens internos de Codex. La integracion soportada aqui es ejecutar Codex CLI como proceso local. Para un producto web multiusuario se necesita una integracion oficial como API, ChatKit o Apps SDK/MCP.

Las preguntas simples de hora/fecha se responden localmente. El resto de mensajes pasan por `codex app-server`; esto evita levantar Codex completo en cada request, aunque el tiempo del modelo y los limites de uso siguen aplicando.

## Seguimiento

Este repositorio mantiene un `progress.md` en la raiz para registrar el avance cronologico del proyecto con fecha y hora global.
