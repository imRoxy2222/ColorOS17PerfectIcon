#!/system/bin/sh
# 开机后补同步：先从 icons.zip 为本次新增的应用解压图标，再只复制目标目录里还没有的图标，
# 避免每次开机重复写入。KernelSU 会在 late_start 阶段执行本脚本。

MODDIR=${0%/*}
SOURCE_ICONS="$MODDIR/my_product/media/theme/uxicons/hdpi"
NIGHT_FILL="$MODDIR/my_product/media/theme/uxicons/night_fill.list"
DEDUPE_LIST="$MODDIR/dedupe.list"
DEDUPE_BLOBS="$MODDIR/dedupe_blobs"
REMOVED_LIST="$MODDIR/removed.list"

. "$MODDIR/icon_sync.sh"

# 包列表只取一次，pm 没就绪时重试几次
PKG_LIST="$MODDIR/.pkg-list.$$"
_sync_packages > "$PKG_LIST"
_retry=0
while [ ! -s "$PKG_LIST" ] && [ "$_retry" -lt 3 ]; do
  sleep 5
  _sync_packages > "$PKG_LIST"
  _retry=$((_retry + 1))
done

extract_icons "$MODDIR/icons.zip" "$SOURCE_ICONS" incremental "$PKG_LIST"
# 只有本次为新安装应用解压了图标，才需要补回共享图标和对应的 rec_night。
# 必须先还原共享图标，fill_night_icons 才能拿到可能被去重的 recfg。
if [ "${_sync_extracted:-0}" -gt 0 ]; then
  fill_dedupe_icons "$SOURCE_ICONS" "$DEDUPE_LIST" "$DEDUPE_BLOBS"
  fill_night_icons "$SOURCE_ICONS" "$NIGHT_FILL"
  fill_drawable_mapping "$SOURCE_ICONS" "$PKG_LIST"
fi
sync_icons "$SOURCE_ICONS" "/data/oplus/uxicons" incremental "$PKG_LIST"
purge_removed_icons "$SOURCE_ICONS" "$REMOVED_LIST" "/data/oplus/uxicons"

rm -f "$PKG_LIST"
