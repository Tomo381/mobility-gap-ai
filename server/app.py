import json
import os
from typing import Any, Optional

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from simulation.advice import generate_advice
from simulation.candidates import auto_anchors, build_candidates, filter_features_by_bbox, load_mesh_features, load_pois, snap_anchor
from simulation.impact import evaluate_route
from simulation.optimizer import propose_route

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_PATH = os.path.join(BASE_DIR, "config", "demand_sim.json")
AREAS_PATH = os.path.join(DATA_DIR, "demand_sim_areas.json")

with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
    CONFIG = json.load(handle)
with open(AREAS_PATH, "r", encoding="utf-8") as handle:
    AREAS = json.load(handle)

MESH_FEATURES = load_mesh_features(DATA_DIR)
POI_CACHE = {}

app = FastAPI(title="Mobility Gap AI Demand Simulator")


class PointInput(BaseModel):
    lat: float
    lon: float
    name: Optional[str] = None
    kind: Optional[str] = None


class ProposeRequest(BaseModel):
    area: str
    anchors: list[PointInput] = Field(default_factory=list)
    constraints: dict[str, Any] = Field(default_factory=dict)


class EvaluateRequest(BaseModel):
    area: str
    route: list[PointInput]
    constraints: dict[str, Any] = Field(default_factory=dict)


def get_area(area_id):
    for area in AREAS.get("areas", []):
        if area["id"] == area_id:
            return area
    raise HTTPException(status_code=404, detail=f"未知の地域です: {area_id}")


def merged_config(constraints):
    result = dict(CONFIG)
    result.update(constraints or {})
    return result


def area_features(area):
    return filter_features_by_bbox(MESH_FEATURES, area["bbox"])


def area_pois(area):
    if area["id"] not in POI_CACHE:
        POI_CACHE[area["id"]] = load_pois(DATA_DIR, area["bbox"])
    return POI_CACHE[area["id"]]


@app.get("/api/health")
def health():
    return {"status": "ok", "mesh_count": len(MESH_FEATURES)}


@app.get("/api/areas")
def areas():
    return AREAS.get("areas", [])


@app.get("/api/config")
def config():
    return CONFIG


@app.post("/api/propose-route")
def api_propose_route(request: ProposeRequest):
    area = get_area(request.area)
    config_values = merged_config(request.constraints)
    features = area_features(area)
    candidates = build_candidates(features, config_values)
    pois = area_pois(area)
    anchors = [snap_anchor(point.model_dump(), pois, config_values) for point in request.anchors]
    if not anchors:
        anchors = auto_anchors(candidates, pois, config_values)
    proposal = propose_route(candidates, anchors, config_values)
    if proposal is None:
        raise HTTPException(status_code=400, detail="ルートを提案できませんでした。拠点を指定してください。")
    metrics = evaluate_route(features, proposal["coords"], config_values)
    advice = generate_advice(metrics, area["name"], config_values)
    return {
        "area": area,
        "candidates": candidates,
        "anchors": anchors,
        "proposal": proposal,
        "metrics": metrics,
        "advice": advice
    }


@app.post("/api/evaluate-route")
def api_evaluate_route(request: EvaluateRequest):
    area = get_area(request.area)
    config_values = merged_config(request.constraints)
    coords = [[point.lat, point.lon] for point in request.route]
    if not coords:
        raise HTTPException(status_code=400, detail="ルート座標が空です。")
    metrics = evaluate_route(area_features(area), coords, config_values)
    advice = generate_advice(metrics, area["name"], config_values)
    return {
        "area": area,
        "route": coords,
        "metrics": metrics,
        "advice": advice
    }


app.mount("/data", StaticFiles(directory=DATA_DIR), name="data")
app.mount("/", StaticFiles(directory=BASE_DIR, html=True), name="dashboard")
