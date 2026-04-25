# 🎤 语音输入工具

基于阿里云语音识别 API 的 Windows 桌面语音输入工具。按下快捷键说话，自动识别并输入到当前光标位置。

## 功能特点

- **全局快捷键** — 在任何应用中按下快捷键即可录音，再次按下停止并自动识别输入
- **阿里云语音识别** — 基于阿里云智能语音交互服务，支持中文普通话识别
- **系统托盘** — 最小化到托盘运行，不打扰工作
- **提示音** — 录音开始/结束/成功/失败均有提示音（可关闭）
- **麦克风检测** — 内置麦克风测试功能，自动检测 Windows 麦克风权限
- **免安装** — 提供一键打包脚本，生成单个 exe 文件
- **低延迟** — 使用 Windows 原生 waveIn API 录音，无需额外音频驱动

## 工作原理

```
按下快捷键 → 开始录音 → 再次按下 → 阿里云语音识别 → 自动输入当前文本框
```

## 使用方法

### 方法一：直接运行 Python 脚本

1. **安装 Python 3.10+**

2. **安装依赖**
   ```bash
   pip install -r requirements.txt
   ```

3. **获取阿里云凭证**
   - 登录 [阿里云](https://www.aliyun.com/)
   - 开通 [智能语音交互](https://nls.cloud.aliyun.com/) 服务
   - 创建项目 → 获取 **AppKey**
   - RAM 访问控制 → 创建 **AccessKey ID** 和 **AccessKey Secret**

4. **配置**
   - 复制 `config.template.json` 为 `config.json`
   - 填写阿里云凭证信息

5. **运行**
   ```bash
   python main.py
   ```

### 方法二：打包为 exe 运行（无需 Python 环境）

1. 在项目目录运行打包脚本：
   ```bash
   build.bat
   ```
2. 打包完成后，`dist/` 目录下会生成 `语音输入.exe`
3. 将 `dist/` 目录复制到任意位置
4. 编辑 `dist/config.json` 填写阿里云凭证
5. 运行 `语音输入.exe`

### 方法三：直接下载 Release

从 [Releases](../../releases) 页面下载最新版 `语音输入.exe`，按上述步骤配置即可。

## 首次使用引导

1. 运行程序后会自动弹出设置窗口
2. 设置快捷键（默认 `Ctrl+Alt+V`）
3. 填写阿里云凭证（AccessKey ID / Secret / AppKey）
4. 点击「保存并启动」→ 程序最小化到系统托盘
5. 在任何应用中按下快捷键 → 听到提示音后说话 → 再次按下 → 自动输入

## 设置说明

| 设置项 | 说明 |
|--------|------|
| 快捷键 | 触发录音的全局快捷键，默认为 `Ctrl+Alt+V` |
| 阿里云 AccessKey ID | 阿里云 RAM 访问密钥 ID |
| 阿里云 AccessKey Secret | 阿里云 RAM 访问密钥 Secret |
| AppKey | 阿里云智能语音交互项目 ID |
| 启用提示音 | 录音开始/结束/识别成功时播放提示音 |
| 麦克风选择 | 选择使用的麦克风设备（默认系统默认设备） |

## 文件结构

```
语音输入/
├── main.py               # 主程序
├── requirements.txt       # Python 依赖
├── config.template.json   # 配置文件模板
├── build.bat              # exe 打包脚本
├── .gitignore             # Git 忽略规则
└── README.md              # 本说明文件
```

## 依赖

- `keyboard` — 全局热键监听
- `requests` — HTTP 请求（调用阿里云 API）
- `pyperclip` / `pyautogui` — 模拟文字输入
- `pystray` / `Pillow` — 系统托盘图标
- **录音使用 Windows 原生 API（无需第三方音频库）**

## 注意事项

- 全局热键需要**管理员权限**（非管理员可能无法注册热键）
- 需要**麦克风权限**：设置 → 隐私与安全性 → 麦克风
- 首次录音会检测麦克风并自动配置参数
- 阿里云语音识别仅支持中文普通话
- 识别结果会自动粘贴到当前光标位置（会临时修改剪贴板）

## 开源协议

MIT
