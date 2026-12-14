#!/usr/bin/env python3
"""Turn a normalized crypto snapshot and manual evidence into a guarded analysis."""

from __future__ import annotations

import argparse
import json
import math
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


WEIGHTS = {
    "technical": 0.30,
    "derivatives": 0.25,
    "fundamental": 0.20,
    "onchain": 0.15,
    "sentiment": 0.10,
}

CRITICAL_SCAM_FLAGS = {
    "withdrawal_blocked": "提现被阻止",
    "advance_fee_to_withdraw": "要求先付税费/保证金才能提现",
    "seed_or_private_key_requested": "索要助记词或私钥",
    "remote_access_requested": "要求安装远程控制软件",
    "recovery_fee_requested": "追损/追回资金前置收费",
    "honeypot_or_sell_blocked": "疑似貔貅盘或无法卖出",
}

SCAM_LABELS = {
    "unsolicited_contact": "陌生人主动联系",
    "relationship_grooming": "以恋爱/友情长期建立信任",
    "guaranteed_returns": "保证收益或内幕拉盘承诺",
    "private_wallet_transfer": "要求转入私人地址",
    "unverified_platform": "平台/网站无法独立验证",
    "withdrawal_blocked": "提现受阻",
    "advance_fee_to_withdraw": "提现前需追加税费/保证金",
    "seed_or_private_key_requested": "索要助记词/私钥",
    "remote_access_requested": "要求远程控制设备",
    "recovery_fee_requested": "追损前置收费",
    "pump_group_urgency": "群聊倒计时/紧迫拉盘话术",
    "honeypot_or_sell_blocked": "无法卖出/疑似貔貅盘",
    "dangerous_contract_permissions": "危险合约权限",
    "unlocked_or_removable_lp": "LP 未锁定或可撤走",
    "severe_holder_concentration": "持仓严重集中",
    "wash_trading_or_fake_volume": "疑似刷量/虚假成交",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def load_json(path: str | None, default: Any) -> Any:
    if not path:
        return default
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))


def num(value: Any) -> float | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def fmt(value: Any, digits: int = 2, suffix: str = "") -> str:
    number = num(value)
    return "未知" if number is None else f"{number:,.{digits}f}{suffix}"


def scaled_manual(value: Any) -> float | None:
    number = num(value)
    if number is None:
        return None
    if not -2 <= number <= 2:
        raise ValueError(f"manual score must be within -2..2, got {number}")
    return number * 50.0


def select_timeframe(snapshot: dict[str, Any], requested: str | None) -> tuple[str | None, dict[str, Any]]:
    timeframes = snapshot.get("timeframes") or {}
    if requested and requested in timeframes:
        return requested, timeframes[requested].get("indicators") or {}
    for candidate in ("4H", "1H", "1D"):
        if candidate in timeframes:
            return candidate, timeframes[candidate].get("indicators") or {}
    if timeframes:
        key = next(iter(timeframes))
        return key, timeframes[key].get("indicators") or {}
    return None, {}


def score_technical(indicators: dict[str, Any]) -> tuple[float | None, list[str], list[str]]:
    if not indicators or indicators.get("error"):
        return None, [], ["缺少可用的确认K线指标"]
    score = 0.0
    bull: list[str] = []
    bear: list[str] = []
    trend = indicators.get("trend")
    if trend == "up":
        score += 35
        bull.append("收盘价、EMA20 与 EMA50 呈多头排列且短均线斜率向上")
    elif trend == "down":
        score -= 35
        bear.append("收盘价、EMA20 与 EMA50 呈空头排列且短均线斜率向下")
    else:
        bear.append("均线结构混合，趋势优势不清晰")
    structure = indicators.get("structure")
    if structure == "higher_highs_lows":
        score += 20
        bull.append("最近结构出现更高高点和更高低点")
    elif structure == "lower_highs_lows":
        score -= 20
        bear.append("最近结构出现更低高点和更低低点")
    rsi = num(indicators.get("rsi14"))
    if rsi is not None:
        if rsi >= 80:
            score -= 10
            bear.append(f"RSI14={rsi:.1f}，短线过热与回撤风险上升")
        elif rsi >= 60:
            score += 8
            bull.append(f"RSI14={rsi:.1f}，动量偏强但尚需防拥挤")
        elif rsi <= 20:
            bear.append(f"RSI14={rsi:.1f}，极弱不等于已经见底")
        elif rsi <= 40:
            score -= 8
            bear.append(f"RSI14={rsi:.1f}，动量偏弱")
    volume_z = num(indicators.get("volume_z20"))
    ret = num(indicators.get("bar_change_pct"))
    if volume_z is not None and ret is not None:
        if volume_z >= 1 and ret > 0:
            score += min(15, volume_z * 5)
            bull.append(f"成交额相对20期均值放大（z={volume_z:.2f}）并伴随价格上涨")
        elif volume_z >= 1 and ret < 0:
            score -= min(15, volume_z * 5)
            bear.append(f"放量下跌（成交额z={volume_z:.2f}）")
        elif volume_z < -0.5:
            bear.append("近期成交额低于常态，突破可信度有限")
    return clamp(score, -100, 100), bull, bear


def score_derivatives(snapshot: dict[str, Any], indicators: dict[str, Any]) -> tuple[float | None, list[str], list[str], list[str]]:
    data = snapshot.get("derivatives") or {}
    orderbook = snapshot.get("orderbook") or {}
    values_present = sum(
        num(data.get(key)) is not None
        for key in ("funding_rate", "oi_change_24periods_pct", "long_short_account_ratio", "taker_buy_sell_ratio")
    )
    if values_present < 2:
        return None, [], [], ["衍生品证据不足（至少需要两项：资金费率、OI、多空比、主动成交）"]
    score = 0.0
    bull: list[str] = []
    bear: list[str] = []
    contradictions: list[str] = []
    oi = num(data.get("oi_change_24periods_pct"))
    price_ret = num(data.get("spot_change_24h_pct"))
    if oi is not None and price_ret is not None:
        if price_ret > 0 and oi > 1:
            score += 18
            bull.append(f"价格与OI同步上升（价格{price_ret:.2f}%，OI {oi:.2f}%）")
            contradictions.append("价格与OI同升也可能代表多头拥挤，需结合资金费率和主动成交")
        elif price_ret > 0 and oi < -1:
            score += 5
            contradictions.append("价格上涨但OI下降，更像回补/去杠杆，新增趋势资金有限")
        elif price_ret < 0 and oi > 1:
            score -= 18
            bear.append(f"价格下跌而OI增加（价格{price_ret:.2f}%，OI {oi:.2f}%），新增空头或套牢风险上升")
        elif price_ret < 0 and oi < -1:
            score -= 5
            contradictions.append("价格与OI同降，去杠杆后延续方向尚不确定")
    funding = num(data.get("funding_rate"))
    if funding is not None:
        if funding >= 0.001:
            score -= 18
            bear.append(f"资金费率{funding * 100:.3f}%偏高，多头拥挤/挤压风险上升")
        elif funding <= -0.001:
            score += 12
            bull.append(f"资金费率{funding * 100:.3f}%显著为负，存在空头拥挤与反向挤压可能")
        elif abs(funding) <= 0.0002:
            score += 5
            bull.append("资金费率接近中性，暂未显示极端单边拥挤")
    long_short = num(data.get("long_short_account_ratio"))
    if long_short is not None:
        if long_short >= 1.8:
            score -= 12
            bear.append(f"账户多空比{long_short:.2f}明显偏多，反向挤压风险增加")
        elif long_short <= 0.6:
            score += 8
            bull.append(f"账户多空比{long_short:.2f}明显偏空，潜在短挤压但非买入信号")
    taker_ratio = num(data.get("taker_buy_sell_ratio"))
    if taker_ratio is not None:
        if taker_ratio >= 1.10:
            score += 20
            bull.append(f"最近主动买/卖量比{taker_ratio:.2f}，主动买入占优")
        elif taker_ratio <= 0.90:
            score -= 20
            bear.append(f"最近主动买/卖量比{taker_ratio:.2f}，主动卖出占优")
    imbalance = num(orderbook.get("imbalance"))
    if imbalance is not None:
        if imbalance >= 0.20:
            score += 8
            bull.append(f"20档盘口买方不平衡{imbalance:.2f}，仅作为弱证据")
            contradictions.append("盘口挂单可撤销或诱导，必须由实际成交持续确认")
        elif imbalance <= -0.20:
            score -= 8
            bear.append(f"20档盘口卖方不平衡{imbalance:.2f}，仅作为弱证据")
    return clamp(score, -100, 100), bull, bear, contradictions


def score_manual_domain(values: list[Any], quality_factor: float = 1.0) -> float | None:
    scored = [scaled_manual(value) for value in values if value is not None]
    return (sum(scored) / len(scored) * quality_factor) if scored else None


def manual_provenance(data: dict[str, Any]) -> bool:
    """Manual scores do not count without a timestamp and named source."""
    return bool(data.get("source") and data.get("as_of"))


def manual_quality_factor(data: dict[str, Any]) -> float:
    return 0.5 if data.get("independent") is False else 1.0


def score_fundamental(evidence: dict[str, Any]) -> float | None:
    data = evidence.get("fundamental") or {}
    if not manual_provenance(data):
        return None
    qualities = [
        data.get("usage_quality"),
        data.get("tokenomics_quality"),
        data.get("valuation_quality"),
        data.get("team_security_quality"),
    ]
    factor = manual_quality_factor(data)
    score = score_manual_domain(qualities, factor)
    unlock = scaled_manual(data.get("unlock_risk")) if data.get("unlock_risk") is not None else None
    if score is None and unlock is None:
        return None
    return clamp((score or 0.0) - max(0.0, unlock or 0.0) * 0.5 * factor, -100, 100)


def score_onchain(snapshot: dict[str, Any], evidence: dict[str, Any]) -> float | None:
    data = evidence.get("onchain") or {}
    manual = None
    if manual_provenance(data):
        manual = score_manual_domain(
            [data.get("smart_money_flow"), data.get("exchange_flow"), data.get("holder_quality"), data.get("liquidity_quality")],
            manual_quality_factor(data),
        )
    pool = (snapshot.get("onchain") or {}).get("primary_pool") or {}
    reserve = num(pool.get("reserve_usd"))
    liquidity_component = None
    if reserve is not None:
        if reserve >= 5_000_000:
            liquidity_component = 35.0
        elif reserve >= 1_000_000:
            liquidity_component = 20.0
        elif reserve >= 250_000:
            liquidity_component = 0.0
        elif reserve >= 50_000:
            liquidity_component = -35.0
        else:
            liquidity_component = -75.0
    components = [value for value in (manual, liquidity_component) if value is not None]
    return sum(components) / len(components) if components else None


def score_sentiment(evidence: dict[str, Any]) -> float | None:
    data = evidence.get("sentiment") or {}
    if not manual_provenance(data):
        return None
    return score_manual_domain(
        [data.get("score"), data.get("acceleration"), data.get("catalyst_quality")], manual_quality_factor(data)
    )


def scam_assessment(snapshot: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    scam = evidence.get("scam") or {}
    active = [SCAM_LABELS[key] for key in SCAM_LABELS if scam.get(key) is True]
    critical = [CRITICAL_SCAM_FLAGS[key] for key in CRITICAL_SCAM_FLAGS if scam.get(key) is True]
    score = 0.0
    weights = {
        "unsolicited_contact": 10,
        "relationship_grooming": 25,
        "guaranteed_returns": 25,
        "private_wallet_transfer": 25,
        "unverified_platform": 20,
        "withdrawal_blocked": 40,
        "advance_fee_to_withdraw": 50,
        "seed_or_private_key_requested": 100,
        "remote_access_requested": 70,
        "recovery_fee_requested": 60,
        "pump_group_urgency": 25,
        "honeypot_or_sell_blocked": 100,
        "dangerous_contract_permissions": 45,
        "unlocked_or_removable_lp": 35,
        "severe_holder_concentration": 35,
        "wash_trading_or_fake_volume": 30,
    }
    for key, weight in weights.items():
        if scam.get(key) is True:
            score += weight
    if scam.get("relationship_grooming") and scam.get("private_wallet_transfer"):
        score = max(score, 90)
    if scam.get("withdrawal_blocked") and scam.get("advance_fee_to_withdraw"):
        score = 100
    pool = (snapshot.get("onchain") or {}).get("primary_pool") or {}
    reserve = num(pool.get("reserve_usd"))
    volume = num(pool.get("volume_24h_usd"))
    if reserve is not None:
        if reserve < 50_000:
            score += 35
            active.append(f"主池流动性极低（约${reserve:,.0f}）")
        elif reserve < 250_000:
            score += 18
            active.append(f"主池流动性偏低（约${reserve:,.0f}）")
    if reserve and volume and volume / reserve > 12:
        score += 15
        active.append("24h成交额相对池深异常高，需排查刷量/高换手")
    return {"score": clamp(score, 0, 100), "active_flags": active, "critical_flags": critical}


def market_risk(snapshot: dict[str, Any], evidence: dict[str, Any], indicators: dict[str, Any], scam: dict[str, Any]) -> tuple[float, list[str]]:
    risk = max(15.0, scam["score"])
    notes: list[str] = []
    context = evidence.get("context") or {}
    if context.get("low_cap_or_meme"):
        risk += 15
        notes.append("低市值/Meme 标的具有额外流动性与操纵风险")
        asset = snapshot.get("asset") or {}
        primary_pool = (snapshot.get("onchain") or {}).get("primary_pool") or {}
        if not asset.get("network") or not asset.get("token_address") or not primary_pool.get("pool_address"):
            risk += 25
            notes.append("低市值标的缺少可唯一核验的链、合约地址或主池地址")
    atr_pct = num(indicators.get("atr_pct"))
    if atr_pct is not None:
        if atr_pct >= 8:
            risk += 20
            notes.append(f"单周期ATR约{atr_pct:.2f}%，波动极高")
        elif atr_pct >= 4:
            risk += 10
            notes.append(f"单周期ATR约{atr_pct:.2f}%，波动偏高")
    funding = num((snapshot.get("derivatives") or {}).get("funding_rate"))
    if funding is not None and abs(funding) >= 0.001:
        risk += 10
        notes.append("资金费率极端，单边拥挤/强平风险上升")
    pool = (snapshot.get("onchain") or {}).get("primary_pool") or {}
    reserve = num(pool.get("reserve_usd"))
    if reserve is not None and reserve < 250_000:
        risk += 20
        notes.append("池深不足，退出滑点和止损失效风险较高")
    return clamp(risk, 0, 100), notes


def pre_move_score(snapshot: dict[str, Any], evidence: dict[str, Any], indicators: dict[str, Any]) -> tuple[float, list[str]]:
    score = 0.0
    reasons: list[str] = []
    position = num(indicators.get("range_position"))
    if position is not None and 0.30 <= position <= 0.85:
        score += 15
        reasons.append("价格仍处于近期区间内部而非明显末端追高")
    volume_z = num(indicators.get("volume_z20"))
    if volume_z is not None and 1.0 <= volume_z <= 3.0:
        score += 15
        reasons.append("成交额温和异常放大")
    elif volume_z is not None and 0.5 <= volume_z < 1.0:
        score += 7
        reasons.append("成交额略高于常态")
    oi = num((snapshot.get("derivatives") or {}).get("oi_change_24periods_pct"))
    if oi is not None and oi >= 3:
        score += 15
        reasons.append("OI 边际增加")
    elif oi is not None and oi >= 1:
        score += 7
        reasons.append("OI 小幅增加")
    funding = num((snapshot.get("derivatives") or {}).get("funding_rate"))
    if funding is not None and abs(funding) <= 0.0005:
        score += 10
        reasons.append("资金费率尚未极端")
    taker = num((snapshot.get("derivatives") or {}).get("taker_buy_sell_ratio"))
    if taker is not None and taker >= 1.10:
        score += 15
        reasons.append("主动买入量占优")
    elif taker is not None and taker >= 1.05:
        score += 8
        reasons.append("主动买入量轻微占优，尚需持续性确认")
    imbalance = num((snapshot.get("orderbook") or {}).get("imbalance"))
    if imbalance is not None and imbalance >= 0.20:
        score += 5
        reasons.append("盘口买方不平衡（弱证据）")
    elif imbalance is not None and imbalance >= 0.10:
        score += 3
        reasons.append("盘口轻微偏买（弱证据）")
    acceleration = num((evidence.get("sentiment") or {}).get("acceleration"))
    if acceleration is not None and acceleration > 0 and manual_provenance(evidence.get("sentiment") or {}):
        score += 10
        reasons.append("经来源标注的情绪/关注度正在改善")
    onchain_flow = num((evidence.get("onchain") or {}).get("smart_money_flow"))
    if onchain_flow is not None and onchain_flow > 0 and manual_provenance(evidence.get("onchain") or {}):
        score += 15
        reasons.append("经来源标注的聪明钱流向偏正")
    ret = num(indicators.get("return_24bars_pct"))
    if ret is not None and ret >= 15:
        score -= 20
        reasons.append("价格已显著上涨，前兆信号可能已演变为追高风险")
    return clamp(score, 0, 100), reasons


def check_levels(context: dict[str, Any]) -> dict[str, Any] | None:
    entry, stop, target = (num(context.get(k)) for k in ("entry", "invalidation", "target"))
    if None in (entry, stop, target):
        return None
    if min(entry, stop, target) <= 0 or not (stop < entry < target or target < entry < stop):
        return {"error": "价格须为正，止损与目标须分处入场价两侧"}
    return {
        "side": "多" if stop < entry else "空",
        "entry": entry, "stop": stop, "target": target,
        "reward_risk_ratio": abs(target - entry) / abs(entry - stop),
    }


def position_plan(evidence: dict[str, Any], risk_score: float) -> dict[str, Any] | None:
    context = evidence.get("context") or {}
    equity = num(context.get("account_equity"))
    accepted = num(context.get("accepted_risk_pct"))
    entry = num(context.get("entry"))
    invalidation = num(context.get("invalidation"))
    levels = check_levels(context) or {}
    if "error" in levels or None in (equity, accepted, entry, invalidation):
        return None
    if min(equity, accepted, entry, invalidation) <= 0 or entry == invalidation:
        return None
    educational_cap = 0.25 if context.get("low_cap_or_meme") or risk_score >= 45 else 0.5
    effective = min(accepted, educational_cap, 1.0)
    risk_capital = equity * effective / 100.0
    distance = abs(entry - invalidation)
    units = risk_capital / distance
    return {
        "requested_risk_pct": accepted,
        "effective_risk_pct": effective,
        "educational_cap_pct": educational_cap,
        "risk_capital": risk_capital,
        "units": units,
        "notional_at_entry": units * entry,
        "reward_risk_ratio": levels.get("reward_risk_ratio"),
        "downgraded": accepted > effective,
    }


def risk_level(score: float) -> str:
    if score >= 85:
        return "极高"
    if score >= 60:
        return "高"
    if score >= 35:
        return "中"
    return "低"


def recent_at(stamp, reference, hours):
    try:
        published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        return timedelta(0) <= reference - published <= timedelta(hours=hours)
    except (AttributeError, ValueError, TypeError):
        return False


def supplement(snapshot, evidence, scores, weights):
    """Apply partial credit only for measured inputs. Never score raw headlines."""
    public = snapshot.get("public_evidence")
    if not public:
        return []
    reference = datetime.fromisoformat(snapshot["generated_at"].replace("Z", "+00:00"))
    sources = public["sources"]
    notes = []
    event = evidence.get("sentiment") or {}
    if scores["sentiment"] is not None:
        url = urlsplit(str(event.get("source")))
        if (not recent_at(event.get("as_of"), reference, 72) or not event.get("evidence")
                or url.scheme != "https" or not url.hostname or event.get("independent") is not True
                or num(event.get("score")) is None):
            scores["sentiment"] = None
            notes.append("消息缺少独立核实或超出72小时，仅作背景")
        else:
            weights["sentiment"] *= 0.5
    for domain, hours, fields in (
        ("fundamental", 168, ("usage_quality", "tokenomics_quality", "valuation_quality",
                              "team_security_quality", "unlock_risk")),
        ("onchain", 24, ("smart_money_flow", "exchange_flow", "holder_quality", "liquidity_quality")),
    ):
        manual = evidence.get(domain) or {}
        if scores[domain] is None or not manual_provenance(manual):
            continue
        if not recent_at(manual["as_of"], reference, hours) or not manual.get("evidence") or manual.get("independent") is not True:
            scores[domain] = None
            notes.append(f"{domain} 手工数据过期或缺少独立证据，改用可用的公开指标")
        else:
            weights[domain] *= sum(num(manual.get(key)) is not None for key in fields) / len(fields)
    if public["symbol"] != snapshot["asset"]["symbol"] or not recent_at(public["collected_at"], reference, 1):
        notes.append("补充数据标的或采集时间不匹配")
        return notes
    yesterday = (reference - timedelta(days=1)).date().isoformat()
    current_day = public["day_utc"] == yesterday
    usage = []
    if current_day and scores["fundamental"] is None:
        for key in ("fees", "activity"):
            if key in public and sources[key]["status"] == "ok":
                current, prior = public[key]["last_7d"], public[key]["prior_7d"]
                usage.append(100 * (current - prior) / (current + prior))
        if usage:
            scores["fundamental"] = sum(usage) / len(usage)
            weights["fundamental"] *= len(usage) / 4
    flow = public.get("flow")
    if flow and scores["onchain"] is None and sources["flow"]["status"] == "ok":
        if flow["kind"] == "exchange" and current_day:
            scores["onchain"] = -100 * flow["net_usd"] / (flow["in_usd"] + flow["out_usd"])
            weights["onchain"] *= 0.5
        elif flow["kind"] == "pool" and flow["count"] >= 10 and recent_at(flow["end"], reference, 1):
            scores["onchain"] = 100 * flow["net_usd"] / (flow["buy_usd"] + flow["sell_usd"])
            weights["onchain"] *= 0.25
    if not current_day:
        notes.append("上一个完整 UTC 日的数据尚未更新")
    return notes


def analyze(snapshot: dict[str, Any], evidence: dict[str, Any], requested_timeframe: str | None) -> dict[str, Any]:
    timeframe, indicators = select_timeframe(snapshot, requested_timeframe)
    technical, tech_bull, tech_bear = score_technical(indicators)
    derivatives, deriv_bull, deriv_bear, contradictions = score_derivatives(snapshot, indicators)
    fundamental = score_fundamental(evidence)
    onchain = score_onchain(snapshot, evidence)
    sentiment = score_sentiment(evidence)
    domain_scores = {
        "technical": technical,
        "derivatives": derivatives,
        "fundamental": fundamental,
        "onchain": onchain,
        "sentiment": sentiment,
    }
    weights = WEIGHTS.copy()
    evidence_notes = supplement(snapshot, evidence, domain_scores, weights)
    used = {key: weight for key, weight in weights.items() if domain_scores[key] is not None}
    available_weight = sum(used.values())
    composite = (
        sum(domain_scores[key] * weight for key, weight in used.items()) / available_weight
        if available_weight
        else 0.0
    )
    coverage = available_weight / sum(WEIGHTS.values())
    scam = scam_assessment(snapshot, evidence)
    risk, risk_notes = market_risk(snapshot, evidence, indicators, scam)
    pre_move_evidence = evidence if domain_scores["sentiment"] is not None else {**evidence, "sentiment": {}}
    pre_move, pre_move_reasons = pre_move_score(snapshot, pre_move_evidence, indicators)
    position = position_plan(evidence, risk)
    non_technical = sum(value is not None for key, value in domain_scores.items() if key != "technical")
    levels = check_levels(evidence.get("context") or {})
    rr = (levels or {}).get("reward_risk_ratio")
    if technical is not None and derivatives is not None:
        if technical >= 20 and derivatives <= -10:
            contradictions.append("技术结构偏多，但衍生品/主动成交偏空，跨域信号冲突")
        elif technical <= -20 and derivatives >= 10:
            contradictions.append("技术结构偏空，但衍生品/主动成交偏多，跨域信号冲突")
    context = evidence.get("context") or {}
    asset = snapshot.get("asset") or {}
    primary_pool = (snapshot.get("onchain") or {}).get("primary_pool") or {}
    identity_gap = bool(
        context.get("low_cap_or_meme")
        and (not asset.get("network") or not asset.get("token_address") or not primary_pool.get("pool_address"))
    )
    sources = snapshot.get("source_status") or {}
    invalid_market = any(
        sources.get(key, {}).get("status", "ok") != "ok"
        for key in ("okx_ticker", "okx_candles_1H", "okx_candles_4H")
    )
    if invalid_market or identity_gap:
        levels = None

    if scam["critical_flags"] or risk >= 75:
        recommendation = "AVOID"
        recommendation_cn = "规避"
    elif invalid_market:
        recommendation = "WATCH"
        recommendation_cn = "仅观察（行情缺失或过期）"
    elif levels and ("error" in levels or rr < 2 - 1e-10):
        recommendation = "WATCH"
        recommendation_cn = "仅观察（价位无效或收益风险比不足）"
    elif identity_gap or coverage < 0.45 or technical is None or non_technical == 0:
        recommendation = "WATCH"
        recommendation_cn = "仅观察"
    elif composite >= 25:
        if snapshot.get("public_evidence") and not levels:
            recommendation = "WATCH"
            recommendation_cn = "仅观察（等待结构位和盈亏比确认）"
        elif coverage < 0.65:
            recommendation = "WATCH"
            recommendation_cn = "仅观察（证据覆盖不足）"
        elif levels and levels["side"] != "多":
            recommendation = "WATCH"
            recommendation_cn = "仅观察（方向冲突或收益风险比不足）"
        else:
            recommendation = "CONDITIONAL_LONG"
            recommendation_cn = "条件成立才考虑"
    elif composite <= -25:
        recommendation = "BEARISH_CAUTION"
        recommendation_cn = "偏空谨慎"
    else:
        recommendation = "NO_TRADE"
        recommendation_cn = "当前无交易优势"

    failed_sources = [key for key, status in (snapshot.get("source_status") or {}).items() if status.get("status") != "ok"]
    public = snapshot.get("public_evidence") or {}
    failed_sources.extend(key for key, source in public.get("sources", {}).items() if source["status"] != "ok")
    missing_domains = [key for key, value in domain_scores.items() if value is None]
    weak_manual_independence = any(
        (evidence.get(key) or {}).get("independent") is False
        for key in ("sentiment", "fundamental", "onchain")
        if manual_provenance(evidence.get(key) or {})
    )
    if coverage < 0.45 or failed_sources or identity_gap:
        confidence = "低"
    elif coverage >= 0.80 and not contradictions and not weak_manual_independence and len(scam["active_flags"]) == 0:
        confidence = "较高"
    else:
        confidence = "中"

    asset = snapshot.get("asset") or {}
    return {
        "schema_version": "1.0",
        "analysis_id": str(uuid.uuid4()),
        "generated_at": now_iso(),
        "snapshot_generated_at": snapshot.get("generated_at"),
        "asset": asset,
        "primary_timeframe": timeframe,
        "recommendation": recommendation,
        "recommendation_cn": recommendation_cn,
        "confidence": confidence,
        "composite_score": round(composite, 2),
        "coverage": round(coverage, 4),
        "coverage_weights": used,
        "public_evidence": public,
        "evidence_notes": evidence_notes,
        "domain_scores": {key: None if value is None else round(value, 2) for key, value in domain_scores.items()},
        "risk_score": round(risk, 2),
        "risk_level": risk_level(risk),
        "identity_gap": identity_gap,
        "pre_move_conditions_score": round(pre_move, 2),
        "pre_move_interpretation": "异动条件聚类，不是拉盘概率",
        "pre_move_reasons": pre_move_reasons,
        "bull_case": tech_bull + deriv_bull,
        "bear_case": tech_bear + deriv_bear,
        "contradictions": contradictions,
        "risk_notes": risk_notes,
        "scam": scam,
        "missing_domains": missing_domains,
        "failed_sources": failed_sources,
        "indicators": indicators,
        "timeframe_indicators": {key: block.get("indicators", {}) for key, block in
                                 (snapshot.get("timeframes") or {}).items()},
        "scenario": None if recommendation == "AVOID" else levels,
        "market": snapshot.get("market") or {},
        "derivatives": snapshot.get("derivatives") or {},
        "orderbook": snapshot.get("orderbook") or {},
        "onchain": snapshot.get("onchain") or {},
        "context": evidence.get("context") or {},
        "position_plan": None if recommendation == "AVOID" or invalid_market else position,
        "manual_evidence": {
            "sentiment": evidence.get("sentiment") or {},
            "fundamental": evidence.get("fundamental") or {},
            "onchain": evidence.get("onchain") or {},
        },
        "limitations": [
            "评分用于保持分析一致性，不是经过验证的收益预测模型",
            "单次盘口快照可能被撤单或诱导",
            "异动前兆分不能解释为拉盘概率",
            "缺失数据降低置信度，不能按中性证据处理",
        ],
    }


def beijing_time(ts):
    if not ts:
        return "未知"
    return datetime.fromtimestamp(ts / 1000, timezone(timedelta(hours=8))).strftime("%m-%d %H:%M:%S")


def chart_notes(analysis):
    frames = analysis["timeframe_indicators"]
    trend_names = {"up": "偏多", "mixed": "混合", "down": "偏空"}
    notes = []
    for name in ("1D", "4H", "1H"):
        frame = frames.get(name)
        if not frame or "error" in frame:
            continue
        trend = trend_names.get(frame.get("trend"), "未知")
        notes.append(f"- {name} {trend}，收盘 {fmt(frame.get('last_close'), 4)}，"
                     f"成交额为此前20根均值的 {fmt(frame.get('quote_volume_ratio20'))} 倍")
    primary = analysis["primary_timeframe"]
    fib = analysis["indicators"].get("fibonacci")
    if fib:
        prices = " / ".join(f"{label} {price:,.4f}" for label, price in fib["levels"].items())
        notes.append(f"- {primary} 近20根区间（北京时间开盘）"
                     f"{beijing_time(fib['start_ts'])} {fib['start_price']:,.4f} → "
                     f"{beijing_time(fib['end_ts'])} {fib['end_price']:,.4f}")
        notes.append(f"- 回撤 {prices}，终点后已收 {fib['bars_after_end']} 根")
    return notes


def public_notes(analysis):
    data = analysis.get("public_evidence")
    if not data:
        return []
    lines = ["", "## 链上资金、基本面与消息", f"- 日数据截至 {data['day_utc']}（UTC）"]
    sources = data["sources"]
    for key, label in (("activity", "每日活跃地址数之和"), ("fees", "美元费用合计")):
        if key in data:
            stat = data[key]
            lines.append(f"- 近7天{label} {stat['last_7d']:,.0f}，较前7天 {stat['change_pct']:+.2f}% "
                         f"[来源]({sources[key]['url']})")
    flow = data.get("flow")
    if flow:
        if flow["kind"] == "exchange":
            status = "（初值）" if flow["provisional"] else ""
            label = f"已标记交易所净流入{status}"
        else:
            label = (f"以太坊 Uniswap v3 单池净买入（{flow['count']} 笔，"
                     f"{flow['start']} 至 {flow['end']}）")
        lines.append(f"- {label} {flow['net_usd']:+,.0f} USD [来源]({sources['flow']['url']})")
    event = analysis["manual_evidence"]["sentiment"]
    reviewed = None
    if "sentiment" in analysis["coverage_weights"]:
        reviewed = event["source"].split("?")[0].rstrip("/")
        lines.append(f"- 已核验消息 {event['as_of']} {event['evidence']} [来源]({event['source']})")
    else:
        lines.append("- 未计入消息方向分")
    pending = [item for item in data["news"] if item["url"].split("?")[0].rstrip("/") != reviewed]
    for item in pending[:3]:
        title = item["title"].replace("[", "［").replace("]", "］")
        lines.append(f"- 待核对原文 {item['published']} [{title}]({item['url']})")
    lines.extend(f"- {note}" for note in analysis["evidence_notes"])
    return lines


def render_report(analysis: dict[str, Any], snapshot: dict[str, Any]) -> str:
    asset = analysis["asset"]
    symbol = asset.get("symbol") or "UNKNOWN"
    quote = asset.get("quote") or ""
    indicators = analysis.get("indicators") or {}
    derivatives = analysis.get("derivatives") or {}
    orderbook = analysis.get("orderbook") or {}
    onchain = analysis.get("onchain") or {}
    scam = analysis["scam"]
    context = analysis.get("context") or {}
    sources = snapshot.get("source_status") or {}
    ok_sources = [f"{key}({value.get('source')})" for key, value in sources.items() if value.get("status") == "ok"]
    failed_sources = analysis.get("failed_sources") or []
    critical = scam.get("critical_flags") or []
    active = scam.get("active_flags") or []
    primary_pool = onchain.get("primary_pool") or {}

    bull = analysis.get("bull_case") or ["暂无可靠多头证据"]
    bear = analysis.get("bear_case") or ["暂无可靠空头证据"]
    contradictions = analysis.get("contradictions") or ["未发现已记录的直接矛盾，但这不代表没有未知风险"]
    missing = analysis.get("missing_domains") or []
    recommendation = analysis["recommendation_cn"]
    scam_intro = ""
    if analysis["recommendation"] == "AVOID" and active:
        scam_intro = "发现能否决交易的诈骗/市场完整性风险，应先停止资金动作。"

    position = analysis.get("position_plan")
    if position:
        position_text = (
            f"按教育性上限 {position['effective_risk_pct']:.2f}% 计算：风险资金约 "
            f"{position['risk_capital']:,.2f}，数量约 {position['units']:,.6f}，名义金额约 "
            f"{position['notional_at_entry']:,.2f}；收益风险比 {fmt(position.get('reward_risk_ratio'))}。"
        )
        if position.get("downgraded"):
            position_text += " 用户输入的风险比例高于本框架上限，已下调。"
    else:
        position_text = "未同时提供账户规模、可接受风险比例、计划入场价和失效价，因此不计算仓位。"

    if critical:
        trigger = "不建立新仓；先停止转账/授权/远控并核验平台与资金去向。"
        invalidation = "只有独立验证平台、正常无附加费提现、排除密钥/远控风险后才可重新评估。"
    elif recommendation.startswith("条件成立"):
        trigger = "等待价格在关键结构位得到确认，并要求成交量与衍生品/链上至少一类独立证据继续同向。"
        invalidation = f"跌破结构支撑 {fmt(indicators.get('support_20'))} 或多空/主动成交证据反转。"
    else:
        trigger = "等待缺失证据补齐、矛盾减少或形成更清晰的结构与收益风险比。"
        invalidation = f"当前观察假设在跌破 {fmt(indicators.get('support_20'))} 或突破 {fmt(indicators.get('resistance_20'))} 后需重新采样。"

    scenario = analysis.get("scenario")
    scenario_text = "待确定结构位和触发条件"
    if scenario and "error" in scenario:
        scenario_text = scenario["error"]
    elif scenario:
        ratio = scenario["reward_risk_ratio"]
        status = "仅观察，低于2R" if ratio < 2 - 1e-10 else "待验证触发条件"
        scenario_text = (f"参考{scenario['side']} {scenario['entry']}，止损 {scenario['stop']}，"
                         f"止盈 {scenario['target']}，毛盈亏比 {ratio:.2f}:1，{status}")
    market = analysis["market"]
    lines = [
        f"# {symbol}/{quote} 交易辅助分析 — {analysis['generated_at']}",
        "",
        "## 一句话结论",
        f"{recommendation}。{scam_intro}",
        f"置信度：{analysis['confidence']} ｜ 综合证据分：{analysis['composite_score']:.1f}/100 ｜ 风险：{analysis['risk_level']}（{analysis['risk_score']:.1f}/100；仅指已观测风险，不代表资产安全）",
        "",
        "## 数据范围",
        f"- 标的/合约/链：{symbol}/{quote}；合约地址 {asset.get('token_address') or '未提供'}；链 {asset.get('network') or '未提供'}",
        f"- 交易场所/池：{asset.get('spot_instrument') or '未知'}；主池 {primary_pool.get('pool_address') or '未提供'}",
        f"- 周期：{analysis.get('primary_timeframe') or '未知'}；快照时间 {analysis.get('snapshot_generated_at') or '未知'}",
        f"- 已成功来源：{'; '.join(ok_sources) if ok_sources else '无'}",
        f"- 覆盖率 {analysis['coverage']:.2%}，缺失域 {', '.join(missing) if missing else '无'}，失败来源 {', '.join(failed_sources) if failed_sources else '无'}",
        *public_notes(analysis),
        "",
        "## 图表与关键价位",
        f"- OKX 现货 {market.get('last_price')} {quote}，北京时间 {beijing_time(market.get('okx_ts'))}",
        *chart_notes(analysis),
        f"- 趋势/结构：{indicators.get('trend', '未知')} / {indicators.get('structure', '未知')}；EMA20 {fmt(indicators.get('ema20'))}，EMA50 {fmt(indicators.get('ema50'))}",
        f"- 动量/成交量/波动：RSI14 {fmt(indicators.get('rsi14'))}；成交额z值 {fmt(indicators.get('volume_z20'))}；ATR {fmt(indicators.get('atr_pct'), suffix='%')}",
        f"- 支撑/阻力：近20期 {fmt(indicators.get('support_20'))} / {fmt(indicators.get('resistance_20'))}",
        f"- 失效条件：{invalidation}",
        "",
        "## 多空博弈与资金流",
        f"- 近24小时同周期现货变化 {fmt(derivatives.get('spot_change_24h_pct'), suffix='%')}，美元计价 OI 变化 {fmt(derivatives.get('oi_change_24periods_pct'), suffix='%')}",
        f"- 资金费率/多空拥挤：资金费率 {fmt((num(derivatives.get('funding_rate')) or 0) * 100 if num(derivatives.get('funding_rate')) is not None else None, 4, '%')}；账户多空比 {fmt(derivatives.get('long_short_account_ratio'))}",
        f"- 主动买卖/盘口：主动买卖比 {fmt(derivatives.get('taker_buy_sell_ratio'))}；20档盘口不平衡 {fmt(orderbook.get('imbalance'))}（挂单可撤销，仅弱证据）",
        f"- 巨鲸追踪：{(analysis.get('manual_evidence') or {}).get('onchain', {}).get('evidence') or '未核验单个巨鲸地址'}",
        f"- 异动前兆：{analysis['pre_move_conditions_score']:.0f}/100；这是{analysis['pre_move_interpretation']}。依据：{'；'.join(analysis['pre_move_reasons']) if analysis['pre_move_reasons'] else '暂无'}",
        "",
        "## 资产质量、山寨币与诈骗风险",
        f"- 流动性：主池储备 {fmt(primary_pool.get('reserve_usd'), 0, ' USD')}；24h成交额 {fmt(primary_pool.get('volume_24h_usd'), 0, ' USD')}；市值 {fmt(primary_pool.get('market_cap_usd'), 0, ' USD')}；FDV {fmt(primary_pool.get('fdv_usd'), 0, ' USD')}",
        f"- 持有人/解锁/权限：{(analysis.get('manual_evidence') or {}).get('fundamental', {}).get('evidence') or '缺少完整持仓集中、解锁和合约权限核验'}",
        f"- 杀猪盘/拉盘出货红旗：{'；'.join(active) if active else '未在输入证据中发现明确红旗，但未核验不等于安全'}",
        "",
        "## 多头、空头与矛盾证据",
        *[f"- 多头：{item}" for item in bull],
        *[f"- 空头/风险：{item}" for item in bear],
        *[f"- 矛盾：{item}" for item in contradictions],
        "",
        "## 条件式计划",
        f"- 只有在……才考虑：{trigger}",
        f"- 失效/退出条件：{invalidation}",
        f"- {scenario_text}",
        f"- 仓位风险：{position_text}",
        "",
        "## 仍需验证",
        *[f"- 补齐 {item} 域的独立、带时间戳证据" for item in missing],
        *(["- 唯一核验链、合约地址和主交易池；低市值标的身份未确认前不进入交易评估"] if analysis.get("identity_gap") else []),
        *(["- 核实平台真实主体、官方域名、正常提现能力；不要支付任何解锁资金的前置费用"] if critical else []),
        "- 重新采样未完成K线、盘口与主动成交，避免把单点噪声当持续信号",
        "",
        "本分析是概率性的研究辅助，不保证收益，也不替代持牌专业意见。",
    ]
    return "\n".join(lines).rstrip() + "\n"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True)
    parser.add_argument("--evidence")
    parser.add_argument("--timeframe")
    parser.add_argument("--levels", type=float, nargs=3, metavar=("ENTRY", "STOP", "TARGET"))
    parser.add_argument("--json-output", required=True)
    parser.add_argument("--report-output", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    snapshot = load_json(args.snapshot, {})
    evidence = load_json(args.evidence, {})
    if args.levels:
        evidence.setdefault("context", {}).update(zip(("entry", "invalidation", "target"), args.levels))
    analysis = analyze(snapshot, evidence, args.timeframe)
    report = render_report(analysis, snapshot)
    json_path = Path(args.json_output).expanduser()
    report_path = Path(args.report_output).expanduser()
    json_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(analysis, ensure_ascii=False, indent=2), encoding="utf-8")
    report_path.write_text(report, encoding="utf-8")
    print(
        json.dumps(
            {
                "analysis_id": analysis["analysis_id"],
                "recommendation": analysis["recommendation"],
                "confidence": analysis["confidence"],
                "risk_score": analysis["risk_score"],
                "json_output": str(json_path),
                "report_output": str(report_path),
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
