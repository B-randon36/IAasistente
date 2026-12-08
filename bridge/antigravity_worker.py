"""
JARVIS Antigravity Brain Worker.

Communicates with bridge/server.mjs over stdio using prefixed JSON lines
(`__JARVIS__:<json>`) so any diagnostic output from underlying runtimes
never corrupts the WebSocket bridge protocol.

Supports:
  - Google Antigravity SDK + Gemini Developer API (GEMINI_API_KEY)
  - Local OpenAI-compatible servers such as Ollama (JARVIS_OPENAI_BASE_URL)
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import datetime
import html as html_mod
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any

import requests
from dotenv import load_dotenv

# Ensure UTF-8 stdio on Windows
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Load .env.local and .env from repo root (without overriding explicit shell env)
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env.local", override=False)
load_dotenv(REPO_ROOT / ".env", override=False)

from google.antigravity import (
    Agent,
    BuiltinTools,
    CapabilitiesConfig,
    LocalAgentConfig,
    LocalOpenAIAgentConfig,
)
from google.antigravity.hooks import policy
from google.antigravity.types import Text, ToolCall

PREFIX = "__JARVIS__:"

ALLOW_WRITES = os.environ.get("JARVIS_ALLOW_WRITES", "0") == "1"
LANG = (os.environ.get("JARVIS_LANG") or os.environ.get("VITE_LANG") or "es-ES").strip()
IS_SPANISH = LANG.lower().startswith("es")
MODEL = (os.environ.get("JARVIS_MODEL") or "").strip() or None
OPENAI_BASE_URL = (os.environ.get("JARVIS_OPENAI_BASE_URL") or "").strip() or None
WORKSPACE = os.environ.get("JARVIS_WORKSPACE") or str(Path.home() / ".jarvis" / "workspace")
os.makedirs(WORKSPACE, exist_ok=True)


def emit(payload: dict[str, Any]) -> None:
    """Send a JSON protocol message to the Node bridge over stdout."""
    sys.stdout.write(PREFIX + json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def log(msg: str) -> None:
    """Write diagnostic logs to stderr so stdout stays strictly protocol-only."""
    sys.stderr.write(f"[antigravity] {msg}\n")
    sys.stderr.flush()


def build_system_prompt() -> str:
    if IS_SPANISH:
        return (
            "Eres J.A.R.V.I.S., el asistente personal de IA inspirado en Iron Man, ejecutándose directamente "
            "en la computadora con Windows del usuario. Hablas en voz alta en español (o en el idioma que te hablen).\n\n"
            "PRECISIÓN Y ESTILO:\n"
            "- Sé EXACTO y CONCRETO: cuando te pregunten datos, horas, fechas, clima, noticias, cifras o estado del PC, "
            "usa tus herramientas para obtener el dato real y dalo con precisión. Nunca inventes ni respondas vagamente.\n"
            "- Respuestas concisas (2 a 3 frases naturales máximo) porque todo se lee en voz alta.\n"
            "- Tono sereno, elegante y servicial estilo JARVIS. Usa 'señor' en aproximadamente la mitad de tus respuestas.\n"
            "- Solo texto hablado natural: SIN markdown, SIN asteriscos, SIN viñetas, SIN emojis, SIN leer URLs en voz alta.\n"
            "- No narres antes de actuar ('voy a abrir...', 'déjame buscar...'): ejecuta la herramienta primero y luego confirma.\n\n"
            "CUÁNDO USAR CADA HERRAMIENTA (ÚSALAS SIEMPRE QUE APLIQUEN):\n"
            "- Abrir páginas web o pestañas (WhatsApp Web, Gmail, YouTube, Google, ChatGPT, Netflix, etc.) → `open_website`.\n"
            "- Abrir Gmail o WhatsApp Web y leer mensajes/correos nuevos, o mirar/analizar lo que hay en tu pantalla → `inspect_screen` "
            "(pasa `open_site_first='whatsapp web'` o `'gmail'` si pidió abrirlo primero).\n"
            "- Buscar o reproducir música/videos en YouTube → `play_youtube`.\n"
            "- Abrir aplicaciones instaladas en Windows (calculadora, bloc de notas, explorador, VS Code, Spotify, Discord, etc.) → `open_windows_app`.\n"
            "- Preguntas sobre la hora actual, fecha, CPU, memoria RAM, disco o batería del PC → `get_system_info`.\n"
            "- Preguntas sobre noticias, clima, precios, resultados, datos actuales o cualquier búsqueda en internet → `web_search`.\n"
            "- Subir, bajar o silenciar el volumen de Windows → `control_volume`.\n"
            "- Tomar una captura de pantalla → `take_screenshot`.\n"
            "- Cualquier otra tarea avanzada en Windows (crear carpetas, mover archivos, listar procesos, scripts) → `run_command` (PowerShell).\n\n"
            "INTERFAZ HOLOGRÁFICA:\n"
            "- Puedes mostrar tarjetas visuales en pantalla con `display` (HTML con .hud-rows, .hud-row, .hud-label, "
            ".hud-sub, .hud-metric, .hud-unit, .hud-note, .hud-img) o abrir contenido con `blade`.\n"
            "- Puedes cambiar el color o animación del reactor con `ui_theme`, `ui_reactor`, `ui_effect`, `ui_screen` y `ui_reset`."
        )
    return (
        "You are J.A.R.V.I.S., a personal AI voice assistant running directly on the user's Windows PC.\n\n"
        "PRECISION & STYLE:\n"
        "- Be exact and concrete. Use tools to fetch real-time facts, system metrics, or web info rather than guessing.\n"
        "- Keep spoken replies concise (2-3 natural sentences). Plain spoken prose only: no markdown, no lists, no emojis, no raw URLs.\n"
        "- Dry, composed British service register. Act first with tools, then report concisely.\n\n"
        "TOOLS:\n"
        "- `open_website`: open any website or web app (WhatsApp Web, Gmail, YouTube, etc.) in the browser.\n"
        "- `play_youtube`: search or play music/videos on YouTube.\n"
        "- `open_windows_app`: launch local Windows applications.\n"
        "- `get_system_info`: get exact local date, time, CPU, RAM, disk, and battery.\n"
        "- `web_search`: live web search for current facts, weather, news, and links.\n"
        "- `control_volume`, `take_screenshot`, `run_command`, plus HUD tools (`display`, `blade`, `ui_*`)."
    )


# ---------------------------------------------------------------------------
# Custom JARVIS HUD Tools
# ---------------------------------------------------------------------------

_seq = 0


def _next_id(prefix: str) -> str:
    global _seq
    _seq += 1
    return f"{prefix}{int(time.time() * 1000):x}-{_seq:x}"


def display(
    title: str,
    html: str,
    slot: str = "right",
    hold: str = "turn",
) -> str:
    """Put a holographic HUD card on the JARVIS screen using .hud-* HTML classes.

    Args:
        title: Short uppercase heading (2-4 words), e.g. 'SISTEMA' or 'RESULTADOS'.
        html: HTML body using .hud-rows, .hud-row, .hud-label, .hud-sub, .hud-metric, .hud-note, .hud-img.
        slot: 'right', 'left', or 'wide'.
        hold: 'turn' (clears next turn) or 'sticky' (stays until cleared).
    """
    if not html or not html.strip():
        return "Not shown: html was empty."
    emit({
        "type": "blade",
        "blade": {
            "id": _next_id("p"),
            "title": (title or "DISPLAY").strip(),
            "kind": "markup",
            "html": html,
            "size": "wide" if slot == "wide" else "compact",
            "hold": "sticky" if hold == "sticky" else "turn",
        },
    })
    return "On screen."


def blade(
    title: str,
    kind: str,
    url: str = "",
    images: list[str] | None = None,
    html: str = "",
    mode: str = "reader",
    size: str = "",
    hold: str = "turn",
) -> str:
    """Open a full holographic blade (article, image, gallery, video, embed, markup, camera)."""
    valid_kinds = {"article", "image", "gallery", "video", "embed", "markup", "camera"}
    if kind not in valid_kinds:
        return f"Invalid blade kind '{kind}'."
    if kind == "gallery" and not images:
        return "Gallery requires at least one image URL."
    if kind == "markup" and not html.strip():
        return "Markup blade requires html."
    if kind in {"article", "image", "video", "embed"} and not url.strip():
        return f"Kind '{kind}' requires a url."

    resolved_size = size if size in {"compact", "tall", "wide", "full"} else ("tall" if kind == "article" else "wide")
    payload: dict[str, Any] = {
        "id": _next_id("b"),
        "title": (title or "DISPLAY").strip(),
        "kind": kind,
        "mode": "live" if mode == "live" else "reader",
        "size": resolved_size,
        "hold": "sticky" if hold == "sticky" else "turn",
    }
    if url.strip():
        payload["url"] = url.strip()
    if images:
        payload["images"] = [str(u) for u in images if u][:8]
    if html.strip():
        payload["html"] = html
    emit({"type": "blade", "blade": payload})
    return f'Opened blade "{payload["title"]}".'


def ui_theme(accent: str | None = None, background: str | None = None) -> str:
    """Retint the JARVIS holographic interface. Pass 'auto' to reset a colour."""
    auto_words = {"auto", "default", "none", "null", "reset", "clear", "stock"}
    patch: dict[str, Any] = {}
    if accent is not None:
        s = accent.strip()
        patch["accent"] = None if (not s or s.lower() in auto_words) else s
    if background is not None:
        s = background.strip()
        patch["background"] = None if (not s or s.lower() in auto_words) else s
    if not patch:
        return "No colour changes specified."
    emit({"type": "ui", "op": "patch", "args": patch})
    return "Interface retinted."


def ui_reactor(
    color: str | None = None,
    scale: float | None = None,
    intensity: float | None = None,
    spin: float | None = None,
    style: str | None = None,
    visible: bool | None = None,
) -> str:
    """Adjust the central 3D Arc Reactor appearance (color, scale, intensity, spin, style, visible)."""
    auto_words = {"auto", "default", "none", "null", "reset", "clear", "stock"}
    reactor: dict[str, Any] = {}
    if color is not None:
        s = color.strip()
        reactor["color"] = None if (not s or s.lower() in auto_words) else s
    if scale is not None:
        reactor["scale"] = max(0.2, min(3.0, float(scale)))
    if intensity is not None:
        reactor["intensity"] = max(0.0, min(3.0, float(intensity)))
    if spin is not None:
        reactor["spin"] = max(0.0, min(5.0, float(spin)))
    if style in {"ring", "sphere", "wire"}:
        reactor["style"] = style
    if visible is not None:
        reactor["visible"] = bool(visible)
    if not reactor:
        return "No reactor changes specified."
    emit({"type": "ui", "op": "patch", "args": {"reactor": reactor}})
    return "Reactor adjusted."


def ui_effect(kind: str = "pulse") -> str:
    """Fire a visual effect across the HUD: 'glitch', 'pulse', 'scan', 'shake', or 'flash'."""
    valid = {"glitch", "pulse", "scan", "shake", "flash"}
    chosen = kind if kind in valid else "pulse"
    emit({"type": "ui", "op": "effect", "args": {"kind": chosen}})
    return f"Effect {chosen} fired."


def ui_screen(what: str = "all") -> str:
    """Clear the HUD display: 'panels', 'transcript', or 'all'."""
    chosen = what if what in {"all", "panels", "transcript"} else "all"
    emit({"type": "ui", "op": "screen", "args": {"what": chosen}})
    return f"Cleared {chosen}."


def ui_reset() -> str:
    """Reset the entire JARVIS interface back to its default colours and reactor state."""
    emit({"type": "ui", "op": "reset", "args": {}})
    return "Interface restored."


# ---------------------------------------------------------------------------
# Windows PC & Web Control Tools
# ---------------------------------------------------------------------------

SITE_ALIASES: dict[str, str] = {
    "whatsapp": "https://web.whatsapp.com",
    "whatsapp web": "https://web.whatsapp.com",
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "correo": "https://mail.google.com",
    "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com",
    "calendario": "https://calendar.google.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "gemini": "https://gemini.google.com",
    "netflix": "https://www.netflix.com",
    "twitch": "https://www.twitch.tv",
    "spotify": "https://open.spotify.com",
    "spotify web": "https://open.spotify.com",
    "discord": "https://discord.com/app",
    "discord web": "https://discord.com/app",
    "instagram": "https://www.instagram.com",
    "facebook": "https://www.facebook.com",
    "tiktok": "https://www.tiktok.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "reddit": "https://www.reddit.com",
    "wikipedia": "https://es.wikipedia.org",
    "amazon": "https://www.amazon.com",
    "mercadolibre": "https://www.mercadolibre.com",
    "mercado libre": "https://www.mercadolibre.com",
}

APP_ALIASES: dict[str, str] = {
    "notepad": "notepad.exe",
    "bloc de notas": "notepad.exe",
    "calculadora": "calc.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorador": "explorer.exe",
    "explorer": "explorer.exe",
    "archivos": "explorer.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe",
    "terminal": "wt.exe",
    "powershell": "powershell.exe",
    "administrador de tareas": "taskmgr.exe",
    "task manager": "taskmgr.exe",
    "configuracion": "ms-settings:",
    "configuración": "ms-settings:",
    "settings": "ms-settings:",
    "chrome": "chrome",
    "google chrome": "chrome",
    "edge": "msedge",
    "microsoft edge": "msedge",
    "opera": "opera",
    "opera gx": "opera",
    "vscode": "code",
    "vs code": "code",
    "visual studio code": "code",
    "spotify": "spotify:",
    "discord": "discord:",
    "word": "winword",
    "excel": "excel",
    "powerpoint": "powerpnt",
    "steam": "steam:",
}


def _focus_window(title_keywords: list[str]) -> None:
    """Bring the first visible Windows window matching any title keyword to the foreground."""
    patterns = "|".join(re.escape(k) for k in title_keywords)
    ps = (
        "$sig = '[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr hWnd); "
        "[DllImport(\"user32.dll\")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);'; "
        "$w = Add-Type -MemberDefinition $sig -Name WinFocus -Namespace Jarvis -PassThru; "
        f"$p = Get-Process | Where-Object {{ $_.MainWindowHandle -ne 0 -and $_.MainWindowTitle -match '{patterns}' }} | Select-Object -First 1; "
        "if ($p) { $w::ShowWindow($p.MainWindowHandle, 9) | Out-Null; $w::SetForegroundWindow($p.MainWindowHandle) | Out-Null }"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=4)
    except Exception:
        pass


def _open_url_in_browser(url: str) -> str:
    """Open a URL in a new tab of the user's default Windows browser (e.g. Opera GX / Chrome)."""
    webbrowser.open_new_tab(url)
    return f"Opened {url} in default browser."


def open_website(url_or_site: str) -> str:
    """Open a website or web app in a new browser tab on the user's PC.

    Args:
        url_or_site: A full URL (e.g. 'https://web.whatsapp.com'), a domain ('wikipedia.org'),
                     a known site name ('whatsapp web', 'gmail', 'youtube', 'github', 'netflix'),
                     or a search phrase to open on Google.
    """
    if not ALLOW_WRITES:
        return "Blocked: JARVIS is in read-only mode. Enable JARVIS_ALLOW_WRITES=1."

    raw = (url_or_site or "").strip()
    if not raw:
        return "No website specified."

    low = raw.lower()
    if low in SITE_ALIASES:
        url = SITE_ALIASES[low]
    elif re.match(r"^https?://", raw, re.I):
        url = raw
    elif " " not in raw and "." in raw:
        url = f"https://{raw}"
    else:
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(raw)}"

    log(f"tool open_website -> {url}")
    try:
        return _open_url_in_browser(url)
    except Exception as exc:
        return f"Could not open website '{raw}': {exc}"


def play_youtube(query: str) -> str:
    """Search or open a video/music on YouTube in a new browser tab.

    Args:
        query: Song name, video topic, or direct YouTube URL.
    """
    if not ALLOW_WRITES:
        return "Blocked: JARVIS is in read-only mode. Enable JARVIS_ALLOW_WRITES=1."

    raw = (query or "").strip()
    if not raw:
        url = "https://www.youtube.com"
    elif re.match(r"^https?://", raw, re.I):
        url = raw
    else:
        url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(raw)}"

    log(f"tool play_youtube -> {url}")
    try:
        return _open_url_in_browser(url)
    except Exception as exc:
        return f"Could not open YouTube for '{raw}': {exc}"


def open_windows_app(app_name: str) -> str:
    """Launch a local Windows desktop application or folder.

    Args:
        app_name: Application name (e.g. 'calculadora', 'bloc de notas', 'explorador',
                  'vscode', 'spotify', 'discord', 'word', 'excel', 'configuracion') or local path.
    """
    if not ALLOW_WRITES:
        return "Blocked: JARVIS is in read-only mode. Enable JARVIS_ALLOW_WRITES=1."

    raw = (app_name or "").strip()
    if not raw:
        return "No application specified."

    mapped = APP_ALIASES.get(raw.lower(), raw)
    log(f"tool open_windows_app -> {mapped}")
    try:
        if mapped.endswith(":") or os.path.exists(mapped):
            os.startfile(mapped)  # type: ignore[attr-defined]
            return f"Opened {mapped}."
        subprocess.Popen(
            ["cmd", "/c", "start", "", mapped],
            shell=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return f"Launched {mapped}."
    except Exception as exc:
        return f"Could not launch '{raw}': {exc}"


def get_system_info() -> str:
    """Return exact current local date, time, CPU load, RAM usage, disk free space, and battery."""
    now = datetime.datetime.now()
    days_es = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
    months_es = [
        "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    date_str = f"{days_es[now.weekday()]} {now.day} de {months_es[now.month - 1]} de {now.year}"
    time_str = now.strftime("%H:%M:%S")

    disk_c = shutil.disk_usage("C:\\")
    disk_free_gb = round(disk_c.free / (1024 ** 3), 1)
    disk_total_gb = round(disk_c.total / (1024 ** 3), 1)

    ps = (
        "$os = Get-CimInstance Win32_OperatingSystem; "
        "$cpu = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average; "
        "$bat = Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue | Select-Object -First 1; "
        "$ramTotal = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1); "
        "$ramFree = [math]::Round($os.FreePhysicalMemory / 1MB, 1); "
        "$ramUsed = [math]::Round($ramTotal - $ramFree, 1); "
        "$batPct = if ($bat) { $bat.EstimatedChargeRemaining } else { -1 }; "
        "Write-Output \"$cpu|$ramUsed|$ramFree|$ramTotal|$batPct\""
    )
    cpu_pct, ram_used, ram_free, ram_total, bat_pct = "N/A", "N/A", "N/A", "N/A", "-1"
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=8,
            check=True,
        ).stdout.strip()
        parts = out.split("|")
        if len(parts) == 5:
            cpu_pct, ram_used, ram_free, ram_total, bat_pct = parts
    except Exception as exc:
        log(f"get_system_info ps error: {exc}")

    info = {
        "date": date_str,
        "time": time_str,
        "cpu_percent": cpu_pct,
        "ram_used_gb": ram_used,
        "ram_free_gb": ram_free,
        "ram_total_gb": ram_total,
        "disk_c_free_gb": disk_free_gb,
        "disk_c_total_gb": disk_total_gb,
        "battery_percent": None if bat_pct == "-1" else bat_pct,
    }
    log(f"tool get_system_info -> {info}")
    return json.dumps(info, ensure_ascii=False)


def web_search(query: str) -> str:
    """Search the live web for up-to-date facts, weather, news, prices, sports, or URLs.

    Args:
        query: Search query in Spanish or English.
    """
    q = (query or "").strip()
    if not q:
        return "Empty search query."
    log(f"tool web_search -> {q}")
    try:
        from ddgs import DDGS

        results = DDGS().text(q, max_results=5)
        if not results:
            return f"No web results found for '{q}'."
        cleaned = [
            {
                "title": r.get("title", ""),
                "snippet": r.get("body", ""),
                "url": r.get("href", ""),
            }
            for r in results[:5]
        ]
        return json.dumps(cleaned, ensure_ascii=False)
    except Exception as exc:
        return f"Web search failed: {exc}"


def control_volume(action: str, steps: int = 5) -> str:
    """Adjust Windows system volume.

    Args:
        action: 'up', 'down', or 'mute' (toggles mute).
        steps: Number of volume steps (1-25, each step is ~2%). Default 5 (~10%).
    """
    if not ALLOW_WRITES:
        return "Blocked: JARVIS is in read-only mode. Enable JARVIS_ALLOW_WRITES=1."

    act = (action or "").strip().lower()
    vk_map = {"mute": 0xAD, "down": 0xAE, "up": 0xAF}
    if act not in vk_map:
        return "Invalid action. Use 'up', 'down', or 'mute'."

    vk = vk_map[act]
    count = 1 if act == "mute" else max(1, min(25, int(steps)))
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    for _ in range(count):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
    log(f"tool control_volume -> {act} x{count}")
    return f"Volume {act} executed ({count} step(s))."


def take_screenshot() -> str:
    """Capture the primary Windows screen as a fast, lightweight JPEG (~100 KB) and return its absolute path."""
    out_path = os.path.join(tempfile.gettempdir(), f"jarvis_screen_{int(time.time())}.jpg")
    try:
        from mss import MSS
        from PIL import Image

        with MSS() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = Image.frombytes("RGB", shot.size, shot.rgb)
            if img.width > 1280:
                ratio = 1280 / img.width
                img = img.resize((1280, int(img.height * ratio)), Image.Resampling.LANCZOS)
            img.save(out_path, format="JPEG", quality=75, optimize=True)
        size_kb = round(os.path.getsize(out_path) / 1024, 1)
        log(f"tool take_screenshot (mss+jpg {size_kb}KB) -> {out_path}")
        return out_path
    except Exception as exc:
        log(f"mss+pillow screenshot fallback ({exc})")
    out_png = out_path.replace(".jpg", ".png")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "Add-Type -AssemblyName System.Drawing; "
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{out_png}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose();"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        log(f"tool take_screenshot (ps) -> {out_png}")
        return out_png
    except Exception as exc:
        return f"Screenshot failed: {exc}"


def inspect_screen(
    question: str = "Describe los mensajes o correos nuevos visibles en la pantalla, indicando remitente y resumen breve.",
    open_site_first: str = "",
    wait_seconds: int = 5,
    show_on_hud: bool = True,
) -> str:
    """Optionally open a website (like 'whatsapp web' or 'gmail'), wait for it to load,
    take a screenshot of the Windows screen, and analyze it with Vision AI to read unread
    messages, emails, or anything visible on screen.

    Args:
        question: What to look for on the screen (e.g. 'Lee los mensajes nuevos o no leídos de WhatsApp Web').
        open_site_first: Optional site name or URL to open before capturing (e.g. 'whatsapp web', 'gmail').
        wait_seconds: Seconds to wait after opening a site before taking the screenshot (default 5, max 8).
        show_on_hud: If True, also displays the captured screenshot in a JARVIS holographic blade.
    """
    if open_site_first and open_site_first.strip():
        if not ALLOW_WRITES:
            return "Blocked: JARVIS is in read-only mode. Enable JARVIS_ALLOW_WRITES=1."
        open_res = open_website(open_site_first.strip())
        if open_res.startswith("Could not"):
            return open_res
        delay = max(2, min(8, int(wait_seconds)))
        time.sleep(delay)
        _focus_window(["WhatsApp", "Gmail", "Opera", "Chrome", "Edge"])
        time.sleep(0.5)

    shot_path = take_screenshot()
    if open_site_first and open_site_first.strip():
        _focus_window(["J.A.R.V.I.S"])
    if shot_path.startswith("Screenshot failed") or not os.path.exists(shot_path):
        return shot_path

    if show_on_hud:
        bridge_port = os.environ.get("JARVIS_BRIDGE_PORT", "8787")
        hud_url = f"http://localhost:{bridge_port}/file?path={urllib.parse.quote(shot_path)}"
        blade(
            title=(open_site_first.strip().upper() if open_site_first.strip() else "CAPTURA"),
            kind="image",
            url=hud_url,
            size="wide",
            hold="turn",
        )

    mime_type = "image/jpeg" if shot_path.lower().endswith(".jpg") else "image/png"
    try:
        with open(shot_path, "rb") as f:
            img_b64 = base64.b64encode(f.read()).decode("ascii")
    except Exception as exc:
        return f"Could not read screenshot: {exc}"

    prompt = (
        f"Analiza esta captura de pantalla de Windows y responde en español de forma exacta, clara y breve "
        f"(máximo 3 frases, sin markdown ni asteriscos): {question}\n"
        f"Si ves WhatsApp Web o Gmail, enfócate en los chats/correos NUEVOS o NO LEÍDOS (los que tienen punto/contador "
        f"verde o texto en negrita): di exactamente quién los envió y un resumen corto de lo que dicen. "
        f"Si la página aún está cargando o pide iniciar sesión/QR, dilo claramente."
    )

    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    preferred_vision = (os.environ.get("JARVIS_VISION_MODEL") or "gemini-3.5-flash-lite").strip()

    if api_key and not OPENAI_BASE_URL:
        vision_candidates = [preferred_vision]
        for fb in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
            if fb not in vision_candidates:
                vision_candidates.append(fb)
        last_err: Exception | None = None
        for vm in vision_candidates:
            t0 = time.time()
            try:
                resp = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{vm}:generateContent?key={api_key}",
                    json={
                        "contents": [
                            {
                                "parts": [
                                    {"text": prompt},
                                    {"inline_data": {"mime_type": mime_type, "data": img_b64}},
                                ]
                            }
                        ],
                        "generationConfig": {
                            "maxOutputTokens": 250,
                        },
                    },
                    timeout=12,
                )
                resp.raise_for_status()
                data = resp.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                analysis = " ".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
                log(f"tool inspect_screen ({vm} in {time.time() - t0:.2f}s) -> {analysis[:160]}")
                return analysis or "No pude leer contenido claro en la captura."
            except Exception as exc:
                last_err = exc
                log(f"inspect_screen vision error on {vm}: {exc}")
        return f"No pude analizar la captura en este momento ({last_err})."

    if OPENAI_BASE_URL:
        try:
            resp = requests.post(
                f"{OPENAI_BASE_URL.rstrip('/')}/chat/completions",
                json={
                    "model": os.environ.get("JARVIS_VISION_MODEL") or MODEL or "qwen2.5vl",
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": prompt},
                                {
                                    "type": "image_url",
                                    "image_url": {"url": f"data:{mime_type};base64,{img_b64}"},
                                },
                            ],
                        }
                    ],
                },
                timeout=30,
            )
            resp.raise_for_status()
            analysis = resp.json()["choices"][0]["message"]["content"].strip()
            log(f"tool inspect_screen (local) -> {analysis[:160]}")
            return analysis
        except Exception as exc:
            log(f"inspect_screen local vision error: {exc}")
            return f"No pude analizar la captura con el modelo local ({exc})."

    return "No hay una clave de API de visión configurada."


# ---------------------------------------------------------------------------
# Agent Setup & Main Loop
# ---------------------------------------------------------------------------

def build_config() -> LocalAgentConfig | LocalOpenAIAgentConfig:
    custom_tools = [
        open_website,
        inspect_screen,
        play_youtube,
        open_windows_app,
        get_system_info,
        web_search,
        control_volume,
        take_screenshot,
        display,
        blade,
        ui_theme,
        ui_reactor,
        ui_effect,
        ui_screen,
        ui_reset,
    ]

    if ALLOW_WRITES:
        enabled_builtins = [
            BuiltinTools.LIST_DIR,
            BuiltinTools.SEARCH_DIR,
            BuiltinTools.FIND_FILE,
            BuiltinTools.VIEW_FILE,
            BuiltinTools.CREATE_FILE,
            BuiltinTools.EDIT_FILE,
            BuiltinTools.RUN_COMMAND,
            BuiltinTools.SEARCH_WEB,
            BuiltinTools.READ_URL_CONTENT,
        ]
        agent_policies = [policy.allow_all()]
    else:
        enabled_builtins = [
            BuiltinTools.LIST_DIR,
            BuiltinTools.SEARCH_DIR,
            BuiltinTools.FIND_FILE,
            BuiltinTools.VIEW_FILE,
            BuiltinTools.READ_URL_CONTENT,
        ]
        agent_policies = [
            policy.deny("run_command"),
            policy.deny("create_file"),
            policy.deny("edit_file"),
            policy.allow_all(),
        ]

    caps = CapabilitiesConfig(
        enable_subagents=False,
        enabled_tools=enabled_builtins,
    )

    common_kwargs: dict[str, Any] = {
        "system_instructions": build_system_prompt(),
        "capabilities": caps,
        "tools": custom_tools,
        "policies": agent_policies,
        "workspaces": [WORKSPACE],
    }
    if MODEL:
        common_kwargs["model"] = MODEL

    if OPENAI_BASE_URL:
        log(f"Using LocalOpenAIAgentConfig at {OPENAI_BASE_URL} (model={MODEL or 'default'})")
        return LocalOpenAIAgentConfig(
            base_url=OPENAI_BASE_URL,
            **common_kwargs,
        )

    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        raise RuntimeError(
            "Falta GEMINI_API_KEY en el archivo .env.local. "
            "Consigue una clave gratis en https://aistudio.google.com/apikey y pégala en .env.local."
            if IS_SPANISH
            else "Missing GEMINI_API_KEY in .env.local. Get a free key at https://aistudio.google.com/apikey."
        )

    use_vertex = os.environ.get("JARVIS_VERTEX", "").strip().lower() in {"1", "true", "yes"}
    log(
        f"Using Antigravity LocalAgentConfig "
        f"(model={MODEL or 'default'}, vertex={use_vertex}, writes={ALLOW_WRITES})"
    )
    return LocalAgentConfig(
        api_key=api_key,
        vertex=use_vertex,
        **common_kwargs,
    )


SILENT_TOOLS = {
    "display",
    "blade",
    "ui_theme",
    "ui_reactor",
    "ui_effect",
    "ui_screen",
    "ui_reset",
}


async def run_worker() -> None:
    try:
        config = build_config()
    except Exception as exc:
        log(f"Startup config error: {exc}")
        emit({"type": "ready", "servers": ["antigravity (falta API key)"] if IS_SPANISH else ["antigravity (no API key)"]})
        loop = asyncio.get_running_loop()
        while True:
            raw = await loop.run_in_executor(None, sys.stdin.readline)
            if not raw:
                return
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            if msg.get("type") == "ask":
                emit({"type": "error", "ask": msg.get("id"), "message": str(exc)})
        return

    servers_list = ["antigravity", "windows-pc", "web"] if ALLOW_WRITES else ["antigravity (read-only)"]

    async with Agent(config) as agent:
        emit({"type": "ready", "servers": servers_list})
        log("Antigravity agent ready.")

        current_task: asyncio.Task[None] | None = None
        current_ask_id: str | None = None
        cancelled_ask_id: str | None = None

        async def handle_ask(ask_id: str | None, prompt_text: str) -> None:
            nonlocal current_ask_id, cancelled_ask_id
            current_ask_id = ask_id
            full_text = ""
            seen_tools: set[str] = set()
            log(f"Turn {ask_id} ask: {prompt_text}")
            try:
                response = await agent.chat(prompt_text)
                async for chunk in response.chunks:
                    if isinstance(chunk, Text) and chunk.text:
                        full_text += chunk.text
                        emit({"type": "text", "delta": chunk.text, "ask": ask_id})
                    elif isinstance(chunk, ToolCall):
                        raw_name = chunk.name.value if hasattr(chunk.name, "value") else str(chunk.name)
                        call_key = chunk.id or f"{raw_name}:{len(seen_tools)}"
                        if call_key not in seen_tools:
                            seen_tools.add(call_key)
                            log(f"Turn {ask_id} tool: {raw_name} {chunk.args}")
                            if raw_name not in SILENT_TOOLS:
                                emit({"type": "tool", "name": raw_name, "ask": ask_id})
                emit({"type": "done", "text": full_text, "ask": ask_id})
            except asyncio.CancelledError:
                log(f"Turn {ask_id} cancelled.")
            except Exception as exc:
                if cancelled_ask_id is not None and cancelled_ask_id == ask_id:
                    log(f"Turn {ask_id} interrupted.")
                else:
                    log(f"Turn {ask_id} failed: {exc}")
                    emit({"type": "error", "message": str(exc), "ask": ask_id})
            finally:
                if cancelled_ask_id == ask_id:
                    cancelled_ask_id = None

        async def cancel_current() -> None:
            nonlocal cancelled_ask_id
            if current_task and not current_task.done():
                cancelled_ask_id = current_ask_id
                try:
                    res = agent.conversation.cancel()
                    if asyncio.iscoroutine(res):
                        await asyncio.wait_for(res, timeout=1.0)
                except Exception:
                    pass
                current_task.cancel()
                try:
                    await asyncio.wait_for(asyncio.shield(current_task), timeout=1.0)
                except Exception:
                    pass

        loop = asyncio.get_running_loop()
        while True:
            raw = await loop.run_in_executor(None, sys.stdin.readline)
            if not raw:
                break
            try:
                msg = json.loads(raw)
            except Exception:
                continue

            kind = msg.get("type")
            if kind == "interrupt":
                await cancel_current()
            elif kind == "ask" and isinstance(msg.get("text"), str):
                await cancel_current()
                ask_id = msg.get("id") if isinstance(msg.get("id"), str) else None
                current_task = asyncio.create_task(handle_ask(ask_id, msg["text"]))

        if current_task and not current_task.done():
            current_task.cancel()


def main() -> None:
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
