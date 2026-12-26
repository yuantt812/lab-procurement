#!/bin/bash
# Dedicated Apple Silicon lab VM. No Mac home directory mounts or global Docker install.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
RF="$PWD/var/ragflow"
PY="$PWD/.venv/bin/python"
export LIMA_HOME="$RF/lm" LIMA_CACHE_HOME="$RF/cache"
export PATH="$RF/lima/bin:/opt/homebrew/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
rfctl() { "$RF/lima/bin/limactl" "$@"; }
guest() { rfctl shell --workdir /tmp rf -- sudo "$@"; }
compose() {
  guest docker compose --project-directory /opt/lab-ragflow \
    --env-file /opt/lab-ragflow/.env -f /opt/lab-ragflow/compose.yaml "$@"
}
apply_config() {
  guest install -d -m 700 /opt/lab-ragflow
  guest install -m 600 /dev/stdin /opt/lab-ragflow/.env < "$RF/compose.env"
  guest install -m 600 /dev/stdin /opt/lab-ragflow/compose.yaml < deployment/ragflow/compose.yaml
  compose up -d
  for ((i=0; i<90; i++)); do
    if curl --noproxy '*' -fs --max-time 4 http://127.0.0.1:19380/api/v1/system/healthz >/dev/null; then
      return
    fi
    sleep 2
  done
  compose ps
  echo 'RAGFlow 未在预期时间内就绪。' >&2
  exit 1
}
fetch_checked() {
  local url="$1" file="$2" sha="$3"
  if [[ ! -e "$file" ]]; then
    curl -fL --retry 3 "$url" -o "$file.part"
    printf '%s  %s\n' "$sha" "$file.part" | shasum -a 256 -c -
    mv "$file.part" "$file"
  else
    printf '%s  %s\n' "$sha" "$file" | shasum -a 256 -c -
  fi
}
if [[ $# != 1 ]]; then echo "用法  bash deployment/ragflow/macos.sh install | status | stop | start" >&2; exit 2; fi
case "$1" in
  stop) rfctl stop rf; exit ;;
  status)
    rfctl list rf
    if [[ "$(rfctl list --format '{{.Status}}' rf)" == Running ]]; then
      compose ps
      "$PY" deployment/ragflow/setup.py check
    fi
    exit ;;
  start)
    if [[ "$(rfctl list --format '{{.Status}}' rf)" != Running ]]; then rfctl start -y rf; fi
    "$PY" -c 'from lab.launch import WORK, start_embedding; start_embedding(WORK / "services")'
    apply_config
    "$PY" deployment/ragflow/setup.py check
    exit ;;
  install) ;;
  *) echo '用法  bash deployment/ragflow/macos.sh install | status | stop | start' >&2; exit 2 ;;
esac
[[ "$(uname -sm)" == "Darwin arm64" && -x "$PY" ]] || { echo '需 Apple Silicon 和已安装依赖的 .venv。'; exit 1; }
command -v llama-server >/dev/null || { echo '请先安装 llama.cpp。'; exit 1; }
mkdir -p "$RF/lima"
if [[ ! -x "$RF/lima/bin/limactl" ]]; then
  fetch_checked 'https://github.com/lima-vm/lima/releases/download/v2.3.2/lima-2.3.2-Darwin-arm64.tar.gz' \
    "$RF/lima.tgz" 40fcf4757d218735382c25ac69b82eb6cff87e85f55eb476352372080d92cf51
  tar -xzf "$RF/lima.tgz" -C "$RF/lima"
fi
fetch_checked 'https://huggingface.co/CompendiumLabs/bge-small-zh-v1.5-gguf/resolve/5bf683e6a1bd454bbb60ba051088c50731d63fcb/bge-small-zh-v1.5-f16.gguf' \
  "$RF/bge-small-zh-v1.5-f16.gguf" ab9b81d9cd329c712eee379cf0068eabe6a5e2a01d0def61535eba9384085e2c
fetch_checked 'https://raw.githubusercontent.com/infiniflow/ragflow/v1.1.0/conf/public.pem' \
  "$RF/public.pem" 6745cb2fb7215142aca36a2b0b7d4794a7a21894b991263c715fa26367f11e8d
if [[ ! -f "$LIMA_HOME/rf/lima.yaml" ]]; then
  rfctl start -y --name=rf deployment/ragflow/rf.yaml
elif [[ "$(rfctl list --format '{{.Status}}' rf)" != Running ]]; then
  rfctl start -y rf
fi
guest bash -se <<'GUEST'
if ! docker compose version >/dev/null 2>&1; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install -y --no-install-recommends docker.io docker-cli docker-compose
fi
systemctl enable --now docker
echo vm.max_map_count=262144 >/etc/sysctl.d/65-ragflow.conf
sysctl -p /etc/sysctl.d/65-ragflow.conf
if [[ ! -e /var/swap-soc ]]; then
  fallocate -l 1400M /var/swap-soc
  chmod 600 /var/swap-soc
  mkswap /var/swap-soc
  swapon /var/swap-soc
  echo '/var/swap-soc none swap sw 0 0' >>/etc/fstab
fi
GUEST
gateway="$(guest getent ahostsv4 host.lima.internal | awk 'NR==1 { print $1 }')"
"$PY" deployment/ragflow/setup.py init --gateway "$gateway"
"$PY" -c 'from lab.launch import WORK, start_embedding; start_embedding(WORK / "services")'
apply_config
"$PY" deployment/ragflow/setup.py provision
apply_config
"$PY" deployment/ragflow/setup.py activate
"$PY" -c 'from dotenv import set_key; set_key(".env", "RAGFLOW_LOCAL_LIMA", "1", quote_mode="never")'
