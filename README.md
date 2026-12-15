<p align="center">
  <img src="docs/assets/banner.svg" alt="Codex Switch Studio" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/qiao-obs/codex-switch-studio/releases/latest">
    <img src="https://img.shields.io/github/v/release/qiao-obs/codex-switch-studio?style=flat-square&color=059669&label=Release" alt="Release" />
  </a>
  <a href="https://github.com/qiao-obs/codex-switch-studio/actions/workflows/ci.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/qiao-obs/codex-switch-studio/ci.yml?style=flat-square&label=Windows%20CI" alt="CI" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.11%2B%20Stdlib-4F46E5?style=flat-square" alt="Python 3.11+ Stdlib" />
  <img src="https://img.shields.io/badge/Dependencies-Zero-10B981?style=flat-square" alt="Zero Dependencies" />
  <img src="https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0F172A?style=flat-square" alt="Windows 10/11" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-64748B?style=flat-square" alt="MIT License" />
  </a>
</p>

<p align="center">
  <strong>专为手配 <code>~/.codex/config.toml</code> 用户打造的零侵入桌面控制台与 CLI。</strong><br/>
  在 <strong>官方 ChatGPT 个人账号</strong> 与 <strong>自定义中转站</strong> 之间 1 秒无损切换，绝不碰你辛辛苦苦配好的 MCP 服务器、内建插件、桌面偏好与信任项目。
</p>

---

## 为什么做 Codex Switch Studio？

很多人在 Windows 上同时使用 **OpenAI Codex（ChatGPT 桌面端 / CLI）** 的「官方 ChatGPT 账号」与「自定义中转站」时，会遇到三个非常头疼的痛点：

1. **界面找不到退出入口**：一旦 `config.toml` 配置了 `model_provider = "custom"`，桌面端就锁定在 API Key / Bearer Token 模式，界面没有常规官方账号的退出按钮。
2. **第三方切换器老把配置整坏**：市面上的切换工具往往整份覆盖 `config.toml`，把桌面端动态维护的 `node_repl` 管道、内建插件、`[mcp_servers]`、`[desktop]` 和 `[projects]` 全部冲乱，或者切回时产生重复 TOML 键直接报错。
3. **官方登录态反复丢失**：切回中转站时覆盖 `auth.json`，下次再登官方账号又得重新走一遍网页 OAuth。

**Codex Switch Studio 用“外科手术级局部编辑 + 字节级尾部 SHA-256 校验锁”彻底终结这些问题：**
- 只精准增删/替换 `config.toml` 最顶部第 1 个 `[section]` 之前的 **4 个路由键**（`model_provider`、`model`、`model_reasoning_effort`、`model_catalog_json`）；
- 从第 1 个 `[section]`（如 `[model_providers.custom]`、`[desktop]`、`[plugins.*]`、`[mcp_servers.*]`、`[projects.*]`）到文件末尾的**每一个字节都做 SHA-256 强校验——差 1 字节立即中止写入**；
- 切离官方模式前**自动保存最新刷新的 OAuth `refresh_token`**，双向切换均免重复登录；
- 独立保险库 + 永久置顶的「初始黄金基线」快照，随时逐行 Diff、一键可逆回滚。

---

## 界面预览

### 1. 模式切换台 · 切换前实时 Dry-Run Diff 与尾部锁校验（亮色 / 暗色主题）

<p align="center">
  <img src="docs/assets/switch-deck-light.png" alt="Switch Deck Light Mode" width="100%" />
</p>

<details>
<summary>点击展开暗色主题预览（Dark Mode）</summary>
<p align="center">
  <img src="docs/assets/switch-deck-dark.png" alt="Switch Deck Dark Mode" width="100%" />
</p>
</details>

### 2. 全景配置透视（只读安全视图）

一眼看清路由参数、`[model_providers]`（默认脱敏，点击眼睛临时查看）、自定义模型目录、MCP 服务器矩阵、插件徽章与信任工作区（自动标出本机已失效路径）。

<p align="center">
  <img src="docs/assets/config-inspector.png" alt="Config Inspector" width="100%" />
</p>

### 3. 时光机快照库（逐行 Diff + 一键可逆回滚）

每次切换与回滚前自动拍照，且首次运行即永久置顶一份原始黄金基线；选中任意快照即可对比与当前生效配置的差异并一键还原。

<p align="center">
  <img src="docs/assets/snapshots-timemachine.png" alt="Time-Machine Snapshots" width="100%" />
</p>

---

## 10 秒极速上手

### 前置条件
- **Windows 10 / 11**（内置 Microsoft Edge 或 Chrome 即可呈现独立无地址栏桌面窗口）
- **Python 3.11+**（**零 `pip install` 第三方依赖**，纯标准库 `tomllib` / `sqlite3` / `http.server` 直接运行）

### 方式 A：下载开箱即用压缩包（最适合直接发给朋友）

1. 前往 [**Releases 最新版本**](https://github.com/qiao-obs/codex-switch-studio/releases/latest) 下载 `CodexSwitchStudio-v1.0.0-win.zip` 并解压到任意英文目录（例如 `C:\Users\<你的用户名>\CodexSwitchStudio`）。
2. 双击目录内的 **`一键创建快捷方式.bat`**（自动在**桌面**与**开始菜单**生成带定制图标的无黑框快捷方式）。
3. 双击桌面的 **Codex Switch Studio** 图标（或按 `Win` 键搜 `Codex Switch`）立即启动！

### 方式 B：Git 克隆安装

```powershell
git clone https://github.com/qiao-obs/codex-switch-studio.git
cd codex-switch-studio

# 创建桌面与开始菜单快捷方式
.\install-shortcut.ps1

# 或直接启动桌面图形控制台
.\codex-switch.ps1 ui
```

---

## 五大防损坏安全架构

```mermaid
flowchart LR
  A["用户点击切换 / CLI"] --> B["1. Dry-Run 预演<br/>tomllib 语法校验"]
  B --> C["2. 优雅停服<br/>等待文件锁释放"]
  C --> D["3. 自动拍时光机快照<br/>同步切离前最新 OAuth / Key"]
  D --> E["4. 外科手术改顶部 4 键<br/>尾部 SHA-256 字节级锁校验"]
  E --> F["5. 原子落盘 os.replace<br/>MSIX 无版本依赖重启"]
```

| 安全防线 | 实现机制 | 解决什么问题 |
| :--- | :--- | :--- |
| **顶部 4 键外科手术编辑** | 仅改第 1 个 `[section]` 之前的 `model_provider` / `model` / `model_reasoning_effort` / `model_catalog_json` | 彻底杜绝第三方工具整份覆盖 `config.toml` 或产生重复 TOML 键 |
| **尾部字节级 SHA-256 锁** | 写入前后对 `[model_providers.*]` 及以下全文做 SHA-256 比对，不一致直接中止 | 100% 保护 MCP、内建插件、`node_repl` 动态管道与信任项目 |
| **预写语法门禁 + 原子替换** | Python 3.11+ 标准库 `tomllib` 预解析 + 同目录临时文件 `os.replace` | 杜绝半截写入、编码损坏或非法 TOML |
| **双槽位凭证自动同步** | 切离官方模式自动捕获最新 OAuth `refresh_token`，支持收藏多账号/多中转槽位 | 双向来回切换均免重复登录，也支持勾选「重新登录新号」 |
| **本地零暴露安全模型** | 仅绑定 `127.0.0.1:0` 随机端口 + 256 位 `X-Switch-Token` 鉴权 + 窗口关闭自动退出 | 防御 CSRF / DNS 重绑定，不向外部发任何遥测，无后台孤儿进程 |

---

## 五大功能视图与快捷键

| 快捷键 | 视图名称 | 核心能力 |
| :---: | :--- | :--- |
| `1` | **模式切换台** | 实时模式与进程监控、多槽位切换、Dry-Run 逐行红绿 Diff、尾部锁校验、一键终端 `codex login` |
| `2` | **全景配置透视** | 只读剖析路由参数、中转提供方（点击临时明文查看）、模型目录、MCP 矩阵、插件、信任目录搜索与失效检测 |
| `3` | **凭证与账号库** | 本地纯离线解析 `auth.json` 与官方 OAuth JWT（邮箱、Plus/Pro 套餐、Token 剩余有效期），管理多账号槽位 |
| `4` | **会话与网络诊断** | 只读读取 `state_5.sqlite` 历史会话分桶统计 + 自动识别 Windows 系统代理并行测速中转站与 OpenAI 官方入口 + 磁盘占用 |
| `5` | **时光机快照** | 永久置顶黄金基线 + 历史快照逐行 Diff + 一键可逆回滚（回滚前再自动留一份保护快照） |
| `R` | **刷新状态** | 即时刷新本地配置文件、凭证与 Codex 桌面端进程状态 |

---

## PowerShell CLI 命令行速查

内置跨版本脚本 `codex-switch.ps1`（UTF-8 with BOM + CRLF，**同时兼容 Windows PowerShell 5.1 与 PowerShell 7**），与图形界面共用同一套核心引擎：

```powershell
# 查看当前模式、路由、进程、尾部锁哈希与历史会话分桶
.\codex-switch.ps1 status

# 只预演不改盘：输出将要发生的逐行 Diff 与尾部 SHA-256 证明
.\codex-switch.ps1 official -DryRun
.\codex-switch.ps1 relay -DryRun

# 正式无损切换（自动备份 + 安全重启 Codex 桌面端）
.\codex-switch.ps1 official
.\codex-switch.ps1 relay

# 切到官方模式并强制清空旧官方登录态以登录新账号
.\codex-switch.ps1 official -FreshLogin

# 仅改配置不自动重启桌面端（适合纯 CLI / IDE 插件用户）
.\codex-switch.ps1 official -NoRestart

# 自动读取 Windows 系统代理，并行测速中转站与 OpenAI 官方入口
.\codex-switch.ps1 probe

# 手动拍快照 / 查看快照 / 时光机回滚
.\codex-switch.ps1 snapshot -Note "调整 MCP 前备份" -Pin
.\codex-switch.ps1 snapshots
.\codex-switch.ps1 rollback <SnapshotId>
```

---

## 常见问题（FAQ）

<details>
<summary><strong>Q1：切到官方账号后，我之前在中转站聊的历史会话会丢吗？</strong></summary>

**绝对不会丢失。** Codex 桌面端把所有对话记录存在本地 `~/.codex/state_5.sqlite`，并按 `model_provider` 分桶展示（例如 `custom` 与 `openai`）。切到官方账号后，中转站的旧会话仍完好保存在 `custom` 桶内；你在控制台「会话与网络诊断 (`4`)」里随时可以看到各个桶的准确会话条数，切回中转站即可完整显示。
</details>

<details>
<summary><strong>Q2：我只用命令行 <code>codex</code> 或 VS Code 插件，没有装 Microsoft Store 版 Codex 桌面端，能用吗？</strong></summary>

**完全可以。** 底层配置同样位于 `~/.codex/config.toml` 和 `~/.codex/auth.json`。工具在未检测到 MSIX 桌面端时会平滑跳过桌面端重启，同时「终端 OAuth 登录」也会自动回退调用你 `PATH` 中的全局 `codex login`。
</details>

<details>
<summary><strong>Q3：这个工具会往我的 <code>~/.codex</code> 里写乱七八糟的文件，或者上传我的 Key 吗？</strong></summary>

**都不会。**
- 所有备份快照、多账号凭证槽位、审计日志均隔离保存在工具自身目录的 `vault/` 中，绝不污染 `~/.codex`。
- 工具 100% 本地离线运行，JWT 解析完全在本地完成；仅当你主动点击「立即测速探测」时，才会向你配置的中转站和 OpenAI 入口发送轻量的连通性探测请求。
</details>

<details>
<summary><strong>Q4：如果以后不想用了，怎么彻底卸载？</strong></summary>

运行 `.\install-shortcut.ps1 -Uninstall` 移除桌面和开始菜单快捷方式，再直接删除程序文件夹即可；你 `~/.codex/` 里正在使用的配置完全不受影响。
</details>

---

## 项目结构

```text
codex-switch-studio/
├── core/
│   ├── config_surgeon.py     # 外科手术级顶部 4 键 TOML 编辑器 + 尾部 SHA-256 锁
│   ├── vault.py              # 多槽位凭证库 + 本地 JWT 解析 + 时光机快照与黄金基线
│   ├── processes.py          # OpenAI.Codex 进程优雅停启 + 文件锁轮询 + MSIX 拉起
│   ├── diagnostics.py        # SQLite 会话分桶雷达 + 系统代理探测 + 磁盘占用体检
│   └── engine.py             # 事务级切换编排引擎（Dry-Run / Switch / Rollback）
├── web/
│   ├── index.html            # 5 大视图单页桌面应用（原装矢量 SVG 图标）
│   ├── styles.css            # 明暗双主题 + 物理缓动微交互（支持 prefers-reduced-motion）
│   └── app.js                # 前端控制器（实时 Diff / 心跳保活 / 键盘快捷键）
├── assets/
│   ├── app.ico               # 1024px 超采样多尺寸 Windows 图标
│   └── icon-256.png          # 高清应用图标预览
├── server.py                 # 127.0.0.1:0 令牌鉴权本地服务 + Edge 应用窗口启动器
├── cli.py                    # 统一命令行入口
├── codex-switch.ps1          # PowerShell 5.1 / 7 跨版本 CLI 封装
├── install-shortcut.ps1      # 桌面 & 开始菜单快捷方式安装/卸载脚本
├── 启动_CodexSwitchStudio.vbs # 零黑框静默启动器
├── 启动_CodexSwitchStudio.bat # 批处理启动器
├── 一键创建快捷方式.bat       # 朋友解压后双击即用的快捷方式安装入口
├── make_icon.py              # 图标生成脚本（可选，仓库已内置预生成 .ico）
└── tests/
    └── test_switch_studio.py # 全隔离沙箱自动化单元测试与集成测试
```

---

## 本地运行测试

```powershell
python tests/test_switch_studio.py
```

## License

Released under the [MIT License](LICENSE).
