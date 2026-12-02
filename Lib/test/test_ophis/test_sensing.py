# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
import sys

from ophis.substrate.sensing import TOOL_ID, Sensor
from test.test_ophis import _pipeline as pipeline
from test.test_ophis.support import OphisTestCase


class SensingTests(OphisTestCase):
    def test_pipeline_is_healthy(self):
        self.assertEqual(pipeline.main(), 144.5)

    def test_sensor_counts_app_calls(self):
        sensor = Sensor(app_root="test_ophis")
        sensor.start()
        try:
            pipeline.main()
        finally:
            sensor.stop()
        self.assertEqual(sensor.calls["total"], 3)  # order 3 fails validate (qty=0)
        self.assertEqual(sensor.calls["validate"], 4)
        self.assertEqual(sensor.calls["main"], 1)

    def test_sensor_records_raises(self):
        sensor = Sensor(app_root="test_ophis")
        sensor.start()
        try:
            try:
                pipeline.total({"qty": 1})  # KeyError: 'price'
            except KeyError:
                pass
        finally:
            sensor.stop()
        self.assertTrue(any("KeyError" in r for r in sensor.raises))

    def test_context_is_narratable_text(self):
        sensor = Sensor(app_root="test_ophis")
        sensor.start()
        try:
            pipeline.main()
        finally:
            sensor.stop()
        text = sensor.context()
        self.assertIn("total", text)
        self.assertIn("Call counts", text)

    def test_sensor_double_start_is_safe(self):
        sensor = Sensor(app_root="test_ophis")
        sensor.start()
        sensor.start()  # should not raise
        try:
            pipeline.main()
        finally:
            sensor.stop()
        # Verify it counted correctly despite double start
        self.assertEqual(sensor.calls["total"], 3)
        self.assertEqual(sensor.calls["validate"], 4)
        self.assertEqual(sensor.calls["main"], 1)

    def test_sensor_stop_is_idempotent(self):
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
        self.assertEqual(sensor2.calls["total"], 3)

    def test_sensor_start_failure_does_not_free_another_registrants_id(self):
        mon = sys.monitoring
        mon.use_tool_id(TOOL_ID, "other")
        try:
            sensor = Sensor(app_root="test_ophis")
            with self.assertRaises(ValueError):
                sensor.start()
            self.assertEqual(mon.get_tool(TOOL_ID), "other")
        finally:
            mon.free_tool_id(TOOL_ID)
