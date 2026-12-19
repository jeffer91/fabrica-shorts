"""Fabrica de shorts 11 Records: guion JSON -> short vertical de futbol con voz clonada,
imagenes de la noticia cada 5 s, avatar pequeno, subtitulos y musica sin copyright.

Uso: python scripts/generar.py guiones/2026-11-26-01.json salidas/
"""
import json, math, os, random, re, subprocess, sys, time, wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, FPS = 1080, 1920, 30
SEG_IMAGEN = 5.0                       # referencia: una imagen cada ~5 s
PORTADA_S = 1.0                        # segundo del video que se usa como portada (videoCoverMilliseconds)
BUCLE = 1.5                            # al final vuelve la primera imagen para que el video empalme
DUR_MIN, DUR_MAX = 25.0, 42.0
RAIZ = Path(__file__).resolve().parent.parent
FUENTE = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FUENTE_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
THUMB = 1280                          # ancho estandar de miniatura de Wikimedia (otros anchos los limita)
UA = {"User-Agent": "FabricaShorts11Records/1.0 (github.com/jeffer91/fabrica-shorts)"}

AUDIO_EXT = {".wav", ".mp3", ".m4a", ".ogg", ".opus", ".aac", ".flac", ".webm", ".mp4", ".3gp", ".amr"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def cargar_marca():
    base = {"nombre_canal": "11 Records", "lema": "Fútbol mundial",
            "color_primario": "#065f46", "color_oscuro": "#03140f",
            "color_resaltado": "#a3e635", "color_texto": "#ffffff"}
    p = RAIZ / "marca.json"
    if p.exists():
        d = json.loads(p.read_text(encoding="utf-8"))
        base["nombre_canal"] = d.get("nombre_canal", base["nombre_canal"])
        for k in ("lema",):   # colores fijos del estilo futbolero
            if k in d:
                base[k] = d[k]
    return base


def F(tam, negrita=True):
    return ImageFont.truetype(FUENTE if negrita else FUENTE_REG, tam)


# ---------- 1. Voz ----------
def dividir_frases(texto):
    """Separa el texto en frases; las muy largas se parten en la coma mas central."""
    frases = [f.strip() for f in re.split(r"(?<=[.!?;:])\s+", texto.strip()) if f.strip()]
    out = []
    for f in frases:
        while len(f) > 200 and "," in f:
            comas = [m.start() for m in re.finditer(",", f)]
            c = min(comas, key=lambda i: abs(i - len(f) / 2))
            out.append(f[:c + 1].strip()); f = f[c + 1:].strip()
        out.append(f)
    return out


BLOQUE_MAX = 230      # caracteres por llamada al modelo (2-3 frases, ~12-14 s de voz)


def dividir_bloques(texto):
    """Junta 2-3 frases por llamada: el modelo encadena la entonacion entre ellas y la voz
    fluye como una narracion, en vez de sonar a frases sueltas pegadas."""
    bloques, actual = [], ""
    for f in dividir_frases(texto):
        if actual and len(actual) + 1 + len(f) > BLOQUE_MAX:
            bloques.append(actual); actual = f
        else:
            actual = (actual + " " + f).strip()
    if actual:
        bloques.append(actual)
    return bloques


def numeros_a_palabras(texto):
    """'2009' -> 'dos mil nueve', '3-0' -> 'tres a cero': el modelo lee mejor palabras que cifras."""
    try:
        from num2words import num2words
    except Exception:
        return texto
    texto = re.sub(r"\b(\d+)\s*-\s*(\d+)\b", lambda m: f"{m.group(1)} a {m.group(2)}", texto)
    texto = re.sub(r"(\d+)\s*%", lambda m: m.group(1) + " por ciento", texto)
    texto = re.sub(r"\b(\d+)º", lambda m: num2words(int(m.group(1)), lang="es", to="ordinal"), texto)
    texto = re.sub(r"\d+", lambda m: num2words(int(m.group(0)), lang="es"), texto)
    # "cincuenta y uno goles" -> "cincuenta y un goles" (antes de un sustantivo, no en "uno a cero")
    return re.sub(r"\b(veinti)?uno(?= (?!(?:a|al|y|o|u|de|del|en|por|con|para|sin|contra|que|más|menos|solo|entre|ante|tras|hasta|desde|es|fue|era)\b)[a-záéíóúñ])",
                  lambda m: "veintiún" if m.group(1) else "un", texto)


TOMAS_VOZ = ("narracion", "emocion", "pregunta", "cierre")


def audios_voz():
    """Tus tomas de voz del estudio: narracion, emocion, pregunta y cierre. La grabacion vieja de una
    sola toma (mi_voz) o cualquier otro audio cuenta como narracion."""
    audios = sorted(p for p in (RAIZ / "voz").glob("*") if p.suffix.lower() in AUDIO_EXT)
    tomas = {}
    for a in audios:
        if a.stem in TOMAS_VOZ:
            tomas[a.stem] = a
    if "narracion" not in tomas and audios:
        otros = [a for a in audios if a.stem not in TOMAS_VOZ]
        tomas["narracion"] = (otros or audios)[0]
    return tomas


def preparar_referencia(tmp, archivo=None, nombre="referencia"):
    """Limpia tu grabacion: quita ruido y silencios y deja solo voz. El modelo usa ~10-20 s de referencia."""
    if archivo is None:
        archivo = audios_voz().get("narracion")
    if not archivo:
        return None
    dst = Path(tmp) / f"{nombre}.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-fflags", "+discardcorrupt", "-i", str(archivo),
                    "-ac", "1", "-ar", "24000",
                    "-af", "highpass=f=70,afftdn=nf=-25,"
                           "silenceremove=start_periods=1:start_threshold=-40dB:"
                           "stop_periods=-1:stop_duration=0.6:stop_threshold=-40dB,"
                           "loudnorm=I=-16:TP=-1.5",
                    "-t", "20", "-c:a", "pcm_s16le", str(dst)], check=True)
    print(f"Voz de referencia ({nombre}):", Path(archivo).name, f"({duracion_wav(dst):.1f} s limpios)")
    return dst


def duracion_wav(p):
    with wave.open(str(p)) as w:
        return w.getnframes() / w.getframerate()


def cargar_local_flexible(carpeta, t3_archivo):
    """Como ChatterboxMultilingualTTS.from_local, pero tolera buffers que el modelo calcula solo
    (p. ej. tokenizer._mel_filters) y que no vienen en el archivo s3gen_v3."""
    import torch
    import chatterbox.mtl_tts as mt
    from safetensors.torch import load_file
    cpu = torch.device("cpu")
    ve = mt.VoiceEncoder()
    ve.load_state_dict(torch.load(carpeta / "ve.pt", map_location=cpu, weights_only=True))
    ve.eval()
    t3 = mt.T3(mt.T3Config.multilingual())
    st = load_file(carpeta / t3_archivo)
    if "model" in st.keys():
        st = st["model"][0]
    t3.load_state_dict(st)
    t3.eval()
    s3 = mt.S3Gen()
    faltan, sobran = s3.load_state_dict(torch.load(carpeta / "s3gen.pt", map_location=cpu, weights_only=True), strict=False)
    graves = [k for k in faltan if not k.startswith("tokenizer.")]
    if graves or sobran:
        raise RuntimeError(f"s3gen incompatible: faltan {graves[:3]}, sobran {list(sobran)[:3]}")
    s3.eval()
    tok = mt.MTLTokenizer(str(carpeta / "grapheme_mtl_merged_expanded_v1.json"))
    conds = mt.Conditionals.load(carpeta / "conds.pt", map_location=cpu) if (carpeta / "conds.pt").exists() else None
    return mt.ChatterboxMultilingualTTS(t3, s3, ve, tok, "cpu", conds=conds)


def cargar_modelo_voz():
    """Por defecto el multilingue v3 (prueba C). Con VOZ_MODELO=latam intenta primero el afinado latinoamericano."""
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS
    from huggingface_hub import hf_hub_download, snapshot_download
    if (os.environ.get("VOZ_MODELO") or "multi") == "multi":      # elegido en la prueba C
        print("VOZ_MODELO=multi: se salta el modelo latam")
    else:
      try:
        base = Path(snapshot_download("ResembleAI/chatterbox", allow_patterns=[
            "ve.pt", "grapheme_mtl_merged_expanded_v1.json", "conds.pt", "Cangjie5_TC.json"]))
        carpeta = Path("modelo_latam"); carpeta.mkdir(exist_ok=True)
        for f in base.iterdir():
            (carpeta / f.name).unlink(missing_ok=True); (carpeta / f.name).symlink_to(f.resolve())
        t3 = hf_hub_download("ResembleAI/Chatterbox-Multilingual-es-mx-latam", "t3_es_mx_latam.safetensors")
        s3 = hf_hub_download("ResembleAI/Chatterbox-Multilingual-es-mx-latam", "s3gen_v3.pt")
        for nombre, origen in (("t3_es_mx_latam.safetensors", t3), ("s3gen.pt", s3)):
            (carpeta / nombre).unlink(missing_ok=True); (carpeta / nombre).symlink_to(Path(origen).resolve())
        m = cargar_local_flexible(carpeta, "t3_es_mx_latam.safetensors")
        print("Modelo de voz: Chatterbox V3 espanol latinoamericano")
        return m
      except Exception as e:
        print("No se pudo cargar el modelo latam:", repr(e)[:200])
    for version in ("v3", None):
        try:
            m = ChatterboxMultilingualTTS.from_pretrained(device="cpu", **({"t3_model": version} if version else {}))
            print("Modelo de voz: multilingue", version or "v2")
            return m
        except TypeError:
            continue
        except Exception as e:
            print("Fallo modelo", version, repr(e)[:200])
    raise SystemExit("No se pudo cargar ningun modelo de voz")


def recortar_silencio(wav, sr, umbral=0.012, margen=0.07):
    """Quita el silencio que el modelo deja al inicio y al final de cada frase."""
    import torch
    x = wav.squeeze(0)
    env = torch.nn.functional.avg_pool1d(x.abs()[None, None], int(sr * 0.02), stride=int(sr * 0.01))[0, 0]
    activos = (env > umbral * x.abs().max()).nonzero()
    if len(activos) == 0:
        return wav
    ini = max(0, int(activos[0].item() * sr * 0.01 - margen * sr))
    fin = min(x.numel(), int(activos[-1].item() * sr * 0.01 + 0.02 * sr + margen * sr))
    return wav[:, ini:fin]


def pausa_despues(frase):
    """Respiro corto entre bloques (el modelo ya pone las pausas dentro de cada bloque)."""
    f = frase.rstrip()
    if f.endswith(("?", "!")):
        return 0.28
    if f.endswith((".", ":", ";")):
        return 0.22
    return 0.12          # corte en una coma


def suavizar_bordes(wav, sr, ms=12):
    """Rampa de entrada y salida de pocos milisegundos: evita clics al unir bloques."""
    import torch
    n = min(int(sr * ms / 1000), wav.shape[1] // 2)
    if n > 0:
        r = torch.linspace(0, 1, n)
        wav = wav.clone()
        wav[:, :n] *= r
        wav[:, -n:] *= r.flip(0)
    return wav


def cargar_pronunciacion():
    """Lee pronunciacion.json: como debe sonar cada palabra (solo el audio, no los subtitulos)."""
    f = RAIZ / "pronunciacion.json"
    if not f.exists():
        return {}
    datos = json.loads(f.read_text(encoding="utf-8"))
    return {k: v for k, v in datos.items() if not k.startswith("_")}


_PRON = None


def aplicar_pronunciacion(texto):
    """'México' -> 'Méjico', 'Giroud' -> 'Yirú'... El modelo lee la x como 'ks' y los nombres
    extranjeros letra por letra; aqui se escriben como suenan. Respeta mayuscula inicial."""
    global _PRON
    if _PRON is None:
        _PRON = cargar_pronunciacion()
    for escrita in sorted(_PRON, key=len, reverse=True):
        dicha = _PRON[escrita]
        patron = re.compile(r"(?<![\w])" + re.escape(escrita) + r"(?![\w])", re.IGNORECASE)
        def cambio(m, dicha=dicha):
            return dicha[:1].upper() + dicha[1:] if m.group(0)[:1].isupper() else dicha[:1].lower() + dicha[1:]
        texto = patron.sub(cambio, texto)
    return texto


def texto_hablado(frase):
    return numeros_a_palabras(aplicar_pronunciacion(frase))


EXAG = {"narracion": 0.6, "emocion": 0.72, "pregunta": 0.6, "cierre": 0.62}

# ---------- Aprendizaje: lo que la fabrica va aprendiendo de tu voz y de tus calificaciones ----------
APRENDIZAJE = RAIZ / "aprendizaje"
AJUSTES_BASE = {
    "velocidad": 1.0,      # de tus calificaciones: <1 mas lento, >1 mas rapido
    "exag": 0.0,           # de tus calificaciones: + mas expresivo, - mas calmado
    "pausas": 1.0,         # de tus calificaciones: >1 pausas mas largas
    "exag_auto": 0.0,      # se ajusta solo, comparando la voz generada con tu perfil
    "pesos_gestos": {},    # gestos que marcaste que no iban bajan de peso
    "aplicadas": [],       # calificaciones ya aprendidas
}
AJ = dict(AJUSTES_BASE)
PERFIL_VOZ = None
VOZ_META, GESTOS_META = {}, []


def cargar_ajustes():
    a = dict(AJUSTES_BASE)
    f = APRENDIZAJE / "ajustes.json"
    if f.exists():
        try:
            a.update(json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            pass
    return a


def guardar_ajustes(a):
    APRENDIZAJE.mkdir(exist_ok=True)
    (APRENDIZAJE / "ajustes.json").write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")


def exag_de(tono):
    return max(0.3, min(1.0, EXAG.get(tono, 0.6) + AJ.get("exag", 0) + AJ.get("exag_auto", 0)))


def factor_pausas():
    """Tus pausas: si haces pausas mas largas que la voz por defecto, las de la fabrica tambien."""
    f = AJ.get("pausas", 1.0)
    if PERFIL_VOZ and PERFIL_VOZ.get("pausa_mediana"):
        f *= max(0.75, min(1.5, PERFIL_VOZ["pausa_mediana"] / 0.30))
    return max(0.6, min(1.8, f))


def ajustar_a_perfil(crudo, texto):
    """Mide la voz generada y la compara con tu perfil. Devuelve el factor de velocidad para que hable a
    tu ritmo, y aprende para la proxima: si salio mas plana que tu, sube la expresion (y al reves)."""
    global VOZ_META
    if not PERFIL_VOZ:
        return AJ.get("velocidad", 1.0)
    try:
        import voz_perfil
        m = voz_perfil.medir(crudo, voz_perfil.contar_palabras(texto))
    except Exception as e:
        print("No se pudo medir la voz generada:", repr(e)[:200])
        return AJ.get("velocidad", 1.0)
    if not m:
        return AJ.get("velocidad", 1.0)
    vel = 1.0
    if m.get("palabras_seg") and PERFIL_VOZ.get("palabras_seg"):
        vel = max(0.92, min(1.10, PERFIL_VOZ["palabras_seg"] / m["palabras_seg"]))
    tempo = max(0.88, min(1.15, vel * AJ.get("velocidad", 1.0)))
    objetivo = PERFIL_VOZ.get("rango_st_narracion") or PERFIL_VOZ.get("rango_st")
    antes = AJ.get("exag_auto", 0.0)
    if m.get("rango_st") and objetivo:
        r = m["rango_st"] / objetivo
        if r < 0.85:
            AJ["exag_auto"] = round(min(0.2, antes + 0.03), 3)
        elif r > 1.25:
            AJ["exag_auto"] = round(max(-0.15, antes - 0.03), 3)
    print(f"Tu voz vs la generada: {PERFIL_VOZ.get('palabras_seg')} vs {m.get('palabras_seg')} palabras/s, "
          f"tono {objetivo} vs {m.get('rango_st')} semitonos -> velocidad x{tempo:.2f}, expresion {antes:+.2f} -> {AJ['exag_auto']:+.2f}")
    VOZ_META = {"generada": m, "perfil": {k: PERFIL_VOZ.get(k) for k in ("palabras_seg", "pausa_mediana", "rango_st", "f0_hz")},
                "tempo": round(tempo, 3), "exag_auto": AJ["exag_auto"], "pausas": round(factor_pausas(), 3),
                "velocidad_usuario": AJ.get("velocidad", 1.0), "exag_usuario": AJ.get("exag", 0.0)}
    if PRUEBA:
        return tempo
    guardar_ajustes(AJ)
    try:
        with open(APRENDIZAJE / "historial.jsonl", "a", encoding="utf-8") as h:
            h.write(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), **VOZ_META}, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return tempo


def preparar_voz(carpeta_tmp):
    """Carga el modelo, tus tomas de voz (una por tono) y el juez de tomas una sola vez."""
    global AJ, PERFIL_VOZ
    AJ = cargar_ajustes()
    modelo = cargar_modelo_voz()
    modelo.conds_tomas = {}
    tomas = audios_voz()
    try:
        import voz_perfil
        PERFIL_VOZ = voz_perfil.perfil(tomas)
        for linea in voz_perfil.describir(PERFIL_VOZ):
            print("Tu voz:", linea)
    except Exception as e:
        print("Perfil de voz no disponible:", repr(e)[:200])
    print(f"Ajustes aprendidos: velocidad x{AJ['velocidad']}, expresion {AJ['exag']:+} (auto {AJ['exag_auto']:+}), pausas x{factor_pausas():.2f}")
    for nombre in TOMAS_VOZ:
        if nombre not in tomas:
            continue
        try:
            ref = preparar_referencia(Path(carpeta_tmp), tomas[nombre], f"ref_{nombre}")
            if nombre != "narracion" and duracion_wav(ref) < 5:
                print(f"  toma '{nombre}' muy corta, se usa la de narracion")
                continue
            modelo.prepare_conditionals(str(ref), exaggeration=exag_de(nombre))
            modelo.conds_tomas[nombre] = modelo.conds
        except Exception as e:
            print(f"  no se pudo usar la toma '{nombre}':", repr(e)[:200])
    if "narracion" in modelo.conds_tomas:
        modelo.conds = modelo.conds_tomas["narracion"]
        print("Tonos de voz disponibles:", ", ".join(modelo.conds_tomas))
    elif modelo.conds_tomas:
        modelo.conds = next(iter(modelo.conds_tomas.values()))
    else:
        print("AVISO: no hay audio en voz/, se usa la voz por defecto")
    juez = None
    try:
        from faster_whisper import WhisperModel
        juez = WhisperModel("small", device="cpu", compute_type="int8")
    except Exception as e:
        print("Sin juez de tomas:", e)
    return modelo, juez


PAL_EMOCION = ("golazo", "record", "historic", "increible", "campeon", "hat-trick", "hattrick", "doblete",
               "triplete", "goleada", "remontada", "brutal", "espectacular", "locura", "gano", "gana ")
PAL_SERIO = ("lesion", "baja", "derrota", "perdio", "pierde", "eliminad", "elimina", "crisis", "despedid",
             "sancion", "fallec", "muerte", "polemica", "escandalo", "grave", "fractura")


def sin_tildes(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", t.lower()) if not unicodedata.combining(c))


def tono_de(frase, i, n):
    """Que toma de tu voz usar en cada bloque: pregunta, emocion, cierre o narracion."""
    f = sin_tildes(frase)
    if i == n - 1 and any(w in f for w in ("sigueme", "siguenos", "comenta", "nos vemos", "suscrib")):
        return "cierre"
    if "?" in frase:
        return "pregunta"
    if "!" in frase or any(w in f for w in PAL_EMOCION):
        return "emocion"
    return "narracion"


def palabras_clave(frase):
    """Nombres propios y palabras del diccionario de pronunciacion: las que mas se equivocan."""
    global _PRON
    if _PRON is None:
        _PRON = cargar_pronunciacion()
    dicc = {sin_tildes(k) for k in _PRON}
    claves, primera = [], True
    for w in re.findall(r"[\wÁÉÍÓÚÜÑáéíóúüñ'-]+", frase):
        if sin_tildes(w) in dicc or (w[:1].isupper() and not primera and len(w) > 2):
            claves.append(w)
        primera = False
    return claves


DUDOSAS = []


def guardar_dudosas(origen):
    """Anota en salidas/palabras_dudosas.txt los nombres que la voz no logro decir claro, para
    agregarlos a pronunciacion.json."""
    if not DUDOSAS:
        return
    f = RAIZ / "salidas" / "palabras_dudosas.txt"
    f.parent.mkdir(exist_ok=True)
    with open(f, "a", encoding="utf-8") as h:
        h.write(f"{origen}: {', '.join(DUDOSAS)}\n")
    print("Palabras dudosas anotadas:", ", ".join(DUDOSAS))


def sintetizar(modelo, juez, texto, tmp, tomas=2, semilla=0):
    """Genera por bloques de 2-3 frases con tono de narrador. De cada bloque hace 2 tomas y se queda
    con la que Whisper entiende mejor (evita palabras comidas, repeticiones o sonidos raros).
    Devuelve el audio crudo (tensor 1 x N)."""
    import difflib, torch, torchaudio as ta
    tmp = Path(tmp)
    partes = []
    bloques = dividir_bloques(texto)
    conds_tomas = getattr(modelo, "conds_tomas", {}) or {}
    for i, frase in enumerate(bloques):
        hablada = texto_hablado(frase)
        if hablada != numeros_a_palabras(frase):
            print("  pronunciacion:", hablada)
        tono = tono_de(frase, i, len(bloques))
        if tono not in conds_tomas:
            tono = "narracion"
        if conds_tomas.get(tono) is not None:
            modelo.conds = conds_tomas[tono]
        claves = [normalizar(w) for w in palabras_clave(hablada)]
        mejor, mejor_p, mejor_faltan, mejor_oidas = None, -1, [], []
        for k in range((tomas + 1) if juez else 1):
            if k == tomas and mejor_p >= 0.8 and not mejor_faltan:   # 3a toma solo si las 2 primeras salieron mal
                break
            torch.manual_seed(semilla + 1000 * i + k)
            # cfg_weight bajo = ritmo mas natural y menos "leido"; exaggeration da energia segun el tono
            wav = modelo.generate(hablada, language_id="es", exaggeration=exag_de(tono), cfg_weight=VOZ_CFG,
                                  temperature=0.8).cpu()
            wav = suavizar_bordes(recortar_silencio(wav, modelo.sr), modelo.sr)
            if not juez:
                mejor = wav
                break
            f = tmp / f"toma_{semilla}_{i}_{k}.wav"
            ta.save(str(f), wav, modelo.sr)
            segs, _ = juez.transcribe(str(f), language="es", word_timestamps=True)
            segs = list(segs)
            oidas_t = [(w.word.strip(), w.start, w.end) for sg in segs for w in (sg.words or []) if w.word.strip()]
            oido = texto_hablado(" ".join(sg.text for sg in segs))
            p = difflib.SequenceMatcher(None, normalizar_frase(hablada).split(), normalizar_frase(oido).split()).ratio()
            # los nombres propios pesan mas: si uno no se entiende, la toma pierde puntos y se repite
            oidas = {normalizar(w) for w in oido.split()}
            faltan = [c for c in claves if c and c not in oidas]
            if claves:
                p = 0.6 * p + 0.4 * (1 - len(faltan) / len(claves))
            if p > mejor_p:
                mejor, mejor_p, mejor_faltan, mejor_oidas = wav, p, faltan, oidas_t
            if p > 0.95 and not faltan:
                break
        print(f"Bloque {i + 1} [{tono}]: parecido {mejor_p:.2f}" + (f" | no se entendio: {', '.join(mejor_faltan)}" if mejor_faltan else ""))
        DUDOSAS.extend(w for w in mejor_faltan if w not in DUDOSAS)
        # tiempos de cada palabra de este bloque (los oyo el juez en la toma elegida): subtitulos exactos
        off = sum(x.shape[1] for x in partes) / modelo.sr
        BLOQUES_VOZ.append({"texto": frase, "ini": off, "fin": off + mejor.shape[1] / modelo.sr,
                            "oidas": [(w, a + off, b + off) for w, a, b in mejor_oidas]})
        partes += [mejor, torch.zeros(1, int(modelo.sr * pausa_despues(frase) * factor_pausas()))]
    return torch.cat(partes, dim=1)


def generar_voz(texto, salida_wav, tomas=2):
    import torchaudio as ta
    modelo, juez = preparar_voz(Path(salida_wav).parent)
    crudo = Path(salida_wav).with_suffix(".crudo.wav")
    ta.save(str(crudo), sintetizar(modelo, juez, texto, Path(salida_wav).parent, tomas), modelo.sr)
    normalizar_y_ajustar(crudo, salida_wav, tempo=ajustar_a_perfil(crudo, texto))


def filtro_voz():
    """Voz mas grave ("gruesa") sin cambiar su duracion, con mas cuerpo y mas presencia (clara)."""
    r = 2 ** (VOZ_TONO / 12)       # VOZ_TONO en semitonos (negativo = mas grave)
    tono = f"aresample=24000,asetrate={24000 * r:.0f},aresample=24000,atempo={1 / r:.4f}," if abs(VOZ_TONO) > 0.05 else ""
    return ("highpass=f=70," + tono +
            "lowshelf=f=140:g=3,"                       # cuerpo (voz gruesa)
            "equalizer=f=320:t=q:w=1:g=-1.5,"           # menos "caja", menos voz apagada
            "equalizer=f=3000:t=q:w=1:g=3,"             # presencia: se entienden mejor las palabras
            "equalizer=f=6000:t=q:w=1.5:g=1,"           # brillo suave en las consonantes
            "acompressor=threshold=-18dB:ratio=3:attack=5:release=80,"
            "loudnorm=I=-16:TP=-1.5")


def normalizar_y_ajustar(entrada, salida, largo=False, tempo=1.0):
    """PCM 16 bits y volumen estandar. Solo acelera si se pasa de 45 s, y como mucho un 6%:
    acelerar mas deja la voz atropellada y artificial. En videos largos (largo=True) no se toca la duracion."""
    tmp = Path(salida).with_suffix(".norm.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(entrada), "-ac", "1",
                    "-af", filtro_voz(),
                    "-ar", "24000", "-c:a", "pcm_s16le", str(tmp)], check=True)
    d = duracion_wav(tmp)
    factor = tempo * VOZ_RAPIDEZ   # tu ritmo (perfil de voz + tus calificaciones) y un toque mas agil
    if largo:
        tmp.replace(salida)
        return
    if d / factor > DUR_MAX - 0.5:
        factor = min(max(tempo, 1.0) * 1.06, d / (DUR_MAX - 0.8))
        print(f"Voz de {d:.1f} s: se acelera x{factor:.2f}")
    factor = max(0.85, min(1.15, factor))
    global VOZ_FACTOR
    VOZ_FACTOR = factor
    if abs(factor - 1) > 0.005:
        print(f"Velocidad final de la voz: x{factor:.2f}")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-af", f"atempo={factor}",
                    "-c:a", "pcm_s16le", str(salida)], check=True)
    d2 = duracion_wav(salida)
    if d2 < DUR_MIN:
        print(f"AVISO: la voz dura {d2:.1f} s (menos de 25 s). El guion necesita mas palabras.")
    if d2 > DUR_MAX:
        print(f"AVISO: la voz dura {d2:.1f} s (mas de 42 s). El guion necesita menos palabras.")


# ---------- 2. Tiempos de cada palabra ----------
def normalizar(p):
    import unicodedata
    p = unicodedata.normalize("NFKD", p.lower())
    return "".join(c for c in p if c.isalnum())


def alinear_palabras(guion, oidas):
    """Alineacion forzada aproximada: empareja cada palabra del guion con lo que Whisper oyo, aunque lo
    escriba distinto ("Raphinha"/"Rafiña", "cien"/"100"). Programacion dinamica que maximiza el parecido."""
    import difflib
    g = []
    for p in guion:
        formas = {normalizar(p)}
        for x in texto_hablado(p).split():
            formas.add(normalizar(x))
        g.append({f for f in formas if f})
    o = [w[0] for w in oidas]
    n, m = len(g), len(o)

    def parecido(i, j):
        if not g[i] or not o[j]:
            return 0.0
        if o[j] in g[i]:
            return 1.0
        return max(difflib.SequenceMatcher(None, f, o[j]).ratio() for f in g[i])

    # S[i][j] = mejor puntaje con las primeras i palabras del guion y j oidas
    S = [[0.0] * (m + 1) for _ in range(n + 1)]
    B = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            mejor, de = S[i - 1][j], 1
            if S[i][j - 1] > mejor:
                mejor, de = S[i][j - 1], 2
            pz = parecido(i - 1, j - 1)
            if pz >= 0.6 and S[i - 1][j - 1] + pz > mejor:
                mejor, de = S[i - 1][j - 1] + pz, 3
            S[i][j], B[i][j] = mejor, de
    tiempos = [None] * n
    i, j = n, m
    while i > 0 and j > 0:
        if B[i][j] == 3:
            tiempos[i - 1] = (oidas[j - 1][1], oidas[j - 1][2]); i -= 1; j -= 1
        elif B[i][j] == 1:
            i -= 1
        else:
            j -= 1
    return tiempos


def partir_oidas(oidas):
    """Palabras de Whisper normalizadas; "4-1" o "100" pasan a palabras y se reparte su tiempo."""
    res = []
    for txt, a, b in oidas:
        partes = [normalizar(x) for x in numeros_a_palabras(txt.replace("-", " ")).split() if normalizar(x)]
        paso = (b - a) / max(1, len(partes))
        res += [(x, a + k * paso, a + (k + 1) * paso) for k, x in enumerate(partes)]
    return res


def rellenar(palabras, tiempos, t_ini, t_fin):
    """Las palabras sin tiempo se reparten entre sus vecinas segun su largo."""
    i = 0
    while i < len(palabras):
        if tiempos[i] is not None:
            i += 1
            continue
        j = i
        while j < len(palabras) and tiempos[j] is None:
            j += 1
        t0 = tiempos[i - 1][1] if i > 0 else t_ini
        t1 = tiempos[j][0] if j < len(palabras) else t_fin
        pesos = [len(palabras[k]) + 2 for k in range(i, j)]
        total, acc = sum(pesos), t0
        for k, pz in zip(range(i, j), pesos):
            d = max(0.0, t1 - t0) * pz / total
            tiempos[k] = (acc, acc + d)
            acc += d
        i = j
    return tiempos


def tiempos_por_bloque(guion, duracion):
    """Cada bloque de voz se alinea solo con sus palabras, usando lo que oyo el juez en la toma elegida.
    Asi un error de Whisper nunca corre los subtitulos de todo el video."""
    f = VOZ_FACTOR or 1.0
    res, ok = [], 0
    for b in BLOQUES_VOZ:
        pal = b["texto"].split()
        oidas = [(w, a / f, e / f) for w, a, e in partir_oidas(b["oidas"])]
        t = alinear_palabras(pal, oidas) if oidas else [None] * len(pal)
        ok += sum(x is not None for x in t)
        res += rellenar(pal, t, b["ini"] / f, min(duracion, b["fin"] / f))
    print(f"Subtitulos: {ok}/{len(guion)} palabras sincronizadas con la voz (por bloque)")
    return [(p, a, e) for p, (a, e) in zip(guion, res)]


def tiempos_palabras(wav_path, texto, duracion):
    """Los subtitulos salen SIEMPRE del guion (palabras exactas). Whisper solo se usa para saber
    en que momento se dice cada palabra; las que no reconoce se reparten entre sus vecinas."""
    guion = texto.split()
    tiempos = [None] * len(guion)
    if BLOQUES_VOZ and sum(len(b["texto"].split()) for b in BLOQUES_VOZ) == len(guion):
        return tiempos_por_bloque(guion, duracion)
    try:
        import difflib
        from faster_whisper import WhisperModel
        m = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = m.transcribe(str(wav_path), language="es", word_timestamps=True, initial_prompt=texto[:200])
        oidas = []
        for s in segs:
            for w in s.words:
                txt = w.word.strip()
                if not txt:
                    continue
                # Whisper escribe "4-1" o "100": se pasa a palabras y se reparte el tiempo entre ellas
                partes = [normalizar(x) for x in numeros_a_palabras(txt.replace("-", " ")).split() if normalizar(x)]
                paso = (w.end - w.start) / max(1, len(partes))
                for k, x in enumerate(partes):
                    oidas.append((x, w.start + k * paso, w.start + (k + 1) * paso))
        tiempos = alinear_palabras(guion, oidas)
        print(f"Subtitulos: {sum(t is not None for t in tiempos)}/{len(guion)} palabras sincronizadas con la voz")
    except Exception as e:
        print("Whisper no disponible, reparto uniforme:", e)
    # rellenar huecos repartiendo el tiempo segun el largo de cada palabra
    i = 0
    while i < len(guion):
        if tiempos[i] is not None:
            i += 1
            continue
        j = i
        while j < len(guion) and tiempos[j] is None:
            j += 1
        t0 = tiempos[i - 1][1] if i > 0 else 0.0
        t1 = tiempos[j][0] if j < len(guion) else duracion
        pesos = [len(guion[k]) + 2 for k in range(i, j)]
        total, acc = sum(pesos), t0
        for k, pz in zip(range(i, j), pesos):
            dur_k = (t1 - t0) * pz / total
            tiempos[k] = (acc, acc + dur_k)
            acc += dur_k
        i = j
    return [(p, ini, fin) for p, (ini, fin) in zip(guion, tiempos)]


# ---------- 3. Imagenes de la noticia (Wikimedia Commons, licencias libres, sin llaves) ----------
def limpiar_html(s):
    # en una sola linea: un salto de linea en el autor de una foto rompe el dibujo del credito
    return " ".join(re.sub(r"<[^>]+>", "", s or "").split())


PROHIBIDAS = ("logo", "card", "poster", "stamp", "collage", "signature", "autograph", "map ", "flag",
              "coat of arms", "crest", "banner", "drawing", "cartoon", "screenshot", "infographic", "chart")


def api_json(url, params):
    import requests
    for intento in range(4):
        try:
            resp = requests.get(url, params=params, headers=UA, timeout=25)
            if resp.ok and resp.headers.get("content-type", "").startswith("application/json"):
                return resp.json()
        except Exception:
            pass
        time.sleep(2 + 3 * intento)
    return {}


def credito(meta):
    autor = limpiar_html(meta.get("Artist", {}).get("value", ""))[:40] or "Wikimedia Commons"
    lic = meta.get("LicenseShortName", {}).get("value", "")
    return f"Foto: {autor} · {lic} · Wikimedia Commons".replace(" ·  ·", " ·")


def buscar_commons(termino, debe, usadas):
    """Busca fotos en Commons. Solo acepta archivos cuyo NOMBRE contiene todas las palabras de 'debe'
    (p. ej. 'Messi'), para no mostrar a otra persona."""
    r = api_json("https://commons.wikimedia.org/w/api.php", {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f"{termino} filetype:bitmap", "gsrlimit": 25, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": THUMB})
    paginas = sorted(r.get("query", {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
    palabras = [w for w in normalizar_frase(termino).split() if len(w) > 2]
    candidatas = []
    for p in paginas:
        titulo = p.get("title", "")
        tn = normalizar_frase(titulo)
        if debe and not all(normalizar_frase(d) in tn for d in debe):
            continue
        if any(x in titulo.lower() for x in PROHIBIDAS):
            continue
        ii = (p.get("imageinfo") or [{}])[0]
        if ii.get("mime") != "image/jpeg" or ii.get("width", 0) < 700:
            continue
        url = ii.get("thumburl") or ii.get("url")
        if not url or url in usadas:
            continue
        # puntaje: cuantas palabras de la busqueda (club, año, torneo) aparecen en el nombre del archivo;
        # se castigan fotos con varias personas ("&", "vs", "and")
        puntos = sum(w in tn for w in palabras) * 2 - p.get("index", 0) * 0.05
        if re.search(r"&| vs\.? | and | y ", titulo.lower()):
            puntos -= 3
        puntos += bono_reciente(titulo, ii.get("extmetadata", {}))
        candidatas.append((puntos, url, credito(ii.get("extmetadata", {})), titulo))
    candidatas.sort(key=lambda c: -c[0])
    return [(url, cred, titulo) for _, url, cred, titulo in candidatas]


def anio_foto(titulo, meta):
    """Año de la foto: del nombre del archivo o de los datos de la camara."""
    for texto in (titulo, limpiar_html(meta.get("DateTimeOriginal", {}).get("value", "")),
                  meta.get("DateTime", {}).get("value", "")):
        m = re.findall(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)", texto or "")
        if m:
            return int(m[-1])
    return None


def bono_reciente(titulo, meta):
    """Se prefieren fotos recientes: la noticia es de hoy y una foto de hace 10 años confunde."""
    a = anio_foto(titulo, meta)
    if a is None:
        return 0.0
    edad = int(time.strftime("%Y")) - a
    return 2.0 if edad <= 2 else 1.0 if edad <= 4 else 0.0 if edad <= 7 else -2.0


FUTBOL = ("futbol", "football", "soccer", "estadio", "stadium", "club", "seleccion", "entrenador",
          "director tecnico", "manager", "coach", "liga", "league", "copa", "cup", "uefa", "fifa", "conmebol")


def foto_principal_wikipedia(nombre, usadas):
    """Foto principal del articulo de Wikipedia (siempre es la persona/club correcto)."""
    for lang in ("es", "en"):
        r = api_json(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "titles": nombre, "redirects": 1, "prop": "pageprops|description"})
        for p in r.get("query", {}).get("pages", {}).values():
            # el articulo tiene que ser de futbol (evita homonimos: basquetbolistas, politicos, etc.)
            desc = normalizar_frase(p.get("description", "") + " " + p.get("pageprops", {}).get("wikibase-shortdesc", ""))
            if not any(k in desc for k in FUTBOL) or "desambigua" in desc or "disambiguation" in desc:
                print(f"Wikipedia {lang} '{nombre}' descartado: '{desc.strip()[:60]}'")
                continue
            archivo = p.get("pageprops", {}).get("page_image_free")
            if not archivo:
                continue
            c = api_json("https://commons.wikimedia.org/w/api.php", {
                "action": "query", "format": "json", "titles": "File:" + archivo, "prop": "imageinfo",
                "iiprop": "url|mime|extmetadata", "iiurlwidth": THUMB})
            for q in c.get("query", {}).get("pages", {}).values():
                ii = (q.get("imageinfo") or [{}])[0]
                url = ii.get("thumburl") or ii.get("url")
                if url and url not in usadas and ii.get("mime") in ("image/jpeg", "image/png"):
                    return [(url, credito(ii.get("extmetadata", {})), "Wikipedia: " + nombre)]
    return []


def normalizar_frase(s):
    import unicodedata
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if c.isalnum() or c == " ")


def leer_pedido(item):
    """Cada imagen del guion puede ser texto o {"buscar": ..., "debe": [...], "wiki": ...}."""
    if isinstance(item, str):
        return {"buscar": item, "debe": [], "wiki": None, "momento": None}
    debe = item.get("debe") or []
    return {"buscar": item.get("buscar", ""), "debe": [debe] if isinstance(debe, str) else debe,
            "wiki": item.get("wiki"), "momento": item.get("momento")}


def bajar(url, dst):
    import requests
    for intento in range(4):
        try:
            resp = requests.get(url, headers=UA, timeout=40)
            if resp.ok and resp.headers.get("content-type", "").startswith("image/"):
                dst.write_bytes(resp.content)
                return Image.open(dst).convert("RGB")
            espera = int(resp.headers.get("retry-after", "0") or 0) if resp.status_code == 429 else 0
            print(f"  descarga {resp.status_code}, reintento {intento + 1}")
            time.sleep(max(espera, 3 + 4 * intento))
            continue
        except Exception as e:
            print("  descarga fallo:", repr(e)[:80])
        time.sleep(3 + 4 * intento)
    return None


def imagenes_noticia(guion, carpeta):
    """Devuelve [(Image, credito, descripcion, pedido)] en el orden del guion. Nunca rellena con fotos al azar
    de otra persona: prueba varias fotos validas de cada pedido y, si ninguna baja, ese pedido se salta
    (en el video se queda la foto anterior en su lugar, asi nada se desfasa)."""
    pedidos = [leer_pedido(x) for x in (guion.get("imagenes") or guion.get("palabras_clave", [])) if x]
    res, usadas = [], set()
    for k, ped in enumerate(pedidos):
        hit = None
        for intento in range(2):                 # la busqueda de Commons a veces falla sola: se repite una vez
            cands = buscar_commons(ped["buscar"], ped["debe"], usadas) if ped["buscar"] else []
            if ped["wiki"]:
                cands += [c for c in foto_principal_wikipedia(ped["wiki"], usadas) if c[0] not in {x[0] for x in cands}]
            for url, cred, titulo in cands[:4]:
                img = bajar(url, carpeta / f"img{len(res)}.jpg")
                if img is not None:
                    hit = (img, cred, titulo, url)
                    break
            if hit:
                break
            time.sleep(4)
        if not hit:
            print("Sin imagen segura para:", ped["buscar"])
            continue
        img, cred, titulo, url = hit
        res.append((img, cred, f'{ped["buscar"]} -> {titulo}', ped))
        usadas.add(url)
        print(f"Imagen {len(res)}: {ped['buscar']} -> {titulo}")
        time.sleep(1)
    if not res:
        cands = buscar_commons("football stadium crowd", [], usadas)
        img = bajar(cands[0][0], carpeta / "img0.jpg") if cands else None
        res = [(img or Image.new("RGB", (1200, 900), "#065f46"), cands[0][1] if cands else "", "generica", {})]
    return res


VACIAS = {"stadium", "estadio", "fc", "cf", "team", "coach", "footballer", "football", "soccer", "player",
          "national", "club", "the", "de", "del", "la", "el", "los", "las", "and", "celebration", "goal",
          "midfielder", "forward", "defender", "goalkeeper", "manager", "world", "cup", "fifa", "uefa"}


def tiempos_imagenes(imgs, palabras, dur):
    """Momento en que entra cada imagen: cuando se dice el nombre de su pedido ("momento", "debe", "wiki"
    o "buscar", en ese orden), buscando siempre hacia adelante. Si no se nombra, se reparte entre vecinas."""
    dichas = [normalizar(p) for p, _, _ in palabras]
    inicios, desde = [], 0
    for _, _, _, ped in imgs:
        t = None
        for fuente in ("momento", "debe", "wiki", "buscar"):
            val = (ped or {}).get(fuente)
            claves = [val] if isinstance(val, str) else (val or [])
            claves = [normalizar(w) for c in claves for w in str(c).split()]
            claves = [c for c in claves if len(c) > 2 and c not in VACIAS and not c.isdigit()]
            pos = next((i for i in range(desde, len(dichas)) if any(c == dichas[i] or
                        (len(c) > 4 and dichas[i].startswith(c[:5])) for c in claves)), None)
            if pos is not None:
                t, desde = palabras[pos][1], pos + 1
                break
        inicios.append(t)
    inicios[0] = 0.0
    # sin nombre en la narracion: a mitad de camino entre sus vecinas
    for i in range(1, len(inicios)):
        if inicios[i] is None:
            j = next((k for k in range(i + 1, len(inicios)) if inicios[k] is not None), None)
            fin = inicios[j] if j is not None else dur
            huecos = (j if j is not None else len(inicios)) - i + 1
            inicios[i] = inicios[i - 1] + (fin - inicios[i - 1]) / huecos
    # orden creciente y al menos 1.8 s por imagen (si no alcanza, la imagen se salta)
    final, ult = [], -9.0
    for i, t in enumerate(inicios):
        t = max(t, 0.0)
        if final and t - ult < 1.8:
            t = ult + 1.8
        if t > dur - 1.2:
            break
        final.append((i, t)); ult = t
    return final


def hoja_contactos(imgs, salida):
    """Miniaturas numeradas de las imagenes usadas, para revisarlas antes de publicar."""
    th, cols = 300, 3
    filas = math.ceil(len(imgs) / cols)
    hoja = Image.new("RGB", (cols * th, filas * (th + 60)), "#111111")
    d = ImageDraw.Draw(hoja)
    for i, (img, _, desc, *_) in enumerate(imgs):
        x, y = (i % cols) * th, (i // cols) * (th + 60)
        hoja.paste(cubrir(img, th - 10, th - 10), (x + 5, y + 5))
        lineas = envolver(d, f"{i + 1}. {desc}", F(14, False), th - 16)[:3]
        for k, l in enumerate(lineas):
            d.text((x + 8, y + th - 2 + k * 18), l, font=F(14, False), fill="#ffffff" if k == 0 else "#bbbbbb")
    hoja.save(salida, quality=80)


def cubrir(img, w, h):
    r = max(w / img.width, h / img.height)
    img = img.resize((math.ceil(img.width * r), math.ceil(img.height * r)), Image.LANCZOS)
    x, y = (img.width - w) // 2, max(0, int((img.height - h) * 0.3))  # sesgo hacia arriba (caras)
    return img.crop((x, y, x + w, y + h))


# ---------- 4. Musica sin copyright (generada aqui mismo) ----------
def musica_fondo(dur, salida):
    """Usa una pista de musica/ si existe; si no, compone una base deportiva original con numpy."""
    pistas = sorted(p for p in (RAIZ / "musica").glob("*") if p.suffix.lower() in AUDIO_EXT)
    if pistas:
        random.shuffle(pistas)
        for elegida in pistas:
            try:
                largo = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                              "-of", "csv=p=0", str(elegida)],
                                             capture_output=True, text=True, check=True).stdout.strip() or 0)
                # empieza en un punto distinto de la cancion cada vez (salta la intro y deja el final)
                inicio = random.uniform(min(8.0, largo * 0.1), largo - dur - 3) if largo > dur + 20 else 0.0
                total = dur + 1
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{inicio:.2f}",
                                "-stream_loop", "-1", "-i", str(elegida), "-t", f"{total:.2f}",
                                "-af", f"afade=t=in:d=0.8,afade=t=out:st={max(0, total - 1.5):.2f}:d=1.5",
                                "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(salida)], check=True)
                print(f"Musica: {elegida.name} desde {inicio:.0f} s")
                return
            except Exception as e:
                print("Pista de musica ilegible, se prueba otra:", elegida.name, repr(e)[:120])
    sr, bpm = 44100, 118
    beat = 60 / bpm
    n = int((dur + 1.5) * sr)
    t = np.arange(n) / sr
    out = np.zeros(n, dtype=np.float32)
    acordes = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]   # Am F C G
    hz = lambda m: 440 * 2 ** ((m - 69) / 12)
    total_beats = int((dur + 1.5) / beat)
    rng = np.random.default_rng(11)
    for b in range(total_beats):
        i0 = int(b * beat * sr)
        # bombo en cada tiempo
        L = int(0.25 * sr)
        tt = np.arange(min(L, n - i0)) / sr
        out[i0:i0 + len(tt)] += 0.55 * np.sin(2 * np.pi * (50 + 90 * np.exp(-tt * 30)) * tt) * np.exp(-tt * 9)
        # palmada en 2 y 4
        if b % 2 == 1:
            L = int(0.18 * sr)
            tt = np.arange(min(L, n - i0)) / sr
            out[i0:i0 + len(tt)] += 0.18 * rng.standard_normal(len(tt)) * np.exp(-tt * 22)
        # charles en corcheas
        for k in (0, 0.5):
            j = int((b + k) * beat * sr)
            L = int(0.05 * sr)
            if j + L < n:
                out[j:j + L] += 0.06 * rng.standard_normal(L) * np.exp(-np.arange(L) / sr * 80)
    compas = 4 * beat
    for c in range(int((dur + 1.5) / compas) + 1):
        a = acordes[c % 4]
        i0, i1 = int(c * compas * sr), min(n, int((c + 1) * compas * sr))
        tt = t[i0:i1] - t[i0]
        env = np.minimum(1, tt * 4) * np.minimum(1, (compas - tt) * 4)
        pad = sum(np.sin(2 * np.pi * hz(m) * tt) + 0.3 * np.sin(2 * np.pi * hz(m + 12) * tt) for m in a)
        bajo = np.sign(np.sin(2 * np.pi * hz(a[0] - 24) * tt)) * 0.5 + np.sin(2 * np.pi * hz(a[0] - 24) * tt)
        out[i0:i1] += env * (0.035 * pad + 0.09 * bajo * (np.sin(np.pi * 2 * tt / beat) > -0.2))
    fade = int(1.2 * sr)
    out[:fade] *= np.linspace(0, 1, fade)
    out[-fade:] *= np.linspace(1, 0, fade)
    out = (out / (np.abs(out).max() or 1) * 0.8 * 32767).astype(np.int16)
    with wave.open(str(salida), "w") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(out.tobytes())
    print("Musica: base original generada (sin copyright)")


# ---------- 5. Avatar pequeno ----------
def avatar_por_defecto(boca_abierta):
    a = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    d = ImageDraw.Draw(a)
    d.ellipse((60, 40, 452, 470), fill="#f2c9a0")
    d.ellipse((170, 190, 220, 250), fill="#1f2937"); d.ellipse((292, 190, 342, 250), fill="#1f2937")
    if boca_abierta:
        d.ellipse((205, 320, 307, 410), fill="#7f1d1d")
    else:
        d.arc((195, 300, 317, 380), 20, 160, fill="#1f2937", width=10)
    return a


def avatar_circular(img, tam, marca):
    """Recorta el avatar en circulo con fondo y anillo del color del canal."""
    img = img.convert("RGBA")
    lado = min(img.size)
    img = img.crop(((img.width - lado) // 2, (img.height - lado) // 2,
                    (img.width + lado) // 2, (img.height + lado) // 2)).resize((tam, tam), Image.LANCZOS)
    base = Image.new("RGBA", (tam, tam), marca["color_primario"])
    base.alpha_composite(img)
    masc = Image.new("L", (tam, tam), 0)
    ImageDraw.Draw(masc).ellipse((0, 0, tam - 1, tam - 1), fill=255)
    borde = 10
    out = Image.new("RGBA", (tam + 2 * borde, tam + 2 * borde), (0, 0, 0, 0))
    ImageDraw.Draw(out).ellipse((0, 0, out.width - 1, out.height - 1), fill=marca["color_resaltado"])
    out.paste(base, (borde, borde), masc)
    return out


def cargar_avatar(marca, tam=210):
    imgs = sorted(p for p in (RAIZ / "assets").glob("*") if p.suffix.lower() in IMG_EXT)
    cerr = next((p for p in imgs if "cerrad" in p.name.lower()), imgs[0] if imgs else None)
    abie = next((p for p in imgs if "abiert" in p.name.lower()), next((p for p in imgs if p != cerr), cerr))
    if not cerr:
        a, b = avatar_por_defecto(False), avatar_por_defecto(True)
    else:
        print("Avatar:", cerr.name, "/", abie.name)
        a, b = Image.open(cerr), Image.open(abie)
    return {"cerrada": avatar_circular(a, tam, marca), "abierta": avatar_circular(b, tam, marca)}


VID_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}


GESTOS = ("neutral", "asentir", "sorpresa", "sonrisa", "serio", "senalar", "pregunta", "emocion")
W2L_FPS = 25
W2L_LADO = 480


def clips_gestos():
    """Tus clips de gestos del estudio: gestos/<gesto>.mp4 y las tomas extra gestos/<gesto>__<n>.mp4.
    Devuelve {toma: ruta}; el gesto de cada toma es toma.split("__")[0]."""
    d = RAIZ / "gestos"
    if not d.is_dir():
        return {}
    return {p.stem: p for p in sorted(d.iterdir()) if p.suffix.lower() in VID_EXT and p.stem.split("__")[0] in GESTOS}


def agrupar_tomas(tomas_ids, analisis):
    """{gesto: [tomas]} con las mejores primero (mas segundos utiles). Si un gesto tiene alguna toma
    buena, las que hay que regrabar no se usan."""
    grupos = {}
    for t in tomas_ids:
        grupos.setdefault(t.split("__")[0], []).append(t)
    for g, ts in grupos.items():
        ts.sort(key=lambda t: -float((analisis.get(t) or {}).get("util_s", 0) or 0))
        buenas = [t for t in ts if (analisis.get(t) or {}).get("estado") not in ("regrabar", "ilegible")]
        if buenas and len(buenas) < len(ts):
            print(f"  {g}: se dejan de lado {len(ts) - len(buenas)} toma(s) con poca boca tranquila")
            grupos[g] = buenas
    return grupos


def elegir_gestos(palabras, dur, disponibles):
    """Reparte el video en tramos (una frase cada uno) y elige el gesto que va con lo que se dice:
    sorpresa en el gancho, pregunta con '?', emocion con '!' o un golazo, serio con una lesion,
    sonrisa en el cierre, y neutral/asentir/senalar para contar la noticia. Devuelve [(gesto, ini, fin)]."""
    def hay(g):
        return g if g in disponibles else None

    def primero(*gs):
        for g in gs:
            if hay(g):
                return g
        return next(iter(disponibles))

    frases = []
    if palabras:
        ini = 0.0
        actual = []
        for k, (p, a, b) in enumerate(palabras):
            actual.append(p)
            fin_frase = p.endswith((".", "!", "?", "…", ":", ";")) or k == len(palabras) - 1
            if fin_frase and (b - ini >= 1.6 or k == len(palabras) - 1):
                frases.append([" ".join(actual), ini, b])
                ini, actual = b, []
        if frases:
            frases[0][1] = 0.0
            frases[-1][2] = max(frases[-1][2], dur)
            for k in range(1, len(frases)):        # sin huecos entre tramos
                frases[k][1] = frases[k - 1][2]
    if not frases:
        t = 0.0
        while t < dur:
            frases.append(["", t, min(dur, t + 5.0)])
            t += 5.0

    relleno = [g for g in ("neutral", "asentir", "senalar", "neutral", "sonrisa") if hay(g)] or list(disponibles)
    tramos, r = [], 0
    for k, (texto, a, b) in enumerate(frases):
        f = sin_tildes(texto)
        if k == 0 and texto:
            g = primero("sorpresa", "emocion", "neutral")
        elif k == len(frases) - 1 and texto and any(w in f for w in ("sigueme", "siguenos", "comenta", "nos vemos", "suscrib")):
            g = primero("sonrisa", "asentir", "neutral")
        elif "?" in texto:
            g = primero("pregunta", "neutral")
        elif any(w in f for w in PAL_SERIO):
            g = primero("serio", "neutral")
        elif "!" in texto or any(w in f for w in PAL_EMOCION):
            g = primero("emocion", "sonrisa", "sorpresa", "neutral")
        elif re.search(r"\d", texto) or any(w in f for w in ("segun", "este ", "esta ", "aqui")):
            g = primero("senalar", "asentir", "neutral")
        else:
            g = relleno[r % len(relleno)]
            r += 1
        if tramos and tramos[-1][0] == g and len(disponibles) > 1:     # no repetir el mismo gesto seguido
            g = next((x for x in relleno + list(disponibles) if x != g), g)
        if b - a > 8.0:                                                 # frase larga: dos gestos
            m = (a + b) / 2
            otro = next((x for x in relleno + list(disponibles) if x != g), g)
            tramos += [(g, a, m), (otro, m, b)]
        else:
            tramos.append((g, a, b))
    return tramos


def normalizar_clip(clip, cache):
    """Clip cuadrado, 25 fps y 480x480 (lo que espera Wav2Lip). Se guarda en la cache."""
    import hashlib
    huella = hashlib.md5(clip.read_bytes()).hexdigest()[:12]
    dst = cache / f"norm-{huella}.mp4"
    if not dst.exists() or dst.stat().st_size < 10000:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(clip), "-an",
                        "-vf", f"fps={W2L_FPS},crop='min(iw,ih)':'min(iw,ih)',scale={W2L_LADO}:{W2L_LADO}:flags=lanczos,format=yuv420p",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", str(dst)], check=True)
    return dst, huella


def cajas_de_clip(norm, huella, w2l, cache, tmp, cajas_mp=None):
    """Caja de la cara en cada cuadro del clip, guardada en la cache. Usa las de MediaPipe (segundos)
    si el analisis las trae; si no, la deteccion de Wav2Lip (muy lenta en CPU)."""
    npy = cache / (f"caras-{huella}.npy" if CAJA == "v1" else f"caras-{huella}-{CAJA}.npy")
    n = contar_cuadros(norm)
    if npy.exists():
        cajas = np.load(npy)
        if len(cajas) >= n:
            return cajas[:n]
    if cajas_mp and len(cajas_mp) >= n:
        cajas = np.array(cajas_mp[:n], dtype=int)
        np.save(npy, cajas)
        return cajas
    silencio = tmp / f"sil-{huella}.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-t", f"{n / W2L_FPS + 1.0:.2f}", str(silencio)], check=True)
    salida = (tmp / f"det-{huella}.mp4").resolve()
    r = subprocess.run([sys.executable, "inference.py", "--checkpoint_path", "checkpoints/wav2lip_gan.pth",
                        "--face", str(norm.resolve()), "--audio", str(silencio.resolve()), "--outfile", str(salida),
                        "--pads", "0", "15", "0", "0", "--nosmooth"],
                       cwd=w2l, env=dict(os.environ, W2L_CACHE=str(npy.resolve())),
                       capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not npy.exists():
        raise RuntimeError("no se detecto la cara: " + (r.stderr or r.stdout)[-400:])
    cajas = np.load(npy)
    if len(cajas) < n:
        raise RuntimeError(f"cara detectada en {len(cajas)} de {n} cuadros")
    return cajas[:n]


def dibujar_caja(video, cajas, destino):
    """Prueba: un cuadro del clip con la caja que recibe Wav2Lip y su linea media (de ahi para abajo se redibuja la boca)."""
    import cv2
    cap = cv2.VideoCapture(str(video)); ok, fr = cap.read(); cap.release()
    if not ok or len(cajas) == 0:
        return
    x1, y1, x2, y2 = [int(v) for v in cajas[0]]
    cv2.rectangle(fr, (x1, y1), (x2, y2), (0, 255, 0), 2)
    cv2.line(fr, (x1, (y1 + y2) // 2), (x2, (y1 + y2) // 2), (0, 0, 255), 2)
    cv2.imwrite(str(destino), fr)


def contar_cuadros(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                        "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True)
    try:
        return int(r.stdout.strip().split(",")[0])
    except ValueError:
        return 0


ANALISIS_VERSION = 3
# caja de la cara: "v2" la centra en la punta de la nariz (como la deteccion con la que se entreno Wav2Lip)
CAJA = os.environ.get("CAJA") or "v2"
VOZ_CFG = float(os.environ.get("VOZ_CFG") or "0.6")             # elegido en la prueba C (6 dic 2026)
VOZ_TONO = float(os.environ.get("VOZ_TONO") or "-1.0")          # semitonos: voz un poco mas gruesa
VOZ_RAPIDEZ = float(os.environ.get("VOZ_RAPIDEZ") or "1.08")    # un poco mas rapida que tu ritmo medido
PRUEBA = os.environ.get("PRUEBA", "")
BLOQUES_VOZ = []                       # por bloque de voz: texto, inicio, fin y palabras que oyo el juez
VOZ_FACTOR = 1.0                       # aceleracion final aplicada a la voz (atempo)


def analizar_clips(normas, cache, hoja=None):
    """Mira tus clips cuadro por cuadro (scripts/analizar_gestos.py con MediaPipe, en su propio entorno
    MP_PYTHON) y devuelve {gesto: informe} con los tramos de boca tranquila. Guarda cada informe en la
    cache por huella del clip, asi solo se analiza un clip nuevo. Si algo falla devuelve {} y se usa el clip entero."""
    py, modelo = os.environ.get("MP_PYTHON"), os.environ.get("MP_MODELO")
    if not py or not modelo or not Path(py).exists() or not Path(modelo).exists():
        print("Analisis de gestos no disponible (falta MP_PYTHON o MP_MODELO): se usa cada clip entero")
        return {}
    informe, faltan = {}, []
    for g, (norm, huella) in normas.items():
        j = cache / f"analisis-{huella}-v{ANALISIS_VERSION}.json"
        if j.exists() and not hoja:
            try:
                informe[g] = json.loads(j.read_text(encoding="utf-8"))
                continue
            except ValueError:
                pass
        faltan.append(g)
    if faltan:
        salida = cache / "analisis-tmp.json"
        cmd = [py, "-I", str(RAIZ / "scripts" / "analizar_gestos.py"), "--modelo", modelo, "--salida", str(salida),
               "--nombres", ",".join(faltan)] + [str(normas[g][0]) for g in faltan]
        if hoja:
            cmd += ["--hoja", str(hoja)]
        t0 = time.time()
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        for linea in r.stderr.splitlines():
            if "útil" in linea:
                print("  " + linea)
        if r.returncode != 0 or not salida.exists():
            print("Analisis de gestos fallo:", r.stderr[-800:])
            return informe
        nuevos = json.loads(salida.read_text(encoding="utf-8"))
        for g, inf in nuevos.items():
            informe[g] = inf
            (cache / f"analisis-{normas[g][1]}-v{ANALISIS_VERSION}.json").write_text(json.dumps(inf, ensure_ascii=False), encoding="utf-8")
        print(f"Gestos analizados ({time.time() - t0:.0f} s)")
    return informe


def armar_base_gestos(tramos, clips, cajas, salida, rangos=None, tomas=None):
    """Une los gestos en un solo video (25 fps) del largo de la voz. Si hay analisis, cada tramo usa
    solo las partes del clip con la boca tranquila (rangos[gesto] = [[ini, fin], ...] en cuadros),
    alternando entre ellas para no repetir siempre lo mismo; si dura mas, va y vuelve (sin saltos).
    Devuelve las cajas de la cara de cada cuadro, ya suavizadas, para que Wav2Lip no tenga que buscarla otra vez."""
    rangos = rangos or {}
    tomas = tomas or {g: [g] for g in clips}
    uso = {}
    lectura = {}
    import cv2
    out = cv2.VideoWriter(str(salida), cv2.VideoWriter_fourcc(*"mp4v"), W2L_FPS, (W2L_LADO, W2L_LADO))
    todas = []
    for g, a, b in tramos:
        n = max(1, round(b * W2L_FPS) - round(a * W2L_FPS))
        # candidatos: (toma, ini, fin, puntaje) de todas las tomas del gesto, el mejor primero;
        # cada vez que el gesto vuelve a salir se usa el siguiente (otra toma u otro tramo)
        cands = []
        for t in tomas.get(g, [g]):
            rs = [r for r in rangos.get(t, []) if int(r[1]) - int(r[0]) >= 8]
            cands += [(t, int(r[0]), int(r[1]), float(r[2]) if len(r) > 2 else 0.0) for r in rs] or [(t, 0, None, 0.0)]
        cands.sort(key=lambda c: -c[3])
        t, x, y, _ = cands[uso.get(g, 0) % len(cands)]
        uso[g] = uso.get(g, 0) + 1
        if t not in lectura:
            cap = cv2.VideoCapture(str(clips[t]))
            cuadros = []
            while True:
                ok, fr = cap.read()
                if not ok:
                    break
                cuadros.append(fr)
            cap.release()
            lectura[t] = cuadros
        cuadros = lectura[t]
        m = min(len(cuadros), len(cajas[t]))
        if m == 0:
            continue
        x, y = max(0, x), m if y is None else min(m, y)
        base_idx = list(range(x, y)) if y - x >= 8 else list(range(m))
        ida = base_idx + base_idx[-2:0:-1] if len(base_idx) > 2 else base_idx
        idx = [ida[k % len(ida)] for k in range(n)]
        for k in idx:
            out.write(cuadros[k])
        c = cajas[t][idx].astype(float)
        if len(c) >= 5:                                   # suaviza el temblor de la caja de la cara
            ker = np.ones(5) / 5
            c = np.stack([np.convolve(np.pad(c[:, j], 2, mode="edge"), ker, mode="valid") for j in range(4)], axis=1)
        todas.append(c.round().astype(int))
    out.release()
    return np.concatenate(todas) if todas else None


def avatar_con_gestos(wav_path, voz16, tmp, w2l, palabras, dur):
    clips_orig = clips_gestos()
    if not clips_orig:
        return None
    cache = RAIZ / "wav2lip_cache"
    cache.mkdir(exist_ok=True)
    tmp = Path(tmp)
    clips, cajas, normas = {}, {}, {}
    t0 = time.time()
    for g, clip in clips_orig.items():
        try:
            normas[g] = normalizar_clip(clip, cache)
        except Exception as e:
            print(f"Gesto '{g}' ilegible:", repr(e)[:300])
    # primero el analisis (boca, facciones y caja de la cara con MediaPipe), luego las cajas para Wav2Lip
    rangos, analisis = {}, {}
    try:
        analisis = analizar_clips(normas, cache)
        rangos = {g: inf.get("tramos", []) for g, inf in analisis.items() if inf.get("tramos")}
        for g, inf in analisis.items():
            print(f"  {g}: {inf.get('estado')} - util {inf.get('util_s')} de {inf.get('total_s')} s")
    except Exception as e:
        print("Analisis de gestos no se pudo usar:", repr(e)[:300])
    for g, (norm, huella) in normas.items():
        try:
            cajas[g] = cajas_de_clip(norm, huella, w2l, cache, tmp, (analisis.get(g) or {}).get("cajas2" if CAJA == "v2" else "cajas"))
            if PRUEBA:
                dibujar_caja(norm, cajas[g], RAIZ / "build" / f"caja-{g}.jpg")
            clips[g] = norm
        except Exception as e:
            print(f"Gesto '{g}' descartado:", repr(e)[:300])
    if not clips:
        return None
    print(f"Gestos listos ({time.time() - t0:.0f} s):", ", ".join(clips))
    tomas = agrupar_tomas(list(clips), analisis)
    extra = sum(len(v) for v in tomas.values()) - len(tomas)
    if extra:
        print(f"Tomas extra en uso: {extra}")
    pesos = cargar_ajustes().get("pesos_gestos", {})
    evitar = [g for g in tomas if pesos.get(g, 1.0) < 0.55]
    elegibles = {g: v for g, v in tomas.items() if g not in evitar} or tomas
    if evitar:
        print("Gestos que marcaste que no van (se evitan):", ", ".join(evitar))
    tramos = elegir_gestos(palabras, dur, elegibles)
    GESTOS_META[:] = [[g, round(a, 2), round(b, 2)] for g, a, b in tramos]
    print("Gestos del video:", " | ".join(f"{g} {a:.1f}-{b:.1f}" for g, a, b in tramos))
    base = (tmp / "base_gestos.mp4").resolve()
    cajas_base = armar_base_gestos(tramos, clips, cajas, base, rangos, tomas)
    if cajas_base is None:
        return None
    npy = (tmp / "caras-base.npy").resolve()
    np.save(npy, cajas_base)
    salida = (tmp / "avatar_sync.mp4").resolve()
    t0 = time.time()
    r = subprocess.run([sys.executable, "inference.py", "--checkpoint_path", "checkpoints/wav2lip_gan.pth",
                        "--face", str(base), "--audio", str(voz16), "--outfile", str(salida),
                        "--pads", "0", "15", "0", "0"],
                       cwd=w2l, env=dict(os.environ, W2L_CACHE=str(npy)), capture_output=True, text=True, timeout=2400)
    if r.returncode != 0 or not salida.exists() or salida.stat().st_size < 10000:
        print("Wav2Lip con gestos fallo:\n", (r.stderr or r.stdout)[-1500:])
        return None
    print(f"Avatar: {len(set(g for g, _, _ in tramos))} gestos con labios sincronizados ({time.time() - t0:.0f} s)")
    return salida


def avatar_sincronizado(wav_path, tmp, palabras=None):
    """Tu cara con la boca movida segun la voz (Wav2Lip). Si grabaste gestos en el estudio, cambia de
    gesto en cada frase; si no, usa el clip de avatar/. Devuelve la ruta del video o None si algo falla
    (en ese caso se usa el avatar de imagenes)."""
    w2l = Path(os.environ.get("WAV2LIP_DIR", RAIZ / "wav2lip")).resolve()
    if not (w2l / "checkpoints" / "wav2lip_gan.pth").exists():
        print("Avatar en video: falta Wav2Lip, se usa el avatar de imagenes")
        return None
    voz16 = (Path(tmp) / "voz16k.wav").resolve()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path), "-ac", "1", "-ar", "16000",
                    str(voz16)], check=True)
    try:
        sync = avatar_con_gestos(wav_path, voz16, tmp, w2l, palabras, duracion_wav(voz16))
        if sync:
            return sync
    except Exception as e:
        print("Gestos no disponibles, se usa el clip de avatar/:", repr(e)[:300])
    clips = sorted(p for p in (RAIZ / "avatar").glob("*") if p.suffix.lower() in VID_EXT)
    if not clips:
        return None
    salida = (Path(tmp) / "avatar_sync.mp4").resolve()
    try:
        import hashlib
        huella = hashlib.md5(clips[0].read_bytes()).hexdigest()[:12]
        cache = RAIZ / "wav2lip_cache"
        cache.mkdir(exist_ok=True)
        entorno = dict(os.environ, W2L_CACHE=str((cache / f"caras-{huella}.npy").resolve()))
        t0 = time.time()
        r = subprocess.run([sys.executable, "inference.py", "--checkpoint_path", "checkpoints/wav2lip_gan.pth",
                            "--face", str(clips[0].resolve()), "--audio", str(voz16), "--outfile", str(salida),
                            "--pads", "0", "15", "0", "0", "--nosmooth"],
                           cwd=w2l, env=entorno, capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 or not salida.exists() or salida.stat().st_size < 10000:
            print("Wav2Lip fallo, se usa el avatar de imagenes:\n", (r.stderr or r.stdout)[-1500:])
            return None
        print(f"Avatar: {clips[0].name} con labios sincronizados ({time.time() - t0:.0f} s)")
        return salida
    except Exception as e:
        print("Wav2Lip fallo, se usa el avatar de imagenes:", repr(e)[:300])
        return None


class AvatarVideo:
    """Lee el video sincronizado cuadro a cuadro (30 fps) y lo entrega recortado en circulo."""

    def __init__(self, ruta, tam, marca):
        self.tam, self.marca, self.ultimo = tam, marca, None
        self.proc = subprocess.Popen(
            ["ffmpeg", "-loglevel", "error", "-i", str(ruta), "-an", "-vf",
             f"fps={FPS},crop='min(iw,ih)':'min(iw,ih)',scale={tam}:{tam}:flags=lanczos",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)

    def siguiente(self):
        n = self.tam * self.tam * 3
        datos = self.proc.stdout.read(n) if self.proc else b""
        if len(datos) == n:
            img = Image.frombytes("RGB", (self.tam, self.tam), datos)
            self.ultimo = avatar_circular(img, self.tam, self.marca)
        return self.ultimo

    def cerrar(self):
        if self.proc:
            self.proc.stdout.close()
            self.proc.wait()
            self.proc = None


# ---------- 6. Utilidades de dibujo ----------
def hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def envolver(draw, texto, fuente, ancho):
    lineas, linea = [], ""
    for p in texto.split():
        prueba = (linea + " " + p).strip()
        if draw.textlength(prueba, font=fuente) <= ancho:
            linea = prueba
        else:
            if linea:
                lineas.append(linea)
            linea = p
    if linea:
        lineas.append(linea)
    return lineas


def esquinas_redondas(img, r):
    masc = Image.new("L", img.size, 0)
    ImageDraw.Draw(masc).rounded_rectangle((0, 0, img.width - 1, img.height - 1), r, fill=255)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), masc)
    return out


def sombra(tam, r, radio=30, alfa=160):
    s = Image.new("RGBA", (tam[0] + 4 * radio, tam[1] + 4 * radio), (0, 0, 0, 0))
    ImageDraw.Draw(s).rounded_rectangle((2 * radio, 2 * radio, 2 * radio + tam[0], 2 * radio + tam[1]), r, fill=(0, 0, 0, alfa))
    return s.filter(ImageFilter.GaussianBlur(radio))


def leer_volumen(wav_path):
    with wave.open(str(wav_path)) as w:
        sr, n = w.getframerate(), w.getnframes()
        datos = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32)
        if w.getnchannels() > 1:
            datos = datos.reshape(-1, w.getnchannels()).mean(axis=1)
    por = sr // FPS
    total = len(datos) // por
    rms = np.array([np.sqrt(np.mean(datos[i * por:(i + 1) * por] ** 2)) for i in range(total)])
    return rms / (rms.max() or 1), len(datos) / sr


# ---------- 7. Render ----------
# Disposicion (1080x1920). Todo lo importante queda entre y=80 y y=1450 y lejos del borde
# derecho, porque abajo y a la derecha YouTube/TikTok/Instagram ponen sus botones y textos.
TOP_Y = 90                      # cabecera: marca + titular
IMG_X, IMG_Y, IMG_W, IMG_H = 60, 430, 960, 720     # imagen principal (se ajusta bajo el titular)
AV_TAM = 210                    # avatar de imagenes, en la esquina inferior izquierda de la imagen
AV_VID = 300                    # avatar en video (tu cara real): mas grande para que se vea el gesto


NUMEROS = {"uno", "dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "once", "doce",
           "veinte", "treinta", "cuarenta", "cincuenta", "cien", "ciento", "mil", "millones", "primer", "primero",
           "segundo", "tercero", "triplete", "doblete", "récord", "record", "histórico", "historico"}


def destacada(p, inicio_frase=False):
    """Nombres propios, cifras y palabras de dato fuerte: van en color en los subtitulos."""
    limpio = re.sub(r"[^\wáéíóúñü]", "", p, flags=re.I)
    if not limpio:
        return False
    if any(c.isdigit() for c in limpio) or limpio.lower() in NUMEROS:
        return True
    return limpio[0].isupper() and len(limpio) > 2 and not inicio_frase


def capa_fija(guion, marca):
    """Cabecera (marca + titular) y placa del avatar: no cambian durante el video."""
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(capa)
    ac, prim = marca["color_resaltado"], marca["color_primario"]
    # pastilla de marca con balon
    nombre = marca["nombre_canal"].upper()
    f_m = F(40)
    ancho = int(d.textlength(nombre, font=f_m)) + 110
    d.rounded_rectangle((60, TOP_Y, 60 + ancho, TOP_Y + 70), 35, fill=prim)
    cx, cy, r = 60 + 38, TOP_Y + 35, 22
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill="#ffffff")
    pent = [(cx + 9 * math.cos(math.radians(a - 90)), cy + 9 * math.sin(math.radians(a - 90))) for a in range(0, 360, 72)]
    d.polygon(pent, fill="#111111")
    for a in range(0, 360, 72):
        x0, y0 = cx + 9 * math.cos(math.radians(a - 90)), cy + 9 * math.sin(math.radians(a - 90))
        d.line((x0, y0, cx + 21 * math.cos(math.radians(a - 90)), cy + 21 * math.sin(math.radians(a - 90))), fill="#111111", width=3)
    d.text((60 + 75, TOP_Y + 13), nombre, font=f_m, fill="#ffffff")
    # titular
    f_t = F(64)
    lineas = envolver(d, guion["titular"].upper(), f_t, W - 170)[:3]
    while len(envolver(d, guion["titular"].upper(), f_t, W - 170)) > 3 and f_t.size > 44:
        f_t = F(f_t.size - 4)
        lineas = envolver(d, guion["titular"].upper(), f_t, W - 170)[:3]
    alto_l = f_t.size + 14
    y0 = TOP_Y + 100
    caja_h = 40 + alto_l * len(lineas)
    d.rounded_rectangle((60, y0, W - 60, y0 + caja_h), 24, fill=(0, 0, 0, 170))
    d.rounded_rectangle((60, y0, 74, y0 + caja_h), 7, fill=ac)
    for i, l in enumerate(lineas):
        d.text((100, y0 + 20 + i * alto_l), l, font=f_t, fill="#ffffff")
    return capa, y0 + caja_h


def render(guion, wav_path, salida_mp4, tmp):
    marca = cargar_marca()
    ac = marca["color_resaltado"]
    vol, dur = leer_volumen(wav_path)
    palabras = tiempos_palabras(wav_path, guion["texto"], dur)
    fin_gancho = 0
    if guion.get("gancho"):
        fin_gancho = palabras[min(len(guion["gancho"].split()), len(palabras)) - 1][2]

    imgs = imagenes_noticia(guion, tmp)
    plan = tiempos_imagenes(imgs, palabras, dur)          # [(imagen, segundo en que entra)]
    imgs = [imgs[i] for i, _ in plan]
    inicios_img = [t for _, t in plan] + [dur]
    n_img = len(imgs)
    print("Imagenes en el video:", " | ".join(f"{t:.1f}s {d.split(' -> ')[0]}" for (_, _, d, _), t in zip(imgs, inicios_img)))
    hoja_contactos(imgs, Path(salida_mp4).with_name(Path(salida_mp4).stem + "-imagenes.jpg"))
    tarjetas, fondos, creditos = [], [], []
    for img, cred, _, _ in imgs:
        g = cubrir(img, int(IMG_W * 1.1), int(IMG_H * 1.1))       # margen para el zoom
        tarjetas.append(g)
        f = cubrir(img, W // 4, H // 4).filter(ImageFilter.GaussianBlur(6)).resize((W, H), Image.BILINEAR)
        f = Image.blend(f, Image.new("RGB", (W, H), marca["color_oscuro"]), 0.62)
        fondos.append(f.convert("RGBA"))
        creditos.append(cred)

    fija, fin_cabecera = capa_fija(guion, marca)
    global IMG_Y
    IMG_Y = max(IMG_Y, fin_cabecera + 40)
    sombra_img = sombra((IMG_W, IMG_H), 34)
    sub_y = IMG_Y + IMG_H + 95
    avatar = cargar_avatar(marca)
    av_video, tam_av = None, AV_TAM
    sync = avatar_sincronizado(wav_path, tmp, palabras)
    if sync:
        av_video, tam_av = AvatarVideo(sync, AV_VID, marca), AV_VID
    av_x, av_y = 28, IMG_Y + IMG_H - tam_av + 10      # sobre la esquina inferior izquierda de la imagen
    f_sub, f_cred = F(80), F(22, False)
    grupos = [palabras[i:i + 3] for i in range(0, len(palabras), 3)]
    # nombres y cifras (una mayuscula al inicio de frase no cuenta como nombre)
    resaltar = {(p, ini) for k, (p, ini, _) in enumerate(palabras)
                if destacada(p, inicio_frase=(k == 0 or re.search(r"[.!?¡¿]$", palabras[k - 1][0]) or p[:1] in "¡¿"))}

    musica = tmp / "musica.wav"
    musica_fondo(dur, musica)
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav_path), "-i", str(musica),
           "-filter_complex",
           # musica baja (-20 dB aprox) y se agacha aun mas cuando hablas (sidechain), voz intacta
           "[1:a]aresample=44100,aformat=channel_layouts=stereo,asplit=2[voz][llave];"
           "[2:a]aresample=44100,aformat=channel_layouts=stereo,volume=0.13[mus];"
           "[mus][llave]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=350[musd];"
           "[voz][musd]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[a]",
           "-map", "0:v", "-map", "[a]",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(salida_mp4)]
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    total = int(dur * FPS)
    TRANS = 0.45
    for fr in range(total):
        t = fr / FPS
        idx = max(k for k in range(n_img) if inicios_img[k] <= t)
        local = t - inicios_img[idx]
        largo_img = max(1.0, inicios_img[idx + 1] - inicios_img[idx])
        if n_img > 1 and t >= dur - BUCLE and inicios_img[idx] < dur - BUCLE:
            # ultimo segundo y medio: vuelve la primera imagen, asi el final empalma con el inicio
            idx, local, largo_img = 0, t - (dur - BUCLE), BUCLE
        marco = fondos[idx].copy()

        # tarjeta de imagen con zoom lento (Ken Burns) y entrada suave
        z = 1.0 + 0.08 * (local / largo_img)
        g = tarjetas[idx]
        cw, ch = int(g.width / 1.1 / z * 1.0), int(g.height / 1.1 / z * 1.0)
        ox, oy = (g.width - cw) // 2, (g.height - ch) // 2
        tarjeta = g.crop((ox, oy, ox + cw, oy + ch)).resize((IMG_W, IMG_H), Image.BILINEAR)
        tarjeta = esquinas_redondas(tarjeta, 34)
        entrada = min(1.0, local / TRANS) if (idx > 0 or t >= dur - BUCLE) else 1.0
        dy = int((1 - entrada) * 60)
        marco.alpha_composite(sombra_img, (IMG_X - 60, IMG_Y - 60 + 18 + dy))
        if entrada < 1:
            tarjeta.putalpha(tarjeta.getchannel("A").point(lambda a: int(a * entrada)))
        marco.alpha_composite(tarjeta, (IMG_X, IMG_Y + dy))
        d = ImageDraw.Draw(marco)
        d.rounded_rectangle((IMG_X, IMG_Y + dy, IMG_X + IMG_W, IMG_Y + IMG_H + dy), 34, outline=ac, width=5)
        if creditos[idx]:
            cr = creditos[idx][:70]
            d.text((IMG_X + IMG_W - 18 - d.textlength(cr, font=f_cred), IMG_Y + 16 + dy), cr, font=f_cred,
                   fill=(255, 255, 255, 210), stroke_width=2, stroke_fill="#000000")
        # puntos de progreso de imagenes
        for k in range(n_img):
            x = W // 2 + 60 - (n_img * 26) // 2 + k * 26
            d.ellipse((x, IMG_Y + IMG_H + 22, x + 14, IMG_Y + IMG_H + 36), fill=ac if k == idx else (255, 255, 255, 90))

        marco.alpha_composite(fija)

        # barra de progreso superior
        d.rectangle((0, 0, int(W * t / dur), 10), fill=ac)
        # etiqueta EN VIVO durante el gancho
        if t < fin_gancho:
            f_v = F(28)
            x0 = W - 60 - 70 - int(d.textlength("ÚLTIMA HORA", font=f_v))
            d.rounded_rectangle((x0, TOP_Y + 8, W - 60, TOP_Y + 62), 27, fill="#dc2626")
            if int(t * 2) % 2 == 0:
                d.ellipse((x0 + 20, TOP_Y + 25, x0 + 40, TOP_Y + 45), fill="#ffffff")
            d.text((x0 + 52, TOP_Y + 18), "ÚLTIMA HORA", font=f_v, fill="#ffffff")

        # subtitulos: 3 palabras, la actual resaltada
        grupo = next((gr for gr in grupos if gr[0][1] - 0.05 <= t <= gr[-1][2] + 0.15), None)
        if grupo:
            texto = " ".join(p[0] for p in grupo).upper()
            fs = f_sub
            while d.textlength(texto + " ", font=fs) > W - 100 and fs.size > 44:
                fs = F(fs.size - 6)
            x = (W - d.textlength(texto, font=fs)) / 2
            for p, ini, fin in grupo:
                pal = p.upper() + " "
                ancho = d.textlength(p.upper(), font=fs)
                if ini - 0.03 <= t <= fin + 0.05:          # palabra que se dice: caja de color (estilo karaoke)
                    d.rounded_rectangle((x - 12, sub_y - 4, x + ancho + 12, sub_y + fs.size + 18), 18, fill=ac)
                    color = "#ffffff"
                else:                                       # nombres y cifras siempre resaltados
                    color = ac if (p, ini) in resaltar else "#ffffff"
                d.text((x, sub_y), pal, font=fs, fill=color, stroke_width=7, stroke_fill="#000000")
                x += d.textlength(pal, font=fs)

        # avatar que habla: tu video con labios sincronizados o, si no hay, las dos imagenes
        v = vol[min(fr, len(vol) - 1)] if len(vol) else 0
        av = av_video.siguiente() if av_video else None      # se avanza siempre, para no perder la sincronia
        if t >= fin_gancho:          # durante el gancho manda la imagen; tu cara aparece despues (fundido, sin tapar subtitulos)
            alfa = min(1.0, (t - fin_gancho) / 0.35)
            capa_av = av if av is not None else avatar["abierta" if v > 0.18 else "cerrada"]
            if alfa < 1:
                capa_av = capa_av.copy()
                capa_av.putalpha(capa_av.getchannel("A").point(lambda a: int(a * alfa)))
            marco.alpha_composite(capa_av, (av_x, av_y if av is not None else av_y - int(v * 10)))

        ff.stdin.write(marco.convert("RGB").tobytes())
    ff.stdin.close()
    if av_video:
        av_video.cerrar()
    if ff.wait() != 0:
        raise SystemExit("ffmpeg fallo al armar el video")


def armar_texto(guion):
    if "texto" not in guion:
        guion["texto"] = " ".join(guion[k].strip() for k in ("gancho", "desarrollo", "cierre"))
    n = len(guion["texto"].split())
    if not 65 <= n <= 105:
        print(f"AVISO: el guion tiene {n} palabras; para 25-40 s lo ideal es 70-100")
    return guion


def informe_gestos(carpeta):
    """Modo informe: analiza los clips de gestos/ y deja informe.json + informe.jpg en `carpeta`."""
    carpeta = Path(carpeta); carpeta.mkdir(parents=True, exist_ok=True)
    cache = RAIZ / "wav2lip_cache"; cache.mkdir(exist_ok=True)
    normas = {g: normalizar_clip(c, cache) for g, c in clips_gestos().items()}
    if not normas:
        raise SystemExit("No hay clips en gestos/")
    inf = analizar_clips(normas, cache, hoja=carpeta / "informe.jpg")
    if not inf:
        raise SystemExit("El analisis no devolvio resultados")
    resumen = {g: {k: v for k, v in i.items() if k not in ("serie", "cajas")} for g, i in inf.items()}
    (carpeta / "informe.json").write_text(json.dumps(resumen, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Informe:", carpeta / "informe.json")


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--informe-gestos":
        return informe_gestos(sys.argv[2] if len(sys.argv) > 2 else "salidas/informe-gestos")
    guion_path, carpeta_salida = Path(sys.argv[1]), Path(sys.argv[2])
    guion = armar_texto(json.loads(guion_path.read_text(encoding="utf-8")))
    carpeta_salida.mkdir(parents=True, exist_ok=True)
    tmp = carpeta_salida / "tmp"
    tmp.mkdir(exist_ok=True)
    wav = tmp / "voz.wav"
    if os.environ.get("AUDIO_DE_PRUEBA"):
        normalizar_y_ajustar(os.environ["AUDIO_DE_PRUEBA"], wav)
    else:
        generar_voz(guion["texto"], wav)
        guardar_dudosas(guion["id"])
    mp4 = carpeta_salida / f"{guion['id']}.mp4"
    render(guion, wav, mp4, tmp)
    # lo que se uso en este video, para aprender de tu calificacion
    meta = {"id": guion["id"], "fecha": time.strftime("%Y-%m-%d %H:%M"), "voz": VOZ_META, "gestos": GESTOS_META,
            "ajustes": {k: v for k, v in AJ.items() if k != "aplicadas"}}
    (carpeta_salida / f"{guion['id']}-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    portada_ms = int(1000 * min(1.2, max(0.5, PORTADA_S)))
    (carpeta_salida / f"{guion['id']}-portada.txt").write_text(str(portada_ms))
    print("LISTO", mp4)


if __name__ == "__main__":
    main()
