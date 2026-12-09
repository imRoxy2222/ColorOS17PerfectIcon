SKIPUNZIP=1
SKIPMOUNT=false
PROPFILE=true
POSTFSDATA=true
LATESTARTSERVICE=true

unzip -o "$ZIPFILE" -x 'META-INF/*' -d $MODPATH >&2

. "$MODPATH/icon_sync.sh"

ICON_ARCHIVE="$MODPATH/icons.zip"
MORPH_ARCHIVE="$MODPATH/icons-morph.zip"
MORPH_LIST="$MODPATH/morph_dedupe.list"
SOURCE_ICONS="$MODPATH/my_product/media/theme/uxicons/hdpi"
NIGHT_FILL="$MODPATH/my_product/media/theme/uxicons/night_fill.list"
DEDUPE_LIST="$MODPATH/dedupe.list"
DEDUPE_BLOBS="$MODPATH/dedupe_blobs"
REMOVED_LIST="$MODPATH/removed.list"
TARGET_ICONS="/data/oplus/uxicons"

# 记录已安装图标包的身份，供 WebUI 判断是否有图标包更新
STATE_DIR=/data/adb/ColorOS17PerfectIcon
STATE_FILE="$STATE_DIR/icon-state.conf"

# 包列表只取一次，解压和同步都复用，避免反复调用 pm
PKG_LIST="$MODPATH/.pkg-list"
_sync_packages > "$PKG_LIST"

# 下载地址与校验值提前读入，供两段询问和两次下载共用
if [ -f "$MODPATH/payload.conf" ]; then
  . "$MODPATH/payload.conf"
fi

# 主库需要下载：有 payload.conf 且 zip 里没有内嵌图标归档
need_icons=0
if [ -f "$MODPATH/payload.conf" ] && [ ! -f "$ICON_ARCHIVE" ]; then
  need_icons=1
fi

# 异形库可用：有内嵌归档，或 payload.conf 里给了下载地址
morph_available=0
[ -f "$MORPH_ARCHIVE" ] && morph_available=1
if [ "$morph_available" = 0 ] && [ -n "${MORPH_URL:-}" ]; then
  morph_available=1
fi

# 主图标库：默认下载（音量上 = 下载，音量下 = 跳过）
want_icons=1
if [ "$need_icons" = 1 ]; then
  case "$(conf_choice ICONS)" in
    0) want_icons=0 ;;
    1) want_icons=1 ;;
    *)
      ui_print "- 主图标库（约 110 MB），跳过将沿用设备已有图标"
      ui_print "- 音量上 = 下载，音量下 = 跳过"
      ui_print "- 10 秒无操作默认下载"
      ask_download yes "$MODPATH/.key-icons" || want_icons=0
      ;;
  esac
fi

# 异形图标库：内置归档直接启用；只有需要下载时才询问
want_morph=0
if [ "$want_icons" = 1 ] && [ "$morph_available" = 1 ]; then
  case "$(conf_choice MORPH)" in
    0) want_morph=0 ;;
    1) want_morph=1 ;;
    *)
      if [ -f "$MORPH_ARCHIVE" ]; then
        # 完整模块已内置异形库，不再提示“下载”
        want_morph=1
      else
        ui_print "- 异形图标库（1x2/2x1/2x2 大图标，约 57 MB）"
        ui_print "- 音量上 = 下载，音量下 = 跳过"
        ui_print "- 10 秒无操作默认跳过"
        sleep 1
        ask_download no "$MODPATH/.key-morph" && want_morph=1
      fi
      ;;
  esac
fi

# 精简模块 zip（KernelSU Modules 100 MiB 限制）不含图标归档，安装时从 Release 下载并校验
if [ "$want_icons" = 1 ] && [ ! -f "$ICON_ARCHIVE" ]; then
  ui_print "- 因KSU模块仓库闲置模块大小需<100MB"
  ui_print "- 即将从Github Release下载ColorOSPerfectIcon-icons.bin"
  ui_print "- 下载由 root 进程发起，给 KernelSU 应用单独加代理不生效"
  ui_print "- 下载慢请在代理软件里使用全局/TUN 模式（或关闭分应用代理）"
  download_file "$ICONS_URL" "$ICON_ARCHIVE" "$ICONS_SHA256" \
    || abort "! 图标素材下载失败，请检查网络后重新刷入"
fi

if [ "$want_morph" = 1 ] && [ ! -f "$MORPH_ARCHIVE" ]; then
  ui_print "- 即将从Github Release下载异形图标素材"
  ui_print "- 下载由 root 进程发起，代理需使用全局/TUN 模式"
  if ! download_file "$MORPH_URL" "$MORPH_ARCHIVE" "$MORPH_SHA256"; then
    rm -f "$MORPH_ARCHIVE"
    want_morph=0
    ui_print "! 异形图标下载失败，本次按不含异形继续安装"
    ui_print "! 需要异形图标可重新刷入并按音量上选择"
  fi
fi
[ "$want_morph" = 1 ] && touch "$MODPATH/morph.enabled"

if [ "$want_icons" = 0 ]; then
  ui_print "- 已跳过主图标库，将沿用设备已有图标"
fi

ui_print "- 安装耗时约1-5分钟,请耐心等待"

if [ "$want_icons" = 1 ] && [ -f "$ICON_ARCHIVE" ]; then
  ui_print "- 正在解压本机已安装应用的图标"
  extract_icons "$ICON_ARCHIVE" "$SOURCE_ICONS" full "$PKG_LIST"
  if [ "$want_morph" = 1 ] && [ -f "$MORPH_ARCHIVE" ]; then
    extract_icons "$MORPH_ARCHIVE" "$SOURCE_ICONS" full "$PKG_LIST" 1
    # 白名单是归档根目录文件，不在按包名解压的范围内，单独解出
    _uz=$(_sync_unzip)
    [ -n "$_uz" ] && $_uz -o -d "$SOURCE_ICONS" "$MORPH_ARCHIVE" morph_icons_whitelist.xml >/dev/null 2>&1
  fi
fi

if [ "$want_icons" = 1 ] && [ -d "$SOURCE_ICONS" ]; then
  # 先还原共享图标，fill_night_icons 才能拿到可能被去重的 recfg
  fill_dedupe_icons "$SOURCE_ICONS" "$DEDUPE_LIST" "$DEDUPE_BLOBS"
  if [ "$want_morph" = 1 ] && [ -f "$MORPH_LIST" ]; then
    fill_dedupe_icons "$SOURCE_ICONS" "$MORPH_LIST" "$DEDUPE_BLOBS"
  fi
  fill_night_icons "$SOURCE_ICONS" "$NIGHT_FILL"
  fill_drawable_mapping "$SOURCE_ICONS" "$PKG_LIST"
fi

if [ "$want_icons" = 1 ] && [ -d "$SOURCE_ICONS" ]; then
  ui_print "- 正在同步图标到 $TARGET_ICONS"
  sync_icons "$SOURCE_ICONS" "$TARGET_ICONS" full "$PKG_LIST"
  purge_removed_icons "$SOURCE_ICONS" "$REMOVED_LIST" "$TARGET_ICONS"
  if [ "$want_morph" = 0 ]; then
    purge_morph_icons "$TARGET_ICONS"
  fi
fi

# 图标保持 unzip 解压时的 0644/0755 即可（只需要可读）；
# 这里只补模块脚本的可执行位，避免逐文件 fork 拖慢安装。
chmod 0755 "$MODPATH"/*.sh

# 写入图标包版本状态：WebUI 用它和最新图标包预发布比较，提示“图标包有更新”
if [ "$want_icons" = 1 ] && [ -f "$ICON_ARCHIVE" ]; then
  mkdir -p "$STATE_DIR" 2>/dev/null
  if [ -n "${ICONS_VER:-}" ] || [ -n "${ICONS_SHA256:-}" ]; then
    {
      [ -n "${ICONS_VER:-}" ] && echo "ICONS_VER=$ICONS_VER"
      [ -n "${ICONS_SHA256:-}" ] && echo "ICONS_SHA256=$ICONS_SHA256"
      [ -n "${ICONS_TAG:-}" ] && echo "ICONS_TAG=$ICONS_TAG"
      if [ "$want_morph" = 1 ] && [ -f "$MORPH_ARCHIVE" ]; then
        [ -n "${MORPH_VER:-}" ] && echo "MORPH_VER=$MORPH_VER"
        [ -n "${MORPH_SHA256:-}" ] && echo "MORPH_SHA256=$MORPH_SHA256"
      fi
    } > "$STATE_FILE"
  fi
elif [ "$want_icons" = 0 ]; then
  # 空装时清掉旧状态，避免 WebUI 误报已安装图标包
  rm -f "$STATE_FILE" 2>/dev/null
fi

CommonPath=$MODPATH/common

if [ -d "${CommonPath}" ]; then
  mv ${CommonPath}/* $MODPATH
  rm -rf ${CommonPath}
fi

ui_print "- 写入完成！"

rm -f "$PKG_LIST"
