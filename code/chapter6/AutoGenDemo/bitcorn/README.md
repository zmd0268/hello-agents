# ₿ 比特币价格显示应用

基于 Streamlit 的极简 BTC/USD 行情看板：打开页面即可看到当前价格、24 小时涨跌幅与涨跌额，并支持手动 /自动刷新。

## 功能特性

- **当前价格**：BTC/USD 实时价格，千分位 + 两位小数
- **24h 趋势**：同时展示涨跌额（$）与涨跌幅（%），绿涨红跌
- **数据时效**：显示数据源更新时间（UTC）与"X 分钟前"相对时间
- **手动刷新**：点击「🔄 刷新价格」跳过缓存立即取数（3 秒节流防连点）
- **自动刷新**：可勾选每 60 秒自动刷新（依赖 Streamlit >= 1.37 的 `st.fragment`）
- **健壮性**：超时 / 断网 / HTTP 429 / 字段缺失均有友好提示；失败时降级展示上次成功数据
- **移动端适配**：窄屏下指标卡片自动纵向堆叠

## 快速开始

```bash
pip install -r requirements.txt
streamlit run app.py
```

浏览器默认打开 `http://localhost:8501`。

## 数据来源

- **接口**：CoinGecko 公共 API — `GET /api/v3/simple/price`
- **参数**：`ids=bitcoin&vs_currencies=usd&include_24hr_change=true&include_last_updated_at=true`
- **优点**：免费、无需 API Key
- **限流**：公共接口约 10–30 次/分钟，因此应用内置约 50 秒缓存

## 已知限制

1. **缓存延迟**：结果缓存约 50 秒，非严格"毫秒级实时"；需要即时数据请点击刷新按钮。
2. **限流风险**：CoinGecko 公共接口对高频访问有限制。已通过「缓存 + 失败结果缓存 + 刷新节流」三重保护，但在共享出口 IP 的环境下仍可能遇到 429。
3. **涨跌额为推算值**：CoinGecko 不直接提供 24h 涨跌额，应用按 `当前价 - 当前价 / (1 + 涨跌幅/100)` 反推昨收价后计算，与交易所口径可能存在小幅偏差。
4. **自动刷新**：需要 Streamlit >= 1.37；低版本会自动提示并降级为手动刷新。
5. **无历史行情**：本版本仅提供最新快照，不含 K 线图与多币种切换。

## 可调参数（`app.py` 顶部常量）

| 常量 | 默认值 | 说明 |
|---|---|---|
| `CACHE_TTL_SECONDS` | 50 | 缓存有效期（秒） |
| `AUTO_REFRESH_SECONDS` | 60 | 自动刷新间隔（秒） |
| `MIN_MANUAL_REFRESH_INTERVAL` | 3.0 | 手动刷新最短间隔（秒） |
| `REQUEST_TIMEOUT` | `(3, 8)` | 连接 / 读取超时（秒） |

## 错误处理策略

| 场景 | 用户看到的内容 |
|---|---|
| 连接超时 / 断网 | 「⏱️ 请求超时…」/「🌐 无法连接数据源…」+ 刷新引导 |
| HTTP 429 | 「🚦 请求过于频繁，请等待约 1 分钟后再试」 |
| HTTP 非 200 | 「❌ 行情数据源暂时不可用，请稍后重试」 |
| 返回字段缺失 | 「数据源未返回有效的比特币价格」+ 技术详情折叠区 |
| 已有历史数据时失败 | 黄色警告 + 继续展示上次成功数据（标注获取时间） |
````

---

## 实现要点对照验收标准

| 验收项 | 实现位置 |
|---|---|
| 价格两位小数 + 千分位 | `f"${price:,.2f}"` |
| 涨跌幅 + 涨跌额同时展示 | `st.metric` 的 value/delta 组合 |
| 绿涨红跌 | delta 负号置于字符串开头，Streamlit 原生配色 |
| 数据更新时间（UTC 格式） | `_render_timestamp` + `humanize_age` |
| 刷新按钮可用 | `nonce + 1` 绕过缓存 + 3 秒节流 + toast 提示 |
| spinner | `@st.cache_data(show_spinner=...)`（仅真实请求时出现） |
| 不白屏 / 不抛 traceback | `fetch_price_data` 双层 try/except 兜底，技术详情折叠展示 |
| 失败展示上次数据 | `st.session_state["last_good_data"]` + 黄色警告 |
| 移动端堆叠 | CSS `@media (max-width: 640px)` 覆盖 `stHorizontalBlock` |
| 快速连点不崩溃 | 失败结果进缓存 + 手动刷新节流 |

请代码审查员检查。
---------- ModelClientStreamingChunkEvent (CodeReviewer) ----------
# 代码审查报告 — 比特币价格显示应用

## 总体评价

代码结构清晰，分层合理（取数 / 缓存 / 校验 / 展示 / 交互分离），注释与文档完善，错误处理层次分明（网络层与数据层异常分离 + 兜底 Exception），README 与验收标准对照表做得很好。**整体质量良好，但存在一处必须修复的严重代码残留问题**，另有若干中等/轻微问题建议一并处理。

---

## 🔴 P0 严重问题（必须修复）

### 1. `humanize_age` 中存在明显的残留/垃圾代码

```python
if seconds < 60:
    return f"{int(bytes([0]))if False else int(seconds)} 秒前"
```

`int(bytes([0])) if False else int(seconds)` 虽然运行结果等价于 `int(seconds)`（因条件恒为 `False`，前半段不会求值），但这是典型的编辑器残留/手误产物，严重损害可读性，且会让审查者怀疑其他分支是否也存在类似隐患。

**修复：**

```python
if seconds < 60:
    return f"{int(seconds)} 秒前"
```

建议同时对全文件做一次 `grep "if False"` / `grep "bytes(\[0\])"` 自检，确认无同类残留。

---

## 🟠 P1 中等问题（建议修复）

### 2. "失败结果进缓存防连点"与"nonce 刷新绕过缓存"存在语义矛盾

README 与注释宣称"失败结果也进缓存，避免用户连点刷新打爆公共 API"，但实际保护链条是：

- 手动刷新 → `nonce + 1` → **缓存键变化 → 一定发起新请求**，失败缓存对手动刷新路径无效；
- 真正的防连点依赖 `MIN_MANUAL_REFRESH_INTERVAL = 3.0` 节流；
- 失败缓存只对"自动刷新 / 页面无操作重跑 / 相同 nonce 的重复渲染"生效。

这不是 Bug，但**注释与文档的表述不准确**，容易误导后续维护者。建议二选一：

- **方案 A（推荐，改文档）**：把注释改为"失败结果进缓存，避免自动刷新与页面重跑时反复请求；手动刷新由 3 秒节流保护"。
- **方案 B（改代码）**：手动刷新时不仅 `nonce+1`，同时区分"失败缓存窗口"，例如失败后 30 秒内手动刷新也直接复用失败结果并提示剩余等待时间。

### 3. 右侧 `st.metric` 的"涨跌幅数值本身"不着色，颜色语义不完整

```python
st.metric(label="24 小时涨跌幅", value=f"{change_pct:+.2f}%", delta=amount_delta, ...)
```

Streamlit 只对 `delta` 参数染色，`value` 不着色。当前效果是：涨跌幅数字为黑色，其下方的涨跌额着色；价格列的 delta 着色。需求要求"用颜色区分涨/跌"，**基本满足但不直观**，用户第一眼看到的涨跌幅大数字没有颜色。

**建议（按优先级）：**

- **最小改动**：把右侧 metric 改为 `value=涨跌额`、`delta=涨跌幅`，让百分比作为 delta 染色，语义更自然；或
- **保持现状**：在 `help` 中明确"颜色由下方涨跌额指示"；或
- **自定义 HTML**：用 `st.markdown(..., unsafe_allow_html=True)` 渲染带色的百分比，但会牺牲原生组件的一致性，不推荐。

### 4. `st.cache_data` 的缓存键随 nonce 无限增长

每次手动刷新都会产生新的缓存条目 `(nonce, ...)`。虽然有 50 秒 TTL 兜底清理，但高频刷新场景下（如演示时反复点击）短期内存会累积多个条目。影响很小，但可在注释中说明，或改为刷新时调用 `fetch_price_data.clear()`（当前只有一个缓存函数，清空代价可接受）。**非阻塞项，建议记录在 README 已知限制中。**

---

## 🟡 P2 轻微问题 / 优化建议

### 5. 涨跌额为 0 时显示 `+0.00 USD`，会被 Streamlit 判定为"上涨"（绿色向上）

```python
if change_amount is not None and abs(change_amount) < 0.005:
    change_amount = 0.0
...
return f"{change_amount:+,.2f} USD（{change_pct:+.2f}%）"
```

`+0.00` 被 Streamlit 视为非负 → 绿色向上箭头，与"持平"语义不符。Streamlit 原生不支持中性灰色 delta。建议：
- 当 `change_amount == 0 and change_pct == 0` 时，`delta=None`，并在 value 或 caption 中显示"持平"；
- 或在 `help` 中说明"接近 0 的变动可能显示为上涨色，属框架限制"。

### 6. 价格列与右侧列信息重复

价格列 delta 已包含 `金额（百分比）`，右侧列又展示 `百分比 + 金额`。信息冗余，移动端窄屏下长 delta 字符串易换行/挤压。建议：
- 价格列 delta 仅保留百分比（`+2.34%`），右侧列展示涨跌额；
- 或合并为单列，减少视觉噪音。

### 7. `response.text[:200]` 直接进入 `detail` 展示

折叠在 expander 中风险很低，但 API 原始英文错误对普通用户无意义。建议在 `detail` 前加一行中文说明（如 `"接口原始响应（供排查）"`），或仅在开发模式展示。当前实现可接受。

### 8. 自动刷新 fragment 的动态包装方式

```python
st.fragment(run_every=AUTO_REFRESH_SECONDS)(render_body)()
```

每次 rerun 都新建 fragment 装饰器。功能上可用，但更规范的写法是模块级定义：

```python
@st.fragment(run_every=AUTO_REFRESH_SECONDS)
def _auto_refresh_fragment() -> None:
    render_body()
```

避免每次重跑重新创建装饰器对象，也更利于阅读。**非阻塞。**

### 9. `_FRAGMENT_SUPPORTED` 降级分支几乎不会触发

`requirements.txt` 已强制 `streamlit>=1.37`，降级分支属于防御性代码，保留无妨，但可在注释中标注"仅为防御，正常不会走到"。

---

## ✅ 安全性审查

- `unsafe_allow_html=True` 仅用于**硬编码 CSS**，无用户输入拼接，**安全**。
- API 响应通过 `st.code` / `st.json` / `st.metric` 展示，Streamlit 自动转义，**无 XSS 风险**。
- 无密钥、无用户输入注入点、无命令/SQL 执行，**安全面良好**。
- `detail` 中的 `repr(exc)` 与 `response.text[:200]` 已截断，且置于折叠区，**信息泄露风险低**。

---

## ✅ 错误处理审查

- 网络异常（Timeout / ConnectionError / RequestException）、HTTP 429、非 200、JSON 解析失败、字段缺失、数值非法，**覆盖完整**。
- 双层 `try/except` + 兜底 `Exception`，**不会白屏、不抛 traceback**，符合验收标准。
- stale data 降级 + 黄色警告 + 获取时间标注，**设计良好**。
- 唯一建议：`fetch_price_data` 兜底 `except Exception` 的 `detail=repr(exc)` 在生产环境可考虑改为通用文案 + 日志，避免向用户暴露内部异常结构（当前折叠展示，风险可接受）。

---

## 📋 修复优先级清单

| 优先级 | 问题 | 动作 |
|---|---|---|
| P0 | `humanize_age` 残留 `if False` 代码 | **必须删除** |
| P1 | 失败缓存与 nonce 的文档表述矛盾 | 修正注释/README 或调整策略 |
| P1 | 涨跌幅数值不着色 | 调整 metric 的 value/delta 组合 |
| P2 | 0 值 delta 显示绿色上涨 | 加"持平"处理或文档说明 |
| P2 | 信息重复 / 移动端长文本 | UI 微调 |
| P2 | 缓存键随 nonce 增长 | 注释说明或改用 `clear()` |
| P2 | fragment 动态包装 | 改为模块级装饰函数（可选） |

---

## 结论

**代码质量：良好（修复 P0 后可上线）。** 架构清晰、错误处理扎实、安全性无虞。核心阻塞项仅第 1 条残留代码；第 2、3 条建议在交付前处理，以消除文档与实现的不一致并提升涨跌颜色可读性。README 与验收对照表完整，交付物齐全。
