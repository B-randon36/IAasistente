/**
 * J.A.R.V.I.S. Desktop App Launcher.
 *
 * Starts the Antigravity bridge + frontend preview server silently, waits until
 * ready, and opens JARVIS in a dedicated standalone Chrome/Edge App Window
 * (no address bar, no tabs, persistent mic permission). When you close the
 * JARVIS window, both background servers shut down automatically.
 */

import { spawn } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, openSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const SCRIPTS_DIR = dirname(fileURLToPath(import.meta.url))
const REPO_ROOT = resolve(SCRIPTS_DIR, '..')
const PORT = Number(process.env.PORT) || 5173
const URL = `http://localhost:${PORT}`
const PROFILE_DIR = join(homedir(), '.jarvis', 'desktop-profile')

function vendorWasm() {
  const from = join(REPO_ROOT, 'node_modules', '@mediapipe', 'tasks-vision', 'wasm')
  const to = join(REPO_ROOT, 'public', 'mediapipe')
  if (!existsSync(from) || existsSync(join(to, 'vision_wasm_internal.wasm'))) return
  try {
    mkdirSync(to, { recursive: true })
    cpSync(from, to, { recursive: true })
  } catch {
    /* optional */
  }
}

async function isUp(url) {
  try {
    const res = await fetch(url, { signal: AbortSignal.timeout(800) })
    return res.ok
  } catch {
    return false
  }
}

async function waitForServer(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await isUp(url)) return true
    await new Promise((r) => setTimeout(r, 250))
  }
  return false
}

function findAppBrowser() {
  const candidates = [
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
    join(process.env.LOCALAPPDATA ?? '', 'Google', 'Chrome', 'Application', 'chrome.exe'),
    'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
    'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  ]
  return candidates.find((p) => p && existsSync(p)) ?? null
}

vendorWasm()
mkdirSync(PROFILE_DIR, { recursive: true })

const LOG_FD = openSync(join(REPO_ROOT, 'jarvis-desktop.log'), 'w')
const children = []
const spawnHidden = (cmd, args, env = {}) => {
  const child = spawn(cmd, args, {
    cwd: REPO_ROOT,
    env: { ...process.env, ...env },
    stdio: ['ignore', LOG_FD, LOG_FD],
    windowsHide: true,
  })
  children.push(child)
  return child
}

let stopping = false
function shutdown(code = 0) {
  if (stopping) return
  stopping = true
  for (const c of children) {
    try {
      c.kill('SIGTERM')
    } catch {
      /* already exited */
    }
  }
  setTimeout(() => process.exit(code), 300)
}

process.on('SIGINT', () => shutdown(0))
process.on('SIGTERM', () => shutdown(0))

// Start bridge if not already running
if (!(await isUp('http://127.0.0.1:8787/health'))) {
  spawnHidden(process.execPath, [join(REPO_ROOT, 'bridge', 'server.mjs')])
}

// Start frontend preview server if not already running
if (!(await isUp(URL))) {
  spawnHidden(process.execPath, [
    join(REPO_ROOT, 'node_modules', 'vite', 'bin', 'vite.js'),
    'preview',
    '--port',
    String(PORT),
    '--strictPort',
  ])
}

const ready = await waitForServer(URL)
if (!ready) {
  console.error('[jarvis-desktop] Frontend did not start in time.')
  shutdown(1)
}

const browser = findAppBrowser()
if (!browser) {
  console.error('[jarvis-desktop] Chrome or Edge not found.')
  shutdown(1)
}

const appWindow = spawn(
  browser,
  [
    `--app=${URL}`,
    `--user-data-dir=${PROFILE_DIR}`,
    '--window-size=1280,820',
    '--no-first-run',
    '--no-default-browser-check',
  ],
  {
    cwd: REPO_ROOT,
    stdio: 'ignore',
  },
)

appWindow.on('exit', () => {
  shutdown(0)
})
