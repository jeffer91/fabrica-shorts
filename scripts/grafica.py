"""Piezas graficas de 11 Records (negro, dorado y verde): fondos, texto dorado, logo, particulas.
Las usan el intro, el ending y las tarjetas de los videos largos."""
import math
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent.parent
FUENTES = RAIZ / "fuentes"
DORADO = (234, 194, 75)
DORADO_CLARO = (255, 242, 172)
DORADO_OSCURO = (150, 104, 22)
VERDE = (22, 160, 70)
VERDE_OSCURO = (6, 40, 20)
BLANCO = (255, 255, 255)
ROJO = (225, 30, 40)


def fuente(nombre="anton", tam=80, peso="Bold"):
    return _fuente(nombre, int(tam), peso)


@lru_cache(maxsize=64)
def _fuente(nombre, tam, peso):
    rutas = {"anton": "Anton-Regular.ttf", "bebas": "BebasNeue-Regular.ttf", "mont": "Montserrat.ttf"}
    try:
        f = ImageFont.truetype(str(FUENTES / rutas[nombre]), tam)
        if nombre == "mont":
            f.set_variation_by_name(peso)
        return f
    except Exception:
        return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", tam)


# ---------- curvas de animacion ----------
def lim(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def prog(t, ini, dur):
    return lim((t - ini) / dur) if dur > 0 else float(t >= ini)


def suave(x):
    x = lim(x)
    return x * x * (3 - 2 * x)


def salida(x):          # ease-out cubic
    x = lim(x)
    return 1 - (1 - x) ** 3


def rebote(x):          # ease-out back
    x = lim(x)
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


# ---------- fondos ----------
@lru_cache(maxsize=8)
def fondo_base(w, h, cx=0.5, cy=0.42):
    """Negro con un resplandor verde en el centro y viñeta."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((x - w * cx) / (w * 0.55)) ** 2 + ((y - h * cy) / (h * 0.55)) ** 2)
    g = np.clip(1 - d, 0, 1) ** 1.8
    img = np.zeros((h, w, 3), np.float32)
    img += np.array(VERDE_OSCURO, np.float32) * g[..., None] * 1.6
    img += np.array((40, 30, 5), np.float32) * (np.clip(1 - d * 1.6, 0, 1) ** 2)[..., None]
    # lineas diagonales muy suaves (textura de estadio)
    lineas = (np.sin((x + y) / 18.0) > 0.92).astype(np.float32) * 6 * g
    img += lineas[..., None]
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


class Particulas:
    """Chispas doradas que suben y titilan."""
    def __init__(self, w, h, n=90, semilla=7):
        r = np.random.default_rng(semilla)
        self.w, self.h = w, h
        self.x = r.uniform(0, w, n)
        self.y0 = r.uniform(0, h, n)
        self.v = r.uniform(20, 70, n)
        self.tam = r.uniform(1.5, 4.5, n)
        self.fase = r.uniform(0, 6.28, n)

    def dibujar(self, img, t, fuerza=1.0):
        capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(capa)
        for x, y0, v, s, f in zip(self.x, self.y0, self.v, self.tam, self.fase):
            y = (y0 - v * t) % self.h
            a = int(255 * fuerza * (0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 3 + f))))
            d.ellipse((x - s, y - s, x + s, y + s), fill=DORADO_CLARO + (a,))
        capa = capa.filter(ImageFilter.GaussianBlur(1.2))
        img.alpha_composite(capa) if img.mode == "RGBA" else img.paste(capa, (0, 0), capa)


# ---------- texto ----------
def degradado_dorado(w, h):
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    top, mid, bot = (np.array(c, np.float32) for c in (DORADO_CLARO, DORADO, DORADO_OSCURO))
    col = np.where(y < 0.5, top + (mid - top) * (y / 0.5), mid + (bot - mid) * ((y - 0.5) / 0.5))
    arr = np.broadcast_to(col.reshape(h, 1, 3), (h, w, 3))
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def texto_img(texto, f, color=BLANCO, dorado=False, sombra=True, borde=0, espaciado=0):
    """Devuelve una imagen RGBA recortada con el texto (dorado con degradado si se pide)."""
    if espaciado:
        anchos = [f.getbbox(c)[2] - f.getbbox(c)[0] if c != " " else f.size // 3 for c in texto]
        ancho = sum(anchos) + espaciado * (len(texto) - 1)
    else:
        bb = f.getbbox(texto)
        ancho = bb[2] - bb[0]
    asc, desc = f.getmetrics()
    pad = max(12, borde * 2 + 8)
    W, H = int(ancho + pad * 2 + 4), int(asc + desc + pad * 2)
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    if espaciado:
        x = pad
        for c, a in zip(texto, anchos):
            d.text((x - f.getbbox(c)[0] if c != " " else x, pad), c, font=f, fill=255)
            x += a + espaciado
    else:
        d.text((pad - f.getbbox(texto)[0], pad), texto, font=f, fill=255)
    relleno = degradado_dorado(W, H) if dorado else Image.new("RGB", (W, H), color)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if sombra:
        s = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        s.putalpha(mask.filter(ImageFilter.GaussianBlur(6)).point(lambda v: int(v * 0.85)))
        out.alpha_composite(s, (3, 5))
    if borde:
        b = mask.filter(ImageFilter.MaxFilter(borde * 2 + 1))
        capa = Image.new("RGBA", (W, H), (0, 0, 0, 255))
        capa.putalpha(b)
        out.alpha_composite(capa)
    capa = relleno.convert("RGBA")
    capa.putalpha(mask)
    out.alpha_composite(capa)
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def pegar_centro(base, img, cx, cy, alfa=1.0, escala=1.0):
    if img is None or alfa <= 0.003:
        return
    if escala != 1.0:
        img = img.resize((max(1, int(img.width * escala)), max(1, int(img.height * escala))), Image.LANCZOS)
    if alfa < 1:
        img = img.copy()
        img.putalpha(img.getchannel("A").point(lambda v: int(v * alfa)))
    base.alpha_composite(img, (int(cx - img.width / 2), int(cy - img.height / 2)))


def envolver(texto, f, ancho_max):
    lineas, actual = [], ""
    for p in texto.split():
        prueba = (actual + " " + p).strip()
        if f.getlength(prueba) <= ancho_max or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = p
    if actual:
        lineas.append(actual)
    return lineas


# ---------- logo ----------
@lru_cache(maxsize=4)
def logo(tam):
    p = RAIZ / "marca" / "logo.png"
    im = Image.open(p).convert("RGBA")
    return im.resize((tam, tam), Image.LANCZOS)


@lru_cache(maxsize=4)
def resplandor(tam, color=DORADO, radio=40):
    g = Image.new("RGBA", (tam * 2, tam * 2), (0, 0, 0, 0))
    d = ImageDraw.Draw(g)
    d.ellipse((tam // 2, tam // 2, tam * 3 // 2, tam * 3 // 2), fill=color + (200,))
    return g.filter(ImageFilter.GaussianBlur(radio))


def barrido_luz(img, progreso, ancho=0.18):
    """Banda de luz diagonal que cruza la imagen (solo sobre sus pixeles visibles)."""
    if not 0 < progreso < 1:
        return img
    w, h = img.size
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    pos = (x / w + y / h * 0.5) / 1.5
    c = progreso * (1 + 2 * ancho) - ancho
    banda = np.clip(1 - np.abs(pos - c) / ancho, 0, 1) ** 2
    a = np.asarray(img.getchannel("A"), np.float32) / 255
    luz = Image.fromarray((banda * a * 200).astype(np.uint8), "L")
    blanco = Image.new("RGBA", (w, h), (255, 250, 220, 0))
    blanco.putalpha(luz)
    out = img.copy()
    out.alpha_composite(blanco)
    return out
