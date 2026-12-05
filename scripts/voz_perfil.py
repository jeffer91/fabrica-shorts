"""Mide como hablas: velocidad, pausas, cuanto sube y baja tu tono, y tu energia.

Se usa de dos formas:
  - Tu perfil: mide tus tomas del estudio (voz/) y lo guarda en aprendizaje/perfil_voz.json.
      python scripts/voz_perfil.py            (recalcula si cambiaron tus tomas)
  - Comparar: generar.py mide cada voz generada con la misma regla y la ajusta para que se parezca a ti.

Las medidas (iguales para tu voz y para la generada, asi la comparacion es justa):
  palabras_seg  palabras por segundo hablando (sin contar las pausas)
  pausa_mediana duracion tipica de tus pausas (s), y pausas_min cuantas haces por minuto
  rango_st      cuanto varia tu tono, en semitonos (voz plana = numero bajo)
  f0_hz         tono medio de tu voz
  dinamica_db   cuanto varia tu volumen mientras hablas
"""
import hashlib, json, re, subprocess, sys, tempfile
from pathlib import Path

import numpy as np

RAIZ = Path(__file__).resolve().parent.parent
PERFIL = RAIZ / "aprendizaje" / "perfil_voz.json"
VERSION = 1
SR = 16000

# Lo que leiste en cada toma del estudio (mismo texto que pagina/index.html)
TEXTOS = {
    "narracion": "Hola, bienvenidos a once récords. Hoy les traigo la noticia más comentada del fútbol mundial. El Real Madrid ganó tres a uno en el Santiago Bernabéu, con doblete de Mbappé y un gol de Vinícius. Mientras tanto, en México, el América sigue líder del torneo, y en Inglaterra Haaland volvió a marcar con el Manchester City. Son datos verificados, sin rodeos, y te los cuento en menos de un minuto.",
    "emocion": "¡Increíble! ¡Nadie lo esperaba! Un golazo de media cancha en el último minuto, y el estadio entero se vino abajo. ¡Esto es historia pura del fútbol!",
    "pregunta": "¿Y ahora qué va a pasar? ¿Será el mejor fichaje de la temporada? ¿Tú qué opinas? Te leo en los comentarios.",
    "cierre": "Y eso es todo por hoy. Si te gustó, sígueme para más noticias de fútbol todos los días. ¡Nos vemos mañana en once récords!",
}


def contar_palabras(texto):
    return len(re.findall(r"[\wÁÉÍÓÚÜÑáéíóúüñ]+", texto or ""))


def cargar(ruta):
    """Audio mono a 16 kHz (cualquier formato que lea ffmpeg)."""
    with tempfile.NamedTemporaryFile(suffix=".wav") as t:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-fflags", "+discardcorrupt", "-i", str(ruta),
                        "-ac", "1", "-ar", str(SR), "-af", "highpass=f=70", "-c:a", "pcm_s16le", t.name], check=True)
        import wave
        with wave.open(t.name) as w:
            x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    return x


def medir(ruta, palabras=None):
    """Medidas de un audio. `palabras`: cuantas palabras se dicen (para la velocidad)."""
    x = cargar(ruta)
    if len(x) < SR:
        return None
    hop = int(SR * 0.01)
    n = len(x) // hop
    rms = np.array([np.sqrt(np.mean(x[i * hop:(i + 2) * hop] ** 2) + 1e-10) for i in range(n)])
    db = 20 * np.log10(rms)
    voz = db > max(db.max() - 32, np.percentile(db, 15) + 6)       # hablando (umbral relativo a cada grabacion)
    idx = np.flatnonzero(voz)
    if len(idx) < 50:
        return None
    voz = voz[idx[0]:idx[-1] + 1]                                    # sin el silencio del inicio y del final
    # pausas: silencios de 0.15 s o mas entre palabras
    pausas, k = [], 0
    while k < len(voz):
        if not voz[k]:
            j = k
            while j < len(voz) and not voz[j]:
                j += 1
            if (j - k) * 0.01 >= 0.15:
                pausas.append((j - k) * 0.01)
            k = j
        else:
            k += 1
    total = len(voz) * 0.01
    hablado = total - sum(pausas)
    # tono: pyin solo en los tramos con voz
    import librosa
    f0, sonoro, _ = librosa.pyin(x[idx[0] * hop:(idx[-1] + 1) * hop], fmin=65, fmax=420, sr=SR,
                                 frame_length=1024, hop_length=320)
    f0 = f0[sonoro & ~np.isnan(f0)]
    rango = float(np.std(12 * np.log2(f0 / np.median(f0)))) if len(f0) > 20 else None
    m = {
        "duracion_s": round(total, 2),
        "hablado_s": round(hablado, 2),
        "pausa_mediana": round(float(np.median(pausas)), 3) if pausas else 0.0,
        "pausas_min": round(len(pausas) / max(total / 60, 1e-6), 1),
        "rango_st": round(rango, 2) if rango is not None else None,
        "f0_hz": round(float(np.median(f0)), 1) if len(f0) > 20 else None,
        "dinamica_db": round(float(np.std(db[idx[0]:idx[-1] + 1][voz])), 2),
    }
    if palabras:
        m["palabras"] = palabras
        m["palabras_seg"] = round(palabras / max(hablado, 0.5), 2)
    return m


def huella(rutas):
    h = hashlib.md5()
    for r in sorted(rutas, key=str):
        h.update(Path(r).name.encode()); h.update(Path(r).read_bytes())
    return h.hexdigest()[:12]


def perfil(tomas, forzar=False):
    """tomas = {nombre: ruta}. Devuelve tu perfil (y lo guarda); si tus tomas no cambiaron, usa el guardado."""
    tomas = {k: Path(v) for k, v in tomas.items() if v and Path(v).exists()}
    if not tomas:
        return None
    hu = huella(tomas.values())
    if PERFIL.exists() and not forzar:
        try:
            p = json.loads(PERFIL.read_text(encoding="utf-8"))
            if p.get("huella") == hu and p.get("version") == VERSION:
                return p
        except ValueError:
            pass
    por_toma = {}
    for nombre, ruta in tomas.items():
        try:
            m = medir(ruta, contar_palabras(TEXTOS.get(nombre)))
            if m:
                por_toma[nombre] = m
                print(f"  tu voz [{nombre}]: {m}", file=sys.stderr)
        except Exception as e:
            print(f"  no se pudo medir {nombre}: {e!r}"[:200], file=sys.stderr)
    if not por_toma:
        return None
    pesos = {k: v["hablado_s"] for k, v in por_toma.items()}
    def prom(c, solo=None):
        vals = [(v[c], pesos[k]) for k, v in por_toma.items() if v.get(c) is not None and (solo is None or k in solo)]
        return round(sum(a * b for a, b in vals) / sum(b for _, b in vals), 3) if vals else None
    p = {
        "version": VERSION, "huella": hu,
        "palabras_seg": prom("palabras_seg"),
        "pausa_mediana": prom("pausa_mediana"),
        "pausas_min": prom("pausas_min"),
        "rango_st": prom("rango_st"),
        "rango_st_narracion": (por_toma.get("narracion") or {}).get("rango_st"),
        "f0_hz": prom("f0_hz"),
        "dinamica_db": prom("dinamica_db"),
        "tomas": por_toma,
    }
    PERFIL.parent.mkdir(exist_ok=True)
    PERFIL.write_text(json.dumps(p, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def describir(p):
    """Tu voz en palabras (para el resumen)."""
    if not p:
        return []
    out = []
    v = p.get("palabras_seg")
    if v:
        out.append(f"Hablas a {v:.1f} palabras por segundo " + ("(rápido)" if v > 3.6 else "(pausado)" if v < 2.6 else "(ritmo medio)") + ".")
    if p.get("pausa_mediana"):
        out.append(f"Tus pausas duran unos {p['pausa_mediana']:.2f} s y haces {p.get('pausas_min', 0):.0f} por minuto.")
    r = p.get("rango_st")
    if r:
        out.append(f"Tu tono varía {r:.1f} semitonos " + ("(muy expresivo)" if r > 3.5 else "(tono parejo)" if r < 2 else "(expresivo)") + ".")
    if p.get("f0_hz"):
        out.append(f"Tu tono medio es de {p['f0_hz']:.0f} Hz.")
    return out


def audios_voz():
    """Tus tomas del estudio en voz/ (igual que generar.audios_voz, sin cargar sus librerias)."""
    ext = {".wav", ".mp3", ".m4a", ".ogg", ".opus", ".aac", ".flac", ".webm", ".mp4", ".3gp", ".amr"}
    return {a.stem: a for a in sorted((RAIZ / "voz").glob("*")) if a.suffix.lower() in ext and a.stem in TEXTOS}


if __name__ == "__main__":
    p = perfil(audios_voz(), forzar="--forzar" in sys.argv)
    print(json.dumps({k: v for k, v in (p or {}).items() if k != "tomas"}, ensure_ascii=False, indent=1))
    for linea in describir(p):
        print(" -", linea)
