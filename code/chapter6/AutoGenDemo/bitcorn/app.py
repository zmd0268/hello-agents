"""比特币价格显示应用（BTC/USD）。

运行方式：
    streamlit run app.py

数据来源：
    CoinGecko 公共 API（https://www.coingecko.com/en/api），免费、无需 API Key。

设计要点：
    1. 网络错误 / 数据格式错误分别处理，全部转成用户可读文案，不暴露 traceback。
    2. 使用 st.cache_data 缓存请求结果（含失败结果），避免触发 CoinGecko 限流。
    3. 手动刷新通过 nonce + 1 强制绕过缓存；并做最短刷新间隔节流。
    4. 请求失败时降级展示上次成功数据（stale data），并醒目标注。
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Any

import requests
import streamlit as st

# ---------------------------------------------------------------------------
# 配置常量
# ---------------------------------------------------------------------------
API_URL = "https://api.coingecko.com/api/v3/simple/price"
API_PARAMS: dict[str, str] = {
    "ids": "bitcoin",
    "vs_currencies": "usd",
    "include_24hr_change": "true",
    "include_last_updated_at": "true",
}
REQUEST_HEADERS = {
    "accept": "application/json",
    "User-Agent": "btc-price-dashboard/1.0 (Streamlit)",
}

REQUEST_TIMEOUT = (3, 8)          # (连接超时, 读取超时) 秒
CACHE_TTL_SECONDS = 50            # 缓存有效期，避免触发公共 API 限流
AUTO_REFRESH_SECONDS = 60         # 自动刷新间隔
MIN_MANUAL_REFRESH_INTERVAL = 3.0  # 手动刷新最短间隔（秒），防连点

_FRAGMENT_SUPPORTED = hasattr(st, "fragment")


# ---------------------------------------------------------------------------
# 异常类型
# ---------------------------------------------------------------------------
class PriceFetchError(Exception):
    """网络层 / 接口层错误（用户可重试）。"""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class PriceDataError(Exception):
    """数据层错误（接口返回内容不符合预期）。"""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


# ---------------------------------------------------------------------------
# 数据获取与解析
# ---------------------------------------------------------------------------
def _as_number(value: Any) -> float | None:
    """安全地把任意值转换为有限浮点数；无法转换时返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, str)):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None
    return None


def _parse_payload(payload: Any) -> dict[str, Any]:
    """校验并转换 CoinGecko 返回的 JSON，异常时抛出 PriceDataError。"""
    if not isinstance(payload, dict):
        raise PriceDataError("数据源返回的内容格式异常（不是 JSON 对象）。")

    bitcoin = payload.get("bitcoin")
    if not isinstance(bitcoin, dict):
        raise PriceDataError(
            "数据源未返回比特币行情数据，可能是接口临时变更或参数异常。",
            f"顶层字段={list(payload)[:10]}",
        )

    price = _as_number(bitcoin.get("usd"))
    if price is None or price <= 0:
        raise PriceDataError(
            "数据源未返回有效的比特币价格（缺失或非正数）。",
            f"bitcoin 字段={bitcoin!r}"[:500],
        )

    # 24h 涨跌幅：缺失或明显异常时降级为 None（页面不展示涨跌，但价格照常展示）
    change_pct = _as_number(bitcoin.get("usd_24h_change"))
    if change_pct is not None and not (-100.0 < change_pct < 10000.0):
        change_pct = None

    # 24h 涨跌额：CoinGecko 不直接提供，用 当前价 / (1 + 涨跌幅) 反推昨收价
    change_amount: float | None = None
    if change_pct is not None:
        factor = 1.0 + change_pct / 100.0
        if factor > 1e-6:  # 防止 -100% 导致除零
            prev_price = price / factor
            change_amount = price - prev_price

    # 数据源更新时间（Unix 时间戳，秒级；防御性处理毫秒级）
    updated_at: datetime | None = None
    raw_ts = _as_number(bitcoin.get("last_updated_at"))
    if raw_ts is not None and raw_ts > 0:
        ts = raw_ts / 1000.0 if raw_ts > 1e11 else raw_ts
        try:
            updated_at = datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            updated_at = None

    return {
        "price": price,
        "change_pct": change_pct,
        "change_amount": change_amount,
        "updated_at": updated_at,
        "fetched_at": datetime.now(timezone.utc),
    }


def _fetch_and_parse() -> dict[str, Any]:
    """发起 HTTP 请求并解析；所有异常统一转换为业务异常。"""
    try:
        response = requests.get(
            API_URL,
            params=API_PARAMS,
            headers=REQUEST_HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
    except requests.exceptions.Timeout as exc:
        raise PriceFetchError("⏱️ 请求超时，数据源响应太慢，请稍后重试。", str(exc)) from exc
    except requests.exceptions.ConnectionError as exc:
        raise PriceFetchError("🌐 无法连接数据源，请检查网络连接后重试。", str(exc)) from exc
    except requests.exceptions.RequestException as exc:
        raise PriceFetchError("❌ 请求数据时发生网络错误，请稍后重试。", str(exc)) from exc

    if response.status_code == 429:
        raise PriceFetchError(
            "🚦 请求过于频繁，数据源暂时限制了访问，请等待约 1 分钟后再试。",
            "HTTP 429 Too Many Requests",
        )
    if response.status_code != 200:
        raise PriceFetchError(
            "❌ 行情数据源暂时不可用，请稍后重试。",
            f"HTTP {response.status_code}: {response.text[:200]}",
        )

    try:
        payload = response.json()
    except ValueError as exc:
        raise PriceFetchError("❌ 数据源返回的内容无法解析，请稍后重试。", str(exc)) from exc

    return _parse_payload(payload)


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner="⏳ 正在获取最新比特币价格…")
def fetch_price_data(nonce: int = 0) -> dict[str, Any]:
    """带缓存的取数入口。

    - 返回 {"ok": True, "data": {...}} 或 {"ok": False, "message": ..., "detail": ...}
    - 失败结果同样进入缓存，避免用户连点刷新打爆公共 API。
    - nonce 参与缓存 key：手动刷新时 nonce + 1 可立即发起新请求。
    """
    try:
        return {"ok": True, "data": _fetch_and_parse()}
    except (PriceFetchError, PriceDataError) as exc:
        return {"ok": False, "message": exc.message, "detail": exc.detail}
    except Exception as exc:  # 兜底：任何意外都不允许白屏
        return {
            "ok": False,
            "message": "❌ 获取价格时发生未预期的错误，请稍后重试。",
            "detail": repr(exc),
        }


# ---------------------------------------------------------------------------
# 状态管理
# ---------------------------------------------------------------------------
def _current_nonce() -> int:
    return int(st.session_state.get("cache_nonce", 0))


def _request_refresh() -> None:
    """手动刷新：节流 + nonce 自增以绕过缓存。"""
    now = time.monotonic()
    last = float(st.session_state.get("last_manual_refresh_at", 0.0))
    elapsed = now - last
    if elapsed < MIN_MANUAL_REFRESH_INTERVAL:
        wait = max(1, math.ceil(MIN_MANUAL_REFRESH_INTERVAL - elapsed))
        st.toast(f"刷新太频繁啦，请 {wait} 秒后再试 🙂", icon="⏳")
        return
    st.session_state["last_manual_refresh_at"] = now
    st.session_state["cache_nonce"] = _current_nonce() + 1


def load_data() -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    """返回 (数据, 错误信息)。请求失败时优先回退到上次成功数据。"""
    result = fetch_price_data(_current_nonce())

    if result.get("ok") and isinstance(result.get("data"), dict):
        data = result["data"]
        st.session_state["last_good_data"] = data
        return data, None

    error = {
        "message": str(result.get("message") or "未知错误"),
        "detail": str(result.get("detail") or ""),
    }
    last_good = st.session_state.get("last_good_data")
    if isinstance(last_good, dict):
        return last_good, error
    return None, error


# ---------------------------------------------------------------------------
# 格式化工具
# ---------------------------------------------------------------------------
def humanize_age(dt: datetime | None) -> str:
    """把时间转换为「X 秒前 / X 分钟前」的中文描述。"""
    if not isinstance(dt, datetime):
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    seconds = (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()
    if seconds < 0:
        return "刚刚"
    if seconds < 60:
        return f"{int(bytes([0]))if False else int(seconds)} 秒前"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟前"
    if seconds < 86400:
        return f"{int(seconds // 3600)} 小时前"
    return f"{int(seconds // 86400)} 天前"


def _build_delta_text(
    change_amount: float | None, change_pct: float | None
) -> str | None:
    """组合涨跌额与涨跌幅文案；负号必须位于开头，Streamlit 才会判定为下跌（红色）。"""
    if change_amount is not None and abs(change_amount) < 0.005:
        change_amount = 0.0  # 避免显示 "-0.00"

    if change_amount is not None and change_pct is not None:
        return f"{change_amount:+,.2f} USD（{change_pct:+.2f}%）"
    if change_amount is not None:
        return f"{change_amount:+,.2f} USD"
    if change_pct is not None:
        return f"{change_pct:+.2f}%"
    return None


def _serializable(data: dict[str, Any]) -> dict[str, Any]:
    """把含 datetime 的字典转换为可被 st.json 展示的形式。"""
    return {
        key: (value.isoformat() if isinstance(value, datetime) else value)
        for key, value in data.items()
    }


# ---------------------------------------------------------------------------
# 展示层
# ---------------------------------------------------------------------------
def _render_timestamp(data: dict[str, Any]) -> None:
    updated_at = data.get("updated_at")
    fetched_at = data.get("fetched_at")

    lines: list[str] = []
    if isinstance(updated_at, datetime):
        lines.append(
            f"🕒 数据更新时间：{updated_at:%Y-%m-%d %H:%M:%S} UTC"
            f"（{humanize_age(updated_at)}）"
        )
    else:
        lines.append("🕒 数据更新时间：数据源未提供")
    if isinstance(fetched_at, datetime):
        lines.append(f"📥 本次请求时间：{fetched_at:%Y-%m-%d %H:%M:%S} UTC")

    st.caption("  \n".join(lines))


def render_price_cards(data: dict[str, Any]) -> None:
    price = float(data["price"])
    change_pct = data.get("change_pct")
    change_amount = data.get("change_amount")

    left, right = st.columns(2)
    with left:
        st.metric(
            label="比特币当前价格 (USD)",
            value=f"${price:,.2f}",
            delta=_build_delta_text(change_amount, change_pct),
            help="绿色 ▲ 表示 24 小时上涨，红色 ▼ 表示下跌。",
        )
    with right:
        if change_pct is None:
            st.metric(
                label="24 小时涨跌幅",
                value="—",
                help="数据源未提供 24 小时涨跌数据。",
            )
        else:
            amount_delta = (
                f"{change_amount:+,.2f} USD" if change_amount is not None else None
            )
            st.metric(
                label="24 小时涨跌幅",
                value=f"{change_pct:+.2f}%",
                delta=amount_delta,
                help="涨跌额由「当前价格 ÷ (1 + 涨跌幅)」推算，为近似值。",
            )

    _render_timestamp(data)


def render_body() -> None:
    """获取数据并渲染核心指标（主流程与自动刷新片段共用）。"""
    data, error = load_data()

    if error is not None:
        if data is None:
            # 完全没有可用数据：明确报错 + 重试引导，不白屏
            st.error(f"**暂时无法获取比特币价格**\n\n{error['message']}")
            if error.get("detail"):
                with st.expander("技术详情（供排查问题）"):
                    st.code(error["detail"])
            st.caption("请检查网络连接后点击「🔄 刷新价格」重试。")
            return

        # 有上次成功数据：降级展示并醒目标注
        stale_at = st.session_state.get("last_good_data", {}).get("fetched_at")
        stale_hint = f"（{humanize_age(stale_at)}获取）" if isinstance(stale_at, datetime) else ""
        st.warning(
            f"**最新数据获取失败{stale_hint}，当前展示的是上次成功获取的数据。**\n\n"
            f"原因：{error['message']}"
        )
        if error.get("detail"):
            with st.expander("技术详情（供排查问题）"):
                st.code(error["detail"])

    render_price_cards(data)

    with st.expander("🔍 查看结构化数据（调试用）"):
        st.json(_serializable(data))


# ---------------------------------------------------------------------------
# 页面样式与主流程
# ---------------------------------------------------------------------------
def _inject_css() -> None:
    st.markdown(
        """
        <style>
        /* 指标卡片留白微调，保证单屏信息密度 */
        div[data-testid="stMetric"] {
            padding: 0.6rem 0.2rem;
        }
        /* 移动端（窄屏）：多列布局自动堆叠，避免横向挤压错位 */
        @media (max-width: 640px) {
            div[data-testid="stHorizontalBlock"] {
                flex-wrap: wrap !important;
                gap: 0.4rem !important;
            }
            div[data-testid="stHorizontalBlock"] > div[data-testid="stColumn"],
            div[data-testid="stHorizontalBlock"] > div[data-testid="column"] {
                flex: 1 1 100% !important;
                width: 100% !important;
                min-width: 100% !important;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def main() -> None:
    st.set_page_config(
        page_title="比特币价格 · BTC/USD",
        page_icon="₿",
        layout="centered",
        initial_sidebar_state="collapsed",
    )
    _inject_css()

    # 初始化状态
    st.session_state.setdefault("cache_nonce", 0)
    st.session_state.setdefault("last_manual_refresh_at", 0.0)

    st.title("₿ 比特币价格")
    st.caption("实时行情快照 · 数据来源：CoinGecko 公共 API")

    # ---- 交互层：刷新按钮 + 自动刷新开关 ----
    btn_col, auto_col = st.columns([1, 1.4])
    with btn_col:
        if st.button(
            "🔄 刷新价格",
            type="primary",
            use_container_width=True,
            help="点击后跳过缓存，重新向数据源请求最新价格。",
        ):
            _request_refresh()
    with auto_col:
        auto_refresh = st.checkbox(
            "每 60 秒自动刷新",
            value=False,
            help="开启后页面会每隔 60 秒自动拉取一次最新价格。",
        )

    st.divider()

    # ---- 展示层 ----
    if auto_refresh:
        if _FRAGMENT_SUPPORTED:
            # 使用 fragment 局部刷新，避免整页重跑造成闪烁
            st.fragment(run_every=AUTO_REFRESH_SECONDS)(render_body)()
        else:
            st.info(
                "当前 Streamlit 版本不支持自动刷新（需 >= 1.37），请手动点击「🔄 刷新价格」。",
                icon="ℹ️",
            )
            render_body()
    else:
        render_body()

    # ---- 页脚：数据来源与免责声明 ----
    st.divider()
    st.caption(
        "数据来源：[CoinGecko](https://www.coingecko.com/) 公共 API · "
        f"结果缓存约 {CACHE_TTL_SECONDS} 秒 · "
        "24h 涨跌额为按涨跌幅推算的近似值，仅供参考，不构成投资建议。"
    )


if __name__ == "__main__":
    main()
