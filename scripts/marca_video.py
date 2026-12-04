"""Intro y ending de 11 Records para los videos largos (seccion de marca).

Genera, horizontal (1920x1080) y vertical (1080x1920):
  marca/intro_h.mp4, marca/intro_v.mp4      4 s: revelacion del logo con destello y sonido
  marca/ending_h.mp4, marca/ending_v.mp4    8 s: suscribete, like, comenta y "manana otra historia"

Se generan una sola vez y se guardan en el repositorio. Para cambiarlos, edita este archivo y vuelve a correrlo:
  python scripts/marca_video.py
"""
import math, subprocess, sys, wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import grafica as G  # noqa: E402

FPS = 30
SR = 48000
MARCA = G.RAIZ / "marca"


# ---------- sonido ----------
def _env(n, ataque, caida):
    t = np.arange(n) / SR
    return np.minimum(1, t / max(ataque, 1e-4)) * np.exp(-t / caida)


def golpe(n_total, en, fuerza=1.0):
    out = np.zeros(n_total, np.float32)
    i = int(en * SR)
    n = min(int(1.6 * SR), n_total - i)
    t = np.arange(n) / SR
    boom = np.sin(2 * np.pi * (38 + 70 * np.exp(-t * 18)) * t) * np.exp(-t * 3.2)
    ruido = np.random.default_rng(1).standard_normal(n) * np.exp(-t * 25) * 0.5
    out[i:i + n] = fuerza * (boom + ruido)
    return out


def whoosh(n_total, ini, dur, fuerza=0.6):
    out = np.zeros(n_total, np.float32)
    i, n = int(ini * SR), int(dur * SR)
    n = min(n, n_total - i)
    r = np.random.default_rng(2).standard_normal(n)
    # ruido filtrado con un pasa-bajos que se abre (sube de tono)
    x = np.linspace(0, 1, n)
    alfa = 0.02 + 0.5 * x ** 2
    y = np.zeros(n)
    acc = 0.0
    for k in range(n):
        acc += alfa[k] * (r[k] - acc)
        y[k] = acc
    out[i:i + n] = fuerza * y * np.sin(np.pi * x) ** 1.5 * 2.5
    return out


def brillo(n_total, ini, dur, fuerza=0.12, notas=(76, 81, 83, 88)):
    out = np.zeros(n_total, np.float32)
    for k, m in enumerate(notas):
        i = int((ini + k * 0.09) * SR)
        n = min(int(dur * SR), n_total - i)
        t = np.arange(n) / SR
        hz = 440 * 2 ** ((m - 69) / 12)
        out[i:i + n] += fuerza * np.sin(2 * np.pi * hz * t) * _env(n, 0.005, dur / 3)
    return out


def acorde(n_total, ini, dur, notas, fuerza=0.08):
    out = np.zeros(n_total, np.float32)
    i = int(ini * SR)
    n = min(int(dur * SR), n_total - i)
    t = np.arange(n) / SR
    env = np.minimum(1, t / 0.4) * np.minimum(1, (dur - t) / 1.2)
    for m in notas:
        hz = 440 * 2 ** ((m - 69) / 12)
        out[i:i + n] += fuerza * env * (np.sin(2 * np.pi * hz * t) + 0.35 * np.sin(4 * np.pi * hz * t))
    return out


def pop(n_total, en, fuerza=0.35):
    out = np.zeros(n_total, np.float32)
    i = int(en * SR)
    n = min(int(0.12 * SR), n_total - i)
    t = np.arange(n) / SR
    out[i:i + n] = fuerza * np.sin(2 * np.pi * (900 - 500 * t / 0.12) * t) * np.exp(-t * 40)
    return out


def guardar_wav(x, ruta):
    x = x / (np.abs(x).max() or 1) * 0.89
    st = np.stack([x, x], 1)
    with wave.open(str(ruta), "w") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((st * 32767).astype(np.int16).tobytes())


# ---------- video ----------
def codificar(frames, w, h, dur, wav, salida):
    tmp = salida.with_name(salida.stem + ".tmp.mp4")
    p = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-i", str(wav),
                          "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                          "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{dur}", "-shortest",
                          "-movflags", "+faststart", str(tmp)], stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(f.convert("RGB").tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise SystemExit(f"ffmpeg fallo en {salida.name}")
    tmp.replace(salida)
    print("Listo:", salida)


def intro_frames(w, h, dur=4.0):
    vert = h > w
    fondo = G.fondo_base(w, h, 0.5, 0.40 if not vert else 0.42)
    part = G.Particulas(w, h, 110 if vert else 90)
    tam = int((560 if vert else 470))
    cx, cy = w / 2, h * (0.40 if vert else 0.39)
    titulo = G.texto_img("11 RECORDS", G.fuente("anton", 150 if vert else 140), dorado=True, borde=3, espaciado=6)
    lema = G.texto_img("FÚTBOL MUNDIAL", G.fuente("mont", 46 if vert else 42, "ExtraBold"), color=G.BLANCO, espaciado=14)
    sub = G.texto_img("UN DÍA COMO HOY", G.fuente("mont", 40 if vert else 34, "SemiBold"), color=G.DORADO_CLARO, espaciado=10)
    y_tit = cy + tam * 0.5 + (150 if vert else 110)
    y_lema = y_tit + titulo.height / 2 + (70 if vert else 55)
    y_sub = y_lema + (75 if vert else 60)
    base_logo = G.logo(tam)
    halo = G.resplandor(tam, G.DORADO, 60)
    for k in range(int(dur * FPS)):
        t = k / FPS
        img = fondo.copy().convert("RGBA")
        part.dibujar(img, t, 0.5 + 0.5 * G.prog(t, 0.5, 1.0))
        # anillo que se expande antes del impacto
        a = G.prog(t, 0.05, 0.6)
        if 0 < a < 1:
            r = tam * (0.15 + 0.5 * G.salida(a))
            capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(capa).ellipse((cx - r, cy - r, cx + r, cy + r), outline=G.DORADO + (int(255 * (1 - a)),), width=8)
            img.alpha_composite(capa.filter(ImageFilter.GaussianBlur(2)))
        # logo
        e = G.rebote(G.prog(t, 0.35, 0.55))
        al = G.prog(t, 0.35, 0.2)
        salida_e = 1 + 0.12 * G.suave(G.prog(t, dur - 0.6, 0.6))
        if al > 0:
            G.pegar_centro(img, halo, cx, cy, al * (0.55 + 0.25 * math.sin(t * 4)), max(0.01, e) * salida_e)
            lg = G.barrido_luz(base_logo, G.prog(t, 1.0, 0.8))
            G.pegar_centro(img, lg, cx, cy, al, max(0.01, 0.4 + 0.6 * e) * salida_e)
        # destello del impacto
        fl = G.prog(t, 0.55, 0.05) * (1 - G.prog(t, 0.6, 0.25))
        if fl > 0:
            img.alpha_composite(Image.new("RGBA", img.size, (255, 248, 225, int(170 * fl))))
        # textos
        pt = G.salida(G.prog(t, 1.15, 0.5))
        G.pegar_centro(img, titulo, cx, y_tit + 40 * (1 - pt), pt)
        pl = G.salida(G.prog(t, 1.6, 0.45))
        G.pegar_centro(img, lema, cx - 60 * (1 - pl), y_lema, pl)
        ps = G.salida(G.prog(t, 1.9, 0.45))
        G.pegar_centro(img, sub, cx + 60 * (1 - ps), y_sub, ps)
        # linea dorada bajo el titulo
        pl2 = G.salida(G.prog(t, 1.4, 0.6))
        if pl2 > 0:
            d = ImageDraw.Draw(img)
            mitad = (titulo.width * 0.55) * pl2
            yy = y_tit + titulo.height / 2 + (22 if vert else 16)
            d.rectangle((cx - mitad, yy, cx + mitad, yy + 4), fill=G.DORADO + (230,))
        # salida a negro
        f = G.prog(t, dur - 0.45, 0.45)
        if f > 0:
            img.alpha_composite(Image.new("RGBA", img.size, (0, 0, 0, int(255 * f))))
        yield img


def intro_audio(dur=4.0):
    n = int(dur * SR)
    x = whoosh(n, 0.0, 0.6, 0.7) + golpe(n, 0.55, 1.0) + brillo(n, 1.0, 1.4, 0.10)
    x += acorde(n, 0.55, dur - 0.55, (45, 52, 57, 64), 0.06)
    x += whoosh(n, 1.15, 0.5, 0.25)
    t = np.arange(n) / SR
    x *= np.minimum(1, (dur - t) / 0.5)
    return x


def boton(texto, f, escala_borde=1.0):
    t = G.texto_img(texto, f, color=G.BLANCO, sombra=False)
    pw, ph = int(t.width + 90), int(t.height + 46)
    b = Image.new("RGBA", (pw + 30, ph + 30), (0, 0, 0, 0))
    s = Image.new("RGBA", b.size, (0, 0, 0, 0))
    ImageDraw.Draw(s).rounded_rectangle((15, 21, 15 + pw, 21 + ph), radius=ph // 2, fill=(0, 0, 0, 160))
    b.alpha_composite(s.filter(ImageFilter.GaussianBlur(7)))
    ImageDraw.Draw(b).rounded_rectangle((15, 15, 15 + pw, 15 + ph), radius=ph // 2, fill=G.ROJO + (255,))
    b.alpha_composite(t, (15 + (pw - t.width) // 2, 15 + (ph - t.height) // 2))
    return b


def ending_frames(w, h, dur=8.0):
    vert = h > w
    fondo = G.fondo_base(w, h, 0.5 if vert else 0.3, 0.45)
    part = G.Particulas(w, h, 100, semilla=11)
    if vert:
        tam, lx, ly = 380, w / 2, h * 0.22
        col_x, ancho = w / 2, w - 140
        y0 = h * 0.42
    else:
        tam, lx, ly = 470, w * 0.27, h * 0.5
        col_x, ancho = w * 0.66, w * 0.56
        y0 = h * 0.22
    halo = G.resplandor(tam, G.DORADO, 50)
    pregunta = G.texto_img("¿TE GUSTÓ ESTA HISTORIA?", G.fuente("mont", 58 if vert else 54, "Black"), color=G.BLANCO)
    if pregunta.width > ancho:
        pregunta = pregunta.resize((int(ancho), int(pregunta.height * ancho / pregunta.width)), Image.LANCZOS)
    sus = boton("SUSCRÍBETE", G.fuente("anton", 96 if vert else 88))
    acciones = G.texto_img("LIKE  ·  COMENTA  ·  COMPARTE", G.fuente("mont", 40 if vert else 38, "ExtraBold"), dorado=True)
    if acciones.width > ancho:
        acciones = acciones.resize((int(ancho), int(acciones.height * ancho / acciones.width)), Image.LANCZOS)
    manana1 = G.texto_img("MAÑANA, OTRA HISTORIA DE", G.fuente("mont", 36 if vert else 34, "SemiBold"), color=(220, 230, 220))
    manana2 = G.texto_img("UN DÍA COMO HOY", G.fuente("anton", 92 if vert else 84), dorado=True, borde=2, espaciado=4)
    redes = G.texto_img("11 RECORDS  ·  YOUTUBE  ·  TIKTOK  ·  INSTAGRAM  ·  FACEBOOK",
                        G.fuente("mont", 26 if vert else 24, "Bold"), color=(170, 190, 175))
    if redes.width > ancho:
        redes = redes.resize((int(ancho), int(redes.height * ancho / redes.width)), Image.LANCZOS)
    paso = 150 if vert else 125
    ys = [y0, y0 + paso * 1.05, y0 + paso * 2.0, y0 + paso * 2.75, y0 + paso * 3.35, y0 + paso * 4.2]
    if vert:
        ys = [y + 40 for y in ys]
    base_logo = G.logo(tam)
    for k in range(int(dur * FPS)):
        t = k / FPS
        img = fondo.copy().convert("RGBA")
        part.dibujar(img, t, 0.8)
        al = G.salida(G.prog(t, 0.0, 0.5))
        flota = 8 * math.sin(t * 1.8)
        G.pegar_centro(img, halo, lx, ly + flota, al * (0.5 + 0.2 * math.sin(t * 3)))
        G.pegar_centro(img, G.barrido_luz(base_logo, (t % 3.0) / 1.2), lx, ly + flota, al)
        items = [pregunta, sus, acciones, manana1, manana2, redes]
        inicios = [0.25, 0.55, 0.85, 1.25, 1.4, 1.8]
        for it, y, ini in zip(items, ys, inicios):
            p = G.salida(G.prog(t, ini, 0.45))
            esc = 1.0
            if it is sus:
                p = G.rebote(G.prog(t, ini, 0.5))
                esc = max(0.01, p) * (1 + 0.05 * math.sin(max(0, t - 1.2) * 5.5))
                G.pegar_centro(img, it, col_x, y, min(1, G.prog(t, ini, 0.2)), esc)
                continue
            G.pegar_centro(img, it, col_x + (0 if vert else 70 * (1 - p)), y + (40 * (1 - p) if vert else 0), p)
        f = G.prog(t, dur - 0.5, 0.5)
        if f > 0:
            img.alpha_composite(Image.new("RGBA", img.size, (0, 0, 0, int(255 * f))))
        yield img


def ending_audio(dur=8.0):
    n = int(dur * SR)
    x = whoosh(n, 0.0, 0.5, 0.35) + acorde(n, 0.0, dur, (45, 52, 57, 60, 64), 0.07)
    x += pop(n, 0.6, 0.45) + brillo(n, 1.3, 1.2, 0.07, (81, 84, 88))
    x += golpe(n, 0.55, 0.35)
    return x


def main():
    MARCA.mkdir(exist_ok=True)
    tmp = MARCA / "tmp"
    tmp.mkdir(exist_ok=True)
    guardar_wav(intro_audio(), tmp / "intro.wav")
    guardar_wav(ending_audio(), tmp / "ending.wav")
    pedidos = sys.argv[1:] or ["intro_h", "intro_v", "ending_h", "ending_v"]
    for nombre in pedidos:
        tipo, o = nombre.split("_")
        w, h = (1920, 1080) if o == "h" else (1080, 1920)
        if tipo == "intro":
            codificar(intro_frames(w, h), w, h, 4.0, tmp / "intro.wav", MARCA / f"{nombre}.mp4")
        else:
            codificar(ending_frames(w, h), w, h, 8.0, tmp / "ending.wav", MARCA / f"{nombre}.mp4")
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()


if __name__ == "__main__":
    main()
