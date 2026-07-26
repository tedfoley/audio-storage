#!/usr/bin/env bash
# Install the Voice Memos → Obsidian pipeline as a launchd LaunchAgent.
#
# Sets up ~/VoicePipeline, a venv, config + prompt, and loads the launchd job.
# Run from the project root: ./install.sh
#
# IMPORTANT — manual step required (see README §Full Disk Access):
#   The Python interpreter must be granted Full Disk Access in
#   System Settings → Privacy & Security, or reads of the Voice Memos Group
#   Container will fail with EPERM.

set -euo pipefail

PROJECT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STATE_DIR="${HOME}/VoicePipeline"
CONFIG="${STATE_DIR}/config.toml"
LOGDIR="${STATE_DIR}/logs"
VENV="${STATE_DIR}/venv"
PLIST_LABEL="com.tedfoley.voicepipeline"
PLIST_DEST="${HOME}/Library/LaunchAgents/${PLIST_LABEL}.plist"

echo ">> Selecting a Python interpreter (>= 3.11 required)"
# Apple's system python3 is often 3.9, which is too old. Pick the first
# candidate that satisfies >=3.11. Override with PYTHON=/path/to/python.
pick_python() {
    local c
    for c in "${PYTHON:-}" python3.13 python3.12 python3.11 python3; do
        [[ -z "${c}" ]] && continue
        command -v "${c}" >/dev/null 2>&1 || continue
        if "${c}" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
            echo "${c}"
            return 0
        fi
    done
    return 1
}

if ! PY_BIN="$(pick_python)"; then
    echo "ERROR: no Python >= 3.11 found on PATH." >&2
    echo "       Install one, e.g.:  brew install python@3.12" >&2
    echo "       or re-run with:      PYTHON=/path/to/python3.12 ./install.sh" >&2
    exit 1
fi
echo "   using ${PY_BIN} ($("${PY_BIN}" -V 2>&1))"

echo ">> Creating state dirs under ${STATE_DIR}"
mkdir -p "${STATE_DIR}" "${LOGDIR}" "${STATE_DIR}/prompts" "${STATE_DIR}/work" "${STATE_DIR}/archive"

echo ">> Creating venv and installing package"
"${PY_BIN}" -m venv "${VENV}"
"${VENV}/bin/pip" install --quiet --upgrade pip
"${VENV}/bin/pip" install --quiet "${PROJECT}"
PYTHON="${VENV}/bin/python"

if [[ ! -f "${CONFIG}" ]]; then
    echo ">> Installing default config to ${CONFIG} (edit vault_path!)"
    cp "${PROJECT}/config.example.toml" "${CONFIG}"
else
    echo ">> Keeping existing config ${CONFIG}"
fi

echo ">> Installing structuring prompt"
cp "${PROJECT}/prompts/structure.md" "${STATE_DIR}/prompts/structure.md"

echo ">> Checking dependencies"
command -v ffmpeg  >/dev/null || echo "   WARNING: ffmpeg not found (brew install ffmpeg)"
command -v ffprobe >/dev/null || echo "   WARNING: ffprobe not found (brew install ffmpeg)"

echo ">> Rendering launchd plist -> ${PLIST_DEST}"
mkdir -p "${HOME}/Library/LaunchAgents"
sed -e "s|__PYTHON__|${PYTHON}|g" \
    -e "s|__PROJECT__|${PROJECT}|g" \
    -e "s|__CONFIG__|${CONFIG}|g" \
    -e "s|__LOGDIR__|${LOGDIR}|g" \
    "${PROJECT}/com.tedfoley.voicepipeline.plist.template" > "${PLIST_DEST}"

echo ">> Loading launchd job"
launchctl unload "${PLIST_DEST}" 2>/dev/null || true
launchctl load "${PLIST_DEST}"

cat <<EOF

Done. The job runs every 5 minutes (StartInterval=300) and at load.

NEXT STEPS (manual):
  1. Edit ${CONFIG} — set vault_path and vocab_prompt.
  2. Store secrets in Keychain:
       security add-generic-password -s openai-api-key    -a "\$USER" -w
       security add-generic-password -s anthropic-api-key -a "\$USER" -w
     (or export OPENAI_API_KEY / ANTHROPIC_API_KEY in the launchd environment)
  3. Grant Full Disk Access to:
       ${PYTHON}
     in System Settings → Privacy & Security → Full Disk Access.
  4. Watch it work:
       tail -f ${LOGDIR}/pipeline.log
       ${PYTHON} -m voicepipeline --config ${CONFIG} status

To uninstall:  launchctl unload ${PLIST_DEST} && rm ${PLIST_DEST}
EOF
