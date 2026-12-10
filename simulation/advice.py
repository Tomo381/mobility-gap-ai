import json
import os
import urllib.request

from .geometry import haversine_m, route_distance_m


def _fallback_advice(metrics, area_name, config):
    top = metrics.get("top_beneficiaries", [])[:3]
    priority = [item["mesh_code"] for item in top if item.get("mesh_code")]
    priority_text = "、".join(priority) if priority else "なし"
    buffer_m = int(float(config.get("route_buffer_m", 400)))
    route_count = int(metrics.get("route_count", 1) or 1)
    routing_source = metrics.get("routing_source", "fallback")
    route_label = f"{route_count}系統の提案ルート" if route_count > 1 else "提案ルート"
    summary = (
        f"{area_name}の{route_label}は、ルートから{buffer_m}m以内に"
        f"高齢者{metrics['covered_elderly']:,}人（{metrics['covered_meshes']:,}メッシュ）をカバーし、"
        f"地域全体のMGSを{metrics['mgs_reduction']:,.1f}（{metrics['mgs_reduction_pct']:.1f}%）削減する試算です。"
    )
    recommendations = [
        f"最優先で改善効果が大きいメッシュは {priority_text} です。ここを最初の乗降ポイントに設定してください。",
        f"想定乗客は1日あたり約{metrics['estimated_passengers']:.1f}人、必要車両は{metrics['vehicles_required']}台です。",
        f"総延長{metrics['route_distance_km']:.1f}km、延べ所要{metrics['route_duration_min']:.0f}分（{route_count}系統）のため、"
        f"1便あたりの運用時間内に収まるかを実車走行で確認してください。"
    ]
    if routing_source == "osrm":
        caveats = [
            "実道路ネットワーク（OSRM）に基づく走行距離・時間を用いていますが、山間部の急坂や冬季規制・予約待機の遅延は現場確認が必要です。",
            "乗車率は高齢者人口からの仮定値です。実際の需要調査や予約データで置き換えてください。"
        ]
    else:
        caveats = [
            "実道路API未接続のため迂回係数を掛けた概算距離です。実路面の道路・坂道・渋滞を反映すると所要時間が変動する場合があります。",
            "乗車率は高齢者人口からの仮定値です。実際の需要調査や予約データで置き換えてください。"
        ]
    if metrics.get("shopping_relieved_meshes", 0) > 0:
        recommendations.append(
            f"買い物アクセス改善が見込まれるメッシュが{metrics['shopping_relieved_meshes']}件あります。"
            "スーパーとの送迎を組み合わせると効果が高まります。"
        )
    if metrics.get("medical_relieved_meshes", 0) > 0:
        recommendations.append(
            f"通院アクセス改善が見込まれるメッシュが{metrics['medical_relieved_meshes']}件あります。"
            "午前診療の時間帯に合わせたダイヤ設定を検討してください。"
        )
    return {
        "source": "fallback",
        "summary": summary,
        "recommendations": recommendations,
        "caveats": caveats,
        "priority_meshes": priority
    }


def _build_payload(metrics, area_name, config):
    return {
        "area": area_name,
        "assumptions": {
            "route_buffer_m": config.get("route_buffer_m", 400),
            "vehicle_capacity": config.get("vehicle_capacity", 15),
            "speed_kmh": config.get("speed_kmh", 25.0),
            "demand_frequency_penalty": config.get("demand_frequency_penalty", 1.1),
            "daily_ride_rate": config.get("assumed_daily_ride_rate", 0.04)
        },
        "metrics": {key: value for key, value in metrics.items() if key != "covered_mesh_codes"},
        "priority_meshes": metrics.get("top_beneficiaries", [])[:5]
    }


def _call_llm(payload, config):
    api_key = os.environ.get("LLM_API_KEY")
    base_url = os.environ.get("LLM_BASE_URL") or config.get("llm_base_url")
    if not api_key or not base_url:
        return None
    url = base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": os.environ.get("LLM_MODEL") or config.get("llm_model", "gpt-4o-mini"),
        "temperature": 0.3,
        "messages": [
            {
                "role": "system",
                "content": "あなたは地域交通政策の専門家です。与えられた数値のみに基づき、日本語で簡潔な提言をJSONで返してください。キーは summary, recommendations, caveats, priority_meshes です。"
            },
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False)
            }
        ]
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        },
        method="POST"
    )
    timeout = float(config.get("llm_timeout_seconds", 20))
    with urllib.request.urlopen(request, timeout=timeout) as response:
        result = json.loads(response.read().decode("utf-8"))
    text = result["choices"][0]["message"]["content"].strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:].strip()
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        return None
    return parsed


def generate_advice(metrics, area_name, config):
    fallback = _fallback_advice(metrics, area_name, config)
    try:
        result = _call_llm(_build_payload(metrics, area_name, config), config)
    except Exception:
        result = None
    if not result:
        return fallback
    return {
        "source": "llm",
        "summary": str(result.get("summary") or fallback["summary"]),
        "recommendations": [str(item) for item in result.get("recommendations", [])[:6]],
        "caveats": [str(item) for item in result.get("caveats", [])[:4]],
        "priority_meshes": [str(item) for item in result.get("priority_meshes", [])[:5]] or fallback["priority_meshes"]
    }


def route_overview(coords):
    return {
        "points": len(coords),
        "distance_km": round(route_distance_m(coords) / 1000.0, 2),
        "span_m": round(haversine_m(coords[0][0], coords[0][1], coords[-1][0], coords[-1][1])) if len(coords) >= 2 else 0
    }
