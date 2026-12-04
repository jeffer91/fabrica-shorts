"""Programa de voz de 11 Records: texto -> voz clonada (tu voz) en espanol latino.

Sirve para videos largos o cualquier narracion: se le manda un JSON en voces/ y devuelve el audio.

Formato de voces/<id>.json:
{
  "id": "2026-12-04-giroud",
  "lineas": ["Primera escena...", "Segunda escena...", "..."],
  "pausa": 0.45
}

Salida en salidas/voz/<id>/:
  completo.mp3    toda la narracion, volumen estandar (-16 LUFS)
  tiempos.json    inicio y duracion de cada linea en completo.mp3 (para cuadrar escenas)

La pronunciacion se corrige con pronunciacion.json (Mexico -> Mejico, Giroud -> Yiru...).
Uso: python scripts/voz.py voces/2026-12-04-giroud.json
"""
import json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generar as g  # noqa: E402


def main():
    pedido_path = Path(sys.argv[1])
    pedido = json.loads(pedido_path.read_text(encoding="utf-8"))
    lineas = pedido.get("lineas") or [pedido["texto"]]
    pausa = float(pedido.get("pausa", 0.45))
    salida = g.RAIZ / "salidas" / "voz" / pedido["id"]
    salida.mkdir(parents=True, exist_ok=True)
    tmp = salida.parent / f"tmp-{pedido['id']}"
    tmp.mkdir(exist_ok=True)

    import torch, torchaudio as ta
    modelo, juez = g.preparar_voz(tmp)
    sr = modelo.sr
    piezas, tiempos, t = [], [], 0.0
    for n, linea in enumerate(lineas, 1):
        print(f"Linea {n}/{len(lineas)}")
        wav = g.sintetizar(modelo, juez, linea, tmp, tomas=2, semilla=n * 100000)
        dur = wav.shape[1] / sr
        tiempos.append({"linea": n, "texto": linea, "inicio": round(t, 3), "duracion": round(dur, 3)})
        piezas += [wav, torch.zeros(1, int(sr * pausa))]
        t += dur + pausa

    g.guardar_dudosas(pedido["id"])
    crudo = tmp / "crudo.wav"
    ta.save(str(crudo), torch.cat(piezas, dim=1), sr)
    final_wav = tmp / "final.wav"
    g.normalizar_y_ajustar(crudo, final_wav, largo=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(final_wav), "-c:a", "libmp3lame",
                    "-b:a", "128k", str(salida / "completo.mp3")], check=True)
    (salida / "tiempos.json").write_text(json.dumps({"id": pedido["id"], "pausa": pausa, "lineas": tiempos},
                                                    ensure_ascii=False, indent=1), encoding="utf-8")
    print("LISTO", salida / "completo.mp3", f"{t:.1f} s")


if __name__ == "__main__":
    main()
