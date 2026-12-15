#!/bin/bash
# Выкладка второго экземпляра запасного чата с Алёной на alena-azur (Azure, Ubuntu 24.04, 2 ядра / 0,9 ГБ,
# только тайлнет 100.74.101.87, вход alena + sudo, ключ /config/.ssh/azure_alena). 11.10.2026.
#   deploy_azur.sh deploy — python3-venv, пользователь, venv, код, промпт, юнит, env; перезапуск службы; tailscale serve :8443
#   deploy_azur.sh status — служба, serve, память
# Основной экземпляр живёт на VPS alena-vpn (deploy.sh) — этот скрипт его не касается.
# Очередь поручений дому включена (OWNER_QUEUE=1 в юните) с 11.10.2026: дом обходит оба экземпляра.
set -euo pipefail
DIR=$(cd "$(dirname "$0")" && pwd)
SSH="ssh -F /config/.ssh/config azur"
case "${1:-status}" in
deploy)
  # Секреты передаются в закрытый каталог по stdin ssh, без временных файлов с ключами.
  PYTHONPATH=/config/.local/bin python3 - "$DIR" <<'PYTHON'
import io, sys, tarfile, subprocess
from pathlib import Path
from укромное import значение
root=Path(sys.argv[1])
source=str(root / "secrets/alena-chat.env")
cfg={k:значение(source,k) for k in ("BRIDGE_TOKEN","QWEN_API_KEY","QWEN_ENDPOINT")}
try:
    cfg["QWEN_MODEL"]=значение(source,"QWEN_MODEL")
except KeyError:
    pass
if not all(v and not any(c.isspace() for c in v) for v in cfg.values()):
    raise ValueError("Проверь поля окружения")
raw="".join(f"{k}={v}\n" for k,v in cfg.items()).encode()
buf=io.BytesIO()
with tarfile.open(fileobj=buf,mode="w") as tar:
    for src,dst in [("site/alena_owner_tailnet.py","app.py"),("site/alena_owner_tailnet_prompt.md","owner_prompt.md"),
                    ("systemd/alena-owner-tailnet-azur.service","alena-owner-tailnet.service")]:
        tar.add(root/src,arcname=dst)
    entry=tarfile.TarInfo("env")
    entry.mode,entry.size=0o600,len(raw)
    tar.addfile(entry,io.BytesIO(raw))
subprocess.run(["ssh","-F","/config/.ssh/config","azur",
                "sudo -n sh -ec 'umask 077; mkdir -p /etc/alena-owner; cd /etc/alena-owner; tar --no-same-owner -xf -'"],
               input=buf.getvalue(),check=True)
PYTHON
  $SSH "sudo -n bash -es" <<'REMOTE'
    cd /etc/alena-owner
    chmod 700 .; chmod 600 env
    id alenachat >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d /var/lib/alena-owner alenachat
    install -d -m 755 /usr/local/lib/alena-owner
    if [ ! -x /usr/local/lib/alena-owner/venv/bin/python3 ]; then
      python3 -c 'import ensurepip' 2>/dev/null || { apt-get update -qq; DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null; }
      python3 -m venv /usr/local/lib/alena-owner/venv
    fi
    python3 -m py_compile app.py
    install -m 644 app.py owner_prompt.md /usr/local/lib/alena-owner/
    install -m 644 alena-owner-tailnet.service /etc/systemd/system/alena-owner-tailnet.service
    systemctl daemon-reload; systemctl enable -q alena-owner-tailnet; systemctl restart alena-owner-tailnet
    tailscale serve --bg --https=8443 http://127.0.0.1:8099 >/dev/null
    sleep 2; systemctl is-active alena-owner-tailnet; echo выложено
REMOTE

  ;;
status)
  $SSH 'systemctl is-active alena-owner-tailnet; systemctl show alena-owner-tailnet -p MemoryCurrent -p ActiveEnterTimestamp
    curl -s -m 5 http://127.0.0.1:8099/health; echo; sudo tailscale serve status; ls -la /var/lib/alena-owner; free -m | sed -n 2p' ;;
*) echo "usage: $0 deploy|status" >&2; exit 2 ;;
esac
