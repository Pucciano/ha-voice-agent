# THIRD_PARTY_NOTICES

This project uses third-party software and model artifacts.

## Container images

| Component | Image | Digest / Tag | License |
|---|---|---|---|
| vLLM server | `vllm/vllm-openai` | `v0.19.0` | Apache-2.0 |
| Wyoming Faster-Whisper (local build) | `ha-voice-agent/wyoming-faster-whisper:local` | Built from `python:3.12-slim-bookworm` | See upstream dependencies |
| Wyoming Piper | `rhasspy/wyoming-piper` | `sha256:c874e4a04657ae3381332ee5d0c8c70a310dae6722892840f530ac0890b44eb3` | MIT (project-level) |
| Debug network tools | `nicolaka/netshoot` | `latest` | See upstream repository |

## Python dependencies (stt_faster_whisper image)

| Package | Version | License (upstream) |
|---|---|---|
| wyoming-faster-whisper | 3.1.0 | MIT |
| faster-whisper | transitive | MIT |
| ctranslate2 | transitive | MIT |

## Python dependencies (llm_proxy)

| Package | Version | License (upstream) |
|---|---|---|
| fastapi | 0.116.1 | MIT |
| httpx | 0.28.1 | BSD-3-Clause |
| orjson | 3.11.3 | Apache-2.0 / MIT |
| pydantic | 2.11.9 | MIT |
| python-dotenv | 1.1.1 | BSD-3-Clause |
| uvicorn | 0.35.0 | BSD-3-Clause |

## Python dependencies (ble_proxy)

| Package | Version | License (upstream) |
|---|---|---|
| aioesphomeapi | 46.6.0 | MIT |
| bleak | 3.0.2 | MIT |
| dbus-fast | 5.0.22 | MIT |
| noiseprotocol | 0.3.1 | MIT |
| protobuf | 7.36.2 | BSD-3-Clause |
| zeroconf | 0.151.5 | LGPL-2.1-or-later |
| cryptography | 50.0.2 | Apache-2.0 / BSD-3-Clause |
| chacha20poly1305-reuseable | 0.13.2 | Apache-2.0 |

The image also installs BlueZ (GPL-2.0-or-later) and dbus (AFL-2.1 /
GPL-2.0-or-later) from Debian bookworm. `scripts/ble_proxy_host.sh` builds
Realtek's `rtk_btusb` driver (GPL-2.0) from NVIDIA's L4T kernel sources and
installs the RTL8761BU firmware from linux-firmware (Realtek's
redistribution licence, `LICENCE.rtlwifi_firmware.txt`) on the host; neither
is part of this repository.

## Python dependencies (stt_bridge)

| Package | Version | License (upstream) |
|---|---|---|
| httpx | 0.28.1 | BSD-3-Clause |
| websockets | 17.2 | BSD-3-Clause |
| wyoming | 1.10.2 | MIT |

## Cloud services (Jetson, stage 1 of issue #18)

The Jetson's `llm-proxy` and `stt-bridge` call the Mistral AI API (chat
completions and audio transcriptions) with the operator's own key. Its use is
governed by Mistral AI's terms of service, not by this repository's license.

## Training dependencies

| Package | Version | License (upstream) |
|---|---|---|
| transformers | 4.56.1 | Apache-2.0 |
| peft | 0.17.1 | Apache-2.0 |
| datasets | 4.0.0 | Apache-2.0 |
| jsonschema | 4.25.1 | MIT |
| numpy | 2.3.2 | BSD-3-Clause |

## Device software (Deebot X1 OMNI local control)

| Component | Version | License (upstream) |
|---|---|---|
| Dropbear SSH (`dropbearmulti`) | 2026.94 | MIT-style (Matt Johnston); portions BSD/PD, see upstream `LICENSE` |

The static AArch64 `dropbearmulti` is built from the official Dropbear 2026.94
release tarball (SHA-256
`e098034a843699200c8c977a991fff73159735bf795d5f72ef672c41a6b1ae81`) in an
`alpine:3.23` `linux/arm64` container; see `scripts/x1_build_dropbear.sh` and
`docs/x1_omni_m2.md`. The binary is staged on the robot under `/data` and is not
part of this repository. Alpine Linux and its build toolchain (musl, gcc, make)
are distributed under their own upstream licenses.

## Models

Default runtime model targets:

- LLM: `Qwen/Qwen3-8B`
- STT: `Systran/faster-whisper-large-v3` (mounted at `models/stt/large-v3-ct2`)
- TTS voice: `en_US-lessac-medium`

Model licenses and usage terms are controlled by their upstream publishers.
Users are responsible for compliance with each model's terms.
