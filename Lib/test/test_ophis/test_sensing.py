import sys

import pytest

from ophis.substrate.sensing import TOOL_ID, Sensor
from test.test_ophis import _pipeline as pipeline


def test_pipeline_is_healthy():
    assert pipeline.main() == 144.5


def test_sensor_counts_app_calls():
    sensor = Sensor(app_root="test_ophis")
    sensor.start()
    try:
        pipeline.main()
    finally:
        sensor.stop()
    assert sensor.calls["total"] == 3  # order 3 fails validate (qty=0)
    assert sensor.calls["validate"] == 4
    assert sensor.calls["main"] == 1


def test_sensor_records_raises():
    sensor = Sensor(app_root="test_ophis")
    sensor.start()
    try:
        try:
            pipeline.total({"qty": 1})  # KeyError: 'price'
        except KeyError:
            pass
    finally:
        sensor.stop()
    assert any("KeyError" in r for r in sensor.raises)


def test_context_is_narratable_text():
    sensor = Sensor(app_root="test_ophis")
    sensor.start()
    try:
        pipeline.main()
    finally:
        sensor.stop()
    text = sensor.context()
    assert "total" in text and "Call counts" in text


def test_sensor_double_start_is_safe():
    sensor = Sensor(app_root="test_ophis")
    sensor.start()
    sensor.start()  # should not raise
    try:
        pipeline.main()
    finally:
        sensor.stop()
    # Verify it counted correctly despite double start
    assert sensor.calls["total"] == 3
    assert sensor.calls["validate"] == 4
    assert sensor.calls["main"] == 1


def test_sensor_stop_is_idempotent():
    sensor = Sensor(app_root="test_ophis")
    sensor.start()
    sensor.stop()
    sensor.stop()  # should not raise

    # Verify a fresh sensor can start after the previous one stopped twice
    sensor2 = Sensor(app_root="test_ophis")
    sensor2.start()
    try:
        pipeline.main()
    finally:
        sensor2.stop()
    assert sensor2.calls["total"] == 3


def test_sensor_start_failure_does_not_free_another_registrants_id():
    mon = sys.monitoring
    mon.use_tool_id(TOOL_ID, "other")
    try:
        sensor = Sensor(app_root="test_ophis")
        with pytest.raises(ValueError):
            sensor.start()
        assert mon.get_tool(TOOL_ID) == "other"
    finally:
        mon.free_tool_id(TOOL_ID)
