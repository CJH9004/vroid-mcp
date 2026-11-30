#!/usr/bin/env bash
# 一键把**本仓库的补丁版** VRoidMcpBridge 编译并装进本机 VRoid Studio（非上游 release）。
#
#   bash installer/install-patched-bridge.sh                 # 编译 + 备份 + 覆盖插件 + 覆盖 mcp_server
#   bash installer/install-patched-bridge.sh --dry-run       # 只打印将做什么，不动磁盘
#   bash installer/install-patched-bridge.sh --game-dir "D:/app/steam/steamapps/common/VRoid Studio"
#   bash installer/install-patched-bridge.sh --no-python     # 只装插件，不动 %LOCALAPPDATA%\VRoidMcp
#
# 为什么需要它：上游 release（0.15.x 之前）没有 /mesh_uv、/uv_guide、/begin_skin_edit 的 image=，
# 补丁版必须本地编译。装完的插件与 server 是本仓库当前分支的代码。
#
# VRoid Studio 目录怎么找（优先到次）：--game-dir > $VRD_DIR > install-state.json 里的 pluginDir
#   > Steam libraryfolders.vdf > 常见默认路径。找不到就报错退出 2，不猜。
#
# 依赖：dotnet（net6.0 目标框架）与已装过 BepInEx 的 VRoid（BepInEx/core/*.dll 是编译引用）。
# 退出码：0 成功，2 环境不满足（找不到 VRoid / dotnet / 编译失败），3 参数或备份失败。
set -euo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd -- "$HERE/.." && pwd)"
CSPROJ="$REPO/VRoidMcpBridge/VRoidMcpBridge.csproj"
DLL_OUT="$REPO/VRoidMcpBridge/bin/Release/net6.0/VRoidMcpBridge.dll"
: "${LOCALAPPDATA:=${HOME:-.}/AppData/Local}"   # Windows 有值；Linux 上退到 ~/AppData/Local
STATE="$LOCALAPPDATA/VRoidMcp/install-state.json"

GAME_DIR=""
DRY_RUN=0
DO_PYTHON=1

while [ $# -gt 0 ]; do
  case "$1" in
    --game-dir) GAME_DIR="${2:-}"; shift 2 || { echo "错误：--game-dir 需要路径" >&2; exit 3; } ;;
    --game-dir=*) GAME_DIR="${1#*=}"; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --no-python) DO_PYTHON=0; shift ;;
    -h|--help) sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "错误：未知参数 $1（--help 看用法）" >&2; exit 3 ;;
  esac
done

say() { printf '  %s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
die() { printf '\n错误：%s\n' "$*" >&2; exit 2; }
act() { if [ "$DRY_RUN" -eq 1 ]; then printf '  [dry-run] %s\n' "$*"; else "$@"; fi; }

# install-state.json 里的一个字段（不存在/读不出就空）
state_field() {
  [ -f "$STATE" ] || return 0
  python - "$STATE" "$1" <<'PY' 2>/dev/null || true
import json, sys
try:
    print(json.load(open(sys.argv[1], encoding="utf-8-sig")).get(sys.argv[2]) or "")
except Exception:
    pass
PY
}

has_game() { [ -n "${1:-}" ] && [ -f "$1/VRoidStudio.exe" ]; }

# MSYS/Git Bash：dotnet 要 Windows 形式（D:\...），bash 要 /d/... 形式。两边都转一次。
win_path() { if command -v cygpath >/dev/null 2>&1; then cygpath -w "$1"; else printf '%s' "$1"; fi; }
unix_path() { if command -v cygpath >/dev/null 2>&1; then cygpath -u "$1"; else printf '%s' "$1"; fi; }

# ---- 1. 定位 VRoid Studio ----------------------------------------------------
step "VRoid Studio 目录"
GAME=""
if [ -n "$GAME_DIR" ]; then
  has_game "$GAME_DIR" || die "--game-dir 里没有 VRoidStudio.exe：$GAME_DIR"
  GAME="$GAME_DIR"; say "从 --game-dir：$GAME"
elif [ -n "${VRD_DIR:-}" ]; then
  has_game "$VRD_DIR" || die "VRD_DIR 里没有 VRoidStudio.exe：$VRD_DIR"
  GAME="$VRD_DIR"; say "从 VRD_DIR：$GAME"
fi
if [ -z "$GAME" ]; then
  PLUGIN_STATE="$(state_field pluginDir)"
  [ -n "$PLUGIN_STATE" ] && PLUGIN_STATE="$(unix_path "$PLUGIN_STATE")"
  # install-state.json 记的是 .../VRoid Studio/BepInEx/plugins/VRoidMcpBridge
  CAND="${PLUGIN_STATE%/BepInEx/plugins/VRoidMcpBridge}"
  if [ -n "$PLUGIN_STATE" ] && [ "$CAND" != "$PLUGIN_STATE" ] && has_game "$CAND"; then
    GAME="$CAND"; say "从 install-state.json：$GAME"
  fi
fi
if [ -z "$GAME" ]; then
  # libraryfolders.vdf : Steam 库可能在别的盘
  VDFS=()
  PF86="$(printenv 'PROGRAMFILES(X86)' 2>/dev/null || true)"   # bash 变量名不能带括号，走 printenv
  for root in "${STEAM_ROOT:-}" "${PF86}/Steam" "${PROGRAMFILES:-}/Steam" \
              "/c/Program Files (x86)/Steam" "/d/Steam" "/e/Steam" \
              "${HOME:-}/.steam/steam" "${HOME:-}/.local/share/Steam"; do
    [ -n "$root" ] && [ -f "$root/steamapps/libraryfolders.vdf" ] && VDFS+=("$root/steamapps/libraryfolders.vdf")
  done
  for vdf in "${VDFS[@]}"; do
    while IFS= read -r lib; do
      lib="${lib//\\\\\\\\//}"; lib="${lib//\\\\//}"
      if has_game "$lib/steamapps/common/VRoid Studio"; then
        GAME="$lib/steamapps/common/VRoid Studio"; say "从 $vdf：$GAME"; break 2
      fi
    done < <(sed -n 's/.*"path"[[:space:]]*"\([^"]*\)".*/\1/p' "$vdf")
  done
fi
if [ -z "$GAME" ]; then
  for guess in "/c/Program Files (x86)/Steam/steamapps/common/VRoid Studio" \
               "/d/Steam/steamapps/common/VRoid Studio" \
               "/d/app/steam/steamapps/common/VRoid Studio" \
               "/e/Steam/steamapps/common/VRoid Studio"; do
    if has_game "$guess"; then GAME="$guess"; say "从默认路径：$GAME"; break; fi
  done
fi
[ -n "$GAME" ] || die "找不到 VRoid Studio：用 --game-dir 或设 VRD_DIR 指向装 VRoidStudio.exe 的目录"
PLUGIN_DIR="$GAME/BepInEx/plugins/VRoidMcpBridge"
[ -d "$GAME/BepInEx/core" ] || die "$GAME 里没有 BepInEx/core（先用官方安装器装一次桥，编译要引用它的 dll）"
say "插件目录：$PLUGIN_DIR"

# ---- 2. 编译 ----------------------------------------------------------------
step "编译补丁版（Release，Deterministic）"
command -v dotnet >/dev/null 2>&1 || die "找不到 dotnet：装 .NET SDK（目标框架 net6.0）后重试"
[ -f "$CSPROJ" ] || die "找不到 $CSPROJ（本脚本必须在 third_party/vroid-mcp 仓库里跑）"
say "dotnet build -c Release -p:GameDir=<VRoid> -p:Deterministic=true -p:SkipCopy=true"
# SkipCopy=true：csproj 默认编译后自己往 plugins 拷，这里改由本脚本显式拷贝（备份顺序可控、dry-run 不落盘）
GAME_FOR_DOTNET="$(win_path "$GAME")"
if [ "$DRY_RUN" -eq 1 ]; then
  printf '  [dry-run] dotnet build %s -c Release -p:GameDir=%s -p:Deterministic=true -p:SkipCopy=true\n' "$CSPROJ" "$GAME_FOR_DOTNET"
else
  dotnet build "$CSPROJ" -c Release -p:GameDir="$GAME_FOR_DOTNET" -p:Deterministic=true -p:SkipCopy=true \
    || die "dotnet build 失败（先看上面的编译错误；BepInEx/interop 缺 dll 通常是 VRoid 没跑过一次）"
fi

# ---- 3. 备份并覆盖插件 ------------------------------------------------------
step "插件 VRoidMcpBridge.dll"
TARGET="$PLUGIN_DIR/VRoidMcpBridge.dll"
STAMP="$(date +%Y%m%d-%H%M%S)"
if [ -f "$TARGET" ]; then
  BACKUP="$PLUGIN_DIR/VRoidMcpBridge.dll.$STAMP.bak"
  act cp -f "$TARGET" "$BACKUP"
  say "备份：$BACKUP"
else
  say "没有旧插件，跳过备份"
fi
[ "$DRY_RUN" -eq 1 ] || { [ -f "$DLL_OUT" ] || die "编译产物缺失：$DLL_OUT"; }
act mkdir -p "$PLUGIN_DIR"
act cp -f "$DLL_OUT" "$TARGET"
say "覆盖：$TARGET  <-  $DLL_OUT"

# ---- 4. 覆盖 mcp_server 的两个文件 -----------------------------------------
if [ "$DO_PYTHON" -eq 1 ]; then
  step "MCP server（vroid_mcp.py / tool_i18n.py）"
  MCP_DIR="$(state_field mcpDir)"
  if [ -n "$MCP_DIR" ]; then MCP_DIR="$(unix_path "$MCP_DIR")"; else MCP_DIR="${LOCALAPPDATA:-}/VRoidMcp"; fi
  if [ -d "$MCP_DIR/mcp_server" ]; then
    for f in vroid_mcp.py tool_i18n.py; do
      act cp -f "$REPO/mcp_server/$f" "$MCP_DIR/mcp_server/$f"
      say "覆盖：$MCP_DIR/mcp_server/$f"
    done
  else
    say "跳过：$MCP_DIR/mcp_server 不存在（没装过 server；插件本身已经能跑）"
  fi
else
  step "MCP server"
  say "按 --no-python 跳过"
fi

# ---- 5. 收尾 ----------------------------------------------------------------
[ "$DRY_RUN" -eq 1 ] && printf '\n（dry-run：以上都没有真正执行）\n'
printf '\n请重启 VRoid Studio，然后 curl -s http://127.0.0.1:7811/status 确认 plugin 非空。\n'
printf '补丁路由自检：curl -s -X POST http://127.0.0.1:7811/mesh_uv -d {} — 应回 500 ArgumentException（不是 404 unknown route）。\n'