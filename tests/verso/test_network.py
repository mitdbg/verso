"""Tests for Verso's movement network endpoint and graph aggregation."""
from pathlib import Path

from fastapi import APIRouter
from fastapi.testclient import TestClient

from scripts.build_demo_data import build_demo
from services.verso import findings as PF
from services.verso.app import create_app
from services.verso.edge import EdgeSettings


def test_network_endpoint_returns_directed_place_flows_and_filters(tmp_path: Path):
    build_demo(tmp_path)
    app = create_app(edge=EdgeSettings(), findings=PF.Settings(tmp_path), provenance_chat=APIRouter())
    with TestClient(app) as client:
        res = client.get("/api/atlas/provenance/network")
        assert res.status_code == 200
        body = res.json()
        assert body["summary"]["records"] >= 6
        assert body["summary"]["nodes"] >= 8
        edge_pairs = {(e["source"], e["target"]): e for e in body["edges"]}
        assert ("aussee", "ccp-munich") in edge_pairs
        assert edge_pairs[("aussee", "ccp-munich")]["weight"] >= 2
        assert ("ccp-munich", "louvre") in edge_pairs

        # Filter to wartime depots only
        depots = client.get("/api/atlas/provenance/network?layer=depot&y0=1943&y1=1946").json()
        assert all(n["id"] in {"aussee", "ccp-munich"} for n in depots["nodes"])
        assert len(depots["edges"]) == 1
        assert depots["edges"][0]["source"] == "aussee"
        assert depots["edges"][0]["target"] == "ccp-munich"
