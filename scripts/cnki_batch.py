# -*- coding: utf-8 -*-
"""
CNKI(中国知网) 文献批量采集器 —— 用自己的登录 Cookie 批量抓取检索结果。

原理：带着登录态 Cookie 请求知网新版检索接口 https://kns.cnki.net/kns8s/brief/grid ，
解析返回的文献列表 HTML。不依赖任何第三方采集平台，Cookie 只保存在本机。

用法示例：
    python cnki_batch.py --kw "研发支出资本化" --kw "研发支出 费用化" --pages 3 \
        --out ./cnki_out.csv

    # 抓摘要/关键词/单位/基金（每篇多一次请求）
    python cnki_batch.py --kw "研发支出资本化" --pages 2 --detail --out ./cnki_detail.csv

Cookie 获取（Edge / Chrome）：
    1) 打开 https://kns.cnki.net 并登录，确认能看到检索结果；
    2) F12 -> 网络(Network) -> 刷新 -> 点任意 kns.cnki.net 的请求；
    3) 请求标头里复制 Cookie: 后面整串（HttpOnly 字段用 document.cookie 取不到）；
    4) 保存到当前目录 cookie.txt（或 --cookie "..." / --cookie-file 路径 /
       环境变量 CNKI_COOKIE_FILE）。也支持 Cookie-Editor 导出的 JSON 数组、Netscape cookies.txt。

仅限个人学术检索用途，请保持低速顺序访问（默认 1.5 秒/次），勿并发或传播数据。
"""
import argparse
import csv
import json
import os
import random
import re
import sys
import time
from html import unescape
from pathlib import Path
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

BASE = "https://kns.cnki.net"
GRID_API = BASE + "/kns8s/brief/grid"
HOME = BASE + "/kns8s/defaultresult/index"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36 Edg/143.0.0.0")

KUAKU = "YSTT4HG0,LSTPFY1C,EMRPGLPA,JUP3MUPD,MPMFIG1A,WQ0UVIAA,BLZOG7CK,PWFIRAGL,NN3FJMUV,NLBO1Z6R"
QUERY_PRODUCTS = "CJFQ,CAPJ,ZHYX,CJTL,CDFD,CMFD,WBFD,CPFD,IPFD,CCND,SCSF,SCHF,SCSD,SNAD,CCJD,CJFN,CCVD"
SEARCH_FROM_TEXT = "资源范围：总库"

FIELDS = {
    "SU": "主题", "TI": "篇名", "KY": "关键词", "AB": "摘要",
    "FT": "全文", "AU": "作者", "FI": "第一作者", "AF": "作者单位",
    "JN": "文献来源", "FU": "基金", "CLC": "分类号", "DOI": "DOI",
}

# 知网库代码 -> 数据库类型（检索结果 td.data 缺失时的兜底）
DBCODE_NAME = {
    "CJFD": "期刊", "CJFQ": "期刊", "CJFN": "期刊", "CAPJ": "期刊",
    "CMFD": "硕士", "CDFD": "博士", "CDFJ": "博士", "CMZD": "硕士",
    "CCND": "报纸", "CIPD": "会议", "CCJD": "辑刊", "CCVD": "辑刊",
    "SNAD": "年鉴", "BDZK": "百科", "CISD": "标准", "GXDB": "成果",
    "CJAL": "期刊", "OWFD": "外文", "WWJD": "外文",
}

OUT_COLS = ["搜索词", "题名", "作者", "来源", "发表时间", "数据库",
            "被引量", "下载量", "详情链接", "关键词", "摘要", "单位", "基金",
            "dbcode", "filename"]


# ---------------------------------------------------------------- cookie 解析
def parse_cookie(text: str) -> dict:
    """支持三种格式：请求头原始串 / JSON 数组(Cookie-Editor) / Netscape cookies.txt"""
    text = text.strip().lstrip("\ufeff")
    if not text:
        return {}
    # JSON 数组
    if text.startswith("["):
        try:
            arr = json.loads(text)
            return {c["name"]: c["value"] for c in arr if c.get("name")}
        except Exception:
            pass
    cookies = {}
    # Netscape cookies.txt（7 列，制表符）
    if "\t" in text and any(".cnki.net" in ln for ln in text.splitlines()):
        for ln in text.splitlines():
            if ln.startswith("#") or not ln.strip():
                continue
            p = ln.split("\t")
            if len(p) >= 7 and "cnki" in p[0]:
                cookies[p[5]] = p[6]
        if cookies:
            return cookies
    # 原始 Cookie 头（可能带 "Cookie:" 前缀）
    text = re.sub(r"(?i)^\s*cookie\s*:\s*", "", text)
    for part in text.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            k = k.strip()
            if k:
                cookies[k] = v.strip()
    return cookies


# ---------------------------------------------------------------- 查询构造
# 以下字段结构按 2026-12 知网新版检索页(浏览器实际发出的请求)复刻：
#   第1页   boolSearch=true ，带 aside/CurPage；
#   第2页起 boolSearch=false，必须带第1页返回HTML里的 hidTurnPage 令牌(翻页后令牌会轮换)，
#           否则知网返回“暂无数据”；令牌、排序等对不上还可能被要求输图形验证码。
def _query_json(kw: str, field: str, search_from: int):
    f = field.upper()
    k = kw.strip()
    item = {"Field": f, "Value": k, "Operator": "TOPRANK", "Logic": 0,
            "Vector": "", "options": {}, "Title": FIELDS.get(f, "主题")}
    return {
        "Platform": "", "Resource": "CROSSDB", "Classid": "WD0FTY92", "Products": "",
        "QNode": {"QGroup": [{"Key": "Subject", "Title": "", "Logic": 0,
                              "Items": [item], "ChildItems": []}]},
        "ExScope": 1, "SimpTrad": "0", "SearchType": 2, "Rlang": "CHINESE",
        "KuaKuCode": KUAKU, "Expands": {}, "View": "changeDBCh", "SearchFrom": search_from,
    }


def _qjson(q) -> str:
    return json.dumps(q, ensure_ascii=False, separators=(",", ":"))


def build_new_search(kw: str, field: str, page_size: int) -> dict:
    f = field.upper()
    return {
        "boolSearch": "true",
        "QueryJson": _qjson(_query_json(kw, f, 1)),
        "pageNum": "1",
        "pageSize": str(page_size),
        "sortField": "",
        "sortType": "",
        "dstyle": "listmode",
        "productStr": "",
        "aside": f"({FIELDS.get(f, '主题')}：{kw.strip()})",
        "searchFrom": SEARCH_FROM_TEXT,
        "subject": "",
        "language": "",
        "uniplatform": "",
        "CurPage": "1",
    }


def build_turn_page(kw: str, field: str, page: int, page_size: int, turnpage_token: str) -> dict:
    f = field.upper()
    q = _query_json(kw, f, 4)  # SearchFrom=4 表示翻页请求
    q["Products"] = QUERY_PRODUCTS
    return {
        "boolSearch": "false",
        "QueryJson": _qjson(q),
        "pageNum": str(page),
        "pageSize": str(page_size),
        "sortField": "PT",
        "sortType": "desc",
        "dstyle": "listmode",
        "boolSortSearch": "false",
        "productStr": "",
        "aside": "",
        "searchFrom": SEARCH_FROM_TEXT,
        "subject": "",
        "turnpage": turnpage_token,
        "language": "",
        "uniplatform": "",
    }


def extract_turnpage(html: str) -> str:
    m = re.search(r'id="hidTurnPage"[^>]*?value="([^"]*)"', html)
    if not m:
        m = re.search(r'value="([^"]*)"[^>]*?id="hidTurnPage"', html)
    return m.group(1) if m else ""


def make_session(cookies: dict) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Host": "kns.cnki.net",
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "Origin": BASE,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    })
    for k, v in cookies.items():
        s.cookies.set(k, v, domain="kns.cnki.net", path="/")
    return s


# ---------------------------------------------------------------- 解析
def _txt(node) -> str:
    if node is None:
        return ""
    t = node.get_text(" ", strip=True)
    return re.sub(r"\s+", " ", t).strip()


def parse_grid(html: str):
    """解析 brief/grid 返回的 HTML 片段，返回 (rows, total)。"""
    soup = BeautifulSoup(html, "lxml")
    rows = soup.select("table.result-table-list > tbody > tr")
    if not rows:
        rows = [tr for tr in soup.select("tr") if tr.select_one("td.name")]
    out = []
    for tr in rows:
        a = tr.select_one("td.name a.fz14") or tr.select_one("td.name a")
        if a is None:
            continue
        href = a.get("href", "")
        if href and not href.startswith("http"):
            href = urljoin(BASE, href)
        title = re.sub(r"\s+", " ", a.get_text("", strip=True)).strip()
        author = _txt(tr.select_one("td.author"))
        author = re.sub(r"[\s;；]+", ";", author).strip(";")
        cited = _txt(tr.select_one("td.quote"))
        cited = re.sub(r"^被引[：:]?\s*", "", cited)
        # 下载量：不同版本 class 可能不同，按 class 含 download 或列位置兜底
        dl_node = tr.select_one("td.download") or tr.select_one("td[class*=down]")
        download = _txt(dl_node)
        oper = tr.select_one("td.operat > [data-dbname]")
        tds = tr.find_all("td", recursive=False)
        cls = [td.get("class") or [] for td in tds]
        db = _txt(tr.select_one("td.data"))
        db = re.sub(r"^[\[\(【]\s*[A-Za-z]\s*[\]\)】]\s*", "", db).strip()
        # 链接参数里的 dbcode / filename
        dbcode = ""
        m = re.search(r"[?&]dbcode=([^&]+)", href, re.I)
        if m:
            dbcode = m.group(1).upper()
        if not db or len(db) <= 2:
            # 列文本缺失/只有 [J] 这类缩略标记时，按库代码兜底
            db = DBCODE_NAME.get(dbcode, db)
        filename = oper.get("data-filename", "") if oper else ""
        if not filename and oper is not None:
            filename = oper.get("data-fileName", "") or ""
        out.append({
            "题名": title,
            "作者": author,
            "来源": _txt(tr.select_one("td.source")),
            "发表时间": _txt(tr.select_one("td.date")),
            "数据库": db,
            "被引量": cited,
            "下载量": download,
            "详情链接": href,
            "dbcode": dbcode,
            "filename": filename,
            "export_id": (tr.select_one("td.seq input").get("value", "")
                          if tr.select_one("td.seq input") is not None else ""),
            "_classes": ";".join(".".join(c) for c in cls),
        })
    total = None
    text = soup.get_text(" ", strip=True)
    mt = re.search(r"共(?:找到)?\s*([\d,，]+)\s*条", text)
    if mt:
        total = int(mt.group(1).replace(",", "").replace("，", ""))
    else:
        m2 = re.search(r'"(?:total|totalCount|Total)"\s*:\s*"?(\d+)', html)
        if m2:
            total = int(m2.group(1))
    return out, total


def parse_detail(html: str) -> dict:
    """提取详情页(kcms2)的 摘要/关键词/单位/基金。解析不到留空（如硕士论文页面本身不给摘要）。"""
    soup = BeautifulSoup(html, "lxml")
    res = {"摘要": "", "关键词": "", "单位": "", "基金": ""}
    # 新版详情页右侧信息条：<div class="rowtit">摘要： ...</div>
    rowtis = soup.select(".rowtit")
    # 摘要
    for n in rowtis:
        t = re.sub(r"\s+", " ", n.get_text(" ", strip=True))
        if t.startswith("摘要"):
            t = re.sub(r"^摘要[：:]\s*", "", t).strip()
            if len(t) > 15:
                res["摘要"] = t
                break
    if not res["摘要"]:
        for sel in ["#ChDivSummary", "div.abstract-text", "div.abstract", ".abstract",
                    "span.abstract-text"]:
            nodes = soup.select(sel)
            if nodes:
                t = re.sub(r"\s+", " ", nodes[0].get_text(" ", strip=True))
                t = re.sub(r"^摘要[：:]\s*", "", t).strip()
                if len(t) > 15:
                    res["摘要"] = t
                    break
    if not res["摘要"]:
        meta = soup.select_one("meta[name=description]")
        if meta and len(meta.get("content", "")) > 20:
            res["摘要"] = meta.get("content", "").strip()
    # 关键词：同样在 rowtit 里，<a>列表
    for n in rowtis:
        t = n.get_text(" ", strip=True)
        if t.startswith("关键词"):
            kws = [re.sub(r"[\s;；]+", "", a.get_text("", strip=True)) for a in n.select("a")]
            kws = [k for k in kws if k]
            if kws:
                res["关键词"] = ";".join(kws) + ";"
                break
    if not res["关键词"]:
        for sel in [".keywords a", "#ChDivKeyWord a", "p.keywords a"]:
            kws = [re.sub(r"[\s;；]+", "", _txt(n)) for n in soup.select(sel)]
            kws = [k for k in kws if k]
            if kws:
                res["关键词"] = ";".join(kws) + ";"
                break
    if not res["关键词"]:
        meta = soup.select_one("meta[name=keywords]")
        if meta and meta.get("content"):
            res["关键词"] = meta["content"].strip()
    # 基金：rowtit 里 基金资助
    for n in rowtis:
        t = n.get_text(" ", strip=True)
        if t.startswith("基金"):
            t = re.sub(r"^基金(资助)?[：:]\s*", "", t).strip()
            if t:
                res["基金"] = t
                break
    # 单位：作者下方的机构链接（/kcms2/organ/detail?...），与 作者 的 h3.author 区分开
    orgs = []
    for a in soup.select('a[href*="/organ/detail"]'):
        t = _txt(a)
        if t and t not in orgs:
            orgs.append(t)
    if orgs:
        res["单位"] = ";".join(orgs)
    else:
        for sel in ["div.orgn", ".orgn", "span.orgn", "#ChDivOrganization"]:
            n = soup.select_one(sel)
            if n and _txt(n):
                res["单位"] = re.sub(r"\s+", " ", _txt(n))
                break
    return res


# ---------------------------------------------------------------- 主流程
def fetch_grid(sess, body: dict, referer: str, retries: int = 3, timeout: int = 20):
    headers = {"Referer": referer, "X-Requested-With": "XMLHttpRequest"}
    last = None
    for attempt in range(retries):
        try:
            r = sess.post(GRID_API, data=body, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            last = f"网络异常: {e}"
            time.sleep(2 + attempt * 2)
            continue
        if r.status_code == 200:
            if "vericodeForm" in r.text or 'id="vericode"' in r.text:
                return None, ("CAPTCHA", r.text)
            t = r.text.lstrip("\ufeff \r\n")
            # 个别情况下验证拦截会以 200 + JSON 形式返回
            if t.startswith("{") and '"message"' in t[:400] and "result-table-list" not in t:
                try:
                    return None, ("COOKIE", str(json.loads(t).get("message", "")))
                except Exception:
                    return None, ("COOKIE", t[:200])
            return r.text, None
        if r.status_code == 403:
            msg = ""
            try:
                msg = r.json().get("message", "")
            except Exception:
                msg = r.text[:200]
            return None, ("COOKIE", msg)
        last = f"HTTP {r.status_code}: {r.text[:150]}"
        time.sleep(1.5 + attempt)
    return None, ("ERR", last)


def solve_captcha(sess, html, cap_dir: Path, tries: int = 3, auto_code: str = "",
                  wait_file: Path = None, wait_sec: int = 240) -> bool:
    """知网翻页触发图形验证码时的人工输入流程（等价于在浏览器里手输）：
    GET  /kns8s/brief/verifycode 取图 -> 打印图片路径给用户看 -> input() 输入 -> POST /kns8s/brief/checkcode
    返回 True 表示验证通过，可重发刚才那一页请求。auto_code 用于非交互时预先给出验证码。"""
    cap_dir.mkdir(parents=True, exist_ok=True)
    for i in range(tries):
        img_url = BASE + "/kns8s/brief/verifycode?t=" + str(int(time.time() * 1000))
        try:
            r = sess.get(img_url, headers={"Referer": HOME, "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8"}, timeout=20)
        except requests.RequestException as e:
            print(f"[!] 取验证码图片失败: {e}")
            return False
        if r.status_code != 200 or len(r.content) < 300:
            print(f"[!] 取验证码图片失败: HTTP {r.status_code}")
            return False
        img_path = cap_dir / f"captcha_{time.strftime('%H%M%S')}_{i + 1}.png"
        img_path.write_bytes(r.content)
        if auto_code:
            code = auto_code
        else:
            print(f"\n[验证码] 知网翻页需要图形验证码，图片已存到:\n    {img_path}\n"
                  f"    请打开图片，把里面的 5 位字符输入后回车；或写入文件 {wait_file or 'captcha_code.txt'}。")
            code = ""
            try:
                code = input("验证码> ").strip()
            except (EOFError, KeyboardInterrupt):
                code = ""
            if not code and wait_file is not None:
                # 非交互终端（stdin 不可用）：轮询等待把验证码写进文件
                try:
                    wait_file.unlink()
                except OSError:
                    pass
                print(f"     stdin 不可用，改为等待文件 {wait_file}（如 echo 12345 > captcha_code.txt ），最多 {wait_sec} 秒…")
                deadline = time.time() + wait_sec
                while time.time() < deadline:
                    if wait_file.exists():
                        code = wait_file.read_text(encoding="utf-8-sig", errors="ignore").strip()
                        if code:
                            try:
                                wait_file.unlink()
                            except OSError:
                                pass
                            break
                    time.sleep(0.5)
                if not code:
                    print("[!] 等待验证码超时，已停止。")
                    return False
            elif not code:
                print("\n[!] 未输入验证码，已停止。")
                return False
        if not code:
            continue
        try:
            ck = sess.post(BASE + "/kns8s/brief/checkcode", data={"vericode": code},
                           headers={"Referer": HOME, "X-Requested-With": "XMLHttpRequest"}, timeout=20)
        except requests.RequestException as e:
            print(f"[!] 提交验证码网络异常: {e}")
            return False
        txt = ck.text.strip().strip('"')
        if txt in ("", "0", "false", "False", "null"):
            print("[验证码] 通过")
            return True
        print(f"[验证码] 未通过（{txt[:60]}），换一张重试…")
        auto_code = ""
        time.sleep(1.0)
    print("[!] 验证码多次未通过，已停止当前页。")
    return False


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="本地知网批量文献采集（Cookie 登录态）")
    ap.add_argument("--kw", action="append", default=[], help="检索词，可多次传入")
    ap.add_argument("--kw-file", default="", help="检索词文件，每行一个")
    ap.add_argument("--field", default="SU", help="检索字段：SU主题(默认)/TI篇名/KY关键词/AB摘要/AU作者/JN来源/FU基金")
    ap.add_argument("--pages", type=int, default=1, help="每个检索词最多抓取页数（默认1）")
    ap.add_argument("--page-size", type=int, default=20, help="每页条数，默认20（知网一般最大50）")
    ap.add_argument("--cookie", default="", help="Cookie 字符串（直接传整串，适合 agent 调用）")
    ap.add_argument("--cookie-file", default="", help="Cookie 文件路径（默认依次找 $CNKI_COOKIE_FILE、./cnki_cookie.txt、./cookie.txt、脚本目录 cookie.txt）")
    ap.add_argument("--out", default="", help="输出 CSV 路径")
    ap.add_argument("--json", default="", help="同时输出 JSON 路径（可选）")
    ap.add_argument("--raw-dir", default="", help="保存每页原始 HTML（排错用，可选）")
    ap.add_argument("--detail", action="store_true", help="进入详情页补全 摘要/关键词/单位/基金（较慢，实验性）")
    ap.add_argument("--delay", type=float, default=1.5, help="请求间隔秒（默认1.5，建议不低于1.2）")
    ap.add_argument("--captcha", default="", help="翻页图形验证码（非交互运行时用；交互终端下会提示看图输入）")
    ap.add_argument("--dry", action="store_true", help="只发第1页请求并打印解析出的前2条，用于排错")
    args = ap.parse_args()

    kws = list(args.kw)
    if args.kw_file and Path(args.kw_file).exists():
        kws += [ln.strip() for ln in Path(args.kw_file).read_text(encoding="utf-8-sig").splitlines() if ln.strip()]
    kws = [k for k in dict.fromkeys(kws) if k.strip()]
    if not kws:
        ap.error("请用 --kw 或 --kw-file 提供至少一个检索词")

    cookie_text = args.cookie
    cf = None
    if not cookie_text:
        if args.cookie_file:
            cf = Path(args.cookie_file)
        else:
            env = os.environ.get("CNKI_COOKIE_FILE", "").strip()
            cands = ([Path(env)] if env else []) + [
                Path.cwd() / "cnki_cookie.txt", Path.cwd() / "cookie.txt",
                here / "cookie.txt", here.parent / "cookie.txt",
            ]
            for c in cands:
                if c.exists() and c.read_text(encoding="utf-8-sig", errors="ignore").strip():
                    cf = c
                    break
            if cf is None:
                cf = Path.cwd() / "cnki_cookie.txt"
        if not cf.exists():
            print(f"[!] 未找到 Cookie 文件 {cf}\n    请先登录 https://kns.cnki.net ，从浏览器开发者工具的网络请求标头复制 Cookie 整串，\n"
                  f"    保存到 {Path.cwd() / 'cnki_cookie.txt'}（或 --cookie \"...\" / --cookie-file 路径）。")
            sys.exit(2)
        cookie_text = cf.read_text(encoding="utf-8-sig", errors="ignore")
    cookies = parse_cookie(cookie_text)
    if not cookies:
        print("[!] Cookie 无法解析，请检查格式。")
        sys.exit(2)

    state_dir = Path.cwd()
    out_path = Path(args.out) if args.out else (state_dir / "cnki_out.csv")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    raw_dir = Path(args.raw_dir) if args.raw_dir else None
    if raw_dir:
        raw_dir.mkdir(parents=True, exist_ok=True)

    sess = make_session(cookies)
    print(f"[i] 检索词 {len(kws)} 个 | 字段 {args.field.upper()}={FIELDS.get(args.field.upper(),'自定义')} | "
          f"最多 {args.pages} 页/词 | 每页 {args.page_size} 条")

    all_rows = []
    seen = set()
    auth_failed = False
    total_per_kw = {}

    for kw in kws:
        referer = HOME + "?kw=" + quote(kw) + "&korder=" + args.field.upper()
        kw_first_total = None
        pending_code = args.captcha  # 用户预先给的验证码只用一次
        stop_kw = False
        turnpage = ""  # 由上一页返回HTML里的 hidTurnPage 提供，翻页后轮换
        for page in range(1, args.pages + 1):
            if page == 1:
                body = build_new_search(kw, args.field, args.page_size)
            else:
                if not turnpage:
                    print(f"[x] 「{kw}」没有拿到翻页令牌(hidTurnPage)，停在第 {page - 1} 页")
                    break
                body = build_turn_page(kw, args.field, page, args.page_size, turnpage)
            html, err, rows, total = None, None, None, None
            for attempt in range(3):
                html, err = fetch_grid(sess, body, referer)
                if err and err[0] == "CAPTCHA":
                    print(f"[i] 「{kw}」第 {page} 页触发图形验证码（知网风控）")
                    ok = solve_captcha(sess, html, state_dir / "captcha", auto_code=pending_code,
                                       wait_file=state_dir / "captcha_code.txt")
                    pending_code = ""
                    if ok:
                        continue  # 已过验证，重发本页请求
                    stop_kw = True
                    break
                break
            if stop_kw:
                break
            if err:
                kind, msg = err
                if kind == "COOKIE":
                    print(f"\n[!] 知网返回 403（Cookie 失效或需要滑块验证）:\n    验证地址/提示: {msg[:220]}\n"
                          f"    处理：用 Edge 打开 {BASE} 登录/完成滑块验证后，重新复制 Cookie 再重跑。")
                    auth_failed = True
                else:
                    print(f"[x] 「{kw}」第 {page} 页抓取失败: {msg}")
                stop_kw = True
                break
            if raw_dir:
                safe = re.sub(r"[^0-9A-Za-z\u4e00-\u9fff_-]+", "_", kw)[:24] or "kw"
                (raw_dir / f"{safe}_p{page}.html").write_text(html, encoding="utf-8")
            rows, total = parse_grid(html)
            tok = extract_turnpage(html)
            if tok:
                turnpage = tok
            if args.dry:
                print("total:", total, "rows:", len(rows))
                print(json.dumps(rows[:2], ensure_ascii=False, indent=1)[:1500])
                sys.exit(0)
            if kw_first_total is None:
                kw_first_total = total
                total_per_kw[kw] = total
            if not rows:
                if page == 1:
                    print(f"[-] 「{kw}」0 条（可能检索词太窄，或接口结构有变，可加 --raw-dir 排错）")
                break
            added = 0
            for r in rows:
                key = r["详情链接"] or r["题名"]
                r["搜索词"] = kw
                if key in seen:
                    continue
                seen.add(key)
                added += 1
                all_rows.append(r)
            print(f"[+] 「{kw}」第 {page} 页：返回 {len(rows)} 条，新增 {added} 条"
                  + (f"（该词共约 {total} 条）" if total else ""))
            # 停止条件
            if total is not None and page * args.page_size >= total:
                break
            if len(rows) < args.page_size:
                break
            if page < args.pages:
                time.sleep(args.delay + random.uniform(0, 0.6))

        # 详情补全
        if args.detail and not auth_failed:
            for r in all_rows:
                if r.get("搜索词") != kw or r.get("摘要"):
                    continue
                if not r.get("详情链接"):
                    continue
                try:
                    time.sleep(args.delay + random.uniform(0, 0.5))
                    resp = sess.get(r["详情链接"], headers={"Referer": BASE + "/", "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}, timeout=20)
                    if resp.status_code == 200:
                        d = parse_detail(resp.text)
                        r.update(d)
                    else:
                        print(f"    [warn] 详情页 HTTP {resp.status_code}: {r['详情链接'][:70]}...")
                except Exception as e:
                    print(f"    [warn] 详情页失败 {e}")

        # 每个词结束落盘一次
        with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=OUT_COLS, extrasaction="ignore")
            w.writeheader()
            w.writerows(all_rows)
        if auth_failed:
            break

    print(f"\n[完成] 共写入 {len(all_rows)} 条去重文献 -> {out_path}")
    if total_per_kw:
        print("各检索词命中总数: " + "；".join(f"{k}≈{v if v is not None else '?'}" for k, v in total_per_kw.items()))
    if args.json:
        Path(args.json).write_text(json.dumps(all_rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[完成] JSON -> {args.json}")
    if auth_failed:
        sys.exit(3)


if __name__ == "__main__":
    main()
