# Fábrica de shorts

Convierte un guion en un short vertical (1080x1920) con tu voz clonada, tu avatar y subtítulos.

## Cómo funciona
1. Claude escribe un guion en `guiones/AAAA-MM-DD-NN.json` y lo sube al repositorio.
2. GitHub Actions (`.github/workflows/generar-short.yml`) se activa solo:
   - Chatterbox Multilingual genera la voz en español clonando `voz/referencia.wav`.
   - faster-whisper calcula el tiempo de cada palabra para los subtítulos.
   - Pexels pone imágenes de apoyo (opcional, secreto `PEXELS_API_KEY`).
   - Se anima el avatar (`assets/avatar_cerrada.png` y `assets/avatar_abierta.png`).
3. El video se sube a Supabase Storage (bucket público `shorts`) y su enlace queda en `salidas/<id>.json`.
4. El Publicador lo importa solo como borrador; tras revisarlo se programa en YouTube, Instagram, Facebook y TikTok.

## Formato del guion (75-110 palabras = 30-45 s)
```json
{
  "id": "2026-11-26-01",
  "titular": "Titular corto en pantalla",
  "gancho": "1 frase, 0-3 s: dato, pregunta o anecdota que detiene el scroll.",
  "desarrollo": "Los hechos verificados, 20-35 s.",
  "cierre": "Conclusion + llamado a seguir, 5 s.",
  "imagenes": ["6 a 9 busquedas en orden de la narracion, una por cada 5 s: nombres de jugadores, clubes, estadios, trofeos"],
  "fuente": "https://enlace-de-la-noticia"
}
```

## Avatar en video y música
- `avatar/base.mp4`: tu clip de 10-20 s mirando a cámara. Wav2Lip le mueve la boca según la voz.
  Si no hay clip o Wav2Lip falla, se usan las imágenes de `assets/`.
- `musica/`: pistas sin copyright (Biblioteca de audio de YouTube, "No se requiere atribución").
  Cada video toma una al azar y empieza en un punto distinto. Si está vacía, se genera una base.

## Archivos que faltan poner
- `voz/referencia.wav`: 10 a 30 s de tu voz, limpia y sin música.
- `assets/avatar_cerrada.png` y `assets/avatar_abierta.png`: tu caricatura con fondo transparente.
- `marca.json`: nombre del canal y colores.

## Secretos del repositorio (Settings → Secrets → Actions)
- `SUPABASE_URL` y `SUPABASE_KEY`: para alojar los videos.
- `PEXELS_API_KEY`: opcional, gratis en pexels.com/api.

## Pronunciación
`pronunciacion.json` dice cómo debe sonar cada palabra (México → Méjico, Giroud → Yirú, Qatar → Catar...).
Solo cambia el audio: los subtítulos muestran la palabra bien escrita. Si la voz lee mal una palabra, agrégala ahí.

## Programa de voz (videos largos y narraciones)
Sube `voces/<id>.json` con `{"id": "...", "lineas": ["escena 1", "escena 2", ...]}`.
El workflow **Generar voz** crea tu voz clonada y deja `salidas/voz/<id>/completo.mp3` y `tiempos.json`
(inicio y duración de cada línea, para cuadrar las escenas). No tiene límite de 45 s.

## Subir un video para Metricool
Sube `publicar/<nombre>.mp4`: el workflow **Subir video para publicar** lo aloja en Supabase y deja el enlace
público en `publicar/<nombre>.json`, listo para programarlo en Metricool.

## Estudio (pagina/) y aprendizaje
- El estudio (GitHub Pages) mira tu boca en vivo con MediaPipe: avisa si hablas en un gesto y mide los segundos útiles antes de guardar.
- Cada gesto admite hasta 5 tomas (`gestos/<gesto>.mp4` y `gestos/<gesto>__<n>.mp4`). La fábrica analiza todas
  (`scripts/analizar_gestos.py`), deja de lado las que hay que regrabar y alterna los mejores tramos.
- "Habla a cámara" guarda en `habla/` 3 videos con tu voz y tu cara hablando: material para la fase de entrenamiento.
- La función de Supabase del estudio está en `supabase/functions/estudio/index.ts` (copia de la desplegada).
- Workflow **Analizar gestos**: deja `salidas/informe-gestos/informe.json` e `informe.jpg`.

## Publicador (sustituye a Metricool)
- Panel: https://jeffer91.github.io/fabrica-shorts/publicador/ (cola, nueva publicación, cuentas, automatización).
- Políticas para registrar las apps: `privacidad.html` y `terminos.html` en la misma web.
- Base de datos y funciones en el proyecto de Supabase **11records Publisher**:
  - `publicador-oauth`: conecta las cuentas (como el botón de Metricool).
  - `publicador-worker`: cada minuto importa vídeos pendientes y publica lo programado, con reintentos.
  - `publicador-importer`: cada 5 min lee `salidas/<id>.json` de este repo y crea el borrador con el texto de
    `guiones/<id>.json` (campo `publicacion`) y el primer comentario (`comentario`).
- Copias del código en `supabase/functions/publicador-*` (las desplegadas se llaman `oauth`, `publisher` e `importer`).

## Noticias y guionistas
- **Radar** (`publicador-radar`, cada 30 min): lee medios internacionales (AS, Mundo Deportivo, ESPN, BBC, Guardian,
  Sky, Olé, Infobae, L'Équipe, Gazzetta, Kicker, El Universo…), agrupa las noticias iguales y las ordena por viralidad.
  Una vez al día añade efemérides de fútbol (Wikipedia, "un día como hoy"). Todo queda guardado como historial.
- En la pestaña **Noticias** del Publicador: 🎬 Corto (~30 s) o 📺 Largo / Efeméride (~3 min).
- **Guionistas**: primero Claude (tarea programada cada hora: toma el pedido, escribe el guion con estas reglas y lo sube);
  si no lo toma a tiempo, la app lo escribe sola con la API de Anthropic (`publicador-escritor`, clave en Ajustes).
- **Traer guiones del Publicador** (workflow, cada 10 min): baja los guiones que escribió la app y lanza la fábrica.
- Numeración: los shorts pedidos usan `AAAA-MM-DD-11` en adelante (01-04 quedan para los escritos a mano);
  los largos `AAAA-MM-DD-tema`.

### Bloque 1: publicación autónoma
- Agenda editorial: 08:00, 12:00 y 20:00 (Ecuador). Los horarios de importación
  numerada configurados se conservan como alternativa si el guionista no está disponible.
- La sincronización consulta vídeos recientes de cuentas activas; cuando coincide el
  texto completo se vincula la publicación existente. Si la franja ya tiene otro vídeo,
  la automatización no debe publicar uno distinto. Para distribuir un vídeo externo sin
  coincidencia es necesario tener el archivo original.
- TikTok requiere permiso `video.list` para detectar vídeos externos. La entrega
  a bandeja de entrada no es publicación. Si no hay confirmación de un envío,
  se conserva el estado y se evita repetir una operación potencialmente efectiva.
- Las comprobaciones locales son simuladas y no invocan APIs de publicación.
