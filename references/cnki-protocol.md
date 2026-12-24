# 知网(KNS8s)检索接口协议要点（2026-12 实测）

记录 `scripts/cnki_batch.py` 依循的接口细节，供知网改版时排错参考。所有请求均需带浏览器登录态 Cookie，UA 用普通桌面浏览器 UA，`Referer` 设为检索页 URL，`X-Requested-With: XMLHttpRequest`。

## 1. 检索接口

`POST https://kns.cnki.net/kns8s/brief/grid`，表单 `application/x-www-form-urlencoded; charset=UTF-8`，返回**结果区 HTML 片段**（不是 JSON）。

### 第 1 页（新检索 `build_new_search`）

| 字段 | 值 |
|---|---|
| `boolSearch` | `true` |
| `QueryJson` | 见下 |
| `pageNum` / `pageSize` | `1` / `20` |
| `sortField` / `sortType` | 空 |
| `dstyle` | `listmode` |
| `productStr` / `subject` / `language` / `uniplatform` | 空 |
| `aside` | `(主题：检索词)`，字段名随 `--field` 变化 |
| `searchFrom` | `资源范围：总库` |
| `CurPage` | `1` |

`QueryJson`（JSON 字符串）：

```json
{"Platform":"","Resource":"CROSSDB","Classid":"WD0FTY92","Products":"",
 "QNode":{"QGroup":[{"Key":"Subject","Title":"","Logic":0,
   "Items":[{"Field":"SU","Value":"检索词","Operator":"TOPRANK","Logic":0,"Vector":"","options":{},"Title":"主题"}],
   "ChildItems":[]}]},
 "ExScope":1,"SimpTrad":"0","SearchType":2,"Rlang":"CHINESE",
 "KuaKuCode":"YSTT4HG0,LSTPFY1C,EMRPGLPA,JUP3MUPD,MPMFIG1A,WQ0UVIAA,BLZOG7CK,PWFIRAGL,NN3FJMUV,NLBO1Z6R",
 "Expands":{},"View":"changeDBCh","SearchFrom":1}
```

### 第 2 页起（翻页 `build_turn_page`）

- 必须用第 1 页响应 HTML 里的隐藏域令牌：`<input id="hidTurnPage" type="hidden" value="...">`，作为表单字段 `turnpage` 提交；每翻一页返回新令牌，需逐页替换。
- 缺令牌或沿用旧令牌：`boolSearch=false` 时返回 `暂无数据`；`boolSearch=true` 重新提交则可能触发图形验证码。
- 翻页时的差异字段：
  - `boolSearch=false`，`aside=""`，去掉 `CurPage`
  - `sortField=PT`、`sortType=desc`、`boolSortSearch=false`
  - `QueryJson` 中 `SearchFrom=4`、`Products=CJFQ,CAPJ,ZHYX,CJTL,CDFD,CMFD,WBFD,CPFD,IPFD,CCND,SCSF,SCHF,SCSD,SNAD,CCJD,CJFN,CCVD`
  - 带 `turnpage=<令牌>`；`pageNum=<页码>`
- 浏览器还会带 `QueryJson.Expands.auc`（前端点击风控参数）与 `turnpage`；实测不带 `auc` 仅带令牌即可正常翻页。

> 旧版/其他文章里的 `GetGridTableHtml`、`/kns8/Brief/GetGridData`、`SearchHandler.ashx` 是 KNS8 时代接口，KNS8s 已不适用。

## 2. 结果 HTML 解析

- 行选择器：`table.result-table-list > tbody > tr`
- `td.seq input[value]`：导出 ID；`td.seq`：序号
- `a.fz14`（在 `td.name` 内）：题名 + 详情链接（`https://kns.cnki.net/kcms2/article/abstract?v=...`）；题名含 `<font color="red">` 高亮，用 `get_text("", strip=True)` 拼接
- `td.author`：作者（空格分隔 → 规范为 `;` 分隔）
- `td.source`：来源（期刊/学校/会议集）
- `td.date`：发表时间（`YYYY-MM-DD`）
- `td.data`：数据库类型文本（期刊/硕士/博士/中国会议/报纸…）
- `td.quote`：被引量，形如 `被引:12`，0 时为空
- `td.download`：下载量数字
- `td.operat [data-dbname]`：`data-filename` 为知网 filename
- 总数：`span.pagerTitleCell` 文本 `共找到 633 条结果`

## 3. 详情页（`--detail`）

`GET 详情链接`（带 Cookie，Referer 任意 `https://kns.cnki.net/`），新版 kcms2 页面：

- 摘要/关键词/基金：`.rowtit` 块，文本分别以 `摘要：` / `关键词：` / `基金资助：` 开头；关键词为 `<a>` 列表
- 单位：作者下方第二个 `h3.author`，或 `a[href*="/organ/detail"]` 的文本
- 硕士论文详情页不展示摘要（只有导师/学科专业等），摘要为空属正常

## 4. 反爬与验证

- 无 Cookie / Cookie 失效：POST 返回 `403`，响应体 JSON 的 `message` 为 `https://kns.cnki.net/verify/home?...` 滑块验证地址。
- 翻页异常（令牌缺失、排序不符、高频）：返回 `vericodeForm` HTML（`id="vericode"`，图片 `/kns8s/brief/verifycode?t=...`）。
- 通过流程：`GET /kns8s/brief/verifycode?t=<ms>` 取图片 → `POST /kns8s/brief/checkcode` 表单 `vericode=<5位>`，返回空/`0`/`false` 表示通过 → 重发原请求。
- 保持 `--delay` ≥1.5 秒、顺序请求，正常不会触发验证码；不要并发。

## 5. 排错顺序

1. `--dry --raw-dir raw` 看第 1 页原始 HTML 与解析结果；
2. 403 → 更新 Cookie；
3. 能出第 1 页但翻页 0 条 → 检查 `extract_turnpage()` 是否还能匹配到 `hidTurnPage`，以及第 2 页请求体字段是否与上文一致；
4. 字段空 → 对照第 2 节选择器，必要时更新 `parse_grid()` / `parse_detail()`。
