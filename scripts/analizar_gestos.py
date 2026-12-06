"""Analiza tus clips de gestos cuadro por cuadro con MediaPipe (478 puntos de la cara + 52 expresiones).

Para cada clip mide:
  - si la boca esta cerrada, abierta o moviendose (hablando),
  - si la cara esta presente, de frente y quieta,
  - tus facciones: cejas, ojos, sonrisa, ceño, cabeza ladeada o asintiendo,
y elige los tramos utiles (boca tranquila) ordenados por lo bien que muestran el gesto.

Uso:
  python scripts/analizar_gestos.py --modelo face_landmarker.task --salida informe.json clip1.mp4 [clip2.mp4 ...]
  (el nombre del archivo sin extension es el gesto: neutral, asentir, sorpresa...)

Corre en su propio entorno (pip install mediapipe opencv-python-headless numpy pillow) para no
tocar las librerias de la voz. Devuelve JSON: {gesto: {...}}.
"""
import argparse, json, math, sys
from pathlib import Path

import cv2
import numpy as np

VERSION = 2
FPS_ANALISIS = 25                 # se analiza el clip ya normalizado (25 fps, cuadrado)
MIN_TRAMO = 1.2                   # segundos minimos de un tramo util
MARGEN = 3                        # cuadros que se quitan alrededor de cada momento hablando

# puntos de MediaPipe Face Mesh
LABIO_SUP, LABIO_INF = 13, 14           # borde interno de los labios (centro)
COMISURA_I, COMISURA_D = 78, 308
FRENTE, MENTON = 10, 152
NARIZ = 1                          # punta de la nariz


def suavizar(x, k=5):
    if len(x) < k:
        return x
    ker = np.ones(k) / k
    return np.convolve(np.pad(x, k // 2, mode="edge"), ker, mode="valid")


def angulos(matriz):
    """Giro de cabeza (grados) desde la matriz de transformacion facial."""
    R = np.array(matriz)[:3, :3]
    sy = math.hypot(R[0, 0], R[1, 0])
    pitch = math.degrees(math.atan2(R[2, 1], R[2, 2]))
    yaw = math.degrees(math.atan2(-R[2, 0], sy))
    roll = math.degrees(math.atan2(R[1, 0], R[0, 0]))
    return pitch, yaw, roll


def medir(clip, landmarker):
    """Metricas por cuadro. Devuelve dict de arrays y fps."""
    import mediapipe as mp
    cap = cv2.VideoCapture(str(clip))
    fps = cap.get(cv2.CAP_PROP_FPS) or FPS_ANALISIS
    filas, k = [], 0
    while True:
        ok, fr = cap.read()
        if not ok:
            break
        img = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(fr, cv2.COLOR_BGR2RGB))
        res = landmarker.detect_for_video(img, int(k * 1000 / fps))
        k += 1
        if not res.face_landmarks:
            filas.append(None)
            continue
        lm = res.face_landmarks[0]
        p = lambda i: np.array([lm[i].x, lm[i].y])
        alto = np.linalg.norm(p(FRENTE) - p(MENTON)) or 1e-6
        bs = {c.category_name: c.score for c in res.face_blendshapes[0]} if res.face_blendshapes else {}
        pitch, yaw, roll = angulos(res.facial_transformation_matrixes[0]) if res.facial_transformation_matrixes else (0, 0, 0)
        cx = float(np.mean([l.x for l in lm])); cy = float(np.mean([l.y for l in lm]))
        hh, ww = fr.shape[:2]
        xs = [l.x * ww for l in lm]; ys = [l.y * hh for l in lm]
        alto_px = max(ys) - min(ys)       # como la deteccion de Wav2Lip: algo mas de frente y 15 px bajo el menton
        caja = [max(0, int(min(xs))), max(0, int(min(ys) - 0.1 * alto_px)), min(ww, int(max(xs))), min(hh, int(max(ys)) + 15)]
        # caja2: centrada en la punta de la nariz; Wav2Lip redibuja la mitad de abajo, asi la boca queda en su sitio
        ny, my = lm[NARIZ].y * hh, lm[MENTON].y * hh
        d = max(1.0, my - ny)
        caja2 = [max(0, int(min(xs))), max(0, int(ny - 1.1 * d)), min(ww, int(max(xs))), min(hh, int(ny + 1.1 * d))]
        filas.append({
            "boca": float(np.linalg.norm(p(LABIO_SUP) - p(LABIO_INF)) / alto),          # apertura de labios
            "ancho_boca": float(np.linalg.norm(p(COMISURA_I) - p(COMISURA_D)) / alto),
            "mandibula": bs.get("jawOpen", 0.0),
            "cejas_arriba": bs.get("browInnerUp", 0.0) + 0.5 * (bs.get("browOuterUpLeft", 0.0) + bs.get("browOuterUpRight", 0.0)),
            "cejas_asim": abs(bs.get("browOuterUpLeft", 0.0) - bs.get("browOuterUpRight", 0.0)),
            "ceno": 0.5 * (bs.get("browDownLeft", 0.0) + bs.get("browDownRight", 0.0)),
            "ojos_abiertos": 0.5 * (bs.get("eyeWideLeft", 0.0) + bs.get("eyeWideRight", 0.0)),
            "sonrisa": 0.5 * (bs.get("mouthSmileLeft", 0.0) + bs.get("mouthSmileRight", 0.0)),
            "parpadeo": 0.5 * (bs.get("eyeBlinkLeft", 0.0) + bs.get("eyeBlinkRight", 0.0)),
            "pitch": pitch, "yaw": yaw, "roll": roll, "cx": cx, "cy": cy, "alto": float(alto), "caja": caja, "caja2": caja2,
        })
    cap.release()
    n = len(filas)
    claves = ["boca", "ancho_boca", "mandibula", "cejas_arriba", "cejas_asim", "ceno", "ojos_abiertos", "sonrisa",
              "parpadeo", "pitch", "yaw", "roll", "cx", "cy", "alto"]
    m = {c: np.full(n, np.nan) for c in claves}
    for i, f in enumerate(filas):
        if f:
            for c in claves:
                m[c][i] = f[c]
    m["cara"] = np.array([f is not None for f in filas])
    # caja de la cara por cuadro (x1, y1, x2, y2) para Wav2Lip; donde no hay cara, la del cuadro mas cercano
    for clave in ("caja", "caja2"):
        m["cajas" if clave == "caja" else "cajas2"] = rellenar_cajas([f[clave] if f else None for f in filas])
    return m, fps


def rellenar_cajas(cajas):
    con = [i for i, c in enumerate(cajas) if c]
    if con:
        for i in range(len(cajas)):
            if cajas[i] is None:
                cajas[i] = cajas[min(con, key=lambda j: abs(j - i))]
    return cajas if con else []


def tramos(mascara, fps, minimo=MIN_TRAMO):
    """Tramos continuos [a, b) donde la mascara es verdadera y duran al menos `minimo` segundos."""
    out, a = [], None
    for i, v in enumerate(list(mascara) + [False]):
        if v and a is None:
            a = i
        elif not v and a is not None:
            if (i - a) / fps >= minimo:
                out.append([a, i])
            a = None
    return out


def puntaje_gesto(g, m, a, b):
    """Que tan bien muestra el tramo [a,b) el gesto pedido (0-1 aprox)."""
    s = lambda c: float(np.nanmean(m[c][a:b])) if b > a else 0.0
    mov = lambda c: float(np.nanstd(m[c][a:b])) if b - a > 2 else 0.0
    if g == "sorpresa":
        v = 0.7 * s("cejas_arriba") + 0.6 * s("ojos_abiertos")
    elif g in ("sonrisa", "emocion"):
        v = 1.2 * s("sonrisa") + (0.3 * s("cejas_arriba") if g == "emocion" else 0)
    elif g == "serio":
        v = 1.0 * s("ceno") + 0.3 * (1 - s("sonrisa")) * 0.5
    elif g == "pregunta":
        v = 0.6 * s("cejas_asim") + 0.6 * s("cejas_arriba") + abs(s("roll")) / 25
    elif g == "asentir":
        v = mov("pitch") / 6                        # cabeza que sube y baja
    else:                                           # neutral, senalar: cara tranquila de frente
        v = 0.6 - 0.5 * (s("sonrisa") + s("ceno") + s("cejas_arriba")) / 3
    frente = max(0.0, 1 - abs(s("yaw")) / 35)
    return round(max(0.0, min(1.5, v)) * (0.5 + 0.5 * frente), 3)


def analizar(clip, nombre, landmarker):
    gesto = nombre.split("__")[0]          # "neutral__1733..." es una toma extra de "neutral"
    m, fps = medir(clip, landmarker)
    n = len(m["cara"])
    if n == 0:
        return {"version": VERSION, "gesto": nombre, "total_s": 0, "util_s": 0, "tramos": [], "estado": "ilegible",
                "consejo": "No se pudo leer el video. Vuelve a grabar este gesto."}
    cara = m["cara"]
    boca = np.nan_to_num(m["boca"], nan=1.0)
    mand = np.nan_to_num(m["mandibula"], nan=1.0)
    # base de tu boca cerrada: los cuadros mas cerrados del clip (cada cara es distinta)
    base = float(np.nanpercentile(m["boca"], 10)) if cara.any() else 0.0
    # sonreir separa un poco los labios: con sonrisa se tolera algo mas de apertura
    tolera = 0.022 + 0.03 * np.nan_to_num(m["sonrisa"], nan=0)
    abierta = (boca - base > tolera) | (mand > 0.14)
    vel = np.abs(np.diff(suavizar(boca, 3), prepend=boca[0])) * fps     # cuanto cambia la boca por segundo
    moviendo = suavizar(vel, 7) > 0.15
    hablando = abierta | moviendo
    # quita unos cuadros alrededor de cada momento hablando (la boca se abre antes de que se note)
    h2 = hablando.copy()
    for i in np.flatnonzero(hablando):
        h2[max(0, i - MARGEN):i + MARGEN + 1] = True
    yaw = np.nan_to_num(m["yaw"], nan=90)
    de_frente = np.abs(yaw) < 28
    # cara dentro del cuadro y sin saltar de golpe
    cx, cy = np.nan_to_num(m["cx"], nan=0.5), np.nan_to_num(m["cy"], nan=0.5)
    dentro = (cx > 0.18) & (cx < 0.82) & (cy > 0.15) & (cy < 0.85)
    util = cara & ~h2 & de_frente & dentro
    trs = tramos(util, fps)
    if sum(b - a for a, b in trs) / fps < 3:
        trs = tramos(util, fps, 0.6)            # pocos tramos largos: se aceptan pausas cortas entre palabras
    lista = sorted(([a, b, puntaje_gesto(gesto, m, a, b)] for a, b in trs), key=lambda t: -t[2])
    total_s = n / fps
    util_s = sum(b - a for a, b, _ in lista) / fps
    respaldo = False
    if not lista and cara.any():
        # hablaste todo el clip: los 3 pedazos de 1.6 s con la boca mas quieta (Wav2Lip pinta la boca encima)
        w = min(n, int(1.6 * fps))
        costo = np.convolve((boca - base) + mand + 0.05 * suavizar(vel, 7) + 5 * (~cara | ~de_frente),
                            np.ones(w) / w, mode="valid")
        usados = np.zeros(n, bool)
        for a in np.argsort(costo):
            a = int(a)
            if usados[a:a + w].any():
                continue
            lista.append([a, a + w, puntaje_gesto(gesto, m, a, a + w)])
            usados[max(0, a - w // 2):a + w + w // 2] = True
            if len(lista) == 3:
                break
        respaldo = True
    if util_s >= 4:
        estado, consejo = "bien", "Listo para usar."
    elif util_s >= MIN_TRAMO * 1.5:
        estado, consejo = "aceptable", "Sirve, pero tiene poco tiempo con la boca tranquila. Si puedes, regrábalo sin hablar."
    else:
        estado = "regrabar"
        consejo = "Casi todo el clip tiene la boca moviéndose. Regrábalo con la boca cerrada y relajada."
    if cara.mean() < 0.8:
        consejo += " La cara no se detecta en parte del clip: ponte dentro del óvalo y con luz de frente."
    elif (~de_frente & cara).mean() > 0.3:
        consejo += " Giras mucho la cabeza: mira más a la cámara."
    expr = {c: round(float(np.nanmean(m[c])), 3) for c in ("sonrisa", "cejas_arriba", "ceno", "ojos_abiertos", "cejas_asim")}
    return {
        "version": VERSION, "gesto": nombre, "fps": fps, "cuadros": n,
        "total_s": round(total_s, 2), "util_s": round(util_s, 2),
        "hablando_s": round(float(hablando.mean()) * total_s, 2),
        "sin_cara_s": round(float((~cara).mean()) * total_s, 2),
        "estado": estado, "consejo": consejo,
        "tramos": lista, "respaldo": respaldo,
        "facciones": expr,
        "cajas": m["cajas"],
        "cajas2": m["cajas2"],
        "mov_cabeza": {"asentir": round(float(np.nanstd(m["pitch"])), 2), "ladear": round(float(np.nanstd(m["roll"])), 2)},
        "serie": {  # para la hoja del informe (1 valor cada 2 cuadros)
            "boca": [round(float(x), 4) for x in (boca - base)[::2]],
            "util": [int(x) for x in util[::2]],
        },
    }


def hoja(informe, clips, salida):
    """Hoja visual: por cada gesto, 4 cuadros del mejor tramo y una barra (verde = útil, rojo = hablando)."""
    from PIL import Image, ImageDraw, ImageFont
    try:
        f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 22)
        fp = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 17)
    except OSError:
        f = fp = ImageFont.load_default()
    T, filas = 180, list(informe.items())
    W = 40 + 4 * (T + 10) + 420
    img = Image.new("RGB", (W, 30 + len(filas) * (T + 70)), "#0b1026")
    d = ImageDraw.Draw(img)
    colores = {"bien": "#22c55e", "aceptable": "#facc15", "regrabar": "#ef4444", "ilegible": "#ef4444"}
    for r, (g, inf) in enumerate(filas):
        y = 20 + r * (T + 70)
        cap = cv2.VideoCapture(str(clips[g]))
        tr = inf["tramos"][0] if inf["tramos"] else [0, inf.get("cuadros", 1), 0]
        for j in range(4):
            idx = int(tr[0] + (tr[1] - tr[0] - 1) * j / 3)
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, fr = cap.read()
            if ok:
                th = Image.fromarray(cv2.cvtColor(fr, cv2.COLOR_BGR2RGB)).resize((T, T))
                img.paste(th, (20 + j * (T + 10), y))
        cap.release()
        x0 = 30 + 4 * (T + 10)
        d.text((x0, y), g.upper(), font=f, fill="#ffffff")
        d.text((x0 + 200, y + 2), inf["estado"].upper(), font=f, fill=colores.get(inf["estado"], "#fff"))
        d.text((x0, y + 34), f"Útil: {inf['util_s']} de {inf['total_s']} s", font=fp, fill="#eef1ff")
        d.text((x0, y + 58), f"Hablando: {inf.get('hablando_s', 0)} s", font=fp, fill="#9aa3d0")
        d.text((x0, y + 82), f"Mejor tramo: {tr[0] / inf.get('fps', 25):.1f}-{tr[1] / inf.get('fps', 25):.1f} s"
               + ("  (respaldo)" if inf.get("respaldo") else ""), font=fp, fill="#9aa3d0")
        fc = inf.get("facciones", {})
        d.text((x0, y + 106), f"sonrisa {fc.get('sonrisa', 0):.2f}  cejas {fc.get('cejas_arriba', 0):.2f}  ceño {fc.get('ceno', 0):.2f}",
               font=fp, fill="#9aa3d0")
        # barra de tiempo
        u = inf.get("serie", {}).get("util", [])
        bw = 4 * (T + 10) - 10
        for k, v in enumerate(u):
            xa = 20 + int(bw * k / max(1, len(u)))
            xb = 20 + int(bw * (k + 1) / max(1, len(u)))
            d.rectangle((xa, y + T + 8, max(xa, xb - 1), y + T + 26), fill="#22c55e" if v else "#ef4444")
        d.text((20, y + T + 30), "verde = boca tranquila (se usa)   rojo = hablando / fuera de cuadro", font=fp, fill="#9aa3d0")
    img.save(salida, quality=88)


def crear_landmarker(modelo):
    from mediapipe.tasks.python import BaseOptions, vision
    op = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(modelo)),
                                      running_mode=vision.RunningMode.VIDEO, num_faces=1,
                                      output_face_blendshapes=True, output_facial_transformation_matrixes=True)
    return vision.FaceLandmarker.create_from_options(op)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("clips", nargs="+")
    ap.add_argument("--modelo", required=True)
    ap.add_argument("--salida", required=True)
    ap.add_argument("--hoja")
    ap.add_argument("--nombres", help="nombres de gesto separados por coma, en el orden de los clips")
    a = ap.parse_args()
    nombres = a.nombres.split(",") if a.nombres else [Path(c).stem for c in a.clips]
    informe, clips = {}, {}
    for clip, g in zip(a.clips, nombres):
        with crear_landmarker(a.modelo) as lmk:          # uno por clip: los tiempos empiezan en 0
            try:
                informe[g] = analizar(Path(clip), g, lmk)
            except Exception as e:
                informe[g] = {"version": VERSION, "gesto": g, "estado": "ilegible", "tramos": [], "error": repr(e)[:300],
                              "total_s": 0, "util_s": 0, "consejo": "No se pudo analizar este clip."}
        clips[g] = clip
        i = informe[g]
        print(f"{g:9s} {i['estado']:9s} útil {i['util_s']:5.1f} de {i['total_s']:5.1f} s  tramos {[(t[0], t[1], t[2]) for t in i['tramos']][:4]}",
              file=sys.stderr)
    Path(a.salida).write_text(json.dumps(informe, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.hoja:
        hoja(informe, clips, a.hoja)


if __name__ == "__main__":
    main()
