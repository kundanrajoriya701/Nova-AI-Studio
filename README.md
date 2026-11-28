# ✨ Nova AI Studio

A standalone, 3D voice-activated Windows desktop AI assistant built with Python, Three.js, VRM, and the Groq API. Nova listens, speaks with real-time audio-reactive lip-sync, monitors live pipeline latency, and directly automates Windows PC tasks.

---

## 🚀 Key Features

* **🧊 Interactive 3D VRM Stage:** Renders 3D avatars inside a 9:16 Royal Cube with dynamic RGB lighting, eye-blinking, idle gestures, and audio-reactive lip-sync across 3 personas (**Nova**, **Alexa**, and **Mike**).
* **⚡ Low-Latency Voice Pipeline:** Combines **Groq Whisper** (with automatic silence detection), sentence-by-sentence **Groq LLM streaming**, and **Edge-TTS**, with a live `STT | LLM | TTS` latency monitor logged to `latency_log.csv`.
* **💻 20+ Windows PC Automation Skills:** Voice and text control for Bluetooth, screen brightness, screenshots, closing browser tabs, volume/media playback, File Explorer, Recycle Bin, app launching, and immediate WhatsApp messaging.
* **👁️ Screen-Aware Vision & Local RAG:** Inspects your active screen using Vision AI and answers questions from uploaded PDFs or text files using local chunked retrieval.
* **🧠 Smart Memory:** Maintains a rolling 12-turn conversation window alongside persistent JSON long-term memory and contacts stored safely in `%APPDATA%\NovaAI`.
* **🔑 Bring Your Own API Key (BYOK):** Configure your own free Groq API key directly inside the app's Settings—no `.env` file editing required.

---

## 📦 Quick Start (Windows Installer)

No Python installation required.

1. Download **`Nova_Setup.exe`** from the [Releases](https://github.com/kundanrajoriya701/Nova-AI-Studio/releases) page.
2. Run the installer and launch **Nova AI Studio** from your Desktop shortcut.
3. Get a free Groq API key at [console.groq.com/keys](https://console.groq.com/keys).
4. In Nova, open **⚙️ Settings → 🧑 User & App**, enter your name, paste your Groq API key, and click **Save & Apply**.

*(Note: Your API key is stored locally on your machine and is never shared.)*

---

## 🛠️ Run from Source (Developers)

```powershell
git clone [https://github.com/kundanrajoriya701/Nova-AI-Studio.git](https://github.com/kundanrajoriya701/Nova-AI-Studio.git)
cd Nova-AI-Studio
python -m venv .venv
.venv\Scripts\activate
pip install groq edge-tts python-dotenv
python web_nova.py

🧰 Tech Stack
Backend: Python, Local HTTP Server, Windows PowerShell & WinRT APIs

AI & Voice: Groq API (LLM Streaming, Whisper STT, Vision), Edge-TTS

3D & Frontend: Three.js, @pixiv/three-vrm, HTML5, CSS3, JavaScript (ES6+), PDF.js

Packaging: PyInstaller, Inno Setup

👤 Author
Kundan Rajoriya

Built as a standalone Windows 3D AI desktop assistant.
