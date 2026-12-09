#!/system/bin/sh
# 图标同步公共逻辑：只处理本机已安装应用对应的图标目录。
# 由 customize.sh（安装时，full）与 service.sh（开机后，incremental）source 使用。
#
# 用法：
#   . icon_sync.sh
#   extract_icons <图标归档> <目标目录> [full|incremental] [包名列表文件] [quiet]
#   sync_icons    <源目录>   <目标目录> [full|incremental] [包名列表文件]
#
# 说明：包名列表建议由调用方只取一次后传入，避免在 ColorOS 上反复调用 pm。

_sync_msg() {
  if type ui_print >/dev/null 2>&1; then
    ui_print "$1"
  else
    echo "$1"
  fi
}

# 输出已安装应用的包名（每行一个）
_sync_packages() {
  if command -v pm >/dev/null 2>&1; then
    pm list packages 2>/dev/null
  elif [ -x /system/bin/pm ]; then
    /system/bin/pm list packages 2>/dev/null
  fi | sed 's/^package://' | tr -d '\r' | sort -u
}

_sync_do_copy() {
  mkdir -p "$2" && cp -rf "$1/." "$2/"
}

# 只给源目录里实际存在的应用设置权限，避免每次遍历目标目录里历史遗留的几千个旧目录
_sync_set_perm() {
  _s=$1
  _t=$2
  set --
  for _d in "$_s"/*; do
    [ -d "$_d" ] || continue
    set -- "$@" "$_t/${_d##*/}"
  done
  [ $# -gt 0 ] && chmod -R 0777 "$@" 2>/dev/null
  return 0
}

# 仓库为瘦身省略了与 recfg 完全相同的 rec_night，这里按清单复制还原，
# 保证桌面在 /my_product/media/theme 与 /data/oplus/uxicons 中看到的仍是完整三件套。
fill_night_icons() {
  _fn_src=$1
  _fn_list=$2

  if [ ! -f "$_fn_list" ]; then
    _sync_msg "! 缺少暗色前景清单：$_fn_list"
    return 0
  fi

  _fn_n=0
  while IFS= read -r _fn_rel; do
    [ -n "$_fn_rel" ] || continue
    _fn_dst="$_fn_src/$_fn_rel"
    [ -f "$_fn_dst" ] && continue

    _fn_dir=${_fn_dst%/*}
    _fn_base=${_fn_dst##*/}
    case $_fn_base in
      rec_night.png)     _fn_fg="$_fn_dir/recfg.png" ;;
      rec_night_1x2.png) _fn_fg="$_fn_dir/recfg_1x2.png" ;;
      rec_night_2x1.png) _fn_fg="$_fn_dir/recfg_2x1.png" ;;
      rec_night_2x2.png) _fn_fg="$_fn_dir/recfg_2x2.png" ;;
      *) continue ;;
    esac

    [ -f "$_fn_fg" ] || continue
    cp -f "$_fn_fg" "$_fn_dst" 2>/dev/null && _fn_n=$((_fn_n + 1))
  done < "$_fn_list"

  [ "$_fn_n" -gt 0 ] && _sync_msg "- 已补回暗色前景 $_fn_n 个"
  return 0
}

# 按本机已安装应用补齐 drawableMapping.xml 里的 <item package="..."/>。
# 新增适配只需放素材并登记 allApps.xml，不再需要手工维护本文件。
# 用法：fill_drawable_mapping <图标源目录> <包名列表文件>
fill_drawable_mapping() {
  _dm_src=$1
  _dm_pkgs=$2
  _dm_xml=${_dm_src%/uxicons/hdpi}/drawableMapping.xml

  [ -f "$_dm_xml" ] || {
    _sync_msg "! 缺少图标映射清单：$_dm_xml"
    return 0
  }
  [ -s "$_dm_pkgs" ] || return 0
  grep -qF '</packageInfo>' "$_dm_xml" || {
    _sync_msg "! 图标映射清单缺少 </packageInfo>：$_dm_xml"
    return 0
  }

  _dm_root=${_dm_src%/my_product/media/theme/uxicons/hdpi}
  [ "$_dm_root" = "$_dm_src" ] && _dm_root=${_dm_xml%/*}
  _dm_tmpdir="$_dm_root/.drawableMapping.$$"
  mkdir -p "$_dm_tmpdir" || return 0

  # 1) 收集本机已安装、且确实有图标的包名
  : > "$_dm_tmpdir/want"
  while IFS= read -r _dm_pkg; do
    [ -n "$_dm_pkg" ] || continue
    _dm_hit=
    [ -d "$_dm_src/$_dm_pkg" ] && _dm_hit=1
    if [ -z "$_dm_hit" ]; then
      for _dm_d in "$_dm_src/$_dm_pkg".* "$_dm_src/$_dm_pkg"#*; do
        [ -d "$_dm_d" ] && { _dm_hit=1; break; }
      done
    fi
    if [ -z "$_dm_hit" ]; then
      for _dm_d in "$_dm_src"/*和*; do
        [ -d "$_dm_d" ] || continue
        case "${_dm_d##*/}" in
          "$_dm_pkg"和*|*和"$_dm_pkg"|*和"$_dm_pkg"和*)
            _dm_hit=1
            break
            ;;
        esac
      done
    fi
    [ -n "$_dm_hit" ] && printf '%s\n' "$_dm_pkg" >> "$_dm_tmpdir/want"
  done < "$_dm_pkgs"

  if [ -s "$_dm_tmpdir/want" ]; then
    sort -u "$_dm_tmpdir/want" > "$_dm_tmpdir/want.u" \
      && mv -f "$_dm_tmpdir/want.u" "$_dm_tmpdir/want"
    # 2) 减去 XML 里已有的包名，得到真正需要追加的条目
    sed -n 's/.*package="\([^"]*\)".*/\1/p' "$_dm_xml" | sort -u > "$_dm_tmpdir/have"
    grep -F -x -v -f "$_dm_tmpdir/have" "$_dm_tmpdir/want" > "$_dm_tmpdir/add" 2>/dev/null
  fi

  if [ -s "$_dm_tmpdir/add" ]; then
    # 3) 在 </packageInfo> 前插入，完成后写回原文件（保留 inode 与权限）
    _dm_n=0
    _dm_done=0
    while IFS= read -r _dm_line || [ -n "$_dm_line" ]; do
      case "$_dm_line" in
        *"</packageInfo>"*)
          if [ "$_dm_done" = 0 ]; then
            while IFS= read -r _dm_pkg; do
              printf '    <item package="%s"/>\n' "$_dm_pkg"
              _dm_n=$((_dm_n + 1))
            done < "$_dm_tmpdir/add"
            _dm_done=1
          fi
          ;;
      esac
      printf '%s\n' "$_dm_line"
    done < "$_dm_xml" > "$_dm_tmpdir/new" && cat "$_dm_tmpdir/new" > "$_dm_xml"
    [ "$_dm_n" -gt 0 ] && _sync_msg "- 已按需补充图标映射 $_dm_n 个"
  fi

  rm -rf "$_dm_tmpdir"
  return 0
}

# 仓库把逐字节相同的图标收敛到了 dedupe_blobs/，这里按清单复制回各应用目录。
# 只处理目标目录已存在的应用（解压阶段已按已安装应用过滤）。
fill_dedupe_icons() {
  _fd_src=$1
  _fd_list=$2
  _fd_blobs=$3

  if [ ! -f "$_fd_list" ]; then
    _sync_msg "! 缺少去重清单：$_fd_list"
    return 0
  fi
  if [ ! -d "$_fd_blobs" ]; then
    _sync_msg "! 缺少去重 blob 目录：$_fd_blobs"
    return 0
  fi

  _fd_n=0
  while read -r _fd_rel _fd_blob; do
    [ -n "$_fd_rel" ] || continue
    _fd_dst="$_fd_src/$_fd_rel"
    [ -f "$_fd_dst" ] && continue
    [ -d "${_fd_dst%/*}" ] || continue
    [ -f "$_fd_blobs/$_fd_blob" ] || continue
    cp -f "$_fd_blobs/$_fd_blob" "$_fd_dst" 2>/dev/null && _fd_n=$((_fd_n + 1))
  done < "$_fd_list"

  [ "$_fd_n" -gt 0 ] && _sync_msg "- 已补回共享图标 $_fd_n 个"
  return 0
}

# 删除适配后，安装/开机会清掉 /data/oplus/uxicons 里遗留的旧目录。
# 如果源目录里又出现了该目录（重新适配），则跳过，避免误删新图标。
purge_removed_icons() {
  _pr_src=$1
  _pr_list=$2
  _pr_dst=$3

  [ -f "$_pr_list" ] || return 0

  _pr_n=0
  while IFS= read -r _pr_rel; do
    [ -n "$_pr_rel" ] || continue
    case "$_pr_rel" in
      '#'*) continue ;;
      *..*|/*) continue ;;
    esac
    [ -e "$_pr_src/$_pr_rel" ] && continue
    [ -e "$_pr_dst/$_pr_rel" ] || continue
    rm -rf "$_pr_dst/$_pr_rel" && _pr_n=$((_pr_n + 1))
  done < "$_pr_list"

  [ "$_pr_n" -gt 0 ] && _sync_msg "- 已清理遗留图标 $_pr_n 个"
  return 0
}

# 找到可用的 unzip（安装阶段在安装器 PATH 里，开机阶段回退到 KernelSU 自带 busybox）
_sync_unzip() {
  if command -v unzip >/dev/null 2>&1; then
    echo unzip
    return 0
  fi
  for _bb in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
    if [ -x "$_bb" ]; then
      echo "$_bb unzip"
      return 0
    fi
  done
  return 1
}

# 计算 sha256，安装环境里可能只有 busybox/toybox
_sync_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" 2>/dev/null | cut -d' ' -f1
    return 0
  fi
  for _sh_bb in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
    [ -x "$_sh_bb" ] || continue
    "$_sh_bb" sha256sum "$1" 2>/dev/null | cut -d' ' -f1
    return 0
  done
  toybox sha256sum "$1" 2>/dev/null | cut -d' ' -f1
}

# 读取远端文件大小，用于进度显示；取不到时返回空
_sync_content_length() {
  if command -v curl >/dev/null 2>&1; then
    curl -sIL --connect-timeout 10 "$1" 2>/dev/null \
      | sed -n 's/^[Cc]ontent-[Ll]ength: *//p' | tr -d '\r' | tail -n 1
  fi
}

# 输出下载进度：总大小已知时显示进度条，否则每 10 MB 提示一次
_sync_dl_progress() {
  [ -f "$_dl_part" ] || return 0
  _dp_now=$(wc -c < "$_dl_part" 2>/dev/null | tr -d ' ')
  [ -n "$_dp_now" ] || return 0
  _dp_mb=$((_dp_now / 1048576))

  if [ "${_dl_total:-0}" -gt 0 ]; then
    _dp_pct=$((_dp_now * 100 / _dl_total))
    [ "$_dp_pct" -gt 100 ] && _dp_pct=100
    [ "$_dp_pct" -lt $((_dl_last_pct + 10)) ] && return 0
    _dl_last_pct=$_dp_pct

    _dp_bar=
    _dp_i=0
    while [ "$_dp_i" -lt 10 ]; do
      if [ "$_dp_i" -lt $((_dp_pct / 10)) ]; then
        _dp_bar="${_dp_bar}#"
      else
        _dp_bar="${_dp_bar}-"
      fi
      _dp_i=$((_dp_i + 1))
    done
    _sync_msg "- 下载中 [$_dp_bar] ${_dp_pct}%（${_dp_mb} MB / $((_dl_total / 1048576)) MB）"
    return 0
  fi

  [ "$_dp_mb" -lt $((_dl_last_mb + 10)) ] && return 0
  _dl_last_mb=$_dp_mb
  _sync_msg "- 已下载 ${_dp_mb} MB"
}

# 下载一次（后台下载并轮询进度），成功返回 0
_sync_dl_once() {
  _do_url=$1
  _do_dst=$2
  _do_status="$_do_dst.status"
  rm -f "$_do_dst" "$_do_status"
  _dl_last_pct=-10
  _dl_last_mb=-10

  (
    _do_rc=1
    if command -v curl >/dev/null 2>&1; then
      # 60 秒内平均速度低于 1 KB/s 视为卡死，避免 WebUI 永远停在 0%
      curl -fL -sS --connect-timeout 15 --speed-limit 1024 --speed-time 60 \
        --max-time 3600 -o "$_do_dst" "$_do_url" && _do_rc=0
    fi
    if [ "$_do_rc" -ne 0 ] && command -v wget >/dev/null 2>&1; then
      rm -f "$_do_dst"
      wget -q -T 60 -O "$_do_dst" "$_do_url" && _do_rc=0
    fi
    if [ "$_do_rc" -ne 0 ]; then
      _do_bb=
      for _do_cand in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
        [ -x "$_do_cand" ] && { _do_bb=$_do_cand; break; }
      done
      if [ -n "$_do_bb" ]; then
        rm -f "$_do_dst"
        "$_do_bb" wget -q -T 60 -O "$_do_dst" "$_do_url" && _do_rc=0
      elif command -v toybox >/dev/null 2>&1; then
        rm -f "$_do_dst"
        toybox wget -q -O "$_do_dst" "$_do_url" && _do_rc=0
      fi
    fi
    echo "$_do_rc" > "$_do_status"
  ) &
  _do_pid=$!

  while [ ! -f "$_do_status" ]; do
    sleep 2
    _sync_dl_progress
  done
  wait "$_do_pid" 2>/dev/null
  _do_code=$(cat "$_do_status" 2>/dev/null)
  rm -f "$_do_status"
  _sync_dl_progress

  [ "$_do_code" = 0 ] && [ -s "$_do_dst" ]
}

# 下载文件并按 sha256 校验；$3 为空时跳过校验。
# 首次失败后最多重试 5 次，间隔按指数退避：2、4、8、16、32 秒。
download_file() {
  _dl_url=$1
  _dl_dst=$2
  _dl_sum=${3:-}
  _dl_part="$_dl_dst.part"

  _dl_total=$(_sync_content_length "$_dl_url")
  case "$_dl_total" in
    ''|*[!0-9]*) _dl_total=0 ;;
  esac

  _dl_retry=0
  while :; do
    rm -f "$_dl_part"
    if _sync_dl_once "$_dl_url" "$_dl_part"; then
      if [ -z "$_dl_sum" ] || [ "$(_sync_sha256 "$_dl_part")" = "$_dl_sum" ]; then
        mv -f "$_dl_part" "$_dl_dst"
        _dl_size=$(wc -c < "$_dl_dst" 2>/dev/null | tr -d ' ')
        _sync_msg "- 图标素材下载完成（$(( ${_dl_size:-0} / 1048576 )) MB）"
        return 0
      fi
      _sync_msg "! 图标素材校验失败（sha256 不匹配）"
    else
      _sync_msg "! 图标素材下载失败"
    fi

    if [ "$_dl_retry" -ge 5 ]; then
      rm -f "$_dl_part"
      return 1
    fi
    _dl_retry=$((_dl_retry + 1))
    _dl_sleep=$((1 << _dl_retry))
    _sync_msg "- ${_dl_sleep} 秒后重试（第 ${_dl_retry}/5 次重试）"
    sleep "$_dl_sleep"
  done
}

# 通用下载询问：音量上 = 下载，音量下 = 跳过，超时按默认值
# $1: 默认值 yes|no   $2: 临时文件路径   $3: 超时秒数（默认 10）
# 返回 0 = 下载，1 = 跳过
ask_download() {
  _ak_def=$1
  _ak_out=$2
  _ak_to=${3:-10}
  if ! command -v getevent >/dev/null 2>&1; then
    [ "$_ak_def" = yes ]
    return
  fi

  rm -f "$_ak_out"
  (
    _ak_i=0
    while [ "$_ak_i" -lt 30 ]; do
      _ak_ev=$(getevent -qlc 1 2>/dev/null)
      case "$_ak_ev" in
        *KEY_VOLUMEUP*DOWN*)   printf '1\n' > "$_ak_out"; break ;;
        *KEY_VOLUMEDOWN*DOWN*) printf '0\n' > "$_ak_out"; break ;;
      esac
      _ak_i=$((_ak_i + 1))
    done
  ) &
  _ak_pid=$!
  _ak_wait=0
  while [ "$_ak_wait" -lt "$_ak_to" ] && [ ! -f "$_ak_out" ]; do
    sleep 1
    _ak_wait=$((_ak_wait + 1))
  done
  kill "$_ak_pid" 2>/dev/null
  wait "$_ak_pid" 2>/dev/null
  _ak_v=$(cat "$_ak_out" 2>/dev/null)
  rm -f "$_ak_out"

  case "$_ak_v" in
    1) return 0 ;;
    0) return 1 ;;
    *) [ "$_ak_def" = yes ] ;;
  esac
}

# 读取 /data/adb/ColorOSPerfectIcon.conf 中的开关；只输出 0/1，没有配置时输出空
# $1: 键名（ICONS / MORPH）
conf_choice() {
  _cc_f=/data/adb/ColorOSPerfectIcon.conf
  [ -f "$_cc_f" ] || { printf '\n'; return 0; }
  sed -n "s/^$1=//p" "$_cc_f" | head -n 1 | tr -d ' \r\n'
}

# 选「不要异形」时清掉设备上已同步的异形文件；只作用于目标根目录下的应用子目录
purge_morph_icons() {
  _pg_dst=$1
  [ -d "$_pg_dst" ] || return 0
  _pg_n=0
  for _pg_d in "$_pg_dst"/*; do
    [ -d "$_pg_d" ] || continue
    for _pg_f in "$_pg_d"/*_1x2.png "$_pg_d"/*_2x1.png "$_pg_d"/*_2x2.png; do
      [ -f "$_pg_f" ] || continue
      rm -f "$_pg_f" && _pg_n=$((_pg_n + 1))
    done
  done
  rm -f "$_pg_dst/morph_icons_whitelist.xml"
  [ "$_pg_n" -gt 0 ] && _sync_msg "- 已清理异形图标 $_pg_n 个"
  return 0
}

# 解析包名列表：优先使用调用方缓存的列表文件；否则自己取（incremental 重试等待 pm 就绪）
# 结果：_pkgfile 为列表文件，_own_pkgfile=1 表示需要调用方负责清理
_sync_resolve_pkgs() {
  _given=$1
  _r_dst=$2
  _r_mode=$3

  if [ -n "$_given" ] && [ -e "$_given" ]; then
    _pkgfile=$_given
    _own_pkgfile=0
    return 0
  fi

  _pkgfile="$_r_dst/.pm-list.$$"
  _own_pkgfile=1
  _sync_packages > "$_pkgfile"

  if [ "$_r_mode" = incremental ]; then
    _r_retry=0
    while [ ! -s "$_pkgfile" ] && [ "$_r_retry" -lt 3 ]; do
      sleep 5
      _sync_packages > "$_pkgfile"
      _r_retry=$((_r_retry + 1))
    done
  fi

  return 0
}

# 从 icons.zip 里按已安装应用的包名解出图标目录
extract_icons() {
  _arc=$1
  _dst=$2
  _mode=${3:-full}
  _given=${4:-}
  _quiet=${5:-0}
  # 本次实际解压的应用数，供调用方判断是否需要补回 rec_night
  _sync_extracted=0

  if [ ! -f "$_arc" ]; then
    _sync_msg "! 图标归档不存在：$_arc"
    return 1
  fi
  mkdir -p "$_dst" || { _sync_msg "! 无法创建目录：$_dst"; return 1; }

  _uz=$(_sync_unzip)
  if [ -z "$_uz" ]; then
    _sync_msg "! 未找到 unzip，无法解压图标归档"
    return 1
  fi

  _sync_resolve_pkgs "$_given" "$_dst" "$_mode"

  if [ ! -s "$_pkgfile" ]; then
    [ "$_own_pkgfile" = 1 ] && rm -f "$_pkgfile"
    if [ "$_mode" = incremental ]; then
      _sync_msg "! 暂未获取到应用列表，跳过本次图标解压"
      return 0
    fi
    _sync_msg "! 获取应用列表失败，回退为解压全部图标"
    $_uz -o -d "$_dst" "$_arc" >/dev/null 2>&1
    _sync_extracted=1
    return 0
  fi

  _cnt=0
  set --
  while IFS= read -r _pkg; do
    [ -n "$_pkg" ] || continue

    if [ "$_mode" = incremental ]; then
      # 已有对应目录的应用不再重复解压
      _has=
      for _e in "$_dst/$_pkg" "$_dst/$_pkg".* "$_dst/$_pkg"#*; do
        [ -e "$_e" ] && { _has=1; break; }
      done
      [ -n "$_has" ] && continue
    fi

    # 一个模式覆盖：包名目录、包名.Activity 目录、包名#Activity 目录，
    # 以及 “包名A和包名B” 这类合并目录（两侧任一半安装都能命中）
    set -- "$@" "*$_pkg*/*"
    _cnt=$((_cnt + 1))
  done < "$_pkgfile"

  [ "$_own_pkgfile" = 1 ] && rm -f "$_pkgfile"

  if [ "$_cnt" -eq 0 ]; then
    _sync_msg "- 没有需要解压图标的应用"
    return 0
  fi

  # 一次 unzip 解出全部命中的目录，避免逐个应用起进程
  $_uz -o -d "$_dst" "$_arc" "$@" >/dev/null 2>&1
  _sync_extracted=$_cnt

  [ "$_quiet" = 1 ] || _sync_msg "- 已为 $_cnt 个应用解压图标"
}

sync_icons() {
  _src=$1
  _dst=$2
  _mode=${3:-full}
  _given=${4:-}

  if [ ! -d "$_src" ]; then
    _sync_msg "! 图标源目录不存在：$_src"
    return 1
  fi
  mkdir -p "$_dst" || { _sync_msg "! 无法创建目录：$_dst"; return 1; }

  # 全量模式：源目录在解压阶段已按已安装应用过滤，整目录一次复制即可
  if [ "$_mode" = full ]; then
    _n=0
    for _d in "$_src"/*; do
      [ -d "$_d" ] && _n=$((_n + 1))
    done
    _sync_do_copy "$_src" "$_dst"
    _sync_set_perm "$_src" "$_dst"
    _sync_msg "- 图标同步完成：新增 $_n 个"
    return 0
  fi

  _copied=0
  _kept=0
  _hash=0
  _newdirs=

  _sync_resolve_pkgs "$_given" "$_dst" "$_mode"

  if [ ! -s "$_pkgfile" ]; then
    [ "$_own_pkgfile" = 1 ] && rm -f "$_pkgfile"
    _sync_msg "! 暂未获取到应用列表，跳过本次同步"
    return 0
  fi

  while IFS= read -r _pkg; do
    [ -n "$_pkg" ] || continue

    # 1) 目录名就是包名
    if [ -d "$_src/$_pkg" ]; then
      if [ -d "$_dst/$_pkg" ]; then
        _kept=$((_kept + 1))
      else
        _sync_do_copy "$_src/$_pkg" "$_dst/$_pkg" && {
          _copied=$((_copied + 1))
          _newdirs="$_newdirs $_dst/$_pkg"
        }
      fi
    fi

    # 2) 目录名是“包名 + Activity”，例如 com.xt.retouch.uilauncher.LaunchActivity
    for _d in "$_src/$_pkg".*; do
      [ -d "$_d" ] || continue
      _n=${_d##*/}
      if [ -d "$_dst/$_n" ]; then
        _kept=$((_kept + 1))
      else
        _sync_do_copy "$_d" "$_dst/$_n" && {
          _copied=$((_copied + 1))
          _newdirs="$_newdirs $_dst/$_n"
        }
      fi
    done
  done < "$_pkgfile"

  # 3) 一个目录同时对应多个包名，例如 A和B
  for _d in "$_src"/*和*; do
    [ -d "$_d" ] || continue
    _n=${_d##*/}
    _a=${_n%%和*}
    _b=${_n#*和}
    if grep -qxF "$_a" "$_pkgfile" || grep -qxF "$_b" "$_pkgfile"; then
      if [ -d "$_dst/$_n" ]; then
        _kept=$((_kept + 1))
      else
        _sync_do_copy "$_d" "$_dst/$_n" && {
          _copied=$((_copied + 1))
          _newdirs="$_newdirs $_dst/$_n"
        }
      fi
    fi
  done

  # 4) plus.H* 是主题商店资源 ID，无法映射到包名，跳过
  for _d in "$_src"/plus.*; do
    [ -d "$_d" ] && _hash=$((_hash + 1))
  done

  [ "$_own_pkgfile" = 1 ] && rm -f "$_pkgfile"

  # 只给本次新增的目录设置权限
  [ -n "$_newdirs" ] && chmod -R 0777 $_newdirs 2>/dev/null

  _sync_msg "- 图标同步完成：新增 $_copied 个，已存在 $_kept 个，跳过哈希目录 $_hash 个"
}
