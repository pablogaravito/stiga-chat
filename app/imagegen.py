"""
imagegen.py — Procedural natural scene generator

Generates side-view nature scenes (sunsets, dawns, nights, overcast days)
instead of top-down maps. Each image looks like a simple landscape painting:
sky with gradient + sun or moon, layered terrain silhouettes in the foreground.

COMPOSITION LAYERS (back to front):
  1. Sky gradient      — smooth colour wash from zenith to horizon
  2. Sun / moon        — a soft glowing circle placed randomly in the sky
  3. Horizon glow      — a warm/cool band just above the terrain line
  4. Terrain layers    — 3-4 Perlin noise ridges, each slightly darker and
                         more detailed than the one behind it (parallax)
  5. Foreground haze   — subtle brightness lift at the very bottom edge

MOOD SYSTEM:
  Each call randomly picks one of five moods. Each mood defines a sky
  palette, terrain palette, sun/moon style, and noise parameters.
  This guarantees visual variety — two images almost never look alike.

PERLIN NOISE USE:
  Each terrain layer is a 1-D Perlin noise signal sampled across the
  image width, producing a smooth ridge silhouette. Higher layers use
  higher frequency noise for more jagged detail (mountains vs hills).
"""

import random
import math
import numpy as np
from PIL import Image, ImageFilter
from vnoise import Noise

IMG_WIDTH  = 800
IMG_HEIGHT = 600

MOODS = {

    "golden_sunset": {
        "sky_top":       ( 20,  10,  60),
        "sky_horizon":   (240, 110,  30),
        "glow":          (255, 180,  50),
        "glow_strength": 0.45,
        "sun_color":     (255, 240, 180),
        "sun_glow":      (255, 160,  60),
        "sun_radius":    38,
        "terrain": [
            (100,  60,  80),
            ( 60,  40,  60),
            ( 35,  25,  45),
            ( 15,  10,  20),
        ],
        "noise_scale": 2.8,
    },

    "blue_dawn": {
        "sky_top":       (  5,  10,  40),
        "sky_horizon":   (120, 180, 220),
        "glow":          (200, 220, 255),
        "glow_strength": 0.35,
        "sun_color":     (255, 240, 200),
        "sun_glow":      (180, 210, 255),
        "sun_radius":    30,
        "terrain": [
            ( 60,  90, 110),
            ( 40,  65,  80),
            ( 25,  45,  58),
            ( 10,  20,  30),
        ],
        "noise_scale": 3.2,
    },

    "overcast_green": {
        "sky_top":       ( 80,  90, 100),
        "sky_horizon":   (160, 170, 160),
        "glow":          (180, 190, 170),
        "glow_strength": 0.15,
        "sun_color":     (220, 220, 210),
        "sun_glow":      (200, 205, 195),
        "sun_radius":    45,
        "terrain": [
            ( 80, 110,  70),
            ( 55,  85,  45),
            ( 35,  65,  28),
            ( 18,  38,  12),
        ],
        "noise_scale": 2.5,
    },

    "starry_night": {
        "sky_top":       (  5,   5,  18),
        "sky_horizon":   ( 15,  20,  50),
        "glow":          ( 40,  30,  80),
        "glow_strength": 0.25,
        "sun_color":     (240, 240, 255),
        "sun_glow":      (120, 130, 200),
        "sun_radius":    22,
        "terrain": [
            ( 20,  30,  45),
            ( 12,  20,  32),
            (  8,  14,  22),
            (  3,   5,  10),
        ],
        "noise_scale": 3.5,
        "stars": True,
    },

    "pink_dusk": {
        "sky_top":       ( 40,  20,  70),
        "sky_horizon":   (240, 160, 160),
        "glow":          (255, 200, 180),
        "glow_strength": 0.40,
        "sun_color":     (255, 230, 200),
        "sun_glow":      (240, 150, 120),
        "sun_radius":    32,
        "terrain": [
            (120,  70,  90),
            ( 80,  45,  65),
            ( 50,  25,  45),
            ( 20,   8,  22),
        ],
        "noise_scale": 2.6,
    },
}


def _lerp(a, b, t):
    return a + t * (b - a)

def _lerp_color(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(max(0, min(255, int(_lerp(c1[i], c2[i], t)))) for i in range(3))

def _smoothstep(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _draw_sky(pixels, mood, rng):
    sky_top     = mood["sky_top"]
    sky_horizon = mood["sky_horizon"]
    glow        = mood["glow"]
    glow_str    = mood["glow_strength"]

    for row in range(IMG_HEIGHT):
        t     = row / (IMG_HEIGHT - 1)
        base  = _lerp_color(sky_top, sky_horizon, t)
        glow_t = _smoothstep((t - (1.0 - glow_str * 1.8)) / (glow_str * 1.2))
        color  = _lerp_color(base, glow, glow_t)
        pixels[row, :] = color


def _draw_sun(pixels, mood, rng):
    radius     = mood["sun_radius"]
    sun_color  = mood["sun_color"]
    glow_color = mood["sun_glow"]
    halo_radius = radius * 3.5

    cx = rng.randint(radius + 60, IMG_WIDTH  - radius - 60)
    cy = rng.randint(radius + 30, int(IMG_HEIGHT * 0.50))

    x0 = max(0, int(cx - halo_radius))
    x1 = min(IMG_WIDTH,  int(cx + halo_radius + 1))
    y0 = max(0, int(cy - halo_radius))
    y1 = min(IMG_HEIGHT, int(cy + halo_radius + 1))

    for row in range(y0, y1):
        for col in range(x0, x1):
            dist = math.sqrt((col - cx) ** 2 + (row - cy) ** 2)
            if dist <= radius:
                edge_t = _smoothstep(1.0 - dist / radius * 0.3)
                pixels[row, col] = _lerp_color(tuple(pixels[row, col]), sun_color, edge_t * 0.95)
            elif dist <= halo_radius:
                t = _smoothstep(1.0 - (dist - radius) / (halo_radius - radius))
                pixels[row, col] = _lerp_color(tuple(pixels[row, col]), glow_color, t * 0.6)


def _draw_stars(pixels, rng):
    for _ in range(rng.randint(180, 280)):
        col = rng.randint(0, IMG_WIDTH  - 1)
        row = rng.randint(0, int(IMG_HEIGHT * 0.65))
        b   = rng.randint(160, 255)
        pixels[row, col] = (b, b, b)
        if rng.random() > 0.70:
            for dc, dr in [(-1,0),(1,0),(0,-1),(0,1)]:
                nr, nc = row + dr, col + dc
                if 0 <= nr < IMG_HEIGHT and 0 <= nc < IMG_WIDTH:
                    b2 = max(0, b - 60)
                    pixels[nr, nc] = (b2, b2, b2)


def _terrain_silhouette(noise, width, scale, octaves, roughness, offset_x, freq_mult):
    heights   = np.zeros(width)
    amplitude = 1.0
    frequency = scale * freq_mult
    max_val   = 0.0

    for _ in range(octaves):
        for col in range(width):
            x = offset_x + col / width * frequency
            heights[col] += noise.noise2(x, 0.0) * amplitude
        max_val   += amplitude
        amplitude *= roughness
        frequency *= 2.0

    return (heights / max_val + 1.0) / 2.0


def _draw_terrain(pixels, mood, noise, rng):
    terrain_colors = mood["terrain"]
    base_scale     = mood["noise_scale"]
    sky_horizon    = mood["sky_horizon"]

    horizon_fracs  = [0.48, 0.56, 0.65, 0.75]
    height_ranges  = [60,   80,   100,  120  ]
    freq_mults     = [0.8,  1.2,  1.8,  2.6  ]
    haze_strengths = [0.30, 0.18, 0.08, 0.0  ]

    for layer_idx in range(4):
        color        = terrain_colors[layer_idx]
        horizon_row  = int(horizon_fracs[layer_idx] * IMG_HEIGHT)
        height_range = height_ranges[layer_idx]
        freq_mult    = freq_mults[layer_idx]
        haze         = haze_strengths[layer_idx]
        offset_x     = rng.uniform(0, 500) + layer_idx * 137.3

        silhouette  = _terrain_silhouette(
            noise, IMG_WIDTH,
            scale=base_scale, octaves=5, roughness=0.55,
            offset_x=offset_x, freq_mult=freq_mult,
        )

        draw_color = _lerp_color(color, sky_horizon, haze)

        for col in range(IMG_WIDTH):
            ridge_row = horizon_row + int((silhouette[col] - 0.5) * height_range)
            ridge_row = max(0, min(IMG_HEIGHT - 1, ridge_row))
            for row in range(ridge_row, IMG_HEIGHT):
                depth_t = (row - ridge_row) / max(1, IMG_HEIGHT - ridge_row)
                shaded  = _lerp_color(draw_color,
                                      tuple(max(0, c - 20) for c in draw_color),
                                      depth_t * 0.4)
                pixels[row, col] = shaded


def generate_landscape(seed=None):
    """
    Generate a procedural nature scene image.
    Returns an 800x600 RGB PIL Image.
    """
    if seed is None:
        seed = random.randint(0, 10_000_000)

    rng   = random.Random(seed)
    noise = Noise(seed)

    mood_name = rng.choice(list(MOODS.keys()))
    mood      = MOODS[mood_name]

    pixels = np.zeros((IMG_HEIGHT, IMG_WIDTH, 3), dtype=np.uint8)

    _draw_sky(pixels, mood, rng)
    if mood.get("stars"):
        _draw_stars(pixels, rng)
    _draw_sun(pixels, mood, rng)
    _draw_terrain(pixels, mood, noise, rng)

    img = Image.fromarray(pixels, mode="RGB")
    img = img.filter(ImageFilter.GaussianBlur(radius=0.8))
    return img
