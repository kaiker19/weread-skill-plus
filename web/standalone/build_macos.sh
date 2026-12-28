#!/usr/bin/env bash
# build_macos.sh —— Mac 本地打包：前端构建 → PyInstaller onedir → .app → .dmg
# macOS 本地打包。复用开发环境依赖和缓存的语义模型。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"   # 仓库根
cd "$ROOT"

echo "==> 1/4 构建前端"
( cd web/frontend && npm run build )

echo "==> 2/4 PyInstaller 打包（onedir）"
python3 -m unittest discover -s web/tests
python3 web/standalone/fetch_model.py
python3 -m PyInstaller web/standalone/weread-dashboard.spec --noconfirm --clean

APPDIR="dist/WeRead Dashboard.app"
[ -d "$APPDIR" ] || { echo "✗ 未生成 $APPDIR"; exit 1; }

echo "==> 3/4 冒烟：启动二进制并探活"
tmpdir="$(mktemp -d)"
cleanup_bundle() {
  if [ -n "${PID:-}" ]; then kill "$PID" 2>/dev/null || true; fi
  if [ -n "$tmpdir" ]; then rm -rf -- "$tmpdir"; fi
}
trap cleanup_bundle EXIT
log="$tmpdir/smoke.log"
WEREAD_NO_BROWSER=1 WEREAD_DATA_DIR="$tmpdir/data" WEREAD_KB_PATH="" \
  "$APPDIR/Contents/MacOS/WeReadDashboard" >"$log" 2>&1 &
PID=$!
for attempt in {1..30}; do
  grep -q 'Uvicorn running on' "$log" && break
  kill -0 "$PID" 2>/dev/null || break
  sleep 1
done
PORT=$(grep 'Uvicorn running on' "$log" | grep -oE "127.0.0.1:[0-9]+" | head -1 | cut -d: -f2 || true)
if [ -z "$PORT" ] || ! curl -fsS "http://127.0.0.1:$PORT/api/capabilities" >/dev/null; then
  tail -30 "$log"
  echo "✗ 启动失败，请先退出正在运行的应用。"; exit 1
fi
kill "$PID"
wait "$PID" || true
PID=""

echo "==> 4/4 打 .dmg"
DMG="dist/WeReadDashboard-macos.dmg"
mkdir "$tmpdir/dmg-root"
ditto "$APPDIR" "$tmpdir/dmg-root/WeRead Dashboard.app"
hdiutil create -volname "WeRead Dashboard" -srcfolder "$tmpdir/dmg-root" -ov -format UDZO "$DMG"
hdiutil verify "$DMG"
echo "✓ 完成：$DMG"
echo "  分发前提醒：未签名，用户首次需「右键→打开」（见 BUILD.md / 放行图文）。"
