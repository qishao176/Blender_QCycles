# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: Apache-2.0
"""IPR photon advice using the add-on's production formatter. Run in background Blender."""
from types import SimpleNamespace
import unittest

import bpy
from cycles.ui import _photon_hint_values, _photon_map_cost, _photon_memory_advice, _photon_vram
from unittest.mock import patch


class PhotonAdviceTest(unittest.TestCase):
    def setUp(self):
        self.cycles = SimpleNamespace(
            preview_samples=257, photon_caustics_separate_sampling=True,
            photon_caustics_sampling_budget='SHARED', photon_caustics_samples=32,
            use_photon_adaptive_radius=True, photon_reconstruction_method='ELLIPSE_COVERAGE',
        )
        self.scene = SimpleNamespace(cycles=self.cycles, unit_settings=SimpleNamespace(system='NONE'))

    def advice(self, *, maps=8, sampled=120, isolated=10, volume=0, has_volumes=False,
               completed=65, limit=257, cv=0.0, all_stored=2048, max_emission=4194304, memory_limit=None):
        # Two replicas probe the same eight rounds. Each attempts 1024 paths;
        # the all-round totals also include maps without a coverage probe.
        probe = (maps, 2 * maps * 1024, 2 * maps * 100, sampled, isolated, 0,
                 .05, 2., 0, 0, 0, 0, volume, 2 * maps, completed,
                 1024, 1024, 4, limit, has_volumes, cv, max_emission,
                 completed * 2 * 1024, all_stored)
        return _photon_hint_values(self.scene, probe, str, memory_limit)

    def test_shared_budget_and_replicas(self):
        values = self.advice()
        self.assertEqual(values["Emission rounds / budget"], "65 / 65")
        self.assertEqual(values["IPR sample budget"], "Shared viewport samples")
        self.assertEqual(values["Surface deposits / round"], "100")
        self.assertEqual(values["Probed rounds / device maps"], "8 / 16")
        self.assertEqual(values["Stored / attempted (all devices)"], "2,048 / 133,120 (1.5%)")
        self.assertEqual(values["Rounds / samples (5% count RSE)"], "Deposit counts stable at current budget")
        self.assertNotIn("Suggested photons / round", values)

    def test_volume_deposits_do_not_imply_under_sampling(self):
        values = self.advice(volume=1600, has_volumes=True, sampled=0, isolated=0)
        self.assertEqual(values["Volume deposits / round"], "100")
        self.assertEqual(values["Coverage evidence"], "Deposit counts only")
        self.assertNotIn("Suggested photons / round", values)
        values = self.advice(isolated=100, has_volumes=True)
        self.assertEqual(values["Probe status"], "Sparse surface coverage")
        self.assertEqual(values["Suggested photons / round"], "2,500")

    def test_count_trial_tracks_isolation(self):
        # Same scene, 1024 attempts per map and 120 tested deposits.
        self.assertEqual(self.advice(isolated=80)["Suggested photons / round"], "1,200")
        self.assertEqual(self.advice(isolated=100)["Suggested photons / round"], "2,500")
        self.assertNotIn("Suggested photons / round", self.advice(isolated=70))

    def test_count_trial_is_bounded(self):
        self.assertEqual(self.advice(isolated=120)["Suggested photons / round"], "3,000")
        limited = self.advice(isolated=120, max_emission=1600)
        self.assertEqual(limited["Suggested photons / round"], "1,600")
        self.assertEqual(self.advice(isolated=120, memory_limit=1500)["Suggested photons / round"], "1,500")
        self.assertEqual(self.advice(isolated=120, memory_limit=1024)["Suggested photons / round"],
                         "At suggested memory limit")

    def test_map_cost_and_hash_boundary(self):
        scene = bpy.data.scenes.new('Test photon memory')
        self.addCleanup(bpy.data.scenes.remove, scene)
        c = scene.cycles
        c.photon_caustics_count = 0x1fffffff
        c.use_photon_query_index = True
        c.use_photon_guiding = c.use_photon_area_guiding = c.use_photon_adaptive_radius = False
        slot, cost = _photon_map_cost(c, False, False)
        self.assertEqual(slot, 72)
        self.assertEqual(cost(65537) - cost(65536), slot + 131072 * 8)
        vram = 12 << 30
        _, size, limit = _photon_memory_advice(scene, vram)
        self.assertEqual(size, cost(0x1fffffff))
        self.assertLessEqual(cost(limit), vram // 4)
        self.assertGreater(cost(limit + 1), vram // 4)
        self.assertEqual(c.photon_caustics_count, 0x1fffffff)
        self.assertGreater(_photon_memory_advice(scene, 2 * vram)[2], limit)
        c.use_photon_guiding = c.use_photon_adaptive_radius = True
        c.photon_reconstruction_method = 'ELLIPSE_COVERAGE'
        c.photon_reconstruction_pilot_scale = 2
        c.photon_reconstruction_filter = 'PATH_NORMAL'
        c.use_photon_beam_continuity = True
        slot, _, reduced = _photon_memory_advice(scene, vram)
        self.assertEqual(slot, 72 + 16 + 16 + 8 + 48 + 12 * (c.max_bounces + 1 + c.transparent_max_bounces))
        self.assertLess(reduced, limit)
        scene.view_layers[0].cycles.use_pass_caustics = True
        self.assertLess(_photon_memory_advice(scene, vram)[2], reduced)

    def test_smallest_active_gpu_only(self):
        devices = [SimpleNamespace(id=i, type=t, use=enabled, meets_driver_requirement=True)
                   for i, t, enabled in [(12, 'OPTIX', True), (8, 'OPTIX', True),
                                         (4, 'OPTIX', False), (0, 'CPU', True)]]
        prefs = SimpleNamespace(compute_device_type='OPTIX', get_devices_for_type=lambda _: devices)
        ctx = SimpleNamespace(scene=self.scene, preferences=SimpleNamespace(
            addons={'cycles': SimpleNamespace(preferences=prefs)}))
        self.cycles.device = 'GPU'
        with patch('cycles.ui._photon_device_memory', side_effect=lambda _, n: n << 30):
            self.assertEqual(_photon_vram(ctx), 8 << 30)
            self.cycles.device = 'CPU'
            self.assertIsNone(_photon_vram(ctx))

    def test_independent_and_unlimited(self):
        self.cycles.preview_samples = 0
        self.cycles.photon_caustics_sampling_budget = 'INDEPENDENT'
        values = self.advice(completed=8, limit=32, cv=.25)
        self.assertEqual(values["IPR sample budget"], "Independent photon samples")
        self.assertEqual(values["Emission rounds / budget"], "8 / 8")
        self.assertEqual(values["Rounds / samples (5% count RSE)"], "25 / 100")
        self.cycles.photon_caustics_separate_sampling = False
        values = self.advice(limit=1 << 24)
        self.assertEqual(values["Emission rounds / budget"], "65 / ∞")
        self.assertNotIn("Rounds / samples (5% count RSE)", values)

    def test_insufficient_observations(self):
        for values in (self.advice(maps=2), self.advice(cv=-1.0), self.advice(completed=32)):
            self.assertNotIn("Rounds / samples (5% count RSE)", values)
        self.assertNotIn("Deposit count variation", self.advice(cv=-1.0))
        self.assertNotIn("Suggested photons / round", self.advice(sampled=40, isolated=40))


if __name__ == "__main__":
    unittest.main(argv=[__file__])
