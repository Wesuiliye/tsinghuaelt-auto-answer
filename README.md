# 清华社英语在线自动答题脚本

## 概述

通过直接调用 `www.tsinghuaelt.com` 的 API 实现自动答题，支持填空题、单选题、多选题、判断题、问答题、拖拽匹配题等多种题型。

核心策略是**两遍提交法**：
1. 提交假数据触发服务器记录，服务器返回包含标准答案的练习数据
2. 提取标准答案，构造正确的 `doRecord` 并再次提交

## 文件结构

```
auto_submit.py      主脚本
config.txt          配置文件（cookie、serverTime 等）
submit_log.txt      答题日志
gen_sign.py         签名生成辅助脚本（仅供逆向分析参考）
```

## 环境要求

- Python 3.8+
- 依赖：`requests`, `cryptography`, `openpyxl`（可选，用于解析 xlsx）

```bash
pip install requests cryptography openpyxl
```

## 配置

编辑 `config.txt`：

```
# Cookie（从浏览器复制）
cookie: p_h5_upload_u=...; _nx_=...; jsid=...

# serverTime（从 localStorage 获取）
serverTime: 20260521200645

# 用户 ID 
userId: 1

# 学校 ID 随便填写不重要
schoolId: 1
```

### 获取 Cookie

1. 浏览器打开 `https://www.tsinghuaelt.com` 并登录
2. 按 F12 打开开发者工具 → Network 标签
3. 刷新页面，点击任意请求
4. 在 Request Headers 中找到 `Cookie:` 字段，复制其值

![image-20260521215137622](.\images\获取cookie.png)

### 获取 serverTime

在浏览器控制台（Console）中执行：

```javascript
JSON.parse(localStorage.getItem('tsinghuayingyu-front.currUser')).serverTime
```

输出示例：
```
'20260521200645'
```

格式为 `YYYYMMDDHHmmss`，serverTime 有效期内可重复使用，过期后需要重新获取。

![image-20260521215110760](.\images\获取servertime.png)

### 获取 userId

在浏览器控制台（Console）中执行：

```javascript
JSON.parse(localStorage.getItem('tsinghuayingyu-front.currUser')).id
```

输出示例：
```
123456
```

## 使用方法

```bash
# 使用默认课程（courseId=10000）
python auto_submit.py

# 指定课程 ID
python auto_submit.py 10000

# 从第 2 个 Unit 开始
python auto_submit.py 10000 -u 2

# 从第 5 页开始（跳过前面的页面）
python auto_submit.py 10000 -p 5
```

## 脚本工作原理

### 整体流程

```
[1] 获取 Unit 列表
    ↓
[2] 对每个 Unit 获取章节列表
    ↓
[3] 对每个章节获取页面列表（只处理第一个章节）
    ↓
[4] 对每个页面执行两遍提交：
    ├─ [1/2] 提交假数据
    └─ [2/2] 获取标准答案并提交
```

### API 请求流程

```
get_units()          GET  /tsenglish/course/catalogZorroListForStuUnit
get_sections()       GET  /tsenglish/course/catalogZorroListForStuSingleUnit
get_pages()          POST /tsenglish/course/catalogZorroListForStuForStudySingleUnit
get_detail()         POST /tsenglish/exercise/record_for_detail
submit()             PUT  /tsenglish/exercise/submit
```

### 签名机制

每个请求需要 `sign` 请求头：

```
sign = MD5(serverTime + clientTime + paramKeys + userId)
```

- **serverTime**：从 `localStorage` 获取
- **clientTime**：每次请求生成的 UUID v4
- **paramKeys**：URL 查询参数名按字母排序后拼接
- **userId**：数字用户 ID

### sea-fetch-path（submit 专用）

`exercise/submit` 接口还需要 `sea-fetch-path` 请求头：

```
secret = AES_decrypt("1BC7870EDE7D17AEE4CDF16B79549024")
raw = "pc-{userId}-{pageId}-{serverTime}-{secret}"
sea-fetch-path = MD5(raw)[-6:]
```

## 支持的题型

| 题型 | type | 说明 |
|------|------|------|
| 填空题 | 3, 5, 17, 19 | contenteditable 输入 |
| 单选题 | 1 | 选项 ID 字符串 |
| 多选题 | 2 | 选项 ID 数组 |
| 判断题 | 22 | T/F 按钮 |
| 问答题 | 6, 7, 20, 27, 29 | textarea |
| 拖拽匹配题 | 10 | choiceId 格式 |
| 匹配题 | 11 | choiceIds 数组格式 |
| 开放题 | 8 | 任何答案都可接受 |
| 复合题型 | 14, 15, 16, 25 | 含 exerciseList |
| 音频题型 | 9, 18 | 跳过 |
| 图片填空 | 4 | imgFillBlanks |

### 两遍提交策略

| 步骤 | 操作 | 说明 |
|------|------|------|
| 1 | 提交假数据 | 填空题填 "1"，判断题点 T，单选选 A，多选选前 2 个 |
| 2 | 轮询获取数据 | 等待 8-12 秒后重新获取练习数据 |
| 3 | 提取标准答案 | 从响应中读取 `fillBlanks[].standardAnswer` 等字段 |
| 4 | 构造正确 `doRecord` | 根据题型组装不同格式的 answer |
| 5 | 重新提交 | 使用正确答案覆盖提交 |

### 开放题处理

当检测到答案为 "Answers will vary." 时，直接提交假数据并跳过第二遍。

### 错误重试

- `get_detail` 失败时最多重试 3 次，间隔 8-15 秒
- HTTP 请求失败时最多重试 5 次，间隔递增
- 最终重试失败时使用原始 exercise 数据中的标准答案提交

## 答案格式

### 填空题（type 3/5/17/19）

```json
{
  "pageId": "...",
  "courseId": 75753,
  "doRecord": {
    "type": 3,
    "answer": {
      "fill-blank-id-1": {
        "id": "fill-blank-id-1",
        "score": 100,
        "content": "correct answer"
      },
      "fill-blank-id-2": {
        "id": "fill-blank-id-2",
        "score": 100,
        "content": "correct answer"
      }
    }
  }
}
```

### 单选题（type 1）

```json
{
  "doRecord": {
    "type": 1,
    "answer": "option-id"
  }
}
```

### 多选题（type 2）

```json
{
  "doRecord": {
    "type": 2,
    "answer": ["option-id-1", "option-id-2"]
  }
}
```

### 判断题（type 22）

```json
{
  "doRecord": {
    "type": 22,
    "answer": {
      "item-id-1": {"id": "option-id", "score": 100},
      "item-id-2": {"id": "option-id", "score": 100}
    }
  }
}
```

### 拖拽匹配题（type 10）

```json
{
  "doRecord": {
    "type": 10,
    "answer": {
      "drop-zone-id-1": {
        "id": "drop-zone-id-1",
        "choiceId": "option-uuid",
        "score": 100
      }
    }
  }
}
```

### 复合题型（type 14/15/16/25）

```json
{
  "doRecord": {
    "type": 14,
    "answer": {
      "sub-exercise-id-1": {
        "type": 3,
        "score": 0,
        "answer": {
          "fill-blank-id": {"id": "...", "score": 100, "content": "..."}
        }
      }
    }
  }
}
```

## 日志

运行结束后查看 `submit_log.txt`：

```
自动答题日志 - 2026-05-21 20:23:39
============================================================

[成功] B (5f3ce7f046ab672e5835e9dd)
[成功] C (5f3ce83446ab672e5835e9df)
[跳过] 音频跟读题 (type 9)
[错误] 某页面 - 提交失败描述
```

## 常见问题

### 1. 页面被跳过（非练习页面或获取失败）

该类页面可能不是练习题，或者是视频/音频页面。

### 2. 所有页面都 530 错误

可能被 CDN 限流。检查 cookie 是否过期，或等待一段时间后重试。

### 3. serverTime 过期

重新在浏览器控制台执行 `JSON.parse(localStorage.getItem('tsinghuayingyu-front.currUser')).serverTime` 获取新的 serverTime。

### 4. 某题型未正确提交

检查日志确认题型 type 是否在支持列表中。如果遇到未支持的题型，可通过抓包分析其 API 请求格式。

## 免责声明

本脚本仅用于学习和技术研究目的。请遵守相关服务条款和法律法规。
