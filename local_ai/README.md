# Dedicated Local AI Runtime (`local_ai/`)

This folder is **100% separate** from the core backend (`app/`).
The core backend runs cleanly on any lightweight server (`nj-studio`, VPS, Cloud) with zero local GPU or Apple Silicon dependencies.

Use `local_ai/` on your **Mac / GPU machine** whenever you want to power LLM, Speech-to-Text (Whisper), or Voice Cloning (Chatterbox) **without paid cloud API keys**:

## 1. Localhost / Docker Desktop (Mac)
```bash
./local_ai/bridge.sh
```

## 2. SSH Reverse Bridge to `nj-studio`
Forwards your Mac's local ports (`11434`, `8090`, `8765`) privately over SSH to `nj-studio`:
```bash
./local_ai/bridge.sh nj-studio
```

## 3. Public HTTPS Ngrok Bridge (Works with Docker on any VPS)
Starts Ollama (`:11434` with host-header rewrite), MLX Whisper STT (`:8090`), and Chatterbox TTS (`:8765`), then prints HTTPS URLs to paste directly in **Settings**:
```bash
./local_ai/bridge.sh --mode ngrok --stt-key my-stt-secret --tts-key my-tts-secret
```

## 4. Switch Models Anytime
```bash
./local_ai/bridge.sh nj-studio \
  --llm-model qwen2.5:14b \
  --stt-model mlx-community/whisper-large-v3-turbo
```

In **Settings UI**, switch models/URLs anytime without restarting the core server:
- **LLM Models:** Save both local/Ollama profiles and cloud profiles -> click **Set Default**.
- **STT:** Switch between **Groq**, **OpenAI**, or your **Bridge URL**.
- **TTS:** Switch between **Edge (Free)**, **OpenAI / Custom**, or **Chatterbox Bridge**.
