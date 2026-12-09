# ColorOS17 完美图标

![仓库体积](https://img.shields.io/github/repo-size/imRoxy2222/ColorOS17PerfectIcon)

为 ColorOS 补充第三方应用图标的 Magisk 模块，附带一个 Android 应用，导入模块 zip 后
即可查看哪些应用已适配 / 未适配，并把手机上现有的图标素材导出成 zip，方便补做缺失的图标。

图标来源：上游模块 ColorOS16 完美图标 V16.2.8（作者：酷安 @眩晕丶 / @ZuyQA），
本项目在其基础上继续维护，新增适配应用、重做了配套应用，并做了体积收敛。

## 功能

- **模块**：把图标素材同步到 `/data/oplus/uxicons/`，让桌面用 ART+ 重绘的图标生效，
  包含 1×1 与 1×2 / 2×1 / 2×2 大图标、暗色前景、单色图标。
- **仅经典风格**：只保留经典风格素材（`recbg` / `recfg` / `rec_night` 及大图标、
  `monochrome`、`art_off` 等）；`nsd` / `day` / `peb` / `mat` / `outline` 等整图风格已移除。
- **按需同步**：安装和开机只处理本机已安装的应用，不把全部素材写入 `/data`。
- **重复素材收敛**：`rec_night` 与 `recfg` 相同时由脚本在安装/开机时复制；
  其他逐字节相同的 PNG 收敛到 `dedupe_blobs/`，通过 `dedupe.list` 还原。
- **按需 RRO**：`overlay/` 里的静态 RRO 只在目标应用已安装时注入。
- **应用（`ColorOS17PerfectIcon.apk`）**：导入打包好的模块 zip，按 zip 内是否包含该包名标记
  「已适配 / 未适配」，支持筛选、搜索、多选导出（含分层素材、原始 APK 素材和一份
  说明生成暗色图标的 `README.md`）。

两种状态的含义：

| 状态 | 含义 |
| --- | --- |
| 已适配 | 导入的模块 zip 里有该包名的图标目录，暗色下桌面会换成模块里的素材 |
| 未适配 | 模块 zip 里没有该包名，暗色下仍是原来的图标 |

判定细节见 [适配状态判断](doc/适配状态判断.md)。

## 仓库结构

```text
ColorOS17PerfectIcon/
├── .github/workflows/          # 稳定版发布、图标包预发布、自动打 tag
├── module.prop                 # 模块信息
├── module.yaml                 # KernelSU Modules 展示元数据
├── customize.sh                # 安装：解压已安装应用图标 → 还原共享素材 → 同步 → 清理已删除适配
├── post-fs-data.sh             # 开机早期：绑定主题目录，按需注入静态 RRO
├── service.sh                  # 开机：增量同步新安装的应用，并清理 removed.list
├── uninstall.sh                # 卸载：用 uxicons.zip 重置 /data/oplus/uxicons
├── icon_sync.sh                # 安装/开机共用的同步、还原、清理函数
├── action.sh                   # 模块操作按钮：打开项目主页
├── webui.sh                    # WebUI 后端：状态查询、补装/更新图标库、手动同步、重启桌面
├── labels.dex                  # WebUI 应用名解析：app_process 输出「包名 → 应用名」
├── webroot/                    # KernelSU WebUI 页面（M3E 风格，底部标签栏）
│   ├── index.html              # 骨架：顶部状态 + 视图容器 + 底部导航
│   ├── app.css                 # 全部样式
│   ├── app.js                  # 状态查询、安装/同步、列表渲染
│   └── views/                  # 各标签页内容
│       ├── lib.html            # 图标库：图标包更新、安装与同步
│       ├── status.html         # 适配状态：搜索/筛选/列表
│       └── gen.html            # 生成异形图标（实验占位）
├── dedupe.list                 # 共享图标清单：目标路径 → dedupe_blobs/<md5>.png
├── dedupe_blobs/               # 去重后保留的唯一 PNG
├── removed.list                # 已删除适配的目录名，安装/开机时从设备清理
├── uxicons.zip                 # 卸载时恢复 /data/oplus/uxicons 的备份，只在卸载时用
├── overlay/                    # 静态 RRO（activity-alias 等场景）
│   ├── targets.txt             # RRO 名 → 目标包名
│   └── *.apk.bin
├── script/                     # Python 脚本
│   ├── 打包成magisk模块.py      # 打包模块 zip（图标归档可外置为安装时下载）
│   ├── 生成图标去重清单.py      # 收敛重复 PNG，维护 dedupe.list / night_fill.list
│   ├── 删除图标适配.py          # 删除某个应用的适配并登记到 removed.list
│   ├── 检查图标适配.py          # 检查素材目录是否已登记到各 XML
│   ├── LabelDump.java          # labels.dex 源码：解析应用名，编译方法见文件头
│   └── 推送到手机.py            # 打包后通过 adb 推送到手机 Download
├── my_product/media/theme/     # 模块主体
│   ├── allApps.xml             # 图标名 ↔ 包名 映射
│   ├── drawableMapping.xml     # 重绘包名清单，安装/开机时按已安装应用自动补齐
│   ├── icon_version.xml        # uxicons 资源版本
│   └── uxicons/
│       ├── night_fill.list     # rec_night ← 同目录 recfg 的还原清单
│       └── hdpi/               # 图标素材，一个包名一个目录
│           ├── morph_icons_whitelist.xml
│           └── <包名>/{recbg,recfg,rec_night,monochrome,...}.png
├── code/                       # Android 应用（Kotlin + Compose + Miuix）
└── doc/                        # 文档
```

`dist/`、`build/` 是构建产物，不参与版本管理。

## 安装模块

从 [Releases](../../releases) 下载 `ColorOS17PerfectIcon_<提交数>_apps<应用数>.zip`，
在 Magisk / KernelSU 里刷入后重启。首次安装约 1-5 分钟，安装脚本只把**手机上已安装应用**
的图标复制到 `/data/oplus/uxicons/`，开机时会再增量同步一次。

> 为满足 KernelSU Modules 的 100 MiB 限制，模块 zip 约 40 MB，图标素材在**安装时**从同版本
> Release 下载并校验 sha256，所以安装过程需要联网：
>
> - 主图标库 `ColorOSPerfectIcon-icons.bin`（约 111 MB）：**默认下载**，选「跳过」则不装任何素材，
>   沿用手机上已有的 `/data/oplus/uxicons`；
> - 异形图标库 `ColorOSPerfectIcon-morph.bin`（约 57 MB，1x2/2x1/2x2 大图标与变形白名单）：**默认跳过**。
>
> 两段询问都用音量键：**音量上 = 下载，音量下 = 跳过**，10 秒无操作按各自默认值处理。
> 也可以事先在 `/data/adb/ColorOSPerfectIcon.conf` 写入 `ICONS=0|1`、`MORPH=0|1` 跳过对应询问。
> 本模块也已上架 KernelSU Modules 仓库，可直接在 KernelSU 管理器中安装。

**WebUI（KernelSU）**：模块卡片上的「打开」按钮会进入 M3E 风格页面，可随时：

- **检查并更新图标包**：图标包单独走预发布频道，有新图标时页面会提示；点「更新图标包」
  会下载、校验并全量同步，**不刷模块、不重启手机**；
- 补装主图标库 / 异形图标库（安装时选了跳过也能补，装完自动全量同步并重启桌面）；
- 新装应用后点「增量同步」或「全量同步」，再点「重启桌面」，不用重启手机；
- 查看每个已安装应用的适配状态：亮色、暗色、异形素材是否在库内，以及本机是否已同步。

- 覆盖安装即可升级，无需先卸载；`removed.list` 中的旧适配会在安装/开机时清理。
- `uxicons.zip` 是卸载备份，不要删除；卸载模块时会用它重置 `/data/oplus/uxicons`。
- 桌面仍显示旧图标时，重启桌面或手机；确认系统桌面已获得 ROOT 权限、图标风格为「经典」、
  ART+ 图标已开启。

模块更新与图标包更新是两条频道：

- `updateJson` 指向 `releases/latest/download/update.json`，只有**正式版模块**发版时才会提示更新；
- 图标包以 `iconpack-*` 预发布发布，不影响 `releases/latest`，因此 KernelSU 不会提示模块更新，
  由 WebUI 单独提示并更新。

## 文档

| 文档 | 内容 |
| --- | --- |
| [新增适配软件](doc/新增适配软件.md) | 给一个新应用补图标：需要放哪些 PNG、要同步修改哪些 XML、如何收敛重复素材与验证 |
| [删除适配](doc/删除适配.md) | 删除某个应用的适配：仓库清理、设备清理、`removed.list` 与重新适配 |
| [利用配套软件快速适配](doc/利用配套软件快速适配部分应用.md) | 在配套软件里导出未适配应用的原始素材，交给 AI 快速补图标 |
| [PR 提交规则](doc/PR提交规则.md) | 提交粒度、检查脚本、1×1 亮暗素材要求与图标质量规范 |
| [适配状态判断](doc/适配状态判断.md) | 如何从导入的模块 zip 判断「已适配 / 未适配」、支持的打包布局、已知局限 |
| [图标规范](doc/图标规范.md) | `recbg` / `recfg` / `rec_night` / `monochrome` 及各尺寸的完整说明 |
| [闲鱼图标特例与静态 RRO 方案](doc/闲鱼图标特例与静态RRO方案.md) | `activity-alias` 入口导致常规素材无效的原因，以及按需注入静态 RRO 的做法与复用步骤 |
| [发布流程](doc/发布流程.md) | 打数字 tag 自动发布模块、图标外置下载与本地构建说明 |

## 构建

应用（需要 JDK 17 + Android SDK 36）：

```bash
cd code
./gradlew :app:assembleRelease     # 无签名配置时产出未签名包，CI 里会自动签名
```

模块：

```bash
python3 script/打包成magisk模块.py              # 输出 dist/ColorOSPerfectIcon-<commit数>.zip（内置图标）
python3 script/打包成magisk模块.py -o out.zip   # 指定输出
python3 script/打包成magisk模块.py --split --payload icons.bin --tag <tag> -o out.zip
                                                # 图标外置，安装时下载（CI 发布用）
python3 script/推送到手机.py                    # 打包并 adb 推送到手机 Download
```

新增或修改图标后，先收敛重复素材并检查登记：

```bash
python3 script/生成图标去重清单.py --dry-run
python3 script/生成图标去重清单.py
python3 script/检查图标适配.py --assets --pkg <包名关键词>
```

Release 产物名与本地打包不同，统一为 `ColorOS17PerfectIcon_<提交数>_apps<应用数>.zip`，
由 [发布流程](doc/发布流程.md) 中的 GitHub Actions 生成。

## 致谢

- [AppMarket](https://gitlab.com/FengGuan/AppMarket)：`script/自动爬取排行榜应用图标.py` 的榜单接口与签名协议参考该项目实现。
- [colorosicons](https://github.com/zopulus/colorosicons)：`script/iconforge` 参考该项目实现。

## 许可证

[MIT](LICENSE)
