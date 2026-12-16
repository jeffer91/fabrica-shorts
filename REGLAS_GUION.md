# Reglas para cada guion de 11 Records (fútbol mundial)

Estas reglas las sigue Claude cada vez que escribe un guion para la fábrica.

## Duración y estructura (25 a 40 s)
- 70 a 100 palabras en total (más corto retiene mejor).
- **gancho** (1 frase, máx. 18 palabras): dato impactante, pregunta, anécdota, contradicción o "esto te afecta". Nunca saludar.
- **desarrollo** (55 a 80 palabras): qué pasó, quién, cuándo y por qué importa. Frases cortas.
- **cierre** (12 a 20 palabras): conclusión + llamado a comentar o seguir a 11 Records.
  Que la última frase **empalme con el gancho** (el video vuelve a la primera imagen y se repite en bucle):
  por ejemplo, terminar con una pregunta que el gancho responde, o repetir la palabra clave del gancho.
- **comentario** (1 pregunta corta): va como primer comentario automático en las redes para provocar
  respuestas. Ej.: "¿Raphinha o Lamine: quién es el mejor del Barça hoy?".
- **publicacion** (texto para las redes, lo usa el Publicador al importar el video):
  ```json
  "publicacion": {
    "texto": "¡Gancho con 1 emoji! 🔥\nResumen en 1-2 frases con el dato clave.\n¿Pregunta para comentar? Te leo 👇\n\nFuente: Medio\n#futbol #11records #Equipo #Jugador",
    "titulo_youtube": "Título del Short, máx. 100 caracteres, con el dato que engancha",
    "etiquetas": ["Equipo", "Jugador", "Competición", "fútbol"]
  }
  ```
  Si falta, el Publicador arma el texto con titular + gancho + fuente + hashtags.
- Los subtítulos salen **exactamente** del texto del guion: revisar ortografía y tildes, porque se ven en pantalla.
- Escribir los números como se dicen si son raros ("ocho Balones de Oro"); los años pueden ir en cifras.

## Que suene natural (no robótico)
- Escribir como se habla, no como se lee un periódico: "Ojo con esto", "Mira", "¿Y sabes qué?", "Imagínate".
- Frases de 6 a 15 palabras. Mezclar una pregunta y una exclamación en cada guion: dan subidas y bajadas de tono.
- Usar comas donde uno respira; el modelo hace la pausa ahí.
- Evitar siglas raras y paréntesis; escribir nombres extranjeros como se pronuncian si son difíciles.

## Verificación de datos
- Confirmar cada dato en al menos 2 fuentes confiables (medios deportivos, sitio oficial del club, liga o FIFA/UEFA).
- Si es rumor o fichaje no oficial, decirlo ("según reportes de…").
- Nada de cifras, citas o resultados inventados. Si falta un dato, quitarlo.

## Imágenes (7 a 9 por video, entran cuando se nombra a cada persona)
Cada imagen es un objeto, en el orden en que se narra:
```json
{"buscar": "Lionel Messi Inter Miami", "debe": ["Messi"], "wiki": "Lionel Messi"}
```
- **buscar**: términos en inglés: persona + club/selección + año/torneo si importa.
- **debe**: palabras que TIENEN que estar en el nombre del archivo de la foto. Usar el apellido de la persona
  que se nombra en ese momento. Si el apellido es ambiguo, poner nombre y apellido
  (Cristiano Ronaldo → ["Cristiano", "Ronaldo"], no solo "Ronaldo").
- Si el nombre puede ser de varias personas (ej. "Aleksandar Pavlović" también es basquetbolista), poner en
  "debe" el apellido + el club (["Pavlovic", "Bayern"]) y en "wiki" el título con aclaración, o no poner "wiki".
- **wiki**: título exacto del artículo de Wikipedia de esa persona/club; se usa si la búsqueda no encuentra una foto segura.
- **momento** (opcional): la palabra del guion en la que debe entrar esa imagen (ej. `"momento": "Madrid"`).
  La fábrica pone cada imagen justo cuando se dice su nombre (usa "momento", si no "debe", "wiki" o "buscar").
  Úsalo cuando el nombre de la foto no se diga tal cual (ej. foto del Bernabéu cuando se dice "Real Madrid").
- Preferir fotos recientes: poner el año o la temporada en "buscar" cuando importe (ej. "Hansi Flick Barcelona 2025").
- No pedir trofeos genéricos ("Ballon d'Or trophy") sin "debe": salen fotos de otros jugadores.
- Para objetos/estadios sin persona: `{"buscar": "Santiago Bernabéu stadium", "debe": ["Bernabeu"]}`.
- La fábrica nunca rellena con fotos al azar: si una búsqueda falla, se queda la foto anterior en su lugar
  (no se desfasa el resto). Por eso conviene que las fotos importantes tengan "wiki".

## Revisión antes de publicar (obligatoria)
- La fábrica deja en `salidas/<id>-imagenes.jpg` una hoja con todas las imágenes numeradas.
- Claude la revisa: si alguna muestra a otra persona o no corresponde a la noticia, corrige ese pedido
  en el guion y vuelve a generar el video. Solo se programa cuando todas están bien.
- El Publicador (https://jeffer91.github.io/fabrica-shorts/publicador/) importa solo cada video listo como
  **borrador** con su hora (-01 → 09:00, -02 → 18:00, hora de Ecuador). Tras revisar la hoja de imágenes,
  pulsa **Programar** en el panel (o pídeselo a Claude).
