"""Video largo de 11 Records (~3 min): voz clonada + intro + fotos con movimiento + tarjetas animadas
+ avatar con labios sincronizados + subtitulos + musica + ending. Salen dos versiones:
horizontal 1920x1080 (YouTube, Facebook) y vertical 1080x1920 (TikTok, Instagram).

Uso: python scripts/largo.py largos/2026-12-04-giroud.json build/largo
Formato del pedido: ver largos/2026-12-04-giroud.json y REGLAS_LARGO.md.
"""
import json, math, os, subprocess, sys, time, wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generar as g    # noqa: E402
import grafica as G    # noqa: E402

FPS = 30
INTRO_DUR, ENDING_DUR = 4.0, 8.0
RAIZ = g.RAIZ


# ---------- utilidades ----------
def run(cmd):
    subprocess.run(cmd, check=True)


def dur_audio(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True, check=True).stdout.strip())


class LectorVideo:
    """Lee un video cuadro a cuadro ya escalado al tamano pedido."""
    def __init__(self, ruta, w, h, recorte_cuadrado=False):
        self.w, self.h, self.ultimo = w, h, None
        vf = f"fps={FPS}," + ("crop='min(iw,ih)':'min(iw,ih)'," if recorte_cuadrado else "") + f"scale={w}:{h}:flags=lanczos"
        self.p = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", str(ruta), "-an", "-vf", vf,
                                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)

    def siguiente(self):
        n = self.w * self.h * 3
        d = self.p.stdout.read(n) if self.p else b""
        if len(d) == n:
            self.ultimo = Image.frombytes("RGB", (self.w, self.h), d)
        return self.ultimo

    def cerrar(self):
        if self.p:
            self.p.stdout.close(); self.p.wait(); self.p = None


# ---------- 1. voz ----------
def conseguir_voz(pedido, tmp):
    """Usa salidas/voz/<id>/ si ya existe; si no, la genera con el programa de voz."""
    vid = pedido["id"]
    carpeta = RAIZ / "salidas" / "voz" / vid
    if not (carpeta / "completo.mp3").exists():
        voz_pedido = RAIZ / pedido.get("voz", f"voces/{vid}.json")
        run([sys.executable, str(RAIZ / "scripts" / "voz.py"), str(voz_pedido)])
    tiempos = json.loads((carpeta / "tiempos.json").read_text(encoding="utf-8"))
    wav = tmp / "voz.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(carpeta / "completo.mp3"), "-ac", "1", "-ar", "24000",
         "-c:a", "pcm_s16le", str(wav)])
    return wav, tiempos["lineas"]


# ---------- 2. imagenes ----------
def archivo_commons(nombre):
    """Foto exacta de Wikimedia Commons por nombre de archivo (la mas segura: la elige Claude)."""
    nombre = nombre if nombre.lower().startswith("file:") else "File:" + nombre
    c = g.api_json("https://commons.wikimedia.org/w/api.php", {
        "action": "query", "format": "json", "titles": nombre, "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata", "iiurlwidth": 1600})
    for q in c.get("query", {}).get("pages", {}).values():
        ii = (q.get("imageinfo") or [{}])[0]
        url = ii.get("thumburl") or ii.get("url")
        if url:
            return url, g.credito(ii.get("extmetadata", {})), nombre
    return None


def buscar_una(item, usadas):
    """Orden: archivo exacto -> busqueda en Commons (fotos nuevas) -> foto principal de Wikipedia
    (puede repetirse entre escenas: siempre es la persona correcta)."""
    if isinstance(item, dict) and item.get("archivo"):
        hit = archivo_commons(item["archivo"])
        if hit:
            return hit
    ped = g.leer_pedido(item)
    hits = g.buscar_commons(ped["buscar"], ped["debe"], usadas) if ped["buscar"] else []
    if not hits and ped["wiki"]:
        hits = g.foto_principal_wikipedia(ped["wiki"], set())
    return hits[0] if hits else None


def conseguir_imagenes(pedido, tmp):
    """Por escena, la lista de imagenes (Image, credito). Comparte las ya bajadas entre escenas."""
    por_url, creditos, por_escena, usadas = {}, [], [], set()
    for i, esc in enumerate(pedido["escenas"]):
        lista, en_escena = [], set()
        for item in esc.get("imagenes", []):
            try:
                hit = buscar_una(item, usadas)
            except Exception as e:
                print("Busqueda fallo:", item, repr(e)[:120]); hit = None
            if not hit or hit[0] in en_escena:
                print(f"Escena {i + 1}: sin imagen segura para {item}")
                continue
            url = hit[0]
            if url not in por_url:
                img = g.bajar(url, tmp / f"img{len(por_url)}.jpg")
                por_url[url] = (img, hit[1]) if img is not None else None
                if img is not None:
                    creditos.append(hit[1])
                time.sleep(0.6)
            if por_url[url]:
                lista.append(por_url[url]); usadas.add(url); en_escena.add(url)
                print(f"Escena {i + 1}: {hit[2]}")
        por_escena.append(lista)
    validas = [x for x in por_url.values() if x]
    for i, lista in enumerate(por_escena):           # escena sin foto: usa una ya validada
        if not lista and validas:
            por_escena[i] = [validas[i % len(validas)]]
    return por_escena, sorted(set(creditos))


def hoja_imagenes(por_escena, salida):
    miniaturas = []
    for i, lista in enumerate(por_escena):
        for j, (img, _) in enumerate(lista):
            m = img.copy(); m.thumbnail((320, 240))
            c = Image.new("RGB", (320, 270), "#111"); c.paste(m, ((320 - m.width) // 2, 0))
            ImageDraw.Draw(c).text((8, 246), f"escena {i + 1}.{j + 1}", fill="white", font=G.fuente("mont", 20))
            miniaturas.append(c)
    if not miniaturas:
        return
    cols = 5
    filas = math.ceil(len(miniaturas) / cols)
    hoja = Image.new("RGB", (cols * 320, filas * 270), "#000")
    for k, m in enumerate(miniaturas):
        hoja.paste(m, ((k % cols) * 320, (k // cols) * 270))
    hoja.save(salida, quality=85)


# ---------- 3. fondos con movimiento ----------
class Foto:
    """Foto preparada para un formato: horizontal = cubre con zoom lento (Ken Burns);
    vertical = fondo desenfocado + foto completa al centro con zoom suave."""
    def __init__(self, img, w, h, semilla):
        self.w, self.h = w, h
        r = np.random.default_rng(semilla)
        self.dir = r.choice([-1, 1]), r.choice([-1, 1])
        self.zoom_in = bool(r.integers(0, 2))
        ar_img, ar_out = img.width / img.height, w / h
        if (w > h and ar_img >= 1.2) or (h > w and ar_img < 1.1):
            esc = max(w / img.width, h / img.height) * 1.18
            self.modo = "cubrir"
            self.img = img.resize((int(img.width * esc) + 2, int(img.height * esc) + 2), Image.LANCZOS)
        else:
            self.modo = "centro"
            fondo = img.resize((w, max(h, int(img.height * w / img.width))), Image.BILINEAR) if ar_img < ar_out \
                else img.resize((max(w, int(img.width * h / img.height)), h), Image.BILINEAR)
            fx, fy = (fondo.width - w) // 2, (fondo.height - h) // 2
            fondo = fondo.crop((fx, fy, fx + w, fy + h))
            self.fondo = Image.blend(fondo.filter(ImageFilter.GaussianBlur(30)), Image.new("RGB", (w, h), "black"), 0.45)
            caja_w, caja_h = (w * 0.94, h * 0.55) if h > w else (w * 0.9, h * 0.94)
            esc = min(caja_w / img.width, caja_h / img.height)
            self.base_w, self.base_h = img.width * esc, img.height * esc
            self.cy = h * (0.40 if h > w else 0.5)
            self.img = img.resize((int(self.base_w * 1.1), int(self.base_h * 1.1)), Image.LANCZOS)

    def cuadro(self, p):
        """p: 0..1 dentro del tramo de esta foto."""
        p = G.suave(p) * 0.85 + p * 0.15
        if self.modo == "cubrir":
            z = 1 + 0.15 * (p if self.zoom_in else 1 - p)
            ratio = self.w / self.h
            ch = self.img.height / z
            cw = ch * ratio
            if cw > self.img.width / z:
                cw = self.img.width / z
                ch = cw / ratio
            mx, my = self.img.width - cw, self.img.height - ch
            x = mx / 2 + self.dir[0] * mx * 0.4 * (p - 0.5)
            y = my / 2 + self.dir[1] * my * 0.3 * (p - 0.5)
            return self.img.resize((self.w, self.h), Image.BILINEAR, box=(x, y, x + cw, y + ch))
        out = self.fondo.copy()
        z = 1 + 0.08 * (p if self.zoom_in else 1 - p)
        iw, ih = int(self.base_w * z), int(self.base_h * z)
        im = self.img.resize((iw, ih), Image.BILINEAR)
        out.paste(im, ((self.w - iw) // 2, int(self.cy - ih / 2)))
        return out


# ---------- 4. tarjetas animadas ----------
def panel(w, h, alfa=225):
    p = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(p)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=28, fill=(8, 14, 10, alfa), outline=G.DORADO + (255,), width=4)
    return p


def tarjeta(t, dur, datos, W, H):
    """Devuelve una capa RGBA (W x H) con la tarjeta en el segundo t de su tramo (dur)."""
    vert = H > W
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    entra = G.rebote(G.prog(t, 0, 0.45))
    sale = 1 - G.prog(t, dur - 0.35, 0.35)
    al = min(G.prog(t, 0, 0.25), sale)
    if al <= 0:
        return capa
    capa.alpha_composite(Image.new("RGBA", (W, H), (0, 0, 0, int(110 * al))))
    tipo = datos["tipo"]
    pw = int(W * (0.88 if vert else 0.48))
    cx, cy = W / 2, H * (0.40 if vert else 0.44)

    if tipo in ("marcador", "versus"):
        ph = int(pw * 0.42)
        if tipo == "marcador":
            ph = int(pw * (0.47 + 0.05 * len(datos.get("goles", []))))
        p = panel(pw, ph)
        d = ImageDraw.Draw(p)
        f_eq = G.fuente("anton", pw * 0.075)
        f_num = G.fuente("anton", pw * 0.17)
        det = G.texto_img(datos.get("detalle", ""), G.fuente("mont", pw * 0.032, "Bold"), color=G.DORADO_CLARO, sombra=False)
        p.alpha_composite(det, ((pw - det.width) // 2, int(ph * 0.05)))
        y_eq = int(pw * 0.11)
        for k, nombre in enumerate((datos.get("local", datos.get("a")), datos.get("visita", datos.get("b")))):
            ti = G.texto_img(nombre, f_eq, color=G.BLANCO, sombra=False)
            x = int(pw * (0.25 if k == 0 else 0.75) - ti.width / 2)
            p.alpha_composite(ti, (x, y_eq))
        if tipo == "marcador":
            goles = datos.get("goles", [])
            paso = max(0.5, dur - 1.2) / max(1, len(goles))
            rev = datos.get("_rev") or [0.5 + k * paso for k in range(len(goles))]
            vis = sum(1 for r in rev if t >= r)
            if goles:
                gl = sum(1 for x in goles[:vis] if x.get("lado", "L") == "L")
                gv = vis - gl
            else:
                gl, gv = datos["gl"], datos["gv"]
            num = G.texto_img(f"{gl}  -  {gv}", f_num, dorado=True, sombra=True)
            p.alpha_composite(num, ((pw - num.width) // 2, int(pw * 0.19)))
            f_g = G.fuente("mont", pw * 0.034, "ExtraBold")
            y = int(pw * 0.43)
            for k, gtxt in enumerate(goles[:vis]):
                aparece = G.salida(G.prog(t, rev[k], 0.3))
                gi = G.texto_img(f"{gtxt['min']}  {gtxt['jugador']}", f_g,
                                 color=G.BLANCO if gtxt.get("lado", "L") == "L" else (200, 210, 255), sombra=False)
                gi.putalpha(gi.getchannel("A").point(lambda v, a=aparece: int(v * a)))
                p.alpha_composite(gi, ((pw - gi.width) // 2, y + k * int(pw * 0.05)))
        else:
            vs = G.texto_img("VS", G.fuente("anton", pw * 0.12), dorado=True)
            p.alpha_composite(vs, ((pw - vs.width) // 2, int(pw * 0.18)))
        G.pegar_centro(capa, p, cx, cy, al, max(0.01, entra))

    elif tipo == "dato":
        pw2 = int(pw * 0.85)
        ph = int(pw2 * 0.62)
        p = panel(pw2, ph)
        objetivo = int(datos["numero"])
        n = int(round(objetivo * G.salida(G.prog(t, 0.2, 1.0))))
        num = G.texto_img(str(n), G.fuente("anton", pw2 * 0.34), dorado=True, borde=3)
        p.alpha_composite(num, ((pw2 - num.width) // 2, int(ph * 0.04)))
        tx = G.texto_img(datos.get("texto", ""), G.fuente("mont", pw2 * 0.055, "Black"), color=G.BLANCO, sombra=False)
        if tx.width > pw2 - 40:
            tx = tx.resize((pw2 - 40, int(tx.height * (pw2 - 40) / tx.width)), Image.LANCZOS)
        p.alpha_composite(tx, ((pw2 - tx.width) // 2, int(ph * 0.63)))
        if datos.get("sub"):
            sb = G.texto_img(datos["sub"], G.fuente("mont", pw2 * 0.042, "Bold"), color=G.DORADO_CLARO, sombra=False)
            a2 = G.prog(t, 1.1, 0.4)
            sb.putalpha(sb.getchannel("A").point(lambda v: int(v * a2)))
            p.alpha_composite(sb, ((pw2 - sb.width) // 2, int(ph * 0.80)))
        G.pegar_centro(capa, p, cx, cy, al, max(0.01, entra))

    elif tipo in ("tabla", "encuesta"):
        filas = datos.get("filas") or [[o] for o in datos.get("opciones", [])]
        fh = int(pw * 0.11)
        ph = int(pw * 0.17) + fh * len(filas) + int(pw * 0.06)
        p = panel(pw, ph)
        tit = G.texto_img(datos.get("titulo", ""), G.fuente("anton", pw * 0.06), dorado=True, sombra=False)
        if tit.width > pw - 40:
            tit = tit.resize((pw - 40, int(tit.height * (pw - 40) / tit.width)), Image.LANCZOS)
        p.alpha_composite(tit, ((pw - tit.width) // 2, int(pw * 0.03)))
        if datos.get("nota"):
            nt = G.texto_img(datos["nota"], G.fuente("mont", pw * 0.026, "SemiBold"), color=(200, 210, 200), sombra=False)
            p.alpha_composite(nt, ((pw - nt.width) // 2, int(pw * 0.11)))
        maxv = max([f[1] for f in filas if len(f) > 1 and isinstance(f[1], (int, float))] or [1])
        d = ImageDraw.Draw(p)
        f_n = G.fuente("mont", pw * 0.04, "ExtraBold")
        f_v = G.fuente("anton", pw * 0.06)
        for k, fila in enumerate(filas):
            y = int(pw * 0.17) + k * fh
            ap = G.salida(G.prog(t, 0.3 + k * 0.35, 0.6))
            x0, x1 = int(pw * 0.05), int(pw * 0.95)
            if tipo == "encuesta":
                letra = "ABC"[k] if k < 3 else str(k + 1)
                d.rounded_rectangle((x0, y + 6, x0 + int((x1 - x0) * ap), y + fh - 10), radius=18,
                                    fill=(20, 60, 32, 255), outline=G.DORADO + (255,), width=3)
                if ap > 0.3:
                    tx = G.texto_img(f"{letra}.  {fila[0]}", G.fuente("anton", pw * 0.055), color=G.BLANCO, sombra=False)
                    p.alpha_composite(tx, (x0 + 30, y + (fh - tx.height) // 2))
                continue
            largo = (x1 - x0 - int(pw * 0.12)) * (fila[1] / maxv) * ap
            color = G.DORADO if k == 0 else (60, 140, 80)
            d.rounded_rectangle((x0, y + 10, x0 + max(24, int(largo)), y + fh - 12), radius=14, fill=color + (255,))
            nombre = G.texto_img(fila[0] + (f"   {fila[2]}" if len(fila) > 2 else ""), f_n,
                                 color=(10, 10, 10) if k == 0 else G.BLANCO, sombra=False)
            if ap > 0.4:
                p.alpha_composite(nombre, (x0 + 18, y + (fh - nombre.height) // 2))
            val = G.texto_img(str(int(round(fila[1] * ap))), f_v, color=G.BLANCO, sombra=False)
            p.alpha_composite(val, (x1 - val.width, y + (fh - val.height) // 2))
        G.pegar_centro(capa, p, cx, cy, al, max(0.01, entra))

    elif tipo == "titulo":
        tx = G.texto_img(datos.get("texto", ""), G.fuente("anton", W * (0.09 if vert else 0.065)), dorado=True, borde=3)
        G.pegar_centro(capa, tx, cx, cy, al, max(0.01, entra))
        if datos.get("sub"):
            sb = G.texto_img(datos["sub"], G.fuente("mont", W * (0.04 if vert else 0.026), "Bold"), color=G.BLANCO)
            G.pegar_centro(capa, sb, cx, cy + tx.height * 0.8, al * G.prog(t, 0.4, 0.4))
    return capa


# ---------- 5. rotulos, subtitulos y marca de agua ----------
def rotulo_img(texto, W, H):
    vert = H > W
    f = G.fuente("mont", W * (0.036 if vert else 0.021), "Black")
    t = G.texto_img(texto, f, color=G.BLANCO, sombra=False)
    if t.width > W * 0.86:
        t = t.resize((int(W * 0.86), int(t.height * W * 0.86 / t.width)), Image.LANCZOS)
    pw, ph = t.width + 60, t.height + 30
    b = Image.new("RGBA", (pw + 14, ph), (0, 0, 0, 0))
    d = ImageDraw.Draw(b)
    d.rectangle((0, 0, 13, ph), fill=G.DORADO + (255,))
    d.rectangle((14, 0, pw + 13, ph), fill=(5, 10, 6, 225))
    b.alpha_composite(t, (14 + 30, (ph - t.height) // 2))
    return b


def bloques_subtitulos(palabras, max_pal=4, max_dur=2.2):
    """Agrupa palabras con tiempo en bloques cortos para leer de un vistazo."""
    out, actual = [], []
    for p in palabras:
        actual.append(p)
        fin_frase = p[0].endswith((".", "?", "!", ",", ":", ";"))
        if len(actual) >= max_pal or fin_frase or (actual[-1][2] - actual[0][1]) > max_dur:
            out.append(actual); actual = []
    if actual:
        out.append(actual)
    return out


def dibujar_subtitulo(img, bloque, t, W, H):
    vert = H > W
    f = G.fuente("mont", W * (0.062 if vert else 0.036), "Black")
    textos = [p[0].upper() for p in bloque]
    espacio = f.getlength(" ")
    anchos = [f.getlength(x) for x in textos]
    total = sum(anchos) + espacio * (len(textos) - 1)
    escala = min(1.0, W * (0.9 if vert else 0.62) / max(total, 1))
    if escala < 1:
        f = G.fuente("mont", W * (0.062 if vert else 0.036) * escala, "Black")
        anchos = [f.getlength(x) for x in textos]; espacio = f.getlength(" ")
        total = sum(anchos) + espacio * (len(textos) - 1)
    y = H * (0.70 if vert else 0.83)
    capa = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    x = (W - total) / 2
    borde = max(3, int(f.size * 0.09))
    for (pal, ini, fin), txt, a in zip(bloque, textos, anchos):
        activo = ini - 0.05 <= t < fin + 0.1
        color = G.DORADO if activo else G.BLANCO
        d.text((x, y), txt, font=f, fill=color + (255,), stroke_width=borde, stroke_fill=(0, 0, 0, 255), anchor="lm")
        x += a + espacio
    img.alpha_composite(capa)


# ---------- 6. render de un formato ----------
def render_formato(W, H, pedido, por_escena, tiempos, palabras, dur_voz, corte, avatar_video, salida_mp4, audio_final):
    vert = H > W
    o = "v" if vert else "h"
    fotos = []                       # por escena: lista de Foto
    for i, lista in enumerate(por_escena):
        fotos.append([Foto(img, W, H, 100 * i + j) for j, (img, _) in enumerate(lista)])
    escenas = pedido["escenas"]
    rotulos = [rotulo_img(e["rotulo"], W, H) if e.get("rotulo") else None for e in escenas]
    logo_marca = G.logo(int(W * (0.11 if vert else 0.06)))
    fecha = G.texto_img(pedido.get("fecha_corta", ""), G.fuente("anton", W * (0.05 if vert else 0.03)), dorado=True, borde=2) \
        if pedido.get("fecha_corta") else None
    bloques = bloques_subtitulos(palabras)
    tam_av = int(W * (0.30 if vert else 0.15))
    av = LectorVideo(avatar_video, tam_av, tam_av, recorte_cuadrado=True) if avatar_video else None
    masc_av = Image.new("L", (tam_av, tam_av), 0)
    ImageDraw.Draw(masc_av).ellipse((0, 0, tam_av - 1, tam_av - 1), fill=255)
    intro = LectorVideo(RAIZ / "marca" / f"intro_{o}.mp4", W, H)
    ending = LectorVideo(RAIZ / "marca" / f"ending_{o}.mp4", W, H)

    lin_ini = [l["inicio"] for l in tiempos]
    sincronizar_goles(escenas, palabras, lin_ini, dur_voz)
    lin_fin = [l["inicio"] + l["duracion"] for l in tiempos]
    total = dur_voz + INTRO_DUR + ENDING_DUR
    n_cuadros = int(total * FPS)
    tmp = salida_mp4.with_name(salida_mp4.stem + ".tmp.mp4")
    enc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-i", str(audio_final),
                            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                            "-maxrate", "1700k", "-bufsize", "3400k", "-pix_fmt", "yuv420p", "-g", "60",
                            "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(tmp)],
                           stdin=subprocess.PIPE)
    b_idx = 0
    t0 = time.time()
    prueba = {int(float(x) * FPS) for x in os.environ.get("PRUEBA_CUADROS", "").split(",") if x}
    if prueba:
        enc.stdin.close(); enc.wait()
        enc = None
    for k in range(n_cuadros):
        tf = k / FPS
        if prueba and k > max(prueba):
            break
        if prueba and k not in prueba:
            if corte <= tf < corte + INTRO_DUR:
                intro.siguiente()
            elif tf >= dur_voz + INTRO_DUR:
                ending.siguiente()
            elif av is not None:
                av.siguiente()
            continue
        if corte <= tf < corte + INTRO_DUR:
            fr = intro.siguiente() or Image.new("RGB", (W, H))
            if prueba:
                fr.save(salida_mp4.with_name(f"prueba-{o}-{tf:05.1f}.jpg"), quality=85)
            else:
                enc.stdin.write(fr.tobytes())
            continue
        if tf >= dur_voz + INTRO_DUR:
            fr = ending.siguiente() or Image.new("RGB", (W, H))
            if prueba:
                fr.save(salida_mp4.with_name(f"prueba-{o}-{tf:05.1f}.jpg"), quality=85)
            else:
                enc.stdin.write(fr.tobytes())
            continue
        tv = tf if tf < corte else tf - INTRO_DUR          # tiempo dentro de la voz
        # escena actual: la linea que se esta diciendo (las pausas pertenecen a la linea anterior)
        i = max(0, sum(1 for s in lin_ini if s <= tv) - 1)
        i = min(i, len(escenas) - 1)
        e_ini = lin_ini[i]
        e_fin = lin_ini[i + 1] if i + 1 < len(lin_ini) else dur_voz
        e_dur = max(0.5, e_fin - e_ini)
        pe = (tv - e_ini) / e_dur
        lista = fotos[i] or [fotos[0][0]]
        j = min(len(lista) - 1, int(pe * len(lista)))
        tramo = 1 / len(lista)
        img = lista[j].cuadro((pe - j * tramo) / tramo).convert("RGBA")
        # transicion corta entre fotos/escenas (fundido de 0.3 s)
        resto = (j + 1) * tramo * e_dur - (tv - e_ini)
        if resto < 0.3:
            sig = lista[j + 1] if j + 1 < len(lista) else (fotos[i + 1][0] if i + 1 < len(fotos) and fotos[i + 1] else None)
            if sig is not None:
                img = Image.blend(img, sig.cuadro(0).convert("RGBA"), 1 - resto / 0.3)
        # degradado inferior para que se lean los subtitulos
        img.alpha_composite(sombra_inferior(W, H))
        esc = escenas[i]
        tj = esc.get("tarjeta")
        tarjeta_activa = False
        if tj:
            a, b = tj.get("en", [0, 1])
            ti, tfin = e_ini + a * e_dur, e_ini + b * e_dur
            if ti <= tv < tfin:
                img.alpha_composite(tarjeta(tv - ti, tfin - ti, tj, W, H))
                tarjeta_activa = True
        # rotulo en los primeros 4 s de la escena
        if rotulos[i] is not None and not tarjeta_activa:
            ts = tv - e_ini
            p_in = G.salida(G.prog(ts, 0.2, 0.4)); p_out = 1 - G.prog(ts, 4.2, 0.4)
            pa = min(p_in, p_out)
            if pa > 0:
                r = rotulos[i]
                x = int(-r.width + (r.width + W * 0.04) * p_in) if p_out >= 1 else int(W * 0.04)
                y = int(H * (0.12 if vert else 0.115))
                rr = r if pa >= 1 else r.copy()
                if pa < 1:
                    rr.putalpha(rr.getchannel("A").point(lambda v: int(v * pa)))
                img.alpha_composite(rr, (x, y))
        # marca de agua y fecha
        img.alpha_composite(logo_marca, (W - logo_marca.width - int(W * 0.025), int(H * 0.025)))
        if fecha is not None:
            img.alpha_composite(fecha, (int(W * 0.03), int(H * 0.025) + (int(H * 0.0) if not vert else 0)))
        # avatar con labios sincronizados
        if av is not None:
            fr = av.siguiente()
            if fr is not None:
                x = int(W * 0.03) if not vert else (W - tam_av) // 2
                y = int(H - tam_av - H * (0.05 if not vert else 0.06))
                anillo = Image.new("RGBA", (tam_av + 16, tam_av + 16), (0, 0, 0, 0))
                ImageDraw.Draw(anillo).ellipse((0, 0, tam_av + 15, tam_av + 15), fill=G.DORADO + (255,))
                img.alpha_composite(anillo, (x - 8, y - 8))
                img.paste(fr, (x, y), masc_av)
        # subtitulos
        while b_idx < len(bloques) - 1 and bloques[b_idx][-1][2] + 0.15 < tv:
            b_idx += 1
        bl = bloques[b_idx] if bloques else None
        if bl and bl[0][1] - 0.1 <= tv <= bl[-1][2] + 0.25:
            dibujar_subtitulo(img, bl, tv, W, H)
        if prueba:
            img.convert("RGB").save(salida_mp4.with_name(f"prueba-{o}-{tf:05.1f}.jpg"), quality=85)
            continue
        enc.stdin.write(img.convert("RGB").tobytes())
        if k % 600 == 0:
            print(f"  {o}: {tf:.0f}/{total:.0f} s ({time.time() - t0:.0f} s)")
    for x in (av, intro, ending):
        if x:
            x.cerrar()
    if prueba:
        return
    enc.stdin.close()
    if enc.wait() != 0:
        raise SystemExit("ffmpeg fallo al codificar " + salida_mp4.name)
    tmp.replace(salida_mp4)
    print("Video listo:", salida_mp4, f"{salida_mp4.stat().st_size / 1e6:.1f} MB")


def sincronizar_goles(escenas, palabras, lin_ini, dur_voz):
    """Cada gol con "dice": "dos a cero" aparece justo cuando la voz lo dice (sin "dice": al entrar la tarjeta)."""
    norm = [g.normalizar(p[0]) for p in palabras]
    for i, esc in enumerate(escenas):
        tj = esc.get("tarjeta")
        if not tj or tj.get("tipo") != "marcador" or not tj.get("goles"):
            continue
        e_ini = lin_ini[i]
        e_fin = lin_ini[i + 1] if i + 1 < len(lin_ini) else dur_voz
        a, b = tj.get("en", [0, 1])
        t_card = e_ini + a * (e_fin - e_ini)
        rev = []
        for k, gol in enumerate(tj["goles"]):
            r = 0.4 + 0.15 * k
            frase = [g.normalizar(x) for x in g.numeros_a_palabras(gol.get("dice", "")).split()]
            if frase:
                for j in range(len(norm) - len(frase) + 1):
                    if palabras[j][1] >= e_ini - 0.2 and palabras[j][1] < e_fin and norm[j:j + len(frase)] == frase:
                        r = max(0.3, palabras[j][1] - t_card)
                        break
            rev.append(r)
        tj["_rev"] = rev


_SOMBRAS = {}


def sombra_inferior(W, H):
    if (W, H) not in _SOMBRAS:
        y = np.linspace(0, 1, H, dtype=np.float32)
        a = np.clip((y - 0.55) / 0.45, 0, 1) ** 1.5 * 190
        top = np.clip((0.12 - y) / 0.12, 0, 1) * 110
        alfa = np.maximum(a, top).astype(np.uint8)
        capa = np.zeros((H, W, 4), np.uint8)
        capa[..., 3] = alfa[:, None]
        _SOMBRAS[(W, H)] = Image.fromarray(capa, "RGBA")
    return _SOMBRAS[(W, H)]


# ---------- 7. audio final ----------
def audio_final(voz_wav, dur_voz, corte, tmp):
    """voz (con hueco para el intro) + musica de fondo que baja cuando hablas + sonido del intro y ending."""
    total = dur_voz + INTRO_DUR + ENDING_DUR
    voz48 = tmp / "voz_hueco.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voz_wav), "-filter_complex",
         f"[0:a]aresample=48000,asplit=2[a][b];[a]atrim=0:{corte:.3f}[a1];"
         f"[b]atrim={corte:.3f},asetpts=PTS-STARTPTS,adelay={int(INTRO_DUR * 1000)}[b1];"
         f"[a1][b1]concat=n=2:v=0:a=1,apad=whole_dur={total:.3f}[o]",
         "-map", "[o]", "-ac", "1", "-c:a", "pcm_s16le", str(voz48)])
    musica = tmp / "musica.wav"
    g.musica_fondo(total, musica)
    marca = tmp / "marca.wav"
    run(["ffmpeg", "-y", "-loglevel", "error",
         "-i", str(RAIZ / "marca" / "intro_h.mp4"), "-i", str(RAIZ / "marca" / "ending_h.mp4"), "-filter_complex",
         f"[0:a]aresample=48000,adelay={int(corte * 1000)}|{int(corte * 1000)}[i];"
         f"[1:a]aresample=48000,adelay={int((dur_voz + INTRO_DUR) * 1000)}|{int((dur_voz + INTRO_DUR) * 1000)}[e];"
         f"[i][e]amix=inputs=2:normalize=0,apad=whole_dur={total:.3f}[o]",
         "-map", "[o]", "-ac", "2", "-c:a", "pcm_s16le", str(marca)])
    final = tmp / "audio_final.wav"
    fin_m = dur_voz + INTRO_DUR
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voz48), "-i", str(musica), "-i", str(marca), "-filter_complex",
         "[0:a]aformat=channel_layouts=stereo,asplit=2[voz][llave];"
         f"[1:a]aresample=48000,aformat=channel_layouts=stereo,volume=0.30,"
         f"volume='if(between(t,{corte:.2f},{corte + INTRO_DUR:.2f}),0.25,1)':eval=frame,"
         f"afade=t=out:st={fin_m - 0.5:.2f}:d=2.5[m];"
         "[m][llave]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[md];"
         "[voz][md][2:a]amix=inputs=3:normalize=0:duration=longest,alimiter=limit=0.95,"
         f"atrim=0:{total:.3f}[a]",
         "-map", "[a]", "-ar", "48000", "-c:a", "pcm_s16le", str(final)])
    return final


# ---------- 8. miniatura ----------
def miniatura(pedido, por_escena, tmp, salida):
    W, H = 1280, 720
    m = pedido.get("miniatura", {})
    img = None
    if m.get("imagen"):
        try:
            hit = buscar_una(m["imagen"], set())
            img = g.bajar(hit[0], tmp / "mini.jpg") if hit else None
        except Exception:
            img = None
    if img is None:
        img = next((l[0][0] for l in por_escena if l), Image.new("RGB", (W, H), "#063"))
    base = Foto(img, W, H, 1).cuadro(0.5).convert("RGBA")
    grad = np.zeros((H, W, 4), np.uint8)
    x = np.linspace(0, 1, W, dtype=np.float32)
    grad[..., 3] = (np.clip((0.75 - x) / 0.75, 0, 1) * 235).astype(np.uint8)[None, :]
    base.alpha_composite(Image.fromarray(grad, "RGBA"))
    y = 70
    for linea in m.get("lineas", []):
        t = G.texto_img(linea, G.fuente("anton", 120), color=G.BLANCO, borde=5)
        base.alpha_composite(t, (50, y)); y += t.height + 4
    if m.get("linea_dorada"):
        t = G.texto_img(m["linea_dorada"], G.fuente("anton", 130), dorado=True, borde=5)
        base.alpha_composite(t, (50, y))
    lg = G.logo(150)
    base.alpha_composite(lg, (W - 175, 25))
    if pedido.get("fecha_corta"):
        f = G.texto_img(pedido["fecha_corta"], G.fuente("anton", 70), dorado=True, borde=4)
        base.alpha_composite(f, (W - f.width - 30, H - f.height - 25))
    base.convert("RGB").save(salida, quality=92)
    print("Miniatura:", salida)


# ---------- principal ----------
def main():
    pedido_path, carpeta = Path(sys.argv[1]), Path(sys.argv[2])
    pedido = json.loads(pedido_path.read_text(encoding="utf-8"))
    carpeta.mkdir(parents=True, exist_ok=True)
    tmp = carpeta / "tmp"
    tmp.mkdir(exist_ok=True)
    vid = pedido["id"]
    formatos = os.environ.get("FORMATOS", "h,v").split(",")

    voz_wav, tiempos = conseguir_voz(pedido, tmp)
    dur_voz = g.duracion_wav(voz_wav)
    corte = tiempos[1]["inicio"] - 0.15 if len(tiempos) > 1 else dur_voz      # el intro va despues del gancho
    texto = " ".join(l["texto"] for l in tiempos)
    palabras = g.tiempos_palabras(voz_wav, texto, dur_voz)

    por_escena, creditos = conseguir_imagenes(pedido, tmp)
    hoja_imagenes(por_escena, carpeta / f"{vid}-imagenes.jpg")
    miniatura(pedido, por_escena, tmp, carpeta / f"{vid}-miniatura.jpg")

    avatar = None
    if os.environ.get("SIN_AVATAR") != "1":
        avatar = g.avatar_sincronizado(voz_wav, tmp, palabras)
    if avatar is None:
        clips = sorted(p for p in (RAIZ / "avatar").glob("*") if p.suffix.lower() in g.VID_EXT)
        if clips:                               # sin Wav2Lip: el clip en bucle (sin labios sincronizados)
            avatar = tmp / "avatar_bucle.mp4"
            run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", "-1", "-i", str(clips[0]), "-t", f"{dur_voz:.2f}",
                 "-an", "-c:v", "libx264", "-preset", "veryfast", str(avatar)])

    audio = audio_final(voz_wav, dur_voz, corte, tmp)
    for o in formatos:
        W, H = (1920, 1080) if o == "h" else (1080, 1920)
        render_formato(W, H, pedido, por_escena, tiempos, palabras, dur_voz, corte, avatar,
                       carpeta / f"{vid}-{o}.mp4", audio)
    (carpeta / f"{vid}-creditos.json").write_text(json.dumps(creditos, ensure_ascii=False, indent=1), encoding="utf-8")
    print("LISTO", vid)


if __name__ == "__main__":
    main()
