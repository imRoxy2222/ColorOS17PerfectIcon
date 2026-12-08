#!/system/bin/sh
# KernelSU WebUI 后端入口：状态查询、补装图标库、手动同步、重启桌面。
# 由 webroot/index.html 通过 window.ksu.exec 调用，运行身份为 root。

MODDIR=${0%/*}
STATE_DIR=/data/adb/ColorOS17PerfectIcon
LOG_FILE="$STATE_DIR/webui.log"
DONE_FILE="$STATE_DIR/job.done"
LOCK_FILE="$STATE_DIR/job.lock"

ICON_ARCHIVE="$MODDIR/icons.zip"
MORPH_ARCHIVE="$MODDIR/icons-morph.zip"
MORPH_LIST="$MODDIR/morph_dedupe.list"
LABEL_DEX="$MODDIR/labels.dex"
SOURCE_ICONS="$MODDIR/my_product/media/theme/uxicons/hdpi"
NIGHT_FILL="$MODDIR/my_product/media/theme/uxicons/night_fill.list"
DEDUPE_LIST="$MODDIR/dedupe.list"
DEDUPE_BLOBS="$MODDIR/dedupe_blobs"
REMOVED_LIST="$MODDIR/removed.list"
TARGET_ICONS=/data/oplus/uxicons

[ -f "$MODDIR/icon_sync.sh" ] && . "$MODDIR/icon_sync.sh"
[ -f "$MODDIR/payload.conf" ] && . "$MODDIR/payload.conf"

# 当前模块版本号（module.prop 的 version，CI 构建时会被写成 commit 数）
module_version() {
  sed -n 's/^version=//p' "$MODDIR/module.prop" 2>/dev/null | head -n 1
}

# 桌面应用：只有带 LAUNCHER 入口的应用才需要图标，
# 查询失败（老系统/精简 ROM）时退回全部已安装应用。
_launcher_packages() {
  _lp_out=$(cmd package query-activities -a android.intent.action.MAIN \
      -c android.intent.category.LAUNCHER 2>/dev/null \
    | sed -n 's/^ *packageName=//p' | tr -d '\r' | sort -u)
  if [ -n "$_lp_out" ]; then
    printf '%s\n' "$_lp_out"
  else
    _sync_packages 2>/dev/null
  fi
}

cmd_status() {
  echo "VERSION=$(module_version)"
  if [ -f "$ICON_ARCHIVE" ]; then echo "ARCHIVE_ICONS=1"; else echo "ARCHIVE_ICONS=0"; fi
  if [ -f "$MORPH_ARCHIVE" ]; then echo "ARCHIVE_MORPH=1"; else echo "ARCHIVE_MORPH=0"; fi
  if [ -f "$MODDIR/morph.enabled" ]; then echo "MORPH_ENABLED=1"; else echo "MORPH_ENABLED=0"; fi
  if [ -f "$LOCK_FILE" ]; then echo "BUSY=1"; else echo "BUSY=0"; fi

  _launcher_packages | awk '{print "P\t" $0}'

  # 逐项 printf 在 Android 的 sh 里每次都 fork，改成一次性 awk 前缀，
  # 539 个目录从 10 秒级降到毫秒级。
  ls -1p "$TARGET_ICONS" 2>/dev/null | sed -n 's#/$##p' | awk '{print "S\t" $0}'
}

# 按已安装应用解压/补回/同步，$1 = full|incremental
run_sync() {
  _mode=$1
  if [ ! -f "$ICON_ARCHIVE" ]; then
    echo "! 尚未安装主图标库，请先在 WebUI 中安装"
    return 1
  fi

  _pkgfile="$STATE_DIR/pkg-list.$$"
  mkdir -p "$STATE_DIR" 2>/dev/null
  _sync_packages > "$_pkgfile" 2>/dev/null
  if [ ! -s "$_pkgfile" ]; then
    rm -f "$_pkgfile"
    echo "! 未获取到已安装应用列表"
    return 1
  fi

  echo "- 同步模式：$_mode"
  echo "- 正在解压图标"
  extract_icons "$ICON_ARCHIVE" "$SOURCE_ICONS" "$_mode" "$_pkgfile" || true
  if [ -f "$MODDIR/morph.enabled" ] && [ -f "$MORPH_ARCHIVE" ]; then
    extract_icons "$MORPH_ARCHIVE" "$SOURCE_ICONS" "$_mode" "$_pkgfile" || true
    _uz=$(_sync_unzip)
    [ -n "$_uz" ] && $_uz -o -d "$SOURCE_ICONS" "$MORPH_ARCHIVE" morph_icons_whitelist.xml >/dev/null 2>&1
  fi

  echo "- 正在补回去重图标与暗色图标"
  fill_dedupe_icons "$SOURCE_ICONS" "$DEDUPE_LIST" "$DEDUPE_BLOBS"
  if [ -f "$MODDIR/morph.enabled" ] && [ -f "$MORPH_LIST" ]; then
    fill_dedupe_icons "$SOURCE_ICONS" "$MORPH_LIST" "$DEDUPE_BLOBS"
  fi
  fill_night_icons "$SOURCE_ICONS" "$NIGHT_FILL"
  fill_drawable_mapping "$SOURCE_ICONS" "$_pkgfile"

  echo "- 正在同步到 $TARGET_ICONS"
  sync_icons "$SOURCE_ICONS" "$TARGET_ICONS" "$_mode" "$_pkgfile"
  purge_removed_icons "$SOURCE_ICONS" "$REMOVED_LIST" "$TARGET_ICONS"

  rm -f "$_pkgfile"
  echo "同步完成"
}

# 取默认桌面包名：先用 HOME 解析，再问 shortcut 服务，最后回退 com.android.launcher
resolve_launcher_pkg() {
  _rl=$(cmd package resolve-activity --brief -a android.intent.action.MAIN \
      -c android.intent.category.HOME 2>/dev/null \
    | tr -d '\r' | sed -n 's#^\([A-Za-z][A-Za-z0-9._]*\)/[^ ]*$#\1#p' | tail -n 1)
  [ -n "$_rl" ] && { echo "$_rl"; return 0; }
  _rl=$(cmd shortcut get-default-launcher 2>/dev/null | tr -d '\r' \
    | sed -n 's/.*ComponentInfo{\([^/}]*\).*/\1/p' | head -n 1)
  [ -n "$_rl" ] && { echo "$_rl"; return 0; }
  echo com.android.launcher
}

restart_launcher() {
  # 只重启真正的桌面：ColorOS 上 com.android.launcher3 不是默认桌面，
  # 强停它会触发锁屏（要求重新输入密码），所以按 HOME 解析结果来定。
  _pkg=$(resolve_launcher_pkg)

  if ! am force-stop "$_pkg" >/dev/null 2>&1; then
    echo "! 重启桌面失败（$_pkg），请手动重启桌面或设备"
    return 1
  fi
  # force-stop 后桌面处于 stopped 状态，主动拉起，避免停在黑屏
  am start -a android.intent.action.MAIN -c android.intent.category.HOME >/dev/null 2>&1
  echo "- 已重启桌面（$_pkg）"
}

# 长任务后台执行，避免 WebView 的 exec 长时间阻塞；进度写入日志供轮询
start_job() {
  _job=$1
  _arg=$2
  mkdir -p "$STATE_DIR" 2>/dev/null
  if [ -f "$LOCK_FILE" ]; then
    echo "BUSY"
    return 1
  fi
  : > "$LOCK_FILE"
  rm -f "$DONE_FILE"
  ( sh "$MODDIR/webui.sh" "$_job" "$_arg" > "$LOG_FILE" 2>&1
    echo "$?" > "$DONE_FILE"
    rm -f "$LOCK_FILE" ) &
  echo "STARTED"
}

cmd_install() {
  _kind=$1
  case "$_kind" in
    base|morph) ;;
    *) echo "ERR 参数无效"; return 2 ;;
  esac
  if [ -f "$LOCK_FILE" ]; then echo "BUSY"; return 1; fi

  if [ "$_kind" = base ]; then
    if [ -f "$ICON_ARCHIVE" ]; then echo "ERR 主图标库已安装"; return 1; fi
    if [ -z "${ICONS_URL:-}" ]; then echo "ERR 缺少下载地址（payload.conf）"; return 1; fi
  else
    if [ ! -f "$ICON_ARCHIVE" ]; then echo "ERR 请先安装主图标库"; return 1; fi
    if [ -f "$MORPH_ARCHIVE" ]; then echo "ERR 异形图标库已安装"; return 1; fi
    if [ -z "${MORPH_URL:-}" ]; then echo "ERR 缺少异形图标下载地址"; return 1; fi
  fi

  start_job _install "$_kind"
}

cmd__install() {
  _kind=$1
  echo "== 安装任务开始 =="
  if [ "$_kind" = base ]; then
    echo "[1/3] 下载主图标库（约 111 MB）"
    download_file "$ICONS_URL" "$ICON_ARCHIVE" "$ICONS_SHA256" || {
      rm -f "$ICON_ARCHIVE"
      echo "! 主图标库下载失败，请检查网络后重试"
      exit 3
    }
  else
    echo "[1/3] 下载异形图标库（约 57 MB）"
    download_file "$MORPH_URL" "$MORPH_ARCHIVE" "$MORPH_SHA256" || {
      rm -f "$MORPH_ARCHIVE"
      echo "! 异形图标库下载失败，主图标库保持不变"
      exit 4
    }
    touch "$MODDIR/morph.enabled"
  fi

  echo "[2/3] 全量同步"
  run_sync full || exit 5

  echo "[3/3] 重启桌面"
  restart_launcher || true
  echo "== 安装任务完成 =="
}

cmd_sync() {
  _mode=$1
  case "$_mode" in
    incremental)
      run_sync incremental
      ;;
    full)
      if [ -f "$LOCK_FILE" ]; then echo "BUSY"; return 1; fi
      start_job _syncfull ""
      ;;
    *) echo "ERR 参数无效"; return 2 ;;
  esac
}

cmd_log() {
  if [ -f "$LOG_FILE" ]; then
    tail -n 120 "$LOG_FILE"
  else
    echo "(暂无日志)"
  fi
  if [ -f "$DONE_FILE" ]; then
    echo "DONE=$(cat "$DONE_FILE" 2>/dev/null)"
  else
    echo "DONE=running"
  fi
}

# 输出「包名<TAB>应用名」；dex 缺失或运行失败时不输出，前端回退到包名
cmd_labels() {
  [ -f "$LABEL_DEX" ] || return 0
  CLASSPATH="$LABEL_DEX" app_process /system/bin --nice-name=labeldump LabelDump 2>/dev/null
}

case "$1" in
  status) cmd_status ;;
  install) cmd_install "$2" ;;
  sync) cmd_sync "$2" ;;
  restart) restart_launcher ;;
  log) cmd_log ;;
  labels) cmd_labels ;;
  _install) cmd__install "$2" ;;
  _syncfull) run_sync full ;;
  *)
    echo "usage: webui.sh status|labels|install base|install morph|sync incremental|sync full|restart|log"
    exit 2
    ;;
esac
