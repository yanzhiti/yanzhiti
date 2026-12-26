# -*- coding: utf-8 -*-
"""差距4回归：可持续探针（效率-智能-可持续协同演进中的绿色维度）。

对应《数智觉醒》"效率-智能-可持续协同演进"的绿色可观测。
"""

import pytest

from yanzhiti.governance.sustainability import (
    CarbonEstimate,
    SustainabilityProbe,
    aggregate,
    record,
)


def test_probe_start_stop_estimates_energy_and_carbon():
    probe = SustainabilityProbe()
    probe.start()
    est = probe.stop(token_estimate=1_000_000)
    # 1M token * 0.0001 kWh/1k = 0.1 kWh；碳 = 0.1 * 0.5 = 0.05 kgCO2e
    assert est.kwh_estimate == pytest.approx(0.1, abs=1e-6)
    assert est.kg_co2e == pytest.approx(0.05, abs=1e-6)
    assert est.token_estimate == 1_000_000


def test_probe_env_override(monkeypatch):
    monkeypatch.setenv("YZT_SUS_GRID_CARBON", "0.9")
    probe = SustainabilityProbe()
    probe.start()
    est = probe.stop(token_estimate=1_000_000)
    assert est.kg_co2e == pytest.approx(0.09, abs=1e-6)
    assert est.grid_carbon_intensity == 0.9


def test_stateless_estimate_helper():
    est = SustainabilityProbe.estimate(500_000, duration_s=2.0)
    assert est.duration_s == pytest.approx(2.0, abs=0.01)
    assert est.kwh_estimate == pytest.approx(0.05, abs=1e-6)


def test_record_and_aggregate_ring_buffer():
    # 清空基线
    record(SustainabilityProbe.estimate(1_000_000, 1.0))
    summary = aggregate()
    assert summary["count"] >= 1
    assert summary["total_kwh"] > 0
    assert summary["total_kg_co2e"] > 0
    assert summary["supported"] is True


def test_carbon_estimate_to_dict():
    est = CarbonEstimate(duration_s=1.0, token_estimate=10, kwh_estimate=0.001)
    d = est.to_dict()
    assert d["duration_s"] == 1.0
    assert d["kwh_estimate"] == 0.001
