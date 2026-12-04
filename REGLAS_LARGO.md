# Reglas para los videos largos de 11 Records (efemérides, ~3 min)

Claude escribe dos archivos con el mismo id y los sube al repositorio:

1. `voces/<id>.json` — la narración, una línea por escena (11 líneas ≈ 3 min, 420–480 palabras).
   La línea 1 es el **gancho**: después de ella entra el intro del canal (`marca/intro_*.mp4`).
   La última línea es la pregunta + "sígueme en 11 Records"; después entra el ending (`marca/ending_*.mp4`).
2. `largos/<id>.json` — lo que se ve en cada escena (mismo orden que las líneas):
   - `rotulo`: texto corto arriba a la izquierda durante los primeros 4 s de la escena.
   - `imagenes`: 1–3 pedidos de fotos, con las mismas reglas que los shorts (`buscar`, `debe`, `wiki`).
   - `tarjeta` (opcional) con `en: [desde, hasta]` en fracciones de la escena. Tipos:
     `versus` (a, b, detalle) · `marcador` (local, visita, goles [{min, jugador, lado L/V}], detalle) ·
     `dato` (numero, texto, sub) · `tabla` (titulo, nota, filas [[nombre, valor, extra]]) ·
     `encuesta` (titulo, opciones) · `titulo` (texto, sub).
   - Arriba: `fecha_corta` ("4 DIC"), `titulo` y `miniatura` (imagen, lineas, linea_dorada).

Al subir el `largos/<id>.json`, el workflow **Generar video largo** hace todo: voz (si no existe ya en
`salidas/voz/<id>/`), fotos, avatar con labios (Wav2Lip), subtítulos palabra por palabra, música de `musica/`,
intro, ending, versión horizontal y vertical, y miniatura. Los enlaces quedan en `salidas/largo/<id>.json`.

Antes de publicar, Claude revisa `salidas/largo/<id>-imagenes.jpg` (que cada foto sea de la persona correcta).
Los créditos de las fotos (`<id>-creditos.json`) van en la descripción del video.

Las mismas reglas de verificación de datos y de pronunciación (`pronunciacion.json`) de los shorts aplican aquí.
