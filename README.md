<p align="center"><img src="assets/icon.png" width="120" alt="Mi2Apple" /></p>

# Mi2Apple

**小米动态照片 → Apple 实况照片** · macOS 命令行工具 · [MIT](LICENSE)

[下载源码](https://github.com/Bot1822/Mi2Apple/releases/latest) · [反馈问题](https://github.com/Bot1822/Mi2Apple/issues)

在 Mac 上使用 ADB 盘点小米手机的共享媒体，保存选定的原文件，把支持的 JPEG 动态照片转换成 Apple 实况照片，再通过 PhotoKit 写入独立相簿并回读校验。只有 `add` 会向「照片」图库新增内容。系统照片图库开启 iCloud 照片时，新增项目会随图库同步。

> [!IMPORTANT]
> **建议先把小米相册云同步改为「保留原片」，等原片全部下载完成，再开始迁移。**
>
> 在小米手机打开「相册 → 设置 → 相册云同步 → 存储方案」，将「优化存储空间」切换为「保留原片」。不同系统版本的入口可能略有差异。先确认手机有足够空间，连接稳定的 Wi-Fi 并接上电源。此设置可能下载整个图库，电脑上的日期筛选不会限制手机的下载范围。
>
> 能打开大图、长按能播放、显示同步完成，都不能单独证明本地已存有原件。切换前可以先做一次只读扫描，保存预览图里的原件指纹，下载后再比对。已经开始下载也可以立即留一份快照。**不要为获取指纹主动清理已经下载的原件。**

[Agent 使用约定](AGENTS.md) · [自动核验原件](#自动核验原件)

Agent 可先执行 `python3 mi2apple.py describe --json` 查看各命令的用法和读写范围。所有命令都支持 `--json`，只输出脱敏汇总。`ok: true` 表示命令执行成功。请检查 `originals` 返回的 `result.counts` 和 `result.next_actions`，遇到 `rescan_after_download` 时先等下载完成，再用新目录复查。

## 使用条件

- macOS，Xcode Command Line Tools 中的 Swift 编译器，Python 3.11 或更高，adb、ffmpeg 和 ffprobe。在 Apple Silicon Mac 上测试过。
- 在项目目录下运行。使用数据线接入一台授权 USB 调试的 Android 手机。无需 Root、模拟点击或网页登录。工具不会修改手机，也不会主动下载小米云原件。
- 首次导入时本地生成的 Mi2Apple 应用会申请照片读写权限，用于查找现有相簿、导入和校验。macOS 重新签名后可能再次询问。
- 原件、相册目录、拍摄时间和导入记录属于私人内容。使用 `private/` 保存，不要分发这个目录。批次中的路径是绝对路径，请勿移动已准备好的批次。

## 安装和检查

解压发布包后，在终端进入含有 `mi2apple.py` 的目录。也可以直接克隆仓库。

```sh
git clone https://github.com/Bot1822/Mi2Apple.git
cd Mi2Apple
```

如果尚未安装依赖，可用下面的命令。首次安装命令行开发工具时先等系统安装完成。已有相应依赖可跳过。

```sh
xcode-select --install
# 以下两行使用 Homebrew
brew install python ffmpeg
brew install --cask android-platform-tools
```

```sh
python3 --version
python3 mi2apple.py doctor
```

工具只使用 Python 标准库。doctor 会在本机构建 Swift 辅助程序，检查图标与本地签名，不会访问图库。首次使用先选少量样本，保留手机原件并单独备份。系统「照片」会记录导入日期，且可能显示「从 Mi2Apple 保存」。按拍摄日期排序可查看原时间线。

## 自动核验原件

如果希望核验云端原件，可以用下面的流程替代第 1 步中的扫描。保留每次的快照，后续补下载时可重复传入多个 `--baseline`。

```sh
# 下载前留底。如果原片已经全部下载，且没有旧快照，可跳过此命令。
python3 mi2apple.py scan private/before.json --json

# 切换「保留原片」，等待手机完成下载，再核验
python3 mi2apple.py originals private/audit --baseline private/before.json --json
python3 mi2apple.py plan private/after-plan --snapshot private/audit/snapshot.json --json
```

没有历史快照时去掉 `--baseline private/before.json`，仍可筛查当前文件中的预览标记。手机模式先读文件头，再对与原件引用同名主干的候选计算摘要。加 `--all-files` 可查找改名的原件，会在手机端读取更多数据。核验单独导出的 Mac 文件夹时使用 `--folder /path/to/originals`，无需连接手机。输出目录应放在原片目录之外。

| 状态 | 判定依据 | 如何处理 |
|---|---|---|
| `verified` | 文件内容 SHA-1 与小米预览图记录的原件引用一致 | 可进入下一步格式与实况校验 |
| `preview` | 当前文件仍带有小米原件引用标记，疑似预览版 | 等待下载，必要时在手机上选择「下载原文件」 |
| `unverified` | 缺少能证明原件身份的匹配证据 | 可能本来就是原片，不能按此状态认定为缩略图 |
| `mismatch` | 原路径已有其他内容，与留存指纹不符 | 保留两个版本，核对编辑和改名情况 |
| `review` | 文件异常、读取失败或核验期间发生变化 | 待下载稳定后复查 |

`summary.json` 中 `counts` 按当前文件计数，`references` 按不同原件指纹计数，不能混用。每种状态都有独立的路径清单。只接受匹配原件时，从 `verified.txt` 选取少量路径保存到 `private/selection.txt`，执行以下命令。

```sh
python3 mi2apple.py prepare private/strict-batch --snapshot private/audit/snapshot.json --verified-only --list private/selection.txt --json
```

严格模式会在从手机复制后再次核对原件摘要。核验基于本地文件和历史引用，无法保证小米云账号里所有文件都已下载，无法证明没有旧指纹的照片曾经上传过云端，也不能证明动态图一定可用。Mac 目录核验报告不用于手机导入。

## 1. 扫描与整理

在手机相册完成所需原文件下载后运行。下载期间扫描得到的是中间状态。更换快照文件名和输出目录可以保留历史。

```sh
adb devices -l
python3 mi2apple.py scan private/next.json
python3 mi2apple.py plan private/next-plan --snapshot private/next.json
```

默认包含所有日期。要按日期筛选，请在 plan 和 prepare 中都传入 `--since YYYY-MM-DD`，以 Mac 本地时区为准，包含起始日。重做迁移清单时，可以追加一个或多个 `--exclude-verified private/batch01`。工具检查已验证批次中同路径文件的手机端 SHA-256，匹配的项目归到「已校验导入」。

查看生成的 summary.md、plan.json 以及分组路径清单。动态候选数与状态列重叠。扫描覆盖 MediaStore 共享媒体索引，无法枚举仅云端、私密或未被索引的文件，也不能据此推断所有相册关系。云端引用按 JPEG 中的小米 sha1 字段识别，支持缺少 ext 的引用。没有标记仅表示本地候选，无法证明它与云端字节相同。多选菜单不一定支持下载，单张大图的「更多 → 下载原文件」已验证可用。云端恢复可能将 JPG 预览改为 MP4 或改名，下载结束要重扫。

## 2. 准备一小批

将「本地候选.txt」中要处理的行选入文件，每行一个手机相对路径，保留目录。下面的示例仅准备前 3 条，不会写入照片图库。

```sh
head -n 3 private/next-plan/本地候选.txt > private/selection.txt
python3 mi2apple.py prepare private/batch01 --snapshot private/next.json --list private/selection.txt
```

也可以用 `python3 mi2apple.py prepare private/batch02 --snapshot private/next.json DCIM/Camera/example.jpg` 指定文件。默认单批上限 30，可用 `--limit` 调整。按来源目录拆分批次并指定相簿名可以保留分组。同名文件需分批并使用不同相簿。当前没有自动重建小米相册层级的功能。

准备阶段使用 adb pull -a 保留原件和修改时间，并比对手机和 Mac 文件摘要。原件保存在 originals，转换副本保存在 pairs。只有整批准备通过才会生成 batch.json。若源文件变化或发现异常，保留已复制文件，重新扫描后使用新目录准备。已有目录不会覆盖。

## 3. 明确导入并校验

确认批次内容后执行。选择独立相簿，避免与原有文件同名。不要并发导入。

```sh
python3 mi2apple.py add private/batch01 --album 'Mi2Apple Demo'
python3 mi2apple.py verify private/batch01 --album 'Mi2Apple Demo'
```

导入事务和事后校验是两个步骤。若回读失败，请先对同一相簿执行 verify，不要换名重试。工具会按目标相簿内的原文件名查找已有资源，再核对文件摘要。已校验记录保存在 private/verified.jsonl，重复提交同一批次只回读。跨批次同内容会被拦截，不能自动识别此前通过其他方式导入到其他相簿的副本。不要删除导入记录。没有删除手机、云端或苹果图库项目的命令。

回读按资源 SHA-256、实况类型、照片创建时间和有 GPS 的图片位置核验。收藏来自 Android 索引，差异记录在 favoriteMatch。回读验证仅涵盖 Mac，需在 iPhone 查看实际同步、声音、封面和显示效果。

## 支持范围

- 支持普通 JPEG、PNG 和 MP4。视频按原件导入，视频定位和特殊模式不承诺映射。
- 动态照片当前支持包含可解析 XMP 封面时间、视频长度、内嵌 MP4 和可用 EXIF MakerNote 空间的 JPEG。按名称或内容筛选，无法验证的候选停止处理。HEIF 动态照片、缺失视频、单独的图像与影片组合等需要另外处理。
- 转换保留静态图像像素、常规 EXIF、GPS、方向和色彩描述。仅在转换副本内替换厂商 MakerNote 并移除 Android 动态播放标记，写入 Apple 配对 ID。小米专用信息以未改动的 originals 为准。HDR 增益图保留在支持的文件里，苹果端 HDR 外观未作保证。
- 使用 AVFoundation 复制视频和音频，不重新编码。对符合条件的 AAC 尾帧截短修正播放时间范围，要求音视频包摘要和帧数通过比对，并由 PHLivePhoto 识别后才允许导入。
- 运行 `python3 -B -m unittest -v` 做离线测试。inventory.py 可独立盘点本地文件，`python3 check_originals.py private/next-plan/plan.json` 可以在手机补齐原件后比对上一次清单中的云端引用。

## 隐私与反馈

本工具不需要小米账号、密码或浏览器 Cookie。手机文件通过 USB 读取。PhotoKit 读写系统图库，开启 iCloud 照片时由系统完成云同步。不要把原始照片、定位、完整日志、账号、设备序列号或 `private/` 目录提交到 GitHub。反馈问题时请使用虚构文件名和脱敏后的错误信息。

## 开发

```sh
python3 -B -m unittest -v
# 可选，重新渲染图标
swift assets/DrawIcon.swift
iconutil --convert icns --output assets/AppIcon.icns .build/AppIcon.iconset
```

独立开源项目，与小米和 Apple 均无隶属关系。图标和源码按 [MIT 许可证](LICENSE) 发布。
