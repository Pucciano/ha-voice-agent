# ha-voice-agent

A fully local, GPU-accelerated voice agent stack for Home Assistant. Every
component runs on-premise without cloud dependencies, from wake-word detection
on the satellite hardware through speech recognition, language model inference,
tool execution, speech synthesis, and audio playback.

## Architecture

The voice pipeline spans two physical layers. Satellite devices handle wake-word
detection and far-field audio capture, then stream audio over the Wyoming
protocol to Home Assistant. The inference server receives the transcribed text,
runs it through the LLM with tool-calling support, and returns synthesized
speech to the target speaker.

```text
Satellite (ESP32S3 + ReSpeaker XVF3800)
  microWakeWord trigger -> Wyoming audio stream -> Home Assistant
                                                        |
                                                        v
                                        STT (faster-whisper, Wyoming)
                                                        |
                                                        v
                                        LLM (Qwen3-8B via vLLM)
                                                        |
                                                        v
                                        Tool execution (HA MCP)
                                                        |
                                                        v
                                        TTS (Piper, Wyoming)
                                                        |
                                                        v
                                        Audio output (Bluesound Pulse Flex)
```

The satellite listens continuously for the configured wake word using
microWakeWord running directly on the ESP32S3. Once triggered, the ReSpeaker
XVF3800 voice processor captures far-field audio with its multi-microphone
array, applies noise suppression and beamforming, and forwards the cleaned
audio stream to Home Assistant via the Wyoming protocol. From there, the
inference server takes over: faster-whisper transcribes the audio, vLLM
processes the text with optional tool calls against Home Assistant entities,
and Piper generates the spoken response. The final audio is played back through
a Bluesound Pulse Flex speaker using the BluOS Custom Integration API.

Until the inference server is in place, a Jetson Nano serves the speech
services. Its first pipeline recognises fixed sentences offline with
Speech-to-Phrase. The LLM pipeline runs in stage 1 against a cloud model
(Mistral) for the agent and for speech to text; Home Assistant reaches both
through the Jetson's `llm_proxy` and `stt_bridge`, so moving to a local model
later changes the Jetson's configuration, not Home Assistant
(`docs/llm_assistant.md`).

## Hardware stack

The inference server and training hardware are deliberately separated.
Inference runs on a single consumer GPU with a strict 24 GB VRAM budget,
while training happens on dedicated datacenter-class accelerators.

**Inference server:** NVIDIA RTX 3090 Ti with 24 GB VRAM, 128 GB system
memory. This machine hosts all Docker services (vLLM, faster-whisper, Piper,
llm_proxy) and serves as the runtime for day-to-day voice assistant operation.

**Training rig:** 2x NVIDIA A100 PCIe. Used exclusively for LoRA fine-tuning
and STT adaptation. Training data is captured on the inference server during
normal operation, transferred to the training machine, and the resulting
adapters are deployed back to the inference server.

**Satellites:** ReSpeaker with XVF3800 voice processor for far-field audio
capture, paired with an ESP32S3 running ESPHome. The ESP32S3 handles on-device
wake-word detection via microWakeWord and streams audio to Home Assistant over
the Wyoming protocol after trigger.

**Audio output:** Bluesound Pulse Flex, controlled through the BluOS Custom
Integration API via Home Assistant's media_player entity. Answers stream to
it over the network, or the satellite plays them through its 3.5 mm jack into
the speaker's analog input, which gives the XVF3800 an echo reference
(`docs/audio_output.md`).

## VRAM budget

The entire runtime stack must fit within the 24 GB available on the RTX 3090
Ti. The allocation below reflects Qwen3-8B served in FP16 with a 16384-token
context window and Whisper large-v3 running on the same GPU.

| Component | VRAM | Notes |
|---|---:|---|
| Qwen3-8B (FP16) | ~16 GB | 8B parameters at 2 bytes each |
| KV cache (16384 context) | ~2.5 GB | single sequence, prefix caching enabled |
| Whisper large-v3 (float16) | ~3 GB | CTranslate2 runtime on GPU |
| Piper TTS | ~0 GB | runs on CPU by default |
| CUDA overhead | ~1-2 GB | driver context and runtime buffers |

The `gpu_memory_utilization` is set to 0.88 in production and 0.90 in
development to leave sufficient headroom for the STT model and system overhead.

## Repository layout

```text
compose/
  prod/docker-compose.yml          production stack (vLLM, STT, TTS)
  dev/docker-compose.yml           development stack (adds llm_proxy)
  dev/docker-compose.override.yml  debug capture and packet inspection
  dev/vllm.config.yaml             vLLM engine configuration for dev
  jetson/                          Jetson Nano speech server (Speech-to-Phrase, Piper, capture relay, wake word recorder)
  ble_proxy/                       Bluetooth proxy for Home Assistant (Jetson or Raspberry Pi)
config/homeassistant/              Home Assistant automations, dashboards, helpers and the bedroom alarm
esphome/                           satellite firmware: device files, packages and local components
services/
  ble_proxy/                       ESPHome-compatible Bluetooth proxy on BlueZ, Noise encrypted
  llm_proxy/                       FastAPI proxy with tool-call repair
  stt_bridge/                      Wyoming speech to text through a cloud transcription API
  stt_capture/                     Wyoming relay that stores voice requests for STT training
  wake_word_recorder/              stores wake word training takes streamed by the satellites
  stt_faster_whisper/              custom Whisper container build
scripts/                           model download, health checks, smoke tests, wall display deploy
training/
  eval/                            evaluation scripts (validity, latency, compliance)
  llm/                             LoRA fine-tuning and dataset preparation
  stt/                             STT dataset preparation and evaluation
  wake_word/                       "Hey AIVI" wake word training (microWakeWord)
docs/                              setup guides and pipeline documentation
dev/
  models/{llm,tts}                 local model storage for development
  cache/{hf,vllm}                  HuggingFace and vLLM cache directories
  logs/                            service logs
  datasets/{llm,stt,meta}          captured training data
models/
  stt/large-v3-ct2                 Whisper CTranslate2 model
```

## Quick start

### Prerequisites

The inference server needs Docker with the Compose plugin and the NVIDIA
Container Toolkit for GPU passthrough. Python 3.12 or newer is required for
the training and evaluation scripts. Verify that the GPU is accessible inside
containers before proceeding:

```bash
scripts/check_gpu_docker.sh
```

### Download models

The stack operates offline-first, so all model weights must be downloaded
before the first start. Each script places files in the expected directory
structure automatically.

```bash
scripts/download_llm.sh                                  # Qwen3-8B by default
scripts/download_stt.sh Systran/faster-whisper-large-v3   # CTranslate2 format
scripts/download_tts.sh en_US-lessac-medium               # Piper ONNX voice
```

### Start the development stack

The development stack includes the llm_proxy service, which sits between Home
Assistant and vLLM to validate tool-call JSON, attempt one-shot repair on
malformed responses, and capture every interaction as JSONL for later training.

```bash
docker compose -f compose/dev/docker-compose.yml up -d
```

For additional debug logging and network packet capture on the STT channel:

```bash
docker compose \
  -f compose/dev/docker-compose.yml \
  -f compose/dev/docker-compose.override.yml \
  up -d
```

### Start the production stack

Production runs without the proxy layer. Home Assistant connects directly to
vLLM, and logging is kept to a minimum.

```bash
docker compose -f compose/prod/docker-compose.yml up -d
```

### Verify the stack

```bash
scripts/healthcheck_stack.sh
scripts/smoke_test_llm_proxy.sh   # dev stack only
```

## Service ports

| Service | Port | Protocol |
|---|---:|---|
| vLLM (OpenAI-compatible API) | 10100 | HTTP |
| Wyoming Faster-Whisper (STT) | 10300 | Wyoming/TCP |
| Wyoming Piper (TTS) | 10200 | Wyoming/TCP |
| llm_proxy (dev only) | 18001 | HTTP |

On the Jetson Nano (`compose/jetson`), port 10300 serves Speech-to-Phrase,
10310 the cloud speech-to-text bridge, 10200 Piper and 18001 the
`llm_proxy` in front of the cloud model. The Bluetooth proxy
(`compose/ble_proxy`) serves the ESPHome native API on 6053.

## llm_proxy

The proxy service in `services/llm_proxy` is the central piece of the
development workflow. It exposes the same OpenAI-compatible endpoints as vLLM
(`/health`, `/v1/models`, `/v1/chat/completions`) while adding tool-call JSON
validation with a single retry repair mechanism. Every request-response pair is
written to JSONL files under `dev/datasets/llm/`, capturing timestamps,
latency, token counts, tool-call validity, and whether a repair attempt was
needed. Only reviewed requests are eligible for LoRA training.

The upstream is any OpenAI-compatible server. On the Jetson the proxy maps a
fixed model alias to a cloud model, keeps the provider key, requires a client
key, drops parameters the provider refuses, enforces a daily request limit
and captures to the USB drive (`docs/jetson_setup.md`, section 11).

## Training

Training runs on dedicated A100 hardware, not on the inference server. The
workflow starts with data captured by the llm_proxy during normal voice
assistant operation, which is then prepared into the SFT format and used for
LoRA fine-tuning. Detailed instructions are in `docs/training_pipeline.md`.

```bash
python training/llm/prepare_dataset.py \
  --input-dir dev/datasets/llm \
  --approved-ids dev/datasets/meta/approved_llm.txt \
  --output dev/datasets/meta/llm_sft.jsonl

python training/llm/train_lora.py \
  --dataset dev/datasets/meta/llm_sft.jsonl \
  --output-dir dev/models/llm/adapters/qwen_tooling \
  --config training/llm/lora_config.json \
  --dry-run
```

Evaluation scripts measure tool-call validity rates, two-step device control
compliance, and inference latency:

```bash
python training/eval/eval_tool_call_validity.py --dataset dev/datasets/llm
python training/eval/eval_two_step_compliance.py --dataset dev/datasets/llm
python training/eval/eval_latency_tokens.py --dataset dev/datasets/llm
```

The custom wake word "Hey AIVI" is trained separately, locally on Apple
Silicon with microWakeWord, from synthetic samples and recordings made
through the satellite. Takes are started in Home Assistant and stored on the
Jetson. The `ww-*` Makefile targets run the steps, and
`docs/wake_word_training.md` is the runbook.

## Documentation

Further setup and operational guides live in the `docs/` directory:

- `docs/home_assistant_setup.md` covers Wyoming integration, LLM endpoint
  configuration, and system prompt guidance.
- `docs/mcp_assist_setup.md` explains tool-calling with MCP clients through
  the llm_proxy.
- `docs/training_pipeline.md` details dataset schemas, the capture-to-training
  workflow, and evaluation metrics.
- `docs/wake_word_training.md` trains the custom "Hey AIVI" wake word with
  microWakeWord, from synthetic samples and household recordings.
- `docs/satellite_flashing.md` is the per-room runbook for flashing a
  satellite board (XVF3800 firmware, ESP32, verification), routing its
  answers, the echo canceller self test, and voice timers.
- `docs/jetson_setup.md` sets up the Jetson Nano speech server
  (Speech-to-Phrase and Piper over Wyoming) for the first test phase, the
  capture of voice requests for STT training, the wake word recorder, the
  LLM proxy and the cloud speech-to-text bridge.
- `docs/ble_proxy.md` covers the Bluetooth proxy on the Jetson (or a
  Raspberry Pi): the dongle's driver, the container, the key and the Home
  Assistant setup for the TV mount and presence.
- `docs/llm_assistant.md` covers the LLM pipeline for free speech: the
  cloud stage behind the Jetson, the Home Assistant setup, the model
  comparison and the measured latency.
- `docs/wall_display.md` covers the wall displays in the living room and
  the bedroom: shared design, layout, device settings, Home Assistant
  prerequisites and the deploy script.
- `docs/bedroom_sunrise_alarm.md` covers the sunrise alarm on the bedroom's
  WLED bed light: behaviour, helpers, scene, script, automation and the WLED
  reset preset.
- `docs/smart_meter.md` covers the smart meter reader on the electricity
  meter: unlocking the meter, the SML script, MQTT, the Tasmota
  integration, the energy dashboard and the data check automation.
- `docs/window_alert.md` covers the window alert: the announcement on the
  satellites when a window is open while it is colder outside, the push
  notification when the last person leaves, and the heating switched off
  while a window is open.
- `docs/bathroom_heating.md` covers the bathroom thermostat: the comfort and
  standby schedule, the room sensor and the valve settings.
- `docs/microphone_levels.md` reads the microphone level history of a
  satellite: noise floor, the rhythm of the room, clipping, and what the
  level says about a single wake word detection.
- `docs/x1_omni_root.md` is the Milestone 1 runbook for rooting the Ecovacs
  Deebot X1 OMNI robot vacuum over its 3.3 V UART console (STLINK-V3SET) and
  making verified firmware backups, as the basis for a cloud-free Valetudo and
  Home Assistant integration. It reads and backs up only; it never flashes.
- `docs/x1_omni_firmware.md` fetches and verifies the vendor's stock OTA
  firmware packages for the X1 OMNI (kept outside the repository) as the
  reference for building our own Valetudo image, records the OTA API update
  path, and documents the decrypted container format and the on-device flash
  flow.
- `docs/x1_omni_m2.md` (M2.5) builds a flashable OTA that bakes Dropbear SSH
  into the RootFS, repacked into the vendor container so the stock updater
  installs it (local HTTP OTA server → recovery). Flashed on the unit; Dropbear
  auto-starts at boot.
- `docs/x1_omni_valetudo.md` (M3) is the plan for running Valetudo on the X1:
  the local control surface (`medusa`/`mdsctl`/ROS), the cloud stack to
  displace, and the image-overlay deployment model reusing the M2.5 pipeline.

## Makefile helpers

```bash
make dev-up           # start development stack
make dev-up-debug     # start with debug capture overlay
make dev-down         # stop development stack
make prod-up          # start production stack
make prod-down        # stop production stack
make test             # run compileall and basic checks
make aec-tuning-test  # echo canceller self test engine against a simulated room
make llm-proxy-test   # llm_proxy against a fake upstream
make stt-bridge-test  # speech-to-text bridge against a fake API and Home Assistant
make ble-proxy-test   # Bluetooth proxy against a fake adapter, through aioesphomeapi
make wall-display-check   # validate the wall display dashboards offline
make wall-display-deploy HA_ENV=<env-file>   # save changed wall displays (with backup)
make sat-xvf3800      # one-time XVF3800 I2S firmware flash over USB DFU
make sat-chip DEVICE=/dev/cu.usbmodemXXXX           # identify the ESP32
make sat-flash SAT=living-room DEVICE=<port-or-ip>   # build and flash
make sat-logs SAT=living-room DEVICE=<port-or-ip>    # follow the log
make sat-levels DAYS=7 HA_ENV=<env-file>   # microphone level history of a satellite
make ww-setup         # wake word: pinned tools, generators and datasets
make ww-preview       # a few checked samples per pronunciation and voice
make ww-samples       # synthetic wake word and confusable samples
make ww-pull JETSON=<jetson-ip>   # fetch the takes recorded through Home Assistant
make ww-record HOST=<satellite-ip> SPEAKER=<name>   # record through the satellite without the Jetson
make ww-import        # cut the recordings into clips
make ww-features      # augmented spectrograms for training
make ww-train         # train the quantized streaming model
make ww-evaluate      # recall, false accepts and suggested cutoffs
make x1-console DEVICE=/dev/cu.usbmodemXXXX   # open the X1 OMNI UART console
make x1-login         # interactive root login over the X1 OMNI UART
make x1-backup ROBOT=<ip> ROLE=rootfs DEV=/dev/ubi0_0 EXPECT_MD5=<hash> EXPECT_SIZE=<bytes>
make x1-firmware      # fetch and verify the X1 OMNI stock OTA firmware (outside the repo)
make x1-firmware-verify   # offline re-hash of the local X1 OMNI firmware packages
make x1-firmware-inspect FILE=<pkg.bin>   # list the OTA container's sections
make x1-firmware-decrypt FILE=<pkg.bin> [OUT=<dir>]   # decrypt the OTA sections (manifest, rootfs, …)
make x1-firmware-pack FILE=<stock.bin> OUT=<out.bin> REPLACE=<name>=<plaintext> [SET=<key>=<val>]   # repack the OTA container
make x1-image FILE=<stock.bin>   # build a flashable OTA with Dropbear baked into the RootFS (offline; no device write)
make x1-stage-ota [FILE=<pkg.bin>]   # transfer a built OTA to /data/fw.bin over SSH (transfer only; flashing is gated)
make x1-ota-server [FILE=<pkg.bin>] [ARGS="--port 8443 --host <ip>"]   # serve a built OTA like the vendor server (recovery downloads to /tmp)
make x1-test          # X1 OMNI tooling tests
```

## Branch workflow

All development happens on topic branches created from `dev`. The `dev` branch
serves as the integration branch and is treated as protected. Feature work uses
`feat/*` prefixes, bug fixes use `fix/*`, and housekeeping uses `chore/*`.
Changes are merged back into `dev` through pull requests.

## Licensing

The project is released under the Apache-2.0 license. Third-party component
licenses and pinned versions are documented in `THIRD_PARTY_NOTICES.md`.
