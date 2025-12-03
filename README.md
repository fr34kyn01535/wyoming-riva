# Riva STT & TTS for Home Assistant (Wyoming Protocol)

This project provides a complete, **fully local** Speech-to-Text (STT) and Text-to-Speech (TTS) solution for Home Assistant.

It leverages the power of **NVIDIA GPUs** and **NVIDIA Riva** to run state-of-the-art AI speech models directly on your hardware. This bridges Riva's capabilities to Home Assistant via the [Wyoming protocol](https://github.com/rhasspy/wyoming), ensuring high performance and privacy without relying on cloud services.

## ⚠️ Hardware & Architecture Support

**Tested on:** NVIDIA RTX 3090 and RTX 5090.

> [!IMPORTANT]
> **GPU Architecture & Model Optimization**
> Riva models must be optimized (compiled) for your specific GPU architecture. A model optimized for an RTX 3090 (Ampere) will **NOT** work on an RTX 5090 (Blackwell) and vice-versa.
>
> *   **First Run**: When you start the container, Riva will automatically compile the `.rmir` models into optimized engines for your specific GPU. This process can take **15-30 minutes** depending on the model size and GPU speed.
> *   **Changing GPUs**: If you move this setup to a different GPU, you must clear the `models/` directory (except for `.rmir` files) to force a recompilation.

**Riva Version Compatibility:**
Ensure you use the correct `riva-speech` Docker tag compatible with your GPU driver and CUDA version.
*   Check the [NVIDIA Riva Support Matrix](https://docs.nvidia.com/deeplearning/riva/user-guide/docs/support-matrix.html) for details.

---

## 1. Obtain NVIDIA NGC Credentials

To download models, you need an API key from NVIDIA NGC.

1.  Sign up/Log in to [NVIDIA NGC](https://ngc.nvidia.com/).
2.  Go to **Setup** > **Get API Key**.
3.  Click **Generate API Key**.
4.  Save this key; you will need it to log in to the Docker registry.

```bash
docker login nvcr.io
# Username: $oauthtoken
# Password: <YOUR_API_KEY>
```

## 2. Download Models (English, German, French, etc.)

## 2. Download Models (English, German, French, etc.)

Configuration is handled in the `.env` file.

1.  **Create your config**: Copy `.env.example` to `.env`.
    ```powershell
    Copy-Item .env.example .env
    ```
2.  **Edit `.env`**:
    *   Set `MODEL_LANGUAGE` (e.g., `en-US`, `de-DE`).
    *   (Optional) Set `NGC_API_KEY` and `NGC_ORG` if you need to download private models.
3.  **Run the Download Command**:
    ```powershell
    docker compose run --rm riva-speech riva_init.sh
    ```
    This will pull the `.rmir` files from NGC into the `./riva-speech/models` directory based on your `.env` settings.

> [!TIP]
> You can have multiple languages. After downloading one language, rename the `.rmir` files or organize them, then change `.env` and download the next. The Wyoming integration is built to discover all available models in the `models` directory.

## 3. Run via Docker Compose

Once models are downloaded (or if you have `.rmir` files placed in `./models` manually):

1.  **Start the Services**:
    ```powershell
    docker compose up -d
    ```

2.  **Monitor Progress**:
    The first run will take time to optimize models. Watch the logs:
    ```powershell
    docker compose logs -f riva-speech
    ```
    Wait until you see: `Riva Conversational AI Server listening on 0.0.0.0:50051`.

3.  **Verify Wyoming Service**:
    ```powershell
    docker compose logs -f wyoming-riva
    ```
    Should show: `INFO:__main__:Ready`.

## 4. Enable in Home Assistant

1.  **Go to Settings > Devices & Services**.
2.  Click **Add Integration**.
3.  Search for **Wyoming Protocol**.
4.  **Host**: Enter the IP address of your machine running Docker (e.g., `192.168.1.x`).
    *   *Do not use `localhost` if HA is on a different machine or VM.*
5.  **Port**: `10300`.
6.  Click **Submit**.

You will now see a new "NVIDIA Riva" device. You can configure your Voice Assistants in Home Assistant to use **NVIDIA Riva** for both Speech-to-Text and Text-to-Speech.

### Troubleshooting
*   **Firewall**: Ensure port `10300` (Wyoming) and `50051` (Riva GRPC) are open on your Windows Firewall.
*   **Audio Encoding**: If you get "Audio decoder exception", ensure you are using the latest version of this repo which forces `LINEAR_PCM` encoding.

## Architecture & Design Decisions

### Why not a HACS Component?

You might wonder why this isn't provided as a custom component (HACS) that runs inside Home Assistant.

1.  **Heavy Dependencies**: The Riva client requires complex dependencies (gRPC, Protobuf) that can be difficult to manage within the Home Assistant Python environment without causing conflicts.
2.  **Microservices Architecture**: The Wyoming protocol is designed to offload heavy processing to external services. Running the bridge in a separate container keeps your Home Assistant instance lightweight and stable.
3.  **GPU Isolation**: Since the Riva server requires a GPU and specific drivers, it's best managed as a distinct stack (Riva Server + Bridge) rather than trying to shoehorn it into the Home Assistant OS ecosystem.
