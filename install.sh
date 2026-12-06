#!/usr/bin/env bash
set -euo pipefail

# Sanourah Portable VM Installer
# Works cleanly on Ubuntu / Debian / Fedora / any systemd Linux VM.

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="$SRC_DIR"
MODE="user"
PORT=""
DOWNLOAD_TUNNELS=1
PREINSTALL_JAVA=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dir)
      INSTALL_DIR="$(realpath -m "$2")"
      shift 2
      ;;
    --port)
      PORT="$2"
      shift 2
      ;;
    --system)
      MODE="system"
      shift
      ;;
    --user)
      MODE="user"
      shift
      ;;
    --skip-tunnels)
      DOWNLOAD_TUNNELS=0
      shift
      ;;
    --with-java)
      PREINSTALL_JAVA="$2"
      shift 2
      ;;
    -h|--help)
      cat <<'EOF'
Sanourah Portable Installer

Usage:
  ./install.sh [options]

Options:
  --dir <path>        Copy & install Sanourah into <path> (default: current directory)
  --port <port>       Panel HTTP port (default: 8081)
  --user              Install as user systemd service (default, no root service needed)
  --system            Install as system-wide systemd service (/etc/systemd/system)
  --skip-tunnels      Skip auto-downloading bore & playit.gg tunnel binaries
  --with-java <ver>   Pre-install Adoptium JRE (8, 17, 21, or 25)
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

echo "==> Installing Sanourah ($MODE mode)..."

# Ensure base prerequisites if missing
NEED_PKGS=()
command -v python3 >/dev/null 2>&1 || NEED_PKGS+=(python3)
command -v curl >/dev/null 2>&1 || NEED_PKGS+=(curl)
command -v tar >/dev/null 2>&1 || NEED_PKGS+=(tar)
command -v unzip >/dev/null 2>&1 || NEED_PKGS+=(unzip)

if [[ ${#NEED_PKGS[@]} -gt 0 ]]; then
  echo "==> Installing missing OS tools: ${NEED_PKGS[*]}"
  if command -v apt-get >/dev/null 2>&1; then
    if [[ $EUID -eq 0 ]]; then
      apt-get update -qq && apt-get install -y -qq "${NEED_PKGS[@]}"
    else
      sudo apt-get update -qq && sudo apt-get install -y -qq "${NEED_PKGS[@]}"
    fi
  elif command -v dnf >/dev/null 2>&1; then
    if [[ $EUID -eq 0 ]]; then
      dnf install -y -q "${NEED_PKGS[@]}"
    else
      sudo dnf install -y -q "${NEED_PKGS[@]}"
    fi
  else
    echo "Please install ${NEED_PKGS[*]} manually and re-run." >&2
    exit 1
  fi
fi

# Copy files into INSTALL_DIR if installing to a new destination
if [[ "$INSTALL_DIR" != "$SRC_DIR" ]]; then
  echo "==> Copying Sanourah files to $INSTALL_DIR..."
  mkdir -p "$INSTALL_DIR"
  for item in "$SRC_DIR"/*.py "$SRC_DIR"/*.sh "$SRC_DIR"/*.md; do
    [[ -f "$item" ]] && cp -f "$item" "$INSTALL_DIR/"
  done
  if [[ -d "$SRC_DIR/games" ]]; then
    mkdir -p "$INSTALL_DIR/games"
    cp -rf "$SRC_DIR/games/." "$INSTALL_DIR/games/"
  fi
  if [[ -d "$SRC_DIR/static" ]]; then
    mkdir -p "$INSTALL_DIR/static"
    cp -rf "$SRC_DIR/static/." "$INSTALL_DIR/static/"
  fi
  mkdir -p "$INSTALL_DIR/bin"
  [[ -f "$SRC_DIR/bin/mc" ]] && cp -f "$SRC_DIR/bin/mc" "$INSTALL_DIR/bin/mc"
fi

cd "$INSTALL_DIR"
mkdir -p data servers backups bin java
chmod 700 data 2>/dev/null || true
chmod +x start.sh install.sh uninstall.sh package.sh 2>/dev/null || true
[[ -f bin/mc ]] && chmod +x bin/mc

# Initialize database cleanly and apply optional port
python3 - "$PORT" <<'PY'
import sys
import db
db.init_db()
port = sys.argv[1].strip()
if port:
    p = int(port)
    if p < 1024 or p > 65535:
        raise SystemExit("Port must be 1024-65535")
    db.set_setting("panel_port", str(p))
print("DB initialized. Panel port:", db.get_setting("panel_port", "8081"))
PY

# Download bore & playit binaries cleanly for Linux x86_64/aarch64 if missing
if [[ "$DOWNLOAD_TUNNELS" -eq 1 ]]; then
  python3 - "$INSTALL_DIR/bin" <<'PY'
import io, json, os, platform, sys, tarfile, urllib.request
from pathlib import Path

bin_dir = Path(sys.argv[1])
bin_dir.mkdir(parents=True, exist_ok=True)
arch = platform.machine().lower()
is_arm = arch in ("aarch64", "arm64")

def dl(url: str, dest: Path):
    print(f"    Downloading {dest.name}...")
    req = urllib.request.Request(url, headers={"User-Agent": "CraftyNeko-Installer/1.09"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.chmod(0o755)
    os.replace(tmp, dest)

if not (bin_dir / "bore").is_file():
    try:
        rel = json.loads(urllib.request.urlopen(urllib.request.Request(
            "https://api.github.com/repos/ekzhang/bore/releases/latest",
            headers={"User-Agent": "Sanourah-Installer/1.19"},
        ), timeout=15).read().decode())
        needle = "aarch64-unknown-linux-musl.tar.gz" if is_arm else "x86_64-unknown-linux-musl.tar.gz"
        asset = next((a for a in rel.get("assets", []) if needle in a["name"]), None)
        if asset:
            raw = urllib.request.urlopen(urllib.request.Request(
                asset["browser_download_url"], headers={"User-Agent": "CraftyNeko-Installer/1.09"}
            ), timeout=60).read()
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
                m = next((x for x in tf.getmembers() if x.isfile() and (x.name.endswith("/bore") or x.name == "bore")), None)
                if m:
                    bore_dest = bin_dir / "bore"
                    bore_tmp = bin_dir / f".bore.{os.getpid()}.tmp"
                    bore_tmp.write_bytes(tf.extractfile(m).read())
                    bore_tmp.chmod(0o755)
                    os.replace(bore_tmp, bore_dest)
                    print("    Installed bore binary.")
    except Exception as exc:
        print(f"    Warning: could not fetch bore automatically: {exc}")

if not ((bin_dir / "playitd").is_file() and (bin_dir / "playit").is_file()):
    try:
        rel = json.loads(urllib.request.urlopen(urllib.request.Request(
            "https://api.github.com/repos/playit-cloud/playit-agent/releases/latest",
            headers={"User-Agent": "Sanourah-Installer/1.19"},
        ), timeout=15).read().decode())
        arch_tag = "linux-aarch64" if is_arm else "linux-amd64"
        for a in rel.get("assets", []):
            name = a["name"]
            if name == f"playit-{arch_tag}" and not (bin_dir / "playitd").is_file():
                dl(a["browser_download_url"], bin_dir / "playitd")
            elif name == f"playit-cli-{arch_tag}" and not (bin_dir / "playit").is_file():
                dl(a["browser_download_url"], bin_dir / "playit")
    except Exception as exc:
        print(f"    Warning: could not fetch playit.gg binaries automatically: {exc}")
PY
fi

if [[ -n "$PREINSTALL_JAVA" ]]; then
  echo "==> Pre-installing Adoptium Java $PREINSTALL_JAVA..."
  python3 - "$PREINSTALL_JAVA" <<'PY'
import sys, runtime_mgr
for part in sys.argv[1].split(","):
    part = part.strip()
    if part:
        runtime_mgr.ensure_java(int(part))
        print(f"    Java {part} ready.")
PY
fi

PYTHON_BIN="$(command -v python3)"

if [[ "$MODE" == "system" ]]; then
  echo "==> Configuring system-wide systemd service (/etc/systemd/system/crafty-neko-beta.service)..."
  RUN_USER="${SUDO_USER:-$USER}"
  UNIT_CONTENT="[Unit]
Description=Sanourah Beta Game Server Manager
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$RUN_USER
UMask=0027
WorkingDirectory=$INSTALL_DIR
ExecStart=$PYTHON_BIN $INSTALL_DIR/app.py
Restart=on-failure
RestartSec=3
TimeoutStopSec=30
OOMPolicy=continue

[Install]
WantedBy=multi-user.target
Alias=sanourah-beta.service"

  if [[ $EUID -eq 0 ]]; then
    if [[ "$RUN_USER" != "root" ]]; then
      chown -R "$RUN_USER:" "$INSTALL_DIR/data" "$INSTALL_DIR/servers" "$INSTALL_DIR/backups" "$INSTALL_DIR/bin" "$INSTALL_DIR/java" 2>/dev/null || true
    fi
    printf "%s\n" "$UNIT_CONTENT" > /etc/systemd/system/crafty-neko-beta.service
    ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/mc-beta
    ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/crafty-neko-beta
    ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/sanourah-beta
    systemctl daemon-reload
    systemctl enable --now crafty-neko-beta.service
  else
    printf "%s\n" "$UNIT_CONTENT" | sudo tee /etc/systemd/system/crafty-neko-beta.service >/dev/null
    sudo ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/mc-beta
    sudo ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/crafty-neko-beta
    sudo ln -sf "$INSTALL_DIR/bin/mc" /usr/local/bin/sanourah-beta
    sudo systemctl daemon-reload
    sudo systemctl enable --now crafty-neko-beta.service
  fi
else
  echo "==> Configuring user systemd service (~/.config/systemd/user/crafty-neko-beta.service)..."
  mkdir -p "$HOME/.config/systemd/user" "$HOME/.local/bin"
  ln -sf "$INSTALL_DIR/bin/mc" "$HOME/.local/bin/mc-beta"
  ln -sf "$INSTALL_DIR/bin/mc" "$HOME/.local/bin/crafty-neko-beta"
  ln -sf "$INSTALL_DIR/bin/mc" "$HOME/.local/bin/sanourah-beta"
  "$INSTALL_DIR/bin/mc" completion install >/dev/null 2>&1 || true

  cat > "$HOME/.config/systemd/user/crafty-neko-beta.service" <<EOF
[Unit]
Description=Sanourah Beta Game Server Manager
After=network-online.target

[Service]
Type=simple
UMask=0027
WorkingDirectory=$INSTALL_DIR
ExecStart=$PYTHON_BIN $INSTALL_DIR/app.py
Restart=on-failure
RestartSec=3
TimeoutStopSec=30
OOMPolicy=continue

[Install]
WantedBy=default.target
Alias=sanourah-beta.service
EOF

  if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload || true
    systemctl --user enable crafty-neko-beta.service || true
    systemctl --user restart crafty-neko-beta.service || true
    command -v loginctl >/dev/null 2>&1 && loginctl enable-linger "$USER" 2>/dev/null || true
  fi
fi

ACTUAL_PORT="$(python3 -c 'import db; print(db.get_setting("panel_port", "8081"))')"
LAN_IP="$(python3 -c 'import tunnel_mgr; print(tunnel_mgr.get_lan_ip())')"

echo ""
echo "========================================"
echo " Sanourah Beta installed at: $INSTALL_DIR"
echo " Local URL : http://127.0.0.1:$ACTUAL_PORT"
echo " LAN URL   : http://$LAN_IP:$ACTUAL_PORT"
echo " CLI Tool  : sanourah-beta help   (or: crafty-neko-beta help)"
echo "========================================"
