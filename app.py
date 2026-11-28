import asyncio
import datetime
import hashlib
import os
import tempfile
import time
import streamlit as st
from groq import Groq
import edge_tts
from dotenv import load_dotenv

load_dotenv()
client = Groq(api_key=os.getenv("GROQ_API_KEY"))

MODEL = "openai/gpt-oss-120b"
MAX_HISTORY = 12

SYSTEM_PROMPT = {
    "role": "system",
    "content": (
        "You are a friendly Indian voice assistant. "
        "Reply in natural, everyday Hinglish. Write Hindi words in Devanagari and common English words in English. "
        "Keep replies short (1 to 2 sentences). Never use markdown, bullet points, or emojis."
    ),
}

# --- PHASE 4: TOOLS ---
def get_current_time():
    now = datetime.datetime.now()
    return now.strftime("%I:%M %p, %A, %d %B %Y")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current local time and date when the user asks for the time or today's date.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }
]

# --- STT, LLM & TTS HELPERS ---
def transcribe(audio_bytes):
    transcription = client.audio.transcriptions.create(
        file=("input.wav", audio_bytes),
        model="whisper-large-v3-turbo",
        prompt="Namaste, yeh ek natural Hindi aur Hinglish conversation hai.",
        response_format="text",
    )
    return transcription.strip()

def get_llm_reply(user_text):
    st.session_state.messages.append({"role": "user", "content": user_text})
    if len(st.session_state.messages) > MAX_HISTORY + 1:
        st.session_state.messages = [SYSTEM_PROMPT] + st.session_state.messages[-MAX_HISTORY:]

    response = client.chat.completions.create(
        model=MODEL,
        messages=st.session_state.messages,
        tools=TOOLS,
        tool_choice="auto",
    )
    msg = response.choices[0].message

    if msg.tool_calls:
        st.session_state.messages.append(msg)
        for tc in msg.tool_calls:
            if tc.function.name == "get_current_time":
                result = get_current_time()
                st.session_state.messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })
        followup = client.chat.completions.create(
            model=MODEL,
            messages=st.session_state.messages,
        )
        reply = followup.choices[0].message.content
    else:
        reply = msg.content

    st.session_state.messages.append({"role": "assistant", "content": reply})
    return reply

async def synthesize_speech(text, voice):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".mp3") as tmp:
        tmp_path = tmp.name
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(tmp_path)
    with open(tmp_path, "rb") as f:
        audio_bytes = f.read()
    os.remove(tmp_path)
    return audio_bytes

# --- STREAMLIT UI ---
st.set_page_config(page_title="Hinglish AI Voice Agent", page_icon="🎙️")
st.title("🎙️ Hinglish AI Voice Agent")

# Sidebar controls
with st.sidebar:
    st.header("Settings")
    voice = st.selectbox(
        "Agent Voice",
        ["hi-IN-MadhurNeural", "hi-IN-SwaraNeural", "en-IN-PrabhatNeural", "en-IN-NeerjaNeural"],
    )
    if st.button("🗑️ Clear Conversation"):
        st.session_state.messages = [SYSTEM_PROMPT]
        st.session_state.chat_log = []
        st.session_state.last_audio_hash = None
        st.rerun()

    st.divider()
    st.subheader("⏱️ Last Turn Latency")
    if "latency" in st.session_state:
        st.metric("STT (Whisper)", f"{st.session_state.latency['stt']:.2f}s")
        st.metric("LLM (Groq)", f"{st.session_state.latency['llm']:.2f}s")
        st.metric("TTS (Edge)", f"{st.session_state.latency['tts']:.2f}s")

# Initialize session state
if "messages" not in st.session_state:
    st.session_state.messages = [SYSTEM_PROMPT]
if "chat_log" not in st.session_state:
    st.session_state.chat_log = []
if "last_audio_hash" not in st.session_state:
    st.session_state.last_audio_hash = None

# Display chat history
for role, text in st.session_state.chat_log:
    with st.chat_message(role):
        st.write(text)

# Browser microphone input
audio_file = st.audio_input("Click the mic, speak in Hindi/Hinglish, and click stop:")

if audio_file is not None:
    audio_bytes = audio_file.getvalue()
    audio_hash = hashlib.md5(audio_bytes).hexdigest()

    # Only process new recordings
    if audio_hash != st.session_state.last_audio_hash:
        st.session_state.last_audio_hash = audio_hash

        with st.spinner("Listening & thinking..."):
            t0 = time.time()
            user_text = transcribe(audio_bytes)
            stt_time = time.time() - t0

            if user_text:
                st.session_state.chat_log.append(("user", user_text))
                with st.chat_message("user"):
                    st.write(user_text)

                t1 = time.time()
                reply = get_llm_reply(user_text)
                llm_time = time.time() - t1

                t2 = time.time()
                reply_audio = asyncio.run(synthesize_speech(reply, voice))
                tts_time = time.time() - t2

                st.session_state.latency = {"stt": stt_time, "llm": llm_time, "tts": tts_time}
                st.session_state.chat_log.append(("assistant", reply))

                with st.chat_message("assistant"):
                    st.write(reply)
                    st.audio(reply_audio, format="audio/mp3", autoplay=True)
            else:
                st.warning("Didn't catch that. Please try speaking again.")