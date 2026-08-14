# Monitor Tool - PicOS自动化测试脚本监控工具

## 功能特性

- **监控模式**: 持续监控远程服务器上的测试脚本执行,实时显示日志
- **批量跑模式**: 批量执行测试脚本,支持失败自动重试、配置恢复
- **日志分析**: 一键分析失败原因,集成AI分析(DeepSeek)、知识库匹配
- **SSH终端**: 内置SSH终端,方便直接操作交换机
- **菜单栏**: 批量跑面板顶部提供文件/工具/设置/帮助菜单,支持一键上传日志到服务器(Ctrl+U)、知识库管理等

## 安装

```bash
pip install -r requirements.txt
```

## 配置

### 敏感信息配置

本工具需要配置密码和API Key等敏感信息,有两种方式:

#### 方式1: 配置文件(推荐)

1. 复制配置模板:
   ```bash
   cp config_secrets.example.json config_secrets.json
   ```

2. 编辑`config_secrets.json`,填入真实值:
   ```json
   {
     "DEFAULT_PASS": "your_ssh_password",
     "DEEPSEEK_API_KEY": "sk-your-deepseek-api-key",
     "FEISHU_APP_ID": "cli_your_app_id",
     "FEISHU_APP_SECRET": "your_app_secret",
     "KB_REMOTE_PASS": "your_kb_remote_password"
   }
   ```

**注意**: `config_secrets.json`已在`.gitignore`中,不会被提交到Git。

#### 方式2: 环境变量

适合CI/CD环境:

```bash
export MONITOR_DEFAULT_PASS="your_ssh_password"
export DEEPSEEK_API_KEY="sk-your-deepseek-api-key"
export FEISHU_APP_ID="cli_your_app_id"
export FEISHU_APP_SECRET="your_app_secret"
export KB_REMOTE_PASS="your_kb_remote_password"
```

### 其他配置

非敏感配置(如服务器地址、监控目录等)可直接修改`config.py`。

## 运行

```bash
python -m monitor_tool
```

## 打包

```powershell
pyinstaller --onefile --windowed --name MonitorTool --icon app_icon.ico ^
  --paths D:\Kiro ^
  --hidden-import monitor_tool.ui --hidden-import monitor_tool.execution ^
  --hidden-import monitor_tool.integrations --hidden-import monitor_tool.analysis ^
  --hidden-import monitor_tool.knowledge --hidden-import sv_ttk ^
  --hidden-import pyte --hidden-import paramiko --hidden-import openai ^
  run_monitor_tool.py
```

打包后记得将`config_secrets.json`放在exe同级目录。

## 项目结构

```
monitor_tool/
├── __main__.py              — 入口
├── config.py                — 配置(常量 + get_secret + ConfigManager, 已合并 config_manager.py)
├── config_secrets.example.json — 敏感配置模板(不纳入Git)
├── run_monitor_tool.py     — PyInstaller 打包入口
├── ssh_utils.py             — SSH连接池
├── theme.py                 — sv-ttk主题管理
├── utils/                   — 工具函数包(原 utils.py 并入)
│   ├── __init__.py          — 弹窗通知/汇总打印/get_data_dir
│   └── config_migrator.py   — 配置文件迁移助手
├── data/                    — 运行时数据(不纳入Git)
│   ├── login_settings.json / last_results.json / ssh_terminal_settings.json
│   ├── knowledge_base.json  — 知识库本地镜像
│   └── chat_histories/      — AI分析聊天记录
├── ui/                      — 所有GUI(面板 + 对话框)
│   ├── login_dialog.py      — 登录界面
│   ├── batch_panel.py       — 批量跑面板
│   ├── monitor_panel.py     — 监控面板
│   ├── ssh_terminal.py      — SSH终端
│   ├── analysis_dialog.py   — 日志分析窗口(原 analysis/dialog.py)
│   ├── kb_add_dialog.py     — 知识库添加对话框(原 knowledge/add_dialog.py)
│   ├── kb_manager_dialog.py — 知识库管理对话框(原 knowledge/manager_dialog.py)
│   └── upload_dialog.py     — 一键上传日志对话框
├── execution/               — 执行层(原 core, 日志监控 + 批量执行)
│   ├── monitor.py           — 日志监控核心
│   ├── batch_operations.py  — 批量执行逻辑
│   └── uploader.py          — SFTP 递归上传(等价 scp -r)
├── integrations/            — 外部集成
│   ├── feishu_client.py     — 飞书API客户端(token + 公共请求层)
│   ├── feishu_sheets.py     — 飞书表格操作
│   └── updater.py           — 版本更新检测
├── analysis/                — 日志分析(纯逻辑, 窗口已移入 ui/)
│   ├── analyzer.py          — 分析核心
│   ├── ai_chat.py           — AI对话(DeepSeek)
│   ├── search_bar.py        — 搜索框组件
│   ├── source_viewer.py     — 脚本源码查看/编辑
│   ├── highlighter.py       — 日志语法高亮
│   ├── script_index.py      — 脚本源码索引
│   └── config_extractor.py  — 按Step提取下发配置
├── knowledge/               — 知识库
│   ├── models.py            — 数据模型
│   ├── storage.py           — 存储后端(飞书/SSH/本地, 复用 feishu_client 请求层)
│   └── matcher.py           — 匹配逻辑(归一化 + 模糊兜底)
└── tests/                   — 测试
    ├── test_matcher.py      — 匹配回归测试
    ├── test_storage_mapping.py — 飞书字段映射回归测试
    └── test_updater.py      — 版本更新手动测试脚本
```

## 安全注意事项

1. **不要提交敏感配置**: `config_secrets.json`已在`.gitignore`中,请勿手动添加到Git
2. **API Key保护**: DeepSeek/飞书的API Key请妥善保管,不要分享给他人
3. **生产环境**: 建议使用环境变量方式配置,避免配置文件泄露风险
