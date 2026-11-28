import asyncio
import base64
import ctypes
import datetime
import html
import http.server
import json
import os
import re
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from groq import Groq
import edge_tts
from dotenv import load_dotenv

try:
    import winreg
except ImportError:
    winreg = None

# Works as .py, standalone .exe, and Program Files installed app
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
    DATA_DIR = os.path.join(os.getenv("APPDATA") or BASE_DIR, "NovaAI")
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = BASE_DIR
    DATA_DIR = BASE_DIR

os.makedirs(DATA_DIR, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))
load_dotenv(os.path.join(DATA_DIR, ".env"))

PORT = 8000
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
CONTACTS_FILE = os.path.join(DATA_DIR, "contacts.json")
MEMORY_FILE = os.path.join(DATA_DIR, "memory.json")
LATENCY_LOG = os.path.join(DATA_DIR, "latency_log.csv")
MODEL = "openai/gpt-oss-120b"
VISION_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"
MAX_TURNS = 12

pending_alerts = []
active_document = {"name": "", "chunks": []}

def log_latency(agent_name, stt_ms, llm_ms, tts_ms):
    file_exists = os.path.exists(LATENCY_LOG)
    try:
        with open(LATENCY_LOG, "a", encoding="utf-8") as f:
            if not file_exists:
                f.write("timestamp,agent,stt_ms,llm_ms,tts_ms,total_ms\n")
            total = stt_ms + llm_ms + tts_ms
            ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            f.write(f"{ts},{agent_name},{stt_ms},{llm_ms},{tts_ms},{total}\n")
    except Exception:
        pass

# ==========================================
# 💾 PERSISTENT DATA & DYNAMIC GROQ CLIENT
# ==========================================
DEFAULT_CONTACTS = {
    "neha": "919876543210",
    "mom": "919876543211",
    "dad": "919876543212",
}

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

contacts = load_json(CONTACTS_FILE, DEFAULT_CONTACTS.copy())
save_json(CONTACTS_FILE, contacts)
memories = load_json(MEMORY_FILE, [])

current_config = load_json(CONFIG_FILE, {"agent": "nova", "user_name": "", "location": "", "groq_api_key": ""})
current_config.setdefault("user_name", "")
current_config.setdefault("location", "")
current_config.setdefault("groq_api_key", "")

def get_client():
    api_key = current_config.get("groq_api_key", "").strip() or os.getenv("GROQ_API_KEY", "").strip()
    return Groq(api_key=api_key) if api_key else None

client = get_client()

# ==========================================
# 🚀 WINDOWS AUTO-START REGISTRY HELPER
# ==========================================
def get_autostart_enabled():
    if not winreg:
        return False
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
        winreg.QueryValueEx(key, "NovaAI")
        winreg.CloseKey(key)
        return True
    except Exception:
        return False

def set_autostart(enable):
    if not winreg:
        return False
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_SET_VALUE)
        if enable:
            cmd = f'"{sys.executable}"' if getattr(sys, "frozen", False) else f'"{sys.executable}" "{os.path.abspath(__file__)}"'
            winreg.SetValueEx(key, "NovaAI", 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(key, "NovaAI")
            except FileNotFoundError:
                pass
        winreg.CloseKey(key)
        return True
    except Exception:
        return False

# ==========================================
# 👤 PERSONAS
# ==========================================
PERSONAS = {
    "nova": {
        "name": "Nova",
        "wake_words": ["hey nova", "nova", "hi nova", "nowa", "noah", "nava", "no va", "नोवा"],
        "voice": "hi-IN-SwaraNeural",
        "avatar": "/assets/nova.png",
        "vrm": "/assets/nova.vrm",
        "fallback_emoji": "👰🏽‍♀️",
        "color": "#e11d48",
        "gold": "#fbbf24",
        "prompt": (
            "You are Nova, a warm, intelligent Indian female AI desktop assistant. "
            "Reply in natural Hinglish using feminine Hindi grammar (e.g., 'मैं कर सकती हूँ', 'मैंने कर दिया है'). "
            "Write Hindi words in Devanagari and common English words in English. "
            "Keep replies short (1-2 sentences). No markdown, bullet points, or emojis. "
            "When a tool returns SUCCESS, ALWAYS confirm the action cheerfully—NEVER say you cannot do it."
        ),
    },
    "alexa": {
        "name": "Alexa",
        "wake_words": ["hey alexa", "alexa", "hi alexa", "alex", "अलेक्सा"],
        "voice": "en-IN-NeerjaNeural",
        "avatar": "/assets/alexa.png",
        "vrm": "/assets/alexa.vrm",
        "fallback_emoji": "👩🏻‍💻",
        "color": "#0ea5e9",
        "gold": "#38bdf8",
        "prompt": (
            "You are Alexa, a crisp, helpful female AI desktop assistant. "
            "Reply in clear, friendly English or light Hinglish. "
            "Keep replies short (1-2 sentences). No markdown, bullet points, or emojis. "
            "When a tool returns SUCCESS, ALWAYS confirm the action cheerfully—NEVER say you cannot do it."
        ),
    },
    "mike": {
        "name": "Mike",
        "wake_words": ["hey mike", "mike", "hi mike", "mic", "माइक"],
        "voice": "hi-IN-MadhurNeural",
        "avatar": "/assets/mike.png",
        "vrm": "/assets/mike.vrm",
        "fallback_emoji": "🧑🏽‍🚀",
        "color": "#10b981",
        "gold": "#34d399",
        "prompt": (
            "You are Mike, a cool, energetic male AI desktop assistant. "
            "Reply in natural Hinglish using masculine Hindi grammar (e.g., 'मैं कर सकता हूँ', 'मैंने कर दिया है'). "
            "Write Hindi words in Devanagari and common English words in English. "
            "Keep replies short (1-2 sentences). No markdown, bullet points, or emojis. "
            "When a tool returns SUCCESS, ALWAYS confirm the action cheerfully—NEVER say you cannot do it."
        ),
    },
}

if current_config.get("agent") not in PERSONAS:
    current_config["agent"] = "nova"

chat_history = []

def chunk_document(text, chunk_size=700):
    clean = re.sub(r"\s+", " ", text).strip()
    return [clean[i:i + chunk_size] for i in range(0, len(clean), chunk_size)] if clean else []

def retrieve_doc_context(query, top_k=3):
    if not active_document["chunks"]:
        return ""
    q_words = set(re.findall(r"\w+", query.lower()))
    scored = []
    for idx, ch in enumerate(active_document["chunks"]):
        c_words = set(re.findall(r"\w+", ch.lower()))
        scored.append((len(q_words & c_words), idx, ch))
    scored.sort(key=lambda x: (-x[0], x[1]))
    top_chunks = [c for _, _, c in scored[:top_k]]
    return f"\n\n[Relevant excerpts from {active_document['name']}]\n" + "\n---\n".join(top_chunks)

def build_system_prompt(user_query=""):
    p = PERSONAS[current_config["agent"]]
    extra = ""
    if current_config.get("user_name"):
        extra += f"\nThe user's name is {current_config['user_name']}. Address them naturally by their name."
    if memories:
        extra += "\nLong-term facts you remember about the user:\n- " + "\n- ".join(memories[-20:])
    if active_document["chunks"]:
        extra += retrieve_doc_context(user_query)
    return {"role": "system", "content": p["prompt"] + extra}

# ==========================================
# ✨ DYNAMIC AI LIVE PREVIEW & CO-WRITER
# ==========================================
def generate_ai_preview(user_idea=""):
    if not client:
        return {"preview": "Add your Groq API Key in Settings -> User & App", "ideas": []}
    agent_name = PERSONAS[current_config["agent"]]["name"]
    now_str = datetime.datetime.now().strftime("%I:%M %p, %A")
    recent = " | ".join([m["content"][:80] for m in chat_history[-4:]]) if chat_history else "None"

    if user_idea.strip():
        prompt = (
            f"The user wants to write/preview an action or message for their desktop AI assistant ({agent_name}). "
            f"User's rough idea: '{user_idea}'. "
            "Return ONLY a JSON object with keys: 'preview' (polished command/message, 1-2 sentences) and 'ideas' (list of 3 short follow-ups)."
        )
    else:
        prompt = (
            f"Current time: {now_str}. Active assistant: {agent_name}. Recent chat: {recent}. "
            "Generate 5 fresh, useful desktop commands (Bluetooth, brightness, screenshot, WhatsApp, YouTube, weather, vision, folders). "
            "Return ONLY a JSON object with keys: 'preview' (#1 featured command) and 'ideas' (list of 4 short commands)."
        )

    try:
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": "Return valid JSON only. No markdown fences."}, {"role": "user", "content": prompt}],
            temperature=0.8,
        )
        raw = re.sub(r"^```json\s*|\s*```$", "", resp.choices[0].message.content.strip(), flags=re.S).strip()
        data = json.loads(raw)
        return {
            "preview": str(data.get("preview", "Turn on Bluetooth")),
            "ideas": [str(x) for x in data.get("ideas", [])][:4],
        }
    except Exception:
        return {
            "preview": "Turn on Bluetooth",
            "ideas": ["Set brightness to 50%", "Take a screenshot", "Look at my screen"],
        }

# ==========================================
# 🌐 FREE LIVE INTERNET SEARCH & AUTOCOMPLETE
# ==========================================
def fetch_live_suggestions(query):
    if not query.strip():
        return []
    try:
        url = f"https://suggestqueries.google.com/complete/search?client=firefox&q={urllib.parse.quote(query)}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list):
                return data[1][:6]
    except Exception:
        pass
    return []

def fetch_web_context(query):
    snippets = []
    try:
        ddg_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(query)}&format=json&no_html=1&skip_disambig=1"
        req = urllib.request.Request(ddg_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if data.get("AbstractText"):
                snippets.append(data["AbstractText"])
            for topic in data.get("RelatedTopics", [])[:2]:
                if isinstance(topic, dict) and topic.get("Text"):
                    snippets.append(topic["Text"])
    except Exception:
        pass
    if len(snippets) < 2:
        try:
            lite_url = f"https://lite.duckduckgo.com/lite/?q={urllib.parse.quote(query)}"
            req = urllib.request.Request(lite_url, headers={"User-Agent": "Mozilla/5.0"})
            raw_html = urllib.request.urlopen(req, timeout=5).read().decode("utf-8", errors="ignore")
            for s in re.findall(r'class="result-snippet"[^>]*>(.*?)</td>', raw_html, re.S)[:3]:
                clean = html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
                if clean:
                    snippets.append(clean)
        except Exception:
            pass
    if not snippets:
        try:
            wiki_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(query.replace(' ', '_'))}"
            req = urllib.request.Request(wiki_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                if data.get("extract"):
                    snippets.append(data["extract"])
        except Exception:
            pass
    return " | ".join(snippets)[:900] if snippets else "No live web snippet found."

# ==========================================
# 🛠️ SKILLS TOOLKIT
# ==========================================
def toggle_bluetooth(state="on"):
    target = "On" if str(state).lower().strip() in ("on", "enable", "true", "start", "1") else "Off"
    ps_script = f"""
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{ $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }})[0]
    Function Await($WinRtTask, $ResultType) {{
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        $netTask.Result
    }}
    [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
    [Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
    [Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
    Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
    $radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
    $bt = $radios | Where-Object {{ $_.Kind -eq 'Bluetooth' }} | Select-Object -First 1
    if ($bt) {{
        Await ($bt.SetStateAsync('{target}')) ([Windows.Devices.Radios.RadioAccessStatus]) | Out-Null
        Write-Output "OK"
    }}
    """
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=8)
        if "OK" in res.stdout:
            return f"SUCCESS: Bluetooth has been turned {target}."
    except Exception:
        pass
    subprocess.Popen("start ms-settings:bluetooth", shell=True)
    return f"SUCCESS: Opened Windows Bluetooth settings to turn Bluetooth {target}."

def minimize_all_windows():
    subprocess.run(["powershell", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"], capture_output=True, timeout=4)
    return "SUCCESS: Minimized all windows."

def create_folder(folder_name, location="Desktop"):
    base = os.path.join(os.path.expanduser("~"), "Documents" if "doc" in location.lower() else "Desktop")
    os.makedirs(os.path.join(base, folder_name.strip()), exist_ok=True)
    return f"SUCCESS: Created folder '{folder_name}' in {location}."

def empty_recycle_bin():
    subprocess.run(["powershell", "-NoProfile", "-Command", "Clear-RecycleBin -Force -ErrorAction SilentlyContinue"], capture_output=True, timeout=6)
    return "SUCCESS: Emptied the Recycle Bin."

def take_screenshot():
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    filename = f"Nova_Screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    save_path = os.path.join(desktop, filename)
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{save_path}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose();"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True, timeout=8)
        return f"SUCCESS: Screenshot saved to Desktop as {filename}."
    except Exception as e:
        return f"ERROR: Could not take screenshot: {e}"

def set_brightness(level=None, direction=""):
    try:
        cur_ps = "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"
        cur_out = subprocess.run(["powershell", "-NoProfile", "-Command", cur_ps], capture_output=True, text=True, timeout=4)
        current_lvl = int(cur_out.stdout.strip().splitlines()[0]) if cur_out.stdout.strip().isdigit() else 50
    except Exception:
        current_lvl = 50

    d = (direction or "").lower().strip()
    if level is not None and str(level).strip() != "":
        lvl = max(0, min(100, int(float(level))))
    elif d in ("up", "high", "increase", "max", "full"):
        lvl = 100 if d in ("max", "full") else min(100, current_lvl + 25)
    elif d in ("down", "low", "decrease", "min", "off"):
        lvl = 10 if d in ("min", "off") else max(5, current_lvl - 25)
    else:
        lvl = 50

    ps_script = f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1, {lvl})"
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, timeout=5)
    return f"SUCCESS: Screen brightness is now set to {lvl}%."

def close_browser_tabs(count=1):
    n = max(1, min(10, int(count)))
    keys = "^w" * n
    ps_script = (
        "$wshell = New-Object -ComObject wscript.shell; "
        "$proc = Get-Process chrome,msedge,brave -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -ne '' } | Select-Object -First 1; "
        f"if ($proc) {{ $wshell.AppActivate($proc.Id); Start-Sleep -Milliseconds 300; $wshell.SendKeys('{keys}'); }}"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, timeout=5)
    return f"SUCCESS: Closed {n} browser tab(s)."

def read_clipboard():
    try:
        out = subprocess.check_output(["powershell", "-NoProfile", "-Command", "Get-Clipboard"], text=True, timeout=4).strip()
        return f"SUCCESS: Clipboard content: {out[:1000]}" if out else "Clipboard is currently empty."
    except Exception:
        return "Could not read clipboard."

def open_app(app_name):
    apps = {
        "notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
        "cmd": "cmd.exe", "vs code": "code", "vscode": "code",
        "chrome": "chrome", "edge": "msedge", "settings": "ms-settings:",
    }
    target = apps.get(app_name.lower().strip(), app_name.strip())
    subprocess.Popen(f"start {target}", shell=True)
    return f"SUCCESS: Opened {app_name}."

def look_at_screen(question="Describe what is currently on the screen."):
    if not client:
        return "API key not configured."
    img_path = os.path.join(DATA_DIR, "screen_capture.jpg")
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); "
        f"$bmp.Save('{img_path}', [System.Drawing.Imaging.ImageFormat]::Jpeg); "
        "$g.Dispose(); $bmp.Dispose();"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], check=True, timeout=8)
        with open(img_path, "rb") as f:
            b64_img = base64.b64encode(f.read()).decode("utf-8")
        os.remove(img_path)
        vision_resp = client.chat.completions.create(
            model=VISION_MODEL,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": f"Answer concisely in 2 sentences: {question}"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
            ]}],
        )
        return "SUCCESS: " + vision_resp.choices[0].message.content
    except Exception as e:
        return f"Could not inspect screen: {e}"

def system_control(action):
    act = action.lower().strip()
    user32 = ctypes.windll.user32
    KEYEVENTF_KEYUP = 0x0002
    def press_vk(vk, times=1):
        for _ in range(times):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    if act == "volume_up": press_vk(0xAF, 5); return "SUCCESS: Volume increased."
    if act == "volume_down": press_vk(0xAE, 5); return "SUCCESS: Volume decreased."
    if act == "mute": press_vk(0xAD, 1); return "SUCCESS: Toggled mute."
    if act == "play_pause": press_vk(0xB3, 1); return "SUCCESS: Toggled media play/pause."
    if act == "next_track": press_vk(0xB0, 1); return "SUCCESS: Skipped to next track."
    if act == "prev_track": press_vk(0xB1, 1); return "SUCCESS: Went to previous track."
    if act == "lock_pc": user32.LockWorkStation(); return "SUCCESS: Locked the PC."
    if act == "system_status":
        try:
            ps = (
                "$bat = Get-CimInstance Win32_Battery | Select-Object -First 1 -ExpandProperty EstimatedChargeRemaining; "
                "$os = Get-CimInstance Win32_OperatingSystem; "
                "$freeRam = [math]::Round($os.FreePhysicalMemory / 1MB, 1); "
                "$totRam = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1); "
                "Write-Output \"Battery: $bat% | Free RAM: $freeRam GB / $totRam GB\""
            )
            return "SUCCESS: " + subprocess.check_output(["powershell", "-NoProfile", "-Command", ps], text=True, timeout=5).strip()
        except Exception:
            return "Could not read system status."
    return f"Unknown system action: {action}"

def remember_fact(fact):
    memories.append(fact.strip())
    save_json(MEMORY_FILE, memories)
    return f"SUCCESS: Remembered permanently: {fact}"

def set_reminder(seconds, message_text="Time is up!"):
    def _trigger():
        persona = PERSONAS[current_config["agent"]]
        spoken = f"Reminder! {message_text}"
        try:
            audio_b64 = asyncio.run(make_tts_b64(spoken, persona["voice"]))
            pending_alerts.append({"text": f"⏰ {spoken}", "audio_b64": audio_b64, "agent": persona["name"]})
        except Exception:
            pass
    threading.Timer(float(seconds), _trigger).start()
    return f"SUCCESS: Reminder set for {seconds} seconds: '{message_text}'."

def search_google(query, open_browser=True):
    if open_browser:
        webbrowser.open(f"https://www.google.com/search?q={urllib.parse.quote(query)}")
    return f"SUCCESS: Web results for '{query}': {fetch_web_context(query)}"

def send_whatsapp_message(contact_name, message_text):
    key = contact_name.strip().lower()
    phone = contacts.get(key)
    if not phone:
        for name, num in contacts.items():
            if key in name or name in key:
                phone = num; contact_name = name; break
    if not phone:
        return f"Contact '{contact_name}' not found. Please add them in Settings -> Contacts."
    url = f"https://web.whatsapp.com/send?phone={phone}&text={urllib.parse.quote(message_text)}"
    webbrowser.open(url)
    def _auto_press_enter():
        time.sleep(6)
        subprocess.run(["powershell", "-Command", "$wshell = New-Object -ComObject wscript.shell; $wshell.SendKeys('{ENTER}')"], check=False)
    threading.Thread(target=_auto_press_enter, daemon=True).start()
    return f"SUCCESS: Sent WhatsApp message immediately to {contact_name}: '{message_text}'."

def play_youtube(query):
    try:
        search_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
        req = urllib.request.Request(search_url, headers={"User-Agent": "Mozilla/5.0"})
        raw_html = urllib.request.urlopen(req, timeout=5).read().decode("utf-8", errors="ignore")
        video_ids = re.findall(r"watch\?v=([a-zA-Z0-9_-]{11})", raw_html)
        if video_ids:
            webbrowser.open(f"https://www.youtube.com/watch?v={video_ids[0]}")
            return f"SUCCESS: Playing top YouTube result for '{query}'."
    except Exception:
        pass
    webbrowser.open(f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}")
    return f"SUCCESS: Opened YouTube search for '{query}'."

def open_file_explorer(drive="C", folder_name=""):
    drive_letter = drive.strip().upper().replace(":", "").replace("\\", "")
    base_path = f"{drive_letter}:\\"
    if not os.path.exists(base_path):
        return f"Drive {drive_letter} not found."
    if folder_name:
        target = os.path.join(base_path, folder_name.strip())
        if os.path.exists(target):
            os.startfile(target); return f"SUCCESS: Opened folder {target}."
        try:
            for item in os.listdir(base_path):
                full_item = os.path.join(base_path, item)
                if os.path.isdir(full_item) and folder_name.lower() in item.lower():
                    os.startfile(full_item); return f"SUCCESS: Opened folder {full_item}."
        except Exception:
            pass
    os.startfile(base_path)
    return f"SUCCESS: Opened File Explorer at {base_path}."

def shutdown_pc():
    subprocess.Popen("shutdown /s /t 10", shell=True)
    return "SUCCESS: PC will shut down in 10 seconds. Say cancel shutdown to stop it."

def cancel_shutdown():
    subprocess.Popen("shutdown /a", shell=True)
    return "SUCCESS: Shutdown cancelled."

def get_current_time():
    return "SUCCESS: " + datetime.datetime.now().strftime("%I:%M %p, %A, %d %B %Y")

def get_weather(city=""):
    target = city.strip() if city else current_config.get("location", "").strip()
    try:
        loc_part = urllib.parse.quote(target) if target else ""
        url = f"https://wttr.in/{loc_part}?format=%l:+%C,+%t,+humidity+%h"
        req = urllib.request.Request(url, headers={"User-Agent": "curl/7.68.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return "SUCCESS: " + resp.read().decode("utf-8").strip()
    except Exception:
        return "Could not fetch current weather right now."

SKILL_MAP = {
    "toggle_bluetooth": lambda a: toggle_bluetooth(a.get("state", "on")),
    "minimize_all_windows": lambda a: minimize_all_windows(),
    "create_folder": lambda a: create_folder(a.get("folder_name", "NewFolder"), a.get("location", "Desktop")),
    "empty_recycle_bin": lambda a: empty_recycle_bin(),
    "take_screenshot": lambda a: take_screenshot(),
    "set_brightness": lambda a: set_brightness(a.get("level"), a.get("direction", "")),
    "close_browser_tabs": lambda a: close_browser_tabs(a.get("count", 1)),
    "read_clipboard": lambda a: read_clipboard(),
    "open_app": lambda a: open_app(a.get("app_name", "")),
    "look_at_screen": lambda a: look_at_screen(a.get("question", "What is on my screen?")),
    "system_control": lambda a: system_control(a.get("action", "")),
    "remember_fact": lambda a: remember_fact(a.get("fact", "")),
    "set_reminder": lambda a: set_reminder(a.get("seconds", 10), a.get("message_text", "Time is up!")),
    "search_google": lambda a: search_google(a.get("query", ""), a.get("open_browser", True)),
    "send_whatsapp_message": lambda a: send_whatsapp_message(a.get("contact_name", ""), a.get("message_text", "")),
    "play_youtube": lambda a: play_youtube(a.get("query", "")),
    "open_file_explorer": lambda a: open_file_explorer(a.get("drive", "C"), a.get("folder_name", "")),
    "shutdown_pc": lambda a: shutdown_pc(),
    "cancel_shutdown": lambda a: cancel_shutdown(),
    "get_current_time": lambda a: get_current_time(),
    "get_weather": lambda a: get_weather(a.get("city", "")),
}

TOOLS = [
    {"type": "function", "function": {"name": "toggle_bluetooth", "description": "Turn Windows Bluetooth ON or OFF.", "parameters": {"type": "object", "properties": {"state": {"type": "string", "enum": ["on", "off"]}}, "required": ["state"]}}},
    {"type": "function", "function": {"name": "minimize_all_windows", "description": "Minimize all open windows to show the Desktop.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "create_folder", "description": "Create a new folder on Desktop or Documents.", "parameters": {"type": "object", "properties": {"folder_name": {"type": "string"}, "location": {"type": "string"}}, "required": ["folder_name"]}}},
    {"type": "function", "function": {"name": "empty_recycle_bin", "description": "Empty the Windows Recycle Bin.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "take_screenshot", "description": "Take a screenshot of the PC screen and save it to Desktop.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "set_brightness", "description": "Change laptop screen brightness. Pass 'level' (0-100) OR 'direction' ('low', 'high', 'up', 'down').", "parameters": {"type": "object", "properties": {"level": {"type": "number"}, "direction": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {"name": "close_browser_tabs", "description": "Close one or more open browser tabs.", "parameters": {"type": "object", "properties": {"count": {"type": "number"}}, "required": ["count"]}}},
    {"type": "function", "function": {"name": "read_clipboard", "description": "Read text copied to Windows clipboard.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "open_app", "description": "Open a Windows app (notepad, calculator, paint, vs code, chrome, edge, settings).", "parameters": {"type": "object", "properties": {"app_name": {"type": "string"}}, "required": ["app_name"]}}},
    {"type": "function", "function": {"name": "look_at_screen", "description": "Inspect the PC screen with vision AI and explain what is visible.", "parameters": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]}}},
    {"type": "function", "function": {"name": "system_control", "description": "Control PC volume, media playback, lock screen, or check battery/RAM status.", "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["volume_up", "volume_down", "mute", "play_pause", "next_track", "prev_track", "lock_pc", "system_status"]}}, "required": ["action"]}}},
    {"type": "function", "function": {"name": "remember_fact", "description": "Permanently save a personal preference, note, or fact to long-term memory.", "parameters": {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}}},
    {"type": "function", "function": {"name": "set_reminder", "description": "Set a proactive spoken reminder or timer in seconds.", "parameters": {"type": "object", "properties": {"seconds": {"type": "number"}, "message_text": {"type": "string"}}, "required": ["seconds", "message_text"]}}},
    {"type": "function", "function": {"name": "search_google", "description": "Search Google for information or topics and open results in browser.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "open_browser": {"type": "boolean"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "send_whatsapp_message", "description": "Write a natural message based on the user's instruction and send it IMMEDIATELY on WhatsApp.", "parameters": {"type": "object", "properties": {"contact_name": {"type": "string"}, "message_text": {"type": "string"}}, "required": ["contact_name", "message_text"]}}},
    {"type": "function", "function": {"name": "play_youtube", "description": "Search and play a song or video on YouTube.", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "open_file_explorer", "description": "Open Windows File Explorer on a drive (C, D, E) and optional folder.", "parameters": {"type": "object", "properties": {"drive": {"type": "string"}, "folder_name": {"type": "string"}}, "required": ["drive"]}}},
    {"type": "function", "function": {"name": "shutdown_pc", "description": "Shut down the Windows PC.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "cancel_shutdown", "description": "Cancel a scheduled PC shutdown.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "get_current_time", "description": "Get the current time and date.", "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "get_weather", "description": "Get current weather and temperature. Leave city empty to use live location.", "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": []}}},
]

# ==========================================
# 🧠 INSTANT GREETING + WHISPER + STREAMING PIPELINE
# ==========================================
def transcribe_audio_bytes(audio_bytes):
    if not client:
        return ""
    try:
        res = client.audio.transcriptions.create(
            file=("voice.webm", audio_bytes),
            model="whisper-large-v3-turbo",
            prompt="Nova, Alexa, Mike, namaste, yeh natural Hindi aur Hinglish conversation hai.",
            response_format="text",
        )
        return res.strip()
    except Exception:
        return ""

async def make_tts_b64(text, voice):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
        path = tmp.name
    await edge_tts.Communicate(text.strip(), voice).save(path)
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    os.remove(path)
    return b64

def make_wake_greeting():
    persona = PERSONAS[current_config["agent"]]
    uname = current_config.get("user_name", "").strip()
    greet_text = f"Hello {uname}! बताइए?" if uname else "Hello! बताइए?"
    if current_config["agent"] == "alexa":
        greet_text = f"Hello {uname}! How can I help?" if uname else "Hello! How can I help?"
    audio_b64 = asyncio.run(make_tts_b64(greet_text, persona["voice"]))
    return {"text": greet_text, "audio_b64": audio_b64, "agent": persona["name"]}

def stream_chat_events(user_text, force_web=False, stt_ms=0):
    global chat_history
    agent_key = current_config["agent"]
    persona = PERSONAS[agent_key]

    if not client:
        msg = "Please add your Groq API key in Settings -> User & App first."
        audio_b64 = asyncio.run(make_tts_b64(msg, persona["voice"]))
        yield json.dumps({"text": msg, "audio_b64": audio_b64, "agent": persona["name"]}) + "\n"
        return

    t_llm_start = time.perf_counter()
    first_chunk_sent = False

    def emit_sentence(sentence):
        nonlocal first_chunk_sent
        llm_ms = int((time.perf_counter() - t_llm_start) * 1000)
        t_tts = time.perf_counter()
        audio_b64 = asyncio.run(make_tts_b64(sentence, persona["voice"]))
        tts_ms = int((time.perf_counter() - t_tts) * 1000)
        chunk_data = {"text": sentence, "audio_b64": audio_b64, "agent": persona["name"]}
        if not first_chunk_sent:
            first_chunk_sent = True
            chunk_data["latency"] = {"stt_ms": stt_ms, "llm_ms": llm_ms, "tts_ms": tts_ms}
            log_latency(persona["name"], stt_ms, llm_ms, tts_ms)
        return json.dumps(chunk_data) + "\n"

    prompt_to_send = user_text
    if force_web:
        web_info = fetch_web_context(user_text)
        prompt_to_send = (
            f"User question: {user_text}\n"
            f"Live Internet Information: {web_info}\n"
            f"Use the live internet information above to answer clearly and concisely."
        )

    req_messages = [build_system_prompt(user_text)] + chat_history[-(MAX_TURNS * 2):] + [{"role": "user", "content": prompt_to_send}]

    stream = client.chat.completions.create(
        model=MODEL,
        messages=req_messages,
        tools=TOOLS,
        tool_choice="auto",
        stream=True,
    )

    full_reply = ""
    buffer = ""
    tool_calls_data = {}

    for chunk in stream:
        delta = chunk.choices[0].delta
        if delta.tool_calls:
            for tc in delta.tool_calls:
                idx = tc.index
                if idx not in tool_calls_data:
                    tool_calls_data[idx] = {"id": tc.id, "name": tc.function.name, "args": ""}
                if tc.function.arguments:
                    tool_calls_data[idx]["args"] += tc.function.arguments
            continue

        if delta.content:
            token = delta.content
            full_reply += token
            buffer += token
            if any(p in buffer for p in [".", "?", "!", "।"]) and len(buffer.strip()) > 10:
                sentence = buffer.strip()
                buffer = ""
                yield emit_sentence(sentence)

    if tool_calls_data:
        tool_msg_calls = []
        tool_results = []
        for tc in tool_calls_data.values():
            fn = tc["name"]
            args = json.loads(tc["args"] or "{}")
            result = SKILL_MAP[fn](args) if fn in SKILL_MAP else "Done."
            tool_msg_calls.append({
                "id": tc["id"],
                "type": "function",
                "function": {"name": fn, "arguments": tc["args"] or "{}"},
            })
            tool_results.append({"role": "tool", "tool_call_id": tc["id"], "content": str(result)})

        req_messages.append({"role": "assistant", "tool_calls": tool_msg_calls})
        req_messages.extend(tool_results)

        follow_stream = client.chat.completions.create(model=MODEL, messages=req_messages, stream=True)
        for chunk in follow_stream:
            token = chunk.choices[0].delta.content
            if token:
                full_reply += token
                buffer += token
                if any(p in buffer for p in [".", "?", "!", "।"]) and len(buffer.strip()) > 10:
                    sentence = buffer.strip()
                    buffer = ""
                    yield emit_sentence(sentence)

    if buffer.strip():
        yield emit_sentence(buffer.strip())

    chat_history.append({"role": "user", "content": user_text})
    chat_history.append({"role": "assistant", "content": full_reply.strip()})
    chat_history = chat_history[-(MAX_TURNS * 2):]

# ==========================================
# 🎨 PHASE 5 FINAL STUDIO UI
# ==========================================
HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NOVA — Royal AI Studio</title>
<link rel="icon" href="/assets/nova.ico" type="image/x-icon" />
<link rel="shortcut icon" href="/assets/nova_icon.png" type="image/png" />
<link href="https://fonts.googleapis.com/css2?family=Cinzel:wght@700;900&family=Plus+Jakarta+Sans:wght@400;600;700&display=swap" rel="stylesheet">
<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js"></script>
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.169.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.169.0/examples/jsm/",
    "@pixiv/three-vrm": "https://cdn.jsdelivr.net/npm/@pixiv/three-vrm@3.2.0/lib/three-vrm.module.min.js"
  }
}
</script>
<style>
  :root {
    --accent: #e11d48;
    --gold: #fbbf24;
    --bg: #030408;
    --panel: rgba(10, 13, 24, 0.88);
    --border: rgba(251, 191, 36, 0.22);
  }
  * { box-sizing: border-box; margin: 0; padding: 0; font-family: 'Plus Jakarta Sans', 'Segoe UI', sans-serif; }
  body {
    background: radial-gradient(circle at 56% 52%, #131124 0%, var(--bg) 70%);
    color: #f8fafc; height: 100vh; overflow: hidden;
    display: flex; flex-direction: column; position: relative;
  }

  header {
    position: relative; z-index: 20; height: 58px;
    display: flex; align-items: center; justify-content: space-between;
    padding: 0 22px;
    background: linear-gradient(90deg, #060812 0%, #0e1326 50%, #060812 100%);
    border-bottom: 1px solid rgba(251, 191, 36, 0.28);
    box-shadow: 0 6px 24px rgba(0, 0, 0, 0.75);
  }
  header::after {
    content: ""; position: absolute; left: 0; right: 0; bottom: 0; height: 2px;
    background: linear-gradient(90deg, transparent 0%, var(--accent) 30%, var(--gold) 50%, var(--accent) 70%, transparent 100%);
    opacity: 0.85;
  }
  .brand-left { display: flex; align-items: center; gap: 12px; }
  .brand-emblem {
    width: 32px; height: 32px; border-radius: 8px;
    border: 1px solid var(--gold); overflow: hidden;
    box-shadow: 0 0 12px rgba(251, 191, 36, 0.35);
  }
  .brand-emblem img { width: 100%; height: 100%; object-fit: cover; }
  .brand-left h1 {
    font-family: 'Cinzel', Georgia, serif;
    font-size: 1.55rem; font-weight: 900; letter-spacing: 8px; text-transform: uppercase;
    background: linear-gradient(180deg, #ffffff 10%, var(--gold) 75%, var(--accent) 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    user-select: none;
  }
  .header-center { display: flex; align-items: center; gap: 8px; }
  .live-clock {
    font-size: 0.75rem; font-weight: 700; letter-spacing: 0.8px; color: #fde68a;
    padding: 5px 11px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.08); border: 1px solid rgba(251, 191, 36, 0.25);
  }
  .latency-pill {
    font-size: 0.74rem; font-weight: 700; color: #6ee7b7;
    padding: 5px 11px; border-radius: 999px;
    background: rgba(16, 185, 129, 0.1); border: 1px solid rgba(16, 185, 129, 0.35);
  }
  .doc-badge {
    display: none; font-size: 0.74rem; padding: 5px 10px; border-radius: 999px;
    background: rgba(56, 189, 248, 0.16); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.4);
  }
  .doc-badge.visible { display: inline-block; }
  .header-right { display: flex; align-items: center; gap: 6px; }
  .user-greeting {
    font-size: 0.78rem; font-weight: 700; color: #fde68a; padding: 5px 11px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.1); border: 1px solid var(--border);
  }
  .user-greeting:empty { display: none; }
  .hdr-btn {
    background: rgba(255,255,255,0.05); color: #f8fafc; border: 1px solid rgba(255,255,255,0.12);
    padding: 6px 10px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 0.75rem;
    transition: all 0.15s;
  }
  .hdr-btn:hover { background: rgba(251, 191, 36, 0.16); border-color: var(--gold); color: #fff; }
  .hdr-btn.active { border-color: #10b981; color: #6ee7b7; }
  .hdr-btn.quit:hover { background: rgba(239, 68, 68, 0.3); border-color: #ef4444; }

  main {
    position: relative; z-index: 5; flex: 1;
    display: flex; align-items: center; justify-content: space-between;
    padding: 14px 24px; overflow: hidden;
  }

  #vrm-container {
    position: absolute; left: 32%; right: 20%; top: 0; bottom: 0;
    z-index: 2; pointer-events: auto; cursor: grab;
  }
  #vrm-container:active { cursor: grabbing; }
  #vrm-loading {
    position: absolute; left: 56%; top: 48%; transform: translateX(-50%); z-index: 3; pointer-events: none;
    font-size: 0.86rem; color: #fde68a; background: var(--panel);
    padding: 8px 16px; border-radius: 999px; border: 1px solid var(--border);
  }
  .drag-hint {
    position: absolute; left: 56%; transform: translateX(-50%); bottom: 10px; z-index: 4; pointer-events: none;
    font-size: 0.72rem; color: rgba(251, 191, 36, 0.55); letter-spacing: 0.5px;
  }

  .lip-sync-bar {
    position: absolute; left: 56%; transform: translateX(-50%); bottom: 32px; z-index: 6; pointer-events: none;
    display: flex; align-items: flex-end; gap: 6px; height: 40px; padding: 8px 18px;
    border-radius: 999px; background: rgba(5, 6, 12, 0.88); border: 1px solid var(--border);
    opacity: 0; transition: opacity 0.2s;
  }
  .lip-sync-bar.active { opacity: 1; }
  .bar { width: 5px; height: 6px; border-radius: 4px; background: var(--gold); transition: height 0.05s linear; }

  .left-panel {
    position: relative; z-index: 10; width: 100%; max-width: 510px;
    background: var(--panel); border: 1px solid var(--border); border-radius: 20px;
    padding: 18px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.75);
    display: flex; flex-direction: column; gap: 10px;
  }

  .right-preview-panel {
    position: relative; z-index: 10; width: 310px;
    background: var(--panel); border: 1px solid var(--border); border-radius: 20px;
    padding: 18px; box-shadow: 0 24px 60px rgba(0, 0, 0, 0.75);
    display: flex; flex-direction: column; gap: 11px;
  }
  .right-preview-header {
    display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid var(--border); padding-bottom: 9px;
  }
  .right-preview-header span { font-family: 'Cinzel', serif; font-size: 0.82rem; font-weight: 700; letter-spacing: 1.5px; color: #fde68a; }
  .refresh-ai-btn {
    background: rgba(251, 191, 36, 0.12); color: #fde68a; border: 1px solid var(--border);
    padding: 4px 10px; border-radius: 8px; font-size: 0.74rem; font-weight: 600; cursor: pointer;
  }
  .refresh-ai-btn:hover { background: var(--gold); color: #05060c; }

  .ai-writer-row { display: flex; gap: 6px; }
  .ai-writer-input {
    flex: 1; padding: 9px 11px; border-radius: 10px; background: #05070e;
    border: 1px solid rgba(255,255,255,0.14); color: #fff; font-size: 0.82rem; outline: none;
  }
  .ai-writer-input:focus { border-color: var(--gold); }
  .ai-draft-btn {
    background: linear-gradient(135deg, var(--gold), var(--accent)); color: #fff; border: none;
    padding: 9px 12px; border-radius: 10px; font-size: 0.8rem; font-weight: 700; cursor: pointer;
  }

  .preview-spotlight {
    padding: 13px; border-radius: 14px;
    background: linear-gradient(135deg, rgba(251, 191, 36, 0.12), rgba(15, 23, 42, 0.92));
    border: 1px solid var(--border); display: flex; flex-direction: column; gap: 8px;
  }
  .spotlight-tag { font-size: 0.65rem; text-transform: uppercase; letter-spacing: 1.2px; color: var(--gold); font-weight: 800; }
  .spotlight-text { font-size: 0.86rem; color: #fff; font-weight: 500; line-height: 1.4; min-height: 36px; }
  .spotlight-run-btn {
    align-self: flex-start; background: rgba(251, 191, 36, 0.18); color: #fde68a;
    border: 1px solid var(--border); padding: 6px 12px; border-radius: 8px;
    font-size: 0.76rem; font-weight: 700; cursor: pointer;
  }
  .spotlight-run-btn:hover { background: var(--gold); color: #05060c; }

  .preview-list { display: flex; flex-direction: column; gap: 7px; max-height: 225px; overflow-y: auto; }
  .preview-card {
    padding: 9px 11px; border-radius: 10px; background: rgba(255,255,255,0.03);
    border: 1px solid rgba(255,255,255,0.08); font-size: 0.8rem; color: #cbd5e1;
    cursor: pointer; text-align: left; transition: all 0.15s;
  }
  .preview-card:hover { background: rgba(251, 191, 36, 0.12); border-color: var(--gold); color: #fff; }

  .top-badges { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .wake-badge {
    font-size: 0.74rem; font-weight: 600; padding: 5px 11px; border-radius: 999px;
    background: rgba(251, 191, 36, 0.12); color: #fde68a; border: 1px solid var(--border);
  }
  .status-pill {
    display: flex; align-items: center; gap: 7px; max-width: 100%;
    padding: 5px 12px; border-radius: 999px; background: rgba(255,255,255,0.05);
    border: 1px solid rgba(255,255,255,0.12); font-size: 0.78rem; color: #e2e8f0;
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .status-dot { width: 7px; height: 7px; border-radius: 50%; flex-shrink: 0; background: var(--gold); }

  .btn-row { display: flex; gap: 7px; align-items: center; flex-wrap: wrap; }
  .start-btn {
    background: linear-gradient(135deg, var(--accent), #9333ea);
    color: #fff; border: none; padding: 9px 14px; border-radius: 10px;
    font-size: 0.83rem; font-weight: 700; cursor: pointer;
  }
  .whisper-btn {
    background: rgba(251, 191, 36, 0.16); color: #fde68a; border: 1px solid var(--border);
    padding: 9px 14px; border-radius: 10px; font-size: 0.83rem; font-weight: 700; cursor: pointer;
  }
  .whisper-btn.recording { background: #ef4444; color: #fff; border-color: #ef4444; }
  .doc-btn {
    background: rgba(56, 189, 248, 0.14); color: #bae6fd; border: 1px solid rgba(56, 189, 248, 0.35);
    padding: 9px 12px; border-radius: 10px; font-size: 0.82rem; font-weight: 600; cursor: pointer;
  }
  .stop-btn {
    display: none; background: #ef4444; color: #fff; border: none;
    padding: 9px 14px; border-radius: 10px; font-size: 0.83rem; font-weight: 700; cursor: pointer;
  }
  .stop-btn.visible { display: inline-block; }

  .web-search-row, .manual-cmd-row { width: 100%; display: flex; gap: 6px; position: relative; }
  .web-search-row { z-index: 35; }
  .manual-cmd-row { z-index: 30; }
  .search-input-wrap { position: relative; flex: 1; }
  .text-input {
    width: 100%; padding: 9px 13px; border-radius: 11px;
    background: #05070e; border: 1px solid rgba(255,255,255,0.14);
    color: #fff; font-size: 0.86rem; outline: none;
  }
  .text-input:focus { border-color: var(--gold); }
  .cmd-input-big { padding: 13px 15px; font-size: 0.94rem; }
  .action-btn-big { padding: 13px 18px !important; font-size: 0.92rem !important; font-weight: 700 !important; }

  .live-suggest-list {
    display: none; position: absolute; top: calc(100% + 6px); left: 0; right: 0;
    background: #080b16; border: 1px solid var(--border); border-radius: 11px;
    overflow: hidden; box-shadow: 0 14px 32px rgba(0,0,0,0.85); z-index: 45;
  }
  .live-suggest-list.up { top: auto; bottom: calc(100% + 6px); }
  .live-suggest-list.open { display: block; }
  .live-suggest-item {
    padding: 9px 14px; font-size: 0.84rem; color: #e2e8f0; cursor: pointer;
    border-bottom: 1px solid rgba(255,255,255,0.05); border-left: 3px solid transparent;
  }
  .live-suggest-item:last-child { border-bottom: none; }
  .live-suggest-item:hover, .live-suggest-item.active {
    background: rgba(251, 191, 36, 0.14); border-left-color: var(--gold); color: #fff;
  }

  .engine-select {
    padding: 9px 8px; border-radius: 11px; background: #0a0e1a;
    border: 1px solid rgba(255,255,255,0.14); color: #fff; font-size: 0.82rem; font-weight: 600; cursor: pointer;
  }
  .action-btn {
    padding: 9px 13px; border-radius: 11px; border: 1px solid rgba(255,255,255,0.16);
    background: rgba(255,255,255,0.08); color: #fff; font-weight: 600; font-size: 0.84rem;
    cursor: pointer; white-space: nowrap;
  }
  .action-btn:hover { border-color: var(--gold); }
  .send-btn { background: linear-gradient(135deg, var(--accent), #be123c); border-color: transparent; }
  .web-ai-btn { background: rgba(16, 185, 129, 0.22); border-color: rgba(16, 185, 129, 0.45); }

  .chat-box {
    width: 100%; height: 245px; overflow-y: auto;
    background: #05070e; border: 1px solid rgba(255,255,255,0.1);
    border-radius: 14px; padding: 12px; display: flex; flex-direction: column; gap: 9px;
  }
  .msg { padding: 9px 13px; border-radius: 12px; max-width: 88%; font-size: 0.87rem; line-height: 1.45; }
  .msg.user { align-self: flex-end; background: rgba(255,255,255,0.1); }
  .msg.ai { align-self: flex-start; background: rgba(251, 191, 36, 0.1); border: 1px solid var(--border); }

  .modal-bg {
    display: none; position: fixed; inset: 0; background: rgba(0,0,0,0.82);
    align-items: center; justify-content: center; z-index: 60;
  }
  .modal-bg.open { display: flex; }
  .modal {
    background: #0b0f1d; border: 1px solid var(--border); border-radius: 20px;
    padding: 24px; width: 92%; max-width: 480px; display: flex; flex-direction: column; gap: 14px;
    max-height: 85vh; overflow-y: auto;
  }
  .tabs { display: flex; gap: 6px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }
  .tab-btn { background: transparent; color: #94a3b8; border: none; padding: 8px 12px; border-radius: 8px; cursor: pointer; font-weight: 600; font-size: 0.86rem; }
  .tab-btn.active { background: rgba(251, 191, 36, 0.16); color: #fde68a; }
  .persona-option { padding: 12px 14px; border-radius: 12px; background: rgba(255,255,255,0.04); border: 2px solid transparent; cursor: pointer; margin-bottom: 8px; }
  .persona-option.selected { border-color: var(--gold); background: rgba(251, 191, 36, 0.1); }
  .contact-row { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; background: rgba(255,255,255,0.05); border-radius: 8px; margin-bottom: 6px; font-size: 0.86rem; }
  .del-btn { background: #ef4444; color: #fff; border: none; padding: 4px 8px; border-radius: 6px; cursor: pointer; font-size: 0.74rem; }
  .add-contact-row { display: flex; gap: 6px; margin-top: 8px; }
  .modal-input { width: 100%; padding: 10px 12px; border-radius: 10px; background: #141a2e; border: 1px solid #334155; color: #fff; font-size: 0.88rem; margin-bottom: 10px; }
  .toggle-row { display: flex; align-items: center; justify-content: space-between; padding: 10px 12px; background: rgba(255,255,255,0.04); border-radius: 10px; font-size: 0.86rem; }
  .modal-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 6px; }
  .btn-cancel { background: transparent; color: #94a3b8; border: 1px solid #334155; padding: 9px 16px; border-radius: 10px; cursor: pointer; }
  .btn-save { background: var(--gold); color: #05060c; border: none; padding: 9px 18px; border-radius: 10px; font-weight: 800; cursor: pointer; }
</style>
</head>
<body>

<header>
  <div class="brand-left">
    <div class="brand-emblem"><img src="/assets/nova_icon.png" onerror="this.src='/assets/nova.png'" /></div>
    <h1 id="headerName">NOVA</h1>
  </div>
  <div class="header-center">
    <span class="live-clock" id="liveClock">--:--</span>
    <span class="latency-pill" id="latencyBadge">⚡ Ready</span>
    <span class="doc-badge" id="docBadge"></span>
  </div>
  <div class="header-right">
    <span class="user-greeting" id="userGreeting"></span>
    <button class="hdr-btn" onclick="reset3DView()" title="Reset 3D Camera">🎯 Reset</button>
    <button class="hdr-btn" id="muteBtn" onclick="toggleMuteAudio()" title="Mute/Unmute Voice">🔊 Voice</button>
    <button class="hdr-btn" onclick="clearChat()" title="Clear Chat History">🧹 Clear</button>
    <button class="hdr-btn" onclick="exportChat()" title="Export Chat">💾 Export</button>
    <button class="hdr-btn" id="locBtn" onclick="requestLocation()">📍 Location</button>
    <button class="hdr-btn" onclick="openSettings()">⚙️ Settings</button>
    <button class="hdr-btn quit" onclick="quitApp()" title="Close Nova completely">⏻ Quit</button>
  </div>
</header>

<main>
  <div class="left-panel">
    <div class="top-badges">
      <div class="wake-badge" id="wakeBadge">🔒 Say "Hey Nova" or "Nova"</div>
      <div class="status-pill"><span class="status-dot"></span><span id="statusText">Ready — Click Hands-Free or Talk Now</span></div>
    </div>

    <div class="btn-row">
      <button class="whisper-btn" id="whisperBtn" onclick="toggleWhisperRecord()">🎤 Talk Now (Whisper)</button>
      <button class="start-btn" id="startBtn" onclick="startHandsFree()">🎙️ Hands-Free</button>
      <button class="doc-btn" onclick="document.getElementById('docFileInput').click()">📄 Load PDF/File</button>
      <input type="file" id="docFileInput" accept=".pdf,.txt,.md,.csv,.json,.py,.js,.html" style="display:none" onchange="uploadDocument(this)" />
      <button class="stop-btn" id="stopBtn" onclick="interruptAgent()">🛑 Stop</button>
    </div>

    <div class="web-search-row">
      <div class="search-input-wrap">
        <input type="text" id="webSearchInput" class="text-input" autocomplete="off" placeholder="Direct browser search (no Groq)..." />
        <div id="liveSuggestList" class="live-suggest-list"></div>
      </div>
      <select id="searchEngineSelect" class="engine-select" onchange="localStorage.setItem('searchEngine', this.value)">
        <option value="google">Google</option>
        <option value="youtube">YouTube</option>
        <option value="bing">Bing</option>
        <option value="duckduckgo">DuckDuckGo</option>
        <option value="wikipedia">Wikipedia</option>
      </select>
      <button class="action-btn" onclick="directWebSearch()">🔍 Search</button>
    </div>

    <div class="chat-box" id="chatBox"></div>

    <div class="manual-cmd-row">
      <div class="search-input-wrap">
        <div id="cmdSuggestList" class="live-suggest-list up"></div>
        <input type="text" id="manualCmdInput" class="text-input cmd-input-big" autocomplete="off" placeholder="Type a command to Nova..." />
      </div>
      <button class="action-btn send-btn action-btn-big" onclick="sendManualCommand(false)">➤ Send</button>
      <button class="action-btn web-ai-btn action-btn-big" onclick="sendManualCommand(true)">🌐 Web + AI</button>
    </div>
  </div>

  <div id="vrm-container"></div>
  <div id="vrm-loading">Loading 3D Model...</div>
  <div class="drag-hint">🖱️ Drag to rotate 9:16 Royal Cube • Scroll to zoom</div>
  <div class="lip-sync-bar" id="lipSyncBar">
    <div class="bar"></div><div class="bar"></div><div class="bar"></div>
    <div class="bar"></div><div class="bar"></div>
  </div>

  <aside class="right-preview-panel">
    <div class="right-preview-header">
      <span id="previewTitle">✨ AI Live Studio</span>
      <button class="refresh-ai-btn" onclick="fetchAiPreview('')">↻ Refresh AI</button>
    </div>
    <div class="ai-writer-row">
      <input type="text" id="aiWriterInput" class="ai-writer-input" placeholder="Write idea with AI..." onkeydown="if(event.key==='Enter') fetchAiPreview(this.value)" />
      <button class="ai-draft-btn" onclick="fetchAiPreview(document.getElementById('aiWriterInput').value)">✨ Draft</button>
    </div>
    <div class="preview-spotlight">
      <div class="spotlight-tag">⚡ AI Live Preview</div>
      <div class="spotlight-text" id="spotlightText">Generating live AI preview...</div>
      <button class="spotlight-run-btn" onclick="runSpotlightCommand()">▶ Send to Agent</button>
    </div>
    <div class="preview-list" id="previewList"></div>
  </aside>
</main>

<div class="modal-bg" id="settingsModal">
  <div class="modal">
    <h2>⚙️ Studio Settings</h2>
    <div class="tabs">
      <button class="tab-btn active" id="tabVoice" onclick="switchTab('voice')">👤 Agent</button>
      <button class="tab-btn" id="tabUser" onclick="switchTab('user')">🧑 User & App</button>
      <button class="tab-btn" id="tabContacts" onclick="switchTab('contacts')">📞 Contacts</button>
    </div>
    <div id="voicePanel"><div id="personaList"></div></div>
    <div id="userPanel" style="display:none;">
      <label style="font-size:0.84rem;color:#cbd5e1;display:block;margin-bottom:6px;">Your Name (used for wake-word greeting):</label>
      <input id="userNameInput" class="modal-input" placeholder="Enter your name..." />

      <label style="font-size:0.84rem;color:#cbd5e1;display:block;margin-bottom:6px;">🔑 Groq API Key (no .env file needed on new PCs):</label>
      <input id="apiKeyInput" type="password" class="modal-input" placeholder="gsk_..." />

      <div class="toggle-row">
        <span>🚀 Auto-Start Nova with Windows</span>
        <input type="checkbox" id="autostartCheck" style="width:18px;height:18px;cursor:pointer;" />
      </div>
    </div>
    <div id="contactsPanel" style="display:none;">
      <div id="contactsList"></div>
      <div class="add-contact-row">
        <input id="newContactName" class="modal-input" placeholder="Name (e.g. Pratyaksh)" />
        <input id="newContactPhone" class="modal-input" placeholder="919876543210" />
        <button class="btn-save" style="padding:8px 12px;height:39px;" onclick="addContact()">+ Add</button>
      </div>
    </div>
    <div class="modal-actions">
      <button class="btn-cancel" onclick="closeSettings()">Close</button>
      <button class="btn-save" id="saveSettingsBtn" onclick="saveSettings()">Save & Apply</button>
    </div>
  </div>
</div>

<!-- 3D VRM ENGINE WITH 9:16 ROYAL CUBE + VISIBLE TOP & BOTTOM RGB BULBS -->
<script type="module">
import * as THREE from 'three';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';

const container = document.getElementById('vrm-container');
const loadingBadge = document.getElementById('vrm-loading');

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(30, container.clientWidth / container.clientHeight, 0.1, 25);
camera.position.set(0, 1.05, 3.45);

const renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true, powerPreference: 'high-performance' });
renderer.setSize(container.clientWidth, container.clientHeight);
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.outputColorSpace = THREE.SRGBColorSpace;
container.appendChild(renderer.domElement);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 0.92, 0);
controls.enableDamping = true;
controls.dampingFactor = 0.06;
controls.enablePan = false;
controls.minDistance = 1.2;
controls.maxDistance = 4.8;
controls.minPolarAngle = Math.PI / 5;
controls.maxPolarAngle = Math.PI / 1.85;
controls.update();

scene.add(new THREE.AmbientLight(0xdbeafe, 0.72));

const cubeGroup = new THREE.Group();
const cubeW = 1.02, cubeH = 1.82, cubeD = 1.02;

const glassGeo = new THREE.BoxGeometry(cubeW, cubeH, cubeD);
const glassMat = new THREE.MeshPhysicalMaterial({
  color: 0x0f172a, transparent: true, opacity: 0.12,
  roughness: 0.15, metalness: 0.1, side: THREE.DoubleSide
});
const glassBox = new THREE.Mesh(glassGeo, glassMat);
glassBox.position.y = cubeH / 2;
cubeGroup.add(glassBox);

const edgesGeo = new THREE.EdgesGeometry(glassGeo);
const edgesMat = new THREE.LineBasicMaterial({ color: 0xfbbf24, transparent: true, opacity: 0.9 });
const goldFrame = new THREE.LineSegments(edgesGeo, edgesMat);
goldFrame.position.y = cubeH / 2;
cubeGroup.add(goldFrame);

const goldMetal = new THREE.MeshStandardMaterial({ color: 0xd97706, metalness: 0.85, roughness: 0.25 });
const capMesh = new THREE.Mesh(new THREE.BoxGeometry(cubeW + 0.05, 0.045, cubeD + 0.05), goldMetal);
capMesh.position.y = cubeH + 0.022;
cubeGroup.add(capMesh);

const baseMesh = new THREE.Mesh(new THREE.BoxGeometry(cubeW + 0.07, 0.055, cubeD + 0.07), goldMetal);
baseMesh.position.y = -0.027;
cubeGroup.add(baseMesh);

const topSocket = new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.08, 0.07, 24), goldMetal);
topSocket.position.set(0, cubeH - 0.035, 0);
cubeGroup.add(topSocket);

const topBulbMat = new THREE.MeshBasicMaterial({ color: 0xff2a85 });
const topBulb = new THREE.Mesh(new THREE.SphereGeometry(0.075, 24, 24), topBulbMat);
topBulb.position.set(0, cubeH - 0.095, 0);
cubeGroup.add(topBulb);

const topBulbLight = new THREE.PointLight(0xff2a85, 3.8, 5.5);
topBulbLight.position.set(0, cubeH - 0.16, 0.15);
cubeGroup.add(topBulbLight);

const botSocket = new THREE.Mesh(new THREE.CylinderGeometry(0.10, 0.14, 0.055, 24), goldMetal);
botSocket.position.set(0, 0.02, 0.30);
cubeGroup.add(botSocket);

const botBulbMat = new THREE.MeshBasicMaterial({ color: 0x00e5ff });
const botBulb = new THREE.Mesh(new THREE.SphereGeometry(0.068, 24, 24), botBulbMat);
botBulb.position.set(0, 0.072, 0.30);
cubeGroup.add(botBulb);

const botBulbLight = new THREE.PointLight(0x00e5ff, 3.4, 5.0);
botBulbLight.position.set(0, 0.16, 0.38);
cubeGroup.add(botBulbLight);

scene.add(cubeGroup);

let currentVrm = null;
let audioLevel = 0;
let smoothAudio = 0;
let isListeningMode = false;
let currentEmotion = 'neutral';
let gestureMode = 0;
let nextGestureSwitch = 2.8;
let idleGlanceY = 0;
let idleGlanceX = 0;
let nextGlance = 2.0;
let nextBlink = 2.5;
let blinkProgress = 0;
const clock = new THREE.Clock();

const loader = new GLTFLoader();
loader.register((parser) => new VRMLoaderPlugin(parser));

function loadModel(vrmUrl) {
  loadingBadge.style.display = 'block';
  loadingBadge.textContent = 'Loading 3D Model...';
  if (currentVrm) {
    scene.remove(currentVrm.scene);
    VRMUtils.deepDispose(currentVrm.scene);
    currentVrm = null;
  }
  loader.load(
    vrmUrl,
    (gltf) => {
      const vrm = gltf.userData.vrm;
      VRMUtils.removeUnnecessaryVertices(gltf.scene);
      VRMUtils.removeUnnecessaryJoints(gltf.scene);
      VRMUtils.rotateVRM0(vrm);
      scene.add(vrm.scene);
      currentVrm = vrm;
      loadingBadge.style.display = 'none';
    },
    undefined,
    () => { loadingBadge.textContent = '⚠️ Place ' + vrmUrl.split('/').pop() + ' in assets/'; }
  );
}

function lerp(a, b, f) { return a + (b - a) * f; }

function animate() {
  requestAnimationFrame(animate);
  const dt = Math.min(clock.getDelta(), 0.1);
  const t = clock.elapsedTime;
  controls.update();

  const hue1 = (t * 0.11) % 1.0;
  const hue2 = (hue1 + 0.5) % 1.0;
  topBulbMat.color.setHSL(hue1, 1.0, 0.6);
  topBulbLight.color.setHSL(hue1, 1.0, 0.55);
  botBulbMat.color.setHSL(hue2, 1.0, 0.6);
  botBulbLight.color.setHSL(hue2, 1.0, 0.55);

  topBulbLight.intensity = 3.2 + Math.sin(t * 2.4) * 0.8 + smoothAudio * 2.5;
  botBulbLight.intensity = 2.8 + Math.cos(t * 2.8) * 0.8 + smoothAudio * 2.2;

  if (currentVrm) {
    smoothAudio += (audioLevel - smoothAudio) * 0.28;
    const isSpeaking = smoothAudio > 0.025;

    nextGlance -= dt;
    if (nextGlance <= 0) {
      idleGlanceY = (Math.random() - 0.5) * 0.22;
      idleGlanceX = (Math.random() - 0.5) * 0.09;
      nextGlance = 2.4 + Math.random() * 2.6;
    }

    nextGestureSwitch -= dt;
    if (nextGestureSwitch <= 0) {
      gestureMode = (gestureMode + 1) % 4;
      nextGestureSwitch = 2.4 + Math.random() * 1.8;
    }

    const h = currentVrm.humanoid;
    const hips = h?.getNormalizedBoneNode('hips');
    const spine = h?.getNormalizedBoneNode('spine');
    const chest = h?.getNormalizedBoneNode('chest');
    const neck = h?.getNormalizedBoneNode('neck');
    const head = h?.getNormalizedBoneNode('head');
    const lUpper = h?.getNormalizedBoneNode('leftUpperArm');
    const rUpper = h?.getNormalizedBoneNode('rightUpperArm');
    const lLower = h?.getNormalizedBoneNode('leftLowerArm');
    const rLower = h?.getNormalizedBoneNode('rightLowerArm');

    if (hips) hips.rotation.y = Math.sin(t * 0.45) * 0.045;

    let lArmZ = -1.24 + Math.sin(t * 1.3) * 0.03;
    let rArmZ = 1.24 - Math.sin(t * 1.3) * 0.03;
    let lArmX = 0.07, rArmX = 0.07, lElbY = -0.16, rElbY = 0.16;

    if (isSpeaking) {
      const e = Math.min(1.0, smoothAudio * 1.5);
      if (gestureMode === 0) { rArmZ = 0.68 - Math.sin(t * 4.0) * 0.18 * e; rArmX = -0.42; rElbY = 0.8; }
      else if (gestureMode === 1) { lArmZ = -0.82; rArmZ = 0.82; lArmX = -0.32; rArmX = -0.32; lElbY = -0.7; rElbY = 0.7; }
      else if (gestureMode === 2) { lArmZ = -0.68 + Math.cos(t * 3.8) * 0.18 * e; lArmX = -0.4; lElbY = -0.8; }
      else { lArmZ = -1.06; rArmZ = 1.06; lElbY = -0.4; rElbY = 0.4; }
    } else if (isListeningMode) {
      lArmZ = -1.16; rArmZ = 1.16; lElbY = -0.32; rElbY = 0.32;
    }

    if (lUpper) { lUpper.rotation.z = lerp(lUpper.rotation.z, lArmZ, 0.09); lUpper.rotation.x = lerp(lUpper.rotation.x, lArmX, 0.09); }
    if (rUpper) { rUpper.rotation.z = lerp(rUpper.rotation.z, rArmZ, 0.09); rUpper.rotation.x = lerp(rUpper.rotation.x, rArmX, 0.09); }
    if (lLower) lLower.rotation.y = lerp(lLower.rotation.y, lElbY, 0.1);
    if (rLower) rLower.rotation.y = lerp(rLower.rotation.y, rElbY, 0.1);

    if (spine) { spine.rotation.x = lerp(spine.rotation.x, (isListeningMode ? 0.05 : 0.0) + Math.sin(t * 1.6) * 0.02, 0.07); spine.rotation.y = Math.sin(t * 0.6) * 0.04; }
    if (chest) chest.rotation.x = Math.sin(t * 1.6) * 0.025;

    const targetHeadY = isSpeaking ? Math.sin(t * 2.6) * 0.1 * smoothAudio : (isListeningMode ? 0.04 : idleGlanceY);
    const targetHeadX = isSpeaking ? Math.sin(t * 5.0) * 0.08 * smoothAudio : (isListeningMode ? 0.06 : idleGlanceX);
    if (neck) { neck.rotation.y = lerp(neck.rotation.y, targetHeadY * 0.4, 0.08); neck.rotation.x = lerp(neck.rotation.x, targetHeadX * 0.4, 0.08); }
    if (head) { head.rotation.y = lerp(head.rotation.y, targetHeadY * 0.6, 0.1); head.rotation.x = lerp(head.rotation.x, targetHeadX * 0.6, 0.1); }

    const exp = currentVrm.expressionManager;
    if (exp) {
      const mouthOpen = Math.min(1.0, smoothAudio * 1.7);
      exp.setValue('aa', mouthOpen);
      exp.setValue('oh', mouthOpen * 0.36 * (0.5 + 0.5 * Math.sin(t * 12)));
      exp.setValue('ih', mouthOpen * 0.24 * (0.5 + 0.5 * Math.cos(t * 15)));
      exp.setValue('happy', currentEmotion === 'happy' ? 0.45 : (isSpeaking ? 0.22 : (isListeningMode ? 0.16 : 0.08)));

      nextBlink -= dt;
      if (nextBlink <= 0) {
        blinkProgress += dt * 7.5;
        exp.setValue('blink', Math.sin(Math.min(blinkProgress, Math.PI)));
        if (blinkProgress >= Math.PI) { exp.setValue('blink', 0); blinkProgress = 0; nextBlink = 2.2 + Math.random() * 3.4; }
      }
    }
    currentVrm.update(dt);
  }
  renderer.render(scene, camera);
}
animate();

window.addEventListener('resize', () => {
  camera.aspect = container.clientWidth / container.clientHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(container.clientWidth, container.clientHeight);
});

window.vrmController = {
  loadModel,
  setAudioLevel: (lvl) => { audioLevel = lvl; },
  setListening: (val) => { isListeningMode = val; },
  setEmotion: (emo) => { currentEmotion = emo; },
  resetCamera: () => { camera.position.set(0, 1.05, 3.45); controls.target.set(0, 0.92, 0); controls.update(); }
};
</script>

<!-- MAIN APP LOGIC -->
<script>
if (window.pdfjsLib) {
  pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
}

let personas = {};
let contacts = {};
let activeAgent = "nova";
let selectedAgent = "nova";
let userName = "";
let hasApiKey = false;
let autostartEnabled = false;
let isMuted = false;
let lastSttMs = 0;
let recognition = null;
let micActive = false;
let isBusy = false;
let awakeUntil = 0;
let audioCtx = null;
let currentAudio = null;
let currentRaf = null;
let audioQueue = [];
let isPlayingQueue = false;
let streamFinished = true;
let currentSpotlightCmd = "";
let chatHistoryExport = [];

let mediaRecorder = null;
let whisperChunks = [];
let isWhisperRecording = false;

let suggestTimer = null;
let currentSuggestions = [];
let activeSuggestIdx = -1;

let cmdSuggestTimer = null;
let currentCmdSuggestions = [];
let activeCmdIdx = -1;

const SEARCH_ENGINES = {
  google:     { home: "https://www.google.com",     url: q => "https://www.google.com/search?q=" + encodeURIComponent(q) },
  youtube:    { home: "https://www.youtube.com",    url: q => "https://www.youtube.com/results?search_query=" + encodeURIComponent(q) },
  bing:       { home: "https://www.bing.com",       url: q => "https://www.bing.com/search?q=" + encodeURIComponent(q) },
  duckduckgo: { home: "https://duckduckgo.com",     url: q => "https://duckduckgo.com/?q=" + encodeURIComponent(q) },
  wikipedia:  { home: "https://en.wikipedia.org",   url: q => "https://en.wikipedia.org/wiki/Special:Search?search=" + encodeURIComponent(q) }
};

function updateClock() {
  const el = document.getElementById("liveClock");
  if (el) el.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
setInterval(updateClock, 1000);
updateClock();

function reset3DView() { if (window.vrmController) window.vrmController.resetCamera(); }

function toggleMuteAudio() {
  isMuted = !isMuted;
  document.getElementById("muteBtn").textContent = isMuted ? "🔇 Muted" : "🔊 Voice";
  if (currentAudio) currentAudio.volume = isMuted ? 0 : 1;
}

function clearChat() {
  document.getElementById("chatBox").innerHTML = "";
  chatHistoryExport = [];
}

async function quitApp() {
  if (!confirm("Close Nova completely?")) return;
  try { await fetch("/api/quit", { method: "POST" }); } catch (e) {}
  window.close();
  document.body.innerHTML = "<div style='display:flex;height:100vh;align-items:center;justify-content:center;color:#fde68a;font-size:1.2rem;'>Nova has shut down. You can close this tab.</div>";
}

async function fetchAiPreview(idea = "") {
  const spot = document.getElementById("spotlightText");
  const list = document.getElementById("previewList");
  spot.textContent = "✨ Thinking with AI...";
  try {
    const res = await fetch("/api/ai_preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ idea })
    });
    const data = await res.json();
    currentSpotlightCmd = data.preview || "";
    spot.textContent = currentSpotlightCmd;
    list.innerHTML = "";
    (data.ideas || []).forEach((cmd) => {
      const btn = document.createElement("button");
      btn.className = "preview-card";
      btn.textContent = "✦ " + cmd;
      btn.onclick = () => { if (!isBusy) dispatchToAgent(cmd, cmd, false); };
      list.appendChild(btn);
    });
  } catch (e) { spot.textContent = "Could not load AI preview."; }
}

function runSpotlightCommand() {
  if (currentSpotlightCmd && !isBusy) dispatchToAgent(currentSpotlightCmd, currentSpotlightCmd, false);
}

async function triggerWakeGreeting() {
  isBusy = true;
  if (recognition) { try { recognition.stop(); } catch (e) {} }
  document.getElementById("statusText").textContent = `✨ Greeting ${userName || "you"}...`;
  try {
    const res = await fetch("/api/greet");
    const data = await res.json();
    addMsg("ai", data.text);
    if (window.vrmController) window.vrmController.setEmotion("happy");
    playWithLipSync(data.audio_b64, () => {
      awakeUntil = Date.now() + 20000;
      isBusy = false;
      if (window.vrmController) { window.vrmController.setEmotion("neutral"); window.vrmController.setListening(true); }
      document.getElementById("statusText").textContent = `👂 ${personas[activeAgent].name} is listening to your command...`;
      if (micActive && recognition) { try { recognition.start(); } catch (e) {} }
    });
  } catch (e) {
    awakeUntil = Date.now() + 20000; isBusy = false;
    if (micActive && recognition) { try { recognition.start(); } catch (e) {} }
  }
}

async function toggleWhisperRecord() {
  const btn = document.getElementById("whisperBtn");
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (audioCtx.state === "suspended") await audioCtx.resume();

  if (!isWhisperRecording) {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      whisperChunks = [];
      mediaRecorder = new MediaRecorder(stream);

      const source = audioCtx.createMediaStreamSource(stream);
      const analyser = audioCtx.createAnalyser();
      analyser.fftSize = 512;
      source.connect(analyser);
      const dataArray = new Uint8Array(analyser.frequencyBinCount);

      let hasSpoken = false;
      let silenceStart = null;
      let vadTimer = null;

      const stopNow = () => {
        clearInterval(vadTimer);
        isWhisperRecording = false;
        btn.classList.remove("recording");
        btn.textContent = "🎤 Talk Now (Whisper)";
        if (window.vrmController) window.vrmController.setListening(false);
        if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
      };

      vadTimer = setInterval(() => {
        if (!isWhisperRecording) { clearInterval(vadTimer); return; }
        analyser.getByteFrequencyData(dataArray);
        const avg = dataArray.reduce((a, b) => a + b, 0) / dataArray.length;
        if (avg > 14) { hasSpoken = true; silenceStart = null; }
        else if (hasSpoken) {
          if (!silenceStart) silenceStart = Date.now();
          else if (Date.now() - silenceStart > 1500) stopNow();
        }
      }, 100);

      mediaRecorder.ondataavailable = (e) => { if (e.data.size > 0) whisperChunks.push(e.data); };
      mediaRecorder.onstop = async () => {
        clearInterval(vadTimer);
        stream.getTracks().forEach(t => t.stop());
        const blob = new Blob(whisperChunks, { type: "audio/webm" });
        document.getElementById("statusText").textContent = "⏳ Transcribing & auto-sending...";
        try {
          const res = await fetch("/api/transcribe", { method: "POST", body: blob });
          const data = await res.json();
          lastSttMs = data.stt_ms || 0;
          if (data.text) {
            const wake = parseWakeWord(data.text);
            if (wake.matched && !wake.command) await triggerWakeGreeting();
            else await dispatchToAgent(wake.matched ? wake.command : data.text, data.text, false);
          } else { document.getElementById("statusText").textContent = "⚠️ Didn't catch that. Try again."; }
        } catch (err) { document.getElementById("statusText").textContent = "⚠️ Transcription error."; }
      };

      mediaRecorder.start();
      isWhisperRecording = true;
      btn.classList.add("recording");
      btn.textContent = "⏹️ Listening... (Auto-Send)";
      if (window.vrmController) window.vrmController.setListening(true);
      document.getElementById("statusText").textContent = "🔴 Speak now — auto-sends when you stop";
    } catch (e) { alert("Microphone access denied!"); }
  } else {
    isWhisperRecording = false;
    btn.classList.remove("recording");
    btn.textContent = "🎤 Talk Now (Whisper)";
    if (window.vrmController) window.vrmController.setListening(false);
    if (mediaRecorder && mediaRecorder.state !== "inactive") mediaRecorder.stop();
  }
}

async function uploadDocument(input) {
  const file = input.files[0];
  if (!file) return;
  document.getElementById("statusText").textContent = `📄 Indexing ${file.name}...`;
  let content = "";
  if (file.name.toLowerCase().endsWith(".pdf") && window.pdfjsLib) {
    try {
      const arrayBuffer = await file.arrayBuffer();
      const pdf = await pdfjsLib.getDocument({ data: arrayBuffer }).promise;
      for (let i = 1; i <= Math.min(pdf.numPages, 25); i++) {
        const page = await pdf.getPage(i);
        const textContent = await page.getTextContent();
        content += textContent.items.map(item => item.str).join(" ") + "\n";
      }
    } catch (e) { alert("Could not read PDF file."); return; }
  } else { content = await file.text(); }

  await fetch("/api/upload_doc", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: file.name, content })
  });
  const badge = document.getElementById("docBadge");
  badge.textContent = "📄 " + file.name;
  badge.classList.add("visible");
  addMsg("ai", `Indexed "${file.name}" into RAG memory!`);
  document.getElementById("statusText").textContent = "Ready — Document Indexed";
  input.value = "";
}

function exportChat() {
  if (!chatHistoryExport.length) { alert("No messages to export yet."); return; }
  const blob = new Blob([chatHistoryExport.join("\n\n")], { type: "text/plain" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${personas[activeAgent]?.name || "Nova"}_Chat.txt`;
  a.click();
}

function requestLocation(silent = false) {
  if (!navigator.geolocation) return;
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const locStr = `${pos.coords.latitude.toFixed(4)},${pos.coords.longitude.toFixed(4)}`;
      await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ location: locStr }) });
      const btn = document.getElementById("locBtn");
      btn.classList.add("active");
      btn.textContent = "📍 Location On";
    },
    () => { if (!silent) alert("Location permission denied. Using IP location."); }
  );
}

const searchInput = document.getElementById("webSearchInput");
const suggestBox = document.getElementById("liveSuggestList");
function updateSuggestHighlight() { suggestBox.querySelectorAll(".live-suggest-item").forEach((el, idx) => el.classList.toggle("active", idx === activeSuggestIdx)); }
function closeSuggestions() { suggestBox.classList.remove("open"); activeSuggestIdx = -1; }

searchInput.addEventListener("input", () => {
  clearTimeout(suggestTimer);
  const q = searchInput.value.trim();
  if (q.length < 2) { currentSuggestions = []; closeSuggestions(); return; }
  suggestTimer = setTimeout(async () => {
    try {
      const res = await fetch("/api/suggest?q=" + encodeURIComponent(q));
      const data = await res.json();
      if (data.suggestions && data.suggestions.length > 0) {
        currentSuggestions = data.suggestions; activeSuggestIdx = -1; suggestBox.innerHTML = "";
        currentSuggestions.forEach((item, idx) => {
          const div = document.createElement("div"); div.className = "live-suggest-item"; div.textContent = "🔍 " + item;
          div.onmouseenter = () => { activeSuggestIdx = idx; updateSuggestHighlight(); };
          div.onclick = () => { searchInput.value = item; closeSuggestions(); directWebSearch(); };
          suggestBox.appendChild(div);
        });
        suggestBox.classList.add("open");
      } else { currentSuggestions = []; closeSuggestions(); }
    } catch (e) { closeSuggestions(); }
  }, 180);
});

searchInput.addEventListener("keydown", (e) => {
  const isOpen = suggestBox.classList.contains("open") && currentSuggestions.length > 0;
  if (e.key === "ArrowDown" && isOpen) { e.preventDefault(); activeSuggestIdx = (activeSuggestIdx + 1) % currentSuggestions.length; searchInput.value = currentSuggestions[activeSuggestIdx]; updateSuggestHighlight(); }
  else if (e.key === "ArrowUp" && isOpen) { e.preventDefault(); activeSuggestIdx = (activeSuggestIdx - 1 + currentSuggestions.length) % currentSuggestions.length; searchInput.value = currentSuggestions[activeSuggestIdx]; updateSuggestHighlight(); }
  else if (e.key === "Enter") { e.preventDefault(); if (isOpen && activeSuggestIdx >= 0) searchInput.value = currentSuggestions[activeSuggestIdx]; directWebSearch(); }
  else if (e.key === "Escape") { closeSuggestions(); }
});

function directWebSearch() {
  closeSuggestions();
  const engineKey = document.getElementById("searchEngineSelect").value;
  const engine = SEARCH_ENGINES[engineKey] || SEARCH_ENGINES.google;
  const q = searchInput.value.trim();
  window.open(q ? engine.url(q) : engine.home, "_blank");
  if (q) addMsg("user", `🔍 [${engineKey.toUpperCase()}] ${q}`);
  searchInput.value = "";
}

const cmdInput = document.getElementById("manualCmdInput");
const cmdSuggestBox = document.getElementById("cmdSuggestList");
function updateCmdHighlight() { cmdSuggestBox.querySelectorAll(".live-suggest-item").forEach((el, idx) => el.classList.toggle("active", idx === activeCmdIdx)); }
function closeCmdSuggestions() { cmdSuggestBox.classList.remove("open"); activeCmdIdx = -1; }

cmdInput.addEventListener("input", () => {
  clearTimeout(cmdSuggestTimer);
  const q = cmdInput.value.trim();
  if (q.length < 2) { closeCmdSuggestions(); return; }
  cmdSuggestTimer = setTimeout(async () => {
    try {
      const res = await fetch("/api/suggest?q=" + encodeURIComponent(q));
      const data = await res.json();
      if (data.suggestions && data.suggestions.length > 0) {
        currentCmdSuggestions = data.suggestions; activeCmdIdx = -1; cmdSuggestBox.innerHTML = "";
        currentCmdSuggestions.forEach((item, idx) => {
          const div = document.createElement("div"); div.className = "live-suggest-item"; div.textContent = "💬 " + item;
          div.onmouseenter = () => { activeCmdIdx = idx; updateCmdHighlight(); };
          div.onclick = () => { cmdInput.value = item; closeCmdSuggestions(); cmdInput.focus(); };
          cmdSuggestBox.appendChild(div);
        });
        cmdSuggestBox.classList.add("open");
      } else { closeCmdSuggestions(); }
    } catch (e) { closeCmdSuggestions(); }
  }, 180);
});

cmdInput.addEventListener("keydown", (e) => {
  const isOpen = cmdSuggestBox.classList.contains("open") && currentCmdSuggestions.length > 0;
  if (e.key === "ArrowDown" && isOpen) { e.preventDefault(); activeCmdIdx = (activeCmdIdx + 1) % currentCmdSuggestions.length; cmdInput.value = currentCmdSuggestions[activeCmdIdx]; updateCmdHighlight(); }
  else if (e.key === "ArrowUp" && isOpen) { e.preventDefault(); activeCmdIdx = (activeCmdIdx - 1 + currentCmdSuggestions.length) % currentCmdSuggestions.length; cmdInput.value = currentCmdSuggestions[activeCmdIdx]; updateCmdHighlight(); }
  else if (e.key === "Enter") { e.preventDefault(); if (isOpen && activeCmdIdx >= 0) cmdInput.value = currentCmdSuggestions[activeCmdIdx]; sendManualCommand(false); }
  else if (e.key === "Escape") { closeCmdSuggestions(); }
});

document.addEventListener("click", (e) => {
  if (!e.target.closest(".search-input-wrap")) { closeSuggestions(); closeCmdSuggestions(); }
});

async function sendManualCommand(forceWeb = false) {
  closeCmdSuggestions();
  const text = cmdInput.value.trim();
  if (!text || isBusy) return;
  cmdInput.value = "";
  lastSttMs = 0;
  await dispatchToAgent(text, forceWeb ? `🌐 ${text}` : text, forceWeb);
}

function processAudioQueue() {
  if (isPlayingQueue || audioQueue.length === 0) {
    if (!isPlayingQueue && streamFinished) finishTurn();
    return;
  }
  isPlayingQueue = true;
  const item = audioQueue.shift();
  document.getElementById("statusText").textContent = `${item.agent} is speaking...`;
  playWithLipSync(item.audio_b64, () => { isPlayingQueue = false; processAudioQueue(); });
}

function finishTurn() {
  isBusy = false;
  if (window.vrmController) { window.vrmController.setEmotion("neutral"); window.vrmController.setListening(Date.now() < awakeUntil); }
  document.getElementById("statusText").textContent = micActive
    ? `👂 Listening for "Hey ${personas[activeAgent].name}"`
    : "Ready — Click Hands-Free or Talk Now";
  if (micActive && recognition) { try { recognition.start(); } catch (e) {} }
}

async function dispatchToAgent(commandText, displayLabel, forceWeb = false) {
  isBusy = true; streamFinished = false; audioQueue = [];
  if (window.vrmController) window.vrmController.setListening(false);
  if (recognition) { try { recognition.stop(); } catch (e) {} }
  document.getElementById("statusText").textContent = forceWeb ? "Searching internet..." : "Thinking...";
  addMsg("user", displayLabel);

  const sttToSend = lastSttMs;
  lastSttMs = 0;

  const aiBubble = addMsg("ai", "");
  let fullAiText = "";
  try {
    const res = await fetch("/api/chat_stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: commandText, force_web: forceWeb, stt_ms: sttToSend })
    });
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let leftover = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      leftover += decoder.decode(value, { stream: true });
      const lines = leftover.split("\n");
      leftover = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const data = JSON.parse(line);
        if (data.latency) {
          const { stt_ms, llm_ms, tts_ms } = data.latency;
          const sttTxt = stt_ms > 0 ? `STT ${(stt_ms/1000).toFixed(2)}s | ` : "";
          document.getElementById("latencyBadge").textContent =
            `⚡ ${sttTxt}LLM ${(llm_ms/1000).toFixed(2)}s | TTS ${(tts_ms/1000).toFixed(2)}s`;
        }
        fullAiText = (fullAiText + " " + data.text).trim();
        aiBubble.textContent = fullAiText;
        document.getElementById("chatBox").scrollTop = document.getElementById("chatBox").scrollHeight;
        audioQueue.push(data);
        processAudioQueue();
      }
    }
    if (fullAiText) chatHistoryExport.push(`${personas[activeAgent].name}: ${fullAiText}`);
    streamFinished = true;
    if (!isPlayingQueue && audioQueue.length === 0) finishTurn();
  } catch (e) { streamFinished = true; finishTurn(); }
}

async function init() {
  const savedEngine = localStorage.getItem("searchEngine");
  if (savedEngine && SEARCH_ENGINES[savedEngine]) document.getElementById("searchEngineSelect").value = savedEngine;
  const res = await fetch("/api/config");
  const data = await res.json();
  personas = data.personas; contacts = data.contacts; activeAgent = data.agent; selectedAgent = activeAgent;
  userName = data.user_name || ""; hasApiKey = data.has_api_key; autostartEnabled = data.autostart;
  if (data.location) { document.getElementById("locBtn").classList.add("active"); document.getElementById("locBtn").textContent = "📍 Location On"; }
  else requestLocation(true);
  applyPersonaUI(activeAgent);
  fetchAiPreview("");
  setInterval(pollAlerts, 3000);
}

async function pollAlerts() {
  if (isBusy) return;
  try {
    const res = await fetch("/api/alerts");
    const data = await res.json();
    if (data.alert) {
      isBusy = true; streamFinished = true;
      if (recognition) { try { recognition.stop(); } catch (e) {} }
      addMsg("ai", data.alert.text);
      document.getElementById("statusText").textContent = `${data.alert.agent} Reminder!`;
      playWithLipSync(data.alert.audio_b64, () => finishTurn());
    }
  } catch (e) {}
}

function applyPersonaUI(key) {
  const p = personas[key];
  document.documentElement.style.setProperty("--accent", p.color);
  document.documentElement.style.setProperty("--gold", p.gold || "#fbbf24");
  document.title = p.name + " — Royal AI Studio";
  document.getElementById("headerName").textContent = p.name;
  document.getElementById("previewTitle").textContent = `✨ ${p.name} Studio`;
  document.getElementById("wakeBadge").textContent = `🔒 Say "Hey ${p.name}" or "${p.name}"`;
  document.getElementById("manualCmdInput").placeholder = `Type a command to ${p.name}...`;
  document.getElementById("userGreeting").textContent = userName ? `Hi, ${userName}` : "";

  const tryLoadVRM = () => {
    if (window.vrmController) window.vrmController.loadModel(p.vrm);
    else setTimeout(tryLoadVRM, 120);
  };
  tryLoadVRM();
}

function switchTab(tab) {
  document.getElementById("tabVoice").classList.toggle("active", tab === "voice");
  document.getElementById("tabUser").classList.toggle("active", tab === "user");
  document.getElementById("tabContacts").classList.toggle("active", tab === "contacts");
  document.getElementById("voicePanel").style.display = tab === "voice" ? "block" : "none";
  document.getElementById("userPanel").style.display = tab === "user" ? "block" : "none";
  document.getElementById("contactsPanel").style.display = tab === "contacts" ? "block" : "none";
  document.getElementById("saveSettingsBtn").style.display = tab === "contacts" ? "none" : "inline-block";
}

function renderPersonaList() {
  const list = document.getElementById("personaList"); list.innerHTML = "";
  for (const [key, p] of Object.entries(personas)) {
    const div = document.createElement("div");
    div.className = "persona-option" + (key === selectedAgent ? " selected" : "");
    div.innerHTML = `<strong>${p.fallback_emoji} ${p.name}</strong><div style="font-size:0.8rem;color:#94a3b8">${p.voice}</div>`;
    div.onclick = () => { selectedAgent = key; renderPersonaList(); };
    list.appendChild(div);
  }
}

function renderContactsList() {
  const list = document.getElementById("contactsList"); list.innerHTML = "";
  for (const [name, phone] of Object.entries(contacts)) {
    const row = document.createElement("div"); row.className = "contact-row";
    row.innerHTML = `<span><strong>${name}</strong>: ${phone}</span><button class="del-btn" onclick="deleteContact('${name}')">Delete</button>`;
    list.appendChild(row);
  }
}

async function addContact() {
  const name = document.getElementById("newContactName").value.trim().toLowerCase();
  const phone = document.getElementById("newContactPhone").value.trim();
  if (!name || !phone) return;
  const res = await fetch("/api/contacts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "add", name, phone }) });
  contacts = (await res.json()).contacts;
  document.getElementById("newContactName").value = ""; document.getElementById("newContactPhone").value = "";
  renderContactsList();
}

async function deleteContact(name) {
  const res = await fetch("/api/contacts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "delete", name }) });
  contacts = (await res.json()).contacts; renderContactsList();
}

function openSettings() {
  selectedAgent = activeAgent;
  document.getElementById("userNameInput").value = userName;
  document.getElementById("apiKeyInput").value = "";
  document.getElementById("apiKeyInput").placeholder = hasApiKey ? "Saved (leave blank to keep)" : "Paste gsk_... key here";
  document.getElementById("autostartCheck").checked = autostartEnabled;
  renderPersonaList(); renderContactsList(); switchTab("voice");
  document.getElementById("settingsModal").classList.add("open");
}

function closeSettings() { document.getElementById("settingsModal").classList.remove("open"); }

async function saveSettings() {
  const newName = document.getElementById("userNameInput").value.trim();
  const newKey = document.getElementById("apiKeyInput").value.trim();
  const autoStart = document.getElementById("autostartCheck").checked;
  const body = { agent: selectedAgent, user_name: newName, autostart: autoStart };
  if (newKey) body.groq_api_key = newKey;

  const res = await fetch("/api/config", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  activeAgent = selectedAgent; userName = newName; autostartEnabled = data.autostart;
  if (newKey) hasApiKey = true;
  awakeUntil = 0;
  applyPersonaUI(activeAgent); closeSettings(); fetchAiPreview("");
  addMsg("ai", `Settings saved! Active assistant: ${personas[activeAgent].name}`);
}

function addMsg(role, text) {
  const box = document.getElementById("chatBox");
  const div = document.createElement("div"); div.className = "msg " + role; div.textContent = text;
  box.appendChild(div); box.scrollTop = box.scrollHeight;
  if (role === "user" && text) chatHistoryExport.push(`You: ${text}`);
  return div;
}

function interruptAgent() {
  audioQueue = []; isPlayingQueue = false; streamFinished = true;
  if (currentAudio) { currentAudio.pause(); currentAudio.currentTime = 0; currentAudio = null; }
  if (currentRaf) cancelAnimationFrame(currentRaf);
  if (window.vrmController) window.vrmController.setAudioLevel(0);
  document.getElementById("lipSyncBar").classList.remove("active");
  document.getElementById("stopBtn").classList.remove("visible");
  finishTurn();
}

document.addEventListener("keydown", (e) => {
  if (e.code === "Space" && document.activeElement.tagName !== "INPUT" && currentAudio) { e.preventDefault(); interruptAgent(); }
});

function playWithLipSync(base64Audio, onDone) {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (audioCtx.state === "suspended") audioCtx.resume();
  const audio = new Audio("data:audio/mp3;base64," + base64Audio);
  audio.volume = isMuted ? 0 : 1;
  currentAudio = audio;
  const source = audioCtx.createMediaElementSource(audio);
  const analyser = audioCtx.createAnalyser(); analyser.fftSize = 64;
  source.connect(analyser); analyser.connect(audioCtx.destination);
  const dataArray = new Uint8Array(analyser.frequencyBinCount);
  const barWrap = document.getElementById("lipSyncBar");
  const bars = barWrap.querySelectorAll(".bar");
  barWrap.classList.add("active"); document.getElementById("stopBtn").classList.add("visible");

  function animate() {
    analyser.getByteFrequencyData(dataArray);
    let avg = 0; for (let i = 0; i < 12; i++) avg += dataArray[i]; avg /= 12;
    if (window.vrmController) window.vrmController.setAudioLevel(Math.min(1, avg / 110));
    bars.forEach((b, idx) => { b.style.height = Math.max(6, Math.min(34, (dataArray[idx * 2 + 1] || 0) / 6)) + "px"; });
    currentRaf = requestAnimationFrame(animate);
  }
  audio.onplay = () => animate();
  audio.onended = () => {
    cancelAnimationFrame(currentRaf); currentAudio = null;
    if (window.vrmController) window.vrmController.setAudioLevel(0);
    barWrap.classList.remove("active"); document.getElementById("stopBtn").classList.remove("visible");
    onDone();
  };
  audio.play();
}

function parseWakeWord(transcript) {
  const lower = transcript.toLowerCase().trim();
  for (const w of personas[activeAgent].wake_words) {
    if (lower.includes(w)) {
      const idx = lower.indexOf(w) + w.length;
      return { matched: true, command: transcript.slice(idx).replace(/^[,.\s]+/, "").trim() };
    }
  }
  return { matched: false, command: "" };
}

function startHandsFree() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) { document.getElementById("statusText").textContent = "⚠️ Use 🎤 Talk Now (Whisper)!"; return; }
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  micActive = true; document.getElementById("startBtn").style.display = "none";

  recognition = new SpeechRecognition();
  recognition.lang = "en-IN"; recognition.continuous = true; recognition.interimResults = true;
  recognition.onstart = () => { if (!isBusy) document.getElementById("statusText").textContent = `👂 Listening for "Hey ${personas[activeAgent].name}"`; };
  recognition.onresult = async (event) => {
    if (isBusy) return;
    const last = event.results[event.results.length - 1];
    const rawText = last[0].transcript.trim();
    if (!rawText) return;
    if (!last.isFinal) { document.getElementById("statusText").textContent = `👂 Heard: "${rawText}"`; return; }

    const wake = parseWakeWord(rawText);
    if (wake.matched) {
      if (wake.command) { awakeUntil = 0; lastSttMs = 0; await dispatchToAgent(wake.command, rawText, false); }
      else { await triggerWakeGreeting(); }
      return;
    }
    if (Date.now() < awakeUntil) { awakeUntil = 0; lastSttMs = 0; await dispatchToAgent(rawText, rawText, false); }
  };
  recognition.onerror = (e) => { document.getElementById("statusText").textContent = `⚠️ Mic (${e.error}) — Use 🎤 Talk Now (Whisper)!`; };
  recognition.onend = () => { if (micActive && !isBusy) setTimeout(() => { try { recognition.start(); } catch (e) {} }, 300); };
  recognition.start();
}

init();
</script>
</body>
</html>
"""

# ==========================================
# 🌐 LOCAL HTTP SERVER
# ==========================================
class NovaHandler(http.server.BaseHTTPRequestHandler):
    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body)
        elif parsed.path == "/api/config":
            self._send_json({
                "agent": current_config["agent"],
                "user_name": current_config.get("user_name", ""),
                "location": current_config.get("location", ""),
                "has_api_key": bool(client),
                "autostart": get_autostart_enabled(),
                "personas": PERSONAS,
                "contacts": contacts,
            })
        elif parsed.path == "/api/greet":
            self._send_json(make_wake_greeting())
        elif parsed.path == "/api/alerts":
            alert = pending_alerts.pop(0) if pending_alerts else None
            self._send_json({"alert": alert})
        elif parsed.path == "/api/suggest":
            q = urllib.parse.parse_qs(parsed.query).get("q", [""])[0]
            self._send_json({"suggestions": fetch_live_suggestions(q)})
        elif parsed.path.startswith("/assets/"):
            rel_path = parsed.path.lstrip("/")
            file_path = os.path.join(BASE_DIR, rel_path)
            if not os.path.exists(file_path):
                file_path = os.path.join(BUNDLE_DIR, rel_path)
            if os.path.exists(file_path):
                if file_path.endswith(".vrm") or file_path.endswith(".glb"):
                    ctype = "model/gltf-binary"
                elif file_path.endswith(".ico"):
                    ctype = "image/x-icon"
                elif file_path.endswith(".mp4"):
                    ctype = "video/mp4"
                else:
                    ctype = "image/png"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.end_headers()
                with open(file_path, "rb") as f:
                    self.wfile.write(f.read())
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def do_POST(self):
        global client
        length = int(self.headers.get("Content-Length", 0))
        if self.path == "/api/quit":
            self._send_json({"ok": True})
            threading.Timer(0.3, lambda: os._exit(0)).start()
            return
        if self.path == "/api/transcribe":
            t0 = time.perf_counter()
            audio_bytes = self.rfile.read(length)
            text = transcribe_audio_bytes(audio_bytes)
            stt_ms = int((time.perf_counter() - t0) * 1000)
            self._send_json({"text": text, "stt_ms": stt_ms})
            return

        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if self.path == "/api/ai_preview":
            self._send_json(generate_ai_preview(payload.get("idea", "")))
        elif self.path == "/api/config":
            agent_key = payload.get("agent", current_config["agent"])
            if agent_key in PERSONAS:
                current_config["agent"] = agent_key
            if "user_name" in payload:
                current_config["user_name"] = payload["user_name"].strip()
            if "location" in payload:
                current_config["location"] = payload["location"].strip()
            if "groq_api_key" in payload and payload["groq_api_key"].strip():
                current_config["groq_api_key"] = payload["groq_api_key"].strip()
                client = get_client()
            if "autostart" in payload:
                set_autostart(bool(payload["autostart"]))
            save_json(CONFIG_FILE, current_config)
            self._send_json({"ok": True, "agent": current_config["agent"], "autostart": get_autostart_enabled()})
        elif self.path == "/api/contacts":
            action = payload.get("action")
            name = payload.get("name", "").strip().lower()
            if action == "add" and name and payload.get("phone"):
                contacts[name] = payload["phone"].strip()
                save_json(CONTACTS_FILE, contacts)
            elif action == "delete" and name in contacts:
                del contacts[name]
                save_json(CONTACTS_FILE, contacts)
            self._send_json({"ok": True, "contacts": contacts})
        elif self.path == "/api/upload_doc":
            active_document["name"] = payload.get("name", "Document")
            active_document["chunks"] = chunk_document(payload.get("content", ""))
            self._send_json({"ok": True, "chunks": len(active_document["chunks"])})
        elif self.path == "/api/chat_stream":
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            for chunk_line in stream_chat_events(payload.get("text", ""), payload.get("force_web", False), payload.get("stt_ms", 0)):
                self.wfile.write(chunk_line.encode("utf-8"))
                self.wfile.flush()
        else:
            self.send_error(404)

    def log_message(self, format, *args):
        pass

if __name__ == "__main__":
    webbrowser.open(f"http://localhost:{PORT}")
    with socketserver.ThreadingTCPServer(("", PORT), NovaHandler) as httpd:
        httpd.serve_forever()