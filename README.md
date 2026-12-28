# 微信读书扩展技能 · weread-skill-plus

把你在微信读书的划线、批注和跟 AI 聊透的想法，统一变成 Agent 随时能调的本地阅读知识库。书库保存在本机。使用在线 AI、远程向量服务或外部同步时，相应内容会发送给你选择的服务。

以前这个项目主打每晚自动推送总结，自己重度用了一段时间后发现，单向推送的总结其实很少细看，真正把一本书读进脑子里，往往是和 LLM 系统聊上十几轮，再把聊出来的判断沉淀下来。所以 v3 把主线放回了对话本身。

- **系统深聊**：告诉 AI 要聊哪本书，一键拉出全书划线、个人批注和相关旧书呼应，先拆出值得深挖的议题切口，陪你多轮追问碰撞，不再一上来交一份敷衍的读后报告。
- **沉淀复利**：聊透后把属于你的思考存回知识库（支持单书笔记和跨书专题），自动切段向量化，落盘可读 Markdown。之后读新书或写东西时，系统优先召回你过去沉淀的观点，而不只是摘抄的原话。
- **随时召回**：平时讨论问题或写文章时，AI 主动检索你这几年读过的所有书，把散落各书的沉淀笔记、批注和划线带进对话。
- **概念图谱**：读过的书自动连成概念网，按概念找回跨书思考。
- **外部打通**：一键导出 Obsidian（每本书一个 `.md`，外加专题沉淀和概念双链），或增量同步到腾讯 ima 知识库。
- **可选回顾**：原有的每日阅读回顾、周回顾、读后总结脚本完整保留，需要定时推送时可按需开启。

---

## 演示

> 2 分钟：一句话召回散落各书的思考、跨书呼应、概念图谱

https://github.com/user-attachments/assets/867c0e8d-0b88-4318-b417-e32d2fd683aa

---

## 安装 Skill（推荐）

支持 Claude Code、OpenClaw、Cursor、Codex 等兼容 Agent Skills 的工具，一行命令装好：

```bash
npx skills add kaiker19/weread-skill-plus -y
```

> `-y` 用来跳过交互式工具选择，让 Agent 自动执行或无 TTY 环境下必须带上。

装好后不需要记命令，直接跟你的 AI 说人话就行：

1. **初始化**：「帮我配置微信读书技能」（AI 会引导你到 [weread-skills 页面](https://weread.qq.com/r/weread-skills) 拿 `WEREAD_API_KEY`，写入 `data/api_key` 并完成首次全量同步）
2. **深聊一本书**：「跟我系统聊透刚读完的《人有人的用处》」
3. **写作或思考时召回**：「我在思考如何面对不确定性，从我读过的书里找找相关观点」
4. **聊完沉淀回库**：「把刚才聊出来的几点整理沉淀，存进这本书的笔记里」（或存成跨书专题笔记）
5. **导出知识库**：「把我的微信读书笔记导出到 Obsidian / 同步到 ima 知识库」

### 手动配置与更新

如果想自己跑命令初始化：

```bash
mkdir -p data
echo "wrk-xxxxxxxx" > data/api_key      # 或设环境变量 WEREAD_API_KEY
python3 cli/weread.py sync --force      # 首次全量同步约 3 到 10 分钟，之后增量仅数秒
```

开启本地语义向量检索（可选，不装会自动走关键词检索；装上后同义词、长问题和沉淀笔记都能语义召回）：

```bash
pip install fastembed numpy             # 首次自动下载中文模型约 95MB，向量留本机
python3 lib/embedding.py --backfill     # 为历史划线建索引，1 万条约 2 分钟，可中断续跑
```

也可改用 Embedding API，在 `data/embedding.json` 填 OpenAI 兼容端点（智谱、通义、Jina、Ollama 均支持），细节见 [SKILL.md](SKILL.md)。

更新技能（只替换代码，不动 `data/` 里的知识库、沉淀笔记和 Key）：

```bash
npx skills update wechat-reading-custom
```

---

## CLI 速查

不经过 Agent 也可以在终端直接调用，同一份本地 SQLite（`data/knowledge.db`）和语义索引：

```bash
python3 cli/weread.py status                                 # 检查 Key、书库、沉淀笔记与向量状态
python3 cli/weread.py sync                                   # 增量同步并补建向量（首次加 --force）
python3 cli/weread.py books [关键词]                          # 搜索或列出最近活跃的书
python3 cli/weread.py book "人有人的用处"                      # 拉取单书完整深聊上下文 + 跨书呼应
python3 cli/weread.py recall "如何面对风险和不确定性"           # 召回相关沉淀笔记、批注与划线
python3 cli/weread.py note save --book "人有人的用处" --stdin  # 保存单书沉淀并立即向量化（支持 --topic / --file）
python3 cli/weread.py note list                              # 查看已沉淀的单书与跨书专题笔记
python3 cli/weread.py concepts                               # 概念地图（概念簇与最强关联）
python3 cli/weread.py export --out <vault 目录>               # 导出 Obsidian markdown（含书与专题沉淀）
python3 cli/weread.py ima --kb <知识库名>                     # 增量同步已读书到腾讯 ima 知识库
```

软链 `cli/weread.py` 到 PATH 后即可直接敲 `weread`，可被 Alfred、Raycast、Obsidian、vim 等调用。

---

## 可选：定时回顾、本地面板与桌面版

### 定时阅读回顾（Cron）

如果你希望 Agent 按时主动推送回顾，原有脚本完整保留（脚本只产出 JSON，由 Agent 用内置 prompt 合成，脚本本身不调 LLM）：

| 能力 | 做什么 | 脚本 |
|------|--------|------|
| **阅读回顾** | 当天新增划线加批注，附跨书呼应；当天无新内容则随机浮现一条旧笔记 | `daily_review/daily_review.py` |
| **周回顾** | 汇总过去 7 天的划线和批注，提炼跨日主线与跨周回声 | `weekly_review/weekly_review.py` |
| **读后总结** | 检测新完读书，对比大众热门划线生成收尾回顾 | `book_summary/book_summary.py` |

### 本地 Web 面板与双击桌面版

在书架打开一本书，点「写读书笔记」开始写。也可以直接进「写作」写随笔。没有划线也能写。每本书的草稿分别缓存在当前浏览器，点「存为新笔记」会在本地书库和 Markdown 文件中另存一篇，保留以前的笔记和读后总结。写作台可查看最近 20 篇，后续同步时会补建向量索引。

想发社媒，点「复制给 Skill」，把草稿和要求粘贴到常用 AI 对话里即可。这个按钮不会直接发布。桌面版默认书库在 `~/.weread-skill-plus/`，Skill 默认使用安装目录的 `data/`。如果需要在同一台电脑上共用书库，可为 Skill 指定 `WEREAD_DATA_DIR` 为桌面版的目录，已有的两份书库不会自动合并。

想要可视化浏览书架、概念图谱、洞见和写作台，可以直接启动本地 Web 面板（见 [references/web.md](references/web.md)），或到 [Releases](https://github.com/kaiker19/weread-skill-plus/releases/latest) / [项目页](https://wereadskill.kaiker.cc/) 下载 macOS / Windows 桌面版（未签名，首次打开需在系统设置中放行）。

---

## 依赖

- Python 3.9+
- `certifi`：macOS 非系统 Python（Homebrew / python.org / pyenv）连微信读书 API 必需，`pip install certifi`
- `jieba`：无向量时的分词兜底，缺失自动降级 n-gram
- 可选 `fastembed` + `numpy`：本地语义向量索引

---

## 文档

- [SKILL.md](SKILL.md)：Agent 技能定义（意图路由、深聊/召回/沉淀命令、初始化流程）
- [prompts/deep_dialogue.md](prompts/deep_dialogue.md)：多轮系统深聊与思考沉淀协议
- [references/external-kb.md](references/external-kb.md)：Obsidian 导出与腾讯 ima 知识库同步
- [references/web.md](references/web.md)：本地 Web 面板与公开只读站部署

---

## 与官方 weread-skills 的关系

官方 skill（[.agents/skills/weread-skills/](.agents/skills/weread-skills/)）提供搜索、书架、笔记、书评、阅读统计等在线查询。本项目复用它的官方接口网关，专注做本地知识沉淀、跨书语义召回以及带着完整阅读记忆的深度对话，两者互补。
