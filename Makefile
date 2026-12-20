.PHONY: dev-up dev-up-debug dev-down prod-up prod-down lint format test eval \
	stt-capture-test wake-word-recorder-test aec-tuning-test \
	llm-proxy-test stt-bridge-test ble-proxy-test \
	wall-display-check wall-display-diff wall-display-deploy wall-display-test \
	sat-config sat-compile sat-flash sat-diag sat-logs sat-chip sat-xvf3800 \
	sat-levels \
	ww-setup ww-preview ww-samples ww-record ww-record-negative ww-pull \
	ww-import ww-scan ww-review ww-features ww-train ww-evaluate \
	x1-console x1-login x1-backup x1-ssh x1-push x1-firmware \
	x1-firmware-verify x1-firmware-inspect x1-firmware-decrypt \
	x1-firmware-pack x1-image x1-stage-ota x1-ota-server \
	x1-ota-window-check x1-ota-window-load x1-ota-window-unload \
	x1-capture-window-check x1-capture-window-load x1-capture-window-unload \
	x1-capture-window-status x1-test

ESPHOME_VERSION := 2026.9.0
ESPHOME := uvx --from esphome==$(ESPHOME_VERSION) esphome
SAT ?= living-room
SAT_CONFIG := esphome/aivi-sat-$(SAT).yaml
# Diagnostic build of the same device (docs/satellite_flashing.md).
SAT_DIAG_CONFIG := esphome/aivi-sat-$(SAT)-diagnostics.yaml
# DEVICE=/dev/cu.usbmodemXXXX for USB, an IP address or OTA for network.
SAT_DEVICE = $(if $(DEVICE),--device $(DEVICE))

# Wake word training, see docs/wake_word_training.md. HOST is the
# satellite's IP address, RUN a training run name (default: new or latest),
# JETSON the Jetson's IP address.
WW := uv run --project training/wake_word python training/wake_word
TAKES ?= 1
WW_TAKES_REMOTE := /mnt/aivi-capture/drive/aivi-wake-word/recordings/
WW_STT_REMOTE := /mnt/aivi-capture/drive/aivi-stt/

# Wall display dashboards, see docs/wall_display.md. HA_ENV is a file with
# HA_URL and HA_TOKEN; YES=1 saves without asking.
HA_ENV ?= .env
WALL_DISPLAY := uv run --no-project --python 3.12 --with pyyaml==6.0.3 \
	--with websockets==16.0 python scripts/wall_display_deploy.py
WALL_DISPLAY_HA = $(if $(wildcard $(HA_ENV)),--env-file $(HA_ENV)) $(if $(YES),--yes)

# Microphone level history of a satellite, see docs/microphone_levels.md.
SAT_LEVELS := uv run --no-project --python 3.12 --with websockets==16.0 \
	python scripts/satellite_levels.py

dev-up:
	docker compose -f compose/dev/docker-compose.yml up -d

dev-up-debug:
	docker compose -f compose/dev/docker-compose.yml -f compose/dev/docker-compose.override.yml up -d

dev-down:
	docker compose -f compose/dev/docker-compose.yml down

prod-up:
	docker compose -f compose/prod/docker-compose.yml up -d

prod-down:
	docker compose -f compose/prod/docker-compose.yml down

lint:
	pylint --rcfile=.pylintrc services/ble_proxy/app services/llm_proxy/app services/stt_bridge/app services/stt_capture/app services/wake_word_recorder/app training/eval training/llm training/stt training/wake_word scripts/*.py

format:
	black --line-length 80 services/ble_proxy/app services/llm_proxy/app services/stt_bridge/app services/stt_capture/app services/wake_word_recorder/app tests/ble_proxy tests/llm_proxy tests/stt_bridge tests/stt_capture tests/wake_word_recorder tests/wall_display training/eval training/llm training/stt training/wake_word scripts/*.py

test:
	python -m compileall -q -x '/\.venv/' services/ble_proxy/app services/llm_proxy/app services/stt_bridge/app services/stt_capture/app services/wake_word_recorder/app training/eval training/llm training/stt training/wake_word scripts

# Request capture relay (services/stt_capture); standard library only, so
# pytest is the only extra.
stt-capture-test:
	uvx --python 3.12 --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/stt_capture

# Wake word recorder (services/wake_word_recorder); a pytest session of its
# own, because both services name their package `app`.
wake-word-recorder-test:
	uvx --python 3.12 --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/wake_word_recorder

# LLM proxy (services/llm_proxy) against a fake upstream; with the service's
# own pinned requirements.
llm-proxy-test:
	uvx --python 3.12 --with-requirements services/llm_proxy/requirements.txt --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/llm_proxy

# Speech-to-text bridge (services/stt_bridge) against a fake transcription
# API and a fake Home Assistant websocket.
stt-bridge-test:
	uvx --python 3.12 --with-requirements services/stt_bridge/requirements.txt --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/stt_bridge

# Bluetooth proxy (services/ble_proxy) against a fake adapter, through the
# aioesphomeapi client Home Assistant uses; with the service's own pins.
ble-proxy-test:
	uvx --python 3.12 --with-requirements services/ble_proxy/requirements.txt --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/ble_proxy

# Echo canceller self test engine (esphome/components/aec_tuning) against a
# simulated room; needs a host C++ compiler.
aec-tuning-test:
	uvx --python 3.12 --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/aec_tuning

# Wall display dashboards: check validates the repository files offline,
# diff compares them with Home Assistant, deploy saves the changed ones after
# a backup of every wall display.
wall-display-check:
	$(WALL_DISPLAY) check

wall-display-diff:
	$(WALL_DISPLAY) diff $(WALL_DISPLAY_HA)

wall-display-deploy:
	$(WALL_DISPLAY) deploy $(WALL_DISPLAY_HA)

wall-display-test:
	uvx --python 3.12 --with pyyaml==6.0.3 --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/wall_display

eval:
	python training/eval/eval_tool_call_validity.py --dataset dev/datasets/llm

# Microphone levels of a satellite from Home Assistant (docs/microphone_levels.md).
# DAYS=<n> changes the window, AROUND=<timestamp> adds five minute levels.
sat-levels:
	$(SAT_LEVELS) $(if $(DAYS),--days $(DAYS)) $(if $(AROUND),--around $(AROUND)) \
		$(if $(wildcard $(HA_ENV)),--env-file $(HA_ENV))

sat-config:
	$(ESPHOME) config $(SAT_CONFIG)

sat-compile:
	$(ESPHOME) compile $(SAT_CONFIG)

sat-flash:
	$(ESPHOME) run $(SAT_CONFIG) $(SAT_DEVICE)

sat-diag:
	$(ESPHOME) run $(SAT_DIAG_CONFIG) $(SAT_DEVICE)

sat-logs:
	$(ESPHOME) logs $(SAT_CONFIG) $(SAT_DEVICE)

sat-chip:
	uvx --from esphome==$(ESPHOME_VERSION) python -m esptool --port $(DEVICE) flash-id

sat-xvf3800:
	scripts/flash_xvf3800.sh

ww-setup:
	$(WW)/download.py

ww-preview:
	$(WW)/generate_samples.py --preview

ww-samples:
	$(WW)/generate_samples.py

ww-record:
	$(WW)/record_satellite.py --host $(HOST) --speaker $(SPEAKER) --takes $(TAKES) \
		$(if $(DURATION),--seconds $(DURATION))

ww-record-negative:
	$(WW)/record_satellite.py --host $(HOST) --negative --takes $(TAKES) \
		$(if $(DURATION),--seconds $(DURATION))

# Takes recorded through Home Assistant, from the Jetson's capture drive.
# MOVE=1 deletes them on the drive once they are copied.
ww-pull:
	$(if $(JETSON),,$(error Set JETSON=<jetson-ip>))
	rsync -av --ignore-existing --exclude '*.part' \
		$(if $(MOVE),--remove-source-files) \
		aivi@$(JETSON):$(WW_TAKES_REMOTE) dev/datasets/wake_word/recordings/
	# Only the metadata of the STT captures: the review page shows what was
	# understood after a detection. MOVE does not apply to them.
	rsync -am --ignore-existing --include '*/' --include 'metadata.json' \
		--exclude '*' aivi@$(JETSON):$(WW_STT_REMOTE) dev/datasets/wake_word/stt/

ww-import:
	$(WW)/import_recordings.py

# Search everyday takes for wake words the satellite missed; SINCE=YYYY-MM-DD.
ww-scan:
	$(WW)/scan_negatives.py $(if $(SINCE),--since $(SINCE))

# Rate every wake word window by ear on a local page; Ctrl-C ends it.
ww-review:
	$(WW)/review.py

ww-features:
	$(WW)/build_features.py

ww-train:
	$(WW)/train.py $(if $(RUN),--run $(RUN))

ww-evaluate:
	$(WW)/evaluate.py $(if $(RUN),--run $(RUN))

# Deebot X1 OMNI rooting, see docs/x1_omni_root.md. DEVICE overrides the
# auto-detected STLINK Virtual COM Port; ROBOT is the vacuum's IP on the
# isolated LAN. x1-login reads the root password from X1_ROOT_PASSWORD in
# the environment or X1_ENV (a 0600 file outside the repo, next to ha.env),
# never the command line. Milestone 1 reads and backs up only; never flashes.
X1_ENV ?= $(HOME)/.config/aivi/x1.env
X1_LOGIN := uv run --no-project --python 3.12 --with pyserial==3.5 \
	python scripts/x1_uart_login.py

x1-console:
	scripts/x1_uart_console.sh $(if $(DEVICE),--port $(DEVICE)) $(if $(LOG),--log)

x1-login:
	$(X1_LOGIN) $(if $(DEVICE),--port $(DEVICE)) \
		$(if $(wildcard $(X1_ENV)),--env-file $(X1_ENV))

x1-backup:
	$(if $(ROBOT),,$(error Set ROBOT=<ip>))
	$(if $(ROLE),,$(error Set ROLE=<rootfs|sysinfo|bootloader|uboot|test>))
	scripts/x1_backup_recv.sh --robot $(ROBOT) --role $(ROLE) \
		$(if $(DEV),--dev $(DEV)) \
		$(if $(EXPECT_MD5),--expect-md5 $(EXPECT_MD5)) \
		$(if $(EXPECT_SIZE),--expect-size $(EXPECT_SIZE)) \
		$(if $(PORT),--port $(PORT)) \
		$(if $(OUT_DIR),--out-dir $(OUT_DIR))

# Milestone 2 (docs/x1_omni_m2.md): work over the already-working key-only SSH.
# SSH parameters resolve via scripts/x1_ssh_env.sh (X1_SSH_HOST/PORT/USER/KEY
# from the environment, then X1_ENV, then defaults); x1-push also accepts
# HOST/PORT overrides. These do not flash or write the RootFS.
x1-ssh:
	scripts/x1_ssh.sh $(CMD)

x1-push:
	$(if $(DEST),,$(error Set DEST=/data/<path>))
	$(if $(LOCAL),,$(error Set LOCAL=<file>))
	scripts/x1_push.sh --dest $(DEST) --local $(LOCAL) \
		$(if $(MODE),--mode $(MODE)) \
		$(if $(HOST),--host $(HOST)) \
		$(if $(PORT),--port $(PORT))

# Stock OTA firmware packages (docs/x1_omni_firmware.md): vendor files stay
# outside the repo in X1_FIRMWARE_DIR; no robot and no device identifiers.
X1_FIRMWARE_DIR ?= $(HOME)/x1-omni-backup/ota/x1-omni-firmware

x1-firmware:
	python3 -I scripts/x1_firmware_fetch.py --output $(X1_FIRMWARE_DIR) $(ARGS)

x1-firmware-verify:
	python3 -I scripts/x1_firmware_fetch.py --output $(X1_FIRMWARE_DIR) --verify

x1-firmware-inspect:
	$(if $(FILE),,$(error Set FILE=<package.bin>))
	python3 -I scripts/x1_firmware_inspect.py $(FILE)

x1-firmware-decrypt:
	$(if $(FILE),,$(error Set FILE=<package.bin>))
	python3 -I scripts/x1_firmware_decrypt.py $(if $(OUT),-o $(OUT),--list) $(FILE)

# Repack a stock package, replacing sections (plaintext) and/or manifest fields.
#   make x1-firmware-pack FILE=<stock.bin> OUT=<out.bin> \
#       REPLACE=normal_fs=<plaintext> SET=release_date=<date>
x1-firmware-pack:
	$(if $(FILE),,$(error Set FILE=<stock.bin>))
	$(if $(OUT),,$(error Set OUT=<out.bin>))
	python3 -I scripts/x1_firmware_pack.py $(FILE) -o $(OUT) \
		$(if $(REPLACE),--replace $(REPLACE)) $(if $(SET),--set $(SET))

# Build a flashable OTA that bakes Dropbear SSH into the RootFS (offline; no
# device write - flashing stays behind the M2.5 gate). Needs docker + openssl.
X1_DROPBEAR ?= $(HOME)/x1-omni-tools/dropbear/dropbearmulti
X1_AUTH_KEYS ?= $(HOME)/x1-omni-tools/dropbear/authorized_keys
X1_IMAGE_OUT ?= $(HOME)/x1-omni-tools/m2.5
x1-image:
	$(if $(FILE),,$(error Set FILE=<stock-package.bin>))
	python3 -I scripts/x1_build_image.py $(FILE) \
		--dropbear $(X1_DROPBEAR) --authorized-keys $(X1_AUTH_KEYS) \
		--out $(X1_IMAGE_OUT) $(ARGS)

# Transfer a built package to /data/fw.bin on the robot over SSH (transfer only;
# flashing is the M2.5b gate). FILE defaults to the newest built image.
x1-stage-ota:
	scripts/x1_stage_ota.sh $(FILE) $(ARGS)

# Serve a built package to the robot like the Ecovacs OTA server (the full image
# is too big for /data, so recovery downloads it to /tmp). Needs the robot to be
# able to reach the Mac (an isolation exception) and DNS/hosts pointing
# portal-ww.ecouser.net at the server. Serves only; flashing is the M2.5b gate.
# Binding :443 needs sudo; use ARGS="--port 8443" for an unprivileged test port.
x1-ota-server:
	python3 -I scripts/x1_ota_server.py $(if $(FILE),--package $(FILE)) $(ARGS)

# Temporary, narrow isolation exception so the robot can reach the OTA server
# (robot -> Mac bridge, OTA port only). load/unload need sudo; set X1_SSH_HOST
# and optionally X1_OTA_PORT. Remove it with x1-ota-window-unload after flashing.
x1-ota-window-check:
	scripts/x1_ota_window.sh check
x1-ota-window-load:
	scripts/x1_ota_window.sh load
x1-ota-window-unload:
	scripts/x1_ota_window.sh unload

# Capture window: a wider, still narrow isolation exception that lets the robot
# reach a local capture/replica server on the Mac for the cloud protocol work
# (onboarding + MQTT/XMPP) on a fixed port set. load/unload need sudo; set
# X1_SSH_HOST. Remove it with x1-capture-window-unload after capturing.
x1-capture-window-check:
	scripts/x1_capture_window.sh check
x1-capture-window-status:
	scripts/x1_capture_window.sh status
x1-capture-window-load:
	scripts/x1_capture_window.sh load
x1-capture-window-unload:
	scripts/x1_capture_window.sh unload

x1-test:
	uvx --python 3.12 --from pytest==8.3.5 pytest -q -p no:cacheprovider tests/x1
