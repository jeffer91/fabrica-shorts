"""Aprende de tus calificaciones (estudio -> calificaciones/<video>.json) y deja:
  - aprendizaje/ajustes.json   lo que generar.py usa: velocidad, expresion, pausas, pesos de gestos
  - pronunciacion.json         las palabras que corregiste ("Qadsiah = Kadsía")
  - aprendizaje/resumen.json   lo aprendido, en palabras (se ve en el estudio, pestaña Calificar)

Cada calificacion se aprende una sola vez (queda en ajustes["aplicadas"]). La pronunciacion se aplica siempre.
Uso: python scripts/aprender.py
"""
import json, sys, time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
CAL = RAIZ / "calificaciones"
APR = RAIZ / "aprendizaje"
NOMBRES = {"neutral": "Neutral", "asentir": "Asentir", "sorpresa": "Sorpresa", "sonrisa": "Sonrisa", "serio": "Serio",
           "senalar": "Señalar", "pregunta": "Pregunta", "emocion": "Emoción"}
BASE = {"velocidad": 1.0, "exag": 0.0, "pausas": 1.0, "exag_auto": 0.0, "pesos_gestos": {}, "aplicadas": [], "estadisticas": {}}


def leer(p, defecto):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defecto


def meta_de_video(video):
    """salidas/<id>.json tiene la url del video; salidas/<id>-meta.json lo que se uso para hacerlo."""
    for f in (RAIZ / "salidas").glob("*.json"):
        if f.name.endswith("-meta.json"):
            continue
        d = leer(f, {})
        if isinstance(d, dict) and str(d.get("url", "")).endswith("/" + video):
            return leer(f.with_name(f.stem + "-meta.json"), {})
    return {}


def clamp(x, a, b):
    return max(a, min(b, x))


def aprender():
    aj = {**BASE, **leer(APR / "ajustes.json", {})}
    est = aj.setdefault("estadisticas", {})
    motivos = aj.setdefault("motivos", {})          # por que se movio cada ajuste (para el resumen)
    pron_file = RAIZ / "pronunciacion.json"
    pron = leer(pron_file, {})
    nuevas_pron, nuevas = [], 0
    for f in sorted(CAL.glob("*.json")) if CAL.is_dir() else []:
        c = leer(f, None)
        if not isinstance(c, dict):
            continue
        # pronunciacion: siempre (si la corriges otra vez, gana la ultima)
        for x in c.get("pronunciacion") or []:
            pal, suena = str(x.get("palabra", "")).strip(), str(x.get("suena", "")).strip()
            if pal and suena and len(pal) < 40 and len(suena) < 60 and pron.get(pal) != suena:
                pron[pal] = suena
                nuevas_pron.append(f"{pal} → {suena}")
        video = c.get("video") or (f.stem + ".mp4")
        if video in aj["aplicadas"]:
            continue
        aj["aplicadas"].append(video)
        nuevas += 1
        est["calificados"] = est.get("calificados", 0) + 1
        if c.get("general") == "si":
            est["gustaron"] = est.get("gustaron", 0) + 1
        # voz
        if c.get("velocidad") == "rapida":
            aj["velocidad"] = round(clamp(aj["velocidad"] * 0.96, 0.85, 1.15), 3); motivos["rapida"] = motivos.get("rapida", 0) + 1
        elif c.get("velocidad") == "lenta":
            aj["velocidad"] = round(clamp(aj["velocidad"] * 1.04, 0.85, 1.15), 3); motivos["lenta"] = motivos.get("lenta", 0) + 1
        if c.get("expresion") == "plana":
            aj["exag"] = round(clamp(aj["exag"] + 0.05, -0.2, 0.3), 3); motivos["plana"] = motivos.get("plana", 0) + 1
        elif c.get("expresion") == "exagerada":
            aj["exag"] = round(clamp(aj["exag"] - 0.05, -0.2, 0.3), 3); motivos["exagerada"] = motivos.get("exagerada", 0) + 1
        if c.get("pausas") == "cortas":
            aj["pausas"] = round(clamp(aj["pausas"] * 1.1, 0.6, 1.6), 3); motivos["pausas_cortas"] = motivos.get("pausas_cortas", 0) + 1
        elif c.get("pausas") == "largas":
            aj["pausas"] = round(clamp(aj["pausas"] * 0.9, 0.6, 1.6), 3); motivos["pausas_largas"] = motivos.get("pausas_largas", 0) + 1
        for k, v in (("suena_a_mi", "no"), ("boca", "no"), ("boca", "a_veces"), ("imagenes", "no")):
            if c.get(k) == v:
                est[f"{k}_{v}"] = est.get(f"{k}_{v}", 0) + 1
        # gestos: los que marcaste bajan de peso; si dijiste que iban bien, los usados se recuperan
        pesos = aj.setdefault("pesos_gestos", {})
        malos = [g for g in c.get("gestos_malos") or [] if g in NOMBRES]
        for g in malos:
            pesos[g] = round(max(0.3, pesos.get(g, 1.0) * 0.75), 3)
            motivos["gesto_" + g] = motivos.get("gesto_" + g, 0) + 1
        if c.get("gestos") == "si":
            usados = {t[0] for t in (meta_de_video(video).get("gestos") or [])}
            for g in usados:
                if g in pesos:
                    pesos[g] = round(min(1.0, pesos[g] + 0.1), 3)
        if c.get("comentario"):
            aj.setdefault("comentarios", []).append({"video": video, "texto": c["comentario"][:500]})
            aj["comentarios"] = aj["comentarios"][-30:]
    APR.mkdir(exist_ok=True)
    (APR / "ajustes.json").write_text(json.dumps(aj, ensure_ascii=False, indent=1), encoding="utf-8")
    if nuevas_pron:
        pron_file.write_text(json.dumps(pron, ensure_ascii=False, indent=2), encoding="utf-8")
    if nuevas_pron:
        aj.setdefault("pron_aprendida", [])
        aj["pron_aprendida"] = (aj["pron_aprendida"] + nuevas_pron)[-40:]
        (APR / "ajustes.json").write_text(json.dumps(aj, ensure_ascii=False, indent=1), encoding="utf-8")
    resumen(aj)
    print(f"Aprendizaje: {nuevas} calificacion(es) nueva(s), {len(nuevas_pron)} palabra(s) de pronunciacion")
    return aj


def veces(n):
    return f"{n} video" + ("s" if n != 1 else "")


def resumen(aj):
    L = []
    est, mot = aj.get("estadisticas", {}), aj.get("motivos", {})
    n = est.get("calificados", 0)
    L.append(f"Calificaste {veces(n)}" + (f": te gustaron {est.get('gustaron', 0)}." if n else ". Califica tus videos para que la fábrica aprenda."))
    try:
        import voz_perfil
        p = leer(APR / "perfil_voz.json", None)
        L += ["Tu voz: " + x for x in voz_perfil.describir(p)]
    except Exception:
        pass
    v = aj.get("velocidad", 1.0)
    if abs(v - 1) > 0.001:
        L.append(f"Velocidad de la voz: {abs(v - 1) * 100:.0f}% más {'lenta' if v < 1 else 'rápida'} "
                 f"(marcaste «muy rápida» en {veces(mot.get('rapida', 0))} y «muy lenta» en {veces(mot.get('lenta', 0))}).")
    e = aj.get("exag", 0.0)
    if abs(e) > 0.001:
        L.append(f"Expresión de la voz: {'más expresiva' if e > 0 else 'más calmada'} ({e:+.2f}) "
                 f"(«plana» en {veces(mot.get('plana', 0))}, «exagerada» en {veces(mot.get('exagerada', 0))}).")
    ea = aj.get("exag_auto", 0.0)
    if abs(ea) > 0.001:
        L.append(f"Comparando la voz generada con tu voz real, la fábrica ajustó sola la expresión: {ea:+.2f}.")
    pa = aj.get("pausas", 1.0)
    if abs(pa - 1) > 0.001:
        L.append(f"Pausas: {abs(pa - 1) * 100:.0f}% más {'largas' if pa > 1 else 'cortas'}.")
    evit = [g for g, w in aj.get("pesos_gestos", {}).items() if w < 0.55]
    bajos = [g for g, w in aj.get("pesos_gestos", {}).items() if 0.55 <= w < 1]
    if evit:
        L.append("Gestos que ya no se usan: " + ", ".join(f"{NOMBRES.get(g, g)} (marcado en {veces(mot.get('gesto_' + g, 0))})" for g in evit) + ".")
    if bajos:
        L.append("Gestos en observación: " + ", ".join(NOMBRES.get(g, g) for g in bajos) + ".")
    if aj.get("pron_aprendida"):
        L.append("Pronunciación aprendida: " + ", ".join(aj["pron_aprendida"][-12:]) + ".")
    if est.get("boca_no", 0) + est.get("boca_a_veces", 0):
        L.append(f"La boca no coincidió en {veces(est.get('boca_no', 0) + est.get('boca_a_veces', 0))}: "
                 "eso mejora de verdad en la fase de entrenamiento (fase 4).")
    if est.get("suena_a_mi_no", 0):
        L.append(f"La voz no sonó a ti en {veces(est['suena_a_mi_no'])}: graba «Habla a cámara» para darle más de tu voz.")
    if est.get("imagenes_no", 0):
        L.append(f"Imágenes equivocadas en {veces(est['imagenes_no'])}: Claude revisa la hoja de imágenes antes de publicar.")
    h = (APR / "historial.jsonl")
    if h.exists():
        try:
            ult = json.loads(h.read_text(encoding="utf-8").strip().splitlines()[-1])
            g, p = ult.get("generada", {}), ult.get("perfil", {})
            if g.get("palabras_seg") and p.get("palabras_seg"):
                L.append(f"Último video: la voz generada iba a {g['palabras_seg']} palabras/s y tú hablas a {p['palabras_seg']}; "
                         f"se ajustó la velocidad x{ult.get('tempo', 1):.2f}.")
        except (ValueError, IndexError):
            pass
    (APR / "resumen.json").write_text(json.dumps({"fecha": time.strftime("%Y-%m-%d %H:%M"), "lineas": L}, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    for l in L:
        print(" -", l)


if __name__ == "__main__":
    aprender()
