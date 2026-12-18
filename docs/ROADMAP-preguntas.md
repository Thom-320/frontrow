# Preguntas en clase — hoja de ruta

Pedido de Thomas (8-dic-2026): que FrontRow escuche la clase y, cuando el profesor quiera, le recomiende preguntas
según lo que explicó, o cree preguntas nuevas a partir de esa explicación. Al menor costo posible.

## Decisiones

- **Generar con Muse por OpenCode Go**, no con Groq `llama-3.3-70b` (Thomas: «ese modelo es malísimo»).
  La generación no reutiliza el modelo del resumen.
- **Nada automático:** el modelo solo se llama cuando el profesor aprieta «Create with AI». Nunca con temporizador.
- **Primero el banco ($0):** búsqueda FTS5 con las palabras clave de los últimos minutos; sin llamar a ningún modelo.
- **Al modelo solo llega texto**, nunca audio. Si el aula tiene estudiantes, mejor transcribir en local (`faster-whisper`).
- **El profesor aprueba:** edita, marca la correcta o descarta antes de proyectar. Nada llega solo a los estudiantes.

## v1 (rama `feat/preguntas-sugeridas`)

- `frontrow/questions.py`: banco FTS5 + generación con Muse (`x-opencode-session` con hash, `max_tokens` 4000).
- `POST /api/sessions/<id>/questions` `{minutes, count, generate}`, tool MCP `frontrow_questions`
  (también por el puente stdio) y `frontrow questions [--generate]`.
- PWA: botón **Questions**, panel del profesor (editar, marcar la correcta, descartar) y modo **Project**
  a pantalla completa (Mostrar respuesta con espacio, ←/→, Esc).

## v2 (rama `feat/preguntas-qr`)

- Un QR por clase («sala»), no por pregunta: el estudiante escanea una vez y cada pregunta proyectada le aparece sola.
  Sin cuenta ni nombre: el celular es un id aleatorio, así que cambiar de opción no cuenta doble.
- Proyector: conteo de respuestas en vivo; los % por opción solo con **Show results (R)** (para que no copien a la mayoría);
  **Show answer** cierra la pregunta, la marca en cada celular y muestra el % que acertó.
- Todo en memoria del servidor, caduca a las 4 h. Nada de estudiantes va a un modelo.
- Mostrar la respuesta cierra la pregunta para siempre (ocultarla o volver a ella no reabre el voto).
- Tope de 300 celulares por clase y 60 celulares nuevos cada 10 s; un celular que ya entró nunca queda por fuera.
  Límite conocido: sin cuentas, quien vea el código proyectado puede inflar votos con un script (revisión N2, 9-dic).
- QR en Python puro (`frontrow/qr.py`, verificado con `zbarimg`), sin dependencias nuevas.
- Rutas: `POST /api/polls`, `POST /api/polls/<sala>/questions|current|reveal`, `GET /api/polls/<sala>` (profesor, con token);
  `GET /p/<sala>`, `GET /api/p/<sala>`, `POST /api/p/<sala>/vote` (estudiantes, sin token, misma origen + `X-Frontrow`).
- Los celulares tienen que llegar al servidor: abrir FrontRow por su dirección de red o pública, o `FRONTROW_ORIGIN`.

## Pendiente

- Versión Cloudflare (`worker/`): portar preguntas y salas.
- Probar en un aula real con celulares (red del colegio, cuántos aguanta, latencia).
