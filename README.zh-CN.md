# LobbyLoop · 循环展播

[English](README.md) · [下载源码](https://github.com/cao-alter/lobbyloop/releases/latest) · [版本记录](CHANGELOG.md) · [开发计划](ROADMAP.md)

LobbyLoop 让门店或展厅的工作人员在浏览器里更新内容，电视按排期自动播放。平时轮播日常图片和视频，活动期间可以切换到专题内容。只要电视已经同步并缓存了素材，断网重启后也能继续播放。

| 网页后台 · 素材库 | Android TV · 播放画面 |
| --- | --- |
| ![显示两张示例图的素材库](docs/dashboard.png) | ![模拟器上的开放日海报](docs/open-studio.png) |

## 1. 在电脑或 NAS 启动后台

准备好 Docker 和 Docker Compose v2。下载源码并解压，或者执行：

```sh
git clone https://github.com/cao-alter/lobbyloop.git
cd lobbyloop
cp .env.example .env
```

如果已解压源码，只需在项目根目录复制 `.env.example` 为 `.env`。已有配置时保留原文件。

| 配置项 | 怎么填 |
| --- | --- |
| `ADMIN_PASSWORD` | 网页后台登录密码。除去首尾空白后至少 15 个字符，请勿使用示例密码。 |
| `TV_API_TOKEN` | 播放器访问令牌，须与管理密码不同。去掉首尾空白后至少 16 个可打印的 ASCII 字符，不能只重复同一个字符。更换令牌后请同步更新每台电视。 |
| `SESSION_COOKIE_SECURE` | HTTPS 访问会自动给会话 Cookie 加上 Secure 标记。如果反向代理只对外提供 HTTPS、对内使用 HTTP，请设为 `true`。本地 HTTP 试用保留默认值。 |
| `BIND_ADDRESS` | 默认 `127.0.0.1`，只允许本机访问。接入实体电视时，改为服务器在受信任局域网中的地址。 |
| `HOST_PORT` | 默认 `8780`。修改后，网页和电视都要使用新端口。 |
| `TZ` | 排期时区，默认 `Asia/Shanghai`。 |

升级前请检查两项凭据，直接使用 Python 启动时也会校验。首次升级到此版本或更换管理密码后，需要重新登录后台。远程访问请使用 HTTPS。自定义播放器请通过 `X-TV-Token` 请求头发送令牌，避免写入网址和访问日志。后台使用现有 SQLite 数据库记录登录失败次数。收到 HTTP 429 时，按 `Retry-After` 指定的秒数等待后再登录。

可执行两次 `openssl rand -hex 24`，分别生成管理密码和播放器令牌。保存 `.env` 后启动：

```sh
docker compose up --build --wait
docker compose ps
```

本机试用时打开 `http://127.0.0.1:8780`。如果指定了局域网地址，请用该地址访问。数据库和素材保存在 `lobbyloop-data` 命名卷中。`docker compose down` 会停止服务并保留数据。

## 2. 做一份能立即播放的排期

1. 下载两张示例图：[开放日](docs/open-studio.png)、[设计讲座](docs/design-talks.png)。在后台「素材库」中上传。
2. 进入「播放排期」，新建一份排期，勾选「启用」和「默认屏幕」，点「保存排期」。
3. 在「加入素材」里勾选两张图片，点击「加入排期」。把「图片时长」改为 `3` 秒，点击「应用到全部 2 张图片」。日期和时段先留空。
4. 要在活动期间替换日常轮播，可另建一份排期，设置日期并勾选「独占」。只有专题中存在符合播放条件的内容时，日常轮播才会让位。

**批量排期**　在[素材选择区](docs/batch-picker.png)搜索文件名，点「全选当前结果」会保留之前勾选的素材。可按勾选顺序加入，也可按文件名排序（如 1、2、10）。如果某份素材已被删除，整批都不会加入。刷新前请先保存其他编辑。

在[播放列表](docs/batch-mobile.png)里搜索只会筛选显示的条目。批量时长始终作用于这份排期的全部图片，视频设置保持不变。展开一条内容可[修改日期和时段，或移到指定序号](docs/batch-position.png)。第 1 位是整份排期的开头。轮播时长按所有条目都播放一次估算，实际播出受日期、时段和独占排期影响。

**复制为草稿**　打开排期详情并点击[「复制为草稿」](docs/draft-copy.png)，系统会按已保存的设置和内容生成新草稿。默认名称带「副本」（最多 80 个字符），编辑时可随时改名。草稿按原顺序复用素材，保留日期、星期、时段、时长、独占和优先级规则。新草稿默认停用且屏幕列表为空，原排期和门店当前播放均保持原样，启用、绑定屏幕并保存后即可播出。

**指定时间预览**　在「屏幕管理」列表页打开[「指定时间预览」](docs/time-preview.png)，选择屏幕、日期和时间（精确到分钟），即可按服务器配置的时区查看该时刻的排期预测。页面会列出应播内容、被独占排期覆盖的普通内容、临时或计划黑屏的原因，以及多份独占排期同时生效时的重叠提示。预览全程只读，仅按已保存的排期规则推算计划播放效果，原有排期、电视播放和系统时间均保持原样。

## 3. 接入 Android TV

当前发布的是源码。构建需要 JDK 17、Android SDK Platform 35、Build Tools 35.0.0 和 `ANDROID_HOME`。从项目根目录运行：

```sh
cd android
./gradlew testDebugUnitTest assembleDebug
```

将 `app/build/outputs/apk/debug/app-debug.apk` 安装到 Android 7.0 或更高版本的测试电视。应用名为「循环展播」，包名 `org.lobbyloop.player`。调试版使用本机签名；正式部署请自行管理发布签名。

在电视设置里填写服务器地址（含 `http://` 或 `https://` 及端口）、屏幕编号 `main` 和播放器令牌。点「测试连接」，应显示有两条内容。点「保存并返回」后，两张图会自动切换。需要重新进入设置时，按遥控器菜单键或连续按五次方向上键。

没有实体电视时，可以先按[无电视试跑步骤](README.md#try-it-without-a-tv--无电视试跑)用 Python 模拟播放器。也可以使用 Android TV 模拟器；只连接一台模拟器时，执行 `adb reverse tcp:8780 tcp:8780`，播放器填写 `http://127.0.0.1:8780`。实体电视要填写服务器的局域网地址。

## 4. 验证离线播放

等两张图片都播放过一遍，再断开测试播放器与后台的连接。图片应继续轮播，离线提示约八秒后消失。恢复连接后，在「总览」检查心跳是否更新。[完整复测记录](docs/playback.md)

离线期间，播放器按最近一次同步成功的排期和本地时钟工作。尚未下载的素材和新指令需要联网才能获取。应用内黑屏与硬件休眠是两件事；硬件唤醒依赖电视型号和系统支持，普通轮播不要求开启远程电源控制。

## 特别鸣谢

感谢 [@StanS666](https://github.com/StanS666) 在 [#1](https://github.com/cao-alter/lobbyloop/pull/1) 中提出并实现后台登录保护和播放器身份验证改进，并在 [#2](https://github.com/cao-alter/lobbyloop/pull/2) 中重新设计电脑和手机端的管理后台。他加入的素材搜索、筛选和预览功能，让工作人员在排期前更容易找到并确认要播放的文件。

## 参与项目

[贡献指南](CONTRIBUTING.md) · [提交使用问题](https://github.com/cao-alter/lobbyloop/issues/new/choose) · [私下报告安全问题](SECURITY.md) · [MIT 许可证](LICENSE)
