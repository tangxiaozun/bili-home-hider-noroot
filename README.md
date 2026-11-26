# BiliHomeHider NoRoot

在 Mac 上把首页屏蔽模块集成进你提供的哔哩哔哩 APK，再安装到安卓手机。无需 Root、解锁 Bootloader 或安装 LSPosed 管理器。

这是 [HackwoodL/BiliHomeHider](https://github.com/HackwoodL/io.github.bilihomehider) 的衍生项目，使用 [JingMatrix/LSPatch](https://github.com/JingMatrix/LSPatch) 的集成模式。只支持标准版包名 `tv.danmaku.bili`。模块固定开启，隐藏首页子标签中的信息流列表；搜索、动态、我的与视频详情属于保留范围。界面隐藏不阻止 B 站原有网络请求。

**首次替换官方 B 站需要卸载原版，会删除 B 站的登录状态、离线缓存等本地数据。不会清空整部手机。** 安装前请自行处理要保留的 B 站数据。本工具保存的是原版安装包，不能备份应用的私有数据。以后使用同一份本地签名密钥更新补丁版，通常可以保留 B 站数据。

## 准备

```sh
git clone https://github.com/tangxiaozun/bili-home-hider-noroot.git
cd bili-home-hider-noroot
```

- macOS、Python 3.9+、JDK 21。
- Android SDK：Platform-Tools、Build-Tools、Android 34 平台。可以通过 Android Studio 的 SDK Manager 安装。
- 手机开启 USB 调试并授权这台电脑；无线调试须先完成配对和连接。
- 原版 B 站已安装，或准备好标准版的完整 APK。暂不支持 split APK，也不支持已知存在 LSPatch 对齐问题的 16 KiB 内存页设备。

首次指定本机工具路径和设备：

```sh
python3 tools/bili.py doctor \
  --sdk "$ANDROID_HOME" \
  --java-home "$JAVA_HOME" \
  --serial '设备序列号或IP:端口'
```

`doctor` 保存 SDK、JDK 和 adb 配置到本地的 `.local/config.json`；设备地址不保存。使用其他 adb 服务端口时添加 `--adb-port 5038`。存在多个设备或同一手机的多个连接时，使用 `--serial` 明确选择。

## 打包和安装

在 Finder 双击 `run.command`，或在终端运行：

```sh
./run.command --serial '设备序列号或IP:端口'
```

首次替换会要求输入 `REPLACE`，才会卸载官方 B 站。脚本在此之前先完成构建、备份与校验。也可以分步执行：

```sh
python3 tools/bili.py prepare --serial '设备序列号或IP:端口'
python3 tools/bili.py install --serial '设备序列号或IP:端口' --replace-original
```

使用下载的新版本 APK：

```sh
python3 tools/bili.py prepare --original-apk '/完整路径/bilibili.apk'
python3 tools/bili.py install --serial '设备序列号或IP:端口'
```

模块嵌入补丁包后即固定启用，不需要另外安装模块 APK，也没有独立设置开关。B 站更新可能改变页面结构；请先检查首页、搜索、动态和视频详情，再长期使用。

## 更新与恢复

保留 `.local/signing/` 中的私钥和凭据，才能用相同签名覆盖更新。不要上传、分享或删除它们。`.local/` 还保存原版备份、补丁 APK、下载工具和校验信息，整个目录都不会进入 Git。

回到原版同样会因签名不同而重装，并删除补丁版 B 站的本地数据：

```sh
python3 tools/bili.py restore --serial '设备序列号或IP:端口' --replace-patched
```

如果安装被手机系统拦截，请按手机提示允许安装，再重试。原版备份保留在 `.local/` 中；它只能恢复应用程序，不能恢复已删除的本地数据。

## 实现与验证

2026-11-26 在小米 15、Android 16（4 KiB 内存页）、哔哩哔哩 9.20.0 上验证：首页推荐列表隐藏，搜索结果和视频播放正常，关注与“我的”页面可打开；同签名覆盖安装保留了应用数据目录和首次安装时间。首页列表隐藏后，原内容区会留空。登录后功能、离线下载及其他版本尚未验证。

模块仅在 `tv.danmaku.bili` 中工作，通过 Fragment 归属识别首页列表，优先排除搜索、动态和详情页面。没有联网、账号读取或文件访问代码，也不新增 Android 权限。列表监听器在视图脱离时取消，避免持续积累回调。

打包流程使用固定版本 LSPatch v1.2，执行下载文件前检查 SHA-256，并使用本机生成的私有签名密钥。安装前检查目标包名、签名与文件摘要；只有显式选择替换时，才卸载固定包名的 B 站。Gradle 分发包也固定了摘要。上述检查不能替代对整个 B 站和 LSPatch 运行时的安全审计。

```sh
python3 -m unittest discover -s tools -p 'test_*.py'
./gradlew :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
```

## 开源许可

插件及本项目的修改以 [GPL-3.0](LICENSE) 发布，保留原作者 HackwoodL 的贡献及 Git 历史。LSPatch 的源代码与许可证由其上游仓库提供。本仓库不分发 B 站原版或修改后的 APK；请仅处理自己取得的安装包。原版 B 站的商标和软件权利属于其权利人。
