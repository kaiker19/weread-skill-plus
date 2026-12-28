---
name: wechat-reading-custom
description: 微信读书个人阅读外脑，支持把读书笔记、读后感草稿整理成保留个人口吻的社媒短文。带着你在微信读书的全部划线、批注与过往沉淀陪你多轮深聊一本书或跨书议题；平时思考写作时主动语义召回历史阅读；聊完一键沉淀回库并自动向量化参与后续召回；也支持导出 Obsidian / 同步腾讯 ima 以及可选的每日/周/读后自动回顾。
version: 3.1.0
---

# 微信读书个人阅读外脑 (`wechat-reading-custom`)

把微信读书的划线、批注和你跟 AI 多轮深聊沉淀下来的思考，统一收进本地 SQLite 语义知识库（`data/knowledge.db`），让 Agent 真正记住你读过的所有书，在深聊和写作时越用越懂你。

> **路径约定（全 Agent 通用）**：下文所有相对路径（`cli/weread.py`、`prompts/*.md`、`lib/*.py` 等）均相对于**本 `SKILL.md` 所在目录**（记作 `<SKILL_DIR>`）。执行命令时请先 `cd <SKILL_DIR>` 或使用绝对路径 `<SKILL_DIR>/cli/weread.py`——**不要**硬编码 `~/.openclaw/...`，以兼容 Claude Code / OpenClaw / Cursor / Codex / Antigravity 等所有环境。

---

## 意图路由（收到用户请求先查这张表）

| 用户意图 / 常见说法 | 对应动作 |
|---|---|
| 「帮我配置微信读书技能 / 同步一下 / 看看书库状态」 | 执行「能力零：一键初始化与同步」（`weread.py status` → `sync`） |
| 「跟我深聊《xxx》 / 聊聊刚读完的书 / 帮我消化这本书」 | **先** `weread.py book "<书名>"` 拉上下文 → **再读** `prompts/deep_dialogue.md` 进入多轮深聊 |
| 「整理这段读后感 / 改成一条社媒短文 / 我从写作台复制了草稿」 | 优先按下方「从草稿到读后感」处理，有原稿即可开始 |
| 「我在写 xxx / 我之前在哪本书读过 xxx / 结合我读过的书聊聊 xxx」 | 执行 `weread.py recall "<完整问题或想法>"`，将召回的沉淀笔记、批注、划线带入对话 |
| 「把刚才聊的整理沉淀下来 / 存成读书笔记 / 存成专题笔记」 | 按 `prompts/deep_dialogue.md` 阶段三整理 → 确认后执行 `weread.py note save --stdin` 落库并向量化 |
| 「看看我沉淀过哪些笔记 / 最近读了哪些书 / 我的概念地图」 | 执行 `weread.py note list` / `note show` / `books` / `concepts` |
| 「导出到 Obsidian / 同步到 ima 知识库」 | **先读** [references/external-kb.md](references/external-kb.md)，再执行 `export` / `ima` |
| 「做一下今日回顾 / 周回顾 / 读后总结 / 设置定时推送」 | 见下方「可选能力：定时回顾与主动推送」 |

**原则**：
- 当用户在日常对话里讨论观点、写作卡壳、或提及“我以前读过……”时，**主动**调用 `weread.py recall`，把用户自己的历史沉淀和划线带进来，不必等用户背出命令名。
- 召回结果中优先级为：**沉淀笔记 (`note`) > 个人批注 (`review`) > 原始划线 (`highlight`)**。引用时说明来源书名/专题名。
- 脚本本身**不调用 LLM**（除显式请求抽概念外），所有对话、提炼与合成均由当前 Agent 自身完成，无需额外配置模型 Key。

---

## 从草稿到读后感

- 有草稿时先保留用户的判断、生活细节和口吻，围绕一个具体触动整理。要发社媒时，直接给一版可复制的短文。没有草稿时，先问“读完后你最想跟朋友聊哪一点？”
- 这条路径优先于常规召回。没有划线、没有同步书库或用户只想润色时，直接用现有文字，无需初始化。只有用户需要对照原文或寻找旧观点时，才查书或召回，最多补一两条真正相关的材料，标清出处。不要把个人批注当成作者原话，不编造引文和经历。
- 不自动发布或写回。用户想保存时，先确认目标书库与书名。桌面版默认在 `~/.weread-skill-plus/`，Skill 默认在自身 `data/`，二者可能不同。保存独立稿件用 `--new --no-sync-summary`，保留原笔记和读后总结。

## 能力零：一键初始化与同步

收到「配置 / 检查 / 同步」请求时，先跑状态自检：

```bash
python3 cli/weread.py status
```

按检查结果逐步引导用户完成（每步用人话讲清，不甩大段报错）：

1. **未配置 API Key**：请用户前往 <https://weread.qq.com/r/weread-skills> 获取 `WEREAD_API_KEY`（`wrk-` 开头），写入 `<SKILL_DIR>/data/api_key`（一行，只放 key）或设置环境变量 `WEREAD_API_KEY`。
2. **首次全量同步**：
   - 执行前先用一句话提醒用户：“正在全量同步书架和划线，按书架规模大概需要 3–10 分钟，请稍候。”
   - 执行：
     ```bash
     python3 cli/weread.py sync --force
     ```
   - 之后日常增量同步只需数秒：`python3 cli/weread.py sync`（无需耗时提醒）。
3. **可选：开启语义向量检索**（不装也能用关键词检索；装上后同义词、长问题和沉淀笔记都能语义召回）：
   - 方式 A（本地，推荐，零 Key、不出本机）：`pip install fastembed numpy`，然后 `python3 lib/embedding.py --backfill`（首次自动下载 ~95MB 中文模型，1 万条约 2 分钟，可中断续跑；执行前先一句话告知耗时）。
   - 方式 B（Embedding API）：在 `data/embedding.json` 写入 OpenAI 兼容配置：
     ```json
     {"endpoint": "https://api.openai.com/v1/embeddings", "api_key": "sk-...", "model": "text-embedding-3-small"}
     ```
     （智谱 / 通义 / Jina / Ollama 等 OpenAI 兼容端点均可。）
   - 首次之后，每次 `weread.py sync` 和 `weread.py note save` 都会自动增量嵌入，无需再手动 backfill。

---

## 能力一：系统深聊一本书或跨书议题（核心）

这是本技能的主工作流：**把微信读书当作“共读讨论的原材料库”，而不是一次性摘要流水线。**

1. **不知道具体书名时**，先列最近活跃书籍让用户选：
   ```bash
   python3 cli/weread.py books -n 15
   python3 cli/weread.py books "关键词"
   ```
2. **单书深聊**：一次性拉取本书元信息、已有沉淀/总结、概念标签、全部个人批注、分章划线，以及全库最相关的跨书呼应与过往沉淀：
   ```bash
   python3 cli/weread.py book "<书名或book_id>"
   # 划线极多且需要全部原文时加 --all；只要结构化数据时加 --json
   ```
   - 如果用户刚读完还没同步，先跑一次 `python3 cli/weread.py sync`（数秒）。
3. **跨书议题深聊**：用完整问题（比单词准得多）多次召回相关阅读记忆：
   ```bash
   python3 cli/weread.py recall "<完整问题或想法>" -n 12
   ```
4. **严格按 [prompts/deep_dialogue.md](prompts/deep_dialogue.md) 推进多轮对话**：
   - 第一轮**不吐长篇读后总结**，先给 3–4 个最有张力的切口 + 1–2 条跨书/过往沉淀参照，让用户选从哪聊起；
   - 对话中途出现新概念或隐约撞上旧书时，随时再调 `weread.py recall`；
   - 聊透后转入「能力三：沉淀回库」。

---

## 能力二：随时语义召回与概念地图

写作、思考决策、复盘某个概念，或任何需要翻查个人阅读积累的时刻直接调用：

```bash
# 按想法、问题或一段话召回（同时检索：沉淀笔记 > 批注 > 划线）
python3 cli/weread.py recall "<想法或完整问题>"
python3 cli/weread.py recall "<...>" -n 12 --min-sim 0.55     # 放宽召回范围
python3 cli/weread.py recall "<...>" --type note               # 只查我过去沉淀过的观点
python3 cli/weread.py recall "<...>" --json                    # 结构化输出

# 查看全库概念地图（概念簇 + 最强跨书关联，纯本地向量）
python3 cli/weread.py concepts
python3 cli/weread.py concepts --extract   # 可选：用 data/llm.json 给缺概念的已读书抽概念
```

**检索提示**：用完整问题（如“如何面对风险和不确定性”“AI 时代人的主体性何去何从”）比敲单个词召回准确得多。

---

## 能力三：沉淀对话成果回库（复利核心）

多轮深聊结束后，把属于用户的清晰思考沉淀回知识库。保存时会自动完成四件事：
1. 写入 SQLite `notes` 表；
2. 落盘一份带 YAML frontmatter 的可读 Markdown 到 `data/notes/`；
3. 按 `【小标题】` / `##` 标题与段落切块入 `note_chunks`，并**立即向量化**写入 `embeddings`（在后续 `recall` 和跨书呼应里权重高于原始划线和批注）；
4. 单书沉淀默认同步更新 `summaries(book_completion)`，让 `export` / `ima` / 本地面板保持一致。

```bash
# 保存单书沉淀（推荐通过 --stdin 写入，避免引号转义问题）
python3 cli/weread.py note save --book "<书名或book_id>" --tags "标签1,标签2" --stdin <<'EOF'
<按 prompts/deep_dialogue.md 阶段三整理好的笔记正文>
EOF

# 保存跨书专题沉淀（围绕某一命题综合多本书聊出的思考）
python3 cli/weread.py note save --topic "<专题名>" --related "书名1,书名2" --tags "标签1,标签2" --stdin <<'EOF'
<笔记正文>
EOF

# 从已有 Markdown 文件导入沉淀
python3 cli/weread.py note save --book "<书名>" --file /path/to/note.md

# 查看与管理已沉淀的笔记
python3 cli/weread.py note list
python3 cli/weread.py note list --kind topic
python3 cli/weread.py note show "<note_id或标题关键词>"
python3 cli/weread.py note delete "<note_id>"
```

默认同书/同专题再次保存会覆盖更新（保持一份最新定稿）；如需另存一篇新笔记加 `--new`。

---

## 能力四：导出 / 同步到外部知识库（Obsidian / 腾讯 ima）

把划线、批注、**深聊沉淀笔记**、读后总结导出到 **Obsidian**（单书 `.md` + `_专题笔记/` + 概念 `[[双链]]`）或增量灌进 **腾讯 ima 知识库**：

- 用户说「导出到 Obsidian / 导出 markdown / 同步到我的笔记库」→ `python3 cli/weread.py export --out <vault 目录>`
- 用户说「存进 ima / 同步到 ima 知识库 / 导入 ima」→ `python3 cli/weread.py ima --kb <知识库名>`

触发任一时，**先读 [references/external-kb.md](references/external-kb.md)** 再按其操作（含凭证配置、只读镜像说明、限速与局限）。

---

## 可选能力：定时回顾与主动推送（Cron）

如果你仍希望 Agent 按时间点主动推回顾（或用户主动要求“给我做一下今日/本周/读后回顾”），所有旧版脚本完整保留并兼容：

| 能力 | 脚本 | 合成 Prompt | 说明 |
|---|---|---|---|
| **每日阅读回顾** | `python3 daily_review/daily_review.py` | `prompts/daily_summary.md` | 当天新增划线+批注+跨书呼应；空日推一条历史回声。也可作为“今晚要不要深聊这个问题”的轻触发器 |
| **周回顾** | `python3 weekly_review/weekly_review.py` | `prompts/weekly_summary.md` | 汇总过去 7 天主线 + 跨周回声 |
| **读后总结** | `python3 book_summary/book_summary.py` | `prompts/book_summary.md` | 检测新完读书（`finishTime`）并对比大众热门划线；首次部署先跑 `--mark-read` 避开历史积压。写回用 `python3 lib/save_summary.py --book-id <id> --stdin`（加 `--as-note` 可同时向量化） |
| **原始 JSON 导出** | `python3 notes_export/notes_export.py [关键词]` | — | 导出纯 JSON 划线文件 |

执行模型：脚本拉数入库并在 stdout 输出 `[AGENT_*_DATA]` JSON，Agent 读取对应 `prompt_ref` 合成后回复用户。

---

## 本地底座、依赖与更新

- **数据目录**：默认 `<SKILL_DIR>/data/`（可通过环境变量 `WEREAD_DATA_DIR` / `WEREAD_KB_PATH` 自定义）。包含 `knowledge.db`、`api_key`、`notes/*.md`（均不提交 git）。
- **依赖**：
  - Python 3.9+（HTTP 走内置 `urllib`，不依赖 `curl`）
  - `certifi`：macOS 非系统 Python（Homebrew / python.org / pyenv）连 `i.weread.qq.com` 必需，`pip install certifi`
  - `jieba`：无向量时的分词兜底，缺失自动降级 n-gram
  - 可选 `fastembed` + `numpy`：本地语义向量检索（或用 `data/embedding.json` 接 Embedding API）
- **可选图形面板**：如需在浏览器里看书架 / 探索图谱 / 写作台 / 洞见，见 [references/web.md](references/web.md)。
- **更新本技能**（只更新代码，不动 `data/` 里的知识库、沉淀笔记和 API Key）：
  ```bash
  npx skills update wechat-reading-custom
  ```
