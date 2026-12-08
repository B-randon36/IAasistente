# Contexto del Proyecto — J.A.R.V.I.S. (Antigravity Edition)

Este documento resume toda la arquitectura, decisiones, estado actual y próximos pasos para continuar el desarrollo en otro equipo (por ejemplo, una laptop) con Antigravity.

---

## 1. Idea del proyecto
Construir un asistente personal de voz para **Windows** inspirado en **J.A.R.V.I.S. de Iron Man**:
- Interfaz holográfica 3D (Arc Reactor en Three.js / React) ejecutándose como **aplicación de escritorio independiente** (ventana limpia sin barra de direcciones ni pestañas, con ícono propio).
- Reconocimiento de voz y respuestas habladas en **español** (`"Oye Jarvis"` / `"Hey Jarvis"`).
- Capacidad de **ejecutar acciones reales en Windows**: abrir páginas web (WhatsApp Web, Gmail, YouTube, etc.), abrir aplicaciones locales, controlar el volumen, obtener datos exactos del sistema (hora, fecha, CPU, RAM, disco), buscar en la web, ejecutar comandos de PowerShell y **ver la pantalla** (sacar captura y leer mensajes/correos nuevos con visión de IA).
- Sin depender de una suscripción de pago de Claude Code: el cerebro original de `adewaskar/jarvis` fue reemplazado por un worker en Python conectado al **Google Antigravity Python SDK** (`google-antigravity`), compatible tanto con **Gemini API** como con **Ollama** en local.

---

## 2. Qué se ha construido y modificado (base: `adewaskar/jarvis`)

### Backend / Cerebro (`bridge/`)
- **`bridge/antigravity_worker.py`** *(nuevo)*:
  - Worker en Python (`.venv`) que se comunica con `bridge/server.mjs` mediante líneas JSON prefijadas (`__JARVIS__:<json>`) por `stdin`/`stdout`, enviando logs a `stderr`.
  - Carga `.env.local` y `.env` automáticamente.
  - Soporta **Google Antigravity SDK** (`LocalAgentConfig` con `GEMINI_API_KEY`, `vertex=False` por defecto o `JARVIS_VERTEX=1`) y **Ollama / OpenAI-compatible** (`LocalOpenAIAgentConfig` con `JARVIS_OPENAI_BASE_URL`).
  - **Herramientas personalizadas registradas:**
    - `open_website`: abre URLs o alias conocidos (`whatsapp web`, `gmail`, `youtube`, `github`, etc.) en el navegador predeterminado de Windows.
    - `inspect_screen`: abre opcionalmente un sitio (`whatsapp web`, `gmail`), espera unos segundos, enfoca el navegador al frente, toma captura comprimida en JPEG (~100 KB con `mss` + `Pillow`), vuelve a enfocar a J.A.R.V.I.S., muestra la captura en una tarjeta holográfica (`http://localhost:8787/file?path=...`) y analiza la imagen con **`gemini-3.5-flash-lite`** (respaldo automático a `gemini-3.1-flash-lite`) para leer mensajes/correos nuevos en ~2 segundos.
    - `play_youtube`: busca o abre música/videos en YouTube.
    - `open_windows_app`: lanza aplicaciones de Windows (`calculadora`, `bloc de notas`, `explorador`, `vscode`, `spotify`, `discord`, `word`, `excel`, etc.).
    - `get_system_info`: devuelve fecha, hora exacta, CPU %, RAM usada/libre/total, disco libre y batería reales.
    - `web_search`: búsqueda web con `ddgs` (además de `BuiltinTools.SEARCH_WEB` y `RUN_COMMAND` cuando `JARVIS_ALLOW_WRITES=1`).
    - `control_volume`: sube, baja o silencia el volumen de Windows vía Win32 `keybd_event`.
    - `take_screenshot`: captura rápida en JPEG 1280px con `mss` + `Pillow` (fallback PowerShell).
    - Herramientas de interfaz holográfica: `display`, `blade`, `ui_theme`, `ui_reactor`, `ui_effect`, `ui_screen`, `ui_reset`.
- **`bridge/server.mjs`** *(modificado)*:
  - Carga `.env.local` al arrancar.
  - Por defecto usa `JARVIS_ENGINE=antigravity` y lanza `.venv\Scripts\python.exe -u bridge/antigravity_worker.py` por conexión WebSocket (conservando `JARVIS_ENGINE=claude` como opción).
  - Mantiene intactos los endpoints HTTP (`/health`, `/file`, `/img`, `/media`, `/page`, `/tts`, `/stt`), seguridad CORS/Origin/Host y las 21 pruebas unitarias (`npm test`).

### Frontend / Voz en español (`src/`)
- **`src/config.ts`**: añade `VOICE_LANG` (`VITE_LANG`, default `es-ES`) e `IS_SPANISH`.
- **`src/lib/voice.ts`**: reconocimiento en `VOICE_LANG`, wake word ampliado para pronunciaciones en español (`oye jarvis`, `hola jarvis`, `yarvis`, `harvis`, `jarbis`, etc.), normalización Unicode (`\p{L}\p{N}`) y protección en modo `guard` para que ruido/eco no cancele turnos a mitad de ejecución (solo interrumpe con palabras de override como *"Jarvis"*, *"para"*, *"detente"*, *"stop"* o `Espacio`).
- **`src/lib/tts.ts`**: selección priorizada de voces masculinas en español disponibles en Windows/Chrome.
- **`src/lib/fillers.ts`** y **`src/App.tsx`**: respuestas de espera, saludos y pruebas de audio/voz en español.

### Modo App de Escritorio Windows
- **`scripts/start.mjs`**: sirve el build de producción (`dist/`) vía `vite preview --port 5173` para evitar un cuelgue del optimizador dev de Vite 8 con `@anthropic-ai/sdk`.
- **`scripts/desktop.mjs`** *(nuevo)*: arranca bridge + `vite preview` ocultos (escribiendo logs en `jarvis-desktop.log`), abre Chrome/Edge en `--app=http://localhost:5173` con perfil dedicado (`~/.jarvis/desktop-profile`, así recuerda permisos de micrófono y mantiene el reconocimiento de voz nativo de Chrome) y cierra todo al cerrar la ventana.
- **`Iniciar_JARVIS.vbs`** *(nuevo, portable)*: lanza `scripts/desktop.mjs` sin consola negra usando la ruta relativa del repositorio.
- **`public/jarvis.ico`** *(nuevo)*: ícono de Reactor Arc para el acceso directo del Escritorio.

---

## 3. En qué punto nos quedamos
- La app de escritorio funciona, escucha bien en español (en modo Chrome/Edge app), ejecuta herramientas de Windows, abre sitios web y muestra capturas nítidas en el panel holográfico.
- **Último ajuste recién hecho (pendiente de prueba final por el usuario):**
  - Se cambió `_open_url_in_browser` para abrir URLs en el navegador predeterminado del usuario (ej. Opera GX) en lugar de forzar Chrome.
  - Se agregó `_focus_window()` antes y después de `take_screenshot()` dentro de `inspect_screen` para traer el navegador al frente al capturar WhatsApp Web / Gmail y luego devolver a J.A.R.V.I.S. al frente.
  - Se optimizó la visión usando JPEG 1280px (~100 KB) + `gemini-3.5-flash-lite` (~2.2s), manteniendo `gemini-3.6-flash` como cerebro principal.

---

## 4. Cómo instalarlo en la laptop (paso a paso)
1. Clonar el repo:
   ```powershell
   git clone https://github.com/B-randon36/IAasistente.git
   cd IAasistente
   ```
2. Instalar dependencias de Node y compilar el frontend:
   ```powershell
   npm install
   npm run build
   ```
3. Crear el entorno virtual de Python (Python 3.11–3.13) e instalar dependencias:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\pip.exe install google-antigravity python-dotenv requests ddgs mss pillow
   ```
4. Crear `.env.local` en la raíz del proyecto (este archivo NO se sube a GitHub):
   ```env
   JARVIS_ENGINE=antigravity
   GEMINI_API_KEY=TU_CLAVE_AQUI
   JARVIS_ALLOW_WRITES=1
   JARVIS_MODEL=gemini-3.6-flash
   VITE_LANG=es-ES
   ```
5. Ejecutar como app de escritorio (`npm run desktop` o doble clic en `Iniciar_JARVIS.vbs`) o en modo consola con logs (`npm start`). Opcionalmente crear un acceso directo en el Escritorio apuntando a `wscript.exe "<ruta>\Iniciar_JARVIS.vbs"` con el ícono `public\jarvis.ico`.

---

## 5. Qué se tiene preparado o pensado para después
1. **Validar `inspect_screen` en la laptop:** confirmar que `_focus_window` enfoca correctamente el navegador antes de capturar WhatsApp Web y Gmail (si la laptop usa Chrome/Edge/Opera, ajustar el orden de títulos si hace falta).
2. **Consultas ilimitadas sin límites de Free Tier de Gemini:**
   - Opción A: instalar **Ollama** en local (si la laptop tiene GPU/RAM suficiente, p. ej. `qwen2.5:7b` o `qwen2.5:3b`) y descomentar `JARVIS_OPENAI_BASE_URL=http://localhost:11434/v1` en `.env.local` (el worker ya lo soporta).
   - Opción B: activar Tier 1 (pago por uso) en Google AI Studio o conectar Groq vía `JARVIS_OPENAI_BASE_URL`.
3. **Transcripción de voz por servidor (`/stt` con Gemini o Whisper local):** opcional si en el futuro se quiere usar desde navegadores sin Web Speech API (como Opera GX o Firefox) o mejorar aún más la precisión en español.
4. **Nuevas habilidades personalizadas en `bridge/antigravity_worker.py`:** atajos de sitios/apps personales del usuario (`SITE_ALIASES` / `APP_ALIASES`), control de brillo/energía/reproducción multimedia, lectura de correo vía API o automatizaciones extra.
