# 知微（Zhiwei）· 知网文献批量采集 Skill

> 用你自己的知网登录 Cookie，让 AI 在对话里帮你批量检索中文文献并导出表格。轻量、免费、无云端额度限制。

## 它能做什么

- 按 **主题 / 篇名 / 关键词 / 摘要 / 作者 / 来源 / 基金** 检索中国知网（CNKI），支持多个检索词、任意多页、自动去重
- 导出 CSV（UTF-8-BOM，Excel 直接打开）与 JSON，列为：
  `搜索词, 题名, 作者, 来源, 发表时间, 数据库, 被引量, 下载量, 详情链接, 关键词, 摘要, 单位, 基金, dbcode, filename`
- 可选 `--detail` 进入详情页补全摘要、关键词、作者单位、基金资助
- 面向 AI Agent 使用：安装后在对话中说一句话，Agent 会向你索取一次 Cookie 并完成抓取

## 安装

**方式一（推荐）**：把本仓库放到 WorkBuddy 的用户技能目录，然后重启/新开会话：

```bash
git clone https://github.com/chenkele8888/zhiwei.git ~/.workbuddy/skills/zhiwei
# Windows:  clone 到 C:\Users\<你>\.workbuddy\skills\zhiwei
```

也可以直接把 `SKILL.md`、`scripts/`、`references/` 复制进 `~/.workbuddy/skills/zhiwei/`。

**方式二**：下载 Release 里的 `zhiwei.zip`，解压到 `~/.workbuddy/skills/` 即可（保证解压后是 `zhiwei/SKILL.md` 结构）。

依赖只有 Python 3.9+ 与三个常见包：

```bash
pip install -r scripts/requirements.txt
# 国内镜像：pip install -r scripts/requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
```

## 使用

安装后，直接在对话里说：

> 用知微帮我抓知网文献：主题"研发支出资本化"，抓 3 页，带摘要

Agent 会：
1. 提示你登录 `https://kns.cnki.net`，按 `F12 → 网络 → 任意 kns.cnki.net 请求 → 请求标头 → 复制 Cookie:` 后面的整串；
2. 你把 Cookie 粘贴进对话，Agent 只在本地保存为 `cnki_cookie.txt` 并调用脚本，不会上传；
3. 先用 `--dry` 试抓 1 页验证有效，再批量抓取并交付 CSV。

> **注意**：请从浏览器"请求标头"里复制 Cookie（`HttpOnly` 字段用 `document.cookie` 拿不到，缺了会 403）。Cookie 等同登录态，只存在你本机；任务完成后可删除 `cnki_cookie.txt`。

### 命令行直接使用

```bash
# 先自检：单页、看前 2 条
python scripts/cnki_batch.py --kw "研发支出资本化" --cookie-file ./cnki_cookie.txt --dry

# 多词 × 多页，导出 CSV+JSON
python scripts/cnki_batch.py --kw "研发支出资本化" --kw "研发支出费用化" \
  --pages 3 --delay 1.5 --out ./知网_研发支出.csv --json ./知网_研发支出.json

# 按篇名检索，并补摘要/关键词/单位/基金
python scripts/cnki_batch.py --kw "研发支出资本化的动机与经济后果" --field TI --detail --out ./detail.csv

# 词表文件（每行一个检索词）
python scripts/cnki_batch.py --kw-file words.txt --pages 2 --out ./out.csv
```

常用参数：`--field SU|TI|KY|AB|AU|JN|FU`、`--pages N`、`--page-size 20`、`--delay 1.5`、`--detail`、`--raw-dir raw`、`--captcha 12345`（详见 `SKILL.md`）。

## 工作原理（简述）

知网新版检索页前端（KNS8s）在搜索时向 `https://kns.cnki.net/kns8s/brief/grid` POST 表单，返回结果区 HTML 片段。本技能复刻了浏览器实际发出的请求体：第 1 页为新检索参数；第 2 页起切换为翻页请求，并逐页携带响应 HTML 中 `hidTurnPage` 隐藏令牌（缺令牌会返回"暂无数据"，令牌不符可能触发图形验证码）。解析使用 BeautifulSoup 读取 `table.result-table-list` 各列。协议细节见 `references/cnki-protocol.md`。

## 免责声明与使用边界

- 本项目仅供个人学术检索与文献综述辅助，**请遵守知网用户协议及所在机构规定**，不要用于商业采集、批量下载全文或公开二次分发数据。
- 请保持低速顺序访问（默认 1.5 秒/次），不要并发、多机或高频请求；触发验证码时按提示人工输入，不做自动破解。
- Cookie 属于个人敏感凭据，本技能只在本机使用、不会上传；仓库不包含任何 Cookie 或抓取数据。
- 知网页面/接口可能随时改版，若失效欢迎提 Issue（请附脱敏后的现象与 `--raw-dir` 保存的 HTML 结构描述）。

## License

MIT
