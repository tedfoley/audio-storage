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

echo ">> Creating state dirs under ${STATE_DIR}"
mkdir -p "${STATE_DIR}" "${LOGDIR}" "${STATE_DIR}/prompts" "${STATE_DIR}/work" "${STATE_DIR}/archive"

echo ">> Creating venv and installing package"
python3 -m venv "${VENV}"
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
