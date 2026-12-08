SKIPUNZIP=1
SKIPMOUNT=false
PROPFILE=true
POSTFSDATA=true
LATESTARTSERVICE=true

unzip -o "$ZIPFILE" -x 'META-INF/*' -d $MODPATH >&2

. "$MODPATH/icon_sync.sh"

ICON_ARCHIVE="$MODPATH/icons.zip"
SOURCE_ICONS="$MODPATH/my_product/media/theme/uxicons/hdpi"
NIGHT_FILL="$MODPATH/my_product/media/theme/uxicons/night_fill.list"
DEDUPE_LIST="$MODPATH/dedupe.list"
DEDUPE_BLOBS="$MODPATH/dedupe_blobs"
REMOVED_LIST="$MODPATH/removed.list"
TARGET_ICONS="/data/oplus/uxicons"

# 包列表只取一次，解压和同步都复用，避免反复调用 pm
PKG_LIST="$MODPATH/.pkg-list"
_sync_packages > "$PKG_LIST"

# 精简模块 zip（KernelSU Modules 100 MiB 限制）不含图标归档，安装时从 Release 下载并校验
if [ ! -f "$ICON_ARCHIVE" ] && [ -f "$MODPATH/payload.conf" ]; then
  . "$MODPATH/payload.conf"
  ui_print "- 正在下载图标素材（约 140 MB），请保持网络连接"
  download_file "$ICONS_URL" "$ICON_ARCHIVE" "$ICONS_SHA256" \
    || abort "! 图标素材下载失败，请检查网络后重新刷入"
fi

ui_print "- 安装耗时约1-5分钟,请耐心等待"

if [ -f "$ICON_ARCHIVE" ]; then
  ui_print "- 正在解压本机已安装应用的图标"
  extract_icons "$ICON_ARCHIVE" "$SOURCE_ICONS" full "$PKG_LIST"
else
  ui_print "! 压缩包内未找到图标归档，跳过图标解压"
fi

if [ -d "$SOURCE_ICONS" ]; then
  # 先还原共享图标，fill_night_icons 才能拿到可能被去重的 recfg
  fill_dedupe_icons "$SOURCE_ICONS" "$DEDUPE_LIST" "$DEDUPE_BLOBS"
  fill_night_icons "$SOURCE_ICONS" "$NIGHT_FILL"
  fill_drawable_mapping "$SOURCE_ICONS" "$PKG_LIST"
fi

if [ -d "$SOURCE_ICONS" ]; then
  ui_print "- 正在同步图标到 $TARGET_ICONS"
  sync_icons "$SOURCE_ICONS" "$TARGET_ICONS" full "$PKG_LIST"
  purge_removed_icons "$SOURCE_ICONS" "$REMOVED_LIST" "$TARGET_ICONS"
else
  ui_print "! 未找到图标文件夹，跳过图标同步"
fi

# 图标保持 unzip 解压时的 0644/0755 即可（只需要可读）；
# 这里只补模块脚本的可执行位，避免逐文件 fork 拖慢安装。
chmod 0755 "$MODPATH"/*.sh

CommonPath=$MODPATH/common

if [ -d "${CommonPath}" ]; then
  mv ${CommonPath}/* $MODPATH
  rm -rf ${CommonPath}
fi

ui_print "- 写入完成！"

rm -f "$PKG_LIST"
