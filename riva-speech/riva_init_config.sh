# Riva Speech Skills Configuration
# This file adapts the .env variables for use by riva_init.sh

# Language code
LANGUAGE_CODE="${MODEL_LANGUAGE:-en-US}"

# ASR
service_enabled_asr=${ENABLE_ASR:-true}
asr_language_code=("${LANGUAGE_CODE}")

# NLP
service_enabled_nlp=${ENABLE_NLP:-true}
nlp_language_code=("${LANGUAGE_CODE}")

# TTS
service_enabled_tts=${ENABLE_TTS:-true}
tts_language_code=("${LANGUAGE_CODE}")

# Note: riva_init.sh uses these variables to determine which models to download.
