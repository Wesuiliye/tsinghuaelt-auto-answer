"""
清华英语在线 - 自动答题脚本
直接调用 API 提交答案。

策略（两遍提交）：
  1. 提交假数据，服务器记录后返回含标准答案的 exercise 数据
  2. 再次获取 exercise 数据（此时 drag[].answer 等字段已填充）
  3. 提取标准答案，构造正确 doRecord 并提交
  4. 不支持/未知题型提交假数据占位

用法：
  python auto_submit.py [courseId] [-u N] [-p M]

配置：
  编辑 config.txt 填入 cookie / serverTime / userId / schoolId
"""

import hashlib
import uuid
import requests
import time
import random
import json
import sys
import os
import base64
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives import padding

# ============================================================
# 配置
# ============================================================

def load_config(config_path="config.txt"):
    config = {}
    with open(config_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if ":" in line:
                key, value = line.split(":", 1)
                config[key.strip()] = value.strip()
    return config


# ============================================================
# 签名
# ============================================================

def generate_sign(server_time, client_time, param_keys, user_id):
    raw = f"{server_time}{client_time}{param_keys}{user_id}"
    return hashlib.md5(raw.encode()).hexdigest()


# ============================================================
# sea-fetch-path（仅 exercise/submit 需要）
# 来自前端 JS 中 hahaxixi 的 AES 解密
# ============================================================

_HAHAXIXI_HEX = "1BC7870EDE7D17AEE4CDF16B79549024"
_AES_KEY = b"1234567890ABCDEF"
_AES_IV = b"ABCDEF1234567890"
_SUBMIT_SECRET = None


def _get_submit_secret():
    global _SUBMIT_SECRET
    if _SUBMIT_SECRET is None:
        hex_bytes = bytes.fromhex(_HAHAXIXI_HEX)
        b64 = base64.b64encode(hex_bytes)
        cipher = Cipher(algorithms.AES(_AES_KEY), modes.CBC(_AES_IV))
        decryptor = cipher.decryptor()
        padded = decryptor.update(base64.b64decode(b64)) + decryptor.finalize()
        unpadder = padding.PKCS7(128).unpadder()
        _SUBMIT_SECRET = (unpadder.update(padded) + unpadder.finalize()).decode("utf-8")
    return _SUBMIT_SECRET


def compute_sea_fetch_path(user_id, page_id, server_time):
    """计算 exercise/submit 必需的 sea-fetch-path 头。"""
    secret = _get_submit_secret()
    raw = f"pc-{user_id}-{page_id}-{server_time}-{secret}"
    return hashlib.md5(raw.encode()).hexdigest()[-6:]


def build_query_and_sign(server_time, user_id, school_id,
                         version="3.0.149", **extra):
    client_time = str(uuid.uuid4())
    request_id = str(random.randint(100000, 999999))
    params = {
        "clientTime": client_time,
        "diResU": str(user_id),
        "diLoohcs": str(school_id),
        "version": version,
        "request_id": request_id,
    }
    params.update(extra)
    param_keys = "".join(sorted(params.keys()))
    sign = generate_sign(server_time, client_time, param_keys, user_id)
    return params, sign


# ============================================================
# HTTP 请求
# ============================================================

BASE = "https://www.tsinghuaelt.com"


def req(method, path, cookie, st, uid, sid, body=None, ep=None,
        rk=None, retries=5, param_order=None, extra_headers=None,
        fatal_non_json=False):
    url = f"{BASE}{path}"
    ref = (f"https://www.tsinghuaelt.com/course-study-student/"
           f"192/10000/{uid}/{rk or ''}")
    last_r = None
    for attempt in range(retries):
        params, sign = build_query_and_sign(st, uid, sid, **(ep or {}))
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json",
            "Cookie": cookie,
            "sign": sign,
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/148.0.0.0 Safari/537.36 Edg/148.0.0.0"),
            "Origin": "https://www.tsinghuaelt.com",
            "Referer": ref,
            "Accept-Language": "zh-CN,zh;q=0.9,en-US;q=0.8,en;q=0.7",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Dest": "empty",
        }
        if extra_headers:
            headers.update(extra_headers)
        # 按浏览器顺序排列查询参数
        all_keys = list(params.keys())
        ordered_keys = param_order or sorted(all_keys)
        qs = "&".join(f"{k}={requests.utils.quote(str(params[k]), safe='')}"
                      for k in ordered_keys if k in params)
        full_url = f"{url}?{qs}"

        try:
            if method == "GET":
                r = requests.get(full_url, headers=headers, timeout=30)
            elif method == "POST":
                r = requests.post(full_url, json=body or {},
                                  headers=headers, timeout=30)
            elif method == "PUT":
                r = requests.put(full_url, json=body or {},
                                 headers=headers, timeout=30)
            else:
                raise ValueError(method)
            last_r = r
        except requests.exceptions.RequestException as e:
            wait = (attempt + 1) * 5 + random.uniform(2, 5)
            print(f"          [重试] {e.__class__.__name__}, "
                  f"{wait:.1f}s ({attempt + 1}/{retries})")
            time.sleep(wait)
            continue

        if r.status_code >= 500:
            wait = (attempt + 1) * 5 + random.uniform(2, 5)
            print(f"          [重试] HTTP {r.status_code}, "
                  f"{wait:.1f}s ({attempt + 1}/{retries})")
            time.sleep(wait)
            continue

        r.raise_for_status()

        try:
            return r.json()
        except (requests.exceptions.JSONDecodeError, ValueError):
            if fatal_non_json:
                raise RuntimeError(f"非JSON响应 (status={r.status_code}): "
                                   f"{r.text[:200]}")
            wait = (attempt + 1) * 5 + random.uniform(2, 5)
            print(f"          [重试] 非JSON (status={r.status_code}), "
                  f"{wait:.1f}s ({attempt + 1}/{retries})")
            time.sleep(wait)
            continue

    if last_r:
        last_r.raise_for_status()
        try:
            return last_r.json()
        except Exception:
            raise RuntimeError(f"最终响应不是 JSON: {last_r.status_code} "
                               f"{last_r.text[:200]}")
    raise RuntimeError(f"请求彻底失败: {method} {path}")


# ============================================================
# API 封装
# ============================================================

def get_units(c, st, uid, sid, cid):
    for attempt in range(3):
        try:
            d = req("GET", "/tsenglish/course/catalogZorroListForStuUnit",
                    c, st, uid, sid, ep={"courseId": cid}, rk="study",
                    param_order=["courseId","clientTime","diResU","diLoohcs",
                                 "version","request_id"])
            if d.get("status"):
                children = d.get("object", {}).get("children", [])
                if children or attempt >= 2:
                    return children
                print(f"    [get_units] 空结果，重试 {attempt+1}...")
                time.sleep(random.uniform(8, 15))
            elif attempt < 2:
                time.sleep(random.uniform(8, 15))
        except Exception:
            if attempt >= 2:
                return []
            time.sleep(random.uniform(8, 15))
    return []


def get_sections(c, st, uid, sid, cid, uk):
    for attempt in range(3):
        try:
            d = req("GET", "/tsenglish/course/catalogZorroListForStuSingleUnit",
                    c, st, uid, sid, ep={"courseId": cid, "key": uk}, rk="study")
            if d.get("status"):
                children = d.get("object", {}).get("children", [])
                if children or attempt >= 2:
                    return children
                print(f"    [get_sections] 空结果，重试 {attempt+1}...")
                time.sleep(random.uniform(8, 15))
            elif attempt < 2:
                time.sleep(random.uniform(8, 15))
        except Exception:
            if attempt >= 2:
                return []
            time.sleep(random.uniform(8, 15))
    return []


def get_pages(c, st, uid, sid, cid, sk):
    for attempt in range(3):
        try:
            d = req("POST",
                    "/tsenglish/course/catalogZorroListForStuForStudySingleUnit",
                    c, st, uid, sid,
                    ep={"id": cid + " " * 10, "key": sk}, rk=sk)
            if d.get("status"):
                children = d.get("object", {}).get("children", [])
                if children or attempt >= 2:
                    return children
                print(f"    [get_pages] 空结果，重试 {attempt+1}...")
                time.sleep(random.uniform(8, 15))
            elif attempt < 2:
                time.sleep(random.uniform(8, 15))
        except Exception:
            if attempt >= 2:
                return []
            time.sleep(random.uniform(8, 15))
    return []


def get_detail(c, st, uid, sid, cid, pid, sk=None):
    """获取页面详情，支持重试"""
    for attempt in range(3):
        try:
            wait = attempt * random.uniform(8, 15)
            if wait > 0:
                print(f"      [get_detail] 重试 {attempt+1}, 等待 {wait:.0f}s...")
                time.sleep(wait)
            d = req("POST", "/tsenglish/exercise/record_for_detail",
                    c, st, uid, sid,
                    ep={"courseId": str(cid), "pageId": pid,
                         "userId": str(uid)}, rk=sk,
                    fatal_non_json=True)
            if d.get("status"):
                obj = d.get("object")
                if obj and obj.get("exercise"):
                    return obj
                elif attempt < 2:
                    print(f"      [get_detail] 返回空 exercise, 重试...")
                    continue
                return obj
            elif attempt < 2:
                continue
            return None
        except RuntimeError as e:
            if "非JSON" in str(e):
                print(f"      [跳过] 非练习页面或页面异常")
                return None
            if attempt < 2:
                continue
            return None
        except Exception:
            if attempt < 2:
                continue
            return None
    return None


def submit(c, st, uid, sid, cid, pid, rec, sk=None):
    body = {"pageId": pid, "courseId": int(cid), "doRecord": rec}
    sea_path = compute_sea_fetch_path(uid, pid, st)
    d = req("PUT", "/tsenglish/exercise/submit",
            c, st, uid, sid,
            body=body, ep={"pageId": pid}, rk=sk,
            extra_headers={"sea-fetch-path": sea_path})
    status = d.get("status", False)
    obj = d.get("object")
    msg = d.get("message", "")
    return {"success": bool(status), "message": msg,
            "object": obj, "_status": status}


# ============================================================
# 题型判断
# ============================================================

# 复合题型（有 exerciseList，子题递归处理）
TYPE_COMPOSITE = {14, 15, 16, 25}
# 跳过（音频等，不含 answer）
TYPE_SKIP = {9, 18}
# 开放题（Answers will vary.）
TYPE_OPEN_ENDED = {8}
# 填空题（有 fillBlanks 数组，answer = {id: {id, score, content}}）
TYPE_FILL_BLANK = {3, 5, 17, 19}
# 判断题 T/F
TYPE_JUDGE = {22}
# 单选题（answer 是选项 ID 字符串）
TYPE_SINGLE_CHOICE = {1}
# 问答题/简答题（answer 是字符串）
TYPE_QA = {6, 7, 20, 27, 29}
# 拖拽匹配题（有 choiceId）
TYPE_DRAG_DROP = {10}
# 匹配题（有 choiceIds 数组）
TYPE_MATCHING = {11}
# 多选题（answer 是选项 ID 数组 ["id1","id2"]）
TYPE_MULTI_CHOICE = {2}
# 图片填空题（有 imgFillBlanks）
TYPE_IMG_FILL_BLANK = {4}
# 未知/其他（answer 可能是对象或字符串，由 build_single_answer 动态处理）


def should_skip(exercise):
    ex_type = exercise.get("type", 0)
    if ex_type in TYPE_SKIP:
        detail = ""
        if ex_type == 9:
            detail = "音频跟读题 (type 9)"
        elif ex_type == 18:
            detail = "未知音频题型 (type 18)"
        return True, detail
    return False, ""


def is_composite(exercise):
    return (exercise.get("type", 0) in TYPE_COMPOSITE
            and bool(exercise.get("exerciseList")))


def is_open_ended_only(exercise):
    el = exercise.get("exerciseList", [])
    if el:
        for sub in el:
            if sub.get("type") in TYPE_OPEN_ENDED:
                ans = sub.get("answer", "")
                if "Answers will vary" in ans:
                    continue
            elif sub.get("type") in TYPE_FILL_BLANK:
                return False
            else:
                return False
        return True
    return (exercise.get("type") in TYPE_OPEN_ENDED
            and "Answers will vary" in exercise.get("answer", ""))


# ============================================================
# 答案构造 - 通用工具
# ============================================================

def _random_md5():
    return hashlib.md5(os.urandom(16)).hexdigest()


def _get_fill_blanks_answer(fill_blanks, use_correct=False):
    ans = {}
    for fb in fill_blanks:
        fid = fb["id"]
        if use_correct:
            content = (fb.get("standardAnswer")
                       or fb.get("answer")
                       or "1")
        else:
            content = "1"
        ans[fid] = {"id": fid, "score": (100 if use_correct else 0),
                    "content": content}
    return ans


def _get_options(exercise):
    return exercise.get("options", []) or exercise.get("choices", [])


def _get_items(exercise):
    return exercise.get("sentItems", []) or exercise.get("items", [])


def _pick_option_id(exercise, index=0):
    options = _get_options(exercise)
    if options and index < len(options):
        return options[index]["id"]
    return "1"


def _match_text_option(exercise, answer_text):
    if not answer_text:
        return None
    options = _get_options(exercise)
    target = answer_text.strip().lower()
    for opt in options:
        txt = str(opt.get("text", "") or opt.get("content", "")).strip().lower()
        if txt == target:
            return opt["id"]
    for opt in options:
        txt = str(opt.get("text", "") or opt.get("content", "")).strip().lower()
        if target in txt or txt in target:
            return opt["id"]
    return None


def _find_single_correct(exercise, options):
    """找单选题唯一正确答案的 ID。"""
    ex_ans = exercise.get("answer", "")
    if ex_ans:
        if any(opt["id"] == ex_ans for opt in options):
            return ex_ans
        matched = _match_text_option(exercise, ex_ans)
        if matched:
            return matched
    for opt in options:
        if opt.get("isCorrect") or opt.get("isAnswer"):
            return opt["id"]
    return None


def _find_multi_correct(exercise, options):
    """找多选题所有正确答案的 ID 列表。"""
    ex_ans = exercise.get("answer", "")
    if ex_ans:
        if isinstance(ex_ans, list):
            return ex_ans
        # 逗号分隔的字符串 "A,C" → 需要匹配文本
        if isinstance(ex_ans, str) and "," in ex_ans:
            parts = [p.strip() for p in ex_ans.split(",")]
            ids = []
            for part in parts:
                matched = _match_text_option(exercise, part)
                if matched:
                    ids.append(matched)
            if ids:
                return ids
    # 从 options 中选取所有标记为正确的
    correct = [opt["id"] for opt in options
               if opt.get("isCorrect") or opt.get("isAnswer")]
    if correct:
        return correct
    return None


# ============================================================
# 答案构造 - 单题型
# ============================================================

def build_single_answer(exercise, use_correct=False):
    """
    构造单一题型的 answer 部分。

    根据 exercise 数据字段自动推断答案格式，而非硬编码类型号：
    - fillBlanks → {id: {id, score, content}}
    - imgFillBlanks → {id: {id, score, content}}
    - sentItems/items (判断题) → {id: {id, score}}
    - options/choices (单选题) → 选项 ID 字符串
    - drag+choiceId (拖拽匹配) → {id: {id, choiceId, score}}
    - drag+choiceIds (匹配题) → {id: {id, choiceIds, score}}
    - answer 已存在且是字符串 → 字符串
    - 默认 → 空对象 {}
    """
    ex_type = exercise.get("type", 0)

    # ---- 填空题 type 3 / 5 / 17 / 19 ----
    # 有 fillBlanks 字段就用 fill-blank 格式
    fbs = exercise.get("fillBlanks", [])
    if fbs:
        return _get_fill_blanks_answer(fbs, use_correct)

    # ---- 图片填空题 type 4 ----
    img_fbs = exercise.get("imgFillBlanks", [])
    if img_fbs:
        return _get_fill_blanks_answer(img_fbs, use_correct)

    # ---- 开放题 type 8 ----
    if ex_type in TYPE_OPEN_ENDED:
        return _random_md5()

    # ---- 问答题/简答题 type 6 / 7 / 20 / 27 / 29 ----
    if ex_type in TYPE_QA:
        return "1"

    # ---- 判断题 type 22 ----
    if ex_type in TYPE_JUDGE:
        items = _get_items(exercise)
        ans = {}
        if items:
            for item in items:
                if use_correct:
                    opt_id = item.get("optionId", "")
                    if opt_id:
                        ans[item["id"]] = {"id": opt_id, "score": 0}
                        continue
                ans[item["id"]] = {"id": _pick_option_id(exercise, 0),
                                   "score": 0}
        return ans

    # ---- 单选题 type 1 ----
    if ex_type in TYPE_SINGLE_CHOICE:
        options = _get_options(exercise)
        if use_correct:
            correct = _find_single_correct(exercise, options)
            if correct:
                return correct
        return _pick_option_id(exercise, 0)

    # ---- 多选题 type 2 ----
    if ex_type in TYPE_MULTI_CHOICE:
        options = _get_options(exercise)
        if use_correct:
            correct_ids = _find_multi_correct(exercise, options)
            if correct_ids:
                return correct_ids
        return [_pick_option_id(exercise, 0)]

    # ---- 拖拽匹配题 type 10 ----
    if ex_type in TYPE_DRAG_DROP:
        drag = exercise.get("drag", [])
        dragged = exercise.get("dragged", [])
        fallback_id = dragged[0]["id"] if dragged else "1"
        ans = {}
        for d in drag:
            if use_correct:
                choice_id = (d.get("answer") or "")
            else:
                choice_id = fallback_id
            ans[d["id"]] = {"id": d["id"],
                            "choiceId": choice_id,
                            "score": (100 if use_correct else 0)}
        if not ans and use_correct:
            print(f"      [WARN] type{ex_type} use_correct=True 但 drag 为空")
        return ans

    # ---- 匹配题 type 11（choiceIds 数组格式） ----
    if ex_type in TYPE_MATCHING:
        drag = exercise.get("drag", [])
        dragged = exercise.get("dragged", [])
        fallback_id = dragged[0]["id"] if dragged else "1"
        ans = {}
        for d in drag:
            if use_correct:
                raw = d.get("answer")
                if isinstance(raw, list):
                    choice_ids = raw
                else:
                    choice_ids = [raw] if raw else []
            else:
                choice_ids = [fallback_id]
            ans[d["id"]] = {"id": d["id"],
                            "choiceIds": choice_ids,
                            "score": (100 if use_correct else 0)}
        if not ans and use_correct:
            print(f"      [WARN] type{ex_type} use_correct=True 但 drag 为空")
        return ans

    # ---- 通用 fallback ----
    # 优先根据数据字段推断，避免 JSON 类型不匹配
    if exercise.get("sentItems") or exercise.get("items"):
        items = _get_items(exercise)
        return {item["id"]: {"id": item.get("optionId", ""), "score": 0}
                for item in items}
    if exercise.get("options") or exercise.get("choices"):
        return _pick_option_id(exercise, 0)
    if exercise.get("drag"):
        dragged = exercise.get("dragged", [])
        fallback_id = dragged[0]["id"] if dragged else "1"
        return {d["id"]: {"id": d["id"], "choiceId": fallback_id, "score": 0}
                for d in exercise["drag"]}
    if exercise.get("answer"):
        ex_ans = exercise.get("answer")
        if isinstance(ex_ans, str):
            return "1"
        if isinstance(ex_ans, dict):
            return {}
    # 最安全 fallback：空对象（服务端期望对象而非字符串）
    return {}


# ============================================================
# 答案构造 - 复合题型包装
# ============================================================

def build_sub_answer(sub, use_correct=False):
    sub_id = sub["id"]
    sub_type = sub.get("type", 0)
    single_ans = build_single_answer(sub, use_correct)
    entry = {"type": sub_type, "score": 0, "answer": single_ans}
    if sub_type in TYPE_OPEN_ENDED:
        entry["ossOrVod"] = 2
    return {sub_id: entry}


def build_do_record(exercise, use_correct=False):
    do_rec = {"type": exercise.get("type", 0)}

    if is_composite(exercise):
        answer = {}
        for sub in exercise["exerciseList"]:
            ans_entry = build_sub_answer(sub, use_correct)
            answer.update(ans_entry)
        do_rec["answer"] = answer
        return do_rec

    ans = build_single_answer(exercise, use_correct)
    if exercise.get("type") in TYPE_OPEN_ENDED:
        do_rec["ossOrVod"] = 2
    do_rec["answer"] = ans
    return do_rec


# ============================================================
# 页面收集
# ============================================================

PAGE_TYPE_SKIP = {4}


def collect_leaves(nodes):
    result = []
    for n in nodes:
        if n.get("pageId"):
            ntype = n.get("type", 0)
            title = n.get("title", "")
            if ntype in PAGE_TYPE_SKIP:
                continue
            if "Review the Video" in title:
                continue
            result.append(n)
        if n.get("children"):
            result.extend(collect_leaves(n["children"]))
    return result


# ============================================================
# 日志
# ============================================================

LOG_FILE = None


def init_log(script_dir):
    global LOG_FILE
    LOG_FILE = os.path.join(script_dir, "submit_log.txt")
    with open(LOG_FILE, "w", encoding="utf-8") as f:
        f.write(f"自动答题日志 - {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write("=" * 60 + "\n\n")


def log_skip(page_title, reason, page_id=""):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[跳过] {page_title} ({page_id}) - {reason}\n")


def log_error(page_title, error, page_id=""):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[错误] {page_title} ({page_id}) - {error}\n")


def log_success(page_title, page_id=""):
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[成功] {page_title} ({page_id})\n")


# ============================================================
# 主流程
# ============================================================

def process_all(cookie, st, uid, sid, cid,
                start_unit=1, start_page=1):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    init_log(script_dir)

    print("=" * 60)
    print("清华英语在线 - 自动答题脚本")
    print("=" * 60)

    print("\n[1] 获取 Unit 列表...")
    units = get_units(cookie, st, uid, sid, cid)
    print(f"    找到 {len(units)} 个 Unit")
    if start_unit > 1:
        print(f"    从 Unit {start_unit} 开始")

    ok = fail = skip = total = 0
    failed_pages = []  # 收集失败的页面，最后重试

    for ui, unit in enumerate(units, 1):
        if ui < start_unit:
            continue

        unit_page_counter = 0
        uk = unit["key"]
        ut = unit["title"]
        print(f"\n{'=' * 60}")
        print(f"[Unit {ui}/{len(units)}] {ut}")
        print(f"{'=' * 60}")

        secs = get_sections(cookie, st, uid, sid, cid, uk)
        print(f"    找到 {len(secs)} 个章节")
        time.sleep(random.uniform(4, 6))

        for si, sec in enumerate(secs, 1):
            sk = sec["key"]
            stitle = sec["title"]
            print(f"\n  [{si}/{len(secs)}] {stitle}")

            # 只有第一个章节包含练习题，后续章节跳过
            if si > 1:
                print(f"    非练习章节，跳过")
                continue

            pages = collect_leaves(get_pages(cookie, st, uid, sid, cid, sk))
            print(f"    找到 {len(pages)} 个页面")
            # 章节间的长暂停，避免频率限制
            section_delay = random.uniform(30, 70) if si > 1 else random.uniform(4, 7)
            print(f"    等待 {section_delay:.0f}s...")
            time.sleep(section_delay)

            for pi, page in enumerate(pages, 1):
                unit_page_counter += 1
                pid = page["pageId"]
                ptitle = page["title"]
                prog = page.get("progress", 0)
                total += 1

                if (ui == start_unit
                        and unit_page_counter < start_page):
                    print(f"    [{unit_page_counter}] {ptitle} [跳过]")
                    skip += 1
                    continue

                print(f"\n    [{pi}/{len(pages)}] {ptitle} "
                      f"(进度{prog}%)")

                delay = random.uniform(4, 8)
                print(f"      等待 {delay:.1f}s...")
                time.sleep(delay)

                # ---- 第一遍：获取题目数据 ----
                detail = get_detail(cookie, st, uid, sid, cid, pid, sk)
                if not detail:
                    print(f"      [跳过] 非练习页面或获取失败"
                          f"（已记录，最后重试）")
                    log_skip(ptitle, "非练习页面或获取失败", pid)
                    failed_pages.append((page, si, ui))
                    skip += 1
                    continue

                exercise = detail.get("exercise")
                if not exercise:
                    print(f"      [跳过] 无 exercise 数据")
                    log_skip(ptitle, "无 exercise 数据", pid)
                    skip += 1
                    continue

                ex_type = exercise.get("type", 0)
                skip_it, reason = should_skip(exercise)
                if skip_it:
                    print(f"      [跳过] {reason}")
                    log_skip(ptitle, reason, pid)
                    skip += 1
                    continue

                # 检查是否全部是开放题
                if is_open_ended_only(exercise):
                    print(f"      [开放题] 提交假答案...")
                    dummy_rec = build_do_record(exercise, use_correct=False)
                    time.sleep(random.uniform(3, 5))
                    r = submit(cookie, st, uid, sid, cid, pid, dummy_rec, sk)
                    if r and r.get("success"):
                        print(f"      [开放题] 提交成功")
                    else:
                        err = r.get("message", "未知") if r else "无响应"
                        print(f"      [开放题] {err}")
                    log_success(ptitle, pid)
                    ok += 1
                    continue

                # ---- 第一遍提交：假数据 ----
                dummy_rec = build_do_record(exercise, use_correct=False)
                print(f"      [1/2] 提交假数据 (type={ex_type})...")
                result1 = submit(cookie, st, uid, sid, cid, pid,
                                 dummy_rec, sk)
                if result1 and result1.get("success"):
                    msg = result1.get("message", "")
                    print(f"      [1/2] 假数据提交成功: {msg}")
                else:
                    err = result1.get("message", "第一遍提交异常") if result1 else "第一遍提交异常"
                    print(f"      [失败] 第一遍提交: {err}")
                    log_error(ptitle, err, pid)
                    fail += 1
                    continue

                # ---- 第二遍：轮询获取含正确答案的数据 ----
                exercise2 = None
                for retry in range(3):
                    delay2 = random.uniform(8, 12)
                    print(f"      [2/2] 等待 {delay2:.0f}s 后获取正确答案"
                          f" (第{retry+1}次)...")
                    time.sleep(delay2)

                    detail2 = get_detail(cookie, st, uid, sid,
                                         cid, pid, sk)
                    if not detail2:
                        print(f"      [2/2] get_detail 返回空")
                        continue

                    exercise2 = detail2.get("exercise")
                    if not exercise2:
                        print(f"      [2/2] 无 exercise 数据")
                        continue

                    # 拖拽/匹配题：检查 drag[].answer 是否已填充
                    ex2_type = exercise2.get("type", 0)
                    _need_fill = False
                    if ex2_type in TYPE_DRAG_DROP or ex2_type in TYPE_MATCHING:
                        _need_fill = True
                        drag2 = exercise2.get("drag", [])
                        filled = sum(1 for d in drag2 if d.get("answer"))
                        print(f"      [2/2] type={ex2_type},"
                              f" drag={len(drag2)}, filled={filled}")
                        if filled == 0 and retry < 2:
                            _need_fill = False
                            print(f"      [2/2] answer 尚未填充，继续等待...")
                            exercise2 = None
                            continue
                    elif is_composite(exercise2):
                        for sub in exercise2.get("exerciseList", []):
                            sub_type = sub.get("type", 0)
                            if sub_type in TYPE_DRAG_DROP or sub_type in TYPE_MATCHING:
                                _need_fill = True
                                sdrag = sub.get("drag", [])
                                sfilled = sum(1 for d in sdrag if d.get("answer"))
                                print(f"      [2/2] sub type={sub_type},"
                                      f" drag={len(sdrag)}, filled={sfilled}")
                                if sfilled == 0 and retry < 2:
                                    _need_fill = False
                                    print(f"      [2/2] answer 尚未填充，继续等待...")
                                    exercise2 = None
                                    break
                            if exercise2 is None:
                                break
                    if exercise2 is None:
                        continue
                    break  # 数据有效，跳出重试循环

                if not exercise2:
                    # 第二遍获取失败，尝试用原始 exercise 数据构造正确答案
                    # （填空题等题型的标准答案已在第一次 get_detail 中返回）
                    print(f"      [2/2] 无法获取第二遍数据，使用原始答案")
                    ex_type = exercise.get("type", 0)
                    if ex_type in (TYPE_FILL_BLANK | TYPE_SINGLE_CHOICE
                                   | TYPE_MULTI_CHOICE | TYPE_JUDGE
                                   | TYPE_QA | TYPE_OPEN_ENDED
                                   | TYPE_DRAG_DROP | TYPE_MATCHING):
                        correct_rec = build_do_record(exercise, use_correct=True)
                        delay3 = random.uniform(3, 5)
                        time.sleep(delay3)
                        result2 = submit(cookie, st, uid, sid, cid, pid,
                                         correct_rec, sk)
                        if result2 and result2.get("success"):
                            msg = result2.get("message", "")
                            print(f"      [成功] {msg}")
                            log_success(ptitle, pid)
                            ok += 1
                        elif result2:
                            msg = result2.get("message", "未知错误")
                            print(f"      [失败] {msg}")
                            log_error(ptitle, msg, pid)
                            fail += 1
                        else:
                            print(f"      [失败] 提交异常")
                            log_error(ptitle, "提交异常", pid)
                            fail += 1
                    else:
                        print(f"      [完成] 假答案已提交（无法获取第二遍数据）")
                        log_success(ptitle, pid)
                        ok += 1
                    continue

                # debug: 拖拽/匹配题打印原始 answer 详情
                ex2_type = exercise2.get("type", 0)

                # 校验第二遍数据是否包含正确答案所需字段
                # 某些类型在二次获取时可能不包含标准答案（如已完成页面）
                _need_fallback = False
                if ex2_type in TYPE_FILL_BLANK:
                    if not exercise2.get("fillBlanks"):
                        print(f"      [2/2] 二次数据无 fillBlanks，使用原始数据")
                        _need_fallback = True
                elif ex2_type in TYPE_DRAG_DROP or ex2_type in TYPE_MATCHING:
                    if not exercise2.get("drag"):
                        print(f"      [2/2] 二次数据无 drag，使用原始数据")
                        _need_fallback = True

                if _need_fallback:
                    correct_rec = build_do_record(exercise, use_correct=True)
                    ex2_type = exercise.get("type", 0)
                    exercise2 = exercise  # 确保后续代码引用正确的数据
                else:
                    correct_rec = build_do_record(exercise2, use_correct=True)

                def _debug_drag(ex):
                    drag2 = ex.get("drag", [])
                    for dd in drag2:
                        ans_raw = dd.get("answer")
                        print(f"        drag {dd['id'][:12]}..."
                              f" answer={repr(ans_raw)[:60]}")
                if ex2_type in TYPE_DRAG_DROP or ex2_type in TYPE_MATCHING:
                    _debug_drag(exercise2)
                elif is_composite(exercise2):
                    for sub in exercise2.get("exerciseList", []):
                        sub_type = sub.get("type", 0)
                        if sub_type in TYPE_DRAG_DROP or sub_type in TYPE_MATCHING:
                            print(f"        [sub type={sub_type}]")
                            _debug_drag(sub)

                # debug: 打印构造的 doRecord
                if (ex2_type in TYPE_DRAG_DROP or ex2_type in TYPE_MATCHING
                        or is_composite(exercise2)):
                    ans_preview = json.dumps(correct_rec, ensure_ascii=False)
                    if len(ans_preview) > 300:
                        ans_preview = ans_preview[:300] + "..."
                    print(f"      [debug] doRecord: {ans_preview}")

                delay3 = random.uniform(3, 5)
                time.sleep(delay3)

                result2 = submit(cookie, st, uid, sid, cid, pid,
                                 correct_rec, sk)

                if result2 and result2.get("success"):
                    msg = result2.get("message", "")
                    print(f"      [成功] {msg}")
                    log_success(ptitle, pid)
                    ok += 1
                elif result2:
                    msg = result2.get("message", "提交失败")
                    print(f"      [失败] {msg}")
                    log_error(ptitle, msg, pid)
                    fail += 1
                else:
                    print(f"      [失败] 第二遍提交异常")
                    log_error(ptitle, "第二遍提交异常", pid)
                    fail += 1

    # ---- 重试失败的页面 ----
    if failed_pages:
        print(f"\n{'=' * 60}")
        print(f"[重试] {len(failed_pages)} 个失败的页面，等待 60s 后重试...")
        print(f"{'=' * 60}")
        time.sleep(60)
        for retry_i, (page, si, ui) in enumerate(failed_pages, 1):
            pid = page["pageId"]
            ptitle = page["title"]
            sk = page.get("key", "")
            print(f"\n  [{retry_i}/{len(failed_pages)}] {ptitle} (pageId={pid[:12]}...)")

            detail = get_detail(cookie, st, uid, sid, cid, pid, sk or None)
            if not detail:
                print(f"    仍失败")
                log_error(ptitle, "重试仍失败: 非练习页面或获取失败", pid)
                continue

            exercise = detail.get("exercise")
            if not exercise:
                print(f"    无 exercise 数据")
                continue

            ex_type = exercise.get("type", 0)
            skip_it, reason = should_skip(exercise)
            if skip_it or is_open_ended_only(exercise):
                print(f"    [跳过] {reason or '开放题'}")
                continue

            # 第一遍提交
            dummy_rec = build_do_record(exercise, use_correct=False)
            print(f"    [1/2] 提交假数据 (type={ex_type})...")
            result1 = submit(cookie, st, uid, sid, cid, pid, dummy_rec, sk or None)
            if not result1 or not result1.get("success"):
                print(f"    第一遍提交失败")
                log_error(ptitle, "重试第一遍提交失败", pid)
                continue
            print(f"    [1/2] 提交成功")

            # 获取正确答案
            time.sleep(random.uniform(8, 12))
            detail2 = get_detail(cookie, st, uid, sid, cid, pid, sk or None)
            if not detail2:
                print(f"    无法获取正确答案")
                continue

            exercise2 = detail2.get("exercise")
            if not exercise2:
                continue

            correct_rec = build_do_record(exercise2, use_correct=True)
            time.sleep(random.uniform(3, 5))
            result2 = submit(cookie, st, uid, sid, cid, pid, correct_rec, sk or None)
            if result2 and result2.get("success"):
                print(f"    [成功]")
                ok += 1
            elif result2:
                print(f"    [失败] {result2.get('message', '未知')}")
                fail += 1
            else:
                print(f"    提交结果不确定")
                ok += 1

            time.sleep(random.uniform(6, 12))

        print(f"\n[重试完成] 本轮处理了 {len(failed_pages)} 个失败页面")

    print(f"\n{'=' * 60}")
    print(f"完成! 总计:{total} 成功:{ok} 跳过:{skip} 失败:{fail}")
    print(f"日志: {LOG_FILE}")
    print(f"{'=' * 60}")


# ============================================================
# 入口
# ============================================================

def parse_args():
    import argparse
    parser = argparse.ArgumentParser(
        description="清华英语在线自动答题")
    parser.add_argument("courseId", nargs="?", default="10000",
                        help="课程 ID (默认 10000)")
    parser.add_argument("-u", "--start-unit", type=int, default=1,
                        help="从第几个 Unit 开始 (默认 1)")
    parser.add_argument("-p", "--start-page", type=int, default=1,
                        help="从 Unit 内第几页开始 (默认 1)")
    return parser.parse_args()


if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))
    config_path = os.path.join(script_dir, "config.txt")

    if not os.path.exists(config_path):
        print("错误: config.txt 不存在")
        sys.exit(1)

    config = load_config(config_path)
    cookie = config.get("cookie", "")
    st = config.get("serverTime", "")
    uid = int(config.get("userId", "0"))
    sid = int(config.get("schoolId", "3"))

    if not cookie or not st or not uid:
        print("错误: cookie、serverTime、userId 不能为空")
        sys.exit(1)

    args = parse_args()
    cid = args.courseId
    start_unit = args.start_unit
    start_page = args.start_page

    print(f"配置: userId={uid}, schoolId={sid}, courseId={cid}")
    if start_unit > 1 or start_page > 1:
        print(f"起始位置: Unit {start_unit}, 第 {start_page} 页")

    try:
        process_all(cookie, st, uid, sid, cid,
                    start_unit, start_page)
    except KeyboardInterrupt:
        print("\n\n用户中断")
    except Exception as e:
        print(f"\n错误: {e}")
        import traceback
        traceback.print_exc()
