// SPDX-License-Identifier: GPL-3.0-or-later
use splashsurf_lib::{initialize_thread_pool, nalgebra::Vector3, reconstruct_surface,
                     sph_interpolation::SphInterpolator, Parameters};
use std::{collections::HashMap, slice, sync::Once};
type V = Vector3<f32>;
static START: Once = Once::new();

fn reconstruct(points: &[V], velocity: &[V], density: &[f32], r: f32, step: f32, iso: f32,
               smooth: bool) -> Option<(Vec<u32>, [u32; 4])> {
    if !(0.0001..=100.).contains(&r) || !(0.35..=2.).contains(&step)
        || !(0.05..=2.).contains(&iso) { return None; }
    if points.is_empty() { return Some((vec![0], [0; 4])); }
    let mut lo = points[0];
    let mut hi = lo;
    for p in points {
        lo = lo.inf(p);
        hi = hi.sup(p);
    }
    let cells = (hi - lo) / (r * step) + V::repeat(32.);
    if cells.max() > 100000. || cells.product() > 120_000_000. { return None; }
    START.call_once(|| { let _ = initialize_thread_pool(4); });
    let mut params = Parameters::new_relative(r, 4., step);
    params.iso_surface_threshold = iso;
    let surf = reconstruct_surface::<i64, f32>(points, &params).ok()?;
    let mut vertices = surf.mesh.vertices;
    let triangles = surf.mesh.triangles;
    if vertices.is_empty() { return Some((vec![0], [0; 4])); }
    let (n, f) = (vertices.len(), triangles.len());
    if n > 4_000_000 || f > 8_000_000 { return None; }
    if smooth {
        let mut sums = vec![V::zeros(); n];
        let mut counts = vec![0u32; n];
        for t in &triangles {
            for i in 0..3 {
                sums[t[i]] += vertices[t[(i+1)%3]] + vertices[t[(i+2)%3]];
                counts[t[i]] += 2;
            }
        }
        for i in 0..n {
            if counts[i] > 0 {
                vertices[i] = 0.6 * vertices[i] + 0.4 * sums[i] / counts[i] as f32;
            }
        }
    }
    let interp = SphInterpolator::new_for_points(points, surf.particle_densities.as_ref()?,
                          1000. * (2.*r).powi(3), 4.*r, &vertices);
    let v = interp.interpolate_vector_quantity(velocity, &vertices, true);
    let rho = interp.interpolate_scalar_quantity(density, &vertices, true);
    let mut out = Vec::with_capacity(7*n + 13*f + 1);
    for p in &vertices { out.extend(p.iter().map(|x| x.to_bits())); }
    let mut edges = HashMap::new();
    let mut indices = Vec::with_capacity(f*3);
    for t in &triangles {
        for i in 0..3 {
            let (a,b) = (t[i] as u32, t[(i+1)%3] as u32);
            let next = edges.len() as u32;
            indices.push(*edges.entry((a.min(b),a.max(b))).or_insert_with(|| {
                out.extend([a,b]);
                next
            }));
        }
    }
    out.extend((0..=f as u32).map(|i| 3*i));
    for t in &triangles { out.extend(t.iter().map(|&i| i as u32)); }
    out.extend(indices);
    for p in &v { out.extend(p.iter().map(|x| x.to_bits())); }
    out.extend(rho.iter().map(|x| x.to_bits()));
    Some((out, [n as u32, edges.len() as u32, f as u32, 3*f as u32]))
}

// Pointers are valid only during this in-worker call. No Blender memory crosses the process boundary.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn surface(pos: *const V, vel: *const V, rho: *const f32, n: usize,
    r: f32, step: f32, iso: f32, smooth: u32, save: extern "C" fn(*const u32,usize,*const u32)->bool) -> bool {
    std::panic::catch_unwind(|| {
        let (points,velocity,density) = unsafe {
            (slice::from_raw_parts(pos,n),slice::from_raw_parts(vel,n),slice::from_raw_parts(rho,n))
        };
        match reconstruct(points,velocity,density,r,step,iso,smooth!=0) {
            Some((data, counts)) => save(data.as_ptr(),data.len(),counts.as_ptr()),
            None => false,
        }
    }).unwrap_or(false)
}
