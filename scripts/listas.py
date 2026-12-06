"""Agrega solo los videos del canal a sus listas de reproduccion de YouTube.

Corre en GitHub Actions (workflow "Agregar a listas") cada 2 horas, despues de que Metricool publica.
Necesita los secretos YT_CLIENT_ID, YT_CLIENT_SECRET y YT_REFRESH_TOKEN (permiso "youtube").

- listas/reglas.json: para cada lista, las palabras que la activan y el tipo de video (short, largo o todos).
  Si no existe, se crea a partir de los nombres de las listas y esa primera vez NO se agrega nada
  (solo se deja la propuesta en listas/propuesta.md para revisarla).
- listas/estado.json: videos ya procesados (para no repetir ni gastar cuota).
"""
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
CARPETA = RAIZ / "listas"
REGLAS = CARPETA / "reglas.json"
ESTADO = CARPETA / "estado.json"
PROPUESTA = CARPETA / "propuesta.md"
API = "https://www.googleapis.com/youtube/v3"
VACIAS = {"de", "del", "la", "el", "los", "las", "y", "en", "a", "con", "por", "para", "un", "una", "lo", "al",
          "mas", "sus", "su", "the", "of", "and", "videos", "video", "lista", "11", "records", "futbol", "mejores"}
ALIAS = {"barcelona": ["barca"], "madrid": ["real madrid"], "mundial": ["world cup", "copa del mundo"],
         "champions": ["champions league"], "seleccion": ["tri", "la tri"], "ecuador": ["ecuatoriano", "ecuatoriana"],
         "cristiano": ["cr7"], "messi": ["leo messi"]}
SHORT_MAX_S = 75          # nuestros shorts duran 25-45 s; los largos ~3 min


def norm(s):
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if c.isalnum() or c == " ")


def token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_CLIENT_ID"], "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": os.environ["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"}, timeout=30)
    if not r.ok:
        sys.exit(f"No se pudo obtener el permiso de YouTube ({r.status_code}): {r.text[:300]}")
    return r.json()["access_token"]


class YT:
    def __init__(self):
        self.h = {"Authorization": f"Bearer {token()}"}

    def get(self, ruta, **params):
        r = requests.get(f"{API}/{ruta}", headers=self.h, params=params, timeout=30)
        if not r.ok:
            sys.exit(f"YouTube {ruta} {r.status_code}: {r.text[:300]}")
        return r.json()

    def todo(self, ruta, **params):
        items, tok = [], None
        while True:
            d = self.get(ruta, maxResults=50, **params, **({"pageToken": tok} if tok else {}))
            items += d.get("items", [])
            tok = d.get("nextPageToken")
            if not tok:
                return items

    def agregar(self, lista, video):
        r = requests.post(f"{API}/playlistItems", headers=self.h, params={"part": "snippet"}, timeout=30,
                          json={"snippet": {"playlistId": lista, "resourceId": {"kind": "youtube#video", "videoId": video}}})
        return r.ok, r.text[:200]


def duracion_s(iso):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    h, mi, s = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + s


def reglas_iniciales(listas):
    reglas = {}
    for l in listas:
        titulo = l["snippet"]["title"]
        t = norm(titulo)
        tipo = "short" if "short" in t else "todos"
        palabras = [] if tipo == "short" else [w for w in t.split() if w not in VACIAS and len(w) > 2]
        for w in list(palabras):
            palabras += ALIAS.get(w, [])
        if "dia como hoy" in t or "efemer" in t:
            palabras, tipo = ["un dia como hoy", "undiacomohoy", "efemeride"], "todos"
        reglas[titulo] = {"id": l["id"], "palabras": palabras, "tipo": tipo,
                          "nota": "palabras: basta UNA en el titulo, etiquetas o descripcion. Vacio = todos los del tipo."}
    return reglas


def listas_para(video, reglas):
    sn = video["snippet"]
    texto = norm(" ".join([sn.get("title", ""), sn.get("description", ""), " ".join(sn.get("tags", []))]))
    es_short = duracion_s(video["contentDetails"]["duration"]) <= SHORT_MAX_S
    elegidas = []
    for titulo, r in reglas.items():
        if r.get("tipo") == "short" and not es_short or r.get("tipo") == "largo" and es_short:
            continue
        pals = [norm(p) for p in r.get("palabras", []) if norm(p)]
        if not pals or any(re.search(rf"(?<![a-z0-9]){re.escape(p)}(?![a-z0-9])", texto) for p in pals):
            elegidas.append((titulo, r["id"]))
    return elegidas


def main():
    CARPETA.mkdir(exist_ok=True)
    yt = YT()
    listas = yt.todo("playlists", part="snippet,contentDetails", mine="true")
    print(f"Listas del canal: {len(listas)}")
    primera_vez = not REGLAS.exists()
    if primera_vez:
        REGLAS.write_text(json.dumps(reglas_iniciales(listas), ensure_ascii=False, indent=1), encoding="utf-8")
    reglas = json.loads(REGLAS.read_text(encoding="utf-8"))
    nuevas = {l["snippet"]["title"]: l for l in listas if l["snippet"]["title"] not in reglas}
    if nuevas:                                    # una lista creada despues: se suma con reglas automaticas
        reglas.update(reglas_iniciales(nuevas.values()))
        REGLAS.write_text(json.dumps(reglas, ensure_ascii=False, indent=1), encoding="utf-8")
    estado = json.loads(ESTADO.read_text(encoding="utf-8")) if ESTADO.exists() else {}

    canal = yt.get("channels", part="contentDetails", mine="true")["items"][0]
    subidas = canal["contentDetails"]["relatedPlaylists"]["uploads"]
    ultimos = yt.get("playlistItems", part="contentDetails", playlistId=subidas, maxResults=50).get("items", [])
    ids = [i["contentDetails"]["videoId"] for i in ultimos]
    videos = yt.get("videos", part="snippet,contentDetails,status", id=",".join(ids)).get("items", []) if ids else []
    # lo que ya esta en cada lista (para no duplicar si alguien lo agrego a mano)
    dentro = {r["id"]: set() for r in reglas.values()}
    for lid in dentro:
        for it in yt.todo("playlistItems", part="contentDetails", playlistId=lid):
            dentro[lid].add(it["contentDetails"]["videoId"])

    lineas, agregados = [], 0
    for v in videos:
        vid = v["id"]
        if v["status"].get("privacyStatus") != "public" or vid in estado:
            continue
        elegidas = listas_para(v, reglas)
        lineas.append(f"- {v['snippet']['title']} ({vid}) -> " + (", ".join(t for t, _ in elegidas) or "ninguna"))
        if primera_vez:
            continue
        hechas = []
        for titulo, lid in elegidas:
            if vid in dentro.get(lid, set()):
                hechas.append(titulo)
                continue
            ok, txt = yt.agregar(lid, vid)
            print(("Agregado" if ok else "FALLO"), vid, "->", titulo, "" if ok else txt)
            if ok:
                hechas.append(titulo); agregados += 1
        estado[vid] = {"titulo": v["snippet"]["title"], "listas": hechas}
    if primera_vez:
        PROPUESTA.write_text("# Propuesta de listas (primera vez, no se agrego nada)\n\nRevisa listas/reglas.json; "
                             "desde la proxima ejecucion se agregan solos.\n\n" + "\n".join(lineas) + "\n", encoding="utf-8")
        print("Primera vez: reglas creadas y propuesta en listas/propuesta.md (no se agrego nada)")
    else:
        ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"Videos agregados a listas: {agregados}")
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
