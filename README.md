# 飞书表格游戏更新器

本项目是一个自动化更新器，用于更新名为 `多人游戏推荐` 的飞书表格。

更新器功能：

1. 启动时运行一次
2. 之后每小时整点运行一次
3. 从表格中读取游戏行数据
4. 通过 Steam API 根据 `game_id` / `appid` 刷新游戏元数据
5. 将更新后的数据写回飞书单元格

## 安装

1. 复制 `.env.example` 到 `.env`：

   ```bash
   cp .env.example .env
   ```

2. 在 `.env` 中填写以下必填项：

   - `FEISHU_APP_ID`
   - `FEISHU_APP_SECRET`
   - `FEISHU_SPREADSHEET_TOKEN`（推荐）

   如果 `FEISHU_SPREADSHEET_TOKEN` 为空，脚本将根据 `FEISHU_SPREADSHEET_TITLE` 搜索表格。

## 基于表头的更新行为

第一行被视为表头，仅更新表头中存在的列。

支持的逻辑字段：

- `game_id`（更新必需）
- `game_name`（游戏名称）
- `original_price_cny`（原价）
- `current_price_cny`（现价）
- `discount_percent`（折扣）
- `positive_rate`（好评率）
- `recommendation_count`（推荐数，根据评价列计算：推荐评价减去不推荐评价）

如果表头名称使用等效别名（例如 `ID`、`appid`、`名称`、`价格`、`现价`、`折扣`、`好评率`、`推荐数`），它们将被自动识别。

### 评价列和推荐数

名称匹配 `评价` 加数字（如 `评价1`、`评价2`、`评价3`）的列被视为评价列。
脚本按以下方式计算 `recommendation_count`：
- **推荐**：评价中不包含 "不好玩" 或 "不推荐"
- **不推荐**：评价中包含 "不好玩" 或 "不推荐"
- **公式**：`推荐数 = 推荐 - 不推荐`

## 使用方法

### 1）检查表格数据和解析的 ID（安全）

```bash
python sheet_updater.py --once --inspect --verbose
```

### 2）试运行一次（不写入）

```bash
python sheet_updater.py --once --dry-run --verbose
```

### 3）运行一次并写入更新

```bash
python sheet_updater.py --once --verbose
```

### 4）持续运行（启动 + 每小时定时）

```bash
python sheet_updater.py --verbose
```

## 注意事项

- `game_id` 单元格必须包含有效的 Steam 应用 ID（或包含应用 ID 的字符串，如 Steam 应用链接）
- 价格获取中国区（`cc=cn`），以人民币数字字符串形式写入
- 好评率从 Steam 评价摘要计算得出

## 作为 Systemd 服务运行

将更新器作为系统服务运行，开机自动启动：

### 1. 安装服务（使用 sudo 运行一次）

```bash
sudo ./setup_service.sh
```

### 2. 为用户启用并启动服务

```bash
sudo systemctl enable feishu-game-updater@$USER
sudo systemctl start feishu-game-updater@$USER
```

### 3. 检查服务状态

```bash
sudo systemctl status feishu-game-updater@$USER
```

### 4. 实时查看日志

```bash
sudo journalctl -u feishu-game-updater@$USER -f
```

### 5. 停止或重启服务

```bash
sudo systemctl stop feishu-game-updater@$USER
sudo systemctl restart feishu-game-updater@$USER
```

## 交互式 CLI 工具 (cli.py)

`cli.py` 是一个交互式飞书命令行工具，用于管理云盘文件和权限。

### 启动 CLI

```bash
python cli.py
```

### 可用命令

| 命令 | 说明 | 示例 |
|------|------|------|
| `ls` | 列出当前文件夹内容 | `ls` |
| `cd [目录名]` | 切换目录，`cd` 单独使用返回根目录，`cd ..` 返回上级 | `cd 我的文档` |
| `mkdir <名称>` | 创建新文件夹 | `mkdir 新项目` |
| `rmdir <名称>` | 删除空文件夹 | `rmdir 旧项目` |
| `rm [-r] [-f] <名称>` | 删除文件（`-r` 递归删除，`-f` 强制删除） | `rm 文件.doc`，`rm -r 文件夹` |
| `new <类型> <名称>` | 创建新文件（类型：doc/文档, sheet/表格, app/应用） | `new sheet 游戏数据` |
| `chmod <用户> <权限> <文件>` | 设置文件权限（0=无, r=查看, w=编辑, x=完全访问） | `chmod 张三 w 游戏数据` |
| `users` | 列出企业成员 | `users` |
| `help` | 显示帮助信息 | `help` |
| `quit` 或 `Ctrl+C` | 退出 CLI | `quit` |

### 使用示例

```bash
$ python cli.py
Feishu Interactive CLI
========================================
✓ Connected to Feishu (App ID: cli_a91...)
✓ Using root folder

Type 'help' for available commands, 'quit' to exit.
----------------------------------------
feishu/> ls
  📁 我的文档
  📁 游戏推荐
  📄 数据表格 (sheet)

feishu/> cd 游戏推荐
Changed to: /游戏推荐

feishu/游戏推荐> new sheet 多人游戏推荐
✓ Created sheet: 多人游戏推荐

feishu/游戏推荐> chmod 张三 w 多人游戏推荐
✓ Updated '多人游戏推荐' permission for 张三 (edit)

feishu/游戏推荐> quit
Goodbye!
```

## 项目结构

- `sheet_updater.py` - 飞书 ↔ Steam 表格同步脚本
- `cli.py` - 交互式飞书 CLI 工具
- `.env.example` - 环境变量模板
- `feishu-game-updater@.service` - Systemd 服务模板
- `setup_service.sh` - 服务安装辅助脚本
