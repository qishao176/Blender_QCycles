# SPDX-FileCopyrightText: 2026 Blender Authors
# SPDX-License-Identifier: GPL-2.0-or-later
import bpy
from cycles.presets import apply_photon_preset

apply_photon_preset(bpy.context.scene.cycles, 'HIGH_PRECISION_SHARP')
