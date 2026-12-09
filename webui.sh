#!/system/bin/sh
# KernelSU WebUI 后端入口：状态查询、补装图标库、手动同步、重启桌面。
# 由 webroot/index.html 通过 window.ksu.exec 调用，运行身份为 root。

MODDIR=${0%/*}
STATE_DIR=/data/adb/ColorOS17PerfectIcon
LOG_FILE="$STATE_DIR/webui.log"
DONE_FILE="$STATE_DIR/job.done"
LOCK_FILE="$STATE_DIR/job.lock"
CHECK_LOCK="$STATE_DIR/check.lock"
CHECK_RESULT="$STATE_DIR/icon-check.conf"
STATE_FILE="$STATE_DIR/icon-state.conf"
REPO_BASE=https://github.com/imRoxy2222/ColorOS17PerfectIcon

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

# ---------- 图标包版本 / 远程检查 ----------
# 只按固定 key 提取，禁止 source/eval 远端内容
conf_get() {
  sed -n "s/^$2=//p" "$1" 2>/dev/null | head -n 1 | tr -d '\r'
}

# 先读 WebUI 更新的状态，再回退到模块自带的 payload.conf
icon_state_get() {
  _isg=$(conf_get "$STATE_FILE" "$1")
  [ -n "$_isg" ] || _isg=$(conf_get "$MODDIR/payload.conf" "$1")
  printf '%s\n' "$_isg"
}

local_icon_ver() {
  _liv=$(icon_state_get ICONS_VER)
  case "$_liv" in
    ''|*[!0-9]*) echo 0 ;;
    *) echo "$_liv" ;;
  esac
}

_sha256_ok() {
  [ "${#1}" -eq 64 ] || return 1
  case "$1" in
    *[!0-9a-f]*) return 1 ;;
  esac
  return 0
}

_url_ok() {
  case "$1" in
    https://github.com/*) return 0 ;;
  esac
  return 1
}

# 下载一个小文本文件（atom / 清单），失败返回非 0
fetch_text() {
  _ft_url=$1
  _ft_out=$2
  rm -f "$_ft_out"

  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --connect-timeout 8 --max-time 30 -o "$_ft_out" "$_ft_url" \
      && [ -s "$_ft_out" ] && return 0
  fi
  if command -v wget >/dev/null 2>&1; then
    rm -f "$_ft_out"
    wget -q -T 30 -O "$_ft_out" "$_ft_url" && [ -s "$_ft_out" ] && return 0
  fi
  for _ft_bb in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
    [ -x "$_ft_bb" ] || continue
    rm -f "$_ft_out"
    "$_ft_bb" wget -q -T 30 -O "$_ft_out" "$_ft_url" && [ -s "$_ft_out" ] && return 0
  done
  return 1
}

# 从 releases.atom 取最新的 iconpack-* 预发布 tag（atom 按时间倒序且包含预发布）
latest_icon_tag() {
  sed -n 's#.*/releases/tag/\(iconpack-[0-9A-Za-z._-]*\)".*#\1#p' "$1" 2>/dev/null | head -n 1
}

# 检查图标包更新；$1 为临时目录。输出 key=value，失败时输出 ERR=...
_icon_check() {
  _ic_tmp=$1
  mkdir -p "$_ic_tmp" 2>/dev/null

  echo "LOCAL_VER=$(local_icon_ver)"
  if [ -f "$MORPH_ARCHIVE" ]; then echo "MORPH_INSTALLED=1"; else echo "MORPH_INSTALLED=0"; fi

  if ! fetch_text "$REPO_BASE/releases.atom" "$_ic_tmp/atom.xml"; then
    echo "ERR=atom"
    return 1
  fi
  _ic_tag=$(latest_icon_tag "$_ic_tmp/atom.xml")
  if [ -z "$_ic_tag" ]; then
    echo "ERR=no_release"
    return 1
  fi
  echo "REMOTE_TAG=$_ic_tag"

  if ! fetch_text "$REPO_BASE/releases/download/$_ic_tag/icon-pack.conf" "$_ic_tmp/icon-pack.conf"; then
    echo "ERR=manifest"
    return 1
  fi
  _ic_conf="$_ic_tmp/icon-pack.conf"
  _ic_ver=$(conf_get "$_ic_conf" ICONS_VER)
  _ic_icons=$(conf_get "$_ic_conf" ICONS_SHA256)
  _ic_icons_url=$(conf_get "$_ic_conf" ICONS_URL)
  _ic_morph=$(conf_get "$_ic_conf" MORPH_SHA256)
  _ic_morph_url=$(conf_get "$_ic_conf" MORPH_URL)
  _ic_meta=$(conf_get "$_ic_conf" META_SHA256)
  _ic_meta_url=$(conf_get "$_ic_conf" META_URL)

  case "$_ic_ver" in
    ''|*[!0-9]*) echo "ERR=invalid"; return 1 ;;
  esac
  _sha256_ok "$_ic_icons" || { echo "ERR=invalid"; return 1; }
  _url_ok "$_ic_icons_url" || { echo "ERR=invalid"; return 1; }
  if [ -n "$_ic_morph" ] && ! _sha256_ok "$_ic_morph"; then
    echo "ERR=invalid"
    return 1
  fi
  if [ -n "$_ic_morph_url" ] && ! _url_ok "$_ic_morph_url"; then
    echo "ERR=invalid"
    return 1
  fi
  if [ -n "$_ic_meta" ] && ! _sha256_ok "$_ic_meta"; then
    echo "ERR=invalid"
    return 1
  fi
  if [ -n "$_ic_meta_url" ] && ! _url_ok "$_ic_meta_url"; then
    echo "ERR=invalid"
    return 1
  fi

  _ic_l_ver=$(local_icon_ver)
  _ic_l_icons=$(icon_state_get ICONS_SHA256)
  _ic_l_morph=$(icon_state_get MORPH_SHA256)

  _ic_ch_icons=0
  [ "$_ic_icons" != "$_ic_l_icons" ] && _ic_ch_icons=1
  _ic_ch_morph=0
  if [ -f "$MORPH_ARCHIVE" ] && [ -n "$_ic_morph" ] && [ "$_ic_morph" != "$_ic_l_morph" ]; then
    _ic_ch_morph=1
  fi

  _ic_update=0
  if [ "$_ic_ver" -gt "$_ic_l_ver" ]; then
    _ic_update=1
  elif [ "$_ic_ver" -eq "$_ic_l_ver" ] && { [ "$_ic_ch_icons" = 1 ] || [ "$_ic_ch_morph" = 1 ]; }; then
    _ic_update=1
  fi
  # 远端版本更旧时不提示降级
  [ "$_ic_ver" -lt "$_ic_l_ver" ] && _ic_update=0

  echo "REMOTE_VER=$_ic_ver"
  echo "UPDATE=$_ic_update"
  echo "ICONS_CHANGED=$_ic_ch_icons"
  echo "MORPH_CHANGED=$_ic_ch_morph"
  return 0
}

# 检查任务独立于安装/同步任务，避免联网检查占用 job.lock 阻塞状态查询
check_pid() {
  [ -f "$CHECK_LOCK" ] || return 1
  _cp=$(tr -d ' \r\n' < "$CHECK_LOCK" 2>/dev/null)
  case "$_cp" in
    ''|*[!0-9]*) return 1 ;;
  esac
  echo "$_cp"
}

# 图标包检查：有缓存直接返回；没有则后台联网检查，调用方轮询 CHECKING
cmd_check() {
  _ck_force=${1:-}
  mkdir -p "$STATE_DIR" 2>/dev/null

  _ck_pid=$(check_pid 2>/dev/null)
  _ck_alive=0
  [ -n "$_ck_pid" ] && [ -d "/proc/$_ck_pid" ] && _ck_alive=1
  if [ "$_ck_alive" = 0 ]; then
    rm -f "$CHECK_LOCK"
    # 清理上次被中断留下的临时目录
    rm -rf "$STATE_DIR"/.check.*
  fi

  # 5 分钟内的结果直接复用，避免每次打开 WebUI 都联网
  if [ "$_ck_force" != force ] && [ -f "$CHECK_RESULT" ]; then
    _ck_ts=$(conf_get "$CHECK_RESULT" CHECKED_AT)
    case "$_ck_ts" in
      ''|*[!0-9]*) ;;
      *)
        if [ $(( $(date +%s) - _ck_ts )) -lt 300 ]; then
          cat "$CHECK_RESULT"
          if [ "$_ck_alive" = 1 ]; then echo "CHECKING=1"; else echo "CHECKING=0"; fi
          return 0
        fi
        ;;
    esac
  fi

  if [ "$_ck_alive" = 1 ]; then
    [ -f "$CHECK_RESULT" ] && cat "$CHECK_RESULT"
    echo "CHECKING=1"
    return 0
  fi

  # 后台检查：立即返回，前端轮询；临时目录由后台任务自己创建和清理
  setsid sh -c '
    echo $$ > "$0"
    tmp="$2.$$"
    rm -rf "$tmp"
    mkdir -p "$tmp" || exit 1
    sh "$1" _check "$tmp" > "$tmp/out" 2>&1
    {
      cat "$tmp/out"
      echo "CHECKED_AT=$(date +%s)"
    } > "$3.tmp"
    mv -f "$3.tmp" "$3"
    rm -rf "$tmp"
    rm -f "$0"
  ' "$CHECK_LOCK" "$MODDIR/webui.sh" "$STATE_DIR/.check" "$CHECK_RESULT" \
    </dev/null >/dev/null 2>&1 &

  [ -f "$CHECK_RESULT" ] && cat "$CHECK_RESULT"
  echo "CHECKING=1"
  return 0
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

# ---------- 任务锁 ----------
# 锁文件里保存后台任务 PID：WebUI 被划掉或进程被杀时，下次查询/启动会自动清掉残留锁。
job_pid() {
  [ -f "$LOCK_FILE" ] || return 1
  _jp=$(tr -d ' \r\n' < "$LOCK_FILE" 2>/dev/null)
  case "$_jp" in
    ''|*[!0-9]*) return 1 ;;
  esac
  echo "$_jp"
}

job_alive() {
  _ja=$(job_pid) || return 1
  [ -d "/proc/$_ja" ]
}

clean_stale_lock() {
  [ -f "$LOCK_FILE" ] || return 0
  job_alive && return 0
  rm -f "$LOCK_FILE"
  echo "- 已清理残留任务锁"
}

cmd_status() {
  echo "VERSION=$(module_version)"
  echo "ICON_VER=$(local_icon_ver)"
  if [ -f "$ICON_ARCHIVE" ]; then echo "ARCHIVE_ICONS=1"; else echo "ARCHIVE_ICONS=0"; fi
  if [ -f "$MORPH_ARCHIVE" ]; then echo "ARCHIVE_MORPH=1"; else echo "ARCHIVE_MORPH=0"; fi
  if [ -f "$MODDIR/morph.enabled" ]; then echo "MORPH_ENABLED=1"; else echo "MORPH_ENABLED=0"; fi
  clean_stale_lock >/dev/null 2>&1
  if job_alive; then echo "BUSY=1"; else echo "BUSY=0"; fi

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
    extract_icons "$MORPH_ARCHIVE" "$SOURCE_ICONS" "$_mode" "$_pkgfile" 1 || true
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
  clean_stale_lock >/dev/null 2>&1
  if job_alive; then
    echo "BUSY"
    return 1
  fi
  rm -f "$DONE_FILE"
  # 独立会话运行：锁里存的是会话首进程 PID，终止时可以整组结束（含 curl 等子进程）
  setsid sh -c '
    echo $$ > "$0"
    sh "$1" "$2" "$3" > "$4" 2>&1
    echo $? > "$5"
    rm -f "$0"
  ' "$LOCK_FILE" "$MODDIR/webui.sh" "$_job" "$_arg" "$LOG_FILE" "$DONE_FILE" \
    </dev/null >/dev/null 2>&1 &
  echo "STARTED"
}

cmd_install() {
  _kind=$1
  case "$_kind" in
    base|morph) ;;
    *) echo "ERR 参数无效"; return 2 ;;
  esac
  clean_stale_lock >/dev/null 2>&1
  if job_alive; then echo "BUSY"; return 1; fi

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
      clean_stale_lock >/dev/null 2>&1
      if job_alive; then echo "BUSY"; return 1; fi
      start_job _syncfull ""
      ;;
    *) echo "ERR 参数无效"; return 2 ;;
  esac
}

# 更新图标包：下载预发布里的主库/异形库/清单，校验后替换，再全量同步
cmd_update_icons() {
  if [ ! -f "$ICON_ARCHIVE" ]; then
    echo "ERR 请先安装主图标库"
    return 1
  fi
  clean_stale_lock >/dev/null 2>&1
  if job_alive; then echo "BUSY"; return 1; fi
  start_job _updateicons ""
}

cmd__updateicons() {
  echo "== 图标包更新开始 =="
  _ui_tmp="$STATE_DIR/.update.$$"
  mkdir -p "$STATE_DIR" 2>/dev/null
  rm -rf "$_ui_tmp"
  mkdir -p "$_ui_tmp" 2>/dev/null || { echo "! 无法创建临时目录"; exit 1; }

  _ui_out=$(_icon_check "$_ui_tmp")
  printf '%s\n' "$_ui_out"
  case "$_ui_out" in
    *"ERR="*)
      echo "! 检查图标包更新失败，请检查网络或代理"
      rm -rf "$_ui_tmp"
      exit 2
      ;;
  esac
  _ui_update=$(printf '%s\n' "$_ui_out" | sed -n 's/^UPDATE=//p' | head -n 1)
  if [ "$_ui_update" != 1 ]; then
    echo "- 图标包已是最新，无需更新"
    rm -rf "$_ui_tmp"
    exit 0
  fi

  _ui_tag=$(printf '%s\n' "$_ui_out" | sed -n 's/^REMOTE_TAG=//p' | head -n 1)
  _ui_conf="$_ui_tmp/icon-pack.conf"
  _ui_icons_url=$(conf_get "$_ui_conf" ICONS_URL)
  _ui_icons_sha=$(conf_get "$_ui_conf" ICONS_SHA256)
  _ui_icons_ver=$(conf_get "$_ui_conf" ICONS_VER)
  _ui_morph_url=$(conf_get "$_ui_conf" MORPH_URL)
  _ui_morph_sha=$(conf_get "$_ui_conf" MORPH_SHA256)
  _ui_morph_ver=$(conf_get "$_ui_conf" MORPH_VER)
  _ui_meta_url=$(conf_get "$_ui_conf" META_URL)
  _ui_meta_sha=$(conf_get "$_ui_conf" META_SHA256)
  _ui_l_morph_ver=$(icon_state_get MORPH_VER)
  _ui_l_morph_sha=$(icon_state_get MORPH_SHA256)

  # 1) 先把需要更新的内容全部下载到临时目录并校验，全部成功后再替换，
  #    避免清单已更新、图标却下载失败导致中间状态。
  _ui_meta_file=""
  if [ -n "$_ui_meta_url" ] && [ -n "$_ui_meta_sha" ]; then
    echo "- 下载图标清单与去重素材"
    if ! download_file "$_ui_meta_url" "$_ui_tmp/meta.zip" "$_ui_meta_sha"; then
      echo "! 图标清单下载失败，本次更新中止"
      rm -rf "$_ui_tmp"
      exit 3
    fi
    _ui_meta_file="$_ui_tmp/meta.zip"
  fi

  _ui_icons_file=""
  if [ -n "$_ui_icons_sha" ] && [ "$_ui_icons_sha" != "$(icon_state_get ICONS_SHA256)" ]; then
    echo "- 下载主图标库"
    if ! download_file "$_ui_icons_url" "$_ui_tmp/icons.zip" "$_ui_icons_sha"; then
      echo "! 主图标库下载失败，保留旧图标"
      rm -rf "$_ui_tmp"
      exit 4
    fi
    _ui_icons_file="$_ui_tmp/icons.zip"
  fi

  _ui_morph_file=""
  if [ -f "$MORPH_ARCHIVE" ] && [ -n "$_ui_morph_sha" ] \
     && [ "$_ui_morph_sha" != "$(icon_state_get MORPH_SHA256)" ]; then
    echo "- 下载异形图标库"
    if download_file "$_ui_morph_url" "$_ui_tmp/icons-morph.zip" "$_ui_morph_sha"; then
      _ui_morph_file="$_ui_tmp/icons-morph.zip"
    else
      echo "! 异形图标库下载失败，本次保留旧异形图标"
    fi
  fi

  # 2) 应用更新
  if [ -n "$_ui_meta_file" ]; then
    _ui_uz=$(_sync_unzip)
    if [ -z "$_ui_uz" ]; then
      echo "! 未找到 unzip，无法解压图标清单"
      rm -rf "$_ui_tmp"
      exit 3
    fi
    $_ui_uz -o "$_ui_meta_file" -d "$MODDIR" >/dev/null 2>&1 \
      || echo "! 图标清单解压失败，继续尝试同步"
  fi
  if [ -n "$_ui_icons_file" ]; then
    mv -f "$_ui_icons_file" "$ICON_ARCHIVE"
    echo "- 主图标库已替换"
  fi
  if [ -n "$_ui_morph_file" ]; then
    mv -f "$_ui_morph_file" "$MORPH_ARCHIVE"
    echo "- 异形图标库已替换"
  fi

  # 4) 记录已安装图标包身份
  # 异形库下载失败时保留旧的异形版本信息，下一次检查会继续提示更新
  if [ -f "$MORPH_ARCHIVE" ]; then
    if [ -n "$_ui_morph_file" ] || [ "$_ui_morph_sha" = "$_ui_l_morph_sha" ]; then
      _ui_morph_state_ver=$_ui_morph_ver
      _ui_morph_state_sha=$_ui_morph_sha
    else
      _ui_morph_state_ver=$_ui_l_morph_ver
      _ui_morph_state_sha=$_ui_l_morph_sha
    fi
  fi
  mkdir -p "$STATE_DIR" 2>/dev/null
  {
    echo "ICONS_VER=$_ui_icons_ver"
    echo "ICONS_SHA256=$_ui_icons_sha"
    echo "ICONS_TAG=$_ui_tag"
    if [ -f "$MORPH_ARCHIVE" ] && [ -n "$_ui_morph_state_ver" ]; then
      echo "MORPH_VER=$_ui_morph_state_ver"
      echo "MORPH_SHA256=$_ui_morph_state_sha"
    fi
  } > "$STATE_FILE"

  # 5) 全量同步并重启桌面
  echo "- 正在全量同步图标"
  run_sync full || { echo "! 图标同步失败"; rm -rf "$_ui_tmp"; exit 5; }
  echo "- 重启桌面"
  restart_launcher || true
  rm -rf "$_ui_tmp"
  echo "== 图标包更新完成 =="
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

cmd_cancel() {
  _n=0
  _pid=$(job_pid 2>/dev/null)
  if [ -n "$_pid" ]; then
    # 任务以 setsid 启动，pid 即进程组 ID，负号整组结束
    kill -9 -"$_pid" 2>/dev/null
    kill -9 "$_pid" 2>/dev/null
    _n=1
  fi

  # 兜底：扫描残留任务进程，最多 3 轮（防止重试循环又拉起新的 curl）
  _round=0
  while [ "$_round" -lt 3 ]; do
    _psline=$(ps -A -o PID,ARGS 2>/dev/null)
    case "$_psline" in
      *PID*) ;;
      *) _psline=$(ps -A -o PID,CMDLINE 2>/dev/null) ;;
    esac
    _pids=$(printf '%s\n' "$_psline" \
      | grep -E 'webui\.sh (_install|_syncfull|_updateicons)' | grep -v grep | awk '{print $1}')
    [ -z "$_pids" ] && break
    for _cp in $_pids; do
      kill -9 "$_cp" 2>/dev/null
      _n=$((_n + 1))
    done
    _round=$((_round + 1))
    sleep 1
  done

  rm -f "$LOCK_FILE"
  if [ "$_n" -gt 0 ]; then
    echo 1 > "$DONE_FILE"
    {
      echo ""
      echo "! 已手动终止任务"
    } >> "$LOG_FILE" 2>/dev/null
    echo "- 已终止任务进程"
  else
    echo "当前没有运行中的任务"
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
  cancel) cmd_cancel ;;
  check) cmd_check "$2" ;;
  update-icons) cmd_update_icons ;;
  _install) cmd__install "$2" ;;
  _syncfull) run_sync full ;;
  _updateicons) cmd__updateicons ;;
  _check) _icon_check "$2" ;;
  *)
    echo "usage: webui.sh status|labels|check|update-icons|install base|install morph|sync incremental|sync full|restart|cancel|log"
    exit 2
    ;;
esac
