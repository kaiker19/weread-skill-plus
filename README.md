# 微信读书扩展技能 · weread-skill-plus

把你在微信读书的划线和笔记变成能用起来的东西：能搜、能连、写作时自动回来找你。全程本地运行，数据不上传。

- **召回**：写东西时打一句话，散落在十几本书里的相关划线自动找回来。
- **跨书呼应**：今天读的，自动和几个月前另一本书里的批注接上头。
- **写作台**：边写边浮现相关段落，点一下插进正文当引用。
- **每天回顾**：不用你打开，每晚告诉你今天读了什么、想了什么；读完一本书帮你收尾。
- **概念检索**：读过的书自动连成概念网，点任一概念就找回它散落在各本书里的划线。
- **导出打通**：一键导进 Obsidian，或同步到腾讯 ima 知识库。

两种用法：下载双击版（图形界面，零命令行），或装成 Claude Code / OpenClaw 技能（每天主动推送到你面前）。

---

## 演示

> 2 分钟：一句话召回散落各书的思考、跨书呼应、概念图谱

https://github.com/user-attachments/assets/867c0e8d-0b88-4318-b417-e32d2fd683aa

---

## Agent 每天主动推送什么

装成技能后，脚本按 cron 跑，把数据交给 Agent 用内置 prompt 合成再推给你。脚本本身不调用 LLM。

| 能力 | 做什么 | 触发 |
|------|--------|------|
| **阅读回顾** | 当天新增划线加批注，提炼"今天在读什么、在想什么"，附跨书呼应；当天没新内容就随机浮现一条历史批注或划线 | cron 每日 23:00 |
| **周回顾** | 汇总过去 7 天的划线和批注，提炼跨日的阅读主线，附跨周历史回声 | cron 每周六 21:00 |
| **读后总结** | 一本书读完（出现 `finishTime`）就基于全书划线批注，对比大众热门划线找你漏掉的，生成"这本书给了我什么" | 每日检测，事件触发 |

输出按书籍类型分叉：论说、历史、实用类用加粗关键词锚点，文学类保持纯散文。prompt 内置"反 AI 腔"规则，读起来像一个读了书的人在跟朋友分享，不像助手在交报告。

## 本地面板和 CLI 能做什么

双击版打开就是本地网页，也可以从命令行单独调用。这部分都不经过 Agent，零 LLM：

- **探索**：一句话召回相关划线，结果分「强呼应」和「可能相关」两层；也可以在概念图谱里漫游。
- **写作台**：左边写，右边实时冒出你读过的相关段落，点一下插入成引用。
- **洞见**：跨书呼应自动浮现，今天读的接上几个月前那本书。
- **书架和概念图谱**：按书翻划线；在概念网里点任一概念，找回它的相关划线。
- **CLI**：`weread recall`（找回划线）、`weread concepts`（概念图谱）、`weread export`（导出 Obsidian）、`weread ima`（同步 ima 知识库），可被 Alfred、Raycast、Obsidian、vim 等 shell-out 调用。

网页各页用法见 [references/web.md](references/web.md)。

---

## 安装

按你的身份二选一。

### 普通用户：下载本地应用，双击即用

到 [Releases](https://github.com/kaiker19/weread-skill-plus/releases/latest) 下载对应平台：

- **macOS**：下 `.dmg`，拖进「应用程序」打开
- **Windows**：下 `.zip`，解压后双击 `WeReadDashboard.exe`

首次打开有向导：填 WeRead API Key、全量同步、建语义索引（中文模型已内置，不用联网下载）。之后就是书架、探索、写作台、洞见、概念图谱的本地界面，数据全留本机。

> macOS 首次打开若提示「无法验证开发者」：打开「系统设置」的「隐私与安全性」，拉到底点「仍要打开」。

### Agent 用户：作为 Claude Code / OpenClaw 技能

```bash
npx skills add kaiker19/weread-skill-plus -y      # -y 跳过交互式 agent 选择（无 TTY / 让 agent 自动装时必须）
```

不加 `-y` 会进入交互式列表让你选装到哪个 agent。真终端里手动装可以这样选；agent 自动执行或无 TTY 环境下会卡在那里等输入。

> 它是一个 [Claude Code / OpenClaw](https://claude.com/claude-code) Agent Skill：脚本只输出数据，Agent 读了再用内置 prompt 合成总结，脚本本身不碰 LLM。

### 配置 API Key

前往 [weread-skills 页面](https://weread.qq.com/r/weread-skills) 获取 `WEREAD_API_KEY`，写入 skill 目录下的 `data/api_key` 文件（一行，只放 key）：

```bash
mkdir -p data
echo "wrk-xxxxxxxx" > data/api_key
```

### 首次全量同步

```bash
python3 lib/sync.py --force
```

> 首次同步按书架规模约需 3 到 10 分钟（每本书间隔 0.3s 限速）。之后每日增量同步只要数秒。

### 更新

```bash
npx skills update                         # 更新全部已装技能（别名 upgrade）
npx skills update wechat-reading-custom   # 只更新本技能（按技能名，不是仓库名）
```

更新不会动 `data/`，你的知识库和 API Key 都在这里，不受影响。

### 可选：语义向量索引

不装也能用（自动回退 jieba 字面匹配）。装上后召回升级为语义相似，「思维」「思考」「认知」这种同义也能连上：

```bash
pip install fastembed                   # 本地嵌入，首次自动下载中文模型 ~95MB
python3 lib/embedding.py --backfill     # 为历史划线生成向量（1 万条约 2 分钟，可续跑）
```

也可改用 embedding API（`data/embedding.json` 填 endpoint/key/model，智谱、通义、Jina、Ollama 都支持）。细节见 [SKILL.md](SKILL.md)。向量留本机，不外传。

---

## 依赖

> 下载的本地应用自带全部依赖，这里只针对 Agent / CLI 用法。

- Python 3.9+
- `certifi`：macOS 非系统 Python（Homebrew / python.org / pyenv）连微信读书 API 必需，否则 `CERTIFICATE_VERIFY_FAILED`，`pip install certifi` 即可；系统 python、Windows、Linux 自带可免
- `jieba`：跨书呼应分词，缺失自动降级 n-gram
- 可选 `fastembed` + `numpy`：语义向量索引（见上）

---

## 文档

- [SKILL.md](SKILL.md)：给 Agent 读的技能定义（接口、数据结构、执行模型）
- [references/web.md](references/web.md)：本地 Web 面板（书架、探索、写作台、洞见、概念图谱）的启动与各页用法

---

## 与官方 weread-skills 的关系

官方 skill（[.agents/skills/weread-skills/](.agents/skills/weread-skills/)）提供搜索、书架、笔记、书评、阅读统计等查询能力。本项目复用它的接口网关，专注做官方没有的三件事：主动总结、历史关联、本地沉淀。两者互补，不冲突。
