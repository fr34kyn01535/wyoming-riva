#!/usr/bin/env python3
import argparse
import asyncio
import logging
import queue
import threading
from functools import partial
from typing import Optional

import riva.client
import riva.client.proto.riva_asr_pb2 as rasr
import riva.client.proto.riva_tts_pb2 as rtts
from wyoming.asr import Transcribe, Transcript
from wyoming.audio import AudioChunk, AudioStart, AudioStop
from wyoming.event import Event
from wyoming.info import AsrModel, AsrProgram, Attribution, Info, Describe, TtsProgram, TtsVoice
from wyoming.tts import Synthesize
from wyoming.server import AsyncEventHandler, AsyncServer

_LOGGER = logging.getLogger(__name__)

class RivaEventHandler(AsyncEventHandler):
    def __init__(
        self,
        cli_args: argparse.Namespace,
        wyoming_info: Info,
        voices: dict[str, str],
        *args,
        **kwargs,
    ) -> None:
        super().__init__(*args, **kwargs)
        self.cli_args = cli_args
        self.wyoming_info = wyoming_info
        self.voices = voices
        self.audio_queue: queue.Queue = queue.Queue()
        self.transcript_queue: queue.Queue = queue.Queue()
        self.transcription_thread: Optional[threading.Thread] = None
        self.running = True
        self.language = "en-US" # Default, can be overridden by Transcribe event
        self.event_loop = None

    async def handle_event(self, event: Event) -> bool:
        if Describe.is_type(event.type):
            await self.write_event(self.wyoming_info.event())
            return True

        if Transcribe.is_type(event.type):
            transcribe = Transcribe.from_event(event)
            if transcribe.language:
                self.language = transcribe.language
            _LOGGER.debug("Transcription requested for language: %s", self.language)
            return True

        if AudioStart.is_type(event.type):
            _LOGGER.debug("Audio stream started")
            self.running = True
            self.audio_queue = queue.Queue()
            self.transcript_queue = queue.Queue()
            self.event_loop = asyncio.get_event_loop()
            self.transcription_thread = threading.Thread(
                target=self._transcribe_loop, daemon=True
            )
            self.transcription_thread.start()
            # Start a task to send transcripts
            asyncio.create_task(self._send_transcripts())
            return True

        if AudioChunk.is_type(event.type):
            chunk = AudioChunk.from_event(event)
            self.audio_queue.put(chunk.audio)
            return True

        if AudioStop.is_type(event.type):
            _LOGGER.debug("Audio stream stopped")
            self.audio_queue.put(None) # Signal end of stream
            return True

        if Synthesize.is_type(event.type):
            synthesize = Synthesize.from_event(event)
            _LOGGER.debug("Synthesis requested: %s", synthesize.text)
            await self._synthesize(synthesize.text)
            return True

        return True

    def _audio_generator(self):
        while self.running:
            data = self.audio_queue.get()
            if data is None:
                return
            yield data

    def _transcribe_loop(self):
        try:
            auth = riva.client.Auth(uri=self.cli_args.riva_uri)
            asr_service = riva.client.ASRService(auth)
            
            config = riva.client.StreamingRecognitionConfig(
                config=riva.client.RecognitionConfig(
                    language_code=self.language,
                    max_alternatives=1,
                    enable_automatic_punctuation=True,
                    verbatim_transcripts=False,
                    encoding=riva.client.AudioEncoding.LINEAR_PCM,
                    sample_rate_hertz=16000,
                    audio_channel_count=1,
                ),
                interim_results=False, # Wyoming usually expects final results, but we could support interim
            )

            responses = asr_service.streaming_response_generator(
                audio_chunks=self._audio_generator(),
                streaming_config=config,
            )

            for response in responses:
                if not response.results:
                    continue

                for result in response.results:
                    if not result.alternatives:
                        continue
                    
                    if result.is_final:
                        transcript_text = result.alternatives[0].transcript
                        _LOGGER.info("Transcript: %s", transcript_text)
                        
                        # Queue transcript to be sent by async task
                        self.transcript_queue.put(transcript_text)

        except Exception:
            _LOGGER.exception("Error in transcription loop")

    async def _send_transcripts(self) -> None:
        """Async task to send transcripts from the queue"""
        while self.running:
            try:
                # Check for transcripts with a timeout
                await asyncio.sleep(0.01)  # Small delay to prevent busy waiting
                try:
                    transcript_text = self.transcript_queue.get_nowait()
                    await self.write_event(Transcript(text=transcript_text).event())
                except queue.Empty:
                    continue
            except Exception:
                _LOGGER.exception("Error sending transcript")
    
    async def _synthesize(self, text: str) -> None:
        """Synthesize text to speech using Riva"""
        try:
            auth = riva.client.Auth(uri=self.cli_args.riva_uri)
            tts_service = riva.client.SpeechSynthesisService(auth)
            
            # Select voice and language
            if self.voices:
                # Default to the first available voice/language
                language_code, voice_name = next(iter(self.voices.items()))
                voice_name = str(voice_name).strip()
                _LOGGER.debug("Using voice %s for language %s", voice_name, language_code)
            else:
                _LOGGER.error("No TTS voices available")
                return

            # Create synthesis request
            # Note: We use streaming response to get audio chunks as they are generated
            responses = tts_service.synthesize_online(
                text=text,
                voice_name=voice_name,
                language_code=language_code,
                encoding=riva.client.AudioEncoding.LINEAR_PCM,
                sample_rate_hz=22050, # FastPitch/HiFiGAN usually output 22050Hz
            )
            
            # Send audio start event
            await self.write_event(AudioStart(rate=22050, width=2, channels=1).event())
            
            # Process audio chunks
            for response in responses:
                if response.audio:
                    # Send audio chunk
                    await self.write_event(
                        AudioChunk(
                            rate=22050,
                            width=2,
                            channels=1,
                            audio=response.audio
                        ).event()
                    )
            
            # Send audio stop event
            await self.write_event(AudioStop().event())
            _LOGGER.debug("Synthesis complete")
            
        except Exception:
            _LOGGER.exception("Error during synthesis")

    async def disconnect(self) -> None:
        self.running = False
        if self.transcription_thread:
            self.audio_queue.put(None) # Ensure thread unblocks
            self.transcription_thread.join(timeout=1.0)

def get_asr_languages(riva_uri: str) -> list[str]:
    """Get available ASR languages from Riva"""
    try:
        auth = riva.client.Auth(uri=riva_uri)
        asr_service = riva.client.ASRService(auth)
        config = asr_service.stub.GetRivaSpeechRecognitionConfig(rasr.RivaSpeechRecognitionConfigRequest())
        
        languages = set()
        # The config returns a list of models, each has parameters including language_code
        # But looking at the proto definition, it seems we might need to parse model_config
        # Actually, GetRivaSpeechRecognitionConfig returns a single config if it's a global config,
        # or we might need to list models via Triton.
        # However, typically Riva returns the default or active config.
        # Let's try to extract language_code from the config parameters if available.
        
        # A more robust way is to assume the deployed models dictate the languages.
        # Since we can't easily list all models via high-level API without Triton client,
        # we will try to infer from the config or fallback to defaults if empty.
        
        # NOTE: Riva's high level API doesn't have a simple "ListLanguages".
        # We will use a safe default if detection fails, but try to read from config.
        
        if config.model_config:
            for model_config in config.model_config:
                if hasattr(model_config, "parameters"):
                    if "language_code" in model_config.parameters:
                        languages.add(model_config.parameters["language_code"])
        
        return list(languages) if languages else ["en-US", "de-DE"]
    except Exception as e:
        _LOGGER.warning("Failed to get ASR languages: %s", e)
        return ["en-US", "de-DE"]

def get_tts_voices(riva_uri: str) -> dict[str, str]:
    """Get available TTS voices from Riva. Returns dict[language_code, voice_name]"""
    voices = {}
    try:
        auth = riva.client.Auth(uri=riva_uri)
        tts_service = riva.client.SpeechSynthesisService(auth)
        config = tts_service.stub.GetRivaSynthesisConfig(rtts.RivaSynthesisConfigRequest())
        
        # Extract voice info from config
        # The config might return the default model config.
        # To get ALL voices, we might need to iterate or use a different call.
        # But usually GetRivaSynthesisConfig returns the currently active model's config.
        
        voice_name = None
        language_code = None
        
        _LOGGER.debug("TTS Config received: %s", config)
        if config.model_config:
            _LOGGER.debug("Found %d models in config", len(config.model_config))
            for model_config in config.model_config:
                voice_name = None
                language_code = None
                if hasattr(model_config, "parameters"):
                    parameters = model_config.parameters
                    _LOGGER.debug("Checking model: %s, params keys: %s", model_config.model_name, list(parameters.keys()))
                    if "voice_name" in parameters:
                        voice_name = parameters["voice_name"]
                    if "language_code" in parameters:
                        language_code = parameters["language_code"]
                
                if voice_name and language_code:
                    voices[language_code] = voice_name
                    _LOGGER.debug("Found voice: %s for %s", voice_name, language_code)
                
        return voices
    except Exception as e:
        _LOGGER.warning("Failed to get TTS voices: %s", e)
        return {}

async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--riva-uri", required=True, help="Riva server URI (host:port)")
    parser.add_argument("--uri", default="tcp://0.0.0.0:10300", help="unix:// or tcp://")
    parser.add_argument("--debug", action="store_true", help="Log DEBUG messages")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO)

    # Wait for Riva to be ready
    max_retries = 30
    for i in range(max_retries):
        try:
            # Try to get ASR languages as a connectivity check
            asr_languages = get_asr_languages(args.riva_uri)
            tts_voices_map = get_tts_voices(args.riva_uri)
            
            if asr_languages or tts_voices_map:
                break
        except Exception:
            pass
            
        if i < max_retries - 1:
            _LOGGER.info("Waiting for Riva server at %s...", args.riva_uri)
            await asyncio.sleep(5)
    else:
        _LOGGER.warning("Riva server did not respond after retries. Capabilities might be missing.")
        asr_languages = ["en-US", "de-DE"] # Fallback
        tts_voices_map = {}

    _LOGGER.info("Discovered ASR languages: %s", asr_languages)
    _LOGGER.info("Discovered TTS voices: %s", tts_voices_map)

    # Build Wyoming Info
    asr_models = [
        AsrModel(
            name="Riva STT",
            description="Riva Generic",
            attribution=Attribution(
                name="NVIDIA",
                url="https://developer.nvidia.com/riva",
            ),
            installed=True,
            version="1.0",
            languages=asr_languages,
        )
    ]

    tts_voices = []
    for lang, voice in tts_voices_map.items():
        tts_voices.append(
            TtsVoice(
                name=voice,
                description=f"Riva {voice}",
                attribution=Attribution(
                    name="NVIDIA",
                    url="https://developer.nvidia.com/riva",
                ),
                installed=True,
                version="1.0",
                languages=[lang],
            )
        )

    # Info about this provider
    wyoming_info = Info(
        asr=[
            AsrProgram(
                name="NVIDIA Riva",
                description="Riva STT",
                attribution=Attribution(
                    name="NVIDIA",
                    url="https://developer.nvidia.com/riva",
                ),
                installed=True,
                version="1.0",
                models=asr_models,
            )
        ],
        tts=[
            TtsProgram(
                name="NVIDIA Riva",
                description="Riva TTS",
                attribution=Attribution(
                    name="NVIDIA",
                    url="https://developer.nvidia.com/riva",
                ),
                installed=True,
                version="1.0",
                voices=tts_voices,
            )
        ],
    )

    server = AsyncServer.from_uri(args.uri)
    _LOGGER.info("Ready")
    await server.run(
        partial(RivaEventHandler, args, wyoming_info, tts_voices_map)
    )

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
