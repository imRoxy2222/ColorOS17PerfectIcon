#!/system/bin/sh
MODDIR=${0%/*}
TARGET_ICONS="/data/oplus/uxicons"

if [ -f "$MODDIR/uxicons.zip" ]; then
  
 rm -rf "$TARGET_ICONS"/*
  
 unzip -o "$MODDIR/uxicons.zip" -d "$TARGET_ICONS" >&2
  
 chmod -R 0777 "$TARGET_ICONS"
  
fi

# WebUI 运行状态（日志/锁）与旧版本遗留在 /data/adb 下的 overlay 注入目录
rm -rf /data/adb/ColorOS17PerfectIcon
rm -rf /data/adb/ColorOSPerfectIcon
