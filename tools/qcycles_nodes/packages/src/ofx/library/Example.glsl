// SPDX-License-Identifier: GPL-3.0-or-later
// A small, auditable Shadertoy preset. iChannel0 carries premultiplied RGBA.
uniform float qxAmount;
uniform float qxGain;
void mainImage(out vec4 color, in vec2 point) {
    vec2 uv = point / iResolution.xy;
    vec4 src = texture2D(iChannel0, uv);
    vec3 graded = vec3(src.b * qxGain + 0.125 * src.a, src.r * 0.75, src.g);
    color = vec4(mix(src.rgb, graded, qxAmount), src.a);
}
